# SPDX-License-Identifier: AGPL-3.0-or-later
"""Maine Public news: headline, short excerpt and link."""

from __future__ import annotations

import datetime as dt

from . import Doc, Get, Source, rss


def read(src: Source, get: Get, now: dt.datetime) -> list[Doc]:
    return rss.news(src, get, now)
