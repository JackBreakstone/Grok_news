from __future__ import annotations

from datetime import datetime, timezone

from news_agent.models import Statement

_MAX = datetime.max.replace(tzinfo=timezone.utc)


def statement_sort_key(statement: Statement) -> tuple:
    """O-5 / file-1 §5.1: archive last, then rank asc, resonance desc, time asc."""
    moment = statement.statement_time or statement.published_at or _MAX
    return (
        1 if statement.is_archive else 0,
        statement.person_rank,
        -statement.resonance,
        moment,
        statement.author_label,
    )


def context_sort_key(statement: Statement) -> tuple:
    """File-1 §5.3: resonance desc, then time asc."""
    moment = statement.statement_time or statement.published_at or _MAX
    return (-statement.resonance, moment, statement.author_label)


def sort_main(statements: list[Statement]) -> list[Statement]:
    return sorted(statements, key=statement_sort_key)


def sort_context(statements: list[Statement]) -> list[Statement]:
    return sorted(statements, key=context_sort_key)


def select_highlights(statements: list[Statement], limit: int = 10) -> list[Statement]:
    """File-1 §2.2. Do not pad if fewer than 7 exist. Never include archive items."""
    pool = [item for item in statements if item.bucket == "main" and not item.is_archive]
    ordered = sorted(pool, key=statement_sort_key)
    return ordered[:limit]
