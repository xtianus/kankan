# Live test list purge implementation plan

Implements the [functional specification](../aispecs/live-list-purge_spec_functional.md) and [technical specification](../aispecs/live-list-purge_spec_technical.md) on top of q4h57Kj8, verified against integration branch `kankan-agents` at `84eeb5b`. Reuse the raw B3 read (`board_payload`) to validate inventories before making cleanup decisions, and handle the existing C10 full-page status via the per-list fallback. Changes are confined to test tooling and documentation.

## 1. Verify Trello reads on a disposable board

Extend `tests/live/test_destroy_live.py` using its disposable-board helper and the `live_client` fixture. Check that the member or single-board read returns the creator and description, validate the all-cards list filter using open and archived cards on an archived list, and check that open and archived lists move and disappear with the purge board. Each live attempt uses its own source and requires no shared-board lock. Record any Trello refusal and apply the conservative fallback from T§2 or T§4 before relying on the read.

## 2. Inventory, marker and lock

Extract the existing same-host lock into the shared support module and use it in the fixture and both maintenance entry points. Verify the marker while holding the lock. Add validated open and archived inventories and select candidates as described in T§2. Collect card and label deletion failures through the existing transport. Keep the open live-agent merge-request recognition and registry cleanup.

Files include `tests/live/e2e_support.py`, `tests/live/conftest.py`, `tests/live/cleanup.py` and `tests/live/agents_e2e.py`. Extend `tests/test_e2e_support.py` for marker refusal, scope and ownership, failed tests and card or label deletion, incomplete inventory, archived test cards and foreign cards. Exercise both entry points and two acquisitions of the same host lock.

## 3. Purge and recovery

Add the fake's member-board route, creator and admin membership metadata for boards created through the API, per-list card filters, and configurable small capacity limits. Use the existing late-success fault for applied requests with lost replies and a synchronization barrier for overlap. Implement the owned destination lifecycle and recovery inventory from T§3–§4 in `tests/live/e2e_support.py`. Pass the result through the fixture and both maintenance entry points. Land the endpoint changes in steps 1–3 together with the corresponding revisions to `aispecs/kanban_requirements.md`. Cover the create description and default workspace, maintenance board discovery and its creator check, per-list all-cards and archived-card inventory reads, the single-card ownership check, the move confirmation read and the deletion 404 rule. Document the probe's verified behavior.

Extend `tests/fakes/fake_trello.py` and `tests/test_e2e_support.py` to cover overlapping purges, open and archived lists, creation rejection and response loss, partial completion, restart with no source candidates, workspace exhaustion, list capacity, contaminated destinations and legacy or cross-source boards. Check incomplete teardown and nonzero maintenance exits, including `--clean` stopping before a new live-agent run.

## 4. Verify and document

After code changes, refresh the card's test policy. Run focused or full offline tests as authorized. Run the separate disposable-board probe when the test policy and credentials permit it. Update [developer manual §3.4](../docs/developer-manual.md#34-run-and-clean-up), [§3.5](../docs/developer-manual.md#35-live-run-with-real-agents) and `aiknowledge/live-tests.md` with the normal teardown, maintenance window, retry and diagnostic behavior. Remove the proposal title marks from the functional and technical specifications once the behavior is implemented.

## Affected files

- aispecs/live-list-purge_spec_functional.md
- aispecs/live-list-purge_spec_technical.md
- aispecs/kanban_requirements.md
- docs/developer-manual.md
- aiknowledge/live-tests.md
- tests/live/e2e_support.py
- tests/live/conftest.py
- tests/live/cleanup.py
- tests/live/agents_e2e.py
- tests/live/test_destroy_live.py
- tests/fakes/fake_trello.py
- tests/test_e2e_support.py
