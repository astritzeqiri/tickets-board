# How the board works

This page follows one refresh from what starts it to what the board shows. Code does
nearly all of it: it reads the sources, judges every ticket by rule, and saves. An agent
takes part only when you ask for one: an agent refresh, started from the menu beside Refresh. The `/tickets` skill runs this same refresh from a session and writes the report.

The examples use the project `acme` and tickets `ABC-1`, `ABC-2`.

```mermaid
flowchart TD
    T1[Timer, every 2 minutes] --> C
    T2[Commit, push, branch or plan on this machine] --> C
    T3[Refresh] --> C
    T4[Refresh on a ticket] --> C
    T5[Refresh with agent, in Refresh's menu] --> R
    T6[The /tickets skill in a session] --> C
    T7[tickets watch with --ticket and --agent, from a terminal] --> C

    C[The refresh] --> G
    R[The agent refresh] --> G
    G["Read the sources (code)<br/>sessions · Linear or Jira · git · Azure DevOps · GitHub"] --> B
    G --> TK["Search Slack and Wispr Flow (code, optional)<br/>messages and meetings that name an open ticket"]
    TK -. "shown with each ticket; your reply there answers a question" .-> B
    TK -. "read like comments" .-> A
    B["Judge every ticket by rule (code)<br/>stage · move · reason · words · mismatches · focus"] --> D{Was an agent asked for?}
    D -- "no: the timer, a local change, Refresh" --> S
    D -- "yes: an agent refresh, or --agent from a terminal" --> A["The agent judges and words<br/>every ticket, or the one asked about (AI)"]
    A --> M[Code merges the answer, keeps the rules' answer beside it]
    M --> S[Save the state and the history]
    S --> P[The board page]
    CH[Sessions on this machine, read live] --> P
```

## 1. What starts a refresh

| Trigger | When | Who judges |
|---|---|---|
| Timer | Every `watch_minutes` (default 2) while the automatic refresh is on | Rules |
| A change on this machine | Within about 5 seconds of a commit, push, new branch, checkout or plan file; at most once every 20 seconds per project | The same |
| **Refresh** | When you press it, even with the automatic refresh off | The same |
| **Refresh** on a ticket | When you pick it in the ticket's menu | The same, and that ticket is judged again even if nothing changed |
| `tickets watch --project acme --ticket ABC-1 --agent` | From a terminal | The agent, for that ticket |
| **Refresh with agent** | In the menu beside Refresh, or from a project's settings; it asks first | The agent, for every ticket |
| The `/tickets` skill | When you ask your agent for a ticket check | The same as a refresh; the agent writes the report |

The timer and the local trigger live in `watch_loop()` in `tickets/state.py`. Every 5
seconds it takes a print of each project's repositories: the modification times of
branch tips, remote-tracking branches, `HEAD`, `packed-refs` and the active plan files
(`local_print()`). A print that differs from the last one starts a refresh. The refresh's own
`git fetch` moves the remote-tracking branches too, so the print is taken again after
every refresh and agent refresh (`settle_local()`); only what changed between refreshes counts.

Changes in Linear, Azure DevOps or GitHub can only be seen by the timer or **Refresh**:
their webhooks need a public address, and the board runs on your machine.

## 2. Reading the sources

`gather()` in `tickets/watch.py`. Plain code, no model. It only reads.

| Source | How | What it gives |
|---|---|---|
| Sessions | `tickets/chats.py` reads each agent's saved sessions on this machine | The tickets your sessions are about, by the id in a session's title, so a ticket assigned to someone else still shows when you have a session about it |
| Added by hand | The board's own saved decisions (`added` in `state-<project>.json`), from **Add ticket** or `tickets state add ABC-1 --project acme --note "…"` | Tickets you asked the board to follow, read exactly as the ones your sessions name, with your note on each |
| Linear | The project's own API key, else its MCP server once connected, else an API key | Your open tickets and the ones closed in the last 3 days; their sub-issues; the latest comments (who, when, text, whether it was you); what blocks them and what they block. Also, from your inbox, the open tickets assigned to someone else or to nobody where someone mentioned you in the last 14 days and you have not commented since, and the ones someone asked you about in Slack (below) |
| Jira (a project with `"tracker": "jira"`, instead of Linear) | Your Atlassian email and an API token: the project's own, else the one saved for its site | The same facts, from Jira Cloud's REST API: a status's category gives started, not started or done, and a done status named like Won't Do, Cancelled or Duplicate counts as canceled. "Blocks" links give the blockers; sub-tasks are the sub-issues. Issues of others that mention you come from a search for comments and descriptions naming you (`comment ~ currentUser()`), each refreshed for a mention of your account |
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
the old one, so the next refresh searches again.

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

Four things keep this fast. Each branch's history is read once per refresh and indexed by
every ticket id in its commit subjects (`stage.CACHE`, `history_index()`). A worktree is
read with its repository, since they share branches; it adds only its plan files and its
uncommitted work. The repositories are read side by side. And a repository where nothing
moved since the last refresh keeps the rows read then (`read_repo()`, kept in
`git-<project>.json` in the cache folder): after the fetch, a print is taken of every ref
(branches, origin's, tags), each checkout's branch and uncommitted files, and the active
plans, and only a repository whose print changed is read again. Every repository is read
again once an hour, since its rows count days.

A ticket's branch is the newest local branch that is also on origin. A local-only side
branch counts only when there is no other. It is pushed when origin has every commit of it.

**The four sources are read side by side**, so a refresh takes as long as its slowest one.
Git is asked about the tickets the last run and the sessions know, which is nearly always every
ticket Linear lists; an id Linear adds is read afterwards without a fetch, and a ticket git
knows that Linear no longer lists counts as a leftover. GitHub reads the project's
repositories. Azure DevOps sends its requests together: both lists, then every open pull
request's threads. When one pull request's request fails, what was last read for it stands
in. Linear's MCP server is asked the same way, at most 8 requests at a time: the lists of your
tickets, then the tickets your sessions and mentions name, then the comments, relations and
sub-issues of the ones that changed. A ticket of yours that a session names and that was closed
more than 3 days ago is asked about once in 6 hours, not on every refresh: the lists bring it
back at once if it is opened again. With a token it is plain HTTPS; a refused or expired token comes back as a sign-in page,
and the refresh says so.

**Slack and Wispr Flow** are searched for a project when it is connected for it (shared or its own)
and not turned off in its `talk_off`. They are searched once the tracker has said which tickets are open, while
git and the pull requests are still being read: one search per ticket id, each ticket again at
most every 10 minutes (`TALK_EVERY`), at most 10 searches per source in a refresh. Slack's
searches, and the reactions on your own messages, go out at most 5 at a time
(`SLACK_AT_ONCE`). What they
found is kept in `slack-<project>.json` and `wispr-<project>.json` in the cache folder between
searches. It is shown with each ticket and is no part of the ticket's prints, so a message found
or lost is not a change by itself. The rules read one thing from it: your reply.

**What you answered in Slack is answered.** For a Slack message from someone else about one of
your tickets, in a DM with you or naming you with @, one more search (`from:me in:<the
conversation>`, at most 5 conversations a refresh) says what you wrote there since. The first
thing you wrote after it, in that DM or in the message's own thread, is your reply
(`slack_reply()`); it is kept with the message and shown under it as **You replied**, and a
reply once found is not asked for again. The rules then take a comment on the ticket by the
same person, older than your reply, as answered (`answered_in_slack()`): the card stops
asking you to answer and says "…, and you answered in Slack". Your reply names no ticket, so
any later message of yours in that DM counts; the quote on the card shows which one.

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
`slack-asks-<project>.json`; when they fail, the refresh notes it and goes on without them.

**When a source cannot be read**, the refresh names it and saves nothing, rather than judge
on half the facts. Git is required: without it the refresh stops. Slack and Wispr Flow are the
exception: they are not needed to judge a ticket, so the refresh goes on without them, names them
under "Could not check", and each ticket keeps what they said at the last refresh.

A request to Azure DevOps that cannot be reached, or that Azure fails on its side, is asked once
more before the source counts as unread. The next refresh writes over this one's status, so what
an unread source said is also kept, one line per new reason, in `unread.jsonl` in the cache folder.

Each refresh's status, in `watch-<project>.json` in the cache folder, records how long each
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
   two lines of text (`last` and `next`), a prompt for a new session, and a rank for the focus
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
   | | A mention or ask you dismissed on the board (saved as `mention:ABC-1:<when it was said>`) | Leaves the board; a session or branch of yours keeps the ticket without the mention. A newer mention or ask brings it back, and so does Bring back in the board's Dismissed list |
   | | A ticket you dismissed on the board (saved under its id, with `until: new`) | Leaves the board until a refresh changes its card after the dismissal and the move is yours; then the dismissal is lifted and a notice says it is back. Bring back in the Dismissed list returns it at once |
   | | A thank-you on the ticket that asks nothing back and either says no more or leaves the rest to someone else (`@kim.roe would need to fix the other clip`) | Waiting on whom it names, else on the ticket's owner when only a session of yours keeps it on the board; the mention no longer waits for you |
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
   approved days ago with no branch, a ticket a session is about that Linear gives to someone
   else. Each has a fixed key, so dismissing one holds. What is wrong with an open pull
   request is worked out once (`pr_troubles()`): the card names the most pressing one, and
   only the others are listed as mismatches, so a card that says "Checks fail on PR 7" does
   not carry a mismatch saying the same.
4. **Focus.** `focus()` picks at most three tickets that are your move and not snoozed:
   another ticket blocked on it first, then review feedback, then approved work, then
   what stands still until you act, then priority.
5. **What changed.** Each ticket gets a print of the facts it rests on, one per source
   (`fingerprint()`). A ticket is marked new for the day when a print changed and its card
   says something else than before, or when the same facts now get a different stage, move,
   reason or wait. A source that could not be read, then or now, is never a change. Every
   card gets the rules' words as they are now, except one an agent worded: that keeps its
   words until its ticket changes.

## 4. Saving

`auto_check()` in `tickets/state.py`: if the run differs from the saved one, it is saved;
otherwise nothing happens. No agent, no tokens.

`save()` writes `state-<project>.json` in the settings folder. It carries over your
decisions (dismissed mismatches, snoozed tickets, the tickets you added by hand with your notes), when each ticket was first seen, and
since when it has been waiting. Each move is added to `history-<project>.jsonl`, which the
History tab shows: "review → merged", "move: mine → theirs", "now waiting on Dana",
"appeared as not_started", "left the list".

## 5. Where the AI comes in

There are two ways an agent judges, both started by hand. In each one code gathers the
facts; the agent only judges and writes. It never changes a ticket or a pull request.

| Path | What starts it | What the agent gets | Tools |
|---|---|---|---|
| **Agent refresh** | Refresh with agent, in the menu beside Refresh | Every ticket | None |
| **One ticket, with the agent** | `tickets watch --project acme --ticket ABC-1 --agent` | That ticket, judged again even if nothing changed; the others as one short line each | None |

When code cannot read a source, the agent is not run: the refresh stops and names the source.

**The brief.** `agent_brief()` builds one page: the rules in `tickets/judge.md`, today's
date and who you are, then a line per ticket with what Linear says, its latest comments,
its git rows, its pull requests, the newest Slack messages and meetings that name it when
those are connected, `before` (what the last refresh said) and `rule` (what the rules make of
it). The agent runs headless in an empty temporary folder, with no tools, no MCP servers, no
skills and no project instructions (`judge_command()`), and answers with one JSON object:
each ticket's stage, move, reason, waiting_on, last, next, a short title and a prompt; the
focus list; mismatches to add or drop; a one-line summary.

**Merging the answer.** `agent_merge()` trusts only what fits: a stage or move it does not
know, or a ticket it left out, keeps the rules' version. A reason must be one of the known
chips. Then:

- the rules' `stage`, `move`, `reason` and `waiting_on` are kept beside the agent's, under
  `rule`, and `tickets watch compare` lists where they disagree;
- an `answer` the facts rule out is not taken: when the rules see no question and the agent
  wants the person to answer something, the rules' card stands unless someone wrote on the
  ticket or in Slack after the person's own last word there (a comment of theirs, or their
  reply to a Slack message about the ticket) and after the pull request merged
  (`waits_for_an_answer()`). A merge settles what was asked before it, a reply in Slack answers
  what it replies to, and `tickets/judge.md` tells the agent both. A card the agent already
  worded as a question goes the same way once your reply is found;
- the agent's words stay while the ticket does not change. The next refresh that sees a
  change, or finds that the rules now answer differently, rewords it by rule.

**The `/tickets` skill** (`skills/tickets/SKILL.md`) runs this same refresh from inside an
agent's session: `tickets watch`, then `tickets state show --full` for the saved run, from
which the agent writes the report and renames the sessions. It reads nothing itself, so a
morning check costs a few thousand tokens for the report. Only when the refresh cannot read
a source, and the agent has a tool for it, does the agent gather with its own tools
(`skills/tickets/GATHER.md`), the old way, which reads hundreds of thousands. `/ticket-check`
does the same for one ticket with `tickets watch --ticket`, whose answer carries that
ticket's facts, card, mismatches and history.

**A question about one ticket.** Whatever is typed in the Ask box in a card's details opens a chat
(`start_ask()`). `prepare()` reads the sources as a refresh does, saving nothing, and
`ask_brief()` builds the page: the rules in `tickets/ask.md`, the ticket as `asked_about()`
tells it (every comment and Slack message that was read, at more length than a judgement
gets), its card, sub-issues, mismatches and history, then the conversation so far. The agent
runs as it does for a refresh, with no tools, and its answer is shown as it is written. The
facts are kept five minutes for the follow-ups. When the sources cannot be read, or the
ticket is closed, what the last refresh kept of it stands in, and the page says so. The
conversation is saved per ticket in `asks-<project>.json`.

When the message is a change to the ticket, the agent answers with what it understood as a
question, and ends with a line `ACTION: …` that the board keeps off the page
(`split_action()`). The chat shows **Do it** under the question. Pressing it, or typing yes,
runs that line through Take action (`confirm_ask()`), and what it did is added to the
conversation.

**What each costs.** The board records every agent run's tokens, shown under Usage in
Settings. An agent refresh of a whole project is one model call of about 10,000 tokens; one
ticket is about 5,000. Rules cost nothing.

## 6. The board

`tickets/board/index.html`, served by `tickets/state.py`. The page reloads the saved state
every 30 seconds, and at once when a check it started ends.

When the page loads it reads the sessions again, live: which sessions are about each ticket, and
whether each is running, stopped with a question, or ended its last turn waiting on your
reply. So a session's state does not wait for a refresh.

| Column | Tickets |
|---|---|
| Your move | Move `mine`, with the reason chip and the next step; also a ticket whose session asks you something. Live sessions first, then focus order, then the ones waiting to reach production |
| Waiting on others | Move `theirs`: on whom, and for how long |
| Not started | Move `not_started` |
| Done recently | Move `done`: closed in the last 3 days |

The header shows when the last refresh ran, the mismatch count, and **Refresh** with its menu. A ticket's
details lead with the last thing that happened, then one line of facts with its links, and
what Slack and the meetings say behind a count. Under them is one box: the conversation about the ticket so far, a field for an
instruction or a question to the agent, two starting questions, Comment, and the new session
menu with its prompt. **Refresh** and snooze are under the three dots
beside the card's chevron, open or closed; that menu also opens the chat and the comment box, without opening the card.

## 7. Settings that change the flow

In `~/.config/tickets-board/board.json`, or on the main page's Settings. A project can set any
of these for itself in its own Settings tab, kept under `"settings"` in its entry in
`projects.json`; what it leaves out follows `board.json`. What the New session menu offers, the
program paths and a custom command line are the same for every project; which agent the
New session button starts by itself is the project's to choose.

| Key | Default | Effect |
|---|---|---|
| `watch` | off | The automatic refresh |
| `watch_minutes` | 2 | How often the timer runs a refresh |
| `agent`, `model`, `effort` | `claude` | Which agent an agent refresh uses |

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
| `tickets/state.py` | The board's server, the timer and local trigger, `auto_check`, the agent refresh, saving |
| `tickets/watch.py` | Reading Linear, Azure DevOps, GitHub, Slack and Wispr Flow; the rules (`judge`, `cross_check`, `focus`); the agent's brief and merge |
| `tickets/gather.py` | Git facts per ticket |
| `tickets/stage.py` | A ticket's stage from git, shared with the chat-title hook |
| `tickets/chats.py` | Finding sessions and what each is doing |
| `tickets/mcp.py` | Calling MCP servers from code; signing in to them; `tickets connect` and `disconnect` |
| `tickets/judge.md` | The agent's instructions for judging |
| `tickets/ask.md` | The agent's instructions for answering a question about one ticket |
| `tickets/board/index.html` | The page |
| `docs/rules.md` | The rule table, and why each rule is there |
