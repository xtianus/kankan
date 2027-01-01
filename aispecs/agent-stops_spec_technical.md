# Agents that stop before finishing — technical specification

How kankan and its agents implement [agents that stop before finishing F§1–F§9](agent-stops_spec_functional.md). It changes `kankan yield` ([skills T§5.1–T§5.2](workflowskills_spec_technical.md#51-identification-and-checks-common-to-all), [strong-weak T§5](strong-weak_spec_technical.md#5-the-kankan-partner-command), [suite warden T§6](suitewarden_spec_technical.md#6-the-kankan-suite-command)), the instance state ([agents T§4.6](workflowagents_spec_technical.md#46-instance-state)), launcher inactivity and suspension ([agents T§5.6](workflowagents_spec_technical.md#56-suspension), [T§5.10](workflowagents_spec_technical.md#510-inactivity)), `kankan status` ([operations T§9.1](workflowops_spec_technical.md#91-kankan-status)), the `kankan-workflow` and `kankan-review` skills ([skills T§4.1](workflowskills_spec_technical.md#41-kankan-workflow), [T§4.4](workflowskills_spec_technical.md#44-kankan-review)), and replaces the launcher reminder mechanism of [background work T§3](background-work_spec_technical.md#3-the-launcher) while keeping its adapter `background` key ([T§2](background-work_spec_technical.md#2-adapter-key-background)), `kankan note` suspension exemption ([T§3a](background-work_spec_technical.md#3a-kankan-note-while-suspended)) and `kankan adapter check` ([T§4](background-work_spec_technical.md#4-kankan-adapter-check)).

## 1. Refusing `kankan yield` without a suspension

**Implements F§2.** Changes `kankan/agentcmds.py`, `kankan/launcher.py` and `kankan/messages.py`.

### 1.1 Suspension check, live read and ordering

`agentcmds.yield_(ctx, key)` accepts a yield only when the card is suspended for the bound task. Suspension eligibility is checked **before** active-partner checks, clean-worktree checks, full-test-run cancellation, worktree detachment, or record writes:

1. **Rerun after ambiguous failure.** `_remember(ctx, key, value, extra={"cause": cause})` stores `cause` in `state.task["command"]`. When `ctx.rerun` is true and `state.task["command"].get("cause")` is a string, `yield_` reuses that `cause` and skips the live suspension check so that a retry after a lost transaction response still converges via `cards.same_effect` even if `HOLD` was removed meanwhile.
2. **Delivered terminal suspension.** Helper `_delivered_suspend_cause(state, task_id) -> Optional[str]` returns `state.task.get("suspend_cause")` when `state.task` is present, its `"id"` equals `task_id`, and `"suspend_cause"` is a non-empty string. It intentionally does **not** read `state.suspend_requested`: `suspend_requested` means only that a board check queued a suspension request not yet pasted to the terminal. `Launcher.send_suspension` persists `state.task["suspend_cause"]` (and updates `self.task["suspend_cause"]`) **before** calling `self.paste(...)` ([§1.2](#12-delivery-protocol-partners-suite-tickets-and-pending-suspensions)), so an agent that runs `kankan yield` as soon as the pasted text hits its terminal always finds `suspend_cause` on disk, even if `HOLD` was removed a moment later (F§8 test 5). A launcher restart kills the old agent process and starts a fresh task ID (`<assignment>-<restarts>`) with a fresh prompt, which ends the previous task in F§2's sense; `resume_held` dropping `suspend_cause` matches F§2 ("lasts until the card is given back or the agent's task on it ends"). When `_delivered_suspend_cause` returns a reason, `yield_` accepts it with `cause = YIELD_CAUSES.get(reason, "yield")` without needing a live board read.
3. **Live board check.** When no delivered suspension is recorded, `yield_` calls `live_suspension(project, card_id, record)` under `project_lock(project.paths)` after `_still_bound(ctx)`. It reads `fresh = project.board.card(card_id, LIVE)` (never through `locked_card`, which raises `ineligible` on archived or deleted cards):
   - `fresh is None or fresh.closed or fresh.board_id != cfg.board_id` → reason `"gone"` (`cause = "user_move"`);
   - `fresh.list_id != cfg.lists.get(record.stage)` → reason `"moved"` (`cause = "user_move"`);
   - `cfg.labels["hold"] in fresh.label_ids` → reason `"hold"` (`cause = "hold"`);
   - `record.stage == "analysis" and record.kind == "task" and cfg.labels["question"] in fresh.label_ids` → reason `"question"` (`cause = "question"`).
   - A transient Trello or network failure from `project.board.card` propagates as `network_error`/`trello_error` rather than falsely refusing.
4. **Refusal.** When none of the above holds:
   - Clear any stale `state.suspend_requested` for `ctx.task["id"]` under `state_lock` (closing the window between `HOLD` removal and the next `board_check`, so an immediately following `kankan task`, `wait` or `suite` does not tell the agent to yield).
   - Log `yield_refused` (`ctx.log("yield_refused", phase=ctx.phase, kind=ctx.kind)`, which includes `instance`, `card`, `task`).
   - Raise `KankanError(Status.NEEDS_ACTION, messages.AGENT_YIELD_NOT_SUSPENDED.format(way_out=messages.way_out(ctx.phase, ctx.kind)))`.
   - Nothing changes on the card, the record, the worktree, `task_activity`, any active partner, or any open full test run.
5. **Accepted yield.** Once a suspension reason is established:
   - If `ctx.phase in PARTNER_PHASES`, enforce `partners.require_none_active(ctx.project, ctx.instance, str(ctx.task["id"]))` so a suspended agent stops its partners before releasing the card (`kankan-workflow` `## Suspension`).
   - When `ctx.phase in PARTNER_PHASES`, call `suitewarden.end_tickets(ctx.project.paths, ctx.instance, messages.SUITE_TASK_ENDED, str(ctx.task["id"]))`, **before** taking `project_lock` for the release. Ending tickets outside `project_lock` avoids holding it during `END_SECONDS` (up to 15 s), and ending them before the release keeps the released record and the `released` signal close together: a board check that finds the card released without a signal takes it for a lost task (F§8 test 3). The run also ends before the worktree is checked, because it can leave files there.
   - If `ctx.kind != "question"`, enforce `require_clean(ctx.worktree)`.
   - Under `project_lock(project.paths)`: re-verify `_still_bound(ctx)` (or reuse the lock acquisition already held for the live read), record `_remember(ctx, key, value, extra={"cause": cause})`, detach a non-question worktree, and write the released record with `cause`.
   - Log `yielded` (`cause=cause`) and write signal `released`.

### 1.2 Delivery protocol, partners, suite tickets and pending suspensions

- **Race-safe `Launcher.send_suspension`.** Before calling `self.paste(...)`, `send_suspension` writes `state.task["suspend_cause"] = reason` (matching `state.task["id"] == task["id"]`) and updates `self.task["suspend_cause"] = reason`, while keeping `state.suspend_requested` set. Immediately after `self.paste(...)` succeeds, it clears `state.suspend_requested = None`, calls `self.note_kankan_message()`, and transitions to `self.set_state("suspending")`. If the agent runs `kankan yield` during or immediately after the paste (even if `HOLD` was removed meanwhile), `suspend_cause` is already on disk and `yield` succeeds. If `paste` fails before reaching the pane, `suspend_requested` stays set so the next step retries once the pane is writable, while if the paste partially reached the pane and the agent yielded, `suspend_cause` authorizes it.
- **The suspension is checked again before it is sent.** A request can wait for a writable terminal while the user undoes the change, and the next scheduled board poll may come later. Once the terminal takes a write, `send_suspension` reads the local record and calls `agentcmds.live_suspension` ([§1.1](#11-suspension-check-live-read-and-ordering) step 3). With a reason it sends the request with that reason, which can differ from the queued one. Without one, or when this instance no longer holds the record, it sends nothing and makes the next `board_check` due at once, which cancels the request or ends the task. When a read fails it logs `board_check_failed`, keeps the request queued and reads again after `wait_poll_seconds` at the earliest (`config_error` is raised). The update that persists `suspend_cause` also requires `state.suspend_requested` to still be this task's, since a refused `kankan yield` clears it.
- **Partner and suite-warden check ordering.** Remove `"yield"` from `agentcmds.PARTNER_RELEASING` and `agentcmds.SUITE_ENDING` (leaving `SUITE_ENDING = frozenset({"block", "fail"})`), and enforce both inside `yield_` after suspension is verified ([§1.1](#11-suspension-check-live-read-and-ordering) step 5). Thus an unsuspended card always gets the F§2 refusal and `yield_refused` audit entry without ending any open test run or being masked by an active partner, while a suspended card still requires no active partners and cancels open test runs on release.
- **Clearing an unsent suspension.** In `Launcher.board_check`, when no live suspension condition (`HOLD`, moved, archived/deleted, `question` in analysis) applies, `cancel_suspension` clears `state.suspend_requested = None` for **all** harnesses (not only `devin`) alongside `state.suspension_logged = None`, while leaving `state.task["suspend_cause"]` untouched (the restoration of `self.recovery.unsent` while a usage-limit recovery holds the card, [agy-quota-resume T§2](agy-quota-resume_spec_technical.md), stays as it is). The guard (`devin`, or such a recovery) was originally written because Devin's `suspension_withheld` draft recovery needed `suspend_requested` cleared; clearing it for every harness is safe because `send_suspension` pastes directly from `suspend_requested` and never queues it in `self.writes`, and an already-delivered suspension lives in `state.task["suspend_cause"]`. `user_action` clears `self.writes` when it queues the request, so it keeps in `Launcher.suspended_writes` the ones not pasted yet (without forwards, which their journal queues again), and `board_check` restores them when the user undid the change before the request was sent; otherwise an approval tick or a restarted agent's task prompt would be lost. They are dropped when the request is sent and when the task ends.
- **Helper `_suspend_cause(state)`.** Unchanged for `task_data` (`hold_wip`), `agentcmds.wait` and `suitewarden`, which continue to see both pending and delivered suspensions.

### 1.3 Shared `<way out>` and refusal text

In `kankan/messages.py`:
- `WAY_OUT_ANALYSIS`: `"If you need an answer from the user, run `kankan ask`. If something prevents you from going on, run `kankan fail`."`
- `WAY_OUT_WORK`: `"If you need an answer from the user, run `kankan ask`. If something prevents you from going on, run `kankan block` or `kankan fail`."`
- `WAY_OUT_INTEGRATION`: `"If something prevents you from going on, run `kankan block` or `kankan fail`."`
- `WAY_OUT_QUESTION`: `"If something prevents you from going on, run `kankan fail`."`
- `way_out(phase: str, kind: str) -> str`: returns `WAY_OUT_QUESTION` when `kind == "question"`, else `WAY_OUT_ANALYSIS` for `"analysis"`, `WAY_OUT_INTEGRATION` for `"integration"`, and `WAY_OUT_WORK` for `"impl"` or `"review"`.
- `AGENT_YIELD_NOT_SUSPENDED`: `"this card is not suspended (no `HOLD`, no move by the user, no request from kankan), so it cannot be given back. Unfinished work is no reason to stop: go on with the task until it is finished. {way_out}"`

## 2. Terminal user-activity detection

**Implements F§3 ("When the user is at the terminal").** Changes `kankan/tmux.py`, `kankan/launcher.py`, `kankan/forward.py` and `kankan/suitewait.py`.

### 2.1 Ground truth from tmux

Observed on tmux:
- A newly created detached session sets `#{session_activity}` equal to `#{session_created}`, `#{session_last_attached}` to `""` (empty), and `#{session_attached}` to `0`.
- When a client attaches, `#{session_last_attached}` and `#{session_activity}` both become the attach timestamp (epoch seconds) and `#{session_attached}` becomes `1`. Leaving the client attached without typing does not advance either timestamp.
- When the attached user types, `#{session_activity}` advances past `#{session_last_attached}` (kankan's `paste-buffer` and `send-keys` do not change either).
- When the client detaches, `#{session_last_attached}` and `#{session_activity}` are retained and `#{session_attached}` drops to `0` (the `d` of `Ctrl-B d` advances `#{session_activity}` at the same moment `#{session_attached}` drops to `0`).
- The prefix key `Ctrl-B` alone advances `#{session_activity}` while `#{session_attached}` is still `1`, so a detach can be seen halfway, when it looks like typing.

### 2.2 `Tmux.terminal_activity`

Add `@dataclass(frozen=True) class TerminalActivity` (`attached_at: Optional[float]`, `activity: Optional[float]`, `attached: bool`) and `Tmux.terminal_activity(self, session: str) -> TerminalActivity` in `kankan/tmux.py`:
- Runs one `display-message -p -t =<session>: #{session_last_attached}\t#{session_activity}\t#{session_attached}` (`check=False`).
- Returns `TerminalActivity(None, None, False)` when the command fails or `session_last_attached` is empty/non-digit (never attached).
- Otherwise returns `attached_at = float(parts[0])`, `activity = max(attached_at, float(parts[1]))` (when `parts[1].isdigit()` else `attached_at`), and `attached = parts[2].isdigit() and int(parts[2]) > 0`.

In `tests/launcher_fakes.py`, `FakeTmux` keeps `self.activity` (typing timestamp), `self.attached_at: Optional[float] = None`, and `self.attached: bool = False`, and implements `terminal_activity(session)`:
- When `self.attached_at is not None`: returns `TerminalActivity(self.attached_at, max(self.attached_at, self.activity) if self.activity is not None else self.attached_at, self.attached)` (so a test setting `attached_at = t; activity = None; attached = True` simulates attach-only without typing!).
- When `self.attached_at is None` and `self.activity is not None`: returns `TerminalActivity(self.activity - 1, self.activity, True)` (so existing tests that set `tmux.activity = now` simulate real typing while attached).
- When both are `None`: returns `TerminalActivity(None, None, False)`.

### 2.3 Detecting user presence and terminal-started turns

`Launcher` keeps `USER_RECENT_SECONDS = 60.0` and in-memory fields:
- `self.kankan_message_wall: float` — wall time of the last kankan work message (initialized at start/task begin).
- `self.seen_terminal_activity: Optional[float]` — latest `TerminalActivity.activity` already observed while attached (initialized from `terminal_activity().activity` at each kankan work message, so pre-existing activity before kankan's message is ignored).
- `self.terminal_input_seen: Optional[tuple[float, float]]` — a key not yet confirmed as typing: its `activity` and the monotonic time at which a step first saw it.
- `self.terminal_turn: bool = False` — true when the user typed a message in the terminal after the last kankan work message.

Detection rules:

1. **Continuous typing watch while holding a working/suspending task.** `Launcher.track_terminal_input(self)` runs on every `working()` step (and before early returns from `dialog`/`screenwatch` while `self.state in ("working", "suspending")`), regardless of whether `cls.state` is `working`, `ready`, or `unknown`:
   - Reads `ta = self.terminal_activity()`.
   - Unless `ta.attached` is true and `ta.activity > ta.attached_at` (both known), it drops `terminal_input_seen`: the client is gone, so the key was the prefix of a detach. It also drops a `terminal_input_seen` not later than `ta.attached_at`, which belongs to a client that left between two steps.
   - When `ta.activity` is later than `seen_terminal_activity`, it keeps it there. If it is not earlier than `math.floor(self.kankan_message_wall)`, the first such key becomes `terminal_input_seen`, and a second one while the first is unconfirmed sets `terminal_turn = True`.
   - Without a new key, `terminal_turn` becomes `True` once `TERMINAL_INPUT_CONFIRM_SECONDS = 5.0` passed since `terminal_input_seen` was seen, with the client still attached.
   - No reminder is written while a key is unconfirmed: that key is later than the stop, so rule 3 holds.
   - Why this handles all cases cleanly:
     - **Typing while working** (interrupting + retyping between two polls, or queueing a prompt while Claude Code works): `ta.attached` is true and `ta.activity > ta.attached_at`, so `terminal_turn` becomes `True` with the next key or after five seconds, even if kankan never observes an intermediate `ready` frame or sees an `unknown` flicker.
     - **Attach-only to watch**: `ta.activity == ta.attached_at`, so `terminal_turn` stays `False`.
     - **Attach to watch then `Ctrl-B d` detach**: while attached `ta.activity == ta.attached_at`; on the detach step `ta.attached` is `False`, so the `Ctrl-B d` activity jump is **not** counted as typing a prompt. A step between the two keys sees only an unconfirmed key, which the detach drops. Waiting more than five seconds between the two keys counts as typing.
     - **Type within about a second, then detach within five seconds**: not recognized when the steps saw at most one advance of `activity` before the detach, since this looks the same as a user who only watched and pressed `Ctrl-B d`. The agent can then be reminded at its next stop.
2. **Explicit terminal transitions.** `self.terminal_turn = True` is also set whenever kankan transitions to `working` on terminal input:
   - `forward.step`: `resumed_from_terminal` (`waiting_human → working`);
   - `suitewait.step`: client input leaving `waiting_tests → working`;
   - `Launcher.recover_delivery`: user typed the prompt after a failed delivery.
3. **Recent attach or typing (`user_at_terminal`).** `Launcher.user_at_terminal(self) -> bool` is true when `self.terminal_turn` is true, **or** when `self.stopped_wall is not None` and `(ta := self.terminal_activity()).activity is not None` and `ta.activity >= math.floor(self.stopped_wall - USER_RECENT_SECONDS)` (opened the terminal, typed or detached with `Ctrl-B d` less than a minute before the stop, or at any time since: after a detach, tmux does not tell its keys from others).
4. **Reset.** `self.terminal_turn` is reset to `False` (with `self.terminal_input_seen` dropped and `self.kankan_message_wall` / `self.seen_terminal_activity` refreshed) by `note_kankan_message()`, `begin_task()`, `after_login()`, `end_task()`, and `drop_reassigned_task()`.

## 3. Launcher stop tracking, reminders and `Error`

**Implements F§3, F§4, F§5.** Replaces [background work T§3](background-work_spec_technical.md#3-the-launcher). Changes `kankan/instancestate.py`, `kankan/launcher.py`, `kankan/messages.py`, `kankan/approvalwait.py`, `kankan/suitewait.py`, `kankan/forward.py`.

### 3.1 Instance state (`InstanceState.stopped`)

In `kankan/instancestate.py`:
- Remove `background_reminder: Optional[str] = None` (unknown-key tolerance in `InstanceState.from_dict` safely ignores it in existing state files).
- Add `stopped: dict[str, Any] | None = None`: `{"since": "<ISO UTC>", "reminded_at": "<ISO UTC>" | None}` while the instance has been stopped for at least `STOPPED_STATUS_SECONDS` (60 s), `None` otherwise.

### 3.2 Launcher fields and constants

In `kankan/launcher.py`:
- `REMINDER_DELAY_SECONDS = 120.0` (2 minutes, not configurable).
- `STOPPED_STATUS_SECONDS = 60.0` (1 minute, threshold before publishing `InstanceState.stopped`).
- `USER_RECENT_SECONDS = 60.0`.
- Per-launcher in-memory fields:
  - `self.ready_since: Optional[float] = None` — monotonic start of the current reminder or `Error` wait.
  - `self.stopped_mono: Optional[float] = None` — monotonic time of the first stop of the current continuous `ready` period (preserved across a reminder when the agent stays `ready`).
  - `self.stopped_wall: Optional[float] = None` — wall time (`_wall()`) of that first stop.
  - `self.stopped_published: bool = False` — whether `InstanceState.stopped` is currently persisted by this launcher.
  - `self.reminder_attempted: bool = False` — set before `paste` so a failing paste never loops trying to send a second reminder for the same kankan message.
  - `self.reminded_wall: Optional[float] = None` — set **after** `paste` succeeds, so status, audit log, and `"also after a reminder"` in `Error` are truthful when a paste fails.
  - `self.terminal_turn: bool = False`, `self.kankan_message_wall: float`, `self.seen_terminal_activity: Optional[float]`, `self.terminal_input_seen` ([§2.3](#23-detecting-user-presence-and-terminal-started-turns)).
  - `self.inactivity_reported: bool = False` — true once `Error` has been successfully posted for the current stop episode; reset to `False` when `cls.state == "working"` (or on a new kankan work message, task start, or login recovery).
  - `self.inactivity_reports: int = 0` — count of `inactivity` reports begun in this task, including one whose outcome stayed uncertain.
  - `self.pending_inactivity_op: Optional[str] = None` — stable `op_id` (`f"inactive-{task['id']}-{self.inactivity_reports}"`) held across transient Trello retry attempts for the current stop episode; cleared once `labels.set_label` succeeds or when the stop ends ([§3.4](#34-clearing-stop-state-clear_stopped)), but kept while the screen is only unrecognized, so that a retry after a screen flicker does not post a second comment. Across launcher restarts `resume_held` increments the restart counter in `task["id"]`, so a restarted launcher's `op_id` never collides with a pre-crash comment.
  - `self.next_inactivity_retry: float = 0.0` — monotonic throttle (`wait_poll_seconds`) for retrying a failed `labels.set_label`.

### 3.3 What resets the reminder allowance (`note_kankan_message`)

`Launcher.note_kankan_message(self)` sets `self.reminder_attempted = False`, `self.reminded_wall = None`, `self.terminal_turn = False`, `self.kankan_message_wall = _wall()`, `self.seen_terminal_activity = self.terminal_activity().activity`, `self.terminal_input_seen = None`, `self.inactivity_reported = False`, `self.pending_inactivity_op = None`, and calls `self.clear_stopped()`. It is called at every message kankan writes to set the agent to work:

1. `Launcher.complete_write`: whenever `write is not None and write.kind in ("prompt", "forward")` (covers initial/restarted task prompt, forwarded user comments/attachments, question-card turn prompts, question-label-removed prompts, suite-warden test results and time-over prompts, Devin confirmed prompts, and status-channel-confirmed approval ticks).
2. `Launcher.flush`: when `self.awaiting is None` and the popped `write.kind == "forward"` (approval ticks on harnesses without status-channel confirmation for `"forward"`, such as Claude Code and Devin).
3. `forward.reconcile_uncertain`: when Devin's uncertain forward is confirmed by transcript echo.
4. `Launcher.send_suspension`: after `paste` succeeds.
5. `auto_resume` and `overload_resume`: after a `resume` or a suspension request that the recovery types is submitted ([auto-resume T§4](auto-resume_spec_technical.md#4-typing-a-text)).

Non-work writes (`new_conversation`, `exit_command`, `/usage`, dialog/trust keys, `keys:` answers, and the reminder itself) do **not** call `note_kankan_message()`.

### 3.4 Clearing stop state (`clear_stopped`)

`Launcher.clear_stopped(self, *, keep_report=False)` resets `self.ready_since = None`, `self.stopped_mono = None`, `self.stopped_wall = None`, and `self.pending_inactivity_op = None` unless `keep_report` is true, and when `self.stopped_published` is true sets `self.stopped_published = False` and clears `state.stopped = None` via `update()`.

Stop state is cleared (both in-memory fields and persisted `state.stopped = None`):
- in `Launcher.start` (`reset` callback) so a crashed launcher leaves no stale `stopped` on disk;
- in `Launcher.set_state` whenever `state not in ("working", "suspending")`: resets in-memory `ready_since`, `stopped_mono`, `stopped_wall`, `stopped_published`, `pending_inactivity_op` AND sets `s.stopped = None` in the same `update()` callback (automatically covering `waiting_human`, `waiting_tests`, `limited`, `logged_out`, `closing`, `idle`, `starting`, `stopping`; time spent `limited` or `logged_out` is excluded from inactivity, so returning from a limit or logout begins any future stop anew);
- in `Launcher.after_login`: calls `clear_stopped()` and resets `reminder_attempted = False`, `reminded_wall = None`, `terminal_turn = False`, `inactivity_reported = False`, `pending_inactivity_op = None` (matching `ready_since` and `inactivity_reported` already cleared there);
- in `approvalwait._check`'s `persist` callback (`state.stopped = None`) and `approvalwait._recovered` (`launcher.clear_stopped()`);
- in `Launcher.handle_signal` (covering `continue` as well as transitions out of `working`);
- in `Launcher.end_task` and `Launcher.drop_reassigned_task` (which also reset `reminder_attempted`, `reminded_wall`, `terminal_turn`, `inactivity_reported`, `inactivity_reports`, `pending_inactivity_op`);
- in `Launcher.step` when `dialog` is true or `screenwatch.step` returns true (so an unrecognized screen or dialog is never shown as `stopped`), and in `harness_step` when it shows a harness prompt;
- in `Launcher.outage_step` while `working` or `suspending` with a screen that is not ready (`went_on`), since `kankan status` and the next stop's timer do not depend on the board;
- in every step while a temporary error of the model service is open, where `outage_step` also skips `outage_stop` ([auto-resume T§7](auto-resume_spec_technical.md#7-temporary-errors)).

**A stop during an outage.** `Launcher.outage_step` also calls `Launcher.outage_stop` on a ready screen in `working` or `suspending`: it sets `stopped_mono` and `stopped_wall` and publishes the stop after `STOPPED_STATUS_SECONDS`, unless there is no task, a harness episode is open, the task is unstarted or still to be reconciled or resumed, or a write is queued; a signal of the task waiting to be taken clears the stop instead. It leaves `ready_since` unset, so the reminder and `Error` of a stop that began in the outage are timed from the first step after it: `suitewait.forgotten` and `approvalwait.step` then have their own delays to put the agent back to waiting before any reminder.

### 3.5 Precedence before `check_inactivity`

`Launcher.working(cls)` runs `track_terminal_input()`, then keeps its existing order: `take_signal` → `send_suspension` → `harness_step` → `suitewait.forgotten` → `approvalwait.step` → `check_inactivity`:
- **Suspension that cannot be written.** When `send_suspension` does not write the request (the user is typing, a draft in the composer, a live check that fails), `harness_step` and then `check_inactivity` still run, so a harness prompt becomes its question and the stop is published and reported. Its reminder branch is skipped while the request is queued in state `working`, and `send_reminder` aborts when one arrives in between.
- **Unstarted tasks.** `check_inactivity` returns early (calling `clear_stopped()`) whenever `self.unstarted()` is true (for example, when `give_back` failed on a dirty worktree and set `unsent_pending` with `writes` cleared, so an agent that never received the task prompt is never reminded or reported).
- **Harness prompts.** `check_inactivity` returns early (calling `clear_stopped()`) whenever `self.harness_episode is not None`, so a stop after a harness prompt always becomes a harness question after `harness_ready_seconds` and never gets a reminder or `Error`, however long `harness_ready_seconds` is set (F§8 test 15).
- **Forgotten suite wait.** `idle_ready_minutes` is an integer with minimum 1 (`kankan/tune.py`), so the shortest possible reminder delay is 60 s — equal to `suitewait.FORGOTTEN_SECONDS` (60 s). To prevent the 1 s `next_suite_check` throttle in `suitewait.forgotten` from letting a 60 s reminder slip ahead of `forgotten` when `idle_ready_minutes == 1`, `suitewait.forgotten` bypasses the `next_suite_check` throttle on the first step that crosses `FORGOTTEN_SECONDS` (or `RESUMED_SECONDS` when a wait is active); `suitewait.enter` then transitions to `waiting_tests` and clears stop state.
- **Temporary service errors (overload).** While an error that matches the adapter's `temporary_error` (shipped for Codex only) is open, `working` returns before the harness question, the approval wait and `check_inactivity` ([auto-resume T§7](auto-resume_spec_technical.md#7-temporary-errors)). Other temporary errors that return the harness to its normal `ready` screen without matching `limit` or `logged_out` reach `check_inactivity` as ordinary `ready` screens and receive the reminder.

### 3.6 `check_inactivity` step logic

"Going on" after a reminder (F§4) is observed by `cls.state == "working"`. An agent whose screen stays `ready` after the reminder never went on; its `stopped_since` keeps the first stop's time and `Error` follows `limit` after the reminder.

In `Launcher.check_inactivity(self, cls)`:
1. If `not self.task or self.harness_episode is not None or self.unstarted()`: `self.clear_stopped(); return`.
2. If `cls.state != "ready"`:
   - If `cls.state == "working"`:
     - Set `self.inactivity_reported = False` and `self.pending_inactivity_op = None` (re-arms `Error` reporting for a subsequent stop, F§4 "After the `Error`").
   - `self.clear_stopped(keep_report=cls.state != "working"); return`: an unrecognized screen ends the displayed stop and restarts its timer, but keeps the id of a report whose outcome is uncertain. The `screenwatch.step` branch of `Launcher.step` does the same.
3. Screen is `ready`:
   - `now, wall = clock.monotonic(), _wall()`
   - If `self.stopped_mono is None`: `self.stopped_mono = self.ready_since if self.ready_since is not None else now`; `self.stopped_wall = wall`.
   - If `self.ready_since is None`: `self.ready_since = now`.
4. If `self.inactivity_reported`:
   - If `not self.stopped_published and now - self.stopped_mono >= STOPPED_STATUS_SECONDS`: `self.publish_stopped()`.
   - `return`.
5. Reload `state = self.load()` and read `suspend_cause = agentcmds._delivered_suspend_cause(state, str(self.task["id"]))`. Compute:
   - `idle_seconds = self.setting("idle_ready_minutes") * 60`
   - `limit = idle_seconds * (3 if (self.state == "suspending" or suspend_cause is not None) else 1)`
   - `reminder_delay = min(REMINDER_DELAY_SECONDS, idle_seconds)`
6. **Reminder branch.** When `not self.reminder_attempted`, no suspension request is queued in state `working` and `now - self.ready_since >= reminder_delay` and `not self.user_at_terminal()`:
   - Call `outcome = self.send_reminder(cls, now)` returning one of `"sent"`, `"abort"`, `"cant_write"`, or `"user"`:
     - If `not self.can_write(cls)`: return `"user"` if `self.user_at_terminal()` else `"cant_write"`.
     - Re-capture and re-classify the pane (`fresh = self.screen()`). If `fresh.state != "ready"`: return `"abort"`.
     - If `self.user_at_terminal()`: return `"user"`.
     - Under `state_lock` (`self.update(...)`), re-read `state` atomically to verify:
       - `state.task` still matches `task["id"]`,
       - no signal for `task["id"]` is present in `state.signal`, and
       - no pending suspension (`state.suspend_requested` for `task["id"]`) exists while `self.state == "working"`.
       If any check fails, return `"abort"` without modifying state. Otherwise capture `suspend_cause = agentcmds._delivered_suspend_cause(state, str(task["id"]))` from that reloaded state.
     - Select `(kind, text)` from the first applicable row of F§3:
       1. `suspend_cause is not None` → `("suspension", messages.SUSPEND_REQUEST.format(reason=messages.SUSPEND_REASONS.get(suspend_cause, suspend_cause)))`.
       2. `self._approval_waiting(task)` (reads local `card_ref(task["card"])`, verifies bound `holder`/`assignment`/`stage`, checks `workflow.approval_waiting(record, record.stage) is not None`; uses local record only so reminders need no Trello read, and if the user deleted the approval item Text C directs the agent to `kankan wait` or `done`, which checks live) → `("approval", messages.REMINDER_APPROVAL)`.
       3. `fresh.background is not None` → `("background", messages.BACKGROUND_REMINDER)`.
       4. Otherwise → `("stop", (messages.STOP_REMINDER_QUESTION if task.get("kind") == "question" else messages.STOP_REMINDER).format(way_out=messages.way_out(str(task.get("phase") or ""), str(task.get("kind") or "task"))))`.
     - **Before pasting:** set `self.reminder_attempted = True` and `self.ready_since = now` (so a failing paste never loops and gives a full `limit` before `Error`).
     - **Paste:** call `self.paste(text)` (note: `paste` calls `forget_turn()`, dropping `approval_turn` and `recovered` without touching stop fields).
     - **When the paste fails** (`KankanError` or `OSError`): log `stop_reminder_failed` (card, task, kind, error) and return `"cant_write"`. The error never leaves the step: it would end the launcher and with it the agent.
     - **After paste succeeds:** set `reminded = _wall()`, `self.reminded_wall = reminded`, `self.stopped_published = True`, persist `state.stopped = {"since": iso(self.stopped_wall), "reminded_at": iso(reminded)}`, and log `self.log("stop_reminder", card=task["card"], task=task["id"], kind=kind, text=text, **({"pattern": fresh.background} if kind == "background" and fresh.background else {}))`.
     - Return `"sent"`.
   - If `outcome in ("sent", "abort")`: return (on `"abort"`, do not publish `stopped` or set `Error` on this step so the next step handles the signal, suspension, or screen change).
   - If `outcome in ("cant_write", "user")`: fall through to steps 7 and 8 (so `stopped` is still published at 60 s and `Error` is never permanently suppressed if `can_write` stays false until `limit`).
7. **Publish stopped status.** If `not self.stopped_published and now - self.stopped_mono >= STOPPED_STATUS_SECONDS`:
   - `self.publish_stopped()` sets `self.stopped_published = True` and persists `state.stopped = {"since": iso(self.stopped_wall), "reminded_at": iso(self.reminded_wall) if self.reminded_wall is not None else None}`.
8. **Error branch.** When `now - self.ready_since >= limit`:
   - If `self.task.get("kind") == "question"`: set `self.inactivity_reported = True`; return (no `Error`, no comment; `state.stopped` stays visible until the agent works again or answers).
   - If `now < self.next_inactivity_retry`: return.
   - Allocate stable `op_id`: if `self.pending_inactivity_op is None`, increment `self.inactivity_reports` and set `self.pending_inactivity_op = f"inactive-{self.task['id']}-{self.inactivity_reports}"`. Counting at the allocation gives a later stop its own comment also when the outcome of this one stayed uncertain.
   - Select comment:
     - `messages.NO_SIGNAL_BACKGROUND.format(session=self.session_name(), instance=self.instance)` when `cls.background` is set;
     - else `messages.NO_SIGNAL_REMINDED.format(session=self.session_name())` when `self.reminded_wall is not None`;
     - else `messages.NO_SIGNAL.format(session=self.session_name())`.
   - Call `labels.set_label(self.project, self.task["card"], self.project.cfg.labels["error"], "inactivity", self.store, comment=comment, op_id=self.pending_inactivity_op, attribution=self.attribution(comment))`.
   - On `KankanError`: log `label_failed`, set `self.next_inactivity_retry = now + self.setting("wait_poll_seconds")`, and leave `self.inactivity_reported = False` and `self.pending_inactivity_op` set so the next retry converges with the same `op_id` (`comment_once` deduplicates an ambiguous comment post).
   - On success: set `self.inactivity_reported = True` and clear `self.pending_inactivity_op = None`.

### 3.7 Reminder and `Error` message templates

In `kankan/messages.py`:
- `STOP_REMINDER`: `"kankan: you stopped without telling kankan that your task is finished, or why you cannot finish it. Go on with the task now, in this turn, until it is finished, then run the command that ends your phase. Unfinished work is no reason to stop. If a process you started is still running, wait for it. {way_out} If a kankan command told you to stop, stay stopped: kankan tells the user."`
- `STOP_REMINDER_QUESTION`: same, with `"answer with `kankan answer`, or run `kankan handoff` when the card is to be implemented"` in place of `"run the command that ends your phase"`.
- `BACKGROUND_REMINDER`: unchanged (Text B).
- `REMINDER_APPROVAL`: `"kankan: you stopped without telling kankan why, while a file of this card waits for the user's approval. Do not go past the approval. If you changed the file, commit it and hand it over again. If you only answered a comment, run `kankan wait`. If you need an answer from the user, run `kankan ask`."`
- `NO_SIGNAL`: `"kankan: agent stopped without a signal; it needs a look. Attach to its session (`tmux attach -t {session}`) and tell it to go on."`
- `NO_SIGNAL_REMINDED`: `"kankan: agent stopped without a signal, also after a reminder; it needs a look. Attach to its session (`tmux attach -t {session}`) and tell it to go on."`
- `NO_SIGNAL_BACKGROUND`: unchanged.

## 4. `kankan status`

**Implements F§5.** Changes `kankan/diag.py` and `kankan/messages.py`.

### 4.1 Machine-readable output (`--json`)

In `diag._instance_row`, add two keys to every instance entry:
- `"stopped_since": Optional[str]` — ISO 8601 UTC string from `state.stopped["since"]` when `liveness == "alive"`, `state.state == "working"`, `isinstance(state.stopped, dict)`, and `state.stopped.get("since")` is a valid timestamp; `None` otherwise.
- `"reminded_at": Optional[str]` — ISO 8601 UTC string from `state.stopped.get("reminded_at")` when `stopped_since` is set and `reminded_at` is present; `None` otherwise.
- `"state"` remains `"working"` (never `"stopped"`), so dispatcher capacity checks (`InstanceView.working()`), title prefixes (`prefix.wanted`), and JSON consumers keep working unchanged.

When an agent works again (`cls.state == "working"`) after a reminder and later stops again without a new kankan message, `stopped_since` is the time of the new stop and `reminded_at` is the time of the reminder already sent for the current kankan message, indicating why no second reminder will be written.

### 4.2 Human-readable output

In `kankan/messages.py`:
- `STATUS_STOPPED = "(stopped since {since})"`
- `STATUS_STOPPED_REMINDED = "(stopped since {since}, reminded at {reminded})"`

In `diag._instance_text`:
- Column 3 displays `"stopped"` (padded to width 12) when `row.get("stopped_since")` is not `None`, else `row["state"] or "-"`.
- Appends `STATUS_STOPPED_REMINDED` (when `row.get("reminded_at")` is set) or `STATUS_STOPPED` (otherwise), formatting each timestamp with `_clock(...)` (`YYYY-MM-DD HH:MM` local time), after the cache / status-channel / test-ticket parts and before `(given up)` / `(stop requested)`:
  ```
      review-codex-2         alive       stopped      jl3nhqhZ cache warm until 20:37 (stopped since 2026-12-27 20:07, reminded at 2026-12-27 20:09)
  ```

## 5. Skills

**Implements F§6.** Changes `kankan/skills/kankan-workflow/SKILL.md` and `kankan/skills/kankan-review/SKILL.md`.

1. **`kankan/skills/kankan-workflow/SKILL.md`:**
   - Add a `## Finishing your turn` section (after `## Your phase` and before `## Progress and trouble`) stating:
     - unfinished work is never a reason to end your turn or run `kankan yield`;
     - end a turn of work on a card only after the command that finishes the phase, obeys a suspension (`kankan yield`), asks the user (`kankan ask`), reports a problem (`kankan block`, `kankan fail`), hands over a file that waits for the user's approval (`kankan done`), starts a wait (`kankan wait`, or `kankan suite wait` or `kankan verify` with `waiting: true`) or, on a question card, answers it (`kankan answer`) or hands it over to be implemented (`kankan handoff`) succeeded;
     - the two exceptions: an agent already waiting for the user that receives a `resume` prompt ends the turn with one line saying it still waits and runs no command; an agent told by a kankan command to stop (such as `no_work`, `ineligible`, `not_owner`, `needs_reconciliation`, `config_error`, `internal_error`) stays stopped;
     - `kankan yield` is accepted only when the card is suspended and is refused otherwise;
     - when kankan writes a reminder in the terminal because a turn ended without a signal, continue the task in that turn until it finishes and signal kankan (or wait for any running process, or stay stopped if a kankan command told you to stop).
   - In `### Full test runs with the suite warden`, update `"while yield, block and fail cancel it"` to `"while block, fail and an accepted yield cancel it"`.
   - In `## Suspension`, add one sentence noting that without a suspension, `kankan yield` is refused.
2. **`kankan/skills/kankan-review/SKILL.md`:**
   - In step 2 (after the pass bullets, keeping every existing checked sentence unchanged), add that an incomplete review is never a reason to stop, to run `kankan yield`, or to ask the user whether to go on: make the remaining passes in the same turn and finish with `kankan done --json` or `kankan changes --file <path> --json`.

## 6. Board contract and documentation

- [`aispecs/kanban_requirements.md`](kanban_requirements.md): under `C1`, add that `kankan yield` reads the held card live to verify `HOLD`, a move, an archive/deletion, or `question` on an analysis card when no suspension request was sent to the terminal. No new Trello endpoints are used (`Error` comments and label writes use existing M1 and T3).
- [`docs/user-manual.md`](../docs/user-manual.md): describe `idle_ready_minutes` in the settings table as in `messages.py` (the time counts from the reminder), and update the inactivity bullet under troubleshooting to describe the 2-minute reminder (all stops, approval text, background text, suspension repeat, user-at-terminal suppression), the `Error` comment naming the session and reporting repeated stops after an `Error`, `kankan status` showing `stopped` after one minute, and `kankan yield` requiring a suspension.
- [`aiknowledge/architecture.md`](../aiknowledge/architecture.md): replace the `background_reminder` note with `InstanceState.stopped`, per-message reminders, `Tmux.terminal_activity`, and `yield_` suspension checks.

## 7. Test strategy

Every acceptance test of [F§8](agent-stops_spec_functional.md#8-acceptance-tests) is covered by offline tests indexed in `tests/test_acceptance_index.py` (section 8, tests 1–22):

- `tests/test_agentcmds.py`: F§8 tests 1–2, 4–5 (refused `yield` for reviewer, analyst, implementer, integrator and question card with each `<way out>`, `yield_refused` audit log entry, card/record/worktree/stale `suspend_requested` handling; refused even with a dirty worktree or after `HOLD` was removed before kankan pasted a request; accepted on live `HOLD`, moved card, archived card, deleted card, `question` on analysis task card, and delivered `suspend_cause` after `HOLD` was removed; rerun after ambiguous failure with saved `cause`).
- `tests/test_partners.py`: unsuspended `yield` with an active partner gives the F§2 not-suspended refusal and `yield_refused` audit entry; suspended `yield` (`HOLD`) with an active partner still refuses with the partner error.
- `tests/test_suitewarden.py`: F§8 test 3 (refused `yield` leaves an open full test run running; accepted `yield` on `HOLD` cancels it outside `project_lock`).
- `tests/test_suspension.py`: `send_suspension` persists `suspend_cause` before pasting (a `yield` during the paste succeeds even after `HOLD` is removed); `cancel_suspension` clears `suspend_requested` on all harnesses when `HOLD` disappears before paste; a request whose `HOLD` was removed since the last board poll, or that a refused `yield` cleared, is not sent and authorizes nothing; a failed read keeps it queued; a changed reason is the one sent.
- `tests/test_tmux.py`: real-tmux check for `Tmux.terminal_activity` (detached session returns `(None, None, False)` including after `paste`/`send-keys`; attach sets `attached_at == activity` with `attached=True`; typing advances `activity > attached_at`; detach retains both with `attached=False`; the prefix key alone advances `activity` with `attached=True`).
- `tests/test_limits.py`: F§8 tests 6–19 (update replaced `background-work` tests and add coverage for: 2-minute Text A + full text in audit log + clean completion; ignored reminder → `Error` 10 min after reminder with "also after a reminder" and session; work after reminder then second stop → no second reminder, `Error` 10 min after new stop; `ask`/answer round trip, approval tick, test result, and restart → fresh reminder; Claude Code background shell → Text B at 2 min then `NO_SIGNAL_BACKGROUND`; `suspending` / delivered `suspend_cause` (including moved card and `ask` round trip) → repeated suspension request with real reason at 2 min then `Error` at 30 min; question card → Text A with `kankan answer` at 2 min and never `Error`; user interrupts working agent, types after stop, types while working between polls, or starts multi-minute turn from terminal → no reminder, `Error` at 10 min without "also after a reminder"; attach-only while working or while stopped followed by autonomous resume → reminder still fires; waiting states, `suitewait.forgotten` at `idle_ready_minutes = 1`, `limited` (including stop → limit → ready), `logged_out`, `idle`, `unstarted()` → no reminder; harness prompt with `harness_ready_seconds > 120` → harness question, no reminder; `idle_ready_minutes = 1` → reminder at 1 min, `Error` 1 min after; second stop after `Error` → new `Error` comment with distinct `op_id`; transient board error during `Error` posting → retried with same `op_id` and converges; `can_write` false on ready screen → still publishes `stopped` and reports `Error` at `limit`; pending approval with edited file → Text C, unchanged file → `approvalwait` recovery at 15 s without reminder; signal just before 2 min and atomic recheck under `state_lock` → no reminder; stop during a board outage → published with its own time, reminder timed from the return of the board; screen flicker after an uncertain `Error` comment → same `op_id` and no second comment; paste failure → the launcher goes on, no second reminder, no `reminded_at` in status, and `Error` without "also after a reminder").
- `tests/test_approval_wait.py`: update existing inactivity assertions for the new Text C reminder before `Error` and updated `NO_SIGNAL` text.
- `tests/test_status.py`: F§8 tests 20–21 (`stopped` column and `(stopped since ...)` / `(stopped since ..., reminded at ...)` in text, `state == "working"` with `stopped_since` and `reminded_at` in JSON; stays shown after `Error`; cleared when working again; not shown before 1 minute; not shown when dead or not working).
- `tests/test_instances.py`: replace `background_reminder` with `stopped` in `test_state_has_the_fields_of_agents_technical_4_6`.
- `tests/test_skill_texts.py`: F§8 test 22 (new rules in `kankan-workflow` and `kankan-review`, updated suite-warden `yield` sentence, command/option syntax check passes).
- Verification: `.venv/bin/mypy` exits 0 and full parallel test suite passes.
