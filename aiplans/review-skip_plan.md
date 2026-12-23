# Skipping low-value review objections — implementation plan

[Functional specification](../aispecs/review-skip_spec_functional.md) · [Technical specification](../aispecs/review-skip_spec_technical.md)

## Integration branch check

Written against `kankan-agents` at `50bc92a` (`kankan/VERSION` `0.2.146`); the card branch starts from `64e40a3`. The commits in between change `docs/user-manual.md`, `kankan/messages.py`, `tests/test_acceptance_index.py`, `tests/test_doctor.py` and `tests/test_skill_texts.py`, away from the places this plan edits. Recheck the version and the number of settings rows before the implementation commit.

## Steps

Write the tests of each step first and see them fail.

1. **Rules.** Create `kankan/skiprules.py` with `SCALES`, `Rule` and `parse` ([technical §2](../aispecs/review-skip_spec_technical.md#2-the-rules)), fully annotated for mypy. Tests: `tests/test_skiprules.py`, including the check of `SCALES` against the scales of the review skill.
2. **Setting.** Add the `Review` section, the row `skip_objections_when` and the kind `skip_rules` to `kankan/tune.py`, and its description to `TUNE_DESCRIPTIONS` in `kankan/messages.py` ([technical §3](../aispecs/review-skip_spec_technical.md#3-the-setting)). Add the generated lines to `kankan.tune/config.properties` with `tune.maintain_file` and check with `git diff` that no other line changed. Tests: both section lists, the row count, the default and the invalid values in `tests/test_tune_settings.py`; the reported problem in `tests/test_status.py` and `tests/test_doctor.py`.
3. **Task field.** Add `workflow["skip_objections"]` to the implementation branch of `agentcmds.task_data`, not on question cards ([technical §4](../aispecs/review-skip_spec_technical.md#4-the-task-field)). Tests: `tests/test_task_json.py`, with the setting changed between two reads of one task.
4. **Skills.** Edit the `workflow` row in `kankan/skills/kankan-workflow/SKILL.md`, step 3 and "Outcome comments" in `kankan/skills/kankan-implementation/SKILL.md`, and step 2 in `kankan/skills/kankan-review/SKILL.md` ([technical §5](../aispecs/review-skip_spec_technical.md#5-the-skills)). Keep the sentences that present tests assert. Tests: `tests/test_skill_texts.py`, where `test_teamreview_outcome_format` gets the new first line for the implementation skill and keeps the team review format; `tests/test_skill_files.py` must still pass.
5. **Manuals.** Add the review paragraph, the table row and the syntax passage to `docs/user-manual.md`, and the live check **Skipped review objections** to `docs/developer-manual.md` §3.5 ([technical §6](../aispecs/review-skip_spec_technical.md#6-the-manuals)). Test the manual's passages in `tests/test_skill_texts.py`; `test_config_reference_matches_settings` checks the row.
6. **Acceptance index and knowledge base.** Add `review-skip` to `SECTIONS`, `ACCEPTANCE` and `LIVE_CHECKS` in `tests/test_acceptance_index.py`. Add one entry to `aiknowledge/workflow.md`: kankan expands the rules into accepted ratings and hands them over in `workflow.skip_objections`, the implementer's skill applies them, and the reviewer relies on the outcome comment.
7. **Release.** Drop "(not implemented)" from the titles of both specification files and increment `kankan/VERSION` in the implementation commit. Leave `workflowskills_spec_*.md`, `workflowops_spec_*.md` and `thorough-review_spec_*.md` alone: consolidation happens only when the user asks.
8. **Checks.** Create the worktree's own `.venv` if it is missing (developer manual §1). Run `.venv/bin/mypy`, then the changed test files with `tests/test_skill_files.py`, `tests/test_effective_skills.py`, `tests/test_packaging.py` and `tests/test_agentcmds.py`, then the full suite with `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal`, as `workflow.tests` allows. The live check of step 5 belongs to the release run, not to this card.

## Affected files

- `aiknowledge/workflow.md`
- `aiplans/review-skip_plan.md`
- `aispecs/review-skip_spec_functional.md`
- `aispecs/review-skip_spec_technical.md`
- `docs/developer-manual.md`
- `docs/user-manual.md`
- `kankan.tune/config.properties`
- `kankan/VERSION`
- `kankan/agentcmds.py`
- `kankan/messages.py`
- `kankan/skills/kankan-implementation/SKILL.md`
- `kankan/skills/kankan-review/SKILL.md`
- `kankan/skills/kankan-workflow/SKILL.md`
- `kankan/skiprules.py`
- `kankan/tune.py`
- `tests/test_acceptance_index.py`
- `tests/test_doctor.py`
- `tests/test_skill_texts.py`
- `tests/test_skiprules.py`
- `tests/test_status.py`
- `tests/test_task_json.py`
- `tests/test_tune_settings.py`
