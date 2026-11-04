from __future__ import annotations

import json

import httpx

from news_agent.extraction.quotes import quote_is_substring
from news_agent.nlp.base import MockLLM
from news_agent.rules.topics import classify_topics, sanitize_topics

_SYSTEM = (
    "You extract structured data from a news item about the Ukraine war. "
    "Return JSON only. The quote field MUST be an exact contiguous excerpt copied from the source text. "
    "If you cannot copy an exact excerpt, return null for quote. Never paraphrase inside quote. "
    "Never invent names, numbers, or words the source does not contain. "
    "Translate quote into Russian in translation_ru, from the original language, without adding meaning. "
    "topics must be a subset of T-3.2 through T-3.46. Never use T-3.1."
)


class LiveLLM(MockLLM):
    """OpenAI-compatible chat client. Quote spans are re-checked by the caller."""

    def __init__(self, api_key: str, base_url: str, model: str, timeout: float = 30) -> None:
        super().__init__()
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout

    def _chat(self, user: str) -> dict:
        if not self.api_key:
            return {}
        response = httpx.post(
            f"{self.base_url}/chat/completions",
            headers={"Authorization": f"Bearer {self.api_key}"},
            json={
                "model": self.model,
                "temperature": 0,
                "messages": [
                    {"role": "system", "content": _SYSTEM},
                    {"role": "user", "content": user},
                ],
            },
            timeout=self.timeout,
        )
        response.raise_for_status()
        content = response.json()["choices"][0]["message"]["content"]
        return json.loads(content)

    def translate(self, text: str, source_lang: str) -> str | None:
        if (source_lang or "").lower() == "ru":
            return text
        try:
            response = httpx.post(
                f"{self.base_url}/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}"},
                json={
                    "model": self.model,
                    "temperature": 0,
                    "messages": [
                        {
                            "role": "system",
                            "content": "Translate into Russian. Return only the translation, with no notes and no added meaning.",
                        },
                        {"role": "user", "content": text},
                    ],
                },
                timeout=self.timeout,
            )
            response.raise_for_status()
            content = response.json()["choices"][0]["message"]["content"]
        except (httpx.HTTPError, json.JSONDecodeError, KeyError, ValueError):
            return None
        cleaned = str(content or "").strip()
        if not cleaned or cleaned.startswith("{"):
            return None
        return cleaned

    def extract(self, text: str) -> dict:
        try:
            payload = self._chat(f"SOURCE TEXT:\n{text}")
        except (httpx.HTTPError, json.JSONDecodeError, KeyError, ValueError):
            return {}
        if not isinstance(payload, dict):
            return {}
        quote = payload.get("quote")
        if quote and not quote_is_substring(str(quote), text):
            payload["quote"] = None
            payload["quote_rejected"] = True
        payload["topics"] = sanitize_topics([str(item) for item in payload.get("topics") or []])
        if not payload["topics"]:
            payload["topics"] = classify_topics(text)
        return payload
