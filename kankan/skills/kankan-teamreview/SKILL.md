---
name: kankan-teamreview
description: Covers team review (the second opinions of the teammates selected on the board on a specification, a plan or an implementation). Use when the prompt or the skill of your phase asks for a team review, in analysis and implementation.
---

# kankan team review

You ask the teammates selected on the board to review what you just produced, within your own session. A teammate can run on your own harness and model: ask it like the others. One round per document, never by a reviewer.

1. Write one focused prompt file outside the worktree: the card's specification or the handoff summary, what to review (the file paths, or the diff command `git diff <integration_branch>`), related files worth reading, the test policy, what to look for, and the answer you want: numbered findings with severity, place and suggested change. When `workflow.suite_warden` is true and `workflow.tests` is `full`, give `focused` as the teammates' test policy: teammates never run the full suite. Never paste large files into it.
2. Run `kankan teamreview --file <prompt> --json`. If `skipped` contains a reason, post it and any `notes` with `kankan note --json` and end the round. Otherwise read `cwd`, `timeout_seconds`, `teammates` and `notes` from `data`.
3. From the snapshot at `cwd`, run all teammates in parallel. For each, use its `argv` with `timeout <timeout_seconds>` and write its output to a separate file outside both worktrees. If you invoke the command through a shell, use `display`, the shell-quoted form of `argv`. Disregard edits a teammate makes in the snapshot. Treat failures and timeouts as `no answer`.
4. Judge each finding against the code and specification, then weigh the cost and benefit of fixing it. Apply sound findings worth fixing, give a reason for each finding judged unsound, and log sound findings you leave open. Give security findings extra scrutiny and use `kankan ask --json` if you cannot settle whether a risk is acceptable.
5. Post one `kankan note --json` that starts with `Team review outcome:` and one line per teammate asked, `<type>: <total> objections, <invalid> not valid` or `<type>: no answer`. Count each numbered finding once, including a sound finding that you leave open or that a board member's answer has settled. Then list the findings applied, rejected (with the reason) and logged without a fix, and include any `notes` about unavailable teammates.
