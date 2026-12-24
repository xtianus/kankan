# Skipping low-value review objections — technical specification

Implements [review-skip F](review-skip_spec_functional.md). It extends [operations T§2.5](workflowops_spec_technical.md#25-settings) (the settings table), [skills T§6](workflowskills_spec_technical.md#6-the-task) (the task fields) and [skills T§9.3](workflowskills_spec_technical.md#93-outcome-comments) (the outcome comment), and changes the default skills of [skills T§4.1, T§4.3 and T§4.4](workflowskills_spec_technical.md#4-skill-contents).

## 1. Overview

kankan parses the setting and hands the rules to the implementer, already expanded into the ratings each one accepts. The implementer's skill compares them with the report's summaries, and the reviewer's skill honours the outcome comment. kankan reads neither the report nor the comment, as today ([thorough-review T§4](thorough-review_spec_technical.md#4-what-stays-unchanged)).

| File | Change |
|---|---|
| `kankan/skiprules.py` (new) | the scales, the rule type and the parser (§2) |
| `kankan/tune.py`, `kankan/messages.py` | the setting (§3) |
| `kankan/agentcmds.py` | the task field (§4) |
| `kankan/skills/kankan-workflow`, `kankan-implementation`, `kankan-review` | the skill texts (§5) |
| `kankan.tune/config.properties` | the generated description and default lines of the new key |
| `docs/user-manual.md`, `docs/developer-manual.md` | the manual and the live check (§6, §7) |

No Trello endpoint, card record field or stored state changes, so [`kanban_requirements.md`](kanban_requirements.md) and the board version stay as they are and nothing is migrated.

## 2. The rules

**Implements F§3 (syntax).** `kankan/skiprules.py` imports nothing from kankan, so `tune` can import it. It defines:

- `SCALES`: for each item, `likelihood`, `effects` and `fix effort`, its ratings from lowest to highest, in the words of [thorough-review F§3](thorough-review_spec_functional.md#3-the-summary-of-each-objection);
- `Rule`, a frozen dataclass with `text` (the rule in canonical form: lower case, single spaces, one space on each side of a comparison) and `ratings` (item to the accepted ratings, lowest first, only for the items the rule names), and a method giving the JSON form of §4;
- `parse(raw: str) -> list[Rule]`, which raises `ValueError` for an invalid value.

`parse` lowers the case and collapses every run of white space to one space. An empty result is `[]`. Otherwise it splits at `;`, and each part, stripped, at ` and `. A condition must match, in full, an item, an optional space, one of `<=`, `>=`, `<`, `>`, `=`, an optional space and a rating of that item's scale. The accepted ratings of a condition are those whose position in the scale compares accordingly, and several conditions on one item are intersected. The value is invalid when a part is empty (this covers a leading, trailing or doubled `;`), when a condition does not match, or when the accepted ratings of an item are empty. An item that accepts its whole scale stays in `ratings`: a rule that names an item needs a readable rating of it (F§2).

## 3. The setting

**Implements F§3 (the setting).** `tune.SETTINGS` gains one row, in a new section `Review` between `Overlap` and `Agents`:

| Section | Key | Kind | Default | Local |
|---|---|---|---|---|
| Review | `skip_objections_when` | `skip_rules` | the default of F§3 | no |

- `values` reads: rules separated by `;`, each one or more conditions joined by `and`; empty: skip none. It contains no `<` or `|`, because it is also a cell of the manual's table. `messages.TUNE_DESCRIPTIONS` describes the key in one line, naming the three items, and says that the implementer skips the review objections that meet a rule.
- `tune._parse` handles the kind `skip_rules` with `skiprules.parse`, so `Settings.get` returns a `list[Rule]`. The docstrings of `_parse`, `Setting.kind` and `Settings.get` name it. The key is not in `STRICT_KEYS`: an invalid value takes the default and appears in `Settings.problems()`, which `kankan status` and `kankan doctor` already print.
- A value is everything after the first `=` of its line, so the comparisons `<=`, `>=` and `=` need no escape.
- `kankan doctor` and `kankan init` add the section and the key to existing files through `tune.maintain_file`. `init` asks no question about it.

## 4. The task field

**Implements F§2 and F§3 (from the next read).** In `agentcmds.task_data`, `workflow` gains `skip_objections` in the implementation phase, except on question cards: the rules in force, in the order of the setting, `[]` when it is empty. Each entry has:

- `rule`: the canonical text of the rule;
- `ratings`: an object from each item the rule names, spelled as the summary's label in lower case (`likelihood`, `effects`, `fix effort`), to the list of accepted ratings.

For the first default rule, `ratings` is `{"likelihood": ["very unlikely", "unlikely"], "effects": ["minor", "moderate"], "fix effort": ["medium", "large"]}`. The agent tests membership and never has to order a scale. The value is read from the main checkout at each `kankan task`, like `doc_globs`, and nothing is frozen in the task: a report judged after a change follows the rules of the last read. Other phases do not get the field. The context file of partners ([strong-weak T§6.2](strong-weak_spec_technical.md)) has no `workflow` and stays as it is.

## 5. The skills

### 5.1 `kankan-workflow`

The `workflow` row of the field table adds, for implementation, `skip_objections` (the rules for skipping review objections).

### 5.2 `kankan-implementation`

**Implements F§2, F§4 and F§5 (requests).** Step 3 becomes, in substance:

- With the newest report not judged yet, first compare every numbered objection with the rules in `workflow.skip_objections`, before judging any. The rating of an objection is the scale value its summary item begins with. An objection meets a rule when, for every item in the rule's `ratings`, its rating is in the list; a missing or unknown rating does not meet the rule.
- "Skip an objection that meets a rule: neither judge it nor fix it, and never change its ratings." The exception is an objection that a board member (`role` `user`) asked in `comments` to fix, or that the reviewer raised again quoting such a request. Because the request stays in `comments`, no implementer skips that objection again; the no-rejudgement rule of [thorough-review T§2a.4](thorough-review_spec_technical.md#2a4-the-two-notes) keeps this permanent exception from repeating the same request.
- Judge the other objections as today, then post the outcome.
- For a skipped objection of an earlier report that a board member asked to fix, when the request has not already been answered, the implementer judges it even when no report is left to judge (the user moved the card back to `Implementation` for it). The earlier report is in `reviews[].path`. A correct objection still present is fixed, however costly; a wrong or unsound one gets the requested-fix refusal note of [thorough-review T§2a.4](thorough-review_spec_technical.md#2a4-the-two-notes). Once a fix or refusal has answered the request, the implementer does not judge that request again merely because it stays in `comments`, unless the request or the code it names changed; a later review objection that contests the answer is judged as part of its report. The final comment names the objection fixed on request, on task cards and merge requests alike. Thorough-review T§2a.4 extends the same request handling to objections answered as invalid or left unfixed.

The section "Outcome comments" changes the first line to `Review outcome: review_<n>.md by <type>: <total> objections, <invalid> not valid, <skipped> skipped`, with `0 skipped` when there are none. After the invalid objections and the correct objections left unfixed of [thorough-review T§2a.4](thorough-review_spec_technical.md#2a4-the-two-notes) come, when some were skipped, the line `Skipped (reviewers: do not raise these again):` and one list item for each, with number, title, the ratings as written and the `rule` text it met (the first one when it met several). A skipped objection counts in the total and never as invalid. The start of the line is unchanged, so `outcome_posted` in `agentcmds._reviews` keeps working, and older comments without the count stay valid.

`kankan-teamreview` keeps its own format, without a skipped count.

### 5.3 `kankan-review`

**Implements F§5 and F§6.** In step 2:

- The skip rule is: "Never raise again a problem that a `Review outcome:` comment lists as skipped, not even in other words or with other ratings. There are two exceptions: a board member asked in `comments` to fix it and the implementer has not answered that request yet (quote the request in the objection), or changes made after the skip made it more likely or its effects worse (say what changed). When the implementer answers the request, follow the rules for earlier reports below instead of the skip." It combines with the earlier-report rules of [thorough-review T§2a.3](thorough-review_spec_technical.md#2a3-earlier-reports), so a request cannot reopen the problem again after the implementer's post-request answer.
- The reviewer reports every other problem whatever its ratings: the implementer applies the rules.
- The sentences asserted by the present tests ("The review covers the whole change.", "List every problem you find in the change, …", "do not report it again") stay word for word. Step 4 posts the `Review passes` note of [thorough-review T§2a.4](thorough-review_spec_technical.md#2a4-the-two-notes) first; with only skipped problems left there is nothing to report, so the reviewer then runs `kankan done`.

## 6. The manuals

**Implements F§7.** In `docs/user-manual.md`, a paragraph after the one that describes the review cycle (the one naming `Review overflow`) says what is skipped by default, where the outcome comment lists it, how to ask for the fix of a skipped objection, that a correct requested objection is fixed while a wrong or unsound one is refused with a reason on the card, that an answered request does not reopen the problem indefinitely, that changing the rules later does not reopen what was already skipped, and that `skip_objections_when` changes the rules or, empty, turns them off. Below the configuration reference table, a short passage explains the syntax: the items, the comparisons, the three scales in order, `and`, `;`, and two examples. The table row is the one `tests/test_acceptance_index.py` generates from `tune.SETTINGS`. The manual names no technical document.

`docs/developer-manual.md` §3.5 gains the checklist item **Skipped review objections** for F§8 test 6:

1. Use the default skills and settings and a card whose branch contains three planted problems. Under `## agent: review`, tell the reviewer to report exactly these three, with the ratings of F§8 test 6. Check the implementer's fix and its outcome comment.
2. Remove the `## agent: review` section before the card is reviewed again, so that the second reviewer works from the default skill alone. Check that it raises neither skipped problem.
3. The clean second review sends the card on to `Integration`, and possibly to `Done`. Comment as a board member asking to fix the first skipped objection, move the card back to `Implementation` from wherever it is, and check that it is fixed although no report is left to judge.

## 7. Test strategy

**Implements F§8.** No offline test runs a real agent. The parser, the task field and the skill texts are the contract.

- `tests/test_skiprules.py` (new): the default value gives the two rules with the accepted ratings of F§2; each comparison on each scale, at its ends too; `A >= x and A <= y` ranges; an item left out is absent from `ratings`; case, missing and repeated spaces give the same canonical text; an empty value gives `[]`; every invalid value of F§8 test 3, plus a leading `;`, a trailing `and` and a missing item, raises `ValueError`. One test checks that `SCALES` has the words the review skill prescribes for each label, in the same order, so the two cannot drift apart.
- `tests/test_tune_settings.py`: the section lists gain `Review`, the count of rows grows by one, the default is that of the specification, and an invalid value gives the default rules and a problem naming the key, also in the local file over a valid committed value.
- `tests/test_status.py` and `tests/test_doctor.py`: an invalid value shows in the output of `kankan status` and as a `settings` check of `doctor`.
- `tests/test_task_json.py`: `workflow.skip_objections` has the two default rules on an implementation task; a changed committed value, a local value over it and an empty value each show at the next `kankan task` of the same task; analysis, review and question tasks lack the field.
- `tests/test_skill_texts.py`: the implementation skill names `workflow.skip_objections`, has the quoted sentences of §5.2 and the new first line of the outcome comment (the present assertion on the old format changes), and orders the comparison before the judging; the review skill has the quoted sentence of §5.3, its two exceptions and the rule that an answered request follows the earlier-report rules instead of the skip; the user manual has the passages of §6.
- `tests/test_acceptance_index.py`: `SECTIONS` gains `"review-skip": 8`, `ACCEPTANCE["review-skip"]` maps tests 1 to 5 and 7 to the tests above, and test 6 is a live check, `LIVE_CHECKS[("review-skip", 6)] = "Skipped review objections"`.

## 8. Known limitations

- The agent makes the comparison, so kankan does not guarantee it. The outcome comment shows the ratings and the rule, which lets the user check it.
- Reviewers recognize a skipped problem by reading its title and the earlier report. A problem described very differently could come back, and it is skipped again if its ratings meet a rule.
- An override of the implementation skill written before this feature ignores `workflow.skip_objections` and keeps the earlier behaviour.
