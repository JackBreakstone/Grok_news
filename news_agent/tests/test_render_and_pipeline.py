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
    assert len(review.highlights) == 10
    assert len(review.additional) == 15
    assert "Оглавление" not in review.markdown
    assert "[к разделу](#b1)" in review.markdown
    assert "отброшено пунктов дополнительного контекста" not in review.markdown
    assert "Причина включения" not in review.markdown
    section = review.markdown.split("## Дополнительный контекст", 1)[1]
    assert "https://example.com/full-story" in section
    assert "Цитата (если есть)" not in section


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
    assert "ПЕРВИЧНЫЙ ИСТОЧНИК (ОПЕРАТИВНО)" in dry.markdown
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
