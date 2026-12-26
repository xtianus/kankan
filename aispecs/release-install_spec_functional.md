# Installing and updating kankan from its releases — functional specification

One command installs kankan, `kankan update` updates it, and kankan says when a new version is available. No clone of the kankan repository is needed. The versions users get are the ones published as GitHub releases, which the maintainer publishes with one command, `kkghrelease`.

Changes [operations F§9.1 and F§9.2](workflowops_spec_functional.md#91-user-commands), [operations F§4](workflowops_spec_functional.md#4-kankan-doctor) and the installation and update sections of the [user manual](../docs/user-manual.md#2-installation).

## 1. Problem

To install kankan, a user clones its repository and gives the clone to `pipx`. To update it, they pull the clone, compare two version numbers, stop the agents in every project, reinstall, reinstall the skills and start every project again. Forgetting to stop a project leaves its agents unable to finish their cards ([agents F§11](workflowagents_spec_functional.md#11-version-mismatch)). Nothing tells the user that a new version exists.

## 2. Releases

A **release** is a version of kankan published on the [releases page](https://github.com/xtianus/kankan/releases) of its GitHub repository: a version tag such as `v0.3.7`, notes on what changed, and the files that install exactly that version.

- **The maintainer publishes a release with `kkghrelease`** ([§2.1](#21-kkghrelease)), which creates the version tag. When the tag reaches the repository, GitHub builds and publishes the release by itself within a few minutes. Merging into `main` alone publishes nothing.
- Before publishing, GitHub checks that the tag is on `main`, that it names the version kankan has there, that it is higher than the latest release, and, on a clean machine, that the installation script installs it and `kankan --version` then prints it. When a check fails, nothing is published, the previous release remains the latest, and GitHub notifies the maintainer with the reason. The maintainer can start the publication again from the repository's page on GitHub, when the cause was temporary, or correct the problem and release a new version.
- The project's test suite is not run by GitHub: it runs before, when the cards are integrated.
- The notes list what was merged into `main` since the previous release: one line for each card or commit, with its title.
- A published release never changes. A mistake is corrected by a new version. The latest release is therefore always the highest version.

The first release is the version that brings this feature. Earlier versions have none.

### 2.1 `kkghrelease`

`kkghrelease` releases kankan on GitHub. It is a script of its own, not a `kankan` command: it is in the kankan repository, is run from there and is not installed with kankan.

```bash
deploy/bin/kkghrelease
```

It releases the version of kankan committed on the local `main`, whatever branch is checked out. It changes no file, merges nothing and does not run the tests: the maintainer has already merged into `main`. In order, it:

1. **checks**, before changing anything, that it runs in a clone of the kankan repository, that the local `main` contains everything on GitHub's `main`, and that the version has no tag yet and is higher than the latest release. Otherwise it stops with the reason and what to do, for example to pull `main`, or to raise the version because it is already released;
2. **shows** the version, the commit, the latest release, the notes and how many commits of `main` are still to be pushed, and asks for confirmation (`[y/N]`). Declining changes nothing. `--yes` skips the question, and is required without a terminal;
3. **creates the tag and pushes it together with `main`**. When the push is refused, neither reaches GitHub and the local tag is removed, so the command can be repeated. The same holds when Ctrl-C interrupts the push before GitHub has the tag. When the command cannot find out whether GitHub has the tag, because GitHub does not answer or Ctrl-C is pressed again, it never says that nothing was pushed: it says that this is not known, where to see the publication, and how to delete the local tag, if there is one and GitHub does not have it;
4. **waits** for GitHub to publish the release, showing that it is waiting, and ends with the address of the release. When the publication fails, or is not over after 15 minutes, it says so, gives the address of the publication on GitHub and ends with an error. An answer of GitHub that is missing or cut off does not end the waiting. Ctrl-C ends only the waiting.

It uses the maintainer's usual Git access to the repository and needs no other GitHub login.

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
5. **checks the PATH**: when `kankan` is not found by a new login shell, it adds its folder to the user's PATH as `pipx ensurepath` does, and says that a new login is needed. When the login shell finds another kankan than the one just installed, the script warns that this other one is still in use, says where it is, and that it must be removed or come later in the PATH;
6. ends with the installed version and the next steps: `kankan doctor`, then `kankan init <board-url>` in a project.

Claude Code, Codex and Devin are not installed: `kankan doctor` reports the missing ones. If a step fails or the user interrupts the script, it stops with the reason, and a kankan that was already installed goes on working in its previous version.

### 3.1 kankan already installed

- With no project running, the script replaces the installed kankan with its own version, whatever way `pipx` installed it before, including from a clone. The clone is no longer needed and is left alone.
- An editable installation, which runs a developer's checkout, is not replaced: the script changes nothing and says what to do, in this order: stop the running projects with `kankan stop` in each folder, remove the installation, run the script again, and start the projects again.
- With a project running ([§4](#4-kankan-update)), the script changes nothing, whatever way the kankan that runs it was installed, and also when no kankan is installed any more. It lists the folders of the running projects and says to run `kankan update` instead, or, when the installed kankan does not have that command yet or `pipx` has no kankan installed, to run `kankan stop` in each folder, the script again, then `kankan start` in each. When there is no `kankan` command any more, because it was removed while the projects run, it prints first the `pipx` command that brings one back, since `kankan stop` needs it. A project whose folder does not exist any more is left out, with a warning that names it.
- In both refusals, when `pipx` has kankan installed but the terminal finds no `kankan`, or finds another one first, the `kankan` commands are given with the full path of the installed one, written so that they can be pasted. The same holds when the terminal finds no `kankan` but the folder where `pipx` puts commands has one, such as a link to a developer's checkout, and when the terminal will not find the one that the printed `pipx` command brings back.

## 4. `kankan update`

`kankan update` installs the latest release. `kankan update 0.3.7` installs that version, also when it is older than the installed one. The command works in any folder and concerns the whole machine, since all the projects of a user share one kankan.

1. It finds the version to install and checks its requirements. When that version is already installed, it says so and changes nothing. Without a version, it never installs one older than the installed kankan: it says that the installed one is newer than the latest release.
2. It looks for the user's projects running on the machine, whatever folder they are in. A project is **running** when its dispatcher or at least one of its agents is. A project that is only set to start at boot is not running: it is left as it is and starts with the installed version at the next boot. With none running, it goes on without asking. Otherwise it lists them and asks:

   > kankan 0.3.6 → 0.3.9
   > These projects are running and will be stopped, then started again:
   >   /home/me/coding/shop (3 agents)
   >   /home/me/coding/blog (1 agent)
   > Work in progress is interrupted and resumes after the update. Go on? [y/N]

   After a yes it looks again, since the question may have stayed open for long. When a project that was not in the list is running, it asks again with the new list. A listed project that is no longer running is left out: it is neither stopped nor started. With `--yes`, all the projects found are included.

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
| tmux cannot tell which projects are running | nothing is stopped or changed; the message gives tmux's error. The script of [§3](#3-installing) does the same |
| `pipx` would install the version in another folder than the one of the kankan in use, for example because kankan was installed with a `PIPX_HOME` that is not set in this terminal, or for all users | nothing is stopped or changed; the message names both folders and says to set `PIPX_HOME` and `PIPX_BIN_DIR` as they were at the installation, or, when they were not set then, to stop the projects, remove this kankan, use the installation command and start the projects again |
| `pipx` cannot say where it installs | nothing is stopped or changed; the message gives the error |
| a project cannot be stopped completely | nothing is installed; all the projects stopped so far, this one included, are started again, and the command says what could not be stopped |
| a project is started by someone while the others are being stopped | nothing is installed; the stopped projects are started again, and the command names the project and says to run `kankan update` again |
| the installation fails or the user interrupts it | the previous kankan stays, and the stopped projects are started again with it |
| a project cannot be started again, for example because the new version needs `kankan migrate`, or because an older version was asked for and the board needs a newer one | the other projects are started; the command ends asking for action, with the folder, the reason and the command to run (`kankan update` to go back to the latest version) |
| the command is cut off while projects are stopped, for example by a closed connection or a reboot | the next `kankan update` starts those projects again, even when there is nothing to install or it ends for one of the reasons above |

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
4. With kankan installed by `pipx` from a clone and nothing running, the script replaces it. With a project running, it changes nothing and names the project's folder, also when `pipx` has no kankan installed, both without a `kankan` command, where the sequence it prints then installs the release, and with one that is a link to a developer's checkout. With an editable installation, it changes nothing and says to stop the projects before removing it.
5. When the login PATH lacks the folder of kankan, the script adds it and says so. When the login PATH finds another kankan first, the script installs and names the other one.
6. With two projects running, `kankan update` lists both with their number of agents. Answering `n` changes nothing. Answering `y` updates kankan and starts both again; an agent that was working resumes its card; no card gets `Error` for a different kankan. A project that was stopped before the update stays stopped. When a third project is started before answering `y`, the command asks again with three projects, and a second `y` updates and starts all three again. A project started while the others are being stopped is named, and nothing is installed.
7. `kankan update` with the latest release installed says so, and the running projects are not touched. With an installed version newer than the latest release, it says so and changes nothing.
8. `kankan update 0.3.7` from 0.3.9 installs 0.3.7. `kankan update 9.9.9` says that the version does not exist and stops nothing.
9. Without a terminal and with a project running, `kankan update` changes nothing and `kankan update --yes` updates.
10. When the installation fails or is interrupted with Ctrl-C after `pipx` has begun to replace kankan, the previous version works, both after the script and after `kankan update`, and the projects that `kankan update` stopped run again. When `kankan update` is killed after stopping a project, the next `kankan update` starts it. When one of two projects cannot start again, the other one runs and the command names the first with what to do.
11. `kankan update` in an agent's session and from a developer's checkout, and `sudo kankan update`, are refused with the reason.
12. With a newer release, `kankan status` in a terminal ends with the notice. `kankan status --json` does not contain it. After the update it is gone.
13. Without a network, `kankan status` takes at most 3 more seconds and shows no notice, and a second `kankan status` right after it takes no extra time.
14. With a new version merged into the local `main`, `deploy/bin/kkghrelease` shows the version and the notes, and after `y` pushes `main` and the tag, waits and prints the address of the release. The release has its notes and files, and the installation command then installs it. A merge into `main` without `kkghrelease` publishes nothing.
15. `kkghrelease` changes nothing, locally or on GitHub, when the answer is `n`, when the version is already released or lower than the latest release, when the local `main` lacks commits of GitHub's, and without a terminal and `--yes`. After a refused push, no tag is left and the command can be repeated. After Ctrl-C during the push and again right after it, the command says how to delete the local tag and does not say that nothing was pushed.
16. A tag pushed by hand that does not match the version of kankan or is outside `main`, and a version that the installation script cannot install, are not published. The installation command still installs the previous release, and in the last case `kkghrelease` ends with an error and the address of the failed publication.
17. The installed kankan has no `kkghrelease` command.
18. With a project running and kankan installed with a `PIPX_HOME` that is no longer set, `kankan update` names both folders and stops and installs nothing. With `PIPX_HOME` set again, it updates.

## 8. Out of scope

- Running the full test suite and merging into the maintainer's branch before a release, which `kankan release` does ([release F§3](release_spec_functional.md)). `kkghrelease` is used after it.
- Releasing other projects with `kkghrelease`: it is only for kankan on GitHub.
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
| The release is created and published by `kkghrelease`, a script separate from `kankan`, run from the repository and not installed | user, 2026-12-25 |
| `kankan update` is a new command | user, 2026-12-24 |
| The notice of a new version is part of this feature | user, 2026-12-24 |
| GitHub releases are used: they add to a tag a permanent address for the latest version, notes and files, at no cost for a public repository | analyst, on the user's request to investigate them |
| Requirements are checked and never installed; `pipx` stays; the skills and the PATH are set up; running projects are stopped and started again after a question | recommended by the analyst, accepted by the user, 2026-12-24 |
| `kkghrelease` creates the tag and GitHub builds the release from it, so that the check on a clean machine always runs and the maintainer needs no GitHub login beyond Git | analyst, to be confirmed with this specification |
| `kkghrelease` releases what is on `main` and leaves merging and testing to the maintainer | analyst, to be confirmed with this specification |
| A project that appears after the question was shown is asked about again, and one that appears while the others are being stopped ends the update without installing: no project is stopped without the user's agreement | analyst, card [qYNkIpgx](https://trello.com/c/qYNkIpgx), 2026-12-26 |
| A kankan outside the folder `pipx` uses is not updated, rather than guessing the `pipx` settings it was installed with | reviewer's request, card [qYNkIpgx](https://trello.com/c/qYNkIpgx), 2026-12-26 |
| The notice appears in the terminal only: a version may be released every day, and comments on the board would notify its members each time | analyst, to be confirmed with this specification |
