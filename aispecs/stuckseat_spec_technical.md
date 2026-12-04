# Stuck seats: version mismatch and stale usage limits — technical specification

**Companion:** [`stuckseat_spec_functional.md`](stuckseat_spec_functional.md) — what users observe. **Main specification:** [`spec_technical.md`](spec_technical.md); this file is consolidated into it only when the user asks. `F§n` below names section n of the companion file.

## 1. Version mismatch report

### 1.1 `codecheck`

A new module `kankan/codecheck.py` holds the report shared by the two detectors:

- `installed_identity()`: `{"code", "version", "package"}` of the kankan installed at `build.PACKAGE`, read from disk at each call: `build.disk_code_id()` hashes the files as `code_id` does but outside its cache (calling `code_id(PACKAGE)` would clear the cache and change what `identity()` returns for the running process); the version is `PACKAGE/VERSION`.
- `report(project, seat, launcher, installed)`: `launcher` and `installed` are identities. The card is the seat state's `task["card"]`; without a task the function logs `code_mismatch` (seat, both versions, `card: null`) and returns. The key is `"<launcher code>:<installed code>"`. When the seat state's `label_causes[card][label_error]` has cause `code_mismatch` and the same `codes` key, it returns: already reported. Otherwise it reads the card `LIVE`, applies `Error` with cause `code_mismatch` if needed and posts the report with `trello.comment_once`. The op-id is `code-mismatch-<seat>-<launcher code>-<installed code>` (read back by marker, [§15.1](spec_technical.md#151-principles)). After the comment succeeds, the reporter records `codes` if it owns the label. Both detectors hold the same per-seat file lock for this sequence. A `KankanError` (including lock contention after one second) is logged as `code_mismatch_report_failed`, and the launcher retries on its next interval.
- The text is `messages.CODE_MISMATCH_CARD` (seat, both versions, `kankan seat recover <seat> --kill`, `kankan seat start <seat>`, work kept in the worktree).

The cause is recorded inside `label_causes`, which every launcher version reads and writes back whole; a new top-level field of the seat state would be dropped by an older launcher's `update_state` (`SeatState.from_dict` keeps known fields only), and the report would be repeated.

### 1.2 Agent commands

`agentcmds.context` catches the `KankanError` of `_check_code` (its data carries `launcher` and `command`), opens the project and calls `codecheck.report(project, seat, launcher, command)`, where the command's identity is the installed one; then it re-raises the same error. Any exception of the report (opening the project included) is swallowed: the command still exits `config_error`. The report does not wait for the login pause, takes only the per-seat mismatch lock and touches no ref, task or worktree.

`messages.CODE_MISMATCH` names the seat commands of F§2 instead of `kankan stop`/`kankan start`, says the card was reported and that the agent should stop and wait.

### 1.3 Launcher

- `Launcher.__init__` captures `build.identity()` once (`self.code_identity`); it is also what the seat file records.
- `check_code()` runs in `step` after `lease_revoked`, at most once per `poll_seconds`, and right away after `refresh_settings` failed (the failure may come from new package data read by old code, such as an adapter field the running code does not know). When `codecheck.installed_identity()["code"]` differs from `self.code_identity["code"]`, it logs `code_mismatch` and, when the launcher holds a task, calls `codecheck.report`; both happen once per (installed code, card) per process, retried at the next interval when the report failed. Any exception of the check is logged (`code_check_failed`) and never ends the launcher: an exception there would end the agent with it. The Q&A launcher's `step` calls it too.
- The modules the report uses are imported when the launcher starts (`codecheck`, `labels`, `notify`, `messages`), so a report after an upgrade does not load new modules into old code. Only launchers of this version or later check; an older launcher is reported by its agent's refused commands (§1.2).
- `agent_ready` removes the `Error` of the seat's cards whose recorded cause is `code_mismatch`, as it does for `startup`.

## 2. Usage limit classification

### 2.1 Adapter

New adapter group `prompt_line`: patterns matching a prompt line, a submitted message or the composer (shipped: Claude Code `^\s*[❯>](\s|$)`, Codex `^\s*›(\s|$)`; default empty). It is compiled at load like the other groups.

### 2.2 `adapters.classify`

When a `limit` pattern matches the tail, the launcher looks for the **last** line of the tail matching any `limit` pattern. The message is stale when the lines below that line hold:
- at least two `prompt_line` lines (a submitted message above the composer: the composer alone is one), or
- a `working` match.

A stale message is skipped and classification goes on with `working`, `logged_out`, `ready`, `unknown`. When no single line matches a `limit` pattern (a match spanning lines), the message is current, as before. The same latest matching line supplies the resume time under [§8.6](spec_technical.md#86-pane-observation-and-writes).

`track_limit` leaves `limited` on `working` or `ready`, and the classifier no longer returns `limit` for the stale message, so it does not re-enter `limited`. The Q&A launcher shares `track_limit` and `classify`.

### 2.3 Stop request pending in `limited`

Work seats only: a Q&A seat honours a stop request in `qa_waiting` and `idle` without ending its conversation ([§22.4](spec_technical.md#224-launcher)), so its `limited` state never holds a stop for a task to end.

- `Launcher.limit_stop_since`: monotonic time at which the launcher, in `limited` with a task, first saw a stop request (`stop_requested()`); reset when the state leaves `limited` or the request or the task is gone.
- After `LIMIT_STOP_REPORT_SECONDS` (1800): `trello.comment_once(card, messages.LIMIT_STOP_PENDING, "limit-stop-<task_id>")`, logged as `limit_stop_pending`; a `KankanError` is logged (`label_failed`-style `limit_stop_report_failed`) and retried at the next poll interval.
- `diag` status (human output): a `limited` seat with `stop_requested` shows `(stop requested: waiting for the usage limit; stop now: kankan seat recover <seat> --kill)`.

## 3. Changes to the initial specification

- [§8.6](spec_technical.md#86-pane-observation-and-writes) point 2: a limit message counts only when it is the latest (§2.2).
- [§8.7](spec_technical.md#87-adapters): the `prompt_line` group (§2.1).
- [§8.5](spec_technical.md#85-cycle-and-signals): a stop request pending in `limited` is reported after 30 minutes (§2.3).
- [§16](spec_technical.md#16-cli) / agent commands: the code check also reports the mismatch on the seat's card (§1.2).

## 4. Tests

- Unit (`codecheck`): report sets `Error`, records the cause with its codes, comments once; second call does nothing; `Error` already present → comment only; no task → no Trello call; Trello failure swallowed. `disk_code_id` does not change `identity()`.
- Unit (`agentcmds.context`): a mismatch reports and still raises `config_error`; the ref and the worktree (a staged file) are unchanged; a failing report still raises `config_error`.
- Unit (launcher): `check_code` survives an unexpected exception.
- Unit (launcher): `check_code` with a patched `installed_identity` reports once; `agent_ready` clears the `code_mismatch` cause.
- Screens: new fixtures `ready__<type>_limit_resumed.txt`, `working__<type>_limit_resumed_working.txt` and `limit__<type>_limit_after_resume.txt` for both types (synthetic, built from the existing limit fixtures and the observed echo of submitted prompts); the existing limit fixtures stay `limit`.
- Unit (launcher): `track_limit` leaves `limited` on a resumed screen; the stop-pending comment after the threshold, once.
