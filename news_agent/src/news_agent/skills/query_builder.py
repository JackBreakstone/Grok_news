"""SKILL #2: Query Builder.

Builds a deterministic search matrix for one target. It does not open pages,
extract quotes, or decide whether a sentence was said.
"""

from __future__ import annotations

import hashlib
from datetime import datetime
from urllib.parse import urlparse

from news_agent.models import Catalog
from news_agent.rules.who import norm_name
from news_agent.skills.source_router import _CYR

_OFFICE_EN = (
    ("председатель европейской комиссии", "President of the European Commission"),
    ("канцлер", "Chancellor"),
    ("премьер", "Prime Minister"),
    ("министр иностран", "foreign minister"),
    ("министр оборон", "defence minister"),
    ("президент", "President"),
)


def build_queries(request: dict, catalog: Catalog | None = None) -> dict:
    """Return the query matrix. The same input always gives the same query ids."""
    target = dict(request.get("target") or {})
    topics = dict(request.get("topics") or {})
    route = request.get("route") or {}
    steps = list(route.get("route") or [])
    languages = _languages(request.get("languages") or (route.get("trace") or {}).get("languages") or [], target)
    name = (target.get("name") or target.get("person_name") or "").strip()
    days = _days(request.get("time_window") or {})
    names = _name_variants(name, target.get("aliases") or [], catalog)
    positions = _position_variants(target.get("position_claimed") or target.get("position") or "")
    noise = "" if str(topics.get("main") or "") in {"Т-3.45", "T-3.45"} else " -sports -culture -obituary"
    queries: list[dict] = []
    seen: set[str] = set()

    def add(text: str, method: str, language: str, priority: int, source_id: str) -> None:
        if not text or text in seen:
            return
        seen.add(text)
        queries.append(
            {
                "query_id": hashlib.sha1(f"{name}|{method}|{language}|{text}".encode()).hexdigest()[:12],
                "query": text,
                "source_method": method,
                "language": language,
                "priority": priority,
                "url_template": text,
                "source_id": source_id,
            }
        )

    primary = languages[0] if languages else "en"
    for step in steps:
        if step.get("priority") != 1 or len(queries) >= 15:
            continue
        domain = urlparse(step.get("url") or "").netloc
        if not domain:
            continue
        add(f'site:{domain} "{name}" when:{days}d{noise}', step.get("method") or "scrape", primary, 1, step.get("source_id") or "")
    for language in languages[:3]:
        add(f'"{name}" when:{days}d{noise}', "google_news_site", language, 1, "google_news")
    if names.get("surname") and names["surname"] != name:
        add(f'"{names["surname"]}" when:{days}d{noise}', "google_news_site", primary, 2, "google_news")

    payload = {
        "queries": queries,
        "query_matrix": {"days": days, "noise": noise.strip(), "languages": languages},
        "name_variants": names,
        "position_variants": positions,
        "trace": {"query_count": len(queries), "languages": languages},
    }
    violations = _validate(payload, bool(steps))
    if violations:
        payload["status"] = "INVALID_QUERIES"
        payload["violations"] = violations
    return payload


def _name_variants(name: str, aliases: list, catalog: Catalog | None) -> dict:
    parts = [part for part in name.split() if part]
    surname = parts[-1] if parts else ""
    unique = False
    if catalog is not None and len(surname) >= 4:
        hits = [person for person in catalog.persons if norm_name(person.full_name).split()[-1:] == [norm_name(surname)]]
        unique = len(hits) == 1
    translit = name.translate(_CYR)
    cases = [surname] if surname else []
    if surname and _cyrillic(surname) and surname[-1].lower() not in "аяыиеёю":
        cases.extend(f"{surname}{ending}" for ending in ("а", "у", "ом", "е"))
    return {
        "full": name,
        "surname": surname if unique else None,
        "translit": translit if translit != name else None,
        "aliases": [str(item) for item in aliases if item],
        "cases": cases,
    }


def _position_variants(position: str) -> dict:
    text = norm_name(position)
    english = next((label for needle, label in _OFFICE_EN if needle in text), "")
    return {"local": position, "en": english, "institutional": position}


def _languages(given: list, target: dict) -> list[str]:
    country = norm_name(target.get("country_or_organ") or target.get("country") or "")
    languages = []
    for code in list(given) + (["uk", "en", "ru"] if "украин" in country else ["en"]):
        if code and code not in languages:
            languages.append(code)
    if "украин" in country:
        for code in ("uk", "en", "ru"):
            if code not in languages:
                languages.append(code)
    if len(languages) < 2 and "de" not in languages:
        languages.append("de")
    return languages


def _days(window: dict) -> int:
    since = _parse(window.get("since"))
    until = _parse(window.get("until"))
    if since is None or until is None:
        return 2
    span = abs((until - since).total_seconds()) / 86400
    return max(1, min(14, int(span) + 1))


def _parse(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _cyrillic(value: str) -> bool:
    return any("а" <= char.lower() <= "я" or char.lower() == "ё" for char in value)


def _validate(payload: dict, had_steps: bool) -> list[str]:
    errors = []
    languages = payload["trace"]["languages"]
    if len(languages) < 2:
        errors.append("языков меньше двух")
    if had_steps and not payload["queries"]:
        errors.append("маршрут был, запросов нет")
    seen = set()
    for item in payload["queries"]:
        for field in ("query", "source_method", "language", "priority", "url_template"):
            if item.get(field) in (None, ""):
                errors.append(f"{item.get('query_id')}: пустое поле {field}")
        if item["query_id"] in seen:
            errors.append(f"дубль query_id {item['query_id']}")
        seen.add(item["query_id"])
        if "when:" not in item["query"]:
            errors.append(f"{item['query_id']}: нет окна when:Nd")
    return errors
