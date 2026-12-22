# State prefix on finished cards — implementation plan

Implements the [functional specification](../aispecs/done-prefix_spec_functional.md) and the [technical specification](../aispecs/done-prefix_spec_technical.md). Write the tests of each step first and see them fail.

Checked against `kankan-agents` 5ac41c7 (merged into the card branch): the lost-task branch of `board_check`, `clear_prefix`, `remove_stale_prefixes` and `diag._detect` still behave as the technical specification describes. `clear_prefix` already leaves the title to another holder and to an unreadable record; step 1 keeps both. A usage-limit reassignment ends the stalled task through `drop_reassigned_task`, which this change does not touch. The version to increment is 0.2.139.

1. **Lost task** ([T§2](../aispecs/done-prefix_spec_technical.md#2-a-lost-task)). In `kankan/launcher.py`, choose `clear_prefix` in the lost-task branch of `board_check` from the record read there, and give `clear_prefix` the instance-only transform, a new function in `kankan/prefix.py` with its cases in `tests/test_prefix.py` (`👷 A`, `✅ 👷 A`, `👷 ✅ A`, `✅ A`, a variation selector, a missing space). Update both docstrings. Tests in `tests/test_launcher_delivery.py`:
   - an ordinary integration task (no `integration_closeout`, no signal pending) whose record has `stage=done`, a merge and the pending move: after a first forced `board_check` the record is gone, the task is still held and the title still has `👷 `; the second ends the task and the title has no prefix (check 1). The same with the card moved to a user list between the two (check 2);
   - a record that names another holder, and one that names this instance with another session: the title is unchanged (check 3);
   - a record without a holder: the prefix is removed. A task ended by a normal `done` signal leaves a title `✅ Task` unchanged, which fails today.
2. **Leftover prefixes** ([T§3](../aispecs/done-prefix_spec_technical.md#3-leftover-prefixes)). In `kankan/dispatcher.py`, extend `remove_stale_prefixes` to `blocked` and `done` with the instance-prefix condition, the instance-only transform and the live check for an open card in the same list, and expose the shared list set. In `kankan/diag.py`, use that set for the `stale_prefix` issue. Tests:
   - `tests/test_dispatcher_cycle.py`: one cycle cleans `Done` and `Blocked` (check 4), leaves `👷 D` in a user list while the cleanup alone keeps `✅ C` in `Done` (check 5), leaves a `Done` card held by a live instance (check 6), leaves a card archived between the snapshot and the live read, and a second cycle writes no title;
   - `tests/test_reconcile.py`: the report lists both leftovers, `--fix` removes them without moving or commenting on the cards, and check 5 holds. Give the `Blocked` card no block comment, so that it is not a stranded card.
3. **Documents.** Extend C11 in `aispecs/kanban_requirements.md`, link the new technical specification from the stale-prefix rule of `aispecs/workflow_spec_technical.md` §4.6, map the six acceptance checks in `tests/test_acceptance_index.py`, and remove "(not implemented)" from both specification titles.
4. **Finish.** Increment `kankan/VERSION` in the same commit. Run the focused test files, `.venv/bin/mypy`, then the full suite as in the [developer manual §1](../docs/developer-manual.md#1-setup-and-tests). The `harness` fixture of `tests/test_inspector_run.py` ends the fake harness its deadline test leaves running, which otherwise makes `test_freeze_tree_stops_and_thaws_the_agent_tree` fail when both run on one worker.

## Affected files

- `aispecs/done-prefix_spec_functional.md`
- `aispecs/done-prefix_spec_technical.md`
- `aispecs/kanban_requirements.md`
- `aispecs/workflow_spec_technical.md`
- `kankan/VERSION`
- `kankan/diag.py`
- `kankan/dispatcher.py`
- `kankan/launcher.py`
- `kankan/prefix.py`
- `tests/test_acceptance_index.py`
- `tests/test_dispatcher_cycle.py`
- `tests/test_inspector_run.py`
- `tests/test_launcher_delivery.py`
- `tests/test_prefix.py`
- `tests/test_reconcile.py`
