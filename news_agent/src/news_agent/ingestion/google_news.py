from __future__ import annotations

import re
from urllib.parse import urlparse

from news_agent.ingestion.html_fetch import html_to_text, looks_like_paywall, strip_html
from news_agent.ingestion.rss import parse_feed

_WORD = re.compile(r"[A-Za-zА-Яа-яЁёІіЇїЄєҐґ]{5,}")


def google_news_query(title: str, url: str) -> str:
    clean = strip_html(title or "").strip()
    if clean and clean.lower() not in {"", "untitled"}:
        return f"\"{clean[:160]}\""
    return url


def title_is_in_text(title: str, text: str) -> bool:
    words = [word.lower() for word in _WORD.findall(title or "")]
    if not words:
        return True
    haystack = (text or "").lower()
    return any(word in haystack for word in words[:8])


def search_google_news(client, query: str) -> list[dict]:
    response = client.get(
        "https://news.google.com/rss/search",
        params={"q": query, "hl": "en-US", "gl": "US", "ceid": "US:en"},
        follow_redirects=True,
    )
    if response.status_code >= 400:
        return []
    return parse_feed(response.text, "Google News", "https://news.google.com")


def recover_open_copy(client, robots, limiter, item: dict, stats: dict | None = None) -> dict | None:
    """Look for a public copy via Google News. Does not log into the paywalled site."""
    title = str(item.get("title") or "")
    original = str(item.get("url") or "")
    query = google_news_query(title, original)
    if not query:
        return None
    if stats is not None:
        if stats.get("google_news", 0) >= int(stats.get("google_news_cap", 25)):
            return None
        stats["google_news"] = int(stats.get("google_news", 0)) + 1
    try:
        hits = search_google_news(client, query)
    except (OSError, ValueError):
        return None
    original_host = urlparse(original).netloc
    for hit in hits[:4]:
        link = str(hit.get("url") or "")
        if not link or link == original:
            continue
        snippet = strip_html(str(hit.get("text") or ""))
        if not robots.allowed(link, fetcher=lambda url: _safe_text(client, url)):
            if len(snippet) > 180 and title_is_in_text(title, snippet):
                return _from_snippet(item, snippet, link)
            continue
        limiter.wait(link)
        try:
            page = client.get(link, follow_redirects=True)
        except (OSError, ValueError):
            continue
        if looks_like_paywall(page.status_code, page.text):
            continue
        if original_host and urlparse(str(page.url)).netloc == original_host:
            continue
        text = html_to_text(page.text)
        if len(text) < 280 or not title_is_in_text(title, text):
            continue
        copied = dict(item)
        copied["text"] = text
        analysis = dict(copied.get("analysis") or {})
        analysis["archive_url"] = link
        analysis["ref_note"] = f"открытая копия через Google News, без обхода платного доступа: {link}"
        analysis["full_text_unavailable"] = False
        copied["analysis"] = analysis
        copied["sibling_refs"] = [
            {"url": link, "source_name": str(hit.get("source_name") or "Google News"), "note": "открытая копия"}
        ]
        if stats is not None:
            stats["recovered"] = int(stats.get("recovered", 0)) + 1
        return copied
    return None


def _from_snippet(item: dict, snippet: str, link: str) -> dict:
    copied = dict(item)
    copied["text"] = snippet
    analysis = dict(copied.get("analysis") or {})
    analysis["archive_url"] = link
    analysis["ref_note"] = f"фрагмент из выдачи Google News, полный текст страницы не открыт: {link}"
    analysis["full_text_unavailable"] = True
    copied["analysis"] = analysis
    return copied


def _safe_text(client, url: str) -> str:
    try:
        response = client.get(url, follow_redirects=True)
    except (OSError, ValueError):
        return ""
    return response.text
