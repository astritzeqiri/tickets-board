#!/usr/bin/env python3
"""Ticket state and the local board for the ticket check.

One state file per project sits in the settings folder (~/.config/tickets-board/state-<project>.json),
with a history file next to it (history-<project>.jsonl, one line per change).

  tickets state show    --project acme            what the last run saw, for the next run
  tickets state show    --project acme --full     the whole saved run, as a report reads it; --ticket ABC-1 for one
  tickets state save    --project acme < run.json store a run, keeping the user's decisions
  tickets state dismiss --project acme KEY [--note "why"] [--until new]   (--until new: back once something new is yours)
  tickets state restore --project acme KEY
  tickets state snooze  --project acme ABC-1 --until 2027-01-05
  tickets state wake    --project acme ABC-1
  tickets board                                    start the board if it is not running
  tickets stop                                     stop it

The board's Check with agent button runs the check headless with the agent board.json names (Claude Code,
Codex, or any command line). That run may only read, and write its result.

The board is served on http://localhost:4777 (TICKETS_BOARD_PORT changes it), and on a Mac also
on http://tickets.local (localname.py). It
listens on this machine only, and it changes nothing but the decisions in a state file.
"""
import argparse
import datetime
import glob
import hashlib
import json
import os
import re
import shutil
import signal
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
import localname  # noqa: E402
from version import VERSION as RUNNING_VERSION  # noqa: E402  the version this board runs; the one on disk can be newer

HERE = os.path.dirname(os.path.realpath(__file__))
PORT = int(os.environ.get("TICKETS_BOARD_PORT", "4777"))
NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")
URL = "http://localhost:%d" % PORT     # always works; what this code itself asks
LOCAL_NAME = localname.chosen(PORT)     # tickets.local on a Mac
NAMED = {"address": None, "pending": False}  # in the board's own process: the address with that name, once it answers
# The board's own addresses: /settings for all projects, and /<project>, /<project>/history, /<project>/settings.
PAGE_PATH = re.compile(r"^/(?!api/)(settings|[a-z0-9][a-z0-9_-]{0,40}(/(history|settings|[A-Za-z][A-Za-z0-9]*-\d+(/chat)?))?)/?$")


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
            "decisions": {"dismissed": {}, "snoozed": {}, "added": {}}}


def load(project):
    path = state_path(project)
    if not os.path.exists(path):
        return empty(project)
    with open(path) as handle:
        state = json.load(handle)
    decisions = state.setdefault("decisions", {})
    decisions.setdefault("dismissed", {})
    decisions.setdefault("snoozed", {})
    decisions.setdefault("added", {})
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


def history_page(project, before=None, after=None, limit=50):
    """One page of the history, newest first, for the board's endless list. Each row carries `n`, its line
    in the file, which never changes because the file is only appended to. `before` gives the page older
    than that line; `after` gives every row newer than it (at most 500), for the rows added since."""
    path = history_path(project)
    lines = []
    if os.path.exists(path):
        with open(path) as handle:
            lines = handle.readlines()
    if after is not None:
        start, end = max(after + 1, len(lines) - 500), len(lines)
    else:
        end = len(lines) if before is None else max(0, min(before, len(lines)))
        start = max(0, end - limit)
    rows = []
    for n in range(end - 1, start - 1, -1):
        try:
            row = json.loads(lines[n])
        except ValueError:
            continue
        row["n"] = n
        rows.append(row)
    return {"rows": rows, "more": after is None and start > 0}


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
            # A ticket you added by hand that closed and has now left the board is not asked about any more.
            if before.get("move") == "done" and ticket_id in state["decisions"]["added"]:
                del state["decisions"]["added"][ticket_id]
                changes.append((ticket_id, "no longer added by hand: it is closed"))

    for item in run.get("mismatches") or []:
        if not item.get("key"):
            digest = hashlib.sha1(item.get("text", "").encode()).hexdigest()[:8]
            item["key"] = "%s:%s" % (item.get("ticket") or "none", digest)
        state["mismatches"].append(item)

    back = lift_dismissals(state)
    changes += [(ticket_id, "Back on the board: something new is yours to act on") for ticket_id in back]

    for ticket_id, change in changes:
        log(project, at, ticket_id, change)
    write(project, state)
    if not first_run:
        notify(project, back_with_you(old, state, back))
    return {"saved": state_path(project), "at": at, "previous_at": state["previous_at"],
            "tickets": len(state["tickets"]), "changes": ["%s: %s" % pair for pair in changes],
            "board": "%s/%s" % (address(), project)}


# ---- Notices: what the menu bar icon shows as a macOS notification ----
# One line per notice in notices.jsonl in the cache folder, each with its own number `n`. The board hands the
# newest to the icon on every ping; the icon shows the ones numbered past the last it saw.

def notices_path():
    return os.path.join(paths.CACHE, "notices.jsonl")


def lift_dismissals(state):
    """A ticket dismissed until something new (`dismiss --until new`) comes back when a refresh changed its card after
    the dismissal and the move is yours: a new comment that asks you, a review, a mention. One that only changes
    while someone else has the move, or closes, stays away. Returns the tickets brought back."""
    dismissed = state["decisions"]["dismissed"]
    back = []
    for key, one in list(dismissed.items()):
        ticket = state["tickets"].get(key)
        if not isinstance(one, dict) or one.get("until") != "new" or not ticket:
            continue
        if ticket.get("move") == "mine" and (ticket.get("changed_at") or "") > (one.get("at") or ""):
            del dismissed[key]
            back.append(key)
    return back


def back_with_you(old, state, back=()):
    """The tickets this save put back in your hands: someone else had the move and now you do, a ticket
    of yours appeared that is yours to act on, or a dismissed ticket came back (`back`). A snoozed or
    dismissed ticket stays quiet."""
    today = now()[:10]
    snoozed = (state.get("decisions") or {}).get("snoozed") or {}
    dismissed = (state.get("decisions") or {}).get("dismissed") or {}
    found = []
    for ticket_id, ticket in sorted(state["tickets"].items()):
        if (ticket.get("move") != "mine" or ticket.get("mine") is False or snoozed.get(ticket_id, "") > today
                or ticket_id in dismissed):
            continue
        before = old["tickets"].get(ticket_id)
        if ticket_id in back:
            found.append({"ticket": ticket_id, "title": "%s is back with you" % ticket_id,
                          "text": (ticket.get("title") or "") + "\nYou had dismissed it; something new needs you.",
                          "next": ticket.get("next") or ticket.get("last") or ""})
        elif before and before.get("move") == "theirs":
            was = before.get("waiting_on")
            found.append({"ticket": ticket_id, "title": "%s is back with you" % ticket_id,
                          "text": (ticket.get("title") or "") + ("\nIt was waiting on %s." % was if was else ""),
                          "next": ticket.get("next") or ticket.get("last") or ""})
        elif before is None:
            found.append({"ticket": ticket_id, "title": "%s is new and yours to act on" % ticket_id,
                          "text": ticket.get("title") or "", "next": ticket.get("next") or ticket.get("last") or ""})
    return found


def notify(project, found):
    """Keep the notices for the menu bar icon. More than three at once become one, so a first check of
    a new source does not fill the screen."""
    if not found:
        return
    if len(found) > 3:
        found = [{"ticket": None, "title": "%d tickets are back with you" % len(found),
                  "text": ", ".join(one["ticket"] for one in found), "next": ""}]
    path = notices_path()
    rows = []
    try:
        with open(path) as handle:
            rows = [json.loads(line) for line in handle if line.strip()]
    except (OSError, ValueError):
        rows = []
    last = rows[-1]["n"] if rows and isinstance(rows[-1].get("n"), int) else 0
    at = now()
    for one in found:
        last += 1
        line = {"n": last, "at": at, "project": project, "url": "%s/%s" % (address(), project)}
        line.update(one)
        if line["next"]:
            line["text"] = (line["text"] + "\n" + line["next"]).strip()
        del line["next"]
        rows.append(line)
    os.makedirs(paths.CACHE, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as handle:
        for row in rows[-100:]:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def latest_notices(limit=10):
    """The newest notices, oldest first, for /api/ping."""
    try:
        with open(notices_path()) as handle:
            lines = handle.readlines()[-limit:]
    except OSError:
        return []
    rows = []
    for line in lines:
        try:
            rows.append(json.loads(line))
        except ValueError:
            pass
    return rows


def show(project, full=False, ticket=None):
    """What the next run needs: the last run's facts per ticket, and the user's decisions.
    With `full`, the whole saved run as a report reads it: every ticket's card, the focus, the mismatches
    (dismissed ones marked), what could not be checked, and the history. With `ticket`, only that one."""
    state = load(project)
    today = now()[:10]
    snoozed = {key: until for key, until in state["decisions"]["snoozed"].items() if until > today}
    if not full:
        keep = ("stage", "move", "waiting_on", "waiting_since", "parent", "seen", "first_seen", "created")
        tickets = {}
        for ticket_id, one in state["tickets"].items():
            tickets[ticket_id] = {key: one[key] for key in keep if one.get(key) is not None}
        return {"project": project, "at": state.get("at"), "tickets": tickets,
                "dismissed": state["decisions"]["dismissed"], "snoozed": snoozed}
    if ticket:
        ticket = ticket.upper()
        wanted = {ticket_id for ticket_id, one in state["tickets"].items() if ticket_id == ticket or one.get("parent") == ticket}
        if ticket not in state["tickets"]:
            raise ValueError("%s is not in the saved run for %s" % (ticket, project))
    else:
        wanted = set(state["tickets"])
    tickets = {ticket_id: {key: value for key, value in one.items() if key not in ("facts", "seen", "rule")}
               for ticket_id, one in state["tickets"].items() if ticket_id in wanted}
    for ticket_id, one in tickets.items():
        if ticket_id in snoozed:
            one["snoozed_until"] = snoozed[ticket_id]
    dismissed = state["decisions"]["dismissed"]
    mismatches = [dict(one, dismissed=True) if one.get("key") in dismissed else dict(one)
                  for one in state.get("mismatches") or [] if one.get("ticket") in wanted]
    rows = [row for row in history(project, 1000) if row.get("ticket") in wanted][:40 if ticket else 60]
    return {"project": project, "at": state.get("at"), "previous_at": state.get("previous_at"), "folder": state.get("folder"),
            "focus": [one for one in state.get("focus") or [] if one.get("ticket") in wanted],
            "tickets": tickets, "mismatches": mismatches, "could_not_check": state.get("could_not_check") or [],
            "history": rows}


TICKET_ID = re.compile(r"^[A-Z][A-Z0-9]{0,9}-\d{1,7}$")


def added_id(project, key):
    """A ticket id to add by hand, upper case, or a ValueError that says what is wrong with it."""
    ticket_id = key.strip().upper()
    if not TICKET_ID.match(ticket_id):
        raise ValueError("%s is not a ticket id; write it like ABC-1" % key.strip())
    prefixes = [prefix.upper() for prefix in project_entry(project).get("ticket_prefixes") or []]
    if prefixes and ticket_id.split("-")[0] not in prefixes:
        raise ValueError("%s is not one of this project's prefixes (%s)" % (ticket_id.split("-")[0], ", ".join(prefixes)))
    return ticket_id


def decide(project, action, key, until=None, note=None):
    if not isinstance(key, str) or not key or len(key) > 200:
        raise ValueError("bad key")
    state = load(project)
    decisions = state["decisions"]
    if action in ("add", "drop"):
        key = added_id(project, key)
    if note is not None and (not isinstance(note, str) or len(note) > 2000):
        raise ValueError("a note is text of at most 2000 characters")
    if action == "add":
        # A ticket you follow by hand: each refresh reads it, whoever it is assigned to. Adding it again changes its note.
        was = decisions["added"].get(key) or {}
        decisions["added"][key] = {"at": was.get("at") or now(), "note": (note if note is not None else was.get("note") or "").strip()}
        # Dismissed or snoozed before, it is wanted now.
        decisions["dismissed"].pop(key, None)
        decisions["snoozed"].pop(key, None)
    elif action == "drop":
        decisions["added"].pop(key, None)
    elif action == "dismiss":
        decisions["dismissed"][key] = {"at": now(), "note": note or ""}
        if until == "new":
            # A ticket dismissed for now: a refresh brings it back once its card changes and the move is yours again.
            decisions["dismissed"][key]["until"] = "new"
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
    said = {"add": "added by hand", "drop": "no longer added by hand"}.get(action, action)
    log(project, now(), key, said + (" until %s" % until if until else ""))
    return decisions


def folders(project, state):
    """Where a new chat about each ticket should start: its repository, else its family's, else where the run was made."""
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
    tickets = state["tickets"]

    def own(ticket):
        repo = ticket.get("repo")
        path = os.path.join(root, repo) if root and isinstance(repo, str) and NAME.match(repo.lower()) else None
        return path if path and os.path.isdir(path) else None

    found = {key: own(ticket) for key, ticket in tickets.items()}
    parent = {key: ticket.get("parent") if isinstance(ticket.get("parent"), str) else None for key, ticket in tickets.items()}
    # A ticket with no branch or pull request has no repository of its own. It starts where its family
    # works: a parent in the repository most of its sub-issues are in, a sub-issue in its parent's.
    below = {}
    for key, path in found.items():
        if path and parent[key] in tickets:
            below.setdefault(parent[key], []).append(path)
    for key, theirs in below.items():
        found[key] = found[key] or max(theirs, key=theirs.count)
    # In a project that is one repository there is nowhere else to start.
    single = bool(root) and os.path.exists(os.path.join(root, ".git"))
    for key, ticket in tickets.items():
        known = found[key] or found.get(parent[key])
        ticket["folder"] = known or fallback
        # When nothing says where the work is, the New session menu asks.
        ticket["folder_known"] = bool(known) or single


CHATS = {}


def attach_chats(project, state):
    """Each ticket's chats, read from the agents' saved sessions and kept for half a minute. What each chat is
    doing now (running, asking, idle) is read every time: it is a few small files, and it changes by the second."""
    kept = CHATS.get(project)
    if not kept or time.time() - kept[0] > 30:
        try:
            kept = (time.time(), chat_finder.scan_project(project))
        except Exception as error:
            kept = (time.time(), {"chats": {}, "sources": {"all": "could not read: %s" % error}})
        CHATS[project] = kept
    try:
        found = chat_finder.settle(kept[1], kept[0])
    except Exception as error:
        found = {"chats": {}, "sources": {"all": "could not read: %s" % error}}
    for ticket_id, ticket in state["tickets"].items():
        rows = list(found["chats"].get(ticket_id, []))
        saved = ticket.get("chat") or {}
        # A link an agent saved with the run is kept when the finder has nothing for the ticket.
        if not rows and isinstance(saved.get("link"), str):
            rows = [{"agent": "claude", "title": saved.get("title") or ticket_id, "link": saved["link"], "by": "saved"}]
        ticket["chats"] = rows
    state["chat_sources"] = found["sources"]
    state["places"] = found.get("places")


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


# The one line of could_not_check that is a note, not a failure: watch.py's count of old branches and plans left out.
LEFT_OUT = re.compile(r"^\d+ old branch(es)? or plans? here, untouched for a month, left out\.$")


def overview():
    """Every project for the board's main page: the ones in the projects file and the ones with a saved run,
    each with how its tickets stand in its last run."""
    try:
        with open(paths.projects_file()) as handle:
            configured = json.load(handle).get("projects") or {}
    except (OSError, ValueError, AttributeError):
        configured = {}
    names = ordered(set(name for name in configured if isinstance(name, str) and NAME.match(name)) | set(projects()))
    today = now()[:10]
    with JOBS_LOCK:
        refreshing = set(name for name, job in JOBS.items() if job["status"] == "running")
    rows = []
    for name in names:
        setup = configured.get(name) if isinstance(configured.get(name), dict) else {}
        state = load(name)
        tickets = state.get("tickets") or {}
        asleep = set(key for key, until in state["decisions"]["snoozed"].items() if until > today and key in tickets)
        asleep |= set(key for key in state["decisions"]["dismissed"] if key in tickets)     # a ticket dismissed whole
        counts = {"mine": 0, "theirs": 0, "not_started": 0, "done": 0}
        # A family stays in its column while a chat works on it, and goes to "Your move" while a chat asks you
        # something, as on the board. The chats at work are counted too, for the tile's note. They are read the way
        # the board reads them, and kept for half a minute.
        try:
            attach_chats(name, state)
        except Exception:
            pass
        def chat_in(ticket, states):
            return ticket.get("move") != "done" and any(
                chat.get("state") in states and chat.get("by") != "branch" and not chat.get("archived")
                for chat in ticket.get("chats") or [])
        working = 0
        for key, ticket in tickets.items():
            # A sub-issue of someone else's, or a closed one, is counted under its parent on the board, so it is left
            # out here too. An open one of yours has its own card there, so it is counted as itself.
            def nested(one):
                return one.get("parent") in tickets and (one.get("mine") is False or one.get("move") == "done")
            if key in asleep or nested(ticket):
                continue
            family = [ticket] + [one for one in tickets.values() if one.get("parent") == key and nested(one)]
            if any(chat_in(one, ("running", "asking", "reply")) for one in family):
                working += 1
            if any(chat_in(one, ("asking", "reply")) for one in family):
                counts["mine"] += 1
            elif ticket.get("move") in counts:
                counts[ticket["move"]] += 1
        dismissed = state["decisions"]["dismissed"]
        rows.append({
            "name": name,
            "configured": name in configured,
            "prefixes": [one for one in setup.get("ticket_prefixes") or [] if isinstance(one, str)],
            "tracker": tracker(setup) if name in configured else None,
            "sources": {"github": len(setup.get("github_owners") or []), "azure": len(setup.get("azure_devops") or [])},
            "at": state.get("at"),
            "counts": counts,
            "working": working,
            "snoozed": len(asleep),
            "mismatches": len([one for one in state.get("mismatches") or [] if one.get("key") not in dismissed]),
            # The note of old branches and plans left out on purpose is not a source that failed.
            "could_not_check": len([line for line in state.get("could_not_check") or [] if not LEFT_OUT.match(line)]),
            "running": name in refreshing or name in WATCHING,
        })
    return {"now": now(), "projects": rows}


# ---- Check with agent: the board's button runs the ticket check with an agent's command line, headless ----

RUNS = paths.CACHE
JOBS = {}
JOBS_LOCK = threading.Lock()
SKILL = os.path.join(paths.REPO, "skills", "tickets", "SKILL.md")
DEFAULTS = {"agent": "claude", "binary": None, "command": None, "model": None, "effort": None,
            "profile_dir": None, "timeout_minutes": 25,
            "new_chat": None, "default_chat": None, "chat_links": "auto", "watch": False, "watch_minutes": 2}
AGENTS = {"claude": "Claude Code", "codex": "Codex"}


def board_config(project=None):
    """board.json in the settings folder says which agent the Check with agent button runs, and how. With a project,
    the values that project sets for itself in the projects file ("settings") are laid over it."""
    config = dict(DEFAULTS)
    given = read_settings()
    # Names from before other agents could be used.
    if "claude" in given:
        given.setdefault("binary", given.pop("claude"))
    if "config_dir" in given:
        given.setdefault("profile_dir", given.pop("config_dir"))
    config.update(given)
    own = project_overrides(project) if project else {}
    if own.get("agent") and own["agent"] != config["agent"] and not config.get("command"):
        # A project that runs the other agent takes that agent's program, profile, model and effort as saved globally.
        kept = (config.get("per_agent") or {}).get(own["agent"]) or {}
        for key in PER_AGENT:
            config[key] = kept.get(key)
        config["agent"] = own["agent"]
    config.update({key: value for key, value in own.items() if key != "agent"})
    if config.get("command"):
        config["agent"] = given.get("agent") or "custom"
    config["label"] = AGENTS.get(config["agent"], config["agent"])
    return config


# ---- The projects file, and what one project sets for itself ----

# What a project may set for itself instead of using what board.json says for every project.
PROJECT_KEYS = ("watch", "watch_minutes", "agent", "model", "effort", "timeout_minutes",
                "default_chat")
# The ticket tracker a project reads. A project that names none reads Linear, as every project did before.
TRACKERS = {"linear": "Linear", "jira": "Jira"}


def read_projects():
    """The whole projects file, or {} when there is none. A file that is not JSON is an error, not an empty file."""
    try:
        with open(paths.projects_file(), encoding="utf-8") as handle:
            document = json.load(handle)
    except OSError:
        return {}
    if not isinstance(document, dict):
        raise ValueError("%s does not hold an object" % paths.projects_file())
    return document


def project_entry(project):
    try:
        entry = (read_projects().get("projects") or {}).get(project)
    except ValueError:
        return {}
    return entry if isinstance(entry, dict) else {}


def project_overrides(project):
    own = project_entry(project).get("settings")
    if not isinstance(own, dict):
        return {}
    clean = {}
    for key in PROJECT_KEYS:
        if key in own and own[key] is not None:
            try:
                clean[key] = checked(key, own[key])
            except ValueError:
                pass        # a value edited by hand that does not pass is left out, so the global one counts
    return clean


def tracker(entry):
    return entry.get("tracker") if entry.get("tracker") in TRACKERS else "linear"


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
    """All the page shows: the check agent, the chat sources, the projects and where things are.
    `refresh` is what every project uses. With a project, `project` adds what that project reads,
    what it sets for itself (`own`) and what it ends up with (`refresh` and `watch` there)."""
    config = board_config()
    binary = os.path.expanduser(config.get("binary") or (config["command"][0] if config.get("command") else config["agent"]))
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
            "agents": [{"id": name, "label": label, "installed": bool(shutil.which(name))} for name, label in AGENTS.items()],
            "efforts": list(EFFORTS),
            "last": {key: job.get(key) for key in ("status", "started", "finished", "tokens", "cost_usd", "model", "effort", "agent", "mode", "auto") if job.get(key) is not None},
        },
        "chats": {
            "new_chat": config.get("new_chat") if isinstance(config.get("new_chat"), list) else None,
            "starters": [dict(one, shown=one in starters(config)) for one in STARTERS],
            "default_chat": default_chat(config),
            "claude_app_dirs": config.get("claude_app_dirs") or [],
            "sources": found[1]["sources"] if found else {},
        },
        "project": project_settings(project, known) if project else None,
        "watch": {"on": bool(config.get("watch")), "every_minutes": int(config.get("watch_minutes") or 2)},
        "updates": config.get("updates") if config.get("updates") in ("notify", "auto", "off") else "notify",
        "version": RUNNING_VERSION,
        "trackers": [{"id": key, "label": label} for key, label in TRACKERS.items()],
        "projects": [{"name": name, "root": one.get("root"), "ticket_prefixes": one.get("ticket_prefixes") or [], "tracker": tracker(one), "jira_site": (one.get("jira") or {}).get("site") or "", "own": project_overrides(name),
                      "azure_devops": ["%s/%s" % (entry.get("project"), entry.get("repository")) for entry in one.get("azure_devops") or []],
                      "github_owners": one.get("github_owners") or []} for name, one in sorted(known.items())],
        "usage": usage_summary(),
        "places": {"code": paths.REPO, "settings": paths.HOME, "projects": paths.projects_file(), "cache": paths.CACHE},
    }


def project_settings(project, known):
    check_name(project)
    entry = known.get(project) if isinstance(known.get(project), dict) else None
    if entry is None:
        return {"name": project, "configured": False}
    config = board_config(project)
    binary = os.path.expanduser(config.get("binary") or (config["command"][0] if config.get("command") else config["agent"]))
    return {
        "name": project, "configured": True, "root": entry.get("root"), "tracker": tracker(entry),
        "jira_site": (entry.get("jira") or {}).get("site") or "",
        "ticket_prefixes": entry.get("ticket_prefixes") or [],
        "azure_devops": [{"project": one.get("project") or "", "repository": one.get("repository") or ""}
                         for one in entry.get("azure_devops") or [] if isinstance(one, dict)],
        "github_owners": entry.get("github_owners") or [],
        "deploy_branches": entry.get("deploy_branches") or {},
        "own": project_overrides(project),
        "refresh": {"agent": config["agent"], "label": config["label"], "model": config.get("model") or "",
                    "effort": config.get("effort") or "", "timeout_minutes": config.get("timeout_minutes") or 25,
                    "program": shutil.which(binary) or binary, "found": bool(shutil.which(binary))},
        "watch": {"on": bool(config.get("watch")), "every_minutes": int(config.get("watch_minutes") or 2)},
    }


def checked(key, value):
    """One setting's value, checked. Raises ValueError with what is wrong."""
    if key == "agent":
        if value not in AGENTS:
            raise ValueError("agent must be one of: %s" % ", ".join(AGENTS))
        return value
    if key == "model":
        model = value or ""
        if not isinstance(model, str) or not re.match(r"^[A-Za-z0-9._:\[\]/-]{0,80}$", model):
            raise ValueError("the model name has characters a model name does not use")
        return model or None
    if key == "effort":
        if (value or "") not in EFFORTS:
            raise ValueError("effort must be low, medium, high or empty")
        return value or None
    if key == "timeout_minutes":
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 1 <= value <= 120:
            raise ValueError("the time limit must be 1 to 120 minutes")
        return int(value)
    if key == "watch":
        if not isinstance(value, bool):
            raise ValueError("watch is on or off")
        return value
    if key == "watch_minutes":
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 1 <= value <= 720:
            raise ValueError("the automatic refresh runs every 1 to 720 minutes")
        return int(value)
    if key == "default_chat":
        if value not in [one["id"] for one in STARTERS]:
            raise ValueError("default_chat is one of: %s" % ", ".join(one["id"] for one in STARTERS))
        return value
    raise ValueError("%s is not a setting" % key)


def save_settings(body):
    """Change the values the page may change for every project. Each one is checked; anything else in the request is ignored."""
    given = read_settings()
    if "claude" in given:
        given.setdefault("binary", given.pop("claude"))
    if "config_dir" in given:
        given.setdefault("profile_dir", given.pop("config_dir"))
    if "agent" in body and not given.get("command"):
        agent = checked("agent", body["agent"])
        before = given.get("agent") or "claude"
        if agent != before:
            # A program path, profile and model belong to one agent: keep them aside and bring the other's back.
            kept = given.setdefault("per_agent", {})
            kept[before] = {key: given.pop(key) for key in PER_AGENT if key in given}
            given.update(kept.pop(agent, {}))
            given["agent"] = agent
    for key in ("model", "effort", "timeout_minutes", "watch", "watch_minutes"):
        if key in body:
            given[key] = checked(key, body[key])
    if "updates" in body:
        import update
        if body["updates"] not in update.MODES:
            raise ValueError("updates is one of: %s" % ", ".join(update.MODES))
        given["updates"] = body["updates"]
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


PREFIX = re.compile(r"^[A-Z][A-Z0-9]*$")
AZURE_PART = re.compile(r"^[^/\\?#%\x00-\x1f]{1,100}$")
OWNER = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")


def save_project(body):
    """Change what one project reads and the settings it keeps for itself. Every other key in its entry
    (its folder, deploy branches, anything added by hand) is kept as it is."""
    name = check_name(body.get("project"))
    document = read_projects()
    entry = (document.get("projects") or {}).get(name)
    if not isinstance(entry, dict):
        raise ValueError("%s is not in the projects file; set it up with the tickets-setup skill first" % name)
    import watch
    if "tracker" in body:
        if body["tracker"] not in TRACKERS:
            raise ValueError("the tracker is one of: %s" % ", ".join(TRACKERS))
        entry["tracker"] = body["tracker"]
    if "jira_site" in body:
        if body["jira_site"]:
            site = watch.jira_site(body["jira_site"]) if isinstance(body["jira_site"], str) else None
            if not site:
                raise ValueError("a Jira site is its address, such as acme.atlassian.net")
            entry["jira"] = dict(entry.get("jira") if isinstance(entry.get("jira"), dict) else {}, site=site)
        else:
            entry.pop("jira", None)
    if entry.get("tracker") == "jira" and not watch.jira_site((entry.get("jira") or {}).get("site")):
        raise ValueError("a project that reads Jira needs its Jira site, such as acme.atlassian.net")
    if "ticket_prefixes" in body:
        prefixes = body["ticket_prefixes"]
        if not isinstance(prefixes, list) or len(prefixes) > 20 or not all(isinstance(one, str) and PREFIX.match(one.strip().upper()) for one in prefixes):
            raise ValueError("a ticket prefix is capital letters and digits, starting with a letter, such as ABC")
        entry["ticket_prefixes"] = list(dict.fromkeys(one.strip().upper() for one in prefixes))
    if "azure_devops" in body:
        listed = body["azure_devops"]
        if not isinstance(listed, list) or len(listed) > 50:
            raise ValueError("azure_devops is a list of project and repository pairs")
        clean = []
        for one in listed:
            if not isinstance(one, dict) or not all(isinstance(one.get(key), str) and AZURE_PART.match(one[key].strip()) for key in ("project", "repository")):
                raise ValueError("each Azure DevOps entry names a project and a repository, such as Web/api")
            pair = {"project": one["project"].strip(), "repository": one["repository"].strip()}
            # An organization set by hand on an entry is kept; the board does not edit it.
            before = next((old for old in entry.get("azure_devops") or [] if isinstance(old, dict)
                           and old.get("project") == pair["project"] and old.get("repository") == pair["repository"]), {})
            if pair not in clean:
                clean.append(dict(before, **pair))
        entry["azure_devops"] = clean
    if "talk_off" in body:
        off = body["talk_off"]
        if not isinstance(off, list) or not all(one in watch.TALKERS for one in off):
            raise ValueError("talk_off lists what this project does not search: %s" % ", ".join(watch.TALKERS))
        if off:
            entry["talk_off"] = sorted(set(off))
        else:
            entry.pop("talk_off", None)
    if "github_owners" in body:
        owners = body["github_owners"]
        if not isinstance(owners, list) or len(owners) > 20 or not all(isinstance(one, str) and OWNER.match(one.strip()) for one in owners):
            raise ValueError("a GitHub owner is a user or organization name, such as acme-inc")
        entry["github_owners"] = list(dict.fromkeys(one.strip() for one in owners))
    if "settings" in body:
        wanted = body["settings"]
        if not isinstance(wanted, dict):
            raise ValueError("settings is an object")
        own = entry.get("settings") if isinstance(entry.get("settings"), dict) else {}
        for key, value in wanted.items():
            if key not in PROJECT_KEYS:
                raise ValueError("%s cannot be set for one project" % key)
            if value is None:
                own.pop(key, None)      # back to what every project uses
            else:
                own[key] = checked(key, value)
        if own:
            entry["settings"] = own
        else:
            entry.pop("settings", None)
    tmp = paths.projects_file() + ".tmp"
    os.makedirs(os.path.dirname(tmp), exist_ok=True)
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(document, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    os.replace(tmp, paths.projects_file())
    return True


def write_settings(given):
    os.makedirs(paths.HOME, exist_ok=True)
    tmp = settings_file() + ".tmp"
    with open(tmp, "w") as handle:
        json.dump(given, handle, indent=1, ensure_ascii=False)
        handle.write("\n")
    os.replace(tmp, settings_file())


def save_order(order):
    """The order the main page lists the projects in, kept in board.json. A project left out goes after these,
    by name, as before."""
    if not isinstance(order, list) or len(order) > 500 or not all(isinstance(name, str) and NAME.match(name) for name in order):
        raise ValueError("order is a list of project names")
    given = read_settings()
    given["project_order"] = list(dict.fromkeys(order))
    write_settings(given)
    return True


def ordered(names):
    """The project names in the order saved for the main page, the rest after them by name."""
    saved = read_settings().get("project_order")
    saved = [name for name in saved if isinstance(name, str)] if isinstance(saved, list) else []
    place = {name: at for at, name in enumerate(saved)}
    return sorted(names, key=lambda name: (place.get(name, len(place)), name))


# The cache files a project's refresh leaves, by prefix: "<prefix><project>.json". Spelled out, not matched by a
# pattern, so a project whose name ends in another's never takes the other's files with it.
CACHE_PREFIXES = ("git-", "job-", "run-", "linear-", "watch-", "slack-", "slack-asks-", "wispr-")


def project_files(project):
    """Every file on this machine that belongs to one project, saved runs first, then the cache."""
    found = [state_path(project), history_path(project), asks_path(project)]
    try:
        found += sorted(os.path.join(paths.HOME, name) for name in os.listdir(paths.HOME)
                        if name.startswith("act-%s-" % project) and re.match(r"^act-%s-[A-Z][A-Z0-9]*-\d+\.json$" % re.escape(project), name))
    except OSError:
        pass
    found += [os.path.join(paths.CACHE, "%s%s.json" % (prefix, project)) for prefix in CACHE_PREFIXES]
    return [path for path in found if os.path.isfile(path)]


OWN_SIGN_INS = {"linear": "Linear", "azure": "Azure DevOps", "slack": "Slack", "github": "GitHub", "jira": "Jira", "wispr": "Wispr Flow"}


def own_saved(watch, source, project):
    try:
        return watch.own_saved(source, project)
    except Exception:
        return False


def removal(project):
    """What deleting a project takes away, for the page to show before it asks: its entry in the projects file,
    its saved run (tickets, snoozes, dismissals and notes), its history, its own sign-ins and the files they live in.
    The repositories and the tickets in the tracker are not touched."""
    check_name(project)
    import watch
    entry = project_entry(project)
    state = load(project)
    try:
        with open(history_path(project)) as handle:
            changes = sum(1 for _ in handle)
    except OSError:
        changes = 0
    decisions = state.get("decisions") or {}
    with JOBS_LOCK:
        busy = (JOBS.get(project) or {}).get("status") == "running"
    return {
        "project": project,
        "configured": bool(entry),
        "root": entry.get("root"),
        "at": state.get("at"),
        "tickets": len(state.get("tickets") or {}),
        "changes": changes,
        "snoozed": len(decisions.get("snoozed") or {}),
        "dismissed": len(decisions.get("dismissed") or {}),
        "own_settings": sorted((entry.get("settings") or {}).keys()) if isinstance(entry.get("settings"), dict) else [],
        "own_sign_ins": [OWN_SIGN_INS.get(source, source) for source in watch.OWN_NAMES if own_saved(watch, source, project)],
        "files": project_files(project),
        "busy": busy or project in WATCHING,
    }


def remove_project(project, confirm):
    """Delete one project from this machine: its entry in the projects file, its saved runs and history, its cache
    and its own sign-ins. `confirm` must be the project's name, typed. Its repositories and tickets are not touched."""
    check_name(project)
    if confirm != project:
        raise ValueError("type the project's name, %s, to delete it" % project)
    import mcp
    import watch
    found = removal(project)
    if found["busy"]:
        raise ValueError("%s is refreshing now; wait for it to finish, or cancel it, then delete it" % project)
    document = read_projects()
    if project in (document.get("projects") or {}):
        del document["projects"][project]
        tmp = paths.projects_file() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(document, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(tmp, paths.projects_file())
    for source in watch.OWN_NAMES:
        try:
            mcp.forget(watch.own_name(source, project))
        except Exception:
            pass
    for path in found["files"]:
        try:
            os.remove(path)
        except OSError:
            pass
    given = read_settings()
    if isinstance(given.get("project_order"), list) and project in given["project_order"]:
        given["project_order"] = [name for name in given["project_order"] if name != project]
        write_settings(given)
    CHATS.pop(project, None)
    JOBS.pop(project, None)
    return {"removed": project}


# What the board's New session menu can start a ticket's chat with. An app is opened by its own link,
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
    """The New session menu: what "new_chat" in board.json lists, else what is installed on this machine."""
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


def default_chat(config):
    """The agent the New session button starts by itself: "default_chat" where the menu offers it, else the menu's first."""
    offered = [one["id"] for one in starters(config)]
    wanted = config.get("default_chat")
    return wanted if wanted in offered else (offered[0] if offered else None)


def rule_path(path):
    """A folder as Claude Code's permission rules spell it: ~/x under home, //x for any other absolute path."""
    home = os.path.expanduser("~")
    return "~" + path[len(home):] if path.startswith(home + os.sep) else "/" + path


def build_command(config, prompt, cwd, values):
    """(command, environment changes, prompt for standard input or None) for an agent given as its own command line.
    Claude Code and Codex are started by `judge_command` and `act_command`, which know their flags."""
    if not config.get("command"):
        raise ValueError("board.json: no built-in way to run '%s'; give its command line as \"command\"" % config["agent"])
    parts = [str(part) for part in config["command"]]
    if not parts:
        raise ValueError("board.json: command is empty")
    takes_prompt = any("{prompt}" in part for part in parts)
    filled = []
    for part in parts:
        for key, value in dict(values, prompt=prompt, cwd=cwd).items():
            part = part.replace("{%s}" % key, value)
        filled.append(os.path.expanduser(part) if part.startswith("~") else part)
    return filled, {}, None if takes_prompt else prompt


def step_for(name, given):
    """A tool call of the run, as a line the board can show."""
    command = (given or {}).get("command", "") if isinstance(given, dict) else ""
    command = command if isinstance(command, str) else " ".join(command)
    shell = name in ("Bash", "shell")
    if shell and (" gather" in command or "gather.py" in command):
        return "Refreshing the project" if "--which" in command else "Collecting git facts"
    if shell and (" state " in command or "state.py" in command):
        return "Saving the run" if " save " in command else "Reading the last run"
    if shell and "gh " in command:
        return "Reading GitHub pull requests"
    if "Linear" in name or "linear" in name:
        return "Reading Linear"
    if "jira" in name.lower() or "atlassian" in name.lower():
        return "Reading Jira"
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
            json.dump({key: value for key, value in job.items() if key not in ("_usage", "answer")}, handle, ensure_ascii=False)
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


def finish(project, job):
    if job["status"] == "running":
        job.update(status="failed", error="The worker stopped unexpectedly.", finished=now())
    note(job, "end", "%s%s" % (job["status"], ": " + job["error"] if job.get("error") else ""), job["status"] == "failed")
    keep_job(project, job)
    record_usage(project, job)
    settle_local(project)


# ---- What the agent used: one line per run that reached the agent, across every project ----

def usage_path():
    return os.path.join(paths.HOME, "usage.jsonl")


def record_usage(project, job):
    """Add the run to usage.jsonl. A run where the agent was not asked (nothing changed) used nothing and is left out."""
    tokens = job.get("tokens") or {}
    if not (tokens.get("turns") or tokens.get("out") or tokens.get("fresh_in") or job.get("cost_usd")):
        return
    line = {"at": job.get("finished") or now(), "project": project, "agent": job.get("agent"), "model": job.get("model"),
            "auto": bool(job.get("auto")), "mode": job.get("mode"), "status": job.get("status"),
            "fresh_in": tokens.get("fresh_in") or 0, "cached_in": tokens.get("cached_in") or 0,
            "out": tokens.get("out") or 0, "cost_usd": job.get("cost_usd") or 0}
    try:
        os.makedirs(paths.HOME, exist_ok=True)
        with open(usage_path(), "a") as handle:
            handle.write(json.dumps(line, ensure_ascii=False) + "\n")
    except OSError:
        pass


def add_usage(total, one):
    total["runs"] += 1
    total["auto"] += 1 if one.get("auto") else 0
    for field in ("fresh_in", "cached_in", "out"):
        total[field] += int(one.get(field) or 0)
    total["cost_usd"] += float(one.get("cost_usd") or 0)


PERIODS = (("today", "Today"), ("week", "Last 7 days"), ("month", "Last 30 days"), ("all", "All time"))


def usage_summary():
    """Totals from usage.jsonl for today (local time), the last 7 and 30 days, and all time."""
    local = datetime.datetime.now().astimezone()
    starts = {"today": local.replace(hour=0, minute=0, second=0, microsecond=0),
              "week": local - datetime.timedelta(days=7), "month": local - datetime.timedelta(days=30)}
    empty_total = lambda: {"runs": 0, "auto": 0, "fresh_in": 0, "cached_in": 0, "out": 0, "cost_usd": 0.0}
    totals = {key: empty_total() for key, _ in PERIODS}
    projects_month, first = {}, None
    try:
        with open(usage_path()) as handle:
            lines = handle.readlines()
    except OSError:
        lines = []
    for text in lines:
        try:
            one = json.loads(text)
            at = datetime.datetime.strptime(one["at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
        except (ValueError, KeyError, TypeError):
            continue
        first = min(first, one["at"]) if first else one["at"]
        for key, _ in PERIODS:
            if key != "all" and at < starts[key]:
                continue
            add_usage(totals[key], one)
        if at >= starts["month"]:
            add_usage(projects_month.setdefault(one.get("project") or "?", empty_total()), one)
    return {"file": usage_path(), "since": first,
            "periods": [dict(totals[key], id=key, label=label) for key, label in PERIODS],
            "projects": [dict(total, name=name) for name, total in sorted(projects_month.items(), key=lambda item: -item[1]["out"])]}


def run_refresh(project, job):
    try:
        work(project, job)
    finally:
        finish(project, job)


def called(job, name, given):
    """A tool call or command of the run: one log line, and the step the board shows."""
    note(job, "tool", tool_line(name, given))
    job["calls"] += 1
    step = step_for(name, given)
    if step and (not job["steps"] or job["steps"][-1] != step):
        job["steps"].append(step)


def count(job):
    used = list((job.get("_usage") or {}).values())
    job["tokens"] = {
        "fresh_in": sum((one.get("input_tokens") or 0) + (one.get("cache_creation_input_tokens") or 0) for one in used),
        "cached_in": sum(one.get("cache_read_input_tokens") or 0 for one in used),
        "out": sum(one.get("output_tokens") or 0 for one in used),
        "turns": len(used),
    }


def read_claude(job, event):
    """One line of `claude -p --output-format stream-json`."""
    if event.get("type") == "assistant":
        message = event.get("message") or {}
        if message.get("id") and message.get("usage"):
            # One model call can arrive in several lines; its last usage is the whole of it.
            job.setdefault("_usage", {})[message["id"]] = message["usage"]
            count(job)
        for part in (event.get("message") or {}).get("content") or []:
            if part.get("type") == "text" and part.get("text", "").strip():
                note(job, "agent", brief(part["text"], 1200))
            if part.get("type") == "tool_use":
                called(job, part.get("name", ""), part.get("input"))
    elif event.get("type") == "stream_event":
        # Only with --include-partial-messages: the answer as it is written, for the chat about a ticket.
        delta = (event.get("event") or {}).get("delta") or {}
        if delta.get("type") == "text_delta":
            job["partial"] = job.get("partial", "") + (delta.get("text") or "")
    elif event.get("type") == "user":
        content = (event.get("message") or {}).get("content")
        for part in content if isinstance(content, list) else []:
            if isinstance(part, dict) and part.get("type") == "tool_result":
                note(job, "result", result_text(part.get("content")), bool(part.get("is_error")))
    elif event.get("type") == "result":
        job["answer"] = event.get("result") or ""
        job["summary"] = job["answer"][-600:]
        job["cost_usd"] = max(job.get("cost_usd") or 0, event.get("total_cost_usd") or 0) or None
        totals = [one for one in (event.get("modelUsage") or {}).values() if isinstance(one, dict)]
        if totals:
            # The run's own total, over every model call: the lines above only carry each call's first numbers.
            job["tokens"] = {
                "fresh_in": sum((one.get("inputTokens") or 0) + (one.get("cacheCreationInputTokens") or 0) for one in totals),
                "cached_in": sum(one.get("cacheReadInputTokens") or 0 for one in totals),
                "out": sum(one.get("outputTokens") or 0 for one in totals),
                "turns": len(job.get("_usage") or {}) or event.get("num_turns"),
            }
        elif not job.get("_usage"):
            job["_usage"] = {"result": event.get("usage") or {}}
            count(job)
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
            job["answer"] = item["text"]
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


SYSTEM = "You judge the state of software tickets from facts you are given, and answer with one JSON object."


def judge_command(config, prompt, cwd, values, system=None, partial=False):
    """The agent with nothing loaded but the question: no tools, no servers, no skills, no project instructions.
    `partial`: Claude Code also sends its answer as it writes it, for a chat that shows it arriving."""
    agent = config["agent"]
    if config.get("command") or agent not in ("claude", "codex"):
        return build_command(config, prompt, cwd, values)
    binary = os.path.expanduser(config.get("binary") or agent)
    profile = os.path.expanduser(config["profile_dir"]) if config.get("profile_dir") else None
    if agent == "claude":
        command = [binary, "-p", "--output-format", "stream-json", "--verbose", "--tools", "", "--strict-mcp-config",
                   "--disable-slash-commands", "--setting-sources", "", "--no-session-persistence", "--system-prompt", system or SYSTEM]
        if partial:
            command.append("--include-partial-messages")
        if config.get("model"):
            command += ["--model", config["model"]]
        if config.get("effort"):
            command += ["--effort", config["effort"]]
        return command, {"CLAUDE_CONFIG_DIR": profile} if profile else {}, prompt
    command = [binary, "exec", "--json", "--skip-git-repo-check", "--sandbox", "read-only", "-C", cwd]
    if config.get("model"):
        command += ["-m", config["model"]]
    if config.get("effort"):
        command += ["-c", 'model_reasoning_effort="%s"' % config["effort"]]
    return command + [prompt], {"CODEX_HOME": profile} if profile else {}, None


def drive(job, config, command, changes, stdin_text, cwd):
    """Run the agent to its end, feeding its output to the log. Returns its exit code and last lines, or None when it could not start."""
    try:
        process = subprocess.Popen(command, cwd=cwd, env=dict(os.environ, **changes),
                                   stdin=subprocess.PIPE if stdin_text else subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                   start_new_session=True)
    except (OSError, ValueError) as error:
        job.update(status="failed", error="could not start %s: %s" % (config["label"], error), finished=now())
        return None
    job["pid"] = process.pid
    if stdin_text:
        try:
            process.stdin.write(stdin_text)
            process.stdin.close()
        except OSError:
            pass
    timer = threading.Timer(60 * float(config.get("timeout_minutes") or 25), stop_job, [job, "timed out"])
    timer.daemon = True
    timer.start()
    reader = READERS.get(config["agent"])
    tail, plain = [], []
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
            plain.append(line)
            if line.strip():
                note(job, "output", brief(line))
            continue
        reader(job, event)
    process.wait()
    timer.cancel()
    if not job.get("answer") and plain:
        job["answer"] = "".join(plain)
    return process.returncode, tail


def work(project, job):
    """Agent refresh: code reads the sources, and the agent judges and words every ticket."""
    config = board_config(project)
    os.makedirs(RUNS, exist_ok=True)
    job["agent"] = config["label"]
    job["model"] = config.get("model") or "default"
    job["effort"] = config.get("effort") or "default"
    why = work_lean(project, job, config)
    if why is not None:
        job.update(status="failed", finished=now(),
                   error="Could not read everything (%s), so nothing was asked or saved. Fix it in Settings, then press Run the agent refresh again." % why)


def prepare(project, recheck=None):
    """Read every source in code and judge every ticket by rule. No agent takes part.
    `recheck`: a ticket the rules judge and word again even when nothing about it changed."""
    import watch
    described = watch.load_project(project)
    old = load(project)
    facts, problems, sources = watch.gather(described, old)
    detail = {}
    run, _ = watch.build(described, facts, problems, old, detail, recheck=recheck)
    before = old.get("tickets") or {}
    return {"project": described, "old": old, "facts": facts, "sources": sources, "run": run, "detail": detail,
            # Slack and Wispr Flow are not needed to judge a ticket, so a check never waits for them.
            "unread": sorted(name for name, how in sources.items()
                             if how != "read" and not how.startswith("not used") and name not in watch.TALKERS),
            "changed": [ticket_id for ticket_id, one in (detail.get("tickets") or {}).items() if not one["unchanged"] or ticket_id not in before]}


def work_lean(project, job, config, ready=None, only=None):
    """Code gathers the facts, the agent judges and writes, code saves. Returns why not, when the facts cannot all be read.
    `only`: the one ticket the agent is asked about; the rest stay as the rules judged them."""
    import tempfile
    import watch
    job["mode"] = "lean"
    if not ready:
        job["steps"].append("Collecting the facts")
        note(job, "start", "Reading the tracker, the pull requests and git as plain code")
        try:
            ready = prepare(project)
        except Exception as error:   # whatever stops code from gathering is said, and the agent is not run
            return str(error)
        if ready["unread"]:
            return "could not read %s" % ", ".join(ready["unread"])
    described, old, facts, sources, run, detail = (ready[key] for key in ("project", "old", "facts", "sources", "run", "detail"))
    prompt, asked = watch.agent_brief(described, old, facts, run, detail, only)
    job["calls"] = len(sources)
    note(job, "result", "%d tickets read; %d for the agent, %d judged by rule" % (len(run["tickets"]), asked, len(run["tickets"]) - asked))
    if asked == 0:
        job.update(status="done", finished=now(), summary="There is no ticket to judge, so the agent was not run.",
                   tokens={"fresh_in": 0, "cached_in": 0, "out": 0, "turns": 0}, cost_usd=0)
        note(job, "agent", job["summary"])
        return None
    job["steps"].append("%s judges %d ticket%s" % (config["label"], asked, "" if asked == 1 else "s"))
    cwd = tempfile.mkdtemp(prefix="tickets-board-")      # outside every project, so no project's instructions are loaded
    values = {"skill": SKILL, "project": project, "bin": paths.BIN, "run_file": os.path.join(RUNS, "run-%s.json" % project),
              "state_file": state_path(project)}
    try:
        command, changes, stdin_text = judge_command(config, prompt, cwd, values)
        note(job, "start", "%s, with no tools, judging from %d characters of facts; profile %s"
             % (config["label"], len(prompt), config.get("profile_dir") or "default"))
        ended = drive(job, config, command, changes, stdin_text, cwd)
    except ValueError as error:
        job.update(status="failed", error=str(error), finished=now())
        return None
    finally:
        shutil.rmtree(cwd, ignore_errors=True)
    if ended is None or job["status"] != "running":
        return None
    try:
        answer = watch.agent_answer(job.get("answer") or "")
    except ValueError as error:
        reason = job.get("error") or "%s (exit code %s)" % (error, ended[0])
        job.update(status="failed", error="The run ended without saving. " + reason, finished=now())
        return None
    merged, judged = watch.agent_merge(old, run, detail, answer)
    job["steps"].append("Saving the run")
    if load(project).get("at") != old.get("at"):
        # An automatic check saved while the agent was thinking. The agent's words are newer in meaning: save them over it.
        note(job, "output", "An automatic refresh saved meanwhile; the agent's run is saved over it.")
    saved = save(project, merged)
    job["summary"] = short_text(answer.get("summary")) or "Saved %d tickets; the agent judged %d." % (len(merged["tickets"]), judged)
    note(job, "agent", job["summary"])
    for change in saved.get("changes") or []:
        note(job, "result", change)
    job.update(status="done", finished=now())
    return None


def short_text(value):
    return " ".join(value.split())[:600] if isinstance(value, str) else ""


def stop_job(job, why):
    if job.get("status") != "running":
        return
    job.update(status="cancelled" if why == "cancelled" else "failed",
               error=None if why == "cancelled" else "The run " + why + ".", finished=now())
    try:
        os.killpg(job["pid"], 15)
    except (OSError, KeyError):
        pass


UPDATING = {}           # the update started from the board: running, then its answer, until the board restarts on the new code


def start_update(to=None):
    """Install a release in the background, so the page is not left waiting on git and a menu bar rebuild."""
    import update
    if to is not None and not update.parse(to if isinstance(to, str) else ""):
        raise ValueError("a release is named vX.Y.Z")
    if not idle():
        raise ValueError("something is running on the board; update once it has finished")
    UPDATING.clear()
    UPDATING.update({"status": "running", "started": now()})

    def run():
        try:
            answer = update.apply(to)
        except Exception as error:
            answer = {"error": str(error)}
        UPDATING.update(answer, status="failed" if answer.get("error") else "done", finished=now())
    threading.Thread(target=run, daemon=True).start()
    return dict(UPDATING)


def start_refresh(project):
    check_name(project)
    with JOBS_LOCK:
        job = JOBS.get(project)
        if job and job["status"] == "running":
            return job
        job = {"project": project, "status": "running", "started": now(), "finished": None,
               "steps": ["Starting " + board_config(project)["label"]], "calls": 0, "error": None, "log": []}
        JOBS[project] = job
    threading.Thread(target=run_refresh, args=(project, job), daemon=True).start()
    return job


# ---- Take action: what you type on a ticket's card, done by the agent with the ticket-take-action skill ----
# The one place the board changes a ticket, and only the ticket whose card it was typed on: the agent may run
# nothing but `tickets act`, and TICKETS_ACT_ONLY makes that command refuse every other ticket.

ACTS = {}                # (project, ticket) -> the run, kept until the board restarts or the result is closed
ACTS_LOCK = threading.Lock()
ACT_SKILL = os.path.join(paths.REPO, "skills", "ticket-take-action", "SKILL.md")
ACT_PROMPT = """Read {skill} and follow it for ticket {ticket} of the project "{project}". Wherever it says `tickets`, run {bin}.

What the person typed on the ticket's card on the ticket board:
<request>
{text}
</request>

You run headless: nobody can answer you, so never ask a question. When the request is unclear, or a name fits more than one person or status, change nothing and say what was unclear.
Run each command plainly, with its full path, such as: {bin} act show {ticket} --project {project}
No cd, &&, pipes or other commands joined to it: anything but the plain form is refused here.
End with one short line saying what you did, or why you did nothing."""
ACT_TOOLS = ["Read(%s)" % rule_path(ACT_SKILL), "Bash(%s act:*)" % paths.BIN, "Bash(tickets act:*)"]


def act_command(config, prompt):
    """The agent with nothing it could use but the skill and `tickets act`: no servers, no other settings, no saved chat."""
    agent = config["agent"]
    if config.get("command") or agent not in ("claude", "codex"):
        raise ValueError("Take action runs Claude Code or Codex; set one as the agent in Settings")
    binary = os.path.expanduser(config.get("binary") or agent)
    profile = os.path.expanduser(config["profile_dir"]) if config.get("profile_dir") else None
    if agent == "claude":
        command = [binary, "-p", prompt, "--output-format", "stream-json", "--verbose", "--tools", "Read,Bash",
                   "--strict-mcp-config", "--disable-slash-commands", "--setting-sources", "", "--no-session-persistence"]
        if config.get("model"):
            command += ["--model", config["model"]]
        if config.get("effort"):
            command += ["--effort", config["effort"]]
        return command + ["--allowedTools"] + ACT_TOOLS, {"CLAUDE_CONFIG_DIR": profile} if profile else {}
    # Codex has no list of allowed commands: the sandbox lets it write only the board's own files.
    command = [binary, "exec", "--json", "--skip-git-repo-check", "--sandbox", "workspace-write",
               "-c", "sandbox_workspace_write.network_access=true", "--add-dir", paths.HOME, "-C", paths.HOME]
    if config.get("model"):
        command += ["-m", config["model"]]
    if config.get("effort"):
        command += ["-c", 'model_reasoning_effort="%s"' % config["effort"]]
    return command + [prompt], {"CODEX_HOME": profile} if profile else {}


def acts(project):
    """The Take action runs of a project, by ticket, as the board shows them."""
    with ACTS_LOCK:
        return {ticket: {key: value for key, value in job.items() if key not in ("log", "_usage", "answer", "pid")}
                for (name, ticket), job in ACTS.items() if name == project}


def run_act(project, ticket, job, config, prompt):
    # `tickets act` writes what it changed and what it refused here, so the card says Done only when something
    # changed: the agent's own words could say either. In the board's folder, which a Codex run may write to.
    result = os.path.join(paths.HOME, "act-%s-%s.json" % (project, ticket))
    try:
        try:
            os.remove(result)
        except OSError:
            pass
        command, changes = act_command(config, prompt)
        changes = dict(changes, TICKETS_ACT_ONLY=ticket, TICKETS_ACT_RESULT=result)
        ran = drive(job, dict(config, timeout_minutes=min(10, float(config.get("timeout_minutes") or 10))),
                    command, changes, None, paths.HOME)
        if job["status"] == "running":
            code = ran[0] if ran else 1
            last = [line.strip() for line in (job.get("answer") or "").strip().splitlines() if line.strip()]
            job["summary"] = last[-1][:400] if last else None
            refused = job.get("refused") or []
            try:
                with open(result) as handle:
                    kept = json.load(handle)
            except (OSError, ValueError):
                kept = {}
            job["changed"] = kept.get("done") or []
            if kept.get("connect"):
                job["connect"] = kept["connect"]
            if job["changed"]:
                job.update(status="done", finished=now())
            elif code == 0 and not job.get("error"):
                # The agent ended well but changed nothing: a question it could not settle, or a refusal.
                job.update(status="unchanged", finished=now())
            else:
                job.update(status="failed", finished=now(),
                           error=job.get("error") or (job["summary"] or "%s stopped with code %s." % (config["label"], code)))
            if refused:
                job["error"] = (job.get("error") or "") + (" " if job.get("error") else "") + "Refused here: " + "; ".join(refused)[:300]
    except ValueError as error:
        job.update(status="failed", error=str(error), finished=now())
    finally:
        try:
            os.remove(result)
        except OSError:
            pass
        if job["status"] == "running":
            job.update(status="failed", error="The run stopped unexpectedly.", finished=now())
        record_usage(project, dict(job, mode="act"))
        log(project, now(), ticket, "take action: %s (%s)" % (job["text"][:120], job["status"]))
        try:
            check_now(project, ticket, changed=True)     # so the card shows what changed without waiting for the next check
        except ValueError:
            pass


def start_act(project, ticket, text):
    check_name(project)
    if not isinstance(ticket, str) or not TICKET.match(ticket):
        raise ValueError("a ticket looks like ABC-1")
    ticket = ticket.upper()
    text = " ".join(text.split()) if isinstance(text, str) else ""
    if not text:
        raise ValueError("say what to do with the ticket")
    if len(text) > 1000:
        raise ValueError("keep it under 1000 characters")
    config = board_config(project)
    act_command(config, "")       # says now, not after the run, when the agent cannot do this
    prompt = ACT_PROMPT.format(skill=ACT_SKILL, ticket=ticket, project=project, bin=paths.BIN, text=text.replace("</request>", ""))
    with ACTS_LOCK:
        job = ACTS.get((project, ticket))
        if job and job["status"] == "running":
            raise ValueError("an action on %s is still running" % ticket)
        job = {"project": project, "ticket": ticket, "text": text, "status": "running", "started": now(), "finished": None,
               "steps": [], "calls": 0, "error": None, "summary": None, "log": [], "agent": config["label"],
               "model": config.get("model") or "default"}
        ACTS[(project, ticket)] = job
    threading.Thread(target=run_act, args=(project, ticket, job, config, prompt), daemon=True).start()
    return acts(project)


def act_options(project, ticket):
    """The statuses a ticket can move to, for the board's Status menu."""
    import act
    check_name(project)
    if not isinstance(ticket, str) or not TICKET.match(ticket):
        raise ValueError("a ticket looks like ABC-1")
    try:
        return act.options(project, ticket.upper())
    except act.Refused as error:
        return {"refused": str(error), "connect": error.connect}


def act_direct(project, ticket, status=None, comment=None, assignee=None, label=None):
    """A status picked from the menu, or a comment sent as typed: straight to the tracker, no agent. The card shows
    it as it shows a Take action run."""
    import act
    check_name(project)
    if not isinstance(ticket, str) or not TICKET.match(ticket):
        raise ValueError("a ticket looks like ABC-1")
    ticket = ticket.upper()
    status = status.strip() if isinstance(status, str) else None
    comment = comment.strip() if isinstance(comment, str) else None
    assignee = assignee.strip() if isinstance(assignee, str) else None
    label = label.strip() if isinstance(label, str) else None
    if label and len(label) > 80:
        raise ValueError("a label name is shorter than that")
    if not status and not comment and not assignee and not label:
        raise ValueError("pick a status or a person, or write a comment")
    if comment and len(comment) > 5000:
        raise ValueError("keep the comment under 5000 characters")
    text = ("Status → %s" % status if status else "Assign to %s" % assignee if assignee
            else "Add the %s label" % label if label else "Comment: %s" % comment)
    with ACTS_LOCK:
        job = ACTS.get((project, ticket))
        if job and job["status"] == "running":
            raise ValueError("an action on %s is still running" % ticket)
        job = {"project": project, "ticket": ticket, "text": text, "status": "running", "started": now(), "finished": None,
               "steps": [], "calls": 0, "error": None, "summary": None, "log": [], "direct": True}
        ACTS[(project, ticket)] = job
    try:
        answer = act.direct(project, ticket, status=status, comment=comment, assignee=assignee, label=label)
        job.update(status="done", changed=answer.get("done") or [], finished=now(),
                   summary="; ".join(answer.get("done") or []) or None)
    except act.Refused as error:
        job.update(status="failed", error=str(error), connect=error.connect, finished=now())
    except (OSError, ValueError, KeyError) as error:
        job.update(status="failed", error="could not read the settings: %s" % error, finished=now())
    log(project, now(), ticket, "%s (%s)" % (text[:120], job["status"]))
    if job["status"] == "done" and not (status and not comment and not assignee and not label
                                        and set_status(project, ticket, status)):
        try:
            check_now(project, ticket, changed=True)
        except ValueError:
            pass
    return acts(project)


CLOSING = re.compile(r"\b(done|completed?|closed|resolved|released|cancell?ed|duplicate)\b", re.I)
UNCLOSED = ("stage", "move", "last", "next", "waiting_on", "waiting_since", "reason", "answered", "answered_at", "linear_status")


def set_status(project, ticket, status):
    """A status the board just set in the tracker, written into the saved card at once, so the card moves without a
    check: closing it moves it to Done recently, and setting back the status it was closed from (Undo) puts back the
    card as it was. True when the card is settled so; False when only a check can say where it goes now.
    The save is stamped (`edited`), so a check that read the tracker before the change does not save over it."""
    state = load(project)
    card = (state.get("tickets") or {}).get(ticket)
    if not card:
        return False
    import watch
    was = card.get("closed_here")
    if CLOSING.match(status) and card.get("move") != "done":
        stage = card.get("stage")
        card["closed_here"] = dict({key: card[key] for key in UNCLOSED if key in card},
                                   mismatches=[one for one in state["mismatches"] if one.get("ticket") == ticket])
        for key in UNCLOSED:
            card.pop(key, None)
        # A closed ticket keeps showing how far its work got, as a check shows it.
        card.update(linear_status=status, move="done", stage=stage if stage in watch.LANDED else "done",
                    last="%s: moved on the board" % status, next="")
        state["mismatches"] = [one for one in state["mismatches"] if one.get("ticket") != ticket]
    elif was and card.get("move") == "done" and status == was.get("linear_status"):
        state["mismatches"] += was.pop("mismatches", [])
        for key in UNCLOSED:
            card.pop(key, None)
        card.update(was)
        card.pop("closed_here", None)
    else:
        return False
    card["changed_at"] = now()
    state["edited"] = now()
    write(project, state)
    log(project, now(), ticket, "status set to %s on the board" % status)
    with WATCH_LOCK:
        if project in WATCHING:
            AGAIN.add(project)     # the running check read the tracker before this, so it will not save: one more runs
    return True


def close_act(project, ticket):
    with ACTS_LOCK:
        job = ACTS.get((project, ticket))
        if job and job["status"] != "running":
            del ACTS[(project, ticket)]
    return acts(project)


# ---- Ask: a chat about one ticket. The agent answers from what the check reads, with no tools, and changes nothing ----

ASKS = {}                # (project, ticket) -> the turn being answered, while it runs
ASK_FACTS = {}           # (project, ticket) -> (when read, the ticket's facts, what could not be checked, who the person is)
ASKS_LOCK = threading.Lock()
ASK_SYSTEM = "You answer one person's questions about one of their software tickets, from facts you are given."
ASK_FRESH = 300          # seconds the facts read for one question serve the next ones
ASK_KEEP = 40            # messages a saved conversation holds: older ones are dropped as new ones come
ASK_TOLD = 12            # the newest of them the agent is given with a question; the facts are given whole each time
# The chat about the whole board is kept with the tickets' chats under this key. It answers from the last refresh and changes nothing.
BOARD_CHAT = "*"
BOARD_ASK_SYSTEM = "You answer one person's questions about their ticket board as a whole, from facts you are given."


def asks_path(project):
    return os.path.join(paths.HOME, "asks-%s.json" % check_name(project))


def load_asks(project):
    """The saved conversations of a project: {ticket: [{"role": "you" or "agent", "text", "at"}, ...]}."""
    try:
        with open(asks_path(project)) as handle:
            found = json.load(handle)
        return found if isinstance(found, dict) else {}
    except (OSError, ValueError):
        return {}


def write_asks(project, talks):
    os.makedirs(paths.HOME, exist_ok=True)
    scratch = asks_path(project) + ".tmp"
    with open(scratch, "w") as handle:
        json.dump(talks, handle, ensure_ascii=False, indent=1)
    os.replace(scratch, asks_path(project))


def newest(talk, limit):
    """The last `limit` messages of a conversation, starting at a question: an answer is not kept without what it answers."""
    talk = talk[-limit:]
    while talk and talk[0].get("role") != "you":
        talk = talk[1:]
    return talk


def ask_said(project, ticket, role, text, **more):
    """Add one message to a ticket's saved conversation."""
    with ASKS_LOCK:
        talks = load_asks(project)
        talk = talks.setdefault(ticket, [])
        talk.append(dict({"role": role, "text": text, "at": now()}, **more))
        talks[ticket] = newest(talk, ASK_KEEP)
        write_asks(project, talks)


def asks(project):
    """Which tickets of a project have a conversation, for their cards: how long it is, its last question, and whether an answer is being written."""
    with ASKS_LOCK:
        talks = load_asks(project)
        running = {ticket for (name, ticket), job in ASKS.items() if name == project and job["status"] == "running"}
    found = {}
    for ticket, messages in talks.items():
        if messages and ticket != BOARD_CHAT:
            mine = [one["text"] for one in messages if one.get("role") == "you"]
            found[ticket] = {"count": len(messages), "last": (mine[-1] if mine else "")[:200], "at": messages[-1].get("at"), "running": ticket in running}
    return found


ACTION_LINE = re.compile(r"^[ \t>*`]*ACTION:[ \t]*(.+?)[ \t`*]*$", re.MULTILINE)
YES = re.compile(r"^(yes|y|yep|yeah|ok|okay|sure|do it|go ahead|go|confirm|confirmed|correct|right|please do|yes please|yes,? do it)[.! ]*$", re.IGNORECASE)


def split_action(answer):
    """(what the person reads, the change the agent asks them to confirm or None): the agent ends its answer with a
    line `ACTION: …` when it understood the last message as a change to the ticket."""
    found = ACTION_LINE.findall(answer or "")
    text = ACTION_LINE.sub("", answer or "").strip()
    return text, (" ".join(found[-1].split())[:1000] or None) if found else None


BOARD_LINE = re.compile(r"^[ \t>*`]*BOARD:[ \t]*(.+?)[ \t`*]*$", re.MULTILINE)


def board_ops(text, ticket, state):
    """The board's own actions a BOARD line asks for, each checked: ("dismiss",), ("ignore",), ("snooze", day), ("wake",),
    ("restore",), ("refresh",), ("refresh", "agent") or ("hide", mismatch key). One that is not understood, or a mismatch
    that is not this ticket's, is left out."""
    found = []
    keys = {one.get("key") for one in state.get("mismatches") or [] if one.get("ticket") == ticket and one.get("key")}
    for part in re.split(r"[;,]", text or ""):
        words = part.strip().split()
        if not words:
            continue
        kind = words[0].lower()
        if kind in ("dismiss", "ignore", "wake", "restore") and len(words) == 1:
            found.append((kind,))
        elif kind == "snooze" and len(words) == 2 and re.match(r"^\d{4}-\d{2}-\d{2}$", words[1]):
            found.append(("snooze", words[1]))
        elif kind == "refresh" and (len(words) == 1 or (len(words) == 2 and words[1].lower() == "agent")):
            found.append(("refresh", "agent") if len(words) == 2 else ("refresh",))
        elif kind == "hide" and len(words) == 2 and words[1] in keys:
            found.append(("hide", words[1]))
    unique = []
    for one in found:
        if one not in unique:
            unique.append(one)
    return unique


def split_board(answer, ticket, state):
    """(what the person reads, the board's own actions asked for): the agent ends its answer with a line `BOARD: …`
    when the last message asks the board to dismiss, snooze, refresh or the like."""
    found = BOARD_LINE.findall(answer or "")
    text = BOARD_LINE.sub("", answer or "").strip()
    return text, board_ops(found[-1], ticket, state) if found else []


CHOICE_LINE = re.compile(r"^[ \t>*`-]*CHOICE:[ \t]*(.+?)[ \t`*]*$", re.MULTILINE)
CHOICES_MAX = 4


def split_choices(answer, ticket, state):
    """(what the person reads, the choices offered): when the agent is not sure which change is meant, it ends with
    one line per choice, `CHOICE: <button label> | ACTION: … | BOARD: …`, and the person picks one with a button. A
    choice with nothing the board can do is left out."""
    choices = []
    for line in CHOICE_LINE.findall(answer or ""):
        parts = [part.strip() for part in line.split("|")]
        label, choice = parts[0][:60], {}
        for part in parts[1:]:
            kind, _, value = part.partition(":")
            if kind.strip().upper() == "ACTION" and value.strip():
                choice["action"] = " ".join(value.split())[:1000]
            elif kind.strip().upper() == "BOARD":
                ops = board_ops(value, ticket, state)
                if ops:
                    choice["board"], choice["board_said"] = ops, [board_said(op, state) for op in ops]
        if label and (choice.get("action") or choice.get("board")) and len(choices) < CHOICES_MAX:
            choices.append(dict(choice, label=label))
    return CHOICE_LINE.sub("", answer or "").strip(), choices


def board_said(op, state=None):
    """One board action in words, for the Do it button and for what the chat says it did."""
    kind = op[0]
    if kind == "hide":
        text = next((one.get("text") for one in (state or {}).get("mismatches") or [] if one.get("key") == op[1]), None)
        return "hide the warning" + (": " + short_text(text)[:120] if text else "")
    return {"dismiss": "dismiss it for now", "ignore": "ignore it for good", "wake": "wake it", "restore": "bring it back",
            "refresh": "check it again with the agent" if op[1:] == ("agent",) else "check it again"}.get(kind) or ("snooze it until %s" % op[1])


def do_board(project, ticket, ops):
    """Do the board's own actions, as its buttons do. What each did, in words."""
    state = load(project)
    title = (state["tickets"].get(ticket) or {}).get("title") or ""
    done = []
    for op in ops:
        kind = op[0]
        if kind == "dismiss":
            decide(project, "dismiss", ticket, "new", title)        # as the card's Dismiss: back once it is your move again
            done.append("dismissed for now")
        elif kind == "ignore":
            decide(project, "dismiss", ticket, note=title or "ignored from the chat")
            done.append("ignored for good (Bring back under Dismissed returns it)")
        elif kind == "snooze":
            decide(project, "snooze", ticket, op[1])
            done.append("snoozed until %s" % op[1])
        elif kind == "wake":
            decide(project, "wake", ticket)
            done.append("woken")
        elif kind == "restore":
            decide(project, "restore", ticket)
            done.append("brought back")
        elif kind == "hide":
            decide(project, "dismiss", op[1])
            done.append("warning hidden")
        elif kind == "refresh":
            started = check_now(project, ticket, op[1:] == ("agent",)).get("started")
            done.append(("agent recheck started" if op[1:] == ("agent",) else "recheck started") if started
                        else "not rechecked: a check is already running, so the board will read it then")
    return done


def pending_action(talk):
    """The change the agent last asked to confirm, when nothing was said since: the words for Take action, else, when
    only the board's own actions were asked for, their words."""
    last = talk[-1] if talk else {}
    if last.get("role") != "agent" or last.get("confirmed") or last.get("cancelled"):
        return None
    if last.get("choices"):
        return " or ".join(one["label"] for one in last["choices"])
    return last.get("action") or ("; ".join(last["board_said"]) if last.get("board") else None)


def follow_act(project, ticket, job, act):
    """Wait for a confirmed change to end, and say in the conversation what it did."""
    try:
        while act.get("status") == "running":
            time.sleep(0.4)
        changed = "; ".join(act.get("changed") or [])
        if act.get("status") == "done":
            text = "Done: %s" % (changed or act.get("summary") or act.get("text"))
        elif act.get("status") == "unchanged":
            text = "Nothing changed: %s" % (act.get("summary") or "the agent did not say why")
        else:
            text = "Not done: %s" % (act.get("error") or act.get("summary") or "the agent stopped")
        ask_said(project, ticket, "agent", text, result=act.get("status"), **({"failed": True} if act.get("status") == "failed" else {}))
    finally:
        job.update(status="done", finished=now())
        ASK_FACTS.pop((project, ticket), None)      # the ticket changed: the next question reads it again
        with ASKS_LOCK:
            ASKS.pop((project, ticket), None)


def confirm_ask(project, ticket, choice=None):
    """The person said yes to the change the agent asked about, or picked one of the choices it offered: Take action
    carries it out, the board does its own part, and the conversation says what was done."""
    check_name(project)
    ticket = str(ticket or "").upper()
    with ASKS_LOCK:
        job = ASKS.get((project, ticket))
        if job and job["status"] == "running":
            raise ValueError("the last message about %s is still being answered" % ticket)
        talk = load_asks(project).get(ticket) or []
    if not pending_action(talk):
        raise ValueError("nothing is waiting for a yes")
    asked = talk[-1]
    if asked.get("choices"):
        if not isinstance(choice, int) or isinstance(choice, bool) or not 0 <= choice < len(asked["choices"]):
            raise ValueError("pick one of the choices")
        asked = asked["choices"][choice]
    action = asked.get("action")
    ops = [tuple(op) for op in asked.get("board") or []]
    ops = [op for op in ops if op in board_ops("; ".join(" ".join(one) for one in ops), ticket, load(project))]   # still this ticket's
    if action:
        start_act(project, ticket, action)       # refuses here when Take action cannot run, and nothing is marked
    done = do_board(project, ticket, ops) if ops else []
    with ASKS_LOCK:
        talks = load_asks(project)
        if talks.get(ticket):
            talks[ticket][-1]["confirmed"] = now()
            if talk[-1].get("choices"):
                talks[ticket][-1]["chose"] = asked["label"]
            if asked.get("board"):
                talks[ticket].append({"role": "agent", "text": "Done on the board: %s" % "; ".join(done) if done
                                      else "Nothing changed on the board: the warning is not there any more",
                                      "at": now(), "result": "done" if done else "unchanged"})
            write_asks(project, talks)
    if not action:
        return ask_view(project, ticket)
    with ACTS_LOCK:
        act = ACTS.get((project, ticket)) or {}
    with ASKS_LOCK:
        job = {"project": project, "ticket": ticket, "status": "running", "started": now(), "finished": None,
               "steps": ["Doing it"], "partial": "", "agent": act.get("agent")}
        ASKS[(project, ticket)] = job
    threading.Thread(target=follow_act, args=(project, ticket, job, act), daemon=True).start()
    return ask_view(project, ticket)


def cancel_ask(project, ticket):
    """The person said no to the change the agent asked about: it is marked cancelled, and nothing is said or done."""
    check_name(project)
    ticket = str(ticket or "").upper()
    with ASKS_LOCK:
        talks = load_asks(project)
        if not pending_action(talks.get(ticket) or []):
            raise ValueError("nothing is waiting for a yes")
        talks[ticket][-1]["cancelled"] = now()
        write_asks(project, talks)
    return ask_view(project, ticket)


def ask_view(project, ticket):
    """One ticket's conversation as the board shows it, with the answer being written, as far as it has come.
    BOARD_CHAT for the chat about the whole board."""
    check_name(project)
    if ticket != BOARD_CHAT and (not isinstance(ticket, str) or not TICKET.match(ticket)):
        raise ValueError("a ticket looks like ABC-1")
    ticket = ticket.upper()
    with ASKS_LOCK:
        messages = load_asks(project).get(ticket) or []
        job = ASKS.get((project, ticket))
    view = {"ticket": ticket, "messages": messages, "running": bool(job and job["status"] == "running")}
    if view["running"]:
        view.update(partial=CHOICE_LINE.sub("", BOARD_LINE.sub("", split_action(job.get("partial") or "")[0])).strip(), step=job["steps"][-1] if job["steps"] else "", agent=job.get("agent"))
    return view


def ask_facts(project, ticket):
    """The ticket read now, as the agent is told about it, kept a few minutes so the next question does not wait.
    (None, why, who) when it cannot be read now: the saved card then stands in."""
    import watch
    kept = ASK_FACTS.get((project, ticket))
    if kept and time.time() - kept[0] < ASK_FRESH:
        return kept[1:]
    try:
        ready = prepare(project)
    except Exception as error:      # a source that is down must not leave the question unanswered
        return None, ["the sources could not be read now (%s)" % short_text(str(error))[:200]], None
    one = (ready["detail"].get("tickets") or {}).get(ticket)
    facts = watch.asked_about(ticket, one, (ready["old"].get("tickets") or {}).get(ticket)) if one else None
    could_not = list(ready["run"].get("could_not_check") or [])
    if not one:
        could_not.append("%s is not in the open list any more, so only what the last refresh kept of it is known" % ticket)
    found = (facts, could_not, ready["facts"].get("me"))
    ASK_FACTS[(project, ticket)] = (time.time(),) + found
    return found


def run_ask(project, ticket, job, config):
    import tempfile
    import watch
    cwd = None
    try:
        facts, could_not, me = ask_facts(project, ticket)
        state = load(project)
        state["history_rows"] = [{key: row.get(key) for key in ("at", "change")} for row in history(project, 1000) if row.get("ticket") == ticket][:25]
        with ASKS_LOCK:
            talk = load_asks(project).get(ticket) or []
        prompt = watch.ask_brief(project, me, ticket, facts, state, could_not, newest([one for one in talk if not one.get("failed")], ASK_TOLD))
        job["steps"].append("%s is answering" % config["label"])
        cwd = tempfile.mkdtemp(prefix="tickets-board-")      # outside every project, so no project's instructions are loaded
        command, changes, stdin_text = judge_command(config, prompt, cwd, {"project": project, "bin": paths.BIN}, system=ASK_SYSTEM, partial=True)
        ended = drive(job, dict(config, timeout_minutes=min(5, float(config.get("timeout_minutes") or 5))), command, changes, stdin_text, cwd)
        if job["status"] == "running":
            answer = (job.get("answer") or job.get("partial") or "").strip()
            if answer and not job.get("error"):
                job.update(status="done", finished=now())
                answer, action = split_action(answer)
                answer, choices = split_choices(answer, ticket, state)
                answer, ops = split_board(answer, ticket, state)
                if len(choices) == 1 and not action and not ops:      # one choice is a plain yes or no
                    action, ops = choices[0].get("action"), [tuple(op) for op in choices[0].get("board") or []]
                    choices = []
                more = dict({"action": action} if action else {},
                            **({"board": ops, "board_said": [board_said(op, state) for op in ops]} if ops else {}))
                if choices:
                    more = {"choices": choices}       # choices stand for any single change the answer also named
                ask_said(project, ticket, "agent", answer or "Shall I do that?", agent=config["label"], **more)
            else:
                job.update(status="failed", finished=now(), error=job.get("error") or "%s stopped with code %s and no answer."
                           % (config["label"], ended[0] if ended else "?"))
    except Exception as error:      # whatever went wrong is said in the chat, not left as a turn that never ends
        job.update(status="failed", error=str(error) or error.__class__.__name__, finished=now())
    finally:
        if cwd:
            shutil.rmtree(cwd, ignore_errors=True)
        if job["status"] == "running":
            job.update(status="failed", error="The run stopped unexpectedly.", finished=now())
        if job["status"] != "done":
            ask_said(project, ticket, "agent", "No answer: " + short_text(job.get("error") or "the agent stopped"), failed=True)
        record_usage(project, dict(job, mode="ask"))
        with ASKS_LOCK:
            ASKS.pop((project, ticket), None)


def run_board_ask(project, job, config):
    """Answer a question about the whole board from what its last refresh saved: nothing is read again, and the
    answer asks for no change (a line asking for one is dropped)."""
    import tempfile
    import watch
    cwd = None
    try:
        state = load(project)
        rows = [{key: row.get(key) for key in ("at", "ticket", "change")} for row in history(project, 60)]
        with ASKS_LOCK:
            talk = load_asks(project).get(BOARD_CHAT) or []
        prompt = watch.board_brief(project, state, rows, newest([one for one in talk if not one.get("failed")], ASK_TOLD))
        job["steps"].append("%s is answering" % config["label"])
        cwd = tempfile.mkdtemp(prefix="tickets-board-")      # outside every project, so no project's instructions are loaded
        command, changes, stdin_text = judge_command(config, prompt, cwd, {"project": project, "bin": paths.BIN}, system=BOARD_ASK_SYSTEM, partial=True)
        ended = drive(job, dict(config, timeout_minutes=min(5, float(config.get("timeout_minutes") or 5))), command, changes, stdin_text, cwd)
        if job["status"] == "running":
            answer = (job.get("answer") or job.get("partial") or "").strip()
            if answer and not job.get("error"):
                job.update(status="done", finished=now())
                answer = CHOICE_LINE.sub("", BOARD_LINE.sub("", split_action(answer)[0])).strip()
                ask_said(project, BOARD_CHAT, "agent", answer or "No answer.", agent=config["label"])
            else:
                job.update(status="failed", finished=now(), error=job.get("error") or "%s stopped with code %s and no answer."
                           % (config["label"], ended[0] if ended else "?"))
    except Exception as error:      # whatever went wrong is said in the chat, not left as a turn that never ends
        job.update(status="failed", error=str(error) or error.__class__.__name__, finished=now())
    finally:
        if cwd:
            shutil.rmtree(cwd, ignore_errors=True)
        if job["status"] == "running":
            job.update(status="failed", error="The run stopped unexpectedly.", finished=now())
        if job["status"] != "done":
            ask_said(project, BOARD_CHAT, "agent", "No answer: " + short_text(job.get("error") or "the agent stopped"), failed=True)
        record_usage(project, dict(job, mode="ask"))
        with ASKS_LOCK:
            ASKS.pop((project, BOARD_CHAT), None)


def start_ask(project, ticket, text):
    """Ask the agent something about one ticket, or with BOARD_CHAT about the whole board. The answer is written in
    the background; `ask_view` shows it arriving."""
    check_name(project)
    if ticket == BOARD_CHAT:
        return start_board_ask(project, text)
    if not isinstance(ticket, str) or not TICKET.match(ticket):
        raise ValueError("a ticket looks like ABC-1")
    ticket = ticket.upper()
    text = text.strip() if isinstance(text, str) else ""
    if not text:
        raise ValueError("ask something about the ticket")
    if len(text) > 2000:
        raise ValueError("keep the question under 2000 characters")
    if ticket not in load(project)["tickets"]:
        raise ValueError("%s is not on the board for %s" % (ticket, project))
    with ASKS_LOCK:
        waiting = pending_action(load_asks(project).get(ticket) or [])
    if waiting and YES.match(text) and not (load_asks(project).get(ticket) or [{}])[-1].get("choices") and not ((project, ticket) in ASKS and ASKS[(project, ticket)]["status"] == "running"):
        # A typed yes to the change the agent asked about is the same as pressing Do it.
        view = confirm_ask(project, ticket)
        with ASKS_LOCK:
            talks = load_asks(project)
            talks[ticket].append({"role": "you", "text": text, "at": now()})
            write_asks(project, talks)
        return ask_view(project, ticket) if view else view
    config = board_config(project)
    judge_command(config, "", paths.HOME, {})       # says now, not after the run, when no agent is set up to answer
    with ASKS_LOCK:
        job = ASKS.get((project, ticket))
        if job and job["status"] == "running":
            raise ValueError("the last question about %s is still being answered" % ticket)
        job = {"project": project, "ticket": ticket, "status": "running", "started": now(), "finished": None,
               "steps": ["Reading the ticket"], "calls": 0, "error": None, "summary": None, "log": [], "partial": "",
               "agent": config["label"], "model": config.get("model") or "default", "effort": config.get("effort") or "default"}
        ASKS[(project, ticket)] = job
    ask_said(project, ticket, "you", text)
    threading.Thread(target=run_ask, args=(project, ticket, job, config), daemon=True).start()
    return ask_view(project, ticket)


def start_board_ask(project, text):
    text = text.strip() if isinstance(text, str) else ""
    if not text:
        raise ValueError("ask something about the board")
    if len(text) > 2000:
        raise ValueError("keep the question under 2000 characters")
    config = board_config(project)
    judge_command(config, "", paths.HOME, {})       # says now, not after the run, when no agent is set up to answer
    with ASKS_LOCK:
        job = ASKS.get((project, BOARD_CHAT))
        if job and job["status"] == "running":
            raise ValueError("the last question about the board is still being answered")
        job = {"project": project, "ticket": BOARD_CHAT, "status": "running", "started": now(), "finished": None,
               "steps": ["Reading the board"], "calls": 0, "error": None, "summary": None, "log": [], "partial": "",
               "agent": config["label"], "model": config.get("model") or "default", "effort": config.get("effort") or "default"}
        ASKS[(project, BOARD_CHAT)] = job
    ask_said(project, BOARD_CHAT, "you", text)
    threading.Thread(target=run_board_ask, args=(project, job, config), daemon=True).start()
    return ask_view(project, BOARD_CHAT)


def clear_ask(project, ticket):
    """Forget a ticket's conversation. Not while an answer is being written."""
    check_name(project)
    ticket = str(ticket or "").upper()
    with ASKS_LOCK:
        job = ASKS.get((project, ticket))
        if job and job["status"] == "running":
            raise ValueError("an answer about %s is still being written" % ticket)
        talks = load_asks(project)
        if talks.pop(ticket, None) is not None:
            write_asks(project, talks)
    ASK_FACTS.pop((project, ticket), None)
    return ask_view(project, ticket)


# ---- The automatic check: code sees what changed, and the agent is asked only then (watch.py) ----

WATCHING = {}            # project -> the ticket being rechecked, or None for a whole check
WATCH_LOCK = threading.Lock()
AGAIN = set()           # projects changed on the board while a check ran: that check may have read the tracker before
                        # the change, so one more runs right after it
TICKET = re.compile(r"^[A-Za-z][A-Za-z0-9]*-\d+$")


def about(project, ticket, run, ready):
    """One rechecked ticket, for whoever asked: its facts as read, its card as saved, its mismatches and history."""
    import watch
    one = (ready["detail"].get("tickets") or {}).get(ticket)
    saved = (run or {}).get("tickets", {}).get(ticket) or {}
    told = {"ticket": {key: value for key, value in saved.items() if key not in ("facts", "seen", "rule")},
            "mismatches": [one_m for one_m in (run or {}).get("mismatches") or [] if one_m.get("ticket") == ticket],
            "history": [row for row in history(project, 1000) if row.get("ticket") == ticket][:10]}
    if one:
        told["facts"] = watch.told(ticket, one, (ready["old"].get("tickets") or {}).get(ticket))
    return told


def unread_file():
    return os.path.join(paths.CACHE, "unread.jsonl")


def unread_reasons(status):
    """Why a refresh did not finish: what each source it could not read said, and the error that stopped it."""
    import watch
    reasons = {name: how for name, how in (status.get("sources") or {}).items()
               if how != "read" and not how.startswith("not used") and name not in watch.TALKERS}
    if status.get("error"):
        reasons["refresh"] = status["error"]
    return reasons if status.get("waiting") or status.get("error") else {}


def keep_unread(project, result, before):
    """The next refresh writes over this one's record, so the reason a source could not be read is kept here: one
    line in unread.jsonl in the cache folder. A source that stays unread for the same reason is written once."""
    reasons = unread_reasons(result)
    if not reasons or reasons == unread_reasons(before):
        return
    try:
        with open(unread_file(), "a") as handle:
            handle.write(json.dumps({"at": result["checked_at"], "project": project, "reasons": reasons}, ensure_ascii=False) + "\n")
    except OSError:
        pass


def auto_check(project, dry_run=False, ticket=None, agent=False):
    """One check: read everything in code, and judge every ticket by rule. With `ticket`, that ticket is judged again
    even when code saw no change in it: by rule, or by the agent with `agent`. The answer then carries that ticket
    (`about`)."""
    import watch
    started = time.time()
    result = {"project": project, "checked_at": now(), "saved": False, "changed": [], "agent": None}
    if ticket:
        result["recheck"] = ticket

    def done():
        result["seconds"] = round(time.time() - started, 1)
        if not dry_run:
            os.makedirs(paths.CACHE, exist_ok=True)
            keep_unread(project, result, watch.last_status(project))
            with open(watch.status_file(project), "w") as handle:
                json.dump({key: value for key, value in result.items() if key != "about"}, handle, indent=1)
        return result

    by_agent = bool(ticket and agent)
    try:
        ready = prepare(project, recheck=None if by_agent else ticket)
    except Exception as error:      # a broken source must not end the loop
        result["error"] = "%s: %s" % (error.__class__.__name__, error)
        return done()
    if ticket and ticket not in (ready["detail"].get("tickets") or {}):
        result["note"] = "%s is not in the open list any more, so only the refresh ran" % ticket
        by_agent = False
    result.update(judge="agent" if by_agent else "rules", sources=ready["sources"], tickets=len(ready["run"]["tickets"]),
                  changed=ready["changed"], timings=ready["facts"].get("timings"))
    if ready["unread"]:
        # Judging on half the facts would only be a guess, so it waits for the source to come back.
        result["waiting"] = "could not read %s" % ", ".join(ready["unread"])
        return done()
    run, old = ready["run"], ready["old"]
    if not by_agent:
        if dry_run:
            result["would"] = "nothing: the rules see no change" if watch.same(run, old) else "save what the rules found"
        elif not watch.same(run, old) and unchanged(load(project), old):
            save(project, run)
            result["saved"] = True
        if ticket and not dry_run:
            result["about"] = about(project, ticket, run, ready)
        return done()
    if dry_run:
        result["would"] = "ask the agent to read %s" % ticket
        return done()
    # Asked for by hand: the agent reads it again even though code saw nothing new.
    ready["detail"]["tickets"][ticket]["unchanged"] = False
    if ticket not in ready["changed"]:
        ready["changed"].append(ticket)
    config = board_config(project)
    with JOBS_LOCK:
        job = JOBS.get(project)
        if job and job["status"] == "running":
            result["agent"] = "an agent refresh is already running"
            return done()
        job = {"project": project, "status": "running", "started": now(), "finished": None, "auto": True,
               "steps": ["Refreshing %s" % ticket], "calls": 0, "error": None, "log": [],
               "agent": config["label"], "model": config.get("model") or "default", "effort": config.get("effort") or "default"}
        JOBS[project] = job
    try:
        work_lean(project, job, config, ready=ready, only=ticket)
    finally:
        finish(project, job)
    result.update(agent=job["status"], saved=job["status"] == "done")
    if job["status"] != "done":
        result["error"] = job.get("error")
    result["about"] = about(project, ticket, load(project) if job["status"] == "done" else run, ready)
    return done()


def claim_check(project, ticket=None):
    """Mark a check for this project as running. False when one already is, or a refresh is."""
    with WATCH_LOCK:
        job = JOBS.get(project)
        if project in WATCHING or (job and job["status"] == "running"):
            return False
        WATCHING[project] = ticket
    return True


def unchanged(now_saved, old):
    """Nothing saved since `old` was read: no check, and no change made on the board (`set_status`)."""
    return (now_saved.get("at"), now_saved.get("edited")) == (old.get("at"), old.get("edited"))


def run_check(project, ticket=None, agent=False):
    try:
        auto_check(project, ticket=ticket, agent=agent)
    finally:
        settle_local(project)
        with WATCH_LOCK:
            WATCHING.pop(project, None)
            again = project in AGAIN
            AGAIN.discard(project)
        # A change made on the board during that check: read the tracker once more, so the card moves now and not
        # at the next timed check. Several changes in a row share this one check.
        if again and claim_check(project):
            threading.Thread(target=run_check, args=(project,), daemon=True).start()


def watch_once(project):
    """Run the automatic check for one project now. False when one is already running, or a refresh is."""
    check_name(project)
    if not claim_check(project):
        return False
    run_check(project)
    return True


def check_now(project, ticket=None, agent=False, changed=False):
    """The board's Check now and Check again buttons: start the check in the background, on or off.
    With a ticket, that ticket is judged again even if nothing about it changed: by rule, or by the agent with `agent`.
    `changed`: the board has just changed the ticket in its tracker. When a check is already running it may have read
    the tracker before the change, so another one is queued to run after it."""
    check_name(project)
    if ticket is not None and (not isinstance(ticket, str) or not TICKET.match(ticket)):
        raise ValueError("a ticket looks like ABC-1")
    ticket = ticket.upper() if ticket else None
    started = claim_check(project, ticket)
    if not started and changed:
        with WATCH_LOCK:
            if project in WATCHING:
                AGAIN.add(project)
    if started:
        threading.Thread(target=run_check, args=(project, ticket, bool(agent) and ticket is not None), daemon=True).start()
    answer = watch_summary(project)
    answer["started"] = started
    return answer


def watch_summary(project):
    import watch
    config = board_config(project if project and NAME.match(project) else None)
    last = watch.last_status(project) if project and NAME.match(project) else {}
    return {"on": bool(config.get("watch")), "every_minutes": int(config.get("watch_minutes") or 2),
            "running": project in WATCHING, "rechecking": WATCHING.get(project),
            "checked_at": last.get("checked_at"), "error": last.get("error"),
            "saved": last.get("saved"), "changed": last.get("changed") or [], "sources": last.get("sources") or {},
            "agent": last.get("agent"), "waiting": last.get("waiting"), "recheck": last.get("recheck"), "note": last.get("note")}


LOCAL = {}           # each project's print of its git refs and plans, as the last check left them
SOONEST = 20         # seconds between two checks of one project, however often its repositories change


def local_print(project):
    """A cheap print of what this machine's repositories hold for a project: branch tips, remote-tracking
    branches (a push moves them), HEAD and plan files. The index is left out, since `git status` touches it.
    The check's own fetch moves the remote-tracking branches too, so the print is taken again after every
    check (`settle_local`): only a change made between checks counts."""
    try:
        with open(paths.projects_file()) as handle:
            root = os.path.realpath(os.path.expanduser(json.load(handle)["projects"][project]["root"]))
    except (OSError, ValueError, KeyError):
        return None
    repos = [root] if os.path.exists(os.path.join(root, ".git")) else sorted(glob.glob(os.path.join(root, "*")))
    seen = []
    for repo in repos:
        git = os.path.join(repo, ".git")
        if not os.path.isdir(git):
            continue
        places = [os.path.join(git, "HEAD"), os.path.join(git, "packed-refs"),
                  os.path.join(repo, ".ai-assisted-engineering", "plans", "active")]
        for refs in ("heads", "remotes"):
            for folder, _, files in os.walk(os.path.join(git, "refs", refs)):
                places += [os.path.join(folder, name) for name in files]
        for path in places:
            try:
                seen.append((path, os.stat(path).st_mtime_ns))
            except OSError:
                pass
    return hash(tuple(seen))


def settle_local(project):
    """After a check or a refresh: what its fetch changed is not news."""
    try:
        LOCAL[project] = local_print(project)
    except Exception:
        LOCAL.pop(project, None)


def code_print():
    """A print of the board's own code as it is on disk: it changes when the code is updated."""
    seen = []
    for path in sorted(glob.glob(os.path.join(HERE, "*.py"))):
        try:
            seen.append((path, os.stat(path).st_mtime_ns))
        except OSError:
            pass
    return tuple(seen)


def code_reads():
    """True when every code file on disk compiles: an update half written must not take the board down."""
    for path in glob.glob(os.path.join(HERE, "*.py")):
        try:
            with open(path, "rb") as handle:
                compile(handle.read(), path, "exec")
        except (OSError, SyntaxError, ValueError):
            return False
    return True


STARTED_WITH = code_print()      # the code this board is running
CODE_SEEN = [STARTED_WITH, 0.0]  # the newest print on disk, and when it was first seen
CODE_SETTLES = 15                # seconds an update has to stay as it is before the board starts again on it


def idle():
    """True when nothing runs that new code would cut off: no automatic check, refresh, Take action or question."""
    with WATCH_LOCK:
        return not WATCHING and UPDATING.get("status") != "running" and not any(job.get("status") == "running"
                                        for job in list(JOBS.values()) + list(ASKS.values()) + list(ACTS.values()))


def restart_on_new_code():
    """Start the board again when its code was updated, so a fix is not left waiting behind a running board.
    Waits for the update to settle and to compile, and never cuts off a check or a refresh."""
    now = code_print()
    if now == STARTED_WITH:
        CODE_SEEN[0] = now
        return
    if now != CODE_SEEN[0]:
        CODE_SEEN[0], CODE_SEEN[1] = now, time.time()
        return
    if time.time() - CODE_SEEN[1] < CODE_SETTLES:
        return
    if not idle():
        return
    with WATCH_LOCK:
        if not code_reads():
            CODE_SEEN[1] = time.time()      # look again once it has settled anew
            return
        import atexit
        atexit._run_exitfuncs()             # stops the servers the check keeps running, as leaving would
        os.execv(sys.executable, [sys.executable] + sys.argv)


def watch_loop():
    import watch
    time.sleep(3)
    while True:
        try:
            restart_on_new_code()
        except Exception:
            pass
        try:
            import update
            update.tick(idle)
        except Exception:
            pass
        try:
            for project in projects():
                # Each project can keep its own automatic check: on or off, and how often.
                config = board_config(project)
                if config.get("watch"):
                    every = max(1, int(config.get("watch_minutes") or 2)) * 60
                    last = watch.parse_time(watch.last_status(project).get("checked_at"))
                    age = (watch.utc_now() - last).total_seconds() if last else None
                    now_print = local_print(project)
                    # A commit, a push, a new branch, a checkout or a plan written on this machine is checked at once.
                    moved = project in LOCAL and now_print != LOCAL[project]
                    if age is None or age >= every - 5 or (moved and age >= SOONEST):
                        watch_once(project)
                    elif project not in LOCAL:
                        LOCAL[project] = now_print
        except Exception:
            pass
        time.sleep(5)


# ---- Connect: sign the automatic check in to the MCP servers the agents use (mcp.py) ----

CALLBACK = "http://127.0.0.1:%d/api/connect/callback" % PORT
PAGE = """<!doctype html><meta charset="utf-8"><title>Ticket board</title>
<body style="font: 16px system-ui; margin: 15vh auto; max-width: 30em; padding: 0 1em">
<h1 style="font-size: 20px">%s</h1><p>%s</p><p><a href="/?settings">Back to the board</a></p>"""


SIGN_INS = {"linear": "Linear", "wispr": "Wispr Flow", "linear-write": "Linear for Take action"}
SIGNED_IN = {"linear": "The automatic refresh reads your tickets from now on.",
             "linear-write": "Take action can change the tickets you ask it to from now on. The refresh still only reads.",
             "wispr": "The automatic refresh looks for your open tickets in your meeting notes from now on."}


def page(title, text):
    text = text[:1].upper() + text[1:]
    return (PAGE % (title, text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))).encode()


def check_everything():
    for project in projects():
        threading.Thread(target=watch_once, args=(project,), daemon=True).start()


def connect(source, token=None, site=None, email=None, project=None):
    import mcp
    import watch
    if project:
        # A key or token for one project only, used before the shared one.
        if not watch.known_project(project):
            raise ValueError("there is no project named %s" % project)
        if source not in watch.OWN_NAMES:
            raise ValueError("a project can keep its own sign-in for: %s" % ", ".join(watch.OWN_NAMES))
        if source == "wispr":
            watch.talk_forget_found("wispr", project)
            return {"open": mcp.start_sign_in(watch.own_name("wispr", project), mcp.WISPR_URL, CALLBACK)}
        if token is None:
            raise ValueError("give the token")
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
            raise ValueError(str(error))
        threading.Thread(target=watch_once, args=(project,), daemon=True).start()
        return {"connected": True}
    if source == "jira":
        try:
            watch.jira_save_token(site, email, token)
        except watch.Unreadable as error:
            raise ValueError(str(error))
        threading.Thread(target=check_everything, daemon=True).start()
        return {"connected": True}
    if source == "azure" and token is not None:
        try:
            watch.azure_save_token(token)
        except watch.Unreadable as error:
            raise ValueError(str(error))
        mcp.TRYING.pop("azure", None)
        threading.Thread(target=check_everything, daemon=True).start()
        return {"connected": True}
    if source == "slack":
        try:
            watch.slack_save_token(token or "")
        except watch.Unreadable as error:
            raise ValueError(str(error))
        threading.Thread(target=check_everything, daemon=True).start()
        return {"connected": True}
    if source == "linear":
        return {"open": mcp.start_sign_in("linear", mcp.LINEAR_URL, CALLBACK)}
    if source == "linear-write":
        return {"open": mcp.start_sign_in("linear-write", mcp.LINEAR_URL, CALLBACK, scope="read write")}
    if source == "wispr":
        return {"open": mcp.start_sign_in("wispr", mcp.WISPR_URL, CALLBACK)}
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
    raise ValueError("connect linear, azure, jira, wispr or slack")


def disconnect(source, site=None, project=None):
    import mcp
    import watch
    if project:
        if source not in watch.OWN_NAMES:
            raise ValueError("a project can keep its own sign-in for: %s" % ", ".join(watch.OWN_NAMES))
        mcp.forget(watch.own_name(source, project))
        watch.AZURE_ME.clear()
        if source in watch.TALKERS:
            watch.talk_forget_found(source, project)
        return {"disconnected": source}
    if source == "jira":
        if not watch.jira_site(site):
            raise ValueError("say which Jira site to forget")
        watch.jira_forget_token(watch.jira_site(site))
    elif source in ("linear", "linear-write", "wispr", "slack"):
        mcp.forget(source)
        if source == "slack":
            watch.talk_forget_found("slack")
    elif source == "azure":
        for organization in watch.azure_organizations():
            mcp.azure_mark(organization, False)
        watch.azure_forget_token()
        mcp.TRYING.pop("azure", None)
    else:
        raise ValueError("disconnect linear, azure, jira, wispr or slack")
    return {"disconnected": source}


class Board(BaseHTTPRequestHandler):
    server_version = "TicketsBoard/" + RUNNING_VERSION
    hosts = ("localhost:%d" % PORT, "127.0.0.1:%d" % PORT) + localname.hosts(LOCAL_NAME, PORT)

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
            if url.path in ("/", "/index.html") or PAGE_PATH.match(url.path):
                with open(os.path.join(HERE, "board", "index.html"), "rb") as handle:  # read each time, so an update shows on reload
                    return self.send(200, handle.read(), "text/html")
            if url.path == "/api/ping":
                with JOBS_LOCK:
                    refreshing = sorted(name for name, job in JOBS.items() if job["status"] == "running")
                import update
                return self.send(200, {"tickets_board": True, "pid": os.getpid(), "address": NAMED["address"] or URL,
                                       "naming": NAMED["pending"], "refreshing": refreshing, "busy": not idle(),
                                       "version": RUNNING_VERSION, "update": dict(update.notice(), run=dict(UPDATING) or None),
                                       "notices": latest_notices()})
            if url.path == "/api/update":
                import update
                return self.send(200, dict(update.status(force=bool(query.get("check"))), running=RUNNING_VERSION, run=dict(UPDATING) or None))
            if url.path == "/api/projects":
                return self.send(200, projects())
            if url.path == "/api/overview":
                return self.send(200, overview())
            if url.path == "/api/project/delete":
                return self.send(200, removal(query.get("project", [""])[0]))
            if url.path == "/api/state":
                project = query.get("project", [""])[0]
                state = load(project)
                folders(project, state)
                attach_chats(project, state)
                state["now"] = now()
                state["starters"] = starters(board_config())
                state["default_chat"] = default_chat(board_config(project))
                state["agent"] = board_config(project).get("agent")
                state["watch"] = watch_summary(project)
                state["acts"] = acts(project)
                state["asks"] = asks(project)
                import act
                state["act_ready"] = act.readiness(project)
                entry = project_entry(project)
                state["tracker"] = {"kind": tracker(entry), "site": (entry.get("jira") or {}).get("site")}
                return self.send(200, state)
            if url.path == "/api/refresh":
                project = check_name(query.get("project", [""])[0])
                config = board_config(project)
                answer = {key: value for key, value in last_job(project).items() if key not in ("_usage", "answer")}
                answer["next"] = {"agent": config["label"], "model": config.get("model") or "default",
                                  "effort": config.get("effort") or "default",
                                  "profile": config.get("profile_dir") or "default"}
                return self.send(200, answer)
            if url.path == "/api/settings":
                return self.send(200, settings(query.get("project", [""])[0]))
            if url.path == "/api/watch":
                import watch
                project = query.get("project", [""])[0]
                if project:
                    check_name(project)
                answer = watch_summary(project)
                if not query.get("quick"):     # the board polls with quick=1 while a check runs: no gh or az calls
                    # With a project, only the sources it reads; without one, every account on this machine.
                    answer["ready"] = watch.readiness(project or None)
                return self.send(200, answer)
            if url.path == "/api/connect/callback":
                import mcp
                state = query.get("state", [""])[0]
                name = SIGN_INS.get((mcp.waiting_for(state) or "").split(":")[0], "The account")
                if query.get("error"):
                    return self.send(200, page("%s was not connected" % name, "The sign-in was cancelled or refused. Press Connect again to retry."), "text/html")
                try:
                    source = mcp.finish_sign_in(state, query.get("code", [""])[0], query.get("iss", [""])[0] or None)
                except mcp.Failed as error:
                    return self.send(400, page("%s was not connected" % name, "%s." % error), "text/html")
                check_everything()
                return self.send(200, page("%s is connected" % SIGN_INS.get(source.split(":")[0], name),
                                           SIGNED_IN.get(source.split(":")[0], "") + " You can close this tab."), "text/html")
            if url.path == "/api/ask":
                return self.send(200, ask_view(query.get("project", [""])[0], query.get("ticket", [""])[0]))
            if url.path == "/api/act/options":
                return self.send(200, act_options(query.get("project", [""])[0], query.get("ticket", [""])[0]))
            if url.path == "/api/history":
                number = lambda name: int(query[name][0]) if query.get(name) else None
                return self.send(200, history_page(query.get("project", [""])[0], before=number("before"), after=number("after"),
                                                   limit=max(1, min(200, number("limit") or 50))))
        except ValueError as error:
            return self.send(400, {"error": str(error)})
        return self.send(404, {"error": "not found"})

    def do_POST(self):
        if not self.allowed() or self.headers.get("Origin") is None:
            return self.send(403, {"error": "forbidden"})
        path = urlparse(self.path).path
        if path not in ("/api/decide", "/api/refresh", "/api/refresh/cancel", "/api/settings", "/api/project", "/api/project/order",
                        "/api/project/delete", "/api/connect", "/api/disconnect", "/api/watch/run", "/api/act", "/api/ask", "/api/update"):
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
            if path == "/api/project":
                if not isinstance(body, dict):
                    raise ValueError("send an object")
                save_project(body)
                return self.send(200, settings(body["project"]))
            if path == "/api/project/order":
                save_order(body.get("order") if isinstance(body, dict) else None)
                return self.send(200, overview())
            if path == "/api/project/delete":
                if not isinstance(body, dict):
                    raise ValueError("send an object")
                return self.send(200, remove_project(body.get("project"), body.get("confirm")))
            if path in ("/api/connect", "/api/disconnect"):
                import mcp
                try:
                    text = lambda key: body.get(key) if isinstance(body.get(key), str) else None  # noqa: E731
                    if path == "/api/connect":
                        return self.send(200, connect(body.get("source"), text("token"), text("site"), text("email"), text("project")))
                    return self.send(200, disconnect(body.get("source"), text("site"), text("project")))
                except mcp.Failed as error:
                    return self.send(502, {"error": "Could not connect: %s" % error})
            if path == "/api/refresh":
                return self.send(200, start_refresh(body.get("project")))
            if path == "/api/update":
                return self.send(200, start_update(body.get("to") if isinstance(body, dict) else None))
            if path == "/api/act":
                if not isinstance(body, dict):
                    raise ValueError("send an object")
                if body.get("close"):
                    return self.send(200, close_act(check_name(body.get("project")), str(body.get("ticket") or "").upper()))
                if body.get("status") or body.get("comment") or body.get("assignee") or body.get("label"):
                    return self.send(200, act_direct(body.get("project"), body.get("ticket"), body.get("status"), body.get("comment"),
                                                     body.get("assignee"), body.get("label")))
                return self.send(200, start_act(body.get("project"), body.get("ticket"), body.get("text")))
            if path == "/api/ask":
                if not isinstance(body, dict):
                    raise ValueError("send an object")
                if body.get("clear"):
                    return self.send(200, clear_ask(body.get("project"), body.get("ticket")))
                if body.get("cancel"):
                    return self.send(200, cancel_ask(body.get("project"), body.get("ticket")))
                if body.get("confirm"):
                    return self.send(200, confirm_ask(body.get("project"), body.get("ticket"), body.get("choice")))
                return self.send(200, start_ask(body.get("project"), body.get("ticket"), body.get("text")))
            if path == "/api/watch/run":
                return self.send(200, check_now(body.get("project"), body.get("ticket"), body.get("agent") is True))
            if path == "/api/refresh/cancel":
                job = JOBS.get(check_name(body.get("project")))
                if job:
                    stop_job(job, "cancelled")
                return self.send(200, job or {"status": "idle"})
            fresh = (body.get("action") == "add" and isinstance(body.get("key"), str)
                     and body["key"].strip().upper() not in load(check_name(body.get("project")))["decisions"]["added"])
            decisions = decide(body.get("project"), body.get("action"), body.get("key"),
                               body.get("until"), body.get("note"))
            if fresh:
                # A ticket added by hand is read at once: a refresh starts, or runs again after the one running now.
                check_now(body.get("project"), changed=True)
            return self.send(200, decisions)
        except (ValueError, TypeError) as error:
            return self.send(400, {"error": str(error)})


def running():
    try:
        with urllib.request.urlopen(URL + "/api/ping", timeout=1) as response:
            return json.load(response).get("tickets_board") is True
    except Exception:
        return False


def address(wait=0):
    """The address to give a person: the board's own name when it works, else localhost.
    wait: seconds to give a board that has just started to find out."""
    if NAMED["address"]:
        return NAMED["address"]
    for _ in range(int(wait * 10) + 1):
        try:
            with urllib.request.urlopen(URL + "/api/ping", timeout=1) as response:
                body = json.load(response)
        except Exception:
            return URL
        if not body.get("naming"):
            return body.get("address") or URL
        if wait:
            time.sleep(0.1)
    return URL


def named(found):
    NAMED.update(address=found, pending=False)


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
        return {"error": "an agent refresh is running for %s; wait for it, or pass --force to end it" % ", ".join(refreshing)}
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
        if LOCAL_NAME:
            NAMED["pending"] = True
            threading.Thread(target=localname.keep, args=(LOCAL_NAME, PORT, Board, named), daemon=True).start()
        threading.Thread(target=watch_loop, daemon=True).start()
        # `tickets board stop` ends the board with this signal. Leaving the usual way stops the servers the check keeps running.
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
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
    return {"board": address(wait=5), "running": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    shower = sub.add_parser("show")
    shower.add_argument("--project", required=True)
    shower.add_argument("--full", action="store_true", help="the whole saved run, as a report reads it")
    shower.add_argument("--ticket", help="with --full: only this ticket, its sub-issues, mismatches and history")
    saver = sub.add_parser("save")
    saver.add_argument("--project", required=True)
    saver.add_argument("--file", help="the run's JSON file; standard input when left out")
    for name in ("dismiss", "restore", "snooze", "wake", "add", "drop"):
        one = sub.add_parser(name, help={"add": "follow a ticket by hand, whoever it is assigned to (--note: why)",
                                         "drop": "stop following a ticket added by hand"}.get(name))
        one.add_argument("--project", required=True)
        one.add_argument("key")
        one.add_argument("--until")
        one.add_argument("--note")
    sub.add_parser("serve").add_argument("--ensure", action="store_true")
    sub.add_parser("stop").add_argument("--force", action="store_true")
    args = parser.parse_args()
    try:
        if args.command == "show":
            result = show(args.project, full=args.full, ticket=args.ticket)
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
