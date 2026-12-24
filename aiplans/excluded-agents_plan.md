# Excluded agents in the `Workflow` checklist — implementation plan

Implements the [functional specification](../aispecs/excluded-agents_spec_functional.md) and the [technical specification](../aispecs/excluded-agents_spec_technical.md). Checked against `kankan-agents` at `c246e0c`, where `kankan/VERSION` is `0.3.6`.

Steps 1 to 3 each start with their tests, seen failing before the code is written. Create the worktree's own `.venv` first ([developer manual §1](../docs/developer-manual.md#1-setup-and-tests)). Everything goes in one commit at the end.

## Steps

1. **Offer the new items** ([T§1](../aispecs/excluded-agents_spec_technical.md#1-offering-the-items)).
   - Tests: in `tests/test_checklists.py` rename the two `only_use_items` tests to `do_not_use_items` and expect the new wording; the check of an item without a default uses the new wording. In `tests/test_normalize.py` make the helper `only_use_items` return both wordings and rename it to `agent_items`; rename `test_only_use_items_follow_the_serving_harnesses` to `test_agent_items_follow_the_serving_harnesses` with the new wording; `test_normalization_steps_and_stays` expects `do not use claude for analysis`; extend `test_normalizing_again_keeps_the_items_naming_a_type` with a ticked harness item `only use claude for analysis` and check that the `do not use` items are there unticked. In `tests/test_init.py` check that neither wording is asked, and use the new wording in `tests/test_tune_settings.py`.
   - Code: `kankan/checklists.py` (`do_not_use_items`, the comment on `_PHASES`), `kankan/normalize.py` (`offered_items` and docstrings), the docstring in `kankan/tune.py`.
2. **Read both wordings** ([T§2–§3](../aispecs/excluded-agents_spec_technical.md#2-reading-the-items)).
   - Tests: in `tests/test_choose_type.py` add the cases of T§8; in `tests/test_launcher_activation.py` add to `test_activation_rechecks_rules_2_to_9_and_releases_unsent` a card with the holder's harness excluded; in `tests/test_dispatcher_cycle.py` add a card its agent has begun, whose harness is then excluded and which stays with it; in `tests/test_limit_reassign.py` add the refused and then accepted reassignment. Leave the existing `only use` cases as they are: they must pass unchanged.
   - Code: `kankan/workflow.py` (`AgentItem` and `agent_items` in place of `only_use`), `kankan/dispatcher.py` (`static_types`, `_takers`), `kankan/activation.py` (`type_match`), `kankan/agentreports.py` (`_restricted`, and `stuck` reading the new objects with its present cases), the docstring in `kankan/limit_reassign.py`. `rg only_use kankan` finds nothing afterwards.
3. **Report a card whose items exclude every agent** ([T§4–§5](../aispecs/excluded-agents_spec_technical.md#4-the-report-of-a-stuck-card)).
   - Tests: in `tests/test_agent_reports.py` add rows to the tables of cases and texts, tests for the items named in each case and for `UNKNOWN`, and a full cycle: reported once, then one item unticked, `Error` removed and the card taken.
   - Code: `kankan/agentreports.py` (the case `items_excluded`, the items of each case, `UNKNOWN`), `kankan/messages.py` (the three new texts and `LIMIT_REASSIGN_NO_OTHER_TYPE`).
4. **Acceptance index.** In `tests/test_acceptance_index.py` add `excluded-agents` to `ACCEPTANCE` (tests 1 to 13) and to `SECTIONS` (section 8), and follow the renamed tests in the entries `workflow` 44, `harness-enable` 15 and `harness-items` 1 and 2.
5. **Documents.** Update the texts listed in [T§6](../aispecs/excluded-agents_spec_technical.md#6-documents), checking with `rg "only use"` over `aispecs`, `docs` and `aiknowledge` that each remaining mention concerns items of earlier versions or the setting of an existing acceptance test. In `docs/user-manual.md` change the section on the card options as [F§6](../aispecs/excluded-agents_spec_functional.md#6-the-user-manual) says, and the passages on `Alerts`, reassignment and the waiting reasons, without links to specifications. Drop "(not implemented)" from the titles of both new specifications.
6. **Version and checks.** Increment the patch number in `kankan/VERSION` from the value on the integration branch. Run `.venv/bin/mypy`, the changed test files, then the full suite as in [developer manual §1](../docs/developer-manual.md#1-setup-and-tests).

## Affected files

- `aiknowledge/workflow.md`
- `aispecs/assignment_fallback_spec_functional.md`
- `aispecs/assignment_fallback_spec_technical.md`
- `aispecs/devin-harness_spec_functional.md`
- `aispecs/devin-harness_spec_technical.md`
- `aispecs/excluded-agents_spec_functional.md`
- `aispecs/excluded-agents_spec_technical.md`
- `aispecs/global-pause_spec_functional.md`
- `aispecs/harness-enable_spec_functional.md`
- `aispecs/harness-enable_spec_technical.md`
- `aispecs/harness-items_spec_functional.md`
- `aispecs/harness-items_spec_technical.md`
- `aispecs/harness-usage_spec_functional.md`
- `aispecs/limit-reassign_spec_functional.md`
- `aispecs/setting-tree_spec_functional.md`
- `aispecs/unavailable-agents_spec_functional.md`
- `aispecs/unavailable-agents_spec_technical.md`
- `aispecs/workflow_spec_functional.md`
- `aispecs/workflow_spec_technical.md`
- `aispecs/workflowagents_spec_functional.md`
- `aispecs/workflowagents_spec_technical.md`
- `aispecs/workflowops_spec_functional.md`
- `docs/user-manual.md`
- `kankan/VERSION`
- `kankan/activation.py`
- `kankan/agentreports.py`
- `kankan/checklists.py`
- `kankan/dispatcher.py`
- `kankan/limit_reassign.py`
- `kankan/messages.py`
- `kankan/normalize.py`
- `kankan/tune.py`
- `kankan/workflow.py`
- `tests/test_acceptance_index.py`
- `tests/test_agent_reports.py`
- `tests/test_checklists.py`
- `tests/test_choose_type.py`
- `tests/test_dispatcher_cycle.py`
- `tests/test_init.py`
- `tests/test_launcher_activation.py`
- `tests/test_limit_reassign.py`
- `tests/test_normalize.py`
- `tests/test_tune_settings.py`
