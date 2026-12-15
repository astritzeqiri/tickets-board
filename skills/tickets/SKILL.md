---
name: tickets
description: Morning check of every ticket in flight. Reads the ticket tracker (Linear), the pull requests (Azure DevOps, GitHub) and git, cross-checks them, and says what to focus on today, what is waiting on someone else, what is new, and where the sources disagree. Use when asked for a morning ticket check, "what should I work on", or /tickets.
---

# Morning ticket check

The point is one answer: **what to focus on today**. Everything else in the report supports that.

This skill only reads. It never comments, changes a ticket, votes on or edits a pull request, pushes, or commits. The only things it changes are the project's saved state in step 7 and, in the Claude desktop app, chat titles (step 6).

Keep the number of calls flat. One list call per source, then detail calls only for the tickets that need them. Send independent calls together when the agent can.

## The command and the tools

Every script here is behind one command, `tickets`. <!-- TICKETS_BIN -->

The tracker and the pull requests are read with whatever tools this agent has for them: a Linear connector or MCP server, an Azure DevOps MCP server, and the `gh` command for GitHub. The steps name the usual tool and its arguments; a tool with another name that does the same is fine. A source this agent has no tool for is skipped and named under **Could not check**: never guess its content, and never reach it another way (a browser, a raw API call with the user's token).

## 0. Which project

Projects are listed in the projects file (`~/.config/tickets-board/projects.json`): each has a root folder, its ticket prefixes, its Azure DevOps repositories and its GitHub owners. Run this first, from the session's working folder, passing `--project <name>` only when the user named one (`/tickets acme`):

```bash
tickets gather --which
```

It prints the project this folder belongs to, with its settings. Everything below is for that one project: use its values wherever a step says "the project's". Say which project it is in the report's first line.

When it prints `"project": null`, look at the rest of the answer:

- **A `setup` block is there**: this folder holds repositories no project lists yet. Do not guess and do not fall back to another project. Tell the user in one line that this project is not set up for `/tickets`, then follow the `tickets-setup` skill. When it has saved the project, run `--which` again and carry on with the check from step 1.
- **`setup` is null and `known_projects` has several**: the folder is outside every project. Ask the user which one they mean and stop until they answer.
- **`known_projects` is empty**: nothing is set up at all. Follow `tickets-setup`.

The same goes for a project whose settings cannot work: its root folder no longer exists, or it holds no repository. Say what is wrong and follow `tickets-setup` to fix that entry.

`/tickets all` runs the whole check once per project, one report section each.

## 1. Gather, in parallel

**Linear.** With the Linear tool, four `list_issues` calls with assignee `me`, one per open state type: `state: "started"`, `"unstarted"`, `"backlog"`, `"triage"`. Always pass `fields: ["title", "status", "statusType", "priority", "updatedAt", "createdAt", "cycleId", "parentId"]` and `limit: 100`. `parentId` names the ticket a sub-issue belongs to. Never list without a state: the unfiltered list is hundreds of finished tickets. A fifth call with `completedAt: "-P3D"` gives what closed since the last run. Linear's own status names matter here: "In Review" and "Blocked" are states the user sets by hand, so compare them with what git and the pull requests show. Keep only tickets whose id starts with one of the project's `ticket_prefixes`; the rest belong to another project.

**Last run.** The project's memory is its state file in the settings folder, read and written only through `tickets state`:

```bash
tickets state show --project <project>
```

It prints when the last run was, and per ticket what that run saw: stage, whose move, who it waits on and since when, its parent, and `seen` (Linear's `updatedAt`, the newest comment's time, the pull request's votes and open threads). It also prints the user's decisions: `dismissed` mismatch keys and `snoozed` tickets with the date they wake. `at: null` means no run has been saved yet.

**Chats.** The chats about each ticket, whichever agent they were had with, are read from the agents' own saved sessions on this machine:

```bash
tickets chats --project <project>
```

It prints, per ticket, the chats started inside the project's folder that name the ticket (newest first), each with its `agent`, its `title`, and either a `link` that opens it (Claude desktop app) or the `resume` command for a terminal agent. `sources` says what each agent's records gave; one that reads "could not read" goes under **Could not check**. Use the list for the chat links in the report and for the ⏳ rule in step 3. Do not put chats in the run you save: the board reads them itself.

**Pull requests, Azure DevOps.** For each entry in the project's `azure_devops`: the Azure DevOps MCP server's `repo_pull_request` with `action: list`, the entry's `project` and `repository` (as `repositoryId`), `created_by_me: true`, `status: Active`. Then the same with `status: Completed`, `top: 10`, to catch what merged since the last run. If a call hangs or fails, say so in the report and carry on with git. Skip this source when the list is empty.

**Pull requests, GitHub.** One call per entry in the project's `github_owners`, none when it is empty:

```bash
gh search prs --author @me --state open --owner <owner> --limit 30 --json number,title,repository,url,updatedAt,isDraft
```

An owner can hold repositories of several projects: keep the pull requests whose repository is a folder under the project's root.

Then, for each of those folders whose `origin` is a repository of that owner, what merged since the last run, so a ticket keeps its pull request after the merge:

```bash
gh pr list --repo <owner>/<repository> --author @me --state merged --limit 30 --json number,title,url,headRefName,closedAt
```

## 2. Git facts

Run the gather script with every ticket id from step 1 (Linear, open pull requests, ticket chats):

```bash
tickets gather ABC-1 ABC-2
```

Add the same `--project <name>` as in step 0 when one was given. It fetches each repository directly under the project's root and prints, per ticket and repository: the stage (`plan`, `building`, `review`, `merged`, `staging`, `production`), the branch, the last commit, how far it is ahead of and behind main, whether it is pushed, uncommitted files, the plan file, and when it merged. It also reports tickets Linear did not list but that have a recent local branch or plan here, marked `in_linear_list: false`; `old_leftovers_hidden` counts the ones older than a month that it left out, which is worth one line at the end and no more. A merged ticket shows `pushed: false` when its remote branch was deleted, which is normal. `not_fetched` names repositories whose fetch failed: their facts may be stale, so say that.

## 3. Detail, only where it changes the answer

- **Open pull request**: read it once for reviewers and votes, and its threads for unresolved comments (`repo_pull_request` `get`, `repo_pull_request_thread`; for GitHub, `gh pr view <n> --repo <repo> --json reviewDecision,reviews,statusCheckRollup,mergeable,comments`).
- **Ticket with a plan posted, an open pull request, a ⏳ chat, or updated in Linear since the last run**: `list_comments`, newest first. Who wrote the last comment decides whose move it is. A question addressed to the user that has no answer is the user's move.
- Do not read comments on tickets nothing has happened to. A ticket whose Linear `updatedAt` and pull request facts equal its `seen` values from the last run has not changed: reuse what the state already says about it.

## 4. Decide each ticket's stage and whose move it is

| Icon | Stage | How to tell |
| --- | --- | --- |
| 📋 | Not started | Assigned, no plan, no branch |
| 🚧 | In progress | Plan approved or branch with work, no open pull request |
| 📝 | Plan in review | Plan posted on the ticket, no approval or reply after it |
| 👀 | Pull request in review | Open pull request |
| ⏳ | Waiting on something else | Blocked by another ticket, a deploy, an answer that is not a review |
| 🔀 | Merged | On the main branch, in no deploy tag yet |
| 🧪 | On staging | Its merge commit is in a `stg-*` tag |
| 🚀 | On production | Its merge commit is in a `prd-*` tag |
| ✅ | Closed | The ticket is Done or Cancelled in Linear and nothing is left to follow |

**The user's move** when: a reviewer left unresolved comments or voted "waiting for author" or "rejected"; checks fail; the branch has conflicts or is far behind main; a plan was approved and nothing is built; someone asked the user something; local work is not pushed; a pull request has no reviewer.

**Someone else's move** when: the plan or pull request is posted and nobody has answered; the user asked a question last; another ticket blocks it. Say who, and for how many days.

## 5. Cross-check, and say where the sources disagree

Report each of these that is true, one line each, naming the ticket and both facts:

- Linear says Done or Cancelled, but a pull request is open or a branch is unmerged.
- The work is merged, but Linear is not Done.
- A pull request is open, but Linear is still Backlog, Todo or Triage.
- Linear says In Progress, but there is no plan, branch, pull request or chat, and nothing moved for five days.
- A branch or plan exists here for a ticket that is not assigned to the user, or is not in Linear's list.
- A pull request branch has local commits that are not pushed, or uncommitted files.
- A pull request is behind main by many commits, has conflicts, or has failing checks.
- A pull request has no reviewer, or has been waiting more than two working days with no vote.
- The same ticket has work in two repositories at different stages.
- A blocking ticket is done, so the blocked one is free to start.
- A chat's title icon does not match the stage found here.

## 6. Chat titles (Claude desktop app only)

Skip this step unless the session has `mcp__ccd_session_mgmt__list_sessions` and `mcp__ccd_session_mgmt__set_session_title`, which only the Claude desktop app has. List the sessions (limit 60), keep the ones whose `cwd` is inside the project's root, and match a chat to a ticket by the id in its title. For each ticket chat whose icon is wrong, rename it with `mcp__ccd_session_mgmt__set_session_title` to `<icon> <TICKET>: <description>`, keeping its description. This run was asked for by the user, so other chats may be renamed here. Skip chats that are not about one ticket.

## 7. Remember this run

Write the whole run as JSON to a temporary file and save it:

```bash
tickets state save --project <project> --file run.json
```

`save` keeps the user's decisions, carries `first_seen` and `waiting_since` over while the same person is waited on, appends each stage or move change to `history-<project>.jsonl`, and prints those changes. Never edit the state file by hand.

```json
{
 "folder": "<the folder this check ran from>",
 "focus": [{"ticket": "ABC-1", "text": "what to do first", "why": "why it comes first"}],
 "tickets": {
  "ABC-1": {
   "title": "three to eight words", "url": "<Linear link>",
   "stage": "not_started | plan | building | review | waiting | merged | staging | production | done",
   "move": "mine | theirs | not_started | done",
   "priority": "Urgent | High | Medium | Low", "linear_status": "In Review",
   "last": "what happened last", "next": "the next step",
   "waiting_on": "who, when move is theirs", "parent": "ABC-0", "new": true,
   "reason": "one word, for mine and theirs: feedback | checks | conflicts | push | open_pr | reviewer | draft | merge | answer | build | plan | release | close (mine); review | reply | blocked | deploy | subissues | owner | other (theirs)",
   "links": [{"label": "PR 123", "url": "..."}],
   "prompt": "a prompt that continues this ticket",
   "repo": "api", "branch": "abc-1",
   "created": "<Linear's createdAt>",
   "seen": {"linear_updated_at": "...", "last_comment_at": "...", "pr": {"id": 123, "votes": 10, "open_threads": 0}}
  }
 },
 "mismatches": [{"key": "ABC-1:unpushed", "ticket": "ABC-1", "text": "one line"}],
 "could_not_check": ["one line each"]
}
```

- Every open ticket goes in, and tickets closed in the last three days go in with `move: "done"`.
- Give every ticket `created`, Linear's `createdAt` from the list call. The board shows it as the ticket's age.
- `new` is true only where something happened since the last run.
- Give every ticket its `repo` when it is known, from its branch, pull request or plan file, or from what the ticket says it changes. The board shows it on the card. Leave it out when the ticket has no home yet.
- `prompt` and `repo` feed the board's **New chat** button (with the Claude desktop app it opens a new session in that repository's folder with the prompt filled in; with other agents it copies the prompt). Write the prompt so a fresh chat can act on it alone: the ticket id, what to do, and the pull request or comment it refers to. A ticket with no `repo` starts in `folder`.
- A sub-issue names its `parent`. A sub-issue that belongs to someone else still goes in, with `"mine": false`, so the parent's card shows what it waits on.
- A mismatch `key` is `<TICKET>:<kind>` and must stay the same from run to run (`unpushed`, `no-reviewer`, `stale-pr`, `approved-unmerged`, `plan-only`), because a dismissal is stored against it. Save every mismatch, dismissed ones too: the board hides those itself.

## 8. The board

The board is a small local page that shows the saved state: columns by whose move it is, sub-issues inside their parent, mismatches with a Dismiss button, snoozing, and the history of changes. It runs on this machine only.

```bash
tickets board
```

That starts it if it is not running and prints its address. Give the user `http://localhost:4777/?project=<project>` for their browser. When this agent has a browser pane of its own (the Claude desktop app's `preview_start`), open the address there too.

The user's decisions also work from the chat: `tickets state dismiss --project <p> <KEY> [--note "why"]`, `restore`, `snooze <TICKET> --until YYYY-MM-DD`, `wake`. Use them when the user says to stop raising something or to set a ticket aside.

## The report

The board carries the detail, so the chat report is short: **Focus today** and **New since last run** in full, then one line each for how many tickets are the user's move, waiting on others and not started, then the new mismatches, then the board's address. Give the full tables below only when the board could not be started, or the user asks for them.

Honour the user's decisions everywhere: a dismissed mismatch is not reported, and a snoozed ticket is left out of Focus today and the counts until its date.

Plain prose and short tables, no preamble. In this order, leaving out any section with nothing in it:

1. **Focus today**: at most three tickets, in the order to do them, each with one sentence on what to do first and why it comes first. Rank by: someone is blocked on the user, then review feedback to address, then approved work to build, then priority and cycle.
2. **New since last run**: tickets newly assigned, tickets whose stage changed (merged, approved, commented on), and who did it.
3. **Your move**: table of icon, ticket (linked), what happened last, next step, chat link.
4. **Waiting on others**: the same table, with who and how many days.
5. **Not started**: ticket, priority, one line.
6. **Mismatches**: the lines from step 5.
7. **Could not check**: any source that failed or was skipped.

Link a ticket to Linear and a pull request to its page; in the Claude desktop app, link a chat as `[title](#local_<id>)`, where `local_<id>` is the end of its `link`; elsewhere give a chat's `resume` command only when the user asks for it. One line per ticket: a detail that does not change what the user does today stays out.

A sub-issue goes directly under its parent when both are in the report, in the parent's section, with `↳` before its id and its own stage icon; it does not get a row of its own elsewhere. A sub-issue that waits on its parent (a check to run after the parent merges) is not "Not started" work to pick up: say what it waits for. When the parent is not in the report, name it in the sub-issue's line.
