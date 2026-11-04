from __future__ import annotations

from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser
import threading

_MISSING = object()


class RobotsCache:
    def __init__(self, user_agent: str, respect: bool = True) -> None:
        self.user_agent = user_agent
        self.respect = respect
        self._parsers: dict[str, RobotFileParser | None] = {}
        self._lock = threading.Lock()

    def allowed(self, url: str, fetcher=None) -> bool:
        if not self.respect:
            return True
        parsed = urlparse(url)
        if not parsed.scheme or not parsed.netloc:
            return False
        origin = f"{parsed.scheme}://{parsed.netloc}"
        with self._lock:
            cached = self._parsers.get(origin, _MISSING)
        if cached is _MISSING:
            robots_url = origin + "/robots.txt"
            parser = RobotFileParser()
            parser.set_url(robots_url)
            try:
                if fetcher:
                    text = fetcher(robots_url)
                    parser.parse((text or "").splitlines())
                else:
                    parser.read()
            except (OSError, ValueError):
                parser = None
            with self._lock:
                self._parsers.setdefault(origin, parser)
                parser = self._parsers[origin]
        else:
            parser = cached
        if parser is None:
            return True
        return parser.can_fetch(self.user_agent, url)
