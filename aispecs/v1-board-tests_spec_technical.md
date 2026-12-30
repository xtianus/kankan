# Removing version-1 board tests — technical specification

Implements the [functional specification](v1-board-tests_spec_functional.md). Updates test coverage linked to [operations T§3](workflowops_spec_technical.md#3-board-version-and-kankan-migrate), [operations F§10](workflowops_spec_functional.md#10-acceptance-tests) (tests 3, 9, 20 and 25) and [too-many-lists T§6](too-many-lists_spec_technical.md#6-test-strategy). No runtime module under `kankan/` or packaging file (`pyproject.toml`, `kankan/VERSION`) is modified.

## 1. Files deleted

Delete the dedicated version-1 migration test module and all version-1 board fixtures:

- `tests/test_migrate.py`: entire module (all 24 tests exercise `kankan migrate` or `build_v1_board`, including `test_v3_board_upgrade_message`, which is superseded by `tests/test_board_version.py::test_v3_board_says_upgrade`).
- `tests/fixtures/v1_board.py`: `LegacyConfig`, `V1Board`, `build_v1_board`, `hold` and `put_card_ref`.
- `tests/fixtures/v1_board.json`: frozen schema-1 board snapshot loaded only by `build_v1_board`.
- `tests/fixtures/v1_pre_push`: version-1 pre-push hook fixture used only by `tests/test_destroy.py::test_destroy_on_a_version_1_board`.

## 2. Test modules trimmed or re-targeted

Each remaining test file that used `build_v1_board`, `schema=1` / missing `schema` configurations, or `board-version` values below 2 is updated as follows:

- `tests/test_board_version.py`: remove `build_v1_board`, `REFUSED_V1`, `v1_board`, `test_v1_board_refuses_up_with_migrate_step` and `test_schema_2_configuration_on_a_version_1_board_refuses_the_same_way`. Add a `v3_board` fixture that takes `v2_project` and `fake_trello` and sets `board-version: "3"` via `set_registry`. Re-target the CLI gate tests to `v3_board` and `REFUSED_V3`:
  - `test_exempt_commands_run_on_v1_board` → `test_exempt_commands_run_on_newer_board`
  - `test_everything_else_is_refused_on_v1_board` → `test_everything_else_is_refused_on_newer_board`
  - `test_version_runs_on_v1_board` → `test_version_runs_on_newer_board`
  - `test_init_is_not_checked_by_the_frame`, `test_adapter_check_of_a_directory_is_not_a_saved_screen` (updating its `REFUSED_V1` assertion to `REFUSED_V3`), `test_help_describes_the_installed_version` and `test_removed_commands_answer_before_the_version_refusal` keep their names and take `v3_board`.
  - Retain the generic `--json` refusal assertions in `test_v3_board_says_upgrade`: alongside the text `up` refusal, it checks that `--json up` exits `40` with progress on stderr and the complete error envelope on stdout (`ok` false, `status` `config_error`, message `REFUSED_V3`, `data.board_version` `3`).
  - Add `test_version_runs_outside_project(tmp_path, recorder, monkeypatch, capsys)` and `test_help_runs_outside_project(tmp_path, recorder, monkeypatch, capsys)` that mock `Project.open` to fail, change into `tmp_path`, wrap `v2_cli.main(["--version"])` and `v2_cli.main(["--help"])` in `pytest.raises(SystemExit)`, and assert exit code `0`, the expected output (`f"kankan {__version__}\n"` and `f"kankan {__version__}, the phase workflow."`) and `recorder.calls == []`.
  - Update the module docstring to drop retired test 3 (cite tests 4 and 9) and replace the version-1 board reference with a newer board version.
- `tests/test_block_resolve.py`: `test_block_with_merge_creates_blocked_worktree_and_resolve_done` preserves the blocked-merge `resolve --done` interruption-before-`integrate._resolved` and retry assertions that lived in the deleted `tests/test_migrate.py::test_blocked_merge_worktree_follows_v2_settings` (after the interrupted command the temporary checkout is gone and the card is still in `Blocked`; the retry moves it to `Integration`).
- `tests/test_config.py`: remove `build_v1_board` and `read_v1` imports, drop unused `config` from `from kankan import auditlog, config, faults, messages`, and delete `test_read_v1_returns_the_raw_version_1_file`, `test_read_v1_keeps_keys_version_2_does_not_know` and `test_read_v1_refuses_other_files`. Simplify `test_a_configuration_of_another_version_names_the_board_version` to schema `3` (`upgrade kankan`, dropping `(schema or 1)`), and simplify `test_check_registry_reads_the_board_version` to `("3", 3)`, `(" 3 ", 3)` and `("12", 12)` asserting `"upgrade kankan"` (dropping the `version is not None` guard and the `expected < BOARD_VERSION` branch). Update the module docstring.
- `tests/test_destroy.py`: remove `build_v1_board` and unused `from pathlib import Path` imports, delete `test_destroy_on_a_version_1_board`, and update the module docstring and section heading.
- `tests/test_destroy_gate.py`: delete the `# --- a version-1 clone` and `# --- Version-1 seat lists and backlog` sections (`v1_config`, `v1_seat_lists`, `test_ctx_open_version_1`, `test_ctx_open_version_1_seat_role`, `test_ctx_open_version_1_bad_seats`, `test_ctx_open_version_1_invalid_fields`, `test_ctx_open_version_1_no_board`, `test_gate_version_1_seat`, `test_board_plan_version_1_closed_seat_list_not_archived_again`, `test_version_1_reopened_seat_list_stops`, `test_version_1_bad_backlog_is_local_only`). Drop unused `messages` from `from kankan import agents_up, destroy, instances, messages`, keep `import shlex` (used by v2 gate tests), and update the module docstring.
- `tests/test_dispatcher_crash.py`: rename `test_schema_1_configuration_stops_the_dispatcher_with_fatal_exit` to `test_newer_schema_configuration_stops_the_dispatcher_with_fatal_exit` and set `data["schema"] = 3`. Narrow `test_board_of_another_version_stops_the_dispatcher_with_a1` to `board-version: "3"` only (dropping `"1"` and `None`).
- `tests/test_doctor.py`: delete `test_doctor_in_a_version_1_clone_points_to_migrate`. In `test_doctor_no_fix_offline_and_another_board_version_write_nothing`, replace `desc.replace("board-version: 2\n", "")` with `desc.replace("board-version: 2\n", "board-version: 3\n")` and assert `version.status == doctor.MANUAL` and `version.action == messages.DOCTOR_UPGRADE` (matching `kankan/doctor.py`). Update that test's docstring.
- `tests/test_fixtures.py`: delete `test_v1_board_fixture` and `test_v1_board_fixture_without_seat_refs_or_held_cards`. In `test_config_round_trip_and_refusals`, replace `{"schema": None}` and `{"schema": 1}` in the `for change in (...)` loop with `{"schema": 3}` (simplifying `bad = {**raw, **change}`). Update the module docstring. Keep `test_fake_agent_picks_instance_scenario` and `test_fake_agent_reads_turn_from_kankan_task`.
- `tests/test_init.py`: rename `test_init_refuses_v1_and_newer_boards` to `test_init_refuses_newer_board`, drop the unused `tmp_path` parameter, remove the `None` (`board-version` absent) case and the version-1 `config.json` case while keeping the `board-version: "3"` (`"upgrade kankan"`) assertion and no-writes checks, and update its docstring.
- `tests/test_status.py`: remove `build_v1_board` import and delete `test_status_on_a_version_1_board_names_migrate`. Rename `test_adapter_check_file_runs_offline_on_v1_board` to `test_adapter_check_file_runs_offline`, switching its fixture from `build_v1_board` to the existing v2 `project` fixture (dropping unused `git_repo` and `monkeypatch` parameters, writing the override to `project.main_checkout / "kankan.tune" / "agents.json"`, asserting `fake_trello.requests` is unchanged, and updating its docstring). Update the module docstring to drop retired test 3. Keep `test_status_reports_a_board_of_another_version`.
- `tests/test_stop_start.py`: delete the `# --- a clone still of version 1` heading, `test_stop_on_v1_board_stops_seats` and `test_stop_graceful_on_v1_board_refuses_other_code`, drop unused `import os`, and update the module docstring.

Non-board compatibility tests explicitly retained (none involve a version-1 board or version-1 project configuration): `tests/test_doctor.py` older cache cleanup and v1 `agents.json` model list checks, `tests/test_skill_install.py` legacy skill directory links, `tests/test_fixtures.py` fake-agent `KANKAN_SEAT` fallback, `tests/test_destroy_final.py` and `tests/test_destroy_local.py` stray seat files/refs in a v2 clone, `tests/test_session_names.py` and `tests/test_instances.py::test_agent_env_refuses_a_version_1_seat_name` seat-name validation, and `tests/test_refstore.py`.

## 3. Acceptance index and specification cross-references

In `tests/test_acceptance_index.py`:

- Add `RETIRED_CHECKS = {("workflowops", 3)}` so [operations F§10](workflowops_spec_functional.md#10-acceptance-tests) keeps its numbering (`1..25`) without renumbering or consolidating.
- Update `test_acceptance_index_names_test_functions_or_a_live_check` to track `retired = set()` alongside `manual_review = set()`: when `not targets`, route `case in RETIRED_CHECKS` to `retired` instead of `LIVE_CHECKS`, and assert `retired == RETIRED_CHECKS`, `manual_review == LIVE_CHECKS.keys()` and `RETIRED_CHECKS.isdisjoint(LIVE_CHECKS)`.
- Update `ACCEPTANCE["workflowops"]`:
  - `3: ()`
  - `9: ("board_version:version_runs_outside_project", "board_version:version_runs_on_newer_board", "board_version:exempt_commands_need_no_project")`
  - `20`: replace `"status:adapter_check_file_runs_offline_on_v1_board"` with `"status:adapter_check_file_runs_offline"`
  - `25`: remove `"migrate:migrate_carries_a_v1_list_prefix_over"`

In the existing specification files (without consolidating):

- `aispecs/workflowops_spec_functional.md` §10: mark item `3.` as retired (linking to `v1-board-tests_spec_functional.md` §3, keeping number `3` so items 4–25 are not renumbered), update item `9.` to say outside any project and on a board of a newer version, and remove the `migrate` list-prefix clause from item `25.`.
- `aispecs/too-many-lists_spec_technical.md` §6: remove or mark retired the `migrate` (`tests/test_migrate.py`) bullet, leaving the `trello`, `init`, `doctor` and `destroy` fault-injection tests intact.

## 4. Documentation and knowledge base

- `docs/developer-manual.md`: remove the `- [ ] **Migration and list placement.** ...` checklist item in §3.5.
- `aiknowledge/testing.md`: remove the bullet describing `tests/fixtures/v1_board.py` and `tests/fixtures/v1_board.json`, and update the `tests/test_board_version.py` bullet so it describes offline, v2-bound and newer-board-version checks rather than migration.

## 5. Verification

1. Run `.venv/bin/python -m pytest -q tests/test_acceptance_index.py tests/test_board_version.py tests/test_config.py tests/test_destroy.py tests/test_destroy_gate.py tests/test_dispatcher_crash.py tests/test_doctor.py tests/test_fixtures.py tests/test_init.py tests/test_status.py tests/test_stop_start.py` to verify all modified test modules and the acceptance index pass.
2. Confirm with `rg` over `tests/` that no references to `v1_board`, `build_v1_board`, `v1_pre_push`, `v1_config`, `v1_seat_lists`, `hold_v1`, `REFUSED_V1`, `read_v1` or `test_migrate` remain, and run a second pass for `"schema": None`, `"schema": 1`, `schema=1`, `kankan migrate` and `version[- ]1` verifying that every remaining hit belongs to an intentionally retained non-board test.
3. Run `.venv/bin/mypy` and the full local test suite (`setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal -m 'not trello_live'`, or via `kankan suite submit` when `workflow.suite_warden` is true).
4. Confirm `python3 -I kankan.tune/check-version.py <integration branch>` passes without raising `kankan/VERSION`.
