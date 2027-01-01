# SPDX-License-Identifier: AGPL-3.0-or-later
"""The pilot banner and the feedback form (TIN-8889).

Jess, December 13 2026: a banner looking for pilot testers and feedback, and
a feedback form identical to the xoxd.ai form in fields, validation, look and
ingest. The translator link stays behind XOXD_TRANSLATOR_URL, empty by
default."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import jinja2
import markupsafe
import pytest

from xoxd_search import brand, default_engine, marks, pilot, site_meta, stage

ROOT = Path(__file__).absolute().parents[1]
SEARX = ROOT / "third_party/searxng/searx"
TEMPLATES = SEARX / "templates/simple"
THEME = ROOT / "theme"
MAPPING = (THEME / "searxng-xoxd.css").read_text()
FEEDBACK_JS = (THEME / "xoxd-feedback.js").read_text()
PILOT_JS = (THEME / "xoxd-pilot.js").read_text()
HEAD = (TEMPLATES / "head_extra.html").read_text()
WEBAPP = (SEARX / "webapp.py").read_text()
COPY = json.loads((ROOT / "tests/fixtures/pilot-copy.json").read_text())

ENV = jinja2.Environment(
    loader=jinja2.FileSystemLoader(str(SEARX / "templates")),
    autoescape=jinja2.select_autoescape(["html", "xml"]),
    trim_blocks=True,
    lstrip_blocks=True,
    extensions=["jinja2.ext.loopcontrols"],
)


class Prefs:
    def get_value(self, key):
        return {"simple_style": "auto", "center_alignment": False}.get(key)


def url_for(endpoint, **kw):
    if endpoint == "static":
        return "/static/" + kw["filename"]
    return {"xoxd_feedback": "/feedback", "xoxd_pilot_close": "/pilot/close"}.get(endpoint, "/" + endpoint + "/" + kw.get("pagename", ""))


def render(template_name, endpoint, locale="en", cookies=None, env=None, **extra):
    """One page through the real templates, with what webapp.render() passes."""
    env = env if env is not None else {}
    ctx = dict(
        url_for=url_for,
        _=lambda text, **kw: text,
        get_setting=lambda key, default=None: {"brand.custom.links": {}}.get(key, default),
        preferences=Prefs(),
        endpoint=endpoint,
        errors=[],
        locale_rfc5646=locale,
        rtl=locale == "ar",
        instance_name=brand.DISPLAY_NAME,
        xoxd_brand=brand.PAGE_STRINGS,
        xoxd_marks=marks.MARKS,
        xoxd_not_affiliated=marks.NOT_AFFILIATED,
        xoxd_engine_name=default_engine.SHORT_NAME,
        xoxd_engine_links=default_engine.links(locale),
        xoxd_share=site_meta.share(endpoint, "https://search.xoxd.ai/", "https://search.xoxd.ai/", "https://search.xoxd.ai/x.png"),
        client_settings="",
        method="GET",
        current_language="auto",
        time_range="",
        safesearch="0",
        theme="simple",
        searxng_version="2026.9.2+fd29de6c55",
        searxng_git_url="https://github.com/xoxd-ai/xoxd-search",
        enable_metrics=False,
        link_token="t",
        opensearch_url="/opensearch.xml",
        request=type("Request", (), {"args": {}})(),
        donation_url="",
        body_class="",
        xoxd_links=pilot.links(locale, env),
    )
    if template_name == "index.html":
        ctx["xoxd_stage"] = stage.context(locale, ["en", "ar", "es", "fr", "pt"])
    if template_name == "index.html" or endpoint == "results":
        ctx["xoxd_pilot"] = pilot.banner(locale, cookies or {}, "/search?q=bread")
    if template_name == "feedback.html":
        ctx["xoxd_feedback"] = pilot.feedback(locale, "search", env)
    ctx.update(extra)
    return ENV.get_template("simple/" + template_name).render(**ctx)


def results_page(**kw):
    return render("results.html", "results", q="bread", results=[], answers=[], **kw)


def banner_html(html: str) -> str:
    return re.search(r'<div class="xoxd-pilot".*?</div>', html, flags=re.S).group(0)


# --- the copy ------------------------------------------------------------------


def test_every_string_is_the_drafted_copy_as_given():
    assert pilot.LANGS == COPY["languages"]
    for key, by in pilot.STRINGS.items():
        assert by == COPY["strings"][key], key
        assert sorted(by) == sorted(COPY["languages"]), key
    # The translator banner, the popout's close label and the optional mark
    # belong to the translator and a form without email.
    assert set(COPY["strings"]) - set(pilot.STRINGS) == {"banner.translator.text", "feedback.close", "feedback.email.optional"}


def test_privacy_link_words_sit_inside_the_privacy_sentence():
    for lang in pilot.LANGS:
        assert pilot.STRINGS["feedback.privacy.link"][lang] in pilot.STRINGS["feedback.privacy"][lang], lang


# --- the bounds and the payload --------------------------------------------------


def test_bounds_are_the_pinned_bytes_and_the_handler_contract():
    assert hashlib.sha256(pilot.BOUNDS_BYTES).hexdigest() == pilot.BOUNDS_SHA256
    assert pilot.BOUNDS["endpoint"] == "/api/waitlist" and pilot.BOUNDS["method"] == "POST"
    assert pilot.INGEST_ORIGIN == "https://forms.xoxd.ai"
    # xoxd.ai src/lib/services-intake.ts EMAIL_RE, character for character.
    assert pilot.EMAIL_RE == r"^[^@\s]+@[^@\s.]+(?:\.[^@\s.]+)+$"


def test_script_types_no_limit_and_reads_every_one_from_the_page():
    body = re.sub(r"/\*.*?\*/", "", FEEDBACK_JS, flags=re.S)
    for n in (2, 10, 200, 254, 500, 2000, 65536):
        assert not re.search(rf"(?<![\w.]){n}(?![\w.])", body), n
    for key in ("d.min", "d.buildMax", "d.emailMax", "d.email", "d.endpoint", "d.timeout", "d.intent"):
        assert key in body, key
    data = pilot.feedback("en")["data"]
    assert data["min"] == pilot.FIELDS["build"]["min_length"]
    assert data["buildMax"] == pilot.FIELDS["build"]["max_length"]
    assert data["emailMax"] == pilot.FIELDS["email"]["max_length"]
    assert data["timeout"] == 15_000


def test_payload_is_the_handler_body_with_fixed_organization_and_scale():
    body = pilot.payload({"tool": "search", "message": "  The results were slow today.  ", "email": "a@b.org", "website": ""})
    assert body == {
        "organization": "search.xoxd.ai",
        "build": "Search (search.xoxd.ai): The results were slow today.",
        "scale": 1,
        "email": "a@b.org",
        "code_access": False,
        "website": "",
        "intent": "services",
    }
    f = pilot.FIELDS
    assert f["organization"]["min_length"] <= len(body["organization"]) <= f["organization"]["max_length"]
    assert f["scale"]["minimum"] <= body["scale"] <= f["scale"]["maximum"]
    assert body["intent"] in f["intent"]["values"]
    assert f["build"]["min_length"] <= len(body["build"]) <= f["build"]["max_length"]


@pytest.mark.parametrize(
    "values",
    [
        {"tool": "", "message": "long enough words", "email": "a@b.org"},
        {"tool": "translator", "message": "long enough words", "email": "a@b.org"},
        {"tool": "search", "message": "too short", "email": "a@b.org"},
        {"tool": "search", "message": "x" * 2000, "email": "a@b.org"},
        {"tool": "search", "message": "long enough words", "email": "a@b"},
        {"tool": "search", "message": "long enough words", "email": "a b@c.org"},
        {"tool": "search", "message": "long enough words", "email": "a@" + "b" * 250 + ".org"},
    ],
)
def test_payload_refuses_what_the_handler_refuses(values):
    assert pilot.payload(values, {}) is None


def test_message_limit_leaves_room_for_the_tool_label():
    heading = pilot.STRINGS["feedback.app.search"]["en"]
    room = pilot.detail_max(heading)
    assert room == pilot.FIELDS["build"]["max_length"] - len(heading) - 2
    assert pilot.payload({"tool": "search", "message": "x" * room, "email": "a@b.org"}, {}) is not None
    assert pilot.payload({"tool": "search", "message": "x" * (room + 1), "email": "a@b.org"}, {}) is None


def test_intent_takes_only_a_lane_the_bounds_list():
    assert pilot.intent({}) == "services"
    assert pilot.intent({"XOXD_FEEDBACK_INTENT": "waitlist"}) == "waitlist"
    # "feedback" counts once the bounds copy lists it, not before.
    assert pilot.intent({"XOXD_FEEDBACK_INTENT": "feedback"}) == "services"


def test_ingest_origin_defaults_to_the_xoxd_ai_handler():
    assert pilot.ingest_origin({}) == "https://forms.xoxd.ai"
    assert pilot.ingest_origin({"XOXD_FEEDBACK_ORIGIN": "http://127.0.0.1:8099/"}) == "http://127.0.0.1:8099"
    for bad in ("javascript:alert(1)", "forms.xoxd.ai", "https://x.test/path"):
        assert pilot.ingest_origin({"XOXD_FEEDBACK_ORIGIN": bad}) == "https://forms.xoxd.ai", bad


# --- the translator, behind one value --------------------------------------------


def test_translator_link_is_off_by_default():
    assert pilot.translator_url({}) == ""
    assert [t["value"] for t in pilot.tools({})] == ["search"]
    home = render("index.html", "index")
    foot = home[home.index("<footer>") : home.index("</footer>")]
    # Four since Jess, TIN-8889, January 1, 2027: "add clear footer or config notes somewhere".
    assert len(re.findall(r"<li>", foot)) == 4
    assert "translator" not in render("feedback.html", "xoxd_feedback")


def test_translator_link_shows_when_the_value_names_it():
    env = {"XOXD_TRANSLATOR_URL": "https://rooms.example.org/"}
    home = render("index.html", "index", env=env)
    foot = home[home.index("<footer>") : home.index("</footer>")]
    assert '<li><a href="https://rooms.example.org/">Live translation rooms</a></li>' in foot
    form = render("feedback.html", "xoxd_feedback", env=env)
    assert '<option value="translator">Live translation rooms</option>' in form
    for bad in ("http://rooms.example.org/", "javascript:x", "https://a.test/\"x"):
        assert pilot.translator_url({"XOXD_TRANSLATOR_URL": bad}) == "", bad


# --- the banner ------------------------------------------------------------------


def test_banner_shows_on_the_home_and_result_pages_only():
    for html in (render("index.html", "index"), results_page()):
        b = banner_html(html)
        assert pilot.STRINGS["banner.search.text"]["en"] in b
        assert '<a href="/feedback">Give feedback</a>' in b
        assert 'aria-label="Close pilot notice">Close</button>' in b
        assert '<form method="post" action="/pilot/close">' in b
        assert "/static/xoxd/xoxd-pilot.js" in html
    about = render("info.html", "info", all_pages=[], active_page=type("P", (), {"title": "about", "html": ""}), active_pagename="about", pagename="about")
    assert "xoxd-pilot" not in about and '<a href="/feedback">Give feedback</a>' in about


def test_banner_sits_in_the_results_column_and_under_the_home_box():
    res = results_page()
    assert res.index('<div id="urls"') < res.index('class="xoxd-pilot"')
    home = render("index.html", "index")
    assert home.index('class="xoxd-engine-link"') < home.index('class="xoxd-pilot"') < home.index("xoxd-photo-credit")


def test_closed_banner_renders_nothing_and_loads_no_script():
    for html in (render("index.html", "index", cookies={"xoxd_pilot": "closed"}), results_page(cookies={"xoxd_pilot": "closed"})):
        assert "xoxd-pilot" not in html


def test_banner_follows_the_page_language_and_direction():
    ar = banner_html(render("index.html", "index", locale="ar"))
    assert 'lang="ar" dir="rtl"' in ar and pilot.STRINGS["banner.link"]["ar"] in ar
    de = banner_html(render("index.html", "index", locale="de"))
    assert 'lang="en" dir="ltr"' in de


def test_banner_is_under_two_kilobytes_with_its_rules_and_script():
    css = MAPPING[MAPPING.index("/* --- the pilot banner") : MAPPING.index("/* --- the feedback form")]
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    css = re.sub(r"\s+", " ", css)
    for lang in pilot.LANGS:
        markup = banner_html(render("results.html", "results", locale=lang, q="bread", results=[], answers=[]))
        total = len(markup.encode()) + len(css.encode()) + len(PILOT_JS.encode())
        assert total < 2048, (lang, total)


def test_no_script_blocks_the_page():
    for src in re.findall(r"<script[^>]*src=[^>]*>", HEAD):
        assert " defer " in src or src.startswith("<script defer"), src


def test_close_cookie_and_the_way_back():
    assert pilot.closed({"xoxd_pilot": "closed"}) and not pilot.closed({})
    assert "xoxd_pilot=closed; Max-Age=31536000; Path=/; SameSite=Lax" in PILOT_JS
    assert pilot.COOKIE_MAX_AGE == 31536000
    assert pilot.safe_next("/search?q=bread") == "/search?q=bread"
    for bad in ("https://evil.test/", "//evil.test/", "/\\evil.test", "", "/a\r\nSet-Cookie: x"):
        assert pilot.safe_next(bad) == "/", bad
    assert "@app.route('/pilot/close', methods=['POST'])" in WEBAPP
    assert "@app.route('/feedback', methods=['GET'])" in WEBAPP


# --- the form --------------------------------------------------------------------


@pytest.mark.parametrize("lang", ["en", "fr", "pt", "ar", "es"])
def test_form_renders_its_three_fields_in_each_language(lang):
    html = render("feedback.html", "xoxd_feedback", locale=lang)
    w = pilot.STRINGS
    for key in ("feedback.title", "feedback.intro", "feedback.app.label", "feedback.message.label", "feedback.email.label", "feedback.send"):
        assert markupsafe.escape(w[key][lang]) in html, key
    assert '<form class="services-intake" id="fb-form" method="post" action="https://forms.xoxd.ai/api/waitlist" novalidate>' in html
    assert 'type="email" dir="ltr" autocomplete="email" maxlength="254"' in html
    assert 'challengeurl="https://forms.xoxd.ai/api/challenge" name="altcha"' in html
    assert 'name="website" tabindex="-1"' in html and 'class="honeypot" aria-hidden="true"' in html
    assert 'role="status"' in html and 'role="alert"' in html
    privacy = "https://xoxd.ai/privacy" if lang == "en" else f"https://xoxd.ai/{lang}/privacy"
    assert f'<a href="{privacy}">{markupsafe.escape(w["feedback.privacy.link"][lang])}</a>' in html
    data = json.loads(re.search(r'id="xoxd-feedback-data">(.*?)</script>', html).group(1))
    assert data["say"]["email"] == w["feedback.invalid.email"][lang]
    assert data["headings"] == {"search": "Search (search.xoxd.ai)"}
    assert "/static/xoxd/altcha/altcha.js" in html and "/static/xoxd/xoxd-feedback.js" in html


def test_form_rules_match_the_xoxd_ai_form():
    for rule in (
        "max-width: 48rem;",
        "border: 1px solid var(--color-primary-500);",
        "border-radius: var(--radius-base);",
        "padding: 0.75rem;",
        "border-color: var(--color-error-500);",
        "cursor: wait;",
        "opacity: 0.65;",
        "font-size: 0.86rem;",
        "inset-inline-start: -10000px;",
    ):
        assert rule in MAPPING, rule


def test_script_tells_three_failures_apart_and_absorbs_the_honeypot():
    assert "'timeout'" in FEEDBACK_JS and "'unreachable'" in FEEDBACK_JS and "fail('refused')" in FEEDBACK_JS
    assert "if (v.website.trim()) return done();" in FEEDBACK_JS
    assert "aria-invalid" in FEEDBACK_JS and "aria-describedby" in FEEDBACK_JS and "first.focus()" in FEEDBACK_JS


def test_altcha_is_xoxd_ais_widget_byte_for_byte():
    # xoxd-ai/xoxd.ai 9b8e32f5 static/vendor/altcha/.
    digests = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (THEME / "altcha").iterdir()}
    assert digests == {
        "altcha.js": "ebe2673e3a103c938be5179549b9dd4bfafed04b08cbec98fd50a35ae3685161",
        "LICENSE": "0308208d9586b883af90fefe42d26836778ed63a6a1fd45d8536089c578daf6a",
    }


# --- nothing served names a ticket ------------------------------------------------


def test_served_pages_and_files_name_no_ticket():
    ticket = re.compile(r"\bTIN-\d+")
    pages = [render("index.html", "index"), results_page(), render("feedback.html", "xoxd_feedback")]
    for html in pages:
        assert not ticket.search(html)
    for path in [THEME / "xoxd-feedback.js", THEME / "xoxd-pilot.js", THEME / "altcha/altcha.js"]:
        assert not ticket.search(path.read_text()), path.name
    banner_css = MAPPING[MAPPING.index("/* --- the pilot banner") :]
    assert not ticket.search(banner_css)
