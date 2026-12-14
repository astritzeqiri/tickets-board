#!/usr/bin/env python3
"""Find the chats about each ticket, from what the agents save on this machine.

  chats.py [--project NAME]     JSON: {"chats": {"ABC-1": [chat, ...]}, "sources": {...}}

Nothing is asked of an agent and nothing leaves the machine: this reads each agent's own
session records. A chat belongs to a ticket when it was started inside the project's folder
and the ticket's id is in its title, else in its folder's name, else (for a chat that has
a title) in its branch.

  Claude desktop app   <app data>/claude-code-sessions/*/*/local_*.json   opened by a link
  Claude Code          <config>/projects/<folder>/<id>.jsonl              claude --resume <id>
  Codex                ~/.codex/session_index.jsonl and sessions/         a link (app), or codex resume <id>
  Cursor               ~/.cursor/chats/*/<id>/meta.json                   cursor-agent --resume <id>

These are the agents' private formats, not a public interface. Each reader is on its own:
one that stops working finds nothing and says so under "sources", and the rest carry on.
"""
import datetime
import glob
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import paths  # noqa: E402

PER_TICKET = 4
HEAD_BYTES = 64_000
TAIL_BYTES = 300_000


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

    def inside(self, cwd):
        if not isinstance(cwd, str) or not cwd:
            return False
        here = os.path.realpath(cwd)
        return here == self.root or here.startswith(self.root + os.sep)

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
                if not self.inside(record.get("cwd")):
                    continue
                branches = json.dumps([record.get("workedBranches"), record.get("writtenBranches")])
                ids, by = self.match(record.get("title"), branches, os.path.basename(record["cwd"].rstrip("/")))
                if not ids:
                    continue
                count += 1
                self.add(ids, by, {"agent": "claude", "title": record.get("title") or session,
                               "link": "claude://claude.ai/epitaxy/" + session, "cwd": record["cwd"],
                               "at": stamp((record.get("lastActivityAt") or 0) / 1000.0),
                               "archived": bool(record.get("isArchived"))})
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
                    self.add(ids, by, {"agent": "claude-code", "title": title or os.path.basename(cwd.rstrip("/")),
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
            for path in files[:1]:
                try:
                    with open(path, encoding="utf-8") as handle:
                        meta = json.loads(handle.readline()).get("payload") or {}
                except (OSError, ValueError):
                    meta = {}
            cwd = meta.get("cwd")
            if not self.inside(cwd):
                continue
            count += 1
            chat = {"agent": "codex", "title": row.get("thread_name"), "resume": "codex resume " + row["id"],
                    "cwd": cwd, "at": row.get("updated_at") if isinstance(row.get("updated_at"), str) else None}
            # A chat had in the Codex app opens there by link; one from the terminal is resumed by command.
            if "desktop" in str(meta.get("originator", "")).lower():
                chat["link"] = "codex://threads/" + row["id"]
            self.add(self.tickets_in(row.get("thread_name")), "title", chat)
        return "%d chats" % count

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
            ids = self.tickets_in(os.path.basename(cwd.rstrip("/")))
            if not ids:
                continue
            count += 1
            self.add(ids, "folder", {"agent": "cursor", "title": os.path.basename(cwd.rstrip("/")),
                           "resume": "cursor-agent --resume " + chat, "cwd": cwd,
                           "at": stamp((meta.get("updatedAtMs") or 0) / 1000.0)})
        return "%d chats (matched by folder name only)" % count


def find(project):
    """{"chats": {ticket: [newest first]}, "sources": {agent: what it found}} for one project's settings."""
    finder = Finder(project)
    if not finder.ticket:
        return {"chats": {}, "sources": {"all": "the project has no ticket prefixes"}}
    config = settings()
    finder.run("claude", lambda: finder.claude_desktop(config))
    finder.run("claude-code", lambda: finder.claude_code(config))
    finder.run("codex", lambda: finder.codex(config))
    finder.run("cursor", lambda: finder.cursor(config))
    chats = {}
    for ticket, rows in finder.found.items():
        # Open chats before archived ones, a title that names the ticket before a branch that does,
        # then the most recently used.
        rows.sort(key=lambda row: row.get("at") or "", reverse=True)
        rows.sort(key=lambda row: (bool(row.get("archived")), ("title", "folder", "branch").index(row["by"])))
        chats[ticket] = rows[:PER_TICKET]
    return {"chats": chats, "sources": finder.sources}


def for_project(name):
    try:
        with open(paths.projects_file(), encoding="utf-8") as handle:
            project = json.load(handle)["projects"][name]
    except (OSError, ValueError, KeyError):
        return {"chats": {}, "sources": {"all": "no project named '%s'" % name}}
    return find(project)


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
