# SPDX-License-Identifier: AGPL-3.0-or-later
"""Great Falls Tool Bus: the public tool cards and the public notices.

``xoxd_search/toolbus.py`` says which fields are kept and which sentences are
dropped. This module stores the same items, so a job or a neighbour can find a
tool. A tool's availability changes by the minute and is not stored: the
in-memory provider shows it.
"""

from __future__ import annotations

import datetime as dt
import json
import typing as t

from .. import toolbus
from . import Doc, Get, Source, SourceError, jobs, text, when


def _rows(body: bytes, key: str, parse: t.Callable[[t.Any], t.Any]) -> list[t.Any]:
    try:
        rows = json.loads(body)[key]
    except (ValueError, KeyError, TypeError) as exc:
        raise SourceError(f"not a {key} feed") from exc
    if not isinstance(rows, list):
        raise SourceError(f"not a {key} feed")
    found = [item for item in map(parse, rows) if item is not None]
    if rows and not found:
        raise SourceError(f"no usable row in the {key} feed")
    return found


def read_tools(src: Source, get: Get, now: dt.datetime) -> list[Doc]:
    return [
        Doc(
            kind="tool",
            title=tool.name,
            url=tool.url,
            text=text.cut(text.scrub(tool.description), 600),
            match_terms=" ".join(filter(None, (jobs.terms(tool.name), tool.use, tool.category))),
            place=src.area,
            expires_at=now + src.keep,
        )
        for tool in _rows(get(src.url), "tools", toolbus.parse_tool)
    ]


def read_notices(src: Source, get: Get, now: dt.datetime) -> list[Doc]:
    docs = []
    for notice in _rows(get(src.url), "notices", toolbus.parse_notice):
        start, end = notice.starts_at, notice.ends_at
        if start and end and end <= start:
            end = None
        day = when.to_utc(dt.datetime.combine(notice.day, dt.time()))
        docs.append(
            Doc(
                kind="event" if start else "notice",
                title=notice.title,
                url=notice.url,
                text=text.cut(text.scrub(notice.body), 300),
                place=notice.place or src.area,
                starts_at=start,
                ends_at=end,
                expires_at=end or when.day_end(start or day),
            )
        )
    return docs
