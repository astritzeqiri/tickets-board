"""Tickets added to the board by hand: saved with the board's decisions, read by each refresh whoever they are
assigned to, marked on their card with the person's note, and dropped once they close and leave the board.

Run from the repository: python3 -m unittest discover tests
"""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tickets"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paths  # noqa: E402
import state  # noqa: E402
import watch  # noqa: E402
from test_run import ARun, ticket  # noqa: E402


class Saved(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.kept = paths.HOME, paths.CACHE
        paths.HOME = os.path.join(self.folder, "home")
        paths.CACHE = os.path.join(self.folder, "cache")
        self.entry = mock.patch.object(state, "project_entry", return_value={"ticket_prefixes": ["ABC", "XYZ"]})
        self.entry.start()

    def tearDown(self):
        self.entry.stop()
        paths.HOME, paths.CACHE = self.kept
        shutil.rmtree(self.folder)

    def added(self):
        return state.load("acme")["decisions"]["added"]

    def test_adding_keeps_the_id_upper_case_with_its_note(self):
        state.decide("acme", "add", " abc-1 ", note="  Needs a rebase  ")
        self.assertEqual(list(self.added()), ["ABC-1"])
        self.assertEqual(self.added()["ABC-1"]["note"], "Needs a rebase")

    def test_adding_again_changes_the_note_and_keeps_when_it_was_added(self):
        state.decide("acme", "add", "ABC-1", note="first")
        at = self.added()["ABC-1"]["at"]
        state.decide("acme", "add", "ABC-1", note="second")
        self.assertEqual(self.added()["ABC-1"], {"at": at, "note": "second"})
        state.decide("acme", "add", "ABC-1")
        self.assertEqual(self.added()["ABC-1"]["note"], "second")

    def test_adding_brings_back_a_dismissed_or_snoozed_ticket(self):
        state.decide("acme", "dismiss", "ABC-1")
        state.decide("acme", "snooze", "ABC-1", "2999-01-01")
        state.decide("acme", "add", "ABC-1")
        decisions = state.load("acme")["decisions"]
        self.assertNotIn("ABC-1", decisions["dismissed"])
        self.assertNotIn("ABC-1", decisions["snoozed"])

    def test_an_id_that_is_not_a_ticket_or_not_the_projects_is_refused(self):
        for bad in ("ABC", "abc 1", "ABC-1; drop", "DEF-1"):
            with self.assertRaises(ValueError):
                state.decide("acme", "add", bad)
        self.assertEqual(self.added(), {})

    def test_drop_forgets_it(self):
        state.decide("acme", "add", "XYZ-2", note="why")
        state.decide("acme", "drop", "xyz-2")
        self.assertEqual(self.added(), {})

    def test_a_refresh_keeps_the_list(self):
        state.decide("acme", "add", "ABC-1")
        state.save("acme", {"tickets": {"ABC-1": {"stage": "review", "move": "mine"}}})
        self.assertIn("ABC-1", self.added())

    def test_one_that_closed_and_left_the_board_is_dropped(self):
        state.decide("acme", "add", "ABC-1")
        state.decide("acme", "add", "ABC-2")
        state.save("acme", {"tickets": {"ABC-1": {"stage": "done", "move": "done"}, "ABC-2": {"stage": "review", "move": "mine"}}})
        state.save("acme", {"tickets": {}})
        # ABC-1 closed and left: dropped. ABC-2 left while open (a source down, a move): kept.
        self.assertEqual(list(self.added()), ["ABC-2"])

    def test_one_never_read_is_kept_so_the_board_can_say_so(self):
        state.decide("acme", "add", "ABC-9")
        state.save("acme", {"tickets": {}})
        self.assertIn("ABC-9", self.added())


class Marked(unittest.TestCase):
    def test_someone_elses_ticket_added_by_hand_is_marked_with_its_note(self):
        issues = {"ABC-1": ticket(mine=False, owner="Dana Lee"), "ABC-2": ticket("ABC-2")}
        watch.mark_added(issues, {"ABC-1": {"note": "Copy the data into new tables"}, "ABC-3": {}}, chats=[])
        self.assertTrue(issues["ABC-1"]["by_hand"])
        self.assertTrue(issues["ABC-1"]["hand_only"])
        self.assertTrue(issues["ABC-1"]["by_chat"])
        self.assertEqual(issues["ABC-1"]["hand_note"], "Copy the data into new tables")
        self.assertNotIn("by_hand", issues["ABC-2"])
        self.assertNotIn("ABC-3", issues)

    def test_one_a_chat_also_names_is_not_hand_only(self):
        issues = {"ABC-1": ticket(by_chat=True, owner="Dana Lee")}
        watch.mark_added(issues, {"ABC-1": {}}, chats=["ABC-1"])
        self.assertTrue(issues["ABC-1"]["by_hand"])
        self.assertNotIn("hand_only", issues["ABC-1"])

    def test_the_saved_list_is_read_from_the_last_run(self):
        self.assertEqual(watch.added_by_hand({"decisions": {"added": {"ABC-1": {"note": "n"}}}}), {"ABC-1": {"note": "n"}})
        self.assertEqual(watch.added_by_hand({}), {})


class Judged(ARun):
    def test_the_card_says_added_by_hand_and_no_session_mismatch(self):
        issue = ticket(by_chat=True, owner="Dana Lee")
        watch.mark_added({"ABC-1": issue}, {"ABC-1": {"note": "needs a rebase"}}, chats=[])
        run, _ = self.build({}, issues={"ABC-1": issue})
        card = run["tickets"]["ABC-1"]
        self.assertTrue(card["by_hand"])
        self.assertNotIn("by_chat", card)
        self.assertEqual(card["owner"], "Dana Lee")
        self.assertFalse([one for one in run["mismatches"] if "chat-not-assigned" in (one.get("key") or "")])

    def test_the_agent_is_told_the_persons_note(self):
        issue = ticket(by_hand=True, hand_note="needs a rebase")
        detail = {}
        watch.build({"name": "acme", "root": "/work/acme"}, {"issues": {"ABC-1": issue}, "me": "Sam Park", "git": {"tickets": []},
                                                             "prs": [], "prs_known": True, "talk": {}}, [], {}, detail)
        told = watch.told("ABC-1", detail["tickets"]["ABC-1"], None)
        self.assertTrue(told["added_by_hand"])
        self.assertEqual(told["persons_note"], "needs a rebase")

    def test_the_board_chat_hears_of_the_ones_not_read_yet(self):
        saved = {"tickets": {"ABC-1": {"title": "Flags", "stage": "review"}},
                 "decisions": {"added": {"ABC-1": {"note": "rebase"}, "ABC-2": {"note": "copy the data"}}}}
        brief = watch.board_brief("acme", saved, [], [{"role": "you", "text": "What is on the board?"}])
        self.assertIn('"persons_note":"rebase"', brief)
        self.assertIn('added_by_hand_not_read_yet: [{"id":"ABC-2","persons_note":"copy the data"}]', brief)


if __name__ == "__main__":
    unittest.main()
