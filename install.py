#!/usr/bin/env python3
"""Install the ticket check for the AI agents on this machine.

  ./install.py                     install for every agent found here
  ./install.py --agent codex       only for the agents named (repeatable)
  ./install.py --skills-dir PATH   also into any other folder an agent reads skills from
  ./install.py --uninstall         remove what this installed; settings and saved runs are kept
  ./install.py --refresh           write again only the skills already installed from here (after an update)

It writes four skills (tickets, tickets-setup, ticket-check, ticket-take-action) into each agent's skills folder, links the
`tickets` command into ~/.local/bin, and creates the settings folder with a starter
board.json. It touches nothing else, and never an agent's own settings.
"""
import argparse
import json
import os
import shutil
import sys

REPO = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.join(REPO, "tickets"))
import paths  # noqa: E402

# Where each agent reads personal skills from, and the folder that shows the agent is installed.
AGENTS = {
    "claude": ("~/.claude/skills", "~/.claude"),
    "codex": ("~/.codex/skills", "~/.codex"),
    "cursor": ("~/.cursor/skills", "~/.cursor"),
    "gemini": ("~/.gemini/skills", "~/.gemini"),
    "opencode": ("~/.config/opencode/skills", "~/.config/opencode"),
    "agents": ("~/.agents/skills", "~/.agents"),
}
SKILLS = ("tickets", "tickets-setup", "ticket-check", "ticket-take-action")
MARKER = "<!-- TICKETS_BIN -->"
STAMP = "<!-- installed from %s; edit it there and run install.py again -->" % REPO


def skill_text(name, file="SKILL.md"):
    with open(os.path.join(REPO, "skills", name, file), encoding="utf-8") as handle:
        text = handle.read()
    where = "If the shell cannot find it, call it by its full path: `%s`." % paths.BIN
    return text.replace(MARKER, where).rstrip("\n") + "\n\n" + STAMP + "\n"


def skill_files(name):
    """SKILL.md and the pages beside it that the skill tells the agent to read."""
    return sorted(file for file in os.listdir(os.path.join(REPO, "skills", name)) if file.endswith(".md"))


def ours(folder):
    """True for a skill folder this installer wrote, or one that does not exist yet."""
    path = os.path.join(folder, "SKILL.md")
    if not os.path.exists(path):
        return not os.path.exists(folder) or not os.listdir(folder)
    with open(path, encoding="utf-8") as handle:
        return "<!-- installed from " in handle.read()


def install_skills(root, force):
    done = []
    for name in SKILLS:
        folder = os.path.join(root, name)
        if not ours(folder) and not force:
            print("  skipped %s: it holds a skill this installer did not write (--force replaces its SKILL.md)" % folder)
            continue
        os.makedirs(folder, exist_ok=True)
        for file in skill_files(name):
            with open(os.path.join(folder, file), "w", encoding="utf-8") as handle:
                handle.write(skill_text(name, file))
        done.append(name)
    return done


def installed_here(root):
    """True when this folder holds a skill this clone installed."""
    for name in SKILLS:
        try:
            with open(os.path.join(root, name, "SKILL.md"), encoding="utf-8") as handle:
                if STAMP in handle.read():
                    return True
        except OSError:
            pass
    return False


def remembered_dirs(add=()):
    """The other skills folders named with --skills-dir, kept in the settings folder so --refresh finds them again."""
    path = os.path.join(paths.HOME, "install.json")
    try:
        with open(path, encoding="utf-8") as handle:
            known = json.load(handle).get("skills_dirs") or []
    except (OSError, ValueError, AttributeError):
        known = []
    wanted = list(dict.fromkeys(known + list(add)))
    if wanted != known:
        os.makedirs(paths.HOME, exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"skills_dirs": wanted}, handle, indent=1)
            handle.write("\n")
    return wanted


def remove_skills(root):
    for name in SKILLS:
        folder = os.path.join(root, name)
        path = os.path.join(folder, "SKILL.md")
        if os.path.exists(path) and ours(folder):
            for file in skill_files(name):
                if os.path.exists(os.path.join(folder, file)):
                    os.remove(os.path.join(folder, file))
            if not os.listdir(folder):
                os.rmdir(folder)
            print("  removed %s" % path)


def link_command(remove=False):
    folder = os.path.expanduser("~/.local/bin")
    link = os.path.join(folder, "tickets")
    if os.path.islink(link) and os.path.realpath(link) == os.path.realpath(paths.BIN):
        if remove:
            os.remove(link)
            print("  removed %s" % link)
        return link
    if remove:
        return None
    if os.path.lexists(link):
        print("  %s exists and is something else; left alone. The skills call %s by its full path." % (link, paths.BIN))
        return None
    os.makedirs(folder, exist_ok=True)
    os.symlink(paths.BIN, link)
    return link


def starter_settings():
    os.makedirs(paths.HOME, exist_ok=True)
    target = os.path.join(paths.HOME, "board.json")
    if os.path.exists(target):
        return False
    agent = "claude" if shutil.which("claude") or not shutil.which("codex") else "codex"
    with open(target, "w", encoding="utf-8") as handle:
        json.dump({"agent": agent, "model": None, "effort": None, "timeout_minutes": 25}, handle, indent=1)
        handle.write("\n")
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--agent", action="append", choices=sorted(AGENTS), help="repeatable; default: every agent found")
    parser.add_argument("--skills-dir", action="append", default=[], help="another skills folder to install into")
    parser.add_argument("--force", action="store_true", help="replace a tickets skill this installer did not write")
    parser.add_argument("--uninstall", action="store_true")
    parser.add_argument("--refresh", action="store_true", help="write again the skills already installed from this folder")
    args = parser.parse_args()

    if args.refresh:
        folders = [os.path.expanduser(where) for where, _ in AGENTS.values()] + remembered_dirs()
        for root in dict.fromkeys(folders):
            if installed_here(root):
                print("skills    %s  (%s)" % (root, ", ".join(install_skills(root, False))))
        return 0

    names = args.agent or [name for name, (_, sign) in AGENTS.items() if os.path.isdir(os.path.expanduser(sign))]
    roots = [(name, os.path.expanduser(AGENTS[name][0])) for name in names]
    roots += [("custom", os.path.expanduser(path)) for path in args.skills_dir]
    if args.skills_dir and not args.uninstall:
        remembered_dirs([os.path.expanduser(path) for path in args.skills_dir])

    if args.uninstall:
        for _, root in roots:
            remove_skills(root)
        if sys.platform == "darwin":
            import autostart
            if any(os.path.exists(autostart.plist_path(label)) for label in (autostart.BOARD, autostart.MENU)):
                import subprocess
                if subprocess.call([sys.executable, os.path.join(REPO, "tickets", "autostart.py"), "off"],
                                   stdout=subprocess.DEVNULL) == 0:
                    print("  removed the login items (autostart)")
                else:
                    print("  the login items are still there: run `%s autostart off` when no refresh is running" % paths.BIN)
        link_command(remove=True)
        print("Settings and saved runs are still in %s." % paths.HOME)
        return 0

    if not roots:
        print("No agent found. Name one with --agent, or a skills folder with --skills-dir.")
        print("Any agent can also be told: \"Read %s and follow it.\"" % os.path.join(REPO, "skills", "tickets", "SKILL.md"))
    for name, root in roots:
        done = install_skills(root, args.force)
        if done:
            print("%-9s %s  (%s)" % (name, root, ", ".join(done)))
    link = link_command()
    if link:
        print("command   %s -> %s" % (link, paths.BIN))
        if os.path.dirname(link) not in os.environ.get("PATH", "").split(os.pathsep):
            print("          ~/.local/bin is not on your PATH; the skills use the full path, so this is optional.")
    print("settings  %s%s" % (paths.HOME, "  (board.json created)" if starter_settings() else ""))
    print("\nNext: open your agent in a project folder and ask for a ticket check (\"/tickets\", or \"run the tickets skill\").")
    print("Check the machine with: %s doctor" % paths.BIN)
    return 0


if __name__ == "__main__":
    sys.exit(main())
