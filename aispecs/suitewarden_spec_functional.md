# Suite warden: full test runs one at a time — functional specification

The **suite warden** is the part of kankan that runs full test suites one at a time, in the order they were asked for. An agent that needs a full run asks for it, gets a **ticket** at once, ends its turn, and is told the result when the run is over. The user can choose who takes turns together, or turn the suite warden off ([§7](#7-who-takes-turns-with-whom)).

It changes [test-runs F§2](test-runs_spec_functional.md#2-tests-in-each-phase), [partner-tests F§1–F§5](partner-tests_spec_functional.md#1-scope-and-decisions), [background-work F§2](background-work_spec_functional.md#2-what-the-agent-does), [agents F§5.2](workflowagents_spec_functional.md#52-states), [agents F§5.6](workflowagents_spec_functional.md#56-the-agents-terminal), [agents F§6](workflowagents_spec_functional.md#6-capacity-and-dispatch), [workflow F§4.3](workflow_spec_functional.md#43-card-checklists), [workflow F§4.6](workflow_spec_functional.md#46-card-title-prefix), [workflow F§9.1](workflow_spec_functional.md#91-steps-and-guarantees), [workflow F§12](workflow_spec_functional.md#12-hold), [agents F§7.3](workflowagents_spec_functional.md#73-kankan-stop), [ops F§2.1](workflowops_spec_functional.md#21-kankan-init), [ops F§2.5](workflowops_spec_functional.md#25-workflow-customization) and [ops F§4](workflowops_spec_functional.md#4-kankan-doctor), as listed in [§13](#13-changes-to-the-current-specification).

## 1. Problem and terms

Agents of one machine often run a project's full test suite at the same time. A suite that uses every core gains nothing from overlapping: each run takes about as long as all of them together, and tests with real time limits can fail only because of the load. kankan's own suite uses about 98% of 8 cores and takes 4 minutes alone.

- A **full run** is one execution of a project's whole test suite. The suite itself stays parallel.
- A **ticket** is one request for a full run, named like `T-4f2a`.
- The **turn** is the right to execute a full run. One ticket has it at a time.
- A **participant** is anything that takes turns with the others: a project of one system user, on one machine or in one container.
- The **turn folder** is the folder through which participants take turns ([§7](#7-who-takes-turns-with-whom)).

## 2. Which test runs take a ticket

This section and the following ones describe kankan with the suite warden on, which is the default. With the suite warden off, every test run is made as it is today ([§7.1](#71-the-two-settings)).

| Test run | Takes a ticket |
|---|---|
| Full run of an implementer, a plain merge included | yes |
| Full run of an integrator, in a project without a test command | yes |
| kankan's verification of the tip in integration | yes |
| Full run of a reviewer, which only a card instruction can ask for | yes |
| Single files, single tests and focused tests, in any phase | no |
| Documentation-only cards, merges that change no file, cards that skip the tests | no run, no ticket |

**Partners.** A full run is no longer given to a partner. The agent that needs it asks the suite warden itself. A partner waiting in the queue would spend its own time limit there, and would keep its lead at work instead of freeing its place ([§6](#6-other-cards-meanwhile)). Partners still make every other test run, and the agent may give a partner the log of a failed full run to read, or the failing tests to run on their own. The `Partner outcome:` note counts these runs apart: `test runs: <p> by partners, <w> by the suite warden, <s> taken over`.

**Team review.** Teammates never run the full suite. They run no tests when the card skips focused tests. Otherwise, on a card whose policy is the full suite, they may run focused tests.

The full run of `kankan release` takes a ticket too: it has no card, so none shows 🧪, a comment or `Stop test suite` ([release F§3.2](release_spec_functional.md)).

A person who starts a suite in a terminal, a question agent and an analyst do not take turns ([§12](#12-out-of-scope)).

## 3. Asking for a run

The agent asks for a full run of the current state of its worktree, with the project's test command, or with the command the project documents when no test command is set. It gets an answer at once:
- the ticket;
- its position: 1 when no run is ahead of it, 2 when one is, and so on, counting the runs of every participant, the one executing included;
- the estimated wait until its run starts, and the estimated time its run ends ([§4](#4-the-estimate));
- a suggested time to wait for the result: one and a half times the estimated time until its run ends, however short that is. A suite expected to end in 30 seconds gives 45 seconds.

The run starts by itself when its turn comes. The agent has nothing to do then, so an agent that is slow, out of quota or waiting for a login holds up nobody.

**What is tested.** The run uses the agent's worktree, with the commit and the uncommitted changes it had when the ticket was given. The agent leaves the worktree unchanged until the run is over.
- When the worktree changed while the ticket waited, the suite does not run: the ticket ends with "not run: the worktree changed", and the agent asks again when its work is ready.
- When the worktree changed during the run, the result names the changed files and does not count as a test of the requested state. Files the repository ignores are left aside in both cases.

**One ticket per worktree.** A new request from the same worktree replaces its ticket that is still waiting, and takes its place at the end of the queue. While the worktree's run is executing, a new request is refused: the agent waits for the run or cancels it first.

**A result that already exists.** When the same commit, with nothing uncommitted, passed the same command in this clone of the project in the last 24 hours, the agent gets that result at once, with the time of that run and its log, and no run starts. The agent can insist on a new run. Failed runs are never reused, and neither is any earlier run for kankan's own verification or for a release ([release F§3.2](release_spec_functional.md)), which always execute.

**Time limit.** The project's time limit for a test run (30 minutes by default) counts from the moment the suite starts. Time in the queue never counts towards it, nor towards the limit on a partner's attempt.

## 4. The estimate

- The expected duration of a run is the median of the latest 10 complete runs of the same command in the same project, whether they passed or failed. When there are fewer than 10, it is the median of those there are. Runs that were cancelled or stopped by the time limit are left out.
- The estimated wait is the time left of the run executing now plus the expected duration of each run waiting ahead. The runs of other participants count with the durations those participants expect.
- A ticket whose participant has ended leaves the queue at once: it counts neither in the position nor in the estimate. A ticket written by a newer kankan that this one cannot read counts as a run without a history.
- **Without a history**, a run is expected to last 30 seconds, and the answer says so: "no earlier run is known: 30 seconds assumed". This holds for the ticket's own run and for each run ahead of it. The first complete run replaces the assumption.
- **A run that lasts longer than expected** is then expected to last one and a half times what it has lasted so far, and the answer says that it is taking longer than expected. The estimate thus grows with the delay. When the first run of a project really takes 30 minutes, the agent that waits for it checks its ticket a few times, less and less often, and not every few seconds.

Estimates are given again each time someone asks for the ticket's state.

## 5. Waiting for the result

After it gets a ticket, the agent tells kankan how long it is going to wait (the suggested time, unless it chooses another) and ends its turn. kankan writes to it when one of these happens:

| Event | What the agent is told |
|---|---|
| The run ended | passed or failed, the exit code, the duration, the path of the log, and any files that changed during the run |
| The run did not happen, or was stopped | the reason: the worktree changed, the time limit, the user stopped it ([§5.3](#53-stopping-the-test-suite)), a crash of the runner |
| The time to wait is over | the ticket's state and new estimates, and that it must **check the ticket again**, never ask for another run |

After the time to wait is over the ticket keeps its place. The agent waits again, or cancels the ticket if it no longer needs the run.

The agent can also ask for a ticket's state at any time, and cancel its ticket, whether it is waiting or executing. The log can be read while the suite runs. kankan keeps the logs of each project's latest 20 runs.

**An agent that forgets to wait.** When an agent ends its turn with a ticket still open and without telling kankan, kankan waits on its behalf with the suggested time. The card does not get the `Error` label "agent stopped without a signal".

**kankan's verification** follows the same path. The integrator asks kankan to verify the tip, ends its turn, and is told when the run is over. It then asks for the verification's outcome: a pass allows the merge, and a failure sends the card back, unless the test command could not run, as [workflow F§6.7](workflow_spec_functional.md#67-integration) says. When the integration branch has moved by the time the verification's turn comes, the suite does not run, since its result could not be used: the integrator is told to synchronize again. The guarantee is unchanged: when verification is required, only a tip on which kankan saw the test command pass is merged.

### 5.1 The new state

While an agent waits for a ticket its instance is **`waitingtests`**. It is not `waitinguser`, because nobody has to answer:
- the card has the title icon 🧪, and gets no label;
- the card has the item `Stop test suite` in its `User Commands` checklist ([§5.3](#53-stopping-the-test-suite));
- `kankan status` shows the instance as `waitingtests` with its ticket, position and expected end;
- a user's comment does not end the wait. It is delivered when the instance next waits for the user, like a comment made while the agent works;
- if the user attaches to the terminal and gives the agent something to do, the instance is `working` for that turn, and `waitingtests` again afterwards if the ticket is still open;
- the inactivity time does not run.

`HOLD` or a move of the card cancels the ticket, also when its run is executing. The card is then given back at once when nothing is uncommitted; otherwise the agent is asked to commit its work first, as today.

### 5.2 The comment on the card

When the agent starts to wait, the card gets one comment:

> kankan: full test run `T-4f2a` is in the queue at position 2, expected to start about 14:20 and to end about 14:24. impl-claude-1 waits for the result until 14:45.

Without a history for one of the runs, the times are followed by "(no earlier run is known: 30 seconds assumed)". A run of kankan's verification is called "kankan's verification run".

There is one comment per ticket, and kankan **edits** it so that it is always true: a renewed wait changes the times in it, and the end of the ticket replaces its text with one of these:

> kankan: full test run `T-4f2a` passed at 14:26, after 4 min 2 s.
>
> kankan: full test run `T-4f2a` failed at 14:26 with exit code 1, after 4 min 2 s.
>
> kankan: full test run `T-4f2a` was stopped at 14:50 by its time limit of 30 minutes.
>
> kankan: full test run `T-4f2a` did not run: `<reason>`.
>
> kankan: full test run `T-4f2a` was stopped by the user at 14:22.
>
> kankan: full test run `T-4f2a` was cancelled.

When Trello cannot be reached, kankan edits the comment as soon as it can; until then it shows its last text. A comment the user deleted is not written again.

### 5.3 Stopping the test suite

Just before an instance becomes `waitingtests`, kankan adds the unticked item **`Stop test suite`** to the card's `User Commands` checklist. It is there for every wait, kankan's verification included.

**When the user ticks it**, kankan acts within one poll of the board, like for any other item:
- a suite that is executing is stopped by force, with all the processes it started, and the next ticket gets the turn;
- a ticket still in the queue is cancelled, and its suite does not start;
- the agent resumes at once. It is told that the user stopped the run, and gets the path of the log written so far, if any.

**When the agent resumes, kankan deletes the item**, whatever made it resume: the tick, the end of the run, the end of the time to wait, or the user working in its terminal. When the agent waits again, the item is added again, unticked. kankan also deletes it when the instance gives the card back or loses it.

**What the agent does next.** A stopped run is neither a pass nor a failure: it does not count as a test failure of the card, and the card stays with the agent. The agent does not ask again for the same run on its own. It reads the log, and when that shows something to fix, it fixes it and asks for a run of the new state. Otherwise it asks the user whether to run the suite again or to go on without it. In integration, where agents cannot ask questions, it reports that the user stopped the run, and the card gets `Error`. A tip that needs kankan's verification is still not merged without a pass: the user has the suite run again, or ticks an option of the `Workflow` checklist that skips it.

- When the run ends before kankan sees the tick, its result counts and the tick has no effect.
- An item left on the card from an earlier wait, for example because Trello could not be reached, never stops a later run: kankan replaces it with an unticked one.
- When Trello cannot be reached as the wait begins, the agent waits all the same, and the item is added as soon as possible.
- When the user deletes the item, it is not added again during that wait.

`kankan suite cancel`, run by the user in a terminal, has the same effect as the tick.

## 6. Other cards meanwhile

An instance that waits for its test run does not hold back the other cards of its phase. It is treated as an instance waiting for the user is treated in [agents F§6](workflowagents_spec_functional.md#6-capacity-and-dispatch):
- it does not count as `working`, so another instance of the same type may take a waiting card;
- it still counts against the maximum of its type, which therefore stays the limit on how many agents, and how many test requests, there can be at once;
- it goes on with its card as soon as its result arrives, even when another instance of its type is working by then. Two instances of a type may thus work at once for a while.

**Short waits.** Starting another agent does not repay a short wait. While the ticket is expected to end within a configurable time (5 minutes by default), the instance counts as `working`. kankan judges this with the current estimate, each time it looks for an agent for a waiting card, so a run that is delayed can free the place later. An agent already started is not affected. A run without a history counts as working at first, since 30 seconds are assumed. If it goes on, its estimate grows ([§4](#4-the-estimate)), and it frees the place after about 10 minutes.

**Integration is excepted.** An integrator that waits for a test run always counts as `working`. A second integrator would synchronize and test its card without the first one's work, and whichever merges first would make the other's full run useless.

## 7. Who takes turns with whom

### 7.1 The two settings

| Setting | Default | Meaning |
|---|---|---|
| suite warden on or off | on | off: agents and partners run the tests as they do today |
| turn folder | `~/.config/kankan/suitewarden`, in the user's home | the projects that use the same turn folder take turns with each other |

**The turn folder alone decides who takes turns together.** With the default folder, they are all the projects of the system user, on this machine or in this container: kankan creates the folder, and nothing has to be configured. With a folder that several system users or containers can reach, they are all the projects of the machine that name it ([§7.2](#72-a-shared-turn-folder)). kankan behaves the same in both cases.

**With the suite warden off**, everything is as before it existed: full runs go to partners where the card's workflow says so, kankan's verification runs at once, and there are no tickets, no `waitingtests`, no comment and no `Stop test suite` item. These runs take no turn, so they can overlap those of other projects. A request for a ticket is refused with "the suite warden is off", and `kankan suite status` says the same.

**Where they are set.** Both are settings like the others ([ops F§2.5](workflowops_spec_functional.md#25-workflow-customization)). They are in `kankan.tune/config.properties`, which the user commits, and `kankan.tune/config.local.properties` overrides them for one clone, for example where the shared folder has another path or is not mounted. The user may edit both files at any time, also while agents run. A change applies to the runs asked for afterwards; tickets already given keep the turn folder they have. The folder is a full path, or a path that starts with `~/`. An invalid value counts as the default, and `kankan doctor` reports it.

**Projects with different choices.** Two projects of the same user can use different turn folders, or one of them can have the suite warden off. They then do not take turns with each other, and their suites can overlap. This is accepted. `kankan doctor` always shows the choice in force, so that the user can compare the projects ([§7.3](#73-what-participants-see-and-the-checks)).

**`kankan init` asks for both**, after the project's test command:

> Full test suites compete for the same cores. The suite warden runs them one at a time, among all the projects that use the same turn folder. Without it, agents and partners run the tests whenever they need them, and suites can overlap.
>
> Use the suite warden? [Y/n]

With yes, it then asks:

> The default turn folder is used by all your projects on this machine or container. To take turns also with other system users or containers of this machine, give a folder on a local disk that all of them can write.
>
> Turn folder [~/.config/kankan/suitewarden]:

Both questions offer the project's values in force, and accepting them changes nothing. The answers are saved in `kankan.tune/config.properties`, or in `kankan.tune/config.local.properties` when that file already sets the value, since it would win over the other. A folder that is neither a full path nor starts with `~/` is asked again. When a folder other than the default one does not exist or cannot be used, `init` saves the answer all the same, says what is wrong, prints the commands that prepare the folder and goes on. Without a terminal it asks nothing and keeps the values in force. A project set up before the suite warden existed has it on, with the default folder, until the user changes that.

### 7.2 A shared turn folder

A shared folder is for several containers of one host, or several users of one machine, that compete for the same cores. kankan never checks whether it runs in a container, nor who else uses the folder. The user manual explains how to prepare it:
- it is on a local disk of the host, mounted in every container, not on a network filesystem;
- every participant can create files in it, also when the containers give their users different IDs;
- each project names the folder in its settings. One that does not, or whose kankan has no suite warden yet, does not take turns with the others.

kankan creates only the default folder, never one that the user named: a folder that is missing because its disk is not mounted would otherwise be replaced silently by a private one.

### 7.3 What participants see, and the checks

**What is shared.** The turn folder holds only what is needed for the order and the estimate. It never holds a command, a path or the name of a project or card, and nothing found there is ever executed. Each participant runs only its own project's suite. Tickets of other participants appear in the queue as "another participant". Participants with different versions of kankan respect each other's turns.

**`kankan doctor`** always reports the suite warden of the project, also when nothing is wrong: whether it is on, the turn folder, the longest turn ([§9](#9-when-turns-cannot-be-taken)), and which file sets the first two. For example:

> suite warden: on (default), turn folder `~/.config/kankan/suitewarden` (default), longest turn 2 hours. It takes turns with the projects that use the same folder.
>
> suite warden: on (default), turn folder `/data/exchange/kankan-suite` (set in `kankan.tune/config.local.properties`), longest turn 2 hours. It takes turns with the projects that use the same folder.
>
> suite warden: off (set in `kankan.tune/config.properties`). Test runs can overlap those of other projects.

With the suite warden on, it also checks the turn folder: that it exists, that it can be written, and that a lock on it holds. It warns when the folder is on a network filesystem. For a missing folder that the user named, it prints the commands that create it.

**`kankan suite status`**, run by the user in a project, shows the queue: each ticket's position, state, expected end and, for this project's tickets, the card and instance, with any warning of [§9](#9-when-turns-cannot-be-taken). The user can stop a ticket of the project with `kankan suite cancel` ([§5.3](#53-stopping-the-test-suite)).

## 8. Tickets nobody waits for, and crashes

- **The instance ended.** The ticket of an instance that died, was stopped at once, or whose agent kankan restarted, is cancelled, also when its run is executing. The card stays with the instance as today; the resumed agent finds no result and asks for a new run when it needs one.
- **The card was lost.** The same happens to the ticket of an instance that no longer holds the card.
- **A usage limit** does not end a ticket: its run goes on, and the agent reads the result when it resumes. When the card is reassigned to another agent, the ticket is cancelled.
- **A graceful `kankan stop`** lets a `waitingtests` instance get its result and finish its task, like a working one. While the command waits, it shows the instance's ticket and expected end, so the user can choose to stop at once instead.
- **The holder of the turn is killed, or its container is stopped:** the next ticket starts by itself, with no cleanup by the user.
- **A restart of the machine** leaves no turn taken. Tickets from before it are gone.
- **A run whose runner crashed** ends with "did not run to its end", and kankan stops the test processes it left behind, as soon as a kankan of the same user runs on that machine or in that container. Until then they may slow down the next run.

## 9. When turns cannot be taken

The queue must never prevent tests from running.
- **Folder missing or unusable.** The run starts at once without a turn. If the folder becomes unusable while a ticket waits, the run starts after one minute without access.
- **A turn kept too long.** A participant that keeps the turn 5 minutes beyond the time limit it announced, or beyond a configurable longest turn (2 hours by default), is passed over: the next ticket starts although the turn was not given back.
- **A turn not taken.** When the turn is free and the first ticket does not take it for one minute, for example because its container is suspended, the next ticket goes ahead.

Each time, the answer to the agent, the comment on the card and `kankan suite status` carry a warning such as:

> kankan: warning: this run did not wait for its turn: the turn folder `/data/exchange/kankan-suite` cannot be used (it does not exist). Other suites may run at the same time.

## 10. Decisions

The card asked to settle these points. The user's approval of this specification confirms them.

1. **The agent's own worktree, not a separate checkout.** A fresh checkout lacks what the suite needs and Git ignores (virtual environments, installed packages, build outputs). A changed worktree is detected and refused instead.
2. **Full runs leave the partners** ([§2](#2-which-test-runs-take-a-ticket)): the lead asks for them, so that its wait can end its turn and free its place.
3. **A state of its own**, `waitingtests`, rather than `waitinguser` ([§5.1](#51-the-new-state)).
4. **The wait ends the agent's turn.** The agent's prompt cache may be cold when the result arrives; this is accepted.
5. **One edited comment per ticket**, so that no comment about a past wait remains.
6. **Without a history, 30 seconds are assumed**, and the suggested time has no minimum, since the suite of a small project may last 30 seconds (the user's comment of 2026-12-23). A run that lasts longer than expected makes its estimate grow, so that a wrong assumption does not wake the agent again and again ([§4](#4-the-estimate)).
7. **On or off, and a turn folder; asked by `kankan init`** (the user's comments of 2026-12-23). The types "system user" and "machine", asked for first, are not needed: they behave the same, and only the folder tells them apart. Both settings belong to the project, in `kankan.tune`. Projects of a user can therefore choose differently and overlap, which is accepted; `kankan doctor` always reports the choice.
8. **An ended instance loses its ticket, also when its suite is executing.** The card asks it for waiting tickets. An executing suite is stopped too, because the resumed agent starts a new conversation and may change the worktree under test.
9. **A passed run of the same commit is reused** ([§3](#3-asking-for-a-run)), the optional point of the card, but never for kankan's verification.
10. **Integration keeps one agent at work per type** while it waits ([§6](#6-other-cards-meanwhile)), an exception to the card's proposal.
11. **Not chosen:** a lock in the test suite itself. It would serialize only one project and could give no position, estimate or result.
12. **`Stop test suite` on the card** (the user's comment of 2026-12-23). It also cancels a ticket still in the queue, and the agent does not repeat the stopped run on its own, which would undo the user's command ([§5.3](#53-stopping-the-test-suite)).

## 11. Acceptance tests

1. On a machine without containers and with nothing configured, two agents of the same user, in the same project, ask for a full run at the same moment: both get a ticket at once, and the runs execute one after the other.
2. The same with agents in two different projects of the user.
3. Two participants that do not see each other's processes share a turn folder, and ask for three runs in turn: the runs execute one after the other in the order of the tickets, and each position and estimate counts the other participant's runs.
4. The holder of the turn is killed, or its container is stopped, while its suite runs: the next ticket starts without manual cleanup.
5. The shared folder is missing, cannot be written, or disappears while a ticket waits: the runs go on, each with the warning in the answer, the card's comment and `kankan suite status`.
6. A participant keeps the turn beyond its limit: the next ticket starts with a warning. A first ticket that does not take a free turn is passed over after a minute.
7. An agent gets a ticket, waits and ends its turn. The card shows 🧪, the unticked item `Stop test suite` and one comment with position, expected end and the time until which it waits. When the run ends, the agent is told the result and the log, the comment says how the run ended, and the item is gone.
8. The time to wait ends before the run: the agent is told to check the ticket again; it waits again; the ticket keeps its position, and the same comment shows the new times.
9. The agent cancels a waiting ticket, and another one while its run executes: the suite does not start or stops, the comment says so, and the next ticket gets the turn.
10. An agent ends its turn with an open ticket without telling kankan that it waits: it becomes `waitingtests`, and its card gets no `Error`.
11. The worktree changes while the ticket waits: the suite does not run and the agent is told why. It changes during the run: the result names the files.
12. A second request from the same worktree replaces the waiting ticket; it is refused while the first one's run executes.
13. An instance waits for a run expected to end in 12 minutes while another card waits for its type: a second instance of the type starts on it, within the maximum. With 3 minutes expected, with the maximum reached, or in integration, none starts. The first instance goes on with its card when the result arrives, although the second is working.
14. A user's comment on the card of a `waitingtests` instance does not end the wait, and reaches the agent when it next waits for the user.
15. `HOLD` on the card of a `waitingtests` instance: the ticket is cancelled and the card is given back. An immediate `kankan stop`, a crash of the instance and a reassignment cancel the ticket too; a usage limit and a graceful stop do not.
16. A ticket waits longer than the project's test time limit and the inactivity time: its run still gets the whole time limit, and the card gets no `Error`.
17. With a test command, kankan's verification waits for its turn; a pass lets the integrator merge that tip, a failure sends the card back with `kankan: tests failed (1/3)`, and a tip without a passing verification is not merged. When the integration branch moves while the verification waits in the queue, the suite does not run and the integrator synchronizes again.
18. In a project without any recorded run and with an empty queue, the answer says that 30 seconds are assumed and suggests waiting 45 seconds. After one complete run of 20 seconds, it expects 20 seconds and suggests 30. After three runs, it uses the median of the three.
19. The same clean commit is submitted again after a pass: the earlier result is given at once; insisting starts a new run. After a failure a new run always starts.
20. Tickets written by a newer version of kankan in the shared folder: the older kankan still waits for their turn.
21. Unreadable, oversized or forged files in the shared folder cause no command to run and do not stop the queue.
22. `kankan doctor` reports the suite warden as in [§7.3](#73-what-participants-see-and-the-checks) with the default folder, with another folder and with the suite warden off, also when nothing is wrong. It fails a folder that cannot be locked or written, and warns about a network filesystem.
23. The kankan process that runs a suite is killed: the turn is free at once, although processes started by the tests are still alive, and kankan then stops those processes.
24. The first run of a project lasts 30 minutes: the agent is told to check its ticket a few times, each time after a longer wait, and the run is never asked for twice.
25. The user ticks `Stop test suite` while the suite executes: the suite and all its processes end, the agent resumes and is told that the user stopped the run, the item disappears, the comment says so, and the next ticket gets the turn. The agent does not ask again for the same run on its own. With the ticket still in the queue, the suite never starts.
26. The user ticks `Stop test suite` during kankan's verification: the tip is not merged, the card does not go back to `Implementation`, and its count of test failures does not change.
27. The time to wait ends: the item is deleted while the agent works, and is there again, unticked, when the agent waits again. A ticked item left from an earlier wait does not stop a new run.
28. `kankan init` on a terminal explains the suite warden and asks whether to use it, with yes as the default, then asks for the turn folder and offers the default one. For a missing folder other than the default, it prints the commands and goes on without creating it. Run again, it offers the project's values in force. Without a terminal it changes nothing.
29. With the suite warden off, a full run goes to a partner and kankan's verification runs at once, as before; no ticket, 🧪, comment or `Stop test suite` item appears. After the user turns it on in `kankan.tune/config.properties`, the next full run takes a ticket, without a restart of the agents.
30. A project names a shared folder in `kankan.tune/config.local.properties` and none in `kankan.tune/config.properties`: that clone uses the shared folder, and `kankan doctor` names the local file. Another project of the same user with the default folder does not take turns with it.

## 12. Out of scope

- Suites started by people in a terminal (other than by `kankan release`, [release F§3.2](release_spec_functional.md)), by question agents, by analysts, by continuous integration or by a kankan without the suite warden.
- Taking turns between machines, or through a network filesystem.
- Turns between projects that use different turn folders, and a comparison of the projects by kankan: `kankan doctor` reports only the project it runs in.
- Priorities: tickets are served in order of arrival only.
- Running several suites at once on a machine with cores to spare, and limiting the cores a suite uses.
- Protection from a participant that misuses the shared folder on purpose, beyond the limits of [§9](#9-when-turns-cannot-be-taken).
- Telling the other participants that one of them runs its suites without turns because it cannot use the folder: only its own cards and status show the warning.
- Detecting that an agent ran the full suite without a ticket: the skills forbid it.

## 13. Changes to the current specification

With the suite warden off ([§7.1](#71-the-two-settings)) the current rules stay in force.

- **[test-runs F§2](test-runs_spec_functional.md#2-tests-in-each-phase):** every "full suite" and "test command" entry of the table is executed by the suite warden; the policies are unchanged. Teammates no longer follow a full policy ([§2](#2-which-test-runs-take-a-ticket)).
- **[partner-tests F§1–F§5](partner-tests_spec_functional.md#1-scope-and-decisions):** "every test run goes to a partner" excludes full runs; the `test runs:` line changes.
- **[background-work F§2](background-work_spec_functional.md#2-what-the-agent-does):** a full run is not a process of the agent; the agent ends its turn while it waits for one.
- **[agents F§5.2](workflowagents_spec_functional.md#52-states), [F§5.6](workflowagents_spec_functional.md#56-the-agents-terminal), [F§6](workflowagents_spec_functional.md#6-capacity-and-dispatch):** the state `waitingtests`, its place in the inactivity and capacity rules.
- **[workflow F§4.3](workflow_spec_functional.md#43-card-checklists):** the item `Stop test suite` of `User Commands`, on task and merge-request cards whose agent waits for a full test run.
- **[workflow F§4.6](workflow_spec_functional.md#46-card-title-prefix):** the icon 🧪.
- **[workflow F§9.1](workflow_spec_functional.md#91-steps-and-guarantees):** the verification's time limit counts from the start of its run.
- **[workflow F§12](workflow_spec_functional.md#12-hold):** `HOLD` cancels the ticket of a card whose agent waits for a test run.
- **[agents F§7.3](workflowagents_spec_functional.md#73-kankan-stop):** a graceful stop waits for `waitingtests` instances.
- **[ops F§2.1](workflowops_spec_functional.md#21-kankan-init):** the questions on the use of the suite warden and on the turn folder.
- **[ops F§2.5](workflowops_spec_functional.md#25-workflow-customization):** the two settings of [§7.1](#71-the-two-settings) and the other limits of the suite warden among the settings of `kankan.tune`.
- **[ops F§4](workflowops_spec_functional.md#4-kankan-doctor) and [F§9.1](workflowops_spec_functional.md#91-user-commands):** the report on the suite warden and the check of its turn folder, and the commands `kankan suite status` and `kankan suite cancel`.
