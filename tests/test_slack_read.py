"""Reading Slack: the searches and the reactions go out side by side, and one that fails leaves the others alone.

Run from the repository: python3 -m unittest discover tests
"""
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tickets"))
import mcp  # noqa: E402
import paths  # noqa: E402
import watch  # noqa: E402

ME = "U0SAM0001"
PROJECT = {"name": "acme", "ticket_prefixes": ["ABC"]}


def result(ticket_id, number, sender="Sam Park (ID: %s)" % ME):
    """One message in the Markdown that Slack's search tool answers with."""
    stamp = "17360%05d.000100" % number
    return ("### Result 1 of 1\nChannel: #team (ID: C0TEAM001)\nFrom: %s\nParticipants: Sam Park (ID: %s), Dana Lee (ID: U0DANA002)\n"
            "Message_ts: %s\nPermalink: [link](https://acme.slack.com/archives/C0TEAM001/p%s)\nText:\n> Could you review %s?\n---\n"
            % (sender, ME, stamp, stamp.replace(".", ""), ticket_id))


class Slack:
    """A stand-in for Slack's server: one message of yours per ticket, and a reaction on each."""

    def __init__(self, refuse=()):
        self.refuse, self.asked, self.at_once, self.most, self.lock = set(refuse), [], 0, 0, threading.Lock()

    def call(self, tool, arguments, timeout=40):
        with self.lock:
            self.asked.append(tool)
            self.at_once += 1
            self.most = max(self.most, self.at_once)
        time.sleep(0.03)
        with self.lock:
            self.at_once -= 1
        if tool == watch.SLACK_SEARCH:
            ticket_id = arguments["keywords"][0].strip('"')
            if ticket_id in self.refuse:
                raise mcp.Failed("the server refused")
            return {"results": result(ticket_id, int(ticket_id.split("-")[1]))}
        if tool == watch.SLACK_REACTIONS:
            if arguments["message_ts"] in self.refuse:
                raise mcp.Failed("the server refused")
            return {"result": ":eyes: × 1 — Dana Lee (U0DANA002)"}
        raise mcp.Failed("the server refused: %s" % tool)


class TheSlackRead(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.kept = paths.CACHE, mcp.slack, watch.slack_sign_in
        paths.CACHE = os.path.join(self.folder, "cache")
        watch.slack_sign_in = lambda project=None: {"token": "a-test-token", "me": ME}

    def tearDown(self):
        paths.CACHE, mcp.slack, watch.slack_sign_in = self.kept
        shutil.rmtree(self.folder)

    def read(self, server, ids):
        mcp.slack = lambda token=None: server
        return watch.read_talk("slack", PROJECT, ids)

    def test_each_ticket_gets_its_message_and_who_is_on_it(self):
        server = Slack()
        said = self.read(server, ["ABC-1", "ABC-2", "ABC-3", "ABC-4"])
        self.assertEqual(sorted(said), ["ABC-1", "ABC-2", "ABC-3", "ABC-4"])
        for ticket_id, found in said.items():
            self.assertEqual((found[0]["by"], found[0]["text"]), ("you", "Could you review %s?" % ticket_id))
            self.assertEqual(found[0]["reactions"], [{"emoji": "eyes", "by": ["Dana Lee"], "kind": "on_it"}])
        self.assertEqual((server.asked.count(watch.SLACK_SEARCH), server.asked.count(watch.SLACK_REACTIONS)), (4, 4))

    def test_the_requests_go_out_side_by_side_and_no_more_than_allowed(self):
        server = Slack()
        self.read(server, ["ABC-%d" % number for number in range(1, 11)])
        self.assertGreater(server.most, 2)
        self.assertLessEqual(server.most, watch.SLACK_AT_ONCE)

    def test_a_search_that_fails_leaves_the_other_tickets_alone(self):
        said = self.read(Slack(refuse=["ABC-2"]), ["ABC-1", "ABC-2", "ABC-3"])
        self.assertEqual(sorted(said), ["ABC-1", "ABC-3"])

    def test_reactions_that_cannot_be_read_leave_the_other_messages_theirs(self):
        said = self.read(Slack(refuse=["1736000002.000100"]), ["ABC-1", "ABC-2", "ABC-3"])
        self.assertNotIn("reactions", said["ABC-2"][0])
        self.assertIn("reactions", said["ABC-1"][0])
        self.assertIn("reactions", said["ABC-3"][0])

    def test_a_ticket_searched_a_moment_ago_is_not_searched_again(self):
        server = Slack()
        first = self.read(server, ["ABC-1"])
        self.assertEqual(self.read(server, ["ABC-1"]), first)
        self.assertEqual(server.asked.count(watch.SLACK_SEARCH), 1)


class AsksTakenWhenNeeded(unittest.TestCase):
    ASK = {"at": "2026-01-05T12:00:00Z", "by": "Dana Lee", "where": "slack", "text": "Could you take ABC-1?"}

    def test_the_asks_can_be_given_as_something_to_call(self):
        called = []

        def asks():
            called.append(1)
            return {"ABC-1": self.ASK, "XYZ-9": self.ASK}
        self.assertEqual(called, [])
        self.assertEqual(watch.with_asks({}, asks, ["ABC"]), {"ABC-1": self.ASK})
        self.assertEqual(called, [1])

    def test_or_as_they_are(self):
        self.assertEqual(watch.with_asks({}, {"ABC-1": self.ASK}, []), {"ABC-1": self.ASK})
        self.assertEqual(watch.with_asks({}, None, []), {})

    def test_the_newer_of_a_mention_and_an_ask_wins(self):
        mention = {"at": "2026-01-05T13:00:00Z", "by": "Kim Roe", "where": "comment", "text": "@sam.park ?"}
        self.assertEqual(watch.with_asks({"ABC-1": mention}, lambda: {"ABC-1": self.ASK}, [])["ABC-1"]["by"], "Kim Roe")


if __name__ == "__main__":
    unittest.main()
