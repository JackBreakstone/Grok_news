from __future__ import annotations

import hashlib
import re

from news_agent.extraction.quotes import norm_ws, shorten_if_over_limit, strip_wrapping_quotes
from news_agent.models import Catalog, Draft, PersonRecord, SourceRecord, SourceRef, Statement
from news_agent.rules.channels import channel_profile, outlet_key, short_media_name
from news_agent.rules.speech import quotes_compatible, validate_quote
from news_agent.rules.topics import classify_topics, mentions_subject, sanitize_topics, split_main_and_tags, topic_title
from news_agent.rules.who import (
    effective_rank,
    format_author,
    is_ally_outside_europe,
    is_below_rank_position,
    is_excluded_country,
    match_person,
    qualify_position,
    match_typical,
    norm_name,
    propose_directory_line,
)
from news_agent.timeutil import fmt_bound, in_period, parse_dt, tz_label


def geography_irrelevant(_venue_country: str | None = None) -> bool:
    """O-1.3 / O-3.4. Venue geography is never a reason to drop a statement."""
    return True


def forbidden_source(draft: Draft, source: SourceRecord | None, catalog: Catalog) -> bool:
    """O-3.6 / O-8.2. Allow-list is the registry. Anonymous channels and AI farms are out."""
    if draft.forbidden:
        return True
    url = (draft.url or "").lower()
    if any(token in url for token in ("ai-generated", "chatgpt.com", "/mirror-reprint")):
        return True
    if source is None:
        return True
    if source.is_candidate and not catalog.activate_candidates:
        return True
    return not source.enabled and not source.is_candidate


def priority_gate(material: str, source: SourceRecord | None) -> bool:
    """O-3.2. Type C paraphrase is allowed only from priority-1 media."""
    if material != "C":
        return True
    if source is None or source.priority != 1:
        return False
    source_type = source.source_type.lower()
    return "сми" in source_type or "агент" in source_type


def _is_media(source: SourceRecord | None) -> bool:
    if source is None:
        return False
    source_type = source.source_type.lower()
    return "сми" in source_type or "агент" in source_type


def assign_material_type(draft: Draft, source: SourceRecord | None) -> tuple[str | None, list[str]]:
    """O-2.1 type A, O-2.2 type B, O-2.3 type C, O-8.4 anonymous cannot be A/B."""
    notes: list[str] = []
    hint = (draft.material_hint or "").upper()
    if draft.anonymous or hint == "ANON":
        if source and source.priority == 1 and _is_media(source):
            return "C", ["АНОНИМ"]
        return None, ["анонимный источник не приоритета 1 — отклонён"]
    if hint == "B" or (draft.organ_name and hint not in {"A", "C"} and not draft.person_name):
        return "B", notes
    if hint == "C" or (draft.paraphrase and not draft.quote and hint != "A"):
        if not priority_gate("C", source):
            return None, ["пересказ допустим только из СМИ приоритета 1"]
        return "C", notes
    if hint == "A" or draft.person_name or draft.quote:
        return "A", notes
    if draft.organ_name:
        return "B", notes
    return None, ["не определён автор"]


def statement_key_for(author_token: str, event_key: str) -> str:
    """O-2.4. One speaker + one event = one block, updated in place."""
    raw = f"{author_token}|{event_key}".encode()
    return hashlib.sha256(raw).hexdigest()[:20]


def position_at_time(person: PersonRecord | None, draft: Draft) -> tuple[str, str | None]:
    """O-1.4. Office is the office held when the words were said."""
    current = person.position if person else ""
    spoken = (draft.position_at_time or current or "").strip()
    note = None
    if person and draft.position_at_time and norm_name(draft.position_at_time) != norm_name(person.position):
        note = (
            f"должность на момент высказывания: {draft.position_at_time}; "
            f"в справочнике сейчас: {person.position}"
        )
    return spoken, note


def mark_not_in_directory(name: str, position: str, country: str, rank: int) -> str:
    """O-1.5."""
    return propose_directory_line(name, position, country, rank)


def route_below_rank(position: str | None, source: SourceRecord | None, relevant: bool) -> str:
    """O-1.2. Do not search for mayors; keep a resonant priority-1 media hit in context only."""
    if not is_below_rank_position(position):
        return "not-below"
    if relevant and source and source.priority == 1 and _is_media(source):
        return "context"
    return "drop"


def route_ally(country: str | None) -> str:
    """O-9.3. Allies outside Europe are a short additional-context mention."""
    if is_ally_outside_europe(country):
        return "context"
    return "not-ally"


def prefer_statement_time(draft: Draft) -> tuple[object, bool]:
    """O-4.2. Statement time wins. Unknown statement time is flagged, not invented."""
    if draft.statement_at is not None:
        return draft.statement_at, False
    return draft.published_at, True


def mark_archive(moment: object, since: object, until: object) -> tuple[bool, str | None]:
    """O-4.4."""
    known = in_period(moment, since, until)  # type: ignore[arg-type]
    if known is False:
        start = fmt_bound(since)  # type: ignore[arg-type]
        end = fmt_bound(until)  # type: ignore[arg-type]
        return True, f"АРХИВ: высказывание вне периода обзора [{start} - {end}]"
    return False, None


def build_event_fields(draft: Draft) -> dict[str, str]:
    """O-5.1–O-5.4."""
    title = draft.event_title.strip()
    event_type = draft.event_type.strip()
    place = draft.event_place.strip()
    occasion = draft.event_occasion.strip()
    description = draft.event_description.strip()
    if not any((title, event_type, place, occasion)):
        return {
            "event_title": "СОБЫТИЕ НЕ УСТАНОВЛЕНО",
            "event_type": "СОБЫТИЕ НЕ УСТАНОВЛЕНО",
            "event_place": "",
            "event_occasion": draft.title or "контекст не уточнён",
            "event_description": description or "Контекст события по источнику не установлен.",
            "event_trigger": draft.event_trigger or "",
        }
    return {
        "event_title": title or event_type or "Событие",
        "event_type": event_type or "заявление",
        "event_place": place,
        "event_occasion": occasion,
        "event_description": description or title,
        "event_trigger": draft.event_trigger or "",
    }


def mark_transcript(draft: Draft) -> str | None:
    """O-7.3."""
    if draft.transcript_mark or draft.hierarchy_hint == "video":
        return "РАСШИФРОВКА: расшифровка видео/аудио, возможны ошибки распознавания"
    return None


def mark_full_text_unavailable(draft: Draft) -> str | None:
    """O-2.8 / O-7.4. Never bypass a paywall; keep the fragments we already have."""
    if draft.full_text_unavailable:
        return "ПОЛНЫЙ ТЕКСТ НЕДОСТУПЕН: платный доступ или ограниченный доступ, блок собран из доступных фрагментов"
    return None


def mark_deleted_or_edited(draft: Draft) -> str | None:
    """O-8.3."""
    if not draft.deleted and not draft.edited:
        return None
    label = "УДАЛЕНО" if draft.deleted else "ОТРЕДАКТИРОВАНО"
    noted = draft.status_noted_at or draft.published_at
    from news_agent.timeutil import fmt_ref

    when = fmt_ref(noted) if noted else "дата фиксации не указана"
    if draft.archive_url:
        return f"{label}: зафиксировано {when}; архив: {draft.archive_url}"
    return f"{label}: зафиксировано {when}; ФАКТ ЗАФИКСИРОВАН, АРХИВ НЕДОСТУПЕН"


def mark_outside_topic(reason: str) -> str:
    """O-10.4."""
    detail = reason.strip() or "значимо, но не ложится на T-3.2–T-3.46"
    return f"ВНЕ СПИСКА ТЕМ: {detail}"


def note_discrepancy(base_name: str, other_name: str) -> str:
    """O-2.6."""
    return (
        f"РАСХОЖДЕНИЯ: за основу принят «{base_name}» "
        f"(иерархия О-2.5 и приоритет официального сайта О-3.3); "
        f"версия «{other_name}» отличается"
    )


def _norm_url(url: str) -> str:
    raw = (url or "").strip().lower()
    for prefix in ("https://", "http://"):
        if raw.startswith(prefix):
            raw = raw[len(prefix) :]
    if raw.startswith("www."):
        raw = raw[4:]
    raw = raw.split("?", 1)[0].split("#", 1)[0].rstrip("/")
    if raw.startswith("t.me/s/"):
        raw = "t.me/" + raw[len("t.me/s/") :]
    return raw


def find_source(catalog: Catalog, draft: Draft) -> SourceRecord | None:
    """Registry row for this item. Duplicate names are split by the post URL."""
    item = _norm_url(draft.url)
    registry = _norm_url(draft.source_url)
    best: SourceRecord | None = None
    best_len = -1
    for source in catalog.sources:
        key = _norm_url(source.url)
        if not key:
            continue
        if registry and key == registry:
            return source
        if item and (item == key or item.startswith(key + "/")) and len(key) > best_len:
            best = source
            best_len = len(key)
    if best is not None:
        return best
    matches = [source for source in catalog.sources if source.name == draft.source_name]
    if len(matches) == 1:
        return matches[0]
    if item:
        for source in matches:
            host = _norm_url(source.url).split("/", 1)[0]
            if host and host in item:
                return source
    return None


def _author_token(person: PersonRecord | None, organ: str, draft: Draft) -> str:
    if person and person.id is not None and (draft.material_hint or "").upper() != "B":
        return f"person:{person.id}"
    if organ and (draft.material_hint or "").upper() == "B":
        return f"organ:{norm_name(organ)}"
    if organ and not person:
        return f"organ:{norm_name(organ)}"
    if draft.anonymous:
        return f"anon:{norm_name(draft.event_key or draft.title)}"
    if draft.person_name:
        return f"name:{norm_name(draft.person_name)}"
    return f"item:{draft.item_id}"


def _event_key(draft: Draft, moment_iso: str) -> str:
    if draft.event_key:
        return draft.event_key
    opening = norm_name(draft.quote or "")[:60]
    who = norm_name(draft.person_name or draft.organ_name or "")
    if opening and who:
        return f"speech-{who}-{opening}"
    url = (draft.url or "").strip()
    if "t.me/" in url or "/status/" in url:
        return "post-" + norm_name(url)[:140]
    day = moment_iso[:10] if moment_iso else "undated"
    basis = norm_name(draft.event_title or draft.title or draft.item_id)[:80]
    return f"auto-{day}-{basis}"


def _append(notes: list[str], value: str | None) -> None:
    if value and value not in notes:
        notes.append(value)


def _fold(value: str) -> str:
    return (value or "").lower().translate(str.maketrans({"ё": "е", "і": "и", "ї": "и", "є": "е", "ґ": "г"}))


def routine_feed(draft: Draft, source: SourceRecord | None) -> str | None:
    """Operational sitreps of the AFU General Staff and Air Force are not used.

    They do not enter the main file or the additional context. A named person's
    statement on those channels is not a sitrep and stays in the main file.
    """
    if (draft.person_name or "").strip():
        return None
    label = _fold(
        " ".join(
            filter(
                None,
                [
                    source.name if source else "",
                    draft.source_name,
                    draft.organ_name,
                    draft.url,
                    draft.source_url,
                ],
            )
        )
    )
    body = _fold(" ".join(filter(None, [draft.quote, draft.title, draft.text])))
    if "kpszsu" in label or "воздушн" in label or "повитрян" in label:
        return "air"
    staff = "generalstaff" in label or "генштаб" in label or ("генеральн" in label and "штаб" in label)
    sitrep = bool(
        re.search(
            r"сбит|збит|подавлен|поразен|уражен|бойов|зиткнен|столкновен|"
            r"оперативн|станом на|втрат|потери|повітрян|shahed|шахед|геранер|"
            r"бпла|ударн",
            body,
        )
    )
    if staff and sitrep:
        return "staff"
    return None


def _first_sentences(text: str, count: int = 3) -> str:
    parts = re.split(r"(?<=[.!?])\s+", text.strip())
    parts = [part for part in parts if part]
    return " ".join(parts[:count])


def evaluate(draft: Draft, catalog: Catalog, since, until) -> tuple[Statement | None, str]:
    from news_agent.extraction.people import purge_mixed_speech

    purge_mixed_speech(draft)
    geography_irrelevant(draft.country)
    source = find_source(catalog, draft)
    if forbidden_source(draft, source, catalog):
        return None, f"запрещённый или неразрешённый источник: {draft.source_name}"
    if is_excluded_country(draft.country):
        return None, "страна автора исключена (Россия/Беларусь)"
    feed = routine_feed(draft, source)
    if feed:
        return None, (
            "оперативная сводка Генерального штаба ВСУ не учитывается"
            if feed == "staff"
            else "сводка Воздушных сил ВСУ не учитывается"
        )

    material, type_notes = assign_material_type(draft, source)
    if material is None:
        return None, type_notes[0] if type_notes else "тип не присвоен"
    if not priority_gate(material, source):
        return None, "пересказ допустим только из СМИ приоритета 1"

    person = None
    if material != "B":
        person = match_person(draft.person_name, catalog.persons)
    if person and is_excluded_country(person.country_org):
        return None, "персона справочника из исключённой страны"

    quote_ok = False
    quote_reason = None
    quote_text = None
    if material in {"A", "B"}:
        if draft.stitched:
            quote_ok = bool(draft.quote_valid and draft.quote)
            quote_text = draft.quote if quote_ok else None
            quote_reason = None if quote_ok else draft.quote_rejected_reason
        else:
            quote_ok, quote_reason = validate_quote(draft.quote, draft.text)
            quote_text = strip_wrapping_quotes(draft.quote) if quote_ok and draft.quote else None
            if quote_text:
                quote_text = shorten_if_over_limit(quote_text)
        if not quote_ok:
            quote_reason = quote_reason or draft.quote_rejected_reason or (
                "ЦИТАТА НЕ ПОДТВЕРЖДЕНА: фрагмент не найден в тексте источника"
            )

    paraphrase = None
    paraphrase_ok = False
    if material == "C":
        paraphrase_ok, _ = validate_quote(draft.paraphrase, draft.text)
        if paraphrase_ok and draft.paraphrase:
            paraphrase = strip_wrapping_quotes(draft.paraphrase)
        elif draft.quote:
            paraphrase_ok, _ = validate_quote(draft.quote, draft.text)
            if paraphrase_ok and draft.quote:
                paraphrase = strip_wrapping_quotes(draft.quote)

    moment, date_unknown = prefer_statement_time(draft)
    archived, archive_note = mark_archive(moment if not date_unknown else draft.published_at, since, until)
    # Unknown statement time still uses publication time for the window.
    if date_unknown:
        archived, archive_note = mark_archive(draft.published_at, since, until)

    speech_basis = ""
    if material in {"A", "B"}:
        speech_basis = strip_wrapping_quotes(draft.quote or "")
    elif material == "C":
        speech_basis = strip_wrapping_quotes(paraphrase or draft.paraphrase or "")
    speech_topics = classify_topics(speech_basis) if speech_basis else []
    on_subject = mentions_subject(speech_basis) if speech_basis else False
    if speech_basis and not speech_topics and not on_subject and not (draft.outside_topic and draft.significant):
        return None, "высказывание не о теме мониторинга"
    if speech_topics and not on_subject:
        supported = [topic for topic in sanitize_topics(draft.topics) if topic in set(speech_topics)]
        draft.topics = supported or speech_topics

    basis = speech_basis or " ".join(filter(None, [draft.quote, draft.paraphrase]))
    if routine_feed(draft, source) and not draft.topics:
        draft.topics = ["T-3.3"]
    if not draft.topics and not draft.outside_topic and not draft.significant and not mentions_subject(basis):
        return None, "нет темы мониторинга"
    topics = classify_topics(basis, draft.topics)
    outside = bool(draft.outside_topic)
    outside_reason = draft.outside_reason
    if not topics and not outside:
        if draft.significant:
            outside = True
            outside_reason = outside_reason or "значимый материал не сопоставился с T-3.2–T-3.46"
        elif material != "C":
            return None, "нет темы мониторинга"
        else:
            return None, "пересказ без темы мониторинга"
    main_topic, tags = ("", []) if outside else split_main_and_tags(topics)
    relevant = bool(topics) or outside or draft.significant

    position, position_note = position_at_time(person, draft)
    notes: list[str] = []
    bucket = "main"
    context_reason = ""
    not_in_directory = False
    rank = 3
    country = (person.country_org if person else draft.country) or ""
    organ = draft.organ_name or ""

    if material == "B":
        author = organ or (source.name if source else "Официальный орган")
        rank = 2
        person = None
    elif person:
        rank = effective_rank(person, position or person.position, country)
        author = format_author(
            qualify_position(position or person.position, person.country_org or country),
            person.full_name,
            person.military_rank,
            draft.acting,
        )
        _append(notes, position_note)
    elif any(note == "АНОНИМ" for note in type_notes) or draft.anonymous:
        decision = "context"
        bucket = decision
        author = "АНОНИМ"
        context_reason = "а — анонимный источник; в основной корпус как тип А/Б не входит (О-8.4)"
        rank = 3
    elif route_ally(country or draft.country) == "context":
        bucket = "context"
        who = draft.person_name or "Представитель"
        pos = position or "представитель"
        author = format_author(qualify_position(pos, country or draft.country), who, acting=draft.acting)
        context_reason = f"б — страна-союзник вне Европы ({country or draft.country}); краткое упоминание по О-9.3"
        rank = 3
    elif route_below_rank(position, source, relevant) == "context":
        bucket = "context"
        author = format_author(
            qualify_position(position or "должностное лицо", country),
            draft.person_name or "без имени",
            acting=draft.acting,
        )
        context_reason = (
            "в — лицо ниже ранга справочника; отдельно не разыскивается, "
            "заявление прошло в СМИ приоритета 1 по теме мониторинга"
        )
        rank = 3
    elif route_below_rank(position, source, relevant) == "drop":
        return None, "лицо ниже ранга и нет резонансной публикации в СМИ приоритета 1"
    else:
        typical = match_typical(position, catalog.typical)
        named_in_text = bool(draft.speaker_from_text and draft.person_name)
        if typical and draft.person_name and (typical.rank <= 2 or (named_in_text and typical.rank <= 3)):
            not_in_directory = True
            rank = effective_rank(None, position, country, fallback=typical.rank)
            author = format_author(
                qualify_position(position or typical.title, country),
                draft.person_name,
                acting=draft.acting,
            )
            _append(notes, mark_not_in_directory(draft.person_name, position or typical.title, country, rank))
        elif named_in_text:
            not_in_directory = True
            rank = 3
            author = format_author(position or "", draft.person_name, acting=draft.acting)
            _append(
                notes,
                mark_not_in_directory(draft.person_name, position or "должность в тексте не названа", country, rank),
            )
        elif draft.significant:
            bucket = "context"
            author = format_author(
                qualify_position(position or "участник", country or draft.country),
                draft.person_name or "источник",
                acting=draft.acting,
            )
            context_reason = "г — вне списка тем либо вне справочника, но событие значимо (О-10.4)"
            rank = typical.rank if typical else 3
        else:
            return None, "автор не сопоставлен со справочником"

    if outside:
        _append(notes, mark_outside_topic(outside_reason))
        if bucket == "main" and not person and not not_in_directory and material != "B":
            bucket = "context"
            context_reason = context_reason or f"г — {outside_reason or 'вне списка тем'}"

    if draft.original_missing:
        _append(
            notes,
            "ПЕРВОИСТОЧНИК НЕ НАЙДЕН: поиск в интернете, в Google и на YouTube выполнен, открытая страница с этой речью не найдена",
        )

    language = (draft.language or "").lower()
    translation = draft.translation
    translation_missing = False
    if material in {"A", "B"}:
        if language == "ru" and quote_text:
            translation = quote_text
        elif quote_text and not translation:
            translation_missing = True
        elif not quote_text:
            translation = None
    paraphrase_translation = draft.paraphrase_translation or (draft.translation if material == "C" else None)
    if material == "C":
        if language == "ru" and paraphrase:
            paraphrase_translation = paraphrase
        elif paraphrase and not paraphrase_translation:
            translation_missing = True

    profile = channel_profile(source, draft.hierarchy_hint, draft.url)
    ref = SourceRef(
        source_name=source.name if source else draft.source_name,
        url=draft.url,
        published_at=draft.published_at,
        note=draft.ref_note,
        hierarchy=int(profile["hierarchy"]),
        priority=int(profile["priority"]),
        is_official_site=bool(profile["is_official_site"]),
        is_social=bool(profile["is_social"]),
        is_media=bool(profile["is_media"]),
        is_primary=bool(profile["is_primary"]),
        is_base=True,
        outlet_key=outlet_key(draft.url, source.name if source else draft.source_name),
        quote=quote_text,
        paraphrase=paraphrase,
    )
    refs = [ref]
    if draft.original_url:
        origin_source = find_source(
            catalog,
            Draft(item_id="origin", source_name=draft.original_source_name, url=draft.original_url, text=""),
        )
        origin_profile = channel_profile(origin_source, "post", draft.original_url)
        ref.is_base = False
        ref.note = (ref.note + "; " if ref.note else "") + "перепечатка"
        origin = SourceRef(
            source_name=draft.original_source_name or (origin_source.name if origin_source else "Первоисточник"),
            url=draft.original_url,
            published_at=draft.published_at,
            note="первоисточник",
            hierarchy=int(origin_profile["hierarchy"]) if origin_source else 2,
            priority=int(origin_profile["priority"]) if origin_source else ref.priority,
            is_official_site=bool(origin_profile["is_official_site"]) if origin_source else False,
            is_social=bool(origin_profile["is_social"]) if origin_source else False,
            is_media=bool(origin_profile["is_media"]) if origin_source else False,
            is_primary=bool(origin_profile["is_primary"]) if origin_source else False,
            is_base=True,
            outlet_key=outlet_key(draft.original_url, draft.original_source_name or "Первоисточник"),
            quote=quote_text,
            paraphrase=paraphrase,
        )
        refs = [origin, ref]
    for sibling in draft.sibling_refs:
        sib_url = str(sibling.get("url") or "")
        refs.append(
            SourceRef(
                source_name=str(sibling.get("source_name") or ref.source_name),
                url=sib_url,
                published_at=parse_dt(sibling.get("published_at")),
                note=str(sibling.get("note") or ""),
                hierarchy=ref.hierarchy,
                priority=ref.priority,
                is_official_site=ref.is_official_site,
                is_social=ref.is_social,
                is_media=ref.is_media,
                is_primary=ref.is_primary,
                is_base=False,
                outlet_key=outlet_key(sib_url, str(sibling.get("source_name") or "")),
                quote=sibling.get("quote"),
            )
        )

    event = build_event_fields(draft)
    event_key = _event_key(draft, (moment.isoformat() if hasattr(moment, "isoformat") and moment else ""))
    author_token = _author_token(person, organ if material == "B" else "", draft)
    if material == "B":
        author_token = f"organ:{norm_name(author)}"

    _append(notes, archive_note)
    _append(notes, mark_transcript(draft))
    _append(notes, mark_full_text_unavailable(draft))
    _append(notes, mark_deleted_or_edited(draft))
    if "АНОНИМ" in type_notes:
        _append(notes, "АНОНИМ")
    if material == "C":
        _append(notes, f"ПЕРЕСКАЗ: {short_media_name(ref.source_name)}")
    if draft.stitched:
        _append(notes, draft.ref_note)
    elif draft.ref_note:
        _append(notes, draft.ref_note)
    if draft.refuted:
        _append(notes, f"ОПРОВЕРГНУТО: {draft.refutation_note or 'источник опровержения указан в отсылках'}")
    if quote_reason and material in {"A", "B"}:
        _append(notes, quote_reason)

    headline = draft.headline.strip() or (draft.title.strip() or "Высказывание")[:180]
    description = draft.description.strip() or "Краткое содержание отдельно не подготовлено; см. отсылки."
    media_name = short_media_name(ref.source_name) if material == "C" else ""
    context_required = False

    context_quote = None
    if bucket == "context":
        raw_context = translation or paraphrase_translation or (quote_text if language == "ru" else None)
        if raw_context and (quote_ok or (material == "C" and paraphrase_ok and language == "ru")):
            context_quote = _first_sentences(raw_context, 3)
        elif quote_ok and language != "ru" and translation:
            context_quote = _first_sentences(translation, 3)

    statement = Statement(
        statement_key=statement_key_for(author_token, event_key),
        event_key=event_key,
        bucket=bucket,  # type: ignore[arg-type]
        person_id=person.id if person else None,
        author_label=author,
        person_name=(person.full_name if person else (draft.person_name or "")),
        position=position,
        organ_name=organ if material == "B" else "",
        country=country,
        material_type=material,  # type: ignore[arg-type]
        reliability="ТРЕБУЕТ ПРОВЕРКИ",
        quote_original=quote_text if material in {"A", "B"} else None,
        quote_translation=translation if material in {"A", "B"} and quote_text else None,
        paraphrase_original=paraphrase if material == "C" else None,
        paraphrase_translation=paraphrase_translation if material == "C" else None,
        quote_valid=bool(quote_ok) if material in {"A", "B"} else False,
        language=language,
        statement_time=draft.statement_at,
        published_at=draft.published_at,
        original_tz_label=tz_label(draft.statement_at) if draft.statement_at else None,
        date_unknown=bool(date_unknown),
        main_topic="" if outside else main_topic,
        main_topic_title="" if outside else topic_title(main_topic),
        tags=[] if outside else tags,
        description=description,
        headline=headline,
        event_type=event["event_type"],
        event_place=event["event_place"],
        event_occasion=event["event_occasion"],
        event_title=event["event_title"],
        event_description=event["event_description"],
        event_trigger=event["event_trigger"] or None,
        service_notes=notes,
        person_rank=rank,
        resonance=len({item.url for item in refs if item.url}),
        is_archive=archived,
        outside_topic=outside,
        translation_official=bool(draft.official_translation),
        translation_literal=bool(draft.literal),
        translation_missing=translation_missing,
        media_name=media_name,
        context_reason=context_reason,
        context_quote=context_quote,
        context_required=context_required,
        refs=refs,
        full_text_unavailable=draft.full_text_unavailable,
        not_in_directory=not_in_directory,
        refuted=draft.refuted,
        stitched=draft.stitched,
    )
    from news_agent.rules.reliability import compute_reliability

    statement.reliability = compute_reliability(statement)
    return statement, "ok"


def statements_quotes_differ(left: str | None, right: str | None) -> bool:
    return not quotes_compatible(left, right) and bool(norm_ws(left) and norm_ws(right))


def _is_russian_official_report(text: str, draft: Draft) -> bool:
    """A wire whose speaker is a Russian or Belarusian official is not a monitored statement."""
    if draft.person_name and not is_excluded_country(draft.country or ""):
        return False
    return bool(
        re.search(
            r"заявлени[ея]\s+путин|путин\s+заявил|путин\s+сказал|владимир\s+путин|"
            r"лавров\s+заявил|лукашенко\s+заявил",
            text or "",
            re.IGNORECASE,
        )
    )


def uncertain_on_topic(draft: Draft, catalog: Catalog) -> Statement | None:
    """A leftover wire enters additional context only when its own words are on the topic list.

    The outlet name, the page headline and a model tag are not enough. File №1 §4 is not a dump.
    """
    source = find_source(catalog, draft)
    if routine_feed(draft, source):
        return None
    if forbidden_source(draft, source, catalog):
        return None
    if is_excluded_country(draft.country):
        return None
    if draft.person_name:
        person = match_person(draft.person_name, catalog.persons)
        if person and is_excluded_country(person.country_org):
            return None
    short = " ".join(
        filter(None, [draft.quote, draft.paraphrase, draft.description, draft.text])
    )
    if not short or not mentions_subject(short):
        return None
    topics = classify_topics(short)
    if not topics:
        return None
    if _is_russian_official_report(short, draft):
        return None
    main_topic, tags = split_main_and_tags(topics)
    title = topic_title(main_topic)
    lead = _first_sentences((draft.description or draft.title or "").strip(), 3)[:500]
    author = (draft.person_name or draft.organ_name or (source.name if source else draft.source_name) or "Источник").strip()
    profile = channel_profile(source, draft.hierarchy_hint, draft.url)
    ref = SourceRef(
        source_name=source.name if source else draft.source_name,
        url=draft.url,
        published_at=draft.published_at,
        hierarchy=int(profile["hierarchy"]),
        priority=int(profile["priority"]),
        is_official_site=bool(profile["is_official_site"]),
        is_social=bool(profile["is_social"]),
        is_media=bool(profile["is_media"]),
        is_primary=bool(profile["is_primary"]),
        is_base=True,
        outlet_key=outlet_key(draft.url, source.name if source else draft.source_name),
    )
    token = hashlib.sha256(f"ctx|{draft.item_id}|{draft.url}".encode()).hexdigest()[:20]
    return Statement(
        statement_key=f"ctx{token}",
        event_key=f"ctx-{draft.item_id}"[:80],
        bucket="context",
        author_label=author,
        person_name=draft.person_name or "",
        organ_name=draft.organ_name or "",
        country=draft.country or "",
        material_type="C",
        reliability="ТРЕБУЕТ ПРОВЕРКИ",
        language=(draft.language or "").lower(),
        published_at=draft.published_at,
        statement_time=draft.statement_at,
        main_topic=main_topic,
        main_topic_title=title,
        tags=tags,
        description=lead or f"Новость по теме «{title}».",
        headline=(draft.headline or draft.title or title)[:180],
        context_reason="тема мониторинга совпала, соответствие остальным правилам не подтверждено",
        refs=[ref],
        resonance=0,
        person_rank=9,
    )
