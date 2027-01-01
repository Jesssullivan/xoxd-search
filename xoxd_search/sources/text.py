# SPDX-License-Identifier: AGPL-3.0-or-later
"""Plain text from feed markup, without contact details."""

from __future__ import annotations

import html
import html.parser
import re
from urllib.parse import urlsplit

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE = re.compile(r"(?<![\w-])(?:\+?1[-. ]?)?(?:\(\d{3}\) ?|\d{3}[-. ])?\d{3}[-. ]\d{4}(?![\w-])")
_LINK = re.compile(r"(?:https?://|www\.)\S+", re.I)
_SPACE = re.compile(r"\s+")


class _Text(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        elif tag not in ("b", "i", "em", "strong", "span", "a"):
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
        elif tag not in ("b", "i", "em", "strong", "span", "a"):
            self.parts.append(" ")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def squash(text: str) -> str:
    return _SPACE.sub(" ", text).strip()


def strip_tags(markup: str) -> str:
    p = _Text()
    p.feed(markup)
    p.close()
    return squash("".join(p.parts))


def scrub(text: str) -> str:
    """``text`` with no mail address, phone number or bare link."""
    for pattern in (_EMAIL, _LINK, _PHONE):
        text = pattern.sub("", text)
    return squash(text)


def plain(markup: object) -> str:
    return scrub(strip_tags(markup)) if isinstance(markup, str) else ""


def cut(text: str, limit: int) -> str:
    """At most ``limit`` characters, ending at a word."""
    if len(text) <= limit:
        return text
    head = text[: limit - 3]
    return (head.rpartition(" ")[0] or head).rstrip(" ,.;:") + "..."


def link_on(url: object, host: str) -> str | None:
    """``url`` when it is a plain https address on ``host``, else None."""
    if not isinstance(url, str):
        return None
    url = html.unescape(url).strip()
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme != "https" or parts.netloc.lower() != host or re.search(r"[\s\\<>\"]", url) or len(url) > 2048:
        return None
    return url
