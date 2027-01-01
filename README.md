# xoxd-search

SearXNG for search.xoxd.ai, which supersedes search.hewow.gay (TIN-8889).

- SearXNG upstream `fd29de6c55`, vendored with its file manifest, carrying the
  k8s-overlay-v2 changes of `Jesssullivan/searxng`.
- A PostgreSQL result cache keyed by query and by bge-m3 meaning: halfvec(1024)
  with an HNSW cosine index, embedded through the models switch as caller
  `searxng-cache`. The migrations are in `xoxd_search/migrations/`.
- Typeahead: `/suggest` answers from cached queries and their bge-m3
  neighbours, held in Valkey; `/autocompleter` merges them with SearXNG's
  autocomplete backend. The page asks `/suggest` after 120 milliseconds.
- An optional second, smaller vector space for the typeahead alone
  (halfvec(384), candidate `multilingual-e5-small`), off until
  `XOXD_SUGGEST_EMBED_URL` is set.
- "Save these settings as a link" on the preferences page: the saved
  preferences as one URL, with a copy button.
- The xoxd theme from `xoxd-ai/xoxd-theme` tokens and fonts, served from the
  image with no third-party font host.
- A rules_oci image, `//image:image`, in place of the fork's GitHub Actions
  workflow.

## Use it from an agent

`mcp-server/` is an MCP server for Claude Code, Codex and any other MCP client. It is one Python file with no dependencies and it needs no key. It runs on your own machine and asks search.xoxd.ai. There is no hosted MCP address.

| Tool | What it does |
|---|---|
| `search_web` | Searches the web. Takes a category, a language, a period and a page |
| `search_local` | Searches tools to borrow, events, news, notices and places in and near Lewiston-Auburn, Maine |
| `suggest_queries` | Completes the start of a query |
| `local_sources` | Lists the local sources, when each last answered and which are stale |

Claude Code:

```bash
claude mcp add great-falls-search -- uvx --from "git+https://github.com/xoxd-ai/xoxd-search#subdirectory=mcp-server" great-falls-search-mcp
```

Codex, in `~/.codex/config.toml`:

```toml
[mcp_servers.great-falls-search]
command = "uvx"
args = ["--from", "git+https://github.com/xoxd-ai/xoxd-search#subdirectory=mcp-server", "great-falls-search-mcp"]
```

Clients that read `mcpServers` JSON:

```json
{"mcpServers":{"great-falls-search":{"command":"uvx","args":["--from","git+https://github.com/xoxd-ai/xoxd-search#subdirectory=mcp-server","great-falls-search-mcp"]}}}
```

Behind a remote MCP broker or gateway: run one copy next to the broker, then register `http://127.0.0.1:8080/mcp` as a Streamable HTTP server:

```bash
uvx --from "git+https://github.com/xoxd-ai/xoxd-search#subdirectory=mcp-server" great-falls-search-mcp --http 127.0.0.1:8080
```

To pin a version, put `@` and a commit before `#subdirectory`. No key is needed.

`skills/great-falls-search/SKILL.md` teaches an agent when to use which tool. For Claude Code, copy the folder `skills/great-falls-search` to `~/.claude/skills/`. For another client, put it in that client's skills folder. `mcp-server/README.md` holds the settings and the limits.

## Deployment and license

The deployment is blahaj `tofu/stacks/searxng`. GloriousFlywheel runs the rows
in `.github/lanes.json`. `AGENTS.md` holds the rules and the runtime contract.

License: AGPL-3.0-or-later (`LICENSE`, the SearXNG licence). The vendored
xoxd-theme fonts are under the SIL Open Font License 1.1
(`third_party/xoxd_theme/fonts/OFL.txt`).
