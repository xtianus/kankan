# Board reads implementation plan

Implements [board-reads F](../aispecs/board-reads_spec_functional.md) and [board-reads T](../aispecs/board-reads_spec_technical.md). Each step lists its tests and files. Write each step's tests first, then the code. The installed program changes, so increment `kankan/VERSION` from 0.2.22 to 0.2.23 in the implementing commit, and once more in each later commit that changes the installed program. Revise `aispecs/kanban_requirements.md` in the same commit as the Trello requests (T§7).

## 1. Live checks of the new request parameters

Add to `tests/live/test_trello_live.py` the three checks of T§8.4:

- the card read with full fields and nested comments;
- the board read with the nested memberships and `idMembers` among the card fields;
- the per-card comment read with `limit=1000` and `before=<date>`.

Run them on the live test board as the [developer manual §3](../docs/developer-manual.md) describes. Record what they observe in `aiknowledge/trello.md`. If Trello refuses a combination, make that fallback (T§2.2 or T§5.1) the normal path in steps 3 and 5, and note the change on the card with `kankan note`. If the live board cannot be reached in the implementation session, note it on the card. Implement every step with the fallbacks, and leave the live run to the release check.

## 2. Fake board

Extend `tests/fakes/fake_trello.py` as T§8.1 describes:

- the board read's `memberships*` parameters and the `board_memberships` mode;
- `idMembers` in `card_fields`, which the existing `fields` handling may already cover (check it);
- `actions_limit` up to 1000 on the card read together with the full fields;
- `before` on the per-card comment actions.

Tests: the fake's own cases in `tests/test_fake_trello_actions.py`.

## 3. The card read with its comments, and M2 at 1000

In `kankan/trello.py`:

- `_CARD_WITH_COMMENTS_PARAMS`, and `read_card` with the retry and the `_nested_comments` flag (T§2.1, T§2.2);
- `_comment_pages` paging by 1000, and a `before` argument for the continuation (T§4, T§2.5);
- remove `card_with_comments` and `_NESTED_COMMENT_PARAMS`.

Tests in `tests/test_trello.py`:

- the parameters sent;
- the refuse and ignore modes, with one extra request the first time and none later;
- a 400 short link with the flag unchanged;
- the page size.

## 4. Two units from one card read, and `card_thread`

In `kankan/boardreader.py`:

- `_store_all` (T§2.4);
- the split of a card response into the card and thread units (T§2.3), used by `_card_read`, `card`, `_card_by_short` and `thread`;
- the continuation for 1000 or more comments (T§2.5);
- `card_thread` (T§3);
- remove `card_with_comments`.

Switch the callers `agentcmds.task_data`, `qa.pending_inputs` and `alerts`, and drop `card_with_comments` from `tests/test_static_reads.py`.

Tests in `tests/test_boardreader_reads.py` and `tests/test_boardreader_procs.py`:

- the request counts of F§4 tests 1, 2, 3, 5 and 6;
- the mark cases of test 9;
- a stored card unit without `actions`.

Then update `tests/test_alerts.py`, `tests/test_agentcmds.py` and `tests/test_question_cards.py` where they count or fake reads.

## 5. The board read: memberships, card members and the board view

In `kankan/trello.py`, change `_board_read` and add the `_board_memberships` flag (T§5.1). In `kankan/boardreader.py`:

- `_fetch_board` storing the members unit (T§5.2);
- `members` through the board read (T§5.3);
- `BOARD_PATCH_MAX = 0` (T§5.4).

Tests in `tests/test_boardreader_view.py` and `tests/test_boardreader_core.py`:

- F§4 test 4 (two stale cards in one board request, and one stale card);
- test 7 (members after a fresh view, and a members miss);
- the board refuse and ignore modes.

Then update `tests/test_notify.py` and `tests/test_trello_v02.py` where they count reads.

## 6. The comment log start and `new_comments` outside the log

In `kankan/boardreader.py`:

- `_refresh_log` starts with a full page (T§6.1);
- `new_comments` serves the thread unit or reads `read_card` for a card outside the log or with the log unsupported (T§6.2).

Tests in `tests/test_boardreader_log.py`:

- log starts on boards with 0, 10 and 1200 comments;
- F§4 test 10;
- a card outside the log, served by one card read that also fills the thread unit;
- the unsupported log.

## 7. Requirements, knowledge base and checks

- `aispecs/kanban_requirements.md`: B3, B6, C1, M2 and M7 as T§7 lists.
- `aiknowledge/trello.md`: the live observations of step 1.
- `aiknowledge/architecture.md`: one line saying that a card read fills the card and thread units, and a board read fills the board and members units.
- `kankan/VERSION`: increment it.
- Specification markers: remove "(not implemented)" from both board-reads specifications.

Run `.venv/bin/mypy` (exit 0). Then run the tests the card's workflow policy asks for: `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal` for the full suite.

## Affected files

- aiknowledge/architecture.md
- aiknowledge/trello.md
- aispecs/board-reads_spec_functional.md
- aispecs/board-reads_spec_technical.md
- aispecs/kanban_requirements.md
- kankan/VERSION
- kankan/agentcmds.py
- kankan/alerts.py
- kankan/boardreader.py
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
- tests/test_fake_trello_actions.py
- tests/test_notify.py
- tests/test_question_cards.py
- tests/test_static_reads.py
- tests/test_trello.py
- tests/test_trello_v02.py
