# Inspector selection — implementation plan

Implement [inspector-selection F§§1–3](../aispecs/inspector-selection_spec_functional.md) and [T§§1–4](../aispecs/inspector-selection_spec_technical.md) for card [6J61cLsZ](https://trello.com/c/6J61cLsZ). Implementation rechecked the plan against integration branch `kankan-agents` at `762d8eb`. The Inspector entry points still match the plan.

## 1. Evaluate and rank available types

Update `kankan/inspector_dispatch.py` to evaluate candidates with the current settings key and eligibility checks. Rank the different-program candidates across all tiers before considering any candidate of the attributed harness. In `kankan/inspector_run.py`, expose the two reasons for a profile being unavailable and reuse the distinction from the existing boolean availability check. Keep the relaunch and worker-side executable checks.

Revise the existing failed-harness exclusion and Antigravity assertions in `tests/test_inspector_dispatch.py` for tier order, shared-program treatment and same-harness fallback. Cover no-agent attribution, instance and model-check limits, tie breaking and a cost refusal on just one card. Extend `tests/test_inspector_run.py` for unsupported and missing Inspector executables.

## 2. Report all harness reasons

Keep the settings view independent of the integration branch's snapshot polling and Power-Up observation changes. Use the known adapter inventory and effective settings in `kankan/boardsettings.py` and `kankan/inspector_dispatch.py` to explain harnesses missing from the tier lists. Keep simultaneous Inspector backoff deadlines in `kankan/inspectorstate.py` and load a legacy single block as one entry. Use `kankan/messages.py` for the wording and record the combined observation through the existing wait field, including during backoff. Preserve settings interpretation, context checks and all non-selection waits. The existing text and JSON renderers should require no format change.

In `tests/test_inspector_dispatch.py`, update single-reason expectations for selection waits and replace the old Gemini-only wait case with one that reports an unavailable model group when selection fails. Cover missing or invalid adapters, unconfigured and disabled harnesses, no model choice yet, unsupported Inspector profiles, missing executables, simultaneous causes on one candidate, repeated messages, legacy backoff records, and two successive blocks that expire independently. Add a separate Inspector case alongside the existing Power-Up status coverage in `tests/test_status.py`. Drive dispatch through settings and blockers that make the inspection wait, then verify both status formats. Check that the wait updates during backoff and that both formats show the selected type when dispatch starts the inspection.

## 3. Verify isolated fallback and recovery

In `kankan/inspector_dispatch.py`, send stopped fallback runs through selection once their stop is verified and the live checks pass. Preserve retry accounting and the existing worker lifecycle. Cover stop and relaunch in `tests/test_inspector_dispatch.py`, including a new different-program candidate, a newly limited failed harness and a fallback that is still eligible. In `tests/test_inspector_run.py`, start a real Inspector worker and supervisor with a fake executable for the selected harness while a source agent of that harness is running. Load the selected harness's adapter and check its matching private configuration directory. Check input, process and session identity, homes, source session files, claim and cleanup as described in [T§4](../aispecs/inspector-selection_spec_technical.md#4-verification).

## 4. Document and verify

Update [user manual §5.7](../docs/user-manual.md#57-inspector-fix-cards) for the selection rules, status reasons and current Inspector harnesses, including Antigravity. Update `TUNE_DESCRIPTIONS["inspector_enabled"]` in `kankan/messages.py` and the matching row in the manual's config reference. Update the Inspector notes in `aiknowledge/workflow.md` and the acceptance mappings in `tests/test_acceptance_index.py` for the changed and new checks. Remove the implementation markers from this card's specification pair and raise `kankan/VERSION` for the installed changes.

Prepare the implementation worktree's own environment via [developer manual §1](../docs/developer-manual.md#1-setup-and-tests). Run `.venv/bin/mypy` and the focused Inspector dispatch, runner, supervisor, status and acceptance-index tests. Follow the workflow test selection in force when handing over the implementation.

## Affected files

- aiknowledge/workflow.md
- aispecs/inspector-selection_spec_functional.md
- aispecs/inspector-selection_spec_technical.md
- docs/user-manual.md
- kankan.tune/config.properties
- kankan/VERSION
- kankan/boardsettings.py
- kankan/inspector_dispatch.py
- kankan/inspector_run.py
- kankan/inspectorstate.py
- kankan/messages.py
- tests/agent_helpers.py
- tests/test_acceptance_index.py
- tests/test_approval_wait.py
- tests/test_inspector_dispatch.py
- tests/test_inspector_run.py
- tests/test_status.py
- tests/test_suitewait.py
