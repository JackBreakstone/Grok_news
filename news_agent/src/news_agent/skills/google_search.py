"""Google search skill: find the original page behind a reprint.

Same hard rule as the web and YouTube skills. A page counts only when the
quoted words are on it. Google News RSS is public. The classic results page
is opened only when robots.txt allows it. No login and no paywall bypass.
YouTube hits are left for the YouTube skill.
"""

from __future__ import annotations

import re
from html import unescape
from urllib.parse import parse_qs, urlencode, urlparse

import httpx

from news_agent.extraction.quotes import quote_is_substring
from news_agent.ingestion.collector import _title_from_html
from news_agent.ingestion.google_news import search_google_news
from news_agent.models import Draft
from news_agent.rules.engine import find_source
from news_agent.skills.web_search import quote_fragment

_HREF = re.compile(r"""href=["']([^"'>\s]+)""", re.IGNORECASE)
_PAGE_CAP = 4


def extract_google_links(html: str, limit: int = 8) -> list[str]:
    """Publisher links from a classic Google results page. Wrappers are unwrapped."""
    found: list[str] = []
    for raw in _HREF.findall(html or ""):
        url = _unwrap(raw)
        if not url or _is_video(url) or _is_google_host(url) or url in found:
            continue
        found.append(url)
        if len(found) >= limit:
            break
    return found


def find_google_original(
    draft,
    *,
    client,
    robots,
    limiter,
    user_agent: str,
    catalog=None,
    urls: list[str] | None = None,
) -> dict | None:
    """Return a page only when the same words are on it."""
    fragment = quote_fragment(draft.quote or draft.paraphrase or "")
    if len(fragment) < 40:
        return None
    speech = (draft.quote or draft.paraphrase or "").strip()
    leads = list(urls) if urls is not None else _discover(draft, client, robots, limiter, user_agent)
    reprint = (draft.url or "").rstrip("/")
    pages: list[dict] = []
    checked = 0
    for lead in leads:
        if not lead or lead.rstrip("/") == reprint or _is_video(lead):
            continue
        if checked >= _PAGE_CAP:
            break
        checked += 1
        from news_agent.skills.web_search import _open_page

        page = _open_page(client, robots, limiter, lead, user_agent)
        if page is None or _is_google_host(page["url"]):
            continue
        from news_agent.extraction.quotes import _overlapping_quotes

        if not quote_is_substring(fragment, page["text"]) and not _overlapping_quotes(speech, page["text"]):
            continue
        source = None
        if catalog is not None:
            source = find_source(catalog, Draft(item_id="origin", source_name="", url=page["url"], text=""))
        name = source.name if source else (_title_from_html(page["html"]) or "Первоисточник")
        pages.append({"url": page["url"], "source_name": name[:180], "via": "google", "text": page["text"]})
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


def _discover(draft, client, robots, limiter, user_agent: str) -> list[str]:
    speech = quote_fragment(draft.quote or draft.paraphrase or "")
    speaker = draft.person_name or draft.organ_name or ""
    if not speech:
        return []
    words = [word for word in (draft.quote or draft.paraphrase or "").split() if word]
    queries = [f"\"{speech}\" {speaker}".strip()]
    if len(words) > 18:
        queries.append(f"\"{' '.join(words[-12:])}\" {speaker}".strip())
    urls: list[str] = []
    reprint = (draft.url or "").rstrip("/")
    for query in queries:
        try:
            hits = search_google_news(client, query)
        except (OSError, ValueError, httpx.HTTPError):
            hits = []
        for hit in hits:
            url = str(hit.get("url") or "")
            if not url or url.rstrip("/") == reprint or _is_video(url) or url in urls:
                continue
            urls.append(url)
            if len(urls) >= 6:
                break
        if len(urls) >= 6:
            break
        search = "https://www.google.com/search?" + urlencode({"q": query, "gbv": "1", "hl": "en", "num": "8"})
        if not robots.allowed(search, fetcher=lambda target, http=client: _safe_text(http, target)):
            continue
        limiter.wait(search)
        try:
            page = client.get(search, headers={"User-Agent": user_agent}, follow_redirects=True)
        except (OSError, ValueError, httpx.HTTPError):
            continue
        for url in extract_google_links(page.text or ""):
            if url.rstrip("/") == reprint or url in urls:
                continue
            urls.append(url)
            if len(urls) >= 8:
                break
    return urls


def _unwrap(raw: str) -> str:
    value = unescape(raw or "").replace("&", "&").strip()
    if value.startswith("/url?") or "google.com/url?" in value:
        absolute = value if value.startswith("http") else "https://www.google.com" + value
        query = parse_qs(urlparse(absolute).query)
        target = (query.get("q") or query.get("url") or [""])[0]
        return target if target.startswith("http") else ""
    return value if value.startswith("http") else ""


def _host(url: str) -> str:
    return urlparse(url).netloc.lower().removeprefix("www.")


def _is_video(url: str) -> bool:
    host = _host(url)
    return host == "youtu.be" or host.endswith("youtube.com") or host.endswith("youtube-nocookie.com")


def _is_google_host(url: str) -> bool:
    host = _host(url)
    return (
        host == "google.com"
        or host.endswith(".google.com")
        or "googleusercontent.com" in host
        or host.endswith("gstatic.com")
    )


def _safe_text(client, url: str) -> str:
    try:
        response = client.get(url, follow_redirects=True)
    except (OSError, ValueError, httpx.HTTPError):
        return ""
    return response.text or ""
