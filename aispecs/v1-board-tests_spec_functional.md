# Removing version-1 board tests — functional specification (not implemented)

[Card AUYuCYX9](https://trello.com/c/AUYuCYX9/249-%F0%9F%91%B7-remove-v1-board-tests). Changes [operations F§10](workflowops_spec_functional.md#10-acceptance-tests) (tests 3, 9 and 25) and the live release checklist in the [developer manual](../docs/developer-manual.md#35-live-run-with-real-agents).

## 1. Goal and scope

Nobody uses a version-1 Trello board, so maintaining tests for version-1 boards adds suite time and maintenance cost with no benefit. All automated tests and test-only fixtures dedicated to version-1 boards (and older board versions below version 2) or version-1 project configurations are removed from the test suite, and the manual version-1 migration check is removed from the live release checklist in the developer manual.

Specifically, the following test coverage is removed:

- Tests of `kankan migrate` upgrading a version-1 board or clone to version 2, including migration interruption, recovery, refusals (including its own version-3 refusal), setting-card conversion, blocked-card conversion, Q&A handoff migration, list-prefix carry-over and re-authentication of a version-1 binding.
- Tests of running commands (`up`, `start`, `status`, `stop`, `doctor`, `destroy`, `init`, `adapter check`, dispatcher, agent commands, `autostart` and other non-exempt or administration commands) specifically against a version-1 board, a board with an older version below version 2 (such as version 0) or without a `board-version` field, or a clone with a version-1 project configuration (including one without a recorded configuration version).
- Tests of reading or validating a version-1 project configuration, version-1 seat lists, version-1 seat locks or version-1 board fixtures.
- The manual live release checklist item for migrating a disposable version-1 board and checking list placement (its trailing check of rerunning `init` to verify existing list positions stay put is already covered by automated version-2 `init` tests under [operations F§10](workflowops_spec_functional.md#10-acceptance-tests) test 1).

## 2. Coverage kept intact

Removing version-1 board tests must not weaken coverage of current version-2 behaviour or of general board-version protection. The following coverage remains in the test suite:

- **Newer and invalid board versions:** refusing a board or project configuration of a newer version (such as version 3 or higher) with the upgrade message, refusing a malformed `board-version` or an invalid configuration version, and refusing a board bound to another clone or missing its registry block.
- **CLI board-version gate:** verifying that exempt commands run outside any project without opening one, that exempt commands, `kankan --version` and `kankan --help` succeed inside a project whose board is of a newer version (such as version 3), that non-exempt commands (including `kankan adapter check` on an instance name or a directory with an instance's name) are refused on a newer board version, that removed commands report their replacement before the board-version check, and that `kankan init` checks the board itself.
- **Offline screen classification:** verifying that `kankan adapter check` on a saved screen file runs offline without contacting Trello, requires `--harness` and honours project adapter overrides (exercised without a version-1 board).
- **Read-only checks on another board version:** verifying that `kankan status` reports a newer board version and that `kankan doctor` writes nothing when the board is of a newer version.
- **Dispatcher version-mismatch handling:** verifying that a newer project configuration version causes the dispatcher to exit fatally without being restarted by the supervisor, and that a newer board version stops the dispatcher fatally and posts an alert.
- **Non-board compatibility tests:** tests that do not involve a version-1 board or version-1 project configuration remain untouched, including cleanup of older local cache directories, upgrading legacy skill directory links, rejecting legacy adapter model lists, fake-agent legacy-seat fallback checks, checking stray seat files or refs in a version-2 clone during `destroy`, and generic Git ref-store behaviour.

## 3. Changes to existing acceptance tests

In [operations F§10](workflowops_spec_functional.md#10-acceptance-tests):

- **Test 3** (version-1 board refusal, status, stop and migration) keeps its number as a retired entry (so tests 4–25 are not renumbered) and requires neither automated test coverage nor a live release check.
- **Test 9** (`kankan --version` outside any project and on a version-1 board) drops the version-1 board clause and verifies `kankan --version` outside any project and, newly, on a board of a newer version.
- **Test 20** keeps its specification text unchanged; its automated test for offline `kankan adapter check` on a saved screen stops using a version-1 board and runs on a version-2 project or offline clone instead.
- **Test 25** (list prefix) drops the clause verifying that `migrate` carries a version-1 list prefix over, while keeping all version-2 list-prefix checks (`init`, `doctor` and `destroy`).

The mapping of the numbered acceptance tests to automated tests is updated accordingly for tests 3, 9, 20 and 25.

## 4. Out of scope

- Removing runtime version-1 board support, `kankan migrate` or any other code from the installed kankan program.
- Raising the installed kankan version number, since the installed program and its packaging do not change.
- Removing non-board compatibility tests (local cache cleanup, skill-link upgrades, adapter catalog validation, fake-agent legacy-seat fallback, generic ref-store tests).

## 5. Acceptance tests

1. Running the full local test suite passes with zero failures, including the acceptance-index verification.
2. No automated test or test fixture creates, loads or asserts behaviour against a version-1 board (or any board version below 2) or a version-1 project configuration.
3. All retained version-protection and CLI-gate checks remain covered by passing automated tests: refusing newer (version 3) and malformed board or configuration versions, refusing a board bound to another clone or missing its registry block, exempt commands outside any project and on a newer board version, non-exempt commands (including `kankan adapter check` on an instance or directory) refused on a newer board version, `kankan --version` and `kankan --help` outside a project and on a newer board version, removed commands reporting their replacement before the version check, `kankan init` checking the board itself, offline `kankan adapter check` on a saved screen, `kankan status` reporting and `kankan doctor` writing nothing on a newer board version, and the dispatcher exiting fatally on a newer configuration version or newer board version (with an alert).
4. The live release checklist in the developer manual no longer contains the version-1 migration and list-placement item.
