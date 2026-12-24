# Global pause by harness — implementation plan

Implements [global-pause F](../aispecs/global-pause_spec_functional.md) and [T](../aispecs/global-pause_spec_technical.md). Checked against `kankan-agents` at `ad0f4cc` (version 0.2.164), which has card `u6XemDxr`, merged into the card branch.

**What the integrated `kankan/usage.py` gives.** `usage.allowance`, `usage.view`, `usage.refresh_due`, `Context.usage` and `_window` are as the technical specification expects. `resets` reads the cache like `status_entries` (`_load`, `_entry`, `cache_key`), and the window names come from the cache entry. The short window of Codex can have a name other than `5h`. The choice of a type is split into `_takers` (rules 1 to 3) and `choose_type`; `stale_for` and `roomy_types` share `_takers`, so the paused types are removed there and a paused harness is never read for a card.

Before step 1, create the worktree's own `.venv` when it is missing ([developer manual §1](../docs/developer-manual.md#1-setup-and-tests)). In each step, write the tests first and end with them passing.

## 1. The state and the item names (T§1, T§2)

- `kankan/globalcommands.py`: the state file, `paused`, parsing and building the item names, the rounding.
- `kankan/usage.py`: `resets`.
- Tests: `tests/test_globalcommands.py` (names, state), `tests/test_usage.py`.

## 2. The card (T§4)

- `kankan/boardconfig.py`: `GLOBAL_TITLE`, `RESERVED`. `kankan/messages.py`: the title, the description of F§2, the four reports (created, updated, missing, outdated).
- `kankan/settings_setup.py`: `ensure_global_card`; `kankan/init.py` and `kankan/doctor.py`: its calls; `doctor._state_files`.
- Tests: `tests/test_init.py`, `tests/test_doctor.py`, `tests/test_card_add.py`, `tests/test_phase_settings.py` (a duplicate gets `Error`, the title is no unknown setting).

## 3. The dispatcher step (T§3)

- `kankan/trello.py`: `rename_check_item`. `tests/fakes/fake_trello.py` already accepts `name`.
- `kankan/globalcommands.py`: `run`, one function for each of the steps 2 to 4 (pure, on the state, the items and the resets) and one that lists the writes of step 6 before any is sent.
- `kankan/dispatcher.py`: the step `global_commands` after `control_cards`.
- Tests: `tests/test_globalcommands.py`, all the cases of T§9; `tests/test_dispatcher_cycle.py` (the list of the steps).
- Every dispatcher cycle on a board without the card now creates it. Expect existing tests that count cards or writes of a cycle to change. Do not add a switch to the program for the tests.

## 4. The consumers (T§5)

- `kankan/workflow.py`: `Context.paused`. `kankan/dispatcher.py`: `context`, `_takers`, `_implementer_labels` and their docstrings. `kankan/inspector_dispatch.py`, `kankan/teamreview.py`, `kankan/partners.py`. `kankan/messages.py`: the reasons and the note.
- Tests: `tests/test_choose_type.py`, `tests/test_dispatcher_cycle.py`, `tests/test_inspector_dispatch.py`, `tests/test_teamreview.py`, `tests/test_partners.py`.

## 5. Background readings and `kankan status` (T§6, T§7)

- `kankan/usage.py`: `refresh_due`. `kankan/diag.py`, `kankan/messages.py`: the `Paused:` line and `paused`.
- Tests: `tests/test_usage.py`, `tests/test_status.py`.

## 6. Documentation and version

- `docs/user-manual.md`: §3.2, the card in the `kankan` list; §4.3, pausing a harness; §5.6, the pause next to the usage limits; §7, the `Paused:` line and the waiting reason.
- `aispecs/kanban_requirements.md`: C6, C8 and C9 (T§8), in the commit that changes the behaviour.
- Current specifications, each with a link to this feature: `aispecs/workflow_spec_functional.md` §4.1, §4.4 and §6.5; `aispecs/workflow_spec_technical.md` §3.1 (the state file), §4.4 and §8.1; `aispecs/workflowagents_spec_functional.md` §6; `aispecs/workflowagents_spec_technical.md` §6.2 and §6.3; `aispecs/workflowskills_spec_functional.md` §4 and `aispecs/workflowskills_spec_technical.md` §9.1; `aispecs/strong-weak_spec_functional.md` §2 and `aispecs/strong-weak_spec_technical.md` §5; `aispecs/inspector_spec_functional.md` §1 and `aispecs/inspector_spec_technical.md` (the eligible types); `aispecs/harness-usage_spec_functional.md` §3 and `aispecs/harness-usage_spec_technical.md` §4 (every known harness is read); `aispecs/workflowops_spec_functional.md` §2.1, §4 and §9.1, and the same sections of `aispecs/workflowops_spec_technical.md`. Drop "(not implemented)" from the two titles of the feature.
- `aiknowledge/globalcommands.md` (new) with its line in `aiknowledge/index.md`; `aiknowledge/workflow.md` (the paused types in the choice).
- `tests/test_acceptance_index.py`: `global-pause` in `ACCEPTANCE` and `SECTIONS`, one entry for each of the 10 tests of F§6.
- `tests/live/test_trello_live.py`: `rename_check_item`.
- Increment `kankan/VERSION` in each commit that changes the program.

## 7. Final checks

- `.venv/bin/mypy` exits 0.
- The full suite, through the suite warden (`kankan suite submit`).
- The reading of an unused Codex window (T§9, "By hand").

## Affected files

- `aiplans/global-pause_plan.md`
- `aispecs/fast-poll_spec_functional.md`
- `aispecs/global-pause_spec_functional.md`
- `aispecs/global-pause_spec_technical.md`
- `aispecs/harness-usage_spec_functional.md`
- `aispecs/harness-usage_spec_technical.md`
- `aispecs/inspector_spec_functional.md`
- `aispecs/inspector_spec_technical.md`
- `aispecs/kanban_requirements.md`
- `aispecs/strong-weak_spec_functional.md`
- `aispecs/strong-weak_spec_technical.md`
- `aispecs/workflow_spec_functional.md`
- `aispecs/workflow_spec_technical.md`
- `aispecs/workflowagents_spec_functional.md`
- `aispecs/workflowagents_spec_technical.md`
- `aispecs/workflowops_spec_functional.md`
- `aispecs/workflowops_spec_technical.md`
- `aispecs/workflowskills_spec_functional.md`
- `aispecs/workflowskills_spec_technical.md`
- `aiknowledge/cardinstructions.md`
- `aiknowledge/globalcommands.md`
- `aiknowledge/index.md`
- `aiknowledge/workflow.md`
- `docs/user-manual.md`
- `kankan/VERSION`
- `kankan/boardconfig.py`
- `kankan/diag.py`
- `kankan/dispatcher.py`
- `kankan/doctor.py`
- `kankan/globalcommands.py`
- `kankan/init.py`
- `kankan/inspector_dispatch.py`
- `kankan/messages.py`
- `kankan/partners.py`
- `kankan/settings_setup.py`
- `kankan/teamreview.py`
- `kankan/trello.py`
- `kankan/usage.py`
- `kankan/workflow.py`
- `tests/live/test_trello_live.py`
- `tests/test_acceptance_index.py`
- `tests/test_card_add.py`
- `tests/test_choose_type.py`
- `tests/test_destroy.py`
- `tests/test_destroy_run.py`
- `tests/test_dispatcher_cycle.py`
- `tests/test_doctor.py`
- `tests/test_globalcommands.py`
- `tests/test_init.py`
- `tests/test_inspector_dispatch.py`
- `tests/test_partners.py`
- `tests/test_phase_settings.py`
- `tests/test_status.py`
- `tests/test_suite_verify.py`
- `tests/test_teamreview.py`
- `tests/test_usage.py`
