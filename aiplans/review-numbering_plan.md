# Review report numbers of a reopened card — implementation plan

Implements [review numbering F](../aispecs/review-numbering_spec_functional.md) as specified in [review numbering T](../aispecs/review-numbering_spec_technical.md). Run focused tests serially per file (`.venv/bin/python -m pytest -q tests/<file>`), and `.venv/bin/mypy` at the end; build the worktree's own `.venv` first when it has none.

## 0. Prerequisite: the 4-report cycle

The card builds on card `HYmokkWB` (`agentcmds.REVIEW_CYCLE_LIMIT = 4`, `aispecs/review-loops_spec_*.md`). Check that the card branch has `REVIEW_CYCLE_LIMIT` in `kankan/agentcmds.py`. When it does not and the integration branch has it, merge the integration branch into the card branch (`git merge --no-ff`, never checking it out). When neither has it, `kankan ask` the user before going on.

## 1. The highest report number at review activation (T§2)

- `kankan/activation.py`: add `REVIEW_NAME = re.compile(r"^review_(\d+)\.md$")` and `highest_review(project, card) -> int` (kankan's own uploads only, `file_name` or `name`, 0 without any). In `activate`, after `prepare` succeeds and for `phase == "review"` and `record.kind == "task"`, add `review_seq` to `changes` when `highest_review(project, fresh)` exceeds `record.review_seq`.
- `kankan/agentcmds.py`: drop `_REVIEW_NAME`, use `activation.REVIEW_NAME` in `_reviews`; `changes` keeps `n = review_seq + 1` (update its docstring to say where `review_seq` comes from).
- Tests in `tests/test_launcher_activation.py`: kankan's `review_1.md` to `review_4.md` with `review_seq = 0` → 4; a person's `review_9.md` ignored; a higher `review_seq` kept; an implementation activation leaves it.
- Tests in `tests/test_agentcmds.py` (fake board): a reopened card (record recreated, four kankan reports attached) gets `review_5.md` with header `# Review 5 by …` and goes to `Implementation`; three more reports end the cycle at `review_8.md` in `Integration`; a repeat of `changes` after the upload and before the transition leaves one attachment and completes the move.

## 2. The cycle reset on a user move from `Integration` (T§3)

- `kankan/cards.py` `_follow`: when `record.stage == "integration"` and `dest in ("impl", "review")`, add `review_cycle=0` to `changes`, keeping `test_failures`; update the docstring.
- Tests in `tests/test_convergence.py`: user move `Integration` → `Implementation` and → `Review` resets `review_cycle`, keeps `test_failures` and `review_seq`; `Review` → `Implementation` keeps `review_cycle`; kankan's own `tests-failed` transition from `Integration` keeps it.

## 3. The implementer judges a reopened card's last report (T§4)

- `kankan/skills/kankan-implementation/SKILL.md`: the sentence on the fourth report of a cycle adds "unless the user moves the card back to `Implementation`: then judge it like any other report". Adjust any skill-text test that pins that sentence (`rg -n "fourth report" tests`).
- `docs/user-manual.md` (review paragraph of §5.2): one sentence saying that a card moved back from `Integration` or `Done` for fixes gets a new review cycle, its last report is judged, and report numbers continue after the attached ones.

## 4. Specifications, version, checks

- Drop the "(not implemented)" mark from the two `review-numbering` titles. The changes listed in [F§6](../aispecs/review-numbering_spec_functional.md#6-changes-to-the-current-specification) and [T§6](../aispecs/review-numbering_spec_technical.md#6-changes-to-the-current-specification) are applied to the v0.2 files only when the user asks for consolidation.
- Increment `kankan/VERSION`. `aispecs/kanban_requirements.md` stays unchanged (T§5).
- Run the focused tests (`tests/test_launcher_activation.py`, `tests/test_agentcmds.py`, `tests/test_convergence.py`, the skill text tests) and `.venv/bin/mypy`.
- Add to `aiknowledge/workflow.md` one line: the card record is deleted at `Done` and out of the workflow; `review_seq` is raised at review activation from kankan's own `review_<n>.md` attachments.

## Affected files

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
- tests/test_skill_texts.py
