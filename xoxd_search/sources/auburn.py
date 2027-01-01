# SPDX-License-Identifier: AGPL-3.0-or-later
"""City of Auburn calendar, from the JSON its public calendar page loads."""

from __future__ import annotations

import calendar
import datetime as dt
import json
import re
import typing as t
from urllib.parse import unquote, urljoin

from . import Doc, Get, Source, SourceError, some_usable, text, when

_STAMP = "%Y-%m-%dT%H:%M:%S"
_DAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
# How far ahead the next day of a series is looked for.
MONTHS_AHEAD = 13


def _wall(value: object) -> dt.datetime | None:
    """A naive Eastern time. The feed gives no offset."""
    try:
        return dt.datetime.strptime(str(value), _STAMP)
    except ValueError:
        return None


def _stamps(rule: str, name: str) -> list[dt.datetime]:
    return [dt.datetime.strptime(s, "%Y%m%dT%H%M%S") for s in re.findall(rf"{name}[:=](\d{{8}}T\d{{6}})", rule)]


def _monthly(start: dt.datetime, nth: int, weekday: int, now: dt.datetime) -> t.Iterator[dt.datetime]:
    """The ``nth`` such weekday of each month, from the month of ``now`` on."""
    month = max(start, now).replace(day=1)
    for _ in range(MONTHS_AHEAD):
        first = 1 + (weekday - month.weekday()) % 7
        day = first + 7 * (nth - 1)
        if day <= calendar.monthrange(month.year, month.month)[1]:
            yield dt.datetime.combine(month.replace(day=day).date(), start.time())
        month = (month + dt.timedelta(days=31)).replace(day=1)


def next_start(start: dt.datetime, rule: object, length: dt.timedelta, now: dt.datetime) -> dt.datetime:
    """The next start of a series that is not over, in Eastern time. The feed
    writes one kind of long series, "the third Tuesday of each month". Any
    other rule gives its first day alone, which may be past."""
    if not isinstance(rule, str):
        return start
    found = re.search(r"FREQ=MONTHLY;INTERVAL=1;BYSETPOS=([1-4]);BYDAY=([A-Z]{2})(?:;|\s|$)", rule)
    if not found or found[2] not in _DAYS:
        return start
    skip, until = set(_stamps(rule, "EXDATE")), _stamps(rule, "UNTIL")
    for at in _monthly(start, int(found[1]), _DAYS.index(found[2]), now):
        if at >= start and at + length > now and at not in skip and not (until and at > until[0]):
            return at
    return start


def read(src: Source, get: Get, now: dt.datetime) -> list[Doc]:
    try:
        rows = json.loads(get(src.url))
        if not isinstance(rows, list):
            raise TypeError
    except (ValueError, TypeError) as exc:
        raise SourceError("not a calendar reply") from exc
    docs: list[Doc] = []
    used = 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        title, start, end = text.plain(row.get("title")), _wall(row.get("start")), _wall(row.get("end"))
        number = str(row.get("id"))
        if not title or start is None or not re.fullmatch(r"\d{1,9}", number):
            continue
        used += 1
        if row.get("allDay"):
            start, end = start.replace(hour=0, minute=0, second=0), None
        start = start.replace(second=0)
        length = end - start if end is not None and end > start else None
        rule = row.get("rrule")
        at = next_start(start, rule, length or dt.timedelta(days=1), when.to_local(now))
        # The page's own address for one event, and for one day of a series.
        query = number + (f"%2B{at:{_STAMP}}" if rule else "")
        begins = when.to_utc(at)
        ends = when.to_utc(at + length) if length else None
        place = text.plain(row.get("location"))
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
    some_usable(len(rows), used)
    # A board's meetings are in the feed for a year ahead under one title. The
    # next one answers, and twelve of them would push all else off a list.
    coming: dict[str, Doc] = {}
    for doc in sorted(docs, key=lambda d: d.expires_at):
        if doc.expires_at > now:
            coming.setdefault(doc.title, doc)
    return list(coming.values())
