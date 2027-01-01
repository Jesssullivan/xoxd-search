# SPDX-License-Identifier: AGPL-3.0-or-later
"""The public agent skill and the setup text of the READMEs (TIN-8889).

The skill names only tools that the server has, its setup snippets parse and
the three documents give the same ones. Each address in them is public or
loopback. That is an allow list, because this public repository must not hold
a list of the names it keeps out.
"""

from __future__ import annotations

import json
import re
import shlex
import tomllib
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).absolute().parents[1]
SKILL = ROOT / "skills/great-falls-search/SKILL.md"
TEXT = SKILL.read_text()
README = (ROOT / "README.md").read_text()
SECTION = README.split("## Use it from an agent\n")[1].split("\n## ")[0]
SERVER_README = (ROOT / "mcp-server/README.md").read_text()
DOCS = {"skill": TEXT, "README": SECTION, "server README": SERVER_README}
TOOLS = {tool["name"]: tool["inputSchema"] for tool in json.loads((ROOT / "mcp-server/tools.json").read_text())["tools"]}

FROM = "git+https://github.com/xoxd-ai/xoxd-search#subdirectory=mcp-server"
RUN = ["uvx", "--from", FROM, "great-falls-search-mcp"]


def block(text: str, language: str) -> list[str]:
    return re.findall(rf"^```{language}\n(.*?)^```$", text, re.M | re.S)


def test_the_frontmatter():
    _, head, _ = TEXT.split("---\n", 2)
    meta = yaml.safe_load(head)
    assert set(meta) == {"name", "description"}
    assert meta["name"] == SKILL.parent.name == "great-falls-search"
    assert 0 < len(meta["description"]) <= 1024


def test_it_is_short():
    assert len(TEXT.splitlines()) < 120


@pytest.mark.parametrize("name", DOCS)
def test_all_four_tools_are_named_and_no_other(name):
    named = set(re.findall(r"^\| `([a-z_]+)` \|", DOCS[name], re.M))
    assert named == set(TOOLS)


def test_every_argument_the_skill_names_is_real():
    arguments = {key for schema in TOOLS.values() for key in schema["properties"]}
    answers = {"match", "strong", "related", "in_asked_days", "elsewhere", "partial", "truncated"}
    addresses = {"categories", "pageno", "limit"}
    words = set(re.findall(r"`([a-z_]+)`", TEXT))
    assert words <= set(TOOLS) | arguments | answers | addresses
    assert "`mcp__great-falls-search__search_web`" in TEXT


@pytest.mark.parametrize("name", DOCS)
def test_the_snippets_parse(name):
    add, serve = (shlex.split(line) for line in block(DOCS[name], "bash"))
    assert add == ["claude", "mcp", "add", "great-falls-search", "--", *RUN]
    assert serve == [*RUN, "--http", "127.0.0.1:8080"]
    entry = {"command": RUN[0], "args": RUN[1:]}
    (codex,) = block(DOCS[name], "toml")
    assert tomllib.loads(codex) == {"mcp_servers": {"great-falls-search": entry}}
    (generic,) = block(DOCS[name], "json")
    assert json.loads(generic) == {"mcpServers": {"great-falls-search": entry}}


@pytest.mark.parametrize("name", DOCS)
def test_every_address_is_public_or_loopback(name):
    hosts = set(re.findall(r"https?://([^/\s)\"'`#]+)", DOCS[name]))
    assert hosts <= {"search.xoxd.ai", "github.com", "127.0.0.1:8080"}
    assert set(re.findall(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", DOCS[name])) <= {"127.0.0.1"}


@pytest.mark.parametrize("name", DOCS)
def test_no_hosted_address_is_promised(name):
    assert "runs on your own machine" in DOCS[name]
    if name != "skill":
        assert "There is no hosted MCP address." in DOCS[name]


@pytest.mark.parametrize("name", DOCS)
def test_no_em_dash(name):
    assert "\u2014" not in DOCS[name]
