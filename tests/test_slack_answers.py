"""What you answered in Slack is answered: the board finds your reply to a message about a ticket, the rules stop
asking you to answer what you answered there, and the agent is told and held to it.

Run from the repository: python3 -m unittest discover tests
"""
import os
import re
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tickets"))
import mcp  # noqa: E402
import paths  # noqa: E402
import watch  # noqa: E402

ME, MY_ID = "Sam Park", "U0SAM0001"
DANA, DANA_ID = "Dana Lee", "U0DANA002"
PROJECT = {"name": "acme", "root": "/work/acme", "ticket_prefixes": ["ABC"]}


def stamp(minute):
    """A Slack timestamp on 5 January 2026, `minute` minutes after 12:00 UTC."""
    return "%d.000100" % (1767614400 + 60 * minute)


def message(place, sender, minute, words, thread=None):
    """One message in the Markdown that Slack's search tool answers with."""
    name, person = sender
    at = stamp(minute)
    link = "https://acme.slack.com/archives/%s/p%s" % (place[1], at.replace(".", "")) + ("?thread_ts=%s" % thread if thread else "")
    return ("Channel: %s (ID: %s)\nFrom: %s (ID: %s)\nParticipants: %s (ID: %s), %s (ID: %s)\nMessage_ts: %s\nPermalink: [link](%s)\nText:\n> %s\n---\n"
            % (place[0], place[1], name, person, ME, MY_ID, DANA, DANA_ID, at, link, words))


def results(messages):
    return "".join("### Result %d of %d\n%s" % (at + 1, len(messages), one) for at, one in enumerate(messages))


DM, TEAM = ("DM", "D0DANA001"), ("#team", "C0TEAM001")


class Slack:
    """A stand-in for Slack's server: what a search for a ticket finds, and what you wrote in each conversation."""

    def __init__(self, about, mine):
        self.about, self.mine, self.asked = about, mine, []

    def call(self, tool, arguments, timeout=40):
        if tool != watch.SLACK_SEARCH:
            return {"result": ""}
        if "query" in arguments:
            self.asked.append(arguments["query"])
            place = re.search(r"in:<#(\w+)>", arguments["query"]).group(1)
            return {"results": results(self.mine.get(place) or [])}
        return {"results": results(self.about.get(arguments["keywords"][0].strip('"')) or [])}


class YourReplyIsFound(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.kept = paths.CACHE, mcp.slack, watch.slack_sign_in, watch.time.time
        paths.CACHE = os.path.join(self.folder, "cache")
        watch.slack_sign_in = lambda project=None: {"token": "a-test-token", "me": MY_ID}

    def tearDown(self):
        paths.CACHE, mcp.slack, watch.slack_sign_in, watch.time.time = self.kept
        shutil.rmtree(self.folder)

    def read(self, server):
        mcp.slack = lambda token=None: server
        return watch.read_talk("slack", PROJECT, ["ABC-1"])["ABC-1"][0]

    def test_what_you_wrote_back_in_a_dm_is_your_reply_though_it_names_no_ticket(self):
        asks = message(DM, (DANA, DANA_ID), 0, "I changed my mind on ABC-1 so I can take over unless you want to")
        said = self.read(Slack({"ABC-1": [asks]}, {"D0DANA001": [message(DM, (ME, MY_ID), 1, "Yes, please do it and then merge it."),
                                                                 message(DM, (ME, MY_ID), 9, "Lunch?")]}))
        self.assertEqual(said["by"], DANA)
        self.assertEqual(said["reply"]["text"], "Yes, please do it and then merge it.")
        self.assertEqual(said["reply"]["at"], "2026-01-05T12:01:00Z")

    def test_a_message_you_wrote_before_theirs_is_not_a_reply(self):
        asks = message(DM, (DANA, DANA_ID), 5, "Can you look at ABC-1 today?")
        said = self.read(Slack({"ABC-1": [asks]}, {"D0DANA001": [message(DM, (ME, MY_ID), 1, "Morning")]}))
        self.assertNotIn("reply", said)

    def test_in_a_channel_only_a_reply_in_its_thread_counts(self):
        asks = message(TEAM, (DANA, DANA_ID), 0, "<@%s> can you look at ABC-1 today?" % MY_ID)
        elsewhere = message(TEAM, (ME, MY_ID), 2, "Standup: all good")
        in_thread = message(TEAM, (ME, MY_ID), 3, "Yes, this afternoon.", thread=stamp(0))
        self.assertNotIn("reply", self.read(Slack({"ABC-1": [asks]}, {"C0TEAM001": [elsewhere]})))
        watch.time.time = lambda: self.kept[3]() + watch.TALK_EVERY + 1
        self.assertEqual(self.read(Slack({"ABC-1": [asks]}, {"C0TEAM001": [elsewhere, in_thread]}))["reply"]["text"], "Yes, this afternoon.")

    def test_a_channel_message_that_does_not_name_you_is_not_asked_about(self):
        server = Slack({"ABC-1": [message(TEAM, (DANA, DANA_ID), 0, "ABC-1 is in review")]}, {})
        self.assertNotIn("reply", self.read(server))
        self.assertEqual(server.asked, [])

    def test_a_reply_once_found_is_kept_and_not_asked_for_again(self):
        asks = message(DM, (DANA, DANA_ID), 0, "Can you take ABC-1?")
        server = Slack({"ABC-1": [asks]}, {"D0DANA001": [message(DM, (ME, MY_ID), 1, "Yes.")]})
        self.read(server)
        watch.time.time = lambda: self.kept[3]() + watch.TALK_EVERY + 1
        self.assertEqual(self.read(server)["reply"]["text"], "Yes.")
        self.assertEqual(len(server.asked), 1)


def ticket(comments, **more):
    one = {"id": "ABC-1", "title": "Return the flags", "url": "u", "priority": "High", "state_name": "In Review", "state_type": "started",
           "created": "2026-01-05T09:00:00Z", "updated": "2026-01-05T11:00:00Z", "comments": comments, "blocked_by": [], "blocks": [],
           "mine": True, "owner": ME, "parent": None, "cycle": False, "children": [], "known": True}
    one.update(more)
    return one


PR = {"host": "azure", "id": 7, "repo": "api", "title": "ABC-1", "branch": "abc-1-flags", "url": "https://dev.azure.com/acme/p/_git/api/pullrequest/7",
      "open": True, "draft": False, "conflicts": False, "checks": None, "build_url": None, "open_threads": 0, "threads": [],
      "created": "2026-01-05T10:00:00Z", "closed": None, "reviewers": [{"name": DANA, "vote": "none"}]}
ROW = {"ticket": "ABC-1", "repo": "api", "stage": "review", "branch": "abc-1-flags", "pushed": True, "last_commit": "2026-01-05 one",
       "last_commit_at": "2026-01-05T09:30:00Z", "last_commit_by": ME}
ASKED = {"at": "2026-01-05T11:30:00Z", "me": False, "by": DANA, "text": "@sam.park I changed my mind on the roles, can you redo it today?"}
PEOPLE = {"sam.park": ME, "dana.lee": DANA}


def in_slack(reply_at, by=DANA):
    return [{"at": "2026-01-05T12:00:00Z", "by": by, "where": "a DM with %s" % by, "text": "I changed my mind on ABC-1, I can take over",
             "reply": {"at": reply_at, "text": "Yes, please do it and then merge it."}}]


class TheRules(unittest.TestCase):
    def card(self, slack=None, rows=(ROW,), prs=(PR,), comments=(ASKED,)):
        return watch.judge(ticket(list(comments)), list(rows), list(prs), True, None, ME, PEOPLE, slack)[0]

    def test_a_question_on_the_ticket_is_yours_to_answer(self):
        self.assertEqual((self.card()["move"], self.card()["reason"]), ("mine", "answer"))

    def test_not_once_you_answered_them_in_slack(self):
        card = self.card(in_slack("2026-01-05T12:01:00Z"))
        self.assertEqual((card["move"], card["reason"], card["waiting_on"]), ("theirs", "review", DANA))
        self.assertIn(", and you answered in Slack; PR 7 is waiting for a review", card["last"])

    def test_a_reply_from_before_their_comment_does_not_answer_it(self):
        self.assertEqual(self.card(in_slack("2026-01-05T11:00:00Z"))["reason"], "answer")

    def test_a_reply_to_someone_else_does_not_answer_them(self):
        self.assertEqual(self.card(in_slack("2026-01-05T12:01:00Z", by="Kim Roe"))["reason"], "answer")

    def test_a_plan_they_replied_to_waits_for_them_once_you_answered_in_slack(self):
        plan = [{"stage": "plan", "repo": "api", "ticket": "ABC-1"}]
        replied = dict(ASKED, text="I would split the roles first.")
        self.assertEqual(self.card(rows=plan, prs=(), comments=(replied,))["reason"], "answer")
        card = self.card(in_slack("2026-01-05T12:01:00Z"), rows=plan, prs=(), comments=(replied,))
        self.assertEqual((card["move"], card["reason"], card["waiting_on"]), ("theirs", "reply", DANA))


class TheAgent(unittest.TestCase):
    """The rules say the ticket waits for a review; the agent says it waits for your answer."""
    SAYS = {"tickets": {"ABC-1": {"stage": "review", "move": "mine", "reason": "answer", "last": "Dana asked whether you redo it today",
                                  "next": "Tell Dana whether you redo it today"}}, "focus": []}
    NOT_ASKING = dict(ASKED, text="I changed my mind on the roles.")

    def setUp(self):
        self.kept = watch.git_stage.TICKET_RE
        watch.git_stage.TICKET_RE = re.compile(r"\b(ABC)-(\d+)\b", re.IGNORECASE)

    def tearDown(self):
        watch.git_stage.TICKET_RE = self.kept

    def saved(self, slack):
        facts = {"issues": {"ABC-1": ticket([self.NOT_ASKING])}, "me": ME, "git": {"tickets": [dict(ROW)]}, "prs": [dict(PR)],
                 "prs_known": True, "talk": {"slack": {"ABC-1": slack}}}
        detail = {}
        run, _ = watch.build(PROJECT, facts, [], {}, detail)
        self.assertEqual(run["tickets"]["ABC-1"]["reason"], "review")
        return watch.agent_merge({}, run, detail, self.SAYS)[0]["tickets"]["ABC-1"], detail["tickets"]["ABC-1"]

    def test_its_answer_stands_while_you_have_not_replied(self):
        asks = [{key: value for key, value in in_slack("x")[0].items() if key != "reply"}]
        self.assertEqual(self.saved(asks)[0]["reason"], "answer")

    def test_the_rules_card_stands_once_you_replied_in_slack(self):
        card, _ = self.saved(in_slack("2026-01-05T12:01:00Z"))
        self.assertEqual((card["move"], card["reason"], card["waiting_on"]), ("theirs", "review", DANA))
        self.assertNotIn("Tell Dana", card["next"])

    def test_a_card_it_worded_as_a_question_goes_once_your_reply_is_found(self):
        facts = lambda slack: {"issues": {"ABC-1": ticket([self.NOT_ASKING])}, "me": ME, "git": {"tickets": [dict(ROW)]},  # noqa: E731
                               "prs": [dict(PR)], "prs_known": True, "talk": {"slack": {"ABC-1": slack}}}
        asks = [{key: value for key, value in in_slack("x")[0].items() if key != "reply"}]
        detail = {}
        run, _ = watch.build(PROJECT, facts(asks), [], {}, detail)
        old = dict(watch.agent_merge({}, run, detail, self.SAYS)[0], at="2026-01-05T12:00:30Z", decisions={})
        self.assertEqual(old["tickets"]["ABC-1"]["reason"], "answer")
        # Nothing new, and no reply yet: the agent's words stay.
        self.assertEqual(watch.build(PROJECT, facts(asks), [], old, {})[0]["tickets"]["ABC-1"]["reason"], "answer")
        # The same facts, and now your reply in Slack: the rules' card, as news.
        run, changed = watch.build(PROJECT, facts(in_slack("2026-01-05T12:01:00Z")), [], old, {})
        self.assertEqual((run["tickets"]["ABC-1"]["move"], run["tickets"]["ABC-1"]["reason"]), ("theirs", "review"))
        self.assertEqual(changed, ["ABC-1"])

    def test_it_is_told_what_you_replied(self):
        _, one = self.saved(in_slack("2026-01-05T12:01:00Z"))
        told = watch.told("ABC-1", one, None)["slack"][0]
        self.assertEqual(told["you_replied"], {"at": "2026-01-05T12:01", "text": "Yes, please do it and then merge it."})


if __name__ == "__main__":
    unittest.main()
