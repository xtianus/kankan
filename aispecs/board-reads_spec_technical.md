# kankan board reads: fewer requests, more cached data — technical specification (not implemented)

Implements [board-reads F](board-reads_spec_functional.md). Changes [operations T§6](v0.2/workflowops_spec_technical.md#6-board-reader) (board view, comments, members) and the Trello rows B3, B6, C1, M2 and M7 of [kanban_requirements](kanban_requirements.md). The cache units, send times, write marks, fetch locks and `REFETCH_LIMIT` of operations T§6 are kept unless this file says otherwise. Modules: `kankan/trello.py` (requests), `kankan/boardreader.py` (units), and the callers named below.

## 1. Rule for every cached read

Implements F§1. A method of `BoardReader` that stores its result chooses the Trello request that, in order:

1. answers the caller completely with the fewest requests;
2. among requests with the same count, fills the most cache units, or the most data of one unit.

Extra parameters are added only to requests whose results are stored. The reads of an unbound reader (`BoardReader.unbound`: `kankan init` and `kankan destroy`), `card_place`, `closed_cards`, `board_info` and the card history reads (`member_history`, `check_item_actions`, `list_move_actions`) stay unchanged. `card_creator` is already kept in the immutable unit and also stays unchanged. Reads inside the client's write recovery (`find()` closures, the reread of `move_card`) are out of scope (F§5).

## 2. The card read with its comments

Implements F§2.1 and F§2.5.

### 2.1 Request

`TrelloClient.read_card` sends C1 with the nested comments: the parameters of `_CARD_PARAMS` plus `actions=commentCard`, `actions_limit=1000`, `action_fields=idMemberCreator,data,date,type` and `action_memberCreator_fields=username` (one constant, `_CARD_WITH_COMMENTS_PARAMS`). The payload keeps `actions` (newest first, as observed in [aiknowledge/trello.md](../aiknowledge/trello.md)). Every other field and the 404/400 handling of `read_card` stay as they are.

### 2.2 Fallback

- The client remembers the refusal per instance in the existing `_nested_comments` flag, which `card_with_comments` uses today.
- A 400 answer to the nested request is retried once without the nested parameters. If the retry answers 200, the flag goes `False` and the retried result is returned. If the retry answers 400 as well, the existing short-link rule applies (`None` for a short link) and the flag is unchanged.
- A 200 answer without an `actions` list also sets the flag `False`. Its card is used, and it counts as a read without comments.
- While the flag is `False`, `read_card` sends plain C1. Comments then come from M2 (§4).

### 2.3 Units filled

`BoardReader` splits a card response into two units with the same send time and response date:

- **The card unit:** the payload without `actions`, so its format stays as it is.
- **The thread unit:** the comment actions sorted by `comment_order` (oldest first, as M2 stores them). It is filled only when the response has an `actions` list with fewer than 1000 entries, so the thread is known to be complete.

A response of exactly 1000 comment actions fills only the card unit. Its comments are passed in memory to §2.5 and never stored as a thread.

### 2.4 Storing two units

- `_store_all(reads)` stores several `(key, Read)` pairs under one acquisition of the store lock. It applies to each pair the existing mark check and the newest-wins rule, and returns the keys their marks rejected.
- The unit the caller asked for decides a refetch. If its key is rejected, the read is fetched again as in operations T§6, up to `REFETCH_LIMIT`. If a key the caller did not ask for is rejected, that unit is simply not stored.
- `card_thread` (§3) asks for both units, so either rejection causes a refetch.
- Every fetch that sends `read_card` takes the cards fetch lock (`board-cards.fetch.lock`) only, also when it fills the thread unit. A process never holds two fetch locks. The threads fetch lock (`board-threads.fetch.lock`) is taken only for an M2 read (§4).

### 2.5 Threads of 1000 comments or more

- When `read_card` returned 1000 comment actions and the caller needs the whole thread, the reader continues with M2: `GET /1/cards/{id}/actions?filter=commentCard&before=<oldest nested date>&limit=1000`, paged as `_comment_pages` does.
- The nested comments and the pages are merged and deduplicated by action ID, and stored as the thread unit with the send time of the card read. That send time is the older of the two reads, so the unit never claims to be fresher than its first request.
- Accepted limitation: a comment whose date equals the oldest nested date to the millisecond, but which Trello left out of the nested page, is missed. `before` is exclusive, and two comments of one card sharing a millisecond at that boundary are improbable.

## 3. `card_thread` and its callers

Implements F§2.1.

- The new method `BoardReader.card_thread(card_id, fresh) -> Tuple[Optional[Card], List[Comment]]` serves both units from the cache when each satisfies `fresh` and its own mark. The card follows the rules of `card` (the board unit or the card unit, whichever is fresher). Otherwise it sends one `read_card` and stores both units (§2.4), continuing as in §2.5 when needed.
- A deleted card (`None`) returns `(None, [])` and stores the card unit as today.
- A short link is read live, as `card` reads one.
- `card` (C1) and `thread` (formerly M2) both fetch through `read_card`, so each fills the other's unit. `thread` reads M2 directly only when the client's flag is `False`.
- Callers that read a card and then its comments switch to `card_thread`:
  - `agentcmds.task_data`: the card at the start and the thread later. The thread is the one read together with the card. Between the two points `task_data` only computes, so the data is as fresh as the card read the check relied on.
  - `qa.pending_inputs`: at the caller's freshness.
  - `alerts` (T§30.2 step 4): `card_with_comments` becomes `card_thread(card_id, LIVE)`. The card now carries the full C1 fields instead of `name,closed,idList,idMembers,pos`.
- `TrelloClient.card_with_comments`, `_NESTED_COMMENT_PARAMS` and `BoardReader.card_with_comments` are removed. `test_static_reads.READS` loses `card_with_comments`.

## 4. M2 page size

Implements F§2.3.

`read_comments` pages by 1000 (`_comment_pages(..., 1000)`). The endpoint accepts `limit=1000`: `card_creator` and `card_member_history` already send it. M2 is used for the §2.5 continuation, while the client's flag is `False`, and by `new_comments` (§6).

## 5. The board read

Implements F§2.2 and F§2.4.

### 5.1 Request

- `_board_read` adds `idMembers` to `card_fields`. Board cards then decode with `member_ids` set, so `card(card_id, fresh)` served from the board unit carries them.
- It also adds `memberships=all`, `memberships_member=true` and `memberships_member_fields=username`, which return the board memberships in `memberships`, in B6's shape.
- Fallback: a 400 answer to the board read with these parameters is retried once without `memberships*`. If the retry answers 200, the client's new `_board_memberships` flag goes `False` for the instance. A 200 answer without a `memberships` list also sets it. While the flag is `False`, B3 is sent without them. `idMembers` in `card_fields` needs no fallback: it is a card field the client already sends on C1.

### 5.2 Units filled

- `_fetch_board` returns the board `Read`. `BoardReader` stores the board unit as today.
- When the payload has `memberships`, the reader also stores the members unit, with the same send time, through `_store_all` (§2.4). The board unit decides a refetch; a rejected members unit is not stored.
- The board unit keeps `memberships` in its payload. `decode_snapshot` ignores the key.

### 5.3 Members

`members(fresh)` serves the members unit when it satisfies `fresh` and its mark. Otherwise:

- a bound reader whose client flag is `True` reads the board: `_read("board", fresh, self._fetch_board)` under the board fetch lock. A fresh enough board unit that already holds `memberships` answers without a request; otherwise one B3 request refreshes both units.
- a bound reader whose client flag is `False`, an unbound reader, or a board payload without `memberships` reads B6 as today.

`admins` follows `members`. The unbound `admins(LIVE)` of `kankan init` stays B6.

### 5.4 Board view after kankan's writes

`BOARD_PATCH_MAX` becomes 0. When the board unit is fresh enough but cards fall short of `fresh` or of their marks, `snapshot` reads the board again live instead of reading the stale cards one by one. The second attempt keeps its per-card patch. It applies only when a write overtook that live read, which `_fetch`'s refetch makes rare. Operations T§6's sentence "at most 3 stale cards are re-read one by one, else the whole board" becomes "the whole board is read again".

## 6. The comment log and `new_comments`

Implements F§2.3.

### 6.1 Starting the log

`_refresh_log` starts the log with `read_board_comments(limit=LOG_PAGE)` instead of `limit=1`:

| Field | Value |
|---|---|
| `entries` | the page |
| `cursor` | the newest date, or `""` on an empty page |
| `horizon` | `ORIGIN` when the page has fewer than `LOG_PAGE` actions (the board's whole comment history is known); otherwise the oldest date in the page |

The existing pruning of entries older than `LOG_KEEP` then moves the horizon as it does for a refreshed log. With a full page, every comment dated after its oldest date is in the page, so `new_comments` serves `after >= horizon` correctly.

### 6.2 Cards outside the log

`new_comments` for a card outside the log (`after < horizon`) or with the log unsupported:

- it serves the thread unit when that satisfies `fresh` and its mark, filtered by `date > after`;
- otherwise it reads `read_card` (§2), which stores both units, and filters its comments by `date > after`. When the nested page is full and its oldest date is after `after`, it continues with M2 `since=after&before=<oldest nested date>`.
- The completeness point stays `max([cursor, after] + dates)` as today, with the log's cursor taken only when the log is supported.

## 7. Requirements and documentation

- **kanban_requirements:** revise in the implementing commit, as `AGENTS.md` asks:
  - B3: `idMembers` among the card fields, and the nested memberships with their fallback;
  - B6: also served from B3, and read directly for unbound readers and after the fallback;
  - C1: nested comments on every card read, with the retry without them; the alerts parameters are removed;
  - M2: `limit=1000`, and the `before` continuation after a full nested page;
  - M7: the log starts with a page of 1000.
- **aiknowledge/trello.md:** record what the live checks of §8 observe.
- **Version:** increment `kankan/VERSION`.
- **Specifications:** the v0.2 files are not edited. Consolidation into operations F§6 and T§6 is done when the user asks.

## 8. Test strategy

### 8.1 Fake board

`tests/fakes/fake_trello.py`:

- **Board read:** honours `memberships=all&memberships_member=true&memberships_member_fields=username` with B6's shape and `idMembers` in `card_fields`. It accepts a `board_memberships` mode (`serve`, `refuse` for 400, `ignore` for 200 without the key), like `nested_comments`.
- **Card read:** with `actions=commentCard` it honours `actions_limit` up to 1000, together with `attachments`, `checklists` and the full fields.
- **Per-card actions:** `before` on the M2 path is checked against a 1500-comment card.

The fake already records `requests`, and the tests count them.

### 8.2 Unit tests

Request counts follow F§4. In `tests/test_boardreader_*.py` and `tests/test_trello.py`:

| Test | Covers |
|---|---|
| `card_thread` with neither, one or both units cached | F§4 tests 1–3 |
| `thread` after `card`, and `card` after `thread`, at `max_age` | no request |
| at `LIVE` | one request |
| stale cards in a fresh board view | one board request (test 4) |
| threads of 120, 999, 1000, 1001 and 1500 comments | test 5, and test 6 through `task_data` |
| members after a fresh board view, without a members unit | no request (test 7) |
| members miss | one board request filling both units |
| refuse and ignore modes, for card reads and board reads | one extra request the first time, none later (test 8) |
| a 400 short link under the nested read | `None` with the flag unchanged |
| marks: a write to the card, to its thread, or a comment edit while a `read_card` is under way | refetch when the asked unit is rejected; the other unit not stored; `card_thread` refetches on either (test 9) |
| log start on boards with 0, 10 and 1200 comments | horizon `ORIGIN` or the oldest page date; a waiting card inside the window served without a card request (test 10) |
| `new_comments` outside the log | one `read_card`, which also fills the thread unit |
| a `read_card` payload | the stored card unit has no `actions` |

### 8.3 Callers, the static guard and mypy

- **Callers:** existing tests of `kankan task`, question polling, alerts and notifications keep passing. Their read assertions are updated where they counted requests.
- **Static guard:** `tests/test_static_reads.py` stays green with `card_with_comments` removed from `READS`.
- **mypy:** `.venv/bin/mypy` exits 0.

### 8.4 Live checks

In `tests/live/test_trello_live.py`, on the live test board:

- C1 with `_CARD_PARAMS` plus the nested comments returns the full fields, the attachments, the checklists and `actions` with M2's fields, including `data.card.id`.
- B3 with `memberships=all&memberships_member=true&memberships_member_fields=username` returns B6's shape, and `idMembers` in `card_fields` returns each open card's member IDs.
- M2 with `limit=1000` and `before=<date>` returns only older comments.

These checks run before the code relies on the new parameters (plan step 1). A refusal there means the fallback of §2.2 or §5.1 becomes the normal path, and the plan's later steps are adjusted.
