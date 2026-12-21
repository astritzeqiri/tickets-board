#!/usr/bin/env python3
"""Start the board when you log in to this Mac, and show in the menu bar that it is running.

  tickets autostart on       start the board at login, and now; add the menu bar icon
  tickets autostart off      stop doing that, and stop the board and the icon
  tickets autostart status   what is set up and what is running

macOS only. It writes two files into ~/Library/LaunchAgents (the board, and the menu bar
icon) and nothing else. macOS starts the board again if it ever quits. The icon is a small
Swift app built once from integrations/macos into the cache folder; it also shows the board's
notices as macOS notifications. Without Apple's Command Line Tools the board still starts at
login and the icon is left out.
"""
import json
import os
import plistlib
import shutil
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import paths  # noqa: E402

BOARD = "com.tickets-board.board"
MENU = "com.tickets-board.menubar"
AGENTS = os.path.expanduser("~/Library/LaunchAgents")
SOURCE = os.path.join(paths.REPO, "integrations", "macos", "TicketsBoardMenu.swift")
# An app, not a bare program: macOS shows notifications only for an app with a bundle id.
APP = os.path.join(paths.CACHE, "menubar", "TicketsBoardMenu.app")
HELPER = os.path.join(APP, "Contents", "MacOS", "TicketsBoardMenu")
OLD_HELPER = os.path.join(paths.CACHE, "menubar", "TicketsBoardMenu")  # before it was an app
LSREGISTER = "/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"
# The app's own id, apart from the login item's name. Changed once: macOS had kept a blank icon for the first id,
# from before the app had one, and showed it on every notification.
APP_ID = "com.tickets-board.app"
INFO = {"CFBundleIdentifier": APP_ID, "CFBundleName": "Ticket board", "CFBundleDisplayName": "Ticket board",
        "CFBundleExecutable": "TicketsBoardMenu", "CFBundlePackageType": "APPL", "CFBundleShortVersionString": "1.0",
        "CFBundleVersion": "1", "CFBundleIconFile": "AppIcon", "LSUIElement": True, "LSMinimumSystemVersion": "11.0"}
PASSED_ON = ("TICKETS_HOME", "TICKETS_CACHE", "TICKET_PROJECTS_FILE", "TICKETS_BOARD_PORT", "TICKETS_BOARD_NAME")
QUIET = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}


def domain():
    return "gui/%d" % os.getuid()


def plist_path(label):
    return os.path.join(AGENTS, label + ".plist")


def loaded(label):
    """True when macOS is keeping this job. Cheap enough to ask every time."""
    if sys.platform != "darwin":
        return False
    return subprocess.run(["launchctl", "print", "%s/%s" % (domain(), label)], **QUIET).returncode == 0


def alive(label):
    """True when the job's program is running now. A job stays loaded after its program quits."""
    if sys.platform != "darwin":
        return False
    done = subprocess.run(["launchctl", "print", "%s/%s" % (domain(), label)], capture_output=True, text=True)
    return done.returncode == 0 and any(line.strip().startswith("pid = ") for line in done.stdout.splitlines())


def environment():
    # A login item gets a bare PATH, and the Check with agent button needs the agent, gh and npx: pass ours on.
    values = {"PATH": os.environ.get("PATH", "/usr/bin:/bin:/usr/sbin:/sbin")}
    for name in PASSED_ON:
        if os.environ.get(name):
            values[name] = os.environ[name]
    return values


def unload(label):
    if not loaded(label):
        return
    subprocess.run(["launchctl", "bootout", "%s/%s" % (domain(), label)], **QUIET)
    for _ in range(50):
        if not loaded(label):
            break
        time.sleep(0.1)


def load(label, job):
    """Write the job's file and hand it to macOS. Leaves a job alone when nothing about it changed."""
    path = plist_path(label)
    job = dict(job, Label=label)
    try:
        with open(path, "rb") as handle:
            same = plistlib.load(handle) == job
    except (OSError, ValueError):
        same = False
    if same and loaded(label):
        if not alive(label):  # hidden or quit: start it again
            subprocess.run(["launchctl", "kickstart", "%s/%s" % (domain(), label)], **QUIET)
        return None
    unload(label)
    os.makedirs(AGENTS, exist_ok=True)
    with open(path, "wb") as handle:
        plistlib.dump(job, handle)
    done = subprocess.run(["launchctl", "bootstrap", domain(), path], capture_output=True, text=True)
    if done.returncode != 0:
        return (done.stderr or done.stdout).strip() or "launchctl could not load %s" % path
    return None


def build_helper():
    """Build the menu bar icon. Returns None when it is ready, or why it is not."""
    if subprocess.run(["xcode-select", "-p"], **QUIET).returncode != 0 or not shutil.which("swiftc"):
        return "left out: Apple's Command Line Tools are not installed (xcode-select --install)"
    info = os.path.join(APP, "Contents", "Info.plist")
    try:
        with open(info, "rb") as handle:
            same_info = plistlib.load(handle) == INFO
    except (OSError, ValueError):
        same_info = False
    if same_info and os.path.exists(HELPER) and os.path.getmtime(HELPER) >= os.path.getmtime(SOURCE):
        return None
    os.makedirs(os.path.dirname(HELPER), exist_ok=True)
    with open(info, "wb") as handle:
        plistlib.dump(INFO, handle)
    done = subprocess.run(["swiftc", "-O", "-swift-version", "5", "-o", HELPER, SOURCE],
                          capture_output=True, text=True)
    if done.returncode != 0:
        return "left out: it did not build (%s)" % ((done.stderr or done.stdout).strip().splitlines() or ["no output"])[-1]
    make_icon()
    # Signed for this Mac only, so macOS keeps one notification permission for it across rebuilds.
    subprocess.run(["codesign", "--force", "--sign", "-", "--identifier", APP_ID, APP], **QUIET)
    # Tell macOS where the app is, so its notifications are let through. Not from /tmp: macOS refuses them there.
    os.utime(APP)  # a newer date makes macOS read the icon again
    subprocess.run([LSREGISTER, "-f", APP], **QUIET)
    if os.path.isfile(OLD_HELPER):
        os.remove(OLD_HELPER)
    return None


def make_icon():
    """The app's icon, drawn by the helper itself (the board's tab icon). Without it macOS shows a blank one."""
    folder = os.path.join(os.path.dirname(APP), "AppIcon.iconset")
    resources = os.path.join(APP, "Contents", "Resources")
    shutil.rmtree(resources, ignore_errors=True)
    os.makedirs(resources)
    if subprocess.run([HELPER, "--icon", folder], **QUIET).returncode == 0:
        subprocess.run(["iconutil", "-c", "icns", "-o", os.path.join(resources, "AppIcon.icns"), folder], **QUIET)
    shutil.rmtree(folder, ignore_errors=True)


def status(extra=None):
    import state
    helper = "running" if alive(MENU) else "hidden (tickets autostart on shows it again)" if loaded(MENU) else "off"
    answer = {"autostart": os.path.exists(plist_path(BOARD)), "kept_running_by_macos": loaded(BOARD),
              "board": state.address(wait=5), "board_running": state.running(), "menu_bar_icon": helper,
              "log": os.path.join(paths.CACHE, "board.log")}
    answer.update(extra or {})
    return answer


def refresh_menu():
    """After an update: rebuild the menu bar icon if it is in use and its code changed, and start the new one.
    Returns a note when it could not be rebuilt, else None."""
    try:
        with open(plist_path(MENU), "rb") as handle:
            ours = plistlib.load(handle).get("ProgramArguments", [None])[0] == HELPER
    except (OSError, ValueError, IndexError):
        ours = False
    if not ours or not loaded(MENU):   # no icon, or one another copy of the board runs (a scratch copy, say)
        return None
    built_at = os.path.getmtime(HELPER) if os.path.exists(HELPER) else None
    note = build_helper()
    if note is None and os.path.exists(HELPER) and os.path.getmtime(HELPER) != built_at:
        subprocess.run(["launchctl", "kickstart", "-k", "%s/%s" % (domain(), MENU)], **QUIET)
    return note


def on():
    import state
    if state.running() and not loaded(BOARD):
        # A board started by hand holds the port: stop it first. This refuses while a refresh runs.
        stopped = state.stop(False)
        if stopped.get("error"):
            return stopped
    busy = state.busy()
    if busy:
        return {"error": "an agent refresh is running for %s; wait for it, then run this again" % ", ".join(busy)}
    os.makedirs(paths.CACHE, exist_ok=True)
    log = os.path.join(paths.CACHE, "board.log")
    problem = load(BOARD, {
        "ProgramArguments": [sys.executable, os.path.join(paths.REPO, "tickets", "state.py"), "serve"],
        "EnvironmentVariables": environment(),
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 10,
        # No "Background" process type: macOS would slow its disk and network use, and a check runs hundreds of git commands.
        "StandardOutPath": log,
        "StandardErrorPath": log,
    })
    if problem:
        return {"error": problem}
    for _ in range(50):
        if state.running():
            break
        time.sleep(0.1)
    built_at = os.path.getmtime(HELPER) if os.path.exists(HELPER) else None
    note = build_helper()
    if note is None:
        if built_at is not None and os.path.getmtime(HELPER) != built_at and alive(MENU):
            # Rebuilt under a running icon: macOS refuses its notifications until the new one runs.
            subprocess.run(["launchctl", "kickstart", "-k", "%s/%s" % (domain(), MENU)], **QUIET)
        note = load(MENU, {
            "ProgramArguments": [HELPER, "http://127.0.0.1:%d" % state.PORT, state.URL, sys.executable, paths.BIN,
                                 "%s/%s" % (domain(), BOARD)],
            "EnvironmentVariables": environment(),
            "RunAtLoad": True,
            "KeepAlive": {"SuccessfulExit": False},  # back after a crash, not after Quit
            "ProcessType": "Interactive",
            "LimitLoadToSessionType": "Aqua",
        })
    return status({"menu_bar_icon": note} if note else None)


def off():
    import state
    busy = state.busy()
    if busy and "--force" not in sys.argv:
        return {"error": "an agent refresh is running for %s; wait for it, or pass --force to end it" % ", ".join(busy)}
    for label in (MENU, BOARD):
        unload(label)
        if os.path.exists(plist_path(label)):
            os.remove(plist_path(label))
    return status()


def main():
    command = sys.argv[1] if len(sys.argv) > 1 else "status"
    if command not in ("on", "off", "status"):
        sys.exit(__doc__.strip())
    if sys.platform != "darwin":
        sys.exit("error: autostart is for macOS. On another system, run `tickets serve` from your own login scripts.")
    result = {"on": on, "off": off, "status": status}[command]()
    print(json.dumps(result, indent=1))
    return 1 if result.get("error") else 0


if __name__ == "__main__":
    sys.exit(main())
