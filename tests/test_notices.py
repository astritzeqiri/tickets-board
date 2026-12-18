"""The notices the menu bar icon shows as macOS notifications: a ticket that is back with you.

Run from the repository: python3 -m unittest discover tests
"""
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tickets"))
import paths  # noqa: E402
import state  # noqa: E402


def ticket(move, **more):
    return dict({"stage": "review", "move": move, "title": "Fix the login"}, **more)


class Notices(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.kept = paths.HOME, paths.CACHE
        paths.HOME = os.path.join(self.folder, "home")
        paths.CACHE = os.path.join(self.folder, "cache")

    def tearDown(self):
        paths.HOME, paths.CACHE = self.kept
        shutil.rmtree(self.folder)

    def save(self, tickets, snoozed=None):
        state.save("acme", {"tickets": tickets})
        if snoozed:
            saved = state.load("acme")
            saved["decisions"]["snoozed"] = snoozed
            state.write("acme", saved)

    def test_a_ticket_that_waited_on_someone_else_and_is_yours_again_is_told(self):
        self.save({"ABC-1": ticket("theirs", waiting_on="Dana")})
        self.save({"ABC-1": ticket("mine", next="Answer the review")})
        told = state.latest_notices()
        self.assertEqual([one["title"] for one in told], ["ABC-1 is back with you"])
        self.assertIn("It was waiting on Dana.", told[0]["text"])
        self.assertIn("Answer the review", told[0]["text"])
        self.assertEqual(told[0]["n"], 1)

    def test_the_first_check_and_a_ticket_that_stays_yours_tell_nothing(self):
        self.save({"ABC-1": ticket("mine")})
        self.save({"ABC-1": ticket("mine", next="Something new")})
        self.assertEqual(state.latest_notices(), [])

    def test_a_new_ticket_that_is_yours_to_act_on_is_told(self):
        self.save({"ABC-1": ticket("mine")})
        self.save({"ABC-1": ticket("mine"), "ABC-2": ticket("mine"), "ABC-3": ticket("theirs")})
        self.assertEqual([one["ticket"] for one in state.latest_notices()], ["ABC-2"])

    def test_a_snoozed_ticket_stays_quiet(self):
        self.save({"ABC-1": ticket("theirs")}, snoozed={"ABC-1": "2999-01-01"})
        self.save({"ABC-1": ticket("mine")})
        self.assertEqual(state.latest_notices(), [])

    def test_many_at_once_become_one(self):
        self.save({"ABC-%d" % n: ticket("theirs") for n in range(5)})
        self.save({"ABC-%d" % n: ticket("mine") for n in range(5)})
        told = state.latest_notices()
        self.assertEqual(len(told), 1)
        self.assertEqual(told[0]["title"], "5 tickets are back with you")


if __name__ == "__main__":
    unittest.main()


class DismissedUntilSomethingNew(unittest.TestCase):
    """A ticket dismissed from its card stays off the board until a refresh finds something new on it that is your move."""

    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.kept = paths.HOME, paths.CACHE, state.now
        paths.HOME = os.path.join(self.folder, "home")
        paths.CACHE = os.path.join(self.folder, "cache")
        self.clock = iter("2026-01-05T10:%02d:00Z" % minute for minute in range(60))
        state.now = lambda: next(self.clock)
        state.save("acme", {"tickets": {"ABC-1": ticket("theirs", waiting_on="Kim Roe", changed_at="2026-01-05T09:00:00Z")}})
        state.decide("acme", "dismiss", "ABC-1", until="new")

    def tearDown(self):
        paths.HOME, paths.CACHE, state.now = self.kept
        shutil.rmtree(self.folder)

    def dismissed(self):
        return state.load("acme")["decisions"]["dismissed"]

    def test_it_is_saved_until_something_new(self):
        self.assertEqual(self.dismissed()["ABC-1"]["until"], "new")

    def test_the_same_card_again_keeps_it_away(self):
        state.save("acme", {"tickets": {"ABC-1": ticket("theirs", waiting_on="Kim Roe", changed_at="2026-01-05T09:00:00Z")}})
        self.assertIn("ABC-1", self.dismissed())

    def test_something_new_that_is_not_yours_keeps_it_away(self):
        state.save("acme", {"tickets": {"ABC-1": ticket("theirs", waiting_on="Lou Voss", changed_at="2026-01-05T10:30:00Z")}})
        self.assertIn("ABC-1", self.dismissed())
        self.assertEqual(state.latest_notices(), [])

    def test_something_new_that_is_yours_brings_it_back_and_says_so(self):
        state.save("acme", {"tickets": {"ABC-1": ticket("mine", next="Answer Kim Roe", changed_at="2026-01-05T10:30:00Z")}})
        self.assertNotIn("ABC-1", self.dismissed())
        told = state.latest_notices()
        self.assertEqual([one["title"] for one in told], ["ABC-1 is back with you"])
        self.assertIn("You had dismissed it", told[0]["text"])

    def test_a_card_that_was_already_yours_comes_back_only_when_it_changes(self):
        state.save("acme", {"tickets": {"ABC-1": ticket("mine", changed_at="2026-01-05T09:00:00Z")}})
        self.assertIn("ABC-1", self.dismissed())
        self.assertEqual(state.latest_notices(), [])

    def test_ignored_with_take_action_stays_until_brought_back(self):
        state.decide("acme", "dismiss", "ABC-1", note="ignored with Take action")
        state.save("acme", {"tickets": {"ABC-1": ticket("mine", changed_at="2026-01-05T10:30:00Z")}})
        self.assertIn("ABC-1", self.dismissed())
