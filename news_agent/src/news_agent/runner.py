from __future__ import annotations

from datetime import datetime

from news_agent.extraction.heuristic import draft_from_raw
from news_agent.extraction.people import bind_author
from news_agent.ingestion.collector import collect_live, load_fixture_items
from news_agent.models import ReviewDocument
from news_agent.nlp.base import MockLLM, NoneLLM
from news_agent.nlp.live import LiveLLM
from news_agent.pipeline import merge_statement, resolve_period
from news_agent.rendering.markdown import render_review
from news_agent.rules.engine import evaluate
from news_agent.rules.speech import stitch_threads
from news_agent.seed import load_catalog
from news_agent.storage import Storage
from news_agent.timeutil import UTC3, parse_dt


def build_llm(mode: str, api_key: str = "", base_url: str = "", model: str = ""):
    if mode == "none":
        return NoneLLM()
    if mode == "live":
        return _CappedLLM(
            LiveLLM(api_key=api_key, base_url=base_url or "https://api.x.ai/v1", model=model or "grok-4"),
            limit=15,
        )
    return MockLLM()


class _CappedLLM:
    """Live translation is capped so one button press cannot stall on the model."""

    def __init__(self, inner, limit: int) -> None:
        self.inner = inner
        self.limit = limit
        self.used = 0

    def detect_language(self, text: str) -> str:
        return self.inner.detect_language(text)

    def classify_topics(self, text: str) -> list[str]:
        return self.inner.classify_topics(text)

    def summarize(self, text: str) -> str:
        return self.inner.summarize(text)

    def translate(self, text: str, source_lang: str) -> str | None:
        if self.used >= self.limit:
            return None
        self.used += 1
        return self.inner.translate(text, source_lang)


def run_agent(
    *,
    database: str,
    since: datetime | None = None,
    until: datetime | None = None,
    items: list[dict] | None = None,
    fixtures_path: str | None = None,
    live: bool = False,
    llm_mode: str = "mock",
    dry_run: bool = False,
    activate_candidates: bool = False,
    api_key: str = "",
    base_url: str = "",
    model: str = "",
    user_agent: str = "news-agent/1.0 (research; respects robots.txt)",
    rps: float = 0.5,
    respect_robots: bool = True,
    x_bearer: str = "",
    now: datetime | None = None,
    on_progress=None,
    stats: dict | None = None,
) -> ReviewDocument:
    start, end = resolve_period(since, until, now=now)
    catalog = load_catalog(activate_candidates=activate_candidates)
    storage = Storage(database)
    storage.migrate()
    if not dry_run:
        storage.sync_catalog(catalog)
    llm = build_llm(llm_mode, api_key=api_key, base_url=base_url, model=model)
    raw_items = list(items or [])
    if fixtures_path:
        raw_items.extend(load_fixture_items(fixtures_path))
    if live and not raw_items:
        import httpx

        with httpx.Client(timeout=18, headers={"User-Agent": user_agent}, follow_redirects=True) as client:
            raw_items.extend(
                collect_live(
                    catalog,
                    client,
                    user_agent,
                    rps,
                    respect_robots,
                    x_bearer,
                    limit=8,
                    since=start,
                    until=end,
                    progress=on_progress,
                    x_api_key=api_key,
                    stats=stats,
                )
            )
    run_id = 0
    if not dry_run:
        run_id = storage.start_run(start, end, dry_run=False, llm_mode=llm_mode)

    drafts = []
    for item in raw_items:
        published = parse_dt(item.get("published_at"))
        if not dry_run:
            storage.save_raw(
                str(item.get("item_id") or item.get("url") or ""),
                str(item.get("source_name") or ""),
                str(item.get("url") or ""),
                str(item.get("title") or ""),
                str(item.get("text") or ""),
                published.isoformat() if published else None,
            )
        drafts.append(draft_from_raw(item, llm))
    for draft in drafts:
        bind_author(draft, catalog)
        if not draft.description:
            draft.description = (llm.summarize(draft.text) or draft.title or "")[:400]
        if not draft.headline:
            draft.headline = (draft.title or draft.description or "Высказывание")[:180]
    drafts = stitch_threads(drafts)
    drafts.sort(key=lambda draft: draft.published_at or draft.statement_at or datetime.min.replace(tzinfo=UTC3))

    produced: dict[str, object] = {}
    dropped: list[str] = []
    for draft in drafts:
        statement, reason = evaluate(draft, catalog, start, end)
        if statement is None:
            dropped.append(f"{draft.item_id}: {reason}")
            continue
        current = produced.get(statement.statement_key)
        if current is None and not dry_run:
            current = storage.get_statement(statement.statement_key)
        merged, updates = merge_statement(current, statement)  # type: ignore[arg-type]
        produced[merged.statement_key] = merged
        if not dry_run:
            storage.save_statement(merged, run_id, updates)

    review = render_review(list(produced.values()), start, end)  # type: ignore[arg-type]
    review.dropped = dropped
    if not dry_run:
        storage.finish_run(run_id, len(raw_items), len(produced), "ok", f"dropped={len(dropped)}")
    storage.close()
    return review
