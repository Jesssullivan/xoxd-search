# SPDX-License-Identifier: AGPL-3.0-or-later
"""The site search widget for the Great Falls Tool Bus pages (TIN-8889).

Jess asked for tool search on the club's site through "Public tool pages",
"perhraps even a dedicated local widget" (Linear TIN-8889, ``45f91eba``).
A club page embeds the widget with the two lines :func:`embed_lines` gives:

- The stylesheet, ``STYLE_PATH``.
- A plain form that posts ``q`` and ``engines=gftb`` to ``/search``, with the
  script ``SCRIPT_PATH`` inside it. With scripts off the form posts to the
  search page, which asks the ``gftb`` engine alone.

With scripts on, the script asks ``SEARCH_PATH`` and lists the answers under
the form. That reply holds the club's public pages (the ``gftb`` index) and
the tools and notices of its public feeds (``toolbus.py``), each tool linked
to its page on the members site. It sets no cookie, logs no query and stores nothing:
``Cache-Control: no-store``. The script sends no cookie and no referrer, and
asks nothing but the origin of the form's own ``action``.

``SEARCH_PATH`` carries CORS headers for one origin only, the setting
``XOXD_GFTB_WIDGET_ORIGIN`` (``config.GFTB_WIDGET_ORIGIN`` by default). The
reply echoes that exact origin and ``Vary: Origin``. Any other origin, the
members host included, gets no ``Access-Control-Allow-Origin``. No reply
allows credentials.

An address over the route's limit (``searx.limiter.widget_allowed``) gets
:func:`refused_reply`: 429 with the headers of a 200, so the page's script can
read the status.

It imports nothing from ``searx``. The routes in ``searx/webapp.py`` call it.
"""

from __future__ import annotations

import html
import json
import string
import typing as t
from pathlib import Path

from . import gftb, local, toolbus

SITE = "https://search.xoxd.ai"
ENGINE = "gftb"
SCRIPT_NAME = "gftb.js"
STYLE_NAME = "gftb.css"
SCRIPT_PATH = "/widget/" + SCRIPT_NAME
STYLE_PATH = "/widget/" + STYLE_NAME
SEARCH_PATH = "/widget/gftb/search"
FILES_DIR = Path(__file__).with_name("widget")

# The dedicated element, <xoxd-gftb-search>: one script that draws its own
# box in a shadow root, and a demo page with the embed lines. The two files
# above stay as they are for the pages that already embed them.
ELEMENT_TAG = "xoxd-gftb-search"
ELEMENT_SCRIPT_NAME = "gftb-search.js"
ELEMENT_SCRIPT_PATH = "/widget/" + ELEMENT_SCRIPT_NAME
DEMO_STYLE_NAME = "gftb-demo.css"
DEMO_FILE = "gftb-demo.html"

# PLACEHOLDER, pending Jess's wording (TIN-8889, comment 835a507b): the public
# path of the demo page. The route in searx/webapp.py reads it here.
DEMO_PATH = "/widget/gftb/demo"

# The visible label of the search box, which also names the form for screen
# readers. Jess's final label (TIN-8889, comment b88082de). The embed lines and
# the demo page carry it, and the element reads it from there. AGENTS.md shows
# the embed lines, so a new label goes there too.
ELEMENT_LABEL = "Search the Tool Bus site"

# PLACEHOLDER, pending Jess's wording (TIN-8889, comment 835a507b): the words of
# the demo page. The element's own words, such as "Searching…", are the WORDS
# block of widget/gftb-search.js.
DEMO_WORDS = {
    "title": "Site search element for the Great Falls Tool Bus",
    "scope": (
        "This box searches the tools to borrow and the notices of the Great Falls Tool Bus, "
        "and the public pages of greatfallstoolbus.org. A tool opens on the members site."
    ),
    "keys": (
        "Type two letters or more. The list shows at most five results. Escape clears it. "
        "The arrow keys move between results."
    ),
    "embed_title": "Put it on a page",
    "embed": (
        "Paste these two lines where the box goes. The element draws its own box and keeps its styles to itself. "
        "Without scripts the plain form posts to the search page."
    ),
    "origin": (
        "Only pages on greatfallstoolbus.org may read the answers. "
        "On any other site the element says search is not available and offers the search page."
    ),
    "colours": "The colours are custom properties a page may set on the element:",
}

# The files a page loads. A page may cache them for an hour. Any origin may
# load them: Cross-Origin-Resource-Policy lets a page that sets
# Cross-Origin-Embedder-Policy include them too.
ASSETS = {
    SCRIPT_NAME: ("gftb-widget.js", "text/javascript"),
    STYLE_NAME: ("gftb-widget.css", "text/css"),
    ELEMENT_SCRIPT_NAME: ("gftb-search.js", "text/javascript"),
    DEMO_STYLE_NAME: ("gftb-demo.css", "text/css"),
}
ASSET_HEADERS = {
    "Cache-Control": "public, max-age=3600",
    "Cross-Origin-Resource-Policy": "cross-origin",
}

# The demo page: its own script and stylesheet only, no inline script or
# style, no frame, no other host. It may be cached for five minutes.
PAGE_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "img-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
)
PAGE_HEADERS = {
    "Cache-Control": "public, max-age=300",
    "Content-Security-Policy": PAGE_CSP,
    "Cross-Origin-Opener-Policy": "same-origin",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}

# Characters of the query the reply reads. The form says the same.
MAX_QUERY_CHARS = 200
MAX_RESULTS = gftb.MAX_RESULTS
# Seconds a refused address is told to wait, as /suggest says.
RETRY_AFTER = 60


def embed_lines(site: str = SITE) -> tuple[str, str]:
    """The two lines a page needs: the stylesheet in its head, and the form
    where the search box goes."""
    style = f'<link rel="stylesheet" href="{site}{STYLE_PATH}">'
    form = (
        f'<form class="xoxd-gftb" action="{site}/search" method="post" role="search"'
        ' aria-label="Search the Great Falls Tool Bus site">'
        '<label for="xoxd-gftb-q">Search tools and pages</label>'
        f'<input id="xoxd-gftb-q" name="q" type="search" required maxlength="{MAX_QUERY_CHARS}" autocomplete="off">'
        f'<input type="hidden" name="engines" value="{ENGINE}">'
        '<button type="submit">Search</button>'
        f'<script src="{site}{SCRIPT_PATH}" defer></script></form>'
    )
    return style, form


def element_lines(site: str = SITE, limit: int = 5) -> tuple[str, str]:
    """The two lines a page needs for the element: the element around the
    plain form, where the box goes, and the script. With scripts off the form
    posts ``q`` and ``engines=gftb`` to ``/search``, as the form of
    :func:`embed_lines` does."""
    label = html.escape(ELEMENT_LABEL)
    element = (
        f'<{ELEMENT_TAG} limit="{limit}"><form action="{site}/search" method="post" role="search"'
        f' aria-label="{label}">'
        f'<label for="xoxd-gftb-q">{label}</label>'
        f'<input id="xoxd-gftb-q" name="q" type="search" required maxlength="{MAX_QUERY_CHARS}" autocomplete="off">'
        f'<input type="hidden" name="engines" value="{ENGINE}">'
        f'<button type="submit">Search</button></form></{ELEMENT_TAG}>'
    )
    script = f'<script src="{site}{ELEMENT_SCRIPT_PATH}" defer></script>'
    return element, script


def demo_page(site: str = SITE) -> tuple[bytes, str, dict[str, str]]:
    """The body, content type and headers of ``DEMO_PATH``. The page runs the
    element against this host and shows the embed lines for ``site``."""
    element, script = element_lines("")
    parts = {name: html.escape(words, quote=False) for name, words in DEMO_WORDS.items()}
    parts["element"] = element
    parts["script"] = script
    parts["lines"] = html.escape("\n".join(element_lines(site)), quote=False)
    text = string.Template((FILES_DIR / DEMO_FILE).read_text(encoding="utf-8")).substitute(parts)
    return text.encode("utf-8"), "text/html", dict(PAGE_HEADERS)


def asset(name: str) -> tuple[bytes, str, dict[str, str]] | None:
    """The body, content type and headers of ``/widget/<name>``, or None for
    a 404. Only the names in ``ASSETS`` exist."""
    entry = ASSETS.get(name)
    if entry is None:
        return None
    filename, mimetype = entry
    return (FILES_DIR / filename).read_bytes(), mimetype, dict(ASSET_HEADERS)


def cors_headers(request_origin: str, allowed: str) -> dict[str, str]:
    """``Vary: Origin`` always. ``Access-Control-Allow-Origin`` only when the
    request's ``Origin`` equals ``allowed`` byte for byte. Never credentials."""
    headers = {"Vary": "Origin"}
    if allowed and request_origin == allowed:
        headers["Access-Control-Allow-Origin"] = allowed
    return headers


def preflight(request_origin: str, request_method: str, allowed: str) -> tuple[int, dict[str, str]]:
    """The answer to ``OPTIONS SEARCH_PATH``. The script sends a simple GET,
    which needs no preflight. A GET from the allowed origin passes with 204,
    anything else gets 403 with no allow header."""
    headers = cors_headers(request_origin, allowed)
    if "Access-Control-Allow-Origin" not in headers or request_method != "GET":
        headers.pop("Access-Control-Allow-Origin", None)
        return 403, headers
    headers["Access-Control-Allow-Methods"] = "GET"
    headers["Access-Control-Max-Age"] = "600"
    return 204, headers


def reply_headers(request_origin: str, allowed: str) -> dict[str, str]:
    """The headers of every GET reply of ``SEARCH_PATH``: 200, 400 and 429."""
    headers = cors_headers(request_origin, allowed)
    headers["Cache-Control"] = "no-store"
    headers["X-Content-Type-Options"] = "nosniff"
    return headers


def refused_reply(request_origin: str, allowed: str) -> tuple[int, bytes, dict[str, str]]:
    """Status, JSON body and headers for an address over the limit. The
    element shows its "not available" words and the older widget posts its
    plain form, as for any status but 200."""
    headers = reply_headers(request_origin, allowed)
    headers["Retry-After"] = str(RETRY_AFTER)
    return 429, _json({"error": "too many requests"}), headers


def search_reply(
    query: str,
    request_origin: str,
    allowed: str,
    index: gftb.Index | None,
    feeds: toolbus.Feeds | None = None,
) -> tuple[int, bytes, dict[str, str]]:
    """Status, JSON body and headers of ``GET SEARCH_PATH?q=<query>``.

    The body is ``{"query", "ready", "results"}``. ``results`` holds
    at most ``MAX_RESULTS`` pages of ``index`` and tools and notices of
    ``feeds``, by default this process's copy. Each is ``{"url", "title",
    "content", "kind"}``, and only URLs the host rules accept. ``kind`` is
    ``page``, ``tool``, ``notice`` or ``event``. ``ready`` is false before the
    first crawl of the pages ends. An empty query is 400."""
    headers = reply_headers(request_origin, allowed)
    text = " ".join((query or "").split())[:MAX_QUERY_CHARS]
    if not text:
        return 400, _json({"error": "no query"}), headers
    found = local.club_items(text, MAX_RESULTS, index, toolbus.FEEDS.current if feeds is None else feeds)
    body = {
        "query": text,
        "ready": index is not None,
        "results": [{"url": r.url, "title": r.title, "content": r.snippet, "kind": r.kind} for r in found],
    }
    return 200, _json(body), headers


def _json(doc: t.Any) -> bytes:
    return json.dumps(doc, ensure_ascii=False).encode("utf-8")
