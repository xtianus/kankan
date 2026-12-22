# Cards on `HOLD` hold back no other card — implementation plan

Implements [hold-overlap F](../aispecs/hold-overlap_spec_functional.md) and [hold-overlap T](../aispecs/hold-overlap_spec_technical.md). Runtime code stays standard library only. Checked again before the implementation against `kankan-agents` at `a9b02aa`, which is merged into the card branch and changes nothing the plan relies on. During the analysis, at `fdbf2ff`, a throwaway prototype of the change in `workflow.overlaps` passed with the existing tests of `test_dispatcher_crash.py`, `test_overlap.py`, `test_eligibility.py` and `test_launcher_activation.py`, and with drafts of the tests on the held blocker in each list, the suspending holder, the returning wait and the activation. The other tests of step 1 and the new comment text were not tried.

## 1. Tests first

In `tests/test_dispatcher_crash.py`, beside the other overlap tests and with their helpers (`overlap_card`, `overlap_comments`, `plan_branch`, `idle_instance`, `record_of`):

- `test_a_card_on_hold_frees_its_files_until_hold_is_removed`, parametrized over `impl`, `analysis`, `review`, `integration` and `normalization`. Started card A (`claim_order=1`) is in the list, unstarted card B in `Implementation`, with the same file. Build `dispatcher.context(project, project.board.snapshot(LIVE))` three times: B waits for A; with `HOLD` on A `overlaps` is empty; with the label removed B waits for A again. A's record is equal before and after. The `normalization` case creates that list with `fake.add_list` when the fixture has none.
- `test_a_suspending_card_on_hold_blocks_no_other`, with full cycles. A is `held=active` by `impl-claude-1`, whose lease the test holds with `idle_instance` (close the descriptor in `finally`). First cycle: B has `overlaps A`. `HOLD` on A: B is assigned with claim order 2, while A's record keeps its holder, `held=active` and claim order 1. Work in progress is covered by the activation test below, because an assignment alone is still a reservation.
- `test_with_the_earliest_blocker_on_hold_the_next_one_is_named`: A (order 1, `HOLD`), D (order 2), B unstarted, all overlapping. B has `overlaps D` and exactly one comment, which names D and not A.
- `test_a_wait_that_returns_after_hold_gets_no_second_comment`: the only implementer slot (`max` 1) is taken by another card's active holder, so B stays unassigned. B waits for A and gets the comment; with `HOLD` on A the reason of B is one of the capacity reasons, not an overlap, and `overlap_reported` no longer has B; with the label removed B has `overlaps A` and still one comment.
- In `test_overlap_comment_names_the_blocker_once_and_clears_state`, compare the comment with the full text of F§4 (allowing for the op-id marker line).

In `tests/test_launcher_activation.py`, two tests. In both, earlier card A (`claim_order=1`) is on `HOLD` when B, which overlaps it, is reserved with `claim_order=2` and the `claim_assignment` of that assignment (`reserve`). The plan branch helper is written as in the other two files.

- `test_hold_removed_before_activation_gives_the_card_back`: remove `HOLD` from A, then `activate` returns None, the logged reason is `overlaps A`, and B's record has no holder and no claim order.
- `test_hold_removed_during_work_interrupts_nothing_and_orders_the_next_dispatch`: with `HOLD` still on A, `activate` succeeds and B is `held=active`. Remove `HOLD` from A: a dispatcher cycle leaves B's record active with the same holder and session. Release B with `activation.release_active`, which keeps the claim order (2). `dispatcher.context` then has B waiting for A.

In `tests/test_eligibility.py`, `test_a_dependency_on_hold_still_blocks`: B has A attached, A is in `Implementation` on `HOLD`: `decide` gives `dependency`.

Run them and see that those on held blockers fail for the expected reason (`overlaps …` still present). The dependency test and the activation test that gives the card back describe behaviour that must not change, so they pass already.

## 2. The rule

- `kankan/workflow.py`, `overlaps`: compute the set of card IDs of `snapshot.cards` whose `label_ids` contain `cfg.labels["hold"]`; skip them in the loop over the snapshot's cards and in the loop over the records. Say in the docstring that a card on `HOLD`, in any list, takes no part (T§1).
- `kankan/overlap.py`: only the docstring of `waits_for` changes, to say that the caller leaves out cards on `HOLD`.
- `kankan/messages.py`, `OVERLAP_WAIT`: "It will be taken once that card is put on `HOLD`, reaches Done or Blocked or leaves the workflow, or when …" (F§4).
- `kankan/VERSION`: the next patch number after the one on the integration branch at the time of the commit (`0.2.126`, after `0.2.125` at `a9b02aa`).

## 3. Specifications and documents

- The updates listed in T§4: `aispecs/workflow_spec_functional.md` (§5.1, §8, §12, §15 test 11), `aispecs/workflow_spec_technical.md` (§12.3, §19.1), `aispecs/overlap-wait_spec_functional.md` (§2), `aispecs/overlap-wait_spec_technical.md` (§1).
- `docs/user-manual.md`: in the paragraph on `HOLD`, that a card on `HOLD` holds back no overlapping card; in the paragraph on overlapping paths, that the wait ends while the earlier card is on `HOLD` and returns when the label is removed, unless work has begun.
- `aiknowledge/workflow.md`: the entry on `dispatcher` and `overlap` says that cards on `HOLD` are left out, as seen in the board snapshot.
- Drop "(not implemented)" from the titles of the `hold-overlap` pair.
- `tests/test_acceptance_index.py`: add the new held-blocker test to acceptance test 11 of the workflow specification.
- `aispecs/kanban_requirements.md` does not change: no board capability is added.

## 4. Checks

- Create the worktree's `.venv` when missing (developer manual §1).
- `.venv/bin/mypy` exits 0.
- The changed test files, then the full suite: `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal`.
- All in one commit with the version.

## Affected files

- `kankan/workflow.py`
- `kankan/overlap.py`
- `kankan/messages.py`
- `kankan/VERSION`
- `tests/test_dispatcher_crash.py`
- `tests/test_launcher_activation.py`
- `tests/test_eligibility.py`
- `tests/test_acceptance_index.py`
- `aispecs/hold-overlap_spec_functional.md`
- `aispecs/hold-overlap_spec_technical.md`
- `aispecs/workflow_spec_functional.md`
- `aispecs/workflow_spec_technical.md`
- `aispecs/overlap-wait_spec_functional.md`
- `aispecs/overlap-wait_spec_technical.md`
- `aiplans/hold-overlap_plan.md`
- `aiknowledge/workflow.md`
- `docs/user-manual.md`
