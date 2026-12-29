# kankan Trello Power-Up — implementation plan

## 1. Verify the setup and lifecycle on a disposable board

Use the [functional specification](../aispecs/trello-power-up_spec_functional.md) and [technical specification](../aispecs/trello-power-up_spec_technical.md) as the acceptance contract. On an authorized disposable workspace and board, prove the minimal Pages connector, card section, and Worker WebSocket upgrade. Verify that the iframe obtains the Trello JWT and sends a close when the card details close or the iframe is discarded. Measure the 5-second appearance and 25-second normal-close bounds from the browser action, allowing for the normal polling interval when observing them. Resolve lifecycle or hosting blockers before documenting support for the tested browser.

## 2. Write the example and guide

Add the static example files under `docs/examples/trello-power-up/`, the separately deployable Worker example under `docs/examples/trello-presence-service/`, and the Python poll example under `docs/examples/`. Exercise view isolation and deduplication, delayed and replayed messages, authentication and permissions, server-side expiry without a close frame, and the poller's unavailable result.

Write `docs/trello-power-up.md` with the Trello and GitHub Pages setup, the separate Worker deployment, credentials and membership requirements, the polling example and troubleshooting. Link it from the developer manual. Record the optional example's Trello API and browser dependencies in the board requirements. Follow the guide end to end using a board owner, a second writer, a read-only observer and the separate bot account. Check concurrent tabs and sessions, close during authentication, browser termination, network loss and reconnect, and disablement. Confirm disappearance after interruption within the functional expiry bound plus one successful poll interval, with no browser cleanup.

## 3. Hand over verified documentation

Record observed timings, supported browser and any measured limitations in the guide. Remove the “(not implemented)” suffix from both specs once the guide and examples are complete. Check links and the staged diff. Use targeted example checks and the disposable-board procedure for this documentation change.

## Affected files

- aispecs/kanban_requirements.md
- aispecs/trello-power-up_spec_functional.md
- aispecs/trello-power-up_spec_technical.md
- docs/developer-manual.md
- docs/trello-power-up.md
- docs/examples/trello-power-up/**
- docs/examples/trello-presence-service/**
- docs/examples/poll-trello-presence.py
