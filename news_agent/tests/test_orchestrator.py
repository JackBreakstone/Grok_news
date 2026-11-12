"""The orchestrator calls the five skills and does not invent a quote."""

from news_agent.skills.orchestrator import run_pipeline

_WINDOW = {"since": "2026-11-03T00:00:00+03:00", "until": "2026-11-04T23:59:00+03:00"}
_PAD = " The European Council discussed military aid, sanctions and the next support package for Ukraine. " * 3


def _run(targets, materials=None, mode="full"):
    return run_pipeline(
        {
            "run": {"run_id": "t-1", "time_window": _WINDOW, "mode": mode},
            "targets": targets,
            "topics": {"main": "Т-3.4", "topic_relevant": True},
            "materials": materials or [],
        }
    )


def _leyen():
    return {
        "kind": "person",
        "name": "Урсула фон дер Ляйен",
        "aliases": ["von der Leyen", "Ursula von der Leyen"],
        "country_or_organ": "ЕС",
        "position_claimed": "Председатель Европейской комиссии",
    }


def _article():
    return {
        "target_name": "Урсула фон дер Ляйен",
        "source": {
            "source_id": "politico_eu",
            "url": "https://www.politico.eu/story",
            "source_priority": 1,
            "source_type": "media",
            "publisher": "Politico Europe",
            "access_status": "full",
            "language_hint": "en",
        },
        "raw": {"text": _PAD + ' von der Leyen said: "Europe will keep its word to Ukraine." '},
        "event_hint": {"venue_type": "press_conference", "occasion": "по итогам Совета ЕС"},
        "time_hint": {"statement_time_utc3": "2026-11-04T14:00:00+03:00", "date_precision": "hour"},
    }


def test_verified_quote_is_kept_and_russia_stops():
    result = _run(
        [
            _leyen(),
            {"kind": "person", "name": "Сергей Лавров", "country_or_organ": "Россия", "position_claimed": "Министр иностранных дел"},
        ],
        [_article()],
    )
    assert "Europe will keep its word to Ukraine." in result["markdown"]
    assert "Лавров" not in result["markdown"]
    assert any(item["stop"] == "RU_BY" for item in result["logs"])
    assert "«Europe will keep its word to Ukraine.»" in result["markdown"]
    assert result["checklist"]["no_failed_quote_in_main"] is True
    assert result["checklist"]["service_attached"] is True
    assert result["service"]["rule_matrix"]


def test_empty_period_and_dry_run_do_not_invent_text():
    empty = _run([_leyen()])
    assert "не обнаружено" in empty["markdown"]
    assert "Europe will keep" not in empty["markdown"]
    dry = _run([_leyen()], [_article()], mode="dry_run")
    assert "Europe will keep" not in dry["markdown"]
    assert any(item["stop"] == "dry_run" for item in dry["logs"])
    assert dry["logs"][0]["skills"] == ["source_router", "query_builder"]


def test_failed_proposal_goes_to_review_and_not_into_the_body():
    material = _article()
    material["proposed_spans"] = [{"target": "Урсула фон дер Ляйен", "text": "Europe will send a fleet to the moon next Tuesday morning."}]
    result = _run([_leyen()], [material])
    assert "fleet to the moon" not in result["markdown"]
    assert "РУЧНОЕ РЕВЬЮ" in result["markdown"]
    assert result["service"]["review_queue"]
    assert result["checklist"]["review_marked"] is True


def test_ally_stays_in_additional_context():
    text = _PAD + ' Tucker Carlson said: "America should look at the Ukraine talks again." '
    result = _run(
        [{"kind": "person", "name": "Такер Карлсон", "aliases": ["Tucker Carlson"], "country_or_organ": "США", "position_claimed": "комментатор"}],
        [
            {
                "target_name": "Такер Карлсон",
                "source": {
                    "source_id": "fox",
                    "url": "https://www.foxnews.com/story",
                    "source_priority": 1,
                    "source_type": "media",
                    "publisher": "Fox News",
                    "access_status": "full",
                    "language_hint": "en",
                },
                "raw": {"text": text},
                "event_hint": {"venue_type": "interview", "occasion": "интервью"},
                "time_hint": {"statement_time_utc3": "2026-11-04T18:00:00+03:00", "date_precision": "hour"},
            }
        ],
    )
    assert "Дополнительный контекст" in result["markdown"]
    assert "## Главное за период" not in result["markdown"]
    assert "America should look at the Ukraine talks again." in result["markdown"]
