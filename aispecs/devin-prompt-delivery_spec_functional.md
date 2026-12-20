# Devin prompt delivery (not implemented)

This specification extends [agents F§5.6, The agent's terminal](workflowagents_spec_functional.md#56-the-agents-terminal) and [agents F§5.7, Unrecognized screens](workflowagents_spec_functional.md#57-unrecognized-screens).

## 1. Starting a task in Devin

If Devin has missed the confirmation deadline and its composer still shows exactly the task-start prompt kankan sent, kankan submits that draft for the second attempt. Devin receives a single copy. An empty, ready composer gets a fresh copy. A composer holding the exact pending prompt stays under delivery handling and does not trigger a blocked-screen warning by itself.

If delivery still fails, the card receives the delivery `Error` with the screen excerpt and instructions for manual delivery. If the matching prompt is visible, the instructions tell the user to verify and submit it. For an edited, replaced or uncertain draft, the instructions tell the user to check the composer and clear or correct the draft before delivering the task prompt. kankan leaves those drafts untouched. Recent keyboard activity delays automatic input.

Removing the delivery `Error` gives kankan two more attempts. Each attempt reuses the unchanged draft when it can do so safely and writes the prompt afresh only when the composer is empty and ready.

A hold, move or stop cancels the delivery retry. The normal suspension checks for a started task apply. A suspension message waits for a screen that can accept it while the unsent draft is in the idle composer.

This applies to the one-line task-start prompt after a new conversation and when Devin starts or restarts for the task.

## 2. Acceptance

1. A Devin instance receives an implementation task. The first submit is ignored and the full prompt stays visible in the composer. The second attempt starts the task with one copy of the prompt and no delivery error.
2. Both submits are ignored. The card shows the delivery error and the composer still holds a single copy. Submitting it by hand starts the task and clears the error.
3. The user edits the draft before the retry. kankan leaves the draft in place and the delivery error gives manual recovery instructions.
4. The user puts the card on hold or moves it before the retry. kankan cancels the retry and waits to send the suspension message until Devin can accept it.
5. The user removes the delivery error while the full prompt remains in the composer. If the composer is still eligible for automatic submission, Devin receives one copy.
6. The first write leaves an empty, ready composer. The second attempt writes and submits the prompt again.
