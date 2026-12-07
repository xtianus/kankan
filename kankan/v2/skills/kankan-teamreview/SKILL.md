---
name: kankan-teamreview
description: Covers team review (the second opinions of the other harnesses on a specification, a plan or an implementation). Use when the prompt or the skill of your phase asks for a team review, in analysis and implementation.
---

# kankan team review

You ask the other harnesses to review what you just produced, within your own session. One round per document, never by a reviewer.

1. Write one focused prompt file outside the worktree: the card's specification or the handoff summary, what to review (the file paths, or the diff command `git diff <integration_branch>`), related files worth reading, the test policy, what to look for, and the answer you want: numbered findings with severity, place and suggested change. Never paste large files into it.
2. Run `kankan teamreview --file <prompt> --json`. When `skipped` is not `null`, post the reason with `kankan note` and stop. Otherwise it gives `cwd` (a snapshot of your work for the teammates), `timeout_seconds`, `teammates` (each with `type`, `argv` and `display`) and `notes`.
3. Run every teammate's `argv` in parallel from `cwd`, each with `timeout <timeout_seconds>` and its output in a file of its own outside both worktrees. Ignore whatever a teammate changed in the snapshot. A teammate that fails or times out has given no answer.
4. Judge each finding against the code and the specification first, then by cost and benefit: apply what is right and worth it, reject what is wrong with the reason, and log without a fix what is right but not worth its cost. Judge security findings with extra care, since their severity may be overstated or understated; when you cannot settle whether a risk is acceptable, `kankan ask` the user and follow the answer.
5. Post one `kankan note` that starts with `Team review outcome:` and one line per teammate asked, `<type>: <total> objections, <invalid> not valid` or `<type>: no answer`. Then list the findings applied, rejected (with the reason) and logged without a fix.
