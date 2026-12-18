"""Which MCP version a web server is spoken to in: the one asked for in initialize, then the one the server answered.

The stand-ins behave as the real servers were seen to: Wispr Flow refuses an initialize whose MCP-Protocol-Version
header names a version it does not speak, Linear one whose header and body disagree, and Slack answers with its own
version whatever it is asked. As the MCP spec says, every stand-in wants the agreed version in the header of every
request after initialize.

Run from the repository: python3 -m unittest discover tests
"""
import json
import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tickets"))
import mcp  # noqa: E402

TOOLS = [{"name": "search", "inputSchema": {"type": "object"}}]


class Server:
    """A stand-in MCP server on the web. `agree` gives the version it answers to one asked for, or None to refuse it;
    `check_initialize` refuses an initialize by its header and body, as (header, asked) → a reason, or None."""

    def __init__(self, agree, check_initialize=lambda header, asked: None):
        self.agree, self.check_initialize, self.agreed, self.seen = agree, check_initialize, None, []
        stand_in = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                message = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                header = self.headers.get("MCP-Protocol-Version")
                stand_in.seen.append((message["method"], header))
                if message["method"] == "initialize":
                    asked = message["params"]["protocolVersion"]
                    why = stand_in.check_initialize(header, asked)
                    agreed = None if why else stand_in.agree(asked)
                    if not agreed:
                        return self.answer(400, {"error": why or "unsupported_protocol_version"})
                    stand_in.agreed = agreed
                    return self.answer(200, {"jsonrpc": "2.0", "id": message["id"], "result": {
                        "protocolVersion": agreed, "capabilities": {"tools": {}}, "serverInfo": {"name": "stand-in"}}})
                if header != stand_in.agreed:
                    return self.answer(400, {"error": "unsupported_protocol_version"})
                if "id" not in message:
                    return self.answer(202, None)
                return self.answer(200, {"jsonrpc": "2.0", "id": message["id"], "result": {"tools": TOOLS}})

            def answer(self, code, body):
                data = json.dumps(body).encode() if body is not None else b""
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Mcp-Session-Id", "session-1")
                self.end_headers()
                self.wfile.write(data)

        self.http = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:%d/mcp" % self.http.server_port
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def close(self):
        self.http.shutdown()
        self.http.server_close()


def wispr_flow():
    speaks = ("2025-06-18", "2025-11-25")
    return Server(lambda asked: asked if asked in speaks else speaks[-1],
                  lambda header, asked: "unsupported_protocol_version" if header and header not in speaks else None)


def linear():
    return Server(lambda asked: asked if asked in ("2025-03-26", "2025-06-18", "2025-11-25") else "2025-11-25",
                  lambda header, asked: "the request headers and body disagree" if header and header != asked else None)


def slack():
    return Server(lambda asked: "2025-06-18")


class Version(unittest.TestCase):
    def read_tools(self, server):
        self.addCleanup(server.close)
        return mcp.Web(server.url, "test-token").tools()

    def test_wispr_flow_reads(self):
        server = wispr_flow()
        self.assertEqual(self.read_tools(server), TOOLS)
        self.assertEqual(server.agreed, mcp.PROTOCOL)

    def test_linear_reads(self):
        self.assertEqual(self.read_tools(linear()), TOOLS)

    def test_a_server_that_answers_another_version_is_spoken_to_in_it(self):
        server = slack()
        self.addCleanup(server.close)
        web = mcp.Web(server.url, "test-token")
        self.assertEqual(web.version, "2025-06-18")
        self.assertEqual(web.tools(), TOOLS)

    def test_the_header_is_left_off_initialize_and_carries_the_agreed_version_after_it(self):
        server = Server(lambda asked: "2025-11-25")
        self.read_tools(server)
        self.assertEqual(server.seen, [("initialize", None), ("notifications/initialized", "2025-11-25"),
                                       ("tools/list", "2025-11-25")])

    def test_a_refused_version_says_why(self):
        server = Server(lambda asked: None)
        self.addCleanup(server.close)
        with self.assertRaises(mcp.Failed) as refused:
            mcp.Web(server.url, "test-token")
        self.assertIn("unsupported_protocol_version", str(refused.exception))


if __name__ == "__main__":
    unittest.main()
