# Agents use the kankan that runs them — functional specification

An agent's kankan commands always act as the kankan that runs the agent, also when the agent calls another copy of kankan. It changes [agents F§11](workflowagents_spec_functional.md#11-version-mismatch) and alert A5 of [agents F§10](workflowagents_spec_functional.md#10-alerts).

## 1. Problem

In a repository that contains kankan itself, an agent's worktree can hold its own development copy of kankan, with the changes of the card's branch. Agents sometimes call that copy instead of the installed kankan. On 2026-12-23 a reviewer and an implementer did so, and agents of another harness had done it before.

kankan then treats the call as an upgrade made while the agent was running. The consequences are wrong:

- the card gets `Error` and a comment saying that the development version "is installed", which is false;
- the comment asks the user to restart the instance, although the instance is healthy and the restart does not prevent the next occurrence;
- the `Alerts` card gets a "Different kankan" alert;
- an inspection is queued for an error that does not exist;
- the skill text shown to the agent is the one of the branch under work, without any warning.

## 2. Behaviour

When an agent runs a command of its work through a copy of kankan other than the one that runs it, the command acts exactly as if the agent had called the right one: same effect on the board, same answer, same effective skill text for the project ([skills F§2](workflowskills_spec_functional.md#2-skills)). Nothing is reported on the card, on the `Alerts` card or to the Inspector, and the agent goes on working.

This holds for:

- every agent command, listed in [skills T§5.2](workflowskills_spec_technical.md#52-commands), including those added later;
- `kankan skill show`;
- `kankan card add`, `kankan card read` and `kankan card edit`.

Every other command (for example `kankan status` or `kankan doctor`) runs in the copy that was called, so an agent developing kankan can try its changes. The same is true of all commands run outside an agent.

An agent developing kankan can also ask for its own copy explicitly, for example to see a skill text it has just edited, by setting the environment variable `KANKAN_OWN_CODE` to `1` for the command. `kankan skill show` and the three `kankan card` commands then run in the copy, and the card that `card add` creates or `card edit` changes is a real one. An agent command is refused and reported as a version mismatch: `Error` and one comment on the card, and alert A5 ([agents F§11](workflowagents_spec_functional.md#11-version-mismatch)). The developer manual describes the variable and this consequence.

## 3. Real upgrades

When the installed kankan has been upgraded or edited since the agent's instance started, the refusal, `Error`, the comment and alert A5 are those of [agents F§11](workflowagents_spec_functional.md#11-version-mismatch). This includes an agent that calls another copy after such an upgrade. The comment and the alert then name the version really installed, not the version of the copy.

If the called copy cannot start the kankan that runs the agent, for example because it was uninstalled, an agent command is refused and reported as a version mismatch, also when the two copies have the same version. `kankan skill show`, `kankan card add`, `kankan card read` and `kankan card edit` run in the copy.

## 4. Limits

- The correction is part of the copy that is called. A card branch started before this change keeps the old behaviour until it is synchronized with its integration branch.
- When the kankan that runs the agent was uninstalled from a development (editable) installation whose files are still on disk, a command called through another copy ends with a Python import error: there is no refusal and no report on the card.
- An `Error` already set by a false report is not removed by this change. The user can remove the label, or restart the instance as the comment says.

## 5. Out of scope

- The Inspector. It did not raise the alerts that led to this change: they came from kankan's own check of the agent's command, and the Inspector only queued an inspection afterwards. The Inspector never posts on the `Alerts` card, and its comments on a source card already say that they concern an inspection.
- Preventing agents from calling another copy. The instructions of this repository tell them not to, and the behaviour of [§2](#2-behaviour) covers the case in which they do.

## 6. Acceptance tests

1. In a worktree with its own, different copy of kankan, an agent reads its task and posts a note through that copy. Both succeed, the audit log shows that both were handed to the kankan that runs the agent, and the note appears once on the card. The card has no `Error` and no other comment, the `Alerts` card has no new alert, and no inspection is queued.
2. In the same worktree, the agent shows a skill through the copy, whose shipped text for that skill differs, in a project that does not override the skill. It gets the text that the kankan that runs it shows. This also holds when the two copies have the same version and differ only in skill texts.
3. In the same worktree, the agent adds a card to the board through the copy. The card is created once, and the audit log shows that the command was handed to the kankan that runs the agent.
4. The installed kankan is upgraded or edited while the instance holds a card, then the agent posts a note through the copy. The note is refused, and the card gets `Error` with one comment naming the version the instance runs and the version installed. The version of the copy does not appear.
5. The kankan that runs the agent was removed from the disk, and the agent posts a note through the copy. The command ends with a refusal, and the card gets `Error` with one comment. This also holds when the two copies have the same version and differ only in skill texts.
6. In the same worktree, `kankan --version` and `kankan status` called through the copy run the copy. Outside an agent, every command runs in the copy that was called.
7. The agent asks explicitly for its own copy. Showing a skill gives the copy's text and adding a card succeeds, both without a hand-over in the audit log. Posting a note is refused, and the card gets `Error` with one comment.

## 7. Decisions

| Decision | Asked by |
|---|---|
| Agents use the kankan of the instance that runs them, normally the installed one, and not the copy of the repository | user, 2026-12-23 (card description) |
| A call to another copy is carried out by the right kankan instead of being refused: a refusal costs the agent a turn and can make it stop | analyst, 2026-12-23 |
| Showing a skill and adding a card are included, although nothing checks them today | analyst, 2026-12-23 |
| The Inspector's comments do not change, since it did not raise the alerts | analyst, 2026-12-23 |
