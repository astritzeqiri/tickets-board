#!/usr/bin/env python3
"""Git facts for the /tickets morning check, as one JSON document.

Usage: gather.py [--project NAME] [--no-fetch] [TICKET ...]
       gather.py --which [--project NAME]
       gather.py --add NAME --root PATH [--prefixes A,B] [--azure PROJECT/REPO ...]
                 [--github OWNER ...] [--jira SITE] [--replace]

Works on one project from the projects file (~/.config/tickets-board/projects.json): the one named with --project,
else the one whose root holds the current folder, else the only one there is. --which
prints that project's settings and does nothing else. In a folder that belongs to no
project but holds git repositories, it prints `"project": null` with a `setup` block of
guesses instead, and --add saves the answers as a new project.

Looks at every git repository directly under the project's root, fetches it, and reports
where each ticket stands there. A ticket is reported when it was passed as an argument, or when
this machine has a local branch or an active plan file for it. Remote branches alone
are not enough: those are mostly other people's work.

Stage detection is stage.py's, which the optional chat-title hook also uses, so the two can never disagree.
"""
import glob
import hashlib
import json
import os
import re
import subprocess
import sys
import time

# Stages where the work is on the main branch, deployed or not.
LANDED = ("merged", "staging", "production")
MERGED_FOR_DAYS = 7
# Unasked-for leftovers older than this are counted, not listed.
STALE_AFTER_DAYS = 30

# A repository nothing moved in is still read again after this long: its rows count days ("3 days ago").
KEPT_FOR = 60 * 60

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import paths  # noqa: E402
import stage as hook  # noqa: E402


def load_projects():
    try:
        with open(hook.PROJECTS_FILE, encoding="utf-8") as handle:
            raw = json.load(handle).get("projects", {})
    except (OSError, ValueError):
        return {}
    projects = {}
    for name, project in raw.items():
        root = project.get("root")
        if not root:
            continue
        project = dict(project, name=name, root=os.path.realpath(os.path.expanduser(root)))
        projects[name] = project
    return projects


def pick_project(projects, wanted, cwd):
    """Returns (project, why_not). The folder decides unless a name was given."""
    if wanted:
        for name, project in projects.items():
            if name.lower() == wanted.lower():
                return project, None
        return None, "no project named '%s'" % wanted
    here = os.path.realpath(cwd)
    inside = [p for p in projects.values()
              if here == p["root"] or here.startswith(p["root"] + os.sep)]
    if inside:
        # The deepest root wins when one project's folder sits inside another's.
        return max(inside, key=lambda p: len(p["root"])), None
    if guess_setup(cwd) is not None:
        # Repositories nobody has listed yet: a new project, not a reason to fall back.
        return None, "this folder is in no project and looks like a new one"
    if len(projects) == 1:
        return next(iter(projects.values())), None
    if not projects:
        return None, "no projects in %s" % hook.PROJECTS_FILE
    return None, "this folder is in no project's root"


def repos_under(folder):
    found = []
    for path in sorted(glob.glob(os.path.join(folder, "*"))):
        if os.path.exists(os.path.join(path, ".git")):
            found.append(path)
    return found


AZURE_URL = re.compile(r"dev\.azure\.com[:/](?:v3/)?[^/]+/([^/]+)/(?:_git/)?([^/]+?)(?:\.git)?$")
GITHUB_URL = re.compile(r"github\.com[:/]([^/]+)/([^/]+?)(?:\.git)?$")
ANY_TICKET = re.compile(r"(?<![A-Za-z0-9])([A-Za-z]{2,10})-\d+(?![A-Za-z0-9])")
NOT_PREFIXES = {"UTF", "ISO", "SHA", "PR", "RFC", "CVE", "HTTP", "TLS", "V", "ES", "NET"}


def describe_root(root, repos):
    """What the repositories under a candidate root say about themselves."""
    azure, github, counts = [], [], {}
    for repo in repos:
        url = hook.git(repo, "remote", "get-url", "origin")
        match = AZURE_URL.search(url)
        if match:
            entry = {"project": match.group(1), "repository": match.group(2)}
            if entry not in azure:
                azure.append(entry)
        match = GITHUB_URL.search(url)
        if match and match.group(1) not in github:
            github.append(match.group(1))
        names = hook.git(repo, "for-each-ref", "--format=%(refname:short)", "refs/heads")
        subjects = hook.git(repo, "log", "-300", "--format=%s")
        for prefix in ANY_TICKET.findall(names + "\n" + subjects):
            prefix = prefix.upper()
            if prefix not in NOT_PREFIXES:
                counts[prefix] = counts.get(prefix, 0) + 1
    prefixes = [p for p, n in sorted(counts.items(), key=lambda item: -item[1]) if n >= 3][:5]
    return {"root": root, "repositories": [os.path.basename(repo) for repo in repos],
            "ticket_prefixes": prefixes, "azure_devops": azure, "github_owners": github}


def guess_setup(cwd):
    """Candidate roots for a new project here, best first, or None when there is no repo."""
    here = os.path.realpath(cwd)
    home = os.path.realpath(os.path.expanduser("~"))
    top = hook.git(here, "rev-parse", "--show-toplevel")
    candidates = []
    if top:
        top = os.path.realpath(top)
        parent = os.path.dirname(top)
        siblings = repos_under(parent)
        if len(siblings) > 1 and parent != home:
            candidates.append(describe_root(parent, siblings))
        candidates.append(describe_root(top, [top]))
    else:
        children = repos_under(here)
        if children and here != home:
            candidates.append(describe_root(here, children))
    if not candidates:
        return None
    return {"suggested_name": re.sub(r"[^a-z0-9]+", "-", os.path.basename(candidates[0]["root"]).lower()).strip("-"),
            "candidates": candidates}


def add_project(args):
    def values(flag):
        found = []
        while flag in args:
            at = args.index(flag)
            if at + 1 < len(args):
                found.append(args[at + 1])
            del args[at:at + 2]
        return found

    names = values("--add")
    roots = values("--root")
    prefixes = [p.strip().upper() for chunk in values("--prefixes") for p in chunk.split(",") if p.strip()]
    azure = []
    for pair in values("--azure"):
        project, _, repository = pair.partition("/")
        if project and repository:
            azure.append({"project": project, "repository": repository})
    github = values("--github")
    jira = values("--jira")
    replace = "--replace" in args

    def fail(reason):
        json.dump({"saved": False, "reason": reason}, sys.stdout, ensure_ascii=False, indent=1)
        print()

    if not names or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", names[0]):
        return fail("the name must be lower-case letters, digits and dashes")
    if not roots:
        return fail("--root is required")
    root = os.path.realpath(os.path.expanduser(roots[0]))
    if not os.path.isdir(root):
        return fail("%s is not a folder" % root)
    site = None
    if jira:
        site = re.sub(r"^https?://", "", jira[0].strip().lower()).split("/")[0]
        if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+", site):
            return fail("--jira takes the Jira site, such as acme.atlassian.net")
    bad = [p for p in prefixes if not re.fullmatch(r"[A-Z][A-Z0-9]*", p)]
    if bad:
        return fail("not a ticket prefix: %s" % ", ".join(bad))

    try:
        with open(hook.PROJECTS_FILE, encoding="utf-8") as handle:
            document = json.load(handle)
    except OSError:
        document = {}
    except ValueError:
        return fail("%s is not valid JSON; fix it by hand first" % hook.PROJECTS_FILE)
    projects = document.setdefault("projects", {})
    if names[0] in projects and not replace:
        return fail("a project named '%s' exists; pass --replace to overwrite it" % names[0])
    for other, existing in projects.items():
        taken = os.path.realpath(os.path.expanduser(existing.get("root", "")))
        if other != names[0] and taken == root:
            return fail("'%s' already uses that folder" % other)

    home = os.path.realpath(os.path.expanduser("~"))
    shown = "~" + root[len(home):] if root.startswith(home + os.sep) else root
    # Replacing keeps what this command does not set: the tracker, deploy branches and the project's own settings.
    kept = projects.get(names[0]) if replace and isinstance(projects.get(names[0]), dict) else {}
    projects[names[0]] = dict(kept, root=shown, ticket_prefixes=prefixes, azure_devops=azure, github_owners=github)
    if site:
        # Jira's project keys are the ticket prefixes; the site is where they are read.
        projects[names[0]].update(tracker="jira", jira=dict(kept.get("jira") or {}, site=site))
    os.makedirs(os.path.dirname(hook.PROJECTS_FILE), exist_ok=True)
    with open(hook.PROJECTS_FILE, "w", encoding="utf-8") as handle:
        json.dump(document, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    json.dump({"saved": True, "name": names[0], "project": projects[names[0]]},
              sys.stdout, ensure_ascii=False, indent=1)
    print()


def repositories(project):
    # A project can be one repository, or a folder holding several.
    if os.path.exists(os.path.join(project["root"], ".git")):
        return [project["root"]]
    found = []
    for path in sorted(glob.glob(os.path.join(project["root"], "*"))):
        if os.path.exists(os.path.join(path, ".git")):
            found.append(path)
    return found


def own_ticket(project, ticket):
    prefixes = [prefix.upper() for prefix in project.get("ticket_prefixes", [])]
    return not prefixes or ticket.split("-")[0] in prefixes


def fetch(repo):
    try:
        subprocess.run(
            ["git", "-C", repo, "fetch", "--quiet", "--prune", "origin"],
            capture_output=True, timeout=25,
            env=dict(os.environ, GIT_TERMINAL_PROMPT="0"),
        )
        return True
    except Exception:
        return False


def families(paths):
    """Repositories with their worktrees, as [(main checkout, [every checkout])]. A worktree shares its
    repository's branches, so git is read once per family; plan files and uncommitted work are per checkout."""
    groups = {}
    for path in paths:
        shared = hook.git(path, "rev-parse", "--path-format=absolute", "--git-common-dir")
        groups.setdefault(os.path.realpath(shared) if shared else os.path.realpath(path), []).append(path)
    found = []
    for members in groups.values():
        main = next((path for path in members if os.path.isdir(os.path.join(path, ".git"))), members[0])
        found.append((main, members))
    return sorted(found)


def plan_files(members):
    return [path for member in members
            for path in sorted(glob.glob(os.path.join(member, ".ai-assisted-engineering", "plans", "active", "*")))]


def tickets_here(repo, members=None):
    """Tickets this machine has a local branch or an active plan file for."""
    names = hook.git(repo, "for-each-ref", "--format=%(refname:short)", "refs/heads").splitlines()
    names += [os.path.basename(path) for path in plan_files(members or [repo])]
    found = set()
    for name in names:
        ticket = hook.find_ticket(name)
        if ticket:
            found.add(ticket)
    return found


def branches_of(repo, namespace, ticket):
    """The ticket's branches in a namespace, newest commit first."""
    pattern = re.compile(r"(^|[^A-Za-z0-9])%s([^0-9]|$)" % re.escape(ticket), re.IGNORECASE)
    rows = hook.git(
        repo, "for-each-ref", "--sort=-committerdate",
        "--format=%(refname:short)\t%(objectname:short)\t%(committerdate:short)\t%(subject)\t%(committerdate:unix)\t%(authorname)",
        namespace,
    )
    found = []
    for row in rows.splitlines():
        parts = row.split("\t")
        if len(parts) == 6 and pattern.search(parts[0]):
            found.append({"name": parts[0], "tip": parts[1], "date": parts[2], "subject": parts[3],
                          "days": int((time.time() - int(parts[4])) // 86400),
                          "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(int(parts[4]))), "by": parts[5]})
    return found


def branch_of(repo, namespace, ticket):
    found = branches_of(repo, namespace, ticket)
    return found[0] if found else None


def facts(repo, ticket, main, members=None):
    members = members or [repo]
    plans = [path for path in plan_files(members) if ticket.lower() in os.path.basename(path).lower()]
    stage = hook.detect_stage(repo, ticket)
    if stage == "none" and plans:
        stage = "plan"         # a plan written in one of the repository's worktrees
    if stage == "none":
        return None
    row = {"ticket": ticket, "repo": os.path.basename(repo), "stage": stage,
           "icon": hook.ICONS[stage]}

    locals_ = branches_of(repo, "refs/heads", ticket)
    remotes = {one["name"][len("origin/"):]: one for one in branches_of(repo, "refs/remotes/origin", ticket)}
    # The ticket's branch is the newest local one that is on origin; a local-only side branch
    # (a test or a spike) is that only when there is no other.
    local = next((one for one in locals_ if one["name"] in remotes), locals_[0] if locals_ else None)
    remote = remotes.get(local["name"]) if local else next(iter(remotes.values()), None)
    if local:
        row["branch"] = local["name"]
        row["last_commit"] = "%s %s" % (local["date"], local["subject"])
        row["last_commit_days_ago"] = local["days"]
        row["last_commit_at"], row["last_commit_by"] = local["at"], local["by"]
        if main:
            ahead = hook.git(repo, "rev-list", "--count", "%s..%s" % (main, local["name"]))
            behind = hook.git(repo, "rev-list", "--count", "%s..%s" % (local["name"], main))
            row["ahead_of_main"] = int(ahead or 0)
            row["behind_main"] = int(behind or 0)
        if remote is None:
            row["pushed"] = False
        else:
            # Pushed means nothing local is missing from origin; a branch behind origin is pushed too.
            unpushed = hook.git(repo, "rev-list", "--count", "%s..%s" % (remote["name"], local["name"]))
            row["pushed"] = (unpushed or "0") == "0"
            if not row["pushed"]:
                row["note"] = "%s local commit%s not on %s" % (unpushed, "" if unpushed == "1" else "s", remote["name"])
        # Uncommitted work is in whichever checkout has the branch out.
        here = next((member for member in members if hook.git(member, "rev-parse", "--abbrev-ref", "HEAD") == local["name"]), None)
        if here:
            dirty = hook.git(here, "status", "--porcelain", "--untracked-files=no")
            row["uncommitted_files"] = len(dirty.splitlines()) if dirty else 0
    elif remote:
        row["branch"] = remote["name"]
        row["last_commit"] = "%s %s" % (remote["date"], remote["subject"])
        row["last_commit_days_ago"] = remote["days"]
        row["last_commit_at"], row["last_commit_by"] = remote["at"], remote["by"]
        row["pushed"] = True

    if stage in LANDED and main:
        stamp, sha, text = hook.history_index(repo, main).get(ticket.upper(), (0, "", ""))
        if stamp:
            row["merged"] = "%s %s" % (time.strftime("%Y-%m-%d", time.localtime(stamp)), text)
            row["merged_days_ago"] = int((time.time() - stamp) // 86400)
            row["merge_commit"] = sha[:10]
        # Where it went out: the first tag of that environment to hold the merge, or the deploy branch.
        if stage in ("staging", "production"):
            by_branch = hook.deploy_branches(repo)
            if by_branch:
                row["deploy_branch"] = by_branch[stage]
            elif sha:
                tags = hook.git(repo, "tag", "--contains", sha, "--sort=creatordate", "--list", *dict(hook.DEPLOY_TAGS)[stage])
                if tags.strip():
                    row["deploy_tag"] = tags.split()[0]

    for path in plans[:1]:
        row["plan_file"] = os.path.relpath(path, repo)
        row["plan_days_old"] = int((time.time() - os.path.getmtime(path)) // 86400)
    return row


def repo_print(repo, members, main):
    """A print of everything a repository's rows rest on: every ref (branches, origin's, tags), each checkout's
    branch and uncommitted files, the active plans, how it deploys, the code that reads it, and the hour."""
    seen = [hook.git(repo, "for-each-ref", "--format=%(objectname) %(refname)"), main,
            json.dumps(hook.deploy_branches(repo), sort_keys=True)]
    for member in members:
        seen.append(hook.git(member, "rev-parse", "--abbrev-ref", "HEAD"))
        seen.append(hook.git(member, "status", "--porcelain", "--untracked-files=no"))
    for path in plan_files(members) + [os.path.realpath(__file__), os.path.realpath(hook.__file__)]:
        try:
            seen.append("%s %d" % (path, os.stat(path).st_mtime_ns))
        except OSError:
            seen.append(path)
    seen.append(str(int(time.time() // KEPT_FOR)))
    return hashlib.sha1("\n".join(seen).encode("utf-8", "replace")).hexdigest()


def kept_file(project):
    return os.path.join(paths.CACHE, "git-%s.json" % project)


def load_kept(project):
    """Each repository's rows as the last run read them, with the print they were read under."""
    try:
        with open(kept_file(project), encoding="utf-8") as handle:
            found = json.load(handle)
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def save_kept(project, kept):
    try:
        os.makedirs(paths.CACHE, exist_ok=True)
        path = kept_file(project)
        with open("%s.%d" % (path, os.getpid()), "w", encoding="utf-8") as handle:
            json.dump(kept, handle)
        os.replace(handle.name, path)
    except OSError:
        pass        # the next run reads the repositories again


def read_repo(repo, members, tickets, kept):
    """One repository's row for each ticket: {ticket: row, or None when it has nothing there}, and what to keep.
    While the repository's print is the same as at the last run, the rows read then stand, and only a ticket
    that was not asked about then is read."""
    main = hook.default_branch(repo)
    mark = repo_print(repo, members, main)
    was = kept.get(repo) if isinstance(kept.get(repo), dict) else {}
    rows = dict(was.get("rows") or {}) if was.get("print") == mark else {}
    for ticket in tickets:
        if ticket not in rows:
            rows[ticket] = facts(repo, ticket, main, members)
    return {ticket: rows[ticket] for ticket in tickets}, {"print": mark, "rows": rows}


def main():
    args = sys.argv[1:]
    if "--add" in args:
        add_project(args)
        return
    do_fetch = "--no-fetch" not in args
    wanted = None
    if "--project" in args:
        at = args.index("--project")
        wanted = args[at + 1] if at + 1 < len(args) else ""
        del args[at:at + 2]

    projects = load_projects()
    project, why_not = pick_project(projects, wanted, os.getcwd())
    if project is None:
        json.dump({"project": None, "reason": why_not, "known_projects": sorted(projects),
                   "setup": guess_setup(os.getcwd())},
                  sys.stdout, ensure_ascii=False, indent=1)
        print()
        return
    if "--which" in args:
        json.dump({"project": project, "known_projects": sorted(projects)},
                  sys.stdout, ensure_ascii=False, indent=1)
        print()
        return

    asked = set()
    for arg in args:
        ticket = hook.find_ticket(arg)
        if ticket and own_ticket(project, ticket):
            asked.add(ticket)

    hook.CACHE = {}
    repos = [(repo, members, {t for t in tickets_here(repo, members) if own_ticket(project, t)})
             for repo, members in families(repositories(project))]
    repos = [(repo, members, local) for repo, members, local in repos if local or asked]

    stale = []
    if do_fetch:
        # Fetched together: one slow remote should not make the whole check wait.
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=8) as pool:
            done = list(pool.map(fetch, [repo for repo, _, _ in repos]))
        stale = [os.path.basename(repo) for (repo, _, _), ok in zip(repos, done) if not ok]

    # Each repository's git answers are kept for this run (from after the fetch), and the repositories are read side by side.
    hook.CACHE = {}

    # A repository where nothing moved since the last run keeps the rows read then (`read_repo`).
    kept = load_kept(project["name"])

    def read(item):
        repo, members, local_tickets = item
        return read_repo(repo, members, sorted(local_tickets | asked), kept)

    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=8) as pool:
        read_rows = list(pool.map(read, repos))
    save_kept(project["name"], {repo: keep for (repo, _, _), (_, keep) in zip(repos, read_rows)})
    found = [(repo, ticket, row) for (repo, _, _), (rows_of_repo, _) in zip(repos, read_rows) for ticket, row in rows_of_repo.items()]

    rows = []
    leftovers = 0
    for repo, ticket, row in found:
        if row is None:
            continue
        if ticket not in asked:
            # Old merged work and abandoned branches or plans are noise in a morning list.
            if row["stage"] in LANDED and row.get("merged_days_ago", 0) > MERGED_FOR_DAYS:
                continue
            age = row.get("last_commit_days_ago", row.get("plan_days_old", 0))
            if row["stage"] not in LANDED and age > STALE_AFTER_DAYS:
                leftovers += 1
                continue
            row["in_linear_list"] = False
        rows.append(row)

    json.dump({"project": project["name"], "tickets": rows, "not_fetched": stale, "old_leftovers_hidden": leftovers}, sys.stdout, ensure_ascii=False, indent=1)
    print()


if __name__ == "__main__":
    main()
