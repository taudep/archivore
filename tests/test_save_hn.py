"""Tests for `archivore save` on a Hacker News thread: the linked article is
what gets saved, with the thread recorded as hackernews-discussion."""

from contextlib import contextmanager
from unittest.mock import patch

import pytest
import requests

from archivore.commands.save import manual_item_id, save
from archivore.config import Config
from archivore.models import CompleteItem, ResolvedItem
from archivore.render import write_article_file

THREAD = "https://news.ycombinator.com/item?id=51105149"
HN_ID = "51105149"
ARTICLE = "https://serce.example/posts/layers"
ARTICLE_ID = manual_item_id(ARTICLE)
DISCUSSION = f"hackernews-discussion: {THREAD}"

LINK_POST = ResolvedItem(
    title="Removing layers", article_url=ARTICLE, is_selfpost=False
)
SELF_POST = ResolvedItem(
    title="Ask HN: Why?",
    article_url=THREAD,
    is_selfpost=True,
    selftext="The question body",
    author="someone",
    published="2026-12-29",
)


class FakeQueue:
    """In-memory stand-in for the coordination API's claim/complete rules."""

    def __init__(self, **statuses):
        self.rows = {
            item_id: {"status": status, "retries": 1, "filename": None}
            for item_id, status in statuses.items()
        }

    def claim(self, cfg, items):
        results = []
        for item in items:
            item_id = item["item_id"]
            claimed = item_id not in self.rows
            if claimed:
                self.rows[item_id] = {"status": "pending", "retries": 0, **item}
            row = self.rows[item_id]
            results.append(
                {
                    "item_id": item_id,
                    "claimed": claimed,
                    "status": row["status"],
                    "retries": row["retries"],
                }
            )
        return results

    def complete(self, cfg, items):
        for item in items:
            row = self.rows[item["item_id"]]
            row.update(item, retries=row["retries"] + 1)

    def status(self, item_id):
        return self.rows[item_id]["status"]


async def _fetch_ok(session, item, state, output_dir, max_retries):
    filename = write_article_file(
        output_dir,
        item["item_id"],
        item["title"] or "Page Title",
        item["article_url"],
        item["comments_url"],
        "",
        "article body",
        source=item["source"],
        visited_at=item["visited_at"],
        note=item.get("note"),
    )
    return CompleteItem(
        item_id=item["item_id"],
        status="done",
        title=item["title"],
        is_selfpost=False,
        filename=filename,
        last_error=None,
        article_url=item["article_url"],
    )


async def _fetch_fails(session, item, state, output_dir, max_retries):
    return CompleteItem(
        item_id=item["item_id"],
        status="failed",
        title=item["title"],
        is_selfpost=False,
        filename=None,
        last_error="Cannot connect to host",
        article_url=item["article_url"],
    )


@pytest.fixture
def cfg(tmp_path):
    cfg = Config()
    cfg.output_dir = tmp_path
    cfg.queue_api_url = "https://queue.invalid"
    cfg.queue_api_token = "t"
    return cfg


@contextmanager
def _world(queue, resolved=LINK_POST, fetch=_fetch_ok):
    """Patch the network edges: queue API, HN API and article download."""
    resolve = (
        {"side_effect": resolved}
        if isinstance(resolved, Exception)
        else {"return_value": resolved}
    )
    base = "archivore.commands.save"
    with (
        patch(f"{base}.queue_api.claim", side_effect=queue.claim),
        patch(f"{base}.queue_api.complete", side_effect=queue.complete),
        patch("archivore.clients.hn.resolve", **resolve),
        patch(f"{base}.fetcher.fetch_article", side_effect=fetch) as mock_fetch,
    ):
        yield mock_fetch


def test_thread_saves_linked_article_with_discussion(cfg):
    queue = FakeQueue()
    with _world(queue):
        result = save(cfg, THREAD, note="why")

    assert (result.status, result.item_id) == ("saved", ARTICLE_ID)
    content = (cfg.output_dir / result.filename).read_text()
    assert f'source: "{ARTICLE}"' in content
    assert DISCUSSION in content.split("---")[1]
    assert "via: manual" in content
    assert 'note: "why"' in content
    assert "article body" in content
    assert f"- **Comments:** [{THREAD}]({THREAD})" in content
    assert queue.rows[ARTICLE_ID]["comments_url"] == ARTICLE


@pytest.mark.parametrize(
    "given, expected",
    [
        ("Removing layers | Hacker News", "Removing layers"),
        (None, "Removing layers"),
        ("My own title", "My own title"),
    ],
)
def test_tab_title_is_replaced_but_typed_title_kept(cfg, given, expected):
    with _world(FakeQueue()):
        result = save(cfg, THREAD, title=given)
    content = (cfg.output_dir / result.filename).read_text()
    assert f'title: "{expected}"\n' in content


def test_later_run_will_not_fetch_the_thread_again(cfg):
    queue = FakeQueue()
    with _world(queue):
        save(cfg, THREAD)
    assert queue.status(HN_ID) == "skipped"
    # no filename, so the index lists the article once
    assert queue.rows[HN_ID]["filename"] is None


def test_thread_already_captured_by_run_is_duplicate(cfg):
    queue = FakeQueue(**{HN_ID: "done"})
    with _world(queue) as mock_fetch:
        result = save(cfg, THREAD)
    assert result.status == "duplicate"
    mock_fetch.assert_not_called()
    assert queue.status(ARTICLE_ID) == "skipped"


def test_fetch_failure_leaves_both_ids_retryable(cfg):
    queue = FakeQueue()
    with _world(queue, fetch=_fetch_fails):
        assert save(cfg, THREAD).status == "failed"
    assert queue.status(HN_ID) == queue.status(ARTICLE_ID) == "failed"
    with _world(queue):
        assert save(cfg, THREAD).status == "saved"
    assert queue.status(HN_ID) == "skipped"


def test_fetch_failure_without_a_message_still_leaves_thread_retryable(cfg):
    """str(asyncio.TimeoutError()) is empty."""

    async def timed_out(*args):
        return {**await _fetch_fails(*args), "last_error": ""}

    queue = FakeQueue()
    with _world(queue, fetch=timed_out):
        assert save(cfg, THREAD).status == "failed"
    assert queue.status(HN_ID) == "failed"


@pytest.mark.parametrize("id_line", [f'id: "{ARTICLE_ID}"', f"id: {ARTICLE_ID}"])
def test_already_saved_article_gains_only_the_discussion_link(cfg, id_line):
    """Obsidian drops the quotes around id when properties are edited."""
    before = f"---\ntitle: T\n{id_line}\ntags:\n  - mine\n---\n\nedited\n\n---\nend\n"
    path = cfg.output_dir / "20261230-T.md"
    path.write_text(before)
    queue = FakeQueue(**{ARTICLE_ID: "done"})
    with _world(queue) as mock_fetch:
        result = save(cfg, THREAD)
    assert (result.status, result.filename) == ("duplicate", path.name)
    mock_fetch.assert_not_called()
    assert path.read_text() == before.replace(
        "  - mine\n---\n", f"  - mine\n{DISCUSSION}\n---\n"
    )
    assert queue.status(HN_ID) == "skipped"


def test_existing_discussion_link_is_left_alone(cfg):
    before = (
        f"---\nid: {ARTICLE_ID}\n"
        "hackernews-discussion: https://news.ycombinator.com/item?id=1\n---\nbody\n"
    )
    path = cfg.output_dir / "a.md"
    path.write_text(before)
    with _world(FakeQueue(**{ARTICLE_ID: "done"})):
        result = save(cfg, THREAD)
    assert (result.status, result.filename) == ("duplicate", None)
    assert path.read_text() == before


def test_self_post_saves_the_post_text(cfg):
    queue = FakeQueue()
    with _world(queue, resolved=SELF_POST) as mock_fetch:
        result = save(cfg, THREAD, title="Ask HN: Why? | Hacker News", note="n")
    mock_fetch.assert_not_called()
    assert (result.status, result.item_id) == ("saved", manual_item_id(THREAD))
    content = (cfg.output_dir / result.filename).read_text()
    assert 'title: "Ask HN: Why?"' in content
    assert f'source: "{THREAD}"' in content
    assert "The question body" in content
    assert "[[someone]]" in content
    assert 'note: "n"' in content
    assert queue.status(HN_ID) == "skipped"


@pytest.mark.parametrize("resolved", [None, requests.Timeout("slow")])
def test_comment_link_or_failed_lookup_saves_the_page_itself(cfg, resolved):
    queue = FakeQueue()
    with _world(queue, resolved=resolved):
        result = save(cfg, THREAD, title="A comment | Hacker News")
    assert (result.status, result.item_id) == ("saved", manual_item_id(THREAD))
    content = (cfg.output_dir / result.filename).read_text()
    assert f'source: "{THREAD}"' in content
    assert "hackernews-discussion" not in content
    assert HN_ID not in queue.rows
