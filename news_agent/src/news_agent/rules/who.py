from __future__ import annotations

import re

from news_agent.models import PersonRecord, TypicalPosition

EXCLUDED_COUNTRIES = {
    "россия",
    "рф",
    "беларусь",
    "белоруссия",
    "belarus",
    "russia",
    "russian federation",
}

ALLY_OUTSIDE_EUROPE = {
    "сша",
    "usa",
    "us",
    "соединенные штаты",
    "соединённые штаты",
    "канада",
    "canada",
    "япония",
    "japan",
    "австралия",
    "australia",
    "новая зеландия",
    "new zealand",
    "южная корея",
    "south korea",
    "республика корея",
}

BELOW_RANK_MARKERS = (
    "мэр",
    "бургомистр",
    "губернатор",
    "глава област",
    "глава региона",
    "председатель област",
)

BIH_MARKERS = ("босния", "bosnia")

SPECIAL_RANK_1 = {
    "михаил федоров",
    "александр сырский",
    "валерий залужный",
}


def norm_name(value: str | None) -> str:
    text = (value or "").lower().replace("ё", "е")
    text = text.replace("’", "'").replace("`", "'")
    text = text.replace("-", " ")
    text = re.sub(r"[^a-zа-яіїєґ0-9' ]", "", text)
    return re.sub(r"\s+", " ", text).strip()


def is_excluded_country(country: str | None) -> bool:
    return norm_name(country) in EXCLUDED_COUNTRIES


def is_ally_outside_europe(country: str | None) -> bool:
    return norm_name(country) in ALLY_OUTSIDE_EUROPE


def is_below_rank_position(position: str | None) -> bool:
    text = norm_name(position)
    return any(marker in text for marker in BELOW_RANK_MARKERS)


def is_bih_presidency(country: str | None, position: str | None) -> bool:
    blob = f"{norm_name(country)} {norm_name(position)}"
    if not any(marker in blob for marker in BIH_MARKERS):
        return False
    return "президиум" in blob or "predsjedni" in blob or "presidency" in blob


def match_person(name: str | None, persons: list[PersonRecord]) -> PersonRecord | None:
    target = norm_name(name)
    if not target:
        return None
    exact = [person for person in persons if norm_name(person.full_name) == target]
    if len(exact) == 1:
        return exact[0]
    hits: list[PersonRecord] = []
    for person in persons:
        full = norm_name(person.full_name)
        if not full:
            continue
        if full in target or target in full:
            hits.append(person)
            continue
        surname = full.split()[-1]
        if surname and surname in target.split():
            hits.append(person)
    unique = {person.full_name: person for person in hits}
    if len(unique) == 1:
        return next(iter(unique.values()))
    return None


def match_typical(position: str | None, typicals: list[TypicalPosition]) -> TypicalPosition | None:
    text = norm_name(position)
    if not text:
        return None
    best: TypicalPosition | None = None
    best_len = 0
    for typical in typicals:
        title = norm_name(typical.title.split("(")[0])
        if title and title in text and len(title) > best_len:
            best = typical
            best_len = len(title)
    if best:
        return best
    keyword_rank = (
        ("министр иностран", 1),
        ("министр оборон", 1),
        ("министр нац", 1),
        ("премьер", 1),
        ("канцлер", 1),
        ("президент", 1),
        ("председатель правитель", 1),
        ("главнокоманду", 1),
        ("начальник генштаб", 1),
        ("председатель парламент", 2),
        ("пресс секретар", 2),
        ("посол", 3),
    )
    for needle, rank in keyword_rank:
        if needle in text:
            return TypicalPosition(title=position or needle, rank=rank)
    return None


def effective_rank(person: PersonRecord | None, position: str | None, country: str | None, fallback: int = 3) -> int:
    """Person rank, then special-case overrides (O-1.1, O-1.6, Bosnia presidency)."""
    if is_bih_presidency(country, position) or (person and is_bih_presidency(person.country_org, person.position)):
        return 3
    if person and person.special_rank:
        return person.special_rank
    if person and norm_name(person.full_name) in SPECIAL_RANK_1:
        return 1
    if person:
        return person.rank
    return fallback


def format_author(position: str, full_name: str, military_rank: str = "", acting: bool = False) -> str:
    pos = (position or "").strip()
    if acting and pos and not pos.lower().startswith("и.о"):
        pos = f"и.о. {pos}"
    name = full_name.strip()
    if military_rank and military_rank.lower() not in name.lower():
        name = f"{military_rank.strip()} {name}".strip()
    if pos and name:
        return f"{pos}, {name}"
    return name or pos or "Автор не установлен"


def propose_directory_line(name: str, position: str, country: str, rank: int) -> str:
    place = f" ({country})" if country else ""
    return f"НЕТ В СПРАВОЧНИКЕ: предложено добавить — {name}, {position}{place}, ранг {rank}"
