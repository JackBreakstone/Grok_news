"""Build one YouTube stenogramma and store it with the reviews."""

from __future__ import annotations

import argparse
import json
import os
import re
from datetime import datetime
from pathlib import Path

import httpx

from news_agent.job import publish_markdown
from news_agent.nlp.live import LiveLLM
from news_agent.seed import load_catalog
from news_agent.skills.youtube_stenogramma import TranscriptError, fetch_transcript, format_stenogramma
from news_agent.timeutil import UTC3

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
)


def video_participants(title: str, channel: str) -> list[dict]:
    """People named in the title or channel. No one is added by a guess."""
    blob = f"{title}\n{channel}"
    found = []
    seen = set()
    for person in load_catalog().persons:
        parts = person.full_name.split()
        surname = parts[-1] if parts else ""
        if len(surname) < 4 or surname in seen:
            continue
        token = surname
        if len(surname) > 4 and surname.endswith(("ий", "ый", "ая", "ой")):
            token = surname[:-2]
        elif len(surname) > 5:
            token = surname[:-1]
        if re.search(rf"(?<![\w]){re.escape(token)}", blob, flags=re.IGNORECASE):
            found.append({"name": person.full_name})
            seen.add(surname)
        if len(found) == 4:
            break
    return found


def _write(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def _published(value: str) -> datetime | None:
    text = (value or "").strip()
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        return moment.replace(tzinfo=UTC3)
    return moment


def _translator():
    api_key = os.environ.get("NEWS_AGENT_LLM_API_KEY") or os.environ.get("XAI_API_KEY") or ""
    if not api_key:
        return None
    model = LiveLLM(
        api_key=api_key,
        base_url=os.environ.get("NEWS_AGENT_LLM_BASE_URL") or "https://api.x.ai/v1",
        model=os.environ.get("NEWS_AGENT_LLM_MODEL") or "grok-4",
        timeout=60,
    )

    def translate(text: str) -> str | None:
        if re.search(r"(?m)^\[\d+\]", text or ""):
            try:
                response = httpx.post(
                    f"{model.base_url}/chat/completions",
                    headers={"Authorization": f"Bearer {model.api_key}"},
                    json={
                        "model": model.model,
                        "temperature": 0,
                        "messages": [
                            {
                                "role": "system",
                                "content": (
                                    "Translate each line into Russian. Keep the [n] marker at the start of the line. "
                                    "Do not add meaning, notes, or words that are not in the line."
                                ),
                            },
                            {"role": "user", "content": text},
                        ],
                    },
                    timeout=60,
                )
                response.raise_for_status()
                return str(response.json()["choices"][0]["message"]["content"] or "").strip()
            except (httpx.HTTPError, KeyError, ValueError):
                return None
        return model.translate(text, "und")

    return translate


def build(url: str, status_path: Path) -> int:
    state = {
        "id": status_path.stem,
        "pid": os.getpid(),
        "status": "running",
        "message": "Беру субтитры YouTube",
        "markdown": "",
        "name": "",
        "file_id": "",
        "error": "",
    }
    _write(status_path, state)
    try:
        with httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=40.0, follow_redirects=True) as client:
            loaded = fetch_transcript(url, client=client)
    except TranscriptError as exc:
        state.update({"status": "error", "message": exc.message, "error": exc.message})
        _write(status_path, state)
        return 1
    state["message"] = "Оформляю стенограмму"
    _write(status_path, state)
    published = _published(str(loaded.get("published") or ""))
    translator = _translator()
    parts = {"n": 0}

    def translate(text: str) -> str | None:
        parts["n"] += 1
        state["message"] = f"Перевод, часть {parts['n']}"
        _write(status_path, state)
        if translator is None:
            return None
        return translator(text)

    markdown = format_stenogramma(
        url=str(loaded["url"]),
        title=str(loaded.get("title") or ""),
        transcript=str(loaded.get("text") or ""),
        participants=video_participants(str(loaded.get("title") or ""), str(loaded.get("channel") or "")),
        published_at=published,
        translate=translate if translator is not None else None,
    )
    file_id = f"stenogramma_{loaded['id']}"
    publish_markdown(file_id, markdown, f"Сохранить стенограмму {loaded['id']}.")
    state.update(
        {
            "status": "done",
            "message": "Стенограмма готова",
            "markdown": markdown,
            "name": f"стенограмма_{loaded['id']}",
            "file_id": file_id,
            "error": "",
        }
    )
    _write(status_path, state)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    parser.add_argument("--status", required=True)
    args = parser.parse_args()
    return build(args.url, Path(args.status))


if __name__ == "__main__":
    raise SystemExit(main())
