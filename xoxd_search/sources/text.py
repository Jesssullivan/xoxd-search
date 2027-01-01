# SPDX-License-Identifier: AGPL-3.0-or-later
"""Plain text from feed markup, without contact details."""

from __future__ import annotations

import html
import html.parser
import re
from urllib.parse import urlsplit

# A dot with no space around it, or one spelled out.
_DOT = r"(?:\.| ?[\[({] ?dot ?[\])}] ?| dot )"
_EMAIL = re.compile(
    r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"
    # "name [at] host [dot] org". Round brackets need the dot: "Lunch (at) Park"
    # is a sentence.
    rf"|[\w.+-]+ ?[\[{{] ?at ?[\]}}] ?[\w-]+(?:{_DOT}[\w-]+)*"
    rf"|[\w.+-]+ ?\( ?at ?\) ?[\w-]+(?:{_DOT}[\w-]+)+",
    re.I,
)
# What stands between the groups of a telephone number: a space, a point or any
# hyphen or dash.
_GAP = r"[-. \u00a0\u2009\u202f\u2010-\u2015\u2212]"
_PHONE = re.compile(
    rf"(?<![\w-])(?:\+?1{_GAP}?)?(?:\(\d{{3}}\) ?|\d{{3}}{_GAP})?\d{{3}}{_GAP}\d{{4}}(?![\w-])"
    r"|(?<![\w-])(?:\+?1)?[2-9]\d{9}(?![\w-])"
)
_TAG = re.compile(r"<(?=[A-Za-z/!?])")
# Markup escaped more often than this loses its "<" and stays as words.
MAX_ESCAPES = 4
_LINK = re.compile(r"(?:https?://|www\.)\S+", re.I)
_SPACE = re.compile(r"\s+")
_BLOCK_END = re.compile(r"</(?:p|h[1-6]|li|div)>", re.I)
# An address to write to or to call that the words of a link do not show, and an
# extension of a number.
_BEHIND = re.compile(
    r"\b(?:mailto|tel)(?::|%3a)\s*[^\s<>]|email-protection|__cf_email__|\bext(?:ension|n)?\b\.? ?#?\d", re.I
)
_CLOSURE = re.compile(r"\bclos(?:ed|ure)\b|\bclosing (?:at|early)\b|\bcancell?ed\b|\bpostponed\b", re.I)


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
    """The words of ``markup``. Some feeds escape their markup twice, so what
    one pass uncovers goes through again until nothing changes."""
    for _ in range(MAX_ESCAPES):
        p = _Text()
        p.feed(markup)
        p.close()
        words = squash("".join(p.parts))
        if words == markup:
            break
        markup = words
    return _TAG.sub("", markup)


def scrub(text: str) -> str:
    """``text`` with no mail address, phone number or bare link."""
    for pattern in (_EMAIL, _LINK, _PHONE):
        text = pattern.sub("", text)
    return squash(text)


def plain(markup: object) -> str:
    return scrub(strip_tags(markup)) if isinstance(markup, str) else ""


def about(markup: object) -> str:
    """``plain`` of the paragraphs that name no one to write to or to call. What
    stands beside a mail address or a phone number is most often a name."""
    if not isinstance(markup, str):
        return ""
    for _ in range(MAX_ESCAPES):
        # Escaped markup holds its links and the ends of its paragraphs too.
        plainer = html.unescape(markup)
        if plainer == markup:
            break
        markup = plainer
    words = (strip_tags(part) for part in _BLOCK_END.split(markup) if not _BEHIND.search(part))
    return " ".join(w for w in words if w and scrub(w) == w and not w.casefold().endswith("contact:"))


def cut(text: str, limit: int) -> str:
    """At most ``limit`` characters, ending at a word."""
    if len(text) <= limit:
        return text
    head = text[: limit - 3]
    return (head.rpartition(" ")[0] or head).rstrip(" ,.;:") + "..."


def is_closure(title: str) -> bool:
    """Whether a calendar title says that something does not take place, such as
    "Library CLOSED for Juneteenth". That is a notice and nothing to go to."""
    return bool(_CLOSURE.search(title))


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
