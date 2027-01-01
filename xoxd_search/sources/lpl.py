# SPDX-License-Identifier: AGPL-3.0-or-later
"""Lewiston Public Library events, from the public JSON API of its site."""

from __future__ import annotations

import datetime as dt
import json
from urllib.parse import urlsplit

from . import Doc, Get, Source, SourceError, some_usable, text, when

_TAG = "event-tag-"


def _clock(value: object) -> dt.timedelta | None:
    """``15:30`` as time since midnight."""
    try:
        at = dt.datetime.strptime(str(value), "%H:%M")
    except ValueError:
        return None
    return dt.timedelta(hours=at.hour, minutes=at.minute)


def _days(value: object) -> list[dt.datetime]:
    out = []
    for day in value if isinstance(value, list) else []:
        try:
            out.append(dt.datetime.strptime(str(day), "%Y-%m-%d"))
        except ValueError:
            continue
    return out


def read(src: Source, get: Get, now: dt.datetime) -> list[Doc]:
    """One Doc for each day of an event. ingest keeps the next one. The feed
    gives the last changed events first, and one page holds all that are still
    to come. Old ones make up the rest of it."""
    host = urlsplit(src.url).netloc
    try:
        rows = json.loads(get(src.url))
        if not isinstance(rows, list):
            raise TypeError
    except (ValueError, TypeError) as exc:
        raise SourceError("not an events reply") from exc
    docs: list[Doc] = []
    for row in rows:
        try:
            title = text.plain(row["title"]["rendered"])
            link = text.link_on(row["link"], host)
            about, meta = row["content"]["rendered"], row["meta"]
            days = _days(meta["_Event Date"])
            first, last = _clock(meta.get("_Event Time")), _clock(meta.get("_EventEndTime"))
            room = text.plain(meta.get("_event_location"))
            tags = [c.removeprefix(_TAG).replace("-", " ") for c in row.get("class_list", ()) if c.startswith(_TAG)]
        except (KeyError, TypeError, AttributeError):
            continue
        if not title or not link:
            continue
        for day in days:
            start = when.to_utc(day + (first or dt.timedelta()))
            end = when.to_utc(day + last) if first is not None and last is not None and last > first else None
            docs.append(
                Doc(
                    kind="notice" if text.is_closure(title) else "event",
                    title=title,
                    url=link,
                    text=text.cut(text.about(about), 300),
                    match_terms=" ".join(tags),
                    place=f"{room}, {src.area}" if room else src.area,
                    starts_at=start,
                    ends_at=end,
                    expires_at=end or when.day_end(start),
                )
            )
    some_usable(len(rows), len(docs))
    return docs
