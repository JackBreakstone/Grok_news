from __future__ import annotations

import json
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx

from news_agent.ingestion.google_news import recover_open_copy
from news_agent.ingestion.html_fetch import (
    RateLimiter,
    cited_primary_links,
    fetch_presscorner_statement,
    html_to_text,
    looks_like_paywall,
    strip_html,
)
from news_agent.ingestion.robots import RobotsCache
from news_agent.ingestion.rss import parse_feed
from news_agent.ingestion.social import fetch_x_posts, parse_public_telegram
from news_agent.ingestion.x_live import posts_for_handles
from news_agent.models import Catalog, SourceRecord
from news_agent.timeutil import in_period, parse_dt, to_utc3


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


def x_handle(source: SourceRecord) -> str:
    url = source.url or ""
    if "x.com/" not in url and "twitter.com/" not in url:
        return ""
    handle = url.rstrip("/").split("/")[-1]
    if handle.startswith("@"):
        handle = handle[1:]
    if not handle or handle.lower() in {"home", "share", "intent", "i", "search"}:
        return ""
    return handle


def _note_failure(book: dict, name: str, exc: BaseException) -> None:
    with _FAIL_LOCK:
        book["failed"] = int(book.get("failed", 0)) + 1
        names = book.setdefault("failed_names", [])
        names.append(f"{name}: {type(exc).__name__}")


_FAIL_LOCK = threading.Lock()


def _in_window(published, since, until) -> bool:
    if since is None or until is None:
        return True
    return in_period(published, since, until) is True


def _registry_feed_allowed(robots: RobotsCache, url: str, client) -> bool:
    host = urlparse(url).netloc
    # The registry stores Google News RSS as the feed, and paywall recovery uses the same public search.
    if host.endswith("news.google.com") and "/rss" in url:
        return True
    return robots.allowed(url, fetcher=lambda target: _get_text(client, target))


def collect_live(
    catalog: Catalog,
    client,
    user_agent: str,
    rps: float,
    respect_robots: bool,
    x_bearer: str,
    limit: int,
    *,
    since=None,
    until=None,
    progress=None,
    x_api_key: str = "",
    stats: dict | None = None,
) -> list[dict]:
    robots = RobotsCache(user_agent, respect=respect_robots)
    limiter = RateLimiter(rps)
    from news_agent.skills.source_router import sources_in_route_order

    sources = sources_in_route_order(catalog)
    cap = os.environ.get("NEWS_AGENT_SOURCE_CAP")
    if cap and cap.isdigit():
        sources = sources[: int(cap)]
    x_sources = [source for source in sources if x_handle(source)]
    web_sources = [source for source in sources if not x_handle(source)]
    bucket: list[dict] = []
    done = 0
    total = len(sources)
    gate = threading.Lock()
    book = stats if stats is not None else {}
    book.setdefault("checked", 0)
    book.setdefault("failed", 0)
    book.setdefault("failed_names", [])
    book.setdefault("recovered", 0)
    book.setdefault("google_news", 0)
    book.setdefault("google_news_cap", 25)

    def mark(name: str, batch: list[dict]) -> None:
        nonlocal done
        with gate:
            bucket.extend(batch)
            done += 1
            book["checked"] = done
            book.setdefault("opened", []).append({"name": name, "items": len(batch)})
            snapshot = done
            current = len(bucket)
        if progress:
            progress(snapshot, total, name, current)

    def one_web(source: SourceRecord) -> None:
        try:
            batch = _collect_web(source, client, robots, limiter, _fetch_limit(source, limit), since, until, book, user_agent)
        except Exception as exc:
            batch = []
            _note_failure(book, source.name, exc)
        mark(source.name, batch)

    def run_x() -> None:
        groups = [x_sources[index : index + 8] for index in range(0, len(x_sources), 8)]
        found: dict[str, list[dict]] = {}
        if x_api_key and since is not None and until is not None:
            for group in groups:
                handles = [x_handle(source) for source in group]
                try:
                    posts = posts_for_handles(x_api_key, client, handles, since, until)
                except Exception as exc:
                    posts = []
                    _note_failure(book, "X: " + ", ".join(handles), exc)
                for post in posts:
                    found.setdefault(post["handle"].lower(), []).append(post)
                for source in group:
                    mark(source.name, _decorate_posts(found.get(x_handle(source).lower(), []), source, limit))
            return
        for source in x_sources:
            batch: list[dict] = []
            if x_bearer:
                try:
                    limiter.wait(source.url)
                    posts = fetch_x_posts(x_handle(source), x_bearer, client)
                    batch = _decorate_posts(posts, source, limit)
                except Exception as exc:
                    batch = []
                    _note_failure(book, source.name, exc)
            mark(source.name, batch)

    workers = 6 if len(web_sources) > 1 else 1
    with ThreadPoolExecutor(max_workers=workers) as pool:
        pending = [pool.submit(run_x)]
        pending.extend(pool.submit(one_web, source) for source in web_sources)
        for future in as_completed(pending):
            future.result()
    return bucket


def _fetch_limit(source: SourceRecord, base: int) -> int:
    """Wires publish more items than a person's own account. Priority-1 media is read further."""
    if (source.source_type or "").strip() == "СМИ":
        return max(base, 16 if source.priority <= 1 else 12)
    return base


def _decorate_posts(posts: list[dict], source: SourceRecord, limit: int) -> list[dict]:
    items = []
    for post in posts[:limit]:
        items.append(
            {
                "item_id": post.get("item_id") or post.get("url"),
                "source_name": source.name,
                "source_url": source.url,
                "url": post.get("url") or source.url,
                "title": post.get("title") or source.name,
                "text": post.get("text") or "",
                "published_at": post.get("published_at"),
                "text_truncated": bool(post.get("text_truncated")),
            }
        )
    return items


def _collect_web(source, client, robots, limiter, limit, since, until, stats, user_agent) -> list[dict]:
    target = source.rss_url or source.url
    if not target:
        return []
    if "t.me/" in (source.url or target):
        return _telegram(source, client, robots, limiter, limit, since, until, user_agent)
    if not _registry_feed_allowed(robots, target, client):
        return []
    limiter.wait(target)
    response = _get_retry(client, target, user_agent)
    body = response.text
    final_url = str(response.url)
    if looks_like_paywall(response.status_code, body):
        recovered = recover_open_copy(
            client,
            robots,
            limiter,
            {
                "item_id": target,
                "source_name": source.name,
                "source_url": source.url,
                "url": final_url,
                "title": source.name,
                "text": "",
                "published_at": None,
            },
            stats,
        )
        return [recovered] if recovered and _in_window(parse_dt(recovered.get("published_at")), since, until) else []
    if source.rss_url or _looks_like_feed(target) or _body_is_feed(body):
        return _expand_feed(parse_feed(body, source.name, source.url), client, robots, limiter, limit, since, until, stats, user_agent, source)
    discovered = _discover_rss(body, final_url)
    if discovered and _registry_feed_allowed(robots, discovered, client):
        limiter.wait(discovered)
        feed = client.get(discovered, headers={"User-Agent": user_agent}, follow_redirects=True)
        items = _expand_feed(
            parse_feed(feed.text, source.name, source.url),
            client,
            robots,
            limiter,
            limit,
            since,
            until,
            stats,
            user_agent,
            source,
        )
        if items:
            return items
    return _linked_articles(body, final_url, source, client, robots, limiter, limit, since, until, stats, user_agent)


_TELEGRAM_PAGES = 6
_TELEGRAM_WINDOW_CAP = 40


def _telegram_page_url(source) -> str:
    url = (source.url or "").split("?")[0].rstrip("/")
    if "t.me/" in url and "/s/" not in url:
        url = "https://t.me/s/" + url.rstrip("/").split("/")[-1]
    return url


def _telegram_post_id(item: dict) -> int | None:
    tail = str(item.get("url") or "").rstrip("/").split("/")[-1]
    return int(tail) if tail.isdigit() else None


def _telegram(source, client, robots, limiter, limit, since, until, user_agent) -> list[dict]:
    url = _telegram_page_url(source)
    if not url or not _registry_feed_allowed(robots, url, client):
        return []
    items: list[dict] = []
    seen: set[str] = set()
    before: int | None = None
    # One screen is not the period. With a window, walk older pages until the
    # clock falls before `since`, and do not stop at the first `limit` hits:
    # that dropped an in-window post sitting behind a full first screen.
    page_budget = 1 if since is None else _TELEGRAM_PAGES
    ceiling = limit if since is None else max(limit, _TELEGRAM_WINDOW_CAP)
    for _ in range(page_budget):
        page = url if before is None else f"{url}?before={before}"
        limiter.wait(page)
        response = client.get(page, headers={"User-Agent": user_agent}, follow_redirects=True)
        parsed = parse_public_telegram(response.text, source.name, source.url, page)
        fresh = []
        for item in parsed:
            key = str(item.get("url") or item.get("item_id") or "")
            if not key or key in seen:
                continue
            seen.add(key)
            fresh.append(item)
        if not fresh:
            break
        oldest_id: int | None = None
        oldest_at = None
        for item in fresh:
            published = parse_dt(item.get("published_at"))
            if _in_window(published, since, until):
                items.append(item)
            post_id = _telegram_post_id(item)
            if post_id is not None and (oldest_id is None or post_id < oldest_id):
                oldest_id = post_id
            if published is not None and (oldest_at is None or published < oldest_at):
                oldest_at = published
        if len(items) >= ceiling or oldest_id is None:
            break
        if since is None or oldest_at is None or to_utc3(oldest_at) < to_utc3(since):
            break
        before = oldest_id
    if ceiling and len(items) > ceiling:
        items = items[:ceiling]
    return items


def _expand_feed(items, client, robots, limiter, limit, since, until, stats, user_agent, source) -> list[dict]:
    kept = []
    for item in items:
        published = parse_dt(item.get("published_at"))
        if since is not None and not _in_window(published, since, until):
            continue
        item["text"] = strip_html(str(item.get("text") or ""))
        item["title"] = strip_html(str(item.get("title") or ""))
        if len(item["text"]) < 400 and item.get("url"):
            filled = _fetch_article(item, client, robots, limiter, stats, user_agent)
            if filled is None:
                continue
            item = filled
        if len(item.get("text") or "") < 40:
            continue
        kept.append(item)
        if len(kept) >= limit:
            break
    return kept


def _fetch_article(item, client, robots, limiter, stats, user_agent) -> dict | None:
    url = str(item.get("url") or "")
    if not url or not _registry_feed_allowed(robots, url, client):
        return item if len(item.get("text") or "") >= 40 else None
    limiter.wait(url)
    try:
        response = client.get(url, headers={"User-Agent": user_agent}, follow_redirects=True)
    except (OSError, ValueError, httpx.HTTPError):
        return item if len(item.get("text") or "") >= 40 else None
    if looks_like_paywall(response.status_code, response.text):
        recovered = recover_open_copy(client, robots, limiter, item, stats)
        return recovered
    text = html_to_text(response.text)
    official = fetch_presscorner_statement(str(response.url), client, str(item.get("text") or ""))
    if official and len(official) > len(text):
        text = official
    links = cited_primary_links(response.text, str(response.url))
    if links:
        text = text + "\n" + "\n".join(links)
    if len(text) > len(item.get("text") or ""):
        item = dict(item)
        item["text"] = text
        if not item.get("published_at"):
            item["published_at"] = _published_from_html(response.text)
    return item


def _linked_articles(html, page_url, source, client, robots, limiter, limit, since, until, stats, user_agent) -> list[dict]:
    items = []
    for link in _article_links(html, page_url, limit):
        if not _registry_feed_allowed(robots, link, client):
            continue
        limiter.wait(link)
        try:
            response = client.get(link, headers={"User-Agent": user_agent}, follow_redirects=True)
        except (OSError, ValueError, httpx.HTTPError):
            continue
        published = _published_from_html(response.text)
        if looks_like_paywall(response.status_code, response.text):
            recovered = recover_open_copy(
                client,
                robots,
                limiter,
                {
                    "item_id": link,
                    "source_name": source.name,
                    "source_url": source.url,
                    "url": link,
                    "title": source.name,
                    "text": "",
                    "published_at": published.isoformat() if published else None,
                },
                stats,
            )
            if recovered and _in_window(parse_dt(recovered.get("published_at")), since, until):
                items.append(recovered)
            continue
        if not _in_window(published, since, until):
            continue
        text = html_to_text(response.text)
        links = cited_primary_links(response.text, str(response.url))
        if links:
            text = text + "\n" + "\n".join(links)
        if len(text) < 80:
            continue
        items.append(
            {
                "item_id": link,
                "source_name": source.name,
                "source_url": source.url,
                "url": str(response.url),
                "title": _title_from_html(response.text) or source.name,
                "text": text,
                "published_at": published.isoformat() if published else None,
            }
        )
    return items


def _article_links(html: str, page_url: str, limit: int) -> list[str]:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html or "", "html.parser")
    host = urlparse(page_url).netloc
    found: list[str] = []
    for node in soup.select("a[href]"):
        href = urljoin(page_url, node.get("href") or "")
        parsed = urlparse(href)
        if parsed.netloc != host or parsed.scheme not in {"http", "https"}:
            continue
        path = parsed.path.lower()
        if path in {"", "/"} or href.rstrip("/") == page_url.rstrip("/"):
            continue
        if parsed.fragment and path.rstrip("/") == urlparse(page_url).path.rstrip("/").lower():
            continue
        if path.endswith(".atom") or path.endswith("/email-signup") or "/search/" in path:
            continue
        if not any(token in path for token in ("/news", "/press", "/article", "/statement", "/speech", "/actualit", "/20")):
            continue
        if href not in found:
            found.append(href)
        if len(found) >= limit:
            break
    return found


def _discover_rss(html: str, page_url: str) -> str:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html or "", "html.parser")
    node = soup.find("link", attrs={"type": lambda value: bool(value) and "rss" in str(value).lower()})
    if node is None or not node.get("href"):
        return ""
    return urljoin(page_url, node["href"])


def _published_from_html(html: str):
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html or "", "html.parser")
    for key in (
        "article:published_time",
        "datePublished",
        "pubdate",
        "publishdate",
        "govuk:first-published-at",
        "govuk:public-updated-at",
        "dc.date",
        "dc.date.issued",
    ):
        node = soup.find("meta", property=key) or soup.find("meta", attrs={"name": key})
        if node and node.get("content"):
            parsed = parse_dt(node["content"])
            if parsed:
                return parsed
    for node in soup.find_all("meta"):
        name = (node.get("name") or node.get("property") or "").lower()
        if name.endswith("published-at") or name.endswith("published_time"):
            parsed = parse_dt(node.get("content") or "")
            if parsed:
                return parsed
    stamp = soup.find("time")
    if stamp and stamp.get("datetime"):
        parsed = parse_dt(stamp["datetime"])
        if parsed:
            return parsed
    match = re.search(r'"datePublished"\s*:\s*"([^"]+)"', html or "")
    if match:
        return parse_dt(match.group(1))
    return None


def _title_from_html(html: str) -> str:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html or "", "html.parser")
    if soup.title and soup.title.get_text(strip=True):
        return soup.title.get_text(strip=True)
    return ""


def _body_is_feed(body: str) -> bool:
    sample = (body or "")[:400].lstrip().lower()
    return sample.startswith("<?xml") or sample.startswith("<rss") or "<rss" in sample or "<feed" in sample


def _get_retry(client, url: str, user_agent: str):
    last = None
    for _ in range(2):
        try:
            return client.get(url, headers={"User-Agent": user_agent}, follow_redirects=True)
        except httpx.HTTPError as exc:
            last = exc
    raise last


def _get_text(client, url: str) -> str:
    response = client.get(url, follow_redirects=True)
    return response.text
    response = client.get(url, follow_redirects=True)
    return response.text
