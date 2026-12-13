# Waiting Cache Prefix Fix

## 1. Scope

This fixes the launcher’s implementation of [agents T§5.7](v0.2/workflowagents_spec_technical.md#57-prompt-cache) and [workflow T§4.6](v0.2/workflow_spec_technical.md#46-title-prefixes). The existing behavior is specified in [agents F§5.3](v0.2/workflowagents_spec_functional.md#53-prompt-cache) and [workflow F§4.6](v0.2/workflow_spec_functional.md#46-card-title-prefix). The relevant sections already describe the intended behavior.

## 2. Turn completion

- Both launcher paths may record a turn end in `working`, `suspending`, or `waiting_human`. The last state covers an agent that has sent `waiting` through `kankan ask` and is still finishing its turn. Preserve the existing screen recording in other launcher states for adapters without a status channel.
- `Launcher.read_status_events` retains the active status period’s existing interpretation of the latest event. A `ready` event records the event time converted to wall time. Startup and confirmation keep their bounded listeners as described in [agents T§5.5](v0.2/workflowagents_spec_technical.md#55-writes-and-confirmed-delivery).
- `Launcher.track_turn` records the wall time of an observed working-to-ready screen transition when no status period is listening, including on a status-capable adapter. Use `status_listening` as the live indicator. Keep updating the working/ready screen history during status periods. Run the existing question-card journal and commit check before evaluating the screen timestamp, since that check can put an answered card into `waiting_human` or release the card on a handoff. Reset the screen history when an agent process is spawned so the first ready screen of a restarted process cannot finish its predecessor’s turn.
- A prompt confirmed by the status channel's `busy` sequence counts as a working screen for the next transition, so a turn too short for the screen to show working still ends at the next ready screen. The screen of the confirming poll was captured before the status was read, so it ends no turn and does not update the screen history: only a ready screen captured in a later poll ends the turn, unless a `ready` event read with the `busy` one already recorded it. Confirmations by the screen or by activity do not count as a working screen, so a question card's turn-end check never runs before its screen shows the turn.
- Reset a launcher-local flag at the start of each `step`. Set it when the status path records a turn end. If delivery checking then closes the listener on the same poll that sees the ready screen, the screen path uses the flag to preserve the event timestamp. When the listener closes without recording a turn end in that poll, the screen transition can supply it.

## 3. Prefix refresh and expiry

Persist `turn_ended_at` through the existing instance state update before refreshing the prefix. After either path records a turn end, call `Launcher.refresh_prefix` if the derived state is `waitinguser`. Both paths use the same record-and-refresh behavior. If the `waiting` signal is processed after the end is recorded, the existing derived-state transition refreshes the prefix when the launcher enters `waiting_human`. If a ready status event is read before a forwarded prompt is confirmed in the same poll, that derived-state transition may write the working prefix after the waiting prefix refresh.

Reuse `promptcache.warm` for exact and estimated expiry. `Launcher.step` already calls `board_check` for held cards before dispatching to `forward.step` in `waiting_human`. On its `wait_poll_seconds` cadence, `board_check` calls `refresh_prefix` after its usual ownership and card checks. This covers expiry during an uninterrupted wait, including when there are no new comments or screen changes. The existing `prefix_written` check avoids duplicate title writes and preserves manual prefix removal until the wanted prefix changes. Title updates use the existing live read and rename paths.

## 4. Verification

Use an in-process launcher with a status-capable fake adapter, controllable monotonic and wall clocks, and a fake board. Verify timestamp and title changes in the normal poll loop after prompt confirmation, during the `waiting` signal, at the turn’s ready screen, and on the next scheduled board check after expiry. Cover a ready status event while waiting and timestamp precedence when a ready screen coincides with listener closure. Check the launcher’s title updates for a Claude Code adapter with and without an exact reading and the recorded turn end for an answered question card.
