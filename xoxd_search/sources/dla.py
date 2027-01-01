# SPDX-License-Identifier: AGPL-3.0-or-later
"""Downtown Lewiston Association events, from its public events API."""

from __future__ import annotations

import datetime as dt
import json
from urllib.parse import urlsplit

from . import Doc, Get, Source, SourceError, some_usable, text, when

MAX_PAGES = 4


def _utc(value: object) -> dt.datetime | None:
    try:
        return dt.datetime.strptime(str(value), "%Y-%m-%d %H:%M:%S").replace(tzinfo=when.UTC)
    except ValueError:
        return None


def _place(venue: object, area: str) -> str:
    """Name, street and town. The venue's phone and site are not read."""
    if not isinstance(venue, dict):
        return area
    parts = [text.plain(venue.get(k)) for k in ("venue", "address", "city")]
    return ", ".join(p for p in parts if p) or area


def _next_page(link: object, src: Source) -> str | None:
    """The next page of this feed: the same host and the same API path. Any
    other address is not asked."""
    here = urlsplit(src.url)
    url = text.link_on(link, here.netloc)
    return url if url and urlsplit(url).path.rstrip("/") == here.path else None


def read(src: Source, get: Get, now: dt.datetime) -> list[Doc]:
    host = urlsplit(src.url).netloc
    docs: list[Doc] = []
    rows = 0
    url: str | None = src.url
    for _ in range(MAX_PAGES):
        if url is None:
            break
        try:
            reply = json.loads(get(url))
            events = reply["events"]
            if not isinstance(events, list):
                raise TypeError
        except (ValueError, KeyError, TypeError) as exc:
            raise SourceError("not an events reply") from exc
        rows += len(events)
        for ev in events:
            if not isinstance(ev, dict):
                continue
            title = text.plain(ev.get("title"))
            link = text.link_on(ev.get("url"), host)
            start, end = _utc(ev.get("utc_start_date")), _utc(ev.get("utc_end_date"))
            if not title or not link or start is None:
                continue
            if end is not None and end <= start:
                end = None
            try:
                over = end or when.day_end(start)
            except OverflowError:
                continue
            docs.append(
                Doc(
                    kind="event",
                    title=title,
                    url=link,
                    text=text.cut(text.plain(ev.get("excerpt")) or text.plain(ev.get("description")), 300),
                    place=_place(ev.get("venue"), src.area),
                    starts_at=start,
                    ends_at=end,
                    expires_at=over,
                )
            )
        url = _next_page(reply.get("next_rest_url"), src)
    some_usable(rows, len(docs))
    return docs
