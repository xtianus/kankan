# Fast purge of live-test lists (not implemented)

## 1. Scope

This specification extends list removal in [developer manual §3.4](../docs/developer-manual.md#34-run-and-clean-up) and applies the shared-token rate limit described in [operations F§2.2](v0.2/workflowops_spec_functional.md#22-credentials). It covers automatic cleanup after a live test and manual cleanup of leftovers on the dedicated test board.

## 2. Purge behaviour

- Cleanup removes eligible lists concurrently, including archived lists. A busy purge uses the available budget within the ceiling of 90 requests per 10 seconds per process. Other processes sharing the credentials can cause Trello to rate-limit the purge even when it respects this ceiling. See [workflow T§2](v0.2/workflow_spec_technical.md#2-trello-access) and [Trello API rate limits](https://developer.atlassian.com/cloud/trello/guides/rest-api/rate-limits/).
- When Trello reports rate limiting (HTTP 429), the purge pauses new requests, including retries, for Trello's requested delay or a backoff delay when Trello supplies none. An operation stops retrying when its retry allowance runs out. Requests for the archive fallback also wait for any active backoff to end.
- Manual cleanup requires the test-board marker and keeps `kt-` lists that hold cards left on the board, whether those cards are open or archived. Automatic cleanup targets the lists created by the test.
- When there are eligible lists, cleanup makes a single attempt to create a temporary purge board. If creation fails, it attempts to archive every eligible list. If an individual move fails, it attempts to archive that list and continues with the remaining lists.
- Cleanup deletes the temporary board after pending list operations finish. On a graceful cancellation, cleanup stops starting new list operations, lets those already in progress settle and then attempts to delete the temporary board.
- The manual cleanup summary counts a list as removed after it has moved and the temporary board has been deleted. If deletion fails, manual cleanup reports the Trello error instead of a successful removal summary.

## 3. Acceptance criteria

- With a sustained backlog, successful moves taking 1.5 seconds each and the full request budget available, the purge averages at least eight moves per second over one minute of steady operation. That rate puts the list moves for roughly 3,000 eligible lists at about six minutes, before other cleanup work.
- Requests, including retries, stay within the process ceiling. If Trello returns a 429 with work pending, the next purge request waits for the backoff delay to expire.
- A failed move triggers the archive fallback for the affected list. Other eligible lists can still be removed and the summary reflects the partial result. The temporary board is deleted after the last in-flight operation finishes.
