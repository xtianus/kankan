# Harness usage and precedence — implementation plan

Implements [harness-usage F](../aispecs/harness-usage_spec_functional.md) and [T](../aispecs/harness-usage_spec_technical.md). Checked against `kankan-agents` at `e0ebe09` (version 0.2.153).

Before step 1, create the worktree's own `.venv` when it is missing ([developer manual §1](../docs/developer-manual.md#1-setup-and-tests)). In each step, write the tests first and end with them passing. The existing tests must pass unchanged at the end of every step: only the acceptance index and the tests named below are edited.

## 1. The adapter key and the dates (T§2, T§3 "Values")

- `kankan/adapters.py`: `Adapter.usage`, `USAGE_PROTOCOLS`, its validation in `load_adapter`; the shared pattern of Devin's usage rows, used by `_devin_usage_reset`; the year in `parse_resume`.
- `kankan/adapters_default.json`: `usage` for `claude`, `codex` and `devin`.
- Tests: `tests/test_adapters_v2.py`.

## 2. Reading the usage (T§3)

- `kankan/tmux.py`: the optional `config` of `Tmux`, passed as `-f`.
- `kankan/usage.py`: `UsageError`, the window type, the three parsers (pure functions on text), `_converse`, the Devin screen, `read`.
- `tests/fixtures/usage/`: `claude.json`, `codex.jsonl`, `devin_ready.txt`, `devin_usage.txt`. Remove e-mail addresses, organization names, account and installation IDs and the "What's contributing" report before saving them.
- Tests: `tests/test_usage.py`, parsers and protocols.
- Then run `usage.read` once for each installed harness and compare it with the harness's own screen (F§6 tests 1 and 8). Correct the parsers here, before anything depends on them.

## 3. Cache and scheduling (T§4)

- `kankan/usage.py`: the cache, `refresh`, `refresh_due`, the requested readings and whether they have ended, `Allowance`, `allowance`, `UsageView`, `view`.
- Tests: `tests/test_usage.py`, with a fake reader and the virtual clock.

## 4. The choice (T§5, T§6)

- `kankan/workflow.py`: `Context.usage`.
- `kankan/dispatcher.py`: the types with room moved out of `choose_type` into a function shared with `stale_for`; `READING_USAGE`; the "used up" filter and reason; `prefer`; the docstrings of the module and of `choose_type`.
- `kankan/messages.py`: the reasons.
- Tests: `tests/test_choose_type.py`.

## 5. The cycle (T§4 "Background", T§6 "Waking up", T§7)

- `kankan/dispatcher.py`: `context`, `_settings`, `dispatch` (collect and request), the early end of the wait in `main`, `usage` in the `assigned` event.
- `kankan/agents_up.py`: `wait_started` and its deadline; `kankan/messages.py`: `UP_READING_USAGE`.
- Tests: `tests/test_dispatcher_cycle.py`, `tests/test_up.py`.

## 6. `kankan status` (T§8)

- `kankan/diag.py`, `kankan/messages.py`.
- Tests: `tests/test_status.py`.

## 7. Documentation and version

- `docs/user-manual.md`: §4.1, how a type is chosen among those that can take a card; §5.6, a used-up harness takes no new card before any agent stalls; §7, the `Usage:` lines and the two new waiting reasons.
- `docs/adapter-notes.md`: the observations of T§1.
- Current specifications, each with a link to this feature: `aispecs/workflowagents_spec_functional.md` §5.4 and §6, `aispecs/workflowagents_spec_technical.md` §2.2, §5.8 (the year), §6.2, §6.3 and §7.1, `aispecs/workflowops_spec_functional.md` §9.1, `aispecs/workflowops_spec_technical.md` §9.1. Drop "(not implemented)" from the two titles of the feature.
- `aiknowledge/architecture.md` (the module, the cache, the sources), `aiknowledge/workflow.md` (the choice), `aiknowledge/index.md` only if a file is added.
- `tests/test_acceptance_index.py`: `harness-usage` in `ACCEPTANCE` and `SECTIONS`, one entry for each of the 8 tests of F§6; tests 1 and 8 name the parser and protocol tests and the check by hand of step 2.
- Increment `kankan/VERSION` in each commit that changes the program.

## 8. Final checks

- `.venv/bin/mypy` exits 0.
- The full suite: `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal`.
- After installation on the board, `kankan status` shows the three `Usage:` lines, and the log has `usage_read` events and no repeated `usage_failed`.

## Affected files

- `aiplans/harness-usage_plan.md`
- `aispecs/harness-usage_spec_functional.md`
- `aispecs/harness-usage_spec_technical.md`
- `aispecs/workflowagents_spec_functional.md`
- `aispecs/workflowagents_spec_technical.md`
- `aispecs/workflowops_spec_functional.md`
- `aispecs/workflowops_spec_technical.md`
- `aiknowledge/architecture.md`
- `aiknowledge/workflow.md`
- `docs/adapter-notes.md`
- `docs/user-manual.md`
- `kankan/VERSION`
- `kankan/adapters.py`
- `kankan/adapters_default.json`
- `kankan/agents_up.py`
- `kankan/diag.py`
- `kankan/dispatcher.py`
- `kankan/messages.py`
- `kankan/tmux.py`
- `kankan/usage.py`
- `kankan/workflow.py`
- `tests/fixtures/usage/*`
- `tests/test_acceptance_index.py`
- `tests/test_adapters_v2.py`
- `tests/test_choose_type.py`
- `tests/test_dispatcher_cycle.py`
- `tests/test_status.py`
- `tests/test_up.py`
- `tests/test_usage.py`
