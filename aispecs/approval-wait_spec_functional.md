# Approval waits after forwarded comments (not implemented)

## 1. Replying during approval

Extends [skills F§3.2](workflowskills_spec_functional.md#32-kankan-analysis), [skills F§3.3](workflowskills_spec_functional.md#33-kankan-implementation) and the approval flow in [workflow F§6.2](workflow_spec_functional.md#62-acceptance) and [workflow F§6.5](workflow_spec_functional.md#65-implementation-and-the-implementer-label). This applies to a task whose instance is waiting for acceptance of its functional specification, technical specification, implementation plan, or revised implementation plan.

When the agent receives a forwarded comment, it ends its turn in one of these ways:

- If it needs a decision or clarification to proceed, it asks the user a question. The user sees the question and the normal indication that an answer is needed. The approval request remains open, and the normal waiting workflow handles replies and approval ticks.
- If it has finished revising the artifact, it hands the revised file over again. The usual approval rules apply to the revised artifact.
- If the reply is only an explanation and the artifact is unchanged, it posts the explanation as a note and explicitly returns to the existing approval wait.

The normal handling of replies to a new question or a resubmitted approval starts from the new board comment. When an explanation returns to the existing wait, the reply keeps the approval request and its attachment in place. The card returns to its waiting title prefix, warm or cold according to the current prompt cache. The prefix and instance status reflect the current cache. Any previous expiry note describes the expiry kankan reported when that comment was posted. At the next wait, kankan checks for an approval tick first, then delivers pending comments and attachments under the normal forwarding rules. When a tick advances the step first, pending inputs stay on the card for a later wait if the instance still holds the task. When approval completes the phase, the comments and attachments remain on the card for the next phase. See [workflow F§14.3](workflow_spec_functional.md#143-answers-through-comments), [workflow F§14.4](workflow_spec_functional.md#144-cards-waiting-for-the-user) and [workflow F§4.6](workflow_spec_functional.md#46-card-title-prefix).

## 2. Recovering a missing wait signal

Extends the inactivity rule in [agents F§5.6](workflowagents_spec_functional.md#56-the-agents-terminal). If the agent ends a forwarded turn at the same approval request without signalling, kankan returns the instance to waiting after 15 seconds of continuous readiness. The card stays with the same instance and gets the same waiting prefix as an explicit return to waiting. The audit log identifies the recovered card, instance and approval step. Both a silent turn and a turn that posted an explanation recover in the same way, without a new card comment or cache note. An explicit return to waiting uses the ordinary agent-signal logging. If the screen shows work again immediately after recovery without evidence that the user started another turn, the instance resumes work silently.

Recovery requires a clean worktree, the same commit as when the input was sent, a terminal showing no background work and no partner agent of the task still running (see [strong-weak F](strong-weak_spec_functional.md)). A committed revision still needs to be handed over. A dirty or unreadable worktree, a changed commit, or visible background work leaves the instance subject to the existing inactivity rule, including the background-work reminder where applicable. Card moves, holds, other suspension requests and the reassignment of a card stalled by a usage limit (see [limit-reassign F](limit-reassign_spec_functional.md)) take precedence.

## 3. Acceptance scenarios

1. While awaiting functional specification approval, the agent receives a board comment, answers with only a note and becomes ready. After the grace period the instance is waiting, with no inactivity error. A second comment posted during the first reply reaches the agent, and a comment posted after the instance returns to waiting also reaches it. The audit log identifies the recovery and the card gets no new cache note or recovery comment. The same grace period applies if the agent posted no note.
2. Repeat for technical specification, implementation plan and revised implementation plan approvals. A tick received while the agent is replying is handled ahead of pending comments when waiting resumes. A later tick also advances through the usual workflow.
3. An agent becomes ready without a signal outside an approval step. The existing inactivity error appears after the ordinary timeout.
4. An agent becomes ready after a forwarded comment at an approval step with uncommitted changes. It remains working and gets the ordinary inactivity error. A terminal showing background work instead follows the existing reminder and error sequence.
5. The agent posts an explanation and explicitly returns to waiting. The waiting state resumes without the recovery grace period. The existing approval item, attachment and cache note are preserved, and a queued reply remains deliverable.

6. The agent commits a revision and stops without handing it over, or its worktree status cannot be read. The ordinary inactivity rule applies.
7. The user puts the card on hold or moves it during the grace period. The normal suspension workflow applies.
8. The agent needs a decision, asks and enters the normal answer wait. In a separate turn it revises the artifact and hands it over again, replacing the attachment under the normal approval rules.

## 4. Scope

This extension applies to a task at one of the four artifact approvals, including a question asked during such an approval. Ordinary question, error and question-card answer waits outside those steps retain their existing behavior. A turn started by typing into the terminal continues to follow the ordinary inactivity rule. See [agents F§5.2](workflowagents_spec_functional.md#52-states).
