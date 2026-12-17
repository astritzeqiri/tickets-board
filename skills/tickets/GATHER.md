# Reading the sources with this agent's own tools

This is the slow way, for one run: the agent reads the tracker, the pull requests and git itself and saves the run. The `tickets` skill uses it only when its check could not read a source with the board's connections and the user said yes. It reads hundreds of thousands of tokens; the check reads none.

Everything here only reads. The one thing it changes is the project's saved run, in step 6.

Keep the number of calls flat. One list call per source, then detail calls only for the tickets that need them. Send independent calls together when the agent can. A source this agent has no tool for is skipped and named under **Could not check**: never guess its content, and never reach it another way (a browser, a raw API call with the user's token).

## 1. Gather, in parallel

**The tracker.** The project's entry (from `gather --which`) names it: `"tracker": "jira"` with a `jira.site` means Jira, anything else Linear. For Jira, use this agent's Jira or Atlassian tool if it has one: one search for the open issues assigned to the user in the project's keys (`assignee = currentUser() AND statusCategory != Done AND project in (<ticket_prefixes>)`), one for what closed in the last three days, then comments only for the tickets that need them, as below. With no such tool, Jira is skipped and named under **Could not check**. Linear is read like this:

**Linear.** With the Linear tool, four `list_issues` calls with assignee `me`, one per open state type: `state: "started"`, `"unstarted"`, `"backlog"`, `"triage"`. Always pass `fields: ["title", "status", "statusType", "priority", "updatedAt", "createdAt", "cycleId", "parentId"]` and `limit: 100`. `parentId` names the ticket a sub-issue belongs to. Never list without a state: the unfiltered list is hundreds of finished tickets. A fifth call with `completedAt: "-P3D"` gives what closed since the last run. Linear's own status names matter here: "In Review" and "Blocked" are states the user sets by hand, so compare them with what git and the pull requests show. Keep only tickets whose id starts with one of the project's `ticket_prefixes`; the rest belong to another project.

**Last run.** The project's memory is its saved run, read and written only through `tickets state`:

```bash
tickets state show --project <project>
```

It prints when the last run was, and per ticket what that run saw: stage, whose move, who it waits on and since when, its parent, and `seen` (Linear's `updatedAt`, the newest comment's time, the pull request's votes and open threads). It also prints the user's decisions: `dismissed` mismatch keys and `snoozed` tickets with the date they wake. `at: null` means no run has been saved yet.

**Chats.** `tickets chats --project <project>`, as the skill's step 3 describes. Do not put chats in the run you save: the board reads them itself.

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

Add the same `--project <name>` as in the skill's step 0 when one was given. It fetches each repository directly under the project's root and prints, per ticket and repository: the stage (`plan`, `building`, `review`, `merged`, `staging`, `production`), the branch, the last commit, how far it is ahead of and behind main, whether it is pushed, uncommitted files, the plan file, when it merged, and the deploy tag or branch it went out in. It also reports tickets Linear did not list but that have a recent local branch or plan here, marked `in_linear_list: false`; `old_leftovers_hidden` counts the ones older than a month that it left out, which is worth one line at the end and no more. A merged ticket shows `pushed: false` when its remote branch was deleted, which is normal. `not_fetched` names repositories whose fetch failed: their facts may be stale, so say that.

## 3. Detail, only where it changes the answer

- **Open pull request**: read it once for reviewers and votes, and its threads for unresolved comments (`repo_pull_request` `get`, `repo_pull_request_thread`; for GitHub, `gh pr view <n> --repo <repo> --json reviewDecision,reviews,statusCheckRollup,mergeable,comments`).
- **Ticket with a plan posted, an open pull request, a chat waiting on a reply, or updated in Linear since the last run**: `list_comments`, newest first. Who wrote the last comment decides whose move it is. A question addressed to the user that has no answer is the user's move.
- Do not read comments on tickets nothing has happened to. A ticket whose Linear `updatedAt` and pull request facts equal its `seen` values from the last run has not changed: reuse what the saved run already says about it.

## 4. Decide each ticket's stage and whose move it is

| Stage | How to tell |
| --- | --- |
| `not_started` | Assigned, no plan, no branch |
| `plan` | Plan posted on the ticket, no approval or reply after it |
| `building` | Plan approved or branch with work, no open pull request |
| `review` | Open pull request |
| `waiting` | Blocked by another ticket, a deploy, an answer that is not a review |
| `merged` | On the main branch, in no deploy tag yet |
| `staging` | Its merge commit is in a `stg-*` tag |
| `production` | Its merge commit is in a `prd-*` tag |
| `done` | Done or Cancelled in Linear and nothing is left to follow |

**The user's move** when: a reviewer left unresolved comments or voted "waiting for author" or "rejected"; checks fail; the branch has conflicts or is far behind main; a plan was approved and nothing is built; someone asked the user something; local work is not pushed; a pull request has no reviewer.

**Someone else's move** when: the plan or pull request is posted and nobody has answered; the user asked a question last; another ticket blocks it. Say who, and for how many days.

## 5. Cross-check, and say where the sources disagree

One mismatch for each of these that is true, naming the ticket and both facts:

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

## 6. Save the run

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
- Give every ticket its `repo` when it is known, from its branch, pull request or plan file, or from what the ticket says it changes. Leave it out when the ticket has no home yet.
- `prompt` and `repo` feed the board's **New session** button. Write the prompt so a fresh session can act on it alone: the ticket id, what to do, and the pull request or comment it refers to. A ticket with no `repo` starts in `folder`.
- Focus: at most three tickets, in the order to do them, only where the move is `mine` and the ticket is not snoozed. Rank by: someone is blocked on the user, then review feedback to address, then approved work to build, then priority and cycle.
- A sub-issue names its `parent`. A sub-issue that belongs to someone else still goes in, with `"mine": false`, so the parent's card shows what it waits on.
- A mismatch `key` is `<TICKET>:<kind>` and must stay the same from run to run (`unpushed`, `no-reviewer`, `stale-pr`, `approved-unmerged`, `plan-only`), because a dismissal is stored against it. Save every mismatch, dismissed ones too: the board hides those itself.

Then go back to the skill's step 3: the saved run is what `tickets state show --full` prints.
