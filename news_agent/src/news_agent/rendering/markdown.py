from __future__ import annotations

import re

from news_agent.extraction.quotes import strip_wrapping_quotes
from news_agent.models import ReviewDocument, Statement
from news_agent.rules.sorting import context_sort_key, select_highlights, statement_sort_key
from news_agent.timeutil import fmt_bound, fmt_heading, fmt_hm, fmt_ref, same_utc3_clock

TYPE_LETTER = {"A": "А", "B": "Б", "C": "В"}
_URL = re.compile(r"https?://\S+")


def group_statements(statements: list[Statement]) -> list[list[Statement]]:
    """O-5.3 / file-1 §6. Speakers of one event stay together; groups follow §5.1 via their lead item."""
    buckets: dict[str, list[Statement]] = {}
    for statement in statements:
        if statement.bucket != "main":
            continue
        buckets.setdefault(statement.event_key, []).append(statement)

    def group_key(event_key: str) -> tuple:
        lead = min(buckets[event_key], key=statement_sort_key)
        return statement_sort_key(lead)

    groups: list[list[Statement]] = []
    for event_key in sorted(buckets, key=group_key):
        groups.append(sorted(buckets[event_key], key=statement_sort_key))
    return groups


def render_refs(statement: Statement) -> str:
    """O-2.7. Full URLs, no reprinted body."""
    lines = ["**Отсылки:**", ""]
    for ref in statement.refs:
        when = fmt_ref(ref.published_at or statement.statement_time or statement.published_at)
        note = f" — {ref.note}" if ref.note else ""
        lines.append(f"- {ref.source_name}, {when}, {ref.url}{note}")
    if len(lines) == 2:
        lines.append("- источник не указан")
    return "\n".join(lines)


def _clean_desc(text: str) -> str:
    return _URL.sub("", text).replace("  ", " ").strip()


def _quote_block(text: str) -> str:
    inner = strip_wrapping_quotes(text).strip()
    return f"«{inner}»"


def render_speech(statement: Statement) -> str:
    """O-6.2 quotes only for real type A/B speech. O-6.4 original under a disclosure, omitted for Russian."""
    lines = ["**ПРЯМАЯ РЕЧЬ (перевод):**", ""]
    if statement.material_type == "C":
        if statement.translation_missing or not (statement.paraphrase_translation or statement.paraphrase_original):
            lines.append(
                f"ПЕРЕСКАЗ: {statement.media_name} — текст пересказа не подтверждён источником и не приводится."
            )
        else:
            shown = statement.paraphrase_translation or statement.paraphrase_original or ""
            lines.append(f"ПЕРЕСКАЗ: {statement.media_name} — {strip_wrapping_quotes(shown)}")
        original = statement.paraphrase_original or ""
        if statement.language != "ru" and original and statement.paraphrase_translation:
            lines.extend(
                [
                    "",
                    "<details><summary>ПРЯМАЯ РЕЧЬ (оригинал)</summary>",
                    "",
                    f"ПЕРЕСКАЗ: {statement.media_name} — {strip_wrapping_quotes(original)}",
                    "",
                    "</details>",
                ]
            )
        return "\n".join(lines)

    if not statement.quote_valid or not statement.quote_original:
        lines.append("ЦИТАТА НЕ ПРИВОДИТСЯ: фрагмент не подтверждён текстом источника.")
        return "\n".join(lines)

    if statement.translation_official:
        lines.append("ОФИЦИАЛЬНЫЙ ПЕРЕВОД")
        lines.append("")
    if statement.translation_literal:
        lines.append("БУКВАЛЬНО")
        lines.append("")
    if statement.translation_missing or not statement.quote_translation:
        lines.append("ПЕРЕВОД НЕ ВЫПОЛНЕН")
    else:
        lines.append(_quote_block(statement.quote_translation))

    if statement.language != "ru":
        lines.extend(
            [
                "",
                "<details><summary>ПРЯМАЯ РЕЧЬ (оригинал)</summary>",
                "",
                _quote_block(statement.quote_original),
                "",
                "</details>",
            ]
        )
    return "\n".join(lines)


def _event_line(statement: Statement) -> str:
    place_bits = [bit for bit in (statement.event_place, statement.event_occasion) if bit]
    place = ", ".join(place_bits)
    body = f"{statement.event_type} — {place}" if place else statement.event_type
    if statement.date_unknown:
        body = f"ДАТА ВЫСКАЗЫВАНИЯ НЕ УСТАНОВЛЕНА. {body}"
    if (
        statement.statement_time
        and statement.original_tz_label
        and not same_utc3_clock(statement.statement_time)
    ):
        local = statement.statement_time.strftime("%H:%M")
        body += f" ({local}, {statement.original_tz_label})"
    if statement.event_trigger:
        body += f". Триггер: {statement.event_trigger}"
    return body


def _topic_line(statement: Statement) -> str:
    if statement.outside_topic or not statement.main_topic:
        topic = "ВНЕ СПИСКА ТЕМ"
    else:
        topic = f"{statement.main_topic} {statement.main_topic_title}".strip()
    tags = ", ".join(statement.tags) if statement.tags else "—"
    return f"{topic} / теги: {tags}"


def _speech_preview(statement: Statement) -> str:
    if statement.material_type == "C":
        text = statement.paraphrase_translation or statement.paraphrase_original or ""
        if not text:
            return "Пересказ не подтверждён текстом источника."
        return f"ПЕРЕСКАЗ: {statement.media_name} — {strip_wrapping_quotes(text)}"
    if not statement.quote_valid or not statement.quote_translation:
        if statement.translation_missing:
            return "ПЕРЕВОД НЕ ВЫПОЛНЕН"
        return "Цитата не приводится: фрагмент не подтверждён текстом источника."
    return strip_wrapping_quotes(statement.quote_translation)


def _clock(statement: Statement):
    return statement.statement_time or statement.published_at


def render_statement_block(statement: Statement, anchor: str) -> str:
    clock = _clock(statement)
    lines = [
        f'<a id="{anchor}"></a>',
        "",
        f"### [{fmt_heading(clock)}] — {statement.author_label} — {statement.headline}",
        "",
        f"**Событие:** {_event_line(statement)}",
        "",
        f"**Тема:** {_topic_line(statement)}",
        "",
        f"**Тип материала:** {TYPE_LETTER[statement.material_type]}",
        "",
        f"**Достоверность:** {statement.reliability}",
        "",
        f"**Описание:** {_clean_desc(statement.description)}",
        "",
        render_speech(statement),
        "",
        render_refs(statement),
        "",
        f"**Служебное:** {'; '.join(statement.service_notes) if statement.service_notes else '—'}",
    ]
    return "\n".join(lines)


def _context_block(statement: Statement) -> str:
    clock = _clock(statement)
    quote = "—"
    if statement.context_quote and statement.material_type != "C" and statement.author_label != "АНОНИМ":
        quote = _quote_block(statement.context_quote)
    ref = statement.refs[0] if statement.refs else None
    if ref:
        link = f"{ref.source_name}, {fmt_ref(ref.published_at or clock)}, {ref.url}"
    else:
        link = "источник не указан"
    return "\n".join(
        [
            f"### [{fmt_heading(clock)}] — {statement.author_label} — {statement.headline}",
            "",
            f"**Причина включения:** {statement.context_reason or 'а — значимо для мониторинга'}",
            "",
            f"**Описание:** {_clean_desc(statement.description)}",
            "",
            f"**Цитата (если есть):** {quote}",
            "",
            f"**Ссылка:** {link}",
        ]
    )


def render_review(statements: list[Statement], since, until, truncated_context: int = 0) -> ReviewDocument:
    title = f"Обзор [{fmt_bound(since)} - {fmt_bound(until)}]"
    main = [item for item in statements if item.bucket == "main"]
    context = [item for item in statements if item.bucket == "context"]
    context_sorted = sorted(context, key=context_sort_key)
    dropped_context = 0
    if len(context_sorted) > 10:
        dropped_context = len(context_sorted) - 10
        context_sorted = context_sorted[:10]
    if not main and not context_sorted:
        phrase = (
            f"За период [{fmt_bound(since)} - {fmt_bound(until)}] "
            "высказываний, соответствующих правилам отбора, не обнаружено"
        )
        markdown = f"# {title}\n\n{phrase}\n"
        return ReviewDocument(
            title=title,
            since=since,
            until=until,
            empty=True,
            empty_phrase=phrase,
            markdown=markdown,
            truncated_context=truncated_context + dropped_context,
        )

    highlights = select_highlights(main, limit=10)
    highlight_lines = [
        f"- [{fmt_hm(_clock(item))}] — {_clean_desc(item.description)}" for item in highlights
    ]
    groups = group_statements(main)
    toc_lines: list[str] = []
    body_parts: list[str] = []
    structured_groups: list[dict] = []
    number = 1
    for group in groups:
        show_header = len(group) >= 2
        header = None
        if show_header:
            lead_time = min((_clock(item) for item in group if _clock(item)), default=None)
            header = (
                f"> Событие: {group[0].event_title}, {fmt_heading(lead_time)} — "
                f"{_clean_desc(group[0].event_description)}"
            )
            body_parts.append(header)
            body_parts.append("")
        blocks = []
        for statement in group:
            anchor = f"b{number}"
            toc_lines.append(
                f"{number}. [{fmt_hm(_clock(statement))}] — {statement.author_label} — "
                f"{statement.headline} → [#{anchor}](#{anchor})"
            )
            body_parts.append(render_statement_block(statement, anchor))
            body_parts.append("")
            blocks.append(
                {
                    "anchor": anchor,
                    "author": statement.author_label,
                    "headline": statement.headline,
                    "time": fmt_hm(_clock(statement)),
                    "stamp": fmt_heading(_clock(statement)),
                    "reliability": statement.reliability,
                    "type": TYPE_LETTER[statement.material_type],
                    "topic": _topic_line(statement),
                    "description": statement.description,
                    "rank": statement.person_rank,
                    "country": statement.country,
                    "archive": statement.is_archive,
                    "speech": _speech_preview(statement),
                    "original": statement.quote_original or statement.paraphrase_original or "",
                    "language": statement.language,
                    "service": "; ".join(statement.service_notes) if statement.service_notes else "—",
                    "event": _event_line(statement),
                    "refs": [ref.url for ref in statement.refs],
                }
            )
            number += 1
        structured_groups.append(
            {
                "header": header,
                "event_title": group[0].event_title,
                "blocks": blocks,
            }
        )

    parts = [f"# {title}", ""]
    if highlight_lines:
        parts.extend(["## Главное за период", "", "\n".join(highlight_lines), ""])
    if toc_lines:
        parts.extend(
            [
                "<details><summary>Оглавление</summary>",
                "",
                "\n".join(toc_lines),
                "",
                "</details>",
                "",
            ]
        )
    if body_parts:
        parts.extend(["\n".join(body_parts).rstrip(), ""])
    additional_structs = []
    if context_sorted:
        parts.extend(["## Дополнительный контекст", ""])
        for statement in context_sorted:
            parts.append(_context_block(statement))
            parts.append("")
            clock = _clock(statement)
            extra_quote = ""
            if statement.context_quote and statement.material_type != "C" and statement.author_label != "АНОНИМ":
                extra_quote = strip_wrapping_quotes(statement.context_quote)
            ref = statement.refs[0] if statement.refs else None
            if ref:
                extra_link = f"{ref.source_name}, {fmt_ref(ref.published_at or clock)}, {ref.url}"
            else:
                extra_link = "источник не указан"
            additional_structs.append(
                {
                    "author": statement.author_label,
                    "headline": statement.headline,
                    "reason": statement.context_reason,
                    "description": statement.description,
                    "time": fmt_heading(clock),
                    "quote": extra_quote,
                    "link": extra_link,
                }
            )
        if dropped_context:
            parts.append(
                "**Служебное приложение:** "
                f"отброшено пунктов дополнительного контекста: {dropped_context} "
                "(лимит 10, отбор по резонансности)."
            )
            parts.append("")
    markdown = "\n".join(parts).rstrip() + "\n"
    return ReviewDocument(
        title=title,
        since=since,
        until=until,
        empty=False,
        highlights=[{"time": fmt_hm(_clock(item)), "text": _clean_desc(item.description)} for item in highlights],  # type: ignore[list-item]
        toc=[{"line": line} for line in toc_lines],
        groups=structured_groups,
        additional=additional_structs,
        markdown=markdown,
        truncated_context=dropped_context,
    )
