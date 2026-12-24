# Team review by the caller's own harness — implementation plan

Implements the [functional specification](../aispecs/own-harness_spec_functional.md) and the [technical specification](../aispecs/own-harness_spec_technical.md). Checked against `kankan-agents` at `c99fcbc`, where `kankan/VERSION` is `0.3.5`; the branch has it merged. Since the analysis, `kankan-agents` gained the [global pause by harness](../aispecs/global-pause_spec_functional.md), whose check in `teammates()` runs after the own-harness check. It stays, so a paused harness of the caller is left out with the pause's note.

A trial of step 2 in a throwaway copy passed mypy. With `claude` hidden from `PATH`, only the two tests of the dropped rules failed in the related files. With a `claude` visible, `test_skip_option_per_phase` and `test_teamreview_wrapper_redirects_prompt_to_stdin_and_preserves_exit_code` failed too, which is why step 1 begins with the fake harnesses.

## Steps

1. **Tests first.** In `tests/test_teamreview.py`:
   - Turn `fake_codex` into `fake_harnesses`, which installs the same script as `claude` and as `codex`. Correct the fixture's comment, which says that only the peer can be asked.
   - Remove the caller arguments from every direct call of `teamreview.teammates`.
   - `test_skip_option_per_phase`: expect both types. `test_teamreview_wrapper_redirects_prompt_to_stdin_and_preserves_exit_code`: pick the Codex teammate from the two.
   - Replace `test_teammates_exclude_own_harness_missing_and_rejected` with `test_every_ticked_harness_is_asked_whoever_asks` (F§6 tests 1 and 9: a Claude and a Codex caller through the command line, exact types, models, efforts and an empty list of notes) and `test_the_callers_own_harness_is_skipped_for_the_other_reasons` (test 5: usage limit, logout, pause, rejected model, no longer free and not installed, each with only the caller's harness ticked, the exact note and `skipped` set).
   - Replace `test_a_teammate_running_the_callers_model_is_skipped_with_a_note` with `test_a_teammate_running_the_callers_model_is_asked` (tests 3 and 7: the fusion model, and the single Devin model beside Claude and Codex).
   - `test_a_paused_harness_is_no_teammate`: both paused harnesses give the pause's note, whoever asks, and both are asked again after the pause.
   - Add `test_a_teammate_of_the_callers_harness_runs_its_ticked_type` (tests 2 and 6: an identical type, then another model and effort, checked in `argv`) and `test_a_harness_not_enabled_is_not_asked` (test 4, for both callers).

   In `tests/test_model_check_limits.py`, remove the caller argument and assert that no Claude teammate is listed, instead of no teammate at all. In `tests/test_settingtree_board.py`, add `test_an_existing_team_review_card_gains_teammates_and_the_new_description` (tests 7 and 8): the three types ticked and an older description, all three listed by the first selection, then `settings_setup.ensure`, the new description, the same ticks and no new comment. In `tests/test_skill_texts.py`, add a check that the `kankan-teamreview` text names the teammates selected on the board and no longer "the other harnesses", and extend `test_teamreview_outcome_format` to the step that posts the reason of a skipped round (tests 2 and 5, the comments).

   Run these files and see the new expectations fail.
2. **Code.** Change `kankan/teamreview.py`, `kankan/adapters.py` and `kankan/messages.py` as in [T§1](../aispecs/own-harness_spec_technical.md#1-selecting-the-teammates), and the texts of [T§3](../aispecs/own-harness_spec_technical.md#3-texts) in `kankan/messages.py` and in the two files of the `kankan-teamreview` skill. Run the same files again. Repeat `tests/test_teamreview.py` with a folder holding only a stand-in `claude` first on `PATH`, to confirm that the result does not depend on the machine.
3. **Acceptance index.** In `tests/test_acceptance_index.py`, add `own-harness` (tests 1 to 9, section 6) and update the entries of agents test 9, skills test 6 and devin-harness test 8.
4. **Devin from inside Devin.** Repeat the small request of [T§2](../aispecs/own-harness_spec_technical.md#2-a-teammate-started-inside-its-own-harness) from a one-shot Devin session, in a scratch repository without a remote. If it works, record it in T§2. If the quota is still exhausted, say in the final note that this case is unverified. If Devin refuses to run inside itself, report it with `kankan ask`: the shipped template would need a change this plan does not cover.
5. **Documents.** Make the changes of [T§5](../aispecs/own-harness_spec_technical.md#5-existing-documents), and add the live check of [T§4](../aispecs/own-harness_spec_technical.md#4-tests) to `docs/developer-manual.md`. Also correct two sentences T§5 did not name: the `teamreview.teammates` row of [global-pause T§5](../aispecs/global-pause_spec_technical.md) ("checked after the caller's own harness") and [strong-weak F§2](../aispecs/strong-weak_spec_functional.md#2-choosing-the-partners) ("unlike team review, which never asks the caller's harness"). Keep the user manual free of links to specifications. Edit the two `kankan.tune` readmes of the `kankan-teamreview` skill to quote the new description. Drop "(not implemented)" from the titles of both new specifications.
6. **Version and checks.** Increment `kankan/VERSION` in the same commit as the code. Search the repository for `own harness`, `same model as the caller`, `model_identity` and `caller_type`: only this feature's files, the partner texts and the example of devin-teamreview F§1 may still match. Run `.venv/bin/mypy`, then the full suite in the worktree's own environment: with `kankan suite submit` when the task's `workflow.suite_warden` is true, otherwise with `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal` ([developer manual §1](../docs/developer-manual.md#1-setup-and-tests)).

## Affected files

- `aiknowledge/architecture.md`
- `aispecs/devin-harness_spec_functional.md`
- `aispecs/devin-harness_spec_technical.md`
- `aispecs/devin-teamreview_spec_technical.md`
- `aispecs/global-pause_spec_technical.md`
- `aispecs/own-harness_spec_functional.md`
- `aispecs/own-harness_spec_technical.md`
- `aispecs/strong-weak_spec_functional.md`
- `aispecs/workflowagents_spec_functional.md`
- `aispecs/workflowskills_spec_functional.md`
- `aispecs/workflowskills_spec_technical.md`
- `docs/developer-manual.md`
- `docs/user-manual.md`
- `kankan.tune/skills-extend/kankan-teamreview/readme.md`
- `kankan.tune/skills-override/kankan-teamreview/readme.md`
- `kankan/VERSION`
- `kankan/adapters.py`
- `kankan/messages.py`
- `kankan/skills/kankan-teamreview/LOADER.md`
- `kankan/skills/kankan-teamreview/SKILL.md`
- `kankan/teamreview.py`
- `tests/test_acceptance_index.py`
- `tests/test_model_check_limits.py`
- `tests/test_settingtree_board.py`
- `tests/test_skill_texts.py`
- `tests/test_teamreview.py`
