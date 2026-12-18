"""A change made on the board shows at once: a status that closes a ticket is written into its card, and any other
change made while a check runs gets one more check after it.

Run from the repository: python3 -m unittest discover tests
"""
import os
import shutil
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tickets"))
import paths  # noqa: E402
import state  # noqa: E402


class CheckAgain(unittest.TestCase):
    def setUp(self):
        self.kept = state.auto_check, state.settle_local, state.watch_summary
        self.calls = []
        self.release = threading.Event()
        self.finished = threading.Event()

        def auto_check(project, ticket=None, agent=False):
            self.calls.append(ticket)
            if len(self.calls) == 1:
                self.release.wait(5)
            else:
                self.finished.set()

        state.auto_check = auto_check
        state.settle_local = lambda project: None
        state.watch_summary = lambda project: {}

    def tearDown(self):
        state.auto_check, state.settle_local, state.watch_summary = self.kept
        state.WATCHING.clear()
        state.AGAIN.clear()

    def test_changes_during_a_check_queue_one_more(self):
        self.assertTrue(state.check_now("acme", "ABC-1", changed=True)["started"])
        self.assertFalse(state.check_now("acme", "ABC-2", changed=True)["started"])
        self.assertFalse(state.check_now("acme", "ABC-3", changed=True)["started"])
        self.release.set()
        self.assertTrue(self.finished.wait(5))
        self.assertEqual(self.calls, ["ABC-1", None])

    def test_check_now_without_a_change_queues_nothing(self):
        state.check_now("acme", "ABC-1")
        state.check_now("acme")
        self.assertNotIn("acme", state.AGAIN)
        self.release.set()


class MoveToDone(unittest.TestCase):
    """A status the board sets is written into the saved card, so the card moves without waiting for a check."""

    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.kept = paths.HOME
        paths.HOME = self.folder
        saved = state.empty("acme")
        saved["at"] = "2026-01-01T09:00:00"
        saved["tickets"]["ABC-1"] = {"title": "Fix the login", "stage": "production", "move": "mine",
                                     "linear_status": "In Staging", "last": "Out on production", "next": "Move it to Done"}
        saved["mismatches"] = [{"ticket": "ABC-1", "key": "ABC-1:x", "text": "The label says In Staging."}]
        state.write("acme", saved)

    def tearDown(self):
        paths.HOME = self.kept
        shutil.rmtree(self.folder)
        state.WATCHING.clear()
        state.AGAIN.clear()

    def test_done_moves_the_card_and_undo_puts_it_back(self):
        self.assertTrue(state.set_status("acme", "ABC-1", "Done"))
        card = state.load("acme")["tickets"]["ABC-1"]
        self.assertEqual((card["move"], card["stage"], card["linear_status"]), ("done", "production", "Done"))
        self.assertEqual(state.load("acme")["mismatches"], [])
        self.assertTrue(state.set_status("acme", "ABC-1", "In Staging"))
        back = state.load("acme")
        self.assertEqual(back["tickets"]["ABC-1"]["move"], "mine")
        self.assertEqual(back["tickets"]["ABC-1"]["next"], "Move it to Done")
        self.assertNotIn("closed_here", back["tickets"]["ABC-1"])
        self.assertEqual(len(back["mismatches"]), 1)

    def test_a_status_that_does_not_close_is_left_to_a_check(self):
        self.assertFalse(state.set_status("acme", "ABC-1", "In Review"))
        self.assertEqual(state.load("acme")["tickets"]["ABC-1"]["move"], "mine")

    def test_a_check_that_read_before_the_change_does_not_save_over_it(self):
        old = state.load("acme")
        state.WATCHING["acme"] = None
        state.set_status("acme", "ABC-1", "Done")
        self.assertFalse(state.unchanged(state.load("acme"), old))
        self.assertIn("acme", state.AGAIN)


if __name__ == "__main__":
    unittest.main()
