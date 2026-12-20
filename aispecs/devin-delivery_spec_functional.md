# Devin prompt delivery and graceful stop (not implemented)

This proposal changes [agents F§5.6](workflowagents_spec_functional.md#56-the-agents-terminal), [agents F§5.7](workflowagents_spec_functional.md#57-unrecognized-screens) and [agents F§7.3](workflowagents_spec_functional.md#73-kankan-stop).

## 1. Complete a pending delivery

When Devin visibly retains a kankan message in its composer, kankan recognizes the pending delivery. After the confirmation interval, kankan retries by submitting the composer once, without inserting any text. A second unconfirmed submission puts `Error` on the card for failed delivery. Its comment shows the end of the screen and explains how to submit the existing text by hand. The retained text alone never opens an unrecognized-screen episode.

If the member already submitted the message, kankan counts it as delivered as soon as it has evidence of that submission. This also applies when the agent completed a short turn before kankan saw it working and when a screen became recognized again after a block. kankan acknowledges a forwarded comment once and delivers it once when it can identify the manual submission. It leaves an edited or unrelated composer untouched, following the unrecognized-screen recovery rules if the screen is otherwise unrecognized.

## 2. Give back an unstarted task

A graceful stop, `HOLD` or a move gives the card back as unstarted when kankan can establish that the initial task prompt remained unsent and that releasing the card leaves no work behind. The unsent prompt cannot run after the release or carry over into another card. The ordinary started-task rules apply when the initial prompt was submitted, its status is uncertain, or the instance is delivering a later message. A release must preserve the member's `HOLD` or move.

## 3. Stop a screen-blocked instance

`kankan stop --graceful` identifies a screen-blocked instance as blocked in the stop output. If it holds a card and is still blocked when the stop takes effect, kankan ends the instance and keeps the card for `kankan start`, subject to the unstarted-task release in §2. The card gets one comment saying the instance stopped because its screen was blocked and that the card will resume on the next start. A blocked instance without a card exits too.

If the screen recovers before the stop takes effect, the instance follows the ordinary graceful-stop rules for its current state.

## 4. Record a suspension request once

The audit log records one `suspend_requested` entry for each actual request. Rechecking the same pending or delivered request adds no entry.

## 5. Acceptance scenarios

- If Devin ignores the first submit key and the composer still shows the pending message, the retry submits that same text once. If Devin ignores both keys, the card gets the delivery error and hand-delivery instructions.
- If a member manually submits before retry, including while kankan is recovering from an unrecognized screen, the forwarded message is acknowledged once and the pane gets no duplicate.
- With a clearly unsent initial prompt, a graceful stop, `HOLD` or move gives back the card if the checkout can be safely released. A prompt already submitted, a retained forward and an ambiguous composer follow the started-task rules.
- With a truly blocked screen and a started task, the graceful stop reports the block, ends the instance, comments once and leaves the task available for restart.
- Repeated board checks with the same suspension request produce one audit entry.
