# SPDX-License-Identifier: AGPL-3.0-or-later
"""Lewiston Public Library events, from the public JSON API of its site."""

from __future__ import annotations

import datetime as dt
import json
import typing as t
from urllib.parse import urlsplit

from . import Doc, Get, Source, SourceError, series, some_usable, text, when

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


def _docs(src: Source, host: str, row: dict[str, t.Any], now: dt.datetime) -> list[Doc] | None:
    """The coming days of one row, or None when it cannot be used."""
    title = text.plain(row["title"]["rendered"])
    link = text.link_on(row["link"], host)
    about, meta = row["content"]["rendered"], row["meta"]
    days = _days(meta["_Event Date"])
    first, last = _clock(meta.get("_Event Time")), _clock(meta.get("_EventEndTime"))
    room = text.plain(meta.get("_event_location"))
    tags = [c.removeprefix(_TAG).replace("-", " ") for c in row.get("class_list", ()) if c.startswith(_TAG)]
    if not title or not link or not days:
        return None
    length = last - first if first is not None and last is not None and last > first else None
    starts = [day + (first or dt.timedelta()) for day in days]
    docs = []
    for at in series.coming(starts, length or dt.timedelta(days=1), when.to_local(now)):
        start = when.to_utc(at)
        end = when.to_utc(at + length) if length else None
        docs.append(
            Doc(
                kind="notice" if text.is_closure(title) else "event",
                title=title,
                # The page is one for all days. The part after "#" gives each
                # day an address of its own and changes nothing on the page.
                url=f"{link}#{at:%Y-%m-%d}" if len(days) > 1 else link,
                text=text.cut(text.about(about), 300),
                match_terms=" ".join(tags),
                place=f"{room}, {src.area}" if room else src.area,
                starts_at=start,
                ends_at=end,
                expires_at=end or when.day_end(start),
            )
        )
    return docs


def read(src: Source, get: Get, now: dt.datetime) -> list[Doc]:
    """One Doc for each coming day of an event, inside the limits of
    ``series``. The feed gives the last changed events first, and one page
    holds all that are still to come. Old ones make up the rest of it."""
    host = urlsplit(src.url).netloc
    try:
        rows = json.loads(get(src.url))
        if not isinstance(rows, list):
            raise TypeError
    except (ValueError, TypeError) as exc:
        raise SourceError("not an events reply") from exc
    docs: list[Doc] = []
    used = 0
    for row in rows:
        try:
            found = _docs(src, host, row, now)
        except (KeyError, TypeError, AttributeError, ValueError, OverflowError):
            continue
        if found is not None:
            used += 1
            docs += found
    some_usable(len(rows), used)
    return docs
