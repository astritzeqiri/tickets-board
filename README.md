# Ticket board

A morning check of every ticket you have in flight, on a small local board.

Code reads your ticket tracker, your pull requests and your local git, cross-checks them,
judges every ticket by rule, and answers one question: **what should I work on today?**
The AI agent you already use runs the refresh and writes the report, or the board refreshes by
itself every few minutes. The result is saved on your machine and shown on the board:

- **Your move**, with today's top three first and the reason each comes first
- **Waiting on others**, with who and for how long
- **Not started** and **Done recently**
- **Mismatches**, where the sources disagree (merged but the ticket is still "In Review",
  a pull request with no reviewer, a branch that was never pushed)

The refresh only reads. It never comments, changes a ticket or a pull request, pushes or commits.
The one thing that writes is **Take action**: you type what to do on a ticket's card, and it
changes that ticket and nothing else (see [Take action](#take-action)).

## Set it up with your agent

Paste this to the AI agent you use, on the computer you want it on:

> Set up https://github.com/astritzeqiri/tickets-board on this computer. Read its SETUP.md and follow it.

The agent clones the repository, installs the skills, asks which tracker and pull-request
host you use, helps you connect them, sets up your project and runs the first refresh. It
asks before it installs anything else, and every sign-in is yours to do: it never handles
a password or a token. [SETUP.md](SETUP.md) is the guide it follows.

To do it by hand instead, see [Set it up by hand](#set-it-up-by-hand).

## What it works with

| | Supported |
| --- | --- |
| Agents | Any agent that can read a file and run a shell command. Skills are installed for Claude Code, Codex, Cursor, Gemini CLI and OpenCode. |
| Ticket tracker | Linear, through the agent's Linear connector or MCP server; Jira Cloud, with an API token. Each project picks its own |
| Pull requests | GitHub (`gh`), Azure DevOps (a personal access token, or its MCP server) |
| What is said about a ticket (optional) | Slack messages and Wispr Flow meeting notes that name it, through their MCP servers; a Slack message asking you about a ticket brings it onto the board |
| The board's agent refresh | Claude Code and Codex built in; any other agent by giving its command line |
| System | macOS or Linux, Python 3.8 or newer, git |

The refresh reads the sources itself: Linear through the same MCP sign-in your agent uses,
Jira with your Atlassian email and an API token, GitHub through `gh`, and Azure DevOps with a
token you paste on the board. No key is typed
into a session. When the board cannot read a source, the agent's own connectors can stand in.

## Set it up by hand

1. Get the code and install it:

   ```bash
   git clone https://github.com/astritzeqiri/tickets-board.git ~/tickets-board
   ```

   ```bash
   ~/tickets-board/install.py
   ```

   The installer finds the agents on the machine and writes four skills (`tickets`,
   `tickets-setup`, `ticket-check` and `ticket-take-action`) into each one's skills folder. It also links the `tickets` command into
   `~/.local/bin` and creates the settings folder `~/.config/tickets-board`. It changes no
   agent's own settings. `--agent codex` limits it to the agents you name, and
   `--skills-dir PATH` adds any other folder an agent reads skills from.

2. Connect the sources to your agent, if they are not connected yet:

   - **Linear**: your agent's Linear connector, or Linear's MCP server
     (`https://mcp.linear.app/mcp`).
   - **GitHub**: `gh auth login`.
   - **Azure DevOps**: the `@azure-devops/mcp` server (see `examples/mcp.json`).

   [SETUP.md](SETUP.md) has the command for each agent.

   A source you leave out is skipped and listed on the board under "Could not check".

3. Check the machine:

   ```bash
   tickets doctor
   ```

4. Open your agent in one of your project's repositories and ask for a ticket check:
   `/tickets` where the agent has slash commands, otherwise "run the tickets skill".

   To recheck only the ticket a session is about, ask for `/ticket-check` in that session, or
   `/ticket-check ABC-1` to name one. It reads git, the tracker and the pull request for
   that ticket and says where it stands and what changed.

   On the first run it finds no project for the folder and asks four things: the folder
   that holds the project's repositories, a short name, the ticket prefixes (`ABC` for
   `ABC-123`), and where the pull requests live. It guesses each answer from the
   repositories it finds. Then it runs the refresh and opens the board.

5. Open the board: <http://localhost:4777>. To start it by hand:

   ```bash
   tickets board
   ```

   The board stops when the machine restarts; the same command starts it again, and
   `tickets stop` stops it. On a Mac it can start by itself: see
   [Starting at login](#starting-at-login-macos).

### An agent that has no skills folder

Tell it:

> Read `~/tickets-board/skills/tickets/SKILL.md` and follow it.

That is all the installer's skills do, so this works with any agent.

## The board

- Click a card for what happened last, the next step and the pull request links.
- **New session** is a button in two parts. The left part starts the session in the project's
  default agent (the first one found on the machine, the Claude app where it is installed,
  unless the project's Settings tab names another); the chevron on its right is a menu of
  the other agents. Claude and Codex open their app
  with the prompt filled in and the ticket's repository chosen; neither sends the prompt
  for you. A terminal agent's entry copies the command that starts it in that folder.
  A ticket with no branch or pull request yet starts in its family's repository (its
  sub-issues', else its parent's). When none is known the menu asks for the folder: the
  ones that agent already works in first (read from the agent's own records, Codex's
  with the names it gave them), then the project's other repositories, then the
  project's own folder. **Open in another folder** asks the same of any other ticket.
  The choice is for that one session and is not kept.
- Each card lists the sessions about its ticket, from every agent (see below).
- A ticket stays in its column while a session works on it: a blue **Running** pill, with how
  long, takes the place of its session button and opens the session. A session that asks you something
  (**Needs your input**, **Waiting on your reply**) puts what it asks in the bar across the
  card's top and moves the ticket to **Your move**. Beside the search, "2 need you · 3 running"
  counts them, and a click shows the next one. A session whose title leads with ⏳ is parked on
  someone else and moves nothing.
- Each column leads with the tickets being worked on: a session waiting on you, then one at work,
  then one that was live in the last 12 hours, so a ticket keeps its place when its session stops
  and you carry on there (one a session asked something stays in **Your move** as long). This is
  kept in the browser. In **Your move** the tickets you can act on come next, in focus order,
  and last the ones that only wait to reach production (**Follow to production**, **On
  production**).
- Click a repository label to show only that repository. `f` or `/` searches by id, title, person,
  repository, reason, status or priority (every word must match, in any order), and `?` lists the
  keys: `j` and `k` move between tickets, `c` opens a ticket's session, `s` snoozes it for a day.
  The single-letter keys can be turned off in that list; the choice is kept in the browser.
- **Hide** puts a mismatch away on later runs too; **Hide all** in the mismatches list does
  every one. **Snooze**, under the three dots beside a ticket's chevron, takes a ticket off the board for
  a day, a week, or until a date you pick. Each acts at once and offers **Undo** for a few seconds; a snoozed ticket can also be
  woken from the Snoozed list, and a hidden mismatch brought back from the mismatches list.
- A source the last refresh could not read is named in a line under the header, with a way to
  its Settings.
- **History** lists every change the refresh has seen, by day. Click a ticket's id to see only
  its changes.
- Settings come in two places. **Settings** on the main page is for every project: the
  accounts this machine signs in to, the automatic refresh, what an agent refresh runs (Claude
  Code or Codex, its model, effort and time limit), and what the New session menu offers. A
  project's own **Settings** tab says what that project reads (its tracker, ticket prefixes,
  Azure DevOps repositories and GitHub owners) and can change any of those defaults for that
  project alone; a setting it leaves alone follows the one for every project. Everything else
  in `board.json` is shown there and changed in the file.
- Keys: `j` `k` move, `Enter` opens, `f` or `/` searches, `r` refreshes, `Esc` clears.

The page loads React from `esm.sh`, so it needs an internet connection. It is served on
`127.0.0.1` only and refuses requests from other sites.

## Starting at login (macOS)

```bash
tickets autostart on
```

From then on macOS starts the board when you log in, and starts it again if it ever
quits. A ticket icon in the menu bar shows how it is doing:

| Dot | Meaning |
| --- | --- |
| Green | The board is running |
| Orange | An agent refresh is running |
| Red | The board does not answer |

The icon's menu opens the board, restarts it, or starts it when it is down. "Hide this
icon" removes the icon until the next login; the board keeps running.

The icon also sends a macOS notification when a refresh puts a ticket back with you: it was
waiting on someone else and now the move is yours, or a new ticket of yours needs you. A
snoozed ticket stays quiet, and more than three at once come as one. Clicking it opens the
board. macOS asks once whether "Ticket board" may send notifications; System Settings →
Notifications → Ticket board turns them off or changes how they show.

- `tickets autostart status` says what is set up and what is running.
- `tickets autostart off` stops the board and the icon and removes both login items.
- While autostart is on, `tickets stop` is a restart, since macOS starts the board again.
- The board's output goes to `~/.cache/tickets-board/board.log`.

It writes two files into `~/Library/LaunchAgents` and nothing else. The first time, macOS
shows a "Background Items Added" notice; that is this. The icon is a small Swift program
built on your machine from [integrations/macos](integrations/macos), which needs Apple's
Command Line Tools (`xcode-select --install`). Without them the board still starts at
login and the icon is left out.

A login item does not see your shell's settings, so `autostart on` saves the `PATH` of
the terminal it ran in, for an agent refresh to find your agent, `gh` and `npx`. Run it
again after you install one of those somewhere new.

## Sessions about a ticket

The board finds the sessions itself, by reading what each agent saves on this machine. No
agent is asked, nothing leaves the computer, and it works for a session you had last week in
another agent. A session belongs to a ticket when it was started inside the project's folder
and the ticket's id is in its title (or in its folder's name, or, for a titled session, in its
branch). So name a session after its ticket and it shows up.

A ticket named in the title of a session you used in the last 30 days, and have not archived,
is on the board even when Linear assigns it to someone else or to nobody. Its card says
whose it is, and the board notes that it is not assigned to you. Once it is closed it stays
for three days, as yours do.

| Agent | Read from | On the board |
| --- | --- | --- |
| Claude desktop app | its `claude-code-sessions` records | **Open session** opens it in the app |
| Claude Code in a terminal | `~/.claude/projects` | copies `claude --resume <id>` |
| Codex app | `~/.codex/session_index.jsonl` and `sessions/` | **Open session** opens it in the app |
| Codex in a terminal | the same | copies `codex resume <id>` |
| Cursor | `~/.cursor/chats` | copies `cursor-agent --resume <id>`; matched by folder name only, as its records carry no title |

The Claude and Codex desktop apps each have a link that opens one session. For a terminal
session the button copies the command, with the folder, to paste into a terminal.

The board also shows what a session is doing now, where the agent records it:

| Agent | Read from | What it can say |
| --- | --- | --- |
| Claude (app and terminal) | the status file Claude Code keeps per open session, `~/.claude/sessions/<pid>.json`, and the app's note on how the last turn ended | running; needs your input (a question in the middle of a turn); waiting on your reply (the turn ended with something it needs from you); parked (open, between turns, and its title leads with ⏳); idle |
| Codex | the end of the session's session file, where a turn starts and ends | running, or nothing |
| Cursor | nothing | nothing |

Only a Claude session that is open has a status: one whose process has ended says nothing,
whatever its last turn asked. A session matched to a ticket by its branch alone shows its
status on the card, and does not move the ticket to **Your move**. The page reads
this again every half minute.

These are the agents' private formats, not a published interface, so an update to an agent
can break its reader. Each reader fails on its own: the board then shows no sessions for that
agent and carries on. `tickets chats` prints what was found and what each reader said.

A Claude desktop app started with its own data folder (`--user-data-dir`) is found when
that folder is listed in `board.json`: `"claude_app_dirs": ["~/second-claude-profile"]`.
Claude Code sessions of a second profile are found through `profile_dir`.

## The automatic refresh

[docs/how-it-works.md](docs/how-it-works.md) follows one refresh from start to finish: what
starts it, what it reads, the rules, where an agent comes in, and what the board shows.

The board can keep itself up to date, judging every ticket by rule, with no agent and no tokens.

```bash
tickets watch on
```

Every two minutes the board reads the sources itself, as plain code, which costs nothing.
A commit, a push, a new branch, a checkout or a plan written on this machine starts a refresh
within seconds. Changes in Linear or a pull request wait for the next refresh, or **Refresh**.
Each ticket gets a print of the facts it rests on, and the print says whether it changed.

Then every ticket is judged by rule: code works out its stage, whose move it is, the
reason chip and its two lines, from the facts alone. It reads who a comment mentions,
whether it asks something, and quotes its first sentence. A refresh takes seconds and costs
nothing. The rules are `judge()` and `cross_check()` in `tickets/watch.py`; what they cover
is in `docs/rules.md`. An agent judges only when you ask for one: **Refresh with agent**, in the menu beside Refresh, has it word
every ticket. Its words stay on a ticket until the ticket changes.

Either way, nothing is saved when nothing changed, and a changed ticket is marked new for the day.
A project can judge its own way, or refresh on its own timer, from its Settings tab.

"Refreshed … ago" at the top of the board says when it last looked. The switch, and how
often it runs, are on the board's Settings page.

You don't have to wait for the next refresh:

- **Refresh**, beside "Refreshed … ago", runs the refresh at once, even when the automatic one is off.
- **Refresh**, under the three dots beside a ticket's chevron, does the same, and judges that ticket again even if
  nothing about it changed. Use it right after you move a ticket in Linear. From a terminal:
  `tickets watch --project acme --ticket ABC-1`, whose answer carries that ticket's facts,
  card, mismatches and history.
- To have the agent read one ticket's comments and word its card, for a few tokens, add `--agent`
  to that command. On the board, the agent only refreshes every ticket at once.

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
  manifest**, pick your workspace and paste [examples/slack-app.json](examples/slack-app.json).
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

- `tickets watch status` says which sources this machine can read, and when each project
  was last refreshed.
- `tickets watch` runs one refresh now; `--dry-run` says what it would do and does nothing.
- `tickets watch compare` lists where the agent's last answers and the rules disagree. Each
  ticket the agent judges keeps the rules' answer beside its own, under `rule`.
- `tickets watch off` stops the automatic refresh. The board then changes only when you
  press Refresh.

A source that cannot be read is named, and the refresh waits for it rather than judge on half
the facts. When the agent fails on a set of changes, it is tried on the same set again
after half an hour, not on every refresh.

It only reads. It never changes a ticket or a pull request.

## Take action

Three quick actions need no agent. The **Status** menu in a card's details lists the statuses
the tracker lets the ticket move to, and picking one sets it at once. The **Assignee** menu
lists the people who can take it, with Assign to me and Unassign first. Both menus search as
you type, and Enter picks the first match only once something is typed. The **Comment**
button under the details opens a box to write one. Above the box it shows what the comment
would answer: who is waiting on your reply, the ticket's newest comments, and a Slack
message still waiting for you. **Post** (or Cmd+Enter) posts what you wrote to the ticket
exactly as written.

For anything else, the agent does it:
open a card's details (or press `a` on its row), type what to do in the **Ask** box, and
press **Ask**:
"mark it done", "assign it to Marko", "high priority and tell them it blocks the release",
"ignore it", "snooze it until Monday". The chat about the ticket opens, and the agent says
what it understood as a question: "Move ABC-1 to Done and tell Marko it shipped?" Nothing
changes until you press **Do it** there, or answer yes. Then the board's agent does it in
the background with the `ticket-take-action` skill, and the chat and the card say what
changed, or why nothing did.

It can set the status, the assignee and the priority, comment, and, on the board only,
ignore the ticket (it moves under **Dismissed**, where **Bring back** returns it) or snooze it.
It does nothing else: no descriptions, labels, links, deletions, pull requests or git.

**What the run may do.** With Claude Code the agent may read the skill and run
`tickets act` on that one ticket, and nothing more: no MCP servers, no other commands,
no saved session. `tickets act` refuses every other ticket. It writes with the project's Linear API key,
or the Jira token, when there is one. Otherwise Linear needs a sign-in of its own that may
change tickets, as the refresh's own only reads: the card offers **Connect Linear for Take
action** until it is made. The card says **Done** only when `tickets act` changed something,
and **Nothing changed** with the reason when it did not. A name that fits more than one person or status, or none, changes nothing:
the card lists the choices. With Codex it runs in the `workspace-write` sandbox.

In any session, `/ticket-take-action ABC-1 mark it done` does the same.

## Ask about a ticket

The same box takes questions: "where are we with this ticket", "who is it waiting on?",
"what did Dana ask for in the review". The chat about that ticket opens, the board's agent
answers, and you can ask follow-ups or tell it what to do.

The agent answers from what the board reads about the ticket: its status and comments in the
tracker, its pull requests with their reviewers and unresolved threads, git, what was said in
Slack and in meetings, the card, and the ticket's history on the board. The first question
reads the sources again, which takes a few seconds; the next ones within five minutes do not.
It does not read the ticket's description or a pull request's diff, and says so when a
question needs them. An answer links what it names: the pull request, a comment, a Slack
message, a meeting, and any ticket id.

The agent that answers has no tools, as in a refresh, and changes nothing itself. When what
you wrote is a change, it only asks you to confirm it; Take action makes the change after
your yes. Each answer uses tokens.

The conversation is saved per ticket (`asks-<project>.json` in the settings folder). The first line
of the box in a card's details then shows your last message: a click on it opens the chat again with
everything asked and answered so far. Before anything is asked, that line opens an empty chat. **Clear** in the chat forgets it. A long conversation
drops its oldest messages by itself: the newest 40 are kept, and the agent is given the
newest 12 with each question, along with all the facts.

## The agent refresh

An agent refresh has an agent judge and word every ticket, and shows its log and token
use. **Refresh with agent**, in the menu beside the board's Refresh button, starts it, as does
**Run an agent refresh…** in a project's settings; both ask first. While it runs, the board's header shows how far it is, with its log and a way to stop it.

**Code gathers, the agent judges.** The board reads the tracker, the pull requests and git
itself, then hands the agent one page of facts: each ticket's status, latest comments,
branches, pull requests and unresolved review comments. The agent starts with no tools, no
servers and no project instructions, reads what the comments mean, and answers with its
judgement and wording in one model call. Code fills in the rest and saves. The rules it
judges by are in `tickets/judge.md`.

On the project this was measured on, an agent refresh of 17 tickets went from 13 model calls and
about 750,000 tokens read to one call and about 10,000.

`~/.config/tickets-board/board.json` says which agent runs:

```json
{
  "agent": "claude",
  "model": "sonnet",
  "effort": "medium",
  "timeout_minutes": 25
}
```

| Key | Meaning |
| --- | --- |
| `agent` | `claude`, `codex`, or any name when `command` is given |
| `binary` | Path to the agent's program, when it is not on the `PATH` |
| `model`, `effort` | Passed to the agent. A small model at medium effort is enough for this job. |
| `profile_dir` | A second profile to run as: sets `CLAUDE_CONFIG_DIR` for Claude Code, `CODEX_HOME` for Codex |
| `command` | Any other agent: its command line as a list. `{prompt}` is replaced by the instructions; without it they are sent on standard input. `{project}` and `{cwd}` are also replaced. |
| `claude_app_dirs` | Extra Claude desktop app data folders to look for sessions in |
| `new_chat` | What the **New session** menu offers, as a list of `claude`, `codex` (the apps), `claude-code`, `codex-cli`, `cursor-agent` (terminal). Default: whatever is installed on the machine. |
| `default_chat` | The one of those that the **New session** button starts by itself; the others are in the menu on its chevron. Default: the first one the menu offers. A project can name its own in its Settings tab. |
| `timeout_minutes` | The run is stopped after this long |
| `watch`, `watch_minutes` | The automatic refresh on or off, and how often it runs (default every 2 minutes) |

`examples/` has a starting file for Claude Code, Codex and a custom command.

**What the run may do.** Nothing but answer: Claude Code and Codex are started with no tools,
no servers, no skills and no project instructions, and Codex in its read-only sandbox. When
code cannot read a source, an agent refresh stops and names it, rather than run the agent on
half the facts. With a custom command, what the agent may do is whatever that command line
allows: give it the narrowest mode the agent has.

**What has been tested.** Claude Code runs the agent refresh end to end. The Codex command
line starts and its output is parsed, but a refresh with Codex has not been run yet. Other
agents go through `command`; their output is shown in the log line by line, without token
counts.

## Where things are kept

| | |
| --- | --- |
| Code | this repository |
| Settings and saved runs | `~/.config/tickets-board` (`projects.json`, `board.json`, `state-<project>.json`, `history-<project>.jsonl`, `asks-<project>.json`) |
| Run files and agent refresh logs | `~/.cache/tickets-board` |

`TICKETS_HOME`, `TICKETS_CACHE`, `TICKET_PROJECTS_FILE` and `TICKETS_BOARD_PORT` move any
of them. Nothing personal is stored in the repository, and its `.gitignore` refuses the
settings files in case one is copied in.

A project reads Jira with `"tracker": "jira"` and `"jira": {"site": "acme.atlassian.net"}`;
its ticket prefixes are then its Jira project keys. The sign-in is your Atlassian email and an
API token made at id.atlassian.com/manage-profile/security/api-tokens, added once per site
under Accounts in Settings (or `JIRA_EMAIL` and `JIRA_API_TOKEN` in the environment). A done
status named like Won't Do, Cancelled or Duplicate counts as cancelled. To try Jira without a
site, `dev/fake_jira.py` stands in for one; its first lines say how.

`examples/projects.json` shows the projects file. It is normally written by the
`tickets-setup` skill, and a project's sources can also be changed in its Settings tab.
`"tracker"` names where its tickets come from (`linear`, the default when it is left out), and
`"settings"` holds the `board.json` values that project sets for itself (`watch`,
`watch_minutes`, `agent`, `model`, `effort`, `timeout_minutes`, `default_chat`). `deploy_branches` is the one thing to add by hand, for a repository
that deploys by merging into a branch. Other repositories are read by tag: a merge commit
inside a `stg-*` tag is on staging, inside a `prd-*` tag on production.

A plan counts as written when a file named after the ticket is in
`.ai-assisted-engineering/plans/active/` of a repository.

## Updating

```bash
git -C ~/tickets-board pull
```

```bash
~/tickets-board/install.py
```

The board picks up a new page on reload, and starts itself again on updated code within
about half a minute: once the update has settled and compiles, and never while a refresh or a
agent refresh runs. A board started before this was added needs one restart by hand: `tickets stop`,
then `tickets board`. With autostart on, `tickets stop` alone restarts it, and
`tickets autostart on` rebuilds the menu bar icon when it changed.

## Removing it

```bash
~/tickets-board/install.py --uninstall
```

This removes the skills, the `tickets` link and, on a Mac, the login items. Your settings and saved runs stay in
`~/.config/tickets-board`; delete that folder to remove them too.

## Claude desktop app extras

Optional: session titles that follow the ticket's stage, and buttons that open a session from
the board. See [integrations/claude/README.md](integrations/claude/README.md).

## Layout

```
bin/tickets          the one command the skills call
tickets/gather.py    git facts per ticket, and project setup
tickets/stage.py     where a ticket stands in git
tickets/state.py     saved runs, the board's server, the headless agent refresh
tickets/chats.py     finds the sessions about each ticket in what the agents save
tickets/board/       the board page (one file, no build step)
skills/              the instructions the agent follows
tickets/watch.py     the automatic refresh: reads the sources and sees what changed
tickets/judge.md     the rules the agent judges by
docs/how-it-works.md the whole flow, from what starts a refresh to the board
docs/rules.md        the rules the automatic refresh judges by, with no agent
tickets/mcp.py       calls MCP servers as plain code, and keeps the sign-ins for them
tickets/autostart.py macOS: start the board at login
integrations/claude/ optional Claude desktop app extras
integrations/macos/  the menu bar icon (Swift, built by `tickets autostart on`)
examples/            starting settings files
install.py           installs the skills for the agents on this machine
SETUP.md             the setup guide an agent follows
AGENTS.md            notes for an agent working in this repository
```

## License

MIT. See [LICENSE](LICENSE). The link icons on the board are from Simple Icons (CC0); the names and marks belong to their owners.
