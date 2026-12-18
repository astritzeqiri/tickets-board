#!/usr/bin/env python3
"""Changes to a ticket's own pull requests, for Take action (act.py), and only after a person said yes.

A pull request is the ticket's own when the board's last check linked it on the ticket's card: no other pull
request can be named here. GitHub is changed with `gh`, as the check reads it (the project's own token when it has
one). Azure DevOps is changed with a personal access token saved in Settings: the MCP server the check can read
with is not used to write.

What can be done: comment, reply to a review thread or resolve it, add a reviewer, approve, mark as draft or ready,
merge, and close (abandon, on Azure DevOps). Nothing here pushes, commits or touches a branch.
"""
import base64
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paths  # noqa: E402
import watch  # noqa: E402


class Refused(Exception):
    """A change that was not made, and why. `choices` lists what could have been meant; `connect` names a
    sign-in that would let it be made."""

    def __init__(self, text, choices=None, connect=None):
        Exception.__init__(self, text)
        self.choices = choices or []
        self.connect = connect


def pick(wanted, options, what):
    """The one option `wanted` names: an exact match (case ignored), else the only one it starts or is part of."""
    text = (wanted or "").strip().lower()
    if not text:
        raise Refused("say which %s" % what, options)
    exact = [one for one in options if one.lower() == text]
    if len(exact) == 1:
        return exact[0]
    near = [one for one in options if one.lower().startswith(text)] or [one for one in options if text in one.lower()]
    if len(near) == 1:
        return near[0]
    if not near:
        raise Refused("no %s is called %r" % (what, wanted), options)
    raise Refused("%r fits more than one %s" % (wanted, what), near)


GITHUB = re.compile(r"^https://github\.com/([^/]+)/([^/]+)/pull/(\d+)")
AZURE = re.compile(r"^https://dev\.azure\.com/([^/]+)/([^/]+)/_git/([^/]+)/pullrequest/(\d+)")
METHODS = ["merge", "squash", "rebase"]
AZURE_METHODS = {"merge": "noFastForward", "squash": "squash", "rebase": "rebase"}
AZURE_TOKEN = ("changing a pull request on Azure DevOps needs a personal access token: add one for the project "
               "in Settings. The sign-in the refresh reads with is not used to write")
API = "api-version=7.1"


def parse(url):
    """The host, repository and number a pull request's address names, or None for an address of neither host."""
    found = GITHUB.match(url or "")
    if found:
        owner, repo, number = found.groups()
        return {"host": "github", "owner": owner, "repo": repo, "number": int(number), "url": url}
    found = AZURE.match(url or "")
    if found:
        org, project, repo, number = (urllib.parse.unquote(part) for part in found.groups())
        return {"host": "azure", "org": org, "project": project, "repo": repo, "number": int(number), "url": url}
    return None


def of_ticket(card):
    """The pull requests the board linked on a ticket's saved card, with what each address names."""
    found, seen = [], set()
    for link in (card or {}).get("links") or []:
        one = parse(link.get("url"))
        if one and one["url"] not in seen:
            seen.add(one["url"])
            found.append(dict(one, pr="PR %d" % one["number"]))
    return found


def saved_card(project, ticket):
    path = os.path.join(paths.HOME, "state-%s.json" % project)
    try:
        with open(path) as handle:
            return (json.load(handle).get("tickets") or {}).get(ticket) or {}
    except (OSError, ValueError):
        return {}


def choose(pulls, wanted, ticket):
    """The one pull request `wanted` names among the ticket's own: by number, else the only one there is."""
    if not pulls:
        raise Refused("the board has no pull request linked to %s, so none can be changed from here" % ticket)
    names = [one["pr"] for one in pulls]
    if not wanted:
        if len(pulls) == 1:
            return pulls[0]
        raise Refused("%s has more than one pull request: say which with --pr" % ticket, names)
    digits = re.sub(r"\D", "", str(wanted))
    fits = [one for one in pulls if digits and one["number"] == int(digits)]
    if len(fits) == 1:
        return fits[0]
    if len(fits) > 1:
        raise Refused("more than one of %s's pull requests is number %s: they are in different repositories" % (ticket, digits),
                      ["%s (%s)" % (one["pr"], one["repo"]) for one in fits])
    raise Refused("PR %s is not one of %s's pull requests, so it cannot be changed from here" % (wanted, ticket), names)


def text_of(value):
    return " ".join(str(value or "").split())[:300]


# ---- GitHub, with gh ----

class GitHub:
    def __init__(self, project):
        self.env = watch.github_env(project)

    def gh(self, *args):
        try:
            done = subprocess.run(["gh"] + list(args), capture_output=True, text=True, timeout=60,
                                  stdin=subprocess.DEVNULL, env=self.env)
        except OSError:
            raise Refused("the `gh` command is not installed")
        except subprocess.TimeoutExpired:
            raise Refused("GitHub did not answer in time")
        if done.returncode != 0:
            lines = (done.stderr or done.stdout).strip().splitlines()
            raise Refused("GitHub refused: %s" % (lines[-1][:200] if lines else "no reason given"))
        return done.stdout

    def graphql(self, query, **variables):
        args = ["api", "graphql", "-f", "query=" + query]
        for key, value in variables.items():
            args += ["-F" if isinstance(value, int) else "-f", "%s=%s" % (key, value)]
        answer = json.loads(self.gh(*args) or "{}")
        if answer.get("errors"):
            raise Refused("GitHub refused: %s" % str(answer["errors"][0].get("message"))[:200])
        return answer.get("data") or {}

    def threads(self, pr):
        """The review threads not resolved yet, each with the id a reply or a resolve names."""
        data = self.graphql("""query($owner: String!, $name: String!, $number: Int!) { repository(owner: $owner, name: $name) {
          pullRequest(number: $number) { reviewThreads(first: 100) { nodes { id isResolved path
            comments(last: 1) { nodes { author { login } body } } } } } } }""", owner=pr["owner"], name=pr["repo"], number=pr["number"])
        nodes = ((((data.get("repository") or {}).get("pullRequest") or {}).get("reviewThreads") or {}).get("nodes")) or []
        found = []
        for one in nodes:
            if one.get("isResolved"):
                continue
            last = ((one.get("comments") or {}).get("nodes") or [{}])[-1] or {}
            found.append({"thread": one["id"], "file": one.get("path"), "by": (last.get("author") or {}).get("login") or "someone",
                          "text": text_of(last.get("body"))})
        return found

    def methods(self, pr):
        repo = json.loads(self.gh("api", "repos/%s/%s" % (pr["owner"], pr["repo"])) or "{}")
        return [name for name, key in (("merge", "allow_merge_commit"), ("squash", "allow_squash_merge"), ("rebase", "allow_rebase_merge"))
                if repo.get(key, True)]

    def steps(self, pr, changes):
        url, steps = pr["url"], []
        if changes.get("thread"):
            known = {one["thread"]: one for one in self.threads(pr)}
            if changes["thread"] not in known:
                raise Refused("%s has no open review thread %s" % (pr["pr"], changes["thread"]),
                              ["%s (%s: %s)" % (key, one["by"], one["text"][:60]) for key, one in known.items()])
        if changes.get("reply"):
            steps.append(("replied in the review thread", lambda: self.graphql(
                "mutation($thread: ID!, $body: String!) { addPullRequestReviewThreadReply(input: {pullRequestReviewThreadId: $thread, body: $body}) { comment { id } } }",
                thread=changes["thread"], body=changes["reply"])))
        if changes.get("resolve"):
            steps.append(("resolved the review thread", lambda: self.graphql(
                "mutation($thread: ID!) { resolveReviewThread(input: {threadId: $thread}) { thread { id } } }", thread=changes["thread"])))
        if changes.get("comment"):
            steps.append(("commented", lambda: self.gh("pr", "comment", url, "--body", changes["comment"])))
        if changes.get("reviewer"):
            steps.append(("asked %s to review" % changes["reviewer"], lambda: self.gh("pr", "edit", url, "--add-reviewer", changes["reviewer"])))
        if changes.get("draft") is True:
            steps.append(("marked as draft", lambda: self.gh("pr", "ready", url, "--undo")))
        if changes.get("draft") is False:
            steps.append(("marked as ready for review", lambda: self.gh("pr", "ready", url)))
        if changes.get("approve"):
            steps.append(("approved", lambda: self.gh("pr", "review", url, "--approve")))
        if changes.get("merge") is not None:
            allowed = self.methods(pr)
            method = changes["merge"] or (allowed[0] if len(allowed) == 1 else None)
            if not method:
                raise Refused("say how to merge %s" % pr["pr"], allowed)
            if method not in allowed:
                raise Refused("%s/%s does not allow %s merges" % (pr["owner"], pr["repo"], method), allowed)
            steps.append(("merged (%s)" % method, lambda: self.gh("pr", "merge", url, "--" + method)))
        if changes.get("close"):
            steps.append(("closed", lambda: self.gh("pr", "close", url)))
        return steps


# ---- Azure DevOps, with a personal access token ----

class Azure:
    def __init__(self, project):
        try:
            self.auth = watch.azure_auth(project)
        except watch.Unreadable:
            raise Refused(AZURE_TOKEN)

    def send(self, url, body=None, method=None):
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(url, data=data, method=method or ("POST" if data else "GET"),
                                         headers=dict({"Content-Type": "application/json", "Accept": "application/json",
                                                       "User-Agent": "tickets-board"}, **self.auth))
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                text = response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as error:
            detail = error.read(400).decode("utf-8", "replace")
            try:
                detail = json.loads(detail).get("message") or detail
            except ValueError:
                pass
            raise Refused("Azure DevOps answered %d: %s" % (error.code, " ".join(str(detail).split())[:200]))
        except (urllib.error.URLError, OSError) as error:
            raise Refused("Azure DevOps could not be reached (%s)" % getattr(error, "reason", error))
        try:
            return json.loads(text) if text.strip() else {}
        except ValueError:
            # A token that is not accepted gets a sign-in page back, not JSON.
            raise Refused("Azure DevOps did not accept the saved token: add a new one in Settings")

    def base(self, pr):
        return "https://dev.azure.com/%s/%s/_apis/git/repositories/%s/pullrequests/%d" % (
            urllib.parse.quote(pr["org"]), urllib.parse.quote(pr["project"]), urllib.parse.quote(pr["repo"]), pr["number"])

    def threads(self, pr):
        found = []
        for thread in self.send(self.base(pr) + "/threads?" + API).get("value") or []:
            comments = [one for one in thread.get("comments") or []
                        if watch.number_or_name(one.get("commentType"), {3: "system"}) != "system" and not one.get("isDeleted")]
            if (watch.number_or_name(thread.get("status"), {1: "active", 6: "pending"}) in ("active", "pending")
                    and not thread.get("isDeleted") and comments):
                last = comments[-1]
                found.append({"thread": str(thread["id"]), "file": ((thread.get("threadContext") or {}).get("filePath") or "").lstrip("/") or None,
                              "by": (last.get("author") or {}).get("displayName") or "someone", "text": text_of(last.get("content"))})
        return found

    def me(self, pr):
        got = self.send("https://dev.azure.com/%s/_apis/connectionData" % urllib.parse.quote(pr["org"]))
        return (got.get("authenticatedUser") or {}).get("id")

    def person(self, pr, name):
        got = self.send("https://vssps.dev.azure.com/%s/_apis/identities?searchFilter=General&filterValue=%s&queryMembership=None&%s"
                        % (urllib.parse.quote(pr["org"]), urllib.parse.quote(name), API))
        people = {}
        for one in got.get("value") or []:
            shown = one.get("providerDisplayName") or one.get("customDisplayName")
            if shown and one.get("id") and one.get("isActive", True):
                people.setdefault(shown, one["id"])
        if not people:
            raise Refused("Azure DevOps knows nobody called %r" % name)
        chosen = pick(name, sorted(people), "person in %s" % pr["org"]) if len(people) > 1 else next(iter(people))
        return chosen, people[chosen]

    def steps(self, pr, changes):
        base, steps = self.base(pr), []
        if changes.get("thread"):
            known = {one["thread"]: one for one in self.threads(pr)}
            if str(changes["thread"]) not in known:
                raise Refused("%s has no open review thread %s" % (pr["pr"], changes["thread"]),
                              ["%s (%s: %s)" % (key, one["by"], one["text"][:60]) for key, one in known.items()])
        thread = "%s/threads/%s" % (base, changes.get("thread"))
        if changes.get("reply"):
            steps.append(("replied in the review thread", lambda: self.send(thread + "/comments?" + API,
                                                                           {"parentCommentId": 1, "content": changes["reply"], "commentType": 1})))
        if changes.get("resolve"):
            steps.append(("resolved the review thread", lambda: self.send(thread + "?" + API, {"status": "fixed"}, "PATCH")))
        if changes.get("comment"):
            steps.append(("commented", lambda: self.send(base + "/threads?" + API, {
                "comments": [{"parentCommentId": 0, "content": changes["comment"], "commentType": 1}], "status": "active"})))
        if changes.get("reviewer"):
            name, who = self.person(pr, changes["reviewer"])
            steps.append(("asked %s to review" % name, lambda: self.send("%s/reviewers/%s?%s" % (base, who, API), {"vote": 0}, "PUT")))
        if changes.get("draft") is not None:
            steps.append(("marked as draft" if changes["draft"] else "marked as ready for review",
                          lambda: self.send(base + "?" + API, {"isDraft": changes["draft"]}, "PATCH")))
        if changes.get("approve"):
            steps.append(("approved", lambda: self.send("%s/reviewers/%s?%s" % (base, self.me(pr), API), {"vote": 10}, "PUT")))
        if changes.get("merge") is not None:
            method = changes["merge"]
            if not method:
                raise Refused("say how to merge %s" % pr["pr"], METHODS)

            def merge():
                now = self.send(base + "?" + API)
                commit = (now.get("lastMergeSourceCommit") or {}).get("commitId")
                if not commit:
                    raise Refused("Azure DevOps did not say which commit %s would merge" % pr["pr"])
                return self.send(base + "?" + API, {"status": "completed", "lastMergeSourceCommit": {"commitId": commit},
                                                    "completionOptions": {"mergeStrategy": AZURE_METHODS[method]}}, "PATCH")
            steps.append(("merge started (%s); Azure DevOps completes it once its policies pass" % method, merge))
        if changes.get("close"):
            steps.append(("abandoned", lambda: self.send(base + "?" + API, {"status": "abandoned"}, "PATCH")))
        return steps


def host_for(pr, project):
    return GitHub(project) if pr["host"] == "github" else Azure(project)


def show(project, ticket):
    """The ticket's pull requests, each with its open review threads as read now."""
    found = []
    for pr in of_ticket(saved_card(project, ticket)):
        shown = {key: pr[key] for key in ("pr", "url", "host", "repo")}
        try:
            shown["threads"] = host_for(pr, project).threads(pr)
        except Refused as error:
            shown["threads_unread"] = str(error)
        found.append(shown)
    return found


def plan(project, ticket, wanted, changes):
    """(the pull request, its steps): every name settled and nothing sent, so a request that cannot be done
    changes nothing, on the pull request or on the ticket."""
    if (changes.get("reply") or changes.get("resolve")) and not changes.get("thread"):
        raise Refused("a reply or a resolve needs --thread, the id `tickets act show` gives for it")
    if changes.get("merge") is not None and changes.get("close"):
        raise Refused("merge or close, not both")
    if changes.get("merge") and changes["merge"] not in METHODS:
        raise Refused("merge with one of these", METHODS)
    pr = choose(of_ticket(saved_card(project, ticket)), wanted, ticket)
    return pr, host_for(pr, project).steps(pr, changes)


def run(pr, steps):
    """Send the steps in order. One the host refuses stops the rest, and says which were made before it."""
    done = []
    for said, step in steps:
        try:
            step()
        except Refused as error:
            raise Refused("%s%s" % (error, " (made before it on %s: %s)" % (pr["pr"], "; ".join(done)) if done else ""))
        done.append(said)
    return ["%s: %s" % (pr["pr"], said) for said in done]
