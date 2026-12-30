# Closed agy stream cleanup (not implemented)

## 1. Scope

Card [S3gmoNu8](https://trello.com/c/S3gmoNu8) stabilizes `test_closed_consumer_stops_the_stream_child`, the existing check of stream cleanup during multi-round Antigravity team review. This specifies the closed-consumer case for [agy-harness F§6](agy-harness_spec_functional.md#6-independent-review-team-review-partners-and-inspector) and its [acceptance tests in F§12](agy-harness_spec_functional.md#12-acceptance-tests).

Changes to the installed bridge require evidence of a defect in the bridge itself.

## 2. Acceptance

- When a running child emits output after the live-stream consumer closes its connection, the bridge asks the child to terminate and exits with an error.
- To pass, the test requires the child to be ready before it emits output, explicitly record that it observed SIGTERM, and be gone by the time the bridge exits. The bridge must exit with an error within the test deadline.
- Controlled verification confirms these results when SIGTERM arrives after the child flushes output and before it starts waiting, and when SIGTERM arrives after the child has begun waiting.
- The test passes in focused runs and in the regular parallel suite for either signal ordering.
