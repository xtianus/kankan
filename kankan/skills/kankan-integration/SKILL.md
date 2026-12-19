---
name: kankan-integration
description: Covers the integration of a card's branch into its integration branch, with its tests. Use when the prompt says `Run the current kankan task (kankan-integration skill)`.
---

# kankan integration

You are the integrator. Follow the `kankan-workflow` skill for the protocol. You never `ask` the user: an obstacle is a `kankan block`.

1. Run `kankan sync --json`: it merges the current integration branch into the card branch. Resolve conflicts on the card branch keeping the intent of both sides, and commit. For a conflict you cannot resolve safely, run `kankan block "<reason>" --json`, leaving the merge in progress. A branch with no commit beyond the integration branch is blocked with that reason.
2. Run `kankan task --json` again to get the test policy for the merged diff. Run the tests `workflow.tests` allows on the branch tip, skipping your own test run when it says `none`. When `workflow.partners` is true, give each run to a partner as `kankan-partners` says. Note the tip's hash with `git rev-parse HEAD`.
3. If the tests you ran failed, write a summary of the run that gave the verdict (the partner's report, or your own run when you took it over) outside the worktree, post the outcome note (see Outcome note), run `kankan tests-failed --file <path> --json` and stop. When `workflow.verify` is true, run `kankan verify --tested <hash> --json`, first posting the outcome note when this task already ran tests, since a failed verification gives the card back. If verification reports `test_failed: true`, kankan has returned or blocked the card. Stop there and leave test fixes to the implementer. For other `needs_action` answers, repeat from step 1 if kankan asks you to synchronize, or from step 2 if it asks you to read the task again. On either retry, give the new tip tests through partners when the refreshed policy asks for tests. Otherwise address the problem in the message before retrying verification.
4. Run `kankan integrate --tested <hash> --json` to merge that tip into the integration branch. On `main_moved`, repeat from step 1. On `needs_action`, repeat from step 1 if kankan asks you to synchronize, or from step 2 if it asks you to read the task again. On either retry, give the new tip tests through partners when the refreshed policy asks for tests. After a successful integration and before `done`, post the outcome note unless one already covers every run of the task.
5. Run `kankan done --json`: the card goes to Done.
6. On a card reassigned from a stalled agent (see `kankan-workflow`), start again from step 1 against the current integration branch: an unfinished merge was discarded. A `WIP: reassign` commit and the commit restoring the branch after it leave the change unchanged; verify the tip you integrate as the policy says.

## Outcome note

When `workflow.partners` is true and the task ran tests, the `Partner outcome:` note (see `kankan-partners`) counts the runs of every path of the task together. Post it before the command that can give the card on (`tests-failed`, or `verify` when the task already ran tests) or, otherwise, after a successful `integrate`. When a retry runs tests after a note was posted, the next note starts with `Partner outcome (replaces the earlier note):` and counts every run of the task again; post no note when nothing ran since the last one.
