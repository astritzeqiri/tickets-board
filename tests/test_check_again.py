"""A change made on the board while a check runs gets one more check after it, so the card moves at once.

Run from the repository: python3 -m unittest discover tests
"""
import os
import sys
import threading
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tickets"))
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


if __name__ == "__main__":
    unittest.main()
