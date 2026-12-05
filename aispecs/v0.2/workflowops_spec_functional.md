# Phase workflow (not implemented) — functional specification: operations

**Set.** Part of the phase workflow specification; the board, the phases and the cards are in [`workflow_spec_functional.md`](workflow_spec_functional.md), which lists the other files. This file describes setting a project up, the board version and its migration, the checks and repairs, the destruction of a project, how kankan reads the board, what happens on errors, and the command reference.

## 1. Scope

A project is bound once to a board with `kankan init`, kept healthy with `kankan doctor` and `kankan reconcile`, migrated to a new board layout with `kankan migrate`, and taken apart with `kankan destroy`. The agents themselves are run with the commands of [agents §7](workflowagents_spec_functional.md#7-running-the-agents).

## 2. Setup

### 2.1 `kankan init <board-url> [--credentials <file>] [--takeover] [--reauth]`

Run once in the project clone (kankan extracts the board's short link from the URL). Under the project lock it:
1. checks or acquires the credentials ([§2.2](#22-credentials));
2. writes the `kankan-registry` block into the board description, with `board-version: 2`, waits a few seconds and reads it back ([§2.3](#23-board-binding));
3. finds or creates the lists `Analysis`, `Implementation`, `Review`, `Integration`, `Done`, `Blocked` and `kankan`, in that order; lists with those names are offered for adoption (an adopted list keeps its cards, which enter that phase; an adopted `kankan` list keeps its cards, those that are not settings or reserved cards getting `Error`);
4. creates the labels `HOLD`, `question`, `Answer needed` and `Error`, or finds them by name;
5. records kankan's own Trello account (the token's owner) and warns when it is an admin of the board, the sign of a person's token: kankan needs its own account, invited to the board;
6. asks for the project's `test_command` (may be left empty) and its `doc_globs` (default `*.md`, `docs/**`, `aispecs/**`, `aiplans/**`);
7. asks for the default integration branch (default `kankan-agents`) and records the user branch (`main` if it exists, otherwise the checked-out branch); an integration branch that does not exist locally is adopted from `origin/<name>` when present, otherwise created from the user branch, never reset or force-pushed; changing the default integration branch is refused while an instance runs, a card is held or kankan records an `integration:` branch ([workflow §9.8](workflow_spec_functional.md#98-integration-branches-per-card)); `init` never takes ownership of an existing branch as an `integration:` branch;
8. writes the project configuration and `git config kankan.integrationBranch`;
9. installs the `pre-push` hook that refuses pushing `refs/agent-*` and pushing to the default integration branch or to an `integration:` branch kankan created except for kankan’s publication of integrated work, including retries; a foreign hook is reported, never overwritten;
10. adds kankan's exclusions to the repository's `info/exclude`, and warns when the default integration branch or an `integration:` branch is checked out in a worktree;
11. creates the `kankan.tune` folder structure with its readme files when missing ([skills §8](workflowskills_spec_functional.md#8-kankantune-overriding-and-extending-skills));
12. prints `Populating board...` and creates in the `kankan` list the `Instructions` card and the `Alerts` card. The phase setting cards are created by the first `kankan up`, which names the agent types ([agents §4.4](workflowagents_spec_functional.md#44-seeds-and-kankan-up)).

`init` is idempotent. `init --reauth` repeats only the credential acquisition. `init` on a board of an older board version refuses and names `kankan migrate` ([§3](#3-board-version-and-kankan-migrate)).

### 2.2 Credentials

Lookup order: the environment variables `KANKAN_TRELLO_KEY` and `KANKAN_TRELLO_TOKEN`; the `.properties` file given with `init --credentials <path>` (keys `kankan.trello.key` and `kankan.trello.token`, names configurable; the path is saved); `~/.config/kankan/credentials` (permissions 600). When they are missing or invalid, `init` asks for the API key, which the user gets from Trello's Power-Up admin page signed in as kankan's own Trello account, and the token, with an authorization URL for the entered key (scope `read,write`, expiration `never`); it checks the token and saves them. Trello's rate limit applies per token: projects sharing a token share it.

### 2.3 Board binding

Two clones bound to the same board would let two agents take the same card. `init` generates a random `registry-id`, writes it into the board description and the project configuration, waits and reads back, stopping on a different value. `init` on a board bound to another clone refuses unless `--takeover` is given, to be used only after stopping the other clone's agents. Before binding, `--takeover` checks what the other clone would leave stranded (cards held in phase lists whose work is in the other clone, cards in `Blocked` whose merge worktree is there, the default integration branch or an `integration:` branch with cards in the workflow missing from `origin`), lists it with what to do, and asks `Take over anyway? [y/N]`; declining, or no terminal, stops with `needs_action` and the board unchanged. Every board read of kankan includes the description: when the `registry-id` does not match, commands answer `config_error` and instances stop after their current task (alert A4).

### 2.4 Project configuration

The project configuration (in `<git common dir>/kankan/`, private to the clone) holds what is local or could run commands, never on the board: the board and list IDs, the `registry-id`, the default integration and user branches, the `integration:` branches kankan created (with the commit each was created from) and each card's integration branch, `test_command` and its timeout, `doc_globs`, `push_main` (publish the default and per-card integration branches to `origin`), `spec_dir` and `plan_dir`, the agent configuration saved by `kankan up`, the poll settings, `attachment_max_bytes`, `screen_blocked_minutes`, `ready_settle_seconds`, `harness_ready_seconds`, `login_poll_minutes`, `login_attempt_minutes`, `alert_min_interval_minutes`, `teamreview_timeout_minutes`, and the inactivity time. The user manual's configuration reference lists the keys the user may edit and their defaults.

## 3. Board version and `kankan migrate`

**Board version.** The board layout has a version, recorded as `board-version: <n>` in the `kankan-registry` block. It is not kankan's version: a new board version is defined only when kankan changes the board layout drastically (new or removed lists, a different meaning of the lists); cosmetic changes keep the board version. The board version of the phase workflow is **2**; a board without the line is version 1 (the seat-based layout: `Backlog`, `Q&A`, per-seat lists).

**Refusal.** A kankan whose board version differs from the board's refuses every command except `migrate`, `doctor`, `destroy`, `status` and `--version`, with `config_error`: "board version 1, this kankan needs 2: run `kankan migrate`" (a board newer than kankan: "the board was set up by a newer kankan (board version 3): upgrade kankan"). Launchers and the dispatcher stop with alert A1. `kankan doctor` reports the mismatch with the same step.

**`kankan migrate`** converts a version-1 board to version 2, under the project lock:
1. requires the old agents to have stopped before the upgrade and the board to be bound to this clone. A card still held by a stopped seat is migrated with its work;
2. creates the lists `Analysis`, `Implementation`, `Review`, `Integration` (adopting lists with those names), keeping `Done`, `Blocked` and `kankan`;
3. renames the old `Question` label to `Answer needed` and makes the new `question` label available for question cards;
4. places cards by their v1 list and progress as described below, preserving card branches, unfinished work, `HOLD`, handoff summaries and conversations;
5. replaces the old model and effort cards (`Implementation Agents`, `Review Agents`, `Q&A Agents`) with the phase setting cards, keeping each harness's tick where the model version and effort are still offered, as the corresponding [compact agent type](workflowagents_spec_functional.md#3-agent-types): a ticked model alias without a version (such as Claude Code's `sonnet`) becomes the version the alias names at migration time, so the agents go on running the same model (the old `Q&A Agents` tick seeds nothing: question cards are served by the implementation phase); the cards are completed by the next `kankan up`;
6. archives the emptied old lists and retires seat records and worktrees only after their cards and unfinished work have been accounted for. If kankan cannot establish which card owns work, it reports the seat, worktree and any candidate card, leaves the work intact and pauses migration for the operator;
7. writes `board-version: 2`, last.

| v1 location | Where the card goes in v2 |
|---|---|
| `Backlog` | `Analysis`, retaining backlog order. A queued merge request goes directly to `Implementation` with its original source commit. |
| A seat’s `In Progress` | `Implementation`, with the card branch and unfinished edits. The description or handoff summary and thread guide work when there is no v2 plan. |
| A seat’s `Implemented` | `Review`. The reviewer uses the original description or handoff summary, thread and branch changes. |
| A seat’s `Review` | `Done` if integration is confirmed, otherwise `Integration` if review completion is confirmed, otherwise `Review`. Resume at the earliest unfinished step that kankan can establish. |
| `Q&A` | `Analysis` with the new `question` label, then `Implementation` with `Question done`. The conversation resumes from its newest unanswered input. Previously posted answers stay on the card. |
| `Blocked` and `Done` | Stay in their respective lists. A blocked card keeps its reason and any unfinished conflict resolution. |
| `kankan` and user-created lists | Migrate the settings in place and leave cards in user-created lists where the user placed them. |

`migrate` prints each step as it completes; it is repeatable after an interruption, doing only what is left, and a board already at version 2 gives "nothing to migrate". Every later change of board version comes with its own `migrate` steps.

## 4. `kankan doctor [--no-fix] [--offline]`

Checks the machine and, inside a clone, the project; fixes what is safe and prints the manual steps for the rest. Exit 0 when no manual step remains, 14 (`needs_action`) otherwise; warnings do not fail.
- **Machine:** Git ≥ 2.38, tmux ≥ 3.2, each harness on the `PATH` and its command in full-access mode, `kankan` on the login `PATH` (agents also get a private `kankan` wrapper first on their `PATH`), each harness's login (a failure is a warning), the skill links (installed or refreshed), `KillUserProcesses` (warning), lingering when an autostart unit exists.
- **Project:** binding, board version ([§3](#3-board-version-and-kankan-migrate)), adapters, the `pre-push` hook, `info/exclude`, the default integration branch (exists, not checked out) and its divergence from the user branch, each `integration:` branch kankan created (not checked out; ahead of and behind the default integration branch; deleted by the user, reported as information, since the next labelled card creates it again), the autostart unit (a generated unit missing `kankan` or a harness on its `PATH` is rewritten keeping its state; an edited one is reported), the `kankan.tune` structure ([skills §8](workflowskills_spec_functional.md#8-kankantune-overriding-and-extending-skills)).
- **Online:** credentials (`kankan init --reauth`), kankan's account (manual step when it is an admin of the board), the binding, the workflow lists (unarchived or recreated), the `kankan` list and its cards: the phase setting cards (missing ones recreated with the values in force; checklists synchronized with the saved configuration and the adapters' lists, withdrawn ticks replaced as in [agents §4.6](workflowagents_spec_functional.md#46-withdrawn-combinations); combinations checked; the effective type per harness and phase printed), the `Instructions` and `Alerts` cards (created when missing, description rewritten when outdated, never moved), a `Login` card left without a reason (archived), the control cards of the `integration:` branches ([workflow §9.8.5](workflow_spec_functional.md#985-the-control-card): missing ones recreated, descriptions rewritten, a card in the wrong list moved to `Done` or back to the `kankan` list), the labels (recreated; a recreated `HOLD` does not restore which cards were held), and the `reconcile` issues (warning).

`--no-fix` changes nothing and asks nothing; `--offline` skips the board. `kankan up` runs the offline checks for the harnesses it needs before starting anything.

## 5. Reconciliation and administration

### 5.1 `kankan reconcile [--fix]`

By default it only reports:
- cards whose list does not match what kankan recorded for them for more than one cycle; cards in phase lists held by no live instance while kankan records them as held; cards whose title carries kankan's state prefix while no live instance holds them ([workflow §4.6](workflow_spec_functional.md#46-card-title-prefix));
- cards in `Blocked` with no record and no `blocked-<shortLink>` worktree (left by another clone); records of deleted, archived or moved-to-another-board cards;
- cards in `Done` without a matching merge (`Kankan-Card` trailer) in the card's own integration branch ([workflow §9.8](workflow_spec_functional.md#98-integration-branches-per-card)), except question cards, cards the user closed and control cards; a card of an `integration:` branch whose merge is not yet in the default integration branch is not reported;
- dead instances, instances unavailable because of surviving processes;
- unsatisfiable dependencies, several `??kankan-<shortLink>` branches for one card, `blocked-…` worktrees of cards no longer in `Blocked`;
- `Answer needed` or `Error` labels older than a threshold, a failed push of an integration branch (default or `integration:`), an integration branch checked out, an `integration:` branch kankan created moved by something other than `integrate` or a reopen merge, an invalid binding, attachment directories of cards kankan no longer records.

With `--fix`, under the project lock and skipping cards a live instance holds, it repairs only the certain cases: deletes the records of integrated cards already in `Done` and of released cards confirmed archived, deleted or on another board (a card restored later is a new card; its branch stays), deletes unused or expired `Resume` labels, removes kankan's labels from cards in `Done`, removes kankan's title prefix from cards no live instance holds, deletes attachment directories of forgotten cards, and returns a stranded card to the top of `Analysis` only when its work cannot be recovered, with a comment explaining why. A dead holder alone leaves a recoverable card in its current phase for resumption with its branch and unfinished edits ([agents §5.5](workflowagents_spec_functional.md#55-processes-and-recovery)). The instances repair the same cases on every cycle.

### 5.2 Administration commands

Under the project lock, recorded in the audit log:
- `kankan release <card> --force`: releases the card from its instance; the card stays where it is;
- `kankan instance recover <instance> [--kill]`: [agents §7.5](workflowagents_spec_functional.md#75-kankan-instance-recover-instance---kill);
- `kankan resolve <shortLink> [--done]`: [workflow §9.4](workflow_spec_functional.md#94-unresolvable-conflicts);
- `kankan purge-remote [--remote <name>]`: deletes from the remote any `refs/agent-*` published by mistake;
- `kankan claims`: the cards kankan records, with their phase, holder, age, card branch and integration branch.

## 6. Board reader

Every kankan process of a project needs board data: the dispatcher at every poll, the instances waiting for the user, the setting cards every 20 seconds, every command. kankan reads the board through one **board reader** shared by every kankan process of the project on the machine, which keeps what it read with the time of the read. Every read states how old its data may be: a recent enough copy is used, otherwise Trello is asked and the answer kept for the others.
- **Polls accept old data:** the dispatcher accepts data as old as `poll_seconds` (default 60) for new cards; instances waiting for the user and their cards' comments `wait_poll_seconds` (default 20); setting cards `settings_poll_seconds` (default 20). A reaction to a user's change takes at most about twice the setting.
- **Commands and decisions read live:** every user or agent command, and every step under the project lock that changes Trello or kankan's records (taking a card, a move), reads Trello after the request; never a copy older than kankan's own last change.
- **One request for many pollers:** processes polling the same data at the same time share one Trello request; a live read never waits for another process's request.
- **Comments:** the new comments of every card are found by one board-wide request, so watching many cards costs the same as one; a card quiet for more than a day costs one request of its own at its next poll. Edited or deleted comments are seen when the card's thread is read, as every `kankan task` does; an edited comment is never a new comment.
- **Errors:** when Trello cannot be reached, a read that needs fresher data gets the error; kankan never acts on data older than it asked for.
- **Cache:** kept in `<git common dir>/kankan/board-cache/`, private to the clone; deleting it is harmless, also while agents run.

## 7. `kankan destroy [--confirm <phrase>]…`

Brings a project back to the state before `kankan init`. It is irreversible, so it is hard to run: the agents must be stopped and the user must type the board's name.

**What is removed and kept.** On the board (only when it is this clone's: its registry block carries this clone's `registry-id`, or has no block after an interrupted run): every card of kankan's lists (`Analysis`, `Implementation`, `Review`, `Integration`, `Done`, `Blocked`, `kankan`), archived ones included, is **deleted**; the lists themselves are **kept**, empty, for the next `init` to adopt by name (a renamed list is reported with its current name); the labels `HOLD`, `question`, `Answer needed`, `Error` and the agent type labels are kept; labels named exactly `Resume YYYY-MM-DD hh:mm` are deleted unless a card outside kankan's lists carries one; the `integration:` labels are kept; the registry block is removed, the rest of the description kept; lists, cards and labels kankan does not know are untouched. In the clone: the instances' and `blocked-…` worktrees, the `refs/agent-*` refs, kankan's project state (configuration, records, audit log, attachments, board cache, stop record, the project's `agents.json` override) except its empty lock files, kankan's own `pre-push` hook (only the exact hook kankan installs, in this repository's own hooks folder), `git config kankan.integrationBranch` and kankan's `info/exclude` block are **removed**. kankan's record of the `integration:` branches it created is removed with the project state. Kept: every Git branch (the default integration branch is reused by the next `init`; the `integration:` branches stay as ordinary branches of the user, [workflow §9.8.7](workflow_spec_functional.md#987-integration-branches-and-destroy)), the `kankan.tune` folder (the user's), the credentials, `~/.config/kankan/agents.json` and `~/.cache/kankan/`.

**Steps.**
1. **Agents stopped:** with an instance, the dispatcher, a project tmux session or the autostart unit active, `destroy` refuses (`needs_action`) and says to run `kankan stop` first.
2. **Inventory:** what will be deleted, removed and kept, with counts per list.
3. **Work at risk:** for each worktree, uncommitted changes, an operation in progress (merge, rebase, cherry-pick), checked-out submodules, commits on a detached HEAD no branch reaches, and, for a worktree whose directory is gone, what its administrative directory still holds; and the snapshot of an interrupted `block`. Each finding is printed with commands to inspect, revert or keep it; the user must type **`discard uncommitted work`** to go on, or Ctrl-C. Ignored files are counted, not asked about.
4. **Confirmation:** the user types **`destroy <board name>`**, the title shown at the top of the board (kankan prints the board URL without its name part and never the name itself); compared exactly after trimming. When the board is not touched (another clone's, unreadable, no configuration), the phrase is **`remove local kankan state`**.
5. Any wrong phrase, an empty answer, Ctrl-C or end of input cancels: "nothing changed", success.
6. **Destruction**, each step printed: the board (each card read again just before deletion; one moved out of kankan's lists is skipped and reported; a card arriving meanwhile stops the run before the registry block is removed), the worktrees, then the refs, the hook and Git entries, the project state last.
7. **Report:** what was removed and kept, and `kankan init <board-url>` as the next step; the default integration branch and the `integration:` branches are kept (local, on `origin`, or both; asked to `origin` without credential helpers or prompts) and the report says how to start from a clean one instead.

Without a terminal, every needed phrase must be given with `--confirm`, quoted as one argument; there is no `--yes`. Arguments `destroy` cannot parse give `usage_error` with a message that never repeats them. Running `destroy` again is always safe; the configuration is removed last, so an interrupted run can be finished; with nothing left it says "nothing to destroy". It refuses, changing nothing, on: a damaged registry block; a board that changed while it was read; a symbolic-link agent ref; refs not stored as files; a symbolic link where kankan's state directory or one of its files should be; a worktree root overlapping kankan's state directory; 1000 or more archived cards; Trello not answering (never falling back to local only); and, under the lock before the first write, any change since the inventory. A Trello failure during destruction stops it before any local removal.

## 8. Errors and recovery

| Situation | Behaviour |
|---|---|
| Another instance takes the card first | Next card. |
| Crash between a record change and the Trello move | Completed by the next cycle; the card is never taken by two instances. |
| A move that keeps failing, or an inconsistent reread | `Error`; no task on that card. |
| Crash after the integration branch advanced | The card is integrated; the next cycle brings it to `Done`. |
| Temporary failure publishing integrated work | The card reaches `Done`. The branch is shown as awaiting publication until kankan successfully retries, even when the board is idle. Divergent histories are preserved and the affected branch is reported ([workflow §9.7](workflow_spec_functional.md#97-integration-branch-and-user-branches)). |
| Agent, launcher or supervisor dies; reboot | [agents §5.5](workflowagents_spec_functional.md#55-processes-and-recovery). |
| Agent alive but stuck | `Error` for inactivity or for an unrecognized screen; `kankan instance recover`. |
| Usage limit | Instance `stalled`, `Resume` label; resumed by `airesumer.sh`. |
| Harness logged out | That harness's instances stalled, the others go on, `Login` card ([agents §8](workflowagents_spec_functional.md#8-logged-out-agents-the-login-card)). |
| Harness prompt, then the agent stops | `Answer needed` with the operation. |
| Instance runs a different kankan | `Error` with the recovery commands ([agents §11](workflowagents_spec_functional.md#11-version-mismatch)). |
| `main_moved` beyond the limit | `Error`. |
| Invalid `integration:` label (bad or reserved name, two labels, changed after the card branch, a branch kankan did not create) | `Error` and a comment; the card is not taken ([workflow §9.8.1](workflow_spec_functional.md#981-the-label)). |
| Control card tick whose merge request would be refused | A comment with the refusal on the control card; the item is unticked. |
| Unresolvable conflict | `block` ([workflow §9.4](workflow_spec_functional.md#94-unresolvable-conflicts)). |
| Third review report | Card to `Integration` with a comment. |
| Third test failure | Card to `Blocked`. |
| Different `registry-id` | Commands `config_error`; instances stop; alert A4. |
| Board version mismatch | `config_error` naming `kankan migrate` ([§3](#3-board-version-and-kankan-migrate)). |
| Workflow list archived or deleted | `config_error`; instances stop; alert A1; `doctor` restores it. |
| `kankan` list archived or deleted | No error: last valid settings stay; `status` warns; `doctor` restores it. |
| Invalid setting card | `Error` on it; the last valid value stays. |
| A combination rejected by its harness | `Error` on the setting card; that harness takes no new card in that phase. |
| Kankan's record of a card is malformed | `needs_reconciliation`, no automatic action. |
| Trello unreachable | Polls fail and retry; nothing is decided on data older than asked for. |
| A question card leaves `Implementation` during a turn | The late `answer` or `handoff` gets `not_owner` and posts nothing. |
| Crash while posting an answer | Completed without duplicates. |
| A question agent committed | `Error`; the commit is discarded when its next card starts. |

## 9. Command reference

### 9.1 User commands

| Command | Description |
|---|---|
| `kankan --version` | Prints `kankan <version>` and exits successfully, from any directory. |
| `kankan init <url> [--credentials <file>] [--takeover] [--reauth]` | Project setup ([§2.1](#21-kankan-init-board-url---credentials-file---takeover---reauth)). |
| `kankan migrate` | Converts the board to the current board version ([§3](#3-board-version-and-kankan-migrate)). |
| `kankan up [<phase>=<type>[:<max>][,…] …] [teamreview=<type>,…]` | Saves the agent configuration and starts what the board needs ([agents §7.1](workflowagents_spec_functional.md#71-kankan-up)). |
| `kankan autostart enable` / `disable` | Start at boot with the saved configuration. |
| `kankan stop [--graceful] [--yes]` | Stops every instance and the dispatcher, disables autostart. |
| `kankan start` | Starts again what the last `stop` stopped. |
| `kankan instance recover <instance> [--kill]` | Recovers a stuck instance. |
| `kankan status` | The dispatcher's state; per phase: its types with their running model version and maximum, its instances (state, card, cache), the waiting cards with their reason (`hold`, `no_description`, `invalid_headings`, `integration_label`, `dependency`, `overlaps <shortLink>`, `type <type> busy`, `max reached`, `not verified`, `harness logged out`); the setting cards with their effective values and errors; the logged-out harnesses; the `integration:` branches with their commits ahead of and behind the default integration branch and a warning for any checked-out integration branch; the board version and any integration branch awaiting publication or requiring operator attention because the remote diverged. |
| `kankan claims` | The cards kankan records, with phase, holder, age, card branch and integration branch. |
| `kankan resolve <shortLink> [--done]` | Manual resolution of a blocked merge. |
| `kankan reconcile [--fix]` | [§5.1](#51-kankan-reconcile---fix). |
| `kankan doctor [--no-fix] [--offline]` | [§4](#4-kankan-doctor---no-fix---offline). |
| `kankan merge-request [<source>] [--into <branch>] [--remote] [--bottom]` | Creates a merge-request card: without `--into`, `Merge branch <source> into <default integration branch>` (source default: the user branch); with `--into <branch>`, `Merge branch <source> into <branch>` labelled `integration:<branch>` (source default: the default integration branch), creating `<branch>` when missing and refusing a branch kankan did not create ([workflow §9.6](workflow_spec_functional.md#96-merge-requests)). |
| `kankan adapter check <instance>\|<file> [--harness <harness>]` | Screen classification. |
| `kankan skill install [--force]`, `kankan skill show <skill>` | [skills §2](workflowskills_spec_functional.md#2-skills). |
| `kankan release <card> --force`, `kankan purge-remote [--remote <name>]` | [§5.2](#52-administration-commands). |
| `kankan destroy [--confirm <phrase>]…` | [§7](#7-kankan-destroy---confirm-phrase). |

Removed: `kankan agent`, `kankan seat start|stop|remove|recover`, the `qa=` and `<type>=<n>` arguments of `up` and `autostart enable`.

### 9.2 Agent commands

[skills §5](workflowskills_spec_functional.md#5-agent-commands).

### 9.3 Version

The installed version is the single line of `kankan/VERSION`; each commit changing the installed program carries a new version. The board version ([§3](#3-board-version-and-kankan-migrate)) is independent of it.

## 10. Acceptance tests

1. `init` on a new board creates the seven lists in order, the four labels, the `Instructions` and `Alerts` cards, `board-version: 2` in the registry block and the `kankan.tune` structure; a second `init` changes nothing; `init` with an existing `.properties` file keeps its content.
2. A second clone's `init` on the same board is refused; with `--takeover` it lists a card held in a phase list by the other clone and asks; declining leaves the board unchanged; after a takeover, the old clone's instances stop at their next cycle and `reconcile --fix` returns the stranded card to the top of `Analysis`.
3. On a v1 board, `status` reports the mismatch and `up` refuses. Migration refuses while an old agent runs. After stop and upgrade, exercise every row of the migration table, including an `In Progress` card held by a stopped seat with staged and unstaged edits and three old `Review` cards with different evidence of progress. Each resumes in the stated phase with its work intact. An unassigned edit in a seat worktree pauses cleanup and is reported to the operator. Interrupt and repeat migration: no card moves twice, no answer is duplicated, and the board receives version 2 last.
4. A board of version 3 makes kankan say "upgrade kankan".
5. `doctor` recreates an archived workflow list, a deleted setting card with the value in force, a missing `Instructions` or `Alerts` card, a missing `kankan.tune` readme; `--no-fix` writes nothing and asks nothing; a `Login` card without a logged-out harness or warning is archived.
6. `reconcile` reports a card in `Done` without a merge; question cards and cards the user closed are not reported; `--fix` deletes the record of an archived released card.
7. Board reader: the dispatcher and three waiting instances read the board about once per `wait_poll_seconds`, not once each; a user's move is seen by a command at once; after kankan moves a card, no poll returns the former list; with the cache deleted, the agents keep working.
8. `destroy` refuses with an instance running; a wrong phrase changes nothing; with the right phrases, kankan's lists are emptied and kept, `Resume` labels deleted, the registry block removed, the worktrees, refs and state removed, the branches, `kankan.tune` and credentials kept; an interrupted run is finished by the next one; a board bound to another clone is left alone with `remove local kankan state`.
9. `kankan --version` works outside any project and on a version-1 board.
10. With `integration:` branches: `status` and `doctor` show each one's commits ahead of and behind the default integration branch and warn when one is checked out; `doctor` recreates an archived control card of a branch with unmerged work; `reconcile` reports a card of `26-cmsfix` in `Done` without a merge in `26-cmsfix`; `takeover` lists an `integration:` branch with cards in the workflow that is missing from `origin`; `destroy` keeps the branch and its label and removes kankan's record, after which a new `init` gives `Error` to a card labelled with it.

**Ownership, concurrency and processes**

11. 20 parallel attempts to take the same card: exactly one succeeds; two instances on different cards proceed in parallel; two instances deciding from the same stale board read: only one gets the card.
12. Repeating a record change after an ambiguous failure recognizes kankan's own change; a conditional change does not modify a record replaced meanwhile; an `integrate` started before `instance recover` or `release --force` does not advance the integration branch.
13. 10 parallel `kankan up` with the same configuration start no duplicate instance or worktree.
14. `kill -9` of a launcher: the agent dies, the supervisor starts a new launcher that resumes the card; `kill -9` of supervisor and launcher: the dispatcher starts the instance again and the card is resumed; a surviving child process of the agent is ended before the worktree is reused; an alive but stuck instance is never recovered automatically; a command of a replaced session gets `not_owner`; a simulated reboot recovers everything.
15. Two projects on the same server with instances of the same names do not interfere (distinct tmux sessions and state).
16. A crash at every boundary of taking a card, `done`, `yield`, `block` and `integrate` leads to a consistent state and no card held twice.
17. A Trello timeout on a move: no task given on the card, the move completed later, no duplicate comment.
18. The hook blocks pushes of `refs/agent-*` and permits only kankan to publish integrated work to the integration branch. With publication enabled, disconnect `origin` during the last integration on an otherwise idle board. The card reaches `Done` and the branch shows as awaiting publication. Reconnect `origin`: publication retries and clears the pending status without another card. Repeat with a divergent remote: both histories survive and `status` names the branch requiring attention.
19. `airesumer.sh` finds the `ai-…` sessions and their agents and ignores `kankan-resolve-…` sessions.
20. A user attached and typing postpones kankan's writes; a signal carrying an old task ID is ignored; `kankan adapter check` recognizes the states from saved screens and an override in `agents.json` changes the classification.

**Destroy, further cases**

21. A dirty worktree, a rebase in progress, an unreachable commit on a detached HEAD and an interrupted block snapshot each print their commands and need `discard uncommitted work`; ignored files alone are counted and ask nothing; a worktree whose directory was deleted but whose index holds a staged file needs the phrase too.
22. A worktree root inside kankan's state directory with a user's directory under it: `destroy` refuses before any question; a symbolic link in kankan's state directory: refused, nothing followed.
23. A card added, a configuration written or a ref added while the questions are open stops the run with nothing changed; a card moved out of kankan's lists during the deletion survives; a kankan hook in a global `core.hooksPath` survives; a `Resume hiring` label survives.
24. Without a terminal, `destroy` refuses unless every needed phrase is given with `--confirm`; an unquoted phrase gives a `usage_error` whose message does not repeat the arguments.

## 11. Out of scope

- Converting a board back to an older board version.
- Sharing the board cache between machines or clones; Trello webhooks; serving old data when Trello is unreachable.
- Keeping cards of the seat lists when `migrate` runs with agents of the old layout still working.
