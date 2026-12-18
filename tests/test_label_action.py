"""Adding a stage label from a mismatch: the label that already says the stage is picked, and none is made.

Run from the repository: python3 -m unittest discover tests
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tickets"))
import act  # noqa: E402
import watch  # noqa: E402

LABELS = ["Bug", "Merged", "In Staging", "Frontend"]


class LabelFor(unittest.TestCase):
    def test_a_stage_picks_the_label_that_says_it(self):
        self.assertEqual(act.label_for("staging", LABELS), "In Staging")
        self.assertEqual(act.label_for("merged", LABELS), "Merged")

    def test_a_stage_with_no_label_changes_nothing(self):
        with self.assertRaises(act.Refused) as caught:
            act.label_for("production", LABELS)
        self.assertIn("Done", str(caught.exception))

    def test_two_labels_for_one_stage_are_listed_not_guessed(self):
        with self.assertRaises(act.Refused) as caught:
            act.label_for("staging", ["On Staging", "In Staging"])
        self.assertEqual(caught.exception.choices, ["In Staging", "On Staging"])

    def test_any_other_word_is_a_labels_name(self):
        self.assertEqual(act.label_for("front", LABELS), "Frontend")


class Mcp(act.LinearMcp):
    """Take action through Linear's MCP server, with a stand-in server."""

    def __init__(self, labels_on_ticket):
        self.sent = []
        self.on_ticket = labels_on_ticket

    def call(self, tool, arguments):
        self.sent.append((tool, arguments))
        if tool == "get_issue":
            return {"id": "ABC-1", "url": "https://linear.app/acme/issue/ABC-1", "team": "Acme", "labels": self.on_ticket}
        if tool == "list_issue_labels":
            return {"labels": [{"name": name} for name in LABELS] + [{"name": "Stage", "isGroup": True}]}
        return {}


class AddLabel(unittest.TestCase):
    def test_the_label_is_added_and_none_removed(self):
        linear = Mcp(["Merged"])
        answer = linear.do("ABC-1", label="staging")
        self.assertEqual(answer["done"], ["label + In Staging"])
        self.assertIn(("save_issue", {"id": "ABC-1", "addLabels": ["In Staging"]}), linear.sent)

    def test_a_label_already_there_sends_nothing(self):
        linear = Mcp(["In Staging"])
        self.assertEqual(linear.do("ABC-1", label="staging")["done"], ["label In Staging was already there"])
        self.assertNotIn("save_issue", [tool for tool, _ in linear.sent])


class TheMismatchCarriesTheStage(unittest.TestCase):
    def check(self, labels, stage):
        issue = {"id": "ABC-1", "title": "T", "url": None, "priority": None, "created": None, "updated": "2026-01-05T10:00:00Z",
                 "state_name": "In Review", "state_type": "started", "parent": None, "cycle": False, "mine": True, "owner": None,
                 "comments": [], "blocked_by": [], "blocks": [], "labels": labels}
        rows = {"ABC-1": [{"repo": "acme-api", "branch": "abc-1", "stage": stage}]}
        return watch.cross_check({"ABC-1": issue}, rows, {}, {}, [])

    def test_no_label_asks_for_the_stage_git_shows(self):
        self.assertEqual(self.check([], "merged")[0]["label"], "merged")

    def test_a_label_behind_git_asks_for_the_one_git_shows(self):
        self.assertEqual(self.check(["Merged"], "staging")[0]["label"], "staging")


if __name__ == "__main__":
    unittest.main()
