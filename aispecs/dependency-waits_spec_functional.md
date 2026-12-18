# Dependency waits (not implemented)

## 1. Which attachments block work

These rules replace the dependency criteria in [workflow F§9.3 — Dependencies](workflow_spec_functional.md#93-dependencies), the dependency case in [workflow F§15 — Acceptance tests](workflow_spec_functional.md#15-acceptance-tests), and the earlier decisions to wait for `Done` in [workflow F§17 — Decisions taken in the grilling](workflow_spec_functional.md#17-decisions-taken-in-the-grilling). A Trello card link attached by a board member other than kankan's account declares a dependency. Multiple attachments of the same card count once. Self-links and attachments on question, merge-request and control cards are ignored.

| Attached card | Effect on the waiting card |
| --- | --- |
| On the same board in `Done` or a list outside kankan's workflow, such as `Released` or `Ideas`, including when the attached card is archived | Satisfied |
| Open on the same board in a list kankan manages other than `Done` | Waiting |
| Archived on the same board in a list kankan manages other than `Done` | Dependency problem |
| Deleted, unreadable, or on another board | Dependency problem |

The managed lists other than `Done` are `Analysis`, `kankan`, `Blocked`, `Implementation`, `Review`, `Integration` and `Normalization` when configured. Membership follows the lists configured for this project. A dependency problem keeps the card waiting until the problem is fixed or the attachment is removed. A temporary failure to check a dependency, such as a timeout, leaves the check pending and the task waiting for a confirmed result. A pending check alone produces neither a dependency-problem report nor a new comment.

Cycles count as dependency problems only through qualifying attachments to open cards in managed lists other than `Done`. A path ends at a satisfied link, an invalid attachment, or a card whose own attachments are ignored. Moving a card on a cycle to `Done` or a user list breaks that path.

## 2. When the card waits and what the board shows

A task can complete analysis, including any required approvals, while its dependencies are outstanding. Once analysis is complete, the analyst is released. The task stays in `Analysis` until every dependency is satisfied, then goes to the bottom of `Implementation`. Dependencies also apply before each dispatch in `Implementation`, including when a task returns for fixes. `Review` and `Integration` proceed independently of dependency waits. The implementer checks the plan as described in [workflow F§6.5](workflow_spec_functional.md#65-implementation-and-the-implementer-label).

When `dependency` is the reason a task is waiting and at least one attachment is confirmed to be blocking, kankan comments on that task. The routine comment starts with `kankan: waiting for dependencies` and follows [workflow F§14.2 — What kankan comments](workflow_spec_functional.md#142-what-kankan-comments). It identifies every direct attachment confirmed to be blocking. For a readable same-board card it gives the title and short link. For other cards it gives the short link alone. It includes the reason for each dependency problem and identifies any cycle found. If more than one direct attachment leads to a cycle, it names each of those attachments.

Post once when the dependency wait starts, and post again when a confirmed change affects its blocking cards or their dependency problems. Reorderings, title edits, repeated polls and restarts during the same wait leave the comment history as it is. A reason such as `HOLD` can temporarily take precedence and pause comments while the dependency wait continues. The wait ends when every dependency is satisfied or the task leaves the dependency-checking part of the workflow. The comments remain in the card's history. A later dependency wait gets a new comment even if the same cards block it again.

## 3. Status and reconciliation

[Operations F§9.1 — User commands](workflowops_spec_functional.md#91-user-commands) continues to use `dependency` as the reason for a task held by these rules. For that reason, both text and JSON status identify the blocking attachments and show whether each has a dependency problem or a pending check. Satisfied attachments are absent from this list. Satisfaction is independent of the integration branch. The existing status warning for a dependency in `Done` whose work still needs to be merged into the task's integration branch continues to apply. Placement in a user list alone says nothing about whether that card's work was integrated.

[Operations F§5.1 — Reconciliation](workflowops_spec_functional.md#51-kankan-reconcile) reports dependency problems, including active cycles, for open task cards in the phase lists. A normal wait for open work is not a reconciliation issue. Reconciliation leaves the attachments and list positions to the user.

## 4. Acceptance tests

1. Finish analysis on a task with attachments to open cards in `Blocked` and `Review`. The analyst is released and the task stays in `Analysis`. Its comment and status identify both blockers. Repeated polls and a dispatcher restart leave one comment for that set of blockers. Move the first blocker to `Released`; the new comment and status identify only the second. Move the second to `Done`; the task goes to the bottom of `Implementation`.
2. A task whose only attachment is to a card moved from `Done` to `Released` proceeds. A same-board card archived in `Released` or `Done` also satisfies its dependency. A card archived in `Review` is a dependency problem. A user list with the same display name as a managed list follows its configured identity.
3. An attachment added to a queued task in `Implementation` can keep it from dispatch and cause the same comment. Adding and removing `HOLD` during that wait does not repeat the comment. Once the wait has cleared, a later wait for the same card produces a new comment. Attachments on question and merge-request cards have no effect on dispatch, comments or dependency diagnostics.
4. A deleted, unreadable or foreign card keeps the task waiting. The comment, status and reconciliation identify the faulty link and reason. Removing the faulty link lets the task proceed when every remaining dependency is satisfied. During a temporary timeout, status shows the check pending, reconciliation reports no problem for it, and the comment history stays as it is.
5. A cycle through open managed cards is reported, including when reached through a direct dependency outside the cycle. Moving one member to `Done` or a user list clears the cycle diagnostic. Any remaining open managed direct dependencies continue to hold the task.
6. A dependency in `Done` on a different integration branch is satisfied. Status retains the merge warning when that work is still missing from the task's branch.
