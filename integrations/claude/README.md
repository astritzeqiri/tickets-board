# Claude desktop app extras

Everything here is optional. The ticket check and the board work without it.

## Chat titles that follow the ticket

`chat-title-stage.py` is a Stop hook. At the end of each turn it works out the stage of the
chat's ticket from git and, only when the stage changed, asks the chat to rename itself to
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

## New chat and Open chat buttons

With `"agent": "claude"` in `board.json` (or `"chat_links": "claude"` with any agent), the
board's **New chat** button opens the Claude desktop app on a new session in the ticket's
repository with the prompt filled in. The app asks before it uses the folder and never
sends the prompt by itself.

**Open chat** needs no setting: the board finds the app's chats itself (see "Chats about a
ticket" in the main README). If you start the app with its own data folder, list that
folder under `claude_app_dirs` in `board.json`. With two copies of the app installed, the
link opens in whichever one the system hands `claude://` links to.

## Azure DevOps in the headless refresh

`claude -p` only sees the MCP servers of the profile it runs with. To give the refresh an
Azure DevOps server without adding it to that profile, copy `examples/mcp.json` to
`~/.config/tickets-board/mcp.json` and fill in your organization.
