from __future__ import annotations

import re

TOPIC_FRAME = "T-3.1"

TOPICS: list[dict[str, object]] = [
    {"id": "T-3.2", "title": "Ход боевых действий", "keywords": ["фронт", "наступлен", "оборон", "вклинен", "повномасштаб", "вторгнен", "invasion", "frontline", "offensive", "battlefield", "frontlinie", "ligne de front"]},
    {"id": "T-3.3", "title": "Удары по территории Украины и России", "keywords": ["удар", "энергет", "дрон", "бпла", "ракет", "missile", "обстріл", "обстрел", "авіабомб", "авиабомб", "energy infrastructure", "critical infrastructure", "civilian infrastructure", "інфраструктур", "инфраструктур", "strike", "енергет", "luftangriff", "frappe"]},
    {"id": "T-3.4", "title": "Военная помощь Украине", "keywords": ["военн помощ", "військов допомог", "military aid", "пво", "ппо", "air defence", "air defense", "arms", "weapons", "рамштайн", "поставк", "luftverteidigung", "luftabwehr", "défense aérienne"]},
    {"id": "T-3.5", "title": "Механизмы финансирования военной помощи", "keywords": ["purl", "датск", "снарядн", "czech ammunition"]},
    {"id": "T-3.6", "title": "Подготовка военнослужащих ВСУ", "keywords": ["eumam", "обучен", "training mission", "підготовк"]},
    {"id": "T-3.7", "title": "Оборонно-промышленное сотрудничество", "keywords": ["опк", "joint production", "виробництв боєприпас"]},
    {"id": "T-3.8", "title": "Людские ресурсы и участие третьих сторон", "keywords": ["мобилизац", "мобілізац", "наёмник", "north korea", "кндр"]},
    {"id": "T-3.9", "title": "Мирный процесс и переговоры", "keywords": ["переговор", "peace", "ceasefire framework", "мирн", "diplomat", "friedensverhandlung", "pourparlers"]},
    {"id": "T-3.10", "title": "Прекращение огня", "keywords": ["ceasefire", "перемир", "прекращен огн", "режиме тишины", "waffenstillstand", "cessez-le-feu", "cessez le feu"]},
    {"id": "T-3.11", "title": "Гарантии безопасности для Украины", "keywords": ["гарант", "security guarantee", "coalition of the willing", "coalition des volontaires", "коалиц", "sicherheitsgarantie", "garanties de sécurité"]},
    {"id": "T-3.12", "title": "Территориальный вопрос", "keywords": ["крым", "crimea", "territor", "запорожск аэс"]},
    {"id": "T-3.13", "title": "Гуманитарные вопросы конфликта", "keywords": ["гуманитар", "пленн", "prisoner", "humanitarian", "обмен", "humanitär", "humanitaire"]},
    {"id": "T-3.14", "title": "Встречи и контакты лидеров", "keywords": ["spoke with", "телефон", "summit", "саммит", "зустріч", "встречу", "поговорил", "getroffen", "a rencontré"]},
    {"id": "T-3.15", "title": "Санкции против России", "keywords": ["санкц", "sanction", "shadow fleet", "флот", "flotte fantôme", "dual-use", "sanktionen"]},
    {"id": "T-3.16", "title": "Замороженные российские активы", "keywords": ["frozen", "заморож", "asset", "euroclear"]},
    {"id": "T-3.17", "title": "Финансовая и макроэкономическая помощь Украине", "keywords": ["ukraine facility", "бюджетн поддерж", "мвф", "imf"]},
    {"id": "T-3.18", "title": "Восстановление Украины", "keywords": ["восстановлен", "reconstruction", "відбудов"]},
    {"id": "T-3.19", "title": "Торговые отношения с Украиной", "keywords": ["агропродукц", "фермер", "trade preference"]},
    {"id": "T-3.20", "title": "Отказ от российских энергоносителей", "keywords": ["repowereu", "российск газ", "lng", "спг"]},
    {"id": "T-3.21", "title": "Соглашения о ресурсах", "keywords": ["редкозем", "rare earth", "minerals deal"]},
    {"id": "T-3.22", "title": "Вступление Украины в ЕС", "keywords": ["enlargement", "вступлен", "єс", "евроинтеграц", "cluster"]},
    {"id": "T-3.23", "title": "Отношения Украины и НАТО", "keywords": ["nato membership", "членств в нато", "ukraine-nato"]},
    {"id": "T-3.24", "title": "Молдова в контексте конфликта", "keywords": ["молдов", "moldova", "приднестров"]},
    {"id": "T-3.25", "title": "Новая архитектура европейской безопасности", "keywords": ["rearm", "readiness 2030", "verteidigung", "оборонн способн", "5%"]},
    {"id": "T-3.26", "title": "Российская угроза для европейских стран", "keywords": ["eastern flank", "восточн фланг", "deterrence", "сдерживан"]},
    {"id": "T-3.27", "title": "Гибридные угрозы", "keywords": ["гибрид", "hybrid", "кибератак", "cable", "gps"]},
    {"id": "T-3.28", "title": "Пограничные инциденты", "keywords": ["airspace", "повітрян", "пространств", "дрон", "drone", "naruszenie", "border"]},
    {"id": "T-3.29", "title": "Ядерная проблематика", "keywords": ["ядерн", "nuclear"]},
    {"id": "T-3.30", "title": "Белоруссия в контексте конфликта", "keywords": ["беларус", "belarus", "орешник"]},
    {"id": "T-3.31", "title": "Политика США по украинскому вопросу", "keywords": ["trump", "трамп", "white house", "transatlantic"]},
    {"id": "T-3.32", "title": "Позиции Китая, Индии, Турции и Глобального Юга", "keywords": ["china", "india", "türkiye", "global south", "китай", "инди"]},
    {"id": "T-3.33", "title": "Отношения европейских государств с Россией", "keywords": ["диалог с москв", "высылк дипломат", "dialogue with moscow"]},
    {"id": "T-3.34", "title": "Продовольственная безопасность", "keywords": ["зерн", "grain", "продовольств"]},
    {"id": "T-3.35", "title": "Энергетическая безопасность", "keywords": ["energy system", "энергосистем", "електро", "generator", "трансформатор", "енергосистем"]},
    {"id": "T-3.36", "title": "Безопасность судоходства", "keywords": ["black sea", "чёрн мор", "shipping", "судоход"]},
    {"id": "T-3.37", "title": "Миграция и беженцы", "keywords": ["бежен", "refugee", "временн защит"]},
    {"id": "T-3.38", "title": "Влияние конфликта на мировую экономику", "keywords": ["inflation", "инфляц", "supply chain"]},
    {"id": "T-3.39", "title": "Международное право и ответственность", "keywords": ["icc", "мус", "трибунал", "war crime"]},
    {"id": "T-3.40", "title": "Украинская проблематика в международных организациях", "keywords": ["security council", "совбез", "осce", "general assembly"]},
    {"id": "T-3.41", "title": "Информационное противоборство", "keywords": ["дезинформац", "disinformation", "пропаганд"]},
    {"id": "T-3.42", "title": "Внутренняя политика Украины", "keywords": ["военн положен", "антикоррупц", "вибор в україн"]},
    {"id": "T-3.43", "title": "Внутриполитическая борьба в Европе вокруг Украины", "keywords": ["не будет посылать оруж", "nebude posielať", "domestic", "общественн мнен"]},
    {"id": "T-3.44", "title": "Оборонная промышленность Европы", "keywords": ["munition", "munit", "боеприпас", "industrie", "ammunition"]},
    {"id": "T-3.45", "title": "Недопуск россиян к международным соревнованиям", "keywords": ["olympic", "олимп", "спортсмен"]},
    {"id": "T-3.46", "title": "Спутниковая связь", "keywords": ["starlink", "starshield", "супутников", "satellite"]},
]

TOPIC_BY_ID = {str(item["id"]): item for item in TOPICS}
ALLOWED_TOPIC_IDS = set(TOPIC_BY_ID)


def mentions_subject(text: str) -> bool:
    """The statement itself must be about the monitored conflict, not a shared word on the page."""
    return bool(_SUBJECT.search(text or ""))


_SUBJECT = re.compile(
    r"ukrain|україн|украин|росі|росс|russia|russian|кремл|москв|"
    r"(?<![a-zа-яіїєґ])путін|(?<![a-zа-яіїєґ])путин|(?<![a-z])putin(?![a-z])|"
    r"зелен|(?<![a-z])zelens|всу|зсу|нато|\bnato\b|донбас|donbas|крим|crimea|"
    r"санкц|sanction|перемир|ceasefire|обстріл|обстрел|"
    r"\bудар|(?<![a-z])strike|missile|ракет|бпла|\buav\b|шахед|shahed|"
    r"повномасштаб|вторгнен|(?<![a-z])invasion|залізн|railway|"
    r"мобіліз|мобилизац|молдов|moldova|придніст|transnistr|\bрф\b",
    re.IGNORECASE,
)
def topic_title(topic_id: str) -> str:
    item = TOPIC_BY_ID.get(topic_id)
    if not item:
        return topic_id
    return str(item["title"])


def sanitize_topics(topics: list[str] | None) -> list[str]:
    """Drop the monitoring frame T-3.1 and any id outside T-3.2–T-3.46."""
    cleaned: list[str] = []
    for topic in topics or []:
        token = topic.strip()
        if token in ("T-3.1", "О-3.1"):
            continue
        if token in ALLOWED_TOPIC_IDS and token not in cleaned:
            cleaned.append(token)
    return cleaned


def _keyword_in(keyword: str, text: str) -> bool:
    """Hyphen and space are the same boundary: «air-defence» is «air defence»."""
    lowered = (text or "").lower()
    spaced = re.sub(r"[-–—]", " ", lowered)
    token = keyword.lower()
    if token in spaced:
        return True
    if " " in token or "-" in token:
        compact = re.sub(r"[-–—\s]", "", lowered)
        return token.replace(" ", "").replace("-", "") in compact
    return False


def classify_topics(text: str, hinted: list[str] | None = None) -> list[str]:
    hinted_clean = sanitize_topics(hinted)
    if hinted_clean:
        return hinted_clean
    haystack = text or ""
    scored: list[tuple[int, int, str]] = []
    for topic in TOPICS:
        hits = 0
        longest = 0
        for keyword in topic["keywords"]:  # type: ignore[union-attr]
            token = str(keyword)
            if _keyword_in(token, haystack):
                hits += 1
                longest = max(longest, len(token))
        if hits:
            scored.append((hits, longest, str(topic["id"])))
    scored.sort(key=lambda pair: (-pair[0], -pair[1], pair[2]))
    return [topic_id for _, _, topic_id in scored]


def split_main_and_tags(topics: list[str]) -> tuple[str, list[str]]:
    cleaned = sanitize_topics(topics)
    if not cleaned:
        return "", []
    return cleaned[0], cleaned[1:]
