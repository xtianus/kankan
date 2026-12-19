# Devin analysis dispatch implementation plan

Use the [functional specification](../aispecs/devin-dispatch_spec_functional.md) and [technical specification](../aispecs/devin-dispatch_spec_technical.md).

## 1. Pin the incident on the implementation baseline

- The current integration branch, `kankan-agents` at `f85259c`, is an ancestor of the card branch and already contains the classifier and launcher recovery fix. In `tests/fixtures/screens/ready__devin_prose_mentions_limit.txt`, retain the wrapped Claude summary and ready composer and add the reported quota footer. Use the existing fixture classifier in `tests/test_adapters_v2.py`.
- Add the positive Devin diagnostic test in the same test module, with a single ready composer below the diagnostic. Run these cases and the Devin closeout and prompt-delivery cases in `tests/test_limits.py` from the worktree's own environment. The expected classifier and launcher behaviors are already present on this branch.

## 2. Report instance usage limits in dispatch

- Update `kankan/dispatcher.py` to retain the blocking instance when the instance-limit gate rejects a type. Return the specific waiting reason at the existing fallback, after the higher-priority reasons in technical §2. If another type passes the gates but has no room, keep the existing maximum-capacity reason. Keep the existing propagation from dispatcher state to text and JSON status.
- Extend `tests/test_choose_type.py` for restricted and unrestricted cards, alternate harnesses, ordinary working instances and precedence. In `tests/test_status.py`, use the fake board and two Devin instances to check a cycle's reason and both status views, then clear the block and verify dispatch to the available instance.
- Increment `kankan/VERSION` and remove “(not implemented)” from the feature specifications in the implementation commit. Run the package-wide mypy check and full parallel suite specified in the project instructions.

## 3. Verify with a real Devin on the test board

- Use the candidate executable on the test agents’ login PATH in an isolated test environment, with a disposable clone bound to the designated test board. Verify the board marker and candidate resolution before launching agents. Follow the [live setup and cleanup procedure](../docs/developer-manual.md#35-live-run-with-real-agents). Configure Devin analysis with room for at least two instances and verify the effective model and effort. Keep any unrelated cards out of the scratch run.
- Start a small Devin analysis task that waits for a clarification through kankan. While it waits, run a warm-up card to start a second Devin analysis instance and let it become idle. Answer the first card and have its final output contain the reported sentence about Claude. Use the saved terminal shape as a guide for wrapping the line and capture the resulting composer and quota footer. Record adapter classification and the first task's closure. Check that the summary instance does not hold a stale harness-wide limit and an available Devin instance can receive work.
- Put a second eligible card in Analysis and restrict it to Devin. Record its claim with the holder and configured model, and verify that the launcher delivered the task and Devin started analysis. Record redacted evidence in the implementation handoff, including candidate and harness versions and any environmental blocker. Clean up the scratch run.

## Affected files

- aispecs/devin-dispatch_spec_functional.md
- aispecs/devin-dispatch_spec_technical.md
- kankan/dispatcher.py
- kankan/VERSION
- tests/fixtures/screens/ready__devin_prose_mentions_limit.txt
- tests/test_adapters_v2.py
- tests/test_choose_type.py
- tests/test_status.py
