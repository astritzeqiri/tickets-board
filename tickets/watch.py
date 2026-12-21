#!/usr/bin/env python3
"""The automatic check: code reads every source and sees what changed. No model reads anything.

  tickets watch                     check every project once, now
  tickets watch --project acme      only that project
  tickets watch --project acme --ticket ABC-1
                                    the same, and ABC-1 is judged again even if it did not change; the answer
                                    carries that ticket's facts, card, mismatches and history
  tickets watch --project acme --ticket ABC-1 --agent
                                    the same, with the agent reading ABC-1's comments and wording it
  tickets watch --dry-run           say what it would do, and do nothing
  tickets watch status              which sources this machine can read
  tickets watch compare             where the agent's last answers and the rules disagree
  tickets watch on | off            let the board run the check every few minutes, or stop

Reading costs nothing: git from the repositories on this machine, GitHub with `gh`, Linear
and Azure DevOps through their MCP servers once connected (`tickets connect`), or with an API
key, `az` or a token, and Jira with an email and API token saved on the board. Each project
reads the tracker its entry names ("tracker": Linear unless it says "jira"). Each ticket gets a print of the facts it rests on.
Slack and Wispr Flow, once connected, are searched for each open ticket's id; what they say is shown with the
ticket and given to the agent. The rules read one thing from it: a question you answered in Slack is answered.

  nothing changed   nothing is saved and no agent runs
  a ticket changed  the rules judge and word it

An agent runs only when asked for: Check with agent for every ticket, Check again with the agent for one. A source that cannot be read
is named, and the check waits for it rather than guess. It only reads: it never changes a
ticket or a pull request.

The rules in `judge()` are what code makes of the facts. They give the agent a first
reading, fill in what needs no judgement, and stand in when the agent leaves a ticket out.
"""
import base64
import concurrent.futures
import datetime
import functools
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import paths  # noqa: E402
import mcp  # noqa: E402
import stage as git_stage  # noqa: E402
import chats as chat_finder  # noqa: E402
import gather as git_gather  # noqa: E402

HERE = os.path.dirname(os.path.realpath(__file__))
LANDED = ("merged", "staging", "production")
OPEN_STATES = ("started", "unstarted", "backlog", "triage")
PRIORITY = {"Urgent": 1, "High": 2, "Medium": 3, "Low": 4}
FAR_BEHIND = 100            # commits behind main before a pull request is called out
QUIET_DAYS = 5
# A ticket you have a chat about is on the board even when Linear assigns it to someone else or nobody,
# while that chat is open and was used in this many days.
CHAT_DAYS = 30
# A ticket assigned to someone else, or to nobody, is on the board while someone's mention of you in it, this many
# days old at most, has no comment of yours after it: they are waiting for your answer.
MENTION_DAYS = 14
CLOSED_DAYS = 3
KEYCHAIN = "tickets-board-linear"
AZURE_RESOURCE = "499b84ac-1321-427f-aa17-267ca6975798"  # Azure DevOps, the same for everyone
VOLATILE = ("first_seen", "waiting_since")
# Why the move is where it is, in one word the board shows as a chip: what the person has to do, or what they wait for.
MINE_REASONS = ("feedback", "checks", "conflicts", "push", "open_pr", "reviewer", "draft", "merge", "answer", "build", "plan", "release", "close")
THEIRS_REASONS = ("review", "replied", "reply", "blocked", "deploy", "subissues", "owner", "other")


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


def call(url, headers=None, body=None, timeout=20, tries=1):
    """`tries`: how many times to ask when the service could not be reached, is busy (429) or failed on its side (5xx).
    A refused sign-in or a wrong address is never asked twice."""
    request = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None,
                                     headers=dict({"Content-Type": "application/json", "User-Agent": "tickets-board"},
                                                  **(headers or {})))
    for left in range(tries - 1, -1, -1):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            if left and (error.code == 429 or error.code >= 500):
                time.sleep(RETRY_PAUSE)
                continue
            detail = error.read(300).decode("utf-8", "replace").strip().replace("\n", " ")
            raise Unreadable("answered %d %s" % (error.code, detail[:160]))
        except ValueError:
            # Azure DevOps answers a refused or expired token with a sign-in page, not an error.
            raise Unreadable("answered with a page instead of data: the sign-in was most likely refused or has expired")
        except (urllib.error.URLError, OSError) as error:
            if left:
                time.sleep(RETRY_PAUSE)
                continue
            raise Unreadable("could not be reached (%s)" % getattr(error, "reason", error))


RETRY_PAUSE = 1     # seconds before a request is asked again


def run(command, timeout=30, env=None):
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL, env=env)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise Unreadable("%s did not answer (%s)" % (command[0], error.__class__.__name__))
    if done.returncode != 0:
        lines = (done.stderr or done.stdout).strip().splitlines()
        raise Unreadable("%s failed: %s" % (command[0], lines[-1][:160] if lines else "no output"))
    return done.stdout


# ---- A project's own sign-in ----
# Every source a project reads with an account can be given a sign-in of that project's own, for when its tickets,
# pull requests or talk are in another workspace, organization or account than the rest. Its own is used before the
# shared one, and Settings for all projects keeps the shared one. Slack and Wispr Flow can also be off for a project.

OWN_NAMES = {"linear": "linear-key", "azure": "azure-pat", "slack": "slack-token", "github": "github-token",
             "jira": "jira-login", "wispr": "wispr"}


def own_name(source, project):
    return "%s:%s" % (OWN_NAMES[source], project)


def known_project(name):
    try:
        load_project(name)
        return True
    except (OSError, ValueError, KeyError, TypeError):
        return False


def own_saved(source, project):
    """Whether a project has a sign-in of its own for this source."""
    if source == "wispr":
        return mcp.connected(own_name("wispr", project))
    saved = mcp.stored(own_name(source, project)) if project else None
    return isinstance(saved, dict) and bool(saved.get("token"))


def own_token(source, project):
    if not project:
        return None
    saved = mcp.stored(own_name(source, project))
    return (saved.get("token") or "").strip() or None if isinstance(saved, dict) else None


def token_shape(token, what):
    token = (token or "").strip()
    if not token or len(token) > 1000 or any(char.isspace() for char in token):
        raise Unreadable("that does not look like %s" % what)
    return token


# ---- Linear ----

LINEAR_KEY_PAGE = "https://linear.app/settings/account/security"


def linear_save_key(project, key):
    """Check a Linear API key, then save it for one project."""
    key = token_shape(key, "a Linear API key")
    try:
        answer = call("https://api.linear.app/graphql", {"Authorization": key}, {"query": "query { viewer { id } }"})
    except Unreadable as error:
        raise Unreadable("Linear did not accept it (%s), so it was not saved" % error)
    if not (answer.get("data") or {}).get("viewer"):
        raise Unreadable("Linear did not accept it, so it was not saved")
    mcp.keep(own_name("linear", project), {"token": key})


def linear_key(project=None):
    """The project's own API key, else LINEAR_API_KEY, else the shared one."""
    own = own_token("linear", project)
    if own:
        return own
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
 assignee { isMe displayName } labels(first: 20) { nodes { name } }"""
NODE_FIELDS = """%(fields)s
   children(first: 25) { nodes { %(fields)s } }
   first: comments(first: 6) { nodes { createdAt body url user { isMe displayName } } }
   last: comments(last: 6) { nodes { createdAt body url user { isMe displayName } } }
   inverseRelations(first: 10) { nodes { type issue { identifier title url state { type name } } } }
   relations(first: 10) { nodes { type relatedIssue { identifier title url state { type name } } } }"""
LINEAR_QUERY = """query($after: String) {
 viewer { displayName name }
 issues(first: 25, after: $after, filter: {assignee: {isMe: {eq: true}}, or: [
   {state: {type: {in: ["started", "unstarted", "backlog", "triage"]}}},
   {completedAt: {gte: "%(since)s"}}, {canceledAt: {gte: "%(since)s"}}]}) {
  pageInfo { hasNextPage endCursor }
  nodes { """ + NODE_FIELDS + """
  }
 }
}"""


MENTION_QUERY = """query($after: String) {
 notifications(first: 50, after: $after, includeArchived: true) {
  pageInfo { hasNextPage endCursor }
  nodes { type createdAt actor { displayName }
   ... on IssueNotification { issue { identifier } comment { createdAt body url } } }
 }
}"""


def keep_mention(found, ticket_id, at, by, text, where, url=None):
    """The latest mention of you per ticket: when, by whom, what it says, where (a comment or the description),
    and the link to the comment itself when the source gives one."""
    if not ticket_id or not at:
        return
    ticket_id = ticket_id.upper()
    if ticket_id not in found or after(at, found[ticket_id]["at"]):
        found[ticket_id] = {"at": at, "by": by or "someone", "text": text or "", "where": where}
        if url:
            found[ticket_id]["url"] = url


def answered(issue, mention):
    """True when you commented on the ticket after the mention."""
    return any(comment["me"] and after(comment["at"], mention["at"]) for comment in issue["comments"])


def linear_mentions(key):
    """{ticket id: the latest mention of you}, from your Linear inbox, read or not, archived or not, in the last MENTION_DAYS days."""
    since = utc_now() - datetime.timedelta(days=MENTION_DAYS)
    found, cursor = {}, None
    for _ in range(6):
        answer = call("https://api.linear.app/graphql", {"Authorization": key},
                      {"query": MENTION_QUERY, "variables": {"after": cursor}})
        if answer.get("errors"):
            raise Unreadable("refused the inbox query: %s" % str(answer["errors"][0].get("message"))[:160])
        page = (answer.get("data") or {}).get("notifications") or {}
        nodes = page.get("nodes") or []
        old = 0
        for node in nodes:
            moment = parse_time(node.get("createdAt"))
            if not moment or moment < since:
                old += 1
                continue
            if "mention" not in (node.get("type") or "").lower() or not node.get("issue"):
                continue
            comment = node.get("comment") or {}
            keep_mention(found, node["issue"].get("identifier"), comment.get("createdAt") or node.get("createdAt"),
                         (node.get("actor") or {}).get("displayName"), comment.get("body"), "comment" if comment else "description",
                         comment.get("url"))
        info = page.get("pageInfo") or {}
        if not info.get("hasNextPage") or (nodes and old == len(nodes)):
            break
        cursor = info.get("endCursor")
    return found


def blocker(ticket_id, done, title=None, status=None, url=None):
    """A ticket this one is blocked by: whether it is closed, and its title, status and link where the tracker gave them."""
    one = {"id": ticket_id, "done": done}
    one.update((key, value) for key, value in (("title", title), ("status", status), ("url", url)) if value)
    return one


def linear_issue(node, mine=True):
    state = node.get("state") or {}
    comments = {}
    for group in ("first", "last"):
        for one in ((node.get(group) or {}).get("nodes") or []):
            user = one.get("user") or {}
            comments[one.get("createdAt")] = {"at": one.get("createdAt"), "me": bool(user.get("isMe")),
                                              "by": user.get("displayName") or "someone", "text": one.get("body") or "",
                                              "url": one.get("url")}
    blocked_by = [blocker((one.get("issue") or {}).get("identifier"),
                          ((one.get("issue") or {}).get("state") or {}).get("type") in ("completed", "canceled"),
                          (one.get("issue") or {}).get("title"), ((one.get("issue") or {}).get("state") or {}).get("name"),
                          (one.get("issue") or {}).get("url"))
                  for one in ((node.get("inverseRelations") or {}).get("nodes") or []) if one.get("type") == "blocks"]
    blocks = [(one.get("relatedIssue") or {}).get("identifier")
              for one in ((node.get("relations") or {}).get("nodes") or [])
              if one.get("type") == "blocks"
              and ((one.get("relatedIssue") or {}).get("state") or {}).get("type") not in ("completed", "canceled")]
    blocking = [blocker(other.get("identifier"), False, other.get("title"), (other.get("state") or {}).get("name"), other.get("url"))
                for other in ((one.get("relatedIssue") or {}) for one in ((node.get("relations") or {}).get("nodes") or [])
                              if one.get("type") == "blocks")
                if other.get("identifier") and (other.get("state") or {}).get("type") not in ("completed", "canceled")]
    return {"id": node["identifier"], "title": node.get("title") or node["identifier"], "url": node.get("url"),
            "priority": node.get("priorityLabel") if node.get("priorityLabel") in PRIORITY else None,
            "created": node.get("createdAt"), "updated": node.get("updatedAt"),
            "state_name": state.get("name"), "state_type": state.get("type"),
            "parent": (node.get("parent") or {}).get("identifier"), "cycle": bool(node.get("cycle")),
            "mine": mine, "owner": (node.get("assignee") or {}).get("displayName"),
            "comments": [comments[key] for key in sorted(key for key in comments if key)],
            "blocked_by": blocked_by, "blocks": [one for one in blocks if one], "blocking": blocking,
            "labels": label_names((node.get("labels") or {}).get("nodes"))}


def label_names(labels):
    """A ticket's label names, from Linear's nodes or its MCP server's list of names or objects."""
    names = []
    for one in labels or []:
        name = one.get("name") if isinstance(one, dict) else one
        if isinstance(name, str) and name.strip() and name.strip() not in names:
            names.append(name.strip())
    return names


# A label that says how far the work got, for a team that keeps the status at In Review and marks the stage with a
# label. Done means the work is in production.
STAGE_LABELS = {"merged": "merged", "staging": "staging", "onstaging": "staging", "instaging": "staging",
                "production": "production", "onproduction": "production", "inproduction": "production", "done": "production"}
# The stages a team marks with a label the board can add. Production is marked by the Done status instead.
ADDABLE_LABELS = ("merged", "staging")


def label_stage(labels):
    """The furthest stage a ticket's labels say its work reached, or None when no label says one."""
    stages = [STAGE_LABELS.get(re.sub(r"[^a-z]", "", name.lower())) for name in labels or []]
    stages = [one for one in stages if one]
    return max(stages, key=LANDED.index) if stages else None


def comment_link(issue_url, comment_id):
    """A Linear comment's own link, for a source that gives only its id: the ticket's link and the id's first 8 characters."""
    if not issue_url or not comment_id:
        return None
    return "%s#comment-%s" % (issue_url.split("#")[0], str(comment_id).split("-")[0][:8])


MCP_FIELDS = ["title", "url", "priority", "createdAt", "updatedAt", "status", "statusType", "assignee", "assigneeId",
              "parentId", "cycleId", "labels"]
DETAIL_FOR = 6 * 3600       # what one ticket's comments and relations were, kept this long while it does not change
STATUS_FOR = 30 * 60        # how long another ticket's open-or-closed answer is trusted


def mcp_issue(one, mine=True, parent=None):
    priority = (one.get("priority") or {}).get("name") if isinstance(one.get("priority"), dict) else None
    return {"id": one["id"], "title": one.get("title") or one["id"], "url": one.get("url"),
            "priority": priority if priority in PRIORITY else None,
            "created": one.get("createdAt"), "updated": one.get("updatedAt"),
            "state_name": one.get("status"), "state_type": one.get("statusType"),
            "parent": parent or one.get("parentId"), "cycle": bool(one.get("cycleId")),
            "mine": mine, "owner": one.get("assignee"), "comments": [], "blocked_by": [], "blocks": [],
            "labels": label_names(one.get("labels"))}


MCP_MENTION = re.compile(r"^(.*?) mentioned you(?::\s*(.*))?$", re.DOTALL)
MCP_ISSUE_URL = re.compile(r"/issue/([A-Za-z][A-Za-z0-9]*-\d+)")


def mcp_mentions(server):
    """linear_mentions, asked of Linear's MCP server: its inbox comes newest first."""
    since = utc_now() - datetime.timedelta(days=MENTION_DAYS)
    found, cursor = {}, None
    for _ in range(6):
        got = server.call("get_notifications", dict({"limit": 100}, **({"cursor": cursor} if cursor else {})))
        listed = got.get("notifications") or []
        for one in listed:
            moment = parse_time(one.get("createdAt"))
            if not moment or moment < since:
                return found
            if "mention" not in (one.get("type") or "").lower() and one.get("category") != "mentions":
                continue
            ticket = MCP_ISSUE_URL.search(one.get("url") or "")
            said = MCP_MENTION.match(one.get("subtitle") or "")
            keep_mention(found, ticket.group(1) if ticket else None, one.get("createdAt"),
                         said.group(1) if said else None, (said.group(2) or "") if said else "",
                         "comment" if "#comment" in (one.get("url") or "") else "description",
                         one.get("url") if "#comment" in (one.get("url") or "") else None)
        cursor = got.get("cursor")
        if not got.get("hasNextPage") or not cursor or not listed:
            break
    return found


def read_linear_mcp(prefixes, name, extra=(), notes=None, asks=None):
    """The same facts as the API key reads, asked of Linear's MCP server with a few plain calls."""
    wanted = [prefix.upper() for prefix in prefixes or []]
    cache_file = os.path.join(paths.CACHE, "linear-%s.json" % name)
    try:
        with open(cache_file) as handle:
            cache = json.load(handle)
    except (OSError, ValueError):
        cache = {}
    details, statuses = cache.get("details") or {}, cache.get("statuses") or {}
    closed_mine = cache.get("closed_mine") or {}
    try:
        server = mcp.linear()

        def ask(calls):
            """Tool calls sent side by side: each one's data, or the failure it ended in. A sign-in that is
            refused stops the read."""
            answers = server.call_many(calls)
            for one in answers:
                if isinstance(one, mcp.SignIn):
                    raise one
            return answers

        def listed(filter_sets):
            """The issues each set of filters lists, one list per set. The sets are asked side by side."""
            pages = ask([("list_issues", dict(filters, limit=100, fields=MCP_FIELDS)) for filters in filter_sets])
            out = []
            for filters, got in zip(filter_sets, pages):
                found = []
                for page in range(10):
                    if isinstance(got, mcp.Failed):
                        raise got
                    found += [one for one in got.get("issues") or [] if not wanted or one["id"].split("-")[0] in wanted]
                    cursor = got.get("cursor")
                    if not got.get("hasNextPage") or not cursor or page == 9:
                        break
                    got = server.call("list_issues", dict(filters, limit=100, fields=MCP_FIELDS, cursor=cursor))
                out.append(found)
            return out

        raw = {}
        yours = [{"state": state} for state in OPEN_STATES] + [{"completedAt": "-P3D"}, {"state": "canceled", "updatedAt": "-P3D"}]
        for found in listed([dict(filters, assignee="me") for filters in yours]):
            for one in found:
                raw[one["id"]] = one
        me_id = next((one.get("assigneeId") for one in raw.values() if one.get("assigneeId")), None)
        me = next((one.get("assignee") for one in raw.values() if one.get("assignee")), None)
        by_chat = set()
        # A ticket of yours that was closed days ago is in none of the lists above. The lists bring it back if it is
        # opened again, so a chat that names it does not have it asked about on every check.
        closed_mine = {ticket_id: at for ticket_id, at in closed_mine.items()
                       if ticket_id not in raw and time.time() - at < DETAIL_FOR}
        chat_ids = [ticket_id for ticket_id in extra if ticket_id not in raw and ticket_id not in closed_mine]
        for ticket_id, one in zip(chat_ids, ask([("get_issue", {"id": ticket_id, "fields": MCP_FIELDS}) for ticket_id in chat_ids])):
            # A failure here is a ticket id in a chat title that Linear does not know.
            if isinstance(one, mcp.Failed) or not isinstance(one, dict) or not one.get("title"):
                continue
            one = dict(one, id=ticket_id)
            if me_id and one.get("assigneeId") == me_id:
                if one.get("statusType") in ("completed", "canceled"):
                    closed_mine[ticket_id] = time.time()
                continue
            if one.get("statusType") in ("completed", "canceled") and days_since(one.get("updatedAt")) > CLOSED_DAYS:
                continue
            raw[ticket_id] = one
            by_chat.add(ticket_id)
        try:
            mentions = mcp_mentions(server)
        except mcp.SignIn:
            raise
        except (mcp.Failed, KeyError, TypeError, AttributeError) as error:
            mentions = {}
            if notes is not None:
                notes.append("Linear: its inbox could not be read (%s). Tickets that mention you are left out." % error)
        mentions = with_asks(mentions, asks, wanted)
        mentions = {ticket_id: one for ticket_id, one in mentions.items()
                    if (not wanted or ticket_id.split("-")[0] in wanted) and (ticket_id not in raw or ticket_id in by_chat)}
        mention_ids = [ticket_id for ticket_id in list(mentions)[:40] if ticket_id not in raw]
        for ticket_id, one in zip(mention_ids, ask([("get_issue", {"id": ticket_id, "fields": MCP_FIELDS}) for ticket_id in mention_ids])):
            if (isinstance(one, mcp.Failed) or not isinstance(one, dict) or not one.get("title")
                    or (me_id and one.get("assigneeId") == me_id) or one.get("statusType") in ("completed", "canceled")):
                del mentions[ticket_id]
                continue
            raw[ticket_id] = dict(one, id=ticket_id)
        issues = {key: mcp_issue(one) for key, one in raw.items()}
        for ticket_id in by_chat:
            issues[ticket_id]["by_chat"] = True
        for ticket_id, one in mentions.items():
            if ticket_id in issues:
                issues[ticket_id].update(by_mention=True, mention=one)

        def stale(ticket_id):
            kept = details.get(ticket_id)
            # Comments saved before they kept their own link are read again, so a question can link to its comment.
            unlinked = kept and any("url" not in comment for comment in kept.get("comments") or [])
            return (not kept or unlinked or kept.get("updated") != raw[ticket_id].get("updatedAt")
                    or time.time() - kept.get("at", 0) > DETAIL_FOR)

        # The comments, relations and sub-issues of every open ticket that changed since they were last read, together.
        open_ids = [ticket_id for ticket_id, one in raw.items() if one.get("statusType") not in ("completed", "canceled")]
        reread = [ticket_id for ticket_id in open_ids if stale(ticket_id)]
        answers = ask([call for ticket_id in reread for call in (
            ("list_comments", {"issueId": ticket_id, "limit": 6, "orderBy": "createdAt"}),
            ("get_issue", {"id": ticket_id, "fields": ["relations"]}))])
        for got in answers:
            if isinstance(got, mcp.Failed):
                raise got
        sub_issues = listed([{"parentId": ticket_id} for ticket_id in reread])
        fresh = {ticket_id: details[ticket_id] for ticket_id in open_ids if ticket_id not in reread}
        for at, ticket_id in enumerate(reread):
            one = raw[ticket_id]
            comments = answers[2 * at].get("comments") or []
            relations = answers[2 * at + 1].get("relations") or {}
            fresh[ticket_id] = {
                "updated": one.get("updatedAt"), "at": time.time(),
                "comments": [{"at": comment.get("createdAt"), "me": bool(me_id) and (comment.get("author") or {}).get("id") == me_id,
                              "by": (comment.get("author") or {}).get("name") or "someone", "text": comment.get("body") or "",
                              "url": comment.get("url") or comment_link(one.get("url"), comment.get("id"))}
                             for comment in comments],
                "blocked_by": [other["id"] for other in relations.get("blockedBy") or [] if other.get("id")],
                "blocks": [other["id"] for other in relations.get("blocks") or [] if other.get("id")],
                "children": [child for child in sub_issues[at] if child.get("assigneeId") != me_id]}

        # Whether each ticket they block or are blocked by is closed, for the ones not listed above.
        others = []
        for ticket_id in open_ids:
            for other in fresh[ticket_id]["blocked_by"] + fresh[ticket_id]["blocks"]:
                known = statuses.get(other)
                if other not in raw and other not in others and (not known or "title" not in known or time.time() - known["at"] > STATUS_FOR):
                    others.append(other)
        for other, got in zip(others, ask([("get_issue", {"id": other, "fields": ["title", "url", "status", "statusType"]}) for other in others])):
            if isinstance(got, mcp.Failed):
                raise got
            statuses[other] = {"type": got.get("statusType"), "title": got.get("title"), "status": got.get("status"),
                               "url": got.get("url"), "at": time.time()}

        def closed(ticket_id):
            if ticket_id in raw:
                return raw[ticket_id].get("statusType") in ("completed", "canceled")
            return statuses[ticket_id]["type"] in ("completed", "canceled")

        def about(ticket_id):
            """Another ticket's title, status and link, as the tracker last gave them."""
            one = raw.get(ticket_id) or statuses.get(ticket_id) or {}
            return one.get("title"), one.get("status"), one.get("url")

        for ticket_id in open_ids:
            kept = fresh[ticket_id]
            issue = issues[ticket_id]
            issue["comments"] = sorted(kept["comments"], key=lambda comment: comment["at"] or "")
            issue["blocked_by"] = [blocker(other, closed(other), *about(other)) for other in kept["blocked_by"]]
            issue["blocks"] = [other for other in kept["blocks"] if not closed(other)]
            issue["blocking"] = [blocker(other, False, *about(other)) for other in issue["blocks"]]
            if issue.get("by_mention") and not issue.get("by_chat"):
                continue        # someone else's ticket, here for a mention: its sub-issues are not yours to follow
            for child in kept["children"]:
                issues.setdefault(child["id"], mcp_issue(child, mine=False, parent=ticket_id))
    except mcp.SignIn as error:
        raise Unreadable("%s (Settings, or `tickets connect linear`)" % error)
    except (mcp.Failed, KeyError, TypeError, AttributeError) as error:
        raise Unreadable("its MCP server %s" % (error if isinstance(error, mcp.Failed) else "answered in a shape this does not know (%s)" % error))
    os.makedirs(paths.CACHE, exist_ok=True)
    with open(cache_file, "w") as handle:
        json.dump({"details": fresh, "statuses": statuses, "closed_mine": closed_mine}, handle)
    return drop_answered(issues), me


def linear_connected():
    return bool((mcp.stored("linear") or {}).get("access"))


def read_linear(prefixes, name="", extra=(), notes=None, asks=None):
    """The open tickets assigned to you, their sub-issues, the tickets in `extra` (named by your chats) that are
    not assigned to you, marked `by_chat`, and the ones not assigned to you where a mention of you waits for your
    answer, marked `by_mention`; `asks` (from slack_asks) count as mentions. A line for what could not be read goes in `notes`."""
    notes = notes if notes is not None else []
    key = linear_key(name)
    if not key and linear_connected():
        return read_linear_mcp(prefixes, name, extra, notes, asks)
    if not key:
        raise Unreadable("not connected: press Connect in Settings, or run `tickets connect linear`")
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
    issues = {key: one for key, one in issues.items() if not wanted or key.split("-")[0] in wanted}
    mentions = {}
    try:
        mentions = linear_mentions(key)
    except Unreadable as error:
        notes.append("Linear: %s. Tickets that mention you are left out." % error)
    mentions = with_asks(mentions, asks, wanted)
    # One assigned to you is on the board already; a sub-issue of yours shows under its parent.
    mentions = {ticket_id: one for ticket_id, one in mentions.items()
                if (not wanted or ticket_id.split("-")[0] in wanted) and (ticket_id not in issues or issues[ticket_id].get("by_chat"))}
    for ticket_id, one in mentions.items():
        if ticket_id in issues:
            issues[ticket_id].update(by_mention=True, mention=one)
    chats = [ticket_id for ticket_id in extra if ticket_id not in issues or not issues[ticket_id]["mine"]][:40]
    missing = chats + [ticket_id for ticket_id in mentions if ticket_id not in issues and ticket_id not in chats][:40]
    if missing:
        fields = NODE_FIELDS % {"fields": ISSUE_FIELDS}

        def ask(ids):
            query = "query { %s }" % " ".join("t%d: issue(id: %s) { %s }" % (index, json.dumps(ticket_id), fields)
                                             for index, ticket_id in enumerate(ids))
            return list(((call("https://api.linear.app/graphql", {"Authorization": key}, {"query": query}) or {}).get("data") or {}).values())

        # An id Linear does not know comes back as an error beside the others' answers; should it fail the
        # whole question, each is asked alone, and one that still fails is left out.
        try:
            nodes = ask(missing)
        except Unreadable:
            nodes = []
            for ticket_id in missing:
                try:
                    nodes += ask([ticket_id])
                except Unreadable:
                    pass
        for node in nodes:
            # One assigned to you that the list above left out is closed and old: it stays off.
            if not node or not node.get("identifier") or (node.get("assignee") or {}).get("isMe"):
                continue
            ticket_id = node["identifier"]
            state = node.get("state") or {}
            closed = state.get("type") in ("completed", "canceled")
            if ticket_id in chats:
                if closed and days_since(node.get("updatedAt")) > CLOSED_DAYS:
                    continue
                issue = linear_issue(node, mine=True)
                issue["by_chat"] = True
                for child in ((node.get("children") or {}).get("nodes") or []):
                    if not (child.get("assignee") or {}).get("isMe"):
                        child = dict(child, parent={"identifier": ticket_id})
                        issues.setdefault(child["identifier"], linear_issue(child, mine=False))
            elif closed:
                continue        # nobody waits for an answer on a closed ticket
            else:
                issue = linear_issue(node, mine=True)
            if ticket_id in mentions:
                issue.update(by_mention=True, mention=mentions[ticket_id])
            issues[ticket_id] = issue
    return drop_answered(issues), me


SLACK_GREETING = re.compile(r"^(hey|hi|hello|yo|ciao|pozdrav|cc)\b", re.IGNORECASE)


def slack_ask_words(text, ticket_id, people, limit=100):
    """What a Slack ask says, for the card: from the sentence that names the ticket, unless it is only the ticket's
    link or id; then from the first sentence that says something. A greeting, a link and a cc line are left out."""
    text = re.sub(r"\S*(https?://|linear\.app/)\S*", " ", text or "")
    lines = [line for line in text.splitlines() if line.strip() and not re.match(r"\s*cc\b", line, re.IGNORECASE)]
    sentences = [one for one in re.split(r"(?<=[.!?])\s+", " ".join(" ".join(lines).split())) if one]
    sentences = [one for one in sentences if not (SLACK_GREETING.match(one) and len(one.split()) <= 4)]
    naming = re.compile(r"(?<![A-Za-z0-9])%s(?!\d)" % re.escape(ticket_id), re.IGNORECASE)
    start = next((at for at, one in enumerate(sentences) if naming.search(one)), 0)
    return excerpt({"text": " ".join(sentences[start:])}, people, limit) if sentences else ""


def mention_key(ticket_id, mention):
    """The key a dismissed mention is saved under: the ticket and when it was said, so a newer one is not dismissed."""
    return "mention:%s:%s" % (ticket_id, mention.get("at") or "")


def drop_dismissed(issues, rows, dismissed):
    """Mentions and Slack asks you dismissed on the board leave it: the ticket goes, unless a chat or work of yours
    (a branch, a plan) keeps it there, and then only the mention goes."""
    working = {row["ticket"] for row in rows}
    for ticket_id in list(issues):
        issue = issues[ticket_id]
        if not issue.get("by_mention") or mention_key(ticket_id, issue.get("mention") or {}) not in dismissed:
            continue
        if issue.get("by_chat") or ticket_id in working:
            issue.pop("by_mention")
            issue.pop("mention")
            if not issue.get("by_chat"):
                issue["mine"] = False       # someone else's ticket: it waits on them now
        else:
            del issues[ticket_id]


def gone(issue, mention):
    """True when a mention no longer waits for you. A Slack ask about a ticket nobody is assigned waits until someone is,
    whatever you replied (a "sure" does not take it); on one someone else has, a reply of yours in Slack or on the
    ticket answers it."""
    if mention.get("where") == "slack":
        return bool(issue["owner"]) and (mention.get("replied") or answered(issue, mention))
    return answered(issue, mention) or thanked(issue, mention)


def thanked(issue, mention):
    """True when the mention is a thank-you to what you wrote on the ticket that asks nothing back and leaves the rest
    to someone else, or says no more (`done_with_me`): nothing waits for you."""
    mine = [comment for comment in issue["comments"] if comment["me"] and not after(comment["at"], mention["at"])]
    if not mine:
        return False
    return done_with_me({"text": mention.get("text") or "", "me": False, "by": mention.get("by")}, mine[-1]["by"], {}) is not None


def drop_answered(issues):
    """A mentioned ticket you answered since leaves the board, unless a chat of yours keeps it there.
    The mention's words come from the comment itself when it was read: an inbox gives a long one cut short."""
    for ticket_id in list(issues):
        issue = issues[ticket_id]
        mention = issue.get("mention")
        if mention and mention["where"] == "comment":
            moment = parse_time(mention["at"])
            for comment in issue["comments"]:
                at = parse_time(comment["at"])
                if (not comment["me"] and comment["by"] == mention["by"] and moment and at
                        and abs((at - moment).total_seconds()) < 120 and len(comment["text"]) > len(mention["text"])):
                    issue["mention"] = dict(mention, text=comment["text"], **({"url": comment["url"]} if comment.get("url") else {}))
        if issue.get("by_mention") and gone(issue, issue["mention"]):
            if issue.get("by_chat"):
                issue.pop("by_mention")
                issue.pop("mention")
            else:
                del issues[ticket_id]
    return issues


# ---- Jira (Cloud) ----
# Read with an Atlassian account's email and an API token (id.atlassian.com/manage-profile/security/api-tokens),
# saved per site. A project reads Jira when its entry says "tracker": "jira", "jira": {"site": "acme.atlassian.net"};
# its ticket prefixes are its Jira project keys.

JIRA_PRIORITY = {"Highest": "Urgent", "Blocker": "Urgent", "Critical": "Urgent", "High": "High", "Major": "High",
                 "Medium": "Medium", "Low": "Low", "Lowest": "Low", "Minor": "Low", "Trivial": "Low"}
# A done status with one of these words in its name was dropped, not finished.
JIRA_CANCELED = re.compile(r"cancel|won'?t|declin|reject|duplicate|obsolete|abandon|invalid", re.IGNORECASE)
JIRA_FIELDS = ["summary", "status", "priority", "created", "updated", "parent", "assignee", "comment", "issuelinks", "subtasks"]
JIRA_SITE = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+$")


def jira_site(text):
    """A Jira site as the projects file keeps it: the host alone, such as acme.atlassian.net."""
    site = (text or "").strip().lower()
    site = re.sub(r"^https?://", "", site).split("/")[0]
    return site if JIRA_SITE.match(site) else None


def jira_base(site):
    # TICKETS_JIRA_URL points every site at one address instead: for trying the reader against a stand-in server.
    return (os.environ.get("TICKETS_JIRA_URL") or "https://" + site).rstrip("/")


def jira_saved_name(site):
    return "jira:" + site


def jira_login(site, project=None):
    """(email, token) for a site: the project's own, else from JIRA_EMAIL and JIRA_API_TOKEN, else the pair saved in
    Settings for all projects."""
    own = mcp.stored(own_name("jira", project)) if project else None
    if isinstance(own, dict) and own.get("email") and own.get("token"):
        return own["email"], own["token"]
    if os.environ.get("JIRA_EMAIL") and os.environ.get("JIRA_API_TOKEN"):
        return os.environ["JIRA_EMAIL"].strip(), os.environ["JIRA_API_TOKEN"].strip()
    saved = mcp.stored(jira_saved_name(site))
    if isinstance(saved, dict) and saved.get("email") and saved.get("token"):
        return saved["email"], saved["token"]
    return None


def jira_auth(email, token):
    return {"Authorization": "Basic " + base64.b64encode(("%s:%s" % (email, token)).encode()).decode(), "Accept": "application/json"}


def jira_sites():
    """Every Jira site a project in the projects file reads."""
    found = []
    try:
        with open(paths.projects_file()) as handle:
            listed = json.load(handle).get("projects", {})
    except (OSError, ValueError):
        listed = {}
    for project in listed.values():
        if isinstance(project, dict) and project.get("tracker") == "jira":
            site = jira_site((project.get("jira") or {}).get("site"))
            if site and site not in found:
                found.append(site)
    return found


def jira_save_token(site, email, token, project=None):
    """Check an email and API token against the site, then save them for it, or for one project only."""
    site = jira_site(site)
    if not site:
        raise Unreadable("that is not a Jira site; it looks like acme.atlassian.net")
    email, token = (email or "").strip(), (token or "").strip()
    if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email) or len(email) > 200:
        raise Unreadable("that does not look like the email of an Atlassian account")
    if not token or len(token) > 1000 or any(char.isspace() for char in token):
        raise Unreadable("that does not look like an API token")
    try:
        call(jira_base(site) + "/rest/api/3/myself", jira_auth(email, token))
    except Unreadable as error:
        if str(error).startswith(("answered 401", "answered 403")):
            raise Unreadable("%s refused that email and token, so they were not saved" % site)
        raise Unreadable("%s %s, so nothing was saved" % (site, error))
    mcp.keep(own_name("jira", project) if project else jira_saved_name(site), {"email": email, "token": token})


def jira_forget_token(site):
    mcp.forget(jira_saved_name(site))


def jira_time(text):
    """Jira's 2026-12-10T09:14:22.123+0100 as 2026-12-10T08:14:22.123Z, the form Linear and the rules use."""
    if not text:
        return None
    try:
        moment = datetime.datetime.strptime(text, "%Y-%m-%dT%H:%M:%S.%f%z")
    except ValueError:
        try:
            moment = datetime.datetime.strptime(text, "%Y-%m-%dT%H:%M:%S%z")
        except ValueError:
            return text
    return moment.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (moment.microsecond // 1000)


def adf_text(node):
    """The words of a Jira rich-text body (Atlassian Document Format). A mention is written @Name, as Linear writes it."""
    if node is None:
        return ""
    if isinstance(node, str):
        return node
    if isinstance(node, list):
        return "".join(adf_text(one) for one in node)
    if not isinstance(node, dict):
        return ""
    kind, attrs = node.get("type"), node.get("attrs") or {}
    if kind == "text":
        return node.get("text") or ""
    if kind == "mention":
        name = (attrs.get("text") or "").strip()
        return (name if name.startswith("@") else "@" + name) if name else ""
    if kind == "hardBreak":
        return "\n"
    if kind == "emoji":
        return attrs.get("text") or attrs.get("shortName") or ""
    if kind in ("inlineCard", "blockCard", "embedCard"):
        return attrs.get("url") or ""
    if kind in ("media", "mediaSingle", "mediaGroup", "mediaInline"):
        return ""
    if kind == "codeBlock":
        return "```%s```\n" % adf_text(node.get("content"))
    inner = adf_text(node.get("content"))
    return inner + "\n" if kind in ("paragraph", "heading", "listItem", "blockquote", "rule", "panel", "tableRow") else inner


def adf_mentions(node, account_id):
    """True when a Jira rich-text body @-mentions the account."""
    if isinstance(node, list):
        return any(adf_mentions(one, account_id) for one in node)
    if not isinstance(node, dict):
        return False
    if node.get("type") == "mention":
        return bool(account_id) and (node.get("attrs") or {}).get("id") == account_id
    return adf_mentions(node.get("content"), account_id)


def jira_state(status):
    category = ((status or {}).get("statusCategory") or {}).get("key")
    name = (status or {}).get("name") or ""
    if category == "done":
        return "canceled" if JIRA_CANCELED.search(name) else "completed"
    if category == "indeterminate":
        return "started"
    if re.search(r"triage", name, re.IGNORECASE):
        return "triage"
    if re.search(r"backlog", name, re.IGNORECASE):
        return "backlog"
    return "unstarted"


def jira_done(fields):
    return jira_state((fields or {}).get("status")) in ("completed", "canceled")


def jira_issue(site, raw, me_id, mine=True, comments=None):
    fields = raw.get("fields") or {}
    status = fields.get("status") or {}
    listed = comments if comments is not None else ((fields.get("comment") or {}).get("comments") or [])
    said = []
    for one in listed:
        author = one.get("author") or {}
        said.append({"at": jira_time(one.get("created")), "me": bool(me_id) and author.get("accountId") == me_id,
                     "by": author.get("displayName") or "someone", "text": adf_text(one.get("body")).strip(),
                     "url": "https://%s/browse/%s?focusedCommentId=%s" % (site, raw["key"], one["id"]) if one.get("id") else None})
    said.sort(key=lambda one: one["at"] or "")
    blocked_by, blocks, blocking = [], [], []
    for link in fields.get("issuelinks") or []:
        kind = link.get("type") or {}
        if (kind.get("name") or "").lower() != "blocks":
            continue
        if link.get("inwardIssue"):         # this issue "is blocked by" the inward one
            other = link["inwardIssue"]
            blocked_by.append(blocker(other.get("key"), jira_done(other.get("fields")), (other.get("fields") or {}).get("summary"),
                                      ((other.get("fields") or {}).get("status") or {}).get("name"),
                                      "https://%s/browse/%s" % (site, other["key"]) if other.get("key") else None))
        elif link.get("outwardIssue") and not jira_done(link["outwardIssue"].get("fields")):
            other = link["outwardIssue"]
            blocks.append(other.get("key"))
            if other.get("key"):
                blocking.append(blocker(other["key"], False, (other.get("fields") or {}).get("summary"),
                                        ((other.get("fields") or {}).get("status") or {}).get("name"),
                                        "https://%s/browse/%s" % (site, other["key"])))
    priority = (fields.get("priority") or {}).get("name")
    assignee = fields.get("assignee") or {}
    return {"id": raw["key"], "title": fields.get("summary") or raw["key"], "url": "https://%s/browse/%s" % (site, raw["key"]),
            "priority": JIRA_PRIORITY.get(priority), "created": jira_time(fields.get("created")), "updated": jira_time(fields.get("updated")),
            "state_name": status.get("name"), "state_type": jira_state(status),
            "parent": (fields.get("parent") or {}).get("key"), "cycle": False,
            "mine": mine, "owner": assignee.get("displayName"),
            "comments": said[:6] + said[6:][-6:] if len(said) > 12 else said,
            "blocked_by": [one for one in blocked_by if one["id"]], "blocks": [one for one in blocks if one], "blocking": blocking}


def jira_search(base, auth, jql, fields, limit=500):
    """Every issue a JQL query finds, page by page."""
    found, token = [], None
    while len(found) < limit:
        body = {"jql": jql, "fields": fields, "maxResults": 100}
        if token:
            body["nextPageToken"] = token
        page = call(base + "/rest/api/3/search/jql", auth, body)
        found += page.get("issues") or []
        token = page.get("nextPageToken")
        if page.get("isLast", not token) or not token:
            break
    return found


def jql_list(keys):
    return ", ".join('"%s"' % key.replace('"', "") for key in keys)


def read_jira(project, extra=(), notes=None, asks=None):
    """The open Jira issues assigned to you in the project's keys, their sub-tasks, and the issues in `extra` (named
    by your chats) that are not assigned to you, marked `by_chat`. The same facts read_linear gives."""
    site = jira_site((project.get("jira") or {}).get("site"))
    if not site:
        raise Unreadable("the project names no Jira site: set it in the project's Settings tab")
    login = jira_login(site, project.get("name"))
    if not login:
        raise Unreadable("not connected: add an API token for %s in Settings for all projects, or one of this project's own" % site)
    base, auth = jira_base(site), jira_auth(*login)
    me = call(base + "/rest/api/3/myself", auth)
    me_id, me_name = me.get("accountId"), me.get("displayName")
    keys = [prefix.upper() for prefix in project.get("ticket_prefixes") or []]
    within = " AND project in (%s)" % jql_list(keys) if keys else ""
    jql = ("assignee = currentUser() AND (statusCategory != Done OR statusCategoryChangedDate >= -%dd)%s ORDER BY updated DESC"
           % (CLOSED_DAYS, within))
    raws = jira_search(base, auth, jql, JIRA_FIELDS)

    def more_comments(raw):
        # A search answer holds only the first comments; the latest ones are asked for when it left some out.
        box = (raw.get("fields") or {}).get("comment") or {}
        listed, total = box.get("comments") or [], box.get("total") or 0
        if total <= len(listed) or jira_done(raw.get("fields")):
            return None
        latest = call(base + "/rest/api/3/issue/%s/comment?orderBy=created&startAt=%d&maxResults=6"
                      % (urllib.parse.quote(raw["key"]), max(0, total - 6)), auth).get("comments") or []
        seen = {one.get("id") for one in listed[:6]}
        return listed[:6] + [one for one in latest if one.get("id") not in seen]

    issues = {raw["key"]: jira_issue(site, raw, me_id, comments=more_comments(raw)) for raw in raws}

    missing = [key for key in extra if key not in issues and key.split("-")[0] in (keys or [key.split("-")[0]])][:40]
    if missing:
        try:
            found = jira_search(base, auth, "key in (%s)" % jql_list(missing), JIRA_FIELDS)
        except Unreadable:
            # A key Jira does not know fails the whole query, so each is asked alone and an unknown one is left out.
            found = []
            for key in missing:
                try:
                    found += jira_search(base, auth, "key = %s" % jql_list([key]), JIRA_FIELDS)
                except Unreadable:
                    pass
        for raw in found:
            fields = raw.get("fields") or {}
            if (fields.get("assignee") or {}).get("accountId") == me_id:
                continue        # assigned to you but left out above: closed and old
            if jira_done(fields) and days_since(jira_time(fields.get("updated"))) > CLOSED_DAYS:
                continue
            issue = jira_issue(site, raw, me_id, comments=more_comments(raw))
            issue["by_chat"] = True
            issues[raw["key"]] = issue
            raws.append(raw)

    # Someone else's issue, or nobody's, that mentions you: in a comment or its description.
    try:
        jql = ("(assignee != currentUser() OR assignee is EMPTY) AND (comment ~ currentUser() OR description ~ currentUser())"
               " AND statusCategory != Done AND updated >= -%dd%s ORDER BY updated DESC" % (MENTION_DAYS, within))
        mentioned = jira_search(base, auth, jql, JIRA_FIELDS + ["description", "reporter"], limit=40)
    except Unreadable as error:
        mentioned = []
        if notes is not None:
            notes.append("Jira: %s. Issues that mention you are left out." % error)
    for raw in mentioned:
        fields = raw.get("fields") or {}
        if (fields.get("assignee") or {}).get("accountId") == me_id or jira_done(fields):
            continue
        listed = more_comments(raw) or ((fields.get("comment") or {}).get("comments") or [])
        found = {}
        if adf_mentions(fields.get("description"), me_id):
            keep_mention(found, raw["key"], jira_time(fields.get("created")), (fields.get("reporter") or {}).get("displayName"),
                         adf_text(fields.get("description")).strip(), "description")
        for one in listed:
            author = one.get("author") or {}
            if author.get("accountId") != me_id and adf_mentions(one.get("body"), me_id):
                keep_mention(found, raw["key"], jira_time(one.get("created")), author.get("displayName"),
                             adf_text(one.get("body")).strip(), "comment",
                             "https://%s/browse/%s?focusedCommentId=%s" % (site, raw["key"], one["id"]) if one.get("id") else None)
        if not found:
            continue        # the text search matched, but no mention of you is in what was read
        issue = issues.get(raw["key"]) or jira_issue(site, raw, me_id, comments=listed)
        issue.update(by_mention=True, mention=found[raw["key"]])
        issues[raw["key"]] = issue
    # Slack asks: the latest of them and the mentions above wins; an issue not read yet is asked for.
    asks = {key: one for key, one in (asks_now(asks) or {}).items() if not keys or key.split("-")[0] in keys}
    for key, ask in asks.items():
        if key in issues and issues[key].get("mention") and not after(ask["at"], issues[key]["mention"]["at"]):
            continue
        if key in issues and (issues[key].get("by_mention") or issues[key].get("by_chat")):
            issues[key].update(by_mention=True, mention=ask)
    asked = [key for key in asks if key not in issues][:20]
    if asked:
        try:
            found = jira_search(base, auth, "key in (%s)" % jql_list(asked), JIRA_FIELDS)
        except Unreadable:
            found = []      # a key Jira does not know fails the whole query: the asks wait for the next check
        for raw in found:
            fields = raw.get("fields") or {}
            if (fields.get("assignee") or {}).get("accountId") == me_id or jira_done(fields):
                continue
            issue = jira_issue(site, raw, me_id, comments=more_comments(raw))
            issue.update(by_mention=True, mention=asks[raw["key"]])
            issues[raw["key"]] = issue
    drop_answered(issues)

    children = [child.get("key") for raw in raws if not jira_done(raw.get("fields"))
                for child in (raw.get("fields") or {}).get("subtasks") or [] if child.get("key") and child["key"] not in issues]
    if children:
        for raw in jira_search(base, auth, "key in (%s)" % jql_list(children[:100]), JIRA_FIELDS):
            fields = raw.get("fields") or {}
            if (fields.get("assignee") or {}).get("accountId") != me_id:
                issues.setdefault(raw["key"], jira_issue(site, raw, me_id, mine=False))
    return issues, me_name


def added_by_hand(old):
    """The tickets you added to the board by hand, id -> {"at", "note"}, as the saved run keeps them."""
    added = (old.get("decisions") or {}).get("added") or {}
    return {ticket_id: one if isinstance(one, dict) else {} for ticket_id, one in added.items()}


def mark_added(issues, added, chats=()):
    """Mark the tickets you added by hand, with your note. One someone else has, and that no chat of yours names, is
    marked `by_hand` alone, so nothing says a session is about it."""
    for ticket_id, one in added.items():
        issue = issues.get(ticket_id)
        if not issue:
            continue
        issue["by_hand"] = True
        if not issue.get("mine"):
            issue["by_chat"] = True     # judged as a ticket of someone else's that a chat of yours names
        if one.get("note"):
            issue["hand_note"] = one["note"]
        if ticket_id not in chats:
            issue["hand_only"] = True


def chat_tickets(project):
    """The tickets your chats are about, by the ticket id in the chat's title: open chats used in the last CHAT_DAYS days."""
    since = (utc_now() - datetime.timedelta(days=CHAT_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        found = chat_finder.scan(project)["chats"]
    except Exception:  # the board still lists the tickets assigned to you
        return []
    return sorted(ticket_id for ticket_id, rows in found.items()
                  if any(row.get("by") == "title" and not row.get("archived") and (row.get("at") or "") >= since for row in rows))


# ---- Azure DevOps ----

AZURE_TOKEN = {"value": None, "until": 0}


def azure_pat(project=None):
    """A personal access token: the project's own, else from the environment, else the one saved with
    `tickets connect azure --token`."""
    own = own_token("azure", project)
    if own:
        return own
    pat = os.environ.get("AZURE_DEVOPS_PAT") or os.environ.get("AZURE_DEVOPS_EXT_PAT")
    if pat:
        return pat.strip()
    saved = mcp.stored(AZURE_PAT)
    return (saved.get("token") or "").strip() or None if isinstance(saved, dict) else None


AZURE_PAT = "azure-pat"     # the saved token's name, in the Keychain or connections.json


def azure_token_page(organization):
    """Where a person makes a personal access token for an organization."""
    return "https://dev.azure.com/%s/_usersSettings/tokens" % urllib.parse.quote(organization)


def azure_token_auth(pat):
    return {"Authorization": "Basic " + base64.b64encode((":" + pat).encode()).decode()}


def azure_save_token(token, project=None):
    """Check a personal access token against every organization the projects use, or one project's, then save it,
    shared or for that project only. A shared one drops the MCP sign-in: the check reads with the token from now on."""
    token = token_shape(token, "a personal access token")
    organizations = azure_organizations(project)
    if not organizations:
        raise Unreadable("%s keeps no pull requests in Azure DevOps" % (project or "no project here"))
    for organization in organizations:
        try:
            call("https://dev.azure.com/%s/_apis/connectionData?api-version=7.1-preview" % urllib.parse.quote(organization),
                 azure_token_auth(token))
        except Unreadable as error:
            raise Unreadable("%s did not accept it: %s. Make one for that organization with the Code (Read) scope" % (organization, error))
    if project:
        mcp.keep(own_name("azure", project), {"token": token})
        return organizations
    mcp.keep(AZURE_PAT, {"token": token})
    for organization in organizations:
        if mcp.azure_connected(organization):
            mcp.azure_mark(organization, False)
    AZURE_ME.clear()
    return organizations


def azure_forget_token(project=None):
    mcp.forget(own_name("azure", project) if project else AZURE_PAT)
    AZURE_ME.clear()


AZURE_ME = {}       # (organization, sign-in) -> the signed-in user's id, read once


def azure_auth(project=None):
    pat = azure_pat(project)
    if pat:
        return azure_token_auth(pat)
    if AZURE_TOKEN["value"] and AZURE_TOKEN["until"] > time.time():
        return {"Authorization": "Bearer " + AZURE_TOKEN["value"]}
    if not shutil.which("az"):
        raise Unreadable("no token saved: paste one in Settings, or run `tickets connect azure --token`")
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


def number_or_name(value, names):
    """The MCP server gives these as numbers, the REST API as words."""
    return names.get(value, str(value or "").lower()) if not isinstance(value, str) else value.lower()


def same_identity(one, other):
    """Whether two Azure DevOps identities are the same person: by id, else by sign-in name."""
    one, other = one or {}, other or {}
    if one.get("id") and other.get("id"):
        return one["id"].lower() == other["id"].lower()
    return bool(one.get("uniqueName")) and (one.get("uniqueName") or "").lower() == (other.get("uniqueName") or "").lower()


def open_threads(listed, author=None):
    """The review threads still open on a pull request: who wrote, and how each one starts. Azure keeps a thread
    active until someone resolves it, so one whose last word is the author's reply is `answered`: still unresolved,
    but it waits on the reviewer, who is `by`, not on the author."""
    found = []
    for thread in listed:
        comments = [comment for comment in thread.get("comments") or []
                    if number_or_name(comment.get("commentType"), {3: "system"}) != "system" and not comment.get("isDeleted")]
        if (number_or_name(thread.get("status"), {1: "active", 6: "pending"}) in ("active", "pending")
                and not thread.get("isDeleted") and comments):
            last = comments[-1]
            answered = bool(author) and same_identity(last.get("author"), author)
            theirs = [comment for comment in comments if not (author and same_identity(comment.get("author"), author))]
            by = (theirs[-1] if answered and theirs else last).get("author") or {}
            found.append({"by": by.get("displayName") or "someone",
                          "file": ((thread.get("threadContext") or {}).get("filePath") or "").lstrip("/") or None,
                          "text": " ".join((last.get("content") or "").split())[:300],
                          **({"answered": True, "at": last.get("publishedDate")} if answered else {})})
    return found


BUILD_STATUS = {1: "inprogress", 2: "completed", 4: "cancelling", 8: "postponed", 32: "notstarted"}
BUILD_RESULT = {2: "succeeded", 4: "partiallysucceeded", 8: "failed", 32: "canceled"}


def builds_query(number):
    """The builds a pull request's checks ran, newest first: Azure builds a pull request from refs/pull/<id>/merge."""
    return {"branchName": "refs/pull/%d/merge" % number, "queryOrder": "QueueTimeDescending", "top": 10}


def build_state(builds):
    """How a pull request's builds stand, from the newest build of each pipeline: ("failing" | "running" | "passing",
    the link to the build that says so), or (None, None) when none ran. The MCP server gives status and result as
    numbers, the REST API as words."""
    newest = {}
    for build in builds or []:
        newest.setdefault((build.get("definition") or {}).get("id"), build)
    if not newest:
        return None, None
    states = []
    for build in newest.values():
        status = number_or_name(build.get("status"), BUILD_STATUS)
        result = number_or_name(build.get("result"), BUILD_RESULT)
        state = ("running" if status != "completed" else "failing" if result in ("failed", "canceled") else "passing")
        states.append((("failing", "running", "passing").index(state), state, ((build.get("_links") or {}).get("web") or {}).get("href")))
    _, state, url = min(states)
    return state, url


# A GitHub pull request's checks, as `gh pr view --json statusCheckRollup` gives them: check runs (GitHub Actions and
# apps) with a status and, once done, a conclusion, and commit statuses with a state. A cancelled or stale check was
# replaced or stopped on purpose, so it neither fails the build nor keeps it running.
GITHUB_FAILED = ("FAILURE", "ERROR", "TIMED_OUT", "STARTUP_FAILURE", "ACTION_REQUIRED")
GITHUB_WAITING = ("QUEUED", "IN_PROGRESS", "WAITING", "PENDING", "REQUESTED", "EXPECTED")


def github_build_state(checks, pr_url):
    """How a GitHub pull request's checks stand, as `build_state` says it for Azure: ("failing" | "running" |
    "passing", the link that shows it), or (None, None) when none ran. A failing check links to itself, the rest
    to the pull request's Checks tab."""
    states = []
    for check in checks or []:
        status = (check.get("status") or "").upper()
        result = (check.get("conclusion") or check.get("state") or "").upper()
        state = ("failing" if result in GITHUB_FAILED else "running" if status in GITHUB_WAITING or result in GITHUB_WAITING
                 else "passing")
        states.append((("failing", "running", "passing").index(state), state, check.get("detailsUrl") or check.get("targetUrl")))
    if not states:
        return None, None
    _, state, url = min(states, key=lambda one: one[0])
    checks_tab = pr_url.rstrip("/") + "/checks" if pr_url else None
    return state, (url or checks_tab) if state == "failing" else checks_tab


AZURE_SEEN = {}     # each open pull request's reviewers and threads as last read, for when one call fails
OTHERS_TOP = 100    # open pull requests of a repository looked through for the ones someone else opened for your tickets


def for_tickets(found, wanted, mine, branch=lambda one: one.get("sourceRefName") or "", title=lambda one: one.get("title") or ""):
    """The open pull requests in `found` that someone else opened for a ticket in `wanted` (the tickets you added by
    hand and the ones your chats name), by the ticket id in the branch or title, leaving out the ones in `mine`."""
    wanted = {ticket_id.upper() for ticket_id in wanted}
    if not wanted:
        return []
    return [dict(one, _theirs=True) for one in found or [] if one.get("pullRequestId", one.get("number")) not in mine
            and (git_stage.find_ticket(branch(one).replace("refs/heads/", "")) or git_stage.find_ticket(title(one)) or "").upper() in wanted]


def read_azure_mcp(server, organization, entry, others=()):
    """Every call of a stage goes out at once: the two lists, then each open pull request's details and threads.
    When one pull request's call fails, what was last read for it stands in, so one hiccup does not stop the check."""
    prs = []
    where = {"project": entry["project"], "repositoryId": entry["repository"]}
    base = "https://dev.azure.com/%s/%s/_git/%s/pullrequest/" % tuple(urllib.parse.quote(part) for part in (organization, entry["project"], entry["repository"]))
    lists = server.call_many([("repo_pull_request", dict(where, action="list", created_by_me=True, status=status, top=top))
                              for status, top in (("Active", 50), ("Completed", 10))]
                             + ([("repo_pull_request", dict(where, action="list", status="Active", top=OTHERS_TOP))] if others else []))
    for one in lists[:2]:
        if isinstance(one, Exception):
            raise one
    if others:
        # Someone else's pull request for a ticket you follow: read as yours are. A list that fails leaves them out.
        theirs = [] if isinstance(lists[2], Exception) else for_tickets(lists[2], others, {one["pullRequestId"] for one in lists[0] or []})
        lists = [list(lists[0] or []) + theirs, lists[1]]
    active = [one["pullRequestId"] for one in lists[0] or []]
    authors = {one["pullRequestId"]: one.get("createdBy") for one in lists[0] or []}
    more = server.call_many([call for number in active for call in (
        ("repo_pull_request", dict(where, action="get", pullRequestId=number)),
        ("repo_pull_request_thread", dict(where, action="list", pullRequestId=number, fullResponse=True)),
        ("pipelines_build", dict(builds_query(number), action="list", project=entry["project"])))])
    details = {}
    for index, number in enumerate(active):
        got, listed, builds = more[3 * index], more[3 * index + 1], more[3 * index + 2]
        # A build that cannot be read leaves the checks unsaid: the pull request is judged without them.
        checks, build_url = (None, None) if isinstance(builds, Exception) or not isinstance(builds, list) else build_state(builds)
        seen = AZURE_SEEN.get((organization, number))
        if isinstance(got, Exception) or isinstance(listed, Exception):
            if not seen:
                raise got if isinstance(got, Exception) else listed
        if isinstance(got, Exception):
            reviewers, conflicts = seen["reviewers"], seen["conflicts"]
        else:
            reviewers = got.get("reviewers") or []
            conflicts = number_or_name(got.get("mergeStatus"), {2: "conflicts"}) == "conflicts"
        said = seen["said"] if isinstance(listed, Exception) else open_threads(listed or [], authors.get(number) or (got.get("createdBy") if isinstance(got, dict) else None))
        details[number] = AZURE_SEEN[(organization, number)] = {"reviewers": reviewers, "conflicts": conflicts, "said": said,
                                                                "checks": checks, "build_url": build_url}
    for status, found in zip(("Active", "Completed"), lists):
        for one in found or []:
            number = one["pullRequestId"]
            threads, said, reviewers, conflicts, checks, build_url = None, [], [], False, None, None
            if status == "Active":
                reviewers, conflicts, said = details[number]["reviewers"], details[number]["conflicts"], details[number]["said"]
                checks, build_url = details[number]["checks"], details[number]["build_url"]
                threads = sum(1 for thread in said if not thread.get("answered"))
            prs.append({
                **author_of(one, None),
                "host": "azure", "id": number, "repo": entry["repository"], "title": one.get("title") or "",
                "branch": (one.get("sourceRefName") or "").replace("refs/heads/", ""), "url": base + str(number),
                "open": status == "Active", "draft": bool(one.get("isDraft")), "conflicts": conflicts, "checks": checks, "build_url": build_url,
                "open_threads": threads, "threads": said if status == "Active" else [],
                "reviewers": [{"name": (person.get("displayName") or "").split("\\")[-1], "vote": VOTES.get(person.get("vote"), "none")}
                              for person in reviewers],
                "created": one.get("creationDate"), "closed": one.get("closedDate"),
            })
    return prs


def azure_by_mcp(organization, project=None):
    return bool(mcp.azure_connected(organization)) and not azure_pat(project)


def author_of(one, me):
    """{"author": name} for a pull request someone else opened, else nothing. `me` is your Azure DevOps id; None when
    the list it came from was of your own."""
    by = one.get("createdBy") or {}
    if one.get("_theirs") or (me and by.get("id") and by.get("id") != me):
        return {"author": (by.get("displayName") or "someone").split("\\")[-1]}
    return {}


def read_azure(project, others=()):
    """Your open and recently completed pull requests, and the open ones someone else opened for a ticket in `others`
    (the tickets you added by hand and the ones your chats name)."""
    prs = []
    for entry in project.get("azure_devops") or []:
        organization = azure_organization(project, entry)
        if azure_by_mcp(organization, project.get("name")):
            try:
                with mcp.azure_kept(organization) as server:
                    prs += read_azure_mcp(server, organization, entry, others)
            except (mcp.Failed, KeyError, TypeError, AttributeError) as error:
                if "did not answer" in str(error):
                    # It is most likely waiting for a sign-in in the browser. Stop asking until the person connects again.
                    mcp.azure_mark(organization, False)
                    raise Unreadable("its MCP server did not answer, so it was disconnected: press Connect in Settings")
                raise Unreadable("its MCP server %s" % (error if isinstance(error, mcp.Failed) else "answered in a shape this does not know (%s)" % error))
            continue
        try:
            auth = azure_auth(project.get("name"))
        except Unreadable as error:
            raise Unreadable("not connected: %s" % error)
        base = "https://dev.azure.com/%s" % urllib.parse.quote(organization)
        signed_in = (organization, auth["Authorization"])
        if signed_in not in AZURE_ME:
            AZURE_ME[signed_in] = call(base + "/_apis/connectionData?api-version=7.1-preview", auth, tries=2).get("authenticatedUser", {}).get("id")
        me = AZURE_ME[signed_in]
        repo = "%s/%s/_apis/git/repositories/%s" % (base, urllib.parse.quote(entry["project"]), urllib.parse.quote(entry["repository"]))

        def fetch(url):
            try:
                return call(url, auth, tries=2)   # one request that fails once must not cost the whole refresh
            except Unreadable as error:
                return error
        # Every request of a stage goes out at once: both lists, then each open pull request's threads.
        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            lists = list(pool.map(fetch, ["%s/pullrequests?searchCriteria.creatorId=%s&searchCriteria.status=%s&$top=%d&api-version=7.1"
                                          % (repo, me, status, top) for status, top in (("active", 50), ("completed", 10))]
                                  + (["%s/pullrequests?searchCriteria.status=active&$top=%d&api-version=7.1" % (repo, OTHERS_TOP)] if others else [])))
            for one in lists[:2]:
                if isinstance(one, Exception):
                    raise one
            if others:
                # Someone else's pull request for a ticket you follow: read as yours are. A list that fails leaves them out.
                theirs = [] if isinstance(lists[2], Exception) else for_tickets(
                    lists[2].get("value"), others, {one["pullRequestId"] for one in lists[0].get("value") or []})
                lists = [dict(lists[0], value=list(lists[0].get("value") or []) + theirs), lists[1]]
            active = [one["pullRequestId"] for one in lists[0].get("value") or []]
            authors = {one["pullRequestId"]: one.get("createdBy") for one in lists[0].get("value") or []}
            listed_threads = dict(zip(active, pool.map(fetch, ["%s/pullRequests/%d/threads?api-version=7.1" % (repo, number) for number in active])))
            builds_url = "%s/%s/_apis/build/builds?%%s&api-version=7.1" % (base, urllib.parse.quote(entry["project"]))
            listed_builds = dict(zip(active, pool.map(fetch, [builds_url % urllib.parse.urlencode(
                {"branchName": query["branchName"], "queryOrder": "queueTimeDescending", "$top": query["top"]})
                for query in map(builds_query, active)])))
        for status, got in zip(("active", "completed"), lists):
            for one in got.get("value") or []:
                number = one["pullRequestId"]
                threads, said, checks, build_url = None, [], None, None
                if status == "active":
                    # A token without Build (Read) cannot see the builds: the checks are left unsaid.
                    builds = listed_builds[number]
                    if not isinstance(builds, Exception):
                        checks, build_url = build_state(builds.get("value"))
                    listed = listed_threads[number]
                    seen = AZURE_SEEN.get((organization, number))
                    if isinstance(listed, Exception):
                        if not seen:
                            raise listed
                        said = seen["said"]      # one pull request's threads failed: what was last read stands in
                    else:
                        said = open_threads(listed.get("value") or [], authors.get(number) or {"id": me})
                        AZURE_SEEN[(organization, number)] = {"said": said, "reviewers": None, "conflicts": None}
                    threads = sum(1 for thread in said if not thread.get("answered"))
                prs.append({
                    **author_of(one, me),
                    "host": "azure", "id": number, "repo": entry["repository"], "title": one.get("title") or "",
                    "branch": (one.get("sourceRefName") or "").replace("refs/heads/", ""),
                    "url": "%s/%s/_git/%s/pullrequest/%d" % (base, urllib.parse.quote(entry["project"]), urllib.parse.quote(entry["repository"]), number),
                    "open": status == "active", "draft": bool(one.get("isDraft")),
                    "conflicts": one.get("mergeStatus") == "conflicts", "checks": checks, "build_url": build_url,
                    "open_threads": threads, "threads": said,
                    "reviewers": [{"name": (person.get("displayName") or "").split("\\")[-1], "vote": VOTES.get(person.get("vote"), "none")}
                                  for person in one.get("reviewers") or []],
                    "created": one.get("creationDate"), "closed": one.get("closedDate"),
                })
    return prs


# ---- GitHub ----

GITHUB_REMOTE = re.compile(r"github\.com[:/]([^/]+)/([^/]+?)(?:\.git)?/?$")
GITHUB_AT_ONCE = 8          # how many `gh` commands one check runs at a time
GITHUB_MERGED = 30          # merged pull requests read per repository; releases with no ticket in their name take some

GITHUB_TOKEN_PAGE = "https://github.com/settings/tokens"


def github_env(project=None):
    """The environment `gh` runs in: with the project's own token, else as it is, signed in with `gh auth login`."""
    own = own_token("github", project)
    return dict(os.environ, GH_TOKEN=own, GITHUB_TOKEN=own) if own else None


def github_save_token(project, token):
    """Check a GitHub token, then save it for one project."""
    token = token_shape(token, "a GitHub token")
    try:
        who = call("https://api.github.com/user", {"Authorization": "Bearer " + token, "Accept": "application/vnd.github+json"})
    except Unreadable as error:
        if str(error).startswith(("answered 401", "answered 403")):
            raise Unreadable("GitHub did not accept that token, so it was not saved")
        raise Unreadable("GitHub %s, so it was not saved" % " ".join(str(error).split())[:120])
    if not who.get("login"):
        raise Unreadable("GitHub did not accept it, so it was not saved")
    mcp.keep(own_name("github", project), {"token": token, "login": who["login"]})


def read_github(project, repos, others=()):
    """Your open and recently merged pull requests, and the open ones someone else opened for a ticket in `others`."""
    prs = []
    if not project.get("github_owners"):
        return prs
    if not shutil.which("gh"):
        raise Unreadable("the `gh` command is not installed")
    env = github_env(project.get("name"))       # every gh call here is made as the project's own, when it has one
    here = {os.path.basename(repo) for repo in repos}
    owners = {owner.lower() for owner in project["github_owners"]}
    remotes = [(path, GITHUB_REMOTE.search((git_stage.git(path, "remote", "get-url", "origin") or "").strip())) for path in repos]
    remotes = [(path, found.groups()) for path, found in remotes if found and found.group(1).lower() in owners]

    def opened(owner):
        return json.loads(run(["gh", "search", "prs", "--author", "@me", "--state", "open", "--owner", owner,
                               "--limit", "30", "--json", "number,title,repository,url,isDraft,createdAt"], env=env) or "[]")

    def theirs(owner):
        # Open pull requests that name a ticket you follow, by anyone; yours are listed above. At most 20 ids a search.
        ids = sorted(others)[:20]
        if not ids:
            return []
        try:
            return json.loads(run(["gh", "search", "prs", " OR ".join(ids), "--state", "open", "--owner", owner, "--limit", "30",
                                   "--json", "number,title,repository,url,isDraft,createdAt,author"], env=env) or "[]")
        except Unreadable:
            return []       # the search failing leaves them out; your own pull requests stand

    def details(one):
        return json.loads(run(["gh", "pr", "view", one["url"], "--json",
                               "headRefName,reviewDecision,latestReviews,reviewRequests,statusCheckRollup,mergeable"], env=env))

    def merged(remote):
        # Read per repository: only that listing gives the branch, which is where most tickets are named.
        return json.loads(run(["gh", "pr", "list", "--repo", "%s/%s" % remote[1], "--author", "@me", "--state", "merged",
                               "--limit", str(GITHUB_MERGED), "--json", "number,title,url,headRefName,createdAt,closedAt"], env=env) or "[]")

    # The calls go out side by side: every list at once, then each open pull request's details.
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=GITHUB_AT_ONCE) as pool:
        merged_lists = pool.map(merged, remotes)
        open_ones = [one for listed in pool.map(opened, project["github_owners"]) for one in listed
                     if (one.get("repository") or {}).get("name") in here]
        if others:
            mine = {one["url"] for one in open_ones}
            for listed in pool.map(theirs, project["github_owners"]):
                found = [one for one in listed if (one.get("repository") or {}).get("name") in here and one["url"] not in mine]
                for one in for_tickets(found, others, set(), branch=lambda one: "", title=lambda one: one.get("title") or ""):
                    mine.add(one["url"])
                    open_ones.append(one)
        for one, more in zip(open_ones, pool.map(details, open_ones)):
            votes = {"APPROVED": "approved", "CHANGES_REQUESTED": "rejected"}
            reviewers = [{"name": (review.get("author") or {}).get("login"), "vote": votes.get(review.get("state"), "none")}
                         for review in more.get("latestReviews") or []]
            reviewers += [{"name": asked.get("login") or asked.get("name") or asked.get("slug"), "vote": "none"}
                          for asked in more.get("reviewRequests") or []]
            checks, build_url = github_build_state(more.get("statusCheckRollup"), one["url"])
            prs.append({
                **({"author": (one.get("author") or {}).get("login") or "someone"} if one.get("_theirs") else {}),
                "host": "github", "id": one["number"], "repo": one["repository"]["name"], "title": one.get("title") or "",
                "branch": more.get("headRefName") or "", "url": one["url"], "open": True,
                "draft": bool(one.get("isDraft")), "conflicts": more.get("mergeable") == "CONFLICTING",
                "checks": checks, "build_url": build_url,
                "open_threads": None, "reviewers": reviewers, "created": one.get("createdAt"), "closed": None,
            })
        # What merged lately, so a ticket keeps its pull request after the merge, as the Azure DevOps ones do.
        for (path, _), listed in zip(remotes, merged_lists):
            for one in listed:
                prs.append({
                    "host": "github", "id": one["number"], "repo": os.path.basename(path), "title": one.get("title") or "",
                    "branch": one.get("headRefName") or "", "url": one["url"], "open": False, "draft": False,
                    "conflicts": False, "checks": None, "open_threads": None, "reviewers": [],
                    "created": one.get("createdAt"), "closed": one.get("closedAt"),
                })
    return prs


# ---- git ----

def read_git(project, ids, fetch=True):
    out = run([sys.executable, os.path.join(HERE, "gather.py"), "--project", project["name"]] + ([] if fetch else ["--no-fetch"]) + sorted(ids),
              timeout=300)
    return json.loads(out)


# ---- What is said about a ticket elsewhere: Slack messages and Wispr Flow meetings ----
# Both are read through their MCP servers, by searching for each open ticket's id. Neither is needed to judge a
# ticket: what they say is shown with it and given to the agent, and a check that cannot read them goes on without.
# A ticket is searched again only after TALK_EVERY, and a check asks at most TALK_PER_CHECK, so a busy board does
# not run into either server's limits.

TALKERS = {"slack": "Slack", "wispr": "Wispr Flow"}
TALK_FIELDS = {"slack": "slack", "wispr": "meetings"}     # the field each one fills on a ticket
TALK_DAYS = 14
TALK_EVERY = 10 * 60
TALK_PER_CHECK = 10
TALK_SHOWN = 5
TALK_TICKETS = 40
SLACK_HOW = "https://api.slack.com/apps"
SLACK_SEARCH = "slack_search_public_and_private"
SLACK_MENTION = re.compile(r"@(U[A-Z0-9]{6,})\b")      # a mention whose name Slack's answer did not give
# Reactions others put on a message of yours that names a ticket. Some say how it stands: an hourglass, a spinner or
# eyes on "can you review this?" mean they are on it, a check that they are done. Read only on your own messages,
# with the Slack app's reactions:read scope; a token made before it had that scope goes on without them.
SLACK_REACTIONS = "slack_get_reactions"
SLACK_REACTIONS_PER_CHECK = 15
SLACK_REPLIES_PER_CHECK = 5  # conversations asked what you wrote in them, to find your reply to a message there
SLACK_AT_ONCE = 5           # how many requests one check has out to Slack at a time
SLACK_ON_IT = re.compile(r"^(loading|spinner|spinning|eyes|eyes[_-].*|.*[_-]eyes|hourglass|hourglass_flowing_sand|looking|reviewing|"
                         r"in[_-]progress|in[_-]review|working[_-]on[_-]it|on[_-]it|wip|construction|loading[_-].*|.*[_-]loading)$")
SLACK_DONE = re.compile(r"^(white_check_mark|heavy_check_mark|ballot_box_with_check|check|done|approved|merged|lgtm|shipit|"
                        r"green[_-]?check.*|.*[_-]done|approve.*)$")


def slack_save_token(token, project=None):
    """Check a Slack user token against Slack's MCP server, then save it, shared or for one project only."""
    token = token_shape(token, "a Slack user token")
    if token.startswith("xoxb-"):
        raise Unreadable("that is a bot token (xoxb-). Slack's MCP server reads as a person: copy the User OAuth Token, which starts with xoxp-")
    if not token.startswith("xoxp-"):
        raise Unreadable("that does not look like a Slack user token, which starts with xoxp-")
    yesterday = (utc_now() - datetime.timedelta(days=1)).strftime("%Y-%m-%d")
    try:
        server = mcp.slack(token)
        me = slack_me(server)
        server.call(SLACK_SEARCH, {"filters": "after:%s" % yesterday, "limit": 1, "include_context": False, "content_types": "messages",
                                   "natural_language_query": "", "response_format": "concise"})
    except mcp.SignIn:
        raise Unreadable("Slack did not accept that token (it may be wrong, revoked, or from an app that is not installed), so it was not saved")
    except mcp.Failed as error:
        raise Unreadable("Slack's MCP server did not accept it (%s), so it was not saved" % error)
    mcp.keep(own_name("slack", project) if project else "slack", {"token": token, "me": me, "connected_at": utc_now().strftime("%Y-%m-%dT%H:%M:%SZ")})
    talk_forget_found("slack", project)


def slack_sign_in(project=None):
    """The Slack token a project is searched with, and whose it is: the project's own, else the shared one."""
    for name in ([own_name("slack", project)] if project else []) + ["slack"]:
        saved = mcp.stored(name)
        if isinstance(saved, dict) and (saved.get("token") or "").strip():
            return saved
    return {}


def talk_forget_found(source, project=None):
    """Drop what was found with an earlier sign-in, so the next check searches again with the new one: one project's,
    or every project's when the shared sign-in changed."""
    try:
        names = os.listdir(paths.CACHE)
    except OSError:
        return
    for name in names:
        mine = (name == "%s-%s.json" % (source, project)) if project else (name.startswith(source + "-") and name.endswith(".json"))
        if mine:
            try:
                os.remove(os.path.join(paths.CACHE, name))
            except OSError:
                pass


def slack_me(server):
    """The signed-in person's Slack user id, which Slack's server writes into its search tool's description."""
    for tool in server.tools():
        found = re.search(r"user_id is (U[A-Z0-9]+)", str(tool.get("description") or ""))
        if found:
            return found.group(1)
    return None


def slack_text(text, known):
    """A Slack message's words as a person reads them: links by their label, mentions by name, without code fences
    and the private-use glyphs a pasted terminal prompt brings along (Powerline arrows, Nerd Font icons)."""
    text = re.sub(r"<([a-z][a-z0-9+.-]*:[^|>\s]+)\|([^>]+)>", r"\2", text)
    text = re.sub(r"<([a-z][a-z0-9+.-]*:[^|>\s]+)>", r"\1", text)
    text = text.replace("```", " ")
    text = re.sub(r"[\ue000-\uf8ff]", " ", text)
    text = re.sub(r"<@(\w+)(?:\|([^>]+))?>", lambda found: "@" + (found.group(2) or known.get(found.group(1)) or found.group(1)), text)
    text = re.sub(r"<#\w+\|([^>]*)>", r"#\1", text)
    text = re.sub(r"<!(here|channel|everyone)[^>]*>", r"@\1", text)
    return text.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")


def about_ticket(text, ticket_id, limit=200):
    """The line of a text that names the ticket, cut to about `limit` characters around the id. Empty when none does."""
    pattern = re.compile(r"(?<![A-Za-z0-9])%s(?!\d)" % re.escape(ticket_id), re.IGNORECASE)
    for line in (text or "").splitlines():
        found = pattern.search(line)
        if not found:
            continue
        line = " ".join(re.sub(r"^\s*([>•*-]|\d+\.)\s+", "", line).split())
        found = pattern.search(line)
        if len(line) > limit and found and found.start() > limit - 60:
            line = "…" + line[max(0, found.start() - 40):].split(" ", 1)[-1]
        return short(line, limit)
    return ""


def slack_results(text, ticket_id, me, known):
    """The messages in one answer of Slack's search tool, which is Markdown written for an agent: a block per message."""
    found = []
    for block in re.split(r"^#+ Result \d+ of \d+[ \t]*$", text, flags=re.MULTILINE)[1:]:
        def field(name):
            got = re.search(r"^%s:[ \t]*(.*)$" % name, block, re.MULTILINE)
            return got.group(1).strip() if got else ""
        for name, person in re.findall(r"([^,(]+?)\s*\(ID: (U\w+)\)", field("Participants")):
            known.setdefault(person, name.strip())
        sender = re.match(r"(.*?)\s*\(ID: (\w+)\)", field("From"))
        person = sender.group(2) if sender else None
        if sender and sender.group(1).strip() and person:
            known.setdefault(person, sender.group(1).strip())
        channel = re.match(r"(.*?)\s*\(ID: (\w+)\)", field("Channel"))
        where = channel.group(1).strip() if channel else ""
        if where == "DM":
            others = [name.strip() for name, one in re.findall(r"([^,(]+?)\s*\(ID: (U\w+)\)", field("Participants")) if one != me]
            where = "a DM with %s" % names(others) if others else "a DM"
        elif where == "Group DM":
            where = "a group DM"
        stamp = field("Message_ts")
        try:
            at = datetime.datetime.fromtimestamp(float(stamp), datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except ValueError:
            continue
        link = re.search(r"\((https://[^)\s]+)\)", field("Permalink"))
        body = block.split("\nText:", 1)[1] if "\nText:" in block else ""
        body = "\n".join(re.sub(r"^>[ \t]?", "", line) for line in re.split(r"\n-{3,}[ \t]*(?:\n|$)", body, 1)[0].strip().splitlines())
        words = slack_text(body, known)
        one = {"at": at, "by": person, "me": bool(me) and person == me, "where": where,
               "text": about_ticket(words, ticket_id) or short(" ".join(words.split()), 200) if ticket_id else words,
               "url": link.group(1) if link else None}
        # Where it is, to read the reactions on a message of yours: the conversation and thread, to tell whether you
        # replied there, and whether it names you.
        thread = re.search(r"thread_ts=([0-9.]+)", field("Permalink"))
        one.update(channel=channel.group(2) if channel else None, kind=channel.group(1).strip() if channel else "",
                   ts=stamp, thread=thread.group(1) if thread else stamp,
                   names_me=bool(me) and ("<@%s" % me in body or "@%s" % me in body
                                          or bool(known.get(me)) and "@" + known[me] in words))
        found.append(one)
    return found


def slack_find(server, ticket_id, since, me, known):
    got = server.call(SLACK_SEARCH, {"keywords": ['"%s"' % ticket_id], "after": str(int(since)), "limit": 10, "sort": "timestamp",
                                     "content_types": "messages", "include_context": False, "include_bots": False,
                                     "natural_language_query": ""})
    if not isinstance(got, dict) or not isinstance(got.get("results"), str):
        raise mcp.Failed("its search answered in a shape this does not know")
    return slack_results(got["results"], ticket_id, me, known)


def slack_mine(server, channel, since, me, known):
    """What you wrote in one conversation since a time, as slack_results gives it, with each message's whole text."""
    got = server.call(SLACK_SEARCH, {"query": "from:me in:<#%s>" % channel, "after": str(int(since)), "limit": 20, "sort": "timestamp",
                                     "content_types": "messages", "include_context": False, "include_bots": False})
    if not isinstance(got, dict) or not isinstance(got.get("results"), str):
        raise mcp.Failed("its search answered in a shape this does not know")
    return slack_results(got["results"], None, me, known)


def slack_reply(message, mine):
    """Your reply to someone's Slack message, from what you wrote in its conversation (`mine`): the first thing you
    wrote after it, in the DM it is in, or in its own thread anywhere else. None while you have not."""
    after_it = [one for one in mine
                if float(one["ts"]) > float(message["ts"]) and (message.get("kind") == "DM" or one.get("thread") == message.get("thread"))]
    if not after_it:
        return None
    first = min(after_it, key=lambda one: float(one["ts"]))
    return {"at": first["at"], "text": short(" ".join((first.get("text") or "").split()), 300), "url": first.get("url")}


def slack_reaction_kind(emoji):
    """"on_it" for a reaction that says someone is working on it, "done" for one that says they finished, else None."""
    emoji = (emoji or "").lower().split("::", 1)[0]
    return "on_it" if SLACK_ON_IT.match(emoji) else "done" if SLACK_DONE.match(emoji) else None


def slack_reaction_list(text, me, known):
    """The reactions in an answer of Slack's reactions tool, whose lines read `:emoji: × 2 — Name (U123), Name (U456)`:
    [{"emoji", "by": names, "kind"}], leaving out your own."""
    found = []
    for line in (text or "").splitlines():
        got = re.match(r"^\s*:([^:\s]+(?:::[^:\s]+)?):\s*[×x]\s*\d+\s*[—-]+\s*(.*)$", line)
        if not got:
            continue
        people = []
        for name, person in re.findall(r"([^,(]+?)\s*\((?:ID:\s*)?(U\w+)\)", got.group(2)):
            if person == me:
                continue
            name = name.strip()
            if name:
                known.setdefault(person, name)
            people.append(known.get(person) or name or person)
        if people:
            found.append({"emoji": got.group(1), "by": people, "kind": slack_reaction_kind(got.group(1))})
    return found


def slack_reactions(server, message, me, known):
    got = server.call(SLACK_REACTIONS, {"channel_id": message["channel"], "message_ts": message["ts"]})
    text = str(got.get("result") or "") if isinstance(got, dict) else ""
    return slack_reaction_list(text, me, known)


def slack_name(server, person):
    """A person's name from their Slack profile, whose first line is `handle (Real Name)`."""
    got = server.call("slack_read_user_profile", {"user_id": person, "response_format": "concise"})
    first = (str(got.get("result") or "") if isinstance(got, dict) else "").strip().splitlines()
    named = re.match(r"^\S+ \((.+)\)$", first[0]) if first else None
    return (named.group(1) if named else first[0] if first else "").strip() or None


def wispr_find(server, ticket_id, since, me, known):
    """The meetings whose title, summary or notes name the ticket. Wispr Flow matches part of a word, so a meeting
    that shows only a longer id (ABC-12 for ABC-1) is left out."""
    got = server.call("search_meetings", {"query": ticket_id, "field": "both", "limit": 10,
                                          "since": datetime.datetime.fromtimestamp(since, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")})
    if not isinstance(got, dict) or not isinstance(got.get("meetings"), list):
        raise mcp.Failed("its search answered in a shape this does not know")
    exact = re.compile(r"(?<![A-Za-z0-9])%s(?!\d)" % re.escape(ticket_id), re.IGNORECASE)
    longer = re.compile(r"(?<![A-Za-z0-9])%s\d" % re.escape(ticket_id), re.IGNORECASE)
    found = []
    for one in got["meetings"]:
        if not isinstance(one, dict):
            continue
        shown = "%s\n%s" % (one.get("title") or "", one.get("content_excerpt") or "")
        if longer.search(shown) and not exact.search(shown):
            continue
        link = one.get("share_link") if str(one.get("share_link") or "").startswith("https://") else None
        meeting = {"at": one.get("start") or one.get("modified_at"), "title": short(one.get("title") or "A meeting", 120),
                   "text": about_ticket(one.get("content_excerpt"), ticket_id), "url": link,
                   "shared_by": (one.get("owner") or {}).get("name") if one.get("shared") and isinstance(one.get("owner"), dict) else None}
        found.append({key: value for key, value in meeting.items() if value})
    return found


def wispr_sign_in(project=None):
    """The name Wispr Flow's sign-in is kept under for a project: its own, else the shared one."""
    return own_name("wispr", project) if project and mcp.connected(own_name("wispr", project)) else "wispr"


def talk_connected(source, project=None):
    return bool(slack_sign_in(project)) if source == "slack" else mcp.connected(wispr_sign_in(project))


def talk_off(project):
    """The talk sources a project has turned off for itself, though they are connected."""
    off = (project or {}).get("talk_off") if isinstance(project, dict) else None
    return {key for key in off if key in TALKERS} if isinstance(off, list) else set()


def read_talk(source, project, ids):
    """What Slack (`source` "slack") or Wispr Flow ("wispr") says about each ticket in `ids`: ticket id -> the newest
    messages or meetings that name it, newest first. Each ticket's answer is kept, and asked again after TALK_EVERY."""
    cache_file = os.path.join(paths.CACHE, "%s-%s.json" % (source, project["name"]))
    try:
        with open(cache_file) as handle:
            cache = json.load(handle)
    except (OSError, ValueError):
        cache = {}
    kept, known = cache.get("tickets") or {}, cache.get("names") or {}
    now = time.time()
    due = sorted((ticket_id for ticket_id in ids if now - (kept.get(ticket_id) or {}).get("at", 0) > TALK_EVERY),
                 key=lambda ticket_id: (kept.get(ticket_id) or {}).get("at", 0))[:TALK_PER_CHECK]
    if due:
        since = now - TALK_DAYS * 86400
        try:
            server = mcp.slack(slack_sign_in(project["name"]).get("token")) if source == "slack" else mcp.signed_in(wispr_sign_in(project["name"]), mcp.WISPR_URL)
            me = slack_sign_in(project["name"]).get("me") if source == "slack" else None
            find = slack_find if source == "slack" else wispr_find

            def ask(ticket_id):
                try:
                    return find(server, ticket_id, since, me, known)
                except mcp.Failed as error:
                    return error

            at_once = SLACK_AT_ONCE if source == "slack" else 2
            with concurrent.futures.ThreadPoolExecutor(max_workers=at_once) as pool:
                answers = list(pool.map(ask, due))
            failed = [one for one in answers if isinstance(one, mcp.Failed)]
            if failed and len(failed) == len(answers):
                raise failed[0]
            for ticket_id, answer in zip(due, answers):
                if not isinstance(answer, mcp.Failed):      # one that failed keeps what it said, and is asked again next check
                    # A reply of yours, once found, is kept: the message it answers stays answered.
                    replies = {(one.get("channel"), one.get("ts")): one["reply"]
                               for one in (kept.get(ticket_id) or {}).get("found") or [] if one.get("reply")}
                    found = sorted(answer, key=lambda one: one.get("at") or "", reverse=True)[:TALK_SHOWN]
                    for one in found:
                        if (one.get("channel"), one.get("ts")) in replies:
                            one["reply"] = replies[(one.get("channel"), one.get("ts"))]
                    kept[ticket_id] = {"at": now, "found": found}
            if source == "slack":
                # Reactions on your own messages about the tickets just searched: someone may be on it, or done.
                mine = [one for ticket_id in due for one in (kept.get(ticket_id) or {}).get("found") or []
                        if one.get("me") and one.get("channel") and one.get("ts")][:SLACK_REACTIONS_PER_CHECK]

                def quietly(work):
                    def go(given):
                        try:
                            return work(given)
                        except mcp.Failed as error:
                            return error
                    return go

                with concurrent.futures.ThreadPoolExecutor(max_workers=SLACK_AT_ONCE) as pool:
                    reacted = list(pool.map(quietly(lambda one: slack_reactions(server, one, me, known)), mine))
                for one, reactions in zip(mine, reacted):
                    if isinstance(reactions, mcp.SignIn):
                        raise reactions
                    if isinstance(reactions, mcp.Failed):
                        continue              # most likely a token without reactions:read: the message stays as it is
                    if reactions:
                        one["reactions"] = reactions
                    else:
                        one.pop("reactions", None)
                # Whether you answered: a message from someone else, in a DM with you or naming you, is answered once you
                # wrote after it in that DM, or in its thread. One search per conversation says what you wrote there.
                open_ones = [one for ticket_id in due for one in (kept.get(ticket_id) or {}).get("found") or []
                             if me and not one.get("me") and not one.get("reply") and one.get("channel") and one.get("ts")
                             and (one.get("kind") == "DM" or one.get("names_me"))]
                places = sorted({one["channel"] for one in open_ones})[:SLACK_REPLIES_PER_CHECK]
                oldest = {place: min(float(one["ts"]) for one in open_ones if one["channel"] == place) for place in places}
                with concurrent.futures.ThreadPoolExecutor(max_workers=SLACK_AT_ONCE) as pool:
                    wrote = dict(zip(places, pool.map(quietly(lambda place: slack_mine(server, place, oldest[place], me, known)), places)))
                for one in open_ones:
                    mine_there = wrote.get(one["channel"])
                    if isinstance(mine_there, mcp.SignIn):
                        raise mine_there
                    if isinstance(mine_there, list):       # a search that failed leaves the message as it is, to ask again
                        reply = slack_reply(one, mine_there)
                        if reply:
                            one["reply"] = reply
                # Who wrote or is mentioned, where Slack's answer gave only an id: asked of their profile, a few each check.
                unknown = sorted({person for entry in kept.values() for one in entry.get("found") or []
                                  for person in [one.get("by")] + SLACK_MENTION.findall(one.get("text") or "")
                                  if person and person not in known and person != me})[:5]
                with concurrent.futures.ThreadPoolExecutor(max_workers=SLACK_AT_ONCE) as pool:
                    named_now = list(pool.map(quietly(lambda person: slack_name(server, person)), unknown))
                for person, name in zip(unknown, named_now):
                    if isinstance(name, mcp.SignIn):
                        raise name
                    if name and not isinstance(name, mcp.Failed):
                        known[person] = name
        except mcp.SignIn as error:
            raise Unreadable("%s (Settings, or `tickets connect %s`)" % (error, source))
        except mcp.Failed as error:
            raise Unreadable("its MCP server %s" % error)
        os.makedirs(paths.CACHE, exist_ok=True)
        with open(cache_file, "w") as handle:
            json.dump({"tickets": {key: value for key, value in kept.items() if key in ids or now - value.get("at", 0) < 86400},
                       "names": known}, handle)
    me = slack_sign_in(project["name"]).get("me") if source == "slack" else None
    said = {}
    for ticket_id in ids:
        found = [dict(one) for one in (kept.get(ticket_id) or {}).get("found") or []]
        for one in found:
            if source == "slack":
                one["by"] = "you" if one.get("me") else known.get(one.get("by")) or "someone"
                one["text"] = SLACK_MENTION.sub(lambda got: "@" + ("you" if got.group(1) == me else known.get(got.group(1), got.group(1))),
                                                one.get("text") or "")
                for key in ("me", "channel", "ts", "kind", "thread", "names_me"):
                    one.pop(key, None)
        if found:
            said[ticket_id] = found
    return said


def talk_tickets(issues, before):
    """The tickets worth searching for: open ones that are the person's, or on the board for a chat of theirs."""
    wanted = [ticket_id for ticket_id, issue in issues.items()
              if (issue.get("mine") or issue.get("by_chat")) and issue.get("state_type") not in ("completed", "canceled")
              and ((before.get(ticket_id) or {}).get("move") != "done" or issue.get("known", True))]
    return sorted(wanted, key=lambda ticket_id: (before.get(ticket_id) or {}).get("move") != "mine")[:TALK_TICKETS]


def slack_asks(project):
    """Slack messages that ask something of you about a ticket you are not assigned: ticket id -> the latest one, shaped
    as a mention (`where` "slack"). A message counts when it is someone else's, names a ticket with one of the
    project's prefixes, and is a DM to you or names you with @; only the first ticket it names is the one asked about.
    `replied` says whether you wrote in that DM, or that thread, after it. Searched at most every TALK_EVERY."""
    prefixes = [prefix.upper() for prefix in project.get("ticket_prefixes") or []]
    sign_in = slack_sign_in(project["name"])
    me = sign_in.get("me")
    if not prefixes or not me:
        return {}
    cache_file = os.path.join(paths.CACHE, "slack-asks-%s.json" % project["name"])
    try:
        with open(cache_file) as handle:
            cache = json.load(handle)
    except (OSError, ValueError):
        cache = {}
    now = time.time()
    if now - cache.get("at", 0) > TALK_EVERY or cache.get("prefixes") != prefixes:
        since = int(now - MENTION_DAYS * 86400)
        known = {}
        try:
            server = mcp.slack(sign_in.get("token"))

            def search(query):
                got = server.call(SLACK_SEARCH, {"query": query, "after": str(since), "limit": 20, "sort": "timestamp",
                                                 "content_types": "messages", "include_context": False, "include_bots": False})
                if not isinstance(got, dict) or not isinstance(got.get("results"), str):
                    raise mcp.Failed("its search answered in a shape this does not know")
                return slack_results(got["results"], None, me, known)

            queries = ["to:me %s" % prefix for prefix in prefixes] + ["<@%s> %s" % (me, prefix) for prefix in prefixes]
            with concurrent.futures.ThreadPoolExecutor(max_workers=SLACK_AT_ONCE) as pool:
                answers = list(pool.map(search, queries))
            ticket = re.compile(r"(?<![A-Za-z0-9])(%s)-(\d+)(?!\d)" % "|".join(map(re.escape, prefixes)), re.IGNORECASE)
            found, where = {}, {}
            for one in [message for answer in answers for message in answer]:
                if one["me"] or not one["channel"] or not (one["kind"] == "DM" or one["names_me"]):
                    continue
                first = ticket.search(one["text"])
                if not first:
                    continue
                ticket_id = "%s-%s" % (first.group(1).upper(), first.group(2))
                if ticket_id in found and not after(one["at"], found[ticket_id]["at"]):
                    continue
                key = "%s/%s" % (one["channel"], one["ts"])
                found[ticket_id] = {"at": one["at"], "by": known.get(one["by"]) or "someone", "where": "slack", "place": one["where"],
                                    "text": one["text"].strip()[:600], "url": one["url"], "key": key,
                                    "replied": key in (cache.get("replied") or [])}
                where[key] = one

            def replied(key):
                # A DM is one conversation; in a channel or a group, only a reply in the message's own thread answers it.
                one = where[key]
                return bool(one["channel"]) and slack_reply(one, slack_mine(server, one["channel"], since, me, known)) is not None

            # Whether you replied is asked of the newest few each time; a reply, once seen, is kept.
            unknown = sorted((ask["key"] for ask in found.values() if not ask["replied"]),
                             key=lambda key: where[key]["ts"], reverse=True)[:TALK_PER_CHECK]
            with concurrent.futures.ThreadPoolExecutor(max_workers=SLACK_AT_ONCE) as pool:
                answered_now = {key for key, yes in zip(unknown, pool.map(replied, unknown)) if yes}
            for ask in found.values():
                ask["replied"] = ask["replied"] or ask["key"] in answered_now
        except mcp.SignIn as error:
            raise Unreadable("%s (Settings, or `tickets connect slack`)" % error)
        except mcp.Failed as error:
            raise Unreadable("its MCP server %s" % error)
        cache = {"at": now, "prefixes": prefixes, "asks": found,
                 "replied": sorted(ask["key"] for ask in found.values() if ask["replied"])}
        os.makedirs(paths.CACHE, exist_ok=True)
        with open(cache_file, "w") as handle:
            json.dump(cache, handle)
    return cache.get("asks") or {}


def asks_now(asks):
    """The Slack asks, which a tracker's reader is given as they are or as something to call for them: the search
    for them runs beside the tracker's own first requests, and is waited for only here."""
    return asks() if callable(asks) else asks


def with_asks(mentions, asks, wanted):
    """Linear's or Jira's mentions of you, with the Slack asks added: the latest one per ticket wins."""
    for ticket_id, ask in (asks_now(asks) or {}).items():
        if wanted and ticket_id.split("-")[0] not in wanted:
            continue
        if ticket_id not in mentions or after(ask["at"], mentions[ticket_id]["at"]):
            mentions[ticket_id] = ask
    return mentions


# ---- the rules ----

def where_said(issue):
    """The tracker a ticket's status comes from, by name, for the words: Linear unless the project reads another."""
    return issue.get("tracker") or "Linear"


def from_before(ticket_id, before):
    """A ticket as the last check knew it, for when its tracker cannot be read."""
    return {"id": ticket_id, "title": before.get("title") or ticket_id, "url": before.get("url"),
            "priority": before.get("priority"), "created": before.get("created"), "updated": None,
            "state_name": before.get("linear_status"), "state_type": None, "parent": before.get("parent"),
            "cycle": False, "mine": before.get("mine") is not False, "owner": None, "comments": [],
            "blocked_by": [], "blocks": [], "known": False, "by_chat": bool(before.get("by_chat")),
            "by_mention": bool(before.get("by_mention")), "labels": list(before.get("labels") or [])}


def main_row(rows):
    order = {"review": 0, "building": 1, "plan": 2, "production": 3, "staging": 4, "merged": 5}
    rows = sorted(rows, key=lambda row: order.get(row.get("stage"), 9))
    return rows[0] if rows else None


# ---- reading comments without a model ----

MENTION = re.compile(r"(?<![\w.@])@([A-Za-z0-9][A-Za-z0-9._-]*[A-Za-z0-9]|[A-Za-z0-9])")
# Thanks that close your part of a ticket ("Thanks for checking @sam"), when nothing is asked back.
THANKS = re.compile(r"\b(thanks|thank you|thx|many thanks|much appreciated|appreciate it|cheers)\b", re.IGNORECASE)
APPROVES = re.compile(r"\b(lgtm|looks good|looks great|approved?|go ahead|ship it|sounds good|good to go)\b|^\s*(👍|✅)\s*$", re.IGNORECASE)
# "I'll deploy this in the morning": a promise to deploy or release, by the person who wrote it.
PROMISES_DEPLOY = re.compile(r"\b(i|we)(['’]ll| will| can| have to| need to| am going to|['’]m going to| are going to|['’]re going to| plan to)\b"
                             r"[^.!?\n]{0,60}\b(deploy|releas|roll(ing)? (it |this |that )?out|ship(ping)? (it|this|that))", re.IGNORECASE)
MENTIONS_PR = re.compile(r"\b(PR|pull request)\b|pullrequest/\d+|/pull/\d+", re.IGNORECASE)
TAG = re.compile(r"^\s*\[[^\]]{1,15}\]\s*:?\s*")
# "@Dana Lee could you…": a mention written as the person's full name.
FULL_NAME = re.compile(r"(?<![\w.@])@([A-Z][a-zà-ž'’-]+) ([A-Z][a-zà-ž'’-]+)")
NOT_A_SURNAME = {"can", "could", "would", "will", "please", "thanks", "thank", "do", "does", "is", "are",
                 "what", "when", "why", "how", "i", "we", "the", "any", "just", "fyi", "ok", "hi", "hey"}
# "CC: @x", "cc @x and @y": copying someone in, not asking them.
CC = re.compile(r"\s*\(?cc\b", re.IGNORECASE)
# "Ignore my last comment": what the person wrote just before no longer stands.
RETRACTS = re.compile(r"\b(ignore|disregard|scratch|forget|never ?mind)\b[^.!?\n]{0,20}\b(my|the) (last|previous|above|earlier) "
                      r"(comment|message|question|note)", re.IGNORECASE)


def unaccented(text):
    """A text with its accents taken off its letters: a handle is written `zoe`, the name `Zoë`."""
    return "".join(letter for letter in unicodedata.normalize("NFKD", text) if not unicodedata.combining(letter))


def handles(name):
    """The @-handles a person's display name is likely written as: `First Last` → first.last, firstlast, first_last."""
    words = re.findall(r"[a-z0-9]+", unaccented(name or "").lower())
    if not words:
        return set()
    return {".".join(words), "".join(words), "_".join(words), "-".join(words)}


def people_from(issues, prs, me, talk=None):
    """Who the comments may mention, as handle → display name, from every name the facts hold."""
    found = {}
    names = [me] + [issue.get("owner") for issue in issues.values()]
    names += [comment.get("by") for issue in issues.values() for comment in issue.get("comments") or []]
    names += [issue["mention"]["by"] for issue in issues.values() if issue.get("mention")]
    names += [person.get("name") for pr in prs for person in pr.get("reviewers") or []]
    # Who wrote about a ticket in Slack is often who a comment on it mentions.
    names += [message.get("by") for said in ((talk or {}).get("slack") or {}).values() for message in said or []
              if isinstance(message, dict) and message.get("by") != "you"]
    for name in names:
        if name and " " in name.strip():
            for handle in handles(name):
                found.setdefault(handle, name.strip())
    return found


@functools.lru_cache(maxsize=4096)
def plain(text):
    """A comment's words: no code, images, links or Markdown marks. Kept per text, since every rule that reads a
    comment starts here."""
    text = re.sub(r"```.*?```", " ", text or "", flags=re.DOTALL)
    text = re.sub(r"</?[a-z][a-z0-9-]*\b[^>]*>", " ", text)       # <user id="…" notify />, <linear-image>: Linear's own tags
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"(^|\s)[>#*-]+\s", r"\1", text)
    text = re.sub(r"\*\*|__|~~", "", text)
    return " ".join(text.split())


def asks(text):
    """True when a text asks something: a `?` that ends a word. One inside an address or code
    (`/posts?page=1`, `a?.b`) is not a question."""
    return bool(re.search(r"\?(?![\w=&/.\[{%])", text or ""))


def named(text, people):
    """The names a text @-mentions written out in full, as `@First Last`: the known ones, then any other
    capitalised pair, since a tracker writes a mention of someone the facts never named that way too."""
    lowered = text.lower()
    out = [name for name in sorted(set(people.values()), key=len, reverse=True) if "@" + name.lower() in lowered]
    for first, last in FULL_NAME.findall(text):
        name = "%s %s" % (first, last)
        if last.lower() not in NOT_A_SURNAME and not any(name.lower() in one.lower() for one in out):
            out.append(name)
    return out


def own_handles(name):
    """Every way a person may be written after an @: their handles, and their name as it is."""
    return handles(name) | ({name.lower()} if name else set())


def mention_handles(text, people):
    """The handles a plain text @-mentions: the ones written as handles, and those of the people named in full."""
    found = {handle.lower().rstrip(".") for handle in MENTION.findall(text)}
    return found | {handle for name in named(text, people) for handle in handles(name)}


def asked(comment, people, me=None):
    """The people a comment asks something of: who it @-mentions, leaving out those only copied in (`CC: @x`)."""
    sentences = re.split(r"(?<=[.!?])\s", plain(comment["text"]))
    return mentioned({"text": " ".join(one for one in sentences if not CC.match(one))}, people, me)


def same_person(one, other):
    """True when two names, or a name and a handle, are likely the same person: `Dana Lee` and `dana.lee`."""
    return bool(own_handles(one) & own_handles(other))


def my_ask(comments, people, me=None):
    """What the person asked on the ticket that still waits for its answer: the comment, and whom it asks.

    A question (an @-mention and a `?`) stays open until everyone it asks has commented after it: a comment
    by someone else in between does not answer for them. With no open question, a comment that only mentions
    someone counts while it is among the comments the person wrote last, with no one writing after. The
    latest wins. A comment that only copies someone in (`CC: @x`) asks no one, and "ignore my last comment"
    takes the person's comment before it out."""
    found, later, retracted = [], [], False
    for comment in reversed(comments or []):
        if not comment["me"]:
            later.append(comment["by"])
            continue
        if retracted:
            retracted = False
            continue
        text = plain(comment["text"])
        retracted = bool(RETRACTS.search(text))
        who = [name for name in asked(comment, people, me) if not any(same_person(name, by) for by in later)]
        if who and (asks(text) or not later):
            found.append((comment, who, asks(text)))
    for wants in (True, False):
        for comment, who, question in found:
            if question or not wants:
                return comment, who
    return None, []


def mentioned(comment, people, me=None):
    """The people a comment @-mentions, by name where it is known, leaving out the person themself."""
    mine = own_handles(me)
    text = plain(comment["text"])
    full = named(text, people)
    out = [name for name in full if not handles(name) & mine]
    for name in full:
        text = re.sub("@" + re.escape(name), " ", text, flags=re.IGNORECASE)
    for handle in MENTION.findall(text):
        handle = handle.lower().rstrip(".")
        if handle in mine:
            continue
        name = people.get(handle) or handle
        if name not in out:
            out.append(name)
    return out


def excerpt(comment, people, limit=100, whole=False):
    """The first sentence of a comment (all of it with `whole`), mentions written as names, cut to about `limit` characters."""
    text = plain(comment["text"])
    full = named(text, people)
    while True:
        # Who it is addressed to is said elsewhere: drop the mentions it opens with.
        lead = next((name for name in full if text.lower().startswith("@" + name.lower())), None)
        found = None if lead else MENTION.match(text)
        if not lead and not found:
            break
        text = text[len(lead) + 1 if lead else found.end():].lstrip(" ,:;-")
    for name in full:
        text = re.sub("@" + re.escape(name), name, text, flags=re.IGNORECASE)
    text = MENTION.sub(lambda found: people.get(found.group(1).lower(), "@" + found.group(1)), text)
    if not whole:
        text = re.split(r"(?<=[.!?])\s", text, 1)[0].strip()
    if len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "…"
    return "“%s”" % text if text else ""


def said_to(comment, who, people):
    """A comment's sentences, and which of them first mentions `who` (None when none does)."""
    # A list's numbers would end a sentence at "1.": what follows them is the sentence.
    # A line ends a sentence too: a heading such as "**Questions**" has no full stop.
    lines = [re.sub(r"(?<!\S)\d{1,2}[.)](?=\s)", " ", plain(line)) for line in (comment["text"] or "").splitlines()]
    theirs = own_handles(who)
    sentences = [one for line in lines if line.strip() for one in re.split(r"(?<=[.!?])\s", " ".join(line.split()))]
    for at, sentence in enumerate(sentences):
        if mention_handles(sentence, people) & theirs:
            return sentences, at
    return sentences, None


def to_me(comment, me, people, limit=100):
    """excerpt(), from the sentence that mentions the person: in a long comment, what was said to them comes later."""
    sentences, at = said_to(comment, me, people)
    if at is not None:
        return excerpt({"text": " ".join(sentences[at:])}, people, limit)
    return excerpt(comment, people, limit)


def ask_words(comment, who, people, limit=140):
    """What a comment asks `who`, quoted: from the sentence that mentions them up to the one with the question
    mark, or the question alone when that is too long. "@dana.lee Two things about roles. Could you confirm?"
    quotes both sentences, not only the first."""
    sentences, at = said_to(comment, who, people)
    ends = next((end for end in range(at or 0, len(sentences)) if asks(sentences[end])), None)
    if ends is None:
        return to_me(comment, who, people, limit)
    words = " ".join(sentences[at or 0:ends + 1])
    if len(words) > limit and ends > (at or 0):
        # Several are asked in turn ("Dana, does that work? Kim, OK on your side?"): the question that names them.
        first = (who or "").split(" ")[0].split(".")[0].lower()
        words = next((one for one in sentences[ends:] if asks(one) and first and one.lower().startswith(first)), sentences[ends])
    return excerpt({"text": words}, people, limit, whole=True)


def asks_me(comment, me, people, question=False):
    """Someone else's comment that wants something from the person: it @-mentions them, or asks a question
    and mentions nobody else. With `question`, a mention alone is a heads-up, not a question."""
    if not comment or comment["me"]:
        return False
    text = plain(comment["text"])
    found = mention_handles(text, people)
    if found & own_handles(me):
        return asks(text) if question else True
    return asks(text) and not found


def answers_me(mention, comments, me, people):
    """True when a mention on the ticket is a reply to what the person asked: an earlier comment of theirs
    @-mentions its author, and it asks nothing back (no `?`). Such a mention wants the person to go on, not to answer."""
    if not mention or mention.get("where") != "comment" or asks(plain(mention.get("text") or "")):
        return False
    by = mention.get("by")
    return any(comment["me"] and (not mention.get("at") or not comment.get("at") or after(mention["at"], comment["at"]))
               and any(same_person(name, by) for name in asked(comment, people, me)) for comment in comments or [])


def done_with_me(comment, me, people):
    """Someone else's comment that thanks the person and asks nothing back, and either says no more ("Thanks @sam!")
    or names someone else for what is left ("someone would need to fix the other clip too @kim"): nothing on the
    ticket waits for the person any more. Returns whom it passes the rest to ([] for a plain thanks), or None."""
    if not comment or comment["me"]:
        return None
    text = plain(comment["text"])
    if asks(text) or not THANKS.search(text):
        return None
    others = [name for name in asked(comment, people, me) if not same_person(name, comment["by"])]
    if others:
        return others
    rest = re.sub(r"[^\w\s]", " ", THANKS.sub(" ", MENTION.sub(" ", text)))
    return [] if len(rest.split()) <= 6 else None


def approves(comment):
    return bool(comment) and not comment["me"] and bool(APPROVES.search(plain(comment["text"])))


def pushed_since(comment, row, me):
    """True when the person pushed a commit of their own to the ticket's branch after a comment: the commit is the
    answer to what the comment asked about the code ("could you check my commits?"), so no reply on the ticket is owed."""
    return bool(comment and row and row.get("pushed") and row.get("last_commit_at") and me
                and same_person(row.get("last_commit_by"), me) and after(row["last_commit_at"], comment["at"]))


def promises_deploy(comment):
    """Someone else's comment that says they will deploy or release it, and asks nothing."""
    if not comment or comment["me"]:
        return False
    text = plain(comment["text"])
    return not asks(text) and bool(PROMISES_DEPLOY.search(text))


def answered_in_slack(comment, slack):
    """Your reply in Slack that answers someone's comment on the ticket: they wrote to you about the ticket there,
    and you wrote back after the comment. Returns that reply (`at`, `text`, `url`), or None."""
    if not comment or comment["me"]:
        return None
    replies = [message["reply"] for message in slack or []
               if isinstance(message.get("reply"), dict) and message.get("by") != "you"
               and same_person(message.get("by"), comment["by"]) and after(message["reply"].get("at"), comment["at"])]
    return max(replies, key=lambda reply: reply.get("at") or "") if replies else None


def after(one, other):
    """True when time `one` is later than time `other`; an unknown time is never later."""
    one, other = parse_time(one), parse_time(other)
    return bool(one and other and one > other)


def clean_title(title):
    return TAG.sub("", title or "").strip() or title


def pr_troubles(pr, row):
    """What is wrong with an open pull request that is the person's to put right, by the key its mismatch has, in the
    order a card names them. The card says the first that no weightier rule comes before; the mismatches say the rest."""
    found = []
    if pr["checks"] == "failing":
        found.append("checks-failing")
    if pr["conflicts"]:
        found.append("conflicts")
    if row and row.get("behind_main", 0) >= FAR_BEHIND:
        found.append("behind-main")
    if row and row.get("pushed") is False:
        found.append("unpushed")
    if not pr["reviewers"] and not pr["draft"]:
        found.append("no-reviewer")
    return found


def review_is_stale(pr):
    """True when an open pull request has waited more than two working days with no vote at all."""
    return working_days_since(pr["created"]) > 2 and all(one["vote"] == "none" for one in pr["reviewers"])


NUDGE = "Nudge %s for a review"     # the next step on a card whose review is stale

# The mismatch a card's reason already says, so it is not said twice: by reason, the first of these that is there.
SAID_ON_CARD = {"checks": ("checks-failing",), "conflicts": ("conflicts", "behind-main"), "push": ("unpushed",), "reviewer": ("no-reviewer",)}


def judge(issue, rows, prs, prs_known, before, me, people=None, slack=None):
    """One ticket: its stage, whose move it is, and what to say. Returns the ticket and its rank for today.
    `people` maps @-handles to names, so a comment's mentions can be read (`people_from`). `slack` is what Slack
    says about the ticket: a question on the ticket that you answered there is answered."""
    people = people or {}
    known = issue.get("known", True)
    row = main_row(rows)
    where = row.get("stage") if row else "none"
    pr = next((one for one in prs if one["open"]), None)
    closed_pr = next((one for one in prs if not one["open"]), None)
    done = issue["state_type"] in ("completed", "canceled") if known else (before or {}).get("move") == "done"
    blockers = [one["id"] for one in issue["blocked_by"] if not one["done"]]
    comment = issue["comments"][-1] if issue["comments"] else None
    quote = excerpt(comment, people) if comment else ""
    said = (": " + quote) if quote else ""
    # The newest comment is someone else's, and you answered them in Slack: it does not wait for you any more.
    in_slack = answered_in_slack(comment, slack)
    and_answered = ", and you answered in Slack" if in_slack else ""
    # Your own last comments may ask someone something: whom, and the sentence that asks them.
    ask, asked_whom = my_ask(issue["comments"], people, me)
    ask_quote = ask_words(ask, asked_whom[0], people) if ask else ""
    ask_said = (": " + ask_quote) if ask_quote else ""
    open_children = [one for one in issue.get("children") or [] if not one["done"]]
    read = False         # the latest comment already decided the ticket, so nothing below says it again
    ticket = {"title": clean_title(issue["title"]), "url": issue["url"], "priority": issue["priority"],
              "linear_status": issue["state_name"], "created": issue["created"], "labels": issue.get("labels") or None}
    stage = move = None
    last = step = ""
    waiting_on = since = reason = None
    answered = answered_at = None
    rank = 6

    held = before if before and (not known or not prs_known) else None
    if done:
        # A closed ticket keeps showing how far its work got.
        stage, move = (where if where in LANDED else "done"), "done"
        last = "%s in %s" % (issue["state_name"] or "Closed", where_said(issue)) + ({"merged": ", merged", "staging": ", on staging", "production": ", on production"}.get(where, ""))
        if row and row.get("deploy_tag"):
            last += " (%s)" % row["deploy_tag"]
        if not known:
            last = before.get("last") or last
    elif held and not pr and not (where in LANDED and held.get("stage") != where):
        # A source this ticket rests on could not be read, and git shows nothing decisive: leave it as it was.
        stage, move = held.get("stage") or "not_started", held.get("move") or "not_started"
        last, step = held.get("last") or "", held.get("next") or ""
        waiting_on, since, reason = held.get("waiting_on"), held.get("waiting_since"), held.get("reason")
        rank = 4 if move == "mine" else 6
    elif pr:
        stage = "review"
        reviewers = pr["reviewers"]
        against = [one["name"] for one in reviewers if one["vote"] in ("rejected", "waiting")]
        approved = [one["name"] for one in reviewers if one["vote"] == "approved"]
        pending = [one["name"] for one in reviewers if one["vote"] == "none"]
        label = "PR %s" % pr["id"] + (" by %s" % pr["author"] if pr.get("author") else "")    # someone else's, for a ticket you follow
        wrong = pr_troubles(pr, row)
        replied = [thread for thread in pr.get("threads") or [] if thread.get("answered")]
        if pr["draft"]:
            move, last, step, rank, reason = "mine", "%s is a draft" % label, "Mark it ready for review", 4, "draft"
        elif against:
            move, last, step, rank, reason = "mine", "%s asked for changes on %s" % (names(against), label), "Address the review", 1, "feedback"
        elif pr["open_threads"]:
            count = pr["open_threads"]
            move, last, rank, reason = "mine", "%s has %d unresolved comment%s" % (label, count, "" if count == 1 else "s"), 1, "feedback"
            step = "Answer the review comments"
        elif "checks-failing" in wrong:
            move, last, step, rank, reason = "mine", "Checks fail on %s" % label, "Fix the failing checks", 1, "checks"
        elif "conflicts" in wrong:
            move, last, step, rank, reason = "mine", "%s conflicts with the main branch" % label, "Merge main and fix the conflicts", 1, "conflicts"
        elif "behind-main" in wrong:
            move, last, step, rank, reason = "mine", "%s is %d commits behind the main branch" % (label, row["behind_main"]), "Merge main into the branch", 1, "conflicts"
        elif "unpushed" in wrong:
            move, last, step, rank, reason = "mine", "Local commits are not on %s" % label, "Push your commits", 3, "push"
        elif (comment and after(comment["at"], pr["created"]) and asks_me(comment, me, people) and not pushed_since(comment, row, me)
              and not in_slack):
            # Asked on the ticket after the pull request was opened: the review waits less than the question does.
            move, last, step, rank, reason = "mine", "%s asked on the ticket%s" % (comment["by"], said), "Answer %s" % comment["by"], 1, "answer"
        elif blockers:
            # Another ticket has to land first. It outranks every other wait on someone else: a reply, a deploy or
            # a review alone does not free the ticket, so the card says the blocker and the review together.
            held_by = names(blockers)
            move, since, reason = "theirs", pr["created"], "blocked"
            if approved and not pending:
                waiting_on = held_by
                last = "Blocked by %s; %s approved %s" % (held_by, names(approved), label)
                step = "Wait for %s, then merge %s" % (held_by, label)
            else:
                waiting_on = "%s and a review of %s" % (held_by, label)
                last = "Blocked by %s; %s is waiting for a review" % (held_by, label)
                step = "Wait for %s and the review" % held_by
            if replied:
                count = len(replied)
                last += "; you replied to %s and %s still unresolved" % (
                    names(list(dict.fromkeys(thread["by"] for thread in replied))), "the comment is" if count == 1 else "%d comments are" % count)
            elif comment and not comment["me"] and after(comment["at"], pr["created"]):
                last = "%s commented on the ticket%s; blocked by %s" % (comment["by"], said, held_by)
        elif (ask and after(ask["at"], pr["created"]) and asks(plain(ask["text"]))
              and not all(any(same_person(name, one.split(" - ")[0]) for one in pending) for name in asked_whom)):
            # Asking only those whose review is awaited is the same wait: their review is their answer.
            asked, read = names(asked_whom), True
            move, waiting_on, since, reason = "theirs", asked, ask["at"], "reply"
            last = "You asked %s on the ticket%s" % (asked, ask_said)
            step = "Wait for %s to answer, then carry on with %s" % (asked, label)
        elif comment and after(comment["at"], pr["created"]) and promises_deploy(comment):
            # "I'll deploy this in the morning": the next move is theirs, and it is not the review.
            move, waiting_on, since, reason = "theirs", comment["by"], comment["at"], "deploy"
            last = "%s said on the ticket%s" % (comment["by"], said)
            step = "Wait for %s to deploy, then follow %s" % (comment["by"], label)
        elif replied:
            # You answered every open review comment and none is resolved yet: the reviewer has the next move.
            who = names(list(dict.fromkeys(thread["by"] for thread in replied)))
            count = len(replied)
            move, waiting_on, reason = "theirs", who, "replied"
            since = max((thread.get("at") for thread in replied if thread.get("at")), default=None) or pr["created"]
            last = "You replied to %s on %s; %s still unresolved" % (
                who, label, "the comment is" if count == 1 else "the %d comments are" % count)
            step = "Wait for %s to resolve %s, or resolve %s yourself if your reply settles it" % (
                who, "it" if count == 1 else "them", "it" if count == 1 else "them")
        elif "no-reviewer" in wrong:
            move, last, step, rank, reason = "mine", "%s has no reviewer" % label, "Add a reviewer", 3, "reviewer"
        elif approved and not pending and pr["checks"] == "running":
            move, last, step, rank, reason = "mine", "%s approved %s; its build is running" % (names(approved), label), "Merge it once the build passes", 3, "merge"
        elif approved and not pending:
            move, last, step, rank, reason = "mine", "%s approved %s" % (names(approved), label), "Merge it", 2, "merge"
        else:
            move, waiting_on, since, reason = "theirs", names(pending) or "a reviewer", pr["created"], "review"
            last = "%s is waiting for a review" % label
            step = "Wait for %s" % waiting_on
            if comment and not comment["me"] and after(comment["at"], pr["created"]):
                # Said on the ticket since the pull request went up: worth quoting, though the review is still the wait.
                last = "%s commented on the ticket%s%s; %s is waiting for a review" % (comment["by"], said, and_answered, label)
            elif ask and after(ask["at"], pr["created"]) and asks(plain(ask["text"])):
                last = "%s is waiting for a review; you asked %s on the ticket%s" % (label, names(asked_whom), ask_said)
            if pending and not approved and review_is_stale(pr):
                step = NUDGE % waiting_on
    elif where in LANDED:
        place = {"merged": "merged to the main branch", "staging": "on staging", "production": "on production"}[where]
        if row.get("deploy_tag"):
            place += " (%s)" % row["deploy_tag"]
        stage, move, rank = where, "mine", 5
        reason = "close" if where == "production" else "release"
        last = "The work is %s" % place
        step = "Check it and close the ticket" if where == "production" else "Follow it to production, then close the ticket"
        if where == "production" and issue.get("by_chat"):
            step = "Check it on production, then close the ticket or ask %s to" % (issue["owner"] or "its owner")
    elif blockers or (issue["state_name"] and "block" in issue["state_name"].lower()):
        stage, move, since, reason = "waiting", "theirs", issue["updated"], "blocked"
        waiting_on = names(blockers) or "whatever blocks it"
        last = "Blocked by %s" % waiting_on if blockers else "Marked %s in %s" % (issue["state_name"], where_said(issue))
        step = "Wait for %s" % waiting_on
        asked = names(asked_whom)
        if not blockers and asked:
            # Blocked on an answer, not on a ticket: your last comments say from whom.
            waiting_on, since, reason, read = asked, ask["at"], "reply", True
            last = "You asked %s on the ticket%s" % (asked, ask_said)
            step = "Wait for %s to answer" % asked
    elif open_children and not rows and not prs and issue["state_type"] == "started":
        # The work is in the sub-issues: the parent moves when they do.
        stage, move, since, reason = "waiting", "theirs", issue["updated"], "subissues"
        waiting_on = "its sub-issues (%s)" % names([one["id"] for one in open_children], limit=4)
        last = "%d sub-issue%s still open" % (len(open_children), " is" if len(open_children) == 1 else "s are")
        step = "Follow the sub-issues; close this when they are done"
    elif where == "review":
        # The branch is pushed and no open pull request was found for it.
        if prs_known:
            stage, move, rank, reason = "building", "mine", 4, "open_pr"
            last, step = "The branch is pushed, with no pull request", "Open a pull request"
        else:
            stage, move = "review", "mine"
            last, step = "The branch is pushed; its pull request could not be read", "Look at the pull request"
    elif where == "building":
        stage, move, rank = "building", "mine", 4
        reason = "push" if row.get("pushed") is False else "build"
        last = "Work on the branch is not pushed" if row.get("pushed") is False else "Work on the branch"
        step = "Finish, push and open a pull request"
    elif where == "plan":
        stage = "plan"
        if comment and comment["me"]:
            asked = names(asked_whom)
            move, waiting_on, since, reason = "theirs", asked or "a reply on the ticket", (ask or comment)["at"], "reply"
            last = ("You asked %s on the ticket%s" % (asked, ask_said)) if asked else "You commented last; the plan has no branch yet"
            step = "Wait for %s to answer the plan" % asked if asked else "Wait for a reply to the plan"
        elif approves(comment):
            stage, move, rank, reason, read = "building", "mine", 2, "build", True
            last, step = "%s approved the plan%s" % (comment["by"], said), "Start building"
        elif comment and ask and not asks_me(comment, me, people):
            # Someone else wrote, and whom you asked has not: the question still waits for them.
            asked, read = names(asked_whom), True
            move, waiting_on, since, reason = "theirs", asked, ask["at"], "reply"
            last = "%s commented on the ticket%s; no answer from %s yet" % (comment["by"], said, asked)
            step = "Read %s's comment; wait for %s to answer the plan" % (comment["by"], asked)
        elif comment and in_slack:
            move, waiting_on, since, reason, read = "theirs", comment["by"], in_slack["at"], "reply", True
            last = "%s replied on the ticket%s%s" % (comment["by"], said, and_answered)
            step = "Wait for %s" % comment["by"]
        elif comment:
            move, rank, reason = "mine", 3, "answer"
            last, step = "%s replied on the ticket%s" % (comment["by"], said), "Read the reply, then start building"
        else:
            move, rank, reason = "mine", 4, "plan"
            last, step = "A plan is written, with no branch yet", "Post the plan for review, or start building"
    elif (issue["state_type"] == "started" and ask and asks(plain(ask["text"]))
          and not (comment and not comment["me"] and asks_me(comment, me, people))):
        # Started, with nothing built yet, and your question to someone is still open: it waits on their answer.
        asked, read = names(asked_whom), True
        stage, move, waiting_on, since, reason = "waiting", "theirs", asked, ask["at"], "reply"
        last = "You asked %s on the ticket%s" % (asked, ask_said)
        if comment and not comment["me"]:
            last = "%s commented on the ticket%s; no answer from %s yet" % (comment["by"], said, asked)
        step = "Wait for %s to answer" % asked
    elif issue["state_type"] == "started":
        stage, move, rank, reason = "building", "mine", 4, "build"
        last = "%s in %s, with no plan or branch on this machine" % (issue["state_name"], where_said(issue))
        step = "Write a plan, or start the branch"
    else:
        stage, move = "not_started", "not_started"
        last, step = "%s in %s" % (issue["state_name"] or "Open", where_said(issue)), "Not started"

    if comment and not comment["me"] and not done and stage in ("not_started", "building", "waiting") and not pr and not held and not read:
        reply = {"where": "comment", "by": comment["by"], "at": comment.get("at"), "text": comment["text"]}
        handed = done_with_me(comment, me, people) if any(one["me"] for one in issue["comments"]) else None
        if handed:
            # A thank-you that leaves what is left to someone else: it waits on them, not on you.
            move, rank, waiting_on, since, reason = "theirs", 6, names(handed), comment.get("at"), "other"
            # Quote the sentence that hands it on, not the thanks.
            passing = next((one for one in re.split(r"(?<=[.!])\s", plain(comment["text"]))
                            if mentioned({"text": one}, people, me) and not THANKS.search(one)), None)
            quoted = excerpt({"text": passing}, people) if passing else quote
            last = "%s thanked you on the ticket and passed the rest to %s%s" % (comment["by"], names(handed), (": " + quoted) if quoted else "")
            step = "Nothing for you; %s takes it from here" % names(handed)
        elif handed is not None and issue.get("by_chat") and not rows:
            # A plain thanks on someone else's ticket that a chat of yours was about: your part is done.
            owner = issue["owner"] or comment["by"]
            move, rank, waiting_on, since, reason = "theirs", 6, owner, comment.get("at"), "owner"
            last = "%s thanked you on the ticket%s" % (comment["by"], said)
            step = "Nothing for you; %s has it" % owner
        elif answers_me(reply, issue["comments"], me, people):
            # A reply to what you asked, with nothing asked back: an answer, not a question for you.
            move, rank, waiting_on, since, reason, answered = "mine", min(rank, 3), None, None, "answer", comment["by"]
            answered_at = comment.get("at")
            last = "%s answered you on the ticket%s" % (comment["by"], said)
            step = "Tell your session that %s answered, and go on" % comment["by"]
        elif asks_me(comment, me, people, question=stage == "not_started") and not in_slack:
            move, rank, waiting_on, since, reason = "mine", min(rank, 3), None, None, "answer"
            last, step = "%s asked on the ticket%s" % (comment["by"], said), "Answer %s" % comment["by"]
        elif stage != "waiting":
            last = "%s commented on the ticket%s%s" % (comment["by"], said, and_answered)
    mention = issue.get("mention")
    if mention and not done and not held:
        who = mention["by"] if mention["by"] != "someone" else "Someone"
        words = to_me({"text": mention["text"]}, me, people) if mention.get("text") else ""
        mention_answers = answers_me(mention, issue["comments"], me, people)
        if mention["where"] == "slack":
            words = slack_ask_words(mention["text"], issue["id"], people)
            place = mention.get("place") or ""
            said_to_me = "%s wrote to you %s%s" % (who, "in Slack" if place.startswith("a DM") or not place else "in %s on Slack" % place,
                                                  (": " + words) if words else "")
        elif mention_answers:
            said_to_me = "%s answered you on the ticket%s" % (who, (": " + words) if words else "")
        else:
            said_to_me = "%s mentioned you %s%s" % (who, "on the ticket" if mention["where"] == "comment" else "in its description",
                                                   (": " + words) if words else "")
        if rows or prs:
            # Work of yours is on it: its card stands, and says who waits for your answer as well.
            if move == "theirs":
                move, rank, waiting_on, since, reason = "mine", min(rank, 4), None, None, "answer"
                last, step = "%s; %s" % (said_to_me, last[:1].lower() + last[1:] if last.startswith(("The ", "A ")) else last), "Answer %s" % who
            else:
                last = "%s; %s" % (said_to_me, last[:1].lower() + last[1:] if last.startswith(("The ", "A ")) else last) if last else said_to_me
                step = "%s, and answer %s" % (step, who) if step else "Answer %s" % who
        else:
            # Someone else's ticket, with nothing of yours on it: here because someone waits for your answer.
            stage = stage if issue.get("by_chat") else "not_started"
            # Below a question on a ticket of your own (3), above starting new work.
            move, rank, waiting_on, since, reason = "mine", min(rank, 4), None, None, "answer"
            last, step = said_to_me, "Answer %s" % who
        if mention_answers:
            # A reply to what you asked, with nothing asked back: the next step is yours, in the chat that asked.
            answered, answered_at = who, mention.get("at")
            # The same comment, said twice ("Dana answered you…; Dana replied…"), is said once.
            last = "; ".join(part for at, part in enumerate(last.split("; "))
                             if not at or not part.startswith(("%s replied" % who, "%s answered" % who)))
            step = "Tell your session that %s answered, and go on" % who
    if issue["blocks"] and move == "mine":
        rank = 0
    if issue.get("by_chat") and not issue.get("hand_only"):
        ticket["by_chat"] = True
        ticket["owner"] = issue["owner"] or "unassigned"
    if issue.get("by_hand"):
        ticket["by_hand"] = True
        if not issue["mine"] or issue.get("by_chat"):      # someone else's, or nobody's
            ticket["owner"] = issue["owner"] or "unassigned"
    if issue.get("by_mention"):
        ticket["by_mention"] = True
        ticket["owner"] = issue["owner"] or "unassigned"
        if (issue.get("mention") or {}).get("where") == "slack":
            ticket["asked_in"] = "slack"
        if (issue.get("mention") or {}).get("at"):
            ticket["mention_key"] = mention_key(issue["id"], issue["mention"])
    if not issue["mine"]:
        ticket["mine"] = False
        if move != "done":
            move, waiting_on, reason = "theirs", issue["owner"] or "nobody yet: it is unassigned", "owner"
            since = since or issue["updated"]
            if not pr and not rows:
                last = "%s, %s in %s" % ("Assigned to %s" % issue["owner"] if issue["owner"] else "Unassigned", issue["state_name"] or "open", where_said(issue))
                step = ("Wait for %s" % issue["owner"]) if issue["owner"] else "Wait until it gets an owner"
                if issue["parent"]:
                    step += "; it feeds %s" % issue["parent"]

    ticket.update(stage=stage, move=move, last=last, next=step)
    if answered and move == "mine":
        ticket["answered"] = answered      # who answered
        if answered_at:
            ticket["answered_at"] = answered_at  # when: a chat busy or active since then already has the answer
    if move == "mine" and reason == "answer":
        # The comment to answer, so the board can open it: the mention of you, else the newest comment, if someone else's.
        if mention and mention.get("where") == "comment" and mention.get("url"):
            ticket["answer_url"] = mention["url"]
        elif comment and not comment["me"] and comment.get("url"):
            ticket["answer_url"] = comment["url"]
        elif held and held.get("answer_url"):
            ticket["answer_url"] = held["answer_url"]
    if reason in (MINE_REASONS if move == "mine" else THEIRS_REASONS if move == "theirs" else ()):
        ticket["reason"] = reason
    if move == "theirs":
        ticket["waiting_on"] = waiting_on or "someone"
        if since:
            ticket["waiting_since"] = since
    if issue["parent"]:
        ticket["parent"] = issue["parent"]
    shown = pr or closed_pr
    if shown:
        ticket["links"] = [dict({"label": "PR %s" % shown["id"], "url": shown["url"]}, **({"by": shown["author"]} if shown.get("author") else {}),
                                **({"build": shown["checks"], "build_url": shown.get("build_url")} if shown["open"] and shown.get("checks") else {}))]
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
        ticket["prompt"] = "Continue %s: %s. %s%s%s" % (
            issue["id"], ticket["title"], (step + ". ") if step and move == "mine" else "",
            ("The pull request is %s. " % pr["url"]) if pr else "",
            ("The latest comment on the ticket is from %s: %s" % ("you" if comment["me"] else comment["by"], quote)) if quote and reason in ("answer", "build", "reply") else "")
        ticket["prompt"] = ticket["prompt"].strip()
        if mention and not done and not held and not rows and not prs:
            ticket["prompt"] = ("%s mentioned me on %s (%s), which is %s, and is waiting for my answer.%s Read the ticket and its "
                                "comments, then help me answer." % (
                                    mention["by"], issue["id"], ticket["title"],
                                    "assigned to %s" % issue["owner"] if issue["owner"] else "unassigned",
                                    (" They wrote: " + to_me({"text": mention["text"]}, me, people, limit=300)) if mention.get("text") else ""))
    seen = {"linear_updated_at": issue["updated"], "last_comment_at": comment["at"] if comment else None,
            "mentioned_at": mention["at"] if mention else None}
    if shown:
        seen["pr"] = {"id": shown["id"], "open": shown["open"], "open_threads": shown["open_threads"],
                      "votes": sorted("%s:%s" % (one["name"], one["vote"]) for one in shown["reviewers"])}
    elif (before or {}).get("seen", {}).get("pr") and not prs_known:
        seen["pr"] = before["seen"]["pr"]
    ticket["seen"] = {key: value for key, value in seen.items() if value is not None} if known else dict((before or {}).get("seen") or {}, **{key: value for key, value in seen.items() if value is not None})
    return {key: value for key, value in ticket.items() if value is not None}, rank


def fingerprint(issue, rows, prs, prs_known):
    """What a ticket's judgement rests on, one print per source. A source that could not be read has none."""
    def digest(value):
        return hashlib.sha1(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()[:12]
    return {
        "issue": digest([issue["title"], issue["priority"], issue["state_name"], issue["state_type"],
                         issue["parent"], issue["mine"], issue.get("by_chat") and issue["owner"], issue["comments"][-1]["at"] if issue["comments"] else None,
                         sorted((one["id"], one["done"]) for one in issue["blocked_by"]), sorted(issue["blocks"])]
                        # Added later: left out when empty, so the tickets saved before it keep their prints.
                        + ([sorted((one["id"], one["done"]) for one in issue["children"])] if issue.get("children") else [])
                        + ([["mention", issue["mention"]["at"]]] if issue.get("mention") else [])
                        + ([["labels", sorted(issue["labels"])]] if issue.get("labels") else []))
        if issue.get("known", True) else None,
        "git": digest(sorted([row.get("repo"), row.get("stage"), row.get("branch"), row.get("last_commit"), row.get("pushed"),
                              bool(row.get("uncommitted_files")), row.get("merged"), bool(row.get("plan_file"))] for row in rows)),
        "prs": digest(sorted([one["host"], one["id"], one["open"], one["draft"], one["conflicts"], one["checks"], one["open_threads"],
                              sorted((person["name"] or "", person["vote"]) for person in one["reviewers"])]
                             # Added later: left out when none, so the prints saved before it stand.
                             + ([["answered", sum(1 for thread in one.get("threads") or [] if thread.get("answered"))]]
                                if any(thread.get("answered") for thread in one.get("threads") or []) else [])
                             for one in prs))
        if prs_known else None,
    }


def same_facts(before, prints):
    """True when nothing this check could read differs from what the ticket's card was written on. A source with
    no print on either side proves nothing, so one that could not be read, then or now, never counts as a change.
    A card saved with no prints at all is taken as changed, and written again."""
    old = before.get("facts") if isinstance(before.get("facts"), dict) else None
    return bool(old) and all(prints[part] is None or old.get(part) in (None, prints[part]) for part in prints)


def cross_check(issues, rows_by, prs_by, tickets, loose_rows):
    """Where the sources disagree. Every key stays the same from check to check, since a dismissal is stored against it."""
    found = []

    def add(ticket, kind, text, **more):
        found.append(dict({"key": "%s:%s" % (ticket, kind), "ticket": ticket, "text": text}, **more))

    for ticket_id, issue in issues.items():
        if not issue["mine"]:
            continue
        known = issue.get("known", True)
        rows = rows_by.get(ticket_id, [])
        prs = prs_by.get(ticket_id, [])
        pr = next((one for one in prs if one["open"]), None)
        row = main_row(rows)
        status = issue["state_name"] or "open"
        said = where_said(issue)
        done = known and issue["state_type"] in ("completed", "canceled")
        landed = [one for one in rows if one["stage"] in LANDED]
        unmerged = [one for one in rows if one["stage"] in ("review", "building")]
        if done and pr:
            add(ticket_id, "done-open-pr", "%s says %s, but PR %s is still open." % (said, status, pr["id"]))
        elif done and unmerged:
            add(ticket_id, "done-unmerged", "%s says %s, but %s in %s is not merged." % (said, status, unmerged[0].get("branch"), unmerged[0]["repo"]))
        labelled = label_stage(issue.get("labels"))
        if known and not done and landed and not unmerged and not pr:
            # A stage label that matches git says the same as a status would. One that does not is its own mismatch,
            # under its own key, so dismissing the status one does not hide it.
            gone = {"merged": "merged", "staging": "on staging", "production": "on production"}[landed[0]["stage"]]
            # `label`: the stage git shows, for the board's button that adds that stage's label to the ticket. Only
            # merged and staging have a label to add: production is the Done status, not a label.
            button = {"label": landed[0]["stage"]} if landed[0]["stage"] in ADDABLE_LABELS else {}
            if not labelled:
                add(ticket_id, "merged-not-done", "The work is %s in %s, but %s still says %s." % (gone, landed[0]["repo"], said, status),
                    **(button if issue.get("tracker", "Linear") == "Linear" else {}))
            elif labelled != landed[0]["stage"]:
                label = next(name for name in issue["labels"] if STAGE_LABELS.get(re.sub(r"[^a-z]", "", name.lower())) == labelled)
                add(ticket_id, "label-stage", "The work is %s in %s, but its label in %s says %s." % (gone, landed[0]["repo"], said, label),
                    **button)
        if known and pr and issue["state_type"] in ("unstarted", "backlog", "triage"):
            add(ticket_id, "pr-not-started", "PR %s is open, but %s still says %s." % (pr["id"], said, status))
        card = tickets.get(ticket_id) or {}
        # Waiting on someone's answer while the ticket still says it is being worked on: the board shows it as
        # waiting, and says the status should be Blocked.
        waits = (known and not done and not rows and not prs and card.get("move") == "theirs" and card.get("reason") == "reply"
                 and "block" not in status.lower())
        if waits:
            add(ticket_id, "waiting-not-blocked", "Waiting on %s, but %s still says %s, not Blocked." % (card.get("waiting_on") or "a reply", said, status))
        if (known and issue["state_type"] == "started" and not rows and not prs and not waits
                and days_since(issue["updated"]) >= QUIET_DAYS):
            add(ticket_id, "in-progress-nothing", "%s says %s, but there is no plan, branch or pull request, and nothing moved for %d days."
                % (said, status, days_since(issue["updated"])))
        # What the card already says is not said again as a mismatch: its reason names the first of the pull request's
        # troubles, and a stale review is its next step. The others are still listed here.
        wrong = pr_troubles(pr, row) if pr else []
        told = next((kind for kind in SAID_ON_CARD.get(card.get("reason"), ()) if kind in wrong), None) if card.get("move") == "mine" else None
        for one in rows:
            if one["stage"] in LANDED:
                continue
            if one.get("uncommitted_files"):
                add(ticket_id, "uncommitted", "%s in %s has %d uncommitted file%s." % (one.get("branch"), one["repo"], one["uncommitted_files"], "" if one["uncommitted_files"] == 1 else "s"))
            elif one.get("pushed") is False and (pr or one["stage"] == "review") and not (one is row and told == "unpushed"):
                add(ticket_id, "unpushed", "%s in %s has local commits that are not pushed." % (one.get("branch"), one["repo"]))
        if pr:
            says = {"conflicts": "PR %s conflicts with the main branch." % pr["id"],
                    "checks-failing": "PR %s has failing checks." % pr["id"],
                    "behind-main": "PR %s is %d commits behind the main branch." % (pr["id"], (row or {}).get("behind_main", 0)),
                    "no-reviewer": "PR %s has no reviewer." % pr["id"]}
            for kind in wrong:
                if kind in says and kind != told:
                    add(ticket_id, kind, says[kind])
            nudged = card.get("reason") == "review" and card.get("next") == NUDGE % card.get("waiting_on")
            if "no-reviewer" not in wrong and card.get("move") == "theirs" and review_is_stale(pr) and not nudged:
                add(ticket_id, "stale-pr", "PR %s has waited %d working days with no vote." % (pr["id"], working_days_since(pr["created"])))
        if len({one["stage"] for one in rows}) > 1 and len({one["repo"] for one in rows}) > 1:
            add(ticket_id, "two-repos", "It has work in %s at different stages: %s."
                % (names(sorted({one["repo"] for one in rows})), ", ".join("%s is %s" % (one["repo"], one["stage"]) for one in rows)))
        if known and issue.get("by_chat") and not issue.get("hand_only") and not done:
            add(ticket_id, "chat-not-assigned", "You have a session about it, but %s has it %s."
                % (said, "assigned to %s" % issue["owner"] if issue["owner"] else "unassigned"))
        said = [comment for comment in issue["comments"] if comment["me"]]
        if (known and not done and not pr and said and MENTIONS_PR.search(said[-1]["text"]) and days_since(said[-1]["at"]) <= 14
                and (not landed or unmerged)):
            add(ticket_id, "pr-not-found", "Your comment of %s mentions a pull request, but no open one was found for %s."
                % ((said[-1]["at"] or "")[:10], ticket_id))
        last = issue["comments"][-1] if issue["comments"] else None
        if (known and not done and rows and all(one["stage"] == "plan" for one in rows) and approves(last)
                and working_days_since(last["at"]) > 2):
            add(ticket_id, "plan-approved-no-branch", "%s approved the plan %d working days ago, and there is no branch yet."
                % (last["by"], working_days_since(last["at"])))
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
            if ticket.get("move") == "mine" and ticket.get("mine") is not False and snoozed.get(ticket_id, "") <= today]
    mine.sort(key=lambda ticket_id: (ranks.get(ticket_id, 6), PRIORITY.get(tickets[ticket_id].get("priority"), 5), ticket_id))
    return [{"ticket": ticket_id, "text": tickets[ticket_id].get("next") or tickets[ticket_id].get("last") or "",
             "why": reasons.get(ranks.get(ticket_id, 6), "it is next by priority").capitalize() + "."} for ticket_id in mine[:3]]


# ---- one check ----

TRACKER_NAMES = {"linear": "Linear", "jira": "Jira"}


def tracker_of(project):
    """The ticket tracker a project reads: what its "tracker" says, else Linear."""
    return project.get("tracker") if project.get("tracker") in TRACKER_NAMES else "linear"


def load_project(name):
    with open(paths.projects_file()) as handle:
        project = dict(json.load(handle).get("projects", {})[name])
    project["name"] = name
    project["root"] = os.path.expanduser(project["root"])
    return project


def gather(project, old):
    """Read every source. Returns the facts and the lines for the sources that could not be read.

    The four sources are read side by side, so a check takes as long as its slowest one. Git is asked
    about the tickets the last run and the chats know, which is nearly always every ticket Linear
    lists; an id Linear adds is read afterwards without a fetch. GitHub reads the project's repositories.
    Slack and Wispr Flow, once connected, are searched for the open tickets the tracker lists, while git
    and the pull requests are still being read. A check goes on without them."""
    problems, sources, timings = [], {}, {}
    before = old.get("tickets") or {}
    clock = time.time()
    wanted_by_chat = chat_tickets(project)
    timings["chats"] = round(time.time() - clock, 1)
    # The tickets you added by hand are read as the ones your chats name: whoever they are assigned to.
    added = added_by_hand(old)
    extra = sorted(set(wanted_by_chat) | set(added))
    known = set(before) | set(extra)
    repos = git_gather.repositories(project)

    def timed(name, work):
        def go():
            started = time.time()
            try:
                return work()
            finally:
                timings[name] = round(time.time() - started, 1)
        return go

    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=6) as pool:
        tracker = tracker_of(project)
        notes = []      # what the tracker read only in part: its tickets stand, the missing part is named
        asking = pool.submit(timed("slack asks", lambda: slack_asks(project))) \
            if talk_connected("slack", project["name"]) and "slack" not in talk_off(project) else None

        def asks():
            # Slack messages asking something of you about a ticket: they bring it onto the board as a mention does.
            # Called by the tracker's reader, so whatever goes wrong here is Slack's, and must not be taken for the tracker's.
            try:
                return asking.result() if asking else {}
            except Exception as error:
                notes.append("Slack: %s. Tickets you were asked about there are left out." % error)
                return {}

        # Given `asks` to call, not its answer: the tracker starts at once and takes the asks when it reads the mentions.
        reader = (lambda: read_jira(project, extra, notes, asks)) if tracker == "jira" else \
            (lambda: read_linear(project.get("ticket_prefixes"), project["name"], extra, notes, asks))
        jobs = {tracker: pool.submit(timed(tracker, reader)),
                "git": pool.submit(timed("git", lambda: read_git(project, known))),
                "azure": pool.submit(timed("azure", lambda: read_azure(project, extra))) if project.get("azure_devops") else None,
                "github": pool.submit(timed("github", lambda: read_github(project, repos or [project["root"]], extra))) if project.get("github_owners") else None}
        try:
            issues, me = jobs[tracker].result()
            sources[tracker] = "read"
            problems += notes
        except Unreadable as error:
            problems.append("%s: %s. Tickets, statuses and comments are as the last refresh left them." % (TRACKER_NAMES[tracker], error))
            sources[tracker] = str(error)
            issues, me = {ticket_id: from_before(ticket_id, ticket) for ticket_id, ticket in before.items()}, None
        for issue in issues.values():
            issue["tracker"] = TRACKER_NAMES[tracker]      # the name the wording uses: "In Review in Jira"
        mark_added(issues, added, wanted_by_chat)
        talking = talk_tickets(issues, before)
        talk_jobs = {key: pool.submit(timed(key, lambda key=key: read_talk(key, project, talking)))
                     for key in TALKERS if talk_connected(key, project["name"]) and key not in talk_off(project)}
        try:
            git = jobs["git"].result()
            sources["git"] = "read"
            if git.get("not_fetched"):
                problems.append("git: could not fetch %s; their facts may be stale." % names(git["not_fetched"]))
        except (Unreadable, ValueError) as error:
            # Every stage rests on git. Without it a check would only guess, so it stops and saves nothing.
            raise Unreadable("git could not be read (%s); nothing was saved" % error)
        # A ticket git was asked about that Linear no longer lists is a leftover, as gather.py would have called it.
        rows = []
        for row in git["tickets"]:
            if row["ticket"] in issues or row.get("in_linear_list") is False:
                rows.append(row)
                continue
            if row["stage"] in LANDED and row.get("merged_days_ago", 0) > git_gather.MERGED_FOR_DAYS:
                continue
            age = row.get("last_commit_days_ago", row.get("plan_days_old", 0))
            if row["stage"] not in LANDED and age > git_gather.STALE_AFTER_DAYS:
                git["old_leftovers_hidden"] = (git.get("old_leftovers_hidden") or 0) + 1
                continue
            row["in_linear_list"] = False
            rows.append(row)
        git["tickets"] = rows
        drop_dismissed(issues, rows, (old.get("decisions") or {}).get("dismissed") or {})
        # An id Linear lists that git was not asked about: read it now, without fetching again.
        missing = sorted(set(issues) - known - {row["ticket"] for row in rows})
        if missing:
            started = time.time()
            more = read_git(project, missing, fetch=False)
            git["tickets"] += [row for row in more["tickets"] if row["ticket"] in missing]
            timings["git"] = round(timings.get("git", 0) + time.time() - started, 1)

        prs, prs_known = [], True
        for label, key in (("Azure DevOps", "azure"), ("GitHub", "github")):
            job = jobs[key]
            if job is None:
                sources[key] = "not used by this project"
                continue
            try:
                prs += job.result()
                sources[key] = "read"
            except Unreadable as error:
                prs_known = False
                problems.append("%s: %s. Its pull requests are as the last refresh left them." % (label, error))
                sources[key] = str(error)
            except Exception as error:       # anything else is reported as the source failing, not lost in a thread
                prs_known = False
                problems.append("%s: %s. Its pull requests are as the last refresh left them." % (label, error))
                sources[key] = str(error)

        # None for a source that could not be read: each ticket then keeps what it said at the last check.
        talk = {}
        for key, job in talk_jobs.items():
            try:
                talk[key] = job.result()
                sources[key] = "read"
            except Exception as error:      # Unreadable, or anything else: it is named, and the check goes on
                talk[key] = None
                problems.append("%s: %s. What it says about each ticket is as the last refresh left it." % (TALKERS[key], error))
                sources[key] = str(error)
    return {"issues": issues, "me": me, "git": git, "prs": prs, "prs_known": prs_known, "talk": talk, "timings": timings}, problems, sources


def build(project, facts, problems, old, detail=None, recheck=None):
    """Turn the facts into a run, in the shape `tickets state save` takes.
    `detail`, when given, is filled with what each ticket's judgement rests on, for the agent's refresh.
    Every ticket gets the rules' words, except one an agent worded that has not changed since.
    `recheck`: a ticket judged and worded again by rule even when nothing about it changed (Check again)."""
    issues, prs_known = facts["issues"], facts["prs_known"]
    for issue in issues.values():
        issue["children"] = []
    for child_id, child in issues.items():
        if child.get("parent") in issues and child.get("known", True):
            issues[child["parent"]]["children"].append(
                {"id": child_id, "done": child["state_type"] in ("completed", "canceled")})
    people = people_from(issues, facts["prs"], facts["me"], facts.get("talk"))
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

    stamp = utc_now().strftime("%Y-%m-%dT%H:%M:%SZ")
    today = stamp[:10]
    tickets, ranks, changed, kept_ids = {}, {}, [], set()
    talk = facts.get("talk") or {}
    carry = lambda ticket, before, keys: ticket.update({key: before[key] for key in keys if before.get(key) and key not in ticket and (  # noqa: E731
        key != "waiting_since" or (before.get("move") == "theirs" and before.get("waiting_on") == ticket.get("waiting_on")))})
    for ticket_id, issue in issues.items():
        before = before_all.get(ticket_id)
        rows, prs = rows_by.get(ticket_id, []), prs_by.get(ticket_id, [])
        if (issue.get("known", True) and issue["state_type"] in ("completed", "canceled") and before is None and not rows and not prs
                and not issue["mine"]):
            continue
        # Slack messages and meetings that name it. Not connected: none. Could not be read: what the last check had.
        said = {}
        for key, field in TALK_FIELDS.items():
            if key not in talk:
                continue
            found = (before or {}).get(field) if talk[key] is None else talk[key].get(ticket_id)
            if found:
                said[field] = found
        judged, ranks[ticket_id] = judge(issue, rows, prs, prs_known, before, facts["me"], people, said.get("slack"))
        prints = fingerprint(issue, rows, prs, prs_known)
        same = bool(before) and same_facts(before, prints)
        # What the rules answered when the card was written: beside an agent's words under `rule`, else the card itself.
        # When that differs on the same facts, the rules were fixed or changed since, or time moved the ticket on.
        was = (before["rule"] if isinstance(before.get("rule"), dict) else before) if before else {}
        still = same and ticket_id != recheck and not any((was.get(key) or None) != (judged.get(key) or None) for key in COMPARED)
        one = {"issue": issue, "rows": rows, "prs": prs, "judged": dict(judged), "said": said, "people": people, "me": facts["me"]}
        if (still and "rule" in before and before.get("reason") == "answer" and judged.get("reason") != "answer"
                and not waits_for_an_answer(one)):
            # An agent's card that asks for your answer, and you have answered since (a reply in Slack is not among
            # the facts' prints): its words go, and the rules' card is news.
            still = False
        one["unchanged"] = still
        if detail is not None:
            detail.setdefault("tickets", {})[ticket_id] = one
        if still:
            kept_ids.add(ticket_id)
        if still and "rule" in before:
            ticket = dict(before)          # an agent worded it, and nothing about it changed: its words stay
        elif still:
            # Nothing changed: the rules' words as they are now, and no news.
            ticket = dict(judged)
            carry(ticket, before, VOLATILE + ("changed_at",))
        else:
            ticket = judged
            if before:
                carry(ticket, before, VOLATILE)
            shown = ("stage", "move", "last", "next", "waiting_on", "reason", "linear_status", "title", "priority")
            if ticket_id == recheck and same:
                # Rechecked with nothing new: the rules' words replace an agent's, and new wording alone is not news.
                shown = ("stage", "move")
            moved = before is None or any(before.get(key) != ticket.get(key) for key in shown)
            if before and before.get("facts") and moved:
                # A card saved with no prints is written again without being news: nothing says its ticket changed.
                ticket["changed_at"] = stamp
                changed.append(ticket_id)
            elif before and before.get("changed_at"):
                ticket["changed_at"] = before["changed_at"]
            elif before is None and old.get("at"):
                ticket["changed_at"] = stamp
                changed.append(ticket_id)
        known_before = before.get("facts") if before and isinstance(before.get("facts"), dict) else {}
        ticket["facts"] = {part: prints[part] if prints[part] is not None else known_before.get(part) for part in prints}
        ticket["new"] = (ticket.get("changed_at") or "")[:10] == today
        for field in TALK_FIELDS.values():
            ticket.pop(field, None)
        ticket.update(said)
        # The open tickets it blocks, as the tracker has them now: "Why first" names them, kept words or not.
        ticket.pop("blocks", None)
        if issue.get("blocks"):
            ticket["blocks"] = list(issue["blocks"])
        # The tickets it is blocked by, open or closed, for its details. A tracker that could not be read keeps the ones it had.
        # The tickets it is blocked by, open or closed, and the open ones it blocks, for its details. A tracker that could
        # not be read keeps the ones it had.
        for field in ("blocked_by", "blocking"):
            if issue.get(field):
                ticket[field] = [dict(one) for one in issue[field]]
            elif issue.get("known", True):
                ticket.pop(field, None)
        # The ticket's newest comments, for the board's comment box: what a comment written there answers. A tracker
        # that could not be read keeps the ones it had.
        if issue.get("comments"):
            ticket["comments"] = recent_comments(issue["comments"])
        elif issue.get("known", True):
            ticket.pop("comments", None)
        tickets[ticket_id] = ticket

    snoozed = (old.get("decisions") or {}).get("snoozed") or {}
    # Nothing moved: the focus the last check chose still stands, less what was snoozed since.
    quiet = kept_ids == set(tickets) == set(before_all)
    keep_focus = quiet and isinstance(old.get("focus"), list)
    mismatches = cross_check(issues, rows_by, prs_by, tickets, loose)
    found = {one["key"] for one in mismatches}
    # A disagreement the agent saw stays while its ticket is unchanged: a rule could not have found it again.
    mismatches += [one for one in old.get("mismatches") or []
                   if one.get("by") == "agent" and one.get("key") not in found and one.get("ticket") in kept_ids]
    if detail is not None:
        detail["loose"] = loose
    if not prs_known or any(not issue.get("known", True) for issue in issues.values()):
        # A source is missing, so some disagreements cannot be worked out again: keep the ones the last check found.
        found = {one["key"] for one in mismatches}
        mismatches += [one for one in old.get("mismatches") or [] if one.get("key") not in found]
    run = {"by": "watch", "folder": old.get("folder") or project["root"],
           "focus": [one for one in old["focus"] if snoozed.get(one.get("ticket"), "") <= today] if keep_focus else focus(tickets, ranks, snoozed),
           "tickets": tickets,
           "mismatches": mismatches,
           "could_not_check": problems}
    hidden = facts["git"].get("old_leftovers_hidden")
    if hidden:
        run["could_not_check"] = problems + ["%d old branch%s or plan%s here, untouched for a month, left out." % (hidden, "" if hidden == 1 else "es", "" if hidden == 1 else "s")]
    return run, changed


# ---- the agent's refresh: code gathers, the agent only judges and writes ----

STAGES = ("not_started", "plan", "building", "review", "waiting", "merged", "staging", "production", "done")
MOVES = ("mine", "theirs", "not_started", "done")
ANSWERED = ("stage", "move", "last", "next", "waiting_on", "reason")
COMPARED = ("stage", "move", "reason", "waiting_on")


def compare(state):
    """Where the agent's last answer and the rules disagree, from a saved run. Only tickets the agent judged have both."""
    rows, judged = [], 0
    for ticket_id, ticket in sorted((state.get("tickets") or {}).items()):
        rule = ticket.get("rule")
        if not isinstance(rule, dict):
            continue
        judged += 1
        differ = {key: {"agent": ticket.get(key), "rules": rule.get(key)} for key in COMPARED[:3] if ticket.get(key) != rule.get(key)}
        if differ:
            rows.append({"ticket": ticket_id, "differ": differ, "agent_said": ticket.get("last")})
    return {"judged_by_agent": judged, "agree": judged - len(rows), "differ": rows}


def short(text, limit):
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit] + "…"


def comment_brief(text, limit=500):
    """A comment cut to about `limit` characters for the agent, keeping the sentences that @-mention someone:
    a long plan often asks its question at the end, and the cut would hide whom it asks."""
    flat = " ".join(str(text or "").split())
    if len(flat) <= limit:
        return flat
    head = flat[:limit // 2].rsplit(" ", 1)[0]
    sentences = [" ".join(one.split()) for line in str(text).splitlines() for one in re.split(r"(?<=[.!?])\s", line) if one.strip()]
    asks = [one for one in sentences if (MENTION.search(one) or FULL_NAME.search(one)) and one not in head]
    return short(head + (" … " + " ".join(asks) if asks else ""), limit)


def told(ticket_id, one, before):
    """One ticket, as the agent is told about it: only what changes a judgement, in few words."""
    issue = one["issue"]
    entry = {"id": ticket_id, "title": issue["title"], "status": "%s (%s)" % (issue["state_name"], issue["state_type"]) if issue.get("known", True) else issue["state_name"],
             "priority": issue["priority"], "parent": issue["parent"], "created": (issue["created"] or "")[:10], "updated": (issue["updated"] or "")[:16]}
    if before and before.get("title") and before["title"] != issue["title"]:
        entry["short_title"] = before["title"]
    if issue.get("labels"):
        entry["labels"] = issue["labels"]
    if not issue["mine"]:
        entry["mine"], entry["owner"] = False, issue["owner"] or "unassigned"
    if issue.get("by_chat") and not issue.get("hand_only"):
        entry["by_chat"], entry["owner"] = True, issue["owner"] or "unassigned"
    if issue.get("by_hand"):
        entry["added_by_hand"] = True
        if issue.get("hand_note"):
            entry["persons_note"] = short(issue["hand_note"], 1000)
    if issue.get("mention"):
        entry["by_mention"], entry["owner"] = True, issue["owner"] or "unassigned"
        entry["mention"] = {"at": (issue["mention"]["at"] or "")[:16], "by": issue["mention"]["by"],
                            "where": issue["mention"]["where"], "text": short(issue["mention"]["text"], 500)}
        if issue["mention"].get("place"):
            entry["mention"]["place"] = issue["mention"]["place"]
    if issue["blocked_by"]:
        entry["blocked_by"] = ["%s (%s)" % (other["id"], "closed" if other["done"] else "open") for other in issue["blocked_by"]]
    if issue["blocks"]:
        entry["blocks"] = issue["blocks"]
    if issue["comments"]:
        seen_at = ((before or {}).get("seen") or {}).get("last_comment_at")
        fresh = [comment for comment in issue["comments"] if not seen_at or after(comment["at"], seen_at)]
        older = [comment for comment in issue["comments"] if comment not in fresh]
        shown = (older[-1:] + fresh)[-4:] if fresh else issue["comments"][-2:]
        entry["comments"] = [{"at": (comment["at"] or "")[:16], "by": "me" if comment["me"] else comment["by"], "text": comment_brief(comment["text"])}
                             for comment in shown]
        ask, whom = my_ask(issue["comments"], one.get("people") or {}, one.get("me"))
        if ask:
            # Whom the person's own latest comments ask, read across all of them: a later "CC: @x" does not ask x.
            entry["asked"] = {"who": names(whom), "at": (ask["at"] or "")[:16], "text": ask_words(ask, whom[0], one.get("people") or {}, 300)}
    rows = []
    for row in one["rows"]:
        kept = {key: row[key] for key in ("repo", "stage", "branch", "pushed", "ahead_of_main", "behind_main", "uncommitted_files",
                                          "last_commit_days_ago", "merged", "merge_commit", "deploy_tag", "deploy_branch", "plan_days_old")
                if row.get(key) not in (None, "", 0)}
        if row.get("last_commit"):
            kept["last_commit"] = short(row["last_commit"], 110)
        if row.get("plan_file"):
            kept["plan"] = True
        rows.append(kept)
    if rows:
        entry["git"] = rows
    prs = []
    for pr in one["prs"]:
        kept = {"id": pr["id"], "repo": pr["repo"], "open": pr["open"], "created": (pr["created"] or "")[:10],
                "reviewers": ["%s: %s" % (person["name"], person["vote"]) for person in pr["reviewers"]]}
        for key in ("draft", "conflicts", "checks"):
            if pr.get(key):
                kept[key] = pr[key]
        if pr.get("closed"):
            kept["closed"] = pr["closed"][:16]     # to the minute: what was said before the merge is settled by it
        if pr.get("open_threads") or pr.get("threads"):
            # Each thread says whether you already answered it (`answered`): those wait on the reviewer to resolve them.
            kept["unresolved"] = pr.get("threads") or pr["open_threads"]
        prs.append(kept)
    if prs:
        entry["prs"] = prs
    said = one.get("said") or {}
    if said.get("slack"):
        entry["slack"] = [{"at": (message.get("at") or "")[:16], "by": "me" if message.get("by") == "you" else message.get("by"),
                           "where": message.get("where"), "text": short(message.get("text"), 300),
                           **({"you_replied": {"at": (message["reply"].get("at") or "")[:16], "text": short(message["reply"].get("text"), 300)}}
                              if isinstance(message.get("reply"), dict) else {}),
                           **({"reactions": ["%s :%s:%s" % (names(reaction["by"]), reaction["emoji"],
                                                            {"on_it": " (on it)", "done": " (done)"}.get(reaction.get("kind"), ""))
                                             for reaction in message["reactions"]]} if message.get("reactions") else {})}
                          for message in said["slack"][:3]]
    if said.get("meetings"):
        entry["meetings"] = [{key: value for key, value in (("at", (meeting.get("at") or "")[:10]), ("title", meeting.get("title")),
                                                            ("text", meeting.get("text"))) if value}
                             for meeting in said["meetings"][:2]]
    if before:
        entry["before"] = {key: (before[key][:10] if key == "waiting_since" else before[key])
                           for key in ANSWERED + ("waiting_since",) if before.get(key)}
    entry["rule"] = {key: one["judged"][key] for key in ANSWERED if one["judged"].get(key)}
    entry["changed"] = not one["unchanged"]
    return {key: value for key, value in entry.items() if value is not None}


def recent_comments(comments, limit=4):
    """The newest comments of a ticket as its card keeps them, oldest first: who, when, the words and where they are."""
    return [{key: value for key, value in (("at", comment.get("at")), ("by", comment.get("by")), ("me", bool(comment.get("me"))),
                                           ("text", short_lines(comment.get("text"), 1200)), ("url", comment.get("url"))) if value not in (None, "")}
            for comment in comments[-limit:]]


def short_lines(text, limit):
    """Text cut to `limit` characters with its line breaks kept, as a comment is read."""
    text = "\n".join(line.rstrip() for line in str(text or "").strip().splitlines())
    return text if len(text) <= limit else text[:limit].rstrip() + "…"


def asked_about(ticket_id, one, before):
    """One ticket, as the agent is told about it to answer a question: what `told` gives a judgement, with every
    comment and Slack message that was read, at more length, and without what only a judgement needs."""
    entry = told(ticket_id, one, before)
    for key in ("before", "rule", "changed", "short_title"):
        entry.pop(key, None)
    comments = one["issue"].get("comments") or []
    if comments:
        entry["comments"] = [{key: value for key, value in (("at", (comment["at"] or "")[:16]), ("by", "me" if comment["me"] else comment["by"]),
                                                            ("text", comment_brief(comment["text"], 4000)), ("url", comment.get("url"))) if value}
                             for comment in comments]
    # Where each thing is, so an answer can link what it names.
    if one["issue"].get("url"):
        entry["url"] = one["issue"]["url"]
    for kept, pr in zip(entry.get("prs") or [], one["prs"]):
        if pr.get("url"):
            kept["url"] = pr["url"]
    for kept, meeting in zip(entry.get("meetings") or [], (one.get("said") or {}).get("meetings") or []):
        if meeting.get("url"):
            kept["url"] = meeting["url"]
    slack = (one.get("said") or {}).get("slack") or []
    if slack:
        entry["slack"] = [{key: value for key, value in (
            ("at", (message.get("at") or "")[:16]), ("by", "me" if message.get("by") == "you" else message.get("by")),
            ("where", message.get("where")), ("text", short(message.get("text"), 2000)), ("url", message.get("url")),
            ("you_replied", {"at": (message["reply"].get("at") or "")[:16], "text": short(message["reply"].get("text"), 2000)}
             if isinstance(message.get("reply"), dict) else None),
            ("reactions", ["%s :%s:" % (names(reaction["by"]), reaction["emoji"]) for reaction in message.get("reactions") or []])) if value}
                          for message in slack[:10]]
    return entry


# `comments` is left out: the ticket's facts carry them whole.
ASK_CARD = ("title", "url", "linear_status", "stage", "move", "reason", "waiting_on", "waiting_since", "last", "next", "parent",
            "priority", "repo", "branch", "links", "created", "first_seen", "changed_at", "snoozed_until", "mine", "owner")


def ask_brief(project, me, ticket_id, facts, state, could_not_check, talk, today=None):
    """The prompt that answers a question about one ticket. `facts`: the ticket as `asked_about` tells it, or None
    when it could not be read now, and then the saved card stands in. `state`: the saved run. `talk`: the
    conversation so far, oldest first, ending with the question to answer. No tools are needed to answer it."""
    with open(os.path.join(HERE, "ask.md")) as handle:
        rules = handle.read().strip()
    tickets = state.get("tickets") or {}
    saved = tickets.get(ticket_id) or {}
    card = {key: saved[key] for key in ASK_CARD if saved.get(key) not in (None, "", [])}
    until = ((state.get("decisions") or {}).get("snoozed") or {}).get(ticket_id)
    if until:
        card["snoozed_until"] = until
    dismissed = ((state.get("decisions") or {}).get("dismissed") or {}).get(ticket_id)
    if dismissed:
        card["dismissed"] = "for now, back once it is your move again" if dismissed.get("until") == "new" else "for good"
    added = added_by_hand(state).get(ticket_id)
    if added is not None:
        card["added_by_hand"] = True
        if added.get("note"):
            card["persons_note"] = added["note"]
    hidden = set(((state.get("decisions") or {}).get("dismissed") or {}))
    if not facts:
        # Not read now (closed, or a source is down): what the last check kept of it.
        facts = {key: saved[key] for key in ("title", "linear_status", "comments", "facts", "slack", "meetings") if saved.get(key)}
        facts["id"] = ticket_id
        facts["read"] = "at the last refresh (%s), not now" % (state.get("at") or "never")
    kids = [{"id": other_id, **{key: other[key] for key in ("title", "linear_status", "stage", "move", "waiting_on", "last") if other.get(key)}}
            for other_id, other in tickets.items() if other.get("parent") == ticket_id]
    today = today or utc_now()
    dump = lambda value: json.dumps(value, ensure_ascii=False, separators=(",", ":"))  # noqa: E731
    parts = [rules, "", "Today is %s, a %s. The person is %s. Project: %s. The board last refreshed at %s."
             % (today.strftime("%Y-%m-%d"), today.strftime("%A"), me or "the assignee", project, state.get("at") or "no time yet"),
             "", "FACTS", "", "ticket: " + dump(facts), "card: " + dump(card)]
    if kids:
        parts.append("sub_issues: " + dump(kids))
    parts += ["mismatches: " + dump([{"key": one.get("key"), "text": one.get("text"), **({"hidden": True} if one.get("key") in hidden else {})}
                                     for one in state.get("mismatches") or [] if one.get("ticket") == ticket_id]),
              "history: " + dump(state.get("history_rows") or []), "could_not_check: " + dump(could_not_check or []), "", "CONVERSATION", ""]
    for said in talk:
        parts += ["%s: %s" % ("Person" if said["role"] == "you" else "You", said["text"]), ""]
    parts.append("Answer the person's last message.")
    return "\n".join(parts) + "\n"


BOARD_CARD = ("title", "linear_status", "stage", "move", "reason", "waiting_on", "waiting_since", "last", "next", "parent",
              "priority", "repo", "branch", "links", "labels", "blocked_by", "blocks", "changed_at", "first_seen")


def board_brief(project, state, history_rows, talk, today=None):
    """The prompt that answers a question about the whole board, from what its last refresh saved. `state`: the saved
    run. `history_rows`: what changed on the board, newest first. `talk`: the conversation so far, oldest first,
    ending with the question to answer. No tools are needed to answer it, and nothing is read again."""
    with open(os.path.join(HERE, "board-ask.md")) as handle:
        rules = handle.read().strip()
    decisions = state.get("decisions") or {}
    snoozed, dismissed = decisions.get("snoozed") or {}, decisions.get("dismissed") or {}
    added = added_by_hand(state)
    cards = []
    for ticket_id, saved in (state.get("tickets") or {}).items():
        card = {"id": ticket_id, **{key: saved[key] for key in BOARD_CARD if saved.get(key) not in (None, "", [])}}
        if ticket_id in added:
            card["added_by_hand"] = True
            if added[ticket_id].get("note"):
                card["persons_note"] = added[ticket_id]["note"]
        if snoozed.get(ticket_id):
            card["snoozed_until"] = snoozed[ticket_id]
        if dismissed.get(ticket_id):
            card["dismissed"] = "for now, back once it is your move again" if dismissed[ticket_id].get("until") == "new" else "for good"
        cards.append(card)
    today = today or utc_now()
    dump = lambda value: json.dumps(value, ensure_ascii=False, separators=(",", ":"))  # noqa: E731
    parts = [rules, "", "Today is %s, a %s. Project: %s. The board last refreshed at %s."
             % (today.strftime("%Y-%m-%d"), today.strftime("%A"), project, state.get("at") or "no time yet"),
             "", "FACTS", "", "tickets:"] + [dump(card) for card in cards]
    waiting = [{"id": ticket_id, **({"persons_note": one["note"]} if one.get("note") else {})}
               for ticket_id, one in sorted(added.items()) if ticket_id not in (state.get("tickets") or {})]
    if waiting:
        # Added by hand, and not read yet: the next refresh reads them, or the tracker does not know them.
        parts.append("added_by_hand_not_read_yet: " + dump(waiting))
    parts += ["focus: " + dump(state.get("focus") or []),
              "mismatches: " + dump([{"key": one.get("key"), "ticket": one.get("ticket"), "text": one.get("text"),
                                      **({"hidden": True} if one.get("key") in dismissed else {})} for one in state.get("mismatches") or []]),
              "history: " + dump(history_rows or []), "could_not_check: " + dump(state.get("could_not_check") or []), "", "CONVERSATION", ""]
    for said in talk:
        parts += ["%s: %s" % ("Person" if said["role"] == "you" else "You", said["text"]), ""]
    parts.append("Answer the person's last message.")
    return "\n".join(parts) + "\n"


def agent_brief(project, old, facts, run, detail, only=None):
    """The prompt for the agent, and how many tickets it has to judge: every ticket, or the one named in `only`.
    No tools are needed to answer it."""
    with open(os.path.join(HERE, "judge.md")) as handle:
        rules = handle.read().strip()
    before_all = old.get("tickets") or {}
    full, lines = [], []
    for ticket_id, one in (detail.get("tickets") or {}).items():
        before = before_all.get(ticket_id)
        if only and ticket_id != only:
            # Judged by rule: the agent sees only enough to rank the focus list.
            card = run["tickets"].get(ticket_id) or before or {}
            lines.append({key: card.get(key) for key in ("stage", "move", "priority", "parent") if card.get(key)})
            lines[-1]["id"] = ticket_id
        else:
            full.append(told(ticket_id, one, before))
    today = utc_now()
    dump = lambda value: json.dumps(value, ensure_ascii=False, separators=(",", ":"))  # noqa: E731
    parts = [rules, "", "Today is %s, a %s. The person is %s. Project: %s." % (today.strftime("%Y-%m-%d"), today.strftime("%A"), facts.get("me") or "the assignee", project["name"]),
             "", "FACTS", "", "tickets:"] + [dump(one) for one in full]
    if lines:
        parts += ["", "other tickets, judged by rule (context only, do not answer for these):"] + [dump(one) for one in lines]
    loose = [{key: row.get(key) for key in ("ticket", "repo", "stage", "branch", "pushed", "uncommitted_files") if row.get(key) not in (None, "")}
             for row in detail.get("loose") or [] if row.get("stage") not in LANDED]
    if loose:
        parts += ["", "work here for tickets not in the person's open list:"] + [dump(one) for one in loose]
    parts += ["", "mismatch_candidates:"] + [dump({"key": one["key"], "text": one["text"]}) for one in run["mismatches"]]
    snoozed = sorted(key for key, until in ((old.get("decisions") or {}).get("snoozed") or {}).items() if until > today.strftime("%Y-%m-%d"))
    parts += ["", "snoozed: %s" % dump(snoozed), "could_not_check: %s" % dump(run["could_not_check"])]
    return "\n".join(parts) + "\n", len(full)


def agent_answer(text):
    """The JSON object in what the agent said, whatever it wrapped around it."""
    decoder = json.JSONDecoder()
    for start in re.finditer(r"\{", text or ""):
        try:
            found = decoder.raw_decode(text[start.start():])[0]
        except ValueError:
            continue
        if isinstance(found, dict) and isinstance(found.get("tickets"), dict):
            return found
    raise ValueError("the agent's answer held no judgement to read")


def waits_for_an_answer(one):
    """False when nothing anyone else said about a ticket, on it or in Slack, is newer than the person's own last word
    there (a comment of theirs, or their reply to a Slack message about it) and than its pull request's merge, which
    settles what was asked before it. Then nothing is left for the person to answer. True when someone wrote since,
    and when nobody said anything at all, since then nothing rules a question out."""
    prs = one.get("prs") or []
    issue = one["issue"]
    slack = (one.get("said") or {}).get("slack") or []
    theirs = [comment.get("at") for comment in issue.get("comments") or [] if not comment["me"]]
    theirs += [(issue.get("mention") or {}).get("at")] + [message.get("at") for message in slack if message.get("by") != "you"]
    theirs = [at for at in theirs if at]
    settled = [comment.get("at") for comment in issue.get("comments") or [] if comment["me"]]
    settled += [message["reply"].get("at") for message in slack if isinstance(message.get("reply"), dict)]
    if not any(pr["open"] for pr in prs):
        settled += [pr["closed"] for pr in prs if pr.get("closed")]
    settled = [at for at in settled if at]
    if not theirs or not settled:
        return True
    return any(all(after(at, cut) for cut in settled) for at in theirs)


def agent_merge(old, run, detail, answer):
    """The run to save: the agent's judgement and words, on top of everything code already knows."""
    before_all = old.get("tickets") or {}
    stamp = utc_now().strftime("%Y-%m-%dT%H:%M:%SZ")
    said_all = answer.get("tickets") or {}
    tickets, judged_by_agent, overruled = {}, 0, set()
    for ticket_id, kept in run["tickets"].items():
        one = (detail.get("tickets") or {}).get(ticket_id)
        said = said_all.get(ticket_id)
        if not one or not isinstance(said, dict) or said.get("stage") not in STAGES or said.get("move") not in MOVES:
            tickets[ticket_id] = kept        # not answered, or not in a shape to trust: code's version stands
            continue
        judged_by_agent += 1
        before = before_all.get(ticket_id)
        if said.get("reason") == "answer" and one["judged"].get("reason") != "answer" and not waits_for_an_answer(one):
            # The agent wants an answer to something the person already answered, on the ticket or in Slack, or that
            # was said before the work merged: the rules' card stands, and so does what they say comes first.
            overruled.add(ticket_id)
            said = dict(said, **{key: one["judged"].get(key) for key in ("move", "reason", "waiting_on", "last", "next", "prompt")})
        ticket = dict(one["judged"])
        ticket.update(stage=said["stage"], move=said["move"], last=short(said.get("last") or ticket.get("last"), 300),
                      next=short(said.get("next"), 300) if said["move"] != "done" else "")
        ticket["title"] = short(said.get("title") or (before or {}).get("title") or ticket["title"], 120)
        if said["move"] == "theirs":
            waiting_on = short(said.get("waiting_on") or ticket.get("waiting_on") or "someone", 80)
            if waiting_on != ticket.get("waiting_on"):
                ticket.pop("waiting_since", None)
            ticket["waiting_on"] = waiting_on
        else:
            ticket.pop("waiting_on", None)
            ticket.pop("waiting_since", None)
        allowed = MINE_REASONS if said["move"] == "mine" else THEIRS_REASONS if said["move"] == "theirs" else ()
        reason = said.get("reason") if said.get("reason") in allowed else ticket.get("reason") if ticket.get("reason") in allowed else None
        if reason:
            ticket["reason"] = reason
        else:
            ticket.pop("reason", None)
        if said["move"] in ("mine", "not_started"):
            ticket["prompt"] = short(said.get("prompt") or ticket.get("prompt") or "Continue %s: %s." % (ticket_id, ticket["title"]), 600)
        else:
            ticket.pop("prompt", None)
        for key in VOLATILE:
            same_wait = key != "waiting_since" or (before and before.get("move") == "theirs" and before.get("waiting_on") == ticket.get("waiting_on"))
            if before and before.get(key) and key not in ticket and same_wait and (key != "waiting_since" or ticket["move"] == "theirs"):
                ticket[key] = before[key]
        # News is a ticket that moved or whose facts changed. New wording alone is not news.
        moved = before is None or not one["unchanged"] or any(before.get(key) != ticket.get(key) for key in ("stage", "move", "waiting_on"))
        if moved and old.get("at"):
            ticket["changed_at"] = stamp
        elif before and before.get("changed_at"):
            ticket["changed_at"] = before["changed_at"]
        ticket["facts"] = kept.get("facts")
        if kept.get("comments"):
            ticket["comments"] = kept["comments"]
        for field in TALK_FIELDS.values():
            if kept.get(field):
                ticket[field] = kept[field]
        ticket["new"] = (ticket.get("changed_at") or "")[:10] == stamp[:10]
        # What the rules said, kept beside the agent's answer so the two can be compared (`tickets watch compare`).
        ticket["rule"] = {key: one["judged"].get(key) for key in COMPARED if one["judged"].get(key)}
        tickets[ticket_id] = {key: value for key, value in ticket.items() if value is not None}

    mine = lambda ticket_id: tickets.get(ticket_id, {}).get("move") == "mine" and tickets[ticket_id].get("mine") is not False  # noqa: E731
    by_rule = {one["ticket"]: one for one in run["focus"]}
    focus = [by_rule[one["ticket"]] if one["ticket"] in overruled else
             {"ticket": one["ticket"], "text": short(one.get("text"), 300), "why": short(one.get("why"), 300)}
             for one in answer.get("focus") or [] if isinstance(one, dict) and mine(one.get("ticket"))
             and (one["ticket"] not in overruled or one["ticket"] in by_rule)][:3]
    dropped = {key for key in answer.get("drop_mismatches") or [] if isinstance(key, str)}
    mismatches = {one["key"]: dict(one) for one in run["mismatches"] if one["key"] not in dropped}
    for one in answer.get("mismatches") or []:
        if isinstance(one, dict) and isinstance(one.get("key"), str) and re.match(r"^[A-Za-z0-9]+-\d+:[a-z0-9-]{2,40}$", one["key"]) and one.get("text"):
            mismatches[one["key"]] = {"key": one["key"], "ticket": one["key"].split(":")[0], "text": short(one["text"], 300), "by": "agent"}
    merged = {"by": "agent", "folder": run.get("folder"), "tickets": tickets, "mismatches": list(mismatches.values()),
              "focus": focus if judged_by_agent and (focus or not answer.get("focus")) else [one for one in run["focus"] if mine(one.get("ticket"))],
              "could_not_check": run["could_not_check"]}
    return merged, judged_by_agent


def same(run, old):
    def plain(tickets):
        return {key: {name: value for name, value in ticket.items() if name not in VOLATILE} for key, ticket in (tickets or {}).items()}
    return (plain(run["tickets"]) == plain(old.get("tickets")) and run["focus"] == (old.get("focus") or [])
            and run["could_not_check"] == (old.get("could_not_check") or [])
            # The label a mismatch's button adds counts too, so mismatches saved before it get it on the next check.
            and [(one["key"], one["text"], one.get("label")) for one in run["mismatches"]]
            == [(one.get("key"), one.get("text"), one.get("label")) for one in old.get("mismatches") or []])


def status_file(project):
    return os.path.join(paths.CACHE, "watch-%s.json" % project)


def last_status(project):
    try:
        with open(status_file(project)) as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return {}


# ---- what this machine can read ----

def azure_organizations(only=None):
    """The organizations of one project, or of every project read with the shared sign-in: one with a token of its
    own is left out of those."""
    found = []
    try:
        with open(paths.projects_file()) as handle:
            listed = json.load(handle).get("projects", {})
    except (OSError, ValueError):
        listed = {}
    for name, project in listed.items():
        if (only and name != only) or (not only and own_token("azure", name)):
            continue
        project = dict(project, name=name, root=os.path.expanduser(project.get("root") or ""))
        for entry in project.get("azure_devops") or []:
            try:
                organization = azure_organization(project, entry)
            except Unreadable:
                continue
            if organization not in found:
                found.append(organization)
    return found


def jira_row(site):
    if os.environ.get("JIRA_EMAIL") and os.environ.get("JIRA_API_TOKEN"):
        return {"ready": True, "how": "a token in JIRA_API_TOKEN, for %s" % site, "site": site}
    if jira_login(site):
        return {"ready": True, "how": "an API token saved for %s" % site, "token": "saved", "site": site}
    return {"ready": False, "token": "offer", "site": site, "email": True,
            "how": "your Atlassian email and an API token made at id.atlassian.com/manage-profile/security/api-tokens, for %s" % site}


def talk_rows():
    """Slack and Wispr Flow: neither is needed, so a row that is not set up says what it would add."""
    rows = {}
    if talk_connected("wispr"):
        rows["wispr"] = {"ready": True, "how": "its MCP server, signed in. Meetings whose notes name an open ticket are shown with it",
                         "connect": "connected"}
    else:
        rows["wispr"] = {"ready": False, "optional": True, "connect": "offer",
                         "how": "optional. Connect opens Wispr Flow in your browser; then each open ticket shows the meetings whose notes name it"}
    if talk_connected("slack"):
        rows["slack"] = {"ready": True, "token": "saved",
                         "how": "a user token, read through Slack's MCP server. Messages that name an open ticket are shown with it"}
    else:
        rows["slack"] = {"ready": False, "optional": True, "token": "offer", "token_kind": "Slack user token (xoxp-)", "link": SLACK_HOW,
                         "how": "optional. Paste the User OAuth Token (xoxp-) of a Slack app of your own, made from examples/slack-app.json "
                                "with its MCP Server turned on under Agents, and each open ticket shows the messages that name it. Make the app at"}
    return rows


OWN_WHAT = {"linear": ("a Linear API key", LINEAR_KEY_PAGE), "azure": ("an Azure DevOps personal access token", None),
            "github": ("a GitHub token", GITHUB_TOKEN_PAGE), "slack": ("a Slack user token", SLACK_HOW),
            "jira": ("an Atlassian email and API token", "https://id.atlassian.com/manage-profile/security/api-tokens"),
            "wispr": ("a Wispr Flow sign-in", None)}


def project_readiness(project):
    """The sources one project reads: its tracker, git, the pull request hosts it lists, and Slack and Wispr Flow.
    Each says whether it is read with the shared sign-in or the project's own, and offers only what changes this
    project: its own sign-in (`own`), and for Slack and Wispr Flow turning them off here (`off`). The shared
    sign-ins are changed in Settings for all projects."""
    try:
        described = load_project(project)
    except (OSError, ValueError, KeyError):
        described = {}
    uses = ["git", tracker_of(described)] + (["github"] if described.get("github_owners") else []) \
        + (["azure"] if described.get("azure_devops") else []) + list(TALKERS)
    shared = readiness()
    off = talk_off(described)
    rows = {}
    for key in uses:
        if key == "git":
            rows[key] = shared["git"]
            continue
        if key == "jira":
            site = jira_site((described.get("jira") or {}).get("site"))
            if not site:
                rows[key] = {"ready": False, "how": "name the project's Jira site in Sources above"}
                continue
            base = dict(jira_row(site), site=site)
        else:
            base = shared.get(key) or {"ready": False, "how": ""}
        row = {name: base[name] for name in ("ready", "how", "optional", "site") if name in base}
        what, link = OWN_WHAT[key]
        if key == "azure":
            link = next((azure_token_page(one) for one in azure_organizations(project)), None)
        if own_saved(key, project):
            row = dict(row, ready=True, own="saved", own_link=link, shared_ready=bool(base.get("ready")),
                       how="%s of this project's own, used instead of the one in Settings for all projects" % what)
        else:
            row = dict(row, own="offer", own_link=link)
            if not row.get("ready"):
                row["how"] = "not connected for all projects. Connect it in Settings for all projects, or give this project %s of its own" % what
            else:
                row["how"] = "as in Settings for all projects: " + row["how"]
        if key in TALKERS:
            row["optional"] = True
            if key in off:
                row = {"ready": False, "optional": True, "off": "on", "how": "turned off for this project only"}
            elif row.get("ready"):
                row["off"] = "off"
        rows[key] = row
    return rows


def readiness(project=None):
    """What each source is read with. `connect` marks the ones the Settings page can connect with a button.
    With a project, what project_readiness says."""
    rows = {"git": {"ready": bool(shutil.which("git")), "how": "the repositories on this machine"}}
    if project:
        return project_readiness(project)
    signed_in = bool(shutil.which("gh")) and subprocess.run(["gh", "auth", "status"], capture_output=True, stdin=subprocess.DEVNULL).returncode == 0
    rows["github"] = {"ready": signed_in, "how": "the gh command" if signed_in else "install gh and run: gh auth login"}

    organizations = azure_organizations()
    trying = mcp.TRYING.get("azure") or {}
    if os.environ.get("AZURE_DEVOPS_PAT") or os.environ.get("AZURE_DEVOPS_EXT_PAT"):
        rows["azure"] = {"ready": True, "how": "a token in AZURE_DEVOPS_PAT"}
    elif azure_pat():
        rows["azure"] = {"ready": True, "how": "a personal access token saved on this machine", "token": "saved"}
    elif not organizations:
        rows["azure"] = {"ready": False, "how": "no project here keeps its pull requests in Azure DevOps"}
    elif all(mcp.azure_connected(one) for one in organizations):
        rows["azure"] = {"ready": True, "how": "its MCP server, signed in for %s" % names(organizations), "connect": "connected"}
    else:
        try:
            azure_auth()
            # The az command works, but a token can still be saved instead: it is read before the az command.
            rows["azure"] = {"ready": True, "how": "the az command", "connect": "offer",
                             "token": "offer", "token_link": azure_token_page(organizations[0])}
        except Unreadable:
            rows["azure"] = {"ready": False, "token": "offer", "link": azure_token_page(organizations[0]),
                             "how": "paste a personal access token with the Code (Read) scope. Make one at"}
    if trying.get("state") == "connecting" and time.time() - trying.get("at", 0) < 300:
        rows["azure"].update(connect="connecting", how="waiting for the sign-in in your browser")
    elif trying.get("state") == "failed" and time.time() - trying.get("at", 0) < 120 and not rows["azure"]["ready"]:
        rows["azure"]["how"] = "could not connect: %s" % trying.get("error")

    sites = jira_sites()
    if sites:
        # One row for every Jira site a project reads; each signs in on its own.
        rows["jira"] = jira_row(sites[0]) if len(sites) == 1 else {
            "ready": all(jira_login(site) for site in sites), "how": "a token for each site below", "sites": [dict(jira_row(site), site=site) for site in sites]}
    if linear_key():
        rows["linear"] = {"ready": True, "how": "an API key on this machine"}
    elif linear_connected():
        rows["linear"] = {"ready": True, "how": "its MCP server, signed in", "connect": "connected"}
    else:
        rows["linear"] = {"ready": False, "how": "Connect opens Linear in your browser to approve read access", "connect": "offer"}
    rows.update(talk_rows())
    return rows


def main():
    import state as store
    args = sys.argv[1:]
    if args and args[0] in ("on", "off"):
        store.save_settings({"watch": args[0] == "on"})
        print(json.dumps({"watch": args[0] == "on", "note": "the board picks this up within a minute; no restart needed"}, indent=1))
        return 0
    if args and args[0] == "compare":
        for name in ([args[args.index("--project") + 1]] if "--project" in args[:-1] else store.projects()):
            print(json.dumps(dict(compare(store.load(name)), project=name), indent=1, ensure_ascii=False))
        return 0
    if args and args[0] == "status":
        config = store.board_config()
        print(json.dumps({"watch": bool(config.get("watch")), "every_minutes": config.get("watch_minutes") or 2,
                          "sources": readiness(),
                          "last": {name: {key: value for key, value in last_status(name).items() if key != "run"} for name in store.projects()}}, indent=1))
        return 0
    given = lambda flag: args[args.index(flag) + 1] if flag in args and args.index(flag) + 1 < len(args) else None  # noqa: E731
    ticket = given("--ticket")
    if "--agent" in args and not ticket:
        print("--agent goes with --ticket: it asks the agent about that one ticket", file=sys.stderr)
        return 2
    if ticket and (not store.TICKET.match(ticket) or not given("--project")):
        print("--ticket takes a ticket id such as ABC-1, and needs --project", file=sys.stderr)
        return 2
    wanted = [given("--project")] if given("--project") else list(store.projects())
    for name in wanted:
        store.check_name(name)
        result = store.auto_check(name, dry_run="--dry-run" in args, ticket=ticket.upper() if ticket else None, agent="--agent" in args)
        print(json.dumps(result, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
