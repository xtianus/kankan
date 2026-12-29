# kankan Trello Power-Up — technical specification

## 1. Manual and published probe

[Developer manual §10](../docs/developer-manual.md#10-trello-power-up) documents the GitHub Pages deployment, private app registration and one-write verification described in [functional §1–§2](trello-power-up_spec_functional.md#1-developer-setup). It distinguishes the Workspace Power-Up from the bot's API-only app. The Power-Up client library uses the signed-in member's permissions to write its shared data. The probe requires no additional OAuth 2.0 client configuration.

The published files reside in [site/power-up on main](https://github.com/xtianus/kankan/tree/main/site/power-up), introduced by commit `677f32c`. GitHub Actions publishes `site/` to GitHub Pages. The absolute connector URL is [the published connector](https://xtianus.github.io/kankan/power-up/index.html). The connector registers the `card-back-section` capability with a signed, relative section iframe URL and icon. The section uses Trello's official client library and its button invokes `t.set("card", "shared", "presenceProbeAt", Date.now())` once per click.

## 2. Board read and verification

With `cards=open&card_pluginData=true`, the board read returns a nested `pluginData` array for each card. A live probe on the authorized disposable board confirmed that a populated `presenceProbeAt` value written by the enabled kankan app is visible to the existing bot in that board response, with the Power-Up identifier. The manual describes how to repeat this read. No installed kankan board-reader changes are part of this card.

Trello reloads a card-back-section iframe when card plugin data changes. The [follow-up card](https://trello.com/c/yecoQbdR) covers refresh behavior, concurrent views, browser closure and expiry. The one-write probe supplies no automatic presence tracking.
