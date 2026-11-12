"""SKILL #4: Quote Extractor and Verbatim Validator.

A model may propose a span. Only deterministic code may accept it.
A span that is not in the source is not a quote.
"""

from __future__ import annotations

import hashlib
import html
import re
import unicodedata

from news_agent.extraction.quotes import outer_quote_spans

_WS = re.compile(r"\s+")
_TAG = re.compile(r"(?is)<(script|style|nav|footer|aside)\b[^>]*>.*?</\1>")
_BREAK = re.compile(r"(?i)<br\s*/?>|</p>|</h[1-6]>|</blockquote>|</div>|</li>")
_HTML = re.compile(r"<[^>]+>")
_QUOTE = re.compile(r"«([^»]{15,20000})»|“([^”]{15,20000})”|„([^“]{15,20000})“|\"([^\"\n]{15,20000})\"")
_STRAIGHT = re.compile(r"„([^“]{15,20000})“|\"([^\"\n]{15,20000})\"")
_SPEAKER = re.compile(r"(?m)^([^\n:]{2,80}):\s+(\S.{15,2000})$")
_THREAD = re.compile(r"\b(\d+)\s*/\s*(\d+)\b")
_QUOTES = set("«»„“”\"'‚‘’")
_DASHES = set("—–‐‑")
_VERBS = (
    "said",
    "stated",
    "declared",
    "told",
    "added",
    "noted",
    "sagte",
    "erklärte",
    "betonte",
    "déclaré",
    "dijo",
    "declaró",
    "powiedział",
    "oświadczył",
    "заявил",
    "заявила",
    "сказал",
    "сказала",
    "заявив",
    "сказав",
)
_OFFICIAL = {
    "official_social",
    "official_video",
    "official_site",
    "official_transcript",
    "national_wire",
}


def extract_quotes(request: dict) -> dict:
    """Return verified fragments. Failed spans are not quotes."""
    source = dict(request.get("source") or {})
    raw = dict(request.get("raw") or {})
    targets = [dict(item) for item in (request.get("targets") or [])]
    hint = dict(request.get("event_hint") or {})
    time_hint = dict(request.get("time_hint") or {})
    access = (source.get("access_status") or "full").strip()
    url = source.get("url") or ""
    proposed = list(request.get("proposed_spans") or [])
    corroboration = int(request.get("independent_sources") or 1)
    if access in {"login_wall", "paywall"}:
        return _empty(targets, access, "источник закрыт, цитата недоступна", url, "blocked")
    if access == "deleted" and not (raw.get("archive_text") or "").strip():
        return _empty(targets, "deleted", "ФАКТ ЗАФИКСИРОВАН, АРХИВ НЕДОСТУПЕН", url, "blocked")
    original = _plain(raw, access)
    normalized = normalize_strict(original)
    structured = _keep_lines(original)
    if _significant(normalized) < 200:
        return _empty(targets, "insufficient_text", "нормализованный текст короче 200 знаков", url, "rules_quotes")
    language = _language(normalized, source.get("language_hint") or "")
    structure = _structure(source, raw, structured)
    spans_proposed = 0
    spans_verified = 0
    spans_failed = 0
    warnings_run: list[str] = []
    notes_run: list[str] = []
    if access == "partial":
        warnings_run.append("PARTIAL_TEXT")
    if access == "moved":
        warnings_run.append("MOVED_URL")
    if access == "deleted":
        warnings_run.append("FROM_ARCHIVE")
        notes_run.append("УДАЛЕНО")
    if language.get("mismatch"):
        warnings_run.append("LANG_MISMATCH")
    transcript = raw.get("video_transcript") or {}
    if transcript.get("auto_generated"):
        warnings_run.append("РАСШИФРОВКА (автоматическая), возможны ошибки распознавания")
    elif structure == "official_video_transcript":
        warnings_run.append("РАСШИФРОВКА, возможны ошибки распознавания")
    if transcript.get("partial"):
        notes_run.append("РАСШИФРОВАНО ЧАСТИЧНО")
    lowered = normalized.lower()
    if "auto-translat" in lowered or "auto translated" in lowered:
        warnings_run.append("AUTO_TRANSLATED_SOURCE")
    found: list[dict] = []
    rule_spans = _rule_spans(normalized, targets, structure, structured)
    spans_proposed += len(rule_spans)
    for span in rule_spans:
        verdict = _verify_slice(normalized, span["start"], span["end"])
        if verdict is None:
            spans_failed += 1
            continue
        spans_verified += 1
        found.append(span)
    for item in proposed:
        spans_proposed += 1
        accepted = _accept_proposal(normalized, item, targets)
        if accepted is None:
            spans_failed += 1
            continue
        spans_verified += 1
        if accepted.get("warning"):
            warnings_run.append(accepted["warning"])
        found.append(accepted)
    found = _dedupe(found)
    grouped: dict[tuple, list] = {}
    for span in found:
        if span.get("material") == "C":
            continue
        key = (
            span["target_name"],
            span.get("venue_type") or hint.get("venue_type") or "statement",
            _norm_key(hint.get("occasion") or ""),
            _date(time_hint.get("statement_time_utc3")),
        )
        grouped.setdefault(key, []).append(span)
    fragments = []
    for spans in grouped.values():
        fragment = _fragment(spans, source, hint, time_hint, language["code"], warnings_run, notes_run, normalized)
        if fragment is not None:
            fragments.append(fragment)
    not_extracted = []
    covered = {span["target_name"] for span in found}
    for target in targets:
        name = target.get("name") or ""
        if name in covered or any(item["target_name"] == name for item in found):
            continue
        paraphrase = _paraphrase(normalized, target)
        priority = int(source.get("source_priority") or 3)
        if paraphrase and priority == 1 and corroboration >= 2 and (target.get("kind") or "person") == "person":
            fragments.append(
                _paraphrase_fragment(paraphrase, target, source, hint, time_hint, language["code"], normalized)
            )
            continue
        if paraphrase and priority > 1:
            not_extracted.append(
                {"target": name, "reason": "below_priority", "details": "пересказ не из приоритета 1", "url": url}
            )
            continue
        if (target.get("kind") or "") == "organ" and _official(source):
            organ_span = _organ_span(normalized, target)
            if organ_span is not None:
                spans_proposed += 1
                spans_verified += 1
                built = _fragment([organ_span], source, hint, time_hint, language["code"], warnings_run, notes_run, normalized)
                if built is not None:
                    fragments.append(built)
                continue
        not_extracted.append(
            {"target": name, "reason": "no_direct_speech", "details": "прямой речи этого лица в тексте нет", "url": url}
        )
    if spans_failed:
        not_extracted.append(
            {
                "target": "",
                "reason": "LLM_HALLUCINATION_DETECTED",
                "details": f"не прошли проверку вхождения: {spans_failed}",
                "url": url,
            }
        )
    storage = {"raw_text_original": original, "raw_text_normalized": normalized}
    if access == "edited" and (raw.get("previous_text") or "").strip():
        storage["edit_history"] = [raw.get("previous_text") or "", original]
        notes_run.append("ОТРЕДАКТИРОВАНО")
    payload = {
        "fragments": [item for item in fragments if item],
        "not_extracted": not_extracted,
        "storage": storage,
        "trace": {
            "extraction_method": "rules_transcript" if structure == "official_transcript" else "rules_quotes",
            "language_detected": language["code"],
            "normalization_version": "1.0",
            "spans_proposed": spans_proposed,
            "spans_verified": spans_verified,
            "spans_failed": spans_failed,
        },
    }
    violations = _validate(payload)
    if violations:
        payload["status"] = "INVALID_FRAGMENT"
        payload["violations"] = violations
        return payload
    if spans_failed or "PARTIAL_TEXT" in warnings_run:
        payload["status"] = "REQUIRES_HUMAN_REVIEW"
    return payload


def normalize_strict(text: str | None) -> str:
    value = unicodedata.normalize("NFC", text or "")
    for char in ("\u200b", "\ufeff", "\xad"):
        value = value.replace(char, "")
    value = value.replace("\xa0", " ")
    value = _WS.sub(" ", value).strip()
    return value


def normalize_loose(text: str | None) -> str:
    return _loose(normalize_strict(text))[0]


def _plain(raw: dict, access: str) -> str:
    if access == "deleted" and (raw.get("archive_text") or "").strip():
        return str(raw.get("archive_text") or "")
    chunks: list[str] = []
    if raw.get("html"):
        chunks.append(_html_text(str(raw["html"])))
    if raw.get("text"):
        chunks.append(str(raw["text"]))
    rss = raw.get("rss_item") or {}
    rss_text = " ".join(str(rss.get(key) or "") for key in ("title", "description", "content"))
    if rss_text.strip():
        chunks.append(_html_text(rss_text))
    post = raw.get("post_json") or {}
    if post.get("text"):
        chunks.append(str(post["text"]))
    transcript = raw.get("video_transcript") or {}
    segments = transcript.get("segments") or []
    if segments:
        chunks.append("\n".join(str(segment.get("text") or "") for segment in segments))
    if not chunks:
        return ""
    return max(chunks, key=_significant)


def _html_text(source: str) -> str:
    value = _TAG.sub(" ", source)
    value = _BREAK.sub("\n", value)
    value = _HTML.sub(" ", value)
    return html.unescape(value)


def _rule_spans(normalized: str, targets: list[dict], structure: str, structured: str) -> list[dict]:
    spans: list[dict] = []
    if structure in {"official_transcript", "official_video_transcript"}:
        spans.extend(_transcript_spans(normalized, targets, structured))
    occupied: set[tuple[int, int]] = set()
    for start, end in outer_quote_spans(normalized):
        if not (15 <= end - start <= 20000):
            continue
        opener = normalized[start - 1 : start]
        if opener not in {"«", "“"}:
            continue
        target = _attribute(normalized, start, end, targets, normalized[start:end])
        if target is None or (target.get("kind") or "person") == "organ":
            continue
        spans.append(_span(target, start, end, normalized[start:end], "A"))
        occupied.add((start, end))
    for match in _STRAIGHT.finditer(normalized):
        inner = next(group for group in match.groups() if group)
        start = match.start(match.lastindex)
        end = match.end(match.lastindex)
        if (start, end) in occupied:
            continue
        target = _attribute(normalized, start, end, targets, inner)
        if target is None or (target.get("kind") or "person") == "organ":
            continue
        spans.append(_span(target, start, end, normalized[start:end], "A"))
    return _dedupe(spans)


def _transcript_spans(normalized: str, targets: list[dict], structured: str) -> list[dict]:
    spans = []
    for match in _SPEAKER.finditer(structured):
        label = match.group(1).strip()
        speech = normalize_strict(match.group(2))
        target = _match_label(label, targets)
        if target is None or (target.get("kind") or "person") == "organ" or not speech:
            continue
        start = normalized.find(speech)
        if start < 0:
            continue
        spans.append(_span(target, start, start + len(speech), speech, "A"))
    return spans


def _accept_proposal(normalized: str, item: dict, targets: list[dict]) -> dict | None:
    text = str(item.get("text") or "").strip()
    if not text:
        return None
    strict = normalize_strict(text)
    pos = normalized.find(strict) if strict else -1
    warning = ""
    if pos < 0:
        loose_source, mapping = _loose(normalized)
        loose_needle = _loose(strict)[0]
        found = loose_source.find(loose_needle) if loose_needle else -1
        if found < 0:
            return None
        pos = mapping[found]
        end = mapping[found + len(loose_needle) - 1] + 1
        warning = "NORMALIZED_MINOR"
    else:
        end = pos + len(strict)
    target = _target_by_name(item.get("target") or item.get("name") or "", targets)
    if target is None:
        target = _attribute(normalized, pos, end, targets, normalized[pos:end])
    if target is None:
        return None
    span = _span(target, pos, end, normalized[pos:end], "A")
    if warning:
        span["warning"] = warning
    return span


def _fragment(spans, source, hint, time_hint, language, warnings_run, notes_run, normalized) -> dict | None:
    if not spans:
        return None
    spans = sorted(spans, key=lambda item: item["start"])
    target = spans[0]["target"]
    parts = []
    gap = False
    for index, span in enumerate(spans):
        parts.append(span["text"])
        if index and span["start"] > spans[index - 1]["end"]:
            gap = True
    text = " […] ".join(parts) if gap else " ".join(parts)
    venue_type = hint.get("venue_type") or "statement"
    occasion = hint.get("occasion") or ""
    when = time_hint.get("statement_time_utc3") or ""
    precision = time_hint.get("date_precision") or ("unknown" if not when else "minute")
    official = _official(source)
    notes = list(notes_run)
    warnings = list(warnings_run)
    for span in spans:
        if span.get("warning") and span["warning"] not in warnings:
            warnings.append(span["warning"])
    if spans[0]["material"] == "A" and not official:
        notes.append("PRIMARY_SOURCE_NOT_THIS")
    if _THREAD.search(normalized):
        thread = _THREAD.search(normalized)
        thread_marker = f"{thread.group(1)}/{thread.group(2)}"
    else:
        thread_marker = None
    kind = target.get("kind") or "person"
    return {
        "fragment_id": _fragment_id(target.get("name") or "", source.get("source_id") or "", venue_type, occasion, when),
        "person": {
            "name": target.get("name") or "",
            "rank": int(target.get("rank") or 3),
            "position": target.get("position") or "",
            "organ": target.get("organ") or (source.get("publisher") if kind == "organ" else ""),
        },
        "author_type": "organ" if kind == "organ" or spans[0]["material"] == "B" else "person",
        "material_type": "Б" if spans[0]["material"] == "B" else "A",
        "source": {
            "source_id": source.get("source_id") or "",
            "url": source.get("url") or "",
            "source_priority": int(source.get("source_priority") or 3),
            "source_type": source.get("source_type") or "",
            "publisher": source.get("publisher") or "",
        },
        "statement_time_utc3": when,
        "date_precision": precision,
        "venue_type": venue_type,
        "venue_name": hint.get("venue_name") or "",
        "occasion": occasion,
        "trigger_event": hint.get("trigger_event"),
        "place": hint.get("place") or "",
        "text": text,
        "lang": language,
        "spans": [{"start": span["start"], "end": span["end"], "text": span["text"]} for span in spans],
        "gap_between_spans": gap,
        "thread_marker": thread_marker,
        "quote_validation": {
            "status": "VERIFIED",
            "method": "exact_substring_after_whitespace_unicode_normalization",
            "failures": [],
        },
        "warnings": warnings,
        "notes": notes,
        "primary_source": bool(official and spans[0]["material"] == "A"),
    }


def _paraphrase_fragment(sentence, target, source, hint, time_hint, language, normalized) -> dict:
    start = normalized.find(sentence)
    venue_type = hint.get("venue_type") or "statement"
    when = time_hint.get("statement_time_utc3") or ""
    publisher = source.get("publisher") or source.get("source_id") or ""
    return {
        "fragment_id": _fragment_id(
            target.get("name") or "",
            source.get("source_id") or "",
            venue_type,
            hint.get("occasion") or "",
            when,
        ),
        "person": {
            "name": target.get("name") or "",
            "rank": int(target.get("rank") or 3),
            "position": target.get("position") or "",
            "organ": target.get("organ") or "",
        },
        "author_type": "person",
        "material_type": "В",
        "source": {
            "source_id": source.get("source_id") or "",
            "url": source.get("url") or "",
            "source_priority": int(source.get("source_priority") or 3),
            "source_type": source.get("source_type") or "",
            "publisher": source.get("publisher") or "",
        },
        "statement_time_utc3": when,
        "date_precision": time_hint.get("date_precision") or "unknown",
        "venue_type": venue_type,
        "venue_name": hint.get("venue_name") or "",
        "occasion": hint.get("occasion") or "",
        "trigger_event": hint.get("trigger_event"),
        "place": hint.get("place") or "",
        "text": sentence,
        "lang": language,
        "spans": [{"start": start, "end": start + len(sentence), "text": sentence}],
        "gap_between_spans": False,
        "thread_marker": None,
        "quote_validation": {"status": "VERIFIED", "method": "attribution_only", "failures": []},
        "warnings": ["ПЕРЕСКАЗ"],
        "notes": [f"ПЕРЕСКАЗ: {publisher}"],
        "primary_source": False,
    }


def _organ_span(normalized: str, target: dict) -> dict | None:
    aliases = _aliases(target)
    if not aliases:
        return None
    if not any(alias.lower() in normalized.lower() for alias in aliases):
        return None
    return _span(target, 0, len(normalized), normalized, "B")


def _paraphrase(normalized: str, target: dict) -> str:
    aliases = _aliases(target)
    if not aliases:
        return ""
    sentences = re.split(r"(?<=[.!?])\s+", normalized)
    for sentence in sentences:
        lowered = sentence.lower()
        if any(alias.lower() in lowered for alias in aliases) and any(verb in lowered for verb in _VERBS):
            if _QUOTE.search(sentence):
                continue
            return sentence.strip()
    return ""


def _attribute(normalized: str, start: int, end: int, targets: list[dict], inner: str):
    before = normalized[max(0, start - 200) : start]
    after = normalized[end : end + 200]
    found = _closest(before, targets, from_end=True) or _closest(after, targets, from_end=False)
    if found is not None:
        return found
    return _closest(inner, targets, from_end=True)


def _closest(window: str, targets: list[dict], *, from_end: bool):
    best = None
    best_at = -1
    lowered = window.lower()
    for target in targets:
        if (target.get("kind") or "person") == "organ":
            continue
        for alias in _aliases(target):
            probe = alias.lower()
            at = lowered.rfind(probe) if from_end else lowered.find(probe)
            if at >= 0 and at >= best_at and len(probe) >= 3:
                best = target
                best_at = at
    return best


def _match_label(label: str, targets: list[dict]):
    lowered = label.lower()
    best = None
    best_len = 0
    for target in targets:
        for alias in _aliases(target):
            if alias.lower() in lowered and len(alias) > best_len:
                best = target
                best_len = len(alias)
    return best


def _target_by_name(name: str, targets: list[dict]):
    wanted = name.strip().lower()
    if not wanted:
        return None
    for target in targets:
        if (target.get("name") or "").strip().lower() == wanted:
            return target
        if any(alias.lower() == wanted for alias in _aliases(target)):
            return target
    return None


def _aliases(target: dict) -> list[str]:
    values = [target.get("name") or "", target.get("position") or ""]
    values.extend(target.get("aliases") or [])
    out: list[str] = []
    for value in values:
        text = str(value).strip()
        if len(text) >= 3 and text not in out:
            out.append(text)
    return out


def _span(target: dict, start: int, end: int, text: str, material: str) -> dict:
    return {
        "target": target,
        "target_name": target.get("name") or "",
        "start": start,
        "end": end,
        "text": text,
        "material": material,
    }


def _verify_slice(normalized: str, start: int, end: int) -> str | None:
    if start < 0 or end > len(normalized) or start >= end:
        return None
    chunk = normalized[start:end]
    if chunk and chunk in normalized:
        return chunk
    return None


def _loose(text: str) -> tuple[str, list[int]]:
    chars: list[str] = []
    mapping: list[int] = []
    for index, char in enumerate(text):
        if char in _QUOTES:
            chars.append('"')
            mapping.append(index)
        elif char in _DASHES:
            chars.append("-")
            mapping.append(index)
        elif char == "…":
            chars.extend([".", ".", "."])
            mapping.extend([index, index, index])
        else:
            chars.append(char)
            mapping.append(index)
    return "".join(chars), mapping


def _fragment_id(name: str, source_id: str, venue_type: str, occasion: str, when: str) -> str:
    raw = "|".join([_norm_key(name), source_id, venue_type, _norm_key(occasion) or "none", _date(when) or "none"])
    return "f-" + hashlib.sha1(raw.encode()).hexdigest()[:12]


def _validate(payload: dict) -> list[str]:
    errors = []
    normalized = (payload.get("storage") or {}).get("raw_text_normalized") or ""
    seen = set()
    for fragment in payload["fragments"]:
        if fragment["fragment_id"] in seen:
            errors.append(f"дубль {fragment['fragment_id']}")
        seen.add(fragment["fragment_id"])
        if fragment["material_type"] == "В" and _QUOTE.search(fragment["text"]):
            errors.append(f"{fragment['fragment_id']}: у пересказа не должно быть кавычек")
        for span in fragment["spans"]:
            if normalized[span["start"] : span["end"]] != span["text"]:
                errors.append(f"{fragment['fragment_id']}: span не совпал с источником")
            if normalize_strict(span["text"]) != span["text"]:
                errors.append(f"{fragment['fragment_id']}: span не нормализован")
    return errors


def _empty(targets: list[dict], reason: str, details: str, url: str, method: str) -> dict:
    return {
        "fragments": [],
        "not_extracted": [
            {"target": target.get("name") or "", "reason": reason, "details": details, "url": url} for target in targets
        ],
        "storage": {"raw_text_original": "", "raw_text_normalized": ""},
        "trace": {
            "extraction_method": method,
            "language_detected": "",
            "normalization_version": "1.0",
            "spans_proposed": 0,
            "spans_verified": 0,
            "spans_failed": 0,
        },
    }


def _keep_lines(text: str) -> str:
    value = unicodedata.normalize("NFC", text or "")
    for char in ("\u200b", "\ufeff", "\xad"):
        value = value.replace(char, "")
    value = value.replace("\xa0", " ")
    value = re.sub(r"[ \t\f\v]+", " ", value)
    return value.strip()


def _structure(source: dict, raw: dict, structured: str) -> str:
    if raw.get("video_transcript"):
        return "official_video_transcript"
    kind = (source.get("source_type") or "").lower()
    if "transcript" in kind or len(_SPEAKER.findall(structured)) >= 2:
        return "official_transcript"
    if kind in {"telegram", "x", "official_social"}:
        return "official_social_post"
    if kind in {"media", "agency"}:
        return "media_article"
    return "official_press_release"


def _language(text: str, hint: str) -> dict:
    cyr = sum(1 for char in text if "а" <= char.lower() <= "я" or char.lower() in "іїєґё")
    lat = sum(1 for char in text if "a" <= char.lower() <= "z")
    detected = "ru" if cyr > lat else "en"
    hint_code = (hint or "").strip().lower()[:2]
    return {"code": hint_code or detected, "mismatch": bool(hint_code and hint_code != detected)}


def _official(source: dict) -> bool:
    return (source.get("source_type") or "") in _OFFICIAL


def _significant(text: str) -> int:
    return len(re.sub(r"\s+", "", text or ""))


def _norm_key(value: str) -> str:
    return normalize_strict(value).lower()


def _date(value: str | None) -> str:
    if not value or "T" not in value:
        return ""
    return value.split("T", 1)[0]


def _dedupe(spans: list[dict]) -> list[dict]:
    seen = set()
    out = []
    for span in spans:
        key = (span["target_name"], span["start"], span["end"])
        if key in seen:
            continue
        seen.add(key)
        out.append(span)
    return out
