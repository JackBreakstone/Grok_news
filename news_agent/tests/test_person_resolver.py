"""SKILL #3: rank comes from the directory and the special cases."""

from news_agent.models import Catalog, PersonRecord
from news_agent.skills.person_resolver import resolve_person


def _target(name, country, position, **extra):
    target = {"kind": "person", "name": name, "country_or_organ": country, "position_claimed": position}
    target.update(extra)
    return target


def test_directory_person_stays_in_the_main_review():
    result = resolve_person(
        {
            "target": _target("Урсула фон дер Ляйен", "ЕС", "Председатель Европейской комиссии"),
            "context": {"topic_relevant": True, "source_priority": 1},
        }
    )
    resolved = result["resolved"]
    assert resolved["status"] == "IN_SCOPE"
    assert resolved["output_section"] == "main"
    assert resolved["rank"] == 1
    assert resolved["rank_source"] == "registry"
    assert resolved["scope"] == "EU"
    assert resolved["registry_match"]["person"] == "Урсула фон дер Ляйен"
    assert "СПРАВОЧНИК: СВЕРЕНО 29.09.2026" in resolved["notes"]
    assert resolved["position_changed"] is False
    assert result.get("status") != "INVALID_RESOLUTION"


def test_missing_chancellor_is_added_by_the_typical_office():
    result = resolve_person(
        {"target": _target("Олаф Шольц", "Германия", "Федеральный канцлер"), "context": {"topic_relevant": None}}
    )
    resolved = result["resolved"]
    assert resolved["status"] == "IN_SCOPE"
    assert resolved["rank"] == 1
    assert resolved["rank_source"] == "typical_position"
    assert resolved["scope"] == "STATE_EUROPE"
    assert resolved["registry_match"] is None
    assert "НЕТ В СПРАВОЧНИКЕ" in resolved["notes"]
    assert "ПРОВЕРИТЬ ТЕМУ" in resolved["notes"]
    assert resolved["suggestions"][0]["proposed_rank"] == 1
    assert result["trace"]["match_method"] == "typical_position"


def test_russia_ally_and_mayor_do_not_enter_the_main_review():
    lavrov = resolve_person({"target": _target("Сергей Лавров", "Россия", "Министр иностранных дел")})["resolved"]
    assert lavrov["status"] == "DROP"
    assert lavrov["scope"] == "RU_BY"
    assert lavrov["suggestions"] == []
    assert lavrov["rank"] is None

    carlson = resolve_person(
        {"target": _target("Такер Карлсон", "США", "комментатор"), "context": {"topic_relevant": None}}
    )["resolved"]
    assert carlson["status"] == "ADDITIONAL_CONTEXT"
    assert carlson["additional_reason"] == "б"
    assert carlson["rank"] is None

    mayor = resolve_person(
        {
            "target": _target("Анн Идальго", "Франция", "мэр Парижа"),
            "context": {"topic_relevant": True, "source_priority": 1},
        }
    )["resolved"]
    assert mayor["output_section"] == "additional_context"
    assert mayor["additional_reason"] == "в"
    silent = resolve_person(
        {"target": _target("Анн Идальго", "Франция", "мэр Парижа"), "context": {"topic_relevant": False}}
    )["resolved"]
    assert silent["status"] == "DROP"


def test_special_cases_override_the_directory_rank():
    syrsky = resolve_person(
        {"target": _target("Александр Сырский", "Украина", "бывший главком ВСУ"), "context": {"topic_relevant": False}}
    )["resolved"]
    assert syrsky["status"] == "IN_SCOPE"
    assert syrsky["rank"] == 1
    assert syrsky["rank_source"] == "special_case"
    assert syrsky["scope"] == "STATE_NON_EU_EUROPE"
    assert any("СЫРСКИЙ" in note for note in syrsky["notes"])

    fedorov = resolve_person({"target": _target("Михаил Федоров", "Украина", ""), "context": {"topic_relevant": False}})["resolved"]
    assert fedorov["rank"] == 1
    assert fedorov["status"] == "IN_SCOPE"
    assert "БЫВШИЙ" in fedorov["notes"]

    zaluzhny = resolve_person(
        {"target": _target("Валерий Залужный", "Украина", "Посол Украины в Великобритании"), "context": {"topic_relevant": True}}
    )["resolved"]
    assert zaluzhny["rank"] == 1
    assert "ПОСОЛ" not in zaluzhny["notes"]

    bih = resolve_person(
        {
            "target": _target("Новый член", "Босния и Герцеговина", "член Президиума Боснии и Герцеговины"),
            "context": {"topic_relevant": True},
        }
    )["resolved"]
    assert bih["rank"] == 3
    assert bih["rank_source"] == "special_case"
    assert bih["status"] == "IN_SCOPE"


def test_acting_ambassador_organ_and_ambiguous_name():
    acting = resolve_person(
        {
            "target": _target("Новый премьер", "Румыния", "и.о. премьер-министра"),
            "context": {"topic_relevant": True},
        }
    )["resolved"]
    assert acting["rank"] == 1
    assert "И.О." in acting["notes"]
    assert "НЕТ В СПРАВОЧНИКЕ" in acting["notes"]

    envoy = resolve_person(
        {"target": _target("Новый посол", "Польша", "посол Польши"), "context": {"topic_relevant": False}}
    )["resolved"]
    assert envoy["status"] == "DROP"

    organ = resolve_person(
        {"target": {"kind": "organ", "name": "Европейская комиссия", "country_or_organ": "ЕС"}}
    )["resolved"]
    assert organ["rank"] == 1
    assert organ["organ_mapping"] == "institution"
    assert "АВТОР — ОРГАН" in organ["notes"]
    assert organ["output_section"] == "main"

    book = Catalog(
        sources=[],
        persons=[
            PersonRecord(full_name="Иван Петров", country_org="Польша", position="Министр", rank=3),
            PersonRecord(full_name="Пётр Петров", country_org="Чехия", position="Министр", rank=3),
        ],
        typical=[],
        specials=[],
    )
    ambiguous = resolve_person({"target": _target("Петров", "Польша", "Министр")}, book)
    assert ambiguous["resolved"]["status"] == "AMBIGUOUS"
    assert len(ambiguous["candidates"]) == 2
