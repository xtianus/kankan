# Installing and updating kankan from its releases — functional specification (not implemented)

One command installs kankan, `kankan update` updates it, and kankan says when a new version is available. No clone of the kankan repository is needed. The versions users get are the ones published as GitHub releases, which GitHub builds by itself when the maintainer pushes a version tag.

Changes [operations F§9.1 and F§9.2](workflowops_spec_functional.md#91-user-commands), [operations F§4](workflowops_spec_functional.md#4-kankan-doctor) and the installation and update sections of the [user manual](../docs/user-manual.md#2-installation).

## 1. Problem

To install kankan, a user clones its repository and gives the clone to `pipx`. To update it, they pull the clone, compare two version numbers, stop the agents in every project, reinstall, reinstall the skills and start every project again. Forgetting to stop a project leaves its agents unable to finish their cards ([agents F§11](workflowagents_spec_functional.md#11-version-mismatch)). Nothing tells the user that a new version exists.

## 2. Releases

A **release** is a version of kankan published on the [releases page](https://github.com/xtianus/kankan/releases) of its GitHub repository: a version tag such as `v0.3.7`, notes on what changed, and the files that install exactly that version.

- **A version tag publishes a release.** When a tag such as `v0.3.7` reaches the repository, GitHub builds and publishes that release by itself within a few minutes. Creating the tag is the maintainer's decision to release: merging into `main` alone publishes nothing.
- The maintainer creates the tag on `main`, after merging, and pushes both:

  ```bash
  git tag v0.3.7 && git push origin main v0.3.7
  ```

  The `kankan release` command proposed in the card [e3rBikc8](https://trello.com/c/e3rBikc8) can later create and push the tag at the end of its merge. Nothing in this specification changes then: a tag publishes a release whoever creates it.
- Before publishing, GitHub checks that the tag is on `main`, that it names the version kankan has there, that it is higher than the latest release, and, on a clean machine, that the installation script installs it and `kankan --version` then prints it. When a check fails, nothing is published, the previous release remains the latest, and GitHub notifies the maintainer with the reason. The maintainer can start the publication again from the repository's page on GitHub, when the cause was temporary, or correct the problem and tag a new version.
- The project's test suite is not run by GitHub: it runs before the tag, when the cards are integrated or in the release command of that card.
- The notes list what was merged into `main` since the previous release: one line for each card or commit, with its title.
- A published release never changes. A mistake is corrected by a new version. The latest release is therefore always the highest version.

The first release is the version that brings this feature. Earlier versions have none.

## 3. Installing

The user runs, as their normal user and in any folder:

```bash
curl -fsSL https://github.com/xtianus/kankan/releases/latest/download/install.sh | bash
```

It installs the latest release. The same address with a version in it installs that version:

```bash
curl -fsSL https://github.com/xtianus/kankan/releases/download/v0.3.7/install.sh | bash
```

The script asks nothing. In order, it:

1. **checks the machine** before changing anything: Linux, Python ≥ 3.10 with virtual environments, Git ≥ 2.38, tmux ≥ 3.2 and `pipx`. It lists everything missing or too old at once and stops. For what is missing it prints the command that installs it where `apt` is available (`sudo apt install …`); for what is too old it prints the version found and the one needed, and says that the distribution's package or the distribution must be upgraded. It never uses `sudo`. Run through `sudo`, it refuses and says to run it as the normal user;
2. **checks that kankan is not running** ([§3.1](#31-kankan-already-installed));
3. **installs kankan** for the user, with `pipx` as today;
4. **installs the agent skills**, as `kankan skill install` does. A folder of the user's in the way is reported and left alone, as today;
5. **checks the PATH**: when `kankan` is not found by a new login shell, it adds its folder to the user's PATH as `pipx ensurepath` does, and says that a new login is needed;
6. ends with the installed version and the next steps: `kankan doctor`, then `kankan init <board-url>` in a project.

Claude Code, Codex and Devin are not installed: `kankan doctor` reports the missing ones. If a step fails or the user interrupts the script, it stops with the reason, and a kankan that was already installed goes on working in its previous version.

### 3.1 kankan already installed

- With no project running, the script replaces the installed kankan with its own version, whatever way `pipx` installed it before, including from a clone. The clone is no longer needed and is left alone.
- An editable installation, which runs a developer's checkout, is not replaced: the script changes nothing and says how to remove it first.
- With a project running ([§4](#4-kankan-update)), the script changes nothing. It lists the folders of the running projects and says to run `kankan update` instead, or, for a kankan that does not have that command yet, to run `kankan stop` in each folder, the script again, then `kankan start` in each.

## 4. `kankan update`

`kankan update` installs the latest release. `kankan update 0.3.7` installs that version, also when it is older than the installed one. The command works in any folder and concerns the whole machine, since all the projects of a user share one kankan.

1. It finds the version to install and checks its requirements. When that version is already installed, it says so and changes nothing. Without a version, it never installs one older than the installed kankan: it says that the installed one is newer than the latest release.
2. It looks for the user's projects running on the machine, whatever folder they are in. A project is **running** when its dispatcher or at least one of its agents is. A project that is only set to start at boot is not running: it is left as it is and starts with the installed version at the next boot. With none running, it goes on without asking. Otherwise it lists them and asks:

   > kankan 0.3.6 → 0.3.9
   > These projects are running and will be stopped, then started again:
   >   /home/me/coding/shop (3 agents)
   >   /home/me/coding/blog (1 agent)
   > Work in progress is interrupted and resumes after the update. Go on? [y/N]

3. It stops each project as an immediate `kankan stop` does, installs the version, installs the skills, and starts again each project it stopped, as `kankan start` does. Cards stay with their agents and resume, and a start at boot that was enabled is enabled again.
4. It ends with the installed version, the address of the release notes and the state of each project.

The command takes no notice of a `kankan resolve` that is open: as after any `kankan stop`, the user finishes it by hand.

**Declining** changes nothing. The command says that a user who prefers to let the agents finish can run `kankan stop --graceful` in each project, `kankan update`, and then `kankan start` in each.

**Without a terminal** it does not ask: it changes nothing while a project is running, unless `--yes` is given.

**When something fails:**

| Failure | Result |
|---|---|
| GitHub cannot be reached, or the version does not exist | nothing is stopped or changed |
| a requirement of the new version is missing or too old | nothing is stopped or changed; the message is the one of [§3](#3-installing) |
| a project cannot be stopped completely | nothing is installed; all the projects stopped so far, this one included, are started again, and the command says what could not be stopped |
| the installation fails or the user interrupts it | the previous kankan stays, and the stopped projects are started again with it |
| a project cannot be started again, for example because the new version needs `kankan migrate`, or because an older version was asked for and the board needs a newer one | the other projects are started; the command ends asking for action, with the folder, the reason and the command to run (`kankan update` to go back to the latest version) |
| the command is cut off while projects are stopped, for example by a closed connection or a reboot | the next `kankan update` starts those projects again, even when there is nothing to install |

**Refused:**

- in an agent's session, or by an agent: an update would stop the agent that asked for it;
- through `sudo`, as for the script;
- for a kankan that `pipx` did not install as a copy, such as a developer's checkout: the message says where that kankan is and that it is updated from there.

## 5. New version notice

When a release newer than the installed kankan exists, `kankan up`, `kankan start`, `kankan status` and `kankan doctor` end with:

> kankan 0.3.9 is available (installed: 0.3.6). Update with `kankan update`. Changes: https://github.com/xtianus/kankan/releases/tag/v0.3.9

- The notice is information: it changes neither the result of the command nor the findings of `doctor`.
- It appears only in a terminal, never in the `--json` output, in an agent's session or at a start at boot, and not for a kankan that `kankan update` refuses to update.
- kankan looks for a new release at most once a day for the whole machine. `kankan doctor` looks every time, except with `--offline`.
- When GitHub does not answer within 3 seconds, the command ends normally without a notice, and kankan tries again after an hour at the earliest.
- The request says nothing about the user, the machine or the projects.
- kankan never updates itself.

## 6. Other changes

- `kankan doctor`, when `kankan` is not on the login PATH, suggests `pipx ensurepath` and a new login when `pipx` has kankan installed, and otherwise the installation command of [§3](#3-installing) instead of `pipx install /path/to/kankan`.
- The user manual gives the installation command and `kankan update` as the way to install and update. The README shows the installation command. Installing from a clone remains possible and is described in the developer manual only.

## 7. Acceptance tests

1. On a machine with the requirements, Claude Code and Codex, and without kankan, the installation command ends with the installed version, `kankan --version` prints the latest release in a new login shell, and `kankan doctor` finds the skills of both harnesses installed. No clone of kankan is left.
2. The command with the address of an older release installs that release.
3. Without tmux and with a Git that is too old, the script names both, prints the `apt` command for tmux and the needed version of Git, and changes nothing. Through `sudo` it refuses.
4. With kankan installed by `pipx` from a clone and nothing running, the script replaces it. With a project running, it changes nothing and names the project's folder. With an editable installation, it changes nothing.
5. When the login PATH lacks the folder of kankan, the script adds it and says so.
6. With two projects running, `kankan update` lists both with their number of agents. Answering `n` changes nothing. Answering `y` updates kankan and starts both again; an agent that was working resumes its card; no card gets `Error` for a different kankan. A project that was stopped before the update stays stopped.
7. `kankan update` with the latest release installed says so, and the running projects are not touched. With an installed version newer than the latest release, it says so and changes nothing.
8. `kankan update 0.3.7` from 0.3.9 installs 0.3.7. `kankan update 9.9.9` says that the version does not exist and stops nothing.
9. Without a terminal and with a project running, `kankan update` changes nothing and `kankan update --yes` updates.
10. When the installation fails or is interrupted with Ctrl-C after `pipx` has begun to replace kankan, the previous version works, both after the script and after `kankan update`, and the projects that `kankan update` stopped run again. When `kankan update` is killed after stopping a project, the next `kankan update` starts it. When one of two projects cannot start again, the other one runs and the command names the first with what to do.
11. `kankan update` in an agent's session and from a developer's checkout, and `sudo kankan update`, are refused with the reason.
12. With a newer release, `kankan status` in a terminal ends with the notice. `kankan status --json` does not contain it. After the update it is gone.
13. Without a network, `kankan status` takes at most 3 more seconds and shows no notice, and a second `kankan status` right after it takes no extra time.
14. Pushing the tag of a new version on `main` publishes one release with its notes and files, and the installation command then installs it. A merge into `main` without a tag publishes nothing. A tag that does not match the version of kankan, a tag outside `main`, a version lower than the latest release and a version that the installation script cannot install are not published, and the installation command still installs the previous release.

## 8. Out of scope

- The `kankan release` command: running the test suite, merging into the maintainer's branch and creating the tag belong to the card [e3rBikc8](https://trello.com/c/e3rBikc8). Its name is taken today by [the command that releases a card](workflowops_spec_functional.md#52-administration-commands), which that card has to settle.
- An uninstall command, automatic updates, and a setting to turn off the notice.
- A notice of new versions on the Trello board.
- macOS and Windows.
- Installing Python, Git, tmux, `pipx` or the harnesses.
- Test or preview releases, and releases for the versions before this feature.
- Publishing kankan on PyPI or in the packages of a Linux distribution.

## 9. Decisions

| Decision | Source |
|---|---|
| Users install version tags, never `main` directly | user, 2026-12-24 |
| The tag can be created by the release command of the card e3rBikc8 | user, 2026-12-24 |
| `kankan update` is a new command | user, 2026-12-24 |
| The notice of a new version is part of this feature | user, 2026-12-24 |
| GitHub releases are used: they add to a tag a permanent address for the latest version, notes and files, at no cost for a public repository | analyst, on the user's request to investigate them |
| Requirements are checked and never installed; `pipx` stays; the skills and the PATH are set up; running projects are stopped and started again after a question | recommended by the analyst, accepted by the user, 2026-12-24 |
| Pushing a version tag is what publishes a release: it works by hand today and with the release command later, and the two cards do not depend on each other | analyst, to be confirmed with this specification |
| The notice appears in the terminal only: a version may be released every day, and comments on the board would notify its members each time | analyst, to be confirmed with this specification |
