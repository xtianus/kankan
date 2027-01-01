# Phase workflow — technical specification: operations

**Set.** The technical specification of [`workflowops_spec_functional.md`](workflowops_spec_functional.md): setup, settings, board version and migration, checks and repairs, the board reader, destruction, errors and the command reference. Conventions, state directory, records and locks are in [`workflow_spec_technical.md`](workflow_spec_technical.md) ([§3](workflow_spec_technical.md#3-persistent-state)). Each section names the functional sections it implements.

## 1. Scope

**Implements F§1.** User commands parse their arguments with `argparse` (`cli.py`), open the project with `Project.open(cwd)` (finding the clone through `git rev-parse --git-common-dir` and the main checkout through `git worktree list --porcelain`'s first entry), and answer with the statuses of [skills T§7](workflowskills_spec_technical.md#7-statuses). Every command except `--version`, `migrate`, `doctor`, `destroy`, `status`, `stop`, `skill install`, `skill show`, `adapter check` on a file and `statusline` checks the binding and the board version first ([§3](#3-board-version-and-kankan-migrate)).

## 2. Setup

### 2.1 `kankan init`

[suite warden T§10](suitewarden_spec_technical.md#10-kankan-init-and-kankan-doctor) adds the questions on the suite warden.

**Implements F§2.1.** Changed: `init.py`. `kankan init <board-url> [--credentials <file>] [--takeover] [--reauth]`; the board's short link is extracted from the URL (`https://trello.com/b/<shortLink>[/…]`, `usage_error` otherwise). Under the project lock, in this order:
1. credentials ([§2.2](#22-credentials));
2. binding: reads the board (live); refuses a block with another `registry-id` unless `--takeover` ([§2.3](#23-board-binding)); writes the registry block with a new or the existing `registry-id` and `board-version: 2`, waits 3 seconds (the internal `settle_seconds`), reads it back live, and stops with `needs_reconciliation` on a different value; a board of another board version is refused naming `kankan migrate` (older) or "upgrade kankan" (newer);
3. normalization question `Use the Normalization list? [Y/n]` (defaults to yes, or to the answer from `config.json` or the matching pending binding as applicable, including without a terminal); `kankan.tune` structure created when missing; the list prefix (`init.ask_list_prefix`): the old prefix is `list_prefix` in force ([§2.5](#25-settings)), the question `INIT_ASK_LIST_PREFIX` offers it (`-` when empty) or the last choice in `init-binding.json` for an interrupted first setup whose board and registry IDs match; the answer is stripped, `-` gives the empty prefix, and an empty answer or a run without a terminal uses the offered default; on a first setup, both choices are written to the pending binding before any list is created; the lists (`init.ensure_lists(..., list_prefix=<new>, old_list_prefix=<old>)`): for each list of the default order (skipping `Normalization` when not used), the ID saved in `config.json` when it is open, else an open, not yet taken list named `listnames.title(key, new)`, `title(key, old)` or `LIST_NAMES[key]`, preferred in that order, then by position (offered for adoption with its actual name: `Adopt the existing list "<name>"? [Y/n]`; without a terminal adopted; never renamed by this step), else created as `title(key, new)` with the placement of [workflow T§4.1](workflow_spec_technical.md#41-lists-and-their-order); turning normalization off archives the list when empty and refuses (`needs_action`, naming the cards) otherwise; when the new prefix differs from the old one, after the labels of step 4: a live snapshot, then `PUT /1/lists/{id}/name` for each pair of `listnames.renames(cfg, snap, old, new)`, and only then `list_prefix=<new>` written to `config.properties`; a failed rename stops `init` with the Trello error before the write, so the next run, which sees the same old prefix, renames the lists that still match and skips those already renamed;
4. labels `HOLD`, `question`, `Answer needed`, `Error`: saved IDs, else by exact name, else created (`HOLD` black, `Error` red and `Answer needed` blue as in the seat layout, whose blue `Question` label `migrate` renames to `Answer needed`; `question` sky);
5. kankan's account: `GET /1/members/me`, saved as `kankan_member_id`; a warning when it is an admin of the board;
6. the test command and the documentation globs, asked with the values in force as defaults (without a terminal: kept), written to `config.properties` ([§2.5](#25-settings));
7. the default integration branch (default `kankan-agents`), the user branch (`main` if it exists, else the checked-out branch); a missing integration branch is created from `origin/<name>` when that exists, else from the user branch (`git branch`), never reset or force-pushed; changing it is refused while an instance runs, a record holds a card, or an ownership ref exists;
8. `config.json` ([§2.4](#24-project-configuration)), removal of the pending binding record and `git config kankan.integrationBranch <branch>`;
9. the `pre-push` hook ([workflow T§15.1](workflow_spec_technical.md#151-the-pre-push-hook)) in `<gcd>/hooks/pre-push` when `core.hooksPath` is unset (with `core.hooksPath` set, a manual step); an existing different hook is reported, never overwritten;
10. `info/exclude`: kankan's pair of lines `# kankan` and `/.kankan/` appended when missing (reused: `init.add_excludes`); warnings for integration branches checked out ([workflow T§16](workflow_spec_technical.md#16-integration-branch-and-user-branches));
11. the `kankan.tune` structure ([skills T§3.4](workflowskills_spec_technical.md#34-the-folder)) and both properties files;
12. the `Workflow customization` title and, for each fixed-name `Workflow` item, `<item> [y/N]` (or `[Y/n]` when the file says `yes`), the answers written as `workflow.<item>` value lines; without a terminal nothing is asked;
13. `Populating board...`: the `Instructions`, `Alerts` and `Global Commands` cards created when missing ([workflow T§18.5](workflow_spec_technical.md#185-the-instructions-card), [agents T§10](workflowagents_spec_technical.md#10-alerts), [global-pause T§4](global-pause_spec_technical.md#4-the-card)).

`init` is idempotent: each step finds what exists before creating. `init --reauth` runs only step 1.

### 2.2 Credentials

**Implements F§2.2.** Reused: `config.load_credentials`. Lookup: `KANKAN_TRELLO_KEY`/`KANKAN_TRELLO_TOKEN`; the `.properties` file given with `--credentials` (keys `kankan.trello.key` and `kankan.trello.token`, or the names given by `kankan.trello.key.name`/`kankan.trello.token.name` in the same file), whose path is saved in `config.json` `credentials_path`; `~/.config/kankan/credentials` (properties format, mode 600, refused when group or world readable). When missing or invalid (`GET /1/members/me` answering 401), `init` asks for the key and prints the authorization URL `https://trello.com/1/authorize?expiration=never&scope=read,write&response_type=token&key=<key>&name=kankan`, checks the token and saves both to `~/.config/kankan/credentials` (mode 600). Before or during migration from version 1, `init --reauth` only uses this credential acquisition and check, with the saved API origin and effective timeout. After validation it selects the renewed user credentials and preserves the other configuration fields, including any migration journal. For a version-1 configuration it omits the configured path and key names so the v1 loader uses its defaults. It refuses renewal while a complete environment pair takes precedence. The project configuration’s `trello_base_url` (default `https://api.trello.com`, never documented to users) points the client to the fake server in tests.

### 2.3 Board binding

**Implements F§2.3.** Reused: the registry block ([workflow T§4.5](workflow_spec_technical.md#45-registry-block)) and `check_registry`. `--takeover` first lists what the other clone leaves stranded: records cannot be read from another clone, so kankan, finding the lists by their saved IDs or else by name (with the `list_prefix` in force, then bare), lists the cards of phase lists carrying an instance prefix, the cards in `Blocked` without a local `blocked-<short>` worktree, and the default and `integration:` branches named by labels of cards in the workflow that are missing from `origin` (`git ls-remote origin`); then asks `Take over anyway? [y/N]` (no terminal or no: `needs_action`, board unchanged). A mismatch seen by any board read makes commands answer `config_error` and makes the dispatcher and launchers stop after their current task with alert A4.

### 2.4 Project configuration

**Implements F§2.4.** `<gcd>/kankan/config.json`, written only by `init`, `up`, `migrate`, `doctor` (the IDs of the lists and labels it recreates, [T§4](#4-kankan-doctor)) and `destroy` under the project lock:

| Key | Content |
|---|---|
| `schema` | `2` |
| `board_id`, `board_short`, `registry_id` | the bound board |
| `lists` | `{normalization?, analysis, blocked, kankan, impl, review, integration, done}` → list IDs |
| `labels` | `{hold, question, answer_needed, error}` → label IDs |
| `kankan_member_id` | kankan's account |
| `integration_branch`, `user_branch` | the default integration branch and the user branch |
| `normalization` | boolean, default `true` |
| `agents` | the configuration saved by `up` ([agents T§7.1](workflowagents_spec_technical.md#71-kankan-up)) |
| `credentials_path`, `credentials_keys` | the credentials file given to `init` and its key names, or `null` |
| `trello_base_url` | the API origin; changed only by tests |
| `migration` | migration progress, present for a migrated configuration ([§3](#3-board-version-and-kankan-migrate)) |

The `integration:` branches kankan created are recorded by ownership refs ([workflow T§15.2](workflow_spec_technical.md#152-ownership)) and each card's integration branch in its record ([workflow T§3.2](workflow_spec_technical.md#32-card-records)), not in this file. A version-1 `config.json` (no `schema`) is read by `migrate`, `doctor`, `destroy`, `status`, `stop` and the credentials-only path of `init --reauth`.

### 2.5 Settings

The section `Usage` has the settings `usage_limits`, `usage_reserve_short_minutes` and `usage_reserve_week_minutes` ([usage-reserve T§2](usage-reserve_spec_technical.md#2-the-settings)).

[suite warden T§2](suitewarden_spec_technical.md#2-settings) adds the four `suite_*` settings and `Settings.source`.

**Implements F§2.5.** `tune.py` defines the settings table and reads plain `key=value` text. The Java properties parser in `properties.py` is used for credentials. The tuning syntax preserves literal backslashes and colons in values.

**Files and resolution.** `kankan.tune/config.properties` (committed) and `kankan.tune/config.local.properties` (ignored through a committed `kankan.tune/.gitignore` listing it, created by `init` and `doctor`) share the keys below. A key is resolved from the local file, then the committed file, then the default in the table. Each non-comment line is `key=value`, the value being everything after the first `=` with surrounding spaces removed; `#` starts a comment line; a key set twice in one file is reported by `doctor` and the last line wins. Booleans are `yes` or `no`; durations are whole numbers in the unit the key names; lists are comma-separated, spaces around items removed.

**Layout (sshd-like).** Keys are grouped in sections, in the order of the table, each opened by a comment line `# === <Section> ===`. Each key has a comment line describing it (ending with `(usually set in config.local.properties)` for the keys marked local), then a comment line with the full default setting (`#test_timeout=1800`), then, only when the key is set in that file, its value line. `init` and `doctor` create both files with every key commented out and keep them complete: they add the description and default lines of a key a newer kankan introduced, in its section, and rewrite a default line whose default changed; they never change or move a value line or a line the user wrote. `doctor`, asked only to report, reports missing lines and a local file that Git does not ignore (`git check-ignore`). When `init` saves an answer, it writes the value line right after the key's default line, replacing the one already there.

**Reading.** kankan reads both files from the working tree of the main checkout each time it needs a value (cached per process by modification time), never from an agent's worktree or a branch, so a saved edit applies without a commit and an agent's edit applies only once merged there. Agents never read the files: `kankan task` gives them the values they need (such as `doc_globs`). A value is used from kankan's next read: the next task for task values (`test_command`, `test_timeout`, `doc_globs`, `spec_dir`, `plan_dir`), the next poll for the poll settings, the next session started for `session_prefix` and `project_name` (running sessions keep their names), the next worktree created for `worktree_root`. A workflow default is read when a card is normalized and, for a card without the item, when the option is evaluated ([workflow T§4.3](workflow_spec_technical.md#43-checklists)); cards already normalized keep their ticks.

**Invalid values.** A value outside the stated values, or an unknown key, is reported by `doctor` and `status`; an invalid value takes the default (`no` for a workflow default) and an unknown key is ignored (`list_prefix` takes any text and is read stripped of surrounding spaces, so it is never invalid), except an invalid `session_prefix`, `project_name` or `worktree_root`, which commands refuse with `config_error`.

| Section | Key | Values | Default | Local |
| --- | --- | --- | --- | --- |
| Workflow | `workflow.<item>`, one per fixed-name `Workflow` item (workflow F§4.3), spaces as `-` | `yes`, `no` | `no` | |
| Tests | `test_command` | shell command, run by `bash -c` in the worktree; empty: no tests | empty | |
| Tests | `test_timeout` | seconds, ≥ 1 | `1800` | |
| Tests | `release_prepare_command` | shell command run by `bash -c` in the release folder; empty: none ([release T§4.2](release_spec_technical.md#42-preparation)) | empty | |
| Tests | `phase_check_command` | shell command run at the end of every phase of a card; empty: none ([phase check T§2](branch-check_spec_technical.md#2-the-setting)) | empty | |
| Documents | `doc_globs` | Git pathspec globs | `*.md`, `*.txt`, `*.doc`, `*.docx`, `*.pdf`, `docs/**`, `aispecs/**`, `aiplans/**`, `aiknowledge/**` | |
| Documents | `spec_dir` | path relative to the repository root, inside it (no absolute path or `..`) | `aispecs` | |
| Documents | `plan_dir` | path relative to the repository root, inside it (no absolute path or `..`) | `aiplans` | |
| Integration | `push_main` | `yes`, `no` | `no` | yes |
| Integration | `main_moved_retries` | count, ≥ 1 | `5` | |
| Integration | `delete_card_branches` | `yes`, `no`: delete a card's branch once it is integrated and in `Done` | `no` | |
| Overlap | `overlap_ignore` | comma-separated paths or globs | empty | |
| Overlap | `overlap_small_bytes` | bytes, ≥ 0 (0 turns this off) | `100` | |
| Agents | `project_name` | letters, digits, `_`, `-`; empty: the clone directory's name | empty | yes |
| Agents | `worktree_root` | absolute path or `~/…`, outside `<gcd>/kankan` | `~/coding/.kankan` | yes |
| Board | `list_prefix` | text before the name of each list kankan creates; empty: none ([workflow T§4.1](workflow_spec_technical.md#41-lists-and-their-order)) | `kk:` | |
| Board | `add_card_members` | `yes`, `no`: whether kankan adds card members to the cards in the workflow lists ([card-members T§1](card-members_spec_technical.md#1-the-setting)) | `no` | |
| Agents | `session_prefix` | letters, digits or `_`, then `-` ([agents T§4.3](workflowagents_spec_technical.md#43-tmux-sessions)) | `kk-` | yes |
| Agents | `idle_ready_minutes` | minutes, ≥ 1: the inactivity time | `10` | |
| Agents | `idle_exit_minutes` | minutes, ≥ 1, or empty: never | empty | yes |
| Agents | `screen_blocked_minutes` | minutes, ≥ 1 | `3` | yes |
| Agents | `ready_settle_seconds` | seconds, ≥ 0 | `10` | yes |
| Agents | `harness_ready_seconds` | seconds, ≥ 1 | `30` | yes |
| Agents | `write_quiet_seconds` | seconds, ≥ 0: typing pause in an attached pane before kankan writes | `20` | yes |
| Agents | `tail_lines` | count, ≥ 5: non-blank screen lines read to tell an agent's state | `30` | yes |
| Agents | `teamreview_timeout_minutes` | minutes, ≥ 1 | `15` | |
| Login | `login_poll_minutes` | minutes, ≥ 1 | `2` | yes |
| Login | `login_attempt_minutes` | minutes, ≥ 1 | `15` | yes |
| Login | `login_probe_seconds` | seconds, ≥ 1 | `20` | yes |
| Board polling | `poll_seconds` | seconds, ≥ 5 | `60` | yes |
| Board polling | `wait_poll_seconds` | seconds, ≥ 5 | `20` | yes |
| Board polling | `settings_poll_seconds` | seconds, ≥ 5 | `20` | yes |
| Board polling | `trello_timeout` | seconds, decimal, > 0 | `5.0` | yes |
| Alerts | `alert_min_interval_minutes` | minutes, ≥ 0; `0` posts every occurrence | `5` | yes |
| Attachments | `attachment_max_bytes` | bytes, ≥ 0 | `26214400` | |

`init` writes `test_command` and `doc_globs`, and the `workflow.*` keys it asks about, in `config.properties`. `migrate` carries over from a version-1 `config.json`, under the same names, every key of this table that the old file set (`project_name` and `worktree_root` to `config.local.properties`); `seat_cap`, `qa_poll_seconds`, `qa_prefix_warm`, `qa_prefix_cold`, `settings_list` and `settle_seconds` are not settings of version 2 and are dropped; `list_prefix` is carried over stripped of surrounding spaces (version 1's `kk: ` becomes `kk:`); `user_branch`, `integration_branch` and the IDs stay in the project configuration.

## 3. Board version and `kankan migrate`

**Implements F§3.** New: `migrate.py`.

**Refusal.** `check_registry` reads `board-version` from the block (absent: 1). A difference makes every command except `migrate`, `doctor`, `destroy`, `status`, `stop`, the offline machine commands (`skill install`, `skill show`, `adapter check` on a file, `statusline`), `--version` and `init --reauth` before or during migration from version 1 answer `config_error` with "board version 1, this kankan needs 2: run `kankan migrate`" or "the board was set up by a newer kankan (board version 3): upgrade kankan"; the dispatcher and launchers exit with `FATAL_EXIT` and alert A1.

**`kankan migrate`**, under the project lock, uses the usual credentials lookup ([§2.2](#22-credentials)). Each step is printed when done and recorded in `config.json` `migration = {from: 1, done: [steps], cards: {…}}` so a rerun does only what is left. A persisted card move intent records its source list and role, and its completion is saved after the move and accompanying label or comment. Each relative-position card move sends a single PUT. If the reply is lost, a live card read confirms whether the move happened. When placement is still uncertain, a rerun verifies it before sending another PUT.

1. **Refusals:** a live seat or instance (sessions with `@kankan_repo`, or flocks held), any `refs/agent-cards/*` with an owner, a pending v1 conversation or block operation, or a binding to another clone → `needs_action` with the remedy. A stopped pool member’s seat registration is treated as a seat with no lists. A v1 handoff record with `from_list` still set needs the move confirmed. A confirmed handoff retains its summary comment IDs through conversion.
2. **Lists:** ask the normalization question, then validate the live registry binding and version before list writes. The lists of the default order: `Done`, `Blocked` and the settings list (renamed `kankan` when it had the version-1 name) kept by ID; `Normalization`, `Analysis`, `Implementation`, `Review`, `Integration` adopted by name or created; the eight lists renamed `listnames.title(key, prefix)` (`Migration.list_prefix`: the `list_prefix` a `kankan.tune` file sets, else version 1's `list_prefix` stripped, else the default; this step runs before step 6 saves it) and placed once in the default order at the position of the old lists' first one (Trello `pos` values assigned increasing from that position), user lists untouched.
3. **Labels:** `Question` renamed `Answer needed` (by ID); `question` created.
4. **Cards**, recorded per card ID in `migration.cards` before each move so none moves twice: `Backlog` cards, in order, to `Analysis` top (moved bottom-first in reverse order so the order is kept); `Q&A` cards to `Analysis` with the `question` label; cards of each `Implemented <seat>` list to `Review` bottom (with a record: `kind=task`, their branch, `implementer_type` mapped from the old bare harness name to the migrated compact type of that harness on the old `Implementation Agents` card, adding its agent type label, or `null` when unavailable, and no analysis files); cards still in `In Progress <seat>` or `Review <seat>` lists to `Analysis` top with a comment.
5. **Setting cards:** the old `Implementation Agents`, `Review Agents`, `Q&A Agents` cards read; each harness's tick converted to a compact type: a versioned model kept, an alias resolved through the adapter's model list/catalog to the newest version of that family; the old cards archived; the phase cards created with those ticks (analysis and integration seeded from the implementation tick); `Q&A Agents` seeds nothing. Duplicate open cards with an old setting title are reported before the cards are moved or the settings archived. The resolved Implementation and Review ticks and the IDs of all old setting cards are saved before any Step 4 move and reused even after Step 5 archives the cards. The next `kankan up` completes the new cards.
6. **Old state:** the old lists archived (`Backlog`, `Q&A`, every seat list); old seat refs, seat state files and seat worktrees removed (`git worktree remove`, refused on uncommitted changes, which are reported); existing `refs/agent-cards/*` records of cards that were in `Blocked` or `Backlog` converted to schema 2, preserving `branch`, `integration_branch` and `block`, instead of deleting them; `kankan.tune/` created when missing before writing properties; the `pre-push` hook and the `Instructions` card updated; obsolete v1 state files removed (`seats/`, `qa.json`, `qa-answered.json`, `qa-pool.json`, `title-prefixes.json`, with `board-settings.json` and `card-sections.json` reset for schema 2); settings carried to the properties files ([§2.5](#25-settings)) unless already set there, then removed from `config.json`; registered `blocked-<shortLink>` worktrees follow the effective v2 worktree root via `git worktree move` if it differs; `config.json` rewritten with `schema: 2`. When the old record has no block object and its branch is checked out in its registered blocked merge worktree, the converted record marks it as a merge block so `resolve --done` can recover after that worktree is removed.
7. **`board-version: 2`** written into the block, last. After a live read confirms the version and binding, the journal retains the completed steps and cards and drops the temporary data. If the write's response is lost, the rerun performs this same live confirmation before finalizing the journal.

A board already at version 2: "nothing to migrate", success.

## 4. `kankan doctor`

[suite warden T§10](suitewarden_spec_technical.md#10-kankan-init-and-kankan-doctor) adds the check of the suite warden and its turn folder.

**Implements F§4.** Changed: `doctor.py`. `kankan doctor [--no-fix] [--offline]`. Exit 0 when no manual step remains, 14 (`needs_action`) otherwise; warnings do not fail. `--no-fix` writes nothing and asks nothing; `--offline` skips Trello.
- **Machine:** `git --version` ≥ 2.38, `tmux -V` ≥ 3.2; each configured harness on the `PATH` with every `full_access` argument in its command; `kankan` on the login `PATH` (`bash -lc 'type -P kankan'`, which finds only files, not a shell function; agents also get the wrapper, [agents T§4.4](workflowagents_spec_technical.md#44-agent-environment)); each harness's `login_check` (warning); skill links ([skills T§2](workflowskills_spec_technical.md#2-skill-files-and-commands)); `loginctl show-user -p KillUserProcesses` (warning when `yes`) and `Linger` when an autostart unit exists; older cache versions under `~/.cache/kankan/` (v1 top-level `model-checks.json` and `*-models.json` files, or `v<n>/` directories with `n < 2`: offers interactively to delete them, never touching `v<n>/` with `n > 2`; under `--no-fix` or without a terminal, reports without deleting).
- **Project:** binding and board version; the code identities of the running dispatcher and launchers against that of `doctor` ([doctor version T](doctor-version_spec_technical.md)); adapters ([agents T§2.1](workflowagents_spec_technical.md#21-layers)); both properties files ([§2.5](#25-settings)); the hook; `info/exclude`; the default integration branch (exists, not checked out, divergence with the user branch); each owned `integration:` branch (not checked out, ahead and behind, deleted → information); the autostart unit ([agents T§7.2](workflowagents_spec_technical.md#72-kankan-autostart)); the `kankan.tune` structure; malformed state files and records.
- **Online:** credentials; kankan's account (admin → manual step); the workflow lists (unarchived with `PUT /1/lists/{id}/closed`, or recreated with the placement rule and named with the `list_prefix` in force, the other lists' names left alone; `Normalization` only while used); the `kankan` list and its cards: setting cards ([agents T§3](workflowagents_spec_technical.md#3-phase-setting-cards): recreated, checklists synchronized with the configuration and the catalog, withdrawn ticks replaced, model checks run, effective types printed), `Instructions`, `Alerts` and `Global Commands` (created, descriptions rewritten, never moved; the last through `settings_setup.ensure_global_card`, [global-pause T§4](global-pause_spec_technical.md#4-the-card)), a `Login` card without reason (archived), control cards ([workflow T§15.6](workflow_spec_technical.md#156-control-cards)); labels recreated; the reconcile report as warnings; last, so that a failure in it hides no other finding, the obsolete labels ([obsolete labels T§3](obsolete-labels_spec_technical.md#3-the-doctor-check)).
- `doctor` reports each finding through `found` as soon as it is made and prints it on stdout, wrapped by `finding_rows` ([doctor-width T§1](doctor-width_spec_technical.md#1-wrapping-a-finding)). Manual steps and suggestions follow. With `--json`, it prints only the envelope, whose texts are not wrapped.

## 5. Reconciliation and administration

### 5.1 `kankan reconcile`

**Implements F§5.1.** Changed: `diag.reconcile`. `kankan reconcile [--fix]` reads every record, instance ref, worktree and the board (live), and reports:
- records whose card is not in the record's list for more than one dispatcher cycle (`updated` older than `2 × poll_seconds`); records held by an instance that is not alive; phase-list cards with an instance prefix and no local record, or held by a dead instance whose worktree is missing; cards with an instance prefix and no live holder (`diag._detect` splits phase lists from `Blocked` and `Done` via `dispatcher.stale_prefix_lists`, reporting `has_instance_prefix` in phase lists and `has_non_normalized_prefix` in `Blocked` and `Done` so `🚦 ` is never flagged in phase lists while leftover `🚦 ` is flagged and repaired in `Blocked` and `Done`, [waiting-prefix T§5](waiting-prefix_spec_technical.md#5-stale-prefixes-release-reconcile-init-and-title-display));
- cards in `Blocked` without a local record, without a local `blocked-<short>` worktree and with a kankan block comment; records of cards deleted, archived or on another board;
- cards in `Done` with no first-parent merge carrying `Kankan-Card: <short>` in their integration branch (from the record, else from the `integration:` label, else the default; when the `integration:` branch was deleted by the user, checking `git log --grep="Kankan-Card: <short>"` on the default integration branch), except cards labelled `question`, cards whose last move into `Done` was made by a person (`updateCard:idList` action by a member other than kankan's account), and control cards; a card whose merge is in its `integration:` branch but not in the default one is not reported;
- dead or `unavailable` instances; unsatisfiable dependencies (cycles, `deps.dep_status`); several `??kankan-<short>` branches; `blocked-…` worktrees of cards not in `Blocked`;
- `Answer needed` or `Error` older than 7 days, checking `dispatcher.state.json` and `board-settings.json` alongside instance `label_causes` and `cardsections_feedback`; failed pushes (audit log `push_failed` without a later success); an integration branch checked out; an owned `integration:` branch whose first-parent commits since its creation include a commit that is neither a kankan merge (trailers) nor a reopen merge; an invalid binding; attachment directories of cards without record.
With `--fix`, under the project lock, skipping cards a live instance holds: deletes records of integrated cards already in `Done` and of cards confirmed archived, deleted or on another board; deletes unused or expired `Resume` labels; removes kankan's labels from cards in `Done`; removes stale instance prefixes; deletes orphan attachment directories; moves stranded cards (held by a dead instance whose worktree is missing, or by no instance, and `Blocked` cards whose worktree is in another clone) to `Analysis` top with a comment, clearing their holder. The dispatcher's automatic cycle repairs cover convergence, stale prefixes on records without a live holder, `Done` labels, orphan attachments, leftover `teamreview-*` worktrees and `Resume` GC; explicit `reconcile --fix` performs stranded-card recovery. The dispatcher applies the automatic repairs at every cycle ([agents T§6.2](workflowagents_spec_technical.md#62-the-dispatch-cycle)).

### 5.2 Administration commands

**Implements F§5.2.** All under the project lock and recorded in the audit log:
- `kankan reset <card>`: `<card>` is a short link or URL; clears the record's holder, rotating the holder's lease session only when `holder` was set (fencing its agent commands and a pending `integrate`), detaches the old holder's worktree when the instance is not alive (`free` or `dead`) and the worktree is clean and on that branch, and removes the prefix; the card stays where it is ([release T§2](release_spec_technical.md)). `kankan release` given a card or `--force` is a `usage_error` naming `reset`.
- `kankan instance recover <instance> [--kill]`: [agents T§7.5](workflowagents_spec_technical.md#75-kankan-instance-recover).
- `kankan resolve <shortLink> [--done]`: [workflow T§13.2](workflow_spec_technical.md#132-resolve).
- `kankan purge-remote [--remote <name>]` (default `origin`): `git ls-remote <remote> 'refs/agent-*'` and `git push <remote> --delete` for each, with `KANKAN_PUSH=1`.
- `kankan claims`: every record with `stage`, holder (and its state), age (`updated`), card branch and integration branch.

## 6. Board reader

**Implements F§6.** Reused: `boardreader.py`. The only caller of `TrelloClient`'s read methods.
- **Freshness.** Every read states `LIVE` (a request sent after the call) or `max_age(seconds)`; a cached result is used when its request's send time is within the age and no write mark of the units it covers is newer ([workflow T§2](workflow_spec_technical.md#2-trello-access)).
- **Who reads what.** The dispatcher: snapshots at `max_age(poll_seconds)`, held cards at `max_age(wait_poll_seconds)`; waiting launchers: their card's comments at `max_age(wait_poll_seconds)` through the board-wide comment log (`new_comments`, one request for all cards; a card absent from the day-long log costs one request of its own); setting cards at `max_age(settings_poll_seconds)`; every command and every step under the project lock: `LIVE`.
- **Sharing.** The cache `<gcd>/kankan/board-cache/` (per unit: board, card, thread, list, settings, comment log) is shared by the project's processes; concurrent pollers of one unit wait for one fetch (`board-<kind>.fetch.lock`, at most the client's timeout plus 2 seconds, then fetch themselves); a live read never waits for another process's fetch. A fetch overtaken by a write to its unit is fetched again; after `REFETCH_LIMIT` (3) overtaken fetches the read fails with `trello_error` ("the board changed during every read"), so no result predating kankan's own write is ever returned.
- **Board view.** A snapshot is the board read (`lists`, open cards with `checklists`, labels, the description); when cards were written since, at most 3 stale cards are re-read one by one, else the whole board.
- **Comments.** The comment log reads `GET /1/boards/{id}/actions?filter=commentCard` pages (1000) since its horizon, keeping a day; cursors are comment dates; `updateComment` actions never produce new comments; the thread of a card (`kankan task`) is read live.
- **Errors.** A read that cannot be satisfied at its freshness raises `network_error`; nothing acts on older data.
- **Cache safety.** Marks and locks live outside `board-cache/`, so deleting the cache only loses data; files of cards absent from board reads for a day are pruned.

## 7. `kankan destroy`

**Implements F§7.** Reused: `destroy.py`, extended to v0.2 state, including `open_nofollow` symlink safety and `TrelloClient.closed_cards` (a single 1000-card read, never `before=` paged). `kankan destroy [--confirm <phrase>]…`.
- **Removed in the clone:** instance, `teamreview-…` and `blocked-…` worktrees (`git worktree remove --force` after the work-at-risk step), the release folder without a question ([release T§8](release_spec_technical.md#8-setup-and-destroy)), every `refs/agent-*` ref (cards, instances, dispatcher, integration ownership), the state directory `<gcd>/kankan/` except its empty lock files, the hook when it is byte-identical to kankan's (in this repository's own hooks folder only), `git config --unset kankan.integrationBranch`, the `info/exclude` block. Kept: branches, `kankan.tune`, credentials, `~/.config/kankan/agents.json`, `~/.cache/kankan/`.
- **On the board** (only when the block carries this clone's `registry-id`, or no block after an interrupted run): every card of kankan's lists, archived ones included (via `TrelloClient.closed_cards`, C10), deleted after a live re-read of each (a card moved out of kankan's lists is skipped and reported); lists kept; a kept list is reported as renamed (`DESTROY_REPORT_KEPT_LIST_RENAMED`, with its default `listnames.title(key, list_prefix)`) unless its name is that default or the bare `LIST_NAMES` name the default ends with, the names `init` adopts; labels kept except every agent type label ([phase labels T§5](phase-labels_spec_technical.md#5-kankan-destroy)) and the labels named exactly `Resume YYYY-MM-DD hh:mm` not carried by a card outside kankan's lists; the registry block removed, the rest of the description kept.
- **Steps:** (1) refuse with any live instance, the dispatcher, a project session or the autostart unit; (2) inventory with counts per list; (3) work at risk per worktree: `git status --porcelain=v2 --ignored` (ignored counted only), operations in progress (`MERGE_HEAD`, `rebase-merge`, `CHERRY_PICK_HEAD`, …), checked-out submodules, detached commits not reachable from any branch (`git rev-list HEAD --not --branches`), a missing directory's admin dir (index, `HEAD`), and the instances' block snapshots, each printed with commands to inspect, revert or keep, then the phrase `discard uncommitted work`; (4) the phrase `destroy <board name>` (the name read live, never printed; the URL printed without its name part), or `remove local kankan state` when the board is not touched; (5) any other answer, Ctrl-C or end of input: "nothing changed", success; (6) under the project lock, recheck the inventory (any new card, record, ref, worktree or configuration change stops the run), then delete on the board (a Trello failure stops before any local removal), re-enumerate kankan's lists live right before removing the registry block (a card that appeared meanwhile stops the run with the block and the local state intact), then worktrees, refs, hook and Git entries, the state directory last; (7) report, with `kankan init <board-url>` and how to restart from a clean integration branch; the branches' presence on `origin` checked with `git ls-remote` with `GIT_TERMINAL_PROMPT=0` and no credential helper.
- **Without a terminal** every phrase must be given with `--confirm "<phrase>"`; there is no `--yes`; unparsable arguments give `usage_error` with a message that never repeats them.
- **Refusals before any change:** a damaged block; a board that changed while read (description or list set differing between two reads); refs not stored as files, symbolic refs or symbolic links in kankan's state directory; a worktree root overlapping `<gcd>/kankan`; 1000 or more archived cards in kankan's lists; Trello not answering.
- **Repeatable:** the configuration is removed last; with nothing left, "nothing to destroy".

## 8. Errors and recovery

**Implements F§8.** Where each situation is handled:

| Situation | Mechanism |
|---|---|
| another instance takes the card first | the assignment's ref transaction fails: `already_claimed`, next card ([agents T§6.4](workflowagents_spec_technical.md#64-assignment)) |
| Trello refuses to create a list at the board's limit | `TrelloClient._request` maps HTTP 403 with `BOARD_TOO_MANY_LISTS` to `NEEDS_ACTION`. `create_list` adds the list name and passes the error on. [Too-many-lists T§2](too-many-lists_spec_technical.md#2-client) |
| crash between a record change and the Trello move | the pending move (`target_list`) completed by convergence ([workflow T§19.2](workflow_spec_technical.md#192-convergence)) |
| a move failing 3 times, an inconsistent re-read | `Error`, no task on the card |
| crash after the integration branch advanced | `integrate`'s repair path; `done` and convergence bring the card to `Done` |
| processes die, reboot | [agents T§5.1](workflowagents_spec_technical.md#51-process-chain), [§6.2](workflowagents_spec_technical.md#62-the-dispatch-cycle) |
| stuck agent | inactivity or unrecognized screen `Error`; `instance recover` |
| usage limit, logout, harness prompt, other kankan | [agents T§5.8](workflowagents_spec_technical.md#58-usage-limits), [§8](workflowagents_spec_technical.md#8-logged-out-harnesses), [§9](workflowagents_spec_technical.md#9-harness-prompts), [§11](workflowagents_spec_technical.md#11-version-mismatch) |
| integration branch moving beyond the limit | `main_moved_retries` ([workflow T§10.5](workflow_spec_technical.md#105-main-moved)) |
| invalid `integration:` label, control card refusal | [workflow T§15.3](workflow_spec_technical.md#153-labels), [§15.6](workflow_spec_technical.md#156-control-cards) |
| conflict, third report, third failure | [workflow T§13](workflow_spec_technical.md#13-blocks-and-resolve), [§9](workflow_spec_technical.md#9-review-phase), [§10.6](workflow_spec_technical.md#106-test-failures) |
| binding, board version, workflow list | `config_error`, A4/A1, `FATAL_EXIT` |
| `kankan` list missing, invalid setting card, rejected combination | [agents T§3](workflowagents_spec_technical.md#3-phase-setting-cards) |
| malformed record | `needs_reconciliation`; reported by `reconcile`; no automatic action |
| Trello unreachable | `network_error`; polls retry at their interval |
| question card leaving during a turn, crash while posting, committed checkout | [workflow T§11](workflow_spec_technical.md#11-question-cards) |

## 9. Command reference

**Implements F§9, F§9.1.**

| Command | Section |
|---|---|
| `kankan --version` | prints `kankan <version>` from `kankan/VERSION`, from any directory, before any project check |
| `kankan init <url> [--credentials <file>] [--takeover] [--reauth]` | [§2.1](#21-kankan-init) |
| `kankan migrate` | [§3](#3-board-version-and-kankan-migrate) |
| `kankan up [<phase>=<type>[:<max>][,…] …] [teamreview=<type>,…]` | [agents T§7.1](workflowagents_spec_technical.md#71-kankan-up) |
| `kankan autostart enable` / `disable` | [agents T§7.2](workflowagents_spec_technical.md#72-kankan-autostart) |
| `kankan stop [--graceful] [--yes]` | [agents T§7.3](workflowagents_spec_technical.md#73-kankan-stop) |
| `kankan start` | [agents T§7.4](workflowagents_spec_technical.md#74-kankan-start) |
| `kankan instance recover <instance> [--kill]` | [agents T§7.5](workflowagents_spec_technical.md#75-kankan-instance-recover) |
| `kankan status [--verbose] [--json]` | [§9.1](#91-kankan-status) |
| `kankan claims [--json]` | [§5.2](#52-administration-commands) |
| `kankan resolve <shortLink> [--done]` | [workflow T§13.2](workflow_spec_technical.md#132-resolve) |
| `kankan reconcile [--fix]` | [§5.1](#51-kankan-reconcile) |
| `kankan doctor [--no-fix] [--offline]` | [§4](#4-kankan-doctor) |
| `kankan merge-request [<source>] [--into <branch>] [--remote] [--bottom]` | [workflow T§14](workflow_spec_technical.md#14-merge-requests) |
| `kankan adapter check <instance>\|<file> [--harness <harness>]` | [agents T§2.4](workflowagents_spec_technical.md#24-kankan-adapter-check) |
| `kankan adapter models <harness> [--free] [--json]` | [devin-harness T§11](devin-harness_spec_technical.md#11-other-surfaces) |
| `kankan skill install [--force]`, `kankan skill show <skill>` | [skills T§2](workflowskills_spec_technical.md#2-skill-files-and-commands) |
| `kankan release [--skip-tests | --find-test-command] [--json]` | [release T§2](release_spec_technical.md#2-commands) |
| `kankan reset <card>`, `kankan purge-remote [--remote <name>]` | [§5.2](#52-administration-commands) |
| `kankan destroy [--confirm <phrase>]…` | [§7](#7-kankan-destroy) |
| agent commands | [skills T§5](workflowskills_spec_technical.md#5-agent-commands) |
| internal, hidden from help: `kankan supervisor`, `kankan launcher`, `kankan dispatcher`, `kankan statusline` | [agents T§5.1](workflowagents_spec_technical.md#51-process-chain), [§6.1](workflowagents_spec_technical.md#61-process), [§5.7](workflowagents_spec_technical.md#57-prompt-cache) |

Removed: `kankan agent`, `kankan seat start|stop|remove|recover`, the `qa=` and `<type>=<n>` arguments of `up` and `autostart enable`; they answer `usage_error` naming their replacement.

### 9.1 `kankan status`

`usage_reserve` and the `Usage reserve:` line are described in [usage-reserve T§10](usage-reserve_spec_technical.md#10-kankan-status).

See the [Claude model-check amendment](claude-model-checks_spec_technical.md) and the [Codex model-check amendment](codex-model-checks_spec_technical.md) for how model checks handle usage limits, confirmed logouts and explicit rejections.

Reads `dispatcher.state.json`, the instance states and process records, the records, `board-settings.json`, `agent-login.json`, `global-commands.json` through `globalcommands.paused` and a `max_age(poll_seconds)` snapshot, and prints: the dispatcher (running, cycle age, `gave_up`); per phase its types with their running model display name and maximum, its instances (state, card, cache `warm until hh:mm` or `cold`, last status heard and age or `silent`, `blocked: unrecognized screen since <time>`, `blocked: worktree dirty since <time>`), the waiting cards with their reason (`hold`, `no_description`, `invalid_headings`, `integration_label`, `dependency`, `overlaps <shortLink>`, `awaiting approval`, `merge not completed`, `branches`, `branch_missing`, `branch_elsewhere`, `type <type> busy`, `workflow agent unavailable`, `workflow agents conflict`, `max reached`, `not verified`, `harness logged out`, the `<harness> paused` and `<harness> paused until YYYY-MM-DD hh:mm` reasons from `messages.paused_reason`, `reading harness usage`, the `<harness> allowance used up` reasons; a dependent card whose dependency integrated into another branch says so, detected from the `Done` card's `integration:` label and whether a `Kankan-Card: <dep_short>` merge is present in the dependent card's integration branch, since `Done` cards have no record); the setting cards with effective values and errors; logged-out harnesses and login attempts; the `Paused:` line before `Usage:`, only while a harness is paused, with `paused` in `--json` mapping each harness to an ISO end or null ([global-pause T§7](global-pause_spec_technical.md#7-kankan-status)); the `Usage:` section, from the usage cache only (`usage.json`, also `usage` in `--json`, [harness-usage T§8](harness-usage_spec_technical.md#8-kankan-status)); the owned `integration:` branches with ahead/behind and checked-out warnings; settings problems; the board version and binding. `--verbose` adds the last screen lines of blocked instances; `--json` prints the same as data. A stalled Codex, Devin or Antigravity instance holding a card also has `quota_recovery`, an object `{reason, reset_at}`, and a `quota:` line under its text row; a Codex instance resumed after a temporary error has `overload_recovery` and an `overload:` line ([auto-resume T§9](auto-resume_spec_technical.md#9-status-and-log)).

### 9.2 Version

**Implements F§9.2.** `kankan/VERSION` holds one line; every commit that changes the installed program or its packaging raises it, or has a later commit built on it that does ([branch-check F§3.1](branch-check_spec_functional.md#31-the-rule)). The board version is independent. The version is also the name of the release, the tag `v<version>` ([release-install T§2](release-install_spec_technical.md#2-releases-and-versions)).

## 10. Test strategy

**Implements F§10.**
- **Unit:** properties layout maintenance (adding a key, a changed default, user lines kept, value line placement), resolution order and invalid values, `init` question defaults, reconcile classification, destroy refusals, status reasons.
- **Integration** with the fake Trello and real Git/tmux: every active acceptance test of F§10 (test 3 is retired); ownership tests 11–16 with parallel processes and fault points at every transaction boundary; the hook test pushing to a bare remote; the two kinds of session names with both prefixes.
- **Migration:** retired — version-1 board migration tests were removed ([v1-board-tests F§1](v1-board-tests_spec_functional.md#1-goal-and-scope)).
