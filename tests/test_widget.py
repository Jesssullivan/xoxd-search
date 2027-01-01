# SPDX-License-Identifier: AGPL-3.0-or-later
"""The site search widget for the club's own pages (TIN-8889).

Jess asked for tool search on the club's site, "perhraps even a dedicated
local widget" (Linear TIN-8889, ``45f91eba``). These tests hold the JSON
endpoint, the CORS rule for the club's origin alone, the plain form that
works with scripts off, the script and stylesheet a page loads and the limit
per address. The index is built from a fake site, so no request leaves the
process.
"""

from __future__ import annotations

import ast
import html.parser
import importlib
import json
import logging
import re
import sys
import threading
import types
from pathlib import Path
from urllib.parse import urlencode

import pytest

from xoxd_search import config, gftb, runtime, widget

ROOT = Path(__file__).absolute().parents[1]
SEARX = ROOT / "third_party/searxng/searx"
WEBAPP = (SEARX / "webapp.py").read_text()
AGENTS = (ROOT / "AGENTS.md").read_text()
SCRIPT = (ROOT / "xoxd_search/widget/gftb-widget.js").read_text()
STYLE = (ROOT / "xoxd_search/widget/gftb-widget.css").read_text()

O = gftb.ORIGIN
CLUB = config.GFTB_WIDGET_ORIGIN
HTML = {"content-type": "text/html; charset=utf-8"}


def page(title, body):
    return f"<!doctype html><html><head><title>{title}</title></head><body><main>{body}</main></body></html>".encode()


def fake_index(n=3):
    """A crawl of an invented club site: a drill press page, a ladder page,
    a sitemap of them and ``n - 2`` filler pages."""
    routes = {
        "/tools/drill-press/": page("Drill press | Great Falls Tool Bus", "<p>Borrow the bench drill press.</p>"),
        "/tools/ladder/": page("Step ladder | Great Falls Tool Bus", "<p>A six foot step ladder.</p>"),
    }
    for i in range(n - 2):
        routes[f"/tools/clamp-{i}/"] = page(f"Clamp {i} | Great Falls Tool Bus", "<p>A bar clamp to borrow.</p>")
    locs = "".join(f"<url><loc>{O}{p}</loc></url>" for p in routes)
    sitemap = f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{locs}</urlset>'.encode()

    def fetch(path, timeout, max_bytes):
        if path == "/sitemap.xml":
            return gftb.Response(200, {"content-type": "text/xml"}, sitemap)
        if path in routes:
            return gftb.Response(200, HTML, routes[path])
        return gftb.Response(404, {}, b"")

    return gftb.crawl(fetch=fetch)


@pytest.fixture(scope="module")
def index():
    return fake_index()


# --- the settings -------------------------------------------------------------


def test_the_allowed_origin_is_the_clubs_public_site_by_default():
    assert CLUB == O == "https://greatfallstoolbus.org"
    assert config.Config.from_env({}).gftb_widget_origin == CLUB
    assert config.Config.from_env({"XOXD_GFTB_WIDGET_ORIGIN": ""}).gftb_widget_origin == ""
    assert config.Config.from_env({"XOXD_GFTB_WIDGET_ORIGIN": " https://www.greatfallstoolbus.org "}).gftb_widget_origin == (
        "https://www.greatfallstoolbus.org"
    )


@pytest.mark.parametrize(
    "raw",
    [
        "*",
        "null",
        "http://greatfallstoolbus.org",
        "https://greatfallstoolbus.org/",
        "https://greatfallstoolbus.org/tools",
        "https://greatfallstoolbus.org:443",
        "https://user@greatfallstoolbus.org",
        "https://GreatFallsToolBus.org",
        "https://greatfallstoolbus.org.",
        "https://*.greatfallstoolbus.org",
        "https://greatfallstoolbus.org,https://example.org",
        "https://greatfallstoolbus.org https://example.org",
        "greatfallstoolbus.org",
        "https://members.greatfallstoolbus.org",
    ],
)
def test_an_origin_setting_that_is_not_one_https_origin_is_refused(raw):
    with pytest.raises(ValueError, match="XOXD_GFTB_WIDGET_ORIGIN"):
        config.Config.from_env({"XOXD_GFTB_WIDGET_ORIGIN": raw})


# --- the CORS rule ------------------------------------------------------------


def test_the_clubs_origin_alone_may_read_the_reply(index):
    status, body, headers = widget.search_reply("drill press", CLUB, CLUB, index)
    assert status == 200
    assert headers["Access-Control-Allow-Origin"] == CLUB
    assert headers["Vary"] == "Origin"
    assert "Access-Control-Allow-Credentials" not in headers


@pytest.mark.parametrize(
    "origin",
    [
        "",
        "null",
        "https://members.greatfallstoolbus.org",
        "http://greatfallstoolbus.org",
        "https://greatfallstoolbus.org.example.test",
        "https://evilgreatfallstoolbus.org",
        "https://greatfallstoolbus.org:8443",
        "https://GREATFALLSTOOLBUS.ORG",
        "https://search.xoxd.ai",
        "https://example.org",
    ],
)
def test_every_other_origin_gets_no_allow_header(index, origin):
    status, body, headers = widget.search_reply("drill press", origin, CLUB, index)
    assert status == 200
    assert "Access-Control-Allow-Origin" not in headers
    assert headers["Vary"] == "Origin"
    code, pre = widget.preflight(origin, "GET", CLUB)
    assert code == 403 and "Access-Control-Allow-Origin" not in pre


def test_with_the_setting_empty_no_origin_may_read(index):
    for origin in (CLUB, "", "null"):
        _, _, headers = widget.search_reply("drill press", origin, "", index)
        assert "Access-Control-Allow-Origin" not in headers
        assert widget.preflight(origin, "GET", "")[0] == 403


def test_a_preflight_allows_a_get_from_the_club_and_nothing_else():
    code, headers = widget.preflight(CLUB, "GET", CLUB)
    assert code == 204
    assert headers["Access-Control-Allow-Origin"] == CLUB
    assert headers["Access-Control-Allow-Methods"] == "GET"
    assert "Access-Control-Allow-Credentials" not in headers
    assert "Access-Control-Allow-Headers" not in headers
    for method in ("POST", "PUT", "DELETE", ""):
        code, headers = widget.preflight(CLUB, method, CLUB)
        assert code == 403 and "Access-Control-Allow-Origin" not in headers


# --- the endpoint -------------------------------------------------------------


def test_the_reply_holds_club_pages_only(index):
    status, body, headers = widget.search_reply("drill press", CLUB, CLUB, index)
    doc = json.loads(body)
    assert doc["query"] == "drill press" and doc["ready"] is True
    assert [r["url"] for r in doc["results"]] == [O + "/tools/drill-press/"]
    assert doc["results"][0]["title"] == "Drill press | Great Falls Tool Bus"
    # The key set is pinned below under "the body gftb-site reads".
    assert {"url", "title", "content"} <= set(doc["results"][0])
    assert all(gftb.refusal(r["url"]) is None for r in doc["results"])
    assert headers["Cache-Control"] == "no-store"
    assert not any(k.lower() == "set-cookie" for k in headers)


def test_a_result_the_host_rule_refuses_never_reaches_the_reply(index):
    bad = gftb.Page("https://members.greatfallstoolbus.org/drill/", "Drill press", "", "drill press")
    poisoned = gftb.Index(gftb.with_words(list(index.pages) + [bad]), 0.0)
    doc = json.loads(widget.search_reply("drill press", CLUB, CLUB, poisoned)[1])
    assert [r["url"] for r in doc["results"]] == [O + "/tools/drill-press/"]


def test_results_are_bounded_and_the_query_is_cut():
    idx = fake_index(40)
    doc = json.loads(widget.search_reply("clamp", CLUB, CLUB, idx)[1])
    assert len(doc["results"]) == widget.MAX_RESULTS == 10
    long = "clamp " + "x" * 500
    doc = json.loads(widget.search_reply(long, CLUB, CLUB, idx)[1])
    assert len(doc["query"]) == widget.MAX_QUERY_CHARS


@pytest.mark.parametrize("q", ["", "   ", "\n\t"])
def test_an_empty_query_is_400_and_still_readable_by_the_club(index, q):
    status, body, headers = widget.search_reply(q, CLUB, CLUB, index)
    assert status == 400 and json.loads(body) == {"error": "no query"}
    assert headers["Access-Control-Allow-Origin"] == CLUB


def test_the_bytes_of_a_200_a_400_and_a_429():
    # Another site's code reads these bodies. Letters go out as UTF-8, not as
    # escapes, with a space after each comma and colon.
    saw = gftb.Page(O + "/tools/saw/", "Scie \u00e0 m\u00e9taux", "", 'A <b> "saw" & \u00bd inch blade')
    idx = gftb.Index(gftb.with_words([saw]), 0.0)
    status, body, _ = widget.search_reply(" m\u00e9taux  scie ", CLUB, CLUB, idx)
    assert (status, body) == (
        200,
        b'{"query": "m\xc3\xa9taux scie", "ready": true, "results": ['
        b'{"url": "https://greatfallstoolbus.org/tools/saw/", "title": "Scie \xc3\xa0 m\xc3\xa9taux", '
        b'"content": "A <b> \\"saw\\" & \xc2\xbd inch blade", "kind": "page"}]}',
    )
    none = widget.search_reply("anvil", CLUB, CLUB, idx)[:2]
    assert none == (200, b'{"query": "anvil", "ready": true, "results": []}')
    early = widget.search_reply("anvil", CLUB, CLUB, None)[:2]
    assert early == (200, b'{"query": "anvil", "ready": false, "results": []}')
    assert widget.search_reply("", CLUB, CLUB, idx)[:2] == (400, b'{"error": "no query"}')
    assert widget.refused_reply(CLUB, CLUB)[:2] == (429, b'{"error": "too many requests"}')


def test_before_the_first_crawl_the_reply_says_not_ready():
    doc = json.loads(widget.search_reply("drill press", CLUB, CLUB, None)[1])
    assert (doc["query"], doc["ready"], doc["results"]) == ("drill press", False, [])


def _route(name, namespace):
    tree = ast.parse(WEBAPP)
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
    node.decorator_list = []
    exec(compile(ast.Module(body=[node], type_ignores=[]), "webapp.py", "exec"), namespace)
    return namespace[name]


def _response(response="", status=200, mimetype=None, headers=None):
    return {"body": response, "status": status, "mimetype": mimetype, "headers": headers or {}}


class _Request:
    def __init__(self, method="GET", args=None, headers=None):
        self.method = method
        self.args = args or {}
        self.headers = headers or {}


class _Runtime:
    def __init__(self, cfg):
        self._cfg = cfg

    def config(self):
        return self._cfg


class _Gftb:
    def __init__(self, idx):
        self.INDEX = type("I", (), {"index": idx})()


# Under the limit. The tests of the limit itself run the real searx/limiter.py.
UNDER = types.SimpleNamespace(widget_allowed=lambda request: True)


def test_the_routes_are_in_the_webapp_overlay():
    assert "@app.route('/widget/<name>', methods=['GET'])\ndef xoxd_widget_asset(name):" in WEBAPP
    assert "@app.route('/widget/gftb/search', methods=['GET', 'OPTIONS'])\ndef xoxd_widget_search():" in WEBAPP
    assert "from xoxd_search import widget as xoxd_widget" in WEBAPP
    assert "from xoxd_search import gftb as xoxd_gftb" in WEBAPP
    assert widget.SEARCH_PATH == "/widget/gftb/search"


def test_the_search_route_answers_from_the_index_with_the_setting(index):
    def run(cfg, request):
        ns = {
            "Response": _response,
            "sxng_request": request,
            "xoxd_runtime": _Runtime(cfg),
            "xoxd_widget": widget,
            "xoxd_gftb": _Gftb(index),
            "limiter": UNDER,
        }
        return _route("xoxd_widget_search", ns)()

    cfg = config.Config.from_env({})
    got = run(cfg, _Request(args={"q": "ladder"}, headers={"Origin": CLUB}))
    assert got["status"] == 200 and got["mimetype"] == "application/json"
    assert [r["url"] for r in json.loads(got["body"])["results"]] == [O + "/tools/ladder/"]
    assert got["headers"]["Access-Control-Allow-Origin"] == CLUB

    off = config.Config.from_env({"XOXD_GFTB_WIDGET_ORIGIN": ""})
    got = run(off, _Request(args={"q": "ladder"}, headers={"Origin": CLUB}))
    assert "Access-Control-Allow-Origin" not in got["headers"]

    got = run(cfg, _Request("OPTIONS", headers={"Origin": CLUB, "Access-Control-Request-Method": "GET"}))
    assert got["status"] == 204 and got["headers"]["Access-Control-Allow-Origin"] == CLUB
    got = run(cfg, _Request("OPTIONS", headers={"Origin": "https://example.org", "Access-Control-Request-Method": "GET"}))
    assert got["status"] == 403


def test_the_asset_route_serves_the_two_files_and_nothing_else():
    serve = _route("xoxd_widget_asset", {"Response": _response, "xoxd_widget": widget})
    js = serve("gftb.js")
    assert js["status"] == 200 and js["mimetype"] == "text/javascript"
    assert js["body"] == SCRIPT.encode()
    assert js["headers"]["Cross-Origin-Resource-Policy"] == "cross-origin"
    css = serve("gftb.css")
    assert css["status"] == 200 and css["mimetype"] == "text/css" and css["body"] == STYLE.encode()
    for name in ("gftb-widget.js", "../widget.py", "x.js", "", "gftb.JS"):
        assert serve(name)["status"] == 404, name


# --- the plain form -------------------------------------------------------------


class _Form(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags: list[tuple[str, dict[str, str]]] = []
        self.label_text = ""
        self._label = False

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, {k: v or "" for k, v in attrs}))
        self._label = tag == "label"

    def handle_endtag(self, tag):
        if tag == "label":
            self._label = False

    def handle_data(self, data):
        if self._label:
            self.label_text += data


def _parse(line):
    p = _Form()
    p.feed(line)
    p.close()
    return p


def test_the_form_posts_to_the_search_page_with_scripts_off():
    style, form = widget.embed_lines()
    p = _parse(form)
    tags = dict((t, a) for t, a in p.tags if t != "input")
    f = tags["form"]
    assert f["action"] == "https://search.xoxd.ai/search" and f["method"] == "post"
    assert f["role"] == "search" and f["aria-label"]
    # Nothing in the form needs a script: no handler attribute anywhere.
    assert not any(k.startswith("on") for _, a in p.tags for k in a)
    inputs = [a for t, a in p.tags if t == "input"]
    fields = {a["name"]: a.get("value", "") for a in inputs}
    assert set(fields) == {"q", "engines"} and fields["engines"] == "gftb"
    q = next(a for a in inputs if a["name"] == "q")
    assert q["type"] == "search" and "required" in q and q["maxlength"] == str(widget.MAX_QUERY_CHARS)
    hidden = next(a for a in inputs if a["name"] == "engines")
    assert hidden["type"] == "hidden"
    assert tags["button"]["type"] == "submit"
    # The script is the one served here, deferred, inside the form.
    assert tags["script"] == {"src": "https://search.xoxd.ai" + widget.SCRIPT_PATH, "defer": ""}
    assert _parse(style).tags == [("link", {"rel": "stylesheet", "href": "https://search.xoxd.ai" + widget.STYLE_PATH})]


def test_the_form_is_labelled_for_screen_readers_and_keyboard_reachable():
    _, form = widget.embed_lines()
    p = _parse(form)
    label = next(a for t, a in p.tags if t == "label")
    q = next(a for t, a in p.tags if t == "input" and a.get("name") == "q")
    assert label["for"] == q["id"] == "xoxd-gftb-q"
    assert p.label_text.strip() == "Search tools and pages"
    # Native controls only, none taken out of the tab order.
    assert not any("tabindex" in a for _, a in p.tags)
    assert {t for t, _ in p.tags} == {"form", "label", "input", "button", "script"}


def test_the_posted_form_is_the_stable_gftb_request():
    """What the browser posts with scripts off is the engine's stable request,
    ``q`` and ``engines=gftb``, which the search page answers from the gftb
    engine alone (searx/engines/gftb.py)."""
    _, form = widget.embed_lines()
    inputs = [a for t, a in _parse(form).tags if t == "input"]
    posted = urlencode([(a["name"], a.get("value") or "drill press") for a in inputs])
    assert posted == "q=drill+press&engines=gftb"
    engine = (SEARX / "engines/gftb.py").read_text()
    assert "GET /search?q=<text>&engines=gftb" in engine
    assert "@app.route('/search', methods=['GET', 'POST'])" in WEBAPP


def test_agents_md_shows_the_two_lines_byte_for_byte():
    style, form = widget.embed_lines()
    assert "\n" + style + "\n" + form + "\n" in AGENTS


# --- the script and stylesheet ------------------------------------------------


def test_the_script_asks_only_its_own_origin_and_keeps_nothing():
    # No absolute address: the only host it asks is the form action's.
    assert not re.search(r"https?://", SCRIPT.split("*/", 2)[-1])
    assert "new URL(form.action, document.baseURI).origin" in SCRIPT
    assert 'var PATH = "' + widget.SEARCH_PATH + '"' in SCRIPT
    assert 'credentials: "omit"' in SCRIPT and 'referrerPolicy: "no-referrer"' in SCRIPT
    for banned in (
        "document.cookie",
        "localStorage",
        "sessionStorage",
        "indexedDB",
        "sendBeacon",
        "innerHTML",
        "outerHTML",
        "insertAdjacentHTML",
        "document.write",
        "eval(",
        "XMLHttpRequest",
        "import(",
        "<img",
        "new Image",
    ):
        assert banned not in SCRIPT, banned
    # Exactly one request site.
    assert SCRIPT.count("fetch(") == 1


def test_the_script_falls_back_to_the_plain_form_and_announces_results():
    assert ".catch(function () {" in SCRIPT and "form.submit()" in SCRIPT
    assert 'setAttribute("aria-live", "polite")' in SCRIPT
    assert 'setAttribute("role", "status")' in SCRIPT
    assert 'list.setAttribute("aria-label", "Search results")' in SCRIPT
    assert '"aria-controls"' in SCRIPT
    # Results are links, reachable by Tab; Escape clears them.
    assert 'el("a", "xoxd-gftb-link"' in SCRIPT and 'event.key === "Escape"' in SCRIPT
    # Only https links reach the page.
    assert 'u.protocol === "https:"' in SCRIPT


def test_the_stylesheet_loads_nothing_and_keeps_to_its_own_classes():
    body = re.sub(r"/\*.*?\*/", "", STYLE, flags=re.S)
    assert "url(" not in body and "@import" not in body and "@font-face" not in body
    selectors = [s.strip() for block in re.findall(r"([^{}]+)\{", body) for s in block.split(",")]
    assert selectors
    assert all(s.startswith((".xoxd-gftb ", ".xoxd-gftb-", ".xoxd-gftb\n")) or s == ".xoxd-gftb" for s in selectors), selectors
    assert ":focus-visible" in body and "outline" in body


# --- the body gftb-site reads -------------------------------------------------
#
# The club site (gftb-site) reads GET /widget/gftb/search from the browser and
# loads no script from this host. Its seat was told on December 21, 2026 that
# this body changes by adding keys only, announced before merge, and that a
# key which must change meaning gets a new path (TIN-8889).
#
# Two checks hold that promise:
#
# - REQUIRED_* lists what gftb-site reads. The reply must hold those keys, with
#   those types. Removing or renaming one fails with ADDITIVE_ONLY. A new key
#   passes.
# - SNAPSHOT_* is the whole body as it is today. A developer updates it on
#   purpose. A key missing from the reply fails with ADDITIVE_ONLY. A key the
#   snapshot lacks only warns, so adding a key still passes, and the warning
#   asks for the snapshot update and the announcement.

ADDITIVE_ONLY = "additive only: gftb-site reads this body; announce before merge (TIN-8889)"
REQUIRED_TOP = {"query": str, "ready": bool, "results": list}
REQUIRED_ITEM = {"url": str, "title": str, "content": str}
SNAPSHOT_TOP = frozenset({"query", "ready", "results"})
SNAPSHOT_ITEM = frozenset({"url", "title", "content", "kind"})
NO_QUERY = {"error": "no query"}


@pytest.fixture
def no_network(monkeypatch):
    """Any socket connect in these tests is a failure: the index is a fake."""

    def refuse(*args, **kwargs):
        raise AssertionError("the contract tests must not touch the network")

    import socket

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


@pytest.fixture(scope="module")
def big_index():
    return fake_index(40)


def _ask(idx, args, origin=CLUB):
    ns = {
        "Response": _response,
        "sxng_request": _Request(args=args, headers={"Origin": origin}),
        "xoxd_runtime": _Runtime(config.Config.from_env({})),
        "xoxd_widget": widget,
        "xoxd_gftb": _Gftb(idx),
        "limiter": UNDER,
    }
    return _route("xoxd_widget_search", ns)()


def _check_required(doc):
    missing = [k for k in REQUIRED_TOP if k not in doc]
    assert not missing, f"{ADDITIVE_ONLY}: top-level keys gone {missing}"
    wrong = [k for k, kind in REQUIRED_TOP.items() if type(doc[k]) is not kind]
    assert not wrong, f"{ADDITIVE_ONLY}: top-level keys changed type {wrong}"
    for item in doc["results"]:
        missing = [k for k in REQUIRED_ITEM if k not in item]
        assert not missing, f"{ADDITIVE_ONLY}: result keys gone {missing}"
        wrong = [k for k, kind in REQUIRED_ITEM.items() if type(item[k]) is not kind]
        assert not wrong, f"{ADDITIVE_ONLY}: result keys changed type {wrong}"


def _check_snapshot(doc):
    import warnings

    gone = sorted(SNAPSHOT_TOP - set(doc))
    assert not gone, f"{ADDITIVE_ONLY}: top-level keys gone {gone}"
    extra = sorted(set(doc) - SNAPSHOT_TOP)
    if extra:
        warnings.warn(f"new top-level keys {extra}: update SNAPSHOT_TOP and tell gftb-site before merge (TIN-8889)")
    for item in doc["results"]:
        gone = sorted(SNAPSHOT_ITEM - set(item))
        assert not gone, f"{ADDITIVE_ONLY}: result keys gone {gone}"
        extra = sorted(set(item) - SNAPSHOT_ITEM)
        if extra:
            warnings.warn(f"new result keys {extra}: update SNAPSHOT_ITEM and tell gftb-site before merge (TIN-8889)")


def test_gftb_site_the_snapshot_holds_every_required_key():
    assert set(REQUIRED_TOP) <= SNAPSHOT_TOP, ADDITIVE_ONLY
    assert set(REQUIRED_ITEM) <= SNAPSHOT_ITEM, ADDITIVE_ONLY


def test_gftb_site_a_200_reply_keeps_the_keys_it_reads(no_network, big_index):
    got = _ask(big_index, {"q": "clamp"})
    assert got["status"] == 200 and got["mimetype"] == "application/json"
    doc = json.loads(got["body"])
    assert doc["results"], "the fake index must answer, or the item keys go unchecked"
    _check_required(doc)
    _check_snapshot(doc)
    assert len(doc["results"]) <= gftb.MAX_RESULTS, ADDITIVE_ONLY


def test_gftb_site_the_reply_before_the_first_crawl_keeps_its_keys(no_network):
    doc = json.loads(_ask(None, {"q": "clamp"})["body"])
    _check_required(doc)
    _check_snapshot(doc)
    assert doc["ready"] is False and doc["results"] == []


@pytest.mark.parametrize("args", [{}, {"q": ""}, {"q": "   "}])
def test_gftb_site_a_missing_or_empty_query_is_400_no_query(no_network, index, args):
    got = _ask(index, args)
    assert got["status"] == 400, ADDITIVE_ONLY
    assert json.loads(got["body"]) == NO_QUERY, ADDITIVE_ONLY


@pytest.mark.parametrize("args", [{"q": "drill press"}, {}])
def test_gftb_site_every_reply_is_no_store_and_allows_the_club_alone(no_network, index, args):
    got = _ask(index, args)
    headers = got["headers"]
    assert headers["Cache-Control"] == "no-store", ADDITIVE_ONLY
    assert headers["Access-Control-Allow-Origin"] == "https://greatfallstoolbus.org", ADDITIVE_ONLY
    assert "*" not in headers.values(), ADDITIVE_ONLY
    other = _ask(index, args, origin="https://example.org")["headers"]
    assert "Access-Control-Allow-Origin" not in other, ADDITIVE_ONLY
    assert "*" not in other.values(), ADDITIVE_ONLY


def test_gftb_site_a_removed_or_renamed_key_fails_and_a_new_key_passes():
    """The checks above, run on edited bodies, so the promise is tested too."""
    item = {"url": O + "/", "title": "t", "content": "c", "kind": "page"}
    good = {"query": "q", "ready": True, "results": [item]}
    for bad in (
        {"ready": True, "results": []},
        {"q": "q", "ready": True, "results": []},
        {"query": "q", "ready": True, "results": [{"url": O + "/", "name": "t", "content": "c"}]},
    ):
        for check in (_check_required, _check_snapshot):
            with pytest.raises(AssertionError, match=re.escape(ADDITIVE_ONLY)):
                check(bad)
    with pytest.raises(AssertionError, match=re.escape(ADDITIVE_ONLY)):
        _check_required({"query": "q", "ready": "yes", "results": []})
    grown = dict(good, total=1, results=[dict(good["results"][0], score=1.0)])
    _check_required(grown)
    with pytest.warns(UserWarning, match="update SNAPSHOT_"):
        _check_snapshot(grown)


# --- the limit per address --------------------------------------------------------

# The real searx/limiter.py, botdetection/ip_limit.py and ProxyFix, over a fake
# clock and a sliding window that counts as valkeylib's script does. Flask,
# werkzeug and valkey are not in the test environment, so they are stand-ins.

LIMITER_TOML = """
[botdetection]
trusted_proxies = ['127.0.0.0/8', '::1', '10.0.0.0/8']
[botdetection.ip_lists]
pass_ip = ['100::/64', '127.0.0.0/8']
"""
HEADER_CHECKS = ("http_accept", "http_accept_encoding", "http_accept_language", "http_user_agent", "http_sec_fetch")


class _Windows:
    """incr_sliding_window over a clock the test moves. ``broken`` raises."""

    def __init__(self):
        self.now = 0.0
        self.hits: dict[str, list[float]] = {}
        self.broken: Exception | None = None

    def incr(self, client, name, duration):
        if self.broken:
            raise self.broken
        kept = [t for t in self.hits.get(name, []) if t >= self.now - duration]
        self.hits[name] = kept + [self.now]
        return len(self.hits[name])


class _Edge:
    """The widget route and the limiter behind the proxies of the deploy."""

    def __init__(self, limiter, ip_limit, proxy_fix, windows, idx):
        self.limiter, self.ip_limit, self.windows = limiter, ip_limit, windows
        self._proxy_fix = proxy_fix
        # One compiled route for all requests: a view reads the request from its globals.
        self._names = {
            "Response": _response,
            "xoxd_runtime": _Runtime(config.Config.from_env({})),
            "xoxd_widget": widget,
            "xoxd_gftb": _Gftb(idx),
            "limiter": limiter,
        }
        self._view = _route("xoxd_widget_search", self._names)

    def address(self, forwarded, peer="10.42.0.7"):
        """What request.remote_addr holds after ProxyFix."""
        seen = {}
        environ = {"REMOTE_ADDR": peer}
        if forwarded:
            environ["HTTP_X_FORWARDED_FOR"] = forwarded
        self._proxy_fix(lambda env, start: seen.update(env) or [])(environ, None)
        return seen["REMOTE_ADDR"]

    def widget(self, forwarded, origin=CLUB, method="GET"):
        request = _Request(method, {"q": "ladder"}, {"Origin": origin, "Access-Control-Request-Method": "GET"})
        request.remote_addr = self.address(forwarded)
        self._names["sxng_request"] = request
        return self._view()

    def before_request(self, path, forwarded):
        """The status filter_request answers with, or None when it lets go."""
        request = types.SimpleNamespace(path=path, args={}, headers={}, remote_addr=self.address(forwarded))
        got = self.limiter.filter_request(request)
        return got if got is None else got[1]


@pytest.fixture
def edge(monkeypatch, tmp_path, index):
    (tmp_path / "limiter.toml").write_text(LIMITER_TOML)
    windows = _Windows()
    log = logging.getLogger("searx-under-test")

    def module(name, **names):
        mod = types.ModuleType(name)
        for key, val in names.items():
            setattr(mod, key, val)
        monkeypatch.setitem(sys.modules, name, mod)
        return mod

    module("flask", Flask=object, Request=object, make_response=lambda reply: reply)
    module("werkzeug", Response=object)
    # The classes of valkey-py 6.1.1 that a count can raise, with their bases.
    error = type("ValkeyError", (Exception,), {})
    names = ("ConnectionError", "TimeoutError", "ResponseError")
    raised = {name: type(name, (error,), {}) for name in names}
    # The LOADING reply.
    raised["BusyLoadingError"] = type("BusyLoadingError", (raised["ConnectionError"],), {})
    module("valkey", exceptions=types.SimpleNamespace(**raised))
    # ip_limit reads the length of its pause from the process's settings.
    monkeypatch.delenv("XOXD_VALKEY_RETRY_PAUSE", raising=False)
    runtime.reset()
    module("werkzeug.http", parse_list_header=lambda text: [part.strip() for part in text.split(",")])
    valkeydb = module("searx.valkeydb")
    compat = module("searx.compat", LIMITER_CFG_DEPRECATED={}, limiter_fix_cfg=lambda cfg, path: None)
    loader = module("searx.settings_loader", get_user_cfg_folder=lambda: tmp_path)
    searx = module("searx", logger=log, valkeydb=valkeydb, compat=compat, settings_loader=loader)
    searx.__path__ = [str(SEARX)]
    module("searx.extended_types", SXNG_Request=object, sxng_request=None)
    module("searx.valkeylib", incr_sliding_window=windows.incr, drop_counter=None, secret_hash=None)
    package = module("searx.botdetection", dump_request=lambda request: "")
    package.__path__ = [str(SEARX / "botdetection")]
    shared = module("searx.botdetection.valkeydb", get_valkey_client=lambda: windows)
    package.valkeydb = shared
    for name in HEADER_CHECKS:
        stub = module(f"searx.botdetection.{name}", filter_request=lambda network, request, cfg: None)
        stub.__name__ = name
        setattr(package, name, stub)
    for name in ("_helpers", "config", "ip_lists", "link_token", "ip_limit", "trusted_proxies"):
        setattr(package, name, importlib.import_module(f"searx.botdetection.{name}"))
    package.get_network = package._helpers.get_network
    limiter = importlib.import_module("searx.limiter")
    package.config.set_global_cfg(limiter.get_cfg())
    # The deploy sets server.limiter to false: no before_request hook is there.
    assert not limiter.is_installed()
    yield _Edge(limiter, package.ip_limit, package.trusted_proxies.ProxyFix, windows, index)
    runtime.reset()
    for name in [n for n in sys.modules if n == "searx" or n.startswith("searx.")]:
        del sys.modules[name]


ONE, TWO = "203.0.113.7", "203.0.113.8"


def test_typing_at_one_request_per_pause_is_never_refused(edge):
    for _ in range(100):
        got = edge.widget(ONE)
        assert got["status"] == 200
        assert [r["url"] for r in json.loads(got["body"])["results"]] == [O + "/tools/ladder/"]
        edge.windows.now += 0.26


def test_over_the_burst_is_429_with_the_headers_of_a_200(edge):
    good = [edge.widget(ONE) for _ in range(40)]
    assert {g["status"] for g in good} == {200}
    refused = edge.widget(ONE)
    assert refused["status"] == 429 and refused["mimetype"] == "application/json"
    assert json.loads(refused["body"]) == {"error": "too many requests"}
    headers = dict(refused["headers"])
    assert headers.pop("Retry-After") == "60"
    assert headers == good[0]["headers"]
    assert headers["Access-Control-Allow-Origin"] == CLUB and headers["Vary"] == "Origin"
    assert headers["Cache-Control"] == "no-store"
    # Another origin gets the 429 and, as on a 200, no allow header.
    other = edge.widget(ONE, origin="https://example.org")
    assert other["status"] == 429 and "Access-Control-Allow-Origin" not in other["headers"]
    # A pause as long as the window opens it again.
    edge.windows.now += 10.1
    assert edge.widget(ONE)["status"] == 200


def test_a_flood_stays_refused_while_it_lasts(edge):
    passed = 0
    for _ in range(3000):
        passed += edge.widget(ONE)["status"] == 200
        edge.windows.now += 0.1
    assert passed == 40


def test_over_600_in_ten_minutes_is_429(edge):
    got = []
    for _ in range(601):
        got.append(edge.widget(ONE)["status"])
        edge.windows.now += 0.9
    assert got == [200] * 600 + [429]


def test_two_addresses_do_not_share_a_bucket(edge):
    for _ in range(41):
        last = edge.widget(ONE)
    assert last["status"] == 429
    assert edge.widget(TWO)["status"] == 200


def test_the_address_is_the_one_the_limiter_trusts(edge):
    # The first address from the right that is no trusted proxy. What a visitor
    # writes to its left is not read, and a peer that is no proxy is the client.
    assert edge.address(ONE) == edge.address(f"{ONE}, 10.42.0.9") == edge.address(f"{TWO}, {ONE}") == ONE
    assert edge.address(TWO, peer=ONE) == ONE
    for i in range(41):
        last = edge.widget(f"198.51.100.{i}, {ONE}")
    assert last["status"] == 429 and edge.widget("198.51.100.1")["status"] == 200
    # One IPv6 network of 48 bits is one client, as for /search.
    for i in range(41):
        last = edge.widget(f"2001:db8:1:{i:x}::5")
    assert last["status"] == 429 and edge.widget("2001:db8:2::5")["status"] == 200
    # The pass list is not counted.
    assert {edge.widget("100::")["status"] for _ in range(60)} == {200}


def test_a_preflight_is_not_counted(edge):
    for _ in range(60):
        assert edge.widget(ONE, method="OPTIONS")["status"] == 204
    assert edge.windows.hits == {}


def test_the_search_rules_do_not_change(edge):
    limit = edge.ip_limit
    assert (limit.BURST_WINDOW, limit.BURST_MAX, limit.LONG_WINDOW, limit.LONG_MAX) == (20, 15, 600, 150)
    # A full widget bucket takes nothing from /search, and the other way round.
    for _ in range(41):
        edge.widget(ONE)
    assert [edge.before_request("/search", ONE) for _ in range(16)] == [None] * 15 + [429]
    assert edge.widget(TWO)["status"] == 200
    for _ in range(16):
        edge.before_request("/search", TWO)
    assert edge.widget(TWO)["status"] == 200
    # With the limiter on, its hook counts /search alone, so a widget request
    # is counted once, by the route.
    before = {name: len(hits) for name, hits in edge.windows.hits.items()}
    assert edge.before_request(widget.SEARCH_PATH, TWO) is None
    assert {name: len(hits) for name, hits in edge.windows.hits.items()} == before
    assert {re.sub(r"[\d.]+/32$", "", name) for name in before} == {
        "ip_limit.BURST_WINDOW",
        "ip_limit.LONG_WINDOW",
        "ip_limit.WIDGET_BURST_WINDOW",
        "ip_limit.WIDGET_LONG_WINDOW",
    }


def _said(caplog):
    return [r.getMessage() for r in caplog.records if "widget" in r.getMessage()]


def _counted(edge, monkeypatch):
    """The names widget_allowed and /search ask Valkey to count, with
    ip_limit's clock on the test's."""
    asked = []
    real = edge.ip_limit.incr_sliding_window
    monkeypatch.setattr(edge.ip_limit, "incr_sliding_window", lambda *a: asked.append(a[1]) or real(*a))
    monkeypatch.setattr(edge.ip_limit, "time", types.SimpleNamespace(monotonic=lambda: edge.windows.now))
    return asked


def test_without_valkey_or_with_a_failing_one_the_widget_answers(edge, monkeypatch, caplog):
    edge.windows.broken = ConnectionError("valkey down at 10.0.0.1")
    with caplog.at_level(logging.DEBUG):
        assert {edge.widget(ONE)["status"] for _ in range(60)} == {200}
    assert _said(caplog) == ["widget rate limit off for 5 seconds, requests are allowed: ConnectionError"]
    edge.windows.broken = None
    monkeypatch.setattr(edge.ip_limit.valkeydb, "get_valkey_client", lambda: None)
    assert {edge.widget(ONE)["status"] for _ in range(60)} == {200}
    assert edge.windows.hits == {}


@pytest.mark.parametrize("setting, pause", [(None, 5), ("12", 12)])
def test_a_count_that_hangs_is_not_asked_again_during_the_retry_pause(edge, monkeypatch, caplog, setting, pause):
    # The ping answers and the count times out: one request in each pause waits.
    asked = _counted(edge, monkeypatch)
    if setting:
        monkeypatch.setenv("XOXD_VALKEY_RETRY_PAUSE", setting)
        runtime.reset()
    edge.windows.broken = TimeoutError("timed out")
    assert {edge.widget(ONE)["status"] for _ in range(60)} == {200}
    assert len(asked) == 1
    assert _said(caplog) == [f"widget rate limit off for {pause} seconds, requests are allowed: TimeoutError"]
    # The pause is the widget's own: /search asks for its count as before.
    edge.windows.broken = None
    assert [edge.before_request("/search", ONE) for _ in range(16)] == [None] * 15 + [429]
    # The widget's count is back once the pause ends, with the same limit.
    edge.windows.now += pause - 0.1
    asked.clear()
    assert edge.widget(ONE)["status"] == 200 and asked == []
    edge.windows.now += 0.1
    assert [edge.widget(ONE)["status"] for _ in range(41)] == [200] * 40 + [429]


def test_only_a_timeout_or_a_lost_connection_starts_the_pause(edge, monkeypatch, caplog):
    asked = _counted(edge, monkeypatch)
    valkey = sys.modules["valkey"].exceptions
    silent = (valkey.TimeoutError, valkey.ConnectionError, valkey.BusyLoadingError, TimeoutError, ConnectionResetError)
    for error in silent:
        asked.clear()
        edge.windows.broken = error("no answer")
        assert {edge.widget(ONE)["status"] for _ in range(5)} == {200}
        assert len(asked) == 1, error
        edge.windows.now += 5
    # Any other error reply: allowed, and asked again each time.
    asked.clear()
    caplog.clear()
    edge.windows.broken = valkey.ResponseError(f"WRONGTYPE for {ONE}")
    assert {edge.widget(ONE)["status"] for _ in range(5)} == {200}
    assert len(asked) == 5
    assert _said(caplog) == ["widget count failed, the request is allowed: ResponseError"]
    # The first count that works holds the limit again, with no pause between.
    edge.windows.broken = None
    assert [edge.widget(ONE)["status"] for _ in range(41)] == [200] * 40 + [429]


def test_each_pause_logs_one_line_with_no_address_and_no_query(edge, monkeypatch, caplog):
    _counted(edge, monkeypatch)
    edge.windows.broken = TimeoutError(f"timed out on ladder for {ONE}")
    line = "widget rate limit off for 5 seconds, requests are allowed: TimeoutError"
    for pauses in (1, 2, 3):
        for _ in range(10):
            edge.widget(ONE)
        assert _said(caplog) == [line] * pauses
        edge.windows.now += 5
    assert ONE not in caplog.text and "ladder" not in caplog.text


def test_a_retry_pause_of_0_asks_each_time_and_logs_one_line_for_each_class(edge, monkeypatch, caplog):
    asked = _counted(edge, monkeypatch)
    monkeypatch.setenv("XOXD_VALKEY_RETRY_PAUSE", "0")
    runtime.reset()
    for error in (TimeoutError, ConnectionError, TimeoutError):
        edge.windows.broken = error("no answer")
        assert {edge.widget(ONE)["status"] for _ in range(5)} == {200}
    assert len(asked) == 15
    line = "widget count failed, the request is allowed: "
    assert _said(caplog) == [line + "TimeoutError", line + "ConnectionError"]


def test_requests_that_wait_together_start_one_pause(edge, monkeypatch, caplog):
    # Four requests are inside the count when it times out for each of them.
    _counted(edge, monkeypatch)
    together = threading.Barrier(4)

    def hang(*args):
        together.wait(20)
        raise TimeoutError("timed out")

    monkeypatch.setattr(edge.ip_limit, "incr_sliding_window", hang)
    network = edge.limiter.get_network(edge.limiter.ip_address(ONE), edge.limiter.get_cfg())
    got = []
    threads = [threading.Thread(target=lambda: got.append(edge.ip_limit.widget_allowed(network))) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert got == [True] * 4 and len(_said(caplog)) == 1


def test_agents_md_states_the_limit(edge):
    limit, section = edge.ip_limit, " ".join(AGENTS[AGENTS.index("### Site search widget") :].split())
    assert f"{limit.WIDGET_BURST_MAX} requests in {limit.WIDGET_BURST_WINDOW} seconds" in section
    assert f"{limit.WIDGET_LONG_MAX} in {limit.WIDGET_LONG_WINDOW // 60} minutes" in section
