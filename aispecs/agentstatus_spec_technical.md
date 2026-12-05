# Agent status channel — technical specification

**Companion:** [`agentstatus_spec_functional.md`](agentstatus_spec_functional.md) — what users observe. **Main specification:** [`spec_technical.md`](spec_technical.md); this file is consolidated into it only when the user asks. `F§n` below names section n of the companion file.

Modules: `kankan/launcher.py`, `kankan/qa_launcher.py`, `kankan/adapters.py` with `adapters_default.json`, `kankan/tmux.py`, a new `kankan/agentstatus.py`, `kankan/seatstate.py`, `kankan/messages.py`, `kankan/labels.py` (new cause), the `status` and `adapter check` commands, and the fake agent of the tests. The feature uses existing Trello calls. [`kanban_requirements.md`](kanban_requirements.md) records that board members can remove `Error` to request delivery again.

## 1. Observed agent behaviour

Observed on 2026-12-03 on the development machine (tmux 3.4, Linux), by running each CLI in a scratch tmux session whose raw output was copied with `tmux pipe-pane`, and by reading Codex's own log (`~/.codex/logs_2.sqlite`, table `logs`).

### 1.1 Codex 0.173.0

**Loading splash.** About 0.35 s after start Codex draws a splash: the header `>_ OpenAI Codex (v0.173.0)` with `loading` in place of the directory, its logo, the composer line `› Ask Codex to do anything` and `? for shortcuts`. Both lines match the default Codex `ready` patterns (`^› (?!\d+\.)`, `\? for shortcuts`). The real interface replaces it 2 to 4 s after start: the status line appears (`… · Starting · …`, then `… · Ready · Context 0% used · …`) together with `← for agents · ? for shortcuts`. In the failure of F§1, Codex's log has its TUI's first request (`tui-project-trust-read`) at 18:12:10.36 and `tui startup initial frame scheduled` at 18:12:10.454, while kankan had classified the pane ready at 18:12:07 and written at 18:12:08 and 18:12:10.

**Input during the splash.** Text pasted during the splash without a submit key was kept in every trial. The sequence kankan uses, `/new` + Enter then the prompt + Enter about 1.5 s later, both inside the splash, lost the prompt in two of four trials: either the text was dropped, or the new-conversation dialog appeared and the prompt's Enter answered it, discarding the text. In both cases Codex ended at an empty prompt with `Context 0% used`, the state of the failing seat.

**Status sequences.** Codex writes OSC 7501 sequences to its terminal unprompted, also inside tmux: `ESC ] 7501 ; state=<s>:app=codex BEL`, and on exit `ESC ] 7501 ; state=clear ESC \`. The binary contains the format string `]7501;state=…:app=codex` and the constant `]7501;state=clear`. Observed values and moments:

| Moment | Sequence (seconds from start) |
|---|---|
| Splash | none |
| Real interface up | `idle` (+2.75 to +3.5) |
| Startup thread | `working` about 0.1 s later, `idle` about 1 s later |
| Prompt submitted | `working` within 15 ms of the Enter |
| Turn finished | `done` |
| `/new` after a finished turn | `idle` within 25 ms of the Enter |
| New-conversation dialog shown | no sequence |
| Dialog answered (fresh agent or after a turn) | `working`, then `idle` about 0.5 s later |
| `/exit` | `state=clear` |

Codex also writes OSC 0 (window title, with a spinner while working, every 100 ms) and the binary contains an OSC 21337 tab-status format (`]21337;status=;indicator=;…`), not observed in tmux. The output rate during a short session was about 1.1 KB/s.

**Codex 0.174.0 and `/new`.** Observed on 2026-12-04 and 2026-12-05 on seat `codex-1` (card `ta7bhbgv`): `/new` after a finished turn still produced `idle` at once, but answering the location dialog produced nothing more, neither `working` nor `idle`; a `/new` sent again to the agent, now idle, produced no sequence at all, although each `/new` did start a new conversation. The same was then observed in a scratch tmux session with `tmux pipe-pane` on 2026-12-05: a turn (`working`, `done`), `/new` (`idle`), the dialog's answer (nothing), a second `/new` and its answer (nothing). Why 0.173 stated `working` then `idle` after the dialog is not known (no 0.173 binary was left to compare); it is not a statement about the new conversation, since 0.174 starts one without it. No sequence of statuses confirms `/new` ([§2.1](#21-statuses-and-confirmation)).

Codex 0.174.0 also reported `blocked` during the live run's startup dialog. Its trust window (observed in the scratch session of 2026-12-05) states `state=blocked:app=codex:kind=permission:id=startup/trust`, then, once answered, `state=clear:id=startup/trust` without `app`, read as `exited` like the exit's `clear`, then `idle` when the interface is up. No rule acts on `exited`: the start gate looks only at the last event (`ready`, settled), and confirmations look only for their own sequence, so this `clear` delays nothing. The adapter treats this as busy until the composer is ready. [Codex program-status implementation](https://github.com/openai/codex/blob/main/codex-rs/tui/src/chatwidget/status_surfaces.rs)

### 1.2 Claude Code

Claude Code 2.1.336 knows OSC 7501 (its terminal module names it `PROGRAM_STATUS`; its sequences carry a `state`, including `blocked`, optionally a `progress`, a `title` and a `msg`, and `state=clear` on leaving), but it treats it as a terminal capability: at start it sends the query `ESC ] 7501 ; ? BEL` and emits status sequences only when the terminal replies within its probe timeout (2 s). tmux 3.4 does not reply, so inside tmux Claude Code sends only the query. `CLAUDE_CODE_DISABLE_TERMINAL_TITLE` disables the capability; no setting forcing it on was found. Answering the query on tmux's behalf (injecting the reply as pane input) was not attempted: it would depend on a private probe protocol and race Claude Code's timeout.

### 1.3 tmux

- `capture-pane` returns the rendered screen; OSC sequences are consumed by tmux and never appear in it. Only `pipe-pane` exposes the raw output.
- `pipe-pane -t <pane> <command>` starts `<command>` through `sh -c`, forked by the tmux server, and writes everything the pane's program outputs to its standard input. A pane has at most one pipe: a new `pipe-pane` closes the existing one first. `pipe-pane -t <pane>` with no command closes it.
- `-o` is a toggle, not an output selector (output is the default direction): measured, a first `pipe-pane -o` opened the pipe, an identical second one closed it (`#{pane_pipe}` 1, then 0), and a plain `pipe-pane` opened it again.
- `#{pane_pipe}` tells whether a pane has a pipe, not whose it is.
- **Memory with a stuck reader**, measured on a separate tmux server (`-L`), 400 MB of output through the pane for 24 s: no pipe 117 MB of server RSS; a reading pipe 117 MB; a reader that exits 117 MB (tmux closes the pipe on the write error, `#{pane_pipe}` 0); a reader that stays alive but never reads 319 MB and rising linearly. tmux buffers what the reader does not take, without a limit found. Closing the pipe stopped the growth but did not lower the RSS (245 MB stayed after closing).
- **Orphans:** the pipe's process is not a child of the launcher. A reader that never reads its standard input outlived both the closing of the pipe and `kill-server`.

## 2. General model

### 2.1 Statuses and confirmation

A status channel produces **events**, each one of three statuses, with the local monotonic time it was read: `ready`, `busy`, `exited`. An adapter maps the agent's own values to these statuses. A value it does not map is logged (`status_value_unknown`) and makes the channel silent for that agent process (F§3): a renamed value after an update of the agent must never leave kankan waiting for a status that will not come.

A **confirmation** is a sequence of statuses that must follow a write, in order, each event of the sequence after the previous one, other events between them allowed. The adapter declares one sequence per kind of confirmed write (F§2): `new_conversation` and `prompt`. For Codex: `prompt` = `busy`, and no sequence for `new_conversation`. An adapter declares no sequence for a kind it cannot confirm; writes of that kind are then not confirmed.

A sequence is declared only for a write that changes the agent's condition whatever its condition before the write. A channel that states only changes says nothing after a write that changes nothing, and the second attempt is always such a write when the first one was taken unnoticed. A Codex prompt qualifies (an idle agent starts a turn: `busy`); `/new` does not (the agent is idle before and after, [§1.1](#11-codex-01730)). The [developer manual §2.1](../docs/developer-manual.md#21-status-channel-osc-7501-what-it-can-and-cannot-tell) summarizes where the channel is effective.

### 2.2 Channel kinds

The launcher uses a channel through one interface (`agentstatus.Channel`):

| Method | Meaning |
|---|---|
| `listen(reason, deadline)` | start a listening period; events produced from now on are delivered |
| `events() -> list[Event]` | events read since the last call, never blocking |
| `stop()` | end the listening period; idempotent |
| `close()` | release everything at launcher exit |

Kinds:
- **`osc`** (this feature): the agent writes terminal escape sequences; kankan reads them from the pane only while listening ([§4](#4-listening)). Parameters: the OSC number, the key holding the value (`state`), optional required key values (`app=codex`), and the value mapping. The same kind serves any agent that writes status as OSC key-value pairs (another OSC number, such as Codex's 21337 tab status, or OSC 133 semantic prompts, by adding a parser variant).
- **`hook`** (not part of this feature; the interface is shaped for it): the agent runs a command on its own lifecycle events (Claude Code and Codex both have hooks: for Claude Code, `SessionStart` at start and after `/clear`, `UserPromptSubmit` when a prompt is taken, `Stop` at the end of a turn). kankan would install a hook that appends one line per event to a per-seat file; `listen` would remember the file offset and `events` read new lines. No pipe and no buffering in tmux are involved, so a hook channel may stay on all the time. Adding a kind adds a class in `agentstatus` and adapter values, and needs no change in the launcher.

### 2.3 Adapter key `status`

A new optional adapter key `status` (absent: no status channel, today's behaviour). Validated by `adapters.load` like the other keys (`config_error` naming the key):

| Key | Type, default | Meaning |
|---|---|---|
| `channel` | `"osc"` (only value accepted now) | channel kind |
| `osc` | integer | OSC number (Codex: 7501) |
| `key` | string, `"state"` | key holding the value |
| `require` | object of strings, `{}` | keys that must have these values (Codex: `{"app": "codex"}`); `state=clear` sequences have no `app` and are accepted when the value maps to `exited` |
| `values` | object string → `ready`, `busy`, `exited` | mapping (Codex: `idle`→`ready`, `done`→`ready`, `working` and `blocked`→`busy`, `clear`→`exited`) |
| `confirm` | object kind → list of statuses | F§4 sequences (Codex: `prompt`: `["busy"]` only, [§2.1](#21-statuses-and-confirmation)) |
| `settle_seconds` | number, 2 | F§3 settle time |
| `confirm_seconds` | number, 15 | time allowed for a confirmation |
| `silent_seconds` | number, 20 | F§3 silent time, counted from the first ready screen |

`"status": null` in an override disables the channel: `_deep_merge` replaces the default with the `null`, and the validation reads `null` as no channel (to be checked by a test, since today no adapter key accepts `null`). The default Codex adapter ships with the values above; the default Claude adapter has no `status`.

## 3. Why kankan listens only briefly

An `osc` channel could keep the pane's pipe open for the agent's whole life, which would also give kankan the agent's status at any moment. kankan does not do that, for these reasons, all from [§1.3](#13-tmux):

1. **Unbounded memory in the tmux server.** A pipe reader that stays alive but stops reading makes the tmux server buffer the agent's whole output, with no limit found (measured: +200 MB in 24 s at a high rate; at Codex's 1 to 20 KB/s, about 4 to 70 MB per hour). The tmux server hosts every kankan session and the user's own; if it is killed for lack of memory, every agent and the user's sessions die together. Closing the pipe stops the growth but the memory is not given back.
2. **Orphan processes.** The pipe's process is forked by the tmux server, not by the launcher: it escapes `PDEATHSIG`, the launcher's subreaper and `seat recover --kill`, and a stuck one outlives the pipe and the server.
3. **One pipe per pane, shared with the user.** A user's own `pipe-pane` (logging plugins use it) and kankan's replace each other silently; a permanent pipe would make that conflict permanent.
4. **Every byte of the agent passes through kankan's reader**, while kankan needs a handful of sequences at known moments: the agent's first ready statement, and the answer to its own writes.
5. **The useful statuses are answers to kankan's own actions.** Readiness after a start and the confirmation of a write are both expected within seconds of something kankan does, so a listening period opened just before the action loses nothing. A period opened on an agent already idle hears nothing (Codex states a status only when it changes), which the rules treat as "not confirmed yet", never as "ready".

Listening only around these moments bounds what a stuck reader can cost to the output of one period, and a hard limit enforced outside the launcher ([§4.2](#42-pipe-command-and-its-bounds)) keeps that true even when the launcher itself is frozen.

## 4. Listening

### 4.1 Periods

| Period | Opened | Ended |
|---|---|---|
| start | just before the launcher starts the agent process (`spawn_agent`, first start and restarts) | the agent is ready (F§3: a `ready` event followed by `settle_seconds` without events, with a ready screen), the channel is silent (`silent_seconds` of ready screen without an event), the start fails, or the start deadline |
| confirmation | just before each confirmed write (`paste`) | the declared sequence is complete, or `confirm_seconds` after the write |

Only one period is open at a time per seat; opening one ends the previous one. Each period has a **hard deadline**: `start_timeout_seconds` + 10 s for a start period, `confirm_seconds` + 10 s for a confirmation period.

### 4.2 Pipe command and its bounds

The launcher creates `<gcd>/kankan/seats/<seat>.status.fifo` (mode 0600; recreated when the path exists and is not a FIFO), opens its read end with `O_RDONLY | O_NONBLOCK`, then runs `tmux pipe-pane -t <pane> "exec timeout -s KILL <hard deadline> sh -c 'exec cat > <fifo>'"` (the path quoted with `shlex.quote`; never `-o`). Then it checks `#{pane_pipe}` is 1.

- **`timeout -s KILL`** bounds the period outside the launcher: when it expires, `cat` dies, tmux gets a write error and closes the pipe. The redirect is inside `timeout`: a shell redirect outside it would block in `open` on a FIFO without reader, before `timeout` starts, and never read its input. Measured on a separate tmux server with 400 MB of output and a 5 s bound: with no reader on the FIFO, and with a reader stopped by `SIGSTOP`, `#{pane_pipe}` went back to 0 after 5 s, the server's growth stopped (+45 MB over the 5 s at that extreme rate), and no `cat` was left. Even with the launcher frozen, a period holds at most its hard deadline's worth of output in tmux (Codex: about 20 KB/s × 130 s ≈ 2.6 MB).
- **`cat` never blocks for long:** the launcher's reader thread drains the FIFO continuously. If the launcher dies, the FIFO's read end closes, `cat` gets `SIGPIPE` and exits, and tmux closes the pipe.
- **Ending a period:** `tmux pipe-pane -t <pane>` (no command): tmux closes the pipe, `cat` reads EOF and exits; the reader thread reads until EOF, then closes its descriptor. The launcher then checks `#{pane_pipe}` is 0.
- **A pipe already present** (`#{pane_pipe}` is 1 before opening, and the seat state records no kankan period): it is the user's. kankan does not replace it: the period is not opened, the write goes on without confirmation as without a status channel, and `status_pipe_busy` is logged once per agent process.
- **A period left by a dead launcher:** the seat state records an open period (`status_period = {pid, started, hard_deadline}`, `hard_deadline` as wall time). A launcher starting on the seat with such a record from another pid clears the record; it closes the pipe (`pipe-pane -t <pane>`) first only when the hard deadline has not passed. After the hard deadline `timeout` has already ended kankan's pipe, so a pipe present then is the user's (installed after it) and is left in place: `#{pane_pipe}` cannot tell the two apart.

### 4.3 Reader and parser

`agentstatus.OscChannel` runs one daemon thread per open period. It `select`s on the FIFO and reads up to 64 KB per call. The parser keeps a carry-over of at most 4 KB for a sequence split across reads; an unterminated sequence longer than that is discarded. It recognizes `ESC ] <n> ; <payload>` terminated by `BEL` or `ESC \`, keeps only `<n>` equal to the adapter's `osc`, splits the payload on `:` into `key=value` pairs, checks `require`, maps the `key` value, and queues an event with the monotonic time. Every other byte is dropped at once: nothing of the agent's output is kept or written to disk. The queue is bounded (256 events; the oldest is dropped, logged once). `events()` drains the queue from the launcher's main loop.

The last event of every period is stored in the seat state (`status_last = {status, value, at}`, with `at` as wall time), for `kankan status` and `kankan adapter check`.

## 5. Launcher

### 5.1 Start

`spawn_agent` opens a start period before `Popen` when the adapter has `status`: the FIFO and the pane's pipe are opened before `Popen`, the reader thread is started just after it (no thread runs while `preexec_fn` forks; the FIFO and tmux keep the agent's first output meanwhile). `startup_step` and `restart_step` (phase `ready`) call `agent_ready()` only when the screen is ready **and** the channel gate passes:
- gate open: the latest event of this period is `ready` and no event came for `settle_seconds` after it;
- channel silent: no event at all while the screen has been ready for `silent_seconds`: log `status_channel_silent`, mark the agent process `status_silent` (no more periods until the next spawn), and the gate opens;
- an `exited` event: the agent is leaving; the existing exit handling applies.

The start deadline is unchanged; a start that ends by the deadline ends the period.

### 5.2 Assignment without a new-conversation command

`Launcher` keeps `fresh_agent = True` from `spawn_agent` until its first write. `assign()` builds `pending_writes` as `[PROMPT]` when `fresh_agent`, otherwise `[new_conversation, PROMPT]` as today. `QaLauncher` already skips the command when its flag `cleared` is set: `spawn_agent` sets `cleared = True` (a fresh agent has no conversation), so the start of a conversation (`qa_launcher.py`, the paste guarded by `if not self.cleared`) sends no command after a spawn. Its other two sites keep the command: the clear before a follow-up of another card (`clear_before_followup`) and the clear after a conversation ended (`closing`) both act on an agent that ran turns. This part applies to every adapter, with or without `status`.

### 5.3 Confirmed writes

`flush_assignment` (and `QaLauncher`'s turn writes, `qa_launcher.py` paste sites of the new-conversation command and of the turn prompt) follow these steps for each pending write:

1. `can_write` as today (ready screen, quiet keyboard).
2. When the adapter has `status`, the agent is not `status_silent`, no user pipe was found, and the adapter declares a sequence for the write's kind: open a confirmation period, then `paste`. Record `awaiting = {kind, text, sent_at, attempt}` in memory and in the seat state (`delivery`). The period is open before the paste, since Codex can state `busy` before `paste` returns. The write stays first in `pending_writes` until it is confirmed: it is popped only by step 3.
3. On each pass, match `events()` against the sequence. Complete, or the screen classified `working`, or an agent command of the task run since the write (`kankan task`, `note`, a signal), which the launcher sees through the seat state's new `task_activity = {task_id, turn, at}` (`at` a float wall time, written by those commands for the current task and, on a Q&A seat, turn; a pending signal of the task counts too, read without being taken, so the normal handler still gets it): end the period, pop the write (for a new-conversation command, the screen alone does not count: Codex's thread start is too short to be seen); after the prompt, `set_state("working")` as today. A known dialog on screen is answered as today while waiting (for an adapter that confirms its new-conversation command; Codex's `/new` is not confirmed and its location dialog is answered before the prompt's `can_write`).
4. `confirm_seconds` passed without the complete sequence: end the period. Attempt 1: log `write_unconfirmed`, keep the write pending with attempt 2; it is sent again at the next pass where steps 1 and 2 allow, on a ready screen without waiting for a channel event (a new period opens before the second paste). Attempt 2: log `delivery_failed`, `labels.set_label(project, card, cfg.label_error, "delivery", seat, comment=messages.DELIVERY_FAILED.format(...), op_id=f"delivery-{task_id}-{n}")` (`n` counts failures of this task, kept in `delivery`), where the comment carries the screen's last 15 non-blank lines from `adapters.clean` in a fenced block, backticks replaced by `'`. The launcher stays in its state with the write pending and `delivery.failed = True`: it sends nothing more by itself.

When the card already carries `label_error` for another cause, the comment is posted alone (`comment_once`) and no cause is recorded, so the other cause is kept; `delivery.label_set` is True when the card carries `label_error` after the failure, set by this write or already there, and False when the label write failed. Confirmation is checked on every pass before the dialog, limit and state dispatch of `step`, so a dialog or a limit does not stop its timer; writes keep their own rules.

**Stop and cancellation while awaiting.** From the paste of the task prompt the task counts as started: `flush_assignment` matches the confirmation before it looks at a stop or calls `refresh_assignment`; a stop, `HOLD` or user move then never calls `release_unsent`, drops the pending retry, keeps the claim, the seat task and its signal, and the existing suspension and resume paths apply (the launcher enters `working` so that `request_suspend` and the stop after the task act as on a running task). A stop between the new-conversation command and the prompt keeps today's path.

**Q&A.** `QaLauncher.deliver` begins the turn (token saved) and pastes the prompt as a pending confirmed write; `FORWARDED`, `clear_errors` and `set_state("working")` run when it is confirmed. A retry pastes the same text. While `delivery` is awaiting or failed, `typed_turn`, `take_offer`, `plan_restart` and a member's graceful removal wait, and the router's availability (`qapool`) treats the seat as held. The command pasted by `closing` (no card) and by `start_silently` is confirmed without a card: confirmed, `cleared` becomes True; not confirmed after two attempts, `write_unconfirmed` is logged, `cleared` stays False and no label is set, so the next conversation sends the command again as a confirmed write of its card.

Writes that are not confirmed (no `status`, a silent channel, a user pipe, no sequence for the kind) behave as today.

### 5.4 Recovery after a failed delivery

While `delivery.failed`:
- a stop requested for the seat (`kankan seat stop`, stop all): the task counts as started ([§5.3](#53-confirmed-writes)); the launcher exits keeping the claim and the seat task, and the next start takes the task up as a resume;
- the screen classified `working` (the user typed the prompt in the session): the pending writes are dropped, the launcher enters `working`, `labels.clear_label(…, "delivery", …)` and comments `messages.DELIVERY_RECOVERED` (op id `delivery-ok-{task_id}-{n}`); log `delivery_recovered`;
- on each periodic board check (the work launcher's `idle` runs `periodic_board_check` while `delivery.failed`; a Q&A seat uses its active-card poll), when `delivery.label_set` is True and the card no longer carries `label_error` (the user removed it): reset `delivery` (attempt 1, `failed` False); the next pass delivers again from the first pending write; log `delivery_retry_requested`;
- the inactivity check does not run (the seat is not `working`).

On a Q&A seat the same rules apply to the conversation's card; the router treats the conversation as held while `delivery.failed`.

### 5.5 Seat state, status and adapter check

New optional seat-state fields (changed only through `seatstate.update_state`): `status_period`, `status_last`, `status_silent` (bool, per agent process, reset by `spawn_agent`), `delivery = {kind, attempt, n, failed, label_set}` (with the text and wall time `sent_at` while awaiting), `task_activity = {task_id, turn, at}`. `Launcher.start` clears `delivery`, `task_activity` and `status_silent` left by a previous launcher (a task it resumes is a started task, [§5.3](#53-confirmed-writes)). `kankan status` prints `status: <status> <age> ago` or `status: silent` for seats whose adapter has `status`. `kankan adapter check <seat>` adds the channel's parameters and `status_last`; for a saved screen file it prints that a file cannot show the channel.

### 5.6 Screen fallback for Codex

The default Codex `ready` patterns `^› (?!\d+\.)` and `\? for shortcuts` both match the loading splash ([§1.1](#11-codex-01730)). They are replaced by one pattern, `←\s*for agents\s*·\s*\? for shortcuts`, the hint line of the real interface: present in the 0.173 ready screen and in the fixture `ready__codex_ready.txt` (an earlier Codex), absent from the splash. A new fixture `unknown__codex_splash.txt` (the splash of [§1.1](#11-codex-01730), sanitized) must classify `unknown`; `working__codex_working.txt` keeps classifying `working` (working has precedence). The pattern applies with or without a status channel. Residual race, accepted: the real interface shows `Ready` for about 0.1 s before its startup work (`Starting`); chapter 31's settle covers it for agents without a channel.

### 5.7 Audit events, messages, configuration

Audit events: `status_period_opened` (reason, hard deadline), `status_period_closed` (reason `ready`, `confirmed`, `timeout`, `deadline`, `failed`, or `replaced`), `status_event` (status, raw value; only inside periods, so a handful per write), `status_channel_silent`, `status_pipe_busy`, `status_value_unknown`, `write_unconfirmed`, `delivery_failed`, `delivery_recovered`, `delivery_retry_requested`.

`messages.py`: `DELIVERY_FAILED` (with `{seat}`, `{what}` = "the task prompt" or "the new-conversation command `/new`", `{excerpt}`, `{session}`, `{prompt}`) and `DELIVERY_RECOVERED`, with the texts of F§4.

Configuration: none in the project configuration; the times are adapter values ([§2.3](#23-adapter-key-status)), since they depend on the agent.

## 6. Tests

- **Fake agent** (`tests/fakes/fake_agent.py`): a scenario option `status: true` makes it write `ESC]7501;state=<s>:app=codex BEL` on its transitions (`idle` when ready, `working` for a step, `done` after it, `clear` on exit, `idle` on `/new` and nothing after the location dialog's answer; like Codex, it never states the same value twice in a row), with the trust window's `blocked` and `clear` when `trust` is set, optional `startup_blip` (working then idle after the first idle) and `status_values` (another value for a status, for the unknown-value test). A scenario option `splash: <seconds>` shows the ready screen at once but discards input until `<seconds>` have passed and only then emits its first `idle`. A step option `drop_prompt: true` discards the next prompt without any transition; `silent_work: true` works without stating `working`.
- **Unit:** the parser (split sequences, both terminators, wrong OSC number, missing or wrong `require`, the 4 KB carry-over limit, unknown values); the sequence matcher (events between steps, order); adapter validation of `status`; `assign()` without the new-conversation command after a spawn.
- **Integration (real tmux, fake Trello):** F§9 tests 1–12 with lowered `settle_seconds`, `confirm_seconds` and `silent_seconds` in a project adapter override; the pipe is closed after each period (`#{pane_pipe}` 0); a user pipe present before a write is left in place; a launcher killed during a period is followed by a launcher that closes the pipe before the hard deadline and keeps a user pipe installed after it; a stop while a prompt awaits confirmation or after a failed delivery keeps the claim; `timeout` ends a period whose launcher is stopped with `SIGSTOP`.
- **Live agents run** (`tests/live/agents_e2e.py`): a board-settings change of the review effort forces a Codex restart before a review; the run checks that the review starts and that the audit log has `status_period_closed` with reason `ready` and `confirmed`.

## 7. Later uses

Not part of this feature; each would reuse the channel and its listening periods:
- answers forwarded after `ask` as confirmed writes (sequence `busy`);
- the end of a turn (`done` for Codex) to shorten the wait in `closing`;
- a `hook` channel for Claude Code ([§2.2](#22-channel-kinds)), confirming `/clear` with `SessionStart` and a prompt with `UserPromptSubmit`; this would also cover the restart race for Claude Code;
- Claude Code's OSC 7501, if tmux or Claude Code ever makes it available inside tmux: an adapter change only.

## 8. Changes to the main technical specification

Once implemented, this feature changes the main technical specification as follows.

- **§8.3 Launcher startup, step 6:** "waits for the agent to be ready" becomes "waits for the agent to be ready: a ready screen and, for an adapter with a status channel that is not silent, the agent's own ready statement followed by its settle time ([agentstatus technical §5.1](agentstatus_spec_technical.md#51-start))".
- **§8.4 State machine:** no new state; a seat whose delivery failed stays in `idle` (work seat) or its Q&A state with the write pending.
- **§8.5 Cycle and signals, step 3:** an agent started or restarted for the task gets no new-conversation command; with a status channel each prompt (and each new-conversation command of an adapter that declares a sequence for it; Codex declares none) is confirmed, sent again once, and reported with `Error` on a second failure ([agentstatus technical §5.3](agentstatus_spec_technical.md#53-confirmed-writes)).
- **§8.6 Pane observation and writes:** besides the screen, the launcher reads the agent's status channel during listening periods; it never keeps the pane's pipe open outside them ([agentstatus technical §3](agentstatus_spec_technical.md#3-why-kankan-listens-only-briefly)). The pane write rules gain: "a write the adapter can confirm is sent inside a listening period".
- **§8.7 Adapters:** new optional key `status` ([agentstatus technical §2.3](agentstatus_spec_technical.md#23-adapter-key-status)); the default Codex `ready` patterns become the real interface's hint line ([agentstatus technical §5.6](agentstatus_spec_technical.md#56-screen-fallback-for-codex)).
- **§17 Security:** the status FIFO is created with mode 0600 in the seats directory; the pipe command quotes its path; the reader keeps no agent output.
- **§18.1 Strategy:** the fake agent can emit status sequences, simulate a splash that discards input, and drop a prompt.
- **§20 Behaviour not yet observed:** whether Codex versions after 0.173 keep the OSC 7501 format and values (a change shows as `status_value_unknown` or `status_channel_silent`, and the behaviour falls back to the screen, [agentstatus technical §5.6](agentstatus_spec_technical.md#56-screen-fallback-for-codex)); whether Codex 0.172, whose binary contains the same sequences, states them; whether the hint line `← for agents · ? for shortcuts` stays on the ready screen in narrow panes.

### 8.1 Changes to chapter 31 (not implemented)

- **§31.7 Settle before the first write:** `ready_settle_seconds` applies only to agents whose adapter has no status channel or whose channel is silent; for the others the gate of [§5.1](#51-start) replaces it.
- **§31.2 Screen watch, "Last write":** with a status channel, an unconfirmed write is already logged as `write_unconfirmed` by [§5.3](#53-confirmed-writes); the screen watch keeps its own `suspect_write` for agents without one.
- **§31.11 Logged-out agent:** the resend of the task prompt after a login is a confirmed write.
