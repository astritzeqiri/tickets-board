# Setup guide for an AI agent

You are an AI agent, and a person has asked you to set up Tickets board on their computer.
Follow these steps in order. Each step says how to check that it worked. Finish with the
report in step 9.

What you are installing: a morning ticket check that you (or another agent) run for the
person, and a small local web page that shows its result. [README.md](README.md) describes
it for people.

## Rules for the whole setup

- **Ask before anything outside this guide.** Installing this repository and writing its
  settings folder is what the person asked for. Installing other software (Python, git,
  `gh`, Node), adding a connector or MCP server to an agent, and changing an agent's
  settings each need a yes first. Say what you would run and why.
- **Never handle a secret.** Do not ask for, type, store or print a password, token or API
  key. Every sign-in below is done by the person, in their browser or their terminal. Give
  them the command and wait.
- **The check only reads.** Never comment on or change a ticket or a pull request, and
  never push or commit in the person's repositories, during setup or the first run.
- **Do not guess a missing source.** A source that is not connected is skipped and
  reported. Do not reach it another way.
- **Do not edit files in this repository** during setup. Settings go in
  `~/.config/tickets-board`.
- A step that fails is reported with its output. Do not work around it silently.
- **Call the command by its full path** during setup: `~/tickets-board/bin/tickets`. A bare
  `tickets` may be missing from the `PATH`, or be an older install.
- If your shell does not keep its folder between commands, put `cd <folder> &&` in front of
  each command that a step says to run from a folder.

## 1. Check the machine

Run each and read the result:

```bash
python3 --version
```

```bash
git --version
```

- Python must be 3.8 or newer, and git must exist. If either is missing, stop and ask the
  person to install it (or for a yes to install it with their package manager).
- macOS and Linux are supported. On Windows, stop and say it is not supported yet (WSL works
  as Linux).

## 2. Get the code

Use `~/tickets-board` unless the person named another folder.

- The folder does not exist: `git clone https://github.com/astritzeqiri/tickets-board.git ~/tickets-board`
- It exists and is this repository (`git -C ~/tickets-board remote get-url origin` ends in
  `tickets-board` or `tickets-board.git`): `git -C ~/tickets-board pull --ff-only`. If the
  pull fails, stop and report it; do not reset or discard anything.
- It exists and is something else: stop and ask where to put it.

The rest of this guide writes `~/tickets-board`; use the real folder.

## 3. Install

```bash
~/tickets-board/install.py
```

It finds an agent by its settings folder (`~/.claude`, `~/.codex`, `~/.cursor`,
`~/.gemini`, `~/.config/opencode`, `~/.agents`) and prints one line for each one it wrote
the skills for, then the `tickets` command link and the settings folder.

- If the agent you are is not in the output, name it (`--agent claude`, `codex`, `cursor`,
  `gemini`, `opencode` or `agents`), or give the folder it reads personal skills from
  (`--skills-dir <folder>`). If it has no skills folder at all, that is fine: you will read
  the skill files by path (steps 7 and 8).
- A line that starts with `skipped` means that folder already holds a `tickets` or
  `tickets-setup` skill this installer did not write. Tell the person, and use `--force`
  only on their yes.
- "`~/.local/bin` is not on your PATH" and "exists and is something else; left alone" are
  notes, not failures: the installed skills carry the command's full path.
- A newly written skill usually shows up only after the agent is restarted. Say so in the
  report. You do not need the restart to finish this guide.

Check:

```bash
~/tickets-board/bin/tickets doctor
```

`ok` is fine, `..` is a step still to do, `!!` is broken. The command fails (exit code 1)
only when a line shows `!!`. At this point `projects` shows `..`; step 7 fills it.

## 4. Find out what the person uses

Ask once, in one message, and skip what they already told you:

1. Which ticket tracker? (**Linear** or **Jira** Cloud; for Jira, its site, such as acme.atlassian.net.)
2. Where do the pull requests live? (**GitHub**, **Azure DevOps**, both, or neither.)
3. Which agent should the board's **Check with agent** button run in the background? (Default: the
   agent you are, when it is Claude Code or Codex.)

If their tracker is neither, say plainly that the check will then only have git and the
pull requests to go on, and ask whether to continue. The tracker is recorded per project in
step 7 (`--jira <site>` for Jira); a project that names none reads Linear.

## 5. Connect the sources

The check reads with the board's own connections, not the agent's: Linear needs one press
of **Connect** under Accounts in the board's Settings, on its main page (or `tickets connect linear`, which opens the
sign-in in the person's browser), Azure DevOps a personal access token with the Code (Read)
scope, made at `https://dev.azure.com/<organization>/_usersSettings/tokens` (Settings links
the page) and pasted there (or `tickets connect azure --token`, which asks for it), and
GitHub `gh auth login`. Jira needs the person's Atlassian email and an API token they make at
id.atlassian.com/manage-profile/security/api-tokens, typed by them under Accounts in the
board's Settings once the project names its site. Those are done in step 9, once the board runs. Connecting the agent
itself, below, is what lets it read a source the board cannot, and what the full agent check
uses; it is optional.

For each source the person uses, first check whether it already works. Only when it does
not, offer the command, get a yes, and let the person do the sign-in. A sign-in you cannot
do from where you are (a browser page, a `/mcp` menu) is handed to the person: tell them
the exact step, carry on with the rest of the guide, and list it in the report.

**Linear.** It works if you have a tool that lists Linear issues (often named
`list_issues` on a server called `linear` or `Linear`) and one small read succeeds: list
the person's own issues with a limit of 1. That read is allowed. If there is no such tool,
add Linear's MCP server (`https://mcp.linear.app/mcp`) to the agent, under the name
`linear`:

| Agent | Command |
| --- | --- |
| Claude Code | `claude mcp add --transport http linear https://mcp.linear.app/mcp`, then `/mcp` in a session to sign in |
| Codex | `codex mcp add linear --url https://mcp.linear.app/mcp` |
| Cursor | add it to `~/.cursor/mcp.json`, then `cursor-agent mcp login linear` |
| Other | add a remote MCP server with that URL the way the agent's documentation says |

The person signs in to Linear in their browser. A new server is usually only visible in a
new session of the agent.

**GitHub.** Check:

```bash
gh auth status
```

"Logged in" means it works. If `gh` is missing, ask before installing it. If it is not
logged in, ask the person to run `gh auth login` themselves.

**Azure DevOps.** It works if you have a tool named `repo_pull_request` (the
`@azure-devops/mcp` server). If not, it needs Node.js and the person's organization name.
Its command line is `npx -y @azure-devops/mcp <organization>` (add
`--tenant <tenant id>` when the person signs in with a specific tenant). Add it to the
agent as a stdio MCP server, for example
`claude mcp add azure-devops -- npx -y @azure-devops/mcp <organization>`. The person signs
in when it first runs.

**Slack and Wispr Flow (optional).** The board can show, with each ticket, the Slack messages
and recorded Wispr Flow meetings that name it. Mention this once; set it up only if the person
wants it, after the board runs. Wispr Flow is one press of **Connect** under Accounts in the
board's Settings (or `tickets connect wispr`). Slack needs a Slack app of the person's own,
made from `examples/slack-app.json` at https://api.slack.com/apps ("From a manifest"), with
**Slack Model Context Protocol (MCP) Server** turned on under **Agents** (the manifest cannot do
that; without it Slack answers 400), installed to their workspace; they copy its User OAuth Token (`xoxp-`) into the Slack row of Settings
themselves (or run `tickets connect slack`, which asks for it). Never read or type that token.

Write down which sources work now, which need a restart of the agent, and which were
left out. You need this for the report.

## 6. Choose what the Check with agent button runs

The file is `~/.config/tickets-board/board.json`. The installer created it with a default.
Replace its whole content with the matching file from `examples/`, then change what the
person asked for:

- **Claude Code**: `examples/board.claude.json`. A small model at medium effort is enough,
  which is what the example has.
- **Codex**: `examples/board.codex.json`.
- **Anything else**: `examples/board.custom.json`. Put the agent's own non-interactive
  command line in `command`, with `{prompt}` where the instructions go, and choose the
  narrowest permission mode that still lets it run shell commands and write to
  `~/.cache/tickets-board`. If you do not know that agent's non-interactive flags, read its
  help output; do not invent flags. If it has no non-interactive mode, leave the default
  and say in the report that the Check with agent button will not work, while everything else does.

The README's table explains every key. Leave a key out to get its default.

If the person starts the Claude desktop app with its own data folder (a `--user-data-dir`
option in their shortcut or alias), add that folder as `"claude_app_dirs": ["<folder>"]`
so the board can find that app's chats. Ask; do not search their disk for it.

**The headless run is a separate process.** It has only the sources saved in that agent's
own configuration, not the ones of your current session. Check what it will see:

| Agent | Command | What to look for |
| --- | --- | --- |
| Claude Code | `claude mcp list` | `linear`, and `azure-devops` if used, shown as connected |
| Codex | `codex mcp list` | the same two names, enabled |

- A source that is missing there is added as in step 5 (a yes first), or left out and
  reported.
- Claude Code only: the run may use the tracker and pull-request tools of servers named
  `linear`, `claude.ai Linear` (the built-in connector) and `azure-devops`. A server under
  any other name needs its tool names in `allowed_tools`, for example
  `"mcp__mytracker__list_issues"`; otherwise its calls are refused and the board's log
  says so.
- Claude Code only: to give the run an Azure DevOps server without adding it to the
  agent, copy `examples/mcp.json` to `~/.config/tickets-board/mcp.json` and fill in the
  organization. When that file does not exist, nothing is passed; that is normal.

Check:

```bash
~/tickets-board/bin/tickets doctor
```

`check agent` must show `ok` with the program's path, and `check settings` must show
the model and effort you set.

## 7. Set up the person's project

Ask which folder holds the project's repositories, if you are not already in it. From
that folder, follow [skills/tickets-setup/SKILL.md](skills/tickets-setup/SKILL.md) to the
end. It guesses the project's name, ticket prefixes and pull-request locations from the
repositories and asks the person to confirm.

Wherever a skill says `tickets`, run `~/tickets-board/bin/tickets`.

Check: `~/tickets-board/bin/tickets gather --which`, run from that folder, names the
project.

## 8. Run the first check

From the same folder, follow [skills/tickets/SKILL.md](skills/tickets/SKILL.md) to the
end. It runs the check as code, reads the saved run, writes the report and starts the board.

The check needs the board's connections (step 5's first paragraph). When it says a source
could not be read, start the board (`tickets board`), have the person connect that source
on its Settings page, and run the check again. The skill offers to read with your own
tools this once when you have them; that is the slow way, and fine for a first run.

Check:

```bash
~/tickets-board/bin/tickets board
```

It prints the board's address (`http://localhost:4777` unless the port was changed). Give
the person that address with `/<name>` added. `~/tickets-board/bin/tickets stop`
stops the board.

## 9. Report

Tell the person, briefly:

- where the code and the settings are (`~/tickets-board`, `~/.config/tickets-board`);
- which agents got the skills, and that a restart of the agent makes `/tickets` appear;
- each source: working, needs a sign-in or restart, or left out;
- what the Check with agent button runs, or that it is not set up;
- that the board can check by itself (`tickets watch on`): code looks every two minutes and
  judges each ticket by rule, for free. Asking the agent about changed tickets instead is
  a setting (**Judge with**, on the Settings page), and spends tokens only when a ticket
  gets a new comment or review thread. Turn the
  check on only if the person says yes. Also that Linear needs one press of **Connect** under
  Accounts in the board's Settings, on its main page (or `tickets connect linear`), and Azure DevOps a personal
  access token with the Code (Read) scope, pasted in Settings (or
  `tickets connect azure --token`, which asks for it). The approval and the token are
  theirs: never approve it, and never ask for, type or read a key or a token;
- the board's address, and that `tickets board` starts it again after a reboot. On a Mac,
  offer `tickets autostart on` (the board starts at login, with a menu bar icon), and run
  it only if the person says yes, since it adds two login items;
- today's focus from the first check; or, if the check could not run, why, and that the
  board stays empty until one does;
- anything that failed, with the output.

Then, only if they use the Claude desktop app, mention the optional extras in
[integrations/claude/README.md](integrations/claude/README.md) (chat titles that follow
the ticket, buttons that open a chat). Changing `~/.claude/settings.json` for the title
hook needs their yes.

## If something goes wrong

| Problem | What to do |
| --- | --- |
| `tickets: command not found` | `~/.local/bin` is not on the `PATH`. Use `~/tickets-board/bin/tickets`; the installed skills already carry the full path. |
| `the board did not start; is port 4777 taken?` | Another program uses the port. Set `TICKETS_BOARD_PORT` to a free port for the `tickets board` command, and give the address it prints. |
| `/tickets` is unknown to the agent | Restart the agent. If it has no skills folder, tell it to read `skills/tickets/SKILL.md` and follow it. |
| The board is empty | No check has been saved for that project yet. Run step 8. |
| Check with agent fails | Open **Log** on the board; the last lines say why. Most often the headless agent lacks a source (see step 6) or the program in `board.json` is not found. |
| A repository's stage is wrong | The check reads deploys from `stg-*` and `prd-*` tags. A repository that deploys by branch needs a `deploy_branches` entry in `projects.json` (see `examples/projects.json`). |

## Updating later

```bash
git -C ~/tickets-board pull --ff-only
```

```bash
~/tickets-board/install.py
```
