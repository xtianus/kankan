# Suite warden tests that depend on timing — technical specification (not implemented)

Implements the [functional specification](verify-race_spec_functional.md). It extends the test strategy of the suite warden ([suite warden T§13](suitewarden_spec_technical.md#13-test-strategy)). No file under `kankan/` changes, so `kankan/VERSION` stays as it is.

## 1. The race

`integrate._verify_in_turn` calls `suitewarden.create`, which starts a real detached runner and returns the ticket's record with its first estimate, normally still open. It then calls `suitewarden.wait`, which reads the record again. When the run ended between the two, `wait` answers `waiting: False` and `_verify_in_turn` goes on to the result, so the data of `kankan verify` has no `waiting` key. This is the behaviour of [suite warden T§9](suitewarden_spec_technical.md#9-verification), and it stays.

`tests/test_suite_verify.py` used the test command `FAILING` of `tests/test_integrate.py` (`test ! -e fail.txt`) alone, which ends in milliseconds. Its tests expected an open run and got one only when the test process was faster than the runner. The [global pause](global-pause_spec_functional.md) card met the same failures and corrected this file first ([§2](#2-the-runs-of-test_suite_verifypy-are-held-open)). The rest of this specification is what that correction left open.

**How it was measured.** A pytest plugin kept outside the repository replaced `suitewarden.create` with a wrapper that waits up to 4 seconds for the run to end, then returns what the original returned. The limit is what makes it a detector: a run that its test holds open outlasts it and is still open afterwards, while a run that is only assumed to be open has ended. With it, exactly these tests of the five suite warden files failed before both changes:

| Test | Cases | What it assumes |
|---|---|---|
| `test_suite_verify.py::test_ended_without_result_submits_a_new_one` | 4 | an instant command is still running |
| `test_suite_verify.py::test_first_verify_submits_waits_and_a_later_one_records_the_pass` | 1 | the same, twice |
| `test_suite_verify.py::test_verify_waiting_message` | 1 | the same |
| `test_suite_verify.py::test_integrate_refuses_without_a_passing_verification` | 1 | the same |
| `test_suite_e2e.py::test_two_agents_asking_at_once_run_one_after_the_other` | 2 | a run of 1.5 seconds outlasts the second agent's `kankan suite submit` |

## 2. The runs of `test_suite_verify.py` are held open

The integration branch already contains this part, which stays as it is:

- The fixture `go` is the path of a flag file in `tmp_path`, outside the worktree, so it never counts as a changed file.
- The `project` fixture sets a `test_command` that waits for this file and then runs `FAILING`. Every real run of the module is therefore held, also in tests added later. A test that needs the end of a run creates the file.
- `fabricate` writes the project's own `test_command` into the ticket. This is essential: `suitewarden.verification` ignores a ticket with another command, so with two different commands the tests on fabricated tickets would not test the ticket they fabricate, and `test_ended_without_result_submits_a_new_one` would pass without checking anything.
- `test_setting_off_runs_as_before` builds its own project and keeps the instant command: there the run is part of the command.
- `suite_helpers.cleanup`, used by the `agents` fixture, ends the runs left open.
- `test_first_verify_submits_waits_and_a_later_one_records_the_pass` creates the file after the first answer, lets the later `kankan verify` record the pass, and removes the file before the last `kankan verify`, whose new run is held again.

## 3. The test of the other order

A new test in `test_suite_verify.py`, `test_a_run_that_ends_before_the_wait_is_recorded_by_the_same_verify`, wraps `suitewarden.create` with `monkeypatch`. The wrapper calls the original, releases the run by creating the `go` file, waits for its end with `suite_helpers.finished` and returns **the record the original returned**, which is still open because the run was held. Returning the final record instead would skip `suitewarden.wait` and so the branch under test.

It checks that:

- the record returned by `create` was open and the run then `passed`, so the order was the intended one;
- the answer has `ok: true`, `skipped: false` and no `waiting`;
- `verifications[tested]` holds the pass, the ticket is `used`, there is one ticket, and the signal is not `waitingtests`.

## 4. The two agents of `test_suite_e2e.py`

The first agent's command becomes the command of a `suite_helpers.blocker` followed by today's `interval_command` of 1.5 seconds. The test releases it only after the second agent's `submit` has answered `position: 2`. The 1.5 seconds stay for another purpose, on which a pass does not depend: they leave a second run that wrongly ignores the turn the time to write its lines between those of the first, which the check of the order then finds, as today. That a second ticket stays `waiting` while the first run is held is checked separately, by `test_a_run_waits_for_the_turn_of_another_worktree` of `test_suite_runner.py`.

## 5. The other tests, checked and unchanged

- **`test_suitewarden.py`, `test_suite_runner.py`:** every test that needs an open ticket holds it with `blocker`, with a turn taken by another participant, or with processes that sleep for 60 seconds. The others read the ticket after `finished`.
- **The runs of 60 seconds, an accepted limitation:** in `test_suite_runner.py` these `sleep 60` are the processes whose end the test checks (detached, without the marker, left by a killed runner). They would end too early only if one such test took more than a minute instead of a few seconds. Each of its waits fails after 15 seconds at most, so a machine that slow fails these tests in other ways too.
- **`test_suitewait.py`:** the tickets are records written by the test, without a runner.
- **`test_suite_e2e.py`, the rest:** `blocking_command`, `blocker` or written records. The plugin of [§1](#1-the-race) does not reach the agents of the two `tmux` tests, which are other processes; both use `blocking_command`.

## 6. Verification

- The detector of [§1](#1-the-race) finds no failure in the five files. Stricter forcing, where `create` returns only when the run has ended, can only fail tests that hold their run open on purpose.
- `tests/test_suite_verify.py` passes in repeated runs, with several copies of it running at the same time on more workers than cores. Before the change, 2 of 5 such copies failed on an 8-core machine.
- The full suite passes.
