from __future__ import annotations

import re
import threading
import time
from urllib.parse import urlparse

import httpx

PAYWALL_MARKERS = (
    "subscribe to continue",
    "subscribe to read",
    "sign in to continue",
    "paywall",
    "metered paywall",
    "register to continue reading",
)


class RateLimiter:
    def __init__(self, rps: float) -> None:
        self.interval = 1.0 / rps if rps and rps > 0 else 0.0
        self._last: dict[str, float] = {}
        self._lock = threading.Lock()

    def wait(self, url: str) -> None:
        if self.interval <= 0:
            return
        host = urlparse(url).netloc
        with self._lock:
            now = time.monotonic()
            last = self._last.get(host, 0.0)
            delay = self.interval - (now - last)
            self._last[host] = now if delay <= 0 else now + delay
        if delay > 0:
            time.sleep(delay)


def looks_like_paywall(status_code: int, body: str) -> bool:
    if status_code in {401, 402, 403}:
        return True
    sample = (body or "")[:4000].lower()
    return any(marker in sample for marker in PAYWALL_MARKERS)


def html_to_text(html: str) -> str:
    from news_agent.extraction.quotes import drop_site_menu

    try:
        import trafilatura

        extracted = trafilatura.extract(html) or ""
        if extracted.strip():
            return drop_site_menu(extracted.strip())
    except (ImportError, ValueError, RuntimeError):
        extracted = ""
    try:
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(html, "html.parser")
        for tag in soup(["script", "style", "noscript"]):
            tag.decompose()
        return drop_site_menu(soup.get_text("\n", strip=True))
    except (ImportError, ValueError):
        return ""


def strip_html(value: str) -> str:
    if not value or "<" not in value:
        return (value or "").strip()
    return html_to_text(value)


_PRESSCORNER = re.compile(
    r"https?://ec\.europa\.eu/commission/presscorner/detail/([a-z]{2})/([a-z]{1,8})_(\d{2})_(\d+)",
    re.IGNORECASE,
)


def presscorner_api_url(url: str) -> str | None:
    """The public page is a shell. The same document is published as JSON."""
    match = _PRESSCORNER.search(url or "")
    if not match:
        return None
    language, kind, year, number = match.groups()
    return (
        "https://ec.europa.eu/commission/presscorner/api/documents"
        f"?reference={kind.lower()}/{year}/{number}&language={language.lower()}"
    )


def presscorner_statement(html_content: str, teaser: str = "") -> str:
    """One item of a daily bulletin, in full. Other items stay out of the quote."""
    from bs4 import BeautifulSoup

    from news_agent.extraction.quotes import norm_ws
    from news_agent.rules.topics import mentions_subject

    soup = BeautifulSoup(html_content or "", "html.parser")
    sections: list[list[str]] = []
    current: list[str] = []
    for paragraph in soup.find_all("p"):
        underlined = paragraph.find("u")
        raw = paragraph.get_text("", strip=False)
        text = re.sub(r"\s+", " ", raw).strip()
        heading = bool(
            underlined
            and paragraph.find("strong")
            and text
            and text == underlined.get_text(" ", strip=True)
            and len(text) > 25
        )
        if heading and current:
            sections.append(current)
            current = [text]
        elif text:
            current.append(text)
    if current:
        sections.append(current)
    bodies = ["\n".join(part for part in section if part).strip() for section in sections]
    bodies = [body for body in bodies if body]
    if not bodies:
        return soup.get_text("\n", strip=True)
    if len(bodies) == 1:
        return bodies[0]
    needle = norm_ws(teaser)
    if len(needle) >= 40:
        for body in bodies:
            if needle[:40] in norm_ws(body):
                return body
    topical = [body for body in bodies if mentions_subject(body)]
    if len(topical) == 1:
        return topical[0]
    if topical and len(topical) < len(bodies):
        return "\n\n[…]\n\n".join(topical)
    return "\n\n".join(bodies)


def fetch_presscorner_statement(url: str, client, teaser: str = "") -> str | None:
    api = presscorner_api_url(url)
    if api is None or client is None:
        return None
    try:
        response = client.get(
            api,
            headers={"Accept": "application/json", "User-Agent": "Mozilla/5.0"},
            follow_redirects=True,
            timeout=25,
        )
        response.raise_for_status()
        payload = response.json()
        html_content = ((payload.get("docuLanguageResource") or {}).get("htmlContent")) or ""
    except (OSError, ValueError, TypeError, KeyError, httpx.HTTPError):
        return None
    text = presscorner_statement(html_content, teaser).strip()
    return text or None

