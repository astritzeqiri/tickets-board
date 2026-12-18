# The refresh

[how-it-works.md](how-it-works.md) follows one refresh from start to finish: what
starts it, what it reads, the rules, where an agent comes in, and what the board shows.

The board can keep itself up to date, judging every ticket by rule, with no agent and no tokens.

```bash
tickets watch on
```

Every two minutes the board reads the sources itself, as plain code, which costs nothing.
A commit, a push, a new branch, a checkout or a plan written on this machine starts a refresh
within seconds. Changes in Linear or a pull request wait for the next refresh, or **Refresh**.
Each ticket gets a print of the facts it rests on, and the print says whether it changed.

Then every ticket is judged by rule: code works out its stage, whose move it is, the
reason chip and its two lines, from the facts alone. It reads who a comment mentions,
whether it asks something, and quotes its first sentence. A refresh takes seconds and costs
nothing. The rules are `judge()` and `cross_check()` in `tickets/watch.py`; what they cover
is in [rules.md](rules.md). An agent judges only when you ask for one: **Refresh with agent**, in the menu beside Refresh, has it word
every ticket. Its words stay on a ticket until the ticket changes.

Either way, nothing is saved when nothing changed, and a changed ticket is marked new for the day.
A project can judge its own way, or refresh on its own timer, from its Settings tab.

"Refreshed … ago" at the top of the board says when it last looked. The switch, and how
often it runs, are on the board's Settings page.

You don't have to wait for the next refresh:

- **Refresh**, beside "Refreshed … ago", runs the refresh at once, even when the automatic one is off.
- **Refresh**, under the three dots beside a ticket's chevron, does the same, and judges that ticket again even if
  nothing about it changed. Use it right after you move a ticket in Linear. From a terminal:
  `tickets watch --project acme --ticket ABC-1`, whose answer carries that ticket's facts,
  card, mismatches and history.
- To have the agent read one ticket's comments and word its card, for a few tokens, add `--agent`
  to that command. On the board, the agent only refreshes every ticket at once.

How each source is signed in to is in [sources.md](sources.md).

- `tickets watch status` says which sources this machine can read, and when each project
  was last refreshed.
- `tickets watch` runs one refresh now; `--dry-run` says what it would do and does nothing.
- `tickets watch compare` lists where the agent's last answers and the rules disagree. Each
  ticket the agent judges keeps the rules' answer beside its own, under `rule`.
- `tickets watch off` stops the automatic refresh. The board then changes only when you
  press Refresh.

A source that cannot be read is named, and the refresh waits for it rather than judge on half
the facts. When the agent fails on a set of changes, it is tried on the same set again
after half an hour, not on every refresh.

It only reads. It never changes a ticket or a pull request.

## The agent refresh

An agent refresh has an agent judge and word every ticket, and shows its log and token
use. **Refresh with agent**, in the menu beside the board's Refresh button, starts it, as does
**Run an agent refresh…** in a project's settings; both ask first. While it runs, the board's header shows how far it is, with its log and a way to stop it.

**Code gathers, the agent judges.** The board reads the tracker, the pull requests and git
itself, then hands the agent one page of facts: each ticket's status, latest comments,
branches, pull requests and unresolved review comments. The agent starts with no tools, no
servers and no project instructions, reads what the comments mean, and answers with its
judgement and wording in one model call. Code fills in the rest and saves. The rules it
judges by are in `tickets/judge.md`.

On the project this was measured on, an agent refresh of 17 tickets went from 13 model calls and
about 750,000 tokens read to one call and about 10,000.

`~/.config/tickets-board/board.json` says which agent runs:

```json
{
  "agent": "claude",
  "model": "sonnet",
  "effort": "medium",
  "timeout_minutes": 25
}
```

| Key | Meaning |
| --- | --- |
| `agent` | `claude`, `codex`, or any name when `command` is given |
| `binary` | Path to the agent's program, when it is not on the `PATH` |
| `model`, `effort` | Passed to the agent. A small model at medium effort is enough for this job. |
| `profile_dir` | A second profile to run as: sets `CLAUDE_CONFIG_DIR` for Claude Code, `CODEX_HOME` for Codex |
| `command` | Any other agent: its command line as a list. `{prompt}` is replaced by the instructions; without it they are sent on standard input. `{project}` and `{cwd}` are also replaced. |
| `claude_app_dirs` | Extra Claude desktop app data folders to look for sessions in |
| `new_chat` | What the **New session** menu offers, as a list of `claude`, `codex` (the apps), `claude-code`, `codex-cli`, `cursor-agent` (terminal). Default: whatever is installed on the machine. |
| `default_chat` | The one of those that the **New session** button starts by itself; the others are in the menu on its chevron. Default: the first one the menu offers. A project can name its own in its Settings tab. |
| `timeout_minutes` | The run is stopped after this long |
| `watch`, `watch_minutes` | The automatic refresh on or off, and how often it runs (default every 2 minutes) |

`examples/` has a starting file for Claude Code, Codex and a custom command.

**What the run may do.** Nothing but answer: Claude Code and Codex are started with no tools,
no servers, no skills and no project instructions, and Codex in its read-only sandbox. When
code cannot read a source, an agent refresh stops and names it, rather than run the agent on
half the facts. With a custom command, what the agent may do is whatever that command line
allows: give it the narrowest mode the agent has.

**What has been tested.** Claude Code runs the agent refresh end to end. The Codex command
line starts and its output is parsed, but a refresh with Codex has not been run yet. Other
agents go through `command`; their output is shown in the log line by line, without token
counts.
