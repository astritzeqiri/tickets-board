---
name: tickets
description: Morning check of every ticket in flight. Reads the ticket tracker (Linear), the pull requests (Azure DevOps, GitHub) and git, cross-checks them, and says what to focus on today, what is waiting on someone else, what is new, and where the sources disagree. Use when asked for a morning ticket check, "what should I work on", or /tickets.
---

# Morning ticket check

The point is one answer: **what to focus on today**. Everything else in the report supports that.

This skill only reads. It never comments, changes a ticket, votes on or edits a pull request, pushes, or commits. The only things it changes are the project's saved run, through the check in step 1, and, in the Claude desktop app, chat titles (step 4).

Code does the reading and the judging. One command reads the ticket tracker, the pull requests and git, judges every ticket by rule, cross-checks the sources and saves the run. This skill reads what it saved and writes the report. It makes no call to the tracker or to a pull request, unless step 1 says a source could not be read.

## The command

Every script here is behind one command, `tickets`. <!-- TICKETS_BIN -->

## 0. Which project

Projects are listed in the projects file (`~/.config/tickets-board/projects.json`): each has a root folder, its ticket prefixes, its Azure DevOps repositories and its GitHub owners. Run this first, from the session's working folder, passing `--project <name>` only when the user named one (`/tickets acme`):

```bash
tickets gather --which
```

It prints the project this folder belongs to, with its settings. Everything below is for that one project. Say which project it is in the report's first line.

When it prints `"project": null`, look at the rest of the answer:

- **A `setup` block is there**: this folder holds repositories no project lists yet. Do not guess and do not fall back to another project. Tell the user in one line that this project is not set up for `/tickets`, then follow the `tickets-setup` skill. When it has saved the project, run `--which` again and carry on from step 1.
- **`setup` is null and `known_projects` has several**: the folder is outside every project. Ask the user which one they mean and stop until they answer.
- **`known_projects` is empty**: nothing is set up at all. Follow `tickets-setup`.

The same goes for a project whose settings cannot work: its root folder no longer exists, or it holds no repository. Say what is wrong and follow `tickets-setup` to fix that entry.

## 1. Run the check

```bash
tickets watch --project <project>
```

For `/tickets all`, run `tickets watch` with no `--project`: it prints one answer per project, and the report gets one section each.

It fetches the project's repositories and reads Linear, Azure DevOps, GitHub and git as plain code, side by side, in about ten seconds. Then it judges every ticket by rule (stage, whose move, the reason, what happened last, the next step), finds where the sources disagree, picks the focus for today, and saves the run when something changed. It prints one JSON object:

- `sources`: per source, `read`, or why it was not.
- `saved`: whether the run differed from the last one and was saved. `changed`: the tickets whose facts changed since the last run.
- `waiting`: `"could not read linear"` (or another source). Nothing was judged or saved, rather than judge on half the facts. See **When a source could not be read** below.
- `error`: the check could not run at all (no git, a broken project entry). Say what it says and stop.
- `timings` and `seconds`: how long each source took. Mention them only when the user asks or the check took over a minute.

Do not list the tracker, read a pull request or run `tickets gather` after a check that read every source: everything it saw is in the saved run.

## 2. Read the run

```bash
tickets state show --project <project> --full
```

It prints the saved run, which is the whole report's material:

- `at`, `previous_at`: when this run and the one before were saved. `folder`: where the check runs from.
- `focus`: at most three tickets, in order, each with `text` (what to do first) and `why`.
- `tickets`, by id. Each has `title`, `url`, `stage` (`not_started`, `plan`, `building`, `review`, `waiting`, `merged`, `staging`, `production`, `done`), `move` (`mine`, `theirs`, `not_started`, `done`), `reason` (the chip: `feedback`, `checks`, `conflicts`, `push`, `open_pr`, `reviewer`, `draft`, `merge`, `answer`, `build`, `plan`, `release`, `close` for mine; `review`, `reply`, `blocked`, `deploy`, `subissues`, `owner`, `other` for theirs), `last` (what happened last, quoting the decisive comment), `next` (the next step), `waiting_on` and `waiting_since` when the move is theirs, `priority`, `linear_status`, `parent` on a sub-issue, `links` (the pull request), `repo` and `branch`, `created`, `first_seen`, `changed_at` and `new` (something happened today), `prompt` (what a fresh chat would start from). `mine: false` marks a ticket assigned to someone else; `by_chat: true` with `owner` marks one listed because the user has a chat about it; `by_mention: true` with `owner` marks one listed because someone mentioned the user on it and is still waiting for their answer (the card's `last` quotes the mention); with `asked_in: "slack"` the ask was a Slack message, not a comment on the ticket. A mention the user dismissed on the board is left out of later checks until a newer one comes. `snoozed_until` marks a snoozed ticket, with the day it comes back.
- `mismatches`: where the sources disagree, one line each, with `key` and `ticket`. One with `dismissed: true` was dismissed by the user.
- `could_not_check`: sources and things left out, one line each.
- `history`: the latest stage and move changes, newest first, each with `at`, `ticket` and `change` ("review → merged", "now waiting on Dana", "appeared as not_started", "left the list").

The run already honours the stages, whose move it is, the ranking and the cross-checks; do not judge the tickets again. When a `last` quotes a comment you can read what it asks or promises and say so in the report, but the saved card stays as it is.

## 3. Chats

```bash
tickets chats --project <project>
```

It prints, per ticket, the chats started inside the project's folder that name the ticket (newest first), each with its `agent`, its `title`, and either a `link` that opens it (Claude desktop app) or the `resume` command for a terminal agent. `sources` says what each agent's records gave; one that reads "could not read" goes under **Could not check**. Use the list for the chat links in the report and for the chat titles in step 4.

## 4. Chat titles (Claude desktop app only)

Skip this step unless the session has `mcp__ccd_session_mgmt__list_sessions` and `mcp__ccd_session_mgmt__set_session_title`, which only the Claude desktop app has. List the sessions (limit 60), keep the ones whose `cwd` is inside the project's root, and match a chat to a ticket by the id in its title. For each ticket chat whose icon does not match the ticket's saved stage, rename it with `mcp__ccd_session_mgmt__set_session_title` to `<icon> <TICKET>: <description>`, keeping its description. This run was asked for by the user, so other chats may be renamed here. Skip chats that are not about one ticket.

| Saved stage | Icon | Meaning |
| --- | --- | --- |
| `not_started` | 📋 | Not started |
| `plan` | 📝 | Plan posted, waiting for a reply |
| `building` | 🚧 | In progress |
| `review` | 👀 | Pull request in review |
| `waiting` | ⏳ | Waiting on something else |
| `merged` | 🔀 | Merged, not deployed |
| `staging` | 🧪 | On staging |
| `production` | 🚀 | On production |
| `done` | ✅ | Closed |

## 5. The board

The board is a small local page that shows the saved run: columns by whose move it is, sub-issues inside their parent, mismatches with a Dismiss button, snoozing, and the history of changes. It runs on this machine only.

```bash
tickets board
```

That starts it if it is not running and prints its address. Give the user the printed address with `/<project>` added for their browser (`http://tickets.local/<project>` on a Mac, else `http://localhost:4777/<project>`). When this agent has a browser pane of its own (the Claude desktop app's `preview_start`), open the address there too.

The user's decisions also work from the chat: `tickets state dismiss --project <p> <KEY> [--note "why"] [--until new]` (a ticket id with `--until new` stays off the board until something new on it is the user's move), `restore`, `snooze <TICKET> --until YYYY-MM-DD` (the day it comes back), `wake`, and `add <TICKET> [--note "…"]` (follow a ticket that is not on the board, whoever it is assigned to, with the user's own note; adding it again changes the note) and `drop <TICKET>`. Use them when the user says to stop raising something, to set a ticket aside, or to bring a ticket onto the board.

## The report

The board carries the detail, so the chat report is short: **Focus today** and **New since last run** in full, then one line each for how many tickets are the user's move, waiting on others and not started, then the new mismatches, then the board's address. Give the full tables below only when the board could not be started, or the user asks for them.

Honour the user's decisions everywhere: a dismissed mismatch is not reported, a snoozed ticket is left out of Focus today and the counts until its date, and a ticket dismissed by its id is left out until a refresh brings it back.

Plain prose and short tables, no preamble. In this order, leaving out any section with nothing in it:

1. **Focus today**: the run's `focus`, in its order, each with one sentence on what to do first and why it comes first.
2. **New since last run**: tickets with `new: true`, and the history rows since `previous_at`: what moved (merged, approved, commented on, newly assigned) and who did it, from `last`.
3. **Your move**: table of icon, ticket (linked), what happened last, next step, chat link. Order as the run orders them: the focus first, then the rest.
4. **Waiting on others**: the same table, with who (`waiting_on`) and for how many days (`waiting_since`).
5. **Not started**: ticket, priority, one line.
6. **Mismatches**: the run's `mismatches`, less the dismissed ones.
7. **Could not check**: the run's `could_not_check`, and any chat reader that could not read.

Link a ticket to Linear (`url`) and a pull request to its page (`links`); in the Claude desktop app, link a chat as `[title](#local_<id>)`, where `local_<id>` is the end of its `link`; elsewhere give a chat's `resume` command only when the user asks for it. One line per ticket: a detail that does not change what the user does today stays out.

A sub-issue goes directly under its parent when both are in the report, in the parent's section, with `↳` before its id and its own stage icon; it does not get a row of its own elsewhere. A sub-issue that waits on its parent is not "Not started" work to pick up: say what it waits for. When the parent is not in the report, name it in the sub-issue's line.

## When a source could not be read

The check reads with the board's own connections, not this agent's: Linear through its MCP server, signed in with **Connect** on the board's Settings page (or `tickets connect linear`), or an API key; Azure DevOps with a personal access token pasted in Settings (or `tickets connect azure --token`); GitHub with `gh auth login`. `tickets watch status` says what each source is read with.

When step 1 answers `waiting: could not read <source>`:

1. Say which source, and the one thing that connects it, from the list above. The sign-in is the user's: never approve it, and never ask for, type or read a key or a token.
2. If this agent has its own tool for that source (a Linear connector or MCP server, an Azure DevOps MCP server, `gh`), offer to run the check with it this once instead: that is [GATHER.md](GATHER.md), the slower way, where the agent reads every source itself and saves the run. Follow it only when the user says yes, then carry on from step 3.
3. Otherwise stop after the message; the board stays as the last check left it.
