# Cards on `HOLD` hold back no other card — technical specification (not implemented)

Implements [hold-overlap F](hold-overlap_spec_functional.md). Changes [workflow T§12.3](workflow_spec_technical.md#123-dispatch-rule), [workflow T§19.1](workflow_spec_technical.md#191-hold) and [overlap-wait T§1](overlap-wait_spec_technical.md#1-the-dispatch-rule-returns-the-shared-entries).

## 1. Held cards are left out of the overlap inputs

**Implements F§2, F§3.** `workflow.overlaps` is the only producer of overlap waits. It builds the `OverlapInput` list from two sources: the cards of `Implementation` in the board snapshot, and the stored records with a `claim_order` for every other card. The second source has no labels.

The function first collects the IDs of the snapshot's cards that carry the `HOLD` label (`cfg.labels["hold"]` in `label_ids`), in any list, and skips these cards in both loops. The snapshot contains the open cards of every list, so it answers for the record-only cards too. The consequences:

- A card on `HOLD` is never a blocker. Its record is not consulted, so a record still `held=active` makes no difference (F§2, an agent still suspending).
- A card on `HOLD` in `Implementation` is not computed as a waiter either. Its reason does not change: `workflow.eligibility` looks at overlaps last but one (rule 9), after returning `held` for a card with a holder, `reassigning` during a limit reassignment, and `hold` for any other card with the label.
- A record whose card is not in the snapshot (archived, deleted or moved to another board, before convergence removes the record) counts as not on `HOLD`: it keeps blocking, as today.
- The plan of a card on `HOLD` is not read, so an unreadable one is not logged as `overlap_files_unreadable` while the label is there.

`overlap.waits_for`, `OverlapInput` and `Wait` do not change: the next earliest claim becomes the blocker because the held card is absent from the input. No record, claim order, branch or plan is written.

"Not on `HOLD`" is not stored anywhere. The next call with a snapshot without the label computes the wait again from the unchanged `claim_order`.

## 2. When the label is read

**Implements F§2 (when the label counts), F§3 (work in progress).** No Trello read is added; [Kanban requirements](kanban_requirements.md) do not change. The three callers already have what they need:

| Caller | Snapshot used for the blockers | Effect |
|---|---|---|
| `dispatcher.context`, the dispatch step | the cycle's | a change of the label is seen by the first cycle that reads it |
| `dispatcher._fresh_context`, the recheck inside `assign` and after each assignment | the cycle's, with only the candidate card read live | a label changed on a blocker during the cycle counts at the next cycle |
| `activation.activate`, through `activation._context` | a live one taken at the activation | a blocker whose `HOLD` was removed after the assignment makes `recheck` return `overlaps <short>`: the card is given back with `release_unsent`, which clears the claim order that assignment gave |

Reading the blockers live under the project lock is excluded by [workflow T§3.4](workflow_spec_technical.md#34-locks). The remaining window is accepted: when `HOLD` is removed from the blocker after the activation's snapshot, both cards run, as in F§3.

An active task is never rechecked for overlaps, so nothing interrupts it. When it returns to `Implementation`, its later `claim_order` makes it wait.

## 3. The comment

**Implements F§4.** Only `messages.OVERLAP_WAIT` changes. `_overlap_reports` stays as it is: when the wait ends it drops the card from `overlap_reported`, and when the same blocker comes back `trello.comment_once` finds the earlier comment by its op-id `overlap-<cardId>-<short>`, which does not depend on the text. Comments with the earlier text are therefore recognized too.

## 4. Specification and documentation updates on implementation

- [workflow F§5.1](workflow_spec_functional.md#51-normalization) (cards in normalization), [F§8](workflow_spec_functional.md#8-implementation-order-and-overlapping-cards) (started cards, dispatch rule), [F§12](workflow_spec_functional.md#12-hold) (a row for overlapping cards) and [F§15](workflow_spec_functional.md#15-acceptance-tests) test 11: a started card on `HOLD` holds back no other card.
- [workflow T§12.3](workflow_spec_technical.md#123-dispatch-rule) and [T§19.1](workflow_spec_technical.md#191-hold): §1 and §2 above, in short, with a link here.
- [overlap-wait F§2](overlap-wait_spec_functional.md#2-the-comment-on-a-waiting-card): the text of the comment. [overlap-wait T§1](overlap-wait_spec_technical.md#1-the-dispatch-rule-returns-the-shared-entries): the inputs leave out cards on `HOLD`.
- The user manual, in the paragraphs on `HOLD` and on overlapping cards.
- `aiknowledge/workflow.md`, in the entry on `dispatcher` and `overlap`.
- The mark "(not implemented)" is dropped from the titles of this pair.

## 5. Tests

All with the fake Trello and a real Git repository. None needs a live board.

- `tests/test_dispatcher_crash.py`: a held blocker in each workflow list, `Implementation` and outside it, no longer appears in the overlaps, and does again once the label is removed, with its record unchanged (F§6 tests 1, 2 and 7); full cycles with a holder still active (test 3), with a second blocker (test 4) and with no free implementer (test 5); the text of the comment (test 9).
- `tests/test_launcher_activation.py`: an assignment made while the blocker was on `HOLD` is given back when the label is removed before the activation; activated with the label still there, it stays active after the label is removed, and once released with its claim order it waits for the blocker (F§3, F§6 test 6).
- `tests/test_eligibility.py`: a dependency on `HOLD` still gives `dependency` (test 8).
- `tests/test_overlap.py` is unchanged: the pure rule does not change.
