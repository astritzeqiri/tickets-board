#!/usr/bin/env python3
"""The ticket check as plain code: no agent, no model, no tokens.

  tickets watch                     check every project once, now, and save what changed
  tickets watch --project acme      only that project
  tickets watch --dry-run           print what it would save, save nothing
  tickets watch status              which sources this machine can read
  tickets watch on | off            let the board run the check in the background, or stop

It reads the same sources as the agent's check and applies the same rules, written as code:

  git            always, from the repositories on this machine
  GitHub         with the `gh` command, when it is signed in
  Azure DevOps   with `az` (after `az login`), or a token in AZURE_DEVOPS_PAT
  Linear         with a personal API key: LINEAR_API_KEY, or the macOS Keychain item
                 "tickets-board-linear", or the file <settings folder>/linear-key

A source that cannot be read is named in "could not check", and the tickets keep what the
last check knew about it. It only reads: it never changes a ticket or a pull request.

Rules cannot read meaning. They see who commented last, not what the comment asks; and the
"last" and "next" lines are fixed phrases. The agent's Refresh stays for a written check.
"""
import base64
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import paths  # noqa: E402
import stage as git_stage  # noqa: E402

HERE = os.path.dirname(os.path.realpath(__file__))
LANDED = ("merged", "staging", "production")
OPEN_STATES = ("started", "unstarted", "backlog", "triage")
PRIORITY = {"Urgent": 1, "High": 2, "Medium": 3, "Low": 4}
ADOPT_WITHIN = 45 * 60      # an agent's check this fresh is kept as it is, word for word
FAR_BEHIND = 100            # commits behind main before a pull request is called out
QUIET_DAYS = 5
KEYCHAIN = "tickets-board-linear"
AZURE_RESOURCE = "499b84ac-1321-427f-aa17-267ca6975798"  # Azure DevOps, the same for everyone
VOLATILE = ("first_seen", "waiting_since")


class Unreadable(Exception):
    """A source that could not be read, with a line for the person."""


# ---- small helpers ----

def utc_now():
    return datetime.datetime.now(datetime.timezone.utc)


def parse_time(text):
    if not text:
        return None
    try:
        text = re.sub(r"\.(\d{6})\d+", r".\1", str(text).replace("Z", "+00:00"))
        stamp = datetime.datetime.fromisoformat(text)
    except ValueError:
        return None
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=datetime.timezone.utc)


def working_days_since(text):
    start = parse_time(text)
    if not start:
        return 0
    day, today, count = start.date(), utc_now().date(), 0
    while day < today:
        day += datetime.timedelta(days=1)
        if day.weekday() < 5:
            count += 1
    return count


def days_since(text):
    start = parse_time(text)
    return (utc_now() - start).days if start else 0


def names(people, limit=3):
    people = [one for one in people if one]
    if len(people) > limit:
        return ", ".join(people[:limit]) + " and %d more" % (len(people) - limit)
    return ", ".join(people[:-1]) + (" and " if len(people) > 1 else "") + (people[-1] if people else "")


def call(url, headers=None, body=None, timeout=20):
    request = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None,
                                     headers=dict({"Content-Type": "application/json", "User-Agent": "tickets-board"},
                                                  **(headers or {})))
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        detail = error.read(300).decode("utf-8", "replace").strip().replace("\n", " ")
        raise Unreadable("answered %d %s" % (error.code, detail[:160]))
    except (urllib.error.URLError, OSError, ValueError) as error:
        raise Unreadable("could not be reached (%s)" % getattr(error, "reason", error))


def run(command, timeout=30):
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise Unreadable("%s did not answer (%s)" % (command[0], error.__class__.__name__))
    if done.returncode != 0:
        lines = (done.stderr or done.stdout).strip().splitlines()
        raise Unreadable("%s failed: %s" % (command[0], lines[-1][:160] if lines else "no output"))
    return done.stdout


# ---- Linear ----

def linear_key():
    if os.environ.get("LINEAR_API_KEY"):
        return os.environ["LINEAR_API_KEY"].strip()
    if sys.platform == "darwin":
        done = subprocess.run(["security", "find-generic-password", "-s", KEYCHAIN, "-w"],
                              capture_output=True, text=True, stdin=subprocess.DEVNULL)
        if done.returncode == 0 and done.stdout.strip():
            return done.stdout.strip()
    try:
        with open(os.path.join(paths.HOME, "linear-key")) as handle:
            return handle.read().strip() or None
    except OSError:
        return None


ISSUE_FIELDS = """identifier title url priorityLabel createdAt updatedAt
 state { name type } cycle { id } parent { identifier }
 assignee { isMe displayName }"""
LINEAR_QUERY = """query($after: String) {
 viewer { displayName name }
 issues(first: 25, after: $after, filter: {assignee: {isMe: {eq: true}}, or: [
   {state: {type: {in: ["started", "unstarted", "backlog", "triage"]}}},
   {completedAt: {gte: "%(since)s"}}, {canceledAt: {gte: "%(since)s"}}]}) {
  pageInfo { hasNextPage endCursor }
  nodes { %(fields)s
   children(first: 25) { nodes { %(fields)s } }
   first: comments(first: 6) { nodes { createdAt body user { isMe displayName } } }
   last: comments(last: 6) { nodes { createdAt body user { isMe displayName } } }
   inverseRelations(first: 10) { nodes { type issue { identifier state { type } } } }
   relations(first: 10) { nodes { type relatedIssue { identifier state { type } } } }
  }
 }
}"""


def linear_issue(node, mine=True):
    state = node.get("state") or {}
    comments = {}
    for group in ("first", "last"):
        for one in ((node.get(group) or {}).get("nodes") or []):
            user = one.get("user") or {}
            comments[one.get("createdAt")] = {"at": one.get("createdAt"), "me": bool(user.get("isMe")),
                                              "by": user.get("displayName") or "someone", "text": one.get("body") or ""}
    blocked_by = [{"id": (one.get("issue") or {}).get("identifier"),
                   "done": ((one.get("issue") or {}).get("state") or {}).get("type") in ("completed", "canceled")}
                  for one in ((node.get("inverseRelations") or {}).get("nodes") or []) if one.get("type") == "blocks"]
    blocks = [(one.get("relatedIssue") or {}).get("identifier")
              for one in ((node.get("relations") or {}).get("nodes") or [])
              if one.get("type") == "blocks"
              and ((one.get("relatedIssue") or {}).get("state") or {}).get("type") not in ("completed", "canceled")]
    return {"id": node["identifier"], "title": node.get("title") or node["identifier"], "url": node.get("url"),
            "priority": node.get("priorityLabel") if node.get("priorityLabel") in PRIORITY else None,
            "created": node.get("createdAt"), "updated": node.get("updatedAt"),
            "state_name": state.get("name"), "state_type": state.get("type"),
            "parent": (node.get("parent") or {}).get("identifier"), "cycle": bool(node.get("cycle")),
            "mine": mine, "owner": (node.get("assignee") or {}).get("displayName"),
            "comments": [comments[key] for key in sorted(key for key in comments if key)],
            "blocked_by": blocked_by, "blocks": [one for one in blocks if one]}


def read_linear(prefixes):
    key = linear_key()
    if not key:
        raise Unreadable("no API key on this machine (see `tickets watch status`)")
    since = (utc_now() - datetime.timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
    query = LINEAR_QUERY % {"since": since, "fields": ISSUE_FIELDS}
    issues, me, after = {}, None, None
    for _ in range(20):
        answer = call("https://api.linear.app/graphql", {"Authorization": key},
                      {"query": query, "variables": {"after": after}})
        if answer.get("errors"):
            raise Unreadable("refused the query: %s" % str(answer["errors"][0].get("message"))[:160])
        data = answer.get("data") or {}
        viewer = data.get("viewer") or {}
        me = viewer.get("displayName") or viewer.get("name")
        page = data.get("issues") or {}
        for node in page.get("nodes") or []:
            issues[node["identifier"]] = linear_issue(node)
            for child in ((node.get("children") or {}).get("nodes") or []):
                if not (child.get("assignee") or {}).get("isMe"):
                    child = dict(child, parent={"identifier": node["identifier"]})
                    issues.setdefault(child["identifier"], linear_issue(child, mine=False))
        info = page.get("pageInfo") or {}
        if not info.get("hasNextPage"):
            break
        after = info.get("endCursor")
    wanted = [prefix.upper() for prefix in prefixes or []]
    return {key: one for key, one in issues.items() if not wanted or key.split("-")[0] in wanted}, me


# ---- Azure DevOps ----

AZURE_TOKEN = {"value": None, "until": 0}


def azure_auth():
    pat = os.environ.get("AZURE_DEVOPS_PAT") or os.environ.get("AZURE_DEVOPS_EXT_PAT")
    if pat:
        return {"Authorization": "Basic " + base64.b64encode((":" + pat.strip()).encode()).decode()}
    if AZURE_TOKEN["value"] and AZURE_TOKEN["until"] > time.time():
        return {"Authorization": "Bearer " + AZURE_TOKEN["value"]}
    if not shutil.which("az"):
        raise Unreadable("the `az` command is not installed, and AZURE_DEVOPS_PAT is not set")
    try:
        token = run(["az", "account", "get-access-token", "--resource", AZURE_RESOURCE,
                     "--query", "accessToken", "-o", "tsv"], timeout=40).strip()
    except Unreadable:
        raise Unreadable("not signed in: run `az login`")
    AZURE_TOKEN.update(value=token, until=time.time() + 20 * 60)
    return {"Authorization": "Bearer " + token}


def azure_organization(project, entry):
    if entry.get("organization"):
        return entry["organization"]
    repo = os.path.join(project["root"], entry.get("repository") or "")
    if not os.path.exists(os.path.join(repo, ".git")):
        repo = project["root"]
    remote = git_stage.git(repo, "remote", "get-url", "origin") or ""
    found = re.search(r"dev\.azure\.com[:/](?:v3/)?([^/@]+)/", remote) or re.search(r"//(?:[^@/]+@)?([^./]+)\.visualstudio\.com", remote)
    if not found:
        raise Unreadable('cannot tell the organization of %s: add "organization" to its entry in the projects file'
                         % entry.get("repository"))
    return found.group(1)


VOTES = {10: "approved", 5: "approved", -5: "waiting", -10: "rejected"}


def read_azure(project):
    prs = []
    for entry in project.get("azure_devops") or []:
        auth = azure_auth()
        organization = azure_organization(project, entry)
        base = "https://dev.azure.com/%s" % urllib.parse.quote(organization)
        me = call(base + "/_apis/connectionData?api-version=7.1-preview", auth).get("authenticatedUser", {}).get("id")
        repo = "%s/%s/_apis/git/repositories/%s" % (base, urllib.parse.quote(entry["project"]), urllib.parse.quote(entry["repository"]))
        for status, top in (("active", 50), ("completed", 10)):
            found = call("%s/pullrequests?searchCriteria.creatorId=%s&searchCriteria.status=%s&$top=%d&api-version=7.1"
                         % (repo, me, status, top), auth).get("value") or []
            for one in found:
                number = one["pullRequestId"]
                threads = None
                if status == "active":
                    listed = call("%s/pullRequests/%d/threads?api-version=7.1" % (repo, number), auth).get("value") or []
                    threads = sum(1 for thread in listed if thread.get("status") in ("active", "pending") and not thread.get("isDeleted")
                                  and any(comment.get("commentType") != "system" for comment in thread.get("comments") or []))
                prs.append({
                    "host": "azure", "id": number, "repo": entry["repository"], "title": one.get("title") or "",
                    "branch": (one.get("sourceRefName") or "").replace("refs/heads/", ""),
                    "url": "%s/%s/_git/%s/pullrequest/%d" % (base, urllib.parse.quote(entry["project"]), urllib.parse.quote(entry["repository"]), number),
                    "open": status == "active", "draft": bool(one.get("isDraft")),
                    "conflicts": one.get("mergeStatus") == "conflicts", "checks": None, "open_threads": threads,
                    "reviewers": [{"name": person.get("displayName"), "vote": VOTES.get(person.get("vote"), "none")}
                                  for person in one.get("reviewers") or []],
                    "created": one.get("creationDate"), "closed": one.get("closedDate"),
                })
    return prs


# ---- GitHub ----

def read_github(project, repos):
    prs = []
    if not project.get("github_owners"):
        return prs
    if not shutil.which("gh"):
        raise Unreadable("the `gh` command is not installed")
    here = {os.path.basename(repo) for repo in repos}
    for owner in project["github_owners"]:
        listed = json.loads(run(["gh", "search", "prs", "--author", "@me", "--state", "open", "--owner", owner,
                                 "--limit", "30", "--json", "number,title,repository,url,isDraft,createdAt"]) or "[]")
        for one in listed:
            repo = (one.get("repository") or {}).get("name")
            if repo not in here:
                continue
            more = json.loads(run(["gh", "pr", "view", one["url"], "--json",
                                   "headRefName,reviewDecision,latestReviews,reviewRequests,statusCheckRollup,mergeable"]))
            votes = {"APPROVED": "approved", "CHANGES_REQUESTED": "rejected"}
            reviewers = [{"name": (review.get("author") or {}).get("login"), "vote": votes.get(review.get("state"), "none")}
                         for review in more.get("latestReviews") or []]
            reviewers += [{"name": asked.get("login") or asked.get("name") or asked.get("slug"), "vote": "none"}
                          for asked in more.get("reviewRequests") or []]
            results = [(check.get("conclusion") or check.get("state") or "").upper() for check in more.get("statusCheckRollup") or []]
            prs.append({
                "host": "github", "id": one["number"], "repo": repo, "title": one.get("title") or "",
                "branch": more.get("headRefName") or "", "url": one["url"], "open": True,
                "draft": bool(one.get("isDraft")), "conflicts": more.get("mergeable") == "CONFLICTING",
                "checks": "failing" if any(result in ("FAILURE", "ERROR", "TIMED_OUT") for result in results) else None,
                "open_threads": None, "reviewers": reviewers, "created": one.get("createdAt"), "closed": None,
            })
    return prs


# ---- git ----

def read_git(project, ids):
    out = run([sys.executable, os.path.join(HERE, "gather.py"), "--project", project["name"]] + sorted(ids), timeout=300)
    return json.loads(out)


# ---- the rules ----

def from_before(ticket_id, before):
    """A ticket as the last check knew it, for when Linear cannot be read."""
    return {"id": ticket_id, "title": before.get("title") or ticket_id, "url": before.get("url"),
            "priority": before.get("priority"), "created": before.get("created"), "updated": None,
            "state_name": before.get("linear_status"), "state_type": None, "parent": before.get("parent"),
            "cycle": False, "mine": before.get("mine") is not False, "owner": None, "comments": [],
            "blocked_by": [], "blocks": [], "known": False}


def main_row(rows):
    order = {"review": 0, "building": 1, "plan": 2, "production": 3, "staging": 4, "merged": 5}
    rows = sorted(rows, key=lambda row: order.get(row.get("stage"), 9))
    return rows[0] if rows else None


def judge(issue, rows, prs, prs_known, before, me):
    """One ticket: its stage, whose move it is, and what to say. Returns the ticket and its rank for today."""
    known = issue.get("known", True)
    row = main_row(rows)
    where = row.get("stage") if row else "none"
    pr = next((one for one in prs if one["open"]), None)
    closed_pr = next((one for one in prs if not one["open"]), None)
    done = issue["state_type"] in ("completed", "canceled") if known else (before or {}).get("move") == "done"
    blockers = [one["id"] for one in issue["blocked_by"] if not one["done"]]
    comment = issue["comments"][-1] if issue["comments"] else None
    ticket = {"title": issue["title"], "url": issue["url"], "priority": issue["priority"],
              "linear_status": issue["state_name"], "created": issue["created"]}
    stage = move = None
    last = step = ""
    waiting_on = since = None
    rank = 6

    held = before if before and (not known or not prs_known) else None
    if done:
        # A closed ticket keeps showing how far its work got.
        stage, move = (where if where in LANDED else "done"), "done"
        last = "%s in Linear" % (issue["state_name"] or "Closed") + ({"merged": ", merged", "staging": ", on staging", "production": ", on production"}.get(where, ""))
        if not known:
            last = before.get("last") or last
    elif held and not pr and not (where in LANDED and held.get("stage") != where):
        # A source this ticket rests on could not be read, and git shows nothing decisive: leave it as it was.
        stage, move = held.get("stage") or "not_started", held.get("move") or "not_started"
        last, step = held.get("last") or "", held.get("next") or ""
        waiting_on, since = held.get("waiting_on"), held.get("waiting_since")
        rank = 4 if move == "mine" else 6
    elif pr:
        stage = "review"
        people = pr["reviewers"]
        against = [one["name"] for one in people if one["vote"] in ("rejected", "waiting")]
        approved = [one["name"] for one in people if one["vote"] == "approved"]
        pending = [one["name"] for one in people if one["vote"] == "none"]
        label = "PR %s" % pr["id"]
        if pr["draft"]:
            move, last, step, rank = "mine", "%s is a draft" % label, "Mark it ready for review", 4
        elif against:
            move, last, step, rank = "mine", "%s asked for changes on %s" % (names(against), label), "Address the review", 1
        elif pr["open_threads"]:
            count = pr["open_threads"]
            move, last, rank = "mine", "%s has %d unresolved comment%s" % (label, count, "" if count == 1 else "s"), 1
            step = "Answer the review comments"
        elif pr["checks"] == "failing":
            move, last, step, rank = "mine", "Checks fail on %s" % label, "Fix the failing checks", 1
        elif pr["conflicts"]:
            move, last, step, rank = "mine", "%s conflicts with the main branch" % label, "Merge main and fix the conflicts", 1
        elif row and row.get("pushed") is False:
            move, last, step, rank = "mine", "Local commits are not on %s" % label, "Push your commits", 3
        elif not people:
            move, last, step, rank = "mine", "%s has no reviewer" % label, "Add a reviewer", 3
        elif approved and not pending:
            move, last, step, rank = "mine", "%s approved %s" % (names(approved), label), "Merge it", 2
        else:
            move, waiting_on, since = "theirs", names(pending) or "a reviewer", pr["created"]
            last = "%s is waiting for a review" % label
            step = "Wait for %s" % waiting_on
    elif where in LANDED:
        place = {"merged": "merged to the main branch", "staging": "on staging", "production": "on production"}[where]
        stage, move, rank = where, "mine", 5
        last = "The work is %s" % place
        step = "Check it and close the ticket" if where == "production" else "Follow it to production, then close the ticket"
    elif blockers or (issue["state_name"] and "block" in issue["state_name"].lower()):
        stage, move, since = "waiting", "theirs", issue["updated"]
        waiting_on = names(blockers) or "whatever blocks it"
        last = "Blocked by %s" % waiting_on if blockers else "Marked %s in Linear" % issue["state_name"]
        step = "Wait for %s" % waiting_on
    elif where == "review":
        # The branch is pushed and no open pull request was found for it.
        if prs_known:
            stage, move, rank = "building", "mine", 4
            last, step = "The branch is pushed, with no pull request", "Open a pull request"
        else:
            stage, move = "review", "mine"
            last, step = "The branch is pushed; its pull request could not be read", "Look at the pull request"
    elif where == "building":
        stage, move, rank = "building", "mine", 4
        last = "Work on the branch is not pushed" if row.get("pushed") is False else "Work on the branch"
        step = "Finish, push and open a pull request"
    elif where == "plan":
        stage = "plan"
        if comment and comment["me"]:
            move, waiting_on, since = "theirs", "a reply on the ticket", comment["at"]
            last, step = "You commented last; the plan has no branch yet", "Wait for a reply to the plan"
        elif comment:
            move, rank = "mine", 3
            last, step = "%s replied on the ticket" % comment["by"], "Read the reply, then start building"
        else:
            move, rank = "mine", 4
            last, step = "A plan is written, with no branch yet", "Post the plan for review, or start building"
    elif issue["state_type"] == "started":
        stage, move, rank = "building", "mine", 4
        last = "%s in Linear, with no plan or branch on this machine" % issue["state_name"]
        step = "Write a plan, or start the branch"
    else:
        stage, move = "not_started", "not_started"
        last, step = "%s in Linear" % (issue["state_name"] or "Open"), "Not started"

    if comment and not comment["me"] and not done and stage in ("not_started", "building", "waiting") and not pr:
        asks = "?" in comment["text"] or (me and me.lower() in comment["text"].lower())
        if asks:
            move, rank, waiting_on, since = "mine", min(rank, 3), None, None
            last, step = "%s asked on the ticket" % comment["by"], "Answer %s" % comment["by"]
        elif stage != "waiting":
            last = "%s commented on the ticket" % comment["by"]
    if issue["blocks"] and move == "mine":
        rank = 0
    if not issue["mine"]:
        ticket["mine"] = False
        if issue["owner"] and move != "done":
            move, waiting_on = "theirs", issue["owner"]
            since = since or issue["updated"]

    ticket.update(stage=stage, move=move, last=last, next=step)
    if move == "theirs":
        ticket["waiting_on"] = waiting_on or "someone"
        if since:
            ticket["waiting_since"] = since
    if issue["parent"]:
        ticket["parent"] = issue["parent"]
    shown = pr or closed_pr
    if shown:
        ticket["links"] = [{"label": "PR %s" % shown["id"], "url": shown["url"]}]
    elif (before or {}).get("links") and not prs_known:
        ticket["links"] = before["links"]
    if row:
        ticket["repo"] = row["repo"]
        if row.get("branch"):
            ticket["branch"] = row["branch"]
    elif shown:
        ticket["repo"] = shown["repo"]
    elif (before or {}).get("repo"):
        ticket["repo"] = before["repo"]
    if move in ("mine", "not_started"):
        ticket["prompt"] = "Continue %s: %s. %s%s" % (
            issue["id"], issue["title"], (step + ". ") if step and move == "mine" else "",
            ("The pull request is %s." % pr["url"]) if pr else "")
        ticket["prompt"] = ticket["prompt"].strip()
    seen = {"linear_updated_at": issue["updated"], "last_comment_at": comment["at"] if comment else None}
    if shown:
        seen["pr"] = {"id": shown["id"], "open": shown["open"], "open_threads": shown["open_threads"],
                      "votes": sorted("%s:%s" % (one["name"], one["vote"]) for one in shown["reviewers"])}
    elif (before or {}).get("seen", {}).get("pr") and not prs_known:
        seen["pr"] = before["seen"]["pr"]
    ticket["seen"] = {key: value for key, value in seen.items() if value is not None} if known else dict((before or {}).get("seen") or {}, **{key: value for key, value in seen.items() if value is not None})
    return {key: value for key, value in ticket.items() if value is not None}, rank


def fingerprint(issue, rows, prs, prs_known):
    """Everything a ticket's judgement rests on. The same print means nothing about it changed."""
    facts = {
        "issue": [issue.get("known", True), issue["title"], issue["priority"], issue["state_name"], issue["state_type"],
                  issue["parent"], issue["mine"], issue["comments"][-1]["at"] if issue["comments"] else None,
                  sorted((one["id"], one["done"]) for one in issue["blocked_by"]), sorted(issue["blocks"])],
        "git": sorted([row.get("repo"), row.get("stage"), row.get("branch"), row.get("last_commit"), row.get("pushed"),
                       bool(row.get("uncommitted_files")), row.get("merged"), bool(row.get("plan_file"))] for row in rows),
        "prs": sorted([one["host"], one["id"], one["open"], one["draft"], one["conflicts"], one["checks"], one["open_threads"],
                       sorted((person["name"] or "", person["vote"]) for person in one["reviewers"])] for one in prs),
        "prs_known": prs_known,
    }
    return hashlib.sha1(json.dumps(facts, sort_keys=True, default=str).encode()).hexdigest()[:16]


def cross_check(issues, rows_by, prs_by, tickets, loose_rows):
    """Where the sources disagree. Every key stays the same from check to check, since a dismissal is stored against it."""
    found = []

    def add(ticket, kind, text):
        found.append({"key": "%s:%s" % (ticket, kind), "ticket": ticket, "text": text})

    for ticket_id, issue in issues.items():
        if not issue["mine"]:
            continue
        known = issue.get("known", True)
        rows = rows_by.get(ticket_id, [])
        prs = prs_by.get(ticket_id, [])
        pr = next((one for one in prs if one["open"]), None)
        row = main_row(rows)
        status = issue["state_name"] or "open"
        done = known and issue["state_type"] in ("completed", "canceled")
        landed = [one for one in rows if one["stage"] in LANDED]
        unmerged = [one for one in rows if one["stage"] in ("review", "building")]
        if done and pr:
            add(ticket_id, "done-open-pr", "Linear says %s, but PR %s is still open." % (status, pr["id"]))
        elif done and unmerged:
            add(ticket_id, "done-unmerged", "Linear says %s, but %s in %s is not merged." % (status, unmerged[0].get("branch"), unmerged[0]["repo"]))
        if known and not done and landed and not unmerged and not pr:
            add(ticket_id, "merged-not-done", "The work is %s in %s, but Linear still says %s."
                % ({"merged": "merged", "staging": "on staging", "production": "on production"}[landed[0]["stage"]], landed[0]["repo"], status))
        if known and pr and issue["state_type"] in ("unstarted", "backlog", "triage"):
            add(ticket_id, "pr-not-started", "PR %s is open, but Linear still says %s." % (pr["id"], status))
        if (known and issue["state_type"] == "started" and not rows and not prs
                and days_since(issue["updated"]) >= QUIET_DAYS):
            add(ticket_id, "in-progress-nothing", "Linear says %s, but there is no plan, branch or pull request, and nothing moved for %d days."
                % (status, days_since(issue["updated"])))
        for one in rows:
            if one["stage"] in LANDED:
                continue
            if one.get("uncommitted_files"):
                add(ticket_id, "uncommitted", "%s in %s has %d uncommitted file%s." % (one.get("branch"), one["repo"], one["uncommitted_files"], "" if one["uncommitted_files"] == 1 else "s"))
            elif one.get("pushed") is False and (pr or one["stage"] == "review"):
                add(ticket_id, "unpushed", "%s in %s has local commits that are not pushed." % (one.get("branch"), one["repo"]))
        if pr:
            if pr["conflicts"]:
                add(ticket_id, "conflicts", "PR %s conflicts with the main branch." % pr["id"])
            if pr["checks"] == "failing":
                add(ticket_id, "checks-failing", "PR %s has failing checks." % pr["id"])
            if row and row.get("behind_main", 0) >= FAR_BEHIND:
                add(ticket_id, "behind-main", "PR %s is %d commits behind the main branch." % (pr["id"], row["behind_main"]))
            if not pr["reviewers"] and not pr["draft"]:
                add(ticket_id, "no-reviewer", "PR %s has no reviewer." % pr["id"])
            elif (tickets.get(ticket_id, {}).get("move") == "theirs" and working_days_since(pr["created"]) > 2
                  and all(one["vote"] == "none" for one in pr["reviewers"])):
                add(ticket_id, "stale-pr", "PR %s has waited %d working days with no vote." % (pr["id"], working_days_since(pr["created"])))
        if len({one["stage"] for one in rows}) > 1 and len({one["repo"] for one in rows}) > 1:
            add(ticket_id, "two-repos", "It has work in %s at different stages: %s."
                % (names(sorted({one["repo"] for one in rows})), ", ".join("%s is %s" % (one["repo"], one["stage"]) for one in rows)))
        if known and issue["blocked_by"] and all(one["done"] for one in issue["blocked_by"]) and issue["state_name"] and "block" in issue["state_name"].lower():
            add(ticket_id, "unblocked", "%s is done, so this is free to start." % names([one["id"] for one in issue["blocked_by"]]))
    for one in loose_rows:
        if one["stage"] in LANDED:
            continue
        if not one.get("branch"):
            add(one["ticket"], "plan-only", "A plan in %s is for a ticket that is not in your open list." % one["repo"])
        elif one.get("uncommitted_files"):
            add(one["ticket"], "uncommitted", "Branch %s in %s has %d uncommitted file%s, for a ticket that is not in your open list."
                % (one["branch"], one["repo"], one["uncommitted_files"], "" if one["uncommitted_files"] == 1 else "s"))
        elif one.get("pushed") is False:
            add(one["ticket"], "unpushed", "Branch %s in %s is not pushed, for a ticket that is not in your open list." % (one["branch"], one["repo"]))
        else:
            add(one["ticket"], "not-in-linear", "Branch %s in %s is for a ticket that is not in your open list." % (one["branch"], one["repo"]))
    unique = {}
    for one in found:
        unique.setdefault(one["key"], one)
    return list(unique.values())


def focus(tickets, ranks, snoozed):
    reasons = {0: "another ticket is blocked on it", 1: "review feedback is waiting for you", 2: "it is approved and ready to merge",
               3: "it stands still until you act", 4: "it is in your hands", 5: "it only needs closing"}
    today = utc_now().strftime("%Y-%m-%d")
    mine = [ticket_id for ticket_id, ticket in tickets.items()
            if ticket.get("move") == "mine" and ticket.get("mine") is not False and snoozed.get(ticket_id, "") < today]
    mine.sort(key=lambda ticket_id: (ranks.get(ticket_id, 6), PRIORITY.get(tickets[ticket_id].get("priority"), 5), ticket_id))
    return [{"ticket": ticket_id, "text": tickets[ticket_id].get("next") or tickets[ticket_id].get("last") or "",
             "why": reasons.get(ranks.get(ticket_id, 6), "it is next by priority").capitalize() + "."} for ticket_id in mine[:3]]


# ---- one check ----

def load_project(name):
    with open(paths.projects_file()) as handle:
        project = dict(json.load(handle).get("projects", {})[name])
    project["name"] = name
    project["root"] = os.path.expanduser(project["root"])
    return project


def gather(project, old):
    """Read every source. Returns the facts and the lines for the sources that could not be read."""
    problems, sources = [], {}
    before = old.get("tickets") or {}
    issues, me = None, None
    try:
        issues, me = read_linear(project.get("ticket_prefixes"))
        sources["linear"] = "read"
    except Unreadable as error:
        problems.append("Linear: %s. Tickets, statuses and comments are as the last check left them." % error)
        sources["linear"] = str(error)
        issues = {ticket_id: from_before(ticket_id, ticket) for ticket_id, ticket in before.items()}

    try:
        git = read_git(project, issues)
        sources["git"] = "read"
        if git.get("not_fetched"):
            problems.append("git: could not fetch %s; their facts may be stale." % names(git["not_fetched"]))
    except (Unreadable, ValueError) as error:
        # Every stage rests on git. Without it a check would only guess, so it stops and saves nothing.
        raise Unreadable("git could not be read (%s); nothing was saved" % error)

    prs, prs_known = [], True
    repos = [os.path.join(project["root"], name) for name in sorted({row["repo"] for row in git["tickets"]})]
    for label, key, reader in (("Azure DevOps", "azure", lambda: read_azure(project)),
                               ("GitHub", "github", lambda: read_github(project, repos or [project["root"]]))):
        wanted = project.get("azure_devops") if key == "azure" else project.get("github_owners")
        if not wanted:
            sources[key] = "not used by this project"
            continue
        try:
            prs += reader()
            sources[key] = "read"
        except Unreadable as error:
            prs_known = False
            problems.append("%s: %s. Its pull requests are as the last check left them." % (label, error))
            sources[key] = str(error)
    return {"issues": issues, "me": me, "git": git, "prs": prs, "prs_known": prs_known}, problems, sources


def build(project, facts, problems, old):
    """Turn the facts into a run, in the shape `tickets state save` takes."""
    issues, prs_known = facts["issues"], facts["prs_known"]
    before_all = old.get("tickets") or {}
    rows_by, loose = {}, []
    for row in facts["git"].get("tickets") or []:
        if row["ticket"] in issues:
            rows_by.setdefault(row["ticket"], []).append(row)
        elif row.get("in_linear_list") is False:
            loose.append(row)
    prs_by = {}
    for pr in facts["prs"]:
        ticket_id = git_stage.find_ticket(pr["branch"]) or git_stage.find_ticket(pr["title"])
        if ticket_id in issues:
            prs_by.setdefault(ticket_id, []).append(pr)

    saved_at = parse_time(old.get("at"))
    fresh_agent = old.get("by") != "watch" and saved_at and (utc_now() - saved_at).total_seconds() < ADOPT_WITHIN
    stamp = utc_now().strftime("%Y-%m-%dT%H:%M:%SZ")
    today = stamp[:10]
    tickets, ranks, changed = {}, {}, []
    for ticket_id, issue in issues.items():
        before = before_all.get(ticket_id)
        rows, prs = rows_by.get(ticket_id, []), prs_by.get(ticket_id, [])
        if (issue.get("known", True) and issue["state_type"] in ("completed", "canceled") and before is None and not rows and not prs
                and not issue["mine"]):
            continue
        judged, ranks[ticket_id] = judge(issue, rows, prs, prs_known, before, facts["me"])
        print_now = fingerprint(issue, rows, prs, prs_known)
        if before and (before.get("facts") == print_now or (not before.get("facts") and fresh_agent)):
            ticket = dict(before)          # nothing about it changed: keep it, words and all
        else:
            ticket = judged
            for key in VOLATILE:
                if before and before.get(key) and key not in ticket:
                    same_wait = key != "waiting_since" or (before.get("move") == "theirs" and before.get("waiting_on") == ticket.get("waiting_on"))
                    if same_wait:
                        ticket[key] = before[key]
            if before and before.get("facts"):
                ticket["changed_at"] = stamp
                changed.append(ticket_id)
            elif before and before.get("changed_at"):
                ticket["changed_at"] = before["changed_at"]
            elif before is None and old.get("at"):
                ticket["changed_at"] = stamp
                changed.append(ticket_id)
        ticket["facts"] = print_now
        ticket["new"] = (ticket.get("changed_at") or "")[:10] == today
        tickets[ticket_id] = ticket

    snoozed = (old.get("decisions") or {}).get("snoozed") or {}
    keep_focus = fresh_agent and not changed and old.get("focus")
    mismatches = cross_check(issues, rows_by, prs_by, tickets, loose)
    if not prs_known or any(not issue.get("known", True) for issue in issues.values()):
        # A source is missing, so some disagreements cannot be worked out again: keep the ones the last check found.
        found = {one["key"] for one in mismatches}
        mismatches += [one for one in old.get("mismatches") or [] if one.get("key") not in found]
    run = {"by": "watch", "folder": old.get("folder") or project["root"],
           "focus": old["focus"] if keep_focus else focus(tickets, ranks, snoozed),
           "tickets": tickets,
           "mismatches": mismatches,
           "could_not_check": problems}
    hidden = facts["git"].get("old_leftovers_hidden")
    if hidden:
        run["could_not_check"] = problems + ["%d old branch%s or plan%s here, untouched for a month, left out." % (hidden, "" if hidden == 1 else "es", "" if hidden == 1 else "s")]
    return run, changed


def same(run, old):
    def plain(tickets):
        return {key: {name: value for name, value in ticket.items() if name not in VOLATILE} for key, ticket in (tickets or {}).items()}
    return (plain(run["tickets"]) == plain(old.get("tickets")) and run["focus"] == (old.get("focus") or [])
            and run["could_not_check"] == (old.get("could_not_check") or [])
            and [(one["key"], one["text"]) for one in run["mismatches"]] == [(one.get("key"), one.get("text")) for one in old.get("mismatches") or []])


def status_file(project):
    return os.path.join(paths.CACHE, "watch-%s.json" % project)


def last_status(project):
    try:
        with open(status_file(project)) as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return {}


def check(name, store, dry_run=False):
    """Check one project and save it when something changed. `store` is the state module."""
    started = time.time()
    project = load_project(name)
    old = store.load(name)
    facts, problems, sources = gather(project, old)
    run, changed = build(project, facts, problems, old)
    unchanged = same(run, old)
    result = {"project": name, "checked_at": store.now(), "seconds": round(time.time() - started, 1),
              "sources": sources, "tickets": len(run["tickets"]), "changed": changed, "saved": False}
    if dry_run:
        result["run"] = run
        return result
    if not unchanged and store.load(name).get("at") != old.get("at"):
        result["skipped"] = "another check saved while this one ran; the next one picks it up"
    elif not unchanged:
        saved = store.save(name, run)
        result["saved"] = True
        result["changes"] = saved.get("changes", [])
    os.makedirs(paths.CACHE, exist_ok=True)
    with open(status_file(name), "w") as handle:
        json.dump(result, handle, indent=1)
    return result


# ---- what this machine can read ----

def readiness():
    rows = {"git": {"ready": bool(shutil.which("git")), "how": "the repositories on this machine"}}
    signed_in = bool(shutil.which("gh")) and subprocess.run(["gh", "auth", "status"], capture_output=True, stdin=subprocess.DEVNULL).returncode == 0
    rows["github"] = {"ready": signed_in, "how": "the gh command" if signed_in else "install gh and run: gh auth login"}
    try:
        azure_auth()
        rows["azure"] = {"ready": True, "how": "AZURE_DEVOPS_PAT" if os.environ.get("AZURE_DEVOPS_PAT") else "the az command"}
    except Unreadable as error:
        rows["azure"] = {"ready": False, "how": str(error)}
    key = bool(linear_key())
    where = ('save a Linear personal API key in the Keychain: security add-generic-password -a "$USER" -s %s -w' % KEYCHAIN
             if sys.platform == "darwin" else "put a Linear personal API key in %s (readable by you only), or in LINEAR_API_KEY" % os.path.join(paths.HOME, "linear-key"))
    rows["linear"] = {"ready": key, "how": "an API key on this machine" if key else where}
    return rows


def main():
    import state as store
    args = sys.argv[1:]
    if args and args[0] in ("on", "off"):
        store.save_settings({"watch": args[0] == "on"})
        print(json.dumps({"watch": args[0] == "on", "note": "the board picks this up within a minute; no restart needed"}, indent=1))
        return 0
    if args and args[0] == "status":
        config = store.board_config()
        print(json.dumps({"watch": bool(config.get("watch")), "every_minutes": config.get("watch_minutes") or 5,
                          "sources": readiness(),
                          "last": {name: {key: value for key, value in last_status(name).items() if key != "run"} for name in store.projects()}}, indent=1))
        return 0
    wanted = [args[args.index("--project") + 1]] if "--project" in args and args.index("--project") + 1 < len(args) else list(store.projects())
    for name in wanted:
        store.check_name(name)
        result = check(name, store, dry_run="--dry-run" in args)
        print(json.dumps(result, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
