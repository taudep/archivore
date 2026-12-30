"""Save one URL on demand (``archivore save``) through the same pipeline
``archivore run`` uses for history items: claim it against the shared
coordination API, download it with the phase-2 fetcher, write it to
``cfg.output_dir``, and report the outcome — one /claim and at most one
/complete call.

Meant to be called by other tools (e.g. a browser-hotkey service), so it
never raises on network trouble: every outcome is a ``SaveResult`` with a
status of saved, duplicate or failed. It deliberately leaves the index, the
qmd embed and the last-run watermark alone; the next ``archivore run``
picks the item up in the index from global queue state.
"""

import asyncio
import hashlib
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from urllib.parse import urlsplit, urlunsplit

import aiohttp
from rich.console import Console

from archivore.clients import fetcher, hn, queue_api
from archivore.commands.run import partition_claims
from archivore.config import Config
from archivore.models import ClaimItem, CompleteItem, ResolvedItem
from archivore.render import MANUAL_SOURCE, add_hn_discussion, write_article_file

_TRACKING_PARAMS = {"fbclid", "gclid"}
_HN_TAB_SUFFIX = "| Hacker News"


def _is_tracking_param(segment: str) -> bool:
    key = segment.split("=", 1)[0].lower()
    return key.startswith("utm_") or key in _TRACKING_PARAMS


def normalize_url(url: str) -> str:
    """Canonical form of ``url`` for dedupe: lowercase scheme and host, no
    fragment, no utm_*/fbclid/gclid params, no trailing slash except the
    root path. Remaining query params keep their order and encoding."""
    parts = urlsplit(url.strip())
    netloc = parts.netloc
    userinfo, sep, host = netloc.rpartition("@")
    netloc = f"{userinfo}{sep}{host.lower()}"

    path = parts.path or "/"
    if path != "/":
        path = path.rstrip("/") or "/"

    query = "&".join(
        seg for seg in parts.query.split("&") if seg and not _is_tracking_param(seg)
    )
    return urlunsplit((parts.scheme.lower(), netloc, path, query, ""))


def manual_item_id(url: str) -> str:
    """Queue item_id for a manually saved URL: ``m_`` + 16 hex chars of the
    SHA-1 of its normalized form, so equivalent URLs dedupe."""
    return "m_" + hashlib.sha1(normalize_url(url).encode("utf-8")).hexdigest()[:16]


@dataclass
class SaveResult:
    """Outcome of one ``archivore save``; ``asdict`` is the --json shape."""

    status: str  # "saved" | "duplicate" | "failed"
    item_id: str
    filename: str | None = None
    error: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def _error_text(e: BaseException) -> str:
    return str(e) or type(e).__name__


@dataclass
class _Target:
    """What to save for a URL. For a Hacker News thread that's the linked
    article (or the post's own text), not the comments page."""

    article_url: str
    comments_url: str
    title: str | None
    hn_id: str | None = None
    self_post: ResolvedItem | None = None


def _resolve_target(url: str, title: str | None) -> _Target:
    """Look up HN threads; every other URL is its own target. A link to a
    single comment, or a failed lookup, also falls back to the page itself."""
    page = _Target(article_url=url, comments_url=url, title=title)
    hn_id = hn.thread_id(url)
    if hn_id is None:
        return page
    try:
        post = hn.resolve(hn_id)
    except Exception:
        return page
    if post is None:
        return page

    # The extension sends the thread's tab title; only keep one the user typed.
    if not title or title.strip().endswith(_HN_TAB_SUFFIX):
        title = post.title
    return _Target(
        article_url=post.article_url,
        comments_url=hn.thread_url(hn_id),
        title=title,
        hn_id=hn_id,
        self_post=post if post.is_selfpost else None,
    )


def _completion(
    item_id: str,
    status: str,
    error: str | None = None,
    *,
    title: str | None = None,
    filename: str | None = None,
    article_url: str | None = None,
    is_selfpost: bool | None = None,
) -> CompleteItem:
    return CompleteItem(
        item_id=item_id,
        status=status,
        title=title,
        is_selfpost=is_selfpost,
        filename=filename,
        last_error=error,
        article_url=article_url,
    )


async def _download(item: dict, cfg: Config) -> CompleteItem:
    """Phase-2 download of a single item, same session setup as run."""
    connector = aiohttp.TCPConnector(limit=1, ssl=False)
    async with aiohttp.ClientSession(connector=connector) as session:
        state: fetcher.StateMap = {}
        return await fetcher.fetch_article(
            session, item, state, cfg.output_dir, cfg.max_retries
        )


def _write_self_post(item: dict, post: ResolvedItem, cfg: Config) -> CompleteItem:
    filename = write_article_file(
        cfg.output_dir,
        item["item_id"],
        item["title"],
        item["article_url"],
        item["comments_url"],
        post.selftext or "",
        "",
        source=item["source"],
        visited_at=item["visited_at"],
        author=post.author,
        published=post.published,
        note=item["note"],
    )
    return _completion(
        item["item_id"],
        "done",
        title=item["title"],
        filename=filename,
        article_url=item["article_url"],
        is_selfpost=True,
    )


def save(
    cfg: Config,
    url: str,
    title: str | None = None,
    note: str | None = None,
    console: Console | None = None,
) -> SaveResult:
    """Claim, fetch, write and report one URL. Never raises for network,
    queue or fetch failures — those come back as status "failed".

    A Hacker News thread saves its linked article, keyed by the article's
    URL. The thread's own queue id (the one ``archivore run`` uses) is
    claimed alongside it, so a later run doesn't fetch the article again.
    """
    console = console or Console(stderr=True)
    target = _resolve_target(url, title)
    hn_id = target.hn_id
    item_id = manual_item_id(target.article_url)

    claims = [
        ClaimItem(
            item_id=item_id,
            source=MANUAL_SOURCE,
            comments_url=target.article_url,
            article_url=target.article_url,
        )
    ]
    if hn_id:
        claims.append(
            ClaimItem(
                item_id=hn_id,
                source="hn",
                comments_url=target.comments_url,
                article_url=target.article_url,
            )
        )
    try:
        results = {r["item_id"]: r for r in queue_api.claim(cfg, claims)}
    except Exception as e:
        return SaveResult("failed", item_id, error=f"claim failed: {_error_text(e)}")

    result = results.get(item_id)
    if result is None:
        return SaveResult("failed", item_id, error="claim returned no result")

    to_fetch = partition_claims(list(results.values()), cfg.max_retries)

    def report(completion: CompleteItem | None, hn_error: str | None = None) -> None:
        """Complete the article and, if this save holds it, the HN id: failed
        when ``hn_error`` is given, else skipped as covered by the article."""
        completions = [completion] if completion else []
        if hn_id in to_fetch:
            completions.append(
                _completion(hn_id, "failed", hn_error)
                if hn_error
                else _completion(hn_id, "skipped", f"saved as {item_id}")
            )
        if completions:
            queue_api.complete(cfg, completions)

    if item_id not in to_fetch:
        outcome = SaveResult("duplicate", item_id)
        if result["status"] == "failed":
            outcome = SaveResult(
                "failed",
                item_id,
                error=(
                    f"retry limit reached ({result['retries']}/{cfg.max_retries}) "
                    "for this URL"
                ),
            )
        elif hn_id and not target.self_post:
            try:
                outcome.filename = add_hn_discussion(
                    cfg.output_dir, item_id, target.comments_url
                )
            except OSError as e:
                outcome = SaveResult(
                    "failed",
                    item_id,
                    error=f"adding discussion link failed: {_error_text(e)}",
                )
        # else done/skipped, or pending (claimed by another machine)
        try:
            report(None, hn_error=outcome.error)
        except Exception as e:
            return SaveResult(
                "failed",
                item_id,
                filename=outcome.filename,
                error=f"complete failed: {_error_text(e)}",
            )
        return outcome

    if hn_id and results.get(hn_id, {}).get("status") == "done":
        # `archivore run` already captured this thread's article
        try:
            report(_completion(item_id, "skipped", f"already saved as {hn_id}"))
        except Exception as e:
            return SaveResult(
                "failed", item_id, error=f"complete failed: {_error_text(e)}"
            )
        return SaveResult("duplicate", item_id)

    item = {
        "item_id": item_id,
        "source": MANUAL_SOURCE,
        "title": target.title,
        "article_url": target.article_url,
        "comments_url": target.comments_url,
        "visited_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "note": note,
    }
    console.print(f"Fetching [cyan]{target.article_url}[/cyan]…")
    try:
        cfg.output_dir.mkdir(parents=True, exist_ok=True)
        if target.self_post:
            completion = _write_self_post(item, target.self_post, cfg)
        else:
            completion = asyncio.run(_download(item, cfg))
    except Exception as e:
        completion = _completion(
            item_id,
            "failed",
            _error_text(e),
            title=target.title,
            article_url=target.article_url,
            is_selfpost=False,
        )

    failed = completion["status"] == "failed"
    try:
        # a timeout's message is empty, so don't rely on last_error being set
        report(
            completion,
            hn_error=(completion["last_error"] or "fetch failed") if failed else None,
        )
    except Exception as e:
        return SaveResult(
            "failed",
            item_id,
            filename=completion["filename"],
            error=f"complete failed: {_error_text(e)}",
        )

    if failed:
        return SaveResult("failed", item_id, error=completion["last_error"])
    # "skipped" (e.g. HTTP 404, non-HTML) still writes a stub file holding the
    # URL and note, and the queue now marks it handled — report it as saved,
    # with the reason in ``error``, so a caller doesn't retry it forever.
    return SaveResult(
        "saved",
        item_id,
        filename=completion["filename"],
        error=completion["last_error"],
    )
