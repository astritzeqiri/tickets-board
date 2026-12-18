"""Reading Linear through its MCP server: the calls go out side by side, and the answers stay the same.

Run from the repository: python3 -m unittest discover tests
"""
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tickets"))
import mcp  # noqa: E402
import paths  # noqa: E402
import watch  # noqa: E402

ME = {"assignee": "Sam Park", "assigneeId": "u-sam"}
DANA = {"assignee": "Dana Lee", "assigneeId": "u-dana"}


def ticket(ticket_id, status="started", who=ME, updated="2026-01-05T10:00:00Z", **more):
    return dict({"id": ticket_id, "title": "Ticket %s" % ticket_id, "url": "https://linear.app/acme/issue/%s" % ticket_id,
                 "status": status.title(), "statusType": status, "updatedAt": updated, "createdAt": "2026-01-01T10:00:00Z"}, **dict(who, **more))


class Linear:
    """A stand-in for Linear's server: the tickets it knows, and every call it was sent."""

    def __init__(self, tickets, relations=None):
        self.tickets = {one["id"]: one for one in tickets}
        self.relations = relations or {}
        self.asked = []

    def call(self, tool, arguments, timeout=40):
        self.asked.append((tool, arguments))
        if tool == "list_issues":
            found = [one for one in self.tickets.values()
                     if (arguments.get("assignee") == "me" and one["assigneeId"] == ME["assigneeId"]
                         and one["statusType"] == arguments.get("state") and "updatedAt" not in arguments)
                     or (arguments.get("parentId") and one.get("parentId") == arguments["parentId"])]
            return {"issues": found}
        if tool == "get_issue":
            if arguments["id"] not in self.tickets:
                raise mcp.Failed("the server refused: no such issue")
            if arguments["fields"] == ["relations"]:
                return {"relations": self.relations.get(arguments["id"]) or {}}
            return dict(self.tickets[arguments["id"]])
        if tool == "list_comments":
            return {"comments": []}
        if tool == "get_notifications":
            return {"notifications": []}
        raise mcp.Failed("the server refused: %s" % tool)

    def call_many(self, calls, timeout=40):
        out = []
        for tool, arguments in calls:
            try:
                out.append(self.call(tool, arguments))
            except mcp.Failed as error:
                out.append(error)
        return out

    def asked_about(self, ticket_id):
        return sum(1 for tool, arguments in self.asked if tool == "get_issue" and arguments["id"] == ticket_id)


class TheLinearRead(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.kept = paths.CACHE, mcp.linear
        paths.CACHE = os.path.join(self.folder, "cache")

    def tearDown(self):
        paths.CACHE, mcp.linear = self.kept
        shutil.rmtree(self.folder)

    def read(self, server, chats=()):
        mcp.linear = lambda: server
        return watch.read_linear_mcp(["ABC"], "acme", chats)[0]

    def test_your_open_tickets_and_a_chats_ticket_of_someone_else_are_read(self):
        server = Linear([ticket("ABC-1"), ticket("ABC-2", who=DANA)])
        issues = self.read(server, chats=["ABC-2"])
        self.assertEqual(sorted(issues), ["ABC-1", "ABC-2"])
        self.assertTrue(issues["ABC-1"]["mine"])
        self.assertTrue(issues["ABC-2"]["by_chat"])
        self.assertEqual(issues["ABC-2"]["owner"], "Dana Lee")

    def test_a_ticket_of_yours_closed_long_ago_is_asked_about_once(self):
        server = Linear([ticket("ABC-1"), ticket("ABC-3", status="completed", updated="2025-11-01T10:00:00Z")])
        for _ in range(3):
            self.assertEqual(sorted(self.read(server, chats=["ABC-3"])), ["ABC-1"])
        self.assertEqual(server.asked_about("ABC-3"), 1)

    def test_it_is_back_on_the_same_check_when_it_is_opened_again(self):
        server = Linear([ticket("ABC-1"), ticket("ABC-3", status="completed", updated="2025-11-01T10:00:00Z")])
        self.read(server, chats=["ABC-3"])
        server.tickets["ABC-3"] = ticket("ABC-3")
        self.assertIn("ABC-3", self.read(server, chats=["ABC-3"]))

    def test_someone_elses_closed_ticket_is_asked_about_on_every_check(self):
        server = Linear([ticket("ABC-1"), ticket("ABC-4", status="completed", who=DANA, updated="2025-11-01T10:00:00Z")])
        for _ in range(3):
            self.assertEqual(sorted(self.read(server, chats=["ABC-4"])), ["ABC-1"])
        self.assertEqual(server.asked_about("ABC-4"), 3)
        server.tickets["ABC-4"] = ticket("ABC-4", who=DANA)
        self.assertTrue(self.read(server, chats=["ABC-4"])["ABC-4"]["by_chat"])

    def test_an_id_linear_does_not_know_leaves_the_others_alone(self):
        server = Linear([ticket("ABC-1"), ticket("ABC-2", who=DANA)])
        self.assertEqual(sorted(self.read(server, chats=["ABC-2", "ABC-99"])), ["ABC-1", "ABC-2"])

    def test_a_blocking_ticket_outside_the_list_is_asked_whether_it_is_closed(self):
        server = Linear([ticket("ABC-1"), ticket("ABC-5", status="completed", who=DANA), ticket("ABC-6", who=DANA)],
                        relations={"ABC-1": {"blockedBy": [{"id": "ABC-5"}, {"id": "ABC-6"}], "blocks": [{"id": "ABC-5"}, {"id": "ABC-6"}]}})
        one = self.read(server)["ABC-1"]
        self.assertEqual(one["blocked_by"], [
            {"id": "ABC-5", "done": True, "title": "Ticket ABC-5", "status": "Completed", "url": "https://linear.app/acme/issue/ABC-5"},
            {"id": "ABC-6", "done": False, "title": "Ticket ABC-6", "status": "Started", "url": "https://linear.app/acme/issue/ABC-6"}])
        self.assertEqual(one["blocks"], ["ABC-6"])
        self.assertEqual(one["blocking"], [{"id": "ABC-6", "done": False, "title": "Ticket ABC-6", "status": "Started",
                                            "url": "https://linear.app/acme/issue/ABC-6"}])
        self.read(server)
        self.assertEqual(server.asked_about("ABC-5"), 1)      # its answer is kept for a while

    def test_a_sub_issue_of_someone_else_is_listed_under_its_parent(self):
        server = Linear([ticket("ABC-1"), ticket("ABC-7", who=DANA, parentId="ABC-1")])
        issues = self.read(server)
        self.assertEqual(issues["ABC-7"]["parent"], "ABC-1")
        self.assertFalse(issues["ABC-7"]["mine"])


class SideBySide(unittest.TestCase):
    def test_answers_come_back_in_the_order_asked_with_a_failure_in_its_place(self):
        server = mcp.Web.__new__(mcp.Web)

        def call(tool, arguments, timeout=40):
            if arguments["id"] == "ABC-2":
                raise mcp.Failed("the server refused")
            return {"id": arguments["id"]}
        server.call = call
        got = server.call_many([("get_issue", {"id": "ABC-%d" % number}) for number in range(1, 13)])
        self.assertEqual([one if isinstance(one, mcp.Failed) else one["id"] for one in got][:1] + [got[2]["id"], got[11]["id"]],
                         ["ABC-1", "ABC-3", "ABC-12"])
        self.assertIsInstance(got[1], mcp.Failed)


if __name__ == "__main__":
    unittest.main()
