# Skip affected files check — implementation plan

Implements the [functional specification](../aispecs/skip-affected-files_spec_functional.md) and [technical specification](../aispecs/skip-affected-files_spec_technical.md).

1. Register the fixed option in `kankan/checklists.py`. Add its generated default entry to `kankan.tune/config.properties` and document its behavior, existing-card use and configuration key in `docs/user-manual.md`. Update the fixed-item and setting-table expectations in `tests/test_checklists.py` and `tests/test_tune_settings.py`. Cover the configured `yes` fallback for cards with a missing item or checklist, and an explicit untick overriding it. In `tests/test_normalize.py`, verify the item's initial state and preservation of a previously selected value through normalization.
2. Pass the live option from `kankan/workflow.py` to `kankan/overlap.py` and use it for the waiter side of the check. In `tests/test_overlap.py`, cover a started opted-in card that can proceed despite an earlier overlapping claim and still blocks a later overlapping card. Use different paths for the two overlaps so the earliest claim cannot satisfy both.
3. Update the copy in `kankan/messages.py` and the existing B3, C1 and C8 contract in `aispecs/kanban_requirements.md`. In `tests/test_dispatcher_crash.py`, start with an overlapping card missing the item and verify it waits under the standard default. Add and tick the item on the fake board, then verify the next refreshed cycle claims it and clears the saved overlap reason and report while its blocker is still active. Check that the overlap comment explains how to add and tick the item and still posts once per waiter and blocker. Verify that a configured `yes` allows dispatch with the item absent, that an untick before the live assignment check prevents the claim, and that a card with an unresolved dependency reports the dependency while ticked and the overlap after an untick and resolution of the dependency. In `tests/test_launcher_activation.py`, untick between reservation and activation, then verify the launcher releases the reservation with an overlap reason.
4. Run the focused tests for the changed files, then `.venv/bin/mypy` and the full suite with `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal`. Set up the worktree's own environment as described in the [developer manual §1](../docs/developer-manual.md#1-setup-and-tests). Update `kankan/VERSION` in the same commit as the runtime change and remove the implementation status marker from both specifications when the feature is implemented.

## Affected files

- `aispecs/kanban_requirements.md`
- `aispecs/skip-affected-files_spec_functional.md`
- `aispecs/skip-affected-files_spec_technical.md`
- `docs/user-manual.md`
- `kankan.tune/config.properties`
- `kankan/VERSION`
- `kankan/checklists.py`
- `kankan/messages.py`
- `kankan/overlap.py`
- `kankan/workflow.py`
- `tests/test_checklists.py`
- `tests/test_dispatcher_crash.py`
- `tests/test_launcher_activation.py`
- `tests/test_normalize.py`
- `tests/test_overlap.py`
- `tests/test_tune_settings.py`
