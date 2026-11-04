"""Satire and fake-material check. Rules of 19.10.2026. Nothing beyond them.

The check asks whether this person said it, not whether it is true.
A verdict is never applied by deleting the item silently.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from news_agent.extraction.quotes import quote_is_substring
from news_agent.rules.engine import find_source
from news_agent.rules.who import match_person
from news_agent.skills.web_search import quote_fragment
from news_agent.timeutil import UTC3

_SATIRE = (
    r"(?:рубрик[аеиу]|раздел|категор\w{0,12}|section|rubric|колонк[аеиу])"
    r"\s*[:—\-–]?\s*[«\"']?(юмор|сатир\w*|humou?r|satire)\b"
    r"|(?:^|\n)\s*[«\"']?(юмор|сатира)[»\"']?\s*(?:\||/|—|-)\s"
    r"|дисклеймер[:\s][^.\n]{0,80}вымысел"
    r"|(?:это|является)\s+вымысл\w+"
    r"|\bthis is (?:a )?(?:work of )?fiction\b"
    r"|сатирическ(?:ий|ого|ая)\s+(?:материал|раздел|текст|издани\w+)"
)
_DENIAL = (
    r"пресс-служб\w+[^.\n]{0,40}опроверг"
    r"|официально опроверг"
    r"|офіційно спростув"
    r"|\bofficially denied\b"
)
_FRESH = r"(?:срочно|только что|\bbreaking\b|\bjust in\b|\bsoeben\b)"


class Verdict:
    def __init__(self, kind: str, line: str = "", signs: list[str] | None = None, source_missing: bool = False) -> None:
        self.kind = kind
        self.line = line
        self.signs = signs or []
        self.exclude = kind in {"САТИРА", "ФЕЙК"} or (kind == "НЕ ПОДТВЕРЖДЕНО" and source_missing)


def assess_authenticity(draft, catalog, drafts: list | None = None) -> Verdict:
    """Return ПОДЛИННО, НЕ ПОДТВЕРЖДЕНО, САТИРА, or ФЕЙК."""
    import re

    source = find_source(catalog, draft)
    blob = "\n".join((draft.title or "", draft.text or "", draft.description or ""))
    satire = re.search(_SATIRE, blob, re.IGNORECASE | re.MULTILINE) is not None
    denial = bool(draft.refuted) or re.search(_DENIAL, blob, re.IGNORECASE) is not None
    signs: list[str] = []
    if _fake_account(draft, catalog):
        signs.append("поддельный аккаунт")
    if _position_or_name_mismatch(draft, catalog, source):
        signs.append("должность или имя не совпадают со справочником")
    if _in_future(draft.published_at):
        signs.append("дата публикации в будущем")
    if _official_doc_without_requisites(blob):
        signs.append("официальный документ без реквизитов")
    if _old_as_new(draft, drafts or []):
        signs.append("старое под новой датой")
    original_ok = _original_confirmed(draft, source)
    if not satire and not denial and not signs and original_ok:
        return Verdict("ПОДЛИННО")
    title = (draft.headline or draft.title or "Материал").strip()
    url = draft.url or "ссылка не указана"
    if satire:
        outlet = draft.source_name or "издание не названо"
        return Verdict("САТИРА", f"{title} — сатира, {outlet} ({url})")
    if denial or len(signs) >= 2:
        listed = ["опровержение"] if denial else []
        for sign in signs:
            if sign not in listed:
                listed.append(sign)
        return Verdict("ФЕЙК", f"{title} — фейк: признаки {', '.join(listed)} ({url})", listed)
    where = "" if original_ok else _where(draft, source)
    if not original_ok:
        return Verdict(
            "НЕ ПОДТВЕРЖДЕНО",
            f"{title} — НЕ ПОДТВЕРЖДЕНО: первоисточник не найден{where} ({url})",
            signs,
            source_missing=source is None,
        )
    return Verdict(
        "НЕ ПОДТВЕРЖДЕНО",
        f"{title} — НЕ ПОДТВЕРЖДЕНО: {signs[0]} ({url})",
        signs,
        source_missing=source is None,
    )


def banned_before_check(draft, source, catalog) -> bool:
    """Registry bans stay out of the file. An unknown source is not such a ban."""
    if draft.forbidden:
        return True
    url = (draft.url or "").lower()
    if any(token in url for token in ("ai-generated", "chatgpt.com", "/mirror-reprint")):
        return True
    if source is None:
        return False
    if source.is_candidate and not catalog.activate_candidates:
        return True
    return not source.enabled and not source.is_candidate


def _original_confirmed(draft, source) -> bool:
    if draft.original_url:
        return True
    if source is None:
        return False
    if source.priority == 1:
        return True
    if draft.original_missing:
        return False
    return True


def _where(draft, source) -> str:
    blob = f"{draft.source_name} {draft.url} {draft.title}".lower()
    if source is None and ("t.me/" in (draft.url or "").lower() or "telegram" in blob):
        return ", только анонимный канал"
    if "скриншот" in blob or "screenshot" in blob:
        return ", только скриншот"
    if draft.original_missing or source is None:
        return ", только перепечатка"
    return ""


def _fake_account(draft, catalog) -> bool:
    kind, handle = _account(draft.url)
    if not kind or not handle:
        return False
    known = []
    for source in catalog.sources:
        skind, shandle = _account(source.url)
        if skind == kind and shandle:
            known.append(shandle)
    if any(handle == item or handle.lower() == item.lower() for item in known):
        return False
    return any(_similar_handle(handle, item) for item in known)


def _account(url: str) -> tuple[str, str]:
    from urllib.parse import urlparse

    parsed = urlparse(url or "")
    host = parsed.netloc.lower().removeprefix("www.")
    parts = [part for part in parsed.path.split("/") if part]
    if host in {"x.com", "twitter.com"} and parts and parts[0] not in {"i", "intent", "share", "search"}:
        return "x", parts[0]
    if host == "t.me" and parts:
        handle = parts[1] if parts[0] == "s" and len(parts) > 1 else parts[0]
        if handle not in {"share", "s"}:
            return "tg", handle
    return "", ""


def _similar_handle(found: str, real: str) -> bool:
    left, right = found.lower(), real.lower()
    if not left or not right or left == right:
        return False
    if left in {right + "_official", right + "official", "official" + right}:
        return True
    if abs(len(left) - len(right)) > 1:
        return False
    if len(left) == len(right):
        return sum(a != b for a, b in zip(left, right)) == 1
    short, long = (left, right) if len(left) < len(right) else (right, left)
    index = diff = 0
    for char in long:
        if index < len(short) and short[index] == char:
            index += 1
        else:
            diff += 1
            if diff > 1:
                return False
    return True


def _position_or_name_mismatch(draft, catalog, source) -> bool:
    if source is not None and not draft.original_missing:
        return False
    if draft.person_name and match_person(draft.person_name, catalog.persons) is None:
        return True
    person = match_person(draft.person_name, catalog.persons)
    stated = (draft.position_at_time or "").strip().lower()
    listed = (person.position if person else "").strip().lower()
    if stated and listed and stated not in listed and listed not in stated:
        return True
    return False


def _in_future(moment: datetime | None) -> bool:
    if moment is None:
        return False
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC3)
    return moment > datetime.now(timezone.utc) + timedelta(hours=1)


def _official_doc_without_requisites(text: str) -> bool:
    import re

    if not re.search(r"официальн\w+\s+документ|офіційн\w+\s+документ", text or "", re.IGNORECASE):
        return False
    return re.search(r"(?:№|Nº|No\.?\s*\d)", text or "") is None


def _old_as_new(draft, drafts: list) -> bool:
    import re

    if not re.search(_FRESH, f"{draft.title} {draft.text}", re.IGNORECASE):
        return False
    fragment = quote_fragment(draft.quote or draft.paraphrase or draft.text or "")
    if len(fragment) < 40:
        return False
    current = draft.published_at or draft.statement_at
    if current is None:
        return False
    for other in drafts:
        if other is draft:
            continue
        if not quote_is_substring(fragment, other.quote or other.paraphrase or other.text or ""):
            continue
        earlier = other.published_at or other.statement_at
        if earlier is None:
            continue
        if earlier.tzinfo is None:
            earlier = earlier.replace(tzinfo=UTC3)
        current_cmp = current if current.tzinfo else current.replace(tzinfo=UTC3)
        if earlier.date() < current_cmp.date():
            return True
    return False
