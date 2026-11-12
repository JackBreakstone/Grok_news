"""Rebuild one event's direct speech from verbatim fragments. Nothing is invented.

A word enters the quote only when it already stands in a collected text.
Fragments from another event, another day, or a paraphrase are not joined.
"""

from __future__ import annotations

from news_agent.extraction.quotes import norm_ws, quote_is_substring
from news_agent.timeutil import UTC3, fmt_ref


def reconstruct_quotes(drafts: list, catalog) -> list:
    groups: dict[tuple, list] = {}
    loose: list = []
    for draft in drafts:
        key = _group_key(draft)
        if key is None:
            _remember(draft, [draft])
            loose.append(draft)
        else:
            groups.setdefault(key, []).append(draft)
    merged: list = []
    for members in groups.values():
        merged.extend(_reconcile(members, catalog))
    return loose + merged


def _group_key(draft) -> tuple | None:
    """Same supplied event stays together. Without one, the same speaker on the same day can still be joined — but only where the words overlap."""
    who = (draft.person_name or draft.organ_name or "").strip().lower()
    speech = (draft.quote or "").strip()
    if not who or not speech:
        return None
    event = (draft.event_key or "").strip()
    if event:
        return ("event", who, event)
    day = _day(draft)
    if day is None:
        return None
    return ("day", who, day)


def _reconcile(members: list, catalog) -> list:
    by_day: dict = {}
    for draft in members:
        by_day.setdefault(_day(draft), []).append(draft)
    output: list = []
    for cluster in by_day.values():
        output.extend(_one_cluster(cluster, catalog))
    return output


def _one_cluster(cluster: list, catalog) -> list:
    quotes = []
    rest = []
    for draft in cluster:
        hint = (draft.material_hint or "").upper()
        speech = draft.quote or ""
        if hint == "C" or not speech or not quote_is_substring(speech, draft.text or ""):
            _remember(draft, [draft])
            rest.append(draft)
            continue
        quotes.append(draft)
    if len(quotes) <= 1:
        for draft in quotes:
            _remember(draft, [draft])
        return quotes + rest

    base = min(quotes, key=lambda item: (_rank(item, catalog), -len(item.quote or "")))
    nested = [base]
    for other in quotes:
        if other is base:
            continue
        contains_base = quote_is_substring(base.quote, other.quote)
        inside_base = quote_is_substring(other.quote, base.quote)
        if contains_base and len(other.quote or "") > len(base.quote or "") and quote_is_substring(other.quote, other.text or ""):
            base.quote = other.quote
            if not quote_is_substring(base.quote, base.text or ""):
                base.quote_valid = True
                base.stitched = True
                base.text = (base.text or "") + "\n\n" + (other.text or "")
            nested.append(other)
        elif inside_base or contains_base:
            nested.append(other)
        else:
            _remember(other, [other])
    if len(nested) > 1:
        anchor = next((item.event_key for item in nested if item.event_key), "")
        if not anchor:
            who = (base.person_name or base.organ_name or "").strip().lower()
            anchor = f"joined-{who}-{norm_ws(base.quote or '')[:48]}"
        for item in nested:
            if not item.event_key:
                item.event_key = anchor
        from news_agent.extraction.quotes import join_overlapping

        joined = join_overlapping(base.quote or "", [item.quote or "" for item in nested])
        if joined and norm_ws(base.quote or "") in joined and len(joined) >= len(norm_ws(base.quote or "")) + 20:
            base.quote = joined
            base.quote_valid = True
            base.stitched = True
            if not quote_is_substring(joined, base.text or ""):
                base.text = ((base.text or "").rstrip() + "\n\n" + joined).strip()
            note = "СКЛЕЙКА: фрагменты одной речи из нескольких публикаций, дословно"
            if note not in (base.ref_note or ""):
                base.ref_note = (base.ref_note + "; " if base.ref_note else "") + note
    _remember(base, nested)
    for other in nested:
        if other is not base and not other.source_map:
            _remember(other, [other])
    return quotes + rest


def _remember(draft, parts: list) -> None:
    rows = []
    seen = set()
    for part in parts:
        speech = (part.quote or "").strip()
        if not speech or not quote_is_substring(speech, part.text or draft.text or ""):
            continue
        key = (speech, part.url)
        if key in seen:
            continue
        seen.add(key)
        rows.append(_row(part, speech))
    if not rows and (draft.quote or "").strip() and quote_is_substring(draft.quote, draft.text or ""):
        rows.append(_row(draft, draft.quote.strip()))
    draft.source_map = rows


def _row(draft, speech: str) -> dict:
    hint = (draft.material_hint or "A").upper()
    kind = hint if hint in {"A", "B", "C"} else "A"
    return {
        "fragment": norm_ws(speech),
        "source": draft.source_name or "источник",
        "type": kind,
        "time": fmt_ref(draft.statement_at or draft.published_at),
        "url": draft.url or "",
    }


def _day(draft):
    moment = draft.statement_at or draft.published_at
    if moment is None:
        return None
    if moment.tzinfo is not None:
        moment = moment.astimezone(UTC3)
    return moment.date()


def _rank(draft, catalog) -> int:
    from news_agent.rules.channels import channel_profile
    from news_agent.rules.engine import find_source

    hint = (draft.hierarchy_hint or "").lower()
    if hint == "transcript" or draft.original_url:
        return 1
    if draft.transcript_mark or hint == "video":
        return 2
    source = find_source(catalog, draft)
    profile = channel_profile(source, draft.hierarchy_hint, draft.url)
    material = (draft.material_hint or "").upper()
    if profile.get("is_official_site"):
        return 1
    if material == "B":
        return 4
    if material == "C":
        return 6
    if profile.get("is_social"):
        return 3
    return 5
