# Force start — implementation plan

Implements the [functional specification](../aispecs/force-start_spec_functional.md) and the [technical specification](../aispecs/force-start_spec_technical.md). Checked against `kankan-agents` at `fdc737d`, where `kankan/VERSION` is `0.3.32`.

Steps 1 to 4 each start with their tests, seen failing before the code is written. Create the worktree's own `.venv` first ([developer manual §1](../docs/developer-manual.md#1-setup-and-tests)). Everything goes in one commit at the end.

**[Usage reserve](https://trello.com/c/09D6w8LB) reached the integration branch after steps 1 to 4** (`kankan-agents` at `75f529a`, `0.3.36`), without the connection with `Force start`, which its [technical specification §8](../aispecs/usage-reserve_spec_technical.md#8-force-start) leaves to this card. The integration branch is merged into the card branch and step 5 is done on top of it, with tests 18 to 20 of [its functional specification §8](../aispecs/usage-reserve_spec_functional.md#8-acceptance-tests). The conditions "when step 5 was skipped" below do not hold.

## Steps

1. **The second pass** ([T§2](../aispecs/force-start_spec_technical.md#2-choosing-the-type-of-a-forced-card)).
   - Tests: in `tests/test_choose_type.py` the cases of T§8 for the second pass and `stale_for`. Give its `card` helper a way to add a ticked item to `User Commands`. In `tests/test_eligibility.py` and `tests/test_dispatcher_cycle.py` read `.result` of `decide`.
   - Code: `kankan/checklists.py` (`FORCE_START`), new `kankan/forcestart.py` (`SLOTS`, `IGNORED`, `ticked`), `kankan/dispatcher.py` (`ignored` in `_takers`, `roomy_types`, `stale_for`, `_usage_entries` and `choose_type`; `Decision`; `decide`, `assign` and `dispatch`; `forced` in the `assigned` event).
2. **The offer** ([T§3](../aispecs/force-start_spec_technical.md#3-when-the-item-is-offered)).
   - Tests: in `tests/test_choose_type.py` the table of `offered`.
   - Code: `offered` and the observation in `dispatch` (`kankan/dispatcher.py`), `Watch` (`kankan/forcestart.py`), `CycleReport.force_watch`.
3. **The step** ([T§4](../aispecs/force-start_spec_technical.md#4-the-step-force_start)).
   - Tests: new `tests/test_force_start.py` with the full cycles of T§8; the step order in `tests/test_dispatcher_cycle.py`; the reason of a ticked card that waits in `tests/test_status.py`.
   - Code: `forcestart.run` and its deletion helper; the thin step `_force_start` in `STEPS`.
4. **The start of the card** ([T§5](../aispecs/force-start_spec_technical.md#5-when-an-agent-starts-the-card)).
   - Tests: in `tests/test_launcher_activation.py` the four cases of T§8.
   - Code: `kankan/activation.py` (`AFTER_LOCK_STEPS`, `activate`, `finish`), `forcestart.clear`.
5. **The usage reserve, only when it is already implemented** ([T§6](../aispecs/force-start_spec_technical.md#6-the-usage-reserve)).
   - Tests: F§7 tests 21 to 27, in `tests/test_choose_type.py` and `tests/test_force_start.py`; the implementer label of a ticked card stays.
   - Code: `RESERVE` in `kankan/forcestart.py`; the places in `kankan/dispatcher.py` where the reserve leaves types out and removes the implementer label; the sentence about `Force start` in the reserve's comment, decided as T§6 says.
6. **Acceptance index.** In `tests/test_acceptance_index.py` add `force-start` to `ACCEPTANCE` and to `SECTIONS` (section 7), and `LATER` with tests 21 to 27 when step 5 was skipped.
7. **Documents.**
   - `docs/user-manual.md`: what [F§6](../aispecs/force-start_spec_functional.md#6-the-user-manual) lists, in §5.2 next to the other items of `User Commands`, with a mention in §4.1, where the limits on agents are explained, and in §7 at the waiting reasons. No links to specifications. When step 5 was skipped, the manual says that a tick ignores the two limits and that `Integration` never offers the item, without naming the reserve: the other card adds that.
   - `aispecs/workflow_spec_functional.md` §4.3 and `aispecs/workflowagents_spec_functional.md` §6: one line each that points to the functional specification. `aispecs/workflow_spec_technical.md` §1.3 (the module) and §4.3 (the item). `aispecs/workflowagents_spec_technical.md` §6.2 (the step), §6.3 (the second pass) and §6.4 (the after-lock step).
   - `aispecs/kanban_requirements.md`: `Force start` among the uses of C7 and C8.
   - `aiknowledge/workflow.md`: the waiting reason does not tell whether a slot is what is missing; `IGNORED` is the place to change what a tick ignores.
   - Drop "(not implemented)" from the titles of both new specifications. When step 5 was skipped, F§1 already says that the reserve part comes later.
8. **Version and checks.** Increment the patch number in `kankan/VERSION` from the value on the integration branch. Run `.venv/bin/mypy`, the changed test files, then the full suite as in [developer manual §1](../docs/developer-manual.md#1-setup-and-tests), within what the task's `workflow.tests` allows. Existing tests in which a card waits for a busy agent may now find the new item in `User Commands`: correct the expectation there, not the behaviour.

## Affected files

- `aiknowledge/workflow.md`
- `aispecs/force-start_spec_functional.md`
- `aispecs/force-start_spec_technical.md`
- `aispecs/kanban_requirements.md`
- `aispecs/usage-reserve_spec_functional.md`
- `aispecs/usage-reserve_spec_technical.md`
- `aispecs/workflow_spec_functional.md`
- `aispecs/workflow_spec_technical.md`
- `aispecs/workflowagents_spec_functional.md`
- `aispecs/workflowagents_spec_technical.md`
- `docs/user-manual.md`
- `kankan/VERSION`
- `kankan/activation.py`
- `kankan/checklists.py`
- `kankan/dispatcher.py`
- `kankan/forcestart.py`
- `kankan/messages.py`
- `tests/test_acceptance_index.py`
- `tests/test_checklists.py`
- `tests/test_choose_type.py`
- `tests/test_dispatcher_cycle.py`
- `tests/test_eligibility.py`
- `tests/test_force_start.py`
- `tests/test_launcher_activation.py`
- `tests/test_normalize.py`
- `tests/test_status.py`
