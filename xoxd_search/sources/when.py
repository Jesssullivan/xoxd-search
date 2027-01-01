# SPDX-License-Identifier: AGPL-3.0-or-later
"""Eastern time without a time zone database.

The hermetic test interpreter has no zoneinfo files and the image is not known
to have them, so the United States rule in force since 2007 is written out:
daylight time runs from 2:00 on the second Sunday of March to 2:00 on the first
Sunday of November.
"""

from __future__ import annotations

import datetime as dt
import re

UTC = dt.timezone.utc
_MONTHS = (
    "january february march april may june july august september october november december".split()
)
_DATE = re.compile(r"([A-Za-z]+)\s+(\d{1,2}),\s*(\d{4})")
_TIME = re.compile(r"(\d{1,2}):(\d{2})\s*([AP])M", re.I)


def _sunday(year: int, month: int, nth: int) -> dt.datetime:
    first = dt.datetime(year, month, 1)
    return first + dt.timedelta(days=(6 - first.weekday()) % 7 + 7 * (nth - 1), hours=2)


def to_utc(local: dt.datetime) -> dt.datetime:
    """A naive Eastern wall clock time as UTC."""
    daylight = _sunday(local.year, 3, 2) <= local < _sunday(local.year, 11, 1)
    return (local + dt.timedelta(hours=4 if daylight else 5)).replace(tzinfo=UTC)


def to_local(moment: dt.datetime) -> dt.datetime:
    """An aware time as a naive Eastern wall clock time."""
    utc = moment.astimezone(UTC).replace(tzinfo=None)
    start = _sunday(utc.year, 3, 2) + dt.timedelta(hours=5)
    end = _sunday(utc.year, 11, 1) + dt.timedelta(hours=4)
    return utc - dt.timedelta(hours=4 if start <= utc < end else 5)


def day_end(moment: dt.datetime) -> dt.datetime:
    """Midnight at the end of the Eastern day that holds ``moment``."""
    day = to_local(moment).replace(hour=0, minute=0, second=0, microsecond=0)
    return to_utc(day + dt.timedelta(days=1))


def dates(text: str) -> list[dt.datetime]:
    """Every ``January 4, 2027`` in ``text`` as a naive midnight."""
    out = []
    for month, day, year in _DATE.findall(text):
        if month.lower() in _MONTHS:
            try:
                out.append(dt.datetime(int(year), _MONTHS.index(month.lower()) + 1, int(day)))
            except ValueError:
                continue
    return out


def clocks(text: str) -> list[dt.timedelta]:
    """Every ``07:30 PM`` in ``text`` as time since midnight."""
    return [
        dt.timedelta(hours=int(h) % 12 + (12 if half.upper() == "P" else 0), minutes=int(m))
        for h, m, half in _TIME.findall(text)
    ]


def instant(text: object) -> dt.datetime | None:
    """An ISO 8601 instant, or None. A value with no offset is refused."""
    if not isinstance(text, str):
        return None
    try:
        value = dt.datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return value.astimezone(UTC) if value.tzinfo else None
