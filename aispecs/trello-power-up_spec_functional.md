# kankan Trello Power-Up — functional specification

## 1. Developer setup

The [developer manual](../docs/developer-manual.md#10-trello-power-up) explains how to publish the kankan Power-Up connector on GitHub Pages, register a private Power-Up in the disposable board's Workspace, and enable its card-back section. It distinguishes the Workspace app from the API-only app used by the existing kankan bot. This optional setup accompanies [operations F§2.2](workflowops_spec_functional.md#22-credentials) and [operations F§6](workflowops_spec_functional.md#6-board-reader).

## 2. One-write probe

The published section presents a button that writes a test timestamp to shared Power-Up data on the open card. A board member with write access can run the probe. The developer can read the card's timestamp and identify its owning Power-Up with the bot's existing credentials in a board snapshot.

On a disposable board, the existing bot can read a populated timestamp written by the separately registered kankan Power-Up in the nested card data of a single board read.

## 3. Scope and follow-up

This card delivers the developer manual and the one-write probe. Automatic refresh, expiration at the fast-poll window, concurrent views and integration with the installed kankan board reader belong to the [follow-up card](https://trello.com/c/yecoQbdR). The one-write probe alone does not report current card presence.
