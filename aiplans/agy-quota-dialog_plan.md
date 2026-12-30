# Antigravity quota dialog — implementation plan

Follow the [technical specification](../aispecs/agy-quota-dialog_spec_technical.md) and the [Inspector card](https://trello.com/c/7hfdDSA7).

Plan checked against integration commit `30b462b`. The shipped adapter and the held-card test helpers still match the specification.

## 1. Reproduce the incident and fix the adapter

Save the sanitized Inspector capture in `tests/fixtures/screens/limit__agy_quota_dialog.txt`. Record the current `unknown` result using the fixture and the deterministic inputs in [agy-quota-dialog T§3](../aispecs/agy-quota-dialog_spec_technical.md#3-regression-coverage). In `tests/test_adapters_v2.py`, add the expected limit result and the warning-only, stale-warning and prose cases before changing the defaults. Exercise both clock rollover and a dated reset. The classifier joins later rows with spaces when extracting the reset, so the menu pattern must accept that separator after a complete time. Apply the three `agy` pattern changes in `kankan/adapters_default.json` and rerun the adapter test file, including the other harnesses' limits and the existing Antigravity screen cases.

## 2. Verify the launcher behavior

Add the fixture-driven test in `tests/test_limit_reassign.py` using the existing held-card and fake-tmux helpers. Allow the held-card helper to use the launcher's agent type for the Antigravity assignment and use the fake `agy` catalog setup from `tests/test_agy_board.py` if needed. Keep the menu visible past the screen timeout and compare the fake tmux input history from before it appeared. Run the new case and the existing limit and reassignment tests in `tests/test_limits.py` and `tests/test_limit_reassign.py`.

## 3. Record the evidence and verify the branch

Replace the open-menu observation gap in `docs/adapter-notes.md` with the observed warning, heading, selected upgrade option and reset row, with the fixture as the reference. Keep the paid-plan usage JSON observation gap and record that the screen after Esc still needs a capture. Link the implemented amendment from [agy-harness T§1–2](../aispecs/agy-harness_spec_technical.md#1-evidence) in place of its outdated screen note, and remove the implementation marker from the amendment.

Increment `kankan/VERSION`. Use a partner for focused test runs when available and finish team review before submitting the full suite. Set up the worktree's own `.venv` and run `.venv/bin/mypy` as described in [developer manual §1](../docs/developer-manual.md#1-setup-and-tests). Run the full suite through `kankan suite submit --json` and `kankan suite wait --json` when the implementation task has `workflow.suite_warden` enabled. Otherwise use `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal`. At the next naturally occurring quota limit, run `kankan adapter check <instance>` once while the menu is open and again after the operator closes it with Esc. Record what the closed screen actually displays when that check is available.

## Affected files

- `aispecs/agy-harness_spec_technical.md`
- `aispecs/agy-quota-dialog_spec_technical.md`
- `docs/adapter-notes.md`
- `kankan/VERSION`
- `kankan/adapters_default.json`
- `tests/fixtures/screens/limit__agy_quota_dialog.txt`
- `tests/test_adapters_v2.py`
- `tests/test_limit_reassign.py`
