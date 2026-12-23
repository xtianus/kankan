# Version mismatch reported by `kankan doctor` — functional specification (not implemented)

`kankan doctor` fails when a running agent, or the running dispatcher, uses a kankan different from the one that runs `doctor`. It changes [operations F§4](workflowops_spec_functional.md#4-kankan-doctor) and [agents F§11](workflowagents_spec_functional.md#11-version-mismatch).

## 1. Problem

A user who installs a new kankan without first running `kankan stop` leaves the old one running. The agents can then no longer finish their cards ([agents F§11](workflowagents_spec_functional.md#11-version-mismatch)), and the dispatcher goes on with the old code without telling anyone. `kankan doctor`, the command to run when something does not work, says nothing about it.

## 2. What is compared

`doctor` compares the kankan that runs `doctor` with the one used by each running process of the project:
- the dispatcher;
- each running agent instance, in any state: working, waiting for the user, idle, stalled by a usage limit or a logout, or stopped at a screen kankan does not recognize.

Two kankan are different when their program files differ, as in [agents F§11](workflowagents_spec_functional.md#11-version-mismatch). An edited kankan with the same version number is therefore different, and an identical copy in another directory is not.

What is not running never counts: stopped or crashed instances, and those left from before a reboot. An instance in the first moments of its start may not be counted yet: it is being started with the installed kankan.

## 3. What the user sees

`doctor` reports one finding, `running-version`, right after the `project` finding:

| Case | Finding |
|---|---|
| nothing is running | `skipped`, `kankan is not running` |
| everything running uses this kankan | `ok`, `the running kankan is this one (0.2.150)` |
| something running uses another kankan | `MANUAL`, with the text and the manual step below |

The text names what runs another kankan, in one group for each different kankan:

> this command runs kankan 0.2.150 from /home/me/kankan (code 5d0c7e1f2a9b), but another kankan is running: 0.2.141 from /home/me/kankan (code a4b822d05540): dispatcher, analysis-claude-1, impl-claude-2

- Several groups are separated by `; `.
- The code tells two kankan apart when their version and directory are the same, as after an edit.
- The directory is the one that holds the program files of that kankan. After an upgrade in place it is the same for both.

The manual step is:

> with the kankan that ran this check, run `kankan stop` without --graceful, then `kankan start`: the agents resume their work with it

- With several installations, the directory in the text tells which one ran `doctor`. A user who wants to keep the agents on the other one runs `doctor` with that one instead.
- As with every manual step, `doctor` ends asking for action.
- `doctor` never stops or restarts anything by itself, since that would interrupt the agents.
- The finding is the same when `doctor` only reports and when it skips the board.
- The other checks and repairs of `doctor` go on as usual.
- Outside a project, or when the project's configuration cannot be used (for example a board layout to migrate), there is no such finding. In the second case `doctor` already fails for that reason.

## 4. Changes to the current specification

- [Operations F§4](workflowops_spec_functional.md#4-kankan-doctor), **Project**: gains the comparison of the running kankan with the one that runs `doctor`.
- [Agents F§11](workflowagents_spec_functional.md#11-version-mismatch): `kankan doctor` also reports the mismatch, the dispatcher's included.

The `Error` label, its comment, alert A5 and the refusal of a graceful stop do not change.

## 5. Acceptance tests

1. With the dispatcher and two instances started by an older kankan, `kankan doctor` shows one `MANUAL` finding `running-version` naming the three, with the version, directory and code of both kankan, gives the manual step and ends asking for action. It shows the same when it only reports and when it skips the board, and the agents go on running.
2. With only the dispatcher running another kankan, the finding is `MANUAL` and names the dispatcher alone.
3. With a running kankan that has the same version number but different files, the finding is `MANUAL` and the two codes differ in it.
4. When everything running uses this kankan, the finding is `ok` and shows the version, also when it runs from an identical copy in another directory.
5. After `kankan stop`, the finding is `skipped`, although the stopped instances had used another kankan. The same holds after a crash or a reboot.
6. Two instances running two different older versions appear in two groups of the same finding, and so do two instances whose kankan have the same version and directory but different files.

## 6. Out of scope

- Restarting the agents from `doctor`.
- Showing the mismatch in `kankan status`, or setting `Error` or posting an alert for the dispatcher.
- Refusing or warning at installation time.
- The agents of a project still on the board layout of version 1, which `kankan migrate` already refuses to convert while they run.

## 7. Decisions

| Decision | Asked by |
|---|---|
| `doctor` fails when a running agent uses a kankan different from the current one | user, 2026-12-22 (card description) |
| The current kankan is the one that runs `doctor` | analyst, 2026-12-23 |
| The dispatcher counts too: it is left running in the same way, and nothing else reports it | analyst, 2026-12-23 |
| Program files are compared, not only version numbers, as everywhere else in kankan | analyst, 2026-12-23 |
| One finding for all processes, since one stop and start fixes them all | analyst, 2026-12-23 |
