---
name: ticket-take-action
description: Do what the user says with one ticket or one of its pull requests, such as mark it done, assign it, change its priority, title, labels, estimate or due date, link it to another ticket, comment, ignore or snooze it on the ticket board, or comment on, review, approve, merge or close its pull request. Use when asked to take an action on a named ticket, or /ticket-take-action ABC-1 what to do.
---

# Take action on one ticket

The user says what to do with one ticket, and this skill does exactly that and nothing more. Then it says in one line what changed.

Unlike the other ticket skills, this one writes. It changes only the ticket the user names and the pull requests the ticket board linked to it, only in the ways listed below, and only what they asked for. It never pushes, commits, touches a branch, opens a pull request, or changes another ticket (linking to one is the only way it names another).

## The command

Everything goes through one command, `tickets act`. <!-- TICKETS_BIN -->

## 1. Which ticket, and what to do

The ticket is the id the user gave (`/ticket-take-action ABC-1 mark it done`). When there is none, use the ticket this chat is about: the id in its title, or the one the conversation has worked on. When that is not clear, ask which ticket and stop.

What to do is the rest of what the user wrote.

## 2. Read the ticket

```bash
tickets act show ABC-1
```

It answers with the ticket's title, status, assignee, priority, labels, estimate and due date, and what they can be set to: `statuses`, `people` and `priorities`. `pull_requests` lists the ticket's own pull requests (`PR 7`), each with its open review `threads`: the `thread` id, who wrote last (`by`), the `file` and the `text`. When it answers `refused`, say why in one line and stop. When the answer also has `connect`, the tracker lets this machine read but not change tickets: say so, and that the card on the ticket board has a button to connect it. When it says several projects use the prefix, run it again with `--project NAME`.

## 3. Turn the request into changes

Match what the user asked for with one or more of these:

| The user says | The change |
| --- | --- |
| done, finished, close it, ship it | `--status` with the status that means done, such as `Done` |
| cancel it, won't do, not needed | `--status` with the cancelled status, such as `Canceled` |
| start it, in progress, in review, back to todo | `--status` with that status from `statuses` |
| assign to someone, give it to them, hand it over | `--assignee NAME`, a name from `people` |
| take it, assign it to me | `--assignee me` |
| unassign it, nobody's | `--assignee none` |
| urgent, high, medium, low, no priority | `--priority` with that level |
| tell them, ask them, reply, note that | `--comment TEXT` |
| label it merged, on staging, done (deployed) | `--label merged`, `--label staging` or `--label production`: adds the Linear label that already says that stage, and removes none. Linear only |
| add a label, tag it | `--label NAME`: a label that already exists in Linear; on Jira, any word |
| remove a label, untag it | `--remove-label NAME`, a label from `labels` |
| rename it, change the title | `--title TEXT` |
| estimate it, points | `--estimate N`, or `--estimate none`. Linear only |
| due on, deadline | `--due YYYY-MM-DD`, or `--due none` |
| related to, blocks, blocked by another ticket | `--relate ABC-2`, `--blocks ABC-2`, `--blocked-by ABC-2` |
| ignore it, hide it, not my business | `--ignore`: the ticket leaves the ticket board. The tracker is not touched |
| snooze it, later, next week | `--snooze YYYY-MM-DD`: the day it comes back on the board |

For one of the ticket's pull requests, from `pull_requests`. Give `--pr 7` when there is more than one:

| The user says | The change |
| --- | --- |
| comment on the PR, tell the reviewer | `--pr-comment TEXT` |
| reply to Dana's comment, answer the review | `--thread ID --pr-reply TEXT`, the thread from `threads` |
| resolve that thread, mark it done | `--thread ID --resolve` |
| ask Marko to review | `--pr-reviewer NAME`: a GitHub login, or an Azure DevOps person's name |
| approve it | `--pr-approve` |
| make it a draft / ready for review | `--pr-draft` / `--pr-ready` |
| merge it, squash it | `--pr-merge merge`, `--pr-merge squash` or `--pr-merge rebase`; `--pr-merge` alone when the repository allows only one way |
| close it, abandon it | `--pr-close` |

Several of these can go in one command, the ticket's and a pull request's together.

- **Use the names from step 2.** Pick a status from `statuses` and a person from `people`. When the user's word fits one of them plainly ("done" and `Done`), use it. When it fits several (two people called Marko), or none, do nothing and say which were possible.
- **Pick the thread from what it says.** Match "Dana's comment about the timeout" to the thread whose `by` and `text` say so. When several fit, or none, do nothing and list them.
- **Merging and closing happen only when asked in so many words.** Never merge or close because it seems the next step.
- **A comment is the user's words.** Write the comment, a reply too, as they gave it, fixing only obvious typos. When they asked for one but did not say what it says, do nothing and ask what it should say.
- **Anything else**, such as editing the description, deleting the ticket, a pull request that is not in `pull_requests`, or pushing, committing or changing a branch, is not something this skill does. Say so and stop.

## 4. Do it

```bash
tickets act do ABC-1 --status "Done" --comment "Shipped in the 2.3 release."
```

It answers with `done`: one line per change, such as `status: In Review → Done`. When it answers `refused`, nothing was changed, unless the answer says that some changes were made before the refusal. Name those. When it lists `choices`, give them.

Run it once. Do not try other names until one works: a refusal goes back to the user.

## 5. Say what happened

One line: what changed on the ticket, with its id, such as "ABC-1: moved to Done and commented." When nothing changed, say why in one line, such as "Nothing changed on ABC-1: two people are called Marko (Marko Novak, Marko Horvat)."
