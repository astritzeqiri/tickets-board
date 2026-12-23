#!/usr/bin/env python3
"""Make a release: write the version, commit it, tag it, push both and publish a GitHub release.

  dev/release.py patch|minor|major      the next version after the one in tickets/version.py
  dev/release.py 1.4.0                  that version; the one in tickets/version.py tags it as it is (the first release)
  dev/release.py patch --dry-run        say what it would do, and do nothing

It runs from a clean main that has everything origin/main has, asks before it pushes, and needs `gh` signed in to
publish the release. The notes are GitHub's own list of what changed since the last release. Boards that check for
updates see it within a day.
"""
import argparse
import os
import re
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, os.path.join(REPO, "tickets"))
import update  # noqa: E402

VERSION_FILE = os.path.join(REPO, "tickets", "version.py")


def git(*args):
    done = subprocess.run(["git", "-C", REPO] + list(args), capture_output=True, text=True)
    if done.returncode != 0:
        raise SystemExit("git %s: %s" % (" ".join(args), (done.stderr or done.stdout).strip()))
    return done.stdout.strip()


def next_version(current, wanted):
    parts = update.parse(current)
    if parts is None:
        raise SystemExit("tickets/version.py holds %r, which is not X.Y.Z" % current)
    major, minor, patch = parts
    if wanted == "major":
        return "%d.0.0" % (major + 1)
    if wanted == "minor":
        return "%d.%d.0" % (major, minor + 1)
    if wanted == "patch":
        return "%d.%d.%d" % (major, minor, patch + 1)
    given = update.parse(wanted)
    if given is None or wanted.startswith("v"):
        raise SystemExit("give patch, minor, major or a version such as 1.4.0")
    if given < parts:
        raise SystemExit("%s is before %s" % (wanted, current))
    return wanted       # the same version too: the first release, or one whose tag is still missing


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("version", help="patch, minor, major or X.Y.Z")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--yes", action="store_true", help="push and publish without asking")
    args = parser.parse_args()

    current = update.version_on_disk()
    version = next_version(current, args.version)
    tag = "v" + version
    if git("rev-parse", "--abbrev-ref", "HEAD") != "main":
        raise SystemExit("release from main")
    if git("status", "--porcelain", "--untracked-files=no"):
        raise SystemExit("commit or stash your changes first")
    git("fetch", "--quiet", "--tags", "origin")
    if git("rev-list", "--count", "HEAD..origin/main") != "0":
        raise SystemExit("main is behind origin/main: pull first")
    if git("tag", "--list", tag):
        raise SystemExit("%s exists already" % tag)
    if subprocess.run(["gh", "auth", "status"], capture_output=True).returncode != 0:
        raise SystemExit("gh is not signed in: run gh auth login")

    same = version == current
    print("%s: %stag %s, push main and the tag, publish the release" % (
        tag, "" if same else "write %s -> %s in tickets/version.py and commit it, " % (current, version), tag))
    if args.dry_run:
        return 0
    if not args.yes and input("Push and publish %s? [y/N] " % tag).strip().lower() != "y":
        print("Nothing done.")
        return 1

    if not same:
        with open(VERSION_FILE, encoding="utf-8") as handle:
            text = handle.read()
        with open(VERSION_FILE, "w", encoding="utf-8") as handle:
            handle.write(re.sub(r'VERSION = "[^"]*"', 'VERSION = "%s"' % version, text))
        git("commit", "--quiet", "-m", "Version %s" % version, "--", "tickets/version.py")
    git("tag", "-a", tag, "-m", "Version %s" % version)
    git("push", "--quiet", "--atomic", "origin", "main", "refs/tags/" + tag)
    done = subprocess.run(["gh", "release", "create", tag, "--repo", update.REPOSITORY, "--verify-tag",
                           "--title", tag, "--generate-notes"], cwd=REPO)
    if done.returncode != 0:
        print("The tag is pushed but the release is not published. Publish it with: gh release create %s --verify-tag --generate-notes" % tag)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
