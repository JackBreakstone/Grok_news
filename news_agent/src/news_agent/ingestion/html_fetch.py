from __future__ import annotations

import threading
import time
from urllib.parse import urlparse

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
    try:
        import trafilatura

        extracted = trafilatura.extract(html) or ""
        if extracted.strip():
            return extracted.strip()
    except (ImportError, ValueError, RuntimeError):
        extracted = ""
    try:
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(html, "html.parser")
        for tag in soup(["script", "style", "noscript"]):
            tag.decompose()
        return soup.get_text("\n", strip=True)
    except (ImportError, ValueError):
        return ""


def strip_html(value: str) -> str:
    if not value or "<" not in value:
        return (value or "").strip()
    return html_to_text(value)
