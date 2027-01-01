# SPDX-License-Identifier: AGPL-3.0-or-later
"""The days a query names, in the site's six languages (TIN-8889).

:func:`english` puts the words for a day, a week or a weekend into the English
ones, so "eventos hoy" and "events today" are read by one rule.
:func:`dated` finds a weekday or a date in English: "monday", "january 4".
:func:`over` and :func:`remembered` tell a date that asks for the past.

Every phrase that is not English is a model draft and needs native review.
It reads words alone and knows no clock: ``local_index.py`` makes the days."""

from __future__ import annotations

import calendar
import dataclasses
import datetime as dt
import re
import typing as t
import unicodedata

MONTHS = tuple("january february march april may june july august september october november december".split())
WEEKDAYS = tuple("monday tuesday wednesday thursday friday saturday sunday".split())
# Read only beside a number: "jan 4".
_SHORT = {name[:3]: name for name in MONTHS} | {"sept": "september"}
# A weekday after one of these is a name: "black friday", "first friday".
_NAMED_DAY = frozenset("good black cyber super ash fat palm easter giving bowl first second third last every".split())
# After a weekday these mean its evening: "friday night".
_EVENING = frozenset(["night", "evening"])
_YEAR = re.compile(r"(?:19|20)\d\d")
# Dates that name what happened on them. With no year beside "events" they ask
# for that day of the past, not for a calendar. Month and day.
_REMEMBERED = frozenset({(1, 6), (9, 11), (10, 7)})
# The day after tomorrow as one word.
OVERMORROW = "overmorrow"

# English words on the left. An empty one takes the phrase away: "por la
# mañana" is the morning, and "mañana" alone is tomorrow.
_PHRASES: dict[str, dict[str, tuple[str, ...]]] = {
    "en": {OVERMORROW: ("day after tomorrow", "the day after tomorrow"), "weekend": ("week end",)},
    "es": {
        "today": ("hoy", "esta mañana", "esta tarde"),
        "tonight": ("esta noche", "hoy por la noche", "hoy en la noche"),
        "tomorrow": ("mañana", "mañana por la mañana", "mañana por la tarde", "mañana por la noche"),
        OVERMORROW: ("pasado mañana",),
        "this weekend": ("fin de semana", "este fin de semana", "el fin de semana"),
        "next weekend": ("próximo fin de semana", "el próximo fin de semana", "fin de semana que viene",
                         "el fin de semana que viene"),
        "this week": ("esta semana",),
        "next week": ("próxima semana", "la próxima semana", "semana que viene", "la semana que viene"),
        "": ("por la mañana", "de la mañana", "en la mañana"),
    },
    "fr": {
        "today": ("aujourd'hui", "aujourdhui", "ce matin", "cet après-midi"),
        "tonight": ("ce soir",),
        "tomorrow": ("demain", "demain matin", "demain soir"),
        OVERMORROW: ("après-demain",),
        "this weekend": ("ce week-end", "ce weekend", "fin de semaine", "cette fin de semaine"),
        "next weekend": ("week-end prochain", "le week-end prochain", "weekend prochain", "le weekend prochain",
                         "fin de semaine prochaine", "la fin de semaine prochaine"),
        "this week": ("cette semaine",),
        "next week": ("semaine prochaine", "la semaine prochaine"),
    },
    "pt": {
        "today": ("hoje", "esta manhã", "esta tarde"),
        "tonight": ("esta noite", "hoje à noite"),
        "tomorrow": ("amanhã", "amanhã de manhã", "amanhã à noite"),
        OVERMORROW: ("depois de amanhã",),
        "this weekend": ("fim de semana", "este fim de semana", "neste fim de semana", "no fim de semana"),
        "next weekend": ("próximo fim de semana", "no próximo fim de semana", "fim de semana que vem",
                         "no fim de semana que vem"),
        "this week": ("esta semana", "nesta semana"),
        "next week": ("próxima semana", "na próxima semana", "semana que vem", "na semana que vem"),
    },
    "ar": {
        "today": ("اليوم",),
        "tonight": ("الليلة", "هذه الليلة", "هذا المساء"),
        "tomorrow": ("غدا",),
        OVERMORROW: ("بعد غد",),
        "this weekend": ("نهاية الأسبوع", "نهاية هذا الأسبوع", "عطلة نهاية الأسبوع", "عطلة نهاية هذا الأسبوع"),
        "next weekend": ("نهاية الأسبوع القادم", "نهاية الأسبوع المقبل", "عطلة نهاية الأسبوع القادم",
                         "عطلة نهاية الأسبوع القادمة"),
        "this week": ("هذا الأسبوع",),
        "next week": ("الأسبوع القادم", "الأسبوع المقبل"),
    },
    "so": {
        "today": ("maanta",),
        "tonight": ("caawa",),
        "tomorrow": ("berri", "berrito"),
        OVERMORROW: ("saadambe", "saad dambe"),
        "this weekend": ("dhammaadka toddobaadka", "dhammaadka toddobaadkan"),
        "next weekend": ("dhammaadka toddobaadka soo socda",),
        "this week": ("toddobaadkan",),
        "next week": ("toddobaadka soo socda",),
    },
}  # fmt: skip


def fold(text: str) -> str:
    """Lower case, no accents, Arabic letter forms joined, words only."""
    text = text.casefold().replace("’", "'").replace("'s ", "s ").replace("s' ", "s ")
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = text.replace("ـ", "").replace("ى", "ي").replace("ة", "ه").replace("أ", "ا").replace("إ", "ا").replace("آ", "ا")
    return " ".join(re.findall(r"\w+", text))


_ENGLISH = {
    tuple(fold(text).split()): tuple(words.split())
    for by in _PHRASES.values()
    for words, texts in by.items()
    for text in texts
}
_LONGEST = max(map(len, _ENGLISH))


def english(words: t.Sequence[str]) -> list[str]:
    """``words`` with every phrase for a day in English, the longest first.
    Any other word stays as it is, accents too."""
    plain = [fold(word) for word in words]
    out: list[str] = []
    at = 0
    while at < len(words):
        for size in range(min(_LONGEST, len(words) - at), 0, -1):
            hit = _ENGLISH.get(tuple(plain[at : at + size]))
            if hit is not None:
                out += hit
                at += size
                break
        else:
            out.append(words[at])
            at += 1
    return out


@dataclasses.dataclass(frozen=True)
class Dated:
    """A weekday or a date in a query. ``used`` holds the words it was read from."""

    used: frozenset[str]
    # 0 is Monday, in the order of the query. ``after``: "next" stands before.
    weekdays: tuple[int, ...] = ()
    after: bool = False
    # "friday night": from 5 PM.
    evening: bool = False
    month: int | None = None
    # One day, or the first and the last. Empty: the whole month.
    days: tuple[int, ...] = ()
    year: int | None = None


def _number(word: str) -> int | None:
    hit = re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th)?", word)
    return int(hit.group(1)) if hit and 1 <= int(hit.group(1)) <= 31 else None


def _outer_year(words: t.Sequence[str]) -> int | None:
    """The year a query starts or ends with: "january 6 events 2021"."""
    return next((int(w) for w in (*words[-1:], *words[:1]) if _YEAR.fullmatch(w)), None)


def _dates(words: t.Sequence[str]) -> t.Iterator[Dated]:
    """Every date and month in ``words``, with its year when one is named."""
    for at, word in enumerate(words):
        name = _SHORT.get(word, word)
        if name not in MONTHS:
            continue
        end = at + 1
        while end < len(words) and end < at + 3 and _number(words[end]) is not None:
            end += 1
        used = list(words[at:end])
        beside = end < len(words) and _YEAR.fullmatch(words[end])
        year = int(words[end]) if beside else _outer_year(words)
        if year is not None:
            used.append(str(year))
        days = [_number(w) for w in words[at + 1 : end]]
        if not days:
            # "4 january" and "4th of january".
            before = at - 2 if at > 1 and words[at - 1] == "of" else at - 1
            if before >= 0 and _number(words[before]) is not None:
                days = [_number(words[before])]
                used.append(words[before])
        if word not in MONTHS and not days:
            continue
        yield Dated(frozenset(used), month=MONTHS.index(name) + 1, days=tuple(d for d in days if d), year=year)


def _date(words: t.Sequence[str]) -> Dated | None:
    return next(_dates(words), None)


def _weekdays(words: t.Sequence[str]) -> Dated | None:
    found = []
    for at, word in enumerate(words):
        name = word[:-1] if word.endswith("s") else word
        if name in WEEKDAYS and not (at and words[at - 1] in _NAMED_DAY):
            found.append((at, WEEKDAYS.index(name), word))
    if not found:
        return None
    first = found[0][0]
    after = "next" in words and ("week" in words or (first > 0 and words[first - 1] == "next"))
    used, evening = {word for _, _, word in found}, False
    for at, _, _ in found:
        # "this friday" and "friday night".
        if at and words[at - 1] == "this":
            used.add("this")
        if at + 1 < len(words) and words[at + 1] in _EVENING:
            used.add(words[at + 1])
            evening = evening or at == first
    return Dated(frozenset(used), tuple(dict.fromkeys(day for _, day, _ in found)), after, evening)


def dated(words: t.Sequence[str]) -> Dated | None:
    """The date in ``words``, else the weekdays, else the month. The caller
    asks it only of a query for events: "may" and "march" are verbs too."""
    date = _date(words)
    return date if date and date.days else _weekdays(words) or date


def over(words: t.Sequence[str], today: dt.date) -> bool:
    """Whether the year in a query for events makes its date past: "january 6
    2021", "march 2020" or "2019" alone. With a second date that is not past,
    or that names no year, it is not."""
    dates = list(_dates(words))
    if not dates:
        year = _outer_year(words)
        return year is not None and year < today.year
    return all(date.year is not None and _last_day(date, date.year) < today for date in dates)


def _last_day(date: Dated, year: int) -> dt.date:
    assert date.month is not None
    length = calendar.monthrange(year, date.month)[1]
    return dt.date(year, date.month, min(max(date.days, default=length), length))


def remembered(words: t.Sequence[str]) -> bool:
    """Whether a date with no year asks for what happened on it: one of
    ``_REMEMBERED``, or any day after "events of"."""
    date = _date(words)
    if date is None or not date.days or date.year is not None:
        return False
    if len(date.days) == 1 and (date.month, date.days[0]) in _REMEMBERED:
        return True
    for at, pair in enumerate(zip(words, words[1:])):
        if pair in (("events", "of"), ("event", "of")):
            rest = words[at + 3 :] if words[at + 2 : at + 3] == ["the"] else words[at + 2 :]
            return bool(rest) and rest[0] in date.used
    return False
