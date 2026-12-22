# Suite warden: full test runs one at a time — functional specification (not implemented)

The **suite warden** is the part of kankan that runs full test suites one at a time, in the order they were asked for. An agent that needs a full run asks for it, gets a **ticket** at once, ends its turn, and is told the result when the run is over.

It changes [test-runs F§2](test-runs_spec_functional.md#2-tests-in-each-phase), [partner-tests F§1–F§5](partner-tests_spec_functional.md#1-scope-and-decisions), [background-work F§2](background-work_spec_functional.md#2-what-the-agent-does), [agents F§5.2](workflowagents_spec_functional.md#52-states), [agents F§5.6](workflowagents_spec_functional.md#56-the-agents-terminal), [agents F§6](workflowagents_spec_functional.md#6-capacity-and-dispatch), [workflow F§4.6](workflow_spec_functional.md#46-card-title-prefix), [workflow F§9.1](workflow_spec_functional.md#91-steps-and-guarantees), [workflow F§12](workflow_spec_functional.md#12-hold), [agents F§7.3](workflowagents_spec_functional.md#73-kankan-stop) and [ops F§4](workflowops_spec_functional.md#4-kankan-doctor), as listed in [§13](#13-changes-to-the-current-specification).

## 1. Problem and terms

Agents of one machine often run a project's full test suite at the same time. A suite that uses every core gains nothing from overlapping: each run takes about as long as all of them together, and tests with real time limits can fail only because of the load. kankan's own suite uses about 98% of 8 cores and takes 4 minutes alone.

- A **full run** is one execution of a project's whole test suite. The suite itself stays parallel.
- A **ticket** is one request for a full run, named like `T-4f2a`.
- The **turn** is the right to execute a full run. One ticket has it at a time.
- A **participant** is anything that takes turns with the others: the kankan of one system user on one machine or in one container.
- The **turn folder** is the folder through which participants take turns ([§7](#7-who-takes-turns-with-whom)).

## 2. Which test runs take a ticket

| Test run | Takes a ticket |
|---|---|
| Full run of an implementer, a plain merge included | yes |
| Full run of an integrator, in a project without a test command | yes |
| kankan's verification of the tip in integration | yes |
| Full run of a reviewer, which only a card instruction can ask for | yes |
| Single files, single tests and focused tests, in any phase | no |
| Documentation-only cards, merges that change no file, cards that skip the tests | no run, no ticket |

**Partners.** A full run is no longer given to a partner. The agent that needs it asks the suite warden itself. A partner waiting in the queue would spend its own time limit there, and would keep its lead at work instead of freeing its place ([§6](#6-other-cards-meanwhile)). Partners still make every other test run, and the agent may give a partner the log of a failed full run to read, or the failing tests to run on their own. The `Partner outcome:` note counts these runs apart: `test runs: <p> by partners, <w> by the suite warden, <s> taken over`.

**Team review.** Teammates never run the full suite. On a card whose policy is the full suite, they may run focused tests.

A person who starts a suite in a terminal, a question agent and an analyst do not take turns ([§12](#12-out-of-scope)).

## 3. Asking for a run

The agent asks for a full run of the current state of its worktree, with the project's test command, or with the command the project documents when no test command is set. It gets an answer at once:
- the ticket;
- its position: 1 when no run is ahead of it, 2 when one is, and so on, counting the runs of every participant, the one executing included;
- the estimated wait until its run starts, and the estimated time its run ends ([§4](#4-the-estimate));
- a suggested time to wait for the result: one and a half times the estimate, at least 5 minutes.

The run starts by itself when its turn comes. The agent has nothing to do then, so an agent that is slow, out of quota or waiting for a login holds up nobody.

**What is tested.** The run uses the agent's worktree, with the commit and the uncommitted changes it had when the ticket was given. The agent leaves the worktree unchanged until the run is over.
- When the worktree changed while the ticket waited, the suite does not run: the ticket ends with "not run: the worktree changed", and the agent asks again when its work is ready.
- When the worktree changed during the run, the result names the changed files and does not count as a test of the requested state. Files the repository ignores are left aside in both cases.

**One ticket per worktree.** A new request from the same worktree replaces its ticket that is still waiting, and takes its place at the end of the queue. While the worktree's run is executing, a new request is refused: the agent waits for the run or cancels it first.

**A result that already exists.** When the same commit, with nothing uncommitted, passed the same command in this clone of the project in the last 24 hours, the agent gets that result at once, with the time of that run and its log, and no run starts. The agent can insist on a new run. Failed runs are never reused, and neither is any earlier run for kankan's own verification, which always executes.

**Time limit.** The project's time limit for a test run (30 minutes by default) counts from the moment the suite starts. Time in the queue never counts towards it, nor towards the limit on a partner's attempt.

## 4. The estimate

- The expected duration of a run is the median of the latest 10 complete runs of the same command in the same project, whether they passed or failed. Runs that were cancelled or stopped by the time limit are left out.
- The estimated wait is the time left of the run executing now plus the expected duration of each run waiting ahead. The runs of other participants count with the durations those participants expect.
- A ticket whose participant has ended leaves the queue at once: it counts neither in the position nor in the estimate. A ticket written by a newer kankan that this one cannot read counts as one of unknown duration.
- When a run ahead lasts longer than expected, its time left counts as zero and the estimate is given as "at least".
- **Without a history**, for the ticket's own project or for one ahead of it, kankan says so instead of guessing: "at least 8 minutes; the duration of 1 run is not known yet". The suggested time to wait then uses the time limit of each run whose duration is unknown.

Estimates are given again each time someone asks for the ticket's state.

## 5. Waiting for the result

After it gets a ticket, the agent tells kankan how long it is going to wait (the suggested time, unless it chooses another) and ends its turn. kankan writes to it when one of these happens:

| Event | What the agent is told |
|---|---|
| The run ended | passed or failed, the exit code, the duration, the path of the log, and any files that changed during the run |
| The run did not happen, or was stopped | the reason: the worktree changed, the time limit, a cancellation by the user, a crash of the runner |
| The time to wait is over | the ticket's state and new estimates, and that it must **check the ticket again**, never ask for another run |

After the time to wait is over the ticket keeps its place. The agent waits again, or cancels the ticket if it no longer needs the run.

The agent can also ask for a ticket's state at any time, and cancel its ticket, whether it is waiting or executing. The log can be read while the suite runs. kankan keeps the logs of each project's latest 20 runs.

**An agent that forgets to wait.** When an agent ends its turn with a ticket still open and without telling kankan, kankan waits on its behalf with the suggested time. The card does not get the `Error` label "agent stopped without a signal".

**kankan's verification** follows the same path. The integrator asks kankan to verify the tip, ends its turn, and is told when the run is over. It then asks for the verification's outcome: a pass allows the merge, and a failure sends the card back as [workflow F§6.7](workflow_spec_functional.md#67-integration) says. When the integration branch has moved by the time the verification's turn comes, the suite does not run, since its result could not be used: the integrator is told to synchronize again. The guarantee is unchanged: when verification is required, only a tip on which kankan saw the test command pass is merged.

### 5.1 The new state

While an agent waits for a ticket its instance is **`waitingtests`**. It is not `waitinguser`, because nobody has to answer:
- the card has the title icon 🧪, and gets no label;
- `kankan status` shows the instance as `waitingtests` with its ticket, position and expected end;
- a user's comment does not end the wait. It is delivered when the instance next waits for the user, like a comment made while the agent works;
- if the user attaches to the terminal and gives the agent something to do, the instance is `working` for that turn, and `waitingtests` again afterwards if the ticket is still open;
- the inactivity time does not run.

`HOLD` or a move of the card cancels the ticket, also when its run is executing. The card is then given back at once when nothing is uncommitted; otherwise the agent is asked to commit its work first, as today.

### 5.2 The comment on the card

When the agent starts to wait, the card gets one comment:

> kankan: full test run `T-4f2a` is in the queue at position 2, expected to start about 14:20 and to end about 14:24. impl-claude-1 waits for the result until 14:45.

With an unknown duration, the times are replaced by "expected to end at 14:28 at the earliest". A run of kankan's verification is called "kankan's verification run".

There is one comment per ticket, and kankan **edits** it so that it is always true: a renewed wait changes the times in it, and the end of the ticket replaces its text with one of these:

> kankan: full test run `T-4f2a` passed at 14:26, after 4 min 2 s.
>
> kankan: full test run `T-4f2a` failed at 14:26 with exit code 1, after 4 min 2 s.
>
> kankan: full test run `T-4f2a` was stopped at 14:50 by its time limit of 30 minutes.
>
> kankan: full test run `T-4f2a` did not run: `<reason>`.
>
> kankan: full test run `T-4f2a` was cancelled.

When Trello cannot be reached, kankan edits the comment as soon as it can; until then it shows its last text. A comment the user deleted is not written again.

## 6. Other cards meanwhile

An instance that waits for its test run does not hold back the other cards of its phase. It is treated as an instance waiting for the user is treated in [agents F§6](workflowagents_spec_functional.md#6-capacity-and-dispatch):
- it does not count as `working`, so another instance of the same type may take a waiting card;
- it still counts against the maximum of its type, which therefore stays the limit on how many agents, and how many test requests, there can be at once;
- it goes on with its card as soon as its result arrives, even when another instance of its type is working by then. Two instances of a type may thus work at once for a while.

**Short waits.** Starting another agent does not repay a short wait. While the ticket is expected to end within a configurable time (5 minutes by default), the instance counts as `working`. kankan judges this with the current estimate, each time it looks for an agent for a waiting card, so a run that is delayed can free the place later. An agent already started is not affected. The same holds when nothing suggests a longer wait: a run of unknown duration with nothing known ahead of it.

**Integration is excepted.** An integrator that waits for a test run always counts as `working`. A second integrator would synchronize and test its card without the first one's work, and whichever merges first would make the other's full run useless.

## 7. Who takes turns with whom

There is one queue for all the projects of a system user, since they compete for the same cores. Without any setting, the turn folder is in the user's home, kankan creates it, and nothing has to be configured.

**Several containers or system users.** When several containers of one host, or several users of one machine, compete for the same cores, the user names a shared turn folder in `~/.config/kankan/suitewarden.properties`, one file per system user, valid for all that user's projects. kankan behaves the same in both cases and never checks whether it runs in a container. The user manual explains how to prepare the folder:
- it is on a local disk of the host, mounted in every container, not on a network filesystem;
- every participant can create files in it, also when the containers give their users different IDs;
- each participant names it in its own settings. One that does not, or whose kankan has no suite warden yet, does not take turns with the others.

kankan never creates a shared folder itself: a folder that is missing because the disk is not mounted would otherwise be replaced silently by a private one.

**What is shared.** The turn folder holds only what is needed for the order and the estimate. It never holds a command, a path or the name of a project or card, and nothing found there is ever executed. Each participant runs only its own projects' suites. Tickets of other participants appear in the queue as "another participant". Participants with different versions of kankan respect each other's turns.

**`kankan doctor`** says which turn folder is in use and checks, the default one included, that it exists, that it can be written, and that a lock on it holds. It warns when the folder is on a network filesystem. For a missing shared folder it prints the commands that create it.

**`kankan suite status`**, run by the user in a project, shows the queue: each ticket's position, state, expected end and, for the user's own project, its card and instance, with any warning of [§9](#9-when-turns-cannot-be-taken). The user can cancel a ticket of the project with `kankan suite cancel`.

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
6. **No history, no guess:** a lower bound and a longer suggested time ([§4](#4-the-estimate)).
7. **One setting file per system user** for the turn folder, not a project setting: two projects of a user could otherwise name different folders and overlap.
8. **An ended instance loses its ticket, also when its suite is executing.** The card asks it for waiting tickets. An executing suite is stopped too, because the resumed agent starts a new conversation and may change the worktree under test.
9. **A passed run of the same commit is reused** ([§3](#3-asking-for-a-run)), the optional point of the card, but never for kankan's verification.
10. **Integration keeps one agent at work per type** while it waits ([§6](#6-other-cards-meanwhile)), an exception to the card's proposal.
11. **Not chosen:** a lock in the test suite itself. It would serialize only one project and could give no position, estimate or result.

## 11. Acceptance tests

1. On a machine without containers and without the setting, two agents of the same user, in the same project, ask for a full run at the same moment: both get a ticket at once, and the runs execute one after the other.
2. The same with agents in two different projects of the user.
3. Two participants that do not see each other's processes share a turn folder, and ask for three runs in turn: the runs execute one after the other in the order of the tickets, and each position and estimate counts the other participant's runs.
4. The holder of the turn is killed, or its container is stopped, while its suite runs: the next ticket starts without manual cleanup.
5. The shared folder is missing, cannot be written, or disappears while a ticket waits: the runs go on, each with the warning in the answer, the card's comment and `kankan suite status`.
6. A participant keeps the turn beyond its limit: the next ticket starts with a warning. A first ticket that does not take a free turn is passed over after a minute.
7. An agent gets a ticket, waits and ends its turn. The card shows 🧪 and one comment with position, expected end and the time until which it waits. When the run ends, the agent is told the result and the log, and the comment says how the run ended.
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
18. In a project without any recorded run, the answer says that the duration is not known and gives a lower bound. After one complete run, it gives an estimate.
19. The same clean commit is submitted again after a pass: the earlier result is given at once; insisting starts a new run. After a failure a new run always starts.
20. Tickets written by a newer version of kankan in the shared folder: the older kankan still waits for their turn.
21. Unreadable, oversized or forged files in the shared folder cause no command to run and do not stop the queue.
22. `kankan doctor` names the turn folder in use, fails a folder that cannot be locked or written, and warns about a network filesystem.
23. The kankan process that runs a suite is killed: the turn is free at once, although processes started by the tests are still alive, and kankan then stops those processes.

## 12. Out of scope

- Suites started by people in a terminal, by question agents, by analysts, by continuous integration or by a kankan without the suite warden.
- Taking turns between machines, or through a network filesystem.
- Priorities: tickets are served in order of arrival only.
- Running several suites at once on a machine with cores to spare, and limiting the cores a suite uses.
- Protection from a participant that misuses the shared folder on purpose, beyond the limits of [§9](#9-when-turns-cannot-be-taken).
- Telling the other participants that one of them runs its suites without turns because it cannot use the folder: only its own cards and status show the warning.
- Detecting that an agent ran the full suite without a ticket: the skills forbid it.

## 13. Changes to the current specification

- **[test-runs F§2](test-runs_spec_functional.md#2-tests-in-each-phase):** every "full suite" and "test command" entry of the table is executed by the suite warden; the policies are unchanged. Teammates no longer follow a full policy ([§2](#2-which-test-runs-take-a-ticket)).
- **[partner-tests F§1–F§5](partner-tests_spec_functional.md#1-scope-and-decisions):** "every test run goes to a partner" excludes full runs; the `test runs:` line changes.
- **[background-work F§2](background-work_spec_functional.md#2-what-the-agent-does):** a full run is not a process of the agent; the agent ends its turn while it waits for one.
- **[agents F§5.2](workflowagents_spec_functional.md#52-states), [F§5.6](workflowagents_spec_functional.md#56-the-agents-terminal), [F§6](workflowagents_spec_functional.md#6-capacity-and-dispatch):** the state `waitingtests`, its place in the inactivity and capacity rules.
- **[workflow F§4.6](workflow_spec_functional.md#46-card-title-prefix):** the icon 🧪.
- **[workflow F§9.1](workflow_spec_functional.md#91-steps-and-guarantees):** the verification's time limit counts from the start of its run.
- **[workflow F§12](workflow_spec_functional.md#12-hold):** `HOLD` cancels the ticket of a card whose agent waits for a test run.
- **[agents F§7.3](workflowagents_spec_functional.md#73-kankan-stop):** a graceful stop waits for `waitingtests` instances.
- **[ops F§4](workflowops_spec_functional.md#4-kankan-doctor) and [F§9.1](workflowops_spec_functional.md#91-user-commands):** the turn folder among the machine checks, and the commands `kankan suite status` and `kankan suite cancel`.
