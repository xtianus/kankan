# Fewer full test suite runs per card (not implemented) — technical specification

Implements [test-runs F§2–F§4](test-runs_spec_functional.md). Changes [workflow T§10.2](v0.2/workflow_spec_technical.md#102-verification-policy), [workflow T§10.3](v0.2/workflow_spec_technical.md#103-verify), [workflow T§10.4](v0.2/workflow_spec_technical.md#104-integrate), [skills T§4.1](v0.2/workflowskills_spec_technical.md#41-kankan-workflow), [skills T§4.4](v0.2/workflowskills_spec_technical.md#44-kankan-review), [skills T§4.5](v0.2/workflowskills_spec_technical.md#45-kankan-integration) and [skills T§6](v0.2/workflowskills_spec_technical.md#6-the-task).

## 1. The policy and the phase's tests

`integrate.policy` and `integrate.card_policy` are unchanged: the card's policy stays `docs_only`, `none`, `focused` or `full`, and stays the value of the `Kankan-Tested` decision in `integrate`.

Two pure functions are added next to `policy` in `kankan/integrate.py`:

- `verify_required(policy, test_command) -> bool`: `policy == "full"` and `test_command` not blank after `strip()`. It replaces the three inline copies of this condition: in `agentcmds.task_data` (`workflow.verify`), in `integrate.verify` (the `skipped` branch) and in `integrate.integrate` (the `verifications[<hash>]` check).
- `phase_tests(phase, policy, verify) -> Literal["full", "focused", "none"]`, the table of F§2:
  - `docs_only` → `none`;
  - `phase == "review"` and `policy == "full"` → `focused`;
  - `phase == "integration"` and `verify` → `none`;
  - otherwise the policy itself (`none`, `focused` or `full`).

`agentcmds.task_data` computes `verify = verify_required(found_policy, settings.get("test_command"))` once, and sets `workflow.tests = phase_tests(phase, found_policy, verify)` and `workflow.verify = verify`. The phase is the task's phase (`analysis`, `impl`, `review`, `integration`); a question card keeps the value it has today, since `phase_tests` returns the policy for `impl`. The private key `_policy` stays the card's policy; a new private key `_verify` carries `verify`.

## 2. Staleness of the verification requirement

`InstanceState` gains `verify_seen: Optional[bool] = None`, the `workflow.verify` the task last returned. `agentcmds.task` writes it together with `policy_seen` in the same `update_state` callback (popping `_verify` like `_policy`). Activation resets it with `policy_seen` and `synced_with` ([workflow T§10](v0.2/workflow_spec_technical.md#10-integration-phase)); `InstanceState.from_dict` already tolerates a state file without the key.

`integrate._policy_changed(ctx, found)` becomes `_requirement_changed(ctx, found, verify)`, called where `_policy_changed` is called today (in `verify` before the preconditions and in `integrate` before its checks). `verify` is `verify_required(found, <current test_command>)`, read from `project.settings` at the call. It answers `needs_action` when:
- `policy_seen != found`, with `INTEGRATE_POLICY_CHANGED` as today; or
- `verify_seen != verify` (a state with `verify_seen = None`, written before this change, is therefore asked to read its task once more), with the new message `INTEGRATE_VERIFY_CHANGED` in `kankan/messages.py`: kankan verification is now required or no longer required (the project's test command was set or cleared) and the agent must run `kankan task --json` again and repeat the steps it asks for.

The `data` of the envelope carries `policy`, `policy_seen`, `verify` and `verify_seen`. `integrate.verify` uses the `verify` it computed for the `skipped` branch, so a cleared test command can no longer turn a required verification into a silent skip. `integrate.integrate` keeps its `verifications[<hash>]` check, now guarded by the same `verify`.

## 3. Skill texts

- `kankan-workflow`, section Tests: `workflow.tests` is the tests the agent of the phase runs itself; kankan sets it per phase from the card's policy (for example `focused` in review, and `none` in integration when `workflow.verify` is true, since `kankan verify` is then the full run).
- `kankan-review`: a step stating that the reviewer runs only the tests `workflow.tests` allows, and only when it needs them to judge the change; never the full suite unless a card instruction asks for it.
- `kankan-integration`, step 2–3: run the tests `workflow.tests` allows (none when it says `none`), then `kankan verify` when `workflow.verify` is true; a `needs_action` from `verify` or `integrate` asking to read the task again means repeating from step 2.
- `messages.TASK_INSTRUCTIONS["review"]` gains "run only the tests the workflow allows"; the integration line is unchanged.

## 4. Documentation

The user manual's description of the phases ([user manual §5.2](../docs/user-manual.md#52-approving-reviewing-and-integrating-work)) says that the reviewer runs focused tests at most and that, with a test command, kankan's verification is the integration's full run; the `test_command` paragraph ([§9.3](../docs/user-manual.md#93-tests-and-configuration)) says it is the only full run in integration. The v0.2 specification files are not edited (consolidation on request).

## 5. Test strategy

- **Unit** (`tests/test_integrate.py`): `phase_tests` over every policy × phase × `verify`; `verify_required` with blank, whitespace and set commands.
- **Task JSON** (`tests/test_task_json.py`): a full-policy card's task in review says `focused`; in integration `none` with `verify` true when `test_command` is set and `full` with `verify` false when it is blank; `verify_seen` recorded.
- **Staleness** (`tests/test_integrate.py`): with a test command, the integrator reads its task, the command is cleared, then `verify` and `integrate` answer 14 with the new message and no merge; after `task` again the task says `full`, `verify` skips and `integrate` merges with the agent-tested hash. The reverse (command set after reading) refuses too. A state with `verify_seen` missing is refused until `task`.
- **Existing**: `test_policy_seen_staleness_refused_in_verify_and_integrate`, the `main_moved` and unverified-tip tests keep passing; `tests/test_instances.py` `STATE_FIELDS` gains `verify_seen`.
- **Skill texts**: the existing check that commands named in shipped skills exist keeps passing; a test in `tests/test_skill_texts.py` asserts that `kankan-review` mentions `workflow.tests` and not running the full suite.
