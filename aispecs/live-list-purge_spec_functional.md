# Live test list purge (not implemented)

## 1. Scope

This extends cleanup for the [shared live Trello test board](../docs/developer-manual.md#34-run-and-clean-up) and supplements [workflow T§21, live tests](v0.2/workflow_spec_technical.md#21-test-strategy) and [Kanban requirements B9](kanban_requirements.md#3-boards). Archived lists still use the board's list capacity. Cleanup must free that capacity for subsequent tests.

## 2. Automatic cleanup

When a live test finishes, whether it passed or failed, cleanup automatically removes every list it created on the shared test board, including any it archived. The lists leave the shared board through a temporary Trello board named `kankan purge board`, which is deleted when the purge finishes. The authenticated kankan test account creates the purge board in its own workspace, using the workspace Trello assigns to boards created by that account without a workspace selection. The description identifies the source test board, explains that this board temporarily holds lists removed from it and asks users to leave deletion to kankan.

Concurrent test instances may each be cleaning up. Each instance must be able to finish its own purge without another instance deleting the destination it is still filling. Automatic cleanup acts only on lists created by the finishing test. It preserves any list holding an open or archived card that the test did not create and reports why the list was kept. When card ownership cannot be established, the list stays and cleanup reports the incomplete result.

## 3. Recovery and reporting

After an interrupted test or purge, the existing live-test cleanup command (`python -m tests.live.cleanup`) finishes removing eligible `kt-` lists, whether open or archived. The live-agent runner's explicit `--clean` and `--clean-only` modes offer the same board-wide recovery. These are maintenance operations. The operator must stop live tests and other cleanup operations for the affected board on every machine and keep them stopped until recovery finishes. The commands retain the test-board marker check. Running board-wide recovery alongside tests can remove their test data.

During that maintenance window, recovery removes abandoned purge boards that kankan can positively identify as its own and associate with the selected test board. It removes those boards before requesting new ones so they free workspace capacity. A shared board already at its list limit can be recovered. Any other board that shares the purge name stays in place. Recovery reports those candidates for manual inspection, including any legacy purge boards that lack identifying information.

Recognizable test cards, including archived test cards, are eligible for removal during recovery. A `kt-` list that holds any other card stays, and recovery reports why. If recovery cannot establish that the list is free of unrelated cards, it keeps the list and reports the incomplete result.

If Trello refuses to create the purge board, eligible lists stay on the test board for recovery. A refused move leaves the affected list eligible for recovery. A refused deletion leaves the purge board eligible for recovery. An unconfirmed result is reported as incomplete. Pytest reports incomplete automatic cleanup as a teardown error with directions to the cleanup command. An incomplete maintenance purge reports what could not be finished and exits with a nonzero status so it can be retried after the problem is resolved.

## 4. Acceptance tests

1. A passing live test and a failing one both reach teardown. Their eligible lists are absent from the shared test board and their temporary purge boards are gone.
2. One purge pauses while filling its board. Another purge finishes, then the first resumes. Both complete and each removes its own lists.
3. One run stops before cleanup and another stops partway through moving lists. With all operations for the shared board stopped, the cleanup command removes the eligible open and archived test lists left on the shared board and the abandoned purge board. Repeating the command succeeds with no further purging to do.
4. The shared test board is out of list capacity and the account's workspace is full because of identifiable abandoned purge boards. Recovery frees workspace capacity first and then enough list capacity to create a new list on the shared board.
5. The shared board contains a test list with an unrelated open card, a test list with an unrelated archived card and a test list with only an archived test card. Cleanup preserves the first two lists and purges the third. A test list whose cards cannot be fully examined stays and is reported. Boards that merely share the purge name stay.
6. A purge board is visible during cleanup. The authenticated kankan test account created it in its own workspace and its description identifies the source board, explains its use and asks users to leave deletion to kankan.
7. Trello refuses or fails to confirm a board creation, list move or board deletion. Cleanup reports the incomplete outcome. Once Trello accepts the operation again and active work has stopped, recovery finishes it.
