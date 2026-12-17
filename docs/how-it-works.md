# How the board works

This page follows one check from what starts it to what the board shows. Code does
nearly all of it: it reads the sources, judges every ticket by rule, and saves. An agent
takes part only when you ask for one: Check with agent, Check again with the agent on a ticket, or the `agent`
setting. The `/tickets` skill runs this same check from a chat and writes the report.

The examples use the project `acme` and tickets `ABC-1`, `ABC-2`.

```mermaid
flowchart TD
    T1[Timer, every 2 minutes] --> C
    T2[Commit, push, branch or plan on this machine] --> C
    T3[Check now] --> C
    T4[Check again on a ticket] --> C
    T5[Check with agent] --> R
    T6[The /tickets skill in a chat] --> C
    T7[Check again with the agent on a ticket] --> C

    C[The check] --> G
    R[Check with agent] --> G
    G["Read the sources (code)<br/>chats · Linear or Jira · git · Azure DevOps · GitHub"] --> B
    G --> TK["Search Slack and Wispr Flow (code, optional)<br/>messages and meetings that name an open ticket"]
    TK -. "shown with each ticket, never a change to it" .-> S
    TK -. "read like comments" .-> A
    B["Judge every ticket by rule (code)<br/>stage · move · reason · words · mismatches · focus"] --> D{Who judges?}
    D -- "rules (default)" --> S
    D -- "agent setting, Check again with the agent, Check with agent" --> A["The agent judges and words<br/>the changed tickets (AI)"]
    A --> M[Code merges the answer, keeps the rules' answer beside it]
    M --> S[Save the state and the history]
    S --> P[The board page]
    CH[Chats on this machine, read live] --> P
```

## 1. What starts a check

| Trigger | When | Who judges |
|---|---|---|
| Timer | Every `watch_minutes` (default 2) while the automatic check is on | Rules, or the agent with `"judge": "agent"` |
| A change on this machine | Within about 5 seconds of a commit, push, new branch, checkout or plan file; at most once every 20 seconds per project | The same |
| **Check now** | When you press it, even with the automatic check off | The same |
| **Check again** on a ticket, by rule | When you press it | The same, and that ticket is judged again even if nothing changed |
| **Check again** on a ticket, with the agent | When you press it, offered when the check judges by rule | The agent, for that ticket |
| **Check with agent** | When you press it | The agent, for every ticket |
| The `/tickets` skill | When you ask your agent for a ticket check | The same as a check; the agent writes the report |

The timer and the local trigger live in `watch_loop()` in `tickets/state.py`. Every 5
seconds it takes a print of each project's repositories: the modification times of
branch tips, remote-tracking branches, `HEAD`, `packed-refs` and the active plan files
(`local_print()`). A print that differs from the last one starts a check. The check's own
`git fetch` moves the remote-tracking branches too, so the print is taken again after
every check and agent check (`settle_local()`); only what changed between checks counts.

Changes in Linear, Azure DevOps or GitHub can only be seen by the timer or **Check now**:
their webhooks need a public address, and the board runs on your machine.

## 2. Reading the sources

`gather()` in `tickets/watch.py`. Plain code, no model. It only reads.

| Source | How | What it gives |
|---|---|---|
| Chats | `tickets/chats.py` reads each agent's saved sessions on this machine | The tickets your chats are about, by the id in a chat's title, so a ticket assigned to someone else still shows when you have a chat about it |
| Linear | The project's own API key, else its MCP server once connected, else an API key | Your open tickets and the ones closed in the last 3 days; their sub-issues; the latest comments (who, when, text, whether it was you); what blocks them and what they block. Also, from your inbox, the open tickets assigned to someone else or to nobody where someone mentioned you in the last 14 days and you have not commented since, and the ones someone asked you about in Slack (below) |
| Jira (a project with `"tracker": "jira"`, instead of Linear) | Your Atlassian email and an API token: the project's own, else the one saved for its site | The same facts, from Jira Cloud's REST API: a status's category gives started, not started or done, and a done status named like Won't Do, Cancelled or Duplicate counts as canceled. "Blocks" links give the blockers; sub-tasks are the sub-issues. Issues of others that mention you come from a search for comments and descriptions naming you (`comment ~ currentUser()`), each checked for a mention of your account |
| Git | `tickets/gather.py`, as a separate process | Per ticket: its stage, branch, whether it is pushed, how far ahead of or behind main, uncommitted files, the merge commit and the deploy tag or branch it went out in, the plan file |
| Azure DevOps | The project's own token, else a personal access token saved on this machine (or `AZURE_DEVOPS_PAT`); else its MCP server, kept running by the board, or `az` | Your active and recently completed pull requests: reviewers and votes, unresolved threads, draft, conflicts |
| GitHub | The `gh` command, signed in with `gh auth login`, or run with the project's own token as `GH_TOKEN` | The same, plus failing checks |
| Slack (optional) | Slack's MCP server, with a user token (`xoxp-`) of a Slack app of the person's own, with the app's MCP Server turned on under Agents; the project's own token first | For each open ticket, the newest messages in the last 14 days that name it: who, where, when, the line that names it, and a link |
| Wispr Flow (optional) | Its MCP server, signed in to in the browser; the project's own sign-in first | For each open ticket, the recorded meetings in the last 14 days whose title, summary or notes name it, with a link to the notes |

**Whose sign-in.** Each source with an account has a shared sign-in, set in Settings for all
projects and used by every project, and can have one of a project's own, set on that project's
Settings page or with `tickets connect <source> --project NAME`. The project's own is used first,
and works with nothing shared: for a project whose tickets, pull requests or talk are in another
workspace, organization or account. Own sign-ins are kept with the shared ones (the Keychain on
macOS) as `<kind>:<project>`, such as `github-token:acme` and `wispr:acme`; `own_name()` in
`tickets/watch.py` names them. Changing a Slack or Wispr Flow sign-in drops what was found with
the old one, so the next check searches again.

**Git, in more detail.** `gather.py` fetches every repository at once, then for each
ticket works out a stage with `detect_stage()` in `tickets/stage.py`:

| Stage | When |
|---|---|
| `plan` | A plan file for it is in `.ai-assisted-engineering/plans/active/`, and no branch |
| `building` | A local branch with commits newer than any merge of the ticket |
| `review` | A remote branch with commits newer than any merge of the ticket |
| `merged` | A commit on main names it, and no deploy tag contains that commit |
| `staging` | A `stg-*` tag contains the merge commit (or, for a repository listed under `deploy_branches`, it is on the staging branch) |
| `production` | A `prd-*` tag contains it (or it is on the production branch) |

Four things keep this fast. Each branch's history is read once per check and indexed by
every ticket id in its commit subjects (`stage.CACHE`, `history_index()`). A worktree is
read with its repository, since they share branches; it adds only its plan files and its
uncommitted work. The repositories are read side by side. And a repository where nothing
moved since the last check keeps the rows read then (`read_repo()`, kept in
`git-<project>.json` in the cache folder): after the fetch, a print is taken of every ref
(branches, origin's, tags), each checkout's branch and uncommitted files, and the active
plans, and only a repository whose print changed is read again. Every repository is read
again once an hour, since its rows count days.

A ticket's branch is the newest local branch that is also on origin. A local-only side
branch counts only when there is no other. It is pushed when origin has every commit of it.

**The four sources are read side by side**, so a check takes as long as its slowest one.
Git is asked about the tickets the last run and the chats know, which is nearly always every
ticket Linear lists; an id Linear adds is read afterwards without a fetch, and a ticket git
knows that Linear no longer lists counts as a leftover. GitHub reads the project's
repositories. Azure DevOps sends its requests together: both lists, then every open pull
request's threads. When one pull request's request fails, what was last read for it stands
in. Linear's MCP server is asked the same way, at most 8 requests at a time: the lists of your
tickets, then the tickets your chats and mentions name, then the comments, relations and
sub-issues of the ones that changed. A ticket of yours that a chat names and that was closed
more than 3 days ago is asked about once in 6 hours, not on every check: the lists bring it
back at once if it is opened again. With a token it is plain HTTPS; a refused or expired token comes back as a sign-in page,
and the check says so.

**Slack and Wispr Flow** are searched for a project when it is connected for it (shared or its own)
and not turned off in its `talk_off`. They are searched once the tracker has said which tickets are open, while
git and the pull requests are still being read: one search per ticket id, each ticket again at
most every 10 minutes (`TALK_EVERY`), at most 10 searches per source in a check. Slack's
searches, and the reactions on your own messages, go out at most 5 at a time
(`SLACK_AT_ONCE`). What they
found is kept in `slack-<project>.json` and `wispr-<project>.json` in the cache folder between
searches. It goes on each ticket after the ticket is judged, so it never counts as a change to
the card, and the rules do not read it.

**Asks in Slack** are the one part of Slack that does change the board (`slack_asks()`). While
the tracker's own tickets are being read, Slack is searched for `to:me ABC` and `<@you> ABC` for each of the
project's prefixes, over the last 14 days (`MENTION_DAYS`). A message counts when someone else
wrote it, it is a 1:1 DM or names you with @, and it names a ticket; only the first ticket it
names is the one asked about, so "Could you take ABC-1? It blocks ABC-2." asks about ABC-1. For
each, one more search (`from:me in:<the conversation>`) says whether you wrote in that DM, or in
the message's thread, after it; a reply once seen is kept. The asks go to the tracker reader as
mentions (`where: "slack"`), so a ticket not assigned to you is read and judged like one that
mentions you (O7). One assigned to nobody stays until it has an owner; one someone else has
leaves once you reply. The searches run at most every 10 minutes and are kept in
`slack-asks-<project>.json`; when they fail, the check notes it and goes on without them.

**When a source cannot be read**, the check names it and saves nothing, rather than judge
on half the facts. Git is required: without it the check stops. Slack and Wispr Flow are the
exception: they are not needed to judge a ticket, so the check goes on without them, names them
under "Could not check", and each ticket keeps what they said at the last check.

Each check's status, in `watch-<project>.json` in the cache folder, records how long each
source took, under `timings`. On a project with 7 repositories, 5 worktrees and 27 tickets:
Linear about 5 seconds, git about 7 including the fetch, GitHub about 6, Azure about 1.5,
all at once: about 8 seconds in all.

## 3. Judging by rule

`build()` in `tickets/watch.py` turns the facts into a run. No model takes part.

1. **Match.** Each pull request goes to the ticket named in its branch or title. Each
   sub-issue is listed under its parent. A list of names is made from every person in the
   facts, and everyone who wrote about a ticket in Slack, so a mention like `@dana.lee` or
   `@Dana Lee` can be read as Dana Lee. Accents are dropped to match a handle: `@zoe.novak`
   is Zoë Novák.
2. **Judge.** `judge()` gives each ticket a stage, a move, a reason chip, who it waits on,
   two lines of text (`last` and `next`), a prompt for a new chat, and a rank for the focus
   list. It goes through an ordered table of rules and the first that fits wins; then a few
   overlays apply. The whole table is in [rules.md](rules.md). In short:

   | Order | Situation | Card |
   |---|---|---|
   | A | Done or canceled in Linear | Done recently, with how far the work got |
   | B | An open pull request: draft, changes asked, unresolved comments, failing checks, conflicts or far behind main, unpushed commits, a question on the ticket since it opened, your own question waiting, no reviewer, approved | Your move, with the matching chip |
   | B | An open pull request nobody has voted on | Waiting on the reviewers; after 2 working days, "Nudge Dana" |
   | C | Merged or on staging, ticket open | Your move: follow it to production |
   | C | On production, ticket open | Your move: check it and close it |
   | D | Blocked by another ticket, or a Blocked status | Waiting on that ticket, or on the person your last comment asked |
   | D | Started, with open sub-issues and no work of its own | Waiting on its sub-issues |
   | E | A branch: pushed with no pull request, unpushed, or in progress | Your move: open a PR, push, or build |
   | E | A plan: someone approved it, replied, or nobody answered your question | Your move: build or answer; or waiting on whom you asked |
   | F | Started in Linear with nothing on this machine | Your move: write a plan or start the branch |
   | F | Nothing at all | Not started |
   | O7 | Someone else's ticket that mentions you, with no comment of yours since | Your move: answer them, with a "Mentioned you" pill |
   | | A mention or ask you dismissed on the board (saved as `mention:ABC-1:<when it was said>`) | Leaves the board; a chat or branch of yours keeps the ticket without the mention. A newer mention or ask brings it back, and so does Bring back in the board's Dismissed list |
   | O7 | A ticket someone asked you about in Slack (a DM to you, or a message naming you with @, whose first ticket id is this one), not assigned to you: while nobody is assigned, or, on someone else's, until you reply in that DM or thread or comment on the ticket | Your move: answer them, with an "Asked in Slack" pill |

   **Reading comments without a model.** A comment asks you something when it
   @-mentions you, or has a `?` (outside links and code: `/posts?page=1` asks nothing) and mentions nobody else. On a
   ticket not started yet, a mention with no `?` is only a heads-up. A comment approves
   when it says *LGTM*, *looks good*, *approved*, *go ahead*, *ship it* or is a 👍. It
   promises a deploy when someone else writes *I'll deploy this in the morning* or the
   like: the ticket then waits on that person, not on the review. A comment left on the
   ticket after its pull request opened is quoted on the card even when the review is
   still the wait. The
   card quotes the comment's first sentence, about 100 characters at most, with the
   mentions it opens with left out: *Dana replied on the ticket: "Use the new API instead."*
3. **Mismatches.** `cross_check()` finds where the sources disagree: done in Linear with
   an open pull request, merged but still open in Linear, a pull request open on a ticket
   that says Todo, uncommitted or unpushed work, no reviewer, a pull request with no vote
   for 2 working days, your comment mentions a pull request that is not found, a plan
   approved days ago with no branch, a ticket a chat is about that Linear gives to someone
   else. Each has a fixed key, so dismissing one holds.
4. **Focus.** `focus()` picks at most three tickets that are your move and not snoozed:
   another ticket blocked on it first, then review feedback, then approved work, then
   what stands still until you act, then priority.
5. **What changed.** Each ticket gets a print of the facts it rests on, one per source. A
   ticket whose prints did not change keeps its card as it was. Only a changed one is
   marked new for the day.

## 4. Saving, or asking the agent

`auto_check()` in `tickets/state.py` decides.

- **Rules** (the default, `"judge": "rules"`): if the run differs from the saved one, it is
  saved; otherwise nothing happens. No agent, no tokens.
- **Agent** (`"judge": "agent"`): the same, unless a changed ticket has words the rules
  cannot read: a comment by someone else the last check did not see, or a new unresolved
  review thread. Only those tickets go to the agent (step 5); a status, a commit, a push or
  a vote is judged by rule and saved at once. If the agent fails, it is not asked about the
  same tickets again for 30 minutes.

`save()` writes `state-<project>.json` in the settings folder. It carries over your
decisions (dismissed mismatches, snoozed tickets), when each ticket was first seen, and
since when it has been waiting. Each move is added to `history-<project>.jsonl`, which the
History tab shows: "review → merged", "move: mine → theirs", "now waiting on Dana",
"appeared as not_started", "left the list".

## 5. Where the AI comes in

There are four ways an agent takes part. In each one code gathers the facts; the agent
only judges and writes. It never changes a ticket or a pull request.

| Path | What starts it | What the agent gets | Tools |
|---|---|---|---|
| **Agent judging** | A check with `"judge": "agent"` that found a ticket with new text | The tickets with a new comment or review thread | None |
| **Check again with the agent** | Check again with the agent on a ticket (Check again, with `"judge": "agent"`) | That ticket, judged again even if nothing changed | None |
| **Check with agent** (lean, the default) | The Check with agent button | The tickets with a new comment or review thread (`refresh_scope: changed`), or every ticket (`all`) | None |
| **Check with agent** (full) | Check with agent with `refresh_mode: full` only. A lean agent check that cannot read a source stops and names it | It runs the `/tickets` check itself | The tracker's and the pull requests' MCP servers, and `tickets` commands |

**The lean run.** `agent_brief()` builds one page: the rules in `tickets/judge.md`, today's
date and who you are, then a line per ticket with what Linear says, its latest comments,
its git rows, its pull requests, the newest Slack messages and meetings that name it when
those are connected, `before` (what the last check said) and `rule` (what the rules make of it). Only the comments the last check did not see are sent, with the one
before them; a ticket with nothing to read goes as one short line, so the agent can rank
the focus list. The agent runs headless in an empty temporary folder, with no tools, no
MCP servers, no skills and no project instructions (`judge_command()`), and answers with
one JSON object: each ticket's stage, move, reason, waiting_on, last, next, a short title
and a prompt; the focus list; mismatches to add or drop; a one-line summary.

**Merging the answer.** `agent_merge()` trusts only what fits: a stage or move it does not
know, or a ticket it left out, keeps the rules' version. A reason must be one of the known
chips. Then:

- the rules' `stage`, `move`, `reason` and `waiting_on` are kept beside the agent's, under
  `rule`, and `tickets watch compare` lists where they disagree;
- the agent's words stay while the ticket does not change. In rules mode the next check
  that sees a change rewords it by rule.

**The `/tickets` skill** (`skills/tickets/SKILL.md`) runs this same check from inside an
agent's chat: `tickets watch`, then `tickets state show --full` for the saved run, from
which the agent writes the report and renames the chats. It reads nothing itself, so a
morning check costs a few thousand tokens for the report. Only when the check cannot read
a source, and the agent has a tool for it, does the agent gather with its own tools
(`skills/tickets/GATHER.md`), the old way, which reads hundreds of thousands. `/ticket-check`
does the same for one ticket with `tickets watch --ticket`, whose answer carries that
ticket's facts, card, mismatches and history.

**What each costs.** The board records every agent run's tokens, shown under Usage in
Settings. A lean run of a whole project is one model call of about 10,000 tokens; asking
about a few changed tickets is less. A full run reads hundreds of thousands. Rules cost
nothing.

## 6. The board

`tickets/board/index.html`, served by `tickets/state.py`. The page reloads the saved state
every 30 seconds, and at once when a check it started ends.

When the page loads it reads the chats again, live: which chats are about each ticket, and
whether each is running, stopped with a question, or ended its last turn waiting on your
reply. So a chat's state does not wait for a check.

| Column | Tickets |
|---|---|
| Your move | Move `mine`, with the reason chip and the next step; also a ticket whose chat asks you something. Live chats first, then focus order, then the ones waiting to reach production |
| Waiting on others | Move `theirs`: on whom, and for how long |
| Not started | Move `not_started` |
| Done recently | Move `done`: closed in the last 3 days |

The header shows when the last check ran, the mismatch count, and **Check now**. A ticket's
details lead with the last thing that happened, then one line of facts with its links, and
what Slack and the meetings say behind a count. Under them are the comment box, the new chat
menu with its prompt, and **More**: **Check again** (by rule or with the agent when the check
judges by rule) and snooze.

## 7. Settings that change the flow

In `~/.config/tickets-board/board.json`, or on the main page's Settings. A project can set any
of these for itself in its own Settings tab, kept under `"settings"` in its entry in
`projects.json`; what it leaves out follows `board.json`. What the New chat menu offers, the
program paths and a custom command line are the same for every project; which agent the
New chat button starts by itself is the project's to choose.

| Key | Default | Effect |
|---|---|---|
| `watch` | off | The automatic check |
| `watch_minutes` | 2 | How often the timer runs a check |
| `judge` | `rules` | `rules`: no agent in checks. `agent`: the agent judges changed tickets |
| `refresh_mode` | `lean` | `lean`: code gathers, the agent judges. `full`: the agent gathers too |
| `refresh_scope` | `changed` | What Check with agent asks the agent about: the tickets with new text to read, or every ticket |
| `agent`, `model`, `effort` | `claude` | Which agent Check with agent, Check again with the agent and agent judging use |

Two more change what a project reads, both on its Settings page under **How each source is
read**:

- **Its own sign-in** for Linear, Azure DevOps, GitHub, Jira, Slack or Wispr Flow, used before
  the shared one (see **Whose sign-in** in section 2). **Use the shared …** forgets it.
- **`talk_off`** in its entry in `projects.json`, such as `["slack"]`: Slack or Wispr Flow is
  not searched for this project while it stays on for the rest. **Turn off for this project**
  and **Turn on for this project** set it.

## 8. Where the code is

| File | Part |
|---|---|
| `tickets/state.py` | The board's server, the timer and local trigger, `auto_check`, Check with agent, saving |
| `tickets/watch.py` | Reading Linear, Azure DevOps, GitHub, Slack and Wispr Flow; the rules (`judge`, `cross_check`, `focus`); the agent's brief and merge |
| `tickets/gather.py` | Git facts per ticket |
| `tickets/stage.py` | A ticket's stage from git, shared with the chat-title hook |
| `tickets/chats.py` | Finding chats and what each is doing |
| `tickets/mcp.py` | Calling MCP servers from code; signing in to them; `tickets connect` and `disconnect` |
| `tickets/judge.md` | The agent's instructions for judging |
| `tickets/board/index.html` | The page |
| `docs/rules.md` | The rule table, and why each rule is there |
