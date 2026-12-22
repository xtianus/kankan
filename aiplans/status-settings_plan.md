# Display team review and partner settings

1. In [tests/test_status.py](../tests/test_status.py), extend configure to save both optional lists and pass parsed choices to apply_seeds. Extend the seeded cases with [status-settings F§3](../aispecs/status-settings_spec_functional.md#3-acceptance). Cover default and verbose placement, CLI JSON, applied overrides, explicit deselections, absent adapters and stale types. Add the independent replay cases to [tests/test_up.py](../tests/test_up.py) following [status-settings T§3](../aispecs/status-settings_spec_technical.md#3-verification). Check that the new cases fail against the current report.
2. In [kankan/diag.py](../kankan/diag.py), implement [status-settings T§1](../aispecs/status-settings_spec_technical.md#1-status-data) and run the JSON cases. Add the templates to [kankan/messages.py](../kankan/messages.py) and render the lines according to [status-settings T§2](../aispecs/status-settings_spec_technical.md#2-rendering). Run the status and up test files including the parser round trip, existing phase tests and migration case.
3. Document copying, clearing, unavailable settings and cost acceptance in [the user manual](../docs/user-manual.md). Explain that a retained choice for an absent harness may require reinstalling the harness and deselecting it. Remove the pending marks from both specifications and increment [VERSION](../kankan/VERSION) with the program change. Follow [developer manual §1](../docs/developer-manual.md#1-setup-and-tests) for this worktree’s environment from the first test onwards. Finish with `.venv/bin/mypy` and the full parallel suite under the card’s test policy.

## Affected files

- kankan/diag.py
- kankan/messages.py
- kankan/VERSION
- tests/test_status.py
- tests/test_up.py
- docs/user-manual.md
- aispecs/status-settings_spec_functional.md
- aispecs/status-settings_spec_technical.md
