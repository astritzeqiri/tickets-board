---
name: ticket-take-action
description: Do what the user says with one ticket, such as mark it done, move it to another status, assign it to someone, change its priority, leave a comment, or ignore or snooze it on the ticket board. Use when asked to take an action on a named ticket, or /ticket-take-action ABC-1 what to do.
---

# Take action on one ticket

The user says what to do with one ticket, and this skill does exactly that and nothing more. Then it says in one line what changed.

Unlike the other ticket skills, this one writes. It changes only the ticket the user names, only in the ways listed below, and only what they asked for. It never pushes, commits, opens or edits a pull request, or touches another ticket.

## The command

Everything goes through one command, `tickets act`. <!-- TICKETS_BIN -->

## 1. Which ticket, and what to do

The ticket is the id the user gave (`/ticket-take-action ABC-1 mark it done`). When there is none, use the ticket this chat is about: the id in its title, or the one the conversation has worked on. When that is not clear, ask which ticket and stop.

What to do is the rest of what the user wrote.

## 2. Read the ticket

```bash
tickets act show ABC-1
```

It answers with the ticket's title, status, assignee and priority, and what each can be set to: `statuses`, `people` and `priorities`. When it answers `refused`, say why in one line and stop. When the answer also has `connect`, the tracker lets this machine read but not change tickets: say so, and that the card on the ticket board has a button to connect it. When it says several projects use the prefix, run it again with `--project NAME`.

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
| ignore it, hide it, not my business | `--ignore`: the ticket leaves the ticket board. The tracker is not touched |
| snooze it, later, next week | `--snooze YYYY-MM-DD`: the day it comes back on the board |

Several of these can go in one command.

- **Use the names from step 2.** Pick a status from `statuses` and a person from `people`. When the user's word fits one of them plainly ("done" and `Done`), use it. When it fits several (two people called Marko), or none, do nothing and say which were possible.
- **A comment is the user's words.** Write the comment as they gave it, fixing only obvious typos. When they asked for one but did not say what it says, do nothing and ask what it should say.
- **Anything else**, such as editing the description, adding other labels, removing labels, linking tickets, or deleting the ticket, is not something this skill does. Say so and stop.

## 4. Do it

```bash
tickets act do ABC-1 --status "Done" --comment "Shipped in the 2.3 release."
```

It answers with `done`: one line per change, such as `status: In Review → Done`. When it answers `refused`, nothing was changed, unless the answer says that some changes were made before the refusal. Name those. When it lists `choices`, give them.

Run it once. Do not try other names until one works: a refusal goes back to the user.

## 5. Say what happened

One line: what changed on the ticket, with its id, such as "ABC-1: moved to Done and commented." When nothing changed, say why in one line, such as "Nothing changed on ABC-1: two people are called Marko (Marko Novak, Marko Horvat)."
