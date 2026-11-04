"""YouTube search skill: find the original video behind a reprint.

Same hard rule as the web search. A video counts only when the quoted words
are in its title, description, or captions. Captions are not invented.
"""

from __future__ import annotations

import json
import os
import re
from html import unescape
from urllib.parse import quote_plus

import httpx

from news_agent.extraction.quotes import quote_is_substring
from news_agent.ingestion.html_fetch import looks_like_paywall
from news_agent.skills.web_search import extract_web_urls, quote_fragment

_VIDEO_ID = re.compile(r'"videoId":"([A-Za-z0-9_-]{11})"')
_ID_IN_URL = re.compile(r"(?:v=|youtu\.be/|/shorts/|/embed/)([A-Za-z0-9_-]{11})")
_CAPTION = re.compile(r'"captionTracks":\[\{"baseUrl":"(.*?)"')
_DESC = re.compile(r'"shortDescription":"(.*?)"')
_AUTHOR = re.compile(r'"ownerChannelName":"(.*?)"')
_TEXT = re.compile(r"<text[^>]*>(.*?)</text>", re.DOTALL)
_VIDEO_CAP = 4


def extract_video_ids(html: str, limit: int = _VIDEO_CAP) -> list[str]:
    found: list[str] = []
    for video_id in _VIDEO_ID.findall(html or ""):
        if video_id not in found:
            found.append(video_id)
        if len(found) >= limit:
            break
    return found


def video_id_from_url(url: str) -> str:
    match = _ID_IN_URL.search(url or "")
    return match.group(1) if match else ""


def captions_to_text(xml: str) -> str:
    parts = [unescape(re.sub(r"<[^>]+>", "", chunk)) for chunk in _TEXT.findall(xml or "")]
    return re.sub(r"\s+", " ", " ".join(parts)).strip()


def watch_fields(html: str) -> dict[str, str]:
    title = ""
    titled = re.search(r"<title>(.*?)</title>", html or "", re.DOTALL)
    if titled:
        title = unescape(re.sub(r"\s+", " ", titled.group(1))).replace(" - YouTube", "").strip()
    description = _json_piece(_DESC.search(html or ""))
    author = _json_piece(_AUTHOR.search(html or ""))
    caption = ""
    cap = _CAPTION.search(html or "")
    if cap:
        caption = cap.group(1).replace("\\u0026", "&").replace("\\/", "/")
    return {"title": title, "description": description, "author": author, "caption_url": caption}


def find_youtube_original(
    draft,
    *,
    client,
    robots,
    limiter,
    user_agent: str,
    api_key: str = "",
    videos: list[str] | None = None,
) -> dict | None:
    """Return the watch URL only when the same words are on that video."""
    fragment = quote_fragment(draft.quote or draft.paraphrase or "")
    if len(fragment) < 40:
        return None
    leads = list(videos) if videos is not None else _discover(draft, client, robots, limiter, user_agent, api_key)
    reprint = video_id_from_url(draft.url or "")
    checked = 0
    for lead in leads:
        video_id = video_id_from_url(lead) or (lead if re.fullmatch(r"[A-Za-z0-9_-]{11}", lead or "") else "")
        if not video_id or video_id == reprint:
            continue
        if checked >= _VIDEO_CAP:
            break
        checked += 1
        loaded = read_youtube(client, robots, limiter, video_id, user_agent)
        if loaded is None:
            continue
        if not quote_is_substring(fragment, loaded["text"]):
            continue
        return {
            "url": f"https://www.youtube.com/watch?v={video_id}",
            "source_name": (loaded["author"] or loaded["title"] or "YouTube")[:180],
            "transcript": loaded["transcript"],
            "text": loaded["text"],
        }
    return None


def read_youtube(client, robots, limiter, video_id: str, user_agent: str) -> dict | None:
    watch = f"https://www.youtube.com/watch?v={video_id}"
    if not robots.allowed(watch, fetcher=lambda target, http=client: _safe_text(http, target)):
        return None
    limiter.wait(watch)
    try:
        page = client.get(watch, headers={"User-Agent": user_agent}, follow_redirects=True)
    except (OSError, ValueError, httpx.HTTPError):
        return None
    if looks_like_paywall(page.status_code, page.text):
        return None
    fields = watch_fields(page.text or "")
    transcript = False
    caption = ""
    if fields["caption_url"] and robots.allowed(fields["caption_url"], fetcher=lambda target, http=client: _safe_text(http, target)):
        limiter.wait(fields["caption_url"])
        try:
            track = client.get(fields["caption_url"], headers={"User-Agent": user_agent}, follow_redirects=True)
            caption = captions_to_text(track.text or "")
            transcript = bool(caption)
        except (OSError, ValueError, httpx.HTTPError):
            caption = ""
    text = " ".join(part for part in (fields["title"], fields["description"], caption) if part)
    if len(text) < 40:
        return None
    return {**fields, "text": text, "transcript": transcript}


def search_youtube_urls(api_key: str, draft, timeout: float = 45) -> list[str]:
    speech = quote_fragment(draft.quote or draft.paraphrase or "")
    speaker = draft.person_name or draft.organ_name or ""
    if not api_key or not speech:
        return []
    prompt = (
        "Call web_search once. Find the original YouTube video of this statement, "
        "not a news rewrite. Prefer the speaker's own channel. "
        f"Speaker: {speaker or 'unknown'}. Exact words: \"{speech}\". "
        "Return only youtube.com/watch links. Do not invent a video. If none, output NONE."
    )
    response = httpx.post(
        "https://api.x.ai/v1/responses",
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json={
            "model": os.environ.get("NEWS_AGENT_X_MODEL", "grok-4.7"),
            "input": [{"role": "user", "content": prompt}],
            "tools": [{"type": "web_search", "filters": {"allowed_domains": ["youtube.com"]}}],
            "tool_choice": "required",
        },
        timeout=timeout,
    )
    response.raise_for_status()
    urls = []
    for url in extract_web_urls(response.json()):
        if video_id_from_url(url) and url not in urls:
            urls.append(url)
    return urls


def _discover(draft, client, robots, limiter, user_agent: str, api_key: str) -> list[str]:
    if api_key:
        try:
            found = search_youtube_urls(api_key, draft)
        except (OSError, ValueError, httpx.HTTPError, KeyError):
            found = []
        if found:
            return found
    speech = quote_fragment(draft.quote or draft.paraphrase or "")
    speaker = draft.person_name or draft.organ_name or ""
    query = quote_plus(f"{speech} {speaker}".strip())
    results = f"https://www.youtube.com/results?search_query={query}"
    if not robots.allowed(results, fetcher=lambda target, http=client: _safe_text(http, target)):
        return []
    limiter.wait(results)
    try:
        page = client.get(results, headers={"User-Agent": user_agent}, follow_redirects=True)
    except (OSError, ValueError, httpx.HTTPError):
        return []
    return [f"https://www.youtube.com/watch?v={video_id}" for video_id in extract_video_ids(page.text or "")]


def _json_piece(match: re.Match | None) -> str:
    if not match:
        return ""
    try:
        return json.loads(f'"{match.group(1)}"')
    except json.JSONDecodeError:
        return match.group(1)


def _safe_text(client, url: str) -> str:
    try:
        response = client.get(url, follow_redirects=True)
    except (OSError, ValueError, httpx.HTTPError):
        return ""
    return response.text or ""
