# Confirming what Devin received

This specification changes [devin-delivery F§1](devin-delivery_spec_functional.md#1-complete-a-pending-devin-delivery) and its acceptance scenario 2, and restores [resume-prompt F§2](resume-prompt_spec_functional.md) for Devin. How it is built is in the [technical specification](devin-echo_spec_technical.md).

## 1. The problem

On 2026-12-22 the card `VDwzDFBZ` got `Error` and the comment "could not confirm submission to Devin", while the screen in that same comment showed Devin at work on the task. The label went away by itself 11 seconds later.

kankan confirms a submission by finding the message in Devin's conversation. Devin had updated itself to a version that shows submitted messages in another form, which kankan did not recognize. A first task prompt was still confirmed once the agent ran its first kankan command, which often came after the confirmation interval. A member's reply and the prompt of a resumed task have no such second confirmation: on this version they stay unconfirmed, with `Error`, until the task ends.

A second cause gives the same false report on every version: a reply with a line wider than Devin's window is wrapped on the screen, and kankan refused to recognize wrapped messages.

## 2. What the user sees

1. A message that Devin accepted is confirmed within the confirmation interval, with no `Error` and no "could not confirm" comment, apart from the limits of §4. This holds for the first prompt of a task, the prompt of a resumed task and a forwarded reply, and for the message layouts of Devin 3000.17 and 3000.18.
2. The length of the message does not matter. A message wrapped by Devin is confirmed like a short one. A submitted message that differs from what kankan sent only in spaces or line breaks counts as that message.
3. When kankan cannot find the message in the conversation, but Devin started working after the message was sent, the message is no longer in the composer and nobody used the terminal in the meantime, the message is confirmed. Keys that a board member sends with a `keys:` comment count as use of the terminal. This covers a future change in how Devin draws messages, within the limits of §4.
4. A `resume` typed in the terminal of a waiting Devin agent is recognized as a resume prompt, never as an answer, in both layouts. An answer of several lines that ends with the line `resume` is an answer, also when a blank line comes before it.

## 3. What does not change

- A message still in the composer is retried with Enter alone, and only when kankan is certain that the composer holds exactly its text. A draft whose line breaks are uncertain is left untouched, as before. A message that contains a copy of a Devin screen is still a draft while it is in the composer.
- A message whose words were edited before submission is not confirmed as kankan's message.
- An old copy of the same message in the conversation confirms nothing.
- When somebody used the terminal after the message was sent, only the message in the conversation confirms it, apart from the existing confirmation of a first prompt by the agent's own kankan commands.
- The `Error` label, its comments and the way they are cleared stay the same. The other harnesses are not affected.

## 4. Accepted limits

- If a message is lost entirely on its way to Devin and at that moment Devin starts working on its own, rule 3 confirms a message that Devin never received. A lost message has never been observed: a missed Enter leaves the text in the composer.
- If Devin draws messages in an unknown way and also finishes its turn within about a second, kankan sees neither the message nor the work, and the existing report appears.
- If Devin finishes its turn before kankan looks again and its output is so long that the message has left the part of the conversation kankan reads (2,000 lines), the existing report appears.
- A reply that was being delivered when kankan restarted is confirmed only by finding it in the new conversation, because the resumed task makes Devin work anyway. With an unknown layout it keeps the existing report and instructions.
- If kankan fails to read the conversation at the one moment it sees Devin working on an answer typed in the terminal, and Devin finishes that turn before kankan looks again, the card keeps its waiting label although Devin received the answer.
- If an answer typed in the terminal ends in the line `resume` and everything before that line has left the part of the conversation kankan reads (2,000 lines), the answer is taken for a resume prompt and the card keeps waiting.

## 5. Acceptance tests

1. With the 3000.18 layout, a first task prompt, the prompt of a resumed task and a forwarded reply are each confirmed before the confirmation interval ends. The card gets no `Error`, and the reply is acknowledged once. The same holds with the 3000.17 layout.
2. A forwarded reply with a line wider than the window, and one with several lines including a blank one, are confirmed and acknowledged once.
3. With messages drawn in an unknown way, a prompt is confirmed when Devin works with an empty composer and nobody used the terminal. With terminal use after the send, or keys sent from the board, a reply is not confirmed this way and gets the existing report. Its message in the conversation still confirms it.
4. A reply whose words were edited before submission, and an old copy of the same message above an unsent draft, are not confirmed. Neither is an unsent draft that contains a copy of a working Devin screen.
5. A draft with uncertain line breaks gets no Enter from kankan.
6. A waiting Devin agent that shows `resume` as its last submitted message, in either layout, keeps waiting and its card keeps its label. An answer of several lines ending in `resume` ends the wait.
7. With a real Devin agent of the installed version on a test board, a first prompt and a forwarded reply wider than the window are each submitted once and confirmed without `Error`, and the reply is acknowledged once. The Devin version is recorded.
