# Plan: agent status channel

Specification: [functional](../aispecs/agentstatus_spec_functional.md), [technical](../aispecs/agentstatus_spec_technical.md). `F§`/`T§` below name sections of that pair. Reviewed before writing by the internal advisor and by the Codex advisor; their decisions on stops while awaiting, Q&A ordering, the `closing` clear, stale pipes, retries after a silent drop and label causes are already in the spec (T§4.2, T§5.1, T§5.3, T§5.4, T§5.5, F§4).

Each step leaves the suite green. Steps 1 and 2 fix the observed case on their own and need no channel.

## 1. Screen fallback for Codex (T§5.6)

1. `adapters_default.json`: Codex `ready` becomes the single pattern `←\s*for agents\s*·\s*\? for shortcuts`.
2. Fixtures: add `tests/fixtures/screens/unknown__codex_splash.txt` (the sanitized splash of T§1.1). Check that the fixture tests classify `ready__codex_ready.txt` as ready, `working__codex_working.txt` as working and `limit__codex_usage_limit.txt` as limit: both of the last two also show the hint line, so precedence must hold.
3. Fake agent (`tests/fakes/fake_agent.py`): the Codex `ready` screen gains the hint line `← for agents · ? for shortcuts`. Its old screen (`? for shortcuts` and `› `) becomes the `splash` screen of step 4. Without this change every Codex fake-agent test stops seeing a ready screen.
4. Grep the tests that build a Codex ready screen by hand (`? for shortcuts`) and add the hint line.

## 2. No new-conversation command after a start (T§5.2, F§5)

1. `Launcher`: `fresh_agent` is set by `spawn_agent` and cleared by the first `paste`. `assign()` queues `[PROMPT]` while it is set, otherwise `[new_conversation, PROMPT]`.
2. `QaLauncher.spawn_agent` sets `cleared = True` and `idle_saw_ready = False`, so `track_idle_pane` cannot reset `cleared` before the first conversation. The `clear_before_followup` and `closing` paths keep their command.
3. Tests that expect `/new` or `/clear` after a start: `test_launcher_loop.py`, `test_qa*.py`, `test_qapool*.py`, `test_adapters.py`. Adjust their expectations. Move `test_codex_new_conversation_dialog_answered` to a second task on a warm agent so it still exercises the dialog. Add a unit test of `assign()` with and without `fresh_agent`, and F§9 test 7 (a Claude Code seat gets no `/clear` right after its start).

## 3. Channel core, no I/O: `kankan/agentstatus.py` (T§2, T§4.3)

1. `Event(status, value, at)`. `OscParser` handles both terminators (`BEL`, `ESC \`), keeps a carry-over of at most 4 KB, filters on the OSC number, splits the payload into `key=value`, checks `require` (with the `state=clear` exception) and maps values. An unknown value is reported, not raised.
2. `match(sequence, events, since)`: the sequence's statuses in order, each after the previous one, with other events allowed between them.
3. `StatusConfig`, a typed view of the adapter key, and its validation in `adapters.load_adapter`. A wrong key or type raises `config_error` naming the key. `"status": null` in an override disables the channel; test it through `_deep_merge`.
4. Unit tests: split sequences, both terminators, wrong OSC number, missing or wrong `require`, the 4 KB limit, unknown values, the matcher's ordering, adapter validation, the `null` override.

## 4. Pipe and reader (T§3, T§4)

1. `tmux.Tmux`: `pane_pipe(pane) -> bool`, `pipe_open(pane, command)` (never `-o`), `pipe_close(pane)`. The tests' fake `Tmux` objects get no-op versions.
2. `agentstatus.OscChannel` implements the `Channel` interface: `listen(reason, hard_deadline)`, `events()`, `stop()`, `close()`.
   - It creates the FIFO `<seats>/<seat>.status.fifo` (mode 0600, recreated when not a FIFO) and opens it with `O_RDONLY|O_NONBLOCK`.
   - It refuses to listen when `#{pane_pipe}` is already 1: a user pipe, logged as `status_pipe_busy` once per agent process. It also refuses when the pane is None.
   - It runs `pipe-pane` with `exec timeout -s KILL <s> sh -c 'exec cat > <fifo>'`, quoted with `shlex`, then checks `#{pane_pipe}` is 1.
   - The reader thread uses `select` with 64 KB reads and a bounded queue of 256 events.
   - `stop()` closes the pipe, drains the FIFO to EOF and checks `#{pane_pipe}` is 0. Only one period is open at a time.
3. `listen` can start the reader thread separately (`start_reader()`), so that `spawn_agent` starts it only after `Popen`. `preexec_fn` must not fork while a thread runs.
4. Seat state (`seatstate.SeatState`) gets new fields: `status_period`, `status_last`, `status_silent`, `delivery`, `task_activity`.
   - `Launcher.start` handles a stale `status_period` as T§4.2 says: close the pipe only before its hard deadline, then clear the record.
   - `Launcher.start` also clears `delivery`, `task_activity` and `status_silent` (T§5.5).
   - `shutdown` and `close()` end any open period.
5. Audit events `status_period_opened` and `status_period_closed` (with its reason), and `status_event`. Each period stores its last event in `status_last`.
6. Integration tests on a real tmux server:
   - the pipe is closed after each period;
   - a user pipe is left in place;
   - `timeout` ends the period of a launcher stopped with `SIGSTOP`;
   - after a launcher is killed during a period, the next launcher closes the pipe before the deadline;
   - after the deadline, a user pipe installed meanwhile is kept.

## 5. Fake agent options (T§6)

New scenario options in `fake_agent.py`:

| Option | Behaviour |
|---|---|
| `status: true` | Writes `ESC]7501;state=…:app=codex BEL`: `idle` when ready, `working` per step, `done` after it, `clear` on exit. |
| `startup_blip` | Sends `working`, then `idle`, after the first `idle`. |
| `splash: <s>` | Shows the old ready screen and discards input for `<s>` seconds, then shows the real screen and states `idle`. |
| `status_values` | Overrides a value, for the unknown-value test. |
| step `drop_prompt: true` | Discards the next prompt and states nothing. |
| step `silent_work: true` | Works without stating `working`, for F§9 test 11. |

The `/new` handling also states `idle`, then `working` and `idle` around its dialog answer, as T§1.1 observed.

## 6. Start gate (T§5.1, F§3)

1. `spawn_agent`, when the adapter has `status` and the agent is not `status_silent`:
   - open a start period before `Popen`, with hard deadline `start_timeout_seconds + 10`;
   - start the reader after `Popen`;
   - set `fresh_agent`, and reset `status_silent` (a new agent process listens again).
2. `startup_step` and `restart_step` (phase `ready`) call one helper, `status_gate(cls) -> bool`, before `agent_ready()`.
   - It drains `events()` and opens when the latest event is `ready` and `settle_seconds` have passed after it.
   - It declares the channel silent after `silent_seconds` of ready screen without any event, or on an unknown value. That logs `status_channel_silent` (and `status_value_unknown`) and sets `status_silent`.
   - An `exited` event leaves it to the existing exit handling.
3. The period closes with reason `ready`, `deadline` or `failed`; a failed start also closes it.
4. Tests: F§9 tests 1, 2, 6 and 12, with lowered times in a project adapter override.

## 7. Confirmed writes on a work seat (T§5.3, F§4)

1. Record agent activity:
   - `agentcmds.task`, `note` and `signal` write `task_activity = {task_id, turn, at}`, with `at` from `time.time()`;
   - a helper `activity_since(sent_at)` also counts a pending signal of the task, read without being taken.
2. `Launcher.check_delivery(cls)` runs on every pass in `step`, before the dialog, limit and state dispatch. It matches the period's events against the adapter's sequence, plus the `working` screen (prompt only) and the agent's activity.
   - On a match it pops the write, closes the period (reason `confirmed`) and, after the prompt, enters `working`.
   - On timeout it handles attempt 1 (`write_unconfirmed`) or attempt 2 (`delivery_failed`: the label or a comment alone, `DELIVERY_FAILED` with the 15 last clean lines and backticks replaced, op id `delivery-{task_id}-{n}`).
3. Restructure `flush_assignment`:
   - an awaited write is never pasted again before it times out;
   - the match runs before the stop check and before `refresh_assignment`;
   - a confirmed write opens its period before `paste`;
   - the `clock.sleep(1.0)` between the two writes goes away when the first write is confirmed, and stays otherwise.
4. Stop, `HOLD` or a user move after the prompt was pasted:
   - no `release_unsent` and no retry;
   - the launcher enters `working`, so the existing suspension and stop-after-task paths act on a started task.
5. `messages.DELIVERY_FAILED` and `DELIVERY_RECOVERED` carry the texts of F§4. `labels` accepts the new cause `delivery`.
6. Tests: F§9 tests 3, 4 (first half), 5, 9 and 11; a stop while a prompt is awaited keeps the claim; a card that already has `Error` keeps its cause.

## 8. Recovery after a failed delivery (T§5.4)

1. While `delivery.failed`:
   - a `working` screen drops the pending writes, enters `working`, clears the label for cause `delivery`, comments `DELIVERY_RECOVERED` (op id `delivery-ok-{task_id}-{n}`) and logs `delivery_recovered`;
   - the work launcher's `idle` calls `periodic_board_check`. When `label_set` is set and the card no longer has `label_error`, `delivery` is reset and `delivery_retry_requested` is logged;
   - a stop exits the launcher, keeping the claim and the seat task for a resume. In `idle`, the stop check must come before the `pending_writes` branch returns.
2. Tests: F§9 test 4, second half: typing the prompt in the session recovers the task, and removing the label makes kankan try twice again. A stop after a failed delivery keeps the claim, and the next start resumes the task.

## 9. Q&A seats (T§5.3 Q&A, F§4 Q&A)

1. These writes go through the pending, confirmed mechanism: `open_conversation`, `deliver` and the `clear_before_followup` branch. In `deliver`, `FORWARDED`, `clear_errors` and `set_state("working")` move to the moment of confirmation; a retry pastes the same text with the same turn.
2. The `closing` and `start_silently` clears are confirmed without a card. Once confirmed, `cleared = True`. After two failures, `cleared` stays False and no label is set.
3. While awaiting or failed:
   - `typed_turn`, `take_offer`, `plan_restart` and a member's graceful removal wait;
   - `qapool`'s availability treats the seat as held;
   - recovery by label removal uses the active-card poll in `poll_active`.
4. Code facts to handle:
   - `QaLauncher.step` is a full override: call `check_delivery` there too, before its dialog and state dispatch.
   - `QaLauncher.flush_assignment` checks for a stop before calling `super()`. Move that check after the confirmation match, so a pasted, awaited prompt is not dropped as "stop before prompt".
   - The base `flush_assignment` is reached only from `idle` and reads `held_task`. Retries of `deliver`'s prompt run from `qa_waiting`. Retries of the cardless `closing` and `start_silently` clears run from `closing` and `idle` through a cardless variant of `check_delivery` that never labels.
5. Tests: F§9 test 8; a dropped follow-up gets `Error` and no `Forwarded`; a pool member awaiting a delivery is not offered a card.

## 10. `kankan status` and `adapter check` (T§5.5, F§7)

1. `diag.status` adds `status: <status> <age> ago` or `status: silent` for seats whose adapter has `status`.
2. The `adapter` command in `cli.py` prints the channel parameters and `status_last`. For a screen file, it prints that a file cannot show the channel.
3. Unit tests for both outputs, and F§9 test 10 (the override disables the channel).

## 11. Closing

1. Run `.venv/bin/mypy` (exit 0) and the full suite (`setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal`).
2. Run the live agents test (`tests/live/agents_e2e.py`): a review whose effort change forces a Codex restart, with `status_period_closed` reasons `ready` and `confirmed`.
3. Increment `kankan/VERSION`. `kanban_requirements.md` is unchanged, because no Trello call changes.
4. Documentation:
   - drop "(not implemented)" from both feature files and update `AGENTS.md`;
   - `docs/adapter-notes.md`: the splash, OSC 7501 and the hint line;
   - the user manual: `kankan status` and the delivery `Error`;
   - the developer manual: the fake agent's options;
   - `aiknowledge/architecture.md` and `aiknowledge/testing.md`.
