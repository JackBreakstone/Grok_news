from __future__ import annotations

import re

from news_agent.extraction.quotes import quote_is_substring, strip_wrapping_quotes
from news_agent.models import Draft
from news_agent.timeutil import parse_dt

_QUOTE_RE = re.compile(r"«([^»]{12,})»|“([^”]{12,})”|\"([^\"]{12,})\"")


def _analysis(item: dict) -> dict:
    analysis = item.get("analysis") or {}
    return analysis if isinstance(analysis, dict) else {}


def draft_from_raw(item: dict, llm) -> Draft:
    analysis = _analysis(item)
    text = str(item.get("text") or "")
    language = str(analysis.get("language") or item.get("language") or llm.detect_language(text) or "und")
    quote = analysis.get("quote")
    if quote is None:
        match = _QUOTE_RE.search(text)
        if match:
            quote = next(group for group in match.groups() if group)
            quote = strip_wrapping_quotes(quote)
    paraphrase = analysis.get("paraphrase")
    translation = analysis.get("translation_ru")
    if translation is None and quote and language != "ru":
        translation = llm.translate(str(quote), language)
    paraphrase_translation = analysis.get("paraphrase_ru")
    if paraphrase_translation is None and paraphrase and language != "ru":
        paraphrase_translation = llm.translate(str(paraphrase), language)
    topics = analysis.get("topics")
    if not topics:
        topics = llm.classify_topics(" ".join([text, str(item.get("title") or "")]))
    published = parse_dt(item.get("published_at"))
    statement_at = parse_dt(analysis.get("statement_at"))
    noted = parse_dt(analysis.get("status_noted_at"))
    return Draft(
        item_id=str(item.get("item_id") or item.get("url") or "item"),
        source_name=str(item.get("source_name") or ""),
        source_url=str(item.get("source_url") or ""),
        url=str(item.get("url") or ""),
        title=str(item.get("title") or ""),
        text=text,
        published_at=published,
        statement_at=statement_at,
        language=language,
        quote=str(quote) if quote else None,
        quote_valid=bool(quote) and quote_is_substring(str(quote), text),
        translation=str(translation) if translation else None,
        paraphrase=str(paraphrase) if paraphrase else None,
        paraphrase_translation=str(paraphrase_translation) if paraphrase_translation else None,
        paraphrase_valid=bool(paraphrase) and quote_is_substring(str(paraphrase), text),
        person_name=analysis.get("person_name"),
        position_at_time=analysis.get("position_at_time"),
        country=analysis.get("country"),
        organ_name=analysis.get("organ_name"),
        material_hint=analysis.get("material_hint"),
        anonymous=bool(analysis.get("anonymous")),
        hierarchy_hint=analysis.get("hierarchy_hint"),
        event_key=str(analysis.get("event_key") or ""),
        event_title=str(analysis.get("event_title") or ""),
        event_type=str(analysis.get("event_type") or ""),
        event_place=str(analysis.get("event_place") or ""),
        event_occasion=str(analysis.get("event_occasion") or ""),
        event_description=str(analysis.get("event_description") or ""),
        event_trigger=analysis.get("event_trigger"),
        topics=[str(topic) for topic in topics or []],
        outside_topic=bool(analysis.get("outside_topic")),
        outside_reason=str(analysis.get("outside_reason") or ""),
        significant=bool(analysis.get("significant")),
        headline=str(analysis.get("headline") or ""),
        description=str(analysis.get("description") or ""),
        thread_index=analysis.get("thread_index"),
        thread_total=analysis.get("thread_total"),
        deleted=bool(analysis.get("deleted")),
        edited=bool(analysis.get("edited")),
        archive_url=str(analysis.get("archive_url") or ""),
        status_noted_at=noted,
        full_text_unavailable=bool(analysis.get("full_text_unavailable")),
        refuted=bool(analysis.get("refuted")),
        refutation_note=str(analysis.get("refutation_note") or ""),
        literal=bool(analysis.get("literal")),
        official_translation=bool(analysis.get("official_translation")),
        transcript_mark=bool(analysis.get("transcript_mark")),
        ref_note=str(analysis.get("ref_note") or ""),
        acting=bool(analysis.get("acting")),
        forbidden=bool(analysis.get("forbidden") or item.get("forbidden")),
        priority_override=item.get("priority"),
        sibling_refs=list(item.get("sibling_refs") or []),
    )
