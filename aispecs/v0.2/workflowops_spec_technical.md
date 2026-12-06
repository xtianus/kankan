# Phase workflow (not implemented) — technical specification draft: operations

**Draft.** This file is not yet the technical specification of [`workflowops_spec_functional.md`](workflowops_spec_functional.md). It holds, verbatim, the passages moved out of that file when the set was limited to what the user observes ([workflow §6.3](workflow_spec_functional.md#63-specification-files)), in particular the exact syntax of the user commands, as material for writing the technical specification; see [`workflow_spec_technical.md`](workflow_spec_technical.md) for how the drafts are organised.

## From functional §2.1

#### 2.1 `kankan init <board-url> [--credentials <file>] [--takeover] [--reauth]`

Run once in the project clone (kankan extracts the board's short link from the URL). Under the project lock it:

8. writes the project configuration and `git config kankan.integrationBranch` (the `test_command` and `doc_globs` answers go to `kankan.tune/config.properties`, [functional §2.5](workflowops_spec_functional.md#25-workflow-customization));
9. installs the `pre-push` hook that refuses pushing `refs/agent-*` and pushing to the default integration branch or to an `integration:` branch kankan created except from `integrate`;

`init` is idempotent. `init --reauth` repeats only the credential acquisition.


## From functional §2.3

when the `registry-id` does not match, commands answer `config_error` and instances stop


## Settings (functional §2.5)

**Files and resolution.** `kankan.tune/config.properties` (committed) and `kankan.tune/config.local.properties` (ignored through a committed `kankan.tune/.gitignore` listing it, created by `init` and `doctor`) share the keys below. A key is resolved from the local file, then the committed file, then the default in the table. Each non-comment line is `key=value`, the value being everything after the first `=` with surrounding spaces removed; `#` starts a comment line; a key set twice in one file is reported by `doctor` and the last line wins. Booleans are `yes` or `no`; durations are whole numbers in the unit the key names; lists are comma-separated, spaces around items removed.

**Layout (sshd-like).** Keys are grouped in sections, in the order of the table, each opened by a comment line `# === <Section> ===`. Each key has a comment line describing it (ending with `(usually set in config.local.properties)` for the keys marked local), then a comment line with the full default setting (`#test_timeout=1800`), then, only when the key is set in that file, its value line. `init` and `doctor` create both files with every key commented out and keep them complete: they add the description and default lines of a key a newer kankan introduced, in its section, and rewrite a default line whose default changed; they never change or move a value line or a line the user wrote. `doctor`, asked only to report, reports missing lines and a local file that Git does not ignore. When `init` saves an answer, it writes the value line right after the key's default line, replacing the one already there.

**Reading.** kankan reads both files from the working tree of the main checkout each time it needs a value, never from an agent's worktree or a branch, so a saved edit applies without a commit and an agent's edit applies only once merged there. Agents never read the files: `kankan task` gives them the values they need (such as `doc_globs`). A value is used from kankan's next read: the next task for task values (`test_command`, `test_timeout`, `doc_globs`, `spec_dir`, `plan_dir`), the next poll for the poll settings, the next session started for `session_prefix` (running sessions keep their names). A workflow default is read when a card is normalized and, for a card without the item, when the option is evaluated ([workflow technical](workflow_spec_technical.md)); cards already normalized keep their ticks.

**Invalid values.** A value outside the stated values, or an unknown key, is reported by `doctor` and `status`; an invalid value takes the default (`no` for a workflow default) and an unknown key is ignored, except an invalid `session_prefix`, which commands refuse with `config_error`.

| Section | Key | Values | Default | Local |
| --- | --- | --- | --- | --- |
| Workflow | `workflow.<item>`, one per fixed-name `Workflow` item (workflow functional §4.3), spaces as `-` | `yes`, `no` | `no` | |
| Tests | `test_command` | shell command, run by `sh -c` in the worktree; empty: no tests | empty | |
| Tests | `test_timeout` | seconds, ≥ 1 | `1800` | |
| Documents | `doc_globs` | Git pathspec globs | `*.md`, `*.txt`, `*.doc`, `*.docx`, `*.pdf`, `docs/**`, `aispecs/**`, `aiplans/**`, `aiknowledge/**` | |
| Documents | `spec_dir` | path relative to the repository root | `aispecs` | |
| Documents | `plan_dir` | path relative to the repository root | `aiplans` | |
| Integration | `push_main` | `yes`, `no` | `no` | yes |
| Integration | `main_moved_retries` | count, ≥ 1 | `5` | |
| Agents | `session_prefix` | letters, digits or `_`, then `-` (agents technical, Prefix) | `kk-` | yes |
| Agents | `idle_ready_minutes` | minutes, ≥ 1: the inactivity time | `10` | |
| Agents | `idle_exit_minutes` | minutes, ≥ 1, or empty: never | empty | yes |
| Agents | `screen_blocked_minutes` | minutes, ≥ 1 | `3` | yes |
| Agents | `ready_settle_seconds` | seconds, ≥ 0 | `10` | yes |
| Agents | `harness_ready_seconds` | seconds, ≥ 1 | `30` | yes |
| Agents | `write_quiet_seconds` | seconds, ≥ 0: typing pause in an attached pane before kankan writes | `20` | yes |
| Agents | `tail_lines` | count, ≥ 5: screen lines read to tell an agent's state | `30` | yes |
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

`init` writes `test_command` and `doc_globs`, and the `workflow.*` keys it asks about, in `config.properties`. `migrate` carries these keys over from a version-1 `config.json` under the same names; `seat_cap`, `qa_poll_seconds`, `qa_prefix_warm`, `qa_prefix_cold`, `list_prefix`, `user_branch`, `integration_branch`, `project_name` and `worktree_root` are not settings of version 2 and are dropped (the branches stay in the project configuration).

## From functional §3

refuses every command except `migrate`, `doctor`, `destroy`, `status` and `--version`, with `config_error`: "board version 1,

converts a version-1 board to version 2, under the project lock:
1. refuses while an agent of the old layout runs or a card is held (`kankan stop --graceful` first),


## From functional §4

### 4. `kankan doctor [--no-fix] [--offline]`

Checks the machine and, inside a clone, the project; fixes what is safe and prints the manual steps for the rest. Exit 0 when no manual step remains, 14 (`needs_action`) otherwise; warnings do not fail.

`kankan` on the login `PATH` (agents also get a private `kankan` wrapper first on their `PATH`),

`--no-fix` changes nothing and asks nothing; `--offline` skips the board.


## From functional §5.1

#### 5.1 `kankan reconcile [--fix]`

With `--fix`, under the project lock and skipping cards a live instance holds, it repairs


## From functional §5.2

Under the project lock, recorded in the audit log:
- `kankan release <card> --force`: releases the card from its instance; the card stays where it is;
- `kankan instance recover <instance> [--kill]`: [agents §7.5](workflowagents_spec_functional.md#75-kankan-instance-recover);
- `kankan resolve <shortLink> [--done]`: [workflow §9.4](workflow_spec_functional.md#94-unresolvable-conflicts);
- `kankan purge-remote [--remote <name>]`: deletes from the remote any `refs/agent-*` published by mistake;
- `kankan claims`: the cards kankan records, with their phase, holder, age, card branch and integration branch.


## From functional §6

Every kankan process of a project needs board data: the dispatcher at every poll, the instances waiting for the user, the setting cards every 20 seconds, every command. kankan reads the board through one **board reader** shared by every kankan process of the project on the machine, which keeps what it read with the time of the read. Every read states how old its data may be: a recent enough copy is used, otherwise Trello is asked and the answer kept for the others.
- **Polls accept old data:** the dispatcher accepts data as old as `poll_seconds` (default 60) for new cards; instances waiting for the user and their cards' comments `wait_poll_seconds` (default 20); setting cards `settings_poll_seconds` (default 20). A reaction to a user's change takes at most about twice the setting.
- **Commands and decisions read live:** every user or agent command, and every step under the project lock that changes Trello or kankan's records (taking a card, a move), reads Trello after the request; never a copy older than kankan's own last change.
- **One request for many pollers:** processes polling the same data at the same time share one Trello request; a live read never waits for another process's request.
- **Comments:** the new comments of every card are found by one board-wide request, so watching many cards costs the same as one; a card quiet for more than a day costs one request of its own at its next poll. Edited or deleted comments are seen when the card's thread is read, as every `kankan task` does; an edited comment is never a new comment.
- **Errors:** when Trello cannot be reached, a read that needs fresher data gets the error; kankan never acts on data older than it asked for.
- **Cache:** kept in `<git common dir>/kankan/board-cache/`, private to the clone; deleting it is harmless, also while agents run.


## From functional §7

### 7. `kankan destroy [--confirm <phrase>]…`

In the clone: the instances' and `blocked-…` worktrees, the `refs/agent-*` refs, kankan's project state (configuration, records, audit log, attachments, board cache, stop record) except its empty lock files, kankan's own `pre-push` hook (only the exact hook kankan installs, in this repository's own hooks folder), `git config kankan.integrationBranch` and kankan's `info/exclude` block are **removed**.

Without a terminal, every needed phrase must be given with `--confirm`, quoted as one argument; there is no `--yes`. Arguments `destroy` cannot parse give `usage_error` with a message that never repeats them.

a symbolic-link agent ref; refs not stored as files; a symbolic link where


## From functional §8

| A question card leaves `Implementation` during a turn | The late `answer` or `handoff` gets `not_owner` and posts nothing. |


## From functional §9

### 9. Command reference

#### 9.1 User commands

| Command | Description |
|---|---|
| `kankan --version` | Prints `kankan <version>` and exits successfully, from any directory. |
| `kankan init <url> [--credentials <file>] [--takeover] [--reauth]` | Project setup ([§2.1](workflowops_spec_functional.md#21-kankan-init)). |
| `kankan migrate` | Converts the board to the current board version ([§3](workflowops_spec_functional.md#3-board-version-and-kankan-migrate)). |
| `kankan up [<phase>=<type>[:<max>][,…] …] [teamreview=<type>,…]` | Saves the agent configuration and starts what the board needs ([agents §7.1](workflowagents_spec_functional.md#71-kankan-up)). |
| `kankan autostart enable` / `disable` | Start at boot with the saved configuration. |
| `kankan stop [--graceful] [--yes]` | Stops every instance and the dispatcher, disables autostart. |
| `kankan start` | Starts again what the last `stop` stopped. |
| `kankan instance recover <instance> [--kill]` | Recovers a stuck instance. |
| `kankan status` | The dispatcher's state; per phase: its types with their running model version and maximum, its instances (state, card, cache), the waiting cards with their reason (`hold`, `no_description`, `invalid_headings`, `integration_label`, `dependency`, `overlaps <shortLink>`, `type <type> busy`, `max reached`, `not verified`, `harness logged out`); the setting cards with their effective values and errors; the logged-out harnesses; the `integration:` branches with their commits ahead of and behind the default integration branch and a warning for any checked-out integration branch; the board version. |
| `kankan claims` | The cards kankan records, with phase, holder, age, card branch and integration branch. |
| `kankan resolve <shortLink> [--done]` | Manual resolution of a blocked merge. |
| `kankan reconcile [--fix]` | [§5.1](workflowops_spec_functional.md#51-kankan-reconcile). |
| `kankan doctor [--no-fix] [--offline]` | [§4](workflowops_spec_functional.md#4-kankan-doctor). |
| `kankan merge-request [<source>] [--into <branch>] [--remote] [--bottom]` | Creates a merge-request card: without `--into`, `Merge branch <source> into <default integration branch>` (source default: the user branch); with `--into <branch>`, `Merge branch <source> into <branch>` labelled `integration:<branch>` (source default: the default integration branch), creating `<branch>` when missing and refusing a branch kankan did not create ([workflow §9.6](workflow_spec_functional.md#96-merge-requests)). |
| `kankan adapter check <instance>\|<file> [--harness <harness>]` | Screen classification. |
| `kankan skill install [--force]`, `kankan skill show <skill>` | [skills §2](workflowskills_spec_functional.md#2-skills). |
| `kankan release <card> --force`, `kankan purge-remote [--remote <name>]` | [§5.2](workflowops_spec_functional.md#52-administration-commands). |
| `kankan destroy [--confirm <phrase>]…` | [§7](workflowops_spec_functional.md#7-kankan-destroy). |

Removed: `kankan agent`, `kankan seat start|stop|remove|recover`, the `qa=` and `<type>=<n>` arguments of `up` and `autostart enable`.

#### 9.2 Agent commands

[skills §5](workflowskills_spec_technical.md).

#### 9.3 Version

The installed version is the single line of `kankan/VERSION`; each commit changing the installed program carries a new version. The board version ([§3](workflowops_spec_functional.md#3-board-version-and-kankan-migrate)) is independent of it.


## From functional §10

2. A second clone's `init` on the same board is refused; with `--takeover` it lists a card held in a phase list by the other clone and asks; declining leaves the board unchanged; after a takeover, the old clone's instances stop at their next cycle and `reconcile --fix` returns the stranded card to the top of `Analysis`.

3. A version-1 board: `kankan up`, `kankan status` and agent commands refuse with "run `kankan migrate`" (`status` reports it); `migrate` refuses while a seat runs; after `stop --graceful` it moves `Backlog` cards in order to `Analysis`, `Q&A` cards to `Analysis` with `question`, cards of `Implemented` lists to `Review`, renames `Question` to `Answer needed`, replaces the setting cards, archives the old lists and writes `board-version: 2`; interrupted after step 3 and run again, it finishes without moving a card twice.

7. Board reader: the dispatcher and three waiting instances read the board about once per `wait_poll_seconds`, not once each; a user's move is seen by a command at once; after kankan moves a card, no poll returns the former list; with the cache deleted, the agents keep working.

12. Repeating a record change after an ambiguous failure recognizes kankan's own change; a conditional change does not modify a record replaced meanwhile; an `integrate` started before `instance recover` or `release --force` does not advance the integration branch.

20. A user attached and typing postpones kankan's writes; a signal carrying an old task ID is ignored; `kankan adapter check` recognizes the states from saved screens and an override in `agents.json` changes the classification.

24. Without a terminal, `destroy` refuses unless every needed phrase is given with `--confirm`; an unquoted phrase gives a `usage_error` whose message does not repeat the arguments.
