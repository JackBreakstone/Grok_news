"""YouTube stenogramma. Rules of 19.10.2026. Nothing beyond them.

The text is YouTube's own transcript. If YouTube has none, this is an error.
No Whisper and no copy from another site.
"""

from __future__ import annotations

import re
from datetime import datetime

import httpx

from news_agent.nlp.base import detect_language
from news_agent.rules.topics import classify_topics, topic_title
from news_agent.skills.speaker_attribution import attribute_transcript, initial_name
from news_agent.skills.youtube_search import captions_to_text, video_id_from_url, watch_fields
from news_agent.timeutil import UTC3

_TIMECODE = re.compile(
    r"(?:\[\s*\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d{1,3})?\s*\]|"
    r"<\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d{1,3})?>|"
    r"^\s*\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d{1,3})?\s+)",
    re.MULTILINE,
)
_FILLER = re.compile(r"(?:(?<=\s)|^)(?:äh|ähm|э-э-э|м-м-м|а-а-а)(?=\s|$|[,.])", re.IGNORECASE)
_PUBLISHED = re.compile(r'"(?:publishDate|uploadDate)":"([^"]+)"')
_MONTHS = (
    "",
    "января",
    "февраля",
    "марта",
    "апреля",
    "мая",
    "июня",
    "июля",
    "августа",
    "сентября",
    "октября",
    "ноября",
    "декабря",
)


class TranscriptError(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def fetch_transcript(url_or_id: str, *, client, lang: str = "") -> dict:
    """Read YouTube's own captions. Raises TranscriptError with the rule's wording."""
    video_id = video_id_from_url(url_or_id) or (url_or_id if re.fullmatch(r"[A-Za-z0-9_-]{11}", url_or_id or "") else "")
    if not video_id:
        raise TranscriptError("видео не найдено")
    watch = f"https://www.youtube.com/watch?v={video_id}"
    try:
        page = client.get(watch, follow_redirects=True)
    except (OSError, ValueError, httpx.HTTPError) as exc:
        raise TranscriptError("НЕ ПОЛУЧЕНО: данные о видео") from exc
    if getattr(page, "status_code", 200) >= 400 or not (page.text or "").strip():
        raise TranscriptError("НЕ ПОЛУЧЕНО: данные о видео")
    fields = watch_fields(page.text or "")
    caption_url = fields.get("caption_url") or ""
    if lang and caption_url:
        caption_url = re.sub(r"lang=[A-Za-z-]+", f"lang={lang}", caption_url)
    if not caption_url:
        raise TranscriptError("стенограмма отсутствует")
    try:
        track = client.get(caption_url, follow_redirects=True)
    except (OSError, ValueError, httpx.HTTPError) as exc:
        raise TranscriptError("стенограмма отсутствует") from exc
    text = captions_to_text(track.text or "")
    if not text:
        raise TranscriptError("стенограмма отсутствует")
    published = ""
    found = _PUBLISHED.search(page.text or "")
    if found:
        published = found.group(1)
    return {
        "id": video_id,
        "url": watch,
        "title": fields.get("title") or "",
        "channel": fields.get("author") or "",
        "published": published,
        "text": text,
    }


def prepare_transcript(text: str) -> str:
    """Drop timecodes and fillers. Leave every other word, including slips."""
    clean = _TIMECODE.sub(" ", text or "")
    clean = _FILLER.sub(" ", clean)
    clean = re.sub(r"[ \t]{2,}", " ", clean)
    clean = re.sub(r" *\n *", "\n", clean)
    return clean.strip()


def format_stenogramma(
    *,
    url: str,
    title: str,
    transcript: str,
    participants: list[dict] | None = None,
    published_at: datetime | None = None,
    aired_at: datetime | None = None,
    kind: str = "",
    translate=None,
) -> str:
    """Header, one-line contents, Russian translation, then the original."""
    original = attribute_transcript(prepare_transcript(transcript), participants)
    header = _header(
        url=url,
        title=title,
        participants=participants or [],
        published_at=published_at,
        aired_at=aired_at,
        kind=kind,
    )
    contents = _contents(title, original)
    russian = _russian(original, translate)
    return "\n".join([header, "", contents, "", russian, "", original]).strip() + "\n"


def _header(*, url, title, participants, published_at, aired_at, kind) -> str:
    event = kind or _kind(title)
    names = _genitive_names(participants)
    whom = f" {names}" if names else ""
    line1 = f"**Стенограмма {event}{whom}**"
    moment = aired_at or published_at
    if moment is None:
        line2 = "(время НЕ ПОДТВЕРЖДЕНО)"
    else:
        label = "эфир" if aired_at else "опубликовано"
        clock = _clock(moment)
        when = _date(moment) + (f", {clock}" if clock else ", время НЕ ПОДТВЕРЖДЕНО")
        line2 = f"({label} {when})"
    line3 = f"по оптимизации YouTube — {url}"
    return "\n".join([line1, line2, line3])


def _kind(title: str) -> str:
    haystack = (title or "").lower()
    if "пресс-конфер" in haystack or "press conference" in haystack:
        return "пресс-конференции"
    if "обращен" in haystack or "address" in haystack:
        return "обращения"
    if "заявлен" in haystack or "statement" in haystack:
        return "официального заявления"
    if "вопрос" in haystack:
        return "ответов на вопросы журналистов"
    return "выступления"


def _genitive_names(participants: list[dict]) -> str:
    labels = []
    for item in participants:
        name = initial_name(str(item.get("name") or ""))
        if not name:
            continue
        person, _, surname = name.partition(".")
        labels.append(person + "." + _genitive(surname) if surname else name)
    if not labels:
        return ""
    if len(labels) == 1:
        return labels[0]
    return " и ".join([", ".join(labels[:-1]), labels[-1]] if len(labels) > 2 else labels)


def _genitive(surname: str) -> str:
    parts = surname.split(" ")
    last = parts[-1]
    if re.search(r"[A-Za-z]", last) and not re.search(r"[А-Яа-яЁё]", last):
        declined = last
    elif last.endswith(("ий", "ый")):
        declined = last[:-2] + "ого"
    elif last.endswith(("а", "я")):
        declined = last
    elif last.endswith(("ь", "й")):
        declined = last[:-1] + "я"
    else:
        declined = last + "а"
    parts[-1] = declined
    return " ".join(parts)


def _date(moment: datetime) -> str:
    local = moment.astimezone(UTC3) if moment.tzinfo else moment.replace(tzinfo=UTC3)
    return f"{local.day} {_MONTHS[local.month]} {local.year} г."


def _clock(moment: datetime) -> str:
    local = moment.astimezone(UTC3) if moment.tzinfo else moment
    if local.hour == 0 and local.minute == 0 and local.second == 0:
        return ""
    return f"{local.hour:02d}.{local.minute:02d} мск"


def _contents(title: str, transcript: str) -> str:
    topics = [topic_title(topic_id) for topic_id in classify_topics(f"{title} {transcript}")]
    other = (title or "").replace(" - YouTube", "").strip()
    parts = [*topics]
    if other and other not in parts:
        parts.append(other)
    if not parts:
        return "Темы по списку отбора в расшифровке не названы."
    return ", ".join(parts) + "."


def _russian(original: str, translate) -> str:
    rows = []
    for line in original.splitlines():
        role, body = _split_role(line)
        if body:
            rows.append((role, body))
    if len(rows) <= 8 and sum(len(body) for _, body in rows) <= 1500:
        return "\n".join(_render_row(role, _one(body, translate)) for role, body in rows)
    blocks = []
    chunk: list[tuple[str, str]] = []
    size = 0
    for role, body in rows:
        if chunk and size + len(body) > 1400:
            blocks.extend(_render_chunk(chunk, translate))
            chunk = []
            size = 0
        chunk.append((role, body))
        size += len(body)
    blocks.extend(_render_chunk(chunk, translate))
    return "\n".join(blocks)


def _one(body: str, translate) -> str:
    if detect_language(body) == "ru":
        return body
    if translate is None:
        return "ПЕРЕВОД НЕ ВЫПОЛНЕН"
    return (translate(body) or "").strip() or "ПЕРЕВОД НЕ ВЫПОЛНЕН"


def _render_row(role: str, rendered: str) -> str:
    if not role:
        return rendered
    if role.startswith("["):
        return f"{role} {rendered}".strip()
    return f"{role} {rendered}"


def _render_chunk(chunk: list[tuple[str, str]], translate) -> list[str]:
    if len(chunk) <= 1:
        return [_render_row(role, _one(body, translate)) for role, body in chunk]
    packed = "\n".join(f"[{index}] {body}" for index, (_, body) in enumerate(chunk) if detect_language(body) != "ru")
    found: dict[int, str] = {}
    if packed and translate is not None:
        raw = (translate(packed) or "").strip()
        for match in re.finditer(r"(?m)^\[(\d+)\]\s*(.+)$", raw):
            found[int(match.group(1))] = match.group(2).strip()
    if packed and len(found) < packed.count("\n") + 1:
        return [_render_row(role, _one(body, translate)) for role, body in chunk]
    rendered = []
    for index, (role, body) in enumerate(chunk):
        if detect_language(body) == "ru":
            text = body
        else:
            text = found.get(index) or "ПЕРЕВОД НЕ ВЫПОЛНЕН"
        rendered.append(_render_row(role, text))
    return rendered


def _split_role(line: str) -> tuple[str, str]:
    if line.startswith("["):
        end = line.find("]")
        if end != -1:
            return line[: end + 1], line[end + 1 :].strip()
    if ": " in line:
        role, body = line.split(": ", 1)
        return role + ":", body.strip()
    return "", line.strip()
