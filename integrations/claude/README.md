# Claude desktop app extras

Everything here is optional. The ticket check and the board work without it.

## Session titles that follow the ticket

`chat-title-stage.py` is a Stop hook. At the end of each turn it works out the stage of the
session's ticket from git and, only when the stage changed, asks the session to rename itself to
`<icon> <TICKET>: <description>`.

| Icon | Stage |
| --- | --- |
| 📋 | Not started |
| 🚧 | In progress |
| 📝 | Plan written, waiting for review |
| 👀 | Pull request open |
| ⏳ | Waiting on something else |
| 🔀 | Merged, not deployed |
| 🧪 | On staging |
| 🚀 | On production |
| ✅ | Closed |

Add it to `~/.claude/settings.json`, with the path to this repository:

```json
{
  "hooks": {
    "Stop": [
      {"hooks": [{"type": "command", "command": "python3 /path/to/tickets-board/integrations/claude/chat-title-stage.py"}]}
    ]
  }
}
```

It does nothing outside the desktop app, and it never fails a turn.

## New session and Open session buttons

When the Claude desktop app is installed, the board's **New session** menu has a Claude
entry that opens the app on a new session in the ticket's repository with the prompt
filled in. The app asks before it uses the folder and never
sends the prompt by itself.

**Open session** needs no setting: the board finds the app's sessions itself (see "Sessions about a
ticket" in [docs/board.md](../../docs/board.md)). If you start the app with its own data folder, list that
folder under `claude_app_dirs` in `board.json`. With two copies of the app installed, the
link opens in whichever one the system hands `claude://` links to.

## Azure DevOps in the headless agent check

`claude -p` only sees the MCP servers of the profile it runs with. To give the agent check an
Azure DevOps server without adding it to that profile, copy `examples/mcp.json` to
`~/.config/tickets-board/mcp.json` and fill in your organization.
