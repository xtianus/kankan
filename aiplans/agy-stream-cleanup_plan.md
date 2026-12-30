# Closed agy stream cleanup implementation plan

Follow [agy-stream-cleanup F§2](../aispecs/agy-stream-cleanup_spec_functional.md#2-acceptance) and [agy-stream-cleanup T§2–§3](../aispecs/agy-stream-cleanup_spec_technical.md#2-child-fixture-and-assertions).

1. In [`tests/test_agy_stream.py`](../tests/test_agy_stream.py), update `test_closed_consumer_stops_the_stream_child` to use the synchronous SIGTERM wait and to check readiness, observed SIGTERM, child exit and the bridge error independently. Keep the subprocess and closed consumer. Exercise the focused test from the worktree's own virtual environment, then run all of `tests/test_agy_stream.py`.
2. Verify both signal orderings with the controlled scratch procedure in T§3. Run the focused test 16 times in batches of four concurrent runs with separate temporary directories. Require every run to pass. Use `kankan suite submit` for the full suite when the card uses the suite warden. Otherwise run `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal`. If a run fails, use T§3 to diagnose the missing event before considering any production change. Update the plan and its affected files if that investigation establishes a runtime defect.
3. Mark both specifications implemented after the checks pass. Record the reproduction and verification results on card S3gmoNu8 and let the existing workflow run its integration verification.

## Integration branch check

Checked against `kankan-agents` at `e288d5e`. The bridge still terminates the child session on a broken pipe, and `procutil` provides the identity and pinned cleanup helpers in the technical specification. Run the final checks on the committed implementation after refreshing the test policy, delegating focused and scratch checks through the partner workflow.

## Affected files

- `tests/test_agy_stream.py`
- `aispecs/agy-stream-cleanup_spec_functional.md`
- `aispecs/agy-stream-cleanup_spec_technical.md`
