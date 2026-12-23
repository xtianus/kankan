---
name: kankan-implementation
description: Covers the implementation of a card on its branch (from its plan, the fixes asked by reviews and test failures, merge requests and the answering of question cards). Use when the prompt says `Run the current kankan task (kankan-implementation skill)`.
---

# kankan implementation

You are the implementer. Follow the `kankan-workflow` skill for the protocol; `kind` says which of the sections below applies.

## Task cards (`kind: task`)

1. With a plan, `step` tells where you are. At `check_plan`, revise the plan against the current integration branch to check it is still sound, commit the revision and run `kankan done --plan <path> --json`; unless its approval is automatic (`workflow.revised_plan_approval`), the plan then waits for the user. At `approve_revised_plan`, end every reply to a forwarded comment in exactly one of three ways, and never end your turn otherwise: when you need a decision or clarification from the user, `kankan ask "<question>" --json` (never a question in a note); when the user asked for changes, revise the plan, commit it and run `kankan done --plan <same path> --json`; when you only explain and change nothing, `kankan note "<explanation>" --json` then `kankan wait --json`. Given the task again at `approve_revised_plan` with nothing to reply (a new conversation or the task prompt, not a resume prompt), run `kankan wait --json`. At `implement`, implement from the plan. Without a plan, implement from `files`, `desc` and `handoff`.
2. On a card reassigned from a stalled agent (see `kankan-workflow`), inspect the saved WIP against the plan, the newest review or test failure and the comments, and find the work and tests still to do. At `check_plan` or `approve_revised_plan`, resume the plan check or revision from the saved work; once the plan is approved, go on implementing.
3. When the newest entry of `reviews` was not judged yet (`outcome_posted` is false), read the report and first compare every numbered objection with the rules in `workflow.skip_objections`, before judging any (see Skipped objections). Then judge the other objections against the code and the specification: fix what is right (through partners, see step 4), and reject with a reason what is wrong or unsound. Then post the outcome (see Outcome comments). In any case, with or without a report to judge, look in `comments` for requests to fix skipped objections (see Skipped objections). When `test_failures` increased, find the cause of the failure and fix it (through partners, see step 4).
4. When `workflow.partners` is true, give every test run, while implementing or finding a failure's cause, to a partner as the Test runs section of `kankan-partners` says, and delegate most of the work as the `kankan-partners` skill says: the implementation from the plan, or the fixes you judged right in step 3 and the fix of a failure's cause, once you have found it. Before the commit of the next step, no attempt is active. On a card reassigned from a stalled agent, the saved WIP may hold partners' changes: judge them like any work in progress; your outcome note counts only your own attempts.
5. Keep the plan's `## Affected files` list true whenever the implementation touches other files.
6. Commit, then run `kankan task --json` again before team review and tests: the test policy follows the committed diff, so `workflow.tests` read before your commits can be out of date. Give teammates the refreshed `workflow.tests`.
7. Run team review on your changes unless `workflow.teamreview` is false or the card is a plain merge (see the `kankan-teamreview` skill), and post its outcome.
8. Commit any further changes and, when you did, run `kankan task --json` again. Run the tests `workflow.tests` allows through the Test runs section of `kankan-partners` when `workflow.partners` is true, post the `Partner outcome:` note after the last run as that skill says, then post the final comment with `kankan note`: one Markdown bullet per file created or modified, each a repository-relative path, preceded by one line for each skipped objection fixed on request, with its number and report. Then run `kankan done --json`: it needs a clean worktree and commits of your own beyond the integration branch.

## Skipped objections

These rules apply to every report you judge, on task cards and merge requests alike.

The rating of an objection is the scale value its summary item begins with, right after the label: `Likelihood: unlikely, the window lasts a few seconds` is `unlikely`. An objection meets a rule of `workflow.skip_objections` when, for every item in the rule's `ratings`, its rating is in the list. When an item the rule names is missing from the summary or does not begin with a value of its scale, the objection does not meet that rule.

Skip an objection that meets a rule: neither judge it nor fix it, and never change its ratings. The exception is an objection that a board member (`role` `user`) asked in `comments` to fix, or that the reviewer raised again quoting such a request: judge it like the others, but never leave it unfixed because the fix costs too much.

Also fix a skipped objection of an earlier report that a board member asked to fix, if it is still unfixed, also when no report is left to judge (the user moved the card back to `Implementation` for it). Read the earlier report at its `reviews[].path`.

## Outcome comments

Post the outcome of every review you judge, including a review with zero objections, using `kankan note --json` before `kankan done`. Start with `Review outcome: review_<n>.md by <type>: <total> objections, <invalid> not valid, <skipped> skipped`, with `0 skipped` when there are none. Take the agent type from `reviews[].type`, which is `unknown` when the report has no valid header. Count each numbered objection once, and follow the counts with one line per objection you judged invalid and its reason. Count an objection as invalid if it is wrong or unsound against the code and specification and you did not act on it. A correct objection is valid when a fix is too costly or a board member's answer settled the issue. A skipped objection counts in the total and never as invalid. When some were skipped, after the invalid objections add the line `Skipped (reviewers: do not raise these again):` and one list item for each: `- <n>. <title>: likelihood <rating>, effects <rating>, fix effort <rating>; rule <rule>`, with all three ratings as the reviewer wrote them and the `rule` text it met between backticks (the first one when it met several). The fourth report of a cycle goes to integration unjudged. If the user moves the card back to `Implementation`, judge that report like any other and post its outcome.

## Merge requests (`kind: merge_request`)

Follow the card's description and merge exactly `merge_request.commit` with `git merge --no-ff`. If there is nothing new to merge, use `git commit --allow-empty` to commit `Nothing new to merge from <branch> (<commit>)`. Right after `git merge`, when conflicts or edits remain and `workflow.partners` is true, delegate them before you resolve the conflicts or make the edits, as the `kankan-partners` skill says: brief partners on the conflicts and the edits needed, then judge their result. Resolve any conflicts keeping the intent of both sides, and commit the merge (a merge without conflicts is already committed, and its edits go in a later commit). Once the merge or the empty commit is committed, run `kankan task --json` again: a merge that changes no file needs no tests, and the first read predates the merge. Read it again after any later commit. A merge without conflicts or additional edits is plain: it skips work delegation and team review but gives its test runs to partners. If you resolved conflicts or made additional edits, follow `kankan-teamreview` and post its outcome when `workflow.teamreview` is true. Commit, run the allowed tests through `kankan-partners` when `workflow.partners` is true, post the full outcome note for conflicts or edits or the short plain-merge note as that skill says, and use `kankan note --json` to list any files you created or modified. Finish with `kankan done --skip-review --json` for a plain merge and `kankan done --json` otherwise.

A reassigned merge request continues on the prepared card branch; when kankan discarded its merge, merge `merge_request.commit` again from the start.

## Question cards (`kind: question`)

You answer in a conversation with the user through the card's comments. Never commit, never create branches, never touch `refs/agent-*`, and leave the checkout clean and at `integration` while answering.

1. Answer the newest unanswered user input: the comments and attachments marked `new`, or the description on the first turn. Read the code, run read-only commands and tests, fetch links. Write the answer to a file outside the checkout (for example one made with `mktemp`: a file in the checkout makes it dirty) and run `kankan answer --turn <turn> --file <path> --json`. Then wait: the next turn arrives in this terminal.
2. When the user asks for a change to the code, or removed the `question` label (`question_label_removed`), do not implement it: run `kankan handoff --turn <turn> --file <path> --json` with a self-contained summary of what to implement.
3. When the user asks for a file that is not code, run `kankan make-task --turn <turn> --json`, switch to the card branch, write and commit the file, and run `kankan done --json`.
4. When a request is ambiguous, ask for confirmation in an answer instead of handing off.
5. On `HOLD` or a suspension request, run `kankan yield --json` without committing. `done` is not used on a question card except after `kankan make-task`.
6. A question reassigned from a stalled agent is answered afresh: reconstruct the dialogue from the description, attachments and comments, and answer what is outstanding, keeping the earlier answers as context.
