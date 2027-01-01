# SPDX-License-Identifier: AGPL-3.0-or-later
"""Sun Journal news: headline, short excerpt and link."""

from __future__ import annotations

import datetime as dt

from . import Doc, Get, Source, rss

# Notices about private people. They are not local search results.
SKIP = frozenset(
    {"obituaries", "obituary", "death notices", "letters", "police log", "police logs", "court report"}
)


def read(src: Source, get: Get, now: dt.datetime) -> list[Doc]:
    return rss.news(src, get, now, SKIP)
