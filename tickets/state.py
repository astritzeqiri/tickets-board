#!/usr/bin/env python3
"""Ticket state and the local board for the ticket check.

One state file per project sits in the settings folder (~/.config/tickets-board/state-<project>.json),
with a history file next to it (history-<project>.jsonl, one line per change).

  tickets state show    --project acme            what the last run saw, for the next run
  tickets state save    --project acme < run.json store a run, keeping the user's decisions
  tickets state dismiss --project acme KEY [--note "why"]
  tickets state restore --project acme KEY
  tickets state snooze  --project acme ABC-1 --until 2027-01-05
  tickets state wake    --project acme ABC-1
  tickets board                                    start the board if it is not running
  tickets stop                                     stop it

The board's Refresh button runs the check headless with the agent board.json names (Claude Code,
Codex, or any command line). That run may only read, and write its result.

The board is served on http://localhost:4777 (TICKETS_BOARD_PORT changes it). It
listens on this machine only, and it changes nothing but the decisions in a state file.
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import paths  # noqa: E402
import chats as chat_finder  # noqa: E402

HERE = os.path.dirname(os.path.realpath(__file__))
PORT = int(os.environ.get("TICKETS_BOARD_PORT", "4777"))
NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")
URL = "http://localhost:%d" % PORT


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def check_name(project):
    if not isinstance(project, str) or not NAME.match(project):
        raise ValueError("bad project name: %r" % (project,))
    return project


def state_path(project):
    return os.path.join(paths.HOME, "state-%s.json" % check_name(project))


def history_path(project):
    return os.path.join(paths.HOME, "history-%s.jsonl" % check_name(project))


def empty(project):
    return {"project": project, "at": None, "previous_at": None, "focus": [], "tickets": {},
            "mismatches": [], "could_not_check": [],
            "decisions": {"dismissed": {}, "snoozed": {}}}


def load(project):
    path = state_path(project)
    if not os.path.exists(path):
        return empty(project)
    with open(path) as handle:
        state = json.load(handle)
    decisions = state.setdefault("decisions", {})
    decisions.setdefault("dismissed", {})
    decisions.setdefault("snoozed", {})
    return state


def write(project, state):
    path = state_path(project)
    os.makedirs(paths.HOME, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as handle:
        json.dump(state, handle, indent=1, ensure_ascii=False)
        handle.write("\n")
    os.replace(tmp, path)


def log(project, at, ticket, change):
    with open(history_path(project), "a") as handle:
        handle.write(json.dumps({"at": at, "ticket": ticket, "change": change}, ensure_ascii=False) + "\n")


def history(project, limit=200):
    path = history_path(project)
    if not os.path.exists(path):
        return []
    with open(path) as handle:
        lines = handle.readlines()[-limit:]
    rows = []
    for line in lines:
        try:
            rows.append(json.loads(line))
        except ValueError:
            pass
    rows.reverse()
    return rows


def save(project, run):
    """Store a run. The user's decisions, first-seen and waiting-since dates carry over."""
    old = load(project)
    at = now()
    state = empty(project)
    state["at"] = at
    state["previous_at"] = old.get("at")
    state["by"] = "watch" if run.get("by") == "watch" else "agent"
    state["decisions"] = old["decisions"]
    state["folder"] = run.get("folder") or old.get("folder")
    state["focus"] = run.get("focus", [])
    state["could_not_check"] = run.get("could_not_check", [])
    changes = []
    first_run = not old.get("at")

    for ticket_id, ticket in (run.get("tickets") or {}).items():
        before = old["tickets"].get(ticket_id)
        ticket["first_seen"] = (before or {}).get("first_seen") or at
        if not ticket.get("created") and (before or {}).get("created"):
            ticket["created"] = before["created"]
        if ticket.get("move") == "theirs":
            same = before and before.get("move") == "theirs" and before.get("waiting_on") == ticket.get("waiting_on")
            if not ticket.get("waiting_since"):
                ticket["waiting_since"] = before.get("waiting_since") if same else at
        if before is None:
            if not first_run:
                ticket.setdefault("new", True)
                changes.append((ticket_id, "appeared as %s" % ticket.get("stage")))
        else:
            if before.get("stage") != ticket.get("stage"):
                changes.append((ticket_id, "%s → %s" % (before.get("stage"), ticket.get("stage"))))
            if before.get("move") != ticket.get("move"):
                changes.append((ticket_id, "move: %s → %s" % (before.get("move"), ticket.get("move"))))
            elif ticket.get("move") == "theirs" and before.get("waiting_on") != ticket.get("waiting_on"):
                changes.append((ticket_id, "now waiting on %s" % ticket.get("waiting_on")))
        state["tickets"][ticket_id] = ticket

    for ticket_id, before in old["tickets"].items():
        if ticket_id not in state["tickets"]:
            changes.append((ticket_id, "left the list (was %s)" % before.get("stage")))

    for item in run.get("mismatches") or []:
        if not item.get("key"):
            digest = hashlib.sha1(item.get("text", "").encode()).hexdigest()[:8]
            item["key"] = "%s:%s" % (item.get("ticket") or "none", digest)
        state["mismatches"].append(item)

    for ticket_id, change in changes:
        log(project, at, ticket_id, change)
    write(project, state)
    return {"saved": state_path(project), "at": at, "previous_at": state["previous_at"],
            "tickets": len(state["tickets"]), "changes": ["%s: %s" % pair for pair in changes],
            "board": "%s/?project=%s" % (URL, project)}


def show(project):
    """What the next run needs: the last run's facts per ticket, and the user's decisions."""
    state = load(project)
    keep = ("stage", "move", "waiting_on", "waiting_since", "parent", "seen", "first_seen", "created")
    tickets = {}
    for ticket_id, ticket in state["tickets"].items():
        tickets[ticket_id] = {key: ticket[key] for key in keep if ticket.get(key) is not None}
    today = now()[:10]
    snoozed = {key: until for key, until in state["decisions"]["snoozed"].items() if until >= today}
    return {"project": project, "at": state.get("at"), "tickets": tickets,
            "dismissed": state["decisions"]["dismissed"], "snoozed": snoozed}


def decide(project, action, key, until=None, note=None):
    if not isinstance(key, str) or not key or len(key) > 200:
        raise ValueError("bad key")
    state = load(project)
    decisions = state["decisions"]
    if action == "dismiss":
        decisions["dismissed"][key] = {"at": now(), "note": note or ""}
    elif action == "restore":
        decisions["dismissed"].pop(key, None)
    elif action == "snooze":
        if not isinstance(until, str) or not re.match(r"^\d{4}-\d{2}-\d{2}$", until):
            raise ValueError("until must be a date, YYYY-MM-DD")
        decisions["snoozed"][key] = until
    elif action == "wake":
        decisions["snoozed"].pop(key, None)
    else:
        raise ValueError("unknown action: %r" % (action,))
    write(project, state)
    log(project, now(), key, action + (" until %s" % until if until else ""))
    return decisions


def folders(project, state):
    """Where a new chat about each ticket should start: its repository, else where the run was made."""
    root = None
    try:
        with open(paths.projects_file()) as handle:
            root = os.path.expanduser(json.load(handle)["projects"][project]["root"])
    except (OSError, ValueError, KeyError):
        pass
    # A check can be run from anywhere with --project, so its folder counts only inside the project.
    ran_in = state.get("folder")
    if root and isinstance(ran_in, str):
        real, top = os.path.realpath(ran_in), os.path.realpath(root)
        if real != top and not real.startswith(top + os.sep):
            ran_in = None
    fallback = ran_in or root
    for ticket in state["tickets"].values():
        repo = ticket.get("repo")
        path = os.path.join(root, repo) if root and isinstance(repo, str) and NAME.match(repo.lower()) else None
        ticket["folder"] = path if path and os.path.isdir(path) else fallback


CHATS = {}


def attach_chats(project, state):
    """Each ticket's chats, read from the agents' saved sessions and kept for half a minute."""
    kept = CHATS.get(project)
    if not kept or time.time() - kept[0] > 30:
        try:
            kept = (time.time(), chat_finder.for_project(project))
        except Exception as error:
            kept = (time.time(), {"chats": {}, "sources": {"all": "could not read: %s" % error}})
        CHATS[project] = kept
    found = kept[1]
    for ticket_id, ticket in state["tickets"].items():
        rows = list(found["chats"].get(ticket_id, []))
        saved = ticket.get("chat") or {}
        # A link an agent saved with the run is kept when the finder has nothing for the ticket.
        if not rows and isinstance(saved.get("link"), str):
            rows = [{"agent": "claude", "title": saved.get("title") or ticket_id, "link": saved["link"], "by": "saved"}]
        ticket["chats"] = rows
    state["chat_sources"] = found["sources"]


def projects():
    names = []
    try:
        found = sorted(os.listdir(paths.HOME))
    except OSError:
        found = []
    for name in found:
        match = re.match(r"^state-(.+)\.json$", name)
        if match and NAME.match(match.group(1)):
            names.append(match.group(1))
    return names


# ---- Refresh: the board's button runs the ticket check with an agent's command line, headless ----

RUNS = paths.CACHE
JOBS = {}
JOBS_LOCK = threading.Lock()
SKILL = os.path.join(paths.REPO, "skills", "tickets", "SKILL.md")
PROMPT = """Read {skill} and run that ticket check for the project "{project}". Wherever it says `tickets`, run {bin} (pass --project {project} to `gather`).

You were started by the Refresh button of the tickets board and run headless. Nobody can answer you, so never ask a question: decide and go on. Differences from the skill as written:
- Skip the chat-titles step. For the Chats source use only `{bin} chats --project {project}`.
- Use whichever tools this agent has for the ticket tracker and the pull requests; their names may carry a prefix here.
- Remember this run: write the run JSON to {run_file}, then save it with: {bin} state save --project {project} --file {run_file}
- The board is already running. Do not start it or open it.
- Run each command plainly, with its full path, such as: {bin} gather --which --project {project}
  No cd, &&, pipes or other commands joined to it: anything but the plain form may be refused here.
- This run only reads. Never comment, change a ticket or a pull request, push or commit.
- If a source fails, carry on and name it in could_not_check.
- Never use `state dismiss`, `restore`, `snooze` or `wake`.
End with one line saying how many tickets were saved and what changed."""

DEFAULTS = {"agent": "claude", "binary": None, "command": None, "model": None, "effort": None,
            "profile_dir": None, "mcp_config": None, "allowed_tools": [], "timeout_minutes": 25,
            "new_chat": None, "chat_links": "auto", "watch": False, "watch_minutes": 5}
AGENTS = {"claude": "Claude Code", "codex": "Codex"}


def board_config():
    """board.json in the settings folder says which agent the Refresh button runs, and how."""
    config = dict(DEFAULTS)
    try:
        with open(os.path.join(paths.HOME, "board.json")) as handle:
            given = json.load(handle)
    except (OSError, ValueError):
        given = {}
    # Names from before other agents could be used.
    if "claude" in given:
        given.setdefault("binary", given.pop("claude"))
    if "config_dir" in given:
        given.setdefault("profile_dir", given.pop("config_dir"))
    config.update(given)
    if config.get("command"):
        config["agent"] = given.get("agent") or "custom"
    config["label"] = AGENTS.get(config["agent"], config["agent"])
    return config


# ---- Settings page: what board.json says, and the few values the page may change ----

EFFORTS = ("", "low", "medium", "high")
# Everything else in board.json (the program's path, a custom command line, extra tools, folders) decides
# what this machine runs or reads, so it is shown on the page and changed only in the file.
PER_AGENT = ("binary", "profile_dir", "model", "effort")


def settings_file():
    return os.path.join(paths.HOME, "board.json")


def read_settings():
    try:
        with open(settings_file()) as handle:
            given = json.load(handle)
        return given if isinstance(given, dict) else {}
    except (OSError, ValueError):
        return {}


def settings(project):
    """All the page shows: the refresh agent, the chat sources, the projects and where things are."""
    config = board_config()
    binary = os.path.expanduser(config.get("binary") or (config["command"][0] if config.get("command") else config["agent"]))
    mcp = config.get("mcp_config") or "mcp.json"
    mcp = os.path.expanduser(mcp) if os.path.isabs(os.path.expanduser(mcp)) else os.path.join(paths.HOME, mcp)
    try:
        with open(paths.projects_file()) as handle:
            known = json.load(handle).get("projects", {})
    except (OSError, ValueError):
        known = {}
    found = CHATS.get(project)
    job = last_job(project) if project and NAME.match(project) else {}
    return {
        "file": settings_file(),
        "refresh": {
            "agent": config["agent"], "label": config["label"], "custom": bool(config.get("command")),
            "command": config.get("command"), "program": shutil.which(binary) or binary, "found": bool(shutil.which(binary)),
            "model": config.get("model") or "", "effort": config.get("effort") or "",
            "timeout_minutes": config.get("timeout_minutes") or 25, "profile_dir": config.get("profile_dir"),
            "mcp_config": mcp if os.path.exists(mcp) else None, "allowed_tools": config.get("allowed_tools") or [],
            "agents": [{"id": name, "label": label, "installed": bool(shutil.which(name))} for name, label in AGENTS.items()],
            "efforts": list(EFFORTS),
            "last": {key: job.get(key) for key in ("status", "started", "finished", "tokens", "cost_usd", "model", "effort", "agent") if job.get(key) is not None},
        },
        "chats": {
            "new_chat": config.get("new_chat") if isinstance(config.get("new_chat"), list) else None,
            "starters": [dict(one, shown=one in starters(config)) for one in STARTERS],
            "claude_app_dirs": config.get("claude_app_dirs") or [],
            "sources": found[1]["sources"] if found else {},
        },
        "projects": [{"name": name, "root": one.get("root"), "ticket_prefixes": one.get("ticket_prefixes") or [],
                      "azure_devops": ["%s/%s" % (entry.get("project"), entry.get("repository")) for entry in one.get("azure_devops") or []],
                      "github_owners": one.get("github_owners") or []} for name, one in sorted(known.items())],
        "places": {"code": paths.REPO, "settings": paths.HOME, "projects": paths.projects_file(), "cache": paths.CACHE},
    }


def save_settings(body):
    """Change the values the page may change. Each one is checked; anything else in the request is ignored."""
    given = read_settings()
    if "claude" in given:
        given.setdefault("binary", given.pop("claude"))
    if "config_dir" in given:
        given.setdefault("profile_dir", given.pop("config_dir"))
    if "agent" in body and not given.get("command"):
        agent = body["agent"]
        if agent not in AGENTS:
            raise ValueError("agent must be one of: %s" % ", ".join(AGENTS))
        before = given.get("agent") or "claude"
        if agent != before:
            # A program path, profile and model belong to one agent: keep them aside and bring the other's back.
            kept = given.setdefault("per_agent", {})
            kept[before] = {key: given.pop(key) for key in PER_AGENT if key in given}
            given.update(kept.pop(agent, {}))
            given["agent"] = agent
    if "model" in body:
        model = body["model"] or ""
        if not isinstance(model, str) or not re.match(r"^[A-Za-z0-9._:\[\]/-]{0,80}$", model):
            raise ValueError("the model name has characters a model name does not use")
        given["model"] = model or None
    if "effort" in body:
        if (body["effort"] or "") not in EFFORTS:
            raise ValueError("effort must be low, medium, high or empty")
        given["effort"] = body["effort"] or None
    if "timeout_minutes" in body:
        minutes = body["timeout_minutes"]
        if isinstance(minutes, bool) or not isinstance(minutes, (int, float)) or not 1 <= minutes <= 120:
            raise ValueError("the time limit must be 1 to 120 minutes")
        given["timeout_minutes"] = int(minutes)
    if "watch" in body:
        if not isinstance(body["watch"], bool):
            raise ValueError("watch is on or off")
        given["watch"] = body["watch"]
    if "watch_minutes" in body:
        minutes = body["watch_minutes"]
        if isinstance(minutes, bool) or not isinstance(minutes, (int, float)) or not 1 <= minutes <= 720:
            raise ValueError("the background check runs every 1 to 720 minutes")
        given["watch_minutes"] = int(minutes)
    if "new_chat" in body:
        wanted = body["new_chat"]
        ids = [one["id"] for one in STARTERS]
        if wanted is None:
            given.pop("new_chat", None)
        elif isinstance(wanted, list) and all(name in ids for name in wanted):
            given["new_chat"] = [name for name in ids if name in wanted]
        else:
            raise ValueError("new_chat lists agents the board does not know")
    os.makedirs(paths.HOME, exist_ok=True)
    tmp = settings_file() + ".tmp"
    with open(tmp, "w") as handle:
        json.dump(given, handle, indent=1, ensure_ascii=False)
        handle.write("\n")
    os.replace(tmp, settings_file())
    return True


# What the board's New chat menu can start a ticket's chat with. An app is opened by its own link,
# with the prompt filled in and the ticket's folder chosen; a terminal agent gets a command to paste.
STARTERS = [
    {"id": "claude", "label": "Claude", "kind": "app", "mark": "claude"},
    {"id": "codex", "label": "Codex", "kind": "app", "mark": "codex"},
    {"id": "claude-code", "label": "Claude Code", "kind": "terminal", "mark": "claude", "command": "claude"},
    {"id": "codex-cli", "label": "Codex", "kind": "terminal", "mark": "codex", "command": "codex"},
    {"id": "cursor-agent", "label": "Cursor agent", "kind": "terminal", "mark": "cursor", "command": "cursor-agent"},
]
APPS = {
    "claude": ("/Applications/Claude.app", "~/Applications/Claude.app", "~/.config/Claude"),
    "codex": ("/Applications/Codex.app", "/Applications/ChatGPT.app", "~/Applications/Codex.app"),
}


def starters(config):
    """The New chat menu: what "new_chat" in board.json lists, else what is installed on this machine."""
    wanted = config.get("new_chat")
    if isinstance(wanted, list):
        return [one for name in wanted for one in STARTERS if one["id"] == name]
    found = []
    for one in STARTERS:
        if one["kind"] == "app":
            places = list(APPS[one["id"]]) + (list(config.get("claude_app_dirs") or []) if one["id"] == "claude" else [])
            here = config.get("chat_links") != "none" and any(os.path.exists(os.path.expanduser(place)) for place in places)
        else:
            here = bool(shutil.which(one["command"]))
        if here:
            found.append(one)
    return found


def rule_path(path):
    """A folder as Claude Code's permission rules spell it: ~/x under home, //x for any other absolute path."""
    home = os.path.expanduser("~")
    return "~" + path[len(home):] if path.startswith(home + os.sep) else "/" + path


def claude_allowed(config):
    # All the run may do: read, run this repository's command and read-only gh, read the tracker and
    # the pull requests, and write its result into RUNS. Anything else is refused, as nobody can be asked.
    return [
        "Read", "Glob", "Grep", "Write(%s/**)" % rule_path(RUNS), "Edit(%s/**)" % rule_path(RUNS),
        "Bash(%s gather:*)" % paths.BIN, "Bash(%s state:*)" % paths.BIN,
        "Bash(tickets gather:*)", "Bash(tickets state:*)",
        "Bash(gh search prs:*)", "Bash(gh pr view:*)",
        "mcp__claude_ai_Linear__list_issues", "mcp__claude_ai_Linear__list_comments", "mcp__claude_ai_Linear__get_issue",
        "mcp__linear__list_issues", "mcp__linear__list_comments", "mcp__linear__get_issue",
        "mcp__azure-devops__repo_pull_request", "mcp__azure-devops__repo_pull_request_thread",
    ] + [tool for tool in config.get("allowed_tools") or [] if isinstance(tool, str)]


def build_command(config, prompt, cwd, values):
    """(command, environment changes, prompt for standard input or None) for the configured agent."""
    agent = config["agent"]
    binary = os.path.expanduser(config.get("binary") or agent)
    profile = os.path.expanduser(config["profile_dir"]) if config.get("profile_dir") else None
    env = {}
    if config.get("command"):
        parts = [str(part) for part in config["command"]]
        if not parts:
            raise ValueError("board.json: command is empty")
        takes_prompt = any("{prompt}" in part for part in parts)
        filled = []
        for part in parts:
            for key, value in dict(values, prompt=prompt, cwd=cwd).items():
                part = part.replace("{%s}" % key, value)
            filled.append(os.path.expanduser(part) if part.startswith("~") else part)
        return filled, env, None if takes_prompt else prompt
    if agent == "claude":
        command = [binary, "-p", prompt, "--output-format", "stream-json", "--verbose"]
        mcp = config.get("mcp_config") or "mcp.json"
        mcp = mcp if os.path.isabs(os.path.expanduser(mcp)) else os.path.join(paths.HOME, mcp)
        if os.path.exists(os.path.expanduser(mcp)):
            command += ["--mcp-config", os.path.expanduser(mcp)]
        if config.get("model"):
            command += ["--model", config["model"]]
        if config.get("effort"):
            command += ["--effort", config["effort"]]
        command += ["--add-dir", paths.REPO, paths.HOME, RUNS, "--allowedTools"] + claude_allowed(config)
        if profile:
            env["CLAUDE_CONFIG_DIR"] = profile
        return command, env, None
    if agent == "codex":
        # The sandbox lets it write only the settings and run folders; the network is for git, gh and the tracker.
        command = [binary, "exec", "--json", "--skip-git-repo-check", "--sandbox", "workspace-write",
                   "-c", "sandbox_workspace_write.network_access=true",
                   "--add-dir", paths.HOME, "--add-dir", RUNS, "-C", cwd]
        if config.get("model"):
            command += ["-m", config["model"]]
        if config.get("effort"):
            command += ["-c", 'model_reasoning_effort="%s"' % config["effort"]]
        if profile:
            env["CODEX_HOME"] = profile
        return command + [prompt], env, None
    raise ValueError("board.json: no built-in way to run '%s'; give its command line as \"command\"" % agent)


def step_for(name, given):
    """A tool call of the run, as a line the board can show."""
    command = (given or {}).get("command", "") if isinstance(given, dict) else ""
    command = command if isinstance(command, str) else " ".join(command)
    shell = name in ("Bash", "shell")
    if shell and (" gather" in command or "gather.py" in command):
        return "Checking the project" if "--which" in command else "Collecting git facts"
    if shell and (" state " in command or "state.py" in command):
        return "Saving the run" if " save " in command else "Reading the last run"
    if shell and "gh " in command:
        return "Reading GitHub pull requests"
    if "Linear" in name or "linear" in name:
        return "Reading Linear"
    if "azure-devops" in name:
        return "Reading Azure DevOps pull requests"
    if name in ("Write", "Edit"):
        return "Writing up the tickets"
    if name in ("Read", "Glob", "Grep"):
        return "Reading the instructions and state"
    return None


def brief(value, limit=400):
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit] + " …"


def note(job, kind, text, bad=False):
    """One line of the worker's log, as the board's log window shows it."""
    job["log"].append({"at": now(), "kind": kind, "text": text, "bad": bad})
    del job["log"][:-600]


def tool_line(name, given):
    given = given if isinstance(given, dict) else {}
    short = name.replace("mcp__claude_ai_", "").replace("mcp__", "").replace("__", ".")
    detail = given.get("command") or given.get("file_path") or given.get("pattern") or (given if given else "")
    return "%s  %s" % (short, brief(detail, 300)) if detail else short


def result_text(content):
    if isinstance(content, list):
        content = " ".join(part.get("text", "") for part in content if isinstance(part, dict))
    return brief(content or "", 400)


def job_path(project):
    return os.path.join(RUNS, "job-%s.json" % check_name(project))


def keep_job(project, job):
    try:
        with open(job_path(project), "w") as handle:
            json.dump(job, handle, ensure_ascii=False)
    except OSError:
        pass


def last_job(project):
    job = JOBS.get(check_name(project))
    if job:
        return job
    try:
        with open(job_path(project)) as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return {"status": "idle"}


def run_refresh(project, job):
    try:
        work(project, job)
    finally:
        if job["status"] == "running":
            job.update(status="failed", error="The worker stopped unexpectedly.", finished=now())
        note(job, "end", "%s%s" % (job["status"], ": " + job["error"] if job.get("error") else ""), job["status"] == "failed")
        keep_job(project, job)


def called(job, name, given):
    """A tool call or command of the run: one log line, and the step the board shows."""
    note(job, "tool", tool_line(name, given))
    job["calls"] += 1
    step = step_for(name, given)
    if step and (not job["steps"] or job["steps"][-1] != step):
        job["steps"].append(step)


def read_claude(job, event):
    """One line of `claude -p --output-format stream-json`."""
    if event.get("type") == "assistant":
        for part in (event.get("message") or {}).get("content") or []:
            if part.get("type") == "text" and part.get("text", "").strip():
                note(job, "agent", brief(part["text"], 1200))
            if part.get("type") == "tool_use":
                called(job, part.get("name", ""), part.get("input"))
    elif event.get("type") == "user":
        content = (event.get("message") or {}).get("content")
        for part in content if isinstance(content, list) else []:
            if isinstance(part, dict) and part.get("type") == "tool_result":
                note(job, "result", result_text(part.get("content")), bool(part.get("is_error")))
    elif event.get("type") == "result":
        job["summary"] = (event.get("result") or "")[-600:]
        job["cost_usd"] = event.get("total_cost_usd")
        used = event.get("usage") or {}
        job["tokens"] = {
            "fresh_in": (used.get("input_tokens") or 0) + (used.get("cache_creation_input_tokens") or 0),
            "cached_in": used.get("cache_read_input_tokens") or 0,
            "out": used.get("output_tokens") or 0,
            "turns": event.get("num_turns"),
        }
        job["refused"] = sorted({"%s %s" % (item.get("tool_name", "?"), str((item.get("tool_input") or {}).get("command", ""))[:120])
                                 for item in event.get("permission_denials") or []})
        if event.get("is_error"):
            job["error"] = job["summary"] or event.get("subtype")


def read_codex(job, event):
    """One line of `codex exec --json`."""
    kind = event.get("type")
    item = event.get("item") or {}
    if kind == "item.started" and item.get("type") == "command_execution":
        called(job, "shell", {"command": item.get("command")})
    elif kind == "item.started" and item.get("type") == "mcp_tool_call":
        called(job, "%s.%s" % (item.get("server", "mcp"), item.get("tool", "")), item.get("arguments"))
    elif kind == "item.completed":
        if item.get("type") == "agent_message" and (item.get("text") or "").strip():
            note(job, "agent", brief(item["text"], 1200))
            job["summary"] = item["text"][-600:]
        elif item.get("type") == "command_execution":
            note(job, "result", brief(item.get("aggregated_output") or "", 400), item.get("exit_code") not in (0, None))
        elif item.get("type") == "mcp_tool_call":
            note(job, "result", brief(item.get("result") or item.get("error") or "", 400), bool(item.get("error")))
    elif kind == "turn.completed":
        used = event.get("usage") or {}
        cached = used.get("cached_input_tokens") or 0
        before = job.get("tokens") or {"fresh_in": 0, "cached_in": 0, "out": 0, "turns": 0}
        job["tokens"] = {"fresh_in": before["fresh_in"] + max(0, (used.get("input_tokens") or 0) - cached),
                         "cached_in": before["cached_in"] + cached,
                         "out": before["out"] + (used.get("output_tokens") or 0),
                         "turns": (before.get("turns") or 0) + 1}
    elif kind in ("error", "turn.failed"):
        text = event.get("message") or (event.get("error") or {}).get("message") or "the agent reported an error"
        note(job, "output", brief(text), True)
        job["error"] = brief(text)


READERS = {"claude": read_claude, "codex": read_codex}


def work(project, job):
    config = board_config()
    os.makedirs(RUNS, exist_ok=True)
    run_file = os.path.join(RUNS, "run-%s.json" % project)
    state = load(project)
    folders(project, state)
    cwd = state.get("folder") if state.get("folder") and os.path.isdir(state["folder"]) else None
    if not cwd:
        try:
            with open(paths.projects_file()) as handle:
                cwd = os.path.expanduser(json.load(handle)["projects"][project]["root"])
        except (OSError, ValueError, KeyError):
            cwd = os.path.expanduser("~")
    values = {"skill": SKILL, "project": project, "bin": paths.BIN, "run_file": run_file,
              "state_file": state_path(project)}
    job["agent"] = config["label"]
    job["model"] = config.get("model") or "default"
    job["effort"] = config.get("effort") or "default"
    saved_before = state.get("at")
    try:
        command, changes, stdin_text = build_command(config, PROMPT.format(**values), cwd, values)
        process = subprocess.Popen(command, cwd=cwd, env=dict(os.environ, **changes),
                                   stdin=subprocess.PIPE if stdin_text else subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                   start_new_session=True)
    except (OSError, ValueError) as error:
        job.update(status="failed", error="could not start %s: %s" % (config["label"], error), finished=now())
        return
    job["pid"] = process.pid
    if stdin_text:
        try:
            process.stdin.write(stdin_text)
            process.stdin.close()
        except OSError:
            pass
    note(job, "start", "%s, headless, in %s, profile %s" % (config["label"], cwd, config.get("profile_dir") or "default"))
    timer = threading.Timer(60 * float(config.get("timeout_minutes") or 25), stop_job, [job, "timed out"])
    timer.daemon = True
    timer.start()
    reader = READERS.get(config["agent"])
    tail = []
    for line in process.stdout:
        event = None
        if reader:
            try:
                event = json.loads(line)
            except ValueError:
                event = None
        if not isinstance(event, dict):
            # An agent with no reader here: its output goes to the log as it comes.
            tail = (tail + [line.strip()])[-5:]
            if line.strip():
                note(job, "output", brief(line))
            continue
        reader(job, event)
    process.wait()
    timer.cancel()
    if job["status"] != "running":
        return
    if load(project).get("at") != saved_before and not job.get("error"):
        job.update(status="done", finished=now())
    else:
        reason = job.get("error") or job.get("summary") or " ".join(tail) or "exit code %s" % process.returncode
        job.update(status="failed", error="The run ended without saving. " + reason, finished=now())


def stop_job(job, why):
    if job.get("status") != "running":
        return
    job.update(status="cancelled" if why == "cancelled" else "failed",
               error=None if why == "cancelled" else "The run " + why + ".", finished=now())
    try:
        os.killpg(job["pid"], 15)
    except (OSError, KeyError):
        pass


def start_refresh(project):
    check_name(project)
    with JOBS_LOCK:
        job = JOBS.get(project)
        if job and job["status"] == "running":
            return job
        job = {"project": project, "status": "running", "started": now(), "finished": None,
               "steps": ["Starting " + board_config()["label"]], "calls": 0, "error": None, "log": []}
        JOBS[project] = job
    threading.Thread(target=run_refresh, args=(project, job), daemon=True).start()
    return job


# ---- The background check: plain code, no agent (watch.py) ----

WATCHING = set()
WATCH_LOCK = threading.Lock()


def watch_once(project):
    """Run the no-agent check for one project now. False when one is already running, or a refresh is."""
    import watch
    check_name(project)
    with WATCH_LOCK:
        job = JOBS.get(project)
        if project in WATCHING or (job and job["status"] == "running"):
            return False
        WATCHING.add(project)
    try:
        watch.check(project, sys.modules[__name__])
    except Exception as error:  # a broken source must not end the loop
        os.makedirs(paths.CACHE, exist_ok=True)
        with open(watch.status_file(project), "w") as handle:
            json.dump({"project": project, "checked_at": now(), "error": "%s: %s" % (error.__class__.__name__, error)}, handle)
    finally:
        with WATCH_LOCK:
            WATCHING.discard(project)
    return True


def watch_summary(project):
    import watch
    config = board_config()
    last = watch.last_status(project) if project and NAME.match(project) else {}
    return {"on": bool(config.get("watch")), "every_minutes": int(config.get("watch_minutes") or 5),
            "running": project in WATCHING, "checked_at": last.get("checked_at"), "error": last.get("error"),
            "saved": last.get("saved"), "changed": last.get("changed") or [], "sources": last.get("sources") or {}}


def watch_loop():
    import watch
    time.sleep(3)
    while True:
        try:
            config = board_config()
            if config.get("watch"):
                every = max(1, int(config.get("watch_minutes") or 5)) * 60
                for project in projects():
                    last = watch.parse_time(watch.last_status(project).get("checked_at"))
                    if not last or (watch.utc_now() - last).total_seconds() >= every - 5:
                        watch_once(project)
        except Exception:
            pass
        time.sleep(20)


# ---- Connect: sign the background check in to the MCP servers the agents use (mcp.py) ----

CALLBACK = "http://127.0.0.1:%d/api/connect/callback" % PORT
PAGE = """<!doctype html><meta charset="utf-8"><title>Tickets board</title>
<body style="font: 16px system-ui; margin: 15vh auto; max-width: 30em; padding: 0 1em">
<h1 style="font-size: 20px">%s</h1><p>%s</p><p><a href="/#settings">Back to the board</a></p>"""


def page(title, text):
    text = text[:1].upper() + text[1:]
    return (PAGE % (title, text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))).encode()


def check_everything():
    for project in projects():
        threading.Thread(target=watch_once, args=(project,), daemon=True).start()


def connect(source):
    import mcp
    import watch
    if source == "linear":
        return {"open": mcp.start_sign_in("linear", mcp.LINEAR_URL, CALLBACK)}
    if source == "azure":
        waiting = [one for one in watch.azure_organizations() if not mcp.azure_connected(one)]
        if not waiting:
            return {"connected": True}

        def work():
            try:
                for organization in waiting:
                    mcp.azure_connect(organization)
                check_everything()
            except mcp.Failed:
                pass    # kept in mcp.TRYING, which the Settings page shows
        mcp.TRYING["azure"] = {"state": "connecting", "at": time.time()}
        threading.Thread(target=work, daemon=True).start()
        return {"started": True}
    raise ValueError("connect linear or azure")


def disconnect(source):
    import mcp
    import watch
    if source == "linear":
        mcp.forget("linear")
    elif source == "azure":
        for organization in watch.azure_organizations():
            mcp.azure_mark(organization, False)
        mcp.TRYING.pop("azure", None)
    else:
        raise ValueError("disconnect linear or azure")
    return {"disconnected": source}


class Board(BaseHTTPRequestHandler):
    server_version = "TicketsBoard/1"
    hosts = ("localhost:%d" % PORT, "127.0.0.1:%d" % PORT)

    def log_message(self, *args):
        return

    def send(self, status, body, kind="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def allowed(self):
        # Another site's page must not reach this server through the browser.
        if self.headers.get("Host") not in self.hosts:
            return False
        origin = self.headers.get("Origin")
        return origin is None or origin in ("http://" + host for host in self.hosts)

    def do_GET(self):
        if not self.allowed():
            return self.send(403, {"error": "forbidden"})
        url = urlparse(self.path)
        query = parse_qs(url.query)
        try:
            if url.path in ("/", "/index.html"):
                with open(os.path.join(HERE, "board", "index.html"), "rb") as handle:  # read each time, so an update shows on reload
                    return self.send(200, handle.read(), "text/html")
            if url.path == "/api/ping":
                with JOBS_LOCK:
                    refreshing = sorted(name for name, job in JOBS.items() if job["status"] == "running")
                return self.send(200, {"tickets_board": True, "refreshing": refreshing})
            if url.path == "/api/projects":
                return self.send(200, projects())
            if url.path == "/api/state":
                project = query.get("project", [""])[0]
                state = load(project)
                folders(project, state)
                attach_chats(project, state)
                state["now"] = now()
                state["starters"] = starters(board_config())
                state["watch"] = watch_summary(project)
                return self.send(200, state)
            if url.path == "/api/refresh":
                project = check_name(query.get("project", [""])[0])
                config = board_config()
                answer = dict(last_job(project))
                answer["next"] = {"agent": config["label"], "model": config.get("model") or "default",
                                  "effort": config.get("effort") or "default",
                                  "profile": config.get("profile_dir") or "default"}
                return self.send(200, answer)
            if url.path == "/api/settings":
                return self.send(200, settings(query.get("project", [""])[0]))
            if url.path == "/api/watch":
                import watch
                answer = watch_summary(check_name(query.get("project", [""])[0]))
                answer["ready"] = watch.readiness()
                return self.send(200, answer)
            if url.path == "/api/connect/callback":
                import mcp
                if query.get("error"):
                    return self.send(200, page("Linear was not connected", "The sign-in was cancelled or refused. Press Connect again to retry."), "text/html")
                try:
                    mcp.finish_sign_in(query.get("state", [""])[0], query.get("code", [""])[0])
                except mcp.Failed as error:
                    return self.send(400, page("Linear was not connected", "%s." % error), "text/html")
                check_everything()
                return self.send(200, page("Linear is connected", "The background check reads your tickets from now on. You can close this tab."), "text/html")
            if url.path == "/api/history":
                return self.send(200, history(query.get("project", [""])[0]))
        except ValueError as error:
            return self.send(400, {"error": str(error)})
        return self.send(404, {"error": "not found"})

    def do_POST(self):
        if not self.allowed() or self.headers.get("Origin") is None:
            return self.send(403, {"error": "forbidden"})
        path = urlparse(self.path).path
        if path not in ("/api/decide", "/api/refresh", "/api/refresh/cancel", "/api/settings", "/api/watch",
                        "/api/connect", "/api/disconnect"):
            return self.send(404, {"error": "not found"})
        if "application/json" not in (self.headers.get("Content-Type") or ""):
            return self.send(415, {"error": "send JSON"})
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length > 10000:
                return self.send(413, {"error": "too large"})
            body = json.loads(self.rfile.read(length) or b"{}")
            if path == "/api/settings":
                if not isinstance(body, dict):
                    raise ValueError("send an object")
                save_settings(body)
                return self.send(200, settings(body.get("project") or ""))
            if path in ("/api/connect", "/api/disconnect"):
                import mcp
                try:
                    return self.send(200, (connect if path == "/api/connect" else disconnect)(body.get("source")))
                except mcp.Failed as error:
                    return self.send(502, {"error": "Could not connect: %s" % error})
            if path == "/api/watch":
                project = check_name(body.get("project"))
                threading.Thread(target=watch_once, args=(project,), daemon=True).start()
                return self.send(200, {"started": True})
            if path == "/api/refresh":
                return self.send(200, start_refresh(body.get("project")))
            if path == "/api/refresh/cancel":
                job = JOBS.get(check_name(body.get("project")))
                if job:
                    stop_job(job, "cancelled")
                return self.send(200, job or {"status": "idle"})
            decisions = decide(body.get("project"), body.get("action"), body.get("key"),
                               body.get("until"), body.get("note"))
            return self.send(200, decisions)
        except (ValueError, TypeError) as error:
            return self.send(400, {"error": str(error)})


def running():
    try:
        with urllib.request.urlopen(URL + "/api/ping", timeout=1) as response:
            return json.load(response).get("tickets_board") is True
    except Exception:
        return False


def pid_file():
    return os.path.join(paths.CACHE, "board-%d.pid" % PORT)


def busy():
    """The projects a refresh is running for, asked of the board on this port."""
    try:
        with urllib.request.urlopen(URL + "/api/ping", timeout=2) as response:
            return list(json.load(response).get("refreshing") or [])
    except Exception:
        return []


def stop(force):
    """Stop the board on this port. Refuses while a refresh runs, since stopping would end it."""
    if not running():
        return {"board": URL, "running": False}
    refreshing = busy()
    if refreshing and not force:
        return {"error": "a refresh is running for %s; wait for it, or pass --force to end it" % ", ".join(refreshing)}
    import autostart
    kept = autostart.loaded(autostart.BOARD)
    try:
        with open(pid_file()) as handle:
            os.kill(int(handle.read().strip()), 15)
    except (OSError, ValueError):
        return {"error": "the board on %s was not started by this command; stop its process by hand" % URL}
    for _ in range(30):
        time.sleep(0.1)
        if not running():
            break
    if kept:
        # macOS keeps the board running, so stopping it is a restart.
        for _ in range(150):
            if running():
                break
            time.sleep(0.1)
        return {"board": URL, "running": running(), "restarted": True,
                "note": "autostart is on, so macOS started the board again; `tickets autostart off` stops it for good"}
    return {"board": URL, "running": running()}


def serve(ensure):
    if not ensure:
        server = ThreadingHTTPServer(("127.0.0.1", PORT), Board)
        os.makedirs(paths.CACHE, exist_ok=True)
        with open(pid_file(), "w") as handle:
            handle.write(str(os.getpid()))
        threading.Thread(target=watch_loop, daemon=True).start()
        server.serve_forever()
        return None
    if not running():
        subprocess.Popen([sys.executable, os.path.abspath(__file__), "serve"],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
        for _ in range(30):
            time.sleep(0.1)
            if running():
                break
        else:
            return {"error": "the board did not start; is port %d taken?" % PORT}
    return {"board": URL, "running": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("show").add_argument("--project", required=True)
    saver = sub.add_parser("save")
    saver.add_argument("--project", required=True)
    saver.add_argument("--file", help="the run's JSON file; standard input when left out")
    for name in ("dismiss", "restore", "snooze", "wake"):
        one = sub.add_parser(name)
        one.add_argument("--project", required=True)
        one.add_argument("key")
        one.add_argument("--until")
        one.add_argument("--note")
    sub.add_parser("serve").add_argument("--ensure", action="store_true")
    sub.add_parser("stop").add_argument("--force", action="store_true")
    args = parser.parse_args()
    try:
        if args.command == "show":
            result = show(args.project)
        elif args.command == "save":
            if args.file:
                with open(args.file) as handle:
                    result = save(args.project, json.load(handle))
            else:
                result = save(args.project, json.load(sys.stdin))
        elif args.command == "serve":
            result = serve(args.ensure)
        elif args.command == "stop":
            result = stop(args.force)
        else:
            result = decide(args.project, args.command, args.key, args.until, args.note)
    except ValueError as error:
        sys.exit("error: %s" % error)
    if result is not None:
        print(json.dumps(result, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
