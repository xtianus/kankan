---
name: kankan-partners
description: Covers strong-weak collaboration (an implementer delegating subtasks to cheaper partner agents with the partner command). Use when the kankan-implementation skill asks for it.
---

# kankan partners

You stay the implementer: you split the work, brief the partners, judge what they return, commit, and answer for the card. Partners are cheaper agents that work in your worktree on the subtasks you give them. They never commit and run no `kankan` command.

1. When `workflow.partners` is true and the task edits the branch, run `kankan partner list --json`. Delegation begins:
   - for the first implementation, after the plan check and any approval of the revised plan;
   - after a review report, once you have judged its points;
   - after a test failure, once you have found its cause;
   - for a merge request, right after `git merge` when conflicts or edits remain, before you resolve or commit them;
   - never in a plain merge.

   When `skipped` is set, work alone and post no partner note. When `available` is empty, work alone and, before `kankan done`, post `Partner outcome: no partner available` followed by the `left_out` reasons.
2. Split the work as it unfolds and delegate most of it: subtasks with a clear goal and their own files, such as a module, a group of tests or documentation. Keep for yourself the decisions, the parts that touch everything, and the judgment of what comes back. For each subtask, write a brief in a file outside the worktree (for example one made with `mktemp`), then run `kankan partner start --type <type> --brief <file> --json`. The brief gives:
   - the goal;
   - the files the partner may change;
   - the decisions and the user's answers that matter;
   - the card instructions that apply;
   - the tests to run;
   - the report you want.

   Prefer the types whose `fork` is true for work that needs your conversation's context. At most `max_parallel` attempts run at once. Give attempts files that do not overlap.
3. While attempts run, call `kankan partner wait --json` (or `--id <n>` for one attempt) repeatedly, with your harness's longest command time limit (at least 600 seconds). Never wait with a long `sleep`: `wait` returns in time to keep your prompt cache warm. Meanwhile, touch none of the files given to running attempts. When `wait` returns an `attention`, follow step 5.
4. Read each ended attempt's report and check its changes with `git diff`. An attempt fails when its status is `failed`, `timeout`, `stopped` or `lost`, when the partner reports that it could not do the subtask, or when its result is wrong, even after a successful exit. On a failed attempt, keep or discard its changes, retry once with a corrected brief, then take the subtask over yourself. A type that failed with `usage_limit`, `logged_out` or `launch_failed` is no longer available in this task.
5. On `HOLD`, a suspension or a move of the card, run `kankan partner stop --all --json` before you commit and `yield`. Note what was left half done. Partners end only through `kankan partner stop`, never through signals.
6. Before team review and `kankan done`, make sure no attempt is active, then post one `kankan note --json` that starts with `Partner outcome:`, followed by:
   - one line per partner type used: `<type>: <a> attempts, <f> failed`;
   - the line `taken over: <k> subtasks`, then each subtask taken over, with its reason;
   - the partners left out, with their reasons.

   When partners were available but you delegated nothing, post `Partner outcome: no subtask delegated` with the reason.

A card reassigned to you from a stalled agent may have a saved WIP that holds partners' changes. Judge them like any other work in progress. Your outcome note counts only your own attempts.
