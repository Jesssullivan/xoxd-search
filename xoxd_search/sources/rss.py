# SPDX-License-Identifier: AGPL-3.0-or-later
"""RSS 2.0 items as plain dicts, and the news reader the newspapers share."""

from __future__ import annotations

import datetime as dt
import email.utils
import xml.etree.ElementTree as ET
import xml.parsers.expat
from urllib.parse import urlsplit

from . import Doc, Get, Source, SourceError, some_usable, text, when

EXCERPT_CHARS = 200
# A publisher's clock may run this far ahead. Later than that is a wrong date,
# and such an item would lead the news for years.
AHEAD = dt.timedelta(hours=1)


def _refuse_doctype(*_: object) -> None:
    raise SourceError("feed declares a document type")


def items(body: bytes) -> list[dict[str, list[str]]]:
    """Each ``<item>`` as its child texts by local name. A document type is
    refused, and with it every entity declaration. The parser itself reports
    it, so the encoding of the feed cannot hide one. A feed with no item gives
    an empty list."""
    check = xml.parsers.expat.ParserCreate()
    check.StartDoctypeDeclHandler = _refuse_doctype
    try:
        check.Parse(body, True)
        root = ET.fromstring(body)
    except (ET.ParseError, xml.parsers.expat.ExpatError, ValueError, LookupError) as exc:
        raise SourceError("feed does not parse") from exc
    if root.tag != "rss" or root.find("channel") is None:
        raise SourceError("not an RSS feed")
    out = []
    for item in root.iter("item"):
        row: dict[str, list[str]] = {}
        for child in item:
            row.setdefault(child.tag.rpartition("}")[2], []).append((child.text or "").strip())
        out.append(row)
    return out


def first(row: dict[str, list[str]], name: str) -> str:
    return row.get(name, [""])[0]


def published(row: dict[str, list[str]]) -> dt.datetime | None:
    try:
        value = email.utils.parsedate_to_datetime(first(row, "pubDate"))
        return value.astimezone(when.UTC) if value.tzinfo else None
    except (TypeError, ValueError, IndexError, OverflowError):
        return None


def news(
    src: Source, get: Get, now: dt.datetime, skip_categories: frozenset[str] = frozenset()
) -> list[Doc]:
    """Headline, short excerpt and link. The author, the picture and the full
    text of an item are never read into a Doc. An item dated in the future is
    not usable."""
    host = urlsplit(src.url).netloc
    docs = []
    rows = items(get(src.url))
    used = 0
    for row in rows:
        title = text.plain(first(row, "title"))
        url = text.link_on(first(row, "link"), host)
        when_out = published(row)
        if not title or not url or when_out is None or when_out > now + AHEAD:
            continue
        used += 1
        if skip_categories & {c.casefold() for c in row.get("category", [])}:
            continue
        docs.append(
            Doc(
                kind="news",
                title=title,
                url=url,
                text=text.cut(text.plain(first(row, "description")), EXCERPT_CHARS),
                place=src.area,
                published_at=when_out,
                expires_at=when_out + src.keep,
            )
        )
    some_usable(len(rows), used)
    return docs
