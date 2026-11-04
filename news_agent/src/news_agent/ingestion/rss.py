from __future__ import annotations

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime


def _published(entry) -> datetime | None:
    for key in ("published", "updated", "created"):
        raw = entry.get(key)
        if not raw:
            continue
        try:
            dt = parsedate_to_datetime(raw)
        except (TypeError, ValueError, IndexError):
            try:
                dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
            except ValueError:
                continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    return None


def parse_feed(content: str | bytes, source_name: str, source_url: str) -> list[dict]:
    import feedparser

    parsed = feedparser.parse(content)
    items = []
    for entry in parsed.entries:
        text = entry.get("summary") or entry.get("description") or ""
        if entry.get("content"):
            text = entry.content[0].get("value") or text
        link = entry.get("link") or source_url
        published = _published(entry)
        items.append(
            {
                "item_id": entry.get("id") or link,
                "source_name": source_name,
                "source_url": source_url,
                "url": link,
                "title": entry.get("title") or "",
                "text": text,
                "published_at": published.isoformat() if published else None,
            }
        )
    return items
