---
name: ticket-check
description: Recheck the one ticket this chat is about. Reads git, the deploy stage, the ticket tracker and its pull request, and says where the ticket stands now, what changed, and whose move it is. Use when asked to recheck or check "this ticket" or "this chat", for the status of one named ticket, or /ticket-check.
---

# Check one ticket

The answer is short: **where this ticket stands now, what changed, and what is left**. For every ticket at once, use the `tickets` skill instead.

This skill only reads. It never comments, changes a ticket, votes on or edits a pull request, pushes, or commits. The things it changes are the project's saved run, through the check in step 3, and this chat's title, in the Claude desktop app (step 6).

Code does the reading: one command reads the tracker, the pull requests and git, judges the ticket by rule and answers with everything it read. This skill reads that answer, compares it with what the chat knew, and reports. It makes no call to the tracker or to a pull request, unless step 3 says a source could not be read.

## The command

The facts come from one command, `tickets`. <!-- TICKETS_BIN -->

## 1. Which ticket

Take the first of these that gives a ticket id:

1. The id the user gave (`/ticket-check ABC-1`).
2. The ticket this chat has been about: the id in its title, or the one the conversation has worked on.
3. The id in the current git branch's name.

When none gives one, or the chat has been about several, ask which ticket and stop until answered. Never pick one from a list of open tickets.

## 2. Which project

From the session's working folder:

```bash
tickets gather --which
```

It names the project this folder belongs to. When it prints `"project": null`, the folder belongs to no project: say so and follow the `tickets-setup` skill.

## 3. Run the check for it

```bash
tickets watch --project <project> --ticket ABC-1
```

It fetches the project's repositories and reads Linear, Azure DevOps, GitHub and git as plain code, side by side, in about ten seconds, judges every ticket by rule, saves what changed, and judges this ticket again even when nothing about it changed. It prints one JSON object. `sources` says per source whether it was `read`. `about` is this ticket:

- `about.facts`: what was read. `linear` (the status and its type), `priority`, `parent`, `blocked_by` and `blocks`; `mine: false` with `owner` when it is someone else's; `comments`, the last four, each with `at`, `by` (`me` for the user) and `text` as written; `git`, one row per repository with `repo`, `stage`, `branch`, `pushed`, `ahead_of_main`, `behind_main`, `uncommitted_files`, `last_commit`, `merged` (the merge commit's date and subject), `merge_commit`, and `deploy_tag` or `deploy_branch` for work on staging or production; `prs`, each with `id`, `repo`, `open`, `created`, `reviewers` with their votes, `draft`, `conflicts`, `checks`, `unresolved` threads with their latest comments, and `closed`; `before`, what the last run said; `rule`, what the rules make of the facts now.
- `about.ticket`: the card as saved: `stage`, `move`, `reason`, `last`, `next`, `waiting_on` and `waiting_since`, `linear_status`, `links`, `url`, `repo`, `branch`.
- `about.mismatches`: where the sources disagree on this ticket, one line each.
- `about.history`: this ticket's stage and move changes, newest first.
- `waiting`: `"could not read linear"` (or another source). Nothing was judged. See **When a source could not be read** below.
- `note`: the ticket is not in the open list: closed for more than three days, or assigned to someone else with no chat about it. Then `tickets gather ABC-1` gives its git facts alone, and the tracker and its pull request are not read; say so.
- `error`: the check could not run at all. Say what it says and stop.

Do not run `tickets gather`, read the ticket or its pull request again after a check that read every source: everything it saw is in `about`.

## 4. What changed

Compare with what this chat last knew: the stage icon in its title, and the last check or the last thing said about the ticket in the conversation. `about.history` lists what the checks saw move, with when. Name each difference: a new stage, a new deploy tag, a new comment or review vote and who left it, a status change in the tracker. When nothing differs, say that in one line and leave out the rest of this part.

## 5. Stage, whose move, and what disagrees

`about.ticket` has the stage and whose move it is, judged by rule:

| Saved stage | Icon | Meaning |
| --- | --- | --- |
| `not_started` | 📋 | Not started |
| `plan` | 📝 | Plan posted, waiting for a reply |
| `building` | 🚧 | In progress |
| `review` | 👀 | Pull request in review |
| `waiting` | ⏳ | Waiting on something else |
| `merged` | 🔀 | Merged, not deployed yet |
| `staging` | 🧪 | On staging |
| `production` | 🚀 | On production |
| `done` | ✅ | Closed |

A ticket that is Done in the tracker but not on production yet keeps its deploy stage: the deploy is still to follow.

The rules read who a comment mentions, whether it asks something, and whether it approves; they do not read meaning. Read `about.facts.comments` yourself and say what the latest ones ask, promise or decide (a reviewer who writes "looks good, I'll deploy it tomorrow" makes it a wait on the deploy, not on the review). Say it in the report; the saved card keeps the rules' words. When the user wants the board to carry your reading, `tickets watch --project <project> --ticket ABC-1 --agent` has the board's agent word the card.

Say each of `about.mismatches` that is not dismissed, naming both facts.

## 6. This chat's title (Claude desktop app only)

Skip this step unless the session has `mcp__ccd_session_mgmt__set_session_title`. When the title's icon does not match the saved stage, rename this chat with `session_id: "self"` to `<icon> <TICKET>: <description>`, keeping its description, or three to six plain words when it has none. Rename no other chat.

## The report

Plain prose, no preamble, a few lines. Leave out any part with nothing in it:

1. **One sentence** with the stage and whether anything changed.
2. **Deploy**: the merge commit and the tag or branch it is in, and what it is not in yet.
3. **Tracker**: its status, and the pull request's state.
4. **New comments and reviews**: who, when, and what they said in a few words. Only those since this chat last looked.
5. **Whose move**, and the next step when it is the user's.
6. **Still open**: what is left before the ticket is closed, such as a check on staging, a production deploy, or a follow-up ticket.
7. **Could not check**: any source that failed or was skipped.

Link the ticket and the pull request to their pages. Say what was not verified instead of smoothing it over.

## When a source could not be read

The check reads with the board's own connections, not this agent's: Linear through its MCP server, signed in with **Connect** on the board's Settings page (or `tickets connect linear`), or an API key; Azure DevOps with a personal access token pasted in Settings (or `tickets connect azure --token`); GitHub with `gh auth login`. When step 3 answers `waiting: could not read <source>`, say which source and the one thing that connects it. The sign-in is the user's: never approve it, and never ask for, type or read a key or a token.

If this agent has its own tool for that source, offer to read this one ticket with it instead, and do so only when the user says yes: the issue (title, status, assignee, when it was updated and completed, attached pull requests) and its comments, oldest first, with the Linear tool, one call each; the pull request, when there is one, once for its state, reviewers and votes, and its threads for unresolved comments (`repo_pull_request` `get` and `repo_pull_request_thread` for Azure DevOps; `gh pr view <n> --repo <repo> --json state,reviewDecision,reviews,statusCheckRollup,mergeable,comments` for GitHub). Git is always in the check's answer. Nothing read this way is saved: the board keeps the last check's card.
