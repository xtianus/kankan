# Fast purge of live-test lists implementation plan

Implement the approved [functional specification](../aispecs/test-list-purge_spec_functional.md) using the [technical specification](../aispecs/test-list-purge_spec_technical.md). Checked against integration commit `7b2f82b`, including the later live-list-purge recovery and safety checks. Commit the implementation after the checks below.

## 1. Add opt-in request backoff

- In `kankan/trello.py`, add the purge request scope, combine its deadline with the existing `_RateBucket` admission check, and propagate structured 429 information through `_Transient` and `_request`. Keep first admissions and retry admissions distinct as specified in [test-list purge T§2](../aispecs/test-list-purge_spec_technical.md#2-request-admission-and-retries).
- Extend `tests/test_trello.py` with deterministic tests for both gates, retry hints, concurrent cooldown extension, final-attempt publication, retry deadlines and isolation after the scope exits. Run `.venv/bin/python -m pytest -q tests/test_trello.py`.

## 2. Run the existing purge through bounded workers

- In `tests/live/e2e_support.py`, open the request scope for the entire purge. Replace the serial move loop with a bounded worker queue, remove the fixed pause, merge worker-local results on the caller thread and join workers before verifying and deleting the purge board. Keep the existing source and destination inventory checks, move confirmation and maintenance recovery.
- Extend `tests/test_e2e_support.py` with lifecycle, failure and cancellation checks from [test-list purge T§4](../aispecs/test-list-purge_spec_technical.md#4-verification). Run `.venv/bin/python -m pytest -q tests/test_e2e_support.py`. Add the opt-in check `test_purge_lists_throughput` to the same file and run it with `KANKAN_TEST_PURGE_THROUGHPUT=1 .venv/bin/python -m pytest -q -s tests/test_e2e_support.py::test_purge_lists_throughput`. Record the observed move count and measurement interval in the handoff.
- Give offline tests a separate request bucket in `tests/conftest.py` and remove redundant overrides from the live probes. Report the destination ID and any unresolved list IDs before propagating an interruption with unconfirmed deletion. Verify the live fixture and maintenance command against fake Trello.

## 3. Update the documentation and run verification

- In `docs/developer-manual.md` §3.4, describe concurrent removal, rate-limit backoff and the existing recovery behavior. In `aispecs/kanban_requirements.md`, update G5/G6 and B9 to describe the shared request window and concurrent list moves with throttling feedback using the existing endpoint set. Update `aiknowledge/live-tests.md` with the purge lifecycle and `aiknowledge/trello.md` with the opt-in cooldown and retry hints.
- Remove the implementation-status marker from both new specifications and increment `kankan/VERSION` in the same commit as the changes to the installed client.
- Run `.venv/bin/mypy` and the implementation task's configured test suite. For the full suite use `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal`. The throughput check uses the local stub so it can reproduce the load and latency without filling the live board.

## Affected files

- aiknowledge/live-tests.md
- aiknowledge/trello.md
- aiplans/test-list-purge_plan.md
- aispecs/kanban_requirements.md
- aispecs/test-list-purge_spec_functional.md
- aispecs/test-list-purge_spec_technical.md
- docs/developer-manual.md
- kankan/VERSION
- kankan/trello.py
- tests/conftest.py
- tests/live/conftest.py
- tests/live/e2e_support.py
- tests/live/test_destroy_live.py
- tests/test_e2e_support.py
- tests/test_trello.py
