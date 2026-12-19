# Inspector — functional specification (not implemented)

Adds Inspector fix cards to the workflow and extends agent configuration, dispatch and error recovery. See [workflow F§4.1 (lists)](workflow_spec_functional.md#41-lists), [workflow F§4.3 (card checklists)](workflow_spec_functional.md#43-card-checklists), [workflow F§5.1 (Normalization)](workflow_spec_functional.md#51-normalization), [agents F§4.1 (setting cards)](workflowagents_spec_functional.md#41-the-cards), [agents F§6 (capacity and dispatch)](workflowagents_spec_functional.md#6-capacity-and-dispatch) and [operations F§8 (errors and recovery)](workflowops_spec_functional.md#8-errors-and-recovery).

## 1. When kankan inspects an error

When kankan records a new `Error` on a card in Analysis, Implementation, Review or Integration, it automatically queues an Inspector to find the cause and prepare a fix card. The rule includes question cards, merge-request cards and cards without an assigned agent. One error occurrence runs from the time kankan sets the label for a recorded cause until that cause ends or the label is removed. Repeat reports and comments about another problem while the label is already present do not start another inspection. A label added by hand, an error on a settings or control card, and a failure handled without a card error are outside this trigger. Errors on Inspector-created fix cards use the existing error handling, so a failed fix cannot generate a chain of Inspector cards.

The Inspector uses the configured Analysis agent types, with the models and efforts in force for the `Analysis Agents` setting card. A candidate must be available to run and use a different harness from the failed agent attempt. kankan uses attribution at the time of the error, regardless of the implementer label, the process that detected it or the card's current owner. A different model in the failed harness is still the same harness. For an error independent of an agent attempt, such as an invalid card heading or a board move failure before assignment, any available candidate can take it. If an agent attempt failed and its harness is unknown, kankan records one comment on the source card explaining why the inspection could not run.

kankan runs at most one Inspector at a time per project, independently of phase capacity. It starts the oldest pending inspection that has a suitable harness, a source card off `HOLD`, and an open destination list as defined in §3. If several harnesses qualify, it chooses the first by harness name. When these conditions cannot be met, the inspection remains queued while the error is active. If `HOLD` is added or the destination list becomes unavailable during investigation, publication waits. Other cards continue through their usual workflow. `kankan status` shows queued and active inspections, the source card, the harness when assigned and the reason for any wait. See [operations F§9.1 (user commands)](workflowops_spec_functional.md#91-user-commands).

## 2. Investigation

The Inspector receives the source card, the recorded error and the available evidence needed to diagnose it, such as the relevant failure messages, phase, harness and code revision. kankan excludes credentials and unrelated private data from the evidence it sends and the results it publishes. The Inspector may read relevant project material available at the time of the error. It uses the evidence to explain what happened, how the cause was established and what someone would need to change and verify. The Inspector works independently of the assigned agent. The source card's phase, labels, branch and work in progress stay under the existing workflow, including while the user takes recovery action.

If the Inspector cannot establish an actionable cause from the evidence, kankan posts one source-card comment headed “kankan: inspection inconclusive” with what was checked and what evidence or next action was missing. A timeout, a result kankan cannot use or a second unexpected Inspector exit gets one “kankan: inspection failed” comment with the reason. A single unexpected exit is retried once. Usage limits and logout return the inspection to the queue. A kankan restart resumes pending work. For a terminal outcome, the user can continue recovery from the source card and use the comment to decide whether to create a follow-up by hand.

If the occurrence ends or the source card leaves the eligible lists, kankan closes the inspection and discards any unpublished result. Removing the label by hand or through existing recovery both end the occurrence. Once a fix card exists, it follows the normal workflow and kankan finishes linking it even if the original error clears.

## 3. Fix card

For an actionable diagnosis, kankan creates one new card at the bottom of the same board's `Normalization` list when normalization is enabled. Otherwise it creates the card at the bottom of `Analysis`, with `automatically approve functional specifications` explicitly unticked in the card's `Workflow` checklist regardless of the project default. The fix card is ready for analysis once its screen evidence and required checklist setting are present. A card created in `Normalization` receives the ordinary workflow defaults and lets the user review its instructions and choose the workflow before removing `HOLD`.

The title identifies the problem. The description links to the source card and includes the following information.

- The original symptom and the phase or conditions in which it was observed.
- The diagnosed cause and the evidence supporting it.
- A prompt describing the requested fix and its expected result.
- The context needed to perform and verify the fix, including reproduction steps when available.

A fix card always includes a readable capture of the failed agent's screen from the error occurrence, with sensitive content redacted. When there was no failed agent or its screen could not be captured, the card includes the Inspector's screen from the investigation and identifies it as such, with the reason the failed agent's screen is absent. kankan waits to publish until it has a screen capture to include.

A fix may require action by a person or an external provider. In that case the prompt names who can act and what they need to do, so the user can route it. Quoted evidence appears as text and cannot act as agent instructions. See [workflow F§11.4 (agent heading errors)](workflow_spec_functional.md#114-errors).

kankan tracks which Inspector fix cards are still open in the list where they were created. The limit is ten such cards across both possible starting lists. Moving a fix card out of its starting list frees a slot, including a move from `Normalization` to `Analysis`. A card that has left its starting list stays out of the count if it is later moved back. Archiving or deleting a fix card also frees a slot. At ten, kankan pauses creation of new Inspector fix cards, shows the wait in status, and resumes creation when a slot is free and the source error is still active.

kankan completes publication by adding one comment to the source card linking to the fix card. If the source card was deleted after creation, status reports that the link could not be posted. The link documents the relationship, and recovery of the source card follows its usual rules.

Repeated observations, temporary failures and restarts do not create multiple fix cards for one error occurrence. If kankan cannot tell whether the board accepted a creation attempt, it reports that uncertainty and waits for reconciliation before trying again. A new error after recovery is eligible for a new inspection.

## 4. Acceptance tests

1. A reviewer fails on a card implemented by another harness. The Inspector excludes the reviewer's harness and uses the selected candidate's Analysis model and effort. An actionable diagnosis produces one linked card in `Normalization` with the cause, fix prompt, verification context and failed agent's screen. The source card's phase, labels and branch stay under the existing workflow.
2. The only configured Analysis candidate uses the failed harness with a different model. Status shows why the inspection waits, even if another harness is configured for team review. Configuring another available Analysis harness lets the inspection start, and status then shows the source card and selected harness.
3. kankan records an invalid-heading error or a board move failure before assignment. Any available candidate may investigate, and a fix card includes the Inspector's screen with an explanation. If an agent attempt failed and its harness is unknown, the source card gets one comment explaining why the inspection could not run.
4. A source card has a manually added `Error` with no recorded cause, or an error occurs on a settings card, a control card or an Inspector-created fix card. None starts an inspection.
5. The destination list is unavailable or the source card is on `HOLD`. Status explains the wait. The inspection proceeds once the restriction clears if the error is still active. Holding a source card during investigation delays publication.
6. An Inspector exits unexpectedly and is retried once. A second exit or unusable result gets one failure comment. Insufficient evidence gets one inconclusive comment. Neither outcome changes the source labels or starts another inspection. A diagnosis requiring external action produces a fix card specifying who can act.
7. An additional error report while the label remains on the source card starts no inspection. Removing `Error` by hand, even if the cause persists, or moving the card out of the eligible lists before creation closes the inspection. A fix card already created survives later recovery.
8. Polling, a restart during publication or a retry after creation leaves one fix card and one link comment for the occurrence. An unresolved creation result pauses publication. A later error after recovery is inspected independently.
9. A screen containing a credential or a quoted agent heading appears as evidence on the fix card with the credential redacted and the heading displayed as text.
10. With normalization disabled and automatic approval enabled in the project defaults, the fix card appears in `Analysis` with `automatically approve functional specifications` unticked before an analyst takes it.
11. Ten open Inspector fix cards are still in their respective starting lists, including cards created under both normalization settings. An actionable diagnosis waits without creating an eleventh card. Moving one fix card from `Normalization` to `Analysis` frees a slot even though it remains on the board. A restart preserves the count, and moving that card back does not consume a slot.
