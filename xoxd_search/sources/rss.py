# SPDX-License-Identifier: AGPL-3.0-or-later
"""RSS 2.0 items as plain dicts, and the news reader the newspapers share."""

from __future__ import annotations

import datetime as dt
import email.utils
import xml.etree.ElementTree as ET
from urllib.parse import urlsplit

from . import Doc, Get, Source, SourceError, text, when

EXCERPT_CHARS = 200


def items(body: bytes) -> list[dict[str, list[str]]]:
    """Each ``<item>`` as its child texts by local name. A document type or an
    entity declaration is refused. A feed with no item gives an empty list."""
    low = body.lower()
    if b"<!doctype" in low[:4096] or b"<!entity" in low:
        raise SourceError("feed declares a document type")
    try:
        root = ET.fromstring(body)
    except ET.ParseError as exc:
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
    except (TypeError, ValueError, IndexError):
        return None
    return value.astimezone(when.UTC) if value.tzinfo else None


def news(
    src: Source, get: Get, now: dt.datetime, skip_categories: frozenset[str] = frozenset()
) -> list[Doc]:
    """Headline, short excerpt and link. The author, the picture and the full
    text of an item are never read into a Doc."""
    host = urlsplit(src.url).netloc
    docs = []
    for row in items(get(src.url)):
        if skip_categories & {c.casefold() for c in row.get("category", [])}:
            continue
        title = text.plain(first(row, "title"))
        url = text.link_on(first(row, "link"), host)
        when_out = published(row)
        if not title or not url or when_out is None:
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
    return docs
