from __future__ import annotations

from typing import Protocol

from news_agent.extraction.quotes import norm_ws
from news_agent.rules.topics import classify_topics


def detect_language(text: str) -> str:
    sample = text or ""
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
        return clean.split(".")[0][:240]


class NoneLLM(MockLLM):
    def translate(self, text: str, source_lang: str) -> str | None:
        if (source_lang or "").lower() == "ru":
            return text
        return None
