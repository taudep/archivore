"""Tests for fetcher.fetch_article's manual-save extensions: a missing title
falls back to the page's own title (then the URL), and an optional user note
is passed through to the article's front matter."""

import asyncio

from archivore.clients import fetcher


class _FakeResponse:
    def __init__(self, status, body, content_type="text/html; charset=utf-8"):
        self.status = status
        self._body = body
        self.headers = {"Content-Type": content_type}

    async def text(self, errors="strict"):
        return self._body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _FakeSession:
    def __init__(self, response):
        self._response = response

    def get(self, url, **kwargs):
        return self._response


def _item(title=None, note=None):
    item = {
        "item_id": "m_0123456789abcdef",
        "source": "manual",
        "title": title,
        "article_url": "https://a.example/page",
        "comments_url": "https://a.example/page",
        "visited_at": "2026-11-11T10:20:30+00:00",
    }
    if note is not None:
        item["note"] = note
    return item


def _fetch(tmp_path, response, item):
    return asyncio.run(
        fetcher.fetch_article(_FakeSession(response), item, {}, tmp_path, 1)
    )


def test_missing_title_is_extracted_from_page(tmp_path):
    page = "<html><head><title>Page Title</title></head><body>hi</body></html>"
    result = _fetch(tmp_path, _FakeResponse(200, page), _item())
    assert result["status"] == "done"
    assert result["title"] == "Page Title"
    content = (tmp_path / result["filename"]).read_text()
    assert 'title: "Page Title"' in content


def test_missing_title_and_no_page_title_falls_back_to_url(tmp_path):
    result = _fetch(tmp_path, _FakeResponse(200, "<p>hi</p>"), _item())
    assert result["title"] == "https://a.example/page"


def test_given_title_wins_over_page_title(tmp_path):
    page = "<title>Page Title</title>"
    result = _fetch(tmp_path, _FakeResponse(200, page), _item(title="Mine"))
    assert result["title"] == "Mine"


def test_note_is_written_to_frontmatter(tmp_path):
    result = _fetch(
        tmp_path, _FakeResponse(200, "<title>T</title>"), _item(note="remember")
    )
    content = (tmp_path / result["filename"]).read_text()
    assert 'note: "remember"' in content


def test_permanent_error_without_title_uses_url_and_keeps_note(tmp_path):
    result = _fetch(tmp_path, _FakeResponse(404, ""), _item(note="remember"))
    assert result["status"] == "skipped"
    assert result["title"] == "https://a.example/page"
    content = (tmp_path / result["filename"]).read_text()
    assert 'note: "remember"' in content


ARTICLE_PAGE = """<html><head><title>Long Read — Some Site</title>
<meta property="og:title" content="Long Read — Some Site">
<meta property="og:site_name" content="Some Site">
<meta name="description" content="A summary line.">
</head><body><nav><a href="/login">Log in</a> <a href="/pricing">Pricing</a></nav>
<article><h1>Long Read</h1>
<p>The first paragraph of a long read, with enough words in it that an
extractor treats it as the main content of the page rather than chrome.</p>
<p>A second paragraph keeps going, so the article is clearly the body of
this page and the menu above is not.</p></article>
<footer>Terms Privacy</footer></body></html>"""


def test_saves_only_the_article_with_its_description(tmp_path):
    result = _fetch(tmp_path, _FakeResponse(200, ARTICLE_PAGE), _item())
    assert result["title"] == "Long Read"
    content = (tmp_path / result["filename"]).read_text()
    assert "The first paragraph of a long read" in content
    assert "Log in" not in content and "Privacy" not in content
    assert 'description: "A summary line."' in content


SITE_PAGE = ARTICLE_PAGE  # <title> and og:title are "Long Read — Some Site"


def test_tab_title_is_replaced_by_the_cleaned_title(tmp_path):
    # The extension sends the browser tab's title, which is the page's
    # <title>, site name and all; the article's own title reads better.
    result = _fetch(
        tmp_path, _FakeResponse(200, SITE_PAGE), _item(title="Long Read — Some Site")
    )
    assert result["title"] == "Long Read"
    assert result["filename"].endswith("-Long Read.md")


def test_tab_title_with_extra_spaces_is_still_recognised(tmp_path):
    result = _fetch(
        tmp_path,
        _FakeResponse(200, SITE_PAGE),
        _item(title="  Long Read —  Some Site "),
    )
    assert result["title"] == "Long Read"


def test_a_typed_title_is_kept_even_when_the_page_has_one(tmp_path):
    result = _fetch(tmp_path, _FakeResponse(200, SITE_PAGE), _item(title="My notes"))
    assert result["title"] == "My notes"
