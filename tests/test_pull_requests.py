"""How the check reads an open pull request: a question on the ticket that a push answered, and its builds.

Run from the repository: python3 -m unittest discover tests
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tickets"))
import watch  # noqa: E402

ME = "Sam Park"
ASKED_AT = "2026-01-05T13:33:00Z"


def ticket(comments):
    return {"id": "ABC-1", "title": "Scoped tokens", "url": "u", "priority": 2, "state_name": "In Review", "state_type": "started",
            "created": "2026-01-05T09:00:00Z", "updated": "2026-01-05T15:00:00Z", "comments": comments, "blocked_by": [], "blocks": [],
            "children": [], "mine": True, "owner": ME, "parent": None, "cycle": False, "known": True}


def pull_request(checks=None, votes=("approved",)):
    return {"host": "azure", "id": 7, "repo": "api", "title": "ABC-1", "branch": "abc-1", "url": "https://dev.azure.com/acme/p/_git/api/pullrequest/7",
            "open": True, "draft": False, "conflicts": False, "checks": checks, "build_url": "https://dev.azure.com/acme/p/_build/results?buildId=1" if checks else None,
            "open_threads": 0, "threads": [], "created": "2026-01-05T10:00:00Z", "closed": None,
            "reviewers": [{"name": "Dana Lee", "vote": vote} for vote in votes]}


def row(at, by=ME, pushed=True):
    return {"stage": "review", "repo": "api", "branch": "abc-1", "pushed": pushed, "last_commit": "2026-01-05 one",
            "last_commit_at": at, "last_commit_by": by}


QUESTION = {"text": "@sam.park thanks, I added four commits, could you check please?", "me": False, "by": "Dana Lee", "at": ASKED_AT}


def judged(rows, pr):
    return watch.judge(ticket([QUESTION]), rows, [pr], True, None, ME, {"sam.park": ME, "dana.lee": "Dana Lee"})[0]


class AnsweredByAPush(unittest.TestCase):
    def test_a_question_with_no_push_after_it_waits_for_an_answer(self):
        self.assertEqual(judged([row("2026-01-05T13:00:00Z")], pull_request())["reason"], "answer")

    def test_your_push_after_the_question_answers_it(self):
        got = judged([row("2026-01-05T14:57:00Z")], pull_request())
        self.assertEqual(got["reason"], "merge")
        self.assertIn("Dana Lee approved PR 7", got["last"])

    def test_their_own_push_after_the_question_answers_nothing(self):
        self.assertEqual(judged([row("2026-01-05T14:57:00Z", by="Dana Lee")], pull_request())["reason"], "answer")

    def test_a_commit_not_pushed_answers_nothing(self):
        self.assertEqual(judged([row("2026-01-05T14:57:00Z", pushed=False)], pull_request())["reason"], "push")


class Builds(unittest.TestCase):
    def test_an_approved_pull_request_with_its_build_running_says_so(self):
        got = judged([row("2026-01-05T14:57:00Z")], pull_request("running"))
        self.assertEqual((got["reason"], got["next"]), ("merge", "Merge it once the build passes"))
        self.assertEqual(got["links"][0]["build"], "running")

    def test_a_failing_build_comes_first(self):
        self.assertEqual(judged([row("2026-01-05T14:57:00Z")], pull_request("failing"))["reason"], "checks")

    def build(self, status, result=None, pipeline=1):
        return {"status": status, "result": result, "definition": {"id": pipeline}, "_links": {"web": {"href": "b%s" % pipeline}}}

    def test_the_newest_build_of_each_pipeline_decides(self):
        # Newest first: a pass after a failure is a pass.
        self.assertEqual(watch.build_state([self.build(2, 2), self.build(2, 8)]), ("passing", "b1"))
        self.assertEqual(watch.build_state([self.build("inProgress"), self.build("completed", "succeeded", 2)]), ("running", "b1"))
        self.assertEqual(watch.build_state([self.build(2, 2), self.build(2, 8, 2)]), ("failing", "b2"))
        self.assertEqual(watch.build_state([]), (None, None))


if __name__ == "__main__":
    unittest.main()
