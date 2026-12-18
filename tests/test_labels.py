"""Labels on a Linear ticket: read from either way of reading Linear, and a stage label counts as Linear agreeing with git.

Run from the repository: python3 -m unittest discover tests
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tickets"))
import watch  # noqa: E402


def issue(labels=(), state=("In Review", "started")):
    return {"id": "ABC-1", "title": "Ticket ABC-1", "url": "https://linear.app/acme/issue/ABC-1", "priority": None,
            "created": "2026-01-01T10:00:00Z", "updated": "2026-01-05T10:00:00Z", "state_name": state[0], "state_type": state[1],
            "parent": None, "cycle": False, "mine": True, "owner": "Sam Park", "comments": [], "blocked_by": [], "blocks": [],
            "labels": list(labels)}


def mismatches(labels, stage="staging"):
    rows = {"ABC-1": [{"repo": "acme-api", "branch": "abc-1-thing", "stage": stage}]}
    found = watch.cross_check({"ABC-1": issue(labels)}, rows, {}, {}, [])
    return {one["key"].split(":", 1)[1]: one["text"] for one in found}


class LabelsAreRead(unittest.TestCase):
    def test_names_come_from_linear_nodes_and_from_the_mcp_servers_names(self):
        self.assertEqual(watch.label_names([{"name": "Merged"}, {"name": "Bug"}]), ["Merged", "Bug"])
        self.assertEqual(watch.label_names(["On Staging", " Bug ", "Bug", ""]), ["On Staging", "Bug"])
        self.assertEqual(watch.label_names(None), [])

    def test_a_ticket_read_with_a_key_keeps_its_labels(self):
        node = {"identifier": "ABC-1", "title": "Thing", "labels": {"nodes": [{"name": "Merged"}]}}
        self.assertEqual(watch.linear_issue(node)["labels"], ["Merged"])

    def test_a_ticket_read_through_the_mcp_server_keeps_its_labels(self):
        self.assertEqual(watch.mcp_issue({"id": "ABC-1", "labels": ["Done"]})["labels"], ["Done"])


class StageLabels(unittest.TestCase):
    def test_merged_on_staging_and_done_name_a_stage(self):
        self.assertEqual(watch.label_stage(["Merged"]), "merged")
        self.assertEqual(watch.label_stage(["On Staging"]), "staging")
        self.assertEqual(watch.label_stage(["on-staging"]), "staging")
        self.assertEqual(watch.label_stage(["Done"]), "production")
        self.assertIsNone(watch.label_stage(["Bug", "Frontend"]))

    def test_the_furthest_stage_wins(self):
        self.assertEqual(watch.label_stage(["Merged", "On Staging"]), "staging")


class CrossCheck(unittest.TestCase):
    def test_with_no_stage_label_the_status_is_still_a_mismatch(self):
        self.assertIn("merged-not-done", mismatches(["Bug"]))

    def test_a_label_that_matches_git_is_no_mismatch(self):
        self.assertEqual(mismatches(["On Staging"]), {})
        self.assertEqual(mismatches(["Merged"], stage="merged"), {})
        self.assertEqual(mismatches(["Done"], stage="production"), {})

    def test_a_label_behind_git_is_its_own_mismatch(self):
        found = mismatches(["Merged"], stage="staging")
        self.assertNotIn("merged-not-done", found)
        self.assertEqual(found["label-stage"], "The work is on staging in acme-api, but its label in Linear says Merged.")

    def test_production_has_no_label_to_add(self):
        rows = {"ABC-1": [{"repo": "acme-api", "branch": "abc-1-thing", "stage": "production"}]}
        for labels in (["Bug"], ["On Staging"]):
            found = watch.cross_check({"ABC-1": issue(labels)}, rows, {}, {}, [])
            self.assertTrue(found)
            self.assertTrue(all("label" not in one for one in found), found)

    def test_staging_still_offers_its_label(self):
        rows = {"ABC-1": [{"repo": "acme-api", "branch": "abc-1-thing", "stage": "staging"}]}
        found = watch.cross_check({"ABC-1": issue(["Merged"])}, rows, {}, {}, [])
        self.assertEqual([one.get("label") for one in found], ["staging"])


if __name__ == "__main__":
    unittest.main()
