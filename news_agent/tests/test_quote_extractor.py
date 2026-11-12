"""SKILL #4: a quote that is not in the source is not a quote."""

from news_agent.skills.quote_extractor import extract_quotes, normalize_strict


def _pad(body: str) -> str:
    filler = (
        " The European Council discussed military aid, sanctions and the next support package for Ukraine. "
        * 3
    )
    return body.strip() + filler


def _request(text: str, **extra):
    payload = {
        "source": {
            "source_id": "politico_eu",
            "url": "https://www.politico.eu/story",
            "source_priority": 1,
            "source_type": "media",
            "publisher": "Politico Europe",
            "access_status": "full",
            "language_hint": "en",
        },
        "raw": {"text": _pad(text)},
        "targets": [
            {
                "kind": "person",
                "name": "Урсула фон дер Ляйен",
                "aliases": ["von der Leyen", "Ursula von der Leyen"],
                "rank": 1,
                "position": "Председатель Европейской комиссии",
            },
            {
                "kind": "person",
                "name": "Кая Каллас",
                "aliases": ["Kaja Kallas", "Kallas"],
                "rank": 1,
                "position": "Верховный представитель ЕС",
            },
        ],
        "event_hint": {
            "venue_type": "press_conference",
            "venue_name": "пресс-центр Совета ЕС",
            "occasion": "по итогам Совета ЕС по Украине",
            "place": "Брюссель",
        },
        "time_hint": {
            "statement_time_utc3": "2026-11-04T14:00:00+03:00",
            "date_precision": "hour",
        },
    }
    payload.update(extra)
    return payload


def test_two_speakers_keep_separate_verified_quotes():
    text = (
        'At the press conference von der Leyen said: "The Council decision today is a signal that Europe is united." '
        'She later added: "We will continue to support Ukraine as long as it takes." '
        'Kaja Kallas said: "The EU remains united." '
    )
    first = extract_quotes(_request(text))
    assert first.get("status") != "INVALID_FRAGMENT"
    by_name = {item["person"]["name"]: item for item in first["fragments"]}
    leyen = by_name["Урсула фон дер Ляйен"]
    kallas = by_name["Кая Каллас"]
    assert leyen["material_type"] == "A"
    assert kallas["material_type"] == "A"
    assert leyen["gap_between_spans"] is True
    assert "[…]" in leyen["text"]
    assert "signal that Europe is united" in leyen["text"]
    assert "as long as it takes" in leyen["text"]
    assert kallas["text"] == "The EU remains united."
    assert leyen["quote_validation"]["status"] == "VERIFIED"
    normalized = first["storage"]["raw_text_normalized"]
    for fragment in first["fragments"]:
        for span in fragment["spans"]:
            assert normalized[span["start"] : span["end"]] == span["text"]
    assert "PRIMARY_SOURCE_NOT_THIS" in leyen["notes"]
    again = extract_quotes(_request(text))
    assert [item["fragment_id"] for item in again["fragments"]] == [item["fragment_id"] for item in first["fragments"]]


def test_invented_sentence_is_rejected():
    text = 'von der Leyen said: "Europe will keep the promises it made to Ukraine." '
    invented = "Europe will send a fleet to the moon next Tuesday morning."
    result = extract_quotes(_request(text, proposed_spans=[{"target": "Урсула фон дер Ляйен", "text": invented}]))
    blob = " ".join(item["text"] for item in result["fragments"])
    assert invented not in blob
    assert "promises it made to Ukraine" in blob
    assert result["trace"]["spans_failed"] == 1
    assert result["status"] == "REQUIRES_HUMAN_REVIEW"
    assert any(item["reason"] == "LLM_HALLUCINATION_DETECTED" for item in result["not_extracted"])


def test_typography_difference_is_rebuilt_from_the_source():
    text = 'von der Leyen said: "This is long–term support for Ukraine and it will not stop." '
    proposal = "This is long-term support for Ukraine and it will not stop."
    result = extract_quotes(_request(text, proposed_spans=[{"target": "Урсула фон дер Ляйен", "text": proposal}]))
    fragment = next(item for item in result["fragments"] if item["person"]["name"] == "Урсула фон дер Ляйен")
    assert "long–term" in fragment["text"]
    assert "NORMALIZED_MINOR" in fragment["warnings"]
    assert fragment["quote_validation"]["status"] == "VERIFIED"


def test_paywall_and_short_text_yield_no_quote():
    blocked = extract_quotes(_request("von der Leyen said: \"A quote that must not be taken.\""))
    blocked["source"] = {}
    request = _request('von der Leyen said: "A quote that must not be taken from a closed page."')
    request["source"]["access_status"] = "paywall"
    blocked = extract_quotes(request)
    assert blocked["fragments"] == []
    assert blocked["not_extracted"][0]["reason"] == "paywall"
    short = _request("too short")
    short["raw"]["text"] = "von der Leyen said: \"Short.\""
    assert extract_quotes(short)["not_extracted"][0]["reason"] == "insufficient_text"


def test_transcript_labels_and_organ_text():
    transcript = _pad(
        "Ursula von der Leyen: The Council decision today is a signal that Europe is united.\n"
        "Kaja Kallas: The EU remains united on military aid.\n"
    )
    result = extract_quotes(
        _request(
            transcript,
            raw={"text": transcript},
            source={
                "source_id": "ec_av",
                "url": "https://audiovisual.ec.europa.eu/story",
                "source_priority": 1,
                "source_type": "official_video",
                "publisher": "European Commission",
                "access_status": "full",
                "language_hint": "en",
            },
            raw_ignored=None,
        )
    )
    # _request puts raw from text argument, then extra raw overwrites if passed.
    names = {item["person"]["name"] for item in result["fragments"]}
    assert names == {"Урсула фон дер Ляйен", "Кая Каллас"}
    assert all(item["primary_source"] is True for item in result["fragments"])

    release = _pad(
        "The European Commission adopted a statement on military aid to Ukraine and published it in Brussels."
    )
    organ = extract_quotes(
        {
            "source": {
                "source_id": "ec_presscorner",
                "url": "https://ec.europa.eu/statement",
                "source_priority": 1,
                "source_type": "official_site",
                "publisher": "European Commission",
                "access_status": "full",
                "language_hint": "en",
            },
            "raw": {"text": release},
            "targets": [
                {
                    "kind": "organ",
                    "name": "Европейская комиссия",
                    "aliases": ["European Commission"],
                    "rank": 1,
                    "position": "Европейская комиссия",
                }
            ],
            "event_hint": {"venue_type": "communique", "occasion": "заявление комиссии"},
            "time_hint": {"statement_time_utc3": "2026-11-04T14:00:00+03:00", "date_precision": "day"},
        }
    )
    assert organ["fragments"][0]["material_type"] == "Б"
    assert organ["fragments"][0]["author_type"] == "organ"
    assert organ["fragments"][0]["text"] == normalize_strict(release)


def test_paraphrase_needs_a_second_source_and_has_no_quotes():
    text = "von der Leyen said the Union will keep helping Ukraine through the winter and the next year. "
    single = extract_quotes(_request(text))
    assert all(item["person"]["name"] != "Урсула фон дер Ляйен" or item["material_type"] != "В" for item in single["fragments"])
    assert any(item["reason"] == "no_direct_speech" for item in single["not_extracted"])
    doubled = extract_quotes(_request(text, independent_sources=2))
    fragment = next(item for item in doubled["fragments"] if item["person"]["name"] == "Урсула фон дер Ляйен")
    assert fragment["material_type"] == "В"
    assert "«" not in fragment["text"] and '"' not in fragment["text"]
    assert "ПЕРЕСКАЗ" in fragment["warnings"]
    weak = _request(text, independent_sources=2)
    weak["source"]["source_priority"] = 2
    rejected = extract_quotes(weak)
    assert any(item["reason"] == "below_priority" for item in rejected["not_extracted"])
    assert rejected["fragments"] == [] or all(item["material_type"] != "В" for item in rejected["fragments"])
