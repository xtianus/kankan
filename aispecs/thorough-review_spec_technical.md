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

The repeated passes of [F§2.1–§2.4](thorough-review_spec_functional.md#21-repeated-passes) change text in the same way:

| File | Change |
|---|---|
| `kankan/skills/kankan-review/SKILL.md` | steps 1, 2 and 4 gain the passes, the related problems, the rule on earlier reports and the `Review passes` note (§2a) |
| `kankan/skills/kankan-implementation/SKILL.md` | the review outcome also lists the correct objections left unfixed, requests to fix answered objections are binding, and refused requested fixes are published (§2a.4) |
| `docs/user-manual.md`, `docs/developer-manual.md` | the review paragraph (§5a) and the live check **Repeated review passes** (§6) |
| `kankan/VERSION`, `tests/test_skill_texts.py`, `tests/test_acceptance_index.py` | the version, as above, and the tests of §6 |

No Python module of `kankan/` changes, so mypy is unaffected. `LOADER.md` is unchanged: agents keep reading the effective skill through `kankan skill show`, and `tune.materialize` refreshes the materialized copy when the shipped source changes ([skills T§3](workflowskills_spec_technical.md#3-effective-skills)).

## 2. Exhaustive review in the skill

**Implements F§2.** The numbered steps of `SKILL.md` keep their order and numbers. For the rules of this section, steps 1, 2 and 5 change; §2a extends steps 1, 2 and 4 with the repeated passes.

- **Step 1 (reading).** After the diff and log commands, the reviewer reads each changed file with the surrounding code needed to judge it, the tests the branch adds or changes, and the fixes made for earlier reports in `reviews`.
- **Step 2 (judging).** It keeps the judging criteria (correctness, missing parts, tests, security), the description's actions not carried out, and the sentence on block answers ending "do not report it again" (asserted by `test_reviewer_skill_requires_following_the_users_block_answer`). It adds, in substance:
  - "The review covers the whole change." and "List every problem you find in the change, minor ones included, in this report: never stop after a few objections to leave the others for a later review." (the two sentences asserted by the test of §6, worded exactly so);
  - maintainability problems the change introduces count; a defect the change neither introduces nor makes worse is not an objection;
  - problems of earlier reports follow §2a.3.
- Step 3 (tests) is unchanged: the reviewer runs only the tests `workflow.tests` allows and only when it needs them to judge the change, the full suite only on a card instruction; covering the tests in step 1 means reading them.

Card instructions for the review phase keep their precedence over these working steps through the `kankan-workflow` skill's "Card instructions" section ([workflow F§11.6](workflow_spec_functional.md#116-precedence)); the review skill does not repeat it.

## 2a. Repeated passes in the skill

**Implements F§2.1–§2.4.** The steps of `SKILL.md` keep their numbers: `test_reviewer_skill_opens_each_objection_with_a_summary` cuts the text at steps 5 and 6.

### 2a.1 What makes a pass real

The earlier rule named only the goal, "list every problem", and a reviewer at `low` effort met it with one reading. A first draft of this section asked for passes in the same way, and the rehearsal of §2a.5 showed the same weakness: the reviewer reported three passes but had read the change once. So the text prescribes work that leaves a trace, in a new private directory outside the worktree, for example one made with `mktemp -d`. The directory holds the **working file** and the pass diffs:

- a pass is a new reading: the reviewer starts every pass by saving the whole diff as `pass-<n>.diff` in that directory and reading it to the end, then prints the changed code and its surrounding code again; output or memory of an earlier pass never counts, probes never replace the reading, and a pass over only selected files is not a pass;
- at the end of every pass, before the next one or the `Review passes` note, for every changed function and every other changed file it writes one line: what it checked in this pass, and the problem found or `none`; the lines of two passes are never written together;
- the sentence "A pass without these lines does not count." closes the rule.

The working file and the diff files are private aids: kankan neither reads nor attaches them, and the report and the `Review passes` note are the only results. After a suspension or a reassignment the review starts again with a new private directory and working file, so nothing has to survive and two reviews cannot use the same paths. The skill says so in a sentence of its own, added after the trials: "A review resumed after a suspension or a reassignment starts again from pass 1 with a new private directory and working file."

### 2a.2 What each pass does

Step 2 opens the procedure with "Finding some problems is the start of the review, not its end." and lists:

- **Pass 1**: every requirement of the specifications and the plan against the code, the tests (whether they would fail without the change), the test data, the documents and the project's own rules.
- **Pass 2**: an attempt to make every changed function and its callers give a wrong result. The skill names the probes: input that is empty, cut at either end, repeated or out of date, that contains the very text the code looks for, or that has something unexpected before or after it; a call that fails; a step that is interrupted; somebody else acting in between, through every way the program offers. The reviewer writes down what it tried and what happens.
- **Every later pass**: both again, starting from the lines that say `none`.

So the 2 passes that every review has already cover the three sides of F§2.1. The probes are general questions, not the known problems of one card.

The other sentences of the procedure:
- "A problem is new in a pass when this review has not listed it yet, even when an earlier report raised it." It therefore counts when the pass that validly raises it again ends.
- "Repeat until a complete pass finds no new problem. Make at least 2 passes, even if the first finds nothing, and at most 6. Do not report your findings before the last pass."
- "Aim for at least 10 different problems. This is a target to keep you looking, not a quota: fewer, or none, is a good result when the passes find no more. Never report a doubtful or invented problem to reach it." The number is only in this text: kankan does not know it, and neither the end of the review nor the `Review passes` note depends on it.
- the search for related problems (F§2.2), with a requested change that covers them all.

Step 1 adds that fixes made for earlier reports are reviewed as new code, and that the missing part of a cut output is read: in the first review of `fuhySwye`, two of the outputs the reviewer read were cut and never read again. Step 3 is unchanged: tests run when they are needed to judge the change, not once per pass.

### 2a.3 Earlier reports

Step 1 names the implementer's `Review outcome:` comments among the `comments` to read. An outcome comment belongs to the report named after `Review outcome: `, and the instance name may come before it. The requested-fix comments of §2a.4 begin `Review outcome: requested fixes` instead: they answer board members' requests rather than another report. Step 2 replaces "You may raise a problem from an earlier report if it is still present." with the rules of F§2.3:

- a problem answered with a reason is not raised again unless a board member asked in `comments` after that answer to fix it, or the reason is wrong or no longer holds because the code has changed; the objection then names the report that raised it and quotes the request or says why the answer does not settle it. The reviewer contests an answer only once if it is wrong or no longer holds; after the implementer answers that contest, the problem is settled unless a board member writes a new request or the code changes so that the answer no longer holds; this once-only limit does not settle a requested problem judged correct but left unfixed;
- a board member's request reopens only answers given before that request. Once the implementer refuses the requested problem with a reason, the old request no longer reopens it. A requested problem judged correct but left unfixed should have been fixed and remains raisable while it is present;
- a problem that should have been fixed and is still present, or that has no answer, is raised again;
- when only settled or skipped problems remain, the review has found no problems (`kankan done`).

The sentences on skipped problems of [review-skip](review-skip_spec_technical.md) in step 2 keep the two cases in which one may be raised again, with the request case limited to a request the implementer has not answered yet. Once the implementer answers the request, the rules above decide instead of the skip: the same request cannot reopen the problem again after the implementer's post-request answer. `test_reviewer_skill_does_not_raise_skipped_problems_again` checks the skip sentences.

The sentence on a board member's answer to a block stays as it is.

### 2a.4 The two notes

- **`Review passes`** (F§2.4). Step 4 begins with this note, for both outcomes, before the `kankan done` of the same step and the `kankan changes` of step 5, in the three forms of F§2.4, posted with `kankan note --json`. It counts the new objections of each pass and only passes really made. `note` is already allowed in review, and its operation id depends on the task and the text, so a repeated command posts nothing twice.
- **Review outcome** (F§2.3). In `kankan-implementation`, "Outcome comments", the counts are followed, when the groups are not empty, by the heading `Not valid:` and one item `- <n>. <title>: <reason>` per invalid objection, then by the heading `Correct, left unfixed:` and items in the same form, and then by the list of skipped objections of [review-skip](review-skip_spec_technical.md). The first line does not change, so `agentcmds` still finds the outcome of a report (`outcome_posted`). This extends the format of [skills T§9.3](workflowskills_spec_technical.md#93-outcome-comments). The implementer also treats a board member's request to fix a review objection as binding once it judges the problem correct: it fixes it when still present, also when no report is left to judge, and never leaves it unfixed because the fix costs too much. For every requested fix it refuses because the objection is wrong or unsound, it posts a note with `kankan note --json` before handing the card on, also when no report is left to judge. The note begins `Review outcome: requested fixes` and names each refused objection's report, number, title and reason, one line each: `- review_<n>.md <m>. <title>: <reason>`. These comments answer the request; they are not the outcome of another report. When the same refusal is also an objection of the report being judged, it is listed in that report's outcome too; that outcome is posted first, and the requested-fix comment uses the report and number the request names (or the report and number judged when the request names none). Once a fix or a refusal has answered a board member's request, the implementer does not judge that request again merely because it is still in `comments`, unless the request or the code it names has changed; it judges a later review objection that contests the answer as part of its report.

### 2a.5 The rehearsal

The wording was tried before it was specified. A reviewer without a board gets the skill text and a clone in which `fc4fcb7` is the card branch and `a9b02aa` is `kankan-agents`, with no later commit on any branch. Its last answer replaces the kankan commands. The reviewers were Claude Opus 5.6 and Codex GPT-6.2 Sol, the latter at the effort that wrote the original reports. The six known problems are those of `review_1.md` point 1, `review_2.md` points 1 to 4 and `review_3.md` point 1; both composer problems were reproduced on that commit.

| Reviewer | Skill text | Runs | Known problems found | Objections | Duration |
|---|---|---|---|---|---|
| Claude, low | current | 3 | 0, 0, 0 | 2, 0, 2 | 71 to 85 s |
| Claude, low | first draft: passes, no working file | 1 | 2 | 3 | 126 s |
| Claude, low | second draft: this section without the aim | 2 | 2, 2 | 3, 3 | 180 s |
| Claude, low | third draft: one line per requirement and per condition | 2 | 2, 1 | 3, 2 | 177 to 206 s |
| Claude, medium | third draft | 1 | 1 | 4 | 218 s |
| Claude, high | third draft | 1 | 1 | 4 | 276 s |
| Codex, low | current | 2 | 1, 3 | 3, 4 | 77, 94 s |
| Codex, low | second draft: this section without the aim | 3 | 4, 2, 4 | 4, 5, 7 | 193 to 236 s |
| Codex, low | this section with the aim of 10 problems | 2 | 3, 3 | 7, 8 | 238, 249 s |

What follows from it:
- With Claude, the passes turn a review that missed everything known, and once declared the change free of problems, into one that finds the same two problems each time, one of them serious. With Codex, they raise the known problems from 2 to 3.3 on average and the objections from 3.5 to 5.3. A review takes two to three times as long.
- The third draft asks for more lines and finds no more, so the second one is specified. With Claude, more effort brought more minor objections, not more of the known problems.
- The aim of 10 problems brought more objections (7.5 on average instead of 5.3) and none that looked invented when read. The additional ones were mostly minor. It was tried only with Codex: the two runs with Claude were stopped by a usage limit.
- Every run with passes stopped after 3. The working files show real tests in pass 2 for the changed code, while many of the lines for test files repeat pass 1.
- One review does not find everything. Claude's runs missed the same problems each time. Codex's first three runs with passes together found five of the six, and the sentence in the manual was found only with the current text.

Two runs with Devin SWE-2.1 at `medium` gave no result in ten minutes and were stopped.

### 2a.6 The text

This is the text that was tried, with later corrections: the private directory of §2a.1, the sentence on a resumed review, "Do not report your findings before the last pass" instead of "Send nothing before the last pass" (which would also forbid questions and blocks), the board member's request, its answer and the skipped problems in the rules on earlier reports, "whether or not you found problems" in step 4, and the pass-boundary wording added when the implementation rehearsal still wrote the lines of two passes together. The skill uses it word for word. The procedure uses bullets, never lines that begin with a number and a dot, since the tests cut the skill at its numbered steps. Step 1 gains "(with `answers_block` and the `Review outcome:` comments)" and, after the fixes made for earlier reports, "which you review as new code. When a command's output is cut, read the missing part." In step 2, the skip rules and the sentence on a board member's answer immediately precede the added procedure:

> Never raise again a problem that a `Review outcome:` comment lists as skipped, not even in other words or with other ratings. There are two exceptions: a board member asked in `comments` to fix it and the implementer has not answered that request yet (quote the request in the objection), or changes made after the skip made it more likely or its effects worse (say what changed). When the implementer answers the request, follow the rules for earlier reports below instead of the skip. Report every other problem whatever its ratings: the implementer applies the skip rules. A board member's answer to an earlier block settles the issue it names: do not report it again.
>
> Finding some problems is the start of the review, not its end. Work in complete passes. For every review, make a new private directory outside the worktree, for example with `mktemp -d`, to hold the working file and the `pass-<n>.diff` files:
>
> - A pass is a new reading of the whole change. Start every pass by saving the whole diff to a new file `pass-<n>.diff` in that directory and reading it to the end, then print the changed code of every changed file, with the surrounding code needed to judge it, even when you remember it. Output or memory from an earlier pass never counts, and probes are in addition to this reading, never instead of it. A pass that covers only selected files is not a pass. At the end of every pass, before you start the next one or post the `Review passes` note, write a line in the working file for every changed function and every other changed file: what you checked in this pass, and the problem found or `none`. Never write the lines of two passes together. A pass without these lines does not count.
> - In pass 1, check every requirement of the specifications and the plan against the code, the tests (would they fail without the change?), the test data, the documents and the project's own rules.
> - In pass 2, try to make every changed function and its callers give a wrong result. Try input that is empty, cut at either end, repeated or out of date, that contains the very text the code looks for, or that has something unexpected before or after it. Try a call that fails, a step that is interrupted, and somebody else acting in between through every way the program offers. Write down what you tried and what happens.
> - In every later pass, do both again, starting from the lines that say `none`.
> - When you find a problem, look for the same kind of mistake elsewhere in the change and for other circumstances in which the same code goes wrong. Report them now, and make the requested change cover them all.
> - A problem is new in a pass when this review has not listed it yet, even when an earlier report raised it.
> - Repeat until a complete pass finds no new problem. Make at least 2 passes, even if the first finds nothing, and at most 6. Do not report your findings before the last pass. A review resumed after a suspension or a reassignment starts again from pass 1 with a new private directory and working file.
> - Aim for at least 10 different problems. This is a target to keep you looking, not a quota: fewer, or none, is a good result when the passes find no more. Never report a doubtful or invented problem to reach it.
>
> Problems from earlier reports follow the implementer's `Review outcome:` comment:
>
> - Do not raise again a problem that it answers with a reason (not valid, or correct but left unfixed), unless a board member asked in `comments` after that answer to fix it (quote the request), or the reason is wrong or no longer holds because the code has changed (say why). Name the report that raised it. Contest an answer only once if it is wrong or no longer holds. After the implementer answers that contest, the problem is settled unless a board member writes a new request or the code changes so that the answer no longer holds. This once-only limit does not settle a requested problem that the implementer judges correct but leaves unfixed; the next bullet governs it.
> - A board member's request reopens only answers given before that request. Once the implementer refuses the requested problem with a reason, the old request no longer reopens it. A requested problem that the implementer judges correct but leaves unfixed should have been fixed: raise it again while it is still present.
> - Raise again a problem that should have been fixed and is still present, or that has no answer.
> - When only settled or skipped problems remain, you have found no problems.

Step 4 begins with:

> After the last pass, whether or not you found problems, post the number of new problems of each pass with `kankan note --json`, in one of these forms: `Review passes: 3 (4, 2, 0 new objections)`, `Review passes: 2 (0, 0 new objections)` when you found none, or `Review passes: 6, limit reached (5, 3, 2, 2, 1, 1 new objections)` when pass 6 still found some. Count only passes you really made.

The matching text of `kankan-implementation` is in two places. "Skipped objections" says:

> For a skipped objection of an earlier report that a board member asked to fix, judge it, also when no report is left to judge (the user moved the card back to `Implementation` for it). If it is correct and still unfixed, fix it; if it is wrong or unsound, refuse it as Outcome comments says. Read the earlier report at its `reviews[].path`.
>
> The same holds for an objection of an earlier report that was answered as invalid or left unfixed: when a board member asked to fix it, judge it again; if it is correct and still unfixed, fix it, also when no report is left to judge. When it is raised again quoting the request, never leave it unfixed because the fix costs too much. The request does not make a wrong or unsound objection valid. Read the earlier report at its `reviews[].path`.
>
> For every requested fix you refuse because the objection is wrong or unsound, post the requested-fix outcome of Outcome comments, also when no report is left to judge. Once a fix or a refusal has answered a board member's request, do not judge that request again merely because it is still in `comments`, unless the request or the code it names has changed; judge a later review objection that contests the answer as part of its report.

"Outcome comments" says:

> When a board member asked for the fix of a review objection and you judge the objection wrong or unsound, post a note with `kankan note --json` beginning with `Review outcome: requested fixes` before you hand the card on. Name each refused objection's report, number, title and reason, one line each: `- review_<n>.md <m>. <title>: <reason>`. These comments answer the request; they are not the outcome of another report. When the refused objection is also in a report you judge, list it in that report's outcome too. Post that outcome first, then the requested-fix outcome. In the requested-fix outcome, name the report and number the board member's request names; when it names none, use the report and number you judged.

## 3. The report format in the skill

**Implements F§3.** Step 5 keeps "Number the objections from most severe to least severe", one problem per objection, the report written outside the worktree, "Start with the first objection so kankan can add the reviewer header" and the `kankan changes --file <path> --json` command. Step 5 requires English throughout the report. It replaces "give the place, reason and requested change for each" with the layout of each objection, in this order:

1. a line with the number and a short title (`2. Lost commit when a card is moved by hand`);
2. the summary: a blockquote whose lines all begin with `>`, the first `> **Summary**`, then four list items `> - When it happens: …`, `> - Likelihood: …`, `> - Effects: …`, `> - Fix effort: …`; the list items are what keep the four lines apart when Trello or another Markdown viewer renders the attachment;
3. a blank line, which ends the blockquote (a following unquoted line would otherwise continue it lazily);
4. the place, the reason and the requested change, as before.

The skill shows this layout as a fenced template of one objection with placeholders, and states the content rules of F§3: plain language naming no function, file or line, in English; `When it happens:` names the circumstances that trigger the problem; `Likelihood:` rates how likely those circumstances are, starting with one of `very unlikely`, `unlikely`, `possible`, `likely`, `certain`, then a short reason; `Effects:` says how bad it is, starting with one of `minor`, `moderate`, `serious`, `critical`, then what goes wrong for the user or the project (a minor objection is marked `Effects: minor`); `Fix effort:` estimates the complexity of the remedy, starting with one of `trivial`, `small`, `medium`, `large`, then a short reason.

Every item of the summary is on its own source line, so the four items stay apart whether the attachment is rendered as Markdown (as a list) or shown as plain text. kankan relies on no rendering by the board: the attachment is uploaded and downloaded as before, and [`kanban_requirements.md`](kanban_requirements.md) is unchanged.

## 4. What stays unchanged

**Implements F§4.** `agentcmds.changes` and `read_report` do not parse the report: the existing checks (a readable, non-empty file outside the worktree, at most 1 MiB) stay, `report_header` still prefixes `# Review <n> by <type> (<display>)`, and the review cycle and `Review overflow` routing are those of [review loops](review-loops_spec_technical.md). `tune` resolves overrides and extensions as before, so an override's report format replaces this one and an extension is appended after it. `kankan-teamreview` is unchanged. `kankan-implementation` gains the outcome and request rules of §2a.4; it still counts every numbered objection once, and a summary is part of its objection.

## 5. The user manual

**Implements F§5.** In `docs/user-manual.md`, the paragraph of the review phase that describes the review cycle (the one naming `Review overflow`) gains two sentences: with the default review skill a reviewer reports every problem it finds in the change in one report, minor ones included; each objection opens with a plain-language summary (when it happens, likelihood, effects and fix effort) so that a board member can weigh a report without reading the code; a repository's own review skill or the card's instructions may ask otherwise. The manual names no technical document.

## 5a. The manual on repeated passes

**Implements F§5, second paragraph.** The same paragraph of `docs/user-manual.md` gains, after the sentence on the summary: the reviewer reads the whole change again until a complete pass finds nothing new (2 to 6 passes); the comment `Review passes: 3 (4, 2, 0 new objections)` shows how many problems each pass found; a problem that the implementer answered with a reason is not raised again unless the reviewer finds that reason wrong or outdated, and then only once. It also says that a board member's request reopens only answers given before it; once the implementer refuses the requested problem with a reason, that request no longer reopens it; an answer given after the request can be contested at most once before the problem is settled unless a new request or a code change unsettles the answer, except that a requested correct problem left unfixed remains raisable; a correct requested problem is fixed rather than left out because of cost; and a refused requested fix gets its reason in a comment on the card.

## 6. Test strategy

**Implements F§6.** No test runs a real reviewer offline; the skill text is the contract the offline tests check.

- `tests/test_skill_texts.py`:
  - `test_reviewer_skill_reports_every_problem` (F§6 test 1): the review skill contains the two sentences of §2 and still contains "Number the objections from most severe to least severe" and "do not report it again";
  - `test_reviewer_skill_opens_each_objection_with_a_summary` (test 2): the fenced template of step 5 contains, in order, a numbered title line, `> **Summary**`, four lines beginning `> - When it happens:`, `> - Likelihood:`, `> - Effects:`, `> - Fix effort:`, an empty line, then at least one unquoted line (the technical part); before the template, step 5 requires English for the report. After the template, it requires plain English for the summary and names each scale's values on the line or sentence of its own label (`Likelihood:` with the five likelihood values, `Effects:` with the four severity values, `Fix effort:` with the four effort values);
  - `test_user_manual_describes_thorough_review_reports` (test 5): `docs/user-manual.md` mentions the report of every problem and the four summary items.
- Test 4 is covered by existing tests: `test_review_changes_header_and_fourth_report_to_integration` in `tests/test_agentcmds.py` attaches reports without summaries with their header and routes them, and `test_override_replaces_and_keeps_shipped_front_matter_when_missing` in `tests/test_effective_skills.py` shows an override replacing the default text.
- Test 3 is a live check: `docs/developer-manual.md` [§3.5](../docs/developer-manual.md#35-live-run-with-real-agents) gains the checklist item **Thorough review report**, with a written answer key: six distinct planted problems spread over at least three files of the disposable clone (for example a wrong boundary, an unchecked error, a missing test for a new branch, a security slip, a misleading name), their expected severity order (ties allowed) and the designated minor one. A task card with the default review skill and no card instruction changing review depth reaches `Review` with them on its branch; the first `review_<n>.md` lists all six in the expected order, each opening with an English summary with scale values from F§3, the minor one's `Effects:` beginning with `minor`. The checker opens the attachment from the card on Trello and confirms the four items appear on separate lines, whether Trello shows it rendered or as plain text.
- For the repeated passes, in `tests/test_skill_texts.py`:
  - `test_reviewer_skill_repeats_complete_passes` (test 6): step 2 contains the sentences quoted in §2a.1 and §2a.2, including the new private directory, the `pass-<n>.diff` files in it, the aim and the resumed review with a new private directory and working file, and names pass 1, pass 2 and the later passes in this order;
  - `test_reviewer_skill_follows_related_problems_and_earlier_answers` (test 7): the related problems, the fixes reviewed as new code, the two rewritten earlier-report bullets (the once-only contest, the request reopening only earlier answers, and a correct requested problem left unfixed staying raisable); step 1 names the `Review outcome:` comments and asks for the missing part of a cut output; the sentence "You may raise a problem from an earlier report if it is still present" is gone; the implementation skill lists the correct objections left unfixed after the invalid ones, with their headings, treats a board member's request to fix a correct problem as binding, publishes refused requested fixes after any report outcome in the `Review outcome: requested fixes` note with report, number, title and reason, and does not judge an answered request again merely because it remains in the comments, while still judging a later review objection that contests the answer as part of its report;
  - `test_reviewer_skill_reports_its_passes` (test 8): the three forms of the note, in step 4, "whether or not you found problems", before `kankan done --json` and before the `kankan changes` of step 5;
  - `test_user_manual_describes_repeated_review_passes` (test 10): the paragraph naming `Review overflow` mentions the repeated passes, `Review passes:`, the answered problems, the binding request of a board member, the rule that a request reopens only earlier answers, the at-most-once contest of a post-request answer and the visible reason for a refused requested fix.
- Test 9 is a live check, the item **Repeated review passes** of `docs/developer-manual.md` [§3.5](../docs/developer-manual.md#35-live-run-with-real-agents). A disposable clone gets a card whose branch is `fc4fcb7` and whose integration branch is `a9b02aa`, both kept in this repository's history, with no later commit reachable, so that the reviewer cannot read the fixes. The item lists the six known problems for the person who checks, asks to record how many the report names, states that there is no minimum, and says how to repeat the rehearsal of §2a.5 without a board. `ACCEPTANCE["thorough-review"]` gains 6 to 8 and 10 with the tests above (6 and 8 also with the existing `skill show` test) and 9 as `()` with `LIVE_CHECKS[("thorough-review", 9)] = "Repeated review passes"`.
- `tests/test_acceptance_index.py`: `SECTIONS` gains `"thorough-review": 6`; `ACCEPTANCE["thorough-review"]` maps 1 and 2 to the two skill text tests together with `effective_skills:skill_show_header_comment_format_and_outside_any_project_prints_default` (that `kankan skill show` prints the shipped text), 3 to `()` with `LIVE_CHECKS[("thorough-review", 3)] = "Thorough review report"`, 4 to the two existing tests above and 5 to the user manual test.
- The existing skill tests (`test_every_command_named_in_skills_exists_with_options`, the packaging tests of `SKILL.md`) keep passing: the template names no `kankan` command.
