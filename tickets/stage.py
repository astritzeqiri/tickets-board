#!/usr/bin/env python3
"""Where a ticket stands in git: plan, building, review, merged, staging or production.

gather.py uses this for every ticket. The same file is also a Claude Code Stop hook that
keeps a ticket chat's sidebar title in step with the ticket's stage (see
integrations/claude/README.md); nothing else needs that half.

As a hook it runs outside the model at the end of every turn. It works out the stage from git and
the plan folder, and stays silent unless the stage differs from the one it last
reported for this chat. Only then does it ask the chat to rename itself, because a
script cannot set a desktop chat's title.

It never fails a turn: any error ends with exit 0 and no output.
"""
import glob
import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import paths  # noqa: E402

PROJECTS_FILE = paths.projects_file()
# With no project set up yet, anything shaped like ABC-123 counts as a ticket id.
DEFAULT_PREFIXES = ("[A-Z][A-Z0-9]+",)


def ticket_prefixes():
    """Every project's ticket prefixes, from the one file that lists the projects."""
    try:
        with open(PROJECTS_FILE, encoding="utf-8") as handle:
            projects = json.load(handle).get("projects", {})
    except (OSError, ValueError):
        return DEFAULT_PREFIXES
    found = []
    for project in projects.values():
        for prefix in project.get("ticket_prefixes", []):
            if re.fullmatch(r"[A-Za-z][A-Za-z0-9]*", prefix) and prefix.upper() not in found:
                found.append(prefix.upper())
    return tuple(found) or DEFAULT_PREFIXES


TICKET_PREFIXES = ticket_prefixes()
STATE_DIR = os.path.join(paths.CACHE, "chat-title-state")
FETCH_EVERY_SECONDS = 15 * 60
TAIL_BYTES = 400_000

# Deploys are marked by tags: the first tag of an environment that contains a
# ticket's merge commit is the release it went out in. A repo with no such tags
# never gets past "merged".
DEPLOY_TAGS = (
    ("production", ("prd-*",)),
    ("staging", ("stg-*",)),
)


def deploy_branches(repo):
    """A repo that deploys by branch, not by tag: {"staging": "dev", "production": "main"}.

    Listed per repository folder name under a project's "deploy_branches" in the
    projects file. Merging into the staging branch is the deploy there, so such a
    repo has no "merged, not deployed" stage.
    """
    try:
        with open(PROJECTS_FILE, encoding="utf-8") as handle:
            projects = json.load(handle).get("projects", {})
    except (OSError, ValueError):
        return None
    repo = os.path.realpath(repo)
    for project in projects.values():
        root = os.path.realpath(os.path.expanduser(project.get("root", "")))
        rules = project.get("deploy_branches", {}).get(os.path.basename(repo))
        if rules and os.path.dirname(repo) == root and rules.get("staging") and rules.get("production"):
            return rules
    return None


# Bumped when the stages change, so a chat titled under the old ones is looked at again.
STATE_VERSION = 3

ICONS = {
    "production": "🚀",
    "staging": "🧪",
    "merged": "🔀",
    "review": "👀",
    "building": "🚧",
    "plan": "📝",
}
# Icons only a person or the chat itself chooses; the script never replaces a title
# that carries one unless git shows a later stage.
ALL_ICONS = ("📋", "🚧", "📝", "👀", "⏳", "🔀", "🧪", "🚀", "✅")

TICKET_RE = re.compile(r"\b(%s)-(\d+)\b" % "|".join(TICKET_PREFIXES), re.IGNORECASE)


# For one run over many tickets (gather.py): each git answer is kept and each branch's history is
# indexed once, instead of asking git again for every ticket. None, as the chat-title hook runs it, keeps nothing.
CACHE = None
ANY_ID = re.compile(r"(?<![A-Za-z0-9])([A-Za-z][A-Za-z0-9]*-\d+)(?!\d)")


def git(repo, *args, ok=False):
    """The command's output, or "" when it fails. With ok=True, "yes" when it succeeds."""
    if CACHE is not None:
        key = (repo, args, ok)
        if key not in CACHE:
            CACHE[key] = _git(repo, *args, ok=ok)
        return CACHE[key]
    return _git(repo, *args, ok=ok)


def _git(repo, *args, ok=False):
    try:
        out = subprocess.run(
            ["git", "-C", repo, *args],
            capture_output=True, text=True, timeout=5,
        )
    except Exception:
        return ""
    if out.returncode != 0:
        return ""
    return "yes" if ok else out.stdout.strip()


def find_ticket(text):
    match = TICKET_RE.search(text or "")
    if not match:
        return None
    return "%s-%s" % (match.group(1).upper(), match.group(2))


def text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, dict) and part.get("type") == "text":
                parts.append(part.get("text") or "")
        return "\n".join(parts)
    return ""


def first_user_message(transcript):
    """The message that started the chat, which is where its ticket is named."""
    try:
        with open(transcript, encoding="utf-8") as lines:
            for count, line in enumerate(lines):
                if count > 400:
                    return ""
                if '"type":"user"' not in line:
                    continue
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if entry.get("type") != "user" or entry.get("isMeta"):
                    continue
                text = text_of(entry.get("message", {}).get("content"))
                text = re.sub(r"<system-reminder>.*?</system-reminder>", "", text, flags=re.S)
                if text.strip():
                    return text
    except OSError:
        return ""
    return ""


def current_title(transcript):
    """The last title the app wrote to the transcript; it can lag the sidebar."""
    try:
        size = os.path.getsize(transcript)
        with open(transcript, "rb") as handle:
            handle.seek(max(0, size - TAIL_BYTES))
            tail = handle.read().decode("utf-8", "ignore")
    except OSError:
        return ""
    titles = re.findall(r'"type":"custom-title","customTitle":"((?:[^"\\]|\\.)*)"', tail)
    if not titles:
        return ""
    try:
        return json.loads('"%s"' % titles[-1])
    except ValueError:
        return titles[-1]


def default_branch(repo):
    head = git(repo, "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD")
    if head:
        return head
    for name in ("origin/main", "origin/master"):
        if git(repo, "rev-parse", "--verify", "--quiet", name):
            return name
    return ""


def fetch_in_background(repo, state_dir):
    """Keeps origin's refs fresh without making a turn wait on the network."""
    stamp = os.path.join(state_dir, "fetch-" + re.sub(r"[^A-Za-z0-9]", "_", repo))
    try:
        if time.time() - os.path.getmtime(stamp) < FETCH_EVERY_SECONDS:
            return
    except OSError:
        pass
    try:
        with open(stamp, "w"):
            pass
        subprocess.Popen(
            ["git", "-C", repo, "fetch", "--quiet", "--prune", "--tags", "origin"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True,
            env=dict(os.environ, GIT_TERMINAL_PROMPT="0"),
        )
    except Exception:
        return


def branches_for(repo, namespace, ticket):
    pattern = re.compile(r"(^|[^A-Za-z0-9])%s([^0-9]|$)" % re.escape(ticket), re.IGNORECASE)
    refs = git(repo, "for-each-ref", "--format=%(refname:short) %(committerdate:unix)", namespace)
    found = []
    for row in refs.splitlines():
        name, _, stamp = row.rpartition(" ")
        if pattern.search(name) and stamp.isdigit():
            found.append(int(stamp))
    return found


def history_index(repo, ref):
    """Every ticket named in a commit subject on ref, with its newest such commit: {TICKET: (time, sha, subject)}."""
    key = ("index", repo, ref)
    if key not in CACHE:
        found = {}
        try:
            out = subprocess.run(["git", "-C", repo, "log", ref, "--format=%ct %H %s"],
                                 capture_output=True, text=True, timeout=60).stdout
        except Exception:
            out = ""
        for row in out.splitlines():
            stamp, _, rest = row.partition(" ")
            sha, _, text = rest.partition(" ")
            if stamp.isdigit():
                for ticket in ANY_ID.findall(text):
                    found.setdefault(ticket.upper(), (int(stamp), sha, text))
        CACHE[key] = found
    return CACHE[key]


def ticket_commit(repo, ref, ticket):
    """The newest commit on ref whose subject names the ticket: (time, sha), or (0, "")."""
    if CACHE is not None:
        return history_index(repo, ref).get(ticket.upper(), (0, "", ""))[:2]
    # --grep reads the whole message, and a body often names a related ticket,
    # so the subject is checked again here.
    subject = re.compile(r"(^|[^A-Za-z0-9])%s([^0-9]|$)" % re.escape(ticket), re.IGNORECASE)
    rows = git(
        repo, "log", ref, "-20", "-i", "-E", "--format=%ct %H %s",
        "--grep=%s([^0-9]|$)" % ticket,
    )
    for row in rows.splitlines():
        stamp, _, rest = row.partition(" ")
        sha, _, text = rest.partition(" ")
        if stamp.isdigit() and subject.search(text):
            return int(stamp), sha
    return 0, ""


def detect_stage(repo, ticket):
    by_branch = deploy_branches(repo)
    if by_branch:
        main = "origin/" + by_branch["staging"]
    else:
        main = default_branch(repo)
    merged_at, merged_sha = ticket_commit(repo, main, ticket) if main else (0, "")
    landed = "merged"
    if by_branch:
        production = "origin/" + by_branch["production"]
        on_production, _ = ticket_commit(repo, production, ticket)
        if merged_sha and git(repo, "merge-base", "--is-ancestor", merged_sha, production, ok=True):
            landed = "production"
        elif on_production:
            # A squashed release, or a fix made straight on the production branch.
            landed = "production"
            merged_at = max(merged_at, on_production)
        else:
            landed = "staging"

    remote = branches_for(repo, "refs/remotes/origin", ticket)
    local = branches_for(repo, "refs/heads", ticket)

    # A branch tip newer than the ticket's last commit on main is unmerged work.
    if remote and max(remote) > merged_at:
        return "review"
    if local and max(local) > merged_at:
        return "building"
    if merged_at:
        if by_branch:
            return landed
        for stage, patterns in DEPLOY_TAGS:
            if git(repo, "tag", "--contains", merged_sha, "--list", *patterns):
                return stage
        return "merged"

    plans = os.path.join(repo, ".ai-assisted-engineering", "plans", "active", "*")
    for path in glob.glob(plans):
        if ticket.lower() in os.path.basename(path).lower():
            return "plan"
    return "none"


def repos_for(cwd):
    """The chat's own repo, or every repo directly inside a folder that holds several."""
    repo = git(cwd, "rev-parse", "--show-toplevel")
    if repo:
        return [repo]
    found = []
    try:
        names = sorted(os.listdir(cwd))
    except OSError:
        return found
    for name in names:
        path = os.path.join(cwd, name)
        if os.path.exists(os.path.join(path, ".git")):
            found.append(path)
    return found


# What is furthest behind wins: a ticket merged in one repo and in review in another
# is in review, and one on production in one repo and only merged in another is
# merged. A plan file can outlive its ticket, so a merge outranks it.
OPEN_FIRST = ("building", "review", "merged", "staging", "production", "plan")


def stage_across(repos, ticket):
    stages = set()
    for repo in repos:
        stage = detect_stage(repo, ticket)
        if stage != "none" or len(repos) == 1:
            # Only repos the ticket touches are worth a fetch.
            fetch_in_background(repo, STATE_DIR)
        stages.add(stage)
    for stage in OPEN_FIRST:
        if stage in stages:
            return stage
    return "none"


def main():
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return
    if payload.get("stop_hook_active"):
        return
    # Only the desktop app has a sidebar title and the tool that sets it.
    if os.environ.get("CLAUDE_CODE_ENTRYPOINT") != "claude-desktop":
        return
    session = payload.get("session_id") or ""
    transcript = payload.get("transcript_path") or ""
    cwd = payload.get("cwd") or os.getcwd()
    if not session or not transcript:
        return

    os.makedirs(STATE_DIR, exist_ok=True)
    state_path = os.path.join(STATE_DIR, re.sub(r"[^A-Za-z0-9_-]", "_", session) + ".json")
    try:
        with open(state_path, encoding="utf-8") as handle:
            state = json.load(handle)
    except (OSError, ValueError):
        state = {}

    title = current_title(transcript)
    ticket = find_ticket(title) or state.get("ticket")
    if not ticket and "ticket" not in state:
        ticket = find_ticket(first_user_message(transcript))
    if not ticket:
        # Not a ticket chat. Remember that, so the transcript is not searched again.
        if "ticket" not in state:
            with open(state_path, "w", encoding="utf-8") as handle:
                json.dump({"ticket": None}, handle)
        return

    stage = stage_across(repos_for(cwd), ticket)
    previous = state.get("stage") if state.get("version") == STATE_VERSION else None
    well_formed = title.startswith(ALL_ICONS) and ticket in title

    def remember():
        with open(state_path, "w", encoding="utf-8") as handle:
            json.dump({"ticket": ticket, "stage": stage, "version": STATE_VERSION}, handle)

    if stage == "none":
        if well_formed or previous == "none":
            remember()
            return
        remember()
        say(
            "This chat is about %s but its title is not in the standing format. "
            "Rename it to '<icon> %s: <three to six plain words>', with 📋 when nothing "
            "is planned or built yet, or 🚧 when planning has started." % (ticket, ticket)
        )
        return

    icon = ICONS[stage]
    if stage == previous or (previous is None and title.startswith(icon) and ticket in title):
        if stage != previous:
            remember()
        return
    # ⏳ is a person's call. Leave it alone unless git shows the work has moved on.
    if title.startswith("⏳") and previous is None:
        remember()
        return

    remember()
    say(
        "The stage of %s is now %s (%s). Rename this chat to '%s %s: <description>', "
        "keeping the description the title already has, or three to six plain words "
        "if it has none." % (ticket, icon, describe(stage), icon, ticket)
    )


def describe(stage):
    return {
        "production": "its work is deployed to production",
        "staging": "its work is deployed to staging",
        "merged": "its work is on the main branch but not deployed yet",
        "review": "its branch is pushed and waiting for review",
        "building": "there is a local branch with work on it",
        "plan": "a plan is written and waiting for review",
    }[stage]


def say(reason):
    reason += (
        " Use mcp__ccd_session_mgmt__set_session_title with session_id 'self' (load it "
        "with ToolSearch if it is deferred). Do only that, say nothing about it, and "
        "skip it if that tool does not exist in this session."
    )
    json.dump({"decision": "block", "reason": reason}, sys.stdout)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
