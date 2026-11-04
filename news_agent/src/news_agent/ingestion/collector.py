from __future__ import annotations

import json
from pathlib import Path

from news_agent.ingestion.html_fetch import RateLimiter, html_to_text, looks_like_paywall
from news_agent.ingestion.robots import RobotsCache
from news_agent.ingestion.rss import parse_feed
from news_agent.ingestion.social import fetch_x_posts, parse_public_telegram
from news_agent.models import Catalog, SourceRecord


def iter_registry_sources(catalog: Catalog):
    """O-3.1. Active registry rows, plus candidates only when the flag is on."""
    for source in catalog.sources:
        if source.is_candidate and not catalog.activate_candidates:
            continue
        if not source.enabled and not (source.is_candidate and catalog.activate_candidates):
            continue
        yield source


def _looks_like_feed(url: str) -> bool:
    lowered = url.lower()
    return lowered.endswith(".xml") or "/rss" in lowered or "format=rss" in lowered or "feeds/" in lowered


def load_fixture_items(path: str) -> list[dict]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def collect_live(catalog: Catalog, client, user_agent: str, rps: float, respect_robots: bool, x_bearer: str, limit: int) -> list[dict]:
    robots = RobotsCache(user_agent, respect=respect_robots)
    limiter = RateLimiter(rps)
    items: list[dict] = []
    for source in iter_registry_sources(catalog):
        batch = _collect_source(source, client, robots, limiter, x_bearer, limit)
        items.extend(batch)
    return items


def _collect_source(source: SourceRecord, client, robots: RobotsCache, limiter: RateLimiter, x_bearer: str, limit: int) -> list[dict]:
    target = source.rss_url or source.url
    if not target:
        return []
    if "x.com/" in source.url and not source.rss_url:
        handle = source.url.rstrip("/").split("/")[-1]
        if not x_bearer:
            return []
        limiter.wait(source.url)
        posts = fetch_x_posts(handle, x_bearer, client)
        for post in posts:
            post["source_name"] = source.name
            post["source_url"] = source.url
        return posts[:limit]
    if not robots.allowed(target, fetcher=lambda url: _get_text(client, url)):
        return []
    limiter.wait(target)
    response = client.get(target, headers={"User-Agent": robots.user_agent}, follow_redirects=True)
    body = response.text
    if looks_like_paywall(response.status_code, body):
        return [
            {
                "item_id": target,
                "source_name": source.name,
                "source_url": source.url,
                "url": target,
                "title": source.name,
                "text": "",
                "published_at": None,
                "analysis": {"full_text_unavailable": True, "description": "Полный текст недоступен без обхода paywall."},
            }
        ]
    if source.rss_url or _looks_like_feed(target):
        return parse_feed(body, source.name, source.url)[:limit]
    if "t.me/" in target and "/s/" in target:
        return parse_public_telegram(body, source.name, source.url, target)[:limit]
    text = html_to_text(body)
    return [
        {
            "item_id": target,
            "source_name": source.name,
            "source_url": source.url,
            "url": str(response.url),
            "title": source.name,
            "text": text,
            "published_at": None,
        }
    ]


def _get_text(client, url: str) -> str:
    response = client.get(url, follow_redirects=True)
    return response.text
