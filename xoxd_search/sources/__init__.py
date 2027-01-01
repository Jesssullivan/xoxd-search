# SPDX-License-Identifier: AGPL-3.0-or-later
"""The sources of the local index and one reader for each (TIN-8889).

``registry`` lists every source with its terms, robots rule and times. A
reader is ``read(src, get, now) -> list[Doc]``: ``get(url)`` returns the body
of a public page after the robots rule allowed it. A reader raises
:class:`SourceError` when the reply is not what it expects, also when rows
came and none was usable, so a changed feed never empties the index.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import typing as t


class SourceError(Exception):
    """A source gave no usable reply. The text is short, fixed and public."""


def some_usable(rows: int, used: int) -> None:
    """A feed with no row is an answer. One with rows and no usable one is a
    failure, so the last good rows stay and the status says so."""
    if rows and not used:
        raise SourceError(f"{rows} rows came and none was usable")


@dataclasses.dataclass(frozen=True)
class Doc:
    """One item as a reader found it. Times are aware datetimes."""

    kind: str
    title: str
    url: str
    expires_at: dt.datetime
    text: str = ""
    match_terms: str = ""
    place: str = ""
    starts_at: dt.datetime | None = None
    ends_at: dt.datetime | None = None
    published_at: dt.datetime | None = None


Get = t.Callable[[str], bytes]


@dataclasses.dataclass(frozen=True)
class Source:
    name: str
    title: str
    url: str
    # What the owner's published terms say, as far as they were read.
    terms: str
    # The robots rule that covers ``url``. fetch.py checks the live file too.
    robots: str
    # A public page of the owner, never a person.
    contact: str
    licence_note: str
    # Shown as the place of an item that names none.
    area: str = ""
    interval: dt.timedelta = dt.timedelta(hours=1)
    # No success for this long: the status calls the source stale.
    stale_after: dt.timedelta = dt.timedelta(hours=6)
    # How long an item with no date of its own stays after it was last read.
    keep: dt.timedelta = dt.timedelta(days=7)
    # Fewer items than this is a failure, not an empty list.
    min_items: int = 0
    # Items that left the feed stay until they expire (news).
    accumulate: bool = False
    # May the text be embedded for neighbour matching?
    embed: bool = False
    read: t.Callable[["Source", Get, dt.datetime], list[Doc]] | None = None
    # Why the source is off. Empty: it is on.
    off_reason: str = ""

    @property
    def enabled(self) -> bool:
        return not self.off_reason
