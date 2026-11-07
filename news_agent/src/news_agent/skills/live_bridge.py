"""Connect the registered skills to the live sweep.

The button still walks the whole source registry. These skills then decide who
stays, which quote is verbatim, and which same-looking posts must not be glued.
"""

from __future__ import annotations

from news_agent.extraction.quotes import quote_is_substring
from news_agent.rules.who import is_excluded_country, norm_name
from news_agent.skills.event_clusterer import cluster_fragments
from news_agent.skills.person_resolver import resolve_person
from news_agent.skills.query_builder import build_queries
from news_agent.skills.quote_extractor import extract_quotes

SKILLS_ON_THE_RUN = (
    "source_router",
    "query_builder",
    "person_resolver",
    "quote_extractor",
    "event_clusterer",
    "web_search",
    "google_search",
    "youtube_search",
    "speaker_attribution",
    "satire_fake",
    "originals_lock",
)


def apply_live_skills(drafts: list, catalog, stats: dict | None = None) -> None:
    book = stats if stats is not None else {}
    book["skills"] = list(SKILLS_ON_THE_RUN)
    book["resolver_drop_ru"] = 0
    book["extractor_quotes"] = 0
    for draft in drafts:
        if _drop_excluded_author(draft, catalog):
            book["resolver_drop_ru"] = int(book["resolver_drop_ru"]) + 1
        if _fill_verified_quote(draft):
            book["extractor_quotes"] = int(book["extractor_quotes"]) + 1
    book["queries_built"] = _count_queries(drafts, catalog)
    book["cluster_splits"] = _split_blocked(drafts)


def _drop_excluded_author(draft, catalog) -> bool:
    name = (draft.person_name or "").strip()
    if not name:
        return False
    result = resolve_person(
        {
            "target": {
                "kind": "person",
                "name": name,
                "country_or_organ": draft.country or "",
                "position_claimed": draft.position_at_time or "",
            },
            "context": {"topic_relevant": True if draft.topics else None, "source_priority": 1},
        },
        catalog,
    )
    resolved = result["resolved"]
    if "И.О." in resolved["notes"]:
        draft.acting = True
    if resolved.get("position_changed") and resolved.get("position_at_statement"):
        draft.position_at_time = resolved["position_at_statement"]
    if resolved["status"] == "DROP" and resolved["scope"] == "RU_BY" and not is_excluded_country(draft.country):
        draft.forbidden = True
        note = "РОССИЯ/БЕЛАРУСЬ НЕ ОТСЛЕЖИВАЮТСЯ КАК АВТОР"
        draft.ref_note = f"{draft.ref_note}; {note}" if draft.ref_note else note
        return True
    return resolved["status"] == "DROP" and resolved["scope"] == "RU_BY"


def _fill_verified_quote(draft) -> bool:
    if (draft.quote or "").strip():
        if not quote_is_substring(draft.quote, draft.text):
            draft.quote = None
            draft.quote_valid = False
            draft.quote_rejected_reason = "ЦИТАТА НЕ ПОДТВЕРЖДЕНА: фрагмент не найден в тексте источника"
        return False
    text = draft.text or ""
    if len(text) < 200 or not (draft.person_name or draft.organ_name):
        return False
    extracted = extract_quotes(
        {
            "source": {
                "source_id": draft.source_name or "item",
                "url": draft.url,
                "source_priority": 1,
                "source_type": "media",
                "publisher": draft.source_name or "",
                "access_status": "full",
                "language_hint": draft.language or "",
            },
            "raw": {"text": text},
            "targets": [
                {
                    "kind": "organ" if draft.organ_name and not draft.person_name else "person",
                    "name": draft.person_name or draft.organ_name,
                    "position": draft.position_at_time or "",
                    "aliases": [draft.person_name] if draft.person_name else [],
                }
            ],
            "event_hint": {"venue_type": draft.event_type or "statement", "occasion": draft.event_occasion or ""},
            "time_hint": {
                "statement_time_utc3": draft.statement_at.isoformat() if draft.statement_at else "",
                "date_precision": "minute" if draft.statement_at else "unknown",
            },
        }
    )
    if extracted.get("status") == "REQUIRES_HUMAN_REVIEW":
        return False
    verified = [
        item
        for item in extracted.get("fragments") or []
        if item.get("quote_validation", {}).get("status") == "VERIFIED" and item.get("material_type") in {"A", "Б"}
    ]
    if not verified:
        return False
    best = max(verified, key=lambda item: len(item.get("text") or ""))
    speech = (best.get("text") or "").replace("[…]", " ").strip()
    if not speech or not quote_is_substring(speech, text):
        return False
    draft.quote = speech
    draft.quote_valid = True
    draft.material_hint = "A" if best.get("material_type") == "A" else "B"
    return True


def _count_queries(drafts, catalog) -> int:
    seen = set()
    total = 0
    for draft in drafts:
        name = (draft.person_name or draft.organ_name or "").strip()
        if not name or name in seen or draft.forbidden:
            continue
        seen.add(name)
        if len(seen) > 30:
            break
        built = build_queries(
            {
                "target": {
                    "name": name,
                    "country_or_organ": draft.country or "",
                    "position_claimed": draft.position_at_time or "",
                },
                "topics": {"main": (draft.topics or ["Т-3"])[0]},
                "route": {"route": [], "trace": {"languages": ["en", "de"]}},
                "languages": ["en", "de"],
            },
            catalog,
        )
        total += len(built.get("queries") or [])
    return total


def _split_blocked(drafts) -> int:
    groups: dict[str, list] = {}
    for draft in drafts:
        if draft.forbidden or not (draft.person_name and (draft.quote or draft.text)):
            continue
        groups.setdefault(norm_name(draft.person_name), []).append(draft)
    splits = 0
    for bucket in groups.values():
        if len(bucket) < 2:
            continue
        splits += _split_group(bucket)
    return splits


def _split_group(drafts) -> int:
    fragments = []
    by_id = {}
    for index, draft in enumerate(drafts):
        if draft.forbidden or not (draft.person_name and (draft.quote or draft.text)):
            continue
        fragment_id = f"d{index}"
        by_id[fragment_id] = draft
        moment = draft.statement_at or draft.published_at
        fragments.append(
            {
                "fragment_id": fragment_id,
                "person": {"name": draft.person_name, "rank": 3, "position": draft.position_at_time or ""},
                "material_type": draft.material_hint or "A",
                "source": {"source_id": draft.source_name or "item", "url": draft.url, "source_priority": 1, "source_type": "media"},
                "statement_time_utc3": moment.isoformat() if moment else "",
                "date_precision": "minute" if moment else "unknown",
                "venue": draft.event_title or draft.event_type or "statement",
                "venue_type": _venue(draft),
                "occasion": draft.event_occasion or "",
                "text": draft.quote or "",
                "lang": draft.language or "",
            }
        )
    if len(fragments) < 2:
        return 0
    clustered = cluster_fragments({"fragments": fragments})
    splits = 0
    for pair in clustered.get("blocked_pairs") or []:
        left = by_id.get(pair["pair"][0])
        right = by_id.get(pair["pair"][1])
        if left is None or right is None or not _same_bucket(left, right):
            continue
        _force_split(left)
        _force_split(right)
        splits += 1
    return splits


def _same_bucket(left, right) -> bool:
    if left.event_key and right.event_key:
        return left.event_key == right.event_key
    return norm_name(left.person_name) == norm_name(right.person_name) and norm_name(left.quote or "")[:60] == norm_name(right.quote or "")[:60] and bool(norm_name(left.quote or ""))


def _force_split(draft) -> None:
    moment = draft.statement_at or draft.published_at
    day = moment.date().isoformat() if moment else "undated"
    draft.event_key = f"split-{norm_name(draft.person_name)}-{day}-{norm_name(draft.quote or draft.item_id)[:40]}"


def _venue(draft) -> str:
    url = (draft.url or "").lower()
    if "t.me/" in url or "x.com/" in url or "twitter.com/" in url:
        return "post"
    kind = (draft.event_type or "").lower()
    if "интерв" in kind:
        return "interview"
    if "бриф" in kind or "пресс" in kind:
        return "press_conference"
    return "statement"
