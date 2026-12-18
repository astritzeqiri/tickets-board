"""Take action on a ticket's pull requests: only the ones the board linked on its card, every name settled before
anything is sent, and the ticket's own new changes (labels off, title, estimate, due date, links).

Run from the repository: python3 -m unittest discover tests
"""
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tickets"))
import act  # noqa: E402
import paths  # noqa: E402
import pulls  # noqa: E402

GITHUB_PR = "https://github.com/acme/web/pull/7"
AZURE_PR = "https://dev.azure.com/acme/Shop/_git/shop-api/pullrequest/12"


class Addresses(unittest.TestCase):
    def test_a_github_address_names_its_repository_and_number(self):
        self.assertEqual(pulls.parse(GITHUB_PR), {"host": "github", "owner": "acme", "repo": "web", "number": 7, "url": GITHUB_PR})

    def test_an_azure_address_names_its_organization_project_and_repository(self):
        one = pulls.parse(AZURE_PR)
        self.assertEqual((one["host"], one["org"], one["project"], one["repo"], one["number"]), ("azure", "acme", "Shop", "shop-api", 12))

    def test_any_other_link_is_not_a_pull_request(self):
        self.assertIsNone(pulls.parse("https://linear.app/acme/issue/ABC-1"))
        card = {"links": [{"label": "PR 7", "url": GITHUB_PR}, {"label": "Figma", "url": "https://figma.com/x"}, {"label": "PR 7", "url": GITHUB_PR}]}
        self.assertEqual([one["pr"] for one in pulls.of_ticket(card)], ["PR 7"])


class Choose(unittest.TestCase):
    TWO = pulls.of_ticket({"links": [{"url": GITHUB_PR}, {"url": AZURE_PR}]})

    def test_the_only_pull_request_needs_no_number(self):
        self.assertEqual(pulls.choose(self.TWO[:1], None, "ABC-1")["number"], 7)

    def test_with_two_the_number_is_needed(self):
        with self.assertRaises(pulls.Refused) as caught:
            pulls.choose(self.TWO, None, "ABC-1")
        self.assertEqual(caught.exception.choices, ["PR 7", "PR 12"])
        self.assertEqual(pulls.choose(self.TWO, "PR 12", "ABC-1")["host"], "azure")

    def test_a_pull_request_the_card_does_not_link_is_refused(self):
        with self.assertRaises(pulls.Refused):
            pulls.choose(self.TWO, "99", "ABC-1")

    def test_a_ticket_with_none_is_refused(self):
        with self.assertRaises(pulls.Refused):
            pulls.choose([], None, "ABC-1")


class FakeGitHub(pulls.GitHub):
    """`gh` stood in for: what was run is kept, and nothing leaves the machine."""

    def __init__(self, allowed=("squash",), threads=()):
        self.ran, self.allowed, self.open = [], allowed, list(threads)

    def gh(self, *args):
        self.ran.append(args)
        return "{}"

    def graphql(self, query, **variables):
        self.ran.append(("graphql", query.split("(")[0].split()[-1], variables))
        return {}

    def threads(self, pr):
        return self.open

    def methods(self, pr):
        return list(self.allowed)


class GitHubSteps(unittest.TestCase):
    PR = dict(pulls.parse(GITHUB_PR), pr="PR 7")

    def test_nothing_is_run_while_the_steps_are_settled(self):
        host = FakeGitHub()
        steps = host.steps(self.PR, {"comment": "Ready again", "approve": True, "merge": ""})
        self.assertEqual(host.ran, [])
        self.assertEqual(pulls.run(self.PR, steps), ["PR 7: commented", "PR 7: approved", "PR 7: merged (squash)"])
        self.assertEqual(host.ran[-1], ("pr", "merge", GITHUB_PR, "--squash"))

    def test_a_merge_with_no_way_given_asks_when_there_are_several(self):
        with self.assertRaises(pulls.Refused) as caught:
            FakeGitHub(allowed=("merge", "squash")).steps(self.PR, {"merge": ""})
        self.assertEqual(caught.exception.choices, ["merge", "squash"])

    def test_a_way_the_repository_does_not_allow_is_refused(self):
        with self.assertRaises(pulls.Refused):
            FakeGitHub(allowed=("squash",)).steps(self.PR, {"merge": "rebase"})

    def test_a_reply_goes_to_an_open_thread_only(self):
        host = FakeGitHub(threads=[{"thread": "T1", "by": "dana", "file": "a.py", "text": "Why the timeout?"}])
        with self.assertRaises(pulls.Refused) as caught:
            host.steps(self.PR, {"thread": "T9", "reply": "Fixed"})
        self.assertIn("T1", caught.exception.choices[0])
        steps = host.steps(self.PR, {"thread": "T1", "reply": "Fixed", "resolve": True})
        self.assertEqual(pulls.run(self.PR, steps), ["PR 7: replied in the review thread", "PR 7: resolved the review thread"])

    def test_ready_and_draft(self):
        host = FakeGitHub()
        pulls.run(self.PR, host.steps(self.PR, {"draft": False}))
        pulls.run(self.PR, host.steps(self.PR, {"draft": True}))
        self.assertEqual(host.ran, [("pr", "ready", GITHUB_PR), ("pr", "ready", GITHUB_PR, "--undo")])

    def test_a_refused_step_says_what_was_made_before_it(self):
        def fails():
            raise pulls.Refused("GitHub refused: checks are failing")
        with self.assertRaises(pulls.Refused) as caught:
            pulls.run(self.PR, [("commented", lambda: None), ("merged (squash)", fails)])
        self.assertIn("made before it on PR 7: commented", str(caught.exception))


class FakeAzure(pulls.Azure):
    def __init__(self):
        self.auth, self.sent = {}, []

    def send(self, url, body=None, method=None):
        self.sent.append((method or ("POST" if body is not None else "GET"), url.split("?")[0], body))
        if url.split("?")[0].endswith("/pullrequests/12"):
            return {"lastMergeSourceCommit": {"commitId": "abc123"}}
        return {}


class AzureSteps(unittest.TestCase):
    PR = dict(pulls.parse(AZURE_PR), pr="PR 12")

    def test_a_merge_completes_the_pull_request_at_the_commit_it_was_read_at(self):
        host = FakeAzure()
        pulls.run(self.PR, host.steps(self.PR, {"merge": "squash"}))
        method, url, body = host.sent[-1]
        self.assertEqual((method, body["status"], body["lastMergeSourceCommit"]["commitId"], body["completionOptions"]["mergeStrategy"]),
                         ("PATCH", "completed", "abc123", "squash"))

    def test_a_merge_with_no_way_given_asks(self):
        with self.assertRaises(pulls.Refused):
            FakeAzure().steps(self.PR, {"merge": ""})

    def test_close_abandons_it(self):
        host = FakeAzure()
        self.assertEqual(pulls.run(self.PR, host.steps(self.PR, {"close": True})), ["PR 12: abandoned"])
        self.assertEqual(host.sent[-1][2], {"status": "abandoned"})


class Plan(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.before = paths.HOME
        paths.HOME = self.home
        with open(os.path.join(self.home, "state-acme.json"), "w") as handle:
            json.dump({"tickets": {"ABC-1": {"links": [{"label": "PR 7", "url": GITHUB_PR}]}}}, handle)

    def tearDown(self):
        paths.HOME = self.before
        shutil.rmtree(self.home)

    def test_a_reply_needs_its_thread(self):
        with self.assertRaises(pulls.Refused):
            pulls.plan("acme", "ABC-1", None, {"reply": "Fixed"})

    def test_merge_and_close_together_are_refused(self):
        with self.assertRaises(pulls.Refused):
            pulls.plan("acme", "ABC-1", None, {"merge": "squash", "close": True})

    def test_another_tickets_pull_request_cannot_be_named(self):
        with self.assertRaises(pulls.Refused):
            pulls.plan("acme", "ABC-2", "7", {"comment": "hi"})


class Mcp(act.LinearMcp):
    """Linear's MCP server stood in for."""

    def __init__(self):
        self.sent = []

    def call(self, tool, arguments):
        self.sent.append((tool, arguments))
        if tool == "get_issue":
            return {"id": "ABC-1", "url": "https://linear.app/acme/issue/ABC-1", "team": "Acme", "labels": ["Bug", "Frontend"]}
        return {}


class TicketChanges(unittest.TestCase):
    def test_title_estimate_due_label_off_and_links_go_in_one_save(self):
        linear = Mcp()
        answer = linear.do("ABC-1", remove_label="front", title="Checkout keeps the cart", estimate="3", due="2026-12-24",
                           relate="ABC-2", blocked_by="ABC-3")
        saved = dict(linear.sent)["save_issue"]
        self.assertEqual(saved, {"id": "ABC-1", "removeLabels": ["Frontend"], "title": "Checkout keeps the cart", "estimate": 3,
                                 "dueDate": "2026-12-24", "relatedTo": ["ABC-2"], "blockedBy": ["ABC-3"]})
        self.assertIn("label − Frontend", answer["done"])

    def test_none_clears_an_estimate_and_a_due_date(self):
        linear = Mcp()
        linear.do("ABC-1", estimate="none", due="none")
        saved = dict(linear.sent)["save_issue"]
        self.assertEqual((saved["estimate"], saved["dueDate"]), (None, None))

    def test_a_label_the_ticket_does_not_have_cannot_be_removed(self):
        with self.assertRaises(act.Refused):
            Mcp().do("ABC-1", remove_label="Backend")


if __name__ == "__main__":
    unittest.main()
