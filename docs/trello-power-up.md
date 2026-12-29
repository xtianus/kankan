# Set up the kankan Trello Power-Up

The optional **kankan** Power-Up is designed to report recently open card details using browser files hosted on GitHub Pages and shared Power-Up data stored by Trello. This guide sets up a one-write probe for that design. Automatic refresh and consumption by the installed kankan CLI are pending live verification and implementation.

Use a disposable board for setup and verification. You need a board owner who can create and enable apps in its workspace, a separate writer and read-only observer for validation, and the separate [kankan bot account](developer-manual.md#32-api-key-and-token) that reads board snapshots. The workspace app that renders the Power-Up is separate from the bot's API-only app.

## 1. Configure GitHub Pages

In [`xtianus/kankan`](https://github.com/xtianus/kankan), keep the website at `site/index.html`, the static Power-Up files under `site/power-up/`, and the manuals in `docs/`. In the repository’s **Settings → Pages → Build and deployment**, set **Source** to **GitHub Actions**. [GitHub Pages publishing options](https://docs.github.com/en/pages/getting-started-with-github-pages/configuring-a-publishing-source-for-your-github-pages-site)

Save this workflow as `.github/workflows/pages.yml`.

```yaml
name: Publish kankan site

on:
  push:
    branches: [main]
    paths:
      - 'site/**'
      - '.github/workflows/pages.yml'
  workflow_dispatch:

permissions:
  contents: read
  pages: write
  id-token: write

concurrency:
  group: pages
  cancel-in-progress: false

jobs:
  deploy:
    runs-on: ubuntu-latest
    environment:
      name: github-pages
      url: ${{ steps.deployment.outputs.page_url }}
    steps:
      - uses: actions/checkout@v4
      - uses: actions/configure-pages@v5
      - uses: actions/upload-pages-artifact@v3
        with:
          path: ./site
      - uses: actions/deploy-pages@v5
        id: deployment
```

The workflow deploys when changes to `site/` or the workflow reach `main`. You can also run it from the **Actions** tab. The contents of `site/` become the root of the published site. [GitHub's static Pages workflow](https://github.com/actions/starter-workflows/blob/main/pages/static.yml)

## 2. Create and enable the Trello app

1. As the board owner, open [Trello app administration](https://trello.com/apps/admin), choose **New**, and select **My app will use Power-Up capabilities**. Name the app **kankan** and select the disposable board’s Workspace so the private app is available on that board. Fill in the requested author and contact fields. [Trello app administration](https://developer.atlassian.com/cloud/trello/guides/power-ups/managing-apps/)
2. Set **Iframe connector URL** to `https://xtianus.github.io/kankan/power-up/index.html`.
3. If the app opens on the **OAuth 2.0** tab, leave it unconfigured. This setup uses the signed-in Trello member’s board permissions through the Power-Up client library. It requires no OAuth client ID, secret, callback URL or scopes. To edit the iframe connector URL later, use **Basic Information**. The bot uses its existing API credentials to read the data. [Trello Power-Up storage and permissions](https://developer.atlassian.com/cloud/trello/power-ups/client-library/getting-and-setting-data/#write-permissions)
4. In **Capabilities**, enable **Card Back Section** and record the Power-Up ID from the app administration page. The ID lets you identify the app’s records in the bot’s response. [Trello card section behavior](https://developer.atlassian.com/cloud/trello/power-ups/capabilities/card-back-section/)

## 3. Publish the test connector

Copy `index.html`, `connector.js`, and `icon.svg` from the [connector example](examples/trello-power-up/) to `site/power-up/`. Create `site/power-up/section.html` with this one-write probe.

```html
<!doctype html>
<title>kankan presence probe</title>
<script src="https://p.trellocdn.com/power-up.min.js"></script>
<button id="probe">Write test timestamp</button>
<script>document.querySelector("#probe").onclick = () => window.TrelloPowerUp.iframe().set("card", "shared", "presenceProbeAt", Date.now());</script>
```

When the files reach `main` and the Pages workflow succeeds, confirm the iframe connector URL loads. On the disposable board, select **Power-Ups → Add Power-Ups** and add **kankan** from the Workspace’s custom apps. Open a test card as a signed-in writer and check that its kankan section shows the test button. [Trello board enablement](https://support.atlassian.com/trello/docs/enabling-power-ups/)

## 4. Verify Trello storage and polling

The proposed version serves the Power-Up from GitHub Pages and stores a last-seen timestamp in each Trello card’s shared Power-Up data. Opening a card starts periodic refreshes. Closing it stops refreshes and leaves the timestamp to expire at the bot’s configured fast-poll window timeout. Per-card storage lets different cards update independently. Two views of the same card refresh the same timestamp, so one view closing leaves the other free to keep refreshing.

The iframe can cache the last successful write using one `localStorage` key per board and card to reduce duplicate writes within a browser profile. The poller reads from Trello. It needs to see each timestamp before it ages out, so verify how the normal polling interval, refresh interval and fast-poll window interact. A brief open can fall between polls.

### What the live board read confirmed

The kankan test bot read an open probe card via the normal board endpoint. Adding `card_pluginData=true` to the request returned a `pluginData` array on the nested card in the same response. The array was empty. A direct card plugin-data read also returned an empty array, and the probe card was archived after testing. This confirms the response shape with the existing bot credentials. A populated timestamp from the separate Power-Up app still needs verification. [Trello board API](https://developer.atlassian.com/cloud/trello/rest/api-group-boards/#api-boards-id-get)

### Verify the remaining behavior on a disposable board

The board read was tested before the custom app was enabled and while the Pages connector returned HTTP 404. To complete the test, publish a static test connector and enable its custom app on the disposable board.

1. With the card open as a writer, click **Write test timestamp** once. Repeat the board read with `cards=open&card_pluginData=true` under the existing bot credentials. Check the nested card for the timestamp and identify its owning Power-Up.
2. Check how the section remounts after the write. Trello reloads the card section iframe when card plugin data changes. Test periodic refresh with the last successful write carried across remounts, and check that mounting a section does not trigger an immediate write and reload cycle. Check that the refresh still works if browser storage is unavailable. [Trello card section behavior](https://developer.atlassian.com/cloud/trello/power-ups/capabilities/card-back-section/)
3. Open two different cards in separate browser sessions, then open the same card in both. Confirm the bot sees both card IDs, closing one view leaves the other refreshing, and the timestamp ages out after the last view closes or the browser is terminated. Observe the first read at the ordinary polling cadence and expiry at the configured fast-poll window timeout.
