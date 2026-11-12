from __future__ import annotations

import re

from news_agent.extraction.quotes import is_cut_off, is_news_listing, norm_ws, quote_is_substring
from news_agent.models import Draft

_SERIAL_END = re.compile(r"\((?P<n>\d{1,2})\s*/\s*(?P<total>\d{1,2})\)\s*$")


def quotes_compatible(left: str | None, right: str | None) -> bool:
    a = norm_ws(left)
    b = norm_ws(right)
    if not a or not b:
        return True
    return a == b or a in b or b in a


def validate_quote(quote: str | None, source_text: str) -> tuple[bool, str | None]:
    if not quote:
        return False, None
    if is_news_listing(quote):
        return False, "ЦИТАТА НЕ ПОДТВЕРЖДЕНА: в один фрагмент попали разные сообщения"
    if is_cut_off(quote):
        return False, "ПОЛНЫЙ ТЕКСТ НЕДОСТУПЕН: в источнике речь обрывается"
    if quote_is_substring(quote, source_text):
        return True, None
    return False, "ЦИТАТА НЕ ПОДТВЕРЖДЕНА: фрагмент не найден в тексте источника"


def _serial_marker(draft: Draft) -> tuple[int, int, str] | None:
    """(n/m) at the end of a post is a part marker, not the end of the speech."""
    for sample in (draft.text, draft.quote):
        lines = [line.strip() for line in (sample or "").splitlines() if line.strip()]
        if not lines:
            continue
        match = _SERIAL_END.search(lines[-1])
        if not match:
            continue
        index = int(match.group("n"))
        total = int(match.group("total"))
        if not (1 <= index <= total <= 12):
            continue
        caption = _SERIAL_END.sub("", lines[-1]).strip(" \t.—–-")
        return index, total, caption
    return None


def mark_serial_parts(drafts: list[Draft]) -> list[Draft]:
    """Posts of one speaker that end in (1/3), (2/3), (3/3) are one speech.

    A different closing line is a different speech. A missing part is noted and not invented.
    A part that has no monitoring topic of its own keeps the topic of the series.
    """
    buckets: dict[tuple, list[tuple[Draft, int, int]]] = {}
    for draft in drafts:
        marker = _serial_marker(draft)
        if marker is None:
            continue
        index, total, caption = marker
        who = (draft.person_name or draft.organ_name or "").strip()
        if not who:
            continue
        moment = draft.published_at or draft.statement_at
        day = moment.date().isoformat() if moment is not None else ""
        key = (who.lower(), total, norm_ws(caption).lower()[:80], day)
        buckets.setdefault(key, []).append((draft, index, total))
    for key, members in buckets.items():
        who, total, caption, day = key
        event = f"serial-{who}-{total}-{day}-{caption}"
        present = {index for _, index, _ in members}
        missing = [index for index in range(1, total + 1) if index not in present]
        note = ""
        if missing:
            listed = ", ".join(f"{index}/{total}" for index in missing)
            note = f"СКЛЕЙКА: частей {listed} в собранных источниках нет; недостающий текст не дописывается"
        topics: list[str] = []
        for draft, _index, _total in members:
            for topic in draft.topics or []:
                if topic not in topics:
                    topics.append(topic)
        if not topics:
            blob = "\n".join(f"{item.text or ''}\n{item.quote or ''}" for item, _index, _total in members)
            from news_agent.rules.topics import classify_topics, mentions_subject

            if mentions_subject(blob):
                topics = classify_topics(blob)
        for draft, index, total in members:
            draft.thread_index = index
            draft.thread_total = total
            draft.event_key = event
            if topics and not draft.topics:
                draft.topics = list(topics)
            if note and note not in (draft.ref_note or ""):
                draft.ref_note = (draft.ref_note + "; " if draft.ref_note else "") + note
    return drafts


def _part_speech(part: Draft) -> str:
    speech = (part.quote or "").strip()
    if speech:
        return speech
    candidate = (part.text or "").strip()
    if 20 <= len(candidate) <= 20000:
        return candidate
    return ""


def stitch_threads(drafts: list[Draft]) -> list[Draft]:
    """O-6.6 joins a numbered thread of one event. O-6.7 leaves different events apart."""
    groups: dict[tuple, list[Draft]] = {}
    passthrough: list[Draft] = []
    for draft in drafts:
        if draft.thread_total and draft.thread_index and draft.event_key and (draft.person_name or draft.organ_name):
            key = (draft.person_name or "", draft.organ_name or "", draft.event_key, draft.thread_total)
            groups.setdefault(key, []).append(draft)
        else:
            passthrough.append(draft)

    stitched: list[Draft] = []
    for parts in groups.values():
        ordered = sorted(parts, key=lambda item: item.thread_index or 0)
        if len(ordered) == 1:
            passthrough.append(ordered[0])
            continue
        valid_bits: list[str] = []
        all_valid = True
        for part in ordered:
            speech = _part_speech(part)
            ok, _reason = validate_quote(speech, part.text or speech)
            if not ok:
                all_valid = False
                break
            valid_bits.append(speech)
        base = ordered[0].model_copy(deep=True)
        if all_valid:
            base.quote = "\n\n".join(valid_bits)
            base.quote_valid = True
            base.quote_rejected_reason = None
            base.stitched = True
            base.stitch_parts = valid_bits
            if all(part.translation for part in ordered):
                base.translation = "\n\n".join(part.translation or "" for part in ordered)
            else:
                base.translation = None
        else:
            base.quote_valid = False
            base.quote = None
            base.quote_rejected_reason = "ЦИТАТА НЕ ПОДТВЕРЖДЕНА: фрагмент склейки не найден в тексте источника"
        topics: list[str] = []
        for part in ordered:
            for topic in part.topics or []:
                if topic not in topics:
                    topics.append(topic)
        if topics:
            base.topics = topics
        base.text = "\n\n".join(part.text for part in ordered)
        base.item_id = "+".join(part.item_id for part in ordered)
        base.sibling_refs = [
            {
                "source_name": part.source_name,
                "source_url": part.source_url,
                "url": part.url,
                "published_at": part.published_at.isoformat() if part.published_at else None,
                "note": f"часть {part.thread_index}/{part.thread_total}",
                "quote": part.quote,
            }
            for part in ordered[1:]
        ]
        order = ", ".join(str(part.thread_index) for part in ordered)
        base.ref_note = (base.ref_note + "; " if base.ref_note else "") + f"СКЛЕЙКА: части {order} одного события"
        base.thread_index = None
        stitched.append(base)
    return passthrough + stitched
