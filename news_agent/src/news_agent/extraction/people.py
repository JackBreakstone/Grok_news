from __future__ import annotations

import html
import re

from news_agent.extraction.quotes import quote_is_substring
from news_agent.models import Catalog, Draft, PersonRecord
from news_agent.rules.engine import find_source
from news_agent.rules.topics import mentions_subject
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
    if parts and len(parts[-1]) >= 8:
        aliases.append(parts[-1])
    if full in _EXTRA and parts:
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


_OPEN = {"«": "»", "“": "”", '"': '"'}
_SPEECH = (
    "заявил", "заявила", "заявив", "заявили", "сказал", "сказала", "сказав",
    "зазначив", "зазначила", "наголосив", "підкреслив", "підкреслила",
    "повідомив", "повідомила", "написав", "написала", "прокомментировал", "прокоментував",
    "по его словам", "по её словам", "по ее словам", "за його словами", "за її словами", "за словами",
    "said", "says", "told", "according to",
    "erklärte", "sagte", "zitierte", "a déclaré", "a dit", "selon", "powiedział", "oświadczył",
    "declaró", "dijo",
)
_BAD_QUOTE = ("cookie", "tracking", "javascript", "skip to", "newsletter", "copyright", "підпишіть", "подпишит", "меню", "rss")
_PAGE_CHROME = ("skip to", "sla over", "menu", "меню", "cookie", "anmelden", "sign up", "останні новини", "послуги", "newsletter")


def _bad_quote(quote: str) -> bool:
    lowered = quote.lower()
    return any(token in lowered for token in _BAD_QUOTE)


def _looks_like_page(text: str) -> bool:
    lowered = text.lower()
    return sum(token in lowered for token in _PAGE_CHROME) >= 2


def _scan_quote(text: str, start: int) -> tuple[str, int] | None:
    closer = _OPEN.get(text[start])
    if not closer:
        return None
    index = start + 1
    while index < len(text):
        if text[index] != closer:
            index += 1
            continue
        if closer == '"':
            inner = re.match(r"([^\"\n]{1,40})\"", text[index + 1 :])
            if (
                inner
                and not any(mark in inner.group(1) for mark in ".!?:")
                and not _speech_near(inner.group(1))
            ):
                index = index + 1 + inner.end()
                continue
        return text[start + 1 : index].strip(), index + 1
    return None


def _speech_near(text: str) -> bool:
    lowered = text.lower()
    return any(verb in lowered for verb in _SPEECH)


def _speaker_zone(fragment: str) -> str:
    """Words next to the speech verb, without the following sentence."""
    lowered = fragment.lower()
    positions = [lowered.find(verb) for verb in _SPEECH if verb in lowered]
    if not positions:
        return ""
    pos = min(positions)
    end = len(fragment)
    for mark in (".", "!", "?", "\n"):
        cut = fragment.find(mark, pos + 1)
        if 0 < cut < end:
            end = cut
    return fragment[max(0, pos - 80) : end]


def _attributed_quote(text: str, persons: list[PersonRecord], title: str) -> tuple[PersonRecord, str] | None:
    found: list[tuple[PersonRecord, str]] = []
    index = 0
    while index < len(text):
        if text[index] not in _OPEN:
            index += 1
            continue
        scanned = _scan_quote(text, index)
        if scanned is None:
            index += 1
            continue
        quote, end = scanned
        opener = index
        index = end
        if len(quote) < 40 or len(quote) > 900 or _bad_quote(quote) or quote[:1] in ",.;:":
            continue
        if quote[:1].isalpha() and quote[:1].islower():
            continue
        before = text[max(0, opener - 480) : opener]
        after = text[end : end + 160]
        verb_before = _speech_near(before[-120:])
        verb_after = _speech_near(after[:90])
        if not verb_before and not verb_after:
            continue
        person_before = find_person_in_text(before, persons) if verb_before or verb_after else None
        person_after = find_person_in_text(_speaker_zone(after), persons) if verb_after else None
        if verb_before and not verb_after:
            person_after = None
        if person_before and person_after and person_before.full_name != person_after.full_name:
            continue
        person = person_before or person_after
        if person is None or not quote_is_substring(quote, text):
            continue
        found.append((person, quote))
    if not found:
        return None
    if len({person.full_name for person, _ in found}) > 1:
        titled = title.lower()
        found = [pair for pair in found if pair[0].full_name.split()[-1].lower() in titled]
        if len({person.full_name for person, _ in found}) != 1:
            return None
    return max(found, key=lambda pair: len(pair[1]))


def _own_social(draft: Draft, catalog: Catalog) -> bool:
    source = find_source(catalog, draft)
    kind = (source.source_type if source else "").lower()
    return "аккаунт" in kind or "канал" in kind


def bind_author(draft: Draft, catalog: Catalog) -> None:
    """Own channel: the post is the statement. A news page: only a quote tied to one speaker.

    An author already named by the extractor is left untouched. Live pages do not name one.
    """
    if draft.person_name:
        return
    draft.text = html.unescape(draft.text or "")
    text = draft.text
    draft.quote = None
    draft.quote_valid = False
    owner = match_person(draft.source_name, catalog.persons)
    if owner is not None and _own_social(draft, catalog):
        draft.person_name = owner.full_name
        body = text.strip()
        if body.lower().startswith("rt @") or not (20 <= len(body) <= 4000) or _looks_like_page(body):
            return
        if quote_is_substring(body, text):
            draft.quote = body
            draft.quote_valid = True
            draft.material_hint = "A"
        return

    attributed = _attributed_quote(text, catalog.persons, draft.title)
    if attributed is not None:
        person, quote = attributed
        draft.person_name = person.full_name
        draft.quote = quote
        draft.quote_valid = True
        draft.material_hint = "A"
        return

    if owner is None and _own_social(draft, catalog):
        source = find_source(catalog, draft)
        if _bind_organ(draft, source, limit=1500):
            return

    source = find_source(catalog, draft)
    if source is not None and _official_site(source) and not _is_media_source(source):
        _bind_organ(draft, source, limit=1800)


def _official_site(source) -> bool:
    kind = (source.source_type or "").lower()
    return "сайт" in kind or "пресс-релизов" in kind


def _is_media_source(source) -> bool:
    kind = (source.source_type or "").lower()
    return "сми" in kind or "агент" in kind


def _organ_title(source) -> str:
    name = (source.name or "").strip()
    if " — " in name:
        head, tail = name.split(" — ", 1)
        if any(word in tail.lower() for word in ("press", "rss", "новост", "видео", "аккаунт", "канал", "сайт")):
            return head.strip() or name
    return name


def _bind_organ(draft: Draft, source, limit: int) -> bool:
    """An institutional channel or official site speaks for the organ, not for a bystander."""
    if source is None:
        return False
    body = (draft.text or "").strip()
    if not (40 <= len(body) <= 6000) or _looks_like_page(body) or not mentions_subject(body):
        return False
    speech = body if len(body) <= limit else _cut_speech(body, limit)
    if not speech or not quote_is_substring(speech, draft.text or ""):
        return False
    draft.organ_name = _organ_title(source)
    draft.person_name = None
    draft.quote = speech
    draft.quote_valid = True
    draft.material_hint = "B"
    return True


def _cut_speech(text: str, limit: int) -> str:
    cut = text[:limit]
    dot = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    if dot >= 80:
        cut = cut[: dot + 1]
    return cut.strip()
