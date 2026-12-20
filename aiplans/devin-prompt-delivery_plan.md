# Devin prompt delivery implementation plan

Implement [the functional specification](../aispecs/devin-prompt-delivery_spec_functional.md) and [the technical specification](../aispecs/devin-prompt-delivery_spec_technical.md).

1. Add the Devin composer reader in `kankan/adapters.py`. Add representative fixtures and focused adapter tests for filled and empty composers, transcript lookalikes and incomplete captures.
2. Integrate the reader into the task-start delivery retry in `kankan/launcher.py`. Reuse the tmux submit-key path and the existing delivery journal. Keep the attempt deadline on the queued write, and update `kankan/screenwatch.py` so a recognized pending draft opens no blocked-screen episode. Update the manual recovery copy in `kankan/messages.py`. Extend the launcher fakes, delivery tests and screen watch tests for the retry, guards, second failure, error-label reset and manual recovery.
3. Run focused adapter, launcher delivery and unrecognized-screen tests, then mypy and the full suite from the worktree's own environment per the [developer manual](../docs/developer-manual.md#1-setup-and-tests). With an available free model, verify Devin in a disposable session. Remove the implementation markers from both specs and increment `kankan/VERSION` in the implementation commit.

## Affected files

- aispecs/devin-prompt-delivery_spec_functional.md
- aispecs/devin-prompt-delivery_spec_technical.md
- kankan/VERSION
- kankan/adapters.py
- kankan/launcher.py
- kankan/messages.py
- kankan/screenwatch.py
- tests/fixtures/screens/*devin*
- tests/launcher_fakes.py
- tests/test_adapters_v2.py
- tests/test_launcher_delivery.py
- tests/test_unrecognized_screen.py
