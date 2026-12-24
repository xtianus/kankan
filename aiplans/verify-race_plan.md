# Suite warden tests that depend on timing — implementation plan

[Functional specification](../aispecs/verify-race_spec_functional.md) · [Technical specification](../aispecs/verify-race_spec_technical.md)

Checked against `kankan-agents` at `ad0f4cc`. A prototype of steps 2 to 4 in a scratch copy passed with and without the detector of step 1, and in 10 of 10 runs under load. Only tests and documents change: nothing under `kankan/`, so `kankan/VERSION` stays.

1. **Detector, before the change.** Outside the repository, write a pytest plugin that replaces `suitewarden.create` as technical §1 describes: call the original, wait up to 4 seconds while the ticket on disk is open, return the original's result unchanged. Load it with `PYTHONPATH=<its folder>` and `-p <its module>` on the five suite warden files (`test_suite_verify.py`, `test_suitewarden.py`, `test_suite_runner.py`, `test_suitewait.py`, `test_suite_e2e.py`). Expected: the nine failures of the table in technical §1 and no other. This is the failing test of the change; the plugin is never committed.
2. **Held runs in `tests/test_suite_verify.py`** (technical §2). Add the fixture `held`, make `project` depend on it and use its command as `test_command`, and make `fabricate` take the command from the project's settings; the import of `FAILING` goes. In `test_first_verify_submits_waits_and_a_later_one_records_the_pass`, release the run, assert that it ended as `passed`, and remove the flag file before the last `verify`. Change no assertion of the other tests, and rename none: `tests/test_acceptance_index.py` names them. Tests: the whole file, with and without the detector.
3. **The other order** (technical §3). Add `test_a_run_that_ends_before_the_wait_is_recorded_by_the_same_verify`. The wrapper of `suitewarden.create` returns the record the original returned, and the test asserts that this record was open. Add the test to acceptance test 17 of `suitewarden` in `tests/test_acceptance_index.py`. Tests: the new test and `tests/test_acceptance_index.py`. Check once that the test covers the branch: with the line of `integrate._verify_in_turn` that reads the record again after `wait` temporarily removed, it fails; restore the line.
4. **The two agents in `tests/test_suite_e2e.py`** (technical §4). In `test_two_agents_asking_at_once_run_one_after_the_other`, put a `suite_helpers.blocker` before the first agent's `interval_command`, and release it after the assertion on the second agent's position. Tests: both cases, with and without the detector.
5. **Documents.** In `aiknowledge/testing.md`, "Writing tests", state the rule: a test that expects a suite warden ticket to be open holds its run with `suite_helpers.blocker`, because a short command can end before the command under test looks at the ticket. Drop "(not implemented)" from both specification titles.
6. **Checks.** Run the detector on the five files again: no failure. Run five copies of `tests/test_suite_verify.py` at the same time, each with `-n 3`, twice: no failure. Then run the full suite as `AGENTS.md` says. `git diff --stat <integration branch> -- kankan` must be empty.

## Affected files

- aiknowledge/testing.md
- aiplans/verify-race_plan.md
- aispecs/verify-race_spec_functional.md
- aispecs/verify-race_spec_technical.md
- tests/test_acceptance_index.py
- tests/test_suite_e2e.py
- tests/test_suite_verify.py
