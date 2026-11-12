from datetime import datetime, timezone

from news_agent.extraction.people import find_person_in_text
from news_agent.ingestion.google_news import google_news_query, title_is_in_text
from news_agent.ingestion.social import parse_public_telegram
from news_agent.ingestion.x_live import extract_status_ids
from news_agent.seed import load_catalog
from news_agent.timeutil import in_period


def test_service_report_is_named_by_the_period():
    from news_agent.job import period_stem, service_report

    assert period_stem("2026-11-04T18:42", "2026-11-04T21:12") == "обзор_18.42_04.11.2026-21.12_04.11.2026"

    class Review:
        dropped = ["лента: нет темы"]
        withheld = []
        errors = []

    text = service_report(
        "2026-11-04T18:42",
        "2026-11-04T21:12",
        {"checked": 2, "failed": 1, "items": 3, "failed_names": ["CNN: Timeout"], "opened": [{"name": "НАТО", "items": 1}]},
        Review(),
        1,
        "нет темы (1)",
    )
    assert "Не открылись" in text
    assert "CNN: Timeout" in text
    assert "НАТО — материалов 1" in text
    assert "лента: нет темы" in text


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


def test_telegram_video_duration_is_not_the_post_time():
    html = """
    <div class="tgme_widget_message" data-post="V_Zelenskiy_official/21704">
      <time class="message_video_duration js-message_video_duration">1:10</time>
      <div class="tgme_widget_message_text">До тристоронніх перемовин Росія готується.</div>
      <a class="tgme_widget_message_date" href="https://t.me/V_Zelenskiy_official/21704"><time class="time" datetime="2026-11-07T08:28:30+00:00">08:28</time></a>
    </div>
    """
    items = parse_public_telegram(html, "Владимир Зеленский", "https://t.me/s/V_Zelenskiy_official", "https://t.me/s/V_Zelenskiy_official")
    assert len(items) == 1
    assert items[0]["published_at"] == "2026-11-07T08:28:30+00:00"
    assert items[0]["url"] == "https://t.me/V_Zelenskiy_official/21704"
    assert "перемовин" in items[0]["text"]


def test_collector_keeps_the_post_behind_a_video_duration_and_the_first_screen():
    from datetime import timedelta

    from news_agent.ingestion.collector import _telegram
    from news_agent.ingestion.html_fetch import RateLimiter
    from news_agent.ingestion.robots import RobotsCache
    from news_agent.models import SourceRecord

    def widget(post_id: str, stamp: str, text: str, duration: bool = False) -> str:
        clock = f'<time class="message_video_duration js-message_video_duration">1:10</time>' if duration else ""
        return f"""
        <div class="tgme_widget_message" data-post="V_Zelenskiy_official/{post_id}">
          {clock}
          <div class="tgme_widget_message_text">{text}</div>
          <a class="tgme_widget_message_date" href="https://t.me/V_Zelenskiy_official/{post_id}"><time class="time" datetime="{stamp}">{stamp}</time></a>
        </div>
        """

    pages = {
        "https://t.me/s/V_Zelenskiy_official": widget("21710", "2026-11-07T09:10:00+00:00", "Пізніший пост поза вікном."),
        "https://t.me/s/V_Zelenskiy_official?before=21710": widget(
            "21704",
            "2026-11-07T08:28:30+00:00",
            "До тристоронніх перемовин Росія готується.",
            duration=True,
        )
        + widget("21690", "2026-11-07T07:00:00+00:00", "Раніший пост поза вікном."),
    }
    asked: list[str] = []

    class Response:
        def __init__(self, text: str) -> None:
            self.text = text

    class Client:
        def get(self, url, headers=None, follow_redirects=True):
            asked.append(url)
            return Response(pages.get(url, ""))

    source = SourceRecord(name="Владимир Зеленский", url="https://t.me/V_Zelenskiy_official", source_type="social")
    utc3 = timezone(timedelta(hours=3))
    since = datetime(2026, 11, 7, 10, 48, tzinfo=utc3)
    until = datetime(2026, 11, 7, 11, 50, tzinfo=utc3)
    items = _telegram(
        source,
        Client(),
        RobotsCache("test", respect=False),
        RateLimiter(0),
        8,
        since,
        until,
        "test",
    )
    assert [item["url"] for item in items] == ["https://t.me/V_Zelenskiy_official/21704"]
    assert items[0]["published_at"] == "2026-11-07T08:28:30+00:00"
    assert asked == [
        "https://t.me/s/V_Zelenskiy_official",
        "https://t.me/s/V_Zelenskiy_official?before=21710",
    ]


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


def test_own_channel_keeps_the_whole_post_not_the_inner_quote():
    from news_agent.extraction.people import bind_author
    from news_agent.models import Draft

    catalog = load_catalog()
    post = (
        "Коли Путін захопив Крим, Європа просила не ескалувати. "
        "Мене запитали: «А чому ти так вважаєш?» І я відповів: «Бо він прийшов у столицю».\n"
        "З інтерв’ю ZDF. (2/3)"
    )
    draft = Draft(
        item_id="21678",
        source_name="Владимир Зеленский",
        source_url="https://t.me/s/V_Zelenskiy_official",
        url="https://t.me/V_Zelenskiy_official/21678",
        title="Владимир Зеленский",
        text=post,
        quote="А чому ти так вважаєш?",
        quote_valid=True,
        person_name="Владимир Зеленский",
        language="uk",
    )
    bind_author(draft, catalog)
    assert draft.quote == post
    assert "прийшов у столицю" in (draft.quote or "")
    assert draft.quote_valid


def test_nested_guillemets_do_not_end_the_quote():
    from news_agent.extraction.people import bind_author
    from news_agent.models import Draft

    catalog = load_catalog()
    speech = (
        "«Таурус» — це сенситивна тема. Скептики кажуть: «Ми допомагаємо Україні, а що Україна робить для нас?» "
        "Ось вам приклад системи, яка захищає міста."
    )
    draft = Draft(
        item_id="wire",
        source_name="Интерфакс-Украина",
        url="https://interfax.com.ua/news/general/2.html",
        title="Зеленский о Таурусе",
        text=f"Владимир Зеленский заявил: «{speech}»",
    )
    bind_author(draft, catalog)
    assert draft.person_name == "Владимир Зеленский"
    assert draft.quote is not None
    assert "що Україна робить для нас" in draft.quote
    assert "захищає міста" in draft.quote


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


def test_web_urls_keep_the_speakers_own_page():
    from news_agent.skills.web_search import extract_web_urls

    payload = {
        "citations": [
            "https://www.president.gov.ua/news/statement",
            "https://x.com/ZelenskyyUa/status/1",
        ],
        "output": [{"type": "message", "content": [{"text": "reprint https://www.reuters.com/world/story"}]}],
    }
    urls = extract_web_urls(payload)
    assert urls[0] == "https://www.president.gov.ua/news/statement"
    assert "https://x.com/ZelenskyyUa/status/1" in urls


def test_reprint_search_accepts_only_a_page_with_the_same_words():
    from news_agent.ingestion.html_fetch import RateLimiter
    from news_agent.ingestion.robots import RobotsCache
    from news_agent.models import Draft
    from news_agent.skills.web_search import is_reprint, seek_originals

    catalog = load_catalog()
    speech = "Европа продолжит военную помощь Украине, пока идёт война и пока это нужно Киеву."
    reprint = Draft(
        item_id="reprint",
        source_name="Reuters — мир (RSS нет, только сайт)",
        source_url="https://www.reuters.com/world/",
        url="https://www.reuters.com/world/europe/macron-reprint",
        title="Macron",
        text=f"Reuters reports. {speech} More copy follows.",
        quote=speech,
        person_name="Эммануэль Макрон",
        material_hint="A",
    )
    own = Draft(
        item_id="own",
        source_name="Эммануэль Макрон",
        source_url="https://x.com/EmmanuelMacron",
        url="https://x.com/EmmanuelMacron/status/1",
        title="EmmanuelMacron",
        text=speech,
        quote=speech,
        person_name="Эммануэль Макрон",
        material_hint="A",
    )
    assert is_reprint(reprint, catalog) is True
    assert is_reprint(own, catalog) is False

    class Page:
        def __init__(self, url, text, status_code=200):
            self.url = url
            self.text = text
            self.status_code = status_code

    class Client:
        def get(self, url, **kwargs):
            if url.endswith("/closed"):
                return Page(url, "subscribe to continue", 402)
            if url.endswith("/other"):
                return Page(url, "<html><body>" + ("Совсем другой текст. " * 20) + "</body></html>")
            return Page(url, "<html><title>Офис президента</title><body>" + speech + "</body></html>")

    seek_originals(
        [reprint],
        catalog,
        client=Client(),
        robots=RobotsCache("test", respect=False),
        limiter=RateLimiter(0),
        user_agent="test",
        lookup=lambda draft: ["https://example.com/closed", "https://example.com/other", "https://example.com/original"],
    )
    assert reprint.original_url == "https://example.com/original"
    assert reprint.original_missing is False

    missed = reprint.model_copy(update={"item_id": "miss", "original_url": "", "url": "https://www.reuters.com/world/europe/other-reprint"})
    seek_originals(
        [missed],
        catalog,
        client=Client(),
        robots=RobotsCache("test", respect=False),
        limiter=RateLimiter(0),
        user_agent="test",
        lookup=lambda draft: ["https://example.com/other"],
    )
    assert missed.original_url == ""
    assert missed.original_missing is True


def test_original_becomes_the_base_and_reprint_stays_a_reference():
    from datetime import datetime

    from news_agent.models import Draft
    from news_agent.rules.engine import evaluate
    from news_agent.timeutil import UTC3

    catalog = load_catalog()
    speech = "Европа продолжит военную помощь Украине, пока идёт война и пока это нужно Киеву."
    draft = Draft(
        item_id="reprint",
        source_name="Reuters — мир (RSS нет, только сайт)",
        source_url="https://www.reuters.com/world/",
        url="https://www.reuters.com/world/europe/macron-reprint",
        title="Макрон о помощи Украине",
        text=f"Агентство передаёт. {speech}",
        published_at=datetime(2026, 11, 4, 16, tzinfo=UTC3),
        language="ru",
        quote=speech,
        quote_valid=True,
        person_name="Эммануэль Макрон",
        material_hint="A",
        topics=["T-3.4"],
        original_url="https://www.elysee.fr/macron-ukraine",
        original_source_name="Президент Франции",
    )
    statement, reason = evaluate(
        draft,
        catalog,
        datetime(2026, 11, 4, 15, tzinfo=UTC3),
        datetime(2026, 11, 4, 18, tzinfo=UTC3),
    )
    assert statement is not None, reason
    assert statement.bucket == "main"
    assert statement.refs[0].is_base is True
    assert statement.refs[0].url == "https://www.elysee.fr/macron-ukraine"
    assert statement.refs[0].note == "первоисточник"
    assert statement.refs[1].is_base is False
    assert "перепечатка" in statement.refs[1].note
    missed = draft.model_copy(update={"original_url": "", "original_missing": True, "item_id": "missed"})
    statement, reason = evaluate(
        missed,
        catalog,
        datetime(2026, 11, 4, 15, tzinfo=UTC3),
        datetime(2026, 11, 4, 18, tzinfo=UTC3),
    )
    assert statement is not None, reason
    assert any(note.startswith("ПЕРВОИСТОЧНИК НЕ НАЙДЕН") for note in statement.service_notes)


def test_youtube_original_needs_the_same_words_in_captions():
    from news_agent.ingestion.html_fetch import RateLimiter
    from news_agent.ingestion.robots import RobotsCache
    from news_agent.models import Draft
    from news_agent.skills.web_search import seek_originals
    from news_agent.skills.youtube_search import extract_video_ids, find_youtube_original

    assert extract_video_ids('{"videoId":"abcdefghijk"}{"videoId":"abcdefghijk"}{"videoId":"zzzzzzzzzzz"}') == [
        "abcdefghijk",
        "zzzzzzzzzzz",
    ]
    speech = "Европа продолжит военную помощь Украине, пока идёт война и пока это нужно Киеву."
    watch = (
        "<html><title>Макрон — выступление - YouTube</title><script>"
        '"shortDescription":"коротко","ownerChannelName":"Макрон",'
        '"captionTracks":[{"baseUrl":"https://www.youtube.com/api/timedtext?v=abcdefghijk\\u0026lang=ru"}]'
        "</script></html>"
    )
    empty = "<html><title>Другой ролик - YouTube</title><script>\"shortDescription\":\"нет этой речи\"</script></html>"

    class Page:
        def __init__(self, url, text, status_code=200):
            self.url = url
            self.text = text
            self.status_code = status_code

    class Client:
        def get(self, url, **kwargs):
            if "timedtext" in url:
                return Page(url, f"<transcript><text>{speech}</text></transcript>")
            if "v=zzzzzzzzzzz" in url:
                return Page(url, empty)
            return Page(url, watch)

    catalog = load_catalog()
    draft = Draft(
        item_id="reprint",
        source_name="Reuters — мир (RSS нет, только сайт)",
        source_url="https://www.reuters.com/world/",
        url="https://www.reuters.com/world/europe/macron-reprint",
        title="Macron",
        text=f"Reuters. {speech}",
        quote=speech,
        person_name="Эммануэль Макрон",
        material_hint="A",
    )
    client = Client()
    robots = RobotsCache("test", respect=False)
    missed = find_youtube_original(
        draft,
        client=client,
        robots=robots,
        limiter=RateLimiter(0),
        user_agent="test",
        videos=["https://www.youtube.com/watch?v=zzzzzzzzzzz"],
    )
    assert missed is None
    seek_originals(
        [draft],
        catalog,
        client=client,
        robots=robots,
        limiter=RateLimiter(0),
        user_agent="test",
        lookup=lambda item: ["https://example.com/other"],
        youtube_videos=["https://www.youtube.com/watch?v=abcdefghijk"],
    )
    assert draft.original_url == "https://www.youtube.com/watch?v=abcdefghijk"
    assert draft.original_source_name == "Макрон"
    assert draft.transcript_mark is True
    assert draft.original_missing is False


def test_google_original_needs_the_same_words_on_the_page():
    from news_agent.ingestion.html_fetch import RateLimiter
    from news_agent.ingestion.robots import RobotsCache
    from news_agent.models import Draft
    from news_agent.skills.google_search import extract_google_links, find_google_original
    from news_agent.skills.web_search import seek_originals

    html = (
        '<a href="/url?q=https://www.elysee.fr/macron&sa=U">elysee</a>'
        '<a href="https://www.youtube.com/watch?v=abcdefghijk">video</a>'
        '<a href="https://news.google.com/articles/x">google</a>'
        '<a href="https://webcache.googleusercontent.com/search?q=cache:x">cache</a>'
        '<a href="/url?q=https://www.reuters.com/world/europe/story&sa=U">reuters</a>'
    )
    assert extract_google_links(html) == [
        "https://www.elysee.fr/macron",
        "https://www.reuters.com/world/europe/story",
    ]
    speech = "Европа продолжит военную помощь Украине, пока идёт война и пока это нужно Киеву."
    page = "<html><title>Елисейский дворец</title><body>" + speech + "</body></html>"
    other = "<html><body>" + ("Совсем другой текст новости. " * 12) + "</body></html>"
    rss = (
        '<?xml version="1.0"?><rss version="2.0"><channel>'
        "<item><title>Макрон</title><link>https://www.elysee.fr/macron</link><description>речь</description></item>"
        "<item><title>ролик</title><link>https://www.youtube.com/watch?v=abcdefghijk</link>"
        "<description>видео</description></item>"
        "</channel></rss>"
    )

    class Page:
        def __init__(self, url, text, status_code=200):
            self.url = url
            self.text = text
            self.status_code = status_code

    class Client:
        def __init__(self, feed: str = "", results: str = ""):
            self.feed = feed
            self.results = results

        def get(self, url, **kwargs):
            if "news.google.com" in url:
                return Page(url, self.feed or "<html>not a feed</html>")
            if "google.com/search" in url:
                return Page(url, self.results or "<html>no links</html>")
            if url.endswith("/wrong"):
                return Page(url, other)
            if "elysee.fr" in url:
                return Page(url, page)
            return Page(url, other)

    catalog = load_catalog()
    draft = Draft(
        item_id="reprint",
        source_name="Reuters — мир (RSS нет, только сайт)",
        source_url="https://www.reuters.com/world/",
        url="https://www.reuters.com/world/europe/macron-reprint",
        title="Macron",
        text=f"Reuters. {speech}",
        quote=speech,
        person_name="Эммануэль Макрон",
        material_hint="A",
    )
    robots = RobotsCache("test", respect=False)
    limiter = RateLimiter(0)
    client = Client()
    missed = find_google_original(
        draft,
        client=client,
        robots=robots,
        limiter=limiter,
        user_agent="test",
        catalog=catalog,
        urls=["https://example.com/wrong", "https://www.youtube.com/watch?v=abcdefghijk", draft.url],
    )
    assert missed is None
    found = find_google_original(
        draft,
        client=Client(feed=rss),
        robots=robots,
        limiter=limiter,
        user_agent="test",
        catalog=catalog,
    )
    assert found is not None
    assert found["url"] == "https://www.elysee.fr/macron"
    assert found["source_name"] == "Елисейский дворец"
    assert found["via"] == "google"
    classic = find_google_original(
        draft,
        client=Client(results=html),
        robots=robots,
        limiter=limiter,
        user_agent="test",
        catalog=catalog,
    )
    assert classic is not None
    assert classic["url"] == "https://www.elysee.fr/macron"
    stats: dict = {}
    seek_originals(
        [draft],
        catalog,
        client=client,
        robots=robots,
        limiter=limiter,
        user_agent="test",
        lookup=lambda item: ["https://example.com/wrong"],
        google_urls=["https://www.elysee.fr/macron"],
        youtube_videos=["https://www.youtube.com/watch?v=abcdefghijk"],
        stats=stats,
    )
    assert draft.original_url == "https://www.elysee.fr/macron"
    assert draft.transcript_mark is False
    assert draft.original_missing is False
    assert stats["google"] == 1
    assert stats.get("youtube", 0) == 0


def test_original_page_replaces_the_fragment_and_names_the_event():
    from datetime import datetime

    from news_agent.ingestion.html_fetch import RateLimiter
    from news_agent.ingestion.robots import RobotsCache
    from news_agent.models import Draft
    from news_agent.rules.engine import evaluate
    from news_agent.skills.web_search import seek_originals
    from news_agent.timeutil import UTC3

    speech = "Европа продолжит военную помощь Украине, пока идёт война и пока это нужно Киеву."
    full = speech + " Мы не остановимся на полпути и доведём поддержку до конца этого года."
    page = (
        "<html><body>Брюссель, 4 ноября 2026. Пресс-конференция. «"
        + full
        + "»</body></html>"
    )

    class Page:
        def __init__(self, url, text, status_code=200):
            self.url = url
            self.text = text
            self.status_code = status_code

    class Client:
        def get(self, url, **kwargs):
            return Page(url, page)

    draft = Draft(
        item_id="reprint",
        source_name="Reuters — мир (RSS нет, только сайт)",
        source_url="https://www.reuters.com/world/",
        url="https://www.reuters.com/world/europe/macron-reprint",
        title="Macron",
        text=f"Reuters. {speech}",
        quote=speech,
        person_name="Эммануэль Макрон",
        material_hint="A",
        topics=["T-3.4"],
        language="ru",
        published_at=datetime(2026, 11, 4, 16, tzinfo=UTC3),
    )
    seek_originals(
        [draft],
        load_catalog(),
        client=Client(),
        robots=RobotsCache("test", respect=False),
        limiter=RateLimiter(0),
        user_agent="test",
        lookup=lambda item: ["https://www.elysee.fr/macron"],
    )
    assert "до конца этого года" in (draft.quote or "")
    assert draft.event_place == "Брюссель"
    assert draft.event_occasion == "пресс-конференция"
    statement, reason = evaluate(
        draft,
        load_catalog(),
        datetime(2026, 11, 4, 15, tzinfo=UTC3),
        datetime(2026, 11, 4, 18, tzinfo=UTC3),
    )
    assert statement is not None, reason
    assert statement.event_place == "Брюссель"
    assert "СОБЫТИЕ НЕ УСТАНОВЛЕНО" not in statement.event_type


def test_known_statement_is_one_line():
    from datetime import datetime

    from news_agent.models import Draft
    from news_agent.rendering.markdown import render_review
    from news_agent.rules.engine import evaluate
    from news_agent.timeutil import UTC3

    speech = "Европа продолжит военную помощь Украине, пока идёт война и пока это нужно Киеву."
    draft = Draft(
        item_id="reprint",
        source_name="Эммануэль Макрон",
        source_url="https://x.com/EmmanuelMacron",
        url="https://x.com/EmmanuelMacron/status/9",
        title="Макрон",
        text=speech,
        published_at=datetime(2026, 11, 4, 16, tzinfo=UTC3),
        language="ru",
        quote=speech,
        quote_valid=True,
        person_name="Эммануэль Макрон",
        material_hint="A",
        topics=["T-3.4"],
    )
    statement, reason = evaluate(
        draft,
        load_catalog(),
        datetime(2026, 11, 4, 15, tzinfo=UTC3),
        datetime(2026, 11, 4, 18, tzinfo=UTC3),
    )
    assert statement is not None, reason
    review = render_review(
        [statement],
        datetime(2026, 11, 4, 15, tzinfo=UTC3),
        datetime(2026, 11, 4, 18, tzinfo=UTC3),
        priors=[
            {
                "review": "[16:00; 04.11.2026 - 18:00; 04.11.2026]",
                "who": "президент франции, эмманюэль макрон",
                "speech": speech.lower(),
            }
        ],
    )
    assert "Уже было в обзоре [16:00; 04.11.2026 - 18:00; 04.11.2026]." in review.markdown
    assert "ПРЯМАЯ РЕЧЬ" not in review.markdown
    assert review.empty is False


def test_third_person_quote_is_not_the_celebrity_in_the_headline():
    from news_agent.extraction.people import correct_speaker
    from news_agent.models import Draft

    quote = (
        "Именно так. Зеленский встретился с Мерцем и узнал, что на следующий день у меня "
        "запланировано выступление в бундестаге."
    )
    draft = Draft(
        item_id="mendel",
        source_name="EADaily",
        url="https://eadaily.com/ru/news/mendel",
        title="Зеленский обвинил Мендель",
        text=f"Юлия Мендель заявила: «{quote}»",
        quote=quote,
        person_name="Владимир Зеленский",
        material_hint="A",
    )
    correct_speaker(draft, load_catalog())
    assert draft.person_name != "Владимир Зеленский"
    assert "Мендель" in (draft.person_name or "")


def test_speaker_next_to_the_verb_beats_another_official():
    from news_agent.extraction.people import correct_speaker
    from news_agent.models import Draft

    quote = "Я считаю, что тот факт, что Украина сохраняет темп реформ на пятом году войны, сам по себе является замечательным."
    draft = Draft(
        item_id="maternova",
        source_name="РБК-Украина",
        url="https://www.rbc.ua/rus/news/example",
        title="Еврокомиссия заявила",
        text=f"Об этом заявила посол ЕС Катарина Матернова. «{quote}» Марта Кос в этот день молчала.",
        quote=quote,
        person_name="Марта Кос",
        material_hint="A",
    )
    correct_speaker(draft, load_catalog())
    assert draft.person_name == "Катарина Матернова"


def test_own_telegram_post_is_the_event_and_separate_from_the_next_post():
    from datetime import datetime

    from news_agent.extraction.people import mark_native_event
    from news_agent.models import Draft
    from news_agent.rules.engine import _event_key, evaluate
    from news_agent.timeutil import UTC3

    catalog = load_catalog()
    first = Draft(
        item_id="s1",
        source_name="Денис Шмыгаль",
        url="https://t.me/Denys_Smyhal/13232",
        title="Денис Шмыгаль",
        text="Европейская комиссия отметила высокий прогресс Украины в энергетике за этот год.",
        quote="Европейская комиссия отметила высокий прогресс Украины в энергетике за этот год.",
        quote_valid=True,
        person_name="Денис Шмыгаль",
        material_hint="A",
        language="ru",
        topics=["T-3.22"],
        published_at=datetime(2026, 11, 4, 21, 13, tzinfo=UTC3),
    )
    second = Draft(
        item_id="s2",
        source_name="Денис Шмыгаль",
        url="https://t.me/Denys_Smyhal/13233",
        title="Денис Шмыгаль",
        text="Тридцать тысяч гривень будут получать энергетики после российских атак.",
        quote="Тридцать тысяч гривень будут получать энергетики после российских атак.",
        person_name="Денис Шмыгаль",
        published_at=datetime(2026, 11, 4, 21, 56, tzinfo=UTC3),
    )
    mark_native_event(first, catalog)
    statement, reason = evaluate(first, catalog, datetime(2026, 11, 4, 18, tzinfo=UTC3), datetime(2026, 11, 5, 1, tzinfo=UTC3))
    assert statement is not None, reason
    assert statement.date_unknown is False
    assert statement.event_type == "пост в Телеграме"
    assert "СОБЫТИЕ НЕ УСТАНОВЛЕНО" not in statement.event_type
    assert _event_key(first, "2026-11-04T21:13:00") != _event_key(second, "2026-11-04T21:56:00")


def test_article_that_names_telegram_uses_the_one_matching_post():
    from datetime import datetime

    from news_agent.models import Draft
    from news_agent.skills.web_search import seek_originals
    from news_agent.timeutil import UTC3

    speech = "But it, like thousands upon thousands of other war crimes, demands a strong response."
    post = "Але це, як і тисячі інших воєнних злочинів Росії проти України, потребує сильної відповіді."
    article = Draft(
        item_id="aj",
        source_name="Al Jazeera — война России и Украины",
        url="https://www.aljazeera.com/news/zaporizhia",
        title="Zelensky",
        text=f"Zelensky wrote in his Telegram channel. {speech}",
        quote=speech,
        person_name="Владимир Зеленский",
        material_hint="A",
        language="en",
        published_at=datetime(2026, 11, 4, 23, 31, tzinfo=UTC3),
    )
    original = Draft(
        item_id="tg",
        source_name="Владимир Зеленский",
        url="https://t.me/V_Zelenskiy_official/100",
        title="Владимир Зеленский",
        text=post,
        quote=post,
        person_name="Владимир Зеленский",
        published_at=datetime(2026, 11, 4, 23, 10, tzinfo=UTC3),
    )
    class Page:
        def __init__(self, url, text, status_code=200):
            self.url = url
            self.text = text
            self.status_code = status_code

    class Client:
        def get(self, url, **kwargs):
            return Page(url, "<html><body>другой текст канала без этой фразы</body></html>")

    seek_originals(
        [article, original],
        load_catalog(),
        client=Client(),
        robots=__import__("news_agent.ingestion.robots", fromlist=["RobotsCache"]).RobotsCache("test", respect=False),
        limiter=__import__("news_agent.ingestion.html_fetch", fromlist=["RateLimiter"]).RateLimiter(0),
        user_agent="test",
        lookup=lambda item: [],
    )
    assert article.original_url == original.url
    assert article.quote == post
    assert article.event_type == "пост в Телеграме"


def test_note_tweet_is_read_to_the_end():
    from news_agent.extraction.heuristic import draft_from_raw
    from news_agent.ingestion.x_live import hydrate_post

    short = (
        "A durable ceasefire, followed by a just, comprehensive and lasting peace, must form the foundation "
        "for any future discussions on Europe's security. Until then, we must ensure continued military and "
        "financial support for Ukraine, step up sanctions on Russia and strengthen our"
    )
    full = (
        short
        + " response to Russian provocations and hostile acts.\n\n"
        + "Joint Statement of Ministers following the informal meeting of the Council of the Baltic Sea States and Ukraine in Warsaw."
    )

    class Response:
        def __init__(self, payload):
            self.status_code = 200
            self.text = "ok"
            self._payload = payload

        def json(self):
            return self._payload

    class Client:
        def __init__(self):
            self.urls = []

        def get(self, url, params=None, follow_redirects=True):
            self.urls.append(url)
            if "syndication" in url:
                return Response(
                    {
                        "text": short,
                        "display_text_range": [0, len(short)],
                        "note_tweet": {"id": "note"},
                        "created_at": "2026-11-07T12:21:47.000Z",
                        "user": {"screen_name": "MFAestonia"},
                    }
                )
            return Response(
                {
                    "tweet": {
                        "text": full,
                        "author": {"screen_name": "MFAestonia"},
                        "created_at": "Sat Nov 07 12:21:47 +0000 2026",
                    }
                }
            )

    client = Client()
    post = hydrate_post(client, "2119042631112036463")
    assert post["text"].endswith("Warsaw.")
    assert "hostile acts" in post["text"]
    assert not post["text_truncated"]
    assert any("fxtwitter" in url for url in client.urls)

    class Broken(Client):
        def get(self, url, params=None, follow_redirects=True):
            if "syndication" in url:
                return Response(
                    {
                        "text": short,
                        "note_tweet": {"id": "note"},
                        "created_at": "2026-11-07T12:21:47.000Z",
                        "user": {"screen_name": "MFAestonia"},
                    }
                )
            raise OSError("mirror down")

    cut = hydrate_post(Broken(), "2119042631112036463")
    assert cut["text"] == short
    assert cut["text_truncated"] is True

    class Quiet:
        def detect_language(self, text):
            return "en"

        def translate(self, text, language):
            return None

    draft = draft_from_raw(cut, Quiet())
    assert draft.full_text_unavailable

    finished = "The ceasefire has to hold."

    class ShortOnly:
        def get(self, url, params=None, follow_redirects=True):
            assert "syndication" in url
            return Response(
                {
                    "text": finished,
                    "created_at": "2026-11-07T12:21:47.000Z",
                    "user": {"screen_name": "MFAestonia"},
                }
            )

    kept = hydrate_post(ShortOnly(), "1")
    assert kept["text"] == finished
    assert kept["text_truncated"] is False



