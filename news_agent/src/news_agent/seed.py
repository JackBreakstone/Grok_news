from __future__ import annotations

import json
from pathlib import Path

from news_agent.models import Catalog, PersonRecord, SourceRecord, SpecialCase, TypicalPosition
from news_agent.rules.who import SPECIAL_RANK_1, norm_name

EXTRA_PERSONS = [
    PersonRecord(
        id=10001,
        ext_number=10001,
        country_org="Украина",
        position="Бывший главнокомандующий ВСУ",
        military_rank="",
        full_name="Александр Сырский",
        gender="муж.",
        rank=1,
        data_status="Особые случаи, п.11",
        special_rank=1,
        from_directory=True,
    ),
    PersonRecord(
        id=10002,
        ext_number=10002,
        country_org="Украина",
        position="Посол Украины в Великобритании",
        military_rank="",
        full_name="Валерий Залужный",
        gender="муж.",
        rank=1,
        data_status="Особые случаи, п.11",
        special_rank=1,
        from_directory=True,
    ),
]


def _load(name: str):
    path = Path(__file__).resolve().parent / "data" / name
    return json.loads(path.read_text(encoding="utf-8"))


def load_catalog(activate_candidates: bool = False) -> Catalog:
    raw_sources = _load("sources.json")
    sources: list[SourceRecord] = []
    next_id = 1
    for row in raw_sources["active"]:
        sources.append(SourceRecord(id=next_id, **row))
        next_id += 1
    for row in raw_sources["candidates"]:
        sources.append(SourceRecord(id=next_id, **row))
        next_id += 1
    persons = []
    for row in _load("persons.json"):
        person = PersonRecord(id=row.get("ext_number"), from_directory=True, **row)
        if norm_name(person.full_name) in SPECIAL_RANK_1:
            person.special_rank = 1
        persons.append(person)
    known = {norm_name(person.full_name) for person in persons}
    for extra in EXTRA_PERSONS:
        if norm_name(extra.full_name) not in known:
            persons.append(extra)
    typical = [TypicalPosition(**row) for row in _load("typical_positions.json")]
    specials = [
        SpecialCase(ext_number=row.get("ext_number", ""), case=row.get("case", ""), decision=row.get("decision", ""))
        for row in _load("special_cases.json")
    ]
    return Catalog(
        sources=sources,
        persons=persons,
        typical=typical,
        specials=specials,
        activate_candidates=activate_candidates,
    )
