# kankan approval of harness prompts from the board — functional specification

**Status:** proposal, not planned. It is not to be implemented until a real need for it is found; until then a harness prompt is handled as in [workflowagents §9](../v0.2/workflowagents_spec_functional.md#9-harness-prompts): the operation is blocked, the user replies with instructions, and only someone in the agent's session can confirm a retry ([§1](#1-scope)).
**Date:** 2026-12-06
**Base:** the v0.2 phase workflow, [`workflowagents_spec_functional.md`](../v0.2/workflowagents_spec_functional.md) §9 in particular; this feature changes it as listed in [§7](#7-changes-to-the-v02-specification).
**Companion:** [`harnessapproval_spec_technical.md`](harnessapproval_spec_technical.md) — how kankan would implement this feature, and what must be confirmed first.
**Related documents:** [`kanban_requirements.md`](../kanban_requirements.md) (no new endpoint, [technical §8](harnessapproval_spec_technical.md#8-trello-usage)).

**Split rule.** This file describes what users observe; the technical file describes how kankan implements it. Section numbers are this feature's own; references to the v0.2 files name the file.

## 1. Scope

A harness prompt ([workflowagents §9](../v0.2/workflowagents_spec_functional.md#9-harness-prompts)) is a confirmation the harness shows even in full-access mode, such as Claude Code's "Dangerous rm operation on '\*' … will automatically block this request in 0:27 … Do you want to proceed?". Today the user cannot answer it from the board, for three reasons:

- **Time.** The countdown runs out, and the operation is blocked, before the board could show anything.
- **Context.** The prompt does not show what would be affected: the example names only `*`, not the folder or the files.
- **Authority.** A comment is not an approval: any board member's reply is delivered to the agent, and a key sent for an old prompt could land on a later one.

This feature lets named users **approve or deny an operation from the board**, with the context they would otherwise get only by attaching to the agent's session: the exact command, the folder it starts in, and what it would affect. The request waits for the answer instead of being blocked by the countdown.

**When this is worth implementing.** When harness prompts stop agents often enough that attaching to the session is a burden, for example when the user is away from the machine for long periods and agents keep stopping on the same kind of operation. As long as harness prompts are rare, the instructions of [workflowagents §9](../v0.2/workflowagents_spec_functional.md#9-harness-prompts) ("use another command", "skip that step") cover them.

**Harnesses.** Only a harness that lets kankan take part in its approval decision, with the request's exact details, gets this feature ([technical §1](harnessapproval_spec_technical.md#1-evidence-and-unknowns)). For any other harness, and when the feature is off, harness prompts are handled exactly as in [workflowagents §9](../v0.2/workflowagents_spec_functional.md#9-harness-prompts).

## 2. Approvers

The project configuration ([ops §2.4](../v0.2/workflowops_spec_functional.md#24-project-configuration)) gets the list `approvers`: the Trello usernames of the board members whose approval counts. It lives in the configuration, not on the board, because it grants the power to run commands. An empty list, the default, turns the feature off.

## 3. The approval request

When the harness would show a harness prompt, kankan holds the operation instead and posts on the card a comment **`Approval needed`**, adding the `Answer needed` label (none on a question card) and notifying the approvers ([workflow §14.1](../v0.2/workflow_spec_functional.md#141-kankans-account-and-notifications)). The comment shows:

- a short request code, for example `A7K2`;
- the harness's own reason, for example "Dangerous rm operation";
- the **exact command**, as the agent asked to run it;
- the **folder** it starts in, and whether that folder is inside the instance's worktree;
- **what it would affect**, when kankan can tell without running anything: for a command that removes files, the files a pattern such as `*` matches now (at most 50, then a count); otherwise "kankan cannot tell what this command affects" and why (for example "the command changes folder before removing");
- how to answer and until when.

Secrets are masked in the command and the folder (values that look like tokens or passwords), and the comment says so when something was masked.

While the request waits, the agent waits too: it is neither working nor stopped, and the inactivity time ([workflowagents §5.6](../v0.2/workflowagents_spec_functional.md#56-the-agents-terminal)) does not run. `kankan status` shows the instance with the reason `approval` and the request code.

## 4. Answering

An approver answers with a comment that starts with one of:

- `approve A7K2`: the operation runs, once. A later identical request needs a new approval.
- `deny A7K2`, optionally followed by text: the operation is blocked; the text after the code reaches the agent as instructions.

The answer counts only when it names the code of the request waiting on that card and comes from an approver. Any other comment on the card while a request waits (including `approve` from someone who is not an approver, or with an old code) does not answer it: kankan replies that it was ignored and why, and the request keeps waiting. The user can also answer in the agent's session as before; the first answer, from either side, wins.

After the answer kankan removes `Answer needed`, posts which operation was approved or denied and by whom, and records it in the audit log. The agent goes on with the harness's decision.

**No answer.** A request waits at most `approval_wait_minutes` (project configuration, default 60). When that time passes, or when the card leaves the instance (stop, `HOLD`, a move by the user), the operation is denied, as the harness would have done, and from then on the agent is handled as in [workflowagents §9](../v0.2/workflowagents_spec_functional.md#9-harness-prompts).

## 5. Several requests

An instance has at most one request waiting, since the agent waits for it. A new request on the same card gets a new code; the old code no longer counts.

## 6. Examples

1. An implementer asks to run `rm -rf *` in `build/`. Approver Anna gets the notification; the comment shows the command, the folder `…/impl-claude-1/build` (inside the worktree) and the 12 files that `*` matches. Anna replies `approve A7K2`; the files are removed and the agent finishes the task.
2. The same request, but the command is `cd .. && rm -rf *`: the comment says kankan cannot tell what it affects because the command changes folder. Anna replies `deny A7K2 remove only build/ and say so in the commit message`; the agent receives the instructions.
3. Bob, a board member who is not an approver, replies `approve A7K2`: kankan answers that Bob is not an approver; the request keeps waiting.

## 7. Changes to the v0.2 specification

- **[workflowagents §9](../v0.2/workflowagents_spec_functional.md#9-harness-prompts):** with approvers configured and a harness that supports it, a harness prompt becomes an approval request ([§3](#3-the-approval-request)); the text about the user being unable to answer from the board applies only otherwise.
- **[workflowagents §5.2](../v0.2/workflowagents_spec_functional.md#52-states):** an instance waiting for an approval keeps its card; the inactivity time does not run.
- **[ops §2.4](../v0.2/workflowops_spec_functional.md#24-project-configuration):** new keys `approvers` and `approval_wait_minutes`.
- **[ops §8](../v0.2/workflowops_spec_functional.md#8-errors-and-recovery):** new row "Approval request without answer": denied after `approval_wait_minutes`, then as a harness prompt.
- **[workflow §14.3](../v0.2/workflow_spec_functional.md#143-answers-through-comments):** `approve <code>` and `deny <code>` are answers to kankan, not turns delivered to the agent (the text after `deny <code>` is delivered).

## 8. Out of scope

- Rules that approve operations automatically (an allow-list).
- Approving a whole kind of operation, or for a period of time: each approval covers one operation.
- Running a command to find out what it would affect (a dry run): kankan only lists what patterns match ([§3](#3-the-approval-request)).
- Harnesses without a way for kankan to take part in the decision ([§1](#1-scope)).
