# SPDX-License-Identifier: AGPL-3.0-or-later
"""City of Auburn calendar, from the JSON its public calendar page loads."""

from __future__ import annotations

import datetime as dt
import json
import re
import typing as t
from urllib.parse import unquote, urljoin

from . import Doc, Get, Source, SourceError, series, some_usable, text, when

_STAMP = "%Y-%m-%dT%H:%M:%S"


def _wall(value: object) -> dt.datetime | None:
    """A naive Eastern time. The feed gives no offset."""
    try:
        return dt.datetime.strptime(str(value), _STAMP)
    except ValueError:
        return None


def _docs(src: Source, row: dict[str, t.Any], now: dt.datetime) -> list[Doc] | None:
    """The coming days of one row, or None when it cannot be used."""
    title, start, end = text.plain(row.get("title")), _wall(row.get("start")), _wall(row.get("end"))
    number = str(row.get("id"))
    if not title or start is None or not re.fullmatch(r"\d{1,9}", number):
        return None
    if row.get("allDay"):
        start, end = start.replace(hour=0, minute=0, second=0), None
    start = start.replace(second=0)
    length = end - start if end is not None and end > start else None
    rule = row.get("rrule")
    place = text.plain(row.get("location"))
    docs = []
    for at in series.days(start, rule, length or dt.timedelta(days=1), when.to_local(now)):
        # The page's own address for one event, and for one day of a series.
        query = number + (f"%2B{at:{_STAMP}}" if rule else "")
        begins = when.to_utc(at)
        ends = when.to_utc(at + length) if length else None
        docs.append(
            Doc(
                kind="notice" if text.is_closure(title) else "event",
                title=title,
                url=urljoin(src.contact, f"calendar.php?event={query}"),
                text=text.cut(text.about(unquote(str(row.get("desc") or ""))), 300),
                place=place if src.area.lower() in place.lower() else ", ".join(p for p in (place, src.area) if p),
                starts_at=begins,
                ends_at=ends,
                expires_at=ends or when.day_end(begins),
            )
        )
    return docs


def read(src: Source, get: Get, now: dt.datetime) -> list[Doc]:
    """Every coming day of every event, inside the limits of ``series``."""
    try:
        rows = json.loads(get(src.url))
        if not isinstance(rows, list):
            raise TypeError
    except (ValueError, TypeError) as exc:
        raise SourceError("not a calendar reply") from exc
    docs: list[Doc] = []
    used = 0
    for row in rows:
        try:
            found = _docs(src, row, now) if isinstance(row, dict) else None
        except (ValueError, OverflowError):
            continue  # a date no calendar holds drops its row alone
        if found is not None:
            used += 1
            docs += found
    some_usable(len(rows), used)
    return docs
