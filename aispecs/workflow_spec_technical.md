# Phase workflow — technical specification: board, phases and cards

**Set.** This file is the technical specification of [`workflow_spec_functional.md`](workflow_spec_functional.md): it says how kankan produces the behaviour that file describes, and does not repeat it. Its siblings implement the other functional files: [`workflowagents_spec_technical.md`](workflowagents_spec_technical.md) (processes, instances, dispatch, the agent's terminal), [`workflowskills_spec_technical.md`](workflowskills_spec_technical.md) (the agent interface: commands, task, statuses, skills, team review, attachments) and [`workflowops_spec_technical.md`](workflowops_spec_technical.md) (setup, settings, migration, doctor, reconcile, destroy, board reader, command syntax). Each section names the functional sections it implements (**Implements F§…**); a reference to a sibling is written `agents T§…`, `skills T§…`, `ops T§…`, and in code comments `F§`/`T§` with the file's topic (`workflow F§6.5`, `agents T§4.2`).

**Starting point.** The seat-based implementation (`kankan/*.py`, board version 1) is fully tested; this specification reuses its mechanisms wherever they still fit. Each mechanism is marked **reused** (with its module, possibly renamed), **changed** (the module stays, its rules change as stated) or **new**. Modules of the seat layout that have no place here are listed in [§1.3](#13-modules).

**Language and conventions.** `<gcd>` is the clone's Git common directory (`git rev-parse --git-common-dir`). "Under the project lock" means holding `<gcd>/kankan/project.lock` ([§3.4](#34-locks)). "Live" and "max age" are board-reader freshness levels ([ops T§6](workflowops_spec_technical.md#6-board-reader)). Exit statuses are those of [skills T§7](workflowskills_spec_technical.md#7-statuses). Runtime code uses the Python standard library only (Python ≥ 3.10).

## 1. Architecture

**Implements F§1, F§2.**

### 1.1 Processes

| Process | Started by | Runs | Role |
|---|---|---|---|
| dispatcher | `kankan up`, `kankan start`, autostart | `kankan supervisor --dispatcher` → `kankan dispatcher`, in tmux session `kankan-<project>` | the only process that assigns cards to instances, starts and stops instances, normalizes cards, routes question cards, maintains control cards, sweeps stale prefixes and `Resume` labels ([agents T§6](workflowagents_spec_technical.md#6-the-dispatcher)) |
| supervisor | the dispatcher (for instances), `up` (for the dispatcher) | `kankan supervisor` | restarts its launcher (or dispatcher) when it dies; gives up after 5 failures in 10 minutes (reused: `supervisor.py`) |
| launcher | its supervisor | `kankan launcher --instance <instance>` | drives one instance: activates its assignment, starts the agent, watches its screen, delivers prompts and comments, handles signals, converges its own card ([agents T§5](workflowagents_spec_technical.md#5-the-launcher)) |
| agent | its launcher | the harness command | does the work, talking to kankan only through agent commands ([skills T§5](workflowskills_spec_technical.md#5-agent-commands)) |
| agent command | the agent | `kankan <command> --json` | checks and records one step of the agent's task |
| user command | the user | `kankan <command>` | [ops T§9](workflowops_spec_technical.md#9-command-reference) |

Every kankan process is started through `build.command()` (reused), never `python -m kankan`, so all processes of an installation run the same interpreter and package. Every process reads the board through the board reader and writes through `TrelloClient` ([§2](#2-trello-access)).

### 1.2 Sources of truth

| Fact | Source of truth | Mirrors |
|---|---|---|
| which card a phase list holds, labels, checklists, comments, attachments | Trello | the board cache |
| who holds a card, its stage, branch, integration branch, counters, analysis progress, claim order | the card record `refs/agent-cards/<cardId>` ([§3.2](#32-card-records)) | the title prefix, `kankan claims` |
| which process owns an instance | the instance lease `refs/agent-instances/<instance>` ([agents T§4.2](workflowagents_spec_technical.md#42-instance-leases)) | the instance state file |
| which `integration:` branches kankan created | `refs/agent-integration/<branch>` ([§15.2](#152-ownership)) | `kankan status` |
| the agent configuration, IDs, branches | `<gcd>/kankan/config.json` ([ops T§2.4](workflowops_spec_technical.md#24-project-configuration)) | — |
| settings and workflow defaults | `kankan.tune/config.properties` and `config.local.properties` in the main checkout ([ops T§2.5](workflowops_spec_technical.md#25-settings)) | — |

Git refs hold everything that must change atomically with a branch (a merge, a branch creation) or that a stale process must be fenced out of; files hold everything else.

### 1.3 Modules

`reserve.py` says whether the usage reserve of a harness holds; every reader of a reserve goes through it ([usage-reserve T§4](usage-reserve_spec_technical.md#4-whether-a-reserve-holds)).

| Module | Status | Role in v0.2 |
|---|---|---|
| `boardreader.py`, `errors.py`, `clock.py`, `gitutil.py`, `procutil.py`, `tmux.py`, `build.py`, `codecheck.py`, `faults.py`, `auditlog.py`, `properties.py`, `notify.py`, `alerts.py`, `agentstatus.py`, `statusline.py`, `modelcheck.py` | reused (renames seat → instance where applicable) | as named in the sections below |
| `worktrees.py` | reused | worktree checks and lifecycle, with per-card integration branch and `reflog_subjects` |
| `trello.py`, `config.py`, `project.py`, `messages.py`, `cli.py` | changed | board access extensions, project state, registry helpers, user-visible texts and command parsing |
| `refstore.py`, `cards.py`, `workflow.py`, `integrate.py` | changed | schema-2 refs and records, transitions and convergence, eligibility, per-card integration |
| `agentcmds.py`, `qa.py`, `qa_answer.py` | changed | phase-aware agent commands and question conversations in implementation instances |
| `deps.py` | changed | dependency status; card links filtered by `notify.input_members` |
| `attachments.py` | changed | downloads; kankan's own uploads allowed as task inputs |
| `cardsections.py`, `cardsections_feedback.py` | changed | phase-aware instruction targets and feedback ownership |
| `model_catalog.py` | changed | versioned family/version/variant/display metadata |
| `launcher.py`, `supervisor.py` (also supervises `--dispatcher`), `seatstate.py` → `instancestate.py`, `seats.py` → `instances.py`, `forward.py`, `labels.py`, `login.py`, `boardsettings.py`, `boardconfig.py`, `settings_setup.py`, `adapters.py` | changed | [agents T](workflowagents_spec_technical.md) |
| `agents_cmd.py` → `agents_up.py`, `stopall.py` | changed | `up`, autostart and stop; the seat commands removed |
| `init.py`, `doctor.py`, `diag.py`, `destroy.py`, `skill_install.py` | changed | setup, checks, reconcile and administration, destruction, skill installation |
| `dispatcher.py`, `normalize.py`, `analysis.py`, `overlap.py`, `ibranches.py`, `controlcards.py`, `checklists.py`, `prefix.py`, `tune.py`, `migrate.py`, `teamreview.py`, `forcestart.py` ([force-start T§1](force-start_spec_technical.md#1-overview)), `waitingprefix.py` ([waiting-prefix T§1](waiting-prefix_spec_technical.md#1-overview)) | new | the dispatcher, normalization, analysis steps, overlap, integration branches, control cards, checklist access, title prefixes, `kankan.tune`, migration, team review command lines, waiting card prefix |
| `qapool.py`, `qa_launcher.py`, `seatremove.py`, `listnames.py`, `seeds.py` | removed | replaced by phases, instances, the dispatcher and `up` seeds in `config.json`; `qapool.plain_title` moves to `prefix.py` |

## 2. Trello access

**Implements F§2, F§14.2.** Reused: `trello.py`.

- Trello is reached through its REST API (`https://api.trello.com/1`) with the API key and token of kankan's own account ([ops T§2.2](workflowops_spec_technical.md#22-credentials)). Trello offers no conditional updates: every check-then-write race with the user is handled by re-reading after the write ([§19](#19-hold-and-user-moves)).
- `TrelloClient` follows no redirects, sends credentials only to the API origin, limits itself to 90 requests per 10 seconds per process (`_RateBucket`), retries transient failures (connection errors, 429, 5xx) within the caller's deadline, and redacts the key and token from every message.
- **Idempotent writes.** Every comment kankan writes ends with a blank line and the marker `` `kankan:<op-id>` ``; `add_comment` first looks for a comment with that marker (`find_comment`) and returns it instead of writing twice. Card creations, list creations and label creations look for an existing object of the same name in the same place before creating (`_write_once`). The op-id is derived from what makes the write unique (the transition id stored in the record, the turn and chunk, the alert key), so a retry after an ambiguous failure produces the same op-id.
- **Write effects.** Every write method reports what it changed (`WriteEffect`: card, list, board), and the board reader marks the units that could show it, so no read after kankan's write returns the state before it ([ops T§6](workflowops_spec_technical.md#6-board-reader)).
- The comments kankan delivers or treats as answers are filtered by author (board members other than kankan's account, `notify.input_members`) and by marker (a comment with a kankan marker is never an input).
- Every endpoint and every behaviour of Trello kankan relies on is listed in `aispecs/kanban_requirements.md`; the commit implementing this set revises it. New v0.2 capabilities are unticking checklist items (`PUT /1/cards/{id}/checkItem/{id}` `state=incomplete`), card attachment uploads and deletions (`POST/DELETE /1/cards/{id}/attachments`), list repositioning (`PUT /1/lists/{id}/pos` for `migrate`), label rename (`PUT /1/labels/{id}` for `migrate`), check-item state action reads (`GET /1/cards/{id}/actions?filter=updateCheckItemStateOnCard` for control cards), and list-move action reads (`GET /1/cards/{id}/actions?filter=updateCard:idList` for user-closed cards in `Done`).

## 3. Persistent state

### 3.1 State directory

[suite warden T§4](suitewarden_spec_technical.md#4-private-tickets-logs-and-history) adds the folder `suite/`: the tickets, logs and durations of full test runs.

**Implements F§2 (one project per clone), ops F§2.4.** Changed from the seat layout; every JSON file is written by `config.atomic_write_json` (temporary file, `fsync`, `rename`) and read tolerantly (a missing file is its empty value; a malformed one is reported by `doctor` and `reconcile`, never silently replaced, except caches).

| Path under `<gcd>/kankan/` | Content | Section |
|---|---|---|
| `config.json` | project configuration | [ops T§2.4](workflowops_spec_technical.md#24-project-configuration) |
| `project.lock` | the project lock | [§3.4](#34-locks) |
| `instances/<instance>.state.json`, `.state.lock`, `.lock`, `.proc.json`, `.status.fifo`, `.cache.json`, `.block.lock` | instance state, its lock, the lease flock, process record, status FIFO, cache record, block lock | [agents T§4](workflowagents_spec_technical.md#4-instances) |
| `dispatcher.lock`, `dispatcher.proc.json`, `dispatcher.state.json`, `dispatcher-start.lock` | dispatcher singleton flock, process record, state, start lock | [agents T§6](workflowagents_spec_technical.md#6-the-dispatcher) |
| `board-cache/`, `board-marks.json`, `board-store.lock`, `board-<kind>.fetch.lock` | board reader | [ops T§6](workflowops_spec_technical.md#6-board-reader) |
| `attachments/<shortLink>/<attachment-id>/<file name>`, `attachment-locks/<shortLink>.lock` | downloaded attachments | [skills T§8](workflowskills_spec_technical.md#8-attachments) |
| `conversations/<conversation>/` (`turn.json`, `pending.json`, `lock`) | question conversations | [§11](#11-question-cards) |
| `normalization.json` | cards normalized during their current stay | [§6](#6-normalization) |
| `instance-start-<instance>.lock` | instance-start lock | [agents T§6.5](workflowagents_spec_technical.md#65-starting-an-instance) |
| `settings-construction.lock`, `settings-feedback.lock` | setting-card construction and feedback locks | [agents T§3.4](workflowagents_spec_technical.md#34-seeds) |
| `sequence.json` | the next claim order | [§12.1](#121-claim-order) |
| `affected-files.json` | parsed affected-files lists by plan blob and small paths by integration branch | [§12.2](#122-affected-files) |
| `card-sections.json` | reported invalid agent headings | [§18.4](#184-errors) |
| `board-settings.json` | phase setting card state | [agents T§3](workflowagents_spec_technical.md#3-phase-setting-cards) |
| `agent-login.json`, `agent-login.lock` | logged-out harnesses, login attempts, the `Login` card | [agents T§8](workflowagents_spec_technical.md#8-logged-out-harnesses) |
| `alerts.json`, `alerts.lock` | alert comments and counters | [agents T§10](workflowagents_spec_technical.md#10-alerts) |
| `global-commands.json` | harness pauses mirrored from the `Global Commands` card | [global-pause T§1](global-pause_spec_technical.md#1-state) |
| `control-cards.json` | control card IDs and handled ticks | [§15.6](#156-control-cards) |
| `skills/<skill>/`, `skills.lock` | the project's effective skills and their leaf lock | [skills T§3](workflowskills_spec_technical.md#3-effective-skills) |
| `bin/kankan` | the agents' `kankan` wrapper | [agents T§4.4](workflowagents_spec_technical.md#44-agent-environment) |
| `stop.json` | the last `kankan stop` record | [agents T§7.3](workflowagents_spec_technical.md#73-kankan-stop) |
| `log.jsonl` | audit log, one JSON object per line (`auditlog.py`) | — |

Worktrees live outside the Git directory: `<worktree_root>/<project>/<instance>` for instances, `<worktree_root>/<project>/teamreview-<instance>` for team review snapshots and `<worktree_root>/<project>/blocked-<shortLink>` for blocked merges, `worktree_root` defaulting to `~/coding/.kankan` ([ops T§2.5](workflowops_spec_technical.md#25-settings)).

### 3.2 Card records

**Implements F§3 (holding, started card), F§8, F§9.5, F§9.8.2, F§10.** Changed from `cards.CardMeta`.

A card kankan acts on has a **record**: the ref `refs/agent-cards/<cardId>` points to a JSON blob (`RefStore.write_blob`, keys sorted, a random `nonce` so two equal records never share an oid). The record is created by the first action that needs memory (an assignment, a branch creation, a routing that records an integration branch) and deleted when the card's move to `Done` is confirmed or when the card is confirmed out of the workflow ([§19.2](#192-convergence)). A card in `Blocked` keeps its record. Fields (schema 2):

| Field | Type | Meaning |
|---|---|---|
| `schema` | `2` | a record of another schema is `needs_reconciliation` |
| `card`, `short` | strings | Trello ID and short link |
| `kind` | `task`, `question`, `merge_request` | the card's kind as kankan last routed it |
| `stage` | `analysis`, `impl`, `review`, `integration`, `normalization`, `blocked`, `done` | the list kankan last put or found the card in |
| `holder` | instance name or `null` | the instance holding the card |
| `assignment` | ID or `null` | the dispatcher's assignment ([agents T§6.4](workflowagents_spec_technical.md#64-assignment)); the task ID of the launcher's task derives from it |
| `held` | `assigned`, `active`, or `null` | `assigned`: reserved for `holder`, not yet activated; `active`: the holder's launcher took it |
| `session` | token or `null` | the holder's lease session at activation; agent commands of other sessions get `not_owner` |
| `holder_type` | agent type or `null` | the type the holder runs for this card |
| `branch` | card branch or `null` | `YYkankan-<shortLink>` once created |
| `integration_branch` | branch name | the card's integration branch recorded when the card branch was created ([§15.3](#153-labels)) |
| `label_snapshot` | sorted list | the `integration:` label names seen when the card branch was created |
| `implementer_type` | agent type or `null` | the implementer label kankan set ([§8.1](#81-the-implementer-label)) |
| `claim_order` | integer or `null` | [§12.1](#121-claim-order) |
| `review_cycle`, `review_seq`, `test_failures` | integers | reports in the current cycle, highest `review_<n>` attached, test failures in the current cycle |
| `analysis` | object or `null` | analysis progress, including `approval_requested_at` ([§7.3](#73-analysis-steps)) |
| `plan` | object or `null` | `path`, `revised` (handed over in implementation), `revised_approved`, `approval_requested_at` ([§8.2](#82-revised-plan)) |
| `conversation` | ID or `null` | question conversation ([§11](#11-question-cards)) |
| `handoff` | object or `null` | comment IDs of the latest handoff summary |
| `merge_request` | object or `null` | `source`, `commit`, `target`, `bottom` for merge-request cards ([§14](#14-merge-requests)) |
| `target_list`, `from_list` | list IDs or `null` | a move kankan decided and has not confirmed ([§19.2](#192-convergence)) |
| `pending_comment` | `{op_id, text}` or `null` | the transition's comment, kept until it is posted ([§5.1](#51-stages-and-transitions)) |
| `merge`, `tested` | commit, string | set once integrated ([§10.4](#104-integrate)) |
| `cause` | string or `null` | why kankan last moved the card (`hold`, `user_move`, `blocked`, `tests_failed`, …) |
| `block` | object or `null` | `{comment, merge, phase}`: the block's comment ID, whether a merge was in progress and the phase ([§13](#13-blocks-and-resolve)) |
| `pos` | number or `null` | the position kankan gave the card at its last move, to tell a user's reorder from a stale read |
| `created`, `updated` | ISO times | |

**Kept and cleared.** `branch`, `integration_branch`, `label_snapshot`, `implementer_type` and `review_seq` survive every stage. `claim_order` is cleared at `blocked`, `done` and out of the workflow. `review_cycle` and `test_failures` are reset when the user moves the card out of `Blocked` ([§13.3](#133-leaving-blocked)). `analysis` and `plan` are kept while the card is in `Analysis` or `Normalization` and reset when the user moves it back to `Analysis` from a later list, unticking existing analysis and `Revised plan accepted` items in `User Commands`. `holder`, `assignment`, `held`, `session` and `holder_type` are cleared together at every release.

### 3.3 Ref transactions

**Reused:** `refstore.py`. Every record change is one `git update-ref --stdin` transaction of `verify`/`create`/`update`/`delete` lines; the transaction fails as a whole when any old value differs. The ops are `Verify(ref, oid)`, `Create(ref, oid)`, `Update(ref, new, old)`, `Delete(ref, old)` and (changed) `Integration(branch, new, old)`, which updates `refs/heads/<branch>` for any integration branch, the default one or an `integration:` branch kankan owns. Ref names are checked: `refs/agent-cards/` takes a 24-hex card ID, `refs/agent-instances/` an instance name ([agents T§4.1](workflowagents_spec_technical.md#41-names)), `refs/agent-integration/` a valid branch name, `refs/agent-dispatcher` alone. A transaction that fails is diagnosed by re-reading the refs it named: a changed lease is `not_owner`, a changed record `ineligible` (or `already_claimed` during an assignment), a moved branch `main_moved`.

**Recognizing one's own change.** A command repeated after an ambiguous failure (the transaction may or may not have run) re-reads the record and compares it with what it would write, ignoring `nonce`, `updated` and the transition id inside `pending_comment` (each run generates its own); equal means done, and the command then completes the comment with the op-id stored in the record, so the first run's comment is never posted twice (ops F§10 test 12). Every transaction that changes a record of a held card verifies the holder's instance ref in the same transaction, so a change by a process whose lease was rotated cannot apply.

### 3.4 Locks

**Reused:** `config.file_lock` (an `flock` with a deadline, reentrant within one process, lock files never deleted), matching `settings_setup.py`, `boardsettings.py`, `qa.py` and `integrate.py`. Order, outer to inner; a process never takes an outer lock while holding an inner one:
1. outer operation locks, not nested with each other except `settings-construction.lock` → `settings-feedback.lock` and `destroy` taking multiple team review locks in instance-name order: `settings-construction.lock`, `settings-feedback.lock`, `conversations/<id>/lock`, `instances/<instance>.block.lock`, `instance-recovery-<instance>.lock`, `teamreview-<instance>.lock`. `destroy` locks its inventoried snapshots and existing team review locks of known instances, then checks for new locks under the project lock;
2. the project lock `project.lock` (all record transactions, all transitions, assignments, `integrate`, `init`, `migrate`, `reconcile --fix`, `reset`, `instance recover`, `destroy`);
3. an instance's state lock `instances/<instance>.state.lock` (every read-modify-write of its state file);
4. leaf locks: `board-store.lock`, `board-<kind>.fetch.lock`, `agent-login.lock`, `alerts.lock`, `attachment-locks/<shortLink>.lock`, `skills.lock`.

`dispatcher-start.lock` and `instance-start-<instance>.lock` are taken outside `project.lock` and never nest with it. The project lock is held only for short critical sections: a live card read, the ref transaction, the Trello move and its comment. Anything long (model checks, test runs, downloads, creating and copying a team review snapshot, waiting for an agent) happens outside it and is revalidated inside it afterwards. The dispatcher's automatic repair and instance removal try the team review lock once and defer a busy instance to a later cycle. Explicit `reconcile --fix` and `destroy` may wait for the lock up to its deadline.

## 4. The board

### 4.1 Lists and their order

**Implements F§4.1.** Reused: list IDs in `config.json`, `trello.pos_after`.

**Names.** `kankan/listnames.py` names the lists kankan creates `title(key, prefix)`: the `list_prefix` setting ([ops T§2.5](workflowops_spec_technical.md#25-settings)) stripped, one space and `LIST_NAMES[key]`, or `LIST_NAMES[key]` alone when the prefix is empty. `LIST_NAMES` stays the bare name used in messages and comments. `renames(cfg, snap, old, new)` gives `(list ID, new name)` for each open list of `config.json` `lists`, in the default order: with a non-empty old prefix, a name `<old> <rest>` becomes `<new> <rest>` (`<rest>` alone when the new prefix is empty); with an empty old prefix, every name gets the new prefix, except one already starting with `<new> `; nothing when the stripped prefixes are equal. Only `init` renames ([ops T§2.1](workflowops_spec_technical.md#21-kankan-init) step 3) and `migrate` ([ops T§3](workflowops_spec_technical.md#3-board-version-and-kankan-migrate)); `doctor` creates with the prefix in force and renames nothing. A new prefix that starts with the old one and a space (`kk:` → `kk: x`) can be applied twice when a failed run is retried: accepted.

kankan recognizes lists by ID only (`config.json` `lists`: `normalization` when used, `analysis`, `blocked`, `kankan`, `impl`, `review`, `integration`, `done`). Every board read checks that each workflow list exists and is open (`check_lists`): an archived or deleted workflow list makes the dispatcher and launchers stop with `config_error` and alert A1 ([agents T§10](workflowagents_spec_technical.md#10-alerts)), except `kankan` (warning only: the last valid settings stay in force from `board-settings.json`) and `normalization` (normalization pauses, [§6](#6-normalization)).

**Placing a created list.** kankan creates a list with Trello's numeric `pos`: for the list at index *i* of the default order (`Normalization`, `Analysis`, `Blocked`, `kankan`, `Implementation`, `Review`, `Integration`, `Done`), it looks for the nearest preceding list of the default order that exists and is open, and places the new list right after it (`pos` halfway between that list and the next open list of the board, or that list's `pos` + 65536 when it is last); when none precedes it, right before the nearest following one (halfway between it and the previous open list, or half its `pos` when it is first). Existing lists are never moved.

### 4.2 Labels

**Implements F§4.2.** Changed: `labels.py` (one-at-a-time changes, label causes): `label_answer_needed` replaces `label_question`.

- kankan's own labels (`HOLD`, `question`, `Answer needed`, `Error`) are recognized by the IDs in `config.json`; agent type labels, `Resume` labels and `Review overflow` by exact name; `integration:` labels by name ([§15.3](#153-labels)). An implementer label is recognized by its name `impl: <type>` or, for a card labelled by an earlier version, by the bare type name (`labels.implementer_label_type`).
- kankan adds and removes one label per request (`add_label`, `remove_label`) and never writes a card's label list, so a `HOLD` the user just set is never lost.
- **Causes.** Every `Answer needed` or `Error` kankan sets is recorded with its cause and card in the setter's state (`label_causes`: instance state for instances, `dispatcher.state.json` for the dispatcher). A user's answer removes the label only when a recorded cause of the same card for that label is the one being answered (`labels.clear_label`); an `Error` the user set has no cause and is never removed by kankan.
- **Implementer labels** are named `impl: <type>` (`labels.IMPL_LABEL_PREFIX`, `labels.implementer_label_name`), created on demand with the harness's colour (adapter `label_color`: `orange` for `claude`, `green` for `codex`, `sky` otherwise) and deleted only by `kankan doctor`, when no unarchived card of an unarchived list carries them ([obsolete labels T§2](obsolete-labels_spec_technical.md#2-finding-the-obsolete-labels)), and by `kankan destroy` ([phase labels T§5](phase-labels_spec_technical.md#5-kankan-destroy)).
- **Phase labels** `analysis: <type>`, `review: <type>` and `integ: <type>` are named and coloured like implementer labels, recognized with them by `labels.is_agent_label`, and never read back ([phase labels T§1–§2](phase-labels_spec_technical.md#1-names-and-recognition)). They are deleted under the same rules.
- **`Review overflow`** (`labels.REVIEW_OVERFLOW`) is found on the board by exact name, whatever its colour, or created `red` on demand (`labels.add_review_overflow`); it is not one of the labels of `config.json`, so `init`, `doctor` and `migrate` do not handle it. [review-loops T§1](review-loops_spec_technical.md#1-review-transition) says when it is added.
- **`Resume` labels.** Named `Resume YYYY-MM-DD hh:mm` (local time); created when needed and found by exact name. The dispatcher deletes, every 10 minutes, `Resume` labels carried by no card or whose time is more than an hour past (`labels.gc_resume_labels`), unless a card outside kankan's lists carries it. `kankan doctor` also deletes those on no unarchived card of an unarchived list ([obsolete labels T§3](obsolete-labels_spec_technical.md#3-the-doctor-check)).
- **Closing.** When a card reaches `Done`, the transition removes only `Answer needed`, `Error` and `Resume` labels from it (`labels.clear_kankan_labels`); `HOLD`, `question`, `integration:` labels, the agent type labels and `Review overflow` stay.

### 4.3 Checklists

[suite warden T§8](suitewarden_spec_technical.md#8-the-comment-and-the-item) adds the item `Stop test suite` of `User Commands`.

[force-start T§3](force-start_spec_technical.md#3-when-the-item-is-offered) and [T§4](force-start_spec_technical.md#4-the-step-force_start) add and delete the item `Force start` of `User Commands`.

**Implements F§4.3.** New: `checklists.py`.

- A card's checklists are read with the card (board reads include `checklists=all`). A checklist is recognized by exact name (`Workflow`, `User Commands`, `kankan`); when a card has two checklists of the same name, their items are merged in board order. An item is recognized by its exact name after trimming spaces; matching is case-sensitive, since the names are kankan's own.
- **Writing.** kankan adds a checklist (`POST /1/cards/{id}/checklists`) only when none of that name exists, and adds items (`POST /1/checklists/{id}/checkItems`, `checked=true|false`) only when no item of that name exists in it; ticks and unticks with `PUT /1/cards/{id}/checkItem/{itemId}` (`state=complete|incomplete`). Each write is idempotent by name; a retry re-reads the card first.
- **The agent items** ([excluded-agents T§1–§2](excluded-agents_spec_technical.md#1-offering-the-items)). `do not use <harness> for <phase>` excludes a harness or type; `only use <type or harness> for <phase>`, on cards normalized by an earlier version, requires it; `<phase>` is `analysis`, `implementation` or `review`. Normalization offers `do not use` items for the project adapter inventory in each phase ([disabled-harness-normalization T§1](disabled-harness-normalization_spec_technical.md#1-inventory-and-item-names)). `workflow.agent_items` reads both wordings, and names of types are read too ([excluded-agents T§2](excluded-agents_spec_technical.md#2-reading-the-items)).

**Reading an option.** `checklists.option(card, item, defaults)`: the tick of the item when the card's `Workflow` checklist has it, otherwise the workflow default `workflow.<item>` read from the settings at that moment ([ops T§2.5](workflowops_spec_technical.md#25-settings); spaces of the item as `-`; absent, invalid or absent file: `no`). Workflow defaults exist only for the fixed-name items: [agent items](excluded-agents_spec_functional.md#3-what-a-tick-means) have no default.

**When an option is read.**

| Option | Read by | When |
|---|---|---|
| `skip analysis phase` | dispatcher | when routing a normalized card out of `Normalization` |
| `skip review phase` | the agent command `done` (implementation) | at `done`, from a live card read under the project lock |
| `skip functional specification`, `skip technical specification`, `skip implementation plan` | analysis steps ([§7.3](#73-analysis-steps)) | when the step would start; the choice is then stored in `analysis.selected` |
| `automatically approve …` (analysis) | analysis steps | when the file is handed over; stored in `analysis.auto` |
| `automatically approve implementation plan in implementation` | `done --plan` in implementation | at the hand-over |
| `skip teamreview in …` | `kankan task`, `kankan teamreview` | at each call |
| `skip focused tests`, `skip full test suite and kankan verify` | `kankan task`, `verify`, `integrate` | at each call ([§10.2](#102-verification-policy)) |
| `do not use …`, `only use …` | dispatcher | at each assignment ([agents T§6.3](workflowagents_spec_technical.md#63-choosing-a-type)) |

A choice stored in the record is never re-read for that step, so a later edit does not undo a completed step.

### 4.4 The `kankan` list

**Implements F§4.4.** Reused: the reserved-name rules of `boardsettings.py`, extended.

The cards of the `kankan` list are classified at every settings read: `Alerts`, `Global Commands`, `Instructions`, `Login` (reserved, recognized by name), setting cards (by title, [agents T§3](workflowagents_spec_technical.md#3-phase-setting-cards)), control cards (`Integration <branch>` for a branch with an ownership ref, [§15.6](#156-control-cards)), and anything else, which gets `Error` with "unknown setting `<name>`" (comment op-id `unknown-<cardId>-<sha1(name)[:8]>`). Two open cards with the same reserved name or setting title get `Error` on both (op-id `duplicate-<cardId>-<name hash>`). kankan creates `Alerts`, `Instructions` and `Login` with `pos=top`, `Global Commands` immediately below `Alerts` or at the top without it ([global-pause T§4](global-pause_spec_technical.md#4-the-card)), and setting and control cards with `pos=bottom`; it never moves a card of the list afterwards, except a control card that it moves between `kankan` and `Done` ([§15.6](#156-control-cards)). A card the user moved out of the `kankan` list is not followed, except control cards, which the dispatcher finds by the ID it recorded.

### 4.5 Registry block

**Implements F§4.5.** Reused: `config.registry_block` (with `config.write_registry_block`, `config.remove_registry_block`, `config.check_registry`). The board description holds:

```
--- kankan-registry ---
registry-id: <32 hex>
host: <host name>
clone: <absolute clone path>
board-version: 2
--- end kankan-registry ---
```

Every board snapshot includes the description. `check_registry` compares the `registry-id` with `config.json` and the board version with 2 ([ops T§3](workflowops_spec_technical.md#3-board-version-and-kankan-migrate)). Lines are found by key; the rest of the description is preserved byte for byte when the block is rewritten. The dispatcher checks a live snapshot each cycle. The launcher checks one periodically while idle or holding a card, accepts no new work after a mismatch and lets a running agent turn finish before a binding-loss exit.

### 4.6 Title prefixes

[suite warden T§7](suitewarden_spec_technical.md#7-the-launcher) adds the prefix `🧪 ` (waitingtests).

[waiting-prefix T§2–§5](waiting-prefix_spec_technical.md#2-prefix-helpers-and-classification) adds the non-instance prefix `🚦 ` (`waiting`), maintained by `waitingprefix.py` in the dispatcher step `waiting_prefix`.

**Implements F§4.6, F§14.4, agents F§5.5.** New: `prefix.py` (absorbing `qapool.plain_title`).

- **Prefixes.** `👷 ` (working), `😴 ` (stalled), `🟢 ` (waitinguser, cache warm), `⚪ ` (waitinguser, cache cold), `✅ ` (normalized, in `Normalization`), `🚦 ` (waiting for a turn in a phase list). Each is the emoji followed by one ASCII space. `plain_title(name)` removes, repeatedly, any of these prefixes at the start of the name (with or without the space, an emoji variation selector tolerated), so tasks, commit messages, comments and status never show them.
- **Writing.** The holder's launcher computes the wanted prefix from its state and its card's cache expiry ([agents T§5.7](workflowagents_spec_technical.md#57-prompt-cache)) and, when it differs from the last prefix it wrote for that card (`prefix_written` in its state), sets the title to `wanted + plain_title(current name)` from a live read (`set_card_name`). When the wanted prefix is none and the current name has no kankan prefix, it leaves the title alone. The last written prefix is recorded after the write, so a user's removal is not undone until the wanted prefix next changes.
- **Stale prefixes.** The dispatcher, at every poll, removes an instance prefix from a card in a phase list that no live instance holds (record without holder, or holder dead per `liveness`), from a live re-read. It never touches `✅ ` on a card in `Normalization`. Recovery and `reconcile --fix` apply the same rule. The rule also covers `Blocked` and `Done`, where this step removes only the instance prefixes and leaves `✅ ` to the normalization step ([§6](#6-normalization)), and a launcher that finds its card's record gone or without a holder removes the prefix itself ([done-prefix T§2–§3](done-prefix_spec_technical.md#2-a-lost-task)). With `🚦 ` added, phase lists use `has_phase_stale_prefix` / `without_phase_stale_prefixes` (preserving `🚦 ` while stripping leftover instance prefixes and `✅ `), while `Blocked` and `Done` use `has_non_normalized_prefix` / `without_non_normalized_prefixes` (stripping instance prefixes and `🚦 ` while keeping `✅ ` for normalization) ([waiting-prefix T§5](waiting-prefix_spec_technical.md#5-stale-prefixes-release-reconcile-init-and-title-display)).
- **Race.** A title edit by the user between kankan's read and write can be overwritten; it is not retried or detected (accepted, F§4.6).

## 5. Phases and routing

### 5.1 Stages and transitions

**Implements F§5, F§9.5, F§13.1.** Changed from `cards.transition`.

A **transition** changes a card's record and moves it on Trello, in this order (reused: `cards.transition`):
1. under the project lock, a live read of the card; the expected list and the absence of a user change since the decision are checked (`_where_expected`): a card that is no longer where the transition expects it is a user move ([§19](#19-hold-and-user-moves)), and the transition answers `ineligible`;
2. when the transition hands the card branch to another instance (every release), the actor's worktree is detached first (`git checkout --detach`; its work is committed, which the command checked);
3. the ref transaction: `Update` of the record to its new value with `target_list`, `from_list` and `pending_comment` (`{op_id: "<kind>-<transition id>", text}`, the transition id being 16 random hex characters generated before the record's blob is written, since an op-id derived from the new record's oid would be part of the content that oid hashes) set, plus `Verify` of the acting holder's instance ref (or the dispatcher's lease for dispatcher transitions), plus any branch op;
4. the Trello move (`move_card`, `pos` `top` or `bottom` as the table says) and label changes;
5. the comment, posted idempotently with its op-id;
6. `confirm_move`: a second record update clearing `target_list`, `from_list` and `pending_comment`, and recording `pos`.

A crash after step 3 leaves a pending move and comment that convergence completes in the same order ([§19.2](#192-convergence)); a move that fails 3 times in a row (`CONVERGENCE_FAILURE_LIMIT`, reused) gets `Error` and no task is given on the card.

| From | To | By | Position | Record |
|---|---|---|---|---|
| `Normalization` (normalized, `HOLD` removed) | `Analysis` / `Implementation` | dispatcher | bottom; merge request top or bottom as requested | `stage` |
| `Analysis` (question label, unheld) | `Implementation` | dispatcher | bottom | `kind=question`, adds `Question done` |
| `Analysis` (analysis complete, dependencies satisfied) | `Implementation` | `done` / dispatcher | bottom | `stage=impl`, holder released |
| `Analysis` (`kankan question`) | `Implementation` | agent command | bottom | `kind=question` |
| `Implementation` (`done`) | `Review` / `Integration` | agent command | bottom | holder released |
| `Implementation` (`handoff`) | `Normalization` (top) / `Analysis` (bottom) | agent command | as said | `kind=task`, conversation ended |
| `Implementation` (`Question done` ticked) | `Done` | launcher of the holder, or dispatcher when unheld | top | record deleted after confirmation |
| `Review` (`done`) | `Integration` | agent command | bottom | |
| `Review` (`changes`) | `Implementation` / `Integration` (third report) | agent command | top / bottom | `review_cycle+1`, `review_seq+1` |
| `Integration` (`done` after `integrate`) | `Done` | agent command | top | `merge`, `tested`; deleted after confirmation |
| `Integration` (failed `verify`, `tests-failed`) | `Implementation` / `Blocked` (third) | agent command | top / bottom | `test_failures+1` |
| any phase (`block`) | `Blocked` | agent command | bottom | `stage=blocked`, `block` |
| any (`HOLD` after integration) | `Done` | convergence | top | revert comment |

Every move into a phase list releases the holder, except the conversion of a question card into a no-code task, which keeps it ([§11.6](#116-handoff-and-conversion)).

### 5.2 Comments as context

**Implements F§5 (comments as context).** Every task reads the live card thread (`board.thread(card, LIVE)`) and returns comments by board members and kankan, with roles ([skills T§6](workflowskills_spec_technical.md#6-the-task)). Comments are delivered as prompts only to a `waitinguser` holder ([§20.3](#203-forwarding-comments)).

### 5.3 Card positions

Within a phase list the dispatcher ranks cards by Trello `pos` (ascending: top first). Cards returning to `Implementation` from review or integration are moved with `pos=top`; everything else entering a list goes to `bottom` unless the table says otherwise.

### 5.4 Eligibility

**Implements F§5 (order), F§8, F§9.2, F§9.3, F§9.8.1, F§11.4, F§12.** Changed from `workflow.choose`.

`eligibility(card, record, phase, snapshot)` returns `eligible` or the first waiting reason, checked in this order (the reason names are those of `kankan status`):
1. not in a phase list, or `held` set (the card is held, not queued; the activation of an assignment checks the remaining rules with its own reservation discounted, [agents T§6.4](workflowagents_spec_technical.md#64-assignment));
2. `hold`: the card carries `HOLD`;
3. `no_description`: `desc.strip()` empty, except a card whose record has a `handoff`, and a question card whose conversation started;
4. `invalid_headings`: task cards only, `cardsections.parse(desc, types)` invalid ([§18.4](#184-errors));
5. `integration_label`: the `integration:` labels are invalid for the card ([§15.3](#153-labels));
6. `dependency`: in `Implementation` only, a task card with an unsatisfied dependency (`deps.dep_status`, changed to filter card links by `notify.input_members`); deleted, unreadable, other-board, archived-outside-`Done` and cyclic dependencies are dependency problems and make the card ineligible; in `Analysis` the dependency is checked at analysis completion instead ([§7.5](#75-completion-and-dependencies));
7. `merge not completed`: the card's branch is checked out in a `blocked-<shortLink>` worktree with a merge in progress or uncommitted files ([§13.3](#133-leaving-blocked));
8. `branches`, `branch_missing`, `branch_elsewhere`: the card branch cannot be checked out by an activation. Either a card without a recorded branch has more than one `??kankan-<shortLink>` branch, or the recorded branch no longer exists, or the branch (recorded, or the single `??kankan-<shortLink>` one) is checked out in another worktree with uncommitted files or a merge in progress. A clean worktree holding it is freed by the activation ([§17](#17-branches-and-worktrees)); the activating instance's own worktree does not count; a `blocked-<shortLink>` worktree is rule 7's. Question cards and merge requests without a branch have none. The dispatcher reports the condition once per distinct condition, following the `integration_label` report ([§15.3](#153-labels)): `Error` with that cause (only the comment when the card already has `Error`) and the comment, op-id `branch-<cardId>-<cause>-<sha1(detail)[:8]>`, recorded in `dispatcher.state.json` `branch_reported`. Once the condition is gone (or the card is held or left the phase lists), it removes the `Error` it set. The activation applies the same rule ([agents T§6.4](workflowagents_spec_technical.md#64-assignment));
9. `overlaps <shortLink>`: in `Implementation`, a task card overlapping an earlier started card that is not on `HOLD` ([§12.3](#123-dispatch-rule));
10. `awaiting approval`: an unheld card in `Analysis` at `approve_A` or in `Implementation` at `approve_revised_plan`, with approval unticked and no newer board-member comment since `approval_requested_at` ([§7.3](#73-analysis-steps), [§8.2](#82-revised-plan));
11. the type rules, evaluated by the dispatcher with capacity ([agents T§6.3](workflowagents_spec_technical.md#63-choosing-a-type)): `workflow agents conflict`, `workflow agent unavailable`, `type <type> busy`, `max reached`, `not verified`, `harness logged out`.

Cards are considered from the top of each phase list; a card with a reason is skipped and the next considered ([agents T§6.2](workflowagents_spec_technical.md#62-the-dispatch-cycle)). The reasons of the last cycle are written to `dispatcher.state.json` for `kankan status`.

## 6. Normalization

**Implements F§5.1, F§13.** New: `normalize.py`, run by the dispatcher at every poll when `config.json` `normalization` is true and the `Normalization` list is open.

**Normalized.** A card in `Normalization` is normalized when its name starts with `✅ ` and its `normalization.json` entry has `commented` true ([renormalize T§1](renormalize_spec_technical.md#1-when-a-card-is-normalized)): the entry tells the current stay from an earlier one, whose prefix the card may still carry. The `HOLD` label and offered item list matter only until then. Once the card is normalized, later changes to the offered `do not use` items or manual checklist edits never re-add `HOLD`.

**Each poll.** For every open card of the `Normalization` list, from a max-age snapshot (`poll_seconds`):
1. **Held by an instance:** the user moved it there; convergence handles the release ([§19](#19-hold-and-user-moves)); skip until released.
2. **Normalized and `HOLD` present:** nothing.
3. **Normalized, `HOLD` absent:** the user removed `HOLD`: route it (below), without requiring the current item list to be complete.
4. **Not normalized** (new in the list, also with the `✅ ` of an earlier stay; interrupted; or the user removed the prefix by hand): under the project lock, re-read the card live and, in order: add `HOLD` if missing; add the `Workflow` checklist if missing; add the missing items, each with the tick `checklists.option` answers (the item under its former name, otherwise `workflow.<item>`; [renormalize T§3](renormalize_spec_technical.md#3-the-ticks-of-the-added-boxes)), except `skip analysis phase` and `skip review phase` ticked on a merge-request card (record `kind=merge_request`, or the merge-request description marker, [§14](#14-merge-requests)); give the card its card members when the setting says so ([§20.1](#201-members-and-mentions)); prefix the title with `✅ `; comment the normalization message unless the entry has `commented` true, and then set it. Each step leaves alone what is already there, so after an interruption the next poll repeats them all.

**A `HOLD` removed before normalization** is seen in step 4 because the card is not normalized yet: `HOLD` is simply added again.

**Stays.** `normalization.json` maps card IDs to `{"stay": <identifier>, "commented": true}`. A card seen in `Normalization` without an entry gets one with a random identifier, saved before the first board write ([renormalize T§2](renormalize_spec_technical.md#2-the-identifier-of-a-stay)); the comment op-id is `normalized-<cardId>-<stay>`. An entry is removed when kankan routes the card or sees it out of `Normalization`; a later return is a new stay. The prefix removed by hand makes step 4 run again; the entry suppresses a second comment.

**Routing on `HOLD` removal.** Under the project lock, from a live read confirming `HOLD` absent and the card still in `Normalization`: remove the `✅ ` prefix; choose the destination: a merge-request card goes to `Implementation` top (or bottom when `merge_request.bottom`); else with `skip analysis phase` ticked to `Implementation` bottom, adding `Question done` unticked to `User Commands` on a `question` card; else `Analysis` bottom. The move is a dispatcher transition ([§5.1](#51-stages-and-transitions)); the record is created only when the card already had one or is a merge request. Merge-request records created in `Normalization` carry `stage=normalization`.

**A card moved out of `Normalization` by the user** keeps its title prefix until the dispatcher sees it in another list; it then removes `✅ ` (live read; only when the name still starts with it).

**Records in `Normalization`.** A card with a record entering `Normalization` keeps the record (`stage=normalization`); `claim_order`, branch and counters are kept. Leaving it unblocks a card whose record was `blocked` exactly as a move to a phase list does ([§13.3](#133-leaving-blocked)).

## 7. Analysis

### 7.1 Classification and question routing

**Implements F§6.1, F§7.** The dispatcher moves an unheld `question`-labelled card from `Analysis` to `Implementation` bottom, adding `Question done` unticked first (idempotent by name), with no record unless one exists. An unheld `question`-labelled card found in `Implementation` without `Question done` (created or moved there by the user) gets the item from the dispatcher before it is considered for assignment; it is then a question card ([§11](#11-question-cards)). An analyst classifies a card by `kankan question` ([skills T§5](workflowskills_spec_technical.md#5-agent-commands)): under the project lock, the command adds the `question` label, adds `Question done`, sets `kind=question`, deletes the card branch when kankan created it during this analysis and it has no commit beyond its integration branch (`worktrees.commits_ahead == 0`), and moves the card to `Implementation` bottom.

**`question` added while held.** The analyst's launcher sees the label at its next poll (`wait_poll_seconds`) or at the agent's next command (which answers `ineligible`); the launcher then sends the suspension request ([agents T§5.6](workflowagents_spec_technical.md#56-suspension)), and when the agent yields (or at once when the agent is waiting for the user) the dispatcher routes the existing record: it deletes the card branch when kankan created it during this analysis and it has 0 commits ahead, updates the record (`kind=question`, `stage=impl`, `analysis` cleared), adds `Question done`, and moves the card to `Implementation` bottom.

### 7.2 Card branch in analysis

**Implements F§10 (creation).** The analyst's activation creates or reuses the card branch ([§17](#17-branches-and-worktrees)) and checks it out in the analyst's worktree; the record stores `branch`, `integration_branch` and `label_snapshot`.

### 7.3 Analysis steps

**Implements F§6.2, F§6.3, F§9.3.** New: `analysis.py`.

The record's `analysis` object:

| Field | Meaning |
|---|---|
| `selected` | `{functional, technical, plan}`: booleans read from the skip options when each step first starts |
| `auto` | `{functional, technical, plan}`: automatic approval read when each file is handed over |
| `files` | per artifact: `path`, `commit` (the card branch commit handed over), `blob` (the file's blob oid in it, for comparisons and caches), `attachment` (Trello attachment ID), `name` |
| `approved` | per artifact: approved (by tick or automatically) |
| `step` | `classify`, `functional`, `approve_functional`, `technical`, `approve_technical`, `plan`, `approve_plan`, `complete` |

**Step machine.** The initial step is `classify`. The analyst classifies the card as a task implicitly, by its first hand-over or a bare `done`; the task reports `classify` until then, with the artifacts the card selects at that moment (read, not stored), so the agent knows which hand-over comes first; each artifact's selection is stored when its step starts. After `classify`, the step is the first selected artifact in the order functional, technical, plan, then `complete`. Handing over artifact *A* (`done --spec|--technical|--plan`):
1. checks the step: at `classify`, *A* must be the first selected artifact, reading and storing `analysis.selected` up to it; otherwise *A* must be the current step or its approval step (a resubmission). `--technical` with `--plan` together is accepted at `classify` when `functional` is skipped and the technical file needs no approval, and at `technical` when the technical file needs no approval of its own (`auto.technical` or approval ticked), and is handled as two hand-overs;
2. checks the file: it exists in the worktree at `path`, is tracked and committed (`git ls-files --error-unmatch`, clean in `git status --porcelain -- <path>`), and the branch HEAD is the card branch;
3. uploads it ([§7.4](#74-attachments-of-analysis-files)), records `files.A`;
4. reads `auto.A` (once per artifact; a resubmission keeps it);
5. when approval is needed: adds the approval item unticked to `User Commands` (if absent), reads it from a live card read: already ticked → approved, otherwise comments the approval request (ending with the cache note, [§20.4](#204-the-cache-note)), records `approval_requested_at` from the comment's date (the request op-id derives from the file's commit and blob oid, so a resubmission posts a fresh request), sets `step=approve_A` and signals `waiting` (the instance becomes `waitinguser`, [agents T§5.3](workflowagents_spec_technical.md#53-signals-and-states));
6. when approved (automatically or pre-ticked): the step advances to the next selected artifact; when no selected artifact remains, analysis completes directly ([§7.5](#75-completion-and-dependencies)), signalling `done` or releasing the launcher rather than waking the agent for an extra turn.

**Approval ticks.** While the step is `approve_A`, the launcher's forwarding poll ([§20.3](#203-forwarding-comments)) reads the approval item: ticked → `approved.A`, the step advances after a live check of the card's list and `HOLD`, reading the next artifact's skip option, and the launcher sends the agent "kankan: `<item>` ticked; go on with your task." as its next prompt; when no selected artifact remains it completes analysis directly instead. For an unheld card at `approve_A` (after `HOLD` or `reset`), the dispatcher checks the approval item and board-member comments newer than `approval_requested_at`: ticked → advance the step, completing analysis directly when last; newer comment → the card becomes eligible for an analyst to revise and resubmit; neither → it waits with `awaiting approval`. Comments are forwarded as usual: the agent revises the file and hands it over again (same option, same path), which replaces the attachment and keeps the step at `approve_A`. Unticking after the step advanced is ignored (the step is never re-read). Moving a card back to `Analysis` from a later list resets `analysis` and `plan` and unticks existing analysis and `Revised plan accepted` items in `User Commands`.

**Bare `done`.** At step `classify` or `complete` with no selected artifact left: completes analysis ([§7.5](#75-completion-and-dependencies)). Any other out-of-order form answers `needs_action` naming the current step; progress is unchanged.

**File names.** The agent chooses `<topic>`; `done` checks that the path is under `spec_dir` (functional and technical) or `plan_dir` (plan) and ends with `_spec_functional.md`, `_spec_technical.md` or `_plan.md` respectively (`needs_action` otherwise).

The hand-over that ends the analysis runs the phase check ([phase check T§4](branch-check_spec_technical.md#4-where-it-is-called)).

### 7.4 Attachments of analysis files

kankan uploads the committed file (`git show <commit>:<path>`, not the working file) as an attachment named after the file's base name (`upload_attachment`). Before uploading, it deletes every attachment of the card with the same name that kankan's account uploaded (replacement; attachments of the same name added by people are kept). The upload's op is idempotent by checking, after an ambiguous failure, for an attachment of that name and size added by kankan after the hand-over started.

### 7.5 Completion and dependencies

When the step reaches `complete` (or bare `done`), under the project lock: kankan posts the analysis summary (files with their paths, the approvals, and the affected files when there is a plan, [§12.2](#122-affected-files)); then, when `deps.dep_status` shows every dependency satisfied, moves the card to `Implementation` bottom and releases the analyst; otherwise it releases the analyst and leaves the card in `Analysis` with `stage=analysis`, `analysis.step=complete`. The dispatcher, at every poll, moves a complete card whose dependencies became satisfied to `Implementation` bottom (a dispatcher transition). A complete card is never given to an analyst again unless the user moves it back to `Analysis` from another list (which resets `analysis`).

## 8. Implementation phase

### 8.1 The implementer label

The label is also removed when its type is held by a usage reserve, the card's `Force start` is not ticked and another type can take over ([usage-reserve T§6](usage-reserve_spec_technical.md#6-the-implementer-label)).

It is also removed when a usage limit or a used-up allowance stops its type, the unheld task card is otherwise eligible to start and another type can take over; eligibility is checked before the project lock and rechecked under it without further Trello reads ([limit-implementer-label T§1–§2](limit-implementer-label_spec_technical.md#1-predicates-in-kankandispatcherpy)).

**Implements F§6.5 (the implementer label).** At the activation of an implementation task on a task card without `implementer_type`, kankan adds the instance's label `impl: <type>` (`labels.implementer_label_name`, created on demand, [§4.2](#42-labels)) and records `implementer_type`, which is always the bare type. When an unheld card comes back to `Implementation` and the dispatcher finds that the label's type no longer serves the phase (not the effective type of its harness in `impl`, [agents T§3.5](workflowagents_spec_technical.md#35-effective-values)), it removes the labels bound to that type, in both forms (`impl: <type>` and the bare name), and clears `implementer_type` before considering the card, never while an instance on the old type still holds the card (under the project lock, live read). The label on the board is authoritative: a label removed by the user frees the card; the dispatcher reads the implementer labels present on the card (any label whose name, through `labels.implementer_label_type`, parses as an agent type of a known harness: `impl: <type>` or the bare type of a card labelled by an earlier version) and requires that type when exactly one type is present, so a card carrying both forms of one type has one implementer type; two different types on a card make it wait with `workflow agents conflict`. Existing bare labels are not renamed, and are deleted only as any agent type label is ([§4.2](#42-labels)). The labels of the other phases are added by the same after-lock step ([phase labels T§2](phase-labels_spec_technical.md#2-adding-and-replacing-a-label)). `dispatcher._implementer_labels` applies the same removal when the labelled type's harness is in `Context.paused`, for every unheld task card in `Implementation`, without restoring the label when the pause ends ([global-pause T§5](global-pause_spec_technical.md#5-the-consumers)).

### 8.2 Revised plan

**Implements F§6.5 (approval of the revised plan).** The record's `plan` object exists only for cards with `analysis.files.plan` (`path` copied from it). The task's `step` is `check_plan` while `plan.revised` is false on a task card with a plan, `approve_revised_plan` while waiting, `implement` otherwise. `done --plan <path>` in implementation: checks the commit as in [§7.3](#73-analysis-steps), replaces the plan's attachment, re-parses the affected files ([§12.2](#122-affected-files)), sets `plan.revised`; unless `automatically approve implementation plan in implementation` applies, checks `Revised plan accepted` live before posting the approval request: already ticked → `plan.revised_approved = True`, `step = implement`, signal `continue` (as in [§7.3](#73-analysis-steps) step 5); otherwise adds the item unticked, comments whether the plan changed (its blob oid compared with `analysis.files.plan.blob`), records `approval_requested_at`, and signals `waiting`. When the tick arrives, the launcher sets `plan.revised_approved = True` and prompts the agent; for an unheld card the dispatcher does so and makes it eligible for `implement`. An unheld card at `approve_revised_plan` with neither tick nor newer board-member comment waits with `awaiting approval`; a newer comment makes it eligible to revise the plan. Bare `done` in implementation answers `needs_action` while the step is `check_plan` or `approve_revised_plan`. A card without a plan, a question card and a merge-request card have no plan step.

### 8.3 Done in implementation

**Implements F§6.5, F§9.6.** Changed from `agentcmds.done`. Checks, in order (`needs_action` on failure, nothing changed): clean worktree ([§17](#17-branches-and-worktrees)); at least one commit on the card branch beyond the card's integration branch; no pending plan step. Then, under the project lock with a live read: the destination is `Integration` when `skip review phase` is ticked (or defaulted), or for `done --skip-review` on a merge-request card (which ticks `skip review phase` when the item exists), otherwise `Review`; the worktree is detached; the transition moves the card to the bottom of the destination and releases the instance. `--skip-review` on another kind of card answers `usage_error`. The final implementation comment and the review outcome comments are the agent's (posted with `kankan note`); kankan does not check them.

`done` runs the phase check before it takes the project lock ([phase check T§4](branch-check_spec_technical.md#4-where-it-is-called)).

## 9. Review phase

**Implements F§6.6, skills F§4.1.**

- **Reviewer choice** is the dispatcher's ([agents T§6.3](workflowagents_spec_technical.md#63-choosing-a-type)).
- **Review head.** Activation records `review_head` (the card branch tip at activation); both `changes` and `done` in review check a clean worktree and `HEAD == review_head` (`needs_action` when modified or committed).
- **`kankan changes --file <path>`**: reads the report (UTF-8, at most 1 MiB) written outside the worktree (matching [skills T§4.4](workflowskills_spec_technical.md#44-kankan-review)), computes `n = review_seq + 1`, and composes the attachment `review_<n>.md` as the header line `# Review <n> by <type> (<model display name>)` (the holder's type and the model's display name from the adapter's catalog, [agents T§2](workflowagents_spec_technical.md#2-adapters)), a blank line, then the report text unchanged. Under the project lock it uploads it, increments `review_seq` and `review_cycle`, and moves the card to `Implementation` top, or, when `review_cycle` reaches 3, comments the end of the cycle and moves it to `Integration` bottom. The upload happens before the transition; a retry finds the attachment by name and does not upload twice.
- **Reports in the task.** `kankan task` lists the attachments named `review_<n>.md` uploaded by kankan's account, parsing the type from the first line with `^# Review (\d+) by (\S+) \(` (`unknown` otherwise), downloaded like any attachment.
- **Answered blocks.** A block comment starts with `kankan: <instance> blocked this card` (with the phase named for a non-merge block) and carries the op-id `block-<transition id>` of its transition ([§5.1](#51-stages-and-transitions)). `kankan task` marks, in the comment thread, each block comment (`role: kankan`, `block: true`) and each later comment by a board member (`answers_block: <block comment id>` for the newest preceding block), so the skill can tell which answers settle which blocks ([skills T§6](workflowskills_spec_technical.md#6-the-task)).

`done` in review runs the phase check ([phase check T§4](branch-check_spec_technical.md#4-where-it-is-called)).

## 10. Integration phase

### 10.1 Sync

**Implements F§6.7 step 1, F§9.1 step 1.** Reused: `integrate.sync`, changed to the card's integration branch; `sync` is also allowed in `impl` for merge-request cards. `kankan sync` checks that the worktree is clean and on the card branch, then runs `git merge --no-edit <integration_branch>` in the worktree. On conflict it answers `needs_action` with the conflicting files (`git diff --name-only --diff-filter=U`), leaving the merge in progress; the agent resolves and commits, or blocks ([§13](#13-blocks-and-resolve)). It records the integration branch tip it merged (`synced_with`) in the instance state.

After recording `synced_with`, `sync` in the integration phase runs the phase check ([phase check T§4](branch-check_spec_technical.md#4-where-it-is-called)).

### 10.2 Verification policy

**Implements F§4.3 (test options), F§9.1 (documentation-only, merges that change no file, test skips).** New. `policy(card, branch)` is computed from a live card read and the branch. `diff_paths` gives the paths, read verbatim from the raw NUL-separated output (decoded as UTF-8 with `surrogateescape`), of `git diff --name-only -z --ignore-submodules=none <merge base> <branch>` (fully qualified refs, so a changed gitlink counts whatever the configuration) when `git rev-list --count <integration_branch>..<branch>` succeeds and counts at least one commit and `git merge-base --all` finds exactly one merge base, and `None` without a branch, without a commit ahead, with several merge bases (the diff from one of them can be empty although the merge changes files), when the diff is empty but the two trees differ (an empty subtree, which Git lists no path for) or when a Git command fails:
1. `no_changes`: the diff is known and empty. An unknown diff (`None`) is never empty, so a Git failure never waives the tests and a branch with no commit yet keeps the card's options. Before `kankan sync` the diff from the merge base can miss a merge that changes no file (the change made independently on the integration branch), never report one wrongly; after `sync` it is exact;
2. `docs_only`: every path of the diff matches a `doc_globs` pattern (Git pathspec semantics: `git ls-files`-style glob, `*` not crossing `/`, `**` crossing; implemented with `fnmatch` on segments as in [§12.4](#124-glob-intersection)); an empty or unknown diff is not documentation-only;
3. otherwise `none` when both test options are in force, `focused` when only `skip full test suite and kankan verify` is in force, `full` otherwise. The review phase receives `none` under `full` when `skip focused tests` is in force.

| Policy | Agent tests | `verify` | `Kankan-Tested` |
|---|---|---|---|
| `no_changes` | none | not required | `no-changes` |
| `docs_only` | none | not required | `docs-only` |
| `none` | none | not required | `skipped-all` |
| `focused` | targeted only | not required | `skipped-full-suite` |
| `full` | full suite | required when `test_command` is set | the verified hash, or the agent-tested hash without `test_command` |

`kankan task` returns the policy; `verify` and `integrate` recompute it, and when it differs from the one the task last returned (`policy_seen` in the instance state), answer `needs_action` asking the agent to read the task again and repeat the applicable steps.

### 10.3 Verify

[suite warden T§9](suitewarden_spec_technical.md#9-verification) runs the verification as a ticket when the suite warden is on.

**Implements F§9.1 step 3.** Reused: `integrate.verify`. `kankan verify --tested <hash>`: checks ownership, that `<hash>` is the branch tip, clean worktree, no merge in progress, and that `<hash>` contains the integration branch tip; a non-`full` policy or an empty `test_command` returns success with `skipped: true` without running anything. Otherwise it runs `bash -c "<test_command>"` in the worktree, in its own process group, stdin from `/dev/null`, output to a temporary file (never a pipe), with the `test_timeout` timeout; kills the group at the end; re-checks the preconditions (a changed worktree discards the result); records `{ok, at, output_tail}` (last 4000 characters) under `verifications[<hash>]` in the instance state. Exit code 126 or 127 (`CANNOT_RUN_CODES`: bash, and wrappers such as `setsid` and `env`, found a command not executable or missing) without a timeout is not a test failure: nothing is recorded under `verifications`, the card and its counter do not change, no signal is sent, and the answer is `needs_action` with `cannot_run: true`, `exit_code` and `output_tail`, its message saying how to go on; the next `verify` runs the command again. The code cannot tell a missing tool from one the card itself removed, so the integrator decides and uses `tests-failed` in the second case. A tool that turns a missing command into another code (`make` exits with 2) still gives a test failure. Any other failure (non-zero exit or timeout), as opposed to a precondition failure, is a test failure: under the project lock it runs the same transition as `tests-failed` ([§10.6](#106-test-failures)) with the output tail as summary, signals `done`, and answers `needs_action` with `test_failed: true`, telling the integrator that the card was returned and to stop. `verify` holds no lock while the tests run.

### 10.4 Integrate

**Implements F§9.1 steps 4–5, F§9.8.3, F§12.** Changed from `integrate.integrate`. Under the project lock:
1. the record: already `merge` set for this card and `stage=done` → return it (repeated call); a record following a user move loses `merge` and `tested` ([§19.2](#192-convergence)), so a card sent back is integrated again;
2. ownership: record held by this instance and session (`not_owner` otherwise); live card read: still in `Integration` (`ineligible`), no `HOLD` (`on_hold`), `integration:` labels equal to `label_snapshot` (`needs_action`, the card gets `Error` by the label rule, [§15.3](#153-labels)). If a live card label ID is missing from the live board snapshot, retry before merging;
3. repair: a first-parent merge on the integration branch with `Kankan-Card: <short>` and `<hash>` as its second parent (`merges_on`), whose `Kankan-Tested` names the test value of the policy of the diff between its first parent and `<hash>` (with the card's live options), means a crash after step 6: record it with that trailer's value and return (`_record_integrated`). After such a crash the card branch is an ancestor of the integration branch, so the live diff is empty and no longer gives the policy the merge was made with; the test value alone is constant for a policy other than `full`, so without the parent an earlier integration of the card would be adopted;
4. checks: branch tip is `<hash>`; clean worktree, no merge in progress; the policy as returned by the task; for `full` with `test_command`, a successful `verifications[<hash>]` (`needs_action` listing what is missing);
5. the integration branch tip `T` (`refs/heads/<integration_branch>`); `T` not an ancestor of `<hash>` → `main_moved` ([§10.5](#105-main-moved)); for `no_changes`, `<hash>^{tree}` different from `T^{tree}` → `needs_action` asking to read the task again (defence in depth: after `sync` the diff is exact);
6. the merge commit: `git commit-tree <hash>^{tree} -p T -p <hash>` with the message `<plain title>\n\n<card url>\n\nKankan-Card: <short>\nKankan-Tested: <value>\n`, plus `Kankan-Merge-Request: <source>` for a merge-request card ([§15.5](#155-context)); one ref transaction: `Verify` the instance ref, `Update` the record (`merge`, `tested`, `stage=done`, `from_list` = the `Integration` list, `target_list` = `Done`, `pending_comment` holding the integration comment "kankan: integrated into `<branch>` as `<merge>`" for crash safety, holder kept until `done`), `Integration(<integration_branch>, merge, T)`; a failed transaction is diagnosed ([§3.3](#33-ref-transactions));
7. reset `main_moved_count`.
After the lock, when `push_main` is `yes`, run `git push origin <merge>:refs/heads/<integration_branch>` with `KANKAN_PUSH=1` (the hook's exception, [§15.1](#151-the-pre-push-hook)). Repeat and repair paths attempt publication too, and an origin tip containing the merge counts as already published. A push failure is logged and commented without undoing the merge. Before deleting the record, `done` and convergence also attempt publication so they can close the gap left by a crash immediately after the transaction. Both check their lease again under the project lock before continuing closeout.

`kankan done` in integration requires the record's `merge` and completes the pending move to `Done` top (op-id from the merge), then deletes the record once the move is confirmed. The instance state's task stores `integration_branch`, so integration `done` can also recognize a card already converged to `Done` after its record was deleted, using `integrate.done_after_convergence` and bypassing [skills T§5.1](workflowskills_spec_technical.md#51-identification-and-checks-common-to-all)'s active-record check only for that fallback. A `HOLD` set after integration is reported during closeout. The integration command's `done` and a launcher recovering a held integrated record detach the clean card worktree before optional `delete_card_branches`. Recovery finishes closeout without a phase prompt.

Before the board snapshot and the lock, `integrate` runs the phase check on a tip that can be merged ([phase check T§4](branch-check_spec_technical.md#4-where-it-is-called)).

### 10.5 Main moved

**Implements F§9.1 step 5.** Reused: `integrate._main_moved`. Each `main_moved` increments `main_moved_count` in the instance state; beyond `main_moved_retries` the card gets `Error` with cause `main_moved` (one comment per task). `sync` after `main_moved` merges the new tip; the count resets at a successful integration or a new task.

### 10.6 Test failures

**Implements F§6.7.** New. `kankan tests-failed --file <summary>` (integration only) and a failed `verify`: under the project lock, `test_failures+1`; comment `kankan: tests failed (<n>/3)` followed by the summary (truncated to fit one comment, [§20.2](#202-comments)); move to `Implementation` top, or at `n = 3` to `Blocked` bottom with `stage=blocked`, `claim_order` cleared. The instance is released either way.

### 10.7 No commit

An integration task on a card whose branch has no commit beyond its integration branch (or no branch) is told so by `kankan task` (`instructions`), and the integrator blocks it; `block` without a merge in progress needs nothing more ([§13](#13-blocks-and-resolve)).

## 11. Question cards

**Implements F§7, F§14.3.** Changed from `qa.py`, `qa_answer.py` and `qa_launcher.py`: conversations run in implementation instances; the Q&A pool, the Q&A list and the Q&A record are removed.

### 11.1 Assignment

A question card in `Implementation` is assigned like any card ([agents T§6](workflowagents_spec_technical.md#6-the-dispatcher)); the implementer label rule does not apply to it, and neither does the one-working condition ([question-slots T§1](question-slots_spec_technical.md#1-the-type-rules)). Every other type rule still applies, in the usual order: first the types the card allows (its agent items), then what stops a type (such as the login or the usage reserve), then the room, which the maximum limits. Last, among the types with room (`choose_type`), a free type takes the question at once; without one, the usage allowance of the paid types is checked. At activation the launcher creates the conversation (`qa.new_conversation`, 16 hex characters), records it in the card record (`conversation`) and prepares the checkout.

### 11.2 Checkout

The instance checks out a detached HEAD at the tip of the card's integration branch, creating or reopening an `integration:` branch first when the card is labelled ([§15.4](#154-creation-and-reopening)). The commit is recorded as `integration` in the turn file. A previous question checkout is disposable only if it is still registered and detached. In that case Git resets the worktree and cleans untracked and ignored files. A fresh question checkout starts from a clean linked worktree and uses `git checkout --detach --no-overwrite-ignore`. Before attaching a writable card branch, including during `make-task`, kankan clears the disposable marker in the instance state.

### 11.3 Turns

Reused: the conversation directory `<gcd>/kankan/conversations/<conversation>/` with `turn.json` (`turn` token, the input comment and attachment IDs it covers with their dates, the delivered set, `head`), `pending.json` (the answer journal) and its `lock` (taken before the project lock). At each `wait_poll_seconds` poll of a held question card the launcher also checks whether `question` was removed; when it was, it sets `question_label_removed` and starts a new turn once the holder is waiting. The prompt asks the agent to distill the summary and run `kankan handoff`. The task exposes `question_label_removed: true`. A **turn** starts when kankan prompts the agent with new input: the description on the first turn, later the comments and attachments of board members added since the covered set (`qa.candidates`, `qa.uncovered`). `kankan task` returns `turn` and marks the turn's inputs `new: true`; repeated calls in a turn return the same flags. The prompt is the phase skill prompt for the first turn and "New input on the card; run `kankan task` and answer it." afterwards, both confirmed as task prompts ([agents T§5.5](workflowagents_spec_technical.md#55-writes-and-confirmed-delivery)). After confirmation kankan comments "kankan: forwarded to the agent" (op-id `fwd-<conversation>-<turn>`). Input arriving while the agent works starts the next turn after the current one ends.

### 11.4 Answers and long answers

`kankan answer --turn <t> (--file <path> | "<text>")`: refuses a turn other than the current one (`needs_action`), a checkout whose HEAD moved or that has changes (`needs_action`, with how to restore: `git checkout --detach <integration>` / `git stash -u`), and a card no longer held (`not_owner`). The text is split (`qa_answer.chunks`) at paragraph boundaries, then lines, then characters, so that each part plus its `k/n\n\n` prefix, the mention line and the marker fits 16 384 characters. The journal `pending.json` records the planned parts with their op-ids (`qa-<conversation>-<turn>-<i>`) before posting; each part is posted after a live read confirming the card is still in `Implementation`, held by this instance and without `HOLD`; a part already present (by marker) is not posted again. A crash leaves the journal; the next launcher (or the next `answer`) completes it (`complete_pending`). The last part ends with the cache note ([§20.4](#204-the-cache-note)). The instance then becomes `waitinguser`.

### 11.5 Commit check

After every turn (at `answer`, `handoff` and when the agent's turn ends), kankan compares the checkout's HEAD with the recorded `integration` commit and `git status --porcelain`, reusing `worktrees.reflog_subjects` for commit-creating `HEAD` reflog entries alongside that comparison; a HEAD that moved (the agent committed) sets `Error` with cause `qa_commit` (one comment per conversation and HEAD) and the conversation goes on; the next card's reset discards the commit.

### 11.6 Handoff and conversion

- **`kankan handoff --turn <t> (--file <path> | "<summary>")`**: posts the summary like an answer (op-ids `qh-…`), records its comment IDs in the record's `handoff`, removes the `question` label and the `Question done` item, sets `kind=task`, clears `conversation`, and moves the card to the top of `Normalization` when normalization is used and the list is open, otherwise to the bottom of `Analysis`. The instance is released. A `question` label removed while no instance holds the card makes the dispatcher do the same move with the comment "kankan: the `question` label was removed; the card goes to analysis as a task.", without summary.
- **No-code deliverables: `kankan make-task --turn <t>`**: the agent's step for a requested non-code file. Under the project lock: removes `question` and `Question done`, sets `kind=task`, clears `record.conversation`, discards `<gcd>/kankan/conversations/<id>/`, updates `state.task.kind = "task"`, creates or reuses the card branch from the card's integration branch, recording `integration_branch` and `label_snapshot` ([§17](#17-branches-and-worktrees)), and checks it out in the same worktree (the checkout must be clean and the integration labels valid), adds the instance's type label (`implementer_type`), sets the task's step to `implement`, assigning `claim_order` when missing; the instance keeps the card and its agent conversation and goes on in the same agent conversation. The card then follows `done` in implementation ([§8.3](#83-done-in-implementation)); it has no plan step.
- **`Question done`** ticked while the holder is `waitinguser`: the launcher moves the card to `Done` top, ends the conversation (deletes its directory once no answer is pending), clears kankan labels, releases the instance and deletes the record after confirmation; ticked while the holder is `working`, it moves the card to `Done` top and releases the record while transitioning to `closing` until ready before becoming `idle`; ticked on an unheld card, with or without a record, the dispatcher moves it to `Done` top, ends any conversation, clears kankan labels and deletes any record after confirmation.

### 11.7 Restarts

A launcher that restarts with an active question card reads `turn.json`: when the latest answer covers every input, it does not prompt the agent; otherwise it starts a new turn with the uncovered input. The launcher retries failed turn preparation before sending a prompt. A question-label removal prompt is marked sent after confirmation and is retried after a restart if unconfirmed. The agent rebuilds context from the board member and kankan comments returned by `task`.

## 12. Implementation order and overlapping cards

**Implements F§8.** New: `overlap.py`.

### 12.1 Claim order

In the dispatcher's assignment transaction ([agents T§6.4](workflowagents_spec_technical.md#64-assignment)) for an unstarted task card in `Implementation` (record `claim_order` null), kankan reads `sequence.json` (`{"next": n}`), stores `n` in the record and writes `n+1`. The counter only grows, so the order is total and survives restarts; assigning it before activation prevents two overlapping unstarted cards from both being assigned in one cycle. It is cleared only if `release_unsent` cancels that unactivated first assignment. `claim_order` is kept through `HOLD`, every phase and `Normalization`, and cleared when the card reaches `Blocked` or `Done` or leaves the workflow. Question and merge-request cards get none.

### 12.2 Affected files

**Implements F§6.4.** `affected_files(record)`: the plan path is `plan.path` (or `analysis.files.plan.path`); the content is read with `git show <card branch tip>:<path>` (the committed plan, never a worktree). Parsing: the first line exactly `## Affected files` (after stripping trailing spaces); then, until the next line starting with `#` or the end, every line matching `^\s*[-*+]\s+(.+?)\s*$`, the item stripped of one pair of surrounding backticks, a leading `./` removed; empty items ignored. No section, or a section without items, is the empty list. The parse is cached in `affected-files.json` by the blob oid of the plan, so a plan is parsed once per version.

### 12.3 Dispatch rule

For the cards of `Implementation`, in list order, the dispatcher computes for each task card *C* (not question, not merge request) its order `o(C)` = `claim_order`, or +∞ ("claimed now") when unstarted. *C* waits with `overlaps <short of D>` when some started card *D* ≠ *C* with `o(D) < o(C)`, the same `integration_branch` (recorded, or the one the card's label gives when not yet recorded), and a non-empty affected-files list overlaps *C*'s. Started cards are all records with a `claim_order` (whatever their list, `Normalization` included). Two unstarted cards never hold each other back. A card whose files cannot be read (missing branch, unreadable plan) is treated as having no files and logged.

A card carrying the `HOLD` label (read from the board snapshot, in every list) is left out of the inputs, both as a card of `Implementation` and as a record-only card, so it neither blocks nor is computed as a waiter. Nothing is written: its claim order is untouched. [Hold-overlap T§1–2](hold-overlap_spec_technical.md#1-held-cards-are-left-out-of-the-overlap-inputs)

`workflow.overlaps` filters affected files before comparison. Each `Wait` carries the earliest blocker and the shared entries in plan order. After dispatch, `_overlap_reports` posts for cards whose recorded reason is the overlap. [Overlap-wait T§1–3](overlap-wait_spec_technical.md#1-the-dispatch-rule-returns-the-shared-entries)

### 12.4 Glob intersection

Two patterns (paths or globs) overlap when some path matches both. Both are split on `/` into segments. `match(a, b)` over segment lists: empty with empty is true; a leading `**` in either list can match zero segments (drop it) or one segment of the other (keep the `**`, drop the other's segment), including another `**`; otherwise the first segments must intersect and the rests must match. Two segments intersect when the product automaton of their patterns accepts some string: each segment is compiled to a sequence of atoms (`*` any run of non-`/` characters, `?` one character, `[…]` a class, a literal), and a breadth-first search over pairs of positions advances on a character both atoms accept (two classes intersect when their character sets do; `*` accepts anything). The search is bounded by the product of the segment lengths. This is exact for Git's wildmatch subset used in affected files.

## 13. Blocks and resolve

**Implements F§9.4, F§9.5.** Reused: `integrate.block`, the block journal and `integrate.resolve`.

### 13.1 Block

`kankan block "<reason>"` (implementation, review, integration). Without a merge in progress it needs a clean worktree, detaches, and moves the card to `Blocked` bottom with `stage=blocked`, `claim_order` cleared, `block={comment, merge: false, phase}`. With a merge in progress (`MERGE_HEAD` present) it first checks, under the project lock, what the transition checks (the binding, the card still in its list, no `HOLD`), so a refusal leaves the merge in the worktree and no journal; then it runs the block journal (`BLOCK_STEPS`: `snapshot`, `abort`, `blocked_wt`, `restore`, `transition`) under the instance's block lock, recording each step in the instance state's `block_journal`, so a crash resumes at the step it stopped (`resume_block`):
1. **snapshot:** records `MERGE_HEAD`, the conflicting files, the deleted files, and copies the index file and every modified, added and untracked file (excluding ignored ones) into `<gcd>/kankan/instances/<instance>.block/`, with a digest of the worktree (`integrate.worktree_digest`);
2. **abort:** `git reset --hard HEAD` (which also ends the merge) and `git clean -fd` in the instance worktree, then `git checkout --detach`, so the branch is free; the snapshot holds every change, and unlike `git merge --abort` the step can be repeated after a crash;
3. **blocked_wt:** `git worktree prune`, `git worktree add <root>/<project>/blocked-<short> <branch>` and `git merge --no-commit --no-ff <MERGE_HEAD>` (conflicts expected);
4. **restore:** copies the snapshot's files back, removes the deleted ones, puts back the saved index file (so staged and unstaged resolutions are as the agent left them), refreshes the index and checks the digest equals the snapshot's;
5. **transition:** the move to `Blocked` with the comment: the reason, the conflicting files, `To resolve: kankan resolve <shortLink>` and, since a merge is in progress, "finish the merge and run `kankan resolve <shortLink> --done`".
When the transition is refused and the card is no longer held by the instance (the user moved it, convergence released it), whether found by the command or by the launcher's `resume_block`, the journal and the snapshot are dropped (logged `block_journal_dropped`): the unfinished merge stays in the blocked worktree, restored and checked, where the user finishes it with `kankan resolve`; the command answers with the refusal and the worktree's path. A refusal while the card is still held (`HOLD`, a lease lost to a new session of the instance) keeps the journal, finished by a later `block` or by the launcher.

The comment of a block without a merge names the phase (`kankan: <instance> blocked this card during <phase>: <reason>`) and ends with the overrule text of F§9.5, without a `resolve --done` hint.

### 13.2 Resolve

`kankan resolve` is for blocked merges only: it requires a `blocked-<shortLink>` worktree. Without one, both `resolve <shortLink>` and `resolve <shortLink> --done` report that there is no blocked merge worktree and that the user should comment and move the card on the board, reusing `integrate.resolve_help` and `messages.RESOLVE_NOTHING`. `kankan resolve <shortLink>` prints the files still in conflict (`git diff --name-only --diff-filter=U` in the blocked worktree), the steps and how to finish, then opens the tmux session `<hidden><project>-resolve-<shortLink>` in the blocked worktree ([agents T§4.3](workflowagents_spec_technical.md#43-tmux-sessions)), or keeps it when it exists; on a terminal without `--json` it then attaches to it on kankan's tmux server (`tmux switch-client` from inside tmux). `kankan resolve <shortLink> --done`: checks no `MERGE_HEAD` and a clean worktree (otherwise prints the instructions again, `needs_action`), removes the worktree (`git worktree remove`), and, under the project lock, moves the card from `Blocked` to `Integration` bottom (`stage=integration`, `review_cycle` and `test_failures` reset, `block` cleared).

### 13.3 Leaving Blocked

Convergence sees a record with `stage=blocked` whose card is in a phase list or `Normalization` and no `target_list`: the user unblocked it. Under the project lock: `stage` follows the list, `review_cycle` and `test_failures` reset to 0, `block` cleared, `analysis` reset when the list is `Analysis`. A card whose branch is checked out in `blocked-<short>` with `MERGE_HEAD` or dirty files waits with `merge not completed` and gets one comment "kankan: merge not completed in `<path>`" (op-id `mergeopen-<record oid>`). When the blocked worktree is clean and has no merge in progress, the activation that needs the branch removes it (reused: `_free_branch_for_review`).

## 14. Merge requests

**Implements F§9.6.** Changed from `integrate.merge_request`.

`kankan merge-request [<source>] [--into <branch>] [--remote] [--bottom]`, under the project lock:
1. **Validation.** `<source>` (default: the user branch without `--into`, the default integration branch with it) must pass `git check-ref-format --branch`, must not match `^\d\dkankan-[A-Za-z0-9]{8}$`, must differ from the target, and without `--into` must not be the default integration branch; with `--into`, it must not be an `integration:` branch kankan owns. Without `--into` the target is the default integration branch, with no further check; with `--into` the target must be a valid `integration:` branch name ([§15.3](#153-labels)) and either owned by kankan or absent (`usage_error` otherwise, with the hint `kankan merge-request <their-branch> --into <new-branch>`).
2. **Source commit.** With `--remote`, or when no local branch exists, `git fetch origin refs/heads/<source>:refs/remotes/origin/<source>` (never touching local branches) and the remote-tracking ref; otherwise `refs/heads/<source>`. A commit already an ancestor of the effective target base is refused with "nothing to merge" (`needs_action`); the effective base is the default integration branch when the target is missing or would be reopened, so a refusal never creates or reopens a branch.
3. **Target.** Only after that check, a missing target is created with its ownership ref ([§15.2](#152-ownership)); a target needing reopening is reopened ([§15.4](#154-creation-and-reopening)).
4. **Card.** Title `Merge branch <source> into <target>`; description: a paragraph naming the source and commit, the instruction to merge exactly that commit, the empty-commit rule, and the machine line `kankan-merge-request: <source> <commit> <target> <top|bottom>` (the marker by which kankan recognizes a merge-request card; retries match `mr-<sha1(source,commit,target)>` by this description line, not by title alone), then the line `kankan-merge-request-op: <op-id>` naming the operation (`mr-<sha1(source,commit,target)>`, or `ctl-<action id>` for a control card's tick), by which a retry finds the card even after its source moved; with `--into`, the `integration:<target>` label (created in the integration colour when missing). `merge_request` stores `target`; `integration_branch` and `label_snapshot` are recorded at creation, so removing the label before branch creation gives `Error` instead of silently merging into the wrong branch. The card is created at the bottom of `Normalization` when normalization is used and the list is open, else at the top (or bottom with `--bottom`) of `Implementation`. A record is created right after the card, before the label, in a transaction verifying the actor's lease (checked also before the card is created) (`kind=merge_request`, `stage=normalization` when created in `Normalization`, otherwise `stage=impl`, `merge_request.op_id`). A repeat finds the card (by its op-id line or a record with that `op_id`, else by the machine line; only a card still in the workflow lists other than `Done`: a finished request falls through to the nothing-to-merge refusal) before the nothing-to-merge check, keeps the request the card names, and completes what the first run left: the record, or the fields a record lacks (`merge_request`, `integration_branch`, `label_snapshot` before the card branch exists; the dispatcher creates a bare `kind=merge_request` record for a card with the marker), then the label. An activation of a merge-request record without `integration_branch` takes the target, and `merge_request`, from the machine line, and records `label_snapshot` when the record lacks it.
5. **Implementation.** The implementer merges `<commit>` itself with `git merge --no-ff <commit>` on the card branch, resolving conflicts, or commits `git commit --allow-empty -m "Nothing new to merge from <source> (<sha>)"` when the merge brings nothing, which gives the policy `no_changes` ([§10.2](#102-verification-policy)): no tests in any phase; `kankan task` gives the source and commit in its `merge_request` field ([skills T§6](workflowskills_spec_technical.md#6-the-task)); `done --skip-review` declares a plain merge ([§8.3](#83-done-in-implementation)).

Control card ticks call the same function ([§15.6](#156-control-cards)).

## 15. Integration branches

### 15.1 The pre-push hook

**Implements F§9.7, F§9.8.2.** Changed: `kankan/hooks/pre-push`. Installed by `init` in `<gcd>/hooks/pre-push` (a foreign hook is reported, never overwritten). For each pushed ref it refuses `refs/agent-*` on either side; it refuses a remote ref `refs/heads/<b>` when `<b>` is the default integration branch (`git config kankan.integrationBranch`) or when `refs/agent-integration/<b>` exists locally (`git show-ref --verify --quiet`), unless `KANKAN_PUSH=1` is set (only `integrate`'s push sets it). It exits non-zero on any refusal.

### 15.2 Ownership

**Implements F§9.8.2, F§9.8.7.** New: `ibranches.py`. kankan creates `<branch>` and records ownership in one transaction: `Create(refs/heads/<branch>, <default integration tip>)` and `Create(refs/agent-integration/<branch>, <blob {schema: 2, created_from, created_at}>)`. A branch is **owned** when its ownership ref exists. A branch that exists without the ref is the user's. A deleted branch whose ownership ref remains is created again (only `refs/heads/<branch>` recreated, the ref's blob updated). `destroy` deletes the ownership refs with the other `refs/agent-*`. `kankan status` and `doctor` list owned branches with `git rev-list --left-right --count <default>...<branch>`.

### 15.3 Labels

**Implements F§4.2 (`integration:` labels), F§9.8.1.**
- **Recognition.** A label is an `integration:` label when `name.strip()` starts with `integration:` compared case-insensitively; the branch is the rest, stripped.
- **Validity for a card**, evaluated on every snapshot by the dispatcher, and live in activation and `integrate`: at most one `integration:` label; branch name valid (`git check-ref-format --branch`); not reserved (the default integration branch, the user branch, `^\d\dkankan-[A-Za-z0-9]{8}$`); when the record has `label_snapshot`, the card's `integration:` label names equal it (added, removed, replaced or renamed → invalid); the branch, when it exists, is owned.
- **Report.** An invalid card gets `Error` (or only the comment when it already has `Error`) with a comment naming the problem; op-id `ilabel-<cardId>-<sha1(sorted label names)[:8]>`, so each wrong version is reported once. The dispatcher records the reported cards in `dispatcher.state.json` (`ilabel_reported`) and removes the `Error` it set (cause `integration_label`) when the labels become valid.
- **Recording.** When the card branch is created, the record stores `integration_branch` and `label_snapshot`.

### 15.4 Creation and reopening

**Implements F§9.8.2, F§9.8.6.** When an activation needs the card branch of a labelled card (analysis, implementation of a card without branch, a question checkout, a merge request's target):
- branch absent, ownership ref absent: create both ([§15.2](#152-ownership));
- branch absent, ownership ref present: recreate the branch from the default integration tip;
- branch owned, its tip different from the default integration tip and an ancestor of it (all its work is in, never the degenerate equal-tip case): **reopen**: use `<default>^{tree}` directly, `git commit-tree <default>^{tree} -p <branch tip> -p <default tip> -m "Reopen <branch>"`, and one transaction `Integration(<branch>, reopen, tip)` with `Verify` of the acting lease when run by an instance (`AdminActor` in `merge-request` runs under `project.lock`); the control card returns to `kankan` ([§15.6](#156-control-cards));
- branch exists and is not owned: invalid label ([§15.3](#153-labels)).

### 15.5 Context

**Implements F§9.8.4.** Computed by `kankan task` from Git only:
- `base`: `git merge-base <branch> <default>`;
- `cards`: `git log --first-parent --reverse <base>..<branch>` with the trailers `Kankan-Card` and `Kankan-Merge-Request`; merges without `Kankan-Card` (reopen merges) and merges whose `Kankan-Merge-Request` names the default integration branch (the merge-request cards that brought it in) are excluded; each entry gives `short`, `title` (the merge subject), `merge`. `integrate` adds `Kankan-Merge-Request: <source>` to the merge message of a merge-request card ([§10.4](#104-integrate));
- `files`: `git diff --name-only <base> <branch>`, each with `spec: true` when under `spec_dir` or `plan_dir`.

### 15.6 Control cards

**Implements F§9.8.5.** New: `controlcards.py`, run by the dispatcher at every poll and by `doctor`. For each owned branch: `behind, ahead = rev-list --left-right --count <default>...<branch>` (the left count is commits only in the default branch, the right count commits only in `<branch>`); work pending when `ahead > 0`.
- **Existence.** `control-cards.json` maps branches to card IDs. A branch with work pending and no open card (missing, archived, deleted) gets a card `Integration <branch>` created at the bottom of `kankan` (op-id `control-<branch>`), with no card members ([§20.1](#201-members-and-mentions)), and the `kankan` checklist with its two items unticked.
- **Description.** Generated text: ahead and behind counts, one line per card integrated (as in [§15.5](#155-context)), and the closing line; rewritten when it differs (ignoring line endings and trailing whitespace).
- **Ticks.** A ticked item is handled once: the dispatcher reads `GET /1/cards/{id}/actions?filter=updateCheckItemStateOnCard&limit=50` only when an item is ticked, obtaining the item's check-state action ID, records it (`handled` list in `control-cards.json`, the last 200) and runs the merge request (`Update from <default>`: target `<branch>`, no source; `Merge into <default>`: source `<branch>`, no target) with op-id `ctl-<action id>`; a refusal (`needs_action`, `usage_error`, `ineligible`) is commented instead (same op-id); then the item is unticked. Any other failure (`main_moved`, `not_owner`, network) leaves the tick, unrecorded, for the next cycle. A crash after the merge request leaves the tick and its action ID unhandled; the retry finds the card by its op-id line ([§14](#14-merge-requests)) and only unticks.
- **Placement.** `ahead == 0`: the card moves to `Done` (top); reopening ([§15.4](#154-creation-and-reopening)) moves it back to `kankan` bottom with both items unticked. A control card found in a phase list is never dispatched (excluded from eligibility by ID) and `doctor` moves it back.

## 16. Integration branch and user branches

**Implements F§9.7.** `init` and `doctor` report, with `git worktree list --porcelain`, any worktree that has the default integration branch or an owned branch checked out. Divergence of the default integration branch with the user branch is `git rev-list --left-right --count <user>...<default>`. Reused: `diag.branch_divergence` and `doctor.STALE_DAYS` = 7: `doctor` warns when the oldest first-parent merge of the default integration branch not yet in the user branch is 7 days old or more, with the step `kankan release`.

## 17. Branches and worktrees

**Implements F§10.** Reused: `worktrees.py`, `workflow._free_branch_for_review`, `cards.delete_integrated_ref`, `cards.delete_card_ref`.
- **Names.** `branch_name(short)` = `<YY>kankan-<short>`, `YY` from the local year at creation. `find_branches` lists `refs/heads/??kankan-<short>`.
- **Creation** (`prepare_branch`, at the activation that needs it): one existing branch is reused; several give `Error` with cause `branches` and the card waits; none: `git branch <name> <integration tip>` and the comment naming it.
- **Worktrees.** Each instance has its worktree `<root>/<project>/<instance>`, created at the instance's first start with `git worktree add --detach` and removed with it ([agents T§4.5](workflowagents_spec_technical.md#45-worktrees)). An activation checks out the card branch (`git checkout <branch>`) only on a clean worktree (`dirty_files` empty: no modified tracked files, no untracked files outside `.gitignore`), except when resuming the same card ([§19.3](#193-resuming)). A branch checked out elsewhere: a clean `blocked-<short>` worktree without merge is removed, another clean worktree is detached; one with uncommitted changes or a merge in progress makes the card wait (`branch_elsewhere`, [§5.4](#54-eligibility) rule 8).
- **Leaving.** `done`, `yield`, `block` (no merge) detach the worktree (`git checkout --detach`), so the branch is free.
- **Deletion.** kankan deletes a card branch in the question-classification case of [§7.1](#71-classification-and-question-routing) (no commits) and, only when the setting `delete_card_branches` is `yes` (default `no`, [ops T§2.5](workflowops_spec_technical.md#25-settings)), when the record of an integrated card is deleted after `Done`, after detaching the integrator's worktree: `git branch -d` (refusing an unmerged branch) when no worktree has it checked out. It never deletes an integration branch.

## 18. Card instructions

**Implements F§11.** Reused: `cardsections.py`, `cardsections_feedback.py`; changed for phase targets.

### 18.1 Agent heading line

**Implements F§11.1, F§11.2.** Card instructions are parsed for task cards only. A line is a heading candidate when it matches, case-insensitively, `^ {0,3}#{1,6}[ \t]*agent(?:[:\s]|$)(.*?)[ \t]*#*[ \t]*$` outside fenced code blocks (a line starting with ` ``` ` or `~~~` opens a fence closed by the same marker; an unclosed fence runs to the end). The text after `agent` and its colon is the target. A line with no space after the hashes (`##agent: review`) is still a candidate, although Trello shows it as text. `## Agents`, `## Agentic tools` are not candidates (`agent` not followed by colon, space, tab or end); `## Agent notes` is a candidate with the invalid target `notes`; `## agent` is a candidate with no target.

### 18.2 Targets

The target is normalized: lowercase, runs of spaces and tabs collapsed. Parsing, in order:
1. `none`, `no`, `skip`, `ignore` → the notes target;
2. `all` → all;
3. a phase word (`analysis`, `impl`, `implementation` → `impl`, `review`, `integration`) alone → phase; followed by a separator (spaces/tabs, a hyphen with optional spaces/tabs on either side) and a harness name → phase-harness; followed by anything else → invalid;
4. a harness name alone → harness; `<harness>-<rest>` → type target: `<rest>` is `<compact model>` optionally followed by `-<effort>`; the compact model is split with the adapter's family names: the family is the longest family name it starts with, then the version digits (`\d*`), then the variant, which must be a variant the adapter knows for that family; the target matches type *T* when the harnesses and families are equal and each given part equals *T*'s;
5. anything else, extra words, a type target matching no type the adapter offers for the harness, or a harness and phase in the wrong order → invalid.
Duplicates are compared after normalization (`implementation` = `impl`, the notes synonyms equal).

### 18.3 Delivery

**Implements F§11.3, F§11.6.** `kankan task` parses the description at every call: `desc` is the text before the first candidate, `card_instructions` the sections reaching the instance (targets `all`, its phase, its harness, a type target matching its type, its phase-harness), each with its heading line, in description order, separated by a blank line, or `null`; `card_instructions_error` the problems when invalid, in which case `desc` is still the text before the first candidate and `card_instructions` is `null`. Precedence is applied by the agent following the skill ([skills T§4](workflowskills_spec_technical.md#4-skill-contents)); kankan only delivers the sections in order.

### 18.4 Errors

The dispatcher parses the description of every task card before assigning it (and every poll for cards in phase lists): an invalid card is skipped with `invalid_headings`; it gets `Error` (or only the comment) with the problems (at most 10, then "and N more"), the valid targets for every loaded harness and its types, and the pointer to `Instructions`. Reused: `card-sections.json` keeps each reported card's description fingerprint (`sha1` of the description and the harness's offered types) so each wrong version is reported once (op-id `sections-<cardId>-<fingerprint[:8]>`), and records the `Error` kankan set; a valid description later clears that `Error` (`clear_at_claim_locked` and the sweep). Question cards are never parsed. Reused: `cardsections_feedback`'s `Error`-ownership tracking and its handoff to `boardsettings` when a refused card is moved into `kankan`.

### 18.5 The `Instructions` card

**Implements F§11.5.** The description is generated by `cardsections.help_text(harnesses, types)` (with `cardsections.normalize_help` for comparisons) from every loaded harness and the effective types ([harness-enable T§5](harness-enable_spec_technical.md#5-values-in-force)), with the sections listed in F§11.5; `init` creates the card, `doctor` rewrites the description when it differs after normalizing line endings and trailing whitespace, and with `--no-fix` only reports it.

## 19. HOLD and user moves

[suite warden T§5](suitewarden_spec_technical.md#5-the-runner) ends the agent's full test run before any of these actions.

### 19.1 HOLD

**Implements F§12.**
- **Choosing:** `hold` is an eligibility reason ([§5.4](#54-eligibility)).
- **Overlaps:** a card on `HOLD` is left out of the overlap inputs, in every list ([§12.3](#123-dispatch-rule), [hold-overlap T§1](hold-overlap_spec_technical.md#1-held-cards-are-left-out-of-the-overlap-inputs)).
- **Held cards:** the holder's launcher checks `HOLD` at every forwarding poll (`wait_poll_seconds`) and before each prompt; agent commands check it from their live reads (`on_hold`). On `HOLD` the launcher sends the suspension request (commit the work in progress and `yield`, [agents T§5.6](workflowagents_spec_technical.md#56-suspension)); a `waitinguser` holder is released as in [agents T§5.6](workflowagents_spec_technical.md#56-suspension): on a question card or a task card with a clean worktree the launcher releases it directly (detaching the clean worktree, clearing the holder and removing the prefix); on a task card with a dirty worktree it receives the suspension request (`commit WIP and kankan yield`) so uncommitted work is saved on the card branch, with the `inactivity` fallback. `yield` leaves the card in its list and records `cause=hold` when the launcher requested suspension for `HOLD`. Other reasons are covered by [skills T§5.2](workflowskills_spec_technical.md#52-commands).
- **During a usage limit:** the request is written to the instance state (`suspend_requested`) and sent after the limit ([agents T§5.8](workflowagents_spec_technical.md#58-usage-limits)); for Codex, Devin and Antigravity kankan types it at the reset ([auto-resume T§6](auto-resume_spec_technical.md#6-suspension-at-the-reset)).
- **Before merging:** `integrate` checks `HOLD` under the project lock ([§10.4](#104-integrate)).
- **After integration:** convergence of a record with `merge` set whose card got `HOLD` before reaching `Done`: the card still goes to `Done` top with the comment "HOLD arrived after integration into `<branch>`; to undo: `git revert -m 1 <merge>`" (op-id `holdlate-<merge>`).
- **Removed:** the card is eligible again at the next poll; on a normalized card, [§6](#6-normalization) applies.

### 19.2 Convergence

**Implements F§13.1, ops F§8.** Reused: `cards.converge`, `cards._settled`, `cards.delete_card_ref`, `cards.delete_integrated_ref`, `cards._hold_after_integration`, run by each launcher for its own card at every poll, by the dispatcher for every record at every poll, and by `reconcile --fix`. For each record, from a max-age snapshot, re-checked live under the project lock before acting:
- **Who converges.** A held record is converged by its holder's launcher; the dispatcher converges unheld records and records whose holder is not alive, so it never races an agent command finishing its own transition.
- **Pending move** (`target_list` set): the card is in `from_list` → retry the move, then the pending comment (count failures in the actor's state; at `CONVERGENCE_FAILURE_LIMIT` = 3, `Error` and no task); in `target_list` → post the pending comment, then `confirm_move`; elsewhere → the user moved it: treat as below and drop the pending move (the pending comment is still posted).
- **Held card moved by the user** (list ≠ record's list and no pending move), archived or deleted (live read 404, `closed`): the holder's launcher sends the suspension request when work must be committed; a `waitinguser` holder is released directly on a question card or a task card with a clean worktree, and receives that request when its worktree is dirty ([agents T§5.6](workflowagents_spec_technical.md#56-suspension)). The record follows the new list: a phase list or `Normalization` → `stage` updated, card queued there; `Done` → closed without integration: kankan labels removed, record deleted; `Blocked` → `stage=blocked`; any other list, archived, deleted, or another board → out of the workflow: record deleted (branch kept), attachments directory deleted, files freed. The prefix is removed by the releasing launcher.
- **Unheld card moved by the user:** the same record update, without suspension.
- **An integrated card moved back:** a record that follows a move to a list other than `Done` loses `merge` and `tested`: the integration is over, and the card is integrated again when it comes back to `Integration` ([§10.4](#104-integrate)).
- Convergence never moves a card back: a user's move prevails.

### 19.3 Resuming

A launcher activating a card it already held (restart, recovery) keeps the worktree as it is: when the worktree is on the card branch, nothing is checked out; when it is dirty and on another branch, the activation fails with `needs_reconciliation` and `Error` (cause `worktree`, the comment naming the worktree's branch and files): the card keeps its holder, the agent gets no prompt, and the launcher checks the worktree again only when a board member removes that `Error` (a clean worktree then gets the card branch and the prompt). A dirty worktree of an instance without a card is the instance's block, not the card's ([agents T§5.9](workflowagents_spec_technical.md#59-unrecognized-screens)): the instance takes no card until the worktree is clean, an assignment made meanwhile goes back with `release_unsent` with nothing on the card, and alert A8 names the files. When resuming a card whose instance was `waitinguser` (`ask`, `fail`, `approve_A`, `approve_revised_plan`), the launcher first checks whether a new board-member comment or approval tick arrived; if not, it re-enters `waiting_human` (`waitinguser`) without re-prompting the agent (matching [§11.7](#117-restarts)). The task's `resumed` is true and `dirty_files` lists the uncommitted files ([skills T§6](workflowskills_spec_technical.md#6-the-task)). A held Antigravity card stalled by its quota gets the replayed prompt only after the reset ([agy-quota-resume T§2](agy-quota-resume_spec_technical.md#2-state-and-restart)).

## 20. Communication through Trello

### 20.1 Members and mentions

**Implements F§14.1** and [card-members T](card-members_spec_technical.md). Reused: `notify.py`. `ensure_members(card, always=False)`: with `add_card_members` off and `always` false it returns at once, without a Trello request. Otherwise, when the card has no card members and Trello's member history of the card (`card_member_history`, actions `addMemberToCard`/`removeMemberFromCard`) shows none ever except kankan's account, it adds the board's admins and normal members other than kankan's account (`board_members`, `memberType` `admin`/`normal`). Called before the first comment at these moments: first analyst assignment, first assignment of a card that skipped analysis, invalid headings report and normalization; and with `always` for the `Alerts` card (when `settings_setup` creates it and once per open `Alerts` card in `boardsettings.ensure_alerts_members`, recorded in `members_done`; `alerts.post` adds the same people itself to a card it creates). No other card of the `kankan` list is given card members. `mention(card)`: for a card that never had card members, whatever the setting, the card's creator (`card_creator`), or the board's admins other than kankan when kankan created the card or the creator is unknown. `with_mention(card, text, room=None)` appends it as a paragraph of its own, cutting the text, never the mention, to fit `room`. It serves every notifying comment of F§14.1 that has no mention of its own; `labels.set_label` applies it to the comment that goes with a label unless the caller passes `mention=False` because its text already has one.

### 20.2 Comments

**Implements F§14.2.** Every comment text is in `messages.py`, starts with `kankan:`, with `kankan alert:` for alerts, or with the instance name for `note`, and ends with the op-id marker ([§2](#2-trello-access)). Texts longer than 16 384 characters are truncated with "… (truncated)" except answers and handoffs, which are split ([§11.4](#114-answers-and-long-answers)). The claim comment: `kankan: <instance> started <verb> this card on branch `<branch>`, with <harness> `<model display>`/`<effort>`` followed, when the phase's effective skills are overridden or extended, by "(skills: kankan-review overridden, kankan-workflow extended)" ([skills T§3](workflowskills_spec_technical.md#3-effective-skills)).

### 20.3 Forwarding comments

**Implements F§14.3, agents F§6 (delivery to waiting instances).** Reused: `forward.py`, `notify.answers`. The launcher of a `waitinguser` instance polls its card's new comments every `wait_poll_seconds` through the board reader's board-wide comment log (`new_comments(card, after, max_age)`), with its cursor (`comment_cursor`, the date of the newest comment seen) in its state. Inputs are comments by board members other than kankan's account without a kankan marker, and attachments they added (those dated after `attachment_cursor`, which starts at the comment cursor, since the comment log's cursor moves only with comments). Edited comments (`updateComment` actions) are not new. When inputs exist and the screen is ready, the launcher pastes them as one prompt ("New comments on the card: …" with author, date and text; attachments as name and local path after download), confirms delivery ([agents T§5.5](workflowagents_spec_technical.md#55-writes-and-confirmed-delivery)), advances the two stored cursors and comments "kankan: forwarded to the agent" (op-id `fwd-<task>-<newest comment id>`), clears the `Answer needed`/`Error` its question or failure set, and becomes `working`. A restart retries a pending forward for the same assignment with the same acknowledgement ID. If the launcher stopped before it could record confirmation, the input may be pasted again. Comments arriving while working are kept (cursor not advanced) and delivered at the next wait. When the screen shows the agent working while the instance is `waitinguser` (the user typed in tmux), the launcher clears the label and becomes `working`.

### 20.4 The cache note

**Implements F§14.4.** The comment that makes an instance wait (`ask`, `fail`, an approval request, the last part of an answer) ends with `Prompt cache expires at HH:MM (<TZ>).` (exact expiry) or `Prompt cache may expire at HH:MM (<TZ>).` (estimated). The expiry is computed when the comment is written ([agents T§5.7](workflowagents_spec_technical.md#57-prompt-cache)): for an `estimated` harness (or `exact` with no reading yet), a comment posted mid-turn by an agent command (`ask`, `fail`, `done --spec/--technical/--plan`, `done --plan`, `answer`) computes the estimate as `now + lifetime_minutes`, since the current turn has not ended yet, while the launcher uses `turn_ended_at + lifetime_minutes` once the turn ends for harness-prompt comments, title prefixes and `status`. The time is shown in the machine's local time and `<TZ>` is the IANA name from `/etc/timezone`, `timedatectl show -p Timezone --value` or the `TZ` variable, falling back to the abbreviation of `time.strftime('%Z')`.

## 21. Test strategy

**Implements F§15.** Reused: the pytest suite with the fake Trello server (`tests/fakes/fake_trello.py`) and the fake agent (`tests/fakes/fake_agent.py`), fault points (`faults.point`) for crash tests, and the parallel run (`pytest -n 16 --dist worksteal`).
- **Unit tests:** checklist option reading and defaults, eligibility order, normalization steps and stays, analysis step machine (every form of `done` at every step), affected-files parsing, glob intersection (including `**` against `**`, classes, `src/*/api.py` against `src/auth/*.py`), verification policy table, merge-request validation, `integration:` label validity, context computation, title prefixes and `plain_title`, heading parsing (every example of F§11 and F§15 test 22).
- **Integration tests** with a real Git repository and the fake Trello: acceptance scenarios are indexed in [`tests/test_acceptance_index.py`](../tests/test_acceptance_index.py). Process journeys use a scripted fake harness that runs agent commands.
- **Crash tests:** a fault point at every step of a transition, an assignment, an activation, `integrate` (before and after the transaction), the block journal, answer posting and control card ticks; each test kills the process at the point and checks that the next cycle reaches a consistent state with no card held twice (ops F§10 test 16).
- **Live tests** against a real Trello board and real harnesses, run by hand before a release (the [developer manual's live release checklist](../docs/developer-manual.md#35-live-run-with-real-agents)).
