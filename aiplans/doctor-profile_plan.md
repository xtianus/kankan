# `kankan doctor` login `PATH` check without startup-file output — implementation plan

Implements [doctor-profile technical specification](../aispecs/doctor-profile_spec_technical.md) (Trello card dk818BFh). Test level of the card: focused (`tests/test_doctor.py`), plus mypy.

## 1. Tests first

In `tests/test_doctor.py`, add the tests of [technical §3](../aispecs/doctor-profile_spec_technical.md#3-test-strategy):

- Banner plus sentinel line plus path from a fake `doctor._run`: `OK`, detail equal to the path; the fake records that `new_session=True` was passed.
- Banner only, and sentinel with an empty path: `MANUAL` with `messages.DOCTOR_KANKAN_NOT_ON_PATH`.
- Real `bash` with a temporary `HOME` (`monkeypatch.setenv("HOME", ...)`) whose `.profile` echoes a banner and prepends a directory with an executable `kankan` stub to `PATH`; detail equal to the stub path. `pytest.mark.skipif(shutil.which("bash") is None)`.

Run them serially and see the first and last fail.

## 2. `doctor._run` gains `new_session`

In `kankan/doctor.py`, add the keyword `new_session: bool = False` to `_run` and pass it to `subprocess.run` as `start_new_session`. Existing callers are unchanged.

## 3. `check_kankan_path` uses the sentinel

In `kankan/doctor.py`:

- Add the constant `KANKAN_PATH_SENTINEL = "kankan-doctor-path:"`.
- Run `bash -lc` with a command that prints a newline, the sentinel and `$(command -v kankan)` on one line, with `new_session=True`.
- Parse stdout: the last line starting with the sentinel, rest stripped. Non-empty → `OK` with that path; otherwise (no line, empty path, `_run` returned `None`) → `MANUAL` as today. Ignore the exit status.
- Update the docstring to say startup-file output is discarded.

## 4. Version, type check, tests, mark

- Increment the patch number of `kankan/VERSION` above the integration branch's (0.2.17 on `kankan-agents` at the plan check, so 0.2.18), to avoid a conflict at integration.
- `.venv/bin/mypy` exits 0.
- `.venv/bin/python -m pytest -q tests/test_doctor.py` passes.
- Check by hand: `kankan doctor --no-fix --offline` shows the `kankan-path` row with the path alone on a machine whose `.profile` prints a banner.
- Drop "(not implemented)" from the title of `aispecs/doctor-profile_spec_technical.md`. Do not edit `aispecs/v0.2/` (consolidation only on request).

## Affected files

- `kankan/doctor.py`
- `kankan/VERSION`
- `tests/test_doctor.py`
- `aispecs/doctor-profile_spec_technical.md`
