---
name: tickets-setup
description: Set up a project for the /tickets morning check and the chat-title icons. Asks where the project's repositories are, its ticket prefixes and where its pull requests live, then saves it. Use when /tickets finds a folder that belongs to no project, or when asked to add, change or list ticket projects, or /tickets-setup.
---

# Set up a project for /tickets

Projects live in the projects file (`~/.config/tickets-board/projects.json`). Each entry has a root folder (every git repository directly inside it belongs to the project), ticket prefixes, Azure DevOps repositories and GitHub owners. An entry can also name its ticket tracker and keep settings of its own; saving with `--replace` keeps those, and the board's Settings tab for the project changes them. The ticket check reads that file, and so does the optional chat-title hook of the Claude desktop app.

Run every command below from the project's folder. If your shell does not keep its folder between commands, put `cd <folder> &&` in front of each one.

Every script here is behind one command, `tickets`. <!-- TICKETS_BIN -->

Never edit the file by hand here: the script validates and writes it. Never fetch, commit or change a repository during setup.

## 1. See what is already known

Run this from the session's working folder:

```bash
tickets gather --which
```

- `"project"` is filled in: this folder is already set up. Say which project it is and show its settings. Stop there unless the user asked to change it; to change it, go on with its current values as the defaults and save with `--replace`.
- `"project": null` with a `setup` block: a new project. `setup.candidates` are guesses read from the repositories here, best first: a root folder, the repositories in it, the ticket prefixes seen in branch names and commit subjects, and the Azure DevOps and GitHub locations read from the remotes.
- `"project": null` with `"setup": null`: there is no repository here. Ask the user for the project's folder, then run the same command again from that folder.

## 2. Ask, with the guesses as the first choice

Ask everything in one go, up to four questions: with the agent's question tool when it has one (Claude Code's AskUserQuestion), otherwise as one numbered message. Put the guessed value first and mark it "(Recommended)". Skip a question whose answer the user already gave in their message.

1. **Root folder.** With one candidate, offer it. When there are two candidates, offer both: the parent folder that holds several repositories ("all of these are one project": list them) and the single repository. Unrelated repositories that merely sit side by side must not share a project, so name the repositories in the option's description.
2. **Name.** Offer `setup.suggested_name`. Lower-case letters, digits and dashes; it is what the user types in `/tickets <name>`.
3. **Ticket prefixes.** Offer the guessed list, and the single most common one alone. No guess: ask what a ticket id looks like (`ABC-123`) and take the part before the dash.
4. **Pull requests.** Offer what the remotes show (Azure DevOps project and repository, GitHub owner). Offer "none of these" when the list is empty or wrong.

A project with no tracker prefix or no pull-request host is fine: leave that part empty and say what `/tickets` will then skip.

## 3. Save

```bash
tickets gather --add <name> --root <folder> --prefixes ABC,DEF --azure <project>/<repository> --github <owner>
```

Repeat `--azure` and `--github` for each one, and leave a flag out when there is nothing for it. When the project's tickets are in Jira, add `--jira <site>` (such as `acme.atlassian.net`) and give its Jira project keys as `--prefixes`; the user then adds their Atlassian email and an API token under Accounts in the board's Settings, which is theirs to type, never yours. Add `--replace` only when changing a project that exists and the user asked for that. The script prints `"saved": true` with the entry, or `"saved": false` with the reason; on a refusal, tell the user the reason and ask again for that one value.

## 4. Check it and hand back

Run `tickets gather --which` once more from the same folder and confirm it now names the new project.

Then say, in a few lines: the project's name, its folder and how many repositories it holds, its prefixes, and where its pull requests are read from. Add anything that will not work yet, such as a tool the ticket check needs for this project that this agent does not have (a Linear connector, an Azure DevOps MCP server, `gh`).

When this skill was started by `/tickets`, go straight back to it and carry on with the check for the new project without asking. When the user ran `/tickets-setup` themselves, stop after the summary.
