# Phase workflow — technical specification: agents

**Set.** The technical specification of [`workflowagents_spec_functional.md`](workflowagents_spec_functional.md); conventions, state directory, card records, ref transactions and lock order are in [`workflow_spec_technical.md`](workflow_spec_technical.md) ([§3](workflow_spec_technical.md#3-persistent-state)). Each section names the functional sections it implements and marks each mechanism reused, changed or new.

## 1. Overview

**Implements F§1.** Seats are replaced by **instances**, created and removed by a per-project **dispatcher**; the launcher and supervisor of a seat become those of an instance with few changes. What a seat chose for itself (which card, when to start) moves to the dispatcher; what it did with its card (activation, the agent's terminal, signals, forwarding, convergence of its own card) stays in the launcher, so running instances go on while the dispatcher is down (F§5.5).

## 2. Adapters

**Implements F§2, F§3.** Reused: `adapters.py`, `adapters_default.json`, `model_catalog.py`.

### 2.1 Layers

The adapter of a harness is the shipped `adapters_default.json` entry, deep-merged with `~/.config/kankan/agents.json` and then with `kankan.tune/agents.json` of the main checkout (objects merged key by key, other values replaced; a `null` deletes the key). An adapter that fails validation (missing required key, a `command` without every `full_access` argument, an invalid regular expression) stops the launchers and the dispatcher of that harness with `config_error` and alert A1; `doctor` reports it. A shipped entry can inherit another's with `based_on` ([agy-quota-groups T§2](agy-quota-groups_spec_technical.md#2-the-adapters)).

### 2.2 Keys

| Key | Use |
|---|---|
| `command`, `full_access` | start command; it must contain every `full_access` argument |
| `model_args`, `effort_args` | argument templates with `{model}`, `{effort}` |
| `models`, `models_from` | the adapter's model list, or the harness's catalog (`command` printing it, or a cached `file`), each model with `family`, `version`, `variant`, `display`, `efforts` |
| `login_check`, `login_check_confirms`, `login_command`, `login_url`, `login_user_code`, `login_code_prompt`, `login_files`, `logged_out`, `logged_out_layout`, `login_expiring` | login detection and attempts ([§8](#8-logged-out-harnesses)) |
| `new_conversation`, `exit_command`, `submit_key`, `queue_while_working`, `restart_keep` | driving the agent ([§5](#5-the-launcher)) |
| `ready`, `working`, `limit`, `limit_line_prefix`, `limit_reset`, `known` (dialogs with their answer keys), `harness_prompt`, `harness_operation`, `trust`, `trust_answer`, `prompt_line` | screen classification ([§5.4](#54-screen-classification)) |
| `temporary_error` | the messages of a temporary error of the model service, shipped for Codex only ([auto-resume T§7](auto-resume_spec_technical.md#7-temporary-errors)) |
| `status` | the status channel ([§5.5](#55-writes-and-confirmed-delivery)) |
| `prompt_cache` | `expiry` (`exact`, `estimated`), `lifetime_minutes`, `reporter` ([§5.7](#57-prompt-cache)) |
| `model_check`, `model_check_home` | the one-shot check ([§3.6](#36-model-checks)) |
| `inspector`, `inspector_home` | the Inspector's read-only invocation and its private home, `model_check_home` when absent ([inspector T§2](inspector_spec_technical.md#2-scheduling-and-isolated-runs)) |
| `model_rejected`, `limit_causes`, `login_check_out` | the reading of a check's output ([Claude model-check amendment](claude-model-checks_spec_technical.md#1-probe-classification), [Codex model-check amendment](codex-model-checks_spec_technical.md#2-adapter-changes)) |
| `version_command` | the harness version, recorded per check |
| `model_check_timeout_seconds` | the model check's timeout (90) |
| `start_timeout_seconds` | the start deadline (120) |
| `exit_timeout_seconds` | the agent-exit deadline (reused from `adapters.py`) |
| `usage` | `protocol` and `command` that read the harness's usage allowance; empty: never read ([harness-usage T§2](harness-usage_spec_technical.md#2-the-adapter-key-usage)) |
| `skills_dir` | the harness's user skill folder (`~/.claude/skills`, `~/.codex/skills`), [skills T§2](workflowskills_spec_technical.md#2-skill-files-and-commands) |
| `teamreview` | the team review command template ([skills T§9.1](workflowskills_spec_technical.md#91-kankan-teamreview)) |
| `label_color` | colour of the agent type labels (new; `orange` for `claude`, `green` for `codex`) |

### 2.3 Types

**Implements F§3.** A type is parsed with `^([a-z][a-z0-9]*)-([a-z]+)(\d*)([a-z]*)-([a-z]+)$` into harness, family, version digits, variant and effort; it is valid when the harness has an adapter, a model of the catalog has that family, the version digits equal its version without dots, the variant equals its variant (empty when none), and the effort is in its `efforts`. The compact name of a model is `family + version without dots + variant` (`opus55`, `gpt61sol`). The display name for claim comments, `status` and review headers is the model's `display` from the catalog, or `<family> <version>` with the variant appended. A model alias without a version (`sonnet`) is never a type; `migrate` resolves it to the version it names ([ops T§3](workflowops_spec_technical.md#3-board-version-and-kankan-migrate)).

### 2.4 `kankan adapter check`

`kankan adapter check <instance>|<file> [--harness <harness>]` captures the instance's pane (or reads the saved screen; `--harness` is required for a file), runs the classifier ([§5.4](#54-screen-classification)) on its last `tail_lines` lines and prints the classification, the indicator and pattern that fired, and, for an instance, whether the harness has a status channel and the last status heard with its age.

## 3. Phase setting cards

**Implements F§4.** Changed: `boardsettings.py`, `boardconfig.py`, `settings_setup.py`; reused: the evaluation rules, the activity age and the feedback journal.

### 3.1 Cards

**Implements F§4.1.** Titles `Analysis Agents`, `Implementation Agents`, `Review Agents`, `Integration Agents`, `Team Review Agents`, `Partner Agents`, keys `analysis`, `impl`, `review`, `integration`, `teamreview`, `partners`. Every card has one checklist per known harness that is loaded, the first item of which is the switch `<harness> enabled` ([harness-enable T§2](harness-enable_spec_technical.md#2-the-switch-in-the-choice-tree), [harness-enable T§3](harness-enable_spec_technical.md#3-card-specifications)). Items are full type names, ordered by the catalog's family order (most powerful first: the adapter's `models` order), then version descending, then effort in the adapter's `efforts` order (highest first). The description is generated help text.

### 3.2 Reading and judging

**Implements F§4.2, F§4.3, F§4.7.** A changed value applies from the next card: idle instances of the old type are stopped and removed by the dispatcher ([§6.6](#66-idle-instances)), and the next card gets an instance of the new type; holders keep their type until release. `board-settings.json` holds, per card, its ID, the last judged state and `last_activity`, the **value in force** per harness and the pending feedback. Setting cards are read with `board.settings_cards(kankan_list, max_age(settings_poll_seconds))` by the dispatcher (while at least one instance runs) and by every launcher as a fallback when the dispatcher is not alive, and live by `doctor` and `up`. A card is judged only when its `dateLastActivity` is at least 10 seconds old. Judgement per checklist: the switch is read first, an unticked one disabling the harness; otherwise the choice tree is judged, and a missing checklist of a harness not in use is valid on a phase card ([harness-enable T§4](harness-enable_spec_technical.md#4-judgement)). A valid change updates the value in force and queues the comment "applied: `<old>` → `<new>`, from the next task"; an invalid card keeps the value in force, gets `Error` (cause `settings`) and the comment of F§4.2 (op-id from the card's checklist state hash), once per state. Fixing the card removes the `Error` with that cause. Comments are posted by the feedback journal (`boardsettings.drain_actions`) outside the project lock; each card keeps the latest 10 of kankan's comments (older ones deleted), never deleting people's comments.

### 3.3 Missing and unknown cards

A setting card deleted, archived or moved out of `kankan` keeps its value in force; `doctor` recreates it with that value ticked. Unknown and duplicate cards: [workflow T§4.4](workflow_spec_technical.md#44-the-kankan-list).

### 3.4 Seeds

**Implements F§4.4.** `kankan up` saves the seeds in `config.json` and, under `settings_setup.py`'s `settings-construction.lock` (with short `project.lock` holds and its `construction` guard against mid-build evaluation), creates a missing card with the switches and seeds of the harnesses it names ticked and the other switches unticked, and, for a card it names with a list, writes every checklist: ticked switch and seed path for the named harnesses, unticked switch alone for the others ([harness-enable T§6](harness-enable_spec_technical.md#6-writing-the-checklists)). A card invalid from creation leaves the seeds in force. Omitting `teamreview=` on the first `up` creates `Team Review Agents` with all checklists unticked; omitting it on a later `up` keeps the saved teammates; passing it empty clears them. `up` and `doctor` print each effective value with its origin (`card`, `seed`, `card invalid: seed`).

### 3.5 Effective values

`effective(phase, harness)`: the value in force from `board-settings.json`, or the seed when the card was never valid; a stored `None` stays `None`. The **types of a phase** are the effective types of its serving harnesses (`boardsettings.serving`): the configured ones in the order of `up`, then the others enabled on the card in the shipped order. A harness left out of a phase by `up` keeps its checklist, with the switch unticked; kankan deletes no checklist. See [harness-enable T§5](harness-enable_spec_technical.md#5-values-in-force) and, for boards of earlier versions, [harness-enable T§7](harness-enable_spec_technical.md#7-existing-boards).

### 3.6 Model checks

See the [Claude model-check amendment](claude-model-checks_spec_technical.md) and the [Codex model-check amendment](codex-model-checks_spec_technical.md) for how model checks handle usage limits, confirmed logouts and explicit rejections.

**Implements F§4.5, F§4.6.** Reused: `modelcheck.py`. A check runs the adapter's `model_check` template in an empty temporary directory, with `model_check_home` preparing a private home (for Codex, `CODEX_HOME` pointing to a temporary directory with only a symlink to `auth.json`), under the adapter's `model_check_timeout_seconds` (90). The shipped templates:
- Claude Code: `claude -p --no-session-persistence --model <model> --effort <effort> --setting-sources "" --settings '{"autoMemoryEnabled":false}' --tools "" --strict-mcp-config --disable-slash-commands --exclude-dynamic-system-prompt-sections "Reply OK"` (`--disable-slash-commands` keeps skills out; about 2,800 tokens);
- Codex: `codex exec --ephemeral --skip-git-repo-check -c skills.bundled.enabled=false --model <model> -c model_reasoning_effort="<effort>" "Reply OK"` (without the `skills.bundled.enabled=false` option Codex copies its bundled skills into `CODEX_HOME/skills/.system/` and the request grows from about 2,300 to 2,900 tokens; measured with codex-cli 0.174.0).

Results are kept in the shared versioned cache `~/.cache/kankan/v2/model-checks.json` (locked by `model-checks.lock`; unknown keys ignored on read for forward compatibility), keyed by harness, harness version (`version_command`), `model_check` template, model and effort, with the time and `ok`, `rejected` (with the harness's message) or `timeout`. Keeping v0.2 caches under `~/.cache/kankan/v2/` (including `<harness>-models.json` for `model_catalog.py`) isolates v0.2 from older or newer kankan installations sharing the machine. A combination needs a check when it has none for the current harness version; the dispatcher runs needed checks in a background thread, never under a lock and never delaying `HOLD`, moves or stop requests; a `timeout` is retried after 10 minutes. Until `ok`, the combination's type waits with `not verified`; `rejected` sets `Error` on the setting card with the message, and the type waits with `not verified` until the tick or the harness version changes; on `Team Review Agents`, `kankan teamreview` skips that teammate with a note. A type whose program is not installed gets `Error` on its card ([harness-enable T§8](harness-enable_spec_technical.md#8-a-harness-whose-program-is-not-installed)). `doctor` runs the checks of every effective combination in the foreground.

**Withdrawn combinations.** When the catalog changes (detected by a hash of the adapter's model list in `board-settings.json`), the cards are judged again at once; on the checklists with a ticked switch, `doctor` adds new items unticked, deletes items no longer offered, restores the order, and for a deleted ticked item with no other tick, ticks the value in force when still offered, otherwise the seed, reusing `retick`'s tick-before-delete order, printing and commenting (without mentions or members added) the text of F§4.6.

## 4. Instances

**Implements F§5.1, F§5.5.** Changed from `seats.py` (now `instances.py`) and `seatstate.py` (now `instancestate.py`).

### 4.1 Names

**Implements F§5, F§5.1.** `<phase>-<harness>-<n>`, phase one of `analysis`, `impl`, `review`, `integration`, `n` ≥ 1; valid names match `^(analysis|impl|review|integration)-[a-z][a-z0-9]*-[1-9][0-9]*$`. The dispatcher picks, under the project lock, the lowest `n` for which no `refs/agent-instances/<name>` exists.

### 4.2 Instance leases

**Reused:** the seat lease (ref + flock + session token), `procutil` (subreaper, `reap_adopted`) and the adapter's `restart_keep` preservation of shared daemons such as `codex app-server --managed-daemon`.
- The ref `refs/agent-instances/<instance>` points to a blob `{schema: 2, instance, phase, harness, type, session, host, boot_id, created}`. The dispatcher creates it (with `session: null`) when it assigns a card to a new instance or starts an instance; the ref exists for as long as the instance does.
- **Occupation.** A launcher starting for an instance takes the project lock, then takes the flock `instances/<instance>.lock` without blocking. In one ref transaction it replaces the ref with a new `session` (16 random hex bytes), its `boot_id` and its own identity, and rewrites the `session` of every record the instance holds with `held=active` to the new one; the old session is thereby fenced out: every agent command and every record transaction verifies the ref's oid ([workflow T§3.3](workflow_spec_technical.md#33-ref-transactions)), while the resumed card stays the instance's. The launcher retains the flock for its lifetime and releases the project lock before waiting for predecessor processes to exit.
- **Liveness** (`instances.liveness`, reused): `alive` (the flock is held), `free` (no flock, no process of the recorded session), `unavailable` (no flock but processes of the recorded pane session survive: they are terminated before the worktree is reused, checking `boot_id` and each process's start time so a recycled PID is never killed), `dead` (the ref names a session whose launcher is gone).
- **Process record** `instances/<instance>.proc.json`: supervisor and launcher PIDs with start times, the pane, the tmux session, the launcher's code identity (`build.identity()`), `gave_up`.

### 4.3 tmux sessions

**Implements F§5.1, ops F§10 tests 15, 19.** Reused: `tmux.py`.
- **Prefix.** The setting `session_prefix` (default `kk-`, [ops T§2.5](workflowops_spec_technical.md#25-settings)) must match `^[A-Za-z0-9_]+-$`; commands that read the configuration refuse another value with `config_error`. The **hidden prefix** puts `x` before the final `-` (`kk-` → `kkx-`, `ai-` → `aix-`), so a hidden name never starts with the prefix.
- **Names.** `<project>` is the `project_name` setting (default: the clone directory's name), sanitized (characters other than letters, digits, `_` and `-` replaced by `_`).

| Session | Name |
|---|---|
| agent instance | `<prefix><project>-<instance>` |
| instance starting, before its launcher renames it | `<hidden><project>-<instance>-starting-<6 hex>` |
| dispatcher | `kankan-<project>` (F§7.1; its pane runs no agent) |
| login attempt, login probe | `<hidden><project>-login-<harness>`, `<hidden><project>-probe-<harness>` |
| `kankan resolve` | `<hidden><project>-resolve-<shortLink>` |

- The launcher renames its starting session to the instance name before it starts the agent, so an instance's agent never runs under the hidden prefix; only the probe runs a real agent under it. The configured prefix therefore marks the agents' sessions, so that users and tools tell them from kankan's own sessions, which are hidden behind `<prefix>x-`.
- **Finding sessions.** Every session gets the option `@kankan_repo` (the clone path) at creation; `stop`, `status`, `destroy` and recovery find the project's sessions by that option (`sessions_with_option`), never by name. A changed prefix loses no session: running ones keep their names. A wanted name taken by a session of another clone or of nobody stops the launcher with `config_error`, naming the session and its owner and suggesting the `project_name` setting.

### 4.4 Agent environment

Reused: `agents_cmd.agent_path`, `kankan-agent.json`. The agent runs with `KANKAN_INSTANCE`, `KANKAN_SESSION`, `KANKAN_PROJECT` (the clone path) and a `PATH` whose first entry is `<gcd>/kankan/bin`, holding only a `kankan` wrapper that execs `build.command()`, so agents run the launcher's kankan without seeing its interpreter's tools. For harnesses that run commands without the environment (Codex's daemon), the launcher writes `kankan-agent.json` (`instance`, `session`) in the worktree's private Git directory (`git rev-parse --git-dir`); agent commands use it when the variables are absent and the current directory is in that worktree.

### 4.5 Worktrees

Created by the launcher at the instance's first start (`git worktree add --detach <root>/<project>/<instance> <default integration tip>`), kept across restarts, reused and removed only when registered as a linked worktree of this repository. Instance removal rechecks both leases and that the instance holds no card under the project lock. Git removes the worktree, using `--force` only for a registered, detached question checkout. An unreadable or dirty worktree is kept, with its files named by alert A8 ([§5.9](#59-unrecognized-screens)), and reported by `doctor`. A Git removal failure leaves the path and instance record in place. The worktree root must not overlap `<gcd>/kankan` (checked by `up` and `destroy`). Any `<worktree_root>/<project>/teamreview-<instance>` snapshot worktree is cleaned up at task end and when the instance is removed.

### 4.6 Instance state

`instances/<instance>.state.json`, changed only through `instancestate.update_state` under `<instance>.state.lock` (reused from `seatstate`). Fields:

| Field | Meaning |
|---|---|
| `task` | the activated task: `id`, `card`, `phase`, `kind`, `assignment`, `prompted_at`, `integration_branch` ([workflow T§10.4](workflow_spec_technical.md#104-integrate)), `review_head` in review ([workflow T§9](workflow_spec_technical.md#9-review-phase)), `after_lock` (the after-lock steps still to do, [§6.4](#64-assignment)), `question_label_removed` on question cards ([workflow T§11](workflow_spec_technical.md#11-question-cards)) |
| `assignment_hint` | the dispatcher's assignment for an idle instance (record oid, card), read by the launcher |
| `launcher_state` | `starting`, `idle`, `working`, `waiting_human`, `limited`, `suspending`, `closing`, `stopping`, `logged_out` |
| `state` | the instance state shown to the user: `working`, `waitinguser`, `idle`, `stalled` ([§5.3](#53-signals-and-states)) |
| `signal` | the last agent signal `{task_id, kind, payload}` |
| `label_causes`, `comment_cursor`, `verifications`, `main_moved_count`, `block_journal`, `policy_seen`, `synced_with` | reused or as described in [workflow T](workflow_spec_technical.md); `attachment_cursor` (per card, the date of the newest member attachment forwarded, [workflow T§20.3](workflow_spec_technical.md#203-forwarding-comments)) goes with `comment_cursor` |
| `limit_recovery` | the usage-limit stall of a Codex, Devin or Antigravity agent, the only persisted evidence of its recovery ([agy-quota-resume T§2](agy-quota-resume_spec_technical.md#2-state-and-restart), [auto-resume T§2](auto-resume_spec_technical.md#2-modules-and-state)) |
| `overload` | the temporary error of the model service that kankan is resuming the agent from ([auto-resume T§2](auto-resume_spec_technical.md#2-modules-and-state)) |
| `stop_requested`, `suspend_requested`, `delivery`, `task_activity`, `turn_ended_at`, `status_last`, `status_silent`, `status_period`, `screen_blocked`, `worktree_blocked`, `question_checkout`, `prompt_cache`, `prefix_written`, `harness_prompt`, `notes` | [§5](#5-the-launcher) |
| `convergence_failures` | number of failed convergence moves per card ([workflow T§19.2](workflow_spec_technical.md#192-convergence)) |
| `pending_forward` | a waiting holder's comment and attachment prompt together with its task ID, cursors, stable operation ID and `queued`, `sending` or `confirmed` status. A restart of the same assignment requeues a forward found `sending`. While the assignment is held, a confirmed forward retains its state until its board acknowledgement succeeds ([workflow T§20.3](workflow_spec_technical.md#203-forwarding-comments)) |

## 5. The launcher

**Implements F§5.2–F§5.7, F§9, F§11.** Changed from `launcher.py`.

### 5.1 Process chain

`kankan supervisor --instance <instance>` is the pane's first process; it runs `kankan launcher --instance <instance>` and restarts it when it exits with a code other than 0 (normal exit) and `FATAL_EXIT` = 3 (configuration error: not restarted, alert A1), giving up after 5 failures in 10 minutes (`MAX_RESTARTS`, `WINDOW_SECONDS`; alert A3, `gave_up` in the process record). Both are internal commands hidden from help. The supervisor ignores `SIGINT`, `SIGTSTP` and `SIGQUIT` so a user's keys in the pane reach the agent.

### 5.2 The step

[false-usage-limits T§2](false-usage-limits_spec_technical.md#2-separate-cardless-recovery-from-held-card-and-retirement-tracking) performs cardless recovery before dialog and screen-watch early returns.

Every `SCREEN_POLL` (1 second) the launcher runs one step, in this order (reused order, changed content):
1. refresh settings from the properties files (cheap: by modification time);
2. lease check: the ref still names its session (otherwise exit 0 at once: recovered elsewhere);
3. code check ([§11](#11-version-mismatch));
4. capture and classify the screen ([§5.4](#54-screen-classification)); record the status channel; observe a usage-limit report and a temporary error, before any board check ([agy-quota-resume T§1](agy-quota-resume_spec_technical.md#1-observation-and-deadline), [auto-resume T§7](auto-resume_spec_technical.md#7-temporary-errors));
5. login step ([§8](#8-logged-out-harnesses));
6. delivery confirmation ([§5.5](#55-writes-and-confirmed-delivery));
7. known dialogs, trust window, unrecognized-screen watch ([§5.9](#59-unrecognized-screens)), the watch skipped while a recovery is open ([auto-resume T§8](auto-resume_spec_technical.md#8-order-of-a-step));
8. usage-limit tracking ([§5.8](#58-usage-limits));
9. every `wait_poll_seconds`: its card's convergence, `HOLD` and move checks, forwarding ([workflow T§20.3](workflow_spec_technical.md#203-forwarding-comments)), approval ticks, `Question done`, whether `question` was removed on a held question card, the title prefix;
10. the handler of its launcher state, where `limited` also runs the recovery from usage limits and `working` the recovery from temporary errors ([auto-resume T§8](auto-resume_spec_technical.md#8-order-of-a-step)).

### 5.3 Signals and states

[suite warden T§7](suitewarden_spec_technical.md#7-the-launcher) adds the launcher state `waiting_tests`, shown as `waitingtests`, and the signal of the same name. `waiting_tests` is also one of the turn states of [§5.7](#57-prompt-cache).

Agent commands record their outcome as a **signal** in the instance state (`write_signal`, matched by task ID: a signal of another task is ignored):

| Signal | Sent by | Launcher action |
|---|---|---|
| `done` | `done` in any phase, `changes`, `tests-failed`, failed `verify`, `block`, `question`, `handoff` | close the task: new conversation at the next task; instance `idle` |
| `released` | `yield` | as `done` |
| `waiting` | `ask`, `fail`, an approval request, `answer` | `waiting_human` |
| `continue` | `make-task`, a hand-over not needing approval | stays `working` |

The instance state is derived: `working` for `starting` with a task, `working`, `suspending`, `closing`; `waitinguser` for `waiting_human`; `idle` for `idle` and `starting` without task; `stalled` for `limited` and `logged_out`. Every change of the derived state updates the title prefix of the held card.

### 5.4 Screen classification

[false-usage-limits T§1](false-usage-limits_spec_technical.md#1-require-diagnostic-wording) removes the bare monthly spend pattern and confines shipped prefixes to the diagnostic row.

**Implements F§5.6.** Reused: `adapters.classify`. The launcher captures the pane (`tmux capture-pane -p`), keeps the last `tail_lines` non-empty lines, and classifies in this order, matching `adapters.classify`: `known` → `harness_prompt` → `trust` → `limit` → `working` → `logged_out` → `ready` → `unrecognized` (`unknown`). `adapters.classify`'s stale-limit rule applies: two `prompt_line` matches, or a `working` match, below the last limit line end the limit. Each class is a list of regular expressions of the adapter, matched on the tail with colours and OSC sequences removed. Codex's `ready` list holds its usual footer hint (`← for agents · ? for shortcuts`) and its text-selection footer (`^c copy · enter copy & follow · esc clear`), which replaces the hint while a user's mouse selection lasts and goes away at the next key typed; both footers also show while Codex works, so `working` taking precedence keeps a selection during a turn from reading as ready.

### 5.5 Writes and confirmed delivery

**Implements F§5.6 (writes, startup, confirmed delivery).** Reused: `launcher` delivery, `agentstatus.py`.
- **Writing.** Texts are pasted through a tmux buffer (`load-buffer` then `paste-buffer -p`, bracketed paste) and submitted with `submit_key`, so multi-line texts arrive whole. kankan writes only on a `ready` screen, or, when `queue_while_working` is true, a queued message while working; the recovery from usage limits and temporary errors types through its own guarded sequence ([auto-resume T§4](auto-resume_spec_technical.md#4-typing-a-text)). It never sends `Esc` or interrupt keys. While a client attached to the session typed within `write_quiet_seconds` (`client_activity`), writes wait.
- **Task start.** Immediately before pasting, the launcher reads the card live and checks its board, list and `HOLD` label. The new-conversation command (`/clear`, `/new`), then, on the next ready screen, the prompt `Run the current kankan task (<phase skill> skill).`; an agent started or restarted for the task gets the prompt alone.
- **Status channel.** For a harness with `status` (Codex ≥ 0.173: OSC 7501 with key `state`), `agentstatus.OscChannel` listens only in bounded periods (start and confirmation): it reads the pane's output through `pipe-pane` into the FIFO `instances/<instance>.status.fifo`, with `timeout -s KILL <hard deadline>` bounding tmux buffering and an existing user `pipe-pane` preserved. `status_period` in the instance state lets a launcher clean up an orphan pipe after a launcher crash. Values are mapped (`idle`, `done` → ready; `working`, `blocked` → busy; `clear` → exited). Before the first write after a start, it waits for a ready screen and a ready statement held for `settle_seconds` (2). A `clear` while the trust window closes is followed by ready and handled the same way. A channel reporting an unknown value, or silent for `silent_seconds` (20) after the first ready screen, is **silent** until the next start; kankan then relies on the screen (for Codex, its hint line `← for agents · ? for shortcuts`). For a harness without a channel, the first write waits for `ready_settle_seconds` of uninterrupted ready screen.
- **Confirmation.** A task prompt, a forward of member input or a question turn prompt is confirmed when, within `confirm_seconds` (15), the status channel shows the adapter's `confirm` sequence (`busy` for Codex prompts), the screen shows the agent working, or the agent runs an agent command for the task (`task_activity`). A new-conversation command is confirmed only when the adapter declares a sequence for it; Codex's `/new` is not confirmed (it can leave Codex idle), so after it the launcher answers a location dialog if one appears and sends the prompt on the next ready screen; an ignored `/new` leaves the task in the previous conversation without error. Without confirmation the text is sent once more on a ready screen; a second failure sets `Error` (cause `delivery`) with the last 15 lines of the screen and how to deliver by hand; the `Error` is removed when the agent starts working; removing it by hand while the agent is idle gives two more attempts.
- **Started task.** From the moment the task prompt is sent, the task counts as started: a stop, `HOLD` or a move suspends it as started and cancels retries; a stop between the new-conversation command and the prompt gives the card back unstarted (`release_unsent`). While a delivery awaits confirmation the instance takes no other card and keeps its type.

### 5.6 Suspension

**Implements workflow F§12, workflow F§13.1.** The suspension request "kankan: commit your work in progress and run `kankan yield`; the card was <reason>." is written when the screen is ready, or queued while working when the adapter allows it; otherwise at the next ready screen. For a Codex, Devin or Antigravity agent stalled by a usage limit, it is typed at the reset in place of `resume` ([auto-resume T§6](auto-resume_spec_technical.md#6-suspension-at-the-reset)). `suspend_requested` records the request until paste. The delivered cause stays in the task as `suspend_cause` so `kankan task` shows `hold_wip` and `kankan yield` records the reason. A `waitinguser` holder on a question card, or on a task card with a clean worktree, is released directly by the launcher (`git checkout --detach`, record holder cleared, prefix removed, card left in its list). A `waitinguser` holder on a task card with a dirty worktree receives the suspension request (`commit WIP and kankan yield`) so uncommitted work is committed to the card branch, never left stranded in the worktree. An agent that ignores the request is stopped by inactivity ([§5.10](#510-inactivity)).

### 5.7 Prompt cache

**Implements F§5.3, workflow F§14.4.** Reused: `statusline.py`. `exact` (Claude Code): kankan starts Claude Code with `--settings '{"statusLine": {"type": "command", "command": "kankan statusline"}}'`; `kankan statusline` records the cache expiry reported in the status line JSON (`instances/<instance>.cache.json`) and then runs the user's own status line command (the first `statusLine` of type `command` in the worktree's `.claude/settings.local.json`, `.claude/settings.json`, then `~/.claude/settings.json`) and prints its output. `estimated` (Codex, or a Claude Code that reported nothing): the end of the agent's last turn (`turn_ended_at`, from the status channel or the ready screen after working) plus `lifetime_minutes`. A restarted agent is cold. For a comment posted mid-turn on an `estimated` harness, [workflow T§20.4](workflow_spec_technical.md#204-the-cache-note) applies (`now + lifetime_minutes`). The warm/cold prefix is refreshed by the launcher when the expiry passes.

### 5.8 Usage limits

[false-usage-limits T§2](false-usage-limits_spec_technical.md#2-separate-cardless-recovery-from-held-card-and-retirement-tracking) skips limit entry during closeout and for idle cardless launchers, and preserves retirement episodes.

**Implements F§5.4.** Reused: limit tracking. A `limit` screen on a held task outside closeout and while no completion signal of the held task is pending makes the instance `limited` (`stalled`); the screen classifier and model checks share `adapters.limit_reset_text` to associate a reset with the limit that triggered it. A reset in a later `·` segment applies only if that segment and any intervening segment introduce no other limit before the reset. When a reset is found in the last limit message, the time is read in its time zone or the server's (a past time means the next day), and the card gets `Resume YYYY-MM-DD hh:mm` (the previous owned `Resume` label removed when the time changes). When the blocking limit has no reset, the previous owned label is removed instead. These label writes are independent of the reassignment offer, which `limit_reassign` creates and processes from the confirmed episode whether or not a label exists ([limit-reassign T§1](limit-reassign_spec_technical.md#1-state-and-offer)); an estimate appearing, changing or disappearing in one episode is only a label update. A limit is recognized only from the harness's own message, which starts its line ([limit detection T§2](limit-detection_spec_technical.md#2-anchored-limit-patterns)): when the adapter is loaded, each `limit` pattern is anchored after `limit_line_prefix`, a regular expression matched at the start of a line (shipped Claude Code and Codex defaults allow same-row whitespace, an optional marker and up to three words without sentence punctuation; Devin allows same-row leading whitespace; empty means leading whitespace only), each as a group that keeps its own inline flags, after a `^` that enforces the line start for any prefix; the gaps of the default patterns stop at sentence punctuation. Devin’s standalone `▲ Quota exhausted` heading counts even when the ready composer is visible below it. On a held task of a Devin agent whose blocking limit states no reset, kankan types `/usage` once per report, when no client is attached, the input line is empty and the session is quiet ([auto-resume T§4](auto-resume_spec_technical.md#4-typing-a-text), [T§5](auto-resume_spec_technical.md#5-usage-limits)). It reads the reset countdowns from the exhausted daily and weekly buckets in the response and uses the latest reset. A limit sentence later in a line of the agent's own reply never counts; `kankan adapter check` reports the configured pattern that matched. The limit counts only while it is the latest thing on the screen: a submitted prompt line (`prompt_line`) followed by the ready screen, or the agent working, below the message ends it, removes the label and restores the previous state. For Devin, a one-row `/usage` echo is not counted as a submitted prompt ([devin-echo T§4](devin-echo_spec_technical.md#4-the-last-submitted-prompt)). A pending completion signal of the held task ends it in the same way, also while a dialog or a blocked screen is shown, subject to reassignment and retirement tracking ([false-usage-limits T§2](false-usage-limits_spec_technical.md#2-separate-cardless-recovery-from-held-card-and-retirement-tracking)). For Codex, Devin and Antigravity, the launcher types `resume` after the reset, after closing Antigravity's quota menu ([agy-quota-resume T§4](agy-quota-resume_spec_technical.md#4-input-and-confirmation), [auto-resume T§5](auto-resume_spec_technical.md#5-usage-limits)); their stall ends only on a completion signal or once the turn is proved to continue, a limit that answers the task prompt confirms its delivery, a notice older than the card does not stall it, and the label follows the deadline pinned at the first report ([agy-quota-resume T§1](agy-quota-resume_spec_technical.md#1-observation-and-deadline)). While any instance of a harness is `limited`, the dispatcher starts no new instance of that harness, except that a free type is stopped only by a `limited` instance of a free type ([harness-usage T§6](harness-usage_spec_technical.md#6-choosing-a-type)). A reset date without a year that would be more than 180 days in the past belongs to the next year ([harness-usage T§3](harness-usage_spec_technical.md#3-reading)). A stop request pending 30 minutes in `limited` with a card and no recovery, hence on Claude Code, gets one comment (op-id `stoplimit-<task>`) with `kankan instance recover <instance> --kill`.

### 5.9 Unrecognized screens

**Implements F§5.7.** New in v0.2 (the corresponding seat feature was specified, not implemented).
- **Episode.** The launcher keeps `screen_blocked = {since, fingerprint, reported, comment_id, error_set}`; `since` is set at the first unrecognized classification and cleared at the first recognized one; a change from one unrecognized screen to another keeps the episode. The watch is skipped while a recovery from a usage limit or a temporary error is open ([auto-resume T§8](auto-resume_spec_technical.md#8-order-of-a-step)). The instance is **blocked** once `now − since ≥ screen_blocked_minutes`.
- **With a card.** At blocking: `Error` (cause `screen`) and one comment per episode (op-id `screen-<task>-<since>`) quoting up to the last 15 non-blank lines (colours and URLs removed) and, when kankan's last write was less than one minute before `since`, that write and its age. Recognized again: the `Error` with that cause is removed, the recovery comment posted, and the pending write (new-conversation command or prompt) sent on the next ready screen. An `Error` the user removed during the episode is not set again in it.
- **`keys:` answers.** While the episode's `Error` is on the card, the forwarding poll also runs on the blocked instance; a member's comment whose first line matches `^keys:\s*(.+)$` is parsed: tokens split on spaces, each a single printable character or one of `Enter`, `Esc`, `Tab`, `Space`, `Up`, `Down`, `Left`, `Right`, `BSpace` (case-insensitive), at most 10. Unknown names get the refusal comment. Otherwise, when the current screen's fingerprint (the hash of its normalized last 15 lines) equals the reported one, the keys are sent with `tmux send-keys` one by one and the confirmation comment posted; otherwise the "screen changed" comment. Each `keys:` comment is used once (its ID kept in `notes.keys_done`). Other comments wait. On a question card a `keys:` comment is never a turn.
- **Without a card.** `status` shows `blocked: unrecognized screen since <time>`; the audit log records it once per episode; the dispatcher does not assign to a blocked instance; alert A7.
- **Dirty worktree without a card.** A dirty worktree is an instance problem, not a card's. The idle launcher checks its worktree (`dirty_files`; a worktree Git cannot read counts as dirty) every `wait_poll_seconds` and before it accepts an assignment (hint or record scan). Uncommitted changes open the episode `worktree_blocked = {since, files}` in its state, logged and posted as alert A8 once per episode; the launcher activates nothing and gives an assignment already made for it back with `release_unsent` (the card gets no label and no comment). The dispatcher skips the instance as it skips a blocked screen; it still counts against the maximum, so other cards wait with `max reached` or go to another instance. The episode ends by itself once the worktree is clean. `status` shows `blocked: worktree dirty since <time>`. The leftovers of a question card's checkout (`question_checkout`, set by a question card's activation and cleared by any other, [workflow T§11.2](workflow_spec_technical.md#112-checkout)) are no block: the next activation discards them. A card the instance holds follows [workflow T§19.3](workflow_spec_technical.md#193-resuming) instead.
- **Startup.** While the agent starts, an unrecognized screen is covered by the startup deadline (the adapter's `start_timeout_seconds`, 120); the failure comment and the audit log add the screen's last lines.
- **Known dialogs** are answered with their keys (Codex's retirement notice: "Use existing model", its text recorded in the audit log). The **trust window** is answered only when the worktree (resolved) is under the resolved `worktree_root`; otherwise a warning is logged and the launcher waits.

### 5.10 Inactivity

[suite warden T§7](suitewarden_spec_technical.md#7-the-launcher) runs before this rule: an agent that is ready while its full test run is open waits for it, or gets its result.

**Implements F§5.6 (inactivity), F§9.** A `working` instance whose screen has been ready without a signal for `idle_ready_minutes` (×3 while `suspending`; time while logged out excluded) sets `Error` with "agent stopped without a signal" (cause `inactivity`); on a question card the conversation goes on. After a harness prompt ([§9](#9-harness-prompts)), a ready screen held for `harness_ready_seconds` without a signal is treated as a question instead. While a temporary error of the model service is open, this rule is not reached ([auto-resume T§7](auto-resume_spec_technical.md#7-temporary-errors)).

## 6. The dispatcher

**Implements F§6, F§7.1, workflow F§8.** New: `dispatcher.py`.

### 6.1 Process

`kankan dispatcher`, supervised by `kankan supervisor --dispatcher` in the session `kankan-<project>`. It holds the flock `dispatcher.lock` for its life (a second dispatcher exits 0 at once) and the lease `refs/agent-dispatcher` (blob with session, host, `boot_id`, PID and start time), replaced with a new session at start; every dispatcher transaction verifies it. `dispatcher.proc.json` records its processes and code identity; `dispatcher.state.json` its cycle counter, the waiting reasons, the instances started in the cycle, label causes and reported cards. A board-binding, board-version or list error stops it with exit 3 and alert A1.

### 6.2 The dispatch cycle

The step `reserve_reports` comments on the cards that wait because of a usage reserve ([usage-reserve T§9](usage-reserve_spec_technical.md#9-the-comment)); it runs after `waiting_prefix` and before `idle`.

[suite warden T§8](suitewarden_spec_technical.md#8-the-comment-and-the-item) adds the step `suite_tickets` after `stale_prefixes`.

[unavailable-agents T§2](unavailable-agents_spec_technical.md#2-the-step) adds the step `agent_reports`; the step order is `settings`, `implementer_labels`, `agent_reports`, `inspector`.

[global-pause T§3](global-pause_spec_technical.md#3-the-dispatcher-step) adds the step `global_commands` after `control_cards`, before implementer-label handling, inspections and dispatch.

[force-start T§4](force-start_spec_technical.md#4-the-step-force_start) adds the step `force_start` after `dependency_reports` and before `waiting_prefix`, `reserve_reports` and `idle`.

[waiting-prefix T§3–§4](waiting-prefix_spec_technical.md#4-the-dispatcher-step-waiting_prefix) adds the step `waiting_prefix` right after `force_start` and before `reserve_reports`, observing qualifying waits and non-qualifying cards in `dispatch` (`waitingprefix.Watch`) and keeping the `🚦 ` prefix in line; `_stale_prefixes` also refreshes the cycle snapshot when it removes prefixes so `Normalizer._strip_outside` sees the updated titles in the same cycle.

Every `wait_poll_seconds` (new cards are seen with `poll_seconds` freshness; held cards with `wait_poll_seconds`), one cycle:
1. read the configuration, settings, live board snapshot, card records, instance refs and instance liveness. Check the registry, board version and workflow lists before recovery or assignment;
2. **recovery first:** each record held by an instance that is `dead` or `free` gets that instance restarted (same name, same worktree; [§6.5](#65-starting-an-instance)), except an instance whose process record says `gave_up` (its supervisor gave up: it stays stopped with its card until `kankan up` or `kankan start` clears `gave_up`); `unavailable` instances are reported, not restarted;
3. convergence of every record ([workflow T§19.2](workflow_spec_technical.md#192-convergence)), stale prefixes, normalization, question routing, analysis completions waiting for dependencies, unheld cards waiting for approval (`approve_A` / `approve_revised_plan`) whose approval item is ticked (advancing the step or completing analysis), control cards, global commands ([global-pause T§3](global-pause_spec_technical.md#3-the-dispatcher-step)), label validity reports, card branch reports ([workflow T§5.4](workflow_spec_technical.md#54-eligibility) rule 8), heading reports, `Resume` GC, setting cards, model checks and the background usage readings ([harness-usage T§4](harness-usage_spec_technical.md#4-cache-and-scheduling)); obsolete-type idle instances are stopped promptly so type changes and lowered maximums free room;
4. **dispatch** per phase, independently, in the order analysis, impl, review, integration: walk the phase list from the top; for each card compute eligibility ([workflow T§5.4](workflow_spec_technical.md#54-eligibility)); for an eligible card choose a type ([§6.3](#63-choosing-a-type)) and assign ([§6.4](#64-assignment)); a card that cannot be taken records its reason and the walk goes on (a card that waits for the usage of a harness has its reading started at once, and the dispatcher's wait then ends when the requested readings have ended, [harness-usage T§5–§6](harness-usage_spec_technical.md#5-the-facts-of-a-cycle)). After the walk, report [overlap waits](overlap-wait_spec_technical.md#2-the-comment) before idle management;
5. **idle management** ([§6.6](#66-idle-instances)), then write `dispatcher.state.json`.

### 6.3 Choosing a type

The types of a harness whose reserve holds are not takers (except in the second pass of `Force start`, below), and are tested before room ([usage-reserve T§5](usage-reserve_spec_technical.md#5-choosing-a-type)).

[suite warden T§7](suitewarden_spec_technical.md#7-the-launcher) adds `InstanceView.short_test_wait` to rule 2.

[false-usage-limits T§2](false-usage-limits_spec_technical.md#2-separate-cardless-recovery-from-held-card-and-retirement-tracking) clears a false cardless stall so the existing cross-phase dispatch check can permit the harness again.

[unavailable-agents T§1](unavailable-agents_spec_technical.md#1-deciding-that-a-card-is-stuck) decides that a card is stuck from rule 1 alone, before availability is considered, because `workflow agent unavailable` also covers matching types that are merely busy or not starting.

[force-start T§2](force-start_spec_technical.md#2-choosing-the-type-of-a-forced-card) adds a second pass for a card whose `Force start` item is ticked. It does not leave out the types whose harness holds a reserve and, outside `Integration`, leaves out two checks: that no instance of the harness is `working` in *P* (part of rule 2) and the room (rule 3). The rest of rule 2 stays in force: usage limits, login, model check, cost and instances that are not starting.

For a card in phase *P* that is not waiting with `awaiting approval`, a phase that no harness serves answers `no agent type enabled` first ([harness-enable T§5](harness-enable_spec_technical.md#5-values-in-force)); otherwise the type rules are, from the types of *P* ([§3.5](#35-effective-values)). Immediately after rule 1, `_takers` removes the types whose harness is in `Context.paused`; when none remains, it returns the pause reason of the harness whose pause ends first, with a pause without an end last ([global-pause T§5](global-pause_spec_technical.md#5-the-consumers)):
1. **allowed:** the card's [agent items](excluded-agents_spec_technical.md#2-reading-the-items) for *P* (read live in the assignment) restrict the set: no ticked `do not use <type or harness> for <p>` may name the type or its harness, every ticked `only use <type> for <p>` must equal the type, every ticked `only use <harness> for <p>` must name its harness; `only use` ticks that no single type satisfies → `workflow agents conflict` (exclusions never conflict); no type left → `workflow agent unavailable`; integration has no items; an implementer label (implementation, task cards) restricts to that type; a conflict between the label and the items is `workflow agents conflict`;
2. **can take:** no instance of the type's harness in *P* is in `working` state, whatever type it runs (so the rule holds across a type change; an instance holding an `assigned` record or just restarted in step 2 counts as working unless its saved state was `waitinguser` or `stalled`; a `gave_up` dead instance does not block `one-working`, though it still counts toward `max`; a `waitinguser` instance resuming after an answer is not a new assignment and is not limited by this rule; a question card in `Implementation` skips this check, [question-slots T§1](question-slots_spec_technical.md#1-the-type-rules)); no instance of its harness is `limited` (a free type is stopped only by a `limited` instance, or a model-check usage-limit episode, of a free type, [harness-usage T§6](harness-usage_spec_technical.md#6-choosing-a-type)); its harness is not logged out ([§8](#8-logged-out-harnesses)); its combination check is `ok`. Of the allowed types, when none can take the card the reason is, in order, `harness logged out`, `not verified`, `type <type> busy` (or `workflow agent unavailable` when the items restrict to busy or unavailable types);
3. **room:** an idle, unblocked instance of the type in *P* exists, or the number of its instances in *P* (all states, holders on an older model of the same harness included, but not an instance asked to exit that holds no card) is below its maximum; otherwise `max reached`;
4. **preference** among the remaining: a free type that no paid one beats as a reviewer takes the card at once; otherwise the card waits with `reading harness usage` while a paid type's harness is stale, paid types whose allowance is used up are left out, and the seven steps of [harness-usage F§4](harness-usage_spec_functional.md#4-which-type-takes-a-card) apply ([harness-usage T§6](harness-usage_spec_technical.md#6-choosing-a-type)): nearly finished week; in review, another maker than the implementer label's, then another harness; free; known allowance; most left; first to reset; then fewest instances in *P* and the order of the types of *P* ([§3.5](#35-effective-values)).
Filtering by room before preferring keeps a capped preferred type from leaving the card waiting while another type could take it.

### 6.4 Assignment

Under the project lock, from a live read of the card and a fresh read of records and instance refs:
1. recheck eligibility and the choice (anything changed → skip the card this cycle);
2. pick the instance: the idle instance of the chosen type in *P* with the lowest number, or a new name ([§4.1](#41-names));
3. one ref transaction: `Verify(refs/agent-dispatcher)`; for an idle instance `Verify` its ref, for a new one `Create` its ref (`session: null`); `Create` or `Update` the card record with `holder`, `holder_type`, `assignment` (16 random hex), `held=assigned`; for an unstarted task card in `Implementation`, assign `claim_order` in the same transaction, clearing it only if `release_unsent` cancels that unactivated first assignment. A failed transaction is `already_claimed` for this cycle;
4. after the lock: for an idle instance, `assignment_hint` in its state; for a new one, start it ([§6.5](#65-starting-an-instance)).
The assignment counts against capacity from step 3. **Activation** is the launcher's: when its state shows a hint, or when a record names it with `held=assigned` (an idle launcher lists the records every `wait_poll_seconds` with `git for-each-ref refs/agent-cards`, so an assignment whose hint was lost to a dispatcher crash is still found), and only while its worktree is clean ([§5.9](#59-unrecognized-screens); a blocked instance gives the assignment back with `release_unsent`), it runs:
1. outside the lock, the cycle's context and the card's dependencies;
2. under the project lock, a live card read checking that the record still names this holder and assignment and that the card is still in its list;
3. the eligibility rules 2 to 10 of [workflow T§5.4](workflow_spec_technical.md#54-eligibility) with its own reservation discounted (rule 8, the card branch, does not count its own worktree as elsewhere), then the [agent items](excluded-agents_spec_technical.md#2-reading-the-items) and implementer-label match against `holder_type`; a failure releases the assignment (`release_unsent`), with nothing on the card: rule 8's conditions are reported by the dispatcher;
4. the card's preparation ([workflow T](workflow_spec_technical.md)): for a card other than a question card, the leftovers of a question checkout discarded; the card branch created or checked out, the integration branch, the review head; for a question card, its checkout ([workflow T§11.2](workflow_spec_technical.md#112-checkout)) and its conversation. A preparation that cannot be done also releases the assignment with `release_unsent`, with nothing on the card;
5. the instance state naming the task, then the transaction `Verify` own instance ref + `Update` record `held=active`, `session`;
6. after the lock, the after-lock steps (the card's card members, none with `add_card_members` off, then the agent type label: the implementer label only when this activation set `implementer_type`, the phase's label for every other activation of a card that is not a question card ([phase labels T§2](phase-labels_spec_technical.md#2-adding-and-replacing-a-label)), then the claim comment, op-id `claim-<assignment>`), and the task start. A Trello failure in an after-lock step never undoes the activation: the task starts, the step stays in the task's `after_lock` list, and the launcher retries it at its card checks and after a restart (a restart with no such list repeats the idempotent members and claim comment, never a label).

[force-start T§5](force-start_spec_technical.md#5-when-an-agent-starts-the-card) adds the after-lock step `force_start`, which deletes the card's `Force start` item.

A record `assigned` to an instance that is not alive is recovered at the next cycle ([§6.2](#62-the-dispatch-cycle)).

### 6.5 Starting an instance

Outside the lock, under the leaf lock `instance-start-<instance>.lock`: if a session with `@kankan_repo` of this clone and the instance's name (or starting name) exists, nothing; otherwise create `<hidden><project>-<instance>-starting-<hex>` in the clone directory running `kankan supervisor --instance <instance>` with the agent environment's `PATH`, set `@kankan_repo`, and record it in `dispatcher.state.json` `started`. The launcher occupies the lease, renames the session, creates the worktree when missing, terminates surviving processes of an `unavailable` predecessor, and starts the agent with the type's model and effort arguments.

### 6.6 Idle instances

At the end of each cycle, per phase and type: idle instances beyond one, and idle instances beyond the type's maximum when it was lowered (held instances finish their cards first), are asked to exit (`stop_requested` in their state; the launcher sends `exit_command`, waits for the agent to end, and exits 0); an idle instance whose type is no longer one of the types of its phase, including one of a disabled harness, is asked to exit; with `idle_exit_minutes` set, an instance idle longer than that is asked to exit. Once its launcher has exited and it holds no record, the dispatcher removes the instance: worktree ([§4.5](#45-worktrees)), state files, process record, and the ref (`Delete` with `Verify` of its lease value). A retirement marker left by a reassignment whose launcher ended is dropped first ([limit-reassign T§4](limit-reassign_spec_technical.md#4-fencing-and-keeping-the-launcher)), so it never keeps a cardless instance forever.

### 6.7 Other duties

Lowering a maximum takes effect through idle management (held instances finish). Instances of the dispatcher's own project only are considered; two projects never share state, sessions or refs.

## 7. Running the agents

**Implements F§7.** Changed from `agents_cmd.py` (now `agents_up.py`) and `stopall.py`.

### 7.1 `kankan up`

`kankan up [<phase>=<type>[:<max>][,<type>[:<max>]…] …] [teamreview=<type>,…]`, for example:

```
kankan up analysis=claude-opus55-high:2 impl=claude-opus55-medium:3,codex-gpt61sol-high:3 \
          review=codex-gpt61sol-high:2 integration=claude-sonnet46-medium:1 \
          teamreview=codex-gpt61sol-high,claude-opus55-max
```

- Phase keys `analysis`, `impl` (or `implementation`), `review`, `integration`; `<max>` defaults to 1 and must be ≥ 1 (a harness enabled only on a card has `DEFAULT_MAX`, [harness-enable T§5](harness-enable_spec_technical.md#5-values-in-force)); `teamreview` takes types without maximum; omitting it keeps saved teammates after the first `up`, while passing it empty clears them.
- **Validation** (`usage_error` or `config_error` with the manual steps): every type valid ([§2.3](#23-types)); at most one type per harness in a phase; the first `up` names all four phases; a type whose harness is not installed or whose command lacks full access refused (`doctor.preflight`, offline checks of the needed harnesses, and an import check of kankan).
- **Saving:** `config.json` `agents = {phases: {<phase>: [{type, max}]}, teamreview: [type], order}`; arguments for some phases replace only those; no arguments reuse the saved configuration (none saved: `usage_error` with an example).
- **Board:** setting cards created or updated with the seeds and switches ([§3.4](#34-seeds)).
- **Dispatcher:** under `dispatcher-start.lock`, start the session `kankan-<project>` (`kankan supervisor --dispatcher`, `@kankan_repo` set) unless the flock `dispatcher.lock` is held; ten parallel `up` start one dispatcher and no duplicate instance (instance creation is the dispatcher's alone).
- **Wait:** `up` waits for the dispatcher's next completed cycle (`cycle` counter in its state), and goes on while its reasons contain `reading harness usage` ([harness-usage T§7](harness-usage_spec_technical.md#7-kankan-up)), then for each instance listed in that cycle's `started` to report its agent ready (`launcher_state` past `starting`) within the adapter's `start_timeout_seconds` (120) plus 30 seconds, and reports those that did not start.
- **Progress:** `up` says a line on stderr before each step and every 15 seconds during its waits. `doctor`'s card construction skips these lines. See [up-progress T§1–§5](up-progress_spec_technical.md#1-output-channel).
- Alerts' rate limit is reset (`alerts.reset`); stale `stop_requested` is cleared in `dispatcher.state.json` and surviving instances, and `gave_up` is cleared in every process record, so given-up instances are restarted. Without a terminal, a failure posts alert A6.

### 7.2 `kankan autostart`

**Implements F§7.2.** `kankan autostart enable` writes `~/.config/systemd/user/kankan-up@<project>.service` from `kankan/systemd/kankan-up@.service` (reused: `ExecStart` = `build.command("up")` in the clone directory, `Environment=PATH=` with the directories of `kankan` and of every loaded harness whose command is found, [harness-enable T§5](harness-enable_spec_technical.md#5-values-in-force)) and enables it; `disable` disables and deletes it. A generated unit missing `kankan` or a harness on its `PATH` is rewritten by `doctor`, keeping its enabled state.

### 7.3 `kankan stop`

[suite warden T§5](suitewarden_spec_technical.md#5-the-runner) ends the full test runs of the stopped instances; a graceful stop waits for them.

**Implements F§7.3.** `kankan stop [--graceful] [--yes]`. Reused: `stopall.py`, adapted. It is exempt from board-version refusal, so version-1 agents can be stopped before `migrate`.
1. **Inventory:** sessions with this clone's `@kankan_repo`, instances with their states, the dispatcher, the autostart unit. Nothing: say so, exit 0.
2. **Another kankan** (`--graceful`): an instance whose process record's code identity differs from the command's → `usage_error` listing each with both versions and package directories, suggesting `kankan stop` without `--graceful`.
3. **Confirmation** `[y/N]` with what is stopped and, without `--graceful`, that work in progress is interrupted and resumed at the next start; `--yes` skips it; without a terminal `--yes` is required (`usage_error`).
4. **Record** `stop.json`: whether autostart was enabled, the time.
5. **Autostart** disabled and removed; a `systemctl` failure reported, result `needs_action`.
6. **Immediate:** for each instance holding a card, a comment "kankan: `kankan stop` stopped <instance>; the work resumes at the next start." (op-id `stop-<task>`); the dispatcher session, every instance session, login and probe sessions killed (`login.kill_sessions`), then surviving processes of each recorded session terminated (`procutil`, with `boot_id` and start-time checks); records are kept (the cards stay held and are resumed by the next `up`); a pending answer journal is completed at the next start.
7. **Graceful:** the dispatcher is stopped first (`stop_requested` in its state, then its session killed once it exited); every instance gets `stop_requested`, re-asserted while the graceful wait runs in case a supervisor restarts a crashed launcher: a working instance finishes its task (a question agent its answer) and exits; waiting and idle instances exit at once keeping their cards; a `limited` one with a task waits for the limit to end, except one with an open recovery record (Codex, Devin or Antigravity), which exits at once ([agy-quota-resume T§2](agy-quota-resume_spec_technical.md#2-state-and-restart), [auto-resume T§5](auto-resume_spec_technical.md#5-usage-limits)); one with an open temporary error exits at once too ([auto-resume T§7](auto-resume_spec_technical.md#7-temporary-errors)). The command prints each instance's state every 5 seconds until all exited; Ctrl-C ends only the waiting (`needs_action`, the requests stay).
8. **Report:** anything still running listed with what to do (`needs_action`); otherwise what was stopped and `kankan start`.

### 7.4 `kankan start`

**Implements F§7.4.** Reads `stop.json`: runs `kankan up` with the saved configuration, `kankan autostart enable` when it was enabled, then deletes `stop.json`. Without a record: `needs_action`, printing the commands that start the agents (`kankan up …` from the saved configuration, preceded by `kankan init <board-url>` in an unbound clone).

### 7.5 `kankan instance recover`

**Implements F§7.5.** `kankan instance recover <instance> [--kill]` takes the instance recovery lock, which also guards new occupation. With `--kill`, it captures the owned tmux session IDs and process identities, verifies the same instance lease again under the project lock and terminates the captured identities outside that lock. The process checks use the boot ID and start times. If processes survive, recovery returns `needs_action`. Otherwise it replaces the instance ref's session with `null` under the project lock (fencing every process of the old session: their agent commands get `not_owner`, a pending `integrate` cannot advance a branch; the old launcher, alive without `--kill`, sees its lease lost at its next step and exits), keeping the record's holder; comments on the held card (op-id `admin-recover-<old ref oid>`). The dispatcher restarts the instance at its next cycle ([§6.2](#62-the-dispatch-cycle)) and its launcher resumes the card. Logged in the audit log.

### 7.6 Stop requests during limits and logouts

**Implements F§7.6.** A `stop_requested` instance that is `limited` with a task waits for the limit's end, then finishes, except one with an open recovery record (Codex, Devin or Antigravity), which exits at once without a pending-limit-stop comment ([agy-quota-resume T§2](agy-quota-resume_spec_technical.md#2-state-and-restart), [auto-resume T§5](auto-resume_spec_technical.md#5-usage-limits)). One with an open temporary error exits at once too ([auto-resume T§7](auto-resume_spec_technical.md#7-temporary-errors)); one that is `logged_out` exits at once keeping its card. A graceful stop with an instance on other code is refused ([§7.3](#73-kankan-stop)).

## 8. Logged-out harnesses

**Implements F§8.** Changed from `login.py`: per harness instead of a project pause.

Harnesses that share a program (`agy` and `agy3p`) share one entry, named after the program ([agy-quota-groups T§6](agy-quota-groups_spec_technical.md#6-the-login)).

- **State** `agent-login.json` (under `agent-login.lock`): `harnesses.<harness> = {since, episode, host, instance, recovered_at, resend_blocked, stored_login_mtime, announced, last_check, last_check_result, expiring}`, `coordinator`, `login_card`, `attempts.<harness>`, `commands_done`.
- **Detection** by the launcher, reusing `launcher.py`'s `without_login_words` suppression for `login_poll_minutes` when `login_check` contradicts a `logged_out` screen, and `login.py`'s `episode` counter for op-ids: a `logged_out` screen (sign-in screen, or a login message in the tail while not working); for a harness with `login_check_confirms` (Claude Code), the launcher runs `login_check` (`claude auth status`, 15-second timeout) and treats the screen as logged out only when the check fails; for Codex, the `logged_out_layout` pattern decides. A logged-out launcher enters `logged_out` (`stalled`), keeps its card and agent, and `mark_out` records the harness.
- **Effects:** the dispatcher skips the harness's types (`harness logged out`); no instance of it starts; inactivity time excludes the period; comments to its instances wait (forwarding paused while `logged_out`). Agent commands are no longer held by a project-wide pause (`login.wait_while_paused` is removed).
- **Coordinator:** the dispatcher when alive, otherwise one launcher elected through `coordinator = {pid, start}` (reused election). It runs the checks every `login_poll_minutes`, keeps the `Login` card (created at the top of `kankan` without card members, description generated from the state: harnesses out and since when, waiting cards, how to log in; archived when no harness is out and no warning is fresh), reads its comments, and runs attempts.
- **Commands on the `Login` card:** comments matching `^\s*(login(?:\s+(\S+))?|code:\s*(\S+)|resume)\s*$` by board admins other than kankan (others get a refusal reply); each used once (`commands_done`). `login <harness>` (or `login` when only one harness is logged out or expiring) starts `login_command` in `<hidden><project>-login-<harness>` (never an agent's session), reads the link (`login_url`, and for Codex the one-time code `login_user_code`) within 30 seconds and comments it; `code: <code>` is typed into a waiting Claude Code attempt (`login_code_prompt`); a new `login` replaces a running attempt; an attempt without outcome after `login_attempt_minutes` is ended with a comment.
- **Recovery:** an attempt that succeeds, a passing `login_check`, or for Codex a changed `login_files` modification time followed by an agent starting without the sign-in screen (probe session `<hidden><project>-probe-<harness>`, `login_probe_seconds`). On recovery each launcher of the harness restarts its agent and sends its task prompt again; comments added meanwhile are forwarded. A new logout within 5 minutes of recovery sets `resend_blocked`: no automatic restart; the card says so and an admin's `resume` retries once.
- **Advance warning:** `login_expiring` seen on a screen creates the card if needed and comments once per harness and day; the card is archived an hour after the warning was last seen unless a harness is out.
- **Status:** `logged out since <time>` on the harness and its instances, `harness logged out` on cards waiting for it, `login attempt running (<harness>, ends <time>)`.

## 9. Harness prompts

**Implements F§9.** Reused: `harness_prompt`, `harness_operation` patterns. A `harness_prompt` screen is recorded in the audit log with its text (once per prompt), and the launcher writes nothing while it shows; `harness_prompt = {seen_at, operation, choices}` is set in the state until the agent's next signal or the end of the task. While it is set, a ready screen held for `harness_ready_seconds` without a signal is turned into a question: on a task card, `Answer needed` (cause `harness_prompt`) and a comment quoting the operation (`harness_operation` capture) and its choices, ending with the cache note; the instance becomes `waitinguser` and the reply is forwarded as usual. On a question card, no label: the instance becomes `waitinguser` with the comment and the reply is the next turn.

## 10. Alerts

**Implements F§10.** Reused: `alerts.py`. `alerts.json` (under `alerts.lock`) holds, per alert key (`sha1` of type, instance and problem text), the latest comment ID, the first time, the count and the last post time, and the last 30 comment IDs. Posting: when the same key's latest comment is less than 24 hours old, a new comment ending its first line with `+N since <first time, UTC>` is posted and the previous one deleted; within `alert_min_interval_minutes` of the last post only the count grows (`0` posts every time); `up`, `start` and `stop` reset the interval. Each comment: `kankan alert: <title>[ (<instance>)]`, the problem as shown in the session or printed, what to do, host and kankan version. Posting has a 15-second deadline, never changes what kankan does, and falls back to the audit log. The `Alerts` card is created (top of `kankan`, with card members whatever `add_card_members` says) when missing and an alert is due, and by `init` and `doctor`; its description is fixed text kept by `doctor`.

| Alert | Posted by | Trigger in code |
|---|---|---|
| A1 Launcher stopped | launcher, dispatcher | exit with `FATAL_EXIT` (configuration error, archived list, invalid adapter, board version) |
| A2 Launcher failed | launcher, dispatcher | an exception other than network errors, before the supervisor restarts it |
| A3 Instance given up | supervisor | 5 failures in 10 minutes; names the instance or the dispatcher |
| A4 Board binding lost | launcher, dispatcher | `registry-id` mismatch; the instance stops after its task |
| A5 Different kankan | agent command | code identity mismatch ([§11](#11-version-mismatch)) |
| A6 Start at boot failed | `kankan up` | a failure without a terminal |
| A7 Agent screen not recognized | launcher | an instance without a card blocked ([§5.9](#59-unrecognized-screens)) |
| A8 Instance worktree dirty | launcher, dispatcher | an instance without a card whose worktree has uncommitted changes, once per episode; the dispatcher's removal of an instance that keeps such a worktree ([§5.9](#59-unrecognized-screens), [§4.5](#45-worktrees)) |
| A10 Usage limit | the process recording model checks | a model check meets a usage limit, once per project limit episode ([Claude model-check amendment](claude-model-checks_spec_technical.md#3-project-feedback)) |

## 11. Version mismatch

**Implements F§11.** Reused: `build.identity`, `codecheck.py`. The launcher eagerly imports the package at start and records its code identity (`version`, package directory, interpreter, `code_id`: a hash of the package files) in its process record when it occupies the instance, and again at start. An agent command compares its own `build.code_id()` with the launcher's: a difference refuses with `config_error` naming both versions and directories and asking the agent to stop and wait, posts A5, and, through `codecheck.report` (the `codes` key inside `label_causes`), sets `Error` (cause `code`) on the held card with one comment per pair of identities and card containing `kankan instance recover <instance> --kill`. The launcher also compares, every minute, its identity with the installed one (`codecheck.installed_identity`, from `build.disk_code_id`) and reports the same way. The new launcher removes the `Error` with cause `code` once its agent started. Launchers never restart themselves on a mismatch. Before this comparison, a command run by another copy of kankan is handed to the launcher's kankan, using the recorded interpreter ([kankan-path technical §2](kankan-path_spec_technical.md#2-handing-the-command-to-the-launchers-kankan)). `kankan doctor` compares the identities recorded by the running launchers and dispatcher with its own ([doctor version T](doctor-version_spec_technical.md)).

## 12. Test strategy

**Implements F§12.** Reused: the fake harness (a scripted program printing adapter-matching screens and running agent commands), fake tmux-free unit tests of the classifier with saved screens, the supervisor tests, and the fake Trello.
- **Unit:** type parsing and compact names, setting card judgement (every invalid form of F§4.2), the 10-second activity age, seeds, effective values across a type change, the choice of type (every rule of [§6.3](#63-choosing-a-type), including a capped preferred reviewer), idle management, session names and the hidden prefix, `keys:` parsing, unrecognized-screen episodes, status channel settle and silence, confirmation windows.
- **Integration:** each acceptance test of F§12 with real tmux and the fake harness; parallel `up` (ops F§10 test 13); dispatcher crash between assignment and instance start; `instance recover` during `integrate` (ops F§10 test 12); two projects with the same instance names (ops F§10 test 15).
- **Live:** Claude Code and Codex on a real board before a release, including a model check of each shipped template and a login attempt.
