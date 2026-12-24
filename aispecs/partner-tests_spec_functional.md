# Tests run and checked by partners — functional specification

This feature makes partners ([strong-weak F](strong-weak_spec_functional.md)) run and check every test run of the implementation, review and integration phases whenever a partner can be used. It amends [strong-weak F§1](strong-weak_spec_functional.md#1-scope), [F§4](strong-weak_spec_functional.md#4-when-the-lead-delegates), [F§5](strong-weak_spec_functional.md#5-the-hand-off), [F§7](strong-weak_spec_functional.md#7-suspension-hold-stops-and-limits), [F§8](strong-weak_spec_functional.md#8-what-the-user-sees) and [F§12](strong-weak_spec_functional.md#12-out-of-scope), [skills F§3.3](workflowskills_spec_functional.md#33-kankan-implementation), [F§3.4](workflowskills_spec_functional.md#34-kankan-review), [F§3.5](workflowskills_spec_functional.md#35-kankan-integration) and [F§5](workflowskills_spec_functional.md#5-what-agents-do), and [workflow F§6.6](workflow_spec_functional.md#66-review) and [F§6.7](workflow_spec_functional.md#67-integration). The changes are listed in [§9](#9-changes-to-the-current-specification).

## 1. Scope and decisions

With the suite warden on, full test runs do not go to partners ([suite warden F§2](suitewarden_spec_functional.md#2-which-test-runs-take-a-ticket)).

The card's author accepted these decisions:
1. The rule covers the implementer, the reviewer and the integrator. Reviewers and integrators gain partners, used only to run and check tests ([§3](#3-partners-in-review-and-integration)).
2. A plain merge also gives its tests to a partner, and posts a short `Partner outcome:` note ([§5](#5-what-the-user-sees)).
3. Every test run goes to a partner, the last run before the card leaves the phase included. The partner reads the output and reports the result. The agent that asked for it (the **lead**, whatever its phase) never runs the tests again to confirm them. It runs them itself only when no partner is usable or two attempts at the same run have failed ([§4.3](#43-failed-attempts-and-taking-over)).
4. Two new `Workflow` items, `skip partner in review` and `skip partner in integration`, turn partners off in those phases, as `skip partner in implementation` does in implementation ([§3.1](#31-the-workflow-items)).

**Terms.** A **test run** is one execution of tests that the phase's agent would otherwise start itself: the whole suite, a group of tests or a single test. The tests a partner runs inside a subtask whose goal is to change files (for example the tests of the module it writes) are part of that subtask, as today, and are not test runs in this sense. A **test attempt** is an attempt ([strong-weak F§1](strong-weak_spec_functional.md#1-scope)) whose only goal is a test run.

## 2. When a partner is usable

A partner is usable in a task when all of these hold:
- the task is an implementation task that delegates ([strong-weak F§4](strong-weak_spec_functional.md#4-when-the-lead-delegates)), including a plain merge for its test runs, or a review or integration task of a task or merge-request card;
- the card does not tick the `Workflow` item of the task's phase: `skip partner in implementation` ([strong-weak F§3](strong-weak_spec_functional.md#3-the-workflow-item)), `skip partner in review` or `skip partner in integration` ([§3.1](#31-the-workflow-items));
- at least one type ticked on `Partner Agents` is available to the task by the rules that already decide which partners a lead may use ([strong-weak F§2](strong-weak_spec_functional.md#2-choosing-the-partners), [devin-harness F§7](devin-harness_spec_functional.md#7-free-models)): for example installed, logged in, not at a usage limit, with a passed model check, still free when only free types are allowed, and not dropped earlier in the task after a usage limit, a logout or a failure to start.

Usability is judged each time the lead starts a test attempt, a retry included, so a change of `Partner Agents` or of a type's availability during the task applies to the next attempt.

When no partner is usable, the agent runs its tests itself, as before this feature. Question cards, analysis and team review teammates are not concerned ([§8](#8-out-of-scope)).

## 3. Partners in review and integration

Reviewers and integrators use the same `Partner Agents` card, the same available types, the same parallel limit (`partner_max_parallel`) and time limit (`partner_timeout_minutes`) as implementers. Their partners only run tests: a reviewer or an integrator never hands a partner any other work.
- **Review.** The reviewer runs only the tests the card's test policy allows and only when it needs them to judge the change, as before ([workflow F§6.6](workflow_spec_functional.md#66-review)); each such run goes to a partner. The reviewer still changes nothing on the branch, and neither does its partner.
- **Integration.** After each synchronization, and whenever kankan asks it to read its task again, the integrator applies the test policy as it then stands ([test-runs F§2](test-runs_spec_functional.md#2-tests-in-each-phase)): when the policy asks it to run tests, it gives them to a partner on the synchronized tip; when the policy gives it none (verification by kankan, a merge that changes no file, documentation only, skipped tests), no partner runs. The tip it has kankan verify or merge is the one the partner tested. A failed run is reported as a test failure, with a summary made from the partner's report ([workflow F§6.7](workflow_spec_functional.md#67-integration)). When the integration branch moved and the integrator synchronizes again, the new tip is tested again by a partner when the policy still asks for tests. kankan's own verification ([workflow F§9.1](workflow_spec_functional.md#91-steps-and-guarantees)) is unchanged: kankan runs the project's test command itself, and no partner takes part in it.

### 3.1 The `Workflow` items

The `Workflow` checklist ([workflow F§4.3](workflow_spec_functional.md#43-card-checklists)) gains the items `skip partner in review` and `skip partner in integration`, on task and merge-request cards. Ticked, the reviewer or the integrator of the card runs its tests itself and posts no `Partner outcome:` note, as before this feature. Unticked, the default, it gives its test runs to partners. Like `skip partner in implementation`, each item is added by normalization with its workflow default ([ops F§2.5](workflowops_spec_functional.md#25-workflow-customization)), unticked unless the project's defaults say otherwise; a card without the item follows the default. Each is read when a task of its phase begins; a later edit applies from the next task of that phase. The three items are independent: ticking one leaves partners in the other phases. With no partner ticked on `Partner Agents`, every phase runs its tests itself whatever the items say.

### 3.2 What applies to every phase

Everything [strong-weak F§5–§7](strong-weak_spec_functional.md#5-the-hand-off) says about attempts applies to the partners of reviewers and integrators: the conversation copy or the context file, the refusal of every kankan agent command run by a partner (a partner cannot act on the card or advance its workflow), the keeping warm of the lead's prompt cache while it waits, the stopping of partners on `HOLD`, a suspension or a move of the card, the ending of partners with their instance, and usage limits.

## 4. Test attempts

### 4.1 The brief and the worktree

The lead's brief names the tests to run (the whole suite or which tests) and the state they test: a commit, or a commit with the uncommitted changes then in the worktree. A test attempt changes no tracked file and leaves no file the repository does not ignore: the outputs a test run normally writes and the repository ignores (caches, build outputs, logs) are allowed. While a test attempt runs, the lead and the other attempts change none of the files those tests depend on, so the tested state stays fixed; the last run before the card leaves the phase tests the committed tip, with no other attempt running and nothing uncommitted. The lead compares the worktree's state (the uncommitted changes and the untracked files) before and after each test attempt, leaving aside the files given to other running attempts: an attempt that changed a tracked file or left a file the repository does not ignore failed, even when its tests passed. When an attempt that failed left files behind, the lead restores the tested state before the retry or before giving the card on.

### 4.2 The partner's report

The partner runs the tests, reads their whole output and reports:
- the command it ran and the state it tested (the commit, and whether uncommitted changes were part of it);
- the verdict, passed or failed, supported by the output; the number of tests passed, failed, skipped and in error when the test runner shows them;
- for each failing test, its name, the error and the likely cause, when the output shows them;
- for each failing test, the kind of its error: about time, about unexpected state (both defined below), or not told by the output; the report quotes the values that show it;
- whether a failure looks caused by the machine's load rather than by the change: the partner runs such a test once more on its own before reporting, and gives the results of both runs.

The lead reads the report and judges it, and may read the attempt's saved output. It does not run the tests again to confirm a report it can judge. A report that leaves the result unclear (no command, no tested state, a verdict the output does not support, an output cut short) is a wrong result: the attempt failed.

**Failures that may come from load.** The verdict of the run is the verdict of the tests as the brief asked to run them: a failing test whose isolated rerun passes still makes the run fail. That pass does not show by itself that load caused the failure: a test that depends on what ran before it also passes alone. The lead judges the cause from the kind of error:
- **About time:** an expired wait or timeout, a passed deadline, or an event that had not happened yet when the test checked. Only such an error may be judged caused by load. When every failing test of the run has one, the lead may give the same run (the same tests on the same state) to a partner once more, as a new test run, and the newer run's verdict replaces the older one.
- **About unexpected state:** an extra or missing process, file, record or value that waiting would not change. It is not load, and the run is not repeated just to see whether it fails again.

When the output does not show whether waiting would have changed what the test found, the error does not tell.

The run is repeated for load only once. A test that fails in the same way in the repeated run does not fail because of load, whatever its error says.

When a failure is not caused by load, or its error does not tell:
- in implementation, the lead finds the cause before the next full run. When the report is not enough, it asks a partner for a run that records what earlier tests leave behind (processes, files, environment), on the smallest group of tests that reproduces the failure, or on the full suite when no smaller group does;
- in review and integration, the lead reports the failure as today and includes the evidence from the partner's report (in integration, the card goes back to `Implementation` as today).

The lead judges a run it took over ([§4.3](#43-failed-attempts-and-taking-over)) by the same rules, and a repeated run goes to a partner when one is usable at that moment ([§2](#2-when-a-partner-is-usable)), otherwise the lead runs it itself.

### 4.3 Failed attempts and taking over

A test run that ends with failing tests is a successful attempt: the tests failed, not the partner. The lead acts on the failures as before (fixes them in implementation, reports them in review and integration). A test attempt fails as any attempt does ([strong-weak F§4](strong-weak_spec_functional.md#4-when-the-lead-delegates)): it does not finish within `partner_timeout_minutes`, the partner says it could not run the tests, or its report is wrong or unclear. The lead then gives the same run once more, to the same or another type, with a corrected brief.

The lead runs the tests itself in exactly two cases: when no partner is usable at the moment it would start the attempt or its retry ([§2](#2-when-a-partner-is-usable)), and when two attempts at the same run have failed. That run is counted as taken over. A project whose test suite lasts longer than `partner_timeout_minutes` raises that setting, otherwise its full runs are taken over after two timeouts.

**Interruptions.** An attempt stopped because the card is given back (`HOLD`, a suspension, a move of the card) or because its lead is ended gives no result and counts as no attempt at that run: the next task of the card judges its own state and runs the tests that state needs, by the same rules. A test run left behind by a stalled lead is never a result its successor relies on.

## 5. What the user sees

The `Partner outcome:` note ([strong-weak F§8](strong-weak_spec_functional.md#8-what-the-user-sees)) gains the line `test runs: <p> by partners, <s> taken over`, after the line `taken over: <k> subtasks`, when the task had at least one test run. `<p>` counts the runs whose result came from a partner's report, reports of failing tests included; `<s>` counts the runs the lead made itself, whether two attempts failed or no partner was usable. Failed test attempts are counted in the per-type lines like any attempt. Each test run taken over is listed among the subtasks taken over, with its reason. Each task posts one note, covering all its runs (an integrator's runs after several synchronizations included), after its last test run and before the command that gives the card on: declaring the card done, sending a review report back, or reporting a test failure. An integrator posts it before asking kankan to verify, since a failed verification gives the card back; when a retry then runs more tests in the same task, it posts one more note, `Partner outcome (replaces the earlier note):`, counting every run of the task again.
- **Implementation:** as today, in every implementation task in which the lead delegates.
- **Plain merge:** when the merge has tests to run and the card does not tick `skip partner in implementation`, a note with only the partner types used, the `test runs:` line (runs taken over listed with their reason) and the partners left out; with no partner usable, `Partner outcome: no partner available` with the reasons and the `test runs:` line. The card then goes to `Integration` as a plain merge, as today. A plain merge ticking the item runs its tests itself and posts no note.
- **Review and integration:** a note when the task had at least one test run, with the same lines as in implementation; a reviewer or an integrator that ran no tests in the task posts none, whatever its policy says after a reread. When no partner was usable at any moment of the task, the note is `Partner outcome: no partner available` with the reasons, followed by the `test runs:` line.

## 6. Examples

1. A card with the full policy, in a project without a test command, and `claude-sonnet46-low` ticked on `Partner Agents`. The implementer, after its final commit and team review, gives the full suite to `claude-sonnet46-low`, which reports 812 passed, 0 failed; the implementer posts `Partner outcome:` with `test runs: 3 by partners, 0 taken over` and declares the card done. The reviewer has a partner run the tests of the changed module and sends the card on. The integrator synchronizes, has the partner run the full suite on the tip, and integrates that tip.
2. The partner reports one failing end-to-end test that times out, and that it passed when run alone: the run failed. The report says that the error is about time and quotes the expired wait. The implementer judges it caused by load and gives the same run to a partner once more; the new run passes and replaces the first. The implementer never runs the test itself.
3. After two earlier runs reported by partners, the final full run lasts longer than `partner_timeout_minutes` twice: the implementer runs the suite itself, and the note says `claude-sonnet46-low: 4 attempts, 2 failed`, `test runs: 2 by partners, 1 taken over`, and lists the final run as taken over with the reason `two timeouts`.
4. In the same project with a test command, the integrator's policy gives it no tests and kankan verifies the tip: no partner runs and the integrator posts no partner note.
5. A plain merge request whose merge changes files: the implementer has a partner run the tests and posts a note with the `test runs:` line before declaring it done as a plain merge.
6. A card ticking `skip partner in implementation`: the implementer runs its own tests and posts no note; its reviewer and integrator still give their tests to a partner. A card ticking `skip partner in integration` instead: the implementer and the reviewer use partners, and the integrator runs its tests itself with no note.
7. No partner is ticked on `Partner Agents`: every phase runs its tests itself; an implementer posts `Partner outcome: no partner available`, as today.
8. The full suite fails on one test that found 3 processes instead of 2, and the test passes when run alone. The partner reports unexpected state and quotes the extra process, which is older than the one the test started. The implementer does not repeat the suite: it has a partner run the tests that ran before the failing one, recording the processes each leaves behind, finds the test that left the process running, fixes it and only then has the full suite run again. An integrator would report the test failure at once, with the quoted process in its summary.

## 7. Acceptance tests

1. In an implementation task with a usable partner, every test run, the final one included, is a partner attempt; the lead runs no test itself unless no partner is usable or two attempts at that run failed; the `Partner outcome:` note has the `test runs:` line and is posted after the last run; in review and integration the note precedes sending the report back, reporting the test failure or declaring the card done, and covers every run of the task.
2. A test attempt that reports failing tests counts as successful; a test attempt that times out, reports it could not run, or returns an unclear report counts as failed; after two failures the lead runs the tests and the note counts the run as taken over with its reason.
3. A test attempt changes no tracked file and leaves no file the repository does not ignore; after a failed attempt left files behind, the lead restores the tested state before retrying; the final run tests the committed tip with no other attempt active.
4. A reviewer with a usable partner can start test attempts; it hands no other work to partners; its worktree stays clean at the reviewed commit; it posts the note when it ran tests and none otherwise.
5. An integrator with a usable partner has the synchronized tip tested by a partner; on failing tests it reports the failure with a summary taken from the report; after the integration branch moved, the new tip is tested again by a partner; kankan's verification runs as before without a partner.
6. Review and integration partners are refused every kankan agent command; they are stopped on `HOLD`, a suspension or a move of the card before the lead gives the card back, and ended with their instance by an immediate stop or a recovery.
7. A plain merge with tests gives them to a partner and posts a note with the `test runs:` line; a plain merge without tests posts no note.
8. With no partner usable (none ticked, none available, or the `Workflow` item of the phase ticked) each phase runs its tests itself, as before this feature.
9. A partner's report gives the command, the tested state and the verdict, with the counts and each failing test with its error when the test runner shows them; a test runner that shows only an exit status still gives a usable report; a failure suspected to come from load is rerun once on its own and the report gives both results; for each failing test the report says whether the error is about time or about unexpected state, or that the output does not tell, and quotes the values that show it.
10. A first attempt that ends with a usage limit is retried with another usable type; with no other usable type, the lead runs the tests itself at once.
11. An integrator whose policy changes after a synchronization (a merge that changes no file, a test command set or cleared) follows the new policy: it gives tests to a partner only when the policy asks it to run them, and the tip it integrates is the tip the partner tested.
12. `HOLD` during a test attempt: the attempt is stopped, no result is used, and the next task runs the tests again on its own state.
13. Normalization adds `skip partner in review` and `skip partner in integration` per the workflow defaults; ticked, the reviewer or integrator starts no partner and posts no `Partner outcome:` note, and the other phases are unaffected; a card without an item follows its default; an item edited while a task of its phase runs applies from the next task of that phase.
14. A pass in isolation alone is not evidence of load. When the errors of all failing tests are about time, the lead may have the same run repeated once; an error that shows unexpected state gets no repeated run; a test that fails in the same way in the repeated run is not judged a load failure.
15. For a failure that is not caused by load, or whose error does not tell, an implementer finds the cause before the next full run, and a reviewer or an integrator reports the failure with the evidence from the partner's report.

## 8. Out of scope

- kankan's verification run, which kankan itself performs.
- Tests run by question agents, by analysts and by team review teammates.
- Delegating work other than test runs in review and integration.
- Choosing partner types per phase or per card.
- kankan checking that a test run was really given to a partner: the skills say so, and the `Partner outcome:` note shows it.
- kankan checking how a lead judges a failure ([§4.2](#42-the-partners-report)): the skill says how.
- Running the full suite during team review, to save time: most team reviews lead to changes, which would waste that run.

## 9. Changes to the current specification

- **[strong-weak F§1](strong-weak_spec_functional.md#1-scope) and [F§12](strong-weak_spec_functional.md#12-out-of-scope):** partners are no longer used by implementers only; reviewers and integrators use them for test runs ([§3](#3-partners-in-review-and-integration)), and "delegation by reviewers or integrators" leaves the out-of-scope list for test runs.
- **[strong-weak F§4](strong-weak_spec_functional.md#4-when-the-lead-delegates):** running and reading tests is no longer something the lead may choose to delegate: every test run goes to a partner when one is usable ([§2](#2-when-a-partner-is-usable), [§4](#4-test-attempts)); a plain merge delegates its test runs.
- **[strong-weak F§5](strong-weak_spec_functional.md#5-the-hand-off):** the brief and report of a test attempt ([§4.1](#41-the-brief-and-the-worktree), [§4.2](#42-the-partners-report)); "the lead remains responsible for the test runs the card requires" now means it has them run by partners and judges their reports.
- **[strong-weak F§7](strong-weak_spec_functional.md#7-suspension-hold-stops-and-limits):** applies to the partners of reviewers and integrators.
- **[strong-weak F§8](strong-weak_spec_functional.md#8-what-the-user-sees):** the `test runs:` line, the note of a plain merge with tests, and the notes of review and integration ([§5](#5-what-the-user-sees)).
- **[skills F§3.3](workflowskills_spec_functional.md#33-kankan-implementation), [F§3.4](workflowskills_spec_functional.md#34-kankan-review) and [F§3.5](workflowskills_spec_functional.md#35-kankan-integration):** each skill gives its test runs to partners when one is usable; the review and integration skills name the partner skill for test runs.
- **[skills F§5](workflowskills_spec_functional.md#5-what-agents-do):** reviewers and integrators may start, wait for and stop partners, and post the `Partner outcome:` note.
- **[workflow F§4.3](workflow_spec_functional.md#43-card-checklists), [F§5.1](workflow_spec_functional.md#51-normalization) and [ops F§2.5](workflowops_spec_functional.md#25-workflow-customization):** the `Workflow` items `skip partner in review` and `skip partner in integration`, added by normalization with their workflow defaults ([§3.1](#31-the-workflow-items)).
- **[workflow F§6.6](workflow_spec_functional.md#66-review) and [F§6.7](workflow_spec_functional.md#67-integration):** the reviewer's and the integrator's tests are run by a partner when one is usable; the guarantees of [workflow F§9.1](workflow_spec_functional.md#91-steps-and-guarantees) are unchanged.
