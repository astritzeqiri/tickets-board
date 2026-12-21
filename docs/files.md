# Where things are kept

| | |
| --- | --- |
| Code | this repository |
| Settings and saved runs | `~/.config/tickets-board` (`projects.json`, `board.json`, `state-<project>.json`, `history-<project>.jsonl`, `asks-<project>.json`) |
| Run files, agent refresh logs, the last update check | `~/.cache/tickets-board` (`update.json`) |

`TICKETS_HOME`, `TICKETS_CACHE`, `TICKET_PROJECTS_FILE` and `TICKETS_BOARD_PORT` move any
of them. Nothing personal is stored in the repository, and its `.gitignore` refuses the
settings files in case one is copied in.

## What the installer writes

`install.py` finds the agents on the machine and writes four skills (`tickets`,
`tickets-setup`, `ticket-check` and `ticket-take-action`) into each one's skills folder. It also
links the `tickets` command into `~/.local/bin` and creates the settings folder
`~/.config/tickets-board`. It changes no agent's own settings. `--agent codex` limits it to the
agents you name, and `--skills-dir PATH` adds any other folder an agent reads skills from; such
a folder is kept in `install.json` in the settings folder. `--refresh` writes again only the
skills this folder installed before, wherever they are: an update runs it.

## The projects file

`examples/projects.json` shows the projects file. It is normally written by the
`tickets-setup` skill, and a project's sources can also be changed in its Settings tab.
`"tracker"` names where its tickets come from (`linear`, the default when it is left out), and
`"settings"` holds the `board.json` values that project sets for itself (`watch`,
`watch_minutes`, `agent`, `model`, `effort`, `timeout_minutes`, `default_chat`). `deploy_branches` is the one thing to add by hand, for a repository
that deploys by merging into a branch. Other repositories are read by tag: a merge commit
inside a `stg-*` tag is on staging, inside a `prd-*` tag on production.

A plan counts as written when a file named after the ticket is in
`.ai-assisted-engineering/plans/active/` of a repository.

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
docs/                the guides the README links to
tickets/mcp.py       calls MCP servers as plain code, and keeps the sign-ins for them
tickets/autostart.py macOS: start the board at login
tickets/localname.py macOS: the board's own address, http://tickets.local
tickets/update.py    the version check with GitHub, and moving this clone to a release
tickets/version.py   the version, written by dev/release.py
dev/release.py       makes a release: version, commit, tag, push, GitHub release
.claude/skills/      the release skill, for working on this repository (not installed)
integrations/claude/ optional Claude desktop app extras
integrations/macos/  the menu bar icon (Swift, built by `tickets autostart on`)
examples/            starting settings files
install.py           installs the skills for the agents on this machine
SETUP.md             the setup guide an agent follows
AGENTS.md            notes for an agent working in this repository
```
