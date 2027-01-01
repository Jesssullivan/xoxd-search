# SPDX-License-Identifier: AGPL-3.0-or-later
"""City of Lewiston calendar, news flash and alert feeds."""

from __future__ import annotations

import datetime as dt
import re
from urllib.parse import urlsplit

from . import Doc, Get, Source, rss, some_usable, text, when

# The feed's last minute of the day. The city's committee meetings carry it, so
# it is read as "no end time given".
NO_END = dt.timedelta(hours=23, minutes=59)
_DESCRIPTION = re.compile(r"Description:\s*(?:</strong>)?(.*)", re.S | re.I)
# The location field drops the break between the street and the city.
_GLUED = re.compile(r"(?<=[a-z0-9.])(?=(?:Lewiston|Auburn), ME)")


def read_news(src: Source, get: Get, now: dt.datetime) -> list[Doc]:
    return rss.news(src, get, now)


def read_alerts(src: Source, get: Get, now: dt.datetime) -> list[Doc]:
    """What the Alert Center shows now. An alert says in words when it ends, so
    it stays for ``src.keep`` after the feed last held it and no longer."""
    host = urlsplit(src.url).netloc
    docs = []
    rows = rss.items(get(src.url))
    for row in rows:
        title, url = text.plain(rss.first(row, "title")), text.link_on(rss.first(row, "link"), host)
        if not title or not url:
            continue
        docs.append(
            Doc(
                kind="notice",
                title=title,
                url=url,
                text=text.cut(text.plain(rss.first(row, "description")), 300),
                place=src.area,
                published_at=rss.published(row),
                expires_at=now + src.keep,
            )
        )
    some_usable(len(rows), len(docs))
    return docs


def read_calendar(src: Source, get: Get, now: dt.datetime) -> list[Doc]:
    host = urlsplit(src.url).netloc
    docs = []
    rows = rss.items(get(src.url))
    for row in rows:
        title = text.plain(rss.first(row, "title"))
        url = text.link_on(rss.first(row, "link"), host)
        days = when.dates(rss.first(row, "EventDates"))
        if not title or not url or not days:
            continue
        clocks = when.clocks(rss.first(row, "EventTimes"))
        try:
            start = when.to_utc(days[0] + (clocks[0] if clocks else dt.timedelta()))
            end = when.to_utc(days[-1] + clocks[1]) if len(clocks) > 1 and clocks[1] != NO_END else None
            over = when.day_end(when.to_utc(days[-1]))
        except OverflowError:
            continue
        if end is not None and end <= start:
            end = None
        place = re.sub(r"<br\s*/?>", ", ", rss.first(row, "Location"), flags=re.I)
        about = _DESCRIPTION.search(rss.first(row, "description"))
        docs.append(
            Doc(
                kind="event",
                title=title,
                url=url,
                text=text.cut(text.plain(about.group(1)), 300) if about else "",
                place=_GLUED.sub(", ", text.plain(place)).strip(" ,") or src.area,
                starts_at=start,
                ends_at=end,
                expires_at=end or over,
            )
        )
    some_usable(len(rows), len(docs))
    return docs
