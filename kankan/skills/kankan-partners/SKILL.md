---
name: kankan-partners
description: Covers implementer delegation and partner test runs in implementation, review and integration. Use when the phase skill asks for it.
---

# kankan partners

You stay the lead (the card's implementer, reviewer or integrator): you split the work, brief the partners, judge what they return, commit, and answer for the card. Reviewers and integrators give partners only test runs (see Test runs and In review and integration): steps 1, 2 and 4 on delegating other work are for implementers, while steps 3 (waiting), 5 (`HOLD`, suspension, move) and 6 (the note) apply to every lead. Partners are cheaper agents that work in your worktree on the subtasks you give them. They never commit and run no `kankan` command.

1. When `workflow.partners` is true and the task edits the branch, run `kankan partner list --json`. Delegation begins:
   - for the first implementation, after the plan check and any approval of the revised plan;
   - after a review report, once you have judged its points;
   - after a test failure, once you have found its cause;
   - for a merge request, right after `git merge` when conflicts or edits remain, before you resolve or make them;
   - a plain merge skips work delegation but gives its test runs to partners.

   When `skipped` is set, work alone and post no partner note. When `available` is empty, work alone and record the `left_out` reasons for the outcome note.
2. Split the work as it unfolds and delegate most of it: subtasks with a clear goal and their own files, such as a module, a group of tests or documentation. Keep for yourself the decisions, the parts that touch everything, and the judgment of what comes back. For each subtask, write a brief in a file outside the worktree (for example one made with `mktemp`), then run `kankan partner start --type <type> --brief <file> --json`. The brief gives:
   - the goal;
   - the files the partner may change;
   - the decisions and the user's answers that matter;
   - the card instructions that apply;
   - the tests to run;
   - the report you want.

   Prefer the types whose `fork` is true for work that needs your conversation's context. At most `max_parallel` attempts run at once. Give attempts files that do not overlap.
3. While attempts run, call `kankan partner wait --json` (or `--id <n>` for one attempt) repeatedly, with your harness's longest command time limit (at least 600 seconds). Never wait with a long `sleep`: `wait` returns in time to keep your prompt cache warm. Meanwhile, touch none of the files given to running attempts. When `wait` returns an `attention`, follow step 5. `list` and `wait` report `can_continue` and `continue_reason` for every attempt; use them to choose the latest continuable attempt of a chain.
4. Read each ended attempt's report and check its changes with `git diff`. An attempt fails when its status is `failed`, `timeout`, `stopped` or `lost`, when the partner reports that it could not do the subtask, or when its result is wrong, inaccurate or incomplete, even after a successful exit. When the result is wrong, inaccurate or incomplete and the attempt can be continued, keep or discard its changes, then run `kankan partner continue --id <n> --brief <file> --json` instead of starting a new attempt. Write a brief that says only what to correct, add or check again, without repeating the original context; if you discarded or edited any partner changes since that attempt, say so. Continuing promptly helps reuse the partner's prompt cache. To steer the same session further after a continuation finishes, continue the latest attempt of that chain, never an earlier one.

   A correction continuation is the one retry. If it cannot start because the session was not kept or the partner type is unavailable, or if it ends with `resume_refused`, start one fresh attempt with the full brief when the subtask is unchanged; that fresh attempt is the one retry. Start a fresh attempt directly when the subtask is different, and never otherwise. A continuation request refused before launch, or one that ends with `resume_refused`, did no work and does not consume the one-retry budget. If the one retry, continuation or fresh, fails too, take the subtask over yourself. A type that failed with `usage_limit`, `logged_out` or `launch_failed` is no longer available in this task.
5. On `HOLD`, a suspension or a move of the card, run `kankan partner stop --all --json` before you commit and `yield`. Note what was left half done. Partners end only through `kankan partner stop`, never through signals.
6. After the last test run and before the command giving the card on, make sure no attempt is active, then post one `kankan note --json` that starts with `Partner outcome:`, followed by:
   - one line per partner type used: `<type>: <a> attempts, <f> failed`;
   - the line `taken over: <k> subtasks`, then each subtask taken over, with its reason;
   - when the task had tests, `test runs: <p> by partners, <s> taken over`;
   - the partners left out, with their reasons.

   Every continuation counts as an attempt. A wrong, inaccurate or incomplete result counts as failed even after exit 0, and a `resume_refused` continuation counts in `<f> failed`, even though it does not consume the one-retry budget. When no type was available for any subtask or test run of the task, post `Partner outcome: no partner available` followed by the `left_out` reasons and, when the task ran tests, the `test runs:` line. When partners were available but you delegated nothing and ran no tests, post `Partner outcome: no subtask delegated` with the reason. Post no note when the phase's skip item is ticked (`skipped` is set), in a review or integration task that ran no tests, and in a plain merge without tests.

A card reassigned to you from a stalled agent may have a saved WIP that holds partners' changes. Judge them like any other work in progress. Your outcome note counts only your own attempts.

## Test runs

When `workflow.partners` is true, use `kankan partner list --json` at each dispatch and give every test run to an available partner. Brief it on the tests, tested state, no tracked file changes and only ignored files left behind, and the report: command, commit hash and dirty state, verdict, counts when shown, and each failing test with error and likely cause. While it runs, neither you nor another attempt changes files the tests depend on. Run the final tests on the committed tip with no other attempt active. Before each test attempt, write a snapshot to a file outside the worktree with one command list joined by `&&`, so that it fails when any of its commands fails: copy the worktree's index to a temporary file (`t=$(mktemp) && cp "$(git rev-parse --git-path index)" "$t"`), then record `git rev-parse HEAD`, `git --no-optional-locks status --porcelain --untracked-files=all`, `git diff --cached --binary`, and the entries of every worktree path the repository does not ignore, taken literally with its contents, mode and symlink target (`GIT_INDEX_FILE="$t" git add -A` then `GIT_INDEX_FILE="$t" git ls-files --stage -z`; it stores objects in the repository and leaves its own index alone), and delete the temporary index. Leave out the files given to other running attempts by ending each `git status`, `git diff`, `git add` and `git ls-files` with `-- . ':(top,literal,exclude)<path>'`, one exclusion per file. After the attempt ends, write the snapshot again the same way, compare the two files, and check that the report's commit is the one recorded: another commit, a changed file, staged or not, or a file left that the repository does not ignore makes the attempt fail, even when its tests passed, and so does a snapshot that failed. When the snapshot before the attempt fails, fix the cause and write it again before you start the attempt.

A report of failing tests is a result, not a failed attempt. An attempt with status `failed`, `timeout`, `stopped` or `lost`, a partner unable to run tests, an unclear report, or a worktree changed by the attempt fails: restore the tested state if it left files behind and follow step 4's one-retry and continuation rules, checking availability again before retrying: when the attempt cannot be continued (no kept session, or its type no longer available), the one retry is a fresh attempt with the full corrected brief on a type still available. If no type is available at dispatch or retry, or both attempts fail, run the tests yourself. Never run the tests again yourself to confirm a report you can judge. A failing test whose isolated rerun passed still makes the run fail. If you judge from the report that a failure comes from load, you may give the same run to a partner once more as a new run, whose verdict replaces the older one. An attempt stopped for `HOLD`, suspension or a move is an interruption: do not retry, take over or count it; the next task runs the tests its state needs.

Count each usable partner report, including failing test results, in `<p>`; count each run you take over in `<s>` and list it among the subtasks taken over with its reason. Count failed attempts in the per-type lines. Count all runs of this task together, including runs after synchronization. Choose the note as step 6 says: the short `Partner outcome: no partner available` only when no type was available for any subtask or test run of the task, the full note whenever a partner was available for one of them.

For a plain merge with tests, post a short note containing only partner types used, the `test runs:` line, runs taken over with reasons, and partners left out. When no partner was usable, post `Partner outcome: no partner available` with reasons and the `test runs:` line. Post no note when the phase's skip item is ticked or there were no tests.

## In review and integration

Partners only run tests in these phases. The reviewer leaves the worktree clean at the reviewed commit. The integrator gives tests to partners only when the refreshed `workflow.tests` asks for tests.
