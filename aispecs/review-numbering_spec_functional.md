# Review report numbers of a reopened card — functional specification (not implemented)

A card the user takes back from `Done` or `Integration` for more fixes keeps numbering its review reports after the ones already attached, and gets a new review cycle of 4 reports.

It builds on the limit of 4 reports per review cycle set by card `HYmokkWB` ([review loops F§1](review-loops_spec_functional.md#1-review-routing)), which is integrated first: "last report of a cycle" below means its fourth report.

## 1. Problem

A reviewer that finds problems hands its report to kankan, which attaches it as `review_<n>.md`, `<n>` being one more than the highest review number attached ([workflow F§6.6](v0.2/workflow_spec_functional.md#66-review)). After the last report of a cycle the card goes to `Integration` and then to `Done`.

When the user then moves the card back to `Implementation` to have the last report fixed, and the card comes back to `Review`, the next report is numbered from 1 again. kankan finds a `review_1.md` already attached, takes it for the new report and attaches nothing: the new report is lost, the task of the next implementer lists only the old reports, and the outcome of the first report counts as already posted. This happened on the card "BoardReader optimization".

The same card moved back from `Integration` instead of `Done` keeps the numbers, but its review cycle is still full: the next report sends it straight to `Integration` again, unjudged.

## 2. Report numbers

Every report kankan attaches to a card is numbered one more than the highest `review_<n>.md` attached by kankan to that card, whatever happened to the card in between: closed in `Done`, moved to another list or out of the board's workflow and back, archived and restored, moved out of `Blocked`. The first report of a card is `review_1.md`.

- The reports already attached are kept unchanged: kankan neither renames nor removes them, and the implementer's task still lists them, oldest first, with whether their outcome was posted ([skills F§3.3](v0.2/workflowskills_spec_functional.md#33-kankan-implementation)).
- A `review_<n>.md` attached by a person, not by kankan, is not counted and is never replaced.
- A report kankan attached and that the user deleted is not counted: the next report may reuse its number.
- A report handed to kankan is attached once and counted once in its cycle, also when kankan is interrupted while attaching it or moving the card and the reviewer repeats the hand-over: the repeat attaches nothing more and finishes the move.

## 3. A new review cycle

The review cycle counts the reports attached since the cycle started; its fourth report sends the card to `Integration` without fixes ([review loops F§1](review-loops_spec_functional.md#1-review-routing)). A cycle starts when the card first enters the workflow, and again when the user:
- moves the card out of `Blocked` ([workflow F§9.5](v0.2/workflow_spec_functional.md#95-blocked-cards)), as today;
- moves the card from `Integration` to `Implementation` or `Review`;
- moves the card from `Done` or from a list outside the workflow back into the workflow, or restores it from the archive into a list of the workflow.

The test counter ([workflow F§6.7](v0.2/workflow_spec_functional.md#67-integration)) starts again when the user moves the card out of `Blocked`, as today, and when the card comes back from `Done`, from outside the workflow or from the archive; a move from `Integration` keeps it.

A move between `Implementation` and `Review` does not start a new cycle.

## 4. The last report of a reopened card

The fourth report of a cycle goes to `Integration` unjudged. When the user moves the card back to `Implementation`, the implementer finds that report not yet judged: it judges and fixes it like any report and posts its outcome comment ([skills F§4.1](v0.2/workflowskills_spec_functional.md#41-review-outcomes)) before declaring the card done.

## 5. Example

A card got `review_1.md` to `review_4.md`, went to `Integration` and was integrated into `Done`. The user moves it to `Implementation` to have `review_4.md` fixed. The implementer judges `review_4.md`, fixes it and posts "Review outcome: review_4.md by …". The card goes to `Review`, whose reviewer finds new problems: kankan attaches `review_5.md`, headed `# Review 5 by <type> (<model>)`, and moves the card to `Implementation`, the first report of the new cycle. The new cycle ends with `review_8.md` at the latest.

## 6. Changes to the current specification

- [workflow F§6.6](v0.2/workflow_spec_functional.md#66-review), last paragraph: the review counter also starts again when the user takes the card back from `Integration` or `Done` (§3), and the report numbers keep growing across every such reset (§2).
- [workflow F§6.6](v0.2/workflow_spec_functional.md#66-review) and [review loops F§1](review-loops_spec_functional.md#1-review-routing), the last report of a cycle: it is the fourth of the current cycle whatever its number; `review_4.md` is only the example of a card that has had one cycle. It has no outcome comment unless the user takes the card back to `Implementation` (§4).
- [workflow F§6.7](v0.2/workflow_spec_functional.md#67-integration), last sentence: the counters are also reset by the moves of §3, the test counter not by a move from `Integration`.
- [workflow F§13.1](v0.2/workflow_spec_functional.md#131-cards-moved-by-the-user): a card restored or moved back after leaving the workflow is a new card except for its report numbers.
- [workflow F§15](v0.2/workflow_spec_functional.md#15-acceptance-tests), test 34 and [review loops F§3](review-loops_spec_functional.md#3-acceptance-tests), test 2: the report never fixed is the fourth of a cycle, not necessarily `review_4.md`, and it gets an outcome comment when the user takes the card back to `Implementation` (§4).
- [skills F§3.3](v0.2/workflowskills_spec_functional.md#33-kankan-implementation) and [skills F§4.1](v0.2/workflowskills_spec_functional.md#41-review-outcomes): "the fourth report of a cycle has no outcome comment" holds only while the card is not taken back to `Implementation` (§4).

## 7. Acceptance tests

1. A card with `review_1.md` to `review_4.md` attached by kankan, moved by the user from `Done` to `Implementation` and then reviewed with problems, first has `review_4.md` judged by the implementer, who posts "Review outcome: review_4.md by …"; the next review with problems attaches `review_5.md` with the header `# Review 5 by …`, and the card goes to the top of `Implementation`; the implementer's task lists the five reports, the newest last and not yet judged.
2. The same card gets `review_6.md`, `review_7.md` and `review_8.md` from the next three reviews with problems; `review_8.md` ends the cycle and the card goes to the bottom of `Integration`.
3. A card in `Integration` after its fourth report, moved by the user to `Implementation`, gets `review_5.md` from the next review with problems and goes to `Implementation`, not to `Integration`.
4. A card moved from `Done` to `Implementation` with the tests failed twice in its earlier stay has its next test failure counted `1/3`; a card moved from `Integration` to `Implementation` after two test failures has its next one counted `3/3` and goes to `Blocked`.
5. A card whose `review_2.md` was attached by a person and whose kankan reports stop at `review_1.md` gets `review_2.md` from kankan beside the person's file, and the person's file is kept.
6. A card moved from `Review` to `Implementation` by the user keeps its review cycle: its fourth report of the cycle still sends it to `Integration`.
7. A card with `review_1.md` to `review_4.md` that the user archives and restores into `Review` gets `review_5.md` from the next review with problems, the first report of a new cycle.
8. A reviewer interrupted after kankan attached its `review_2.md` and before the card moved repeats the hand-over: the card keeps one `review_2.md`, moves to `Implementation`, and the next report is `review_3.md`.

## 8. Out of scope

- Recovering a report lost on a card already affected, such as "BoardReader optimization": once the fix is installed, the user moves the card back to `Review` to have it reviewed again, and the new report gets the next free number.
- Renaming or removing earlier reports.
- Reports renamed or deleted by hand: kankan numbers from the reports of its own still attached under their names. A deleted report's number can be reused, and an outcome comment left for the deleted report then makes the new one look judged.
- Changing the maximum of 4 reports per cycle or of 3 test failures.
