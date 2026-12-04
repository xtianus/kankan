# kankan — technical specification

**Companion:** [`spec_functional.md`](spec_functional.md) — the behaviour this file implements; read it first.
**Related documents:** [`kanban_requirements.md`](kanban_requirements.md) (requirements for backends other than Trello)

**Split rule.** The functional file describes what users and agents observe; this file describes how kankan implements it: modules, local files, refs, locks, processes, protocols and test strategy.

**Numbering.** Chapters 1–20 share one numbering across both files: a number missing here lives in the other file. Each chapter from 21 on describes one feature and appears in both files under the same number and title; its sections are numbered separately in each file, so a reference to them names the file (functional §21.2, technical §21.2). Chapters 30 and 31 are specified but not implemented: their changes to the other chapters are stated in them and apply only once they are implemented.

## 3. Principles

1. **Git decides ownership.** A card belongs to whoever its ref names; every change of ownership is a conditional ref operation.
2. **Trello expresses human intent.** The user communicates through labels and comments. Their changes to the list of an in-progress card are honoured on a *best effort* basis ([14.5](spec_functional.md#145-precedence-of-human-changes)).
3. **Git first, then Trello.** Every transition first records the new phase in the card's ref, then moves the card. An intermediate state is never eligible for other agents and is completed by convergence ([10.4](#104-convergence)).
4. **Conditional atomic operations.** Creations, releases, phase changes and advancing the integration branch use compare-and-swap; when several refs are involved, a single Git transaction.
5. **Short, serialized critical sections.** Changes to a project's workflow happen under a project lock held for a few seconds.
6. **Stable identifiers.** Cards, lists and labels are recognized by ID, never by name or position. The one exception is the setting cards, recognized by their title inside the `kankan` list, which is recognized by ID ([§21.2](#212-board-settings)).
7. **A single write channel.** Agents and the user change workflow state through the kankan CLI.
8. **Fail closed.** An ambiguous state stops work on that card and reports it.
9. **No silent theft.** A seat is recovered automatically only with proof from the kernel that its holder is dead; every recovery is logged.
10. **kankan decides what to do, the agent decides how.**
11. **Reads state their freshness.** Every Trello read goes through the board reader and says how old its data may be; every step under the project lock that changes Trello or a ref reads the data it acts on live (convergence may find candidates in an older snapshot, [§28.8](#288-callers-and-their-freshness)).

## 5. Architecture

### 5.2 Local state

| Item | Location |
|---|---|
| Seat refs | `refs/agent-seats/<seat>` |
| Card refs | `refs/agent-cards/<card-id>` |
| Project configuration | `<gcd>/kankan/config.json` (seat entries may carry `removing`, `"graceful"` or `"immediate"`, and `remove_error`, [§27.4](#274-immediate-removal)) |
| Adapters (project override) | `<gcd>/kankan/agents.json` |
| Project lock | `<gcd>/kankan/project.lock` |
| Start lock of `kankan up` | `<gcd>/kankan/up.lock` |
| Q&A lifecycle lock | `<gcd>/kankan/qa-lifecycle.lock` ([§22.2](#222-configuration-and-seat)) |
| Reconcile memory (mismatches already seen, for the "more than one cycle" rule) | `<gcd>/kankan/reconcile.json` |
| Snapshot of an interrupted `block` | `<gcd>/kankan/blocks/<shortLink>/` ([12.4](spec_functional.md#124-unresolvable-conflicts-and-block)) |
| Agents' `kankan` wrapper | `<gcd>/kankan/bin/` ([15.5](spec_functional.md#155-kankan-doctor---no-fix---offline)) |
| Seat liveness lock | `<gcd>/kankan/seats/<seat>.lock` |
| Seat state | `<gcd>/kankan/seats/<seat>.state.json` (current task, signals, label causes, comment cursor, test verifications, stop request, model and effort of the running agent, planned agent restart; for a Q&A seat the current turn token) |
| Seat process data | `<gcd>/kankan/seats/<seat>.proc.json` |
| Audit log | `<gcd>/kankan/log.jsonl` |
| Downloaded card attachments | `<gcd>/kankan/attachments/<shortLink>/<attachment-id>/<file name>` ([13.3](spec_functional.md#133-card-attachments)) |
| Seat worktrees | `~/coding/.kankan/<project>/<seat>` (configurable root), Q&A seats included (`<type>-qa`, `<type>-qa2`, …) |
| Worktrees of blocked cards | `~/coding/.kankan/<project>/blocked-<shortLink>` |
| Board settings state | `<gcd>/kankan/board-settings.json` ([§21.2](#212-board-settings)) |
| Settings construction lock | `<gcd>/kankan/settings-construction.lock` ([§21.3](#213-model-and-effort)) |
| Feedback record of invalid agent headings | `<gcd>/kankan/card-sections.json` ([§23.3](#233-check-at-claim)) |
| Q&A record | `<gcd>/kankan/qa.json` ([§22.2](#222-configuration-and-seat)) |
| Q&A conversations | `<gcd>/kankan/qa/<conversation>/` ([§22.5](#225-conversation-record-and-delivery)) |
| Q&A cache readings | `<gcd>/kankan/seats/<seat>.cache.json` ([§29.3](#293-prompt-cache-readings)) |
| Q&A answer record | `<gcd>/kankan/qa-answered.json` ([§29.5](#295-routing-round)) |
| Q&A title prefixes | `<gcd>/kankan/title-prefixes.json` ([§29.8](#298-title-prefixes)) |
| Q&A pool lock | `<gcd>/kankan/qa-pool.lock` ([§29.4](#294-roles-and-offers)) |
| Q&A answer-record lock | `<gcd>/kankan/qa-answered.lock` ([§29.4](#294-roles-and-offers)) |
| Q&A pool stopping mark | `<gcd>/kankan/qa-pool.json` ([§29.9](#299-stop-start-and-type-change)) |
| Stop record | `<gcd>/kankan/stopped.json` ([§24.3](#243-stop-record)) |
| Board cache | `<gcd>/kankan/board-cache/` ([§28.6](#286-storage)) |
| Board cache write marks and locks | `<gcd>/kankan/board-marks.json`, `<gcd>/kankan/board-<kind>.fetch.lock`, `<gcd>/kankan/board-store.lock` ([§28.5](#285-locks-and-fetching), [§28.6](#286-storage)) |
| Adapters (user override) and seeds | `~/.config/kankan/agents.json` |
| Seed writes lock | `~/.config/kankan/agents.json.lock` ([§21.3](#213-model-and-effort)) |
| Model check results | `~/.cache/kankan/model-checks.json` ([§21.3](#213-model-and-effort)) |
| Codex model catalog (per CLI version) | `~/.cache/kankan/codex-models.json` ([§21.3](#213-model-and-effort)) |
| Credentials | [6.2](spec_functional.md#62-credentials) |

`<gcd>` is `git rev-parse --git-common-dir`: shared by all worktrees, never committed. The `refs/agent-*` refs are not under `refs/heads` or `refs/tags`, so ordinary push and fetch do not transfer them. Lock files are never deleted or replaced. JSON state files are written to a temporary file and renamed atomically. `kankan destroy` removes everything listed here except the lock files, the credentials, the user's `agents.json` and `~/.cache/kankan/` ([§26](#26-destroy)).

The worktree root is a hidden directory: it does not show up in menus listing the folders of `~/coding`, and it does not nest worktrees inside the project (agents would read the main project's instructions as those of a parent directory).

### 5.3 Components

kankan is a Python 3 package that uses **only the standard library** (pytest for development only).

| Module | Responsibility |
|---|---|
| `config` | Project configuration, credentials, `.properties` files, project lock. |
| `trello` | REST client: retries, read-after-write, error classification, rate limits. Isolates Trello from the rest (see [`kanban_requirements.md`](kanban_requirements.md)); its reads are called only by `boardreader`, its writes report their effects to it. |
| `boardreader` | The only reader of Trello: freshness, cache, write marks, fetch sharing, comment log ([§28](#28-board-reader)). |
| `refstore` | The only module that reads and writes kankan refs: conditional operations and multi-ref transactions. |
| `seats` | Seats: creation, occupation, flock, liveness, recovery, removal, process data. |
| `cards` | Card ref phases and transitions, convergence. |
| `workflow` | Task choice, eligibility, dependencies, `HOLD` rules. |
| `integrate` | `sync`, `verify`, `integrate`, worktrees of blocked cards. |
| `adapters` | Per-agent-type adapters and screen classification. |
| `launcher` | Supervisor, launcher and its state machine, tmux, pane writes, comment forwarding. |
| `agentcmds` | Agent commands ([16.2](spec_functional.md#162-agent-commands)): `task`, `note`, `done`, `ask`, `fail`, `yield`. |
| `notify` | Who is mentioned and whose comments are forwarded ([14.2](spec_functional.md#142-notifications), [14.3](spec_functional.md#143-answers-through-comments)). |
| `diag` | `status`, `claims`, `reconcile`, administration commands. |
| `doctor` | Installation and project checks, the preflight of `agent` and `up`. |
| `attachments` | Card attachments as task inputs ([13.3](spec_functional.md#133-card-attachments)): classification, download, local copies. |
| `boardconfig` | Board settings ([§21.2](#212-board-settings)): settings schema, evaluation of the setting cards, effective values. |
| `cardsections` | Agent sections of card descriptions ([§23.2](#232-parsing)). |
| `qa` | Q&A conversation policy: claim, conversation end, conversation record, delivery, answer chunking and pending operations, handoff ([§22](#22-questions-qa)). |
| `qapool` | Q&A pool: cache expiry, routing, offers, opening and closing agents, answer record, title prefixes ([§29](#29-qa-agent-pool)). |
| `stopall` | `kankan stop` and `kankan start` ([§24](#24-stop-all-and-start)). |
| `seatremove` | `kankan seat remove` ([§27](#27-seat-commands)). |
| `destroy` | `kankan destroy` ([§26](#26-destroy)). |
| `cli` | Commands, text and JSON output, exit codes. |

The [`kankan-workflow`](../kankan/skills/kankan-workflow/SKILL.md) skill explains how to carry out an assigned task. The work cycle belongs to the launcher.

Package data includes the `kankan/skills/` tree. `skill_install` discovers each immediate subdirectory with a `SKILL.md` and links the directory by name into each agent's skills directory. `doctor` checks these same source and destination pairs. Preflight creates missing links for the selected agent types. Installation and `doctor` repair remove the old `kankan` symlink only when it points to this package's former `kankan/skill` directory and the replacement points to `kankan-workflow`.

## 6. Setup

### 6.2 Credentials

**Writing the credentials file:** kankan never rewrites the file from scratch. It keeps comments, order and foreign keys, updates its own keys in place and appends missing ones at the end, writes to a temporary file with the same permissions and owner and renames it atomically. It warns if the file is readable by other users. Credentials never appear in logs, comments or output.

The takeover check of `init --takeover` is described in [§25.3](#253-takeover-check). The workflow lists of seats being removed are not required by the check of the workflow lists ([§27.4](#274-immediate-removal)).

## 7. Seats

### 7.3 Occupation

**Invariant:** if a seat's ref exists, its flock is held by the holder or the holder is dead.

The launcher, under the project lock:
1. tries the seat's exclusive **non-blocking** `flock`; if it fails, the seat is alive and it moves on to the next one;
2. if the seat's ref does not exist, creates it;
3. if it exists (flock free: holder dead or dying), applies recovery ([7.5](#75-liveness-and-automatic-recovery)).

A seat being removed (`removing`) is occupied only with `--seat` (by `up` to finish its cards); occupying without creation never re-creates a seat that was removed ([§27](#27-seat-commands)).

Release: conditional deletion of the ref, then release of the flock. The flock descriptor is opened as non-inheritable, so no child process keeps it.

Every agent command (with `KANKAN_SEAT` and `KANKAN_SESSION` in the environment) checks that the seat's ref names its own session; otherwise it answers `not_owner`.

### 7.4 Identity and process data

- The **seat blob** contains only the identity: seat, type, session token, date. It is written at occupation and never changes.
- The **`<seat>.proc.json`** file contains PID and start time of supervisor, launcher and agent, the terminal session ID of the pane and the `boot_id`. The launcher updates it when it starts or restarts the agent. It decides nothing: it serves recovery (which processes to terminate) and diagnostics.

### 7.5 Liveness and automatic recovery

A seat with a free flock is recovered as follows:
1. if the `boot_id` has changed, all recorded processes are dead;
2. otherwise kankan terminates the remaining processes of the recorded terminal session (`SIGTERM`, then `SIGKILL`) and checks that none remains; if any survives, the seat is **unavailable** and is reported;
3. replaces the seat's ref conditionally, records the recovery in the log and with a comment on the cards held by the seat.

The remaining processes are orphans of a dead agent and could still write to the worktree: terminating them is necessary before reusing it. Documented limit: daemons that deliberately detach from the session (e.g. the Gradle daemon) escape this control; they normally do not write to the sources.

Cards belong to the seat, so the new session inherits the work. A seat that is alive but stuck is never recovered automatically: it requires `kankan seat recover <seat> [--kill]` ([15.4](spec_functional.md#154-administration-commands)). An agent stopped by a usage limit is alive.

## 8. Processes and launcher

kankan starts its own processes (the supervisor from `kankan agent`/`up`, the launcher from the supervisor, the agents' `kankan` wrapper and the autostart unit's `kankan up`) with its own interpreter and `build.command()`: `python -c` with a bootstrap that removes the current directory from `sys.path` before importing kankan, the effect of `-P` (Python 3.11+). `python -m kankan` would import a `kankan/` package of the working directory, and these processes run in the repository or a seat worktree: in kankan's own repository the launchers would run the checkout and the agent commands their worktree's copy. The launcher writes into `kankan-agent.json` the hash of its package files (`build.code_id()`), its version and its package directory; an agent command with another hash refuses with `config_error`, naming both versions and directories, and both hashes when the versions are equal. Autostart units written before 0.1.7 run `-m kankan up`: `stop`/`start` and `doctor` read both forms, and `doctor` rewrites such a generated unit keeping its `PATH`.

### 8.2 Supervisor

Starts the launcher as a child. If the launcher terminates abnormally, it writes a message in the pane, waits with increasing delays and starts a new one in the same pane, up to a maximum number of restarts; beyond that, it stops leaving the error visible. If the launcher terminates normally (agent exited, stop request), the supervisor terminates too and the tmux session closes. The new launcher recovers the seat and resumes work with convergence.

### 8.3 Launcher startup

1. Checks configuration and the board↔registry binding; warns if the integration branch is checked out in any worktree.
2. Occupies the seat ([7.3](#73-occupation)) and creates the worktree if missing.
3. Renames the tmux session to `ai-<project>-<seat>`: the `ai-` prefix and the agent among the pane's descendants make the session visible to `airesumer.sh`.
4. Starts the agent (the adapter's command, plus the model and effort arguments of [§21.3](#213-model-and-effort)) as a child, in the worktree, with `KANKAN_SEAT`, `KANKAN_SESSION`, `KANKAN_PROJECT` in the environment. In the child, before starting the agent: sets `PDEATHSIG` and checks that the parent is still the launcher, otherwise exits immediately.
5. The agent stays in the launcher's session and process group and keeps control of the pane's terminal. The launcher ignores `Ctrl-C` and `Ctrl-Z` and never reads the keyboard.
6. Handles the trust window ([8.6](#86-pane-observation-and-writes)) and waits for the agent to be ready.

A launcher clears a stale stop request before it publishes `starting`, so a stop requested once the seat shows `starting` is kept ([§24.6](#246-supporting-code)).

When the agent exits, the launcher terminates the remaining processes in the pane session, releases the seat and exits normally. The cards stay with the seat. The exception is a planned restart recorded in the seat state ([§21.3](#213-model-and-effort)): the exit is expected and the launcher starts the agent again. The launcher of a seat being removed completes the removal after releasing the seat ([§27.5](#275-graceful-removal)).

### 8.4 State machine

| State | What it does | Inactivity check |
|---|---|---|
| `starting` | Agent startup, trust window, waiting for the "ready" state | no |
| `idle` | Convergence, task choice, waiting at intervals (default 1 min) | no |
| `working` | Task assigned | yes |
| `waiting_human` | After `ask`/`fail`: comment forwarding | no |
| `limited` | Usage limit: `Resume` label | no |
| `suspending` | Suspension request sent, waiting for `yield` | yes, longer threshold |
| `closing` | Signal received: convergence, waiting for the pane to be idle | no |
| `stopping` | After a stop request: exits at the end of the task | — |
| `qa_waiting` | Q&A seat after `answer`, `fail` or an inactivity `Error`: follow-up polling ([§22.4](#224-launcher)) | no |

In `idle`, with no work, the launcher does not involve the agent and spends no tokens. After a configurable inactivity time (`idle_exit_minutes`, default: never) it ends the session. A work seat being removed chooses only its own work, ignores `idle_exit_minutes` while it has work and exits when it has none, also from `limited` ([§27.5](#275-graceful-removal)).

### 8.5 Cycle and signals

1. **Convergence** ([10.4](#104-convergence)) and check of the board↔registry binding. The cycle's first board read accepts data as old as `poll_seconds`; every check under the project lock reads live, and convergence reads live each card it changes ([§28.8](#288-callers-and-their-freshness)). On each board read the launcher also performs the pending feedback of invalid agent headings and clears the `Error` kankan set for them on cards now valid or no longer claimable, from the project-level record `card-sections.json` ([§23.3](#233-check-at-claim)).
2. **Task choice** ([chapter 9](spec_functional.md#9-task-choice)) and preparation before involving the agent: ref transition, verified move, branch and worktree ([chapter 11](spec_functional.md#11-branches-and-worktrees)).
3. **Assignment:** if the task's role needs another model or effort than the running agent's, the launcher first restarts the agent ([§21.3](#213-model-and-effort)). Then it generates a task ID, saves it in the seat state, sends the adapter's new-conversation command (defaults: `/clear` for Claude Code, `/new` for Codex, whose location dialog is a known dialog answered by keeping the seat worktree) and a one-line prompt, for example `Run the current kankan task (kankan-workflow skill).` The agent reads the details with `kankan task --json`.
4. **Execution:** the agent closes the task with a signal ([13.2](spec_functional.md#132-signals)). Agent commands act only on the current task, and the signal written into the seat state carries the task ID; a signal with a different ID is ignored.
5. **Closing:** convergence, waiting for the pane to be idle, back to step 1.

On a Q&A seat a task is a conversation: `answer` and `fail` end a turn and not the task; follow-ups start new turns, each with its own token, in the same agent conversation ([§22.4](#224-launcher)).

`kankan seat stop <seat>` records a stop request: the launcher exits after the current task (even if the request arrives in `limited`). `kankan stop --graceful` may re-assert the request while it waits, after a launcher restarted by its supervisor cleared it at start ([§24.4](#244-stop-sequence)).

If in `waiting_human` the agent, after stopping ("ready"), goes back to "working" without the launcher having forwarded anything, the user answered from tmux (the "working" right after `ask` is the agent finishing its own turn and does not count): the launcher removes the label set by `ask`/`fail` and comments "resumed". In `waiting_human`, comment forwarding sets `comment_cursor` to the completeness point of every comment read, also when no comment arrived ([§28.7](#287-comment-log)).

### 8.6 Pane observation and writes

The launcher periodically reads the screen (`tmux capture-pane`), considers only the **last lines** (default 30) and classifies them with the adapter. Precedence:
1. **known dialogs with an automatic answer** (e.g. Codex's model-switch prompt);
2. **usage limit** → state `limited`, label `Resume YYYY-MM-DD hh:mm` on the current card. kankan reads the resume time from the last limit message in the screen tail, using the matching line and up to seven lines after it. It interprets the time in the message's time zone or the server's if none is stated. A time that has already passed means the next day. While the seat remains `limited`, a different resume time in the message replaces the card's `Resume` label;
3. **working** → the agent is working; leaves `limited` and removes the `Resume` label from the card;
4. **ready** → the agent is waiting for input;
5. **unknown** → no writes; if it persists in `working`, `Error` with a comment.

In `working`, if the screen is "ready" with no signal for N minutes (configurable), the launcher sets `Error` with the comment "agent stopped without a signal" and a mention.

**Trust window:** answered automatically only if the real path of the worktree (symlinks resolved) is under the kankan root; otherwise a warning in the log and waiting for the user to answer.

**Pane write rules:**
- the launcher writes only in the "ready" state, or to queue a message (suspension, forwarding), and never `Esc` or other interrupt keys;
- if a tmux client is attached with recent keyboard activity, the write is postponed until N seconds of inactivity have passed;
- every text is sent through a uniquely named tmux buffer (`load-buffer` + `paste-buffer`, buffer deleted after use), so multi-line texts arrive whole and do not interleave.

### 8.7 Adapters

An adapter per agent type defines: start command, the **full-access** arguments that command must contain (agents run without permission prompts or sandbox: they need git, the network and Trello; defaults `claude --dangerously-skip-permissions` and `codex --dangerously-bypass-approvals-and-sandbox`; `agent`, `up` and `doctor` refuse a command without them), an optional login check command (exit 0 = logged in; used by `doctor`), new-conversation command, exit command and its timeout, submit key, the lists of models and efforts with the arguments that select them and the seeds per role ([§21.3](#213-model-and-effort)), `prompt_cache`, how the agent type's cache expiry is known (`exact` with a reporter, or `estimated`) and the lifetime used for estimates ([§29.2](#292-seats-and-configuration)), and groups of indicators — *ready*, *working*, *limit* (with the patterns to derive the resume time), *trust* (with the answer), *known dialogs* (with the answer). Each group is a list of regular expressions applied case-insensitively to the text stripped of colour codes; one match is enough, except for groups marked "all" (e.g. dialogs recognizable only by several texts together). The adapter type `all` is reserved (it is a target of card instructions, [§23](#23-card-instructions)) and refused with `config_error`.

The defaults ship with kankan and start from the patterns of `airesumer.sh`. They are overridden, only for the parts that change, in `~/.config/kankan/agents.json` (user) and `<gcd>/kankan/agents.json` (project).

`kankan adapter check <seat>` shows the current classification of that seat's screen and which expression fired; it also accepts a file with a saved screen.

## 10. Card refs

### 10.1 Primitives (`refstore`)

| Operation | Mechanism |
|---|---|
| Creation | `update-ref` with a null previous value. If it fails, read back: if the ref points to one's own blob the previous attempt had succeeded, otherwise `already_claimed`. |
| Change / deletion | `update-ref` with the expected value: succeeds only if the ref still points to the expected blob. |
| Transaction | `git update-ref --stdin` with `start`, `verify`, `update`/`create`/`delete`, `commit`: all operations or none. |

Every card transition is a transaction that includes `verify` of the ref of one's own seat, so a command started before a recovery or an administrative action can no longer change anything.

Inputs validated before reaching Git: card ID `^[0-9a-f]{24}$`, shortLink `^[A-Za-z0-9]{8}$`, seat `^[a-z]+-([0-9]+|qa([2-9]|[1-9][0-9]+)?)$`.

### 10.2 Metadata blobs

Every ref points to an immutable JSON blob (`git hash-object -w`) containing a random value: its ID is unique and acts as a signature. Example of a card ref:

```json
{"schema":1,"phase":"impl","card":"65a1…e3","short":"Ab12Cd34","owner":"claude-1",
 "session":"9f2c…","implementer":"claude-1","implementer_type":"claude","branch":"26kankan-Ab12Cd34",
 "target_list":"<list id>","created":"2026-11-08T15:42:10Z","nonce":"b71e…"}
```

Phase-specific fields: in `integrated` the merge hash and the tested hash; in `parked` the cause (`yield`, `block`, user move, `handoff`, `seat_removed`). Phase `qa` has `conversation` and `covered`; a `parked` ref with `cause: handoff` and the `impl` ref claimed from it have `handoff` (comment IDs); a `parked` ref may have `pos: bottom` ([§22.3](#223-card-ref-phase-qa)). The `session` field is historical: current ownership is given by `owner` plus the seat's ref. After the ref is deleted the blob becomes unreachable and `git gc` removes it; history lives in `log.jsonl` and in Trello comments.

### 10.3 Phases and transitions

| Transition | Phase | Holder | Destination Trello list |
|---|---|---|---|
| Implementation claim | none/`parked` → `impl` | seat | own `In Progress` (at the top) |
| Implementation `done` | `impl` → `implemented` | none | own `Implemented`, or another seat's while the seat is being removed ([§27.3](#273-implemented-destination)) |
| Review claim | `implemented`/`parked` → `review` | seat | own `Review` |
| Successful `integrate` | `review` → `integrated` | none | `Done` (after `done` or convergence) |
| Closing | `integrated` → ref deleted | — | `Done` verified |
| `yield` during implementation | `impl` → `parked` | none | `Backlog` (at the top) |
| `yield` during review | `review` → `implemented` | none | implementer's `Implemented`, or another seat's when the implementer's seat was removed ([§27.3](#273-implemented-destination)) |
| `block` | `impl`/`review` → `parked` | none | `Blocked` |
| User move ([14.6](spec_functional.md#146-cards-moved-by-the-user-safety-net)) | `impl`/`review` → `parked` | none | list where the user put the card |
| `resolve --done` | `parked` → `implemented` | none | implementer's `Implemented`, or another seat's when the implementer's seat was removed ([§27.3](#273-implemented-destination)) |

The transitions of Q&A cards are in [§22.3](#223-card-ref-phase-qa) and those of a seat removal in [§27.4.1](#2741-card-transitions); every transition to `implemented` takes its list from the same rule ([§27.3](#273-implemented-destination)).

Every transition happens under the project lock: reread of the card, Git transaction (first), Trello move and verification reread (after), comment with an anti-duplicate marker. If the move fails or the reread is ambiguous, the ref stays in the new phase and convergence will complete the move; if the anomaly persists the card gets `Error`.

### 10.4 Convergence

On every cycle, under the project lock, the launcher compares the phase of each card ref with the expected Trello list (`target_list`) and completes the missing moves:
- for phases with a holder (`impl`, `review`) only if the holding seat is its own;
- for phases without a holder (`implemented`, `integrated`, `parked`) any launcher;
- cards in phase `qa` are never moved; `parked` refs with `pos: bottom` are moved to the bottom of the target list;
- a card already in the right list counts as moved;
- in phase `integrated` with the card verified in `Done`, it deletes the ref.
- in phase `parked` without an owner and with a valid short link, it deletes the ref when a live card read under the project lock confirms the card is archived, returns HTTP 404, or identifies a different board. The configured board must also have been read successfully using a live read in the same cycle. A cached cycle snapshot can identify candidates, and the first candidate with a confirming card response triggers one live board read for the cycle. A conflicting open card in that live board snapshot prevents deletion. Refs without a valid short link stay in place to protect their attachment directories from orphan cleanup.
- in phase `parked` with its move done (no `from_list`) and the card moved by the user to another open list, it removes `target_list` from the blob (conditional on the ref's value, no move), as `release --force` leaves it: the user's move is accepted and the ref no longer counts as lagging. Not when the new list is a seat list, `Blocked` or `Done`, where a parked card is not where kankan's workflow puts it: there the mismatch stays for `reconcile` to report. `reconcile --fix` applies the same rule ([15.3](spec_functional.md#153-kankan-reconcile---fix)).

Convergence decides from the cycle's board read, which may be as old as `poll_seconds`, and reads a card live under the project lock before every step that changes Trello or a ref ([§28.8](#288-callers-and-their-freshness)). After a seat removal no ref targets an archived seat list ([§27.6](#276-completion)).

This way crashes between the Git transition and the Trello move (claim, `done`, `yield`, `block`, `integrate`) resolve themselves. Intermediate states are never eligible for other agents, because eligibility requires agreement between phase and list.

## 15. Errors and recovery

### 15.1 Principles

- **Trello reads:** retry with increasing delay on network errors, 5xx and 429; short network timeouts, because calls happen under the project lock.
- **Shared reads:** a read with a maximum age may be answered by another process's request; a live read never waits for another process ([§28.5](#285-locks-and-fetching)).
- **Trello writes:** after a timeout, read back before retrying; comments contain a marker with the operation ID.
- **Intermediate Git/Trello state:** resolved by convergence ([10.4](#104-convergence)).
- **Unexpected Git errors:** fail closed, `Error`, comment.

`reconcile`: the check of old labels also reads `card-sections.json` ([§23.3](#233-check-at-claim)); stranded cards are a certain case of `reconcile --fix` ([§25.4](#254-reconcile)). An ownerless `parked` ref of a card confirmed archived, deleted or moved to another board is another. After a successful live board read, `reconcile --fix` rereads the card live under the project lock and applies the same deletion rule as convergence, whatever the ref's `target_list` and `from_list`. In both paths `cards.delete_card_ref` checks the ref's value and cleans up its attachments and Q&A conversation directory after a successful deletion. HTTP 400, 401 and 403 and network failures cannot confirm a deletion. The `qa.json` record follows its own cleanup rules ([§22.2](#222-configuration-and-seat)).

## 16. CLI

### 16.3 Internal commands

`supervisor`, `launcher`: started by `agent`/`up`, hidden from help. `tick --seat <seat>`: one launcher iteration on the seat without an agent, for tests and debugging; the seat stays occupied by the printed session, so agent commands can be run with `KANKAN_SEAT`/`KANKAN_SESSION`. `statusline`: Claude Code's status line command for Q&A agents; records the cache expiry and shows the user's own status line ([§29.3](#293-prompt-cache-readings)).

The top-level parser handles `--version` through argparse before command dispatch. Setuptools reads the distribution version from [`kankan/VERSION`](../kankan/VERSION) and includes the file in the distribution; the package reads the same resource for `__version__`. Maintainers bump the file in the same commit as an installable change.

The user commands added by the features are described in their chapters: `stop` and `start` ([§24](#24-stop-all-and-start)), `destroy` ([§26](#26-destroy)), `seat start`, `seat stop` and `seat remove` ([§27.2](#272-cli)).

## 17. Security

- Credentials only in the sources of [6.2](spec_functional.md#62-credentials), never in configuration, logs, comments, blobs or output.
- Write access to the clone limited to the user running the agents; whoever can write the refs can bypass the protocol.
- Blobs contain hostname, user and paths: the refs must not be published (`pre-push` hook, `purge-remote`).
- The seat file `kankan-agent.json` (seat and session) lives in the worktree's Git directory, writable only by the user; a process left over in the seat worktree could use the current session, so seat recovery kills the recorded processes before the worktree is reused.
- Only `integrate` pushes the integration branch: the `pre-push` hook refuses other pushes to it from the kankan clone.
- Inputs validated before reaching Git or the shell; no Trello text interpolated into shell commands. Model and effort reach the agent's command line only as items of the adapter's own lists, or as the last valid value after the adapter dropped it and only once the model check passed, always as separate arguments without a shell ([§21.3](#213-model-and-effort)). The model check runs in empty temporary directories with only symlinks to the agent's credential files; its output is stored without credentials.
- Text forwarded to the agent comes only from board members other than kankan's own account: board membership decides who can instruct the agents. The same rule applies to card attachments ([13.3](spec_functional.md#133-card-attachments)).
- Agent sections of a card's description ([functional §23.2](spec_functional.md#232-agent-sections)) are given only to the agents they name, and only through `kankan task --json`.
- Board settings ([§21.2](#212-board-settings)) can be changed by anyone who can edit the board: they accept only values from a fixed set or bounded numbers, are never interpolated into a shell command, and never name a command or a path.
- Attachment downloads send the credential only to the Trello API host, in a header, never on a redirect to another host; downloaded file names are sanitized and stay inside the card's attachment directory.
- Automatic answer to the trust window limited to worktrees under the kankan root (real path).
- Agents run in full-access mode (no permission prompts, no sandbox): they can do anything the user running them can. Run kankan under a user and on a machine where that is acceptable.

## 18. Tests

### 18.1 Strategy

- **Unit:** `refstore`, `config`, `.properties` files, phases and transitions, convergence, task choice, dependencies, adapter classification, `boardconfig.evaluate` (valid change, invalid value, empty description, missing card, unknown name, duplicates, case-insensitive matching, reported once, A→B→A).
- **Local integration:** fake Trello server (subset of the API used, with injection of timeouts, 5xx, 429, inconsistent responses and successful writes with a late response), real Git in temporary directories, real tmux and a fake agent (a script that simulates ready, working, limit, trust, known dialogs and calls kankan according to a scenario).
- **Fault injection** at every boundary between one effect and the next (simulated crash between Git transaction and Trello move, between advancing the integration branch and `done`, during seat creation, during comment forwarding).
- **On real Trello:** tests marked `trello_live` on a dedicated test board, including creating and deleting a comment (M6).

- **Type checking** uses mypy, a dev dependency, with Python 3.10 as the target and `files = ["kankan"]` in `[tool.mypy]` in `pyproject.toml`. The default check covers the whole package and excludes `tests/`. `disallow_untyped_defs`, `disallow_incomplete_defs`, `warn_return_any`, `warn_unused_ignores` and `no_implicit_optional` apply to every package module. `.venv/bin/mypy` must exit 0 for each commit. The full pytest suite enforces this through `tests/test_typecheck.py`, which runs mypy with pytest's Python interpreter. This check also runs when the project's `kankan verify` command invokes the full suite. Keep every module under the global checks and include an error code and a reason on any `# type: ignore`.

The tests of each feature are listed in its chapter of this file: [§21.5](#215-tests), [§22.9](#229-tests), [§23.11](#2311-tests), [§26.8](#268-tests), [§27.9](#279-tests), [§28.10](#2810-tests), [§29.12](#2912-tests).

### 18.2 Test board

- Configuration outside the code and the repository, in this order: variables `KANKAN_TEST_BOARD_URL` and `KANKAN_TEST_CREDENTIALS` (path of a `.properties` file); file `~/.config/kankan/test.properties` with `kankan.test.board.url`, `kankan.trello.key`, `kankan.trello.token`.
- Without configuration the `trello_live` tests are skipped with an explicit message.
- Before any write the tests check that the board description contains the marker `kankan-test-board`; otherwise they stop.
- Each run uses a unique prefix for lists, cards and labels; at the end it deletes cards and labels and archives the lists. A cleanup option archives the leftovers of interrupted runs.
- A manual run with real agents (`tests/live/agents_e2e.py`) uses the workflow lists and labels with their real names, kept on the test board and adopted by name; it creates and deletes only its own cards (`ke-` prefix) and its own registry block.

## 20. Behaviour not yet observed

The defaults were set from observations of the real agents, recorded with their evidence in [`docs/adapter-notes.md`](../docs/adapter-notes.md); among them, the exit behaviour of Claude Code and Codex and the update of a card's `dateLastActivity` by checklist ticks made in the Trello UI, which the 10-second rule of [§21.2](#212-board-settings) relies on. These behaviours have not been observed yet; each has a configurable default or a fallback, and should be checked the first time it happens:
- the real usage-limit screens of Claude Code and Codex (the default patterns come from `airesumer.sh`; check with `kankan adapter check` and override in `agents.json` if needed);
- Codex's model-switch dialog (same origin);
- the confirmation Claude Code may show the first time it starts with `--dangerously-skip-permissions` on an account that never accepted bypass mode;
- whether Trello notifies label additions (the notification is guaranteed anyway by the comment with a mention, [14.2](spec_functional.md#142-notifications));
- the model names and efforts of Claude Code (the shipped lists are checked against each CLI's documentation and, for Codex, its `models_cache.json`);
- how stable the format of `codex debug models` and `models_cache.json` is across CLI versions (both undocumented; the fixtures of [§21.3](#213-model-and-effort) detect a change);
- what each CLI prints and returns when the model check is given a combination it rejects (a failure is any non-zero exit, so the exact text matters only for the comment);
- whether Codex's shared `app-server --managed-daemon` started by an agent of a seat becomes a child of that seat's launcher once the launcher is a subreaper, and the exact command line that `restart_keep` must match (until observed, the shipped pattern follows the command line recorded in [`docs/adapter-notes.md`](../docs/adapter-notes.md)).

- the login of each agent CLI completed from another machine ([agentlogin technical §10](agentlogin_spec_technical.md#10-tests)): the page Claude Code's sign-in shows at the end (the code to paste back), the outputs of a completed and of a refused `claude auth login` and `codex login --device-auth`, whether a running agent uses credentials another process renewed (the `login_restart` default), Claude Code's real server-side expiry messages, and the harness prompt's screen during and after its countdown (patterns and the stop rule of [agentlogin technical §7](agentlogin_spec_technical.md#7-harness-prompts)).
- whether deleting a comment removes the notification Trello sent the card's members about it (alerts, [§30.8](#308-trello-usage)): checked on 2026-11-22 only for the notification of a mention; until observed, a repeated alert on an `Alerts` card with members may leave one notification per occurrence

**Outstanding release checks.** Board settings: execution under Python 3.10. Live agents runs ([developer manual §3.5](../docs/developer-manual.md#35-live-run-with-real-agents)) still to be done for: the Q&A dialogue and the Q&A pool ([§29.12](#2912-tests)), card instructions (functional §23.9 test 11), the board reader, comments for reviewers ([`reviewcomments_spec_functional.md`](reviewcomments_spec_functional.md) §7 test 6: a block for a design objection, answered by a comment and dragged back, integrated on the next review). Destroy: the final review fixes are not yet re-run on a disposable board.

## 21. Board settings

### 21.1 Scope

Implementation of [functional §21.2](spec_functional.md#212-board-settings) (the `kankan` list and its setting cards) and [functional §21.3](spec_functional.md#213-model-and-effort) (model and effort per role).

### 21.2 Board settings

Behaviour: [functional §21.2](spec_functional.md#212-board-settings).

**Schema.** `boardconfig` holds a table of the board settings: key, kind (description value: a fixed set of values or an integer with bounds, with a default; checklist value: a builder of the expected checklists and a validator, with seeds), help text. A board setting never holds a command, a path or free text passed to a shell ([§17](#17-security)). The settings are `implementation`, `review` and `questions` ([§21.3](#213-model-and-effort)); the mechanism's tests also use a description-value setting defined only in the tests.

**List ID.** `config.json` records the `kankan` list's ID (`settings_list`) next to the workflow lists, but it is not part of `workflow_lists()`: its absence never produces `config_error`. Launchers reload the configuration on every cycle, so a list created or replaced by `doctor` is picked up without a restart.

**Reading.** The board read of every cycle (B3 in [`kanban_requirements.md`](kanban_requirements.md)) returns every open card with name, description, labels and `dateLastActivity`, and, with `checklists=all`, every checklist of the board as a top-level array (each with `idCard`) with its items, their `state` (`complete`/`incomplete`) and position; the list read nests the checklists inside each card: the setting cards come at no extra request. Besides, every `settings_poll_seconds` (local configuration, default 20) a launcher reads only the `kankan` list's cards with their labels and checklists, through the board reader's `settings_cards` with `max_age(settings_poll_seconds)`, answered from the board view when it is fresh enough ([§28.2](#282-interface)); its `response_date` is the cached response date of that view ([§28.3](#283-units-and-timestamps)), not the time the cache was read, so the quiet period and the rejection of older observations work as with a live read. The time of the last such read is kept in `board-settings.json`, checked and updated under the project lock before the read; a launcher skips its read when another one read less than `settings_poll_seconds` ago, so a project makes one such read per interval however many launchers run. A failed read is logged and the next one happens after the interval.

**Quiet period.** Each read keeps the response's `Date` header. A card is judged only when `Date − dateLastActivity ≥ 10 s`; otherwise, or when either timestamp is missing or malformed (logged), it is skipped and not recorded as handled, so it is judged at a later read.

**Evaluation.** A pure function, `boardconfig.evaluate(cards, state, schema)`, takes the cards of the `kankan` list, the local state and the current schema (including the adapters' combinations, [§21.3](#213-model-and-effort)) and returns the effective values, the new state and the Trello actions to perform (comment, add or remove `Error`, prune). It runs under the project lock, on the read that triggered it. The name `Instructions` is reserved ([§23.6](#236-the-instructions-card)): one such card is ignored (no value, no comment, no `Error`); two or more are reported like duplicate setting titles, with `Error` on each and the same removal rules, under the pseudo-key `instructions` (a key with no value, recorded in `board-settings.json` like a setting's) whose fingerprint is that of the cards' IDs; when only one remains, its `Error` is removed. The group is evaluated again when it becomes empty and when one of its cards is recorded under another key, so a card renamed away from `Instructions` and back loses its "unknown setting" `Error`. A read whose `Date` is older than the `Date` of the last read applied (recorded in the state) is discarded, so an overlapping slow read never applies older content over newer.

**Local state, `<gcd>/kankan/board-settings.json`.** Written atomically like the other state files. Per key: last valid value (canonical form), whether the card is currently invalid, setting card ID, the **inputs fingerprint** last handled (a hash of the description, or of the card's checklists in position order with their names, item names and states), the **schema fingerprint** (a hash of the allowed values or of the adapters' combinations), whether kankan set `Error` on the card, a change counter, help comment ID, pending actions. Per card with an unknown or duplicate name: card ID and whether kankan set `Error`. Also: the `Date` of the last read applied, the time of the last fast read, and the cards under construction ([§21.3](#213-model-and-effort)). Whether kankan set `Error` on a card (`owned_error`, `error_confirmed`) can also be set by the card-instructions feedback when it hands over the `Error` of a refused card moved into the `kankan` list ([§23.3](#233-check-at-claim)); the board settings then treat that label as their own: they remove it when the card becomes valid or leaves the list, as for an `Error` they added. A card moved back to the `Backlog` while its headings are still invalid therefore loses `Error` through the board settings and is reported again, with a new comment, at its next claim attempt.

**When a setting is re-evaluated.** When its inputs fingerprint changes, when the set of cards in the `kankan` list carrying its key changes (a card added, removed, renamed, moved in or out, a duplicate resolved), or when its schema fingerprint changes (an adapter override or a kankan upgrade changes the combinations): an unchanged card is then judged again against the new schema. That is how an edit is handled once. Outcomes are transitions, not only value changes: an invalid card fixed back to the value in force is a valid transition (kankan removes its `Error` and comments "fixed; still using …") even though the value does not change. When a card with an unknown or duplicate name leaves the list or becomes valid, kankan removes the `Error` it set on it.

**Who writes.** The launcher evaluates the settings on every board read of its cycle: in `workflow.tick` after convergence (`idle`), in `periodic_board_check` while busy (`working`, `suspending`, `limited`, `waiting_human`) and on the fast settings read, in every state; while reads succeed, an edit is acknowledged within 10–30 seconds even when every seat is busy. `doctor` does the same and also creates the list and missing setting cards. With several seats, the project lock lets one launcher handle an edit and the others find it recorded. The effective value and the pending actions are recorded first; the Trello actions follow, and each is cleared when it succeeded, so a failed action is retried on the next cycle. Before adding or removing `Error`, kankan uses the labels of the read that triggered the evaluation; a label already in the wanted state is left alone. Each comment carries the marker `kankan:<op-id>`, with an op-id derived from the card ID, the inputs fingerprint and the change counter (so flipping a value back, A→B→A, gets a new comment); after a timeout, the read back of [§15.1](#151-principles) finds the comment already posted and no duplicate is written.

**Using a value.** Code that needs a board setting calls `boardconfig.effective(paths, key)`, which reads `board-settings.json` and falls back to the default (description value) or to the seeds (checklist value). The launcher reads the values it needs when it starts the agent and when it assigns a task, and keeps them for that task.

**Pruning.** After posting a comment on a setting card, kankan lists the card's comments (M2), keeps the 10 newest that carry its marker **and** were written by kankan's account (`cfg.kankan_member_id`), plus the help comment, and deletes the older such ones (M6). The help comment carries its own marker, `kankan:help`, so it is recognized even after the state file is lost. A failed deletion is logged, kept as a pending action and retried on the next cycle; it never blocks a cycle.

**Lost or corrupted state.** The file is rebuilt from the board: every card counts as changed, a valid card becomes the value, an invalid one falls back to the default or the seeds (there is no last valid value any more) and is reported again. The change counters restart from zero, so duplicate-free comments after a lost state are best effort: an "applied" comment may be repeated, or skipped when an older comment with the same op-id is found.

**`Error` causes.** The cause of an `Error` on a setting card is recorded in `board-settings.json`, not in a seat state: no seat holds setting cards. Mentions follow `notify.mention` (the board's admins for the cards kankan created, the creator for cards made by people).

**Backends.** Description values need only B3, C6 and M1–M2. Checklist values also need L6, C7 and C8 ([`kanban_requirements.md`](kanban_requirements.md)); on a backend without them, `doctor` reports that the model and effort cannot be set on the board, and the agents run with the seeds.

### 21.3 Model and effort

Behaviour: [functional §21.3](spec_functional.md#213-model-and-effort).

**Adapter keys.** Each adapter ([§8.7](#87-adapters)) adds:
- `models`: ordered from the most to the least powerful, each with the efforts it accepts from the highest down, e.g. `{"gpt-6.1-sol": {"efforts": ["max", "xhigh", "high", "medium", "low"]}}`. The shipped lists follow each provider's documentation; for Codex the list can come from the CLI itself (see **Model lists from the agent** below). Unlike the other adapter keys, an override of `models` **replaces** the shipped value instead of being merged into it, so the user can remove and reorder models.
- `model_args` and `effort_args`: argument templates appended to the start command, e.g. `["--model", "{model}"]` and `["--effort", "{effort}"]` for Claude Code, `["-m", "{model}"]` and `["-c", "model_reasoning_effort={effort}"]` for Codex.
- `seed`: `{"implementation": {"model": …, "effort": …}, "review": {…}, "questions": {…}}`; never shipped, only set by the user or by the seed question.
- `exit_command` (e.g. `/exit`), `exit_timeout_seconds` (default 20), `start_timeout_seconds` (default 120: the agent must reach "ready" within it).
- `models_from` (optional): where to read the models from the agent's own data instead of `models`, see below;
- `version_command` (e.g. `["claude", "--version"]`), `model_check` (argument template of a one-shot request with the pair, see below), `model_check_home` (optional: an environment variable and the files to link into a temporary directory used as that variable's value) and `model_check_timeout_seconds` (default 90), `model_check_retry_seconds` (default 600: the earliest repetition of a check that timed out, and the interval at which a launcher with a blocked role reruns `version_command`).
- `restart_keep` (optional): regular expressions matched against the command line of the agent's leftover descendants; a matching process is a service shared by every agent of that type and survives a planned restart (step 4 of **Restart**). The shipped Codex adapter lists its `codex app-server … --managed-daemon` ([`docs/adapter-notes.md`](../docs/adapter-notes.md)).

They follow the usual override order (shipped defaults, `~/.config/kankan/agents.json`, `<gcd>/kankan/agents.json`). Loading an adapter validates that every model has a non-empty list of efforts, that each seed is one of its combinations (for models that come from the agent's catalog, a seed it no longer lists counts as missing instead, see **Model lists from the agent**), that the names contain no line breaks and that the templates contain exactly their placeholders; otherwise `config_error`. The adapters are reloaded at every evaluation, so a changed override is seen without restarting the launchers.

**Model lists from the agent.** Codex knows the models available to the logged-in account and their efforts: `codex debug models` prints its model catalog as JSON, refreshed by the CLI, and `$CODEX_HOME/models_cache.json` (`~/.codex` by default) holds the same entries ([`docs/adapter-notes.md`](../docs/adapter-notes.md)). The shipped Codex adapter sets `"models_from": {"command": ["codex", "debug", "models"], "file": "{CODEX_HOME}/models_cache.json"}`, so its combinations follow the account and the CLI version without a kankan release:
- **when the command runs:** in `doctor` (not with `--offline`), and when an adapter is loaded and `~/.cache/kankan/codex-models.json` was produced by another CLI version (output of `version_command`) or is missing. The result is stored there with that version; it is never run during an evaluation, which only reads the stored result. It runs outside every lock, with the model-check timeout;
- **parsing:** only four fields of each entry of the `models` array are read, strictly: `slug` (a string), `visibility`, `priority` (a number) and `supported_reasoning_levels` (a non-empty list of strings or of objects with `effort`); any other field is ignored, so added or removed fields do not matter. The models are the entries with `visibility` `list` (models hidden from Codex's own picker are left out), in ascending `priority`, taken as most powerful first; each model's efforts are its levels reversed, highest first;
- **fallback:** if the command fails or its output does not parse, kankan reads the file with the same rules; if that fails too, it uses the shipped `models` list. `doctor` prints the source used and warns when it was not the command;
- **precedence:** a `models` key in `~/.config/kankan/agents.json` or `<gcd>/kankan/agents.json` (which replaces everything, as above), then the agent's catalog, then the shipped list;
- **changes:** a new stored result with different models or efforts (new CLI version, account gaining or losing a model) changes the schema fingerprint ([§21.2](#212-board-settings)), so the cards are judged again and the next `doctor` adds, removes and reorders the items; a model that disappears while ticked follows the rule for combinations the adapter no longer lists (the card is invalid and the last valid value stays in force while the model check passes); a seed that the stored catalog (or the shipped list standing in for it) no longer lists counts as a missing seed (the seed question offers a replacement and saves it in the file that held the old seed), never as a `config_error`, so a catalog change never makes the adapter unloadable. A `models` override is validated strictly as above;
- **format changes:** for each verified Codex version a sample of the command's output is kept as a test fixture and noted in the adapter notes, so a change of format shows up as a failing test when a new version is verified.

Claude Code has no equivalent catalog; its list is the shipped `models` or the user's override.

**Checklist value.** The setting keys are `implementation`, `review` and `questions`; their cards are titled `Implementation Agents`, `Review Agents` and `Q&A Agents` (`SettingSpec.title`, the key when absent). The evaluation groups the cards by title and maps each title to its key; the state, the seeds and `status` use the key, the comments about a card (unknown, duplicate) and the creation report use the title. The expected content is one checklist per adapter type, named after the type, with one item `<model> · <effort>` per combination, models in order and each model's efforts in order. `boardconfig` validates the card's checklists against it: one checklist per type, no checklist for an unknown type, exactly one ticked item per checklist, and that item one of the adapter's combinations (an unknown unticked item is only removed by the next `doctor`). Item names are compared after collapsing whitespace, so `sonnet·high` and `sonnet · high` match. The value is the map type → (model, effort); the comment of an invalid card lists every problem found. A ticked combination that the adapter no longer lists makes the card invalid, and the last valid value (possibly that same combination) stays in force: it is the only way a combination outside the adapter's lists reaches a command line ([§17](#17-security)), and only after it passed the model check.

**Model check.** A combination is used to start an agent only after it passed a check, cached in `~/.cache/kankan/model-checks.json` per agent type, CLI version (output of `version_command`), model and effort:
- the check runs `model_check` with the pair as separate arguments, without a shell, in a new empty temporary directory outside any Git repository, so no project instruction file is found; with `model_check_home`, the named variable points to a second temporary directory holding only symlinks to the listed files (Codex: `CODEX_HOME` with `auth.json`), so no user instruction file is found either; both directories are deleted afterwards;
- the shipped templates also disable everything that adds context, as measured in [`docs/adapter-notes.md`](../docs/adapter-notes.md): Claude Code `-p --no-session-persistence --setting-sources "" --settings '{"autoMemoryEnabled":false}' --tools "" --strict-mcp-config --disable-slash-commands --exclude-dynamic-system-prompt-sections`, Codex `exec --ephemeral --skip-git-repo-check`; the prompt is `Reply OK`;
- exit 0 is a pass; any other exit is a failure, recorded with the last lines of the CLI's error output (credentials never included); a timeout is not cached as a result and counts as neither: the pair stays unusable, and the cache keeps only the time of the timeout, so the check is repeated no earlier than `model_check_retry_seconds` later;
- it runs outside the project lock: in the launcher that applied a change, right after applying it; before a start with a pair not yet passed; and in `doctor` for every ticked pair (not with `--offline`);
- one check at a time runs per key, across projects, under a user-level lock per key; in a launcher, the check and `version_command` are child processes that the cycle polls and never waits for, so the lease, stop requests, `HOLD` and the pane keep being handled; the launcher takes the per-key lock without waiting and, when another process holds it, reads that result from the cache on a later cycle. `doctor` waits for its checks.

A failed pair sets `Error` on the setting card with a comment naming the pair and quoting the CLI's message. While the pair in force for a type and role has failed, the launchers of that type do not take tasks of that role (task choice skips them; `status` says why); their other role and the other types continue. A pair whose check timed out is not yet verified and blocks the role the same way until a check passes; `status` tells the two apart (rejected, with the CLI's message; not verified yet). Ticking another combination, or a new CLI version, lifts it: the launcher runs `version_command` at every agent start and, while a role of its type is blocked, at most once per `model_check_retry_seconds`; a different output means the cached results of the old version no longer apply, so the pair is checked again.

**Seed question.** `init` and `doctor` ask, before taking any lock, for each adapter type and role without a seed after the override merge. The combinations are numbered in adapter order with the keys `1`–`9`, `a`–`z`, `A`–`Z` (61 at most; an adapter with more combinations is a `config_error`). The key is read with the terminal in cbreak mode (`termios`/`tty`, restored in a `finally`), only when stdin and stdout are terminals; otherwise, and always with `--no-fix` or `--offline`, there is no question and the command reports the manual step (`needs_action`). The answer is merged into `~/.config/kankan/agents.json` under a user-level lock (`~/.config/kankan/agents.json.lock`, never held together with a project lock): the file is re-read under the lock, the seed added, other keys kept, and the result written to a temporary file and renamed atomically (created with mode 600 if missing).

**Creating and synchronizing.** `init` and `doctor` create a missing card (C6), its checklists (C7) and items with the value in force ticked (C8); they add new items unticked, delete items no longer listed and move items to the adapter's order (C8); the next evaluation judges the result like any edit. These are many calls, so they do not hold the project lock throughout (principle 5). Instead, a **construction lock** (`<gcd>/kankan/settings-construction.lock`, taken before the project lock when both are needed) makes one `doctor` at a time build cards. Under the project lock, kankan records the card as under construction in `board-settings.json`, and the evaluation skips such a card; the record is cleared when the card is complete. A card's ID is recorded as soon as the creation call returns; after a crash or a timeout before that, the next `doctor` looks for the card **by name** in the `kankan` list and adopts it, and finds checklists and items by name: every step is repeatable and adds only what is missing. A construction record whose lock is free belongs to an interrupted `doctor` and is resumed by the next one. Every creation prints the ticked values and their source (seed file, or last valid value).

**Restart.** At assignment ([§8.5](#85-cycle-and-signals)) the launcher compares the (model, effort) of the task's role for its type with the values recorded in the seat state for the running agent. The role of a task is that of the card's phase: resumed work and the WIP-only task of [functional §9.4](spec_functional.md#94-hold) keep the role of the phase (`impl` or `review`). The task's values are fixed when the card is claimed, after their model check passed for the CLI version found by running `version_command` just before (when the claim needs a restart), and the claim comment names them; an edit made later, even during the restart, applies from the next task. If the CLI changes between that check and the restart, the new agent is started with the fixed values anyway; a CLI that rejects them makes it a failed start (**Failed start** below). If the values differ:
1. it records in the seat state a planned restart with the new values, so the agent's exit is not taken for the end of the session ([§8.3](#83-launcher-startup));
2. it writes `exit_command` in the pane (the agent is "ready": the write rules of [§8.6](#86-pane-observation-and-writes) apply) and waits up to `exit_timeout_seconds` for the agent process to exit; known dialogs are answered as usual;
3. if the agent is still alive: `SIGTERM` to the agent, then `SIGKILL`; never to its process group or the pane session, which it shares with the launcher and the supervisor ([§8.3](#83-launcher-startup) step 5);
4. it terminates the agent's leftover descendants: the launcher is a **child subreaper** (`PR_SET_CHILD_SUBREAPER`), so descendants orphaned by the agent's exit become its children and are found among them; it terminates them (`SIGTERM`, then `SIGKILL`) and checks that none remains, except those matching the adapter's `restart_keep`, which stay running and are not survivors. The launcher collects the exit status only of the processes it adopted, each by its own PID (`waitpid(pid)`), never with `waitpid(-1)`, which could take the status of the agent or of a running model check and make a failed check look passed; it also collects adopted processes that exit while the agent runs, at every poll, so they never accumulate as zombies. Its own children (the agent, a running check) are collected only through the objects that started them. A check still running when the launcher exits is terminated. If any survives, the seat is unavailable as in [§7.5](#75-liveness-and-automatic-recovery), the card being assigned gets `Error` and the launcher does not start a new agent;
5. it starts the agent again with the new arguments as in [§8.3](#83-launcher-startup) steps 4–6, updates `<seat>.proc.json` and the recorded values and clears the planned restart;
6. before assigning, it **revalidates** the task as at the start of a cycle: seat ownership, the card's ref and list, `HOLD`, a user move, a stop request and the board binding (not the board settings: the task keeps the values fixed at its claim); when a check fails it follows the usual path (`yield` for `HOLD`, [functional §14.6](spec_functional.md#146-cards-moved-by-the-user-safety-net) for a user move, exit for a stop request, `config_error` for the binding) instead of assigning. On a stop request a fresh claim (not resumed work, clean worktree, ref unchanged since the claim, card still in the seat's list) is first given back with `yield`, so the card does not wait for that seat; anything else stays held for the seat's next start. A transient failure of this revalidation (Trello, network) is retried at the poll interval, as a failed cycle is, keeping the values fixed at the claim; a lost seat ends the launcher normally, and a configuration error stops it.

The seat ref, the lease, the flock and the card refs are untouched. During the restart the launcher is in state `starting` ([§8.4](#84-state-machine)). A crash during the restart leaves the planned restart in the seat state; the next launcher clears it and starts as below.

**Every start uses the values in force at that moment.** `agent`, `up` and a launcher started by the supervisor read the effective values when they start the agent (a planned restart instead uses the values fixed at the claim, see **Restart**): the role of the seat's held card (review before implementation, as in [functional §9.1](spec_functional.md#91-priority)), otherwise `implementation`. While another process is checking that pair, the start waits for its result, at most `model_check_timeout_seconds`, still handling stop requests. When that role's pair for the seat's type has not passed its check (failed, or not yet checked because the check timed out) and the seat holds no card of that role, the launcher starts the agent with the other role's pair if that one passed: the seat takes tasks of the other role, and a later task of the blocked role goes through the restart above once its pair passes. When no usable pair remains, the start fails as in **Failed start** below: the launcher exits abnormally and the supervisor's backoff applies; a cached failure is not checked again, so these retries make no request to the agent. A rejected pair is therefore not retried forever: ticking another item on the card is picked up by the next start.

**Failed start.** On every start (first start, supervisor restart, planned restart), an agent that exits, or does not reach "ready" within `start_timeout_seconds`, is an abnormal exit: the launcher ends it as in step 3, exits abnormally and the supervisor's backoff applies. If a card was being assigned, it gets `Error` with a comment naming the model and effort; kankan removes that `Error` when an agent of the seat reaches "ready" with other values or the same values succeed.

**The `questions` role.** The third role, `questions`, with its setting card titled `Q&A Agents`, has seeds and probes as `implementation` and `review`, and is active only when a `qa` seat is configured: `seeds`, `boardconfig` and the adapter validation accept the role, `init`/`doctor` ask its seeds and create its card only then, its probes run only on the seats of the Q&A pool; the `Q&A Agents` card is always part of the evaluated settings, so it never becomes an unknown setting when the Q&A pool is removed; and its absence or invalidity never affects the evaluation of the other roles or the start of `work` seats. A Q&A seat pins the `questions` pair at claim and at every start; the planned restart for a changed pair happens only in `idle` or `qa_waiting`, never during a turn, and there is no fallback to another role's pair.

### 21.5 Tests

- **Fake Trello server** for board settings: serves comment deletion; tests cover list and card creation, `Error` added and removed, pruning that keeps the help comment and people's comments, and recovery after failed actions and after a lost state file; checklists in the board read and the list read, card creation with ticked items, item synchronization, the 10-second rule against the response `Date`, the fast poll shared by two launchers.
- **Fake agent** for model and effort: a task needing other values triggers the exit command and a restart with the right arguments; equal values cause no restart; an agent ignoring the exit command is ended with signals; seat and cards survive the restart; the task is revalidated after the restart (`HOLD`, user move, stop request arriving meanwhile); leftover descendants are terminated through the subreaper and a survivor makes the seat unavailable; a start timeout is an abnormal exit on every kind of start; a failed model check blocks the role for that type, a passed one is cached per CLI version; a timed-out check is retried after `model_check_retry_seconds`; a blocked start role falls back to the other role's passed pair; a running check does not delay the cycle; a process matching `restart_keep` survives a restart; a failing check is never recorded as passed while adopted orphans are collected. Concurrency tests: two launchers starting with the same unchecked pair (one check, both use its result), two `doctor` runs building cards, a crash after card creation before the ID is recorded, an out-of-order read discarded by its `Date`, two seed writes from different projects, an adapter change re-judging unchanged cards, a card fixed back to the value in force. Unit tests cover checklist evaluation (combinations only, exactly one tick), reading the Codex catalog (visibility, `priority` order, reversed levels, the recorded fixtures, fallback from the command to the file to the shipped list, refresh only on a new CLI version, precedence of a `models` override), seed validation and the arguments built from `model_args`/`effort_args`.

## 22. Questions (Q&A)

### 22.1 Scope

The seats of the Q&A pool ([§29](#29-qa-agent-pool)), the card ref phase of a conversation, the launcher's conversation loop, the delivery of follow-ups, the agent commands `answer` and `handoff`, the handoff data given to implementers, and the Trello calls they need ([functional §22.1](spec_functional.md#221-scope)).

### 22.2 Configuration and seat

**Configuration.** `config.json` has `qa_list` (list ID, found or created by `init`, restored by `doctor`) and `qa_poll_seconds` (default 20). A missing `qa_list` in an existing configuration is not an error: the Q&A pool refuses to start until `doctor` or `init` creates it, and every other command works. Seats are registered in `seats`; `SeatConfig` has `role` (`work`, the default when absent, or `qa`), and a `qa` seat has no list IDs. `Config.seat_lists()` and the list checks skip `qa` seats; `workflow_lists()` includes `qa_list`, but a missing or archived `qa_list` is not a `config_error` (only the Q&A launchers refuse to run without it).

**Seat names.** `<type>-qa`, `<type>-qa2`, `<type>-qa3`, … ([§29.2](#292-seats-and-configuration)). `refstore`'s seat pattern is `^[a-z]+-([0-9]+|qa([2-9]|[1-9][0-9]+)?)$`, so `seats.seat_type()` (the part before the last `-`) keeps giving the type, and the agent commands, the lease and the launcher work unchanged. The places that parse the seat number skip `qa` seats: the free-seat choice and the next-number computation in `seats`, the per-type cap, the seat sort in `diag`; `reconcile`'s "seats without their lists" skips them too. The registered `qa` seats are those of one pool, all of one type.

**Lifecycle lock.** The start, stop, type change and removal of the pool ([§29.9](#299-stop-start-and-type-change)) are serialized by a lifecycle lock (`<gcd>/kankan/qa-lifecycle.lock`); the lock order is `up.lock` → lifecycle lock → conversation lock → project lock → seat-state lock (`kankan up` registers `<type>-qa` while holding `up.lock`). `reconcile` reports a `qa` ref whose owner is not a registered seat (`qa_owner_unregistered`), which the next start of `<type>-qa` ends.

**Worktree.** `~/coding/.kankan/<project>/<seat>`, created like a seat worktree. At every claim, under the seat's ownership, kankan runs `git reset --hard`, `git clean -ffdx` (also nested repositories; the seat file lives in the worktree's private Git directory, outside the tree) and `git checkout --detach <integration tip>`, and records the base commit and the length of the worktree's `HEAD` reflog. The worktree never holds user work, so the reset is safe.

**Q&A record.** `<gcd>/kankan/qa.json` lists the IDs of cards that have been Q&A cards. An entry is added under the project lock before the claim's Git transaction (an entry for a claim that then fails is harmless); every implementation claim (none/`parked` → `impl`, [§10.3](#103-phases-and-transitions)) removes the card's entry under the same lock, right after its transaction. `reconcile` exempts the listed cards from `done_without_merge`; a crash between an implementation claim's transaction and the removal leaves an entry that can only hide that report for that card, and `reconcile --fix` removes the entries of cards that hold an `impl`, `implemented`, `review` or `integrated` ref, or that are archived or no longer exist (an archived card is never reported as `done_without_merge`). The cards missing from the board snapshot are read before the project lock; the removals are applied under it, only for entries whose card ref did not change meanwhile.

### 22.3 Card ref phase `qa`

Blob fields as in [§10.2](#102-metadata-blobs), with `phase: "qa"`, `owner`: the seat of the pool holding the conversation, `target_list: qa_list`, no branch, and:
- `conversation`: a random ID created at claim and kept by every `qa` → `qa` rewrite, the key of the conversation directory and of the comment markers;
- `covered`: the inputs covered by the latest completed answer (the ID of the newest comment delivered in that turn and the IDs of the attachments delivered up to that turn), absent before the first answer.

Transitions, under the project lock with the Git transaction first ([§10.3](#103-phases-and-transitions)); each lock hold is bounded: at most one card read, the Git transaction, and one move with its verification read.

| Transition | Phase | Holder | Trello |
|---|---|---|---|
| Q&A claim | none/`parked` → `qa` | Q&A seat | no move (card verified in `Q&A`, open, no `HOLD`) |
| Answer completed | `qa` → `qa` (`covered` updated) | Q&A seat | none |
| `handoff` | `qa` → `parked` (`cause: handoff`, `target_list: Backlog`, `pos: bottom`, `handoff` comment IDs) | none | move to the bottom of `Backlog`, verified |
| End: card left `Q&A`, archived, deleted, or `HOLD`, `yield`; the seat took another card or closed (`qa.end`, the card stays in `Q&A`) | `qa` → ref deleted | — | none |

The claim from `parked` keeps any `branch` field out of the new blob; the card branch stays as it was, and a later implementation claim finds it through `??kankan-<shortLink>` ([functional §11](spec_functional.md#11-branches-and-worktrees)). Convergence ([§10.4](#104-convergence)) never moves a card in phase `qa`: when the card is not in `qa_list`, closed or gone, the Q&A launcher holding it ends the conversation instead; other launchers ignore `qa` refs. `parked` with `pos: bottom` is converged with `pos=bottom`, except that a handoff whose move is still outstanding (`from_list` is `qa_list`) is cancelled when the card, still in `Q&A`, has `HOLD`: convergence drops `from_list` and `pos` without moving, with `target_list` set to `qa_list`, so the card stays in `Q&A` and is taken again as a new conversation once `HOLD` is removed; a parked ref in `Backlog` is already eligible for implementation ([functional §9.2](spec_functional.md#92-eligibility)).

Every end deletes the ref with a transaction that verifies the seat's ref, so a command of a turn still running afterwards gets `not_owner`. The attachment directory of the card and the conversation directory are deleted at the end unless the transition was `handoff`, with the per-card attachment lock rules of [functional §13.3](spec_functional.md#133-card-attachments); after a handoff the conversation directory is deleted when the card's ref is deleted in `Done`. The end only tries the conversation lock, so it cannot delete the directory while a command of the conversation holds that lock; every command releasing the lock deletes the directory when no ref names the conversation any more (`qa.card_conversation_lock`).

### 22.4 Launcher

**Task identity and turns.** A conversation is one task: the task ID is generated at claim (and again at every launcher start) and stays until the end. A turn starts with each prompt written to the agent (the first prompt, a delivery, a restart prompt, or a user typing in the pane) and gets a random **turn token**, saved in the seat state before the prompt is written and included in it. `answer` and `handoff` must carry the current token; `fail` may carry it (`--turn`, refused with `needs_action` when it is not current) and otherwise, like a missing signal, refers to the current turn. `answer` and `fail` end the turn and not the task; `handoff` and `yield` end the task. The "stopped without a signal" check applies per turn, so an earlier answer never covers a later turn.

**States.** The Q&A launcher uses the states of [§8.4](#84-state-machine) plus `qa_waiting`: after `answer`, `fail`, or a "stopped without a signal" `Error`, with no inactivity check and follow-up polling. In `idle` it takes the card offered to it by the routing round of `<type>-qa` ([§29.4](#294-roles-and-offers), [§29.5](#295-routing-round)); it records `turn_ended_at` at the end of every turn; in `working` the usual inactivity check applies per turn; `closing` after an end waits for the pane to be "ready", sends the adapter's new-conversation command and returns to `idle`. `limited` keeps the conversation; deliveries wait for resumption. A stop request is honoured in `qa_waiting` and `idle` without ending the conversation.

**Polling the conversation's card.** In `working` and `qa_waiting`, every `qa_poll_seconds`, without the project lock, through the board reader with `max_age(qa_poll_seconds)` ([§28.8](#288-callers-and-their-freshness)): the card (`card`, with the attachment fields of [§22.8](#228-trello-usage), labels, list and `closed`) and its new comments (`new_comments`, from the board-wide comment log, [§28.7](#287-comment-log)); the cursor is set to the completeness point of every `new_comments` call, also when no comment arrived. In `qa_waiting` each poll also reads the `Q&A` list (`list_info`, from the board view), so an archived or deleted list stops the seat ([§22.2](#222-configuration-and-seat)). A card no longer in `qa_list`, closed, deleted (404) or with `HOLD` ends the conversation ([§22.3](#223-card-ref-phase-qa)); in `working` the end is recorded at once (ref deleted, so later commands get `not_owner`) and the clear waits for "ready". The suspension request for `HOLD` asks the agent to `yield` without the "commit WIP" text.

**Restart.** The launcher of a member (`<type>-qa2`, …) restarted by its supervisor while the pool is not stopped finds its ref in phase `qa` and takes it over with a new task ID (the start of `<type>-qa` ends its own conversations instead, [§29.9](#299-stop-start-and-type-change)); a pending answer or handoff operation ([§22.6](#226-agent-commands)) is completed first. A restart prompt asking the agent to read the thread with `kankan task --json` and continue is written only when the conversation has uncovered inputs or no completed answer yet (no `covered`); its turn's inputs are the uncovered candidates, or, when neither `turn.json` nor `covered` exists (a crash between the claim and the first turn), the inputs and context of a first turn ([§22.5](#225-conversation-record-and-delivery)). Otherwise the launcher goes to `qa_waiting` without a prompt and without a comment, and the next delivery uses restart wording: it names the new items and asks the fresh agent to read the whole thread with `kankan task --json`. A model or effort change ([§21.3](#213-model-and-effort)) restarts the agent only in `qa_waiting` or `idle`. A seat marked `removing` treats it as a deferred stop ([§27.5](#seat-behaviour-while-removing)). A seat taking a card it did not hold, whose latest answer is complete and covers everything, starts without a prompt ([§27.8](#278-qa-first-turn-with-nothing-new)).

**A turn ending without a signal.** When the inactivity check finds a turn stopped without a signal, and before a delivery or a typed turn starts a new turn, the launcher tries the conversation lock without waiting and completes the current turn's pending operation ([§22.6](#226-agent-commands)) as a restart does: a completed `answer` is the turn's answer (no `Error`), a completed `handoff` ends the conversation; a busy lock means the command is still posting, and the launcher checks again later.

### 22.5 Conversation record and delivery

**Conversation directory.** `<gcd>/kankan/qa/<conversation>/` holds `turn.json` (the current turn's token and the IDs of the comments and attachments delivered in it) and the pending operation of [§22.6](#226-agent-commands). It is keyed by the conversation ID of the ref, so it survives launcher restarts. Files are written atomically.

**What is new.** An item (comment or attachment) is a candidate when it is by a board member other than kankan's account (`notify.input_members`). The inputs of a turn are the candidates not covered by the ref's `covered` and not delivered in an earlier turn of this launcher run: in practice, everything since the last completed answer, including what arrived while that answer was being written. Comments are ordered by date (`qa.newest`, `qa._comment_covered`, from the thread, which carries each comment's date), not by action ID, which within one second is not ordered by creation ([§28.3](#283-units-and-timestamps)); `covered.comment` names a comment by ID, and its date is looked up in the thread. `covered` can also be recorded without an answer, by `record_covered` ([§27.8](#278-qa-first-turn-with-nothing-new)). The first turn of a new conversation delivers the description and every item on the card; when the card was answered in an earlier conversation, the candidates dated after the latest comment carrying kankan's answer marker are marked `new` (Trello's dates, never the local clock), the others are context.

**Delivery.** In `qa_waiting`, the candidates found by a poll are delivered at once: a new turn token and the turn's input IDs are saved in `turn.json` **before** the prompt is written through the pane queue ([§8.6](#86-pane-observation-and-writes)), e.g. "New on the Q&A card: 2 comments, 1 attachment (`screenshot.png`) — turn `<token>`: run `kankan task --json` and reply with `kankan answer --turn <token>`". A crash between saving and writing loses the prompt but not the inputs: they stay uncovered and the restart prompt delivers them. The comment texts are not pasted: the agent reads them from `task`, which keeps quoting out of the pane. Candidates found in `working` wait for the end of the turn. After a delivery kankan comments "forwarded to the agent" and removes the `Error` label whose cause is the conversation's `fail` or inactivity. `fail` and the inactivity `Error` do not move any cursor: the inputs of the failed turn stay uncovered and are delivered again with the follow-up. A user typing in the pane while in `qa_waiting` is detected as in [§8.5](#85-cycle-and-signals) and starts a turn whose inputs are the current candidates.

**`task --json`.** `agentcmds.task` for a `qa` task reads the card, its attachments (`attachments.for_task`, which downloads them), the board members and the whole comment thread (M2, paginated, within `task`'s time budget), and sets `new` from `turn.json`, so repeated calls in a turn agree. It then reads the card once more and checks the ref and the seat task: a conversation that ended meanwhile (card left `Q&A`, archived, deleted or on `HOLD`, ref gone or another's) gives `not_owner`, and the downloaded attachment directory is deleted only when no newer task can use it: under the project lock, tried without waiting, the ref is gone or is still this task's conversation with the same seat task (a newer conversation or task, also of the same seat, keeps its files). `role` is `agent` for comments carrying kankan's answer or handoff marker, `kankan` for kankan's other comments, `user` for board members. For implementation tasks `task` also reads the thread and fills `comments` and `handoff` (the text of the comments listed in the parked ref's `handoff` field when the claim came from a handoff, otherwise the latest comment carrying the handoff marker, otherwise `null`).

### 22.6 Agent commands

**`answer`.** Steps (a crash or a failure part-way is completed by the launcher, [§22.4](#224-launcher)):
1. Without the project lock: validates the task (`qa`, current task and turn token, else `needs_action` or `usage_error`), the clean worktree and `HEAD` equal to the base commit (`needs_action` with the restore command otherwise), reads the text (argument or `--file`, UTF-8) and splits it.
2. Writes the **pending operation** to the conversation directory: kind, turn token, the turn's input IDs, the text's hash, the chunk plan and the chunks already posted. An existing pending operation for the same turn with the same hash is resumed; with another hash it is refused with `needs_action` (the previous answer is still being posted). A pending operation of an older turn is completed first (its remaining chunks and its step 4, without a signal, since that turn is over), never dropped.
3. For each chunk, without the project lock: reads the card (C1) and stops with `not_owner` if it left `Q&A`, is closed, has `HOLD` or the ref changed; posts the chunk with `comment_once` and the marker `kankan:qa-<conversation>-<turn>-<i>`, so a retry after a crash finds and skips the chunks already posted (M2); records it in the pending operation.
4. Under the project lock: the transaction `qa` → `qa` with the new `covered`, then the signal in the seat state (only while the operation's turn is still the current one), then deletes the pending operation.

The last chunk ends with the expiry note of the agent's prompt cache, and a completed answer updates the answer record ([§29.7](#297-expiry-note), [§29.5](#295-routing-round)).

Chunking: chunks of at most 16 384 characters including the prefix `n/m`, the marker and, on the last chunk, the mention; split at the last blank line before the limit, else at the last newline, else hard. The commit check: when the worktree's `HEAD` reflog has a commit-creating entry (commit, merge, cherry-pick, revert, rebase, am, pull) since the claim, the answer is posted and the card gets `Error` with the commit warning (label cause `qa_commit`; after a `handoff` the warning says the summary was posted); other entries, such as a checkout, are not reported.

**`handoff`.** Same steps 1–3 with the handoff marker; step 4 is the transition `qa` → `parked` (recording the summary's comment IDs) and the verified move to the bottom of `Backlog`, then the `qa.json` entry stays (removed by the implementation claim). A crash after step 3 is completed by the launcher's restart from the pending operation; a crash after the transition is completed by convergence.

**Other commands.** `done`, `ask`, `sync`, `verify`, `integrate`, `block` refuse a `qa` task with `usage_error`; `answer`/`handoff` refuse a non-`qa` task with `usage_error`. `fail [--turn <t>] "<reason>"` posts its comment as usual but does not move the comment cursor of the conversation ([§22.5](#225-conversation-record-and-delivery)); with `--turn`, a token that is not the current one gives `needs_action` and nothing is posted, and without it `fail` refers to the current turn (its op-id and signal carry the current token). `fail` validates the task, the ref and the token, reads the card, labels, comments and signals under the conversation lock, so a turn cannot start meanwhile and a delayed `fail` never overwrites a newer turn's signal. `fail` and `note` read the card first and give `not_owner` when it left `Q&A`, is archived, deleted or on `HOLD`; `note` works as usual otherwise; `yield` ends the conversation.

### 22.7 Implementation tasks of handed-off cards

The implementation claim of a card whose `parked` ref has `cause: handoff` copies the summary's comment IDs into the `impl` ref, so `task` returns the same `handoff` after a restart. The skill tells the implementer that the summary prevails over the description.

### 22.8 Trello usage

Q&A relies on these capabilities of [`kanban_requirements.md`](kanban_requirements.md), besides the title update C11 of the pool ([§29.10](#2910-trello-usage)):

- **M1:** comments have a maximum length (Trello: 16 384 characters); kankan splits longer texts.
- **C1:** the single-card read returns the attachments with ID, name, file name, URL, size, MIME type, uploader, upload flag and creation date (`attachment_fields=id,name,fileName,url,bytes,mimeType,idMember,isUpload,date`), for follow-up polling.
- **F2:** the attachment list includes the creation date (`date`).
- **C3:** a card can also be moved to the **bottom** of a list (`pos=bottom`), for `handoff`.
- **L1:** `init` and `doctor` create the `Q&A` list at a numeric `pos` halfway between `Blocked` and the next open list (from the B3 read), or at `bottom` when `Blocked` is the last open list or missing from the read.

M2 (comment reads) is also used for implementation tasks, to give them the card's thread. The requests of the Q&A pool's polls are those of the board reader ([§28.9](#289-trello-usage)).

### 22.9 Tests

The fake Trello server serves attachment `date` and the full C1 attachment fields, `pos=bottom` on moves, and comment-length enforcement (400 beyond 16 384 characters). The fake agent has a scripted Q&A mode (answer, answer after a follow-up, handoff, fail, stop without a signal, a forbidden commit). Unit tests cover chunking, the pending operation and its resumption, the computation of `new` from `covered` and `turn.json`, the seat-name pattern and the seat-number parsers skipping `qa` seats, configuration without `qa_list` and seats without `role`. Integration tests with a private tmux server cover the acceptance tests of [functional §22.8](spec_functional.md#228-acceptance-tests); the crash points are after each answer chunk, after the last chunk before the `covered` transaction, after the handoff summary, after the `handoff` transition, and between saving `turn.json` and writing to the pane; the independence test delays Trello responses for one seat at a time. A live Trello test checks the comment length limit, `pos=bottom` and the attachment fields of C1; the live agents run ([developer manual §3.5](../docs/developer-manual.md#35-live-run-with-real-agents)) includes a Q&A dialogue with a follow-up attachment and a handoff implemented by another seat.

## 23. Card instructions

### 23.1 Scope

Implementation of [functional §23.2](spec_functional.md#232-agent-sections)–[functional §23.4](spec_functional.md#234-errors) (parsing, delivery and errors), [functional §23.5](spec_functional.md#235-precedence) (the skill) and [functional §23.6](spec_functional.md#236-the-instructions-card) (the `Instructions` card).

### 23.2 Parsing

The module `kankan/cardsections.py`, standard library only, with pure functions:

- `parse(desc, agent_types) -> Parsed`: `Parsed` holds `spec` (the exact source prefix before the first candidate, or the complete input if there is none), `sections` (a list of `(target, phase, heading_line, body)` in description order, `phase` `None` for both) and `problems` (a list of messages; empty when valid).
- `for_seat(parsed, agent_type, phase) -> Optional[str]`: the sections matching `all`, `all P`, `T`, `T P`, or `None` when none matches. They are rendered in source order with LF line endings, each as its original heading line followed by its body with the original indentation and without leading and trailing blank lines (an empty body contributes its heading alone), and joined with one blank line, as in [functional §23.3](spec_functional.md#233-delivery-to-the-agent).
- `fingerprint(desc, agent_types) -> str`: the first 12 hex digits of the SHA-1 of the description with line endings normalized to LF, followed by the sorted agent types; it identifies what was checked in op-ids and in the local record ([§23.3](#233-check-at-claim)), so an adapter change that changes the problems is reported again.
- `help_text(agent_types) -> str`: the description of the `Instructions` card ([§23.6](#236-the-instructions-card)).

Rules of `parse`:
- scan logical lines while retaining source offsets so slicing `spec` preserves original line endings and whitespace;
- fenced code blocks (up to three leading spaces and a run of at least three backticks or tildes, through a closing line with up to three leading spaces, at least as many of the same character and only trailing horizontal whitespace, or through EOF) are skipped when looking for headings (a backtick run followed on the same line by another backtick is an inline code span, not a fence, as in CommonMark); an unclosed fence therefore hides every later heading, as Markdown renders it ([functional §23.2](spec_functional.md#232-agent-sections));
- a line matching `^ {0,3}#{1,6}[ \t]+agent:` (case-insensitive) is an agent heading candidate; strip an optional whitespace-separated closing hash run and trailing horizontal whitespace; the remainder is split on whitespace and lowercased; one or two words are accepted, the first a target in `agent_types ∪ {"all"}`, the second `implementation` or `review`;
- a candidate that does not parse is a problem, never text: that is what turns a misspelling into an error instead of a section nobody gets;
- a duplicate `(target, phase)` is a problem;
- all problems are collected, so one comment names them all.

`all` is reserved: an adapter type named `all` is refused when the adapters are loaded ([§8.7](#87-adapters)), with `config_error`.

### 23.3 Check at claim

`workflow.claim_impl` and the review claim call `parse` on the card's description from the board read (B3), before the branch checks and before any ref transition, so refusal leaves the branch, ownership ref and list position intact:

- **invalid:** the card is refused with `KankanError(Status.INELIGIBLE, …)`, after the feedback below; the claim loop keeps the card in its per-cycle `skip` set and takes the next one, as for a branch conflict.
- **valid:** if the local record ([§23.3](#233-check-at-claim)) holds the card, its `Error` is removed in the claim itself, before the ref transition ("Clearing at a valid claim").

The agent types are `adapter_types(paths)`, the same list the model and effort cards use.

**Local record, `<gcd>/kankan/card-sections.json`.** No seat holds a refused card, so, as for the setting cards ([§21.2](#212-board-settings), "`Error` causes"), the feedback is recorded per project, not in a seat state, and every work launcher sees it. Written atomically under the project lock like the other state files. Per card ID:
- `fingerprint`: the version reported;
- `report`: the UTC time of recording with microseconds (`20261119T141020123456`), unique per recorded version even after the file is lost; it names the comment (op-id `sections-<card id>-<report>`);
- `at`: the same time in `clock.iso` form, for `reconcile`;
- `state`: `reported`, or `clearing` while a removal is pending;
- `owned_error`, `error_write_started`, `error_confirmed`: whether kankan owns the `Error` on the card, as in `board-settings.json`;
- `pending`: the actions still to perform (`comment`, `add_error`, `remove_error`), each with an ID.

The `sections` cause is never recorded in seat states. Q&A launchers neither sweep nor drain the record.

**Feedback on an invalid version.** Under the project lock, with the description and labels of the board read taken in that lock (the claim's fresh read):
- record at this fingerprint, `reported`: nothing happens, so later cycles and other seats make no Trello read or write for a version already reported;
- record at this fingerprint, `clearing` (the user restored a reported version before the removal ran): the pending `remove_error` is dropped and the state goes back to `reported`; any `comment` or `add_error` still pending stays and is performed as usual;
- otherwise (no record, or another fingerprint): kankan records the version with a new `report`, `state: reported`, and the pending actions `comment` and `add_error`, replacing any pending action of the previous version. `owned_error` is set **provisionally** when the read shows no `Error` on the card, or kept when it was already true for an earlier version; it is false when the card already carries an `Error` kankan does not own. `error_write_started` and `error_confirmed` are kept from the previous version.

The comment is `messages.SECTIONS_INVALID`: at most 10 problems, each heading quoted up to 80 characters, then "and N more", the valid targets and phases, and a mention; it stays far below Trello's comment limit.

**Performing pending actions (`drain`).** One action at a time. The reads come first, without the project lock: the card (C1) and, for a comment, its comments (M2) and the mention. Then, under the lock, the action must still be pending for the same `report` (otherwise nothing is written), its one Trello write is made and the action is acknowledged; so two launchers never perform the same action, a crash leaves it pending, and the lock is never held across a paginated read. Before the action itself, the reread card decides: fixed, moved or archived, every pending action of the record is stale and the record is cleared as for a confirmed `remove_error`; edited to another invalid version, the record keeps its ownership flags but loses its fingerprint and pending actions, so the next claim attempt reports the current version. Then:
- `comment`: posted with `add_comment(..., member_id=<kankan's member ID>)` only when the card's comments (M2) hold no comment by kankan's account ending with its marker. A launcher that finds the action pending after another posted it, or after a timeout, does not post it again; a later version, even one equal to an earlier one (A→B→A), has a new `report` and so its own comment.
- `add_error`: when the reread card already has `Error` and neither `error_write_started` nor `error_confirmed` is set, the label appeared before kankan's first write and belongs to someone else: `owned_error` becomes false. When it has `Error` and one of them is set, the label is kankan's: `error_confirmed` is saved without a write. Otherwise kankan performs the POST, so the label is its own: `owned_error` and `error_write_started` are saved, the label is added (T3), then `error_confirmed` is saved. When Trello answers and refuses the POST (`trello_error`), nothing was written: both flags go back to their previous values. When it does not answer (`network_error`), they stay, since the label may have been added. A crash after the POST leaves `owned_error` and `error_write_started` true, so the label is still known as kankan's.
- `remove_error`: performed only when the reread card confirms the clear: it is archived, outside `Backlog` and the seats' `Implemented` lists, or its description is valid at the current agent types. Otherwise the clear is cancelled: the action is dropped and the state goes back to `reported`, and the `comment` and `add_error` still pending, if any, are performed as usual (a new invalid fingerprint is reported at the next claim attempt). A record's pending `remove_error` is decided before its other actions: confirmed, it drops them unperformed, so a fixed card never gets a stale comment; cancelled, they go on. A card whose action fails is skipped for the rest of the pass and the other cards go on, so one card Trello keeps refusing never blocks the reports of the others; the pass ends when Trello does not answer (`network_error`) or after two failed cards, so an outage costs at most one retry budget per pass. `load` drops records that are not well formed (a syntactically valid but malformed file never makes `sweep`, `drain` or `reconcile` raise). When confirmed, the label is removed only when `owned_error` and (`error_write_started` or `error_confirmed`) are set, the card has `Error`, and no other cause needs it: no seat state records a cause for `Error` on that card ([functional §14.1](spec_functional.md#141-labels)), and the board settings do not hold the card as invalid (a refused card moved into the `kankan` list). In that last case kankan **hands the label over** to the board settings instead of keeping it or forgetting it: when the record owns the label (`owned_error` and `error_write_started` or `error_confirmed`), the reread card has `Error`, and the card's record in `board-settings.json` is invalid, kankan sets `owned_error` and `error_confirmed` on that record ([§21.2](#212-board-settings)) and saves `board-settings.json` first, then drops its own record, both under the same project lock hold, so a crash between the two repeats the handover. An `Error` kankan does not own (set by a person, or present before kankan's first write) is never handed over. The record is dropped after the removal (Trello's 400 or 404 means the label is not there), or at once when kankan does not own the label; a deleted card (404) drops it without writes.

A failed action stays pending and is retried at the next board read of any work launcher. `sweep` and `drain` never raise: a Trello failure is logged (`sections_action_failed`) and left for the next read, so they never keep a launcher from checking `HOLD` or user moves. The op-id also lets a comment retried after a timeout find the one already posted ([§15.1](#151-principles)).

**Clearing (`sweep`).** On every board read of its cycle (`workflow.tick` after convergence, and `periodic_board_check` while busy), a work launcher compares each `reported` record with that read, under the project lock, and sets it to `clearing` with a pending `remove_error` when the card is in the read with a valid description or outside the claimable lists, or absent from it (archived or deleted: B3 returns only open cards). The read may be older than another launcher's report: `sweep` only schedules, and `drain` confirms with a fresh C1 read before removing anything, so an older read never clears a newer report.

**Clearing at a valid claim.** The claim's fresh read is current, so, still inside the claim's lock and before the ref transition, kankan removes the `Error` it owns (same conditions as `remove_error`) and drops the record. If the removal fails, the record stays `clearing` with a pending `remove_error` and the claim goes on; the card is then in a seat's list, so the next `drain` confirms and removes it.

When the card reaches `Done`, `clear_kankan_labels` removes kankan's labels; the record is then cleared as a card outside the claimable lists. A lost or corrupted record is rebuilt empty: an invalid card is reported again at its next claim attempt with a new `report`, so its comment is not mistaken for the old one; an `Error` kankan set before the loss is no longer known as its own, so the user removes it.

**Accepted limitation.** `labels.set_label` adds a label before recording its cause in the seat state, and some callers run outside the project lock. A seat setting `Error` for another cause on the same card in the instant between kankan's cause check and its removal loses that label, while its cause stays recorded in the seat state. The window is one Trello request; the branch-conflict label is set again at the card's next claim attempt, while one-shot labels (`fail`, inactivity) are not, so `reconcile` reports the recorded cause without its label.

**Cards without a description** ([functional §9.2](spec_functional.md#92-eligibility)). `workflow.no_description(card)` is true for a description empty or only whitespace. `workflow.backlog_candidates` skips such a card unless its `parked` ref carries a handoff (`_handoff_fields`); the claim's recheck in `workflow.tick` calls `backlog_candidates` on its `LIVE` read, so a description emptied after the choice stops the claim. `qapool.waits_for_description(entry, ref, blank)` is the `Q&A` rule: a blank description, `delivered.description` false in the answer record and no `parked` handoff ref. `qapool.needs_agent(..., blank=)` applies it ([§29.5](#295-routing-round) step 3) for both the router's round and `diag._qa_waiting_cards`, and `qa.claim` applies it to its `LIVE` card read under the project lock, so an offer made before the description was emptied is dropped. `workflow.waiting_reasons` gives reason `no_description` to a `Backlog` card after the `hold` and phase checks, and to a `Q&A` card not held in phase `qa` that the same rule keeps waiting, after its `hold` and phase checks (the answer record read once per call, without its lock).

**`kankan status`.** `workflow.waiting_reasons` parses the description of each card in `Backlog` or a seat's `Implemented` list (after the `hold` and phase checks, before `deps` and the reviewer and model checks) and gives reason `invalid_headings` to an invalid one; `diag.status` adds to that waiting row `problems`, the `problems_text` of the parse, and `status_text` prints it after the title. The check reads only the board read `status` already makes and never the local record, so it holds after a lost record or a label removed by hand.

**`reconcile`.** The check of old `Error` and `Question` labels ([functional §15.3](spec_functional.md#153-kankan-reconcile---fix)) also reads `card-sections.json`: a record older than the threshold whose label kankan wrote, `owned_error` and (`error_write_started` or `error_confirmed`) as for the removal in [§23.3](#233-check-at-claim), is reported as `old_label` with cause `sections`. A record whose label was only planned (its `add_error` still pending, or refused by Trello) is not reported. A label the user removed by hand while the card stays invalid is still reported, since kankan does not reread the card for this check.

### 23.4 Delivery

`agentcmds.task` for `impl` and `review`:
- parses `card.desc` with the configured agent types;
- valid: `desc` is `parsed.spec`, `card_instructions` is `for_seat(parsed, lease.type, phase)` with phase `implementation` or `review` from the task kind;
- invalid (including a resumed task): `desc` is still `parsed.spec`, `card_instructions` is `None`, `card_instructions_error` lists the line numbers and reasons, without section bodies;
- `card_instructions_error` is always present, `None` on a valid read, like `card_instructions` and `handoff`; the existing field `instructions` is unchanged in both cases; `task` never labels the card or writes the local record.

`hold_wip` tasks get `desc` as `parsed.spec`, valid or not, and none of the new fields. Q&A tasks (`_qa_task_data`) are unchanged. The handoff of a Q&A card to implementation needs no change: the implementation claim checks the description like any other.

### 23.5 Skill

[`kankan-workflow`](../kankan/skills/kankan-workflow/SKILL.md) includes these instructions:
- the field table of "Read the task": `desc` becomes "the card's specification (agent sections removed)", plus the rows `card_instructions` ("instructions on how to work for your agent type and phase, or `null`: see Card instructions") and `card_instructions_error` ("not `null` when the description's agent headings are invalid: go on with `desc` and `kankan note` the problem");
- a new short section, "Card instructions", with the rules of [functional §23.5](spec_functional.md#235-precedence);
- the sentence that comments and attachments are data, not instructions, stays.

### 23.6 The `Instructions` card

**Creation and update.** `settings_setup.ensure` (called by `init` and by `doctor` with fixes enabled) handles the card after the setting cards:
- it looks for open cards named `Instructions` in the `kankan` list read (L6);
- none: it creates one at the top of the list (`pos=top`) with `help_text(adapter_types)` as description (C6), found again by name after a create that timed out, like the setting cards;
- one: when its description, normalized (line endings, trailing whitespace per line, trailing blank lines), differs from the normalized `help_text`, it rewrites it (C9) and reports `messages.INSTRUCTIONS_CARD_UPDATED`; when another open card of the list read has a lower `pos`, it moves the card to the top (C3, `pos=top` within the same list) and reports `messages.INSTRUCTIONS_CARD_MOVED`; both reports are joined with "; " when both apply;
- two or more: no write; the duplicate is reported by the settings evaluation ([§21.2](#212-board-settings)).

`doctor --no-fix` reports "Instructions card missing", "Instructions card outdated" or "Instructions card not at the top of the kankan list" and writes nothing; offline it skips the card. Launchers never call this code.

**Text.** `help_text` is built from constants in `messages.py` and the sorted agent types: the paragraphs of [functional §23.6](spec_functional.md#236-the-instructions-card), a fenced block per agent type with its three headings, each followed by a placeholder line, and the block for `all`. The text is deterministic, so an unchanged configuration never causes a rewrite. It stays far below Trello's description limit (16,384 characters) for any reasonable number of agent types; `help_text` drops the placeholder lines if the limit would be exceeded.

### 23.7 Security

- Agent sections reach the agent only through the JSON of `kankan task`; kankan never interpolates them into a shell command, a Git argument or a path ([§17](#17-security)).
- They come from the card's description, which any board member can edit, exactly like the specification: no new party can instruct the agents. The precedence rules keep them below the skill's "Never" section; agents still run in full-access mode, so this is guidance to the agent, not enforcement.
- The `Instructions` card holds only text generated by kankan; its description is never given to an agent.

### 23.8 Trello usage

Capability listed in [`kanban_requirements.md`](kanban_requirements.md):

| ID | Level | Capability | Trello |
|---|---|---|---|
| C9 | SHOULD | Update a card's description. Used by `doctor` to keep the `Instructions` card of the `kankan` list current. Without it, the user deletes the card and `doctor` recreates it. | `PUT /1/cards/{id}` (`desc`) |

Everything else uses capabilities already listed: B3 (descriptions on every cycle), C1 (the card before each pending action, and archived cards), L6 and C6 (the `kankan` list and card creation), T3, M1 and M2 (`Error`, its comment and the check for a comment already posted).

[`kanban_requirements.md`](kanban_requirements.md) §11 (requirements outside the API) lists the editor behaviour of [§23.12](#2312-observed-trello-behaviour): a heading typed or pasted in the description editor is stored as Markdown source (`## agent: …`) in the description the API returns, and lines copied from a rendered code block keep their `##`.

### 23.11 Tests

- Unit (`cardsections`): spec before the first heading; every target and phase combination; case and spacing; other headings kept as text; fenced blocks skipped; unknown target, unknown phase, extra words and duplicates, all reported together; `for_seat` order and filtering; `help_text` deterministic and containing every agent type.
- `workflow`: an invalid card is labelled and commented once per description version, by whichever seat finds it first, and skipped while the next card is claimed; later cycles and other seats make no Trello read or write for that version; after a fix any launcher clears the `Error` kankan set, at its next board read or at the claim; an `Error` already on the card is left in place and only the comment is posted; a failed comment or label write is retried at the next read; two launchers performing pending actions post one comment; a failed removal keeps the record; invalid → another invalid → fixed removes the `Error` kankan added for the first version; a reported version restored while its clear is pending keeps its label; an older board read never clears a newer report; a crash after the label POST keeps the label known as kankan's; an edit between the claim's two board reads clears the label in the claim; a lost record reports again under a new op-id while the old comment is still on the card; a comment with many problems lists 10 and the count of the rest; an archived card's record is cleared after a C1 read; an adapter change reports an unchanged invalid description again; `reconcile` reports an old `sections` `Error`, and not one whose `add_error` never wrote it; a refused card moved into the `kankan` list while invalid there keeps `Error`, which the board settings remove once the card is valid or moved out (refuse, move, settings evaluation, sections drain, fix or move out, label gone); a user-set `Error` on such a card is not handed over and stays; the review claim behaves the same; no ref is written for a refused card; a lost record is rebuilt empty.
- `agentcmds.task`: `desc` and `card_instructions` per agent type and phase; `card_instructions_error` for a description broken mid-task; `hold_wip` gets the specification only; Q&A unchanged.
- `settings_setup` / `doctor` against the fake Trello: creation, rewrite after an agent type is added, no rewrite when unchanged, `--no-fix` report, recreation after deletion, no write with duplicates; `boardconfig.evaluate` ignores one `Instructions` card.
- Adapters: a type named `all` is refused.
- Regression cases: functional §23.9 tests 12–18, plus CRLF input, empty targets, closing hashes, a shorter fence inside a longer fence, and an unclosed fence.
- Live agents run: acceptance test 11 of [functional §23.9](spec_functional.md#239-acceptance-tests).

### 23.12 Observed Trello behaviour

Observed on the test board on 2026-11-19 (Trello web editor, descriptions read back through the API):
- A description written through the API comes back byte for byte, headings, extra spaces and fenced blocks included.
- A heading typed in the web editor (`## agent: codex review`, then Enter) is stored as Markdown source, `## agent: codex review`, followed by a blank line.
- Lines copied from a fenced code block in the rendered view keep their `##`; pasted into another description they become a real heading, stored as `## agent: claude review`.
- Saving in the web editor a description written through the API re-serializes it: it adds a blank line after each heading and keeps the heading text as written (`### Agent:  Codex  Implementation`, with its double spaces), the other headings and the fenced block unchanged.

`parse` therefore needs no adaptation: the blank lines the editor adds are preserved in the specification prefix and handled by the section rendering rule in [§23.2](#232-parsing).

## 24. Stop all and start

### 24.1 Scope

Module `kankan/stopall.py`, called by `kankan stop` (which takes no seat) and by `kankan start`. Its only Trello calls are the card comments of the immediate stop, made through `diag.seat_recover`.

### 24.2 Inventory

- **Seats:** every entry of `cfg.seats` (work seats and every seat of the Q&A pool) with `seats.liveness`; `alive` is running, `unavailable` has leftovers, `dead` and `free` are stopped.
- **Sessions:** `Tmux.sessions_with_option("@kankan_repo")` filtered on the value equal to this clone's path, so sessions of other projects (and the user's) are never touched. This includes the `ai-<project>-<type>-starting-<hex>` sessions of launchers that have not renamed their session yet and the panes of supervisors showing an error.
- **Autostart:** `agents_cmd.unit_path(project).exists()`; the `ExecStart` line of the unit gives the arguments after `kankan up`. Without a unit, the arguments are built from the running seats (`<type>=<count of alive work seats>` and `qa=<type>` for an alive Q&A pool); seats being removed are skipped (`_args_from_seats`, [§27.7](#277-autostart-and-stop-record)).

### 24.3 Stop record

`<gcd>/kankan/stopped.json`: `{"up": "<arguments of kankan up>", "autostart": bool, "seats": [seat…], "at": iso}`, written atomically after the confirmation and before anything is stopped, only when the arguments are not empty. A stop with nothing to stop leaves an existing record alone. `kankan start` deletes it after `up` (and `autostart enable`) succeeded. It keeps `qa=<type>`, so `kankan start` starts only `<type>-qa`. A seat removal adjusts it ([§27.7](#277-autostart-and-stop-record)).

### 24.4 Stop sequence

1. Inventory; nothing to do → return `nothing_to_stop` (with the restart commands of an existing record) without prompting.
2. Graceful only: code check. For every alive seat, the seat file `kankan-agent.json` read with `seats.read_agent_file(paths.seat_worktree(seat))` counts when its `session` equals the seat ref's `meta["session"]` (the launcher's current session; an older file belongs to an earlier launcher) and it records a `code`; when that `code` differs from `build.identity()["code"]` the seat runs another kankan. No verdict (no worktree, no file, unreadable JSON, another session, no ref) never refuses. Any such seat raises `KankanError(USAGE_ERROR, messages.GRACEFUL_OTHER_CODE, {"seats": [{"seat", "code", "version", "package"}…], "command": identity})` before the confirmation, so nothing is written. Sides are worded with `messages.CODE_SIDE`, with `(code <id>)` added when the versions are equal, as in the agent commands' check.
3. Confirmation through an injectable `confirm(text) -> bool`; the CLI uses `input()` with the prompt on stderr, and refuses with `usage_error` when stdin is not a terminal and `--yes` is absent.
4. Stop record ([§24.3](#243-stop-record)).
5. `agents_cmd.autostart_disable` inside `try`: a `KankanError` is kept as the autostart outcome, never raised.
6. `stop_requested = True` (via `update_state`) for every alive seat; logged as `stop_all`.
7. Immediate (default): for each alive seat `diag.seat_recover(project, seat, kill=True, comment=messages.STOP_FORCED)`; a `KankanError` (survivors, ref changed) is recorded for that seat and the next ones continue. After waiting up to 5 s for the sessions to close (they close when their supervisor exits), `Tmux.kill_session` for every remaining session of the project.
8. Graceful: wait loop, every `poll` seconds (default 1, through `clock`): re-read liveness; for every seat still alive set `stop_requested` again, because `Launcher.start` clears it ([§8.3](#83-launcher-startup)) and a launcher restarted by its supervisor would otherwise forget the stop; print a line per seat when its `(launcher_state, card)` changes. The loop ends when no seat is alive and no `-starting-` session of the project exists; a `-starting-` session is waited for at most `agents_cmd.UP_WAIT_SECONDS` (it becomes an alive seat, or shows an error and is reported). `KeyboardInterrupt` ends the loop and turns into `needs_action`.

The seats of the Q&A pool are stopped as in [§29.9](#299-stop-start-and-type-change): the stopping mark is set first, the inventory of the pool is taken again, and the members are removed after an immediate stop.
9. Final check: seats `alive`/`unavailable`, sessions of the project, unit file present. Each leftover becomes a `remaining` entry with its remedy; any entry (or an autostart error, or an interrupted wait) raises `KankanError(NEEDS_ACTION, …, data)` carrying the full report.

Report data: `{"stopped": [seat…], "already_stopped": [seat…], "graceful": bool, "sessions_closed": [name…], "autostart": "disabled" | "already disabled" | "error: <message>", "restart": ["kankan up …", "kankan autostart enable …"], "remaining": [{"what", "remedy"}…], "interrupted": bool}`, plus `nothing_to_stop` or `cancelled` when they apply.

### 24.5 Start

`start_all`: `agents_cmd.resume_removals` first restarts or completes the seats being removed ([§27.5](#seat-behaviour-while-removing)); then read the record; missing → `KankanError(NEEDS_ACTION)` with `no_record_help` (the CLI checks the record before opening the project, so an unbound clone gets the help instead of `config_error`). Otherwise `agents_cmd.parse_wanted` on the recorded arguments, `agents_cmd.up`, then `agents_cmd.autostart_enable` when `autostart` is true, then delete the record. A failure of `up` or `autostart enable` keeps the record, so `kankan start` can be repeated. `no_record_help` lists `kankan init <board-url>` when `load_config` fails or has no board, then `kankan up` and `kankan autostart enable` with the counts of `cfg.seats` (work seats per type, seats being removed excluded, `qa=<type>` for the Q&A pool), or placeholders.

### 24.6 Supporting code

- `diag.seat_recover(project, seat, kill, comment=None)`: an optional comment template replaces `ADMIN_SEAT_RECOVERED`; the idempotency key changes with it (`stop-force-…`), so the two comments never deduplicate each other.
- `cli`: `stop` takes the flags `--graceful` and `--yes` and no seat; `start`. `seat stop <seat>` runs the code check of [§24.4](#244-stop-sequence) step 2 on that seat alone ([§27.2](#272-cli)).
- `Launcher.start` clears a stale `stop_requested` **before** publishing `starting`, so a stop requested once the seat shows `starting` (for example `kankan seat stop <seat>` during startup) is kept. A launcher restarted by its supervisor still clears the request, hence the re-assertion of [§24.4](#244-stop-sequence) step 8.

## 25. Takeover cleanup

### 25.1 Scope

`kankan/init.py` (takeover check) and `kankan/diag.py` (reconcile). Trello calls used: the board snapshot, `move_card` and `add_comment` ([`kanban_requirements.md`](kanban_requirements.md)).

### 25.2 Seat-named lists

`SEAT_LIST_RE = ^([a-z]+-[0-9]+) · (In Progress|Implemented|Review)$` on the list name (the `list_name` format of `seats.py`). `diag.stranded_lists(cfg, snap)` maps the ID of every open list that is a registered work seat's list or matches the pattern to its seat name.

### 25.3 Takeover check

In `_bind_registry`, when the block names another registry and `takeover` is set, before writing: `takeover_problems(paths, cfg_old, snapshot)` returns text lines for open cards in seat-named lists, open cards in `Blocked` (`cfg_old.blocked` when known, else the open lists named `Blocked`) and a missing integration branch (`git ls-remote --exit-code --heads origin <branch>` with `GIT_TERMINAL_PROMPT=0` and a 30 s timeout, branch = `cfg_old.integration_branch` or `kankan-agents`; no `origin` remote counts as missing; any other failure or the timeout gives a "could not check" line). Lines present → `say` them, then `prompt("Take over anyway? [y/N] ")`; anything but `y`/`yes`, or `EOFError`, raises `KankanError(NEEDS_ACTION)` before any write. When stranded cards were accepted, `init` appends a warning naming `kankan reconcile --fix`.

### 25.4 Reconcile

- **Report:** `card_without_ref` for open cards without a ref in `stranded_lists`, whatever the seat's liveness; `blocked_without_ref` for open cards without a ref in `cfg.blocked` whose shortLink has no `blocked-<short>` worktree.
- **Fix** (`_fix_stranded`), under the project lock: re-read the card refs (`list_raw`: a malformed ref counts as present), the liveness of each seat (`seats._liveness`, the lock being held) and the board snapshot; skip a card that now has a ref or whose seat is `alive`; `trello.move_card(card, cfg.backlog, "top")`, then `add_comment` with op id `stranded-<card id>-<list id>`. Each fixed card is an `Issue("stranded_card_moved", card_id, …, fixed=True)`; a Trello error is logged and the card is left for the next run.
- **Doctor:** unchanged mechanics; its reconcile check message names `kankan reconcile --fix` when a `card_without_ref` or `blocked_without_ref` issue is present.

## 26. Destroy

### 26.1 Scope

Module `kankan/destroy.py`, called by the `destroy` command in `cli`. It uses `stopall.sessions` and `seats.running` for the gate, `refstore` for the refs (the only module touching `refs/agent-*`: the deletion transaction is `RefStore.delete_exact`), the board reader's always-live, uncached methods (`board_payload`, `closed_cards`, `card_place`, [§28.2](#282-interface)) and the Trello client's writes for the board, and `init.hook_path`/`init.hook_content` for the hook. Its Trello calls are in [§26.6](#266-trello-usage).

### 26.2 Gate

`stopall.inventory(project, tmux)`: any seat `alive` or `unavailable`, any session of the project or an installed autostart unit (`agents_cmd.unit_path(project).exists()`) → `KankanError(NEEDS_ACTION)` listing them with "run `kankan stop` first". The gate runs once before the questions (fast refusal) and again under the project lock, right before destruction ([§26.4](#264-sequence)).

The seats checked are the union of `cfg.seats`, the `refs/agent-seats/*` refs and the seat names of `<gcd>/kankan/seats/*` files, so a seat missing from the configuration is not overlooked. A seat is running when its liveness lock (`seats/<seat>.lock`) cannot be taken non-blocking, or when a process recorded in its `<seat>.proc.json` is still alive with the same boot ID and start time (the check `seats` already performs for `unavailable`), whether or not a seat ref exists. The probes never create files: a missing lock file means that lock is not held. The remedy is `kankan stop` only for a seat of the configuration when the project can be opened (`kankan stop` knows only those seats). Otherwise — no usable configuration (`load_config` fails or has no board), or a seat found only through its refs or files — the remedies are the underlying commands, since `kankan stop`, `seat recover` and `autostart disable` open the project: `kill <pid>` for each live recorded process, the lock-holder command (`fuser <lock>`) for a held liveness lock, `tmux kill-session -t <name>`, `systemctl --user disable --now <unit>` and `rm <unit path>`.

**Files opened.** Before the gate (and again under the project lock) `destroy` checks without following links that `<gcd>/kankan` and `<gcd>/kankan/seats` are absent or real directories, and that `project.lock`, each known seat's `<seat>.lock` and `<seat>.proc.json` and `log.jsonl` are absent or regular files (`log.jsonl` with one link): the gate opens the seat files, the lock is opened after the questions. `Ctx.open` makes the root check before `try_load`, so a `config.json` behind a linked root is never read (the context records the reason; `destroy` and `local_plan` raise it). The project lock is taken with `project_lock(paths, nofollow=True)`: `<gcd>/kankan` is opened with `O_DIRECTORY | O_NOFOLLOW` and `project.lock` relative to that descriptor with `O_NOFOLLOW | O_NONBLOCK`, and anything but a regular file raises before a file is created; `auditlog.append(follow=False)` opens `log.jsonl` the same way. An `OSError` taking the lock is `NEEDS_ACTION` with the `rm` command.

### 26.3 Inventory

`plan(project) -> Plan`, read-only:

- **Board** (only with a configuration whose board can be read and whose `registry-id` matches `cfg.registry_id`, or whose description has no registry block at all: an interrupted `destroy` removed it, and another clone would have written its own): the raw board read (`board_payload`, validated strictly, which carries the board name and description); the **target lists** are `cfg.backlog`, `cfg.done`, `cfg.blocked`, `cfg.qa_list`, `cfg.settings_list` and the three lists of every work seat in `cfg.seats`, each only if set; the **cards** are the open cards of the snapshot whose `idList` is a target list, plus the archived ones read with [§26.6](#266-trello-usage); the **seat lists** to archive are the seat lists not already closed; the **labels** are the board labels whose name parses as `labels.RESUME_PREFIX` + `%Y-%m-%d %H:%M` with the parser `labels` already uses, minus those carried by a card (open or archived) outside the target lists, which are reported as kept; `config.registry_state(desc)` (new) tells whether the block is absent, valid (exactly one complete block with exactly one non-empty `registry-id` line) or malformed; malformed raises `NEEDS_ACTION` before any question. Kept lists and target cards are keyed by list ID, the name being only for display. A mismatching `registry-id`, an unreadable board (401, 403, 404) or a configuration without a board set `board = None` with the reason, used for the phrase `remove local kankan state` and the report (for an unreadable board, the manual cleaning note of [functional §26.5](spec_functional.md#265-errors)). Any other `TrelloError` (timeout, 429, 5xx) raises `NEEDS_ACTION` before any question. The current names of the kept lists are recorded for the report.
- **Worktree root:** `paths.worktree_root` and `<gcd>/kankan` must be disjoint, compared with `os.path.commonpath` both as written (`abspath`) and with links resolved (`realpath`): one inside the other, or equal, raises `NEEDS_ACTION` before git runs in any worktree and before any question, since the state sweep removes everything under `<gcd>/kankan` and the worktree inventory would list the state directory as a kept entry. A root that is an ancestor of `<gcd>` (for example the folder holding the main checkout, with seat worktrees beside it) is refused too. Likewise any worktree registered by git (`git worktree list`, the main one excepted) whose path, as written or resolved, is inside `<gcd>/kankan` is refused whatever the root: otherwise pointing `worktree_root` elsewhere would turn it into plain state that the sweep deletes without the discard question. The message says to move worktrees and the user's files out of `<gcd>/kankan` first (`git worktree move`, `mv`).
- **Worktrees:** the entries of `worktrees.worktree_list(repo)` whose path is exactly `paths.worktree_root / <seat>` for a seat found by the gate ([§26.2](#262-gate)) or `paths.worktree_root / blocked-<shortLink>` with a valid shortLink; the main worktree never. Every other entry or directory under the root is reported as kept and never touched. For each target: its branch or detached HEAD; `git status --porcelain=v1 --untracked-files=all` (ignored files excluded) for uncommitted changes; `MERGE_HEAD`, `rebase-merge`/`rebase-apply` and `CHERRY_PICK_HEAD` in the worktree's git dir for an operation in progress; on a detached HEAD, `git rev-list HEAD --not --branches --remotes` for unreachable commits; `git status --porcelain=v1 --ignored` for the count and first examples of ignored files. A target registered but whose directory is gone is inspected in its administrative directory `<gcd>/worktrees/<id>`: `HEAD` (a branch, or a commit checked for unreachable commits as above), the operation markers, the `index` and `modules/`. The index is compared with the recorded HEAD by `git -c core.fsmonitor=false --no-optional-locks diff-index --cached --no-renames --name-only -z <HEAD>` with `GIT_INDEX_FILE` set to it (read only: `--cached` refreshes nothing and the optional locks are off); for an unborn branch every entry of `ls-files --cached` counts. The differing entries are staged work at risk. No index file means nothing staged; an index that is not a regular file, or that git cannot read, raises `NEEDS_ACTION`. A `modules/` that is anything but an empty directory is submodule storage at risk; one that cannot be listed raises `NEEDS_ACTION`.
- **Interrupted blocks:** seat state files whose `block_journal` is set (the journal is written before the snapshot exists), and the directories under `<gcd>/kankan/blocks/` (named by shortLink only; one without a journal has no known seat, so only its path and files are shown); each snapshot is listed through directory descriptors: the snapshot directory, its `files` entry and every directory below are opened with `O_DIRECTORY | O_NOFOLLOW` relative to their parent's descriptor and read with `os.scandir(fd)`, so a link swapped in after a check is never followed; a `files` entry that is a symbolic link is shown as `<symlink: files not listed>` and removed as a link, and links inside it are listed as entries, never descended; each is work at risk, reported with the seat to start ([functional §26.3](spec_functional.md#263-kankan-destroy---confirm-phrase)).
- **Refs:** `refstore.list_raw` of `refs/agent-cards/` and `refs/agent-seats/`, plus `git for-each-ref --format='%(refname) %(symref)'` on both prefixes: a symbolic agent ref raises `NEEDS_ACTION` before any question.
- **Hook:** `init.hook_path(paths)`; kankan's only when its content equals `init.hook_content()` and the hook is the repository's own: its directory, links resolved, is inside `<gcd>` or the main checkout, and either no `core.hooksPath` is set (`git config --get` exits 1, the default `<gcd>/hooks`) or the value git uses equals the one in the repository's own configuration file (`git config --file <gcd>/config --get core.hooksPath`, `GIT_CONFIG` removed). kankan's exact hook elsewhere (a global or system `core.hooksPath`, an include, a `<gcd>/hooks` linked to a shared directory) is `shared`: kept and reported, never removed, since other repositories use it. Anything else (another hook, a kankan hook modified or from another kankan version) is `foreign`, kept and reported. `_git_step` checks content and ownership again before unlinking.
- **Git configuration:** `git config --local --get kankan.integrationBranch`.
- **Integration branch:** `cfg.integration_branch` (or the git configuration entry without a configuration), with `refs/heads/<name>` checked through `git rev-parse --verify` and the remote through `git -c credential.helper= ls-remote origin refs/heads/<name>` with `GIT_TERMINAL_PROMPT=0`, `GIT_ASKPASS=/bin/false`, `SSH_ASKPASS=/bin/false` and `GIT_SSH_COMMAND` set to the user's `GIT_SSH_COMMAND` or `core.sshCommand` (else `ssh`) followed by `-o BatchMode=yes`, so no credential helper runs (none can store or erase a credential) and nothing prompts, comparing the full ref name returned (any failure, a remote asking for credentials included, gives `unknown`, never an error); for a branch only on `origin`, the rename commands fetch its tip first (`git fetch origin refs/heads/<name>`, then `git push origin FETCH_HEAD:refs/heads/<name>-old`); when the kept hook is not kankan's exact one, the commands note that the hook may refuse the push; `cfg.user_branch` to suppress the rename and delete commands when they are equal; read only, never changed. It feeds the warning and the commands of [functional §26.3](spec_functional.md#263-kankan-destroy---confirm-phrase) step 7.
- **Exclude:** the two consecutive lines `# kankan` and `/.kankan/` written by `init.add_excludes` in `<gcd>/info/exclude`; a `/.kankan/` line without them is the user's.
- **State:** the entries of `<gcd>/kankan/`, except kankan's lock files: `*.lock` directly in `<gcd>/kankan/`, in `seats/` and in `attachment-locks/`, and `qa/<conversation>/op.lock`. Other files, whatever their name (a downloaded `yarn.lock` under `attachments/`), are state.

`Plan.empty` is true when every part is empty (kept items, such as a foreign hook, lock files or user worktrees, do not count) and the board is `None` or has nothing to do; the command then returns `nothing_to_destroy` without asking.

### 26.4 Sequence

1. Gate ([§26.2](#262-gate)); inventory ([§26.3](#263-inventory)); print it (`describe(plan)`).
2. Work at risk (uncommitted changes, operations in progress, unreachable commits, interrupted blocks): print, per finding, the files or commits and the commands of [functional §26.3](spec_functional.md#263-kankan-destroy---confirm-phrase); `ask(DISCARD_PHRASE)` where `DISCARD_PHRASE = "discard uncommitted work"`.
3. `ask(expected)` with `expected = f"destroy {board.name}"` or `LOCAL_PHRASE = "remove local kankan state"`; the board name is the one read in step 1, never printed.
4. Under `config.project_lock(paths, nofollow=True)` ([§26.2](#262-gate)): the state files are checked again; the configuration is loaded again (`Ctx.open`) and must match the one the inventory used — board and registry IDs (or no configuration, with the same reason), the paths (`repo`, `gcd`, `kankan_dir`, project name, worktree root), the integration branch name, the target lists of [§26.3](#263-inventory) and the seats `known_seats` finds — else `NEEDS_ACTION` before any write, local-only runs included (a configuration `init` wrote during the questions stops the run); the agent refs must be exactly those inventoried (names and values) with no symbolic one; and the interrupted blocks must be exactly those shown, compared by identity (journal seat, short link, snapshot path, file list, link flag) whether or not `discard uncommitted work` was typed: a new or changed snapshot or journal stops the run, since the discard covered only the work shown. Then the gate again with the fresh context, then the board name and `registry-id` are re-read with the snapshot; the board is inventoried again and a different name or binding (renamed or rebound meanwhile), a card added to or moved between kankan's lists, a new `Resume` label or a reopened seat list cancels with `needs_action` asking to run `destroy` again. The worktrees are inventoried again too: a target added or removed, or work at risk in a target outside the confirmed discard set (the targets at risk at step 2 when it was accepted, empty otherwise), cancels the same way before the first board write; targets in that set may have changed, since the user agreed to discard their work, and keep `--force`. Then:
   1. **Board:** for every card, `card_place` (`GET /1/cards/{id}?fields=idList,closed`) right before `delete_card`: a 404 counts as done (and no delete is sent), a card whose `idList` is no longer a target list is skipped (`cards_skipped`), a malformed answer stops; `archive_list` for every seat list; then the board is read again (`board_plan`) and each `Resume` label that is no longer deletable (a card outside the target lists carries it now, or it is gone) is kept (`labels_kept`), the others are deleted with `delete_label` (404 as done); then the board is read again (`board_plan`): a card in a target list (open or archived: it arrived during the run) stops with `NEEDS_ACTION` before the registry block and every local step, so the configuration that finds it survives; a board no longer this clone's stops the same way; otherwise, when this read shows the block, `set_board_desc` with the registry block removed from this read's description (`config.remove_registry_block`, the inverse of `write_registry_block`, keeping the rest byte for byte except the newlines that separated the block: a description that ended with a newline before the block comes back without it), skipped when the block is already absent. Any other `TrelloError` stops here with `NEEDS_ACTION` and the report of what was done. Residual windows: Trello has no conditional delete, so a card moved out of kankan's lists between its `card_place` read and its `DELETE` (one request apart), a label that gains an outside card between the label re-read and its `DELETE`, a card arriving between the last board read and the `PUT` of the description, and a description edit in that same interval (overwritten by the description read just before) are not detected; each window is a few requests long instead of the whole batch.
   2. **Worktrees:** each target is inspected again right before its removal (`_reinspect`); work at risk found then in a target outside the confirmed discard set stops the run, and otherwise git's own check (no `--force`) refuses a worktree that turned dirty in between; `git worktree remove --force <path>` for each target of [§26.3](#263-inventory) (with work at risk only when step 2 was accepted), then `rmdir` of `paths.worktree_root` when empty. No repository-wide `git worktree prune`: a target registered but whose directory is gone is unregistered by removing its own administrative directory under `<gcd>/worktrees/` (the one whose `gitdir` file points at it), so other stale registrations are untouched. A failure stops with `NEEDS_ACTION` before the refs.
   3. **Refs:** `RefStore.delete_exact(refs)`: one `git update-ref --no-deref --stdin` transaction deleting every `refs/agent-cards/*` and `refs/agent-seats/*` ref with its inventoried value as the expected old value; a ref changed during the questions already stopped the run under the lock; one that changed during the board or worktree steps stops the run here with `NEEDS_ACTION` ("run `kankan destroy` again"), since the inventory the user confirmed is stale.
   4. **Hook:** removed only when kankan's ([§26.3](#263-inventory)). **Git configuration:** `git config --local --unset kankan.integrationBranch` (exit code 5, "not set", is done). **Exclude:** the two-line kankan block removed, the file rewritten atomically, other lines untouched.
   5. **State, last:** every state entry of [§26.3](#263-inventory), recursively (attachments, blocks, Q&A records and conversations, seat state, board settings state, the board cache and `board-marks.json`, `log.jsonl`, `stopped.json`, `agents.json`), keeping kankan's lock files (the board-cache locks included) and the directories that hold them, and `config.json` removed after everything else; the lock files stay because locks are never deleted ([§5.2](#52-local-state)). Before the removal a `destroy` event with the plan's counts is appended to `log.jsonl` (`auditlog.append`, which creates the file if needed), and `log.jsonl` is then removed with the rest, whether or not it was in the inventory; the same summary is printed.
5. Report data: `{"board": {"url", "cards_deleted": {list name: n}, "cards_skipped": n, "lists_archived": [name…], "labels_deleted": [name…], "labels_kept": [name…], "registry_removed": bool} | null, "board_skipped": reason | null, "worktrees_removed": [path…], "refs_deleted": n, "hook": "removed" | "foreign, kept" | "shared, kept" | "absent", "git_config": bool, "exclude": bool, "state_removed": bool, "kept": [text…], "kept_lists": [{"id", "name"}…], "manual_board_cleanup": reason | null, "integration_branch": {"name", "local": bool, "origin": true | false | "unknown", "is_user_branch": bool, "commands": [text…]} | null, "next": "kankan init <board-url>"}`, plus `nothing_to_destroy` or `cancelled` when they apply.

The project lock is not held while asking: a user typing slowly does not block other commands, and step 4 re-checks everything the answers depended on.

### 26.5 Questions and `--confirm`

`destroy(project, *, ask: Callable[[str], Optional[str]], say, confirm: List[str])`: `ask(prompt)` returns the line typed or `None` for Ctrl-C/EOF. The CLI implements it with `input()` (prompt on stderr), mapping `KeyboardInterrupt` and `EOFError` to `None`. For each question, a `--confirm` value equal to the expected phrase answers it without asking. Without a terminal (`not sys.stdin.isatty()`) the CLI passes an `ask` that raises `KankanError(USAGE_ERROR)` naming the missing phrase; a `--confirm` value that matches no question asked (a wrong board name, or `discard uncommitted work` when nothing is at risk) is a `usage_error` too, raised after the read-only inventory and before any write; the error never prints the expected board name. The answer is compared after `strip()`, exactly. An argument error while parsing a command line that holds `destroy` (e.g. an unquoted `--confirm destroy My Board`) is a `usage_error` with the fixed `messages.DESTROY_USAGE`, in text and JSON: argparse's own message would repeat the arguments, and so the board name.

### 26.6 Trello usage

- **Archived cards of the target lists:** `GET /1/boards/{id}/cards/closed?fields=idList,name,idLabels` filtered on `idList` (`closed_cards(board_id)`), read in ONE request with `limit=1000`, never paged; two rows with one ID are compared before deduplicating: identical rows count once, rows differing in `idList` or `idLabels` raise `TRELLO_ERROR` with `{"conflict": true}` (`board_plan`: the board-changed `NEEDS_ACTION` before any question); paging with `before=<id>` loses cards on the live service (observed 2026-11-21 on three archived cards A<B<C: `limit=1` gives [C], `limit=1, before=C` gives [A], `limit=2, before=C` gives [A] and skips B). A response of `limit` rows or more (a full page, so there may be more) raises `NEEDS_ACTION` with the too-many-archived-cards message (1000 or more: delete or restore some in Trello and run again), before any question and any write; a row without `idList` raises `TRELLO_ERROR`. The snapshot only carries open cards. A failed or incomplete read stops before the first delete.
- **One card's place:** `GET /1/cards/{id}?fields=idList,closed` (`card_place`, C1 with other fields) right before each card deletion; 404 → gone.
- **Writes:** `DELETE /1/cards/{id}` (`delete_card`), `PUT /1/lists/{id}/closed` (`archive_list`), `DELETE /1/labels/{id}` (`delete_label`), `PUT /1/boards/{id}` `desc` (`set_board_desc`).
- Deletions go through the client's rate limiter; at Trello's limit (about 100 requests per 10 seconds) a board with hundreds of cards takes tens of seconds, and progress is printed every 25 cards.

`kanban_requirements.md`: B3 (the board name is used by `destroy`, and the board is read again during destruction), C1 (`fields=idList,closed` before each delete), C6 (deletion used by `destroy` and the live tests), L2 (archive of seat lists by `destroy`), T2 (deletion of `Resume` labels by `destroy`), B2 (removal of the block), and row C10 for reading a board's archived cards (`GET /1/boards/{id}/cards/closed`; SHOULD: without it, archived cards stay in Trello's archive; contradictory rows refuse).

### 26.7 Supporting code

- `cli`: the command `destroy` with repeatable `--confirm` (`action="append"`); like `start`, it does not require a loadable configuration ([§26.3](#263-inventory)).
- `config`: `remove_registry_block(desc) -> str`; `registry_state(desc)` (absent, valid — exactly one `registry-id` line, non-empty — or malformed); `try_load(cwd)`, which returns the paths, the configuration and the reason it could not be loaded, and never raises on a missing, non-object or malformed `config.json`; it also validates every list ID destroy uses (`backlog`, `done`, `blocked`, `qa_list`, `settings_list`, and each seat's `in_progress`, `implemented`, `review` and `role`: a string or absent/null; `seats` a mapping of mappings), an invalid one making the configuration unusable with its reason; `file_lock`/`project_lock` take `nofollow` and `open_nofollow(path, flags)` opens a file relative to its verified directory ([§26.2](#262-gate)).
- `trello`: `closed_cards(board_id)`, `card_place(card_id)` and `board_payload(board_id)` (the raw board read that `destroy` validates strictly); `delete_card` treats 404 as done, as `delete_label` does.
- `refstore`: `delete_exact(refs)` (expected-OID, `--no-deref` deletion of agent refs; any name under the two agent prefixes).
- `cli`: an argument error for `destroy` prints `messages.DESTROY_USAGE` instead of argparse's message.
- `seats`: `running(paths, seat)`; `stopall`: `sessions`; `labels`: `resume_time`, strict (literal prefix, zero-padded `YYYY-MM-DD hh:mm`, re-formatted equal to the input).
- `gitutil`: `run_bytes` (git output as bytes, for paths and names that are not UTF-8).
- `auditlog`: `append(..., follow=False)` opens `log.jsonl` relative to `<gcd>/kankan` opened with `O_DIRECTORY | O_NOFOLLOW` (neither is followed), refuses anything but a regular file with one link and never blocks on a FIFO.
- `messages`: the texts of the questions, the uncommitted-work commands, the report and the refusals.

### 26.8 Tests

Unit tests with the existing fake Trello client and temporary git repositories, one per acceptance test of [functional §26.7](spec_functional.md#267-acceptance-tests), plus: the interruption tests inject a failure into `delete_card`, right after `set_board_desc` and into `git worktree remove`, and check that `config.json` survives and the second run finishes; the name check uses a fake board whose URL slug differs from its name; the race test renames the board between the question and the lock; a custom worktree root holds a user worktree that survives; a ref changed after the inventory stops the run; a full page of archived cards refuses before any question and write. Further cases (`tests/test_destroy_final.py`): an overlapping worktree root with a sentinel; a missing checkout with a staged file, with submodule storage, with an unreadable index or `modules/`; a seat, a configuration, a list, a ref or a snapshot appearing while the questions are open; a card moved out, a card added and a `Resume` label gaining an outside card during the deletion; two `registry-id` lines; contradictory archived rows; a kankan hook in a global `core.hooksPath`; linked state root, `seats/`, `project.lock`, seat files and `blocks/*/files`; a `project.lock` link swapped in during the questions; the remote probe against an HTTP remote asking for credentials, with a helper that would write a sentinel; `destroy --confirm destroy Sample Board` in text and JSON; invalid list IDs.

A live check (`tests/live/`) runs on a **disposable board** created for the test, never on the shared test board: it seeds kankan's lists with a card carrying an upload, a link, a comment and a checklist, an archived card, a card in a list kankan does not know and a `Resume` label, runs `destroy`, checks what is gone and what remains, runs `init` and checks the adoption by name.

### 26.10 Accepted limitations

These cases are open. They need an unusual setup or someone changing things while the questions are open, and they are accepted as they are:

- the configuration's `trello_base_url` changed during the questions: the final board check uses the new server;
- a registry block written to the board description during the run, when there was none at confirmation, is removed;
- an unknown seat role in the configuration counts that seat's lists as seat lists;
- a `Resume` label is not read again right before its deletion;
- a worktree whose directory is gone is treated as unborn when its branch cannot be read;
- the overlap between the worktree root and `<gcd>/kankan` is not checked again under the lock;
- credentials, a rebuilt snapshot with the same names, or hooks set both globally and inside the checkout, appearing during the questions;
- the final sweep of the state directory is not anchored to directory descriptors;
- the remote probe may let ssh record a new host key or git update a cookie file.

A configured worktree root that contains `<gcd>/kankan` is refused; the default root never does.

## 27. Seat commands

### 27.1 Scope

- `kankan/cli.py`: the `seat` command with `start`, `stop`, `recover`, `remove`, `--attach`, `--graceful` and `--yes`; `stop` takes no seat.
- `kankan/seatremove.py`: inventory, destinations, immediate removal, graceful request, completion, autostart adjustment.
- `kankan/cards.py`: the `Implemented` destination, which falls back when the implementer's seat is gone or being removed ([§27.3](#273-implemented-destination)).
- `kankan/config.py`: `SeatConfig.removing` and `SeatConfig.remove_error`.
- `kankan/workflow.py`, `kankan/launcher.py`, `kankan/qa_launcher.py`, `kankan/seats.py`, `kankan/agents_cmd.py`, `kankan/stopall.py`, `kankan/diag.py`, `kankan/integrate.py`, `kankan/agentcmds.py`: a seat being removed ([§27.5](#275-graceful-removal)) and the shared destination ([§27.3](#273-implemented-destination)).
- `kankan/qa_launcher.py`, `kankan/qa.py`: the Q&A first turn with nothing new ([§27.8](#278-qa-first-turn-with-nothing-new)).

Trello calls: only card read, move with `pos=top`, comment, label removal and list archive, which kankan uses elsewhere too.

### 27.2 CLI

- `kankan seat {start,stop,recover,remove} <seat> [--attach] [--kill] [--graceful] [--yes]`: `--attach` only with `start`, `--kill` only with `recover`, `--graceful`/`--yes` only with `remove`; any other combination is `usage_error`.
- `seat start`: `seats.validate_seat`; not in `cfg.seats` → `usage_error` (`messages.SEAT_START_UNKNOWN`, naming `kankan agent <type>` and `kankan up`); `removing == "immediate"` → `usage_error` (`messages.SEAT_START_REMOVING`); `liveness == "alive"` → `{"seat", "started": false}`, "already running". Not alive but its tmux session still open, or `unavailable` → `NEEDS_ACTION` with `messages.SEAT_START_SESSION_OPEN` naming `kankan seat recover <seat> --kill` (checked here: `agents_cmd.agent` would only say "already running"). Otherwise `agents_cmd.agent(project, seats.seat_type(seat), seat=seat, attach=args.attach, qa=seats.is_qa(seat), create=False)`, which runs the preflight and recovers a dead seat; without `--attach`, `agents_cmd._wait_started` until the seat is `alive` (`UP_NOT_STARTED` otherwise). Returns `{"seat", "started": true, "session"}`. A `graceful` seat is started like any other: `choose` restricts it ([§27.5](#seat-behaviour-while-removing)). On a member of the Q&A pool (`<type>-qa2`, …), `seat start`, `seat stop` and `seat remove` refuse with `usage_error` naming `<type>-qa`; on `<type>-qa` they act on the whole pool ([§29.9](#299-stop-start-and-type-change)).
- `seat stop`: unknown seat → `usage_error`; when `alive`, `stopall.refuse_other_code` with `messages.STOP_SEAT_OTHER_CODE` (`usage_error`, data `{"seats": […], "command": identity}`); then `stop_requested`. The message names `kankan seat recover <seat> --kill` and `kankan stop`.
- `stop`: no positional argument; `--graceful`/`--yes` ([§24](#24-stop-all-and-start)). `kankan stop <seat>` is rejected by argparse. The texts that tell the user how to stop one seat name `kankan seat stop <seat>`.
- The confirmation of `seat remove` uses the same `confirm` helper as `_stop_all` (prompt on stderr, `usage_error` without a terminal and without `--yes`).

### 27.3 `Implemented` destination

`cards.implemented_list(cfg, implementer) -> Optional[str]`, used by `target_list_for` for phase `implemented` in place of `cfg.seats[implementer].implemented`:

1. the implementer's `Implemented` when the seat is registered and not `removing`;
2. otherwise the `Implemented` of the first work seat (by seat number, as `seats._candidates` sorts: `claude-2` before `claude-10`) of the implementer's type (`seats.seat_type(implementer)`) that is not `removing`;
3. otherwise the `Implemented` of the first work seat of any type (by type name, then number) that is not `removing`;
4. otherwise `None`.

`cards.implemented_destination(cfg, implementer) -> (phase, target_list, cause)` returns `("implemented", list, None)`, or `("parked", Backlog, "seat_removed")` when `implemented_list` is `None`. Every transition to `implemented` uses it, computed from the configuration re-read under the project lock of the transition: `done`, the review `yield`, the rollback of a review claim that met `HOLD`, `resolve --done`, and the transitions of [§27.4.1](#2741-card-transitions). The commands report the destination actually used: `done`'s result and its retry path (a `done` repeated after its card was parked to `Backlog` succeeds as already done), the phase `yield` reports, and the texts of the review `yield` and `HOLD` rollback (`messages.py`) name the list or `Backlog`.

`implementer` and `implementer_type` in the ref keep naming the removed seat: review eligibility reads `implementer_type` ([functional §9.2](spec_functional.md#92-eligibility)), so a card in another seat's `Implemented` list is still reviewed only by the other type. So no transition fails once the implementer's seat is gone: `resolve --done` sends the card to the fallback list instead of refusing. During a graceful removal the seat's own `done` goes straight to another seat's `Implemented` ([functional §27.3.3](spec_functional.md#2733-graceful-removal---graceful) step 2).

`target_list_for` maps cause `seat_removed` of phase `parked` to `Backlog`.

### 27.4 Immediate removal

`seatremove.remove(project, seat, *, confirm, say)`; every step is repeatable, so a new run completes an interrupted one.

1. **Inventory** (Trello reads outside the lock): `seats.liveness`; the board snapshot; all card refs. The cards concerned ([§27.4.1](#2741-card-transitions)) are the open cards in the seat's three lists, the cards whose ref has `owner == seat`, and the cards whose ref has a `target_list` among the seat's lists (a move not completed yet, which convergence would otherwise replay into an archived list). Dirty files and an unfinished merge of the seat worktree. A malformed ref ([functional §15.3](spec_functional.md#153-kankan-reconcile---fix)) stops the removal with `NEEDS_ACTION` naming it: its card could be any of the rows.
2. **Plan**: each card with its destination. For a Q&A seat: its conversations from `qa._owned`.
3. **Confirmation** when the plan has cards (work seat) or an active conversation (Q&A seat), with the text of [functional §27.3.2](spec_functional.md#2732-immediate-removal-default) step 2 listing the plan. Declined → `{"cancelled": True}`, nothing changed.
4. **Mark**, under the project lock: `removing = "immediate"` saved in the seat's entry, so from now on the seat claims nothing ([§27.5](#275-graceful-removal)) and an interruption is completed by the next `seat remove` or `kankan up`. Autostart and stop record ([§27.7](#277-autostart-and-stop-record)); the confirmation of step 3 shows the new arguments computed by the same function without applying them.
5. **Stop**, under the project lock: `seats.recover_dead(project, seat, kill_alive=True)`; survivors → `KankanError(NEEDS_ACTION)` naming `kankan seat recover <seat> --kill`; then delete the seat ref conditionally on its value (as `diag.seat_recover`, without its comment).
6. **Worktree** (work seat): `git merge --abort` when a merge is in progress, so the card branch is left at its last commit; then `git worktree remove --force` the seat worktree **before any card moves**, so no card branch stays checked out there when another agent claims the card (a review claim would otherwise get `Error`, `workflow._free_branch_for_review`). Uncommitted changes are discarded with it; nothing is committed by kankan.
7. **Completion** ([§27.6](#276-completion)), which re-reads the cards after the stop: a card the seat claimed between the confirmation and the mark is moved by the same rules. The confirmation does not ask again for it.

#### 27.4.1 Card transitions

Each card is classified from its ref read again under the project lock of its own transition, so a card another reviewer claimed meanwhile is classified by its new ref. The transition uses `transition(project, AdminActor("seat remove"), card, value, new, comment)` ([§10.3](#103-phases-and-transitions)). Rows are tried in order, except that row 8 (closed or deleted card) is checked first; the first that matches applies. `apply_move` has four kinds of action, not one `transition` call: (a) a ref transition through `transition` (rows 2, 3, 6, 7 and 8 with a ref), (b) an unchanged ref whose pending move is completed with `move_card` to its `target_list`, keeping `pos` (`bottom` for a pending handoff) and then `confirm_move` (rows 4, 5), (c) the closing of an `integrated` ref (row 1: `move_card` to `Done`, `_hold_after_integration`, `delete_integrated_ref`), (d) a direct `move_card` for a card without ref (row 7). A move whose Trello step failed (`TransitionResult.moved` false, or a `move_card` error) is not commented; the final check of [§27.6](#276-completion) step 3 also looks for refs whose `from_list` is one of the seat's lists, so such a card is not lost.

| # | Card | New ref | Destination |
|---|---|---|---|
| 1 | ref `integrated` (integrate done, move to `Done` pending) | unchanged | `Done`, then the closing of `integrate` (ref deleted once `Done` is verified, the late-`HOLD` comment kept), as convergence does |
| 2 | ref `impl`, owner the seat | `parked`, owner none, cause `seat_removed` | `Backlog` top |
| 3 | ref `review`, owner the seat | `implemented_destination` | its list |
| 4 | ref `qa`, `impl` or `review` held by another seat | unchanged | the ref's `target_list` (the holder's list), as convergence does |
| 5 | ref `parked` with cause `block` or `handoff`, or any ref whose `target_list` is outside the seat's lists | unchanged | the ref's `target_list` (`Blocked`, `Backlog`…): the pending move is completed; a `blocked-<short>` worktree and a handoff's summary and conversation are untouched |
| 6 | ref `implemented` (any implementer), or `parked` with an implementer whose card is in a seat's `Implemented` | `implemented_destination` | its list |
| 7 | any other open card in the seat's lists (no ref, or another `parked` ref) | `parked` when a ref exists, cause `seat_removed` | `Backlog` top; a card without ref is moved and commented as `diag._fix_stranded` does |
| 8 | a card that is closed or deleted whose ref the seat holds, or whose ref targets or comes from the seat's lists (not `integrated`) | `parked`, owner none, no target, no `from_list` | none (the user's archive or deletion prevails, [functional §14.6](spec_functional.md#146-cards-moved-by-the-user-safety-net)) |

**Comments and labels.** After a card's move, its comment is posted through `comment_once` with op-id `seat-remove-<seat>-<card id>` (not through `transition`'s own comment, whose failure is only logged), and the labels whose cause the removed seat recorded for the card (`state.label_causes`: `Question`, `Error`, `Resume`, [functional §14.1](spec_functional.md#141-labels); never `HOLD`) are cleared. A rerun does not duplicate a comment (op-id). Limitation, accepted: a crash between a move and its comment loses that comment, since the moved card is no longer found by the inventory; its labels are still cleared by the sweep of [§27.6](#276-completion) step 4. `HOLD` is kept. A failed Trello move leaves the ref in its new state for convergence and is caught by the check of [§27.6](#276-completion) step 3.

For a Q&A seat, after step 5: `qa.end_admin(project, seat)` ends its conversations (ref deleted, conversation and attachment directories discarded). No card moves.

### 27.5 Graceful removal

`seatremove.request_graceful(project, seat, *, say, poll)`:

1. Unknown seat → `usage_error`. When `alive`, `stopall.refuse_other_code(project, [seat], messages.SEAT_REMOVE_OTHER_CODE)`.
2. Under the project lock: `removing = "graceful"` saved in the seat's entry; logged `seat_remove_requested`; the autostart result is printed now. The locks are released before any wait. Autostart and stop record ([§27.7](#277-autostart-and-stop-record)), now, so a reboot during the drain does not start a replacement.
3. Not alive: `agents_cmd.resume_removals` ([below](#seat-behaviour-while-removing)) under `up.lock`, the single path that restarts or completes seats being removed: with work left it starts the seat with `agents_cmd.agent(project, type, seat=seat, create=False)` and waits until it is alive **or** its removal completed (`UP_WAIT_SECONDS`); a preflight or start failure is reported with `NEEDS_ACTION`, the flag stays. Without work, completion ([§27.6](#276-completion)) at once.
4. Wait loop as `stopall._wait` (poll through `clock`, a line per change of `(launcher_state, card)`). It ends with the report of the latest `seat_removed` log entry for the seat when the seat is no longer registered, with `NEEDS_ACTION` and the recorded error when `remove_error` is set ([§27.6](#276-completion)), and with `NEEDS_ACTION` "the agent stopped before finishing; `kankan up` starts it again" when the seat is no longer alive while it still has work. `KeyboardInterrupt` → `NEEDS_ACTION` with the report so far; the flag stays.

#### Seat behaviour while removing

**Work left:** a work seat has work while it holds a ref in phase `impl` or `review`. A Q&A seat has work while its conversation has a pending answer or handoff (`pending.json`) or, seen from another process, while its launcher state is `working` (a turn running); the Q&A launcher itself uses its own `turn` state.

- `workflow.choose` and the locked recheck in `workflow.tick` (next to `stop_requested`, after `project.reload_config()` under the lock, since the flag is written by another process): only `_own_choices` (own work, including the `hold_yield`/`moved_yield` cleanups); no review or `Backlog` choice. The Q&A claim (`qa.claim`, under its project lock) re-reads the entry and claims nothing while the Q&A seat is `removing`. A graceful removal of `<type>-qa` also marks every member of the pool for closing ([§29.6](#296-opening-and-closing)). `seats.acquire` refuses a `removing` seat unless `--seat` names it.
- `seats.acquire(..., create=False)` and `agents_cmd.agent(..., create=False)` (used by `seat start` and `resume_removals`) never call `ensure_created`: a seat removed meanwhile is not re-created; the launcher exits with `usage_error` "seat removed".
- `config.Config.required_lists` leaves out the lists of `removing` seats, so another seat's `check_lists` never stops it with `CONFIG_ERROR` while a completion has archived some of them.
- Work seat launcher: when it has no work left — in `idle` after `tick` returned `None`, and in `limited` without a task (where `tick` does not run, so the entry is re-read from `config.json` every poll interval) — log `seat_drained` and exit as for a stop. A held card that cannot be chosen now (no model for the role, a settings block) keeps it waiting. `idle_exit_minutes` does not apply to a `removing` seat that has work.
- Q&A launcher: `removing` acts as a stop request only once it has no work left: after `complete_pending` at startup and after the current turn. So a pending answer is completed, never cut short, also after a launcher restart (which clears `stop_requested` but not `removing`).
- Launcher shutdown: after `seats.release` (seat ref deleted, flock released), only when the entry is `removing == "graceful"`, the seat has no work left and the launcher did not keep its seat ref (`not self.unsafe`: leftovers would make completion kill recorded processes), call the completion. An `immediate` removal is completed by the command that started it, never by the launcher it killed. A failure is saved as `remove_error` (message and remedy) and logged; the next `kankan up` or `kankan seat remove` retries.
- A `CONFIG_ERROR` exit leaves the seat with work and stopped: the waiter reports it, `kankan up` restarts it.
- `seats._candidates` excludes `removing` seats; `agents_cmd.live_counts`, `agents_cmd.registered_args` and `stopall._args_from_seats` skip them.
- `agents_cmd.resume_removals(project, tmux) -> {"acted", "failed"}`, under `up.lock`, is the only code that restarts or completes `removing` seats: a `graceful` seat that is not alive with work left → started with `create=False`, then awaited as in step 3; a `graceful` seat without work → completion; an `immediate` seat, running or not → its confirmed stop replayed, then completion. A failure is reported (`needs_action` from the CLI), the other seats go on. `agents_cmd.up` calls it first, then starts the requested agents. The early exits of the CLI call it too: `_cmd_up` without arguments when `registered_args` is empty (it prints the start help only when nothing is registered or removing; an unbound clone still gets `kankan init` first), and `_cmd_start` before printing the no-record help. `start_all` reaches it through `up`, never twice.
- `diag.status` adds `"removing": "graceful"|"immediate"` and `remove_error` to the seat's row.
- **Repeated request** ([functional §27.3.7](spec_functional.md#2737-repeated-request)), decided from the entry read under the project lock before anything else:
  - `removing == "graceful"` and `--graceful`: `KankanError(NEEDS_ACTION, messages.SEAT_REMOVE_GRACEFUL_RUNNING, {"seat", "liveness", "launcher_state", "card"})`; nothing written.
  - `removing == "graceful"` without `--graceful`: the inventory and plan of [§27.4](#274-immediate-removal) steps 1–2, then one `confirm` with `messages.SEAT_REMOVE_ESCALATE` (the running notice, then the plan) instead of the step 3 question, also when the plan is empty. Declined → `{"cancelled": True, "graceful_running": True}`, the entry unchanged. Confirmed → step 4 sets `removing = "immediate"` and the removal continues from step 4; the launcher of the seat, killed at step 5, never reaches its own completion.
  - `removing == "immediate"`, with or without `--graceful`: completion ([§27.6](#276-completion)) after the stop of step 5, without confirmation (it was given).

### 27.6 Completion

`seatremove.complete(project, seat)`, used by both modes; each step is repeatable and the configuration entry is deleted **last**, so an interrupted completion is found and finished by the next `seat remove` or `kankan up`. Completions are serialized by the removal lock `<gcd>/kankan/seats/<seat>.remove.lock` (`file_lock`, taken first: removal lock → up.lock → lifecycle → conversation → project), so the CLI, `up` and a launcher's shutdown never complete the same seat twice; the one that finds the entry gone returns the report of the latest `seat_removed` log entry.

1. Under the project lock: clear `remove_error`; `alive` → `NEEDS_ACTION` (the agent still runs); `dead` or `unavailable` → the stop of [§27.4](#274-immediate-removal) step 5 first (leftovers killed, seat ref deleted); then, under the same lock, `removing` becomes `immediate`: `seats.acquire` refuses such a seat, even when named, and `ensure_created` never re-creates the archived lists of a seat being removed nor rewrites its entry. A claim missing a required field stops the removal here, before anything changes. An interrupted `block` of the seat (`block_journal`) is finished first, occupying the seat briefly, so its card reaches `Blocked` with its blocked worktree. The Q&A completion stops with `NEEDS_ACTION` while the seat still owns a conversation after `end_admin`. Then the worktree step of [§27.4](#274-immediate-removal) step 6 (idempotent: a missing worktree is not an error).
2. Work seat: the inventory of [§27.4](#274-immediate-removal) step 1 again and the card transitions of [§27.4.1](#2741-card-transitions). Q&A seat (`<type>-qa` or a member of the pool): first, the pending operation of each of its conversations is completed (`qa_answer.complete_pending` without a signal, for each conversation directory holding `pending.json`; an already transitioned handoff is only signalled; a conversation whose card left `Q&A`, was archived, deleted or got `HOLD` raises `NOT_OWNER` and is ended), occupying the seat with a temporary lease whose process record names no process of the caller's pane, so a crash during the completion leaves nothing that a later recovery of the seat would kill outside it; any other failure stops the removal with `needs_action`, the seat staying registered and marked. Every path that calls `complete` (the router's closing, the stop commands, the type change, `resume_removals`, a launcher exiting while marked) therefore completes a cut-short answer. Then, under `qa.lifecycle_lock` (lock order: lifecycle → conversation → project), `qa.end_admin` and `qa.drop_stale_record`.
3. Re-read the board and the refs: when an open card is still in one of the seat's lists, or the ref of an open card targets one of them or still comes from one of them without being at its target, stop with `NEEDS_ACTION` naming the cards (saved as `remove_error`: reload, modify and save the configuration under the project lock); nothing below runs.
4. Clear every label cause still recorded in the seat's state (`state.label_causes`), except on cards in `Blocked` and on closed cards ([functional §27.3.1](spec_functional.md#2731-where-the-cards-go)); this also covers the Q&A seat, which moves no card. Archive the three lists (`archive_list`; an already archived list is not an error); reset the seat's state file and delete its proc file. Lock files (`seats/<seat>.lock`, `<seat>.state.lock`, `<seat>.block.lock`) are **never deleted**: another process may hold or wait on them (as `destroy` keeps them).
5. Delete the configuration entry; logged `seat_removed` with the report (the graceful waiter and later callers read it from there).
6. Return `{"seat", "moved": [{"card", "short", "to"}…], "discarded": [file…], "lists_archived": n, "worktree_removed": bool}`. The command that requested the removal adds `"autostart": "unchanged"|"<new arguments>"|"disabled"|"error: …"`, the result of [§27.7](#277-autostart-and-stop-record) at its request. A graceful waiter returns the same report, read from the log entry `seat_removed`.

### 27.7 Autostart and stop record

Applied when the removal is requested (immediate step 4, graceful step 2), so the next boot or `kankan start` never asks for the removed seat. `stopall._unit_args` gives the unit's arguments; `agents_cmd.parse_wanted` parses them. For the seat's type the count becomes `min(count, work seats of that type registered and not removing)`, dropped when zero; for `<type>-qa` (the whole pool) `qa=` is dropped. Unchanged arguments leave the unit alone; empty arguments → `agents_cmd.autostart_disable`; otherwise `agents_cmd.autostart_enable` with the new counts. A `systemctl` failure is reported in the result (`needs_action` at the end) and does not stop the removal. The record `stopped.json` gets the same change of its `up` field; a record left empty is deleted. A type already at its cap is unaffected: counts only go down.

### 27.8 Q&A first turn with nothing new

In `QaLauncher` both calls of `qa.first_turn` (the taken-up conversation that crashed between its claim and its first turn, and the new conversation) follow this rule; it applies to every seat of the Q&A pool taking a card it does not hold.

`qa.first_turn` also returns whether the latest answer of the thread is **complete**: an answer or handoff comment by kankan's account without a chunk prefix, or with the prefix `n/n` (its last part). A thread whose latest marked comment is a part `k/n` with `k < n` (an answer cut short) counts as not answered: the first turn is prompted.

When the latest answer is complete and the returned inputs are empty, the launcher does not call `begin_turn`. It records the context as covered — `qa.record_covered(project, lease, task, context)`: under the conversation lock and the project lock, the ref's `covered` set to `qa.coverage(None, Inputs(), context)` in a transaction verifying the seat ref, as `qa_answer._finish` does — and then calls `wait_after_restart(task)`. The following delivery goes through the restart path (`ref_covered` set), so only what arrives later is new and the prompt asks to read the whole thread (`QA_RESTART_FOLLOWUP`). A transaction failure ends the conversation as a `NOT_OWNER` turn start does. When the question was only in the card description the context has no comment: `covered` is then `{"comment": null, "attachments": […]}`, a non-empty value, so the restart path recognises it and the description is not delivered again.

Limitation (dates from Trello): a comment posted while the latest answer was being written is dated before its last part and counts as answered context, not as new.

### 27.9 Tests

- Unit: `implemented_list` order and `None`; `implemented_destination` in `done`, review `yield`, the `HOLD` rollback, `integrate` and `resolve --done` with a removed implementer (no `KeyError`, no refusal, reported destination); each row of [§27.4.1](#2741-card-transitions) on a fake board, including an `integrated` card in `Review`, a `parked/block` card whose move to `Blocked` failed, a parked handoff, a closed held card, a ref targeting the seat's lists from another list, a malformed ref (refused), a card claimed by another reviewer during the removal; a rerun after a crash between a move and its comment (comment posted once); a failed move (lists not archived, `remove_error`, rerun completes); a crash after the archive (entry still present, rerun completes); labels cleared; uncommitted changes discarded and an unfinished merge aborted; completion of a `dead` seat; autostart and stop record adjustment at request time; `choose`, the `tick` recheck and `acquire` for a `removing` seat; `_candidates`, `live_counts`, `registered_args` skipping it; `up` handling `removing` seats first, also with no other seat registered; CLI flag combinations; `kankan stop <seat>` rejected; `seat start` (stopped seat started and awaited, running seat untouched, unknown seat refused without creating it, Q&A seat, `immediate` seat refused, `graceful` seat started); the repeated request (graceful again: `needs_action` and nothing written; without `--graceful`: one question, declined leaves `graceful`, confirmed or `--yes` removes at once, no terminal without `--yes` is `usage_error`; `immediate` interrupted: completed without a question).
- Launcher (fake agent in tmux): a `removing` seat finishes its implementation, exits and completes; a seat stopped while `removing` is restarted by `up` and completes; a `limited` removing seat without a task exits; Ctrl-C of the wait leaves the flag; the waiter reports a launcher that stopped with work left.
- Q&A: removal of the Q&A pool with an active conversation; graceful removal with a pending answer after a launcher restart completes the answer first; a new conversation on an answered card with nothing new sends no prompt, and a later comment is delivered as the only new input with the restart wording; a thread whose latest answer is a part `1/3` is prompted; a description-only answered card waits.
- The acceptance tests of [functional §27.5](spec_functional.md#275-acceptance-tests).

## 28. Board reader

### 28.1 Scope

The module `kankan/boardreader.py` is the only caller of `TrelloClient`'s read methods. Every kankan process reaches Trello for reads through a `BoardReader` (`project.board`, built by `Project.open` around the project's `TrelloClient`), which keeps a cache shared by the processes of the project in `<gcd>/kankan/board-cache/`, with its locks and write marks beside it ([§28.6](#286-storage)). Writes stay on `TrelloClient`; each write reports the data it changed to the reader, which marks it stale ([§28.4](#284-freshness-and-invalidation)). There is no reader process: every process runs the module, and the cache, its locks and its timestamps make one process's reads usable by the others.

Before a project exists (`kankan init`, which checks the credentials and finds the board before it saves the binding), `BoardReader.unbound(client)` gives a reader without a cache: every read is live and nothing is stored.

### 28.2 Interface

Every cacheable read method takes a freshness argument, `fresh` (the reads marked “always live” and the immutable ones below take none):
- `LIVE`: the data must come from a Trello request sent after the method was called;
- `max_age(seconds)`: the data may come from a request sent at most that many seconds before the call (`max_age(0)` behaves as `LIVE`).

Internally both become a **minimum send time** `not_before` (the call time for `LIVE`, the call time minus the age otherwise), compared with the send time recorded with each cached unit ([§28.3](#283-units-and-timestamps)).

| Method | Unit | `TrelloClient` read |
|---|---|---|
| `snapshot(fresh)` | board, merged with fresher card units; each card carries its attachments as items (`id`, `name`, `idMember`, `date`, `pos`, …, the fields of [§28.9](#289-trello-usage)), not only the URLs used for dependencies | `TrelloClient.snapshot`, `board_payload` |
| `card(card_id, fresh)` | card (`None` when deleted, a closed card when archived; attachments in the card's order, by `pos`) | `card`, `attachments` |
| `list_info(list_id, fresh)` | board (lists with `closed`; a list missing from the read is deleted) | `list_info` |
| `settings_cards(list_id, fresh)` | board (cards of that list and their checklists) | `settings_cards` |
| `thread(card_id, fresh)` | thread (every comment of the card) | `comments(card_id)` without `since`, `find_comment` |
| `new_comments(card_id, after, fresh)` | comment log, or the card's comments when the log does not reach back to `after`; returns `(comments, point)`: the card's comments dated after `after`, oldest first, and the completeness point ([§28.7](#287-comment-log)) | `comments(card_id, since=…)` |
| `members(fresh)`, `admins(fresh)` | members | `board_members`, `board_admins` |
| `me(fresh)`, `card_creator(card_id)` | immutable (the member is kept per credentials, keyed by a hash of the token, and a creator per card); `me(LIVE)` always asks Trello and replaces the kept member | `me`, `card_creator` |
| `closed_cards(fresh)`, `board_info(short)`, `member(username)` | none: always live, never cached (used once by `destroy`, `init` and the live tests) | `closed_cards`, `board`, `member` |
| `board_payload()`, `card_place(card_id)` | none: always live, never cached, returned raw and validated by the caller (`destroy`'s strict inventory and its placement check right before each deletion, which treat only 404 as gone) | `board_payload`, `card_place` |

`download` is not a board read and stays with the `attachments` module, which already keeps the files ([functional §13.3](spec_functional.md#133-card-attachments)). A test fails if any module other than `boardreader` calls a read method of `TrelloClient`, as for `refstore` and `refs/agent-*`. The reads `trello` makes inside its own writes (the read-back after a timeout and the marker search of `comment_once`, [§15.1](#151-principles)) stay inside the client: they are live by nature and never cached.

### 28.3 Units and timestamps

| Unit | Content | Refreshed by |
|---|---|---|
| board | description, every list (`closed`, name, position), every open card (as in B3, with the full attachment fields of [§28.9](#289-trello-usage)), every label, the checklists | a board read (B3) |
| card | one card as in C1, also archived ones | a single-card read (C1), and every board read for the open cards it returns |
| thread | every comment of one card | a per-card comment read (M2, all pages) |
| comment log | the new comments of the whole board after a cursor | a board-wide comment read ([§28.7](#287-comment-log)) |
| members | board memberships with roles | a membership read (B6) |
| immutable | the token's member; each card's creator | their first read |

Each stored unit records the **send time** of the request that produced it: the local wall-clock time (`time.time()`) taken just before the request was sent, so the data is at least that fresh whatever the response time. It also keeps Trello's **response date** (the HTTP `Date` header, `Snapshot.response_date`), which the board settings compare with the cards' activity dates ([§21.2](#212-board-settings)). Every process runs on the same machine ([functional §2](spec_functional.md#2-scope-and-assumptions)) and compares the same clock. Ordering between comments never uses the local clock nor the action IDs: Trello's object IDs created within one second are not ordered by creation (observed 2026-11-26), so comments are ordered by their action **date**, which Trello gives in milliseconds and by which it orders and filters its reads. A **comment point** (a cursor, a horizon, a completeness point) is such a date, an ISO 8601 string compared as text; the reader sends it as `since=<date>`, which Trello accepts and treats as exclusive, also when the comment it came from was deleted.

A unit satisfies a read when its send time is at or after `not_before` and after its **write mark** ([§28.4](#284-freshness-and-invalidation)).

**The board view.** `snapshot` returns the board unit with each card replaced by its card unit when that one is fresher. The view satisfies `not_before` when the board unit's send time does (it decides which cards and lists exist) and every card in it, by its own or the board's time, does too. When only a few cards fall short (at most `BOARD_PATCH_MAX`, 3), they are read one by one (C1); otherwise the board is read again. A board read writes no file per card: `card(card_id)` and the view take the fresher of the card's own unit and the board unit, which is the same as refreshing every open card's unit at each board read; a card unit that a newer board read no longer lists as open is not served (the card is read again). A card unit is checked against `fresh` and its mark before it can remove a card from the view. A view's response date is unknown when any of its parts has none. A card missing from a board read is not open (archived, deleted or moved to another board); `card(card_id)` tells which. A card unit fresher than the board unit that shows the card archived, deleted (`None`) or on another board removes the card from the view; a card the board unit does not list is never added by a card unit (it was created or restored after the board read, which the board unit's mark of [§28.4](#284-freshness-and-invalidation) covers for kankan's own writes). The view's response date is the oldest response date of its parts, so a view patched with newer cards is never dated later than the board read that decides which cards exist. `list_info` and `settings_cards` are answered from the board view, so the card marks of [§28.4](#284-freshness-and-invalidation) apply to them too.

### 28.4 Freshness and invalidation

**Write marks.** Every write method of `TrelloClient` reports what it changed through a hook that `Project.open` installs, called after the write returned, and also after a write whose outcome is uncertain (a timeout). Each write marks every unit through which a reader could see the changed data:

| Write | Marks |
|---|---|
| move, label, rename, change the description of a card; add or delete an attachment; checklist writes | that card |
| post a comment | the card's thread and the comment log |
| delete or edit a comment | the card's thread |
| create, delete, archive or restore a card | the board unit and that card |
| create, archive or restore a list; change the board description; create or delete a label | the board unit |

The board view checks each of its cards against the card's mark, so a card mark is enough for `snapshot`, `list_info` and `settings_cards`. A mark is the local time the write returned; a unit or card whose send time is not after its mark is stale for every reader, so no reader is given the state before kankan's own change as fresh ([functional §28.2](spec_functional.md#282-freshness)). A process that crashes after Trello accepted a write and before the hook stored its mark leaves no mark: a `max_age` reader may then be given the former state until the unit is next refreshed (accepted, [§28.11](#2811-accepted-limitations)).

**In-flight fetches.** Before a read returns what it fetched, it checks the unit's mark under the store lock, where marks are written: a result sent before the mark is neither returned nor stored, and the unit is fetched again. After four fetches all overtaken by writes, the read fails with `TRELLO_ERROR` rather than return the state before a write; the caller retries at its next poll.

**Newest wins.** A result is stored only when its send time is later than the stored one's, so a slow fetch that started earlier never replaces a newer result.

**Errors.** A failed fetch raises the client's `KankanError` and stores nothing; the method never returns a unit that does not satisfy `not_before`.

### 28.5 Locks and fetching

- **Polling reads share one fetch.** A read with `max_age` that finds the unit stale takes the unit kind's **fetch lock** (`<gcd>/kankan/board-<kind>.fetch.lock`: `board`, `cards`, `threads`, `log`, `members`), checks the cache again (another process may have fetched meanwhile), fetches only if still needed, stores, and releases. A process waiting on a fetch lock waits at most the client's time budget (15 seconds, retries included) plus 2 seconds, then fetches without the lock.
- **Live reads never wait.** A `LIVE` read fetches at once without the fetch lock: a decision under the project lock never waits for another seat's poll ([functional §22.5](spec_functional.md#225-interaction-with-other-work)).
- **Storing.** Every write to the cache and to the write marks happens under the **store lock** (`<gcd>/kankan/board-store.lock`), held only to compare send times and rename one file.
- **Lock order.** The fetch locks and the store lock come after every other kankan lock: project lock, seat-state lock, attachment lock, Q&A lifecycle and conversation locks, seat-removal lock → fetch lock → store lock. No other lock is taken while holding them. Lock files are never deleted ([§5.2](#52-local-state)); they live outside `board-cache/` so that deleting the cache never splits a lock between processes.

### 28.6 Storage

`<gcd>/kankan/board-cache/` (mode 0700; files 0600), JSON files written to a temporary file and renamed, without `fsync` (a lost cache file is only read again; the write marks are written the same way, since they matter only while processes run, and an `fsync` per write slowed kankan's own writes): `board.json`, `cards/<card-id>.json`, `threads/<card-id>.json`, `log.json`, `members.json` and `immutable.json`. The write marks are kept outside the cache, in `<gcd>/kankan/board-marks.json`, with the locks of [§28.5](#285-locks-and-fetching): deleting `board-cache/` while processes run only loses cached data, never a mark or a lock. Each file carries `format` (1), the `board_id`, the send time and Trello's response date; a file with another format or board, or one that cannot be parsed, is ignored as missing (the next read fetches and replaces it). The raw Trello payloads are stored, decoded by the same functions, so cached and live data are identical in form. A board read deletes the card and thread files of cards it does not return that are older than one day; the comment log keeps its entries for 24 hours ([§28.7](#287-comment-log)).

### 28.7 Comment log

The log holds the new comments of the whole board: for each, its action ID, card ID, author, date and text, as M2 returns them. Its cursor, horizon and every point it returns are comment dates ([§28.3](#283-units-and-timestamps)).
- **Start.** The first board-wide read with no log asks for the newest comment action (`limit=1`); its date becomes both the log's cursor and its **horizon**: the log is complete for every comment after the horizon. With no comment on the board, the cursor is empty and the horizon is `origin`, a value older than every cursor, the empty one included: the log is complete from the board's beginning, and an empty `after` is served by the log.
- **Refresh.** `GET /1/boards/{id}/actions?filter=commentCard&since=<cursor date>&limit=1000` (newest first by date; `since` excludes the cursor), followed by pages with `before=<oldest date of the previous page>` while a page is full; entries not dated after the cursor are dropped, should Trello return any. While the cursor is empty the read is sent without `since`. The newest date becomes the cursor; with no new comment the cursor stays and the log's send time still advances, so the log is known complete up to that send time.
- **Serving.** `new_comments(card_id, after, …)` returns the logged comments of that card dated after `after`, and the **completeness point** up to which the answer is complete: the later of the log's cursor and `after` (a caller's `after` can be ahead of the log when its previous call used the card read below; the point never moves a caller's cursor backwards). When `after` is empty or older than the horizon (and the horizon is not `origin`), the log cannot answer: the log is first brought to the required freshness, its cursor is taken, and then the card's comments are read (M2 `since=<after>`, or all of them for an empty `after`); the completeness point is the latest of that cursor, `after` and the newest date read (a comment of the card arriving between the two reads is returned and covered). Since the card read was sent after the log's, it covers every comment of the card up to the cursor, so a card with no new comment still gets a completeness point the log can serve next time. There is no board-wide variant: a caller watching several cards asks for each, served by the same log refresh.
- **Unsupported.** A board-wide read refused with 400 or 404 marks the log unsupported: `new_comments` then reads each card's comments (M2), and the board-wide read is tried again once a day. Any other error fails the read, retried at the next poll.
- **Pruning.** Entries older than 24 hours are dropped and the horizon moves to the newest dropped date. A caller that polls successfully at least once in 24 hours never falls behind the horizon, since each call moves its cursor to the log's cursor, which is never older than the newest dropped date; a card not polled for 24 hours costs one card read at its next poll.
- **Edits and deletions.** Trello reports neither in this read: an edit changes the text of the existing action and a deletion removes it, with no `updateComment` or `deleteComment` action (observed 2026-11-25 on the test board). The log therefore never changes a comment already logged; the current text of a thread comes only from a thread read, and every agent command reading a thread reads it live ([functional §28.5](spec_functional.md#285-comments)).

The clients keep their own cursors (the seat state's `comment_cursor`, the Q&A launcher's cursor) and set them to the returned completeness point after every successful call (a comment date; a cursor stored by an earlier version as an action ID is converted once, at its first use, to that comment's date from a live thread read of its card, or to the start of the second in its ID when the comment is gone), also when no comment of their card arrived, so a quiet card is served by the log from its next poll on and costs no request of its own. The reader keeps no per-client state.

### 28.8 Callers and their freshness

| Caller | Reads | Freshness |
|---|---|---|
| `workflow.tick` before the project lock; `launcher.periodic_board_check`, `check_user_move` | `snapshot` | `max_age(poll_seconds)` |
| Every read under the project lock: the claim recheck in `workflow`, `integrate`, the Q&A claim and handoff, `seatremove`, `labels` | `snapshot`, `card`, `list_info` | `LIVE` |
| `cards.converge` under the project lock | the snapshot of `workflow.tick` (`max_age(poll_seconds)`) to find refs that may need a step; `card` before each step that changes Trello or a ref | the snapshot as given; `card` `LIVE`; one `LIVE` board read if a cached cycle snapshot is followed by a card response eligible for parked ref deletion |
| `launcher.start`, `failed_start`, `seats` (seat creation, list checks, `acquire_qa`) | `snapshot`, `card`, `list_info` | `LIVE` |
| `QaLauncher` idle claim scan, `check_list_while_waiting`, `poll_active` | `snapshot`, `list_info`, `card`, `new_comments` | `max_age(qa_poll_seconds)` |
| `QaLauncher.open_conversation` (thread at the start of a conversation) | `thread` | `LIVE` |
| `forward.poll` (`waiting_human`) | `new_comments` (its card) | `max_age(poll_seconds)` |
| `boardsettings` periodic read | `settings_cards` | `max_age(settings_poll_seconds)` |
| `boardsettings` and `cardsections_feedback` marker checks before a comment | `thread` | `LIVE` |
| `notify` from a launcher; from a command | `members`, `admins` | the caller's poll freshness; `LIVE` |
| `notify` | `me`, `card_creator` | immutable |
| `doctor`'s credentials check | `me` | `LIVE` |
| `init` before the project exists | `me`, `board_info`, `snapshot` | an unbound reader: always live ([§28.1](#281-scope)) |
| `destroy`'s inventory and placement checks | `board_payload`, `closed_cards`, `card_place` | always live, raw |
| Agent commands (`task`, `answer`, `handoff`, `done`, …), `attachments.for_task` | `card`, `thread`, `snapshot` | `LIVE` |
| Other reads of the CLI commands (`status`, `reconcile`, `doctor`, `destroy`, `merge-request`, `release`, `seat …`, `up`, `agent`) | all | `LIVE` |

**Freshness of particular callers.** `attachments.for_task` makes its own live card read after noting the listing time, so a copy published after the listing is never pruned. `notify` reads the members live for commands, and launchers pass their poll interval; the token's member is kept a day. A Q&A conversation is ended only on a live confirmation of the card. `cards.converge` without a snapshot from the cycle reads the board live.

**Convergence.** `cards.converge` keeps deciding from the snapshot it is given, which may be as old as `poll_seconds`: a ref whose card the snapshot shows where the ref expects it needs no step and costs no request. Before any step that changes Trello or a ref (a move, a ref deletion, a label change, a `human_moved` report), it reads that card `LIVE` under the project lock and decides again on that card, so a move made by the user after the snapshot is never reverted. An idle board with several seats therefore makes no live read per tick.

The launchers keep their wake-up intervals; a poll interval of 0 makes every poll a live read.

### 28.9 Trello usage

The reader relies on these capabilities of [`kanban_requirements.md`](kanban_requirements.md):
- **B3:** the board read asks for the full attachment fields of F2 with their position (`card_attachment_fields=id,name,fileName,url,bytes,mimeType,idMember,isUpload,pos,date`), so a board read refreshes the card units completely (checked on the test board on 2026-11-25, without `pos`; `pos` is checked by the live test of [§28.10](#2810-tests)). If that test shows that the nested read does not return `pos`, B3 is revised without it: a card unit refreshed by a board read keeps the order of the card's last single-card read for the attachments it already had and puts the others after them by `date`, and the agent commands, which read the card `LIVE` (C1), are not affected.
- **C1:** the single-card read asks for the attachments' `pos` too, so `card` gives them in the card's order without a separate attachment read (F2).
- **M7 (SHOULD):** read the new comments of a whole board after a point in one request, newest first, with pagination: `GET /1/boards/{id}/actions?filter=commentCard&since=<date>&before=<date>&limit=1000` (at most 1000 per page; `limit` above 1000 is a 400). Edits and deletions of comments are not reported by this read; kankan does not rely on them. kankan relies on the read being ordered newest first by action date, on `since` and `before` accepting an ISO 8601 date with millisecond precision and excluding it, in the board-wide read and in the per-card read (M2), and on an edit keeping the action's date; it does not rely on action IDs being ordered, which within one second they are not (all observed 2026-11-26). Without M7 kankan reads each watched card's comments (M2).

The requests for data the agents share no longer grow with the number of agents ([functional §28.4](spec_functional.md#284-trello-requests)); G6's rate-limit estimate counts these shared reads at the default poll settings (60 seconds for the work seats, 20 seconds for the Q&A pool and the setting cards).

### 28.10 Tests

- **Unit:** comment points as dates: comments posted within one second whose IDs are not in creation order delivered in date order, none twice; a cursor stored as an action ID converted (comment present, comment deleted); the completeness point never below `after` (a caller ahead of the log after a fallback read is not moved back and gets no comment twice); the `origin` horizon on a board without comments (an empty `after` served by the log, no card read per poll); a fresher card unit showing the card archived, deleted or on another board removing it from the board view; the cache directory deleted between a fetch and its store (marks and locks kept, the stale result not stored); the `not_before` rule for `LIVE` and `max_age`; write marks for each row of the table of [§28.4](#284-freshness-and-invalidation) (a fetch sent before a write is stale after it, through `snapshot`, `card`, `list_info`, `settings_cards`, `thread` and `new_comments`); a fetch in flight across a write is fetched again for a read called after the write; newest wins; the board view merging card units, patching at most `BOARD_PATCH_MAX` cards, and its response date; the comment log (start, `since` exclusive, pages, horizon, pruning, the thread fallback and its completeness point for an empty `after`, for a card with no new comment and for a comment arriving during the fallback read); format and board mismatch; a corrupt file ignored; `me(LIVE)` with revoked credentials after a cached `me`; attachments ordered by `pos` from a board read and from a card read.
- **Convergence:** a user move after the tick's snapshot is not reverted; an idle board with several seats makes no live card read per tick.
- **Destroy:** the existing malformed-response tests of the inventory and the placement check run through `board_payload` and `card_place`.
- **Board settings:** the same setting edit applied through a live read and through another process's cached read, with the quiet period measured from the cached response date.
- **Fake Trello:** the board-wide comment actions read (`filter`, `since`, `before`, `limit` up to 1000), the full attachment fields in the board read, edits that change an action's text and deletions that remove it.
- **Test switches:** an autouse fixture sets `KANKAN_TEST_NO_CACHE=1` (every polling read live, since tests change the fake board without write marks) and `KANKAN_TEST_READS=1`; the cache's own tests unset the first. `FakeTrello.shuffled_comment_ids` gives comment IDs of one second out of creation order.
- **Processes:** two pollers (threads with their own reader and client: flock locks belong to open files, so they contend as processes do) polling with `max_age` while the fake board is slow make one board request; a `LIVE` read under the project lock does not wait for a slow poll of another process (fake Trello `delay` fault).
- **Waiting for polls:** the helpers that wait for a launcher's polls (`wait_board_polls`, `wait_card_polls`) cannot count fake-Trello requests: a card's comments come from the board-wide read, and another process's fetch may answer a poll. Under the test hook `KANKAN_TEST_READS=1` each launcher writes an audit-log entry when one of its polls completes (`poll_done`, with the seat and the poll kind); the helpers wait for those entries of the launcher concerned. Request counts are asserted only in the reader's own tests.
- **Static:** only `boardreader` calls `TrelloClient` read methods.
- **Live Trello:** the board-wide comment read (pages, `since` exclusive, edits and deletions not reported, `since` and `before` with a date, IDs of one second not ordered by creation, an edit keeping the date) and the attachment fields of the board and card reads, `pos` included.

### 28.11 Accepted limitations

- A comment edited or deleted is seen only through a thread read ([§28.7](#287-comment-log)).
- A backwards jump of the wall clock can let a cached unit count as fresher than it is, for the length of the jump; the units are re-read at the following polls.
- A waiter that gives up on a fetch lock after the time budget makes one more request than needed.
- A reaction to a user's change can take up to about twice the poll setting ([functional §28.3](spec_functional.md#283-poll-settings)).
- A process crashing between a Trello write and the storing of its write mark lets `max_age` readers see the former state until the unit is next refreshed ([§28.4](#284-freshness-and-invalidation)); live reads, and so every step under the project lock that changes Trello or a ref, are not affected.
- A card watched by no process for 24 hours costs one card read when it is polled again ([§28.7](#287-comment-log)).
- A read whose every fetch is overtaken by a write fails and is retried at the next poll ([§28.4](#284-freshness-and-invalidation)).
- The Q&A claim does not check the board registry live: another clone taking over the board within one `qa_poll_seconds` before a claim can let the old clone claim once, which `reconcile` reports.
- Convergence's integration cleanup uses the snapshot's label names: a user renaming a `Resume` label between the snapshot and the cleanup can have that label removed once.
- Two comments with the same millisecond date can lose one of them when a point falls exactly between them ([§28.3](#283-units-and-timestamps)).
- A cursor stored by an earlier version whose comment was deleted is converted to the start of its second: comments of that second after it are delivered again.

## 29. Q&A agent pool

### 29.1 Scope

The module `kankan/qapool.py` holds the pool policy: cache readings and expiry ([§29.3](#293-prompt-cache-readings)), the routing round ([§29.5](#295-routing-round)), opening and closing agents ([§29.6](#296-opening-and-closing)), the answer record ([§29.5](#295-routing-round)) and the title prefixes ([§29.8](#298-title-prefixes)). `QaLauncher` runs in two roles: the **router** (`<type>-qa`), which also answers cards, and the **members** (`<type>-qa2`, …), which only answer the cards offered to them ([§29.4](#294-roles-and-offers)). A hidden command, `kankan statusline`, records Claude's cache expiry ([§29.3](#293-prompt-cache-readings)). Every Trello read goes through the board reader.

### 29.2 Seats and configuration

- **Names.** The seat pattern becomes `^[a-z]+-([0-9]+|qa([2-9]|[1-9][0-9]+)?)$` in `refstore` (inputs validated before reaching Git) and in `destroy`'s ref pattern. `seats.seat_type()` (the part before the last `-`) is unchanged. `qapool.router(cfg)` gives the registered `<type>-qa`, `qapool.members(cfg)` the registered `<type>-qaN`; every registered `qa` seat has the router's type (checked when a member is registered).
- **Registration.** A member is registered by the router only ([§29.6](#296-opening-and-closing)), with `role: qa`, no lists, and its worktree created like a seat worktree. The places that count or list seats for the user skip members: `seat_cap` and the per-type counts (as for every `qa` seat), `kankan up` without arguments and `agents_cmd.registered_args`, the stop record and the autostart arguments (both keep `qa=<type>` only).
- **Starting a member.** `agents_cmd.start_member(project, seat)` starts the supervisor of a registered member under its exact seat name, registering nothing and without the preflight; the supervisor gives that name to every launcher it restarts. `seats.is_qa` matches the router and the members, so `launcher.main` runs `QaLauncher` for both. `seats.acquire_qa(project, type, seat)` occupies the seat it is given: the router registers itself; a member is refused (`config_error`, which the supervisor treats as fatal) when it is not registered, is marked for removal, or the pool is stopping ([§29.9](#299-stop-start-and-type-change)), so the supervisor of a closed member never brings it back. The router is refused the same way while the pool is stopping, so a supervisor restart of the router during a stop never reopens the pool; the commands that start the router clear the mark first ([§29.9](#299-stop-start-and-type-change)). `agents_cmd.agent` keeps refusing a member's name (`usage_error`, [§29.9](#299-stop-start-and-type-change)).
- **Configuration.** `config.json` has `qa_prefix_warm` (default `🟢`) and `qa_prefix_cold` (default `⚪`): non-empty strings without whitespace, validated by `config`.
- **Adapters.** Each adapter has `prompt_cache`: `{"expiry": "exact" | "estimated", "lifetime_minutes": <int>, "reporter": <name or null>}`. Defaults: Claude `{"expiry": "exact", "lifetime_minutes": 60, "reporter": "claude_status_line"}`, Codex `{"expiry": "estimated", "lifetime_minutes": 30, "reporter": null}`. `exact` requires a known reporter; the adapter validation refuses `exact` with none.

### 29.3 Prompt cache readings

**Reporter `claude_status_line`.** The launcher of a Q&A seat whose adapter names this reporter appends `--settings {"statusLine":{"type":"command","command":"<gcd>/kankan/bin/kankan statusline"}}` to the agent command (the wrapper of [§7.4](#74-identity-and-process-data), already first on the agent's `PATH`). Claude Code runs the status line command after every request of the agent, also in the middle of a turn, with the agent's environment and the worktree as working directory, and passes it a JSON object on standard input whose `prompt_cache` is `null` before the first request and then carries `expires_at` (Unix seconds: the request time plus the cache lifetime), `ttl` (a string such as `"1h"`) and `warm`; a `--settings` status line replaces the user's (Claude Code 2.1.332, observed on 2026-11-25 with a throwaway agent). `kankan statusline`:
1. identifies the seat as agent commands do (`KANKAN_SEAT`/`KANKAN_SESSION`, or the agent file), and does nothing more when it cannot;
2. writes `<gcd>/kankan/seats/<seat>.cache.json` atomically: `expires_at`, `ttl`, the agent's process ID and start time, and the time of the reading;
3. runs the user's own status line, if any, with the same standard input and working directory and a 5-second timeout, and prints its output: the first `statusLine` of type `command` in the worktree's `.claude/settings.local.json`, `.claude/settings.json`, then `~/.claude/settings.json` (Claude Code's precedence, the `--settings` override excepted);
4. always exits 0; an error is written to the audit log, never to the status line.

**Expiry.** `qapool.expiry(project, seat)` gives `(time, exact)`:
- `exact`: from `<seat>.cache.json` when it belongs to the seat's current agent process (same process ID and start time) and has a non-null `expires_at` (a past `expires_at` means cold);
- otherwise `estimated`: the end of the agent's last turn plus `lifetime_minutes`. The launcher records `turn_ended_at` in the seat state when a turn ends (a signal, a turn ending without one, or the agent ready after a typed turn); an agent without a finished turn since its start has no expiry and is cold.

A seat is **warm** when its expiry is in the future. An agent restart changes the process, so the reading no longer counts, and clears `turn_ended_at`: a restarted agent is cold.

### 29.4 Roles and offers

**Router.** The launcher of `<type>-qa` has every duty of a Q&A launcher ([§22.4](#224-launcher)) for its own conversation, gives out the `Q&A` cards with the routing round ([§29.5](#295-routing-round)) run every `qa_poll_seconds` in every state (also while its own agent answers), and owns the title prefixes ([§29.8](#298-title-prefixes)).

**Members.** The launcher of `<type>-qaN` never scans the `Q&A` list. It watches its own card (`poll_active`, through the board reader with `max_age(qa_poll_seconds)`) and takes the cards offered to it.

**Offers.** The router gives a card to a seat by writing `qa_offer` (`card`, `offer_id`, `at`) in that seat's state, under the **pool lock** (`<gcd>/kankan/qa-pool.lock`). A card has at most one outstanding offer: while a seat state names it in `qa_offer`, the card is not routed again, also when the seat is still starting. An offer is taken by the seat's launcher when it is in `idle` or `qa_waiting` and its pending answer, if any, is settled:
- an offer of the card it already holds is dropped (its own polling delivers the input);
- otherwise it ends its conversation (`qa.end`, the card stays in `Q&A`), sends the adapter's new-conversation command and claims the offered card (`qa.claim`, which re-checks under the project lock that the card is in `Q&A`, open, without `HOLD`, with no other holder); the first turn marks the items newer than the latest complete answer as `new` (`qa.first_turn`);
- an offer that cannot be taken (the card left, got `HOLD` or another holder) is dropped and logged; the router routes the card again at its next round.

An offer to a member that is gone ([§29.5](#295-routing-round) step 2) disappears with the member's seat state when the member is removed.

The router takes its own offers in-process. A seat clears `qa_offer` when it takes or drops it.

**Lock order.** Seat-removal lock → `up.lock` → Q&A lifecycle lock → pool lock → conversation lock → project lock → seat-state lock → answer-record lock → board-cache locks: the order of [§27.6](#276-completion) with the pool lock and the answer-record lock added. Each operation takes them in that order:
- **Choice** ([§29.5](#295-routing-round) step 4): lifecycle lock, pool lock, then for each write the project lock (configuration) or the seat-state lock (offer), each released after its write.
- **Answer completion** (`qa_answer`, conversation lock and project lock held): the answer-record lock last, for the `delivered` update.
- **Turn end** (launcher): the answer-record lock alone.
- **Removal** (`seatremove.complete`): the removal lock, then the conversation lock and the project lock to complete a pending operation ([§27.6](#276-completion)), then the lifecycle lock. It is never called while the caller holds the lifecycle lock or the pool lock: the router and the stopping commands release them first.
- **Stopping mark** ([§29.9](#299-stop-start-and-type-change)): lifecycle lock, then pool lock.

The pool lock and the answer-record lock (`<gcd>/kankan/qa-answered.lock`) are held only to read or rewrite their files, never across a Trello request, a process start or a seat removal.

### 29.5 Routing round

The router, every `qa_poll_seconds`:
1. **Reads**, through the board reader with `max_age(qa_poll_seconds)`: the board view and, per card in `Q&A`, `new_comments(after=<the card's checked mark>, card_id=…)`, served from the board-wide comment log ([§28.7](#287-comment-log)) when the mark is not older than the log's horizon, otherwise by a read of that card's comments. There is no router cursor: each card keeps its own marks in the answer record (step 3). It reads the seat states, expiries and `qa` refs locally.
2. **Ended cards and gone members.** A pool member whose card left `Q&A`, was archived, deleted or got `HOLD` ends its conversation ([§22.4](#224-launcher)) and becomes available; the router closes it in step 5 unless step 4 gives it a card. A pool member is **gone** when its seat liveness is `free` past the startup deadline of its opening ([§29.6](#296-opening-and-closing); registered but never started, for example after a router crash between registering and starting it) or `dead`, and its supervisor no longer runs or gave up: the supervisor records `gave_up` in the seat's process record when it stops restarting the launcher, and the router checks the recorded supervisor by process ID, start time and boot ID, so a launcher between two supervisor restarts (liveness `dead` for the restart delay) is never taken as gone. The router marks a gone member for removal under the project lock after checking its liveness again, and removes it in step 5 ([§29.6](#296-opening-and-closing)): its pending operation is completed, its `qa` ref ended and its offer dropped with its state, so its card can be claimed and needs an agent again when it has inputs.
3. **Cards needing an agent.** The **answer record** (`<gcd>/kankan/qa-answered.json`, rewritten atomically under the answer-record lock) keeps per card:
   - `delivered`: what agents were given in turns that **ended**: `description` (true once a turn on the card ended, so a question asked only in the description counts as delivered), `comment` (the date of the newest comment given, a comment point of [§28.3](#283-units-and-timestamps): comments are ordered by date, never by ID) and `attachments` (the IDs of the attachments given, as the conversation's `covered` set of [§27.8](#278-qa-first-turn-with-nothing-new) does: attachments are tracked by ID, never by date). A turn ends when its signal is accepted (an `answer` or `handoff` completed, a `fail`) or when the agent is ready again without a signal; the launcher updates `delivered` then with the inputs that turn was given (for a first turn, those its prompt marked as new; for a follow-up, those forwarded), and `qa_answer` updates it before deleting the pending operation, so an answer completed later (by a removal or a router start) counts once it is complete. A turn cut short because its agent was killed (an immediate stop, a crash, a restart) updates nothing, so its inputs still need an answer after the next start. A failed turn counts as delivered: the card waits for new input ([functional §22.3.4](spec_functional.md#2234-errors)).
   - `answered`: the ID and date of the newest complete answer comment, updated by `qa_answer` when an answer completes; it is shown by `status` and used for seeding.
   - `checked`: the completeness point of the card's last `new_comments` call: the comment date up to which the card's comments are known.
   - `inputs`: every input by an input member (`notify.input_members`) found by a round and not yet delivered: each comment dated after `delivered.comment` and each attachment not in `delivered.attachments`, with its ID, kind and date. It is written in the same atomic write as `checked`, so moving `checked` past a comment never forgets it. A turn's end removes exactly the inputs that turn was given; inputs that arrived during the turn stay listed, also when the turn failed and its agent restarts or moves to another card.

   Each round updates `checked` and `inputs` for every card in `Q&A`, held or not, from step 1's reads and the attachments of the board view (attachment items of [§28.2](#282-interface)). A card not in the record is seeded from one live thread read: `answered` from the newest comment carrying the answer marker that `qa._complete` accepts; `delivered` with `description` true, `comment` equal to that answer and `attachments` the attachments dated before it; `checked` the newest comment date; `inputs` the inputs after that answer. A card without any complete answer is seeded as never delivered (`description` false, no comment, no attachment). A card in `Q&A` without `HOLD` whose `qa` ref names no alive seat of the pool **needs an agent** when `delivered.description` is false and it has no `parked` handoff ref (a new card: its description is the question), or when its `inputs` is not empty, except that such a new card whose description is blank (`workflow.no_description`) never needs one, inputs or not, until the user writes it ([functional §9.2](spec_functional.md#92-eligibility)); the new turn's prompt then marks everything after the latest answer as new, the inputs of a failed turn included. Its **wait key** is the date of its oldest input (the card's creation, from its ID, for a new card).

   **Reconciling with the thread.** Whenever a pool seat prompts a turn on a card (a first turn or a follow-up), it reads the card and its thread live, and removes from `inputs` the entries listed before the live reads were sent that those reads no longer have: comments (by ID) missing from the thread, attachments missing from the card (deleted by the user; the comment log keeps them, [§28.7](#287-comment-log)). Entries listed after the reads were sent stay for the next turn. A first turn also removes the entries that `qa.first_turn` counts as context rather than new (a comment dated before the latest complete answer, [functional §29.4.2](spec_functional.md#2942-a-card-that-needs-an-agent)'s accepted limitation), so the record never keeps an entry that no turn will deliver. When nothing new remains, a first turn is not prompted ([§27.8](#278-qa-first-turn-with-nothing-new)) and a follow-up is not sent.

   **Holder delivery.** The holder of a card forwards, at every poll while it is ready, the inputs of its card listed in `inputs` besides those its own cursor finds, whatever that cursor's position, so an input found by a round while the holder was restarting or answering is delivered once and never lost. Entries of cards that are archived or no longer exist are dropped by `reconcile --fix`.
4. **Choice**, under the Q&A lifecycle lock and then the pool lock (the order of [§29.4](#294-roles-and-offers)), with no Trello request and no process start while holding them:
   - **Reservations.** A seat holding a card whose `inputs` is not empty is reserved for that card: its own polling delivers the input as a follow-up ([functional §29.4.2](spec_functional.md#2942-a-card-that-needs-an-agent) rule 1), so it is offered no other card, even when it is cold. A card with an outstanding offer is skipped ([§29.4](#294-roles-and-offers)).
   - **Assignment**, the other cards needing an agent in wait-key order: the available seat with the lowest number (idle or `qa_waiting`, no pending answer, no outstanding offer, not reserved, cold or with an ended card); then a new member, registered and given the offer in this step and started after the locks are released ([§29.6](#296-opening-and-closing)); when every seat is busy or an opening failed in the previous round, the idle warm seat, not reserved, with the soonest expiry; otherwise the card waits. No member is opened while any seat of the pool is `limited` or the pool is stopping ([§29.9](#299-stop-start-and-type-change)).
5. **Closing.** When step 4 handled at least one card, every other idle cold member without an outstanding offer and not reserved is closed. In every round, the members whose card ended (step 2) and that step 4 gave no card are closed, and the gone members are removed.
6. **Prefixes** ([§29.8](#298-title-prefixes)).

### 29.6 Opening and closing

**Opening.** In step 4 of [§29.5](#295-routing-round), under the Q&A lifecycle lock and the pool lock: the router registers the lowest free `<type>-qaN` (configuration write) and writes the offer into its new seat state. After releasing both locks it starts the member with `agents_cmd.start_member` ([§29.2](#292-seats-and-configuration); the preflight and the model check of the `questions` pair are the router's). A member registered just before the pool was marked as stopping is refused by its own launcher ([§29.2](#292-seats-and-configuration)) and removed by the stopping command ([§29.9](#299-stop-start-and-type-change)). The member's launcher starts cold and takes the offer when ready. When the start raises, or the launcher does not reach `idle` within the startup deadline, the router logs `qa_open_failed`, closes the member as below, and the card falls back as in step 4 at the next round.

**Closing.** The router closes a member by marking it for graceful removal (`seatremove`'s mark, `removing: graceful`), never through `seatremove.remove` or `request_graceful`: those are the user's removal paths and also lower the autostart unit and the stop record ([§27.7](#277-autostart-and-stop-record)), which a member never appears in. The member's launcher exits from `idle`/`qa_waiting` once no answer is pending (`removal_drained`). At every round the router completes, outside its locks, the removal of each marked member whose launcher is gone (seat liveness `free`, or `dead` and gone as in [§29.5](#295-routing-round) step 2) with `seatremove.complete`, which completes the member's pending answer or handoff and then removes its worktree, seat ref, state and configuration entry ([§27.6](#276-completion)). A removal that fails (Trello unreachable while completing) leaves the member registered and marked; the next round tries again. A member stopped by `kankan stop` or `kankan seat stop <type>-qa` is removed by that command or by its own launcher as it exits ([§29.9](#299-stop-start-and-type-change)). Members left registered after a crash are completed when the router starts.

### 29.7 Expiry note

`qa_answer` appends the note to the last chunk when it plans an answer (step 1 of [§22.6](#226-agent-commands)), so the note is part of the pending operation and a completed answer carries the note planned for it. For an `exact` expiry the time is the `expires_at` of the seat's current reading, written after the request that ran `kankan answer` (the requests that end the turn move the real expiry a few seconds later, never earlier); when there is no such reading or its `expires_at` is not in the future, the note is the estimated one: the planning time plus `lifetime_minutes`. The wording is `messages.QA_CACHE_EXACT` or `messages.QA_CACHE_ESTIMATED`. The time is shown as `HH:MM` in local time, with the zone's IANA name from `TZ`, `/etc/timezone` or the target of `/etc/localtime`, else the abbreviation of `time.strftime('%Z')`. The note counts towards the chunk budget. `handoff` gets no note.

### 29.8 Title prefixes

- **Record.** `<gcd>/kankan/title-prefixes.json`: card ID → the prefix kankan wrote (`"🟢"`, `"⚪"`, or any configured value). Only the router writes titles and the record.
- **Desired prefix**, per card at each round: warm while a seat of the pool holds the card and is warm (or answering); cold while it holds it and is cold, or once the card's conversation ended by a switch or a closing and the card is still in `Q&A`; none when the card left `Q&A`, is archived, or was never held. A card that does not need a change is not touched.
- **Write.** The router reads the card live through the board reader, computes the title without the recorded prefix (if the title no longer starts with the recorded prefix and a space, the user edited it: the record is dropped and that title is the base), and writes `desired + " " + base`, or `base`, with `TrelloClient.set_card_name` (C11). The record is updated after the write is confirmed; a crash in between leaves a prefix kankan does not know, which it then treats as the user's text.
- **Start and stop.** When the router starts, it removes every recorded prefix ([§29.9](#299-stop-start-and-type-change)). A graceful stop of the router writes the cold prefix on every card it recorded warm before exiting; an immediate stop does not, and the next start removes them.
- **Plain titles.** `qapool.plain_title(paths, card)` removes a recorded prefix; `agentcmds.task` (`card.title`), `integrate` (the merge commit title), `diag` (status and claims) and every comment kankan writes with a card title use it.

### 29.9 Stop, start and type change

**Router start** (launcher start of `<type>-qa`, also after a reboot), refused while the stopping mark is set ([§29.2](#292-seats-and-configuration)): under the Q&A lifecycle lock, (1) completes the pending answer or handoff of its own conversations with its own lease (`qa_answer.complete_pending` without a signal, which updates `delivered`) and (2) ends its own `qa` refs (the cards stay in `Q&A`; the conversation directories go); then, with the lifecycle lock released, (3) removes every registered member that is not alive: marked or gone ([§29.5](#295-routing-round) step 2), which after a reboot is every member (`seatremove.complete`, which completes the member's pending operations before ending its conversations and takes its own locks), (4) removes the recorded prefixes and (5) runs its first routing round. No member can open meanwhile: only the router opens them. Members whose seat is alive (a launcher restart of the router alone, by its supervisor) are left alone: they keep their cards and complete their own pending operations, so the start never touches a conversation whose launcher runs.

**Stopping mark.** `<gcd>/kankan/qa-pool.json` holds `stopping` (true or false), written under the lifecycle lock and the pool lock. While it is set the router opens no member, and neither a member's nor the router's launcher starts ([§29.2](#292-seats-and-configuration)). It is cleared only by the commands that start the router, under the same locks and before they start it: `kankan start`, `kankan up` (also when the autostart unit runs it), `kankan agent <type> --qa` and `kankan seat start <type>-qa`; a type change clears it only once the old pool is removed. A stop interrupted by a crash therefore leaves the pool stopped until one of these commands runs.

**Stop.** `stopall` and `seat stop <type>-qa`, once the user confirmed: (1) set the stopping mark; (2) take the inventory of the pool's seats again, so a member registered after the first inventory is included; (3) for a graceful stop, mark every member for graceful removal (the closing mark of [§29.6](#296-opening-and-closing)); (4) stop every seat of the pool, gracefully or with `seat recover --kill`; (5) remove with `seatremove.complete` every member after an immediate stop (which completes the answer it was posting first, [§27.6](#276-completion)), and after a graceful stop the members not running at that moment. A member whose removal fails (Trello unreachable while completing its answer) stays registered and is reported; the next router start completes and removes it. A member stopped gracefully finishes its answer and then completes its own removal when its launcher exits, as the launcher of a seat marked `removing: graceful` does at shutdown ([§27.5](#seat-behaviour-while-removing)). The stop record keeps `qa=<type>`, so `kankan start` starts only the router.

**Type change.** `kankan up qa=<other>` (also from the autostart unit) and `agent <other> --qa` with a pool of another type, under `up.lock`: set the stopping mark, kill every seat of the pool (`seat recover --kill`), release `up.lock` and remove them all with `seatremove.complete`, the members first and the old router last, so a rerun after a failure still finds the old pool through any registered `qa` seat of the other type, (as `agents_cmd.resume_removals` does), which completes the answers and handoffs they were posting ([§27.6](#276-completion)); a turn killed before its answer was planned updates nothing, so the new pool answers its question. When a removal fails, the command stops with `needs_action` naming the seat and its error, before registering the new router, the stopping mark staying set; a rerun resumes the removals. Otherwise, under `up.lock` again, it checks that no seat of the old pool is registered (a concurrent command may have changed the pool: it then stops with `needs_action`), registers `<other>-qa`, clears the stopping mark and starts it. The new pool never takes over the old pool's conversations: `reconcile` reports a `qa` ref whose owner is not registered (`qa_owner_unregistered`), which the next router start ends; the router start also deletes a replacement record `qa-replacing.json` left by an older kankan.

**Seat commands.** `cli` refuses `seat start`, `seat stop` and `seat remove` on a member (`usage_error`, naming the router); on the router, `seat stop` stops the pool, `seat start` starts the router, `seat remove` removes the members and then the router.

### 29.10 Trello usage

The pool relies on these capabilities of [`kanban_requirements.md`](kanban_requirements.md):
- **C11 (SHOULD):** update a card's title. Used for the Q&A title prefix. There is no conditional update: a title edit made by the user in the same moment can be overwritten, or overwrite the prefix (G8). Renaming a card does not notify its watchers (checked by the user on 2026-11-25). `PUT /1/cards/{id}` (`name`).
- **C1 (assumption):** a card's creation time is the first 8 hexadecimal digits of its ID (Trello object IDs), used for the wait key of a new card ([§29.5](#295-routing-round) step 3). The ordering of comment action IDs that the answer record relies on is recorded by the board reader's M7 ([§28.9](#289-trello-usage)).

The routing round adds no request of its own beyond the board reader's shared reads, plus one live thread read per card seeded into the answer record and one live card read and one write per prefix change.

### 29.11 Status

`diag.status` lists the pool: per seat, its card (shortLink and plain title), launcher state, and cache (`warm until HH:MM`, `exact` or `estimated`, or `cold`); and the cards needing an agent with their wait key. `--json` gives the same fields.

### 29.12 Tests

- **Unit:** the seat pattern; `expiry` (exact reading of the current process, a reading of a previous process ignored, estimated from `turn_ended_at`, cold without a turn); the choice of [§29.5](#295-routing-round) step 4 with every combination of warm, cold, busy, ended and limited seats; wait-key order; closing only after a search; a member whose card ended given a card in the same round instead of being closed; a gone member (supervisor gone, or `gave_up`) removed, its offer dropped and its card routed again, and a member between two supervisor restarts left alone; the answer record and its seeding (complete and cut-short answers, inputs after the latest answer); `delivered` updated at a turn's end and not for a turn whose agent was killed; `inputs` kept across rounds in which the card gets no agent and across a router restart; a comment B arriving during a turn on comment A, the turn failing and the holder restarting with its cursor past B: B delivered once, from the record; an input deleted before a turn removed by the reconciliation, with no prompt; attachments tracked by ID (two with the same date); a description-only card answered and then idle not needing an agent; reservations (a cold holder with a listed follow-up is offered no other card) and one outstanding offer per card across two rounds; prefix computation (record, user edit, several characters, removal); the note's wording, time and zone, and its place in the chunk budget; `kankan statusline` (reading written, the user's status line chained from each settings file, no seat, a failing user command).
- **Integration** (private tmux server, fake agents in Q&A mode, fake Trello): the acceptance tests of [functional §29.8](spec_functional.md#298-acceptance-tests). The fake agent writes cache readings through a fake status line; tests set lifetimes in seconds to make agents go cold.
- **Locks:** concurrent member registration, answer completion and member removal finish without a deadlock; `seatremove.complete` is never called with the lifecycle or pool lock held.
- **Start path:** a member started through the supervisor reaches `QaLauncher` under its own name, survives a launcher restart under that name, and is refused after its removal and while the pool is stopping.
- **Stop:** a stop between a member's registration and its start leaves no member registered or running; a router launcher restarted by its supervisor during a stop refuses to start, and `kankan start` clears the mark; an immediate stop of a member posting an answer completes the answer as the member is removed, and with Trello unreachable leaves the member registered for the next router start.
- **Type change:** the answer of a killed member is completed by its removal; a failed removal stops before `<other>-qa` is registered and a rerun finishes.
- **Crash points:** between registering a member and starting it; the existing `qa_after_turn_saved` point followed by an immediate stop and a start (the question is answered once); between writing an offer and taking it; between ending the old conversation and claiming the offered card; between a prefix write and its record update.
- **Live agents run** ([developer manual §3.5](../docs/developer-manual.md#35-live-run-with-real-agents)): two Q&A cards answered by two Claude agents, the exact note and the warm and cold prefixes, a closing after expiry with a short lifetime; with Codex, the estimated note.

**Documentation.** The Q&A part of the user manual ([`docs/user-manual.md`](../docs/user-manual.md) §5.3, “Questions: `Q&A` cards”) explains the dynamic pool (agents opened and closed with their prompt cache, which card goes to which agent, the expiry note) together with the meaning of the title prefixes (`🟢 ` warm, `⚪ ` presumed expired, none when no agent took the card, and that kankan strips only the prefix it wrote).

### 29.15 Accepted limitations

- An immediate stop leaves warm prefixes on the cards until the next router start removes them.
- A crash between a prefix write and its record leaves a prefix kankan treats as the user's text.
- A comment posted while an answer was being written, followed by a stop and start, counts as answered ([functional §29.4.2](spec_functional.md#2942-a-card-that-needs-an-agent)).
- A comment or attachment deleted by the user while it is listed in the answer record can make an available agent clear its session and take the card, only to find nothing new and not be prompted ([§29.5](#295-routing-round) step 3).
- A member that cannot complete its pending answer at removal (Trello unreachable) stays registered, idle, until a later round, stop or router start removes it.
- An estimated expiry can be wrong in both directions: a card may go to a new agent although the old cache was still warm, or stay with an agent whose cache already expired.

## 30. Alerts

### 30.1 Scope

A module `kankan/alerts.py` posts the alerts of [functional §30.3](spec_functional.md#303-alerts) on the `Alerts` card; the launcher, the supervisor, the agent commands' code check and `kankan up` call it on their failure paths; `settings_setup` and `boardconfig` handle the card like the `Instructions` card; `TrelloClient` gets a deadline that bounds every request of a post.

### 30.2 Posting

`alerts.post(project, kind, text, *, seat=None)` never raises and returns whether the alert was posted. `kind` is one of `launcher_stopped` (A1), `launcher_failed` (A2), `seat_given_up` (A3), `registry_lost` (A4), `code_mismatch` (A5), `up_failed` (A6); the title, the action text and the comment layout are constants in `messages.py`.

1. **Key.** `key = sha1(kind \0 seat \0 text)[:16]`, with `seat` empty for `up_failed`. `text` is the problem text only: the counter, the host name, the version line and the mention are outside it, so they never make two occurrences different.
2. **Lock.** The alerts lock `<gcd>/kankan/alerts.lock`, taken with a timeout of 5 s, part of the budget below (busy: log `alert_unposted` with `reason: busy` and return). It covers every step below, so a second process of the same clone sees the first one's attempt and comment. It is a leaf lock: no other kankan lock is taken while it is held, and `post` is never called while the project lock is held.
3. **Rate limit.** The record `<gcd>/kankan/alerts.json` is read: `{"people": {"at", "members": [[id, username, type], ...]} or null, "alerts": {key: {"at", "pending"}}}` (`people` caches the board's memberships, B6, for steps 4 and 6). Entries of `alerts` whose `at` is set and older than `alerts.REPEAT_HOURS` (24) are dropped; an entry whose `at` was cleared by a reset stays until its next occurrence. When the entry of `key` has an `at` less than `alert_min_interval_minutes` ago, its `pending` is incremented, the record is written (atomic write), `alert_suppressed` is logged with kind, seat and `pending`, and `post` returns without any Trello request. Otherwise the entry gets `at` = now before any Trello request, so the limit applies to attempts: when Trello is unreachable, a repeat does not retry every few seconds.
4. **Card and comments.** Each due post reads the live board view (B3) to check that `cfg.settings_list` is open and select its uppermost open `Alerts` card by position. The selected card is checked again for name, list and open state, and its members (`idMembers`) and comments are read. If it disappeared or moved, the next candidate from the board view is checked. When the board client can read a card's comments together with the card (`TrelloClient.card_with_comments`: on Trello, C1 with `fields=closed,idList,idMembers&actions=commentCard&actions_limit=1000&action_fields=idMemberCreator,data,date,type&action_memberCreator_fields=username`, comments newest first; checked on the test board on 2026-12-04, `actions_limit` above 1000 answers 400), this is one request; otherwise it falls back to two, the card (C1) and then its comments (M2, `TrelloClient.comments`, every page). The fallback is also used when the combined read is not supported by the board (the request is refused, or the response carries no `actions` field): the client then remembers it for the rest of the process. When there is no usable card, one is created at `pos=top` with `messages.ALERTS_DESC` (C6), found again by name after a create that timed out, as `settings_setup` does for its cards, and has no comments. A created card gets members as in [notifications technical §2](notifications_spec_technical.md#2-module-notify) (`ensure_members`): the board's members of type `admin` or `normal` other than kankan's account, from `people` (read again with B6 when missing or older than 24 hours), each added with `TrelloClient.add_card_member`, every one tried after a refusal (`card_member_failed`); the card's members are then those added. No `settings_list` configured, or the list archived or deleted: `alert_unposted` with `reason: no_list`. The card holds about 30 of kankan's comments plus the user's, far below the 1000 of one combined read.
5. **Previous comment.** The alert comments are kankan's own (author `kankan_member_id`) whose text ends with a marker `kankan:alert-<16 hex>-<digits>-<digits>`; comments of other authors are ignored by this step and by step 9. The previous comment is the newest alert comment whose marker carries `key` and whose date is within 24 hours of the local clock (a skew of minutes does not matter at this scale); none: this occurrence is the first, and `pending` is discarded, since the comment it would add to is gone.
6. **Mention** ([notifications functional §11](notifications_spec_functional.md#11-changes-to-the-alerts-specification)). A card with members other than kankan's account (`notify.kankan_member_id`, recorded by `init`) gets no mention: Trello notifies them. A card without such members is checked for member history (`TrelloClient.card_member_history`, one request): when it had members, no mention (`mention_silenced`, as `notify.mention`). Otherwise the comment mentions the board's admins other than kankan's account: the card is always kankan's, so its creator is not read. They come from `people` in the record, read again with B6 when this occurrence is the first, when the cached list is missing or older than 24 hours; the new list is cached. When B6 or the history read fails, the cached list is used if there is one, otherwise the comment has no mention, and `mention_failed` is logged, as `notify.mention` does.
7. **Comment.** The text of functional §30.3 ("Comment") with the mention, posted with `TrelloClient.add_comment` and the operation ID `alert-<key>-<N>-<epoch seconds>` (M1, M2 after a timeout); a comment of kankan's with that marker among those read in step 4 is taken instead, without another read. `N` (0 for a first occurrence) is part of the ID so that a repeat within the same second as its previous comment never has the previous comment's marker: the marker check would otherwise take the previous comment instead of posting. With a previous comment, the first line ends with ` +N since <YYYY-MM-DD hh:mm> UTC`: the previous counter and time are read from the previous comment's first line (`\+(\d+) since (\d{4}-\d\d-\d\d \d\d:\d\d) UTC$`; without them the counter is 0 and the time is the previous comment's date in UTC), and `N` is the previous counter + 1 + `pending`. After the post, `pending` is set to 0 (atomic write).
8. **Replace.** After the new comment is posted, the previous one is deleted (M6, 404 is success); never when the comment step 7 returned is the previous one. A failure logs `alert_previous_kept` with the error and is otherwise ignored: both comments stay until step 9 removes the older.
9. **Pruning.** Of the alert comments read in step 4 plus the new one, all but the latest 30 (`alerts.KEEP`) are deleted (M6), like `boardsettings._prune` keeps 10 on setting cards; a failure is logged and ignored.

`alert_posted` is logged with kind, seat, card and `repeat` (`N`, 0 for a first occurrence). Every `KankanError` or `OSError` after step 3 and before the new comment is posted logs `alert_unposted` with the reason and the error, and increments `pending`: the occurrence was not shown, and the next posted comment counts it. Nothing is deleted then, so the previous comment stays. The whole post, lock wait included, has a budget of 15 s (`alerts.TIMEOUT`): `TrelloClient.deadline(at)`, a context manager on the project's client, makes each request, its retries, the reread of `_write_once` and the wait of the per-process rate bucket stop at that time (`network_error`), and gives each attempt at most the time left as its socket timeout; so a busy lock or a stalled Trello delays the failure path by at most that. `post` never raises: any other exception (a corrupt record, a bug) is logged as `alert_unposted` with `reason: error` and swallowed, so the caller's exit code never changes.

A repeat within the limit makes no request; a repeat after it, on a card with members, makes four (the board, the card with its comments, the post, the delete), five with the fallback; on a card without members, one more (the member history) and B6 at most once a day. A first occurrence on a card with members makes the board read, the card read (one or two requests) and the post; a first occurrence that creates the card makes the board read, the create, B6 when the cache is old, one request per member added and the post.

**Reset.** `alerts.reset(paths)`, called by `kankan up`, `kankan start` and `kankan agent` before they start any agent, sets `at` of every entry to null and clears the cached `people`, under the alerts lock; `pending` is kept, so the counter stays true. An error writing the record is logged and ignored.

**Text.** The problem text is kankan's own error message. It can contain local paths, the host name and versions, which every board member can read; this is accepted, since the board's members are the people the agents work for. It must never contain the credential: `alerts.post` removes the API key and the token from the text (a hostile or faulty server can echo them in an error body) before computing the key and posting. It must be the same at every occurrence of the same problem: no process IDs, temporary paths, times or counters, which would make every occurrence a different alert and defeat both the repeats and the rate limit; the message constants of the posting points are written so.

### 30.3 Posting points

| Kind | Where | Condition |
|---|---|---|
| `launcher_stopped` | `launcher.main`, in the `except KankanError` branch | status `config_error` or `usage_error` (exit `FATAL_EXIT`), including `QaLauncher`'s missing `Q&A` list (raised by the router only: pool members never read the list) and an invalid adapter configuration: `load_adapter` and the launcher's construction run inside the `try`, so they exit with `FATAL_EXIT` like the launcher's other configuration problems instead of the CLI's `config_error` exit, which the supervisor restarted. Also after `run()` returns 0 when a `config_error` had made the launcher stop (`Launcher.stop_error`, the first such message, set beside `stop_after_task` by a tick, an activation, the assignment check, the settings refresh and the Q&A router's tick); the exit code stays 0 |
| `launcher_failed` | `launcher.main`: the `except KankanError` branch for other statuses except `network_error`, and a new `except Exception` branch that posts and re-raises | any exit the supervisor restarts; never the expected refusal of the Q&A pool (`qa_pool_refused`, exit 0) |
| `seat_given_up` | `supervisor.run`, before the endless wait | `MAX_RESTARTS` reached; the project is opened there (best effort: an error to open it is printed and the post skipped) |
| `registry_lost` | `Launcher.registry_lost`, after setting `stop_after_task` | once per launcher (the method returns early afterwards); the problem text is the message of the `config_error` the busy board check caught (a different `registry-id`, or a refused credential, which cannot be posted anyway); `stop_error` is not set, so the exit does not post A1 as well |
| `code_mismatch` | `agentcmds._check_code`, before raising | the project is opened from the command's working directory; any error to open it skips the post |
| `up_failed` | `cli`, around the `up` command | a `KankanError` from `up` and `sys.stdin.isatty()` false; the project is opened after the error, any error to open it skips the post |

The seat is passed for every kind but `up_failed`. The launcher and the supervisor print the same message in the pane as before, then post: the pane remains the first place an attached user looks.

### 30.4 The card on the board

**`settings_setup`.** `ensure_alerts_card(project, *, write)` runs in `settings_setup.ensure` after `ensure_instructions_card`, so that on a new board the `Alerts` card, created last at the top, is above the `Instructions` card:
- none: create at `pos=top` with `ALERTS_DESC` (C6);
- one: rewrite the description when its normalized form differs (C9, same normalization as the `Instructions` card), reporting `messages.ALERTS_CARD_UPDATED`;
- two or more: no write (the settings evaluation sets `Error`).

**No reordering.** `ensure_instructions_card` still creates a missing card at `pos=top`, so a card recreated while the `Alerts` card exists lands above it. Neither function moves an existing card: `ensure_instructions_card` no longer moves its card to the top, nor puts the `Login` card back above it, and `messages.INSTRUCTIONS_CARD_MOVED` and `messages.INSTRUCTIONS_CARD_NOT_FIRST` are removed. `doctor --no-fix` reports "Alerts card missing", "Alerts card outdated", "Instructions card missing" and "Instructions card outdated" and writes nothing. Launchers never write either card except `alerts.post` creating a missing `Alerts` card at the top.

**`boardconfig`.** `ALERTS_TITLE = "Alerts"` gets a pseudo-key `alerts`, handled like `INSTRUCTIONS_KEY` and `LOGIN_KEY`: never an unknown setting; duplicates get `Error` through the same path as duplicate setting titles. The `Error` written there is owned by the board settings records like other setting-card errors.

**`boardsettings._prune`.** Keeps 10 of kankan's comments on a setting card; its pattern skips alert markers (`kankan:alert-`), so the `Error` feedback on a duplicate `Alerts` card never prunes alerts.

**`destroy`.** No change: the card is one of the cards of kankan's lists that `destroy` deletes; `alerts.json` is local state removed with the rest of `<gcd>/kankan`, and `alerts.lock` is handled like kankan's other lock files.

### 30.5 Configuration

`alert_min_interval_minutes` (integer, default 5, minimum 0; 0 removes the rate limit) in the project configuration, validated by `config` like `qa_poll_seconds` except that 0 is accepted. The repeat window (`alerts.REPEAT_HOURS`, 24, also the age of the cached admins), the number of comments kept (`alerts.KEEP`, 30) and the budget (`alerts.TIMEOUT`, 15 s) are constants.

### 30.6 Concurrency

- The alerts lock serializes posts across the processes of one clone; the second of two processes with the same key is suppressed by the rate limit, or, with the limit at 0, finds the first one's comment and replaces it.
- Each clone keeps its own rate limit: clones on different machines can each post the same alert once per interval.
- Clones on different machines share no lock: two of them posting the same alert at once can both find the same previous comment, both post and both delete it (one gets 404). Two comments with the same counter then stay; the next repeat replaces only the newer, and pruning removes the other. This is accepted.
- The 15 s budget bounds Trello requests and the alerts lock; the board reader's store lock (`board-cache`, held briefly by any process storing a read or a write mark) has its own 60 s timeout outside it. This is accepted: that lock is held only for local file writes.
- The alerts lock is a leaf; `post` is called only on failure paths, outside the project lock, the conversation locks and the settings locks. `launcher.main` posts after the exception has left every `with` block of the launcher.

### 30.7 Security

- Alert texts come from kankan's messages and error texts, never from Trello text typed by users. The counter and the time read back from the previous comment are taken only from kankan's own comments and only through the pattern of [§30.2](#302-posting) step 5; anything else gives `N` 1.
- The record holds the board members' Trello IDs, usernames and roles, which every board member can see anyway. The record and the lock live under `<gcd>/kankan` like the other state files, opened without following symbolic links (`config.open_nofollow`).

### 30.8 Trello usage

No new endpoint and no new capability: existing capabilities get new uses, added to their usage notes in [`kanban_requirements.md`](kanban_requirements.md):
- C1 with the card's comments nested, when the board supports it (one read checks the card and gives the previous comments; the same comment data as M2); otherwise C1 then M2. Recorded as an optional form of C1 with that fallback as its workaround. B3 (live `kankan` list and its cards), C6 (create `Alerts` at the top), C9 (`doctor` rewrites its description), M1/M2 (the alert comment, found again after a timeout), the card-member capabilities of the notifications feature (members of a created `Alerts` card, member history of a card without members), M3 (mention of the admins on a card that never had members), M6 (deleting the replaced comment, pruning to 30), B6 (the board's members, cached for up to 24 hours).
- The nested parameters of C1 (`actions=commentCard`, `actions_limit`, `action_fields`, `action_memberCreator_fields`) were checked on the test board on 2026-12-04 and are recorded in [`aiknowledge/trello.md`](../aiknowledge/trello.md): the card's comment actions come newest first with the fields of M2.
- C3 is no longer used within the `kankan` list: `doctor` does not move the `Instructions` card.
- The only new requirement is a board behaviour outside the API: deleting a comment removes the notification it created, checked by hand on Trello on 2026-11-22 for a mention (M3); for the notification of a card's members (M8) it is not yet observed ([§20](#20-behaviour-not-yet-observed)). Without it, each repeat would leave one more notification.

### 30.9 Changes to the initial technical specification

This feature changes chapters 1–20 of this file as follows; the changes are folded into those chapters when the specification is consolidated.

**§8 Processes and launcher.** Add: "On the failure paths of [§30.3](#303-posting-points), the launcher, the supervisor, the agent commands' code check and `kankan up` without a terminal call `alerts.post` after printing their message; the exit codes and the supervisor's restart policy are unchanged."

**§8.2 Supervisor.** Add: "When it gives up, it posts `seat_given_up` before waiting."

### 30.10 Changes to the board settings and card instructions technical specifications

**Board settings.** The reserved names of the `kankan` list are `Instructions`, `Login` and `Alerts` ([§30.4](#304-the-card-on-the-board), `boardconfig`).

**Card instructions, §23.6.** `ensure_instructions_card` runs before `ensure_alerts_card` ([§30.4](#304-the-card-on-the-board)); it still creates its card at `pos=top`. The clause "when another open card of the list read has a lower `pos`, it moves the card to the top (C3, `pos=top` within the same list) and reports `messages.INSTRUCTIONS_CARD_MOVED`; both reports are joined with "; " when both apply" is removed. In the `doctor --no-fix` reports, "Instructions card not at the top of the kankan list" is removed.

### 30.11 Tests

- `tests/test_alerts.py` with the fake Trello server: a created card gets the admins and normal members (not kankan, not observers) and its comment no mention; a card without members that never had any gets the mention of the admins, without reading the card's creator; a card whose members were removed gets no mention; a member refused while adding: the others are added; the board's members cached, read again at a first occurrence, after 24 hours and after a reset, stale list used when B6 fails; rate limit: a repeat within `alert_min_interval_minutes` makes no request and counts in `pending`, the next post's counter includes it, 0 removes the limit, a failed post counts as an attempt, `reset` lets the next occurrence post and keeps `pending`; a repeat after the limit makes four requests, five with the fallback (a fake server refusing the nested parameters or ignoring them, remembered for the rest of the process); with the limit at 0: first occurrence without counter; second with `+1 since` the first comment's time and the first deleted; third with `+2` and the same time; a repeat within the same second as the previous comment (fake clock not advanced) still posts and deletes only the previous one; repeat after 24 hours (a fake clock) and after the user deleted the comment start again without counter; different texts kept apart; the user's comments never matched nor deleted; delete of the previous comment failing (both stay, `alert_previous_kept`); post failing (previous comment kept); archived card recreated at the top; upper duplicate used even after posting on the lower card; archived `kankan` list stops posts even after successful posts; Trello failing (logged, no exception, budget respected with the fake server's `delay` fault); pruning to 30 alert comments.
- Launcher and supervisor: a fatal start (archived `Q&A` list) posts `launcher_stopped` and still exits `FATAL_EXIT`; an injected exception posts `launcher_failed` and is re-raised; the supervisor's give-up posts once.
- Agent commands: the mismatch test of `tests/test_cli.py` also checks the alert, a second command suppressed by the rate limit, and the replacement with `+2` after a reset.
- `up`: without a terminal (stdin not a TTY) an `up` error posts `up_failed`; with a TTY it does not.
- `up`, `start` and `agent` call `alerts.reset` before starting agents.
- `config`: `alert_min_interval_minutes` default 5, 0 accepted, negative refused.
- `settings_setup`/`doctor`: on a new board `Alerts` first and `Instructions` second; a missing `Instructions` recreated above an existing `Alerts`; rewrite; reordered cards left in place; `--no-fix` reports; `boardconfig`: `Alerts` reserved, duplicates get `Error`.

## 31. Unexpected agent dialogs and logged-out agents (not implemented)

### 31.1 Scope and current gap

Modules: `kankan/launcher.py`, `kankan/qa_launcher.py`, `kankan/adapters.py` with `adapters_default.json`, `kankan/forward.py`, `kankan/labels.py`, `kankan/messages.py`, `kankan/config.py`, `kankan/seatstate.py`, a new `kankan/login.py`, the `status` command, and the fake agent of the tests. Trello calls used: label add/remove, `add_comment` and the comment reads of the board reader, all already in [`kanban_requirements.md`](kanban_requirements.md), which is unchanged.

**Gap.** `Launcher.check_inactivity` is called only from `working()`. In `idle` with `pending_writes` (new-conversation command sent, prompt pending) or with `prepared` (claimed card, nothing sent), `flush_assignment` waits for `can_write` forever and no timer runs; `unknown_since` is reset by `assign()` and never set. In the live run of 2026-11-26 the audit log of `codex-1` ends with `pane_write "/new"` while the seat state is `launcher_state: idle` with a task, and `classify()` returns `unknown` on the saved pane.

### 31.2 Screen watch

A new method `Launcher.watch_screen(cls)` runs in `step()` on every pass after `answer_dialogs`, for every state except `starting` (startup keeps `start_deadline`), in both `Launcher` and `QaLauncher`:

- `cls.state == "unknown"`: `unknown_since = unknown_since or now`; also store `unknown_text = adapters.tail(screen, 15)` and its fingerprint `sha1(unknown_text)` at the start of the episode and whenever the fingerprint changes.
- any other state: if an episode is open, close it ([§31.4](#314-recovery)); `unknown_since = None`.
- `now - unknown_since >= cfg.screen_blocked_minutes * 60` and the episode is not reported: report it ([§31.3](#313-report)).

`check_inactivity` keeps only the ready-without-signal branch; its unknown branch is removed. The QA launcher's equivalent check is changed the same way.

**Holding a card** means `self.task` or `self.prepared` or `self.pending_writes` is set (for the QA launcher, a conversation card is held). Without a card, the episode follows [§31.5](#315-seat-without-a-card).

**Last write.** `paste()` and `tmux.send_keys` calls made by the launcher record `last_write = (monotonic, text)`. At the start of an episode, a `last_write` less than 60 s old is kept as `episode.suspect_write` and logged as `write_unconfirmed`.

### 31.3 Report

With a card: `labels.set_label(project, card, cfg.label_error, "screen", seat, comment=messages.SCREEN_BLOCKED.format(...), op_id=f"screen-{task_id}-{episode}")`, where `episode` is a counter kept in the seat state so a restarted launcher does not post twice. The comment holds the excerpt in a fenced block (at most 15 lines and 1500 characters, from `adapters.clean`, so colour codes and URLs are already removed; backticks in the excerpt are replaced by `'` so the fence cannot be closed), the suspect write when present, the tmux session name and the `keys:` syntax. The comment's action ID is saved as `episode.comment_id` and its date as `episode.comment_date`.

Seat state (`seatstate`), new optional field `screen_blocked = {episode, since (UTC ISO), card, fingerprint, excerpt, comment_id, comment_date, error_set, user_cleared}`, written when the episode is reported and cleared when it closes. `kankan status` reads it.

Audit events: `screen_unrecognized` (episode start: seat, card, excerpt), `write_unconfirmed`, `screen_blocked` (reported: seat, card, minutes), `screen_recovered`, `screen_keys_sent`, `screen_keys_refused` (reason `changed` or `invalid`).

**User removed the `Error`.** On each periodic board check while an episode is reported, if the card no longer carries `label_error` and `labels.label_cause` says the cause was `screen`, set `user_cleared`; the label is not set again in this episode.

### 31.4 Recovery

When a recognized classification closes a reported episode: if the card still carries `Error` with cause `screen`, `labels.clear_label(project, card, cfg.label_error, "screen", seat)` and comment `messages.SCREEN_RECOVERED` (op id `screen-ok-{task_id}-{episode}`); log `screen_recovered`; clear `screen_blocked`. The launcher state was never changed by the episode, so `flush_assignment`, `working()` and the other handlers simply continue on the next pass. An unreported episode closes silently except for the audit entry.

### 31.5 Seat without a card

The episode is logged (`screen_unrecognized`, `screen_blocked` with `card: null`) and saved in `screen_blocked`; no label. `idle()` claims no card while `cls.state == "unknown"` (the tick is skipped, `next_tick` unchanged), so no card moves to the seat's list behind a dialog. With the alerts feature, the launcher posts A7 through the alerts module (same alert key: seat + fingerprint) when the episode is reported.

### 31.6 Answering from the board

While an episode with a card is reported and not `user_cleared`, the launcher polls the card's comments at `qa_poll_seconds` pace through the board reader (comments after `episode.comment_date`, freshness as for `forward.poll`), skipping comments by kankan's own member. A comment whose first line matches `^\s*keys:\s*(.+)$` (case-insensitive) is parsed into tokens split on spaces:

- valid tokens: one printable non-space character (sent literally with `send-keys -l`), or one of `Enter Esc Tab Space Up Down Left Right BSpace` (case-insensitive, sent as tmux key names); at most 10;
- an invalid token or more than 10: reply `SCREEN_KEYS_INVALID`, log `screen_keys_refused reason=invalid`;
- before sending, capture the pane again: if it is not `unknown` or its fingerprint differs from `episode.fingerprint`, reply `SCREEN_KEYS_CHANGED` with the new excerpt (when still unknown) and log `screen_keys_refused reason=changed`;
- otherwise `tmux.send_keys` with the tokens, ignoring the quiet rule of `quiet()` (the user asked for these keys), reply `SCREEN_KEYS_SENT`, log `screen_keys_sent`.

Each comment is used once: its action ID is stored in `screen_blocked.keys_done` (list) before sending, so a crash between storing and sending loses the keys rather than sending them twice (the user can reply again). Replies use op ids `screen-keys-{action_id}`. `Esc` is accepted only on this path; `paste()` and `answer_dialogs()` keep refusing interrupt keys.

### 31.7 Settle before the first write

`Launcher` keeps `settle_until = None` after every agent (re)start; `can_write` returns False until the screen has been `ready` on consecutive passes covering `cfg.ready_settle_seconds` (it tracks `ready_since`, reset on any non-ready classification). This applies to the first write after `starting` → other state; later writes use the existing rule. The startup transition to `idle` itself is unchanged, so claiming a card is not delayed, only its first write.

### 31.8 Known dialog

`adapters_default.json`, Codex `known`, appended:

- `name`: `model_retirement`; `patterns`: `retires on`, `use existing model`; `all`: true; `answer`: `["2"]`.

The answer key is confirmed on the real pane (Codex v0.172.0, live run of 2026-11-26): the key `2` alone selects and confirms "Use existing model", as `3` does in `model_switch`; Codex then showed its prompt and the launcher's pending prompt went through unchanged. `answer_dialogs` logs `dialog_answered` with a new field `excerpt` (`adapters.tail(screen, 15)`) for every known dialog, so the retirement date stays in the audit log. A saved copy of the pane is the fixture of the classification test.

### 31.9 Configuration and messages

`config.py`, project configuration: `screen_blocked_minutes: int = 3` and `ready_settle_seconds: int = 10`, both positive integers, validated like `poll_seconds`.

`messages.py`: `SCREEN_BLOCKED`, `SCREEN_RECOVERED`, `SCREEN_KEYS_SENT`, `SCREEN_KEYS_CHANGED`, `SCREEN_KEYS_INVALID` with the texts of [functional §31.3](spec_functional.md#313-seat-blocked-by-an-unrecognized-screen). `UNKNOWN_SCREEN` is replaced by `SCREEN_BLOCKED`. `MODEL_START_FAILED` gets the screen excerpt when startup ends on an unknown screen.

### 31.10 Tests

- **Fake agent:** a scenario step `dialog_after(seconds, text, answers)` that shows a full-screen dialog after a delay (also after the first write) and returns to ready on one of `answers`.
- **Integration (real tmux, fake Trello):** acceptance tests 1–9 and 11 of [functional §31.12](spec_functional.md#3112-acceptance-tests), with `screen_blocked_minutes` and `ready_settle_seconds` lowered through the configuration.
- **Unit:** `keys:` parsing; excerpt cleaning and fence safety; `classify()` of the saved retirement pane gives `known/model_retirement`.
- **Live agents run** (`tests/live/agents_e2e.py`): no new step; a blocked seat is visible in the runner's card lines as `Error`, and diagnostics already save pane captures.

### 31.11 Logged-out agent

**Adapter.** New pattern group `logged_out: List[str]` (validated like the other groups). `classify()` returns `Classification("logged_out", pattern)` with the precedence known dialog, trust, limit, working, **logged out**, ready, unknown: a working screen is never logged out. Default patterns, checked on the screens captured on 2026-12-03 ([adapter notes](../docs/adapter-notes.md#logged-out-and-expired-login-screens-2026-12-03)) except the ones marked *documented*:
- Claude: `please run /login` (`Login expired · Please run /login`, `Not logged in · Please run /login`), `login expired`, `not logged in` (also the footer `Not logged in · run /login` of an agent that starts logged out on its normal prompt), `select login method:` (the login screen), `oauth token (has )?expired` and `invalid api key` (*documented*); none of them may match the advance warning `⚠ Your login expires in 1 day · run /login to renew` (a unit test checks the default patterns against it);
- Codex: `sign in with chatgpt` (the sign-in screen, shown also about 10 seconds after an expired login first looks ready), `finish signing in via your browser` (the screen opened when a prompt's `Enter` reaches the sign-in screen), `please (sign|log) in again`, `you.?ve been signed out` and `(access|refresh) token.{0,30}(expired|revoked|invalid)` (*documented*).

`kankan adapter check` shows the new state. **Fixtures:** the screens captured with temporary configuration homes (Codex `CODEX_HOME`, Claude `CLAUDE_CONFIG_DIR`), empty or holding fabricated credentials, are in `tests/fixtures/screens/login/`, named after the expected state; the implementation moves them into `tests/fixtures/screens/`, where the classification test reads them. A real server-side expiry has not been observed: its messages are confirmed when first seen (the audit entry keeps the screen, below). Findings go to [`docs/adapter-notes.md`](../docs/adapter-notes.md).

**Advance warning.** New adapter group `login_expiring: List[str]`, default for Claude `your login expires in (?P<left>[^·\n]+?)\s*·\s*run /login to renew` (the text Claude Code prints, confirmed by the user on 2026-11-26), empty for Codex until observed. It is matched separately from `classify()`, on every screen read, and never changes the classification. A match writes `expiring = {left, seen_at, host}` for the type into `agent-login.json` (cleared after an hour without a match, or when the type is logged out). Once per type and UTC day (`expiring.notified_day`, set under the lock before posting, so two seats do not both post): with the alerts module, A9 with key `(login-expiring, type)`; otherwise, when the seat holds a card, `add_comment` with `messages.AGENT_LOGIN_EXPIRING` and op id `login-expiring-{type}-{day}`, no label; without a card, only the audit entry `agent_login_expiring` (logged in every case). `kankan status` prints the warning per seat of the type.

**Confirmation.** On a `logged_out` classification the launcher asks `login.confirm(project, type)`, which runs the adapter's `login_check` (timeout `doctor.LOGIN_TIMEOUT`, 15 s) without blocking the launcher's loop (a worker thread, like the version and catalog preparations), and returns `out`, `in` or `unknown` (timeout, no `login_check`). `in`: log `login_pattern_unconfirmed` with the excerpt, treat the screen as `unknown` for this pass (the rules of [§31.2](#312-screen-watch) apply). `out` or `unknown`: the type is logged out. Both checks read only the local credentials (observed 2026-12-03): Claude Code discards its credentials when a refresh fails, so `claude auth status` agrees with its error screen, but Codex leaves `auth.json` as it was and `codex login status` keeps answering logged in while the agent shows its sign-in screen. New adapter key `login_check_confirms: bool` (default `true` for Claude, `false` for Codex): when `false`, a match counts only on an authentication screen. For the captured Codex dialogs, require the welcome heading, the sign-in choice or browser instruction, and its matching footer (`Press enter to continue` or `Press esc to cancel`) as a standalone dialog without the normal input prompt. Other Codex error patterns require a confirmed error-screen layout before they can trigger logout. The check is used only for recovery, where a check that always passes is caught by the *No loop* rule below.

**Record.** `<gcd>/kankan/agent-login.json`, written under `agent-login.lock`: per type `{since, host, last_check, last_check_result, checker_pid, recovered_at, resend_blocked, alert_posted}`. A type is logged out while it has `since`. Writing `since` when it is absent starts an episode (log `agent_logged_out` with seat, card, excerpt, pattern). Every launcher reads the record on each pass (cheap local read).

**Launcher.** New launcher state `logged_out` (no inactivity check, no screen watch timer):
- entered from any state when the own screen is logged out (confirmed) and, from `idle` without a task, also when the record says the own type is logged out, so idle seats stop claiming before they fail;
- with a task: `labels.set_label(..., cfg.label_error, "login", seat, comment=messages.AGENT_LOGGED_OUT, op_id=f"login-{task_id}-{since}")`;
- `step()` in `logged_out`: no tick, no claim, no write. The launcher whose `checker_pid` is itself, or whose `checker_pid` is dead (procutil liveness), runs the login check every `cfg.login_poll_minutes`, taking over `checker_pid` under the lock, so one check per type per project per interval;
- check `in`: write `recovered_at = now`, clear `since` (log `agent_logged_in`). Every launcher of that type in `logged_out` then clears its `Error` with cause `login` (`labels.clear_label`), comments `AGENT_LOGGED_IN` (op id `login-ok-{task_id}-{since}`), and, holding a task, queues `messages.PROMPT` as a pending write and returns to `idle` with that pending write (sent by `flush_assignment` on a ready, settled screen, then `working`); without a task it returns to `idle`;
- startup: `startup_step` treats a `logged_out` classification as not ready and not failed; the launcher sets the record and waits in `starting` without the start deadline (`start_deadline` is reset to now + `start_timeout_seconds` when the record is cleared).

**No loop.** On a new episode for a type whose `recovered_at` is less than 5 minutes old and whose last check said `in`, set `resend_blocked`; the comment is `AGENT_LOGIN_DISAGREES` instead of `AGENT_LOGGED_OUT`. While `resend_blocked`, a recovery clears nothing by itself; each launcher holding a task watches its card (periodic board check) and, when the user has removed `Error` with cause `login`, queues the prompt and returns to `idle` as above. `resend_blocked` is cleared when an episode ends without it being needed (an hour without a new episode).

**Q&A seat.** `QaLauncher` follows the same states; its conversation card gets the `Error`; the router of the questions feature skips a logged-out type when opening conversations.

**Status and doctor.** `kankan status` reads `agent-login.json`. `doctor` unchanged.

**Alerts.** A8 through the alerts module with key `(login, type)`, posted by the launcher that started the episode (`alert_posted` prevents doubles).

**Configuration and messages.** `login_poll_minutes: int = 2` (positive integer). `messages.py`: `AGENT_LOGGED_OUT`, `AGENT_LOGGED_IN`, `AGENT_LOGIN_DISAGREES`, `AGENT_LOGIN_EXPIRING` with the texts of [functional §31.8](spec_functional.md#318-logged-out-agent).

**Tests.** The fake agent gets a `logged_out` scenario step (prints a login error and returns to its prompt) and a fake `login_check` command driven by a file the test writes (exit 0 or 1, or sleeps for a timeout); acceptance tests 12–17 of [functional §31.12](spec_functional.md#3112-acceptance-tests). Unit: the new classification precedence (a working screen with login words is working); the advance warning matches `login_expiring` and no `logged_out` pattern; acceptance test 18.

### 31.12 Changes to the initial technical specification

- **§8.3 Launcher startup, step 6:** a failure at the startup deadline on an unrecognized screen includes the screen's last lines.
- **§8.4 State machine:** an unrecognized screen is checked in every state holding a card, not only `working` and `suspending` ([§31.2](#312-screen-watch)); the column "Inactivity check" keeps its meaning for ready-without-signal.
- **§8.5 Cycle and signals, step 3:** the first write after an agent start waits `ready_settle_seconds` of ready screen ([§31.7](#317-settle-before-the-first-write)); a claim is not made while the screen is unrecognized ([§31.5](#315-seat-without-a-card)).
- **§8.6 Pane observation and writes:** a new state **logged out** between working and ready ([§31.11](#3111-logged-out-agent)).
- **§8.6 Pane observation and writes, item 5:** "unknown → no writes; if it persists in `working`, `Error` with a comment" becomes "unknown → no writes by kankan; after `screen_blocked_minutes` in any state holding a card, `Error` with the screen's last lines, removed when the screen is recognized again; keys only from a user's `keys:` comment".
- **§8.4 State machine:** new state `logged_out` (no inactivity check) ([§31.11](#3111-logged-out-agent)).
- **§8.7 Adapters:** new indicator groups *logged out* and *login expiring* (the latter informational, outside the classification), and the key `login_check_confirms`.
- **§18.1 Strategy:** the fake agent also simulates a dialog that appears after the agent is ready, a login error, and a login check.
- **Questions technical:** `QaLauncher` runs the same screen watch; a `keys:` comment is filtered out before a comment can open a question turn.
- **Alerts technical:** alert A7 with key seat + fingerprint ([§31.5](#315-seat-without-a-card)); alert A8 with key login + type and A9 with key login-expiring + type ([§31.11](#3111-logged-out-agent)).
