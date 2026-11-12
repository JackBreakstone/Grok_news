from __future__ import annotations

"""Public-page readers. Login walls are not bypassed."""


def parse_public_telegram(html: str, source_name: str, source_url: str, page_url: str) -> list[dict]:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    items = []
    for node in soup.select(".tgme_widget_message"):
        text_node = node.select_one(".tgme_widget_message_text")
        if not text_node:
            continue
        link = node.get("data-post")
        url = f"https://t.me/{link}" if link else page_url
        time_node = node.select_one("a.tgme_widget_message_date time[datetime]")
        if time_node is None:
            time_node = node.select_one("time[datetime]")
        published = time_node.get("datetime") if time_node else None
        items.append(
            {
                "item_id": url,
                "source_name": source_name,
                "source_url": source_url,
                "url": url,
                "title": source_name,
                "text": text_node.get_text("\n", strip=True),
                "published_at": published or None,
            }
        )
    return items


def fetch_x_posts(handle: str, bearer: str, client) -> list[dict]:
    """Official API only. Without a token the collector skips X instead of scraping a login wall."""
    if not bearer:
        return []
    response = client.get(
        "https://api.x.com/2/tweets/search/recent",
        params={"query": f"from:{handle}", "max_results": 10, "tweet.fields": "created_at"},
        headers={"Authorization": f"Bearer {bearer}"},
    )
    if response.status_code in {401, 402, 403}:
        return []
    response.raise_for_status()
    payload = response.json()
    items = []
    for tweet in payload.get("data") or []:
        items.append(
            {
                "item_id": tweet.get("id"),
                "url": f"https://x.com/{handle}/status/{tweet.get('id')}",
                "title": handle,
                "text": tweet.get("text") or "",
                "published_at": tweet.get("created_at"),
            }
        )
    return items
