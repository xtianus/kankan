# False usage-limit stalls — implementation plan

Use [false-usage-limits F](../aispecs/false-usage-limits_spec_functional.md) and [false-usage-limits T](../aispecs/false-usage-limits_spec_technical.md).

## 1. Tighten the shipped adapter patterns

Add the sanitized Devin incident fixture and extend the table-driven screen and partner cases in `tests/test_adapters_v2.py`. Add model probe cases in `tests/test_model_check_limits.py` and preserve the observed monthly probe test. Confirm the wrapped reference reproduces the failure with the old defaults. Apply the default pattern and prefix changes in `kankan/adapters_default.json`. Run the two focused files, including all screen fixtures and the existing reset and custom override cases.

## 2. Recover cardless launchers

Extend `tests/test_limits.py` to exercise closeout from a real completion signal and legacy recovery using a screen or stub that still yields a limit after step 1. Check the published idle state and dispatcher availability across phases. Extend the reassignment tests to assert that a taskless poll preserves the retirement marker until resumption. Use [technical §2](../aispecs/false-usage-limits_spec_technical.md#2-separate-cardless-recovery-from-held-card-and-retirement-tracking) to update the launcher. Run `tests/test_limits.py` and `tests/test_limit_reassign.py` together to check ordinary resumption, accepted operations and retirement.

## 3. Record the implemented behavior and verify

Remove the implementation markers from the two specifications and cross-link them from the affected agents, limit-detection and strong-weak specification sections. Record the observed Devin false positive and the limits of the quota evidence in `docs/adapter-notes.md`, including how explicit overrides copied from the old defaults can retain the bare wording. Increment `kankan/VERSION`. Use the worktree environment described in [developer manual §1](../docs/developer-manual.md#1-setup-and-tests), run `.venv/bin/mypy`, and run the full parallel pytest command from that section.

## Affected files

- `aispecs/false-usage-limits_spec_functional.md`
- `aispecs/false-usage-limits_spec_technical.md`
- `aispecs/limit-detection_spec_functional.md`
- `aispecs/limit-detection_spec_technical.md`
- `aispecs/strong-weak_spec_functional.md`
- `aispecs/workflowagents_spec_functional.md`
- `aispecs/workflowagents_spec_technical.md`
- `docs/adapter-notes.md`
- `kankan/VERSION`
- `kankan/adapters_default.json`
- `kankan/launcher.py`
- `tests/fixtures/screens/ready__devin_prose_mentions_limit.txt`
- `tests/test_adapters_v2.py`
- `tests/test_limit_reassign.py`
- `tests/test_limits.py`
- `tests/test_model_check_limits.py`
