"""Where things live. The code is this repository; settings and saved runs are outside it.

  TICKETS_HOME          settings and data   default ~/.config/tickets-board
  TICKET_PROJECTS_FILE  the projects file   default <home>/projects.json
  TICKETS_CACHE         run files and logs  default ~/.cache/tickets-board
"""
import os

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIN = os.path.join(REPO, "bin", "tickets")
HOME = os.path.expanduser(os.environ.get("TICKETS_HOME") or "~/.config/tickets-board")
CACHE = os.path.expanduser(os.environ.get("TICKETS_CACHE") or "~/.cache/tickets-board")
# Where the projects file was kept before this was a repository of its own.
LEGACY_PROJECTS = os.path.expanduser("~/.claude/ticket-projects.json")


def projects_file():
    named = os.environ.get("TICKET_PROJECTS_FILE")
    if named:
        return os.path.expanduser(named)
    current = os.path.join(HOME, "projects.json")
    if not os.path.exists(current) and os.path.exists(LEGACY_PROJECTS):
        return LEGACY_PROJECTS
    return current
