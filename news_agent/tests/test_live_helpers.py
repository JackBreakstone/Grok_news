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


def test_a_name_elsewhere_on_the_page_does_not_become_the_author():
    from news_agent.extraction.people import bind_author
    from news_agent.models import Draft

    catalog = load_catalog()
    draft = Draft(
        item_id="page",
        source_name="EADaily",
        url="https://eadaily.com/1",
        title="Завод",
        text="Меню. Зеленский. «Антидроновый купол над городом» Новость о заводе без его слов.",
    )
    bind_author(draft, catalog)
    assert draft.person_name is None
    assert not draft.quote_valid


def test_speaker_next_to_the_quote_is_kept():
    from news_agent.extraction.people import bind_author
    from news_agent.models import Draft

    catalog = load_catalog()
    draft = Draft(
        item_id="wire",
        source_name="Интерфакс-Украина",
        url="https://example.com/kos",
        title="Кос",
        text="Марта Кос заявила: «За нинішніх темпів ми будемо готові підписати угоду про приєднання.»",
    )
    bind_author(draft, catalog)
    assert draft.person_name == "Марта Кос"
    assert draft.quote_valid
    assert draft.quote.startswith("За нинішніх")


def test_inner_quote_does_not_cut_the_statement():
    from news_agent.extraction.people import bind_author
    from news_agent.models import Draft

    catalog = load_catalog()
    draft = Draft(
        item_id="wire",
        source_name="Интерфакс-Украина",
        url="https://interfax.com.ua/news/general/1.html",
        title="Кос: дати вступу України немає",
        text=(
            'Марта Кос констатує, що дати вступу України немає. '
            '"На нинішньому етапі процесу вступу України ми не можемо сказати, коли саме вона приєднається до ЄС. '
            'У "дорожніх картах", представлених у звіті, є плани", – сказала вона.'
        ),
    )
    bind_author(draft, catalog)
    assert draft.person_name == "Марта Кос"
    assert draft.quote is not None
    assert draft.quote.startswith("На нинішньому етапі")
    assert "дорожніх картах" in draft.quote


def test_zelensky_post_url_resolves_the_telegram_channel():
    from news_agent.models import Draft
    from news_agent.rules.engine import find_source

    catalog = load_catalog()
    draft = Draft(
        item_id="tg",
        source_name="Владимир Зеленский",
        url="https://t.me/V_Zelenskiy_official/21646",
        title="Владимир Зеленский",
        text="Заява про удар по залізниці.",
    )
    source = find_source(catalog, draft)
    assert source is not None
    assert "t.me" in source.url
    x_draft = Draft(
        item_id="x",
        source_name="Владимир Зеленский",
        url="https://x.com/ZelenskyyUa/status/2117972980319866932",
        title="ZelenskyyUa",
        text="Search and rescue.",
    )
    x_source = find_source(catalog, x_draft)
    assert x_source is not None
    assert "ZelenskyyUa" in x_source.url


def test_web_urls_skip_social_and_keep_citations():
    from news_agent.skills.web_search import extract_web_urls

    payload = {
        "citations": [
            "https://www.reuters.com/world/europe/story",
            "https://x.com/someone/status/1",
        ],
        "output": [{"type": "message", "content": [{"text": "see https://example.com/open-copy"}]}],
    }
    urls = extract_web_urls(payload)
    assert urls[0] == "https://www.reuters.com/world/europe/story"
    assert "https://example.com/open-copy" in urls
    assert all("x.com" not in url for url in urls)


def test_open_page_outside_registry_is_marked_for_context():
    from datetime import datetime

    from news_agent.ingestion.html_fetch import RateLimiter
    from news_agent.ingestion.robots import RobotsCache
    from news_agent.skills.web_search import run_internet_search
    from news_agent.timeutil import UTC3

    class Page:
        def __init__(self, url, text, status_code=200):
            self.url = url
            self.text = text
            self.status_code = status_code

    class Client:
        def get(self, url, **kwargs):
            if "closed" in url:
                return Page(url, "subscribe to continue", 402)
            body = "<html><head><title>Удар по Киеву</title></head><body>" + (
                "Россия нанесла ракетный удар по Киеву. " * 30
            ) + "</body></html>"
            return Page(url, body)

    catalog = load_catalog()
    items = run_internet_search(
        client=Client(),
        robots=RobotsCache("test", respect=False),
        limiter=RateLimiter(0),
        catalog=catalog,
        since=datetime(2026, 11, 4, 15, tzinfo=UTC3),
        until=datetime(2026, 11, 4, 18, tzinfo=UTC3),
        user_agent="test",
        known_urls={"https://example.com/already"},
        urls=["https://example.com/already", "https://example.com/closed", "https://example.com/kyiv-strike"],
    )
    assert len(items) == 1
    assert items[0]["url"] == "https://example.com/kyiv-strike"
    assert items[0]["web_context"] is True
    assert items[0]["source_name"] == "Поиск в интернете"
    assert items[0]["analysis"]["ref_note"] == "найдено поиском в интернете"


def test_web_context_outside_registry_stays_out_of_the_main_file():
    from datetime import datetime

    from news_agent.models import Draft
    from news_agent.rules.engine import evaluate, forbidden_source
    from news_agent.timeutil import UTC3

    catalog = load_catalog()
    text = (
        "Президент Франции Эммануэль Макрон заявил: "
        "«Европа продолжит военную помощь Украине, пока идёт война.»"
    )
    draft = Draft(
        item_id="web",
        source_name="Поиск в интернете",
        url="https://example.com/macron-ukraine",
        title="Макрон о помощи Украине",
        text=text,
        published_at=datetime(2026, 11, 4, 16, tzinfo=UTC3),
        language="ru",
        quote="Европа продолжит военную помощь Украине, пока идёт война.",
        quote_valid=True,
        person_name="Эммануэль Макрон",
        web_context=True,
        topics=["T-3.4"],
    )
    assert forbidden_source(draft, None, catalog) is False
    assert forbidden_source(draft.model_copy(update={"web_context": False}), None, catalog) is True
    statement, reason = evaluate(
        draft,
        catalog,
        datetime(2026, 11, 4, 15, tzinfo=UTC3),
        datetime(2026, 11, 4, 18, tzinfo=UTC3),
    )
    assert statement is not None, reason
    assert statement.bucket == "context"
    assert "поиске" in statement.context_reason or "поиском" in statement.context_reason

