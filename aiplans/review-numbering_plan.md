# Review report numbers of a reopened card — implementation plan

Implements [review numbering F](../aispecs/review-numbering_spec_functional.md) as specified in [review numbering T](../aispecs/review-numbering_spec_technical.md). Once the implementation includes code, run the focused tests serially per file (`.venv/bin/python -m pytest -q tests/<file>`) and run `.venv/bin/mypy`. Set up the worktree's `.venv` first if needed.

## 0. Prerequisite: the 4-report cycle

Checked against `kankan-agents` at `e7d616b` and merged that tip into the card branch. It includes card `HYmokkWB`, `agentcmds.REVIEW_CYCLE_LIMIT = 4`, and the four-report regression tests. Use that limit and the existing routing tests as the baseline for this change.

## 1. The highest report number at review activation (T§2)

- `kankan/activation.py`: add `REVIEW_NAME = re.compile(r"^review_(\d+)\.md$")` and `highest_review(project, card) -> int` (kankan's own uploads only, `file_name` or `name`, 0 without any). In `activate`, after `prepare` succeeds and for `phase == "review"` (any kind), add `review_seq` to `changes` when `highest_review(project, fresh)` exceeds `record.review_seq`.
- `kankan/agentcmds.py`: drop `_REVIEW_NAME`, use `activation.REVIEW_NAME` in `_reviews`; `changes` keeps `n = review_seq + 1` (update its docstring to say where `review_seq` comes from).
- Tests in `tests/test_launcher_activation.py`: kankan's `review_1.md` to `review_4.md` with `review_seq = 0` → 4, for a task and for a merge request; a person's `review_9.md` ignored; a higher `review_seq` kept; an implementation activation leaves it.
- Tests in `tests/test_agentcmds.py` (fake board, real moves and convergence), as listed in [T§7](../aispecs/review-numbering_spec_technical.md#7-test-strategy): reopening from `Done` (functional tests 1 and 2), archive and restore (7), a person's `review_2.md` (5), the repeat of `changes` after the upload (8). For the `Done` case, check that the reopened implementation task shows report 4 as unjudged and post its outcome through `kankan note` before the next review. For the retry case, interrupt after the upload and before the transition starts, then repeat `changes` on the same active assignment. Check that the successful retry advances the cycle once and the subsequent reviewer attaches the next sequential file.

## 2. The cycle reset on a user move from `Integration` (T§3)

- `kankan/cards.py` `_follow`: when `record.stage == "integration"` and `dest in ("impl", "review")`, add `review_cycle=0` to `changes`, keeping `test_failures`; update the docstring.
- Tests in `tests/test_convergence.py`: user move `Integration` → `Implementation` and → `Review` resets `review_cycle`, keeps `test_failures` and `review_seq`; `Review` → `Implementation` keeps `review_cycle`. Extend the command tests in `tests/test_agentcmds.py` to check that the first report after a user move from `Integration` to `Implementation` attaches as `review_5.md` and moves the card back to `Implementation` (functional test 3).
- Extend `tests/test_integrate.py` to exercise the `tests-failed` command. Check that its move from `Integration` to `Implementation` preserves the review cycle. Check failure counts after reopening (functional test 4): `1/3` after `Done`, `3/3` and `Blocked` after a user move from `Integration` with two earlier failures.

## 3. The implementer judges a reopened card's last report (T§4)

- `kankan/skills/kankan-implementation/SKILL.md`: the sentence on the fourth report of a cycle adds "unless the user moves the card back to `Implementation`: then judge it like any other report". Add an assertion for that sentence in `tests/test_skill_texts.py`.
- `docs/user-manual.md` (review paragraph of §5.2): one sentence saying that a card moved back from `Integration` or `Done` for fixes gets a new review cycle, its last report is judged, and report numbers continue after the attached ones.

## 4. Specifications, version, checks

- Drop the "(not implemented)" mark from the two `review-numbering` titles. The changes listed in [F§6](../aispecs/review-numbering_spec_functional.md#6-changes-to-the-current-specification) and [T§6](../aispecs/review-numbering_spec_technical.md#6-changes-to-the-current-specification) are applied to the v0.2 files only when the user asks for consolidation.
- Increment `kankan/VERSION`. `aispecs/kanban_requirements.md` stays unchanged (T§5).
- Run the tests the card's workflow asks for (focused: `tests/test_launcher_activation.py`, `tests/test_agentcmds.py`, `tests/test_convergence.py`, `tests/test_integrate.py`, `tests/test_skill_texts.py`) and `.venv/bin/mypy`.
- Add to `aiknowledge/workflow.md` one line: the card record is deleted at `Done` and out of the workflow; `review_seq` is raised at review activation from kankan's own `review_<n>.md` attachments.

## Affected files

- aiplans/review-numbering_plan.md
- kankan/activation.py
- kankan/agentcmds.py
- kankan/cards.py
- kankan/skills/kankan-implementation/SKILL.md
- kankan/VERSION
- docs/user-manual.md
- aiknowledge/workflow.md
- aispecs/review-numbering_spec_functional.md
- aispecs/review-numbering_spec_technical.md
- tests/test_launcher_activation.py
- tests/test_agentcmds.py
- tests/test_convergence.py
- tests/test_integrate.py
- tests/test_skill_texts.py
