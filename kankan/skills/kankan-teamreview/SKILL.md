---
name: kankan-teamreview
description: Covers team review (the second opinions of the teammates selected on the board on a specification, a plan or an implementation). Use when the prompt or the skill of your phase asks for a team review, in analysis and implementation.
---

# kankan team review

You ask the teammates selected on the board to review what you just produced, within your own session. A teammate can run on your own harness and model: ask it like the others. A reviewer never asks for a team review.

In analysis there is one round per document: follow the steps below. In implementation they are the common steps of the loop or of the single round that [Team review in implementation](#team-review-in-implementation) describes, which prevails where the two differ.

## Common steps and analysis

1. Write one focused prompt file outside the worktree: the card's specification or the handoff summary, what to review (the file paths, or the diff command `git diff <integration_branch>`), related files worth reading, the test policy, what to look for, and the answer you want: numbered findings with severity, place and suggested change. The teammates' test policy is `none` when `workflow.skip_focused_tests` is true. Otherwise it is `focused` when `workflow.suite_warden` is true and `workflow.tests` is `full` (teammates then never run the full suite), and `workflow.tests` in the other cases. Never paste large files into it.
2. Run `kankan teamreview --file <prompt> --json`. If `skipped` contains a reason, post it and any `notes` with `kankan note --json` and end the round. Otherwise read `cwd`, `timeout_seconds`, `teammates` and `notes` from `data`.
3. From the snapshot at `cwd`, run all teammates in parallel. For each, use its `argv` with `timeout <timeout_seconds>` and write its output to a separate file outside both worktrees. If you invoke the command through a shell, use `display`, the shell-quoted form of `argv`. Disregard edits a teammate makes in the snapshot. Treat failures and timeouts as `no answer`.
4. Judge each finding against the code and specification, then weigh the cost and benefit of fixing it. Apply sound findings worth fixing, give a reason for each finding judged unsound, and log sound findings you leave open. Give security findings extra scrutiny and use `kankan ask --json` if you cannot settle whether a risk is acceptable.
5. Post one `kankan note --json` that starts with `Team review outcome:` and one line per teammate asked, `<type>: <total> objections, <invalid> not valid` or `<type>: no answer`. Count each numbered finding once, including a sound finding that you leave open or that a board member's answer has settled. Then list the findings applied, rejected (with the reason) and logged without a fix, and include any `notes` about unavailable teammates.

## Team review in implementation

`workflow.teamreview_rounds` of the task says how much to do: `3` is the loop, `1` is the single round of a card that came back from `Review` or from a test failure, and `null` means `workflow.teamreview` is false, so there is no team review. The request asks for the effects of each finding (`minor`, `moderate`, `serious` or `critical`) besides its place and suggested change, reviews the whole change (`git diff <integration_branch>`) and never mentions earlier reviews, rounds or findings. In the result of `kankan teamreview --json`, `round` and `max_rounds` number the round, each entry of `teammates` has a `role` (`new`, `check` or `fixes`) and a `conversation` number, and `not_continued` lists the checks that cannot be made, each with `conversation`, `type` and `reason`. Run the `argv` of all the teammates in parallel, each once (a second run is refused), and judge their findings as in the steps above. The exit status says whether a teammate answered: `0` means that the output is its answer, and any other status means `no answer`, whatever was printed. No partner attempt may be active when a round starts; the fixes between rounds may be delegated to partners and need no commit, since the snapshot includes uncommitted work. Run the tests once, after the last round.

A **finding** is one numbered point of a teammate's answer. A finding is **new and valid** when you judge it right for the first time in that round. That includes a fix that turns out to be incomplete, a problem caused by a fix, a refusal that the teammate contests successfully, and a right finding that you leave unfixed because of its cost. A finding already settled in an earlier round, or contested without convincing you, is not new. It is **above minor** when its effects are `moderate`, `serious` or `critical`. Your rating of the effects decides, also when the teammate gave none; give the reason in the comment when yours differs from the teammate's.

### The loop (`teamreview_rounds` is 3)

1. Round 1: `kankan teamreview --file <prompt> --json`. Every teammate takes a new look at the whole change.
2. Judge the findings and fix the ones that are right and worth fixing.
3. While the last round brought a new valid finding above minor and fewer than 3 rounds are done, write one check request, in a file outside the worktree, for each conversation that raised findings in that round: for each finding, its number, what you did and where, or why you refused it or left it unfixed. Ask the teammate to number each fix it finds wrong or incomplete, each refusal it contests and each other problem, with its effects; a fix or a refusal it accepts is no finding. Then run `kankan teamreview --round <n> --check <conversation>=<file> … --json`, with one `--check` per such conversation and without `--file`: kankan itself asks one teammate to take a new look. A conversation that raised no finding, or gave no answer, gets no `--check`; when none needs one, run `kankan teamreview --round <n> --json`. A round that was interrupted, or whose `kankan teamreview` ended with an error, can be run again with the same `--round`. Once a new call is made, the commands of earlier calls no longer run, and those still running are ended.
4. The loop ends after the first round that brings no new valid finding above minor, and in any case after round 3. Still judge and fix the findings of the last round: no teammate checks those fixes.

### The single round (`teamreview_rounds` is 1)

When there are uncommitted changes, or commits made after the card came back (later than the reviewer's newest `Review passes:` comment, or than kankan's comment about the newest test failure, whichever sent the card back), run one round: `kankan teamreview --file <prompt> --fixes <fixes prompt> --json`. The `--fixes` request holds the text of the report or of the test failure (never its path, which is outside the teammate's folder) and your answer to each objection, and asks for a check of the fixes with numbered findings and their effects, as in the loop. When no report or test failure is waiting for an answer, for example on a merge request of a card that came back earlier, it holds instead what you changed and why, such as how you resolved the conflicts. One teammate answers it and one takes a new look (the same one in two conversations when only one is available). Judge and fix the findings, and run no further round. When nothing changed on the branch, for example because you refused every objection, run no team review and post `Team review outcome: no round, nothing changed on the branch`.

### When something goes wrong

Nothing waits for a teammate beyond the time limit, and none of these cases stops the card:

- A teammate that fails or does not answer in time gets `no answer`. It made no findings, so it has nothing to check in the next round.
- A conversation listed in `not_continued` gets no check: its line says `not continued` with the reason. The other conversations and the new look go on.
- When the new look of a round gives no answer (in round 1, when no teammate answers), do not repeat it. When the round brings no new valid finding above minor either, the loop ends with `stopped: the new look gave no answer`, never saying that nothing was found.
- When a further round returns `skipped` (nobody is available, or `skip teamreview in implementation` was ticked during the loop), the loop ends there with `stopped: <reason>`. When round 1 or the single round returns `skipped`, post one comment that begins `Team review outcome: 0 rounds, stopped: <reason>`, followed by the `notes`.
- On `HOLD`, a suspension or a move of the card, stop the round and, when you can still comment, post the comment of the rounds done before `kankan yield --json`.
- After a question to the user, go on with the same loop. When the work on the card starts again as a new task (after `HOLD`, a restart or a reassignment), team review starts again as `teamreview_rounds` says.

### The comment

Post one `kankan note --json` for the whole loop, after the last round; it replaces the comment of step 5. It begins with `Team review outcome:`, the number of rounds done and why the loop ended, then gives the counts of each round, one line per conversation, with the role `(check)` or `(new look)` in rounds 2 and 3 and in the single round (a `fixes` teammate is the check):

    Team review outcome: 2 rounds, no new valid objection above minor in round 2

    Round 1
    codex-gpt62sol-medium: 5 objections, 1 not valid, 2 above minor
    claude-opus55-high: no answer

    Round 2
    codex-gpt62sol-medium (check): 1 objections, 1 not valid, 0 above minor
    claude-opus55-high (new look): 2 objections, 0 not valid, 0 above minor

- `objections` counts the findings of that answer, `not valid` those you judged wrong or unsound (a contested refusal that did not convince you included) and `above minor` the new valid ones above minor. The same problem raised in two conversations counts in both lines.
- The other first lines are `3 rounds, limit reached` (round 3 still brought a new valid finding above minor), `1 round, card back from review`, `1 round, card back from a test failure` and `<n> rounds, stopped: <reason>` (`n` is 0, as `0 rounds, stopped: <reason>`, when no round was done).
- When the last round led to fixes, say that no teammate checked them.
- Then list, for the whole loop and with the round of each, the findings applied, rejected (with the reason) and logged without a fix, and the `notes` about teammates that could not be asked.
