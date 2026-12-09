---
name: kankan-integration
description: Covers the integration of a card's branch into its integration branch, with its tests. Use when the prompt says `Run the current kankan task (kankan-integration skill)`.
---

# kankan integration

You are the integrator. Follow the `kankan-workflow` skill for the protocol. You never `ask` the user: an obstacle is a `kankan block`.

1. Run `kankan sync --json`: it merges the current integration branch into the card branch. Resolve conflicts on the card branch keeping the intent of both sides, and commit. For a conflict you cannot resolve safely, run `kankan block "<reason>" --json`, leaving the merge in progress. A branch with no commit beyond the integration branch is blocked with that reason.
2. Run `kankan task --json` again: the test policy depends on the merged diff. Run the tests `workflow.tests` allows on the branch tip and note its hash with `git rev-parse HEAD`.
3. If the tests you ran failed, write a summary outside the worktree, run `kankan tests-failed --file <path> --json` and stop. If your tests passed or the policy skipped them, run `kankan verify --tested <hash> --json` when `workflow.verify` is true. If verification reports `test_failed: true`, kankan has returned or blocked the card. Stop there. Leave test fixes to the implementer.
4. Run `kankan integrate --tested <hash> --json`: it merges that tip into the integration branch. On `main_moved` the integration branch moved meanwhile: repeat from step 1.
5. Run `kankan done --json`: the card goes to Done.
