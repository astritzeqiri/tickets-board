"""What a chat is doing now, from what its agent saved: at work, waiting for you, or parked on someone else.

Run from the repository: python3 -m unittest discover tests
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tickets"))
import chats  # noqa: E402

NOW = 1_800_000_000
OPEN = {"status": "idle", "at": NOW - 600}


def chat(title, **more):
    return dict({"agent": "claude", "id": "local_1", "title": title}, **more)


class ChatState(unittest.TestCase):
    def test_a_turn_that_ended_with_an_ask_waits_for_you(self):
        asked = chat("🚧 ABC-1: Return the flags", ended="blocked", asks="Push it now?")
        self.assertEqual(chats.state_of(asked, OPEN, NOW), ("reply", "Push it now?"))

    def test_a_chat_titled_as_waiting_on_someone_else_is_parked(self):
        parked = chat("⏳ ABC-1: Return the flags", ended="blocked", asks="tell me when Dana and Sam reply")
        self.assertEqual(chats.state_of(parked, OPEN, NOW), ("parked", "tell me when Dana and Sam reply"))
        self.assertEqual(chats.state_of(chat("⏳ ABC-1: Return the flags"), OPEN, NOW), ("parked", None))

    def test_a_parked_chat_that_is_at_work_or_asks_mid_turn_still_says_so(self):
        parked = chat("⏳ ABC-1: Return the flags", ended="blocked", asks="tell me when Dana replies")
        self.assertEqual(chats.state_of(parked, {"status": "busy"}, NOW), ("running", None))
        self.assertEqual(chats.state_of(parked, {"status": "waiting", "waiting_for": "approve Bash"}, NOW), ("asking", "approve Bash"))

    def test_a_parked_chat_that_is_not_open_says_nothing(self):
        self.assertEqual(chats.state_of(chat("⏳ ABC-1: Return the flags", ended="blocked"), None, NOW), (None, None))

    def test_a_parked_chat_does_not_lead_its_ticket(self):
        found = {"chats": {"ABC-1": [chat("⏳ ABC-1: Return the flags", ended="blocked", asks="tell me when Dana replies"),
                                     chat("🚧 ABC-1: Return the flags", id="local_2", ended="blocked", asks="Push it now?")]}}
        real = chats.open_chats
        chats.open_chats = lambda config: {"local_1": OPEN, "local_2": OPEN}
        try:
            rows = chats.settle(found, NOW)["chats"]["ABC-1"]
        finally:
            chats.open_chats = real
        self.assertEqual([row["state"] for row in rows], ["reply", "parked"])
        self.assertEqual(rows[1]["wants"], "tell me when Dana replies")


if __name__ == "__main__":
    unittest.main()
