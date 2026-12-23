# Version mismatch reported by `kankan doctor` — implementation plan

Implements [doctor version F](../aispecs/doctor-version_spec_functional.md) as specified in [doctor version T](../aispecs/doctor-version_spec_technical.md). Checked against `kankan-agents` at `3370d2e`, which is merged into the card branch: its [kankan path](../aispecs/kankan-path_spec_technical.md) change adds the interpreter (`python`) to `build.identity()`, which this check ignores, and hands agent commands to the launcher's kankan. `doctor` is not one of those commands, so it always describes the copy that was called. Create the worktree's `.venv` first ([developer manual §1](../docs/developer-manual.md#1-setup-and-tests)). In each step write the tests before the code.

## 1. Record and read the running identities (T§1)

- `tests/test_codecheck.py`: the cases of T§4 for `running_identities`. Use the test's own PID for a live process, and `procutil.start_time` plus one for a reused PID.
- `kankan/instances.py`: `_occupy` passes `identity=build.identity()` to its `write_proc`. Import `build` at module level: it imports nothing of kankan but the version.
- `kankan/codecheck.py`: `running_identities(paths)`. Extend the module docstring, which names two detectors. A module-level import of `instances` creates no cycle: `codecheck` is imported only inside functions of `launcher` and `agentcmds`.

## 2. The doctor check (T§2)

- `tests/test_doctor.py`: F§5 tests 1 to 4 and 6, and no `running-version` finding in the version-1 clone test.
- `tests/test_stop_start.py`: F§5 test 5, with the existing `hold` helper and its `identity` argument.
- `kankan/messages.py`: the six texts, worded exactly as in F§3.
- `kankan/doctor.py`: `check_running_version(paths)`, called in `project_checks` right after the `project` finding.

## 3. Documents and version

- `tests/test_acceptance_index.py`: the entry `doctor-version` with the six scenarios, and its section number 5 in `SECTIONS`.
- `aispecs/workflowops_spec_functional.md` §4, `aispecs/workflowops_spec_technical.md` §4, `aispecs/workflowagents_spec_functional.md` §11 and `aispecs/workflowagents_spec_technical.md` §11: the changes listed in F§4 and T§5, with links to the feature's files.
- Drop "(not implemented)" from the two `doctor-version` titles.
- `docs/user-manual.md`: in §8, `kankan doctor` tells after an update whether an old kankan is still running and how to restart it. The troubleshooting entry on `kankan doctor` mentions the check in one sentence.
- `aiknowledge/architecture.md`: extend the sentence on `build.identity`: `doctor` compares the identities in the process records of the running launchers and dispatcher with its own, trusting a record only while its recorded process is alive.
- Increment `kankan/VERSION`.

## 4. Checks

- `.venv/bin/mypy` exits 0.
- The focused tests of the files above and `tests/test_instances.py`, then the full suite as the card's workflow asks: `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal`.

## Affected files

- kankan/instances.py
- kankan/codecheck.py
- kankan/doctor.py
- kankan/messages.py
- kankan/VERSION
- tests/test_codecheck.py
- tests/test_doctor.py
- tests/test_stop_start.py
- tests/test_acceptance_index.py
- aispecs/doctor-version_spec_functional.md
- aispecs/doctor-version_spec_technical.md
- aispecs/workflowops_spec_functional.md
- aispecs/workflowops_spec_technical.md
- aispecs/workflowagents_spec_functional.md
- aispecs/workflowagents_spec_technical.md
- docs/user-manual.md
- aiknowledge/architecture.md
