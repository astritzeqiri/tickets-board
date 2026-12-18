# Versions and updates

The version is in `tickets/version.py`. Each release is a git tag `vX.Y.Z` with a GitHub
release beside it, and `tickets version` says which one you have. A copy that is not exactly
on a release says how far it is from one, such as `0.3.0 (v0.3.0-4-gabc1234-dirty)`.

## Getting a new version

The board asks GitHub for the newest release at most once a day, and shows a new one here,
each with a way to install it:

- **The board**, in the bottom left corner of every page. It shows the version you have, and
  when a release is out, that release, a link to what is new and **Update**.
- **The menu bar icon** (macOS, with `tickets autostart on`). Its menu shows the version, and
  when a release is out, **Update to vX.Y.Z…** and **What is new**. The icon gets a small arrow,
  and macOS says once that the release is out.
- **The terminal**:

```bash
tickets update --check
```

```bash
tickets update
```

`tickets update --to v0.2.0` installs a named release, an older one too. Settings for all
projects has an Updates section with the version, the newest release, Check now and Update.
The board and the menu ask before they install.

An update:

1. fetches the release tags from GitHub,
2. fast-forwards `main` to the release (or, for an older release, moves it back with
   `git reset --keep`),
3. writes the installed skills again (`install.py --refresh`), since the agents read copies,
4. rebuilds the menu bar icon when it is in use and its code changed,
5. and the board starts again on the new code by itself. An open page offers a reload.

It refuses, and changes nothing, when that could lose anything of yours: changes that are not
committed, commits on `main` that are not on GitHub, or a branch other than `main`. Files git
does not track are left alone. It also waits while a refresh, a check, Take action or a
question runs.

## Installing by itself

`board.json` `"updates"`, also under Settings for all projects:

| Value | Does |
| --- | --- |
| `"notify"` | The default: the board and the menu bar say when a release is out |
| `"auto"` | Also installs it while nothing runs on the board, the same way as Update |
| `"off"` | Never asks GitHub |

What the last check saw is kept in `~/.cache/tickets-board/update.json`.

## Making a release

An agent working in this repository asks after a change whether to release it, and follows
[the release skill](../.claude/skills/release/SKILL.md) (`/release` in Claude Code): it checks,
shows what the release holds, proposes the version and publishes only after you confirm.

By hand, from a clean `main` that has everything `origin/main` has, with `gh` signed in:

```bash
dev/release.py patch
```

`minor`, `major` or a version such as `1.4.0` work too, and `--dry-run` only says what it
would do. The first release tags the version already in `tickets/version.py`:
`dev/release.py 0.1.0`. It writes the version, commits it, tags it, asks before it pushes `main` and the
tag together, and publishes the release with GitHub's list of what changed. Boards see it
within a day, or at once with Check now.
