#!/usr/bin/env python3
"""tickets act: read one ticket, or change it, in the tracker its project reads (Linear or Jira).

  tickets act show ABC-1 [--project NAME]
      the ticket's title, status, assignee and priority, and what each can be set to

  tickets act do ABC-1 [--project NAME] [--status NAME] [--assignee NAME|me|none]
                       [--priority urgent|high|medium|low|none] [--comment TEXT]
                       [--label NAME|merged|staging|production] [--ignore] [--snooze YYYY-MM-DD]
      change it, and print what changed. --label adds one label that already exists in Linear (merged, staging and
      production pick the label that says that stage, such as In Staging or Done) and removes none.
      --ignore and --snooze change only the board.

This is the one part of the repository that writes to a ticket, and only when a person asked: the
ticket-take-action skill calls it, and the board runs that skill when someone types what to do on a
ticket's card. With TICKETS_ACT_ONLY set, it refuses every ticket but that one.

A name that fits more than one person or status, or none, changes nothing: the answer lists the
choices instead, so the agent can say which were meant rather than guess.
"""
import argparse
import base64
import json
import os
import re
import sys
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paths  # noqa: E402
import pulls  # noqa: E402
import watch  # noqa: E402
from pulls import Refused, pick  # noqa: E402  one error type for the ticket and its pull requests

TICKET = re.compile(r"^[A-Za-z][A-Za-z0-9]*-\d+$")
PRIORITIES = ["none", "urgent", "high", "medium", "low"]   # Linear's numbers are the index
LINEAR = "https://api.linear.app/graphql"


WRITE_SIGN_IN = ("Linear is connected for reading only. Take action needs its own sign-in that may change tickets: "
                 "press Connect Linear for Take action on the card, or add a Linear API key for the project in Settings")


def projects():
    with open(paths.projects_file()) as handle:
        return json.load(handle).get("projects", {})


def project_for(ticket, wanted=None):
    """The project named, else the one whose ticket prefixes hold this ticket's."""
    listed = projects()
    if wanted:
        if wanted not in listed:
            raise Refused("there is no project called %s" % wanted)
        return watch.load_project(wanted)
    prefix = ticket.split("-")[0].upper()
    found = [name for name, one in listed.items() if prefix in [p.upper() for p in one.get("ticket_prefixes") or []]]
    if len(found) != 1:
        raise Refused("no project lists the prefix %s; pass --project" % prefix if not found
                      else "several projects list the prefix %s; pass --project" % prefix, sorted(found))
    return watch.load_project(found[0])


def label_for(wanted, names):
    """The one existing label `wanted` names. A stage (merged, staging, production) is the label that says it, as the
    check reads labels; any other word is a label's name. Labels are never made here: none that fits changes nothing."""
    if wanted in watch.LANDED:
        fits = sorted(name for name in names if watch.label_stage([name]) == wanted)
        if len(fits) == 1:
            return fits[0]
        words = {"merged": "Merged", "staging": "On Staging", "production": "Done"}[wanted]
        raise Refused("Linear has no label that says %s: add one such as %s in Linear first" % (wanted, words) if not fits
                      else "more than one label says %s: say which" % wanted, fits)
    return pick(wanted, sorted(names), "label")


def send(url, headers, body=None, method=None):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, method=method or ("POST" if data else "GET"),
                                     headers=dict({"Content-Type": "application/json", "Accept": "application/json",
                                                   "User-Agent": "tickets-board"}, **headers))
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            text = response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        detail = error.read(300).decode("utf-8", "replace").strip().replace("\n", " ")
        raise Refused("the tracker answered %d %s" % (error.code, detail[:200]))
    except (urllib.error.URLError, OSError) as error:
        raise Refused("the tracker could not be reached (%s)" % getattr(error, "reason", error))
    return json.loads(text) if text.strip() else {}


EXTRA = ("remove_label", "title", "estimate", "due", "relate", "blocks", "blocked_by")


def amount(text):
    """An estimate as given: a number, or None for "none"."""
    if str(text).lower() in ("none", "no", "clear"):
        return None
    value = float(text)
    return int(value) if value == int(value) else value


def day(text):
    """A due date as given: YYYY-MM-DD, or None for "none"."""
    return None if str(text).lower() in ("none", "no", "clear") else text


# ---- Linear, with an API key ----

class LinearKey:
    def __init__(self, key):
        self.key = key

    def ask(self, query, variables=None):
        answer = send(LINEAR, {"Authorization": self.key}, {"query": query, "variables": variables or {}})
        if answer.get("errors"):
            raise Refused("Linear refused: %s" % str(answer["errors"][0].get("message"))[:200])
        return answer.get("data") or {}

    def issue(self, ticket):
        data = self.ask("""query($id: String!) { issue(id: $id) {
          id identifier title url priority estimate dueDate state { name } assignee { name displayName } labels { nodes { id name } }
          team { id states { nodes { id name type } } members(first: 250) { nodes { id name displayName active } } } } }""",
                        {"id": ticket})
        issue = data.get("issue")
        if not issue:
            raise Refused("Linear has no ticket %s" % ticket)
        return issue

    def people(self, issue):
        return [one for one in issue["team"]["members"]["nodes"] if one.get("active", True)]

    def show(self, ticket):
        issue = self.issue(ticket)
        return {"id": issue["identifier"], "title": issue["title"], "url": issue["url"], "tracker": "Linear",
                "status": issue["state"]["name"], "assignee": (issue.get("assignee") or {}).get("name"),
                "priority": PRIORITIES[issue.get("priority") or 0],
                "statuses": [one["name"] for one in issue["team"]["states"]["nodes"]],
                "people": sorted(one["name"] for one in self.people(issue)), "priorities": PRIORITIES,
                "labels": [one["name"] for one in (issue.get("labels") or {}).get("nodes") or []],
                "estimate": issue.get("estimate"), "due": issue.get("dueDate")}

    def labels(self, issue):
        """The labels the ticket's team can use: its own and the workspace's, without groups. {name: id}"""
        got = self.ask("""query($team: ID) { issueLabels(first: 250, filter: {or: [{team: {id: {eq: $team}}}, {team: {null: true}}]}) {
          nodes { id name isGroup } } }""", {"team": issue["team"]["id"]})
        return {one["name"]: one["id"] for one in (got.get("issueLabels") or {}).get("nodes") or [] if not one.get("isGroup")}

    def other(self, ticket):
        found = self.ask("query($id: String!) { issue(id: $id) { id identifier } }", {"id": ticket}).get("issue")
        if not found:
            raise Refused("Linear has no ticket %s" % ticket)
        return found["id"]

    def do(self, ticket, status=None, assignee=None, priority=None, comment=None, label=None, remove_label=None, title=None,
           estimate=None, due=None, relate=None, blocks=None, blocked_by=None):
        issue = self.issue(ticket)
        change, done = {}, []
        # Every name is settled before anything is sent, so a name that fits nothing changes nothing.
        relations = [(self.other(other), kind, other, said) for other, kind, said in
                     ((relate, "related", "related to"), (blocks, "blocks", "blocks"), (blocked_by, "blocked_by", "blocked by")) if other]
        if remove_label:
            on = {one["name"]: one["id"] for one in (issue.get("labels") or {}).get("nodes") or []}
            gone = pick(remove_label, sorted(on), "label on the ticket")
        if label:
            labels = self.labels(issue)
            name = label_for(label, labels)
            if name in [one["name"] for one in (issue.get("labels") or {}).get("nodes") or []]:
                done.append("label %s was already there" % name)
            else:
                got = self.ask("mutation($id: String!, $label: String!) { issueAddLabel(id: $id, labelId: $label) { success } }",
                               {"id": issue["id"], "label": labels[name]})
                if not (got.get("issueAddLabel") or {}).get("success"):
                    raise Refused("Linear did not add the label")
                done.append("label + %s" % name)
        if remove_label:
            got = self.ask("mutation($id: String!, $label: String!) { issueRemoveLabel(id: $id, labelId: $label) { success } }",
                           {"id": issue["id"], "label": on[gone]})
            if not (got.get("issueRemoveLabel") or {}).get("success"):
                raise Refused("Linear did not remove the label")
            done.append("label − %s" % gone)
        if title:
            change["title"] = title
            done.append("title: %s → %s" % (issue["title"], title))
        if estimate is not None:
            change["estimate"] = amount(estimate)
            done.append("estimate: %s → %s" % (issue.get("estimate") or "none", change["estimate"] if change["estimate"] is not None else "none"))
        if due is not None:
            change["dueDate"] = day(due)
            done.append("due: %s → %s" % (issue.get("dueDate") or "none", change["dueDate"] or "none"))
        if status:
            states = {one["name"]: one["id"] for one in issue["team"]["states"]["nodes"]}
            name = pick(status, list(states), "status")
            change["stateId"] = states[name]
            done.append("status: %s → %s" % (issue["state"]["name"], name))
        if assignee:
            before = (issue.get("assignee") or {}).get("name") or "nobody"
            if assignee.lower() in ("none", "nobody", "unassigned"):
                change["assigneeId"] = None
                done.append("assignee: %s → nobody" % before)
            else:
                if assignee.lower() == "me":
                    me = self.ask("query { viewer { id name } }")["viewer"]
                    person = {"id": me["id"], "name": me["name"]}
                else:
                    people = self.people(issue)
                    names = {}
                    for one in people:
                        names.setdefault(one["name"], one)
                        if one.get("displayName"):
                            names.setdefault(one["displayName"], one)
                    person = names[pick(assignee, sorted(names), "person on the team")]
                change["assigneeId"] = person["id"]
                done.append("assignee: %s → %s" % (before, person["name"]))
        if priority:
            name = pick(priority, PRIORITIES, "priority")
            change["priority"] = PRIORITIES.index(name)
            done.append("priority: %s → %s" % (PRIORITIES[issue.get("priority") or 0], name))
        if change:
            got = self.ask("mutation($id: String!, $input: IssueUpdateInput!) { issueUpdate(id: $id, input: $input) { success } }",
                           {"id": issue["id"], "input": change})
            if not (got.get("issueUpdate") or {}).get("success"):
                raise Refused("Linear did not save the change")
        if comment:
            got = self.ask("mutation($input: CommentCreateInput!) { commentCreate(input: $input) { success } }",
                           {"input": {"issueId": issue["id"], "body": comment}})
            if not (got.get("commentCreate") or {}).get("success"):
                raise Refused("Linear did not save the comment" + (" (the other changes were saved)" if change else ""))
            done.append("commented")
        for other_id, kind, other, said in relations:
            one, two = (other_id, issue["id"]) if kind == "blocked_by" else (issue["id"], other_id)
            got = self.ask("mutation($input: IssueRelationCreateInput!) { issueRelationCreate(input: $input) { success } }",
                           {"input": {"issueId": one, "relatedIssueId": two, "type": "related" if kind == "related" else "blocks"}})
            if not (got.get("issueRelationCreate") or {}).get("success"):
                raise Refused("Linear did not link %s (made before it: %s)" % (other, "; ".join(done) or "nothing"))
            done.append("%s %s" % (said, other))
        return {"id": issue["identifier"], "url": issue["url"], "done": done}


# ---- Linear, through its MCP server, with Take action's own sign-in (the check's reads only) ----

class LinearMcp:
    def __init__(self):
        import mcp
        try:
            self.server = mcp.linear_write()
        except (mcp.SignIn, mcp.Failed):
            raise Refused(WRITE_SIGN_IN, connect="linear-write")

    def call(self, tool, arguments):
        import mcp
        try:
            return self.server.call(tool, arguments)
        except mcp.Failed as error:
            if "not found" in str(error).lower():
                raise Refused(WRITE_SIGN_IN, connect="linear-write")
            raise Refused("Linear: %s" % error)

    def issue(self, ticket):
        issue = self.call("get_issue", {"id": ticket})
        if not isinstance(issue, dict) or not issue.get("id"):
            raise Refused("Linear has no ticket %s" % ticket)
        return issue

    def team(self, issue):
        team = issue.get("team") or issue.get("teamId")
        return team.get("name") if isinstance(team, dict) else team

    def people(self, issue):
        """The active people on the ticket's team: {name: id}."""
        found, cursor, team = {}, None, self.team(issue)
        for _ in range(5):
            got = self.call("list_users", dict({"team": team, "limit": 250} if team else {"limit": 250}, **({"cursor": cursor} if cursor else {})))
            listed = got.get("users") if isinstance(got, dict) else got
            for one in listed or []:
                if isinstance(one, dict) and one.get("name") and one.get("isActive", True):
                    found.setdefault(one["name"], one.get("id") or one["name"])
            cursor = got.get("cursor") if isinstance(got, dict) else None
            if not (isinstance(got, dict) and got.get("hasNextPage") and cursor):
                break
        return found

    def statuses(self, issue):
        team = self.team(issue)
        got = self.call("list_issue_statuses", {"team": team}) if team else []
        got = got.get("statuses") if isinstance(got, dict) else got
        return [one.get("name") for one in got or [] if isinstance(one, dict) and one.get("name")]

    def show(self, ticket):
        issue = self.issue(ticket)
        status = issue.get("status") or issue.get("state")
        assignee = issue.get("assignee")
        priority = issue.get("priority")
        return {"id": issue.get("identifier") or ticket, "title": issue.get("title"), "url": issue.get("url"), "tracker": "Linear",
                "status": status.get("name") if isinstance(status, dict) else status,
                "assignee": assignee.get("name") if isinstance(assignee, dict) else assignee,
                "priority": (priority.get("name") if isinstance(priority, dict) else priority),
                "statuses": self.statuses(issue), "priorities": PRIORITIES, "people": sorted(self.people(issue)),
                "labels": watch.label_names(issue.get("labels")), "estimate": issue.get("estimate"), "due": issue.get("dueDate")}

    def labels(self, issue):
        """The labels the ticket's team can use, by name."""
        team, found, cursor = self.team(issue), [], None
        for _ in range(5):
            got = self.call("list_issue_labels", dict({"team": team, "limit": 250} if team else {"limit": 250}, **({"cursor": cursor} if cursor else {})))
            listed = got.get("labels") if isinstance(got, dict) else got
            found += [one.get("name") for one in listed or [] if isinstance(one, dict) and one.get("name")
                      and not one.get("isGroup") and not one.get("retiredAt")]
            cursor = got.get("cursor") if isinstance(got, dict) else None
            if not (isinstance(got, dict) and got.get("hasNextPage") and cursor):
                break
        return found

    def do(self, ticket, status=None, assignee=None, priority=None, comment=None, label=None, remove_label=None, title=None,
           estimate=None, due=None, relate=None, blocks=None, blocked_by=None):
        issue = self.issue(ticket)
        change, done = {"id": ticket}, []
        if remove_label:
            name = pick(remove_label, watch.label_names(issue.get("labels")), "label on the ticket")
            change["removeLabels"] = [name]
            done.append("label − %s" % name)
        if title:
            change["title"] = title
            done.append("title → %s" % title)
        if estimate is not None:
            change["estimate"] = amount(estimate)
            done.append("estimate → %s" % (change["estimate"] if change["estimate"] is not None else "none"))
        if due is not None:
            change["dueDate"] = day(due)
            done.append("due → %s" % (change["dueDate"] or "none"))
        for other, key, said in ((relate, "relatedTo", "related to"), (blocks, "blocks", "blocks"), (blocked_by, "blockedBy", "blocked by")):
            if other:
                change[key] = [other]
                done.append("%s %s" % (said, other))
        if label:
            name = label_for(label, self.labels(issue))
            if name in watch.label_names(issue.get("labels")):
                done.append("label %s was already there" % name)
            else:
                change["addLabels"] = [name]
                done.append("label + %s" % name)
        if status:
            options = self.statuses(issue)
            name = pick(status, options, "status") if options else status
            change["state"] = name
            done.append("status → %s" % name)
        if assignee:
            if assignee.lower() in ("none", "nobody", "unassigned"):
                change["assignee"], name = None, "nobody"
            elif assignee.lower() == "me":
                change["assignee"], name = "me", "me"
            else:
                people = self.people(issue)
                name = pick(assignee, sorted(people), "person on the team") if people else assignee
                change["assignee"] = people.get(name, name)
            done.append("assignee: %s → %s" % (issue.get("assignee") or "nobody", name))
        if priority:
            name = pick(priority, PRIORITIES, "priority")
            change["priority"] = PRIORITIES.index(name)
            done.append("priority → %s" % name)
        if len(change) > 1:
            self.call("save_issue", change)
        if comment:
            self.call("save_comment", {"issueId": ticket, "body": comment})
            done.append("commented")
        return {"id": ticket, "url": issue.get("url"), "done": done}


# ---- Jira ----

class Jira:
    def __init__(self, project):
        self.site = watch.jira_site((project.get("jira") or {}).get("site"))
        login = watch.jira_login(self.site, project["name"]) if self.site else None
        if not login:
            raise Refused("Jira is not connected for %s: connect it in Settings" % project["name"])
        self.base = watch.jira_base(self.site)
        self.auth = {"Authorization": "Basic " + base64.b64encode(("%s:%s" % login).encode()).decode()}

    def ask(self, path, body=None, method=None):
        return send(self.base + path, self.auth, body, method)

    def issue(self, ticket):
        return self.ask("/rest/api/3/issue/%s?fields=summary,status,assignee,priority,labels,duedate" % ticket)

    def people(self, ticket):
        got = self.ask("/rest/api/3/user/assignable/search?issueKey=%s&maxResults=200" % ticket)
        return [one for one in got if isinstance(one, dict) and one.get("active", True)]

    def show(self, ticket):
        issue = self.issue(ticket)
        fields = issue.get("fields") or {}
        moves = self.ask("/rest/api/3/issue/%s/transitions" % ticket).get("transitions") or []
        return {"id": issue["key"], "title": fields.get("summary"), "url": "https://%s/browse/%s" % (self.site, issue["key"]),
                "tracker": "Jira", "status": (fields.get("status") or {}).get("name"),
                "assignee": (fields.get("assignee") or {}).get("displayName"),
                "priority": (fields.get("priority") or {}).get("name"),
                "statuses": sorted({(one.get("to") or {}).get("name") or one.get("name") for one in moves}),
                "people": sorted(one.get("displayName") for one in self.people(ticket)),
                "priorities": [one.get("name") for one in self.ask("/rest/api/3/priority")],
                "labels": fields.get("labels") or [], "due": fields.get("duedate")}

    def do(self, ticket, status=None, assignee=None, priority=None, comment=None, label=None, remove_label=None, title=None,
           estimate=None, due=None, relate=None, blocks=None, blocked_by=None):
        if label in watch.LANDED:
            raise Refused("a stage's label is for Linear tickets only: on Jira, name the label")
        if estimate is not None:
            raise Refused("setting an estimate is for Linear tickets only")
        # Every name is settled before anything is sent, so a name that fits nobody changes nothing.
        issue = self.issue(ticket)
        fields = issue.get("fields") or {}
        steps, done = [], []
        edit = {}
        if label:
            if label in (fields.get("labels") or []):
                done.append("label %s was already there" % label)
            else:
                edit.setdefault("labels", []).append({"add": label.replace(" ", "-")})
                done.append("label + %s" % label.replace(" ", "-"))
        if remove_label:
            name = pick(remove_label, fields.get("labels") or [], "label on the ticket")
            edit.setdefault("labels", []).append({"remove": name})
            done.append("label − %s" % name)
        set_fields = {}
        if title:
            set_fields["summary"] = title
            done.append("title: %s → %s" % (fields.get("summary"), title))
        if due is not None:
            set_fields["duedate"] = day(due)
            done.append("due: %s → %s" % (fields.get("duedate") or "none", day(due) or "none"))
        if edit or set_fields:
            steps.append(("/rest/api/3/issue/%s" % ticket, dict({"update": edit} if edit else {}, **({"fields": set_fields} if set_fields else {})), "PUT"))
        for other, kind, said in ((relate, "Relates", "related to"), (blocks, "Blocks", "blocks"), (blocked_by, "Blocks", "blocked by")):
            if other:
                outward, inward = (other, ticket) if said == "blocked by" else (ticket, other)
                steps.append(("/rest/api/3/issueLink", {"type": {"name": kind}, "outwardIssue": {"key": outward}, "inwardIssue": {"key": inward}}, None))
                done.append("%s %s" % (said, other))
        if status:
            moves = self.ask("/rest/api/3/issue/%s/transitions" % ticket).get("transitions") or []
            by_name = {}
            for one in moves:
                by_name.setdefault((one.get("to") or {}).get("name") or one.get("name"), one["id"])
            name = pick(status, sorted(by_name), "status this ticket can move to")
            steps.append(("/rest/api/3/issue/%s/transitions" % ticket, {"transition": {"id": by_name[name]}}, None))
            done.append("status: %s → %s" % ((fields.get("status") or {}).get("name"), name))
        if assignee:
            before = (fields.get("assignee") or {}).get("displayName") or "nobody"
            if assignee.lower() in ("none", "nobody", "unassigned"):
                account, name = None, "nobody"
            elif assignee.lower() == "me":
                me = self.ask("/rest/api/3/myself")
                account, name = me["accountId"], me.get("displayName")
            else:
                people = {one["displayName"]: one["accountId"] for one in self.people(ticket)}
                name = pick(assignee, sorted(people), "person who can take this ticket")
                account = people[name]
            steps.append(("/rest/api/3/issue/%s/assignee" % ticket, {"accountId": account}, "PUT"))
            done.append("assignee: %s → %s" % (before, name))
        if priority:
            names = [one.get("name") for one in self.ask("/rest/api/3/priority")]
            name = pick(priority, names, "priority")
            steps.append(("/rest/api/3/issue/%s" % ticket, {"fields": {"priority": {"name": name}}}, "PUT"))
            done.append("priority: %s → %s" % ((fields.get("priority") or {}).get("name"), name))
        if comment:
            paragraphs = [{"type": "paragraph", "content": [{"type": "text", "text": part}]}
                          for part in comment.split("\n\n") if part.strip()]
            steps.append(("/rest/api/3/issue/%s/comment" % ticket, {"body": {"type": "doc", "version": 1, "content": paragraphs}}, None))
            done.append("commented")
        for number, (path, body, method) in enumerate(steps):
            try:
                self.ask(path, body, method)
            except Refused as error:
                raise Refused("%s%s" % (error, " (%d of %d changes were made before it)" % (number, len(steps)) if number else ""))
        return {"id": issue["key"], "url": "https://%s/browse/%s" % (self.site, issue["key"]), "done": done}


def tracker_for(project):
    if project.get("tracker") == "jira":
        return Jira(project)
    key = watch.linear_key(project["name"])
    if key:
        return LinearKey(key)
    return LinearMcp()


def readiness(name):
    """{} when Take action can change this project's tickets, else {"connect": the sign-in it needs, "why": ...}.
    Jira is read and written with the same token, so it needs nothing more."""
    import mcp
    try:
        project = watch.load_project(name)
    except (OSError, ValueError, KeyError, TypeError):
        return {}
    if project.get("tracker") == "jira" or watch.linear_key(name) or mcp.connected("linear-write"):
        return {}
    return {"connect": "linear-write", "why": WRITE_SIGN_IN}


def options(name, ticket):
    """For the board's Status menu: the ticket as the tracker has it, and the statuses it can move to."""
    project = project_for(ticket, name)
    return tracker_for(project).show(ticket)


def direct(name, ticket, status=None, comment=None, assignee=None, label=None):
    """The board's own quick actions, with no agent: a status or a person picked from a menu, a comment sent as typed,
    or the label of the stage git shows, from a mismatch's button."""
    project = project_for(ticket, name)
    return tracker_for(project).do(ticket, status=status, assignee=assignee, comment=comment, label=label)


def keep_result(answer):
    """What the run changed, for the board, which runs the agent with TICKETS_ACT_RESULT: Done only when something was."""
    where = os.environ.get("TICKETS_ACT_RESULT")
    if not where:
        return
    try:
        with open(where) as handle:
            kept = json.load(handle)
    except (OSError, ValueError):
        kept = {"done": [], "refused": []}
    for key in ("done", "refused"):
        kept[key] += answer.get(key) if isinstance(answer.get(key), list) else [answer[key]] if answer.get(key) else []
    if answer.get("connect"):
        kept["connect"] = answer["connect"]
    try:
        with open(where, "w") as handle:
            json.dump(kept, handle, ensure_ascii=False)
    except OSError:
        pass


def board_only(project, ticket, ignore, snooze):
    """--ignore and --snooze: the board's own decisions, as its Dismiss and Snooze buttons make them."""
    import state
    done = []
    if ignore:
        state.decide(project["name"], "dismiss", ticket, note="ignored with Take action")
        done.append("ignored on the board")
    if snooze:
        state.decide(project["name"], "snooze", ticket, until=snooze)
        done.append("snoozed on the board until %s" % snooze)
    return done


def main(argv=None):
    parser = argparse.ArgumentParser(prog="tickets act", description="Read or change one ticket.")
    parser.add_argument("what", choices=["show", "do"])
    parser.add_argument("ticket")
    parser.add_argument("--project")
    parser.add_argument("--status")
    parser.add_argument("--assignee")
    parser.add_argument("--priority")
    parser.add_argument("--comment")
    parser.add_argument("--label")
    parser.add_argument("--remove-label")
    parser.add_argument("--title")
    parser.add_argument("--estimate")
    parser.add_argument("--due")
    parser.add_argument("--relate")
    parser.add_argument("--blocks")
    parser.add_argument("--blocked-by")
    parser.add_argument("--ignore", action="store_true")
    parser.add_argument("--snooze")
    # One of the ticket's own pull requests, as the board linked them on its card.
    parser.add_argument("--pr")
    parser.add_argument("--pr-comment")
    parser.add_argument("--thread")
    parser.add_argument("--pr-reply")
    parser.add_argument("--resolve", action="store_true")
    parser.add_argument("--pr-reviewer")
    parser.add_argument("--pr-approve", action="store_true")
    parser.add_argument("--pr-draft", action="store_true")
    parser.add_argument("--pr-ready", action="store_true")
    parser.add_argument("--pr-merge", nargs="?", const="")
    parser.add_argument("--pr-close", action="store_true")
    args = parser.parse_args(argv)
    ticket = args.ticket.upper()
    try:
        if not TICKET.match(ticket):
            raise Refused("a ticket looks like ABC-1")
        only = (os.environ.get("TICKETS_ACT_ONLY") or "").upper()
        if only and ticket != only:
            raise Refused("this run may act only on %s" % only)
        if args.snooze and not re.match(r"^\d{4}-\d{2}-\d{2}$", args.snooze):
            raise Refused("--snooze takes a date, YYYY-MM-DD")
        if args.due is not None and not re.match(r"^(\d{4}-\d{2}-\d{2}|none)$", args.due, re.IGNORECASE):
            raise Refused("--due takes a date, YYYY-MM-DD, or none")
        if args.estimate is not None:
            try:
                amount(args.estimate)
            except ValueError:
                raise Refused("--estimate takes a number, or none")
        for other in (args.relate, args.blocks, args.blocked_by):
            if other and (not TICKET.match(other) or other.upper() == ticket):
                raise Refused("a linked ticket looks like ABC-2, and is not %s itself" % ticket)
        if args.pr_draft and args.pr_ready:
            raise Refused("draft or ready, not both")
        project = project_for(ticket, args.project)
        if args.what == "show":
            answer = tracker_for(project).show(ticket)
            answer["project"] = project["name"]
            answer["pull_requests"] = pulls.show(project["name"], ticket)
        else:
            ticket_changes = {"status": args.status, "assignee": args.assignee, "priority": args.priority, "comment": args.comment,
                              "label": args.label, "remove_label": args.remove_label, "title": args.title, "estimate": args.estimate,
                              "due": args.due, "relate": args.relate and args.relate.upper(), "blocks": args.blocks and args.blocks.upper(),
                              "blocked_by": args.blocked_by and args.blocked_by.upper()}
            ticket_changes = {key: value for key, value in ticket_changes.items() if value is not None and value != ""}
            # A flag left out is None; --pr-merge with no method is "", and --pr-ready is draft False: both are changes.
            pr_changes = {"comment": args.pr_comment, "thread": args.thread, "reply": args.pr_reply, "resolve": args.resolve or None,
                          "reviewer": args.pr_reviewer, "approve": args.pr_approve or None,
                          "draft": True if args.pr_draft else False if args.pr_ready else None,
                          "merge": None if args.pr_merge is None else args.pr_merge.lower(), "close": args.pr_close or None}
            pr_changes = {key: value for key, value in pr_changes.items() if value is not None}
            if not ticket_changes and not pr_changes and not args.ignore and not args.snooze:
                raise Refused("nothing to do: give a change to the ticket, to one of its pull requests, --ignore or --snooze")
            pr, steps = pulls.plan(project["name"], ticket, args.pr, pr_changes) if pr_changes else (None, [])
            answer = {"id": ticket, "done": []}
            if ticket_changes:
                answer = tracker_for(project).do(ticket, **ticket_changes)
            if pr_changes:
                try:
                    answer["done"] += pulls.run(pr, steps)
                except Refused as error:
                    if not answer["done"]:
                        raise
                    raise Refused("%s (the ticket's changes were made: %s)" % (error, "; ".join(answer["done"])), error.choices)
            answer["done"] += board_only(project, ticket, args.ignore, args.snooze)
            answer["project"] = project["name"]
            keep_result(answer)
        print(json.dumps(answer, ensure_ascii=False, indent=1))
        return 0
    except Refused as error:
        answer = {"refused": str(error), "choices": error.choices[:60]}
        if error.connect:
            answer["connect"] = error.connect
        keep_result(answer)
        print(json.dumps(answer, ensure_ascii=False, indent=1))
        return 1
    except (OSError, ValueError, KeyError) as error:
        print(json.dumps({"refused": "could not read the settings: %s" % error}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
