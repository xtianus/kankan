# Devin prompt delivery and graceful stop

This proposal changes [agents F§5.6](workflowagents_spec_functional.md#56-the-agents-terminal), [agents F§5.7](workflowagents_spec_functional.md#57-unrecognized-screens), [agents F§7.3](workflowagents_spec_functional.md#73-kankan-stop), [agents F§7.6](workflowagents_spec_functional.md#76-stop-requests-and-usage-limits) and [agents F§12](workflowagents_spec_functional.md#12-acceptance-tests). It extends the existing give-back behavior for [workflow F§12](workflow_spec_functional.md#12-hold) and [workflow F§13.1](workflow_spec_functional.md#131-cards-moved-by-the-user).

## 1. Complete a pending Devin delivery

The current rule for recognizing a submitted message is [devin-echo F§2](devin-echo_spec_functional.md#2-what-the-user-sees): wrapped rows and both Devin message layouts are accepted, and a working, empty composer can confirm a message.

When Devin visibly retains a kankan message in its composer, kankan recognizes the pending delivery. After the confirmation interval and once the keyboard is quiet, kankan retries by submitting the composer once, without inserting any text. If that retry is also unconfirmed, the card gets `Error` for failed delivery. Its comment shows the end of the screen and explains how to submit the existing text by hand. The retained text alone never opens an unrecognized-screen episode.

Before a retry or a resend after the screen recovers, kankan checks whether Devin already accepted the pending message. A manual submission can count even if Devin completed the turn between screen checks. For a manually submitted forward, kankan acknowledges delivery on the card once and sends nothing further. Confirmation also clears any delivery error for the message.

If the composer is edited or kankan cannot establish whether a previous paste was submitted, kankan leaves the composer untouched. If the screen otherwise allows interaction, unresolved delivery gets a delivery error with instructions to inspect the composer and conversation before completing it by hand. A genuinely unrecognized screen follows the screen-block recovery rules. Removing the delivery error while idle allows another pair of attempts where the pending text can be identified safely. A matching retained draft is submitted with Enter alone.

## 2. Give back an unstarted task

A freshly assigned task can be given back when its initial prompt remains visibly in Devin's composer and kankan can establish that Devin never took it. This includes a prompt that remains there after both submit attempts fail. On a graceful stop, `HOLD` or a move, kankan gives the card back once the draft cannot run and the worktree is clean. The card stays in its current list, keeps the member's `HOLD` or move, and becomes available to the workflow when eligible. Its instance prefix is removed. The prompt cannot carry over into another task.

This describes whether the current assignment started. The existing give-back rules for the card's previous implementation claims apply. The ordinary started-task rules apply when the initial prompt was submitted, its status is uncertain, the task is being resumed, or the instance is delivering a later message. If graceful stop ends an instance before it can safely give back an unsent task, kankan keeps the card and worktree for restart.

## 3. Stop a blocked instance

During `kankan stop --graceful`, an instance whose unrecognized screen has reached the blocking threshold is reported as screen-blocked and exits when the launcher observes the stop and the block together. This includes a block that starts while the command is waiting. The instance may have a card or be idle. If it holds a card, it keeps it for `kankan start`, subject to §2. There is one stop comment in addition to the existing screen-block comment. It gives the cause of the stop and says that the retained card will resume on the next start. The block's ordinary recovery clears its error.

A Devin instance awaiting manual recovery from a terminal delivery failure also exits on graceful stop. Its state names the delivery failure and the same release or retain rule applies. A pending retry still has the opportunity to finish while delivery can progress. If the screen or delivery recovers before the instance acts on the stop, the ordinary graceful-stop rules apply to the current state.

## 4. Record a suspension request once

The audit log records one `suspend_requested` entry when kankan records a suspension. Rechecking the same pending or delivered request, including after a launcher restart, adds no entry. If a request ends and a later action generates a new request, it gets its own entry.

## 5. Acceptance scenarios

1. If Devin ignores the first submit key and the composer still shows the pending message, the retry submits that same text once. If Devin ignores both keys, the card gets the delivery error and hand-delivery instructions. Clearing the label with the same draft still visible allows a fresh pair of submit-only attempts.
2. A member's manual submission before retry is acknowledged once, including when a short turn completes between polls or when kankan is recovering from an unrecognized screen. An uncertain submission or edited draft is left untouched, with the appropriate recovery instructions.
3. Exercise graceful stop, `HOLD` and a move separately with the initial prompt visibly unsent. Cover a stop before the retry and a stop after both submits fail. The card is safely given back, preserving the label or destination where applicable. A submitted initial prompt, a retained forward and an ambiguous composer follow the started-task rules.
4. With a genuinely blocked screen or a failed delivery awaiting manual recovery on a started task, graceful stop reports the cause, ends the instance, comments once and allows the task to resume. Also check a screen-blocked instance without a card and an instance that recovers before honoring the stop.
5. Repeated board checks with the same suspension request produce one audit entry.
6. In the [live release check](../docs/developer-manual.md#35-live-run-with-real-agents), use a real Devin agent and a test-board card that asks it to wait for a member reply. Observe that Devin receives and acts on both its initial task prompt and the forwarded reply. Check the pane for one submission of each message and the card for one forward acknowledgement. Record the Devin build, model, and whether a retry occurred.
