# Usage reserve — implementation plan

Implements the [functional specification](../aispecs/usage-reserve_spec_functional.md) (approved) and the [technical specification](../aispecs/usage-reserve_spec_technical.md). `F§n` and `T§n` point to them.

Checked again at the start of the implementation against `kankan-agents` at `fdc737d` (`kankan/VERSION` 0.3.32), unchanged since the analysis: the functions, sections and files named below are as the plan describes them.

## `Force start` is not integrated

[Force start](https://trello.com/c/mEX9ezvX) is finished only on its own branch: `kankan-agents` has neither `kankan/forcestart.py` nor its specifications. Its code is not copied from there. This card implements everything except the connection between the two (T§8, F§5 "`Force start`"), which that card adds, as its specification says. Therefore:
- the label of a ticked card (T§6) and the sentence about the item in the comment (T§9) are left out;
- the step `reserve_reports` goes after `dependency_reports`;
- F§8 tests 18 to 20 are listed as still to come in the acceptance index. The comment on a card in `Integration` is tested in `tests/test_dispatcher_cycle.py`;
- both specifications lose "(not implemented)" in the title, and the parts on `Force start` say that they arrive with that card.

## Before starting

Create the worktree's own `.venv` ([developer manual §1](../docs/developer-manual.md#1-setup-and-tests)).

Steps 1 to 6 each start with their tests from T§13, seen failing before the code is written, within what the task's `workflow.tests` allows. Everything goes in one commit at the end.

## Steps

1. **Settings** (T§2). `kankan/tune.py`: the kind `usage_limits`, the section `Usage` after `Agents`, the three settings. New `kankan/reserve.py` with `limit`, which step 2 needs. `kankan/messages.py`: their descriptions. Regenerate `kankan.tune/config.properties` with `tune.maintain_file` and check that the difference is only the new section. Tests: `tests/test_tune_settings.py`, new `tests/test_reserve.py`.
2. **Items and state** (T§3). `kankan/globalcommands.py`: the key `RESERVE`, `parse`, the item's name, `load_reserves`, `save` with both keys, the three rules in `run`, `wanted`, the deletion of a ticked item in `_write`, the log events. `kankan/messages.py`: `GLOBAL_DESC`. Tests: `tests/test_globalcommands.py`, `tests/test_init.py`, `tests/test_doctor.py`.
3. **Whether a reserve holds** (T§4). `kankan/usage.py`: the window names of `Allowance`. `kankan/reserve.py`: `Reserve`, `in_force`, `left_out`. `kankan/messages.py`: the text of the reserve. Tests: `tests/test_usage.py`, `tests/test_reserve.py`.
4. **Choosing a type** (T§5, T§6). `kankan/workflow.py`: `Context.reserved`. `kankan/model_catalog.py`: the function that tells whether a type is free, used by `dispatcher.context`. `kankan/dispatcher.py`: first extract the obstacles of a type from `_takers` without changing behaviour, and run `tests/test_choose_type.py`; then add the held types, the reason and the implementer label. Tests: `tests/test_choose_type.py`, `tests/test_dispatcher_cycle.py`.
5. **The comment** (T§9). `kankan/dispatcher.py`: `reserve_waits`, the step `reserve_reports` and its place in `STEPS`. `kankan/dispatcherstate.py`: `reserve_reported`, also in the module's description. `kankan/messages.py`: the comment. Tests: `tests/test_dispatcher_cycle.py`, `tests/test_dispatcher_crash.py`.
6. **Teammates, partners and status** (T§7, T§10). `kankan/teamreview.py`, `kankan/partners.py`, `kankan/releasefind.py`, `kankan/diag.py`, `kankan/messages.py`. Tests: `tests/test_teamreview.py`, `tests/test_partners.py`, `tests/test_release_find.py`, `tests/test_inspector_dispatch.py`, `tests/test_status.py`.
7. **Acceptance index.** `tests/test_acceptance_index.py`: `usage-reserve` in `ACCEPTANCE` and in `SECTIONS` (section 8), with tests 18 to 20 in a mapping `LATER` of the tests that another card brings.
8. **Documents.**
   - `docs/user-manual.md`: the reserve in §4.3, beside the pauses, with the three settings and what happens when no agent is left; one sentence in the paragraph of §4.1 on the usage allowance; team reviews and partners in §4.2; the line of `kankan status` and the waiting reason in §7; the regenerated configuration table. No links to specifications.
   - One line each in the changed sections that F§1 lists, pointing to the functional specification: `aispecs/global-pause_spec_functional.md` §2, `aispecs/harness-usage_spec_functional.md` §4, `aispecs/workflow_spec_functional.md` §6.5 and §14.2, `aispecs/workflowskills_spec_functional.md` §4, `aispecs/strong-weak_spec_functional.md` §2, `aispecs/workflowagents_spec_functional.md` §6, `aispecs/release_spec_functional.md` §4 (the reserve is ignored), `aispecs/workflowops_spec_functional.md` §2.5 and §9.1.
   - The same in the technical files: `aispecs/global-pause_spec_technical.md` §1 to §3, `aispecs/harness-usage_spec_technical.md` §6, `aispecs/workflowagents_spec_technical.md` §6.2 and §6.3, `aispecs/workflow_spec_technical.md` §1.3 (the module) and §8.1, `aispecs/workflowskills_spec_technical.md` (the `teammates` and `notes` of `kankan teamreview`), `aispecs/strong-weak_spec_technical.md` ("Availability"), `aispecs/release_spec_technical.md` ("Agent type"), `aispecs/workflowops_spec_technical.md` §2.5 and §9.1.
   - `aispecs/kanban_requirements.md`: C8, C9 and M1 (T§11).
   - `aiknowledge/globalcommands.md` and `aiknowledge/workflow.md`: `reserve.py` is the only reader of a reserve; held types are tested before room; `usage.view` is not told about them; a new caller of `teamreview.facts` must choose `reserve`. `aiknowledge/index.md` only if its descriptions no longer fit.
   - Drop "(not implemented)" from the titles of both specifications and mark their parts on `Force start` as arriving with that card.
9. **Version and checks.** Increment the patch number of `kankan/VERSION` from the value on the integration branch. Run `.venv/bin/mypy` and the changed test files, then the full suite as in [developer manual §1](../docs/developer-manual.md#1-setup-and-tests), within what the task's `workflow.tests` allows. Existing tests that compare the whole list of items of `Global Commands` need the new item: correct the expectation there, not the behaviour.

## Risks

- **`_takers` decides every assignment.** The extraction in step 4 is done and tested before any new rule.
- **An upgrade with nothing ticked must change nothing.** The items start unticked and `ctx.reserved` is then empty: the existing tests of `tests/test_choose_type.py` stay as they are.
- **Repeated comments** on many cards. The tests over many cycles and over a restart of step 5 cover it.

## Affected files

- `aiknowledge/globalcommands.md`
- `aiknowledge/workflow.md`
- `aiplans/usage-reserve_plan.md`
- `aispecs/global-pause_spec_functional.md`
- `aispecs/global-pause_spec_technical.md`
- `aispecs/harness-usage_spec_functional.md`
- `aispecs/harness-usage_spec_technical.md`
- `aispecs/kanban_requirements.md`
- `aispecs/release_spec_functional.md`
- `aispecs/release_spec_technical.md`
- `aispecs/strong-weak_spec_functional.md`
- `aispecs/strong-weak_spec_technical.md`
- `aispecs/usage-reserve_spec_functional.md`
- `aispecs/usage-reserve_spec_technical.md`
- `aispecs/workflow_spec_functional.md`
- `aispecs/workflow_spec_technical.md`
- `aispecs/workflowagents_spec_functional.md`
- `aispecs/workflowagents_spec_technical.md`
- `aispecs/workflowops_spec_functional.md`
- `aispecs/workflowops_spec_technical.md`
- `aispecs/workflowskills_spec_functional.md`
- `aispecs/workflowskills_spec_technical.md`
- `docs/user-manual.md`
- `kankan.tune/config.properties`
- `kankan/VERSION`
- `kankan/diag.py`
- `kankan/dispatcher.py`
- `kankan/dispatcherstate.py`
- `kankan/globalcommands.py`
- `kankan/messages.py`
- `kankan/model_catalog.py`
- `kankan/partners.py`
- `kankan/releasefind.py`
- `kankan/reserve.py`
- `kankan/teamreview.py`
- `kankan/tune.py`
- `kankan/usage.py`
- `kankan/workflow.py`
- `tests/test_acceptance_index.py`
- `tests/test_choose_type.py`
- `tests/test_dispatcher_crash.py`
- `tests/test_dispatcher_cycle.py`
- `tests/test_doctor.py`
- `tests/test_globalcommands.py`
- `tests/test_init.py`
- `tests/test_inspector_dispatch.py`
- `tests/test_partners.py`
- `tests/test_release_find.py`
- `tests/test_reserve.py`
- `tests/test_status.py`
- `tests/test_teamreview.py`
- `tests/test_tune_settings.py`
- `tests/test_usage.py`
