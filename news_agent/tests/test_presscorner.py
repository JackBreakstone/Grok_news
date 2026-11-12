from news_agent.extraction.quotes import drop_site_menu, is_cut_off
from news_agent.ingestion.html_fetch import presscorner_api_url, presscorner_statement
from news_agent.rules.speech import validate_quote


def test_a_teaser_is_not_a_finished_speech():
    teaser = "On 12 and 13 November, the European Commission, ..."
    assert is_cut_off(teaser)
    ok, reason = validate_quote(teaser, teaser)
    assert ok is False
    assert "ПОЛНЫЙ ТЕКСТ НЕДОСТУПЕН" in reason
    assert is_cut_off("The meeting ended.") is False


def test_the_ukraine_item_is_taken_whole_from_the_bulletin():
    html = """
    <p><strong><u>Commission to advance Ukraine's recovery at the EU-Ukraine Investment Conference</u></strong></p>
    <p>On 12 and 13 November, the European Commission, together with Ukrainian authorities, will host the conference in Warsaw.</p>
    <p>The conference will be opened by Commissioner Kos.</p>
    <p><strong><u>Commission clears an unrelated acquisition</u></strong></p>
    <p>The Commission has approved the purchase of a hose maker. Nothing here concerns the war.</p>
    """
    teaser = "Commission to advance Ukraine's recovery at the EU-Ukraine Investment Conference On 12 and 13 November, the European Commission, ..."
    text = presscorner_statement(html, teaser)
    assert "together with Ukrainian authorities, will host the conference in Warsaw" in text
    assert "opened by Commissioner Kos" in text
    assert "hose maker" not in text
    assert not text.strip().endswith("...")
    assert (
        presscorner_api_url("https://ec.europa.eu/commission/presscorner/detail/en/mex_26_2411")
        == "https://ec.europa.eu/commission/presscorner/api/documents?reference=mex/26/2411&language=en"
    )


def test_a_site_menu_is_not_the_statement():
    page = """| Ministerul
Skip to main content
Guvernul Republicii Moldova
Search form
Căutare
Minister
Mihai Popșoi a discutat cu o delegație parlamentară lituaniană despre consolidarea relațiilor bilaterale și parcursul european al Republicii Moldova
12 noiembrie 2026, Chișinău – Viceprim-ministrul Mihai Popșoi a avut o întrevedere cu delegația Lituaniei.
Ministrul a reiterat solidaritatea Republicii Moldova cu Ucraina.
Agenda
There are no items yet.
Copyright © 2026.
"""
    text = drop_site_menu(page)
    assert text.startswith("Mihai Popșoi a discutat")
    assert "Skip to main content" not in text
    assert "Search form" not in text
    assert "solidaritatea Republicii Moldova cu Ucraina" in text
    assert "Copyright" not in text
    assert drop_site_menu("The minister said the corridor stays open.") == "The minister said the corridor stays open."


def test_a_cookie_banner_is_not_the_statement():
    page = """50 world leaders will meet
A notice about cookies
This website uses cookies to collect information about how you use this site. This information is used to make the website work as well as possible.
Accept all cookies
menu
Taoiseach Micheál Martin today hosts the ninth summit of the European Political Community and said Ireland will keep supporting Ukraine through Russia's war of aggression.
"""
    text = drop_site_menu(page)
    assert "notice about cookies" not in text.lower()
    assert "supporting Ukraine" in text
    assert text.startswith("Taoiseach")


def test_a_repost_of_the_same_speech_is_one_section():
    from datetime import datetime

    from news_agent.models import Draft
    from news_agent.runner import _fold_same_speech
    from news_agent.timeutil import UTC3

    speech = (
        "Були доповіді міністра оборони. Наші підрозділи фіксують збої Starshield "
        "на рівні 161 кілометр на годину вздовж лінії фронту."
    )
    when = datetime(2026, 11, 12, 12, 3, tzinfo=UTC3)
    own = Draft(
        item_id="1",
        source_name="Зеленский",
        url="https://x.com/a",
        text=speech,
        quote=speech,
        quote_valid=True,
        person_name="Владимир Зеленский",
        published_at=when,
    )
    copy = Draft(
        item_id="2",
        source_name="Минобороны",
        url="https://t.me/mod",
        text=speech,
        quote=speech,
        quote_valid=True,
        organ_name="Минобороны",
        published_at=when.replace(minute=12),
    )
    english = Draft(
        item_id="3",
        source_name="Guardian",
        url="https://guardian.example/star",
        text="Systematic speed restrictions are being imposed on Starshield, limiting it to 161 kilometers per hour across the front.",
        quote="Systematic speed restrictions are being imposed on Starshield, limiting it to 161 kilometers per hour across the front.",
        quote_valid=True,
        person_name="Владимир Зеленский",
        published_at=when.replace(hour=13),
    )
    other = Draft(
        item_id="4",
        source_name="Зеленский",
        url="https://x.com/b",
        text="Совсем другое заявление о переговорах в Дублине и о помощи Европе Украине зимой этого года.",
        quote="Совсем другое заявление о переговорах в Дублине и о помощи Европе Украине зимой этого года.",
        quote_valid=True,
        person_name="Владимир Зеленский",
        published_at=when.replace(hour=15),
    )
    folded = _fold_same_speech([own, copy, english, other])
    urls = {item.url for item in folded}
    assert urls == {"https://x.com/a", "https://x.com/b"}
    base = next(item for item in folded if item.url == "https://x.com/a")
    assert {ref["url"] for ref in base.sibling_refs} == {"https://t.me/mod", "https://guardian.example/star"}


def test_a_russian_sentence_with_a_long_link_is_still_russian():
    from news_agent.nlp.base import detect_language
    from news_agent.rendering.markdown import prose_is_russian

    text = (
        "Финляндия вносит вклад в восстановление Украины через программу SISU. Пресс-релиз "
        "https://um.fi/aktuellt/-/asset_publisher/gc654PySnjTX/content/suomi-vahvistaa-ukrainan-jalleenrakennusta-sisu-ohjelmalla"
    )
    assert detect_language(text) == "ru"
    assert prose_is_russian(text)


def test_a_media_article_keeps_the_link_to_the_original():
    from news_agent.ingestion.html_fetch import cited_primary_links

    html = (
        "<html><body><p>The minister spoke in Dublin.</p>"
        "<a href=\"https://x.com/kajakallas/status/2120871809247568162\">post</a>"
        "<a href=\"https://www.theguardian.com/world/live/other\">same site</a>"
        "</body></html>"
    )
    links = cited_primary_links(html, "https://www.theguardian.com/world/story")
    assert links == ["https://x.com/kajakallas/status/2120871809247568162"]


def test_overlapping_media_fragments_are_joined_without_new_words():
    from news_agent.extraction.quotes import join_overlapping

    opening = (
        "Европа продолжит военную помощь Украине пока идёт война и пока это нужно Киеву зимой"
    )
    closing = (
        "пока идёт война и пока это нужно Киеву зимой и весной поставки снарядов не остановятся"
    )
    joined = join_overlapping(opening, [closing])
    assert "весной поставки снарядов не остановятся" in joined
    assert "Европа продолжит" in joined
    assert "зерно" not in join_overlapping(opening, ["совсем другие слова про зерно и порты без общего хвоста"])
