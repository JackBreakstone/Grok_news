from __future__ import annotations

from news_agent.extraction.quotes import norm_ws, quote_is_substring
from news_agent.models import Draft


def quotes_compatible(left: str | None, right: str | None) -> bool:
    a = norm_ws(left)
    b = norm_ws(right)
    if not a or not b:
        return True
    return a == b or a in b or b in a


def validate_quote(quote: str | None, source_text: str) -> tuple[bool, str | None]:
    if not quote:
        return False, None
    if quote_is_substring(quote, source_text):
        return True, None
    return False, "ЦИТАТА НЕ ПОДТВЕРЖДЕНА: фрагмент не найден в тексте источника"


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
            ok, _reason = validate_quote(part.quote, part.text)
            if not ok:
                all_valid = False
                break
            valid_bits.append((part.quote or "").strip())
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
            base.quote_valid = False
            base.quote = None
            base.quote_rejected_reason = "ЦИТАТА НЕ ПОДТВЕРЖДЕНА: фрагмент склейки не найден в тексте источника"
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
