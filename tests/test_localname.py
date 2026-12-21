"""The board's own name (tickets.local): which board gets it, which address is given out, who may use it."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tickets"))
import localname  # noqa: E402
import state  # noqa: E402


class Chosen(unittest.TestCase):
    def pick(self, port, platform="darwin", **env):
        with mock.patch.object(sys, "platform", platform), mock.patch.dict(os.environ, env):
            if "TICKETS_BOARD_NAME" not in env:
                os.environ.pop("TICKETS_BOARD_NAME", None)
            return localname.chosen(port)

    def test_only_the_usual_board_on_a_mac_has_the_name(self):
        self.assertEqual(self.pick(4777), "tickets.local")
        self.assertIsNone(self.pick(4778))
        self.assertIsNone(self.pick(4777, platform="linux"))

    def test_the_setting_names_it_or_turns_it_off(self):
        self.assertEqual(self.pick(4778, TICKETS_BOARD_NAME="Acme.local"), "acme.local")
        self.assertIsNone(self.pick(4777, TICKETS_BOARD_NAME=""))

    def test_a_name_that_is_not_local_is_refused(self):
        for name in ("example.com", "local", ".local", "a.b.local", "a.local:80", "-a.local"):
            self.assertIsNone(self.pick(4777, TICKETS_BOARD_NAME=name), name)


class Working(unittest.TestCase):
    def test_no_port_when_port_80_answers(self):
        self.assertEqual(localname.working("tickets.local", 4777, lambda _: True), "http://tickets.local")

    def test_the_port_when_another_program_has_port_80(self):
        self.assertEqual(localname.working("tickets.local", 4777, lambda a: a.endswith(":4777")), "http://tickets.local:4777")

    def test_none_when_the_name_does_not_reach_the_board(self):
        self.assertIsNone(localname.working("tickets.local", 4777, lambda _: False))


class Allowed(unittest.TestCase):
    def ask(self, host, origin=None):
        board = state.Board.__new__(state.Board)
        board.hosts = ("localhost:4777",) + localname.hosts("tickets.local", 4777)
        board.headers = {"Host": host, "Origin": origin} if origin else {"Host": host}
        return board.allowed()

    def test_the_name_is_let_in(self):
        self.assertTrue(self.ask("tickets.local", "http://tickets.local"))
        self.assertTrue(self.ask("tickets.local:4777"))

    def test_other_sites_are_not(self):
        self.assertFalse(self.ask("evil.example"))
        self.assertFalse(self.ask("tickets.local", "http://evil.example"))
        self.assertFalse(self.ask("tickets.local.evil.example"))


if __name__ == "__main__":
    unittest.main()
