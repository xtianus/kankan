# Harness items in the `Workflow` checklist — implementation plan

Implements the [functional specification](../aispecs/harness-items_spec_functional.md) and the [technical specification](../aispecs/harness-items_spec_technical.md). Checked against `kankan-agents` at `42c06dd`, where `kankan/VERSION` is `0.2.160`. Since the analysis, that branch gained the report of stuck cards ([unavailable-agents](../aispecs/unavailable-agents_spec_functional.md)): a ticked item naming a type that is not configured puts `Error` and a comment on the card, so F§2 and test 4 of this feature say so. The code this plan changes is the same.

## Steps

1. **Tests first.**
   - `tests/test_checklists.py`: change `test_only_use_items_order_and_implementation_phase_name` to the new signature and expect the harness items only. Reduce `test_only_use_items_without_serving_harnesses_and_no_duplicates` to the phases without harnesses, and rename it accordingly.
   - `tests/test_normalize.py`: in `test_normalization_steps_and_stays` expect `only use claude for analysis` instead of the item naming the type. In `test_only_use_items_follow_the_serving_harnesses` compare the whole ordered list of `only use` items, once with both harnesses in the three phases and once with Codex serving only review (F§5 tests 1 and 2), sorting the fake board's check items by position. Add a test that normalizes again a card carrying one ticked and one unticked item naming a type (test 3).
   - `tests/test_choose_type.py`: add a test with two cards, one with an item naming a type ticked and one with the harness item ticked, chosen first with that type in force and then with another model of the same harness (test 4).
   - Run the three files and see the changed and new expectations fail, except those of tests 3 and 4 that only guard the existing reading.
2. **Code.** Change `only_use_items` in `kankan/checklists.py` and `offered_items` in `kankan/normalize.py` as in [T§1](../aispecs/harness-items_spec_technical.md#1-offering-the-items), with their docstrings. Leave `kankan/workflow.py`, `kankan/dispatcher.py`, `kankan/activation.py`, `kankan/agentreports.py` and `kankan/limit_reassign.py` alone. Run the three test files again.
3. **Acceptance index.** In `tests/test_acceptance_index.py` add `harness-items` to `ACCEPTANCE` (tests 1 to 4; test 4 also names the existing test of `tests/test_agent_reports.py` that reports a card whose ticked type is not configured) and to `SECTIONS` (section 5). Update the test name in the workflow entry 44 only if it was renamed.
4. **Documents.** Update the texts listed in [T§3](../aispecs/harness-items_spec_technical.md#3-documents), linking to the new specification where they mention items naming a type. In `docs/user-manual.md` follow [F§3](../aispecs/harness-items_spec_functional.md#3-the-user-manual), without links to specifications. Drop "(not implemented)" from the titles of both new specifications.
5. **Version and checks.** Increment the patch number in `kankan/VERSION` in the same commit as the code. Run `.venv/bin/mypy`, then the full suite with `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal`, in the worktree's own environment ([developer manual §1](../docs/developer-manual.md#1-setup-and-tests)).

## Affected files

- `aiknowledge/workflow.md`
- `aispecs/devin-harness_spec_functional.md`
- `aispecs/harness-enable_spec_functional.md`
- `aispecs/harness-items_spec_functional.md`
- `aispecs/harness-items_spec_technical.md`
- `aispecs/workflow_spec_functional.md`
- `aispecs/workflow_spec_technical.md`
- `aispecs/workflowops_spec_functional.md`
- `docs/user-manual.md`
- `kankan/VERSION`
- `kankan/checklists.py`
- `kankan/normalize.py`
- `tests/test_acceptance_index.py`
- `tests/test_checklists.py`
- `tests/test_choose_type.py`
- `tests/test_normalize.py`
