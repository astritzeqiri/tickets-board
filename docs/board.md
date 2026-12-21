# The board

- Click a card for what happened last, the next step and the pull request links.
- Every ticket has its own address: an open card puts it in the address bar as `/acme/ABC-1`,
  and the chat about it as `/acme/ABC-1/chat`. Opening one of these opens the card, scrolls to
  it and lights it until your next click; the `/chat` one opens the chat too. Opening and
  closing cards changes the address in place, so Back still goes to the page before.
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
- The switch in the bottom right corner picks a light or dark theme, or follows the system's
  (the default). The choice is kept in the browser.
- The bottom left corner shows the version. When a new release is out it says so, with
  **Update**; see [Versions and updates](updates.md).
- **Hide** puts a mismatch away on later runs too; **Hide all** in the mismatches list does
  every one. **Snooze**, under the three dots beside a ticket's chevron, takes a ticket off the board for
  a day, a week, or until a date you pick. Each acts at once and offers **Undo** for a few seconds; a snoozed ticket can also be
  woken from the Snoozed list, and a hidden mismatch brought back from the mismatches list.
- **Add ticket**, beside the search (or `n`), brings a ticket onto the board that would not be
  there otherwise: one assigned to someone else or to nobody, that no session of yours names yet.
  Give its id and, if you want, a note of your own ("needs a rebase for the suspension checks").
  A refresh starts at once and reads it; from then on every refresh reads it as one of yours: its
  status, comments, branch and pull request. Its card says **Added by you**, and the note shows
  in its details, where **Edit** changes it; the agent refresh and both chats read the note too.
  **Remove from board**, under the three dots, stops following it, with **Undo**. One that closes
  leaves the board 3 days later and is dropped from the list. An id no refresh has found is shown
  beside the search as "not found yet", with × to remove it. When the **Ask about the board**
  chat names a ticket that is not on the board, an **Add** button under its answer opens the same
  dialog, with what your question said about that ticket as the note; the chat itself still
  changes nothing. Adding one changes only this board, never the ticket.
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
- The logo at the top left of every page leads back to the main page.
- **Arrange** on the main page lets you put the projects in the order you want: drag a
  project, or use the arrows at its foot. Each move is saved at once, in `board.json` as
  `project_order`; a project not in it goes after the others, by name.
- **Delete this project**, at the foot of a project's Settings tab, takes the project off the
  board for good. A first dialog lists what goes with it: its setup in the projects file, its
  last refresh, its history, its snoozes and dismissals, the settings and sign-ins it keeps for
  itself. Then you type the project's name to delete it. Its folder and repositories, the
  tickets, the pull requests and the chat sessions are not touched, and a project that is
  refreshing cannot be deleted until the refresh ends.
- Keys: `j` `k` move, `Enter` opens, `f` or `/` searches, `r` refreshes, `n` adds a ticket, `Esc` clears.

The page loads React from `esm.sh`, so it needs an internet connection. It is served on
`127.0.0.1` only (on a Mac also on this machine's `::1`, port 80, for the name below) and
refuses requests from other sites.

## Its own address (macOS)

On a Mac the board is also at **<http://tickets.local>**, with no port. It needs no admin
password and changes no system file: while the board runs it gives macOS the name, for this
machine only, and opens port 80 to this machine only. Both end when the board stops. In a
browser that searches for the name instead, type `http://` before it once.

- A web server that has port 80 on `127.0.0.1` (nginx, say) keeps it. When another program has all
  of port 80, the address is `http://tickets.local:4777`; `tickets board` prints the one that works.
- `http://localhost:4777` always works too. The browser keeps the theme and what you have seen
  per address, so they start afresh at the new one.
- `TICKETS_BOARD_NAME` sets another name ending in `.local`, or none when it is empty. A board on
  another port has a name only when this is set.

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

The icon's menu opens the board, restarts it, or starts it when it is down, and shows the
version. When a new release is out, the icon gets a small arrow and the menu offers **Update
to vX.Y.Z…**, which asks first. "Hide this icon" removes the icon until the next login; the
board keeps running.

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
built on your machine from [integrations/macos](../integrations/macos), which needs Apple's
Command Line Tools (`xcode-select --install`). Without them the board still starts at
login and the icon is left out.

A login item does not see your shell's settings, so `autostart on` saves the `PATH` of
the terminal it ran in, for an agent refresh to find your agent, `gh` and `npx`. Run it
again after you install one of those somewhere new.
