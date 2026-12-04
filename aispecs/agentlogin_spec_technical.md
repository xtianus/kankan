# Agent login and harness prompts — technical specification

**Companion:** [`agentlogin_spec_functional.md`](agentlogin_spec_functional.md) — what users observe. **Main specification:** [`spec_technical.md`](spec_technical.md); this file is consolidated into it only when the user asks. `F§n` below names section n of the companion file. It builds on [technical §31](spec_technical.md#31-unexpected-agent-dialogs-and-logged-out-agents-not-implemented) and changes [§31.11](spec_technical.md#3111-logged-out-agent) as stated in [§9](#9-changes-to-technical-chapter-31).

## 1. Evidence

Observed on 2026-12-03 with Claude Code 2.1.336 and codex-cli 0.173.0, each in a private tmux server (120×40), with a clean environment and a temporary configuration home (`CLAUDE_CONFIG_DIR`, `CODEX_HOME`), so the real login was untouched; the attempts were ended before signing in ([adapter notes](../docs/adapter-notes.md#login-commands-2026-12-03)):

- `claude auth login` (with `BROWSER` set to a command that fails) prints `Opening browser to sign in…`, `If the browser didn't open, visit:`, the authorize URL (about 80 characters, one opaque parameter) and the input `Paste code here if prompted > `. In a 60-column pane the URL wraps with `capture-pane -p` and is whole with `capture-pane -p -J`. It does not exit while it waits and listens on a random `127.0.0.1` port, presumably for a browser on the same machine; that a browser elsewhere shows a code to paste is not verified.
- `codex login --device-auth` prints the device URL `https://auth.openai.com/codex/device` and `Enter this one-time code (expires in 15 minutes)` followed by the code (`XXXX-XXXXX`), and polls without input. It needs no local callback, unlike *Sign in with ChatGPT*, which listens on `127.0.0.1:1455` and cannot be completed from another machine.
- Not observed: the page a browser on another machine shows at the end of Claude's sign-in (the code to paste is expected); the outputs of a completed or refused login; whether a running agent uses credentials renewed by another process. Both are gates for the implementation ([§5](#5-recovery), [§10](#10-tests)).
- The harness prompt is known only from the user's report (card `Km64egcX`); its screen after the countdown is not known.

## 2. Modules

`kankan/login.py` (new in chapter 31) holds the record, the pause, the attempts and the `Login` card; `kankan/launcher.py`, `kankan/qa_launcher.py`, `kankan/qa.py` (the pool's router), `kankan/adapters.py` with `adapters_default.json`, `kankan/forward.py`, `kankan/messages.py`, `kankan/config.py`, `kankan/boardsettings.py` (reserved name), `kankan/notify.py` (members of the new card), `kankan/doctor.py`, the `status` and `stop` commands, and the fake agent of the tests.

## 3. Pause

**Record.** `agent-login.json` of [technical §31.11](spec_technical.md#3111-logged-out-agent) gets, at the top level, `login_card = {id, created_at}` and `attempts = {<type>: {...}}` ([§4](#4-login-attempts)), and per type `stored_login_mtime` (the modification time of the adapter's `login_files` when the episode started, [§5](#5-recovery)) and `warning_card_day`. The project is paused while any type has `since`. `login.paused(project) -> list[str]` returns the logged-out types from the record (a local read, done by every launcher on each pass).

**Launchers.** Before claiming, `Launcher.idle()` and the router of the Q&A pool ([technical §29.5](spec_technical.md#295-routing-round)) skip the claim while `paused` is not empty (the tick is skipped, `next_tick` unchanged; the router keeps the comment in its wait queue). Serialize pause entry with task mutations. Drain admitted transitions before publishing the pause, suspend held agents and their tool processes, and defer signals, board writes, forward delivery and inactivity timers for every type. Keep the coordinator and operator controls runnable. Persist pending transitions and comment cursors for ordered, idempotent replay after final recovery. A launcher of a logged-out type enters `logged_out` as in §31.11, **without** `labels.set_label` and without comment; its inactivity check is off; `QaLauncher` holds the turn it had and the comments arriving meanwhile stay unread (its cursor does not move), so they become turns after the recovery.

**Coordinator.** One launcher of the project performs the card and attempt duties: the one whose PID is `coordinator_pid` in the record, taken over under `agent-login.lock` by any launcher that finds it absent or dead (procutil liveness), whatever its type. It also runs the login checks of §31.11, replacing `checker_pid`.

## 4. Login attempts

**Adapter.** New keys per agent type, overridable like the others in `agents.json`:
- `login_command`: list of arguments (defaults: Claude `["claude", "auth", "login", "--claudeai"]`, Codex `["codex", "login", "--device-auth"]`), run with the environment of the type's agents (so `CLAUDE_CONFIG_DIR` or `CODEX_HOME`, when set, point to the same login) plus `BROWSER=/bin/false`, so no browser opens on the machine;
- `login_url`: regular expression of the sign-in link (Claude `https://claude\.ai/oauth/authorize\S+`, Codex `https://auth\.openai\.com/codex/device\S*`);
- `login_user_code`: regular expression with a group `code` for a code the user enters in the browser (Codex `one-time code[^\n]*\n\s*(?P<code>[A-Z0-9]{4}-[A-Z0-9]{4,})`), absent for Claude;
- `login_code_prompt`: regular expression of the request for a code the user pastes back (Claude `paste code here if prompted`), absent for Codex;
- `login_files`: paths of the stored login (Claude `~/.claude/.credentials.json`, Codex `~/.codex/auth.json`, both following the configuration home variables).

**Session.** An attempt runs in a tmux session `kk-<project>-login-<type>` (not `ai-`, so `airesumer.sh` never takes it for an agent), started by the coordinator with `tmux new-session -d -x 200 -y 50` and the command wrapped so that its exit status is written to `<gcd>/kankan/login-<type>.status`. Record: `attempts[type] = {session, pid, started_at, expires_at, comment_id, command_action_id, code_sent}`.

**Reading the link.** The coordinator captures the pane with `capture-pane -p -J` (joined lines, **raw**: not through `adapters.clean`, which removes URLs) every second for at most 30 s, until `login_url` (and `login_user_code` when configured) match. It posts `messages.LOGIN_LINK_CLAUDE` or `LOGIN_LINK_DEVICE` (op id `login-link-{type}-{started_at}`) and stores its action ID. No match in 30 s: the attempt is ended and `LOGIN_ATTEMPT_FAILED` is posted with the last non-blank line. The link and the code are written only to Trello, never to the audit log (the log records `login_attempt_started` with type and session).

**Commands.** The coordinator polls the `Login` card's comments at `qa_poll_seconds` freshness through the board reader ([technical §28.7](spec_technical.md#287-comment-log)) while the card exists, from `login_card.created_at`, skipping kankan's own comments. A comment is a command when its first line matches `^\s*(login(\s+\S+)?|code:\s*\S+|resume)\s*$` (case-insensitive). The author's board role comes from `BoardReader.members` (cached up to `poll_seconds`): only `admin` is accepted. Each used command's action ID goes into `commands_done` (record) before it is acted on, so a crash loses a command rather than running it twice.
- `login <type>`: kill a running attempt of that type (`tmux kill-session`), start a new one.
- `code: <code>`: with an attempt whose pane matches `login_code_prompt` and `code_sent` false, paste the code through a named tmux buffer (as in [technical §8.6](spec_technical.md#86-pane-observation-and-writes)), then `Enter`, and set `code_sent`. The code is never logged.
- `resume`: see [§5](#5-recovery), "No loop".

**Outcome.** On each pass the coordinator reads the status file: exit 0 → `LOGIN_ATTEMPT_OK`, recovery of the type; another exit → `LOGIN_ATTEMPT_FAILED` with the last non-blank line of the pane (captured before the session closes: the wrapper keeps the pane for 5 s after the command exits). At `expires_at` (`started_at + login_attempt_minutes`) without a status: kill the session, `LOGIN_ATTEMPT_EXPIRED`. `kankan stop` and `kankan destroy` kill the `kk-<project>-login-*` sessions.

## 5. Recovery

The coordinator, every `login_poll_minutes`, for each logged-out type:
1. `login_check_confirms` true: run the login check as in §31.11; `in` recovers the type.
2. `login_check_confirms` false: when the modification time of a `login_files` entry differs from `stored_login_mtime`, probe: ask one waiting seat of the type (or, with none, a seat of the type through its launcher) to restart its agent and observe its screen for `login_probe_seconds` (default 20, longer than the 10 s after which Codex shows its sign-in screen on an expired login); ready for the whole time recovers the type; a sign-in screen updates `stored_login_mtime` and the type stays out.
3. A successful attempt ([§4](#4-login-attempts)) recovers the type at once.

**Recovering a type.** Under the lock: `recovered_at = now`, clear `since` (log `agent_logged_in` with the means: `attempt`, `check` or `probe`). Record seats needing restart across partial recoveries. Only after the last type recovers, thaw suspended processes and resume healthy seats. Each launcher recorded for restart performs a planned restart of its agent ([technical §21.3](spec_technical.md#213-model-and-effort)): the exit command when the screen is ready, otherwise the agent process is terminated as at seat stop; then the start, the settle time of [technical §31.7](spec_technical.md#317-settle-before-the-first-write), and, holding a task, `messages.PROMPT` as the pending write (a Q&A seat sends its conversation prompt). Gate: if live observation shows that a running agent of a type uses credentials renewed by another process, its adapter gets `login_restart: false` and the launcher only queues the prompt in the same conversation.

When `paused` becomes empty: `LOGIN_RESUMED` on the card, then the card is archived (`closed=true`), unless an advance warning keeps it ([F§6](agentlogin_spec_functional.md#6-advance-warning)); `login_card` is cleared.

**No loop.** A new episode of a type whose `recovered_at` is less than 5 minutes old sets `resend_blocked` (as in §31.11) and comments `LOGIN_REFUSED_AGAIN` on the card; recovery by check or probe then records the type as logged in but restarts nothing; a successful attempt or a `resume` command clears `resend_blocked` and runs the restarts once.

## 6. The card

**Creation.** `login.ensure_card` (coordinator, under the project lock for the read and the create): find an open card named `Login` in the `kankan` list (the upper one when there are two; `boardsettings` reports the duplicate with `Error` as for setting cards); otherwise create it with `pos=top`, then `notify.ensure_members`. The description is generated by `messages.LOGIN_CARD_DESC` and rewritten (`PUT /1/cards/{id}` `desc`) whenever its text differs from the generated one. A card found archived or deleted when a comment is due is created again.

**Comments.** `LOGIN_PAUSED`, `LOGIN_LINK_CLAUDE`, `LOGIN_LINK_DEVICE`, `LOGIN_ATTEMPT_OK`, `LOGIN_ATTEMPT_FAILED`, `LOGIN_ATTEMPT_EXPIRED`, `LOGIN_NOT_ADMIN`, `LOGIN_NO_ATTEMPT`, `LOGIN_WHICH_TYPE`, `LOGIN_REFUSED_AGAIN`, `LOGIN_RESUMED`, `LOGIN_EXPIRING` in `messages.py`, with the texts of [F§4](agentlogin_spec_functional.md#4-the-login-card), [F§5](agentlogin_spec_functional.md#5-recovery) and [F§6](agentlogin_spec_functional.md#6-advance-warning). No mention: the card has members.

**Advance warning.** The `login_expiring` match of §31.11 writes `expiring` as there; the coordinator, once per type and UTC day (`warning_card_day`), ensures the card and posts `LOGIN_EXPIRING`. An attempt started from a warning is not a recovery: no restart. The card is archived when no type has `since` and every `expiring` is older than an hour.

**Board settings.** `Login` joins `Instructions` among the reserved names of the `kankan` list, never parsed as a setting.

## 7. Harness prompts

**Adapter.** New pattern group `harness_prompt` (all patterns must match) with `operation` (a regular expression whose group `op` extracts the operation line). Default Claude: patterns `will automatically block this request`, `do you want to proceed`; `operation` `^\s*(?P<op>.+operation.+)$` refined on the first captured screen. Codex: empty. `classify()` returns `Classification("harness_prompt", pattern)` after known dialogs and before limits.

**Episode.** In `working` (and the Q&A seat's turn), a `harness_prompt` classification opens `harness = {op, excerpt, seen_at}` in the launcher (the excerpt from `adapters.clean`, at most 15 lines, the countdown line removed so two captures compare equal) and logs `harness_prompt`. Writes are suspended while it shows.

**Stop.** After the CLI blocks the operation the agent usually writes a closing message (classified `working`) before its turn ends, so `working` does not close the episode. `harness` stays set until a signal of the task (log `harness_prompt_passed`) or the end of the task. While it is set, a `ready` screen without a signal that lasts `harness_ready_seconds` (default 30, so a short pause between two steps of the agent is not a stop) triggers `Launcher.harness_question()`, which performs the effects of `ask` ([functional §13.2](spec_functional.md#132-signals)): `labels.set_label(..., cfg.label_question, "harness", seat, comment=messages.HARNESS_QUESTION, op_id=f"harness-{task_id}-{seen_at}")` and the state `waiting_human` with the comment cursor at the comment's date. The Q&A launcher posts the same comment without label and ends the turn as `answer` does. The rule is confirmed on the first captured prompt, as are the patterns ([§10](#10-tests)).

**Answer.** `forward` delivers the reply as for `ask`. Forward all replies as ordinary instructions. Only the operator at the terminal selects a harness confirmation.

## 8. Configuration

`config.py`, project configuration: `login_attempt_minutes: int = 15`, `login_probe_seconds: int = 20`, `harness_ready_seconds: int = 30`, positive integers validated like `poll_seconds`; `login_poll_minutes` as in §31.

## 9. Changes to technical chapter 31

- **§31.11 "Launcher"**, second bullet (`labels.set_label` with cause `login`) is removed; recovery's "clears its `Error` … comments `AGENT_LOGGED_IN`" is replaced by [§5](#5-recovery).
- **§31.11 "Launcher"**, checker: `checker_pid` is replaced by `coordinator_pid` ([§3](#3-pause)).
- **§31.11 "No loop"** is replaced by [§5](#5-recovery), "No loop".
- **§31.11 "Q&A seat"**: the router skips every type during the pause, not only the logged-out one; the conversation card gets no `Error`.
- **§31.11 "Advance warning"**: posting becomes [F§6](agentlogin_spec_functional.md#6-advance-warning); A9 and the comment on the working card are removed.
- **§31.11 "Alerts"**: removed (no A8).
- **§31.11 "Configuration and messages"**: `AGENT_LOGGED_OUT`, `AGENT_LOGGED_IN`, `AGENT_LOGIN_DISAGREES`, `AGENT_LOGIN_EXPIRING` are replaced by the messages of [§6](#6-the-card).
- **§31.11 "Tests"**: acceptance tests 12–17 of chapter 31 become tests 1–13 of [F§11](agentlogin_spec_functional.md#11-acceptance-tests) ([§10](#10-tests)); the fake agent and fake login check stay.
- **§31.12**, "Alerts technical": A8 and A9 removed.

## 10. Tests

- **Fake agent and login:** the fake agent's `logged_out` step and fake login check of §31.11; a fake login command (a script) that prints a URL, optionally a device code and the code prompt, then exits 0, 1 or never, driven by a file the test writes.
- **Integration (real tmux, fake Trello):** [F§11](agentlogin_spec_functional.md#11-acceptance-tests) tests 1–15, with `login_poll_minutes`, `login_attempt_minutes` and `login_probe_seconds` lowered.
- **Unit:** command parsing on the `Login` card; link and code extraction from the captured outputs of [§1](#1-evidence) (fixtures with placeholder URLs and codes); `harness_prompt` classification of a fixture built from the user's report, and of `unknown__claude_bypass_confirm.txt` (not a harness prompt); excerpt comparison ignoring the countdown.
- **Observation gates before release** (to add to [technical §20](spec_technical.md#20-behaviour-not-yet-observed) when implemented): a completed `claude auth login` and `codex login --device-auth` (their success and failure outputs); whether a running agent recovers after another process renewed the login; the harness prompt's screen during and after the countdown.

## 11. Documentation

At implementation:
- **User manual:** the login pause and the `Login` card (what is paused, `login <type>`, `code:`, `resume`, who may use them and the warning about who completes a sign-in), answering a harness-prompt question and inspecting the live terminal, and in §9.7 Adapters the new keys (`login_command`, `login_url`, `login_user_code`, `login_code_prompt`, `login_files`, `login_restart`, the `harness_prompt` group) with the defaults and how to override them; the new configuration keys among the project settings.
- **[`docs/adapter-notes.md`](../docs/adapter-notes.md):** the outputs of a completed and a refused login of each login command, whether a running agent survives a renewed login (the `login_restart` default), and the captured harness prompt with its screen after the countdown.

## 12. Changes to the board requirements

At implementation, [`kanban_requirements.md`](kanban_requirements.md) is revised: C6 gains the `Login` card created at the top of the `kankan` list; archiving a card (`PUT /1/cards/{id}` `closed=true`), today only a MAY of the live tests (B9), becomes a SHOULD for the `Login` card (without it, kankan deletes the card instead); updating a card's description (`PUT /1/cards/{id}` `desc`) is listed for the `Login` card if not already covered by the `Instructions` card's capability. This specification alone changes no call.

## 13. Implementation scope and decisions

Chapter 31 is not implemented, so this feature implements its logged-out half with it: [technical §31.11](spec_technical.md#3111-logged-out-agent) as changed by [§9](#9-changes-to-technical-chapter-31) (adapter groups `logged_out` and `login_expiring`, `login_check_confirms`, the confirmation, the record, the launcher state `logged_out`, startup on a login screen). The rest of chapter 31 stays not implemented: the screen watch, its report and `keys:` (technical §31.2–§31.6), the settle before the first write in general (§31.7) and Codex's retirement dialog (§31.8). Decisions taken where the text above leaves the mechanism open:

- **Freeze.** "Suspend held agents and their tool processes" is `SIGSTOP` on the agent's process tree (`procutil.agent_tree`) of every seat that holds a task or a conversation and whose own screen is not logged out; the frozen PIDs (with start times) are saved in the seat state (`login_frozen`) so every termination path can wake them: `procutil` sends `SIGCONT` after each `SIGTERM`, and the launcher thaws before its shutdown. At the end of the pause the launcher sends `SIGCONT` and moves its inactivity, waiting and closing timers forward by the length of the pause.
- **Held commands.** "Defer signals": agent commands other than `task` wait while the project is paused (a one-second poll of the record), so a command started by an agent outside the frozen tree (Codex's shared daemon) waits too; pause entry is written under the project lock, so a transition already running completes first. A signal already in the seat state stays there until the launcher takes it after the pause.
- **What the launcher does while paused.** Lease check, stop request, login duties and the coordinator only: no claim, no write to an agent, no board check, no forwarding, no signal taken, no routing round of the Q&A pool (the router's whole round waits, so no conversation opens and no comment is lost: they are read after the pause).
- **No loop.** While `resend_blocked` is set for a type, a check or a probe records `last_check_result` but does not clear `since`: the type and the project stay paused until a successful attempt or a `resume` command, which clear both.
- **Probe.** The Codex probe of [§5](#5-recovery) item 2 starts the type's agent command in a tmux session of its own (`kk-<project>-probe-<type>`, in the worktree of a seat of the type) instead of restarting a waiting seat; the type recovers when no capture in `login_probe_seconds` is logged out and at least one is ready. The session is killed at the end of the probe.
- **Login words contradicted by the check.** When the login check says logged in, the screen is classified again without the `logged_out` group for `login_poll_minutes` (instead of counting as unknown for one pass, as technical §31.11 says), so a ready screen stays ready and the other rules apply (functional §31.8).
- **Operator controls.** During the pause a seat holding nothing honours a stop request and a graceful removal; a seat holding a task waits for the end of the pause (an immediate `kankan stop` ends it at any time). `kankan destroy` refuses while a login attempt's session is open, as for an agent's session: `kankan stop` ends it first.
- **Limitations accepted.** A seat that had claimed a card without activating it when its own type was logged out restarts with its running pair and activates the claim afterwards. Seats in `waiting_human` or `limited` whose type was logged out get the task prompt again after the restart. An advance warning older than an hour stays in the record (it only no longer counts).
- **Harness question.** The `Question` label set for a harness prompt is recorded with the cause `ask`, so the forwarding of the reply removes it exactly as after an agent's `ask`.
- **Commands from the card.** A `login`, `code:` or `resume` command is read from the `Login` card's comments every `qa_poll_seconds`; each action ID is recorded before it is acted on. A command refused for its author's board role is answered and never run.
- **Restart at recovery.** The launcher performs a planned restart with its running pair; while its screen is not ready it terminates the agent without waiting for an exit command. The first write after that restart waits for `ready_settle_seconds` (project configuration, default 10) of ready screen, the rule of §31.7 limited to this restart.
