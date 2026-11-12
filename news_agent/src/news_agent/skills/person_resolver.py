"""SKILL #3: Person Resolver and Scope Gate.

Decides who the speaker is, which rank they have, and whether the statement
goes into the main review, additional context, or the bin. Rank comes from
the directory and the special cases, not from a guess.
"""

from __future__ import annotations

from news_agent.models import Catalog, PersonRecord
from news_agent.rules.who import is_ally_outside_europe, is_below_rank_position, is_bih_presidency, is_excluded_country, norm_name

_EU = {"ес", "евросоюз", "европейский союз", "european union", "еврокомиссия", "европейская комиссия", "европейский совет", "европарламент", "eeas"}
_NATO = {"нато", "nato"}
_EU_STATE = {
    "австрия", "бельгия", "болгария", "венгрия", "германия", "греция", "дания", "ирландия", "испания",
    "италия", "кипр", "латвия", "литва", "люксембург", "мальта", "нидерланды", "польша", "португалия",
    "румыния", "словакия", "словения", "финляндия", "франция", "хорватия", "чехия", "швеция", "эстония",
}
_NON_EU = {
    "великобритания", "соединенное королевство", "британия", "норвегия", "швейцария", "исландия",
    "албания", "босния и герцеговина", "сербия", "черногория", "северная македония", "косово",
    "молдова", "молдавия", "украина",
}
_SPECIAL_RANK = {
    "александр сырский": "Сырский — обязательно включать с приоритетом 1",
    "валерий залужный": "Залужный — обязательно включать с приоритетом 1",
    "михаил федоров": "Федоров — обязательно включать с приоритетом 1",
}
_CATALOG: Catalog | None = None


def resolve_person(request: dict, catalog: Catalog | None = None) -> dict:
    """Resolve one author. The same input always gives the same result."""
    book = catalog or _default_catalog()
    target = dict(request.get("target") or {})
    context = dict(request.get("context") or {})
    kind = (target.get("kind") or "person").strip()
    if target.get("role") == "mentioned" or context.get("role") == "mentioned":
        return _pack("NOT_AUTHOR", "drop", "UNKNOWN", None, "none", [], "none", None, ["НЕ АВТОР"])
    if _is_ru_author(target, context):
        return _pack(
            "DROP",
            "drop",
            "RU_BY",
            None,
            "none",
            [],
            "none",
            None,
            ["РОССИЯ/БЕЛАРУСЬ НЕ ОТСЛЕЖИВАЮТСЯ КАК АВТОР"],
            rules=["Особые случаи: Россия и Белоруссия"],
        )
    if kind == "organ":
        return _organ(target, context)
    return _person(target, context, book)


def _person(target: dict, context: dict, book: Catalog) -> dict:
    claimed = (target.get("position_claimed") or "").strip()
    country = (target.get("country_or_organ") or "").strip()
    topic = context.get("topic_relevant", None)
    person, method, confidence, candidates = _match(target, book.persons, claimed, country)
    if candidates:
        return _ambiguous(candidates, method)
    scope = _scope(country or (person.country_org if person else ""), claimed or (person.position if person else ""))
    notes: list[str] = []
    suggestions: list[dict] = []
    special = None
    rank_source = "none"
    rank = None
    position_current = person.position if person else None
    position_at = claimed or position_current or ""
    changed = False

    if person is not None:
        rank = person.rank
        rank_source = "registry"
        _registry_note(person, notes)
        if _former(person, claimed, context) and norm_name(person.full_name) not in _SPECIAL_RANK:
            if topic is False:
                return _pack("DROP", "drop", scope, None, "none", [], method, confidence, ["БЫВШИЙ"], registry=_registry(person))
            notes.append("БЫВШИЙ")
            if topic is None:
                notes.append("ПРОВЕРИТЬ ТЕМУ")

    rank, special, rank_source = _specials(target, person, claimed, country, rank, rank_source, notes)
    if special and person is None:
        method = "special_case"
        confidence = None
    elif person is None:
        typical = _typical(claimed)
        if typical is not None and scope not in {"ALLY_NON_EUROPE", "BELOW_RANK", "RU_BY", "UNKNOWN"}:
            rank = typical
            rank_source = "typical_position"
            method = "typical_position"
            confidence = 0.95
            notes.append("НЕТ В СПРАВОЧНИКЕ")
            suggestions.append(_suggestion(target, claimed, country, rank))
            if topic is None:
                notes.append("ПРОВЕРИТЬ ТЕМУ")
        elif scope == "ALLY_NON_EUROPE":
            return _pack(
                "ADDITIONAL_CONTEXT",
                "additional_context",
                scope,
                None,
                "none",
                [],
                "none",
                None,
                ["СОЮЗНИК ВНЕ ЕВРОПЫ"],
                reason="б",
                rules=["O-9.3"],
            )
        elif scope == "BELOW_RANK":
            return _below(topic, scope, method, confidence)
        elif typical is None:
            resonant = topic is True and int(context.get("source_priority") or 3) == 1
            if resonant:
                return _pack(
                    "ADDITIONAL_CONTEXT",
                    "additional_context",
                    scope,
                    None,
                    "none",
                    [],
                    "none",
                    None,
                    ["ДОЛЖНОСТЬ НЕ ИДЕНТИФИЦИРОВАНА"],
                    reason="а",
                )
            return _pack(
                "UNKNOWN",
                "drop",
                scope if scope != "UNKNOWN" else "UNKNOWN",
                None,
                "none",
                [],
                "none",
                None,
                ["ДОЛЖНОСТЬ НЕ ИДЕНТИФИЦИРОВАНА", "ТРЕБУЕТ ПРОВЕРКИ"],
            )

    if _acting(claimed, person):
        notes.append("И.О.")
        if person is None and "НЕТ В СПРАВОЧНИКЕ" not in notes:
            notes.append("НЕТ В СПРАВОЧНИКЕ")
    if _candidate(claimed, context):
        notes.append("КАНДИДАТ / ИЗБРАН, НЕ ВСТУПИЛ")
    if _deputy(claimed):
        if context.get("influential") is True or "влиятельн" in norm_name(context.get("context_snippet") or target.get("context_snippet")):
            notes.append("ДЕПУТАТ")
            rank = 3
            rank_source = rank_source if rank_source != "none" else "typical_position"
        else:
            notes.append("ДЕПУТАТ")
            notes.append("ПРОВЕРИТЬ СТАТУС ДЕПУТАТА")
            return _pack(
                "ADDITIONAL_CONTEXT",
                "additional_context",
                "BELOW_RANK",
                None,
                "none",
                [],
                method,
                confidence,
                notes,
                registry=_registry(person) if person else None,
                reason="в",
            )
    if not special and ("посол" in norm_name(claimed) or (person and "посол" in norm_name(person.position))):
        notes.append("ПОСОЛ")
        rank = 3
        if topic is False:
            return _pack("DROP", "drop", scope, None, "none", [], method, confidence, ["ПОСОЛ"], registry=_registry(person) if person else None)
    if not special and _other_minister(claimed) and "ИНОЙ МИНИСТР" not in notes:
        notes.append("ИНОЙ МИНИСТР")
        if topic is False:
            return _pack("DROP", "drop", scope, None, "none", [], method, confidence, notes, registry=_registry(person) if person else None)
    if not special and (scope == "BELOW_RANK" or is_below_rank_position(claimed) or (person and is_below_rank_position(person.position))):
        return _below(topic, "BELOW_RANK", method, confidence, registry=_registry(person) if person else None)
    if not special and scope == "ALLY_NON_EUROPE":
        return _pack(
            "ADDITIONAL_CONTEXT",
            "additional_context",
            scope,
            None,
            "none",
            [],
            method,
            confidence,
            ["СОЮЗНИК ВНЕ ЕВРОПЫ"],
            registry=_registry(person) if person else None,
            reason="б",
            rules=["O-9.3"],
        )
    changed, position_at = _position_at(claimed, position_current, target, context, notes)
    if topic is None and "ПРОВЕРИТЬ ТЕМУ" not in notes and special is None:
        notes.append("ПРОВЕРИТЬ ТЕМУ")
    if "частн" in norm_name(target.get("context_snippet") or context.get("context_snippet")):
        notes.append("ЧАСТНОЕ ЛИЦО")
    status = "IN_SCOPE"
    section = "main"
    if scope == "UNKNOWN" and person is None:
        status, section = "UNKNOWN", "drop"
    return _pack(
        status,
        section,
        scope,
        rank,
        rank_source,
        suggestions,
        method,
        confidence,
        _unique(notes),
        registry=_registry(person) if person else None,
        position_at=position_at,
        position_current=position_current,
        changed=changed,
        special=special,
        rules=_rules(person, special, method),
    )


def _organ(target: dict, context: dict) -> dict:
    name = target.get("name") or ""
    country = target.get("country_or_organ") or name
    blob = norm_name(f"{name} {country}")
    scope = _scope(country, name)
    notes = ["АВТОР — ОРГАН"]
    mapping = "ministry"
    rank = 3
    if any(token in blob for token in ("европейск", "еврокомисс", "европарламент", "совет ес", "eeas")) or scope == "EU":
        scope, mapping, rank = "EU", "institution", 1
    elif scope == "NATO" or "нато" in blob:
        scope, mapping, rank = "NATO", "institution", 1
    elif "пресс" in blob:
        mapping = "press_service"
        represented = target.get("represents") or "ведомства"
        rank = _typical(represented) or (1 if "иностран" in blob or "оборон" in blob else 2)
        notes.append(f"ПРЕСС-СЛУЖБА, ГОВОРИТ ОТ ИМЕНИ {represented}")
    elif "иностран" in blob or blob.startswith("мид") or " оборон" in f" {blob}":
        mapping, rank = "ministry", 1
    if scope == "ALLY_NON_EUROPE":
        return _pack(
            "ADDITIONAL_CONTEXT",
            "additional_context",
            scope,
            None,
            "organ_mapping",
            [],
            "none",
            None,
            notes + ["СОЮЗНИК ВНЕ ЕВРОПЫ"],
            reason="б",
            organ=mapping,
        )
    if scope not in {"EU", "NATO", "STATE_EUROPE", "STATE_NON_EU_EUROPE"}:
        return _pack("DROP", "drop", scope, None, "none", [], "none", None, notes)
    return _pack(
        "IN_SCOPE",
        "main",
        scope,
        rank,
        "organ_mapping",
        [],
        "none",
        1.0,
        notes,
        organ=mapping,
        rules=["O-2.2"],
    )


def _specials(target, person, claimed, country, rank, rank_source, notes):
    name = norm_name(target.get("name"))
    if person:
        name = norm_name(person.full_name)
    label = _SPECIAL_RANK.get(name)
    if label:
        notes.append(f"ОСОБЫЙ СЛУЧАЙ: {label.split('—')[0].strip().upper()}")
        if _former(person, claimed, {"context_snippet": claimed}):
            if "БЫВШИЙ" not in notes:
                notes.append("БЫВШИЙ")
        return 1, label, "special_case"
    blob = norm_name(f"{country} {claimed} {person.country_org if person else ''} {person.position if person else ''}")
    if is_bih_presidency(country, claimed) or "президиум" in blob and ("босн" in blob or "герцеговин" in blob):
        notes.append("ОСОБЫЙ СЛУЧАЙ: БИГ")
        return 3, "БиГ: все три члена президиума — ранг 3", "special_case"
    if "швейцар" in blob and ("президент конфедера" in blob or "fdfa" in blob or "иностран" in blob):
        if person is None:
            notes.append("ОСОБЫЙ СЛУЧАЙ: ШВЕЙЦАРИЯ")
            return 1, "Швейцария: президент Конфедерации и глава МИД — ранг 1", "special_case"
    if "швейцар" in blob and "федеральн" in blob and "совет" in blob and person is None:
        notes.append("ОСОБЫЙ СЛУЧАЙ: ШВЕЙЦАРИЯ")
        return 3, "Швейцария: прочие члены Федерального совета — ранг 3", "special_case"
    return rank, None, rank_source


def _match(target: dict, persons: list[PersonRecord], claimed: str, country: str):
    name = norm_name(target.get("name"))
    aliases = [norm_name(item) for item in target.get("aliases") or [] if norm_name(item)]
    exact = [person for person in persons if norm_name(person.full_name) == name]
    if len(exact) == 1:
        return exact[0], "exact_name", 0.99, None
    if len(exact) > 1:
        return None, "exact_name", None, exact
    alias_hits = []
    for person in persons:
        full = norm_name(person.full_name)
        surname = full.split()[-1] if full.split() else ""
        if full in aliases:
            alias_hits.append(person)
            continue
        tokens = [item for item in aliases if len(item) >= 4]
        if name and len(name) >= 4 and name not in tokens:
            tokens.append(name)
        if any(token == surname or token == full for token in tokens):
            alias_hits.append(person)
    unique = {person.full_name: person for person in alias_hits}
    if len(unique) == 1:
        return next(iter(unique.values())), "alias", 0.95, None
    if len(unique) > 1:
        return None, "alias", None, list(unique.values())
    fuzzy = _fuzzy(name, persons)
    if len(fuzzy) == 1:
        person, confidence = fuzzy[0]
        return person, "fuzzy", confidence, None
    if len(fuzzy) > 1:
        return None, "fuzzy", None, [item[0] for item in fuzzy]
    if not name:
        by_office = _by_office(claimed, country, persons)
        if len(by_office) == 1:
            return by_office[0], "position_country", 0.93, None
        if len(by_office) > 1:
            return None, "position_country", None, by_office
    return None, "none", None, None


def _fuzzy(name: str, persons: list[PersonRecord]) -> list[tuple[PersonRecord, float]]:
    if len(name) < 8:
        return []
    found = []
    for person in persons:
        full = norm_name(person.full_name)
        if abs(len(full) - len(name)) > 2:
            continue
        distance = _distance(name, full)
        if distance > 2 or not full:
            continue
        confidence = 1 - distance / len(full)
        if confidence >= 0.9:
            found.append((person, round(confidence, 2)))
    return found


def _by_office(claimed: str, country: str, persons: list[PersonRecord]) -> list[PersonRecord]:
    office = norm_name(claimed)
    land = norm_name(country)
    if not office or not land:
        return []
    hits = []
    for person in persons:
        if norm_name(person.country_org) != land:
            continue
        if office and (office in norm_name(person.position) or norm_name(person.position) in office):
            hits.append(person)
    return hits


def _typical(position: str | None) -> int | None:
    text = norm_name(position)
    if not text:
        return None
    table = (
        ("заместител министр иностран", 3),
        ("заместител министр оборон", 3),
        ("министр по европейск", 2),
        ("министр иностран", 1),
        ("министр оборон", 1),
        ("официальн представител", 2),
        ("пресс секретар", 2),
        ("вице премьер", 1),
        ("премьер", 1),
        ("канцлер", 1),
        ("председатель правитель", 1),
        ("начальник генштаб", 1),
        ("главнокоманду", 1),
        ("командующ", 1),
        ("председатель комитет", 3),
        ("председатель парламент", 2),
        ("постоянн представител", 3),
        ("посол", 3),
        ("советник", 2),
        ("развед", 3),
        ("министр", 3),
    )
    for needle, rank in table:
        if needle in text:
            return rank
    if "президент" in text and "вице президент" not in text:
        return 1
    if any(token in text for token in ("монарх", "король", "королева")):
        return 1
    return None


def _scope(country: str, position: str) -> str:
    if is_below_rank_position(position):
        return "BELOW_RANK"
    text = norm_name(country)
    blob = norm_name(f"{country} {position}")
    if is_excluded_country(text) or is_excluded_country(blob):
        return "RU_BY"
    if text in _EU or "европейск" in blob or text in {"еврокомиссия", "eeas"}:
        return "EU"
    if text in _NATO or "нато" in blob.split():
        return "NATO"
    if text in _NON_EU:
        return "STATE_NON_EU_EUROPE"
    if text in _EU_STATE:
        return "STATE_EUROPE"
    if is_ally_outside_europe(text):
        return "ALLY_NON_EUROPE"
    if not text:
        return "UNKNOWN"
    return "STATE_EUROPE"


def _below(topic, scope, method, confidence, registry=None):
    if topic is True:
        return _pack(
            "ADDITIONAL_CONTEXT",
            "additional_context",
            "BELOW_RANK",
            None,
            "none",
            [],
            method,
            confidence,
            ["НИЖЕ РАНГА"],
            registry=registry,
            reason="в",
            rules=["O-1.2"],
        )
    return _pack("DROP", "drop", "BELOW_RANK", None, "none", [], method, confidence, ["НИЖЕ РАНГА"], registry=registry, rules=["O-1.2"])


def _position_at(claimed: str, current: str | None, target: dict, context: dict, notes: list[str]):
    snippet = norm_name(target.get("context_snippet") or context.get("context_snippet"))
    at = claimed or current or ""
    if current and claimed and norm_name(claimed) != norm_name(current):
        notes.append(f"ДОЛЖНОСТЬ НА МОМЕНТ: {claimed}, ТЕКУЩАЯ: {current}")
        return True, claimed
    if any(token in snippet for token in ("экс ", "бывш", "на тот момент")) and not claimed:
        notes.append("ДОЛЖНОСТЬ НА МОМЕНТ НЕ УСТАНОВЛЕНА, ВЗЯТА ТЕКУЩАЯ")
        return False, current or ""
    if not claimed and not current:
        notes.append("ДОЛЖНОСТЬ НА МОМЕНТ НЕ УСТАНОВЛЕНА, ВЗЯТА ТЕКУЩАЯ")
    return False, at


def _pack(status, section, scope, rank, rank_source, suggestions, method, confidence, notes, registry=None, reason=None, position_at="", position_current=None, changed=False, special=None, organ=None, rules=None):
    resolved = {
        "status": status,
        "output_section": section,
        "additional_reason": reason,
        "rank": rank,
        "rank_source": rank_source,
        "scope": scope,
        "registry_match": registry,
        "position_at_statement": position_at,
        "position_current": position_current,
        "position_changed": changed,
        "special_case_applied": special,
        "organ_mapping": organ,
        "notes": _unique(notes),
        "suggestions": suggestions,
    }
    payload = {
        "resolved": resolved,
        "trace": {
            "match_method": method,
            "match_confidence": confidence,
            "rules_applied": rules or ["O-1.1"],
        },
    }
    violations = _validate(resolved)
    if violations:
        payload["status"] = "INVALID_RESOLUTION"
        payload["violations"] = violations
    return payload


def _ambiguous(candidates: list[PersonRecord], method: str) -> dict:
    payload = _pack("AMBIGUOUS", "drop", "UNKNOWN", None, "none", [], method, None, ["ТРЕБУЕТ РУЧНОГО ВЫБОРА"])
    payload["candidates"] = [
        {"person": person.full_name, "country": person.country_org, "position": person.position, "rank": person.rank}
        for person in candidates
    ]
    return payload


def _validate(resolved: dict) -> list[str]:
    errors = []
    status = resolved["status"]
    section = resolved["output_section"]
    expected = {
        "IN_SCOPE": "main",
        "ADDITIONAL_CONTEXT": "additional_context",
        "DROP": "drop",
        "NOT_AUTHOR": "drop",
        "AMBIGUOUS": "drop",
        "UNKNOWN": "drop",
    }.get(status)
    if expected != section:
        errors.append("status и output_section не согласованы")
    if status == "IN_SCOPE" and resolved["rank"] is None:
        errors.append("для IN_SCOPE нужен ранг")
    if resolved["special_case_applied"] and not any("ОСОБЫЙ СЛУЧАЙ" in note for note in resolved["notes"]):
        errors.append("особый случай не попал в notes")
    if status == "DROP" and resolved["scope"] == "RU_BY" and resolved["suggestions"]:
        errors.append("для России и Беларуси нельзя предлагать добавление")
    return errors


def _registry(person: PersonRecord | None) -> dict | None:
    if person is None:
        return None
    return {
        "sheet": "Персоны",
        "row": person.ext_number,
        "country": person.country_org,
        "position": person.position,
        "person": person.full_name,
        "rank": person.rank,
        "status": person.data_status,
    }


def _registry_note(person: PersonRecord, notes: list[str]) -> None:
    status = (person.data_status or "").lower()
    if "сверено" in status:
        notes.append("СПРАВОЧНИК: СВЕРЕНО 29.09.2026")
    elif "памят" in status or "не заполнено" in status:
        notes.append("СПРАВОЧНИК: ПО ПАМЯТИ, ТРЕБУЕТ ПРОВЕРКИ")


def _suggestion(target: dict, position: str, country: str, rank: int) -> dict:
    return {
        "action": "add_person",
        "name": target.get("name") or "",
        "position": position,
        "country": country,
        "proposed_rank": rank,
        "reason": "типовая должность, в справочнике лица нет",
    }


def _is_ru_author(target: dict, context: dict) -> bool:
    if is_excluded_country(target.get("country_or_organ")) or is_excluded_country(target.get("acting_as")):
        return True
    role = norm_name(f"{target.get('acting_as') or ''} {context.get('acting_as') or ''}")
    return any(token in role.split() for token in ("россия", "рф", "беларусь", "белоруссия", "беларуси"))


def _former(person: PersonRecord | None, claimed: str, context: dict) -> bool:
    blob = norm_name(f"{claimed} {person.position if person else ''} {person.data_status if person else ''} {context.get('context_snippet') or ''}")
    return "бывш" in blob or "экс " in f" {blob}"


def _acting(claimed: str, person: PersonRecord | None) -> bool:
    raw = f"{claimed} {person.position if person else ''}".lower().replace("ё", "е")
    if "и.о" in raw or "исполня" in raw:
        return True
    blob = norm_name(raw)
    return blob.startswith("ио ") or blob.startswith("и о ")


def _candidate(claimed: str, context: dict) -> bool:
    blob = norm_name(f"{claimed} {context.get('context_snippet') or ''}")
    return "кандидат" in blob or ("избран" in blob and "не вступ" in blob)


def _deputy(claimed: str) -> bool:
    text = norm_name(claimed)
    if "депутат" not in text:
        return False
    return "председатель" not in text and "комитет" not in text


def _other_minister(claimed: str) -> bool:
    text = norm_name(claimed)
    if "министр" not in text:
        return False
    return not any(token in text for token in ("иностран", "оборон", "премьер", "вице премьер", "европейск"))


def _rules(person, special, method) -> list[str]:
    rules = ["O-1.1", "O-1.4"]
    if person is None and method == "typical_position":
        rules.append("O-1.5")
    if special:
        rules.append("O-1.6")
    return rules


def _unique(notes: list[str]) -> list[str]:
    out = []
    for note in notes:
        if note and note not in out:
            out.append(note)
    return out


def _distance(left: str, right: str) -> int:
    if abs(len(left) - len(right)) > 2:
        return 3
    prev = list(range(len(right) + 1))
    for i, char in enumerate(left, start=1):
        curr = [i]
        for j, other in enumerate(right, start=1):
            curr.append(min(curr[j - 1] + 1, prev[j] + 1, prev[j - 1] + (char != other)))
        prev = curr
    return prev[-1]


def _default_catalog() -> Catalog:
    global _CATALOG
    if _CATALOG is None:
        from news_agent.seed import load_catalog

        _CATALOG = load_catalog()
    return _CATALOG
