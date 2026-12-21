# Ticket board

A morning check of every ticket you have in flight, on a small local board.

It reads your ticket tracker, your pull requests and your local git, cross-checks them, and
answers one question: **what should I work on today?**

- **Your move**, with today's top three first and why
- **Waiting on others**, with who and for how long
- **Not started** and **Done recently**
- **Mismatches**, where the sources disagree (merged but still "In Review", a pull request
  with no reviewer, a branch never pushed)

The board refreshes itself every two minutes by rule, with no agent and no tokens. An agent
refresh is there when you want the wording judged by a model.

It only reads. It never comments, changes a ticket or a pull request, pushes or commits. The
one exception is [Take action](docs/take-action.md): you say what to do on one ticket, confirm,
and it changes that ticket and nothing else.

## Set it up

Paste this to the AI agent you use, on the computer you want it on:

> Set up https://github.com/astritzeqiri/tickets-board on this computer. Read its SETUP.md and follow it.

The agent installs the skills, helps you connect your tracker and pull-request host, sets up
your project and runs the first refresh. It asks before installing anything else, and every
sign-in is yours to do. [SETUP.md](SETUP.md) is the guide it follows.

By hand:

```bash
git clone https://github.com/astritzeqiri/tickets-board.git ~/tickets-board
```

```bash
~/tickets-board/install.py
```

```bash
tickets doctor
```

Then open your agent in one of your project's repositories and ask for `/tickets` (or "run
the tickets skill"). The first run asks about the project, refreshes, and opens the board at
<http://localhost:4777> (on a Mac also <http://tickets.local>). An agent with no skills folder can be told to read
`~/tickets-board/skills/tickets/SKILL.md` and follow it.

## What it works with

| | Supported |
| --- | --- |
| Agents | Any agent that can read a file and run a shell command. Skills are installed for Claude Code, Codex, Cursor, Gemini CLI and OpenCode. |
| Ticket tracker | Linear (its MCP server) or Jira Cloud (an API token), per project |
| Pull requests | GitHub (`gh`), Azure DevOps (a personal access token, or its MCP server) |
| Talk about a ticket (optional) | Slack and Wispr Flow, through their MCP servers |
| System | macOS or Linux, Python 3.8 or newer, git |

## Everyday commands

| Command | Does |
| --- | --- |
| `tickets board` / `tickets stop` | Start or stop the board |
| `tickets autostart on` | macOS: start the board at login, with a menu bar icon |
| `tickets watch on` / `off` | The automatic refresh |
| `tickets connect` | Say what is connected, or sign in to a source |
| `tickets update` | Install the newest release; `--check` only says whether there is one |
| `/ticket-check ABC-1` | In an agent session: recheck one ticket |
| `/ticket-take-action ABC-1 mark it done` | In an agent session: change one ticket |

## More

- [The board](docs/board.md): cards, keys, sessions about a ticket, starting at login
- [Connecting the sources](docs/sources.md): Linear, GitHub, Azure DevOps, Jira, Slack, Wispr Flow
- [The refresh](docs/refresh.md): the automatic refresh, the agent refresh and `board.json`
- [Take action and Ask](docs/take-action.md): changing a ticket, and asking about one
- [Where things are kept](docs/files.md): settings, the projects file, the code layout
- [Versions and updates](docs/updates.md): updating from the GitHub releases, and making one
- [How it works](docs/how-it-works.md) and [the rules](docs/rules.md)
- [Claude desktop app extras](integrations/claude/README.md): titles that follow the ticket's stage

## Updating and removing

The board's bottom left corner and the menu bar icon show the version and say when a new release
is out. **Update** there, or `tickets update`, installs it (or the board does by itself, if you
pick Install them in Settings):
it moves this folder to the release with git, writes the skills again, rebuilds the menu bar
icon and starts the board on the new code, never during a refresh. It never discards a change
of yours. See [Versions and updates](docs/updates.md).

```bash
~/tickets-board/install.py --uninstall
```

This removes the skills, the `tickets` link and the login items. Your settings stay in
`~/.config/tickets-board`; delete that folder to remove them too.

## License

MIT. See [LICENSE](LICENSE). The link icons on the board are from Simple Icons (CC0); the names and marks belong to their owners.
