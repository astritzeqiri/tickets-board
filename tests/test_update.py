"""Updates from the GitHub releases: comparing versions, asking GitHub at most once a day, and moving a clone to a
release only when nothing of the person's can be lost. The clones are real git repositories in a scratch folder,
with a bare one standing in for GitHub.

Run from the repository: python3 -m unittest discover tests
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.error

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tickets"))
import update  # noqa: E402


def run(folder, *args):
    done = subprocess.run(["git", "-C", folder, "-c", "user.name=Test", "-c", "user.email=test@example.com",
                           "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false"] + list(args), capture_output=True, text=True)
    if done.returncode != 0:
        raise AssertionError("git %s: %s" % (" ".join(args), done.stderr))
    return done.stdout.strip()


def write(folder, name, text):
    path = os.path.join(folder, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


class Scratch(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.saved = (update.paths.HOME, update.paths.CACHE)
        update.paths.HOME = os.path.join(self.root, "home")
        update.paths.CACHE = os.path.join(self.root, "cache")

    def tearDown(self):
        update.paths.HOME, update.paths.CACHE = self.saved
        shutil.rmtree(self.root, ignore_errors=True)


class Versions(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(update.parse("v1.2.3"), (1, 2, 3))
        self.assertEqual(update.parse("0.10.0"), (0, 10, 0))
        for wrong in (None, "", "v1.2", "1.2.3-rc1", "latest"):
            self.assertIsNone(update.parse(wrong))

    def test_newer_compares_numbers_not_text(self):
        self.assertTrue(update.newer("v0.10.0", "0.9.0"))
        self.assertFalse(update.newer("v0.1.0", "0.1.0"))
        self.assertFalse(update.newer("v0.1.0", "0.2.0"))
        self.assertFalse(update.newer("v0.2.0", "unknown"))


class AskingGitHub(Scratch):
    def test_asks_once_a_day(self):
        calls = []
        fetch = lambda: calls.append(1) or {"tag": "v0.2.0"}  # noqa: E731
        update.latest(now=1000, fetch=fetch)
        update.latest(now=1000 + 3600, fetch=fetch)
        self.assertEqual(len(calls), 1)
        update.latest(now=1000 + update.CHECK_EVERY, fetch=fetch)
        self.assertEqual(len(calls), 2)

    def test_a_failed_check_keeps_the_release_seen_before_and_tries_again_sooner(self):
        update.latest(now=0, fetch=lambda: {"tag": "v0.2.0"})

        def down():
            raise urllib.error.URLError("no network")
        seen = update.latest(now=update.CHECK_EVERY, fetch=down)
        self.assertEqual(seen["latest"]["tag"], "v0.2.0")
        self.assertEqual(seen["error"], "no network")
        calls = []
        update.latest(now=update.CHECK_EVERY + update.RETRY_AFTER, fetch=lambda: calls.append(1) or {"tag": "v0.3.0"})
        self.assertEqual(calls, [1])

    def test_no_release_yet_says_so(self):
        def missing():
            raise urllib.error.HTTPError(update.LATEST, 404, "Not Found", {}, None)
        self.assertEqual(update.latest(now=0, fetch=missing)["error"], "no release is published yet")

    def test_off_never_asks(self):
        os.makedirs(update.paths.HOME)
        write(update.paths.HOME, "board.json", json.dumps({"updates": "off"}))

        def never():
            raise AssertionError("asked GitHub with updates off")
        self.assertEqual(update.status(repo=self.root, fetch=never)["mode"], "off")


class InTheBoard(Scratch):
    def setUp(self):
        super().setUp()
        update.LOOKED[0] = 0
        update.TRIED.clear()
        self.installed = []
        self.original = update.apply
        update.apply = lambda tag, **kwargs: self.installed.append(tag) or {"updated": True}
        write(self.root, "tickets/version.py", 'VERSION = "0.1.0"\n')
        self.status = update.status
        update.status = lambda fetch=None: dict(self.status(repo=self.root, fetch=fetch), blocked=[])

    def tearDown(self):
        update.apply, update.status = self.original, self.status
        super().tearDown()

    def mode(self, value):
        os.makedirs(update.paths.HOME, exist_ok=True)
        write(update.paths.HOME, "board.json", json.dumps({"updates": value}))

    def test_tell_me_only_checks(self):
        update.tick(lambda: True, now=10 ** 6, fetch=lambda: {"tag": "v9.0.0"})
        self.assertEqual(update.read_cache()["latest"]["tag"], "v9.0.0")
        self.assertEqual(self.installed, [])

    def test_install_them_installs_while_idle(self):
        self.mode("auto")
        update.tick(lambda: False, now=10 ** 6, fetch=lambda: {"tag": "v9.0.0"})
        self.assertEqual(self.installed, [])
        update.tick(lambda: True, now=10 ** 6 + update.LOOK_EVERY, fetch=lambda: {"tag": "v9.0.0"})
        self.assertEqual(self.installed, ["v9.0.0"])
        # A failed try is not repeated at once.
        update.tick(lambda: True, now=10 ** 6 + 2 * update.LOOK_EVERY, fetch=lambda: {"tag": "v9.0.0"})
        self.assertEqual(self.installed, ["v9.0.0"])

    def test_unknown_mode_is_tell_me(self):
        self.mode("sometimes")
        self.assertEqual(update.mode(), "notify")

    def test_notice_names_only_a_newer_release(self):
        write(self.root, "tickets/version.py", 'VERSION = "0.2.0"\n')
        update.write_cache({"checked_at": 0, "latest": {"tag": "v0.2.0"}, "error": None})
        self.assertEqual(update.notice(self.root), {"version": "0.2.0"})
        update.write_cache({"checked_at": 0, "latest": {"tag": "v0.3.0", "url": "https://example.com"}, "error": None})
        self.assertEqual(update.notice(self.root), {"version": "0.2.0", "latest": "v0.3.0", "url": "https://example.com"})


class Moving(Scratch):
    """A bare repository stands in for GitHub; `dev` publishes releases to it and `user` is a person's clone."""

    def setUp(self):
        super().setUp()
        self.origin, self.dev, self.user = (os.path.join(self.root, name) for name in ("origin.git", "dev", "user"))
        subprocess.run(["git", "init", "--quiet", "--bare", self.origin], check=True)
        run(self.origin, "symbolic-ref", "HEAD", "refs/heads/main")
        subprocess.run(["git", "init", "--quiet", self.dev], check=True)
        run(self.dev, "checkout", "--quiet", "-b", "main")
        run(self.dev, "remote", "add", "origin", self.origin)
        self.release("0.1.0")
        subprocess.run(["git", "clone", "--quiet", self.origin, self.user], check=True)
        self.release("0.2.0")

    def release(self, version):
        write(self.dev, "tickets/version.py", 'VERSION = "%s"\n' % version)
        run(self.dev, "add", "-A")
        run(self.dev, "commit", "--quiet", "-m", "Version " + version)
        run(self.dev, "tag", "v" + version)
        run(self.dev, "push", "--quiet", "origin", "main", "v" + version)

    def apply(self, target=None):
        return update.apply(target, repo=self.user, fetch=lambda: {"tag": "v0.2.0"}, after=False)

    def test_moves_to_the_newest_release(self):
        self.assertEqual(update.version_on_disk(self.user), "0.1.0")
        answer = self.apply()
        self.assertTrue(answer["updated"], answer)
        self.assertEqual((answer["from"], answer["to"]), ("0.1.0", "0.2.0"))
        self.assertEqual(update.describe(self.user), "v0.2.0")
        self.assertEqual(self.apply()["updated"], False)

    def test_goes_back_to_an_older_release(self):
        self.apply()
        answer = self.apply("0.1.0")
        self.assertTrue(answer["updated"], answer)
        self.assertEqual(update.version_on_disk(self.user), "0.1.0")
        self.assertEqual(run(self.user, "rev-parse", "--abbrev-ref", "HEAD"), "main")

    def test_refuses_changes_not_committed(self):
        write(self.user, "tickets/version.py", 'VERSION = "mine"\n')
        self.assertIn("not committed", self.apply()["error"])
        self.assertEqual(update.version_on_disk(self.user), "mine")

    def test_refuses_commits_not_on_github(self):
        write(self.user, "notes.txt", "mine\n")
        run(self.user, "add", "notes.txt")
        run(self.user, "commit", "--quiet", "-m", "mine")
        self.assertIn("1 commit that is not on GitHub", self.apply()["error"])

    def test_refuses_another_branch(self):
        run(self.user, "checkout", "--quiet", "-b", "trying")
        self.assertIn("on trying, not main", self.apply()["error"])

    def test_untracked_files_do_not_stop_it(self):
        write(self.user, "scratch.txt", "left alone\n")
        self.assertTrue(self.apply()["updated"])
        self.assertTrue(os.path.exists(os.path.join(self.user, "scratch.txt")))

    def test_a_release_that_does_not_exist(self):
        self.assertIn("no release v9.9.9", self.apply("v9.9.9")["error"])

    def test_status_says_what_is_out_and_whether_it_can_be_installed(self):
        found = update.status(repo=self.user, fetch=lambda: {"tag": "v0.2.0", "url": "https://example.com/v0.2.0"})
        self.assertTrue(found["available"])
        self.assertEqual(found["blocked"], [])
        write(self.user, "tickets/version.py", 'VERSION = "0.1.0"\n# mine\n')
        self.assertEqual(update.status(repo=self.user)["blocked"], ["it has changes that are not committed"])


if __name__ == "__main__":
    unittest.main()
