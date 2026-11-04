from __future__ import annotations

import re

from news_agent.extraction.quotes import quote_is_substring
from news_agent.models import Catalog, Draft, PersonRecord
from news_agent.rules.who import match_person, norm_name

_CYR = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh",
    "з": "z", "и": "i", "й": "i", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o",
    "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "kh", "ц": "ts",
    "ч": "ch", "ш": "sh", "щ": "shch", "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu",
    "я": "ya", "і": "i", "ї": "yi", "є": "ye", "ґ": "g",
}

# Forms a letter-by-letter transliteration will not produce.
_EXTRA = {
    "эммануэль макрон": ("emmanuel macron", "macron"),
    "фридрих мерц": ("friedrich merz", "merz"),
    "владимир зеленский": ("volodymyr zelenskyy", "zelenskyy", "zelensky"),
    "урсула фон дер ляйен": ("ursula von der leyen", "von der leyen"),
    "марк рютте": ("mark rutte", "rutte"),
    "кая каллас": ("kaja kallas", "kallas"),
    "антониу кошта": ("antonio costa", "antónio costa"),
    "дональд туск": ("donald tusk", "tusk"),
    "джорджа мелони": ("giorgia meloni", "meloni"),
    "педро санчес": ("pedro sanchez", "pedro sánchez"),
    "кириакос мицотакис": ("kyriakos mitsotakis", "mitsotakis"),
    "метте фредериксен": ("mette frederiksen", "frederiksen"),
    "александр стубб": ("alexander stubb", "stubb"),
    "петтери орпо": ("petteri orpo", "orpo"),
    "борис писториус": ("boris pistorius", "pistorius"),
    "радослав сикорский": ("radoslaw sikorski", "sikorski"),
    "роберта метсола": ("roberta metsola", "metsola"),
    "андрюс кубилюс": ("andrius kubilius", "kubilius"),
    "гитанас науседа": ("gitanas nauseda", "nauseda"),
    "эдгарс ринкевичс": ("edgars rinkevics", "rinkevics"),
    "кристен михал": ("kristen michal", "michal"),
    "кароль навроцкий": ("karol nawrocki", "nawrocki"),
    "роберт фицо": ("robert fico", "fico"),
    "петер мадьяр": ("peter magyar", "magyar"),
    "барт де вевер": ("bart de wever", "de wever"),
    "люк фриден": ("luc frieden", "frieden"),
    "майя санду": ("maia sandu", "sandu"),
    "александр ван дер беллен": ("alexander van der bellen", "van der bellen"),
    "кристиан штокер": ("christian stocker", "stocker"),
    "беате майнль-райзингер": ("beate meinl-reisinger",),
    "элина валтонен": ("elina valtonen", "valtonen"),
    "антти хяккянен": ("antti hakkanen", "häkkänen"),
    "ульф кристерссон": ("ulf kristersson", "kristersson"),
    "мария стенергард": ("maria stenergard", "stenergard"),
    "пол юнсон": ("pal jonson", "pål jonson"),
    "йонас стёре": ("jonas gahr store", "støre"),
    "эспен эйде": ("espen barth eide",),
    "михаил федоров": ("mykhailo fedorov", "fedorov"),
    "валерий залужный": ("valerii zaluzhnyi", "zaluzhny"),
    "александр сырский": ("oleksandr syrskyi", "syrsky"),
    "андрей сибига": ("andrii sybiha", "sybiha"),
    "рустем умеров": ("rustem umerov", "umerov"),
    "кирилл буданов": ("kyrylo budanov", "budanov"),
    "денис шмыгаль": ("denys shmyhal", "shmyhal"),
    "юлия свириденко": ("yuliia svyrydenko", "svyrydenko"),
    "себастьян лекорню": ("sebastien lecornu", "lecornu"),
    "жан-ноэль барро": ("jean-noel barrot", "barrot"),
    "катрин вотрен": ("catherine vautrin", "vautrin"),
    "франк-вальтер штайнмайер": ("frank-walter steinmeier", "steinmeier"),
    "иоганн вадефуль": ("johann wadephul", "wadephul"),
    "антонио таяни": ("antonio tajani", "tajani"),
    "гвидо крозетто": ("guido crosetto", "crosetto"),
    "серджо маттарелла": ("sergio mattarella", "mattarella"),
    "дилан ешильгёз-зэгериус": ("dilan yesilgoz",),
    "роберт йеттен": ("rob jetten", "jetten"),
    "элизабет": (),
}


def _translit(text: str) -> str:
    return "".join(_CYR.get(ch, ch) for ch in text.lower())


def _aliases(person: PersonRecord) -> list[str]:
    full = norm_name(person.full_name)
    parts = full.split()
    aliases = [full]
    if parts:
        aliases.append(parts[-1])
    aliases.append(_translit(full))
    if parts and len(_translit(parts[-1])) >= 7:
        aliases.append(_translit(parts[-1]))
    aliases.extend(_EXTRA.get(full, ()))
    cleaned = []
    for alias in aliases:
        token = norm_name(alias) if re.search(r"[а-яіїєґ]", alias or "") else re.sub(r"\s+", " ", (alias or "").lower()).strip()
        if len(token) >= 5 and token not in cleaned:
            cleaned.append(token)
    return cleaned


def find_person_in_text(text: str, persons: list[PersonRecord]) -> PersonRecord | None:
    haystack = f" {(text or '').lower()} "
    hits: list[PersonRecord] = []
    for person in persons:
        for alias in _aliases(person):
            if re.search(rf"(?<![\w]){re.escape(alias)}(?![\w])", haystack, flags=re.IGNORECASE):
                hits.append(person)
                break
    unique = {person.full_name: person for person in hits}
    if len(unique) == 1:
        return next(iter(unique.values()))
    return None


def bind_author(draft: Draft, catalog: Catalog) -> None:
    """Attach a directory person only when the source or the text names exactly one."""
    if not draft.person_name:
        person = match_person(draft.source_name, catalog.persons)
        if person is None:
            person = find_person_in_text(f"{draft.title}\n{draft.text}", catalog.persons)
        if person is not None:
            draft.person_name = person.full_name
    if draft.quote or not draft.person_name:
        return
    owner = match_person(draft.source_name, catalog.persons)
    if owner is None or norm_name(owner.full_name) != norm_name(draft.person_name):
        return
    text = (draft.text or "").strip()
    if text.lower().startswith("rt @") or not (20 <= len(text) <= 3000):
        return
    if quote_is_substring(text, draft.text):
        draft.quote = text
        draft.quote_valid = True
