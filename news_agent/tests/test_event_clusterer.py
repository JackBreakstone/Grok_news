"""SKILL #5: glue what is one event, refuse what O-6.7 forbids."""

from news_agent.skills.event_clusterer import cluster_fragments


def _fragment(fragment_id, name, **extra):
    base = {
        "fragment_id": fragment_id,
        "person": {"name": name, "rank": 1, "position": "Председатель Европейской комиссии"},
        "material_type": "A",
        "source": {
            "source_id": "vdl_x",
            "url": f"https://example.com/{fragment_id}",
            "source_priority": 1,
            "source_type": "official_social",
            "publisher": "X",
        },
        "statement_time_utc3": "2026-11-04T14:05:00+03:00",
        "date_precision": "minute",
        "venue": "пресс-конференция",
        "venue_type": "press_conference",
        "occasion": "по итогам Совета ЕС",
        "trigger_event": {"name": "Заседание Совета ЕС по Украине", "date": "2026-11-04"},
        "place": "Брюссель",
        "thread_marker": None,
        "text": "The Council decision today is a signal of support.",
        "lang": "en",
    }
    base.update(extra)
    return base


def _council():
    return cluster_fragments(
        {
            "fragments": [
                _fragment("f-001", "Урсула фон дер Ляйен"),
                _fragment(
                    "f-002",
                    "Урсула фон дер Ляйен",
                    source={
                        "source_id": "euronews",
                        "url": "https://www.euronews.com/story",
                        "source_priority": 1,
                        "source_type": "media",
                        "publisher": "Euronews",
                    },
                    statement_time_utc3="2026-11-04T14:20:00+03:00",
                    text="We will continue to support Ukraine as long as it takes.",
                ),
                _fragment(
                    "f-003",
                    "Урсула фон дер Ляйен",
                    statement_time_utc3="2026-11-05T09:00:00+03:00",
                    venue="X (пост)",
                    venue_type="post",
                    occasion="о встрече с премьером Молдовы",
                    trigger_event=None,
                    place=None,
                    text="Good meeting with the prime minister of Moldova today.",
                ),
                _fragment(
                    "f-004",
                    "Кая Каллас",
                    person={
                        "name": "Кая Каллас",
                        "rank": 1,
                        "position": "Верховный представитель ЕС",
                    },
                    source={
                        "source_id": "eeas",
                        "url": "https://www.eeas.europa.eu/story",
                        "source_priority": 1,
                        "source_type": "official_site",
                        "publisher": "EEAS",
                    },
                    statement_time_utc3="2026-11-04T14:25:00+03:00",
                    text="The European Union remains united on this decision.",
                ),
            ]
        }
    )


def _reasons(result):
    return {(tuple(item["pair"]), item["reason"]) for item in result["blocked_pairs"]}


def test_council_example_glues_one_speech_and_keeps_the_next_day_apart():
    result = _council()
    assert result.get("status") != "INVALID_CLUSTERING"
    events = {tuple(event["fragment_ids"]): event for event in result["events"]}
    council = events[("f-001", "f-002")]
    assert council["primary_source_fragment"] == "f-001"
    assert council["cluster_confidence"] >= 0.72
    assert council["grouping_header"]["required"] is True
    assert "фон дер Ляйен" in council["grouping_header"]["text"]
    assert "Каллас" in council["grouping_header"]["text"]
    kallas = next(event for event in result["events"] if event["fragment_ids"] == ["f-004"])
    assert kallas["grouping_header"]["required"] is False
    moldova = next(event for event in result["events"] if event["fragment_ids"] == ["f-003"])
    assert moldova["date_utc3"] == "2026-11-05"
    assert moldova["grouping_header"]["required"] is False
    reasons = _reasons(result)
    assert (("f-001", "f-003"), "different_days") in reasons
    assert (("f-001", "f-004"), "different_persons") in reasons
    shared = next(group for group in result["output_groups"] if council["event_id"] in group["event_ids"])
    assert kallas["event_id"] in shared["event_ids"]
    assert moldova["event_id"] not in shared["event_ids"]
    assert shared["header"]["required"] is True
    order = [row["blocks"] for row in result["output_order"]]
    assert order.index(["f-001", "f-002"]) < order.index(["f-004"])
    assert order.index(["f-004"]) < order.index(["f-003"])
    again = _council()
    assert [event["event_id"] for event in again["events"]] == [event["event_id"] for event in result["events"]]


def test_unknown_date_is_isolated():
    result = cluster_fragments(
        {
            "fragments": [
                _fragment("f-a", "Урсула фон дер Ляйен"),
                _fragment("f-b", "Урсула фон дер Ляйен", date_precision="unknown", statement_time_utc3=None),
            ]
        }
    )
    assert result["isolated_fragments"][0]["fragment_id"] == "f-b"
    assert result["isolated_fragments"][0]["block_marker"] == "ДАТА ВЫСКАЗЫВАНИЯ НЕ УСТАНОВЛЕНА"
    assert all("f-b" not in event["fragment_ids"] for event in result["events"])
    assert any(row["blocks"] == ["f-b"] for row in result["output_order"])


def test_organ_text_is_not_glued_to_the_speech():
    result = cluster_fragments(
        {
            "fragments": [
                _fragment("f-speech", "Урсула фон дер Ляйен"),
                _fragment("f-organ", "Европейская комиссия", material_type="Б", text="The Commission adopted the decision."),
            ]
        }
    )
    assert ("f-organ", "f-speech") in {tuple(item["pair"]) for item in result["blocked_pairs"]}
    assert all(len(event["fragment_ids"]) == 1 for event in result["events"])
    assert any(item["reason"] == "organ_vs_person" for item in result["blocked_pairs"])


def test_paraphrase_chain_is_split():
    result = cluster_fragments(
        {
            "fragments": [
                _fragment("f-p1", "Урсула фон дер Ляйен", material_type="В", text="She said the Union will keep helping Ukraine this winter."),
                _fragment("f-p2", "Урсула фон дер Ляйен", material_type="В", text="She said the Union will keep helping Ukraine this winter and next."),
            ]
        }
    )
    assert len(result["events"]) == 2
    assert all(event.get("block_marker") == "CHAIN_OF_PARAPHRASES" for event in result["events"])
    assert any("CHAIN_OF_PARAPHRASES" in warning for warning in result["trace"]["warnings"])


def test_numbered_posts_of_one_day_are_one_event():
    result = cluster_fragments(
        {
            "fragments": [
                _fragment(
                    "f-1",
                    "Урсула фон дер Ляйен",
                    venue="X (пост)",
                    venue_type="post",
                    thread_marker="1/2",
                    text="First part of the thread about military aid to Ukraine.",
                ),
                _fragment(
                    "f-2",
                    "Урсула фон дер Ляйен",
                    venue="X (пост)",
                    venue_type="post",
                    thread_marker="2/2",
                    statement_time_utc3="2026-11-04T14:10:00+03:00",
                    text="Second part of the thread about military aid to Ukraine.",
                ),
            ]
        }
    )
    assert result["events"][0]["fragment_ids"] == ["f-1", "f-2"]
    assert result["blocked_pairs"] == []


def test_gap_over_twelve_hours_is_blocked():
    result = cluster_fragments(
        {
            "fragments": [
                _fragment("f-am", "Урсула фон дер Ляйен", statement_time_utc3="2026-11-04T08:00:00+03:00"),
                _fragment("f-pm", "Урсула фон дер Ляйен", statement_time_utc3="2026-11-04T21:30:00+03:00"),
            ]
        }
    )
    assert any(item["reason"] == "significant_gap" for item in result["blocked_pairs"])
    assert len(result["events"]) == 2


def test_different_venue_and_role_are_blocked():
    venue = cluster_fragments(
        {
            "fragments": [
                _fragment("f-summit", "Урсула фон дер Ляйен", venue="саммит НАТО", venue_type="speech", occasion="саммит"),
                _fragment(
                    "f-press",
                    "Урсула фон дер Ляйен",
                    venue="пресс-конференция по итогам",
                    venue_type="press_conference",
                    occasion="подход к прессе",
                ),
            ]
        }
    )
    assert any(item["reason"] == "different_venue" for item in venue["blocked_pairs"])
    role = cluster_fragments(
        {
            "fragments": [
                _fragment("f-premier", "Дональд Туск", person={"name": "Дональд Туск", "rank": 1, "position": "Премьер-министр"}),
                _fragment(
                    "f-party",
                    "Дональд Туск",
                    person={"name": "Дональд Туск", "rank": 1, "position": "Лидер партии"},
                    statement_time_utc3="2026-11-04T16:00:00+03:00",
                ),
            ]
        }
    )
    assert any(item["reason"] == "different_role" for item in role["blocked_pairs"])
