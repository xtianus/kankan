# Thorough review reports — technical specification

Implements [thorough-review F](thorough-review_spec_functional.md). It revises the default review skill described in [skills T§4.4](workflowskills_spec_technical.md#44-kankan-review); `kankan changes` ([skills T§5.2](workflowskills_spec_technical.md#52-commands)) and the routing of [review loops](review-loops_spec_technical.md) are unchanged.

## 1. Overview

The feature is a change of shipped text, not of runtime code:

| File | Change |
|---|---|
| `kankan/skills/kankan-review/SKILL.md` | the default review skill gains the exhaustive review rules (§2) and the report format with the summary (§3) |
| `docs/user-manual.md` | the review phase paragraph describes the default reports (§5) |
| `kankan/VERSION` | incremented: the skill is package data, installed with the program ([ops F§9.2](workflowops_spec_functional.md#92-version)) |
| `tests/test_skill_texts.py`, `tests/test_acceptance_index.py`, `docs/developer-manual.md` | the tests and the live check of §6 |

No Python module of `kankan/` changes, so mypy is unaffected. `LOADER.md` is unchanged: agents keep reading the effective skill through `kankan skill show`, and `tune.materialize` refreshes the materialized copy when the shipped source changes ([skills T§3](workflowskills_spec_technical.md#3-effective-skills)).

## 2. Exhaustive review in the skill

**Implements F§2.** The numbered steps of `SKILL.md` keep their order and numbers; steps 1, 2 and 5 change, the others keep their text.

- **Step 1 (reading).** After the diff and log commands, the reviewer reads each changed file with the surrounding code needed to judge it, the tests the branch adds or changes, and the fixes made for earlier reports in `reviews`.
- **Step 2 (judging).** It keeps the judging criteria (correctness, missing parts, tests, security), the description's actions not carried out, and the sentence on block answers ending "do not report it again" (asserted by `test_reviewer_skill_requires_following_the_users_block_answer`). It adds, in substance:
  - "The review covers the whole change." and "List every problem you find in the change, minor ones included, in this report: never stop after a few objections to leave the others for a later review." (the two sentences asserted by the test of §6, worded exactly so);
  - maintainability problems the change introduces count; a defect the change neither introduces nor makes worse is not an objection;
  - a problem raised by an earlier report and still present may be raised again.
- Step 3 (tests) is unchanged: the reviewer runs only the tests `workflow.tests` allows and only when it needs them to judge the change, the full suite only on a card instruction; covering the tests in step 1 means reading them.

Card instructions for the review phase keep their precedence over these working steps through the `kankan-workflow` skill's "Card instructions" section ([workflow F§11.6](workflow_spec_functional.md#116-precedence)); the review skill does not repeat it.

## 3. The report format in the skill

**Implements F§3.** Step 5 keeps "Number the objections from most severe to least severe", one problem per objection, the report written outside the worktree, "Start with the first objection so kankan can add the reviewer header" and the `kankan changes --file <path> --json` command. Step 5 requires English throughout the report. It replaces "give the place, reason and requested change for each" with the layout of each objection, in this order:

1. a line with the number and a short title (`2. Lost commit when a card is moved by hand`);
2. the summary: a blockquote whose lines all begin with `>`, the first `> **Summary**`, then four list items `> - When it happens: …`, `> - Likelihood: …`, `> - Effects: …`, `> - Fix effort: …`; the list items are what keep the four lines apart when Trello or another Markdown viewer renders the attachment;
3. a blank line, which ends the blockquote (a following unquoted line would otherwise continue it lazily);
4. the place, the reason and the requested change, as before.

The skill shows this layout as a fenced template of one objection with placeholders, and states the content rules of F§3: plain language naming no function, file or line, in English; `When it happens:` names the circumstances that trigger the problem; `Likelihood:` rates how likely those circumstances are, starting with one of `very unlikely`, `unlikely`, `possible`, `likely`, `certain`, then a short reason; `Effects:` says how bad it is, starting with one of `minor`, `moderate`, `serious`, `critical`, then what goes wrong for the user or the project (a minor objection is marked `Effects: minor`); `Fix effort:` estimates the complexity of the remedy, starting with one of `trivial`, `small`, `medium`, `large`, then a short reason.

Every item of the summary is on its own source line, so the four items stay apart whether the attachment is rendered as Markdown (as a list) or shown as plain text. kankan relies on no rendering by the board: the attachment is uploaded and downloaded as before, and [`kanban_requirements.md`](kanban_requirements.md) is unchanged.

## 4. What stays unchanged

**Implements F§4.** `agentcmds.changes` and `read_report` do not parse the report: the existing checks (a readable, non-empty file outside the worktree, at most 1 MiB) stay, `report_header` still prefixes `# Review <n> by <type> (<display>)`, and the review cycle and `Review overflow` routing are those of [review loops](review-loops_spec_technical.md). `tune` resolves overrides and extensions as before, so an override's report format replaces this one and an extension is appended after it. `kankan-teamreview` and `kankan-implementation` are unchanged: the implementer's outcome counts numbered objections as before, and a summary is part of its objection.

## 5. The user manual

**Implements F§5.** In `docs/user-manual.md`, the paragraph of the review phase that describes the review cycle (the one naming `Review overflow`) gains two sentences: with the default review skill a reviewer reports every problem it finds in the change in one report, minor ones included; each objection opens with a plain-language summary (when it happens, likelihood, effects and fix effort) so that a board member can weigh a report without reading the code; a repository's own review skill or the card's instructions may ask otherwise. The manual names no technical document.

## 6. Test strategy

**Implements F§6.** No test runs a real reviewer offline; the skill text is the contract the offline tests check.

- `tests/test_skill_texts.py`:
  - `test_reviewer_skill_reports_every_problem` (F§6 test 1): the review skill contains the two sentences of §2 and still contains "Number the objections from most severe to least severe" and "do not report it again";
  - `test_reviewer_skill_opens_each_objection_with_a_summary` (test 2): the fenced template of step 5 contains, in order, a numbered title line, `> **Summary**`, four lines beginning `> - When it happens:`, `> - Likelihood:`, `> - Effects:`, `> - Fix effort:`, an empty line, then at least one unquoted line (the technical part); before the template, step 5 requires English for the report. After the template, it requires plain English for the summary and names each scale's values on the line or sentence of its own label (`Likelihood:` with the five likelihood values, `Effects:` with the four severity values, `Fix effort:` with the four effort values);
  - `test_user_manual_describes_thorough_review_reports` (test 5): `docs/user-manual.md` mentions the report of every problem and the four summary items.
- Test 4 is covered by existing tests: `test_review_changes_header_and_fourth_report_to_integration` in `tests/test_agentcmds.py` attaches reports without summaries with their header and routes them, and `test_override_replaces_and_keeps_shipped_front_matter_when_missing` in `tests/test_effective_skills.py` shows an override replacing the default text.
- Test 3 is a live check: `docs/developer-manual.md` [§3.5](../docs/developer-manual.md#35-live-run-with-real-agents) gains the checklist item **Thorough review report**, with a written answer key: six distinct planted problems spread over at least three files of the disposable clone (for example a wrong boundary, an unchecked error, a missing test for a new branch, a security slip, a misleading name), their expected severity order (ties allowed) and the designated minor one. A task card with the default review skill and no card instruction changing review depth reaches `Review` with them on its branch; the first `review_<n>.md` lists all six in the expected order, each opening with an English summary with scale values from F§3, the minor one's `Effects:` beginning with `minor`. The checker opens the attachment from the card on Trello and confirms the four items appear on separate lines, whether Trello shows it rendered or as plain text.
- `tests/test_acceptance_index.py`: `SECTIONS` gains `"thorough-review": 6`; `ACCEPTANCE["thorough-review"]` maps 1 and 2 to the two skill text tests together with `effective_skills:skill_show_header_comment_format_and_outside_any_project_prints_default` (that `kankan skill show` prints the shipped text), 3 to `()` with `LIVE_CHECKS[("thorough-review", 3)] = "Thorough review report"`, 4 to the two existing tests above and 5 to the user manual test.
- The existing skill tests (`test_every_command_named_in_skills_exists_with_options`, the packaging tests of `SKILL.md`) keep passing: the template names no `kankan` command.
