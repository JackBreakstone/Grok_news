from __future__ import annotations

from datetime import datetime, timedelta

from news_agent.models import SourceRef, Statement
from news_agent.rendering.markdown import render_review
from news_agent.runner import run_agent
from news_agent.timeutil import UTC3


def _statement(**kwargs) -> Statement:
    base: dict = {
        "statement_key": "k",
        "event_key": "e",
        "author_label": "Президент, Имя Фамилия",
        "material_type": "A",
        "reliability": "ВЕРОЯТНО",
        "description": "Короткое описание без ссылки.",
        "headline": "Заголовок",
        "quote_original": "Оригинал",
        "quote_translation": "Оригинал",
        "quote_valid": True,
        "language": "ru",
        "statement_time": datetime(2026, 11, 4, 10, 0, tzinfo=UTC3),
        "person_rank": 1,
        "resonance": 1,
        "refs": [
            SourceRef(
                source_name="Источник",
                url="https://example.com/full-story",
                published_at=datetime(2026, 11, 4, 10, 5, tzinfo=UTC3),
                is_base=True,
                is_primary=True,
                outlet_key="example.com",
            )
        ],
    }
    base.update(kwargs)
    return Statement(**base)


def test_russian_original_block_is_omitted_and_service_dash():
    review = render_review(
        [_statement()],
        datetime(2026, 11, 3, 15, 0, tzinfo=UTC3),
        datetime(2026, 11, 4, 15, 0, tzinfo=UTC3),
    )
    assert "ПРЯМАЯ РЕЧЬ (оригинал)" not in review.markdown
    assert "«Оригинал»" in review.markdown
    assert "**Служебное:** —" in review.markdown


def test_type_c_has_no_quotation_marks():
    statement = _statement(
        material_type="C",
        language="en",
        quote_original=None,
        quote_translation=None,
        quote_valid=False,
        paraphrase_original="The office indicated a delay.",
        paraphrase_translation="Офис дал понять, что будет пауза.",
        media_name="Reuters",
        reliability="ПОДТВЕРЖДЕНО",
    )
    review = render_review(
        [statement],
        datetime(2026, 11, 3, 15, tzinfo=UTC3),
        datetime(2026, 11, 4, 15, tzinfo=UTC3),
    )
    speech = review.markdown.split("**ПРЯМАЯ РЕЧЬ (перевод):**", 1)[1].split("**Отсылки:**", 1)[0]
    assert "ПЕРЕСКАЗ: Reuters —" in speech
    assert "«" not in speech
    assert "»" not in speech


def test_empty_period_phrase():
    since = datetime(2026, 11, 3, 15, 0, tzinfo=UTC3)
    until = datetime(2026, 11, 4, 15, 0, tzinfo=UTC3)
    review = render_review([], since, until)
    assert review.empty
    assert review.markdown.startswith("# Обзор [15:00; 03.11.2026 - 15:00; 04.11.2026]")
    assert "За период [15:00; 03.11.2026 - 15:00; 04.11.2026] высказываний, соответствующих правилам отбора, не обнаружено" in review.markdown
    assert "Оглавление" not in review.markdown


def test_highlights_cap_and_additional_context_cap():
    since = datetime(2026, 11, 3, 15, tzinfo=UTC3)
    main = []
    for index in range(12):
        main.append(
            _statement(
                statement_key=f"m{index}",
                event_key=f"m{index}",
                author_label=f"Министр, Лицо {index}",
                description=f"Пункт номер {index} без должности в сводке.",
                statement_time=since + timedelta(hours=index + 1),
                resonance=20 - index,
            )
        )
    context = []
    for index in range(16):
        context.append(
            _statement(
                statement_key=f"c{index}",
                event_key=f"c{index}",
                bucket="context",
                author_label=f"Союзник {index}",
                context_reason="б — страна-союзник вне Европы (США)",
                resonance=16 - index,
                statement_time=since + timedelta(minutes=index + 1),
            )
        )
    review = render_review(main + context, since, since + timedelta(hours=24))
    assert len(review.highlights) == 12
    assert len(review.additional) == 15
    assert "Оглавление" not in review.markdown
    assert "[к разделу](#b1)" in review.markdown
    assert "отброшено пунктов дополнительного контекста" not in review.markdown
    assert "Причина включения" not in review.markdown
    section = review.markdown.split("## Дополнительный контекст", 1)[1]
    assert "https://example.com/full-story" in section
    assert "Цитата (если есть)" not in section


def test_air_force_and_staff_notes_survive_the_context_cap():
    since = datetime(2026, 11, 3, 15, tzinfo=UTC3)
    ordinary = [
        _statement(
            statement_key=f"c{index}",
            event_key=f"c{index}",
            bucket="context",
            author_label=f"Союзник {index}",
            description=f"Короткая заметка номер {index}.",
            resonance=20 - index,
            statement_time=since + timedelta(minutes=index + 1),
        )
        for index in range(16)
    ]
    protected = [
        _statement(
            statement_key="air",
            event_key="air",
            bucket="context",
            context_required=True,
            author_label="Воздушные силы ВСУ",
            description="Реактивный БПЛА мимо Жашкова в направлении Киевской области.",
            resonance=0,
            statement_time=since + timedelta(hours=2),
        ),
        _statement(
            statement_key="staff",
            event_key="staff",
            bucket="context",
            context_required=True,
            author_label="Генеральный штаб ВСУ",
            description="Оперативная информация по состоянию на 22:00.",
            resonance=0,
            statement_time=since + timedelta(hours=3),
        ),
    ]
    review = render_review(ordinary + protected, since, since + timedelta(hours=24))
    assert "Воздушные силы ВСУ" in review.markdown
    assert "Генеральный штаб ВСУ" in review.markdown
    assert "### [" not in review.markdown
    assert len(review.additional) == 17


def test_required_context_keeps_the_message_after_the_author():
    review = render_review(
        [
            _statement(
                statement_key="air",
                event_key="air",
                bucket="context",
                context_required=True,
                author_label="Воздушные силы ВСУ",
                description="Реактивний БпЛА на Херсон.",
                language="uk",
                quote_original="Реактивний БпЛА на Херсон.",
                quote_valid=True,
            )
        ],
        datetime(2026, 11, 5, 5, 54, tzinfo=UTC3),
        datetime(2026, 11, 5, 7, 54, tzinfo=UTC3),
    )
    assert "Реактивний БпЛА на Херсон." in review.markdown
    assert "Воздушные силы ВСУ. Реактивний БпЛА на Херсон." in review.markdown


def test_foreign_prose_stays_out_of_the_file_except_the_original_quote():
    statement = _statement(
        language="en",
        description="The cabinet delayed a new air-defence package.",
        headline="Air defence delay",
        event_type="statement",
        event_place="Brussels",
        quote_original="The cabinet delayed a new air-defence package.",
        quote_translation="Правительство отложило новый пакет по противовоздушной обороне.",
        author_label="Премьер-министр, Имя Фамилия",
    )
    review = render_review(
        [statement],
        datetime(2026, 11, 3, 15, tzinfo=UTC3),
        datetime(2026, 11, 4, 15, tzinfo=UTC3),
    )
    visible = review.markdown.split("<details>", 1)[0]
    assert "cabinet" not in visible.lower()
    assert "Brussels" not in visible
    assert "Air defence" not in visible
    assert "Правительство отложило" in visible
    assert "The cabinet delayed" in review.markdown
    assert "[к разделу](#b1)" in review.markdown


def test_event_group_header_and_archive_sort():
    since = datetime(2026, 11, 3, 15, tzinfo=UTC3)
    lead = _statement(statement_key="1", event_key="summit", author_label="А, Первый", person_rank=1, resonance=2, event_title="Саммит", event_description="Два говорящих на одном саммите.")
    other = _statement(statement_key="2", event_key="summit", author_label="Б, Второй", person_rank=2, resonance=1, statement_time=datetime(2026, 11, 3, 18, tzinfo=UTC3), event_title="Саммит", event_description="Два говорящих на одном саммите.")
    archived = _statement(
        statement_key="3",
        event_key="old",
        author_label="В, Архив",
        is_archive=True,
        statement_time=datetime(2026, 11, 1, 9, tzinfo=UTC3),
        service_notes=["АРХИВ: вне периода"],
    )
    review = render_review([other, archived, lead], since, since + timedelta(hours=24))
    body = review.markdown
    assert body.index("А, Первый") < body.index("Б, Второй")
    assert body.index("Б, Второй") < body.index("В, Архив")
    assert "> Событие: Саммит," in body


def test_two_stage_update_and_dry_run(tmp_path, demo_items):
    db = tmp_path / "agent.sqlite"
    since = datetime(2026, 11, 3, 15, 0, tzinfo=UTC3)
    until = datetime(2026, 11, 4, 15, 0, tzinfo=UTC3)
    zel = [item for item in demo_items if item["item_id"] in {"zel-tg", "zel-official"}]
    dry = run_agent(database=str(db), since=since, until=until, items=zel, llm_mode="mock", dry_run=True)
    assert dry.markdown.count("\n### ") == 1
    assert "https://t.me/V_Zelenskiy_official/9001" in dry.markdown
    assert "Ми фіксуємо пошкодження" in dry.markdown
    from news_agent.storage import Storage

    storage = Storage(db)
    storage.migrate()
    assert storage.count_statements() == 0
    storage.close()
    first = run_agent(database=str(db), since=since, until=until, items=zel[:1], llm_mode="mock")
    assert "Ми фіксуємо пошкодження" not in first.markdown
    second = run_agent(database=str(db), since=since, until=until, items=zel[1:], llm_mode="mock")
    assert "Ми фіксуємо пошкодження" in second.markdown
    assert "ПЕРВИЧНЫЙ ИСТОЧНИК (ОПЕРАТИВНО)" in second.markdown
    storage = Storage(db)
    assert storage.count_statements() == 1
    key_row = storage.conn.execute("SELECT statement_key FROM statements").fetchone()
    assert storage.count_updates(key_row["statement_key"]) >= 1
    storage.close()


def test_same_speech_in_another_case_is_not_printed_again():
    speech = "Европа продолжит военную помощь Украине и не оставит Киев без снарядов в эту зиму."
    inflected = "Европа продолжит военную помощь Украины и не оставит Киев без снарядов в эту зиму."
    statement = _statement(
        person_name="Эммануэль Макрон",
        author_label="Президент Франции, Эммануэль Макрон",
        quote_original=speech,
        quote_translation=speech,
        description="Макрон говорит о военной помощи.",
    )
    review = render_review(
        [statement],
        datetime(2026, 11, 4, 15, tzinfo=UTC3),
        datetime(2026, 11, 4, 18, tzinfo=UTC3),
        priors=[
            {
                "review": "[16:00; 04.11.2026 - 18:00; 04.11.2026]",
                "who": "Президент Франции, Эммануэль Макрон",
                "speech": inflected.lower(),
                "translation": inflected,
                "original": "",
                "event": "",
                "urls": [],
            }
        ],
    )
    assert "Уже было в обзоре [16:00; 04.11.2026 - 18:00; 04.11.2026]." in review.markdown
    assert "ПРЯМАЯ РЕЧЬ" not in review.markdown


def test_a_speech_is_printed_again_when_it_gains_words():
    old = "Европа продолжит военную помощь Украине и не оставит Киев без снарядов в эту зиму."
    new = old + " Сегодня к поставкам добавятся системы противовоздушной обороны."
    statement = _statement(
        person_name="Эммануэль Макрон",
        author_label="Президент Франции, Эммануэль Макрон",
        quote_original=new,
        quote_translation=new,
        description="Макрон добавил к прежней речи поставки противовоздушной обороны.",
    )
    review = render_review(
        [statement],
        datetime(2026, 11, 4, 15, tzinfo=UTC3),
        datetime(2026, 11, 4, 18, tzinfo=UTC3),
        priors=[
            {
                "review": "[16:00; 04.11.2026 - 18:00; 04.11.2026]",
                "who": "Президент Франции, Эммануэль Макрон",
                "speech": old.lower(),
                "translation": old,
                "original": "",
                "event": "",
                "urls": [],
            }
        ],
    )
    assert "системы противовоздушной обороны" in review.markdown
    assert "этих слов не было" in review.markdown
    assert "Уже было" not in review.markdown


def test_fuller_archive_speech_is_not_printed_again():
    short = "Европа продолжит военную помощь Украине и не оставит Киев без снарядов."
    full = (
        "Европа продолжит военную помощь Украине и не оставит Киев без снарядов, "
        "пока идёт война и пока это нужно самому Киеву на поле боя этой зимой."
    )
    statement = _statement(
        person_name="Эммануэль Макрон",
        author_label="Президент Франции, Эммануэль Макрон",
        quote_original=short,
        quote_translation=short,
        description="Короткий пересказ сегодняшней заметки.",
    )
    review = render_review(
        [statement],
        datetime(2026, 11, 4, 15, tzinfo=UTC3),
        datetime(2026, 11, 4, 18, tzinfo=UTC3),
        priors=[
            {
                "review": "[10:00; 03.11.2026 - 12:00; 03.11.2026]",
                "who": "Президент Франции, Эммануэль Макрон",
                "speech": full.lower(),
                "translation": full,
                "original": "",
                "event": "пресс-конференция — Брюссель",
                "urls": [{"name": "Елисейский дворец", "url": "https://www.elysee.fr/macron/rechi"}],
            }
        ],
    )
    assert "ПРЯМАЯ РЕЧЬ" not in review.markdown
    assert "Уже было в обзоре [10:00; 03.11.2026 - 12:00; 03.11.2026]." in review.markdown


def test_different_event_is_not_the_same_speech():
    speech = "Европа продолжит военную помощь Украине и не оставит Киев без снарядов в эту зиму."
    statement = _statement(
        person_name="Эммануэль Макрон",
        author_label="Президент Франции, Эммануэль Макрон",
        quote_original=speech,
        quote_translation=speech,
        event_title="саммит совета",
        event_type="саммит",
        event_place="Брюссель",
    )
    review = render_review(
        [statement],
        datetime(2026, 11, 4, 15, tzinfo=UTC3),
        datetime(2026, 11, 4, 18, tzinfo=UTC3),
        priors=[
            {
                "review": "[10:00; 03.11.2026 - 12:00; 03.11.2026]",
                "who": "Президент Франции, Эммануэль Макрон",
                "speech": speech.lower(),
                "translation": speech,
                "original": "",
                "event": "брифинг в парламенте — Париж",
                "urls": [],
            }
        ],
    )
    assert "ПРЯМАЯ РЕЧЬ" in review.markdown
    assert "Уже было" not in review.markdown
    assert "более полный текст" not in review.markdown


def test_prior_review_file_is_read_with_its_quote(tmp_path):
    from news_agent.rules.repeats import load_prior_speeches

    body = """# Обзор [10:00; 03.11.2026 - 12:00; 03.11.2026]

### [11:00, 03.11.2026] — Президент Франции, Эммануэль Макрон — Помощь

**Событие:** пресс-конференция — Брюссель

**ПРЯМАЯ РЕЧЬ (перевод):**

«Европа продолжит военную помощь Украине и не оставит Киев без снарядов в эту зиму совсем.»

**Отсылки:**

- Елисейский дворец, 11:00, 03.11.2026, UTC+3, https://www.elysee.fr/macron/rechi

**Служебное:** —
"""
    (tmp_path / "old.md").write_text(body, encoding="utf-8")
    (tmp_path / "stenogramma.md").write_text("# Стенограмма\n\n### нет\n", encoding="utf-8")
    records = load_prior_speeches(str(tmp_path))
    assert len(records) == 1
    assert records[0]["who"] == "Президент Франции, Эммануэль Макрон"
    assert "не оставит Киев" in records[0]["translation"]
    assert records[0]["urls"] == [{"name": "Елисейский дворец", "url": "https://www.elysee.fr/macron/rechi"}]
    assert "Брюссель" in records[0]["event"]

