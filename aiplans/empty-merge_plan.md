# Skip all tests when a merge changes no file — implementation plan

Card: [skip integration test on merge](https://trello.com/c/AYvkg3Ag). Requirement: when a merge results in no file changes, all tests are skipped in all phases.

## Reading of the requirement

The merge is the card's merge into its integration branch. A card whose branch has at least one commit beyond its integration branch, but whose diff against that branch (`git diff --name-only <integration_branch>...<branch>`, the diff the policy already uses) is empty, gets a new test policy, `no_changes`. Its typical case is a merge-request card whose implementer committed `Nothing new to merge from <source> (<commit>)` with `--allow-empty` ([workflow T§14](../aispecs/workflow_spec_technical.md#14-merge-requests) step 5): today the empty diff falls through to the card's options, so the policy is `full` and the integrator or `kankan verify` runs the whole suite on a tree identical to the integration branch.

With `no_changes`, `workflow.tests` is `none` in implementation, review and integration, `workflow.verify` is false, and the merge records `Kankan-Tested: no-changes`. It precedes the documentation-only rule and both test skips, like `docs_only` precedes the skips. The other reading (a `kankan sync` that brings no file changes into the card branch) is not covered: it would not skip tests "in all phases".

Rules that keep the skip safe:

- **At least one commit.** A branch with no commit beyond its integration branch (the start of every implementation, and the blocked case of [workflow T§10.7](../aispecs/workflow_spec_technical.md#107-no-commit)) keeps today's policy, so a first `kankan task` never says `none` because nothing was written yet.
- **Unknown is not empty.** `integrate.diff_paths` returns `[]` today for no branch, for a Git failure and for an empty diff. Only a successful count of commits ahead (at least one) and a successful, empty diff may give `no_changes`; every other case falls back to the card's options as today, so a Git error never waives the tests. The diff passes `--ignore-submodules=none`, so a changed gitlink is a changed path whatever the repository's configuration.
- **Exact at the merge.** Before `kankan sync` the three-dot diff can only miss a no-change merge (the card's change made independently on the integration branch), never report one wrongly: a branch tree equal to the merge base merges to the integration branch's tree. With several merge bases the diff from one of them can be empty while the merge changes files, so `diff_paths` gives `None` when `git merge-base --all` finds more than one. An empty diff counts only when the two trees are equal: an empty subtree changes the tree without a listed path, and gives `None` (review 2). This conservative detection before `sync` is the accepted scope: such a card runs its tests in implementation and review, and is recognized in integration. After `sync`, the integration tip is an ancestor of the branch tip (otherwise `integrate` answers `main_moved`), so the diff is exactly what the merge changes. `verify` and `integrate` recompute the policy and compare it with `policy_seen`, so a policy that changed with `sync` is caught by the existing staleness check (the integration skill already reads the task again after `sync`). As a last guard, `integrate` merges with `no-changes` only when `<tested>^{tree}` equals the tree of the integration tip `T` it resolved under the lock; otherwise it answers `needs_action` asking to read the task again.

The card's workflow skips the functional and technical specifications, while [AGENTS.md](../AGENTS.md) asks to update the specification first: the card's checklist prevails, and step 1 revises the implemented specification sections the change makes false.

Checked against `kankan-agents` at 892a58f (overlap waits and usage-limit detection): they change other paragraphs of the same specification, manual, knowledge and message files, and none of the code this plan changes.

## Steps

1. **Specification.** Revise, in the implemented specification, the statements the new policy changes:
   - [workflow F§9.1](../aispecs/workflow_spec_functional.md#91-steps-and-guarantees): a paragraph "Merges that change no file" beside "Documentation-only changes" (no tests in any phase, no verification, `Kankan-Tested: no-changes`; detected for certain once the card branch is synchronized); a cross-reference from the nothing-to-merge commit of [workflow F§9.6](../aispecs/workflow_spec_functional.md#96-merge-requests); an acceptance test in [workflow F§15](../aispecs/workflow_spec_functional.md#15-acceptance-tests) next to test 10.
   - [workflow T§10.2](../aispecs/workflow_spec_technical.md#102-verification-policy): the rule `no_changes` first (commits beyond the integration branch and an empty diff with `--ignore-submodules=none`; an unknown count or diff falls back to the options), the sentence "an empty diff is not documentation-only" kept for branches without commits, and a table row `no_changes | none | not required | no-changes`. [T§10.4](../aispecs/workflow_spec_technical.md#104-integrate): step 3 judges a candidate merge by the policy of the diff between its first parent and `<hash>` (step 2 below), and step 4 adds the tree check for `no_changes`. [T§14](../aispecs/workflow_spec_technical.md#14-merge-requests) step 5: the empty commit gives `no_changes`.
   - [test-runs F§2](../aispecs/test-runs_spec_functional.md#2-tests-in-each-phase): a "merge that changes no file" row (none in every phase, verification not required), and the trailer sentence names `no-changes` among the values; [test-runs F§3](../aispecs/test-runs_spec_functional.md#3-scope) no longer says the implementer's tests are unchanged without the exception; [test-runs T§1](../aispecs/test-runs_spec_technical.md#1-the-policy-and-the-phases-tests): `policy` and `card_policy` gain `no_changes` (no longer "unchanged") and `phase_tests` returns `none` for it.
   - [skills T§6](../aispecs/workflowskills_spec_technical.md#6-the-task): `workflow.tests` is `none` for `docs_only` and `no_changes`; the new task field `no_changes` beside `docs_only`. [skills T§4.1](../aispecs/workflowskills_spec_technical.md#41-kankan-workflow) and [skills F§3.1](../aispecs/workflowskills_spec_functional.md#31-kankan-workflow) item 7 name both rules. [skills T§4.3](../aispecs/workflowskills_spec_technical.md#43-kankan-implementation) gains the task read after committing (step 4 below).
   No tests (documents only).
2. **Policy.** In `kankan/integrate.py`:
   - Add `"no_changes"` to `Policy` and `"no_changes": "no-changes"` to `TESTED_VALUES`.
   - `diff_paths` returns `Optional[list[str]]`. It counts the commits ahead itself, unchecked and with fully qualified refs (`git rev-list --count refs/heads/<integration>..refs/heads/<branch>`), instead of the raising `worktrees.commits_ahead`; `None` without a branch, when either Git command fails, or when no commit is ahead; otherwise the paths of `git diff --name-only -z --ignore-submodules=none`, possibly empty. Factor the diff of two revisions into a helper shared with the repair below. `agentcmds._instructions` keeps its own no-commit check.
   - `policy(diff_paths: Optional[Sequence[str]], ...)`: an empty list gives `no_changes` before every other rule; `None` and a non-empty list behave as today.
   - `phase_tests` returns `none` for `no_changes`; `verify_required` is already false for it.
   - `merges_on` also returns each merge's first parent (`first`), which the repair below needs.
   - Repair in `_integrate_locked`: after a crash that followed the merge, the card branch is an ancestor of the integration branch, so the recomputed policy no longer gives the trailer the merge carries (today this already affects `docs_only`). For each candidate merge with this card and `<hash>` as second parent, compute the expected trailer from the policy of the diff between the merge's first parent and `<hash>` (with the card's live options), and adopt the merge when its trailer equals it. Keep the second-parent condition.
   - New-merge path: when the policy is `no_changes`, require `<hash>^{tree}` to equal `T^{tree}` before `commit-tree`; otherwise `needs_action` with a new message `INTEGRATE_NO_CHANGES_STALE` in `kankan/messages.py` asking to read the task again.
   - Check the other consumers of `Policy`, `TESTED_VALUES` and `Kankan-Tested` with `rg`: `merges_on`, and `verify_run` in `tests/live/e2e_support.py` (it calls `policy(paths, …)` with the merge's real diff, so an empty merge now expects `no-changes`; update its comment that a docs-only change is the only permitted skip).
   Tests in `tests/test_policy.py`: replace the "empty diff is not documentation-only" rows with `[]` → `no_changes` whatever the options, add `None` rows (the options decide, with and without each skip), give the parameter IDs a form that accepts `None`, and update the standalone empty-list assertion. In `tests/test_integrate.py`: extend the `phase_tests` table with `no_changes` (`none` in every phase, with and without `verify`) and `verify_required("no_changes", "cmd")` false; a unit test of `diff_paths` on a branch with only an empty commit (`[]`), a branch at the integration tip (`None`), a missing branch argument (`None`), a branch ref that does not exist (`None`, no exception) and a gitlink change with `diff.ignoreSubmodules=all` configured (the path is listed).
3. **Task JSON.** In `kankan/agentcmds.py` `task_data`, add `"no_changes": found_policy == "no_changes"` beside `docs_only`. Tests in `tests/test_task_json.py`: a merge-request card whose branch has only an empty commit reads `tests: none`, `verify: false`, `no_changes: true` and `policy_seen == "no_changes"` in implementation, review and integration, with `test_command` set and no test option ticked; a card in implementation with no commit yet keeps `full`; the existing implementation-phase `full` assertions keep passing.
4. **Skills and messages.**
   - `kankan/skills/kankan-workflow/SKILL.md`: the task field table names `no_changes` ("the branch has commits but changes no file: no tests in any phase"), and the Tests section adds that a merge changing no file has `workflow.tests` set to `none`, like documentation-only changes, and that `workflow.tests` follows the committed diff.
   - `kankan/skills/kankan-implementation/SKILL.md`: task cards step 4 and the merge-request section say to commit and run `kankan task --json` again before team review and testing, and to give teammates the refreshed `workflow.tests`, since the test policy follows the committed diff (the start-of-task read predates the commits; on a merge request it predates the merge or the empty commit). The reviewer needs no change: it changes nothing on the branch, so its task read at phase entry stays true. Card instructions keep their precedence over the skills' test steps.
   - `messages.TASK_INSTRUCTIONS["impl"]` ("commit, run the tests the workflow allows") becomes "commit, read the task again, run the tests the workflow allows".
   Tests: a case in `tests/test_skill_texts.py` that `kankan-implementation` asks for `kankan task` after committing and that `kankan-workflow` names `no_changes`; the existing check that commands named in shipped skills exist keeps passing.
5. **Integration path.** `verify` skips (`skipped: true`) and `integrate` merges with `Kankan-Tested: no-changes` and no `verifications[<hash>]`. Tests in `tests/test_integrate.py`, using the helpers of `test_docs_only_and_skip_options`:
   - a merge-request card with only an empty commit, `test_command` set, integrates without verification; the merge's trailer is `no-changes` and its tree equals the integration branch's tree;
   - crash repair: extend the existing crash-repair fixture (crash after the ref transaction) for a `no_changes` card and for a `docs_only` card: the repeated `integrate` answers `repaired: true` and the integration tip is unchanged;
   - staleness through `sync`: the card branch and the integration branch make the same file change in independent commits (assert the card is still ahead after `sync`); the task reads `full` before `sync`; after `sync` without reading the task, `verify` and `integrate` answer 14 with `INTEGRATE_POLICY_CHANGED`; after `task`, the policy is `no_changes` and `integrate` merges with `no-changes`;
   - the tree guard (defence in depth, unreachable once the diff is exact): with `card_policy` monkeypatched to return `no_changes` on a card that changes a file, `integrate` refuses with the new message and the integration branch is unchanged.
   Register the new workflow acceptance test in `tests/test_acceptance_index.py`. In `tests/test_e2e_support.py`, add rows for an empty merge: `no-changes` is accepted, and `no-changes` on a merge that changes a file is rejected.
6. **Documentation and version.**
   - `docs/user-manual.md` [§5.2](../docs/user-manual.md#52-approving-reviewing-and-integrating-work) and [§9.3](../docs/user-manual.md#93-tests-and-configuration): a card whose merge would change no file (such as a merge request with nothing new to merge) runs no tests and no verification, and its merge says `Kankan-Tested: no-changes`.
   - `aiknowledge/workflow.md`: the policy order (`no_changes`, `docs_only`, skips, `full`), why an unknown diff is not empty, and how repair judges a merge by its first parent.
   - Increment `kankan/VERSION`. No Trello call changes, so `aispecs/kanban_requirements.md` is unchanged.
7. **Checks.** Read the task again after committing the source changes so that the test policy reflects the implementation diff. Run `.venv/bin/mypy` (exit 0), the tests `workflow.tests` allows (at least `tests/test_policy.py`, `tests/test_integrate.py`, `tests/test_task_json.py`, `tests/test_skill_texts.py`, `tests/test_e2e_support.py`, `tests/test_acceptance_index.py`) and the configured team review.

## Affected files

- aiknowledge/workflow.md
- aiplans/empty-merge_plan.md
- aispecs/workflow_spec_functional.md
- aispecs/workflow_spec_technical.md
- aispecs/test-runs_spec_functional.md
- aispecs/test-runs_spec_technical.md
- aispecs/workflowskills_spec_functional.md
- aispecs/workflowskills_spec_technical.md
- docs/user-manual.md
- kankan/VERSION
- kankan/agentcmds.py
- kankan/integrate.py
- kankan/messages.py
- kankan/skills/kankan-implementation/SKILL.md
- kankan/skills/kankan-workflow/SKILL.md
- tests/live/e2e_support.py
- tests/test_acceptance_index.py
- tests/test_e2e_support.py
- tests/test_integrate.py
- tests/test_policy.py
- tests/test_skill_texts.py
- tests/test_task_json.py
