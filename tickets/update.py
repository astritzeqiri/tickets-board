"""Updates from the GitHub releases. The board's code is a git clone, so an update moves it to a release's tag.

  update.py status [--check]      this version, the newest release and whether it can be installed (--check asks GitHub now)
  update.py apply [--to vX.Y.Z]   move to the newest release, or to the one named (an older one too)

Checking only reads: one call to GitHub's API a day at most, kept in the cache folder. Updating changes this clone
and nothing else: it fetches the tags, fast-forwards main to the release (or, for an older release, moves main back
with `git reset --keep`), and refuses when that could lose anything: changes not committed, commits that are not
on GitHub, or a branch other than main. Then it rewrites the installed skills and rebuilds the menu bar icon, and
the board starts again on the new code by itself (state.restart_on_new_code).

board.json "updates": "notify" (the default) shows a new release on the board and in the menu bar, "auto" also
installs it while the board is idle, "off" never asks GitHub.
"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import paths  # noqa: E402

REPOSITORY = "astritzeqiri/tickets-board"
LATEST = "https://api.github.com/repos/%s/releases/latest" % REPOSITORY
CHECK_EVERY = 24 * 3600     # seconds between checks with GitHub
RETRY_AFTER = 3600          # after a failed check
MODES = ("notify", "auto", "off")
VERSION_LINE = re.compile(r'^VERSION = "([^"]*)"', re.M)


def parse(text):
    """(major, minor, patch) from 1.2.3 or v1.2.3, or None."""
    found = re.match(r"^v?(\d+)\.(\d+)\.(\d+)$", (text or "").strip())
    return tuple(int(part) for part in found.groups()) if found else None


def newer(candidate, installed):
    a, b = parse(candidate), parse(installed)
    return bool(a and b and a > b)


def version_on_disk(repo=paths.REPO):
    """The version in tickets/version.py as it is on disk now, not as this process imported it: after an update they differ."""
    try:
        with open(os.path.join(repo, "tickets", "version.py"), encoding="utf-8") as handle:
            found = VERSION_LINE.search(handle.read())
        return found.group(1) if found else "unknown"
    except OSError:
        return "unknown"


def git(repo, *args):
    return subprocess.run(["git", "-C", repo] + list(args), capture_output=True, text=True)


def describe(repo=paths.REPO):
    """v0.3.0 on a release, v0.3.0-4-gabc1234 four commits after it, with -dirty for changes not committed. None outside git."""
    done = git(repo, "describe", "--tags", "--dirty", "--always", "--match", "v[0-9]*")
    return done.stdout.strip() if done.returncode == 0 else None


def mode():
    try:
        with open(os.path.join(paths.HOME, "board.json"), encoding="utf-8") as handle:
            given = json.load(handle).get("updates")
    except (OSError, ValueError, AttributeError):
        given = None
    return given if given in MODES else "notify"


# ---- The newest release, as GitHub says ----

def cache_file():
    return os.path.join(paths.CACHE, "update.json")


def read_cache():
    try:
        with open(cache_file(), encoding="utf-8") as handle:
            cached = json.load(handle)
        return cached if isinstance(cached, dict) else {}
    except (OSError, ValueError):
        return {}


def write_cache(cached):
    os.makedirs(paths.CACHE, exist_ok=True)
    tmp = cache_file() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(cached, handle, indent=1)
    os.replace(tmp, cache_file())


def fetch_latest(url=LATEST):
    request = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "tickets-board-updater",
                                                   "X-GitHub-Api-Version": "2022-11-28"})
    with urllib.request.urlopen(request, timeout=15) as response:
        release = json.load(response)
    tag = release.get("tag_name")
    if not parse(tag):
        raise ValueError("the newest release's tag %r is not vX.Y.Z" % tag)
    return {"tag": tag, "url": release.get("html_url"), "published": release.get("published_at"),
            "notes": (release.get("body") or "")[:4000]}


def latest(force=False, now=None, fetch=fetch_latest):
    """The newest release, from the cache while it is fresh, else from GitHub. A failed check keeps the release seen before."""
    now = time.time() if now is None else now
    cached = read_cache()
    fresh = "checked_at" in cached and now - cached["checked_at"] < (RETRY_AFTER if cached.get("error") else CHECK_EVERY)
    if fresh and not force:
        return cached
    try:
        cached = {"checked_at": now, "latest": fetch(), "error": None}
    except Exception as error:
        reason = getattr(error, "reason", None) or error
        if getattr(error, "code", None) == 404:
            reason = "no release is published yet"
        cached = {"checked_at": now, "latest": cached.get("latest"), "error": str(reason)}
    write_cache(cached)
    return cached


# ---- Whether this clone can move ----

def blockers(tag, repo=paths.REPO):
    """Why moving this clone to the tag could lose something or is not possible. Empty when it is safe.
    With no tag (not fetched yet), commits are counted against origin/main alone."""
    top = git(repo, "rev-parse", "--show-toplevel")
    if top.returncode != 0 or os.path.realpath(top.stdout.strip()) != os.path.realpath(repo):
        return ["%s is not a git clone, so it cannot update itself; download the release instead" % repo]
    reasons = []
    branch = git(repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    if branch != "main":
        reasons.append("it is on %s, not main" % ("no branch" if branch == "HEAD" else branch))
    if git(repo, "status", "--porcelain", "--untracked-files=no").stdout.strip():
        reasons.append("it has changes that are not committed")
    have_origin = git(repo, "rev-parse", "-q", "--verify", "refs/remotes/origin/main").returncode == 0
    keep = ["refs/remotes/origin/main"] if have_origin else []
    local = git(repo, "rev-list", "--count", "HEAD", "--not", *(["refs/tags/" + tag] if tag else []) + keep)
    count = int(local.stdout.strip() or 0) if local.returncode == 0 and (tag or keep) else 0
    if count:
        reasons.append("main has %d commit%s that %s not on GitHub" % (count, "" if count == 1 else "s", "is" if count == 1 else "are"))
    return reasons


def status(force=False, repo=paths.REPO, fetch=fetch_latest):
    """What the board and `tickets update` show. With updates off, GitHub is asked only when forced."""
    installed = version_on_disk(repo)
    how = mode()
    info = latest(force=force, fetch=fetch) if (force or how != "off") else read_cache()
    release = info.get("latest") or {}
    available = newer(release.get("tag"), installed)
    answer = {"version": installed, "describe": describe(repo), "mode": how, "available": available,
              "latest": release.get("tag"), "url": release.get("url"), "published": release.get("published"),
              "notes": release.get("notes") if available else None,
              "checked_at": info.get("checked_at"), "error": info.get("error")}
    if available:
        fetched = git(repo, "rev-parse", "-q", "--verify", "refs/tags/" + release["tag"]).returncode == 0
        answer["blocked"] = blockers(release["tag"] if fetched else None, repo)
    return answer


# ---- Moving it ----

def apply(target=None, repo=paths.REPO, fetch=fetch_latest, after=True):
    """Move this clone to a release. Returns what changed, or {"error": why} with nothing changed."""
    got = git(repo, "fetch", "--quiet", "--tags", "origin")
    if got.returncode != 0:
        return {"error": "could not fetch from GitHub: %s" % (got.stderr.strip() or "git fetch failed")}
    if target:
        tag = target if target.startswith("v") else "v" + target
    else:
        info = latest(force=True, fetch=fetch)
        if info.get("error") and not info.get("latest"):
            return {"error": "could not ask GitHub for the newest release: %s" % info["error"]}
        tag = (info.get("latest") or {}).get("tag")
    if not parse(tag):
        return {"error": "%s is not a release; releases are tagged vX.Y.Z" % tag}
    if git(repo, "rev-parse", "-q", "--verify", "refs/tags/%s^{commit}" % tag).returncode != 0:
        return {"error": "there is no release %s" % tag}
    reasons = blockers(tag, repo)
    if reasons:
        return {"error": "not updated, because %s" % "; ".join(reasons)}
    before, was = git(repo, "rev-parse", "HEAD").stdout.strip(), version_on_disk(repo)
    forward = git(repo, "merge-base", "--is-ancestor", "HEAD", tag).returncode == 0
    moved = git(repo, "merge", "--ff-only", "--quiet", tag) if forward else git(repo, "reset", "--keep", "--quiet", tag)
    if moved.returncode != 0:
        return {"error": "git could not move to %s: %s" % (tag, (moved.stderr or moved.stdout).strip())}
    answer = {"updated": git(repo, "rev-parse", "HEAD").stdout.strip() != before, "from": was, "to": version_on_disk(repo), "tag": tag}
    if answer["updated"] and after:
        answer.update(finish(repo))
    return answer


def finish(repo):
    """After the code moved: the installed skills are copies, so they are written again, and the menu bar icon is rebuilt."""
    notes = {}
    done = subprocess.run([sys.executable, os.path.join(repo, "install.py"), "--refresh"], capture_output=True, text=True)
    notes["skills"] = (done.stdout or done.stderr).strip()
    if sys.platform == "darwin":
        try:
            # A fresh process: this one may hold the old autostart module.
            done = subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, %r); import autostart; print(autostart.refresh_menu() or '')"
                                   % os.path.join(repo, "tickets")], capture_output=True, text=True, timeout=300)
            if done.stdout.strip():
                notes["menu_bar_icon"] = done.stdout.strip()
        except Exception as error:
            notes["menu_bar_icon"] = "not rebuilt: %s" % error
    return notes


# ---- In the board ----

LOOKED = [0.0]
LOOK_EVERY = 600            # seconds between looks from the board's loop
TRIED = {}                  # release -> when the board last tried to install it by itself
TRY_AGAIN = 6 * 3600        # after an automatic update that failed


def tick(idle=lambda: False, now=None, fetch=fetch_latest):
    """Called from the board's loop: keeps the daily check going, so the page and the menu bar know of a new release.
    In auto mode it also installs that release, while idle() says nothing runs."""
    now = time.time() if now is None else now
    if now - LOOKED[0] < LOOK_EVERY or mode() == "off":
        return None
    LOOKED[0] = now
    latest(now=now, fetch=fetch)
    if mode() != "auto":
        return None
    found = status(fetch=fetch)
    if not found["available"] or found.get("blocked"):
        return None
    if now - TRIED.get(found["latest"], 0) < TRY_AGAIN or not idle():
        return None
    TRIED[found["latest"]] = now
    return apply(found["latest"], fetch=fetch)


def notice(repo=paths.REPO):
    """For /api/ping, asked every few seconds by the page and the menu bar: the version, and the newest release when
    it is newer. Reads the cache and one file; no git, no network."""
    installed = version_on_disk(repo)
    release = (read_cache().get("latest") or {}) if mode() != "off" else {}
    if not newer(release.get("tag"), installed):
        return {"version": installed}
    return {"version": installed, "latest": release["tag"], "url": release.get("url")}


def main():
    args = sys.argv[1:]
    if args[:1] == ["apply"]:
        target = args[args.index("--to") + 1] if "--to" in args and args.index("--to") + 1 < len(args) else None
        answer = apply(target)
    elif args[:1] in (["status"], []):
        answer = status(force="--check" in args)
    else:
        sys.stderr.write(__doc__)
        return 2
    print(json.dumps(answer, indent=1))
    return 1 if answer.get("error") else 0


if __name__ == "__main__":
    sys.exit(main())
