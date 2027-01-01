# SPDX-License-Identifier: AGPL-3.0-or-later
"""The MCP server of mcp-server/ against a fake site on loopback (TIN-8889).

The server runs as a person runs it, as a subprocess, by stdio and by HTTP.
Limits and refusals are also asked of the module itself. Nothing here uses the
network beyond loopback.
"""

from __future__ import annotations

import concurrent.futures
import contextlib
import gzip
import hashlib
import http.client
import http.server
import importlib.util
import json
import os
import re
import socket
import ssl
import subprocess
import sys
import threading
import time
import tomllib
import urllib.parse
from pathlib import Path

import pytest

HERE = Path(__file__).absolute().parents[1] / "mcp-server"
SERVER = HERE / "great_falls_search_mcp.py"
# The shared contract of TIN-8889. The site holds the same object.
CONTRACT = "ab0fb97959ffa44f3659dfb880091ef873ff3814e77440722b54eddba21b6645"
SECRET = "zanzibar teapot"

spec = importlib.util.spec_from_file_location("great_falls_search_mcp", SERVER)
mcp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mcp)


WEB = {
    "query": "x",
    "results": [
        {"title": "T" * 500, "url": "https://example.org/a", "content": "S" * 900, "category": "general",
         "engines": ["bing", "mojeek"], "publishedDate": "2026-12-31T00:00:00", "template": "default.html"},
        {"title": "no address", "url": "javascript:alert(1)", "content": ""},
        {"title": "A\u202emoose\x00\n two", "url": "https://example.org/b", "content": None, "category": "images",
         "engines": ["flickr"], "publishedDate": None, "template": "images.html",
         "img_src": "https://example.org/b.jpg"},
    ],
    "answers": [{"answer": "42", "url": None}, {"translations": []}],
    "corrections": ["moose"],
    "infoboxes": [{"infobox": "Moose", "content": "M" * 900, "id": "https://example.org/moose", "urls": []}] * 5,
    "suggestions": [f"s{n}" for n in range(20)],
    "unresponsive_engines": [["brave", "timeout"]],
}
ITEM = {
    "kind": "event", "title": "Story time", "url": "https://example.org/e", "source": "lib", "source_title": "Library",
    "snippet": "For children", "place": "Lewiston", "starts_at": "2027-01-02T10:00:00-05:00", "ends_at": None,
    "all_day": False, "match": "strong", "in_asked_days": True,
}
LOCAL = {
    "version": 1, "query": "x", "read_as": "x", "area": "Lewiston-Auburn, Maine", "elsewhere": False,
    "generated_at": "2027-01-01T15:31:54+00:00",
    "items": [ITEM, {**ITEM, "kind": "news", "snippet": "A summary"}, {"kind": "tool", "title": "Drill"}],
}
STATUS = {
    "generated_at": "2027-01-01T15:31:54+00:00", "ok": False, "failing": ["b"], "empty": [],
    "sources": [
        {"source": "a", "title": "A", "enabled": True, "last_success": "2027-01-01T15:10:00+00:00", "items": 3,
         "failures": 0, "error": None, "stale": False},
        {"source": "b", "title": "B", "enabled": False, "last_success": None, "failures": 2,
         "error": "upstream words", "stale": True},
    ],
}
GOOD = {
    "/search": WEB,
    "/local/search.json": LOCAL,
    "/autocompleter": ["cord", ["cordless drill", "cordless vacuum"], [], [], {}],
    "/local/status.json": STATUS,
}


class FakeSite:
    """Answers from ``routes``: an object as JSON, or (status, headers, body bytes)."""

    def __init__(self):
        self.routes = dict(GOOD)
        self.asked: list[tuple[str, dict, dict]] = []
        self.delay = 0.0
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                parts = urllib.parse.urlsplit(self.path)
                outer.asked.append((parts.path, dict(urllib.parse.parse_qsl(parts.query)), dict(self.headers)))
                time.sleep(outer.delay)
                route = outer.routes.get(parts.path, (404, {}, b"<html>"))
                status, headers, body = (
                    route if isinstance(route, tuple) else (200, {}, json.dumps(route).encode())
                )
                with contextlib.suppress(OSError):
                    self.send_response(status)
                    for name, value in headers.items():
                        self.send_header(name, value)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

            def log_message(self, *_args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture(autouse=True)
def no_proxy(monkeypatch):
    for name in ("http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def fake():
    site = FakeSite()
    yield site
    site.close()


@pytest.fixture
def site(fake):
    return mcp.Site(fake.url)


def environment(fake, **more):
    return {**os.environ, "GREAT_FALLS_SEARCH_URL": fake.url, **more}


def rpc(method, params=None, ident=1):
    return {"jsonrpc": "2.0", "id": ident, "method": method, **({} if params is None else {"params": params})}


def call(name, ident=1, **arguments):
    return rpc("tools/call", {"name": name, "arguments": arguments}, ident)


def ask(site, name, **arguments):
    """The object a tool returns, asked of the module. Both forms of it must agree."""
    result = mcp.call_tool(site, {"name": name, "arguments": arguments})
    assert result["isError"] is False, result
    (item,) = result["content"]
    assert item["type"] == "text" and json.loads(item["text"]) == result["structuredContent"]
    return result["structuredContent"]


def refusal(site, name, **arguments):
    result = mcp.call_tool(site, {"name": name, "arguments": arguments})
    assert result["isError"] is True and "structuredContent" not in result
    return result["content"][0]["text"]


def stdio(fake, *lines, **more):
    """Every answer to ``lines`` by id, with stderr. Stdout must hold JSON-RPC and nothing else."""
    raw = b"".join((line if isinstance(line, bytes) else json.dumps(line).encode()) + b"\n" for line in lines)
    done = subprocess.run([sys.executable, "-I", str(SERVER)], input=raw, capture_output=True, timeout=60,
                          env=environment(fake, **more), check=True)
    answers = [json.loads(line) for line in done.stdout.splitlines()]
    assert all(answer["jsonrpc"] == "2.0" and ("result" in answer) != ("error" in answer) for answer in answers)
    return answers, done.stderr.decode()


@contextlib.contextmanager
def http_server(fake, *arguments, where="127.0.0.1:0"):
    process = subprocess.Popen([sys.executable, "-I", str(SERVER), "--http", where, *arguments],
                               stderr=subprocess.PIPE, env=environment(fake), text=True)
    try:
        process.port = int(re.search(r"port (\d+)", process.stderr.readline()).group(1))
        yield process
    finally:
        process.terminate()
        process.rest = process.stderr.read()
        process.stderr.close()
        process.wait(timeout=20)


def send(port, method="POST", path="/mcp", body=None, **headers):
    link = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    try:
        raw = body if body is None or isinstance(body, bytes) else json.dumps(body).encode()
        link.request(method, path, raw, {name.replace("_", "-"): value for name, value in headers.items()})
        answer = link.getresponse()
        text = answer.read()
        return answer.status, (json.loads(text) if text else None), answer.headers
    finally:
        link.close()


# The contract


def test_tools_json_is_the_shared_contract():
    found = json.loads((HERE / "tools.json").read_text())
    raw = json.dumps(found, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    assert hashlib.sha256(raw.encode()).hexdigest() == CONTRACT


def test_the_server_lists_tools_json():
    listed = mcp.dispatch(None, "tools/list", None)["tools"]
    assert all(tool.pop("annotations") == {"readOnlyHint": True, "openWorldHint": True} for tool in listed)
    assert listed == json.loads((HERE / "tools.json").read_text())["tools"]
    assert set(mcp.CALLS) == {tool["name"] for tool in listed}


def test_the_package_matches_the_file():
    project = tomllib.loads((HERE / "pyproject.toml").read_text())["project"]
    assert project["version"] == mcp.VERSION
    assert project["dependencies"] == []
    assert project["license"] == "AGPL-3.0-or-later" and project["license-files"] == ["LICENSE"]
    # A build of the folder cannot reach the file above it, so the folder holds a copy.
    assert (HERE / "LICENSE").read_bytes() == (HERE.parent / "LICENSE").read_bytes()
    assert project["scripts"] == {"great-falls-search-mcp": "great_falls_search_mcp:main"}


def test_the_file_imports_the_standard_library_alone():
    names = re.findall(r"^(?:import|from) ([a-z_]+)", SERVER.read_text(), re.M)
    assert names and set(names) <= set(sys.stdlib_module_names)


# Both transports


CALLS = [
    call("search_web", 11, query=SECRET, page=1.0),
    call("search_local", 12, query=SECRET),
    call("suggest_queries", 13, query=SECRET),
    call("local_sources", 14),
]


def check_calls(answers):
    for ident in (11, 12, 13, 14):
        result = answers[ident]["result"]
        assert result["isError"] is False
        assert result["structuredContent"]["notice"] == mcp.NOTICE
        assert json.loads(result["content"][0]["text"]) == result["structuredContent"]


def test_stdio_from_initialize_to_each_call(fake):
    answers, err = stdio(
        fake,
        rpc("server/discover", {}, 1),
        rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {}}, 2),
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        rpc("ping", ident="three"),
        rpc("tools/list", ident=4),
        *CALLS,
        b"",
        b"{not json",
        [rpc("ping", ident=5)],
        rpc("ping", ident=None),
        {"jsonrpc": "2.0", "method": "tools/call", "params": CALLS[0]["params"]},
        rpc("tools/call", {"name": "no_such_tool"}, 6),
    )
    by_id = {answer["id"]: answer for answer in answers if answer["id"] is not None}
    assert by_id[1]["error"]["code"] == -32601
    first = by_id[2]["result"]
    assert first["protocolVersion"] == "2025-06-18"
    assert first["capabilities"] == {"tools": {}}
    assert first["serverInfo"]["name"] == "great-falls-search"
    assert first["serverInfo"]["websiteUrl"] == "https://github.com/xoxd-ai/xoxd-search"
    assert mcp.NOTICE in first["instructions"] and mcp.SOURCE in first["instructions"]
    assert by_id["three"]["result"] == {}
    assert len(by_id[4]["result"]["tools"]) == 4
    check_calls(by_id)
    assert by_id[6]["error"]["code"] == -32602
    assert [a["error"]["code"] for a in answers if a["id"] is None] == [-32700, -32600, -32600]
    assert len(answers) == 12
    # The notification ran nothing: one request to the site for each call with an id.
    assert len(fake.asked) == 4
    assert "zanzibar" not in err and "teapot" not in err


def test_http_from_initialize_to_each_call(fake):
    with http_server(fake) as server:
        status, answer, headers = send(server.port, body=rpc("initialize", {"protocolVersion": "1999-01-01"}))
        assert status == 200 and answer["result"]["protocolVersion"] == "2025-11-25"
        assert headers["Content-Type"] == "application/json" and "Mcp-Session-Id" not in headers
        assert send(server.port, body={"jsonrpc": "2.0", "method": "notifications/initialized"})[:2] == (202, None)
        assert send(server.port, body={"jsonrpc": "2.0", "id": 1, "result": {}})[:2] == (202, None)
        status, answer, _ = send(server.port, body=rpc("server/discover", {}), MCP_Protocol_Version="2026-07-28")
        assert answer["error"]["code"] == -32601
        assert len(send(server.port, body=rpc("tools/list"))[1]["result"]["tools"]) == 4
        check_calls({message["id"]: send(server.port, body=message)[1] for message in CALLS})
        status, answer, _ = send(server.port, body=[rpc("ping")])
        assert status == 400 and answer["error"]["code"] == -32600
        status, answer, _ = send(server.port, body=b"{")
        assert status == 400 and answer["error"]["code"] == -32700
        assert send(server.port, "GET", "/healthz")[:2] == (200, {"ok": True, "version": mcp.VERSION})
    assert "zanzibar" not in server.rest and server.returncode == 0


def test_sigterm_stops_the_server_between_two_connections(monkeypatch):
    """The handler only leaves a mark. One that raises can have its SystemExit replaced by another error."""
    handlers = {}
    returned = []
    serve = mcp.Server.serve_forever

    def serve_after_sigterm(self):
        returned.append(handlers[mcp.signal.SIGTERM](mcp.signal.SIGTERM, None))
        serve(self, 0.02)

    monkeypatch.setattr(mcp.Server, "stopping", False)  # Put back after the test.
    monkeypatch.setattr(mcp.signal, "signal", handlers.__setitem__)
    monkeypatch.setattr(mcp.Server, "serve_forever", serve_after_sigterm)
    with pytest.raises(SystemExit) as stop:
        mcp.main(["--http", "127.0.0.1:0"])
    assert stop.value.code == 0 and returned == [None]


def test_http_refusals(fake):
    with http_server(fake, "--allow-host", "Search.example", "--allow-host", "pinned.example:99") as server:
        port = server.port
        for method in ("GET", "DELETE", "PUT", "OPTIONS"):
            status, _, headers = send(port, method)
            assert status == 405 and headers["Allow"] == "POST"
        assert send(port, "POST", "/healthz", body={})[0] == 405
        assert send(port, "POST", "/other", body={})[0] == 404
        ping = rpc("ping")
        for host in (f"localhost:{port}", f"[::1]:{port}", "search.example", f"SEARCH.example:{port}",
                     "pinned.example:99"):
            assert send(port, body=ping, Host=host)[0] == 200, host
        for host in ("evil.example", f"evil.example:{port}", "localhost:1", "pinned.example", "search.example:1",
                     f"localhost:{port}.evil.example", ""):
            assert send(port, body=ping, Host=host)[0] == 403, host
        for origin in ("https://evil.example", f"http://127.0.0.1:{port}", "null"):
            assert send(port, body=ping, Origin=origin)[0] == 403
        assert send(port, "GET", "/healthz", Origin="null")[0] == 403
        assert send(port, body=b" " * (mcp.MAX_BODY + 1))[0] == 413
        assert send(port, body=json.dumps(ping).encode().ljust(mcp.MAX_BODY))[0] == 200
        assert send(port, body=b"", Transfer_Encoding="chunked")[0] == 411
    assert fake.asked == []


def test_http_holds_a_bound_on_requests_and_connections(site, monkeypatch):
    monkeypatch.setattr(mcp, "HTTP_REQUESTS", 1)
    with mcp.Server("127.0.0.1", 0, site, []) as server:
        threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
        port = server.server_address[1]
        with server.requests:
            status, _, headers = send(port, body=rpc("ping"))
            assert status == 503 and headers["Retry-After"] == "5"
            assert send(port, "GET", "/healthz")[0] == 200
        assert send(port, body=rpc("ping"))[0] == 200
        # Two connections is the bound. The one that has waited longest makes room, and no more than that.
        idle = [socket.create_connection(("127.0.0.1", port), 10) for _ in range(2)]
        assert send(port, "GET", "/healthz")[0] == 200
        assert idle[0].recv(1) == b""
        idle[1].settimeout(0.1)
        with pytest.raises(TimeoutError):
            idle[1].recv(1)
        for held in idle:
            held.close()
        for _ in range(100):
            if not server.waiting and server.connections._value == 2:
                break
            time.sleep(0.05)
        else:
            pytest.fail("the connections were not given back")
        server.shutdown()


def test_work_in_progress_is_never_closed_to_make_room(site, fake, monkeypatch):
    monkeypatch.setattr(mcp, "HTTP_REQUESTS", 1)
    fake.delay = 1
    with mcp.Server("127.0.0.1", 0, site, []) as server:
        threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
        port = server.server_address[1]
        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            search = pool.submit(send, port, body=CALLS[0])
            while not fake.asked:
                time.sleep(0.01)
            for _ in range(3):
                socket.create_connection(("127.0.0.1", port), 10)
                assert send(port, "GET", "/healthz")[0] == 200
            status, answer, _ = search.result()
        assert status == 200 and answer["result"]["isError"] is False
        server.shutdown()


@contextlib.contextmanager
def trickle(port, first):
    """A connection that sends ``first`` and then a byte each 50 ms, until the server ends it."""
    with socket.create_connection(("127.0.0.1", port), 10) as link:
        link.sendall(first)
        stop = threading.Event()

        def drip():
            with contextlib.suppress(OSError):
                while not stop.wait(0.05):
                    link.sendall(b"x")

        thread = threading.Thread(target=drip, daemon=True)
        thread.start()
        try:
            yield link
        finally:
            stop.set()
            thread.join()


def until_closed(link):
    got = b""
    with contextlib.suppress(ConnectionError):
        while chunk := link.recv(65536):
            got += chunk
    return got


@pytest.mark.parametrize("first", [
    b"POST /mcp HTTP/1.1\r\nX-Slow: ", b"POST /mcp HTTP/1.1\r\nHost: localhost:%d\r\nContent-Length: 60000\r\n\r\n",
])
def test_a_byte_does_not_restart_the_deadline(site, monkeypatch, first):
    monkeypatch.setattr(mcp, "HTTP_SECONDS", 0.5)
    with mcp.Server("127.0.0.1", 0, site, []) as server:
        threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
        port = server.server_address[1]
        began = time.monotonic()
        with trickle(port, first.replace(b"%d", str(port).encode())) as link:
            assert until_closed(link) == b""
        assert 0.4 < time.monotonic() - began < 5
        server.shutdown()


@pytest.mark.parametrize("extra", ["Host: evil.example", "Host: localhost:{port}\r\nOrigin: https://evil.example"])
def test_host_and_origin_are_checked_before_the_body(fake, extra):
    with http_server(fake) as server:
        head = f"POST /mcp HTTP/1.1\r\n{extra.format(port=server.port)}\r\nContent-Length: 60000\r\n\r\n"
        began = time.monotonic()
        with trickle(server.port, head.encode()) as link:
            assert until_closed(link).startswith(b"HTTP/1.1 403 ")
        assert time.monotonic() - began < mcp.HTTP_SECONDS / 2


def test_a_body_that_stops_short_is_refused(fake):
    with http_server(fake) as server, socket.create_connection(("127.0.0.1", server.port), 10) as link:
        # What did arrive is a whole request, so only its length tells that it stopped short.
        raw = json.dumps(rpc("ping")).encode()
        head = f"POST /mcp HTTP/1.1\r\nHost: localhost:{server.port}\r\nContent-Length: {len(raw) + 1}\r\n\r\n"
        link.sendall(head.encode() + raw)
        link.shutdown(socket.SHUT_WR)
        assert until_closed(link).startswith(b"HTTP/1.1 400 ")


def test_a_refused_client_can_finish_sending(site, monkeypatch):
    """A server that closes at once resets the connection, and the client may lose the answer."""
    monkeypatch.setattr(mcp, "DRAIN_SECONDS", 20)
    with mcp.Server("127.0.0.1", 0, site, []) as server:
        threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
        with socket.create_connection(("127.0.0.1", server.server_address[1]), 10) as link:
            link.sendall(b"POST /mcp HTTP/1.1\r\nHost: evil.example\r\nContent-Length: 60000\r\n\r\n")
            assert until_closed(link).startswith(b"HTTP/1.1 403 ")
            for _ in range(5):
                time.sleep(0.05)
                link.sendall(b"x" * 1000)
        server.shutdown()


def test_a_search_longer_than_the_deadline_is_still_answered(site, fake, monkeypatch):
    monkeypatch.setattr(mcp, "HTTP_SECONDS", 1)
    fake.delay = 1.5
    with mcp.Server("127.0.0.1", 0, site, []) as server:
        threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
        status, answer, _ = send(server.server_address[1], body=CALLS[0])
        assert status == 200 and answer["result"]["isError"] is False
        server.shutdown()


def test_a_client_that_reads_its_answer_can_make_room(site, monkeypatch):
    seen = []
    reply = mcp.Handler.reply

    def watched(self, *args, **headers):
        seen.append(self.connection in self.server.waiting)
        reply(self, *args, **headers)

    monkeypatch.setattr(mcp.Handler, "reply", watched)
    with mcp.Server("127.0.0.1", 0, site, []) as server:
        threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
        assert send(server.server_address[1], body=rpc("ping"))[0] == 200
        server.shutdown()
    assert seen == [True]


@pytest.mark.parametrize("thread_ends_first", [True, False])
def test_an_interrupt_as_a_connection_starts_is_not_lost(site, monkeypatch, thread_ends_first):
    """The main thread is interrupted just after the connection's thread has started. The slot goes back once."""
    go = threading.Event()
    started = []

    def serve(self, request, _address):
        go.wait(10)
        self.shutdown_request(request)

    def start_and_stop(self, request, client_address):
        started.append(threading.Thread(target=self.process_request_thread, args=(request, client_address)))
        started[0].start()
        if thread_ends_first:
            go.set()
            started[0].join(10)
        raise SystemExit(0)

    failed = []
    monkeypatch.setattr(threading, "excepthook", failed.append)
    monkeypatch.setattr(http.server.ThreadingHTTPServer, "process_request_thread", serve)
    monkeypatch.setattr(http.server.ThreadingHTTPServer, "process_request", start_and_stop)
    with mcp.Server("127.0.0.1", 0, site, []) as server:
        with socket.create_connection(server.server_address, 10), pytest.raises(SystemExit):
            server.handle_request()
        go.set()
        started[0].join(10)
        assert server.connections._value == 2 * mcp.HTTP_REQUESTS
        assert not failed and not server.holding and not server.waiting


@pytest.mark.parametrize("where", ["0.0.0.0:0", "[::]:0", "192.0.2.1:0", "example.org:0", ":8080", "127.0.0.1", "x:y"])
def test_an_open_address_needs_a_named_host(where, capsys):
    with pytest.raises(SystemExit) as stop:
        mcp.main(["--http", where])
    assert stop.value.code == 2 and capsys.readouterr().out == ""


# Settings


@pytest.mark.parametrize("url", [
    "http://search.xoxd.ai", "http://8.8.8.8", "ftp://127.0.0.1", "file:///etc/passwd", "https://u:p@example.org",
    "https://example.org/?q=1", "https://example.org/#x", "https://", "example.org", "https://example.org:x",
    "http://localhost.example.org", "https://exa mple.org",
])
def test_a_bad_base_url_is_refused(url):
    with pytest.raises(ValueError):
        mcp.Site(url)


@pytest.mark.parametrize("url", [
    "https://search.xoxd.ai", "https://example.org/search/", "http://localhost:8888", "http://10.0.0.1", "http://[::1]:8",
])
def test_a_good_base_url_is_kept(url):
    assert mcp.Site(url).base == url.rstrip("/")


@pytest.mark.parametrize("value", ["0", "601", "-1", "ten", "1.5"])
def test_a_bad_rate_stops_the_start(value, monkeypatch):
    monkeypatch.setenv("GREAT_FALLS_SEARCH_PER_MINUTE", value)
    with pytest.raises(SystemExit):
        mcp.main([])


# What is asked


def test_search_web_sends_only_what_was_given(site, fake):
    ask(site, "search_web", query="  two \n words ", category=None)
    ask(site, "search_web", query="x", category="social media", language="fr-CA", time_range="week", page=2)
    (path, first, headers), (_, second, _) = fake.asked
    assert path == "/search" and first == {"format": "json", "q": "two words"}
    assert second == {"format": "json", "q": "x", "categories": "social media", "language": "fr-CA",
                      "time_range": "week", "pageno": "2"}
    assert headers["User-Agent"] == (
        f"great-falls-search-mcp/{mcp.VERSION} (+https://github.com/xoxd-ai/xoxd-search)"
    )
    assert headers["Accept"] == "application/json, text/html;q=0.5"
    assert headers["Accept-Language"] == "en" and headers["Accept-Encoding"] == "gzip"


def test_the_other_tools_ask_their_address(site, fake):
    ask(site, "search_local", query="drill", kind="tool", max_results=3)
    ask(site, "search_local", query="drill")
    ask(site, "suggest_queries", query="cord")
    ask(site, "local_sources")
    assert [(path, fields) for path, fields, _ in fake.asked] == [
        ("/local/search.json", {"q": "drill", "kind": "tool", "limit": "3"}),
        ("/local/search.json", {"q": "drill", "limit": "10"}),
        ("/autocompleter", {"q": "cord"}),
        ("/local/status.json", {}),
    ]


@pytest.mark.parametrize("name, arguments, words", [
    ("search_web", {}, "query is required"),
    ("search_web", {"query": "   "}, "1 to 400"),
    ("search_web", {"query": "x" * 401}, "1 to 400"),
    ("search_web", {"query": 5}, "must be text"),
    ("search_web", {"query": "x", "page": 1.5}, "whole number from 1 to 10"),
    ("search_web", {"query": "x", "page": True}, "whole number"),
    ("search_web", {"query": "x", "page": 11}, "whole number"),
    ("search_web", {"query": "x", "page": float("inf")}, "whole number"),
    ("search_web", {"query": "x", "max_results": 31}, "1 to 30"),
    ("search_web", {"query": "x", "category": "web"}, "one of: general"),
    ("search_web", {"query": "x", "language": "en\n"}, "a tag such as en"),
    ("search_web", {"query": "x", "url": "https://example.org"}, "no argument 'url'"),
    ("search_local", {"query": "x" * 201}, "1 to 200"),
    ("search_local", {"query": "x", "kind": "person"}, "one of: tool"),
    ("local_sources", {"query": "x"}, "no argument"),
])
def test_bad_arguments_never_reach_the_site(site, fake, name, arguments, words):
    assert words in refusal(site, name, **arguments)
    assert fake.asked == []


def test_a_lone_surrogate_in_a_query_is_dropped(site, fake):
    ask(site, "search_web", query="moose\ud800")
    assert fake.asked[0][1]["q"] == "moose"


# What comes back


def test_search_web_output(site):
    found = ask(site, "search_web", query="x")
    assert list(found) == ["query", "page", "results", "answers", "suggestions", "corrections", "infoboxes",
                           "engines_failed", "truncated", "notice"]
    first, second = found["results"]
    assert list(first) == ["title", "url", "snippet", "published", "category", "engines"]
    assert len(first["title"]) == 200 and len(first["snippet"]) == 300
    assert first["published"] == "2026-12-31T00:00:00" and first["engines"] == ["bing", "mojeek"]
    assert second["title"] == "Amoose two" and second["snippet"] == "" and second["published"] is None
    assert second["image"] == "https://example.org/b.jpg"
    assert found["answers"] == ["42"] and found["corrections"] == ["moose"]
    assert len(found["suggestions"]) == 8 and found["engines_failed"] == ["brave"]
    assert len(found["infoboxes"]) == 3 and len(found["infoboxes"][0]["text"]) == 600
    assert found["infoboxes"][0]["url"] == "https://example.org/moose"
    assert found["truncated"] is False


@pytest.mark.parametrize("query", [
    "ip", "IP", "ip address", "user-agent", "User-Agent string", "!g ip", ":en <3 user-agent", "my ip",
    "what is my ip", "What's my public IP address?", "whatismyip", "my user agent",
    "\u200b ip", "\u00ad ip", "\ufeff user-agent", "\ufe0f ip", "\u3164 ip", " \u200b \u00ad ip", "!g \u200b ip",
    "i\u034fp", "ip \u200b",
])
def test_no_answer_about_the_machine_that_asks(site, query):
    found = ask(site, "search_web", query=query)
    assert found["answers"] == [] and found["answers_note"] == mcp.SELF_NOTE
    assert len(found["results"]) == 2


@pytest.mark.parametrize("given", ["\u200b ip", "\u00ad  ip", "ip \ufeff", "\u200b \u200b ip"])
def test_the_checked_query_is_the_sent_query(site, fake, given):
    assert ask(site, "search_web", query=given)["query"] == "ip"
    assert fake.asked[0][1]["q"] == "ip"


def test_a_query_of_hidden_characters_is_empty(site, fake):
    assert "1 to 400 characters" in refusal(site, "search_web", query="\u200b \u3164")
    assert fake.asked == []


@pytest.mark.parametrize("query", [
    "zip code", "my trip to Maine", "ship ip", "agent", "recipe", "!g moose ip", "iphone 17", "ipad", "ipv6",
    "IPCC report", "user agent", "user-agents", "economy ip strategy", "army ip address",
])
def test_other_queries_keep_their_answers(site, query):
    found = ask(site, "search_web", query=query)
    assert found["answers"] == ["42"] and "answers_note" not in found


@pytest.mark.parametrize("given, kept", [
    ("a\ufe00b\ufe0fc\U000e0101d", "abcd"),
    ("\U0001f600" + "\ufe01\ufe0f\U000e0148\U000e0155", "\U0001f600"),
    ("\u2764\ufe0f" + "\ufe0f" * 9 + " moose", "\u2764\ufe0f moose"),
    ("5\ufe0f 6", "5 6"),
    *[(emoji, emoji) for emoji in (
        "\u2764\ufe0f", "\u2764\ufe0f\u200d\U0001f525", "1\ufe0f\u20e3", "\u2194\ufe0f", "\u203c\ufe0f", "\u2600\ufe0e",
        "\U0001f3f3\ufe0f\u200d\U0001f308", "\U0001f44d\U0001f3fd", "\xa9\ufe0f")],
])
def test_variation_selectors(given, kept):
    assert mcp.clean(given) == kept


@pytest.mark.parametrize("hidden", ["\u034f", "\u180b", "\u180c", "\u180d", "\u180f", "\u3164", "\u200b", "\u00ad"])
def test_hidden_characters_are_removed(hidden):
    assert mcp.clean(f"{hidden} a{hidden}b {hidden} c {hidden}") == "ab c"


def test_max_results_cuts(site):
    assert len(ask(site, "search_web", query="x", max_results=1)["results"]) == 1
    assert len(ask(site, "search_local", query="x", max_results=1)["items"]) == 1


def test_a_long_answer_is_cut_from_the_end(site, fake):
    row = {"title": "t" * 200, "url": "https://example.org/" + "u" * 1900, "content": "é" * 300, "engines": []}
    fake.routes["/search"] = {**WEB, "results": [{**row, "category": str(n)} for n in range(30)]}
    found = ask(site, "search_web", query="x", max_results=30)
    assert found["truncated"] is True
    assert [r["category"] for r in found["results"]] == [str(n) for n in range(len(found["results"]))]
    assert 20_000 < len(mcp.compact(found)) <= 24_000


def test_search_local_output(site):
    found = ask(site, "search_local", query="x")
    assert found["area"] == "Lewiston-Auburn, Maine" and found["elsewhere"] is False and found["version"] == 1
    assert found["partial"] is False  # an older site has no such key
    event, news, tool = found["items"]
    assert event == ITEM
    assert news["snippet"] == ""
    # An item with fields missing still has every key.
    assert set(tool) == set(ITEM) and tool["in_asked_days"] is None and tool["url"] is None


def test_search_local_says_when_it_is_partial(site, fake):
    fake.routes["/local/search.json"] = {**LOCAL, "partial": True}
    assert ask(site, "search_local", query="x")["partial"] is True


def test_local_sources_leaves_the_error_text_out(site):
    found = ask(site, "local_sources")
    assert "upstream words" not in json.dumps(found)
    assert found["ok"] is False and found["failing"] == ["b"]
    assert found["sources"][1] == {"source": "b", "title": "B", "enabled": False, "last_success": None, "items": None,
                                   "stale": True}


@pytest.mark.parametrize("name", ["search_web", "search_local", "local_sources"])
def test_an_odd_shape_is_no_crash(site, fake, name):
    odd = {key: value for key in ("results", "items", "sources", "infoboxes", "answers", "suggestions", "failing",
                                  "unresponsive_engines") for value in [[None, 1, "x", [], {}, {"urls": 3}]]}
    for path in GOOD:
        fake.routes[path] = odd
    assert ask(site, name, **({} if name == "local_sources" else {"query": "x"}))["notice"] == mcp.NOTICE


# Failures


def test_local_search_before_the_site_has_it(site, fake):
    del fake.routes["/local/search.json"]
    assert refusal(site, "search_local", query="x") == "Local search is not available on this site yet."


@pytest.mark.parametrize("route, words", [
    ((429, {"Retry-After": "17"}, b""), "Wait 17 seconds"),
    ((429, {"Retry-After": "soon"}, b""), "Wait 60 seconds"),
    ((503, {}, b"{}"), "Wait 5 seconds"),
    ((400, {}, b"{}"), "did not accept"),
    ((500, {}, b"secret words"), "status 500"),
    ((200, {}, b"<html>"), "not readable JSON"),
    ((200, {}, b"[1]"), "not readable JSON"),
    ((200, {}, b"[" * 200_000), "not readable JSON"),
    ((200, {"Content-Encoding": "gzip"}, b"not gzip"), "not readable JSON"),
    ((200, {}, b" " * (mcp.MAX_UPSTREAM + 1)), "too large"),
    ((200, {"Content-Encoding": "gzip"}, gzip.compress(b" " * (64 * 1024 * 1024))), "too large"),
])
def test_what_a_failure_says(site, fake, route, words):
    fake.routes["/search"] = route
    said = refusal(site, "search_web", query="x")
    assert words in said and "secret" not in said
    assert len(fake.asked) == 1  # No retry.


def test_a_gzip_answer_is_read(site, fake):
    fake.routes["/search"] = (200, {"Content-Encoding": "gzip"}, gzip.compress(json.dumps(WEB).encode()))
    assert len(ask(site, "search_web", query="x")["results"]) == 2


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_no_redirect_is_followed(site, fake, status):
    other = FakeSite()
    try:
        fake.routes["/search"] = (status, {"Location": other.url + "/search"}, b"")
        assert "redirect" in refusal(site, "search_web", query="!!w moose")
        assert other.asked == [] and len(fake.asked) == 1
    finally:
        other.close()


def test_a_slow_site_and_a_dead_site(site, fake, monkeypatch, capsys):
    monkeypatch.setattr(mcp, "UPSTREAM_SECONDS", 0.2)
    fake.delay = 1
    assert "in time" in refusal(site, "search_web", query=SECRET)
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        dead = mcp.Site(f"http://127.0.0.1:{free.getsockname()[1]}")
        assert "could not be reached" in refusal(dead, "search_web", query=SECRET)
    assert "zanzibar" not in capsys.readouterr().err


@pytest.mark.parametrize("first", [b"HTTP/1.1 200 OK\r\n", b"HTTP/1.1 200 OK\r\nContent-Length: 9999\r\n\r\n"])
def test_a_trickle_from_the_site_ends_at_the_limit(monkeypatch, first):
    """One header, or a little of the body, each 50 ms. Each alone is well inside the limit."""
    monkeypatch.setattr(mcp, "UPSTREAM_SECONDS", 0.5)
    with socket.create_server(("127.0.0.1", 0)) as listener:

        def serve():
            link, _ = listener.accept()
            with link, contextlib.suppress(OSError):
                link.sendall(first)
                for n in range(90):
                    link.sendall(b"X-%d: 1\r\n" % n)
                    time.sleep(0.05)

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        began = time.monotonic()
        slow = mcp.Site(f"http://127.0.0.1:{listener.getsockname()[1]}")
        assert "in time" in refusal(slow, "search_web", query="x")
        assert time.monotonic() - began < 3
        thread.join()


def test_https_has_the_deadline_and_checks_certificates():
    link = mcp.TimedTLSConnection("example.org", timeout=5)
    assert link.response_class.func is mcp.TimedResponse
    assert link._context.check_hostname and link._context.verify_mode == ssl.CERT_REQUIRED


def test_an_https_site_is_asked_under_the_deadline(monkeypatch):
    asked = []

    def connect(self):
        asked.append(type(self))
        raise OSError

    monkeypatch.setattr(http.client.HTTPSConnection, "connect", connect)
    assert "could not be reached" in refusal(mcp.Site("https://search.example"), "search_web", query="x")
    assert asked == [mcp.TimedTLSConnection]


def test_a_defect_gives_no_traceback(site, monkeypatch, capsys):
    def broken(_site, args):
        raise KeyError(args["query"])

    monkeypatch.setitem(mcp.CALLS, "search_web", broken)
    assert refusal(site, "search_web", query=SECRET) == "This server failed on this call."
    assert "KeyError" in (err := capsys.readouterr().err) and "zanzibar" not in err


def test_the_servers_own_rate(fake, monkeypatch):
    site = mcp.Site(fake.url, per_minute=2)
    now = [1000.0]
    monkeypatch.setattr(mcp.time, "monotonic", lambda: now[0])
    ask(site, "search_web", query="a")
    now[0] += 10
    ask(site, "local_sources")
    said = refusal(site, "search_web", query="b")
    assert "limit of 2 searches a minute" in said and "Wait 50 seconds" in said
    now[0] += 50
    ask(site, "search_web", query="c")
    assert len(fake.asked) == 3


def test_four_searches_at_once_and_no_more(site, fake, monkeypatch):
    monkeypatch.setattr(mcp, "SLOT_SECONDS", 0.05)
    held = [site.slots.acquire() for _ in range(mcp.IN_FLIGHT)]
    assert all(held) and "Wait 5 seconds" in refusal(site, "search_web", query="x")
    assert fake.asked == []
    site.slots.release()
    ask(site, "search_web", query="x")
    ask(site, "search_web", query="x")
