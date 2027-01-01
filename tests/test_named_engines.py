# SPDX-License-Identifier: AGPL-3.0-or-later
"""A search that names its engines goes out as typed and its page keeps them (TIN-8889)."""

from __future__ import annotations

import html.parser
import re
from pathlib import Path

import jinja2
import pytest

from xoxd_search import local_block, named_engines

SEARX = Path(__file__).absolute().parents[1] / "third_party/searxng/searx"
SIMPLE = SEARX / "templates/simple"
WEBAPP = (SEARX / "webapp.py").read_text()
KNOWN = {"gftb": 1, "wikipedia": 1}


@pytest.mark.parametrize(
    "value, asked, named",
    [
        ("gftb", True, "gftb"),
        (" gftb , wikipedia,gftb", True, "gftb,wikipedia"),
        ("gftb,nothere", True, "gftb"),
        ("nothere", True, ""),
        ("", False, ""),
        (" , ", False, ""),
        (None, False, ""),
    ],
)
def test_the_field_is_read(value, asked, named):
    form = {"q": "events"} if value is None else {"q": "events", "engines": value}
    assert named_engines.asked(form) is asked
    assert named_engines.named(form, KNOWN) == named


@pytest.mark.parametrize("query", ["events", "jobs", "news", "library hours", "recycling", "tool library", "LA events"])
def test_a_site_search_goes_out_as_typed(query):
    form = {"q": query, "engines": "gftb"}
    got = local_block.for_search(query, "en", ["general"], named_engines.asked(form), None)
    assert got.web_query == query and got.reading is None and not got.block
    assert local_block.note(got, "en") is None
    # The same words with no engine named are read as local.
    assert local_block.for_search(query, "en", ["general"], named_engines.asked({"q": query}), None).reading


def test_the_webapp_asks_before_it_reads_a_place():
    body = WEBAPP[WEBAPP.index("def search():") : WEBAPP.index("def search_stream():")]
    call = body[body.index("xoxd_local_block.for_search(") : body.index("search_query.query = xoxd_place.web_query")]
    assert "or xoxd_named_engines.asked(sxng_request.form)" in call
    assert "xoxd_engines = xoxd_named_engines.named(sxng_request.form, engines)" in body
    assert "xoxd_engines = xoxd_engines," in body and "selected_categories = selected_categories," in body


class Forms(html.parser.HTMLParser):
    """The fields each form of a page sends, buttons with a ``form`` included."""

    def __init__(self, page):
        super().__init__()
        self.forms, self.by_id, self.links, self.at = [], {}, [], None
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            self.at = []
            self.forms.append(self.at)
            self.by_id[a.get("id")] = self.at
        elif tag in ("input", "button", "select") and a.get("name"):
            owner = self.by_id.setdefault(a["form"], []) if "form" in a else self.at
            owner.append((a["name"], a.get("value", "")))
            if "form" in a:
                self.links.append((a["form"], a["name"]))

    def handle_endtag(self, tag):
        if tag == "form":
            self.at = None


def results_page(engines, categories=(), **extra):
    env = jinja2.Environment(
        loader=jinja2.ChoiceLoader(
            [
                # The page's frame, the answers and a result are not under test.
                jinja2.DictLoader({"simple/base.html": "{% block content %}{% endblock %}"}),
                jinja2.FileSystemLoader(str(SEARX / "templates")),
            ]
        ),
        autoescape=True,
        trim_blocks=True,
        lstrip_blocks=True,
        extensions=["jinja2.ext.loopcontrols"],
    )
    env.globals["_"] = lambda text: text
    fields = dict(
        q="drill",
        method="POST",
        url_for=lambda endpoint, **_: f"/{endpoint}",
        results=[{"template": "x"}],
        get_result_template=lambda *_: "simple/messages/no_results.html",
        categories=["general", "images"],
        selected_categories=list(categories),
        search_on_category_select=True,
        xoxd_engines=engines,
        suggestions=[{"url": "drills", "title": "drills"}],
        corrections=[{"url": "drill", "title": "drill"}],
        infoboxes=[{"infobox": "Drill", "content": "", "relatedTopics": [{"name": "More", "suggestions": ["bits"]}]}],
        search_formats=["json"],
        engine_data={},
        paging=True,
        pageno=2,
        max_response_time=1.0,
        timings=[],
        xoxd_brand={},
        current_language="all",
        xoxd_nothing=named_engines.nothing("en"),
    )
    return env.get_template("simple/results.html").render(**{**fields, **extra})


def test_every_link_of_a_page_of_named_engines_keeps_them_and_adds_no_category():
    page = results_page("gftb")
    forms = Forms(page)
    tabs = forms.by_id["xoxd-tabs"]
    searches = [f for f in forms.forms if f is not tabs]
    # The box, 2 arrows, 10 pages, a suggestion, a correction, a related topic, a download.
    assert len(searches) == 17
    for fields in searches:
        assert ("engines", "gftb") in fields, fields
        assert not [n for n, _ in fields if n.startswith("category_")], fields
    url = re.search(r"<pre>(.*?)</pre>", page, re.S).group(1)
    assert "engines=gftb" in url and "categories=" not in url


def test_a_tab_leaves_the_named_engines():
    forms = Forms(results_page("gftb"))
    assert forms.links == [("xoxd-tabs", "category_general"), ("xoxd-tabs", "category_images")]
    fields = forms.by_id["xoxd-tabs"]
    assert ("q", "drill") in fields and "engines" not in dict(fields)
    # The page script collects button.category into the search form.
    assert 'class="category ' not in results_page("gftb")


def test_a_category_the_form_named_stays_beside_the_engines():
    forms = Forms(results_page("gftb", ["images"]))
    for fields in forms.forms:
        if fields is not forms.by_id["xoxd-tabs"] and ("q", "bits") not in fields:
            assert {("engines", "gftb"), ("category_images", "1")} <= set(fields)


def test_a_page_with_no_named_engine_is_as_before():
    page = results_page("", ["general"])
    forms = Forms(page)
    assert "xoxd-tabs" not in page and 'name="engines"' not in page and "engines=" not in page
    assert ("category_general", "1") in forms.forms[-1]
    assert page.count('class="category category_button') == 2


def test_a_page_of_named_engines_with_no_result_says_so_in_our_own_words():
    page = results_page("gftb", results=[], pageno=1)
    assert "Nothing here matches that. Try fewer or other words." in page and "searx.space" not in page
    assert 'role="status"' in page and re.search(r'<a href="/search">Search the whole web</a>', page)
    # Any other empty page is upstream's.
    assert "searx.space" in results_page("", results=[], pageno=1)
    assert "xoxd_nothing = xoxd_named_engines.nothing(" in WEBAPP
    for by in named_engines.NOTHING.values():
        assert list(by) == ["en", "so", "fr", "pt", "ar", "es"] and all(by.values())
    assert named_engines.nothing("ar")["dir"] == "rtl"
