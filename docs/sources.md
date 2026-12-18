# Connecting the sources

The refresh reads every source itself, as plain code. Each is connected once, on the board's
Settings page or from a terminal. A source left out is skipped and named under "Could not check".

| Source | How it is read | What you do once |
| --- | --- | --- |
| Git | The repositories on this machine | Nothing |
| GitHub | The `gh` command | `gh auth login` |
| Azure DevOps | A personal access token saved on this machine | Paste it in Settings |
| Linear | Its MCP server, the one your agent uses | Press **Connect** in Settings |
| Wispr Flow (optional) | Its MCP server | Press **Connect** in Settings |
| Slack (optional) | Slack's MCP server, with a user token of a Slack app of your own | Make the app, paste its token in Settings |

**Linear: Connect** signs the refresh in to the same MCP server the agents use, and opens
its approval page in your browser. The board asks for read access only. MCP is only a way
of calling a server, so plain code can do it: no agent or model takes part.

**Azure DevOps: a personal access token.** Make one at
`https://dev.azure.com/<organization>/_usersSettings/tokens` with the **Code (Read)**
scope, for the organization your projects use, and paste it in the Azure DevOps row of
Settings. The board tries it against each organization before keeping it, and reads the
pull requests with it from then on: no server to keep running, and no sign-in tab. When it
expires, the refresh says so and the row asks for a new one.

The same from a terminal. The token is asked for, so it never lands in your shell history:

```bash
tickets connect azure --token
```

```bash
tickets connect linear
```

`tickets connect` alone says what is connected, and `tickets disconnect linear` or
`tickets disconnect azure` forgets a sign-in or the token. Both are kept in the macOS
Keychain (items `tickets-board-mcp-linear` and `tickets-board-mcp-azure-pat`), or elsewhere
in `~/.config/tickets-board/connections.json`, readable by you only.

**Shared, or a project's own.** Settings for all projects holds the shared sign-ins, used by
every project. A project's Settings page shows how each of its sources is read and changes that
project only: when its tickets, pull requests or talk are in another Linear workspace, GitHub
account, Azure DevOps organization, Jira account, Slack workspace or Wispr Flow account, give it
a sign-in of its own with **Use its own …** (or **Sign in for this project** for Wispr Flow). It
is read with that one before the shared one, even when nothing is shared, and the other projects
are not touched. **Use the shared …** forgets it again. Slack and Wispr Flow can also be turned
off for one project while they stay on for the rest (`talk_off` in its entry in the projects
file). From a terminal:

```bash
tickets connect github --project acme
```

`linear`, `azure`, `jira` (asks for the Atlassian email too) and `slack` work the same way, and
`tickets disconnect github --project acme` forgets it. Wispr Flow signs in through the browser,
so its own sign-in is made on the board.

**Slack and Wispr Flow** are optional. Once connected, the refresh searches each for the id of
every open ticket on the board, and a ticket's details show the newest messages and meetings that
name it: who wrote it and where, the line that names the ticket, and a link to the message or the
meeting's notes. An agent refresh gives them to the agent too, who reads a
question or decision there as it reads a comment. The rules read one thing from Slack: your
reply. When someone writes to you there about one of your tickets and you write back in that DM
or thread, the message shows **You replied** with your words, and a question that person left on
the ticket before it counts as answered, so the card stops asking you to answer. A refresh that
cannot read Slack or Wispr Flow goes on without them and says so.

Slack does one thing more: **a Slack message that asks you about a ticket brings it onto the
board**, as a mention of you on a Linear or Jira ticket does. A message counts when someone
else wrote it in the last 14 days, it is a DM to you or names you with @, and it names a ticket
with one of the project's prefixes; only the first ticket it names is the one asked about. The
ticket shows under Your move with an **Asked in Slack** pill and the message quoted, such as
*Dana Lee wrote to you in Slack: "Could you take ABC-1?"*. A ticket assigned to you is already
on the board, so the ask changes nothing there. One assigned to nobody stays until someone is
assigned, whatever you replied, since a "sure" does not take it; assign it to yourself and it is
yours. One assigned to someone else leaves once you reply in that DM, or in the message's
thread, or comment on the ticket. Snooze it to put it away for a while, or **Dismiss** it from
its menu (or `x` on its row) when there is nothing for you to do on it for now. Any card can be
dismissed: it leaves the board until a refresh finds something new on it that is your move, such
as a new question, a mention or a review, and then it comes back with a notice. Something new
that leaves the move with someone else, or the ticket closing, keeps it away. Dismissed by
mistake? **Undo** right after, or **Dismissed**, beside Done recently, lists your dismissals;
**Bring back** puts the ticket back at once. These searches, a few per
prefix and one per unanswered ask, run at most every 10 minutes.

- **Wispr Flow: Connect** under Accounts in Settings opens Wispr Flow in your browser to approve
  the board, as Linear does (or `tickets connect wispr`).
- **Slack: a user token.** Slack's MCP server only works with a Slack app, and it sends a
  sign-in back only to an https address, which the board on your machine does not have. So
  make an app of your own: at <https://api.slack.com/apps>, **Create New App**, **From a
  manifest**, pick your workspace and paste [examples/slack-app.json](../examples/slack-app.json).
  It asks only to search messages and read names. Under **Agents**, turn **Slack Model
  Context Protocol (MCP) Server** on; a manifest cannot, and without it Slack's server answers
  400. **Install to Workspace** (again, if it asks), then copy the
  **User OAuth Token** (it starts with `xoxp-`) from **OAuth & Permissions** and paste it in the
  Slack row of Settings (or `tickets connect slack`, which asks for it). The board tries it
  against Slack's MCP server before keeping it. Your workspace may need an admin to approve
  the app.

Each ticket is searched over the last 14 days, again at most every 10 minutes, and a refresh
searches at most 10 tickets in each, so a busy board stays within their limits. The messages
and meetings found are kept with the saved run on this machine and shown only on your board.
`tickets disconnect slack` or `tickets disconnect wispr` forgets the token or sign-in, kept as
`tickets-board-mcp-slack` and `tickets-board-mcp-wispr` with the others. One project can be
searched in another Slack workspace with a token of its own, or not at all (see **Shared, or a
project's own** above).

`tickets connect azure` without `--token` signs in through the `@azure-devops/mcp` server
instead. That server forgets its sign-in when it stops, so the board keeps one running and
asks for a sign-in each time the board starts; the token is the steadier way.

Without MCP, each source has another way in, and the refresh uses it when it is there:

- **Linear:** a personal API key in `LINEAR_API_KEY`, in the Keychain item
  `tickets-board-linear`, or in `~/.config/tickets-board/linear-key`. Create and save it
  yourself; do not give it to your agent.
- **Azure DevOps:** a token in `AZURE_DEVOPS_PAT` (used before the shared saved one, after a project's own), or `az login`.

## Jira

A project reads Jira with `"tracker": "jira"` and `"jira": {"site": "acme.atlassian.net"}`;
its ticket prefixes are then its Jira project keys. The sign-in is your Atlassian email and an
API token made at id.atlassian.com/manage-profile/security/api-tokens, added once per site
under Accounts in Settings (or `JIRA_EMAIL` and `JIRA_API_TOKEN` in the environment). A done
status named like Won't Do, Cancelled or Duplicate counts as cancelled. To try Jira without a
site, `dev/fake_jira.py` stands in for one; its first lines say how.
