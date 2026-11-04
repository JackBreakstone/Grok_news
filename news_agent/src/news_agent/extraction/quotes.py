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
