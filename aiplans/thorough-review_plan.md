# Thorough review reports — implementation plan

[Functional specification](../aispecs/thorough-review_spec_functional.md) · [Technical specification](../aispecs/thorough-review_spec_technical.md)

## Integration branch check

Checked against `kankan-agents` at `320361f`. The partner continuation and dependency wait changes touch both manuals and the test index. Add the new review guidance to the workflow paragraph and live checklist, and extend the current acceptance index alongside `partner-continue`. The version baseline is `0.2.85`. Recheck it before the implementation commit.

## Steps

1. **Review skill.** In `kankan/skills/kankan-review/SKILL.md`, revise steps 1, 2 and 5 as [technical §2 and §3](../aispecs/thorough-review_spec_technical.md#2-exhaustive-review-in-the-skill) describe: reading each changed file with its context, the tests and earlier fixes; the two exhaustiveness sentences worded exactly; the scope of objections; repeat objections allowed; the block-answer sentence and the most-severe-first ordering kept. Replace "give the place, reason and requested change for each" with the objection layout: number and title, the `**Summary**` blockquote shown as a fenced template of one objection, the three scales, plain language and English, the blank line, then place, reason and requested change. Keep the skill short and imperative like the other skills; keep "Start with the first objection so kankan can add the reviewer header".
2. **Skill text tests.** In `tests/test_skill_texts.py`, add `test_reviewer_skill_reports_every_problem` and `test_reviewer_skill_opens_each_objection_with_a_summary`, the latter checking the fenced template line by line and each scale with its own label ([technical §6](../aispecs/thorough-review_spec_technical.md#6-test-strategy)). Check that `test_every_command_named_in_skills_exists_with_options`, `test_reviewer_skill_requires_following_the_users_block_answer` and `test_reviewer_skill_limits_testing` still pass.
3. **User manual.** In `docs/user-manual.md`, add the sentences of [technical §5](../aispecs/thorough-review_spec_technical.md#5-the-user-manual) to the review phase paragraph that names `Review overflow`, and add `test_user_manual_describes_thorough_review_reports` to `tests/test_skill_texts.py`.
4. **Live check and acceptance index.** Add the checklist item **Thorough review report** to `docs/developer-manual.md` §3.5, with its written answer key (six planted problems over at least three files, the expected severity order, the minor one) and the viewing of the attachment on Trello. In `tests/test_acceptance_index.py`, add `"thorough-review": 6` to `SECTIONS`, the `ACCEPTANCE["thorough-review"]` entries for tests 1 to 5 (1 and 2 also naming the existing `skill show` test of `tests/test_effective_skills.py`) and `LIVE_CHECKS[("thorough-review", 3)]`.
5. **Release.** Drop "(not implemented)" from the titles of both specification files and increment `kankan/VERSION` in the implementation commit. Do not edit `workflowskills_spec_*.md`: consolidation happens only when the user asks.
6. **Checks.** Create the worktree's `.venv` if missing (developer manual §1) and run `.venv/bin/mypy`. Refresh `kankan task --json` after committing to get the policy for the shipped skill and test changes. For focused verification, run `tests/test_skill_texts.py`, `tests/test_skill_files.py`, `tests/test_acceptance_index.py`, `tests/test_effective_skills.py`, `tests/test_packaging.py` and `test_review_changes_header_and_fourth_report_to_integration` in `tests/test_agentcmds.py`.

## Affected files

- aispecs/thorough-review_spec_functional.md
- aispecs/thorough-review_spec_technical.md
- docs/developer-manual.md
- docs/user-manual.md
- kankan/VERSION
- kankan/skills/kankan-review/SKILL.md
- tests/test_acceptance_index.py
- tests/test_skill_texts.py
