# Inspector — functional specification (not implemented)

Adds Inspector fix cards as a third kind of card kankan creates in Normalization and extends agent configuration, dispatch and error recovery. See [workflow F§4.1 (lists)](workflow_spec_functional.md#41-lists), [workflow F§5.1 (Normalization)](workflow_spec_functional.md#51-normalization), [agents F§4.1 (setting cards)](workflowagents_spec_functional.md#41-the-cards), [agents F§6 (capacity and dispatch)](workflowagents_spec_functional.md#6-capacity-and-dispatch) and [operations F§8 (errors and recovery)](workflowops_spec_functional.md#8-errors-and-recovery).

## 1. When kankan inspects an error

When kankan records a new `Error` on a card in Analysis, Implementation, Review or Integration, it automatically queues an Inspector to find the cause and prepare a fix card. The rule includes question cards, merge-request cards and cards without an assigned agent. One error occurrence runs from the time kankan sets the label for a recorded cause until that cause ends or the label is removed. Repeat reports and comments about another problem while the label is already present do not start another inspection. A label added by hand, an error on a settings or control card, and a failure handled without a card error are outside this trigger. Errors on Inspector-created fix cards use the existing error handling, so a failed fix cannot generate a chain of Inspector cards.

The Inspector uses the models and efforts selected on the `Team Review Agents` setting card. A candidate must be enabled there, available to run and different from the harness of the failed agent attempt. kankan uses attribution at the time of the error, regardless of the implementer label, the process that detected it or the card's current owner. A different model in the failed harness is still the same harness. For an error independent of an agent attempt, such as an invalid card heading or a board move failure before assignment, any available candidate can take it. If an agent attempt failed and its harness is unknown, kankan records one comment on the source card explaining why the inspection could not run.

kankan runs at most one Inspector at a time per project, independently of phase capacity. It starts the oldest pending inspection that can run with a suitable harness, a source card off `HOLD` and the configured `Normalization` list open. If several harnesses qualify, it chooses the first by harness name. If the board has normalization disabled or no eligible alternative harness configured, the inspection remains queued while the error is active. If `HOLD` is added or the list becomes unavailable during investigation, publication waits. Other cards continue through their usual workflow. `kankan status` shows queued and active inspections, the source card, the harness when assigned and the reason for any wait. See [operations F§9.1 (user commands)](workflowops_spec_functional.md#91-user-commands).

## 2. Investigation

The Inspector receives the source card, the recorded error and the available evidence needed to diagnose it, such as the relevant failure messages, phase, harness and code revision. kankan excludes credentials and unrelated private data from the evidence it sends and the results it publishes. The Inspector may read relevant project material available at the time of the error. It uses the evidence to explain what happened, how the cause was established and what someone would need to change and verify. The Inspector works independently of the assigned agent. The source card's phase, labels, branch and work in progress stay under the existing workflow, including while the user takes recovery action.

If the Inspector cannot establish an actionable cause from the evidence, kankan posts one source-card comment headed “kankan: inspection inconclusive” with what was checked and what evidence or next action was missing. A timeout, a result kankan cannot use or a second unexpected Inspector exit gets one “kankan: inspection failed” comment with the reason. A single unexpected exit is retried once. Usage limits and logout return the inspection to the queue. A kankan restart resumes pending work. For a terminal outcome, the user can continue recovery from the source card and use the comment to decide whether to create a follow-up by hand.

If the occurrence ends or the source card leaves the eligible lists, kankan closes the inspection and discards any unpublished result. Removing the label by hand or through existing recovery both end the occurrence. Once a fix card exists, it follows the normal workflow and kankan finishes linking it even if the original error clears.

## 3. Fix card

For an actionable diagnosis, kankan creates one new card at the bottom of the same board's configured `Normalization` list. Its title identifies the problem. Its description links to the source card and includes the following information.

- The original symptom and the phase or conditions in which it was observed.
- The diagnosed cause and the evidence supporting it.
- A prompt describing the requested fix and its expected result.
- The context needed to perform and verify the fix, including reproduction steps when available.

A fix may require action by a person or an external provider. In that case the prompt names who can act and what they need to do, so the user can route it. Quoted evidence appears as text and cannot act as agent instructions. See [workflow F§11.4 (agent heading errors)](workflow_spec_functional.md#114-errors).

kankan completes publication by adding one comment to the source card linking to the fix card. If the source card was deleted after creation, status reports that the link could not be posted. The link documents the relationship, and recovery of the source card follows its usual rules. The fix card enters ordinary normalization with the project's workflow defaults, so the user can review the instructions and choose the workflow before removing `HOLD`.

Repeated observations, temporary failures and restarts do not create multiple fix cards for one error occurrence. If kankan cannot tell whether the board accepted a creation attempt, it reports that uncertainty and waits for reconciliation before trying again. A new error after recovery is eligible for a new inspection.

## 4. Acceptance tests

1. A reviewer fails on a card implemented by another harness. The Inspector excludes the reviewer's harness. An actionable diagnosis produces one linked card in `Normalization` with the cause, fix prompt and verification context. The source card's phase, labels and branch stay under the existing workflow.
2. The only enabled Inspector candidate uses the failed harness with a different model. Status shows why the inspection is queued. Enabling another available harness lets the inspection start, and status then shows the source card and selected harness.
3. kankan records an invalid-heading error or a board move failure before assignment. Any available candidate may investigate. If an agent attempt failed and its harness is unknown, the source card gets one comment explaining why the inspection could not run.
4. A source card has a manually added `Error` with no recorded cause, or an error occurs on a settings card, a control card or an Inspector-created fix card. None starts an inspection.
5. Normalization is disabled, the configured list is unavailable or the source card is on `HOLD`. Status explains the wait. The inspection proceeds once the restriction clears if the error is still active. Holding a source card during investigation delays publication.
6. An Inspector exits unexpectedly and is retried once. A second exit or unusable result gets one failure comment. Insufficient evidence gets one inconclusive comment. Neither outcome changes the source labels or starts another inspection. A diagnosis requiring external action produces a fix card specifying who can act.
7. An additional error report while the label remains on the source card starts no inspection. Removing `Error` by hand, even if the cause persists, or moving the card out of the eligible lists before creation closes the inspection. A fix card already created survives later recovery.
8. Polling, a restart during publication or a retry after creation leaves one fix card and one link comment for the occurrence. An unresolved creation result pauses publication. A later error after recovery is inspected independently.
9. Evidence containing a credential or a quoted agent heading does not disclose the credential or add an agent section to the fix card.
