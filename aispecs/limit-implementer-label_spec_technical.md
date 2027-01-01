# Free a waiting card from its implementer label at a usage limit — technical specification

Implements [limit-implementer-label F](limit-implementer-label_spec_functional.md). Changes [workflow T§8.1](workflow_spec_technical.md#81-the-implementer-label), [usage-reserve T§6](usage-reserve_spec_technical.md#6-the-implementer-label) and [force-start T§6](force-start_spec_technical.md#6-the-usage-reserve).

- Changed runtime module: `kankan/dispatcher.py` (plus `kankan/VERSION`).
- No new module, setting, state file, Trello endpoint or [Kanban requirements](kanban_requirements.md) entry.

## 1. Predicates in `kankan/dispatcher.py`

**Implements F§2 items 2, 4, 5 and F§4.** All rules stay pure functions over `(card, labelled, ctx)` inside `kankan/dispatcher.py`:

1. **`_check_limited(agent_type: AgentType, ctx: Context) -> bool`.** Extracted from `_obstacle` so both `_obstacle` and `_limit_stopped` share one definition:
   - `agent_type.harness in ctx.check_limits` and either `not ctx.free(agent_type.name)` or `any(ctx.free(name) for name in ctx.limit_types.get(agent_type.harness, []))`.
2. **`_limit_stopped(agent_type: AgentType, ctx: Context) -> bool`.** True when a usage limit or a known used-up allowance stops `agent_type`:
   - `_stalled(agent_type, ctx) is not None` (already restricts a free type to free `limited` instances), **or**
   - `_check_limited(agent_type, ctx)`, **or**
   - `_known_used_up(agent_type, ctx)` (always false for free types and for unknown allowances, i.e. `ctx.usage.allowances.get(harness) is None`, which also covers readings older than `KEEP_SECONDS` and windows whose reset time has passed per `usage.allowance`).
3. **`_other_can_take_over(card: Card, labelled: AgentType, ctx: Context, *, ignore_reserve: bool = False) -> bool`.** True when `Implementation` is served (`"impl" not in ctx.unserved`), `allowed = static_types(card, "impl", ctx.phase_types.get("impl", []))` (without `labelled`) is a list, and some `agent_type` in `allowed` satisfies all of:
   - `agent_type.harness != labelled.harness`;
   - `agent_type.harness not in ctx.paused`;
   - `ignore_reserve or not _held(agent_type, ctx)` (free types are never held);
   - `_obstacle("impl", agent_type, ctx) is None` (excludes logged out, model-check usage limits with free-type handling, model check != `"ok"`, `cost_refused`, `not_starting`, and `_stalled` with free-type handling; does **not** check `working()` or `maxima`, so busy and at-maximum alternatives pass);
   - `not _known_used_up(agent_type, ctx)` (free types and unknown allowances pass).
4. **`_reserve_replaceable(card: Card, labelled: AgentType, ctx: Context) -> bool`.** Implements [usage-reserve T§6](usage-reserve_spec_technical.md#6-the-implementer-label) with the tightened obstacle filter of F§4:
   - `_held(labelled, ctx) and not forcestart.ticked(card) and _other_can_take_over(card, labelled, ctx, ignore_reserve=False)`.
5. **`_limit_replaceable(card: Card, labelled: AgentType, ctx: Context) -> bool`.** Implements F§2 items 2, 4, 5 and F§4:
   - `_limit_stopped(labelled, ctx)`, **and**
   - `not isinstance(static_types(card, "impl", ctx.phase_types.get("impl", []), [labelled]), str)` (leaves a `Workflow` restriction that conflicts with `labelled` to `agentreports`, F§2 item 2), **and**
   - `_other_can_take_over(card, labelled, ctx, ignore_reserve=forcestart.ticked(card))` (when `Force start` is ticked, a reserved alternative counts as able to take over; F§4).
6. **`_replaceable(card: Card, labelled: AgentType, ctx: Context) -> bool`.** Returns `_reserve_replaceable(card, labelled, ctx) or _limit_replaceable(card, labelled, ctx)`. Keeping this name and signature preserves existing tests that wrap `dispatcher._replaceable` to inject a live board change between the snapshot and the locked recheck.

## 2. Step `_implementer_labels`, eligibility, and locking

**Implements F§2 items 1–3, F§3, F§4.** `_implementer_labels` keeps its position in `STEPS` (after `settings`, before `agent_reports`, `obsolete_instances`, and `dispatch`) so that a removed label never triggers a transient `agentreports` error and `dispatch` sees the freed card in the same cycle via `cycle.refresh()`.

For each open card in `project.cfg.lists["impl"]` in `cycle.snapshot.cards` (wrapping per-card Trello/state work in `try ... except KankanError as err:`, re-raising `Status.CONFIG_ERROR` so `cycle()` stops the dispatcher as usual, and otherwise logging `implementer_label_failed` with `card=card.id, error=err.message`, so a transient failure on one card does not abort the remaining cards or skip `cycle.refresh()`):

1. **Pre-lock filter (snapshot).**
   - Skip if `(record is not None and record.holder)` or `ctx.kind(card, record) != "task"`.
   - Read `labelled = label_types(card, ctx)`. Skip if `len(labelled) != 1`.
   - Compute `kept = labelled[0].name in serving and labelled[0].harness not in ctx.paused`.
   - If `kept`:
     - Call `if not _replaceable(card, labelled[0], ctx): continue`.
     - Compute `reserve_snap = _reserve_replaceable(card, labelled[0], ctx)`.
     - **Eligibility check (limit-only path, outside `project_lock`).** When `not reserve_snap`, the removal depends on the usage-limit / used-up rule, so F§2 item 3 applies before acquiring `project_lock` (respecting [workflow T§3.4](workflow_spec_technical.md#34-locks), which forbids extra Trello reads such as dependency fetches or comment threads under the lock):
       - Skip if `record is not None and (record.stage != "impl" or record.target_list is not None)` (matching `assign()`, which refuses cards with a pending transition or mismatched stage; `workflow.eligibility` does not check these), or if `normalization_reset.gated(project.refs, card.id)` (local ref check; unsettled normalization reset journal).
       - Skip if `inspector_publish.gated(project, card)`.
       - Build a lazy pre-lock context so cheap local rules (`HOLD`, missing description, invalid headings, invalid `integration:` label, open blocked merge, branch condition, overlaps, or an already-ticked `Revised plan accepted`) short-circuit before any Trello read:
         - `cached_comments: tuple[Comment, ...] = ()` and a memoizing closure `_comments(cid)` that reads `ctx.comments(cid)` only when rule 10 calls it, storing the result in `cached_comments`;
         - `pre_ctx = replace(ctx, comments=_comments, _deps={k: v for k, v in ctx._deps.items() if k != card.id})` with `pre_ctx._dep_evaluator = ctx._dep_evaluator` assigned after `replace()` (`_dep_evaluator` has `init=False`) and `pre_ctx._dep_evaluator` copied back to `ctx._dep_evaluator` after `workflow.eligibility(...)`, whether the card is eligible or not (`Context.dependency` creates the evaluator lazily on `pre_ctx`), so that the subsequent waiting cards share the same `deps.Evaluator`; `pre_ctx._branches` is likewise copied back to `ctx._branches` (`Context.branch_condition` creates the `BranchView` lazily on `pre_ctx`), so that the subsequent waiting cards share the same `BranchView` for their pre-lock checks, while `lock_ctx` in step 2 still reads a fresh one; omitting `card.id` from `_deps` makes rule 6 evaluate dependencies fresh once when reached, and on an `impl` task card returning `workflow.ELIGIBLE` guarantees `card.id in pre_ctx._deps`.
       - Skip if `workflow.eligibility(card, record, "impl", ctx.snapshot, pre_ctx) != workflow.ELIGIBLE`.
       - Save `dep_status = pre_ctx._deps[card.id]`, `decided = ctx.dependency_input(card, record)`, and `prechecked = True`.
     - When `not kept` (obsolete type or paused harness) or `reserve_snap` is true, skip the pre-lock eligibility check (`prechecked = False`): those existing rules prevail unconditionally on unheld cards without making extra Trello reads (F§4 bullet 1).

2. **Locked live recheck and removal (`with project_lock(project.paths):`).**
   - Read `fresh = project.board.card(card.id, LIVE)` (the single allowed Trello read under `project_lock`) and the card ref `value = project.refs.read(card_ref(card.id))` (`current = cards.Record.from_blob(value.meta) if value is not None else None`).
   - Skip if `fresh is None or fresh.closed or fresh.list_id != impl or (current is not None and current.holder) or ctx.kind(fresh, current) != "task"`.
   - Skip if `label_types(fresh, ctx) != labelled` (label already removed, replaced, or a second conflicting implementer label added since the snapshot).
   - If `kept`:
     - Skip if `not _replaceable(fresh, labelled[0], ctx)`.
     - Compute `reserve_now = _reserve_replaceable(fresh, labelled[0], ctx)`.
     - If `not reserve_now`:
       - The removal now depends on the usage-limit / used-up rule. Skip (defer to the next cycle) if `not prechecked` (for example, `reserve_snap` was true on the snapshot while `labelled` was also limit-stopped, and `Force start` was ticked before the live read).
       - Skip if `current is not None and (current.stage != "impl" or current.target_list is not None)`, `normalization_reset.gated(project.refs, fresh.id)`, `inspector_publish.gated(project, fresh)`, or `ctx.dependency_input(fresh, current) != decided` (catches `HOLD`, dependency attachment changes, description edits, label changes, or record stage/target/state/kind changes since the pre-lock check without extra Trello reads).
       - Build a lock-safe `lock_ctx` with `fresh` in `snapshot.cards`, `current` in `records`, `overlaps` recomputed locally via `workflow.overlaps` (zero Trello calls, matching `_fresh_context`), `comments=lambda _cid: cached_comments`, `_deps={**ctx._deps, card.id: dep_status}`, and `_branches=None`, and skip if `workflow.eligibility(fresh, current, "impl", lock_ctx.snapshot, lock_ctx) != workflow.ELIGIBLE` (catches checklist changes such as `Revised plan accepted` unticked or `skip affected files check` unticked on `fresh`, a newly appearing `record.plan` approval wait, or a newly dirty local branch/blocked worktree, making zero Trello calls).
   - Clear `implementer_type` on the card record in a ref transaction (`Verify(dispatcher_ref(), cycle.actor.ref_oid)` and `Update(card_ref(card.id), oid, value.oid)`) when `current is not None and value is not None and current.implementer_type is not None`; on failure log `implementer_label_kept` (`reason="record_changed"`) and skip, leaving the board label untouched.
   - Remove every label ID on `fresh` whose name in `ctx.snapshot.labels` maps through `labels.implementer_label_type` to `labelled[0].name` (both `impl: <type>` and legacy bare `<type>`).
   - Log `implementer_label_removed` with `card=card.id`, `type=labelled[0].name`, and `reason`:
     - `"not_serving"` when `labelled[0].name not in serving`;
     - `"paused"` when `labelled[0].harness in ctx.paused`;
     - `"reserved"` when `reserve_now`;
     - `"usage_limit"` when `_stalled(labelled[0], ctx) is not None or _check_limited(labelled[0], ctx)`;
     - `"used_up"` otherwise.
   - Append `(card.id, "implementer_label_removed")` to `cycle.report.unheld`. No card comment is posted.

3. **Cycle refresh.** Keep the existing `cycle.refresh()` at the end of `_implementer_labels` so `agent_reports` and `dispatch` see the updated snapshot and records in the same cycle.

## 3. Interaction with usage readings, `Force start`, and dispatch

- **No changes to `usage.py`, `forcestart.py`, `agentreports.py`, `choose_type`, `decide`, or `offered`.**
  - **Known 0% vs stale allowance on the labelled harness:** Under [harness-usage T§5](harness-usage_spec_technical.md#5-the-facts-of-a-cycle), `usage.allowance` returns `Allowance` with `used_up() == True` for any entry within `KEEP_SECONDS` (30 min) whose used-up window has not reset, and returns `None` when older than `KEEP_SECONDS` or unread; a window whose reset has passed yields `100.0` left. Therefore:
    - a usable 0% reading triggers `_known_used_up` in `_implementer_labels` immediately;
    - a stale >0% reading leaves `_known_used_up` false so `_implementer_labels` keeps the label, `dispatch` returns `READING_USAGE` and calls `usage.refresh`, `wait_next_cycle` wakes early when the reading ends, and the next cycle's `_implementer_labels` sees 0% and removes the label;
    - a passed reset clears `_known_used_up` (so the label stays) and triggers a background refresh via `_settings`'s `usage.refresh_due` (`tried < reset <= now`); when `tried_at` is also older than `FRESH_SECONDS` (120 s, the usual case for a used-up harness read on the 15-minute background cadence), `usage.view` marks it stale and `dispatch` waits on `READING_USAGE` before assigning; if `tried_at` is ≤ `FRESH_SECONDS` old, the reset window counts as 100% left per [harness-usage F§2](harness-usage_spec_functional.md#2-the-allowance-of-a-harness) and the labelled type takes the card while the background refresh runs;
    - a failed reading beyond `KEEP_SECONDS` or unsupported harness gives `None` so `_known_used_up` stays false.
  - **Stale or unknown alternative allowance:** `_known_used_up` is false for the alternative, so `_implementer_labels` removes the label; `dispatch` then runs `choose_type`, which reads a stale paid alternative (`READING_USAGE`) or assigns a free/fresh alternative in the same cycle. If the alternative's fresh reading later shows 0% left, the card waits without the removed label so whichever allowed harness resets first takes it.
  - **`Force start` offer:** When the labelled type is limit-stopped and the only alternative is reserved with `Force start` unticked, `_limit_replaceable` is false so the label stays; `offered` then runs with the label still present and returns `False`, so `Force start` is not offered (F§4). When `Force start` is already ticked, `_limit_replaceable` sets `ignore_reserve=True`, removes the label, and `decide`'s second pass assigns the busy or reserved alternative in the same cycle.

## 4. Known limits and error handling

- **Overlap staleness under the lock:** `lock_ctx` recomputes `workflow.overlaps` from `fresh` and `current` (like `_fresh_context` in `assign` and [hold-overlap T§2](hold-overlap_spec_technical.md#2-when-the-label-is-read)), catching changes on `fresh` itself (such as unticking `skip affected files check`) with zero Trello calls; other cards still come from `ctx.snapshot`, because [workflow T§3.4](workflow_spec_technical.md#34-locks) forbids reading other cards on Trello under `project_lock`. A change on another card that creates an overlap between the snapshot and the live read is caught on the next cycle (or at activation).
- **Board label-table staleness under the lock:** `label_types(fresh, ctx)` and `ctx.label_problems(fresh, current)` resolve label IDs through `ctx.snapshot.labels` (also per [workflow T§3.4](workflow_spec_technical.md#34-locks), which forbids a full snapshot read under `project_lock`). A brand-new implementer or `integration:` label created on the board and attached to `fresh` between the snapshot and the live read is therefore invisible until the next cycle.
- **Record plan changes between snapshot and live read:** `ctx.dependency_input` does not include `record.plan` (`revised`, `revised_approved`, `approval_requested_at`). If an approval wait newly appears between step 1 and step 2, `cached_comments` is `()`, so `workflow.eligibility` fails closed with `AWAITING_APPROVAL`; if `approval_requested_at` advances to a newer timestamp while step 1 already read comments for an earlier request, those cached comments precede the newer timestamp, so it likewise fails closed (unless `approval_requested_at` is `None`), and the next cycle decides.
- **Reserve-plus-limit race on a late `Force start` tick:** If a card is both reserve-replaceable and limit-stopped on the snapshot and `Force start` is ticked before the live read, the locked recheck defers removal by one cycle (`not prechecked`) so the next cycle can run the pre-lock eligibility check outside `project_lock`.
- **Trello or ref-transaction failure:** A `KankanError` on one card is logged (`implementer_label_failed`) and skipped so remaining cards and `cycle.refresh()` still run. If the ref transaction fails (`record_changed`), the label stays on Trello and the next cycle retries. If `remove_label` raises `KankanError` after `implementer_type` was cleared, the board label remains authoritative ([workflow T§8.1](workflow_spec_technical.md#81-the-implementer-label)) and the next cycle removes it.

## 5. Specification and documentation updates on implementation

- [workflow F§6.5](workflow_spec_functional.md#65-implementation-and-the-implementer-label) and [workflow T§8.1](workflow_spec_technical.md#81-the-implementer-label): note removal at a usage limit or used-up allowance and link here.
- [usage-reserve F§5](usage-reserve_spec_functional.md#5-what-the-reserve-does) and [usage-reserve T§6](usage-reserve_spec_technical.md#6-the-implementer-label): note the obstacle filter on replacement implementers and link here.
- [force-start F§3](force-start_spec_functional.md#3-when-the-user-ticks-it) and [force-start T§6](force-start_spec_technical.md#6-the-usage-reserve): clarify that a ticked `Force start` keeps the implementer label under a usage reserve alone, not under a usage limit or used-up allowance.
- [`docs/user-manual.md`](../docs/user-manual.md) (§4.1 usage allowances / §4.3 pausing and reserves): explain that an eligible unheld task card in `Implementation` loses its implementer label when a usage limit or used-up allowance stops the labelled type and another implementer can take over.
- [`aiknowledge/workflow.md`](../aiknowledge/workflow.md): note `_implementer_labels` freeing eligible waiting cards at usage limits / used-up allowances and its pre-lock eligibility check.
- Drop `(not implemented)` from the titles of `aispecs/limit-implementer-label_spec_functional.md` and `aispecs/limit-implementer-label_spec_technical.md`.
- Bump `kankan/VERSION` (patch version above the integration branch).

## 6. Test strategy

All tests run offline with the fake Trello board, virtual clock, and real local Git repository.

- **`tests/test_limit_implementer_label.py`** (new, reusing the fake board and cycle helpers):
  - Covers every acceptance test 1–16 of [limit-implementer-label F§5](limit-implementer-label_spec_functional.md#5-acceptance-tests).
  - Additional technical checks:
    - Snapshot record with `record.target_list` set or `record.stage != "impl"` keeps its label on the limit-only path (T§2).
    - `inspector_publish.gated` card keeps its label on the limit-only path (T§2).
    - Locked recheck races: `HOLD`, `do not use codex`, a second implementer label, or `Revised plan accepted` unticked between snapshot and live read keeps the label; reserve + limit with `Force start` ticked late defers one cycle cleanly without extra Trello calls under `project_lock`.
    - Pre-lock laziness: a card on `HOLD` makes no dependency or comment Trello read during `_implementer_labels`.
    - Per-card `KankanError` isolation: a transient error on one card logs `implementer_label_failed` and still frees a second card and refreshes the cycle.
    - `implementer_label_removed` audit log carries the expected `reason` (`not_serving`, `paused`, `reserved`, `usage_limit`, `used_up`).
- **`tests/test_acceptance_index.py`**: add `SECTIONS["limit-implementer-label"] = 5` and map tests 1–16 of `ACCEPTANCE["limit-implementer-label"]` to `tests/test_limit_implementer_label.py`.
- **Verification**: `.venv/bin/mypy` exits 0, targeted tests pass, full test suite passes, and `python3 -I kankan.tune/check-version.py kankan-agents` passes.
