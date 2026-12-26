# Outstanding review problems of the installation and update — implementation plan

Card [qYNkIpgx](https://trello.com/c/qYNkIpgx). Implements the changes this card made to the [functional specification](../aispecs/release-install_spec_functional.md) (F) and the [technical specification](../aispecs/release-install_spec_technical.md) (T) of the feature, which is already implemented: `git diff 7f68e26 -- aispecs/release-install*` shows only what is new. It replaces the plan of the original feature, which remains in Git history.

Written against `7f68e26` (`kankan/VERSION` 0.3.26). All five problems were reproduced there, with these related ones, which the steps also fix:

| Related problem reproduced | Step |
|---|---|
| The script reports success although a login shell finds another kankan first | 1 |
| A project started while the update stops the others is not stopped, and the update reports success | 3 |
| Ctrl-C during `git tag` or `git tag -d` also says that nothing was pushed and leaves the tag | 5 |

A cut-off answer affects `read_runs` only: the requests made through `kankan/releases.py` already become a `network_error`. Step 4 adds a test that holds this.

Each step writes its tests first, sees them fail without the fix, then writes the code. Commit once at the end.

## Steps

1. **`deploy/bin/install.sh`: running projects on every path** (F§3 step 5, F§3.1, T§3 steps 2 and 4).
   - `main`: `check_editable` stays conditional on `$ENV_DIR`; `check_running` moves out of that condition and runs whenever `KANKAN_UPDATE` is not 1. The order stays editable, then running.
   - `check_editable`: the message lists the whole sequence, with stopping the projects first and starting them at the end.
   - `check_running`: when it advises `kankan stop` and `command -v kankan` finds nothing, print first `pipx install --force <wheel>`. The address of the wheel is built in `install_release`: move it to a function or variable that both use.
   - `check_path`: compare the path found with `$ENV_DIR/bin/kankan`, both through `readlink -m`, and warn when they differ.
   - Tests in `tests/test_install_script.py`, with `STUB_SESSIONS` naming two projects: after an editable installation is refused, then removed with its link, the second run exits 2, names both folders, prints the `pipx install --force` command with the address of the wheel before `kankan stop`, and installs nothing; with no environment and `$PIPX_BIN_DIR/kankan` linked to a checkout, the same, with the link unchanged (the stand-in link must lead to an executable file, and its folder must be on the script's PATH, for the `pipx` command to be absent from the message); without an environment, a tmux that cannot list its sessions changes nothing. The message for an editable installation names `kankan stop` before `pipx uninstall kankan`. A first installation works when no tmux server runs: `test_a_first_installation_installs_the_wheel_the_skills_and_says_what_next` already covers it through the stand-in's default answer; also assert there that `list-sessions` was asked. An update (`KANKAN_UPDATE=1`) without an environment does not ask tmux. Another kankan first on the login PATH: exit code 0 and a warning with its path; no warning in the usual case.
2. **`kankan update` only where the script installs** (F§4 failure table, T§6.2).
   - `kankan/update.py`: `Commands` gets one more operation, which returns the folder of kankan that the script will replace, and `default_commands` implements it with `pipx environment --value PIPX_LOCAL_VENVS`. It raises `KankanError(NEEDS_ACTION)` when `pipx` cannot run, fails or prints nothing.
   - `_Update.prepare` compares it with `sys.prefix`, both resolved, after `commands.check` and before `commands.find`.
   - `kankan/messages.py`: one text for the two folders, with both remedies of F§4, and one for a `pipx` that does not answer.
   - `run()`: catch `ValueError` with `OSError` around `prepare`, as `apply` already does, so that no early end leaves the projects of a cut-off update stopped. The choice of the message there must give `UPDATE_ERROR` for a `ValueError` too: only `KeyboardInterrupt` is an interruption.
   - Tests in `tests/test_update.py`: `World` answers with the resolved `sys.prefix` by default, and `DRIVER` replaces the operation as it does `find_running`. Folders that differ: `needs_action`, both folders in the message, events only `check`, no question. The same path through a symbolic link is accepted. The real operation with a stand-in `pipx` on PATH: a good answer, a failure, an empty answer, no `pipx`. For each failure, a recorded project of a cut-off update is started and reported, and one that does not start is named with `needs_action`. A `ValueError` raised in `prepare` starts the recorded projects too, and the message holds its text and not "interrupted".
3. **`kankan update` looks again** (F§4 step 2 and failure table, T§6.3, T§6.4).
   - `_Update.prepare`: one helper finds the projects and sets `agents` and `files`. Ask, find again, and ask again only when a project was not in the list just shown. The plan uses the last list.
   - `_Update.stop_and_install`: after the stops and the check of `interrupts.requested`, when something was stopped, find once more; any project found ends with a new message and no installation. Check `interrupts.requested` again before reporting the result of this search. `apply` catches `KankanError` too, since `find` can raise it, and uses its message.
   - Tests: a project added inside `confirm` gives the events `check, confirm, confirm`, then the stops of both, and the second question lists both with their agents; declining the second question changes nothing; through the command line with `--yes` it is included without a question; a listed project that ends inside `confirm` is neither stopped nor started, and with none left the update installs. A project added inside `on_stop` is named, nothing is installed, and the stopped one is started; the same when a stopped project is started again by someone. A `find` that raises after the stops starts the stopped projects. `SIGINT` during that `find` is reported as an interruption. With a record of a cut-off update, a tmux error at the second search of `prepare` still starts the recorded projects.
   - `DRIVER` in the Ctrl-C tests replaces `find_running` with a constant list: make it leave out the folders that have a `stop.json`.
4. **`deploy/ghrelease.py`: cut-off answers** (T§4 step 5). `read_runs` also catches `http.client.HTTPException`. Tests in `tests/test_kkghrelease.py`, with a local server that sends fixed bytes and closes: a body shorter than its `Content-Length`, an answer that is not HTTP, and a connection closed without an answer give `None`. The first two fail without the fix; the third is an `OSError` and only guards. For the releases page, which is asked with `HEAD` and so has no body to cut, use the last two: `latest_release` refuses, and a waiting that receives them goes on until the release is published. These also pass without the fix: they hold what already works.
5. **`deploy/ghrelease.py`: Ctrl-C after tagging begins** (F§2.1 step 3, T§4 step 4).
   - `Release` gets a mark, false at first, that `tag_and_push` sets just before `git tag`. The `KeyboardInterrupt` handler of `release()` chooses the message from it. The existing handler around `push` stays.
   - The message for a GitHub that cannot be asked and the new one come from one function, so that both give `WORKFLOW_PAGE` and say to delete the tag with `git tag -d` if `git tag -l` shows it.
   - Tests: `push` interrupted and then an interruption in `git ls-remote`, in `git tag -d`, and in `git tag` itself: exit code 1, `git tag -d v0.3.9` in the output, and "nothing was pushed" absent. An interruption at the question still says "nothing was pushed" and leaves no tag. `test_ctrl_c_while_pushing_removes_the_tag` stays as it is.
6. **Acceptance index.** `tests/test_acceptance_index.py`, `release-install`: add test 18, and the new tests to 4, 5, 6 and 15.
7. **Documents.**
   - [User manual](../docs/user-manual.md) §2: an editable installation is removed only after stopping the projects. §8: the question is asked again when another project started meanwhile, and `PIPX_HOME` and `PIPX_BIN_DIR` must be set as at the installation. No links to specifications.
   - [Developer manual](../docs/developer-manual.md) §8: stop the projects before `pipx uninstall kankan`.
   - `aiknowledge/architecture.md`, section on installation and releases: `kankan update` refuses when `pipx` uses another folder than the one kankan runs from.
8. **Version and checks.** Increment `kankan/VERSION` in the commit of the code. Run `bash -n deploy/bin/install.sh` (and `shellcheck` when installed), `.venv/bin/mypy`, then the full suite as [developer manual §1](../docs/developer-manual.md#1-setup-and-tests) says. It includes the two `slow` tests with the real `pipx`, which check that the comparison of step 2 accepts a real installation.

## Risks

- **The machine that runs the tests also runs kankan's agents.** Every test and trial of `install.sh` and `kankan update` goes through `isolated_env` and `run_isolated` of `tests/release_helpers.py`.
- **A false alarm of the search after the stops would block every update.** It relies on a successful `kankan stop` leaving no live dispatcher or instance, which `stop_all` checks before it reports success. After the last session ends, tmux answers "no server running", which counts as no project: 150 of 150 trials with tmux 3.4.

## Affected files

- `aiknowledge/architecture.md`
- `aiplans/release-install_plan.md`
- `aispecs/doctor-profile_spec_technical.md`
- `aispecs/release-install_spec_functional.md`
- `aispecs/release-install_spec_technical.md`
- `aispecs/workflowops_spec_technical.md`
- `deploy/bin/install.sh`
- `deploy/ghrelease.py`
- `docs/developer-manual.md`
- `docs/user-manual.md`
- `kankan/VERSION`
- `kankan/doctor.py`
- `kankan/messages.py`
- `kankan/update.py`
- `tests/test_acceptance_index.py`
- `tests/test_doctor.py`
- `tests/test_install_script.py`
- `tests/test_kkghrelease.py`
- `tests/test_update.py`
