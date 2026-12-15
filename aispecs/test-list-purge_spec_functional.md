# Fast purge of live-test lists

## 1. Scope

This specification extends list removal in [developer manual §3.4](../docs/developer-manual.md#34-run-and-clean-up) and applies the shared-token rate limit described in [operations F§2.2](v0.2/workflowops_spec_functional.md#22-credentials). It covers automatic cleanup after a live test and manual cleanup of leftovers on the dedicated test board.

## 2. Purge behaviour

- Cleanup removes eligible lists concurrently, including archived lists. A busy purge uses the available budget within the ceiling of 90 requests per 10 seconds per process. Other processes sharing the credentials can cause Trello to rate-limit the purge even when it respects this ceiling. See [workflow T§2](v0.2/workflow_spec_technical.md#2-trello-access) and [Trello API rate limits](https://developer.atlassian.com/cloud/trello/guides/rest-api/rate-limits/).
- When Trello reports rate limiting (HTTP 429), the purge pauses new requests, including retries, for Trello's requested delay or a backoff delay when Trello supplies none. An operation stops retrying when its retry allowance runs out.
- Candidate selection, ownership checks, move confirmation and maintenance recovery follow [live-list-purge F§§2–3](live-list-purge_spec_functional.md#2-automatic-cleanup). A failed creation or definite move refusal leaves the affected source lists eligible for recovery. An unconfirmed move leaves the marked destination for recovery.
- Cleanup verifies and deletes its temporary board after pending list operations finish. On graceful cancellation, cleanup stops starting new list operations, lets admitted requests settle, and attempts deletion only if it can verify the destination under the existing safety checks. If deletion is unconfirmed, cleanup reports the destination ID, any unresolved list IDs and the maintenance command before propagating the interruption.
- Cleanup counts lists as permanently removed after destination deletion is confirmed. Maintenance exits nonzero and the fixture reports a teardown error when cleanup is incomplete.

## 3. Acceptance criteria

- With a sustained backlog, successful moves taking 1.5 seconds each and the full request budget available, the purge averages at least eight moves per second over one minute of steady operation. That rate puts the list moves for roughly 3,000 eligible lists at about six minutes, before other cleanup work.
- Requests, including retries, stay within the process ceiling. If Trello returns a 429 with work pending, the next purge request waits for the backoff delay to expire.
- A definite move refusal leaves that list eligible for recovery and other moves can continue. Deletion follows worker shutdown and destination verification. An unresolved move or failed verification leaves the marked destination for maintenance.
