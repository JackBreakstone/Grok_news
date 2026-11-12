"""Orchestrator. It calls the five skills in order and does not write the quote."""

from __future__ import annotations

from datetime import datetime

from news_agent.models import Catalog
from news_agent.skills.event_clusterer import cluster_fragments
from news_agent.skills.person_resolver import resolve_person
from news_agent.skills.query_builder import build_queries
from news_agent.skills.quote_extractor import extract_quotes
from news_agent.skills.source_router import build_route

RULE_MATRIX = [
    {"rule": "O-1.1", "skill": "person_resolver", "test": "test_person_resolver.py"},
    {"rule": "O-1.6", "skill": "person_resolver", "test": "test_special_cases_override_the_directory_rank"},
    {"rule": "O-2.5", "skill": "quote_extractor", "test": "test_quote_extractor.py"},
    {"rule": "O-3.3", "skill": "source_router", "test": "test_source_router.py"},
    {"rule": "O-6.6", "skill": "event_clusterer", "test": "test_event_clusterer.py"},
    {"rule": "O-6.7", "skill": "event_clusterer", "test": "test_council_example_glues_one_speech_and_keeps_the_next_day_apart"},
    {"rule": "O-8.1", "skill": "orchestrator", "test": "test_orchestrator.py"},
    {"rule": "O-9.3", "skill": "person_resolver", "test": "test_russia_ally_and_mayor_do_not_enter_the_main_review"},
]


def run_pipeline(request: dict, catalog: Catalog | None = None) -> dict:
    """One pass from found material to a report. No network, no invented words."""
    book = catalog or _catalog()
    run = dict(request.get("run") or {})
    topics = dict(request.get("topics") or {})
    materials = list(request.get("materials") or [])
    mode = run.get("mode") or "full"
    logs = []
    review_queue = []
    drop_log = []
    not_extracted = []
    suggestions = []
    traces = []
    blocks = []
    context_blocks = []

    for target in request.get("targets") or []:
        log, route, queries = _plan(target, topics, run, book)
        logs.append(log)
        traces.append({"target": target.get("name"), "router": _brief_route(route), "queries": _brief_queries(queries)})
        if log.get("stop"):
            if log["stop"] == "RU_BY":
                drop_log.append({"target": target.get("name"), "reason": "RU_BY"})
            continue
        if mode == "dry_run":
            log["stop"] = "dry_run"
            continue
        kept, skipped = _collect(target, materials, topics, review_queue, drop_log, not_extracted, suggestions, book)
        if skipped:
            log["stop"] = skipped
            review_queue.append({"target": target.get("name"), "reason": skipped})
            continue
        if not kept:
            log["fragments"] = 0
            continue
        clustering = cluster_fragments({"fragments": kept, "time_window": run.get("time_window") or {}})
        traces[-1]["cluster"] = {
            "events": len(clustering.get("events") or []),
            "blocked": len(clustering.get("blocked_pairs") or []),
            "warnings": (clustering.get("trace") or {}).get("warnings") or [],
        }
        if clustering.get("status") == "INVALID_CLUSTERING":
            log["stop"] = "INVALID_CLUSTERING"
            review_queue.append({"target": target.get("name"), "reason": "INVALID_CLUSTERING"})
            continue
        if any("больше 8" in item for item in (clustering.get("trace") or {}).get("warnings") or []):
            review_queue.append({"target": target.get("name"), "reason": "cluster_over_8"})
        main, extra = _render_events(clustering, kept, topics)
        blocks.extend(main)
        context_blocks.extend(extra)
        log["fragments"] = len(kept)
        log["events"] = len(clustering.get("events") or [])

    markdown = _document(run, blocks, context_blocks, bool(review_queue))
    service = {
        "drop_log": drop_log,
        "not_extracted": not_extracted,
        "review_queue": review_queue,
        "suggestions": suggestions,
        "trace": traces,
        "rule_matrix": RULE_MATRIX,
    }
    return {
        "logs": logs,
        "markdown": markdown,
        "service": service,
        "stats": {
            "targets": len(request.get("targets") or []),
            "blocks": len(blocks),
            "additional_context": len(context_blocks),
            "review_queue": len(review_queue),
        },
        "checklist": _checklist(blocks, service, logs, markdown),
    }


def _plan(target: dict, topics: dict, run: dict, book: Catalog):
    route = build_route(
        {
            "target": _router_target(target),
            "time_window": run.get("time_window") or {},
            "topic_hint": topics.get("main") or "",
        },
        book,
    )
    scope = (route.get("trace") or {}).get("scope")
    log = {"target": target.get("name"), "skills": ["source_router"], "stop": None}
    if route.get("status") == "INVALID_ROUTE":
        log["stop"] = "INVALID_ROUTE"
        return log, route, {}
    if scope == "out_of_scope":
        log["stop"] = "RU_BY"
        return log, route, {}
    queries = build_queries(
        {
            "target": target,
            "topics": topics,
            "time_window": run.get("time_window") or {},
            "route": route,
            "languages": (route.get("trace") or {}).get("languages") or [],
        },
        book,
    )
    log["skills"].append("query_builder")
    if queries.get("status") == "INVALID_QUERIES":
        log["stop"] = "INVALID_QUERIES"
    return log, route, queries


def _collect(target, materials, topics, review_queue, drop_log, not_extracted, suggestions, book):
    kept = []
    own = [item for item in materials if not item.get("target_name") or item.get("target_name") == target.get("name")]
    for material in own:
        extracted = extract_quotes(
            {
                "source": material.get("source") or {},
                "raw": material.get("raw") or {},
                "targets": [_extractor_target(target)],
                "event_hint": material.get("event_hint") or {},
                "time_hint": material.get("time_hint") or {},
                "proposed_spans": material.get("proposed_spans") or [],
                "independent_sources": material.get("independent_sources") or 1,
            }
        )
        not_extracted.extend(extracted.get("not_extracted") or [])
        if extracted.get("status") == "REQUIRES_HUMAN_REVIEW":
            review_queue.append({"target": target.get("name"), "url": (material.get("source") or {}).get("url"), "reason": "REQUIRES_HUMAN_REVIEW"})
            continue
        for fragment in extracted.get("fragments") or []:
            if fragment.get("quote_validation", {}).get("status") == "FAILED":
                review_queue.append({"target": target.get("name"), "reason": "FAILED"})
                continue
            resolved = resolve_person(
                {
                    "target": {
                        "kind": "organ" if fragment.get("author_type") == "organ" else "person",
                        "name": (fragment.get("person") or {}).get("name") or target.get("name"),
                        "aliases": target.get("aliases") or [],
                        "country_or_organ": target.get("country_or_organ") or "",
                        "position_claimed": (fragment.get("person") or {}).get("position") or target.get("position_claimed") or "",
                    },
                    "context": {
                        "source_priority": (fragment.get("source") or {}).get("source_priority") or 3,
                        "source_type": (fragment.get("source") or {}).get("source_type") or "",
                        "topic_relevant": topics.get("topic_relevant", True if topics.get("main") else None),
                    },
                },
                book,
            )
            status = resolved["resolved"]["status"]
            if status == "DROP":
                drop_log.append({"fragment_id": fragment.get("fragment_id"), "trace": resolved.get("trace"), "scope": resolved["resolved"].get("scope")})
                continue
            if status == "AMBIGUOUS":
                review_queue.append({"fragment_id": fragment.get("fragment_id"), "reason": "AMBIGUOUS", "candidates": resolved.get("candidates") or []})
                continue
            if status not in {"IN_SCOPE", "ADDITIONAL_CONTEXT"}:
                drop_log.append({"fragment_id": fragment.get("fragment_id"), "status": status})
                continue
            fragment["resolved"] = resolved["resolved"]
            if resolved["resolved"].get("rank"):
                fragment["person"]["rank"] = resolved["resolved"]["rank"]
            suggestions.extend(resolved["resolved"].get("suggestions") or [])
            kept.append(fragment)
    return kept, None


def _render_events(clustering: dict, fragments: list[dict], topics: dict) -> tuple[list[str], list[str]]:
    by_id = {item["fragment_id"]: item for item in fragments}
    main, extra = [], []
    for event in clustering.get("events") or []:
        members = [by_id[item] for item in event["fragment_ids"] if item in by_id]
        if not members:
            continue
        lead = members[0]
        section = (lead.get("resolved") or {}).get("output_section") or "main"
        text = _block(event, members, topics)
        if section == "additional_context":
            extra.append(text)
        else:
            main.append(text)
    return main, extra[:10]


def _block(event: dict, members: list[dict], topics: dict) -> str:
    lead = members[0]
    person = lead.get("person") or {}
    stamp = _stamp(lead.get("statement_time_utc3") or event.get("time_utc3") or "")
    who = ", ".join(part for part in (person.get("position") or "", person.get("name") or "") if part)
    kind = lead.get("material_type") or "A"
    speech = _speech(lead)
    header = ""
    if (event.get("grouping_header") or {}).get("required"):
        header = (event["grouping_header"].get("text") or "") + "\n\n"
    reliability = _reliability(members)
    occasion = lead.get("occasion") or event.get("name") or "СОБЫТИЕ НЕ УСТАНОВЛЕНО"
    lines = [
        header + f"### [{stamp}] — {who}",
        f"**Событие:** {lead.get('venue_type') or 'statement'} — {occasion}",
        f"**Тема:** {topics.get('main') or 'Т-3'}",
        f"**Тип материала:** {kind}",
        f"**Достоверность:** {reliability}",
        f"**Описание:** {who} — {occasion}.",
        f"**ПРЯМАЯ РЕЧЬ (перевод):** {speech if (lead.get('lang') or '').startswith('ru') else '«ПЕРЕВОД НЕ ВЫПОЛНЕН»'}",
        "<details><summary>ПРЯМАЯ РЕЧЬ (оригинал)</summary>",
        speech,
        "</details>",
        f"**Отсылки:** {(lead.get('source') or {}).get('url') or ''}",
        "**Служебное:** " + _service_line(lead, members),
    ]
    return "\n".join(lines)


def _speech(fragment: dict) -> str:
    text = (fragment.get("text") or "").strip()
    if fragment.get("material_type") in {"В", "C"}:
        return text.replace("«", "").replace("»", "")
    if text.startswith("«") and text.endswith("»"):
        return text
    return f"«{text}»"


def _reliability(members: list[dict]) -> str:
    official = [item for item in members if item.get("primary_source")]
    outlets = {(item.get("source") or {}).get("source_id") for item in members}
    priority_one = [item for item in members if (item.get("source") or {}).get("source_priority") == 1]
    if official and len(outlets) >= 2:
        return "ПОДТВЕРЖДЕНО"
    if official or len(priority_one) >= 2:
        return "ВЕРОЯТНО"
    return "ТРЕБУЕТ ПРОВЕРКИ"


def _service_line(lead: dict, members: list[dict]) -> str:
    notes = list((lead.get("resolved") or {}).get("notes") or [])
    notes.extend(lead.get("warnings") or [])
    notes.extend(lead.get("notes") or [])
    if lead.get("date_precision") == "unknown":
        notes.append("ДАТА ВЫСКАЗЫВАНИЯ НЕ УСТАНОВЛЕНА")
    if not lead.get("primary_source"):
        notes.append("ПЕРВОИСТОЧНИК НЕ ЭТОТ МАТЕРИАЛ")
    validation = (lead.get("quote_validation") or {}).get("status") or ""
    if validation:
        notes.append(validation)
    if len(members) > 1:
        notes.append("склеено фрагментов: " + str(len(members)))
    return "; ".join(dict.fromkeys(note for note in notes if note))


def _document(run: dict, blocks: list[str], context: list[str], review: bool) -> str:
    window = run.get("time_window") or {}
    title = f"Обзор [{_bound(window.get('since'))} - {_bound(window.get('until'))}] (UTC+3)."
    if review:
        title += "\n\n⚠ ЕСТЬ МАТЕРИАЛЫ НА РУЧНОЕ РЕВЬЮ"
    if not blocks and not context:
        return title + "\n\nЗа период высказываний, соответствующих правилам отбора, не обнаружено."
    toc = "\n".join(f"{index}. {line.splitlines()[0].lstrip('#').strip()}" for index, line in enumerate(blocks, start=1))
    parts = [title, "", "<details><summary>Оглавление</summary>", "", toc, "", "</details>", ""]
    if blocks:
        parts.append("## Главное за период")
        parts.append("")
        parts.extend(_highlights(blocks))
        parts.append("")
        parts.append("\n\n".join(blocks))
    if context:
        parts.append("")
        parts.append("## Дополнительный контекст")
        parts.append("")
        parts.append("\n\n".join(context))
    return "\n".join(parts).strip() + "\n"


def _highlights(blocks: list[str]) -> list[str]:
    lines = []
    for block in blocks[:10]:
        head = block.splitlines()[0]
        if head.startswith("Событие:"):
            head = block.splitlines()[2] if len(block.splitlines()) > 2 else head
        lines.append("- " + head.lstrip("#").strip())
    return lines


def _checklist(blocks, service, logs, markdown: str) -> dict:
    body = "\n".join(blocks)
    return {
        "targets_accounted": all(item.get("skills") for item in logs),
        "no_failed_quote_in_main": "FAILED" not in body,
        "review_marked": (not service["review_queue"]) or "РУЧНОЕ РЕВЬЮ" in markdown,
        "service_attached": all(key in service for key in ("drop_log", "not_extracted", "review_queue", "suggestions", "trace", "rule_matrix")),
    }


def _router_target(target: dict) -> dict:
    if target.get("kind") == "organ":
        return {"person_name": "", "organ": target.get("name") or "", "country": target.get("country_or_organ") or "", "position": target.get("name") or ""}
    return {
        "person_name": target.get("name") or "",
        "country": target.get("country_or_organ") or "",
        "position": target.get("position_claimed") or "",
        "organ": target.get("country_or_organ") or "",
    }


def _extractor_target(target: dict) -> dict:
    return {
        "kind": target.get("kind") or "person",
        "name": target.get("name") or "",
        "aliases": target.get("aliases") or [],
        "rank": target.get("rank") or 3,
        "position": target.get("position_claimed") or "",
        "country": target.get("country_or_organ") or "",
    }


def _brief_route(route: dict) -> dict:
    return {"steps": len(route.get("route") or []), "scope": (route.get("trace") or {}).get("scope"), "status": route.get("status")}


def _brief_queries(queries: dict) -> dict:
    return {"count": len(queries.get("queries") or []), "status": queries.get("status")}


def _stamp(value: str) -> str:
    moment = _parse(value)
    if moment is None:
        return "ДАТА ВЫСКАЗЫВАНИЯ НЕ УСТАНОВЛЕНА"
    return moment.strftime("%H:%M, %d.%m.%Y")


def _bound(value: str | None) -> str:
    moment = _parse(value or "")
    if moment is None:
        return "—"
    return moment.strftime("%H:%M; %d.%m.%Y")


def _parse(value: str) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _catalog() -> Catalog:
    from news_agent.seed import load_catalog

    return load_catalog()
