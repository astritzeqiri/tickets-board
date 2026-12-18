"""How a tool's refusal reads on the board: a JSON error body is said as its message and status, not as JSON.

Run from the repository: python3 -m unittest discover tests
"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tickets"))
import mcp  # noqa: E402


def refusal(text):
    with unittest.TestCase().assertRaises(mcp.Failed) as refused:
        mcp.unwrap({"isError": True, "content": [{"type": "text", "text": text}]})
    return str(refused.exception)


class Refusals(unittest.TestCase):
    def test_a_json_error_body_is_said_as_its_message_and_status(self):
        body = {"error": "upstream_unavailable", "message": "Acme is temporarily unavailable. Please try again.",
                "status": 502, "requestId": "abc123"}
        self.assertEqual(refusal(json.dumps(body)),
                         "the server refused: Acme is temporarily unavailable. Please try again (502)")

    def test_a_nested_error_object_gives_its_message(self):
        body = {"error": {"code": 404, "message": "No issue ABC-1"}}
        self.assertEqual(refusal(json.dumps(body)), "the server refused: No issue ABC-1 (404)")

    def test_json_without_a_message_stays_as_it_was(self):
        self.assertEqual(refusal('{"error": "boom"}'), 'the server refused: {"error": "boom"}')

    def test_plain_text_stays_as_it_was(self):
        self.assertEqual(refusal("no such   issue"), "the server refused: no such issue")


if __name__ == "__main__":
    unittest.main()
