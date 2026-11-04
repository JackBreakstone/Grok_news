"""Who is speaking in a video transcript. Rules of 19.10.2026. Nothing beyond them.

Do not guess. If the steps do not name one person, the turn stays unmarked.
"""

from __future__ import annotations

import re

_ROLE_LINE = re.compile(r"^(?P<role>\[[^\]]+\]|[^:\n]{2,60}):\s*(?P<body>.*)$")
_CUES = re.compile(
    "("
    r"Die (?:erste|zweite|nächste) Frage geht an|"
    r"The (?:first|next) question (?:goes|is) |"
    r"[Сс]лово предоставляется|"
    r"Herr [\wÄÖÜäöüß\-]+, bitte|"
    r"Monsieur le [\w\-]+|"
    r"Madame la [\w\-]+|"
    r"Danke für die Frage|"
    r"Thank you for the question|"
    r"Спасибо за вопрос|"
    r"Что касается вашего вопроса|"
    r"Ich habe eine Frage|"
    r"I have a question|"
    r"У меня вопрос|"
    r"[Вв]опрос к "
    ")",
    re.IGNORECASE,
)
_ASK = re.compile(
    r"(?:Frage an|question (?:for|to)|вопрос к|a question (?:for|to))\s+([^:.?!]{2,80})",
    re.IGNORECASE,
)
_SELF = re.compile(r"(?:как|as|en tant que|als)\s+([^,.!?]{2,40})", re.IGNORECASE)
_HOST = re.compile(
    r"Frage geht an|question (?:goes|is) |слово предоставляется|, bitte\b|Monsieur le |Madame la ",
    re.IGNORECASE,
)
_QUESTION = re.compile(
    r"Ich habe eine Frage|I have a question|У меня вопрос|вопрос к |Frage an |question (?:for|to)",
    re.IGNORECASE,
)
_ANSWER = re.compile(
    r"^(?:Danke für die Frage|Thank you for the question|Спасибо за вопрос|Что касается вашего вопроса)",
    re.IGNORECASE,
)
_OUTLET = re.compile(r",\s*([A-Z][\w.&-]{1,30})\b")


def attribute_transcript(text: str, participants: list[dict] | None = None) -> str:
    """Split a transcript by speaker. Uncertain turns are marked, not guessed."""
    people = [_person(item) for item in (participants or [])]
    pieces = _pieces(text or "")
    state = {"speaker": "", "next": None, "addressee": "", "lang": ""}
    lines = []
    for piece in pieces:
        role, body = _turn(piece, people, state)
        if not body:
            continue
        if role.startswith("["):
            lines.append(f"{role} {body}")
        else:
            lines.append(f"{role}: {body}")
    return "\n".join(lines)


def surname_label(full_name: str) -> str:
    parts = [part for part in (full_name or "").split() if part]
    if len(parts) < 2:
        return full_name.strip()
    return " ".join(parts[1:])


def initial_name(full_name: str) -> str:
    parts = [part for part in (full_name or "").split() if part]
    if len(parts) < 2:
        return full_name.strip()
    return parts[0][0] + "." + " ".join(parts[1:])


def _person(item: dict) -> dict:
    name = str(item.get("name") or "").strip()
    aliases = [str(alias) for alias in item.get("aliases") or [] if str(alias).strip()]
    label = surname_label(name)
    aliases.append(label)
    aliases.append(name)
    return {"label": label, "aliases": [alias.lower() for alias in aliases if alias]}


def _pieces(text: str) -> list[str]:
    found: list[str] = []
    for line in (text or "").splitlines() or [""]:
        sentences = re.split(r"(?<=[.!?])\s+", line.strip())
        for sentence in sentences:
            if not sentence:
                continue
            starts = [match.start() for match in _CUES.finditer(sentence)]
            cuts = [0, *starts, len(sentence)]
            for left, right in zip(cuts, cuts[1:]):
                chunk = sentence[left:right].strip()
                if chunk:
                    found.append(chunk)
    return found


def _turn(piece: str, people: list[dict], state: dict) -> tuple[str, str]:
    marked = _ROLE_LINE.match(piece.strip())
    if marked and _known_role(marked.group("role"), people):
        role = marked.group("role").strip()
        state["speaker"] = role
        state["next"] = None
        state["lang"] = _lang(marked.group("body"))
        return role, marked.group("body").strip()
    if state.get("next") and state["next"][0] == "person" and not _HOST.search(piece) and not _QUESTION.search(piece):
        role = state["next"][1]
        state["next"] = None
        state["speaker"] = role
        state["lang"] = _lang(piece)
        return role, piece.strip()
    if _HOST.search(piece):
        state["next"] = _handoff(piece, people)
        state["speaker"] = "Ведущий"
        state["lang"] = _lang(piece)
        return "Ведущий", piece.strip()
    if state.get("next") and state["next"][0] == "journalist":
        outlet = state["next"][1]
        state["next"] = None
        return _question(piece, people, state, outlet)
    if _QUESTION.search(piece):
        return _question(piece, people, state, "")
    if _ANSWER.search(piece.strip()) and state.get("addressee"):
        role = state["addressee"]
        state["speaker"] = role
        state["addressee"] = ""
        state["lang"] = _lang(piece)
        return role, piece.strip()
    named = _self_name(piece, people)
    if named:
        state["speaker"] = named
        state["lang"] = _lang(piece)
        return named, piece.strip()
    language = _lang(piece)
    if state.get("lang") and language and language != state["lang"]:
        state["lang"] = language
        state["speaker"] = ""
        return "[говорящий не определён: смена языка, говорящий не назван]", piece.strip()
    if language:
        state["lang"] = language
    if state.get("speaker"):
        return state["speaker"], piece.strip()
    return "[говорящий не определён]", piece.strip()


def _known_role(role: str, people: list[dict]) -> bool:
    clean = role.strip().strip("[]")
    if clean.startswith("Вопрос журналиста") or clean.startswith("говорящий не определён") or clean == "Ведущий":
        return True
    return any(person["label"].lower() == clean.lower() for person in people)


def _handoff(piece: str, people: list[dict]) -> tuple[str, str] | None:
    if re.search(r"Frage geht an|question (?:goes|is)", piece, re.IGNORECASE):
        outlet = ""
        found = _OUTLET.search(piece)
        if found:
            outlet = found.group(1)
        return ("journalist", outlet)
    target = _match_one(piece, people)
    if target:
        return ("person", target)
    return None


def _question(piece: str, people: list[dict], state: dict, outlet: str) -> tuple[str, str]:
    if not outlet:
        found = _OUTLET.search(piece)
        outlet = found.group(1) if found else ""
    asked = _ASK.search(piece)
    span = asked.group(1) if asked else ""
    addressee = _match_one(span, people) if span else ""
    if not addressee:
        addressee = ""
    state["addressee"] = addressee
    state["speaker"] = ""
    state["lang"] = _lang(piece)
    label = "[Вопрос журналиста" + (f", {outlet}" if outlet else "") + "]"
    return label, piece.strip()


def _self_name(piece: str, people: list[dict]) -> str:
    found = _SELF.search(piece)
    if not found:
        return ""
    return _match_one(found.group(1), people)


def _match_one(span: str, people: list[dict]) -> str:
    haystack = (span or "").lower()
    if not haystack:
        return ""
    hits = []
    for person in people:
        if any(alias and alias in haystack for alias in person["aliases"]):
            hits.append(person["label"])
    unique = list(dict.fromkeys(hits))
    if len(unique) == 1:
        return unique[0]
    return ""


def _lang(text: str) -> str:
    letters = [char for char in text if char.isalpha()]
    if not letters:
        return ""
    cyr = sum("а" <= char.lower() <= "я" or char.lower() in "ёіїєґ" for char in letters)
    return "cyr" if cyr * 2 >= len(letters) else "lat"
