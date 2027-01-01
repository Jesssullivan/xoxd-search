# SPDX-License-Identifier: AGPL-3.0-or-later
"""The Tool Bus feeds and the matcher (TIN-8889).

``fixtures/toolbus-cards.json`` is the public tool feed and
``fixtures/toolbus-notices.json`` the public notice feed, as read on January 1,
2027. The address in the notice was replaced by one at example.org. No request
leaves the process.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import logging
import random
import threading
import time
from pathlib import Path

import pytest

from xoxd_search import gftb, match, toolbus

FIXTURES = Path(__file__).with_name("fixtures")
CARDS = (FIXTURES / "toolbus-cards.json").read_bytes()
NOTICES = (FIXTURES / "toolbus-notices.json").read_bytes()
JSON = {"content-type": "application/json"}
M = "https://members.greatfallstoolbus.org"
NOTICE_ID = "7f689682-f4e9-4e68-b928-891f1b5cf3f5"
# January 1, 2027, noon UTC.
NOW = dt.datetime(2027, 1, 1, 12, tzinfo=dt.timezone.utc).timestamp()


class FakeMembers:
    """Answers by path. A value is a body, a Response or an exception."""

    def __init__(self, tools=CARDS, notices=NOTICES):
        self.routes = {"/tools/cards.json": tools, "/notices.json": notices}
        self.calls = []

    def __call__(self, path, timeout, max_bytes):
        self.calls.append((path, timeout, max_bytes))
        got = self.routes[path]
        if isinstance(got, Exception):
            raise got
        return got if isinstance(got, gftb.Response) else gftb.Response(200, JSON, got)


def reader(tools=CARDS, notices=NOTICES, wall=lambda: NOW):
    site = FakeMembers(tools, notices)
    return toolbus.FeedReader(fetch=site, wall=wall), site


def items(index):
    return [e.item for e in index.entries]


def cards(*rows):
    return json.dumps({"tools": rows}).encode()


def notices(*rows):
    return json.dumps({"notices": rows}).encode()


def card(**over):
    row = {
        "slug": "step-ladder",
        "name": "Step ladder",
        "category": "other",
        "categoryLabel": "Other",
        "use": "build",
        "description": "",
        "comesWith": [],
        "availability": {"status": "available", "text": "Available"},
        "photo": None,
    }
    return {**row, **over}


def notice(**over):
    row = {
        "title": "Repair night",
        "body": "Bring a lamp.",
        "date": "2027-01-04",
        "postedAt": "2026-12-30T00:00:00.000Z",
        "url": f"{M}/notices/{NOTICE_ID}",
    }
    return {**row, **over}


# --- the two paths ------------------------------------------------------------


def test_only_the_two_public_feed_paths_are_ever_requested():
    assert toolbus.FEED_PATHS == {"/tools/cards.json", "/notices.json"}
    r, site = reader()
    assert r.refresh() is True
    assert [c[0] for c in site.calls] == ["/tools/cards.json", "/notices.json"]
    assert all(c[1:] == (toolbus.REQUEST_TIMEOUT, toolbus.MAX_FEED_BYTES) for c in site.calls)


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/tools",
        "/tools/",
        "/tools/sewing-machine",
        "/tools/cards.json?x=1",
        "/tools/cards.json/",
        "/tools/cards.json#a",
        "/tools/../login",
        "/tools/cards%2ejson",
        "//notices.json",
        "/Notices.json",
        "/notices",
        "/login",
        "/sitemap.xml",
        M + "/notices.json",
        "",
    ],
)
def test_every_other_path_is_refused_before_a_connection(monkeypatch, path):
    def never(*args, **kwargs):
        raise AssertionError("a connection was opened")

    monkeypatch.setattr(gftb, "_open", never)
    with pytest.raises(gftb.Refused):
        toolbus.feed_get(path, 1.0, 100)
    with pytest.raises(gftb.Refused):
        toolbus.read_feed(path, "tools", never)


def test_the_reader_dials_the_members_host_alone(monkeypatch):
    seen = []

    def resolve(host, port, deadline):
        seen.append((host, port))
        raise OSError("no network in tests")

    monkeypatch.setattr(gftb, "_resolve", resolve)
    with pytest.raises(gftb.FetchError):
        toolbus.feed_get("/notices.json", 1.0, 100)
    assert seen == [("members.greatfallstoolbus.org", 443)] and toolbus._TARGET[2] is True


@pytest.mark.parametrize("location", ["/tools", "/login", M + "/notices.json", "https://example.org/", "/tools/cards.json"])
@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_a_redirect_is_never_followed(status, location):
    r, site = reader(tools=gftb.Response(status, {"location": location, **JSON}, CARDS))
    assert r.refresh() is False
    assert [c[0] for c in site.calls] == ["/tools/cards.json", "/notices.json"]
    assert len(r.current.tools) == 0 and len(r.current.notices) == 1


def test_the_page_crawler_still_refuses_the_members_host():
    for path in ("/", "/tools", "/tools/cards.json", "/notices.json"):
        assert gftb.refusal(M + path) == "private host"


def test_the_real_request_sends_the_members_name_and_keeps_the_size_bound(monkeypatch):
    import socket

    listener = socket.create_server(("127.0.0.1", 0))
    heads = []

    def serve():
        for _ in range(2):
            conn, _ = listener.accept()
            with conn:
                conn.settimeout(5)
                heads.append(conn.recv(4096).decode())
                conn.sendall(b"HTTP/1.1 200 X\r\nContent-Type: application/json\r\nContent-Length: 13\r\n\r\n" + b'{"tools": []}')

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    monkeypatch.setattr(toolbus, "_TARGET", ("127.0.0.1", listener.getsockname()[1], False))
    assert toolbus.feed_get("/tools/cards.json", 5.0, 100).body == b'{"tools": []}'
    with pytest.raises(gftb.FetchError, match="too large"):
        toolbus.feed_get("/tools/cards.json", 5.0, 12)
    thread.join(5)
    listener.close()
    assert heads[0].startswith("GET /tools/cards.json HTTP/1.1\r\n")
    assert "Host: members.greatfallstoolbus.org\r\n" in heads[0] and "Cookie" not in heads[0]


# --- what is kept -------------------------------------------------------------


def test_the_recorded_feeds_are_read_whole():
    r, _ = reader()
    assert r.refresh()
    assert len(r.current.tools) == 25 and len(r.current.notices) == 1
    drill = next(t for t in items(r.current.tools) if "Drill" in t.name)
    assert drill == toolbus.Tool(
        name="DeWalt Cordless Drill (18v)",
        url=M + "/tools/dewalt-cordless-drill-18v",
        category="Power tools",
        use="Build and fix",
        description="",
        availability="Available",
    )
    assert all(toolbus.is_public_link(t.url) for t in items(r.current.tools))


def test_only_the_named_fields_are_kept():
    assert {f.name for f in dataclasses.fields(toolbus.Tool)} == {
        "name",
        "url",
        "category",
        "use",
        "description",
        "availability",
    }
    row = card(photo={"src": "PHOTO"}, comesWith=["CONTENTS"], toolId="ID-77", owner="PERSON", livesAt="SHELF")
    kept = repr(toolbus.parse_tool(row))
    assert not [word for word in ("PHOTO", "CONTENTS", "ID-77", "PERSON", "SHELF") if word in kept]
    kept = repr(toolbus.parse_notice(notice(author="PERSON", photo={"alt": "PHOTO"})))
    assert "PERSON" not in kept and "PHOTO" not in kept


@pytest.mark.parametrize(
    "contact",
    [
        "Write to someone@example.org first.",
        "Write to someone (at) example.org first.",
        "Call 207-555-0100 first.",
        "Call (207) 555-0100 first.",
        "Call +1 207 555 0100 first.",
        "Call 2075550100 first.",
        "Call 555-0100 first.",
        "Lives: a garage shelf.",
        "Lives at: a garage shelf.",
        "Tool ID 42.",
        "Call 555 0123 first.",
        "Call 5550123 first.",
        "Call 207\u2011555\u20110100 first.",
        "Call 207 \u2013 555 \u2013 0100 first.",
        "Call 2 0 7 5 5 5 0 1 0 0 first.",
        "Call \uff12\uff10\uff17 555 0100 first.",
        "Write to bob at example dot org first.",
        "Write to bob [at] example [dot] org first.",
        "Write to bob at example.org first.",
        "Write to bob @ example.org first.",
        "Write to bob\u200b@example.org first.",
    ],
)
def test_a_sentence_with_a_contact_or_a_place_is_dropped(contact):
    tool = toolbus.parse_tool(card(description=f"Six feet tall. {contact} Rated for 250 pounds."))
    assert tool.description == "Six feet tall. Rated for 250 pounds."
    assert toolbus.parse_tool(card(name=contact)) is None
    assert toolbus.parse_notice(notice(title=contact)) is None


@pytest.mark.parametrize(
    "place",
    [
        "Stored at 12 Oak Street, Lewiston.",
        "The drill lives in the garage of Bob Smith, 12 Oak Street.",
        "Pick it up at 12 oak st.",
        "Ask at 7 Old Farm Rd for the key.",
        "It is at 200B Elm Drive.",
        "Ask on Oak Street.",
        "Mail to P.O. Box 7.",
        "Lewiston, ME 04240.",
        "Stored in a shed.",
        "Kept with Bob.",
        "It is in the basement.",
        "On the third shelf.",
        "Find it at Bob's.",
        "Get it from Bob.",
        "Address: see the board.",
    ],
)
def test_a_sentence_with_a_street_address_or_a_storage_place_is_dropped(place):
    tool = toolbus.parse_tool(card(description=f"Six feet tall. {place} Rated for 250 pounds."))
    assert tool.description == "Six feet tall. Rated for 250 pounds."
    assert toolbus.parse_notice(notice(body=f"Bring a lamp. {place}")).body == "Bring a lamp."


@pytest.mark.parametrize(
    "text,want",
    [
        ("Six feet tall. Stored at 12 N. Main Street. Rated.", "Six feet tall. Rated."),
        ("Six feet tall. Call 207. 555. 0100. Rated.", "Six feet tall. Rated."),
        ("Six feet tall.\nCall 207\n555-0100.\nRated.", "Six feet tall. Rated."),
    ],
)
def test_a_contact_cut_over_two_sentences_takes_both(text, want):
    assert toolbus.without_contacts(text) == want


def test_an_event_may_name_the_street_it_is_on():
    event = {"start": "2027-01-04T23:00:00.000Z", "end": None, "place": "The library, 200 Oak Street"}
    n = toolbus.parse_notice(notice(title="Repair night on Oak Street", event=event))
    assert (n.title, n.place) == ("Repair night on Oak Street", "The library, 200 Oak Street")
    assert toolbus.parse_notice(notice(event={**event, "place": "Call 207-555-0100"})).place == ""


def test_a_text_is_cut_before_the_filter_and_no_half_sentence_stays(monkeypatch):
    seen = []
    folded = toolbus._folded
    monkeypatch.setattr(toolbus, "_folded", lambda text: seen.append(len(text)) or folded(text))
    # The cut falls inside the number, which would hide it from the filter.
    lead = "A fine saw. " * 400
    lead = lead[: toolbus.SCAN_CHARS - 14] + ". "
    got = toolbus.without_contacts(lead + "Call 207-555-0100 first.")
    assert "207" not in got and got.startswith("A fine saw.") and sum(seen) <= toolbus.SCAN_CHARS
    assert toolbus.without_contacts("x" * 10**6) == "" and toolbus.parse_tool(card(name="x" * 10**6)) is None


HOSTILE = ["a", "1", "1 ", "a ", "1-", "a@", "(", "[ ", "1 a ", "at a", "12 oak ", "Oak ", "stored a ", "at a.", "in a ", "dot ", "1.", "\ufdfa"]


@pytest.mark.parametrize("unit", HOSTILE)
def test_the_filter_takes_time_in_step_with_the_text(unit):
    """Four times the text may not take near sixteen times the time. Both are
    processor time, the least of a few runs, so a busy machine does not count."""

    def cost(size):
        line = (unit * size)[:size]
        best = 9.0
        for _ in range(5):
            at = time.thread_time()
            toolbus._CONTACT.sub("", line)
            toolbus._PLACE.sub("", line)
            best = min(best, time.thread_time() - at)
        return best

    assert cost(32_000) <= 10 * cost(8_000) + 0.005


def test_the_recorded_notice_loses_its_address_and_nothing_else():
    (n,) = items(_read(reader()[0]).notices)
    assert "@" not in n.body and "keyholders" not in n.body
    assert n.body.startswith("23 of the 25 tools") and "Show the tool alone" in n.body


def _read(r):
    r.refresh()
    return r.current


def test_measures_are_not_taken_for_telephone_numbers():
    text = "A 7 1/4 inch blade, 5500 rpm, 120 V, 45 mm, 1920 x 1080, built 2019-2021."
    assert toolbus.without_contacts(text) == text
    for text in (
        "A 3/8 inch drive socket set with 40 pieces.",
        "A 4 wheel drive cart, 250 pounds at most.",
        "A 12 inch square and an 18 volt drill.",
        "Blade \u00bd inch, 7\u00bc long.",
        "Keep the blade dry. Comes with a case.",
    ):
        assert toolbus.without_contacts(text) == text


@pytest.mark.parametrize(
    "row",
    [
        None,
        "x",
        {},
        card(name=""),
        card(name=7),
        card(slug="../login"),
        card(slug="a/b"),
        card(slug="a?b"),
        card(slug="A"),
        card(slug=""),
        card(slug=None),
        card(slug="a" * 201),
    ],
)
def test_a_bad_tool_row_is_skipped_alone(row):
    r, _ = reader(tools=cards(row, card()))
    assert r.refresh()
    assert [t.url for t in items(r.current.tools)] == [M + "/tools/step-ladder"]


@pytest.mark.parametrize(
    "url",
    [
        M + "/notices",
        M + "/login",
        M + "/notices/x",
        f"{M}/notices/{NOTICE_ID}/edit",
        f"{M}/notices/{NOTICE_ID}?a=1",
        f"{M}/notices/{NOTICE_ID}\n",
        f"https://example.org/notices/{NOTICE_ID}",
        f"http://members.greatfallstoolbus.org/notices/{NOTICE_ID}",
        None,
    ],
)
def test_a_notice_with_any_other_link_is_skipped(url):
    assert toolbus.parse_notice(notice(url=url)) is None
    assert toolbus.parse_notice(notice()) is not None
    assert url is None or not toolbus.is_public_link(url)


def test_odd_values_in_the_other_fields_do_not_stop_a_tool():
    tool = toolbus.parse_tool(card(use=["x"], categoryLabel=3, description=None, availability="soon"))
    assert (tool.use, tool.category, tool.description, tool.availability) == ("", "", "", "")
    assert toolbus.parse_tool(card(availability=None)).availability == ""


# --- the last good copy -------------------------------------------------------


@pytest.mark.parametrize(
    "bad",
    [
        gftb.FetchError("deadline"),
        OSError("reset"),
        gftb.Response(503, JSON, b""),
        gftb.Response(200, {"content-type": "text/html"}, CARDS),
        b"<html>",
        b"[]",
        b'{"tools": {}}',
        b'{"tools": [{"slug": 1}]}',
        b"[" * 200_000,
    ],
    ids=lambda b: type(b).__name__ + str(b)[:12],
)
def test_a_failed_read_keeps_the_last_good_tools_and_the_other_feed_goes_on(bad):
    r, site = reader()
    assert r.refresh()
    good = r.current.tools
    site.routes["/tools/cards.json"] = bad
    site.routes["/notices.json"] = notices()
    assert r.refresh() is False
    assert r.current.tools is good and len(r.current.notices) == 0


def test_an_empty_feed_is_an_answer_and_a_removed_tool_goes():
    r, site = reader(tools=cards(card(), card(slug="saw", name="Saw")))
    assert r.refresh() and len(r.current.tools) == 2
    site.routes["/tools/cards.json"] = cards(card())
    assert r.refresh() and len(r.current.tools) == 1
    site.routes["/tools/cards.json"] = cards()
    assert r.refresh() and len(r.current.tools) == 0


def test_an_old_copy_says_nothing_about_availability():
    feeds = _read(reader()[0])
    tool = items(feeds.tools)[0]
    assert feeds.availability(tool, NOW + 60) == "Available"
    assert feeds.availability(tool, NOW + toolbus.AVAILABILITY_SECONDS + 1) == ""


def test_the_feeds_are_read_every_few_minutes_and_bounded():
    assert 120 <= toolbus.REFRESH_SECONDS <= 600 and toolbus.RETRY_SECONDS >= 60
    assert toolbus.REQUEST_TIMEOUT <= 10 and toolbus.MAX_FEED_BYTES <= 1024 * 1024
    many = cards(*[card(slug=f"t-{i}") for i in range(toolbus.MAX_TOOLS + 5)])
    assert len(_read(reader(tools=many)[0]).tools) == toolbus.MAX_TOOLS


def test_the_thread_starts_once_and_stops():
    got = threading.Event()
    r, site = reader()

    def fetch(path, timeout, max_bytes):
        if path == "/notices.json":
            got.set()
        return site(path, timeout, max_bytes)

    r._fetch = fetch
    r.start()
    first = r._thread
    r.start()
    assert r._thread is first and got.wait(5)
    r.stop()
    first.join(5)
    assert not first.is_alive() and len(site.calls) == 2


def test_the_log_names_counts_and_no_row(caplog):
    with caplog.at_level(logging.INFO, logger="xoxd_search.toolbus"):
        r, site = reader()
        r.refresh()
        site.routes["/tools/cards.json"] = OSError("secret words")
        r.refresh()
    text = caplog.text
    assert "25 tools, 1 notices" in text and "toolbus tools not refreshed: OSError" in text
    assert "secret" not in text and "Drill" not in text and "photograph" not in text


# --- notices over time --------------------------------------------------------


def test_a_notice_goes_after_its_day_on_the_clubs_clock():
    n = toolbus.parse_notice(notice(date="2027-01-04"))
    at = lambda *a: dt.datetime(*a, tzinfo=dt.timezone.utc).timestamp()  # noqa: E731
    assert toolbus.is_current(n, at(2027, 1, 5, 4, 59))
    assert not toolbus.is_current(n, at(2027, 1, 5, 5, 1))


def test_an_event_keeps_its_times_and_goes_when_it_ends():
    event = {"start": "2027-01-04T23:00:00.000Z", "end": "2027-01-05T01:00:00.000Z", "place": "The bus", "calendarUrl": "x"}
    n = toolbus.parse_notice(notice(event=event))
    assert n.is_event and n.place == "The bus"
    assert n.starts_at == dt.datetime(2027, 1, 4, 23, tzinfo=dt.timezone.utc)
    end = n.ends_at.timestamp()
    assert toolbus.is_current(n, end - 1) and not toolbus.is_current(n, end + 1)
    for start in ("soon", None, "2027-01-04T23:00:00"):
        assert toolbus.parse_notice(notice(event={**event, "start": start})).is_event is False


# --- the matcher, against the members site's own table --------------------------

# src/lib/tools/search.test.ts of Great-Falls-Tool-Bus/greatfallstoolbus.org.
TABLE_TOOLS = [
    ("sewing-machine", "Sewing machine", "Sewing and textiles", "A Singer machine for mending and hems.",
     "Comes with a foot pedal, bobbins and a spare needle."),
    ("serger", "Serger", "Sewing and textiles", "Finishes seams on knit fabric.", "Four thread overlock machine."),
    ("cordless-drill", "Cordless drill", "Power tools", "An 18 volt drill and driver.",
     "Two batteries, a charger and a set of bits are in the case."),
    ("hammer-drill", "Hammer drill", "Power tools", "Drills into brick and concrete.", "Corded. Masonry bits included."),
    ("circular-saw", "Circular saw", "Power tools", "A 7 1/4 inch saw for plywood and framing lumber.",
     "Blade guard checked at intake."),
    ("hand-saw", "Hand saw", "Hand tools", "A crosscut saw for small jobs.", "Keep the blade dry."),
    ("pressure-canner", "Pressure canner", "Kitchen and canning", "Cans low acid food safely.",
     "The gauge was tested this season."),
    ("creme-brulee-torch", "Crème brûlée torch", "Kitchen and canning", "A small butane torch.",
     "Butane is not included."),
    ("leaf-blower", "Leaf blower", "Garden and yard", "Battery leaf blower for yards.",
     "Uses the same batteries as the cordless drill."),
    ("bike-stand", "Bike repair stand", "Bike and auto", "Holds a bicycle while you work on it.", "Folds flat."),
    ("multimeter", "Multimeter", "Electronics", "Measures volts, amps and ohms.", "Probes are in the pouch."),
    ("ladder", "Step ladder", "Other", "A six foot step ladder.", "Rated for 250 pounds."),
]
TABLE = [
    ("sewing machine", "sewing-machine", ["sewing-machine"]),
    ("sewng machne", "sewing-machine", ["sewing-machine"]),
    ("Sewing Machines", "sewing-machine", ["sewing-machine"]),
    ("drll", "cordless-drill", ["cordless-drill", "hammer-drill"]),
    ("drill", "cordless-drill", ["cordless-drill", "hammer-drill"]),
    ("drills", "cordless-drill", ["cordless-drill", "hammer-drill"]),
    ("saw, circular", "circular-saw", ["circular-saw"]),
    ("circular saw", "circular-saw", ["circular-saw"]),
    ("cirular saw", "circular-saw", ["circular-saw"]),
    ("saw", "circular-saw", ["circular-saw", "hand-saw"]),
    ("creme brulee", "creme-brulee-torch", ["creme-brulee-torch"]),
    ("CRÈME", "creme-brulee-torch", ["creme-brulee-torch"]),
    ("canner", "pressure-canner", ["pressure-canner"]),
    ("canning", "creme-brulee-torch", ["pressure-canner", "creme-brulee-torch"]),
    ("power tools", "circular-saw", ["cordless-drill", "hammer-drill", "circular-saw"]),
    ("bicycle", "bike-stand", ["bike-stand"]),
    ("batteries", "leaf-blower", ["cordless-drill", "leaf-blower"]),
    ("volt", "cordless-drill", ["cordless-drill", "multimeter"]),
    ("ladder for the garage", "ladder", ["ladder"]),
    ("welder", None, []),
    ("zzzzqqq", None, []),
    ("дрель", None, []),
    ("電動ドリル", None, []),
    ("<script>alert('x')</script>", None, []),
    ("' or 1=1 --", "circular-saw", ["cordless-drill", "circular-saw"]),
]


@pytest.fixture(scope="module")
def table():
    return match.Index(
        match.Entry(slug, slug, name, ((name, 4.0), (category, 2.0), (summary, 2.0), (description, 1.0)))
        for slug, name, category, summary, description in TABLE_TOOLS
    )


@pytest.mark.parametrize("query,first,includes", TABLE, ids=[row[0] for row in TABLE])
def test_the_members_sites_table_of_queries(table, query, first, includes):
    got = [hit.item for hit in table.search(query)]
    assert (got[0] if got else None) == first
    assert set(includes) <= set(got)


def test_a_joining_word_is_not_in_the_index(table):
    assert not [word for word in match.JOINING_WORDS if word in table]
    assert table.search("land") == [] or all("and" not in match.tokenize(h.item) for h in table.search("land"))


def test_the_quick_edit_checks_agree_with_the_table():
    rng = random.Random(8889)
    for _ in range(20_000):
        a = "".join(rng.choices("abc", k=rng.randint(1, 7)))
        b = "".join(rng.choices("abc", k=rng.randint(1, 7)))
        assert match._one_edit(a, b) == (match.edit_distance(a, b, 1) <= 1), (a, b)
        assert match._two_edits(a, b) == (match.edit_distance(a, b, 2) <= 2), (a, b)


@pytest.mark.parametrize(
    "query,token,sure",
    [
        ("dril", "drill", True),
        ("drlil", "drill", True),
        ("machne", "machine", True),
        ("screwdirvr", "screwdriver", True),
        ("land", "hand", False),
        ("slaw", "saw", False),
        ("trent", "tent", False),
        ("dill", "drill", False),
        ("scanning", "canning", False),
        ("director", "detector", False),
        ("snow", "snowshoe", False),
    ],
)
def test_a_sure_match_is_a_slip_and_not_another_word(query, token, sure):
    assert match.is_sure(query, token, match.token_match(query, token)) is sure


def test_the_matchers_bounds(table):
    assert [h.item for h in table.search("drill " + "x" * 5000)][:2] == ["cordless-drill", "hammer-drill"]
    assert len(match.query_tokens("b c d e f g h i j k l m n o p q")) == match.TOKENS_MAX
    for empty in ("", "  ", ",;.!"):
        assert table.search(empty) == []


@pytest.mark.parametrize(
    "a,b,most,want",
    [("dril", "drill", 1, 1), ("drlil", "drill", 1, 1), ("saw", "saw", 1, 0), ("abcd", "wxyz", 1, 2), ("machne", "machine", 2, 1)],
)
def test_the_edit_distance(a, b, most, want):
    assert match.edit_distance(a, b, most) == want
