# Board reads implementation plan

Implements [board-reads F](../aispecs/board-reads_spec_functional.md) and [board-reads T](../aispecs/board-reads_spec_technical.md). Each step lists its tests and files. Write each step's tests first, then the code. The installed program changes, so increment `kankan/VERSION` from 0.2.22 to 0.2.23 in the implementing commit, and once more in each later commit that changes the installed program. Revise `aispecs/kanban_requirements.md` in the same commit as the Trello requests (T§8).

## 1. Live checks of the new request parameters

Add the three checks of T§9.4 to `tests/live/test_trello_live.py`:

- the card read with full fields and nested comments;
- the board read's members variant against B6;
- the comment read with `limit=1000` and `before`.

Run them on the live test board as the [developer manual §3](../docs/developer-manual.md) describes, and record what they observe in `aiknowledge/trello.md`.

- **A refusal:** if Trello refuses a combination, make that fallback (T§2.2 or T§5.1) the normal path in the later steps, and note the change on the card with `kankan note`.
- **The live board unreachable** in the implementation session: note that on the card, implement every step with the fallbacks, and leave the live run to the release check.

## 2. Fake board

Extend `tests/fakes/fake_trello.py` as T§9.1 describes:

- the board read's `memberships*` parameters and the `board_memberships` mode;
- `idMembers` in `card_fields`, which the existing `fields` handling may already cover (check it);
- `actions_limit` up to 1000 on the card read, together with the full fields;
- repeated comment dates, and `before` on the per-card comment actions.

Tests: the fake's own cases in `tests/test_fake_trello_actions.py`.

## 3. Client requests

In `kankan/trello.py`:

- `read_card(..., comments=False)` with `_CARD_WITH_COMMENTS_PARAMS` and the answer table (T§2.1, T§2.2);
- `_board_read(..., members=False)` and `read_board(..., members=...)` with the members variant and its retry (T§5.1);
- `_comment_pages` paging by 1000, with the boundary rule and the no-progress error (T§4);
- remove `card_with_comments`, `_NESTED_COMMENT_PARAMS` and the `_nested_comments` flag.

The client reports a refusal in its return value (for example a `refused` attribute on `Read`) and keeps no capability state.

Tests in `tests/test_trello.py`:

- the parameters sent with and without the opt-in arguments;
- that the recovery reads and `board_payload` keep today's parameters;
- the answer tables;
- the paging boundary with ties.

## 4. Capabilities, two units from one card read, and `card_thread`

In `kankan/boardreader.py`:

- the capability file of T§7;
- the new `_store_all`, beside the existing `_store`, with the mark check of in-memory data (T§2.4);
- fetch locks chosen by the request sent (T§2.4);
- the split of a card response into the card and thread units (T§2.3), used by `_card_read`, `card`, `_card_by_short` and `thread`;
- the continuation for 1000 comments or more (T§2.5);
- `card_thread` with its fallback paths (T§3);
- remove `card_with_comments`.

Switch the callers `agentcmds.task_data`, `qa.first`, `qa.pending_inputs` and `alerts`. Drop `card_with_comments` from `tests/test_static_reads.py`.

Tests in `tests/test_boardreader_reads.py`, `tests/test_boardreader_core.py` and `tests/test_boardreader_procs.py`, covering the corresponding rows of T§9.2 and T§9.3:

- F§4 tests 1, 2, 3, 5, 6, 8 and 9;
- the capability file across processes;
- the lock cases.

Then update `tests/test_alerts.py`, `tests/test_agentcmds.py` and `tests/test_question_cards.py` where they count or fake reads, and add the command test with the capability refused.

## 5. The board read: members and the board view

In `kankan/boardreader.py`:

- `_fetch_board` with the members variant, storing the members unit (T§5.2);
- `members` through the board read, treating a board unit stored before this change as a miss (T§5.3);
- `BOARD_PATCH_MAX = 0` (T§5.4).

Tests in `tests/test_boardreader_view.py` and `tests/test_boardreader_core.py`:

- F§4 test 4 (two stale cards in one board request, and one stale card);
- test 7;
- a board unit stored before this change;
- the capability refused;
- members and board misses from two processes.

`tests/test_trello_v02.py` counts no read the change affects. `notify.answers` reads the roster live when a comment's author is not in the kept one, since every board read now refreshes it (`tests/test_notify.py`). The doubles of `TrelloClient.read_card` in `tests/test_eligibility.py` and `tests/test_migrate.py` take the new `comments` argument.

## 6. The comment log and `new_comments`

In `kankan/boardreader.py`:

- `_refresh_log` starts with a full page, with the pruning rule (T§6.1);
- `new_comments` outside the log or with the log unsupported, with the completeness point rule (T§6.3).

Tests in `tests/test_boardreader_log.py`:

- log starts on boards with 0, 10 and 1200 comments, and across the one-day cutoff;
- F§4 test 10;
- a card outside the log, served by one card read that fills the thread unit;
- a thread older than the log, and a reply between two polls delivered exactly once;
- the unsupported log.

## 7. Requirements, knowledge base and checks

- `aispecs/kanban_requirements.md`: B3, B6, C1, M2 and M7 as T§8 lists.
- `aiknowledge/trello.md`: the live observations of step 1.
- `aiknowledge/alerts.md`: the alerts read the card and its comments through `card_thread`.
- `aiknowledge/architecture.md`: one line on the units each read fills, and on `board-capabilities.json`.
- `kankan/VERSION`: increment it.
- Specification markers: remove "(not implemented)" from both board-reads specifications.

Run `.venv/bin/mypy` (exit 0). Then run the tests the card's workflow policy asks for: `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal` for the full suite.

## Affected files

- aiknowledge/alerts.md
- aiknowledge/architecture.md
- aiknowledge/trello.md
- aispecs/board-reads_spec_functional.md
- aispecs/board-reads_spec_technical.md
- aispecs/kanban_requirements.md
- kankan/VERSION
- kankan/agentcmds.py
- kankan/alerts.py
- kankan/boardreader.py
- kankan/notify.py
- kankan/qa.py
- kankan/trello.py
- tests/fakes/fake_trello.py
- tests/live/test_trello_live.py
- tests/test_agentcmds.py
- tests/test_alerts.py
- tests/test_boardreader_core.py
- tests/test_boardreader_log.py
- tests/test_boardreader_procs.py
- tests/test_boardreader_reads.py
- tests/test_boardreader_view.py
- tests/test_eligibility.py
- tests/test_fake_trello_actions.py
- tests/test_migrate.py
- tests/test_notify.py
- tests/test_question_cards.py
- tests/test_static_reads.py
- tests/test_trello.py
