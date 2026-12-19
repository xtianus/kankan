# Tests run and checked by partners — technical specification (not implemented)

**Implements:** [`partner-tests_spec_functional.md`](partner-tests_spec_functional.md) (F below).
**Base:** [strong-weak T](strong-weak_spec_technical.md), in particular [T§4](strong-weak_spec_technical.md#4-the-workflow-item-and-the-task), [T§5](strong-weak_spec_technical.md#5-the-kankan-partner-command), [T§6.2](strong-weak_spec_technical.md#62-modes) and [T§12](strong-weak_spec_technical.md#12-skills); [skills T§3](workflowskills_spec_technical.md#3-effective-skills), [T§4.3–§4.5](workflowskills_spec_technical.md#43-kankan-implementation), [T§6](workflowskills_spec_technical.md#6-the-task) and [T§12](workflowskills_spec_technical.md#12-test-strategy); [test-runs T](test-runs_spec_technical.md). The changes are listed in [§9](#9-changes-to-the-current-specification).

## 1. Overview

The partner machinery of strong-weak collaboration is already phase-independent below the command layer: attempts, the runner, the partner lock, the waits that keep the lead's cache warm, the ending of partners at `yield`, at an immediate stop, at `instance recover` and at a crash, the deferral of a stalled lead's reassignment and the refusal of agent commands run by a partner all key on the instance and its task, never on the phase. Three places tie partners to implementation, and this feature opens them to review and integration:
1. the registration of the `partner` command (`agentcmds.COMMANDS`, phase `impl` only);
2. the task's choice `partners_enabled` (`agentcmds.partners_enabled`, `None` outside `impl`), which reads the single item `messages.PARTNERS_SKIP_OPTION`;
3. the releasing-command check (`agentcmds._partners_checked`, `impl` only, with a set of command names that lacks the review and integration commands).

Everything else is skill text: kankan does not check that a test run was given to a partner (F§8). The `Partner outcome:` note stays a plain `kankan note`.

## 2. The `Workflow` items

**Implements F§3.1.** `checklists.WORKFLOW_ITEMS` gains `skip partner in review` and `skip partner in integration`, in that order, right after `skip partner in implementation`. Normalization, the workflow defaults `workflow.skip-partner-in-review` and `workflow.skip-partner-in-integration` (`tune`, generated from the tuple, default `no`), `kankan init`'s seeding of settings and the user manual's settings reference come from that tuple, as for every item. The new items have no former name. Cards normalized earlier lack them and follow the workflow default through `checklists.option`; normalization adds them to such cards as it adds any missing fixed item, with no endpoint beyond those already listed in [`kanban_requirements.md`](kanban_requirements.md) (C7, and the item creation and update kankan already uses), so that file does not change.

`messages.PARTNERS_SKIP_OPTION` becomes the template `skip partner in {phase}`, formatted with `messages.PHASE_NAMES[phase]` like `TEAMREVIEW_SKIP_OPTION`. `checklists.FORMER_NAMES` keeps its single entry for the implementation item.

## 3. The task's choice

**Implements F§2.** `agentcmds.PARTNER_PHASES = ("impl", "review", "integration")`. `partners_enabled(task, phase, kind, options)` returns `None` unless the phase is in `PARTNER_PHASES` and the kind in `PARTNER_KINDS` (`task`, `merge_request`, unchanged); otherwise the value frozen in the task, or `not options[PARTNERS_SKIP_OPTION.format(phase=PHASE_NAMES[phase])]`. Freezing at the first `task` or `partner` command of the task is unchanged ([strong-weak T§4](strong-weak_spec_technical.md#4-the-workflow-item-and-the-task)), so an edit of the item applies from the next task of its phase (F§3.1). `workflow.partners` in `kankan task` follows it in every partner phase; it stays false for question cards and in analysis.

`messages.PARTNER_SKIPPED` and `PARTNER_SKIPPED_REASON` name the phase's item (formatted at use). `partner list` computes `skipped` from the frozen choice as today.

Usability (F§2) is `workflow.partners` true and `partner list`'s `available` not empty at the moment of the attempt: `partners.availability` already applies the rules of [strong-weak T§5](strong-weak_spec_technical.md#5-the-kankan-partner-command) and [devin-harness T§8](devin-harness_spec_technical.md#8-free-models) (installed, logged in, no limit, model check passed, still free, not excluded by an earlier failure of the task), and is evaluated at each `list` and `start`.

## 4. The `partner` command and the releasing commands

**Implements F§3 and F§3.2.** `Command("partner", PARTNER_PHASES, TASK_KINDS)`. `start` keeps its checks; its refusal when `partners_enabled` is false names the phase's item. `PARTNER_HELP` drops "of an implementation" (`start, wait for and stop partners that take subtasks of a task`).

`partner continue` ([partner-continue T](partner-continue_spec_technical.md)) is a subcommand of the same command and follows its phases. `PARTNER_RELEASING` gains the commands of the other phases that give the card on or change the tested tip: `changes` (review), `tests-failed`, `verify`, `integrate` and `sync` (integration, and `sync` of a merge request in implementation). `_partners_checked` applies when the phase is in `PARTNER_PHASES` instead of only `impl`. These commands then refuse with `needs_action` while an attempt of the task is active, under the partner lock, exactly as `done` does ([strong-weak T§5](strong-weak_spec_technical.md#5-the-kankan-partner-command)); this enforces F§4.1's rule that the final run ends before the card goes on and that no partner works while kankan verifies or merges a tip. `yield`, `block`, `ask` and `fail`, already in the set, cover review and integration through the same change. The refusal of every agent command run by a partner ([strong-weak T§9](strong-weak_spec_technical.md#9-refusing-agent-commands)) is unchanged and phase-independent.

The commands that need no change, since they key on the instance and task: `partner wait` and its cache-warm deadline ([strong-weak T§7](strong-weak_spec_technical.md#7-waits-and-the-leads-cache)), `partner stop`, `partners.end_attempts` at an immediate stop, recovery and the launcher's cleanup, and the stop barrier of a stalled lead's reassignment ([limit-reassign T](limit-reassign_spec_technical.md)). The tests of [§8](#8-tests) prove this for a reviewer and an integrator.

## 5. The partner's prompt

**Implements F§4.2.** `messages.PARTNER_PREAMBLE` stops calling the lead an implementer: "A kankan agent (the lead: the card's implementer, reviewer or integrator) hands you one subtask of its card. You are not the lead: …". `messages.PARTNER_RULES`, shared by `PARTNER_PREAMBLE` and the continuation's `PARTNER_CONTINUE_PREAMBLE` ([partner-continue T](partner-continue_spec_technical.md)), gains a paragraph for test runs, so that every partner, a continued one included, reports them the same way whatever the brief says:
- when the brief asks only for a test run, change no tracked file and leave only files the repository ignores;
- report the command, the tested state (`git rev-parse HEAD`, and whether `git status --porcelain` showed uncommitted changes), the verdict supported by the output, the counts when the test runner shows them, and each failing test with its error and likely cause;
- run a failing test suspected to come from the machine's load once more on its own, and report both results, the run's verdict unchanged.

The context file and the modes ([strong-weak T§6.2](strong-weak_spec_technical.md#62-modes)) do not change: the context comes from the task data, which exists in every phase. A same-harness reviewer or integrator forks its own conversation as an implementer does.

## 6. Skills

**Implements F§1, F§4, F§5.** `tune.PHASE_SKILLS` gives `kankan-partners` to review (`("kankan-review", "kankan-partners")`) and integration (`("kankan-integration", "kankan-partners")`); `kankan.tune` override and extension folders already exist for the skill. The skill texts:

- **`kankan-partners`** keeps its delegation steps for implementers and gains a section **Test runs**, for every phase: when `workflow.partners` is true and `kankan partner list` has an available type, every test run the phase's skill asks for is an attempt; the brief names the tests, the tested state, the rule that the attempt changes no file, and the report wanted (§5); while it runs, neither the lead nor another attempt changes files those tests depend on; the final run is on the committed tip with no other attempt active; a report of failing tests is a result, an attempt that fails (status `failed`, `timeout`, `stopped` or `lost`, a partner that could not run the tests, or an unclear report) gets the skill's one retry, which is a correction continuation (`kankan partner continue`) or a fresh attempt by the rules the skill already gives for any subtask, then the lead runs the tests itself; the lead also runs them itself when no type is available at the moment of an attempt or its retry; it judges a failure that may come from load from the report and may give the same run once more; after a failed attempt left files behind, it restores the tested state; it never reruns tests to confirm a report it can judge. A section **In review and integration** says that partners only run tests there, that the reviewer leaves the worktree clean at the reviewed commit, and that the integrator gives tests only when the refreshed `workflow.tests` asks it to run some. The outcome-note step gains the `test runs: <p> by partners, <s> taken over` line with its counting rules (F§5), and says that each task posts one note, after its last test run and before the command that gives the card on, and that a reviewer that ran no tests or an integrator with no tests posts none.
- **`kankan-implementation`**: step 4 no longer puts the outcome note before the commit that precedes team review; the note follows the last test run of step 8 and precedes `done`. Step 8 ("Run the tests `workflow.tests` allows") gives them to partners as `kankan-partners` says when `workflow.partners` is true. The merge-request section gives a plain merge's tests to a partner too (when `workflow.partners` is true) and posts the short note of F§5 before `done --skip-review`.
- **`kankan-review`**: step 3 gives each test run to a partner as `kankan-partners` says when `workflow.partners` is true; before `done` or `changes`, no attempt is active and, when it ran tests, the note is posted.
- **`kankan-integration`**: step 2 gives the tests to a partner when `workflow.partners` is true; step 3 builds the `tests-failed` summary from the partner's report; the note is posted once, after the last run, before `tests-failed` or `done`; after `main_moved`, the new tip is tested again by a partner when the refreshed policy asks for tests.
- **`kankan-workflow`**: the "Tests" section says that `workflow.partners` true means the tests are run through partners as `kankan-partners` says.

The skill-text test ([skills T§12](workflowskills_spec_technical.md#12-test-strategy), `tests/test_skill_files.py`) requires `test runs:` in `kankan-partners` and `kankan-partners` in the review and integration skills.

## 7. Documentation

The user manual's `Partner Agents` paragraph ([§4.2](../docs/user-manual.md#42-model-effort-team-review-and-partners)) says that reviewers and integrators use partners for their tests and that every phase's tests go to a partner when one is usable, names the two new items, and its skills table describes `kankan-partners` as delegation and partner test runs. The settings reference lists the two new workflow keys (generated rows are checked by the existing test). `kankan.tune/config.properties` gains the two commented keys. `kankan/VERSION` is incremented.

## 8. Tests

- **Items and settings** (`tests/test_checklists.py`, `tests/test_normalize.py`, `tests/test_tune_settings.py`): the tuple's order; normalization adds the two items with their defaults; a card without them follows `workflow.skip-partner-in-review` / `-integration`; the generated settings rows.
- **Task** (`tests/test_task_json.py`): `workflow.partners` in review and integration for task and merge-request cards, false when the phase's item is ticked or defaults to ticked, independent of the other phases' items, false for question cards and analysis; frozen at the first read and unchanged by a later edit in the same task.
- **Command** (`tests/test_partners.py`): `partner list|start|wait|stop` accepted in review and integration; `start` refused with the phase's item named when skipped; `changes`, `tests-failed`, `verify`, `integrate` and `sync` refused while an attempt is active and accepted once it ended; the preamble's lead wording and test-run paragraph.
- **Phase-independent paths** (`tests/test_partner_ending.py`, `tests/test_limit_reassign.py`): an active attempt of a reviewer and of an integrator ended by an immediate stop and by `instance recover`; a stalled integrator's reassignment deferred while its attempt runs.
- **Skills** (`tests/test_skill_files.py`, `tests/test_effective_skills.py`): the new required phrases; `PHASE_SKILLS` of review and integration list `kankan-partners`.
- **Acceptance** (`tests/test_partners_e2e.py`, indexed in `tests/test_acceptance_index.py`): F§7 items 4, 5, 6, 11, 12 and 13 through the agent command line with the fake partner; items about what the lead decides (1–3, 7–10) are skill behaviour, checked by the skill-text test and by the live run of [developer manual §3.5](../docs/developer-manual.md#35-live-run-with-real-agents).

## 9. Changes to the current specification

- **[strong-weak T§4](strong-weak_spec_technical.md#4-the-workflow-item-and-the-task):** the choice exists in review and integration, with one item per phase ([§2](#2-the-workflow-items), [§3](#3-the-tasks-choice)).
- **[strong-weak T§5](strong-weak_spec_technical.md#5-the-kankan-partner-command):** `partner` registered in three phases; the releasing set and its phases ([§4](#4-the-partner-command-and-the-releasing-commands)).
- **[strong-weak T§6.2](strong-weak_spec_technical.md#62-modes):** the preamble's wording and its test-run paragraph ([§5](#5-the-partners-prompt)).
- **[strong-weak T§12](strong-weak_spec_technical.md#12-skills) and [skills T§3](workflowskills_spec_technical.md#3-effective-skills), [T§4.1](workflowskills_spec_technical.md#41-kankan-workflow), [T§4.3–§4.5](workflowskills_spec_technical.md#43-kankan-implementation):** `PHASE_SKILLS` and the skill texts ([§6](#6-skills)).
- **[skills T§6](workflowskills_spec_technical.md#6-the-task):** `workflow.partners` in review and integration.
- **[skills T§12](workflowskills_spec_technical.md#12-test-strategy):** the phrases the skill-text test requires.
