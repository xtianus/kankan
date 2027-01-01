# `kankan release`: the full suite when the work reaches the user branch — technical specification

**Implements:** [`release_spec_functional.md`](release_spec_functional.md) (F below; T is this file).
**Base:** [suite warden T§4–§6](suitewarden_spec_technical.md) (tickets and runner), [workflow T§15](workflow_spec_technical.md#15-integration-branches) (integration branches), [ops T§5.2](workflowops_spec_technical.md) (administration commands), [ops T§7](workflowops_spec_technical.md) (`destroy`), [card-add T§3](card-add_spec_technical.md) (card creation), [inspector T§1](inspector_spec_technical.md) (redaction).

## 1. Overview

`kankan release` is a foreground process of the user. It holds no project lock and writes no card record: the integration branch is only read, and the board is used only for the fix card.

| Module | Holds |
|---|---|
| `kankan/release.py` (new) | the command: lock, checks, folder, preparation, test run, move of the user branch, report |
| `kankan/releasecard.py` (new) | the fix card: state, creation, comment on the open one, log |
| `kankan/releasefind.py` (new) | the agent that looks for the test command |
| `kankan/suitewarden.py` | tickets of kind `release`, owned by a process instead of an instance |
| `kankan/admin.py` | `reset` |

State lives in `<gcd>/kankan/release/` (mode 0700): `lock`, `state.json` (`{"fix_card": {"id", "short", "url", "commit"}}`, or `{}`) and `output.log`, the log of the last failed suite.

## 2. Commands

**Implements F§3, F§4, F§6.**

- `kankan release [--skip-tests | --find-test-command] [--json]`. The two options exclude each other.
- The parser also accepts an optional positional card and `--force`, hidden from the help. Either one gives `usage_error` with the text of F§6, before anything else.
- `kankan reset <card> [--json]`: `admin.reset(project, card)` clears the record's holder, fences and detaches as [ops T§5.2](workflowops_spec_technical.md#52-administration-commands) states. The audit operation is `admin_reset`, and its messages are `ADMIN_RESET*`, `RESET_HELP` and `RECONCILE_REMEDY_RESET`.
- **Who.** `cli._by_agent` is used by `kankan suite` and `kankan release`: an agent or a partner that runs `kankan release` gets `usage_error`.
- **Board gate.** `release` joins `SELF_CHECKING_COMMANDS`: a release that passes needs no board. [§6](#6-the-fix-card) checks the binding and the board version before its writes. `reset` has the ordinary gate.
- **Progress** goes to stderr, the outcome to stdout or the envelope.

| Outcome | Status | `data` |
|---|---|---|
| released | `success` | `released`, `commit`, `cards`, `newer`, `tests` (`passed` or `skipped`), `seconds` |
| nothing to release | `success` | `released: false` |
| a check of F§3.1, a failed preparation, a branch that cannot move, no agent available | `needs_action` | `reason`, plus `commit` when it has passed |
| the suite failed | `needs_action` | `test_failed: true`, `commit`, `log`, `card` or `card_error` |
| the run did not complete, or was interrupted | `needs_action` | `reason` |

- **Interruption.** During the command, `SIGTERM` and `SIGHUP` raise `KeyboardInterrupt`, as Ctrl-C does. A signal of the three that is ignored when the command starts (`nohup`, a background job of a script) stays ignored. Later signals are ignored, so that the ending is completed. `release.run` ends what is running in a `finally` and answers `needs_action`. An interruption while the outcome is recorded in the audit log does not replace the outcome. `releasefind.run`, interrupted, says that nothing was saved only when the local file has no `test_command`; otherwise it asks to check both settings.

## 3. Checks

**Implements F§3.1.** `release.run(project, *, skip_tests)` takes `release/lock` without waiting (`flock`, busy: check 1), then reads both tips once: `tested` (integration branch) and `old` (user branch). `Refusal` carries the message and `reason`.

| Check | Test |
|---|---|
| nothing to release | `is_ancestor(tested, old)` |
| user branch ahead | not `is_ancestor(old, tested)`; the count is `commits_ahead(old, tested)` |
| checkout | `release.checkout_of(repo, user_branch)`: the first folder of `worktrees.branch_checked_out` that exists (a registered worktree whose folder is missing holds no files to update); when there is one, `checkout_obstacle` |
| test command | `test_command` empty, unless `skip_tests` |

`checkout_obstacle(checkout, old, new)` returns up to two obstacles: the changed files of `git status --porcelain --untracked-files=no`, and, without those, the files in the way that Git does not track: the names of `git diff --name-only --no-renames --diff-filter=A -z old new` that exist in the checkout (`os.path.lexists`). Ignored files count: a plain `git merge --ff-only` would replace a user's ignored `.env` without a word. An untracked file where the release needs a folder is in the way too, as are the untracked files of a folder that the release replaces with a file.

A missing branch gives `config_error`, naming `kankan init`.

## 4. The release folder and the test run

**Implements F§3.2, F§3.4.** The order is: folder, preparation, ticket. The ticket records the state of the folder when it is created, and the runner refuses a folder that changed since.

### 4.1 The folder

`release.folder(project, commit) -> Path` prepares `paths.worktree_root / "release"`, beside the instances' worktrees:
- **Missing:** `git worktree add --force --detach`. `--force` takes over the registration of a folder the user deleted, without a `git worktree prune`, which would also drop other worktrees whose folder is missing for the moment. The marker file `kankan-release` in its Git administrative directory marks it as kankan's.
- **Present:** it must be a linked worktree of this repository (`worktrees.registered_linked`) with that marker (`release.managed`), otherwise `needs_action` naming the path. Then `git reset --hard`, `git clean -ffd` (ignored files stay) and `git checkout --detach <commit>`.

A creation that fails removes the folder. A Git command that fails while it prepares or cleans the folder, also for the preparation and for `--find-test-command`, gives `needs_action` with `reason: folder`, the folder's full path and Git's error. These commands run with hooks disabled, as in `teamreview._snapshot`.

`release` is not a valid instance name, so no instance, repair or team review step takes the folder for its own.

### 4.2 Preparation

Before the folder is prepared, a release ends the open ticket of an earlier release that was killed, since the runner's owner check may take ten seconds.

New setting `release_prepare_command` (section `Tests`, text, default empty, not local), described in `messages.TUNE_DESCRIPTIONS`. When it is set, it runs with `bash -c` in the folder, with the limit `test_timeout`, through `integrate.run_command`, which kills the process group in a `finally`, so that an interruption also ends it. A failure or a timeout gives `needs_action` with the output tail. After a success, `git checkout -f --detach <commit>` undoes what the command changed in tracked files, such as a rewritten lock file, or checked out, so that the suite tests exactly the commit.

### 4.3 The ticket

The suite always runs through a runner of [suite warden T§5](suitewarden_spec_technical.md), also with the suite warden off. Logs, time limit, cancellation and the end of leftover processes then have one implementation.

- `suitewarden.create` is split. `_new_ticket(paths, settings, worktree, command, head, tree, kind, owner_fields)` does what does not depend on an agent: `submit.lock`, record, launch, first estimate. `create` calls it with the agent's fields.
- `create_release(project, worktree, command)` calls it with kind `release`; `instance`, `session`, `assignment`, `task_id`, `card` and `short` as `None`; `owner: {boot_id, pid, start}` of the calling process; `notified: false`; and `turn: enabled(project)`.
- `submit`'s reuse of an earlier pass is not used (F§3.2). A release that passed and left the folder clean enters the history like any other run.

| Place in `suitewarden` | Change for kind `release` |
|---|---|
| `_Runner.take_turn` | with `turn: false` (absent means true), no shared ticket and no warning: it writes the running estimate and returns |
| `_Owner.look` | both of its answers (`holds`, `alive`) are whether the owner's process lives (`boot_id`, `procutil.alive`), without opening the project. A dead owner loses the ticket at the next check |
| `end_tickets` | with `instance=None` it skips releases, so that `kankan stop` does not end one; `releases=True` includes them, and only `destroy` passes it |
| `end_orphans` | skips releases, which it would report as an instance named `None` |
| `queue`, `queue_text` | `SUITE_QUEUE_RELEASE`: `` `T-4f2a` (release) `` |

`suitewait.sync_abandoned` needs no change: a release's `board` is empty. `user_cancel` works as it is and gives the state `stopped`.

`release.run_suite` polls `settle(directory)` every second until the ticket is final, and prints `suitewarden.progress_text`, the text of `state_text` without the suggested time. It prints a line when the state or the position changes, when a warning appears, or when the expected end moves by more than a minute. In a `finally`, a ticket still open is ended with `end_ticket(directory, "kankan", …)`, and `mark_notified` is called: before that, the runner's `_retain` could delete a ticket without a log while its result is being read. A mark that cannot be written (an `OSError`, or the ticket's lock busy until its timeout) never replaces the outcome: the ticket then counts as not told, which only delays when the retention of [suite warden T§4](suitewarden_spec_technical.md) deletes it.

| Final state | Outcome |
|---|---|
| `passed` | [§5](#5-moving-the-user-branch). `changed_files` are ignored: only the suite writes in the folder |
| `failed`, `timeout` | `output.log` copied to `release/output.log` (when the copy fails, the ticket's own `output.log` is named instead); its tail and that path go to stderr before the board is asked, and the outcome repeats the failure in short; then [§6](#6-the-fix-card) |
| `stopped`, `cancelled`, `not_run`, `crashed` | `needs_action` with `suitewarden.result_text`, and the path of `runner.log` when a crashed run left no `output.log`; no card |

## 5. Moving the user branch

**Implements F§3.3, F§3.5.** `release.move(project, tested)` reads the user branch again as `now`:

1. `is_ancestor(tested, now)`: the user merged by hand meanwhile. Success.
2. Not `is_ancestor(now, tested)`: the message of the check "user branch ahead".
3. Checked out somewhere: `checkout_obstacle`; without one, `git merge --ff-only --no-overwrite-ignore <tested>` in that checkout, with `SIGINT`, `SIGTERM` and `SIGHUP` blocked, for Git too: an interruption waits for the end of the merge, which would otherwise leave a part of the new files in the checkout. The repository's own Git hooks run, as in a merge by hand (Git LFS relies on `post-merge`). An obstacle, or a refusal by Git (its text is included), gives `needs_action` with the merge command to run afterwards, which has `--no-overwrite-ignore` too. Every obstacle is told: after a stash for changed files, after moving the named files away for files Git does not track.
4. Not checked out: `git update-ref refs/heads/<user> <tested> <now>`. A failed compare-and-swap repeats from the top, once. When the branch had not moved, Git's error is given instead.

`release.cards_between(repo, old, new)` lists the first-parent commits of `old..new` that have a `Kankan-Card` trailer, oldest first, with their subjects. A card with several merges is one entry, that of its last merge. It gives the cards released (`old..tested`) and the count of newer ones (`tested..` the integration branch's tip now). When a release holds no card, the report gives only the commit.

The audit log records `release` with `commit`, `old`, `tests` and `outcome`, for failures too. A record that cannot be written never replaces the outcome.

## 6. The fix card

**Implements F§5.** `releasecard.report(project, failure) -> Reported`; `failure` holds the commit, the branch, the command, the state, the exit code, the seconds and the log's path. A `KankanError` never hides the test failure: it becomes `card_error` in the answer. So does an interruption, which `report` handles by what was being written: before the creation request, no card was created; during it, the "uncertain" text of F§5; afterwards, or with an open card, `card` and its link, with what may be missing. A card whose creation is certain is in `state.json` also after an interruption. A comment refused on the open card is one more missing part: the item and the log are still attempted. When the open card cannot be read, the text gives the `url` of `state.json`.

1. **Text.** `inspector.redact` is split: `redact_values(text, secrets)` removes terminal controls and the known credential values, and `redact` goes on with its patterns. The log and the tail use only `redact_values` with `inspector.known_secrets(project)`, because the patterns would delete ordinary lines of a test log. The tail is the last 4,000 characters, in a fence longer than any run of backticks in it, so that `cardsections` reads no heading in it.
2. **Binding.** A live snapshot and `check_registry`.
3. **Open card.** `state.json` names a card, and a live read finds it on the project's board, not closed and not in `Done`: `comment_once` with the operation `release-<ticket>` (the text through `agentcmds.fit`), then `ensure_items` as in point 4, which leaves an item already there as it is, then the log is uploaded. Any other answer than a card or its absence is an error, never a second card.
4. **New card.** `cardadd.add` into `cfg.lists["analysis"]` at `top`. Its answer goes to `state.json` at once. Then `checklists.ensure_items` with `(integrate.SKIP_FULL, True)`, then the upload. `checklists.option` gives the defaults for the items the card lacks, so no other item is added. `needs_reconciliation` of `cardadd` gives the "uncertain" text of F§5.
5. **Log.** `upload_attachment` of the redacted log as `full-suite-<short commit>.log`, `text/plain`, with `op_started`. On failure, `comment_once` gives the path of `release/output.log`.

A failure of the items (the text names the item to tick) or of the upload is reported with the card's link, and nothing is undone.

**The description** has the facts and the tail first, then the instructions of F§5 under a last heading `## agent: all`. They thus reach every agent as `card_instructions` ([workflow F§11](workflow_spec_functional.md#11-card-instructions)), and they repeat the commit and the branch, since that text is delivered apart from `desc`. With the ticked item, `integrate.policy` gives a source change `focused`, or `none` when `skip focused tests` is also in force, for example from the workflow default, and never requires verification: no change is needed there. The instructions ask for the failing tests in both cases, and for the tests of what the agent changes only when the card does not skip focused tests.

**The comment** has the same facts and tail. It says to merge the integration branch into the card branch first when `git merge-base --is-ancestor <commit> HEAD` fails.

## 7. Finding the test command

`kankan release` ignores the usage reserve: `teamreview.facts` is read with `reserve=False` ([usage-reserve T§7](usage-reserve_spec_technical.md#7-teammates-and-partners)).

**Implements F§4.** `releasefind.run(project, ask, say)`, under `release/lock`:

1. With a `test_command`, print it and succeed.
2. **Agent type.** `teamreview.unavailable(project, agent_type, facts) -> Optional[str]`, the filter of `teamreview.teammates`, gives each reason (paused, cost, no command, not installed, logged out, limit, rejected model). `facts` holds what is read once (limits, logged-out and paused harnesses), the key of the setting card for `cost_refused`, and whether a prompt file is used, which `releasefind` always does. `releasefind` takes the first type without a reason among `boardsettings.phase_types(project, "analysis")`, by name. When there is none, it answers `needs_action` with the reasons.
3. **Run.** The type's `teamreview` command template, which is read-only where the harness allows it, through `teamreview-run.sh`, in the release folder at the integration tip, with `integrate.run_command` and 600 seconds. That function gets a parameter for the length of the output it returns, here 64,000 characters: the 4,000 of a test tail could cut the answer. Afterwards the folder is reset as in [§4.1](#41-the-folder), whatever the agent did there.
4. **Answer.** The prompt asks for a last JSON object with `test_command`, `prepare_command` (text or null) and `where`. The parser takes the last object of the output that has the key `test_command`; the example in the prompt is not valid JSON, so an echoed prompt never matches. A command must be one line without control characters, at most 1,000 characters. An answer that is missing or invalid, or a null `test_command`, saves nothing. A failed run is explained with `adapters.partner_failure` when it recognizes a limit or a logout.
5. **Questions.** On a terminal, after the proposal and the two warnings, `init.Asker` asks for each command with the proposal as its default (`-` for none), then `[y/N]` to save. `tune.write_value` writes `test_command` and, when given, `release_prepare_command` to `config.local.properties`. Without a terminal or with `--json`, the proposal is the answer.

The agent reads repository content, so its commands are only a proposal: nothing runs them before the user has seen and accepted them.

## 8. Setup and `destroy`

- **`init`** (F§2): `ask_workflow_defaults` prints `INIT_SKIP_FULL_HINT`, with the user branch's name, before the question of `integrate.SKIP_FULL`.
- **`destroy`** (F§10): `_target_name` accepts `release` when the marker of [§4.1](#41-the-folder) is there. Such a `Worktree` gets `disposable=True`: it is not inspected for work at risk and is removed with `--force`. A held `release/lock` counts as something running, so `destroy` refuses. Before removing the state, `end_tickets(..., releases=True)`.

## 9. Error handling

| Case | Behaviour |
|---|---|
| The release process is killed | the runner's owner check ends the ticket. The lock is free, and the next release resets the folder |
| kankan stops between creating the card and writing `state.json` | the next failure creates a second card. Accepted |
| The user deletes `state.json` or runs `destroy` and `init` | the same |
| The user deleted the folder | `worktree add --force` in [§4.1](#41-the-folder) |
| An analyst takes the fix card before the log is attached | the log arrives within seconds, and `kankan task` lists attachments at each reading. Accepted |

## 10. Test strategy

Offline tests with the fake Trello server, real Git repositories and real runners, with `test_command` set to short shell commands.

| File | Covers |
|---|---|
| `tests/test_release.py` (new) | F§8 tests 1–6 and 12–16: checks and their order, both ways of moving the branch, obstacles before and after the suite (also an ignored file, and the new path of a renamed one), ignored and tracked files of the folder, preparation (also one that changes a tracked file), no commit and no push. Second release, agent, outcome table |
| `tests/test_release_suite.py` (new) | F§8 tests 9–11: time limit, interruption by each signal with no process left, a killed release process, turn behind an agent's ticket, warden off, `suite status`, `suite cancel`. `kankan stop` and `reconcile --fix` leave a running release alone |
| `tests/test_release_card.py` (new) | F§8 tests 7, 8 and 19: description, tick, task without verification (`focused`, or `none` when the workflow default skips focused tests), `card_instructions`, a tail with fences and agent headings, redaction of credential values while a line `token: x` stays, upload failure, uncertain creation, the open card in each list, done, archived and deleted |
| `tests/test_release_find.py` (new) | F§8 test 17, with fake harnesses: proposal, edit, decline, no terminal, null, malformed and multi-line answers, echoed prompt, timeout, no type available, a changed folder reset |
| `tests/test_admin.py`, `test_reconcile.py`, `test_fencing.py`, `test_limit_reassign.py`, `test_board_version.py` | `reset` in place of `release_force`; F§8 test 20 |
| `tests/test_suitewarden.py`, `test_suite_runner.py`, `test_integrate.py`, `test_inspector*.py`, team review tests | behaviour unchanged after the splits |
| `tests/test_init.py`, `tests/test_destroy_local.py`, `tests/test_destroy_run.py` | F§8 test 21; the folder removed without a question, the refusal during a release |
| `tests/test_acceptance_index.py` | the scenarios of F§8 |

## 11. Changes to the current specification

- [ops T§2.5](workflowops_spec_technical.md): the key `release_prepare_command`. [ops T§5.2 and T§9](workflowops_spec_technical.md): `reset`, `release`.
- [suite warden T§4–§6](suitewarden_spec_technical.md): the kind `release`, the fields `owner` and `turn`.
- [reconcile-fix T](reconcile-fix_spec_technical.md): the remedy's command.
- [`kanban_requirements.md`](kanban_requirements.md): `kankan release` among the users of card creation, checklists, comments and uploads. No new endpoint.
- `docs/user-manual.md` (sections 6 and 9.3, the command table and the configuration reference), `docs/developer-manual.md` where it names the modules, `aiknowledge/architecture.md` and `aiknowledge/workflow.md`.
- `kankan/VERSION` is incremented.
