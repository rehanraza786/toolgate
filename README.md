# toolgate

An MCP proxy for GitHub Copilot that learns which tools you actually use and loads only those.

Copilot connects to toolgate as one MCP server. toolgate connects to all your real servers (GitLab, lean-ctx,
Chrome DevTools, …) and shows Copilot:

- **your hot tools**: the ones you've used at least `min_calls` times in the last `window_days`, up to `max_hot`
- **`search_tools`**: finds any other tool by keywords and returns its input schema
- **`call_tool`**: runs a tool found that way

Every call is logged. When a tool reaches the threshold, toolgate promotes it and tells Copilot to reload the
tool list. Tools that stop being used drop out of the window and go back behind search. On day one only the two
fallback tools are loaded (`bootstrap: "search"`), so your hot set builds up from real use.

## Setup

### VS Code: one click

[![Install in VS Code](https://img.shields.io/badge/VS_Code-Install_toolgate-0098FF?style=flat-square&logo=visualstudiocode&logoColor=white)](https://vscode.dev/redirect?url=vscode:mcp/install%3F%7B%22name%22%3A%22toolgate%22%2C%22command%22%3A%22uvx%22%2C%22args%22%3A%5B%22--from%22%2C%22git%2Bhttps%3A%2F%2Fgithub.com%2Frehanraza786%2Ftoolgate%22%2C%22toolgate%22%2C%22serve%22%5D%2C%22env%22%3A%7B%22TOOLGATE_WORKSPACE%22%3A%22%24%7BworkspaceFolder%7D%22%7D%7D)
[![Install in VS Code Insiders](https://img.shields.io/badge/VS_Code_Insiders-Install_toolgate-24bfa5?style=flat-square&logo=visualstudiocode&logoColor=white)](https://insiders.vscode.dev/redirect?url=vscode-insiders:mcp/install%3F%7B%22name%22%3A%22toolgate%22%2C%22command%22%3A%22uvx%22%2C%22args%22%3A%5B%22--from%22%2C%22git%2Bhttps%3A%2F%2Fgithub.com%2Frehanraza786%2Ftoolgate%22%2C%22toolgate%22%2C%22serve%22%5D%2C%22env%22%3A%7B%22TOOLGATE_WORKSPACE%22%3A%22%24%7BworkspaceFolder%7D%22%7D%7D)

Needs [uv](https://docs.astral.sh/uv/getting-started/installation/). VS Code adds toolgate to your user `mcp.json` and
starts it. On its first start toolgate takes over every other server in that file (keeping a `.toolgate.bak` backup),
so there is nothing else to run. If one of those servers uses a prompted secret (`${input:...}`), restart toolgate once
so VS Code can ask for it.

The same from a terminal:

```bash
code --add-mcp '{"name":"toolgate","command":"uvx","args":["--from","git+https://github.com/rehanraza786/toolgate","toolgate","serve"],"env":{"TOOLGATE_WORKSPACE":"${workspaceFolder}"}}'
```

### Other clients, or without uv (about 2 minutes)

```bash
pip install git+https://github.com/rehanraza786/toolgate    # Python 3.10+
toolgate import --dry-run         # shows every MCP server it found in your Copilot configs
toolgate import --rewrite         # moves them into toolgate and puts toolgate in their place
```

Then restart MCP servers in Copilot (Command Palette → **MCP: List Servers** → toolgate → **Restart**).

`import` reads:

| Client | File |
|---|---|
| VS Code (Stable, Insiders, profiles) | `<user dir>/mcp.json`, plus `mcp.servers` in `settings.json` (remove that one by hand) |
| Workspace | `.vscode/mcp.json`, `.mcp.json` in the current folder |
| Copilot CLI | `~/.copilot/mcp-config.json` |
| Visual Studio | `~/.mcp.json` |
| JetBrains | `github-copilot/intellij/mcp.json` |

Each rewritten file gets a `.toolgate.bak` backup next to it. Secrets that VS Code prompts for (`${input:...}`)
stay in VS Code: toolgate's entry passes them through as `TOOLGATE_INPUT_<id>` environment variables.
For the Copilot CLI or other clients, put them in `~/.toolgate/.env` (`TOOLGATE_INPUT_gitlab_token=...`).

## Adding and removing servers

- **Add**: add the server the way you normally would (VS Code's **MCP: Add Server**, or edit `mcp.json`) in any
  config that already lists toolgate. Within about 3 seconds toolgate takes the server over, removes it from that
  file so it isn't loaded twice, connects it, and makes its tools searchable. If the new server needs a prompted
  secret, restart toolgate once so VS Code can ask for it.
- **Remove**: `toolgate remove <name>`, or delete it from `~/.toolgate/servers.json`. A running toolgate drops it
  within seconds.
- `toolgate list` shows what's managed. Editing a server's entry in `servers.json` restarts that server.

Workspace `.vscode/mcp.json` files are left alone unless you run `toolgate import --rewrite` yourself, because
they're usually committed for the whole team. Servers moved out of a workspace file run in every workspace.

## Seeing what it does

```bash
toolgate stats   # example output below
```
```
servers: 6   tools known: 141   calls logged: 312
tool definitions per request: ~21,400 tokens without toolgate, ~2,300 with it
calls in the last 14 days: 270 went straight to a loaded tool, 42 needed search_tools first

calls  hot  tool   (last 14 days)
   58  yes  gitlab/get_merge_request
   31  yes  chrome-devtools/take_screenshot
   ...
```

The token numbers are estimates (about 4 characters per token) from the cached tool definitions.

## Compared with Copilot's own tool search

Copilot now defers tool definitions itself: VS Code keeps a core set of tools loaded and loads the rest after the
agent searches for them, and Copilot CLI does the same on supported models once you have more than about 30 tools.
With that on, the "without toolgate" figure above overstates what toolgate saves, because Copilot already leaves
many definitions out. What toolgate adds:

- **Your own hot set.** Copilot's always-loaded tools are the same for everyone. toolgate loads the tools *you*
  call most, so they need no search step, and lets the rest drop out after `window_days`. The last line of
  `toolgate stats` shows how many of your calls went straight to a loaded tool and how many needed a search first.
- **The same behavior everywhere.** It works on every model and in every client that speaks MCP, including setups
  where Copilot's tool search isn't active.
- **Control.** `blocked` keeps tools out entirely (`"*/delete_*"`), `pinned` keeps them in.

To measure it in your own setup, run the same tasks for a few days with toolgate and a few days without it, both
with Copilot's tool search on, and compare the token usage Copilot reports.

## Settings (`~/.toolgate/servers.json` → `"settings"`)

| Key | Default | Meaning |
|---|---|---|
| `max_hot` | 25 | most tools loaded directly (pinned ones always are) |
| `min_calls` | 2 | successful calls within the window before a tool is promoted |
| `window_days` | 14 | usage older than this is ignored, so unused tools fall back out |
| `pinned` | `[]` | `"server/tool"` globs that are always loaded, e.g. `"lean-ctx/*"` |
| `blocked` | `[]` | globs that are never loaded or callable, e.g. `"*/delete_*"` |
| `bootstrap` | `"search"` | with no usage yet: `"search"` loads only the fallback tools, `"all"` loads everything |
| `max_description_chars` | 0 | shorten long tool descriptions (0 keeps them whole) |
| `auto_adopt` | true | take over servers added next to toolgate |

Changes are picked up live.

## Updating

```bash
pip install --upgrade git+https://github.com/rehanraza786/toolgate
# or, if you installed with the VS Code button:
uvx --refresh --from git+https://github.com/rehanraza786/toolgate toolgate --help
```

Then restart toolgate in Copilot. Your servers, settings and usage history live in `~/.toolgate` and are kept.

## Notes

- Promotion is announced both ways: with `notifications/tools/list_changed` for older protocol versions, and over
  `subscriptions/listen` for 2026-07-28 clients. A client that ignores both sees new tools after a restart, and
  `call_tool` works in the meantime.
- If two servers expose a tool with the same name, both get prefixed: `gitlab__search`, `lean-ctx__search`.
- A server that crashes is restarted automatically. The call that hit the crash returns an error rather than
  being retried, in case it already had side effects.
- Remote servers that need a browser sign-in (for example GitLab's hosted MCP at `https://gitlab.com/api/v4/mcp`)
  work as they are: the first time one asks for it, toolgate opens the sign-in page in your browser and keeps the
  tokens in `~/.toolgate/oauth/<server>.json`, readable only by you, refreshing them as needed. The sign-in
  page returns to `http://127.0.0.1:33418/callback`, so that port must be free while you sign in. If you cancel or
  don't finish within 5 minutes, toolgate leaves that server off until you restart it. A server with an
  `Authorization` header in its config keeps using that header.
- Servers contributed by VS Code extensions aren't in any `mcp.json`; turn those off in Copilot's tools picker.
- Usage is per person (`~/.toolgate/usage.db`). Point `TOOLGATE_HOME` at a shared folder to pool it.
