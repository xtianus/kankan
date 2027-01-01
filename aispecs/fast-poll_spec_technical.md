# Fast-poll window on setting and control cards — technical specification

Implements [fast-poll F§1–§10](fast-poll_spec_functional.md). Changes [agents T§3.2](workflowagents_spec_technical.md#32-reading-and-judging) (setting-card reads), [agents T§5.2](workflowagents_spec_technical.md#52-the-step) (the launcher's fallback duties), [agents T§6.1–§6.2](workflowagents_spec_technical.md#62-the-dispatch-cycle) (the dispatcher's loop), [workflow T§15.6](workflow_spec_technical.md#156-control-cards) (control-card ticks), [ops T§2.5](workflowops_spec_technical.md#25-settings) (settings), [ops T§6](workflowops_spec_technical.md#6-board-reader) (who reads what) and [ops T§9.1](workflowops_spec_technical.md#91-kankan-status) (`kankan status`). New: `kankan/fastpoll.py`.

The revision implements the revised [fast-poll F§3, F§5, F§6 and F§9](fast-poll_spec_functional.md#3-opening-and-keeping-the-window-open): a window's inactivity period counts from the read that noticed the activity (`noticed_at`) instead of from the activity's own time, and an activity opens a window while it is younger than the opening horizon instead of the window duration. Observed cause on a project with `settings_poll_seconds=30`: the usual-pace reads came 40 to 80 seconds apart, so a member's first tick was noticed at an age near or above 30 seconds and opened no window, or one that had already expired when the member's next tick came 30 seconds after the first.

## 1. Settings

**Implements F§7.** `tune.py` gains two `Board polling` settings, with their descriptions in `messages.py` and their rows in the user manual's settings table (checked by `test_config_reference_matches_settings`):

| Key | Values | Default | Local |
|---|---|---|---|
| `fast_poll_seconds` | seconds, ≥ 1 | `3` | yes |
| `fast_window_seconds` | seconds, ≥ 0; `0` turns fast-poll windows off | `60` | yes |

Both are read through `project.settings` at each use (cached by modification time, [ops T§2.5](workflowops_spec_technical.md#25-settings)), so an edit applies from the next check. The properties-layout maintenance adds the two commented lines to existing files as it does for any new key.

## 2. The activity read

**Implements F§3, F§6.** New client read `TrelloClient.read_board_activity(board_id, since, limit=1000)`: `GET /1/boards/{id}/actions` with `filter=commentCard,updateCheckItemStateOnCard`, `fields=idMemberCreator,data,date,type`, `memberCreator_fields=username`, `since=<cursor date>` (exclusive), `limit`. It returns the raw actions newest first and the response's `Date` header. It goes through a `BoardReader.board_activity(since)` delegate that is always live and stores nothing, like `check_item_actions`. It never shares the comment log's unit, cursor or horizon ([board-reads T§6](board-reads_spec_technical.md#6-the-comment-log-and-new_comments)), which stay unchanged.

- **Paging.** A single page is read. When the page is full (1000 actions since the cursor), the cursor moves to its newest date and the older actions are skipped: a window may then fail to open, which is accepted.
- **Refusal.** An HTTP 400, 401, 403 or 404 response marks the read `unsupported` in the window state with its time, logs `fast_poll_unsupported` once, and pauses activity-based opening and extension. Power-Up presence can still open windows. The read is tried again after a day, as the comment log does with M7.
- **Requirements.** [kanban requirements](kanban_requirements.md) gains a SHOULD row: read the check-item state changes and comments of a whole board after a date in one request, newest first by date, with the author's ID, the card's ID (`data.card.id`) and the date of each. The endpoint mapping names the filter pair. The live Trello test checks the shape of both action types in one answer. `aiknowledge/trello.md` records what the live check observes.

## 3. Window state

**Implements F§3, F§5, F§8.** `fastpoll.py` keeps `<gcd>/kankan/fast-poll.json` under the short flock `fast-poll.lock` (never under the project lock, never held during a Trello request):

- `cursor`: the date of the newest action read, or empty before the first read;
- `read_at`: wall-clock time of the last activity read, which rate-limits reads to one per `fast_poll_seconds` across processes;
- `windows`: per card ID, `kind` (`settings` or `control`), `name` (the card's title when last seen) and `noticed_at` (the local wall-clock time of the activity read that last found a counted activity on the card). A record without a numeric `noticed_at`, such as one with the `activity_at` key that earlier versions wrote, is dropped when loaded: upgrading only closes the windows open at that moment;
- `backoff_until`: wall-clock time before which no fast check runs, and `failing`, set from a failed read to the next successful one, so that `fast_poll_failed` is logged once per episode;
- `unsupported`: the time of a refused read, or null.

A window's expiry is `noticed_at + fast_window_seconds`, computed at each use so a changed duration applies at once. `fastpoll.windows(project)` returns the windows not yet expired and is empty when `fast_window_seconds` is 0. The state file is never required: a missing or malformed file reads as empty state (logged once), and deleting it only closes the windows. Naming avoids "fast" in `board-settings.json`, whose `last_fast_read` is the settings reservation and is unrelated.

## 4. Observing activity

**Implements F§2, F§3, F§5.** `fastpoll.observe(project, kankan_cards)` takes the open cards of the `kankan` list from the read the caller just made:

1. With `fast_window_seconds` 0: the windows are cleared and nothing is read.
2. Windows whose card is not among `kankan_cards` (moved, archived, deleted) or that expired are dropped.
3. When `read_at` is less than `fast_poll_seconds` old, or `backoff_until` or `unsupported` is in force, it stops here.
4. The watched cards are those of `kankan_cards` whose ID is a control card's (`control-cards.json`), or a setting card's: its title is one of `boardconfig.TITLES` (every key of `boardconfig.KEYS`, so `Partner Agents` and `Team Review Agents` included) or its ID is the card a key's judgement recorded in `board-settings.json`, so a card is watched from its creation, before its first judgement. With no watched card, the cursor still advances.
5. The activity read since `cursor` ([§2](#2-the-activity-read)). The first read of a state without a cursor asks for one action and only sets the cursor to the newest action's date (or the response date) and opens nothing, so history never opens a window.
6. Each action on a watched card whose `idMemberCreator` is in `notify.input_members(project, max_age(poll_seconds))` (board members other than kankan's account) counts. A comment carrying a kankan op-id marker does not count, with the same rule as forwarding ([workflow T§20.3](workflow_spec_technical.md#203-forwarding-comments)). The action's age is the response `Date` minus the action `date`, both from Trello's clock, never below 0 (0 when the response has no `Date`). An action whose age is at least the **opening horizon**, `fast_window_seconds + settings_poll_seconds + wait_poll_seconds` (each read at that call), opens and extends nothing. Otherwise the card's window is opened with `noticed_at` set to the local time of the read (taken when the read returned), or its `noticed_at` moved to that time, never back.
7. `cursor` advances to the newest action date and `read_at` is set. A window opened or closed is logged (`fast_poll_open`, `fast_poll_close`) and never written to the board.

kankan's own ticks and comments are made with kankan's account and are therefore never counted. That covers `settings_setup`, `doctor`'s re-ticks, `up`'s seeds, control-card unticks and every feedback comment. Edits and deletions of comments produce no action in this read ([trello.md](../aiknowledge/trello.md)), and moves, label changes and description edits are other action types.

**Who observes at the usual pace.** `boardsettings.poll` calls `observe` after each successful settings read, with that read's cards. The settings read is the dispatcher's every cycle, or a launcher's while no dispatcher runs, at most once per `settings_poll_seconds` ([agents T§3.2](workflowagents_spec_technical.md#32-reading-and-judging)). The activity read is live, so a member's first activity is noticed at most one settings-read period after it: `settings_poll_seconds` rounded up to whole dispatcher cycles (each `wait_poll_seconds` of sleep plus the cycle's own work), or `settings_poll_seconds` plus a launcher's step in the fallback. The opening horizon covers that period with one window duration to spare, so a first activity opens a full window whatever these settings, while an activity left over from a stopped kankan (read later from the persisted cursor) opens none. A dispatcher cycle that lasts longer than the horizon, for example a slow Trello, can still let a first activity pass without a window: an accepted limitation. The dispatcher's control-card handling keeps its cycle's snapshot freshness (`poll_seconds`) for the first tick ([workflow T§15.6](workflow_spec_technical.md#156-control-cards)).

## 5. The fast step

**Implements F§4, F§6.** `fastpoll.step(project, actor)` runs only when `fastpoll.windows(project)` is not empty and `backoff_until` has passed:

1. `snap = project.board.snapshot(max_age(fast_poll_seconds))`. This read is shared through the board cache, so all windows together cost one snapshot per interval.
2. `observe(project, <open cards of the kankan list in snap>)`, which extends or closes windows.
3. With a `settings` window open: `boardsettings.poll(project, interval=fast_poll_seconds)`, the same reservation, judgement, 10-second activity age and feedback journal as the usual poll ([agents T§3.2](workflowagents_spec_technical.md#32-reading-and-judging)), with the shorter interval.
4. With a `control` window open and `actor` given (the dispatcher): `controlcards.ticks(project, snap, actor, only=<control card IDs with a window>)`. It reuses the action-ID naming, `handled` list, merge request, refusal comment and untick unchanged; `only` restricts it to those cards.

**Errors.** A `network_error` or `trello_error` from the snapshot, the activity read or the settings read (now returned by `boardsettings.poll` as a failure instead of only being logged) sets `backoff_until = now + max(settings_poll_seconds, wait_poll_seconds)` and logs `fast_poll_failed` once per episode. The client already obeys `Retry-After` and its process-wide sliding window (G5, G6) within each request, so the step adds no retries of its own. A back-off never moves `noticed_at`, so windows still expire on time.

**Callers.**
- **Dispatcher** ([agents T§6.1](workflowagents_spec_technical.md#61-process)): the 1-second sleep loop between cycles runs `fastpoll.step(project, actor)` every `fast_poll_seconds` while windows are open, inside the existing `KankanError` handling for `NETWORK_ERROR` and `TRELLO_ERROR`. Cycles keep `wait_poll_seconds`: dispatch, replies and everything else are unchanged. A stop request still ends the loop at once. No fast step runs during a cycle, so a long cycle delays the fast checks of an open window by its own length: an accepted limitation.
- **Launcher fallback** ([agents T§5.2](workflowagents_spec_technical.md#52-the-step)): `fallback_duties` sets `next_duties` to `fast_poll_seconds` instead of `settings_poll_seconds` while a `settings` window is open and no back-off is in force. `boardsettings.poll` then takes the shorter interval itself through `fastpoll.settings_interval(project)`. Launchers never handle control-card ticks: a control window is effective only while the dispatcher runs.

**Budget.** With windows open, the step costs per 10 seconds at the default 3 s: about 3.3 snapshots and 3.3 activity reads, shared by every window and process, plus the M11 read and writes of each control tick handled. That is under 10 of the client's 90 attempts per 10 seconds (G6), on top of the usual cycle.

## 6. `kankan status`

**Implements F§8.** `diag.status` reads `fast-poll.json` (no Trello read) and adds `fast_poll: [{card, name, seconds_left}]` to its data, with the text line `fast-poll windows: <name> (<n> s left), …` only when a window is open. The `seconds_left` value is rounded up and is the expiry minus now.

## 7. Test strategy

**Implements F§9.** The tests use the fake Trello and a controllable clock (`kankan.clock` and `time` patched as the existing dispatcher and boardsettings tests do).
- **Fake Trello:** `GET /1/boards/{id}/actions` with a `filter` naming `commentCard` and `updateCheckItemStateOnCard` together returns both kinds for the board's cards with `since` and `limit`, newest first. A `refuse_board_activity` switch answers 400. Existing single-filter reads are unchanged.
- **Unit** (`tests/test_fastpoll.py`): the first read opens nothing; a member's tick, untick and comment open a window and extend it; kankan's account and marked comments do not; cards outside the watched set do not; a window lasts `fast_window_seconds` from the read that noticed its activity, also when the activity was older than the window (window set to 30 s and backdated 40 s: open with about 30 s left); an extension moves `noticed_at` to the later read; the age from the response `Date`, against the opening horizon, decides whether an action counts (just under the horizon opens, at or above it opens nothing, and the horizon follows the three settings); a state file whose window records carry only `activity_at` loads with no window; leaving the list, archiving and expiry close; `fast_window_seconds=0` clears and reads nothing; the read is rate-limited across calls; a refusal marks `unsupported` and a day later retries; the failure back-off; a malformed state file.
- **Integration:** `boardsettings` judged at the fast interval inside a window, and at the usual one outside it, with the 10-second rule kept (F§9 tests 1–4, 7, 11). The dispatcher's sleep loop runs the fast step and handles a second control tick within one fast interval, while a kankan untick does not extend the window (F§9 tests 5, 6). Task, question and `Alerts` activity open nothing (test 8). A 429 answer leads to the back-off with the window expiring meanwhile (test 9). Windows on six setting cards and two control cards cost one snapshot and one activity read per interval, counted on the fake's request log (test 10). `kankan status` (test 12). The revision's scenario (test 13): with `settings_poll_seconds=30` and `fast_window_seconds=30`, a member's tick on `Analysis Agents` backdated 40 s is judged and answered by `boardsettings.poll`, which opens the window with about 30 s left; a second member tick 2 s later is read by `fastpoll.step` within one fast interval and its checklist answer (`tree_step`) is written in that step. A cursor older than the horizon (test 14): a member's tick 120 s old opens nothing and is still judged at the usual pace.
- **Acceptance index:** `tests/test_acceptance_index.py` has a `fast-poll` entry for section 9; the revision adds tests 13 and 14.
- **Live:** the combined filter's answer shape in `tests/live/test_trello_live.py`. The revision adds a live test of the window on the shared test board (`live_board`), which runs `fastpoll.observe` against real Trello reads, dates and `Date` headers. Only the bot's credentials are configured, and kankan never counts its own account, so the test treats the bot as a board member by patching `notify.input_members` to return the bot's ID; everything else is the production path. It builds a project in a temporary repository whose `kankan.tune` sets short values (`fast_window_seconds=6`, `fast_poll_seconds=1`, `settings_poll_seconds=5`, `wait_poll_seconds=5`, so a horizon of 16 s) with the live client and a `BoardReader` on the test board, and a card titled `Analysis Agents` with a checklist on its own `kt-` list, passed to `observe` as the watched cards. Steps: a first `observe` places the cursor; the bot ticks an item; after 9 s (past the window, within the horizon) `observe` opens a window with 5 to 6 s left; the bot ticks a second item and an `observe` 1.5 s later moves the expiry forward; after 7 s without activity `observe` closes it. The test takes about 20 s.
- **Release check:** the developer manual's fast-poll step ([§3.5](../docs/developer-manual.md#35-live-run-with-real-agents)) becomes F§9 test 13 done through the Trello UI by a board member, with `settings_poll_seconds=30` and `fast_window_seconds=30`.
