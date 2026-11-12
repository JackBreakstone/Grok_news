from __future__ import annotations

import html
import re

from news_agent.extraction.quotes import drop_site_menu, is_cut_off, is_news_listing, norm_ws, quote_is_substring
from news_agent.models import Catalog, Draft, PersonRecord
from news_agent.rules.engine import find_source, routine_feed
from news_agent.rules.topics import mentions_subject
from news_agent.rules.who import match_person, name_parts, norm_name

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
    parts = name_parts(person.full_name)
    aliases = [full, re.sub(r"\s+", " ", (person.full_name or "").lower().replace("ё", "е")).strip()]
    if len(parts) >= 2:
        surname = norm_name(parts[-1]).split()[-1]
        if len(surname) >= 8:
            aliases.append(surname)
        elif full in _EXTRA and surname:
            aliases.append(surname)
        translit_surname = _translit(surname) if surname else ""
        if len(translit_surname) >= 7:
            aliases.append(translit_surname)
    aliases.append(_translit(full))
    aliases.extend(_EXTRA.get(full, ()))
    cleaned = []
    for alias in aliases:
        raw_alias = alias or ""
        if re.search(r"[а-яіїєґ]", raw_alias) and "-" not in raw_alias:
            token = norm_name(raw_alias)
        else:
            token = re.sub(r"\s+", " ", raw_alias.lower().replace("ё", "е")).strip()
        if len(token) >= 5 and token not in cleaned:
            cleaned.append(token)
    return cleaned


def _excluded_state_speaker(text: str) -> str:
    """A Russian or Belarusian office is the speaker. Such an author is never kept.

    The office has to sit in the text itself. A mention of Russia as the subject does not count.
    """
    sample = (text or "")[:1500].lower().replace("ё", "е")
    if re.search(r"мид\s+беларус", sample):
        return "Беларусь"
    if re.search(r"мид\s+(рф|росси)", sample):
        return "Россия"
    return ""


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
    return is_news_listing(quote) or any(token in lowered for token in _BAD_QUOTE)


def _looks_like_page(text: str) -> bool:
    lowered = text.lower()
    if "skip to main content" in lowered or "skip to content" in lowered:
        return True
    return sum(token in lowered for token in _PAGE_CHROME) >= 2


def _scan_quote(text: str, start: int) -> tuple[str, int] | None:
    opener = text[start]
    closer = _OPEN.get(opener)
    if not closer:
        return None
    index = start + 1
    depth = 1
    while index < len(text):
        char = text[index]
        if opener != '"' and char == opener:
            depth += 1
            index += 1
            continue
        if char != closer:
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
        if opener != '"' and depth > 1:
            depth -= 1
            index += 1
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
        if len(quote) < 40 or len(quote) > 20000 or _bad_quote(quote) or quote[:1] in ",.;:":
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


def purge_mixed_speech(draft: Draft) -> None:
    """A page rail that lists other stories is not a quote and not a headline.

    The name standing next to that rail is not the author of the article.
    """
    from news_agent.extraction.quotes import drop_news_rail

    article = drop_news_rail(draft.text or "")
    quote = (draft.quote or "").strip()
    rail_only = bool(quote) and quote_is_substring(quote, draft.text or "") and not quote_is_substring(quote, article)
    if article != (draft.text or ""):
        draft.text = article
    if is_news_listing(quote) or rail_only:
        name = draft.person_name or ""
        draft.quote = None
        draft.quote_valid = False
        draft.translation = None
        draft.quote_rejected_reason = "в цитату попали несколько разных сообщений, это не одна речь"
        if name and name.lower() not in (draft.text or "").lower():
            draft.person_name = None
            draft.material_hint = None
    if is_news_listing(draft.description or "") or is_news_listing(draft.headline or ""):
        draft.description = ""
        draft.headline = ""


_FOOTER_LINE = ("підписат", "подписат", "subscribe", "facebook.com", "instagram.com")


def _strip_trailing_footer(text: str) -> str:
    lines = text.splitlines()
    while lines and not lines[-1].strip():
        lines.pop()
    while lines:
        low = lines[-1].lower()
        if any(token in low for token in _FOOTER_LINE) and len(lines[-1].strip()) < 180:
            lines.pop()
            while lines and not lines[-1].strip():
                lines.pop()
            continue
        break
    return "\n".join(lines).strip()


def _complete_own_post(draft: Draft, catalog: Catalog) -> None:
    """A post on the speaker's own channel is the whole statement, not the first inner quote."""
    if not _own_social(draft, catalog):
        return
    source = find_source(catalog, draft)
    if routine_feed(draft, source):
        return
    owner = match_person(draft.source_name, catalog.persons)
    if owner is None:
        return
    if draft.person_name:
        assigned = match_person(draft.person_name, catalog.persons)
        if assigned is None or assigned.full_name != owner.full_name:
            return
    body = _strip_trailing_footer(draft.text or "")
    if body.lower().startswith("rt @") or not (20 <= len(body) <= 20000) or _looks_like_page(body):
        return
    if not quote_is_substring(body, draft.text or ""):
        return
    current = (draft.quote or "").strip()
    if current and not quote_is_substring(current, body):
        return
    if current and norm_ws(current) != norm_ws(body):
        draft.translation = None
    draft.person_name = owner.full_name
    draft.quote = body
    draft.quote_valid = True
    draft.material_hint = "A"


def bind_author(draft: Draft, catalog: Catalog) -> None:
    """Own channel: the post is the statement. A news page: only a quote tied to one speaker.

    An author already named by the extractor is left untouched, except on that person's own
    channel, where a short inner quote is replaced by the full post.
    """
    draft.text = html.unescape(draft.text or "")
    _complete_own_post(draft, catalog)
    if draft.person_name:
        return
    excluded = _excluded_state_speaker(draft.text)
    if excluded:
        draft.country = excluded
        draft.person_name = None
        draft.quote = None
        draft.quote_valid = False
        return
    text = draft.text
    draft.quote = None
    draft.quote_valid = False
    owner = match_person(draft.source_name, catalog.persons)
    if owner is not None and _own_social(draft, catalog):
        draft.person_name = owner.full_name
        body = text.strip()
        if body.lower().startswith("rt @") or not (20 <= len(body) <= 20000) or _looks_like_page(body):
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
        if _bind_organ(draft, source, limit=24000):
            return

    source = find_source(catalog, draft)
    if source is not None and _official_site(source) and not _is_media_source(source):
        _bind_organ(draft, source, limit=24000)


def quote_talks_about(quote: str, person_name: str) -> bool:
    """The named person is discussed in the third person while someone else says 'I'."""
    surname = (person_name or "").split()[-1]
    if len(surname) < 4 or not quote:
        return False
    if not re.search(rf"(?<![\w]){re.escape(surname)}", quote, flags=re.IGNORECASE):
        return False
    return re.search(r"(?<![\w])(я|мне|меня|мной|мой|моя|мои|моё|мое|у меня)(?![\w])", quote, flags=re.IGNORECASE) is not None


_NAME = re.compile(r"[A-ZА-ЯІЇЄҐ][a-zа-яіїєґ'’-]{2,}(?:\s+[A-ZА-ЯІЇЄҐ][a-zа-яіїєґ'’-]{2,})?")


def speaker_beside_quote(text: str, quote: str, persons: list[PersonRecord]) -> str:
    """The name touching the speech verb, not a celebrity or a city elsewhere in the sentence."""
    if not text or not quote:
        return ""
    probe = quote.strip()[:48]
    index = text.find(probe)
    if index < 0:
        return ""
    window = text[max(0, index - 240) : index]
    lowered = window.lower()
    positions = [lowered.rfind(verb) for verb in _SPEECH if verb in lowered]
    positions = [pos for pos in positions if pos >= 0]
    if not positions:
        return ""
    pos = max(positions)
    before = window[:pos]
    after = window[pos : pos + 90]
    zone = before[-80:] + " " + after[:70]
    person = find_person_in_text(zone, persons)
    if person is not None and re.search(
        rf"(?<![\w]){re.escape(person.full_name.split()[-1])}(?![\w])", zone, flags=re.IGNORECASE
    ):
        return person.full_name
    before_name = re.search(
        r"([A-ZА-ЯІЇЄҐ][a-zа-яіїєґ'’-]{2,}(?:\s+[A-ZА-ЯІЇЄҐ][a-zа-яіїєґ'’-]{2,})?)\s*$",
        before,
    )
    if before_name:
        named = _two_words(before_name.group(1))
        if named:
            return named
    verb_at = max(positions)
    verb = next((item for item in _SPEECH if lowered.rfind(item) == verb_at), "")
    tail = after[len(verb) :]
    for match in re.finditer(
        r"[A-ZА-ЯІЇЄҐ][a-zа-яіїєґ'’-]{2,}(?:\s+[A-ZА-ЯІЇЄҐ][a-zа-яіїєґ'’-]{2,})?",
        tail,
    ):
        named = _two_words(match.group(0))
        if named:
            return named
    return ""


def _two_words(name: str) -> str:
    """A city or a one-word role is not a speaker. A person here has a given name and a surname."""
    parts = [part for part in (name or "").split() if part and not part.isupper()]
    if len(parts) < 2:
        return ""
    return " ".join(parts[:3])


def _close_name(assigned: str, raw: str, persons: list[PersonRecord]) -> bool:
    """True only when the name at the verb is the assigned person, not that name compared with itself."""
    person = match_person(assigned, persons)
    if person is None:
        return False
    sample = (raw or "").lower().split()[-1]
    if len(sample) < 4:
        return False
    tokens = list(_aliases(person))
    tokens.append(_translit(person.full_name.split()[-1]))
    for token in tokens:
        other = token.lower().split()[-1]
        if not other:
            continue
        if sample == other:
            return True
        if len(sample) == len(other) and len(sample) >= 4 and sum(a != b for a, b in zip(sample, other)) <= 1:
            return True
    return False


_OFFICE = (
    "посол", "министр", "премьер", "президент", "комиссар", "канцлер",
    "ambassador", "minister", "president", "commissioner", "secretary", "chancellor",
)


def _office_before(text: str, name: str) -> str:
    """The office the article itself puts in front of the speaker. Nothing is added."""
    if not text or not name:
        return ""
    index = text.lower().find(name.lower())
    if index < 0:
        return ""
    window = text[max(0, index - 80) : index]
    lowered = window.lower()
    cut = 0
    for verb in _SPEECH:
        pos = lowered.rfind(verb)
        if pos >= 0:
            cut = max(cut, pos + len(verb))
    office = re.sub(r"\s+", " ", window[cut:]).strip(" \n\t,.:;—-«»\"'")
    if not office or len(office) > 60:
        return ""
    if not any(stem in office.lower() for stem in _OFFICE):
        return ""
    return office


def correct_speaker(draft: Draft, catalog: Catalog) -> None:
    """A catalog celebrity from the headline is not the speaker if the quote or the verb says otherwise.

    A post on the person's own channel is left as that person's words.
    """
    if _own_social(draft, catalog) and match_person(draft.source_name, catalog.persons):
        return
    quote = (draft.quote or "").strip()
    if not quote or not draft.person_name:
        return
    assigned = match_person(draft.person_name, catalog.persons)
    if assigned is None:
        return
    named = speaker_beside_quote(draft.text or "", quote, catalog.persons)
    if quote_talks_about(quote, assigned.full_name):
        draft.person_name = named or None
        draft.speaker_from_text = bool(named) and match_person(named, catalog.persons) is None
        if draft.speaker_from_text and not draft.position_at_time:
            draft.position_at_time = _office_before(draft.text or "", named)
        if not named:
            draft.material_hint = "C"
        return
    if not named or _close_name(assigned.full_name, named, catalog.persons):
        return
    if not _proved_other_speaker(named, catalog.persons):
        return
    hit = match_person(named, catalog.persons)
    draft.person_name = hit.full_name if hit else named
    draft.speaker_from_text = hit is None
    if hit is None and not draft.position_at_time:
        draft.position_at_time = _office_before(draft.text or "", named)


def _proved_other_speaker(named: str, persons: list[PersonRecord]) -> bool:
    """A different catalog person, or a Cyrillic name written next to the verb. A Latin respelling is not proof."""
    if match_person(named, persons) is not None:
        return True
    return re.search(r"[а-яіїєґ]", named, flags=re.IGNORECASE) is not None


_GENERIC_EVENT = {"", "пост", "заявление", "сообщение", "событие"}
_TG_SAID = re.compile(
    r"(телеграм\w*|telegram|тг-канал).{0,48}(напис|заяв|сказ|wrote|posted|said)"
    r"|(напис|заяв|сказ|wrote|posted|said).{0,48}(телеграм\w*|telegram|тг-канал)",
    re.IGNORECASE,
)


def mark_native_event(draft: Draft, catalog: Catalog) -> None:
    """A post on the speaker's own channel is the event. Its publication time is the statement time."""
    url = (draft.url or "").lower()
    if "news.google." in url:
        return
    source = find_source(catalog, draft)
    kind = ""
    if "t.me/" in url:
        kind = "пост в Телеграме"
    elif source is not None and _official_site(source) and not _is_media_source(source):
        kind = "сообщение на сайте"
    elif source is not None and _own_social(draft, catalog):
        kind = "сообщение в соцсети"
    if not kind:
        return
    if draft.statement_at is None:
        draft.statement_at = draft.published_at
    if (draft.event_type or "").strip().lower() in _GENERIC_EVENT:
        draft.event_type = kind
    if (draft.event_title or "").strip().lower() in _GENERIC_EVENT:
        draft.event_title = kind


def note_known_form(draft: Draft) -> None:
    """The article already names the form (a Telegram post, a briefing). Do not leave the event blank."""
    if (draft.event_type or "").strip():
        return
    text = draft.text or ""
    if _TG_SAID.search(text):
        draft.event_type = "пост в Телеграме"
        if not (draft.event_title or "").strip():
            draft.event_title = "пост в Телеграме"
        return
    lowered = text[:500].lower().replace("ё", "е")
    for needle, label in (
        ("пресс-конференц", "пресс-конференция"),
        ("press conference", "пресс-конференция"),
        ("брифинг", "брифинг"),
        ("briefing", "брифинг"),
        ("выступлени", "выступление"),
    ):
        if needle in lowered:
            draft.event_type = label
            if not (draft.event_title or "").strip():
                draft.event_title = label
            return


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
    raw = drop_site_menu((draft.text or "").strip())
    if raw != (draft.text or "").strip():
        draft.text = raw
    feed = routine_feed(draft, source)
    if feed:
        kept = [
            line.strip()
            for line in raw.splitlines()
            if any(ch.isalpha() for ch in line)
            and not any(token in line.lower() for token in ("підписат", "подписат", "subscribe", "офіційний telegram", "официальный telegram"))
        ]
        body = kept[0] if kept else raw
    else:
        body = raw
    floor = 8 if feed else 40
    if len(body) < floor or _looks_like_page(body) or is_cut_off(body):
        return False
    if not feed and not mentions_subject(body):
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
