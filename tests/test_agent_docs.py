# SPDX-License-Identifier: AGPL-3.0-or-later
"""The notes for AI agents: /llms.txt, /agents.md and /agents (TIN-8889)."""

from __future__ import annotations

import ast
import hashlib
import json
import re
import tomllib
from pathlib import Path

import jinja2
import pytest
import yaml

from xoxd_search import agent_docs, brand, default_engine, local_api, local_block, pilot, site_meta

ROOT = Path(__file__).absolute().parents[1]
SEARX = ROOT / "third_party/searxng/searx"
WEBAPP = (SEARX / "webapp.py").read_text()
AGENTS = (ROOT / "AGENTS.md").read_text()
CSS = (ROOT / "theme/searxng-xoxd.css").read_text()
LLMS, NOTES = agent_docs.llms_txt(), agent_docs.agents_md()
DOCS = {"llms.txt": LLMS, "agents.md": NOTES}
HOSTED = "https://mcp.example.org/search/mcp"
# mcp-server/tools.json is the same object, with the same pin on its side.
CONTRACT_SHA256 = "ab0fb97959ffa44f3659dfb880091ef873ff3814e77440722b54eddba21b6645"


def routes() -> dict[str, ast.FunctionDef]:
    """Each address of webapp.py and its function. An address that is a
    constant of an xoxd_search module is read from that module."""
    names = dict(re.findall(r"^from xoxd_search import (\w+) as (\w+)$", WEBAPP, re.M))
    modules = {alias: name for name, alias in names.items()}
    found = {}
    for node in ast.parse(WEBAPP).body:
        for call in getattr(node, "decorator_list", ()):
            if not (isinstance(call, ast.Call) and ast.unparse(call.func) == "app.route"):
                continue
            arg = call.args[0]
            if isinstance(arg, ast.Attribute):
                module = __import__("xoxd_search." + modules[arg.value.id], fromlist=["_"])
                found[getattr(module, arg.attr)] = node
            else:
                found[ast.literal_eval(arg)] = node
    return found


ROUTES = routes()


# --- the contract ---------------------------------------------------------------


def test_the_contract_is_the_agreed_object():
    text = json.dumps(agent_docs.CONTRACT, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    assert hashlib.sha256(text.encode()).hexdigest() == CONTRACT_SHA256


def test_every_tool_and_argument_is_in_the_notes():
    tools = NOTES[NOTES.index("## Tools") : NOTES.index("## Local results")]
    sections = dict(re.findall(r"### (\w+)\n(.*?)(?=\n### |\Z)", tools, re.S))
    assert list(sections) == [t["name"] for t in agent_docs.CONTRACT["tools"]]
    for tool in agent_docs.CONTRACT["tools"]:
        # The notice stands once in the notes, under "Trust and sources".
        assert tool["description"].endswith(agent_docs.NOTICE), tool["name"]
        text = sections[tool["name"]]
        for name, spec in tool["inputSchema"]["properties"].items():
            line = next(x for x in text.splitlines() if x.startswith(f"- `{name}`: "))
            for value in spec.get("enum", ()):
                assert f"`{value}`" in line, (name, value)
            for key in ("maximum", "maxLength", "default"):
                assert key not in spec or str(spec[key]) in line, (name, key)
            assert ("Required" in line) == (name in tool["inputSchema"]["required"]), name
    assert NOTES.count(agent_docs.NOTICE) == 1


def test_the_categories_are_tabs_of_the_site():
    tabs = yaml.safe_load((SEARX / "settings.yml").read_text())["categories_as_tabs"]
    web = next(t for t in agent_docs.CONTRACT["tools"] if t["name"] == "search_web")
    assert set(web["inputSchema"]["properties"]["category"]["enum"]) <= set(tabs)


# --- the words ------------------------------------------------------------------


def test_every_address_in_the_notes_is_a_route():
    for name, text in DOCS.items():
        paths = set(re.findall(re.escape(agent_docs.SITE) + r"(/[\w./-]*)", text))
        assert {"/search", "/autocompleter", local_api.PATH, "/local/status.json"} <= paths, name
        assert paths <= set(ROUTES), (name, paths - set(ROUTES))


def test_the_snippets_parse_and_agree():
    args = ["--from", "git+https://github.com/xoxd-ai/xoxd-search#subdirectory=mcp-server", "great-falls-search-mcp"]
    blocks = dict(re.findall(r"```(toml|json)\n(.*?)\n```", NOTES, re.S))
    want = {"great-falls-search": {"command": "uvx", "args": args}}
    assert tomllib.loads(blocks["toml"]) == {"mcp_servers": want}
    assert json.loads(blocks["json"]) == {"mcpServers": want}
    line = f'uvx --from "{args[1]}" {args[2]}'
    shell = re.findall(r"```sh\n(.*?)\n```", NOTES, re.S)
    assert shell[:2] == [f"claude mcp add great-falls-search -- {line}", f"{line} --http 127.0.0.1:8080"]
    assert "http://127.0.0.1:8080/mcp" in NOTES


def test_the_notes_are_short_and_in_house_style():
    assert len(LLMS.splitlines()) < 40 and len(NOTES.splitlines()) < 150
    assert LLMS.startswith(f"# {brand.DISPLAY_NAME}\n\n> ")
    for name, text in {**DOCS, "hosted": agent_docs.agents_md(HOSTED)}.items():
        for bad in ("\u2014", "\u2013", ".svc", ".ts.net", "tailnet", "cluster"):
            assert bad not in text, (name, bad)
        # The one private address is the reader's own machine.
        assert set(re.findall(r"\b\d+\.\d+\.\d+\.\d+\b", text)) <= {"127.0.0.1"}, name


def test_the_notes_say_what_the_service_does():
    assert "There is no promised quota. A 429 means wait for the seconds in `Retry-After`, or a minute when there is none" in NOTES
    assert "need `uv` and `git`" in NOTES and "`partial` is true" in NOTES


def test_the_notes_do_not_say_how_long_anything_is_kept():
    """That text is the owner's to write (``brand.STORAGE_NOTE``)."""
    assert "- Put no private details in a query.\n" in NOTES
    for name, text in DOCS.items():
        assert not re.search(r"\b(hours?|days? old|cached?|kept|stored?|retain\w*|delet\w*|logs?|logged)\b", text, re.I), name


# --- the hosted address ------------------------------------------------------------


def test_no_hosted_address_is_named_while_the_setting_is_empty():
    assert agent_docs.public_url({}) == ""
    for name, text in DOCS.items():
        assert "There is no hosted MCP address. The server runs on your own machine." in text, name


@pytest.mark.parametrize("value", [HOSTED, "https://mcp.example.org", "https://mcp.example.org:8443/mcp"])
def test_a_good_address_is_named(value):
    assert agent_docs.public_url({"XOXD_MCP_PUBLIC_URL": f" {value} "}) == value
    for text in (agent_docs.llms_txt(value), agent_docs.agents_md(value)):
        assert f"`{value}`" in text and "There is no hosted" not in text


@pytest.mark.parametrize(
    "value",
    [
        "http://mcp.example.org/mcp",
        "mcp.example.org/mcp",
        "https://",
        "https:///mcp",
        "https://user:word@mcp.example.org/mcp",
        "https://mcp.example.org/mcp?key=1",
        "https://mcp.example.org/mcp?",
        "https://mcp.example.org/mcp#top",
        "https://mcp.example.org/a b",
        "https://mcp.example.org/`<b>",
        "https://mcp.example.org:port/mcp",
        "https://mcp.example.org:99999/mcp",
        "https://[mcp/",
    ],
)
def test_a_bad_address_counts_as_empty(value):
    assert agent_docs.public_url({"XOXD_MCP_PUBLIC_URL": value}) == ""


# --- the routes and the page --------------------------------------------------------


def run(path: str, **names):
    """The body of a route with stand-ins for Flask."""
    node = ROUTES[path]
    func = ast.Module([ast.FunctionDef(node.name, node.args, node.body, [], lineno=1, col_offset=0)], [])
    scope = {
        "xoxd_agent_docs": agent_docs,
        "Response": lambda body, mimetype, headers: (body, mimetype, headers),
        "redirect": lambda to, code: (to, code),
        **names,
    }
    exec(compile(ast.fix_missing_locations(func), "webapp.py", "exec"), scope)  # noqa: S102
    return scope[node.name]()


def test_the_routes_serve_the_two_files(monkeypatch):
    monkeypatch.delenv("XOXD_MCP_PUBLIC_URL", raising=False)
    assert run("/llms.txt") == (LLMS, "text/plain", agent_docs.HEADERS)
    assert run("/agents.md") == (NOTES, "text/markdown", agent_docs.HEADERS)
    assert agent_docs.HEADERS["Cache-Control"] == "public, max-age=3600"
    assert run("/AGENTS.md") == ("/agents.md", 308)
    monkeypatch.setenv("XOXD_MCP_PUBLIC_URL", HOSTED)
    assert HOSTED in run("/llms.txt")[0] and HOSTED in run("/agents.md")[0]


def test_robots_txt_closes_none_of_the_pages():
    robots = ast.unparse(ROUTES["/robots.txt"])
    closed = re.findall(r"Disallow: (\S+?)\\n", robots)
    assert closed == ["/stats", "/image_proxy", "/preferences", "/*?*q=*"]


def test_the_page_shows_the_same_text(monkeypatch):
    monkeypatch.delenv("XOXD_MCP_PUBLIC_URL", raising=False)
    seen = {}

    class Markdown:
        def __init__(self, preset, options):
            # Raw HTML in the text is shown and not run.
            assert (preset, options) == ("commonmark", {"html": False})

        def render(self, text):
            seen["text"] = text
            return "<h1>Use with AI agents</h1>\n<pre><code>uvx</code></pre>\n"

    template, kw = run("/agents", MarkdownIt=Markdown, render=lambda name, **kw: (name, kw))
    assert template == "agents.html" and seen["text"] == NOTES
    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(str(SEARX / "templates")),
        autoescape=jinja2.select_autoescape(["html", "xml"]),
        trim_blocks=True,
        lstrip_blocks=True,
        extensions=["jinja2.ext.loopcontrols"],
    )
    html = env.get_template("simple/agents.html").render(
        url_for=lambda endpoint, **k: "/" + k.get("filename", endpoint),
        _=lambda text, **k: text,
        get_setting=lambda key, default=None: default,
        preferences=type("Prefs", (), {"get_value": lambda self, key: None})(),
        endpoint="xoxd_agents",
        errors=[],
        locale_rfc5646="ar",
        rtl=True,
        instance_name=brand.DISPLAY_NAME,
        xoxd_brand=brand.PAGE_STRINGS,
        xoxd_engine_name=default_engine.SHORT_NAME,
        xoxd_links=pilot.links("ar", {}),
        xoxd_share=site_meta.share("xoxd_agents", "https://s.test/agents", "https://s.test/", "https://s.test/x.png"),
        request=type("Request", (), {"args": {}})(),
        **kw,
    )
    assert "<title>Use with AI agents - Great Falls Metasearch</title>" in html
    assert '<div class="xoxd-agents" lang="en" dir="ltr">' in html and html.count("<h1>") == 1
    assert '<pre tabindex="0"><code>uvx' in html and '<a href="/agents.md">' in html


def test_code_scrolls_in_its_own_box():
    def rule(selector):
        start = CSS.index(selector + " {")
        return CSS[start : CSS.index("}", start)]

    assert "overflow-x: auto;" in rule(".xoxd-agents pre")
    # Upstream sets pre-wrap on "pre code" itself.
    assert "white-space: pre;" in rule(".xoxd-agents pre code")


def test_the_site_name_ends_before_the_icons_on_a_phone():
    start = CSS.index("the name wraps before the two icons")
    rule = CSS[start : CSS.index("\n}", start)]
    assert "@media screen and (max-width: 50em)" in rule and "max-width: calc(100% - 7.5rem);" in rule


def test_agents_md_of_the_repository_names_it_all():
    section = AGENTS[AGENTS.index("\n## For agents\n") :]
    section = section[: section.index("\n## Page icons")]
    for name in ("/llms.txt", "/agents.md", "/agents", "/AGENTS.md", "agent_contract.json", "XOXD_MCP_PUBLIC_URL", local_api.PATH):
        assert f"`{name}" in section or f"/{name}`" in section, name
    assert "| `XOXD_MCP_PUBLIC_URL` |" in AGENTS


def test_the_local_limits_are_those_of_the_contract():
    local = next(t for t in agent_docs.CONTRACT["tools"] if t["name"] == "search_local")["inputSchema"]["properties"]
    assert list(local_api.KINDS) == local["kind"]["enum"] and set(local_api.KINDS) == set(local_block.KINDS)
    assert local_api.MAX_QUERY_CHARS == local["query"]["maxLength"]
    assert (local_api.DEFAULT_LIMIT, local_api.MAX_LIMIT) == (local["max_results"]["default"], local["max_results"]["maximum"])
