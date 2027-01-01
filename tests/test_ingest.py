# SPDX-License-Identifier: AGPL-3.0-or-later
"""One pass of ``python -m xoxd_search.ingest`` (TIN-8889). The connection is
a stand-in that keeps what each statement was given. tests/test_local_pg.py
runs the statements themselves."""

from __future__ import annotations

import contextlib
import dataclasses
import datetime as dt
import json
import sys
from pathlib import Path

ROOT = Path(__file__).absolute().parents[1]
sys.path.insert(0, str(ROOT))

from xoxd_search import embed, ingest  # noqa: E402
from xoxd_search.sources import Doc, Source, SourceError  # noqa: E402
from xoxd_search.sources.registry import BY_NAME  # noqa: E402

UTC = dt.timezone.utc
NOW = dt.datetime(2027, 1, 1, 6, 0, tzinfo=UTC)
HOUR = dt.timedelta(hours=1)


def source(name, docs=(), **kw):
    def read(src, get, now):
        get(src.url)
        if isinstance(docs, Exception):
            raise docs
        return list(docs)

    return Source(name, name.title(), f"https://{name}.org/", "t", "r", "https://x.org/", "note", read=read, **kw)


def doc(title="T", url="https://a.org/1", **kw):
    return Doc(**{"kind": "event", "title": title, "url": url, "expires_at": NOW + HOUR, **kw})


class Conn:
    closed = False

    def __init__(self, state=(), locked=False, refuse=None):
        self.state, self.locked, self.refuse = list(state), locked, refuse
        self.calls = []

    @contextlib.contextmanager
    def transaction(self):
        yield

    def execute(self, sql, params=None):
        if self.refuse and sql == self.refuse:
            raise ValueError("refused")
        self.calls.append((sql, params))
        rows = []
        if "pg_try_advisory_lock" in sql:
            rows = [(not self.locked,)]
        elif sql == ingest.STATE_SQL:
            rows = self.state
        elif sql == ingest.UNEMBEDDED_SQL:
            rows = [(i, f"t{i}", "", "", f"sha{i}") for i in range(3)]

        class Rows:
            fetchall = staticmethod(lambda: rows)
            fetchone = staticmethod(lambda: rows[0])

        return Rows

    def given(self, sql):
        return [p for s, p in self.calls if s == sql]


def test_what_cannot_be_stored_is_cut_out_and_a_long_title_is_cut():
    odd = doc("A\0B \ud800" + "word " * 100, place="Hall " * 100, text="x\0")
    (got,) = ingest.read_source(source("a", [odd]), lambda u: b"", NOW)
    assert got.title.startswith("AB word") and len(got.title) <= ingest.TITLE_CHARS and got.title.endswith("word...")
    assert len(got.place) <= ingest.PLACE_CHARS and got.text == "x"


def run(conn, sources, **kw):
    asked = []
    code = ingest.run(conn, asked.append, now=lambda: NOW, sources=sources, pause=lambda s: None, **kw)
    return code, asked


def test_a_failed_source_keeps_its_rows_and_the_run_still_passes():
    conn = Conn()
    code, _ = run(conn, [source("a", [doc()]), source("b", SourceError("status 503"))])
    assert code == 0
    assert conn.given(ingest.SUCCESS_SQL) == [{"source": "a", "now": NOW, "items": 1}]
    assert conn.given(ingest.FAILURE_SQL) == [{"source": "b", "now": NOW, "error": "status 503"}]
    assert conn.given(ingest.GONE_SQL) == [("a", NOW)]  # nothing of b is deleted


def test_a_changed_feed_keeps_its_rows_and_is_a_failure():
    src = BY_NAME["dla-events"]
    body = (ROOT / "tests/fixtures/local/dla-events.json").read_bytes().replace(b'"utc_start_date"', b'"begins_utc"')
    conn = Conn()
    assert ingest.run(conn, lambda url: body, now=lambda: NOW, sources=[src]) == 1
    assert conn.given(ingest.GONE_SQL) == [] and conn.given(ingest.SUCCESS_SQL) == []
    assert conn.given(ingest.FAILURE_SQL)[0]["error"] == "1 rows came and none was usable"


def test_exit_is_one_only_when_every_asked_source_fails():
    bad = [source("a", SourceError("x")), source("b", KeyError("secret detail"))]
    conn = Conn()
    assert run(conn, bad)[0] == 1
    assert conn.given(ingest.FAILURE_SQL)[1]["error"] == "reader failed (KeyError)"
    off = source("c", [doc()], off_reason="Check needed: no feed.")
    code, asked = run(Conn(), [off])
    assert (code, asked) == (0, [])


def test_rows_the_database_refuses_fail_their_source_alone():
    conn = Conn(refuse=ingest.UPSERT_SQL)
    assert run(conn, [source("a", [doc()]), source("b", [])])[0] == 0
    assert conn.given(ingest.FAILURE_SQL)[0]["error"] == "rows not stored (ValueError)"


def test_only_due_sources_are_asked():
    state = [("a", NOW - 30 * HOUR / 60, None, 0, 0, None), ("b", NOW - 59.5 * HOUR / 60, None, 0, 0, None)]
    pair = [source("a"), source("b")]
    assert run(Conn(state), pair)[1] == ["https://b.org/"]
    assert run(Conn(state), pair, force=True)[1] == ["https://a.org/", "https://b.org/"]


def test_a_second_run_goes_home():
    conn = Conn(locked=True)
    assert run(conn, [source("a")]) == (0, [])
    assert len(conn.calls) == 1


def test_past_and_double_items_are_dropped_and_too_few_is_a_failure():
    docs = [doc("late", starts_at=NOW + 2 * HOUR), doc("early", starts_at=NOW + HOUR), doc("old", "https://a.org/2", expires_at=NOW)]
    assert [d.title for d in ingest.read_source(source("a", docs), lambda u: b"", NOW)] == ["early"]
    conn = Conn()
    assert run(conn, [source("a", [], min_items=1)])[0] == 1
    assert conn.given(ingest.GONE_SQL) == []


def test_an_empty_answer_takes_no_row_away_and_is_no_failure():
    conn = Conn([("a", NOW - HOUR, NOW - HOUR, 5, 0, None)])
    assert run(conn, [source("a", [])])[0] == 0
    assert conn.given(ingest.GONE_SQL) == [] == conn.given(ingest.FAILURE_SQL)
    assert conn.given(ingest.SUCCESS_SQL) == [{"source": "a", "now": NOW, "items": 0}]
    assert conn.given(ingest.EXPIRED_SQL) == [(NOW,)]  # its rows still go at their own time
    run(conn, [source("a", [doc()])], force=True)
    assert conn.given(ingest.GONE_SQL) == [("a", NOW)]


def test_a_source_that_must_have_items_fails_at_the_second_empty_answer():
    had, empty = ("a", NOW - HOUR, NOW - HOUR, 5, 0, None), ("a", NOW - HOUR, NOW - HOUR, 0, 0, None)
    first, second = Conn([had]), Conn([empty])
    assert run(first, [source("a", [], min_items=1)])[0] == 0
    assert first.given(ingest.FAILURE_SQL) == [] and first.given(ingest.SUCCESS_SQL)[0]["items"] == 0
    assert run(second, [source("a", [], min_items=1)])[0] == 1
    assert second.given(ingest.FAILURE_SQL)[0]["error"] == "0 items, expected 1 or more"
    assert first.given(ingest.GONE_SQL) == second.given(ingest.GONE_SQL) == []


def test_the_status_names_an_empty_source_apart_from_a_failing_one():
    state = [("a", NOW, NOW, 0, 0, None), ("b", NOW, NOW, 3, 0, None), ("c", NOW, NOW - HOUR, 0, 1, "status 503")]
    reply = ingest.status(Conn(state), NOW, [source(n) for n in "abcd"])
    assert reply["empty"] == ["a"] and reply["failing"] == ["c"]
    assert [r["empty"] for r in reply["sources"]] == [True, False, False, False]


def test_news_that_left_the_feed_stays():
    conn = Conn()
    run(conn, [source("a", [doc()], accumulate=True)])
    assert conn.given(ingest.GONE_SQL) == [] and len(conn.given(ingest.EXPIRED_SQL)) == 1


class Embedder:
    """Answers each text but those of ``bad``, until ``good`` calls are done."""

    refused = False

    def __init__(self, good=1000, bad=(), reason=embed.SKIP_FAILED):
        self.good, self.bad, self.reason, self.texts = good, bad, reason, []

    def embed_result(self, text):
        self.texts.append(text)
        if len(self.texts) > self.good:
            return None, self.reason
        if text.split(".")[0] in self.bad:
            return None, embed.SKIP_FAILED
        return [1.0] + [0.0] * 1023, None


def embedded(conn):
    return [p["id"] for p in conn.given(ingest.EMBEDDED_SQL)]


def test_embedding_asks_for_allowed_sources_and_stops_at_a_refusal():
    conn, gateway = Conn(), Embedder(good=1, reason=embed.SKIP_REFUSED)
    code, _ = run(conn, [source("a", embed=True), source("b")], embedder=gateway, space="bge-m3-q8_0")
    assert code == 0  # words still answer
    assert conn.given(ingest.UNEMBEDDED_SQL)[0]["sources"] == ["a"]
    assert len(gateway.texts) == 2 and embedded(conn) == [0]


def test_a_row_that_fails_alone_holds_back_no_other():
    conn, gateway = Conn(), Embedder(bad=("t0",))
    run(conn, [source("a", embed=True)], embedder=gateway, space="s")
    assert embedded(conn) == [1, 2] and gateway.texts[1] == ingest.EMBED_PROBE


def test_a_fault_of_the_network_ends_the_step():
    conn, gateway = Conn(), Embedder(good=1)
    run(conn, [source("a", embed=True)], embedder=gateway, space="s")
    # The row, then the known text. Row 2 is not asked for.
    assert embedded(conn) == [0] and len(gateway.texts) == 3 and gateway.texts[-1] == ingest.EMBED_PROBE


def test_a_503_ends_the_step_with_no_further_call():
    conn, gateway = Conn(), Embedder(good=1)
    gateway.refused = True
    run(conn, [source("a", embed=True)], embedder=gateway, space="s")
    assert embedded(conn) == [0] and len(gateway.texts) == 2


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class Slow(Embedder):
    """Every row times out and the known text is answered at once."""

    def __init__(self, clock):
        super().__init__()
        self.clock = clock

    def embed_result(self, text):
        self.texts.append(text)
        if text == ingest.EMBED_PROBE:
            return [1.0] + [0.0] * 1023, None
        self.clock.now += ingest.EMBED_TIMEOUT
        return None, embed.SKIP_FAILED


def many(monkeypatch, count):
    rows = [(i, f"t{i}", "", "", f"sha{i}") for i in range(count)]
    given = Conn.execute

    def execute(self, sql, params=None):
        reply = given(self, sql, params)
        if sql == ingest.UNEMBEDDED_SQL:
            reply.fetchall = staticmethod(lambda: rows)
        return reply

    monkeypatch.setattr(Conn, "execute", execute)


def test_a_half_outage_ends_the_step_after_a_few_rows(monkeypatch):
    many(monkeypatch, 60)
    conn, clock = Conn(), Clock()
    gateway = Slow(clock)
    run(conn, [source("a", embed=True)], embedder=gateway, space="s", clock=clock)
    assert embedded(conn) == [] and len(gateway.texts) == 2 * ingest.MAX_SKIPPED and clock.now <= 50


def test_the_step_and_the_run_have_a_time_limit(monkeypatch):
    many(monkeypatch, 60)
    monkeypatch.setattr(ingest, "MAX_SKIPPED", 1000)
    clock = Clock()
    run(Conn(), [source("a", embed=True)], embedder=Slow(clock), space="s", clock=clock)
    assert ingest.EMBED_SECONDS <= clock.now <= ingest.EMBED_SECONDS + ingest.EMBED_TIMEOUT
    # Sources that took most of the run leave the step what is left.
    clock = Clock()

    def slow(src, get, now):
        clock.now += ingest.RUN_SECONDS - 15
        return [doc()]

    late = dataclasses.replace(source("a", embed=True), read=slow)
    run(Conn(), [late], embedder=Slow(clock), space="s", clock=clock)
    assert clock.now <= ingest.RUN_SECONDS + ingest.EMBED_TIMEOUT < 480


def test_known_texts_count_toward_the_calls_of_a_run(monkeypatch):
    monkeypatch.setattr(ingest, "MAX_EMBEDS", 2)
    conn, gateway = Conn(), Embedder(bad=("t0",))
    run(conn, [source("a", embed=True)], embedder=gateway, space="s")
    assert embedded(conn) == [] and len(gateway.texts) == 2


def test_status_names_last_success_staleness_and_why_a_source_is_off():
    sources = [
        source("a"), source("b"), source("c"), source("d", off_reason="Permission needed: ask."),
    ]
    state = [("a", NOW, NOW - HOUR, 4, 0, None), ("b", NOW, NOW - 7 * HOUR, 2, 3, "status 503")]
    reply = json.loads(json.dumps(ingest.status(Conn(state), NOW, sources)))
    a, b, c, d = reply["sources"]
    assert reply["ok"] is False and reply["failing"] == ["b"]
    assert a["last_success"] == "2027-01-01T05:00:00+00:00" and not a["stale"] and a["items"] == 4
    assert b["stale"] and b["failures"] == 3 and b["error"] == "status 503"
    assert c["stale"] and c["last_success"] is None  # never answered
    assert d == {"source": "d", "title": "D", "enabled": False, "reason": "Permission needed: ask."}
    assert ingest.status(Conn(state), NOW, sources[:1])["ok"] is True
    # One failure shows at once, long before the source is stale.
    one = ingest.status(Conn([("a", NOW, NOW - HOUR, 4, 1, "status 503")]), NOW, sources[:1])
    assert one["ok"] is True and one["failing"] == ["a"]


def test_the_hash_covers_what_the_vector_is_made_from():
    one = doc(text="x")
    assert ingest.content_sha256(one) != ingest.content_sha256(dataclasses.replace(one, text="y"))
    assert ingest.content_sha256(one) == ingest.content_sha256(dataclasses.replace(one, starts_at=NOW))


def test_no_database_setting_is_exit_two(monkeypatch):
    monkeypatch.delenv("SEARXNG_PG_CACHE_URL", raising=False)
    assert ingest.main([]) == 2
