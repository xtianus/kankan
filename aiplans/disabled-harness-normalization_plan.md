# Normalization for disabled harnesses — implementation plan

Implements the [functional specification](../aispecs/disabled-harness-normalization_spec_functional.md) and [technical specification](../aispecs/disabled-harness-normalization_spec_technical.md). Verified the normalization code and relevant test files against integration commit `feefc32`.

The integration changes through `feefc32` leave the checklist and normalization paths intact. Apply the manual update on top of the Inspector documentation changes and increment the integrated version from `0.3.58`.

## 1. Use the project harness inventory

Update `normalize.offered_items` in `kankan/normalize.py` and align the helper docstring in `kankan/checklists.py` with T§1. In `tests/test_normalize.py`, replace expectations tied to which harnesses serve a phase. Check the full ordered group for each phase with disabled harnesses, an absent settings card, a missing harness checklist, and a board switch ticked with an incomplete choice. Exercise installed and absent Devin, a project adapter, and the ordering of a shipped harness restored by a project override.

## 2. Verify card history and assignment

In `tests/test_normalize.py`, cover a card normalized with the earlier item set and a card whose project gains a custom adapter during the current stay. For each, check an ordinary poll and re-entry as specified in T§3. Keep coverage for legacy `only use` items. Exercise a tick on a generated Claude review exclusion across re-enabling Claude, with Codex busy and then free. Exercise the untick variant in a separate run. Reuse the reviewer-capacity setup pattern from `tests/test_agent_reports.py`. Register the functional acceptance cases and update references to renamed regressions in `tests/test_acceptance_index.py`.

## 3. Update documentation and check the change

Revise the normalization options in `docs/user-manual.md` and update the C8 usage description and capacity in `aispecs/kanban_requirements.md`. Link the core workflow offering rule and workflow F§15 test 44 to the feature specification, and update the rationale for omitting these items from the init prompts in operations F§2.2. Mark superseded offering rules and examples in the earlier feature specifications, including the later-enabling examples and the Devin-specific offering rule. Keep the feature specification separate. Remove the “not implemented” title marks and increment `kankan/VERSION` in the implementation commit.

Run mypy and the tests required by the refreshed implementation workflow after committing. Delegate focused runs to a partner and use the suite warden for a required full run. Use this worktree's own virtual environment.

## Affected files

- kankan/normalize.py
- kankan/checklists.py
- kankan/VERSION
- tests/test_normalize.py
- tests/test_acceptance_index.py
- docs/user-manual.md
- aispecs/kanban_requirements.md
- aispecs/workflow_spec_functional.md
- aispecs/workflow_spec_technical.md
- aispecs/workflowops_spec_functional.md
- aispecs/excluded-agents_spec_functional.md
- aispecs/excluded-agents_spec_technical.md
- aispecs/devin-harness_spec_functional.md
- aispecs/harness-enable_spec_functional.md
- aispecs/harness-enable_spec_technical.md
- aispecs/harness-items_spec_functional.md
- aispecs/harness-items_spec_technical.md
- aispecs/renormalize_spec_functional.md
- aispecs/renormalize_spec_technical.md
- aispecs/disabled-harness-normalization_spec_functional.md
- aispecs/disabled-harness-normalization_spec_technical.md
- aiknowledge/workflow.md
