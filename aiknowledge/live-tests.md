# Live tests (real Trello, real agents)

The procedures for people (creating the board, the Trello app, key and token, taking part in the agents run) are in [developer manual §3](../docs/developer-manual.md#3-live-trello-test-board).

## Live Trello tests (`-m trello_live`)

- The `live_board` fixture (`tests/live/conftest.py`) holds an exclusive `flock` on `<tmp>/kankan-live-board-<board>.lock` for the whole test and its cleanup, so the tests on the shared board are serialized across xdist workers and concurrent runs; without it, board-wide comment reads (M7 pages, newest action, the board reader's completeness point) see other tests' comments, and 9 parallel writers hit Trello's 429. Tests on their own disposable board use `live_client` and take no lock.
- Live Trello tests (`-m trello_live`) need `~/.config/kankan/test.properties` or `KANKAN_TEST_BOARD_URL` + `KANKAN_TEST_CREDENTIALS`, and a board whose description contains `kankan-test-board`.
- The test board belongs to the user's account and workspace and kankan's bot account is invited as a normal member, as in real use; the Trello app, its API key and the token all belong to the bot account.
- `tests/live/conftest.py` checks the marker before any write and stops the run with `pytest.exit(..., returncode=3)` when it is missing.
- Tests run with an isolated `HOME`; `tests/conftest.py` sets `KANKAN_REAL_HOME` so the default `~/.config/kankan/test.properties` is read from the real home directory.
- Tests marked `trello_live` share the real 90-request window throughout the test and fixture teardown. Offline tests use a separate bucket.
- Fixture teardown removes recorded cards and labels and examines lists it recorded or can identify by its exact `kt-<timestamp>-<random>` prefix. A direct list read checks recorded IDs omitted by the board inventory. The all-cards read includes archived cards and must agree with the board's open card inventory before teardown moves that list. A list stays if it contains unrelated cards or the inventory is inconclusive. Pytest reports unresolved cleanup as a teardown error.
- Trello's REST API cannot delete a list, and archived lists count toward the 3000-list limit. Eligible lists move to a fresh `kankan purge board` in the bot account's default workspace, using `PUT /1/lists/{id}/idBoard`. A purge moves up to 24 lists concurrently and verifies the destination after workers finish. Normal teardown deletes only its returned destination ID after checking the moved list set and the absence of cards. The source board ID is in the destination description under `kankan-live-list-purge-v1:`.
- At the list limit, `POST /1/lists` returns HTTP 403 with `BOARD_TOO_MANY_LISTS`. The client reports `needs_action` with the list name and ways to free room.
- An interrupted purge whose destination deletion is unconfirmed reports the destination ID and any unresolved list IDs before propagating the interruption. The maintenance commands write to standard error and the fixture reports a pytest warning so the diagnostic survives pytest's output capture.
- `python -m tests.live.cleanup` and the live agent runner's cleanup modes take the fixture's lock without waiting. The operator provides a maintenance window across hosts. Recovery checks the member board inventory, exact name, authenticated creator, source marker and contents before deleting an abandoned destination. Unverifiable boards stay. Recovery handles archived cards using C10, falling back to per-list reads when C10 reports a full page. A fallback inventory must include and agree with the card records already returned for that list.

The disposable-board purge probe in `tests/live/test_destroy_live.py` has observed that the all-cards list filter returns both open and archived cards on an archived list. B3 and C10 return the respective open and archived inventories. An archived list and an open list both move to the purge board and disappear when it is deleted. Recovery can read the bot creator and the source marker for a board the bot created without selecting a workspace.

## Live agents run

- `python -m tests.live.agents_e2e` is a manual live run with real Claude Code and Codex agents on the test board ([developer manual §3.5](../docs/developer-manual.md#35-live-run-with-real-agents)); it is never collected by pytest. Its helpers (`tests/live/e2e_support.py`) are tested in `tests/test_e2e_support.py`.
- Codex runs its commands with the login `PATH`, so the runner links `~/.local/bin/kankan` to the checkout's `.venv/bin/kankan` for the run and removes the link at the end (`--keep` leaves it while the agents run; `--clean-only` removes it later); it stops when `~/.local/bin/kankan` is another installation. While the link exists, every agent on every project runs the checkout as it is.
- Its cards are named `ke-<timestamp>-<random> <title>`; its run directory is `<temp>/kankan-e2e-<run-id>/`. `--clean` (or `--clean-only`) first kills and removes what earlier runs left: the runner's phase instance, hidden and dispatcher tmux sessions, `ke-`/`kt-` cards, the registry block and `kankan-e2e-ke-*` run directories. On failure, timeout or Ctrl-C it saves pane captures, `log.jsonl` and `kankan status` in `<run dir>/diagnostics/`.

- The [manual release checklist](../docs/developer-manual.md#35-live-run-with-real-agents) adds normalization, action filters, checklist capacity, model/effort checks and migration list placement.
- A live test of member activity (such as the fast-poll window) treats the bot as a board member by patching `notify.input_members` to return the bot's ID, because only the bot's credentials are configured and kankan never counts its own account.

## Publishing

- Before publishing the repository, check that no test fixture holds real board URLs or tokens: `git grep -nE 'trello.com/b/|[0-9a-f]{64}'`.
