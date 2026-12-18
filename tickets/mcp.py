#!/usr/bin/env python3
"""Talks to MCP servers as plain code, so the automatic check can use the same servers the
agents use. No agent and no model are involved: MCP is only a way of calling a server.

  Linear         https://mcp.linear.app/mcp, signed in to once in the browser ("Connect")
  Azure DevOps   the `@azure-devops/mcp` server, started with npx. Its sign-in lives only in
                 that running server, so one is left running and every check uses it again
  Wispr Flow     https://api.wisprflow.ai/connect/mcp, signed in to once in the browser ("Connect")
  Slack          https://mcp.slack.com/mcp, read with a user token (xoxp-) from a Slack app of the
                 person's own. Slack's server registers no app by itself and sends a sign-in back
                 only to an https address, so the board cannot sign in to it through the browser

What a sign-in leaves behind is kept in the macOS Keychain (item "tickets-board-mcp-<name>"), or
elsewhere in <settings folder>/connections.json, readable by this user only. Nothing here
writes to Linear, Azure DevOps, Wispr Flow or Slack: only tools that read are called. The one
exception is "linear-write", a second Linear sign-in that may write, made only for Take action
(act.py) and used by nothing else; the check's own sign-in asks for reading only.
"""
import atexit
import base64
import hashlib
import json
import os
import queue
import re
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import paths  # noqa: E402

# The MCP version the board asks for. A server that speaks another one answers with it, and a web server is then
# spoken to in the version it answered. Linear, Slack, Wispr Flow and Azure DevOps all accept this one.
PROTOCOL = "2025-06-18"
CLIENT = {"name": "tickets-board", "version": "1"}
LINEAR_URL = "https://mcp.linear.app/mcp"
WISPR_URL = "https://api.wisprflow.ai/connect/mcp"
SLACK_URL = "https://mcp.slack.com/mcp"
AZURE_PACKAGE = "@azure-devops/mcp"
LOCK = threading.Lock()
PENDING = {}       # sign-ins waiting for the browser to come back, by their state value
TRYING = {}        # connections being made right now, for the Settings page
KEPT = {}          # Azure DevOps servers left running between checks, by organization


class Failed(Exception):
    """A server that could not be used, with a line for the person."""


class SignIn(Failed):
    """The server wants a new sign-in."""


# ---- what a sign-in leaves behind ----

def item(name):
    return "tickets-board-mcp-%s" % name


def stored_file():
    return os.path.join(paths.HOME, "connections.json")


def read_file():
    try:
        with open(stored_file()) as handle:
            found = json.load(handle)
        return found if isinstance(found, dict) else {}
    except (OSError, ValueError):
        return {}


def write_file(found):
    os.makedirs(paths.HOME, exist_ok=True)
    handle = os.open(stored_file(), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(handle, "w") as out:
        json.dump(found, out, indent=1)


PART = 3000     # `security -i` reads lines of about 4000 characters, so a long value is stored in parts


def keychain(name, part):
    done = subprocess.run(["security", "find-generic-password", "-s", item(name), "-a", "part%d" % part, "-w"],
                          capture_output=True, text=True, stdin=subprocess.DEVNULL)
    return done.stdout.strip() if done.returncode == 0 else ""


def keep(name, value):
    """Store a sign-in. On macOS it goes to the Keychain and never onto a command line."""
    if sys.platform == "darwin":
        packed = base64.b64encode(json.dumps(value).encode()).decode()
        parts = [packed[at:at + PART] for at in range(0, len(packed), PART)]
        parts[0] = "%d:%s" % (len(parts), parts[0])
        lines = "".join("add-generic-password -U -a part%d -s %s -w %s\n" % (number, item(name), part)
                        for number, part in enumerate(parts))
        done = subprocess.run(["security", "-i"], input=lines, capture_output=True, text=True)
        if done.returncode == 0 and stored(name, keychain_only=True) == value:
            return
    found = read_file()
    found[name] = value
    write_file(found)


def stored(name, keychain_only=False):
    if sys.platform == "darwin":
        first = keychain(name, 0)
        count, _, start = first.partition(":")
        if count.isdigit() and start:
            packed = start + "".join(keychain(name, number) for number in range(1, int(count)))
            try:
                return json.loads(base64.b64decode(packed))
            except ValueError:
                pass
    return None if keychain_only else read_file().get(name)


def forget(name):
    if sys.platform == "darwin":
        for _ in range(40):     # one call removes one part
            if subprocess.run(["security", "delete-generic-password", "-s", item(name)], capture_output=True,
                              stdin=subprocess.DEVNULL).returncode != 0:
                break
    found = read_file()
    if found.pop(name, None) is not None:
        write_file(found)


# ---- answers ----

def refusal_text(text):
    """A refusal in words. Some servers refuse with a JSON error body: say its message and status, not the JSON."""
    plain = " ".join(text.split())
    try:
        body = json.loads(plain)
    except ValueError:
        return plain[:200]
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        body = dict(body["error"], **{k: v for k, v in body.items() if k != "error"})
    message = body.get("message") if isinstance(body, dict) else None
    if not isinstance(message, str) or not message.strip():
        return plain[:200]
    message = message.strip()
    status = body.get("status") or body.get("code")
    if isinstance(status, int) or (isinstance(status, str) and status.isdigit()):
        message = "%s (%s)" % (message.rstrip("."), status)
    return message[:200]


def unwrap(result):
    """The JSON inside a tool's answer. Servers wrap it in text written for an agent."""
    text = "\n".join(part.get("text") or "" for part in result.get("content") or [] if part.get("type") == "text")
    if result.get("isError"):
        raise Failed("the server refused: %s" % refusal_text(text))
    if isinstance(result.get("structuredContent"), (dict, list)):
        return result["structuredContent"]
    decoder = json.JSONDecoder()
    for start in re.finditer(r"[\[{]", text):
        try:
            return decoder.raw_decode(text[start.start():])[0]
        except ValueError:
            continue
    raise Failed("the server's answer was not data: %s" % " ".join(text.split())[:120])


def answer_of(message):
    if message.get("error"):
        error = message["error"]
        raise Failed("the server answered an error: %s" % str(error.get("message") or error)[:200])
    return message.get("result") or {}


# ---- a server started as a program (stdio) ----

class Program:
    def __init__(self, command, args, env=None, start_timeout=90):
        program = shutil.which(command)
        if not program:
            raise Failed("`%s` is not installed" % command)
        try:
            # A group of its own: npx starts the server as a child, and closing has to end both.
            self.process = subprocess.Popen([program] + list(args), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                            stderr=subprocess.DEVNULL, text=True, env=dict(os.environ, **(env or {})),
                                            start_new_session=True)
        except OSError as error:
            raise Failed("%s could not start (%s)" % (command, error))
        self.lines = queue.Queue()
        self.count = 0
        self.broken = False     # it stopped, or stopped answering: not to be asked again
        threading.Thread(target=self.read, daemon=True).start()
        try:
            self.ask("initialize", {"protocolVersion": PROTOCOL, "capabilities": {}, "clientInfo": CLIENT}, start_timeout)
            self.tell("notifications/initialized")
        except Failed:
            self.close()
            raise

    def read(self):
        for line in self.process.stdout:
            self.lines.put(line)
        self.lines.put(None)

    def tell(self, method, params=None):
        message = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        try:
            self.process.stdin.write(json.dumps(message) + "\n")
            self.process.stdin.flush()
        except OSError:
            raise Failed("the server stopped")

    def ask(self, method, params, timeout):
        self.count += 1
        number = self.count
        message = {"jsonrpc": "2.0", "id": number, "method": method, "params": params}
        try:
            self.process.stdin.write(json.dumps(message) + "\n")
            self.process.stdin.flush()
        except OSError:
            self.broken = True
            raise Failed("the server stopped")
        until = time.time() + timeout
        while True:
            try:
                line = self.lines.get(timeout=max(0.1, until - time.time()))
            except queue.Empty:
                self.broken = True
                raise Failed("the server did not answer in %d seconds" % timeout)
            if line is None:
                self.broken = True
                raise Failed("the server stopped")
            try:
                got = json.loads(line)
            except ValueError:
                continue
            if isinstance(got, dict) and got.get("id") == number and "method" not in got:
                return answer_of(got)

    def call(self, tool, arguments, timeout=60):
        return unwrap(self.ask("tools/call", {"name": tool, "arguments": arguments}, timeout))

    def call_many(self, calls, timeout=60):
        """Several tool calls sent at once and answered in any order: [(tool, arguments)] → a list holding
        each one's data, or the Failed it ended in. One call that fails leaves the others' answers alone."""
        numbers = []
        for tool, arguments in calls:
            self.count += 1
            numbers.append(self.count)
            message = {"jsonrpc": "2.0", "id": self.count, "method": "tools/call", "params": {"name": tool, "arguments": arguments}}
            try:
                self.process.stdin.write(json.dumps(message) + "\n")
            except OSError:
                self.broken = True
                raise Failed("the server stopped")
        try:
            self.process.stdin.flush()
        except OSError:
            self.broken = True
            raise Failed("the server stopped")
        answers, until = {}, time.time() + timeout
        while len(answers) < len(numbers):
            try:
                line = self.lines.get(timeout=max(0.1, until - time.time()))
            except queue.Empty:
                self.broken = True
                raise Failed("the server did not answer in %d seconds" % timeout)
            if line is None:
                self.broken = True
                raise Failed("the server stopped")
            try:
                got = json.loads(line)
            except ValueError:
                continue
            if isinstance(got, dict) and got.get("id") in numbers and "method" not in got:
                try:
                    answers[got["id"]] = unwrap(answer_of(got))
                except Failed as error:
                    answers[got["id"]] = error
        return [answers[number] for number in numbers]

    def alive(self):
        return not self.broken and self.process.poll() is None

    def close(self):
        self.broken = True
        try:
            if hasattr(os, "killpg"):
                os.killpg(self.process.pid, signal.SIGKILL)
            else:
                self.process.kill()
        except OSError:
            pass
        try:
            self.process.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            pass
        try:
            self.process.stdin.close()
        except OSError:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


# ---- a server on the web (streamable HTTP) ----

def said_why(error):
    """What a server wrote with an HTTP error, as `: its words`, or nothing. A JSON-RPC error gives its message."""
    try:
        text = error.read().decode("utf-8", "replace").strip()
    except Exception:
        return ""
    try:
        got = json.loads(text)
        why = (got.get("error") or {}).get("message") if isinstance(got.get("error"), dict) else got.get("error") or got.get("message")
        text = str(why or text)
    except (ValueError, AttributeError):
        pass
    text = " ".join(text.split())[:200]
    return ": " + text if text else ""

def post(url, body, headers=None, form=False, timeout=30):
    data = urllib.parse.urlencode(body).encode() if form else json.dumps(body).encode()
    kind = "application/x-www-form-urlencoded" if form else "application/json"
    request = urllib.request.Request(url, data=data, headers=dict(
        {"Content-Type": kind, "Accept": "application/json, text/event-stream", "User-Agent": "tickets-board"}, **(headers or {})))
    return urllib.request.urlopen(request, timeout=timeout)


SIDE_BY_SIDE = 8        # how many requests one check has out to a web server at a time


class Web:
    """One session with a server on the web. Each request is its own HTTP call, so several threads can share it."""

    def __init__(self, url, token):
        self.url, self.token, self.session, self.count = url, token, None, 0
        self.lock = threading.Lock()
        # The version goes in the body of initialize only. Every request after it carries, in the MCP-Protocol-Version
        # header, the version the server answered: Wispr Flow refuses an initialize whose header names a version
        # it does not speak, and Linear one whose header and body disagree.
        self.version = None
        agreed = self.ask("initialize", {"protocolVersion": PROTOCOL, "capabilities": {}, "clientInfo": CLIENT})
        self.version = agreed.get("protocolVersion") or PROTOCOL
        self.ask("notifications/initialized", None, wait=False)

    def ask(self, method, params, wait=True, timeout=40):
        message = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        if wait:
            with self.lock:
                self.count += 1
                message["id"] = self.count
        headers = {"Authorization": "Bearer " + self.token}
        if self.version:
            headers["MCP-Protocol-Version"] = self.version
        if self.session:
            headers["Mcp-Session-Id"] = self.session
        try:
            with post(self.url, message, headers, timeout=timeout) as response:
                self.session = response.headers.get("Mcp-Session-Id") or self.session
                if not wait:
                    return None
                text = response.read().decode("utf-8", "replace")
                if "text/event-stream" not in (response.headers.get("Content-Type") or ""):
                    return answer_of(json.loads(text))
        except urllib.error.HTTPError as error:
            if error.code in (401, 403):
                raise SignIn("the sign-in is no longer accepted: connect again")
            raise Failed("answered %d%s" % (error.code, said_why(error)))
        except (urllib.error.URLError, OSError, ValueError) as error:
            raise Failed("could not be reached (%s)" % getattr(error, "reason", error))
        for line in text.splitlines():
            if line.startswith("data:"):
                try:
                    got = json.loads(line[5:].strip())
                except ValueError:
                    continue
                if isinstance(got, dict) and got.get("id") == message["id"] and "method" not in got:
                    return answer_of(got)
        raise Failed("the server sent no answer")

    def call(self, tool, arguments, timeout=40):
        return unwrap(self.ask("tools/call", {"name": tool, "arguments": arguments}, timeout=timeout))

    def call_many(self, calls, timeout=40):
        """Several tool calls sent side by side, as Program.call_many: [(tool, arguments)] → a list holding
        each one's data, or the Failed it ended in. At most SIDE_BY_SIDE are out at a time."""
        def one(call):
            try:
                return self.call(call[0], call[1], timeout=timeout)
            except Failed as error:
                return error
        calls = list(calls)
        if len(calls) < 2:
            return [one(call) for call in calls]
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=min(SIDE_BY_SIDE, len(calls))) as pool:
            return list(pool.map(one, calls))

    def tools(self):
        return (self.ask("tools/list", {}) or {}).get("tools") or []


# ---- signing in to a web server (OAuth, with a client that registers itself) ----

def fetch(url):
    request = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "tickets-board"})
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.load(response)


def same_site(url, base):
    one, two = urllib.parse.urlparse(url), urllib.parse.urlparse(base)
    return one.scheme == "https" and one.netloc == two.netloc


def origin(url):
    return "%s://%s" % urllib.parse.urlparse(url)[:2]


def well_known(base, name):
    """A server's /.well-known/<name> document: for a base with a path, the path goes after the name (RFC 8414, 9728)."""
    path = urllib.parse.urlparse(base).path.rstrip("/")
    return fetch(origin(base) + "/.well-known/" + name + path)


def discover(url):
    """Where the server signs people in, and the scopes to ask for. The server's own site says so (Linear), or the
    server names the one that signs people in for it (RFC 9728, as Wispr Flow does). Either way, every address the
    sign-in uses must be on the site of the server that signs people in."""
    root, scopes, found = origin(url), [], None
    try:
        found = fetch(root + "/.well-known/oauth-authorization-server")
    except (urllib.error.URLError, OSError, ValueError):
        pass
    if not isinstance(found, dict) or not found.get("authorization_endpoint"):
        try:
            try:
                described = well_known(url, "oauth-protected-resource")
            except urllib.error.HTTPError:
                described = fetch(root + "/.well-known/oauth-protected-resource")
        except (urllib.error.URLError, OSError, ValueError) as error:
            raise Failed("the server did not say how to sign in (%s)" % getattr(error, "reason", error))
        servers = described.get("authorization_servers") if isinstance(described, dict) else None
        if (not servers or not isinstance(servers[0], str) or not servers[0].startswith("https://")
                or str(described.get("resource") or "").rstrip("/") not in (url.rstrip("/"), root)):
            raise Failed("the server did not say how to sign in")
        issuer = servers[0].rstrip("/")
        try:
            found = well_known(issuer, "oauth-authorization-server")
        except (urllib.error.URLError, OSError, ValueError) as error:
            raise Failed("the server that signs in for it did not say how (%s)" % getattr(error, "reason", error))
        if not isinstance(found, dict) or str(found.get("issuer") or "").rstrip("/") != issuer:
            raise Failed("the server's sign-in addresses are not its own")
        root = origin(issuer)
        scopes = [one for one in described.get("scopes_supported") or [] if isinstance(one, str)]
    for key in ("authorization_endpoint", "token_endpoint", "registration_endpoint"):
        if not same_site(found.get(key) or "", root):
            raise Failed("the server's sign-in addresses are not its own")
    if "S256" not in (found.get("code_challenge_methods_supported") or []):
        raise Failed("the server does not support the safe sign-in this needs")
    return dict(found, resource_scopes=scopes)


def start_sign_in(name, url, redirect, scope="read"):
    """Returns the address to open in the browser. The browser comes back to `redirect`. `scope` is what to ask
    for where the server offers it: reading only, but for the sign-in Take action writes with."""
    where = discover(url)
    saved = stored(name) or {}
    client = saved.get("client") if saved.get("redirect") == redirect else None
    if not client:
        try:
            with post(where["registration_endpoint"], {
                    "client_name": "Ticket board", "redirect_uris": [redirect], "grant_types": ["authorization_code", "refresh_token"],
                    "response_types": ["code"], "token_endpoint_auth_method": "none"}) as response:
                client = json.load(response).get("client_id")
        except (urllib.error.URLError, OSError, ValueError) as error:
            raise Failed("the server would not register the board (%s)" % getattr(error, "reason", error))
        if not client:
            raise Failed("the server would not register the board")
    verifier = secrets.token_urlsafe(48)
    state = secrets.token_urlsafe(24)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    with LOCK:
        for old in [key for key, one in PENDING.items() if one["at"] < time.time() - 900]:
            PENDING.pop(old)
        PENDING[state] = {"name": name, "url": url, "client": client, "verifier": verifier, "redirect": redirect,
                          "token_endpoint": where["token_endpoint"], "at": time.time(),
                          # A server that names itself on the way back (RFC 9207) must name the one the sign-in went to.
                          "issuer": where.get("issuer") if where.get("authorization_response_iss_parameter_supported") else None}
    scopes = where.get("scopes_supported") or []
    query = {"response_type": "code", "client_id": client, "redirect_uri": redirect, "state": state,
             "code_challenge": challenge, "code_challenge_method": "S256", "resource": url}
    if scope and all(one in scopes for one in scope.split()):
        query["scope"] = scope      # the check only reads; Take action's own sign-in also writes
    elif where.get("resource_scopes"):
        query["scope"] = " ".join(where["resource_scopes"])     # what the server asks for: Wispr Flow's "openid offline_access"
    return where["authorization_endpoint"] + "?" + urllib.parse.urlencode(query)


def waiting_for(state):
    """The source a sign-in in progress is for, by name, or None."""
    with LOCK:
        return (PENDING.get(state) or {}).get("name")


def tokens_from(endpoint, body):
    try:
        with post(endpoint, body, form=True) as response:
            got = json.load(response)
    except urllib.error.HTTPError as error:
        raise SignIn("the sign-in was refused (%d): connect again" % error.code)
    except (urllib.error.URLError, OSError, ValueError) as error:
        raise Failed("could not be reached (%s)" % getattr(error, "reason", error))
    if not got.get("access_token"):
        raise SignIn("the sign-in gave no access: connect again")
    return got


def finish_sign_in(state, code, issuer=None):
    with LOCK:
        waiting = PENDING.pop(state, None)
    if not waiting:
        raise Failed("this sign-in was not started here, or it is too old: press Connect again")
    if issuer and waiting.get("issuer") and issuer.rstrip("/") != waiting["issuer"].rstrip("/"):
        raise Failed("the sign-in came back from another server than the one it went to: press Connect again")
    got = tokens_from(waiting["token_endpoint"], {"grant_type": "authorization_code", "code": code, "client_id": waiting["client"],
                                                  "redirect_uri": waiting["redirect"], "code_verifier": waiting["verifier"],
                                                  "resource": waiting["url"]})
    keep(waiting["name"], {"url": waiting["url"], "client": waiting["client"], "redirect": waiting["redirect"],
                           "token_endpoint": waiting["token_endpoint"], "access": got["access_token"],
                           "refresh": got.get("refresh_token"), "until": time.time() + int(got.get("expires_in") or 3600),
                           "connected_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
    return waiting["name"]


def access(name, renew=False):
    """A token that works now, renewed when it is about to run out."""
    with LOCK:
        saved = stored(name)
        if not saved or not saved.get("access"):
            raise SignIn("not connected")
        if not renew and saved.get("until", 0) > time.time() + 120:
            return saved["access"]
        if not saved.get("refresh"):
            raise SignIn("the sign-in ran out: connect again")
        got = tokens_from(saved["token_endpoint"], {"grant_type": "refresh_token", "refresh_token": saved["refresh"],
                                                    "client_id": saved["client"], "resource": saved["url"]})
        saved.update(access=got["access_token"], refresh=got.get("refresh_token") or saved["refresh"],
                     until=time.time() + int(got.get("expires_in") or 3600))
        keep(name, saved)
        return saved["access"]


def signed_in(name, url):
    """An open line to a server signed in to in the browser, or SignIn when nobody connected it."""
    url = (stored(name) or {}).get("url") or url
    try:
        return Web(url, access(name))
    except SignIn:
        return Web(url, access(name, renew=True))


def linear():
    return signed_in("linear", LINEAR_URL)


def linear_write():
    """Linear signed in for Take action, which may change the one ticket a person names."""
    return signed_in("linear-write", LINEAR_URL)


def wispr():
    return signed_in("wispr", WISPR_URL)


def connected(name):
    return bool((stored(name) or {}).get("access"))


def slack(token=None):
    """An open line to Slack's server with the saved user token, or SignIn when none is saved."""
    token = token or (stored("slack") or {}).get("token")
    if not token:
        raise SignIn("not connected")
    return Web(SLACK_URL, token)


# ---- Azure DevOps: the server the agents use, started here ----

def azure_command(organization):
    """The command that starts the server for one organization: the one in mcp.json when it names it, or the usual one."""
    try:
        with open(os.path.join(paths.HOME, "mcp.json")) as handle:
            servers = json.load(handle).get("mcpServers") or {}
    except (OSError, ValueError):
        servers = {}
    for one in servers.values():
        args = [str(arg) for arg in one.get("args") or []]
        if one.get("command") and AZURE_PACKAGE in args and organization in args:
            return one["command"], args, one.get("env") or {}
    return "npx", ["-y", AZURE_PACKAGE, organization], {}


def azure(organization, start_timeout=90):
    command, args, env = azure_command(organization)
    return Program(command, args, env, start_timeout)


class Kept:
    """One organization's server, left running between checks.

    The server signs in through the browser and remembers that only while it runs, so a
    server started for every check would open a sign-in tab at every check. One caller
    uses it at a time. It is started again only after it stopped or stopped answering.
    """

    def __init__(self, organization):
        self.organization, self.server, self.lock = organization, None, threading.Lock()

    def __enter__(self):
        self.lock.acquire()
        try:
            if self.server is None or not self.server.alive():
                self.drop()
                self.server = azure(self.organization)
        except BaseException:
            self.lock.release()
            raise
        return self.server

    def __exit__(self, *_):
        try:
            if self.server is not None and not self.server.alive():
                self.drop()
        finally:
            self.lock.release()

    def drop(self):
        server, self.server = self.server, None
        if server is not None:
            server.close()


def azure_kept(organization):
    """`with azure_kept(organization) as server:` the organization's running server, started when there is none."""
    with LOCK:
        return KEPT.setdefault(organization, Kept(organization))


def azure_release(organization=None):
    """Stop the server kept for one organization, or every one: at a disconnect, and when this program ends."""
    with LOCK:
        kept = [KEPT.pop(key) for key in list(KEPT) if organization in (None, key)]
    for one in kept:
        waited = one.lock.acquire(timeout=10)   # a check that is using it gets to finish
        try:
            one.drop()
        finally:
            if waited:
                one.lock.release()


atexit.register(azure_release)


def azure_connected(organization):
    return ((stored_plain("azure") or {}).get(organization) or {}).get("connected_at")


def stored_plain(name):
    """Notes that are not secrets: which organizations a sign-in was seen to work for."""
    return read_file().get(name)


def azure_mark(organization, works):
    found = read_file()
    seen = found.setdefault("azure", {})
    if works:
        seen[organization] = {"connected_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    else:
        seen.pop(organization, None)
    write_file(found)
    if not works:
        azure_release(organization)


def azure_connect(organization):
    """Start the server and ask it one thing, which opens its sign-in in the browser. The server stays for the checks."""
    TRYING["azure"] = {"state": "connecting", "at": time.time()}
    try:
        with azure_kept(organization) as server:
            server.call("core_list_projects", {"top": 1}, timeout=240)
        azure_mark(organization, True)
        TRYING["azure"] = {"state": "connected", "at": time.time()}
    except Failed as error:
        TRYING["azure"] = {"state": "failed", "error": str(error), "at": time.time()}
        raise
    return True


def board(path, body=None):
    port = int(os.environ.get("TICKETS_BOARD_PORT") or 4777)
    base = "http://127.0.0.1:%d" % port
    request = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json", "Origin": base})
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.load(response)


NAMES = {"linear": "Linear", "azure": "Azure DevOps", "slack": "Slack", "github": "GitHub", "jira": "Jira", "wispr": "Wispr Flow"}


def main():
    """tickets connect [linear|azure|wispr|slack|status], tickets disconnect linear|azure|wispr|slack,
    and a project's own: tickets connect linear|azure --project NAME, tickets disconnect linear|azure --project NAME"""
    import watch
    args = sys.argv[1:]
    verb, source = (args + ["", ""])[:2]
    named = {"linear": "Linear", "wispr": "Wispr Flow"}
    project = args[args.index("--project") + 1] if "--project" in args[:-1] else None
    if project is not None:
        if source not in watch.OWN_NAMES or verb not in ("connect", "disconnect"):
            print("usage: tickets connect linear|azure|github|jira|slack --project NAME | tickets disconnect %s --project NAME"
                  % "|".join(watch.OWN_NAMES), file=sys.stderr)
            return 2
        if not watch.known_project(project):
            print("There is no project named %s." % project, file=sys.stderr)
            return 1
        if verb == "disconnect":
            forget(watch.own_name(source, project))
            if source in watch.TALKERS:
                watch.talk_forget_found(source, project)
            print("%s now reads %s with the shared sign-in." % (project, NAMES[source]))
            return 0
        if source == "wispr":
            print("A Wispr Flow sign-in for one project is made in the browser: press Sign in for this project in the "
                  "Wispr Flow row of %s's Settings page on the board." % project, file=sys.stderr)
            return 2
        import getpass
        what = {"linear": "Linear API key", "azure": "Personal access token (Code: Read)", "slack": "Slack User OAuth Token (xoxp-)",
                "github": "GitHub token", "jira": "Atlassian API token"}[source]
        email = None
        if source == "jira":
            email = input("Atlassian email for %s: " % project) if sys.stdin.isatty() else sys.stdin.readline()
        if sys.stdin.isatty():
            page = {"linear": watch.LINEAR_KEY_PAGE, "slack": watch.SLACK_HOW, "github": watch.GITHUB_TOKEN_PAGE,
                    "jira": watch.OWN_WHAT["jira"][1]}.get(source) or next(
                (watch.azure_token_page(one) for one in watch.azure_organizations(project)), None)
            if page:
                print("Make one at %s" % page)
        # Read from the terminal (or a pipe), never from the command line, where it would land in the shell's history.
        token = getpass.getpass("%s for %s only: " % (what, project)) if sys.stdin.isatty() else sys.stdin.readline()
        try:
            if source == "linear":
                watch.linear_save_key(project, token)
            elif source == "slack":
                watch.slack_save_token(token, project)
            elif source == "github":
                watch.github_save_token(project, token)
            elif source == "jira":
                watch.jira_save_token((watch.load_project(project).get("jira") or {}).get("site"), email, token, project)
            else:
                watch.azure_save_token(token, project)
        except watch.Unreadable as error:
            print("Not saved: %s" % error, file=sys.stderr)
            return 1
        print("Saved. %s reads %s with it, before the shared sign-in." % (project, NAMES[source]))
        return 0
    if verb == "connect" and source in ("", "status"):
        ready = watch.readiness()
        print(json.dumps({key: ready[key] for key in ("linear", "azure", "wispr", "slack") if key in ready}, indent=1))
        return 0
    if verb == "disconnect" and source in ("linear", "wispr", "slack"):
        forget(source)
        if source == "slack":
            watch.talk_forget_found("slack")
    elif verb == "disconnect" and source == "azure":
        for organization in watch.azure_organizations():
            azure_mark(organization, False)
    elif verb == "connect" and source == "azure" and "--token" in args:
        import getpass
        organizations = watch.azure_organizations()
        if organizations and sys.stdin.isatty():
            print("Make a token with the Code (Read) scope at %s" % watch.azure_token_page(organizations[0]))
        # Read from the terminal (or a pipe), never from the command line, where it would land in the shell's history.
        token = getpass.getpass("Personal access token (Code: Read): ") if sys.stdin.isatty() else sys.stdin.readline()
        try:
            organizations = watch.azure_save_token(token)
        except watch.Unreadable as error:
            print("Not saved: %s" % error, file=sys.stderr)
            return 1
        print("Saved. Azure DevOps is read with it for %s." % ", ".join(organizations))
    elif verb == "connect" and source == "azure":
        organizations = watch.azure_organizations()
        if not organizations:
            print("No project here keeps its pull requests in Azure DevOps.", file=sys.stderr)
            return 1
        for organization in organizations:
            print("Connecting to %s. If a browser window opens, sign in there." % organization)
            try:
                azure_connect(organization)
            except Failed as error:
                print("Could not connect: %s" % error, file=sys.stderr)
                return 1
    elif verb == "connect" and source == "slack":
        import getpass
        if sys.stdin.isatty():
            print("Make a Slack app of your own and copy its User OAuth Token (xoxp-): see %s" % watch.SLACK_HOW)
        # Read from the terminal (or a pipe), never from the command line, where it would land in the shell's history.
        token = getpass.getpass("Slack user token (xoxp-): ") if sys.stdin.isatty() else sys.stdin.readline()
        try:
            watch.slack_save_token(token)
        except watch.Unreadable as error:
            print("Not saved: %s" % error, file=sys.stderr)
            return 1
        print("Saved. The refresh searches Slack for each open ticket's id with it.")
    elif verb == "connect" and source in named:
        # The browser comes back to the board, so the board has to be running.
        try:
            address = board("/api/connect", {"source": source})["open"]
        except (urllib.error.URLError, OSError, ValueError, KeyError) as error:
            detail = ""
            if isinstance(error, urllib.error.HTTPError):
                detail = " (%s)" % error.read(300).decode("utf-8", "replace")
            print("The board has to be running for this: run `tickets board` first.%s" % detail, file=sys.stderr)
            return 1
        print("Approve %s in the browser window that opens. If none opens, go to:\n%s"
              % ("read access" if source == "linear" else "access to %s" % named[source], address))
        opener = "open" if sys.platform == "darwin" else "xdg-open"
        if shutil.which(opener):
            subprocess.run([opener, address], capture_output=True)
        return 0
    else:
        print("usage: tickets connect [linear|azure|wispr|slack|status] | tickets connect azure --token\n"
              "       tickets disconnect linear|azure|wispr|slack\n"
              "       tickets connect linear|azure|github|jira|slack --project NAME | tickets disconnect linear|azure|github|jira|slack|wispr --project NAME", file=sys.stderr)
        return 2
    print(json.dumps({verb: source, "done": True}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
