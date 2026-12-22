# Setting confirmation implementation plan

Follow the approved [functional specification](../aispecs/setting-confirmation_spec_functional.md) and the [technical specification](../aispecs/setting-confirmation_spec_technical.md).

## Plan check

Checked against `kankan-agents` at a4724d0 (0.2.121), merged into the card branch. The integration branch did not change `boardconfig.py`, `boardsettings.py` or `settings_setup.py`. It added `list_move_history`, a complete paged history, whose pattern `check_item_history` follows instead of extending `check_item_actions`.

The M11 contract was verified on the live test board on 2026-12-22: round trips, actions of deleted items, `data.checklist.id`, author, millisecond dates, exclusive `since` and `before`.

The technical specification was simplified, without changing the functional one: the cursor advances only when ticks are answered, which replaces the stored pending checklists, the construction intents with captured action IDs, the second live read of the card and the five-minute pause. The limits this accepts are in [technical §4](../aispecs/setting-confirmation_spec_technical.md#4-accepted-limitations).

## Steps

1. **History read.** `check_item_history` in `trello.py` and `boardreader.py`, added to the read methods of `test_static_reads.py`. Tests in `test_trello_v02.py` and `test_boardreader_actions.py`: inclusive start, equal dates across pages, repeated IDs, a page without progress, malformed answers. The live test uses the new method. Update M11 in `kanban_requirements.md` in the same commit, and `aiknowledge/trello.md`.
2. **Evaluation.** The `confirm` record, the optional evidence, the "unchanged" comment, `SettingsAction.mention` and the probe fix in `boardconfig.py`; the texts in `messages.py`. Pure tests in `test_settingtree.py`.
3. **Collection.** Evidence before the lock in `boardsettings.apply_read`, the mention rule in `_drain_one`, `replaced` in `record_tree`.
4. **Construction.** `settings_setup.py` reports replaced checklists, sets the baseline of a created card and appends the help sentence.
5. **Board tests.** The new file `test_setting_confirmation.py` holds the acceptance cases and the recovery cases of [technical §5](../aispecs/setting-confirmation_spec_technical.md#5-verification). The helper `age` of `test_phase_settings.py` moves the fake board's clock (`FakeTrello.pass_time`), since the judgement now reads the dates of the actions too. Existing tests that count comments after a user's round trip are adapted. The Devin example is in `test_devin_board.py`. Map the cases in `test_acceptance_index.py`.
6. **Documents.** Help sentence and behaviour in the user manual, persisted fields in `aiknowledge/boardsettings.md`, implementation marks removed from both specifications, `VERSION` incremented.
7. Run mypy, the focused tests and then the full suite as the workflow allows.

## Affected files

- kankan/boardreader.py
- kankan/trello.py
- kankan/boardconfig.py
- kankan/boardsettings.py
- kankan/settings_setup.py
- kankan/messages.py
- kankan/VERSION
- tests/live/test_trello_live.py
- tests/fakes/fake_trello.py
- tests/test_boardreader_actions.py
- tests/test_static_reads.py
- tests/test_acceptance_index.py
- tests/test_trello_v02.py
- tests/test_phase_settings.py
- tests/test_settingtree.py
- tests/test_settingtree_board.py
- tests/test_setting_confirmation.py
- tests/test_devin_board.py
- tests/test_doctor.py
- tests/test_up.py
- aispecs/kanban_requirements.md
- aispecs/setting-confirmation_spec_functional.md
- aispecs/setting-confirmation_spec_technical.md
- aiplans/setting-confirmation_plan.md
- docs/user-manual.md
- aiknowledge/trello.md
- aiknowledge/boardsettings.md
- aiknowledge/testing.md
