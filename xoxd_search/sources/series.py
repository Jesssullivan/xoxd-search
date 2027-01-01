# SPDX-License-Identifier: AGPL-3.0-or-later
"""The days of an event that is held more than once, as far as they are kept."""

from __future__ import annotations

import calendar
import datetime as dt
import re
import typing as t

# How far ahead a day is kept, and the most days of one event. A weekly event
# fills the time with 58. Only one held more often than that meets the cap.
DAYS_AHEAD = dt.timedelta(days=400)
MAX_DAYS = 60

_WEEK = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
_READ = {"FREQ", "INTERVAL", "BYSETPOS", "BYDAY", "BYMONTHDAY", "BYMONTH", "UNTIL", "COUNT", "WKST"}
_STAMP = re.compile(r"\d{8}(?:T\d{6})?")


def coming(starts: t.Iterable[dt.datetime], length: dt.timedelta, now: dt.datetime) -> list[dt.datetime]:
    """The first ``MAX_DAYS`` of ``starts`` that are not over and begin inside
    ``DAYS_AHEAD``. All times are Eastern wall clock times."""
    return sorted({at for at in starts if at + length > now and at <= now + DAYS_AHEAD})[:MAX_DAYS]


def _stamps(rule: str, name: str) -> list[dt.datetime]:
    """Every time of the lines or the part called ``name``."""
    out = []
    for values in re.findall(rf"\b{name}(?:;[^:\n]*)?[:=]([\dTZ,]+)", rule):
        for stamp in _STAMP.findall(values):
            out.append(dt.datetime.strptime(stamp, "%Y%m%dT%H%M%S" if "T" in stamp else "%Y%m%d"))
    return out


class _Rule:
    """One RRULE line. Raises ValueError for a part that is not read here."""

    def __init__(self, line: str, start: dt.datetime):
        parts = dict(p.split("=", 1) for p in line.strip().split(";") if p)
        if not _READ.issuperset(parts):
            raise ValueError("unread part")
        self.start = start
        self.freq = parts.get("FREQ", "")
        self.every = int(parts.get("INTERVAL", 1))
        self.count = int(parts["COUNT"]) if "COUNT" in parts else None
        if self.freq not in ("DAILY", "WEEKLY", "MONTHLY", "YEARLY") or self.every < 1:
            raise ValueError("unread rule")
        numbers = lambda name: [int(v) for v in parts.get(name, "").split(",") if v]  # noqa: E731
        self.places, self.dates, self.months = numbers("BYSETPOS"), numbers("BYMONTHDAY"), numbers("BYMONTH")
        # "3TU" is the third Tuesday, "TU" is each one.
        self.weekdays: list[tuple[int, int]] = []
        for value in filter(None, parts.get("BYDAY", "").split(",")):
            found = re.fullmatch(r"([+-]?\d{1,2})?([A-Z]{2})", value)
            if not found or found[2] not in _WEEK:
                raise ValueError("unread day")
            self.weekdays.append((int(found[1] or 0), _WEEK.index(found[2])))
        nth = any(n for n, _ in self.weekdays)
        if (self.places or self.dates or nth) and self.freq in ("DAILY", "WEEKLY"):
            raise ValueError("unread rule")
        if self.freq == "YEARLY" and self.weekdays and not self.months:
            raise ValueError("unread rule")
        week_start = _WEEK.index(parts.get("WKST", "MO"))
        self._week = lambda day: (day - dt.timedelta(days=(day.weekday() - week_start) % 7)).toordinal()

    def _in_month(self, day: dt.date) -> bool:
        size = calendar.monthrange(day.year, day.month)[1]
        if not self.weekdays and not self.dates:
            return day.day == self.start.day

        def held(number: int) -> bool:
            weekday = (day.weekday() + number - day.day) % 7
            from_start, from_end = (number - 1) // 7 + 1, -((size - number) // 7 + 1)
            on = not self.weekdays or any(w == weekday and n in (0, from_start, from_end) for n, w in self.weekdays)
            return on and (not self.dates or number in self.dates or number - size - 1 in self.dates)

        if not self.places:
            return held(day.day)
        all_days = [n for n in range(1, size + 1) if held(n)]
        return any(0 < abs(p) <= len(all_days) and all_days[p - 1 if p > 0 else p] == day.day for p in self.places)

    def holds(self, day: dt.date) -> bool:
        """Whether the event is held on ``day``, one on or after its first."""
        first = self.start.date()
        if self.months and day.month not in self.months:
            return False
        if self.freq in ("DAILY", "WEEKLY"):
            if self.freq == "DAILY":
                apart, on = (day - first).days, not self.weekdays
            else:
                apart, on = (self._week(day) - self._week(first)) // 7, not self.weekdays and day.weekday() == first.weekday()
            return apart % self.every == 0 and (on or any(w == day.weekday() for _, w in self.weekdays))
        if self.freq == "MONTHLY":
            apart = (day.year - first.year) * 12 + day.month - first.month
        else:
            apart = day.year - first.year
            if not self.months and day.month != first.month:
                return False
        return apart % self.every == 0 and self._in_month(day)


def days(start: dt.datetime, text: object, length: dt.timedelta, now: dt.datetime) -> list[dt.datetime]:
    """The days to come of the event that begins at ``start`` and repeats by
    ``text``, the DTSTART, RDATE, RRULE and EXDATE lines of RFC 5545. An event
    with no rule has its one day, and so has one whose rule is not read here."""
    if not isinstance(text, str):
        return coming([start], length, now)
    try:
        skip, more = set(_stamps(text, "EXDATE")), _stamps(text, "RDATE")
        out = {start, *more}
        for line in re.findall(r"^RRULE:(.+)$", text, re.M):
            rule, until = _Rule(line, start), _stamps(line, "UNTIL")
            last = min([now + DAYS_AHEAD, *(u if u.time() != dt.time() else u + dt.timedelta(days=1, seconds=-1) for u in until)])
            # Days before now count only toward COUNT.
            day = start.date() if rule.count else max(start, now - length).date()
            held = 0
            while day <= last.date() and (rule.count is None or held < rule.count):
                at = dt.datetime.combine(day, start.time())
                if at >= start and at <= last and rule.holds(day):
                    held += 1
                    out.add(at)
                day += dt.timedelta(days=1)
    except (ValueError, OverflowError):
        return coming([start], length, now)
    return coming((at for at in out if at not in skip and at.replace(hour=0, minute=0, second=0) not in skip), length, now)
