"""Reading GitHub: the `gh` commands run side by side, and the pull requests come out in the order they always did.

Run from the repository: python3 -m unittest discover tests
"""
import json
import os
import sys
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tickets"))
import watch  # noqa: E402

PROJECT = {"name": "acme", "github_owners": ["acme"]}
REPOS = ["/work/acme/api", "/work/acme/web", "/work/acme/notes"]
OPEN = [{"number": 7, "title": "ABC-1 Return the flags", "repository": {"name": "api"}, "url": "https://github.com/acme/api/pull/7",
         "isDraft": False, "createdAt": "2026-01-05T10:00:00Z"},
        {"number": 3, "title": "ABC-2 Show the flags", "repository": {"name": "web"}, "url": "https://github.com/acme/web/pull/3",
         "isDraft": True, "createdAt": "2026-01-05T11:00:00Z"},
        {"number": 9, "title": "Not in this project", "repository": {"name": "elsewhere"}, "url": "https://github.com/acme/elsewhere/pull/9",
         "isDraft": False, "createdAt": "2026-01-05T12:00:00Z"}]
DETAILS = {"https://github.com/acme/api/pull/7": {"headRefName": "abc-1-flags", "mergeable": "CONFLICTING", "statusCheckRollup": [],
                                                  "latestReviews": [{"author": {"login": "dana"}, "state": "APPROVED"}],
                                                  "reviewRequests": [{"login": "kim"}]},
           "https://github.com/acme/web/pull/3": {"headRefName": "abc-2-flags", "mergeable": "MERGEABLE", "statusCheckRollup": [],
                                                  "latestReviews": [], "reviewRequests": []}}
MERGED = {"acme/api": [{"number": 5, "title": "ABC-3", "url": "https://github.com/acme/api/pull/5", "headRefName": "abc-3",
                        "createdAt": "2026-01-02T10:00:00Z", "closedAt": "2026-01-03T10:00:00Z"}],
          "acme/web": []}


class TheGitHubRead(unittest.TestCase):
    def setUp(self):
        self.kept = watch.run, watch.shutil.which, watch.git_stage.git, watch.github_env
        self.ran, self.at_once, self.most, self.lock = [], 0, 0, threading.Lock()
        watch.run = self.gh
        watch.shutil.which = lambda name: "/usr/bin/" + name
        watch.github_env = lambda project=None: None
        # The third repository is not on GitHub under this owner: it is asked about nothing.
        watch.git_stage.git = lambda repo, *args, **more: ("git@github.com:acme/%s.git" % os.path.basename(repo)
                                                          if os.path.basename(repo) != "notes" else "git@example.com:other/notes.git")

    def tearDown(self):
        watch.run, watch.shutil.which, watch.git_stage.git, watch.github_env = self.kept

    def gh(self, command, timeout=30, env=None):
        with self.lock:
            self.ran.append(command[1:3])
            self.at_once += 1
            self.most = max(self.most, self.at_once)
        time.sleep(0.05)
        with self.lock:
            self.at_once -= 1
        if command[1:3] == ["search", "prs"]:
            return json.dumps(OPEN)
        if command[1:3] == ["pr", "view"]:
            return json.dumps(DETAILS[command[3]])
        return json.dumps(MERGED[command[command.index("--repo") + 1]])

    def test_open_ones_come_first_then_what_merged_in_each_repository(self):
        prs = watch.read_github(PROJECT, REPOS)
        self.assertEqual([(one["repo"], one["id"], one["open"]) for one in prs], [("api", 7, True), ("web", 3, True), ("api", 5, False)])
        first = prs[0]
        self.assertEqual((first["branch"], first["conflicts"], first["draft"]), ("abc-1-flags", True, False))
        self.assertEqual(first["reviewers"], [{"name": "dana", "vote": "approved"}, {"name": "kim", "vote": "none"}])
        self.assertTrue(prs[1]["draft"])
        self.assertEqual(prs[2]["closed"], "2026-01-03T10:00:00Z")

    def test_the_commands_run_side_by_side(self):
        watch.read_github(PROJECT, REPOS)
        self.assertEqual(sorted(self.ran), [["pr", "list"], ["pr", "list"], ["pr", "view"], ["pr", "view"], ["search", "prs"]])
        self.assertGreater(self.most, 1)

    def test_a_command_that_fails_stops_the_read(self):
        def fails(command, timeout=30, env=None):
            if command[1:3] == ["pr", "view"]:
                raise watch.Unreadable("gh failed: not signed in")
            return self.gh(command)
        watch.run = fails
        with self.assertRaises(watch.Unreadable):
            watch.read_github(PROJECT, REPOS)


if __name__ == "__main__":
    unittest.main()
