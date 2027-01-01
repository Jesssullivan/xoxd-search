# SPDX-License-Identifier: AGPL-3.0-or-later
"""The Great Falls Tool Bus tools and notices, read from its public feeds
(TIN-8889).

The members site publishes two JSON feeds for anyone: the tools on its public
Tools page and the notices of the last 14 days. This module reads them, keeps
a small copy in memory and never shows a tool page of its own. Every tool
links to its page on the members site, the one tool list (Jess, TIN-8889
``7e1a79cd``, "Members pages").

- :func:`feed_get` sends the two paths of ``FEED_PATHS`` and nothing else. Any
  other path of that host, a query string included, is refused before a
  connection opens. The host is a constant.
- No redirect is followed. Any status but 200 is a failure.
- A feed has ``REQUEST_TIMEOUT`` seconds for the lookup, the connect, the
  handshake and the whole reply, and ``MAX_FEED_BYTES`` bytes.
- Kept of a tool: its name, category, use, description, availability line and
  link. Kept of a notice: its title, text, day, link and its event's place
  and times. Every other key is dropped as the feed is read: the photo, what
  comes with a tool, and any key added later.
- A sentence with an email address, a telephone number, a Tool ID, a street
  address or a storage place is dropped, also when only the pattern of one is
  there: a wrong drop costs a sentence, a miss shows where a neighbor lives. A
  tool with one in its name is skipped. A notice's title and its event's place
  may hold a street address, since that is where people are asked to come.
- Each feed keeps its last good copy when a refresh fails. An availability
  line older than ``AVAILABILITY_SECONDS`` is not shown, and neither is a
  notice after its day.
- Each process reads both feeds about every ``REFRESH_SECONDS`` seconds on a
  daemon thread. A search reads the copy and never waits on a request.

It imports nothing from ``searx``.
"""

from __future__ import annotations

import bisect
import dataclasses
import datetime as dt
import json
import logging
import random
import re
import threading
import time
import typing as t
import unicodedata
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import config, gftb, match

log = logging.getLogger("xoxd_search.toolbus")
log.setLevel(logging.INFO)

(HOST,) = config.GFTB_REFUSED_HOSTS
ORIGIN = "https://" + HOST
TOOLS_PATH = "/tools/cards.json"
NOTICES_PATH = "/notices.json"
# The only paths of HOST this service ever asks for.
FEED_PATHS = frozenset({TOOLS_PATH, NOTICES_PATH})
TOOLS_PAGE = ORIGIN + "/tools"

MAX_FEED_BYTES = 1024 * 1024
MAX_TOOLS = 2000
MAX_NOTICES = 200
REQUEST_TIMEOUT = 8.0
REFRESH_SECONDS = 300.0
REFRESH_JITTER = 60.0
RETRY_SECONDS = 120.0
AVAILABILITY_SECONDS = 1800.0

NAME_CHARS = 160
LABEL_CHARS = 80
TEXT_CHARS = 2000
# Read of a text before the filter. The members site keeps 4,000 or fewer.
SCAN_CHARS = 4000

# The bus's own clock, which the feed's notice days follow. A system with no
# time zone data gets standard time, an hour off in summer.
ZONE: dt.tzinfo
try:
    ZONE = ZoneInfo("America/New_York")
except ZoneInfoNotFoundError:
    ZONE = dt.timezone(dt.timedelta(hours=-5))

# The labels of src/lib/tools/uses.ts. "more" says nothing about a tool.
USES = {
    "build": "Build and fix",
    "grow": "Garden and yard",
    "camp": "Camp and hike",
    "cook": "Cook and preserve",
    "sew": "Sew and mend",
    "ride": "Bike and car",
    "play": "Play",
}

_SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_NOTICE_URL = re.compile(re.escape(ORIGIN) + r"/notices/[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_TOOL_URL = re.compile(re.escape(ORIGIN) + r"/tools/[a-z0-9]+(?:-[a-z0-9]+)*")
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")

# What a kept sentence may not hold. Each pattern reads a line that _folded
# made, with single spaces and plain hyphens, and every repeat is bounded, so
# the time grows with the length of the text and no faster.
_TOP = r"(?:com|org|net|edu|gov|us|me|io|info|biz|co)"
_CONTACT = re.compile(
    # An email address, also one spelled out.
    r"@"
    r"|[\[({<] ?(?:at|dot) ?[\])}>]"
    rf"|\bat [\w.-]{{1,80}}\.[a-z]{{2}}|(?: dot | \.){_TOP}\b|\bdot {_TOP}\b"
    # A telephone number: seven digits or more in a row, groups of three and
    # four, or single digits with a space or mark between them.
    r"|\d{7}"
    r"|(?<!\d)\d{3}\)?[ ./-]{0,3}\d{3}[ ./-]{1,3}\d{4}(?!\d)"
    r"|(?<!\d)\d{3}[ ./-]{1,3}\d{4}(?!\d)"
    r"|(?<!\d)(?:\d[ .-]){6}\d(?!\d)"
    r"|\btel ?:|\b(?:phone|telephone|email|e-mail) ?:"
    # Where a tool lives, as the members site labels it, and its number.
    r"|\blives? ?(?:at|with)? ?:|\btool ?id\b",
    re.I,
)

# Words that follow a number without making it an address: "4 wheel drive".
_NOT_A_STREET = (
    r"(?!(?:inch|inches|in|foot|feet|ft|mm|cm|m|volts?|v|amps?|watts?|w|pounds?|lbs?|ounces?|oz|gallons?|quarts?|rpm|hp|psi"
    r"|pieces?|pcs?|points?|teeth|tooth|speeds?|wheels?|person|ways?|hex|square|bits?|sockets?|degrees?|hours?|days?|x"
    r"|a|an|and|or|the|of|on|for|to|with|per)\b)"
)
_STREET_WORD = (
    r"(?:street|st|avenue|ave|road|rd|lane|ln|drive|dr|boulevard|blvd|court|ct|circle|cir|way|place|pl|square|sq"
    r"|terrace|ter|highway|hwy|parkway|pkwy|route|rte|row|trail|alley|hill|extension|ext)"
)
_PLACE = re.compile(
    # A street address: a number, one to three words and a word for a street.
    rf"(?<![\d/.])\d{{1,5}}[a-z]?,?(?: {_NOT_A_STREET}[\w.'-]{{1,30}}){{1,3}} {_STREET_WORD}\b"
    # A named street without a number. Here the capital letters count.
    r"|(?-i:\b[A-Z][\w'-]{1,30} (?:Street|St|Avenue|Ave|Road|Rd|Lane|Ln|Boulevard|Blvd)\b)"
    r"|\bp\.? ?o\.? box\b|\b(?:apt|apartment|suite)\.? ?#? ?\d|(?<!\d)0[34]\d{3}(?!\d)"
    # A storage place.
    r"|\b(?:lives?|living|stored|stores|kept|located|housed|stays) (?:[\w'-]{1,30} ){0,2}"
    r"(?:at|in|inside|on|with|by|under|behind|near|next|beside|over|above|below)\b"
    r"|\b(?:keep|store|return|find|get|pick) (?:it|them|this)(?: up| back)? (?:at|in|inside|on|with|from|to|under|behind|by|near)\b"
    r"|\b(?:found|picked up|pick up|pickup|returned) (?:at|in|from|on|to|by)\b"
    r"|\b(?:at|in|inside|on|under|behind|from|near) (?:[\w'-]{1,30} ){0,3}"
    r"(?:garage|basement|cellar|shed|attic|closet|locker|warehouse|barn|porch|shelf|shelves|storage)\b"
    r"|\bat (?:[\w-]{1,30} ){0,2}[\w-]{1,30}'s\b"
    r"|\b(?:location|address|storage|stored) ?:",
    re.I,
)
_DASHES = str.maketrans(dict.fromkeys("\u2010\u2011\u2012\u2013\u2014\u2015\u2212", "-") | {"\u2019": "'"})


def _folded(text: str) -> str:
    """``text`` as the patterns read it: wide letters and digits, odd spaces
    and dashes made plain, and characters that show nothing taken out."""
    plain = unicodedata.normalize("NFKC", text).translate(_DASHES)
    return " ".join("".join(c for c in plain if unicodedata.category(c) != "Cf").split())


# --- fetching -----------------------------------------------------------------

# Tests point it at a local plain HTTP server. Nothing in the service changes it.
_TARGET: tuple[str, int, bool] = (HOST, 443, True)


def feed_get(path: str, timeout: float, max_bytes: int) -> gftb.Response:
    """GET one of ``FEED_PATHS``. Any other path raises :class:`gftb.Refused`."""
    if path not in FEED_PATHS:
        raise gftb.Refused("path")
    return gftb.request(HOST, _TARGET, path, timeout, max_bytes, accept="application/json")


def feed_body(path: str, fetch: gftb.Fetch = feed_get) -> bytes:
    """The JSON text of one feed, or :class:`gftb.FetchError`. A redirect is a
    failure like any other status: its ``Location`` is never read."""
    if path not in FEED_PATHS:
        raise gftb.Refused("path")
    resp = fetch(path, REQUEST_TIMEOUT, MAX_FEED_BYTES)
    if resp.status != 200:
        raise gftb.FetchError(f"status {resp.status}")
    if "json" not in resp.headers.get("content-type", "").lower():
        raise gftb.FetchError("not json")
    return resp.body


def feed_rows(body: bytes, key: str) -> list[t.Any]:
    """The list under ``key``, or :class:`gftb.FetchError`."""
    try:
        doc = json.loads(body)
    except (ValueError, RecursionError) as exc:
        raise gftb.FetchError("does not parse") from exc
    rows = doc.get(key) if isinstance(doc, dict) else None
    if not isinstance(rows, list):
        raise gftb.FetchError("wrong shape")
    return rows


def read_feed(path: str, key: str, fetch: gftb.Fetch) -> list[t.Any]:
    return feed_rows(feed_body(path, fetch), key)


# --- parsing ------------------------------------------------------------------


def is_public_link(url: str) -> bool:
    """True for the page of one tool, the page of one notice and the Tools
    page. No other address of the members host is ever a result."""
    return url == TOOLS_PAGE or bool(_TOOL_URL.fullmatch(url) or _NOTICE_URL.fullmatch(url))


def _whole(text: str) -> str:
    """At most ``SCAN_CHARS`` of ``text``. The sentence the cut falls in goes
    whole: half a telephone number would pass the filter."""
    if len(text) <= SCAN_CHARS:
        return text
    return "\n".join(_SENTENCE.split(text[:SCAN_CHARS])[:-1])


def without_contacts(text: str, places: bool = True) -> str:
    """``text`` on one line, less each sentence that holds a contact and, with
    ``places``, a street address or a storage place. One that runs over two
    sentences takes both."""
    # Each sentence as it is shown and as the patterns read it.
    kept = [(shown, _folded(s)) for s in _SENTENCE.split(_whole(text)) if (shown := " ".join(s.split()))]
    patterns = (_CONTACT, _PLACE) if places else (_CONTACT,)
    for _ in range(4):
        line, spans, bad = " ".join(read for _, read in kept), [], set()
        at = 0
        for _, read in kept:
            spans.append((at, at + len(read)))
            at += len(read) + 1
        for found in (m for p in patterns for m in p.finditer(line)):
            first = bisect.bisect_right(spans, (found.start(), len(line) + 1)) - 1
            while first < len(spans) and spans[first][0] < found.end():
                bad.add(first)
                first += 1
        if not bad:
            return " ".join(shown for shown, _ in kept)
        kept = [s for i, s in enumerate(kept) if i not in bad]
    return ""


def _text(value: t.Any, most: int, places: bool = True) -> str:
    return without_contacts(value, places)[:most].strip() if isinstance(value, str) else ""


def _name(value: t.Any, places: bool = True) -> str:
    """A name whole, or empty when any part of it is a contact or, with
    ``places``, a place."""
    if not isinstance(value, str) or len(value) > SCAN_CHARS:
        return ""
    line = _folded(value)
    if _CONTACT.search(line) or (places and _PLACE.search(line)):
        return ""
    return " ".join(value.split())[:NAME_CHARS].strip()


@dataclasses.dataclass(frozen=True)
class Tool:
    name: str
    url: str
    category: str = ""
    use: str = ""
    description: str = ""
    availability: str = ""


@dataclasses.dataclass(frozen=True)
class Notice:
    title: str
    url: str
    body: str
    day: dt.date
    place: str = ""
    is_event: bool = False
    starts_at: dt.datetime | None = None
    ends_at: dt.datetime | None = None


def parse_tool(row: t.Any) -> Tool | None:
    if not isinstance(row, dict):
        return None
    slug, name = row.get("slug"), _name(row.get("name"))
    if not name or not isinstance(slug, str) or len(slug) > 200 or not _SLUG.fullmatch(slug):
        return None
    category = _text(row.get("categoryLabel"), LABEL_CHARS)
    use = row.get("use")
    availability = row.get("availability")
    return Tool(
        name=name,
        url=f"{TOOLS_PAGE}/{slug}",
        category="" if category.lower() == "other" else category,
        use=USES.get(use, "") if isinstance(use, str) else "",
        description=_text(row.get("description"), TEXT_CHARS),
        availability=_text(availability.get("text"), LABEL_CHARS) if isinstance(availability, dict) else "",
    )


def _instant(value: t.Any) -> dt.datetime | None:
    if not isinstance(value, str):
        return None
    try:
        at = dt.datetime.fromisoformat(value)
    except ValueError:
        return None
    return at if at.tzinfo is not None else None


def parse_notice(row: t.Any) -> Notice | None:
    if not isinstance(row, dict):
        return None
    title, url, day = _name(row.get("title"), places=False), row.get("url"), row.get("date")
    if not title or not isinstance(url, str) or not _NOTICE_URL.fullmatch(url) or not isinstance(day, str):
        return None
    try:
        date = dt.date.fromisoformat(day)
    except ValueError:
        return None
    event = row.get("event")
    starts = _instant(event.get("start")) if isinstance(event, dict) else None
    return Notice(
        title=title,
        url=url,
        body=_text(row.get("body"), TEXT_CHARS),
        day=date,
        place=_text(event.get("place"), LABEL_CHARS, places=False) if starts else "",
        is_event=starts is not None,
        starts_at=starts,
        ends_at=_instant(event.get("end")) if starts else None,
    )


Row = t.TypeVar("Row", Tool, Notice)


def usable(rows: list[t.Any], parse: t.Callable[[t.Any], Row | None], most: int) -> list[Row]:
    """The usable rows, each link once. An empty feed is an answer. A feed
    with rows and no usable one is a failure, so the last good copy stays."""
    out: dict[str, Row] = {}
    for row in rows[:most]:
        item = parse(row)
        if item is not None:
            out.setdefault(item.url, item)
    if rows and not out:
        raise gftb.FetchError("no usable row")
    return list(out.values())


# --- the copy in memory -------------------------------------------------------


def _tool_entry(tool: Tool) -> match.Entry[Tool]:
    fields = (
        (tool.name, match.NAME),
        (tool.category, match.CATEGORY),
        (tool.use, match.CATEGORY),
        (tool.description, match.DESCRIPTION),
    )
    return match.Entry(tool, tool.url, tool.name, fields)


def _notice_entry(notice: Notice) -> match.Entry[Notice]:
    fields = (
        (notice.title, match.NAME),
        ("event" if notice.is_event else "notice", match.CATEGORY),
        (notice.place, match.CATEGORY),
        (notice.body, match.DESCRIPTION),
    )
    return match.Entry(notice, notice.url, notice.title, fields)


@dataclasses.dataclass(frozen=True)
class Feeds:
    """Both feeds as last read. A feed never read is an empty index at time 0."""

    tools: match.Index[Tool] = dataclasses.field(default_factory=lambda: match.Index(()))
    notices: match.Index[Notice] = dataclasses.field(default_factory=lambda: match.Index(()))
    tools_at: float = 0.0
    notices_at: float = 0.0

    def availability(self, tool: Tool, now: float) -> str:
        """The tool's status line, or empty when the copy is too old to say."""
        return tool.availability if 0 <= now - self.tools_at <= AVAILABILITY_SECONDS else ""


def is_current(notice: Notice, now: float) -> bool:
    """False once the notice's day, or its event, is over."""
    at = dt.datetime.fromtimestamp(now, ZONE)
    last = notice.ends_at or notice.starts_at
    if last is not None:
        return last >= at or (notice.ends_at is None and last.astimezone(ZONE).date() == at.date())
    return notice.day >= at.date()


class FeedReader:
    """One process's copy and the thread that refreshes it."""

    def __init__(
        self,
        fetch: gftb.Fetch = feed_get,
        refresh_seconds: float = REFRESH_SECONDS,
        retry_seconds: float = RETRY_SECONDS,
        jitter: float = REFRESH_JITTER,
        wall: t.Callable[[], float] = time.time,
    ) -> None:
        self._fetch = fetch
        self.refresh_seconds = refresh_seconds
        self.retry_seconds = retry_seconds
        self.jitter = jitter
        self._wall = wall
        self._feeds = Feeds()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    @property
    def current(self) -> Feeds:
        return self._feeds

    def _read(self, name: str, read: t.Callable[[], dict[str, t.Any]]) -> bool:
        """One feed. Its copy is replaced only when the read succeeds. The log
        names the feed and the kind of failure, never a row."""
        try:
            changed = read()
        except Exception as exc:  # pylint: disable=broad-except
            known = isinstance(exc, (gftb.FetchError, gftb.Refused))
            log.warning("toolbus %s not refreshed: %s; keeping the last copy", name, exc if known else type(exc).__name__)
            return False
        self._feeds = dataclasses.replace(self._feeds, **changed)
        return True

    def refresh(self) -> bool:
        """Read both feeds once. One that fails leaves the other alone."""

        def tools() -> dict[str, t.Any]:
            rows = usable(read_feed(TOOLS_PATH, "tools", self._fetch), parse_tool, MAX_TOOLS)
            return {"tools": match.Index(map(_tool_entry, rows)), "tools_at": self._wall()}

        def notices() -> dict[str, t.Any]:
            rows = usable(read_feed(NOTICES_PATH, "notices", self._fetch), parse_notice, MAX_NOTICES)
            return {"notices": match.Index(map(_notice_entry, rows)), "notices_at": self._wall()}

        before = self._feeds
        ok = [self._read("tools", tools), self._read("notices", notices)]
        now = self._feeds
        if (len(before.tools), len(before.notices)) != (len(now.tools), len(now.notices)):
            log.info("toolbus feeds: %d tools, %d notices", len(now.tools), len(now.notices))
        return all(ok)

    def _run(self) -> None:
        while not self._stop.is_set():
            ok = self.refresh()
            self._stop.wait((self.refresh_seconds if ok else self.retry_seconds) + random.uniform(0, self.jitter))

    def start(self) -> None:
        """Start the refresh thread once per process. It reads at once."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="xoxd-toolbus", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()


FEEDS = FeedReader()
