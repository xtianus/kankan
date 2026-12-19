# Fast-poll title indicator — functional specification (not implemented)

## 1. Scope

This feature adds a title indicator for the per-card windows in [fast-poll F§2–§5](fast-poll_spec_functional.md#2-cards-with-a-window) and extends [fast-poll F§8](fast-poll_spec_functional.md#8-visibility) and [workflow F§4.6](workflow_spec_functional.md#46-card-title-prefix).

## 2. Title indicator

When a fast-poll window opens for a setting or control card, kankan puts one `🔥 ` at the front of that card's title. Each card shows the indicator for its own window. For example, `Review Agents` appears as `🔥 Review Agents` while its window is open. The indicator precedes any other kankan title prefix, which continues to follow its own rules. Extending an open window keeps the same indicator.

When a window closes, kankan removes the indicator it added. Closing includes expiry, disabling fast polling, and moving or archiving the card. The rest of the card's title is preserved, including edits saved before kankan reads the title for the update and any other prefix that still applies. The existing title edit race in [workflow F§4.6](workflow_spec_functional.md#46-card-title-prefix) applies. A deleted card has no title to update. An existing user-authored 🔥 is part of the title.

kankan uses the ordinary card name in status and other text. The card continues to be recognized and handled by its ordinary name. Indicator updates do not count as activity or postpone applying a setting change. Editing or removing the indicator by hand has no effect on fast polling. If Trello temporarily refuses a title update or cannot be reached, kankan follows the usual [error and retry rules](workflowops_spec_functional.md#8-errors-and-recovery). Once it can update the title again, the indicator reflects the current window.

## 3. Acceptance checks

1. Open a window on `Review Agents`. Only that card acquires the indicator. Further qualifying activity extends the window without adding another indicator. After expiry the card reads `Review Agents` again.
2. Open overlapping windows on a setting card and a control card. Let the first expire. The second keeps its indicator until its own window closes.
3. Disable fast polling while a window is open, or move or archive the affected card. The indicator is removed. Restoring the card to the `kankan` list leaves it without an indicator until a new window opens.
4. Save a title edit that retains the indicator, then let the window close. Cleanup preserves the edited title and any other prefix that still applies. A user-authored 🔥 that was part of the title before the window opened survives cleanup.
5. Interrupt Trello access across expiry. Once title updates can succeed again, the expired indicator is removed.
6. Tick a setting on a card with an indicator. The card's setting is recognized and judged on the usual fast-poll schedule. Adding and removing the indicator alone never opens or extends a window.
