# Devin prompt delivery (not implemented)

This specification extends [agents T§5.5, Writes and confirmed delivery](workflowagents_spec_technical.md#55-writes-and-confirmed-delivery), and uses the screen evidence in [devin-harness T§1](devin-harness_spec_technical.md#1-evidence).

## 1. Observed failure

The affected Devin CLI 3000.17.20 pane showed the complete implementation prompt on the `❭` composer row above the idle model footer. There was no visible submitted prompt in the transcript. The paste reached Devin and remained a draft. The capture alone cannot distinguish a missed key from one that Devin ignored.

The shipped ready pattern requires the empty composer's placeholder. An occupied composer can therefore fall into the unrecognized-screen path while a timed-out delivery is waiting for `flush` to see a ready screen. Broadening the ready pattern would allow ordinary writes to append to user drafts. The existing transport already sends an explicit Enter after bracketed paste. Devin's `/clear` uses that transport too and has its own unconfirmed delivery path.

## 2. Recognize the pending draft

Add a reader in `adapters.py` for the shipped Devin harness. Match the active composer in the current input area using its surrounding rules and model footer. The upper rule can contain a conversation summary. Read one complete visible text row and reject transcript echoes, wraps, truncation, completion menus and ambiguous overlays. Keep the generic classification and preserve precedence for working, login, limit, trust and dialog screens.

Match a queued `prompt` write with the full text returned by `activation.task_prompt` for the held phase and with no `forwarded`, `pending_forward` or `question_label_removed` marker. Require the exact full draft from that delivery, including case and content. Keep a filled composer ineligible for ordinary writes.

Before the generic screen watch, pass the matching pending-draft condition to `screenwatch.step`. In the first confirmation window, through retry, and while the delivery error is active, a matching draft opens no unrecognized-screen episode. Close an earlier episode using the watcher's recovery path so stale blocked state and its own error cause clear. Leave other unknown screens to the watcher.

## 3. Retry and reporting

Keep the original send timestamp, assignment, agent process identity and retry timing on the outstanding `Write` in the launcher. Expire this evidence when the write, assignment or agent process changes. After a launcher restart, the normal attempt can proceed from an empty, ready composer. A filled composer needs manual recovery because the in-memory evidence is gone. Keep using the existing persisted delivery attempt number and error record. Preserve the in-memory evidence through confirmation timeout, delivery failure and manual removal of the delivery error.

After the first confirmation timeout, allow a second attempt. In `flush`, check the eligible Devin draft before the normal `can_write` gate, after dialog, screen watch and board handling. Honor `next_flush`, `quiet()`, the live input check and the ordinary lease and task guards. Check for stop, suspension, task activity and completion before sending. Capture and classify the pane again after the live card check. Require no attached-client input since the retry became eligible, measured from the first timeout or the removal of the delivery error. Recheck client input immediately before the key. If fresh evidence confirms the earlier submit, complete the write using its original send time.

For a verified matching draft, use `Tmux.send_keys` with the adapter's submit key and omit the paste. For an empty, ready composer, use the normal paste and submit path. Apply normal write bookkeeping and confirmation to a retry that sends input. Keep the write pending until confirmation. For an edited, ambiguous or otherwise unsafe composer, wait for a safe retry or manual confirmation for at most one confirmation window from retry eligibility. Store this deadline on the write using the monotonic clock. Detect expiry in `check_delivery` and report it only after checking that the live card still permits delivery. Handle expiry even when the ordinary screen watch blocks writes, without allowing the expired retry to send input.

If a hold or move cancels delivery, discard the retry and use the existing started-task suspension path. The screen watch can report the remaining draft as blocked while the launcher waits for the user to clear the composer. If a graceful stop reaches a still-unconfirmed retry, cancel it and use the existing bounded held-task stop path. Preserve the task's work and holder. If the first submit has been confirmed, let the working task drain as usual.

On exhausted attempts or safe-retry expiry, reuse the delivery error cause and comment operation ID. Distinguish a failed submit from a retry that could not safely send a key, and show composer-specific manual instructions in both cases. Continue checking for a working screen or task-command activity while waiting to retry and after failure so manual submission can clear the error. Removing the error resets the attempt budget and starts a fresh retry window.

## 4. Verification

Use the fake launcher with virtual time to test a dropped submit with an exact draft, manual recovery after both submits are lost, the empty-composer fallback, and refusal to send into edited or ambiguous drafts. Test a late confirmation, loss of ownership, attached user input, hold or move, graceful stop, and error removal. Distinguish paste from submit using the fake tmux calls and assert the attempt budget and error cause. Run the exact-draft case past the blocked-screen threshold and verify the saved screen episode stays clear.

Use a sanitized `unknown__devin_task_draft.txt` fixture matching the observed screen. It showed a bare upper rule, a single `❭ Run the current kankan task (kankan-implementation skill).` row, a bare lower rule and a footer starting with `Fusion · Gemini 4 Neon ◆ SWE-2.1 Medium · bypass`. Include transcript lookalikes and a summary on the upper rule in reader tests. Use a disposable Devin instance and a free model if available to verify the occupied-composer shape and submission from it.
