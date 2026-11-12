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
    assert extra is None
    excluded = draft.model_copy(update={"item_id": "lavrov", "country": "Россия", "person_name": "Сергей Лавров"})
    assert uncertain_on_topic(excluded, catalog) is None
    salary = draft.model_copy(
        update={
            "item_id": "salary",
            "title": "РБК-Украина — все новости",
            "text": "После 35 лет зарплатные ожидания кандидатов почти не растут.",
            "description": "После 35 лет зарплатные ожидания кандидатов почти не растут.",
            "topics": ["T-3.38"],
        }
    )
    assert uncertain_on_topic(salary, catalog) is None
    putin = draft.model_copy(
        update={
            "item_id": "putin",
            "person_name": "",
            "country": "",
            "title": "Переговоры",
            "text": "Полное заявление Путина о том, что в случае размещения западных войск в Украине РФ нанесет удары.",
            "description": "Полное заявление Путина о том, что в случае размещения западных войск в Украине РФ нанесет удары.",
            "topics": ["T-3.3"],
        }
    )
    assert uncertain_on_topic(putin, catalog) is None
    cutlets = draft.model_copy(
        update={
            "item_id": "cutlets",
            "source_name": "РБК-Украина — все новости",
            "title": "Нежные котлеты с высоким содержанием белка, которые можно приготовить без масла",
            "text": (
                "РБК-Украина. Нежные котлеты с высоким содержанием белка, которые можно приготовить без масла. "
                "Даже во время отключения света можно приготовить сочные куриные котлеты."
            ),
            "description": "Нежные котлеты с высоким содержанием белка, которые можно приготовить без масла.",
            "topics": ["T-3.35"],
        }
    )
    assert uncertain_on_topic(cutlets, catalog) is None
    from news_agent.rules.engine import evaluate

    statement, reason = evaluate(
        cutlets,
        catalog,
        datetime(2026, 11, 12, 19, 15, tzinfo=UTC3),
        datetime(2026, 11, 12, 20, 23, tzinfo=UTC3),
    )
    assert statement is None
    assert reason != "ok"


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


def test_serial_posts_become_one_speech_and_a_different_caption_stays_apart():
    from news_agent.models import Draft
    from news_agent.rules.engine import evaluate
    from news_agent.rules.speech import mark_serial_parts

    when = datetime(2026, 11, 5, 21, 0, tzinfo=UTC3)

    def post(item_id: str, index: int, total: int, caption: str, body: str):
        text = f"{body}\n{caption} ({index}/{total})"
        return Draft(
            item_id=item_id,
            source_name="Владимир Зеленский",
            source_url="https://t.me/s/V_Zelenskiy_official",
            url=f"https://t.me/V_Zelenskiy_official/{item_id}",
            text=text,
            quote=text,
            quote_valid=True,
            language="uk",
            person_name="Владимир Зеленский",
            material_hint="A",
            published_at=when + timedelta(minutes=index),
        )

    opening = post("21677", 1, 3, "З інтерв’ю ZDF.", "Що означають результати виборів у США для перемовин.")
    middle = post("21678", 2, 3, "З інтерв’ю ZDF.", "Коли Путін захопив Крим, миру не було.")
    closing = post("21679", 3, 3, "З інтерв’ю ZDF.", "«Таурус» — це сенситивна тема для оборони.")
    other = post("21683", 2, 3, "З інтерв’ю для телемарафону «Єдині новини».", "У Брюсселі є всі представники щодо гарантій.")
    marked = mark_serial_parts([middle, other, closing, opening])
    result = stitch_threads(marked)
    zdf = [item for item in result if item.stitched and "ZDF" in (item.text or "")]
    assert len(zdf) == 1
    speech = zdf[0].quote or ""
    assert "результати виборів" in speech
    assert "Путін захопив Крим" in speech
    assert "Таурус" in speech
    assert speech.index("виборів") < speech.index("Крим") < speech.index("Таурус")
    assert zdf[0].quote_valid
    telethon = [item for item in result if "Брюсселі" in (item.text or "")]
    assert len(telethon) == 1
    assert not telethon[0].stitched
    assert "1/3" in (telethon[0].ref_note or "")
    assert "3/3" in (telethon[0].ref_note or "")
    assert "не дописывается" in (telethon[0].ref_note or "")
    statement, reason = evaluate(
        zdf[0],
        load_catalog(),
        datetime(2026, 11, 5, 11, 0, tzinfo=UTC3),
        datetime(2026, 11, 6, 12, 0, tzinfo=UTC3),
    )
    assert statement is not None, reason
    assert "результати виборів" in (statement.quote_original or "")
    assert statement.bucket == "main"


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
    assert "Карта:" not in (speech.ref_note or "")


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


def test_a_quote_with_no_ukraine_and_no_topic_is_dropped():
    from news_agent.models import Draft
    from news_agent.rules.engine import evaluate

    draft = Draft(
        item_id="frieden",
        source_name="The Guardian — раздел «Мир» (RSS)",
        source_url="https://www.theguardian.com/world",
        url="https://www.theguardian.com/world/live/2026/nov/12/ukraine-ceasefire-talks-latest-news-updates",
        title="Ukraine ceasefire talks and Starshield satellite limits",
        text=(
            "Ukraine ceasefire talks continue. Zelensky mentioned Starshield. "
            "Luc Frieden said: I have the privilege of representing 30 millions citizens today,"
        ),
        quote="I have the privilege of representing 30 millions citizens today,",
        quote_valid=True,
        language="en",
        person_name="Люк Фриден",
        material_hint="A",
        topics=["T-3.46"],
        significant=True,
        published_at=datetime(2026, 11, 12, 14, 4, tzinfo=UTC3),
    )
    statement, reason = evaluate(
        draft,
        load_catalog(),
        datetime(2026, 11, 12, 13, 48, tzinfo=UTC3),
        datetime(2026, 11, 12, 17, 0, tzinfo=UTC3),
    )
    assert statement is None
    assert reason == "высказывание не о теме мониторинга"


def test_research_infrastructure_is_not_strikes_on_ukraine():
    from news_agent.models import Draft
    from news_agent.rules.engine import evaluate
    from news_agent.rules.topics import classify_topics, mentions_subject

    speech = (
        "The EU is supporting 48 ambitious research projects exploring a wide range of topics, "
        "from sustainable infrastructure to quantum computing. "
        "Researchers from the EU and associated countries will work together to address major scientific challenges."
    )
    assert "T-3.3" not in classify_topics(speech)
    assert mentions_subject(speech) is False
    assert "T-3.3" in classify_topics("Russia launched missiles at energy infrastructure in Ukraine.")
    draft = Draft(
        item_id="ec-research",
        source_name="Европейская комиссия — Press corner",
        source_url="https://ec.europa.eu/commission/presscorner/home/en",
        url="https://x.com/EU_Commission/status/2120927339475308558",
        title="48 research projects",
        text=speech,
        quote=speech,
        quote_valid=True,
        language="en",
        organ_name="Европейская комиссия",
        material_hint="B",
        published_at=datetime(2026, 11, 12, 20, 10, tzinfo=UTC3),
    )
    statement, reason = evaluate(
        draft,
        load_catalog(),
        datetime(2026, 11, 12, 19, 15, tzinfo=UTC3),
        datetime(2026, 11, 12, 20, 23, tzinfo=UTC3),
    )
    assert statement is None
    assert reason == "высказывание не о теме мониторинга"


def test_highlight_names_the_organ_not_the_link():
    from news_agent.rendering.markdown import _highlight_body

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


def test_a_russian_deputy_minister_is_not_the_dutch_king():
    from news_agent.extraction.people import bind_author, find_person_in_text
    from news_agent.models import Draft
    from news_agent.rules.engine import evaluate, uncertain_on_topic
    from news_agent.rules.who import match_person

    catalog = load_catalog()
    text = (
        "США хотят видеть на саммите G20 в Майами Путина, но Москва примет это решение накануне мероприятия, "
        "заявил замглавы МИД РФ Александр Панкин.\n"
        "«Американская сторона официально пригласила РФ и хотела бы видеть российского лидера. "
        "Российская сторона намерена принять в саммите активное участие», — заявил Панкин."
    )
    found = find_person_in_text(text, catalog.persons)
    assert found is None or found.full_name != "Виллем-Александр"
    assert match_person("Александр Панкин", catalog.persons) is None
    king = match_person("Виллем-Александр", catalog.persons)
    assert king is not None and king.full_name == "Виллем-Александр"
    named = find_person_in_text("Король Виллем-Александр заявил о встрече в Гааге.", catalog.persons)
    assert named is not None and named.full_name == "Виллем-Александр"
    stubb = find_person_in_text("Александр Стубб заявил, что поддержка Украины продолжится.", catalog.persons)
    assert stubb is not None and stubb.full_name == "Александр Стубб"

    draft = Draft(
        item_id="pankin",
        source_name="«Политика Страны» (Страна.ua)",
        source_url="https://t.me/s/stranaua",
        url="https://t.me/stranaua/254100",
        title="«Политика Страны» (Страна.ua)",
        text=text,
        published_at=datetime(2026, 11, 7, 17, 58, tzinfo=UTC3),
    )
    bind_author(draft, catalog)
    assert draft.person_name != "Виллем-Александр"
    assert draft.country == "Россия"
    since = datetime(2026, 11, 7, 16, 33, tzinfo=UTC3)
    until = datetime(2026, 11, 7, 19, 45, tzinfo=UTC3)
    statement, reason = evaluate(draft, catalog, since, until)
    assert statement is None
    assert "исключ" in reason
    assert uncertain_on_topic(draft, catalog) is None


def test_staff_sitrep_and_air_force_never_enter_the_main_file():
    from news_agent.models import Draft
    from news_agent.rules.engine import evaluate, uncertain_on_topic

    catalog = load_catalog()
    since = datetime(2026, 11, 4, 15, 0, tzinfo=UTC3)
    until = datetime(2026, 11, 5, 3, 0, tzinfo=UTC3)
    sitrep = (
        "Оперативна інформація станом на 22:00 04.11.2026 щодо російського вторгнення. "
        "Загалом від початку цієї доби відбулося 179 бойових зіткнень."
    )
    staff, reason = evaluate(
        Draft(
            item_id="staff",
            source_name="Генеральный штаб ВСУ",
            source_url="https://t.me/s/GeneralStaffZSU",
            url="https://t.me/GeneralStaffZSU/42813",
            title="Сводка",
            text=sitrep,
            quote=sitrep,
            quote_valid=True,
            language="uk",
            published_at=datetime(2026, 11, 4, 23, 0, tzinfo=UTC3),
            material_hint="B",
            organ_name="Генеральный штаб ВСУ",
            topics=["T-3.3"],
        ),
        catalog,
        since,
        until,
    )
    assert staff is None
    assert "не учитывается" in reason

    air_text = "Черкащина: реактивний БпЛА повз Жашків у напрямку Київщини."
    air, reason = evaluate(
        Draft(
            item_id="air",
            source_name="Воздушные силы ВСУ",
            source_url="https://t.me/s/kpszsu",
            url="https://t.me/kpszsu/93178",
            title="Повітряна обстановка",
            text=air_text,
            quote=air_text,
            quote_valid=True,
            language="uk",
            published_at=datetime(2026, 11, 5, 2, 42, tzinfo=UTC3),
            material_hint="B",
            organ_name="Воздушные силы ВСУ",
            topics=["T-3.3"],
        ),
        catalog,
        since,
        until,
    )
    assert air is None
    assert "не учитывается" in reason
    from news_agent.models import Draft as _Draft
    assert uncertain_on_topic(
        _Draft(
            item_id="air",
            source_name="Воздушные силы ВСУ",
            source_url="https://t.me/s/kpszsu",
            url="https://t.me/kpszsu/93178",
            title="Повітряна обстановка",
            text=air_text,
            quote=air_text,
            quote_valid=True,
            topics=["T-3.3"],
            description="Реактивный БПЛА курсом на Киев.",
        ),
        catalog,
    ) is None

    speech = "На фронті тримаємо оборону на ключових напрямках і не даємо противнику розширити вклинення."
    named, reason = evaluate(
        Draft(
            item_id="syrskyi",
            source_name="Генеральный штаб ВСУ",
            source_url="https://t.me/s/GeneralStaffZSU",
            url="https://t.me/GeneralStaffZSU/5001",
            title="Syrskyi",
            text=speech,
            quote=speech,
            quote_valid=True,
            language="uk",
            translation="На фронте держим оборону на ключевых направлениях и не даём противнику расширить вклинение.",
            person_name="Александр Сырский",
            published_at=datetime(2026, 11, 4, 16, 41, tzinfo=UTC3),
            statement_at=datetime(2026, 11, 4, 16, 40, tzinfo=UTC3),
            material_hint="A",
            topics=["T-3.2"],
        ),
        catalog,
        since,
        until,
    )
    assert named is not None, reason
    assert named.bucket == "main"


def test_a_news_rail_is_not_a_quote_and_not_a_speaker():
    from news_agent.extraction.people import purge_mixed_speech
    from news_agent.extraction.quotes import drop_news_rail, is_news_listing
    from news_agent.models import Draft
    from news_agent.rules.engine import evaluate
    from news_agent.rules.speech import validate_quote

    article = (
        "Канада заборонятиме в'їзд російським спортсменам.\n"
        "05:22, 05.11.2026\n"
        "Канада в індивідуальному порядку заборонятиме в'їзд, йдеться в заяві Аніти Ананд.\n"
        '"Міністр у справах імміграції заборонятиме вʼїзд спортсменам під національними символами", – йдеться в заяві.\n'
    )
    rail = (
        "04.11.2026 · 14:15\nЧитати\n→\n"
        "У Києві повністю відновили водопостачання – мер\n"
        "Мер Києва Віталій Кличко повідомив про поновлення водопостачання.\n"
        '"У столиці повністю відновили водопостачання. Тиск у водопровідних мережах відновлено."\n'
        "04.11.2026 · 13:46\nЧитати\n→\n"
        "Зеленський після селектору заслухав доповідь.\n"
    )
    page = article + rail
    assert "Кличко" not in drop_news_rail(page)
    mixed = (
        "У столиці повністю відновили водопостачання. "
        "04.11.2026 · 14:15 Читати → Зеленський після селектору. "
        "04.11.2026 · 13:46 Читати"
    )
    assert is_news_listing(mixed)
    assert validate_quote(mixed, page)[0] is False
    draft = Draft(
        item_id="interfax",
        source_name="Интерфакс-Украина — новости",
        source_url="https://interfax.com.ua/",
        url="https://interfax.com.ua/news/general/1231373.html",
        title="Канада заборонятиме в'їзд",
        text=page,
        quote=mixed,
        quote_valid=True,
        language="uk",
        person_name="Віталій Кличко",
        headline="В столице полностью восстановили водоснабжение",
        description=mixed,
        published_at=datetime(2026, 11, 5, 6, 22, tzinfo=UTC3),
        topics=["T-3.45"],
    )
    purge_mixed_speech(draft)
    assert draft.person_name is None
    assert not draft.quote
    statement, reason = evaluate(
        draft,
        load_catalog(),
        datetime(2026, 11, 5, 5, 54, tzinfo=UTC3),
        datetime(2026, 11, 5, 7, 54, tzinfo=UTC3),
    )
    assert statement is None or statement.bucket != "main" or "Кличко" not in (statement.author_label or "")
    assert reason != "ok" or (statement is not None and "водопостав" not in (statement.quote_original or "").lower())


def test_govuk_release_about_ukrainian_drones_stays_and_a_recipe_does_not():
    from news_agent.extraction.people import bind_author
    from news_agent.ingestion.collector import _article_links, _published_from_html
    from news_agent.models import Draft
    from news_agent.rules.engine import evaluate
    from news_agent.timeutil import in_period

    html = """
    <html><head>
      <meta name="govuk:first-published-at" content="2026-11-12T17:07:37+00:00">
    </head><body><p>Ukraine drone makers</p></body></html>
    """
    published = _published_from_html(html)
    assert published is not None
    assert in_period(
        published,
        datetime(2026, 11, 12, 19, 15, tzinfo=UTC3),
        datetime(2026, 11, 12, 20, 23, tzinfo=UTC3),
    ) is True
    listing = """
    <a href="https://www.gov.uk/search/news-and-communications#content">skip</a>
    <a href="https://www.gov.uk/search/news-and-communications.atom">atom</a>
    <a href="https://www.gov.uk/government/news/ukraines-drone-pioneers-bring-battle-tested-tech-and-high-skilled-jobs-to-britain">drones</a>
    """
    links = _article_links(listing, "https://www.gov.uk/search/news-and-communications", 8)
    assert links == [
        "https://www.gov.uk/government/news/ukraines-drone-pioneers-bring-battle-tested-tech-and-high-skilled-jobs-to-britain"
    ]
    catalog = load_catalog()
    speech = (
        "The Department for Business and Trade said Ukrainian drone makers will build unmanned aircraft in Britain. "
        "The announcement brings battle-tested UAV technology and skilled jobs."
    )
    draft = Draft(
        item_id="govuk-drones",
        source_name="GOV.UK — новости и коммуникации",
        source_url="https://www.gov.uk/search/news-and-communications",
        url="https://www.gov.uk/government/news/ukraines-drone-pioneers-bring-battle-tested-tech-and-high-skilled-jobs-to-britain",
        title="Ukraine’s drone pioneers bring battle-tested tech and high-skilled jobs to Britain",
        text=speech,
        published_at=published,
        language="en",
    )
    bind_author(draft, catalog)
    assert draft.material_hint == "B"
    assert draft.organ_name
    assert "Ukrainian drone" in (draft.quote or "")
    statement, reason = evaluate(
        draft,
        catalog,
        datetime(2026, 11, 12, 19, 15, tzinfo=UTC3),
        datetime(2026, 11, 12, 20, 23, tzinfo=UTC3),
    )
    assert statement is not None, reason
    assert statement.material_type == "B"
    assert statement.bucket == "main"
    from news_agent.rules.repeats import same_wording

    footer = (
        " Published 12 November 2026. Accessibility cookies copyright ministry departments guidance "
        "and further website links that every page on this site repeats at the bottom."
    )
    drones = (
        "High-skilled jobs are coming to Britain as Ukrainian drone pioneers UFORCE expand their UK operations. "
        "The company will build unmanned aircraft with technology developed on the frontline and hire local engineers. "
        + footer
    )
    drugs = (
        "European leaders agreed a separate statement on a coalition against illegal drugs and pledged police cooperation "
        "across ports, with no mention of the firm named in the other release. "
        + footer
    )
    assert not same_wording(drones, drugs)
    assert same_wording(drones, drones)

