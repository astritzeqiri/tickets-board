"""The git read keeps a repository's rows while nothing in it moved, and reads it again when something did.

Run from the repository: python3 -m unittest discover tests
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tickets"))
import gather  # noqa: E402
import stage  # noqa: E402


@unittest.skipUnless(shutil.which("git"), "git is not installed")
class KeptRows(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.repo = os.path.join(self.folder, "api")
        os.makedirs(self.repo)
        self.git("init", "--quiet", "--initial-branch=main")
        self.commit("Start")
        self.git("checkout", "--quiet", "-b", "feature/ABC-1-flags")
        self.commit("ABC-1 Return the flags")
        self.kept_facts, self.read = gather.facts, []
        gather.facts = lambda repo, ticket, main, members=None: self.read.append(ticket) or self.kept_facts(repo, ticket, main, members)
        self.kept = {}

    def tearDown(self):
        gather.facts = self.kept_facts
        stage.CACHE = None
        shutil.rmtree(self.folder)

    def git(self, *args):
        subprocess.run(["git", "-C", self.repo, "-c", "user.name=Sam Park", "-c", "user.email=sam@example.com", "-c", "commit.gpgsign=false", *args],
                       check=True, capture_output=True)

    def commit(self, subject):
        with open(os.path.join(self.repo, "notes.txt"), "a") as handle:
            handle.write(subject + "\n")
        self.git("add", "notes.txt")
        self.git("commit", "--quiet", "-m", subject)

    def rows(self, tickets=("ABC-1",)):
        """One run, as gather.py makes it: git's answers are kept for the run only, the rows from run to run."""
        stage.CACHE = {}
        rows, keep = gather.read_repo(self.repo, [self.repo], list(tickets), self.kept)
        self.kept = {self.repo: keep}
        return rows

    def test_a_repository_where_nothing_moved_is_not_read_again(self):
        first = self.rows()
        self.assertEqual(first["ABC-1"]["stage"], "building")
        self.assertEqual(first["ABC-1"]["branch"], "feature/ABC-1-flags")
        self.assertEqual(self.rows(), first)
        self.assertEqual(self.read, ["ABC-1"])

    def test_a_commit_reads_it_again(self):
        self.rows()
        self.commit("ABC-1 Add the grant")
        self.assertIn("Add the grant", self.rows()["ABC-1"]["last_commit"])
        self.assertEqual(self.read, ["ABC-1", "ABC-1"])

    def test_an_uncommitted_file_reads_it_again(self):
        self.assertEqual(self.rows()["ABC-1"]["uncommitted_files"], 0)
        with open(os.path.join(self.repo, "notes.txt"), "a") as handle:
            handle.write("not committed\n")
        self.assertEqual(self.rows()["ABC-1"]["uncommitted_files"], 1)

    def test_a_plan_written_reads_it_again(self):
        self.assertNotIn("plan_file", self.rows()["ABC-1"])
        plans = os.path.join(self.repo, ".ai-assisted-engineering", "plans", "active")
        os.makedirs(plans)
        with open(os.path.join(plans, "ABC-1-flags.md"), "w") as handle:
            handle.write("# Plan\n")
        self.assertIn("plan_file", self.rows()["ABC-1"])

    def test_a_ticket_not_asked_about_before_is_the_only_one_read(self):
        self.rows()
        rows = self.rows(("ABC-1", "ABC-2"))
        self.assertIsNone(rows["ABC-2"])
        self.assertEqual(self.read, ["ABC-1", "ABC-2"])
        self.rows(("ABC-1", "ABC-2"))
        self.assertEqual(self.read, ["ABC-1", "ABC-2"])       # that it has nothing here is kept too

    def test_rows_are_read_again_after_an_hour(self):
        self.rows()
        kept_time = gather.time.time
        gather.time.time = lambda: kept_time() + gather.KEPT_FOR
        try:
            self.rows()
        finally:
            gather.time.time = kept_time
        self.assertEqual(self.read, ["ABC-1", "ABC-1"])


if __name__ == "__main__":
    unittest.main()
