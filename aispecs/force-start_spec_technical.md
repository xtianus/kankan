# Force start — technical specification

Implements [force-start F](force-start_spec_functional.md). Changes [agents T§6.2](workflowagents_spec_technical.md#62-the-dispatch-cycle) (one more step), [agents T§6.3](workflowagents_spec_technical.md#63-choosing-a-type) (a second pass over the types) and [agents T§6.4](workflowagents_spec_technical.md#64-assignment) (one more after-lock step). It adds no setting, no command and no field to a card record or a state file: the item on the card is the whole state. The board calls are those of `Stop test suite` and `Question done` (live card read, checklist and item created, item deleted), so the feature needs no new endpoint. [kanban_requirements.md](kanban_requirements.md) names the items each capability is used for, so C7 (the checklist created for an offer) and C8 (the item added and deleted) get this one too.

## 1. Overview

| Part | Where |
|---|---|
| The item's name, `FORCE_START = "Force start"` | `kankan/checklists.py` |
| Which limits a tick ignores in each phase, reading and deleting the item, the dispatcher step | new module `kankan/forcestart.py`, which does not import `dispatcher` |
| The second pass, the offer test, the observation of the walk | `kankan/dispatcher.py` |
| Deleting the item when an agent starts the card | `kankan/activation.py` |

`forcestart.IGNORED` maps each phase to a `frozenset` of the limits that a tick ignores there. The limits are `SLOTS` (the limits on agents) and `RESERVE` (the usage reserve, [§6](#6-the-usage-reserve)): `{SLOTS, RESERVE}` in `analysis`, `impl` and `review`, `{RESERVE}` in `integration`. A phase with an empty set would have no second pass and no offer.

## 2. Choosing the type of a forced card

**Implements F§3.**

`_takers`, `roomy_types`, `stale_for`, `_usage_entries` and `choose_type` take one more parameter, `ignored: frozenset[str] = frozenset()`. With `SLOTS` in it, `_takers` skips two checks:
- a type whose harness has a `working` instance in the phase is a taker (rule 2, `BUSY`);
- the filter by room is not applied (rule 3, `MAX_REACHED`).

With `RESERVE` in it, `_takers` does not leave out the types whose harness holds a reserve, and `choose_type` does not give the reason of the reserve when every type left is used up.

Everything else stays in force and in its order: the agent items, the implementer label, the pauses, the login, the model checks, the cost, instances that are not starting or `limited`, and then the usage allowances and the preferences of `choose_type`.

`decide` returns a `Decision` (a `NamedTuple`) instead of the bare type or reason:

| Field | Meaning |
|---|---|
| `result` | the type that takes the card, or the reason it waits, as today |
| `eligible` | false when the reason comes from `inspector_publish.gated` or `workflow.eligibility`, before the types are looked at |
| `ignored` | the limits ignored by the pass that gave `result`; empty for the regular pass |

For an eligible card:

1. Regular pass: `choose_type(card, phase, ctx)`. Its result is final when it is a type or `READING_USAGE`, when `IGNORED[phase]` is empty, or when the card's item is not ticked.
2. Otherwise the second pass, `choose_type(card, phase, ctx, IGNORED[phase])`, gives the result, type or reason. A reason of this pass is what keeps the card waiting apart from what the tick ignores (F§5), and it is the one recorded for `kankan status`.

`READING_USAGE` ends the first pass because a type with room exists and may still take the card (F§3 "A free slot comes first").

The item counts as ticked when any item named `Force start`, in any checklist named `User Commands` of the card, is complete (`forcestart.ticked`).

**The callers.**
- `dispatch` passes `decision.ignored` to `stale_for`. Without it the harness of a busy type would never be read, and a forced card would wait with `reading harness usage` for ever.
- `assign` calls `decide` on its live read under the project lock, as today. A tick removed since the snapshot therefore gives a reason, and the card is skipped (F§3 "Unticking"). `_usage_entries` gets the `ignored` of that decision.
- The `assigned` log event gets the field `forced`, true when `ignored` is not empty, that is when the second pass gave the type.
- `fall_back`, `limit_reassign` and `agentreports` use rule 1 only and do not change. `activation.recheck` does not look at slots or reserves, so a forced assignment activates like any other.

**The instance.** `assign` still prefers an idle instance of the type and otherwise creates the next name, whatever the maximum. Nothing else reads the maximum when an instance starts. From then on the instance counts in rules 2 and 3 for the other cards, and [idle management](workflowagents_spec_technical.md#66-idle-instances) closes it: `_obsolete` stops idle instances beyond the maximum, `_idle` those beyond one of a type. Neither changes.

Each assignment is followed by a fresh context, as today, so two ticked cards of one walk each get an instance, and the overlap and claim order rules see the first when they judge the second.

## 3. When the item is offered

**Implements F§2.** `dispatcher.offered(card, phase, ctx, decision)` is true when all of these hold:

1. `decision.eligible`, and `decision.result` is a reason other than `READING_USAGE`;
2. `IGNORED[phase]` is not empty;
3. `roomy_types(card, phase, ctx, IGNORED[phase])` has a type that is free, or whose harness is not used up in `ctx.usage.allowances`. A harness without a known allowance counts as available.

A type found by 3 was not among the types of the regular pass, or that pass would have given it the card or answered `READING_USAGE`. So only an ignored limit kept it out.

The waiting reason cannot be the test. `_takers` answers `harness logged out` when one harness is logged out and another is only busy, and `workflow agent unavailable` when the card has ticked agent items and the accepted types are busy. Both cards get the item (F§7 tests 7 and 8).

**The observation.** `dispatch` fills a `forcestart.Watch`, kept in `CycleReport.force_watch`, as it does with `DependencyWatch`. For each card of the walk that is not held:

| The walk found | Recorded as |
|---|---|
| `offered` | `offers` |
| any other reason except `READING_USAGE` | `others` |
| `READING_USAGE`, or a type, whether or not the assignment then succeeded | nothing: the item is left as it is in this cycle |

## 4. The step `force_start`

**Implements F§2 and F§4.** It runs after `dependency_reports` and before `reserve_reports` and `idle`. Like `_dependency_reports`, it does nothing when `dispatch` is in the cycle's errors or when the dispatcher's lease is no longer its own. It works on the snapshot and the records the `dispatch` step read, and does two things.

**Adding.** For each card of `offers` without the item, `checklists.ensure_items(board, card, USER_COMMANDS, [(FORCE_START, False)], accept)` reads the card live, creates the checklist above `Workflow` when it is missing, and never changes a tick. `accept` judges that same live read, the one the writes start from: nothing is written when the card is gone, closed, in another list or on `HOLD`, and the next cycle decides.

**Deleting.** For each open card of the snapshot that has the item and is no control card, the first row that applies:

| Card | Items deleted |
|---|---|
| in none of the four phase lists | all |
| its record is `held=active` | all |
| its record is `held=assigned` | none: the launcher deletes them when it starts the card ([§5](#5-when-an-agent-starts-the-card)), and a card given back keeps its tick |
| in `others` | the unticked ones |
| anything else | none |

Before deleting, the card is read live. Nothing is deleted when it is gone or closed, or when it has moved between the phase lists and the other lists since the snapshot. The items and their ticks are those of the live card, so a tick made after the snapshot is kept. `delete_check_item` accepts an item already gone. The checklist is left.

A `KankanError` of one card is logged as `force_start_failed`, with the card and the message, and the step goes on. No retry is recorded: the next cycle compares the board with the facts again. Additions and deletions are logged as `force_start_offered` and `force_start_removed`.

A card moved by the user from one phase to another is judged by the walk of its new phase, where `IGNORED` of that phase applies. The dispatcher's own moves work in the same way.

## 5. When an agent starts the card

**Implements F§4, first case.** `activation.AFTER_LOCK_STEPS` gets a fourth step, `force_start`, after `claim`. `activate` lists it only when the live card it read under the lock has the item, so the other tasks are unchanged. `finish` runs `forcestart.clear(project, card_id)`, which reads the card live and deletes every item of that name.

It follows the rules of the other steps: a Trello failure leaves it in the task's `after_lock`, the launcher tries again at its board checks and after a restart, and it does not depend on `claim`. A restart without a trace of the steps does not list it, because the dispatcher's step deletes the item of an `active` card anyway. That step also covers an item added by hand while the agent works.

An assignment that ends before the activation (`release_unsent`: the card is no longer eligible, its branch cannot be prepared, the agent does not start) never reaches this step, so the tick stays.

## 6. The usage reserve

**Implements F§1 "The usage reserve".**

- `forcestart.RESERVE` is in `IGNORED` of all four phases. `Integration` thus has `{RESERVE}`: its second pass keeps rules 2 and 3, which is the whole rule of F§2 and F§3 for that phase.
- `_takers` does not leave out the types whose harness holds a reserve when `RESERVE` is in `ignored`, and `choose_type` does not give the reason of the reserve ([usage-reserve T§8](usage-reserve_spec_technical.md#8-force-start)).
- **`Integration`:** when a slot and a reserve are both missing, `roomy_types` with `{RESERVE}` is empty, so the card is not offered the item (F§7 test 26).
- The rule that removes the implementer label of a reserved harness (`_reserve_replaceable`) skips a card whose item is ticked (F§3). The rule for a usage limit or a used-up allowance (`_limit_replaceable`) does not skip it, and on a ticked card counts a reserved type as able to take over ([limit-implementer-label T§1](limit-implementer-label_spec_technical.md#1-predicates-in-kankandispatcherpy)).
- Teammates and partners never read `IGNORED`, so the reserve stays in force for them.
- **The reserve's comment** mentions `Force start` only on a card that has the item. `reserve_reports` runs after `force_start` and reads the card live just before it posts. A look at the snapshot would leave the sentence out of every first comment, and would name an item the user has just deleted.

## 7. Known limits

- A tick is used up when the activation succeeds. If the task then ends before its prompt was delivered (`Launcher.give_back`: a stop of kankan, or `HOLD`, a move or the `question` label in those seconds, or a Devin prompt withdrawn for one of these reasons), the card goes back after its "started" comment and without its tick, and gets a new unticked item if it waits again. F§4 gives the tick back only when the agent could not begin the card. Restoring it here would need a field in the card record for a case that lasts seconds.
- A tick made on an unticked item between the live read and its deletion is lost with it. The user ticks the item that appears later.
- An offer is judged at the card's turn in the walk. A slot taken or freed later in the same cycle is seen in the next one.

## 8. Test strategy

All offline, with the fake board and the fixtures already in these files.

- `tests/test_choose_type.py`: the second pass for a busy harness, for a reached maximum and for both; every rule that must still hold in it (agent items, implementer label, pause, login, model check, cost, not starting, `limited`, used up), with its reason; the regular pass first, in review also against a more independent busy type; `READING_USAGE` of either pass and `stale_for` after each; in `Integration`, a tick that gets past a reserve but never past a working integrator or the maximum. For `offered`: one row for each case of F§2, including the two in which the waiting reason hides a busy type, and an unknown and a used-up allowance.
- `tests/test_force_start.py` (new), full cycles: the item appears in the cycle in which the card waits, with and without the checklist, for the three kinds of card; the tick starts a second instance beyond the maximum; two ticked cards of one walk, without and with common files; a tick removed between the snapshot and the assignment; each row of the table of [§4](#4-the-step-force_start); a tick made between the snapshot and the live read is kept; a card moved, archived or put on `HOLD` between the snapshot and the offer gets nothing; a Trello error on one card does not stop the next, and the next cycle completes the work; nothing is touched when `dispatch` failed or while usage is being read; the extra instance is stopped once idle.
- `tests/test_launcher_activation.py`: the item, ticked or not, goes at the activation; a failed deletion stays in `after_lock` and `finish` completes it; a card without the item has the same steps as before; a refused activation keeps the tick.
- `tests/test_dispatcher_cycle.py`: the order of the steps. There and in `tests/test_eligibility.py`, the callers of `decide` read `.result`.
- `tests/test_status.py`: the reason shown for a ticked card that still waits.
- `tests/test_acceptance_index.py`: the entries of F§7. The index requires every number.
