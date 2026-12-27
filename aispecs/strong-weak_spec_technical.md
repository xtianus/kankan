# kankan strong-weak collaboration in implementation — technical specification

**Date:** 2026-12-15
**Companion:** [`strong-weak_spec_functional.md`](strong-weak_spec_functional.md) — the behaviour this file implements; read it first. Section references `F§n` are to it.
**Base:** [skills T§5](workflowskills_spec_technical.md#5-agent-commands), [§6](workflowskills_spec_technical.md#6-the-task) and [§9](workflowskills_spec_technical.md#9-team-review), [agents T§2](workflowagents_spec_technical.md#2-adapters), [§3](workflowagents_spec_technical.md#3-phase-setting-cards), [§5](workflowagents_spec_technical.md#5-the-launcher) and [§7](workflowagents_spec_technical.md#7-running-the-agents), [ops T§2.5](workflowops_spec_technical.md#25-settings), [up-short-syntax T](up-short-syntax_spec_technical.md).

**Split rule.** The functional file describes what users observe; this file describes how kankan implements it. Section numbers are this feature's own.

## 1. Overview, evidence and unknowns

The lead starts, waits for and stops partners only through a new agent command, `kankan partner` ([§5](#5-the-kankan-partner-command)). Unlike team review, where the agent runs the teammates' commands itself ([skills T§9.2](workflowskills_spec_technical.md#92-the-skills-procedure)), kankan starts each partner. That lets it enforce the parallel and time limits and the refusal of agent commands, choose between a fork and a brief, and keep the records it needs to end every partner process.

**Observed (2026-12-15).** Claude Code runs each Bash tool call in a **new Unix session** (the tool's shell had its own session id, not the agent's). Processes the lead starts are therefore neither in the tmux pane's session nor, once the command that started them has exited, among the agent's descendants. The existing ways of ending an instance (`procutil.terminate_agent_tree`, `terminate_session` on the pane's session) cannot be relied on to reach partners: each attempt gets **its own session**, recorded and ended explicitly ([§6.4](#64-ending-attempts)).

**Observed (2026-12-16).** The launcher is a child subreaper: a process started in its own session from a tool call (`setsid -f`) is adopted by the instance's launcher once its parent exits. `procutil.agent_tree` counts the launcher's children among the agent's processes, so a runner shows up in scans made **by the launcher** (the end of its agent, the stop barrier of [limit-reassign T§2](limit-reassign_spec_technical.md#2-accepting-a-tick)). Its argv is `build.command`'s `python -c '…from kankan.cli import main…' partner-run …`, which `procutil.busy_command` recognizes as a kankan command. Commands run from other processes (`kankan stop`, `instance recover`, `reconcile`, `destroy`) do not see adopted processes, so the recorded sessions and the attempts' environment marker ([§6.4](#64-ending-attempts)) remain the way every path ends attempts.

To confirm on the real harnesses at the start of implementation, each with its fallback:
1. **Session identifiers.** Claude Code exports `CLAUDE_CODE_SESSION_ID` to its tools' processes (observed: it named the current conversation in a session that began with `/clear`); confirm that it changes with every new-conversation command (`/clear`, `/new`), since a stale value would fork the previous task's conversation. Codex exports `CODEX_THREAD_ID` (seen among the strings of its binary). A missing or empty value: the attempt uses the brief mode and records why ([§6.2](#62-modes)).
2. **Forking mid-turn.** The lead's conversation ends with the tool call running `kankan partner start`, which has no result yet. Check that `claude -p --resume <id> --fork-session` and `codex exec fork <id>` accept such a conversation with another model and effort, and leave the lead's own session unchanged. A fork the harness refuses at start falls back to brief mode ([§6.3](#63-the-runner)).
3. **Codex fork options.** That `codex exec fork` takes the options of `codex exec` used in [§10](#10-adapters). A template that does not work is corrected in the adapter; brief mode stays available.
4. **Cache reuse.** That the request the lead's harness sends after a `partner wait` returns reads the cache (Claude Code's cache-read tokens, reported expiry moving forward), over several waits spanning the original expiry. Without it the waits remain correct but save nothing; if it fails for Claude Code, stop and ask before going on, since F§6 depends on it. Confirmed for Claude Code on 2026-12-16 over eight 470-second waits past the original expiry (`docs/adapter-notes.md`).
5. **Non-interactive limit messages.** How a usage limit and a logged-out harness appear in the output of `claude -p` and `codex exec`, and whether the line-anchored screen patterns match them. Where they do not, the helper of [§6.3](#63-the-runner) step 7 matches the same texts without the screen anchoring; an unmatched message is classified `exit`, which only lets the lead retry that type once more.

**Trust boundary.** Partners run with full access as the same user as the lead. The refusal of agent commands ([§9](#9-refusing-agent-commands)) prevents a partner from acting on the card by mistake or by following the lead's conversation; it does not resist a partner deliberately working around it (for example by editing kankan's state files), which is out of scope, as for the agents themselves.

## 2. The `Partner Agents` card

**Implements F§2.** `boardconfig` gains `PARTNERS = "partners"`, `KEYS = PHASES + (TEAMREVIEW, PARTNERS)`, `TITLES[PARTNERS] = "Partner Agents"` and `OPTIONAL_KEYS = (TEAMREVIEW, PARTNERS)`. Every place that special-cases `TEAMREVIEW` for the optional card handles the members of `OPTIONAL_KEYS`:
- `boardsettings.specs`: a `CardSpec(PARTNERS, …, optional=True)` with one checklist per harness with an adapter, seeded from `saved_partners(agents)` (`agents.partners`, read like `saved_teammates`);
- `boardsettings.partners(project)`, the counterpart of `teammates()`; `effective_types()` adds the partners after the teammates, so their model checks run ([agents T§3.6](workflowagents_spec_technical.md#36-model-checks)); `effective_lines()` prints them;
- `agents_up.harnesses_of()` adds the saved partners' harnesses, so preflight and the autostart `PATH` cover them;
- `settings_setup.apply_seeds` and `_construct`: a `partners: Optional[list[AgentType]]` parameter beside `teamreview`, with the same semantics (None keeps the ticks, a list ticks its types and clears the other checklists); the card's help text is `messages.SETTINGS_PARTNERS_HELP`;
- judging, feedback and `doctor` repairs iterate `KEYS`; a test lists every function that names `TEAMREVIEW` and asserts it covers `PARTNERS`;
- `cli.PHASE_KEYS`, `diag` status lines and `doctor` output name the new key.

The card is created by the next `kankan up` or `doctor` on a configured project, like any missing setting card ([agents T§3.3](workflowagents_spec_technical.md#33-missing-and-unknown-cards)); no board migration is needed.

## 3. `kankan up partners=`

**Implements F§2 (seeding).** `agents_up.parse_wanted` accepts `partners=[<type>[,<type>…]]` with the parser and validation of `teamreview=` (no maximum, one type per harness, a duplicate assignment refused, `messages.UP_PARTNERS_MAX` for a maximum). `Wanted` gains `partners: Optional[List[str]]`; unlike `teamreview`, it is **not** derived from the shared list ([up-short-syntax T](up-short-syntax_spec_technical.md)): omitted, it stays `None`. `validate` returns the partner types; `merged` saves `agents.partners`, keeping the saved list when `None`; the argument reconstruction appends `partners=<types>` when the saved list is not empty; the JSON output gains `partners`. `apply_seeds` receives the partner list under the same `settings-construction.lock`. The usage text in `messages` documents the assignment.

## 4. The `Workflow` item and the task

**Implements F§3.** `checklists.WORKFLOW_ITEMS` gains `skip partner in implementation` after `skip teamreview in implementation`; normalization, the workflow default `workflow.skip-partner-in-implementation` and the user manual's reference come from that tuple. `messages.PARTNERS_SKIP_OPTION` names it. `checklists.FORMER_NAMES` maps the item to its former name `skip strong-weak collaboration in implementation`: `checklists.option` reads the card's item under the new name, then under the former name, then the workflow default, so a card normalized earlier keeps working, and a card carrying both follows the new item; normalization adds only the new name, with the tick of the former one when the card has it ([renormalize T§3](renormalize_spec_technical.md#3-the-ticks-of-the-added-boxes)), and no board item is rewritten. The task freezes only the resulting bool (`partners_enabled`), computed through `checklists.option`. In `tune`, the former key `workflow.skip-strong-weak-collaboration-in-implementation` is an alias of the new key in each properties file: its value is used when that file does not set the new key, before the precedence of the committed over the local file; it is not an unknown key, and `Settings.problems()` (shown by `doctor` and `status`) reports it with `messages.TUNE_RENAMED_KEY`, asking to rename it.

The choice is **frozen per task**: the first agent command of an implementation task that needs it (`task` or `partner`) evaluates the item (ticked, or the default when absent) on its live read and stores `partners_enabled` in the instance's task state; later reads in the same task reuse it, and when two first reads overlap, the value stored first wins for both. A task started before the upgrade has no stored value and gets it the same way. The task's `workflow` ([skills T§6](workflowskills_spec_technical.md#6-the-task)) gains `partners`: `partners_enabled` when the phase is `impl` and the kind is `task` or `merge_request`, false otherwise. The implementation skill decides plain merges, as for team review.

## 5. The `kankan partner` command

A paid type of a harness that is reserved or, with its reserve on, used up is also left out, with that reason ([usage-reserve T§7](usage-reserve_spec_technical.md#7-teammates-and-partners)).

**Implements F§4, F§5, F§7.** One agent command with subcommands, registered in `agentcmds.COMMANDS` as `partner` for phase `impl` and kinds `task` and `merge_request`; a new module `partners.py` holds its logic.

| Subcommand | Arguments | Result |
|---|---|---|
| `partner list` | — | `available`: the usable partner types (type, harness, model, effort, whether fork is possible); `left_out`: the others with their reason (`not installed`, `model rejected`, `model not verified`, `no command`, `usage limit`, `logged out`, `paused`, `failed to start`); `skipped`: null or the reason; `max_parallel`, `timeout_seconds`; `attempts`: every attempt of the task ([§8](#8-records-and-audit)) |
| `partner start` | `--type <type> --brief <file>` | starts one attempt; returns its `id` (`<n>`, from 1 within the task, past every numbered directory of the task, so an id left by an interrupted preparation is skipped), `mode`, `report` (the report path) and `deadline` |
| `partner wait` | `[--id <n>…]` | waits as in [§7](#7-waits-and-the-leads-cache); returns `attempts` (all of the task, with status, final `mode` and `failure`), `ended` (the ids that ended during this call), `wait_seconds` and `attention` (null, `hold` or `suspend`) |
| `partner stop` | `--id <n>… \| --all` | ends the attempts named ([§6.4](#64-ending-attempts)); returns their final statuses |

**Availability.** A type is available when it is in force on `Partner Agents`, its harness's `partner` template is valid and its command on the agents' `PATH`, its model check has **passed** (a check still needed or timed out is `model not verified`, F§2), its harness is not paused on the `Global Commands` card ([global-pause T§5](global-pause_spec_technical.md#5-the-consumers)), and no attempt of this task with that type ended with failure `usage_limit`, `logged_out` or `launch_failed` ([§6.3](#63-the-runner)), reported in `left_out` as `usage limit`, `logged out` and `failed to start`. A paused harness has reason `paused`; `partner start` and `partner continue` refuse it, while an existing attempt is unaffected. F§7 leaves out a partner that fails to start; `launch_failed` also covers a runner that missed its handshake, which says nothing about the type but is rare enough not to set apart.

**Checks of `start`**, after the common identification and task checks ([skills T§5.1](workflowskills_spec_technical.md#51-identification-and-checks-common-to-all)): a live read of the card (in its list, no `HOLD`: `on_hold`); `partners_enabled` (`needs_action` naming the item otherwise); the type available (`usage_error` listing the available ones); the brief a readable regular file of at most `REPORT_LIMIT` bytes; fewer than `partner_max_parallel` attempts **active** (`starting`, `running` or `stopping`; `needs_action`: "wait for or stop a running partner").

**The partner lock.** `<gcd>/kankan/partners/<instance>.lock` serializes, for one instance: the count and launch of `start` (held until the runner has recorded its session, or the bounded handshake of [§6.3](#63-the-runner) failed), `stop`, the active-attempt check of the releasing commands, and the launcher's cleanup. Each holder re-verifies the instance's lease and task binding inside the lock, so an attempt can never be started for a task that ended.

**Releasing and turn-ending commands.** `done` (every form of the phase), `yield`, `block`, `handoff`, `make-task`, `ask`, `fail` and `teamreview` refuse with `needs_action` ("stop or wait for your partners: `kankan partner stop --all`") while an attempt of the task is active. `ask` and `fail` are included because they end the lead's turn, during which the launcher may release the card; `teamreview` because its snapshot must hold the partners' final changes. The check runs under the partner lock and reads each record together with the liveness of its session ([§6.4](#64-ending-attempts)): a record left active whose session has no process left is marked `lost` at that read and stops counting.

`wait` and `stop` need no live card read, and `list` reads the card live only when no earlier command of the task froze the choice of [§4](#4-the-workflow-item-and-the-task), without the list and `HOLD` checks. All three work with `HOLD` on the card, so the lead can stop its partners before `yield`.

## 6. Attempts

### 6.1 Files

Each attempt has a directory `<gcd>/kankan/partners/<instance>/<task_id>/<n>/`, outside every worktree, holding `attempt.json` ([§8](#8-records-and-audit)), `brief.md` (a copy of the lead's brief), `context.md` (written by `partner start` for every attempt, so that a refused fork can fall back to brief mode; only the brief mode's prompt names it), `prompt.md` (what the partner reads on stdin), `report.md` and `output.log` (the partner's standard output and error). A task's directory is deleted when the task ends ([§6.4](#64-ending-attempts)); the report paths returned to the lead are valid until then.

### 6.2 Modes

The **fork** mode is used when the partner's harness is the lead's, the adapter has a `partner_fork` template and the environment of `partner start` (the lead's tool environment) holds a non-empty value of the adapter's `session_env`. Otherwise the **brief** mode is used, and the reason is recorded in `mode_reason` (`other harness`, `no fork template`, `no session id`, `fork refused`).

`prompt.md` is built by `partners.py` from fixed texts in `messages`:
- the **partner preamble**: the partner role and rules of F§5: it is not the implementer; it runs no `kankan` command (they are refused); it never commits, changes branch, stashes or resets; it changes only the files its brief allows and follows the test policy in the brief; it ends with a short report as its final message (what it did, files changed, tests run with results, what is left open);
- in brief mode, the path of `context.md`;
- the brief.

`context.md` holds the card's title, URL and description, the analysis files of the task (paths in the worktree), the comment thread and the review reports (local paths of the copies `kankan task` already downloaded; a report not downloaded is listed with its status), all from the data `kankan task` builds ([skills T§6](workflowskills_spec_technical.md#6-the-task)) with attachment downloads disabled; description and comments are marked as data. It holds no test policy: `workflow.tests` follows the committed diff ([skills T§6](workflowskills_spec_technical.md#6-the-task)) and reads `none` while the branch has only specification commits, so the brief states the tests to run, which the lead takes from the card's test policy as it will apply to the committed work (F§5).

### 6.3 The runner

`partner start` validates that the attempt directory is the managed path of the current task, writes `attempt.json` with status `starting`, and spawns the runner with `build.command("partner-run", <attempt dir>)`, so it is this installation's kankan whatever the worktree holds. `partner-run` is an internal entry of the command line: hidden from the help, exempt from the board version check (it reads no board), and it refuses a directory that is not a managed attempt directory whose record is `starting`. The runner is spawned with `start_new_session=True`: **its session id identifies the attempt**, together with the attempt directory in each process's environment (`KANKAN_PARTNER_DIR`, step 2), which reaches the processes that create a session of their own, as the harnesses' tool calls do ([§6.4](#64-ending-attempts)). `start` waits (at most `START_HANDSHAKE_SECONDS`, 10) until the runner records `running` with its pid, start time and session id; on timeout it ends that session and records `failed` with failure `launch_failed`.

The runner:
1. builds the partner's command from the adapter's template (`partner` or `partner_fork`) filled with `model`, `effort`, `session` and `report`;
2. starts it with `cwd` the lead's worktree, `stdin` from `prompt.md`, output to `output.log`, and the environment of the lead minus `KANKAN_INSTANCE`, `KANKAN_SESSION` and `KANKAN_PROJECT`, plus `KANKAN_PARTNER=<instance>/<task_id>/<n>` ([§9](#9-refusing-agent-commands)) and `KANKAN_PARTNER_DIR=<attempt dir>` (the attempt's marker, unique on the machine, since the instance and task id may repeat in another project);
3. waits for it up to the deadline (`partner_timeout_minutes`), then ends it as in [§6.4](#64-ending-attempts) and records `timeout`;
4. after the partner exits, ends every other process of the attempt ([§6.4](#64-ending-attempts): its session's and those marked with its directory; `SIGTERM`, the grace, `SIGKILL`, repeated while new ones appear, up to three rounds) **before** recording a final status or starting a replacement;
5. on a fork that exits non-zero within `FORK_START_SECONDS` (10) and whose output step 7 does not classify as `usage_limit` or `logged_out`, restarts once in brief mode, writing the new `prompt.md` itself, and records the final `mode` and `mode_reason`. A refused fork prints a diagnostic (observed: Claude Code `No conversation found with session ID: <id>`, Codex `Error: thread/read: thread/read failed: thread not loaded: <id>`, both exit 1 in under a second, see `docs/adapter-notes.md`), so the output is not required to be empty;
6. when the template has no `{report}` placeholder, copies the end of `output.log` (at most `REPORT_LIMIT` bytes) to `report.md`;
7. classifies a non-zero exit with the adapter's existing usage-limit and logged-out patterns ([agents T§5.8](workflowagents_spec_technical.md#58-usage-limits)) applied to the end of `output.log`, through a public helper of `adapters` built on the line-anchored limit matcher (`limit_lines`, `limit_line_prefix`) and the logged-out matcher used by `classify`, with the anchoring adapted where the non-interactive output differs from the screen ([§1](#1-overview-evidence-and-unknowns) item 5): `failure` is `usage_limit`, `logged_out` or `exit`; a partner that could not be executed is `launch_failed`;
8. records the final status (`done` for exit 0; `failed`, `timeout` or `stopped` otherwise), the exit code and the end time, atomically.

The runner handles `SIGTERM` by ending the partner as at the deadline and recording `stopped`.

### 6.4 Ending attempts

`partners.end_attempts(paths, instance, task_id=None, ids=None)` ends the active attempts of an instance (of one task, or all): under the partner lock it marks each `stopping`, sends `SIGTERM` to the runner, waits for the runner to drain (`RUNNER_STOP_SECONDS`, twice `instances.KILL_GRACE` plus 5) and then ends whatever is left of the attempt's processes (which reaches the runner, the partner and their descendants even after the runner died), then records `stopped` (or `lost` when nothing was left). The **attempt's processes** are those of its recorded session and those whose environment holds its `KANKAN_PARTNER_DIR` entry (`procutil.pids_with_env`): both harnesses run each tool call in a Unix session of its own and pass the partner's environment to it (observed 2026-12-16), so the marker reaches a tool call still running after its harness was ended or killed. Both are used only for the record's own boot and for processes that started no earlier than the runner, so a reused id is never signalled. The liveness of an attempt is "it still has a process that is not a zombie": an ended runner adopted by the launcher stays a zombie until `procutil.reap_adopted` collects it.

It is called:
- by `partner stop`;
- by the launcher's `end_task` ([agents T§5](workflowagents_spec_technical.md#5-the-launcher)) for the ending task, once the task is cleared from the instance state (a `start` waiting for the partner lock then finds no task), after which the task's directory is deleted, as the team review snapshot is removed;
- by the launcher at start, for every task of the instance, whose directories are then deleted;
- on every path that ends an instance's agent: the launcher ending its agent at shutdown and at a login restart (`terminate_agent_tree`, called **after** `end_attempts`, so the tree kill does not reach the adopted runner first and the runner drains its session and records `stopped`), the immediate `kankan stop` ([agents T§7.3](workflowagents_spec_technical.md#73-kankan-stop), for every instance, a free one included), `kankan instance recover --kill` and the dispatcher's reaping of a dead launcher, each **before** the instance's worktree can be resumed by a new agent. The records are kept (only the processes end); a resumed task has a new task id (its restart counter), so the restarted launcher deletes them with the earlier task's directory, and the partners' changes remain in the worktree as work in progress;
- by `reconcile --fix` and `destroy`, for the attempt directories of instances that no longer exist (read when the step runs), which are then deleted under the instance's partner lock, whose file stays;
- by `limit_reassign.retire`, beside `remove_teamreview`, before the old agent tree is ended; the retired task's attempt directory is then deleted.

These deletions run without the lock of the other instances, so every scan of the attempt directories (`every_attempt`, used by the ancestry check of [§9](#9-refusing-agent-commands) before every agent command, and the scans of a task's attempts) treats a directory removed while it is listed as already gone and goes on with the others.

**Reassignment of a stalled lead** ([limit-reassign T](limit-reassign_spec_technical.md)). While an attempt is active, the stop barrier refuses (the runner is a busy kankan command in the launcher's tree, [§1](#1-overview-evidence-and-unknowns)) and acceptance is deferred with the existing obstacle comment until the attempts have ended, at the latest at their deadline, as F§7 lets the partners of a stalled lead go on. Once accepted, the partners' changes are part of the saved WIP. `partner` is an agent command and is blocked by the accepted-operation gate like the others. The release clears the old task state, and with it `partners_enabled`, which lives in the task; `partner_command_at` is reset wherever `turn_ended_at` is ([§7](#7-waits-and-the-leads-cache)).

An immediate stop counts an active attempt as something to stop, so a partner that outlived its launcher is ended. It ends the attempts of every instance in the inventory and of every instance with an active attempt that is not in it (an orphan, before `reconcile --fix`), and reports attempts still active after it in `remaining` (`messages.STOP_PARTNERS_LEFT`). A handshake published after `start` gave up loses: the session is ended and the attempt fails with `launch_failed`.

A descendant that both creates a session of its own and removes `KANKAN_PARTNER_DIR` from its environment is not reached; this is accepted as a limitation and documented in the developer manual. A handshake that `start` gave up on is followed by the marker-aware ending as well, should the runner have started a tool meanwhile; `start` rechecks the type's exclusion against the records under the partner lock; the fork's start time is measured at its exit, before the drain, and no brief replacement starts once a stop was requested. Also accepted as improbable: a process that keeps spawning replacements through every round of the drain, a pid recycled between the scan of the attempt's processes and their signal, a releasing command and a `start` of the same lead racing each other (the lead runs its commands one at a time), a `start` racing the launcher's shutdown, a session id reused within the same boot by a later session, processes surviving `SIGKILL` (uninterruptible sleep), and a partner left by a runner killed outright, whose deadline then waits for the next ending path (the stop barrier still freezes it, as an adopted orphan, while the WIP is saved).

## 7. Waits and the lead's cache

**Implements F§6.** `partner wait` returns as soon as one of the attempts it watches (those named, or all active attempts of the task) ends, or after `wait_seconds`, polling the records and liveness every second and the instance's ownership at each poll (`not_owner` once the lead's lease ended). It also returns at once with `attention` set when the instance's task state has a suspension request (`suspend`) or the card has `HOLD` in the board reader's shared view (`hold`), so the lead learns of a suspension in the middle of its turn and stops its partners ([§12](#12-skills) step 5). `wait_seconds` is computed from the lead's cache expiry:
- `expiry` is `promptcache.expiry` of the lead's instance; for an estimated harness the estimate's base is the later of `turn_ended_at` and the instance's `partner_command_at`, the time the last `partner` command of the instance returned, which every `partner` subcommand records in the instance state as it returns. A returned command is followed by a request of the lead's harness, so this keeps the estimate moving during a long turn; with Claude Code the exact expiry reported through `kankan statusline` ([agents T§5.7](workflowagents_spec_technical.md#57-prompt-cache)) is used instead;
- with an expiry: `expiry − now − PARTNER_WAIT_MARGIN` (60 seconds), at most `PARTNER_WAIT_MAX` (480) and at least 0: a wait that would end after the expiry returns at once, and the lead's next request refreshes the cache;
- with no expiry (no turn ended since the agent started): `PARTNER_WAIT_MAX`.

`PARTNER_WAIT_MAX` stays below the 540-second bounded wait of the workflow skill; the lead runs `partner wait` with its harness's longest command time limit, as for any bounded wait. kankan types nothing into the lead's session. While the lead is blocked in `partner wait` its screen shows it working, so the inactivity time ([agents T§5.10](workflowagents_spec_technical.md#510-inactivity)), which counts only a ready screen, does not run (F§7).

`kankan statusline` records nothing when `KANKAN_PARTNER` is set, so a partner of Claude Code can never overwrite the lead's cache reading.

## 8. Records and audit

`attempt.json`: `id`, `task_id`, `type`, `harness`, `mode`, `mode_reason`, `brief_sha256`, `started_at`, `deadline`, `directory` (the attempt directory, the value of `KANKAN_PARTNER_DIR`), `runner` (`pid`, `start`, `sid`, `boot_id`: a runner of another boot has no process left, so its stale identifiers are never signalled), `status` (`starting`, `running`, `stopping`, `done`, `failed`, `timeout`, `stopped`, `lost`), `failure` (null, `exit`, `usage_limit`, `logged_out`, `launch_failed`), `exit_code`, `ended_at`, `report`. Written atomically, by `partner start` and `end_attempts` under the partner lock, and by the runner for its own transitions; a transition never moves a final status back.

Audit log entries (`auditlog`): `partner_started` (instance, card, task, id, type, mode, mode_reason), `partner_ended` (instance, card, id, status, failure, seconds), `partner_command_refused` (partner id, command).

The `Partner outcome:` note (F§8) is written by the lead from its own judgement and the statuses `partner list` returns; kankan does not parse or enforce it, as for the team review outcome ([skills T§9.3](workflowskills_spec_technical.md#93-outcome-comments)).

## 9. Refusing agent commands

**Implements F§5 (refusal).** The command line checks for a partner **first**, before the code identity check (which can post alert A5), the board version check and any agent identification ([skills T§5.1](workflowskills_spec_technical.md#51-identification-and-checks-common-to-all)). A command is a partner's when `KANKAN_PARTNER` is set and not empty, or when one of its ancestor processes is the runner of an active attempt of the project (pid and start time from the records), which also catches a partner that dropped the variable. Every agent command, `task` and `note` included, then returns `not_owner` with `messages.PARTNER_COMMAND_REFUSED` ("partners run no kankan agent command; report to your lead instead"), logs `partner_command_refused` and changes nothing. The check precedes the `kankan-agent.json` fallback, which would otherwise identify a partner running in the lead's worktree as the lead. User commands (`status`, `doctor`, `skill show`, …) are not agent commands and are not affected; `partner-run` is not an agent command.

## 10. Adapters

**Implements F§5 (hand-off).** New adapter keys ([agents T§2.2](workflowagents_spec_technical.md#22-keys)), validated like `teamreview` (argument arrays, no shell syntax, only the named placeholders) and, like the start command, **refused without the harness's full-access arguments** ([agents F§2](workflowagents_spec_functional.md#2-harnesses-and-adapters)):
- `partner`: the brief-mode command, placeholders `{model}`, `{effort}` and optionally `{report}`;
- `partner_fork`: the fork-mode command, placeholders `{model}`, `{effort}`, `{session}` and optionally `{report}`; absent means no fork mode;
- `session_env`: the name of the environment variable holding the lead's conversation id.

The three keys go through the same loading, layer overrides and copies as the other keys, so a copied adapter (as the limit-detection fix required for the derived limit fields) keeps them.

Shipped values (checked against `--help` when implemented, [§1](#1-overview-evidence-and-unknowns)):
- Claude Code: `partner` = `claude -p --no-session-persistence --dangerously-skip-permissions --model {model} --effort {effort}`; `partner_fork` = the same with `--resume {session} --fork-session`; `session_env` = `CLAUDE_CODE_SESSION_ID`; the report is the end of the standard output ([§6.3](#63-the-runner) step 6).
- Codex: `partner` = `codex exec --ephemeral --dangerously-bypass-approvals-and-sandbox --skip-git-repo-check --color never --model {model} -c model_reasoning_effort="{effort}" --output-last-message {report} -`; `partner_fork` = `codex exec fork {session}` followed by the same options except `--color never`, which `codex exec fork` does not accept ([adapter notes](../docs/adapter-notes.md)); `session_env` = `CODEX_THREAD_ID`.

## 11. Settings

**Implements F§5 (time limit) and F§4 (parallel limit).** `tune.SETTINGS`, group `Agents` ([ops T§2.5](workflowops_spec_technical.md#25-settings)): `partner_timeout_minutes` (int, ≥ 1, default 20) and `partner_max_parallel` (int, ≥ 1, default 4), each with its description in `messages`; the properties files' documentation and the user manual's configuration reference are generated from them. Both are read by `partner start` when the attempt starts.

## 12. Skills

**Implements F§4, F§8.** A new shipped skill `kankan/skills/kankan-partners/` (`SKILL.md`, `LOADER.md`). `tune.SKILLS` gains it, `tune.PHASE_SKILLS["impl"]` becomes `("kankan-implementation", "kankan-teamreview", "kankan-partners")`, and `kankan.tune` creation adds its override and extension folders with their readmes ([skills T§3.4](workflowskills_spec_technical.md#34-the-folder)). Its procedure:
1. When `workflow.partners` is true and the task edits the branch, run `partner list`. Delegation begins, in each branch of the implementation skill:
   - for the first implementation, after the plan check and any approval of the revised plan;
   - after a review report, once the lead has judged its points;
   - after a test failure, once the lead has found the cause;
   - for a merge request, right after `git merge` when conflicts or edits remain, before the lead resolves or makes them (merge requests merge with Git, not `kankan sync`);
   - never in a plain merge.
   With `skipped` set (the `Workflow` item), the lead works alone and posts no partner note. With no `available` type, it works alone and posts `Partner outcome: no partner available` with the reasons before `done` (F§8).
2. Split the work as it unfolds and delegate most of it (F§4). For each subtask, write a brief outside the worktree and run `partner start`. The brief gives the goal, the files the partner may change, the decisions and user answers that matter, the card instructions that apply, the tests to run and the report wanted.
3. While attempts run, call `partner wait` repeatedly with the harness's longest command time limit, never a long `sleep`. When it returns `attention`, follow step 5. Touch none of the files given to running attempts.
4. Read each report and check the changes (`git diff`). On a failed attempt, keep or discard its changes, retry once with a corrected brief, then take the subtask over. A type with failure `usage_limit` or `logged_out` is no longer available in the task.
5. On `HOLD`, a suspension or a move, run `partner stop --all` before committing and `yield`; note what was left half done.
6. Before team review and `done`: no active attempt, then the `Partner outcome:` note with the counts of F§8, or `no subtask delegated` with the reason.

`kankan-implementation` gains, after judging the newest review or test failure (its step 3) and before the commit that precedes team review (now its step 6), a step naming `kankan-partners` (its step 4): delegate, then no active attempt and the outcome note before that commit. A lead continuing a card reassigned from a stalled agent works in a fresh conversation: the saved WIP may hold partners' changes, judged like any work in progress, and its outcome note counts only its own attempts. In `kankan-workflow`, the process rule ([background-work T](background-work_spec_technical.md)) adds `partner` to the commands that may run while processes are pending, and says that partners end only through `kankan partner stop`, never by signals. The skill-text test ([skills T§12](workflowskills_spec_technical.md#12-test-strategy)) covers the new commands and options.

## 13. Trello usage

No new endpoint. `partner start` reads the card live (C1 with `checklists=all`) for its list, `HOLD` and the `Workflow` item, as `teamreview` does; `partner list` makes the same read for the `Workflow` item when the task has not frozen it yet. Partner availability reads the value in force from the shared board view (L6) of the `Partner Agents` card. The context file reuses the reads of `kankan task` (the card and its comment thread) without downloading attachments. `kanban_requirements.md` gains a line for these reads beside the team review one.

## 14. Tests

- **Unit:**
  - `Partner Agents` spec, seeds, judging and effective lines, as for `Team Review Agents` (parametrized over `OPTIONAL_KEYS`); `effective_types` and `harnesses_of` include partners;
  - `partners=` parsing and validation, not inherited from the shared list, saving and reconstruction;
  - the frozen `partners_enabled` and `workflow.partners` by phase and kind;
  - availability (`model not verified`, a failure that excludes a type);
  - mode choice (same harness with and without `session_env`, other harness, no template); prompt and context file contents;
  - `wait_seconds` from an exact expiry, an estimate advanced by `partner_command_at`, a missing expiry and an expiry already near;
  - the parallel limit under concurrent `start` calls, with `starting` attempts counted;
  - each releasing and turn-ending command refused while an attempt is active and accepted after `stop`;
  - partner refusal by variable and by ancestry, before the code check and the `kankan-agent.json` fallback;
  - the statusline guard.
- **Runner** (with a fake partner script in `tests/fakes/fake_partner.py` that succeeds, fails, sleeps, prints a usage-limit message, starts grandchildren, and kills its runner):
  - each final status and failure;
  - the runner's own session, and the grandchildren gone after a normal exit and after a timeout;
  - a tool in a session of its own ended after a normal exit, a timeout, a `stop` and a runner killed outright;
  - a fork refused with a diagnostic falls back to brief mode; a fork stopped at once by a usage limit does not;
  - a type whose attempt failed with `launch_failed` is left out as `failed to start`;
  - an immediate stop with only an orphan attempt (no instance of that name) ends it;
  - fork refused, then brief;
  - the report from `{report}` and from the output;
  - the instance variables absent from the partner's environment;
  - after the runner is killed, `end_attempts` still ends the partner by session.
- **Launcher, stops and recovery** (`tests/test_partner_ending.py`, `tests/test_launcher_resume.py`, `tests/test_stop_start.py`, `tests/test_limit_reassign.py`, with a sleeping process recorded as an attempt's runner):
  - `end_task` ends the ending task's attempts and deletes its directory; `shutdown` ends them before the tree kill;
  - a restarted launcher ends the earlier tasks' attempts and deletes their directories, and the resumed lead finds the partners' changes;
  - an immediate stop and `instances.recover_recorded` (used by `instance recover --kill` and the reaping of a dead launcher) leave no partner process;
  - `reconcile --fix` and `destroy` remove orphaned directories;
  - the stop barrier defers on a live runner, and `retire` ends the stalled conversation's attempts and deletes their directory;
  - a record of another boot is `lost` without any signal.
- **Acceptance:** F§10 through the agent command line run in-process (`tests/agent_helpers.py`), with real runners and the fake partner (`tests/test_partners_e2e.py`, indexed in `tests/test_acceptance_index.py`). The cache premise ([§1](#1-overview-evidence-and-unknowns) item 4) and the fork behaviour are checked by hand on real harnesses and recorded in `docs/adapter-notes.md`.
