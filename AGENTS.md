# For AI agents

**Asked to set this up on someone's computer?** Follow [SETUP.md](SETUP.md) from the top.
Do not improvise an install from the README.

**Asked to run a ticket check?** Follow [skills/tickets/SKILL.md](skills/tickets/SKILL.md).
`tickets` in it is `bin/tickets` in this repository.

## Working on this repository

- Python standard library only, 3.8 or newer. No packages, no build step. The board is one
  file, `tickets/board/index.html`.
- This repository is public. Never commit a person's settings or saved runs
  (`projects.json`, `board.json`, `mcp.json`, `state-*.json`, `history-*.jsonl`, `asks-*.json`), and keep
  real project names, organizations, tenant ids and ticket ids out of code, examples and
  docs. Examples use `acme` and `ABC-1`.
- The skills in `skills/` are the source. The copies in an agent's skills folder are
  written by `install.py`; never edit those.
- The skills must stay agent-neutral: name a tool by what it does, and mark anything that
  only one agent has as that agent's only.
- The check only reads. Nothing here may comment on, change or create a ticket or a pull
  request, or push or commit in a person's repositories. The one exception is Take action
  (`tickets/act.py`, `tickets/pulls.py`, `skills/ticket-take-action`): it changes the one ticket
  a person names and the pull requests the board linked to that ticket, only in the ways they
  ask and only after they confirm, and never a repository (no push, commit or branch). Keep it
  that narrow. Updating (`tickets/update.py`) moves only this board's own clone to a release,
  and refuses whenever that could lose a change.
- Run the tests after a change to how comments are read: `python3 -m unittest discover tests`.
  A new rule for reading comments gets a test there, with made-up names.
- Try changes against a scratch copy, never the person's real data:
  `TICKETS_HOME=/tmp/th TICKETS_CACHE=/tmp/tc TICKETS_BOARD_PORT=4778 bin/tickets board`.
- Do not restart a running board while an agent check is in progress; it kills the agent check.
  A restart is rarely needed anyway: the board reads `tickets/board/index.html` on every page load,
  so a change to the page shows on reload, and it restarts itself on changed Python code within
  about half a minute, never during a refresh.

## Versions and releases

- The version is in `tickets/version.py`. Only `dev/release.py` changes it; never edit it by hand.
  A release is a tag `vX.Y.Z` on `main` with a GitHub release beside it. Every install's board
  and menu bar icon offer it to the person within a day, and some install it by themselves, so
  a release reaches people's machines: never make one without a yes.
- **Ask about a release after a change.** When a change that people would notice (a fix, a new
  feature, a change to the board, a skill or a setting) is committed and pushed to `main`, ask
  the person whether to release it. Propose the version and say why: **patch** for fixes and
  small changes, **minor** for something new, **major** when an existing install has to do
  something by hand (a setting renamed or removed, a file that moves). A change only to docs,
  tests or `dev/` needs no release; say so instead of asking. Ask once per change, and not
  again if they said no.
- **Make it** by following [.claude/skills/release/SKILL.md](.claude/skills/release/SKILL.md)
  (`/release` in Claude Code; any other agent reads the file). It checks, shows what the release
  holds, and runs `dev/release.py` only after the person confirms the version.
