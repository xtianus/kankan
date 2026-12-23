# Thorough review reports — implementation plan

[Functional specification](../aispecs/thorough-review_spec_functional.md) · [Technical specification](../aispecs/thorough-review_spec_technical.md)

The first part of the feature (every problem in one report, the summary of each objection) is implemented. This plan covers the repeated passes: functional §2.1 to §2.4 and technical §2a and §5a.

## Integration branch check

Written against `kankan-agents` at `50bc92a` (version `0.2.146`), which changes neither `kankan-review` nor `kankan-implementation` after this branch's base. `docs/user-manual.md`, `tests/test_skill_texts.py` and `tests/test_acceptance_index.py` have moved: merge before editing. The card "Implementer skip some review items" (`fM0depNg`) may change the same two skills. If it is integrated first, keep its rules and make the list of unfixed objections (step 3) carry its reasons.

## Steps

1. **Tests first.** Write the four tests of technical §6 in `tests/test_skill_texts.py` and see them fail. Add tests 6 to 10 to `tests/test_acceptance_index.py` and the entry of `LIVE_CHECKS`. The functional specification already lists 10 tests, so `tests/test_acceptance_index.py` fails on this branch from the start and passes after step 5. `test_reviewer_skill_reports_every_problem`, `test_reviewer_skill_opens_each_objection_with_a_summary`, `test_reviewer_skill_requires_following_the_users_block_answer`, `test_reviewer_skill_limits_testing` and `test_teamreview_outcome_format` must keep passing unchanged.
2. **Review skill.** In `kankan/skills/kankan-review/SKILL.md`, change steps 1, 2 and 4 with the text of technical §2a.6, word for word. Keep the step numbers and the sentences that existing tests assert. Remove "You may raise a problem from an earlier report if it is still present."
3. **Implementation skill.** In `kankan/skills/kankan-implementation/SKILL.md`, "Outcome comments", add the lines for correct objections left unfixed, each with its reason, after those for invalid objections (technical §2a.4). The first line and the counting rules stay the same.
4. **User manual.** In `docs/user-manual.md`, extend the paragraph that names `Review overflow` as technical §5a says.
5. **Live check and index.** Add the item **Repeated review passes** to `docs/developer-manual.md` §3.5, next to **Thorough review report**, with the six known problems (no minimum to reach), the two commits and the board-less rehearsal of technical §2a.5.
6. **Rehearsal.** Repeat the rehearsal of technical §2a.5 with the final skill text, twice in parallel, with the agent type that the board uses for review when its harness is available. Check in the trace that the reviewer reads the change again in every pass it counts, and that the working file has the lines the skill asks for. Post the result with `kankan note`: passes, known problems found, duration. The number of known problems has no minimum and does not stop the work. Revise the wording only when a reviewer does not do the passes it counts.
7. **Release.** Remove the "not implemented" marks from both specification files and increment `kankan/VERSION` in the same commit.
8. **Checks.** Create the worktree's `.venv` if missing. Run `.venv/bin/mypy`, then the focused files at the same time: `tests/test_skill_texts.py`, `tests/test_skill_files.py`, `tests/test_acceptance_index.py`, `tests/test_effective_skills.py`, `tests/test_packaging.py`. Then run the tests that `workflow.tests` asks for.

The live check on a board (functional acceptance test 9) belongs to the release check of the developer manual and needs the user's test board. The rehearsal of step 6 replaces it during implementation, and the final comment says so.

## Affected files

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
