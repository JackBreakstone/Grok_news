"""Internet search skill: find the original of a reprint.

Hard rule. If a registry source is republishing someone else's words, the agent
must look for the original page. A hit counts only when the same words are on
that page. The open web is tried first. Google and YouTube are separate skills
and run only if this search misses. No login, no paywall bypass, and the model
may not invent the text.
"""

from __future__ import annotations

import os
import re
from urllib.parse import urlparse

import httpx

from news_agent.extraction.quotes import extend_verbatim, quote_is_substring
from news_agent.ingestion.collector import _published_from_html, _title_from_html
from news_agent.ingestion.html_fetch import html_to_text, looks_like_paywall
from news_agent.models import Draft
from news_agent.rules.channels import channel_profile
from news_agent.rules.engine import find_source

_URL = re.compile(r"https?://[^\s<>\"')\]]+")
_PAGE_CAP = 4


def extract_web_urls(payload: dict, limit: int = 8) -> list[str]:
    found: list[str] = []

    def take(value: str) -> None:
        for match in _URL.findall(value or ""):
            url = match.rstrip(".,);")
            if url not in found:
                found.append(url)

    for url in payload.get("citations") or []:
        take(str(url))
    for item in payload.get("output") or []:
        if item.get("type") != "message":
            continue
        for block in item.get("content") or []:
            take(str(block.get("text") or ""))
            for note in block.get("annotations") or []:
                take(str(note.get("url") or ""))
    return found[:limit]


def quote_fragment(text: str) -> str:
    words = [word for word in re.split(r"\s+", (text or "").strip()) if word]
    return " ".join(words[:12])


def is_reprint(draft: Draft, catalog) -> bool:
    """A registry item that is not the speaker's own page."""
    source = find_source(catalog, draft)
    if source is None or draft.forbidden:
        return False
    speech = (draft.quote or draft.paraphrase or "").strip()
    if len(speech) < 40:
        return False
    return not _own_words(draft, source)


def seek_originals(
    drafts: list[Draft],
    catalog,
    *,
    client,
    robots,
    limiter,
    user_agent: str,
    api_key: str = "",
    on_note=None,
    stats: dict | None = None,
    lookup=None,
    youtube_videos: list[str] | None = None,
    google_urls: list[str] | None = None,
) -> None:
    """For every reprint, attach the original page or mark that the search failed."""
    reprints = [draft for draft in drafts if is_reprint(draft, catalog)]
    book = stats if stats is not None else {}
    book["reprints"] = len(reprints)
    book["originals"] = 0
    if not reprints:
        return
    if on_note:
        on_note(f"Поиск первоисточника: {len(reprints)}")
    cache: dict[str, dict | None] = {}
    for index, draft in enumerate(reprints, start=1):
        key = _cache_key(draft)
        if key not in cache:
            if on_note:
                on_note(f"Поиск первоисточника {index} из {len(reprints)}")
            local = _already_collected(draft, drafts, catalog)
            cache[key] = local or _search_one(
                draft,
                catalog,
                client=client,
                robots=robots,
                limiter=limiter,
                user_agent=user_agent,
                api_key=api_key,
                lookup=lookup,
            )
            if cache[key] is None and (google_urls is not None or lookup is None):
                if on_note:
                    on_note(f"Поиск в Google {index} из {len(reprints)}")
                cache[key] = _on_google(
                    draft,
                    catalog,
                    client=client,
                    robots=robots,
                    limiter=limiter,
                    user_agent=user_agent,
                    urls=google_urls,
                )
            if cache[key] is None:
                if on_note:
                    on_note(f"Поиск на YouTube {index} из {len(reprints)}")
                cache[key] = _on_youtube(
                    draft,
                    client=client,
                    robots=robots,
                    limiter=limiter,
                    user_agent=user_agent,
                    api_key="" if lookup is not None else api_key,
                    videos=youtube_videos,
                )
        if cache[key] is None:
            cache[key] = _named_channel_post(draft, drafts, catalog)
        if cache[key] is None:
            cache[key] = _fetch_channel_post(
                draft,
                catalog,
                client=client,
                robots=robots,
                limiter=limiter,
                user_agent=user_agent,
            )
        found = cache[key]
        if found:
            draft.original_url = str(found["url"])
            draft.original_source_name = str(found["source_name"])
            draft.original_missing = False
            if found.get("channel_post"):
                _use_channel_post(draft, found)
            else:
                _take_full_speech(draft, str(found.get("text") or ""))
                if found.get("page"):
                    place, occasion = _event_cues(str(found["page"]))
                    if place and not (draft.event_place or "").strip():
                        draft.event_place = place
                    if occasion and not (draft.event_occasion or "").strip():
                        draft.event_occasion = occasion
            if found.get("transcript"):
                draft.transcript_mark = True
                draft.hierarchy_hint = draft.hierarchy_hint or "video"
            book["originals"] = int(book.get("originals", 0)) + 1
            if "youtube.com" in draft.original_url or "youtu.be" in draft.original_url:
                book["youtube"] = int(book.get("youtube", 0)) + 1
            elif found.get("via") == "google":
                book["google"] = int(book.get("google", 0)) + 1
        else:
            draft.original_missing = True


def _on_google(draft, catalog, *, client, robots, limiter, user_agent, urls):
    from news_agent.skills.google_search import find_google_original

    return find_google_original(
        draft,
        client=client,
        robots=robots,
        limiter=limiter,
        user_agent=user_agent,
        catalog=catalog,
        urls=urls,
    )


def _on_youtube(draft, *, client, robots, limiter, user_agent, api_key, videos):
    from news_agent.skills.youtube_search import find_youtube_original

    return find_youtube_original(
        draft,
        client=client,
        robots=robots,
        limiter=limiter,
        user_agent=user_agent,
        api_key=api_key,
        videos=videos,
    )


def search_original_urls(api_key: str, draft: Draft, timeout: float = 45) -> list[str]:
    speech = quote_fragment(draft.quote or draft.paraphrase or "")
    speaker = draft.person_name or draft.organ_name or ""
    if not api_key or not speech:
        return []
    prompt = (
        "Call web_search once. Find the original publication of this statement, "
        "not a reprint and not a news rewrite. Prefer the speaker's official site, "
        "own social account, or press release. "
        f"Speaker: {speaker or 'unknown'}. "
        f"Exact words: \"{speech}\". "
        f"Do not return this reprint: {draft.url}. "
        "Do not invent a page. If none is found, output NONE."
    )
    response = httpx.post(
        "https://api.x.ai/v1/responses",
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json={
            "model": os.environ.get("NEWS_AGENT_X_MODEL", "grok-4.7"),
            "input": [{"role": "user", "content": prompt}],
            "tools": [{"type": "web_search"}],
            "tool_choice": "required",
        },
        timeout=timeout,
    )
    response.raise_for_status()
    return [url for url in extract_web_urls(response.json()) if url.rstrip("/") != draft.url.rstrip("/")]


def _search_one(draft, catalog, *, client, robots, limiter, user_agent, api_key, lookup) -> dict | None:
    if lookup is not None:
        leads = list(lookup(draft) or [])
    else:
        leads = []
        if api_key:
            try:
                leads = search_original_urls(api_key, draft)
            except (OSError, ValueError, httpx.HTTPError, KeyError):
                leads = []
    leads = _article_leads(draft, catalog) + list(leads)
    fragment = quote_fragment(draft.quote or draft.paraphrase or "")
    speech = (draft.quote or draft.paraphrase or "").strip()
    pages: list[dict] = []
    checked = 0
    for lead in leads:
        if checked >= _PAGE_CAP:
            break
        if not lead or lead.rstrip("/") == (draft.url or "").rstrip("/"):
            continue
        checked += 1
        from news_agent.skills.youtube_search import read_youtube, video_id_from_url

        video_id = video_id_from_url(lead)
        if video_id:
            loaded = read_youtube(client, robots, limiter, video_id, user_agent)
            if loaded and quote_is_substring(fragment, loaded["text"]):
                pages.append(
                    {
                        "url": f"https://www.youtube.com/watch?v={video_id}",
                        "source_name": (loaded["author"] or loaded["title"] or "YouTube")[:180],
                        "transcript": loaded["transcript"],
                        "text": loaded["text"],
                    }
                )
            continue
        page = _open_page(client, robots, limiter, lead, user_agent)
        if page is None:
            continue
        if not quote_is_substring(fragment, page["text"]):
            from news_agent.extraction.quotes import _overlapping_quotes

            if not _overlapping_quotes(speech, page["text"]):
                continue
        source = find_source(catalog, Draft(item_id="origin", source_name="", url=page["url"], text=""))
        name = source.name if source else (_title_from_html(page["html"]) or "Первоисточник")
        pages.append({"url": page["url"], "source_name": name[:180], "text": page["text"]})
        if len(pages) >= 4:
            break
    if not pages:
        return None
    from news_agent.extraction.quotes import assemble_verbatim

    joined = assemble_verbatim(speech, [item["text"] for item in pages])
    best = max(pages, key=lambda item: len(item.get("text") or ""))
    best["page"] = best["text"]
    best["text"] = joined or best["text"]
    return best


def _open_page(client, robots, limiter, url: str, user_agent: str) -> dict | None:
    if not robots.allowed(url, fetcher=lambda target, http=client: _safe_text(http, target)):
        return None
    limiter.wait(url)
    try:
        page = client.get(url, headers={"User-Agent": user_agent}, follow_redirects=True)
    except (OSError, ValueError, httpx.HTTPError):
        return None
    final = str(page.url or url)
    host = urlparse(final).netloc.lower().removeprefix("www.")
    if host.endswith("news.google.com"):
        return None
    if looks_like_paywall(page.status_code, page.text):
        return None
    text = html_to_text(page.text)
    if len(text) < 80:
        return None
    return {"url": final, "text": text, "html": page.text, "published": _published_from_html(page.text)}


def _already_collected(draft: Draft, drafts: list[Draft], catalog) -> dict | None:
    fragment = quote_fragment(draft.quote or draft.paraphrase or "")
    if not fragment:
        return None
    for other in drafts:
        if other is draft or other.forbidden:
            continue
        if (other.url or "").rstrip("/") == (draft.url or "").rstrip("/"):
            continue
        if not _own_words(other, find_source(catalog, other) or _blank_source()):
            continue
        if quote_is_substring(fragment, other.quote or other.text or ""):
            return {
                "url": other.url,
                "source_name": other.source_name or "Первоисточник",
                "text": other.text or other.quote or "",
            }
    return None


def _own_words(draft: Draft, source) -> bool:
    if source is None:
        return False
    hint = (draft.material_hint or "").upper()
    quote = (draft.quote or "").strip()
    text = (draft.text or "").strip()
    if hint == "A" and quote and quote == text:
        return True
    speaker = (draft.person_name or draft.organ_name or "").strip().lower()
    name = (source.name or "").strip().lower()
    if speaker and (speaker in name or name in speaker):
        return True
    source_type = (getattr(source, "source_type", "") or "").lower()
    if hint == "B" and ("официальный" in source_type or "сайт" in source_type):
        return True
    profile = channel_profile(source, draft.hierarchy_hint, draft.url)
    if hint == "B" and profile["is_primary"] and not profile["is_media"]:
        return True
    return False


def _cache_key(draft: Draft) -> str:
    speaker = (draft.person_name or draft.organ_name or "").strip().lower()
    return speaker + "|" + quote_fragment(draft.quote or draft.paraphrase or "").lower()


def _article_leads(draft: Draft, catalog) -> list[str]:
    leads = []
    for url in _URL.findall(draft.text or ""):
        clean = url.rstrip(".,);")
        if clean.rstrip("/") != (draft.url or "").rstrip("/"):
            leads.append(clean)
    if _names_own_channel(draft.text or ""):
        channel = _person_channel(draft, catalog)
        if channel:
            leads.append(channel)
    return leads


def _names_own_channel(text: str) -> bool:
    lowered = (text or "").lower()
    return any(word in lowered for word in ("телеграм", "telegram", "тг-канал", "tg-канал"))


def _person_channel(draft: Draft, catalog) -> str:
    surname = (draft.person_name or "").split()[-1].lower()
    if len(surname) < 4:
        return ""
    for source in getattr(catalog, "sources", []) or []:
        url = source.url or ""
        if "t.me/" not in url:
            continue
        if surname in (source.name or "").lower():
            return url
    return ""


def _named_channel_post(draft: Draft, drafts: list[Draft], catalog) -> dict | None:
    """The article says the words are from the author's channel. One fitting post, not a guess among several."""
    if not _names_own_channel(draft.text or ""):
        return None
    channel = _person_channel(draft, catalog)
    if not channel:
        return None
    handle = channel.rstrip("/").split("/")[-1].lower()
    near = []
    for other in drafts:
        if other is draft or handle not in (other.url or "").lower():
            continue
        near.append(other)
    return _select_channel_post(draft, near)


def _fetch_channel_post(draft, catalog, *, client, robots, limiter, user_agent) -> dict | None:
    """Open the public channel preview when the post was not in the collected batch."""
    if not _names_own_channel(draft.text or ""):
        return None
    channel = _person_channel(draft, catalog)
    if not channel:
        return None
    url = channel
    if "/s/" not in url:
        handle = url.rstrip("/").split("/")[-1]
        url = f"https://t.me/s/{handle}"
    page = _open_page(client, robots, limiter, url, user_agent)
    if page is None:
        return None
    from news_agent.ingestion.social import parse_public_telegram
    from news_agent.timeutil import parse_dt

    parsed = parse_public_telegram(page.get("html") or "", draft.person_name or "Telegram", url, url)
    posts = []
    for item in parsed:
        posts.append(
            Draft(
                item_id=str(item.get("url") or "post"),
                source_name=str(item.get("source_name") or "Telegram"),
                url=str(item.get("url") or ""),
                text=str(item.get("text") or ""),
                published_at=parse_dt(item.get("published_at")),
            )
        )
    return _select_channel_post(draft, posts)


def _select_channel_post(draft: Draft, posts: list[Draft]) -> dict | None:
    fragment = quote_fragment(draft.quote or draft.paraphrase or "")
    textual = [post for post in posts if fragment and quote_is_substring(fragment, post.text or post.quote or "")]
    if len(textual) == 1:
        return _as_channel_hit(textual[0])
    if len(textual) > 1:
        return None
    windowed = _within(draft, posts, 6 * 3600)
    if len(windowed) == 1:
        return _as_channel_hit(windowed[0])
    close = _within(draft, posts, 90 * 60)
    if len(close) == 1:
        return _as_channel_hit(close[0])
    return None


def _within(draft: Draft, posts: list[Draft], seconds: int) -> list[Draft]:
    if draft.published_at is None:
        return []
    found = []
    for post in posts:
        if post.published_at is None:
            continue
        delta = (draft.published_at - post.published_at).total_seconds()
        if 0 <= delta <= seconds:
            found.append(post)
    return found


def _as_channel_hit(post: Draft) -> dict:
    return {
        "url": post.url,
        "source_name": post.source_name or "Telegram",
        "text": post.text or post.quote or "",
        "published_at": post.published_at,
        "channel_post": True,
    }


def _use_channel_post(draft: Draft, found: dict) -> None:
    speech = (found.get("text") or "").strip()
    if len(speech) >= 40:
        draft.quote = speech
        draft.quote_valid = True
        if not quote_is_substring(speech, draft.text or ""):
            draft.text = ((draft.text or "").rstrip() + "\n\n" + speech).strip()
        draft.translation = None
        cyr = sum(ch.lower() in "абвгдежзийклмнопрстуфхцчшщъыьэюяёіїєґ" for ch in speech)
        lat = sum("a" <= ch.lower() <= "z" for ch in speech)
        if cyr > lat and cyr > 20:
            draft.language = "uk" if any(ch in speech.lower() for ch in "іїєґ") else "ru"
    when = found.get("published_at")
    if when is not None and draft.statement_at is None:
        draft.statement_at = when
    if not (draft.event_type or "").strip():
        draft.event_type = "пост в Телеграме"
    if not (draft.event_title or "").strip():
        draft.event_title = "пост в Телеграме"


def _take_full_speech(draft: Draft, page: str) -> None:
    """Replace a reprint fragment with the longer verbatim speech, and take place and occasion from that page."""
    speech = (draft.quote or draft.paraphrase or "").strip()
    longer = extend_verbatim(speech, page)
    if speech and longer and norm_longer(longer, speech) and quote_is_substring(longer, page):
        draft.quote = longer
        draft.quote_valid = True
        if not quote_is_substring(longer, draft.text or ""):
            draft.text = ((draft.text or "").rstrip() + "\n\n" + longer).strip()
        draft.translation = None
        draft.stitched = True
    place, occasion = _event_cues(page)
    if place and not (draft.event_place or "").strip():
        draft.event_place = place
    if occasion and not (draft.event_occasion or "").strip():
        draft.event_occasion = occasion
    if (place or occasion) and not (draft.event_type or "").strip():
        draft.event_type = occasion or "заявление"
    if (place or occasion) and not (draft.event_title or "").strip():
        draft.event_title = ", ".join(bit for bit in (draft.event_type, place) if bit)


def norm_longer(longer: str, speech: str) -> bool:
    from news_agent.extraction.quotes import norm_ws

    return len(norm_ws(longer)) >= len(norm_ws(speech)) + 20


_PLACE = re.compile(
    r"(?<![\w])([A-ZА-ЯЁ][A-Za-zА-Яа-яЁё'’-]{2,}(?:\s[A-ZА-ЯЁ][A-Za-zА-Яа-яЁё'’-]{2,})?),\s+\d{1,2}(?:\s|[.])"
)
_OCCASION = (
    ("пресс-конференц", "пресс-конференция"),
    ("press conference", "пресс-конференция"),
    ("совместное заявление", "совместное заявление"),
    ("joint statement", "совместное заявление"),
    ("саммит", "саммит"),
    ("summit", "саммит"),
    ("брифинг", "брифинг"),
    ("briefing", "брифинг"),
    ("выступлени", "выступление"),
)


def _event_cues(page: str) -> tuple[str, str]:
    lead = (page or "")[:400]
    place = ""
    match = _PLACE.search(lead)
    if match and len(match.group(1)) <= 40:
        place = match.group(1).strip()
    folded = lead.lower().replace("ё", "е")
    occasion = ""
    for needle, label in _OCCASION:
        if needle in folded:
            occasion = label
            break
    return place, occasion


def _blank_source():
    return None


def _safe_text(client, url: str) -> str:
    try:
        response = client.get(url, follow_redirects=True)
    except (OSError, ValueError, httpx.HTTPError):
        return ""
    return response.text or ""
