"""Hacker News metadata via the Firebase API (no rate limits)."""

from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit

from archivore.clients.http import session
from archivore.models import ResolvedItem
from archivore.render import html_to_markdown

API_URL = "https://hacker-news.firebaseio.com/v0/item/{item_id}.json"


def thread_id(url: str) -> str | None:
    """The item id of a news.ycombinator.com/item?id=N URL, else ``None``."""
    parts = urlsplit(url)
    if parts.hostname != "news.ycombinator.com" or parts.path != "/item":
        return None
    item_id = parse_qs(parts.query).get("id", [""])[0]
    return item_id if item_id.isascii() and item_id.isdigit() else None


def thread_url(item_id: str) -> str:
    return f"https://news.ycombinator.com/item?id={item_id}"


def resolve(item_id: str) -> ResolvedItem | None:
    """Resolve an HN item to its title and linked article URL.

    Returns ``None`` for deleted items, comments, and other non-story types.
    Text posts (Ask HN etc.) come back as self-posts pointing at the thread.
    """
    resp = session().get(
        API_URL.format(item_id=item_id),
        headers={"User-Agent": "archivore/0.2", "Accept": "application/json"},
        timeout=15,
    )
    resp.raise_for_status()
    data = resp.json()

    if not data or data.get("type") not in ("story", "job"):
        return None
    title = data.get("title", "").strip()
    if not title:
        return None

    comments_url = thread_url(item_id)
    url = data.get("url", "")
    if not url:
        text = html_to_markdown(data.get("text", "")).strip()
        note = text or "_Self-post — discussion is at the comments link above._"
        submitted_at = data.get("time")
        published = (
            datetime.fromtimestamp(submitted_at, tz=timezone.utc).strftime("%Y-%m-%d")
            if submitted_at
            else None
        )
        return ResolvedItem(
            title=title,
            article_url=comments_url,
            is_selfpost=True,
            selftext=note,
            author=data.get("by"),
            published=published,
        )
    return ResolvedItem(title=title, article_url=url, is_selfpost=False)
