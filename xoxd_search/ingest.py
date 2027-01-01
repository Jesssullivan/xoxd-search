# SPDX-License-Identifier: AGPL-3.0-or-later
"""Fill the local index once: ``python -m xoxd_search.ingest`` (TIN-8889).

One run reads every source whose interval has passed, one after another, and
ends. A scheduler starts it about every ten minutes. Two runs never overlap: a
PostgreSQL advisory lock sends the second one home.

- A source that answers has its rows replaced in one transaction. News rows
  stay until they expire, because a feed shows only the newest.
- A source that fails keeps its last good rows until they expire.
- So does one that answers with no item at all. The status names it under
  ``empty``. That is no failure, unless the source must always have items
  (``min_items``) and gives none a second time in a row.
- ``local_source_state`` holds one row per source: last attempt, last success,
  items, failures in a row and the last error.
- New and changed rows of the sources that allow it get a bge-m3 vector, at
  most ``MAX_EMBEDS`` a run and one a second, because searches share the
  gateway's caller row. A refusal or a fault of the network ends that step, and
  the next run goes on. A row that fails alone is left for the next run and the
  step goes on to the rows after it, until ``MAX_SKIPPED`` have failed. The
  step takes ``EMBED_SECONDS`` at most and starts no call when the run is
  ``RUN_SECONDS`` old. The days of one event share their text and their vector.

Exit status: 0 when a due source answered or none was due, 1 when every due
source failed, 2 when the database cannot be used. A source that failed while
another answered does not change the exit status. The status names it under
``failing``.

``--status`` prints the state as JSON and asks no source. ``--dry-run`` reads
the sources and prints counts with no database.
"""

from __future__ import annotations

import argparse
import dataclasses
import datetime as dt
import hashlib
import json
import logging
import os
import sys
import time
import typing as t

from .config import Config
from .embed import SKIP_FAILED, EmbedClient, normalize_query, vector_literal
from .sources import Doc, Source, SourceError
from .sources.fetch import Fetcher
from .sources.registry import BY_NAME, SOURCES
from .sources.text import cut
from .sources.when import UTC

log = logging.getLogger("xoxd_search.ingest")

LOCK_KEY = 0x6C6F6361  # "loca"
MAX_EMBEDS = 60
EMBED_GAP = 1.0
# Asked after a row that failed. A vector for it says that the row is at fault.
EMBED_PROBE = "tool library"
# Rows that fail alone before the step ends. The rows come in no fixed order, so
# the same few never stand before all others.
MAX_SKIPPED = 5
# The scheduler ends a run after 480 seconds. One more call can take
# EMBED_TIMEOUT after either limit.
EMBED_SECONDS = 180.0
RUN_SECONDS = 400.0
# One ingest embed has no visitor waiting for it.
EMBED_TIMEOUT = 10.0
# A feed's title or place may be a whole paragraph.
TITLE_CHARS = 200
PLACE_CHARS = 200
# A run that starts a little early still counts as due.
EARLY = dt.timedelta(seconds=60)

UPSERT_SQL = """
INSERT INTO local_docs (source, kind, title, text, match_terms, url, place, starts_at, ends_at,
                        published_at, fetched_at, expires_at, licence_note, content_sha256)
VALUES (%(source)s, %(kind)s, %(title)s, %(text)s, %(match_terms)s, %(url)s, %(place)s, %(starts_at)s,
        %(ends_at)s, %(published_at)s, %(now)s, %(expires_at)s, %(licence_note)s, %(sha)s)
ON CONFLICT (source, url) DO UPDATE SET
    kind = EXCLUDED.kind, title = EXCLUDED.title, text = EXCLUDED.text, match_terms = EXCLUDED.match_terms,
    place = EXCLUDED.place, starts_at = EXCLUDED.starts_at, ends_at = EXCLUDED.ends_at,
    published_at = EXCLUDED.published_at, fetched_at = EXCLUDED.fetched_at, expires_at = EXCLUDED.expires_at,
    licence_note = EXCLUDED.licence_note, content_sha256 = EXCLUDED.content_sha256,
    embedding = CASE WHEN local_docs.content_sha256 = EXCLUDED.content_sha256 THEN local_docs.embedding END,
    embed_model = CASE WHEN local_docs.content_sha256 = EXCLUDED.content_sha256 THEN local_docs.embed_model END
"""
GONE_SQL = "DELETE FROM local_docs WHERE source = %s AND fetched_at < %s"
EXPIRED_SQL = "DELETE FROM local_docs WHERE expires_at <= %s"
# Rows of a source that was switched off or left the registry.
OFF_SQL = "DELETE FROM local_docs WHERE NOT (source = ANY(%s))"
SUCCESS_SQL = """
INSERT INTO local_source_state (source, last_attempt_at, last_success_at, items, failures, last_error)
VALUES (%(source)s, %(now)s, %(now)s, %(items)s, 0, NULL)
ON CONFLICT (source) DO UPDATE SET last_attempt_at = EXCLUDED.last_attempt_at,
    last_success_at = EXCLUDED.last_success_at, items = EXCLUDED.items, failures = 0, last_error = NULL
"""
FAILURE_SQL = """
INSERT INTO local_source_state (source, last_attempt_at, failures, last_error)
VALUES (%(source)s, %(now)s, 1, %(error)s)
ON CONFLICT (source) DO UPDATE SET last_attempt_at = EXCLUDED.last_attempt_at,
    failures = local_source_state.failures + 1, last_error = EXCLUDED.last_error
"""
STATE_SQL = "SELECT source, last_attempt_at, last_success_at, items, failures, last_error FROM local_source_state"
# A new day of an event takes the vector another of its days has.
SHARED_SQL = """
UPDATE local_docs d SET embedding = o.embedding, embed_model = o.embed_model
FROM (
    SELECT DISTINCT ON (source, content_sha256) source, content_sha256, embedding, embed_model FROM local_docs
    WHERE source = ANY(%(sources)s) AND embedding IS NOT NULL AND embed_model = %(model)s
    ORDER BY source, content_sha256, id
) AS o
WHERE d.source = o.source AND d.content_sha256 = o.content_sha256
  AND (d.embedding IS NULL OR d.embed_model IS DISTINCT FROM %(model)s)
"""
UNEMBEDDED_SQL = """
SELECT * FROM (
    SELECT DISTINCT ON (source, content_sha256) id, title, match_terms, text, content_sha256 FROM local_docs
    WHERE source = ANY(%(sources)s) AND expires_at > now()
      AND (embedding IS NULL OR embed_model IS DISTINCT FROM %(model)s)
    ORDER BY source, content_sha256, id
) AS d
ORDER BY random() LIMIT %(limit)s
"""
EMBEDDED_SQL = """
UPDATE local_docs SET embedding = %(vec)s::halfvec, embed_model = %(model)s
WHERE content_sha256 = %(sha)s AND source = (SELECT source FROM local_docs WHERE id = %(id)s)
"""


def embed_text(title: str, match_terms: str, text: str) -> str:
    """The text of one row that is embedded."""
    return normalize_query(f"{title}. {match_terms} {text}"[:1000])


def content_sha256(doc: Doc) -> str:
    """Of the fields the vector is made from."""
    return hashlib.sha256("\n".join((doc.title, doc.match_terms, doc.text)).encode()).hexdigest()


def _sound(value: str) -> str:
    """``value`` without the characters PostgreSQL does not store."""
    return value.replace("\0", "").encode("utf-8", "ignore").decode("utf-8")


def tidy(doc: Doc) -> Doc:
    """``doc`` as it is stored: every text can be, and none is too long."""
    return dataclasses.replace(
        doc,
        title=cut(_sound(doc.title), TITLE_CHARS),
        place=cut(_sound(doc.place), PLACE_CHARS),
        text=_sound(doc.text),
        match_terms=_sound(doc.match_terms),
        url=_sound(doc.url),
    )


class NoItems(SourceError):
    """A source that must always have items answered with none."""


def read_source(src: Source, get: t.Callable[[str], bytes], now: dt.datetime) -> list[Doc]:
    """The live items of one source, the first of each address. Any trouble is
    a :class:`SourceError` whose text may be shown to anyone."""
    assert src.read is not None
    try:
        docs = src.read(src, get, now)
    except SourceError:
        raise
    except Exception as exc:  # pylint: disable=broad-except
        raise SourceError(f"reader failed ({exc.__class__.__name__})") from exc
    if not docs and src.min_items:
        raise NoItems(f"0 items, expected {src.min_items} or more")
    if len(docs) < src.min_items:
        raise SourceError(f"{len(docs)} items, expected {src.min_items} or more")
    live: dict[str, Doc] = {}
    for doc in sorted(docs, key=lambda d: d.starts_at or now):
        doc = tidy(doc)
        if doc.expires_at > now and doc.title:
            live.setdefault(doc.url, doc)
    return list(live.values())


def store(conn: t.Any, src: Source, docs: list[Doc], now: dt.datetime) -> None:
    """Put the items in. Rows that left the feed go, but an empty answer may be
    a fault of the site, so it takes none away: they go when they expire."""
    with conn.transaction():
        for doc in docs:
            row = dataclasses.asdict(doc)
            row.update(source=src.name, now=now, licence_note=src.licence_note, sha=content_sha256(doc))
            conn.execute(UPSERT_SQL, row)
        if docs and not src.accumulate:
            conn.execute(GONE_SQL, (src.name, now))
        conn.execute(SUCCESS_SQL, {"source": src.name, "now": now, "items": len(docs)})


def embed_pending(
    conn: t.Any,
    embedder: EmbedClient,
    space: str,
    sources: list[str],
    pause: t.Callable[[float], None] = time.sleep,
    clock: t.Callable[[], float] = time.monotonic,
    until: float = float("inf"),
) -> int:
    """Embed the rows that have no vector of ``space``. A row that fails is
    followed by one call for a known text. When that one answers, the row alone
    is at fault and is skipped. A refusal, or a known text that fails too, ends
    the step. Every call counts toward ``MAX_EMBEDS``, and none begins after
    ``until`` or ``EMBED_SECONDS`` on ``clock``."""
    until = min(until, clock() + EMBED_SECONDS)
    conn.execute(SHARED_SQL, {"sources": sources, "model": space})
    rows = conn.execute(UNEMBEDDED_SQL, {"sources": sources, "model": space, "limit": MAX_EMBEDS}).fetchall()
    done = calls = skipped = 0

    def ask(text: str) -> tuple[list[float] | None, str | None]:
        nonlocal calls
        if calls:
            pause(EMBED_GAP)
        calls += 1
        return embedder.embed_result(text)

    for row_id, title, match_terms, text, sha in rows:
        if calls >= MAX_EMBEDS or skipped >= MAX_SKIPPED or clock() >= until:
            log.warning("embedding rests after %d of %d texts, %d of them failed", done, len(rows), skipped)
            break
        vec, reason = ask(embed_text(title, match_terms, text))
        if vec is None:
            late = clock() >= until
            if reason != SKIP_FAILED or embedder.refused or late or ask(EMBED_PROBE)[0] is None:
                log.warning("embedding stopped after %d of %d texts", done, len(rows))
                break
            skipped += 1
            log.warning("row %d has no vector, the embedder answers others", row_id)
            continue
        conn.execute(EMBEDDED_SQL, {"vec": vector_literal(vec), "model": space, "id": row_id, "sha": sha})
        done += 1
    return done


def run(
    conn: t.Any,
    get: t.Callable[[str], bytes],
    now: t.Callable[[], dt.datetime] = lambda: dt.datetime.now(UTC),
    embedder: EmbedClient | None = None,
    space: str = "",
    sources: t.Iterable[Source] = SOURCES,
    force: bool = False,
    pause: t.Callable[[float], None] = time.sleep,
    clock: t.Callable[[], float] = time.monotonic,
) -> int:
    """One pass. Returns the exit status."""
    began = clock()
    if not conn.execute("SELECT pg_try_advisory_lock(%s)", (LOCK_KEY,)).fetchone()[0]:
        log.warning("another run holds the lock")
        return 0
    try:
        state = conn.execute(STATE_SQL).fetchall()
        last = {row[0]: row[1] for row in state}
        had_items = {row[0] for row in state if row[3]}
        on = [s for s in sources if s.enabled]
        asked = failed = 0
        for src in on:
            at = now()
            if not force and src.name in last and last[src.name] + src.interval - EARLY > at:
                continue
            asked += 1
            try:
                try:
                    docs = read_source(src, get, at)
                except NoItems:
                    if src.name not in had_items:
                        raise
                    docs = []
                try:
                    store(conn, src, docs, at)
                except Exception as exc:  # pylint: disable=broad-except
                    if getattr(conn, "closed", False):
                        raise
                    # One value PostgreSQL refuses fails its source alone.
                    raise SourceError(f"rows not stored ({exc.__class__.__name__})") from exc
                if docs:
                    log.info("%s: %d items", src.name, len(docs))
                else:
                    log.warning("%s answered with no item, rows it had stay until they expire", src.name)
            except SourceError as exc:
                failed += 1
                conn.execute(FAILURE_SQL, {"source": src.name, "now": at, "error": str(exc)})
                log.warning("%s failed, its last good rows stay: %s", src.name, exc)
        conn.execute(EXPIRED_SQL, (now(),))
        conn.execute(OFF_SQL, ([s.name for s in SOURCES if s.enabled],))
        if embedder is not None:
            names = [s.name for s in on if s.embed]
            done = embed_pending(conn, embedder, space, names, pause, clock, began + RUN_SECONDS)
            log.info("%d texts embedded", done)
        return 1 if asked and failed == asked else 0
    finally:
        conn.execute("SELECT pg_advisory_unlock(%s)", (LOCK_KEY,))


def status(conn: t.Any, now: dt.datetime, sources: t.Iterable[Source] = SOURCES) -> dict[str, t.Any]:
    """The run state of every source, for people and alerts. ``ok`` is false
    when a source that is on has no success inside its ``stale_after``.
    ``failing`` names each source whose last read failed, stale or not.
    ``empty`` names each one whose last answer held no current item. Rows it had before
    stay until they expire."""
    state = {row[0]: row[1:] for row in conn.execute(STATE_SQL).fetchall()}

    def iso(value: dt.datetime | None) -> str | None:
        return value.astimezone(UTC).isoformat(timespec="seconds") if value else None

    out = []
    for src in sources:
        row: dict[str, t.Any] = {"source": src.name, "title": src.title, "enabled": src.enabled}
        if src.enabled:
            attempt, success, items, failures, error = state.get(src.name, (None, None, 0, 0, None))
            row.update(
                last_attempt=iso(attempt),
                last_success=iso(success),
                items=items,
                failures=failures,
                error=error,
                empty=success is not None and not failures and not items,
                stale=success is None or now - success > src.stale_after,
            )
        else:
            row["reason"] = src.off_reason
        out.append(row)
    return {
        "generated_at": iso(now),
        "ok": not any(r.get("stale") for r in out),
        "failing": [r["source"] for r in out if r.get("failures")],
        "empty": [r["source"] for r in out if r.get("empty")],
        "sources": out,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m xoxd_search.ingest", description="Fill the local index once.")
    parser.add_argument("--status", action="store_true", help="print the state of every source as JSON and stop")
    parser.add_argument("--dry-run", action="store_true", help="read the sources and print counts, with no database")
    parser.add_argument("--force", action="store_true", help="ask every source, due or not")
    parser.add_argument("--source", action="append", choices=[s.name for s in SOURCES if s.enabled], metavar="NAME")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    sources = [BY_NAME[name] for name in args.source] if args.source else list(SOURCES)

    if args.dry_run:
        fetcher, results = Fetcher(), []
        for src in (s for s in sources if s.enabled):
            try:
                results.append(f"{src.name}: {len(read_source(src, fetcher.get, dt.datetime.now(UTC)))} items")
            except SourceError as exc:
                results.append(f"{src.name}: failed, {exc}")
        print("\n".join(results))
        return 1 if results and all(": failed, " in r for r in results) else 0

    url = os.environ.get("SEARXNG_PG_CACHE_URL", "").strip()
    if not url:
        log.error("SEARXNG_PG_CACHE_URL is not set")
        return 2
    import psycopg  # pylint: disable=import-outside-toplevel

    try:
        with psycopg.connect(url, autocommit=True, connect_timeout=10) as conn:
            if args.status:
                print(json.dumps(status(conn, dt.datetime.now(UTC), sources), indent=2))
                return 0
            cfg = dataclasses.replace(Config.from_env(), embed_timeout=EMBED_TIMEOUT)
            embedder = EmbedClient(cfg) if cfg.embedding_enabled else None
            return run(conn, Fetcher().get, embedder=embedder, space=cfg.embed_space, sources=sources, force=args.force)
    except psycopg.Error as exc:
        # The class alone: a message can hold the address.
        log.error("the database cannot be used: %s", exc.__class__.__name__)
        return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
