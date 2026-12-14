# Review report numbers of a reopened card — technical specification (not implemented)

Implements [review numbering F](review-numbering_spec_functional.md). It builds on the limit of 4 reports per cycle of card `HYmokkWB` ([review loops T§1](review-loops_spec_technical.md#1-review-transition), `agentcmds.REVIEW_CYCLE_LIMIT`), which is integrated first.

## 1. Cause

`kankan changes` names the report `review_<review_seq + 1>.md` and skips the upload when kankan already has an attachment of that name on the card (`agentcmds._own_uploads`), so that a repeat after a crash uploads nothing twice ([workflow T§9](v0.2/workflow_spec_technical.md#9-review-phase)). `review_seq` and `review_cycle` live in the card record ([workflow T§3.2](v0.2/workflow_spec_technical.md#32-card-records)), and the record is deleted when the card reaches `Done`, by kankan's transition (`cards._complete`, `closing`) or by the user's move (`cards._follow`), and when it leaves the workflow or is archived. The record created when the card comes back (`dispatcher.assign`, `cards.transition` without an expected record) starts with `review_seq = 0`: the next report is `review_1.md`, found by name, and not uploaded.

A user move from `Integration` to `Implementation` or `Review` reaches `cards._follow`, which resets `review_cycle` only when the card leaves `Blocked` ([workflow T§13.3](v0.2/workflow_spec_technical.md#133-leaving-blocked)).

## 2. The number seeded at review activation

Implements [review numbering F§2](review-numbering_spec_functional.md#2-report-numbers).

- A helper `activation.highest_review(project, card) -> int` returns the highest `<n>` of the card's attachments that kankan uploaded (`is_upload` and `member_id` equal to `notify.kankan_member_id(project)`, as in `agentcmds._own_uploads`) whose `file_name` or `name` matches `^review_(\d+)\.md$`; 0 without any. The regex moves from `agentcmds._REVIEW_NAME` to `activation.REVIEW_NAME`, and `agentcmds._reviews` uses it from there (`agentcmds` already imports `activation`).
- `activation.activate`, under the project lock and from the live read `fresh` it already makes, adds `review_seq = highest_review(project, fresh)` to the record's activation changes when the phase is `review` and that number is higher than `record.review_seq`, whatever the record's kind: a merge request whose `skip review phase` is unticked is reviewed too. The value is written in the same ref transaction that sets `held=active`, so no extra write and no extra Trello read are needed: the live card read (C1) already carries the attachments.
- `agentcmds.changes` is unchanged: `n = review_seq + 1`. Its retry guarantee stays as it is. A reviewer interrupted after the upload and before the transition repeats `changes` on the same active record (activation runs once per assignment, from `held=assigned`, `activation._mine`), so it computes the same `n` and finds the attachment by name. A reviewer released in between leaves its attached report behind; the next reviewer's activation counts it, and the new report takes the next number.
- A card whose record already has a stale `review_seq` (such as "BoardReader optimization") is corrected at its next review activation.

Activation is the only place where a reviewer gets a card ([agents T§6.4](v0.2/workflowagents_spec_technical.md#64-assignment)); the number is seeded there rather than where records are created, because records are created in several places (`dispatcher.assign`, `cards.transition` from `Normalization`) and the review phase is the only reader of `review_seq`.

### 2.1 Limitations

These cases need a person to edit kankan's attachments by hand or a race of a few seconds. They are accepted:

- `review_seq` is never lowered: a report deleted by hand after it was counted leaves its number unused, which [review numbering F§2](review-numbering_spec_functional.md#2-report-numbers) allows ("may reuse").
- A reviewer released after its upload and before the transition leaves its report attached but not counted in the cycle; the next reviewer's report takes the next number. Before this change, the next reviewer's report was lost instead.
- A card archived and restored, or moved to `Done` and back, between two observations of convergence keeps its record and its cycle; its numbers stay right.

## 3. The cycle reset on a move from `Integration`

Implements [review numbering F§3](review-numbering_spec_functional.md#3-a-new-review-cycle).

- In `cards._follow`, when `record.stage == "integration"` and the destination is `impl` or `review`, the changes include `review_cycle = 0`; `test_failures` is kept. `_follow` runs only for a move by the user: kankan's own moves finish through `_finish_pending` (the record carries `target_list`), so the test-failure move from `Integration` to `Implementation` never resets the cycle.
- A card coming back from `Done`, from outside the workflow or from the archive gets a new record, whose counters start at 0: no change is needed there.
- A move between `Implementation` and `Review`, and a move from `Integration` to `Analysis` or `Normalization`, keep the cycle.
- When convergence drops a pending kankan move that the user overtook, `_follow` sees the pending move's destination as `record.stage`: a user move made in the few seconds of a kankan move from `Review` to `Integration` can reset the cycle, and one made during a move from `Integration` to `Implementation` can keep it. The same holds for the existing reset on leaving `Blocked`; it is accepted.

## 4. The last report of a reopened card

Implements [review numbering F§4](review-numbering_spec_functional.md#4-the-last-report-of-a-reopened-card). No code change: the task's `reviews` list keeps the earlier reports ([skills T§6](v0.2/workflowskills_spec_technical.md#6-the-task)), and the implementer already judges the newest entry whose `outcome_posted` is false. The default `kankan-implementation` skill's sentence "The fourth report of a cycle goes to integration unjudged and has no outcome comment" gains "unless the user moves the card back to `Implementation`: then judge it like any other report". The skill is packaged, so `kankan/VERSION` is incremented.

## 5. Board requirements

None changes: the attachments come with the card read that activation already makes, and the upload, attachment list and moves are those of [workflow T§9](v0.2/workflow_spec_technical.md#9-review-phase). `aispecs/kanban_requirements.md` is unchanged.

## 6. Changes to the current specification

- [workflow T§3.2](v0.2/workflow_spec_technical.md#32-card-records): `review_seq` survives every stage of a record, and a new record gets it at its first review activation from kankan's own `review_<n>.md` attachments (§2); `review_cycle` is also reset by a user move from `Integration` to `Implementation` or `Review` (§3).
- [workflow T§9](v0.2/workflow_spec_technical.md#9-review-phase): `n = review_seq + 1`, `review_seq` having been raised at activation to the highest number attached by kankan.
- [workflow T§19.2](v0.2/workflow_spec_technical.md#192-convergence): the cycle reset of §3.
- [skills T§4.3](v0.2/workflowskills_spec_technical.md#43-kankan-implementation) and the default skill: §4.

## 7. Test strategy

- `tests/test_launcher_activation.py`: activation of a review on a card with kankan's `review_1.md` to `review_4.md` and a record with `review_seq = 0` writes `review_seq = 4`, also for a merge request; a person's `review_9.md` is not counted; a higher `review_seq` is kept; an implementation activation leaves `review_seq` unchanged.
- `tests/test_agentcmds.py`, on the fake board and through the real moves: a card with four kankan reports moved to `Done` (convergence deletes the record), moved back to `Implementation`, then to `Review`, assigned and activated: `kankan changes` attaches `review_5.md` with the header `# Review 5 by …` and moves the card to the top of `Implementation`; the task lists `review_1.md` to `review_5.md` in order, `review_5.md` with `outcome_posted` false (functional test 1); three more reports end the cycle at `review_8.md`, bottom of `Integration`, with the limit comment (functional test 2); the same after archive and restore (functional test 7); a person's `review_2.md` beside kankan's `review_1.md`: kankan attaches its own `review_2.md` and the person's is kept (functional test 5); the repeat after an upload without transition attaches nothing more, completes the move with `review_cycle` 1, and the next report is `review_3.md` (functional test 8).
- `tests/test_integrate.py` or `tests/test_agentcmds.py`: a test failure after a reopening from `Done` is counted `1/3`; after a user move from `Integration` with two earlier failures, `3/3` and `Blocked` (functional test 4).
- `tests/test_convergence.py`: a user move from `Integration` to `Implementation` and to `Review` resets `review_cycle` and keeps `test_failures` and `review_seq` (functional tests 3 and 4); a move from `Review` to `Implementation` keeps `review_cycle` (functional test 6); a kankan transition from `Integration` to `Implementation` (`tests-failed`) keeps it.
- `tests/test_skill_texts.py`: a new assertion that the implementation skill tells the implementer to judge the last report of a cycle when the user moved the card back to `Implementation` (§4).
- Type-check with `.venv/bin/mypy`; run the focused test files of the card's workflow.
