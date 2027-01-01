# `kankan release`: the full suite when the work reaches the user branch — functional specification

`kankan release` brings the agents' work into the user branch in one command. It runs the full test suite on the integration branch and, when the suite passes, moves the user branch to the commit that was tested. When the suite fails, it creates a card for the fix. A project can thus let its cards run only focused tests, and run the full suite once, at release.

Changes [workflow F§9.7](workflow_spec_functional.md#97-integration-branch-and-user-branches), [workflow F§4.3](workflow_spec_functional.md#43-card-checklists), [suite warden F§2](suitewarden_spec_functional.md#2-which-test-runs-take-a-ticket), [ops F§2.1](workflowops_spec_functional.md#21-kankan-init), [ops F§2.5](workflowops_spec_functional.md#25-workflow-customization), [ops F§5.2](workflowops_spec_functional.md#52-administration-commands), [ops F§7](workflowops_spec_functional.md#7-kankan-destroy) and [ops F§9.1](workflowops_spec_functional.md#91-user-commands), as listed in [§10](#10-changes-to-the-current-specification).

## 1. Problem and terms

With the full test policy every card runs the project's whole suite at least twice, in implementation and in integration. A user who prefers speed can already turn those runs off, but then nothing runs the full suite before the work reaches the user branch, unless the user remembers to do it by hand.

- The **user branch** is the one recorded by `kankan init`, `main` in the examples.
- The **integration branch** is the project's default one, `kankan-agents` in the examples. The `integration:` branches reach the user branch only through it, as today.
- A **release** is one run of `kankan release`.

## 2. Full suite only at release

The project chooses it with the workflow default that already exists for the item `skip full test suite and kankan verify` ([workflow F§4.3](workflow_spec_functional.md#43-card-checklists)). It is off by default.

- **On:** normalized cards get the item ticked. Their agents run only focused tests unless `skip focused tests` is also ticked, and kankan does not verify them in integration. The user can untick the item on a card that deserves the full suite.
- **Off:** cards run the full suite as today. `kankan release` is still the way to merge their work, and runs the suite once more on the result.

The feature adds no setting of its own for this choice. `kankan init` explains the choice where it asks about this item, and so does the user manual:

> With the next item ticked, cards never run the full suite, only focused tests unless you skip those too: use `kankan release` to run the full suite before their work reaches `main`.

A change of the default applies to the cards normalized afterwards and to the cards without that item, for example those created directly in `Analysis`. Cards that have the item keep their tick.

## 3. `kankan release`

The user runs it in a terminal, in the project. The agents may be running or not, and go on working meanwhile. An agent cannot run it: it is refused.

### 3.1 Checks

These checks come first, in this order. The first that fails ends the command, with nothing changed and no test run:

1. **Another release of the project is running.** The command says so.
2. **Nothing to release:** the integration branch has no commit that the user branch lacks. The command says so and succeeds.
3. **The user branch has commits that the integration branch lacks.** The two must be merged first, and that is a card's work:

   > `main` has 3 commits that `kankan-agents` does not have. Run `kankan merge-request`, let its card reach `Done` (remove its `HOLD` label if it has one), then run `kankan release` again.

4. **The user branch is checked out with uncommitted changes.** The command names the folder and asks to commit or stash them. Files that Git does not track are no obstacle, unless the release brings a file with the same path: the command then names them.
5. **No test command is set** ([§4](#4-the-test-command)).

Since the user branch has no commits of its own, merging it can never conflict, and the tested code is exactly the released code.

The command succeeds only when it moved the user branch or there was nothing to release.

### 3.2 The test run

The suite runs on the commit the integration branch has when the command starts, however long the suite then waits for its turn. It runs in a folder of its own, `release`, beside the agents' worktrees. The user's checkout stays free. The folder is kept from one release to the next, so that what Git ignores there, such as installed packages, is not made again each time. Everything else in it is brought to the commit under test. The user may delete it to start from a clean one: the next release creates it again. When something in it cannot be removed or replaced, such as a file the tests made as another user, the command says so, names the folder and asks to delete it.

- **Preparation.** A new folder has none of the files Git ignores (virtual environment, installed packages). An optional setting, empty by default, gives a command that prepares the folder. It runs there at each release, before the suite asks for its turn, with the same time limit as the suite. When it fails, the release ends with the end of its output: nothing is merged and no card is created, because the code was not tested.
- **The suite** is the project's test command, with the project's time limit (30 minutes by default). With the suite warden on, it waits for its turn like the agents' full runs, and the terminal shows its ticket, its position and the expected end. `kankan suite status` lists it as a release. With the suite warden off, it starts at once.
- **Environment.** Both commands run with the environment of the terminal. They should therefore name what they use in the folder (`.venv/bin/python`), and not depend on a virtual environment activated in the terminal, which belongs to another folder.
- **It always runs**, also when only documentation changed and when the same commit has already passed.
- **Interrupting** the command, closing its terminal (unless the command was started to survive that, for example with `nohup`), or cancelling its ticket with `kankan suite cancel` stops what is running. Nothing is merged and no card is created.

### 3.3 When the suite passes

The user branch moves to exactly the tested commit, as a fast-forward. When it is checked out, its files are updated too. No commit is created, and nothing is pushed. The command lists what it released:

> Released to `main`: 3 cards, commit c246e0c. The full suite passed in 4 min 2 s.
> - Team review can be done by the same harness
> - Optional watch
> - Global pause by harness
>
> Nothing was pushed.

A card integrated more than once is listed and counted once.

Work integrated after the command started is not released. The command then adds: "`kankan-agents` has 1 newer card: run `kankan release` again to release it."

**When the user branch cannot be moved any more**, because it or its checkout changed during the suite, it stays as it is. The command says why and what to do. When a fast-forward is no longer possible, for example after a new commit of the user, it gives the message of the third check of [§3.1](#31-checks). When only the checkout is in the way, it names the changed files to stash and the files Git does not track to move away, both when there are both, and gives the command to run afterwards, `git merge --ff-only --no-overwrite-ignore <tested commit>`, since that commit has passed. That command never replaces a file that Git ignores.

### 3.4 When the suite fails

The user branch does not move. A suite stopped by its time limit counts as failed. The command shows the end of the output and the path of the complete log, which kankan keeps until the next release. It then creates the card of [§5](#5-the-fix-card) and prints its link.

A run that did not reach its end for another reason (a crash of kankan's runner, a ticket that did not run) is not a failure of the tests: the command says what happened, and creates no card.

### 3.5 Releasing without tests

The user can ask for a release without tests. It needs no test command, prepares no folder and makes the other checks. It then moves the user branch at once, and says "The full suite was not run."

## 4. The test command

The usage reserve is ignored when choosing this agent ([usage-reserve F§5](usage-reserve_spec_functional.md#5-what-the-reserve-does)).

Without a test command, `kankan release` stops:

> This project has no test command, so kankan does not know how to run the full suite. Set `test_command` in `kankan.tune/config.local.properties`, or run `kankan release --find-test-command` to have an agent look for it. To release without tests, run `kankan release --skip-tests`.

**Asking an agent.** kankan starts one agent outside the board, with no card. It is an available type of the `Analysis` phase, with the model and effort in force there: installed, logged in and not paused. It reads the project as it is on the integration branch, changes nothing, and has 10 minutes. The terminal then shows its proposal:
- the command that runs the full suite;
- the command that prepares a fresh folder for it ([§3.2](#32-the-test-run)), when one is needed;
- where in the project it found them;
- two warnings: kankan has not tried the commands; and a test command also makes kankan verify, in integration, the cards that do not skip the full suite.

The user accepts the proposal, edits either command or declines. Accepted commands are saved in `kankan.tune/config.local.properties`: they apply at once, only to this clone, and need no commit. The command says that moving the lines to `kankan.tune/config.properties` shares them, and that `kankan release` can now be run. It does not start the release.

- When a test command is already set, kankan shows it and starts no agent.
- When no agent is available, or the agent finds no command or does not answer in time, kankan says so and saves nothing.
- Without a terminal, kankan prints the proposal and saves nothing.

## 5. The fix card

The card is created at the top of `Analysis`, titled "Fix the full test suite at `<commit>`". Its description contains:
- the tested commit, the integration branch, the test command, and how the run ended (exit code or time limit, and duration);
- the end of the test output, shown as text;
- the instructions for its agents:

> The full test suite failed on commit c246e0c of `kankan-agents`, which your card branch contains. Find the failing tests in the attached log and fix the cause. If the suite was stopped by its time limit, find what made it slow or blocked it. Run only the failing tests and, unless the card skips focused tests, those of what you change, until they pass. Do not run the full suite: the user runs `kankan release` again. If the failing tests pass on your branch without any change, tell the user so: the cause may be the release folder or a test that does not always pass.

The complete log is attached. When it cannot be attached, the card says where the log is on the machine. kankan's credentials never appear in the card or in its log.

The card has a `Workflow` checklist with `skip full test suite and kankan verify` ticked. For everything else it follows the project's workflow defaults, and it goes through the workflow like any card. The fix reaches the integration branch, and the user then runs `kankan release` again.

**One fix card at a time.** While the last fix card is still open, a new failure creates no second card: kankan comments on that card with the new commit and the end of the output, and attaches the new log. The comment tells the agent to merge the integration branch into the card branch first when it lacks that commit. kankan remembers the card it created, so its title and list do not matter: it is open until it is in `Done`, archived, deleted or moved to another board. When the item `skip full test suite and kankan verify` is missing from the open card, kankan adds it, ticked. It never changes the tick of an item that is there.

When a part of the card could not be written, the command gives the card's link and says what is missing. One part that fails does not keep the others from being written. When the last fix card cannot be read, the command creates no card and gives the link of that one.

**When the board cannot be reached**, the command says that no card was created and where the log is. When it cannot tell whether the card was created, it says so and names the title to look for. Running `kankan release` again repeats the test and, if it still fails, the attempt.

## 6. `kankan reset`

`kankan reset <card>` frees a stuck card from its agent, also when the agent is still working on the card, and needs no confirmation option. The comment on the card and the hints of `kankan reconcile` give the new name.

`kankan release` followed by a card frees nothing and releases nothing. It answers: "`kankan release` takes no card. To free a stuck card from its agent, run `kankan reset <card>`."

## 7. Decisions

From the user's answers of 2026-12-25:

1. The new command is `kankan release`, and the old one becomes `kankan reset <card>`.
2. The existing workflow default is the option the card asks for ([§2](#2-full-suite-only-at-release)).
3. The suite runs in a folder of its own, with an optional command to prepare it.
4. The suite is not skipped for documentation-only changes or for a commit already tested. A project without a test command can ask an agent for it.
5. kankan completes the merge by itself and never pushes.
6. A user branch with commits of its own is refused at once in favour of `kankan merge-request`. This replaces the merge conflicts the card speaks of: they are resolved on the merge request's card.
7. A failure creates one card in `Analysis`, whose agents run the failing tests and, unless the card skips focused tests, those of what they change, never the full suite.
8. No command of the project runs after the merge.

Choices of this specification, confirmed by its approval:

9. `kankan reset` needs no `--force`, as the user wrote it.
10. The proposed test command is saved for this clone only. In the committed file, it would be an uncommitted change on the user branch, or a commit that makes the next release refuse.
11. The agent that looks for the command works outside the board. The setting made by a card would reach the user branch only with the release that needs it.

## 8. Acceptance tests

1. The integration branch is ahead of `main`, `main` is checked out and clean, and the suite passes: `main` and its files are at the tested commit, no commit was created, nothing was pushed, and the command lists the cards released.
2. The same with another branch checked out: `main` moves, and the checkout does not change.
3. `main` has a commit of its own and the integration branch has new work: the command names `kankan merge-request` and runs no test. After that merge request is integrated, a release passes and `main` moves.
4. The integration branch has nothing that `main` lacks: the command says there is nothing to release and succeeds without running the suite.
5. `main` is checked out with a changed file: the command names the folder and runs no test. With only an untracked file there, the release goes on, unless the release brings a file with that path.
6. A documentation-only change, and a commit whose suite has already passed: the suite runs in both cases.
7. The suite fails: `main` does not move. One card is at the top of `Analysis` with the commit, the end of the output, the instructions and the log, and with `skip full test suite and kankan verify` ticked. The tasks of its agents ask for focused tests unless the card also skips them.
8. The suite fails again while that card is open: it gets a comment and the new log, and no second card appears. After the card is in `Done`, another failure creates a new card.
9. The suite exceeds the time limit: it counts as a failure, and the card says so.
10. The user interrupts the command during the suite: all the processes of the suite end, `main` does not move, no card appears, and the next ticket gets the turn.
11. With the suite warden on and an agent's full run executing, the release waits for its turn, shows its position, and appears in `kankan suite status`. With the suite warden off, the suite starts at once.
12. A card is integrated while the suite waits for its turn or runs: `main` moves to the tested commit only, and the command says that newer work remains.
13. The user commits to `main` while the suite runs: `main` keeps the user's commit, and the command names `kankan merge-request`. With an uncommitted change instead, the command gives the `git merge --ff-only --no-overwrite-ignore` command, which works once the change is stashed, and refuses to replace a file that Git ignores.
14. A file that Git ignores, created by the preparation command, is still in the release folder at the next release. A tracked file changed by the suite is not.
15. The preparation command fails: nothing is merged, no card appears, and its output is shown.
16. Without a test command, the command stops with the message of [§4](#4-the-test-command). A release without tests moves `main` and says that the suite was not run.
17. The user asks for an agent to find the command: the proposal is shown, and what the user accepts is used by the next release without a commit. Declining saves nothing. With every agent type of `Analysis` paused, kankan says so.
18. A second `kankan release` during a first one is refused. An agent that runs it is refused.
19. The board cannot be reached when the suite fails: the command reports the failure, the path of the log and that no card was created.
20. `kankan reset <card>` frees a card held by an instance, as `kankan release <card> --force` did. `kankan release <card>`, with or without `--force`, changes nothing and names `kankan reset`.
21. With the workflow default on, a newly normalized card has `skip full test suite and kankan verify` ticked, and `kankan init` shows the text of [§2](#2-full-suite-only-at-release).

## 9. Out of scope

- Resolving merge conflicts.
- Pushing, tagging, publishing a version, and any other step after the merge, such as a deployment file.
- Running the suite again on its own after a fix, and starting a release from the board.
- Releasing to a branch other than the user branch, or directly from an `integration:` branch.
- Comparing the user branch with `origin`: the user pulls first when others push to it.
- Finding which card broke the suite, and telling a flaky test from a real failure.
- Preventing a merge by hand: `git merge kankan-agents` still works.

## 10. Changes to the current specification

- **[workflow F§9.7](workflow_spec_functional.md#97-integration-branch-and-user-branches) and [F§2](workflow_spec_functional.md#2-scope-and-assumptions):** `kankan release` is the one exception to "kankan never changes the user's branches". Only the user can start it, and it only moves the user branch forward to a commit of the integration branch.
- **[workflow F§4.3](workflow_spec_functional.md#43-card-checklists):** `skip full test suite and kankan verify` refers to `kankan release`.
- **[suite warden F§2](suitewarden_spec_functional.md#2-which-test-runs-take-a-ticket) and [F§12](suitewarden_spec_functional.md#12-out-of-scope):** the full run of a release takes a ticket. It has no card, so none shows 🧪, a comment or `Stop test suite`.
- **[suite warden F§3](suitewarden_spec_functional.md#3-asking-for-a-run):** a release never reuses an earlier result.
- **[ops F§2.1](workflowops_spec_functional.md#21-kankan-init):** the explanation of [§2](#2-full-suite-only-at-release).
- **[ops F§2.5](workflowops_spec_functional.md#25-workflow-customization):** the setting for the preparation command.
- **[ops F§5.1](workflowops_spec_functional.md#51-kankan-reconcile), [F§5.2](workflowops_spec_functional.md#52-administration-commands), [F§9.1](workflowops_spec_functional.md#91-user-commands), [F§10](workflowops_spec_functional.md#10-acceptance-tests) (test 12) and [reconcile-fix F§2](reconcile-fix_spec_functional.md#2-the-remedy-of-an-issue):** `kankan reset`, and `kankan release` with its new meaning.
- **[ops F§7](workflowops_spec_functional.md#7-kankan-destroy):** `kankan destroy` removes the release folder with the agents' worktrees, without asking about files changed in it: only test runs write there.
- **[User manual, section 6](../docs/user-manual.md#6-merging-agent-work):** `kankan release` is the usual way to merge the agents' work. Its command table and configuration reference change too.
