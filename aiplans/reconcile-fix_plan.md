# Reconcile remedies — implementation plan

Implements [reconcile-fix functional](../aispecs/reconcile-fix_spec_functional.md) and [technical](../aispecs/reconcile-fix_spec_technical.md). No Trello call changes, so [`kanban_requirements.md`](../aispecs/kanban_requirements.md) stays as it is. Runtime code uses the standard library only; mypy must stay clean.

Checked against `kankan-agents` at `ae728c6` (the branch's base, unchanged since the analysis): the functions named below exist with the signatures assumed, and `kankan/VERSION` there is 0.2.70.

## 1. Messages

In `kankan/messages.py`, next to the `RECONCILE_*` constants: the `RECONCILE_REMEDY_*` texts of technical §3 (worded as functional §2), `RECONCILE_REASON_*` texts of technical §2, `RECONCILE_NOTHING_REPAIRED`, `RECONCILE_NONE_REMAIN`; next to `DOCTOR_RECONCILE_STEP`: `DOCTOR_RECONCILE_START_STEP`.

Tests: none of their own (covered by steps 2–4).

## 2. `Issue`, detection and remedies (`kankan/diag.py`)

- Add `remedy` and `instance` to `Issue` (technical §1), with defaults.
- Move the detection body of `reconcile` into `_detect(project)`, filling `instance` for the holder-related kinds; keep what it finds unchanged.
- `reconcile(project, fix)`: without `fix`, `_detect` then `_remedies`; with `fix`, read the inputs of `_fix`, run it, then `_detect` and `_remedies(fix=True)`, returning the `fixed` issues followed by the remaining ones (technical §2).
- `_fix` and `_fix_stranded` also return the `failures` map of technical §2 (skip and Trello-refusal reasons of `_fix_stranded`, `read_failed` events of `cards.converge`).
- `_remedies(project, issues, fix, failures)` as in technical §3, including the stranded-card precedence and the release remedy for a holder with no instance ref (`login.dispatcher_alive`, `stopall.load_record`, `instances.liveness`, `instances.read_proc` for `gave_up`), each liveness and process record read once per instance.

Tests (`tests/test_reconcile.py`): dead holder grouped remedies for not running with and without `stop.json`, running, running and given up, and a second `--fix` that repeats the same text; `unavailable` instance; holder with no instance ref; dead holder with missing worktree; a `_fix_stranded` skip and a Trello refusal with their reasons; every emitted kind has an explicit remedy. Adapt existing tests that expected pre-repair issues in a `fix=True` result.

## 3. Output (`kankan/diag.py`, `kankan/cli.py`)

- `issues_text(issues, fix=False)` as in technical §4: `fixed` lines, "Nothing was repaired.", groups by remedy with the `  → ` line, "No issues remain.", "No issues found.".
- `cli._cmd_reconcile` passes `fix=args.fix`; `issues_data` unchanged (`asdict` carries the new fields).

Tests (`tests/test_reconcile.py`): `--fix` removing a stale prefix prints one `fixed` line, no `stale_prefix` line and "No issues remain."; `--fix` with nothing repairable prints "Nothing was repaired."; report mode remedies for `stale_prefix` and `done_without_merge`; `kankan reconcile --json` through the CLI gives `remedy` and the four existing keys on every issue.

## 4. `doctor` (`kankan/doctor.py`)

The `reconcile` check's step: `DOCTOR_RECONCILE_START_STEP` with `kankan start` or `kankan up` when the dispatcher is not running, `DOCTOR_RECONCILE_STEP` otherwise (technical §5).

Tests (`tests/test_doctor.py`): the step with and without a held dispatcher flock, and with a `stop.json`.

## 5. Acceptance index, documentation, version

- `tests/test_acceptance_index.py`: `"reconcile-fix": 5` in `SECTIONS` and the seven scenarios mapped to the tests of steps 2–4.
- `docs/user-manual.md`: the troubleshooting bullet on `kankan reconcile` says that each issue it leaves is followed by why and what to do, and that `doctor` suggests starting kankan first when it is not running.
- Drop "(not implemented)" from the titles of both reconcile-fix specification files.
- `kankan/VERSION`: increment 0.2.70 → 0.2.71.

## 6. Verification

`.venv/bin/mypy` exits 0; the full suite `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal` passes.

## Affected files

- `kankan/diag.py`
- `kankan/cli.py`
- `kankan/doctor.py`
- `kankan/messages.py`
- `kankan/VERSION`
- `tests/test_reconcile.py`
- `tests/test_doctor.py`
- `tests/test_acceptance_index.py`
- `docs/user-manual.md`
- `aispecs/reconcile-fix_spec_functional.md`
- `aispecs/reconcile-fix_spec_technical.md`
