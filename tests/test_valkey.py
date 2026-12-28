# SPDX-License-Identifier: AGPL-3.0-or-later
"""A hung Valkey costs a search or a typeahead call about a second (TIN-9053).

A Valkey node that dies leaves its Service endpoint for some 40 to 50 seconds,
and a connect to it gets no answer. valkey-py 6.1.1 then waits its default 5
seconds on each connect and each read. searx/valkeydb.py gives the client a
1 second connect and read timeout, and after a failed reconnect it does not
dial again for a pause. Every caller treats a timeout as "Valkey unavailable".

valkey-py is not in the test environment. The stub below opens real sockets
with the timeouts it is given, as valkey-py does, against a peer that accepts
the TCP handshake and never answers.

No test reads the time of the host, which a busy machine stretches. These
waits are written down with their length, and a test says exactly which ones a
call may have:

- a connect or a read that ran into its timeout, and every sleep
- a wait on an event, a condition or a future that ran out
- a take of the dial lock that may wait, also when the lock is free

The file does not see a wait on any other lock, a thread's join, or a wait on
an event or a future that another thread ends.
"""

from __future__ import annotations

import importlib.util
import socket
import sys
import threading
import time
import types
import urllib.parse
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).absolute().parent))

from fakes import FakeDB  # noqa: E402

from xoxd_search import clients, runtime, suggest, vectors  # noqa: E402
from xoxd_search.config import Config  # noqa: E402

ROOT = Path(__file__).absolute().parents[1]
SEARX = ROOT / "third_party" / "searxng" / "searx"
# One read of a Valkey that hangs, at the default timeout.
READ = ("read", 1.0)
# Seconds a test waits for a thread that is stuck. Only a failing test waits so.
STUCK = 10


class Clock:
    """``time`` for the module under test. It moves only by the waits."""

    def __init__(self):
        self.now = 100.0
        self.waits: list[tuple[str, float]] = []

    def monotonic(self):
        return self.now

    def waited(self, kind, seconds):
        self.waits.append((kind, seconds))
        self.now += seconds

    def sleep(self, seconds):
        self.waited("sleep", seconds)


class DialLock:
    """``valkeydb._DIAL_LOCK``: the real lock, and a note of each take that
    may wait for another thread."""

    def __init__(self, lock, clock):
        self.lock, self.clock = lock, clock

    def acquire(self, blocking=True, timeout=-1):
        if blocking:
            self.clock.waits.append(("lock", timeout))
        return self.lock.acquire(blocking, timeout)

    def release(self):
        self.lock.release()

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *exc):
        self.release()


class HungPeer:
    """Accepts connections into the listen backlog and never answers."""

    def __init__(self):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(64)
        self.url = f"redis://127.0.0.1:{self.sock.getsockname()[1]}/0"

    def close(self):
        self.sock.close()


def _stub_valkey(clock):
    mod = types.ModuleType("valkey")
    exc = types.ModuleType("valkey.exceptions")

    class ValkeyError(Exception):
        pass

    class ConnectionError(ValkeyError):  # pylint: disable=redefined-builtin
        pass

    class TimeoutError(ValkeyError):  # pylint: disable=redefined-builtin
        pass

    exc.ValkeyError, exc.ConnectionError, exc.TimeoutError = ValkeyError, ConnectionError, TimeoutError

    class Valkey:
        """from_url and ping as valkey-py 6.1.1 has them, on real sockets."""

        made: list[dict] = []

        # valkey-py 6.1.1: from_url builds Connections whose socket_timeout
        # defaults to 5 and socket_connect_timeout to socket_timeout.
        def __init__(self, host, port, socket_timeout=5.0, socket_connect_timeout=None):
            self.host, self.port = host, port
            self.socket_timeout = socket_timeout
            self.socket_connect_timeout = socket_connect_timeout or socket_timeout

        @classmethod
        def from_url(cls, url, **kwargs):
            parts = urllib.parse.urlsplit(url)
            cls.made.append(dict(kwargs))
            return cls(parts.hostname, parts.port, **kwargs)

        def _round_trip(self, payload: bytes) -> bytes:
            try:
                sock = socket.create_connection((self.host, self.port), timeout=self.socket_connect_timeout)
            except socket.timeout as e:
                clock.waited("connect", self.socket_connect_timeout)
                raise TimeoutError("Timeout connecting to server") from e
            except OSError as e:
                raise ConnectionError(str(e)) from e
            with sock:
                sock.settimeout(self.socket_timeout)
                sock.sendall(payload)
                try:
                    return sock.recv(64)
                except socket.timeout as e:
                    clock.waited("read", sock.gettimeout())
                    raise TimeoutError("Timeout reading from socket") from e

        def ping(self):
            if not self._round_trip(b"*1\r\n$4\r\nPING\r\n").startswith(b"+PONG"):
                raise ConnectionError("no PONG")
            return True

        # Every command the fork sends, each one round trip to the peer.
        def _command(self, *args, **kwargs):
            self._round_trip(b"*1\r\n$4\r\nPING\r\n")
            raise ConnectionError("unexpected reply")

        get = set = setex = incr = expire = pfadd = pfcount = _command

        def get_connection_kwargs(self):
            return {"host": self.host, "port": self.port, "socket_timeout": self.socket_timeout}

    mod.Valkey = Valkey
    mod.exceptions = exc
    return mod


@pytest.fixture
def valkeydb(monkeypatch):
    """searx/valkeydb.py over the stub valkey and a stub searx."""
    clock = Clock()
    stub = _stub_valkey(clock)
    monkeypatch.setitem(sys.modules, "valkey", stub)
    monkeypatch.setitem(sys.modules, "valkey.exceptions", stub.exceptions)
    searx = types.ModuleType("searx")
    searx.SETTINGS = {}
    searx.get_setting = lambda name, default=None: searx.SETTINGS.get(name, default)
    monkeypatch.setitem(sys.modules, "searx", searx)
    for key in ("XOXD_VALKEY_CONNECT_TIMEOUT", "XOXD_VALKEY_TIMEOUT", "XOXD_VALKEY_RETRY_PAUSE"):
        monkeypatch.delenv(key, raising=False)
    runtime.reset()
    spec = importlib.util.spec_from_file_location("valkeydb_under_test", SEARX / "valkeydb.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.stub, mod.searx, mod.clock = stub, searx, clock
    # Its own clock, and every sleep of any module written down, not slept.
    monkeypatch.setattr(mod, "time", clock)
    monkeypatch.setattr(time, "sleep", clock.sleep)
    monkeypatch.setattr(mod, "_DIAL_LOCK", DialLock(mod._DIAL_LOCK, clock))
    # Event, Future and Queue wait on a Condition. False: the wait ran out.
    condition_wait = threading.Condition.wait

    def wait(self, timeout=None):
        got = condition_wait(self, timeout)
        if not got and timeout > 0:
            clock.waited("wait", timeout)
        return got

    monkeypatch.setattr(threading.Condition, "wait", wait)
    peer = HungPeer()
    mod.peer = peer
    yield mod
    peer.close()
    runtime.reset()


def waits_of(valkeydb, fn, *args, **kwargs):
    """What ``fn`` returns, and every wait it had."""
    before = len(valkeydb.clock.waits)
    out = fn(*args, **kwargs)
    return out, valkeydb.clock.waits[before:]


# --- the client and its timeouts ----------------------------------------------


def test_every_valkey_client_gets_a_one_second_connect_and_read_timeout(valkeydb):
    valkeydb._connect(valkeydb.peer.url)
    assert valkeydb.stub.Valkey.made[-1] == {"socket_connect_timeout": 1.0, "socket_timeout": 1.0}


def test_the_timeouts_and_the_pause_read_the_env():
    env = {"XOXD_VALKEY_CONNECT_TIMEOUT": "0.25", "XOXD_VALKEY_TIMEOUT": "0.5", "XOXD_VALKEY_RETRY_PAUSE": "0"}
    cfg = Config.from_env(env)
    assert (cfg.valkey_connect_timeout, cfg.valkey_timeout, cfg.valkey_retry_pause) == (0.25, 0.5, 0.0)
    cfg = Config.from_env({})
    assert (cfg.valkey_connect_timeout, cfg.valkey_timeout, cfg.valkey_retry_pause) == (1.0, 1.0, 5.0)
    # 0 would mean no timeout at all in the client.
    for key in ("XOXD_VALKEY_CONNECT_TIMEOUT", "XOXD_VALKEY_TIMEOUT"):
        with pytest.raises(ValueError, match=key):
            Config.from_env({key: "0"})
    with pytest.raises(ValueError, match="XOXD_VALKEY_RETRY_PAUSE"):
        Config.from_env({"XOXD_VALKEY_RETRY_PAUSE": "-1"})


def test_the_vendored_file_builds_its_one_client_with_the_timeouts():
    # The fork builds a Valkey client in one place. xoxd_search gets it from
    # searx.valkeydb.client() and builds none. The valkey_server engine has a
    # client of its own and is not in the settings.
    src = (SEARX / "valkeydb.py").read_text()
    assert "valkey.Valkey.from_url(valkey_url, **_timeouts())" in src
    for path in (ROOT / "xoxd_search").glob("*.py"):
        text = path.read_text()
        assert "from_url" not in text and "Valkey(" not in text, path.name


def test_a_hung_valkey_at_start_stays_inside_the_startup_probe(valkeydb):
    valkeydb.searx.SETTINGS["valkey.url"] = valkeydb.peer.url
    ok, waits = waits_of(valkeydb, valkeydb.initialize)
    assert ok is False and valkeydb._CLIENT is None
    # Five tries, each one read that times out after 1 second, with the retry
    # delay between two tries and no other wait.
    delay = ("sleep", valkeydb._RETRY_DELAY)
    assert waits == [READ, delay, READ, delay, READ, delay, READ, delay, READ]
    made = valkeydb.stub.Valkey.made
    assert made == [{"socket_connect_timeout": 1.0, "socket_timeout": 1.0}] * 5
    # Worst case with these tries: each one waits a full connect and a full
    # read. The startup probe allows 180 seconds.
    worst = sum(sum(timeouts.values()) for timeouts in made) + 4 * valkeydb._RETRY_DELAY
    assert worst <= 20 < 180


def test_a_valkey_that_hangs_costs_one_call_a_bounded_wait_then_none(valkeydb, monkeypatch):
    monkeypatch.setenv("XOXD_VALKEY_RETRY_PAUSE", "0.5")
    runtime.reset()
    valkeydb._VALKEY_URL = valkeydb.peer.url
    valkeydb._CLIENT = valkeydb.stub.Valkey.from_url(valkeydb.peer.url, **valkeydb._timeouts())
    # The ping of the old client times out, then the reconnect's ping does.
    assert waits_of(valkeydb, valkeydb.client) == (None, [READ, READ])
    # Inside the pause no call dials Valkey.
    made = len(valkeydb.stub.Valkey.made)
    valkeydb.clock.now += 0.4
    assert waits_of(valkeydb, valkeydb.client) == (None, [])
    assert len(valkeydb.stub.Valkey.made) == made
    # After it, the next call tries again, once.
    valkeydb.clock.now += 0.2
    assert waits_of(valkeydb, valkeydb.client) == (None, [READ])
    assert len(valkeydb.stub.Valkey.made) == made + 1


def test_a_refused_connection_is_unavailable_too(valkeydb):
    free = socket.socket()
    free.bind(("127.0.0.1", 0))
    url = f"redis://127.0.0.1:{free.getsockname()[1]}/0"
    free.close()  # nothing listens there now
    assert valkeydb._connect(url) is False and valkeydb._CLIENT is None


# --- the callers fail open on a timeout ----------------------------------------


def hung_client(valkeydb):
    """A client that passed its ping, then Valkey hung."""
    return valkeydb.stub.Valkey.from_url(valkeydb.peer.url, **valkeydb._timeouts())


def test_suggest_without_valkey_answers_at_once(valkeydb):
    # /suggest: client() is None, so no rate limit and no Valkey list.
    valkeydb._VALKEY_URL = valkeydb.peer.url
    valkeydb._PAUSED_UNTIL = valkeydb.clock.now + 60
    valkey, waits = waits_of(valkeydb, valkeydb.client)
    assert valkey is None and waits == [] and valkeydb.stub.Valkey.made == []
    assert runtime.suggest_allowed(valkey, "203.0.113.7") is False
    assert suggest.Suggester(Config(), pool=FakeDB(), valkey=valkey).suggest("rust", "en") == []


def test_the_rate_limit_and_the_asker_count_fail_inside_one_timeout(valkeydb):
    vk = hung_client(valkeydb)
    limiter = clients.RateLimiter(vk, per_minute=60)
    assert waits_of(valkeydb, limiter.allow, "203.0.113.7") == (False, [READ])
    counter = clients.ClientCounter(vk)
    assert waits_of(valkeydb, counter.record, "rust async", "203.0.113.7") == (None, [READ])
    assert waits_of(valkeydb, counter.counts, ["rust async", "rust book"]) == ([0, 0], [READ])


def test_the_query_vector_cache_fails_open_inside_one_timeout(valkeydb):
    cache = vectors.VectorCache(hung_client(valkeydb), "bge-m3-q8_0", 1024, ttl=900)
    assert waits_of(valkeydb, cache.get, "rust async") == (None, [READ])
    assert waits_of(valkeydb, cache.put, "rust async", [0.0] * 1024) == (None, [READ])


def test_the_autocompleter_merge_returns_the_backend_list_when_valkey_hangs(valkeydb):
    # /autocompleter with a client that hung after its ping: the merged list
    # skips the Valkey list and still has the autocomplete backend's words.
    s = suggest.Suggester(Config(), pool=FakeDB(), valkey=hung_client(valkeydb))
    backend = ["rust lang", "rust book"]
    # The Valkey get and the Valkey setex. No source asks Valkey in between.
    got = waits_of(valkeydb, s.suggest, "rust", "en", 0, upstream=lambda text, locale: backend)
    assert got == (backend, [READ, READ])


# --- a Valkey outage never breaks a page (TIN-9053) -----------------------------
#
# A reviewer ran the app with Valkey unreachable: GET /healthz answered 200 OK
# while /, /preferences, /search and every other rendered page answered 500 at
# searx/botdetection/link_token.py line 150, a .get on a None client. The
# tests below pin each fix on the vendored files with stand-ins, since Flask
# is not in the test environment. The PR body carries the route tables from a
# run of the image's own code.

import ast  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402

from fakes import FakeGateway, FakeValkey, ReadOnlyValkey, axis  # noqa: E402

from xoxd_search import cache  # noqa: E402
from xoxd_search.embed import EmbedClient  # noqa: E402

WEBAPP = (SEARX / "webapp.py").read_text()


def _load(monkeypatch, name: str, path: Path) -> types.ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, mod)
    spec.loader.exec_module(mod)
    return mod


def _link_token(monkeypatch, valkeydb, get_client):
    """searx/botdetection/link_token.py over stand-ins for its package."""
    pkg = types.ModuleType("searx.botdetection")
    pkg.__path__ = []
    helpers = types.ModuleType("searx.botdetection._helpers")
    helpers.logger = logging.getLogger("botdetection-under-test")
    helpers.get_network = lambda ip, cfg: __import__("ipaddress").ip_network(f"{ip}/32")
    config = types.ModuleType("searx.botdetection.config")
    config.get_global_cfg = lambda: {}
    bvdb = types.ModuleType("searx.botdetection.valkeydb")
    bvdb.get_valkey_client = get_client
    valkeylib = types.ModuleType("searx.valkeylib")
    valkeylib.secret_hash = lambda text: "h" + str(len(text))
    flask = types.ModuleType("flask")
    flask.Request = object
    for name, mod in {
        "searx.botdetection": pkg,
        "searx.botdetection._helpers": helpers,
        "searx.botdetection.config": config,
        "searx.botdetection.valkeydb": bvdb,
        "searx.valkeylib": valkeylib,
        "flask": flask,
    }.items():
        monkeypatch.setitem(sys.modules, name, mod)
    return _load(monkeypatch, "searx.botdetection.link_token", SEARX / "botdetection" / "link_token.py")


class _Request:
    remote_addr = "203.0.113.7"
    headers = {"Accept-Language": "en", "User-Agent": "test"}


class _Answering(FakeValkey):
    """FakeValkey with the ping and the set(ex=) that botdetection sends."""

    def ping(self):
        return True

    def set(self, key, value, ex=None, nx=False):
        if ex is not None:
            self.expiries[key] = ex
        return super().set(key, value, nx=nx)


class _Raising:
    """A client that passed its ping, then fails every command."""

    def __init__(self, exc=ConnectionError("valkey down")):
        self.exc = exc
        self.calls = 0

    def _fail(self, *args, **kwargs):
        self.calls += 1
        raise self.exc

    get = set = setex = delete = ping = _fail


def test_every_page_gets_the_fixed_token_without_valkey(valkeydb, monkeypatch):
    lt = _link_token(monkeypatch, valkeydb, lambda: None)
    assert lt.get_token() == lt.NO_DB_TOKEN == "12345678"
    # The CSS ping and the suspicion check fail open.
    assert lt.ping(_Request(), "12345678") is None
    assert lt.is_suspicious(__import__("ipaddress").ip_network("203.0.113.7/32"), _Request(), True) is False


def test_a_valkey_that_fails_after_its_ping_still_gives_a_token(valkeydb, monkeypatch):
    broken = _Raising()
    lt = _link_token(monkeypatch, valkeydb, lambda: broken)
    assert lt.get_token() == "12345678"
    assert lt.ping(_Request(), "12345678") is None
    assert lt.is_suspicious(__import__("ipaddress").ip_network("203.0.113.7/32"), _Request(), True) is False
    # get_token twice (once inside ping's token check), ping's set, the check's get.
    assert broken.calls == 4


def test_a_hung_valkey_costs_the_token_one_timeout(valkeydb, monkeypatch):
    vk = hung_client(valkeydb)
    lt = _link_token(monkeypatch, valkeydb, lambda: vk)
    assert waits_of(valkeydb, lt.get_token) == ("12345678", [READ])


def test_the_token_comes_from_valkey_when_it_answers(valkeydb, monkeypatch):
    fake = _Answering()
    lt = _link_token(monkeypatch, valkeydb, lambda: fake)
    token = lt.get_token()
    assert len(token) == 16 and token != "12345678"
    assert lt.get_token() == token


def _botdetection_valkeydb(monkeypatch, valkeydb):
    valkeydb.searx.valkeydb = valkeydb
    return _load(monkeypatch, "botdetection_valkeydb_under_test", SEARX / "botdetection" / "valkeydb.py")


def test_botdetection_takes_the_shared_client_and_its_pause(valkeydb, monkeypatch):
    bvdb = _botdetection_valkeydb(monkeypatch, valkeydb)
    # The client botdetection got at init hangs. Upstream pinged it on every
    # page, a full timeout each. It now asks searx.valkeydb, which pauses.
    bvdb.set_valkey_client(hung_client(valkeydb))
    valkeydb._VALKEY_URL = valkeydb.peer.url
    valkeydb._PAUSED_UNTIL = valkeydb.clock.now + 60
    made = len(valkeydb.stub.Valkey.made)
    assert waits_of(valkeydb, bvdb.get_valkey_client) == (None, [])
    assert len(valkeydb.stub.Valkey.made) == made
    fake = _Answering()
    valkeydb._CLIENT = fake
    assert bvdb.get_valkey_client() is fake


def test_botdetection_without_a_valkey_url_uses_its_own_client(valkeydb, monkeypatch):
    bvdb = _botdetection_valkeydb(monkeypatch, valkeydb)
    valkeydb._VALKEY_URL = None
    assert bvdb.get_valkey_client() is None
    fake = _Answering()
    bvdb.set_valkey_client(fake)
    assert bvdb.get_valkey_client() is fake
    bvdb.set_valkey_client(_Raising(AttributeError("gone")))
    assert bvdb.get_valkey_client() is None


def test_the_rate_limit_fails_open_without_valkey():
    src = (SEARX / "botdetection" / "ip_limit.py").read_text()
    body = src[src.index("def filter_request(") :]
    guard = body.index("if valkey_client is None:\n")
    assert body.index("valkey_client = valkeydb.get_valkey_client()") < guard < body.index("incr_sliding_window(")
    assert body[guard:].split("\n")[2].strip() == "return None"


def test_render_still_reads_the_link_token():
    # Every rendered page, the 404 page included, goes through this line.
    assert "kwargs['link_token'] = link_token.get_token()" in WEBAPP


# --- searx/valkeydb.py: an atomic connect -----------------------------------------


class _Client:
    def __init__(self, on_ping=None):
        self.on_ping = on_ping

    def ping(self):
        if self.on_ping:
            self.on_ping()
        return True

    def get_connection_kwargs(self):
        return {"host": "valkey", "password": "secret"}


def test_a_connect_publishes_only_a_client_that_answered(valkeydb, monkeypatch):
    valkeydb._VALKEY_URL = valkeydb.peer.url

    # Another thread's timeout clears the global while this connect pings.
    def cleared():
        valkeydb._CLIENT = None

    fresh = _Client(on_ping=cleared)
    monkeypatch.setattr(valkeydb.valkey.Valkey, "from_url", classmethod(lambda cls, url, **kw: fresh))
    assert valkeydb.client() is fresh
    assert valkeydb._CLIENT is fresh


def test_client_returns_the_client_it_pinged_not_a_second_read(valkeydb):
    def cleared():
        valkeydb._CLIENT = None

    current = _Client(on_ping=cleared)
    valkeydb._CLIENT = current
    assert valkeydb.client() is current


def test_any_error_while_connecting_counts_as_unavailable(valkeydb, monkeypatch):
    monkeypatch.setenv("XOXD_VALKEY_RETRY_PAUSE", "30")
    runtime.reset()
    valkeydb._VALKEY_URL = valkeydb.peer.url

    def broken(cls, url, **kw):
        raise AttributeError("'NoneType' object has no attribute 'ping'")

    monkeypatch.setattr(valkeydb.valkey.Valkey, "from_url", classmethod(broken))
    assert valkeydb.client() is None
    assert valkeydb._PAUSED_UNTIL == valkeydb.clock.now + 30
    # A failed connect leaves a client another thread published.
    other = _Client()
    valkeydb._CLIENT = other
    assert valkeydb._connect(valkeydb.peer.url) is False and valkeydb._CLIENT is other
    # A ping that raises anything drops the client.
    valkeydb._CLIENT = _Raising(AttributeError("x"))
    valkeydb._PAUSED_UNTIL = valkeydb.clock.now + 60
    assert valkeydb.client() is None and valkeydb._CLIENT is None


def test_one_thread_dials_and_the_others_do_not_wait(valkeydb, monkeypatch):
    valkeydb._VALKEY_URL = valkeydb.peer.url
    dialled, answered = [], []
    pinging, answer = threading.Event(), threading.Event()

    def hold():
        pinging.set()
        answered.append(answer.wait(STUCK))

    def slow(cls, url, **kw):
        dialled.append(url)
        return _Client(on_ping=hold)

    monkeypatch.setattr(valkeydb.valkey.Valkey, "from_url", classmethod(slow))
    first = threading.Thread(target=valkeydb.client)
    first.start()
    assert pinging.wait(STUCK)
    # The first thread's ping has no answer until this one is back.
    got = waits_of(valkeydb, valkeydb.client)
    before = list(answered)
    answer.set()
    first.join()
    assert got == (None, []) and before == [] and answered == [True]
    assert len(dialled) == 1 and valkeydb._CLIENT is not None


# --- the vector cache follows the client ------------------------------------------


def _cache_with_vectors():
    cfg = Config(embed_url="https://models.test/v1/embeddings")
    gw = FakeGateway({"rust async": axis(3), "rust book": axis(4)})
    return cache.ResultCache(FakeDB(), EmbedClient(cfg, transport=gw), cfg), gw


def test_the_vector_cache_drops_a_dead_client(valkeydb):
    rc, gw = _cache_with_vectors()
    vk = hung_client(valkeydb)
    rc.use_valkey(vk)
    assert rc.vectors is not None and rc.vectors.valkey is vk
    # client() is None during the outage and its retry pause.
    rc.use_valkey(None)
    assert rc.vectors is None
    found, waits = waits_of(valkeydb, rc.lookup, cache.SearchParams("rust async", "general", "en", 1, 0))
    assert found.embedding is not None and waits == []
    assert len(gw.requests) == 1


def test_an_outage_costs_a_search_nothing_after_the_first_failure(valkeydb, monkeypatch):
    # What pg_cache.pre_search does on each search: client(), then use_valkey.
    monkeypatch.setenv("XOXD_VALKEY_RETRY_PAUSE", "30")
    runtime.reset()
    rc, _gw = _cache_with_vectors()
    valkeydb._VALKEY_URL = valkeydb.peer.url
    valkeydb._CLIENT = hung_client(valkeydb)
    rc.use_valkey(valkeydb._CLIENT)
    # First search: the ping and one reconnect time out.
    vk, waits = waits_of(valkeydb, valkeydb.client)
    assert vk is None and waits == [READ, READ]
    rc.use_valkey(vk)
    _, waits = waits_of(valkeydb, rc.lookup, cache.SearchParams("rust async", "general", "en", 1, 0))
    assert waits == []
    # Every later search in the pause: no dial, no vector get or setex.
    for q in ("rust book", "rust async"):
        assert waits_of(valkeydb, valkeydb.client) == (None, [])
        rc.use_valkey(None)
        _, waits = waits_of(valkeydb, rc.lookup, cache.SearchParams(q, "general", "en", 2, 0))
        assert waits == []


def test_the_vector_cache_comes_back_with_valkey():
    rc, gw = _cache_with_vectors()
    rc.use_valkey(None)
    assert rc.vectors is None
    fake = FakeValkey()
    rc.use_valkey(fake)
    assert rc.vectors is not None and rc.vectors.valkey is fake
    rc.lookup(cache.SearchParams("rust async", "general", "en", 1, 0))
    assert len(fake.data) == 1


# --- /readyz ----------------------------------------------------------------------


def _view(name: str, names: dict):
    """A function's own source from webapp.py, without its decorators."""
    tree = ast.parse(WEBAPP)
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
    node.decorator_list = []
    namespace = dict(names)
    exec(compile(ast.Module(body=[node], type_ignores=[]), "webapp.py", "exec"), namespace)
    return namespace[name]


class _Response:
    """Flask's Response as the views use it."""

    def __init__(self, body, status=200, mimetype=None, headers=None):
        self.body, self.status, self.mimetype = body, status, mimetype
        self.headers = dict(headers or {})

    def __getitem__(self, key):
        return getattr(self, key)


_response = _Response


def test_readyz_is_ok_when_the_home_page_renders():
    readyz = _view(
        "readyz",
        {
            "_render_index": lambda: "<!DOCTYPE html><html><body>stage</body></html>",
            "Response": _response,
            "logger": logging.getLogger("t"),
        },
    )
    resp = readyz()
    assert resp["status"] == 200 and resp["body"] == "OK" and resp["mimetype"] == "text/plain"
    assert resp["headers"] == {"Cache-Control": "no-store"}


def test_readyz_is_503_when_the_home_page_fails():
    def broken():
        raise AttributeError("'NoneType' object has no attribute 'get'")

    readyz = _view("readyz", {"_render_index": broken, "Response": _response, "logger": logging.getLogger("t")})
    resp = readyz()
    assert resp["status"] == 503 and resp["body"] == "NOT READY AttributeError"
    empty = _view("readyz", {"_render_index": lambda: "", "Response": _response, "logger": logging.getLogger("t")})
    assert empty()["status"] == 503


def test_readyz_renders_what_the_home_page_renders_and_healthz_stays_cheap():
    tree = ast.parse(WEBAPP)
    fns = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    src = {name: ast.get_source_segment(WEBAPP, fn) for name, fn in fns.items()}
    assert "return _render_index()" in src["index"]
    assert "'index.html'" in src["_render_index"]
    assert "@app.route('/readyz', methods=['GET'])\ndef readyz():" in WEBAPP
    assert "_render_index()" in src["readyz"]
    # Neither starts a search or touches the cache or an engine.
    for name in ("readyz", "_render_index"):
        for word in ("Search", "search_autocomplete", "xoxd_runtime", "engines", "result_cache"):
            assert word not in src[name].split('"""')[-1], (name, word)
    health = src["health"]
    assert "@app.route('/healthz', methods=['GET'])\ndef health():" in WEBAPP
    assert health.rstrip().endswith("return Response('OK', mimetype='text/plain')")


def _limiter_filter():
    """searx.limiter.filter_request and HEALTH_PATHS from the vendored file,
    with stand-ins for the config and the network. Any request that is not
    let through at the health check reaches ``is_link_local`` and raises."""
    src = (SEARX / "limiter.py").read_text()
    tree = ast.parse(src)
    keep = [
        n
        for n in tree.body
        if (isinstance(n, ast.FunctionDef) and n.name == "filter_request")
        or (isinstance(n, ast.Assign) and any(getattr(t, "id", "") == "HEALTH_PATHS" for t in n.targets))
    ]
    assert len(keep) == 2

    class Reached(Exception):
        pass

    class Network:
        @property
        def is_link_local(self):
            raise Reached

    names = {
        "SXNG_Request": object,
        "werkzeug": types.SimpleNamespace(Response=object),
        "get_cfg": lambda: object(),
        "ip_address": lambda addr: addr,
        "get_network": lambda ip, cfg: Network(),
    }
    exec(compile(ast.Module(body=keep, type_ignores=[]), "limiter.py", "exec"), names)
    return names["filter_request"], names["HEALTH_PATHS"], Reached


@pytest.mark.parametrize("path", ["/healthz", "/readyz"])
def test_the_limiter_lets_the_health_paths_pass(path):
    # The Cloudflare load balancer monitor polls GET /readyz with no browser
    # headers, so the limiter's header checks must not answer it.
    filter_request, health_paths, _ = _limiter_filter()
    assert health_paths == ("/healthz", "/readyz")
    request = types.SimpleNamespace(path=path, remote_addr="198.51.100.9")
    assert filter_request(request) is None


@pytest.mark.parametrize("path", ["/", "/search", "/readyz/x", "/healthz2"])
def test_the_limiter_checks_every_other_path(path):
    filter_request, _, reached = _limiter_filter()
    with pytest.raises(reached):
        filter_request(types.SimpleNamespace(path=path, remote_addr="198.51.100.9"))


def test_agents_documents_the_ready_path():
    agents = (ROOT / "AGENTS.md").read_text()
    section = agents[agents.index("## Health paths") :]
    for text in ("`GET /readyz`", "200", "`OK`", "503", "`GET /healthz`"):
        assert text in section, text


# --- the typeahead answers with no words, never a 500 ------------------------------


def _autocomplete_fn(backends):
    src = (SEARX / "autocomplete.py").read_text()

    class HTTPError(Exception):
        pass

    class SearxEngineResponseException(Exception):
        pass

    names = {
        "backends": backends,
        "HTTPError": HTTPError,
        "SearxEngineResponseException": SearxEngineResponseException,
        "logging": logging,
    }
    tree = ast.parse(src)
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "search_autocomplete")
    exec(compile(ast.Module(body=[node], type_ignores=[]), "autocomplete.py", "exec"), names)
    return names["search_autocomplete"], HTTPError


def test_a_backend_whose_engine_is_missing_gives_no_words():
    engines = {}

    def duckduckgo(query, sxng_locale):
        return engines["duckduckgo"].traits  # the standby's KeyError

    def broken(query, sxng_locale):
        raise ValueError("bad JSON")

    fn, http_error = _autocomplete_fn({"duckduckgo": duckduckgo, "broken": broken, "ok": lambda q, loc: ["a"]})

    def refused(query, sxng_locale):
        raise http_error("503")

    fn2, _ = _autocomplete_fn({"refused": refused})
    assert fn("duckduckgo", "te", "en") == []
    assert fn("broken", "te", "en") == []
    assert fn("nope", "te", "en") == []
    assert fn("ok", "te", "en") == ["a"]
    assert fn2("refused", "te", "en") == []


class _Prefs:
    def __init__(self, values):
        self.values = values
        self.engines = types.SimpleNamespace(get_disabled=lambda: [])

    def get_value(self, key):
        return self.values.get(key)


class _RawTextQuery:
    def __init__(self, text, disabled):
        self.text = text
        self.autocomplete_list = []

    def getQuery(self):
        return self.text

    def changeQuery(self, text):
        self.text = text
        return self

    def getFullQuery(self):
        return self.text


def _typeahead_names(runtime_stub, backend=None):
    args = {"q": "te"}
    request = types.SimpleNamespace(
        args=args,
        form=args,
        headers={},
        remote_addr="203.0.113.7",
        preferences=_Prefs({"autocomplete": "duckduckgo", "language": "en", "safesearch": "0"}),
    )
    searx_mod = types.SimpleNamespace(
        valkeydb=types.SimpleNamespace(client=lambda: FakeValkey()),
        answerers=types.SimpleNamespace(STORAGE=types.SimpleNamespace(ask=lambda text: [])),
    )
    return {
        "sxng_request": request,
        "searx": searx_mod,
        "xoxd_runtime": runtime_stub,
        "xoxd_opensearch_reply": lambda text, items: json.dumps([text, items]),
        "Response": _response,
        "RawTextQuery": _RawTextQuery,
        "Answer": type("Answer", (), {}),
        "search_autocomplete": backend or (lambda name, text, locale: []),
        "json": json,
        "logger": logging.getLogger("t"),
    }


class _BrokenRuntime:
    """The fork's typeahead raising, as a broken backend or Valkey can."""

    @staticmethod
    def suggest_allowed(valkey, client):
        return True

    @staticmethod
    def suggester(valkey):
        raise KeyError("duckduckgo")

    @staticmethod
    def config():
        return types.SimpleNamespace(suggest_enabled=True)


def test_autocompleter_answers_an_empty_list_when_the_typeahead_raises():
    resp = _view("autocompleter", _typeahead_names(_BrokenRuntime))()
    assert resp["status"] == 200
    assert json.loads(resp["body"])[1] == []


def test_autocompleter_answers_an_empty_list_when_the_backend_raises():
    class NoValkey(_BrokenRuntime):
        @staticmethod
        def suggest_allowed(valkey, client):
            return False

    def backend(name, text, locale):
        raise KeyError("duckduckgo")

    resp = _view("autocompleter", _typeahead_names(NoValkey, backend))()
    assert resp["status"] == 200 and json.loads(resp["body"])[1] == []


def test_suggest_answers_when_valkey_refuses_writes():
    # TIN-9053: with Valkey refusing writes the rate limit's INCR failed and
    # /suggest answered 429. It now answers 200 with the typeahead's words.
    class Runtime(_BrokenRuntime):
        @staticmethod
        def suggest_allowed(valkey, client):
            return clients.RateLimiter(valkey, 60, clients.ClientCounter(valkey)).allow(client)

        @staticmethod
        def suggester(valkey):
            return types.SimpleNamespace(suggest=lambda text, locale, safesearch: ["test", "tea"])

    names = _typeahead_names(Runtime)
    names["searx"].valkeydb.client = lambda: ReadOnlyValkey()
    resp = _view("suggest", names)()
    assert resp["status"] == 200
    assert json.loads(resp["body"]) == ["te", ["test", "tea"]]


def test_suggest_answers_an_empty_list_when_the_typeahead_raises():
    resp = _view("suggest", _typeahead_names(_BrokenRuntime))()
    assert resp["status"] == 200 and json.loads(resp["body"]) == ["te", []]
