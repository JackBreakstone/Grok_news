from __future__ import annotations

from datetime import datetime, timedelta, timezone

from news_agent.extraction.quotes import quote_is_substring, shorten_if_over_limit
from news_agent.ingestion.html_fetch import looks_like_paywall
from news_agent.ingestion.robots import RobotsCache
from news_agent.models import PersonRecord, SourceRef, Statement
from news_agent.rules.channels import source_beats
from news_agent.rules.reliability import compute_reliability
from news_agent.rules.sorting import select_highlights, statement_sort_key
from news_agent.rules.speech import stitch_threads
from news_agent.rules.topics import classify_topics, sanitize_topics
from news_agent.rules.traceability import EXPECTED_IDS, RULES
from news_agent.rules.who import effective_rank, is_excluded_country
from news_agent.seed import load_catalog
from news_agent.timeutil import UTC3, to_utc3


def test_uncertain_on_topic_is_context_and_excluded_authors_stay_out():
    from news_agent.models import Draft
    from news_agent.rules.engine import uncertain_on_topic

    catalog = load_catalog()
    source = next(item for item in catalog.sources if item.enabled and not item.is_candidate and item.url)
    draft = Draft(
        item_id="strike",
        source_name=source.name,
        source_url=source.url,
        url=source.url.rstrip("/") + "/strike-story",
        title="Удары по Украине",
        text="Россия нанесла ракетный удар по Украине. Подробности уточняются.",
        language="ru",
        description="Россия нанесла ракетный удар по Украине. Подробности уточняются.",
    )
    extra = uncertain_on_topic(draft, catalog)
    assert extra is not None
    assert extra.bucket == "context"
    assert extra.main_topic
    excluded = draft.model_copy(update={"item_id": "lavrov", "country": "Россия", "person_name": "Сергей Лавров"})
    assert uncertain_on_topic(excluded, catalog) is None


def test_quote_must_be_substring_after_whitespace_normalization():
    source = "He said:\nEurope will   stay."
    assert quote_is_substring("Europe will stay.", source)
    assert not quote_is_substring("Europe will leave.", source)


def test_shorten_uses_mandated_ellipsis_only_past_limit():
    words = ["alpha"] * 3001
    shortened = shorten_if_over_limit(" ".join(words))
    assert "[…]" in shortened
    assert shortened.startswith("alpha")
    assert not shorten_if_over_limit("alpha beta").count("[…]")


def test_topic_frame_is_not_a_tag():
    assert sanitize_topics(["T-3.1", "T-3.4", "T-9.9"]) == ["T-3.4"]
    assert "T-3.1" not in classify_topics("война на Украине", ["T-3.1", "T-3.9"])


def test_special_ranks_and_bosnia_and_exclusion():
    catalog = load_catalog()
    fedorov = next(person for person in catalog.persons if person.full_name == "Михаил Федоров")
    syrskyi = next(person for person in catalog.persons if person.full_name == "Александр Сырский")
    zaluzhnyi = next(person for person in catalog.persons if person.full_name == "Валерий Залужный")
    assert fedorov.rank == 3
    assert effective_rank(fedorov, fedorov.position, fedorov.country_org) == 1
    assert effective_rank(syrskyi, syrskyi.position, syrskyi.country_org) == 1
    assert effective_rank(zaluzhnyi, zaluzhnyi.position, zaluzhnyi.country_org) == 1
    becirovic = PersonRecord(
        full_name="Денис Бечирович",
        country_org="Босния и Герцеговина",
        position="Председатель президиума",
        rank=1,
    )
    assert effective_rank(becirovic, becirovic.position, becirovic.country_org) == 3
    assert is_excluded_country("Россия")
    assert is_excluded_country("Беларусь")
    assert not is_excluded_country("Украина")


def test_official_site_beats_social_post():
    social = {"hierarchy": 3, "is_official_site": False, "is_social": True}
    site = {"hierarchy": 4, "is_official_site": True, "is_social": False}
    assert source_beats(site, social, 10, 100)
    assert not source_beats(social, site, 100, 10)


def test_reliability_matrix():
    def statement(material, refs, quote_valid=True, refuted=False):
        return Statement(
            statement_key="k",
            event_key="e",
            author_label="Автор",
            material_type=material,
            reliability="ТРЕБУЕТ ПРОВЕРКИ",
            quote_valid=quote_valid,
            description="d",
            headline="h",
            refs=refs,
            refuted=refuted,
        )

    primary = SourceRef(source_name="site", url="https://gov.example/a", hierarchy=1, priority=1, is_primary=True, is_official_site=True, is_base=True, outlet_key="gov.example")
    media = SourceRef(source_name="Reuters", url="https://reuters.com/a", hierarchy=5, priority=1, is_media=True, outlet_key="reuters.com")
    media_b = SourceRef(source_name="BBC", url="https://bbc.com/a", hierarchy=6, priority=1, is_media=True, outlet_key="bbc.com")
    assert compute_reliability(statement("A", [primary])) == "ВЕРОЯТНО"
    assert compute_reliability(statement("A", [primary, media])) == "ПОДТВЕРЖДЕНО"
    assert compute_reliability(statement("A", [media, media_b], quote_valid=True)) == "ВЕРОЯТНО"
    assert compute_reliability(statement("A", [media], quote_valid=False)) == "ТРЕБУЕТ ПРОВЕРКИ"
    assert compute_reliability(statement("C", [media, media_b])) == "ПОДТВЕРЖДЕНО"
    assert compute_reliability(statement("C", [media])) == "ТРЕБУЕТ ПРОВЕРКИ"
    assert compute_reliability(statement("A", [primary], refuted=True)) == "ОПРОВЕРГНУТО"


def test_sort_rank_then_resonance_then_time():
    early = datetime(2026, 11, 3, 12, 0, tzinfo=UTC3)
    later = early + timedelta(hours=2)
    low = Statement(statement_key="a", event_key="a", author_label="A", material_type="A", reliability="ВЕРОЯТНО", description="d", headline="h", person_rank=1, resonance=1, statement_time=early)
    hot = Statement(statement_key="b", event_key="b", author_label="B", material_type="A", reliability="ВЕРОЯТНО", description="d", headline="h", person_rank=1, resonance=4, statement_time=later)
    junior = Statement(statement_key="c", event_key="c", author_label="C", material_type="A", reliability="ВЕРОЯТНО", description="d", headline="h", person_rank=3, resonance=9, statement_time=early)
    ordered = sorted([junior, low, hot], key=statement_sort_key)
    assert [item.author_label for item in ordered] == ["B", "A", "C"]
    assert [item.author_label for item in select_highlights([junior, low, hot], limit=10)] == ["B", "A", "C"]


def test_stitch_keeps_distinct_events_apart():
    from news_agent.models import Draft

    first = Draft(item_id="1", source_name="s", url="https://reuters.com/1", text="1/2 Alpha drones crossed.", quote="Alpha drones crossed.", language="en", person_name="A", event_key="one", thread_index=1, thread_total=2, material_hint="A")
    second = Draft(item_id="2", source_name="s", url="https://reuters.com/2", text="2/2 Beta tracked them.", quote="Beta tracked them.", language="en", person_name="A", event_key="one", thread_index=2, thread_total=2, material_hint="A")
    other = Draft(item_id="3", source_name="s", url="https://reuters.com/3", text="Other day words here.", quote="Other day words here.", language="en", person_name="A", event_key="two", thread_index=1, thread_total=2, material_hint="A")
    result = stitch_threads([second, other, first])
    keys = [draft.event_key for draft in result]
    assert keys.count("one") == 1
    assert "two" in keys
    stitched = next(draft for draft in result if draft.event_key == "one")
    assert "Alpha drones crossed." in (stitched.quote or "")
    assert "Beta tracked them." in (stitched.quote or "")
    assert stitched.quote_valid


def test_paywall_and_robots():
    assert looks_like_paywall(402, "hello")
    assert looks_like_paywall(200, "<div>Subscribe to continue reading</div>")
    assert not looks_like_paywall(200, "<p>Full public statement.</p>")

    class Fake:
        def __init__(self, body):
            self.body = body

        def __call__(self, url):
            return self.body

    robots = RobotsCache("news-agent", respect=True)
    allowed = robots.allowed("https://example.com/news", fetcher=Fake("User-agent: *\nAllow: /"))
    robots._parsers.clear()
    blocked = RobotsCache("news-agent", respect=True).allowed(
        "https://example.com/news",
        fetcher=Fake("User-agent: *\nDisallow: /"),
    )
    assert allowed
    assert not blocked


def test_every_rule_maps_to_an_importable_symbol():
    import importlib

    assert list(RULES) == EXPECTED_IDS

    def resolve(target: str):
        parts = target.split(".")
        for index in range(len(parts), 0, -1):
            name = ".".join(parts[:index])
            try:
                module = importlib.import_module(name)
            except ModuleNotFoundError:
                continue
            obj = module
            for part in parts[index:]:
                obj = getattr(obj, part)
            return obj
        raise ImportError(target)

    for rule_id, target in RULES.items():
        assert resolve(target) is not None, rule_id
    assert to_utc3(datetime(2026, 11, 4, 12, 0, tzinfo=timezone.utc)).hour == 15


def test_reconstruction_keeps_only_words_that_have_an_address():
    from news_agent.models import Draft
    from news_agent.rules.reconstruct import reconstruct_quotes
    from news_agent.seed import load_catalog

    short = Draft(
        item_id="short",
        source_name="Владимир Зеленский",
        source_url="https://x.com/ZelenskyyUa",
        url="https://x.com/ZelenskyyUa/status/1",
        text="Сьогодні знову були удари по енергетиці.",
        quote="Сьогодні знову були удари по енергетиці.",
        person_name="Владимир Зеленский",
        material_hint="A",
        hierarchy_hint="post",
        event_key="energy",
        published_at=datetime(2026, 11, 3, 21, 12, tzinfo=UTC3),
    )
    full = Draft(
        item_id="full",
        source_name="Президент Украины — все новости (RSS)",
        source_url="https://www.president.gov.ua/rss/news/all.rss",
        url="https://www.president.gov.ua/news/energy",
        text="Сьогодні знову були удари по енергетиці. Потрібні додаткові системи ППО.",
        quote="Сьогодні знову були удари по енергетиці. Потрібні додаткові системи ППО.",
        person_name="Владимир Зеленский",
        material_hint="A",
        hierarchy_hint="transcript",
        event_key="energy",
        published_at=datetime(2026, 11, 3, 22, 10, tzinfo=UTC3),
    )
    other_day = full.model_copy(
        update={
            "item_id": "next",
            "quote": "Сьогодні знову були удари по енергетиці. Це вже інший день і інша промова про допомогу.",
            "text": "Сьогодні знову були удари по енергетиці. Це вже інший день і інша промова про допомогу.",
            "published_at": datetime(2026, 11, 4, 22, 10, tzinfo=UTC3),
            "url": "https://www.president.gov.ua/news/next",
        }
    )
    other_event = short.model_copy(
        update={"item_id": "peace", "event_key": "peace", "url": "https://x.com/ZelenskyyUa/status/2"}
    )
    paraphrase = Draft(
        item_id="retell",
        source_name="Reuters — мир (RSS нет, только сайт)",
        source_url="https://www.reuters.com/world/",
        url="https://www.reuters.com/world/europe/retell",
        text="Зеленский сказал, что удары продолжились и союзники должны поторопиться с решением.",
        paraphrase="Зеленский сказал, что удары продолжились и союзники должны поторопиться с решением.",
        person_name="Владимир Зеленский",
        material_hint="C",
        event_key="energy",
        published_at=datetime(2026, 11, 3, 22, 30, tzinfo=UTC3),
    )
    conflict = Draft(
        item_id="conflict",
        source_name="Владимир Зеленский",
        source_url="https://x.com/ZelenskyyUa",
        url="https://x.com/ZelenskyyUa/status/9",
        text="Совсем другая формулировка про зерно и порты, без повтора прежней речи.",
        quote="Совсем другая формулировка про зерно и порты, без повтора прежней речи.",
        person_name="Владимир Зеленский",
        material_hint="A",
        hierarchy_hint="post",
        event_key="energy",
        published_at=datetime(2026, 11, 3, 22, 40, tzinfo=UTC3),
    )
    result = reconstruct_quotes([short, full, other_day, other_event, paraphrase, conflict], load_catalog())
    speech = next(item for item in result if item.item_id == "full")
    assert speech.quote == full.quote
    assert "ППО" in speech.quote
    assert any(row["url"] == short.url for row in speech.source_map)
    assert "[…]" not in (speech.quote or "")
    assert any(item.item_id == "next" for item in result)
    assert any(item.item_id == "peace" for item in result)
    assert any(item.item_id == "retell" and item.material_hint == "C" and not item.quote for item in result)
    assert any(item.item_id == "conflict" for item in result)
    assert "Карта:" in (speech.ref_note or "")


def test_nato_is_not_nosatyi_and_office_names_the_country():
    from news_agent.extraction.people import bind_author
    from news_agent.models import Draft
    from news_agent.rules.engine import evaluate
    from news_agent.rules.who import format_author, match_person, qualify_position
    from news_agent.rendering.markdown import _highlight_body
    from news_agent.models import Statement

    catalog = load_catalog()
    assert match_person("НАТО", catalog.persons) is None
    assert match_person("Анатолий Носатый", catalog.persons).full_name == "Анатолий Носатый"
    assert (
        format_author(qualify_position("Министр обороны", "Молдова"), "Анатолий Носатый")
        == "Министр обороны Молдавии, Анатолий Носатый"
    )
    assert qualify_position("Председатель Европейской комиссии", "ЕС") == "Председатель Европейской комиссии"
    assert qualify_position("Президент", "Украина") == "Президент Украины"

    nato = Draft(
        item_id="nato",
        source_name="НАТО",
        source_url="https://x.com/NATO",
        url="https://x.com/NATO/status/2118012922463138267",
        title="NATO",
        text=(
            "Emerging technologies such as drones and autonomous systems are changing the future of warfare. "
            "NATO is accelerating their adoption to ensure it has the capabilities needed to protect our one billion people."
        ),
        published_at=datetime(2026, 11, 4, 19, 10, tzinfo=UTC3),
        language="en",
    )
    bind_author(nato, catalog)
    assert nato.person_name is None
    assert nato.organ_name == "НАТО"
    assert nato.material_hint == "B"

    commission = Draft(
        item_id="ec",
        source_name="Европейская комиссия — Press corner",
        source_url="https://ec.europa.eu/commission/presscorner/home/en",
        url="https://ec.europa.eu/commission/presscorner/detail/en/statement_26_2348",
        title="Statement",
        text=(
            "Statement. Brussels, 4 November 2026. Today the European Commission held talks "
            "as part of ongoing efforts to secure a sustainable peace for Ukraine."
        ),
        published_at=datetime(2026, 11, 4, 16, 30, tzinfo=UTC3),
        language="en",
    )
    bind_author(commission, catalog)
    assert commission.person_name is None
    assert commission.organ_name == "Европейская комиссия"
    assert commission.material_hint == "B"
    statement, reason = evaluate(
        commission,
        catalog,
        datetime(2026, 11, 4, 15, 0, tzinfo=UTC3),
        datetime(2026, 11, 4, 22, 0, tzinfo=UTC3),
    )
    assert statement is not None, reason
    assert statement.bucket == "main"
    assert statement.material_type == "B"
    assert statement.author_label == "Европейская комиссия"

    line = _highlight_body(
        Statement(
            statement_key="n",
            event_key="n",
            author_label="НАТО",
            material_type="B",
            reliability="ВЕРОЯТНО",
            description="Новые технологии, такие как дроны, меняют ведение войны. НАТО ускоряет их внедрение.",
            headline="Технологии",
            event_place="",
        )
    )
    assert line.startswith("НАТО заявляет.")
    assert "дроны" in line
    assert "http" not in line

