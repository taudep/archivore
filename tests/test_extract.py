"""Tests for extract_article: keep the article, drop the page around it."""

from archivore.extract import extract_article

URL = "https://blog.example/posts/sketch-to-model"

# A blog page shaped like the ones that came out badly: diagram labels in a
# hero banner, a site menu, an author box, the article, then a footer.
PAGE = """<!doctype html>
<html lang="en"><head>
<title>Sketch to Model: Five Lessons — Example Co</title>
<meta property="og:title" content="Sketch to Model: Five Lessons — Example Co">
<meta property="og:site_name" content="Example Co">
<meta name="description" content="What a year of building taught me.">
<meta property="og:description" content="What a year of building taught me.">
<meta property="article:published_time" content="2026-12-03">
<meta name="author" content="Pat Writer">
</head><body>
<header>
  <svg><text>180</text><text>fin thickness 2.4 mm</text><text>T_j = 91.4 C</text></svg>
  <nav><a href="/">Example Co</a> <a href="/tutorial">Tutorial</a>
  <a href="/faq">FAQ</a> <a href="/pricing">Pricing</a>
  <a href="/login">Log in</a></nav>
</header>
<main><article>
  <h1>Sketch to Model: Five Lessons</h1>
  <div class="byline">Pat Writer · Founder &amp; CEO, Example Co ·
  December 3, 2026</div>
  <img src="/static/cover.png" alt="A hand sketch turned into a 3-D model">
  <p>In April I left a steady job to find out how much useful work one person
  can do with modern tools. This is what I learned along the way, after many
  months of long weeks and a great deal of rewritten code.</p>
  <h2>The hard part stays hard</h2>
  <p>The tools removed the routine work and left me with nothing but hard
  decisions. I have never thought harder for longer, and it was exhausting in
  a way I had not felt since early in my career.</p>
  <h2>Better beats cheaper</h2>
  <p>Companies that only do the same for less will fail; the winners will do
  things that were <em>infeasible</em> before. See
  <a href="https://other.example/cad">the history of CAD</a> for a precedent.</p>
</article></main>
<footer><p>Example Co</p><p>Sketch in, model out.</p>
<a href="/terms">Terms</a> <a href="/privacy">Privacy</a></footer>
</body></html>"""


def test_keeps_the_article_text_and_headings():
    md = extract_article(PAGE, URL).markdown
    assert "In April I left a steady job" in md
    assert "## The hard part stays hard" in md
    assert "## Better beats cheaper" in md
    assert "[the history of CAD](https://other.example/cad)" in md


def test_drops_menu_banner_and_footer():
    md = extract_article(PAGE, URL).markdown
    for junk in (
        "Log in",
        "Pricing",
        "fin thickness",
        "Sketch in, model out",
        "Privacy",
    ):
        assert junk not in md, junk


def test_no_leading_title_heading():
    # write_article_file already puts "# <title>" above the body.
    md = extract_article(PAGE, URL).markdown
    assert not md.lstrip().startswith("# ")


def test_image_links_are_absolute():
    md = extract_article(PAGE, URL).markdown
    assert "(/static/cover.png" not in md


def test_metadata():
    a = extract_article(PAGE, URL)
    assert a.title == "Sketch to Model: Five Lessons"
    assert a.description == "What a year of building taught me."
    assert a.author == "Pat Writer"
    assert a.published == "2026-12-03"


def test_falls_back_to_whole_page_when_nothing_is_found():
    a = extract_article("<html><body><p>hi</p></body></html>", URL)
    assert a.markdown.strip() == "hi"
    assert a.title is None and a.description is None


def test_empty_page():
    a = extract_article("", URL)
    assert a.markdown == ""


def test_drops_title_heading_after_a_cover_image():
    page = PAGE.replace(
        "<h1>Sketch to Model: Five Lessons</h1>",
        '<img src="/static/top.png" alt="Cover"><h1>Sketch to Model: Five Lessons</h1>',
    )
    md = extract_article(page, URL).markdown
    assert "# Sketch to Model: Five Lessons" not in md
    assert "top.png" in md
