# Implement short syntax for `kankan up`

Use the [approved functional specification](../aispecs/up-short-syntax_spec_functional.md) and [technical specification](../aispecs/up-short-syntax_spec_technical.md). Begin from the phase-based implementation supplied by the card's integration branch.

Checked against `kankan-agents` at `d2b2ed5` (merged into the card branch): `agents_up.parse_wanted`, `validate`, `merged` and `up_command` are as the technical specification expects, and `up` now reports progress through `say` (`messages.UP_PROGRESS_*`); the changes below keep those calls and their order.

## 1. Parse and validate the shared list

Edit `kankan/agents_up.py` and `kankan/messages.py`. Collect shared and explicit lists, apply a common entry parser, expand inherited destinations after collection, and validate both the shared input and the resulting lists. Keep the existing phase aliases and explicit Team Review clear. In `tests/test_up.py`, use types from the test adapter catalog to cover mixed separators, override placement, duplicate harnesses and aliases, malformed entries, an empty phase assignment, a Normalization assignment, Team Review with a maximum, invalid shared input when fully overridden, and missing first-run phases. Update the bare phase-word test to expect an invalid-type diagnostic naming the word, and update the existing no-maximum test to expect 5. Check that invalid input leaves saved configuration and card selections alone and records no startup call.

## 2. Exercise saved configuration and setting cards

In `kankan/agents_up.py`, use the expanded inputs in the existing save and seeding flow and update `up_command` to preserve old maxima when replayed. In `tests/test_up.py`, cover a fresh project with just a shared list, a fresh project with an Integration override, and a configured project whose lists and teammate selections are replaced or cleared. Assert per-phase entry order, default and explicit maxima, card ticks, and the report's saved configuration. Cover partial phase updates, argumentless reuse, and round-tripping old maxima of 1, including a saved entry without a maximum. Retain the existing concurrent-save coverage.

## 3. Update command help and finish verification

Update `kankan/cli.py` and `kankan/messages.py` to show the short form, phase overrides, the default maximum and Team Review clearing. Add help and JSON coverage in `tests/test_cli_entry.py`. Use the existing `tests/test_board_version.py` cases to verify old seat-form hints. Set explicit maxima of 1 in the live test setup in `tests/live/agents_e2e.py` to preserve its capacity. Update the starting-agents section, migration example reference and command table in `docs/user-manual.md`. Explain that newly supplied entries without a maximum now save 5 and that an argumentless start reuses saved values. Remove the implementation markers from both feature specifications when the change works. Increment `kankan/VERSION` in the implementation commit.

Run `.venv/bin/mypy` and the focused pytest files `tests/test_up.py`, `tests/test_cli_entry.py`, `tests/test_phase_settings.py`, `tests/test_stop_start.py`, `tests/test_autostart.py` and `tests/test_board_version.py` under the card's focused-test workflow. Check the final diff and commit on the card branch.

## Affected files

- `kankan/agents_up.py`
- `kankan/cli.py`
- `kankan/messages.py`
- `kankan/settings_setup.py`
- `kankan/VERSION`
- `tests/test_up.py`
- `tests/test_cli_entry.py`
- `tests/live/agents_e2e.py`
- `tests/journeys.py`
- `docs/user-manual.md`
- `aiknowledge/testing.md`
- `aispecs/up-short-syntax_spec_functional.md`
- `aispecs/up-short-syntax_spec_technical.md`
