# Fewer full test suite runs per card — implementation plan

[Functional specification](../aispecs/test-runs_spec_functional.md) · [Technical specification](../aispecs/test-runs_spec_technical.md)

Checked against `kankan-agents` at `26db6bb`. The integration checks still have separate repeat, crash-repair and new-merge paths. Keep the new requirement check on the new-merge path, and use the existing integration test helpers to exercise the retry paths through the CLI.

1. **Policy helpers.** In `kankan/integrate.py`, add `verify_required(policy, test_command)` and `phase_tests(phase, policy, verify)` next to `policy` (technical §1), with docstrings citing the specification. Replace the inline "full and test command set" conditions in `integrate.verify`, `integrate.integrate` and `agentcmds.task_data` with `verify_required`. Tests: unit tests in `tests/test_integrate.py` for both functions over every policy, phase and `verify` value.
2. **The task's tests.** Add `verify_seen` to `InstanceState` in `kankan/instancestate.py` and reset it in `kankan/activation.py` with `policy_seen`. In `kankan/agentcmds.py` `task_data`, set `workflow.tests` from `phase_tests` and `workflow.verify` from `verify_required`, and add the private key `_verify`. In `task`, pop `_verify` and store it as `verify_seen` beside `policy_seen`, in the same callback guarded by the task ID. Add `verify_seen` to `STATE_FIELDS` in `tests/test_instances.py`. Tests: extend `tests/test_task_json.py` with a full-policy card read in review (`focused`) and in integration with and without `test_command` (`none` + `verify` true, `full` + `verify` false), and with `verify_seen` recorded, plus a question card's task unchanged. Keep the existing implementation-phase assertions (`full`).
3. **Staleness of the verification requirement.** Replace `integrate._policy_changed` with `_requirement_changed(ctx, found, verify)` (technical §2), keeping its place after the repeat and repair paths of `_integrate_locked`; add `INTEGRATE_VERIFY_CHANGED` to `kankan/messages.py`; in `verify`, read the test command once and use it both for `skipped` and for the run. Tests in `tests/test_integrate.py`: clearing the test command after the task makes `verify` and `integrate` answer 14 with no merge; after `task` again, the task says `full`, verification skips and the merge records the agent-tested hash; setting a command after the task is refused too; a state without `verify_seen` is refused until `task`, while a repeated `integrate` of an already recorded merge still returns it; the integration branch moving during verification is answered with `needs_action`, then sync, task and verify succeed. Check the existing staleness, `main_moved` and unverified-tip tests still pass, and update any fixture that writes `policy_seen` without calling `task`.
4. **Skill texts and instructions.** Update `kankan/skills/kankan-workflow/SKILL.md` (Tests), `kankan/skills/kankan-review/SKILL.md` (a step on the tests the reviewer may run) and `kankan/skills/kankan-integration/SKILL.md` (steps 2–4: the retries after a "read the task again" or "synchronize" answer) as in technical §3, and the review line of `messages.TASK_INSTRUCTIONS`. Tests: a case in `tests/test_skill_texts.py` that `kankan-review` names `workflow.tests` and says that the full suite is not run; run the existing skill tests.
5. **Documentation.** Update `docs/user-manual.md` §5.2 and §9.3 (technical §4). Drop "(not implemented)" from both specification titles, and increment `kankan/VERSION`.
6. **Checks.** Read the task again after the source changes so that the test policy reflects the implementation diff. Run `.venv/bin/mypy`, the tests allowed by the refreshed `workflow.tests`, and the configured team review. With `full`, run the whole suite in parallel as described in `AGENTS.md`.

## Affected files

- aiknowledge/workflow.md
- aiplans/test-runs_plan.md
- aispecs/test-runs_spec_functional.md
- aispecs/test-runs_spec_technical.md
- docs/user-manual.md
- kankan/VERSION
- kankan/activation.py
- kankan/agentcmds.py
- kankan/instancestate.py
- kankan/integrate.py
- kankan/messages.py
- kankan/skills/kankan-integration/SKILL.md
- kankan/skills/kankan-review/SKILL.md
- kankan/skills/kankan-workflow/SKILL.md
- tests/test_instances.py
- tests/test_integrate.py
- tests/test_skill_texts.py
- tests/test_task_json.py
