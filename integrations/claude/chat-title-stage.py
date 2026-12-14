#!/usr/bin/env python3
"""Claude Code Stop hook: keeps a ticket chat's sidebar title in step with the ticket's stage.

Optional, and for the Claude desktop app only. See README.md beside this file.
"""
import os
import runpy
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
try:
    runpy.run_path(os.path.join(REPO, "tickets", "stage.py"), run_name="__main__")
except SystemExit:
    pass
except Exception:
    pass
sys.exit(0)
