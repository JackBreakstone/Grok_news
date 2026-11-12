"""SKILL #1: the source router plans a trip. It does not fetch."""

from news_agent.seed import load_catalog
from news_agent.skills.source_router import build_route, sources_in_route_order, validate_route


def _vdl():
    return build_route(
        {
            "target": {
                "person_name": "Урсула фон дер Ляйен",
                "country": "ЕС",
                "organ": "Европейская комиссия",
                "position": "Председатель Европейской комиссии",
                "rank_hint": 1,
            },
            "topic_hint": "Т-3.4",
            "material_type_hint": "any",
            "time_window": {"since": "2026-11-03T00:00:00+03:00", "until": "2026-11-04T00:00:00+03:00"},
            "known_urls": [],
            "run_id": "2026-11-04-001",
        },
        load_catalog(),
    )


def test_von_der_leyen_route_is_official_first_and_valid():
    route = _vdl()
    assert route.get("status") != "INVALID_ROUTE"
    assert route["trace"]["scope"] == "EU"
    assert route["trace"]["person_in_registry"] is True
    assert route["trace"]["languages"] == ["en", "de", "fr"]
    assert route["trace"]["special_cases_applied"] == []
    assert "von der Leyen" in route["trace"]["query_forms"]["en"]
    steps = route["route"]
    assert steps
    press = next(step for step in steps if step["name"] == "Европейская комиссия — Press corner")
    account = next(step for step in steps if step["url"] == "https://x.com/vonderleyen")
    consilium = next(step for step in steps if "consilium.europa.eu" in step["url"])
    politico = next(step for step in steps if "politico.eu" in step["url"])
    euronews = next(step for step in steps if "euronews.com" in step["url"])
    assert press["method"] == "rss" and press["priority"] == 1 and press["expected_type"] == "Б"
    assert press["fallback"] == ["scrape", "google_news_site"]
    assert press["step"] < account["step"]
    assert account["method"] == "x_user_timeline" and account["expected_type"] == "A"
    assert account["fallback"] == ["x_search", "google_news_site"]
    assert consilium["method"] == "rss"
    assert politico["method"] == "rss" and politico["expected_type"] == "В"
    assert euronews["method"] == "rss"
    assert "when:1d" in press["google_news_url"]
    ids = [step["source_id"] for step in steps]
    assert len(ids) == len(set(ids))
    assert route["limits"]["per_domain_rps"] == 1
    names = " ".join(step["name"] for step in steps)
    assert "ТАСС" not in names and "РИА" not in names
    assert any("Россия" in item["reason"] or "Беларусь" in item["reason"] for item in route["excluded"])
    assert all(step["priority"] <= steps[index + 1]["priority"] for index, step in enumerate(steps[:-1]))


def test_known_url_is_not_routed_again():
    catalog = load_catalog()
    route = build_route(
        {
            "target": {"person_name": "Урсула фон дер Ляйен", "country": "ЕС"},
            "known_urls": ["https://ec.europa.eu/commission/presscorner/home/en"],
            "time_window": {"since": "2026-11-03T00:00:00+03:00", "until": "2026-11-04T00:00:00+03:00"},
        },
        catalog,
    )
    assert route.get("status") != "INVALID_ROUTE"
    assert all("presscorner/home" not in step["url"] for step in route["route"])
    assert any("уже собрано" in item["reason"] for item in route["excluded"])


def test_russia_has_no_route():
    route = build_route(
        {"target": {"person_name": "Сергей Лавров", "country": "Россия", "organ": "МИД России"}},
        load_catalog(),
    )
    assert route["route"] == []
    assert route["trace"]["scope"] == "out_of_scope"
    assert any("событие-триггер" in note for note in route["notes"])


def test_missing_person_still_gets_a_national_route():
    route = build_route(
        {
            "target": {
                "person_name": "Иван Петров",
                "country": "Польша",
                "position": "Министр обороны",
            }
        },
        load_catalog(),
    )
    assert route.get("status") != "INVALID_ROUTE"
    assert route["trace"]["person_in_registry"] is False
    assert "NO_PERSON_IN_REGISTRY" in route["notes"]
    assert any("ранг по типовой должности" in note for note in route["notes"])
    assert any(step["name"] == "Радослав Сикорский" for step in route["route"])
    assert route["trace"]["languages"][0] == "pl"
    assert "en" in route["trace"]["languages"]


def test_special_case_rank_is_traced():
    route = build_route(
        {"target": {"person_name": "Александр Сырский", "country": "Украина"}},
        load_catalog(),
    )
    assert route["trace"]["person_in_registry"] is True
    assert any("п.11" in item for item in route["trace"]["special_cases_applied"])
    assert route["trace"]["scope"] == "state"
    assert "uk" in route["trace"]["languages"] and "en" in route["trace"]["languages"]
    assert any("t.me" in step["url"] for step in route["route"])


def test_candidates_stay_out_until_the_flag():
    off = _vdl()
    assert all(step["name"] != "AFP" for step in off["route"])
    catalog = load_catalog(activate_candidates=True)
    on = build_route(
        {"target": {"person_name": "Дональд Туск", "country": "Польша", "position": "Премьер-министр"}},
        catalog,
    )
    assert any(step["name"] == "PAP" for step in on["route"])


def test_period_order_skips_russia_and_puts_priority_one_first():
    catalog = load_catalog()
    ordered = sources_in_route_order(catalog)
    assert ordered
    assert all(source.country != "Россия" for source in ordered)
    assert ordered[0].priority == 1
    assert ordered[-1].priority >= ordered[0].priority
    assert len(ordered) < len(catalog.sources)


def test_broken_route_is_invalid():
    errors = validate_route(
        {
            "route": [
                {
                    "step": 1,
                    "source_id": "s1",
                    "url": "https://example.com",
                    "method": "scrape",
                    "priority": 1,
                    "fallback": ["google_news_site"],
                }
            ],
            "excluded": [],
            "trace": {"scope": "EU", "languages": ["en"], "special_cases_applied": [], "person_in_registry": True},
            "limits": {},
        },
        ["s1", "s2"],
    )
    assert any("priority=1 не покрыт" in error for error in errors)
    assert any("robots" in error for error in errors)
    assert any("when:Nd" in error for error in errors)
    assert any("языков" in error for error in errors)
