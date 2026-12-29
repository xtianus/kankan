# kankan Trello Power-Up — functional specification (not implemented)

## 1. Developer setup

The developer guide explains how to create a custom Trello Power-Up named `kankan`, publish its static files on GitHub Pages over HTTPS, and enable it on a board in the app's workspace. The board owner creates a separate app with Power-Up capabilities in the workspace of the board kankan polls. The existing bot account reads the shared signal using its API credentials. The guide includes a working example, prerequisites, and a disposable-board verification procedure. This is an optional setup alongside the existing credentials and polling described in [operations F§2.2](workflowops_spec_functional.md#22-credentials) and [operations F§6](workflowops_spec_functional.md#6-board-reader).

## 2. Card details presence

Presence covers members with write access who open card details in the Trello desktop web client with the Power-Up running. Observers and clients that cannot run the Power-Up or write its shared data produce no signal. The guide names the browser it verifies and explains any limitations for background tabs.

The reader returns the exact IDs of cards with at least one active view. Concurrent opens and closes do not erase other views. It returns each ID once and can represent at least three simultaneous views across at least two cards. The signal is limited to the enabled board and contains no viewer identity or card contents.

With the board loaded and Trello responding normally, a newly opened card is available to read within 5 seconds, and a view is removed within 25 seconds of closing its details. The first successful poll after each deadline reflects the change. The guide's example uses the project's normal board polling interval, so observation can take up to one additional interval.

If a browser, tab, or connection is lost before cleanup, the reader stops returning the interrupted view at most 60 seconds after its most recent recorded heartbeat on synchronized clocks. A still-open view can appear again when its browser reconnects. Missing or expired presence yields an empty result when no other view remains. Unavailable presence does not interrupt ordinary board polling.

## 3. Acceptance checks

1. On a disposable board, use separate board-owner and bot accounts. Publish the example on GitHub Pages, create and enable the Power-Up as the owner, and use the existing bot credentials to read the exact card ID on the same board kankan polls. Measure first appearance against the bound in §2.
2. Close the card details with the board still loaded. Measure removal against the normal-close bound in §2. Reopen the card and verify the ID reappears. Repeat with a read-only observer and verify that no view is published.
3. Open two different cards in separate tabs and concurrently open one of them in a second session. Reads list each ID once. Close one of the duplicate views and verify the other still counts. Close the last view and verify only that card clears.
4. Force-stop a browser without closing the details. With no browser returning to clean up, check that the view is absent within 60 seconds of the interruption plus one successful poll interval. Repeat with an extended network cut, then reconnect while details are still open and verify the view appears again.
5. Disable the Power-Up and let any recorded view expire. Verify the reader returns an empty result and ordinary kankan polling continues. Repeat on a board without the Power-Up.

## 4. Scope

This card delivers the developer guide and its Power-Up and polling examples. It leaves consuming the signal in the installed kankan CLI, changes to polling cadence or workflow decisions, and operation of a production deployment for separate work.
