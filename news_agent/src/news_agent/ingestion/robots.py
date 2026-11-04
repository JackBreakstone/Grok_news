from __future__ import annotations

from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser


class RobotsCache:
    def __init__(self, user_agent: str, respect: bool = True) -> None:
        self.user_agent = user_agent
        self.respect = respect
        self._parsers: dict[str, RobotFileParser | None] = {}

    def allowed(self, url: str, fetcher=None) -> bool:
        if not self.respect:
            return True
        parsed = urlparse(url)
        if not parsed.scheme or not parsed.netloc:
            return False
        origin = f"{parsed.scheme}://{parsed.netloc}"
        if origin not in self._parsers:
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
            self._parsers[origin] = parser
        parser = self._parsers[origin]
        if parser is None:
            return True
        return parser.can_fetch(self.user_agent, url)
