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
