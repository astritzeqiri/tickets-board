"""A whole run built from the facts: what counts as news, whose words stay, and which mismatches are listed.

Run from the repository: python3 -m unittest discover tests
"""
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tickets"))
import watch  # noqa: E402

ME = "Sam Park"
PROJECT = {"name": "acme", "root": "/work/acme"}


def ticket(ticket_id="ABC-1", **more):
    one = {"id": ticket_id, "title": "Return the flags", "url": "u", "priority": "High", "state_name": "In Progress", "state_type": "started",
           "created": "2026-01-05T09:00:00Z", "updated": "2026-01-05T11:00:00Z", "comments": [], "blocked_by": [], "blocks": [],
           "mine": True, "owner": ME, "parent": None, "cycle": False}
    one.update(more)
    return one


def pull_request(ticket_id="ABC-1", votes=("none",), **more):
    one = {"host": "azure", "id": 7, "repo": "api", "title": ticket_id, "branch": ticket_id.lower() + "-flags", "url": "https://dev.azure.com/acme/p/_git/api/pullrequest/7",
           "open": True, "draft": False, "conflicts": False, "checks": None, "build_url": None, "open_threads": 0, "threads": [],
           "created": "2026-01-05T10:00:00Z", "closed": None, "reviewers": [{"name": "Dana Lee", "vote": vote} for vote in votes]}
    one.update(more)
    return one


def row(ticket_id="ABC-1", **more):
    one = {"ticket": ticket_id, "repo": "api", "stage": "review", "branch": ticket_id.lower() + "-flags", "pushed": True,
           "last_commit": "2026-01-05 one", "last_commit_at": "2026-01-05T09:30:00Z", "last_commit_by": ME}
    one.update(more)
    return one


class ARun(unittest.TestCase):
    def setUp(self):
        self.kept = watch.git_stage.TICKET_RE
        watch.git_stage.TICKET_RE = re.compile(r"\b(ABC)-(\d+)\b", re.IGNORECASE)

    def tearDown(self):
        watch.git_stage.TICKET_RE = self.kept

    def build(self, old, issues=None, rows=None, prs=None, recheck=None):
        issues = issues if issues is not None else {"ABC-1": ticket()}
        facts = {"issues": issues, "me": ME, "git": {"tickets": [row()] if rows is None else rows},
                 "prs": [pull_request()] if prs is None else prs, "prs_known": True, "talk": {}}
        run, changed = watch.build(PROJECT, facts, [], old, {}, recheck=recheck)
        return dict(run, at="2026-01-06T08:00:00Z", decisions={}), changed


class WhatIsNews(ARun):
    def test_a_first_run_has_no_news(self):
        run, changed = self.build({})
        self.assertEqual(changed, [])
        self.assertEqual((run["tickets"]["ABC-1"]["move"], run["tickets"]["ABC-1"]["reason"]), ("theirs", "review"))

    def test_the_same_facts_are_not_news_and_keep_since_when_it_changed(self):
        first, _ = self.build({})
        first["tickets"]["ABC-1"]["changed_at"] = "2026-01-05T12:00:00Z"
        second, changed = self.build(first)
        self.assertEqual(changed, [])
        self.assertEqual(second["tickets"]["ABC-1"]["changed_at"], "2026-01-05T12:00:00Z")

    def test_a_vote_is_news(self):
        first, _ = self.build({})
        second, changed = self.build(first, prs=[pull_request(votes=("approved",))])
        self.assertEqual(changed, ["ABC-1"])
        self.assertEqual(second["tickets"]["ABC-1"]["reason"], "merge")
        self.assertTrue(second["tickets"]["ABC-1"]["changed_at"])

    def test_a_ticket_that_appears_is_news(self):
        first, _ = self.build({})
        second, changed = self.build(first, issues={"ABC-1": ticket(), "ABC-2": ticket("ABC-2")})
        self.assertEqual(changed, ["ABC-2"])

    def test_a_card_saved_with_no_prints_is_written_again_without_being_news(self):
        first, _ = self.build({})
        first["tickets"]["ABC-1"].pop("facts")
        first["tickets"]["ABC-1"]["last"] = "Words from long ago"
        second, changed = self.build(first)
        self.assertEqual(changed, [])
        self.assertEqual(second["tickets"]["ABC-1"]["last"], "PR 7 is waiting for a review")

    def test_a_source_that_could_not_be_read_is_not_a_change(self):
        first, _ = self.build({})
        first["tickets"]["ABC-1"]["facts"]["prs"] = None
        self.assertEqual(self.build(first)[1], [])


class AnAgentsWords(ARun):
    def worded(self):
        """A run where an agent worded the ticket: its words, with what the rules said beside them."""
        run, _ = self.build({})
        one = run["tickets"]["ABC-1"]
        one["rule"] = {key: one[key] for key in watch.COMPARED if one.get(key)}
        one["last"] = "Dana has had PR 7 for a week and has not looked yet"
        return run

    def test_they_stay_while_nothing_changes(self):
        run, changed = self.build(self.worded())
        self.assertEqual(run["tickets"]["ABC-1"]["last"], "Dana has had PR 7 for a week and has not looked yet")
        self.assertEqual(changed, [])

    def test_they_go_when_the_ticket_changes(self):
        run, changed = self.build(self.worded(), prs=[pull_request(votes=("approved",))])
        self.assertEqual(run["tickets"]["ABC-1"]["last"], "Dana Lee approved PR 7")
        self.assertNotIn("rule", run["tickets"]["ABC-1"])
        self.assertEqual(changed, ["ABC-1"])

    def test_checking_again_by_rule_replaces_them_without_news(self):
        run, changed = self.build(self.worded(), recheck="ABC-1")
        self.assertEqual(run["tickets"]["ABC-1"]["last"], "PR 7 is waiting for a review")
        self.assertEqual(changed, [])

    def test_they_go_when_the_rules_now_answer_differently(self):
        old = self.worded()
        old["tickets"]["ABC-1"]["rule"]["reason"] = "reply"
        self.assertNotIn("rule", self.build(old)[0]["tickets"]["ABC-1"])

    def test_the_agent_is_asked_about_one_ticket_and_only_told_of_the_rest(self):
        issues = {"ABC-1": ticket(), "ABC-2": ticket("ABC-2")}
        facts = {"issues": issues, "me": ME, "git": {"tickets": [row()]}, "prs": [pull_request()], "prs_known": True, "talk": {}}
        detail = {}
        run, _ = watch.build(PROJECT, facts, [], {}, detail)
        prompt, asked = watch.agent_brief(PROJECT, {}, facts, run, detail, "ABC-1")
        self.assertEqual(asked, 1)
        told, others = prompt.split("other tickets, judged by rule")
        self.assertIn('"id":"ABC-1"', told)
        self.assertIn('"id":"ABC-2"', others)
        self.assertEqual(watch.agent_brief(PROJECT, {}, facts, run, detail)[1], 2)


class AnAnswerTheMergeSettled(ARun):
    """The agent may say a ticket waits for the person's answer. Not when its pull request merged after
    everything anyone asked: the rules' card stands then."""
    ASKS = {"at": "2026-01-05T12:00:00Z", "me": False, "by": "Dana Lee", "text": "@sam.park I added four commits, could you check them?"}
    AGENT = {"tickets": {"ABC-1": {"stage": "staging", "move": "mine", "reason": "answer",
                                   "last": "Dana Lee asked you to check her four commits", "next": "Check the commits and answer Dana"}},
             "focus": [{"ticket": "ABC-1", "text": "Answer Dana about her commits", "why": "She asked you directly"}]}

    def merged(self, comments, slack=()):
        facts = {"issues": {"ABC-1": ticket(comments=comments)}, "me": ME, "git": {"tickets": [row(stage="staging", deploy_tag="stg-1")]},
                 "prs": [pull_request(open=False, closed="2026-01-06T10:00:00Z", votes=("approved",))], "prs_known": True,
                 "talk": {"slack": {"ABC-1": list(slack)}} if slack else {}}
        detail = {}
        run, _ = watch.build(PROJECT, facts, [], {}, detail)
        self.assertEqual(run["tickets"]["ABC-1"]["reason"], "release")
        return watch.agent_merge({}, run, detail, self.AGENT)[0]

    def test_a_question_from_before_the_merge_is_not_yours_to_answer(self):
        saved = self.merged([self.ASKS])
        card = saved["tickets"]["ABC-1"]
        self.assertEqual((card["stage"], card["move"], card["reason"]), ("staging", "mine", "release"))
        self.assertEqual((card["last"], card["next"]), ("The work is on staging (stg-1)", "Follow it to production, then close the ticket"))
        self.assertEqual(saved["focus"][0]["text"], "Follow it to production, then close the ticket")

    def test_a_question_after_the_merge_is(self):
        card = self.merged([dict(self.ASKS, at="2026-01-06T11:00:00Z")])["tickets"]["ABC-1"]
        self.assertEqual((card["reason"], card["next"]), ("answer", "Check the commits and answer Dana"))

    def test_so_is_one_asked_in_slack_after_it(self):
        slack = [{"at": "2026-01-06T12:00:00Z", "by": "Dana Lee", "where": "a DM with Dana Lee", "text": "did you look at ABC-1?"}]
        self.assertEqual(self.merged([self.ASKS], slack)["tickets"]["ABC-1"]["reason"], "answer")

    def test_your_own_slack_message_after_it_is_not_a_question(self):
        slack = [{"at": "2026-01-06T12:00:00Z", "by": "you", "where": "#team", "text": "ABC-1 is on staging"}]
        self.assertEqual(self.merged([self.ASKS], slack)["tickets"]["ABC-1"]["reason"], "release")

    def test_the_agent_is_told_when_it_merged_to_the_minute(self):
        one = {"issue": ticket(comments=[self.ASKS]), "rows": [], "judged": {}, "unchanged": True,
               "prs": [pull_request(open=False, closed="2026-01-06T10:00:00Z")]}
        self.assertEqual(watch.told("ABC-1", one, None)["prs"][0]["closed"], "2026-01-06T10:00")


class Mismatches(ARun):
    def keys(self, **more):
        run, _ = self.build({}, **more)
        return sorted(one["key"].split(":")[1] for one in run["mismatches"]), run["tickets"]["ABC-1"]

    def test_what_the_card_says_is_not_said_again(self):
        keys, card = self.keys(prs=[pull_request(checks="failing", votes=("approved",))])
        self.assertEqual((card["reason"], keys), ("checks", []))

    def test_what_the_card_does_not_say_is_still_listed(self):
        # The card names the failing checks; the conflict and the missing reviewer are only here.
        keys, card = self.keys(prs=[pull_request(checks="failing", conflicts=True, votes=())])
        self.assertEqual((card["reason"], keys), ("checks", ["conflicts", "no-reviewer"]))

    def test_unresolved_comments_come_first_so_the_rest_is_listed(self):
        keys, card = self.keys(prs=[pull_request(open_threads=2, checks="failing")])
        self.assertEqual((card["reason"], keys), ("feedback", ["checks-failing"]))

    def test_a_review_that_waits_too_long_is_the_cards_next_step(self):
        keys, card = self.keys()
        self.assertEqual((card["next"], keys), ("Nudge Dana Lee for a review", []))

    def test_but_it_is_listed_when_the_card_waits_for_something_else(self):
        keys, card = self.keys(issues={"ABC-1": ticket(blocked_by=[{"id": "ABC-9", "done": False}])})
        self.assertEqual((card["reason"], keys), ("blocked", ["stale-pr"]))

    def test_commits_not_pushed_are_on_the_card_and_other_repositories_are_listed(self):
        keys, card = self.keys(rows=[row(pushed=False), row(repo="web", pushed=False)], prs=[pull_request(votes=("approved",))])
        self.assertEqual(card["reason"], "push")
        self.assertEqual(keys, ["unpushed"])


if __name__ == "__main__":
    unittest.main()
