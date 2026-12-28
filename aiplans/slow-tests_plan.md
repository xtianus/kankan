# Faster slow tests: implementation plan

**Specification:** [functional](../aispecs/slow-tests_spec_functional.md) (approved, with one installation per pipx test) and [technical](../aispecs/slow-tests_spec_technical.md). References `F§n` and `T§n` point to them. Checked against `kankan-agents` e5da979: of the files below, the commits since 45d2019 change only `tests/test_acceptance_index.py`, outside case 1 of `release-install`, and what the hook replaces (`init.SETTLE_SECONDS`, `trello._BUCKET`, `tune.SETTINGS` and `tune.BY_KEY`) is unchanged but for one new setting.

Only tests and documentation change: nothing under `kankan/`, and `kankan/VERSION` stays as it is, which the automatic version check (`phase_check_command`) accepts. Create the worktree's own `.venv` first ([developer manual §1](../docs/developer-manual.md#1-setup-and-tests)). Steps 1 to 4 are independent of each other. Keep every file unchanged while a test run is in progress, because launchers compare the code's hash.

## 1. The ten `kankan up` (T§5)

- `tests/test_up.py`: `wait_poll_seconds` and `poll_seconds` 5 instead of 2 in `test_ten_parallel_up_one_dispatcher_no_duplicate_instance`, and an assertion that the opened project reports 5 for both.
- **Check:** the test 20 times in a row, each run at most 12 seconds (F§5.2). Before the change some runs take over 20 seconds.

## 2. The usage limit (T§3)

- `tests/test_limits.py`: the steps and checks of T§3 in `test_limit_sets_resume_label_and_stale_limit_ignored`, with a small local function that lists the stop comments. Update the docstring: nothing before 30 minutes, one comment, no second one.
- **Check:** the test alone; then the two faults of T§6 on the report.

## 3. The journeys (T§1, T§2)

1. Write `tests/test_process_speed.py` first, with both parts of T§1 (Python loads the hook; the rule for five ways to start a process), and see it fail.
2. `tests/process_speed.py` and `tests/process_hooks/sitecustomize.py`.
3. `tests/fakes/fake_agent.py`: the scenario key `status_line`, also in the module's description.
4. `tests/journeys.py`: `apply(monkeypatch.setattr)` before the first command, the hook folder in `PYTHONPATH`, `wait_poll_seconds` 1, `"status_line": false` in the scenarios.
- **Check:** `tests/test_process_speed.py`, `tests/test_e2e.py`, `tests/test_qa_e2e.py`, `tests/test_suite_e2e.py`, `tests/test_launcher_process.py` and `tests/test_login_e2e.py`. The journeys take about 13 seconds alone: 45 to 65 seconds means that the setting was refused and the dispatcher uses its default of 20.

## 4. The real pipx (T§4)

- `tests/test_install_script.py`: a fixture that requests `real_pipx`, then gives the releases server and the environment, `PIP_COMPILE=0` included, and calls `prepare_shared_pip` on that environment's `PIPX_HOME`; `installed_before`; `assert_laid_out_as_pipx_does`; the four tests in place of the two.
- `tests/test_acceptance_index.py`: case 1 of `release-install` names `the_real_pipx_installs_the_wheel_of_a_release` and `the_real_pipx_replaces_an_installed_version`.
- **Check:** the four tests with `-n 4`, `tests/test_acceptance_index.py`, then the faults of T§6 on the script and on the version of the update. Run once with the preparation of pip disabled, to see that pipx still creates its libraries itself.

## 5. Verification (F§5)

- The remaining fault of T§6, two dispatchers. Revert every fault and check that `git diff` shows none.
- Own times of the eight tests, three runs on a quiet machine, against the table of F§5.1.
- The tests of the table and `tests/test_suite_e2e.py` five times with `-n 16 --dist worksteal` (F§5.4).
- One full run with `--durations=40` for F§5.3, as `workflow.tests` and the suite warden allow. When another suite runs at the same time, the times do not count, only the result.
- Report the times before and after on the card, with the load average.

## 6. Documentation

- Both specification files: drop "(not implemented)" from the titles. F§5: add the measured times after the change if they differ from the trial.
- [release-install T§10](../aispecs/release-install_spec_technical.md#10-tests): four `slow` tests use the real `pipx`, with a link to T§4.
- [`aiknowledge/testing.md`](../aiknowledge/testing.md): how things are, in "Speed and cleanup" and "Writing tests":
  - patches of `conftest.py` do not reach the processes a test starts; `process_speed` and the hook folder do, for the tests that use `journeys.initialize`;
  - a setting outside its range is replaced by its default without an error, so a test that asks for a faster pace checks the value in force;
  - the pipx tests use `PIP_COMPILE=0`, a prepared `shared` folder and a previous version laid out by the test.
- No change in the user manual and none in the test commands of the developer manual.

## Affected files

- `aiknowledge/testing.md`
- `aiplans/slow-tests_plan.md`
- `aispecs/release-install_spec_technical.md`
- `aispecs/slow-tests_spec_functional.md`
- `aispecs/slow-tests_spec_technical.md`
- `tests/conftest.py`
- `tests/fakes/fake_agent.py`
- `tests/journeys.py`
- `tests/process_hooks/sitecustomize.py`
- `tests/process_speed.py`
- `tests/test_acceptance_index.py`
- `tests/test_e2e.py`
- `tests/test_install_script.py`
- `tests/test_limits.py`
- `tests/test_process_speed.py`
- `tests/test_up.py`
