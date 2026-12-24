# Version 0.3 — implementation plan

Implements the [functional specification](../aispecs/version-bump_spec_functional.md) and the [technical specification](../aispecs/version-bump_spec_technical.md). Checked against `kankan-agents` ad0f4cc, version 0.2.164. One commit.

1. **Tests first** ([T§3](../aispecs/version-bump_spec_technical.md#3-test-strategy)). See them fail on the old texts.
   - `tests/test_board_version.py`: beside the `--version` test, `--help` exits 0 and prints `kankan <__version__>, the phase workflow.`
   - `tests/test_stop_start.py`: `test_stop_on_v1_board_stops_seats` expects the complete new restart line in the output.
   - `tests/test_doctor.py`: `test_doctor_names_the_agents_file_of_a_version_1_models_list` expects the complete new remedy, with the file it names.
2. **Texts** ([T§2](../aispecs/version-bump_spec_technical.md#2-the-texts)). Change the three constants in `kankan/messages.py`, fill in the version in `build_parser` of `kankan/cli.py`, and change the first sentence of `_comment` in `kankan/adapters_default.json`.
3. **Number** ([T§1](../aispecs/version-bump_spec_technical.md#1-the-number)). Set `kankan/VERSION` to `0.3.0`, also when a synchronization brings a later `0.2.x`.
4. **Documents.** In the introduction of `aispecs/workflow_spec_functional.md`, "kankan v0.2" becomes "kankan v0.3". Remove "(not implemented)" from both specification titles.
5. **Check.** Run the three changed test files and `tests/test_packaging.py`, `.venv/bin/mypy`, then the full suite as in the [developer manual §1](../docs/developer-manual.md#1-setup-and-tests), or through `kankan suite submit` when `workflow.suite_warden` of the task is true. `.venv/bin/kankan --version` prints `kankan 0.3.0`: this tries the change, while a plain `kankan` is the installed copy that runs the agent and still prints the old version. Search `kankan/` for `0.2` once more: only comments, docstrings and unrelated numbers remain.

## Affected files

- `aispecs/version-bump_spec_functional.md`
- `aispecs/version-bump_spec_technical.md`
- `aispecs/workflow_spec_functional.md`
- `kankan/VERSION`
- `kankan/adapters_default.json`
- `kankan/cli.py`
- `kankan/messages.py`
- `tests/test_board_version.py`
- `tests/test_doctor.py`
- `tests/test_stop_start.py`
