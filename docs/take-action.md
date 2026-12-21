# Take action

Three quick actions need no agent. The **Status** menu in a card's details lists the statuses
the tracker lets the ticket move to, and picking one sets it at once. The **Assignee** menu
lists the people who can take it, with Assign to me and Unassign first. Both menus search as
you type, and Enter picks the first match only once something is typed. The **Comment**
button under the details opens a box to write one. Above the box it shows what the comment
would answer: who is waiting on your reply, the ticket's newest comments, and a Slack
message still waiting for you. **Post** (or Cmd+Enter) posts what you wrote to the ticket
exactly as written.

For anything else, the agent does it:
open a card's details (or press `a` on its row), type what to do in the **Ask** box, and
press **Ask**:
"mark it done", "assign it to Marko", "high priority and tell them it blocks the release",
"ignore it", "snooze it until Monday", "reply to Dana's review comment on the PR",
"squash-merge the PR", "dismiss it", "hide that warning and check it again". The chat about the ticket opens, and the agent says
what it understood as a question: "Move ABC-1 to Done and tell Marko it shipped?" Nothing
changes until you press **Do it** there, or answer yes. **Cancel** drops it: nothing is sent,
and a faint "Cancelled" stays under the question. When the agent is not sure which change you
mean, such as "dismiss until the 1st", it offers the likely ones as buttons, its best guess
first, and you press the one you meant. Then the board's agent does it in
the background with the `ticket-take-action` skill, and the chat and the card say what
changed, or why nothing did.

On the ticket it can set the status, the assignee, the priority, the title, the estimate
(Linear only) and the due date, add or remove a label, comment, link it to another ticket as
related, blocking or blocked by, and, on the board only, ignore the ticket (it moves under
**Dismissed**, where **Bring back** returns it) or snooze it.

On the board itself it can dismiss the ticket for now (as the card's **Dismiss**), ignore it for
good, snooze it, wake it, bring it back, check it again now (by rule, or with the agent), and
hide one of its warnings. These are done by the board as soon as you press **Do it**, with no
agent run, and the board reloads so the card moves at once.

On the ticket's own pull requests, the ones its card links to, it can comment, reply to a
review thread or resolve it, ask someone to review, approve, mark it as a draft or ready for
review, merge it and close it. Before a merge or a close the agent says it is hard to undo and
what stands against it, such as failing checks or open threads, and the **Do it** button is
red. GitHub is changed with `gh`, as the check reads it. Azure DevOps needs a personal access
token in Settings: the sign-in the refresh reads with is not used to write.

It does nothing else: no descriptions, deletions, other pull requests, and nothing in git
(no push, commit or branch).

**What the run may do.** With Claude Code the agent may read the skill and run
`tickets act` on that one ticket, and nothing more: no MCP servers, no other commands,
no saved session. `tickets act` refuses every other ticket. It writes with the project's Linear API key,
or the Jira token, when there is one. Otherwise Linear needs a sign-in of its own that may
change tickets, as the refresh's own only reads: the card offers **Connect Linear for Take
action** until it is made. The card says **Done** only when `tickets act` changed something,
and **Nothing changed** with the reason when it did not. A name that fits more than one person or status, or none, changes nothing:
the card lists the choices. With Codex it runs in the `workspace-write` sandbox.

In any session, `/ticket-take-action ABC-1 mark it done` does the same.

## Ask about a ticket

The same box takes questions: "where are we with this ticket", "who is it waiting on?",
"what did Dana ask for in the review". The chat about that ticket opens, the board's agent
answers, and you can ask follow-ups or tell it what to do.

The agent answers from what the board reads about the ticket: its status and comments in the
tracker, its pull requests with their reviewers and unresolved threads, git, what was said in
Slack and in meetings, the card, and the ticket's history on the board. The first question
reads the sources again, which takes a few seconds; the next ones within five minutes do not.
It does not read the ticket's description or a pull request's diff, and says so when a
question needs them. An answer links what it names: the pull request, a comment, a Slack
message, a meeting, and any ticket id.

The agent that answers has no tools, as in a refresh, and changes nothing itself. When what
you wrote is a change, it only asks you to confirm it; Take action makes the change after
your yes. Each answer uses tokens.

The conversation is saved per ticket (`asks-<project>.json` in the settings folder). The first line
of the box in a card's details then shows your last message: a click on it opens the chat again with
everything asked and answered so far. Before anything is asked, that line opens an empty chat. **Clear** in the chat forgets it. A long conversation
drops its oldest messages by itself: the newest 40 are kept, and the agent is given the
newest 12 with each question, along with all the facts.

## Ask about the board

**Ask about the board**, the round button floating in the bottom right corner (or `b`), opens a chat about the whole board
rather than one ticket: "what should I work on today?", "what am I waiting on, and from whom?",
"what changed since yesterday?". The agent answers from what the last refresh saved: every
card, the focus order, the mismatches and the board's history. It reads nothing again, so an
answer is quick, and it says so when a question needs something newer or something the board
does not read. For one ticket in depth, use the chat in that ticket's details, which reads it
again.

This chat changes nothing, on the board or anywhere else: asked for a change, it points to the
chat in the ticket's details, which asks first and then does it. The conversation is saved with
the tickets' chats, under `*` in `asks-<project>.json`, and **Clear** forgets it. Each answer
uses tokens.
