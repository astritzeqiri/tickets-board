#!/usr/bin/env python3
"""Find the chats about each ticket, from what the agents save on this machine.

  chats.py [--project NAME]     JSON: {"chats": {"ABC-1": [chat, ...]}, "sources": {...}, "places": {...}}

Nothing is asked of an agent and nothing leaves the machine: this reads each agent's own
session records. A chat belongs to a ticket when it was started inside the project's folder
and the ticket's id is in its title, else in its folder's name, else (for a chat that has
a title) in its branch.

  Claude desktop app   <app data>/claude-code-sessions/*/*/local_*.json   opened by a link
  Claude Code          <config>/projects/<folder>/<id>.jsonl              claude --resume <id>
  Codex                ~/.codex/session_index.jsonl and sessions/         a link (app), or codex resume <id>
  Cursor               ~/.cursor/chats/*/<id>/meta.json                   cursor-agent --resume <id>

A chat also says what it is doing now, under "state", where the agent records that:

  running   the agent is working on a turn
  asking    it stopped in the middle of a turn with a question for you
  reply     its last turn ended with something it needs from you
  parked    it is open and waits on someone else: its title leads with ⏳, the mark for "waiting on something else"
  idle      it is open and its last turn is finished

Claude Code keeps a status file for every chat that is open (<config>/sessions/<pid>.json),
and the Claude desktop app saves how the last turn ended. A Claude chat that is not open
says nothing. Codex records where a turn starts and ends, so a Codex chat is "running" or
says nothing. Cursor records neither.

These are the agents' private formats, not a public interface. Each reader is on its own:
one that stops working finds nothing and says so under "sources", and the rest carry on.
"""
import datetime
import glob
import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import paths  # noqa: E402

PER_TICKET = 4
HEAD_BYTES = 64_000
TAIL_BYTES = 300_000
# A chat that needs you, or is at work, is listed before the others.
PRESSING = {"asking": 0, "reply": 0, "running": 1}
PARKED = "⏳"
# A Codex turn with nothing written for this long is taken to have died, not to be running.
QUIET_SECONDS = 900


def stamp(seconds):
    try:
        return datetime.datetime.fromtimestamp(float(seconds), datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def settings():
    try:
        with open(os.path.join(paths.HOME, "board.json")) as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return {}


def folders(names):
    seen = []
    for name in names:
        path = os.path.realpath(os.path.expanduser(name)) if name else None
        if path and os.path.isdir(path) and path not in seen:
            seen.append(path)
    return seen


class Finder:
    def __init__(self, project):
        self.root = os.path.realpath(os.path.expanduser(project["root"]))
        prefixes = [p for p in project.get("ticket_prefixes", []) if re.fullmatch(r"[A-Za-z][A-Za-z0-9]*", p)]
        self.ticket = re.compile(r"(?<![A-Za-z0-9])(%s)-(\d+)(?!\d)" % "|".join(prefixes), re.IGNORECASE) if prefixes else None
        self.found = {}
        self.sources = {}
        self.single = os.path.exists(os.path.join(self.root, ".git"))
        self.used = {}

    def inside(self, cwd):
        if not isinstance(cwd, str) or not cwd:
            return False
        here = os.path.realpath(cwd)
        return here == self.root or here.startswith(self.root + os.sep)

    def place(self, cwd):
        """The project folder a working folder belongs to: the root, else the folder directly inside it,
        so a worktree or a subfolder counts as its repository."""
        if not self.inside(cwd):
            return None
        here = os.path.realpath(cwd)
        if here == self.root or self.single:
            return self.root
        name = os.path.relpath(here, self.root).split(os.sep)[0]
        path = os.path.join(self.root, name)
        return path if not name.startswith(".") and os.path.isdir(path) else None

    def note(self, agent, cwd, at=None, name=None):
        """Remember that an agent has worked in one of the project's folders: the New session menu lists those first."""
        path = self.place(cwd)
        if not path:
            return
        row = self.used.setdefault(agent, {}).setdefault(path, {"path": path, "at": ""})
        row["at"] = max(row["at"], at or "")
        # A name the agent gave the folder is kept only when the folder is exactly its project.
        if isinstance(name, str) and name.strip() and os.path.realpath(cwd) == path:
            row["name"] = name.strip()[:60]

    def places(self):
        """Where a new chat can start: the project's repositories, and per agent the folders it already works in, newest first."""
        repos = [] if self.single else [path for path in sorted(glob.glob(os.path.join(self.root, "*")))
                                        if os.path.exists(os.path.join(path, ".git"))]
        used = {}
        for agent, rows in self.used.items():
            newest = sorted(rows.values(), key=lambda row: row["at"], reverse=True)
            used[agent] = [{key: row[key] for key in ("path", "name") if key in row} for row in newest]
        return {"root": self.root, "folders": repos, "used": used}

    def tickets_in(self, text):
        ids = []
        for match in self.ticket.finditer(text or ""):
            name = "%s-%s" % (match.group(1).upper(), match.group(2))
            if name not in ids:
                ids.append(name)
        return ids

    def match(self, title, branch, folder):
        """(ticket ids, what named them). A title is the surest sign, a branch the weakest:
        a chat about something else is often opened while a ticket's branch is checked out."""
        for by, text in (("title", title), ("folder", folder), ("branch", branch)):
            ids = self.tickets_in(text)
            if ids and (by != "branch" or (title or "").strip()):
                return ids, by
        return [], None

    def add(self, ids, by, chat):
        chat["by"] = by
        for ticket in ids:
            rows = self.found.setdefault(ticket, [])
            # A forked or resumed chat keeps its title: the newest copy is enough.
            same = [row for row in rows if row["agent"] == chat["agent"] and row["title"] == chat["title"]]
            if same and (same[0].get("at") or "") >= (chat.get("at") or ""):
                continue
            for row in same:
                rows.remove(row)
            rows.append(chat)

    def run(self, name, reader):
        try:
            self.sources[name] = reader()
        except Exception as error:  # one agent's format changing must not hide the others
            self.sources[name] = "could not read: %s" % error

    # ---- Claude desktop app

    def claude_desktop(self, config):
        apps = folders(["~/Library/Application Support/Claude", "~/.config/Claude"] + list(config.get("claude_app_dirs") or []))
        self.desktop_ids = set()
        count = 0
        for app in apps:
            for path in glob.glob(os.path.join(app, "claude-code-sessions", "*", "*", "local_*.json")):
                try:
                    with open(path, encoding="utf-8") as handle:
                        record = json.load(handle)
                except (OSError, ValueError):
                    continue
                session = record.get("sessionId")
                if not isinstance(session, str) or not re.fullmatch(r"local_[A-Za-z0-9-]+", session):
                    continue
                if record.get("cliSessionId"):
                    self.desktop_ids.add(record["cliSessionId"])
                at = stamp((record.get("lastActivityAt") or 0) / 1000.0)
                # A chat in a worktree kept elsewhere still belongs to the folder it was started from.
                self.note("claude", record.get("originCwd") if self.inside(record.get("originCwd")) else record.get("cwd"), at)
                if not self.inside(record.get("cwd")):
                    continue
                branches = json.dumps([record.get("workedBranches"), record.get("writtenBranches")])
                ids, by = self.match(record.get("title"), branches, os.path.basename(record["cwd"].rstrip("/")))
                if not ids:
                    continue
                count += 1
                chat = {"agent": "claude", "id": session, "title": record.get("title") or session,
                        "link": "claude://claude.ai/epitaxy/" + session, "cwd": record["cwd"],
                        "at": at,
                        "archived": bool(record.get("isArchived"))}
                # How the last turn ended, in the app's own words, when that is about the last thing the agent said.
                summary = record.get("postTurnSummary")
                if isinstance(summary, dict) and summary.get("summarizes_uuid") in (None, record.get("lastAssistantUuid")):
                    if isinstance(summary.get("status_category"), str):
                        chat["ended"] = summary["status_category"]
                    if chat.get("ended") == "blocked" and isinstance(summary.get("needs_action"), str) and summary["needs_action"].strip():
                        chat["asks"] = summary["needs_action"].strip()[:300]
                # A question the chat put to you at the end of its last turn, and you have not answered: the app keeps
                # it as a standing ask. The app's summary can call such a turn finished, so the ask wins.
                standing, wrap = record.get("standingAsk"), record.get("turnWrapUp")
                if (isinstance(standing, dict) and standing.get("at") and standing.get("at") == record.get("lastTurnEdgeAt")
                        and isinstance(wrap, dict) and wrap.get("asksUser")):
                    chat["ended"] = "blocked"
                    if isinstance(wrap.get("needsUser"), str) and wrap["needsUser"].strip():
                        chat["asks"] = wrap["needsUser"].strip()[:300]
                self.add(ids, by, chat)
        return "%d chats in %d app folders" % (count, len(apps))

    # ---- Claude Code in a terminal

    def claude_code(self, config):
        homes = folders(["~/.claude", os.environ.get("CLAUDE_CONFIG_DIR"), config.get("profile_dir"), config.get("config_dir")])
        slug = re.sub(r"[^A-Za-z0-9]", "-", self.root)
        count = 0
        for home in homes:
            for folder in glob.glob(os.path.join(home, "projects", slug + "*")):
                for path in glob.glob(os.path.join(folder, "*.jsonl")):
                    session = os.path.basename(path)[:-6]
                    if session in getattr(self, "desktop_ids", ()):
                        continue  # the desktop app's record of the same chat is the one to open
                    try:
                        size = os.path.getsize(path)
                        with open(path, "rb") as handle:
                            head = handle.read(HEAD_BYTES).decode("utf-8", "ignore")
                            handle.seek(max(0, size - TAIL_BYTES))
                            tail = handle.read().decode("utf-8", "ignore")
                    except OSError:
                        continue
                    where = re.search(r'"cwd":"((?:[^"\\]|\\.)*)"', head)
                    try:
                        cwd = json.loads('"%s"' % where.group(1)) if where else None
                    except ValueError:
                        cwd = None
                    if not self.inside(cwd):
                        continue
                    self.note("claude-code", cwd, stamp(os.path.getmtime(path)))
                    titles = re.findall(r'"type":"custom-title","customTitle":"((?:[^"\\]|\\.)*)"', tail)
                    try:
                        title = json.loads('"%s"' % titles[-1]) if titles else ""
                    except ValueError:
                        title = ""
                    branches = re.findall(r'"gitBranch":"([^"\\]*)"', tail)
                    branch = branches[-1] if branches else ""
                    ids, by = self.match(title, branch, os.path.basename(cwd.rstrip("/")))
                    if not ids:
                        continue
                    count += 1
                    self.add(ids, by, {"agent": "claude-code", "id": session, "title": title or os.path.basename(cwd.rstrip("/")),
                                   "resume": "claude --resume " + session, "cwd": cwd,
                                   "at": stamp(os.path.getmtime(path))})
        return "%d chats in %d config folders" % (count, len(homes))

    # ---- Codex

    def codex(self, config):
        home = os.path.expanduser(os.environ.get("CODEX_HOME") or "~/.codex")
        index = os.path.join(home, "session_index.jsonl")
        if not os.path.exists(index):
            return "not installed"
        named = {}
        with open(index, encoding="utf-8") as handle:
            for line in handle:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row.get("id"), str) and re.fullmatch(r"[A-Za-z0-9-]+", row["id"]) and self.tickets_in(row.get("thread_name")):
                    named[row["id"]] = row  # the last line for an id is its current name
        count = 0
        newest = sorted(named.values(), key=lambda row: str(row.get("updated_at")), reverse=True)[:60]
        for row in newest:
            files = glob.glob(os.path.join(home, "sessions", "*", "*", "*", "rollout-*-%s.jsonl" % row["id"]))
            meta = {}
            turn = None
            for path in files[:1]:
                try:
                    with open(path, encoding="utf-8") as handle:
                        meta = json.loads(handle.readline()).get("payload") or {}
                    turn = codex_turn(path)
                except (OSError, ValueError):
                    meta = {}
            cwd = meta.get("cwd")
            if not self.inside(cwd):
                continue
            count += 1
            chat = {"agent": "codex", "id": row["id"], "title": row.get("thread_name"), "resume": "codex resume " + row["id"],
                    "cwd": cwd, "at": row.get("updated_at") if isinstance(row.get("updated_at"), str) else None}
            if turn:
                chat["turn"] = turn
            # A chat had in the Codex app opens there by link; one from the terminal is resumed by command.
            if "desktop" in str(meta.get("originator", "")).lower():
                chat["link"] = "codex://threads/" + row["id"]
            self.add(self.tickets_in(row.get("thread_name")), "title", chat)
        return "%d chats" % count

    def codex_places(self):
        """The folders Codex has as projects: the app's own list, which names them, and the ones trusted in config.toml."""
        home = os.path.expanduser(os.environ.get("CODEX_HOME") or "~/.codex")
        try:
            with open(os.path.join(home, ".codex-global-state.json"), encoding="utf-8") as handle:
                projects = json.load(handle).get("local-projects")
        except (OSError, ValueError):
            projects = None
        for one in (projects.values() if isinstance(projects, dict) else []):
            if not isinstance(one, dict) or not isinstance(one.get("rootPaths"), list):
                continue
            changed = one.get("updatedAt")
            for path in one["rootPaths"]:
                self.note("codex", path, stamp(changed / 1000.0) if isinstance(changed, (int, float)) else None, one.get("name"))
        try:
            with open(os.path.join(home, "config.toml"), encoding="utf-8") as handle:
                trusted = re.findall(r'^\[projects\."((?:[^"\\]|\\.)*)"\]\s*$', handle.read(), re.MULTILINE)
        except OSError:
            trusted = []
        for text in trusted:
            try:
                self.note("codex", json.loads('"%s"' % text))
            except ValueError:
                continue

    # ---- Cursor (its chats carry no title here, so only the folder's name can name the ticket)

    def cursor(self, config):
        home = os.path.expanduser("~/.cursor/chats")
        if not os.path.isdir(home):
            return "not installed"
        count = 0
        for path in glob.glob(os.path.join(home, "*", "*", "meta.json")):
            try:
                with open(path, encoding="utf-8") as handle:
                    meta = json.load(handle)
            except (OSError, ValueError):
                continue
            cwd = meta.get("cwd")
            chat = os.path.basename(os.path.dirname(path))
            if not meta.get("hasConversation") or not self.inside(cwd) or not re.fullmatch(r"[A-Za-z0-9-]+", chat):
                continue
            self.note("cursor", cwd, stamp((meta.get("updatedAtMs") or 0) / 1000.0))
            ids = self.tickets_in(os.path.basename(cwd.rstrip("/")))
            if not ids:
                continue
            count += 1
            self.add(ids, "folder", {"agent": "cursor", "title": os.path.basename(cwd.rstrip("/")),
                           "resume": "cursor-agent --resume " + chat, "cwd": cwd,
                           "at": stamp((meta.get("updatedAtMs") or 0) / 1000.0)})
        return "%d chats (matched by folder name only)" % count


def codex_turn(path):
    """"running" when the end of a Codex session's file shows a turn that started and has not ended, and it was
    written to lately. Codex leaves no sign of a process, so a turn that has been silent for long counts as dead."""
    if time.time() - os.path.getmtime(path) > QUIET_SECONDS:
        return None
    with open(path, "rb") as handle:
        handle.seek(max(0, os.path.getsize(path) - TAIL_BYTES))
        tail = handle.read().decode("utf-8", "ignore")
    marks = re.findall(r'"type":\s*"(task_started|task_complete|turn_aborted)"', tail)
    return "running" if marks and marks[-1] == "task_started" else None


def alive(pids):
    """{pid: when the process started, in seconds, or None when that could not be read} for the ones still running."""
    started = {}
    if os.name != "posix" or not pids:
        return started
    wanted = set(pids)
    try:
        # Every process, not just the ones asked about: ps refuses the whole list when one id in it is not a valid one.
        listed = subprocess.run(["ps", "-A", "-o", "pid=,lstart="], capture_output=True, text=True, timeout=5,
                                env=dict(os.environ, LC_ALL="C")).stdout
    except (OSError, subprocess.SubprocessError):
        listed = ""
    for line in listed.splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2 and parts[0].isdigit() and int(parts[0]) in wanted:
            try:
                started[int(parts[0])] = time.mktime(time.strptime(parts[1].strip(), "%a %b %d %H:%M:%S %Y"))
            except (ValueError, OverflowError):
                started[int(parts[0])] = None
    if not started and not listed.strip():
        for pid in pids:  # no ps here: a signal that does nothing still says whether the process exists
            try:
                os.kill(pid, 0)
            except PermissionError:
                pass
            except (OSError, OverflowError):
                continue
            started[pid] = None
    return started


def open_chats(config=None):
    """{chat id: {"status", "waiting_for", "at"}} for every Claude chat that is open now, from the status file Claude
    Code keeps per process. A chat in the desktop app is under the app's id for it and under Claude Code's."""
    config = settings() if config is None else config
    homes = folders(["~/.claude", os.environ.get("CLAUDE_CONFIG_DIR"), config.get("profile_dir"), config.get("config_dir")])
    records = []
    for home in homes:
        for path in glob.glob(os.path.join(home, "sessions", "*.json")):
            try:
                with open(path, encoding="utf-8") as handle:
                    record = json.load(handle)
            except (OSError, ValueError):
                continue
            if isinstance(record, dict) and isinstance(record.get("pid"), int) and record["pid"] > 0 and isinstance(record.get("status"), str):
                records.append(record)
    started = alive(sorted({record["pid"] for record in records}))
    found = {}
    for record in records:
        if record["pid"] not in started:
            continue  # the process is gone and left its file behind
        began, written = started[record["pid"]], record.get("startedAt")
        if began and isinstance(written, (int, float)) and abs(began - written / 1000.0) > 120:
            continue  # the process id now belongs to something else
        changed = record.get("statusUpdatedAt") if isinstance(record.get("statusUpdatedAt"), (int, float)) else None
        row = {"status": record["status"], "at": changed / 1000.0 if changed else None}
        if isinstance(record.get("waitingFor"), str) and record["waitingFor"].strip():
            row["waiting_for"] = record["waitingFor"].strip()[:80]
        for key in ("hostSessionId", "sessionId"):
            if isinstance(record.get(key), str):
                # Two processes can name one chat for a moment (a fork, a resume): the one that changed last is current.
                if key != "sessionId" or record[key] not in found or (row["at"] or 0) >= (found[record[key]]["at"] or 0):
                    found[record[key]] = row
    return found


def state_of(chat, live, read_at):
    """(state, what it waits for) for one chat. `live` is its row from open_chats, or None when it is not open."""
    if chat.get("turn") == "running":
        return "running", None
    if chat["agent"] not in ("claude", "claude-code"):
        return None, None
    if not live:
        # Not open now. What its last turn asked for may be days old and long settled, so it says nothing.
        return None, None
    if live["status"] == "busy":
        return "running", None
    if live["status"] == "waiting":
        return "asking", live.get("waiting_for")
    # Open and between turns. A chat titled ⏳ has said it waits on someone else, so what its last turn asked of you
    # ("tell me when they reply") is not yours to answer now. It is parked: it neither waits for you nor is at work.
    if (chat.get("title") or "").lstrip().startswith(PARKED):
        return "parked", chat.get("asks")
    # How the last turn ended was read a little earlier than the status: when the
    # status changed after that reading, the saved ending is the turn before's and says nothing yet.
    fresh = not live.get("at") or live["at"] < read_at - 2
    if fresh and chat.get("ended") == "blocked":
        return "reply", chat.get("asks")
    return "idle", None


def settle(found, read_at=None, config=None):
    """What `scan` found, with each chat's state now, the chats that need you first, and no more than a few per ticket.
    `read_at` is when `found` was read; the states are read now."""
    read_at = time.time() if read_at is None else read_at
    try:
        live = open_chats(config)
    except Exception:  # the chats still list, without what they are doing
        live = {}
    chats = {}
    for ticket, rows in found["chats"].items():
        listed = []
        for row in rows:
            now = live.get(row.get("id")) if row["agent"] in ("claude", "claude-code") else None
            state, wants = state_of(row, now, read_at)
            row = {key: value for key, value in row.items() if key not in ("id", "turn", "ended", "asks")}
            if state:
                row["state"] = state
                if wants:
                    row["wants"] = wants
                if now and now.get("at"):
                    row["state_at"] = stamp(now["at"])
            listed.append(row)
        # A chat that needs you or is at work leads; the order below it is the one `scan` gave.
        listed.sort(key=lambda row: (bool(row.get("archived")), PRESSING.get(row.get("state"), 2)))
        chats[ticket] = listed[:PER_TICKET]
    return dict(found, chats=chats)


def find(project):
    """{"chats": {ticket: [the ones to open first, first]}, "sources": {agent: what it found}, "places": where a new
    chat can start} for one project's settings."""
    return settle(scan(project))


def scan(project):
    """Every chat about each of a project's tickets, as saved: slow enough to keep for a while. `settle` adds what
    each chat is doing now, which changes by the second."""
    finder = Finder(project)
    if not finder.ticket:
        return {"chats": {}, "sources": {"all": "the project has no ticket prefixes"}, "places": finder.places()}
    config = settings()
    finder.run("claude", lambda: finder.claude_desktop(config))
    finder.run("claude-code", lambda: finder.claude_code(config))
    finder.run("codex", lambda: finder.codex(config))
    finder.run("cursor", lambda: finder.cursor(config))
    try:
        finder.codex_places()
    except Exception:  # the menu then lists the project's folders without Codex's own
        pass
    chats = {}
    for ticket, rows in finder.found.items():
        # Open chats before archived ones, a title that names the ticket before a branch that does,
        # then the most recently used.
        rows.sort(key=lambda row: row.get("at") or "", reverse=True)
        rows.sort(key=lambda row: (bool(row.get("archived")), ("title", "folder", "branch").index(row["by"])))
        chats[ticket] = rows
    return {"chats": chats, "sources": finder.sources, "places": finder.places()}


def scan_project(name):
    try:
        with open(paths.projects_file(), encoding="utf-8") as handle:
            project = json.load(handle)["projects"][name]
    except (OSError, ValueError, KeyError):
        return {"chats": {}, "sources": {"all": "no project named '%s'" % name}}
    return scan(project)


def for_project(name):
    return settle(scan_project(name))


def main():
    args = sys.argv[1:]
    name = args[args.index("--project") + 1] if "--project" in args and args.index("--project") + 1 < len(args) else None
    if not name:
        import gather
        project, why = gather.pick_project(gather.load_projects(), None, os.getcwd())
        if not project:
            sys.exit("error: %s; pass --project NAME" % why)
        name = project["name"]
    json.dump(dict(for_project(name), project=name), sys.stdout, ensure_ascii=False, indent=1)
    print()


if __name__ == "__main__":
    main()
