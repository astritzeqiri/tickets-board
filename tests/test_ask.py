"""Ask: the chat about one ticket. What the agent is told, and that the conversation is saved.

Run from the repository: python3 -m unittest discover tests
"""
import datetime
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tickets"))
import paths  # noqa: E402
import state  # noqa: E402
import watch  # noqa: E402

TODAY = datetime.datetime(2026, 12, 17, tzinfo=datetime.timezone.utc)
CARD = {"title": "Return the flags", "linear_status": "In Review", "stage": "review", "move": "theirs", "waiting_on": "Dana Kim",
        "last": "Dana Kim took the review over; PR 7 has no review yet.", "seen": {"pr": "x"}, "rule": {"stage": "review"}}
SAVED = {"at": "2026-12-17T09:00:00Z", "tickets": {"ABC-1": CARD, "ABC-2": {"title": "Its tests", "parent": "ABC-1", "stage": "building"},
                                                    "ABC-3": {"title": "Something else"}},
         "mismatches": [{"key": "ABC-1:approved-unmerged", "ticket": "ABC-1", "text": "Approved but not merged"},
                        {"key": "ABC-3:other", "ticket": "ABC-3", "text": "Not about this one"}],
         "decisions": {"snoozed": {}, "dismissed": {}}}


def brief(facts, talk):
    return watch.ask_brief("acme", "Kim Roe", "ABC-1", facts, SAVED, [], talk, today=TODAY)


class Brief(unittest.TestCase):
    def test_it_holds_the_ticket_its_card_and_the_question(self):
        text = brief({"id": "ABC-1", "comments": [{"by": "Dana Kim", "text": "I will review it tomorrow"}]},
                     [{"role": "you", "text": "Where are we with this ticket?"}])
        self.assertIn("I will review it tomorrow", text)
        self.assertIn('"waiting_on":"Dana Kim"', text)
        self.assertIn("Today is 2026-12-17, a Thursday. The person is Kim Roe.", text)
        self.assertTrue(text.rstrip().endswith("Answer the person's last message."))
        self.assertIn("Person: Where are we with this ticket?", text)

    def test_only_this_ticket_its_sub_issues_and_its_mismatches_are_told(self):
        text = brief({"id": "ABC-1"}, [{"role": "you", "text": "What is left?"}])
        self.assertIn("ABC-2", text)
        self.assertIn("Approved but not merged", text)
        self.assertNotIn("Something else", text)
        self.assertNotIn("Not about this one", text)

    def test_what_only_a_check_needs_is_left_out_of_the_card(self):
        text = brief({"id": "ABC-1"}, [{"role": "you", "text": "What is left?"}])
        self.assertNotIn('"seen"', text)
        self.assertNotIn('"rule"', text)

    def test_a_ticket_that_could_not_be_read_now_is_told_from_the_last_check(self):
        text = brief(None, [{"role": "you", "text": "Where is it?"}])
        self.assertIn("at the last refresh (2026-12-17T09:00:00Z), not now", text)

    def test_the_conversation_is_told_in_order(self):
        text = brief({"id": "ABC-1"}, [{"role": "you", "text": "Where is it?"}, {"role": "agent", "text": "In review."},
                                       {"role": "you", "text": "Since when?"}])
        self.assertLess(text.index("Person: Where is it?"), text.index("You: In review."))
        self.assertLess(text.index("You: In review."), text.index("Person: Since when?"))


ONE = {"issue": {"title": "Return the flags", "url": "https://linear.app/acme/issue/ABC-1", "state_name": "In Review", "state_type": "started",
                 "priority": None, "parent": None, "created": "2026-12-11T09:00:00Z", "updated": "2026-12-16T09:00:00Z", "mine": True,
                 "owner": "Kim Roe", "blocked_by": [], "blocks": [],
                 "comments": [{"at": "2026-12-16T09:00:00Z", "me": False, "by": "Dana Kim", "text": "I took it over. " + "More. " * 300,
                               "url": "https://linear.app/acme/issue/ABC-1#comment-1"}]},
       "rows": [], "judged": {"stage": "review", "move": "theirs"}, "unchanged": True,
       "prs": [{"id": 7, "repo": "api", "open": True, "created": "2026-12-12T09:00:00Z", "reviewers": [],
                "url": "https://dev.azure.com/acme/p/_git/api/pullrequest/7"}],
       "said": {"slack": [{"at": "2026-12-16T10:00:00Z", "by": "Dana Kim", "where": "DM", "text": "I can take ABC-1 over",
                           "url": "https://acme.slack.com/archives/D1/p1"}]}}


class Told(unittest.TestCase):
    def test_each_thing_carries_where_it_is_so_an_answer_can_link_it(self):
        told = watch.asked_about("ABC-1", ONE, None)
        self.assertEqual(told["url"], "https://linear.app/acme/issue/ABC-1")
        self.assertEqual(told["comments"][0]["url"], "https://linear.app/acme/issue/ABC-1#comment-1")
        self.assertEqual(told["prs"][0]["url"], "https://dev.azure.com/acme/p/_git/api/pullrequest/7")
        self.assertEqual(told["slack"][0]["url"], "https://acme.slack.com/archives/D1/p1")

    def test_a_long_comment_is_told_at_more_length_than_a_judgement_gets(self):
        self.assertGreater(len(watch.asked_about("ABC-1", ONE, None)["comments"][0]["text"]), 1500)
        self.assertNotIn("rule", watch.asked_about("ABC-1", ONE, None))


class Saved(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.kept = paths.HOME, paths.CACHE
        paths.HOME = os.path.join(self.folder, "home")
        paths.CACHE = os.path.join(self.folder, "cache")

    def tearDown(self):
        paths.HOME, paths.CACHE = self.kept
        shutil.rmtree(self.folder)

    def test_a_conversation_is_kept_per_ticket_and_can_be_cleared(self):
        state.ask_said("acme", "ABC-1", "you", "Where is it?")
        state.ask_said("acme", "ABC-1", "agent", "In review.", agent="Claude Code")
        state.ask_said("acme", "ABC-2", "you", "And this one?")
        self.assertEqual([one["text"] for one in state.ask_view("acme", "abc-1")["messages"]], ["Where is it?", "In review."])
        self.assertEqual(state.asks("acme")["ABC-1"], {"count": 2, "last": "Where is it?", "at": state.ask_view("acme", "ABC-1")["messages"][-1]["at"], "running": False})
        state.clear_ask("acme", "ABC-1")
        self.assertEqual(state.ask_view("acme", "ABC-1")["messages"], [])
        self.assertEqual(list(state.asks("acme")), ["ABC-2"])

    def test_a_long_conversation_drops_its_oldest_messages_and_still_starts_at_a_question(self):
        for turn in range(state.ASK_KEEP):
            state.ask_said("acme", "ABC-1", "you", "Question %d" % turn)
            state.ask_said("acme", "ABC-1", "agent", "Answer %d" % turn)
        kept = state.ask_view("acme", "ABC-1")["messages"]
        self.assertEqual(len(kept), state.ASK_KEEP)
        self.assertEqual(kept[0]["text"], "Question %d" % (state.ASK_KEEP // 2))
        self.assertEqual(kept[-1]["text"], "Answer %d" % (state.ASK_KEEP - 1))
        self.assertEqual([one["role"] for one in state.newest(kept[1:], 5)], ["you", "agent", "you", "agent"])

    def test_a_change_is_asked_about_first_and_its_line_is_not_shown(self):
        text, action = state.split_action('Move ABC-1 to Done and tell Dana it shipped?\n\nACTION: set the status to Done and comment "Shipped."')
        self.assertEqual(text, "Move ABC-1 to Done and tell Dana it shipped?")
        self.assertEqual(action, 'set the status to Done and comment "Shipped."')
        self.assertEqual(state.split_action("It is in review, waiting on Dana Kim."), ("It is in review, waiting on Dana Kim.", None))

    def test_only_the_last_thing_said_can_be_confirmed(self):
        state.ask_said("acme", "ABC-1", "you", "mark it done")
        state.ask_said("acme", "ABC-1", "agent", "Move ABC-1 to Done?", action="set the status to Done")
        self.assertEqual(state.pending_action(state.load_asks("acme")["ABC-1"]), "set the status to Done")
        state.ask_said("acme", "ABC-1", "you", "no, to In Review")
        self.assertIsNone(state.pending_action(state.load_asks("acme")["ABC-1"]))
        with self.assertRaises(ValueError):
            state.confirm_ask("acme", "ABC-1")

    def test_what_a_confirmed_change_did_is_said_in_the_conversation(self):
        state.ask_said("acme", "ABC-1", "you", "mark it done")
        job = {"status": "running"}
        state.follow_act("acme", "ABC-1", job, {"status": "done", "changed": ["status: In Review → Done"]})
        last = state.ask_view("acme", "ABC-1")["messages"][-1]
        self.assertEqual((last["text"], last["result"]), ("Done: status: In Review → Done", "done"))
        state.follow_act("acme", "ABC-1", job, {"status": "failed", "error": "two people are called Dana"})
        last = state.ask_view("acme", "ABC-1")["messages"][-1]
        self.assertEqual((last["text"], last.get("failed")), ("Not done: two people are called Dana", True))

    def test_a_question_about_a_ticket_not_on_the_board_is_refused(self):
        state.save("acme", {"tickets": {"ABC-1": {"title": "Return the flags", "stage": "review", "move": "theirs"}}})
        with self.assertRaises(ValueError):
            state.start_ask("acme", "ABC-9", "Where is it?")
        with self.assertRaises(ValueError):
            state.start_ask("acme", "ABC-1", "   ")
        self.assertEqual(state.asks("acme"), {})


if __name__ == "__main__":
    unittest.main()


class BoardActions(unittest.TestCase):
    """What the chat may do on the board itself: done by the board when the person says yes, with no agent."""

    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.kept = paths.HOME, paths.CACHE, state.check_now
        paths.HOME = os.path.join(self.folder, "home")
        paths.CACHE = os.path.join(self.folder, "cache")
        saved = state.load("acme")
        saved.update(tickets={key: dict(value) for key, value in SAVED["tickets"].items()}, mismatches=SAVED["mismatches"])
        state.write("acme", saved)
        self.checked = []
        state.check_now = lambda project, ticket=None, agent=False: self.checked.append((ticket, agent)) or {"started": True}

    def tearDown(self):
        paths.HOME, paths.CACHE, state.check_now = self.kept
        shutil.rmtree(self.folder)

    def test_the_board_line_is_read_and_not_shown(self):
        text, ops = state.split_board("Hide the warning and snooze it until Monday?\nBOARD: hide ABC-1:approved-unmerged; snooze 2026-12-21",
                                      "ABC-1", SAVED)
        self.assertEqual(text, "Hide the warning and snooze it until Monday?")
        self.assertEqual(ops, [("hide", "ABC-1:approved-unmerged"), ("snooze", "2026-12-21")])

    def test_what_is_not_understood_or_not_this_tickets_is_left_out(self):
        self.assertEqual(state.board_ops("hide ABC-3:other; delete; snooze tomorrow; refresh agent; dismiss", "ABC-1", SAVED),
                         [("refresh", "agent"), ("dismiss",)])

    def test_yes_dismisses_and_rechecks_without_an_agent(self):
        state.ask_said("acme", "ABC-1", "you", "dismiss it and check it again")
        ops = [("dismiss",), ("refresh",)]
        state.ask_said("acme", "ABC-1", "agent", "Dismiss ABC-1 for now and check it again?", board=ops,
                       board_said=[state.board_said(op) for op in ops])
        self.assertEqual(state.pending_action(state.load_asks("acme")["ABC-1"]), "dismiss it for now; check it again")
        view = state.confirm_ask("acme", "ABC-1")
        self.assertEqual(view["messages"][-1]["text"], "Done on the board: dismissed for now; recheck started")
        self.assertTrue(view["messages"][-2]["confirmed"])
        self.assertEqual(state.load("acme")["decisions"]["dismissed"]["ABC-1"]["until"], "new")
        self.assertEqual(self.checked, [("ABC-1", False)])
        self.assertIsNone(state.pending_action(state.load_asks("acme")["ABC-1"]))

    def test_hiding_a_warning_hides_only_that_one(self):
        state.ask_said("acme", "ABC-1", "you", "hide that warning")
        state.ask_said("acme", "ABC-1", "agent", "Hide the warning?", board=[("hide", "ABC-1:approved-unmerged")], board_said=["hide the warning"])
        state.confirm_ask("acme", "ABC-1")
        self.assertEqual(list(state.load("acme")["decisions"]["dismissed"]), ["ABC-1:approved-unmerged"])

    def test_the_card_says_when_the_ticket_is_dismissed(self):
        saved = dict(SAVED, decisions={"snoozed": {}, "dismissed": {"ABC-1": {"until": "new"}, "ABC-1:approved-unmerged": {}}})
        text = watch.ask_brief("acme", "Kim Roe", "ABC-1", None, saved, [], [{"role": "you", "text": "hi"}], today=TODAY)
        self.assertIn('"dismissed":"for now', text)
        self.assertIn('"hidden":true', text)

    def test_cancel_drops_the_change_and_says_nothing(self):
        state.ask_said("acme", "ABC-1", "you", "dismiss it")
        state.ask_said("acme", "ABC-1", "agent", "Dismiss ABC-1 for now?", board=[("dismiss",)], board_said=["dismiss it for now"])
        view = state.cancel_ask("acme", "ABC-1")
        self.assertEqual(len(view["messages"]), 2)
        self.assertTrue(view["messages"][-1]["cancelled"])
        self.assertIsNone(state.pending_action(state.load_asks("acme")["ABC-1"]))
        self.assertEqual(state.load("acme")["decisions"]["dismissed"], {})
        with self.assertRaises(ValueError):
            state.confirm_ask("acme", "ABC-1")

    def test_choices_are_read_and_not_shown(self):
        text, choices = state.split_choices("Snooze it, or dismiss it with no date?\n"
                                            "CHOICE: Snooze until 1 January | BOARD: snooze 2027-01-01\n"
                                            "CHOICE: Dismiss for now | BOARD: dismiss\n"
                                            "CHOICE: Do something odd | BOARD: delete\n"
                                            "CHOICE: Move to Done | ACTION: set the status to Done", "ABC-1", SAVED)
        self.assertEqual(text, "Snooze it, or dismiss it with no date?")
        self.assertEqual([one["label"] for one in choices], ["Snooze until 1 January", "Dismiss for now", "Move to Done"])
        self.assertEqual(choices[0]["board"], [("snooze", "2027-01-01")])
        self.assertEqual(choices[2]["action"], "set the status to Done")

    def test_a_picked_choice_is_done_and_named(self):
        state.ask_said("acme", "ABC-1", "you", "dismiss until 1st")
        _, choices = state.split_choices("CHOICE: Snooze until 1 January | BOARD: snooze 2027-01-01\nCHOICE: Dismiss for now | BOARD: dismiss",
                                         "ABC-1", SAVED)
        state.ask_said("acme", "ABC-1", "agent", "Snooze it, or dismiss it with no date?", choices=choices)
        self.assertEqual(state.pending_action(state.load_asks("acme")["ABC-1"]), "Snooze until 1 January or Dismiss for now")
        with self.assertRaises(ValueError):
            state.confirm_ask("acme", "ABC-1")             # a choice must be picked
        view = state.confirm_ask("acme", "ABC-1", 0)
        self.assertEqual(view["messages"][-2]["chose"], "Snooze until 1 January")
        self.assertEqual(view["messages"][-1]["text"], "Done on the board: snoozed until 2027-01-01")
        self.assertEqual(state.load("acme")["decisions"]["snoozed"], {"ABC-1": "2027-01-01"})
        self.assertEqual(state.load("acme")["decisions"]["dismissed"], {})

    def test_a_typed_yes_does_not_pick_among_choices(self):
        state.ask_said("acme", "ABC-1", "you", "dismiss until 1st")
        state.ask_said("acme", "ABC-1", "agent", "Which?", choices=[{"label": "Dismiss for now", "board": [("dismiss",)], "board_said": ["x"]},
                                                               {"label": "Ignore", "board": [("ignore",)], "board_said": ["y"]}])
        kept = state.judge_command
        state.judge_command = lambda *a, **k: (_ for _ in ()).throw(ValueError("no agent here"))
        try:
            with self.assertRaises(ValueError):
                state.start_ask("acme", "ABC-1", "yes")
        finally:
            state.judge_command = kept
        self.assertEqual(state.load("acme")["decisions"]["dismissed"], {})


class BoardChat(unittest.TestCase):
    """The chat about the whole board: told every card from the last refresh, kept apart from the tickets' chats, changes nothing."""

    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.kept = paths.HOME, paths.CACHE
        paths.HOME = os.path.join(self.folder, "home")
        paths.CACHE = os.path.join(self.folder, "cache")

    def tearDown(self):
        paths.HOME, paths.CACHE = self.kept
        shutil.rmtree(self.folder)

    def test_it_is_told_every_card_the_mismatches_and_the_history(self):
        saved = dict(SAVED, decisions={"snoozed": {"ABC-3": "2026-12-21"}, "dismissed": {"ABC-3:other": {"until": None}}})
        text = watch.board_brief("acme", saved, [{"at": "2026-12-16T10:00:00Z", "ticket": "ABC-2", "change": "moved to building"}],
                                 [{"role": "you", "text": "What should I work on?"}], today=TODAY)
        for words in ("Return the flags", "Its tests", "Something else", "Approved but not merged", "moved to building",
                      '"snoozed_until":"2026-12-21"', "Person: What should I work on?", "last refreshed at 2026-12-17T09:00:00Z"):
            self.assertIn(words, text)
        self.assertIn('"key":"ABC-3:other","ticket":"ABC-3","text":"Not about this one","hidden":true', text)
        self.assertNotIn('"seen"', text)
        self.assertTrue(text.rstrip().endswith("Answer the person's last message."))

    def test_it_is_kept_apart_from_the_tickets_chats_and_can_be_cleared(self):
        state.ask_said("acme", state.BOARD_CHAT, "you", "What is waiting on me?")
        state.ask_said("acme", "ABC-1", "you", "Where is it?")
        self.assertEqual(list(state.asks("acme")), ["ABC-1"])
        self.assertEqual([one["text"] for one in state.ask_view("acme", state.BOARD_CHAT)["messages"]], ["What is waiting on me?"])
        state.clear_ask("acme", state.BOARD_CHAT)
        self.assertEqual(state.ask_view("acme", state.BOARD_CHAT)["messages"], [])
        self.assertEqual(list(state.asks("acme")), ["ABC-1"])

    def test_nothing_in_it_can_be_confirmed(self):
        state.ask_said("acme", state.BOARD_CHAT, "you", "mark ABC-1 done")
        state.ask_said("acme", state.BOARD_CHAT, "agent", "This chat only answers.")
        with self.assertRaises(ValueError):
            state.confirm_ask("acme", state.BOARD_CHAT)
        with self.assertRaises(ValueError):
            state.start_ask("acme", state.BOARD_CHAT, "  ")
