# Error on unavailable agents — technical specification

Implements [unavailable-agents F](unavailable-agents_spec_functional.md). Changes [agents T§6.2](workflowagents_spec_technical.md#62-the-dispatch-cycle) (one more report step) and adds a report to [agents T§6.3](workflowagents_spec_technical.md#63-choosing-a-type) rule 1. The choice of a type, the waiting reasons and the assignment do not change. The board calls are the ones the other card reports already use (label added and removed, comment looked up and posted, live card read), so [kanban_requirements.md](kanban_requirements.md) needs no change.

## 1. Deciding that a card is stuck

**Implements F§2.** The waiting reason cannot be the test: `choose_type` returns `UNAVAILABLE` (`workflow agent unavailable`) both when no configured type matches and when the matching ones are busy or not starting. The test is rule 1 alone, `dispatcher._allowed`, which ignores availability.

A new module `kankan/agentreports.py` holds the decision, the texts and the step's work; `dispatcher.py` keeps a thin step function. It imports `dispatcher` inside its functions, as `limit_reassign.other_types` does, to avoid an import cycle.

`stuck(card, phase, ctx)` returns `None` (not stuck), `UNKNOWN`, or a frozen dataclass `Stuck(case, phase, items, labels, configured)`:

1. `_allowed` returns a list or `NO_TYPE` → `None`. Integration has no items and no label rule, so it is never stuck.
2. `configured` is, for each harness of `boardsettings.serving(project, phase)` in its order, its type in `ctx.phase_types[phase]`, or the harness name marked as without a usable type when the type could not be resolved.
3. `items` are the names of the ticked [agent items](excluded-agents_spec_technical.md#2-reading-the-items) returned by `workflow.agent_items` that the comment names, as the table below says. `labels` are the card's label names whose type is in `dispatcher.label_types`, on `impl` cards that are not questions, otherwise empty.
4. `case` is the first that applies, in the order of the table of F§3, where `alone = static_types(card, phase, types, None)` is the result of the items without the label ([excluded-agents T§4](excluded-agents_spec_technical.md#4-the-report-of-a-stuck-card)):

| `case` | Condition | `items` |
|---|---|---|
| `items_conflict` | `alone == CONFLICT` | the `only use` items |
| `items_unavailable` | `alone == UNAVAILABLE`, and the card has `only use` items that by themselves accept none of the phase's types | the `only use` items |
| `items_excluded` | `alone == UNAVAILABLE` and the card has agent items (without them it only means that no type of the phase was resolved) | all the agent items |
| `labels_conflict` | more than one label type | all the agent items (in the key only) |
| `label_items` | `_allowed` gives `CONFLICT` | the items that do not accept the label's type |
| `label_unavailable` | `_allowed` gives `UNAVAILABLE` | all the agent items (in the key only) |

`UNKNOWN` protects from reporting on incomplete facts. `boardsettings.phase_types` leaves out, with a log entry, a serving harness whose type cannot be resolved (an unreadable adapter list, for example). When the case is `items_unavailable` or `label_unavailable` and a harness the `only use` items or the label name (any harness, when the card has neither) serves the phase without a resolved type, the card is neither reported nor cleared in this cycle. The same holds for `items_excluded` when a harness without a resolved type is named by no `do not use` item and, if the card has `only use` items, one of them names it or one of its types; an excluded harness is excluded whatever its type, so it never delays the report.

`Stuck.key` is `<phase>-<sha1[:8]>` over the case and the sorted items, label types and configured types. A changed order of the configured types is therefore not a new problem, while a changed type is (F§3 "One comment per problem").

## 2. The step

**Implements F§3 and F§4.** The step `agent_reports` runs between `implementer_labels` and `inspector`:

- after `settings`, so that it uses the values now in force;
- after `implementer_labels`, which runs right after `settings` and so uses the same values: it removes the label of a type that no longer serves the phase, also one replaced in this very cycle, so such a task card is not reported;
- before `inspector`, which follows the error reports;
- before `dispatch`, so that the `Error` of a card just fixed is removed before a launcher can set one of its own.

For each card of `_phase_cards`:

1. Skip a card whose record is `held`; it counts as not stuck.
2. Skip a card without a ticked agent item for its phase and, in `impl`, without a label that `labels.implementer_label_type` and `model_catalog.TYPE_PATTERN` read as a type. The labels of the other phases (`analysis: `, `review: `, `integ: `, [phase-labels T§1](phase-labels_spec_technical.md)) show who worked on the card and never restrict it. A skipped card counts as not stuck. When no card is left and nothing is recorded as reported, the step ends without building a context: `dispatcher.context` is only built here when needed.
3. Evaluate `stuck`. `None`: not stuck. `UNKNOWN`: left as it is.
4. Stuck and recorded as posted with the same key: nothing to do.
5. `inspector_publish.gated` (which `dispatcher.decide` checks first) or `workflow.eligibility` other than `ELIGIBLE`: nothing is posted now, and an earlier report is kept (F§3 "Other reasons come first", F§4 on `HOLD`).
6. Otherwise record the report as pending (§3), build the text with `normalize.notifying`, take the project lock and read the card live. If it is closed, left the list, has `HOLD`, or `stuck` on the live card gives another key, stop: the next cycle decides. Otherwise set the label as `_branch_reports` does: `labels.set_label` with cause `workflow_agents`, the comment and `inspector.no_agent("workflow_agents: <why>", phase)`, whose detail is the why sentence alone, without mentions or the fix; only `trello.comment_once` when `Error` is already there. Then mark the report as posted.

Every reported card that is no longer stuck, is held, or is no longer in a phase list is cleared: `labels.clear_label(project, card_id, error, "workflow_agents", store)`, which leaves an `Error` with another cause or none, then its entry is dropped.

A `KankanError` of one card is logged (`agent_report_failed` with the card and the message) and the step goes on with the next card. A pending or uncleared entry is retried in the next cycle. A successful report is logged as `agent_report_posted` with the card, phase and case.

## 3. The recorded reports

`DispatcherState` gains `agents_reported: dict[str, Any]` (default empty; older state files load without it): card ID → `{"key", "episode", "posted"}`.

`episode` is 8 random hex digits, drawn when an entry is created or its key changes, and written **before** the board is touched. The op-id of the comment is `agents-<cardId>-<episode>`. A crash or a failed answer between the post and `posted: true` thus finds the same comment again and never posts it twice, while a card that was cleared and is stuck again has a new episode and gets a new comment (F§3), which an op-id made from the key alone would suppress.

## 4. Texts

**Implements F§3.** In `messages.py`: `AGENTS_STUCK` (the frame, with `{phase}`, `{why}`, `{configured}`, `{fix}`) and one why/fix pair per case, in singular and plural where F§3 has both, for several ticked items and for both label forms of one type. The phase name comes from `messages.PHASE_NAMES`, the setting card's title from `boardconfig.TITLES`. Items, labels and types are quoted in backticks and joined by `, `.

## 5. Known limits

- An `Error` present for another reason when the card is reported is not taken over: once that reason ends and its owner removes the label, the card keeps only the comment. `label_reports` and `branch_reports` behave in the same way.
- An assigned card that its instance has not begun counts as held. When its items change, the activation recheck gives it back and the next cycle reports it.
- The live read checks `HOLD`, the list and the restrictions again, not the other eligibility rules: a dependency, overlap or approval wait that begins in that moment can be preceded by the report.
- While the type of a serving harness cannot be resolved, the configured types differ, so a card stuck because of another harness can get one more comment when that type disappears and one when it returns.
- A crash between adding the label and recording its cause leaves an `Error` that kankan does not remove, as for every label set with `labels.set_label`.

## 6. Test strategy

- `tests/test_agent_reports.py`, offline with the fake board, the fixtures of `tests/test_dispatcher_cycle.py` and `write_card_values` of `tests/test_choose_type.py`:
  - `stuck`: each case with its text, the precedence between cases, `None` for busy, limited, logged-out, unchecked and not-starting types and for an unserved phase, question cards without the label rule, `UNKNOWN` for an unresolved type, the key against order and type changes;
  - full cycles for the acceptance tests of F§5, including the other cards of the list being taken and `Error` leaving before the assignment;
  - a comment that fails after the label is set, and a crash after the post and before `posted`: one comment in the end; a failing card does not stop the next one;
  - a card corrected between the snapshot and the live read is not reported.
- `tests/test_dispatcher_cycle.py`: the expected order of the steps.
- `tests/test_acceptance_index.py`: the entries of F§5.
