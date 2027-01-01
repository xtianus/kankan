# Phase check, and the version increment of this repository — functional specification

A project can give kankan a command of its own that runs at the end of every phase of a card. kankan tells it which phase is ending, and does not let the card go on while the command refuses. This repository uses it to stop a card that changes the installed program without a new version number.

Changes [workflow F§6.2](workflow_spec_functional.md#62-acceptance), [workflow F§6.5](workflow_spec_functional.md#65-implementation-and-the-implementer-label), [workflow F§6.6](workflow_spec_functional.md#66-review), [workflow F§6.7](workflow_spec_functional.md#67-integration), [workflow F§9.1](workflow_spec_functional.md#91-steps-and-guarantees), [operations F§2.5](workflowops_spec_functional.md#25-workflow-customization) and [operations F§9.2](workflowops_spec_functional.md#92-version).

## 1. Problem

Every commit that changes the installed program must raise the version, but nothing checks it. The reviewer finds the omission and the card makes another round for one line. Applied to the last 80 merges into `kankan-agents`, the rule of [§3](#3-the-check-of-this-repository) finds 10 that broke it. In 4 of them the program changed while the version stayed the same, so two different programs had one number. This also happens when nobody forgets anything: two cards raise the version to the same number, and Git merges the two identical edits without a conflict.

kankan serves other projects too, which have other rules or none, so the rule itself does not belong in kankan.

## 2. The phase check

### 2.1 The setting

A new setting of `kankan.tune`, `phase_check_command`, holds a shell command. It is empty by default: kankan then checks nothing and behaves as before. Like the other settings it can be changed at any time, also while agents run, and a clone can override it in its local file.

There is one command for all the phases. It runs in the card's worktree, on the card branch with everything committed, and kankan tells it:

- the phase that is ending: `analysis`, `impl`, `review` or `integration`, the names already used in the [instructions for agents](workflow_spec_functional.md#112-agent-sections);
- the name of the card's integration branch;
- where the user's checkout is, so a project can keep a script beside its settings and have every card checked by the same copy, whatever its branch contains.

The user manual describes all three. A command that concerns only some phases ends successfully in the others.

The command passes by ending successfully. Any other ending is a refusal, and what the command printed is the reason. A command that runs for more than 2 minutes is stopped and counts as a refusal: the check is meant for quick rules, while tests have their own setting. The command only checks: when it leaves changes in the worktree, the agent has to remove them before the card can go on. It can run several times in one phase, because it runs again at every new attempt.

### 2.2 When it runs

It runs when the agent has finished the work of the phase, before the card goes on:

| Phase | Moment | When the command refuses |
|---|---|---|
| `analysis` | the analyst hands over the last selected file, before kankan attaches it and asks for its approval; when all files are skipped, the analyst completes the analysis | the card stays in `Analysis` with the same analyst; the file is not attached |
| `impl` | the implementer declares the card done, whether it goes to `Review` or straight to `Integration` | the card stays in `Implementation` with the same implementer |
| `review` | the reviewer declares that there are no problems | the card stays in `Review` with the same reviewer |
| `integration` | the integrator has synchronized the card branch with its integration branch, before the tests; when there were conflicts, once they are resolved and committed | the card stays in `Integration` with the same integrator; the synchronization is kept |
| `integration` | the integrator asks for the merge into the integration branch | nothing is merged; the card stays in `Integration` with the same integrator |

In integration it runs before the merge, the last moment when a refusal can still stop the card. It also runs right after the synchronization, so that a refusal comes before the tests and not after them.

In analysis the user is asked to approve the last file only after the command passed, and the approval does not run it again. A revision of that file does. When the user skips the remaining files while an earlier one awaits approval, the approval completes the analysis and the command does not run in that phase.

It runs for task cards and merge requests, also when they change only documentation, in every phase the card goes through. A phase skipped with a `Workflow` item has no check, and no other item skips it, `skip focused tests` included. It does not run:

- when the card does not go on because its work is finished: a review report, a test failure, a block, a card on `HOLD` or given back. This includes the third review report, which sends the card to `Integration`, where the command runs as usual;
- when the implementer hands over the revised plan, which does not end the phase;
- for normalization, which has no agent, and for question cards, which have no work to hand over. A question that becomes a task is checked from then on.

### 2.3 What a refusal does

The agent gets the reason the command printed. A refusal moves no card, adds no label or comment, and counts neither as a review round nor as a test failure. What follows depends on the phase:

- **Analysis and implementation:** the agent corrects the branch with a new commit and tries again. No earlier commit has to be rewritten.
- **Review:** the reviewer changes nothing on the branch, so it reports the refusal as a problem in a review report. The report counts like any other, and the card goes where the report sends it ([workflow F§6.6](workflow_spec_functional.md#66-review)).
- **Integration:** the integrator makes a small and safe correction itself, such as raising a version. A correction made after the tests gives the branch a new tip, which goes through the tests and the verification the card requires before it is merged, as today. When the correction is real implementation work, the integrator reports it exactly as it reports failed tests ([workflow F§6.7](workflow_spec_functional.md#67-integration)), with the refusal as the summary: only this return counts as a test failure, with its comment and its limit of three.

A merge request stays a plain merge when the only commit added to it is one that satisfies the check, such as a version increment. An agent that finds the command itself broken (for example a missing program) reports it as an error on the card, as for any other obstacle that needs the user.

## 3. The check of this repository

### 3.1 The rule

This repository sets the phase check to a small script of its own. The script checks the version in `impl` and `integration` and passes in `analysis` and `review`: an analysis does not change the program, and a review leaves the branch as the implementation check passed it. It compares the card branch with the point where it last met its integration branch, which after a synchronization is the integration branch itself.

1. **What needs a new version.** The installed program is everything in the `kankan` folder, documentation in it included, such as the agents' skills. Its packaging is `pyproject.toml`, whatever is changed in it. A branch that in the end leaves both as they were passes, also when a commit changed them and a later one undid it: changes only to tests, to `deploy`, to `kankan.tune` or to documents outside the `kankan` folder need no increment.
2. **The version of the branch is higher.** Otherwise the version on the card branch must be higher than the one it is compared with, number by number (`0.3.10` is higher than `0.3.9`).
3. **No commit is left out.** Each commit that changes the program or its packaging must raise the version above that of the commit before it, or have a later commit built on it that does. One later commit can cover several earlier ones. In a branch that is not otherwise unchanged, this includes a change that a later commit undoes.

A merge covers the commits it brings together when its version is above all the versions it merges. Taking over the higher of them covers nothing. A merge is never itself one of the commits at fault, also when conflicts were resolved in it, but rule 2 applies to its result. Commits already on the integration branch are not examined.

### 3.2 The messages

- The message lists each commit at fault under rule 3 with its short hash and its title.
- When the version is not higher (rule 2), it gives both versions and the name of the integration branch. This can happen without any commit at fault, as in test 18 of [§5](#5-acceptance-tests). The version given for the integration branch is its current one. When the card branch last met it at another version, the message says that the card's version is not higher than the one there.
- It always says what to do: raise `kankan/VERSION` in a new commit, above the highest of these versions (the card branch's, the integration branch's current one and the one where the two last met), without rewriting the existing commits.
- When an increment is needed and the version on the card branch is missing or is not three numbers separated by dots, the message says that instead. When it is the version where the two branches last met that is not valid, any valid version on the card branch counts as higher.

### 3.3 Reviewers

The rule in the instructions of this repository is reworded to match [§3.1](#31-the-rule). It says that kankan checks the increment, so reviewers and teammates do not report a missing one. They follow it also in the short time before the check applies ([§3.4](#34-from-when-it-applies)).

### 3.4 From when it applies

The check starts when the user's checkout has both the setting and the script, and the installed kankan knows the setting. An older kankan reports the setting as unknown in `kankan status` and `kankan doctor` and otherwise ignores it. Cards already under way are then checked like the others, without having to bring anything into their branch first.

## 4. Out of scope

- Merges made by hand and the merge of `kankan release` into the user's branch.
- Raising the version automatically.
- Checking the other rules of `AGENTS.md`, such as the board requirements that go with a change of the board calls.
- A question about the new setting in `kankan init`.
- A different command or time limit for each phase: the one command can tell the phases apart.
- A command that runs after the merge, for example to announce it.

## 5. Acceptance tests

**Any project**

1. With the setting empty, every phase behaves as before.
2. With a command that notes the phase and the integration branch it is told and always passes, a card goes through all phases without a refusal: the notes are `analysis`, `impl`, `review`, `integration` and `integration`, in this order, each with the card's integration branch. With `skip review phase` ticked, `review` is missing; for a merge request that skips analysis and review the notes are `impl` and the two `integration`.
3. With a command that prints `no changelog entry` and fails in `impl`, the implementer declares a card done: it is refused with that text, the card stays in `Implementation` with the same agent, and it gets no comment or label. After a new commit that satisfies the command, the same declaration moves the card to `Review`.
4. The same holds for a merge request declared done as a plain merge, and for a card with `skip focused tests` ticked, alone or together with `skip full test suite and kankan verify`, or with `skip review phase` ticked.
5. With a command that fails in `analysis`, the functional specification is attached and approved as usual. The last file is refused with the reason: it is not attached and the user is not asked to approve it. After a commit that satisfies the command, it is attached and its approval completes the analysis without another run. With all files skipped, a refusal keeps the card in `Analysis`.
6. With a command that fails in `review`, a reviewer that found no problems is refused: the card stays in `Review`, without a comment. The reviewer sends a report with the reason: the card goes to the top of `Implementation` with `review_1.md`. A report is accepted without running the command.
7. The implementer hands over the revised plan, and a question card is answered and closed: the command does not run.
8. A branch passes in implementation and no longer satisfies the command once the integration branch is merged into it: the integrator is told right after the synchronization, before any test. When it goes on without correcting the branch, or with a correction that still does not satisfy the command, the merge is refused and the integration branch does not move. After a new commit that satisfies the command, the card is integrated. None of these refusals adds a comment or changes the review and test counters.
9. The same as test 8 when the synchronization has conflicts: the integrator is told once they are resolved and committed, before any test.
10. The integrator returns a refused card to `Implementation`: the card gets the comment `kankan: tests failed (1/3)` with the reason of the refusal.
11. A command that never ends is stopped after 2 minutes and refuses, saying that it ran out of time.
12. A command that passes but leaves a new file in the worktree does not let the card go on until the file is removed.
13. The setting is changed in the user's checkout while an agent works: the next declaration uses the new command.
14. A merge request refused by the check gets one commit that satisfies it, and is then declared done as a plain merge: it goes to `Integration`.

**This repository**

15. A card with two commits that change the program, neither raising the version, is refused with a message that lists both and gives the two versions. When the first raises it and the second does not, the message lists only the second. When the second raises it and the first does not, the card passes.
16. A third commit that only raises the version makes a refused card pass, with the earlier commits untouched.
17. A card that changes only tests, `deploy`, or documents outside the `kankan` folder passes without an increment. One that changes only a skill text in the `kankan` folder, or only `pyproject.toml`, is refused without one. One that changes the program and then undoes the change passes.
18. Two cards both raise the version from `0.3.32` to `0.3.33`, and the first is integrated. When the second is synchronized without conflicts, its integrator is told that `0.3.33` is not higher than the `0.3.33` of the integration branch. After raising it to `0.3.34` it is integrated.
19. A card whose version is already higher than the integration branch's resolves a conflict in the program while merging it: no further increment is asked for.
20. A card branch created before the script existed is checked by it.
21. A merge request brings a branch with several commits that change the program without raising the version: it is refused with their list, and one commit that raises the version above the integration branch's makes it pass.
22. A card that changes the program and leaves `kankan/VERSION` with the text `0.4` is refused with a message about the invalid version.
23. The script passes in `analysis` and `review` whatever the branch contains: a card moved back to `Analysis` with program changes and no increment can still complete its analysis, and is refused at the end of its implementation.
