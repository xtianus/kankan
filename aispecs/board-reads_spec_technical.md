# kankan board reads: fewer requests, more cached data — technical specification

Implements [board-reads F](board-reads_spec_functional.md). Changes [operations T§6](workflowops_spec_technical.md#6-board-reader) (board view, comments, members) and the Trello rows B3, B6, C1, M2 and M7 of [kanban_requirements](kanban_requirements.md). The cache units, send times, write marks, newest-wins storage, fetch locks and `REFETCH_LIMIT` of operations T§6 are kept unless this file says otherwise. Modules: `kankan/trello.py` (requests), `kankan/boardreader.py` (units), and the callers named below.

## 1. Rule for every cached read

Implements F§1. A method of `BoardReader` that stores its result chooses the Trello request that, in order:

1. answers the caller completely with the fewest requests;
2. among requests with the same count, fills the most cache units, or the most data of one unit.

Extra parameters are sent only on requests whose results are stored. The client methods take them as opt-in arguments that only `BoardReader`'s cache-filling paths pass (§2.1, §5.1). These reads keep today's request parameters:

- the client's own reads: `card()` in write recovery and in the reread of `move_card`, `comments()` and `find_comment`, and `board_payload` for `kankan destroy`;
- the reads of an unbound reader (`BoardReader.unbound`, used by `kankan init` and `kankan destroy`);
- `card_place`, `closed_cards` and `board_info`;
- the card history reads (`member_history`, `check_item_actions`, `list_move_actions`).

`card_creator` is already kept in the immutable unit and also stays unchanged. Recovery reads are out of scope (F§5). The only change they see is M2's larger page (§4), which can only save requests.

## 2. The card read with its comments

Implements F§2.1 and F§2.5.

### 2.1 Request

- `TrelloClient.read_card(id_or_short, comments=False)` keeps sending C1 with `_CARD_PARAMS`.
- With `comments=True`, it adds `actions=commentCard`, `actions_limit=1000`, `action_fields=idMemberCreator,data,date,type` and `action_memberCreator_fields=username` (one constant, `_CARD_WITH_COMMENTS_PARAMS`). The payload keeps `actions`, newest first, as observed in [aiknowledge/trello.md](../aiknowledge/trello.md).
- `BoardReader` passes `comments=True` on every bound, cache-filling card read while the capability of §7 allows it.

### 2.2 Answers to the nested request

| Answer | Result | Capability |
|---|---|---|
| 200 with an `actions` list of objects that each have `id`, `date` and `data` | card and comments | unchanged |
| 200 without an `actions` list, or with malformed entries | the card, read as one without comments; when the comments alone are needed (`thread`, §6.3), followed by M2 and the refusal recorded once M2 answers, both under the fetch lock the reader holds, as for a 400 | refused (§7) |
| 404 | `None`, as today | unchanged |
| 400, the card needed (`card`, `card_thread`, `snapshot`) | retried once without the nested parameters; see the next three rows | |
| 400, the comments alone needed (`thread`, §6.3, and `card_thread` with a usable kept card, §3) | not retried: the reader reads M2 and, once M2 answers, records the refusal, both under the fetch lock it holds; M2's errors (a 404 for a deleted card) are reported as today and leave the capability unchanged | refused after M2 |
| retry 200 | that card | refused (§7) |
| retry 404 | `None` | unchanged |
| retry 400 | the existing rule: `None` for a short link, `trello_error` for a full ID | unchanged |
| any other status, or a malformed card | the existing errors of `read_card` | unchanged |

`read_card(..., retry=False)` answers the not-retried 400 as `refused` with no payload, which the reader never stores as a deleted card. A read of the comments alone that finds the capability refused when it holds the fetch lock (refused by another process while it waited) sends no card read, only M2. The first refusal therefore costs one request more than M2 alone, as F§2.5 says, and none afterwards.

### 2.3 Units filled

`BoardReader` splits a card response into two units with the same send time and response date:

- **The card unit:** the payload without `actions`, so its format stays as it is.
- **The thread unit:** the comment actions sorted by `comment_order` (oldest first, as M2 stores them). It is filled when the response has fewer than 1000 comment actions, so the thread is known to be complete, or after the continuation of §2.5.

### 2.4 Storing and checking two units

- `_store_all(reads)` stores several `(key, Read)` pairs under one acquisition of the store lock. To each pair it applies the existing mark check and the newest-wins rule. It returns the keys their marks rejected. A pair skipped because a newer result is stored is not rejected.
- **A rejected unit the caller asked for:** the whole read is fetched again, as in operations T§6, up to `REFETCH_LIMIT`, then `trello_error`. `card_thread` (§3) asks for both units.
- **A rejected unit the caller did not ask for:** that unit is not stored, and the read goes on.
- **Data used in memory without being stored** (an incomplete thread, the comments of §6.3): checked against its unit's mark with the send time of the earliest request it came from, under the same rule. A result is never returned if its send time is not after the mark of a unit it covers.
- **Fetch locks follow the request sent, not the key asked for:** C1 under the cards fetch lock, M2 under the threads fetch lock, B3 under the board fetch lock and B6 under the members fetch lock. A request that completes or replaces another within one fetch stays under that fetch's lock: the M2 continuation of §2.5, the M2 that answers a refused nested read of the comments alone (§2.2) and the B6 that answers a refused board read of the members alone (§5.1). The refusal is recorded after the fallback unit is stored, so a process waiting for that lock, or one that sees the refusal and takes the fallback's own lock, finds the unit stored. A miss of the thread unit served by a nested card read therefore takes the cards lock. A process holds at most one fetch lock: it releases one before taking another, and after waiting for a lock it checks the asked unit in the cache again. `LIVE` reads still take no fetch lock.
- A `card_thread` result always comes from one place. Either both units come from the cache, or both come from the same fetch: a hit on one unit is never combined with a fetch of the other, except in the fallback of §3.

### 2.5 Threads of 1000 comments or more

- When the nested comments number 1000 and the caller needs the whole thread, the reader continues with M2 (`_comment_pages`, §4), starting at `before=<oldest nested date + 1 ms>`.
- That `before` is exclusive, so comments dated at the oldest nested date are read again. The nested comments and the pages are merged and deduplicated by action ID.
- The merged thread carries the send time of the card read, the earlier request, so it never claims to be fresher than its first request.

## 3. `card_thread` and its callers

Implements F§2.1.

- The new method `BoardReader.card_thread(card_id, fresh) -> Tuple[Optional[Card], List[Comment]]` serves both units from the cache when each satisfies `fresh` and its own mark. The card follows the rules of `card` (the board unit or the card unit, whichever is fresher).
- Otherwise it sends one nested `read_card`, stores both units (§2.4) and continues as in §2.5 when needed.
- A deleted card returns `(None, [])` with no comment read, and stores the card unit as today.
- A short link is read live, as `card` reads one.
- **The first refusal with one unit kept:** the kept unit, checked against `fresh` and its mark, stands in for the one the refused read did not bring, so the first refusal costs at most one request more than the read of the missing unit. With a usable kept card the nested read is sent as for `thread` (§2.2: no plain retry, M2 under the cards fetch lock, the refusal recorded after M2's thread is stored). Once M2 has answered, the kept card is checked again with every mark it depends on (the board unit's too, when it came from the board view), and checked against the same marks again when the fetch's result is accepted, so a write in between makes the fetch run again. When a write overtook it, a plain C1 reads it and is stored as the card unit through the usual mark and newest-wins checks, so a later card read reuses it. When that M2 answers 404, one plain C1 confirms the deletion and `card_thread` returns `(None, [])`; the capability stays unchanged. With a usable kept thread the plain retry brings the card. Accepted limitation: when another process records the refusal while this reader waits for the cards fetch lock, the M2 is sent under that lock, so a reader that starts after the refusal and takes the threads lock can send the same M2 once more (once per board, as for `thread`).
- **When the capability of §7 is refused:** a cached usable card with a thread miss costs one M2 read; a cached usable thread with a card miss costs one plain C1; a miss on both costs C1, then M2 for an existing card.
- `card` and `thread` both fetch through the nested `read_card` while the capability allows it, so each fills the other's unit. `thread` reads M2 directly only when the capability is refused.
- These callers switch from reading a card and then its comments to `card_thread`:
  - `agentcmds.task_data`, which reads the card at the start and the thread later. It now uses the thread read with the card; between the two points it only computes.
  - `qa.first`, at `LIVE`.
  - `qa.pending_inputs`, at the caller's freshness.
  - `alerts` (T§30.2 step 4): `card_with_comments` becomes `card_thread(card_id, LIVE)`. The card now carries the full C1 fields instead of `name,closed,idList,idMembers,pos`.
- `TrelloClient.card_with_comments`, `_NESTED_COMMENT_PARAMS`, the client flag `_nested_comments` and `BoardReader.card_with_comments` are removed. `test_static_reads.READS` loses `card_with_comments`.

## 4. M2 pages

Implements F§2.3.

- `read_comments` pages by 1000 (`_comment_pages(..., 1000)`). The endpoint accepts `limit=1000`: `card_creator` and `card_member_history` already send it.
- Each next page is requested with `before=<oldest date of the page + 1 ms>` and deduplicated by ID, so comments that share the boundary millisecond are not lost.
- A page that adds no new ID ends the paging with `trello_error` ("the card's comments could not be paged"), instead of looping. This happens only if 1000 comments share one millisecond.

## 5. The board read

Implements F§2.2 and F§2.4.

### 5.1 Request

- `_board_read(board_id, members=False)` keeps today's B3 parameters, which `board_payload` (destroy) and unbound readers use.
- With `members=True`, which `read_board` passes for a bound reader while the capability of §7 allows it, the read adds:
  - `idMembers` to `card_fields`;
  - `memberships=all`, `memberships_member=true` and `memberships_member_fields=username`, which return the board memberships in `memberships`, in B6's shape.
- The answers follow §2.2's table: a 400 is retried once without these parameters when the board view is needed (`snapshot`). For `members` (§5.3), which needs the memberships alone, a 400 is not retried (`read_board(..., retry=False)`): the reader reads B6 and records the refusal once B6 answers, both under the board fetch lock; a 200 without a well-formed `memberships` list is followed by B6 under the same lock as well; a `members` read that finds the capability refused under the board fetch lock sends B6 alone. A retry answering 200, or a 200 without a well-formed `memberships` list, marks the capability refused; for `members` the refusal is recorded only once B6 answers. Each entry must have `idMember`, `memberType` and `member.username`.
- `idMembers` stays with the memberships: one capability covers both.

### 5.2 Units filled

- The board unit keeps `memberships` in its payload; `decode_snapshot` ignores the key. Board cards decode with `member_ids` set, so `card(card_id, fresh)` served from the board unit carries them.
- When the payload has `memberships`, `_store_all` stores the members unit with the same send time. The board unit is the unit asked for; a rejected members unit is not stored.

### 5.3 Members

`members(fresh)` serves the members unit when it satisfies `fresh` and its mark. Otherwise:

- **A bound reader with the capability allowed** asks for the members unit: a rejected board unit does not force a refetch here, only a rejected members unit does. It uses the board unit when it satisfies `fresh` and its mark and its payload holds `memberships`. Otherwise it reads B3 under the board fetch lock, which fills both units.
- **A board unit stored before this change** (no `memberships`, even when fresh) counts as a miss for `members`. It still serves `snapshot`.
- **The capability refused, or an unbound reader:** B6, under the members fetch lock, as today.

`admins` follows `members`. The unbound `admins(LIVE)` of `kankan init` stays B6.

**A roster older than a join.** Because every board read refreshes the members unit, a kept roster can predate a person who joins the board and replies within the poller's freshness. The poller whose cursor moves past the comments it drops (`forward.poll`) calls `notify.answers(..., recheck=True)`: when an author of its new comments is missing from the kept roster, the roster is read live once before the comments are filtered. It passes only the comments after its cursor, so an outsider's comment costs that read once. The callers that pass whole threads (the dispatcher) or evaluate the same comments again on later passes (`has_new_input`, the `keys:` poll of `screenwatch`, whose cursor stays at the blocking comment, and the question cards) keep the kept roster: a joiner's comment reaches them once the roster is read again. Accepted limitation: when the kept roster was itself just read and an outsider's comment is new, `forward.poll` reads the roster twice in a row.

### 5.4 Board view after kankan's writes

- `BOARD_PATCH_MAX` becomes 0. When the board unit is fresh enough but cards fall short of `fresh` or of their marks, `snapshot` reads the board again live instead of reading the stale cards one by one.
- The second attempt keeps its per-card patch. It applies only when a write overtook that live read, which `_fetch`'s refetch makes rare.
- Operations T§6's sentence "at most 3 stale cards are re-read one by one, else the whole board" becomes "the whole board is read again".

### 5.5 Accepted limitation

On a board with 1000 labels or more, B3 sends extra label pages (`_all_labels`). There, a members miss or a one-card refresh through B3 costs more requests than B6 or C1 would. Such boards are not expected; kankan's boards hold a few dozen labels.

## 6. The comment log and `new_comments`

Implements F§2.3.

### 6.1 Starting the log

`_refresh_log` starts the log with `read_board_comments(limit=LOG_PAGE)` instead of `limit=1`:

| Field | Value |
|---|---|
| `entries` | the page |
| `cursor` | the newest date, or `""` on an empty page |
| `horizon` | `ORIGIN` when the page has fewer than `LOG_PAGE` actions (the board's whole comment history is known); otherwise the oldest date in the page |

**Pruning.** An entry is dropped only when it is older than `LOG_KEEP` and not among the newest `LOG_PAGE` entries. The startup window therefore survives on a quiet board, and the log stays bounded by a day of comments plus one page. The horizon moves only for entries actually dropped, as today.

With a full page, every comment dated after its oldest date is in the page, so `new_comments` serves `after >= horizon` correctly.

### 6.2 Comments kankan deleted or edited

kankan deletes or edits only its own comments (`alerts`, `boardsettings`). The log's entries for them can outlive the change, because `comment_edit` marks only the thread unit, and the startup page of §6.1 keeps more such entries. Every consumer of `new_comments` discards kankan's own comments: `forward.poll` and `screenwatch` through `notify.answers`, and the `Login` card commands by author. So no stale entry reaches an agent or a command, and the log needs no reconciliation (accepted limitation). F§4 test 9 is checked on the card and thread units, which the marks cover.

### 6.3 Cards outside the log

`new_comments` for a card outside the log (`after < horizon`) or with the log unsupported:

- **Read order:** the log is read first, as today.
- **A thread unit at `fresh`:** served when it satisfies `fresh` and its mark, filtered by `date > after`.
- **Otherwise:** it reads the nested `read_card` (§2), which stores both units, and filters its comments by `date > after`.
- **A full nested page** whose oldest date is after `after`: it continues with M2 `since=after` and `before=<oldest nested date + 1 ms>` (paged as §4), so M2 never repeats the nested page, and merges the pages, deduplicated by ID. The comments dated at the oldest nested date are read again; when they and the comments below the nested page fill an M2 page, M2 pages on as §4 says. That merged suffix answers this call only: it is never stored as the whole thread.
- **The marks:** the comments returned are checked against the thread unit's mark as §2.4 says.
- **The completeness point:** `max([after] + dates)`, plus the log's cursor only when the comments came from a read sent at or after the moment the log read's last answer arrived (`read_done_at` in the log, set by `_refresh_log`; a log without it never advances the point). A thread read before that moment, by this process or another one while the log's request was in flight, could miss a reply the log's cursor covers; its point stops at its own newest comment, and the next poll reads again.

## 7. Capabilities

Implements F§2.5.

- A bound reader records each refused combined read in `<gcd>/kankan/board-capabilities.json`:
  - `{"format": 1, "board_id": ..., "nested_comments": {"refused_at": <time>}, "board_memberships": {"refused_at": <time>}, "card_plugin_data": {"refused_at": <time>}}` (`card_plugin_data` is optional and records the HTTP status as `status`; see [trello-power-up T§3.2](trello-power-up_spec_technical.md#32-b3-with-card_plugindatatrue));
  - written under the store lock, outside `board-cache/` like the marks.
- A refusal holds for every process of the project from then on, so after the first refused attempt no request is spent on it (F§2.5), except a permission refusal on `card_plugin_data` (HTTP 401 or 403), which expires after 24 hours along with older `card_plugin_data` refusals without a status (`UNSUPPORTED_RETRY`; [trello-power-up T§3.2](trello-power-up_spec_technical.md#32-b3-with-card_plugindatatrue)). Deleting the file makes kankan try the combined requests again, for example after Trello starts accepting them.
- An unbound reader keeps no file and never sends the combined requests.
- `BoardReader` reads the file before choosing the request and passes the opt-in arguments of §2.1 and §5.1. The client stays stateless about these capabilities.

## 8. Requirements and documentation

- **kanban_requirements:** revised in the implementing commit, as `AGENTS.md` asks:
  - B3: the members variant (`idMembers` among the card fields, the nested memberships) and its fallback, next to the plain read kept for destroy and unbound readers;
  - B6: also served from B3, and read directly for unbound readers and after a refusal;
  - C1: the nested-comments variant for the board reader, the plain read for recovery, destroy and refusals, and the removal of the alerts parameters;
  - M2: `limit=1000`, the boundary rule of §4, and the continuations of §2.5 and §6.3;
  - M7: the log starts with a page of 1000.
- **aiknowledge/trello.md:** record what the live checks of §9.4 observe.
- **Version:** increment `kankan/VERSION`.
- **Specifications:** the v0.2 files are not edited. Consolidation into operations F§6 and T§6 is done when the user asks.

## 9. Test strategy

### 9.1 Fake board

`tests/fakes/fake_trello.py`:

- **Board read:** honours `memberships=all&memberships_member=true&memberships_member_fields=username` with B6's shape and `idMembers` in `card_fields`. It accepts a `board_memberships` mode (`serve`, `refuse` for 400, `ignore` for 200 without the key), like the existing `nested_comments` mode.
- **Card read:** with `actions=commentCard` it honours `actions_limit` up to 1000, together with `attachments`, `checklists` and the full fields.
- **Comment actions:** dates can repeat to the millisecond, and the per-card actions honour `before` with a date.

The fake already records `requests`, and the tests count them.

### 9.2 Unit tests

Request counts follow F§4. In `tests/test_boardreader_*.py` and `tests/test_trello.py`:

| Test | Covers |
|---|---|
| `card_thread` with neither, one or both units cached, with the capability allowed and refused | F§4 tests 1–3 |
| `thread` after `card`, and `card` after `thread` | no request at `max_age`, one at `LIVE` |
| stale cards in a fresh board view | one board request (test 4) |
| threads of 120, 999, 1000, 1001 and 1500 comments, and ties at the boundary millisecond | test 5, and test 6 through `task_data` |
| members after a fresh board view without a members unit | no request (test 7) |
| members with a board unit stored before this change | one B3 request |
| members with the capability refused | B6 |
| the answer table of §2.2 and its counterpart for §5.1 | a nested 400 followed by a plain 404 returns `None` with the capability unchanged; a 400 short link returns `None` |
| the capability file | refuse and ignore modes cost one extra request the first time and none later, also from a second process (test 8) |
| recovery and destroy reads | the parameters sent are unchanged (§1) |
| marks: a write to the card, to its thread, or a comment edit while a nested read or its continuation is under way | refetch when an asked unit is rejected; an unasked unit not stored; a slower combined fetch never replaces a newer stored unit (test 9) |
| log start on boards with 0, 10 and 1200 comments, and with comments on both sides of the one-day cutoff | horizon `ORIGIN` or the oldest page date; a waiting card inside the window served without a card request (test 10) |
| `new_comments` outside the log | one nested card read, which also fills the thread unit; a thread older than the log does not advance the point past its newest comment; a reply between two polls delivered exactly once |
| a stored card unit | has no `actions` |
| `qa.first` | reads the card and its comments in one request |
| a 400, or a 200 without the nested list, on a read of the comments alone or of the members alone, also when the refusal is recorded while the reader waits and when a second reader runs as soon as the fetch lock is released | two requests the first time, one later; the second reader sends nothing for a stored unit (F§4 test 8) |
| a full nested page outside the log, the comments between `after` and the nested page fitting in one M2 page | one C1 and one M2 |
| a snapshot, a join, a reply before the kept roster expires | the reply is forwarded; an outsider's comment costs one live roster read, once |

### 9.3 Processes, callers and checks

- **Processes:** in `tests/test_boardreader_procs.py`, a card miss and a thread miss on the same card from two processes send one request, as do a members miss and a board refresh.
- **Callers:** existing tests of `kankan task`, question activation and polling, alerts and notifications keep passing, with their read assertions updated. One command test runs with the cache enabled and the capability refused, for F§4 test 8.
- **Static guard:** `tests/test_static_reads.py` stays green with `card_with_comments` removed from `READS`.
- **mypy:** `.venv/bin/mypy` exits 0.

### 9.4 Live checks

In `tests/live/test_trello_live.py`, on the live test board:

- C1 with `_CARD_PARAMS` plus the nested comments returns the full fields, the attachments, the checklists and `actions` with M2's fields, including `data.card.id`.
- B3 with the members variant returns memberships identical to B6 for the board's known members and roles, and `idMembers` for each open card.
- M2 with `limit=1000` returns all 60 comments of a card created for the test in one page, newest first: more than the former page of 50. With `before=<date>` it returns only older comments. The full-page case is covered by the fake, because seeding 1000 comments on the live board costs 1000 writes.

These checks run before the code relies on the new parameters (plan step 1). A refusal there means the fallback of §2.2 or §5.1 becomes the normal path, and the plan's later steps are adjusted.
