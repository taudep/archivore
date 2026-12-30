"""Tests for the Hacker News client: thread URL parsing and self-post text."""

from unittest.mock import Mock, patch

import pytest

from archivore.clients import hn


@pytest.mark.parametrize(
    "url, expected",
    [
        ("https://news.ycombinator.com/item?id=51105149", "51105149"),
        ("http://News.YCombinator.com/item?id=51105149&p=2", "51105149"),
        ("https://news.ycombinator.com/item?id=50717029#50723683", "50717029"),
        ("https://news.ycombinator.com/news", None),
        ("https://news.ycombinator.com/item", None),
        ("https://news.ycombinator.com/item?id=abc", None),
        ("https://example.com/item?id=51105149", None),
    ],
)
def test_thread_id(url, expected):
    assert hn.thread_id(url) == expected


def test_self_post_text_is_converted_to_markdown():
    resp = Mock()
    resp.json.return_value = {
        "type": "story",
        "title": "Ask HN: Why?",
        "text": 'First.<p>See <a href="https://a.example/">this</a> &amp; that',
    }
    with patch("archivore.clients.hn.session") as mock_session:
        mock_session.return_value.get.return_value = resp
        item = hn.resolve("1")
    assert item.is_selfpost
    assert "<p>" not in item.selftext
    assert "First.\n\nSee [this](https://a.example/) & that" in item.selftext
