"""A statement already printed in an earlier review is not printed again."""

from __future__ import annotations

import re
from pathlib import Path

_BLOCK = re.compile(r"\n(?=### )")
_QUOTE = re.compile(r"«([^»]{30,})»")
_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)


def fold(value: str) -> str:
    return (value or "").lower().replace("ё", "е")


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
            first = block.splitlines()[0]
            parts = first.split(" — ", 2)
            author = parts[1] if len(parts) > 1 else ""
            speech = fold(" ".join(_QUOTE.findall(block)))
            if len(speech) < 40 or not author:
                continue
            records.append({"review": label, "who": fold(author), "speech": speech})
    return records


def already_out(statement, priors: list[dict]) -> str:
    if not priors:
        return ""
    who_bits = []
    person = (getattr(statement, "person_name", "") or "").split()
    if person and len(person[-1]) >= 4:
        who_bits.append(fold(person[-1]))
    organ = fold(getattr(statement, "organ_name", "") or "")
    if len(organ) >= 6:
        who_bits.append(organ)
    label = fold(getattr(statement, "author_label", "") or "")
    if len(label) >= 8:
        who_bits.append(label)
    speech = fold(
        " ".join(
            part
            for part in (
                getattr(statement, "quote_original", "") or "",
                getattr(statement, "quote_translation", "") or "",
                getattr(statement, "paraphrase_original", "") or "",
                getattr(statement, "paraphrase_translation", "") or "",
            )
            if part
        )
    )
    words = _WORD.findall(speech)
    if len(words) < 6 or not who_bits:
        return ""
    opening = " ".join(words[:8])
    for prior in priors:
        who = fold(prior["who"])
        if not any(bit in who for bit in who_bits):
            continue
        prior_words = _WORD.findall(fold(prior["speech"]))
        if len(prior_words) < 6:
            continue
        if opening in " ".join(prior_words) or " ".join(prior_words[:8]) in " ".join(words):
            return prior["review"]
    return ""
