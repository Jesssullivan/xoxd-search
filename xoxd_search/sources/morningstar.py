# SPDX-License-Identifier: AGPL-3.0-or-later
"""Maine Morning Star: headline, short excerpt and link. The feed is the one of
its Maine stories, without those of its sister sites."""

from __future__ import annotations

import datetime as dt

from . import Doc, Get, Source, rss

SKIP = frozenset({"commentary"})


def read(src: Source, get: Get, now: dt.datetime) -> list[Doc]:
    return rss.news(src, get, now, SKIP)
