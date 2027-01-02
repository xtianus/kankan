# Hold before implementation — technical specification (not implemented)

Implements [hold-before-implementation F](hold-before-implementation_spec_functional.md). Changes [workflow T§3.2](workflow_spec_technical.md#32-card-records) (a record field), [workflow T§4.3](workflow_spec_technical.md#43-checklists) (an item), [workflow T§5.1](workflow_spec_technical.md#51-stages-and-transitions) (a step of the transition), [workflow T§6](workflow_spec_technical.md#6-normalization) (leaving `Normalization`) and [workflow T§7.5](workflow_spec_technical.md#75-completion-and-dependencies) (completion with open dependencies).

## 1. The option

**Implements F§2.** `checklists.py` gets the constant `HOLD_BEFORE_IMPLEMENTATION = "hold before implementation"`, placed in `WORKFLOW_ITEMS` right after `skip analysis phase`. Everything that iterates this tuple follows without further code: the setting `workflow.hold-before-implementation` (`yes`, `no`, default `no`) in `tune.SETTINGS`, the question of `init.ask_workflow_defaults`, the items of `normalize.wanted_items` and `default_items`, and the documentation lines of `config.properties`. On a card that already has `Workflow`, `ensure_items` appends the item at the end of the checklist, as for every item added by a newer version; its place after `skip analysis phase` holds for a checklist kankan creates.

One predicate decides, for every caller: `workflow.hold_before_implementation(project, card, record) -> bool`. It is false for a question (`question` label on the card, or `record.kind == "question"`) and otherwise `checklists.option(card, HOLD_BEFORE_IMPLEMENTATION, project.settings)`. Callers pass the card they read live under the project lock.

Only the moves of §3 and §4 call it. Returns from `Review` and `Integration`, question routing (`Unheld._question_analysis`, `kankan question`), handoffs, `cards._follow` (a move by the user) and cards created in `Implementation` do not (F§5).

## 2. `HOLD` as a step of the transition

**Implements F§3 (arrival and recovery).** `cards.Record` gets the optional field `pending_hold: bool | None = None`, meaning "`HOLD` goes on the card before its pending move". It is written only together with `target_list`, by the same ref transaction that changes the stage and releases the holder. The record schema does not change: an absent field is `None`, and an older version ignores the key.

- **Order.** In `cards._complete`, when `pending_hold` is set and the card is not yet in `target_list`, `HOLD` is added (unless the card read has it) before `move_card`. A failure of that request is handled as a failed move: it is logged, the record stays pending, the move is not tried, and the error is returned, so convergence repeats it and counts it towards `CONVERGENCE_FAILURE_LIMIT`. A new fault point `v2_transition_after_hold` follows the request.
- **Already in `target_list`.** `HOLD` is not added. It went on before the move, so if it is missing there, the user has removed it.
- **End.** `_SETTLED` and `_settled_form` include `pending_hold`, so it is cleared when the record is confirmed, when a move by the user drops the pending move, and is ignored when a rerun is compared with a confirmed record.

Consequences for the other readers:

| Reader | Why it is right |
|---|---|
| dispatcher, `assign` | a record with `target_list` is never assigned; afterwards the live read under the lock sees `HOLD` and answers `hold` |
| launcher of the analyst, `board_check` | the transaction has already released the record when `HOLD` appears, and the record is compared before the label is looked at, so the analyst gets no suspension request |
| rerun of `kankan done` after a crash | `locked_card` skips the list and `HOLD` checks on a rerun. `agentcmds._complete` passes the first run's `pending_hold` in the record it compares, so a changed tick does not turn the rerun into a conflict |

## 3. Completion of the analysis

**Implements F§3 item 1.** In `unheld.complete_analysis`, after the summary comment, `hold` is the predicate of §1 on the live card. The card moves when `hold` is true or its dependencies are satisfied: `cards.transition` to `stage="impl"` with the holder fields released, and with `pending_hold=True` when `hold` is true. With `hold` true the evaluation of the dependencies is not used, so an open, faulty, pending or stale one does not delay the move. Otherwise nothing changes. This covers its three callers: `kankan done` (`agentcmds._complete`), the approval read by the launcher (`forward.approval`) and the one read by the dispatcher (`Unheld._approvals`).

`Unheld._completions`, which looks at the fully analysed cards of `Analysis` at each poll, applies the same rule: with `hold` true it makes the same transition before looking at the dependencies. This moves the cards already waiting when the option is turned on, by a tick or by the workflow default, and those analysed before the option existed.

In `Implementation`, no code changes: `workflow.eligibility` answers `hold` while the label is there and `dependency` afterwards, `assign` checks the dependencies before dispatch, and the unstarted card has no `claim_order`.

**Dependency comment.** The journal `dependency_waits` of the dispatcher is keyed by card. `_dependency_reports` retires an entry only after a live read shows that the card left the dependency gate or has no wait left; a completed analysis in `Analysis` and a card in `Implementation` are both in the gate. The entry therefore survives the move, and the release does not repeat the comment. If a crash leaves the move pending during a whole dispatch pass, the entry can be retired and the comment repeated once. This is accepted.

## 4. Leaving `Normalization`

**Implements F§3 item 2.** `normalize.route_normalized` decides `stage` as today. When `stage` is `impl` and the predicate of §1 is true, the release is journalled, because removing the `✅ ` prefix destroys the evidence that the user released the card, and a card there may have no record to hold a pending move.

1. Under the project lock, after the live eligibility check, the card's entry in `normalization.json` gets `"release": "impl"`, keeping `stay` and `commented`.
2. The `✅ ` prefix is removed.
3. With a record, `route_card` makes the transition with `pending_hold=True`. Without one, it adds `HOLD`, then moves the card; no record is created, as today.
4. The entry is forgotten.

Without `hold`, `route_normalized` writes no journal and behaves as today.

**Recovery.** In `Normalizer._one`, after the checks on the reset journal and the holder, an entry with `release` goes to `_resume_release` before the check on `HOLD`, which the card may already carry. Under the project lock, from a live read of the card and a fresh read of its record:

- card no longer in `Normalization`, closed or gone: the entry is forgotten and nothing is written;
- record with a `target_list`: left to convergence, which finishes the move; the entry goes when the card is seen elsewhere;
- otherwise: steps 2 to 4 are repeated. Each is idempotent: a missing prefix is left as it is, and a present label is not added again.

The stage and the decision to hold are the journalled ones, not read again, so a tick changed between the attempts has no effect. A Trello error leaves the entry for the next poll. Losing `normalization.json` in this window normalizes the card again, as [renormalize F§5](renormalize_spec_functional.md#5-limits) already says.

## 5. Board requirements

No Trello endpoint is added, and no new behaviour of the board is relied on: `add_label` and `move_card` are in use, and labels already have to survive a move between lists. [Kanban requirements](kanban_requirements.md) do not change. The docstring of `labels.clear_causes`, which says that kankan sets `HOLD` only when it normalizes a card, is corrected.

## 6. Test strategy

All tests use the Trello fake, without live calls. The acceptance index gets a section for this feature with the twelve numbers of F§6.

| Where | What |
|---|---|
| `test_checklists.py`, `test_tune_settings.py`, `test_init.py` | item order, setting key and default, the question of `init` |
| `test_transitions.py`, `test_convergence.py` | `HOLD` before the move; a crash at each of `v2_transition_after_tx`, `v2_transition_after_hold`, `v2_transition_after_move`; a failing label request leaves the card where it is and is retried; `HOLD` removed after the arrival is not restored; a move by the user drops `pending_hold` |
| `test_hold_before_implementation.py` (new) | the acceptance tests of F§6 through dispatcher cycles: completion by each route, the batch with a dependency and each order of release, late tick, late default, questions, returns, manual moves, comment and `🚦 ` after release |
| `test_agentcmds.py` | `kankan done` with the option and an open dependency; its rerun after a crash, also with the tick changed meanwhile |
| `test_normalize.py` | routing with and without a record, merge requests at top and bottom, an interruption after the journal, the prefix, the label and the move |

## 7. Known limitations

- A move pending through a whole dispatch pass can repeat the dependency comment once (§3).
- If the user moves the card to `Implementation` by hand in the moments between the decision and kankan's own move, the card counts as moved by the user and gets no `HOLD`.
