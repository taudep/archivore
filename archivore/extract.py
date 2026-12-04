"""Pick the article out of a web page, the way a reader view does.

trafilatura finds the main content and drops the menus, banners, author
boxes and footers around it, then writes Markdown. When it finds nothing
(an app page, a near-empty page), the whole page is converted instead, as
archivore did before.
"""

import re
from dataclasses import dataclass

import trafilatura

from archivore.render import html_to_markdown


@dataclass
class Article:
    markdown: str
    title: str | None = None
    description: str | None = None
    author: str | None = None
    published: str | None = None


def extract_article(html_text: str, url: str) -> Article:
    """Return the page's article as Markdown, plus what the page says about
    itself (title without the site's name, description, author, date).
    Any of the metadata may be None."""
    if not html_text.strip():
        return Article(markdown="")
    md = trafilatura.extract(
        html_text,
        url=url,
        output_format="markdown",
        include_links=True,
        include_images=True,
        include_formatting=True,
        include_tables=True,
        include_comments=False,
    )
    meta = trafilatura.extract_metadata(html_text, default_url=url)
    title = (meta.title or None) if meta else None
    if not md or not md.strip():
        return Article(markdown=html_to_markdown(html_text))
    return Article(
        markdown=_drop_title_heading(md, title).strip() + "\n",
        title=title,
        description=(meta.description or None) if meta else None,
        author=(meta.author or None) if meta else None,
        published=(meta.date or None) if meta else None,
    )


def _drop_title_heading(md: str, title: str | None) -> str:
    """The article file already starts with "# <title>", so drop a heading
    that just repeats it, when only images come before it."""
    if not title:
        return md
    lines = md.split("\n")
    for i, line in enumerate(lines):
        text = line.strip()
        if not text or text.startswith("!["):
            continue
        m = re.fullmatch(r"#\s+(.+?)", text)
        if m and m.group(1).strip() == title.strip():
            del lines[i]
        break
    return "\n".join(lines)
