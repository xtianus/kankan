# State prefix on finished cards — implementation plan

Implements the [functional specification](../aispecs/done-prefix_spec_functional.md) and the [technical specification](../aispecs/done-prefix_spec_technical.md). Write the tests of each step first and see them fail.

1. **Lost task** ([T§2](../aispecs/done-prefix_spec_technical.md#2-a-lost-task)). In `kankan/launcher.py`, choose `clear_prefix` in the lost-task branch of `board_check` from the record read there, and restrict the transform of `clear_prefix` to titles with an instance prefix. Update both docstrings. Tests in `tests/test_launcher_delivery.py`:
   - an integration task whose record has `stage=done`, a merge and the pending move: the first `board_check` moves the card and deletes the record, the second ends the task and the title has no prefix (check 1); the same with the card moved to a user list between the two (check 2);
   - a record that names another holder, and one that names this instance with another session: the title is unchanged (check 3);
   - a record without a holder: the prefix is removed; a title `✅ Task` is unchanged.
2. **Leftover prefixes** ([T§3](../aispecs/done-prefix_spec_technical.md#3-leftover-prefixes)). In `kankan/dispatcher.py`, extend `remove_stale_prefixes` to `blocked` and `done` with the instance-prefix condition and the same-list live check, and expose the shared list set. In `kankan/diag.py`, use that set for the `stale_prefix` issue. Tests:
   - `tests/test_dispatcher_cycle.py`: one cycle cleans `Done` and `Blocked` (check 4), leaves `✅ C` in `Done` and `👷 D` in a user list (check 5), leaves a `Done` card held by a live instance (check 6), and a second cycle writes no title;
   - `tests/test_reconcile.py`: the report lists both leftovers, `--fix` removes them without moving or commenting on the cards, and the titles of check 5 stay.
3. **Documents.** Extend C11 in `aispecs/kanban_requirements.md`, map the six acceptance checks in `tests/test_acceptance_index.py`, and remove "(not implemented)" from both specification titles.
4. **Finish.** Increment `kankan/VERSION` in the same commit. Run the focused test files, `.venv/bin/mypy`, then the full suite as in the [developer manual §1](../docs/developer-manual.md#1-setup-and-tests).

## Affected files

- `aispecs/done-prefix_spec_functional.md`
- `aispecs/done-prefix_spec_technical.md`
- `aispecs/kanban_requirements.md`
- `kankan/VERSION`
- `kankan/diag.py`
- `kankan/dispatcher.py`
- `kankan/launcher.py`
- `tests/test_acceptance_index.py`
- `tests/test_dispatcher_cycle.py`
- `tests/test_launcher_delivery.py`
- `tests/test_reconcile.py`
