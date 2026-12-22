# Offer reassignment without a known reset

Implement the approved [limit-reassign functional specification](../aispecs/limit-reassign_spec_functional.md) using the [limit-reassign technical specification](../aispecs/limit-reassign_spec_technical.md). Keep the existing handover transaction and board protocol.

Checked against `kankan-agents` at `d5e1a69` (kankan 0.2.135), now merged into this card branch: the plan remains sound. `adapters.classify` already rejects the weekly reset text of a monthly spend limit, so no adapter change is planned. The merged Devin `/usage` probe can make a missing reset estimate appear during the same quota episode; treat that as a label-only change that leaves the episode, operation, item and tick state intact. The merged fast-poll indicator change already routes reassignment title cleanup through `fastpoll_titles.mutate_workflow_title`; preserve that path instead of reintroducing direct title writes.

## 1. Reproduce the missing offer

In [tests/test_limit_reassign.py](../tests/test_limit_reassign.py), extend the held-card and screen helpers for [limit-reassign F§5 cases 6 and 9](../aispecs/limit-reassign_spec_functional.md#5-acceptance-tests). Use the Claude monthly message from [tests/test_adapters_v2.py](../tests/test_adapters_v2.py) and a recognized limit without reset text. Verify the classification and absence of a label before asserting a single offer. Run the new cases against the current poll to isolate the failure. Cover Analysis, Implementation tasks, questions and merge requests, Review and Integration with appropriate records and checkouts.

## 2. Separate offer polling from label updates

Apply [limit-reassign T§1](../aispecs/limit-reassign_spec_technical.md#1-state-and-offer) in [kankan/limit_reassign.py](../kankan/limit_reassign.py) and [kankan/launcher.py](../kankan/launcher.py). Remove the label guard and update the module and poll descriptions. Handle lost estimates and partial replacement failures in `refresh_resume_label`. Keep the classifier, the poll interval and the Devin `/usage` probe unchanged; when the probe makes an estimate appear later, only the label changes.

In [tests/test_limits.py](../tests/test_limits.py) cover label removal, repeated absence, equivalent estimates, same-window restoration and retries after a board error. In [tests/test_limit_reassign.py](../tests/test_limit_reassign.py) exercise case 10 with polls controlled by virtual time. For both tick states, assert unchanged episode, operation and item IDs through absent, known, changed, absent and restored estimates before processing. Prove a valid request still acts afterward. Include a failed label write, a deleted item, an unknown screen and a passed estimate. Patch `clock.now` separately from the monotonic fixture and advance it beyond the recorded absolute reset while the same stall persists. Exercise restart with a persisted owned label and failed removal followed by recovery or logout. Verify cleanup retries cannot affect another assignment. Run both files and the existing adapter regressions.

## 3. Check withdrawal and safe release

In [kankan/launcher.py](../kankan/launcher.py) handle confirmed logout before the early return. Use the existing episode and withdrawal helpers in [kankan/limit_reassign.py](../kankan/limit_reassign.py). Check pending handover and retirement paths before clearing state. In [tests/test_limit_reassign.py](../tests/test_limit_reassign.py) cover [limit-reassign F§5 cases 1, 4, 5 and 9–11](../aispecs/limit-reassign_spec_functional.md#5-acceptance-tests), including rejected requests, stale ticks after recovery, login transitions and failed withdrawal. After resumption, logout or conversation replacement, require a new unticked item ID on the next stall and verify the old tick cannot release it. Pin the login check result and assert `logged_out` for both tick states. Verify pending and contradicted checks leave the episode intact. Reuse the interruption tests for resumption and confirmed logout after acceptance. In `login_step` retry pending handover before login recovery, then test logout after release through retirement with no stale prompt.

Extend case 6 through tick, dispatch and replacement activation for each eligible kind. Include preservation of approvals and counters, an unanswered question, a discarded merge request, an unfinished revision and an approval that stays queued until actionable. Check that a merged tip closes normally.

Trace `_limit_reassign` and `_resume_gc` in [kankan/dispatcher.py](../kankan/dispatcher.py). Both already run independently. Exercise them through dispatcher cycles in the same test file. For each Integration screen, use an unmerged card with Claude holding it and only Codex available as an alternative. Check the release with no Resume ID, WIP and restoration for scratch edits, old-session fencing, one comment, preserved queue position and cleanup. Keep the existing `fastpoll_titles.mutate_workflow_title` cleanup of the old holder's prefix intact. Run dispatcher and idle `integration-codex-1` launcher steps through activation and verify the checkout and integration prompt. Separately let Claude resume before acceptance for each screen and verify withdrawal without release. Run the reassignment and existing dispatcher cycle tests.

## 4. Align documentation and verify

Reconcile the coverage list in [limit-reassign T§7](../aispecs/limit-reassign_spec_technical.md#7-known-limitations) with the tests actually added. Update [agents F§5.4 and its acceptance coverage](../aispecs/workflowagents_spec_functional.md#54-stalled-instances), [agents T§5.8](../aispecs/workflowagents_spec_technical.md#58-usage-limits) and the [user manual](../docs/user-manual.md) to distinguish the two board effects. Check [board requirements C8 and T3](../aispecs/kanban_requirements.md) and document their independent use in the implementation commit. Increment [kankan/VERSION](../kankan/VERSION) in each program-changing commit.

Use this worktree's environment per the [developer manual §1](../docs/developer-manual.md#1-setup-and-tests). Run `.venv/bin/mypy` and `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal`. In [tests/test_acceptance_index.py](../tests/test_acceptance_index.py), register limit-reassign F§5 cases 1–11 against the corresponding existing and new tests, and extend agents F§12 case 11 with missing-reset coverage. Run the index checks. Check the documentation links and diff. Increment `kankan/VERSION` from 0.2.135 to 0.2.136, or the next free version if the integration branch moves first.

## Affected files

- kankan/limit_reassign.py
- kankan/launcher.py
- kankan/labels.py
- kankan/instancestate.py
- kankan/dispatcherstate.py
- kankan/VERSION
- tests/test_limit_reassign.py
- tests/test_limits.py
- tests/test_phase_settings.py
- tests/test_procutil.py
- tests/test_trello.py
- tests/test_acceptance_index.py
- tests/helpers.py
- aispecs/limit-reassign_spec_technical.md
- aispecs/workflowagents_spec_functional.md
- aispecs/workflowagents_spec_technical.md
- aispecs/kanban_requirements.md
- docs/user-manual.md
