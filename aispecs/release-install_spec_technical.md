# Installing and updating kankan from its releases — technical specification

Implements the [functional specification](release-install_spec_functional.md) (F). Section numbers of this file are cited as T.

## 1. Parts

| Part | Runs | Role |
|---|---|---|
| `deploy/bin/install.sh` | on the user's machine, from a release | installs one version (T§3) |
| `deploy/bin/kkghrelease` | in a clone, by the maintainer | tags, pushes and waits (T§4) |
| `deploy/ghrelease.py` | in a clone and in GitHub Actions | the rules shared by the two: checks, notes, release files (T§4, T§5) |
| `.github/workflows/release.yml` | in GitHub Actions, at a version tag | checks, tests and publishes the release (T§5) |
| `deploy/check-install.sh` | in a fresh Ubuntu container, as root | the installation check of T§5 |
| `kankan/releases.py` | in kankan and `deploy/ghrelease.py` | release addresses, versions, the latest release, the notice's cache (T§2, T§7) |
| `kankan/update.py` | `kankan update` | the update (T§6) |

`deploy/` is outside the `kankan` package, so the wheel does not contain it (F test 17). All Python uses the standard library only. `deploy/ghrelease.py` puts the clone's root first in `sys.path` to import `kankan.releases`.

## 2. Releases and versions

- **Files of a release** `vX.Y.Z`: `kankan-X.Y.Z-py3-none-any.whl` and `install.sh`. GitHub adds the source archives by itself.
- **Addresses**, from the base `https://github.com/xtianus/kankan/releases`, which the environment variable `KANKAN_RELEASES` replaces (tests, and the check of T§5): `<base>/download/vX.Y.Z/<file>`, `<base>/latest/download/<file>`, `<base>/tag/vX.Y.Z`, `<base>/latest`.
- **Published or not:** `<base>/download/vX.Y.Z/install.sh` answers 302 once the release is published and 404 before. `<base>/tag/vX.Y.Z` cannot be used for this, since GitHub answers 200 for a tag without a release.
- **Version:** three dot-separated numbers of at most nine digits each, with an optional leading `v`, compared as a tuple of integers. `parse` returns nothing for anything else.
- **Latest release:** `releases.latest(timeout)` sends a `HEAD` request to `<base>/latest` without following the redirect. `Location: …/releases/tag/vX.Y.Z` gives the version, and `…/releases` means that there is no release. This page is not subject to the 60 requests per hour of GitHub's API. A `301` to another address (a rename of the repository) is followed, at most three times, as `curl -L` does for the installation command itself. The `User-Agent` is `kankan`, without version or other data. The request runs in a daemon thread joined for `timeout` seconds, because a socket timeout does not limit the name resolution (F§5: 3 seconds). Any failure is a `network_error`.

A wheel is used rather than the source archive: it is about 0.8 MB instead of 3 MB, and its installation builds nothing and downloads nothing else. pipx records the wheel's address, so `pipx reinstall` keeps working after an upgrade of Python.

## 3. `install.sh`

Bash. All the code is in functions, and the last line calls `main "$@"`, so a download cut halfway runs nothing. Commands that could read the standard input, which is the script itself under `curl | bash`, get `</dev/null`. The version is the line `VERSION="@VERSION@"`, filled in when the release is built (T§5). An unfilled script refuses and names the installation command.

The only option is `--check`, which stops after step 1 and is used by `kankan update`. `KANKAN_UPDATE=1` in the environment skips the running projects of step 2 and the closing advice.

1. **Requirements** (F§3 step 1). Refuse when the user is root and `SUDO_USER` is set and not `root`. Then collect every problem before printing: `uname -s` is `Linux`; `python3` is at least 3.10 and imports `venv` and `ensurepip` (Debian and Ubuntu put the latter in `python3-venv`); `git --version` and `tmux -V`, compared by their first two numbers (`tmux 3.2a`, `tmux next-3.5`); `pipx` at least 1.1, the first version with `pipx environment`. The `apt` line is printed only when `apt-get` exists, with the missing packages only. The minimum versions are those of `doctor.MIN_GIT` and `MIN_TMUX`; a test keeps them equal.
2. **Existing installation** (F§3.1). The environments' folder is `pipx environment --value PIPX_LOCAL_VENVS`, and kankan's is `kankan` in it.
   - Editable, checked only when that folder exists: its Python, run with `-I`, imports `kankan` from outside that folder. A Python that cannot import it is a broken installation, which is replaced. This check comes before the next one, whose advice (`kankan update`) does not apply to an editable installation. Its advice names kankan as the next one does.
   - Running projects, checked on every path to step 3 except under `KANKAN_UPDATE=1`, also when kankan's environment does not exist: the kankan in use may be a link to a checkout or in the environments of another `pipx` folder, or may have been removed while its projects run. The hidden option `kankan update --running` of the installed kankan prints their folders with the rule of T§6.3, so the script and `kankan update` always agree. An installed kankan without that option, or no environment, leaves only the tmux sessions to look at: the distinct values of `@kankan_repo` in `tmux list-sessions`, without the sessions of `kankan resolve` (`-resolve-` in the name). As in T§6.3, tmux runs with `-u`, and a folder that does not exist is named in a warning and left out, since nobody can run `kankan stop` in it. This is an accepted limitation when its processes still run, as after the folder was moved or its disk unmounted; without `-u` a folder with non-ASCII letters would look like one that does not exist. The other leftover sessions, of projects that are not running, are counted, and the manual sequence it advises (`kankan stop` in each folder) closes them. When `<environment>/bin/kankan` is executable and the PATH (`type -P kankan`) has no `kankan` or another file first (both compared through `readlink -m`), the advice names the file of the environment, quoted with `printf '%q'`: installing over it would replace it under the running projects, and another kankan may refuse to update. When it is not executable, `kankan` is not in the PATH and the entry `kankan` of `PIPX_BIN_DIR` is executable (such as a link to a checkout), the advice names that entry, quoted in the same way. When there is none of the three, the sequence starts with `pipx install --force --python <the python3 of step 1> <address of the wheel>`, the command of step 3 with the path of Python quoted with `printf '%q'`, and names `<environment>/bin/kankan` in the commands that follow if `PIPX_BIN_DIR` is not in the PATH: it replaces no kankan in use, `--force` also covers a dangling link left in `PIPX_BIN_DIR`, and an immediate `kankan stop` accepts agents started by another version. Killing the tmux sessions is not advised, since `kankan start` needs the `stop.json` that `kankan stop` writes. `KANKAN_TMUX_SOCKET` is honoured as in `kankan.tmux`. When tmux cannot list its sessions for a reason other than the absence of a server (T§6.3), the script refuses with tmux's error and changes nothing.
3. **Installation, with the previous version kept aside.** When kankan's environment exists, it is renamed to a temporary name beside the environments' folder, on the same filesystem, so that pipx starts from nothing and never mixes two versions. The step is:
   - `pipx install --force --python <the python3 of step 1> <address of the wheel>`: without `--python`, pipx could use an interpreter that was not checked;
   - `<environment>/bin/kankan --version` prints `kankan <VERSION>`;
   - `<environment>/bin/kankan skill install`, from the home folder, so that no project's adapters apply.

   An `EXIT` trap, reached also from `INT`, `TERM` and `HUP`, first ignores further signals. When the step did not finish, it deletes the new environment and renames the previous one back; when it did, it deletes the previous one. This also undoes a version that installs but does not start, which pipx considers a success. The path does not change, so the links in `~/.local/bin` and in the skill folders stay valid. The entry `kankan` of `PIPX_BIN_DIR` is saved and restored too, because `pipx install --force` replaces it, also when the user made it. Once the step has finished, further signals are ignored and nothing makes the script fail, so an exit code other than 0 always means that the previous version is in place.
4. **PATH.** A login shell looks for `kankan` as `doctor.check_kankan_path` does, in a new session and with a marker line. Both use `type -P kankan`, which finds only files: a function of the login files that wraps kankan is neither another kankan nor an installed one. When it is not found, `pipx ensurepath` runs and the script says that a new login is needed. When it is found but, with links resolved, is not `<environment>/bin/kankan`, the script warns with its path and the folder that must come first; the exit code stays 0, since the release is installed. The shell has 10 seconds, and a failure of `pipx ensurepath` is only reported.
5. **End** (F§3 step 6).

Exit codes: 0 done, 1 failed, 2 requirements not met or refused, 130 interrupted.

## 4. `kkghrelease`

An executable Python script that calls `ghrelease.release()`. It works on the ref `refs/heads/main`, never on the working tree. Options: `--yes`.

1. **Remote:** the one whose address ends with `xtianus/kankan` or `xtianus/kankan.git`, compared after splitting at `/` and `:`, so that an SSH host alias works. Without one, it refuses.
2. **Checks:** `git fetch <remote> refs/heads/main`, whose `FETCH_HEAD` must be an ancestor of `main` or equal to it; the version is `git show main:kankan/VERSION`; `main` contains `.github/workflows/release.yml`; the tag exists neither locally nor in `git ls-remote --tags <remote>`; the version is higher than `releases.latest()`. For a tag that exists on GitHub without a release, the message gives the address of the workflow's page, from which a failed run is started again.
3. **Summary** (F§2.1 step 2) with the notes of `ghrelease.notes()`: `git log --first-parent --format='- %s'` from the tag of the latest release to the commit. For the first release, a single fixed line, since there is no earlier release to compare with.
4. **Push:** a lightweight tag on the commit shown, then `git push --atomic <remote> <commit>:refs/heads/main refs/tags/vX.Y.Z`. After a failure, `git ls-remote` decides: when the tag is not on GitHub, the local tag is deleted; when GitHub cannot be asked, the tag is kept and the message says how to delete it. This covers a refusal by GitHub and one by the clone's own `pre-push` hook. Ctrl-C during `git push` counts as a failed push, so `git ls-remote` decides. Ctrl-C at any other point from just before `git tag` to the start of step 5 (the creation of the tag, `git ls-remote`, `git tag -d`) ends the command like a GitHub that cannot be asked: exit code 1, and the same message, with the address of the workflow's page. The tag may then not exist, so the message says to delete it if `git tag -l <tag>` shows it. `release()` handles it in one place, from a mark that the prepared release carries once tagging begins, so that no step in between needs a handler of its own. "Nothing was pushed" is said only before that mark.
5. **Wait**, at most 15 minutes. Every 10 seconds, a `HEAD` request asks whether the release is published (T§2). Every 60 seconds, GitHub's API, without a login, is asked for the runs of `release.yml` for that commit (`actions/workflows/release.yml/runs?event=push&head_sha=…`): one that completed without success ends the wait with its `html_url`. Only the newest run of this tag counts. These are at most 15 of the 60 requests per hour allowed. `KANKAN_GITHUB_API` replaces the API's address in tests. When the API does not answer, only the release's page is used, and the final message gives the address of the workflow's page. `read_runs` treats as no answer also one that is cut off or is not HTTP (`http.client.HTTPException`, which is not an `OSError`). The requests of `kankan/releases.py` need nothing more: their thread turns every exception into a `network_error`, which `wait` ignores until the next round and the other steps report as a refusal.

Exit codes: 0 published, 1 refused or failed, 130 when the waiting is interrupted.

## 5. The release workflow

`.github/workflows/release.yml` runs on `push` of tags `v*`, with `permissions: contents: write` and one run at a time (`concurrency`). It uses no secret other than the job's own token, which only step 4 receives (`GH_TOKEN`). The only external action is `actions/checkout`, pinned to the commit of its latest version, with the full history and `persist-credentials: false`, so that the build and the check cannot read the token. One job on `ubuntu-24.04`:

1. `python3 deploy/ghrelease.py check <tag>`: the tag is `v` followed by `kankan/VERSION`, its commit is on `origin/main`, and it is higher than the latest release.
2. `python3 deploy/ghrelease.py build <tag> <folder>`: builds the wheel with `pip wheel --no-deps`, copies `install.sh` with the version filled in and executable, and writes the notes. Both files are laid out as `<folder>/download/vX.Y.Z/`.
3. **Installation check:** serves the folder with `python3 -m http.server` on `127.0.0.1` and runs `deploy/check-install.sh` in a container of the image `ubuntu:24.04`, on the host's network, with `KANKAN_RELEASES` set to that server. As root, the script installs the packages of the user manual with `apt-get`, and creates a user; as that user, it pipes the installation script into `bash`, and compares the output of `kankan --version` in a new login shell. The runner itself is not used, because GitHub presets other `pipx` folders on it (`PIPX_HOME=/opt/pipx`).
4. `gh release create <tag> <files> --verify-tag --latest --title "kankan X.Y.Z" --notes-file <notes>`. `gh` uploads the files to a draft and then publishes it, so a release never appears without its files.

A step that fails leaves the release unpublished, and GitHub sends its usual email to the user who pushed the tag. Running the job again repeats all the steps. A draft left by a failed step 4 is deleted at the start of step 4.

The maintainer turns on **immutable releases** once in the repository's settings, so that GitHub enforces F§2 ("a published release never changes"). The developer manual says so.

## 6. `kankan update`

`kankan update [<version>] [--yes]`, and the hidden `--running` (T§3 step 2), in `EXEMPT_COMMANDS`, since it needs neither a project nor a board. All the modules it needs are imported at the top of `kankan/update.py`: after T§6.5 the files on disk belong to another version, and this process must import nothing more.

### 6.1 Refusals

`usage_error` for:
- an agent: `KANKAN_INSTANCE` or `KANKAN_PARTNER` is set, or the tmux session the command runs in has `@kankan_repo`;
- `sudo`, as in T§3 step 1;
- a kankan that is not a pipx copy. `releases.updatable()` is true when `sys.prefix` holds `pipx_metadata.json` and `build.PACKAGE` is inside `sys.prefix`, which excludes editable installations.

### 6.2 Target and requirements

After the refusals of T§6.1, the record of an update that was cut off (T§6.4) is read before anything else. Whenever the command ends without installing (nothing to install, an invalid version, a temporary folder that cannot be created, a target that cannot be found, downloaded or checked, a `pipx` that installs elsewhere or cannot answer, running projects that cannot be listed, a declined question, Ctrl-C, or any other `OSError` or `ValueError`), the recorded projects are started again (T§6.6) before the command ends with that result, or with `needs_action` when one of them does not start. Only Ctrl-C is reported as an interruption: an `OSError` or a `ValueError` is reported with its text.

The target is the version given or `releases.latest(timeout=10)`. The version is compared with `kankan.__version__` as in F§4 step 1. `install.sh` of the target is downloaded to a temporary folder: a 404 means that the version does not exist. It then runs with `--check`, and its output is shown when it fails (`needs_action`).

**Where the script will install.** After `--check`, which finds a missing or old `pipx`, and before looking for running projects, `pipx environment --value PIPX_LOCAL_VENVS` runs with the environment and PATH that the script will get. `kankan` in the folder it prints is the environment that the script replaces (T§3 step 2). It must be the one this process runs from: both paths are compared with links resolved, the second being `sys.prefix`. Otherwise the installation would leave the kankan in use as it is, and T§6.6 would start the projects with the old version. A difference, a `pipx` that cannot run, one that fails and one that prints nothing each end the command with `needs_action`. The output is decoded with `os.fsdecode`, as in T§6.3. The check is not part of `updatable()`: the notice (T§7) also uses that function, and must not run `pipx` at every command.

### 6.3 Running projects

`Tmux().sessions_with_option("@kankan_repo", strict=True)` gives the clones. It runs `tmux -u`, because without a UTF-8 locale tmux replaces the separator and the non-ASCII letters of its output. The folders printed by tmux and Git are decoded as Python decodes file names (`os.fsdecode`), so in every locale they name the same folder. For each, `codecheck.running_identities(config.discover(folder))` lists the live dispatcher and instances, without network, locks or changes. A project is running when the list is not empty; its agents are the entries other than `dispatcher`. A folder that cannot be read is named in a warning and left out; an update searches several times and shows each distinct warning once. When tmux cannot list its sessions, the running projects are unknown and the command ends with `needs_action` and tmux's error, before stopping or installing anything. Only the absence of a server (`no server running on …`, or a socket reported with `No such file or directory`) means that no project runs. Finding by tmux session needs no register of projects; a project missed this way is reported by the existing version mismatch ([agents T§11](workflowagents_spec_technical.md)).

With a running project, the question of F§4 follows the rules of `cli._confirm`: `--yes` answers it, and without a terminal it is a `usage_error`.

The projects are looked for again after each yes. When every project found was in the list just shown, the new list, which may be shorter or empty, is the one the update works on. Otherwise the question is asked again with the new list. The number of agents and the path of `stop.json` of each project are read together with the list, so they always belong to the last one.

### 6.4 Stopping, and the record of the update

`~/.cache/kankan/v2/update.json`, written atomically, lists the folders to start again, each with the path of its `stop.json` and, once stopped, the `at` of that file. It is written before the first stop and after each one, and deleted when every folder in it has been started again or reported. `update.lock`, beside it, is held for the whole command, so a second update is refused.

Each project is stopped by a process of its own, `build.command("stop", "--yes", "--json")`, in its folder. Its answer is read from an unnamed file in the folder of `update.lock`, so neither a stop nor a start needs the system's temporary folder. A result other than success ends the stopping and goes to T§6.6 without installing.

After the last stop, when at least one project was stopped, the running projects are looked for once more: stopping several projects can take minutes. Any project found, also one just stopped and started again by someone, or a tmux that cannot list its sessions, goes to T§6.6 without installing. An interruption during this search is reported as an interruption.

**Interruptions.** The processes that stop and start the projects run in a session of their own (`start_new_session`), so neither Ctrl-C nor a closed terminal cuts them halfway. From the first stop to the end, this process has a `SIGINT` handler that only notes the request: during the stops, the running one is completed and the command goes to T§6.6 without installing; during the installation, T§6.5 applies; during the starts, it prints that the projects are being started again and goes on. A closed terminal ends this process, and the record remains.

A record found at the start is from an update that was cut off. Its folders whose `stop.json` still has the recorded `at` (or, for a folder being stopped when the update was cut off, has any) are started again in T§6.6, together with the projects stopped by this update, if any. A folder whose `stop.json` is missing or newer was handled by the user since, and is skipped.

### 6.5 Installing

The downloaded script runs with `KANKAN_UPDATE=1` in the same terminal and process group. Ctrl-C therefore reaches the script, which restores the previous version (T§3 step 3). This process waits for the script to end, under the handler of T§6.4. With Python's default handler, `subprocess.run` would kill the script before it has restored anything. With `--json`, the script's output goes to standard error.

### 6.6 Starting again

Each stopped project that has a `stop.json` is started with `[sys.executable, "-c", build.BOOTSTRAP, "start", "--json"]` in its folder: `sys.executable` is in the same environment, so this is the newly installed kankan, or the previous one when the installation failed. Progress lines on standard error pass through, after a line naming the folder. A failure is collected and does not stop the others.

The command ends with `success`, or with `needs_action` when the installation or a stop failed or a project did not start (also when the command had already ended with an error before the installation), naming each folder, the message of `kankan start` and the command to run. `data` holds `from`, `to`, `installed` and `projects` (folder, agents, state, message).

## 7. The notice

`cli.main` calls `releases.notice(command, refresh)` after printing the result, also a failed one, of `up`, `start`, `status` and `doctor`, when: `--json` is absent, standard output and standard error are terminals, the command does not run for an agent (T§6.1) and `updatable()` is true. The line goes to standard error. Every exception is swallowed: the notice never changes the result.

The cache is `~/.cache/kankan/v2/release.json` with `latest`, `checked_at` and `failed_at`. A new request is made when `checked_at` is more than 24 hours old and `failed_at` more than one hour old, or always for `doctor` without `--offline`. `doctor --offline` uses the cache only. The notice compares the cached version with `__version__`, so it disappears after an update without a new request. Two commands that write the cache together both write a valid file: no lock is needed.

## 8. Other code

- `doctor.check_kankan_path`: the step is the new `DOCTOR_KANKAN_ENSUREPATH` when kankan's pipx environment exists, otherwise `DOCTOR_KANKAN_INSTALL` with the installation command.
- Texts are in `kankan/messages.py`. `deploy/ghrelease.py` and `install.sh` hold their own, since they are not part of the installed program.

## 9. Existing documents

- [Operations F§9.1](workflowops_spec_functional.md#91-user-commands): a row for `kankan update`. [Operations F§9.2](workflowops_spec_functional.md#92-version) and [F§4](workflowops_spec_functional.md#4-kankan-doctor): links to this feature. [Operations T§9.2](workflowops_spec_technical.md#92-version): the version is also the name of the release.
- User manual: §1.1 (requirements, unchanged except for the reason of `pipx`), §1.2, §2 (the installation command), §8 (`kankan update`, and the manual sequence for the first update from a version without it), Appendix A. No links to specifications.
- README: the installation command. Developer manual: a new section on releasing (`kkghrelease`, the workflow, immutable releases, starting a failed run again) and on installing from a clone; §3.6 stays.
- `AGENTS.md`: `deploy/` and the rule that only the maintainer runs `kkghrelease`. `aiknowledge/architecture.md` and `aiknowledge/project.md`: the parts of T§1.
- [`kanban_requirements.md`](kanban_requirements.md) does not change.

## 10. Tests

Tests never contact GitHub. A local HTTP server plays the releases (redirect of `latest`, 404, files, delays) through `KANKAN_RELEASES`. Like GitHub, it answers 200 to `tag/vX.Y.Z` for a tag without a release.

- **`tests/test_releases.py`:** versions; the three redirects; a server that never answers, within the limit; the cache's ages; the notice's conditions, one at a time; `updatable()` for a copy, an editable installation and a checkout.
- **`tests/test_install_script.py`:** the real script, with a folder of stand-ins for `pipx`, `tmux`, `git`, `python3` and `apt-get` first on `PATH`: each requirement missing or too old, all reported at once; `sudo`; running projects, with and without `kankan update`, without an environment (no `kankan` command, and one linked to a checkout, each with and without the bin folder on the PATH, running the commands that the script prints), with another kankan first on the PATH, in a folder whose name has a space, in a folder that does not exist, in one with non-ASCII letters read by a real tmux without a UTF-8 locale, and a tmux that cannot list its sessions; a first installation without a tmux server; an editable installation, also with another kankan first on the PATH; another kankan first on the login PATH, and a function of that name in the login files; a truncated script; an unfilled version. The stand-in `pipx` damages the environment and then fails, waits for one or two `SIGINT`, or installs a kankan that does not start: in each case exactly the previous files are back and nothing is left aside. Four `slow` tests use the real `pipx`, when there is one, with a wheel built from the checkout: a first installation, a replacement by hand, and `kankan update` to the latest and to an older release ([slow-tests T§4](slow-tests_spec_technical.md#4-the-real-pipx)).
- **Isolation:** the script and the update write to the user's home (`skill install`, `pipx ensurepath`). Every test and trial sets `HOME`, `PIPX_HOME`, `PIPX_BIN_DIR` and `KANKAN_TMUX_SOCKET` to temporary values, through one helper that refuses to run without all four.
- **`tests/test_update.py`:** the order of stop, install and start through recorded commands, and every row of the failure table of F§4; a tmux that cannot list its sessions, against the absence of a server; the record after a kill, with an unchanged, a newer and a missing `stop.json`, also when the kill came after the installation and nothing is left to install, without a network, without a temporary folder, and with an invalid version; the refusals; a `pipx` that installs elsewhere, fails, is missing or prints nothing, each also with a record; a project that starts or ends while the question is open, with and without `--yes`; one that starts during the stops; a repeated warning shown once; `--yes`, no terminal and `--json`. Subprocess tests send `SIGINT` to the process group during a stop, the installation and a start. One `tmux` test finds a real running project and its agents.
- **`tests/test_kkghrelease.py`:** a bare repository at `…/xtianus/kankan.git` as the remote: a complete release; each refusal leaving no tag and an unchanged remote; a push refused by a hook; Ctrl-C at each step from the creation of the tag to its deletion; the wait ending with success, failure, a silent API and the time limit, with an injected clock; answers that are cut off, from a local server: for the API a body too short, for both the API and the releases page (whose `HEAD` answers have no body) a closed connection and an answer that is not HTTP; `check`, `notes` and `build` of `ghrelease.py`; the names in the workflow file agree with the code; the minimum versions of `install.sh` equal those of `doctor`.
- **`tests/test_packaging.py`:** the wheel has no `deploy` file. **`tests/test_doctor.py`:** both steps of `check_kankan_path`.
- **By hand, at the first release:** F tests 1, 14 and 16 on GitHub and in a fresh Ubuntu 24.04 container. They need the repository itself, so the developer manual lists them with the release steps.

## 11. Accepted limitations

- A reboot or `kill -9` during the few seconds in which pipx replaces the files leaves the previous environment under its temporary name and no working kankan. Running the installation command again repairs it.
- Projects whose agents run on another tmux server than the user's default one are not found. The same holds for a tmux server that still runs after its socket was deleted: tmux reports it like an absent server, and kankan cannot reach its agents either.
- A project of the seat layout of version 1 is not counted as running by `kankan update`.
- A project started by the user while an update is installing, after the last search of T§6.4, meets the existing version mismatch. The same holds for a project started while the installation script, run by hand, is installing.
- `kkghrelease` asks GitHub for the tag as soon as an interrupted push has ended. A push that GitHub still completes after that answer is reported as not arrived; the next run finds the tag on GitHub and says so.
