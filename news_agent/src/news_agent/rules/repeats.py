"""Memory between reviews.

Before a new block is written the agent searches earlier reviews the same way
the archive search does: same person, compatible event, same words in any
case. A fuller archived speech becomes the quote and the new page stays a
reference. The same speech is not printed again. Anything else is written as found.
"""

from __future__ import annotations

import re
from pathlib import Path

from news_agent.models import SourceRef

_BLOCK = re.compile(r"\n(?=### )")
_QUOTE = re.compile(r"«([^»]{30,})»")
_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)
_URL = re.compile(r"https?://\S+")
_ENDINGS = (
    "иями",
    "ами",
    "ями",
    "ого",
    "ему",
    "ому",
    "ыми",
    "ими",
    "ах",
    "ях",
    "ом",
    "ем",
    "ой",
    "ей",
    "ий",
    "ый",
    "ая",
    "яя",
    "ое",
    "ее",
    "ую",
    "юю",
    "ые",
    "ие",
    "ов",
    "ев",
    "ам",
    "ям",
    "ии",
    "ия",
    "а",
    "я",
    "у",
    "ю",
    "е",
    "о",
    "ы",
    "и",
    "ь",
)
_EVENT_NOISE = ("не установ", "дата высказывания", "контекст не уточн")
_GENERIC_EVENT = {
    "заявлен",
    "сообщен",
    "выступлен",
    "комментар",
    "новост",
    "событ",
    "дата",
    "высказыван",
    "контекст",
    "уточн",
}


def fold(value: str) -> str:
    return (value or "").lower().replace("ё", "е")


def stem_of(word: str) -> str:
    """Same ending list as the archive search on the desk."""
    folded = fold(word)
    for ending in _ENDINGS:
        if folded.endswith(ending) and len(folded) - len(ending) >= 3:
            return folded[: -len(ending)]
    return folded


def content_stems(text: str) -> list[str]:
    stems: list[str] = []
    for word in _WORD.findall(fold(text)):
        if len(word) < 3:
            continue
        stem = stem_of(word)
        if len(stem) >= 3:
            stems.append(stem)
    return stems


def load_prior_speeches(folder: str = "/workspace/news_agent/reviews") -> list[dict]:
    root = Path(folder)
    if not root.is_dir():
        return []
    records: list[dict] = []
    for path in sorted(root.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        if not text.startswith("# Обзор"):
            continue
        header = text.splitlines()[0].removeprefix("# ").strip()
        label = header.removeprefix("Обзор").strip() or header
        for block in _BLOCK.split("\n" + text):
            if not block.startswith("### "):
                continue
            record = _record_from_block(block, label)
            if record is not None:
                records.append(record)
    return records


def _section(block: str, start: str, ends: tuple[str, ...]) -> str:
    if start not in block:
        return ""
    chunk = block.split(start, 1)[1]
    cut = len(chunk)
    for end in ends:
        at = chunk.find(end)
        if at != -1:
            cut = min(cut, at)
    return chunk[:cut]


def _quote_text(chunk: str) -> str:
    parts = [part.strip() for part in _QUOTE.findall(chunk) if part.strip()]
    return " ".join(parts)


def _record_from_block(block: str, label: str) -> dict | None:
    first = block.splitlines()[0]
    parts = first.split(" — ", 2)
    author = parts[1].strip() if len(parts) > 1 else ""
    translation = _quote_text(
        _section(block, "**ПРЯМАЯ РЕЧЬ (перевод):**", ("<details>", "**Отсылки:**", "**Служебное:**"))
    )
    original = _quote_text(_section(block, "ПРЯМАЯ РЕЧЬ (оригинал)</summary>", ("</details>",)))
    speech = fold(" ".join(part for part in (translation, original) if part))
    if len(speech) < 40 or not author:
        return None
    event_line = ""
    for line in block.splitlines():
        if line.startswith("**Событие:**"):
            event_line = line.split(":", 1)[1].strip()
            break
    urls: list[dict] = []
    refs = _section(block, "**Отсылки:**", ("**Служебное:**",))
    for line in refs.splitlines():
        stripped = line.strip()
        if not stripped.startswith("- "):
            continue
        found = _URL.search(stripped)
        if found is None:
            continue
        url = found.group(0).rstrip(").,;>")
        name = stripped[2 : found.start()].split(",")[0].strip(" ,—-") or "Архив"
        urls.append({"name": name, "url": url})
    return {
        "review": label,
        "who": author,
        "speech": speech,
        "translation": translation,
        "original": original,
        "event": event_line,
        "urls": urls,
    }


def already_out(statement, priors: list[dict]) -> str:
    kind, prior = classify_prior(statement, priors)
    if kind == "same" and prior is not None:
        return str(prior["review"])
    return ""


def classify_prior(statement, priors: list[dict]) -> tuple[str, dict | None]:
    """Return same, fuller, shorter, or nothing. Fuller means the archive text is longer."""
    if not priors:
        return "", None
    bits = _identity_bits(statement)
    new_text = _shown_text(statement)
    new_stems = content_stems(new_text)
    if len(new_stems) < 5 or not bits:
        return "", None
    best_fuller: dict | None = None
    best_fuller_size = 0
    best_same: dict | None = None
    best_shorter: dict | None = None
    for prior in priors:
        if not _who_matches(prior.get("who") or "", bits):
            continue
        if _events_conflict(_statement_event(statement), prior.get("event") or ""):
            continue
        prior_text = _prior_text(prior)
        prior_stems = content_stems(prior_text)
        if not _same_speech(new_stems, prior_stems):
            continue
        fresh = [stem for stem in new_stems if stem not in set(prior_stems)]
        if len(fresh) >= 2:
            best_shorter = best_shorter or prior
            continue
        new_size = len(new_stems)
        prior_size = len(prior_stems)
        cased = (prior.get("translation") or prior.get("original") or "").strip()
        if cased and prior_size >= new_size + 4 and prior_size >= int(new_size * 1.2):
            if prior_size > best_fuller_size:
                best_fuller = prior
                best_fuller_size = prior_size
            continue
        if new_size >= prior_size + 4 and new_size >= int(max(prior_size, 1) * 1.2):
            best_shorter = best_shorter or prior
            continue
        best_same = best_same or prior
    if best_fuller is not None:
        return "fuller", best_fuller
    if best_same is not None:
        return "same", best_same
    if best_shorter is not None:
        return "shorter", best_shorter
    return "", None


def adopt_fuller(statement, prior: dict) -> None:
    """The archived speech becomes the quote. Today's page stays in the references."""
    translation = (prior.get("translation") or "").strip()
    original = (prior.get("original") or "").strip()
    if getattr(statement, "material_type", "") == "C":
        current = statement.paraphrase_translation or statement.paraphrase_original or ""
        fuller = translation or original
        if fuller and len(content_stems(fuller)) > len(content_stems(current)):
            statement.paraphrase_translation = fuller
    elif (getattr(statement, "language", "") or "") == "ru":
        fuller = translation or original
        current = statement.quote_original or statement.quote_translation or ""
        if fuller and len(content_stems(fuller)) > len(content_stems(current)):
            statement.quote_original = fuller
            statement.quote_valid = True
    else:
        if translation and len(content_stems(translation)) > len(content_stems(statement.quote_translation or "")):
            statement.quote_translation = translation
        if original and len(content_stems(original)) > len(content_stems(statement.quote_original or "")):
            statement.quote_original = original
            statement.quote_valid = True
    note = (
        f"Основа — более полный текст из обзора {prior['review']}. "
        "Новая публикация дана в отсылках."
    )
    if note not in statement.service_notes:
        statement.service_notes.append(note)
    existing = {ref.url for ref in statement.refs if ref.url}
    archive_added = False
    for item in prior.get("urls") or []:
        url = item.get("url") or ""
        if not url or url in existing:
            continue
        statement.refs.append(
            SourceRef(
                source_name=item.get("name") or "Архив",
                url=url,
                note=f"более полный текст, обзор {prior['review']}",
                is_base=True,
            )
        )
        existing.add(url)
        archive_added = True
    if archive_added:
        for ref in statement.refs:
            if "более полный текст" not in (ref.note or ""):
                ref.is_base = False


def note_shorter_prior(statement, prior: dict) -> None:
    fresh = [
        stem
        for stem in content_stems(_shown_text(statement))
        if stem not in set(content_stems(_prior_text(prior)))
    ]
    if len(fresh) >= 2:
        note = f"В обзоре {prior['review']} этих слов не было. Основа — сегодняшний текст."
    else:
        note = f"В обзоре {prior['review']} эта речь короче. Основа — сегодняшний текст."
    if note not in statement.service_notes:
        statement.service_notes.append(note)


def _identity_bits(statement) -> list[str]:
    person = (getattr(statement, "person_name", "") or "").split()
    if not person:
        tail = (getattr(statement, "author_label", "") or "").split(",")[-1]
        person = tail.split()
    if person and len(fold(person[-1])) >= 4:
        return [stem_of(person[-1])]
    organ = getattr(statement, "organ_name", "") or ""
    if not organ:
        organ = (getattr(statement, "author_label", "") or "").split(",")[0]
    stems = [stem_of(word) for word in _WORD.findall(fold(organ)) if len(word) >= 5]
    return [stem for stem in stems if len(stem) >= 4][:3]


def _who_matches(who: str, bits: list[str]) -> bool:
    tokens = set(_WORD.findall(fold(who)))
    stems = set(content_stems(who))
    for bit in bits:
        if bit in stems or bit in tokens:
            return True
        if len(bit) >= 4 and any(token.startswith(bit) for token in tokens):
            return True
    return False


def _statement_event(statement) -> str:
    return " ".join(
        part
        for part in (
            getattr(statement, "event_title", "") or "",
            getattr(statement, "event_type", "") or "",
            getattr(statement, "event_place", "") or "",
            getattr(statement, "event_occasion", "") or "",
        )
        if part
    )


def _event_stems(text: str) -> set[str]:
    folded = fold(text)
    if not folded:
        return set()
    for noise in _EVENT_NOISE:
        folded = folded.replace(noise, " ")
    return {stem for stem in content_stems(folded) if stem not in _GENERIC_EVENT}


def _events_conflict(left: str, right: str) -> bool:
    one = _event_stems(left)
    other = _event_stems(right)
    if not one or not other:
        return False
    return not (one & other)


def _shown_text(statement) -> str:
    if getattr(statement, "material_type", "") == "C":
        return statement.paraphrase_translation or statement.paraphrase_original or ""
    if (getattr(statement, "language", "") or "") == "ru":
        return statement.quote_original or statement.quote_translation or ""
    return statement.quote_translation or statement.quote_original or ""


def _prior_text(prior: dict) -> str:
    translation = (prior.get("translation") or "").strip()
    original = (prior.get("original") or "").strip()
    if translation and original:
        if len(content_stems(original)) > len(content_stems(translation)):
            return original
        return translation
    return translation or original or prior.get("speech") or ""


def copy_ratio(left: str, right: str) -> float:
    a = content_stems(left)
    b = content_stems(right)
    if not a or not b:
        return 0.0
    short, long = (a, b) if len(a) <= len(b) else (b, a)
    return _cover(short, long)


def same_wording(left: str, right: str) -> bool:
    """True when two texts are one speech: a copy, or the same speech in another language.

    A shared footer is not a speech. The loose check looks only at the opening
    and needs several distinctive words, not one number from the site chrome.
    """
    if copy_ratio(left, right) >= 0.75:
        a = content_stems(left)
        b = content_stems(right)
        short, long = (a, b) if len(a) <= len(b) else (b, a)
        if len(short) >= 12 and not (len(short) < 25 and len(long) > len(short) * 3):
            return True
    shared = _marks(_opening(left)) & _marks(_opening(right))
    numbers = {token for token in shared if token.isdigit() and not 1900 <= int(token) <= 2100}
    words = {token for token in shared if not token.isdigit() and len(token) >= 8} - _PAGE_MARKS
    return bool(numbers) and bool(words)


def _opening(text: str) -> str:
    return " ".join((text or "").split()[:80])


_PAGE_MARKS = {
    "published", "updated", "november", "december", "january", "february",
    "march", "april", "june", "july", "august", "september", "october",
    "government", "ministry", "department", "departments", "copyright",
    "accessibility", "guidance", "cookies", "website",
}


def _cover(short: list[str], long: list[str]) -> float:
    bag: dict[str, int] = {}
    for stem in long:
        bag[stem] = bag.get(stem, 0) + 1
    hit = 0
    for stem in short:
        if bag.get(stem, 0):
            bag[stem] -= 1
            hit += 1
    return hit / len(short) if short else 0.0


_MARK = re.compile(r"\b\d{2,}\b|[A-Za-z][\w’'-]{5,}")
_COMMON_MARKS = {
    "ukraine", "ukrainian", "russia", "russian", "europe", "european",
    "president", "minister", "https", "http", "zelensky", "zelenskyy",
    "putin", "today", "people", "country", "government", "starlink",
}


def _marks(text: str) -> set[str]:
    return {item.group(0).lower() for item in _MARK.finditer(text or "")} - _COMMON_MARKS


def _same_speech(new_stems: list[str], prior_stems: list[str]) -> bool:
    if len(new_stems) < 5 or len(prior_stems) < 5:
        return False
    short, long = (new_stems, prior_stems) if len(new_stems) <= len(prior_stems) else (prior_stems, new_stems)
    probe = short[:8]
    position = 0
    found = 0
    for stem in probe:
        while position < len(long) and long[position] != stem:
            position += 1
        if position >= len(long):
            break
        found += 1
        position += 1
    return found >= min(6, len(probe)) and found / len(probe) >= 0.75
