# SPDX-License-Identifier: AGPL-3.0-or-later
"""The local lookup, and the three ways into it (TIN-8889).

The gftb engine, ``/widget/gftb/search`` and ``/gftb-search`` return the Tool
Bus tools. The feeds are the recorded ones of ``test_toolbus.py`` and the
pages an invented club site, so no request leaves the process.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import importlib.util
import json
from pathlib import Path

import pytest
import yaml

from xoxd_search import gftb, local, toolbus, tool_page, widget

ROOT = Path(__file__).absolute().parents[1]
SEARX = ROOT / "third_party/searxng/searx"
FIXTURES = Path(__file__).with_name("fixtures")
CARDS = json.loads((FIXTURES / "toolbus-cards.json").read_text())
NOTICES = json.loads((FIXTURES / "toolbus-notices.json").read_text())
O = gftb.ORIGIN
M = "https://members.greatfallstoolbus.org"
DRILL = M + "/tools/dewalt-cordless-drill-18v"
SEWING = M + "/tools/sewing-machine"
NOW = dt.datetime(2027, 1, 1, 12, tzinfo=dt.timezone.utc).timestamp()


def feeds(cards=CARDS, notices=NOTICES, wall=lambda: NOW):
    def fetch(path, timeout, max_bytes):
        doc = cards if path == "/tools/cards.json" else notices
        return gftb.Response(200, {"content-type": "application/json"}, json.dumps(doc).encode())

    r = toolbus.FeedReader(fetch=fetch, wall=wall)
    assert r.refresh()
    return r


PAGES = gftb.Index(
    gftb.with_words(
        [
            gftb.Page(O + "/", "Great Falls Tool Bus", "", "A tool library. Borrow tools in Lewiston and Auburn."),
            gftb.Page(O + "/visit/", "Visit | Great Falls Tool Bus", "", "Thursday hours and how to borrow a drill."),
            gftb.Page(O + "/volunteer/", "Volunteer | Great Falls Tool Bus", "", "Join a repair night."),
        ]
    ),
    0.0,
)


@pytest.fixture(autouse=True)
def memory(monkeypatch):
    """This process's copies: the invented pages and the recorded feeds."""
    reader = feeds()
    site = gftb.SiteIndex(fetch=None)
    site._index = PAGES
    for thing in (reader, site):
        monkeypatch.setattr(thing, "start", lambda: None)
    monkeypatch.setattr(gftb, "INDEX", site)
    monkeypatch.setattr(toolbus, "FEEDS", reader)
    monkeypatch.setattr(local.time, "time", lambda: NOW)


def urls(answer):
    return [item.url for item in answer.items]


# --- lookup -------------------------------------------------------------------


@pytest.mark.parametrize(
    "query,first",
    [
        ("drill", DRILL),
        ("dril", DRILL),
        ("drils", DRILL),
        ("borow a dril", DRILL),
        ("borrow a drill near me", DRILL),
        ("where can I rent a cordless drill in Lewiston Maine", DRILL),
        ("sewng machne", SEWING),
        ("sewing machine", SEWING),
        ("tent", M + "/tools/backpacking-tent"),
        ("canning tools", M + "/tools/4-piece-canning-supply"),
        ("crockpot", None),
        ("circular saws", M + "/tools/circular-saw"),
        ("pex tool", M + "/tools/pex-expansion-tool"),
        ("laser level", M + "/tools/laser-level"),
    ],
)
def test_a_tool_query_gives_the_tool_first(query, first):
    answer = local.lookup(query)
    if first is None:
        assert not answer.strong
        return
    assert answer.strong is True
    top = answer.items[0]
    assert (top.url, top.kind, top.source) == (first, "tool", "toolbus")
    assert top.score >= local.STRONG


@pytest.mark.parametrize(
    "query",
    [
        "python tutorial",
        "apache drill",
        "drill sergeant",
        "test",
        "test results",
        "hand sanitizer",
        "machine learning",
        "metal",
        "baby names",
        "usb c",
        "blender",
        "house for rent",
        "bus schedule",
        "public library hours",
        "events this weekend",
        "chamber of commerce",
        "power outage",
        "la",
        "near me",
        "help",
        "news",
        "volunteer",
        "дрель",
    ],
)
def test_an_ordinary_query_is_never_strong(query):
    answer = local.lookup(query, limit=10)
    assert answer.strong is False, answer.items
    assert all(item.score < local.STRONG for item in answer.items)


@pytest.mark.parametrize(
    "query",
    ["python tutorial", "test results", "usb c", "blender", "bus schedule", "baby names", "events this weekend", "near me", "la"],
)
def test_chance_matches_are_not_listed(query):
    assert [i for i in local.lookup(query, limit=10).items if i.kind == "tool" and i.url != M + "/tools/baby-carrier-pack"] == []


@pytest.mark.parametrize("query", ["borrow tools", "tool library", "tool bus", "tools to borrow near me", "Great Falls Tool Bus"])
def test_a_query_for_any_tool_gives_the_tools_page(query):
    answer = local.lookup(query)
    assert answer.strong and answer.items[0].url == M + "/tools"
    assert answer.items[0].snippet == "25 tools on the Great Falls Tool Bus Tools page."


def test_an_item_says_what_it_is_and_whether_it_is_in():
    sewing = local.lookup("sewing machine").items[0]
    assert sewing.title == "Sewing machine"
    assert sewing.snippet.startswith(
        "Tool to borrow from the Great Falls Tool Bus. Available. Sewing and textiles. A Singer Heavy Duty"
    )
    assert len(sewing.snippet) <= gftb.SNIPPET_CHARS and sewing.snippet.endswith("...")
    assert (sewing.place, sewing.starts_at, sewing.ends_at) == (None, None, None)


def test_an_old_copy_does_not_say_available(monkeypatch):
    monkeypatch.setattr(local.time, "time", lambda: NOW + 2 * toolbus.AVAILABILITY_SECONDS)
    assert "Available" not in local.lookup("drill").items[0].snippet


def test_notices_and_events_are_found_until_their_day(monkeypatch):
    answer = local.lookup("photograph tools")
    (found,) = [i for i in answer.items if i.kind == "notice"]
    assert answer.strong and found.title == "Help us photograph the tools" and "@" not in found.snippet
    row = {
        **NOTICES["notices"][0],
        "title": "Repair night",
        "event": {"start": "2027-01-04T23:00:00.000Z", "end": None, "place": "The bus", "calendarUrl": "x"},
    }
    monkeypatch.setattr(toolbus, "FEEDS", feeds(notices={"notices": [row]}))
    event = local.lookup("repair night").items[0]
    assert (event.kind, event.place) == ("event", "The bus")
    assert event.starts_at == dt.datetime(2027, 1, 4, 23, tzinfo=dt.timezone.utc)
    monkeypatch.setattr(local.time, "time", lambda: NOW + 30 * 86400)
    assert not [i for i in local.lookup("repair night").items if i.kind == "event"]


def test_pages_come_back_and_stay_weak_unless_the_club_is_named():
    hours = local.lookup("thursday hours")
    assert urls(hours) == [O + "/visit/"] and hours.items[0].kind == "page" and not hours.strong
    named = [i for i in local.lookup("tool library").items if i.kind == "page"]
    assert named and all(i.score >= local.STRONG for i in named)


def test_the_bounds_of_a_lookup():
    for query in ("", "   ", None):
        assert local.lookup(query) == local.LocalAnswer([], False)
    assert local.lookup("saw", limit=0).items == []
    assert len(local.lookup("saw", limit=2).items) == 2
    assert len(local.lookup("saw", limit=10**6).items) <= local.MAX_LIMIT
    assert local.lookup("drill " + "x" * 5000).items
    assert local.lookup("drill", deadline_s=0).items == []


def test_every_score_is_in_range_and_the_list_is_sorted():
    for query in ("drill", "saw", "power tools", "tool library", "borrow", "photograph the tools"):
        scores = [i.score for i in local.lookup(query, limit=50).items]
        assert scores == sorted(scores, reverse=True) and all(0 <= s <= 1 for s in scores), query


def test_before_the_first_read_nothing_is_known(monkeypatch):
    monkeypatch.setattr(gftb, "INDEX", gftb.SiteIndex(fetch=None))
    monkeypatch.setattr(toolbus, "FEEDS", toolbus.FeedReader(fetch=None))
    for query in ("drill", "borrow tools"):
        assert local.lookup(query) == local.LocalAnswer([], False)


# --- providers ------------------------------------------------------------------


def _extra(query, lang, limit, deadline_s):
    assert 0 < deadline_s <= 0.2 and lang == "so"
    return [
        local.LocalItem("dla", "event", "Art walk", "https://example.org/walk", score=0.9),
        local.LocalItem("dla", "tool", "Same address", DRILL, score=0.1),
    ]


def _broken(query, lang, limit, deadline_s):
    raise RuntimeError("words of the visitor")


def test_a_second_provider_joins_by_one_name_and_a_broken_one_is_left_out(monkeypatch, caplog):
    monkeypatch.setattr(local, "_load", {"m": local.memory_items, "b": _broken, "x": _extra}.__getitem__)
    monkeypatch.setattr(local, "PROVIDERS", ["b", "gone", "m", "x"])
    answer = local.lookup("drill", "so", 10)
    assert {"https://example.org/walk", DRILL} <= set(urls(answer))
    assert urls(answer).count(DRILL) == 1
    assert next(i for i in answer.items if i.url == DRILL).title.startswith("DeWalt")
    assert "RuntimeError" in caplog.text and "visitor" not in caplog.text and "drill" not in caplog.text


def test_the_registered_names_load():
    for name in local.PROVIDERS:
        assert callable(local._load(name))
    assert [f.name for f in dataclasses.fields(local.LocalItem)] == [
        "source", "kind", "title", "url", "snippet", "place", "starts_at", "ends_at", "score",
    ]  # fmt: skip


# --- the three ways in ------------------------------------------------------------


@pytest.mark.parametrize("query,first", [("drill", DRILL), ("dril", DRILL), ("borow a dril", DRILL), ("sewng machne", SEWING)])
def test_the_engine_and_the_widget_give_the_tool_first(query, first):
    spec = importlib.util.spec_from_file_location("engine_gftb_local", SEARX / "engines/gftb.py")
    engine = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(engine)
    results = engine.search(query, {})
    assert results[0]["url"] == first and set(results[0]) == {"url", "title", "content"}
    status, body, _ = widget.search_reply(query, "", "", PAGES)
    doc = json.loads(body)
    assert status == 200 and doc["ready"] is True
    assert doc["results"][0]["url"] == first and doc["results"][0]["kind"] == "tool"
    assert [r["url"] for r in doc["results"]] == [r["url"] for r in results]


def test_a_page_and_a_tool_share_one_reply():
    doc = json.loads(widget.search_reply("borrow a drill", "", "", PAGES)[1])
    assert [r["kind"] for r in doc["results"]][:2] == ["tool", "page"]


def test_a_link_off_the_public_pages_never_reaches_a_reply():
    bad = toolbus.Tool("Drill", M + "/admin/drill")
    poisoned = toolbus.Feeds(tools=toolbus.match.Index([toolbus._tool_entry(bad)]))
    assert json.loads(widget.search_reply("drill", "", "", None, poisoned)[1])["results"] == []


def test_the_page_says_it_lists_tools():
    words = " ".join(tool_page.WORDS.values()) + " ".join(widget.DEMO_WORDS.values())
    assert "does not" not in tool_page.WORDS["tools"] and "no tool" not in words
    assert "tools to borrow" in tool_page.WORDS["scope"]


def test_gftb_stays_off_in_the_general_search():
    engines = yaml.safe_load((SEARX / "settings.yml").read_text())["engines"]
    assert next(e for e in engines if e["name"] == "gftb")["disabled"] is True
