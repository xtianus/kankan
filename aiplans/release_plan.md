# `kankan release` — implementation plan

Implements the [functional](../aispecs/release_spec_functional.md) (`F§`) and [technical](../aispecs/release_spec_technical.md) (`T§`) specifications.

Checked against `kankan-agents` dd6cc43 (0.3.12), which this branch has merged.

Steps 1 and 2 only move or rename existing code. Each later step leaves the program working. Commit once, at the end, unless the work is shared with partners. In each step write the tests first and see them fail, then keep `.venv/bin/mypy` at exit 0 and the files named under "Tests" green.

## Steps

1. **`kankan reset`** (T§2, F§6).
   - `kankan/admin.py`: `release_force` becomes `reset(project, card)`. `kankan/messages.py`: the renamed messages. `kankan/cli.py`: the command `reset`. `kankan/diag.py`: the remedy.
   - Until step 5, `kankan release` only gives the `usage_error` that names `kankan reset`.
   - Tests: `tests/test_admin.py`, `test_reconcile.py`, `test_fencing.py`, `test_limit_reassign.py`, `test_board_version.py`.
2. **Shared parts, behaviour unchanged.**
   - `kankan/integrate.py`: `_run_tests` becomes `run_command`, with the end of the process group in a `finally` (T§4.2).
   - `kankan/inspector.py`: `redact_values` split out of `redact` (T§6).
   - `kankan/teamreview.py`: `unavailable` split out of `teammates` (T§7).
   - `kankan/init.py`: `_Asker` becomes `Asker`. `kankan/cli.py`: `_suite_by_agent` becomes `_by_agent`.
   - Tests: `tests/test_integrate.py`, the Inspector and team review tests, `tests/test_init.py`. Add one for an interrupted `run_command` that leaves no process.
3. **Release tickets** (T§4.3).
   - `kankan/suitewarden.py`: `_new_ticket`, `create_release`, and the changes of the table in T§4.3. `kankan/messages.py`: `SUITE_QUEUE_RELEASE`.
   - Tests: `tests/test_suitewarden.py`, `test_suite_runner.py`, `test_suitewait.py`, `test_suite_verify.py`, `test_stop_start.py`. New in `tests/test_release_suite.py`: the ticket alone, with the suite warden on and off, a dead owner, `kankan stop`, `reconcile --fix`, `suite status` and `suite cancel`.
4. **The setting** (T§4.2).
   - `kankan/tune.py` and `kankan/messages.py`: `release_prepare_command`. `kankan.tune/config.properties`: its documentation lines, as `kankan doctor` writes them.
   - Tests: `tests/test_tune_settings.py`.
5. **The command without the fix card** (T§2–T§5).
   - New `kankan/release.py`; `kankan/cli.py`: parser, handler, signals, `SELF_CHECKING_COMMANDS`.
   - A failed suite gives the log and no card until step 6.
   - Tests: new `tests/test_release.py`, the rest of `tests/test_release_suite.py`, `tests/test_board_version.py`, `tests/test_cli_entry.py`.
6. **The fix card** (T§6).
   - New `kankan/releasecard.py`, called by `kankan/release.py`.
   - Tests: new `tests/test_release_card.py`.
7. **Finding the test command** (T§7).
   - New `kankan/releasefind.py`; `kankan/cli.py`: `--find-test-command`.
   - Tests: new `tests/test_release_find.py`. Then try it once by hand with a real harness in a throwaway clone, since the fakes cannot show whether the prompt works.
8. **`init` and `destroy`** (T§8).
   - `kankan/init.py`, `kankan/destroy.py`, `kankan/messages.py`.
   - Tests: `tests/test_init.py`, `test_destroy_local.py`, `test_destroy_run.py`.
9. **Documents and version** (F§10, T§11).
   - Remove "(not implemented)" from both titles, and add to the sections named in F§10 and T§11 the references to the new specification.
   - `aispecs/kanban_requirements.md`: `kankan release` among the users of C6, of the checklist and comment rows and of F4.
   - `docs/user-manual.md`: section 6 presents `kankan release` first, with `git merge kankan-agents` as the way by hand; section 9.3; the command table; the configuration reference. No reference to the specifications.
   - `aiknowledge/architecture.md`: the release tickets and the release folder. `aiknowledge/workflow.md`: how the user branch moves.
   - `tests/test_acceptance_index.py`: the scenarios of F§8.
   - `kankan/VERSION`: the next version after the one of `kankan-agents` at that moment.
10. **Verify.** Create the worktree's `.venv` if it is missing. Run `.venv/bin/mypy`, then the full suite as in the [developer manual §1](../docs/developer-manual.md#1-setup-and-tests). Then, in a throwaway clone with a local bare `origin` and `test_command=true`, run one release and check that `main` moved and `origin` did not.

## Affected files

- `aiknowledge/architecture.md`
- `aiknowledge/workflow.md`
- `aiplans/release_plan.md`
- `aispecs/inspector_spec_technical.md`
- `aispecs/kanban_requirements.md`
- `aispecs/reconcile-fix_spec_functional.md`
- `aispecs/reconcile-fix_spec_technical.md`
- `aispecs/release_spec_functional.md`
- `aispecs/release_spec_technical.md`
- `aispecs/suitewarden_spec_functional.md`
- `aispecs/suitewarden_spec_technical.md`
- `aispecs/workflow_spec_functional.md`
- `aispecs/workflowops_spec_functional.md`
- `aispecs/workflowops_spec_technical.md`
- `docs/developer-manual.md`
- `docs/user-manual.md`
- `kankan.tune/config.properties`
- `kankan/VERSION`
- `kankan/admin.py`
- `kankan/cli.py`
- `kankan/destroy.py`
- `kankan/diag.py`
- `kankan/init.py`
- `kankan/inspector.py`
- `kankan/integrate.py`
- `kankan/messages.py`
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
