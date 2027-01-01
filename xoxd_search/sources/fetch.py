# SPDX-License-Identifier: AGPL-3.0-or-later
"""GET a public feed: https only, one host, robots.txt first (TIN-8889).

One :class:`Fetcher` serves one run. It reads each host's robots.txt once and
asks nothing the file closes to ``AGENT``. A robots.txt that answers 4xx means
no rule, as RFC 9309 says, and one that cannot be read closes the host for the
run. Requests to one host are at least the file's crawl delay apart. A redirect
to another host is refused, and the path it leads to is checked again.

The members host of the Great Falls Tool Bus also holds private pages. It is
read by ``xoxd_search/toolbus.py`` alone, under that file's rule: the two exact
feed paths, no redirect and no other request, robots.txt included.
"""

from __future__ import annotations

import http.client
import re
import ssl
import time
import typing as t
from urllib.parse import unquote, urljoin, urlsplit

from .. import gftb, toolbus
from ..gftb import _Watchdog
from . import SourceError

AGENT = "xoxd-search-local"
USER_AGENT = AGENT + "/1 (+https://search.xoxd.ai)"

TIMEOUT = 20.0
MAX_BYTES = 4 * 1024 * 1024
MAX_ROBOTS_BYTES = 512 * 1024
MAX_REDIRECTS = 3
MIN_GAP = 1.0
MAX_GAP = 30.0
REDIRECTS = frozenset({301, 302, 303, 307, 308})
_HOST = re.compile(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+")


class Reply(t.NamedTuple):
    status: int
    location: str
    body: bytes


# (host, path with query, byte limit) -> Reply
Transport = t.Callable[[str, str, int], Reply]


def https_get(host: str, path: str, max_bytes: int) -> Reply:
    """One GET under one deadline. A watchdog shuts the socket when it passes,
    so a reply that drips cannot hold the run. A short or long body fails."""
    conn = http.client.HTTPSConnection(host, 443, timeout=TIMEOUT, context=ssl.create_default_context())
    watchdog = _Watchdog(TIMEOUT)
    try:
        conn.connect()
        watchdog.watch(conn.sock)
        conn.request(
            "GET",
            path,
            headers={"User-Agent": USER_AGENT, "Accept": "*/*;q=0.1", "Accept-Encoding": "identity"},
        )
        resp = conn.getresponse()
        body = b""
        if resp.status == 200:
            body = resp.read(max_bytes + 1)
            if len(body) > max_bytes:
                raise SourceError("reply too large")
            length = resp.getheader("Content-Length", "")
            if length.isdigit() and len(body) != int(length):
                raise SourceError("short reply")
        if watchdog.fired:
            raise SourceError("timed out")
        return Reply(resp.status, resp.getheader("Location", ""), body)
    except (OSError, http.client.HTTPException, ValueError) as exc:
        late = watchdog.fired or isinstance(exc, TimeoutError)
        raise SourceError("timed out" if late else f"request failed ({exc.__class__.__name__})") from exc
    finally:
        watchdog.stop()
        conn.close()


class Robots:
    """The groups of one robots.txt for one agent, by RFC 9309: groups that
    name the agent are joined, else those of ``*``. The longest matching rule
    wins and Allow wins a tie."""

    def __init__(self, body: str, agent: str = AGENT):
        groups: list[tuple[set[str], list[tuple[bool, str]], list[float]]] = []
        open_group = False
        for line in body.splitlines():
            key, sep, value = line.partition("#")[0].partition(":")
            key, value = key.strip().lower(), value.strip()
            if not sep:
                continue
            if key == "user-agent":
                if not open_group:
                    groups.append((set(), [], []))
                    open_group = True
                groups[-1][0].add(value.lower())
            elif key in ("allow", "disallow") and groups:
                open_group = False
                if value:
                    groups[-1][1].append((key == "allow", value))
            elif key == "crawl-delay" and groups:
                open_group = False
                if re.fullmatch(r"\d+(?:\.\d+)?", value):
                    groups[-1][2].append(float(value))
        mine = [g for g in groups if agent.lower() in g[0]] or [g for g in groups if "*" in g[0]]
        self.rules = [rule for g in mine for rule in g[1]]
        self.delay = max([d for g in mine for d in g[2]], default=0.0)

    @staticmethod
    def _matches(pattern: str, path: str) -> bool:
        anchored = pattern.endswith("$")
        parts = unquote(pattern.rstrip("$") if anchored else pattern).split("*")
        return re.match(".*".join(map(re.escape, parts)) + ("$" if anchored else ""), path, re.S) is not None

    def allows(self, path: str) -> bool:
        path = unquote(path)
        hits = [(len(p), allow) for allow, p in self.rules if self._matches(p, path)]
        return max(hits)[1] if hits else True


class Fetcher:
    def __init__(
        self,
        transport: Transport = https_get,
        clock: t.Callable[[], float] = time.monotonic,
        pause: t.Callable[[float], None] = time.sleep,
        feed: gftb.Fetch = toolbus.feed_get,
    ):
        self._transport = transport
        self._feed = feed
        self._clock = clock
        self._pause = pause
        self._robots: dict[str, Robots | None] = {}
        self._last: dict[str, float] = {}

    def _wait(self, host: str, gap: float) -> None:
        if host in self._last:
            wait = self._last[host] + min(max(gap, MIN_GAP), MAX_GAP) - self._clock()
            if wait > 0:
                self._pause(wait)

    def _ask(self, host: str, path: str, max_bytes: int, gap: float) -> Reply:
        if host == toolbus.HOST:
            raise SourceError("the members host is read by toolbus.py alone")
        self._wait(host, gap)
        try:
            return self._transport(host, path, max_bytes)
        finally:
            self._last[host] = self._clock()

    def _rules(self, host: str) -> Robots:
        if host not in self._robots:
            self._robots[host] = None
            path = "/robots.txt"
            for _ in range(MAX_REDIRECTS + 1):
                reply = self._ask(host, path, MAX_ROBOTS_BYTES, MIN_GAP)
                if reply.status not in REDIRECTS:
                    break
                path = self._same_host(host, path, reply.location)
            if reply.status == 200:
                self._robots[host] = Robots(reply.body.decode("utf-8", errors="replace"))
            elif 400 <= reply.status < 500 and reply.status != 429:
                self._robots[host] = Robots("")
        rules = self._robots[host]
        if rules is None:
            raise SourceError("robots.txt cannot be read")
        return rules

    @staticmethod
    def _same_host(host: str, path: str, location: str) -> str:
        parts = urlsplit(urljoin(f"https://{host}{path}", location))
        if not location or parts.scheme != "https" or parts.netloc.lower() != host:
            raise SourceError("redirected to another host")
        return (parts.path or "/") + ("?" + parts.query if parts.query else "")

    def _members_feed(self, path: str) -> bytes:
        try:
            if path not in toolbus.FEED_PATHS:
                raise gftb.Refused("path")
            self._wait(toolbus.HOST, MIN_GAP)
            try:
                return toolbus.feed_body(path, self._feed)
            finally:
                self._last[toolbus.HOST] = self._clock()
        except gftb.Refused as exc:
            raise SourceError("not a public feed of the members site") from exc
        except gftb.FetchError as exc:
            raise SourceError(f"feed not read ({exc})") from exc

    def get(self, url: str) -> bytes:
        parts = urlsplit(url)
        host = parts.netloc.lower()
        if parts.scheme != "https" or not _HOST.fullmatch(host):
            raise SourceError("not a plain https address")
        path = (parts.path or "/") + ("?" + parts.query if parts.query else "")
        if host == toolbus.HOST:
            return self._members_feed(path)
        rules = self._rules(host)
        for _ in range(MAX_REDIRECTS + 1):
            if not rules.allows(path):
                raise SourceError("robots.txt closes this path")
            reply = self._ask(host, path, MAX_BYTES, rules.delay)
            if reply.status in REDIRECTS:
                path = self._same_host(host, path, reply.location)
                continue
            if reply.status != 200:
                raise SourceError(f"status {reply.status}")
            return reply.body
        raise SourceError("too many redirects")
