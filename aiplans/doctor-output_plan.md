# Findings of `kankan doctor` shown as they are found — implementation plan

Implements the [functional](../aispecs/doctor-output_spec_functional.md) (`F§`) and [technical](../aispecs/doctor-output_spec_technical.md) (`T§`) specifications. Each step starts with its tests. Commit once, at the end.

Checked against integration commit `d5e1a69`: the doctor entry point, board settings checks and test seams match the specification. Cover the existing abbreviated `--j` parsing when checking the CLI output path.

## 1. Report each model check

- Test in `tests/test_phase_settings.py`: F§5 test 2, plus a type whose check is not due.
- Add `checked` to `boardsettings.run_checks` (T§2).
- **Files:** `kankan/boardsettings.py`, `tests/test_phase_settings.py`.

## 2. Report each finding from `doctor`

- Tests in `tests/test_doctor.py`: F§5 tests 1, 6 and 9 through `doctor.run(..., found=...)`, and the `doctor` half of test 2 (T§5).
- Add `Found` and the `found` parameter to the functions it lists and to `run` (T§1). Use `say` and `checked` in `_setting_cards` and split `_check_lines` (T§2).
- Adapt the direct calls and the `run_checks` stub listed in T§5.
- **Files:** `kankan/doctor.py`, `tests/test_doctor.py`, `tests/test_devin_board.py`, `tests/test_model_check_limits.py`, `tests/test_codex_model_checks.py`.

## 3. Print the findings as they arrive

- Tests in `tests/test_doctor.py`: F§5 tests 3, 4, 5, 7 and 8 through the command line.
- Split `report_text` (T§3). Change `_cmd_doctor`, `CommandResult` and `main`, and add the printing helper that survives a closed output (T§4).
- **Files:** `kankan/doctor.py`, `kankan/cli.py`, `tests/test_doctor.py`.

## 4. Documentation and version

- Drop "(not implemented)" from both titles and apply the changes of F§4 and T§6 to the operations specification.
- User manual: in the paragraph on `kankan doctor` of the installation section, say that findings appear as they are found and that manual steps and suggestions come last.
- Register the acceptance tests in `tests/test_acceptance_index.py` and increment `kankan/VERSION`.
- **Files:** `aispecs/doctor-output_spec_functional.md`, `aispecs/doctor-output_spec_technical.md`, `aispecs/workflowops_spec_functional.md`, `aispecs/workflowops_spec_technical.md`, `docs/user-manual.md`, `tests/test_acceptance_index.py`, `kankan/VERSION`.

## 5. Verify

- Run `.venv/bin/mypy`, then the full suite, as in [developer manual §1](../docs/developer-manual.md#1-setup-and-tests).
- Run `kankan doctor --no-fix`, which writes nothing, from the worktree's `.venv` in a terminal and check that the lines appear one by one, with pauses at the logins and the board. Repeat it with `| head -3; echo "${PIPESTATUS[0]}"`: no traceback, and the exit status is `doctor`'s.

## Affected files

- `aispecs/doctor-output_spec_functional.md`
- `aispecs/doctor-output_spec_technical.md`
- `aispecs/workflowops_spec_functional.md`
- `aispecs/workflowops_spec_technical.md`
- `docs/user-manual.md`
- `kankan/VERSION`
- `kankan/boardsettings.py`
- `kankan/cli.py`
- `kankan/doctor.py`
- `tests/test_acceptance_index.py`
- `tests/test_codex_model_checks.py`
- `tests/test_devin_board.py`
- `tests/test_doctor.py`
- `tests/test_model_check_limits.py`
- `tests/test_phase_settings.py`
