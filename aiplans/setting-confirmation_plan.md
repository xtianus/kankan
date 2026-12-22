# Setting confirmation implementation plan

Follow the approved [functional specification](../aispecs/setting-confirmation_spec_functional.md) and [technical specification](../aispecs/setting-confirmation_spec_technical.md).

1. First extend test_trello_live.py and verify the M11 contract on the live test board, including deleted items, checklist IDs, timestamp skew and paging. Record observations in trello.md. Implement [technical §1](../aispecs/setting-confirmation_spec_technical.md#1-evidence-for-a-judgement) in boardreader.py and trello.py using the existing fake Trello actions route. Update M11 in kanban_requirements.md in the same commit. In test_boardreader_actions.py and test_trello_v02.py verify filters, boundaries, overlapping pages, stalled cursors and unchanged control requests.
2. Implement [technical §§2–3](../aispecs/setting-confirmation_spec_technical.md#2-state-and-ordering) in boardconfig.py and messages.py. In test_phase_settings.py drive the evaluator with synthetic evidence, including stale reads, progress, duplicate cards, optional values, probe retention, cost errors and repair precedence.
3. In boardsettings.py collect evidence outside the lock and recheck under it. Test poll, refresh, both construction reads, previews without I/O, stale concurrent reads and catalog changes at equal activity in test_phase_settings.py.
4. In settings_setup.py distinguish replacements from layout edits. Test seed and catalog writes during settle, mixed checklists, removal and reassignment, plus repeated help insertion in test_settingtree_board.py. Update help and the user manual. In test_settingtree_board.py exercise the [acceptance cases](../aispecs/setting-confirmation_spec_functional.md#4-acceptance-tests), existing boards, first edits, unavailable history, recovery, disabled fast polling and feedback replay. Check the Devin example in test_devin_board.py. Update the knowledge base with the persisted fields.
5. Map F§4 cases 1–8 to offline tests in test_acceptance_index.py. Add fixture actions with tied dates and a tick 1 ms after card activity. Verify independent bursts, recovery during progress, crash after posting before journal completion, exact counts and checklist position order across two settled reads.
6. Remove the implementation marks from both feature specifications once implemented. Increment VERSION for each installed-program commit. Use the [developer manual setup](../docs/developer-manual.md#1-setup-and-tests), run focused tests, then .venv/bin/mypy and the full parallel suite under the implementation workflow.

## Affected files

- kankan/boardreader.py
- kankan/trello.py
- kankan/boardconfig.py
- kankan/boardsettings.py
- kankan/settings_setup.py
- kankan/messages.py
- kankan/VERSION
- tests/live/test_trello_live.py
- tests/test_boardreader_actions.py
- tests/test_acceptance_index.py
- tests/test_trello_v02.py
- tests/test_phase_settings.py
- tests/test_settingtree_board.py
- tests/test_devin_board.py
- aispecs/kanban_requirements.md
- aispecs/setting-confirmation_spec_functional.md
- aispecs/setting-confirmation_spec_technical.md
- docs/user-manual.md
- aiknowledge/trello.md
- aiknowledge/boardsettings.md
