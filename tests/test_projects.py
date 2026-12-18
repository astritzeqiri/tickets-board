"""The main page's order of projects, and deleting a project: it takes only its own files, and only when its name is
typed.

Run from the repository: python3 -m unittest discover tests
"""
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tickets"))
import mcp  # noqa: E402
import paths  # noqa: E402
import state  # noqa: E402
import watch  # noqa: E402


class Projects(unittest.TestCase):
    def setUp(self):
        self.home, self.cache = tempfile.mkdtemp(), tempfile.mkdtemp()
        self.saved = (paths.HOME, paths.CACHE, os.environ.pop("TICKET_PROJECTS_FILE", None), mcp.forget, watch.own_saved)
        paths.HOME, paths.CACHE = self.home, self.cache
        self.forgotten = []
        mcp.forget = self.forgotten.append              # never the real Keychain
        watch.own_saved = lambda source, project: False
        self.write(os.path.join(self.home, "projects.json"), {"projects": {
            "acme": {"root": "/tmp/acme", "ticket_prefixes": ["ABC"]},
            "acme-old": {"root": "/tmp/acme-old", "ticket_prefixes": ["OLD"]},
            "beta": {"root": "/tmp/beta", "ticket_prefixes": ["BET"]}}})
        for name in ("acme", "acme-old"):
            self.write(os.path.join(self.home, "state-%s.json" % name), state.empty(name))
            self.write(os.path.join(self.cache, "git-%s.json" % name), {})
        with open(os.path.join(self.home, "history-acme.jsonl"), "w") as handle:
            handle.write("{}\n{}\n")
        self.write(os.path.join(self.home, "act-acme-ABC-1.json"), {})

    def tearDown(self):
        paths.HOME, paths.CACHE, named, mcp.forget, watch.own_saved = self.saved
        if named:
            os.environ["TICKET_PROJECTS_FILE"] = named
        shutil.rmtree(self.home)
        shutil.rmtree(self.cache)

    def write(self, path, value):
        with open(path, "w") as handle:
            json.dump(value, handle)

    def test_the_saved_order_comes_first_and_the_rest_follow_by_name(self):
        state.save_order(["beta", "acme-old"])
        self.assertEqual(state.ordered({"acme", "acme-old", "beta", "gamma"}), ["beta", "acme-old", "acme", "gamma"])

    def test_an_order_with_a_bad_name_is_refused(self):
        with self.assertRaises(ValueError):
            state.save_order(["acme", "../etc"])

    def test_deleting_needs_the_name_typed(self):
        with self.assertRaises(ValueError):
            state.remove_project("acme", "acm")
        self.assertTrue(os.path.exists(os.path.join(self.home, "state-acme.json")))

    def test_deleting_takes_only_that_projects_files(self):
        state.save_order(["acme", "beta"])
        loss = state.removal("acme")
        self.assertEqual((loss["changes"], loss["configured"]), (2, True))
        state.remove_project("acme", "acme")
        left = sorted(os.listdir(self.home)) + sorted(os.listdir(self.cache))
        self.assertEqual(left, ["board.json", "projects.json", "state-acme-old.json", "git-acme-old.json"])
        with open(os.path.join(self.home, "projects.json")) as handle:
            self.assertEqual(sorted(json.load(handle)["projects"]), ["acme-old", "beta"])
        self.assertEqual(state.read_settings()["project_order"], ["beta"])
        self.assertIn("linear-key:acme", self.forgotten)


if __name__ == "__main__":
    unittest.main()
