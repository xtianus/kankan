# Phase lines of `kankan status` — implementation plan

Card `VTtlKApP`. Specification: [functional](../aispecs/status-format_spec_functional.md), [technical](../aispecs/status-format_spec_technical.md).

## Step 1. Tests first

In `tests/test_status.py`, add the tests of [technical §4](../aispecs/status-format_spec_technical.md#4-test-strategy) (functional tests 1–6). Save the configuration and apply the seeds the way `up` does in `tests/test_phase_settings.py`. Set the review value in force through `board-settings.json`, as `test_setting_tree_status_shows_a_choice_in_progress` does. Check that the new tests fail before step 2.

## Step 2. Data and messages

- `kankan/diag.py` `status`: add `"effort"` to each type dict and the top-level `"max_default"` from `agents_up.DEFAULT_MAX`, imported inside the function (technical §1).
- `kankan/messages.py`: `STATUS_MAX_DEFAULT`, `STATUS_PHASE` as `"{phase}={entries} {descriptions}"`, `STATUS_PHASE_EMPTY` and `STATUS_TYPE` as `"({display} {effort}, max {max})"` (technical §2).

## Step 3. Text

- `kankan/diag.py`: add `_phase_line` and use it in `status_text`, then print the default-maximum line after the dispatcher line (technical §2).
- Run `tests/test_status.py` serially until it passes, then `.venv/bin/mypy` (it must exit 0).

## Step 4. Documentation and version

- `docs/user-manual.md`: in the troubleshooting item about `kankan status --verbose`, say that each phase line starts with the assignment `kankan up` accepts, so it can be copied to restart a phase as it runs.
- Drop "(not implemented)" from the titles of both `aispecs/status-format_spec_*.md` files.
- Increment `kankan/VERSION` (0.2.69 on `kankan-agents` → 0.2.70).

## Step 5. Full suite

Run `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal` and fix any test that asserted the old `<phase>: <type> (<display>, max <n>)` header.

## Affected files

- kankan/diag.py
- kankan/messages.py
- kankan/VERSION
- tests/test_status.py
- docs/user-manual.md
- aispecs/status-format_spec_functional.md
- aispecs/status-format_spec_technical.md
