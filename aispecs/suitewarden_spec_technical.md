# Suite warden: full test runs one at a time — technical specification

**Implements:** [`suitewarden_spec_functional.md`](suitewarden_spec_functional.md) (F below; T is this file).
**Base:** [agents T§5](workflowagents_spec_technical.md) (launcher), [agents T§6](workflowagents_spec_technical.md) (dispatcher), [workflow T§10](workflow_spec_technical.md) (integration), [skills T§5–§6](workflowskills_spec_technical.md) (agent commands, task), [strong-weak T§6](strong-weak_spec_technical.md) (detached runners), [test-runs T](test-runs_spec_technical.md), [ops T§2.5, T§4](workflowops_spec_technical.md). The changes are listed in [§14](#14-changes-to-the-current-specification).

## 1. Overview

There is no daemon. Each ticket has its own detached process, the **runner** (`kankan suite-run <ticket dir>`, hidden), started by the agent's command. The runner waits for its turn, runs the suite, records the outcome and exits. Turns are taken through advisory locks and small files in the turn folder, so participants need neither a common parent process nor each other's process IDs.

| Module | Holds |
|---|---|
| `kankan/suiteturns.py` (new) | the turn folder: opening and checking it, shared tickets, order, estimate, taking and passing over a turn. It knows no project, card or board, and never reads `/proc` |
| `kankan/suitewarden.py` (new) | the project's private tickets, history and logs, the runner, ending tickets, and the functions behind `kankan suite` |
| `kankan/suitewait.py` (new) | the launcher's part: the state `waiting_tests`, prompts to the agent, the comment and the `Stop test suite` item |

A ticket thus exists twice: the **private record** in the project, with everything about the run, and the **shared ticket** in the turn folder, with what the order and the estimate need (F§7.3). They are linked only by the private record.

## 2. Settings

**Implements F§6, F§7.1, F§9.** New rows of `tune.SETTINGS`, section `Tests`, with their descriptions in `messages.TUNE_DESCRIPTIONS`:

| Key | Kind | Default | Local |
|---|---|---|---|
| `suite_warden` | `bool` | `yes` | no |
| `suite_turn_folder` | `user_path` (new) | `~/.config/kankan/suitewarden` | yes |
| `suite_longest_turn_minutes` | `int`, >= 1 | `120` | no |
| `suite_short_wait_minutes` | `int`, >= 0 | `5` | no |

- `user_path` accepts a value that starts with `/` or `~/` and has no `..` component. The value is kept as written; `suiteturns.folder(raw)` expands and normalizes it. An invalid value takes the default and is reported, like any non-strict key.
- `Settings.source(key) -> Optional[str]`: the label of the file whose value is in force (the local file first), or `None` for the default, also when the file's value is invalid. `doctor` uses it.
- The settings are read when a ticket is submitted, and the folder, the longest turn and the limit are copied into the private record. The runner never reads settings again.
- `suitewarden.enabled(project)` is the only test of `suite_warden`. When it is false, `kankan suite submit` and `wait` answer `needs_action` with `the suite warden is off`, `status` prints the same line, and `verify`, the skills and the note keep today's paths ([§9](#9-verification), [§12](#12-task-and-skills)). Open tickets are not affected.

## 3. The turn folder

**Implements F§7.1–F§7.3.** `suiteturns.TurnFolder(path, create)`; `create` is true only when the normalized path is that of the default. Then the folder is created with mode 0700, parents included.

### 3.1 Files

| File | Content | Lock (`flock`) |
|---|---|---|
| `queue.lock` | empty | exclusive for the short time in which a ticket gets its number |
| `turn.lock` | empty | exclusive for a whole run: the turn |
| `t-<seq>-<rnd>.json` | a shared ticket; `<seq>` is 10 digits, `<rnd>` 8 hexadecimal digits | exclusive, held by the ticket's runner for the ticket's whole life |

The names, the meaning of the three locks, the rule "a ticket whose lock is free is dead" and the heartbeat of [§3.3](#33-a-shared-ticket) are the contract between versions and never change. Only the JSON content has a version.

### 3.2 Opening files

Every open uses `O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC` and requires a regular file (`fstat`). `O_CLOEXEC` and `subprocess`'s `close_fds` keep the locks out of the processes that tests start (F§8).
- A lock file is opened with `O_RDONLY`, which is enough for an exclusive `flock` on a local filesystem. Only when it does not exist is it created, with `O_CREAT | O_EXCL`, then given mode 0644 by `fchmod`, whatever the umask; on `EEXIST` it is opened again. An existing file is never opened with `O_CREAT`, which `fs.protected_regular` refuses in a sticky folder for a file of another user.
- After a lock is taken, the inode of the descriptor is compared with that of the path, and the lock is taken again on a difference.
- `queue.lock` is waited for at most 5 s. A longer wait counts as an unusable folder.

### 3.3 A shared ticket

```json
{"format": 1, "state": "waiting", "created_at": 1766491080, "started_at": null,
 "expected_seconds": 242, "limit_seconds": 1800}
```

`state` is `waiting` or `running`; `expected_seconds` is `null` without a history. Times are Unix seconds: containers of one host share the clock.

**Creation**, under `queue.lock`: a file `.new-<rnd>` is created exclusively with mode 0644, locked, written, then renamed to its final name. The lock follows the inode, so no participant ever sees a ticket that is unlocked or incomplete. `<seq>` is 1 plus the highest number among the live tickets.

**Update:** the owner rewrites the content in place with one `pwrite` of exactly 512 bytes (JSON padded with spaces). A rename would lose the lock. It does so at every change and at least every 20 s, also with the same content: the new modification time is the ticket's **heartbeat**. A reader that finds invalid JSON reads again up to 3 times, 20 ms apart.

**End:** the owner deletes the file and closes the descriptor. Under `queue.lock`, a creator also deletes the dead tickets and the `.new-*` files that belong to its own user ID and whose lock it can take. It leaves other users' files alone.

### 3.4 Reading the queue

`TurnFolder.snapshot() -> Snapshot` lists the folder and keeps the names that match the pattern. Liveness is an attempt at `LOCK_SH | LOCK_NB` on a read-only descriptor: success means dead. Contents are untrusted (F§7.3):
- at most 4096 bytes are read of each file, and at most 1000 names are considered, lowest numbers first;
- numbers are clamped: `expected_seconds` to 1…86400, `limit_seconds` to 1…86400, `started_at` to at most now;
- a live ticket whose content is unreadable or whose `format` is not 1 is a **foreign** ticket: it keeps its place by its name, with no history and an unknown state.

Nothing read from the folder reaches a command line, a path or a comment. `kankan suite status` shows only its numbers.

### 3.5 Taking the turn

`suiteturns.decide(me, snapshot, observations, now, monotonic) -> Decision` is a pure function; the runner calls it every second with the snapshot and its own observations (when it first saw a ticket running, or the turn free). It answers `wait`, `try` (take `turn.lock`, and go on waiting when that fails) or `overrun` (start without the lock). The turn is mine when all of these hold:
1. no live waiting or foreign ticket has a lower number than mine, except those **passed over**;
2. no live ticket is running, except **expired** ones;
3. `turn.lock` is taken with `LOCK_EX | LOCK_NB`, or it is held while an expired turn explains it.

After taking the turn, the runner marks its shared ticket `running` with `started_at` before it starts the suite.

**Expired turn (F§9).** A running ticket is expired when its elapsed time exceeds the smaller of `limit_seconds` + 300 and the reader's own longest turn. The elapsed time is the larger of now − `started_at` and the time since this runner first saw it running, by its monotonic clock. When `turn.lock` is held and no live ticket is running (a foreign holder, or a file nobody can read), the time counts from the first such observation, against the longest turn alone. A runner that goes ahead this way runs without `turn.lock`, with the warning `overrun`. Those behind it still wait for its running ticket, so only one of them goes ahead at a time.

**Passed over (F§9).** The turn is available when no live ticket is running except expired ones, and `turn.lock` is free (a `LOCK_SH | LOCK_NB` probe) or explained by an expired turn. When it has been available for 60 s without interruption and condition 1 still fails, this runner passes over, for the rest of its own wait, all the lower tickets whose modification time it has not seen change for 60 s, by its monotonic clock. When there is none, it passes over the lowest one only.
- The waiting tickets of a paused container thus cost one minute in all, however many they are. When the container also holds the turn, that minute follows the time after which the turn expires.
- The runners that are alive keep their order: each still has the live ones before it ahead.
- A runner that wakes up is first in the queue again, but finds the turn taken and waits for it.

**Unusable folder (F§9).** Any `OSError` or lock timeout on the folder makes it unusable. At submission, the run starts at once. During the wait, the folder is tried again every second, and the run starts after 60 s without a success. Both use the warning `folder`, with the reason (`it does not exist`, `it cannot be written`, `it cannot be locked`). A ticket file lost during the wait, because the folder was remounted or emptied, is created again at the end of the queue.

### 3.6 Position and estimate

**Implements F§3, F§4.** `suiteturns.estimate(me, snapshot, now) -> Estimate(position, wait_seconds, end_seconds, assumed, overdue)`:
- position: 1 + the live tickets that are running, or waiting with a lower number;
- `expected`: `expected_seconds`, or 30 for `null` and foreign tickets, which sets `assumed`;
- time left of a running ticket: `expected − elapsed` when positive, otherwise `elapsed / 2`, which sets `overdue` (1.5 times the elapsed time is F§4's new expected duration);
- `wait_seconds`: the time left of the running tickets plus `expected` of those waiting ahead; `end_seconds` adds the ticket's own expected time, or its time left once it runs.

The suggested time to wait is `ceil(1.5 × end_seconds)`, at least 1 s. For a run without a turn folder, position is 1 and the wait is 0.

## 4. Private tickets, logs and history

**Implements F§3–F§5.** Everything is under `<git common dir>/kankan/suite/`, private to the clone, mode 0700:
- `tickets/<id>/ticket.json`, changed only by `change_ticket(dir, fn)` under `tickets/<id>/.lock`, as `partners.change_attempt` does: a final record never changes its state;
- `tickets/<id>/output.log`, the output of the suite, and `runner.log`;
- `history.json`, under `history.lock`.

**The record:** `id` (`T-` and 4 hexadecimal digits, unique in the folder), `kind` (`run`, `verification` or `release`), `instance`, `session`, `assignment`, `task_id`, `card`, `short`, `integration_branch` and its tip (verification), `command`, `worktree`, `head`, `tree`, `turn_folder`, `create_folder`, `longest_turn`, `limit`, `expected`, `state`, `reason`, `warnings`, `exit_code`, `submitted_at`, `started_at`, `ended_at`, `changed_files`, `estimate` (the last one the runner computed), `runner` (pid, start time, session ID, boot ID), `stop` (who asked and why), `wait` (`until`, `automatic`), `notified`, `board` ([§8](#8-the-comment-and-the-item)). A ticket of kind `release` has no instance or card, and also has `owner` (boot ID, pid and start time of the release process) and `turn` (false with the suite warden off: no shared ticket is taken) ([release T§4.3](release_spec_technical.md)).

**States:** open `starting`, `waiting`, `running`, `stopping`; final `passed`, `failed`, `timeout`, `not_run`, `stopped` (by the user), `cancelled` and `crashed`.

**Tested state.** `worktree_state(worktree) -> (head, tree)`: `git rev-parse HEAD`, and the tree written from a temporary copy of the index with `GIT_INDEX_FILE` set, `git add -A` and `git write-tree`. The worktree's own index is not touched, and ignored files are left out. It is computed at submission, when the turn comes and after the run. A different head or tree is a changed worktree; `changed_files` comes from `git diff --name-only` between the two trees, preceded by `HEAD` when the commit changed. A failure to compute it counts as `not_run` before the suite, and as changed after it.

**History.** One entry per SHA-256 of the command text: `durations`, the latest 10 complete runs (`passed` and `failed`), and `passes`, up to 20 of `{commit, ticket, ended_at}`, recorded only when the state was clean (the tree of `HEAD`) before and after. `expected` is `statistics.median` of the durations, rounded, or `null` without any.

**Reuse (F§3).** `submit` answers with an earlier pass when `--again` is absent, the worktree is clean at the pass's commit, the pass is less than 24 h old and its log still exists. No ticket is created.

**Retention.** After each run, the runner looks at the final tickets. The 20 newest with an `output.log` always stay, notified or not. Every other one, older or without a log, is deleted once its board part is settled ([§8](#8-the-comment-and-the-item)) and `notified` is true, or one day after its end. A pass older than the 20 newest logs can thus no longer be reused.

## 5. The runner

**Implements F§3, F§5, F§8.** `suitewarden.submit` writes the record (`starting`), then starts the runner as `partners._launch` starts a partner's: `build.command("suite-run", dir)`, `start_new_session`, standard input from `/dev/null`, output to `runner.log`, and a handshake within 10 s in which the runner writes its identity. Its environment is the agent's plus `KANKAN_SUITE_DIR=<ticket dir>`, which marks every process of the run. No code changes its behaviour because of this variable. `submit` then waits up to 15 s for the first estimate in the record. Without one it calls `settle`: a ticket that crashed, there or in the handshake, is `needs_action`; for a runner that is alive but slow, `submit` answers `success` with the position and the times `null` and a suggested time computed from the ticket's own expected duration.

The runner:
1. refuses a directory that is not a ticket in state `starting`, becomes a child subreaper (`procutil.set_child_subreaper`), and installs a `SIGTERM` handler that acts like a stop request;
2. creates the shared ticket and loops every second: stop request, owner check, `decide`, estimate (written to the record only when it changed);
3. at its turn, checks the worktree state, and for a verification that the integration branch still has the recorded tip (`not_run` otherwise);
4. runs `bash -c <command>` in the worktree, in a session of its own, standard input from `/dev/null`, standard output and error to `output.log`;
5. every 0.2 s checks the exit, the time limit (from this start, monotonic) and a stop request; every 10 s the owner;
6. at the end computes the changed files, writes the result and the history, deletes its shared ticket and releases `turn.lock`, in this order.

**Ending the suite.** After a normal exit, the process group is ended as `integrate._kill_group` does today. After the time limit, a stop or a lost owner, everything is ended: the session, the runner's descendants (orphans come to it as subreaper) and the processes that carry its `KANKAN_SUITE_DIR` entry and are not older than the runner: `SIGTERM`, 5 s, `SIGKILL`, up to 3 rounds, as `partners.end_members`. The turn is released only afterwards.

**Owner check.** The ticket has no owner any more when the card's record no longer names the instance, session and assignment of the ticket, or when `instances.liveness` is not `alive` for 60 s without interruption. The ticket then ends as `cancelled`. An unreadable record or a Git failure changes nothing. The owner of a ticket of kind `release` is its process: when it is gone, the ticket ends at the next check ([release T§4.3](release_spec_technical.md)).

**Crash.** `settle(dir)` marks an open record `crashed` when its runner is gone (pid and start time, or another boot ID; a `starting` record without a runner after 30 s), then ends the processes that carry its marker. It is called for the project's open tickets by the dispatcher in each cycle, by a launcher at its start and while it waits, and by every `kankan suite` command.

**Ending from outside.** `end_tickets(paths, instance, reason, task_id=None)` writes the stop request on the open tickets, waits up to 15 s for each runner, then ends what is left and marks the record. It skips tickets of kind `release` unless `releases=True`, which only `destroy` passes. It is called wherever `partners.end_attempts`, `end_other_tasks` or `remove_task` is called today: `Launcher.start`, `shutdown`, `after_login` (restart), `restart_for_model` and `end_task`; `instances` recovery; both paths of `stopall`; `destroy`; `reconcile --fix` for instances that no longer exist. As with partners, it comes before the agent's process tree is ended. In addition:
- `Launcher.user_action` calls it first for every reason, whatever the launcher state (F§5.1);
- `limit_reassign` calls it right before the stop barrier of an accepted reassignment. A runner in the launcher's tree is a kankan command and would make `procutil.freeze_tree` refuse, and a running suite could write to the worktree during the handover.

## 6. The `kankan suite` command

**Implements F§3, F§5, F§7.3.** `kankan suite submit [--again] [-- <command>]`, `wait [<ticket>] [--timeout <seconds>]`, `status [<ticket>]`, `cancel [<ticket>]`, each with `--json`. Without `<ticket>`, an agent means its task's open or latest ticket.

- **Agents.** `Command("suite", PARTNER_PHASES, TASK_KINDS)` in `agentcmds.COMMANDS`; `suite` is not in `cli.AGENT_COMMANDS` as a whole, because the user runs two of its actions. `_cmd_suite` takes the agent's path when `KANKAN_INSTANCE` is set or a partner's runner is an ancestor, else the user's path. On the agent's path `cli.main` treats it like the commands of `AGENT_COMMANDS`: the refusal of partners, the hand-over to the launcher's kankan ([kankan-path T§2](kankan-path_spec_technical.md#2-handing-the-command-to-the-launchers-kankan)) and the code check come first, then `context`.
- **User.** Only `status` and `cancel <ticket>`; `submit` and `wait` are `usage_error`. `cancel` writes the same stop request as the tick, with `by: user`.
- **`submit`** uses `test_command`. A command after `--` is accepted only when `test_command` is empty (`usage_error` otherwise, and when both are missing). It refuses with `needs_action` while a partner attempt is active, and while a ticket of the same worktree is `running` or `stopping`. A `waiting` one is ended first, as `cancelled` with the reason "replaced by `<id>`".
- **`wait`** refuses while a partner attempt is active or a suspension is pending, like the approval `wait`, whatever the state of the ticket; a refused call does not set `notified`. When the ticket is final, it then answers the result at once and sets `notified`. Otherwise it stores `wait.until` (1 s to 24 h from now; the suggested time by default) and writes the signal `waitingtests` with the ticket.
- **`cancel`** by the agent ends the ticket as `cancelled`.

`data` of `submit`, `wait` and `status`: `ticket`, `kind`, `state`, `position`, `wait_seconds`, `end_seconds`, `starts_at`, `ends_at`, `assumed`, `overdue`, `suggested_timeout_seconds`, `log`, `warnings`, and after the end `result` (`exit_code`, `seconds`, `changed_files`, `reason`, `stopped_by_user`). A reused pass has `reused: true` and `ended_at`. `status` adds `queue`: position, state, expected end and, for the project's own tickets, the ticket, card and instance. The agent's messages quote F§3 and F§4.

**Other commands with an open ticket.** In `agentcmds.context`, next to `_partners_checked`: `done`, `changes`, `sync`, `integrate`, `tests-failed`, `ask` and the approval `wait` refuse with `needs_action`, naming the ticket and the two ways on (`kankan suite wait`, `kankan suite cancel`). `yield`, `block` and `fail` end the ticket and go on. `task`, `note`, `teamreview` and `partner` are not affected.

## 7. The launcher

**Implements F§5, F§5.1.** A new launcher state `waiting_tests`, derived state `waitingtests` (`DERIVED`), member of `TURN_STATES`. `instancestate.SIGNALS` gains `waitingtests`; `handle_signal` answers it with `suitewait.enter`.

**`suitewait.enter(launcher, ticket)`:** puts the item and the comment on the card ([§8](#8-the-comment-and-the-item)), then `set_state("waiting_tests")`. A ticket already final goes straight to the resume below, without touching the board for an item.

**`suitewait.step(launcher, cls)`**, the branch of `Launcher.step` for `waiting_tests`, in this order:
1. a signal is handled as in `working`;
2. a pending suspension is sent (`send_suspension`), as in `forward.step`;
3. `settle` and read the record, at most once a second; a final state resumes the agent with the result;
4. `wait.until` passed: resumes the agent with the state and new estimates;
5. a `working` screen after a `ready` one, with terminal input since the wait began (`client_input_since`): `set_state("working")` and the item goes. Without terminal input it is ignored, as `forward.resume_not_answer` does.

**Resuming the agent** (`suitewait.resume`): deletes the item, settles the comment, appends `Write("prompt", text, suite=<ticket>)` and sets `working`; `notified` becomes true when the write completes. The write follows the usual confirmed delivery and its live check of the card. The texts are in `messages.SUITE_*` and carry the facts of F§5's table. The one for a user's stop also carries the rule of F§5.3.

**Without a wait.** In `Launcher.working`, before `approvalwait.step`, `suitewait.forgotten(launcher, cls)` acts when the task has a ticket not `notified`, the screen has been `ready` without background work for 60 s, and no write, signal, suspension or harness question is pending. An open ticket enters the wait with the suggested time, `automatic: true`. When `wait.until` is still ahead (the user worked in the terminal, F§5.1), 15 s are enough and `until` is kept. A final ticket resumes the agent with its result. This runs before `check_inactivity`, whose time starts again.

**Other rules:**
- `stop_requested` is ignored in `waiting_tests`: a graceful stop waits (F§8). `stopall._state_line` adds the ticket and its expected end.
- `user_action`: `waiting_tests` is treated like `waiting_human` (`release_waiting` when the worktree is clean), after the ticket is ended.
- `limited` and `logged_out` keep `prev_state = "waiting_tests"`; the ticket goes on, and step 3 delivers the result after the limit ends. After a login without a restart of the agent, `after_login` sends the task prompt again; the open ticket is in the task's data ([§12](#12-task-and-skills)).
- `resume_held` never resumes into `waiting_tests`: `Launcher.start` has ended the tickets, so the agent gets the task prompt.
- `check_inactivity`, `forward.step` and `approvalwait` do not run in `waiting_tests`. Comments stay behind the cursor and are read at the next `waiting_human`.
- `limit_reassign.poll` works as in `waiting_human`.

**Capacity (F§6).** `InstanceView` gains `short_test_wait: bool = False`, filled by `dispatcher.instance_views` when the state is `waitingtests`: true for the phase `integration`, when `end_seconds` of the record's estimate, reduced by its age, is below `suite_short_wait_minutes`, and when there is no readable estimate. `InstanceView.working()` returns it for an instance in `waitingtests`, before its rule on assigned records. An instance restarted in this cycle is the exception and counts as working: its ticket has ended and its agent gets the task prompt. The runner writes the estimate again at least every 10 s, so the dispatcher never reads the turn folder.

**Display.** `prefix.PREFIXES["waitingtests"] = "🧪 "`; the functions that recognize and remove prefixes read that table. `kankan status` (`diag._instance_row`) adds `test_ticket` (ticket, position, expected end) to the row and its text.

## 8. The comment and the item

**Implements F§5.2, F§5.3.** The record's `board` holds `comment_id`, `comment_text` (the last text written), `comment_gone`, `item_id`, `checklist_id` and `item_gone`. `suitewait.sync_board(project, dir, waiting)` compares what is wanted with what is written, and makes only the missing calls, under a non-blocking `tickets/<id>/board.lock`:
- **Item**, wanted while the instance waits for this ticket. A wait begins by deleting every item named `Stop test suite` (`checklists.STOP_TEST_SUITE`) of the card's `User Commands`, with the existing `Trello.delete_check_item`, then adds a new unticked one with `checklists.ensure_items`, and stores the IDs of the item and of its checklist read back from the card. The item is then looked for in the checklist with the stored ID as well as in `User Commands`, so that a renamed checklist neither hides the tick nor leaves the item behind. While a deletion fails, no item is added and both are tried again at the next poll, since `ensure_items` would keep the old item with its tick. An ID that is not on the card any more sets `item_gone`, which ends with the wait.
- **Comment**, wanted from the first wait. It is posted with `comment_once` and the operation ID `suite-<task_id>-<ticket>`, then edited through the new `Trello.update_comment(card_id, comment_id, text)`. The operation marker stays at its end. A 404 sets `comment_gone`, and nothing is written again. The text is built by `suitewait.comment_text(record)` from the messages quoted in F§5.2 and the warning of F§9, with local times as `HH:MM`. Times are taken from the estimate when the wait begins or is renewed.

A failed call is logged and left for the next `wait_poll_seconds`; it never delays the state change or the prompt beyond one attempt with a deadline of 5 s.

**The tick** is read in `Launcher.board_check`, which already reads the card live every `wait_poll_seconds`, whatever the launcher state: the item with the stored ID and `state == "complete"` writes the stop request with `by: user`. The runner ends the suite, and the next step delivers the result. An item with another ID has no effect.

**Without a launcher.** A new dispatcher step `suite_tickets`, after `stale_prefixes`, runs `settle` on the project's open tickets, then `sync_board(waiting=False)` on tickets whose board part is not settled and whose instance is not alive or has another task.

**New board call:** `PUT /1/actions/{id}` with `text`, documented by Trello as "Only comment actions can be updated"; it needs the write permission kankan already has, and works on its own comments. `aispecs/kanban_requirements.md` gets the row in the same commit, and C8's row names the new item.

## 9. Verification

**Implements F§5 (kankan's verification).** `integrate.verify` keeps its checks up to `record_activity`. With the suite warden off it goes on as today. With it on, and verification required, it looks for this task's latest `verification` ticket with the same `tested` commit and the same command:

| Ticket | Answer |
|---|---|
| none, or `not_run`, `stopped`, `cancelled`, `crashed` | a new verification ticket is submitted, and its wait begins: signal `waitingtests`, `success` with `waiting: true` and the fields of [§6](#6-the-kankan-suite-command) |
| open | the wait is renewed: the same answer |
| `passed` | first `changed_files` must be empty and `_preconditions` pass again; only then `verifications[tested]` is written, with today's `success` and `skipped: false` |
| `failed` with exit code 126 or 127 | the command could not run ([workflow T§10.3](workflow_spec_technical.md#103-verify)): `needs_action` with `cannot_run: true`; the ticket is marked `used`, so the next `verify` submits a new one |
| any other `failed`, `timeout` | today's failure path: `verifications`, `_return_card`, `needs_action` with `test_failed: true` |

- `kankan verify --tested <hash> [--timeout <seconds>]`: the option is that of `suite wait`.
- A pass whose worktree changed during the run is discarded with `VERIFY_CHANGED`, as today. A ticket is used for one outcome only (`notified` does not matter here; `used: true` is set with the outcome, or when the pass is discarded). When `_preconditions` refuse after the run, the ticket is kept for the next `verify`.
- `not_run` because the integration branch moved needs no path of its own: the prompt says so, and `_preconditions` of the next `verify` asks for `kankan sync`.
- `output_tail` comes from the last `OUTPUT_TAIL` characters of `output.log`.
- `integrate` is unchanged. It refuses a required tip without a passing `verifications` entry, so a project's override of the integration skill that ignores `waiting: true` cannot merge an untested tip.
- `VERIFY_*` messages and `verify`'s other statuses are unchanged. A verification never uses the reuse of [§4](#4-private-tickets-logs-and-history).

## 10. `kankan init` and `kankan doctor`

**`init` (F§7.1).** `init.ask_settings` asks after the test command, through `Asker.yes` and `Asker.text`, with the texts of F§7.1. A new helper `_save(paths, key, value)` writes to `config.local.properties` when `tune.file_value` finds the key there, else to `config.properties`, and only when the value differs from the one in force. After a folder other than the default, `suiteturns.check(folder)` runs once and its problem is printed with the commands below. Without a terminal nothing is asked.

**`doctor` (F§7.3).** `doctor.check_suite_warden(project, fix)`, among the project checks after `check_properties`:
- `suite-warden`, always `OK`: the line of F§7.3, from `Settings.get` and `Settings.source`;
- `suite-folder`, only when on: `suiteturns.check(folder, create=fix)`. A missing or unusable folder is `MANUAL`, with the commands as its action when the user named it; a network filesystem is `WARN`; a missing default folder is created with `fix`, and is `WARN` without it.

`suiteturns.check` creates a temporary file in the folder, locks it exclusively, verifies that a second descriptor cannot lock it, and deletes it. The filesystem type is that of the longest mount point containing the folder in `/proc/self/mountinfo`; `nfs`, `nfs4`, `cifs`, `smb3`, `smbfs`, `9p`, `afs`, `ceph`, `glusterfs`, `lustre` and every `fuse.*` type count as network filesystems.

The commands for a shared folder are `mkdir -p <folder>` and `chmod 1777 <folder>`, with the folder quoted by `shlex.quote`. With mode 1777 every user ID can create files, and only their owner can delete them.

## 11. Times and limits

Constants of the modules, not settings:

| Value | Use |
|---|---|
| 1 s; 0.2 s | poll of a waiting runner; of a running suite |
| 10 s; 60 s | owner check; an instance not alive before its ticket is cancelled |
| 20 s; 60 s | heartbeat of a shared ticket; without a change, it may be passed over |
| 60 s | turn available but not taken; folder unusable during a wait |
| 300 s | time beyond a participant's announced limit |
| 60 s; 15 s | ready screen before a wait is registered; when one is still running |
| 5 s | wait for `queue.lock`; one board attempt at a state change |
| 15 s | `end_tickets` before it ends a runner itself |

The runner is outside every existing limit: `partner_timeout_minutes` concerns partners only, `idle_ready_minutes` does not run in `waiting_tests`, and `test_timeout` counts from step 4 of [§5](#5-the-runner) (F§3).

## 12. Task and skills

**Task.** `kankan task` gains `workflow.suite_warden` (whether full runs take a ticket: the setting, in the phases of the command, not for question cards) and `test_ticket` (the task's open or not yet `notified` ticket, with the fields of [§6](#6-the-kankan-suite-command), or `null`). `_instructions` is unchanged.

**Skills** (`kankan/skills/*/SKILL.md`):
- **`kankan-workflow`:** the two task fields; `suite` among the agent commands; in "Tests", the procedure for a full run when `workflow.suite_warden` is true: commit or settle the work, `kankan suite submit --json`, `kankan suite wait --timeout <seconds> --json`, end the turn, leave the worktree alone, act on the prompt that arrives; at "check the ticket again", `kankan suite wait` again, never `submit`. Also the rule after a user's stop (F§5.3): `ask`, or `fail` in integration. "Processes you start" says that a ticket is not such a process.
- **`kankan-implementation`, `kankan-review`:** where they say that a run goes to a partner, a full run goes to the suite warden when `workflow.suite_warden` is true.
- **`kankan-integration`:** step 2, the same; step 3, `kankan verify` that answers `waiting: true` ends the turn, and the same command is run again when the prompt says that the run is over; `kankan fail` after a user's stop, an exception to "an obstacle is a `kankan block`".
- **`kankan-partners`:** "Test runs" excludes full runs when `workflow.suite_warden` is true; the snapshot procedure is not needed for them; the rule about repeating a run once for load applies to a new `submit` of the same state; the note's line of F§2 with `<w>`, only when the suite warden is on. The agent counts its own tickets that ran, as it counts the runs of its partners: the note stays a plain `kankan note` that kankan does not check.
- **`kankan-teamreview`:** teammates get `none` when `workflow.skip_focused_tests` is true; otherwise they get `focused` when `workflow.tests` is `full` and the suite warden is on, and `workflow.tests` in the other cases.

Every passage names the condition, so that the same skills serve a project with the suite warden off.

## 13. Test strategy

- **`tests/test_suiteturns.py`:** `decide` and `estimate` as pure functions, on tables of snapshots: order, position, assumed and overdue runs, expired turns, foreign tickets, clamped values, tickets passed over. A small simulation of several runners with random pauses checks that every ticket runs, and that those never paused run in order and one at a time; it includes a container paused with a running and a waiting ticket. With real files and processes: creation keeps the lock through the rename; a ticket and a turn are free when their holder is killed while its child lives; symbolic links, FIFOs, oversized and invalid files; the folder removed during a wait; umask 077; permission failures (skipped as root).
- **Two PID namespaces:** the same queue test with one participant under `unshare -Upf`, skipped where user namespaces are not allowed. `suiteturns` never reads `/proc`, so no mount is needed.
- **`tests/test_suitewarden.py`:** worktree state, reuse, history, retention, replacement, refusals of the other commands, commands in both paths, settings and `source`.
- **`tests/test_suite_runner.py`:** real runners with short shell commands: pass, failure, time limit, stop while waiting and running, changed worktree before and during, moved integration branch, lost owner, killed runner and its leftovers, daemonized children, no turn folder.
- **`tests/test_suitewait.py`:** the launcher with the fakes of `tests/launcher_helpers.py`: enter, result, time over, tick, stale ticked item, deleted comment and item, Trello outage, terminal turn, forgotten wait, `HOLD` with a clean and a dirty worktree, limit, logout, graceful and immediate stop, reassignment.
- **Existing files extended:** `test_choose_type.py` (capacity), `test_integrate.py` (the table of [§9](#9-verification), with both values of the setting), `test_prefix.py`, `test_status.py`, `test_stop_start.py`, `test_init.py`, `test_doctor.py`, `test_tune_settings.py`, `test_task_json.py`, `test_skill_texts.py`, `test_trello.py` and the fake Trello (`PUT /1/actions/{id}`: 200, 404), `tests/live/test_trello_live.py` (editing a comment).
- **`tests/test_suite_e2e.py`:** F§11 tests 1, 2, 7, 13, 15, 17 and 25 with in-process agent commands and real runners. `tests/test_acceptance_index.py` maps every test of F§11.
- **Tests never touch the user's turn folder:** `tests/conftest.py` already gives every test its own `HOME`, which the default folder follows. A test checks it, since a suite run by the suite warden would otherwise queue behind itself.
- **By hand before the release**, since no test can: two containers of the user's host with `/data/exchange` as in F§11 tests 3 and 4, the second by stopping a container.

## 14. Changes to the current specification

- **[test-runs T](test-runs_spec_technical.md):** who executes a full run; the task's `suite_warden` field.
- **[partner-tests T§4](partner-tests_spec_technical.md):** `suite submit` and `wait` refuse while an attempt is active.
- **[agents T§4.6, T§5.3, T§5.7, T§5.10](workflowagents_spec_technical.md):** launcher state, derived state, signal, turn states, inactivity. **T§6.2, T§6.3:** the dispatcher step and `working()`. **T§7.3:** stops.
- **[workflow T§3.1, T§4.3, T§4.6, T§10.3, T§19](workflow_spec_technical.md):** the state folder, the item, the prefix, `verify`, `HOLD` and moves.
- **[skills T§4–T§6](workflowskills_spec_technical.md):** skill texts, the command, the task fields.
- **[ops T§2.1, T§2.5, T§4](workflowops_spec_technical.md):** `init`, the four settings and `Settings.source`, `doctor`.
- **[kankan-path T§2](kankan-path_spec_technical.md#2-handing-the-command-to-the-launchers-kankan):** an agent's `kankan suite` is handed over too.
- **[limit-reassign T§2](limit-reassign_spec_technical.md):** tickets end before the stop barrier.
- **[kanban requirements](kanban_requirements.md):** the comment edit and the new item.
