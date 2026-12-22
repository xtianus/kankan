# Fast-poll title indicator — implementation plan

Implement the [approved functional specification](../aispecs/fast-poll-indicator_spec_functional.md) and its [technical specification](../aispecs/fast-poll-indicator_spec_technical.md).

Checked against `kankan-agents` (`a9b02aa`): the plan remains sound; setting-confirmation evidence (`boardsettings._evidence`) and Devin catalog sync (`settings_setup.sync_catalog`) are included in effective-name projection and settlement.

## 1. Establish the title mutation contract

- Check the existing single-card read and rename response on the live test board. Cover rename activity timestamps and a read and rename by ID after archival. Update the fake to match the verified behavior.
- Add the ownership journal, effective-title projection and serialized live title update in `fastpoll_titles.py` and `prefix.py`. Route the existing prefix writes in the dispatcher, launcher, normalization, administration, reconciliation and reassignment through it.
- Test prefix composition, a pre-existing fire emoji, a saved manual edit and idempotent restart after an interrupted add or removal in `test_fastpoll_titles.py`. Check that unrelated prefix repair preserves the fast-poll marker.

## 2. Integrate with polling and settings

- Reconcile title ownership from `fastpoll.py`, with due checks in the dispatcher and launcher fallback. Extend `test_fastpoll_step.py` for both paths. Test overlapping windows, final-window expiry, global disable, moves, archival, deletion and retries across an outage.
- Use effective names in settings discovery and judgement (including setting-confirmation tick history in `boardsettings._evidence`), setup, Devin catalog sync (`settings_setup.sync_catalog`), migration, control-card discovery and displayed titles. Tie the projection to the board reader's cache invalidation and keep the existing settlement baseline when a rename changes the activity timestamp. Test a read that straddles removal, an otherwise-due setting, subsequent checklist edits, unchanged confirmation feedback and title-write counts. Exercise task and status display with an indicator on a moved card awaiting cleanup.

## 3. Verify and prepare the implementation commit

- Register the acceptance coverage in `tests/test_acceptance_index.py`, update [Kanban requirements](../aispecs/kanban_requirements.md) with the verified contract and describe the indicator in the user manual's fast-poll section.
- Remove the implementation markers from both specifications when the behavior is implemented. Bump `kankan/VERSION` in the same commit as the runtime change.
- Run the focused fast-poll, settings, prefix and control-card suites, then the full parallel pytest suite and mypy from the worktree's own virtual environment, as described in the [developer manual](../docs/developer-manual.md#1-setup-and-tests).

## Affected files

- `aiknowledge/architecture.md`
- `aispecs/fast-poll-indicator_spec_functional.md`
- `aispecs/fast-poll-indicator_spec_technical.md`
- `aispecs/kanban_requirements.md`
- `docs/user-manual.md`
- `kankan/VERSION`
- `kankan/admin.py`
- `kankan/agentcmds.py`
- `kankan/boardconfig.py`
- `kankan/boardreader.py`
- `kankan/boardsettings.py`
- `kankan/controlcards.py`
- `kankan/diag.py`
- `kankan/dispatcher.py`
- `kankan/fastpoll.py`
- `kankan/fastpoll_titles.py`
- `kankan/init.py`
- `kankan/inspector_dispatch.py`
- `kankan/integrate.py`
- `kankan/launcher.py`
- `kankan/limit_reassign.py`
- `kankan/migrate.py`
- `kankan/normalize.py`
- `kankan/prefix.py`
- `kankan/settings_setup.py`
- `kankan/trello.py`
- `tests/fakes/fake_trello.py`
- `tests/live/test_trello_live.py`
- `tests/test_acceptance_index.py`
- `tests/test_fastpoll.py`
- `tests/test_fastpoll_step.py`
- `tests/test_fastpoll_titles.py`
- `tests/test_inspector_dispatch.py`
- `tests/test_prefix.py`
- `tests/test_settingtree_board.py`
