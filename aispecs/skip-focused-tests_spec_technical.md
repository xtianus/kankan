# Skip focused tests — technical specification

Implements [skip-focused-tests F](skip-focused-tests_spec_functional.md). It amends [workflow T§4.3](workflow_spec_technical.md#43-checklists) and [T§10.2](workflow_spec_technical.md#102-verification-policy), [test-runs T§1](test-runs_spec_technical.md#1-the-policy-and-the-phases-tests), [suite warden T§12](suitewarden_spec_technical.md#12-task-and-skills), [skills T§4.3](workflowskills_spec_technical.md#43-kankan-implementation) and [T§6](workflowskills_spec_technical.md#6-the-task), and the fix card's instructions of [release F§5](release_spec_functional.md#5-the-fix-card).

## 1. Approach

The card's policy keeps its five values, and a card that skips only the focused tests has the policy `full`. What depends on the policy therefore needs no change: `verify_required`, the `Kankan-Tested` values, `policy_seen` with `verify_seen`, and the crash repair of `integrate`. The new case shows only in the tests that each phase's agent runs, and in one new field of the task for what `workflow.tests` cannot say: a full run without focused runs beside it.

## 2. The item and its former name

In `kankan/checklists.py`:

- `WORKFLOW_ITEMS` has `skip focused tests` in the place of `skip all tests`;
- `FORMER_NAMES` gains `skip focused tests` → `skip all tests`.

The second entry is the whole compatibility of [F§3](skip-focused-tests_spec_functional.md#3-cards-and-settings-of-earlier-versions), since the existing code is driven by that table: `checklists.option` reads the former box when the card lacks the new one, `normalize.wanted_items` adds the new item with the tick of the former (decided by `ensure_items` from the card it reads just before the write, since `wanted_items` gives the tick as a function of the card; if the former box is gone by then, the workflow default applies), and `tune.FORMER_KEYS`, derived from it, makes the former key an alias inside its own file and has `Settings.problems()` report it with `TUNE_RENAMED_KEY` for `doctor` and `status`. `init` reads the alias through `tune.file_value`. The setting `workflow.skip-focused-tests`, its description and its default come from `WORKFLOW_ITEMS`.

## 3. The policy and the phase's tests

In `kankan/integrate.py`, the constant `SKIP_FOCUSED` replaces `SKIP_ALL`, also in `OPTION_ITEMS`. After the rules on unchanged files and documentation, which stay first, `policy` gives:

| `SKIP_FOCUSED` | `SKIP_FULL` | Policy |
|---|---|---|
| off | off | `full` |
| on | off | `full` |
| off | on | `focused` |
| on | on | `none` |

`phase_tests` takes a fourth argument, `skip_focused`, without a default so that no caller forgets it. It changes one result: in review, the policy `full` gives `none` instead of `focused` when it is true. With the policy `focused` it is never true, and the other phases do not depend on it.

A tick of `SKIP_FOCUSED` during integration changes the policy only when `SKIP_FULL` is on (`focused` to `none`), so `_requirement_changed` already behaves as [F§1](skip-focused-tests_spec_functional.md#1-the-two-test-items) says and is unchanged.

## 4. The task

`agentcmds.task_data` passes `options[SKIP_FOCUSED]` to `phase_tests`. `options` comes from the same card read and the same settings read that `card_policy` uses: `card_policy` takes the settings from its caller, so a default saved in between cannot make the policy, the verification requirement and the field disagree. `verify` and `integrate` likewise read the settings once for their decision.

`kankan task` gains `workflow.skip_focused_tests`, a boolean in every phase: whether the option is on, from the card's box, the former box or the workflow default. The field is needed because `checklist` lists only the boxes that the card has. It says what the option is, not what to run: on a documentation-only card it can be true while `workflow.tests` is `none` for another reason.

## 5. Skills and messages

- **`kankan-workflow`:** the field in the task table. In "Tests": when `workflow.skip_focused_tests` is true, make no focused runs, neither yourself nor through partners or teammates. Full runs are unchanged, and so is what other rules attach to them: the run on a new tip after another synchronization and the repeat of the whole suite for load. There are two exceptions. In the repair of a failed full run or verification, while `workflow.tests` is `full`, the implementer runs the failing tests and those needed to find the cause and check the fix; with both items ticked `workflow.tests` is `none`, and the repair runs no tests. After a full run, in any phase, a failing test can be run again on its own to judge load. A card instruction that asks for more tests still prevails. The sentence on the full policy says that it gives reviewers `focused`, or `none` when `workflow.skip_focused_tests` is true.
- **`kankan-teamreview`, step 1:** the teammates' test policy is `none` when `workflow.skip_focused_tests` is true. Otherwise it stays as today: `focused` when `workflow.suite_warden` is true and `workflow.tests` is `full`, and `workflow.tests` in the other cases.
- **`kankan-implementation`, step 6:** the teammates get the test policy that `kankan-teamreview` derives from the refreshed task, instead of `workflow.tests` itself.
- **`kankan-partners`, the brief of a subtask:** no focused runs when `workflow.skip_focused_tests` is true, except to repair a failed full run or verification while `workflow.tests` is `full`, to run a failing test of a full run again on its own to judge load, or when a card instruction asks for them. A full run that the skill gives to a partner (suite warden off) is unchanged.
- **`kankan-review` and `kankan-integration`** follow `workflow.tests` and do not change.
- **`messages.RELEASE_CARD_INSTRUCTIONS`:** these are card instructions, so they would prevail over the option. They ask for the failing tests and, unless the card skips focused tests, those of what the agent changes ([F§5](skip-focused-tests_spec_functional.md#5-out-of-scope)).
- **`messages.INIT_SKIP_FULL_HINT`** takes the text of [F§2](skip-focused-tests_spec_functional.md#2-the-workflow-default).

## 6. Accepted limitations

- In a project's own `config.properties`, the commented documentation lines of `workflow.skip-all-tests` stay, because the maintenance of the file only adds the lines of missing keys. They have no effect. This repository's file is corrected by hand.
- kankan does not check that an agent makes no focused runs, as it does not check today which tests an agent runs.
- A card of an earlier version that is normalized again keeps its former box beside the new one, so its `Workflow` checklist needs one more place ([requirement C8](kanban_requirements.md)). When the checklist already has the 200 items Trello allows, the normalization cannot finish until the user deletes another item. Deleting the former box instead also frees a place, but the new item then takes the workflow default and not the tick of the former box.
- A fix card that `kankan release` created before the upgrade and that is still open keeps the instructions written in its description, which also ask for the tests of what the agent changes. Card instructions prevail over the option, so its agents may make these focused runs although the card or the project skips them, as they did before the upgrade. kankan does not rewrite the text of an existing card: the user can edit it.

## 7. Test strategy

Each acceptance test of [F§4](skip-focused-tests_spec_functional.md#4-acceptance-tests) gets its entry in `tests/test_acceptance_index.py`, which gains this specification in `SECTIONS`.

| F§4 test | Where | What is checked |
|---|---|---|
| 1 | `tests/test_normalize.py` | order and ticks of the items on a new card, with and without the default |
| 2, 3 | `tests/test_task_json.py`, `tests/test_integrate.py`, `tests/test_skill_texts.py` | the task of each phase with and without a test command, the merge and its trailer, the instructions on focused runs |
| 4, 5 | `tests/test_policy.py`, `tests/test_task_json.py`, `tests/test_integrate.py` | the policy of every combination, the tasks of every phase, the merges and their trailers |
| 6 | `tests/test_policy.py`, `tests/test_integrate.py` | documentation and unchanged files come before every combination of the items; their trailers |
| 7 | `tests/test_integrate.py` | the same tick on a full-suite card, which merges without a new task, and on one that skips the full suite, which is refused until the task is read |
| 8 | `tests/test_task_json.py`, `tests/test_normalize.py` | tasks of a card with the former box, alone and with the other item; the boxes after a new normalization, also when the former box is changed or deleted between its reads; the former box ignored beside the new one |
| 9 | `tests/test_checklists.py`, `tests/test_task_json.py` | an unticked former box prevails over the default `yes`, and the reviewer's task asks for focused tests |
| 10 | `tests/test_tune_settings.py`, `tests/test_doctor.py`, `tests/test_status.py` | the alias in each file, the new key in the same file, the local file; the former key, its line and the new key in the reported problem and in the output of both commands |
| 11 | `tests/test_init.py` | the questions, their default answers with the former key, the explanation |
| 12 | `tests/test_skill_texts.py`, `tests/test_task_json.py` | the teammates' policy in the skill with the suite warden on and off; the field from the box and from the workflow default, in analysis and implementation |

`tests/test_task_json.py` saves another workflow default while the task is read and checks that `workflow.tests` and the field agree. `phase_tests` is tested over every policy, phase, `verify` and `skip_focused`. `tests/test_release_card.py` checks the new instructions of the fix card, and `tests/test_skill_texts.py` the exceptions of §5 in `kankan-workflow` and `kankan-partners`.
