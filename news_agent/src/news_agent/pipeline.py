from __future__ import annotations

from datetime import datetime, timedelta

from news_agent.models import Statement
from news_agent.rules.channels import source_beats
from news_agent.rules.engine import note_discrepancy, statements_quotes_differ
from news_agent.rules.reliability import compute_reliability
from news_agent.timeutil import UTC3, fmt_ref


def resolve_period(
    since: datetime | None,
    until: datetime | None,
    now: datetime | None = None,
    default_hours: int = 24,
) -> tuple[datetime, datetime]:
    """O-4.1. Default window is 24 hours ending now (UTC+3)."""
    end = until or now or datetime.now(UTC3)
    if end.tzinfo is None:
        end = end.replace(tzinfo=UTC3)
    start = since or (end - timedelta(hours=default_hours))
    if start.tzinfo is None:
        start = start.replace(tzinfo=UTC3)
    return start, end


def _profile(ref) -> dict[str, object]:
    return {
        "hierarchy": ref.hierarchy,
        "is_official_site": ref.is_official_site,
        "is_social": ref.is_social,
    }


def _base(statement: Statement):
    for ref in statement.refs:
        if ref.is_base:
            return ref
    return statement.refs[0]


def _content_len(statement: Statement) -> int:
    ref = _base(statement)
    return len(ref.quote or ref.paraphrase or statement.quote_original or statement.paraphrase_original or "")


def _union_refs(primary: Statement, secondary: Statement, base_url: str) -> list:
    merged: dict[str, object] = {}
    for ref in primary.refs + secondary.refs:
        current = merged.get(ref.url)
        if current is None:
            copied = ref.model_copy(deep=True)
            copied.is_base = copied.url == base_url
            merged[ref.url] = copied
        else:
            if ref.note and ref.note not in (current.note or ""):
                current.note = (current.note + "; " if current.note else "") + ref.note
            current.is_base = current.url == base_url
    return list(merged.values())


def _notes_without_archive(notes: list[str]) -> list[str]:
    return [note for note in notes if not note.startswith("АРХИВ:")]


def merge_statement(existing: Statement | None, incoming: Statement) -> tuple[Statement, list[dict]]:
    """O-3.7 / O-4.5 / O-8.5. Update the same statement instead of duplicating it."""
    if existing is None:
        incoming.reliability = compute_reliability(incoming)
        incoming.resonance = len({ref.url for ref in incoming.refs if ref.url})
        return incoming, []

    old_base = _base(existing)
    new_base = _base(incoming)
    take_new = source_beats(_profile(new_base), _profile(old_base), _content_len(incoming), _content_len(existing))
    updates: list[dict] = []
    if take_new:
        winner = incoming.model_copy(deep=True)
        loser = existing
        replaced = old_base
    else:
        winner = existing.model_copy(deep=True)
        loser = incoming
        replaced = None

    base_url = _base(winner).url
    winner.refs = _union_refs(winner, loser, base_url)
    winner.resonance = len({ref.url for ref in winner.refs if ref.url})
    notes = list(winner.service_notes)
    for note in loser.service_notes:
        if note.startswith("АРХИВ:") and not winner.is_archive:
            continue
        if note not in notes:
            notes.append(note)
    if replaced is not None and replaced.url != base_url:
        operational = (
            "ПЕРВИЧНЫЙ ИСТОЧНИК (ОПЕРАТИВНО): "
            f"{replaced.source_name}, {fmt_ref(replaced.published_at or existing.published_at)}, {replaced.url}"
        )
        if operational not in notes:
            notes.append(operational)
        updates.append(
            {
                "field": "base_source",
                "old_value": replaced.url,
                "new_value": base_url,
                "reason": "two-stage update",
            }
        )
    winner_base = _base(winner)
    other_quotes = []
    for ref in winner.refs:
        if ref.url == winner_base.url:
            continue
        candidate = ref.quote or ref.paraphrase
        if candidate:
            other_quotes.append((ref.source_name, candidate))
    winning_quote = winner.quote_original or winner.paraphrase_original
    for name, candidate in other_quotes:
        if statements_quotes_differ(winning_quote, candidate):
            note = note_discrepancy(winner_base.source_name, name)
            if note not in notes:
                notes.append(note)
    if incoming.refuted or existing.refuted:
        winner.refuted = True
        if not any(note.startswith("ОПРОВЕРГНУТО") for note in notes):
            notes.append("ОПРОВЕРГНУТО: запись сохранена и помечена, не удалена (О-8.5)")
        updates.append({"field": "reliability", "old_value": existing.reliability, "new_value": "ОПРОВЕРГНУТО", "reason": "refutation"})
    winner.not_in_directory = existing.not_in_directory or incoming.not_in_directory
    winner.full_text_unavailable = winner.full_text_unavailable and not (
        take_new and not incoming.full_text_unavailable
    )
    if take_new and not incoming.full_text_unavailable:
        winner.full_text_unavailable = False
        notes = [note for note in notes if not note.startswith("ПОЛНЫЙ ТЕКСТ НЕДОСТУПЕН")]
    winner.service_notes = notes
    winner.reliability = compute_reliability(winner)
    if not take_new and incoming.refuted:
        winner.reliability = "ОПРОВЕРГНУТО"
    return winner, updates
