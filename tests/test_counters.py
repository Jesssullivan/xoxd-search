# SPDX-License-Identifier: AGPL-3.0-or-later
"""The cache counters line and the startup line reach the pod log: their
shape, their rate and their level past SearXNG's WARNING root. Linear
TIN-8889."""

from __future__ import annotations

import logging
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).absolute().parent))

from fakes import FakeDB, FakeGateway, axis  # noqa: E402

from xoxd_search import cache, counters, runtime  # noqa: E402
from xoxd_search.config import Config  # noqa: E402
from xoxd_search.embed import EmbedClient  # noqa: E402

URL = "https://models-switch.models.svc:8443/v1/embeddings"

# Every field the operator reads, in this order. Each value is a number,
# ``none`` or a rate: no query text and no vector can match.
LINE = re.compile(
    r"^cache counters over \d+s: "
    + " ".join(f"{name}=\\d+" for name in counters.NAMES)
    + r" embed_calls=\d+ embed_ms_p50=(\d+|none) embed_ms_max=(\d+|none) hit_rate=(\d\.\d{3}|none)$"
)


class Timers:
    """A scheduler the test fires by hand."""

    def __init__(self):
        self.pending: list[tuple[float, object]] = []

    def __call__(self, seconds, fn):
        self.pending.append((seconds, fn))

    def fire(self):
        due, self.pending = self.pending, []
        return [fn() for _, fn in due]


def make(interval=60.0):
    now = [1000.0]
    lines: list[str] = []
    timers = Timers()
    c = counters.Counters(interval, clock=lambda: now[0], sink=lines.append, schedule=timers)
    return c, now, lines, timers


def test_the_line_names_every_counter_and_the_embed_times():
    c, now, lines, timers = make()
    for name in (counters.EXACT_HIT, counters.MISS, counters.SKIP_LATE, counters.MISS, counters.VECTOR_HIT):
        c.add(name)
    for seconds in (0.188, 0.240, 0.512):
        c.embed_time(seconds)
    now[0] += 60.0
    timers.fire()
    assert len(lines) == 1
    line = lines[0]
    assert LINE.match(line), line
    assert line.startswith("cache counters over 60s: exact_hit=1 semantic_hit=0 miss=2 skip_late=1 skip_inflight=0 ")
    assert "skip_refused=0 skip_failed=0 " in line
    assert "vector_hit=1 " in line
    assert "embed_calls=3 embed_ms_p50=240 embed_ms_max=512 " in line
    assert line.endswith("hit_rate=0.333")


def test_a_window_without_embed_calls_says_none():
    c, now, lines, timers = make()
    c.add(counters.EXACT_HIT)
    now[0] += 60.0
    timers.fire()
    assert LINE.match(lines[0])
    assert "embed_calls=0 embed_ms_p50=none embed_ms_max=none hit_rate=1.000" in lines[0]


def test_at_most_one_line_a_minute_and_none_when_nothing_moved():
    c, now, lines, timers = make()
    # A window with no event sets no timer and logs nothing.
    now[0] += 600.0
    assert timers.pending == [] and lines == []
    # The first event starts the window and sets one timer for its end.
    c.add(counters.MISS)
    c.add(counters.MISS)
    assert [s for s, _ in timers.pending] == [60.0]
    # Busy traffic inside the window logs nothing before the minute is up.
    for _ in range(50):
        now[0] += 1.0
        c.add(counters.EXACT_HIT)
    assert lines == []
    now[0] += 10.0
    timers.fire()
    assert len(lines) == 1
    # The next window starts empty; the timer that fired set no other.
    assert timers.pending == []
    timers.fire()
    assert len(lines) == 1
    # An event right after the line waits for the full minute.
    now[0] += 1.0
    c.add(counters.SEMANTIC_HIT)
    assert [s for s, _ in timers.pending] == [59.0]
    now[0] += 30.0
    c.add(counters.SEMANTIC_HIT)
    assert len(lines) == 1
    now[0] += 29.0
    timers.fire()
    assert len(lines) == 2
    assert "semantic_hit=2" in lines[1]


def test_a_timer_that_fires_early_waits_for_the_rest():
    c, now, lines, timers = make()
    c.add(counters.MISS)
    now[0] += 20.0
    assert timers.fire() == [None]
    assert lines == []
    assert [s for s, _ in timers.pending] == [40.0]
    now[0] += 40.0
    timers.fire()
    assert len(lines) == 1


@pytest.mark.parametrize("asked,used", [(1.0, 60.0), (30.0, 60.0), (60.0, 60.0), (300.0, 300.0), (0.0, 0.0)])
def test_the_interval_is_never_under_a_minute(asked, used):
    assert counters.Counters(asked, schedule=lambda s, fn: None).interval == used


def test_an_interval_of_zero_logs_nothing():
    c, now, lines, timers = make(0.0)
    c.add(counters.MISS)
    c.embed_time(0.2)
    now[0] += 3600.0
    c.add(counters.MISS)
    assert timers.pending == [] and lines == []


def test_the_counters_line_is_logged_at_info_past_a_warning_root():
    # SearXNG runs logging.basicConfig at WARNING when debug is off: the root
    # handler has no level, the root logger is at WARNING.
    seen: list[tuple[str, int]] = []

    class Sink(logging.Handler):
        def emit(self, record):
            seen.append((record.name, record.levelno, record.getMessage()))

    root = logging.getLogger()
    old = root.level
    sink = Sink()
    root.addHandler(sink)
    root.setLevel(logging.WARNING)
    try:
        timers = Timers()
        now = [0.0]
        c = counters.Counters(60.0, clock=lambda: now[0], schedule=timers)
        c.add(counters.MISS)
        now[0] = 60.0
        timers.fire()
        cfg = Config(embed_url=URL, embed_model="bge-m3-q8_0-search", embed_spaces=(("bge-m3-q8_0-search", "bge-m3-q8_0"),))
        runtime.startup_log.info("%s", runtime.startup_line(cfg))
    finally:
        root.removeHandler(sink)
        root.setLevel(old)
    names = [(name, level) for name, level, _ in seen]
    assert names == [("xoxd_search.counters", logging.INFO), ("xoxd_search.startup", logging.INFO)]
    assert LINE.match(seen[0][2])


def test_the_startup_line_names_the_model_the_space_and_the_budget():
    cfg = Config(
        embed_url=URL,
        embed_model="bge-m3-q8_0-search",
        embed_spaces=(("bge-m3-q8_0-search", "bge-m3-q8_0"),),
        embed_request_budget=0.25,
    )
    assert runtime.startup_line(cfg) == (
        "embed model bge-m3-q8_0-search stores and reads vectors of space bge-m3-q8_0: "
        "embed_request_budget=0.250s embed_timeout=0.800s embed_max_inflight=1 "
        "semantic_threshold=0.08 embed_vector_ttl=900s counter_interval=60s"
    )
    # An id with no pair is its own space, and the line still says so.
    plain = runtime.startup_line(Config(embed_url=URL))
    assert plain.startswith("embed model bge-m3-q8_0 stores and reads vectors of space bge-m3-q8_0: ")
    assert runtime.startup_line(Config()).startswith("embed off: ")


def test_config_logs_the_startup_line_once_per_process(monkeypatch):
    lines: list[str] = []
    monkeypatch.setattr(runtime.startup_log, "info", lambda fmt, *a: lines.append(fmt % a))
    monkeypatch.setenv("XOXD_EMBED_URL", URL)
    monkeypatch.setenv("XOXD_EMBED_MODEL", "bge-m3-q8_0-search")
    monkeypatch.setenv("XOXD_EMBED_SPACES", "bge-m3-q8_0-search=bge-m3-q8_0")
    runtime.reset()
    try:
        runtime.config()
        runtime.config()
        runtime.config()
    finally:
        runtime.reset()
    assert len(lines) == 1
    assert lines[0].startswith("embed model bge-m3-q8_0-search stores and reads vectors of space bge-m3-q8_0: ")


def test_search_embeds_are_timed_and_skips_at_once_are_not():
    gw = FakeGateway({"rust async": axis(1), "async rust": axis(1, tilt=0.2, j=2)})
    cfg = Config(embed_url=URL)
    rc = cache.ResultCache(FakeDB(), EmbedClient(cfg, transport=gw), cfg, counters=counters.Counters(60.0, schedule=lambda s, fn: None))
    rc.store(cache.SearchParams("rust async", "general", "en", 1, 0), [{"url": "https://tokio.test"}], None)
    rc.lookup(cache.SearchParams("async rust", "general", "en", 1, 0))
    assert rc.counters._embed_calls == 2  # pylint: disable=protected-access
    # Inside a refusal window the client returns at once and asks no gateway.
    rc.embedder._refused_until = rc.embedder._clock() + 60  # pylint: disable=protected-access
    rc.lookup(cache.SearchParams("tokio", "general", "en", 1, 0))
    assert rc.counters._embed_calls == 2  # pylint: disable=protected-access
    assert rc.counters.snapshot()[counters.SKIP_REFUSED] == 1


def test_the_line_never_carries_query_text():
    c, now, lines, timers = make()
    gw = FakeGateway({"secret query words": axis(4)})
    cfg = Config(embed_url=URL)
    rc = cache.ResultCache(FakeDB(), EmbedClient(cfg, transport=gw), cfg, counters=c)
    rc.lookup(cache.SearchParams("secret query words", "general", "en", 1, 0))
    now[0] += 60.0
    timers.fire()
    assert len(lines) == 1 and LINE.match(lines[0])
    assert "secret" not in lines[0] and "[" not in lines[0]
    # The vector came in time and no row was near: the lookup ran and missed.
    assert " miss=1 " in lines[0] and "semantic_miss=1 " in lines[0] and "skip_late=0 " in lines[0]
