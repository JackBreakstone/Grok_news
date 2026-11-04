from datetime import datetime, timezone

from news_agent.extraction.people import find_person_in_text
from news_agent.ingestion.google_news import google_news_query, title_is_in_text
from news_agent.ingestion.social import parse_public_telegram
from news_agent.ingestion.x_live import extract_status_ids
from news_agent.seed import load_catalog
from news_agent.timeutil import in_period


def test_status_ids_come_from_annotations_not_prose():
    payload = {
        "output": [
            {
                "type": "message",
                "content": [
                    {
                        "text": "NONE",
                        "annotations": [{"url": "https://x.com/i/status/2117710415321072010"}],
                    }
                ],
            }
        ]
    }
    assert extract_status_ids(payload) == ["2117710415321072010"]


def test_person_from_latin_name_is_unique():
    catalog = load_catalog()
    found = find_person_in_text("President Macron said the coalition must hold.", catalog.persons)
    assert found is not None
    assert found.full_name == "Эммануэль Макрон"


def test_two_named_people_are_not_guessed():
    catalog = load_catalog()
    found = find_person_in_text("Macron met Zelenskyy in Paris.", catalog.persons)
    assert found is None


def test_window_rejects_unknown_date():
    start = datetime(2026, 11, 3, 15, 0, tzinfo=timezone.utc)
    end = datetime(2026, 11, 4, 15, 0, tzinfo=timezone.utc)
    assert in_period(None, start, end) is None
    assert in_period(datetime(2026, 11, 4, 10, 0, tzinfo=timezone.utc), start, end) is True


def test_google_news_query_uses_the_headline():
    assert google_news_query("Ukraine aid vote", "https://example.com/a") == '"Ukraine aid vote"'
    assert title_is_in_text("Ukraine aid vote", "The Ukraine aid package passed")


def test_telegram_keeps_the_message_clock():
    html = """
    <div class="tgme_widget_message" data-post="example/1">
      <div class="tgme_widget_message_text">Заявление о санкциях против России.</div>
      <a class="tgme_widget_message_date" href="https://t.me/example/1"><time datetime="2026-11-04T12:00:00+00:00"></time></a>
    </div>
    """
    items = parse_public_telegram(html, "Канал", "https://t.me/example", "https://t.me/s/example")
    assert items[0]["published_at"] == "2026-11-04T12:00:00+00:00"
    assert "санкциях" in items[0]["text"]
