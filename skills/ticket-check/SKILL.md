---
name: ticket-check
description: Recheck the one ticket this chat is about. Reads git, the deploy stage, the ticket tracker and its pull request, and says where the ticket stands now, what changed, and whose move it is. Use when asked to recheck or check "this ticket" or "this chat", for the status of one named ticket, or /ticket-check.
---

# Check one ticket

The answer is short: **where this ticket stands now, what changed, and what is left**. For every ticket at once, use the `tickets` skill instead.

This skill only reads. It never comments, changes a ticket, votes on or edits a pull request, pushes, or commits. The one thing it changes is this chat's title, in the Claude desktop app (step 5).

## The command and the tools

The git facts come from one command, `tickets`. <!-- TICKETS_BIN -->

The tracker and the pull request are read with whatever tools this agent has for them: a Linear connector or MCP server, an Azure DevOps MCP server, and the `gh` command for GitHub. A tool with another name that does the same is fine. A source this agent has no tool for is skipped and named under **Could not check**: never guess its content, and never reach it another way (a browser, a raw API call with the user's token).

## 1. Which ticket

Take the first of these that gives a ticket id:

1. The id the user gave (`/ticket-check ABC-1`).
2. The ticket this chat has been about: the id in its title, or the one the conversation has worked on.
3. The id in the current git branch's name.

When none gives one, or the chat has been about several, ask which ticket and stop until answered. Never pick one from a list of open tickets.

## 2. Gather, in parallel

**Git.** From the session's working folder:

```bash
tickets gather ABC-1
```

It fetches the project's repositories and prints rows per ticket and repository. Keep only the rows for this ticket; the others are leftovers it reports on every run. Each row has the stage (`plan`, `building`, `review`, `merged`, `staging`, `production`), the branch, the last commit, how far it is ahead of and behind main, whether it is pushed, the plan file, and when it merged. `not_fetched` names repositories whose fetch failed: their facts may be stale, so say that. When it prints `"project": null`, the folder belongs to no project: say so and follow the `tickets-setup` skill.

**The ticket.** With the Linear tool: the issue (title, status, assignee, when it was updated and completed, attached pull requests) and its comments, oldest first by creation time. One call each.

**The pull request**, when there is one, open or merged, named by the ticket's attachments, the gather rows, or the conversation. Read it once for its state, reviewers and votes, and its threads for unresolved comments (`repo_pull_request` `get` and `repo_pull_request_thread` for Azure DevOps; `gh pr view <n> --repo <repo> --json state,reviewDecision,reviews,statusCheckRollup,mergeable,comments` for GitHub). Skip the threads of a pull request that has merged.

## 3. What changed

Compare with what this chat last knew: the stage icon in its title, and the last check or the last thing said about the ticket in the conversation. Name each difference: a new stage, a new deploy tag, a new comment or review vote and who left it, a status change in the tracker. When nothing differs, say that in one line and leave out the rest of this part.

## 4. Stage, whose move, and what disagrees

| Icon | Stage | How to tell |
| --- | --- | --- |
| 📋 | Not started | Assigned, no plan, no branch |
| 🚧 | In progress | Plan approved or branch with work, no open pull request |
| 📝 | Plan in review | Plan posted on the ticket, no approval or reply after it |
| 👀 | Pull request in review | Open pull request |
| ⏳ | Waiting on something else | Blocked by another ticket, a deploy, an answer that is not a review |
| 🔀 | Merged | On the main branch, not deployed yet |
| 🧪 | On staging | The gather row says `staging` |
| 🚀 | On production | The gather row says `production` |
| ✅ | Closed | Done or Cancelled in the tracker and nothing is left to follow |

The gather row decides the stage from 🚧 through 🚀. A ticket that is Done in the tracker but not on production yet keeps its deploy stage: the deploy is still to follow.

**The user's move** when: a reviewer left unresolved comments or voted "waiting for author" or "rejected"; checks fail; the branch has conflicts or is far behind main; a plan was approved and nothing is built; someone asked the user something that has no answer; local work is not pushed; the pull request has no reviewer. **Someone else's move** otherwise: say who, and since when.

Say each of these that is true, naming both facts:

- The tracker says Done or Cancelled, but a pull request is open or a branch is unmerged.
- The work is merged, but the tracker is not Done.
- A pull request is open, but the tracker is still Backlog, Todo or Triage.
- The branch has commits that are not pushed, or uncommitted files.
- The ticket has work in two repositories at different stages.

## 5. This chat's title (Claude desktop app only)

Skip this step unless the session has `mcp__ccd_session_mgmt__set_session_title`. When the title's icon does not match the stage, rename this chat with `session_id: "self"` to `<icon> <TICKET>: <description>`, keeping its description, or three to six plain words when it has none. Rename no other chat.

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
