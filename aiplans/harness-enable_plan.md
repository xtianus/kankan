# Enabling a harness from the setting cards — implementation plan

Implements [harness-enable F](../aispecs/harness-enable_spec_functional.md) and [T](../aispecs/harness-enable_spec_technical.md). Checked against `kankan-agents` at `bcb5e31` (version 0.2.147), merged into the card branch. The changes integrated since the analysis need no new step: the deletion of obsolete labels by `kankan doctor` depends on the known harnesses and on the labels cards carry, not on which harnesses serve a phase, so a disabled harness keeps its labels in use. Its check stays last in `doctor.online_checks`. Read the test policy of the card again before starting: the branch then contains code changes.

Before step 1, create the worktree's own `.venv` when it is missing ([developer manual §1](../docs/developer-manual.md#1-setup-and-tests)). Steps 1 to 4 change one contract (the layout of a checklist), so the board tests are green again only after step 4. Each step names the tests that must pass at its end.

## 1. The switch in the choice tree (T§2)

- `kankan/settingtree.py`: `switch`, `layout_of`, `choice_items`; `read` with `in_use` and the kind `disabled`; `edits` creating a missing item with its layout's tick; the module docstring.
- Tests, written first, in `tests/test_settingtree.py`: the pure cases of T§12. Adapt the expected layouts of the existing tests, which now start with the switch.

## 2. State, specification and judgement (T§3, T§4, T§5, T§7)

- `kankan/boardconfig.py`: `CardSpec.absent` and `leaving` in place of `retiring`; `SettingsState.switched` (validated by `from_dict`) in place of `retiring`; `in_force`; `_validate` with the values in force; `display` and `applied_text` by card key; `SETTINGS_PHASE_EMPTY`; `card_invalid`, used by the three places named in T§8; `missing` cleared where `probes` is when a card leaves the list.
- `kankan/boardsettings.py`: `DEFAULT_MAX`, `specs`, `serving`, `_effective`, `phase_types`.
- `kankan/messages.py`: the new texts, each worded as in F§3, F§4 and F§7.
- Tests in `tests/test_phase_settings.py` and `tests/test_setting_confirmation.py`: the rows of T§4 and the texts, from hand-made cards that contain the switch; a stored `None` is not replaced by the seed; a stale value of a `leaving` harness is ignored.

## 3. Writing the checklists (T§6, T§7)

- `kankan/boardsettings.py`: `tree_layout`, `_tree_plan`, `tree_step` with the conversion of a phase, `_remember_complete`. Delete `remove_retired_checklists` and `_held_by`.
- `kankan/settings_setup.py`: `_construct`, `_build`, `_tick`, `_sync_checklist`, `missing_titles`, `_help`, `instructions_text`, the module docstring.
- `kankan/dispatcher.py`: `_settings` without the removal of retired checklists. `kankan/trello.py`: delete `delete_checklist`.
- Tests:
  - `tests/test_settingtree_board.py`, `tests/test_phase_settings.py`: seeds, unticking and ticking a switch, a deleted switch, `up` with and without a list, the conversion of T§7 with an interruption before its save. Replace `test_removed_harness_checklist_deleted_after_held_cards_finish` with a test that the checklist stays, disabled, while the holder keeps its card.
  - `tests/test_devin_settings.py`: an enabled Devin before and after its first catalog, a withdrawn type without a seed, an absent Devin.
  - `tests/test_trello_v02.py`, `tests/test_boardreader_actions.py`, `tests/live/test_trello_live.py`: drop the tests of `delete_checklist`. Where a test only needs a checklist to disappear, send the request directly.
  - `tests/test_migrate.py`: the first `up` after a migration converts the flat checklists and adds the switches.

## 4. Dispatch and the other consumers (T§5)

- `kankan/dispatcher.py`: `context` (`harnesses`, `offered`, `unserved`), `maxima`, `NO_TYPE` in `_allowed`, `_obsolete`. `kankan/workflow.py`: `Context.unserved`.
- `kankan/normalize.py` `offered_items`; `kankan/checklists.py` `only_use_items` without the fixed shortcuts; `kankan/cardsections_feedback.py` `targets`.
- Tests: `tests/test_choose_type.py`, `tests/test_dispatcher_cycle.py`, `tests/test_normalize.py`, `tests/test_checklists.py`, `tests/test_cardsections.py`. Check that `tests/test_launcher_activation.py`, `tests/test_eligibility.py` and `tests/test_start_fallback.py`, which add `only use codex` items themselves, still pass.

- Before closing the step, search the package for `configured(`, `spec.harnesses` and `agents.phases`: every use left must be in the last row of the table of T§5.

## 5. A program that is not installed (T§8)

- `kankan/boardsettings.py`: `record_installed` and the code it shares with `_record_costs`; `kankan/dispatcher.py`: its call in `_settings`.
- Tests in `tests/test_phase_settings.py` with `KANKAN_SKIP_PREFLIGHT` unset: `Error` and comment once; removed when the program appears, when the harness is disabled and when another usable type is applied; kept after an unrelated change of the card; a judgement by another process keeps it; an absent Devin.

## 6. `status`, `up`, `doctor` and autostart (T§5, T§9)

- `kankan/boardsettings.py` `effective_lines`; `kankan/diag.py` `status` and `status_text`; `kankan/agents_up.py` (`DEFAULT_MAX` imported, report and `up_text`, `unit_search_path`); `kankan/doctor.py` `configured_harnesses`.
- Tests: `tests/test_status.py` (including that the phase line can be given back to `up`), `tests/test_up.py`, `tests/test_doctor.py`, `tests/test_autostart.py`, `tests/test_stop_start.py` (`kankan start` keeps the switches).

## 7. User manual (F§5.1)

- `docs/user-manual.md` §4.1: replace "removing a harness from a phase" with its effect on the switch, and say that `up` with a list sets the switches of its cards.
- `docs/user-manual.md` §4.2: one checklist per harness, starting with `<harness> enabled`; what unticking and ticking do; the maximum of 5; the pause of a phase without harnesses. Add a paragraph and the two lists of F§5.1: the choices on the cards are temporary and are not saved in the `kankan up` configuration, what resets them, what does not, and how to make them permanent with the line of `kankan status`.
- `docs/user-manual.md` §7: `disabled` and `not in use` in `kankan status`, the reason `no agent type enabled`, the `Error` for a program that is not installed.

## 8. Specifications, knowledge base, version

- Correct the statements that F§9 and T name in the current specification, each with a link to the feature: `aispecs/workflowagents_spec_functional.md` §4.1–§4.5, §6, §7.1; `aispecs/workflowagents_spec_technical.md` §3.1–§3.6, §6.3, §6.6, §7.1, §7.2; `aispecs/setting-tree_spec_functional.md` §3, §6, §7; `aispecs/setting-tree_spec_technical.md` §2–§7; `aispecs/workflow_spec_functional.md` §4.3 (the fixed `only use` shortcuts removed), §11.4, §11.5; `aispecs/workflow_spec_technical.md` §4.3; `aispecs/devin-harness_spec_functional.md` §2 (the `devin` checklist on the phase cards too).
- `aispecs/kanban_requirements.md`: C7, C8, and C13 removed (T§11), in the commit that changes the behaviour.
- `aiknowledge/boardsettings.md`: the switch, `switched`, `serving`, `missing`, no more retiring checklists.
- `tests/test_acceptance_index.py`: `harness-enable` in `ACCEPTANCE` and `SECTIONS`, one entry for each of the 16 tests of F§11.
- Drop "(not implemented)" from both titles of the feature.
- Increment `kankan/VERSION` in each commit that changes the program.

## 9. Final checks

- `.venv/bin/mypy` exits 0.
- The tests the card's workflow allows. A full run is `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal`.
- `tests/live/agents_e2e.py` reads the ticks of `Review Agents`: adapt it to the switch. Run the live check only when the user asks for it, since it uses the shared test board and real harnesses.

## Affected files

- `aiplans/harness-enable_plan.md`
- `kankan/settingtree.py`
- `kankan/boardconfig.py`
- `kankan/boardsettings.py`
- `kankan/settings_setup.py`
- `kankan/dispatcher.py`
- `kankan/workflow.py`
- `kankan/agents_up.py`
- `kankan/normalize.py`
- `kankan/checklists.py`
- `kankan/cardsections_feedback.py`
- `kankan/diag.py`
- `kankan/doctor.py`
- `kankan/messages.py`
- `kankan/trello.py`
- `kankan/VERSION`
- `tests/agent_helpers.py`
- `tests/helpers.py`
- `tests/live/agents_e2e.py`
- `tests/live/test_trello_live.py`
- `tests/test_acceptance_index.py`
- `tests/test_autostart.py`
- `tests/test_boardreader_actions.py`
- `tests/test_cardsections.py`
- `tests/test_checklists.py`
- `tests/test_choose_type.py`
- `tests/test_codex_model_checks.py`
- `tests/test_devin_board.py`
- `tests/test_devin_settings.py`
- `tests/test_dispatcher_cycle.py`
- `tests/test_doctor.py`
- `tests/test_fastpoll*.py`
- `tests/test_inspector_dispatch.py`
- `tests/test_migrate.py`
- `tests/test_model_check_limits.py`
- `tests/test_normalize.py`
- `tests/test_phase_settings.py`
- `tests/test_setting_confirmation.py`
- `tests/test_settingtree.py`
- `tests/test_settingtree_board.py`
- `tests/test_status.py`
- `tests/test_stop_start.py`
- `tests/test_teamreview.py`
- `tests/test_trello_v02.py`
- `tests/test_up.py`
- `aispecs/harness-enable_spec_functional.md`
- `aispecs/harness-enable_spec_technical.md`
- `aispecs/workflowagents_spec_functional.md`
- `aispecs/workflowagents_spec_technical.md`
- `aispecs/setting-tree_spec_functional.md`
- `aispecs/setting-tree_spec_technical.md`
- `aispecs/devin-harness_spec_functional.md`
- `aispecs/workflow_spec_functional.md`
- `aispecs/workflow_spec_technical.md`
- `aispecs/kanban_requirements.md`
- `docs/user-manual.md`
- `aiknowledge/boardsettings.md`
