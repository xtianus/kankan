# Thorough review reports (not implemented) — functional specification

A reviewer reports every problem of the change in its first report, and each problem in its report opens with a short plain-language summary that a board member can read without going into the code.

This revises [skills F§3.4](workflowskills_spec_functional.md#34-kankan-review) (what the review skill tells the reviewer) and complements the review and its report as [workflow F§6.6](workflow_spec_functional.md#66-review) describes them, with the routing of [review loops F§1](review-loops_spec_functional.md#1-review-routing) (four reports per cycle), which stay as they are.

## 1. Problem

A reviewer that finds problems often stops after four or five objections. The implementer fixes them, the card comes back to `Review`, and the next reviewer finds further problems that were already in the code the first reviewer saw. Each such round uses one of the 4 reports of the review cycle ([review loops F§1](review-loops_spec_functional.md#1-review-routing)) and a full fix and review round. A problem found only in the fourth report reaches `Integration` unfixed.

A report also explains each problem in technical terms only: place, reason and requested change. A board member who wants to judge how much a problem matters has to read the code to understand when it happens, how likely it is and what it would break.

## 2. Exhaustive review

The review covers the whole change: every file the card branch changes against the integration branch, read with the surrounding code needed to judge it, the tests the branch adds or changes, and the fixes made for earlier reports of the card. Whether the reviewer runs tests is unchanged ([skills F§3.4](workflowskills_spec_functional.md#34-kankan-review)).

A report lists **every** problem the reviewer finds in the change, however many and however minor: the reviewer never stops after a few objections with the intent of leaving the others for a later review. The problems are those the review already looks for (correctness against the specification, missing parts, tests and security) together with maintainability problems the change introduces. A defect that the change neither introduces nor makes worse is not an objection.

- Each objection still raises one problem, and the objections still go from most severe to least severe ([skills F§3.4](workflowskills_spec_functional.md#34-kankan-review)). A long report is expected when the change has many problems.
- A minor problem is reported, and its summary says it is minor (§3). The implementer still judges each objection and may leave a correct one unfixed when its cost is too high for its benefit ([skills F§4.1](workflowskills_spec_functional.md#41-review-outcomes)).
- As before, an issue settled by a board member's answer to a block is not reported again. A problem raised by an earlier report and still present may be raised again.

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
- These are rules of the default review skill. A repository that overrides the review skill in `kankan.tune` ([skills F§7](workflowskills_spec_functional.md#7-kankantune-overriding-and-extending-skills)) keeps the review depth and report format of its own skill; one that only extends it gets these rules followed by its extension. Card instructions for the review phase, which may say how deeply to review ([workflow F§11.6](workflow_spec_functional.md#116-precedence)), prevail over them as over any working step of the skill.
- The implementer judges and counts the objections and posts the review outcome for every report it judges, as before ([skills F§4.1](workflowskills_spec_functional.md#41-review-outcomes)).
- Team review, in analysis and implementation, is unchanged: teammates' findings have no summary.

## 5. The user manual

The user manual's description of the review phase says that, with the default review skill, a reviewer reports every problem it finds in the change in one report, minor ones included, and that each objection opens with a plain-language summary (when it happens, likelihood, effects and fix effort), so that a board member can weigh a report without reading the code; a repository's own review skill or the card's instructions may ask otherwise.

## 6. Acceptance tests

1. `kankan skill show kankan-review` prints the default review skill, which tells the reviewer that the review covers the whole change and that a report lists every problem found, minor ones included, without stopping after a few objections.
2. The same text tells the reviewer to open each numbered objection with the summary of §3: the `**Summary**` blockquote, its four items `When it happens:`, `Likelihood:`, `Effects:` and `Fix effort:` with the three scales, and a blank line before the place, reason and requested change.
3. Live check: a card whose branch carries at least six planted problems spread over several changed files, one of them minor, gets a first review report listing all six, from most severe to least severe. Every objection opens with a summary in English whose four items show as separate lines when the attachment is viewed on the board, each scale value being one of those of §3, and the minor problem's `Effects:` begins with `minor`.
4. A report whose objections have no summary, written by a reviewer following a `kankan.tune` override of `kankan-review` that asks for none, is attached with its header and the card moves as before.
5. The user manual's review phase mentions the exhaustive report and the summary of each objection.

## 7. Out of scope

- Any new check by kankan of the report's content or of its summaries, and any refusal of a report because summaries are missing.
- Summaries in team review findings, in the implementer's review outcome comment, or in the card's comments.
- Changing the number of reports in a review cycle.
