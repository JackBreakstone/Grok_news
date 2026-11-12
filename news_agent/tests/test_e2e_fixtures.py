from __future__ import annotations

import re
from datetime import datetime

from news_agent.runner import run_agent
from news_agent.timeutil import UTC3

SINCE = datetime(2026, 11, 3, 15, 0, tzinfo=UTC3)
UNTIL = datetime(2026, 11, 4, 15, 0, tzinfo=UTC3)


def _run(tmp_path, demo_items):
    review = run_agent(
        database=str(tmp_path / "demo.sqlite"),
        since=SINCE,
        until=UNTIL,
        items=demo_items,
        llm_mode="mock",
    )
    return review


def test_fixture_review_matches_file_spec(tmp_path, demo_items):
    review = _run(tmp_path, demo_items)
    text = review.markdown
    if "СЕКРЕТНЫЙ-ЛАВРОВ-МАРКЕР" in text or "ЗАПРЕЩЁННЫЙ-КАНАЛ-МАРКЕР" in text:
        raise AssertionError(review.dropped)
    assert text.startswith("# Обзор [15:00; 03.11.2026 - 15:00; 04.11.2026]\n")
    assert "СЕКРЕТНЫЙ-ЛАВРОВ-МАРКЕР" not in text
    assert "ЗАПРЕЩЁННЫЙ-КАНАЛ-МАРКЕР" not in text
    assert "This sentence was never said." not in text
    assert "ЦИТАТА НЕ ПРИВОДИТСЯ" in text
    assert "НЕТ В СПРАВОЧНИКЕ" in text
    assert "Сабина Мюллер" in text
    assert "ПЕРВИЧНЫЙ ИСТОЧНИК (ОПЕРАТИВНО)" in text
    assert "РАСХОЖДЕНИЯ:" in text
    assert "ПОЛНЫЙ ТЕКСТ НЕДОСТУПЕН" in text
    assert "УДАЛЕНО:" in text
    assert "web.archive.org" in text
    assert "АРХИВ:" in text
    assert "пост в Телеграме" in text
    assert "ДАТА ВЫСКАЗЫВАНИЯ НЕ УСТАНОВЛЕНА" not in text
    assert "ВНЕ СПИСКА ТЕМ" in text
    assert "СКЛЕЙКА:" in text
    assert re.search(r"T-3\.1(?!\d)", text) is None
    assert "## Дополнительный контекст" in text
    assert "Оглавление" not in text
    assert "АНОНИМ" in text
    assert "Марко Рубио" in text
    assert "Виталий Кличко" in text
    assert "Марк Карни" in text
    assert "> Событие: Заседание Совета ЕС по иностранным делам," in text
    assert text.count("> Событие:") == 1
    body = text.split("\n### ", 1)[1]
    body = "### " + body

    highlights = text.split("## Главное за период", 1)[1].split("\n### ", 1)[0]
    bullets = [line for line in highlights.splitlines() if line.startswith("- [")]
    main_md = text.split("## Дополнительный контекст", 1)[0]
    assert len(bullets) == len([line for line in main_md.splitlines() if line.startswith("### [")])
    assert "Фон дер Ляйен" in bullets[0]
    assert "Туск" in bullets[1]
    assert "Зеленский" in bullets[2]
    assert "Каллас" in bullets[6]
    assert "Мерц" in bullets[9]
    assert "Макрон" in highlights
    assert "http" not in highlights
    assert "[к разделу](#" in highlights

    assert body.index("Кая Каллас") < body.index("Дональд Туск")
    assert body.index("Михаил Федоров") < body.index("Роберт Бровди")
    assert body.index("Роберт Бровди") < body.index("Петер Мадьяр")

    koretsky = body.split("Сергей Корецкий", 1)[1].split("\n### ", 1)[0]
    assert "ПРЯМАЯ РЕЧЬ (оригинал)" not in koretsky
    assert "Энергетическая система держит удар" in koretsky

    macron = body.split("Эммануэль Макрон", 1)[1].split("\n### ", 1)[0]
    assert "ПРЯМАЯ РЕЧЬ (оригинал)" in macron
    assert "La coalition des volontaires" in macron
    assert "(19:00, UTC+1)" not in macron
    vdl = body.split("Урсула фон дер Ляйен", 1)[1].split("\n### ", 1)[0]
    assert "(17:05, UTC+1)" in vdl
    assert "ПОДТВЕРЖДЕНО" in vdl

    stubb = body.split("Александр Стубб", 1)[1].split("\n### ", 1)[0]
    speech = stubb.split("**ПРЯМАЯ РЕЧЬ (перевод):**", 1)[1].split("**Отсылки:**", 1)[0]
    assert "ПЕРЕСКАЗ: Reuters —" in speech
    assert "«" not in speech
    assert "**Достоверность:** ПОДТВЕРЖДЕНО" in stubb

    zal = body.split("Валерий Залужный", 1)[1].split("\n### ", 1)[0]
    assert "**Достоверность:** ВЕРОЯТНО" in zal
    assert "**Тип материала:** А" in zal

    organ = body.split("МИД Франции —", 1)[1].split("\n### ", 1)[0]
    assert "**Тип материала:** Б" in organ
    assert "Барро" not in organ
    assert "Жан-Ноэль" not in organ

    assert "Александр Сырский" in body
    syr = body.split("Александр Сырский", 1)[1].split("\n### ", 1)[0]
    # Rank is not printed, but the block exists and is not pushed behind archive.
    assert "**Тип материала:** А" in syr

    orpo = body.split("Петтери Орпо", 1)[1].split("\n### ", 1)[0]
    assert "**Тип материала:** В" in orpo
    assert "**Достоверность:** ТРЕБУЕТ ПРОВЕРКИ" in orpo

    anon = text.split("## Дополнительный контекст", 1)[1]
    assert "АНОНИМ" in anon
    anon_block = anon.split("АНОНИМ", 1)[1].split("\n\n", 1)[0]
    assert "«" not in anon_block
    assert "https://" in anon

    rutte = body.split("Марк Рютте", 1)[1].split("\n### ", 1)[0]
    assert "**Достоверность:** ВЕРОЯТНО" in rutte
    assert "Служебное:" in text
    assert review.dropped
    assert any("Лавров" in line or "исключ" in line for line in review.dropped)
