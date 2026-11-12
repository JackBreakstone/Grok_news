"""SKILL #5: Event Clusterer and Glue Guard.

Decides which already-extracted fragments are one event, which pairs must not
be glued, and how to order the blocks. It does not extract quotes, translate,
or score reliability.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from datetime import datetime
from itertools import combinations

from news_agent.config import AppConfig
from news_agent.rules.who import norm_name

_TOKEN = re.compile(r"[^\W\d_]+", re.UNICODE)
_THREAD = re.compile(r"^(\d+)\s*/\s*(\d+)$")
_WEIGHTS = {
    "same_person": 1.0,
    "same_organ": 0.4,
    "same_venue_type": 0.6,
    "same_venue_name": 0.5,
    "time_delta_minutes": 0.8,
    "same_trigger": 0.7,
    "same_thread_marker": 1.0,
    "explicit_quote_link": 0.9,
    "shared_keywords": 0.3,
    "same_language": 0.1,
}


def cluster_fragments(request: dict, *, threshold: float | None = None) -> dict:
    """Cluster fragments. Hard blocks in section 6 are final."""
    base = threshold
    if base is None:
        base = request.get("cluster_threshold")
    if base is None:
        base = AppConfig().cluster_threshold
    base = float(base)
    fragments = [_prepare(raw) for raw in request.get("fragments") or []]
    by_id = {item["fragment_id"]: item for item in fragments}
    blocked: list[dict] = []
    scores: dict[tuple[str, str], tuple[float, list[str]]] = {}
    isolated_ids: list[str] = []

    for item in fragments:
        if item["precision"] == "unknown" or item["when"] is None:
            isolated_ids.append(item["fragment_id"])

    for left, right in combinations(fragments, 2):
        reason = _hard_block(left, right)
        if reason is not None:
            code, rule, explanation = reason
            blocked.append(
                {
                    "pair": _pair(left["fragment_id"], right["fragment_id"]),
                    "reason": code,
                    "rule": rule,
                    "explanation": explanation,
                }
            )
            continue
        if left["fragment_id"] in isolated_ids or right["fragment_id"] in isolated_ids:
            continue
        scored = _score(left, right)
        if scored is not None:
            scores[_pair(left["fragment_id"], right["fragment_id"])] = scored

    parents = {item["fragment_id"]: item["fragment_id"] for item in fragments if item["fragment_id"] not in isolated_ids}
    warnings: list[str] = []

    def find(item_id: str) -> str:
        while parents[item_id] != item_id:
            parents[item_id] = parents[parents[item_id]]
            item_id = parents[item_id]
        return item_id

    def size(item_id: str) -> int:
        root = find(item_id)
        return sum(1 for key in parents if find(key) == root)

    ordered_pairs = sorted(scores.items(), key=lambda item: (-item[1][0], item[0]))
    for pair, (score, _evidence) in ordered_pairs:
        left_id, right_id = pair
        if find(left_id) == find(right_id):
            continue
        needed = base
        if size(left_id) >= 4 or size(right_id) >= 4:
            needed = max(needed, 0.85)
        left, right = by_id[left_id], by_id[right_id]
        if (
            left["material"] == "A"
            and right["material"] == "A"
            and _explicit_link(left, right)
            and _same_trigger(left, right)
        ):
            needed = min(needed, 0.65)
        if score + 1e-9 < needed:
            continue
        parents[find(right_id)] = find(left_id)

    clusters: dict[str, list[dict]] = {}
    for item_id in parents:
        clusters.setdefault(find(item_id), []).append(by_id[item_id])

    events: list[dict] = []
    for members in clusters.values():
        only_paraphrase = members and all(item["material"] == "C" for item in members)
        if only_paraphrase and len(members) > 1:
            warnings.append(
                "CHAIN_OF_PARAPHRASES: " + ", ".join(item["fragment_id"] for item in members)
            )
            for item in members:
                events.append(_event([item], scores, base, marker="CHAIN_OF_PARAPHRASES"))
            continue
        if len(members) > 8:
            warnings.append(f"кластер больше 8 фрагментов: {', '.join(item['fragment_id'] for item in members)}")
        events.append(_event(members, scores, base))

    events = _unique_event_ids(events)
    events = _order_events(events)
    groups = _output_groups(events)
    _apply_headers(events, groups)
    isolated = [
        {
            "fragment_id": item_id,
            "reason": "DATE_UNKNOWN",
            "action": "single_block",
            "block_marker": "ДАТА ВЫСКАЗЫВАНИЯ НЕ УСТАНОВЛЕНА",
        }
        for item_id in isolated_ids
    ]
    output_order = [{"event_id": event["event_id"], "blocks": list(event["fragment_ids"])} for event in events]
    for item in isolated:
        output_order.append({"event_id": f"isolated-{item['fragment_id']}", "blocks": [item["fragment_id"]]})

    payload = {
        "events": events,
        "blocked_pairs": blocked,
        "isolated_fragments": isolated,
        "output_order": output_order,
        "output_groups": groups,
        "trace": {
            "clustering_threshold": base,
            "rules_applied": ["O-2.4", "O-5.1", "O-5.3", "O-6.6", "O-6.7"],
            "warnings": warnings,
        },
    }
    violations = _validate(payload)
    if violations:
        payload["status"] = "INVALID_CLUSTERING"
        payload["violations"] = violations
    return payload


def _prepare(raw: dict) -> dict:
    person = raw.get("person") or {}
    source = raw.get("source") or {}
    trigger = raw.get("trigger_event") or None
    venue_type = (raw.get("venue_type") or _infer_venue(raw.get("venue") or "")).strip()
    venue_name = (raw.get("venue_name") or raw.get("venue") or "").strip()
    precision = (raw.get("date_precision") or "minute").strip()
    when = _parse_time(raw.get("statement_time_utc3"))
    if precision == "unknown":
        when = None
    material = _material(raw.get("material_type"))
    return {
        "fragment_id": str(raw.get("fragment_id") or ""),
        "name": (person.get("name") or "").strip(),
        "name_norm": norm_name(person.get("name")),
        "rank": int(person.get("rank") or 3),
        "organ": (person.get("organ") or "").strip(),
        "organ_norm": norm_name(person.get("organ")),
        "position": (person.get("position") or "").strip(),
        "position_norm": norm_name(person.get("position")),
        "material": material,
        "source_id": source.get("source_id") or "",
        "source_type": (source.get("source_type") or "").strip(),
        "url": source.get("url") or "",
        "priority": int(source.get("source_priority") or 3),
        "when": when,
        "precision": precision,
        "venue_type": venue_type,
        "venue_name": venue_name,
        "venue_norm": norm_name(venue_name),
        "occasion": (raw.get("occasion") or "").strip(),
        "trigger": trigger if isinstance(trigger, dict) else None,
        "place": (raw.get("place") or "").strip(),
        "text": raw.get("text") or "",
        "lang": (raw.get("lang") or "").strip().lower(),
        "thread": _thread(raw.get("thread_marker")),
        "quoted_ids": list(raw.get("quoted_fragment_ids") or []),
        "refs": int(raw.get("ref_count") or 1),
    }


def _event(members: list[dict], scores: dict, threshold: float, marker: str = "") -> dict:
    ordered = sorted(members, key=_fragment_sort)
    primary = min(ordered, key=lambda item: (_hierarchy(item), -_tokens(item["text"]), item["fragment_id"]))
    evidence, confidence = _cluster_stats(ordered, scores)
    event_type = primary["venue_type"] or "statement"
    date = _date(primary["when"])
    earliest = min((item["when"] for item in ordered if item["when"]), default=None)
    trigger = next((item["trigger"] for item in ordered if item["trigger"]), None)
    speakers = []
    for item in ordered:
        speaker = _speaker_id(item["name"])
        if speaker and speaker not in speakers:
            speakers.append(speaker)
    event = {
        "event_id": _event_id(primary),
        "event_type": event_type,
        "name": _event_name(primary),
        "date_utc3": date,
        "time_utc3": earliest.isoformat() if earliest else "",
        "place": next((item["place"] for item in ordered if item["place"]), ""),
        "trigger_event": (trigger or {}).get("name") or "",
        "fragment_ids": [item["fragment_id"] for item in ordered],
        "speaker_ids": speakers,
        "primary_source_fragment": primary["fragment_id"],
        "person_rank": min(item["rank"] for item in ordered),
        "cluster_confidence": round(confidence, 2) if ordered else 0,
        "cluster_evidence": evidence,
        "grouping_header": {"required": False},
        "threshold_used": threshold,
    }
    if marker:
        event["block_marker"] = marker
    return event


def _output_groups(events: list[dict]) -> list[dict]:
    """Same occasion, different speakers: one header, separate blocks."""
    buckets: dict[str, list[dict]] = {}
    order: list[str] = []
    for event in events:
        key = _group_key(event)
        if key not in buckets:
            order.append(key)
            buckets[key] = []
        buckets[key].append(event)
    groups = []
    for key in order:
        members = buckets[key]
        speakers = []
        for event in members:
            for speaker in event["speaker_ids"]:
                if speaker not in speakers:
                    speakers.append(speaker)
        required = len(speakers) > 1
        text = _header_text(members) if required else ""
        groups.append(
            {
                "header": {"required": required, "text": text},
                "event_ids": [event["event_id"] for event in members],
            }
        )
    return groups


def _apply_headers(events: list[dict], groups: list[dict]) -> None:
    by_id = {event["event_id"]: event for event in events}
    for group in groups:
        ids = group["event_ids"]
        for index, event_id in enumerate(ids):
            event = by_id.get(event_id)
            if event is None:
                continue
            if group["header"]["required"] and index == 0:
                event["grouping_header"] = {"required": True, "text": group["header"]["text"]}
            else:
                event["grouping_header"] = {"required": False}


def _header_text(events: list[dict]) -> str:
    lead = events[0]
    moment = _parse_time(lead.get("time_utc3"))
    stamp = moment.strftime("%H:%M, %d.%m.%Y") if moment else lead.get("date_utc3") or ""
    names = []
    for event in events:
        for speaker in event["speaker_ids"]:
            if speaker not in names:
                names.append(speaker)
    who = " и ".join(names)
    title = lead.get("name") or "Событие"
    return f"Событие: {title}, {stamp} — выступили {who}"


def _group_key(event: dict) -> str:
    if event.get("block_marker") == "CHAIN_OF_PARAPHRASES":
        return "para:" + event["event_id"]
    return "|".join(
        [
            event.get("date_utc3") or "",
            norm_name(event.get("event_type")),
            norm_name(event.get("name")),
            norm_name(event.get("trigger_event") or "") or "none",
            norm_name(event.get("place") or ""),
        ]
    )


def _hard_block(left: dict, right: dict) -> tuple[str, str, str] | None:
    if left["precision"] == "unknown" or right["precision"] == "unknown" or left["when"] is None or right["when"] is None:
        return None
    if _date(left["when"]) != _date(right["when"]):
        return (
            "different_days",
            "O-6.7",
            f"разные даты высказываний: {_date(left['when'])} и {_date(right['when'])}",
        )
    if {left["material"], right["material"]} == {"A", "B"}:
        return ("organ_vs_person", "O-2.2", "текст органа и речь лица не склеиваются")
    if left["name_norm"] and right["name_norm"] and left["name_norm"] != right["name_norm"]:
        return (
            "different_persons",
            "O-2.4 / O-5.3",
            "разные спикеры — блоки не склеиваются, но группируются под общим заголовком",
        )
    if left["position_norm"] and right["position_norm"] and left["position_norm"] != right["position_norm"]:
        return ("different_role", "O-6.7", "разные роли одного лица в один день")
    thread = _thread_block(left, right)
    if thread is not None:
        return thread
    if _venues_differ(left, right):
        return ("different_venue", "O-6.7", "разные мероприятия одного лица")
    if _triggers_differ(left, right):
        return ("different_trigger", "O-6.7", "разные события-триггеры")
    if _minutes(left, right) > 12 * 60 and not _series_ok(left, right):
        return ("significant_gap", "O-6.7", "промежуток больше 12 часов, это не серия постов")
    if _lang_block(left, right):
        return ("lang_mismatch_no_primary", "O-6.7", "разные языки без первоисточника и без общего текста")
    return None


def _thread_block(left: dict, right: dict) -> tuple[str, str, str] | None:
    if left["thread"] is None and right["thread"] is None:
        return None
    if left["thread"] is None or right["thread"] is None:
        return ("thread_broken", "O-6.6", "маркер серии есть только у одного фрагмента")
    if not _series_ok(left, right):
        return ("thread_broken", "O-6.6", "серия постов разорвана: номер, день или площадка не совпали")
    return None


def _series_ok(left: dict, right: dict) -> bool:
    if left["venue_type"] != "post" or right["venue_type"] != "post":
        return False
    if left["thread"] is None or right["thread"] is None:
        return False
    if left["thread"][1] != right["thread"][1]:
        return False
    if abs(left["thread"][0] - right["thread"][0]) != 1:
        return False
    if _date(left["when"]) != _date(right["when"]):
        return False
    return bool(left["name_norm"]) and left["name_norm"] == right["name_norm"]


def _venues_differ(left: dict, right: dict) -> bool:
    type_differs = bool(left["venue_type"] and right["venue_type"] and left["venue_type"] != right["venue_type"])
    name_differs = bool(left["venue_norm"] and right["venue_norm"] and left["venue_norm"] != right["venue_norm"])
    if left["venue_type"] == "interview" and right["venue_type"] == "interview" and name_differs:
        return True
    return type_differs and name_differs


def _triggers_differ(left: dict, right: dict) -> bool:
    if not left["trigger"] or not right["trigger"]:
        return False
    left_name = norm_name(left["trigger"].get("name"))
    right_name = norm_name(right["trigger"].get("name"))
    left_date = str(left["trigger"].get("date") or "")
    right_date = str(right["trigger"].get("date") or "")
    return left_name != right_name or left_date != right_date


def _lang_block(left: dict, right: dict) -> bool:
    if not left["lang"] or not right["lang"] or left["lang"] == right["lang"]:
        return False
    if _hierarchy(left) <= 4 or _hierarchy(right) <= 4:
        return False
    return _cosine(left["text"], right["text"]) < 0.5


def _score(left: dict, right: dict) -> tuple[float, list[str]] | None:
    values: dict[str, float] = {}
    if left["name_norm"] and right["name_norm"]:
        values["same_person"] = 1.0 if left["name_norm"] == right["name_norm"] else 0.0
    if left["organ_norm"] and right["organ_norm"]:
        values["same_organ"] = 1.0 if left["organ_norm"] == right["organ_norm"] else 0.0
    if left["venue_type"] and right["venue_type"]:
        values["same_venue_type"] = 1.0 if left["venue_type"] == right["venue_type"] else 0.0
    if left["venue_norm"] and right["venue_norm"]:
        values["same_venue_name"] = 1.0 if left["venue_norm"] == right["venue_norm"] else 0.0
    if left["when"] and right["when"]:
        values["time_delta_minutes"] = _time_value(_minutes(left, right))
    if left["trigger"] and right["trigger"]:
        values["same_trigger"] = 1.0 if _same_trigger(left, right) else 0.0
    if left["thread"] or right["thread"]:
        values["same_thread_marker"] = 1.0 if _series_ok(left, right) else 0.0
    if left["quoted_ids"] or right["quoted_ids"] or _explicit_link(left, right):
        values["explicit_quote_link"] = 1.0 if _explicit_link(left, right) else 0.0
    cosine = _cosine(left["text"], right["text"])
    values["shared_keywords"] = 1.0 if cosine >= 0.5 else 0.0
    if left["lang"] and right["lang"]:
        values["same_language"] = 1.0 if left["lang"] == right["lang"] else 0.0
    if not values:
        return None
    weight = sum(_WEIGHTS[key] for key in values)
    score = sum(_WEIGHTS[key] * values[key] for key in values) / weight
    evidence = [key.replace("_", " ") for key, value in values.items() if value >= 0.7]
    return score, evidence


def _cluster_stats(members: list[dict], scores: dict) -> tuple[list[str], float]:
    if len(members) < 2:
        return ["single fragment"], 1.0
    found = []
    confidences = []
    for left, right in combinations(members, 2):
        packed = scores.get(_pair(left["fragment_id"], right["fragment_id"]))
        if packed is None:
            continue
        score, evidence = packed
        confidences.append(score)
        for item in evidence:
            if item not in found:
                found.append(item)
    if not confidences:
        return found, 1.0
    return found, min(confidences)


def _time_value(minutes: float) -> float:
    if minutes <= 20:
        return 1.0
    if minutes <= 60:
        return 0.7
    if minutes <= 180:
        return 0.4
    if minutes <= 12 * 60:
        return 0.15
    return 0.0


def _minutes(left: dict, right: dict) -> float:
    if left["when"] is None or right["when"] is None:
        return 10**9
    return abs((left["when"] - right["when"]).total_seconds()) / 60


def _same_trigger(left: dict, right: dict) -> bool:
    if not left["trigger"] or not right["trigger"]:
        return False
    return not _triggers_differ(left, right)


def _explicit_link(left: dict, right: dict) -> bool:
    if right["fragment_id"] in left["quoted_ids"] or left["fragment_id"] in right["quoted_ids"]:
        return True
    blob = f"{left['text']} {right['text']}"
    return bool(left["url"] and left["url"] in right["text"]) or bool(right["url"] and right["url"] in blob and right["url"] in left["text"])


def _cosine(left: str, right: str) -> float:
    a = Counter(token for token in _TOKEN.findall(left.lower()) if len(token) >= 4)
    b = Counter(token for token in _TOKEN.findall(right.lower()) if len(token) >= 4)
    if not a or not b:
        return 0.0
    dot = sum(a[token] * b[token] for token in a.keys() & b.keys())
    norm_a = math.sqrt(sum(value * value for value in a.values()))
    norm_b = math.sqrt(sum(value * value for value in b.values()))
    if not norm_a or not norm_b:
        return 0.0
    return dot / (norm_a * norm_b)


def _hierarchy(fragment: dict) -> int:
    kind = fragment["source_type"].lower()
    if "transcript" in kind or "стенограм" in kind:
        return 1
    if "video" in kind or "youtube" in kind:
        return 2
    if "social" in kind or "telegram" in kind or kind in {"official_post", "x"}:
        return 3
    if "official_site" in kind or "organ" in kind or "пресс" in kind:
        return 4
    if fragment["material"] == "C":
        return 6
    return 5


def _tokens(text: str) -> int:
    return sum(1 for token in _TOKEN.findall(text) if len(token) >= 4)


def _event_id(fragment: dict) -> str:
    trigger = norm_name((fragment["trigger"] or {}).get("name")) or "none"
    raw = "|".join(
        [
            fragment["name_norm"],
            fragment["venue_type"],
            fragment["venue_norm"],
            _date(fragment["when"]) or "none",
            trigger,
        ]
    )
    return "ev-" + hashlib.sha1(raw.encode()).hexdigest()[:12]


def _event_name(fragment: dict) -> str:
    if fragment["occasion"]:
        venue = fragment["venue_name"] or fragment["venue_type"] or "событие"
        if fragment["occasion"].lower() in venue.lower():
            return venue
        return f"{venue}: {fragment['occasion']}"
    return fragment["venue_name"] or fragment["venue_type"] or "Событие"


def _speaker_id(name: str) -> str:
    parts = [part for part in name.split() if part]
    if not parts:
        return ""
    lowered = [part.lower() for part in parts]
    if "фон" in lowered:
        return " ".join(parts[lowered.index("фон") :])
    if len(parts) >= 2 and lowered[-2] in {"ван", "де", "дю"}:
        return " ".join(parts[-2:])
    return parts[-1]


def _fragment_sort(fragment: dict) -> tuple:
    stamp = fragment["when"].timestamp() if fragment["when"] else 0
    return (fragment["rank"], -fragment["refs"], stamp, fragment["fragment_id"])


def _unique_event_ids(events: list[dict]) -> list[dict]:
    """The hash ignores the clock. A hard-blocked second block on the same day gets a stable suffix."""
    ordered = sorted(events, key=lambda event: (event["event_id"], event["primary_source_fragment"]))
    seen: set[str] = set()
    for event in ordered:
        base = event["event_id"]
        if base in seen:
            event["event_id"] = f"{base}-{event['primary_source_fragment']}"
        seen.add(event["event_id"])
    return events


def _order_events(events: list[dict]) -> list[dict]:
    def key(event: dict) -> tuple:
        moment = _parse_time(event.get("time_utc3"))
        stamp = moment.timestamp() if moment else 0
        return (event.get("person_rank", 3), -len(event["fragment_ids"]), stamp, event["event_id"])

    return sorted(events, key=key)


def _validate(payload: dict) -> list[str]:
    errors: list[str] = []
    seen_pairs = set()
    clusters: dict[str, set[str]] = {}
    for event in payload["events"]:
        ids = set(event["fragment_ids"])
        clusters[event["event_id"]] = ids
        if not event.get("primary_source_fragment"):
            errors.append(f"{event['event_id']}: нет primary_source_fragment")
        if event.get("block_marker") != "CHAIN_OF_PARAPHRASES" and not ids:
            errors.append(f"{event['event_id']}: пустой кластер")
    owner = {}
    for event_id, ids in clusters.items():
        for fragment_id in ids:
            if fragment_id in owner:
                errors.append(f"{fragment_id} в двух кластерах")
            owner[fragment_id] = event_id
    for item in payload["blocked_pairs"]:
        pair = tuple(item["pair"])
        if pair in seen_pairs:
            errors.append(f"повтор blocked pair {pair}")
        seen_pairs.add(pair)
        homes = {owner.get(pair[0]), owner.get(pair[1])}
        if None not in homes and len(homes) == 1:
            errors.append(f"запрещённая пара {pair[0]}/{pair[1]} в одном кластере")
    isolated = {item["fragment_id"] for item in payload["isolated_fragments"]}
    if isolated & set(owner):
        errors.append("изолированный фрагмент попал в кластер")
    covered = []
    for row in payload["output_order"]:
        covered.extend(row["blocks"])
    if len(covered) != len(set(covered)):
        errors.append("fragment_id повторяется в output_order")
    expected = set(owner) | isolated
    if set(covered) != expected:
        errors.append("output_order не покрывает фрагменты")
    group_speakers: dict[str, int] = {}
    lead: dict[str, str] = {}
    for group in payload["output_groups"]:
        speakers = []
        for event_id in group["event_ids"]:
            event = next(item for item in payload["events"] if item["event_id"] == event_id)
            for speaker in event["speaker_ids"]:
                if speaker not in speakers:
                    speakers.append(speaker)
        for index, event_id in enumerate(group["event_ids"]):
            group_speakers[event_id] = len(speakers)
            if index == 0:
                lead[event_id] = event_id
    for event in payload["events"]:
        required = event["grouping_header"]["required"]
        multi = group_speakers.get(event["event_id"], 1) > 1 and lead.get(event["event_id"]) == event["event_id"]
        if multi and not required:
            errors.append(f"{event['event_id']}: нужен общий заголовок")
        if not multi and required:
            errors.append(f"{event['event_id']}: лишний общий заголовок")
    return errors


def _material(value: str | None) -> str:
    token = (value or "A").strip().upper()
    if token in {"B", "Б"}:
        return "B"
    if token in {"C", "В", "V"}:
        return "C"
    return "A"


def _infer_venue(venue: str) -> str:
    text = norm_name(venue)
    table = (
        ("пресс конферен", "press_conference"),
        ("брифинг", "briefing"),
        ("интерв", "interview"),
        ("парламент", "parliamentary"),
        ("коммюнике", "communique"),
        ("пост", "post"),
        ("речь", "speech"),
        ("выступ", "speech"),
    )
    for needle, kind in table:
        if needle in text:
            return kind
    return "statement"


def _thread(value) -> tuple[int, int] | None:
    if value is None:
        return None
    match = _THREAD.match(str(value).strip())
    if match is None:
        return None
    return int(match.group(1)), int(match.group(2))


def _parse_time(value) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _date(moment: datetime | None) -> str:
    if moment is None:
        return ""
    return moment.date().isoformat()


def _pair(left: str, right: str) -> tuple[str, str]:
    return tuple(sorted((left, right)))
