# `kankan release` — implementation plan

Implements the [functional](../aispecs/release_spec_functional.md) (`F§`) and [technical](../aispecs/release_spec_technical.md) (`T§`) specifications.

Checked against `kankan-agents` d3bb985 (0.3.21), which this branch has merged. That version brought `kankan update`, `kankan/releases.py`, `tests/test_releases.py` and `tests/release_helpers.py`, which are about the published versions of kankan. They are unrelated to this feature: keep the two apart, and say in the docstring of `kankan/release.py` which one it is.

Steps 1 and 2 only move or rename existing code. Each later step leaves the program working. Commit once, at the end, unless the work is shared with partners. In each step write the tests first and see them fail, then keep `.venv/bin/mypy` at exit 0 and the files named under "Tests" green. `## Affected files` lists the files to change, not those that only have to stay green.

## Steps

1. **`kankan reset`** (T§2, F§6).
   - `kankan/admin.py`: `release_force` becomes `reset(project, card)`. `kankan/messages.py`: the renamed messages. `kankan/cli.py`: the command `reset`. `kankan/diag.py`: the remedy. `kankan/cards.py`: the docstring that names the old command.
   - Until step 5, `kankan release` only gives the `usage_error` that names `kankan reset`.
   - Tests: `tests/test_admin.py`, `test_reconcile.py`, `test_fencing.py`, `test_limit_reassign.py`, `test_board_version.py`.
2. **Shared parts, behaviour unchanged.**
   - `kankan/integrate.py`: `_run_tests` becomes `run_command`, with the end of the process group in a `finally` (T§4.2) and a parameter for the length of the output, 4,000 characters as today by default (T§7).
   - `kankan/inspector.py`: `redact_values` split out of `redact` (T§6).
   - `kankan/teamreview.py`: `unavailable` split out of `teammates` (T§7).
   - `kankan/init.py`: `_Asker` becomes `Asker`, also in `kankan/doctor.py` and `kankan/migrate.py`. `kankan/cli.py`: `_suite_by_agent` becomes `_by_agent`.
   - Tests: `tests/test_integrate.py`, the Inspector and team review tests, `tests/test_init.py`, `tests/test_doctor.py` and the migration tests. Add one for an interrupted `run_command` that leaves no process.
3. **Release tickets** (T§4.3).
   - `kankan/suitewarden.py`: `_new_ticket`, `create_release`, and the changes of the table in T§4.3. `kankan/messages.py`: `SUITE_QUEUE_RELEASE`.
   - Tests: `tests/test_suitewarden.py`, `test_suite_runner.py`, `test_suitewait.py`, `test_suite_verify.py`, `test_stop_start.py`. New in `tests/test_release_suite.py`: the ticket alone, with the suite warden on and off, a dead owner, `kankan stop`, `reconcile --fix`, `suite status` and `suite cancel`.
4. **The setting** (T§4.2).
   - `kankan/tune.py` and `kankan/messages.py`: `release_prepare_command`. `kankan.tune/config.properties`: its documentation lines, as `kankan doctor` writes them. `docs/user-manual.md`: its line in the configuration reference (appendix B), which a test compares with the settings.
   - Tests: `tests/test_tune_settings.py`, `tests/test_acceptance_index.py`.
5. **The command without the fix card** (T§2–T§5).
   - New `kankan/release.py`; `kankan/cli.py`: parser, handler, signals, `SELF_CHECKING_COMMANDS`.
   - `kankan/release.py` imports at its top everything the command uses, later also `releasecard`, as `kankan/update.py` does: `kankan update` can replace the installed files while a suite runs.
   - A failed suite gives the log and no card until step 6.
   - Tests: new `tests/test_release.py`, the rest of `tests/test_release_suite.py`, `tests/test_board_version.py`, `tests/test_cli_entry.py`. The command refuses agents: `tests/conftest.py` already clears their variables, and the tests run it in their own project, never in the worktree. One test has the user branch checked out in a second worktree, and one runs it as a process of its own on a repository with a local bare `origin` and checks that `main` moved and `origin` did not. Shared helpers go in `tests/suite_helpers.py`.
6. **The fix card** (T§6).
   - New `kankan/releasecard.py`, called by `kankan/release.py`.
   - Tests: new `tests/test_release_card.py`.
7. **Finding the test command** (T§7).
   - New `kankan/releasefind.py`; `kankan/cli.py`: `--find-test-command`. The board settings choose the agent type, so before choosing it the command makes the check of the binding and the board version that `release` skips as a self-checking command.
   - One function writes the prompt and returns the command line to run. The prompt file is in the release folder's Git administrative directory, as in `teamreview._write_prompt`, so it is never among the folder's files.
   - Tests: new `tests/test_release_find.py`. The fakes cannot show whether the prompt works, so also run once, by hand and in the worktree, the command line that this function returns for an available agent type, with the prompt file in a temporary folder. Its answer must pass the parser and name this project's documented full suite. Do not run `kankan release` itself for this: it refuses agents.
8. **`init` and `destroy`** (T§8).
   - `kankan/init.py`, `kankan/destroy.py`, `kankan/messages.py`. In `destroy`, `_is_lock` also accepts `release/lock`: it stays, like kankan's other locks, while the rest of `release/` is deleted.
   - Tests: `tests/test_init.py`, `test_destroy_local.py`, `test_destroy_run.py` (also that `release/lock` stays), and the other `tests/test_destroy*.py` unchanged.
9. **Documents and version** (F§10, T§11).
   - Remove "(not implemented)" from both titles, and add to the sections named in F§10 and T§11 the references to the new specification. Where they state the old command (ops F§5.2, F§9.1 and F§10, ops T§5.2 and T§9, both reconcile-fix files), rewrite it. `kankan reset` replaces the old command also in `aispecs/workflow_spec_technical.md` (the users of the project lock) and `aispecs/limit-reassign_spec_technical.md`.
   - `aispecs/release-install_spec_functional.md` (its out of scope) and `docs/developer-manual.md` (section 9): the merge into `main` and its full suite, done before `kkghrelease`, are `kankan release`.
   - `aispecs/kanban_requirements.md`: `kankan release` among the users of C6, of the checklist and comment rows and of F4.
   - `docs/user-manual.md`: section 6 presents `kankan release` first, with `git merge kankan-agents` as the way by hand; section 9.3; the command table (appendix A). No reference to the specifications.
   - `aiknowledge/architecture.md`: the release tickets and the release folder. `aiknowledge/workflow.md`: how the user branch moves, and `kankan reset` where it names `release --force`.
   - `tests/test_acceptance_index.py`: the scenarios of F§8.
   - `kankan/VERSION`: the next version after the one of `kankan-agents` at that moment.
10. **Verify.** Create the worktree's `.venv` if it is missing. Run `.venv/bin/mypy`, then the full suite as in the [developer manual §1](../docs/developer-manual.md#1-setup-and-tests), or as the card's workflow asks. Outside `aiplans/`, `git grep -E 'release (<card> |.{0,12} )?--force|release_force'` finds the old command only in the two release specifications and in the refusal of F§6 with its tests.

## Affected files

- `aiknowledge/architecture.md`
- `aiknowledge/workflow.md`
- `aiplans/release_plan.md`
- `aispecs/kanban_requirements.md`
- `aispecs/limit-reassign_spec_technical.md`
- `aispecs/reconcile-fix_spec_functional.md`
- `aispecs/reconcile-fix_spec_technical.md`
- `aispecs/release-install_spec_functional.md`
- `aispecs/release_spec_functional.md`
- `aispecs/release_spec_technical.md`
- `aispecs/suitewarden_spec_functional.md`
- `aispecs/suitewarden_spec_technical.md`
- `aispecs/workflow_spec_functional.md`
- `aispecs/workflow_spec_technical.md`
- `aispecs/workflowops_spec_functional.md`
- `aispecs/workflowops_spec_technical.md`
- `docs/developer-manual.md`
- `docs/user-manual.md`
- `kankan.tune/config.properties`
- `kankan/VERSION`
- `kankan/admin.py`
- `kankan/cards.py`
- `kankan/cli.py`
- `kankan/destroy.py`
- `kankan/diag.py`
- `kankan/doctor.py`
- `kankan/init.py`
- `kankan/inspector.py`
- `kankan/integrate.py`
- `kankan/messages.py`
- `kankan/migrate.py`
- `kankan/release.py`
- `kankan/releasecard.py`
- `kankan/releasefind.py`
- `kankan/suitewarden.py`
- `kankan/teamreview.py`
- `kankan/tune.py`
- `tests/suite_helpers.py`
- `tests/test_acceptance_index.py`
- `tests/test_admin.py`
- `tests/test_board_version.py`
- `tests/test_cli_entry.py`
- `tests/test_destroy_local.py`
- `tests/test_destroy_run.py`
- `tests/test_fencing.py`
- `tests/test_init.py`
- `tests/test_inspector.py`
- `tests/test_integrate.py`
- `tests/test_limit_reassign.py`
- `tests/test_reconcile.py`
- `tests/test_release.py`
- `tests/test_release_card.py`
- `tests/test_release_find.py`
- `tests/test_release_suite.py`
- `tests/test_stop_start.py`
- `tests/test_suite_runner.py`
- `tests/test_suitewarden.py`
- `tests/test_teamreview.py`
- `tests/test_tune_settings.py`
