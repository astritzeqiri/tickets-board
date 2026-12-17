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
