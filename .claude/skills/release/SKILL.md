---
name: release
description: Release a new version of Ticket board, the GitHub release every install is offered. Checks the code, shows what changed since the last release, proposes the version, and publishes it with dev/release.py only after the person confirms. Use when asked to release, publish or tag a new version, or after a change when the person says yes to releasing it.
---

# Release a new version

This is for working on this repository. A release is a tag `vX.Y.Z` on `main` with a GitHub
release beside it. Every install's board and menu bar icon offer it within a day, and some
install it by themselves, so it reaches other people's machines. Nothing here is published
without the person's yes in this chat.

## 1. Check the code is ready

Run each from the repository and stop at the first that fails; say what failed.

```bash
git status --short
```

Nothing listed, except files git does not track. Changes not committed are the person's to
commit first: ask, do not commit them yourself unless they say so.

```bash
git fetch --quiet --tags origin && git status -sb | head -1
```

It must be on `main` and say neither `ahead` nor `behind`. Ahead: ask before pushing. Behind:
stop, and say they need to pull.

```bash
python3 -m unittest discover tests
```

Every test passes.

```bash
gh auth status
```

`gh` is signed in, to the account that can publish releases of the repository.

## 2. Say what the release holds

The version in `tickets/version.py` and the newest release tag:

```bash
python3 -c "import sys; sys.path.insert(0, 'tickets'); import version; print(version.VERSION)"
```

```bash
git describe --tags --abbrev=0 --match 'v[0-9]*'
```

What changed since that tag (with no tag yet, this is the first release; list the recent
commits instead):

```bash
git log --oneline <tag>..HEAD
```

If nothing changed since the tag, say there is nothing to release and stop.

## 3. Propose the version and ask

- **patch** (0.1.0 → 0.1.1): fixes and small changes.
- **minor** (0.1.0 → 0.2.0): something new.
- **major** (0.1.0 → 1.0.0): an existing install has to do something by hand, such as a
  setting renamed or removed or a file that moved.
- **The first release**: no `v*` tag exists yet; release the version already in
  `tickets/version.py` as it is.

Tell the person, in a few lines: the version you propose and why, and what goes in it (the
commits, summed up, not pasted). Ask them to confirm the version. Wait for a clear yes. A
different version from them is their answer; use it.

## 4. Publish

Look first, with what they confirmed (`patch`, `minor`, `major`, or the version itself):

```bash
dev/release.py <patch|minor|major|X.Y.Z> --dry-run
```

Then, with the same argument:

```bash
dev/release.py <patch|minor|major|X.Y.Z> --yes
```

`--yes` skips the script's own question, so run it only after their yes in step 3. It
writes and commits the version (unless it is already that version), tags it, pushes `main`
and the tag together, and publishes the release with GitHub's list of what changed.

If it fails after pushing the tag, it says so and gives the command that publishes the
release. Report that; do not delete or move a tag that was pushed.

## 5. Check and report

```bash
gh release view v<version> --json tagName,url,publishedAt
```

Tell the person the release's address, and that boards offer it within a day (at once with
Check for updates in the version menu, or `tickets update --check`).
