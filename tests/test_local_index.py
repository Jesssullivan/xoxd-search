# SPDX-License-Identifier: AGPL-3.0-or-later
"""The stored provider's reading of a query, its ranking and its deadline
(TIN-8889). The pool answers each statement from a table of rows.
tests/test_local_pg.py runs the statements themselves."""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).absolute().parents[1]
sys.path.insert(0, str(ROOT))

from xoxd_search import local, local_index as li, runtime  # noqa: E402

UTC = dt.timezone.utc
# Friday, January 1, 2027, 1:00 in the morning in Lewiston.
NOW = dt.datetime(2027, 1, 1, 6, 0, tzinfo=UTC)


class UndefinedTable(Exception):
    pass


class UndefinedFunction(Exception):
    pass


class Pool:
    """``rows`` maps a statement to its rows, a list of them to give in turn
    or an exception to raise."""

    def __init__(self, rows=None, trgm=True):
        self.rows = {li.TRGM_SQL: [(1,)] if trgm else [], **(rows or {})}
        self.asked = []

    @contextlib.contextmanager
    def connection(self, timeout):
        assert timeout > 0
        yield self

    @contextlib.contextmanager
    def transaction(self):
        yield

    def execute(self, sql, params=None):
        if "set_config" in sql:
            return None
        self.asked.append((sql, params))
        rows = self.rows.get(sql, [])
        if isinstance(rows, Exception):
            raise rows

        class Rows:
            fetchall = staticmethod(lambda: rows)

        return Rows

    def count(self, sql):
        return sum(s == sql for s, _ in self.asked)


def row(i, *extra, kind="tool", title="Circular Saw", text="", starts=None):
    return (i, "src", kind, title, f"https://a.org/{i}", text, "Here", starts, None, *extra)


class Embedder:
    def __init__(self, wait=0.0):
        self.wait, self.texts = wait, []

    def embed(self, text):
        self.texts.append(text)
        time.sleep(self.wait)
        return [1.0] + [0.0] * 1023


def index(rows=None, embedder=None, trgm=True, **kw):
    return li.LocalIndex(Pool(rows, trgm), embedder, now=lambda: NOW, **kw)


# --- reading the query ----------------------------------------------------------


@pytest.mark.parametrize(
    "query, words, kind",
    [
        ("drill", "drill", None),
        ("borrow a drill in Lewiston", "drill", None),
        ("what do I need to cut plywood", "cut plywood", None),
        ("LA events", "", "event"),
        ("events this weekend", "", "event"),
        ("things to do in Lewiston-Auburn", "", "event"),
        ("What's happening tonight?", "", "event"),
        ("jazz events", "jazz", "event"),
        ("jazz tonight", "jazz", None),
        ("Lewiston news", "", "news"),
        ("noticias de Lewiston", "", "news"),
        ("événements", "", "event"),
        ("los angeles events", "los angeles", "event"),
        ("tools", "", None),
        ("a & b | c:* ' \\ !", "b c", None),
        ("", "", None),
    ],
)
def test_read_query(query, words, kind):
    ask = li.read_query(query, NOW)
    assert (ask.words, ask.kind) == (words, kind)


@pytest.mark.parametrize(
    "query, since, until",
    [
        ("events today", NOW, (2, 5)),
        ("events tomorrow", (2, 5), (3, 5)),
        ("events this weekend", (1, 22), (4, 5)),
        ("events next weekend", (8, 22), (11, 5)),
        ("events this week", NOW, (4, 5)),
        ("events next week", (4, 5), (11, 5)),
    ],
)
def test_days_are_eastern(query, since, until):
    ask = li.read_query(query, NOW)
    at = lambda v: v if isinstance(v, dt.datetime) else dt.datetime(2027, 1, *v, tzinfo=UTC)  # noqa: E731
    assert (ask.since, ask.until) == (at(since), at(until))


# --- ranking ----------------------------------------------------------------------


def judge(words, kind, title, n, every, key, in_title):
    return li._judge(words, row(1, n, every, key, in_title, kind=kind, title=title))


def test_what_is_kept_and_what_is_strong():
    assert judge("drill", "tool", "Cordless Drill (18v)", 1, 1, 1, 1) == (True, True)
    assert judge("cut plywood", "tool", "Circular Saw", 2, 2, 2, 0) == (True, True)
    assert judge("plywood", "tool", "Circular Saw", 1, 1, 1, 0) == (True, False)  # one job word alone
    assert judge("cut hair", "tool", "Circular Saw", 2, 1, 1, 0) == (False, False)
    assert judge("table saw", "tool", "Hand saw", 2, 1, 1, 1) == (True, False)
    assert judge("saw movie", "tool", "Hand saw", 2, 1, 1, 1) == (False, False)
    assert judge("live music", "event", "Open mic", 2, 2, 0, 0) == (True, False)  # only in the text
    assert judge("fire", "news", "Crews at work", 1, 1, 0, 0) == (False, False)
    assert judge("fire", "news", "Fire downtown", 1, 1, 1, 1) == (True, False)
    assert judge("school fire", "news", "Fire at a school", 2, 2, 2, 2) == (True, True)


def test_an_item_two_legs_agree_on_leads_and_scores_split_at_strong():
    ix = index({
        li.WORDS_SQL: [row(1, 1, 1, 1, 1, title="Drill press"), row(2, 1, 1, 1, 1, title="Drill"), row(3, 1, 1, 0, 0, title="Bits")],
        li.TYPO_SQL: [row(2, 1.0, title="Drill")],
    })
    items = ix.items("drill", 5, 1.0)
    assert [i.title for i in items] == ["Drill", "Drill press", "Bits"]
    assert [i.score >= local.STRONG for i in items] == [True, True, False]
    assert all(0 < i.score < 0.8 for i in items)
    assert items[0].snippet == "Tool to borrow from the Here."
    assert [i.title for i in ix.items("drill", 1, 1.0)] == ["Drill"]


def test_neighbours_answer_when_words_do_not_and_never_strongly():
    gateway = Embedder()
    near = [row(1, 0.3), row(2, 0.9, title="Karaoke machine")]
    ix = index({li.NEAR_SQL: near}, gateway)
    items = ix.items("make a bookcase", 5, 1.0)
    assert [i.title for i in items] == ["Circular Saw"]  # the far one is under the floor
    assert items[0].score < local.STRONG and gateway.texts == ["make a bookcase"]
    (params,) = [p for s, p in ix.pool.asked if s == li.NEAR_SQL]
    assert params["model"] == "bge-m3-q8_0"


def test_a_strong_word_match_asks_no_embedder():
    gateway = Embedder()
    assert index({li.WORDS_SQL: [row(1, 1, 1, 1, 1)]}, gateway).items("saw", 5, 1.0)
    assert gateway.texts == []


def test_a_kept_query_vector_is_used_first():
    class Vectors:
        get = staticmethod(lambda q: [1.0] + [0.0] * 1023)

    gateway = Embedder()
    ix = index({li.NEAR_SQL: [row(1, 0.1)]}, gateway, vectors=Vectors)
    assert ix.items("bookcase", 5, 1.0) and gateway.texts == []


# --- time and failure ---------------------------------------------------------------


def test_words_answer_on_time_when_the_embedder_is_late():
    ix = index({li.WORDS_SQL: [row(1, 1, 1, 1, 0)], li.NEAR_SQL: [row(2, 0.1)]}, Embedder(wait=1.0))
    started = time.monotonic()
    items = ix.items("plywood", 5, 0.2)
    assert time.monotonic() - started < 0.6
    assert [i.url for i in items] == ["https://a.org/1"] and ix.pool.count(li.NEAR_SQL) == 0


def test_an_embedder_that_raises_costs_its_leg_alone():
    class Broken:
        def embed(self, text):
            raise OSError("gateway")

    assert index({li.WORDS_SQL: [row(1, 1, 1, 1, 0)]}, Broken()).items("plywood", 5, 1.0)


def test_without_pg_trgm_full_text_still_answers():
    ix = index({li.WORDS_SQL: [row(1, 1, 1, 1, 1)]}, trgm=False)
    assert ix.items("saws", 5, 1.0) and ix.items("saws", 5, 1.0)
    assert ix.pool.count(li.TYPO_SQL) == 0 and ix.pool.count(li.TRGM_SQL) == 1  # looked for once


def test_a_trigram_function_this_role_cannot_see_costs_its_leg_alone():
    ix = index({li.WORDS_SQL: [row(1, 1, 1, 1, 1)], li.TYPO_SQL: UndefinedFunction()})
    assert ix.items("saws", 5, 1.0) and ix.items("saws", 5, 1.0)
    assert ix.pool.count(li.TYPO_SQL) == 1


def test_a_missing_table_gives_nothing_and_pauses_the_index():
    ix = index({li.WORDS_SQL: UndefinedTable()}, Embedder())
    assert ix.items("drill", 5, 1.0) == [] and ix.items("drill", 5, 1.0) == []
    assert ix.pool.count(li.WORDS_SQL) == 1 and ix.embedder.texts == []


def test_no_time_left_asks_nothing():
    ix = index({li.WORDS_SQL: [row(1, 1, 1, 1, 1)]})
    assert ix.items("drill", 5, 0.0) == [] and ix.pool.asked == []


# --- lists ------------------------------------------------------------------------------


def test_a_list_is_strong_and_in_order_of_time():
    later, sooner = (row(i, None, 1, kind="event", starts=NOW + dt.timedelta(days=i)) for i in (5, 2))
    items = index({li.LIST_SQL: [later, sooner]}).items("LA events", 5, 1.0)
    assert [i.url[-1] for i in items] == ["2", "5"]
    assert all(i.score >= local.STRONG for i in items) and items[0].score > items[1].score


def test_an_empty_weekend_lists_the_next_events():
    ix = index()
    ix.items("events this weekend", 5, 1.0)
    first, second = [p for s, p in ix.pool.asked if s == li.LIST_SQL]
    assert first["until"] and second["until"] is None and second["kind"] == "event"


def test_a_query_of_places_alone_lists_nothing():
    ix = index()
    assert ix.items("Lewiston Maine", 5, 1.0) == [] and ix.pool.asked == []


# --- wiring -----------------------------------------------------------------------------


def test_it_is_a_provider_of_local_lookup():
    assert "xoxd_search.local_index:stored_items" in local.PROVIDERS
    runtime.reset()
    try:
        assert li.stored_items("drill", "en", 5, 0.1) == []  # no database
    finally:
        runtime.reset()


def test_the_distance_setting():
    assert li.near_distance({}) == li.NEAR_DISTANCE
    assert li.near_distance({"XOXD_LOCAL_NEAR_DISTANCE": "0.3"}) == 0.3
    for bad in ("0", "1", "nan"):
        with pytest.raises(ValueError):
            li.near_distance({"XOXD_LOCAL_NEAR_DISTANCE": bad})


def test_status_reply_without_a_database_is_503(monkeypatch):
    monkeypatch.setattr(runtime, "pool", lambda: None)
    code, body, headers = li.status_reply()
    assert code == 503 and json.loads(body)["ok"] is False and headers["Cache-Control"] == "no-store"


def test_status_reply_is_the_ingest_status(monkeypatch):
    monkeypatch.setattr(runtime, "pool", Pool)
    code, body, headers = li.status_reply()
    reply = json.loads(body)
    assert code == 200 and len(reply["sources"]) == 11 and headers["Cache-Control"] == "public, max-age=60"
    webapp = (ROOT / "third_party/searxng/searx/webapp.py").read_text(encoding="utf-8")
    assert "@app.route(xoxd_local_index.STATUS_PATH, methods=['GET'])\ndef xoxd_local_status():" in webapp


def test_lookups_from_many_threads():
    ix = index({li.WORDS_SQL: [row(1, 1, 1, 1, 1)]})
    out = []
    threads = [threading.Thread(target=lambda: out.append(len(ix.items("saw", 5, 2.0)))) for _ in range(8)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert out == [1] * 8
