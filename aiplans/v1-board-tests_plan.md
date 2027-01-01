# Removing version-1 board tests — implementation plan

Implements the [functional specification](../aispecs/v1-board-tests_spec_functional.md) and [technical specification](../aispecs/v1-board-tests_spec_technical.md). Verified against integration commit `e288d5e`.

No file under `kankan/` or `pyproject.toml` changes, so `kankan/VERSION` is not incremented.

## 1. Delete version-1 board fixtures and migration tests

Delete `tests/test_migrate.py`, `tests/fixtures/v1_board.py`, `tests/fixtures/v1_board.json` and `tests/fixtures/v1_pre_push` (T§1).

## 2. Trim and re-target version-1 board tests in remaining modules

Apply the per-file removals, unused-import/parameter cleanups, docstring updates and version-3 re-targets of T§2:

- `tests/test_board_version.py`: replace `v1_board`/`REFUSED_V1` with `v3_board`/`REFUSED_V3`, remove the two v1-specific refusal tests, rename and re-target the CLI gate tests to `v3_board` (updating `test_adapter_check_of_a_directory_is_not_a_saved_screen` to `REFUSED_V3`), add `test_version_runs_outside_project` and `test_help_runs_outside_project` (with `pytest.raises(SystemExit)` and `recorder.calls == []`), retain the generic `--json up` refusal assertions in `test_v3_board_says_upgrade`, and update the module docstring.
- `tests/test_block_resolve.py`: preserve the blocked-merge `resolve --done` interruption-before-`integrate._resolved` and retry assertions from the deleted `tests/test_migrate.py::test_blocked_merge_worktree_follows_v2_settings` in `test_block_with_merge_creates_blocked_worktree_and_resolve_done`.
- `tests/test_config.py`: remove `read_v1` tests and `build_v1_board`/`read_v1`/`config` imports, simplify `test_a_configuration_of_another_version_names_the_board_version` and `test_check_registry_reads_the_board_version` to newer board/schema versions only (removing dead v1 branches), and update the docstring.
- `tests/test_destroy.py` and `tests/test_destroy_gate.py`: remove `test_destroy_on_a_version_1_board`, unused `Path` and `messages` imports, the `v1_config`/`v1_seat_lists` helpers and all version-1 clone/seat-list tests; update docstrings and section heading.
- `tests/test_dispatcher_crash.py`: rename `test_schema_1_configuration_stops_the_dispatcher_with_fatal_exit` to `test_newer_schema_configuration_stops_the_dispatcher_with_fatal_exit` with `schema=3`, and narrow `test_board_of_another_version_stops_the_dispatcher_with_a1` to `board-version: "3"`.
- `tests/test_doctor.py`: delete `test_doctor_in_a_version_1_clone_points_to_migrate`, and switch `test_doctor_no_fix_offline_and_another_board_version_write_nothing` to `board-version: 3` asserting `messages.DOCTOR_UPGRADE` (updating its docstring).
- `tests/test_fixtures.py`: delete `test_v1_board_fixture` and `test_v1_board_fixture_without_seat_refs_or_held_cards`, replace `{"schema": None}` and `{"schema": 1}` with `{"schema": 3}` in `test_config_round_trip_and_refusals`, keep fake-agent tests intact, and update the docstring.
- `tests/test_init.py`: rename `test_init_refuses_v1_and_newer_boards` to `test_init_refuses_newer_board`, drop unused `tmp_path`, keep only the `board-version: "3"` case, and update its docstring.
- `tests/test_status.py`: delete `test_status_on_a_version_1_board_names_migrate`, remove `build_v1_board` import, rename `test_adapter_check_file_runs_offline_on_v1_board` to `test_adapter_check_file_runs_offline` using the v2 `project` fixture (dropping unused `git_repo`/`monkeypatch` parameters), and update module and test docstrings.
- `tests/test_stop_start.py`: delete the empty version-1 section heading, `test_stop_on_v1_board_stops_seats` and `test_stop_graceful_on_v1_board_refuses_other_code`, drop unused `import os`, and update the docstring.

## 3. Update the acceptance index, specs, manual and knowledge base

- `tests/test_acceptance_index.py`: add `RETIRED_CHECKS = {("workflowops", 3)}`, update `test_acceptance_index_names_test_functions_or_a_live_check` to validate retired entries distinctly from `LIVE_CHECKS`, and update `ACCEPTANCE["workflowops"]` entries `3`, `9`, `20` and `25` per T§3.
- `aispecs/workflowops_spec_functional.md`: mark §10 item `3.` as retired (linking to `v1-board-tests_spec_functional.md` §3, keeping numbering 1–25), update item `9.` to newer board version, and drop the `migrate` clause from item `25.`.
- `aispecs/too-many-lists_spec_technical.md`: remove or mark retired the `migrate` (`tests/test_migrate.py`) bullet in §6.
- `docs/developer-manual.md`: remove the `Migration and list placement` item from §3.5.
- `aiknowledge/testing.md`: remove the v1 board fixture bullet and update the `test_board_version.py` bullet (T§4).
- Drop `(not implemented)` from the titles of `aispecs/v1-board-tests_spec_functional.md` and `aispecs/v1-board-tests_spec_technical.md`.

## 4. Verify

Run the focused test modules and acceptance-index test first, run the two `rg` sweeps of T§5 over `tests/` to confirm no v1 board symbols or assertions remain, run `.venv/bin/mypy` and `python3 -I kankan.tune/check-version.py <integration branch>`, and run the full test suite as required by `workflow.tests` (using the worktree's own `.venv` and `kankan suite submit` if `workflow.suite_warden` is true).

## Affected files

- tests/test_migrate.py
- tests/fixtures/v1_board.py
- tests/fixtures/v1_board.json
- tests/fixtures/v1_pre_push
- tests/test_board_version.py
- tests/test_config.py
- tests/test_destroy.py
- tests/test_destroy_gate.py
- tests/test_dispatcher_crash.py
- tests/test_doctor.py
- tests/test_fixtures.py
- tests/test_init.py
- tests/test_status.py
- tests/test_stop_start.py
- tests/test_acceptance_index.py
- tests/test_block_resolve.py
- aispecs/workflowops_spec_functional.md
- aispecs/workflowops_spec_technical.md
- aispecs/too-many-lists_spec_functional.md
- aispecs/too-many-lists_spec_technical.md
- aispecs/up-short-syntax_spec_technical.md
- aispecs/status-settings_spec_functional.md
- aispecs/status-settings_spec_technical.md
- aispecs/version-bump_spec_functional.md
- aispecs/version-bump_spec_technical.md
- aispecs/doctor-version_spec_technical.md
- docs/developer-manual.md
- aiknowledge/live-tests.md
- aiknowledge/testing.md
- aispecs/v1-board-tests_spec_functional.md
- aispecs/v1-board-tests_spec_technical.md
