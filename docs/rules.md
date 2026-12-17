# Judging tickets by rule, with no agent

For the whole flow around these rules, see [how-it-works.md](how-it-works.md).

Every refresh judges every ticket by rule; an agent judges only when asked by hand (see
**What stays with the agent**). This page is what the rules do, and why. The code is `judge()`,
`cross_check()` and `focus()` in `tickets/watch.py`.

## How the refresh used to work

The automatic refresh ran in two halves:

1. **Code reads and judges.** `gather()` in `tickets/watch.py` reads Linear, Azure DevOps,
   GitHub and git. `judge()` turns each ticket's facts into a stage, a move, a reason chip
   and two lines of text. `cross_check()` finds the mismatches. `focus()` ranks the top three.
2. **The agent re-judges and rewords** every ticket whose facts changed (`work_lean` in
   `tickets/state.py`, with the prompt in `tickets/judge.md`). Its answer replaces the
   rule's answer field by field (`agent_merge`).

The rules existed already. Taking the agent out meant closing the gaps where its answer
differed from the rules' in a way that matters (most were about reading comments), writing
`last` and `next` from templates. The setting that brought the agent back for every changed
ticket (`"judge": "agent"`) is gone since: the rules judge every refresh.

## What the agent added

Comparing saved agent runs with what `judge()` said for the same tickets:

| Case | Rule says | Agent says | Gap |
|---|---|---|---|
| Open PR with no votes; my latest ticket comment asks someone a question | `theirs` / `review`, waiting on the reviewers | `theirs` / `reply`, waiting on the person I asked | Comments are ignored once a PR is open |
| Open PR; someone else commented on the ticket after the PR | `theirs` / `review` | `mine` / `answer` | Same |
| Open PR; a reviewer wrote "looks good, I'll deploy this in the morning" | `theirs` / `review` | `theirs` / `deploy`, waiting on them | Comments after a PR are not read |
| Open PR; the ticket is blocked by another open ticket | `theirs` / `review` | `theirs` / `blocked`, waiting on both | The PR rules come before the blocked rule |
| Plan; my comment is last and @-mentions people | waiting on "a reply on the ticket" | waiting on the mentioned people | Mentions are not read |
| Someone writes `@first.last` to me | not seen as asking me | `mine` / `answer` | `me` is matched by display name ("First Last"), but mentions are handles (`@first.last`) |
| Parent ticket whose sub-issues belong to others | `not_started` or `building` | `theirs` / `subissues` | The parent never looks at its sub-issues |
| Sub-issue assigned to someone else | `theirs` / `owner` | the same, plus "it feeds ABC-1" | Wording only |
| My comment says the PR is up, but no PR is found | `mine` / `open_pr` | the same, plus a mismatch | No mismatch rule |
| Wording of `last` | "ABC-1 replied on the ticket" | "Dana replied that the endpoint must live in the new API" | Meaning of the comment |

Everything in the table except the last row is now a rule. The last row is the only part
that really needs a model; a quoted excerpt covers most of it (see Wording). On the project
this was measured on, the rules then agreed with the agent's stage, move and reason on
every one of 26 tickets.

## The rule table

Rules are checked in order and the first match wins. Then the overlays (O1–O5) apply.
`rank` orders the focus list: 0 is first.

**new** marks a rule added to replace the agent; **changed**, one whose condition or output
changed for it.

### A. Closed and unreadable

| # | When | Stage | Move | Reason | Text |
|---|---|---|---|---|---|
| A1 | Linear state is completed or canceled | landed stage, else `done` | `done` | – | last: "Done in Linear; PR 12 is on production" |
| A2 | A source this ticket rests on could not be read and git shows nothing decisive | as before | as before | as before | kept word for word |

### B. An open pull request

| # | When | Move | Reason | Rank | Text |
|---|---|---|---|---|---|
| B1 | PR is a draft | mine | `draft` | 4 | next: "Mark PR 12 ready for review" |
| B2 | A reviewer voted rejected or waiting | mine | `feedback` | 1 | last: "Dana asked for changes on PR 12" |
| B3 | Unresolved threads | mine | `feedback` | 1 | last: "PR 12 has 3 unresolved comments, the latest from Dana: “…”" |
| B4 | Checks fail | mine | `checks` | 1 | |
| B5 | Conflicts with main, **changed:** or ≥ 100 commits behind | mine | `conflicts` | 1 | |
| B6 | Local commits not pushed | mine | `push` | 3 | |
| B7 | **new** Someone else's ticket comment is newer than the PR and newer than my last comment, and asks me (O1) | mine | `answer` | 1 | last: "Dana asked on the ticket: “…”" next: "Answer Dana" |
| B8 | **new** My last ticket comment is newer than the PR, @-mentions people and asks (`?`), with no reply after it | theirs | `reply` | – | waiting_on: the mentioned people. When everyone still asked is a reviewer whose vote is awaited, the wait is the review (B11): `last` adds "you asked Dana on the ticket: “…”" |
| B8a | **new** Someone else's comment, newer than the PR, promises a deploy or release (O6) | theirs | `deploy` | – | waiting_on: that person. last: "Dana said on the ticket: “…”" next: "Wait for Dana to deploy, then follow PR 12" |
| B9 | No reviewer | mine | `reviewer` | 3 | |
| B9a | **new** Blocked by an open ticket | theirs | `blocked` | – | waiting_on: "ABC-2 and a review of PR 12". last quotes someone else's comment left since the PR, when there is one |
| B10 | Every reviewer approved | mine | `merge` | 2 | |
| B11 | Otherwise | theirs | `review` | – | waiting_on: pending reviewers. **new:** after 2 working days with no vote, next is "Nudge Dana for a review". **new:** when someone else commented on the ticket since the PR, last quotes it: "Dana commented on the ticket: “…”; PR 12 is waiting for a review" |

### C. Merged work

| # | When | Move | Reason | Rank | Text |
|---|---|---|---|---|---|
| C1 | Merged or on staging, ticket open | mine | `release` | 5 | next: "Follow it to production, then close the ticket" |
| C2 | On production, ticket open | mine | `close` | 5 | **changed:** for a ticket assigned to someone else (`by_chat`): "Check it on production, or ask Dana to close it" |

### D. Waiting on another ticket

| # | When | Move | Reason | Text |
|---|---|---|---|---|
| D1 | Blocked by an open ticket, or the Linear state name contains "block" | theirs | `blocked` | waiting_on: the blocking ids. **new:** blocked by status only, and my last comment @-mentions people: `reply`, waiting on them |
| D2 | **new** Has open sub-issues, none of them mine, and no git work or PR of its own | theirs | `subissues` | waiting_on: "its sub-issues (ABC-2, ABC-3)" |
| D3 | **new** Is a sub-issue, assigned to someone else | theirs | `owner` | next: "Wait for Dana; it feeds ABC-1" |

D2 needs one new fact: build a `children` list per ticket in `build()` from the issues
whose `parent` is that ticket. The Linear query already fetches the children.

### E. Work on this machine

| # | When | Stage | Move | Reason | Rank |
|---|---|---|---|---|---|
| E1 | Branch pushed, no PR found | building | mine | `open_pr` | 4 |
| E2 | Branch has local work not pushed | building | mine | `push` | 4 |
| E3 | Branch has work, all pushed | building | mine | `build` | 4 |
| E4 | Plan, someone else's comment is last, **new:** and it approves (O2) | building | mine | `build` | 2 |
| E5 | Plan, someone else's comment is last | plan | mine | `answer` | 3 |
| E6 | Plan, my comment is last | plan | theirs | `reply` | – |
| E7 | Plan, no comments after it | plan | mine | `plan` | 4 |

**changed:** in E6, waiting_on is the people my comment @-mentions, else "a reply on the ticket".

### F. Nothing local

| # | When | Stage | Move | Reason |
|---|---|---|---|---|
| F1 | Linear state type is started | building | mine | `build` |
| F2 | Otherwise | not_started | not_started | – |

### Overlays, after the table

| # | Rule |
|---|---|
| O1 | **"Asks me"**, **changed:** the comment is not mine and either @-mentions me, or has a `?` (outside links and code) and mentions nobody else. A mention is a handle built from a display name (`First Last` → `first.last`, `firstlast`, `first_last`) or the full name (`@First Last`). On a ticket not started yet, a mention without a `?` is a heads-up, not a question. **New:** a comment with no `?` that replies to an earlier comment of mine that @-mentioned its author answers me, it does not ask: on a ticket with no pull request, `mine` / `answer`, "Dana answered you on the ticket: “…”", next "Tell your session that Dana answered, and go on", and `answered` set as in O7. |
| O8 | **"Whom I asked"**, **new:** read from my own comments, not from the newest one alone. A question (an @-mention and a `?` that ends a word: one inside an address or code, `/posts?page=1`, asks nothing) stays open until everyone it asks has commented after it: a comment by someone else does not answer for them, and only those who have not replied are waited on. With no open question, a comment that only @-mentions someone counts while no one wrote after it. The latest wins. People in a sentence that opens with `CC` are copied in, not asked, so "CC: @dana.lee" after a question to Sam leaves the wait on Sam. "Ignore my last comment" (or disregard, scratch, never mind) takes my comment before it out. A mention written as a full name (`@Sam Park`) counts even when no fact names Sam Park. The quote runs from the sentence that mentions them to the one with the `?`, or is the question alone when that is long. B8, D1 and E6 use it. In a plan (E), when someone else commented last without asking me or approving, and whom I asked has not replied: `theirs` / `reply`, "Kim commented on the ticket: “…”; no answer from Sam yet". |
| O2 | **"Approves"**, **new:** the comment matches `lgtm`, `looks good`, `approved`, `go ahead`, `ship it`, or is only 👍. |
| O6 | **"Promises a deploy"**, **new:** someone else's comment with no `?` that says *I'll / we will / I can / I have to / we're going to …* within a few words of *deploy*, *release*, *roll it out* or *ship it*. Linear's own tags (`<user id="…" notify />`, images) are stripped before any comment is read or quoted. |
| O3 | Blocks another open ticket and the move is mine → rank 0. |
| O4 | Not assigned to me and not listed by a session → `theirs` / `owner`, waiting on the owner. A ticket listed by a session is judged as mine and keeps its "Not assigned to you" pill. |
| O7 | **Mentioned, new:** a ticket assigned to someone else or to nobody, open, where someone mentioned me (in a comment or the description) in the last 14 days and I have not commented since (`by_mention`). With no branch or pull request of mine on it: `not_started` / `mine` / `answer`, rank 4, "Dana mentioned you on the ticket: “…”", next "Answer Dana", and a "Mentioned you" pill. The quote starts at the sentence that mentions me, since in a long comment that is the part said to me. With a branch or pull request of mine on it, its card stands and says the mention too: `last` opens with it and `next` adds "and answer Dana"; a move that was theirs becomes mine / `answer`. A mention that replies to an earlier comment of mine that @-mentioned its author, and asks nothing back (no `?`), is an answer (`answered`): "Dana answered you on the ticket: “…”", next "Tell your session that Dana answered, and go on", an "Answered you" bar, and its button, "Tell the session", copies a line asking the session to read that comment (with its link) and opens the ticket's session; with no session to open it reads "Read in Linear". On a ticket of mine with no session at all, the bar says "Dana answered: work on it in a new session", and the card's own New session button starts it. When a session of the ticket is at work, or was active after the answer came (`answered_at`), it already has the answer: the bar reads "Working on it", "Dana answered, and your session is on it", and the card's Open session button opens that session. It leaves the board at the first refresh after I reply. Linear's mentions come from my inbox (read or archived ones too); Jira's from a search for comments and descriptions that mention me, each checked for a real mention of my account. |
| O9 | **"Answered in Slack", new:** someone else's comment on the ticket is answered when that person wrote to me about the ticket in Slack (a DM, or a message naming me with @) and I wrote back there after the comment. B7, E5 and the question overlay (O1) then do not ask me to answer: with an open pull request the wait is the review, and `last` reads "Dana commented on the ticket: “…”, and you answered in Slack; PR 7 is waiting for a review"; in a plan it is `theirs` / `reply`, waiting on Dana. My reply names no ticket, so the first thing I wrote in that DM after their message, or in its thread anywhere else, is taken as it. |
| O5 | A ticket on a session whose last turn ended in a question → "Waiting on your reply" (already code, `tickets/chats.py`). Not when the session's title leads with ⏳: that session is parked on someone else, whatever its last turn asked ("tell me when they reply"), so it does not move the ticket to "Your move". |

### Mismatches to add

| Key | When |
|---|---|
| `pr-not-found` | **new** My latest comment says `PR`, `pull request` or links one, but no open PR is found for the ticket |
| `plan-approved-no-branch` | **new** O2 matched more than 2 working days ago and there is no branch yet |

A mismatch is not listed when the card already says it. What is wrong with an open pull
request (failing checks, conflicts, far behind main, unpushed commits, no reviewer) is worked
out once, in `pr_troubles()`: the card's reason names the first, and only the others are
mismatches. A review that has waited more than two working days is a mismatch only when the
card waits for something else; otherwise its next step already says "Nudge Dana for a review".

## Wording without a model

- **last**: the template from the table. When the decisive fact is a comment, add its
  first sentence, quoted, cut to about 100 characters, with Markdown and links stripped:
  `Dana replied on the ticket: “The endpoint must live in the new API…”`.
- **next**: the template from the table.
- **title**: Linear's title, with a leading `[XX]:` tag removed.
- **prompt**: `Continue ABC-1: <title>. <next>. The pull request is <url>. The latest comment is from Dana: “…”`
- **focus why**: the existing reasons by rank in `focus()`.

## What stays with the agent

- An **agent refresh** (**Refresh with agent**, in the menu beside Refresh) has the agent judge and word every ticket.
- `tickets watch --project acme --ticket ABC-1 --agent` runs the agent for that one ticket. **Refresh** on a ticket
  judges it again by rule, even when nothing about it changed, and its words replace an agent's.
- A ticket nothing changed on keeps its words, an agent's too, unless the rules now give the
  same facts a different stage, move, reason or `waiting_on` than when the words were written
  (the rules were fixed since): then it is judged again, so an old mistake does not stay.

Words an agent wrote stay while their ticket does not change; the
rules reword it at its next change. Words saved before the rules judged are replaced by the
rules' words at the first refresh.

When the agent judges a ticket, the rules' `stage`, `move`, `reason` and `waiting_on` are
saved beside its answer under `rule`. `tickets watch compare` lists where they disagree:
each line is a rule worth writing.

## Speed

With no agent, a refresh is only the reads: about 8 seconds on a project with 7 repositories,
5 worktrees and 27 tickets, down from 80. Each refresh's status (`watch-<project>.json`) keeps
how long each source took, under `timings`. What keeps it short:

- Git: each branch's history is indexed once per refresh, with every ticket named in a commit
  subject, instead of a `git log --grep` per ticket per repository, and the repositories
  are read side by side (`stage.CACHE`, set by `gather.py`). A worktree is read with its
  repository, since they share branches: it adds only its plan files and its uncommitted
  work. Git went from 43 seconds to 4, plus the fetch. A repository where no ref, checkout
  or plan changed since the last refresh keeps the rows read then, which leaves under a second
  beside the fetch.
- Slack's searches and reaction lookups go out 5 at a time where they went 2 at a time and one
  by one, and the tracker no longer waits for the Slack asks before it starts: a refresh that
  searches Slack takes 5 seconds where it took 10.
- GitHub's `gh` commands run side by side, at most 8 at a time: every list at once, then each
  open pull request's details. 2 seconds where it took 6.
- Linear, git, Azure DevOps and GitHub are read side by side, so a refresh takes as long as
  the git fetch, its slowest part. Azure's calls go out together: both lists, then every
  open pull request's details and threads. A call that fails for one pull request uses what
  was last read for it, so one hiccup does not stop the refresh.
- Linear's MCP server gets its calls side by side too, at most 8 at a time, where they used to
  go one after another: on a project with 28 tickets and 30 sessions, 2 seconds where it took 10.
- The refresh runs every 2 minutes by default.
- A change on this machine starts one sooner: every 5 seconds the board looks at branch
  tips, remote-tracking branches (a push moves them), `HEAD`, `packed-refs` and the active
  plan files, and refreshes a project as soon as they change, at most once every 20 seconds.
  The refresh's own fetch moves the remote-tracking branches too, so they are looked at again
  after every refresh and agent refresh, and only what changed between refreshes counts. A push made
  while a refresh is running is left to the next one. The index is left out, since
  `git status` touches it.

A session's state (running, waiting on your reply) is read when the board loads, not by the
refresh, so it is already live.
