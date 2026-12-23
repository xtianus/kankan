# Thorough review reports — implementation plan

[Functional specification](../aispecs/thorough-review_spec_functional.md) · [Technical specification](../aispecs/thorough-review_spec_technical.md)

The first part of the feature (every problem in one report, the summary of each objection) is implemented. This plan covers the repeated passes: functional §2.1 to §2.4 and technical §2a and §5a.

## Integration branch check

Written against `kankan-agents` at `bcb5e31` (version `0.2.147`), merged into this branch. It contains [review-skip](../aispecs/review-skip_spec_functional.md), which changed step 2 of `kankan-review` and the outcome comment of `kankan-implementation`. Keep its sentences and its tests.

## Steps

1. **Tests first.** Write the four tests of technical §6 in `tests/test_skill_texts.py` and see them fail. Add tests 6 to 10 to `tests/test_acceptance_index.py` and the entry of `LIVE_CHECKS`. The functional specification already lists 10 tests, so `tests/test_acceptance_index.py` fails on this branch from the start and passes after step 5. `test_reviewer_skill_reports_every_problem`, `test_reviewer_skill_opens_each_objection_with_a_summary`, `test_reviewer_skill_requires_following_the_users_block_answer`, `test_reviewer_skill_limits_testing`, `test_reviewer_skill_does_not_raise_skipped_problems_again`, `test_implementation_skill_skips_low_value_objections_before_judging` and `test_teamreview_outcome_format` must keep passing unchanged.
2. **Review skill.** In `kankan/skills/kankan-review/SKILL.md`, change steps 1, 2 and 4 with the text of technical §2a.6, word for word. Keep the step numbers and the sentences that existing tests assert. Remove "You may raise a problem from an earlier report if it is still present."
3. **Implementation skill.** In `kankan/skills/kankan-implementation/SKILL.md`, implement both parts of technical §2a.4: in "Outcome comments", add the lines for correct objections left unfixed, each with its reason, after those for invalid objections and before the list of skipped ones; in "Skipped objections" and "Outcome comments", make a board member's requested fix binding when the objection is correct, publish every refusal in a `Review outcome: requested fixes` note with report, number, title and reason, and do not judge an answered request again merely because it remains in the comments, while still judging a later review objection that contests the answer as part of its report. The first line and the counting rules stay the same.
4. **User manual.** In `docs/user-manual.md`, extend the paragraph that names `Review overflow` as technical §5a says.
5. **Live check and index.** Add the item **Repeated review passes** to `docs/developer-manual.md` §3.5, next to **Thorough review report**, with the six known problems (no minimum to reach), the two commits and the board-less rehearsal of technical §2a.5.
6. **Rehearsal.** Repeat the rehearsal of technical §2a.5 with the final skill text, twice in parallel, with the agent type that the board uses for review when its harness is available. Check in the trace that the reviewer reads the change again in every pass it counts, that each pass has its `pass-<n>.diff` artifact, and that the working file has the lines the skill asks for. Post the result with `kankan note`: passes, known problems found, duration. The number of known problems has no minimum and does not stop the work. Revise the wording only when a reviewer does not do the passes it counts.
7. **Release.** In `aispecs/review-skip_spec_functional.md` §5, replace the last sentence with a link to thorough-review F§2.3. Remove the "not implemented" marks from both specification files and increment `kankan/VERSION` in the same commit.
8. **Checks.** Create the worktree's `.venv` if missing. Run `.venv/bin/mypy`, then the focused files at the same time: `tests/test_skill_texts.py`, `tests/test_skill_files.py`, `tests/test_acceptance_index.py`, `tests/test_effective_skills.py`, `tests/test_packaging.py`. Then run the tests that `workflow.tests` asks for.

The live check on a board (functional acceptance test 9) belongs to the release check of the developer manual and needs the user's test board. The rehearsal of step 6 replaces it during implementation, and the final comment says so.

## Affected files

- aispecs/review-skip_spec_functional.md
- aispecs/review-skip_spec_technical.md
- aispecs/thorough-review_spec_functional.md
- aispecs/thorough-review_spec_technical.md
- aiplans/thorough-review_plan.md
- docs/developer-manual.md
- docs/user-manual.md
- kankan/VERSION
- kankan/skills/kankan-implementation/SKILL.md
- kankan/skills/kankan-review/SKILL.md
- tests/test_acceptance_index.py
- tests/test_skill_texts.py
