# Set up the kankan Trello Power-Up

The optional **kankan** Power-Up lets a board poller read the IDs of cards whose details are open in the Trello desktop web client. The setup uses a GitHub Pages site for the Trello frames and a Cloudflare Worker for temporary presence. The installed kankan CLI does not consume this signal. The [Python example](examples/poll-trello-presence.py) shows how a poller can read it alongside a normal board snapshot. See [the GitHub Pages-only design](#6-github-pages-only-design) for the Trello storage probe and the remaining browser checks.

Use a disposable board for setup and verification. You need a board owner who can create and enable apps in its workspace, a separate writer and read-only observer for validation, and the separate [kankan bot account](developer-manual.md#32-api-key-and-token) that reads board snapshots. The workspace app that renders the Power-Up is separate from the bot's API-only app.

## 1. Reserve the Pages URL and create the Trello app

### Configure GitHub Pages from `main`

Use the `xtianus/kankan` repository or a fork. Keep the website at `site/index.html`, the static Power-Up files under `site/power-up/`, and the manuals in `docs/`. In **Settings → Pages → Build and deployment**, set **Source** to **GitHub Actions**. [GitHub Pages publishing options](https://docs.github.com/en/pages/getting-started-with-github-pages/configuring-a-publishing-source-for-your-github-pages-site)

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

### Create the Trello app

1. As the board owner, open [Trello app administration](https://trello.com/apps/admin) and create an app named **kankan** with Power-Up capabilities. Select the disposable board's workspace.
2. Enter `https://xtianus.github.io/kankan/power-up/index.html` as the iframe connector URL. For a fork, use `https://OWNER.github.io/REPOSITORY/power-up/index.html`. Use only the origin for the Worker's `PAGES_ORIGIN`, for example `https://xtianus.github.io`.
3. Enable **Card Back Section** in the app's capabilities and record the full Power-Up ID from the app administration page. The connector uses the [card-back-section capability](https://developer.atlassian.com/cloud/trello/power-ups/capabilities/card-back-section/) to load a small frame with a presence notice.

## 2. Deploy the presence Worker

The [service example](examples/trello-presence-service/) uses a Worker and a WebSocket Durable Object. Use Node.js 22 or later and npm with your Cloudflare developer account. Deploy a separate instance for each board you configure.

1. In the service example directory, run `npm ci`. In the `vars` section of `wrangler.jsonc`, set `BOARD_ID` to the board's full 24-character ID, `POWER_UP_ID` to the full app ID, and `PAGES_ORIGIN` to the exact Pages origin with no path or trailing slash. Keep the Durable Object binding and migration in the supplied Wrangler configuration. Run `npx wrangler deploy` to create the Worker and its Durable Object. The endpoints require the secrets in the next two steps.
2. Obtain a read-scoped Trello token for a dedicated service identity with access to the board's memberships and enabled Power-Ups. For a Trello API key, request a token at `https://trello.com/1/authorize?expiration=never&scope=read&response_type=token&name=kankan-presence&key=<key>`. The token follows that identity's board access, so limit the boards the identity can access. Set `TRELLO_API_KEY` and `TRELLO_API_TOKEN` through the interactive `npx wrangler secret put NAME` command, substituting each secret's name.
3. On the machine holding the bot token, call `presence_bearer(bot_token, board_id, power_up_id)` from the Python example. Transfer the result privately to the Worker as `PRESENCE_BEARER` using the same interactive secret command. Recompute and replace that secret when the bot token changes. Keep both values out of terminals that record command history and out of shared logs.
4. Record the deployment's HTTPS origin for polling and the corresponding WSS origin for the browser. Consult [Cloudflare's WebSocket Durable Object example](https://developers.cloudflare.com/durable-objects/examples/websocket-hibernation-server/) and [Wrangler secrets](https://developers.cloudflare.com/workers/configuration/secrets/) for deployment details.

The browser authenticates each view with a short-lived [Trello JWT](https://developer.atlassian.com/cloud/trello/power-ups/client-library/t-jwt/). The Worker checks board access and app enablement, and it keeps a separate connection for each view. The service uses server-issued heartbeat deadlines, so a failed browser or connection cannot leave a permanent record. The presence signal is advisory.

## 3. Publish and enable the Power-Up

Copy only the files in [the static example directory](examples/trello-power-up/) to `site/power-up/`. Set `PRESENCE_ORIGIN` in `site/power-up/config.js` to your WSS origin. Keep the relative asset paths and push the files to `main`. Once the workflow succeeds, confirm the iframe connector URL from section 1 loads and that the browser can fetch the scripts and section icon under the project path. Publish only public settings. The Trello REST credentials and polling bearer belong on the Worker and polling host as described above.

Open the disposable board as owner, select **Power-Ups → Add Power-Ups**, and add **kankan** from the workspace's custom apps. Open a card and check that the kankan section appears. See [Trello's board enablement guide](https://support.atlassian.com/trello/docs/enabling-power-ups/).

## 4. Read presence alongside the board snapshot

Copy the Python example as `poll_trello_presence.py` next to your board poller so it can be imported as a module. Call `read_open_cards(service_origin, board_id, power_up_id, bot_token, current_card_ids)` once per normal board poll. Pass the Worker's HTTPS origin and the non-archived card IDs from the current board snapshot. The example intersects the returned IDs with that snapshot. It runs the HTTPS read in a child process that the poller can terminate at the deadline, including during DNS resolution.

An empty set means the read succeeded with no matching open cards. `None` means presence is unavailable for this poll. Discard any prior result and continue normal board polling with the project's configured `poll_seconds` interval.

## 5. Verify on the disposable board

Live deployment and browser timing checks are pending. Record the browser and version, configured poll interval, elapsed time for each case, and any background-tab limitations before relying on the example. For measurements, inspect the endpoint from the polling host in addition to observing the normal poll so that you can distinguish service delay from the wait for the next poll.

1. Open a card as a signed-in writer with the board already loaded. Confirm the endpoint returns that exact ID within five seconds, and the next successful normal poll reflects it. Close the card details while leaving the board loaded and verify the ID is removed within 25 seconds. Reopen it and verify it returns. Repeat as the observer and check that the observer adds no presence.
2. Open two different cards in separate tabs and one of those cards in a second writer's session. Verify that three views produce two IDs. Close the first view of the duplicated card and confirm both IDs remain. Close its last view and confirm only that card's ID clears.
3. Close details while authentication is in flight. Confirm the view is absent after the close deadline. Force-stop a browser with details open and confirm the ID clears within 60 seconds of the interruption plus one successful poll. Repeat with a network cut, then reconnect while details are still open and confirm presence returns. Repeat after backgrounding or suspending a tab and bringing it back.
4. In an isolated test session with no other views of the card, suppress the browser’s close indication and stop answering challenges. Verify presence expires within 20 seconds of the last accepted challenge’s issue time. Separately deliver a heartbeat after its deadline and replay an already accepted heartbeat. Neither frame should extend presence. Use a disposable session for this check and avoid retaining authentication frames.
5. Disable the app and confirm that views expire and the poll gives an empty result. Check that regular board polling continues. Try an unconfigured board, the wrong Power-Up ID, an invalid polling credential and an unavailable Worker. Each failed read should produce `None`. For a readable board without the app enabled, verify that it cannot produce presence.

If the section does not appear, check the workspace, app capability and connector URL. If the section appears but the reader is empty, check the browser's WebSocket connection, the configured exact origin, writer status, and the service identity's permission to read the board and its enabled apps. For a refused read, check the board and app IDs and regenerate the Worker bearer from the current bot token. Keep raw tokens, JWTs and WebSocket frames containing JWTs out of diagnostic captures.


## 6. GitHub Pages-only design

The proposed version serves the Power-Up from GitHub Pages and stores a last-seen timestamp in each Trello card’s shared Power-Up data. Opening a card starts periodic refreshes. Closing it stops refreshes and leaves the timestamp to expire at the bot’s configured fast-poll window timeout. Per-card storage lets different cards update independently. Two views of the same card refresh the same timestamp, so one view closing leaves the other free to keep refreshing.

The iframe can cache the last successful write using one `localStorage` key per board and card to reduce duplicate writes within a browser profile. The poller reads from Trello. It needs to see each timestamp before it ages out, so verify how the normal polling interval, refresh interval and fast-poll window interact. A brief open can fall between polls.

### What the live board read confirmed

The kankan test bot read an open probe card via the normal board endpoint. Adding `card_pluginData=true` to the request returned a `pluginData` array on the nested card in the same response. The array was empty. A direct card plugin-data read also returned an empty array, and the probe card was archived after testing. This confirms the response shape with the existing bot credentials. A populated timestamp from the separate Power-Up app still needs verification. [Trello board API](https://developer.atlassian.com/cloud/trello/rest/api-group-boards/#api-boards-id-get)

### Verify the remaining behavior on a disposable board

The board read was tested before the custom app was enabled and while the Pages connector returned HTTP 404. To complete the test, publish a static test connector and enable its custom app on the disposable board.

1. With the card open as a writer, make the section iframe write once on an explicit test button click using `t.set("card", "shared", "presenceProbeAt", Date.now())`. Repeat the board read with `cards=open&card_pluginData=true` under the existing bot credentials. Check the nested card for the timestamp and identify its owning Power-Up.
2. Check how the section remounts after the write. Trello reloads the card section iframe when card plugin data changes. Test periodic refresh with the last successful write carried across remounts, and check that mounting a section does not trigger an immediate write and reload cycle. Check that the refresh still works if browser storage is unavailable. [Trello card section behavior](https://developer.atlassian.com/cloud/trello/power-ups/capabilities/card-back-section/)
3. Open two different cards in separate browser sessions, then open the same card in both. Confirm the bot sees both card IDs, closing one view leaves the other refreshing, and the timestamp ages out after the last view closes or the browser is terminated. Observe the first read at the ordinary polling cadence and expiry at the configured fast-poll window timeout.
