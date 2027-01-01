# SPDX-License-Identifier: AGPL-3.0-or-later
"""The stored provider of the local search: ``local_docs`` in PostgreSQL (TIN-8889).

:func:`stored_items` is a provider of ``xoxd_search/local.py``. It ranks with
three legs and joins them by reciprocal rank:

- full text over title, match words, place and text
- trigrams over the title, for typing mistakes, when pg_trgm is there
- bge-m3 neighbours, when the word legs gave no strong match

The word legs answer first. The neighbours get what is left of the deadline,
so a slow, busy or missing embedder costs its leg and nothing else. Every error
fails open to fewer items. Each statement leaves out expired rows and events
that have ended, whatever the ingest job did last.

A query that only asks what is on ("events this weekend", "LA news") has no
word to match. It lists the coming events or the newest news instead.

An item scores at ``local.STRONG`` or above only when words, not a guess, tie
it to the query: every query word is in its title, match words or place, or the
title is a close misspelling, or the visitor asked for local events or news by
name. A neighbour alone never does. Both bands stay under the in-memory
provider's own, so a live tool card with its availability wins over its stored
copy.

It imports nothing from ``searx``. It logs no query.
"""

from __future__ import annotations

import concurrent.futures
import dataclasses
import datetime as dt
import json
import logging
import os
import re
import threading
import time
import typing as t

from . import config as _config
from .embed import EmbedClient, normalize_query, vector_literal
from .local import STRONG, LocalItem
from .sources import when
from .vectors import VectorCache

log = logging.getLogger("xoxd_search.local_index")

# Neither number is measured on live queries. The query set in tests/relevance
# is to set them.
NEAR_DISTANCE = 0.45
# Of each word. "sewng" and "sewing" share 0.444, "hang" and "hand" 0.429.
TYPO_FLOOR = 0.44

LEG_ROWS = 40
NEAR_ROWS = 12
SNIPPET_CHARS = 240
# The constant of reciprocal rank fusion.
RRF_K = 60
# Share of its words a query of three or more must find in an item.
COVERAGE = 0.6
# Seconds kept back from the embedder for the neighbour statement.
NEAR_SQL_MARGIN = 0.05
MIN_LEG_SECONDS = 0.01
# After a database error the index is not asked for this long.
ERROR_PAUSE = 30.0
# A missing pg_trgm is looked for again after this long.
TRGM_RECHECK = 300.0
MAX_WORDS = 12

_COLUMNS = "d.id, d.source, d.kind, d.title, d.url, d.text, d.place, d.starts_at, d.ends_at"
_LIVE = """d.expires_at > now() AND (d.ends_at IS NULL OR d.ends_at > now())
  AND (%(kind)s::text IS NULL OR d.kind = %(kind)s)
  AND (%(until)s::timestamptz IS NULL OR d.starts_at IS NULL
       OR (d.starts_at < %(until)s AND COALESCE(d.ends_at, d.expires_at) > %(since)s))"""

TRGM_SQL = "SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm'"

# A word of four letters or more also matches a longer word it starts, except
# in news, where "port" must not bring every Portland headline.
WORDS_SQL = f"""
WITH q AS MATERIALIZED (
    SELECT '''' || lex || '''' AS lex, CASE WHEN length(lex) >= 4 THEN ':*' ELSE ':' END AS pre
    FROM unnest(tsvector_to_array(to_tsvector('english', %(q)s))) AS lex
), a AS MATERIALIZED (
    SELECT count(*) AS n, string_agg(lex || rtrim(pre, ':'), ' | ')::tsquery AS hit FROM q
)
SELECT {_COLUMNS}, a.n, c.every, c.key, c.title
FROM a CROSS JOIN local_docs d CROSS JOIN LATERAL (
    SELECT count(*) FILTER (WHERE d.tsv @@ (lex || p)::tsquery) AS every,
           count(*) FILTER (WHERE d.tsv @@ (lex || p || 'AB')::tsquery) AS key,
           count(*) FILTER (WHERE d.tsv @@ (lex || p || 'A')::tsquery) AS title
    FROM q, LATERAL (SELECT CASE WHEN d.kind = 'news' THEN ':' ELSE pre END AS p) AS x
) AS c
WHERE a.n > 0 AND d.tsv @@ a.hit AND {_LIVE}
ORDER BY c.title DESC, c.key DESC, c.every DESC, ts_rank_cd(d.tsv, a.hit) DESC,
         d.starts_at NULLS LAST, d.published_at DESC NULLS LAST, d.id
LIMIT {LEG_ROWS}
"""

# Every word must be close to a word of the title. Compared as a whole,
# "metal music" would be half a "Metal Detector". The longest word drives the
# index.
TYPO_SQL = f"""
SELECT {_COLUMNS}, c.near
FROM local_docs d CROSS JOIN LATERAL (
    SELECT min(strict_word_similarity(w, d.title)) AS near FROM unnest(string_to_array(%(q)s, ' ')) AS w
) AS c
WHERE d.title %%>> %(longest)s AND c.near > {TYPO_FLOOR} AND d.kind <> 'news' AND {_LIVE}
ORDER BY c.near DESC, d.id
LIMIT {LEG_ROWS}
"""

NEAR_SQL = f"""
SELECT {_COLUMNS}, d.embedding <=> %(vec)s::halfvec AS distance
FROM local_docs d
WHERE d.embedding IS NOT NULL AND d.embed_model = %(model)s AND {_LIVE}
ORDER BY d.embedding <=> %(vec)s::halfvec
LIMIT {NEAR_ROWS}
"""

# The next items of every source in turn, so one busy calendar does not push
# the others off a short list. They are then shown in order of time.
LIST_SQL = f"""
SELECT * FROM (
    SELECT {_COLUMNS}, d.published_at, row_number() OVER (
        PARTITION BY d.source
        ORDER BY CASE WHEN d.kind = 'news' THEN NULL ELSE d.starts_at END, d.published_at DESC NULLS LAST, d.id
    ) AS turn
    FROM local_docs d
    WHERE {_LIVE}
) AS d
ORDER BY d.turn, d.starts_at NULLS LAST, d.published_at DESC NULLS LAST, d.id
LIMIT %(limit)s
"""


# --- what the query asks ------------------------------------------------------

_WORD = re.compile(r"[^\W_]+")
# The words for events and news in the site's languages. Every non-English
# one is a machine draft.
EVENT_WORDS = frozenset(
    "event events happening happenings evento eventos événement événements evenement evenements "
    "dhacdo dhacdooyin فعاليات".split()
)
NEWS_WORDS = frozenset("news headlines noticias notícias nouvelles actualités actualites wararka أخبار".split())
_THINGS_TO_DO = re.compile(r"\bthings? to do\b|\bwhat(?:'|’)?s (?:on|going on|happening)\b", re.I)
PLACE_WORDS = frozenset("la l a lewiston auburn maine me near nearby here local downtown twin cities area".split())
FILLER = frozenset(
    "a an the i my we our you is are am do does can could in on at of for to and or with any some there "
    "where when how what which who s this next upcoming coming find show get need want please "
    "borrow borrowing rent lend loan tool tools de del du des da en em el le les à".split()
)
TIME_WORDS = frozenset("today tonight tomorrow weekend week".split())


@dataclasses.dataclass(frozen=True)
class Ask:
    """What a query asks of the index. ``words`` holds what is left to match."""

    words: str
    kind: str | None = None
    since: dt.datetime | None = None
    until: dt.datetime | None = None


def _window(words: list[str], now: dt.datetime) -> tuple[dt.datetime | None, dt.datetime | None]:
    """The Eastern days the query names, as an open interval in UTC."""
    day = when.to_local(now).replace(hour=0, minute=0, second=0, microsecond=0)
    one = dt.timedelta(days=1)
    later = dt.timedelta(days=7) if "next" in words else dt.timedelta()
    if "weekend" in words:
        # Friday from 5 PM to the end of Sunday. On a Sunday it is today.
        monday = day - day.weekday() * one + later
        start, end = monday + 4 * one + dt.timedelta(hours=17), monday + 7 * one
    elif "week" in words:
        start = day - day.weekday() * one + later
        end = start + 7 * one
    elif "tomorrow" in words:
        start, end = day + one, day + 2 * one
    elif "today" in words or "tonight" in words:
        start, end = day, day + one
    else:
        return None, None
    return max(when.to_utc(start), now), when.to_utc(end)


def read_query(query: str, now: dt.datetime) -> Ask:
    text = normalize_query(query)[:200]
    asked = _THINGS_TO_DO.sub(" events ", text)
    words = [w.casefold() for w in _WORD.findall(asked)]
    since, until = _window(words, now)
    kind = None
    if EVENT_WORDS.intersection(words) or "weekend" in words or "tonight" in words:
        kind = "event"
    elif NEWS_WORDS.intersection(words):
        kind = "news"
        since = until = None
    drop = PLACE_WORDS | FILLER | TIME_WORDS | (EVENT_WORDS | NEWS_WORDS if kind else frozenset())
    left = [w for w in dict.fromkeys(words) if w not in drop]
    # "concert tonight" names its own word, so a notice may answer it too.
    if left and kind == "event" and not EVENT_WORDS.intersection(words):
        kind = None
    return Ask(" ".join(left[:MAX_WORDS]), kind, since, until)


# --- ranking ------------------------------------------------------------------


# (lowest, span) of the scores of sure and of other matches.
SURE = (STRONG + 0.02, 0.16)
LOOSE = (0.12, 0.2)


@dataclasses.dataclass
class _Hit:
    row: tuple
    fused: float = 0.0
    strong: bool = False

    @property
    def score(self) -> float:
        """``fused`` is 1 for an item that leads all three legs."""
        low, span = SURE if self.strong else LOOSE
        return low + span * min(self.fused * (RRF_K + 1) / 3, 1.0)


def _singular(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def _same_thing(words: str, title: str) -> bool:
    """Does the query end in the noun a tool's name ends in? "table saw" and
    "Hand saw" do. "saw movie" does not."""
    names = [w.casefold() for w in _WORD.findall(title.partition("(")[0])]
    return bool(names) and _singular(words.split()[-1]) == _singular(names[-1])


def _judge(words: str, row: tuple) -> tuple[bool, bool]:
    """(keep, strong) for one row of the full text leg."""
    kind, title = row[2], row[3]
    n, every, key, in_title = row[9:13]
    need = n if n <= 2 else COVERAGE * n
    if kind == "news":
        # A word in passing in an excerpt says little. The headline must match.
        every = in_title
    strong = key == n and (n >= 2 or (in_title == n and kind != "news"))
    return every >= need or (kind == "tool" and in_title > 0 and _same_thing(words, title)), strong


def _item(row: tuple, score: float) -> LocalItem:
    _, source, kind, title, url, text, place, starts_at, ends_at = row[:9]
    if kind == "tool" and not text:
        text = f"Tool to borrow from the {place}."
    if len(text) > SNIPPET_CHARS:
        text = text[: SNIPPET_CHARS - 3].rpartition(" ")[0] + "..."
    return LocalItem(source, kind, title, url, text, place or None, starts_at, ends_at, round(score, 4))


class LocalIndex:
    def __init__(
        self,
        pool: t.Any,
        embedder: EmbedClient | None = None,
        space: str = _config.EMBED_MODEL,
        vectors: t.Callable[[], VectorCache | None] = lambda: None,
        near_distance: float = NEAR_DISTANCE,
        clock: t.Callable[[], float] = time.monotonic,
        now: t.Callable[[], dt.datetime] = lambda: dt.datetime.now(when.UTC),
    ):
        self.pool = pool
        self.embedder = embedder
        self.space = space
        self.near_distance = near_distance
        self._vectors = vectors
        self._clock = clock
        self._now = now
        self._trgm: bool | None = None
        self._trgm_at = 0.0
        self._off_until = 0.0
        # The embed client itself refuses a call past its in-flight cap.
        self._embeds = concurrent.futures.ThreadPoolExecutor(2, thread_name_prefix="xoxd-local-embed")

    def _run(self, sql: str, params: dict[str, t.Any], deadline: float) -> list[tuple] | None:
        """The rows of one leg inside the deadline, or None on any failure."""
        left = deadline - self._clock()
        if left < MIN_LEG_SECONDS or self._clock() < self._off_until:
            return None
        try:
            with self.pool.connection(timeout=left) as conn, conn.transaction():
                left = max(deadline - self._clock(), MIN_LEG_SECONDS)
                conn.execute(
                    "SELECT set_config('statement_timeout', %s, true), "
                    "set_config('pg_trgm.strict_word_similarity_threshold', %s, true)",
                    (f"{int(left * 1000)}ms", str(TYPO_FLOOR)),
                )
                return conn.execute(sql, params).fetchall()
        except Exception as exc:  # pylint: disable=broad-except
            name = exc.__class__.__name__
            if sql == TYPO_SQL and name.startswith("Undefined"):
                # Installed, but not where this role looks for functions.
                self._trgm, self._trgm_at = False, self._clock()
            elif name not in ("QueryCanceled", "PoolTimeout"):
                # No table yet, or no database: do not ask on every search.
                self._off_until = self._clock() + ERROR_PAUSE
                log.warning("local index off for %.0f seconds: %s", ERROR_PAUSE, name)
            return None

    def _has_trgm(self, deadline: float) -> bool:
        if self._trgm or (self._trgm is False and self._clock() - self._trgm_at < TRGM_RECHECK):
            return bool(self._trgm)
        rows = self._run(TRGM_SQL, {}, deadline)
        if rows is None:
            return False
        if not rows and self._trgm is None:
            log.warning("pg_trgm is not installed: local search runs without typing-mistake matching")
        self._trgm, self._trgm_at = bool(rows), self._clock()
        return self._trgm

    def _embed(self, query: str) -> list[float] | None:
        vectors = self._vectors()
        vec = vectors.get(query) if vectors is not None else None
        if vec is None and self.embedder is not None:
            vec = self.embedder.embed(query)
            if vec is not None and vectors is not None:
                vectors.put(query, vec)
        return vec

    def _vector(self, query: str, deadline: float) -> list[float] | None:
        left = deadline - self._clock() - NEAR_SQL_MARGIN
        if self.embedder is None or left <= 0 or self._clock() < self._off_until:
            return None
        call = self._embeds.submit(self._embed, query)
        try:
            return call.result(left)
        except Exception as exc:  # pylint: disable=broad-except
            # Late: a call that runs ends on its own thread under its own
            # timeout, and one that still waits is dropped.
            call.cancel()
            log.debug("local neighbours skipped: %s", exc.__class__.__name__)
            return None

    def items(self, query: str, limit: int, deadline_s: float) -> list[LocalItem]:
        deadline = self._clock() + deadline_s
        ask = read_query(query, self._now())
        params = {"q": ask.words, "kind": ask.kind, "since": ask.since, "until": ask.until}
        if limit < 1:
            return []
        if not ask.words:
            return self._listing(ask, params, limit, deadline)

        hits: dict[int, _Hit] = {}

        def add(rows: t.Iterable[tuple[tuple, bool]]) -> None:
            for rank, (row, strong) in enumerate(rows, 1):
                hit = hits.setdefault(row[0], _Hit(row))
                hit.fused += 1.0 / (RRF_K + rank)
                hit.strong = hit.strong or strong

        judged = ((row, *_judge(ask.words, row)) for row in self._run(WORDS_SQL, params, deadline) or [])
        add([(row, strong) for row, keep, strong in judged if keep])
        # Three letters share trigrams with half the dictionary.
        if len(ask.words) >= 4 and self._has_trgm(deadline):
            add([(row, True) for row in self._run(TYPO_SQL, {**params, "longest": max(ask.words.split(), key=len)}, deadline) or []])
        if not any(h.strong for h in hits.values()):
            vec = self._vector(normalize_query(query), deadline)
            if vec is not None:
                near = {**params, "vec": vector_literal(vec), "model": self.space}
                rows = self._run(NEAR_SQL, near, deadline) or []
                add([(row, False) for row in rows if row[9] <= self.near_distance])
        ranked = sorted(hits.values(), key=lambda h: (-h.score, h.row[0]))[:limit]
        return [_item(h.row, h.score) for h in ranked]

    def _listing(self, ask: Ask, params: dict[str, t.Any], limit: int, deadline: float) -> list[LocalItem]:
        if ask.kind is None:
            return []
        params = {**params, "limit": limit}
        rows = self._run(LIST_SQL, params, deadline)
        if rows == [] and ask.until is not None:
            # Nothing on those days: the next ones, each with its date.
            rows = self._run(LIST_SQL, {**params, "since": None, "until": None}, deadline)
        low, span = SURE
        if ask.kind == "news":
            rows = sorted(rows or [], key=lambda row: row[9], reverse=True)
        else:
            rows = sorted(rows or [], key=lambda row: row[7])
        return [_item(row, low + span * (1 - at / len(rows))) for at, row in enumerate(rows)]


# --- the process's index ------------------------------------------------------

_LOCK = threading.Lock()
_INDEX: LocalIndex | None = None


def near_distance(env: t.Mapping[str, str] | None = None) -> float:
    """``XOXD_LOCAL_NEAR_DISTANCE``: the cosine distance past which a
    neighbour is not shown."""
    value = _config._float(os.environ if env is None else env, "XOXD_LOCAL_NEAR_DISTANCE", NEAR_DISTANCE)
    if not 0.0 < value < 1.0:
        raise ValueError("XOXD_LOCAL_NEAR_DISTANCE must be a cosine distance between 0 and 1")
    return value


def _index() -> LocalIndex | None:
    global _INDEX  # pylint: disable=global-statement
    from . import runtime  # pylint: disable=import-outside-toplevel

    pool = runtime.pool()
    if pool is None:
        return None

    def vectors() -> VectorCache | None:
        cache = runtime.result_cache()
        return cache.vectors if cache is not None else None

    with _LOCK:
        if _INDEX is None or _INDEX.pool is not pool:
            _INDEX = LocalIndex(pool, runtime.embedder(), runtime.config().embed_space, vectors, near_distance())
        return _INDEX


def stored_items(query: str, lang: str, limit: int, deadline_s: float) -> list[LocalItem]:
    """The provider over ``local_docs``. Empty without a database. ``lang`` is
    not used: the stored text is English and the neighbours cross languages."""
    index = _index()
    return [] if index is None else index.items(query, limit, deadline_s)


# --- the status ---------------------------------------------------------------

STATUS_PATH = "/local/status.json"
STATUS_SECONDS = 1.0


def status_reply() -> tuple[int, bytes, dict[str, str]]:
    """Status code, JSON body and headers of ``STATUS_PATH``: when each source
    last answered. 503 when the state cannot be read. It names public sources
    and holds no query, address or setting."""
    from . import ingest, runtime  # pylint: disable=import-outside-toplevel

    headers = {"Cache-Control": "public, max-age=60", "X-Content-Type-Options": "nosniff"}
    try:
        with runtime.pool().connection(timeout=STATUS_SECONDS) as conn, conn.transaction():
            conn.execute("SELECT set_config('statement_timeout', '1000ms', true)")
            reply = ingest.status(conn, dt.datetime.now(when.UTC))
    except Exception as exc:  # pylint: disable=broad-except
        log.warning("local status not read: %s", exc.__class__.__name__)
        return 503, b'{"ok": false, "error": "the local index cannot be read"}', {**headers, "Cache-Control": "no-store"}
    return 200, json.dumps(reply).encode(), headers
