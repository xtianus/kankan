# Skip focused tests — implementation plan

Follow the [functional specification](../aispecs/skip-focused-tests_spec_functional.md) and the [technical specification](../aispecs/skip-focused-tests_spec_technical.md). Before running anything, create the worktree's own `.venv` ([developer manual §1](../docs/developer-manual.md#1-setup-and-tests)). In each step, write the tests first and see them fail when the task's `workflow` allows test runs. Steps 1 and 2 go in one commit, or in commits that each leave the code consistent, since `integrate` must name an item that `WORKFLOW_ITEMS` has.

Checked against `kankan-agents` at `8f78913`, merged into the card branch: the policy, its single caller of `phase_tests`, the table of former names and the skill texts are as the technical specification describes them. The version to exceed is 0.3.101.

1. **The item, its former name and the setting** (T§2). Change `WORKFLOW_ITEMS` and `FORMER_NAMES`. Replace the two lines of `workflow.skip-all-tests` in `kankan.tune/config.properties` by hand, and the row of the configuration reference in the user manual, which `tests/test_acceptance_index.py` compares with the settings. Tests: F§4 tests 1, 8 (boxes), 9 and 10. Run the existing tests of a renamed option and of a former key over both renamed items instead of writing a second copy, and put the new name in the tests that depend on the list of items. Files: `kankan/checklists.py`, `kankan.tune/config.properties`, `docs/user-manual.md`; `tests/test_checklists.py`, `tests/test_normalize.py`, `tests/test_tune_settings.py`, `tests/test_doctor.py`, `tests/test_status.py`.
2. **The policy, the phases and the task** (T§3, T§4). Replace `SKIP_ALL`, change `policy` and `phase_tests`, and add `workflow.skip_focused_tests` to the task. Tests: F§4 tests 2–7, 8 (tasks) and 12 (field). `test_policy_seen_staleness_refused_in_verify_and_integrate` starts from a card that skips the full suite and ticks `skip focused tests`; a new test makes the same tick on a full-suite card, which then merges. `test_docs_only_and_skip_options` takes a set of items for each case. Files: `kankan/integrate.py`, `kankan/agentcmds.py`; `tests/test_policy.py`, `tests/test_integrate.py`, `tests/test_task_json.py`, `tests/test_phase_check.py`.
3. **The skills, the text of `kankan init` and the instructions of the release fix card** (T§5). Tests: F§4 tests 2 (instructions), 11 and 12, and the instructions of the fix card. Files: `kankan/skills/kankan-workflow/SKILL.md`, `kankan/skills/kankan-teamreview/SKILL.md`, `kankan/skills/kankan-implementation/SKILL.md`, `kankan/skills/kankan-partners/SKILL.md`, `kankan/messages.py`; `tests/test_skill_texts.py`, `tests/test_init.py`, `tests/test_release_card.py`.
4. **Documents.**
   - User manual: what each item skips and that both skip every test (section on the card's options), the tests of the reviewer and of the team review teammates, `kankan release` with both defaults, and the former key beside the one already described. Say there that a project or card that used `skip all tests` alone must now also set or tick `skip full test suite and kankan verify`.
   - Developer manual: the item named in the live check of tests run by partners.
   - Specifications that state the old rule: the item, the precedence sentence and test 43 in workflow F; the option table and the policy rule in workflow T; the policy table, the sentence on teammates in §3 and test 4 in test-runs F, and `phase_tests` in test-runs T; team review in suite warden F§2 and T§12; the explanation of `kankan init` and the bullet on cards that run only focused tests in release F§2, and the quoted instructions in F§5; the two mentions in branch-check F; the renamed options in renormalize F§3; the teammates' tests in skills F§4 and skills T§4.3, and the task's `workflow` field in skills T§6.
   - Knowledge base: the policy order in `aiknowledge/workflow.md`.
   - Remove "(not implemented)" from the titles of the two specifications.
5. **Index, version and final checks.** Add the specification to `SECTIONS` and its twelve tests to `ACCEPTANCE` in `tests/test_acceptance_index.py`. Raise `kankan/VERSION` above that of the integration branch. Check that `git grep -n "skip[ _-]all[ _-]tests"` finds only the former name in `kankan/checklists.py`, the texts and tests about it, plans already carried out, and tests that use it as sample text. Run `.venv/bin/mypy` and the tests that the task's `workflow` asks for, a full run as [AGENTS.md](../AGENTS.md) says.

## Affected files

- `aiknowledge/workflow.md`
- `aiplans/skip-focused-tests_plan.md`
- `aispecs/branch-check_spec_functional.md`
- `aispecs/kanban_requirements.md`
- `aispecs/release_spec_functional.md`
- `aispecs/release_spec_technical.md`
- `aispecs/renormalize_spec_functional.md`
- `aispecs/skip-focused-tests_spec_functional.md`
- `aispecs/skip-focused-tests_spec_technical.md`
- `aispecs/suitewarden_spec_functional.md`
- `aispecs/suitewarden_spec_technical.md`
- `aispecs/test-runs_spec_functional.md`
- `aispecs/test-runs_spec_technical.md`
- `aispecs/workflow_spec_functional.md`
- `aispecs/workflow_spec_technical.md`
- `aispecs/workflowskills_spec_functional.md`
- `aispecs/workflowskills_spec_technical.md`
- `docs/developer-manual.md`
- `docs/user-manual.md`
- `kankan.tune/config.properties`
- `kankan/VERSION`
- `kankan/agentcmds.py`
- `kankan/checklists.py`
- `kankan/integrate.py`
- `kankan/messages.py`
- `kankan/normalize.py`
- `kankan/skills/kankan-implementation/SKILL.md`
- `kankan/skills/kankan-partners/SKILL.md`
- `kankan/skills/kankan-teamreview/SKILL.md`
- `kankan/skills/kankan-workflow/SKILL.md`
- `tests/test_acceptance_index.py`
- `tests/test_checklists.py`
- `tests/test_doctor.py`
- `tests/test_init.py`
- `tests/test_integrate.py`
- `tests/test_normalize.py`
- `tests/test_phase_check.py`
- `tests/test_policy.py`
- `tests/test_release_card.py`
- `tests/test_skill_texts.py`
- `tests/test_status.py`
- `tests/test_task_json.py`
- `tests/test_tune_settings.py`
