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


def name_parts(value: str | None) -> list[str]:
    """Whitespace tokens. A hyphen stays inside the token.

    «Виллем-Александр» is one name. It is not a surname «Александр».
    """
    text = (value or "").lower().replace("ё", "е").replace("’", "'").replace("`", "'")
    text = re.sub(r"[^a-zа-яіїєґ0-9' \-]", " ", text)
    return [part for part in text.split() if part]


def match_person(name: str | None, persons: list[PersonRecord]) -> PersonRecord | None:
    """Whole words only. A short token must be the surname, not a slice of a given name."""
    target = norm_name(name)
    if not target:
        return None
    target_tokens = target.split()
    exact = [person for person in persons if norm_name(person.full_name) == target]
    if len(exact) == 1:
        return exact[0]
    hits: list[PersonRecord] = []
    for person in persons:
        parts = name_parts(person.full_name)
        # A hyphenated mononym has no surname. Do not match it by the second half.
        if len(parts) < 2:
            continue
        surname = norm_name(parts[-1]).split()[-1]
        if len(surname) < 3:
            continue
        if len(target_tokens) == 1:
            if target_tokens[0] == surname:
                hits.append(person)
            continue
        if surname in target_tokens:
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


_GENITIVE = {
    "австрия": "Австрии",
    "албания": "Албании",
    "бельгия": "Бельгии",
    "болгария": "Болгарии",
    "босния и герцеговина": "Боснии и Герцеговины",
    "великобритания": "Великобритании",
    "венгрия": "Венгрии",
    "германия": "Германии",
    "греция": "Греции",
    "дания": "Дании",
    "ес": "ЕС",
    "ирландия": "Ирландии",
    "исландия": "Исландии",
    "испания": "Испании",
    "италия": "Италии",
    "кипр": "Кипра",
    "латвия": "Латвии",
    "литва": "Литвы",
    "люксембург": "Люксембурга",
    "мальта": "Мальты",
    "молдова": "Молдавии",
    "нато": "НАТО",
    "нидерланды": "Нидерландов",
    "норвегия": "Норвегии",
    "польша": "Польши",
    "португалия": "Португалии",
    "румыния": "Румынии",
    "северная македония": "Северной Македонии",
    "сербия": "Сербии",
    "словакия": "Словакии",
    "словения": "Словении",
    "украина": "Украины",
    "финляндия": "Финляндии",
    "франция": "Франции",
    "хорватия": "Хорватии",
    "черногория": "Черногории",
    "чехия": "Чехии",
    "швейцария": "Швейцарии",
    "швеция": "Швеции",
    "эстония": "Эстонии",
}


def qualify_position(position: str, country: str | None) -> str:
    """A bare office is not enough: say whose minister, president or secretary."""
    pos = (position or "").strip()
    country_name = norm_name(country)
    if not pos or not country_name:
        return pos
    folded = norm_name(pos)
    if country_name in folded or (len(country_name) >= 6 and country_name[:6] in folded):
        return pos
    if country_name == "ес" and any(token in folded for token in ("европ", " ес", "ес ")):
        return pos
    if country_name == "нато" and "нато" in folded:
        return pos
    genitive = _GENITIVE.get(country_name)
    if not genitive:
        return pos
    if norm_name(genitive) in folded:
        return pos
    return f"{pos} {genitive}"


def propose_directory_line(name: str, position: str, country: str, rank: int) -> str:
    place = f" ({country})" if country else ""
    return f"НЕТ В СПРАВОЧНИКЕ: предложено добавить — {name}, {position}{place}, ранг {rank}"
