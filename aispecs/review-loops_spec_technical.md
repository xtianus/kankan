# Three review loops — technical specification (not implemented)

## 1. Review transition

Implements [review loops F§1](review-loops_spec_functional.md#1-review-routing) and supersedes the review threshold in [workflow T§5.1](v0.2/workflow_spec_technical.md#51-stages-and-transitions), [workflow T§9](v0.2/workflow_spec_technical.md#9-review-phase) and [operations T§8](v0.2/workflowops_spec_technical.md#8-errors-and-recovery).

In `agentcmds.changes`, compare the incremented `review_cycle` against a fixed limit of four using the existing greater-than-or-equal comparison. Pass the same limit to `messages.REVIEW_CYCLE_MAX` when formatting the transition comment. Use the existing review transition for attachment upload, card positioning, release and comment delivery. A retry continues to find the kankan-owned attachment by name and uses the existing transition recovery.

Use the stored `review_cycle` for in-progress cards. Continue generating attachment names from `review_seq + 1`. The two fields retain their existing formats and reset behavior, so the change needs no record or board migration. `agentcmds.review_done` continues to use the clean-review transition. This rule uses the existing board operations for attachments, comments and moves.

## 2. Bundled guidance

Update the limit in the default `kankan-implementation` skill's outcome guidance. Keep the existing outcome format and the instructions for judging a report that sends a card back for fixes. This implements the review outcome behavior in [review loops F§1](review-loops_spec_functional.md#1-review-routing) and supersedes the cutoff in [skills F§4.1](v0.2/workflowskills_spec_functional.md#41-review-outcomes).

## 3. Regression coverage

Extend the fake-board command test to cover the full boundary in [review loops F§3](review-loops_spec_functional.md#3-acceptance-tests). Check the destination, list position, counters, attachment name and header, and the absence or presence of the exact limit comment. Cover a clean review after three findings and a cycle starting with a nonzero attachment sequence. Use the existing convergence test to verify that leaving `Blocked` produces that counter state, and the existing skill tests to cover the outcome format.
