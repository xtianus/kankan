# Live tests (real Trello, real agents)

The procedures for people (creating the board, the Trello app, key and token, taking part in the agents run) are in [developer manual §3](../docs/developer-manual.md#3-live-trello-test-board).

## Live Trello tests (`-m trello_live`)

- The `live_board` fixture (`tests/live/conftest.py`) holds an exclusive `flock` on `<tmp>/kankan-live-board-<board>.lock` for the whole test and its cleanup, so the tests on the shared board are serialized across xdist workers and concurrent runs; without it, board-wide comment reads (M7 pages, newest action, the board reader's completeness point) see other tests' comments, and 9 parallel writers hit Trello's 429. Tests on their own disposable board use `live_client` and take no lock.
- Live Trello tests (`-m trello_live`) need `~/.config/kankan/test.properties` or `KANKAN_TEST_BOARD_URL` + `KANKAN_TEST_CREDENTIALS`, and a board whose description contains `kankan-test-board`.
- The test board belongs to the user's account and workspace and kankan's bot account is invited as a normal member, as in real use; the Trello app, its API key and the token all belong to the bot account.
- `tests/live/conftest.py` checks the marker before any write and stops the run with `pytest.exit(..., returncode=3)` when it is missing.
- Tests run with an isolated `HOME`; `tests/conftest.py` sets `KANKAN_REAL_HOME` so the default `~/.config/kankan/test.properties` is read from the real home directory.
- Each run names its lists, cards and labels with the prefix `kt-<timestamp>-<random>` and at the end deletes the cards and labels and removes the lists through `purge_lists` (`tests/live/e2e_support.py`). `python -m tests.live.cleanup` deletes `kt-`/`ke-` cards and `kt-` labels, removes `kt-` lists (open or archived) the same way and removes any kankan registry block; it refuses a board without the marker.
- Trello's REST API has no call that deletes a list (the web UI can delete an archived one), and archived lists count toward the board's limit of 3000 lists: when it is reached, `POST /1/lists` answers `403 BOARD_TOO_MANY_LISTS`, which `TrelloClient` reports as refused credentials (it maps every 401/403 so). `purge_lists` moves the lists (`PUT /1/lists/{id}/idBoard`) to a new board named `kankan purge board` and deletes that board. The board is created without `idOrganization`, so it lands in the bot account's own workspace: the bot is not a member of the user's workspace (`unauthorized organization`), whose free plan also limits it to 10 boards.

## Live agents run

- `python -m tests.live.agents_e2e` is a manual live run with real Claude Code and Codex agents on the test board ([developer manual §3.5](../docs/developer-manual.md#35-live-run-with-real-agents)); it is never collected by pytest. Its helpers (`tests/live/e2e_support.py`) are tested in `tests/test_e2e_support.py`.
- Codex runs its commands with the login `PATH`, so the runner links `~/.local/bin/kankan` to the checkout's `.venv/bin/kankan` for the run and removes the link at the end (`--keep` leaves it while the agents run; `--clean-only` removes it later); it stops when `~/.local/bin/kankan` is another installation. While the link exists, every agent on every project runs the checkout as it is.
- Its cards are named `ke-<timestamp>-<random> <title>`; its run directory is `<temp>/kankan-e2e-<run-id>/`. `--clean` (or `--clean-only`) first kills and removes what earlier runs left: the runner's phase instance, hidden and dispatcher tmux sessions, `ke-`/`kt-` cards, the registry block and `kankan-e2e-ke-*` run directories. On failure, timeout or Ctrl-C it saves pane captures, `log.jsonl` and `kankan status` in `<run dir>/diagnostics/`.

- The [manual release checklist](../docs/developer-manual.md#35-live-run-with-real-agents) adds normalization, action filters, checklist capacity, model/effort checks and migration list placement.

## Publishing

- Before publishing the repository, check that no test fixture holds real board URLs or tokens: `git grep -nE 'trello.com/b/|[0-9a-f]{64}'`.
