from __future__ import annotations

import os
import re
from datetime import datetime, timedelta

import httpx

from news_agent.timeutil import UTC3, parse_dt

_STATUS = re.compile(r"https://(?:x|twitter)\.com/(?:i/status/|[A-Za-z0-9_]+/status/)(\d+)")


def extract_status_ids(payload: dict) -> list[str]:
    found: list[str] = []

    def take(value: str) -> None:
        for match in _STATUS.findall(value or ""):
            if match not in found:
                found.append(match)

    for item in payload.get("output") or []:
        if item.get("type") == "message":
            for block in item.get("content") or []:
                take(str(block.get("text") or ""))
                for note in block.get("annotations") or []:
                    take(str(note.get("url") or ""))
        take(str(item.get("input") or ""))
    for url in payload.get("citations") or []:
        take(str(url))
    return found


def search_status_ids(api_key: str, handles: list[str], since, until, timeout: float = 100) -> list[str]:
    if not api_key or not handles:
        return []
    start = since.astimezone(UTC3).date().isoformat()
    end = (until.astimezone(UTC3).date() + timedelta(days=1)).isoformat()
    query = "(" + " OR ".join(f"from:{handle}" for handle in handles) + f") since:{start} until:{end}"
    prompt = (
        "Call x_keyword_search exactly once. Use this query unchanged, mode Latest, limit 15. "
        "Then output only the status URLs, one per line. If there are no posts, output NONE.\n"
        f"QUERY: {query}"
    )
    response = httpx.post(
        "https://api.x.ai/v1/responses",
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json={
            "model": os.environ.get("NEWS_AGENT_X_MODEL", "grok-4.7"),
            "input": [{"role": "user", "content": prompt}],
            "tools": [
                {
                    "type": "x_search",
                    "allowed_x_handles": handles[:20],
                    "from_date": start,
                    "to_date": end,
                }
            ],
            "tool_choice": "required",
        },
        timeout=timeout,
    )
    response.raise_for_status()
    return extract_status_ids(response.json())


def _fold_ws(text: str) -> str:
    return " ".join((text or "").replace("’", "'").replace("‘", "'").replace("`", "'").split())


def _closed(text: str) -> bool:
    stripped = (text or "").rstrip()
    return bool(stripped) and stripped[-1] in ".!?…»\"'”›"


def _needs_long_text(data: dict, text: str) -> bool:
    """X serves a long post twice: `text` stops near 280 characters, the rest is a note tweet."""
    if data.get("note_tweet"):
        return True
    rng = data.get("display_text_range")
    end = -1
    if isinstance(rng, list) and len(rng) >= 2:
        try:
            end = int(rng[1])
        except (TypeError, ValueError):
            end = -1
    if 0 < end <= 280 and len(text) >= max(0, end - 1) and not _closed(text):
        return True
    return len(text) >= 270 and not _closed(text)


def _longer_text(short: str, long: str) -> bool:
    brief, full = _fold_ws(short), _fold_ws(long)
    if not brief or not full or len(full) <= len(brief):
        return False
    return full.startswith(brief) or brief[:80] in full


def _fx_post(client, status_id: str) -> dict | None:
    mirror = client.get(f"https://api.fxtwitter.com/status/{status_id}", follow_redirects=True)
    if mirror.status_code != 200:
        return None
    tweet = (mirror.json() or {}).get("tweet") or {}
    author = tweet.get("author") or {}
    text = tweet.get("text") or ""
    handle = author.get("screen_name") or ""
    if not text or not handle:
        return None
    return _post(status_id, handle, text, tweet.get("created_at"))


def hydrate_post(client, status_id: str) -> dict | None:
    syndicated = None
    truncated = False
    try:
        response = client.get(
            "https://cdn.syndication.twimg.com/tweet-result",
            params={"id": status_id, "token": "0"},
            follow_redirects=True,
        )
        if response.status_code == 200 and response.text:
            data = response.json()
            text = data.get("text") or data.get("full_text") or ""
            user = data.get("user") or {}
            handle = user.get("screen_name") or ""
            if text and handle:
                truncated = _needs_long_text(data, text)
                syndicated = _post(status_id, handle, text, data.get("created_at"), truncated=truncated)
                if not truncated:
                    return syndicated
    except (OSError, ValueError, TypeError):
        syndicated = None
    try:
        longer = _fx_post(client, status_id)
    except (OSError, ValueError, TypeError):
        longer = None
    if longer and syndicated and _longer_text(syndicated["text"], longer["text"]):
        return longer
    if longer and syndicated is None:
        return longer
    return syndicated


def _stamp(created):
    if not isinstance(created, str) or not created.strip():
        return None
    try:
        return parse_dt(created)
    except (ValueError, TypeError):
        pass
    try:
        return datetime.strptime(created.strip(), "%a %b %d %H:%M:%S %z %Y")
    except ValueError:
        return None


def _post(status_id: str, handle: str, text: str, created, truncated: bool = False) -> dict:
    published = _stamp(created)
    return {
        "item_id": status_id,
        "handle": handle,
        "url": f"https://x.com/{handle}/status/{status_id}",
        "title": handle,
        "text": text,
        "published_at": published.isoformat() if published else None,
        "text_truncated": truncated,
    }


def posts_for_handles(api_key: str, client, handles: list[str], since, until) -> list[dict]:
    ids = search_status_ids(api_key, handles, since, until)
    posts = []
    allowed = {handle.lower() for handle in handles}
    for status_id in ids:
        post = hydrate_post(client, status_id)
        if post is None or post["handle"].lower() not in allowed:
            continue
        published = parse_dt(post.get("published_at"))
        if published is not None and not (since <= published <= until):
            continue
        posts.append(post)
    return posts
