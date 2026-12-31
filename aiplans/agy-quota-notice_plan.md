# Antigravity quota notice without a menu — implementation plan

Follow the [functional specification](../aispecs/agy-quota-notice_spec_functional.md) and [technical specification](../aispecs/agy-quota-notice_spec_technical.md). The integration branch already carries the warning prefix from the quota-dialog fix. The steps below cover the captured menu-free layout and the incident's inactivity regression.

1. **Capture and classify the incident screen.** Set up the worktree's own `.venv` if needed. Add the scrubbed fixture and the adapter cases for reset times, marker variants and anchoring, stale and fresh notices relative to a submitted prompt, quoted prose, and partner failure. Run `tests/test_adapters_v2.py`. Expect the cases to pass on the current defaults. To confirm the positive case detects the original failure, classify the fixture with the old whitespace-only prefix in an isolated diagnostic or temporary override and check that it falls through to `ready`. Keep the old prefix out of the committed files. [Developer manual §1](../docs/developer-manual.md#1-setup-and-tests)
2. **Cover the inactivity regression.** Add the agy implementation-launcher case to `tests/test_limits.py`. Run it through the real poll path on the captured screen long enough to cross the inactivity threshold. Check stalled state, the reset label, the reassignment offer and the absence of the inactivity error. Show the post-resume screen and check that the instance recovers and clears the label and offer. Run `tests/test_adapters_v2.py`, `tests/test_limits.py`, `tests/test_limit_reassign.py`, `tests/test_agy_board.py` and `tests/test_partners.py` together to exercise both quota layouts and the other adapter and partner paths.
3. **Record the observed layout and verify the branch.** Update the existing technical specifications and adapter notes as specified. Remove the `(not implemented)` markers from this card's specification pair once the coverage and documentation are in place. Run `.venv/bin/mypy`. For the full suite, use `kankan suite submit --json` and wait for its result when `workflow.suite_warden` is true. Otherwise run `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal`. The affected paths are tests and documentation, so this plan does not require a version increment.
4. **Record the affected host's current configuration.** Compare the installed CLI and the running launcher's build with the integration revision containing the prefix. Check `~/.config/kankan/agents.json` and the main checkout's `kankan.tune/agents.json` for an `agy.limit_line_prefix` override. Run `kankan adapter check <saved-screen> --harness agy --json` from the affected checkout and record `state` and `resume_at`. The analysis host's available CLI and override check are already recorded in the technical specification. Use any incident-time launcher record available to distinguish the build at failure from the build now installed.
5. **Confirm the deployed fix at the next quota stop.** After the host's normal release and deployment process puts the existing adapter fix in use, repeat the saved-screen check from the affected checkout. Expect `state` to be `limit` and `resume_at` to give the stated reset. At the next live quota stop, check `kankan status`, the card's `Resume` label and reassignment offer, and the absence of an inactivity error. After the quota resets, the operator can resume or recover the affected instance and check the result of its outstanding partner subtask before work continues. The live check depends on the next provider quota event.

## Affected files

- `aispecs/agy-quota-notice_spec_functional.md`
- `aispecs/agy-quota-notice_spec_technical.md`
- `aispecs/agy-harness_spec_technical.md`
- `aispecs/agy-quota-dialog_spec_technical.md`
- `aispecs/limit-detection_spec_technical.md`
- `docs/adapter-notes.md`
- `tests/fixtures/screens/limit__agy_quota_limit.txt`
- `tests/test_adapters_v2.py`
- `tests/test_limits.py`
