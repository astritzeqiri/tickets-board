"""A request that fails once is asked again, and the reason a refresh could not read a source is kept."""
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tickets"))
import paths  # noqa: E402
import state  # noqa: E402
import watch  # noqa: E402


class Answer(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *rest):
        return False


def failing(code):
    return urllib.error.HTTPError("https://example.test", code, "no", {}, io.BytesIO(b"no"))


class Retry(unittest.TestCase):
    def ask(self, answers, tries):
        with mock.patch.object(watch, "RETRY_PAUSE", 0), \
                mock.patch("urllib.request.urlopen", side_effect=answers) as opened:
            try:
                return watch.call("https://example.test", tries=tries), opened.call_count
            except watch.Unreadable as error:
                return error, opened.call_count

    def test_a_request_that_fails_once_is_asked_again(self):
        for first in (failing(503), failing(429), urllib.error.URLError("timed out"), TimeoutError("timed out")):
            got, asked = self.ask([first, Answer(b'{"value": 1}')], 2)
            self.assertEqual((got, asked), ({"value": 1}, 2))

    def test_it_is_asked_once_unless_told(self):
        got, asked = self.ask([failing(503), Answer(b"{}")], 1)
        self.assertIsInstance(got, watch.Unreadable)
        self.assertEqual(asked, 1)

    def test_a_refused_sign_in_is_not_asked_twice(self):
        for first in (failing(401), failing(404), Answer(b"<html>sign in</html>")):
            got, asked = self.ask([first, Answer(b"{}")], 2)
            self.assertIsInstance(got, watch.Unreadable)
            self.assertEqual(asked, 1)

    def test_failing_twice_says_why(self):
        got, asked = self.ask([failing(503), failing(503)], 2)
        self.assertIn("answered 503", str(got))
        self.assertEqual(asked, 2)


class Kept(unittest.TestCase):
    def test_the_reason_is_kept_once(self):
        unread = {"checked_at": "2026-01-01T00:00:00Z", "waiting": "could not read azure",
                  "sources": {"linear": "read", "azure": "could not be reached (timed out)", "slack": "no token"}}
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(paths, "CACHE", folder):
            state.keep_unread("acme", {"checked_at": "x", "sources": {"azure": "read"}}, {})
            self.assertFalse(os.path.exists(state.unread_file()))
            state.keep_unread("acme", unread, {})
            state.keep_unread("acme", unread, unread)          # still unread for the same reason
            state.keep_unread("acme", dict(unread, sources={"azure": "answered 503 no"}), unread)
            with open(state.unread_file()) as handle:
                lines = [json.loads(line) for line in handle]
        self.assertEqual([line["reasons"] for line in lines],
                         [{"azure": "could not be reached (timed out)"}, {"azure": "answered 503 no"}])
        self.assertEqual(lines[0]["project"], "acme")


if __name__ == "__main__":
    unittest.main()
