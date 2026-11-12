from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from news_agent.extraction.heuristic import draft_from_raw
from news_agent.extraction.people import bind_author, correct_speaker, mark_native_event, note_known_form, purge_mixed_speech
from news_agent.ingestion.collector import collect_live, load_fixture_items
from news_agent.models import ReviewDocument
from news_agent.nlp.base import MockLLM, NoneLLM, real_sentences
from news_agent.nlp.live import LiveLLM
from news_agent.pipeline import merge_statement, resolve_period
from news_agent.rendering.markdown import prose_is_russian, render_review
from news_agent.rules.engine import evaluate, find_source, note_discrepancy, uncertain_on_topic
from news_agent.rules.reconstruct import reconstruct_quotes
from news_agent.rules.repeats import copy_ratio, same_wording
from news_agent.rules.speech import mark_serial_parts, stitch_threads
from news_agent.rules.who import is_excluded_country, match_person
from news_agent.seed import load_catalog
from news_agent.storage import Storage
from news_agent.checkpoint import digest, write_checkpoint
from news_agent.timeutil import UTC3, parse_dt


def build_llm(mode: str, api_key: str = "", base_url: str = "", model: str = ""):
    if mode == "none":
        return NoneLLM()
    if mode == "live":
        return NoneLLM()
    return MockLLM()


def run_agent(
    *,
    database: str,
    since: datetime | None = None,
    until: datetime | None = None,
    items: list[dict] | None = None,
    fixtures_path: str | None = None,
    live: bool = False,
    llm_mode: str = "mock",
    dry_run: bool = False,
    activate_candidates: bool = False,
    api_key: str = "",
    base_url: str = "",
    model: str = "",
    user_agent: str = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
    ),
    rps: float = 0.5,
    respect_robots: bool = True,
    x_bearer: str = "",
    now: datetime | None = None,
    on_progress=None,
    on_note=None,
    stats: dict | None = None,
    checkpoint_path: str | None = None,
    translations: dict | None = None,
) -> ReviewDocument:
    start, end = resolve_period(since, until, now=now)
    catalog = load_catalog(activate_candidates=activate_candidates)
    storage = Storage(database)
    storage.migrate()
    if not dry_run:
        storage.sync_catalog(catalog)
    llm = build_llm(llm_mode, api_key=api_key, base_url=base_url, model=model)
    raw_items = list(items or [])
    if fixtures_path:
        raw_items.extend(load_fixture_items(fixtures_path))
    if live and not raw_items:
        import httpx

        with httpx.Client(
            timeout=18,
            headers={
                "User-Agent": user_agent,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "en,ru;q=0.8",
            },
            follow_redirects=True,
        ) as client:
            raw_items.extend(
                collect_live(
                    catalog,
                    client,
                    user_agent,
                    rps,
                    respect_robots,
                    x_bearer,
                    limit=8,
                    since=start,
                    until=end,
                    progress=on_progress,
                    x_api_key=api_key,
                    stats=stats,
                )
            )
    run_id = 0
    if not dry_run:
        run_id = storage.start_run(start, end, dry_run=False, llm_mode=llm_mode)

    drafts = []
    total_items = len(raw_items)
    for index, item in enumerate(raw_items, start=1):
        published = parse_dt(item.get("published_at"))
        if not dry_run:
            storage.save_raw(
                str(item.get("item_id") or item.get("url") or ""),
                str(item.get("source_name") or ""),
                str(item.get("url") or ""),
                str(item.get("title") or ""),
                str(item.get("text") or ""),
                published.isoformat() if published else None,
            )
        drafts.append(draft_from_raw(item, llm))
        if on_note and (index == 1 or index % 25 == 0 or index == total_items):
            on_note(f"Разбор материалов {index} из {total_items}")
        if not dry_run and index % 25 == 0:
            storage.conn.commit()
    if not dry_run:
        storage.conn.commit()
    remembered = dict(translations or {})

    def remember() -> None:
        if checkpoint_path:
            write_checkpoint(Path(checkpoint_path), raw_items, remembered)

    remember()
    for draft in drafts:
        purge_mixed_speech(draft)
        bind_author(draft, catalog)
        correct_speaker(draft, catalog)
        mark_native_event(draft, catalog)
        note_known_form(draft)
        purge_mixed_speech(draft)
    drafts = _collapse_echoes(drafts)
    drafts = _fold_same_speech(drafts)
    for draft in drafts:
        if not draft.description or _chrome(draft.description):
            if draft.quote and (_handleish(draft.title) or _chrome(draft.title)):
                draft.description = _lead(draft.quote)
            else:
                summary = (llm.summarize(draft.text) or draft.title or "").strip()
                if _chrome(summary):
                    summary = (draft.title or summary).strip()
                draft.description = _plain_title(summary)[:240]
        if not draft.headline or _handleish(draft.headline):
            draft.headline = _plain_title(draft.description or draft.title or "Высказывание")
        if draft.title:
            draft.title = _plain_title(draft.title)
    drafts = mark_serial_parts(drafts)
    drafts = stitch_threads(drafts)
    if live:
        _seek_originals(drafts, catalog, api_key=api_key, user_agent=user_agent, on_note=on_note, stats=stats)
    drafts = reconstruct_quotes(drafts, catalog)
    for draft in drafts:
        purge_mixed_speech(draft)
    from news_agent.skills.live_bridge import apply_live_skills

    apply_live_skills(drafts, catalog, stats)
    drafts.sort(key=lambda draft: draft.published_at or draft.statement_at or datetime.min.replace(tzinfo=UTC3))

    produced: dict[str, object] = {}
    dropped: list[str] = []
    withheld: list[str] = []
    fake_errors: list[str] = []
    kept_urls: set[str] = set()
    from news_agent.skills.satire_fake import assess_authenticity, banned_before_check

    for draft in drafts:
        source = find_source(catalog, draft)
        person = match_person(draft.person_name, catalog.persons)
        excluded = is_excluded_country(draft.country) or (person is not None and is_excluded_country(person.country_org))
        if not excluded and not banned_before_check(draft, source, catalog):
            verdict = assess_authenticity(draft, catalog, drafts)
            if verdict.exclude:
                withheld.append(verdict.line)
                dropped.append(f"{draft.item_id}: {verdict.line}")
                if verdict.kind == "ФЕЙК":
                    fake_errors.append(verdict.line)
                continue
        statement, reason = evaluate(draft, catalog, start, end)
        uncertain = False
        if statement is None:
            extra = uncertain_on_topic(draft, catalog)
            extra_url = extra.refs[0].url if extra and extra.refs else ""
            if extra is None or (extra_url and extra_url in kept_urls):
                dropped.append(f"{draft.item_id}: {reason}")
                continue
            statement = extra
            uncertain = True
        current = produced.get(statement.statement_key)
        if current is None and not dry_run:
            current = storage.get_statement(statement.statement_key)
        merged, updates = merge_statement(current, statement)  # type: ignore[arg-type]
        if uncertain:
            merged.bucket = "context"
            merged.resonance = 0
        produced[merged.statement_key] = merged
        for ref in merged.refs:
            if ref.url:
                kept_urls.add(ref.url)
        if not dry_run:
            storage.save_statement(merged, run_id, updates)

    kept = list(produced.values())
    _translate_kept(
        kept,
        api_key=api_key if llm_mode == "live" else "",
        base_url=base_url,
        model=model,
        on_note=on_note,
        translations=remembered,
        remember=remember,
    )
    _translate_context(
        kept,
        api_key=api_key if llm_mode == "live" else "",
        base_url=base_url,
        model=model,
        on_note=on_note,
        translations=remembered,
        remember=remember,
    )

    from news_agent.rules.repeats import load_prior_speeches

    review = render_review(list(produced.values()), start, end, withheld=withheld, priors=load_prior_speeches())  # type: ignore[arg-type]
    review.dropped = dropped
    review.errors = fake_errors
    if not dry_run:
        storage.conn.commit()
        storage.finish_run(run_id, len(raw_items), len(produced), "ok", f"dropped={len(dropped)}")
    storage.close()
    return review


def _seek_originals(drafts, catalog, *, api_key: str, user_agent: str, on_note, stats) -> None:
    import httpx

    from news_agent.ingestion.html_fetch import RateLimiter
    from news_agent.ingestion.robots import RobotsCache
    from news_agent.skills.web_search import seek_originals

    try:
        with httpx.Client(
            timeout=18,
            headers={
                "User-Agent": user_agent,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "en,ru;q=0.8",
            },
            follow_redirects=True,
        ) as client:
            seek_originals(
                drafts,
                catalog,
                client=client,
                robots=RobotsCache(user_agent, respect=True),
                limiter=RateLimiter(1.0),
                user_agent=user_agent,
                api_key=api_key,
                on_note=on_note,
                stats=stats,
            )
    except Exception:
        if stats is not None:
            stats["original_search_error"] = True


def _chrome(value: str) -> bool:
    lowered = (value or "").lower()
    return any(token in lowered for token in ("skip to", "menu", "меню", "cookie", "anmelden", "sign up", "rss", "останні новини", "послуги", "sla over"))


def _handleish(value: str) -> bool:
    text = (value or "").strip()
    return bool(text) and (" " not in text or len(text) < 18)


def _lead(text: str) -> str:
    clean = re.sub(r"https://t\.co/\w+", "", text or "").replace("\n", " ")
    clean = _plain_title(clean)
    sentence = real_sentences(clean, 1, limit=240)
    return sentence[:240].strip()


def _collapse_echoes(drafts: list) -> list:
    """One speaker posting the same words in two languages a minute apart is one statement."""
    own = []
    rest = []
    for draft in drafts:
        full = (draft.quote or "").strip()
        if draft.person_name and draft.material_hint == "A" and full and full == (draft.text or "").strip():
            own.append(draft)
        else:
            rest.append(draft)
    own.sort(key=lambda draft: draft.published_at or datetime.min.replace(tzinfo=UTC3))
    used: set[int] = set()
    kept = []
    for index, draft in enumerate(own):
        if index in used:
            continue
        cluster = [draft]
        for other_index in range(index + 1, len(own)):
            if other_index in used:
                continue
            other = own[other_index]
            if other.person_name != draft.person_name or not draft.published_at or not other.published_at:
                continue
            if abs((other.published_at - draft.published_at).total_seconds()) <= 90:
                cluster.append(other)
                used.add(other_index)
        if len(cluster) == 1:
            kept.append(draft)
            continue

        def score(item) -> tuple[int, int]:
            sample = item.quote or ""
            cyr = sum(ch.lower() in "абвгдежзийклмнопрстуфхцчшщъыьэюяёіїєґ" for ch in sample)
            return (1 if cyr > 20 else 0, len(sample))

        cluster.sort(key=score, reverse=True)
        base = cluster[0]
        refs = list(base.sibling_refs)
        for extra in cluster[1:]:
            refs.append(
                {
                    "source_name": extra.source_name,
                    "url": extra.url,
                    "published_at": extra.published_at.isoformat() if extra.published_at else None,
                    "note": "та же публикация другим языком или каналом",
                }
            )
        base.sibling_refs = refs
        kept.append(base)
    return rest + kept


def _fold_same_speech(drafts: list) -> list:
    """One speech is one section. A repost, a translation or a copy goes to the references."""
    ordered = sorted(
        drafts,
        key=lambda draft: (
            0 if draft.person_name else 1,
            -(len(draft.quote or draft.text or "")),
            draft.published_at or datetime.min.replace(tzinfo=UTC3),
        ),
    )
    used: set[int] = set()
    kept = []
    for index, draft in enumerate(ordered):
        if index in used or draft.forbidden:
            continue
        cluster = [draft]
        for other_index, other in enumerate(ordered):
            if other_index <= index or other_index in used or other.forbidden:
                continue
            if not _one_speech(draft, other):
                continue
            cluster.append(other)
            used.add(other_index)
        refs = list(draft.sibling_refs)
        seen = {item.get("url") for item in refs}
        for extra in cluster[1:]:
            if extra.url and extra.url not in seen:
                refs.append(
                    {
                        "source_name": extra.source_name,
                        "url": extra.url,
                        "published_at": extra.published_at.isoformat() if extra.published_at else None,
                        "note": "повтор той же речи",
                    }
                )
                seen.add(extra.url)
            if extra.person_name and extra.person_name == draft.person_name and extra.url != draft.url:
                stamp = extra.published_at.strftime("%H:%M, %d.%m.%Y") if extra.published_at else ""
                line = f"ПЕРВИЧНЫЙ ИСТОЧНИК (ОПЕРАТИВНО): {extra.source_name}, {stamp}, UTC+3, {extra.url}"
                if line not in (draft.ref_note or ""):
                    draft.ref_note = f"{draft.ref_note}; {line}" if draft.ref_note else line
            ratio = copy_ratio(draft.quote or draft.text or "", extra.quote or extra.text or "")
            if 0.75 <= ratio < 0.98:
                line = note_discrepancy(draft.source_name, extra.source_name)
                if line not in (draft.ref_note or ""):
                    draft.ref_note = f"{draft.ref_note}; {line}" if draft.ref_note else line
        draft.sibling_refs = refs
        kept.append(draft)
    return kept


def _one_speech(left, right) -> bool:
    if not (left.quote_valid or right.quote_valid):
        return False
    sample = (left.quote or left.text or "").strip()
    other = (right.quote or right.text or "").strip()
    if len(sample) < 40 or len(other) < 40 or not same_wording(sample, other):
        return False
    if not left.published_at or not right.published_at:
        return True
    return abs((left.published_at - right.published_at).total_seconds()) <= 18 * 3600


def _plain_title(value: str) -> str:
    title = (value or "").strip()
    for marker in (" Останні новини", " Послуги ", " | ", " — EADaily", " - ABC", " - Укринформ"):
        if marker in title:
            title = title.split(marker)[0]
    if len(title) <= 180:
        return title.strip()
    window = title[:180]
    cut = max(window.rfind(". "), window.rfind("! "), window.rfind("? "))
    if cut >= 40:
        return window[: cut + 1].strip()
    return window.rsplit(" ", 1)[0].rstrip(" ,;:").strip()


def _translate_kept(
    statements: list,
    *,
    api_key: str,
    base_url: str,
    model: str,
    on_note,
    translations: dict | None = None,
    remember=None,
) -> None:
    """Translate only quotes that already passed the rules. A saved translation is not requested again."""
    cache = translations if translations is not None else {}
    pending = [
        statement
        for statement in statements
        if statement.material_type in {"A", "B"}
        and statement.quote_valid
        and statement.quote_original
        and not prose_is_russian(statement.quote_original)
        and (statement.language or "").lower() != "ru"
        and not statement.quote_translation
    ]
    still = []
    for statement in pending:
        cached = cache.get(digest(statement.quote_original))
        if cached and prose_is_russian(cached):
            statement.quote_translation = cached
            statement.translation_missing = False
            _use_translation_as_prose(statement, cached)
        else:
            still.append(statement)
    if not still or not api_key:
        return
    translator = LiveLLM(
        api_key=api_key,
        base_url=base_url or "https://api.x.ai/v1",
        model=model or "grok-4",
        timeout=25,
    )
    for index, statement in enumerate(still, start=1):
        if on_note:
            on_note(f"Перевод цитаты {index} из {len(still)}: {statement.author_label}")
        translated = _translate_full(translator, statement.quote_original, statement.language)
        if translated and prose_is_russian(translated):
            statement.quote_translation = translated
            statement.translation_missing = False
            _use_translation_as_prose(statement, translated)
            cache[digest(statement.quote_original)] = translated
            if remember:
                remember()
        else:
            statement.translation_missing = True


def _translate_full(translator, text: str, language: str) -> str | None:
    """One quote, in pieces if it is long. A failed piece is tried once more."""
    chunks = _chunks(text, 1400)
    parts: list[str] = []
    for chunk in chunks:
        got = translator.translate(chunk, language) or translator.translate(chunk, language)
        if not got:
            return None
        parts.append(got.strip())
    return "\n".join(part for part in parts if part)


def _chunks(text: str, size: int) -> list[str]:
    words = (text or "").split()
    if not words:
        return []
    chunks: list[str] = []
    current: list[str] = []
    length = 0
    for word in words:
        if current and length + len(word) + 1 > size:
            chunks.append(" ".join(current))
            current = []
            length = 0
        current.append(word)
        length += len(word) + 1
    if current:
        chunks.append(" ".join(current))
    return chunks


def _use_translation_as_prose(statement, translated: str) -> None:
    from news_agent.extraction.quotes import norm_ws

    if statement.context_required:
        brief = real_sentences(translated, 1, limit=180)
        if brief:
            statement.description = brief
            statement.headline = brief
        return
    fresh = real_sentences(translated, 2, limit=400)
    if not fresh:
        return
    current = (statement.description or "").strip()
    opening = real_sentences(translated, 1, limit=400)
    prefix = bool(current) and norm_ws(translated).startswith(norm_ws(current)) and len(current) + 8 < len(opening)
    chopped = not prose_is_russian(current) or (current and current[-1] not in ".!?…") or prefix
    if chopped:
        statement.description = fresh
        statement.headline = opening


def _translate_context(
    statements: list,
    *,
    api_key: str,
    base_url: str,
    model: str,
    on_note,
    translations: dict | None = None,
    remember=None,
) -> None:
    """Context notes are 1–3 Russian sentences. Translate only those still in another language."""
    cache = translations if translations is not None else {}
    pending = [
        statement
        for statement in statements
        if statement.bucket == "context" and statement.description and not prose_is_russian(statement.description)
    ]
    still = []
    for statement in pending:
        cached = cache.get(digest(statement.description))
        if cached and prose_is_russian(cached):
            statement.description = cached
        else:
            still.append(statement)
    if not still or not api_key:
        return
    translator = LiveLLM(
        api_key=api_key,
        base_url=base_url or "https://api.x.ai/v1",
        model=model or "grok-4",
        timeout=25,
    )
    for index, statement in enumerate(still[:15], start=1):
        if on_note:
            on_note(f"Перевод контекста {index} из {min(len(still), 15)}")
        source = statement.description
        translated = translator.translate(source[:700], statement.language or "und")
        if translated and prose_is_russian(translated):
            statement.description = translated
            cache[digest(source)] = translated
            if remember:
                remember()
