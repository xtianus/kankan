# Branch check, and the version increment of this repository — functional specification (not implemented)

A project can give kankan a command of its own that checks a card's branch. kankan runs it when the implementer declares the card done and again during integration, and does not let the card go on while the check fails. This repository uses it to stop a card that changes the installed program without a new version number.

Changes [workflow F§6.5](workflow_spec_functional.md#65-implementation-and-the-implementer-label), [workflow F§6.7](workflow_spec_functional.md#67-integration), [workflow F§9.1](workflow_spec_functional.md#91-steps-and-guarantees), [operations F§2.5](workflowops_spec_functional.md#25-workflow-customization) and [operations F§9.2](workflowops_spec_functional.md#92-version).

## 1. Problem

Every commit that changes the installed program must raise the version, but nothing checks it. The reviewer finds the omission and the card makes another round for one line. Applied to the last 80 merges into `kankan-agents`, the rule of [§3](#3-the-check-of-this-repository) finds 10 that broke it. In 4 of them the program changed while the version stayed the same, so two different programs had one number. This also happens when nobody forgets anything: two cards raise the version to the same number, and Git merges the two identical edits without a conflict.

kankan serves other projects too, which have other rules or none, so the rule itself does not belong in kankan.

## 2. The branch check

### 2.1 The setting

A new setting of `kankan.tune`, `branch_check_command`, holds a shell command. It is empty by default: kankan then checks nothing and behaves as before. Like the other settings it can be changed at any time, also while agents run, and a clone can override it in its local file.

The command runs in the card's worktree, with the card branch checked out and everything committed. kankan tells it the name of the card's integration branch and where the user's checkout is, so a project can keep a script beside its settings and have every card checked by the same copy, whatever its branch contains. The user manual describes both.

The command passes by ending successfully. Any other ending is a refusal, and what the command printed is the reason. A command that runs for more than 2 minutes is stopped and counts as a refusal: the check is meant for quick rules, while tests have their own setting.

### 2.2 When it runs

| Moment | When the check refuses |
|---|---|
| The implementer declares a card done, whether the card goes to `Review` or straight to `Integration` | the card stays in `Implementation` with the same implementer |
| The integrator has synchronized the card branch with its integration branch, before the tests; when there were conflicts, once they are resolved and committed | the card stays in `Integration` with the same integrator; the synchronization is kept |
| The integrator asks for the merge into the integration branch | nothing is merged; the card stays in `Integration` with the same integrator |

It runs for every card with a branch to integrate: task cards, merge requests and cards that change only documentation. No `Workflow` item skips it, `skip all tests` included. The command decides what each branch must satisfy.

### 2.3 What a refusal does

The agent gets the reason the command printed and is told to correct the branch with a new commit and try again. No earlier commit has to be rewritten. A refusal moves no card, adds no label or comment, and counts neither as a review round nor as a test failure.

The integrator makes a small and safe correction itself, such as raising a version. A correction made after the tests gives the branch a new tip, which goes through the tests and the verification the card requires before it is merged, as today. When the correction is real implementation work, the integrator reports it exactly as it reports failed tests ([workflow F§6.7](workflow_spec_functional.md#67-integration)), with the refusal as the summary: only this return counts as a test failure, with its comment and its limit of three.

A merge request stays a plain merge when the only commit added to it is one that satisfies the check, such as a version increment. An agent that finds the check itself broken (for example a missing program) reports it as an error on the card, as for any other obstacle that needs the user.

## 3. The check of this repository

### 3.1 The rule

This repository sets the branch check to a small script of its own. It compares the card branch with the point where it last met its integration branch, which after a synchronization is the integration branch itself.

1. **What needs a new version.** The installed program is everything in the `kankan` folder, documentation in it included, such as the agents' skills. Its packaging is `pyproject.toml`, whatever is changed in it. A branch that in the end leaves both as they were passes, also when a commit changed them and a later one undid it: changes only to tests, to `deploy`, to `kankan.tune` or to documents outside the `kankan` folder need no increment.
2. **The version of the branch is higher.** Otherwise the version on the card branch must be higher than the one it is compared with, number by number (`0.3.10` is higher than `0.3.9`).
3. **No commit is left out.** Each commit that changes the program or its packaging must raise the version above that of the commit before it, or have a later commit built on it that does. One later commit can cover several earlier ones. In a branch that is not otherwise unchanged, this includes a change that a later commit undoes.

A merge covers the commits it brings together when its version is above all the versions it merges. Taking over the higher of them covers nothing. A merge is never itself one of the commits at fault, also when conflicts were resolved in it, but rule 2 applies to its result. Commits already on the integration branch are not examined.

### 3.2 The messages

- The message lists each commit at fault under rule 3 with its short hash and its title.
- When the version is not higher (rule 2), it gives both versions and the name of the integration branch. This can happen without any commit at fault, as in test 13 of [§5](#5-acceptance-tests).
- It always says what to do: raise `kankan/VERSION` in a new commit, above the higher of the two versions, without rewriting the existing commits.
- When an increment is needed and the version on the card branch is missing or is not three numbers separated by dots, the message says that instead. When it is the integration branch's version that is not valid, any valid version on the card branch counts as higher.

### 3.3 Reviewers

The rule in the instructions of this repository is reworded to match [§3.1](#31-the-rule). It says that kankan checks the increment, so reviewers and teammates do not report a missing one. They follow it also in the short time before the check applies ([§3.4](#34-from-when-it-applies)).

### 3.4 From when it applies

The check starts when the user's checkout has both the setting and the script, and the installed kankan knows the setting. An older kankan reports the setting as unknown in `kankan status` and `kankan doctor` and otherwise ignores it. Cards already under way are then checked like the others, without having to bring anything into their branch first.

## 4. Out of scope

- Merges made by hand and the merge of `kankan release` into the user's branch.
- Raising the version automatically.
- Checking the other rules of `AGENTS.md`, such as the board requirements that go with a change of the board calls.
- A question about the new setting in `kankan init`.

## 5. Acceptance tests

**Any project**

1. With the setting empty, implementation, synchronization and integration behave as before.
2. With a command that prints `no changelog entry` and fails, the implementer declares a card done: it is refused with that text, the card stays in `Implementation` with the same agent, and it gets no comment or label. After a new commit that satisfies the command, the same declaration moves the card to `Review`.
3. The same holds for a merge request declared done as a plain merge, and for a card with `skip all tests` or `skip review phase` ticked.
4. A branch passes in implementation and no longer satisfies the command once the integration branch is merged into it: the integrator is told right after the synchronization, before any test. When it goes on without correcting the branch, or with a correction that still does not satisfy the command, the merge is refused and the integration branch does not move. After a new commit that satisfies the command, the card is integrated. None of these refusals adds a comment or changes the review and test counters.
5. The same as test 4 when the synchronization has conflicts: the integrator is told once they are resolved and committed, before any test.
6. The integrator returns a refused card to `Implementation`: the card gets the comment `kankan: tests failed (1/3)` with the reason of the refusal.
7. A command that never ends is stopped after 2 minutes and refuses, saying that it ran out of time.
8. The setting is changed in the user's checkout while an agent works: the next declaration uses the new command.
9. A merge request refused by the check gets one commit that satisfies it, and is then declared done as a plain merge: it goes to `Integration`.

**This repository**

10. A card with two commits that change the program, neither raising the version, is refused with a message that lists both and gives the two versions. When the first raises it and the second does not, the message lists only the second. When the second raises it and the first does not, the card passes.
11. A third commit that only raises the version makes a refused card pass, with the earlier commits untouched.
12. A card that changes only tests, `deploy`, or documents outside the `kankan` folder passes without an increment. One that changes only a skill text in the `kankan` folder, or only `pyproject.toml`, is refused without one. One that changes the program and then undoes the change passes.
13. Two cards both raise the version from `0.3.32` to `0.3.33`, and the first is integrated. When the second is synchronized without conflicts, its integrator is told that `0.3.33` is not higher than the `0.3.33` of the integration branch. After raising it to `0.3.34` it is integrated.
14. A card whose version is already higher than the integration branch's resolves a conflict in the program while merging it: no further increment is asked for.
15. A card branch created before the script existed is checked by it.
16. A merge request brings a branch with several commits that change the program without raising the version: it is refused with their list, and one commit that raises the version above the integration branch's makes it pass.
17. A card that changes the program and leaves `kankan/VERSION` with the text `0.4` is refused with a message about the invalid version.
