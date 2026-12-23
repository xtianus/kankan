# Thorough review reports — functional specification

A reviewer reports every problem of the change in its first report, and each problem in its report opens with a short plain-language summary that a board member can read without going into the code. To find them all, the reviewer goes through the whole change repeatedly until a complete pass finds nothing new.

This revises [skills F§3.4](workflowskills_spec_functional.md#34-kankan-review) (what the review skill tells the reviewer) and [skills F§4.1](workflowskills_spec_functional.md#41-review-outcomes) (what the implementer does with the objections and posts as their outcome), and complements the review and its report as [workflow F§6.6](workflow_spec_functional.md#66-review) describes them, with the routing of [review loops F§1](review-loops_spec_functional.md#1-review-routing) (four reports per cycle), which stay as they are. Section 2.3 also replaces the last sentence of [review-skip F§5](review-skip_spec_functional.md#5-what-the-next-reviewers-do), on correct objections left unfixed for another reason than the skip rules.

## 1. Problem

A reviewer that finds problems often stops after four or five objections. The implementer fixes them, the card comes back to `Review`, and the next reviewer finds further problems that were already in the code the first reviewer saw. Each such round uses one of the 4 reports of the review cycle ([review loops F§1](review-loops_spec_functional.md#1-review-routing)) and a full fix and review round. A problem found only in the fourth report reaches `Integration` unfixed.

Telling the reviewer to list every problem (§2) was not enough. On 2026-12-22 the card `fuhySwye` received five reports, all written under that rule. Each review was a single reading of the change that took one to two minutes, and the first one ended with two objections. The four later reports held 13 more:

| Objections after the first report | Number |
|---|---|
| already present in a revision that an earlier review had covered | 10 |
| repeated after the implementer had answered that they are correct but would not be fixed | 2 |
| caused by a fix made since the previous review | 1 |

Other cards of the same week also used all 4 reports of their cycle.

A report also explains each problem in technical terms only: place, reason and requested change. A board member who wants to judge how much a problem matters has to read the code to understand when it happens, how likely it is and what it would break.

## 2. Exhaustive review

The review covers the whole change: every file the card branch changes against the integration branch, read with the surrounding code needed to judge it, the tests the branch adds or changes, and the fixes made for earlier reports of the card. Whether the reviewer runs tests is unchanged ([skills F§3.4](workflowskills_spec_functional.md#34-kankan-review)).

A report lists **every** problem the reviewer finds in the change, however many and however minor: the reviewer never stops after a few objections with the intent of leaving the others for a later review. The problems are those the review already looks for (correctness against the specification, missing parts, tests and security) together with maintainability problems the change introduces. A defect that the change neither introduces nor makes worse is not an objection.

- Each objection still raises one problem, and the objections still go from most severe to least severe ([skills F§3.4](workflowskills_spec_functional.md#34-kankan-review)). A long report is expected when the change has many problems.
- A minor problem is reported, and its summary says it is minor (§3). The implementer still judges each objection and may leave a correct one unfixed when its cost is too high for its benefit ([skills F§4.1](workflowskills_spec_functional.md#41-review-outcomes)), except when a board member asked for its fix (§2.3).
- As before, an issue settled by a board member's answer to a block is not reported again. Problems raised by an earlier report follow §2.3.

### 2.1 Repeated passes

A review consists of several passes. In each pass the reviewer goes through the whole change again, looking for problems it has not listed yet. The passes look at the change from different sides: whether it does everything the specification asks, how the code behaves when something fails or arrives in an unusual order, and whether the tests, the documents and the project's own rules are respected.

- The review ends after the first complete pass that finds no new problem, but it always has at least two passes. A card is therefore declared free of problems only after two complete passes without a finding.
- After 6 passes the review ends even if the last one still found something, and the reviewer sends what it has.
- The reviewer aims for at least 10 different problems in a review. The number only encourages it to keep looking: it does not change when the review ends, and nothing is reported when it is not reached. Fewer problems, or none, are a normal result, and the reviewer never reports a doubtful or invented problem to reach the number.
- The card gets one report with the problems of all passes, ordered by severity as before. Nothing is sent to the implementer between passes.
- A review that is suspended or passed to another reviewer before it ends starts again from the first pass.
- These rules hold for every review of a card, whatever the reviewer's harness, model and effort.

A review therefore takes several times longer than a single reading. In exchange the card should go back to `Implementation` fewer times.

### 2.2 Related problems

When the reviewer finds a problem, it looks for the same kind of mistake elsewhere in the change, and for other circumstances in which the same piece of code goes wrong, and reports them in the same report. The requested change covers all the situations found, so that the fix does not leave a variant of the problem for the next review.

### 2.3 Later reviews of the same card

A later review covers the whole change again, not only the fixes. Each fix is reviewed as new code, including what it may have broken.

The review outcome comment tells the reviewer what was decided. Besides the objections judged not valid, it lists each objection that is correct but was left unfixed, with the reason. A heading names each group, and each item has the number and title of its objection.

- Skipped objections follow [review-skip F§5](review-skip_spec_functional.md#5-what-the-next-reviewers-do). The rules below are for the other objections; once a board member's request about a skipped objection has been answered, they also govern that answer.
- A board member may ask in a comment for the fix of a review objection, including an earlier skipped objection or one answered as not valid or as correct but left unfixed. The implementer judges the requested objection. When it is correct and still present, the request is binding: the implementer fixes it and does not leave it unfixed because the fix costs too much. When it is wrong or unsound, the implementer refuses it visibly before handing the card on. The comment begins `Review outcome: requested fixes`, and each refused item has the form `- review_<n>.md <m>. <title>: <reason>`, naming the report, the objection's number and title and the reason. When the same refusal is also an objection of the report being judged, it appears in that report's outcome too; that outcome comes first, and the requested-fix comment uses the report and number the request names. Once a fix or a refusal has answered a board member's request, the implementer does not judge that request again merely because it stays in the card's comments, unless the request or the code it names changed; a later review objection that contests the answer is judged as part of its report.
- A board member's request reopens only answers given before that request. Once the implementer refuses the requested problem with a reason, the old request no longer reopens it.
- A problem listed as not valid or as correct but left unfixed is not raised again, unless a board member asked in a comment after that answer to fix it, or the reason given is wrong or no longer holds because the code has changed since. The objection then quotes the request or says why the answer does not settle it, and names the report that raised it. The reviewer may contest an answer only once if it is wrong or no longer holds. After the implementer answers that contest, the problem is settled unless a board member writes a new request or the code changes so that the answer no longer holds. This once-only limit does not settle a requested problem judged correct but left unfixed.
- A problem that should have been fixed but is still present is raised again as before; in particular, a requested problem that the implementer judges correct but leaves unfixed should have been fixed and remains raisable while it is present. A problem without an answer, such as one of a fourth report that nobody judged, is raised again too.
- When only settled or skipped problems remain, the review has found no problems and the card goes to `Integration`.

### 2.4 The passes on the card

Just before it sends the report or declares the card free of problems, the reviewer comments how many passes it made and how many new problems each one found, for example `Review passes: 3 (4, 2, 0 new objections)`. A problem is new in a pass when this review has not listed it yet, even when an earlier report raised it. The comment is posted also when the review finds no problems (`Review passes: 2 (0, 0 new objections)`). A review ended by the limit of §2.1 says so: `Review passes: 6, limit reached (5, 3, 2, 2, 1, 1 new objections)`. A board member can tell from it whether the reviewer looked again.

## 3. The summary of each objection

Each numbered objection opens, right after its number and short title, with a **summary**, before the technical part (place, reason and requested change). The summary is a Markdown blockquote: its first line is `**Summary**`, followed by four list items, one per line, each beginning with its label; every line of the summary starts with `>`, and a blank line separates the summary from the technical part. It therefore shows as a quoted box with four separate items, apart from the rest of the objection.

The summary uses plain language. It names no function, file or line and explains the problem to someone who knows what the program does but not how it is written:

| Item | What it says |
|---|---|
| `When it happens:` | the circumstances in which the problem shows up |
| `Likelihood:` | how likely those circumstances are, as one of `very unlikely`, `unlikely`, `possible`, `likely`, `certain`, followed by a short reason |
| `Effects:` | how bad it is, as one of `minor`, `moderate`, `serious`, `critical`, followed by what goes wrong for the user or the project when it happens (wrong result, lost data, crash, confusing message, harder maintenance) |
| `Fix effort:` | the estimated complexity of the remedy, as one of `trivial`, `small`, `medium`, `large`, followed by a short reason |

For example, objection 2 of a report may read `2. Lost commit when a card is moved by hand`, then the summary with the items "When it happens: a card is moved by hand while its agent is committing", "Likelihood: unlikely, the window lasts a few seconds", "Effects: serious, the agent's commit is lost and the card must be implemented again" and "Fix effort: small, one more check before the move", then, after a blank line, the place, the reason and the requested change as before.

The summary is written in English, like the rest of the report.

## 4. What does not change

- kankan attaches the report as before, with its header naming the reviewer ([workflow F§6.6](workflow_spec_functional.md#66-review)), and routes the card as before ([review loops F§1](review-loops_spec_functional.md#1-review-routing)). Whether the objections have a summary, or a correct one, affects neither the attachment nor the card's move; the existing checks on the report file (such as its size) are unchanged.
- These are rules of the default review skill. A repository that overrides the review skill in `kankan.tune` ([skills F§7](workflowskills_spec_functional.md#7-kankantune-overriding-and-extending-skills)) keeps the review depth, passes and report format of its own skill; one that only extends it gets these rules followed by its extension. Card instructions for the review phase, which may say how deeply to review ([workflow F§11.6](workflow_spec_functional.md#116-precedence)), prevail over them as over any working step of the skill.
- The implementer still judges each objection against the code and the specification, counts every numbered objection once and posts the review outcome for every report it judges, as before ([skills F§4.1](workflowskills_spec_functional.md#41-review-outcomes)). The comment's first line and counting rules are unchanged, but its body gains the headings and numbered lists of invalid and correct-but-unfixed objections (§2.3); a board member's request to fix a correct problem binds the implementer; and a refused requested fix is answered visibly on the card.
- Team review, in analysis and implementation, is unchanged: teammates' findings have no summary.

## 5. The user manual

The user manual's description of the review phase says that, with the default review skill, a reviewer reports every problem it finds in the change in one report, minor ones included, and that each objection opens with a plain-language summary (when it happens, likelihood, effects and fix effort), so that a board member can weigh a report without reading the code; a repository's own review skill or the card's instructions may ask otherwise.

It also says that the reviewer repeats its reading until a complete pass finds nothing new and aims for many problems without having to reach a number, that the `Review passes` comment shows the result, and how later reviews treat answered problems: a request reopens only earlier answers, an answer given after the request can be contested at most once, a correct requested problem is fixed rather than left out because of cost, and a refused requested fix gets a reason on the card.

## 6. Acceptance tests

1. `kankan skill show kankan-review` prints the default review skill, which tells the reviewer that the review covers the whole change and that a report lists every problem found, minor ones included, without stopping after a few objections.
2. The same text tells the reviewer to open each numbered objection with the summary of §3: the `**Summary**` blockquote, its four items `When it happens:`, `Likelihood:`, `Effects:` and `Fix effort:` with the three scales, and a blank line before the place, reason and requested change.
3. Live check: a card whose branch carries at least six planted problems spread over several changed files, one of them minor, gets a first review report listing all six, from most severe to least severe. Every objection opens with a summary in English whose four items show as separate lines when the attachment is viewed on the board, each scale value being one of those of §3, and the minor problem's `Effects:` begins with `minor`.
4. A report whose objections have no summary, written by a reviewer following a `kankan.tune` override of `kankan-review` that asks for none, is attached with its header and the card moves as before.
5. The user manual's review phase mentions the exhaustive report and the summary of each objection.
6. The default review skill printed by `kankan skill show kankan-review` tells the reviewer to repeat complete passes until one finds nothing new, with at least 2 and at most 6 passes, to aim for at least 10 problems without inventing any, and to send a single report. It also tells the reviewer to make a new private directory outside the worktree for every review, holding the working file and the pass diffs, and to start a resumed or reassigned review again with a new private directory and working file.
7. The same text tells the reviewer to look for related problems (§2.2), to review fixes as new code, and when a problem of an earlier report may be raised again (§2.3), including the rule that a request reopens only earlier answers, that an answer after the request can be contested at most once, and that a requested correct problem left unfixed remains raisable. The default implementation skill tells the implementer to list in the outcome comment the correct objections left unfixed, each with its number, title and reason, that a board member's request to fix a correct problem binds the implementer, and that a refused requested fix is published after any report outcome in a comment beginning `Review outcome: requested fixes`, with one report, number, title and reason per item; once a fix or refusal has answered a request, the same request is not judged again unless the request or the code it names changed.
8. The same text gives the `Review passes` comment in its three forms (problems found, none found, limit reached) and requires it before the card leaves `Review`.
9. Live check: the first implementation of the card `fuhySwye`, which is kept in this repository's history, is reviewed again with the new skill. Six problems are known to be in it, of which the original first report named one. The card has a `Review passes` comment with at least two passes, the last with 0 new objections or the limit stated. How many of the six the new first report names is recorded to compare reviewers and later versions of the skill. There is no minimum, and a low number is not a failure.
10. The user manual's review phase mentions the repeated passes, the `Review passes` comment, the problems that are not raised again after the implementer's answer, the binding request of a board member, the bounded contest of an answer given after such a request, the continued raising of a requested correct problem left unfixed and the visible reason of a refused requested fix.

## 7. Out of scope

- Any new check by kankan of the report's content or of its summaries, and any refusal of a report because summaries are missing. The same holds for the passes: kankan does not count them, and a missing `Review passes` comment does not stop the card.
- Choosing the reviewer's model or effort: the board's setting cards do that. A stronger effort remains the user's way to get a deeper review.
- Rules by which the implementer skips an objection: [review-skip](review-skip_spec_functional.md) has them. With the aim of 10 problems (§2.1) they keep costly fixes of unimportant problems out of the work.
- Summaries in team review findings, in the implementer's review outcome comment, or in the card's comments.
- Changing the number of reports in a review cycle.
