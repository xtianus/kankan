# Version mismatch reported by `kankan doctor` — technical specification

Implements the [functional specification](doctor-version_spec_functional.md) (cited `F§`). It changes [operations T§4](workflowops_spec_technical.md#4-kankan-doctor) and [agents T§11](workflowagents_spec_technical.md#11-version-mismatch).

## 1. The running identities

**Implements F§2.** The dispatcher and every launcher record their code identity (`build.identity()`: `code`, `version`, `package` and `python`, of which this check uses the first three) in their process records, `dispatcher.proc.json` and `instances/<instance>.proc.json` ([agents T§4.2, T§6.1, T§11](workflowagents_spec_technical.md#11-version-mismatch)). The record's format does not change.

**Recorded earlier.** Today `Launcher.start` adds the identity only after it has prepared the worktree and finished interrupted work, which can take long. `instances._occupy` runs in the launcher and writes the new record with the launcher's PID: it now passes `identity=build.identity()` in that same `write_proc`. The later write in `Launcher.start` stays and gives the same value. What remains uncounted is the short time between taking the flock and this write, while a dead predecessor's processes are ended.

`codecheck.running_identities(paths: Paths) -> list[tuple[str, dict[str, Any]]]` returns the name (`dispatcher` or the instance name) and the recorded `identity` of each running process: the dispatcher first, then the instances sorted by name. The instances are the `*.proc.json` files of `instances_dir(paths)` whose stem matches `instances.NAME_RE`.

A record counts only when all of these hold:
- it is a JSON object with the current `procutil.boot_id()`;
- its main process, the entry `dispatcher` or `launcher`, has a start time and `procutil.alive(pid, start)` is true;
- its `identity` is an object with a `code`.

Anything else is left out without an error. A malformed or unreadable file is already the `state` finding of `doctor.check_state`.

**Why the process and not the lock.** A launcher takes its flock before it replaces the record of its predecessor (`instances.occupy`), and the dispatcher likewise. A held lock next to an old record would report the predecessor's kankan for a new process. The recorded PID with its start time ties the identity to the process that wrote it. The read also creates no file and takes no lock, so `--no-fix` keeps its promise and `doctor` cannot disturb an occupation.

**Not covered.**
- Supervisors keep the code they were started with, and their identity is not recorded. A supervisor only restarts its child, which loads its code from disk and records its own identity. While a supervisor waits to restart a crashed launcher, F§2 counts the instance as crashed.
- Partner and Inspector workers are separate processes that end with their attempt. Their code is not recorded either.

## 2. The doctor check

**Implements F§3.** `doctor.check_running_version(paths: Paths) -> Check` compares `code` with `build.identity()["code"]` of its own process:

| Result of `running_identities` | `Check("running-version", …)` |
|---|---|
| empty | `SKIPPED`, `DOCTOR_RUNNING_NONE` |
| every code equal | `OK`, `DOCTOR_RUNNING_OK` with the version |
| any code different | `MANUAL`, `DOCTOR_RUNNING_OTHER`, with the action `DOCTOR_RUNNING_STEP` |

- The different ones are grouped by `code`, in the order of their first process. A group shows the version and package directory of that first process, `?` for a missing one, and the names. Processes on the current code are not named.
- `project_checks` calls it right after the `project` finding, before the first repair. The cases without a finding in F§3 are those where `project_checks` returns earlier. The check does not depend on `fix` or `online`.
- `MANUAL` gives exit 14 and the numbered step through the existing code of `closing_lines` and `cli._cmd_doctor`.

New texts in `messages.py`: `DOCTOR_RUNNING_NONE`, `DOCTOR_RUNNING_OK`, `DOCTOR_RUNNING_SIDE` (version, directory and code of one kankan), `DOCTOR_RUNNING_GROUP`, `DOCTOR_RUNNING_OTHER` and `DOCTOR_RUNNING_STEP`.

**The manual step.** `kankan stop --graceful` answers `usage_error` when an instance runs other code (`stopall.refuse_other_code`), so the step names the immediate stop. That stop writes `stop.json`, which `kankan start` needs.

`stopall.refuse_other_code`, `agentcmds.check_code` and `codecheck.step` do not change: the first two ask about instances they already know, and the third compares with the files on disk.

## 3. Board requirements

None: the check reads only local files.

## 4. Test strategy

- `tests/test_codecheck.py`, for `running_identities`: records written by `dispatcher.write_proc` and `instances.write_proc` for the test's own process are returned in order; records of a dead process, of a reused PID (another start time), without a start time, of another boot, without an identity, malformed, or with a file name that is no instance name are left out; no file is created in an empty project directory. An instance just occupied with `instances.occupy`, before any other write, is returned with `build.identity()`, and so is a launcher of `make_launcher`: this ties the reader to the real writers.
- `tests/test_doctor.py`: F§5 tests 1 to 4 and 6 through `doctor.run`, test 1 for each combination of `fix` and `online`, with the check's position after `project`. The process records must be unchanged by the run. Retired: the version-1 clone check is no longer required (see [v1-board-tests F§3](v1-board-tests_spec_functional.md#3-changes-to-existing-acceptance-tests)).
- `tests/test_stop_start.py`: F§5 test 5 with the existing holder process, which occupies the instance with `instances.occupy` and then records another identity: `MANUAL` before `stop_all`, `SKIPPED` after it. The crash and reboot cases are covered by `test_codecheck.py`.

The six acceptance tests are registered in `tests/test_acceptance_index.py` under `doctor-version`, section 5. No live test: the board is not involved.

## 5. Changes to the current specification

- [Operations T§4](workflowops_spec_technical.md#4-kankan-doctor), **Project**: gains the running identities, with a link to this file.
- [Agents T§11](workflowagents_spec_technical.md#11-version-mismatch): `kankan doctor` compares the identities of the running launchers and of the dispatcher with its own. The launcher records its identity when it occupies the instance.
