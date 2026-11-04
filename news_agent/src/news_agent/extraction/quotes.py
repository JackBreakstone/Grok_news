from __future__ import annotations

import re

_WS = re.compile(r"\s+")


def norm_ws(text: str | None) -> str:
    if not text:
        return ""
    return _WS.sub(" ", text.replace("\u00a0", " ")).strip()


def quote_is_substring(quote: str | None, source_text: str | None) -> bool:
    """True only when the quote survives whitespace normalization as a substring.

    The agent never reconstructs words. A failed check must drop the quotation.
    """
    needle = norm_ws(quote)
    haystack = norm_ws(source_text)
    if not needle or not haystack:
        return False
    return needle in haystack


def strip_wrapping_quotes(text: str) -> str:
    value = text.strip()
    pairs = [("«", "»"), ("\"", "\""), ("“", "”"), ("„", "“"), ("'", "'")]
    changed = True
    while changed and value:
        changed = False
        for left, right in pairs:
            if value.startswith(left) and value.endswith(right) and len(value) > len(left) + len(right):
                value = value[len(left) : -len(right)].strip()
                changed = True
    return value


def word_count(text: str) -> int:
    return len([w for w in norm_ws(text).split(" ") if w])


def shorten_if_over_limit(text: str, limit: int = 3000) -> str:
    """O-6.3: only past 3000 words, and only with the mandated ellipsis marker."""
    words = norm_ws(text).split(" ")
    words = [w for w in words if w]
    if len(words) <= limit:
        return text.strip()
    head = " ".join(words[:400])
    tail = " ".join(words[-200:])
    return f"{head} […] {tail}"


def extend_verbatim(fragment: str | None, page: str | None) -> str:
    """Longest stretch of the page that already contains the fragment. No new words."""
    needle = norm_ws(fragment)
    source = fragment.strip() if fragment else ""
    if len(needle) < 40 or not page:
        return source
    cleaned = page.replace("\u00a0", " ")
    cleaned = re.sub(r"[ \t\r\f\v]+", " ", cleaned)
    flat = norm_ws(cleaned)
    if needle not in flat:
        return source
    best = needle
    for match in re.finditer(r"«([^»]{40,6000})»|“([^”]{40,6000})”", cleaned):
        inner = norm_ws(next(group for group in match.groups() if group))
        if needle in inner and len(inner) > len(best):
            best = inner
    if len(best) < len(needle) + 20:
        sentences = [part.strip() for part in re.split(r"(?<=[.!?…])\s+", flat) if part.strip()]
        start = next((index for index, part in enumerate(sentences) if needle[:80] in part or part in needle), None)
        if start is None:
            start = next((index for index, part in enumerate(sentences) if part[:40] and part[:40] in needle), None)
        if start is not None:
            chosen = ""
            for part in sentences[start:]:
                if chosen and _stops_speech(part):
                    break
                nxt = f"{chosen} {part}".strip()
                if len(nxt) > 4000:
                    break
                chosen = nxt
                if needle in norm_ws(chosen) and len(norm_ws(chosen)) > len(best):
                    best = norm_ws(chosen)
    if len(best) < len(needle) + 20 or needle not in best:
        return source
    return shorten_if_over_limit(best)


def _stops_speech(sentence: str) -> bool:
    head = sentence.strip()
    if len(head) < 40 and head.endswith(":"):
        return True
    return bool(re.match(r"(Reuters|ТАСС|Укринформ|AFP|AP|dpa|Фото|Читайте|Подписывайтесь)\b", head))
