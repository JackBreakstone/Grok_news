from __future__ import annotations

from datetime import datetime

from news_agent.models import Draft
from news_agent.seed import load_catalog
from news_agent.timeutil import UTC3


def test_unknown_channel_is_unconfirmed_not_fake():
    from news_agent.skills.satire_fake import assess_authenticity

    draft = Draft(
        item_id="anon",
        source_name="Срочные новости 24/7",
        url="https://t.me/srochno247/1",
        title="Отставка министра иностранных дел",
        text="Срочно! Министр иностранных дел подал в отставку и улетел на вертолёте. Источник сообщает.",
    )
    verdict = assess_authenticity(draft, load_catalog())
    assert verdict.kind == "НЕ ПОДТВЕРЖДЕНО"
    assert verdict.exclude is True
    assert verdict.line == (
        "Отставка министра иностранных дел — НЕ ПОДТВЕРЖДЕНО: "
        "первоисточник не найден, только анонимный канал (https://t.me/srochno247/1)"
    )
    assert "фейк" not in verdict.line


def test_words_fake_and_source_says_are_not_signs():
    from news_agent.skills.satire_fake import assess_authenticity

    catalog = load_catalog()
    draft = Draft(
        item_id="real",
        source_name="Reuters — мир (RSS нет, только сайт)",
        source_url="https://www.reuters.com/world/",
        url="https://www.reuters.com/world/europe/zelensky-fake",
        title="Зеленский назвал фейком сообщение об отставке",
        text="Источник сообщает, что это неправда и шутка. Зеленский назвал материал фейком.",
        person_name="Владимир Зеленский",
    )
    verdict = assess_authenticity(draft, catalog)
    assert verdict.kind == "ПОДЛИННО"
    assert verdict.exclude is False


def test_satire_label_and_denial_and_two_signs():
    from news_agent.skills.satire_fake import assess_authenticity

    catalog = load_catalog()
    satire = Draft(
        item_id="joke",
        source_name="Reuters — мир (RSS нет, только сайт)",
        source_url="https://www.reuters.com/world/",
        url="https://www.reuters.com/world/humor/1",
        title="Рубрика: Сатира",
        text="Рубрика: Сатира. Министр улетел.",
    )
    verdict = assess_authenticity(satire, catalog)
    assert verdict.kind == "САТИРА"
    assert "сатира, Reuters" in verdict.line

    denied = satire.model_copy(update={"item_id": "denied", "title": "Заявление", "text": "Обычный текст.", "refuted": True})
    assert assess_authenticity(denied, catalog).kind == "ФЕЙК"

    fake_account = Draft(
        item_id="fake",
        source_name="неизвестный",
        url="https://x.com/ZelenskyyUa_official/status/9",
        title="Срочно",
        text="Текст.",
        published_at=datetime(2027, 1, 2, 12, tzinfo=UTC3),
    )
    verdict = assess_authenticity(fake_account, catalog)
    assert verdict.kind == "ФЕЙК"
    assert "поддельный аккаунт" in verdict.line
    assert "дата публикации в будущем" in verdict.line

    one_sign = fake_account.model_copy(
        update={"url": "https://example.com/story", "item_id": "one", "original_url": "https://www.president.gov.ua/news/1"}
    )
    assert assess_authenticity(one_sign, catalog).kind == "НЕ ПОДТВЕРЖДЕНО"


def test_satire_is_in_the_file_and_not_in_the_review(tmp_path):
    from news_agent.runner import run_agent

    review = run_agent(
        database=str(tmp_path / "satire.sqlite"),
        since=datetime(2026, 11, 4, 10, tzinfo=UTC3),
        until=datetime(2026, 11, 4, 18, tzinfo=UTC3),
        items=[
            {
                "item_id": "joke",
                "source_name": "Reuters — мир (RSS нет, только сайт)",
                "source_url": "https://www.reuters.com/world/",
                "url": "https://www.reuters.com/world/humor/macron",
                "title": "Рубрика: Сатира — отставка",
                "text": "Рубрика: Сатира. Министр улетел на вертолёте и это вымысел редакции.",
                "published_at": "2026-11-04T12:00:00+03:00",
            }
        ],
        llm_mode="mock",
    )
    assert "## Найдено, но не включено" in review.markdown
    assert "сатира, Reuters" in review.markdown
    assert "### [" not in review.markdown
    assert review.withheld


def test_speaker_is_not_guessed_and_a_named_answer_is_kept():
    from news_agent.skills.speaker_attribution import attribute_transcript

    people = [
        {"name": "Фридрих Мерц", "aliases": ["Bundeskanzler", "канцлеру", "Мерц", "Merz"]},
        {"name": "Владимир Зеленский", "aliases": ["Selenskyj", "Зеленский", "Volodymyr"]},
    ]
    text = (
        "und deshalb wollen wir der Ukraine weiter helfen. Vielen Dank. "
        "Die erste Frage geht an Christian Meier, ARD. "
        "Herr Bundeskanzler, Herr Präsident, ich habe eine Frage an Präsident Selenskyj: wie weiter? "
        "Thank you for the question. We are ready."
    )
    labeled = attribute_transcript(text, people)
    assert labeled.splitlines()[0].startswith("[говорящий не определён]")
    assert "Ведущий:" in labeled
    assert "[Вопрос журналиста, ARD]" in labeled
    assert any(line.startswith("Зеленский:") for line in labeled.splitlines())
    assert "Volodymyr, we will help." not in labeled
    addressed = attribute_transcript("Volodymyr, we will continue the military aid.", people)
    assert addressed.startswith("[говорящий не определён]")
    assert not addressed.startswith("Зеленский")
    handed = attribute_transcript("Слово предоставляется канцлеру Мерцу. Мы продолжим военную помощь.", people)
    assert "Ведущий:" in handed
    assert "Мерц:" in handed
    kept = attribute_transcript("Мерц: Мы продолжим.\nЗеленский: Дякую.", people)
    assert kept.splitlines()[0].startswith("Мерц:")
    assert kept.splitlines()[1].startswith("Зеленский:")
    switched = attribute_transcript("We continue the aid. Ми продовжуємо допомогу Україні.", people)
    assert "смена языка" in switched


def test_stenogramma_uses_youtube_text_roles_and_russian_order():
    from news_agent.skills.youtube_stenogramma import TranscriptError, fetch_transcript, format_stenogramma, prepare_transcript

    raw = "[00:01] äh Wir leisten military aid. Э-э-э Danke."
    assert "äh" not in prepare_transcript(raw).lower()
    assert "00:01" not in prepare_transcript(raw)
    assert "military aid" in prepare_transcript(raw)
    text = format_stenogramma(
        url="https://www.youtube.com/watch?v=yDhBgSYVt8Y",
        title="Пресс-конференция о military aid",
        transcript="We will continue military aid. Thank you for the question. We are ready.",
        participants=[{"name": "Фридрих Мерц"}, {"name": "Владимир Зеленский"}],
        aired_at=datetime(2025, 12, 15, 18, 30, tzinfo=UTC3),
        kind="пресс-конференции",
        translate=lambda body: "Перевод: " + body,
    )
    head, contents, russian, original = [part for part in text.split("\n\n") if part.strip()]
    assert head.startswith("**Стенограмма пресс-конференции Ф.Мерца и В.Зеленского**")
    assert "(эфир 15 декабря 2025 г., 18.30 мск)" in head
    assert "по оптимизации YouTube — https://www.youtube.com/watch?v=yDhBgSYVt8Y" in head
    assert contents.startswith("Военная помощь Украине")
    assert "Перевод:" in russian
    assert russian.index("Перевод:") < original.index("military aid") or "military aid" in original

    class Page:
        def __init__(self, url, text, status_code=200):
            self.url = url
            self.text = text
            self.status_code = status_code

    class Client:
        def get(self, url, **kwargs):
            if "timedtext" in url:
                return Page(url, "<transcript><text>We will continue military aid today.</text></transcript>")
            if "empty" in url:
                return Page(url, "<html><title>Пусто - YouTube</title></html>")
            return Page(
                url,
                "<html><title>Речь - YouTube</title>"
                '"shortDescription":"коротко","ownerChannelName":"Мерц",'
                '"captionTracks":[{"baseUrl":"https://www.youtube.com/api/timedtext?v=abcdefghijk&lang=de"}],'
                '"publishDate":"2025-12-15"</html>',
            )

    loaded = fetch_transcript("abcdefghijk", client=Client())
    assert loaded["text"] == "We will continue military aid today."
    assert loaded["channel"] == "Мерц"
    try:
        fetch_transcript("https://www.youtube.com/watch?v=emptyempty1", client=Client())
    except TranscriptError as exc:
        assert exc.message == "стенограмма отсутствует"
    else:
        raise AssertionError("missing transcript must be an error")


def test_video_participants_come_only_from_the_title():
    from news_agent.stenogramma_job import video_participants

    found = video_participants("Пресс-конференция Владимира Зеленского", "Офис Президента")
    assert [item["name"] for item in found] == ["Владимир Зеленский"]
    assert video_participants("Emerging technologies and drones", "NATO") == []
