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


def projects_file():
    named = os.environ.get("TICKET_PROJECTS_FILE")
    if named:
        return os.path.expanduser(named)
    return os.path.join(HOME, "projects.json")
