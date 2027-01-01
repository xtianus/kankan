# Free a waiting card from its implementer label at a usage limit — implementation plan

Implements [limit-implementer-label F](../aispecs/limit-implementer-label_spec_functional.md) and [limit-implementer-label T](../aispecs/limit-implementer-label_spec_technical.md). Runtime code stays Python standard library only (Python >= 3.10) and must pass `.venv/bin/mypy`.

## 1. Dispatcher helpers and `_implementer_labels` (`kankan/dispatcher.py`)

Implement [T§1](../aispecs/limit-implementer-label_spec_technical.md#1-predicates-in-kankandispatcherpy) and [T§2](../aispecs/limit-implementer-label_spec_technical.md#2-step-_implementer_labels-eligibility-and-locking) in `kankan/dispatcher.py`:

- Extract `_check_limited(agent_type: AgentType, ctx: Context) -> bool` from `_obstacle` and call it in `_obstacle`.
- Add `_limit_stopped(agent_type: AgentType, ctx: Context) -> bool`, `_other_can_take_over(card: Card, labelled: AgentType, ctx: Context, *, ignore_reserve: bool = False) -> bool`, `_reserve_replaceable`, and `_limit_replaceable`, and keep `_replaceable(card, labelled, ctx)` returning `_reserve_replaceable(...) or _limit_replaceable(...)`.
- Update `_implementer_labels(cycle)`:
  - Wrap each card's evaluation and removal in `try ... except KankanError as err:` logging `implementer_label_failed` so one card's transient error does not abort other cards or `cycle.refresh()`.
  - Keep unconditional removal when `not kept` (obsolete type or paused harness) and reserve removal when `_reserve_replaceable` holds (no extra Trello reads before the lock).
  - On the limit-only path (`kept` and `not reserve_snap`), skip when `record is not None and (record.stage != "impl" or record.target_list is not None)` or `inspector_publish.gated(project, card)`, then evaluate `workflow.eligibility(card, record, "impl", ctx.snapshot, pre_ctx) == workflow.ELIGIBLE` before `project_lock` using the lazy `pre_ctx` (omitting `card.id` from `_deps`, assigning `pre_ctx._dep_evaluator = ctx._dep_evaluator` after `replace()`, and memoizing `comments` into `cached_comments`), saving `dep_status = pre_ctx._deps[card.id]`, `decided = ctx.dependency_input(card, record)`, and `prechecked = True`.
  - Under `project_lock`, recheck `fresh` is open and in `impl`, unheld, task, and `label_types(fresh, ctx) == labelled`. When `kept` and `not _reserve_replaceable(fresh, labelled[0], ctx)`, require `prechecked`, `not (current is not None and (current.stage != "impl" or current.target_list is not None))`, `not inspector_publish.gated(project, fresh)`, `ctx.dependency_input(fresh, current) == decided`, and `workflow.eligibility(fresh, current, "impl", lock_ctx.snapshot, lock_ctx) == workflow.ELIGIBLE` with `_branches=None`, `cached_comments`, and `dep_status` (zero extra Trello calls under the lock).
  - Record `reason` (`"not_serving"`, `"paused"`, `"reserved"`, `"usage_limit"`, `"used_up"`) in the `implementer_label_removed` audit log entry.
- Bump `kankan/VERSION` to the next patch number above the integration branch's `kankan/VERSION` at implementation time (`0.3.90` over `kankan-agents` `53bd49e`'s `0.3.89`).

**Checks for step 1:**
- Run `tests/test_dispatcher_cycle.py`, `tests/test_choose_type.py`, and `tests/test_force_start.py` to confirm no regressions (including `test_a_ticked_card_keeps_the_label_of_a_reserved_harness` with `late=True`).

## 2. Offline tests and acceptance index

Create `tests/test_limit_implementer_label.py` covering all 16 acceptance tests in [F§5](../aispecs/limit-implementer-label_spec_functional.md#5-acceptance-tests) plus the technical checks in [T§6](../aispecs/limit-implementer-label_spec_technical.md#6-test-strategy):

- One or more focused test functions per acceptance test 1–16 of F§5 (covering stalled instances, model-check limits, used-up / stale / passed-reset / unknown allowances, short resets, busy alternatives and non-return of removed labels, stale/unknown alternative allowances, every non-takeover obstacle, free types and free alternatives, held cards, ineligible cards, precedence of pause/obsolete/reserve on blocked cards, ticked `Force start` combinations, reserve-alone obstacle filtering, and conflicting labels / `Workflow` items).
- Technical checks for `record.target_list` / `record.stage != "impl"`, `inspector_publish.gated`, locked recheck races (`HOLD`, `do not use`, second implementer label, `Revised plan accepted` unticked, late `Force start` on reserve+limit without extra Trello calls under `project_lock`), pre-lock laziness on `HOLD`, per-card `KankanError` isolation, and audit log `reason` values.

Update `tests/test_acceptance_index.py`:
- Add `'limit-implementer-label': 5` to `SECTIONS` and map tests 1–16 in `ACCEPTANCE['limit-implementer-label']` to the test functions in `tests/test_limit_implementer_label.py`.

**Checks for step 2:**
- Run `.venv/bin/python -m pytest tests/test_limit_implementer_label.py tests/test_dispatcher_cycle.py tests/test_force_start.py tests/test_acceptance_index.py`.

## 3. Specification and documentation updates

Apply the updates listed in [T§5](../aispecs/limit-implementer-label_spec_technical.md#5-specification-and-documentation-updates-on-implementation):

- `aispecs/workflow_spec_functional.md` (§6.5) and `aispecs/workflow_spec_technical.md` (§8.1).
- `aispecs/usage-reserve_spec_functional.md` (§5) and `aispecs/usage-reserve_spec_technical.md` (§6).
- `aispecs/force-start_spec_functional.md` (§3) and `aispecs/force-start_spec_technical.md` (§6).
- `aispecs/limit-implementer-label_spec_functional.md` and `aispecs/limit-implementer-label_spec_technical.md`: drop `(not implemented)` from both titles.
- `docs/user-manual.md` and `aiknowledge/workflow.md`.
- `aispecs/kanban_requirements.md` needs no change.

## 4. Final verification

- Ensure the worktree's own `.venv` exists (developer manual §1).
- Run `.venv/bin/mypy` (must exit 0).
- Run `python3 -I kankan.tune/check-version.py kankan-agents` (must exit 0).
- Run the full test suite (`setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal`, or via `kankan suite submit` when `workflow.suite_warden` is true).

## Affected files

- `kankan/dispatcher.py`
- `kankan/VERSION`
- `tests/test_limit_implementer_label.py`
- `tests/test_acceptance_index.py`
- `tests/test_normalize.py`
- `tests/test_limit_reassign.py`
- `tests/test_agent_reports.py`
- `aispecs/limit-implementer-label_spec_functional.md`
- `aispecs/limit-implementer-label_spec_technical.md`
- `aispecs/workflow_spec_functional.md`
- `aispecs/workflow_spec_technical.md`
- `aispecs/usage-reserve_spec_functional.md`
- `aispecs/usage-reserve_spec_technical.md`
- `aispecs/force-start_spec_functional.md`
- `aispecs/force-start_spec_technical.md`
- `aiplans/limit-implementer-label_plan.md`
- `docs/user-manual.md`
- `aiknowledge/workflow.md`
