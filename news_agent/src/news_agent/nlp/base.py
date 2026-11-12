from __future__ import annotations

import re
from typing import Protocol

from news_agent.extraction.quotes import norm_ws
from news_agent.rules.topics import classify_topics

_ABBR_END = re.compile(
    r"(?:^|\s)(?:н\.п|т\.д|т\.п|т\.е|т\.к|и\.о|см|ул|стр|рис|проф|тов|ім|ім\.)\.$",
    re.IGNORECASE,
)


_URL = re.compile(r"https?://\S+")


def detect_language(text: str) -> str:
    sample = _URL.sub(" ", text or "")
    letters = [ch for ch in sample if ch.isalpha()]
    if not letters:
        return "und"
    cyr = sum(1 for ch in letters if "а" <= ch.lower() <= "я" or ch.lower() in "іїєґё")
    if cyr / len(letters) > 0.4:
        lowered = sample.lower()
        if any(ch in lowered for ch in "іїєґ"):
            return "uk"
        if any(ch in lowered for ch in "ыэъё"):
            return "ru"
        return "ru"
    lowered = sample.lower()
    if any(ch in lowered for ch in "ąćęłńóśźż"):
        return "pl"
    if any(ch in lowered for ch in "äöüß") or " und " in f" {lowered} ":
        return "de"
    if any(token in f" {lowered} " for token in (" le ", " la ", " les ", " des ", " une ")):
        return "fr"
    return "en"


def real_sentences(text: str, count: int = 2, limit: int = 500) -> str:
    """First sentences, without cutting an abbreviation such as «н.п.»."""
    flat = re.sub(r"\s+", " ", (text or "")).strip()
    if not flat:
        return ""
    parts = re.split(r"(?<=[.!?])\s+", flat)
    kept: list[str] = []
    buf = ""
    for part in parts:
        buf = f"{buf} {part}".strip()
        if _ABBR_END.search(buf):
            continue
        kept.append(buf)
        buf = ""
        if len(kept) >= count:
            break
    if buf and len(kept) < count:
        kept.append(buf)
    joined = " ".join(kept).strip()
    if len(joined) > limit:
        joined = joined[:limit].rsplit(" ", 1)[0].rstrip(" ,;:")
        if joined and joined[-1] not in ".!?":
            joined += "."
    return joined


class LanguageModel(Protocol):
    def detect_language(self, text: str) -> str: ...

    def translate(self, text: str, source_lang: str) -> str | None: ...

    def classify_topics(self, text: str) -> list[str]: ...

    def summarize(self, text: str) -> str: ...


class MockLLM:
    """Translations only come from an explicit table. Unknown text is not guessed."""

    def __init__(self, translations: dict[str, str] | None = None) -> None:
        self.translations = {norm_ws(key): value for key, value in (translations or {}).items()}

    def detect_language(self, text: str) -> str:
        return detect_language(text)

    def translate(self, text: str, source_lang: str) -> str | None:
        if (source_lang or "").lower() == "ru":
            return text
        return self.translations.get(norm_ws(text))

    def classify_topics(self, text: str) -> list[str]:
        return classify_topics(text)

    def summarize(self, text: str) -> str:
        clean = norm_ws(text)
        if not clean:
            return ""
        return real_sentences(clean, 2, limit=240)


class NoneLLM(MockLLM):
    def translate(self, text: str, source_lang: str) -> str | None:
        if (source_lang or "").lower() == "ru":
            return text
        return None
