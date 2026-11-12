"""SKILL #1: Source Router.

Builds an ordered collection route for one person or organ. It does not open
pages, extract quotes, translate, or score reliability.
"""

from __future__ import annotations

from datetime import datetime
from urllib.parse import urlparse

from news_agent.models import Catalog, PersonRecord, SourceRecord
from news_agent.rules.who import (
    is_bih_presidency,
    is_excluded_country,
    match_person,
    match_typical,
    norm_name,
)

ERROR_CODES = {
    "BLOCKED": "403 / 429 / robots; backoff, then google_news_site",
    "DEAD_LINK": "404 / 410; mark and use google_news_site",
    "TIMEOUT": "no response; one longer retry, then google_news_site",
    "PAYWALL": "paid access; reference only, no quote",
    "EMPTY_RSS": "feed empty for the window; scrape, then google_news_site",
    "LAYOUT_CHANGED": "selector missing; google_news_site and flag the parser",
    "LANG_MISMATCH": "unexpected language; try another Google News hl",
}

LIMITS = {
    "per_domain_rps": 1,
    "max_connections": 10,
    "robots": "check_before_scrape",
    "paywall": "reference_only",
    "cache": "per_run_url_etag",
}

_EU = {"ес", "евросоюз", "европейский союз", "european union"}
_NATO = {"нато", "nato"}
_HL = {
    "en": ("en-US", "US", "US:en"),
    "de": ("de", "DE", "DE:de"),
    "fr": ("fr", "FR", "FR:fr"),
    "pl": ("pl", "PL", "PL:pl"),
    "uk": ("uk", "UA", "UA:uk"),
    "it": ("it", "IT", "IT:it"),
    "es": ("es", "ES", "ES:es"),
    "ro": ("ro", "RO", "RO:ro"),
    "cs": ("cs", "CZ", "CZ:cs"),
    "nl": ("nl", "NL", "NL:nl"),
}
_COUNTRY_LANG = {
    "австрия": ["de"],
    "албания": ["sq"],
    "бельгия": ["fr", "nl"],
    "болгария": ["bg"],
    "босния и герцеговина": ["bs"],
    "великобритания": ["en"],
    "венгрия": ["hu"],
    "германия": ["de"],
    "греция": ["el"],
    "дания": ["da"],
    "ирландия": ["en", "ga"],
    "исландия": ["is"],
    "испания": ["es"],
    "италия": ["it"],
    "кипр": ["el"],
    "латвия": ["lv"],
    "литва": ["lt"],
    "люксембург": ["fr"],
    "мальта": ["mt", "en"],
    "молдова": ["ro"],
    "нидерланды": ["nl"],
    "норвегия": ["no"],
    "польша": ["pl"],
    "португалия": ["pt"],
    "румыния": ["ro"],
    "сербия": ["sr"],
    "словакия": ["sk"],
    "словения": ["sl"],
    "украина": ["uk"],
    "финляндия": ["fi"],
    "франция": ["fr"],
    "хорватия": ["hr"],
    "чехия": ["cs"],
    "швейцария": ["de", "fr"],
    "швеция": ["sv"],
    "эстония": ["et"],
    "сша": ["en"],
}
_ALIASES = {
    "урсула фон дер ляйен": [
        "von der Leyen",
        "Ursula von der Leyen",
        "European Commission President",
        "Commission President",
    ],
    "фридрих мерц": ["Merz", "Bundeskanzler Merz", "Chancellor Merz", "Friedrich Merz"],
    "денис шмыгаль": ["Shmyhal", "Denys Shmyhal", "Шмигаль"],
    "радослав сикорский": ["Sikorski", "Radosław Sikorski", "Minister Spraw Zagranicznych"],
}
_CYR = str.maketrans(
    {
        "а": "a",
        "б": "b",
        "в": "v",
        "г": "h",
        "ґ": "g",
        "д": "d",
        "е": "e",
        "є": "ie",
        "ж": "zh",
        "з": "z",
        "и": "y",
        "і": "i",
        "ї": "i",
        "й": "i",
        "к": "k",
        "л": "l",
        "м": "m",
        "н": "n",
        "о": "o",
        "п": "p",
        "р": "r",
        "с": "s",
        "т": "t",
        "у": "u",
        "ф": "f",
        "х": "kh",
        "ц": "ts",
        "ч": "ch",
        "ш": "sh",
        "щ": "shch",
        "ь": "",
        "ю": "iu",
        "я": "ia",
        "ы": "y",
        "э": "e",
    }
)


def build_route(request: dict, catalog: Catalog) -> dict:
    """Return the route JSON for one target. Invalid routes keep the violations."""
    target = dict(request.get("target") or {})
    hint = _material_hint(request.get("material_type_hint"))
    window = dict(request.get("time_window") or {})
    known = {item.rstrip("/") for item in request.get("known_urls") or [] if item}
    days = _window_days(window)
    person = match_person(target.get("person_name"), catalog.persons)
    scope = _scope(target, person)
    languages = _languages(scope, target, person)
    specials = _specials(target, person)
    notes: list[str] = []
    if person is None and (target.get("person_name") or "").strip():
        notes.append("NO_PERSON_IN_REGISTRY")
        typical = match_typical(target.get("position"), catalog.typical)
        if typical is not None:
            notes.append(f"ранг по типовой должности: {typical.rank}")
    if hint != "any":
        notes.append(f"material_type_hint={hint}; маршрут не фильтруется по типу, тип решает экстрактор")
    notes.append("last_updated без открытия страниц: источник с RSS идёт раньше источника без RSS")
    notes.append("scrape только после robots.txt; paywall не обходится, цитата с платной страницы не берётся")

    if scope == "out_of_scope":
        return {
            "route": [],
            "fallback_chain": [],
            "excluded": _named_excluded(catalog, "Россия/Беларусь — out of scope"),
            "notes": notes
            + ["Россия/Беларусь — не отслеживается как автор; может использоваться только как событие-триггер"],
            "limits": dict(LIMITS),
            "trace": _trace(scope, languages, specials, person is not None, target, person),
        }

    pool, excluded = _pool(catalog, scope, target, person, known)
    ranked = sorted(pool, key=lambda source: _sort_key(source, person))
    route = [_step(index + 1, source, person, days, languages[0] if languages else "en") for index, source in enumerate(ranked)]
    payload = {
        "route": route,
        "fallback_chain": _fallback_chain(pool),
        "excluded": excluded,
        "notes": notes,
        "limits": dict(LIMITS),
        "trace": _trace(scope, languages, specials, person is not None, target, person),
    }
    violations = validate_route(payload, [source_id(source) for source in pool if source.priority == 1])
    if violations:
        payload["status"] = "INVALID_ROUTE"
        payload["violations"] = violations
    return payload


def validate_route(payload: dict, priority_one_ids: list[str]) -> list[str]:
    """Rules of step 6. Empty list means the route may be issued."""
    errors: list[str] = []
    route = payload.get("route") or []
    seen: set[str] = set()
    covered = {item["source_id"] for item in route}
    excluded_ids = set()
    for item in payload.get("excluded") or []:
        if item.get("source_id"):
            excluded_ids.add(item["source_id"])
    for source_id_value in priority_one_ids:
        if source_id_value not in covered and source_id_value not in excluded_ids:
            errors.append(f"priority=1 не покрыт: {source_id_value}")
    for step in route:
        for field in ("url", "method", "priority", "fallback"):
            if not step.get(field) and step.get(field) != 0:
                errors.append(f"шаг {step.get('step')}: пустое поле {field}")
        if not isinstance(step.get("fallback"), list):
            errors.append(f"шаг {step.get('step')}: fallback не список")
        identifier = step.get("source_id") or ""
        if identifier in seen:
            errors.append(f"дубль source_id {identifier}")
        seen.add(identifier)
        if step.get("method") == "google_news_site" and not _has_when(step):
            errors.append(f"шаг {step.get('step')}: google_news_site без when:Nd")
        if "google_news_site" in (step.get("fallback") or []) and not _has_when(step):
            errors.append(f"шаг {step.get('step')}: fallback google_news_site без when:Nd")
        if step.get("method") == "scrape" and step.get("robots") != "check_before_scrape":
            errors.append(f"шаг {step.get('step')}: scrape без проверки robots.txt")
    languages = (payload.get("trace") or {}).get("languages") or []
    scope = (payload.get("trace") or {}).get("scope")
    need = 3 if scope in {"EU", "NATO"} else 2
    if scope != "out_of_scope" and len(languages) < need:
        errors.append(f"языков {len(languages)}, нужно ≥ {need}")
    limits = payload.get("limits") or {}
    if limits.get("per_domain_rps") != 1 or limits.get("max_connections") != 10:
        errors.append("rate limits не выставлены")
    trace = payload.get("trace") or {}
    for field in ("scope", "languages", "special_cases_applied", "person_in_registry"):
        if field not in trace:
            errors.append(f"trace без {field}")
    return errors


def sources_in_route_order(catalog: Catalog) -> list[SourceRecord]:
    """Period scan order: the union of national and institutional sources, without Russia or Belarus."""
    kept: list[SourceRecord] = []
    for source in catalog.sources:
        if source.is_candidate and not catalog.activate_candidates:
            continue
        if not source.enabled and not (source.is_candidate and catalog.activate_candidates):
            continue
        if is_excluded_country(source.country):
            continue
        kept.append(source)
    kept.sort(key=lambda source: (source.priority, 0 if _has_rss(source) else 1, _type_rank(source), source.ext_number or 0))
    return kept


def source_id(source: SourceRecord) -> str:
    if source.ext_number:
        return f"s{source.ext_number}"
    slug = norm_name(source.name).replace(" ", "_")[:24] or "candidate"
    return f"c{source.id or 0}_{slug}"


def _step(number: int, source: SourceRecord, person: PersonRecord | None, days: int, lang: str) -> dict:
    method = _method(source)
    fallback = _fallback(source, method)
    google = _google_news_url(source, days, lang)
    step = {
        "step": number,
        "source_id": source_id(source),
        "name": source.name,
        "url": source.url,
        "method": method,
        "priority": source.priority,
        "expected_type": _expected_type(source),
        "fallback": fallback,
        "why": _why(source, method, person),
        "wave": _wave(source.priority, method),
        "google_news_url": google,
    }
    if (source.rss_url or "").strip():
        step["rss_url"] = source.rss_url
    if method == "scrape":
        step["robots"] = "check_before_scrape"
    return step


def _method(source: SourceRecord) -> str:
    kind = source.source_type or ""
    lowered = kind.lower()
    has_rss = _has_rss(source)
    if "мёртв" in lowered or "мертв" in lowered:
        return "google_news_site"
    if kind == "Официальный сайт":
        return "rss" if has_rss else "scrape"
    if "аккаунт (x)" in lowered:
        return "x_user_timeline"
    if "youtube" in lowered:
        return "youtube_rss" if has_rss else "youtube_transcript"
    if "telegram" in lowered:
        return "tme_scrape"
    if kind in {"СМИ", "СМИ (Telegram)"}:
        if "telegram" in lowered:
            return "tme_scrape"
        return "rss" if has_rss else "scrape"
    if kind == "Информагентство":
        return "rss" if has_rss else "scrape"
    if "пресс-релиз" in lowered:
        return "rss" if has_rss else "scrape"
    if has_rss:
        return "rss"
    return "google_news_site"


def _fallback(source: SourceRecord, method: str) -> list[str]:
    kind = source.source_type or ""
    if method == "x_user_timeline":
        return ["x_search", "google_news_site"]
    if method in {"tme_scrape", "youtube_rss", "youtube_transcript"}:
        return ["google_news_site", "cross_source_priority_1"]
    if kind == "Официальный сайт" and method == "scrape":
        return ["google_news_site", "scrape_alternate_path", "cross_source_priority_1"]
    if kind == "Информагентство" and method == "scrape":
        return ["google_news_site", "cross_source_priority_1"]
    if method == "rss":
        return ["scrape", "google_news_site"]
    if method == "google_news_site":
        return ["cross_source_priority_1"]
    return ["google_news_site", "cross_source_priority_1"]


def _expected_type(source: SourceRecord) -> str:
    kind = (source.source_type or "").lower()
    if "аккаунт" in kind or "youtube" in kind or "telegram" in kind:
        return "A"
    if kind.startswith("сми") or "агент" in kind:
        return "В"
    return "Б"


def _why(source: SourceRecord, method: str, person: PersonRecord | None) -> str:
    own = " аккаунт этой персоны." if person and _mentions_person(source, person) else ""
    if method == "rss":
        where = "столбец RSS" if (source.rss_url or "").strip() else "адрес сам является RSS"
        return f"{source.source_type}, приоритет {source.priority}; читаем RSS ({where}), не страницу.{own}"
    if method == "x_user_timeline":
        return f"официальный аккаунт X, приоритет {source.priority}.{own}"
    if method == "tme_scrape":
        return f"официальный Telegram через t.me/s/, приоритет {source.priority}.{own}"
    if method == "scrape":
        return f"{source.source_type} без RSS, приоритет {source.priority}; лента новостей после robots.txt.{own}"
    return f"{source.source_type}, приоритет {source.priority}, метод {method}.{own}"


def _wave(priority: int, method: str) -> int:
    if priority == 1 and method in {"rss", "youtube_rss"}:
        return 1
    if priority == 1:
        return 2
    if method == "google_news_site":
        return 4
    if priority == 2 and method in {"rss", "youtube_rss"}:
        return 3
    return 4 if priority >= 3 else 3


def _pool(
    catalog: Catalog,
    scope: str,
    target: dict,
    person: PersonRecord | None,
    known: set[str],
) -> tuple[list[SourceRecord], list[dict]]:
    country = norm_name(target.get("country") or (person.country_org if person else ""))
    pool: list[SourceRecord] = []
    excluded: list[dict] = []
    for source in catalog.sources:
        if is_excluded_country(source.country):
            excluded.append({"source": source.name, "source_id": source_id(source), "reason": "Россия/Беларусь — out of scope"})
            continue
        if source.is_candidate and not catalog.activate_candidates:
            if _in_scope(source, scope, country):
                excluded.append(
                    {
                        "source": source.name,
                        "source_id": source_id(source),
                        "reason": "кандидат на включение; activate_candidates=false",
                    }
                )
            continue
        if not source.enabled and not (source.is_candidate and catalog.activate_candidates):
            if _in_scope(source, scope, country):
                excluded.append({"source": source.name, "source_id": source_id(source), "reason": "источник выключен"})
            continue
        if not _in_scope(source, scope, country):
            continue
        if _known(source, known):
            excluded.append({"source": source.name, "source_id": source_id(source), "reason": "уже собрано в предыдущем прогоне"})
            continue
        pool.append(source)
    return pool, excluded


def _in_scope(source: SourceRecord, scope: str, country: str) -> bool:
    current = norm_name(source.country)
    if scope == "EU":
        return current in _EU or current == "ес"
    if scope == "NATO":
        return current in _NATO
    if scope == "state":
        return current == country or current in _EU or current == "ес" or current in _NATO
    return False


def _named_excluded(catalog: Catalog, reason: str) -> list[dict]:
    rows = []
    for source in catalog.sources:
        if is_excluded_country(source.country):
            rows.append({"source": source.name, "source_id": source_id(source), "reason": reason})
    return rows


def _sort_key(source: SourceRecord, person: PersonRecord | None) -> tuple:
    return (
        source.priority,
        0 if _has_rss(source) else 1,
        _type_rank(source),
        0 if person and _mentions_person(source, person) else 1,
        source.ext_number or 0,
    )


def _type_rank(source: SourceRecord) -> int:
    kind = (source.source_type or "").lower()
    if kind == "официальный сайт":
        return 1
    if "youtube" in kind:
        return 2
    if "аккаунт" in kind or "telegram" in kind:
        return 3
    if "пресс-релиз" in kind:
        return 4
    if "агент" in kind:
        return 6
    return 5


def _has_rss(source: SourceRecord) -> bool:
    if (source.rss_url or "").strip():
        return True
    return _looks_like_feed(source.url or "")


def _looks_like_feed(url: str) -> bool:
    lowered = url.lower()
    return lowered.endswith(".xml") or "/rss" in lowered or "format=rss" in lowered or "feeds/" in lowered


def _known(source: SourceRecord, known: set[str]) -> bool:
    for value in (source.url, source.rss_url):
        if value and value.rstrip("/") in known:
            return True
    return False


def _mentions_person(source: SourceRecord, person: PersonRecord) -> bool:
    parts = norm_name(person.full_name).split()
    if not parts:
        return False
    surname = parts[-1]
    return len(surname) >= 4 and surname in norm_name(source.name)


def _scope(target: dict, person: PersonRecord | None) -> str:
    country = norm_name(target.get("country") or (person.country_org if person else ""))
    organ = norm_name(target.get("organ") or (person.position if person else ""))
    blob = f"{country} {organ}"
    if is_excluded_country(country) or any(token in blob.split() for token in ("россия", "беларусь", "белоруссия")):
        return "out_of_scope"
    if country in _EU or (not country and "европейск" in organ):
        return "EU"
    if country in _NATO or (not country and "нато" in organ):
        return "NATO"
    if not country:
        return "out_of_scope"
    return "state"


def _languages(scope: str, target: dict, person: PersonRecord | None) -> list[str]:
    if scope in {"EU", "NATO"}:
        return ["en", "de", "fr"]
    country = norm_name(target.get("country") or (person.country_org if person else ""))
    local = list(_COUNTRY_LANG.get(country) or [])
    languages: list[str] = []
    for code in local + ["en"]:
        if code not in languages:
            languages.append(code)
    if len(languages) < 2:
        languages.append("fr")
    return languages


def _specials(target: dict, person: PersonRecord | None) -> list[str]:
    applied: list[str] = []
    name = norm_name(target.get("person_name") or (person.full_name if person else ""))
    country = target.get("country") or (person.country_org if person else "")
    position = target.get("position") or (person.position if person else "")
    if person and person.special_rank == 1:
        applied.append("Особые случаи, п.11: приоритет 1")
    elif name in {"михаил федоров", "александр сырский", "валерий залужный"}:
        applied.append("Особые случаи, п.11: приоритет 1")
    if "швейцар" in norm_name(country):
        applied.append("Особые случаи, п.1: коллегиальный Федеральный совет")
    if is_bih_presidency(country, position):
        applied.append("Особые случаи, п.2: президиум Боснии и Герцеговины — приоритет 3")
    if norm_name(position).startswith("и о") or "и.о" in (position or "").lower():
        applied.append("Особые случаи, п.3: исполняющий обязанности")
    return applied


def _trace(scope: str, languages: list[str], specials: list[str], found: bool, target: dict, person: PersonRecord | None) -> dict:
    name = (target.get("person_name") or (person.full_name if person else "") or "").strip()
    position = target.get("position") or (person.position if person else "") or ""
    organ = target.get("organ") or ""
    key = norm_name(name)
    english = list(_ALIASES.get(key) or [])
    if not english and name:
        latin = norm_name(name).translate(_CYR)
        if latin and latin != key:
            english.append(latin)
    return {
        "scope": scope,
        "languages": languages,
        "special_cases_applied": specials,
        "person_in_registry": found,
        "query_forms": {
            "local": [item for item in (name, position) if item],
            "en": english,
            "institutional": [item for item in (organ, position) if item],
        },
    }


def _fallback_chain(pool: list[SourceRecord]) -> list[str]:
    second = [source.name for source in pool if source.priority == 2][:8]
    second_text = ", ".join(second) if second else "нет источников приоритета 2 в этом scope"
    return [
        f"если волна 1 не дала A/Б — priority 2: {second_text}",
        "если пусто — google_news_site для доменов маршрута, у которых метод сорвался",
        "cross-check: один дополнительный независимый источник приоритета 1 (O-8.1)",
    ]


def _google_news_url(source: SourceRecord, days: int, lang: str) -> str:
    hl, gl, ceid = _HL.get(lang, _HL["en"])
    site = _site_query(source.url or "")
    return (
        "https://news.google.com/rss/search?q="
        f"site:{site}+when:{days}d&hl={hl}&gl={gl}&ceid={ceid}"
    )


def _site_query(url: str) -> str:
    parsed = urlparse(url if "://" in url else f"https://{url}")
    host = (parsed.netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    path = (parsed.path or "").strip("/")
    if host in {"x.com", "twitter.com"} and path:
        return f"x.com/{path.split('/')[0]}"
    if host == "t.me" and path:
        channel = path.split("/")[-1]
        return f"t.me/s/{channel}"
    return host or "unknown"


def _has_when(step: dict) -> bool:
    blob = " ".join(str(step.get(key) or "") for key in ("url", "rss_url", "google_news_url"))
    return "when:" in blob and "d" in blob.split("when:", 1)[1][:4]


def _window_days(window: dict) -> int:
    since = window.get("since") or ""
    until = window.get("until") or ""
    try:
        start = datetime.fromisoformat(since)
        end = datetime.fromisoformat(until)
    except ValueError:
        return 2
    span = (end - start).total_seconds()
    if span <= 0:
        return 1
    return max(1, min(7, int(span // 86400) or 1))


def _material_hint(value: str | None) -> str:
    token = (value or "any").strip()
    mapping = {"A": "A", "А": "A", "B": "Б", "Б": "Б", "C": "В", "В": "В", "any": "any"}
    return mapping.get(token, "any")
