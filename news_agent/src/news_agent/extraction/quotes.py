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


_STORY_DATE = re.compile(r"\b\d{2}\.\d{2}\.\d{4}\b")
_TEASER_RAIL = re.compile(
    r"\n\d{2}\.\d{2}\.\d{4}\s*[·.]\s*\d{1,2}:\d{2}\s*\n+\s*(?:Читати|Читать|Read more|Weiterlesen)\b",
    re.IGNORECASE,
)


def is_news_listing(text: str | None) -> bool:
    """A sidebar or a 'read more' rail is several stories, not one person's speech."""
    sample = text or ""
    if not sample.strip():
        return False
    dates = _STORY_DATE.findall(sample)
    lowered = sample.lower()
    read_marks = lowered.count("читати") + lowered.count("читать") + lowered.count("read more")
    if len(dates) >= 2:
        return True
    if dates and read_marks:
        return True
    if read_marks >= 2:
        return True
    return False


def drop_news_rail(text: str | None) -> str:
    """Keep the article. Cut the dated 'read next' column that sites append after it."""
    source = text or ""
    match = _TEASER_RAIL.search("\n" + source)
    if not match:
        return source
    cut = match.start() - 1
    if cut < 200:
        return source
    return source[:cut].rstrip()


_SITE_MENU = re.compile(
    r"skip to main content|skip to content|go to main content|go to navigation|notice about cookies|accept all cookies",
    re.IGNORECASE,
)
_SITE_FOOT = re.compile(
    r"\n\s*Agenda\s*\n\s*There are no items yet\b|\n\s*copyright\b|\n\s*all rights reserved\b",
    re.IGNORECASE,
)
_CHROME_LINE = re.compile(
    r"cookie|privacy polic|accept all|manage cookies|skip to |go to navigation|go to main content|go to search|go to footer",
    re.IGNORECASE,
)


def drop_site_menu(text: str | None) -> str:
    """A menu, a 'skip to content' link or a cookie banner is not the statement."""
    source = text or ""
    if not _SITE_MENU.search(source[:4000]):
        return source
    lines = source.splitlines()
    start = next(
        (
            index
            for index, line in enumerate(lines)
            if len(line.strip()) >= 140 and not _CHROME_LINE.search(line)
        ),
        None,
    )
    if start is None:
        return source
    body = "\n".join(lines[start:]).strip()
    foot = _SITE_FOOT.search("\n" + body)
    if foot and foot.start() > 80:
        body = body[: foot.start() - 1].rstrip()
    kept = [
        line
        for line in body.splitlines()
        if line.strip().lower() not in {"publicat:", "publicat"}
        and not re.match(r"^(Mon|Tue|Wed|Thu|Fri|Sat|Sun), \d", line.strip())
        and not _CHROME_LINE.search(line)
    ]
    return "\n".join(kept).strip() or source


def outer_quote_spans(text: str) -> list[tuple[int, int]]:
    """Outermost quote spans. An inner » or ” does not end the speech."""
    spans: list[tuple[int, int]] = []
    pairs = (("«", "»"), ("“", "”"))
    index = 0
    length = len(text)
    while index < length:
        opener = text[index]
        closer = next((right for left, right in pairs if left == opener), "")
        if not closer:
            index += 1
            continue
        depth = 1
        cursor = index + 1
        while cursor < length and depth:
            char = text[cursor]
            if opener != '"' and char == opener:
                depth += 1
            elif char == closer:
                depth -= 1
            cursor += 1
        if depth == 0:
            spans.append((index + 1, cursor - 1))
            index = cursor
        else:
            index += 1
    return spans


def first_outer_quote(text: str) -> str | None:
    sample = text or ""
    for start, end in outer_quote_spans(sample):
        inner = sample[start:end].strip()
        if len(inner) >= 12:
            return inner
    match = re.search(r"\"([^\"\n]{12,})\"", sample)
    if match:
        return match.group(1).strip()
    return None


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


def is_cut_off(text: str | None) -> bool:
    """A teaser that stops mid-sentence is not the speech. O-2.8, not a finished quote."""
    value = (text or "").strip()
    if not re.search(r"(?:\.\.\.|…)\s*$", value):
        return False
    if re.search(r"[,:;(\[]\s*(?:\.\.\.|…)\s*$", value):
        return True
    return not bool(re.search(r"[.!?»\"”]\s*(?:\.\.\.|…)\s*$", value))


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
    for start, end in outer_quote_spans(cleaned):
        inner = norm_ws(cleaned[start:end])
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
                if len(nxt) > 20000:
                    break
                chosen = nxt
                if needle in norm_ws(chosen) and len(norm_ws(chosen)) > len(best):
                    best = norm_ws(chosen)
    if len(best) < len(needle) + 20 or needle not in best:
        return source
    return shorten_if_over_limit(best)


def join_overlapping(base: str, pieces: list[str], overlap: int = 8) -> str:
    """Grow a quote only where another verbatim piece overlaps it.

    A gap is not filled. A word that is not already in one of the pieces is not added.
    """
    current = norm_ws(base)
    if not current:
        return ""
    pool: list[str] = []
    seen = {current}
    for piece in pieces:
        flat = norm_ws(piece)
        if flat and flat not in seen:
            seen.add(flat)
            pool.append(flat)
    for _ in range(12):
        grown = current
        for piece in pool:
            nxt = _attach_overlap(grown, piece, overlap)
            if nxt and len(nxt) > len(grown) and grown in nxt:
                grown = nxt
        if grown == current:
            break
        current = grown
    return current if norm_ws(base) in current else norm_ws(base)


def _attach_overlap(current: str, piece: str, overlap: int) -> str:
    if current in piece:
        return piece
    if piece in current:
        return current
    left = [word for word in current.split(" ") if word]
    right = [word for word in piece.split(" ") if word]
    tail = _suffix_prefix(left, right, overlap)
    if tail:
        return norm_ws(current + " " + " ".join(right[tail:]))
    head = _suffix_prefix(right, left, overlap)
    if head:
        return norm_ws(" ".join(right[:-head]) + " " + current)
    return ""


def _suffix_prefix(left: list[str], right: list[str], overlap: int) -> int:
    limit = min(len(left), len(right))
    for size in range(limit, overlap - 1, -1):
        if left[-size:] == right[:size]:
            return size
    return 0


def assemble_verbatim(fragment: str, pages: list[str]) -> str:
    """The longest speech that can be built from pages without adding words."""
    pieces = [fragment or ""]
    for page in pages:
        if not page:
            continue
        longer = extend_verbatim(fragment, page)
        if longer:
            pieces.append(longer)
        pieces.extend(_overlapping_quotes(fragment, page))
    return join_overlapping(fragment, pieces)


def _overlapping_quotes(fragment: str, page: str) -> list[str]:
    needle = [word for word in norm_ws(fragment).split(" ") if word]
    if len(needle) < 8:
        return []
    found: list[str] = []
    for start, end in outer_quote_spans(page):
        inner = norm_ws(page[start:end])
        words = [word for word in inner.split(" ") if word]
        if _suffix_prefix(needle, words, 8) or _suffix_prefix(words, needle, 8) or any(
            " ".join(needle[index : index + 8]) in inner for index in range(0, len(needle) - 7, 4)
        ):
            found.append(inner)
    return found


def _stops_speech(sentence: str) -> bool:
    head = sentence.strip()
    if len(head) < 40 and head.endswith(":"):
        return True
    return bool(re.match(r"(Reuters|ТАСС|Укринформ|AFP|AP|dpa|Фото|Читайте|Подписывайтесь)\b", head))
