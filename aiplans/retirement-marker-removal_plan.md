# Retirement marker on a dead cardless instance — implementation plan

Implements the bug fix specified in [limit-reassign T§4](../aispecs/limit-reassign_spec_technical.md#4-fencing-and-keeping-the-launcher) (with T§7 "Entry points"), [limit-reassign F§4 and acceptance test 8](../aispecs/limit-reassign_spec_functional.md#4-continuing-the-work) and [agents T§6.6](../aispecs/workflowagents_spec_technical.md#66-idle-instances).

Observed: `impl-codex-1` gave its card away at a usage limit, then `kankan stop` ended its launcher before the old conversation resumed. The instance held no card, so dispatcher step 2 never restarted it, and `remove_instance` was refused every cycle because `dirtyworktree.dirty` reported `(a reassignment handover is pending)` for the retirement marker. `kankan reconcile` kept reporting `instance_dead`.

## 1. Regression test

- In `tests/test_dirty_worktree.py`, create a cardless instance with a worktree, write a `limit_episode` with a `retire` marker into its state, and assert that `dispatcher.remove_instance` removes it (worktree and ref gone) and logs `limit_reassign_retirement_dropped`. It fails before the change.
- Second case: with an untracked file in the worktree, removal is refused, A8 names the file (not the handover placeholder), the marker is gone; after deleting the file the instance is removed.
- An `accepted` operation names its holder, and `removable()` already refuses an instance holding a record, so `drop_retirement`'s own check of it is a guard with no separate test.

## 2. Implementation

- `kankan/limit_reassign.py`: `drop_retirement(project, instance) -> bool` clears `limit_episode` under the state lock when it carries `retire` and no `accepted` operation names the instance (the second clause of `instance_pending`), logging the marker.
- `kankan/dispatcher.py` `remove_instance`: after the first locked `removable()` check and before `dirtyworktree.check(..., removing=True)`, call `drop_retirement`.

## 3. Verify and record

- mypy, the touched test files, then the full suite. Increment `kankan/VERSION`. No board requirement changes.
