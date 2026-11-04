"""Internet search skill.

One query per run. Pages are opened without a login and without crossing a paywall.
A hit on a registry source is a normal item. Anything else can only become
additional context: the model is not allowed to invent the article text.
"""

from __future__ import annotations

import os
import re
from urllib.parse import urlparse

import httpx

from news_agent.ingestion.collector import _published_from_html, _title_from_html
from news_agent.ingestion.google_news import search_google_news
from news_agent.ingestion.html_fetch import html_to_text, looks_like_paywall
from news_agent.models import Draft
from news_agent.rules.engine import find_source
from news_agent.timeutil import UTC3, in_period

_URL = re.compile(r"https?://[^\s<>\"')\]]+")
_SKIP_HOSTS = ("x.com", "twitter.com", "t.me", "news.google.com")
_PAGE_CAP = 8


def extract_web_urls(payload: dict, limit: int = 12) -> list[str]:
    """Citations first. A URL the model only wrote in prose is still a lead, not a quote."""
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
    kept = [url for url in found if not _skipped(url)]
    return kept[:limit]


def search_web(api_key: str, since, until, timeout: float = 60) -> list[str]:
    if not api_key or since is None or until is None:
        return []
    start = since.astimezone(UTC3).strftime("%Y-%m-%d %H:%M")
    end = until.astimezone(UTC3).strftime("%Y-%m-%d %H:%M")
    prompt = (
        "Call web_search once. Find news published in this window about the war in Ukraine: "
        "statements by European, EU and NATO officials, strikes, military aid, sanctions, EU accession. "
        f"Window, UTC+3: {start} to {end}. "
        "Do not invent articles. If nothing is found, output NONE."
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
    return extract_web_urls(response.json())


def google_news_urls(client, since, until) -> list[str]:
    if since is None or until is None:
        return []
    start = since.astimezone(UTC3).date().isoformat()
    end = until.astimezone(UTC3).date().isoformat()
    query = f'(Ukraine OR "война на Украине" OR Zelensky) after:{start} before:{end}'
    try:
        hits = search_google_news(client, query)
    except (OSError, ValueError, httpx.HTTPError):
        return []
    urls = []
    for hit in hits:
        url = str(hit.get("url") or "")
        if url and not _skipped(url) and url not in urls:
            urls.append(url)
        if len(urls) >= 12:
            break
    return urls


def run_internet_search(
    *,
    client,
    robots,
    limiter,
    catalog,
    since,
    until,
    user_agent: str,
    known_urls: set[str],
    api_key: str = "",
    urls: list[str] | None = None,
) -> list[dict]:
    """Open the public pages behind a search. Never log in and never cross a paywall."""
    leads = list(urls) if urls is not None else _discover(client, api_key, since, until)
    items: list[dict] = []
    seen = {url.rstrip("/") for url in known_urls if url}
    for lead in leads:
        if len(items) >= _PAGE_CAP:
            break
        if not lead or _skipped(lead) or lead.rstrip("/") in seen:
            continue
        if not robots.allowed(lead, fetcher=lambda target, http=client: _safe_text(http, target)):
            continue
        limiter.wait(lead)
        try:
            page = client.get(lead, headers={"User-Agent": user_agent}, follow_redirects=True)
        except (OSError, ValueError, httpx.HTTPError):
            continue
        final = str(page.url or lead)
        if _skipped(final) or final.rstrip("/") in seen:
            continue
        if looks_like_paywall(page.status_code, page.text):
            continue
        text = html_to_text(page.text)
        if len(text) < 180:
            continue
        published = _published_from_html(page.text)
        if published is not None and since is not None and until is not None and in_period(published, since, until) is False:
            continue
        source = find_source(
            catalog,
            Draft(item_id="search", source_name="", url=final, text=""),
        )
        title = _title_from_html(page.text) or (source.name if source else "Поиск в интернете")
        item = {
            "item_id": final,
            "source_name": source.name if source else "Поиск в интернете",
            "source_url": source.url if source else "",
            "url": final,
            "title": title[:240],
            "text": text,
            "published_at": published.isoformat() if published else None,
            "web_context": source is None,
            "analysis": {"ref_note": "найдено поиском в интернете"},
        }
        items.append(item)
        seen.add(final.rstrip("/"))
    return items


def _discover(client, api_key: str, since, until) -> list[str]:
    if api_key:
        try:
            found = search_web(api_key, since, until)
        except (OSError, ValueError, httpx.HTTPError, KeyError):
            found = []
        if found:
            return found
    return google_news_urls(client, since, until)


def _skipped(url: str) -> bool:
    host = urlparse(url).netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    return any(host == name or host.endswith("." + name) for name in _SKIP_HOSTS)


def _safe_text(client, url: str) -> str:
    try:
        response = client.get(url, follow_redirects=True)
    except (OSError, ValueError, httpx.HTTPError):
        return ""
    return response.text or ""
