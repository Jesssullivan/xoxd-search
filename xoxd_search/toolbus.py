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
- A sentence with an email address, a telephone number, a Tool ID or the place
  a tool lives is dropped. A tool or notice with one in its name is skipped.
- Each feed keeps its last good copy when a refresh fails. An availability
  line older than ``AVAILABILITY_SECONDS`` is not shown, and neither is a
  notice after its day.
- Each process reads both feeds about every ``REFRESH_SECONDS`` seconds on a
  daemon thread. A search reads the copy and never waits on a request.

It imports nothing from ``searx``.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import logging
import random
import re
import threading
import time
import typing as t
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
_CONTACT = re.compile(
    r"\S+@\S+"
    r"|\S+\s*[\[(]\s*at\s*[\])]\s*\S+"
    r"|(?<!\d)(?:\+?1[\s.-]*)?(?:\(\d{3}\)\s*|\d{3}[\s.-]*)\d{3}[\s.-]*\d{4}(?!\d)"
    r"|(?<!\d)\d{3}[.-]\d{4}(?!\d)"
    r"|\btel:|\blives?\s*(?:at|with)?\s*:|\btool\s*id\b",
    re.I,
)


# --- fetching -----------------------------------------------------------------

# Tests point it at a local plain HTTP server. Nothing in the service changes it.
_TARGET: tuple[str, int, bool] = (HOST, 443, True)


def feed_get(path: str, timeout: float, max_bytes: int) -> gftb.Response:
    """GET one of ``FEED_PATHS``. Any other path raises :class:`gftb.Refused`."""
    if path not in FEED_PATHS:
        raise gftb.Refused("path")
    return gftb.request(HOST, _TARGET, path, timeout, max_bytes, accept="application/json")


def read_feed(path: str, key: str, fetch: gftb.Fetch) -> list[t.Any]:
    """The list under ``key``, or :class:`gftb.FetchError`. A redirect is a
    failure like any other status: its ``Location`` is never read."""
    if path not in FEED_PATHS:
        raise gftb.Refused("path")
    resp = fetch(path, REQUEST_TIMEOUT, MAX_FEED_BYTES)
    if resp.status != 200:
        raise gftb.FetchError(f"status {resp.status}")
    if "json" not in resp.headers.get("content-type", "").lower():
        raise gftb.FetchError("not json")
    try:
        doc = json.loads(resp.body)
    except (ValueError, RecursionError) as exc:
        raise gftb.FetchError("does not parse") from exc
    rows = doc.get(key) if isinstance(doc, dict) else None
    if not isinstance(rows, list):
        raise gftb.FetchError("wrong shape")
    return rows


# --- parsing ------------------------------------------------------------------


def is_public_link(url: str) -> bool:
    """True for the page of one tool, the page of one notice and the Tools
    page. No other address of the members host is ever a result."""
    return url == TOOLS_PAGE or bool(_TOOL_URL.fullmatch(url) or _NOTICE_URL.fullmatch(url))


def without_contacts(text: str) -> str:
    """``text`` on one line, less each sentence that holds a contact."""
    kept = " ".join(s for s in _SENTENCE.split(text) if not _CONTACT.search(s))
    line = " ".join(kept.split())
    return "" if _CONTACT.search(line) else line


def _text(value: t.Any, most: int) -> str:
    return without_contacts(value)[:most].strip() if isinstance(value, str) else ""


def _name(value: t.Any) -> str:
    """A name whole, or empty when any part of it is a contact."""
    if not isinstance(value, str) or _CONTACT.search(value):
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
    title, url, day = _name(row.get("title")), row.get("url"), row.get("date")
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
        place=_text(event.get("place"), LABEL_CHARS) if starts else "",
        is_event=starts is not None,
        starts_at=starts,
        ends_at=_instant(event.get("end")) if starts else None,
    )


Row = t.TypeVar("Row", Tool, Notice)


def _parse(rows: list[t.Any], parse: t.Callable[[t.Any], Row | None], most: int) -> list[Row]:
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
            rows = _parse(read_feed(TOOLS_PATH, "tools", self._fetch), parse_tool, MAX_TOOLS)
            return {"tools": match.Index(map(_tool_entry, rows)), "tools_at": self._wall()}

        def notices() -> dict[str, t.Any]:
            rows = _parse(read_feed(NOTICES_PATH, "notices", self._fetch), parse_notice, MAX_NOTICES)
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
