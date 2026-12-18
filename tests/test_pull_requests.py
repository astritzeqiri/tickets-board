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


def mine(text, at):
    return {"text": text, "me": True, "by": ME, "at": at}


def asked(comments, votes=("none",), reviewer="Dana Lee"):
    pr = pull_request(votes=votes)
    for one in pr["reviewers"]:
        one["name"] = reviewer
    people = {"sam.park": ME, "dana.lee": "Dana Lee", "kim.roe": "Kim Roe"}
    return watch.judge(ticket(comments), [row("2026-01-05T09:30:00Z")], [pr], True, None, ME, people)[0]


class AskedWhileInReview(unittest.TestCase):
    def test_a_question_to_someone_else_is_the_wait(self):
        got = asked([mine("@kim.roe does that work for the app?", "2026-01-05T11:00:00Z")])
        self.assertEqual((got["reason"], got["waiting_on"]), ("reply", "Kim Roe"))

    def test_a_question_mark_in_an_address_asks_nothing(self):
        got = asked([mine("@kim.roe thanks, going with it. Hidden ones come from `GET /api/posts/hidden?page=&limit=`. Same shape.",
                          "2026-01-05T11:00:00Z")])
        self.assertEqual((got["reason"], got["waiting_on"]), ("review", "Dana Lee"))
        self.assertEqual(got["last"], "PR 7 is waiting for a review")

    def test_asking_the_reviewer_is_waiting_for_the_review(self):
        got = asked([mine("@dana.lee is that OK on the API side?", "2026-01-05T11:00:00Z")], reviewer="Dana Lee - Acme")
        self.assertEqual((got["reason"], got["waiting_on"]), ("review", "Dana Lee - Acme"))
        self.assertEqual(got["last"], "PR 7 is waiting for a review; you asked Dana Lee on the ticket: “is that OK on the API side?”")

    def test_asking_the_reviewer_and_someone_else_waits_for_the_reply(self):
        got = asked([mine("@dana.lee @kim.roe is that OK for you both?", "2026-01-05T11:00:00Z")])
        self.assertEqual(got["reason"], "reply")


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


class GitHubChecks(unittest.TestCase):
    URL = "https://github.com/acme/app/pull/7"

    def run_check(self, status, conclusion=None, name="tests"):
        return {"__typename": "CheckRun", "name": name, "status": status, "conclusion": conclusion, "detailsUrl": "https://ci/" + name}

    def test_every_check_passed_is_a_pass_that_links_to_the_checks_tab(self):
        checks = [self.run_check("COMPLETED", "SUCCESS"), self.run_check("COMPLETED", "SKIPPED", "deploy"),
                  {"__typename": "StatusContext", "context": "lint", "state": "SUCCESS", "targetUrl": "https://ci/lint"}]
        self.assertEqual(watch.github_build_state(checks, self.URL), ("passing", self.URL + "/checks"))

    def test_a_check_still_going_is_running(self):
        checks = [self.run_check("COMPLETED", "SUCCESS"), self.run_check("IN_PROGRESS", None, "e2e")]
        self.assertEqual(watch.github_build_state(checks, self.URL), ("running", self.URL + "/checks"))
        status = [{"__typename": "StatusContext", "context": "ci", "state": "PENDING"}]
        self.assertEqual(watch.github_build_state(status, self.URL)[0], "running")

    def test_a_failed_check_comes_first_and_links_to_itself(self):
        checks = [self.run_check("IN_PROGRESS"), self.run_check("COMPLETED", "FAILURE", "e2e")]
        self.assertEqual(watch.github_build_state(checks, self.URL), ("failing", "https://ci/e2e"))

    def test_a_cancelled_check_does_not_fail_the_build(self):
        checks = [self.run_check("COMPLETED", "CANCELLED"), self.run_check("COMPLETED", "SUCCESS", "e2e")]
        self.assertEqual(watch.github_build_state(checks, self.URL)[0], "passing")

    def test_no_checks_says_nothing(self):
        self.assertEqual(watch.github_build_state([], self.URL), (None, None))


if __name__ == "__main__":
    unittest.main()



class OpenThreads(unittest.TestCase):
    """Azure keeps a review thread active until someone resolves it: one the author answered last waits on the reviewer."""
    AUTHOR = {"id": "A1", "uniqueName": "sam.park@acme.test", "displayName": "Sam Park"}
    REVIEWER = {"id": "B2", "uniqueName": "dana.lee@acme.test", "displayName": "Dana Lee"}

    def thread(self, *authors, status="active"):
        return {"status": status, "comments": [{"author": who, "content": "words", "commentType": "text",
                                                "publishedDate": "2026-01-05T1%d:00:00Z" % at} for at, who in enumerate(authors)]}

    def test_reviewers_last_word_waits_on_the_author(self):
        found = watch.open_threads([self.thread(self.REVIEWER)], self.AUTHOR)
        self.assertEqual(found[0]["by"], "Dana Lee")
        self.assertNotIn("answered", found[0])

    def test_the_authors_reply_keeps_it_listed_as_answered_by_the_reviewer(self):
        found = watch.open_threads([self.thread(self.REVIEWER, self.AUTHOR)], self.AUTHOR)
        self.assertEqual((found[0]["by"], found[0]["answered"], found[0]["at"]), ("Dana Lee", True, "2026-01-05T11:00:00Z"))

    def test_matched_by_sign_in_name_when_there_is_no_id(self):
        replied = {"uniqueName": "Sam.Park@acme.test", "displayName": "Sam Park"}
        found = watch.open_threads([self.thread(self.REVIEWER, replied)], {"uniqueName": "sam.park@acme.test"})
        self.assertTrue(found[0].get("answered"))

    def test_a_reviewer_writing_after_the_reply_opens_it_again(self):
        found = watch.open_threads([self.thread(self.REVIEWER, self.AUTHOR, self.REVIEWER)], self.AUTHOR)
        self.assertNotIn("answered", found[0])

    def test_without_an_author_no_thread_is_answered(self):
        self.assertNotIn("answered", watch.open_threads([self.thread(self.REVIEWER, self.AUTHOR)])[0])

    def test_resolved_threads_never_count(self):
        self.assertEqual(watch.open_threads([self.thread(self.REVIEWER, status="fixed")], self.AUTHOR), [])


class RepliedComments(unittest.TestCase):
    """A review comment you answered, still unresolved, waits on its reviewer: the card says so and asks you nothing."""

    def card(self, threads, open_count):
        pr = dict(pull_request(votes=("none",)), open_threads=open_count, threads=threads)
        return watch.judge(ticket([]), [row("2026-01-05T09:00:00Z")], [pr], True, None, ME, {})[0]

    def test_answered_comment_waits_on_the_reviewer(self):
        card = self.card([{"by": "Dana Lee", "file": None, "text": "thanks", "answered": True, "at": "2026-01-05T11:00:00Z"}], 0)
        self.assertEqual((card["move"], card["reason"], card["waiting_on"]), ("theirs", "replied", "Dana Lee"))
        self.assertEqual(card["last"], "You replied to Dana Lee on PR 7; the comment is still unresolved")
        self.assertIn("Wait for Dana Lee to resolve it", card["next"])

    def test_an_unanswered_comment_still_comes_first(self):
        card = self.card([{"by": "Dana Lee", "file": None, "text": "why?"},
                          {"by": "Dana Lee", "file": None, "text": "thanks", "answered": True}], 1)
        self.assertEqual((card["move"], card["reason"]), ("mine", "feedback"))
        self.assertEqual(card["last"], "PR 7 has 1 unresolved comment")


def blocked(votes=("none",), threads=(), done=False):
    issue = ticket([])
    issue["blocked_by"] = [{"id": "ABC-9", "done": done}]
    pr = pull_request(votes=votes)
    pr["threads"] = list(threads)
    return watch.judge(issue, [row("2026-01-05T09:30:00Z")], [pr], True, None, ME, {"sam.park": ME})[0]


class BlockedWhileInReview(unittest.TestCase):
    """A ticket blocked by another open ticket waits on that ticket and on the review together."""

    def test_it_waits_on_the_blocker_and_the_review(self):
        got = blocked()
        self.assertEqual((got["move"], got["reason"], got["waiting_on"]), ("theirs", "blocked", "ABC-9 and a review of PR 7"))
        self.assertEqual(got["last"], "Blocked by ABC-9; PR 7 is waiting for a review")

    def test_the_blocker_outranks_a_reply_still_unresolved(self):
        got = blocked(threads=[{"by": "Dana Lee", "answered": True, "at": "2026-01-05T11:00:00Z"}])
        self.assertEqual((got["reason"], got["waiting_on"]), ("blocked", "ABC-9 and a review of PR 7"))
        self.assertIn("you replied to Dana Lee and the comment is still unresolved", got["last"])

    def test_approved_it_waits_on_the_blocker_alone(self):
        got = blocked(votes=("approved",))
        self.assertEqual((got["reason"], got["waiting_on"]), ("blocked", "ABC-9"))
        self.assertEqual(got["next"], "Wait for ABC-9, then merge PR 7")

    def test_a_closed_blocker_blocks_nothing(self):
        self.assertEqual(blocked(votes=("approved",), done=True)["reason"], "merge")
