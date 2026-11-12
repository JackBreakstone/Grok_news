from __future__ import annotations

import re

from news_agent.extraction.quotes import strip_wrapping_quotes
from news_agent.models import ReviewDocument, Statement
from news_agent.nlp.base import detect_language, real_sentences
from news_agent.rules.repeats import classify_prior, note_shorter_prior
from news_agent.rules.sorting import context_sort_key, select_highlights, statement_sort_key
from news_agent.timeutil import fmt_bound, fmt_heading, fmt_hm, fmt_ref, same_utc3_clock

TYPE_LETTER = {"A": "А", "B": "Б", "C": "В"}
_URL = re.compile(r"https?://\S+")
_CONTEXT_LIMIT = 10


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


def _public_note(note: str) -> str:
    """File №1 has no «Карта» section. That line is an internal assembly trace."""
    parts = [part.strip() for part in (note or "").split(";")]
    kept = [part for part in parts if part and not part.lower().startswith("карта:")]
    return "; ".join(kept)


def render_refs(statement: Statement) -> str:
    """O-2.7. Full URLs, no reprinted body."""
    lines = ["**Отсылки:**", ""]
    for ref in statement.refs:
        when = fmt_ref(ref.published_at or statement.statement_time or statement.published_at)
        note = f" — {_public_note(ref.note)}" if _public_note(ref.note) else ""
        lines.append(f"- {ref.source_name}, {when}, {ref.url}{note}")
    if len(lines) == 2:
        lines.append("- источник не указан")
    return "\n".join(lines)


def _clean_desc(text: str) -> str:
    return _URL.sub("", re.sub(r"\s+", " ", text or "")).strip()


def prose_is_russian(text: str) -> bool:
    """File №1 prose is Russian. A short Latin token or Ukrainian spelling is not."""
    letters = [ch for ch in (text or "") if ch.isalpha()]
    if len(letters) < 3:
        return False
    return detect_language(text) == "ru"


def _first_sentences(text: str, count: int = 3) -> str:
    return real_sentences(text, count, limit=420)


def _ru_piece(text: str) -> str:
    cleaned = _clean_desc(text or "")
    if prose_is_russian(cleaned):
        return cleaned
    return ""


def _russian_description(statement: Statement, *, sentences: int = 3) -> str:
    desc = _clean_desc(statement.description)
    if prose_is_russian(desc):
        return _first_sentences(desc, sentences)
    for candidate in (statement.quote_translation, statement.paraphrase_translation):
        cleaned = _clean_desc(candidate or "")
        if prose_is_russian(cleaned):
            return _first_sentences(cleaned, min(sentences, 2))
    if statement.context_required:
        original = _clean_desc(statement.description or statement.quote_original or "")
        if original:
            return _first_sentences(original, 1)
    topic = statement.main_topic_title or "мониторинга"
    if statement.bucket == "context":
        original = _clean_desc(statement.description or statement.headline or "")
        if original:
            return _first_sentences(original, sentences)
        return f"Новость по теме «{topic}». Соответствие правилам отбора не подтверждено."
    return f"Заявление по теме «{topic}»."


def _plain_prose(text: str) -> str:
    cleaned = _clean_desc(text)
    cleaned = re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]+", "", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip(" -—")


def _highlight_body(statement: Statement) -> str:
    """[кто] заявляет [где]. Затем одно-два предложения описания."""
    who = _ru_piece(statement.author_label) or _plain_prose(statement.author_label) or "Источник"
    place = _ru_piece(statement.event_place or "")
    if place and "не установ" in place.lower():
        place = ""
    verb = "сообщает" if statement.material_type == "C" else "заявляет"
    where = f" — {place}" if place else ""
    detail = _first_sentences(_plain_prose(_russian_description(statement)), 2)
    if len(detail) > 280:
        window = detail[:280]
        cut = max(window.rfind(". "), window.rfind("! "), window.rfind("? "))
        if cut >= 40:
            detail = window[: cut + 1].strip()
        else:
            detail = window.rsplit(" ", 1)[0].rstrip(" ,;:") + "…"
    lead = f"{who} {verb}{where}."
    if not detail:
        return lead
    return f"{lead} {detail}"


def _russian_headline(statement: Statement) -> str:
    headline = _clean_desc(statement.headline)
    if prose_is_russian(headline):
        return headline
    return _first_sentences(_russian_description(statement, sentences=1), 1)[:180]


def _quote_block(text: str) -> str:
    inner = strip_wrapping_quotes(text).strip()
    return f"«{inner}»"


def render_speech(statement: Statement) -> str:
    """O-6.2 quotes only for real type A/B speech. The original stays under a disclosure; everything else is Russian."""
    lines = ["**ПРЯМАЯ РЕЧЬ (перевод):**", ""]
    if statement.material_type == "C":
        shown = statement.paraphrase_translation or ""
        if statement.language == "ru":
            shown = statement.paraphrase_translation or statement.paraphrase_original or ""
        if shown and prose_is_russian(shown):
            lines.append(f"ПЕРЕСКАЗ: {statement.media_name} — {strip_wrapping_quotes(shown)}")
        else:
            lines.append(
                f"ПЕРЕСКАЗ: {statement.media_name} — текст пересказа не подтверждён источником и не приводится."
            )
        original = statement.paraphrase_original or ""
        if statement.language != "ru" and original and shown and prose_is_russian(shown):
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
    visible = ""
    if statement.language == "ru" and prose_is_russian(statement.quote_original):
        visible = statement.quote_original
    elif statement.quote_translation and prose_is_russian(statement.quote_translation):
        visible = statement.quote_translation
    if visible:
        lines.append(_quote_block(visible))
    elif statement.language == "ru":
        lines.append("ЦИТАТА НЕ ПРИВОДИТСЯ: фрагмент не подтверждён текстом источника.")
    else:
        lines.append("ПЕРЕВОД НЕ ВЫПОЛНЕН")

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
    event_type = _ru_piece(statement.event_type) or "заявление"
    place_bits = [bit for bit in (_ru_piece(statement.event_place), _ru_piece(statement.event_occasion)) if bit]
    place = ", ".join(place_bits)
    body = f"{event_type} — {place}" if place else event_type
    if statement.date_unknown:
        body = f"ДАТА ВЫСКАЗЫВАНИЯ НЕ УСТАНОВЛЕНА. {body}"
    if (
        statement.statement_time
        and statement.original_tz_label
        and not same_utc3_clock(statement.statement_time)
    ):
        local = statement.statement_time.strftime("%H:%M")
        body += f" ({local}, {statement.original_tz_label})"
    trigger = _ru_piece(statement.event_trigger or "")
    if trigger:
        body += f". Триггер: {trigger}"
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
        text = statement.paraphrase_translation or (statement.paraphrase_original if statement.language == "ru" else "")
        if text and prose_is_russian(text):
            return f"ПЕРЕСКАЗ: {statement.media_name} — {strip_wrapping_quotes(text)}"
        return "Пересказ не подтверждён текстом источника."
    if not statement.quote_valid:
        return "Цитата не приводится: фрагмент не подтверждён текстом источника."
    if statement.language == "ru" and prose_is_russian(statement.quote_original or ""):
        return strip_wrapping_quotes(statement.quote_original or "")
    if statement.quote_translation and prose_is_russian(statement.quote_translation):
        return strip_wrapping_quotes(statement.quote_translation)
    return "ПЕРЕВОД НЕ ВЫПОЛНЕН"


def _clock(statement: Statement):
    return statement.statement_time or statement.published_at


def render_statement_block(statement: Statement, anchor: str) -> str:
    clock = _clock(statement)
    lines = [
        f'<a id="{anchor}"></a>',
        "",
        f"### [{fmt_heading(clock)}] — {statement.author_label} — {_russian_headline(statement)}",
        "",
        f"**Событие:** {_event_line(statement)}",
        "",
        f"**Тема:** {_topic_line(statement)}",
        "",
        f"**Тип материала:** {TYPE_LETTER[statement.material_type]}",
        "",
        f"**Достоверность:** {statement.reliability}",
        "",
        f"**Описание:** {_russian_description(statement)}",
        "",
        render_speech(statement),
        "",
        render_refs(statement),
        "",
        f"**Служебное:** {_public_note('; '.join(statement.service_notes)) or '—'}",
    ]
    return "\n".join(lines)


def _context_block(statement: Statement) -> str:
    """File №1 §4.3. A short note, only for a case the rules name."""
    clock = _clock(statement)
    author = _ru_piece(statement.author_label) or statement.author_label or "Источник"
    headline = _russian_headline(statement) or "Сообщение по теме мониторинга"
    reason = (statement.context_reason or "").strip() or "а — сообщение по теме мониторинга"
    prose = _first_sentences(_russian_description(statement, sentences=2), 2)
    ref = statement.refs[0] if statement.refs else None
    when = fmt_ref(ref.published_at) if ref and ref.published_at else fmt_heading(clock)
    source = ref.source_name if ref and ref.source_name else author
    link = ref.url if ref and ref.url else "Источник не указан."
    lines = [
        f"### [{fmt_heading(clock)}] — {author} — {headline}",
        "",
        f"**Причина включения:** {reason}",
        "",
        f"**Описание:** {prose or 'Краткое содержание в источнике не выделено.'}",
        "",
    ]
    quote = (statement.context_quote or "").strip()
    if quote and statement.material_type != "C":
        lines.extend([f"**Цитата (если есть):** «{strip_wrapping_quotes(quote)}»", ""])
    lines.append(f"**Ссылка:** {source}, {when}, {link}")
    return "\n".join(lines)


def render_review(
    statements: list[Statement],
    since,
    until,
    truncated_context: int = 0,
    withheld: list[str] | None = None,
    priors: list[dict] | None = None,
) -> ReviewDocument:
    title = f"Обзор [{fmt_bound(since)} - {fmt_bound(until)}]"
    main = [item for item in statements if item.bucket == "main"]
    context = [item for item in statements if item.bucket == "context"]
    known: list[tuple[Statement, str]] = []
    fresh_main: list[Statement] = []
    for item in main:
        kind, prior = classify_prior(item, priors or [])
        if kind in {"same", "fuller"} and prior is not None:
            known.append((item, str(prior["review"])))
        else:
            if kind == "shorter" and prior is not None:
                note_shorter_prior(item, prior)
            fresh_main.append(item)
    fresh_context: list[Statement] = []
    for item in context:
        kind, prior = classify_prior(item, priors or [])
        if kind in {"same", "fuller"} and prior is not None:
            known.append((item, str(prior["review"])))
        else:
            if kind == "shorter" and prior is not None:
                note_shorter_prior(item, prior)
            fresh_context.append(item)
    context_sorted = sorted(fresh_context, key=context_sort_key)
    required = [item for item in context_sorted if item.context_required]
    ordinary = [item for item in context_sorted if not item.context_required]
    dropped_context = 0
    if len(ordinary) > _CONTEXT_LIMIT:
        dropped_context = len(ordinary) - _CONTEXT_LIMIT
        ordinary = ordinary[:_CONTEXT_LIMIT]
    context_sorted = sorted(ordinary + required, key=context_sort_key)
    if not fresh_main and not context_sorted and not known:
        phrase = (
            f"За период [{fmt_bound(since)} - {fmt_bound(until)}] "
            "высказываний, соответствующих правилам отбора, не обнаружено"
        )
        markdown = f"# {title}\n\n{phrase}\n"
        return _attach_withheld(
            ReviewDocument(
                title=title,
                since=since,
                until=until,
                empty=True,
                empty_phrase=phrase,
                markdown=markdown,
                truncated_context=truncated_context + dropped_context,
            ),
            withheld,
        )

    highlights = select_highlights(fresh_main, limit=max(len(fresh_main), 1))
    groups = group_statements(fresh_main)
    body_parts: list[str] = []
    structured_groups: list[dict] = []
    anchors: dict[int, str] = {}
    number = 1
    for group in groups:
        show_header = len(group) >= 2
        header = None
        if show_header:
            lead_time = min((_clock(item) for item in group if _clock(item)), default=None)
            event_title = _ru_piece(group[0].event_title) or "Событие"
            event_description = _ru_piece(_clean_desc(group[0].event_description))
            header = f"> Событие: {event_title}, {fmt_heading(lead_time)}"
            if event_description:
                header += f" — {event_description}"
            body_parts.append(header)
            body_parts.append("")
        blocks = []
        for statement in group:
            anchor = f"b{number}"
            anchors[id(statement)] = anchor
            body_parts.append(render_statement_block(statement, anchor))
            body_parts.append("")
            blocks.append(
                {
                    "anchor": anchor,
                    "author": statement.author_label,
                    "headline": _russian_headline(statement),
                    "time": fmt_hm(_clock(statement)),
                    "stamp": fmt_heading(_clock(statement)),
                    "reliability": statement.reliability,
                    "type": TYPE_LETTER[statement.material_type],
                    "topic": _topic_line(statement),
                    "description": _russian_description(statement),
                    "rank": statement.person_rank,
                    "country": statement.country,
                    "archive": statement.is_archive,
                    "speech": _speech_preview(statement),
                    "original": statement.quote_original or statement.paraphrase_original or "",
                    "language": statement.language,
                    "service": _public_note("; ".join(statement.service_notes)) or "—",
                    "event": _event_line(statement),
                    "refs": [ref.url for ref in statement.refs],
                }
            )
            number += 1
        structured_groups.append(
            {
                "header": header,
                "event_title": _ru_piece(group[0].event_title) or "Событие",
                "blocks": blocks,
            }
        )

    highlight_lines = []
    for item in highlights:
        anchor = anchors.get(id(item), "")
        text = _highlight_body(item)
        jump = f" [к разделу](#{anchor})" if anchor else ""
        highlight_lines.append(f"- [{fmt_hm(_clock(item))}] — {text}{jump}")

    parts = [f"# {title}", ""]
    if highlight_lines:
        parts.extend(["## Главное за период", "", "\n".join(highlight_lines), ""])
    if body_parts:
        parts.extend(["\n".join(body_parts).rstrip(), ""])
    if known:
        parts.extend(["## Уже было", ""])
        for statement, review in known:
            who = _ru_piece(statement.author_label) or statement.author_label
            parts.append(f"- [{fmt_hm(_clock(statement))}] — {who}. Уже было в обзоре {review}.")
        parts.append("")
    additional_structs = []
    if context_sorted:
        parts.extend(["## Дополнительный контекст", ""])
        for statement in context_sorted:
            parts.append(_context_block(statement))
            parts.append("")
            ref = statement.refs[0] if statement.refs else None
            additional_structs.append(
                {
                    "author": statement.author_label,
                    "headline": _russian_headline(statement),
                    "reason": statement.context_reason,
                    "description": _first_sentences(_russian_description(statement), 3),
                    "time": fmt_heading(_clock(statement)),
                    "quote": "",
                    "link": ref.url if ref and ref.url else "",
                }
            )
    markdown = "\n".join(parts).rstrip() + "\n"
    return _attach_withheld(
        ReviewDocument(
            title=title,
            since=since,
            until=until,
            empty=False,
            highlights=[
                {"time": fmt_hm(_clock(item)), "text": _highlight_body(item)} for item in highlights
            ],  # type: ignore[list-item]
            toc=[],
            groups=structured_groups,
            additional=additional_structs,
            markdown=markdown,
            truncated_context=dropped_context,
        ),
        withheld,
    )


def _attach_withheld(document: ReviewDocument, withheld: list[str] | None) -> ReviewDocument:
    lines = [line.strip() for line in (withheld or []) if line and line.strip()]
    document.withheld = lines
    if not lines:
        return document
    section = "\n".join(["## Найдено, но не включено", "", *lines, ""])
    document.markdown = document.markdown.rstrip() + "\n\n" + section
    if not document.markdown.endswith("\n"):
        document.markdown += "\n"
    return document
