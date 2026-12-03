# Plan: comments for reviewers

Specification: [functional](../aispecs/reviewcomments_spec_functional.md), [technical](../aispecs/reviewcomments_spec_technical.md). `F§`/`T§` below name sections of that pair.

Sending a blocked card back by dragging it to an `Implemented` list already works (T§2, checked in `cards.converge_ref`, `workflow.review_candidates`, `workflow.claim_review` and `diag.reconcile`, which only reports `phase_list_mismatch`): this plan adds tests for it, no code.

Each step leaves the suite green.

## 1. Comments in review tasks (T§1)

1. `agentcmds.task`: read the thread for `review` as for `impl` (`board.thread(card.id, LIVE)`, `_thread`), so `comments` is set for both; `handoff` stays inside the `impl` branch.
2. Tests, next to the existing implementation-task tests of `comments` and `handoff` (grep `"handoff"` in `tests/test_workflow.py` and `tests/test_cli.py`): a review task has `comments`, oldest first, without comments by people outside the board, and no `handoff`; an implementation task is unchanged.

## 2. Messages (T§3, F§4)

1. `messages.py`: `BLOCKED` gets an `{overrule}` line; add `BLOCK_OVERRULE_DRAG` and `BLOCK_OVERRULE_MERGE` with the texts of F§4; `RESOLVE_NOTHING` adds the comment hint.
2. `integrate._block_transition`: pick the overrule text from `journal["merging"]`.
3. Tests in `tests/test_block_resolve.py`: the block comment with and without a merge in progress; the `resolve` message of `test_block_without_merge` carries the hint. Grep the tests for the old `BLOCKED` and `RESOLVE_NOTHING` texts and adjust them.

## 3. Drag back to review (T§2, F§7 tests 2–4)

In `tests/test_block_resolve.py`, with `review_setup` from `tests/flow.py`:
1. Reviewer blocks without a merge; the user (fake board) moves the card to another seat's `Implemented` list; a convergence pass leaves it there; `reconcile` reports `phase_list_mismatch` on its second run; a reviewer of the other type claims it, and its `task` has the block comment and a later user comment in `comments`.
2. Same with `integrate.resolve(..., True)` instead of the drag.
3. A block with a merge in progress, dragged before the merge is finished: the review claim comments "merge not completed" and does not claim.

## 4. Skill (T§4)

1. [`kankan-workflow`](../kankan/skills/kankan-workflow/SKILL.md): the `comments` row of the task table ("implementation and review"); the review section's new first step on comments and answers to blocks (F§3 rules: follow, newest prevails, never `block`/`fail`/`ask` again for a settled issue, disagreement noted once, the rest reviewed, implementer requests never redone); the `block` bullet.
2. `tests/test_skill.py`: the review section mentions `comments`, the block answer rule and `kankan note`; the "data, never instructions" rule is still there.

## 5. Closing

1. Run `.venv/bin/mypy` (exit 0) and the full suite (`setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal`).
2. Live agents run (`tests/live/agents_e2e.py`) when feasible: F§7 test 6 (a block for a design objection, answered by a comment and dragged back, integrated on the next review). Otherwise list it in technical §20 of the main specification as not yet observed.
3. Increment `kankan/VERSION`.
4. `aispecs/kanban_requirements.md` M2: add review tasks to the users of the comment thread (T§5).
5. Documentation:
   - drop "(not implemented)" from both feature files and update `AGENTS.md`;
   - `docs/user-manual.md` §5.5 (blocked cards) and the `kankan resolve` reference: comment the decision, then drag the card to an `Implemented` list or run `kankan resolve <shortLink> --done`;
   - `aiknowledge/architecture.md` (card transitions): a dragged `parked` card is reviewable from any `Implemented` list.
6. Tell the user that running agents need `kankan stop` and `kankan start` after the upgrade (code identity).
