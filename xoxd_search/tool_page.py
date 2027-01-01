# SPDX-License-Identifier: AGPL-3.0-or-later
"""The site search page for the Great Falls Tool Bus (TIN-8889).

``PATH`` is a public page on search.xoxd.ai that searches what the ``gftb``
engine does, the club's tools, notices and public pages, and says so in plain
words. It copies no club page and no tool page: each tool it finds links to
the members site, the one tool list (Jess, TIN-8889 ``7e1a79cd``, "Members
pages").

The page holds the ``<xoxd-gftb-search>`` element around a plain form. With
scripts off, or before the element's script is served, the form posts ``q``
and ``engines=gftb`` to ``/search``. With the script, the element searches
as the visitor types and reads ``/widget/gftb/search``.

It loads its own stylesheet and the element's script only, under a
Content-Security-Policy that allows no inline code and no other host. It
imports nothing from ``searx``. The routes in ``searx/webapp.py`` call it.

Search engines may list the page (Jess, TIN-8889 ``b88082de``, "Let engines
list it"). ``add_default_headers`` in ``searx/webapp.py`` leaves
``X-Robots-Tag`` off ``PATH`` alone.
"""

from __future__ import annotations

import html
import string
from pathlib import Path

from . import brand, widget

# The public path of the page, Jess's final one (TIN-8889, comment b88082de).
# The stylesheet's path follows it, and the routes in searx/webapp.py read both
# here.
PATH = "/gftb-search"

# The visible label of the search box, which also names the form for screen
# readers. Jess's final label (TIN-8889, comment b88082de). The search element
# reads it from the form.
LABEL = "Search the Tool Bus site"

# PLACEHOLDER, pending Jess's wording (TIN-8889, comment 835a507b): the words of
# the page. {link} is the link to MEMBERS_TOOLS. The name and the credit in the
# header are hers already (brand.py).
WORDS = {
    "title": "Search the Great Falls Tool Bus site",
    "description": "Search the tools, notices and public pages of the Great Falls Tool Bus.",
    "scope": (
        "This page searches the tools to borrow, the notices and the public pages of the Great Falls Tool Bus. "
        "It reads the tools and notices every few minutes and the pages about once a day."
    ),
    "tools": (
        "Each tool opens on the members site, where every tool is listed: {link}."
    ),
}

# The one tool page Jess chose (TIN-8889 7e1a79cd, "Members pages").
MEMBERS_TOOLS = "https://members.greatfallstoolbus.org/tools"

STYLE_PATH = PATH + ".css"
SCRIPT_PATH = "/widget/gftb-search.js"
FILES_DIR = Path(__file__).with_name("tool_page")
PAGE_FILE = "gftb-search.html"
STYLE_FILE = "gftb-search.css"

CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "img-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
)

# The page and its stylesheet change only with a release, so a browser or the
# edge may keep them five minutes and an hour. The page sets no cookie.
PAGE_HEADERS = {
    "Cache-Control": "public, max-age=300",
    "Content-Security-Policy": CSP,
    "Cross-Origin-Opener-Policy": "same-origin",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}
STYLE_HEADERS = {
    "Cache-Control": "public, max-age=3600",
    "X-Content-Type-Options": "nosniff",
}


def page() -> tuple[bytes, str, dict[str, str]]:
    """The body, content type and headers of ``PATH``."""
    link = f'<a href="{MEMBERS_TOOLS}">{MEMBERS_TOOLS.removeprefix("https://")}</a>'
    parts = {name: html.escape(words) for name, words in WORDS.items()}
    parts["tools"] = parts["tools"].replace("{link}", link)
    parts["label"] = html.escape(LABEL)
    parts["name"] = html.escape(brand.DISPLAY_NAME)
    parts["credit"] = html.escape(brand.CREDIT)
    # One address for engines: /gftb-search?x=1 is the same page.
    parts["canonical"] = widget.SITE + PATH
    parts["style_path"] = STYLE_PATH
    parts["script_path"] = SCRIPT_PATH
    text = string.Template((FILES_DIR / PAGE_FILE).read_text(encoding="utf-8")).substitute(parts)
    return text.encode("utf-8"), "text/html", dict(PAGE_HEADERS)


def style() -> tuple[bytes, str, dict[str, str]]:
    """The body, content type and headers of ``STYLE_PATH``."""
    return (FILES_DIR / STYLE_FILE).read_bytes(), "text/css", dict(STYLE_HEADERS)
