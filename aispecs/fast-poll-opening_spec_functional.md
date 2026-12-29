# Fast-poll window on card opening — functional specification (not implemented)

This feature extends [fast-poll F§2–§5](fast-poll_spec_functional.md#2-cards-with-a-window) and changes the default in [fast-poll F§7](fast-poll_spec_functional.md#7-settings). Windows continue to use [fast-poll F§8 status](fast-poll_spec_functional.md#8-visibility) and the [fast-poll indicator F§2](fast-poll-indicator_spec_functional.md#2-title-indicator).

## 1. Opening a card

On a board that enables detection of card views, a board member can open an eligible setting or control card in Trello's web interface and get a fast-poll window without ticking a checklist item or commenting. kankan detects the view at its next successful regular poll for this feature. The window starts when kankan notices the view, and subsequent checklist changes and comments receive the existing fast-poll treatment. Control cards still require a running dispatcher.

Each view can start at most one window, including across a kankan restart. kankan ignores stale views using the existing activity age limit. Viewing a card while its window is already active does not extend it or start another one after expiry, even if kankan first notices that view after expiry. Leaving the details open does not keep the window running. A fresh reopening after expiry can start a new window. Only the setting and control cards already eligible for fast polling can get a window this way.

## 2. Enabling detection

Card view detection is opt-in. The Power-Up is provided as static files that the operator can host over HTTPS. The board administrator registers and enables it on the board. The operator sets `fast_poll_power_up_id` in `kankan.tune/config.local.properties` to the registered Power-Up ID. The setting is empty by default. The private kankan instance needs outbound access to Trello. There is no listener to deploy.

For each eligible card, the Power-Up records a recent view in shared Trello card data, which kankan reads on its regular poll. The shared data contains the view time without the viewer's identity and is accessible to people who can read the card. Opening the details requires no extra click and creates no card comment. The existing checklist and comment triggers continue to work when the Power-Up is disabled or fails to record a view, or when kankan cannot read the view data.

## 3. Window duration

The default for the existing `fast_window_seconds` setting in `kankan.tune/config.local.properties` is 60 seconds. Existing explicit values, including 30, keep their effect, and `0` disables windows from every trigger. The setting applies to all fast-poll windows, whether opened by viewing the card, ticking or unticking a checklist item, or posting a comment. A checklist change or comment that qualifies as activity still restarts the inactivity period when kankan notices it. The fast polling interval continues to use `fast_poll_seconds`, which defaults to 3 seconds.

The [user manual's fast-poll section and settings table](../docs/user-manual.md#95-adapters-and-polling) document the opt-in setup and the 60-second default.

## 4. Acceptance checks

1. Enable the Power-Up and project detection. Open the web details for `Review Agents` without editing it. The next successful regular poll notices the view and starts a window on that card with about 60 seconds left. An eligible checklist change during the window is handled at the existing fast pace.
2. Keep the same details open without editing through expiry. The window closes, even though regular polls continue to see the same view. Restart kankan before that view gets stale and check that it still does not start another window. Close and reopen the details and check that the new view starts a window. With a window active, reopen the details shortly before expiry and let the next poll fall after expiry. Check that the view does not start another window.
3. Open an integration control card while the dispatcher runs. Its regular poll detects the view and starts a window. A task card, a card moved out of the `kankan` list, and a view older than the existing activity age limit do not start a window.
4. Disable project detection or remove the Power-Up. Opening the card details then has no effect, and a member's next eligible tick or comment can still start a window. Verify an explicit duration of 30 seconds and verify that a duration of 0 disables all window triggers.
5. On a live Trello test board, verify that opening the details records a fresh view without a button click, re-rendering open details does not record another view, and closing and reopening does. This check is required before shipping the opening trigger. If Trello cannot support this flow, keep the 60-second default change and return the opening trigger for rescoping.
