# SPDX-License-Identifier: AGPL-3.0-or-later
"""The ``engines`` field of a search form (TIN-8889).

The Tool Bus site search is ``engines=gftb``. A search that names its engines
goes out as typed, and every link on its page carries the field again, so a
next page or a suggestion stays in the same search.

SearXNG adds the engines of each category a form names to the engines it names.
The links therefore carry a category only when the visitor's form had one.
It imports nothing from ``searx``.
"""

from __future__ import annotations

import typing as t

FIELD = "engines"


def asked(form: t.Mapping[str, str]) -> bool:
    """Whether the form names an engine, known or not."""
    return bool((form.get(FIELD) or "").strip(" ,"))


def named(form: t.Mapping[str, str], known: t.Container[str]) -> str:
    """The field for the page's links: the known engines once each, or ``""``."""
    names = (name.strip() for name in (form.get(FIELD) or "").split(","))
    return ",".join(dict.fromkeys(name for name in names if name and name in known))
