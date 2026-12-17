#!/usr/bin/env python3
"""A stand-in for Jira Cloud's REST API: only the calls the check's Jira reader makes, with made-up issues
that cover its cases (two pages of results, a sub-task, a blocker, a "Won't Do", more comments than a
search returns, a mention of you, issues of others that mention you, an unknown key), and the calls Take action
makes (transitions, assignee, priority, comment), which change the made-up issues. For trying Jira without a Jira site.

  python3 dev/fake_jira.py 8765
  TICKETS_HOME=/tmp/th TICKETS_CACHE=/tmp/tc TICKETS_BOARD_PORT=4778 TICKETS_JIRA_URL=http://127.0.0.1:8765 bin/tickets board

Give a scratch project "tracker": "jira", any site (acme.atlassian.net) and prefix ABC, then sign in under
Accounts with me@example.com and the token test-token-123. TICKETS_JIRA_URL sends every site to this server.
On macOS the board saves that sign-in in the Keychain; Forget the token removes it.
"""
import base64, json, re, sys, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse, parse_qs

EMAIL, TOKEN = "me@example.com", "test-token-123"
ME = {"accountId": "acc-me", "displayName": "Test Person"}
DANA = {"accountId": "acc-dana", "displayName": "Dana Reviewer"}
SAM = {"accountId": "acc-sam", "displayName": "Sam Other"}
now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=1)))
def t(days=0, hours=0):
    return (now - datetime.timedelta(days=days, hours=hours)).strftime("%Y-%m-%dT%H:%M:%S.000%z")
def status(name, cat):
    return {"name": name, "statusCategory": {"key": cat}}
def adf(*parts):
    return {"type": "doc", "version": 1, "content": [{"type": "paragraph", "content": list(parts)}]}
def text(s): return {"type": "text", "text": s}
def mention(person): return {"type": "mention", "attrs": {"id": person["accountId"], "text": "@" + person["displayName"]}}
def comment(i, who, body, days):
    return {"id": str(i), "author": who, "body": body, "created": t(days)}

ISSUES = {
  "ABC-1": {"summary": "Login page redesign", "status": status("In Progress", "indeterminate"), "priority": {"name": "Highest"},
            "assignee": ME, "created": t(10), "updated": t(0, 2),
            "comment": {"total": 2, "comments": [comment(1, ME, adf(text("Plan is posted.")), 2),
                                                  comment(2, DANA, adf(mention(ME), text(" can you confirm the copy before merging?")), 0)]},
            "issuelinks": [{"type": {"name": "Blocks", "inward": "is blocked by", "outward": "blocks"},
                            "inwardIssue": {"key": "ABC-3", "fields": {"status": status("Done", "done")}}}],
            "subtasks": [{"key": "ABC-4"}]},
  "ABC-2": {"summary": "Export to CSV", "status": status("To Do", "new"), "priority": {"name": "Medium"},
            "assignee": ME, "created": t(3), "updated": t(3), "comment": {"total": 0, "comments": []},
            "issuelinks": [{"type": {"name": "Blocks"}, "outwardIssue": {"key": "ABC-5", "fields": {"status": status("To Do", "new")}}}], "subtasks": []},
  "ABC-3": {"summary": "API token rotation", "status": status("Done", "done"), "priority": {"name": "Low"},
            "assignee": ME, "created": t(20), "updated": t(1), "comment": {"total": 0, "comments": []}, "issuelinks": [], "subtasks": []},
  "ABC-6": {"summary": "Old dark mode idea", "status": status("Won't Do", "done"), "priority": {"name": "Lowest"},
            "assignee": ME, "created": t(30), "updated": t(1), "comment": {"total": 0, "comments": []}, "issuelinks": [], "subtasks": []},
  "ABC-7": {"summary": "Search results paging", "status": status("In Review", "indeterminate"), "priority": {"name": "High"},
            "assignee": ME, "created": t(8), "updated": t(0, 5), "issuelinks": [], "subtasks": [],
            "comment": {"total": 15, "comments": [comment(i, DANA if i % 2 else ME, adf(text("Comment %d." % i)), 15 - i) for i in range(1, 11)]}},
  "ABC-4": {"summary": "Login page copy", "status": status("To Do", "new"), "priority": {"name": "Medium"}, "parent": {"key": "ABC-1"},
            "assignee": SAM, "created": t(5), "updated": t(5), "comment": {"total": 0, "comments": []}, "issuelinks": [], "subtasks": []},
  "ABC-9": {"summary": "Billing email typo", "status": status("In Progress", "indeterminate"), "priority": None,
            "assignee": SAM, "reporter": SAM, "created": t(4), "updated": t(1), "issuelinks": [], "subtasks": [],
            "comment": {"total": 1, "comments": [comment(20, DANA, adf(mention(ME), text(" which template does this use? I can't find it.")), 1)]}},
  "ABC-10": {"summary": "Invoice footer wording", "status": status("To Do", "new"), "priority": {"name": "Low"},
             "assignee": None, "reporter": SAM, "created": t(6), "updated": t(1), "issuelinks": [], "subtasks": [],
             "comment": {"total": 2, "comments": [comment(21, SAM, adf(mention(ME), text(" thoughts?")), 2),
                                                   comment(22, ME, adf(text("Keep it as it is.")), 1)]}},
  "ABC-11": {"summary": "Retired report", "status": status("Done", "done"), "priority": None,
             "assignee": SAM, "reporter": SAM, "created": t(9), "updated": t(1), "issuelinks": [], "subtasks": [],
             "comment": {"total": 1, "comments": [comment(23, SAM, adf(mention(ME), text(" can you check?")), 1)]}},
  "ABC-12": {"summary": "Onboarding checklist", "status": status("To Do", "new"), "priority": None,
             "assignee": SAM, "reporter": DANA, "created": t(2), "updated": t(2), "issuelinks": [], "subtasks": [],
             "description": adf(mention(ME), text(" please own the copy review once the draft is in.")),
             "comment": {"total": 0, "comments": []}},
}
# Issues assigned to someone else that a text search for you finds: a mention of you in a comment or the description.
MENTIONED = ["ABC-9", "ABC-10", "ABC-11", "ABC-12"]
ALL_COMMENTS = {"ABC-7": [comment(i, DANA if i % 2 else ME, adf(text("Comment %d." % i)) if i < 15 else adf(mention(ME), text(" ready for another look?")), 15 - i) for i in range(1, 16)]}
PEOPLE = [ME, DANA, SAM, {"accountId": "acc-dana2", "displayName": "Dana Other"}]
PRIORITIES = [{"name": name} for name in ("Highest", "High", "Medium", "Low", "Lowest")]
MOVES = [("11", "To Do", "new"), ("21", "In Progress", "indeterminate"), ("31", "In Review", "indeterminate"), ("41", "Done", "done")]
MINE = ["ABC-1", "ABC-2", "ABC-3", "ABC-6", "ABC-7"]
CALLS = []

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def answer(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(data))); self.end_headers()
        self.wfile.write(data)
    def authorized(self):
        want = "Basic " + base64.b64encode(("%s:%s" % (EMAIL, TOKEN)).encode()).decode()
        if self.headers.get("Authorization") != want:
            self.answer(401, {"errorMessages": ["Client must be authenticated to access this resource."]}); return False
        return True
    def do_GET(self):
        url = urlparse(self.path); CALLS.append("GET " + url.path)
        if not self.authorized(): return
        if url.path == "/rest/api/3/myself": return self.answer(200, ME)
        found = re.match(r"^/rest/api/3/issue/([A-Z]+-\d+)/comment$", url.path)
        if found:
            q = parse_qs(url.query); start = int(q.get("startAt", ["0"])[0]); size = int(q.get("maxResults", ["50"])[0])
            listed = ALL_COMMENTS.get(found.group(1), ISSUES.get(found.group(1), {}).get("comment", {}).get("comments", []))
            return self.answer(200, {"startAt": start, "total": len(listed), "comments": listed[start:start + size]})
        if url.path == "/calls": return self.answer(200, CALLS)
        if url.path == "/rest/api/3/priority": return self.answer(200, PRIORITIES)
        if url.path == "/rest/api/3/user/assignable/search": return self.answer(200, PEOPLE)
        found = re.match(r"^/rest/api/3/issue/([A-Z]+-\d+)(/transitions)?$", url.path)
        if found and found.group(1) in ISSUES:
            if found.group(2):
                return self.answer(200, {"transitions": [{"id": i, "name": n, "to": status(n, c)} for i, n, c in MOVES]})
            return self.answer(200, {"key": found.group(1), "fields": ISSUES[found.group(1)]})
        self.answer(404, {"errorMessages": ["no such call"]})
    def do_PUT(self):
        url = urlparse(self.path); CALLS.append("PUT " + url.path)
        if not self.authorized(): return
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        found = re.match(r"^/rest/api/3/issue/([A-Z]+-\d+)(/assignee)?$", url.path)
        if not found or found.group(1) not in ISSUES: return self.answer(404, {"errorMessages": ["no such call"]})
        fields = ISSUES[found.group(1)]
        if found.group(2):
            fields["assignee"] = next((one for one in PEOPLE if one["accountId"] == body.get("accountId")), None)
        else:
            fields.update(body.get("fields") or {})
        self.send_response(204); self.end_headers()
    def do_POST(self):
        url = urlparse(self.path); CALLS.append("POST " + url.path)
        if not self.authorized(): return
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        found = re.match(r"^/rest/api/3/issue/([A-Z]+-\d+)/(transitions|comment)$", url.path)
        if found and found.group(1) in ISSUES:
            fields = ISSUES[found.group(1)]
            if found.group(2) == "transitions":
                move = next((m for m in MOVES if m[0] == (body.get("transition") or {}).get("id")), None)
                if not move: return self.answer(400, {"errorMessages": ["no such transition"]})
                fields["status"] = status(move[1], move[2]); self.send_response(204); self.end_headers(); return
            listed = fields.setdefault("comment", {"total": 0, "comments": []})["comments"]
            listed.append(comment(100 + len(listed), ME, body.get("body"), 0))
            fields["comment"]["total"] = len(listed)
            return self.answer(201, {"id": str(100 + len(listed))})
        if url.path != "/rest/api/3/search/jql": return self.answer(404, {"errorMessages": ["no such call"]})
        jql = body.get("jql", "")
        CALLS.append("JQL " + jql)
        if jql.startswith("assignee = currentUser()"):
            keys = MINE
            if 'project in ("ABC")' not in jql and "project in" in jql:
                keys = []
            # Two pages, to try nextPageToken.
            page = 1 if body.get("nextPageToken") == "p2" else 0
            chunk = keys[:3] if page == 0 else keys[3:]
            return self.answer(200, {"issues": [{"key": k, "fields": ISSUES[k]} for k in chunk],
                                     **({"nextPageToken": "p2", "isLast": False} if page == 0 else {"isLast": True})})
        if "comment ~ currentUser()" in jql:
            return self.answer(200, {"issues": [{"key": k, "fields": ISSUES[k]} for k in MENTIONED], "isLast": True})
        keys = re.findall(r'"([A-Z]+-\d+)"', jql)
        unknown = [k for k in keys if k not in ISSUES]
        if unknown:
            return self.answer(400, {"errorMessages": ["An issue with key '%s' does not exist for field 'key'." % unknown[0]]})
        return self.answer(200, {"issues": [{"key": k, "fields": ISSUES[k]} for k in keys], "isLast": True})

HTTPServer(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()
