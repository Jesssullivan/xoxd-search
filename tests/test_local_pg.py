# SPDX-License-Identifier: AGPL-3.0-or-later
"""The local index against a real PostgreSQL with pgvector (TIN-8889).

Skipped unless ``XOXD_TEST_PG_URL`` names a throwaway server whose role may
create databases and roles, and psycopg is installed. GF's rows have neither,
so a change to the SQL is run by hand:

    XOXD_TEST_PG_URL="host=/tmp/pg user=postgres dbname=postgres" python -m pytest tests/test_local_pg.py
"""

from __future__ import annotations

import contextlib
import datetime as dt
import os
import signal
import sys
import time
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).absolute().parents[1]
sys.path.insert(0, str(ROOT))

URL = os.environ.get("XOXD_TEST_PG_URL", "")
try:
    import psycopg
except ImportError:
    psycopg = None
# Each test skips itself. A skip of the whole module collects nothing, pytest
# then exits 5, and Bazel reads that as a failure.
pytestmark = pytest.mark.skipif(not URL or psycopg is None, reason="XOXD_TEST_PG_URL or psycopg is missing")

from xoxd_search import ingest, migrate, runtime, zone  # noqa: E402
from xoxd_search.cache import ResultCache, SearchParams  # noqa: E402
from xoxd_search.config import Config  # noqa: E402
from xoxd_search.local import STRONG  # noqa: E402
from xoxd_search.local_index import LocalIndex, bounded, is_meeting  # noqa: E402
from xoxd_search.sources import SourceError  # noqa: E402
from xoxd_search.sources.registry import BY_NAME  # noqa: E402

FIXTURES = ROOT / "tests/fixtures"
UTC = dt.timezone.utc
# The fixtures were recorded on January 1, 2027. now() in SQL is the server's
# clock, so every time in the table moves by the days since.
RECORDED = dt.datetime(2027, 1, 1, 6, 0, tzinfo=UTC)
FILES = {
    BY_NAME[name].url: FIXTURES / file
    for name, file in {
        "toolbus-tools": "toolbus-cards.json",
        "toolbus-notices": "toolbus-notices.json",
        "dla-events": "local/dla-events.json",
        "lewiston-calendar": "local/lewiston-calendar.xml",
        "lewiston-news": "local/lewiston-news.xml",
        "lewiston-alerts": "local/lewiston-alerts.xml",
        "auburn": "local/auburn-calendar.json",
        "lewiston-library": "local/lewiston-library.json",
        "sunjournal": "local/sunjournal.xml",
        "mainepublic": "local/mainepublic.xml",
        "maine-morning-star": "local/morningstar.xml",
    }.items()
}


def get(url):
    return FILES[url].read_bytes()


def connect(**kw):
    return psycopg.connect(psycopg.conninfo.make_conninfo(URL, **kw), autocommit=True)


@contextlib.contextmanager
def database():
    name = "xoxd_" + uuid.uuid4().hex[:12]
    with connect() as admin:
        admin.execute(f"CREATE DATABASE {name}")
        try:
            yield name
        finally:
            admin.execute(f"DROP DATABASE {name} WITH (FORCE)")


class Pool:
    def __init__(self, conn):
        self.conn = conn

    @contextlib.contextmanager
    def connection(self, timeout=None):
        yield self.conn


@pytest.fixture(scope="module")
def db():
    with database() as name, connect(dbname=name) as conn:
        assert migrate.apply(conn) == [1, 2, 3, 4, 5]
        assert ingest.run(conn, get, now=lambda: RECORDED) == 0
        conn.execute(
            "UPDATE local_docs SET expires_at = expires_at + d, starts_at = starts_at + d, ends_at = ends_at + d "
            "FROM (SELECT date_trunc('day', now() - %s::timestamptz) AS d) AS s",
            (RECORDED,),
        )
        runtime._configure_connection(conn)
        yield conn


def found(conn, query, **kw):
    return LocalIndex(Pool(conn), **kw).items(query, 5, 5.0)


@pytest.mark.parametrize(
    "query, title",
    [
        ("drill", "DeWalt Cordless Drill (18v)"),
        ("dril", "DeWalt Cordless Drill (18v)"),
        ("sewng machne", "Sewing machine"),
        ("city council", "City Council Workshop & Meeting"),
        ("franco center events in Lewiston", "Rod Stewart tribute concert Feb. 13"),
        ("coast guard news", "Coast Guard removes potential pollutants"),
        ("LA events", "Inauguration for Elected Officials"),
        ("community events", "Inauguration for Elected Officials"),
        ("LA news", "Coast Guard removes potential pollutants"),
        ("latest news", "Coast Guard removes potential pollutants"),
        ("breaking news", "Coast Guard removes potential pollutants"),
        ("evnts in lewiston", "Inauguration for Elected Officials"),
        ("live music", "Rod Stewart tribute concert Feb. 13"),
        ("concerts near me", "Rod Stewart tribute concert Feb. 13"),
    ],
)
def test_the_right_item_leads_and_is_strong(db, query, title):
    first = found(db, query)[0]
    assert first.title.startswith(title) and first.score >= STRONG


@pytest.mark.parametrize(
    "query, title",
    [
        ("cut plywood", "Circular Saw"),
        ("what do I need to cut plywood", "Circular Saw"),
        ("rucksack", "External frame Backpack"),
        ("cutting board", "Circular Saw"),
        ("water line", "PEX Expansion Tool"),
        ("metal", "Metal Detector"),
        ("mental", "Metal Detector"),
        ("lever", "Laser Level"),
        ("franco center", "Rod Stewart tribute concert Feb. 13"),
        ("coast guard", "Coast Guard removes potential pollutants"),
    ],
)
def test_a_job_word_a_general_word_or_a_headline_leads_and_is_not_strong(db, query, title):
    items = found(db, query)
    assert items[0].title.startswith(title) and all(i.score < STRONG for i in items)


def test_no_ordinary_search_is_strong(db):
    """The list that the copy in memory is held to."""
    from test_local import ORDINARY

    wrong = {q: i.title for q in [*ORDINARY, "squad", "hand", "dry"] for i in found(db, q) if i.score >= STRONG}
    assert wrong == {}


def test_the_vector_of_a_cached_row_is_read_for_its_own_space_only(db):
    vec = [0.6, 0.8, *([0.0] * 1022)]
    with db.transaction(force_rollback=True):
        index = LocalIndex(Pool(db))
        params = SearchParams("taladro", "general", "all", 1, 0)
        assert index.cached_vector(params.key, 5.0) is None
        ResultCache(Pool(db), None, Config())._write(params, [], vec)
        assert index.cached_vector(params.key, 5.0) == pytest.approx(vec, abs=1e-3)
        db.execute("UPDATE searxng_cache SET embed_model = 'another'")
        assert index.cached_vector(params.key, 5.0) is None


def test_meetings_come_after_public_events(db):
    items = found(db, "LA events")
    meetings = [is_meeting(i.title) for i in items]
    assert meetings == sorted(meetings) and meetings[-1]
    public = [i.starts_at for i in items if not is_meeting(i.title)]
    assert len(public) >= 2 and public == sorted(public) and items[-1].starts_at < public[-1]


@pytest.mark.parametrize(
    "query, strong",
    [
        ("school-age storytime", True), ("storytime lewiston", True), ("library closed", True), ("haiku workshop", True),
        ("martin luther king jr day", False), ("homelessness committee", True), ("community forest", False),
        ("community forest working group", True), ("community forest lewiston", True),
    ],
)
def test_everyday_titles_answer_strongly_only_when_they_are_meant(db, query, strong):
    items = found(db, query)
    assert items and (items[0].score >= STRONG) is strong


def _add(conn, source, kind, title, url, text="", starts=None, ends=None, published=None, expires="now() + interval '40 days'"):
    conn.execute(
        "INSERT INTO local_docs (source, kind, title, url, text, place, starts_at, ends_at, published_at, fetched_at, expires_at, licence_note, content_sha256)"
        f" VALUES (%s, %s, %s, %s, %s, '', {starts or 'NULL'}, {ends or 'NULL'}, {published or 'NULL'}, now(), {expires}, 'test', '')",
        (source, kind, title, "https://a.org/" + url, text),
    )


def test_news_of_the_two_cities_comes_first_and_the_two_differ(db):
    with db.transaction(force_rollback=True):
        for hours, title in (
            (1, "Portland names a harbor master"),
            (2, "Auburn University wins again"),
            (30, "Auburn man opens a bakery"),
            (40, "Lewiston school adds a garden"),
            (50, "Sabattus bridge to close"),
        ):
            _add(db, "sunjournal", "news", title, title[:9].replace(" ", "-") + str(hours), published=f"now() - interval '{hours} hours'")
        titles = {q: [i.title for i in found(db, q)] for q in ("news", "lewiston news", "auburn news")}
        assert titles["news"][:3] == ["Auburn man opens a bakery", "Lewiston school adds a garden", "Sabattus bridge to close"]
        assert titles["lewiston news"][:3] == ["Lewiston school adds a garden", "Auburn man opens a bakery", "Sabattus bridge to close"]
        assert titles["auburn news"][:2] == ["Auburn man opens a bakery", "Lewiston school adds a garden"]


def test_the_days_a_query_names_are_kept_to(db):
    """Days are counted from the server's own clock, on the Eastern calendar."""
    day = "(date_trunc('day', now() AT TIME ZONE 'America/New_York') + interval '{}') AT TIME ZONE 'America/New_York'"
    with db.transaction(force_rollback=True):
        db.execute("DELETE FROM local_docs WHERE kind = 'event'")
        _add(db, "dla-events", "event", "Concert next month", "far", starts=day.format("30 days 19 hours"))
        for query in ("events tomorrow", "concerts tomorrow"):
            (only,) = found(db, query)
            assert only.title == "Concert next month" and only.score < STRONG
        _add(db, "dla-events", "event", "Band tomorrow", "near", starts=day.format("1 day 19 hours"))
        _add(db, "dla-events", "event", "All day tomorrow", "all", starts=day.format("1 day"), expires=day.format("2 days"))
        _add(db, "dla-events", "event", "Two days on", "two", starts=day.format("2 days 9 hours"))
        items = found(db, "events tomorrow")
        assert [i.title for i in items] == ["All day tomorrow", "Band tomorrow", "Two days on", "Concert next month"]
        assert [i.score >= STRONG for i in items] == [True, True, False, False]
        assert [i.title for i in found(db, "concerts tomorrow")] == ["Band tomorrow", "Concert next month"]
        assert found(db, "evnts tomorow")[0].score >= STRONG


CITY_ROWS = [
    # source, kind, title, days from now
    ("auburn", "event", "Auburn School Committee", 5), ("auburn", "event", "Parks & Recreation Advisory Board", 6),
    ("auburn", "event", "Planning Board Meeting", 9), ("lewiston-calendar", "event", "Planning Board Meeting", 2),
    ("auburn", "event", "Auburn City Council Workshop & Meeting", 7),
    ("lewiston-calendar", "event", "City Council Workshop & Meeting", 1),
    ("lewiston-library", "event", "Library book club", 1), ("lewiston-library", "event", "Library crafts", 2),
    ("lewiston-library", "event", "Teen Video Games", 3), ("auburn", "event", "Conservation Working Group", 4),
]


@pytest.fixture
def cities(db):
    with db.transaction(force_rollback=True):
        db.execute("DELETE FROM local_docs")
        for n, (source, kind, title, days) in enumerate(CITY_ROWS):
            _add(db, source, kind, title, f"c{n}", starts=f"now() + interval '{days} days'")
        yield db


@pytest.mark.parametrize(
    "query, source",
    [
        ("lewiston school committee", None), ("parks and recreation lewiston", None), ("auburn public library events", None),
        ("auburn public library", None), ("auburn city council", "auburn"), ("auburn planning board", "auburn"),
        ("auburn school committee", "auburn"), ("lewiston city council", "lewiston-calendar"),
        ("lewiston planning board", "lewiston-calendar"),
    ],
)
def test_an_item_of_the_other_city_never_answers(cities, query, source):
    items = found(cities, query)
    strong = {i.source for i in items if i.score >= STRONG}
    assert strong == ({source} if source else set())
    assert source is None or items[0].source == source


def test_a_list_for_one_city_starts_with_its_own(cities):
    for query, own in (("auburn events", {"auburn"}), ("lewiston events", {"lewiston-calendar", "lewiston-library"})):
        items = LocalIndex(Pool(cities)).items(query, 20, 5.0)
        mine = [i.source in own for i in items]
        assert mine == sorted(mine, reverse=True) and [i.score >= STRONG for i in items] == mine, query
    assert found(cities, "auburn events this weekend")[0].source == "auburn"


@pytest.mark.parametrize(
    "query",
    ["video games for teens", "teen video games", "video games near me", "auburn video games", "video game events",
     "working group", "conservation groups near me"],
)
def test_everyday_words_open_no_block(cities, query):
    assert all(i.score < STRONG for i in found(cities, query))


SORTS = [
    # source, title, days from now
    ("lewiston-library", "SCHOOL-AGE STORYTIME", 33), ("lewiston-library", "Baby Storytime", 4),
    ("lewiston-library", "Toddler Story Time", 9), ("lewiston-library", "Preschool Playdates", 1),
    ("lewiston-library", "Genre Roulette Book Club: Quick Classics", 20), ("lewiston-library", "Teen Night at the Library", 6),
    ("lewiston-library", "Adult Craft Group", 8), ("lewiston-library", "CLAY LOVE BUGS", 12),
    ("lewiston-library", "Teen Video Games", 3), ("auburn", "Gentle Yoga", 5), ("auburn", "Conservation Working Group", 4),
]
# The tags that the library gives two of them.
TAGS = {"Baby Storytime": "family kids", "Preschool Playdates": "family kids"}
STORYTIMES = ["Baby Storytime", "Toddler Story Time", "SCHOOL-AGE STORYTIME"]


@pytest.fixture
def sorts(db):
    with db.transaction(force_rollback=True):
        db.execute("DELETE FROM local_docs")
        for n, (source, title, days) in enumerate(SORTS):
            _add(db, source, "event", title, f"s{n}", starts=f"now() + interval '{days} days'")
        for title, tags in TAGS.items():
            db.execute("UPDATE local_docs SET match_terms = %s WHERE title = %s", (tags, title))
        yield db


@pytest.mark.parametrize(
    "query, titles",
    [
        ("storytime", STORYTIMES), ("story time", STORYTIMES), ("story time lewiston", STORYTIMES),
        ("library story time", STORYTIMES), ("playdate", ["Preschool Playdates"]), ("play date", ["Preschool Playdates"]),
        ("book club", ["Genre Roulette Book Club: Quick Classics"]), ("teen night", ["Teen Night at the Library"]),
        ("craft group", ["Adult Craft Group"]), ("auburn community forest", []),
        ("teen events lewiston", ["Teen Video Games", "Teen Night at the Library"]),
        ("kids events lewiston", ["Preschool Playdates", "Baby Storytime"]),
        # One city's event does not answer for the other, and these ask for something else.
        ("storytime auburn", []), ("yoga", []), ("story time app", []), ("bedtime story", []), ("toy story", []),
        ("west side story", []), ("book club picks 2027", []), ("love bugs", []), ("bugs near me", []), ("what is a playdate", []),
        ("working group", []), ("night", []), ("group", []), ("teen", []),
    ],
)
def test_a_sort_of_event_shows_the_coming_ones(sorts, query, titles):
    strong = [i.title for i in found(sorts, query) if i.score >= STRONG]
    assert strong == titles


def test_a_sort_of_event_on_a_day_is_the_one_of_that_day(sorts):
    for days, titles in ((4, ["Baby Storytime"]), (33, ["SCHOOL-AGE STORYTIME"]), (20, [])):
        on = (dt.datetime.now(UTC) + dt.timedelta(days=days)).astimezone(zone.EASTERN)
        items = found(sorts, f"storytime {on:%B} {on.day}")
        assert [i.title for i in items if i.score >= STRONG] == titles


@pytest.mark.parametrize(
    "closings, shown",
    [
        # Days from now of New Year's Day and Martin Luther King Jr. Day.
        ((0, 17), ["n0"]),  # read on January 1
        ((13,), []),  # on January 5
        ((7,), ["n7"]), ((8,), []),
    ],
)
def test_library_hours_shows_a_closing_of_the_next_7_days(db, closings, shown):
    day = "(date_trunc('day', now() AT TIME ZONE 'America/New_York') + interval '{} days') AT TIME ZONE 'America/New_York'"
    with db.transaction(force_rollback=True):
        db.execute("DELETE FROM local_docs")
        for days in closings:
            _add(db, "lewiston-library", "notice", f"Library CLOSED for holiday {days}", f"n{days}", starts=day.format(days), expires=day.format(days + 1))

        def strong(query):
            return [i.url.rpartition("/")[2] for i in found(db, query) if i.score >= STRONG]

        for query in ("library hours", "public library hours", "lewiston library hours"):
            assert strong(query) == shown, query
        assert strong("auburn library hours") == strong("boston public library hours") == []
        # The day it names, however far, and no other.
        today = dt.datetime.now(zone.EASTERN).date()
        on, after = (today + dt.timedelta(days=closings[-1] + more) for more in (0, 1))
        assert strong(f"library hours {on:%B} {on.day}") == [f"n{closings[-1]}"]
        assert strong(f"library hours {after:%B} {after.day}") == []
        assert len(strong("library closed")) == len(closings)


def test_a_far_date_starts_from_that_date(db):
    with db.transaction(force_rollback=True):
        db.execute("DELETE FROM local_docs")
        for days in (2, 100, 130):
            _add(db, "dla-events", "event", f"Band {days}", f"b{days}", starts=f"now() + interval '{days} days'", expires="now() + interval '1 year'")
        for days, titles in ((-5, ["Band 100", "Band 130", "Band 2"]), (90, ["Band 100", "Band 130"]), (110, ["Band 130"]), (200, [])):
            on = dt.datetime.now(zone.EASTERN).date() + dt.timedelta(days=days)
            for query in (f"events {on:%B} {on.day}", f"band events {on:%B} {on.day}"):
                items = found(db, query)
                assert sorted(i.title for i in items) == titles and (days < 0 or all(i.score < STRONG for i in items)), query


def test_named_titles_still_answer(cities):
    for query in ("conservation working group", "planning board"):
        assert found(cities, query)[0].score >= STRONG, query


def test_each_day_of_a_series_answers_and_a_list_shows_it_once(db):
    day = "(date_trunc('day', now() AT TIME ZONE 'America/New_York') + interval '{} days 10 hours') AT TIME ZONE 'America/New_York'"
    with db.transaction(force_rollback=True):
        db.execute("DELETE FROM local_docs")
        for n in range(1, 50):
            _add(db, "lewiston-library", "event", "Preschool Playdates", f"p#{n}", starts=day.format(7 * n))
        _add(db, "dla-events", "event", "Band night", "band", starts=day.format(300))
        assert [i.title for i in found(db, "events")] == ["Preschool Playdates", "Band night"]
        (one,) = found(db, "preschool playdates")
        assert one.url.endswith("p#1")
        on = dt.datetime.now(zone.EASTERN).date() + dt.timedelta(days=21)
        items = found(db, f"events {on:%B} {on.day}")
        assert items[0].url.endswith("p#3") and items[0].score >= STRONG
        vec = "[1" + ",0" * 1023 + "]"
        db.execute(f"UPDATE local_docs SET embedding = '{vec}', embed_model = 'bge-m3-q8_0'")
        assert {i.title for i in found(db, "toddlers near me", embedder=Near())} == {"Preschool Playdates", "Band night"}


def test_closings_answer_soonest_first(db):
    with db.transaction(force_rollback=True):
        db.execute("DELETE FROM local_docs")
        for days, title in (
            (200, "Library CLOSED"), (17, "Library CLOSED for Staff Day"), (0, "Library CLOSED for a holiday of many names"),
            (60, "Library CLOSED for Snow Day"),
        ):
            _add(db, "lewiston-library", "notice", title, f"n{days}", starts=f"now() + interval '{days} days'")
        items = found(db, "library closed")
        assert [i.url[-3:].strip("/n") for i in items] == ["0", "17", "60", "200"] and items[0].score >= STRONG
        scores = [i.score for i in items]
        assert scores == sorted(scores, reverse=True)


def test_the_days_of_one_event_share_one_call_and_one_vector(db):
    class Gateway(Near):
        calls = 0

        def embed(self, text):
            Gateway.calls += 1
            return super().embed(text)

    embed = lambda: ingest.embed_pending(db, Gateway(), "s", ["lewiston-library"], pause=lambda s: None)  # noqa: E731
    with db.transaction(force_rollback=True):
        db.execute("DELETE FROM local_docs")
        for n in range(3):
            _add(db, "lewiston-library", "event", "Storytime", f"s#{n}", starts=f"now() + interval '{n + 1} days'")
        assert embed() == 1 and Gateway.calls == 1
        _add(db, "lewiston-library", "event", "Storytime", "s#9", starts="now() + interval '9 days'")
        assert embed() == 0 and Gateway.calls == 1
        assert db.execute("SELECT count(*) FROM local_docs WHERE embedding IS NULL").fetchone() == (0,)


def test_a_stopped_server_process_cannot_hold_a_lookup(db):
    with connect(dbname=db.info.dbname) as conn:
        pid = conn.info.backend_pid
        try:
            assert b"postgres" in Path(f"/proc/{pid}/cmdline").read_bytes()
            os.kill(pid, signal.SIGSTOP)
        except OSError:
            pytest.skip("the server's processes are not this user's")
        try:
            started = time.monotonic()
            assert LocalIndex(Pool(conn)).items("drill", 5, 0.2) == []
            assert time.monotonic() - started < 0.3 and conn.closed
        finally:
            os.kill(pid, signal.SIGCONT)


def test_one_cut_connection_rests_nothing(db):
    """The next lookup takes another connection of the pool and answers."""
    lost = connect(dbname=db.info.dbname)
    lost.close()
    pool = Pool(lost)
    index = LocalIndex(pool)
    assert index.items("dri", 5, 5.0) == []
    pool.conn = db
    assert index.items("drill", 5, 5.0)


@pytest.mark.parametrize("query", ["the weeknd news", "lewistown news", "lewistown events", "gig", "gigs near me", "tool concert"])
def test_a_name_or_a_gig_is_not_strong(db, query):
    assert all(i.score < STRONG for i in found(db, query))


def test_a_slow_statement_leaves_the_connection_usable(db):
    with pytest.raises(psycopg.errors.QueryCanceled), bounded(Pool(db), 0.2) as conn:
        conn.execute("SELECT pg_sleep(2)")
    assert not db.closed and found(db, "drill")


@pytest.mark.parametrize("query", ["python tutorial", "metal music", "cut hair", "los angeles events", "'; DROP TABLE x --", "a:* & !b | (c", "%s %(q)s"])
def test_nothing_near_gives_nothing(db, query):
    assert found(db, query) == []


def test_a_loose_match_is_there_and_not_strong(db):
    items = found(db, "borrow a table saw")
    assert {i.title for i in items} == {"Circular Saw", "Circular saw", "Hand saw"} and all(i.score < STRONG for i in items)


def test_a_short_list_holds_every_calendar(db):
    items = LocalIndex(Pool(db)).items("events", 3, 5.0)
    assert {i.source for i in items} == {"dla-events", "lewiston-calendar", "lewiston-library"}
    assert items[0].starts_at < items[1].starts_at < items[2].starts_at


@pytest.mark.parametrize("change", ["expires_at = now()", "ends_at = now() - interval '1 minute'"])
def test_expired_and_past_rows_are_never_shown(db, change):
    vec = "[1" + ",0" * 1023 + "]"
    with db.transaction(force_rollback=True):
        db.execute(f"UPDATE local_docs SET embedding = '{vec}', embed_model = 'bge-m3-q8_0', {change}")
        for query in ("drill", "dril", "events", "news", "live music", "bookcase near me"):
            assert found(db, query, embedder=Near()) == [], query


class Near:
    refused = False

    def embed(self, text):
        return [1.0] + [0.0] * 1023

    def embed_result(self, text):
        return self.embed(text), None


def test_neighbours_of_the_same_space_within_the_floor(db):
    def vec(x, y):
        return f"[{x},{y}" + ",0" * 1022 + "]"

    with db.transaction(force_rollback=True):
        for title, value, model in (
            ("Circular Saw", vec(0.8, 0.6), "bge-m3-q8_0"),
            ("Metal Detector", vec(0, 1), "bge-m3-q8_0"),
            ("Carpenter square", vec(1, 0), "another"),
        ):
            db.execute("UPDATE local_docs SET embedding = %s::halfvec, embed_model = %s WHERE title = %s", (value, model, title))
        (item,) = found(db, "borrow for a bookcase", embedder=Near())
        assert item.title == "Circular Saw" and item.score < STRONG


def test_ingest_keeps_embeds_replaces_and_reports(db):
    class Gateway(Near):
        calls = 0

        def embed(self, text):
            Gateway.calls += 1
            return super().embed(text)

    tools = BY_NAME["toolbus-tools"]
    now = dt.datetime.now(UTC)

    def run(reply, **kw):
        return ingest.run(db, reply, sources=[tools], force=True, pause=lambda s: None, **kw)

    def count(where="true"):
        return db.execute(f"SELECT count(*) FROM local_docs WHERE source = 'toolbus-tools' AND {where}").fetchone()[0]

    with db.transaction(force_rollback=True):
        embed = {"embedder": Gateway(), "space": "bge-m3-q8_0"}
        # Two cards say the same and share one vector.
        assert run(get, **embed) == 0 and count("embedding IS NOT NULL") == 25 and Gateway.calls == 24
        assert run(get, **embed) == 0 and Gateway.calls == 24  # unchanged rows keep their vectors

        def down(url):
            raise SourceError("status 503")

        assert run(down) == 1 and count() == 25
        (state,) = ingest.status(db, now, [tools])["sources"]
        assert state["failures"] == 1 and state["error"] == "status 503" and state["last_success"] and state["items"] == 25

        one = lambda url: b'{"tools": [{"slug": "hand-saw", "name": "Hand saw", "description": "New."}]}'  # noqa: E731
        assert run(one) == 0 and count() == 1 and count("embedding IS NULL") == 1
        assert ingest.status(db, now, [tools])["sources"][0]["failures"] == 0

        none = lambda url: b'{"tools": []}'  # noqa: E731
        assert run(none) == 0 and count() == 1
        reply = ingest.status(db, dt.datetime.now(UTC), [tools])
        assert reply["ok"] and reply["empty"] == ["toolbus-tools"] and reply["failing"] == []
        assert run(none) == 1 and count() == 1  # the club always has tools
        assert ingest.status(db, now, [tools])["failing"] == ["toolbus-tools"]
        db.execute("UPDATE local_docs SET expires_at = now() WHERE source = 'toolbus-tools'")
        assert run(none) == 1 and count() == 0


def test_a_value_postgresql_refuses_fails_its_source_alone(db):
    nul = b'{"tools": [{"slug": "a", "name": "A"}]}'
    with db.transaction(force_rollback=True):
        db.execute("ALTER TABLE local_docs ADD CHECK (title <> 'A') NOT VALID")
        assert ingest.run(db, lambda url: nul, sources=[BY_NAME["toolbus-tools"]], force=True) == 1
        assert found(db, "drill")
        error = db.execute("SELECT last_error FROM local_source_state WHERE source = 'toolbus-tools'").fetchone()[0]
        assert error.startswith("rows not stored (")


def test_the_rights_agents_md_names_are_enough():
    reader, writer = ("xoxd_" + uuid.uuid4().hex[:12] for _ in range(2))
    with database() as name, connect(dbname=name) as admin:
        migrate.apply(admin)
        for role, rights in ((reader, "SELECT"), (writer, "SELECT, INSERT, UPDATE, DELETE")):
            admin.execute(f"CREATE ROLE {role} LOGIN")
            admin.execute(f"GRANT {rights} ON local_docs, local_source_state TO {role}")
        try:
            with connect(dbname=name, user=writer) as conn:
                assert ingest.run(conn, get, embedder=Near(), space="bge-m3-q8_0", pause=lambda s: None) == 0
            with connect(dbname=name, user=reader) as conn:
                assert found(conn, "drill") and ingest.status(conn, dt.datetime.now(UTC))["ok"]
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    conn.execute("DELETE FROM local_docs")
        finally:
            for role in (reader, writer):
                admin.execute(f"DROP OWNED BY {role}")
                admin.execute(f"DROP ROLE {role}")


def test_a_role_that_cannot_add_pg_trgm_is_told_and_full_text_answers():
    role = "xoxd_" + uuid.uuid4().hex[:12]
    with database() as name, connect(dbname=name) as admin:
        admin.execute("CREATE EXTENSION vector")
        admin.execute(f"CREATE ROLE {role} LOGIN")
        admin.execute(f"GRANT CREATE ON SCHEMA public TO {role}")
        notes = []
        try:
            with connect(dbname=name, user=role) as conn:
                conn.add_notice_handler(lambda d: notes.append((d.severity_nonlocalized, d.message_primary)))
                assert migrate.apply(conn)[-1] == 5
                assert ingest.run(conn, get) == 0
                assert found(conn, "drill") and found(conn, "sewng") == []
            assert any(level == "WARNING" and text.startswith("pg_trgm is NOT available") for level, text in notes)
            # An administrator adds it later: the leg works with no migration.
            admin.execute("CREATE EXTENSION pg_trgm")
            assert found(admin, "sewng")
        finally:
            admin.execute(f"DROP OWNED BY {role}")
            admin.execute(f"DROP ROLE {role}")
