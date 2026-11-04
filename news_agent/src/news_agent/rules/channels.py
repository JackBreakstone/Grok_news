from __future__ import annotations

from urllib.parse import urlparse

from news_agent.models import SourceRecord

HIERARCHY = {
    "transcript": 1,
    "video": 2,
    "post": 3,
    "organ": 4,
    "media_direct": 5,
    "paraphrase": 6,
}


def outlet_key(url: str, source_name: str) -> str:
    host = urlparse(url or "").netloc.lower().removeprefix("www.")
    if host:
        return host
    return (source_name or "").strip().lower()


def short_media_name(source_name: str) -> str:
    lowered = source_name.lower()
    known = (
        ("reuters", "Reuters"),
        ("bbc", "BBC"),
        ("guardian", "The Guardian"),
        ("politico", "Politico Europe"),
        ("financial times", "Financial Times"),
        ("ft.com", "Financial Times"),
        ("le monde", "Le Monde"),
        ("spiegel", "Der Spiegel"),
        ("укрінформ", "Укринформ"),
        ("ukrinform", "Укринформ"),
    )
    for needle, label in known:
        if needle in lowered:
            return label
    return source_name


def channel_profile(source: SourceRecord | None, hint: str | None, url: str) -> dict[str, object]:
    source_type = (source.source_type if source else "").lower()
    source_url = source.url if source else ""
    blob = f"{source_type} {source_url} {url}".lower()
    is_social = any(token in blob for token in ("x.com", "t.me", "youtube.com", "аккаунт", "канал (telegram)", "канал (youtube)"))
    is_site = "сайт" in source_type or "пресс-релизов" in source_type
    is_media = any(token in source_type for token in ("сми", "информагент", "агентство"))
    is_primary = "официальный" in source_type or "пресс-релизов" in source_type
    hierarchy = HIERARCHY.get(hint or "", 0)
    if not hierarchy:
        if hint == "paraphrase" or (is_media and hint == "paraphrase"):
            hierarchy = 6
        elif is_site:
            hierarchy = 1
        elif is_social:
            hierarchy = 3
        elif is_media:
            hierarchy = 5
        else:
            hierarchy = 6
    return {
        "hierarchy": hierarchy,
        "is_official_site": is_site,
        "is_social": is_social and not is_site,
        "is_media": is_media,
        "is_primary": is_primary,
        "priority": source.priority if source else 3,
        "source_name": source.name if source else "",
    }


def source_beats(new: dict[str, object], old: dict[str, object], new_quote_len: int, old_quote_len: int) -> bool:
    """O-3.3: an official site beats a social post regardless of source priority."""
    if new.get("is_official_site") and old.get("is_social"):
        return True
    if old.get("is_official_site") and new.get("is_social"):
        return False
    new_h = int(new.get("hierarchy") or 9)
    old_h = int(old.get("hierarchy") or 9)
    if new_h != old_h:
        return new_h < old_h
    return new_quote_len > old_quote_len
