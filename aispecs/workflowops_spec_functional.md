# Phase workflow — functional specification: operations

**Set.** Part of the phase workflow specification; the board, the phases and the cards are in [`workflow_spec_functional.md`](workflow_spec_functional.md), which lists the other files. This file describes setting a project up, the board version and its migration, the checks and repairs, the destruction of a project, how kankan reads the board, what happens on errors, and the command reference.

## 1. Scope

A project is bound once to a board with `kankan init`, kept healthy with `kankan doctor` and `kankan reconcile`, migrated to a new board layout with `kankan migrate`, and taken apart with `kankan destroy`. The agents themselves are run with the commands of [agents §7](workflowagents_spec_functional.md#7-running-the-agents).

## 2. Setup

### 2.1 `kankan init`

[suite warden F§7.1](suitewarden_spec_functional.md#71-the-two-settings) adds the questions on the use of the suite warden and on the turn folder.

Run once in the project clone, given the board's URL. The user can also give a credentials file ([§2.2](#22-credentials)), ask to take the board over from another clone ([§2.3](#23-board-binding)), or ask only to renew the credentials. It:
1. checks or acquires the credentials ([§2.2](#22-credentials));
2. writes the `kankan-registry` block into the board description, with `board-version: 2`, waits a few seconds and reads it back ([§2.3](#23-board-binding));
3. asks whether to use the optional normalization step ([workflow §5.1](workflow_spec_functional.md#51-normalization)), `Use the Normalization list? [Y/n]` (defaults to yes or the choice saved during an earlier setup on the same board, including without a terminal); then asks for the prefix of kankan's lists ([workflow §4.1](workflow_spec_functional.md#41-lists)), `Prefix of kankan's lists (- for none) [kk:]: `, offering the prefix in force (`kk:` by default, `-` when there is none) or the choice saved during an interrupted first setup on the same board; the user may type the prefix with or without a trailing space, and kankan always puts exactly one space between the prefix and the list's name; `-` means no prefix; without a terminal it uses the offered default; then finds or creates the lists `Normalization` (only when used), `Analysis`, `Blocked`, `kankan`, `Implementation`, `Review`, `Integration` and `Done`, in that order from left to right (the default order, [workflow §4.1](workflow_spec_functional.md#41-lists)), creating them with the prefix (`kk: Analysis`); an adopted list is not moved and keeps its name; lists with those names, with the new prefix, the previous one or none, are offered for adoption (an adopted list keeps its cards, which enter that phase; an adopted `kankan` list keeps its cards, those that are not settings or reserved cards getting `Error`);
4. creates the labels `HOLD`, `question`, `Answer needed` and `Error`, or finds them by name;
5. records kankan's own Trello account (the token's owner) and warns when it is an admin of the board, the sign of a person's token: kankan needs its own account, invited to the board;
6. asks for the project's test command (may be left empty) and the patterns of its documentation files (by default `*.md`, `*.txt`, `*.doc`, `*.docx`, `*.pdf`, `docs/**`, `aispecs/**`, `aiplans/**`, `aiknowledge/**`), offering the values in force as defaults, and saves them in `kankan.tune/config.properties` ([§2.5](#25-workflow-customization)); without a terminal it keeps the file's values;
7. asks for the default integration branch (default `kankan-agents`) and records the user branch (`main` if it exists, otherwise the checked-out branch); an integration branch that does not exist locally is adopted from `origin/<name>` when present, otherwise created from the user branch, never reset or force-pushed; changing the default integration branch is refused while an instance runs, a card is held or kankan records an `integration:` branch ([workflow §9.8](workflow_spec_functional.md#98-integration-branches-per-card)); `init` never takes ownership of an existing branch as an `integration:` branch;
8. writes the project configuration;
9. installs the `pre-push` hook that refuses pushing kankan's internal refs and pushing to the default integration branch or to an `integration:` branch kankan created, except when kankan publishes an integration; a foreign hook is reported, never overwritten;
10. adds kankan's exclusions to the repository's `info/exclude`, and warns when the default integration branch or an `integration:` branch is checked out in a worktree;
11. creates the rest of the `kankan.tune` folder structure with its readme files and both properties files when missing ([§2.5](#25-workflow-customization)) ([skills §7](workflowskills_spec_functional.md#7-kankantune-overriding-and-extending-skills));
12. prints the title `Workflow customization` and asks, for each `Workflow` item with a fixed name ([workflow §4.3](workflow_spec_functional.md#43-card-checklists)), whether new cards get it ticked, for example `skip review phase [y/N]`, explaining at `skip full test suite and kankan verify` that `kankan release` runs the full suite before the work reaches the user branch ([release F§2](release_spec_functional.md)), and saves the answers as the workflow defaults in `kankan.tune/config.properties` ([§2.5](#25-workflow-customization)); the default answer is the value already in the file, so an item saved as yes is asked as `[Y/n]`, and no when the file does not set it; without a terminal it keeps the file's values and asks nothing; the `do not use … for …` items ([excluded-agents F§2](excluded-agents_spec_functional.md#2-the-items-kankan-offers)) are not asked, since their names depend on the project harness inventory and they default to unticked;
13. prints `Populating board...` and creates in the `kankan` list the `Instructions`, `Alerts` and `Global Commands` cards, the last one immediately below `Alerts` ([global-pause F§2](global-pause_spec_functional.md#2-the-global-commands-card)). The phase setting cards are created by the first `kankan up`, which names the agent types ([agents §4.4](workflowagents_spec_functional.md#44-seeds-and-kankan-up)).

`init` is idempotent. Run again, it can change the use of normalization: turned on, it creates the `Normalization` list before `Analysis` (adopting a list with that name); turned off, it archives the `Normalization` list when it is empty, and refuses while it holds cards, naming them, so that the user moves them first. While normalization is off, a list named `Normalization` is an ordinary list of the user, ignored by kankan. Run again, it asks for the list prefix again, offering the one in force: given a different prefix, it renames each of kankan's lists whose name starts with the old prefix and a space, keeping the rest of the name (`kk: Revisione` becomes `ai: Revisione`; with no old prefix, every one of kankan's lists gets the new prefix in front), and leaves the lists of the user and kankan's lists the user renamed otherwise as they are; if a rename fails, running `init` again with the same answer finishes the others. Nothing else renames kankan's lists: `kankan doctor` creates a missing list with the prefix in force and leaves the names of the others alone, and editing the prefix in `kankan.tune` renames nothing. Run again, it asks the workflow customization questions again with the saved answers as defaults. Asked only to renew the credentials, it repeats only their acquisition. On a board of an older board version, `init` names `kankan migrate` ([§3](#3-board-version-and-kankan-migrate)). A clone configured for version 1 can run `kankan init --reauth` to renew credentials before or during migration.

### 2.2 Credentials

Lookup order: the environment variables `KANKAN_TRELLO_KEY` and `KANKAN_TRELLO_TOKEN`; the `.properties` file given to `init` (keys `kankan.trello.key` and `kankan.trello.token`, names configurable; the path is saved); `~/.config/kankan/credentials` (permissions 600). When they are missing or invalid, `init` asks for the API key, which the user gets from Trello's Power-Up admin page signed in as kankan's own Trello account, and the token, with an authorization URL for the entered key (scope `read,write`, expiration `never`); it checks the token and saves them. For a version-1 clone or a migration still waiting to update the board version, `init --reauth` saves the renewed credentials in the user's credentials file and uses that file for the clone. If credentials are set in the environment, renew or unset them there first. Trello's rate limit applies per token: projects sharing a token share it.

### 2.3 Board binding

Two clones bound to the same board would let two agents take the same card. `init` generates a random `registry-id`, writes it into the board description and the project configuration, waits and reads back, stopping on a different value. `init` on a board bound to another clone refuses unless asked to take it over, which is to be done only after stopping the other clone's agents. Before binding, a takeover checks what the other clone would leave stranded (cards held in phase lists whose work is in the other clone, cards in `Blocked` whose merge worktree is there, the default integration branch or an `integration:` branch with cards in the workflow missing from `origin`), lists it with what to do, and asks `Take over anyway? [y/N]`; declining, or running without a terminal, stops without changing the board and asks the user to act. Every board read of kankan includes the description: when the `registry-id` does not match, commands refuse and instances stop after their current task (alert A4).

### 2.4 Project configuration

The project configuration (in `<git common dir>/kankan/`, private to the clone, never on the board) holds what kankan records about the clone and its board, written only by kankan's commands: the board and list IDs, the `registry-id`, the default integration and user branches, the `integration:` branches kankan created (with the commit each was created from) and each card's integration branch, `normalization` (whether the `Normalization` list is used, default on; changed by running `init` again, [§2.1](#21-kankan-init)) and the agent configuration saved by `kankan up`. The user does not edit it by hand: these values change only through `init` and `up`, and every key the user may set by hand lives in `kankan.tune/config.properties` ([§2.5](#25-workflow-customization)).

### 2.5 Workflow customization

[usage-reserve F§3](usage-reserve_spec_functional.md#3-the-settings) adds the settings `usage_limits`, `usage_reserve_short_minutes` and `usage_reserve_week_minutes`.

[suite warden F§7.1](suitewarden_spec_functional.md#71-the-two-settings) adds the settings of the suite warden.

Two files of the `kankan.tune` folder ([skills §7](workflowskills_spec_functional.md#7-kankantune-overriding-and-extending-skills)) customize kankan, with the same keys:

- **`kankan.tune/config.properties`**, the repository's customization, committed by the user with the rest of the folder;
- **`kankan.tune/config.local.properties`**, the customization of this clone only, which Git ignores; what it sets wins over the committed file. It suits what depends on the machine or the person.

They hold the **workflow defaults**, which `kankan init` asks for ([§2.1](#21-kankan-init)): for each `Workflow` item with a fixed name ([workflow §4.3](workflow_spec_functional.md#43-card-checklists)), whether new cards get it ticked; and the other **settings** the user may change, such as the test command or the prefix of kankan's lists (`kk:` by default). Among the settings is `release_prepare_command`, the command that prepares the folder where `kankan release` runs the tests ([release F§3.2](release_spec_functional.md)). Like an `sshd_config`, both files list every key, commented out, with its description and its default, so the user sets a key by writing its value under it. The user manual's configuration reference lists the keys.

The user may edit either file at any time, also while agents run: kankan picks up the change without being stopped and without the file being committed. A changed workflow default applies to the cards normalized afterwards. `overlap_ignore` lists the paths and globs to skip during overlap checks. `overlap_small_bytes` gives the size limit for skipping existing paths on the integration branch, 100 bytes by default. A value of 0 disables the size rule. [Overlap-wait F§3](overlap-wait_spec_functional.md#3-files-left-out-of-the-overlap-check)

`phase_check_command` is the project's own command that runs at the end of every phase of a card ([phase check F§2.1](branch-check_spec_functional.md#21-the-setting)).

## 3. Board version and `kankan migrate`

**Board version.** The board layout has a version, recorded as `board-version: <n>` in the `kankan-registry` block. It is not kankan's version: a new board version is defined only when kankan changes the board layout drastically (new or removed lists, a different meaning of the lists); cosmetic changes keep the board version. The board version of the phase workflow is **2**; a board without the line is version 1 (the seat-based layout: `Backlog`, `Q&A`, per-seat lists).

**Refusal.** A kankan whose board version differs from the board's refuses every command except `migrate`, `doctor`, `destroy`, `status`, `stop`, the offline or machine commands `kankan skill install`, `kankan skill show` and `kankan adapter check` on a saved file, `kankan --version` and credential renewal with `init --reauth` before or during migration from version 1: "board version 1, this kankan needs 2: run `kankan migrate`" (a board newer than kankan: "the board was set up by a newer kankan (board version 3): upgrade kankan"). Launchers and the dispatcher stop with alert A1. `kankan doctor` reports the mismatch with the same step.

**`kankan migrate`** converts a version-1 board to version 2. It uses the clone’s saved credentials or the environment. If the credentials expired, renew them with `kankan init --reauth` ([§2.2](#22-credentials)).

1. refuses while an agent of the old layout runs or a card is held (a graceful `kankan stop` first), while the board is bound to another clone, or while an old answer, handoff or block operation is pending. Finish a pending operation with version-1 kankan before migrating;
2. asks, as `init` does, whether to use the `Normalization` list, then creates the lists `Normalization` (only when used), `Analysis`, `Implementation`, `Review`, `Integration` (adopting lists with those names), keeping `Done`, `Blocked` and `kankan`, names all eight with the list prefix (the one the old configuration set, `kk:` by default, which is also saved as the prefix of version 2), and puts these eight lists once in the default order ([workflow §4.1](workflow_spec_functional.md#41-lists)), where the old lists were; lists of the user keep their places;
3. renames the label `Question` to `Answer needed` and creates `question`;
4. moves the `Backlog` cards, in order, to the top of `Analysis`; the `Q&A` cards to `Analysis` with the `question` label (kankan then routes them to `Implementation` with `Question done`); the cards waiting for review in the old `Implemented` lists to `Review`, where they are reviewed against their description (they have no specification files); cards left in old `In Progress` or `Review` lists (impossible after a clean stop) to the top of `Analysis` with a comment;
5. replaces the old model and effort cards (`Implementation Agents`, `Review Agents`, `Q&A Agents`) with the phase setting cards, keeping each harness's tick where the model version and effort are still offered, as the corresponding [compact agent type](workflowagents_spec_functional.md#3-agent-types): a ticked model alias without a version (such as Claude Code's `sonnet`) becomes the version the alias names at migration time, so the agents go on running the same model (the old `Q&A Agents` tick seeds nothing: question cards are served by the implementation phase). If an old settings title is duplicated, keep a single open card before continuing. The next `kankan up` completes the new cards;
6. archives the emptied old lists (`Backlog`, `Q&A`, every seat list) and removes the old seat records and worktrees; `Blocked` cards keep their records and any blocked merge worktree follows the chosen worktree root; `kankan.tune` is created when missing, the `pre-push` hook and the `Instructions` card are updated, and the settings the user set in the clone's old configuration that still exist are written to `kankan.tune/config.properties` ([§2.5](#25-workflow-customization)), unless the file already sets them, and removed from the project configuration;
7. writes `board-version: 2`, last.

`migrate` prints each step as it completes; it is repeatable after an interruption, doing only what is left, and a board already at version 2 gives "nothing to migrate". Every later change of board version comes with its own `migrate` steps.

## 4. `kankan doctor`

[suite warden F§7.3](suitewarden_spec_functional.md#73-what-participants-see-and-the-checks) adds the report on the suite warden and the check of its turn folder, and [suite warden F§4](suitewarden_spec_functional.md#4-the-estimate) the commands `kankan suite status` and `kankan suite cancel`. [release-install F§6](release-install_spec_functional.md#6-other-changes) sets the advice when `kankan` is not on the login `PATH`, and [F§5](release-install_spec_functional.md#5-new-version-notice) the notice of a new version.

Checks the machine and, inside a clone, the project; fixes what is safe and prints the manual steps for the rest. `doctor` prints each finding as soon as it has it, a long one continuing on the next rows, of at most 120 characters ([doctor-width F§2](doctor-width_spec_functional.md#2-what-the-user-sees)), then the manual steps and the suggestions. It succeeds when no manual step remains and otherwise ends asking for action; warnings do not fail.
- **Machine:** Git ≥ 2.38, tmux ≥ 3.2, each harness on the `PATH` and its command in full-access mode, `kankan` on the login `PATH`, each harness's login (a failure is a warning), the skill links (installed or refreshed), `KillUserProcesses` (warning), lingering when an autostart unit exists, and older cache folders or files under `~/.cache/kankan/` (offering to delete them; newer cache versions are never touched; when asked only to report or without a terminal, it only reports them).
- **Project:** binding, board version ([§3](#3-board-version-and-kankan-migrate)), whether the running dispatcher and instances use the same kankan as `doctor` (a manual step when not, [doctor version F](doctor-version_spec_functional.md)), adapters, the workflow defaults and settings in both properties files (invalid values and unknown keys, [§2.5](#25-workflow-customization)), the `pre-push` hook, `info/exclude`, the default integration branch (exists, not checked out) and its divergence from the user branch, each `integration:` branch kankan created (not checked out; ahead of and behind the default integration branch; deleted by the user, reported as information, since the next labelled card creates it again), the autostart unit (a generated unit missing `kankan` or a harness on its `PATH` is rewritten keeping its state; an edited one is reported), the `kankan.tune` structure ([skills §7](workflowskills_spec_functional.md#7-kankantune-overriding-and-extending-skills)).
- **Online:** credentials (renewed with `kankan init`), kankan's account (manual step when it is an admin of the board), the binding, the workflow lists (unarchived or recreated; `Normalization` only while normalization is used), the `kankan` list and its cards: the phase setting cards (missing ones recreated with the values in force; checklists synchronized with the saved configuration and the adapters' lists, withdrawn ticks replaced as in [agents §4.6](workflowagents_spec_functional.md#46-withdrawn-combinations); combinations checked; the effective type per harness and phase printed), the `Instructions`, `Alerts` and `Global Commands` cards (created when missing, description rewritten when outdated, never moved; [global-pause F§2](global-pause_spec_functional.md#2-the-global-commands-card)), a `Login` card left without a reason (archived), the control cards of the `integration:` branches ([workflow §9.8.5](workflow_spec_functional.md#985-the-control-card): missing ones recreated, descriptions rewritten, a card in the wrong list moved to `Done` or back to the `kankan` list), the labels (recreated; a recreated `HOLD` does not restore which cards were held), the `reconcile` issues (warning), and the obsolete labels, those kankan created on demand that no unarchived card of an unarchived list carries (deleted, or only named when `doctor` only reports; [obsolete labels F](obsolete-labels_spec_functional.md)).

Asked only to report, `doctor` changes nothing and asks nothing; it can also be asked to skip the board. `kankan up` runs the offline checks for the harnesses it needs before starting anything.

## 5. Reconciliation and administration

### 5.1 `kankan reconcile`

By default it only reports:
- cards whose list does not match what kankan recorded for them for more than one cycle; cards in phase lists held by no live instance while kankan records them as held; cards whose title carries kankan's state prefix while no live instance holds them ([workflow §4.6](workflow_spec_functional.md#46-card-title-prefix); the `🚦 ` waiting prefix is never reported as stale or stranded in the phase lists and is ignored in `Normalization`, while a leftover `🚦 ` in `Blocked` or `Done` with no live holder is reported and removed when repairing, [waiting-prefix F§4](waiting-prefix_spec_functional.md#4-stale-prefixes-and-kankan-reconcile));
- cards in `Blocked` with no record, no `blocked-<shortLink>` worktree and a kankan block comment (left by another clone; a card the user dragged into `Blocked` by hand is not disturbed); records of deleted, archived or moved-to-another-board cards;
- cards in `Done` without a matching merge (`Kankan-Card` trailer) in the card's own integration branch ([workflow §9.8](workflow_spec_functional.md#98-integration-branches-per-card)), except question cards, cards the user closed and control cards; a card of an `integration:` branch whose merge is not yet in the default integration branch is not reported;
- dead instances, instances unavailable because of surviving processes;
- unsatisfiable dependencies, several `??kankan-<shortLink>` branches for one card, `blocked-…` worktrees of cards no longer in `Blocked`;
- `Answer needed` or `Error` labels older than a threshold, a failed push of an integration branch (default or `integration:`), an integration branch checked out, an `integration:` branch kankan created moved by something other than kankan's merges of cards or a reopen merge, an invalid binding, attachment directories of cards kankan no longer records.

Asked to repair, and skipping cards a running instance holds, it repairs only the certain cases: deletes the records of integrated cards already in `Done` and of released cards confirmed archived, deleted or on another board (a card restored later is a new card; its branch stays), deletes unused or expired `Resume` labels, removes kankan's labels from cards in `Done`, removes kankan's title prefix from cards no live instance holds, deletes attachment directories of forgotten cards, and moves stranded cards (cards held by an instance of another clone or of no instance, and `Blocked` cards whose worktree is in another clone) to the top of `Analysis` with a comment saying their work was in another clone or lost. The dispatcher's automatic per-cycle repairs cover convergence, stale prefixes, `Done` labels, orphan attachments and `Resume` labels; moving takeover-stranded cards to `Analysis` is performed by `kankan reconcile` in repair mode.

### 5.2 Administration commands

Recorded in the audit log:
- `kankan reset <card>`: frees the card from its instance; the card stays where it is ([release F§6](release_spec_functional.md));
- `kankan instance recover`: [agents §7.5](workflowagents_spec_functional.md#75-kankan-instance-recover);
- `kankan resolve`: [workflow §9.4](workflow_spec_functional.md#94-unresolvable-conflicts);
- `kankan purge-remote`: deletes from a remote the user can name kankan's internal refs published by mistake;
- `kankan claims`: the cards kankan records, with their phase, holder, age, card branch and integration branch.

## 6. Board reader

kankan keeps track of new cards, replies and changes to the setting cards.
- **Reaction times:** kankan reacts within about twice the configured interval, set separately for new cards (60 seconds by default), for replies to waiting instances (20 seconds by default) and for setting-card changes (20 seconds by default) ([§2.5](#25-workflow-customization)).
- **Commands and decisions see the board as it is:** every command, and every decision that changes Trello or kankan's records (taking a card, a move), sees the user's latest changes, and never data older than kankan's own last change.
- **Edited and deleted comments.** The next agent to take a card sees its current comment thread. Editing a comment does not deliver it to a waiting agent as a new reply.
- **Errors:** when Trello cannot be reached, kankan retries and never acts on data older than it needs.

## 7. `kankan destroy`

Brings a project back to the state before `kankan init`. It is irreversible, so it is hard to run: the agents must be stopped and the user must type the board's name.

**What is removed and kept.** On the board (only when it is this clone's: its registry block carries this clone's `registry-id`, or has no block after an interrupted run): every card of kankan's lists (`Normalization` when used, `Analysis`, `Blocked`, `kankan`, `Implementation`, `Review`, `Integration`, `Done`), archived ones included, is **deleted**; the lists themselves are **kept**, empty, for the next `init` to adopt by name (a list the next `init` would not adopt, because its name is neither the list's name with the prefix in force nor without a prefix, is reported with its current name and the name to give it back); all agent type labels (`analysis:`, `impl:`, `review:`, `integ:` and the Claude or Codex implementer labels without prefix set by an earlier version) are **deleted**, also when a card outside kankan's lists carries them ([phase labels F§5](phase-labels_spec_functional.md#5-deletion-by-kankan-destroy)); the labels `HOLD`, `question`, `Answer needed`, `Error` and `Review overflow` are kept; labels named exactly `Resume YYYY-MM-DD hh:mm` are deleted unless a card outside kankan's lists carries one; the `integration:` labels are kept; the registry block is removed, the rest of the description kept; lists, cards and labels kankan does not know are untouched. In the clone: the instances', `teamreview-…` and `blocked-…` worktrees and the release folder ([release F§3.2](release_spec_functional.md); removed without asking about files changed in it), kankan's internal refs, kankan's project state (configuration, records, audit log, attachments, copy of the board), kankan's own `pre-push` hook (only the exact hook kankan installs, in this repository's own hooks folder), kankan's Git configuration entry and kankan's `info/exclude` block are **removed**. kankan's record of the `integration:` branches it created is removed with the project state. Kept: every Git branch (the default integration branch is reused by the next `init`; the `integration:` branches stay as ordinary branches of the user, [workflow §9.8.7](workflow_spec_functional.md#987-integration-branches-and-destroy)), the `kankan.tune` folder (the user's, with both properties files), the credentials, `~/.config/kankan/agents.json` and `~/.cache/kankan/`.

**Steps.**
1. **Agents stopped:** with an instance, the dispatcher, a project tmux session or the autostart unit active, `destroy` refuses and says to run `kankan stop` first.
2. **Inventory:** what will be deleted, removed and kept, with counts per list.
3. **Work at risk:** for each worktree, uncommitted changes, an operation in progress (merge, rebase, cherry-pick), checked-out submodules, commits on a detached HEAD no branch reaches, and, for a worktree whose directory is gone, what its administrative directory still holds; and the snapshot of an interrupted block. Each finding is printed with commands to inspect, revert or keep it; the user must type **`discard uncommitted work`** to go on, or Ctrl-C. Ignored files are counted, not asked about.
4. **Confirmation:** the user types **`destroy <board name>`**, the title shown at the top of the board (kankan prints the board URL without its name part and never the name itself); compared exactly after trimming. When the board is not touched (another clone's, unreadable, no configuration), the phrase is **`remove local kankan state`**.
5. Any wrong phrase, an empty answer, Ctrl-C or end of input cancels: "nothing changed", success.
6. **Destruction**, each step printed: the board (each card read again just before deletion; one moved out of kankan's lists is skipped and reported; a card arriving meanwhile stops the run before the registry block is removed), the worktrees, then the refs, the hook and Git entries, the project state last.
7. **Report:** what was removed and kept, and `kankan init <board-url>` as the next step; the default integration branch and the `integration:` branches are kept (local, on `origin`, or both; asked to `origin` without credential helpers or prompts) and the report says how to start from a clean one instead.

Without a terminal, every needed phrase must be given on the command line, each quoted as one argument; nothing skips them. Arguments `destroy` cannot parse are refused with a message that never repeats them. Running `destroy` again is always safe; the configuration is removed last, so an interrupted run can be finished; with nothing left it says "nothing to destroy". It refuses, changing nothing, on: a damaged registry block; a board that changed while it was read; kankan's internal refs in an unexpected form; a symbolic link where kankan's state directory or one of its files should be; a worktree root overlapping kankan's state directory; 1000 or more archived cards; Trello not answering (never falling back to local only); and, under the lock before the first write, any change since the inventory. A Trello failure during destruction stops it before any local removal.

## 8. Errors and recovery

See the [Claude model-check amendment](claude-model-checks_spec_functional.md) and the [Codex model-check amendment](codex-model-checks_spec_functional.md) for how model checks handle usage limits, confirmed logouts and explicit rejections.

| Situation | Behaviour |
|---|---|
| Another instance takes the card first | Next card. |
| Board at Trello's limit of lists when kankan creates one | The command stops with `needs_action` and `Too many lists in board …`. Free room on the board and run the command again. [Too-many-lists F§2–3](too-many-lists_spec_functional.md#2-the-error) |
| Crash between a record change and the Trello move | Completed by the next cycle; the card is never taken by two instances. |
| A move that keeps failing, or an inconsistent reread | `Error`; no task on that card. |
| Crash after the integration branch advanced | The card is integrated; the next cycle brings it to `Done`. |
| Agent, launcher or supervisor dies; reboot | [agents §5.5](workflowagents_spec_functional.md#55-processes-and-recovery). |
| Agent alive but stuck | `Error` for inactivity or for an unrecognized screen; `kankan instance recover`. |
| Usage limit | Instance `stalled`, `Resume` label; kankan resumes a Codex, Devin or Antigravity agent after the reset ([auto-resume F§2](auto-resume_spec_functional.md#2-after-a-usage-limit)), Claude Code resumes by itself. |
| Temporary error of the model service | Codex: kankan types `resume` after 10 minutes, at most 6 times in a row, then `Error` ([auto-resume F§4](auto-resume_spec_functional.md#4-after-a-temporary-error-of-the-model-service)). Other harnesses: as any stopped agent ([agent-stops F§3–4](agent-stops_spec_functional.md#3-the-reminder)). |
| Harness logged out | That harness's instances stalled, the others go on, `Login` card ([agents §8](workflowagents_spec_functional.md#8-logged-out-agents-the-login-card)). |
| Harness prompt, then the agent stops | `Answer needed` with the operation. |
| Instance runs a different kankan | `Error` with the recovery commands ([agents §11](workflowagents_spec_functional.md#11-version-mismatch)). |
| The integration branch keeps moving during the merge, beyond the limit | `Error`. |
| Invalid `integration:` label (bad or reserved name, two labels, changed after the card branch, a branch kankan did not create) | `Error` and a comment; the card is not taken ([workflow §9.8.1](workflow_spec_functional.md#981-the-label)). |
| Control card tick whose merge request would be refused | A comment with the refusal on the control card; the item is unticked. |
| Unresolvable conflict | The card is blocked ([workflow §9.4](workflow_spec_functional.md#94-unresolvable-conflicts)). |
| Third review report | Card to `Integration` with a comment. |
| Third test failure | Card to `Blocked`. |
| Different `registry-id` | Commands refuse; instances stop; alert A4. |
| Board version mismatch | Commands refuse, naming `kankan migrate` ([§3](#3-board-version-and-kankan-migrate)). |
| Workflow list archived or deleted | Commands refuse; instances stop; alert A1; `doctor` restores it. |
| `kankan` list archived or deleted | No error: last valid settings stay; `status` warns; `doctor` restores it. |
| Invalid setting card | `Error` on it; the last valid value stays. |
| A combination rejected by its harness | `Error` on the setting card; that harness takes no new card in that phase. |
| Kankan's record of a card is malformed | Reported; no automatic action. |
| Trello unreachable | Polls fail and retry; nothing is decided on data older than asked for. |
| A question card leaves `Implementation` during a turn | The agent's late answer or handoff posts nothing. |
| Crash while posting an answer | Completed without duplicates. |
| A question agent committed | `Error`; the commit is discarded when its next card starts. |

## 9. Command reference

### 9.1 User commands

While a usage reserve is on, `kankan status` also shows `Usage reserve:`, and a card can wait with the reason `<harness> usage reserved above N% until …` ([usage-reserve F§6](usage-reserve_spec_functional.md#6-when-no-agent-can-take-the-card), [usage-reserve F§7](usage-reserve_spec_functional.md#7-kankan-status)).

Each command is named here without its parameters; its options are described in the section it links to.

| Command | Description |
|---|---|
| `kankan --version` | Prints `kankan <version>` and exits successfully, from any directory. |
| `kankan init` | Project setup, given the board's URL ([§2.1](#21-kankan-init)). |
| `kankan update` | Installs the latest release of kankan, or a given one, for the whole machine, stopping and starting the running projects ([release-install F§4](release-install_spec_functional.md#4-kankan-update)). |
| `kankan migrate` | Converts the board to the current board version ([§3](#3-board-version-and-kankan-migrate)). |
| `kankan up` | Saves the agent configuration (the agent types of each phase with their maximum, the teammates) and starts what the board needs ([agents §7.1](workflowagents_spec_functional.md#71-kankan-up)). |
| `kankan autostart` | Enables or disables the start at boot with the saved configuration ([agents §7.2](workflowagents_spec_functional.md#72-kankan-autostart)). |
| `kankan stop` | Stops every instance and the dispatcher, at once or gracefully, and disables autostart ([agents §7.3](workflowagents_spec_functional.md#73-kankan-stop)). |
| `kankan start` | Starts again what the last `stop` stopped. |
| `kankan instance recover` | Recovers a stuck instance ([agents §7.5](workflowagents_spec_functional.md#75-kankan-instance-recover)). |
| `kankan status` | The dispatcher's state; per phase: its types with their running model version and maximum, its instances (state, card, cache), the waiting cards with their reason (`hold`, `no_description`, `invalid_headings`, `integration_label`, `dependency`, `overlaps <shortLink>`, `awaiting approval`, `merge not completed`, `branches`, `branch_missing`, `branch_elsewhere` (the card branch cannot be checked out: several branches, a missing branch, or its branch with uncommitted work in another worktree), `type <type> busy`, `workflow agent unavailable` (no instance allowed by the card's [agent items](excluded-agents_spec_functional.md#4-when-the-items-leave-no-agent) can take it), `workflow agents conflict` (its `only use` items contradict each other, or an agent item contradicts the implementer label), `max reached`, `not verified`, `harness logged out`, `<harness> paused` or `<harness> paused until YYYY-MM-DD hh:mm` ([global-pause F§3](global-pause_spec_functional.md#3-pausing-a-harness)), `reading harness usage`, `<harness> allowance used up, resets YYYY-MM-DD hh:mm` or without the time when it is not known); the harnesses paused on `Global Commands` under `Paused:`, with their end when timed ([global-pause F§5](global-pause_spec_functional.md#5-kankan-status)); the usage allowance left of each harness that serves a phase ([harness-usage F§5](harness-usage_spec_functional.md#5-kankan-status)); the setting cards with their effective values and errors; the logged-out harnesses; the `integration:` branches with their commits ahead of and behind the default integration branch and a warning for any checked-out integration branch; the board version; for a Codex, Devin or Antigravity instance stalled by a usage limit, after which time it resumes by itself or why recovery waits; for a Codex instance stopped by a temporary error of its model service, after which time it resumes, why it waits or that kankan gave up ([auto-resume F§5](auto-resume_spec_functional.md#5-what-the-user-sees)). |
| `kankan claims` | The cards kankan records, with phase, holder, age, card branch and integration branch. |
| `kankan resolve` | Manual resolution of a blocked merge ([workflow §9.4](workflow_spec_functional.md#94-unresolvable-conflicts)). |
| `kankan reconcile` | Reports inconsistencies, and repairs the certain ones when asked ([§5.1](#51-kankan-reconcile)). |
| `kankan doctor` | Checks and repairs ([§4](#4-kankan-doctor)). |
| `kankan merge-request` | Creates a merge-request card, into the default integration branch or into a target `integration:` branch ([workflow §9.6](workflow_spec_functional.md#96-merge-requests)). |
| `kankan adapter check` | Screen classification ([agents §2](workflowagents_spec_functional.md#2-harnesses-and-adapters)). |
| `kankan adapter models` | Lists a harness's models in plain text (no header line, type name first — blank for models that need a name — and model IDs aligned in one column) or JSON ([devin-harness F§3](devin-harness_spec_functional.md#3-the-offered-models)). |
| `kankan skill install`, `kankan skill show` | [skills §2](workflowskills_spec_functional.md#2-skills). |
| `kankan release` | Runs the full test suite on the integration branch and moves the user branch to the tested commit ([release F§3](release_spec_functional.md)). |
| `kankan reset`, `kankan purge-remote` | [§5.2](#52-administration-commands). |
| `kankan destroy` | [§7](#7-kankan-destroy). |

Removed: `kankan agent`, `kankan seat`, and the options of `up` and `autostart` that configured seats and the Q&A pool.

The agents' own commands are part of kankan's implementation, not of this specification ([workflow §6.3](workflow_spec_functional.md#63-specification-files)).

### 9.2 Version

`kankan --version` shows the installed version; every change to the installed program gets a new one. The board version ([§3](#3-board-version-and-kankan-migrate)) is independent of it. Releases are published under these versions, and kankan says when a newer one exists ([release-install F§2](release-install_spec_functional.md#2-releases), [F§5](release-install_spec_functional.md#5-new-version-notice)).

This repository checks the increment with its [phase check](branch-check_spec_functional.md#3-the-check-of-this-repository).

## 10. Acceptance tests

1. `init` on a new board, accepting normalization, creates the eight lists in the default order (`Normalization`, `Analysis`, `Blocked`, `kankan`, `Implementation`, `Review`, `Integration`, `Done`), and a second `init` after the user reordered them moves none; the four labels, the `Instructions`, `Alerts` and `Global Commands` cards, `board-version: 2` in the registry block and the `kankan.tune` structure; a second `init` accepting every default changes nothing; `init` with an existing `.properties` file keeps its content. Under `Workflow customization`, answering `y` to `skip review phase [y/N]` saves it in `kankan.tune/config.properties`, and the next `init` asks `skip review phase [Y/n]`; a comment line in the file is kept; `doctor` reports an invalid value in the file. The test command and documentation patterns given to `init` are saved in `kankan.tune/config.properties`, and the next `init` offers them; a new properties file lists every key commented out with its description and default; a value in `config.local.properties` wins over the committed one, and `git status` does not show the local file; a test command saved in the main checkout without a commit is used by the next task, one changed in an agent's worktree only once merged into the main checkout. Declining normalization creates seven lists, without `Normalization`; running `init` again to turn it on creates `Normalization` before `Analysis`; turning it off archives the empty list and is refused while the list holds a card; with normalization off, `doctor` does not restore the list and a card the user puts in a list named `Normalization` is not normalized.
2. A second clone's `init` on the same board is refused; with a takeover it lists a card held in a phase list by the other clone and asks; declining leaves the board unchanged; after a takeover, the old clone's instances stop at their next cycle and `kankan reconcile` in repair mode returns the stranded card to the top of `Analysis`.
3. Retired: the version-1 board checks are no longer required (see [v1-board-tests F§3](v1-board-tests_spec_functional.md#3-changes-to-existing-acceptance-tests)).
4. A board of version 3 makes kankan say "upgrade kankan".
5. `doctor` recreates an archived workflow list, a deleted setting card with the value in force, a missing `Instructions`, `Alerts` or `Global Commands` card, a missing `kankan.tune` readme; asked only to report, it writes nothing and asks nothing; a `Login` card without a logged-out harness or warning is archived.
6. `reconcile` reports a card in `Done` without a merge; question cards and cards the user closed are not reported; asked to repair, it deletes the record of an archived released card.
7. After the user moves a card, the next command sees its new list. After kankan moves a card, subsequent commands and agent assignments respect the new list.
8. `destroy` refuses with an instance running; a wrong phrase changes nothing; with the right phrases, kankan's lists are emptied and kept, `Resume` labels and the agent type labels deleted, `Review overflow` kept, the registry block removed, the worktrees, refs and state removed, the branches, `kankan.tune` and credentials kept; an interrupted run is finished by the next one; a board bound to another clone is left alone with `remove local kankan state`.
9. `kankan --version` works outside any project and on a board of a newer version.
10. With `integration:` branches: `status` and `doctor` show each one's commits ahead of and behind the default integration branch and warn when one is checked out; `doctor` recreates an archived control card of a branch with unmerged work; `reconcile` reports a card of `26-cmsfix` in `Done` without a merge in `26-cmsfix`; `takeover` lists an `integration:` branch with cards in the workflow that is missing from `origin`; `destroy` keeps the branch and its label and removes kankan's record, after which a new `init` gives `Error` to a card labelled with it.

**Ownership, concurrency and processes**

11. 20 parallel attempts to take the same card: exactly one succeeds; two instances on different cards proceed in parallel; two instances deciding from the same stale board read: only one gets the card.
12. A merge started before `kankan instance recover` or `kankan reset` does not advance the integration branch.
13. 10 parallel `kankan up` with the same configuration start no duplicate instance or worktree.
14. `kill -9` of a launcher: the agent dies, the supervisor starts a new launcher that resumes the card; `kill -9` of supervisor and launcher: the dispatcher starts the instance again and the card is resumed; a surviving child process of the agent is ended before the worktree is reused; an alive but stuck instance is never recovered automatically; a step of a replaced agent has no effect; a simulated reboot recovers everything.
15. Two projects on the same server with instances of the same names do not interfere (distinct tmux sessions and state).
16. A crash at every boundary of taking a card, finishing it, giving it back, blocking it and merging it leads to a consistent state and no card held twice.
17. A Trello timeout on a move: no task given on the card, the move completed later, no duplicate comment.
18. The `pre-push` hook blocks pushing kankan's internal refs and the integration branch.
19. The sessions of the agents start with the session prefix (`kk-…`) and kankan's own sessions (instances starting, login, probe, `kankan resolve`) with the hidden one (`kkx-…`), so that the two kinds are told apart by name; with the session prefix set to `ai-` ([§2.5](#25-workflow-customization)) they start with `ai-` and `aix-`.
20. A user attached and typing postpones kankan's writes; a late step of an earlier task is ignored; `kankan adapter check` recognizes the states from saved screens and an override in `agents.json` changes the classification.

**Destroy, further cases**

21. A dirty worktree, a rebase in progress, an unreachable commit on a detached HEAD and an interrupted block snapshot each print their commands and need `discard uncommitted work`; ignored files alone are counted and ask nothing; a worktree whose directory was deleted but whose index holds a staged file needs the phrase too.
22. A worktree root inside kankan's state directory with a user's directory under it: `destroy` refuses before any question; a symbolic link in kankan's state directory: refused, nothing followed.
23. A card added, a configuration written or a ref added while the questions are open stops the run with nothing changed; a card moved out of kankan's lists during the deletion survives; a kankan hook in a global `core.hooksPath` survives; a `Resume hiring` label survives.
24. Without a terminal, `destroy` proceeds only when supplied with every required confirmation phrase. An invalid invocation produces an error without exposing the supplied arguments.
25. List prefix: the first `init` asks `Prefix of kankan's lists (- for none) [kk:]: ` and, accepting the default, creates `kk: Analysis` and the other lists; answers `ai:` and `ai:   ` both give `ai: Review`, with one space, and answering `ai: ` again renames nothing; a second `init` answering `ai:` renames kankan's lists from `kk: …` to `ai: …` with the same lists, cards and positions, while a list the user renamed `Revisione` and the user's own list `kk: Ideas` keep their names, and the next `init` offers `[ai:]`; answering `-` removes the prefix and the next `init` offers `[-]`; after a failed rename, the next `init` with the same answer finishes the others; on a board without saved lists, `init` with a new prefix adopts the lists named with the old one and renames them; `doctor` leaves renamed lists alone and recreates a deleted list with the prefix; `destroy` does not ask to rename lists that carry the prefix or no prefix.

## 11. Out of scope

- Converting a board back to an older board version.
- Sharing the board cache between machines or clones; Trello webhooks; serving old data when Trello is unreachable.
- Keeping cards of the seat lists when `migrate` runs with agents of the old layout still working.
