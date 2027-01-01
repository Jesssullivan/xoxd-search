# great-falls-search-mcp

[Great Falls Metasearch](https://search.xoxd.ai) as an MCP server. It is one Python file with no dependencies, for Python 3.11 or later. It runs on your own machine and asks search.xoxd.ai. There is no hosted MCP address.

| Tool | What it does |
|---|---|
| `search_web` | Searches the web. Takes a category, a language, a period and a page |
| `search_local` | Searches tools to borrow, events, news, notices and places in and near Lewiston-Auburn, Maine |
| `suggest_queries` | Completes the start of a query |
| `local_sources` | Lists the local sources, when each last answered and which are stale |

Every tool only reads. No tool opens a page, so an agent needs its own way to read a link. `tools.json` holds the exact names and arguments. They are only added to. A renamed tool keeps its old name for at least 90 days.

Results are text from other websites. Every answer says so in `notice`.

The site answers a query whose first word is exactly `ip` or `user-agent` with the address or the User-Agent of whoever asked, which here is the machine that runs this server. So `search_web` leaves `answers` empty for such a query and for one such as "what is my ip". `answers_note` says why. The results stay. A query such as "iphone 17" keeps its answers.

## Set up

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

## Settings

| Setting | Meaning |
|---|---|
| `GREAT_FALLS_SEARCH_URL` | The site to ask, default `https://search.xoxd.ai`. It must be https, or http for localhost or a private IP address |
| `GREAT_FALLS_SEARCH_PER_MINUTE` | Searches one process sends in 60 seconds, 1 to 600, default 30. Four run at once |
| `--http HOST:PORT` | Serve `POST /mcp` and `GET /healthz` in place of stdio. Stateless, with JSON answers |
| `--allow-host NAME[:PORT]` | A `Host` header to accept besides the loopback names. Repeatable. Needed for any address that is not loopback |

The HTTP mode has no sign-in. Anyone who can reach the port can search through it, so keep it on loopback or behind something that checks who is asking. It refuses a request with an `Origin` header, so a web page cannot use it. `/healthz` checks `Host` too, so a health probe must send an allowed name.

A client has 15 seconds to send a whole request and 15 more to read the answer. 64 connections can be open. When all are taken, a new one takes the place of the one that has waited longest for its client.

## Limits

One request for one person's question is use. Harvesting is not. When a limit is reached, the error says how many seconds to wait. The server does not retry, and it logs no query.

## License

AGPL-3.0-or-later. An agent that talks to this server over MCP does not link to it. If you change the server and serve it over a network, offer that source and set `SOURCE` in the file to where it is.
