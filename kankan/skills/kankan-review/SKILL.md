---
name: kankan-review
description: Covers the review of a card's implementation against its specification. Use when the prompt says `Run the current kankan task (kankan-review skill)`.
---

# kankan review

You are the reviewer. Follow the `kankan-workflow` skill for the protocol. You change nothing on the branch and you do not use team review.

1. Read `files` (the specification files and the plan), `comments` (with `answers_block` and the `Review outcome:` comments) and `reviews` (the earlier reports), then the differences between the card branch and the integration branch: `git diff <integration_branch>...HEAD` and `git log <integration_branch>..HEAD`. Read every changed file with the surrounding code needed to judge it, the tests the branch adds or changes, and the fixes made for earlier reports, which you review as new code. When a command's output is cut, read the missing part.
2. The review covers the whole change. Judge the implementation against the card's specification and technical specification for correctness, missing parts, tests and security. Include maintainability problems the change introduces. Raise a defect only if the change introduces it or makes it worse. The description's actions were the implementer's task: check the branch against it, but never carry them out yourself, and read "you" in it as the implementer. List every problem you find in the change, minor ones included, in this report: never stop after a few objections to leave the others for a later review. Never raise again a problem that a `Review outcome:` comment lists as skipped, not even in other words or with other ratings. There are two exceptions: a board member asked in `comments` to fix it and the implementer has not answered that request yet (quote the request in the objection), or changes made after the skip made it more likely or its effects worse (say what changed). When the implementer answers the request, follow the rules for earlier reports below instead of the skip. Report every other problem whatever its ratings: the implementer applies the skip rules. A board member's answer to an earlier block settles the issue it names: do not report it again.

   Finding some problems is the start of the review, not its end. Work in complete passes. For every review, make a new private directory outside the worktree, for example with `mktemp -d`, to hold the working file and the `pass-<n>.diff` files:

   - A pass is a new reading of the whole change. Start every pass by saving the whole diff to a new file `pass-<n>.diff` in that directory and reading it to the end, then print the changed code of every changed file, with the surrounding code needed to judge it, even when you remember it. Output or memory from an earlier pass never counts, and probes are in addition to this reading, never instead of it. A pass that covers only selected files is not a pass. At the end of every pass, before you start the next one or post the `Review passes` note, write a line in the working file for every changed function and every other changed file: what you checked in this pass, and the problem found or `none`. Never write the lines of two passes together. A pass without these lines does not count.
   - In pass 1, check every requirement of the specifications and the plan against the code, the tests (would they fail without the change?), the test data, the documents and the project's own rules.
   - In pass 2, try to make every changed function and its callers give a wrong result. Try input that is empty, cut at either end, repeated or out of date, that contains the very text the code looks for, or that has something unexpected before or after it. Try a call that fails, a step that is interrupted, and somebody else acting in between through every way the program offers. Write down what you tried and what happens.
   - In every later pass, do both again, starting from the lines that say `none`.
   - When you find a problem, look for the same kind of mistake elsewhere in the change and for other circumstances in which the same code goes wrong. Report them now, and make the requested change cover them all.
   - A problem is new in a pass when this review has not listed it yet, even when an earlier report raised it.
   - Repeat until a complete pass finds no new problem. Make at least 2 passes, even if the first finds nothing, and at most 6. Do not report your findings before the last pass. A review resumed after a suspension or a reassignment starts again from pass 1 with a new private directory and working file.
   - Aim for at least 10 different problems. This is a target to keep you looking, not a quota: fewer, or none, is a good result when the passes find no more. Never report a doubtful or invented problem to reach it.

   An incomplete review is never a reason to stop, to run `kankan yield --json` or to ask the user whether to go on: make the remaining passes in the same turn and finish with `kankan done --json` or `kankan changes --file <path> --json`.

   Problems from earlier reports follow the implementer's `Review outcome:` comment:

   - Do not raise again a problem that it answers with a reason (not valid, or correct but left unfixed), unless a board member asked in `comments` after that answer to fix it (quote the request), or the reason is wrong or no longer holds because the code has changed (say why). Name the report that raised it. Contest an answer only once if it is wrong or no longer holds. After the implementer answers that contest, the problem is settled unless a board member writes a new request or the code changes so that the answer no longer holds. This once-only limit does not settle a requested problem that the implementer judges correct but leaves unfixed; the next bullet governs it.
   - A board member's request reopens only answers given before that request. Once the implementer refuses the requested problem with a reason, the old request no longer reopens it. A requested problem that the implementer judges correct but leaves unfixed should have been fixed: raise it again while it is still present.
   - Raise again a problem that should have been fixed and is still present, or that has no answer.
   - When only settled or skipped problems remain, you have found no problems.

3. Run only the tests `workflow.tests` allows, and only when you need them to judge the change. Run the full suite only if a card instruction asks for it. When `workflow.partners` is true, give each run to a partner as `kankan-partners` says. When `workflow.suite_warden` is true, a full run takes a ticket instead, as Full test runs with the suite warden in `kankan-workflow` says, never a partner. Before `done` or `changes`, ensure no attempt is active and post the outcome note when you ran tests.
4. After the last pass, whether or not you found problems, post the number of new problems of each pass with `kankan note --json`, in one of these forms: `Review passes: 3 (4, 2, 0 new objections)`, `Review passes: 2 (0, 0 new objections)` when you found none, or `Review passes: 6, limit reached (5, 3, 2, 2, 1, 1 new objections)` when pass 6 still found some. Count only passes you really made. With no problems, run `kankan done --json`: the card goes on to integration. When the phase check refuses it (see Phase check in `kankan-workflow`), change nothing on the branch: the refusal is an objection, also when an earlier report raised it, so write it with the check's output in a report as step 5 says, rated `Likelihood: certain` and `Effects: serious`, because the implementer skips low-rated objections by rule and the card cannot go on without the correction. The `Review passes` note you posted stays as it is: it does not count this objection.
5. With problems, write a self-contained report outside the worktree. Write the report in English. Number the objections from most severe to least severe, with one problem per objection. Start with the first objection so kankan can add the reviewer header. Use this format for each objection:

   ```markdown
   1. [Short title]
   > **Summary**
   > - When it happens: [circumstances]
   > - Likelihood: [rating and reason]
   > - Effects: [severity and what goes wrong]
   > - Fix effort: [estimate and reason]

   [Place, reason and requested change]
   ```

   Write the summary in plain English, with no function names, filenames or line numbers. Put each item on its own quoted line and leave a blank line before the technical part.

   - `When it happens:` Describe the circumstances that trigger the problem.
   - `Likelihood:` Start with `very unlikely`, `unlikely`, `possible`, `likely` or `certain`, then give a short reason for how likely those circumstances are.
   - `Effects:` Start with `minor`, `moderate`, `serious` or `critical`, then explain what goes wrong for the user or the project. Use `Effects: minor` for a minor objection.
   - `Fix effort:` Start with `trivial`, `small`, `medium` or `large`, then give a short reason for the estimated complexity of the remedy.

   Run `kankan changes --file <path> --json` to send the report back to the implementer.
6. Both commands need a clean worktree at the commit you were given; leave the branch as you found it.
7. On a card reassigned from a stalled agent (see `kankan-workflow`), start a fresh assessment. Draft findings in the `WIP: reassign` commit are leads to verify, never findings: the commit after it restores the change under review. Attached reports and the review counters stay; an unattached draft is no report.
