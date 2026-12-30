# Turbo mode — technical specification (not implemented)

Implements [turbo-mode F](turbo-mode_spec_functional.md). It builds on [global-pause T](global-pause_spec_technical.md), [usage-reserve T](usage-reserve_spec_technical.md), [fast-poll T](fast-poll_spec_technical.md), [board-reads T](board-reads_spec_technical.md) and [trello-power-up T](trello-power-up_spec_technical.md), and changes [operations T§2.5](workflowops_spec_technical.md#25-workflow-customization), [operations T§6](workflowops_spec_technical.md#6-board-reader), [operations T§9.1](workflowops_spec_technical.md#91-kankan-status) and [agents T§6.2](workflowagents_spec_technical.md#62-the-dispatch-cycle).

- **New:** `kankan/turbo.py`.
- **Changed:** `kankan/tune.py`, `kankan/messages.py`, `kankan/trello.py`, `kankan/boardreader.py`, `kankan/project.py`, `kankan/init.py`, `kankan/globalcommands.py`, `kankan/dispatcher.py`, `kankan/launcher.py`, `kankan/fastpoll.py`, `kankan/notify.py`, `kankan/login.py`, `kankan/cards.py`, `kankan/unheld.py`, `kankan/agentcmds.py`, `kankan/diag.py`, `kankan/doctor.py`, `site/power-up/connector.js`, `kankan/VERSION`.
- **Documentation & contracts:** `aispecs/kanban_requirements.md`, `docs/user-manual.md`, `docs/developer-manual.md`, `aiknowledge/globalcommands.md`, `aiknowledge/trello.md`, `aiknowledge/architecture.md`, `kankan.tune/config.properties`.
- **New settings:** `turbo_mode`, `turbo_idle_minutes` (both under `Board polling`, marked `local=True`).

## 1. Settings

**Implements F§2.** In `kankan/tune.py`, add two entries to `SETTINGS` in the `"Board polling"` section (right after `fast_window_seconds`, before `trello_timeout`):

```python
_setting("Board polling", "turbo_mode", "yes, no", "yes", True, kind="bool"),
_setting("Board polling", "turbo_idle_minutes", "minutes, >= 0; 0 turns inactivity pausing off", "30", True,
         kind="int", minimum=0),
```

Add matching descriptions in `messages.TUNE_DESCRIPTIONS`. Neither key is in `STRICT_KEYS`, so invalid values fall back to their defaults (`True`, `30`) and appear in `Settings.problems()` for `kankan doctor` and `kankan status`. `tune.ensure_structure` adds them to `kankan.tune/config.properties` and `kankan.tune/config.local.properties`; update the repository's committed `kankan.tune/config.properties` accordingly.

## 2. State and locking

**Implements F§2, F§5, F§6.** Turbo state lives in `<gcd>/kankan/turbo.json`, guarded for writes by the short advisory lock `<gcd>/kankan/turbo.lock` (acquired via `config.file_lock`, never held across any Trello HTTP request). Separating this file from `global-commands.json` (which is dispatcher-only and lock-free) lets any project process (dispatcher, launcher, or CLI command) record an HTTP 429 disable immediately and atomically, while all processes read `turbo.json` lock-free via atomic rename.

**Merge-on-save rule.** Because any Trello call made outside `turbo.lock` can trigger `turbo.on_rate_limit` concurrently (even when a retry succeeds), every write to `turbo.json` after Trello I/O MUST reload `turbo.json` under `turbo.lock` and merge only the fields it owns (matching `op_id` before clearing `rate_limit.pending_untick`/`pending_comment` or any entry in `ceiling_refusals`), never writing back a stale pre-I/O copy of the state.

Add `"turbo.json"` to `doctor._state_files(paths)`. A missing or malformed `turbo.json` loads as default state (malformed logged once per process as `turbo_state_malformed`, mirroring `fastpoll._load`).

Schema (`format = 1`):

```json
{
  "format": 1,
  "initialized": false,
  "board_enabled": true,
  "last_activity_at": null,
  "activity_cursor": "",
  "activity_read_at": null,
  "activity_unsupported": null,
  "powerup_last_raw": null,
  "ceiling_active": false,
  "ceiling_entered_at": null,
  "ceiling_unticked": false,
  "restore_tick": false,
  "rate_limit": null,
  "ceiling_refusals": [],
  "handled_refusal_ids": []
}
```

Field meanings:
- `initialized`: `False` until the dispatcher's first `global_commands` step with an available `Global Commands` card (or first `turbo_mode=no` enforcement); before initialization, `board_enabled` defaults to `True` and `last_activity_at` is `None` (counts as active when `turbo_mode=yes`).
- `board_enabled`: remembered board choice (`True` by default, `False` after a user untick or HTTP 429 disable). Never modified by `turbo_mode=no` or a rejected tick while `turbo_mode=no`.
- `last_activity_at`: host epoch seconds (`float | None`) of the newest qualifying user activity.
- `activity_cursor`: UTC ISO 8601 timestamp with milliseconds of the newest board action already inspected by `read_board_user_activity`.
- `activity_read_at`: host epoch seconds (`float | None`) when `read_board_user_activity` was last attempted, used to space board-action polls to at most once per effective `poll_seconds`.
- `activity_unsupported`: host epoch seconds (`float | None`) when the board returned HTTP 400/404 to `read_board_user_activity`; retried after `UNSUPPORTED_RETRY = 86400` seconds (matching `fastpoll`).
- `powerup_last_raw`: last observed raw numeric `turboActivityAt` value (milliseconds) from board `pluginData`, used for startup vs. live clock-skew handling ([§5.2](#52-optional-power-up-passive-presence)).
- `ceiling_active`: whether `turbo_mode=no` was enforced on the previous cycle, so `yes`→`no` and `no`→`yes` transitions are detected reliably.
- `ceiling_entered_at`: UTC ISO 8601 timestamp (or `None`) recorded when entering `ceiling_active`, so pre-existing ticks made while `turbo_mode=yes` are ignored even if the initial silent untick fails transiently or the card is unavailable on entry.
- `ceiling_unticked`: while `ceiling_active` is `True`, whether kankan has already observed/completed unticking all matching items on the board (fallback alongside M11 action IDs for recognizing a new user tick while `turbo_mode=no`).
- `restore_tick`: `True` during a `no`→`yes` transition when `board_enabled` is `True` and `rate_limit` is `None`, until kankan confirms the item is ticked back on the board (prevents a transient write failure from mirroring the still-unticked box as `board_enabled=False`).
- `rate_limit`: `None`, or a dict describing the active HTTP 429 disable event (cleared when the user re-ticks `Enable turbo mode` while `turbo_mode=yes`):
  - `at` (`float`): host epoch seconds when HTTP 429 was received;
  - `method` (`str`): HTTP method (`GET`, `POST`, `PUT`, `DELETE`);
  - `path` (`str`): sanitized Trello path without query string or credentials;
  - `retry_after` (`float | None`): parsed `Retry-After` seconds if present;
  - `retry_until` (`float`): `at + (retry_after or 0.0)`, earliest host epoch time to send board writes for this disable;
  - `op_id` (`str`): idempotency marker `turbo-429-<12 hex chars>`;
  - `pending_untick` (`bool`): `True` until all matching items are confirmed unticked (or card recreated unticked);
  - `pending_comment` (`bool`): `True` until the notifying comment carrying `trello.marker(op_id)` is confirmed on `Global Commands`.
- `ceiling_refusals`: list of pending refusal records while `turbo_mode=no` (preserving earlier pending comments if a second tick arrives while a previous refusal comment failed transiently), each with:
  - `action_id` (`str | None`): Trello `updateCheckItemStateOnCard` action ID if available;
  - `op_id` (`str`): idempotency marker `turbo-ceiling-<12 hex chars>`;
  - `file` (`str`): properties file label setting `turbo_mode=no`;
  - `pending_untick` (`bool`), `pending_comment` (`bool`).
- `handled_refusal_ids`: bounded list (most recent 50) of non-empty Trello action IDs for which a `turbo_mode=no` refusal was already processed (or seeded on `yes`→`no` entry), surviving restarts.

## 3. Effective polling intervals

**Implements F§4.** `kankan/turbo.py` defines:

```python
POLL_KEYS = frozenset({"poll_seconds", "wait_poll_seconds", "settings_poll_seconds", "fast_poll_seconds"})
```

- `is_active(project: Project, now: float | None = None) -> bool`:
  1. If `not project.settings.get("turbo_mode")`: return `False`.
  2. Load `turbo.json` (lock-free read).
  3. If `not state["board_enabled"]` or `state["rate_limit"] is not None`: return `False`.
  4. `idle_minutes = int(project.settings.get("turbo_idle_minutes"))`. If `idle_minutes <= 0`: return `True`.
  5. If `state["last_activity_at"] is None`: return `True`.
  6. `current = clock.now().timestamp() if now is None else now`.
  7. Return `(current - state["last_activity_at"]) < idle_minutes * 60`.
- `poll_interval(project: Project, key: str, now: float | None = None) -> int`:
  - `base = int(project.settings.get(key))`
  - If `key not in POLL_KEYS` or `not is_active(project, now)`: return `base`
  - Return `max(1, base // 3)` (exact integer floor division of `base / 3`, minimum `1`).

### 3.1 Consumers and exclusions

| Module | Change |
|---|---|
| `kankan/launcher.py` | `Launcher.setting(key)` returns `turbo.poll_interval(self.project, key)` when `key in turbo.POLL_KEYS`, else `self.project.settings.get(key)`. This automatically covers all polling schedules and `max_age(...)` freshness windows in `launcher.py`, `forward.py`, `qa.py`, `screenwatch.py`, `limit_reassign.py`, `approvalwait.py` and `codecheck.py`, while leaving every timeout and `login_poll_minutes` untouched. |
| `kankan/dispatcher.py` | Use `turbo.poll_interval(project, ...)` for `Cycle.refresh` (`poll_seconds`), `_dispatch` / `unheld` freshness (`wait_poll_seconds`, `poll_seconds`), `notify.input_members` (`poll_seconds`), and `wait_next_cycle`: record `started = clock.monotonic()` and `fast_started = started`; on each 1-second loop iteration recompute `deadline = started + turbo.poll_interval(project, "wait_poll_seconds")` (for both the loop exit test and `clock.sleep(...)`) and `fast_due = fast_started + turbo.poll_interval(project, "fast_poll_seconds")`; whenever `_fast_step` runs, reset `fast_started = now` and (when `title_due`) set `next_title = now + turbo.poll_interval(project, "fast_poll_seconds")`. |
| `kankan/fastpoll.py` | `_interval(project)` returns `turbo.poll_interval(project, "fast_poll_seconds")`; `settings_interval(project)` uses `turbo.poll_interval(project, "settings_poll_seconds")` and `_interval(project)`; `observe` uses `turbo.poll_interval(project, "poll_seconds")` for `notify.input_members`. **Unchanged (configured values kept):** `_duration` (`fast_window_seconds`), `_horizon` (`duration + settings_poll_seconds + wait_poll_seconds`) and `failed` error back-off (`max(settings_poll_seconds, wait_poll_seconds)`). |
| `kankan/notify.py` | `recipients` and `ensure_members` pass `max_age(turbo.poll_interval(project, "poll_seconds"))`. |
| `kankan/login.py` | `Coordinator.interval()` returns `float(turbo.poll_interval(self.project, "wait_poll_seconds"))`; `board.members` passes `max_age(turbo.poll_interval(self.project, "poll_seconds"))`. **Unchanged:** `login.poll_seconds()` (`login_poll_minutes`), `login_attempt_minutes`, `login_probe_seconds`. |
| `kankan/cards.py`, `kankan/unheld.py`, `kankan/agentcmds.py`, `kankan/diag.py` | Board snapshot / member `max_age(...)` reads use `turbo.poll_interval(project, "poll_seconds")`. In `kankan/diag.py`, keep `poll = project.settings.get("poll_seconds")` for the `age > 2 * poll` staleness grace thresholds (not polling schedules), while switching line 917's `notify.input_members` freshness to `turbo.poll_interval(project, "poll_seconds")`. |
| **Explicitly excluded (keep configured values)** | `kankan/stopall.py` (`wait_poll_seconds + DISPATCHER_SLACK_SECONDS`), `kankan/agents_up.py` (`wait_poll_seconds + CYCLE_SLACK_SECONDS`), `kankan/fastpoll_titles.py` (`_retry_interval` error back-off), `kankan/diag.py` (`age > 2 * poll` staleness grace checks), `kankan/usage.py` (`BACKGROUND_SECONDS = 900.0`), and all non-polling timeouts (`fast_window_seconds`, `trello_timeout`, `SETTLE_SECONDS`, etc.). |

## 4. Rate-limit detection and recovery

**Implements F§5.**

### 4.1 Client hook

In `kankan/trello.py`:
- Add `@dataclass(frozen=True) class RateLimitEvent`: `method: str`, `path: str`, `retry_after: Optional[float]`.
- Add `self.on_rate_limit: Optional[Callable[[RateLimitEvent], None]] = None` on `TrelloClient.__init__`.
- Add helper `_report_rate_limit(self, method: str, path: str, retry_after: Optional[float]) -> None`:
  - Strips any query string (`path.split("?", 1)[0]`), unquotes percent-encoding via `urllib.parse.unquote`, runs `self.redact(...)` (so no API key or token can ever leak even if percent-encoded in a path segment), and invokes `self.on_rate_limit(RateLimitEvent(method, clean_path, retry_after))` inside `try ... except Exception: pass` so a hook error never disrupts `TrelloClient`'s retry or error handling.
- Call `self._report_rate_limit(method, path, retry_after)` **immediately** when HTTP 429 is received (before sleeping or retrying, so even a 429 whose retry succeeds triggers it):
  1. `TrelloClient._once`: inside `if err.code == 429:` (parse `Retry-After` with `_retry_after(err.headers.get("Retry-After"), allow_date=True)` for the event; keep `_once`'s existing `allow_date=purge is not None` retry delay untouched).
  2. `TrelloClient._download_once`: inside `if code == 429:` **gated on `if send_auth:`** (same Trello API origin only, never a third-party redirect/CDN host). Parse `err.headers.get("Retry-After") if err.headers else None` with `_retry_after(..., allow_date=True)` for the event (and optionally pass it as `_Transient(f"HTTP {code}", retry_after)`).
- `_RateBucket.take` (the local 90-req/10s sliding window) does **not** call `_report_rate_limit`.

### 4.2 Wiring and exclusions

- `Project.open()` installs `trello.on_rate_limit = partial(turbo.on_rate_limit, project)` right after constructing `Project`.
- `kankan/destroy.py` constructs `TrelloClient` directly without `Project.open()`, so `on_rate_limit` remains `None`: a 429 during `kankan destroy` never touches `turbo.json`, never recreates `Global Commands`, and never comments.
- `kankan/init.py` step 13 calls `Project.open(paths.repo)` to populate initial cards (`ensure_instructions_card`, `ensure_alerts_card`, `ensure_global_card`); explicitly set `project.trello.on_rate_limit = None` there so a 429 during initial board setup does not disable turbo mode before the board is first used.
- Read-only bound commands (`kankan status`, report-only `kankan doctor`, `kankan reconcile`, `kankan release`) share `Project.open()`: `turbo.on_rate_limit` writes **only** to `<gcd>/kankan/turbo.json` (zero Trello writes), so report-only commands stay board-read-only while the next dispatcher cycle completes the board untick and comment.

### 4.3 `turbo.on_rate_limit(project, event)`

Under `turbo.lock`:
1. If `not project.settings.get("turbo_mode")`: return (already disabled by config ceiling).
2. Load `turbo.json`.
3. If `not state["board_enabled"]` or `state["rate_limit"] is not None`: return (already disabled by user or an earlier concurrent/prior 429 — guarantees at most one disable event and one comment across concurrent processes).
4. Record:
   - `now = clock.now().timestamp()`
   - `state["initialized"] = True`
   - `state["board_enabled"] = False`
   - `state["restore_tick"] = False`
   - `state["rate_limit"] = {"at": now, "method": event.method, "path": event.path, "retry_after": event.retry_after, "retry_until": now + (event.retry_after or 0.0), "op_id": f"turbo-429-{uuid.uuid4().hex[:12]}", "pending_untick": True, "pending_comment": True}`
5. Save `turbo.json` atomically and log `turbo_rate_limited(method=event.method, path=event.path, retry_after=event.retry_after)`.

Because `state["board_enabled"]` is now `False` and `state["rate_limit"]` is non-null, every process reading `turbo.is_active(project)` immediately switches to configured polling intervals on its very next poll/iteration.

## 5. User activity detection

**Implements F§6.** Two sources are combined in `turbo.observe_activity(project, snapshot, *, startup: bool)`:

### 5.1 Board actions (`read_board_user_activity`)

- In `kankan/trello.py`, add `read_board_user_activity(self, board_id: str, since: Optional[str], limit: int = 1000) -> ActivityRead`:
  - Sends `GET /1/boards/{board_id}/actions` with `params = {"filter": "all", "fields": "idMemberCreator,date,type", "limit": str(limit)}` (plus `"since": since` when `since` is not None).
  - HTTP 400 or 404 returns `ActivityRead([], response.response_date, refused=True)`.
  - Validates payload is a list, parses each entry with `_action`, returns `ActivityRead` sorted newest-first by `(action.date, action.id)`.
- In `kankan/boardreader.py`, add `BoardReader.board_user_activity(self, since: Optional[str], limit: int = 1000) -> ActivityRead` (always live, never cached, mirroring `board_activity`).
- **When called:** Inside `turbo.observe_activity`, only when `turbo_mode=yes`, `board_enabled=True`, `rate_limit is None`, `turbo_idle_minutes > 0`, and `activity_unsupported` is either `None` or older than `UNSUPPORTED_RETRY` (24 h).
  - On the dispatcher's **first cycle** (`startup=True`): always reads once to reconcile activity that occurred while kankan was stopped (`since=state["activity_cursor"] or None`, `limit=1000`; accepted limit: if more than 1000 non-human bot actions occurred after the last human action while stopped, the single page may miss it).
  - On subsequent cycles (`startup=False`): reads only when `activity_read_at is None` or `now - activity_read_at >= turbo.poll_interval(project, "poll_seconds")` (so at most once per 20 s when active, once per 60 s when paused — waking within one normal poll).
  - Record `activity_read_at = now` under `turbo.lock` when **attempting** the read (before/regardless of HTTP outcome), so a persistently failing endpoint is spaced to `poll_seconds` instead of retried every `wait_poll_seconds`.
  - Transient errors (`NETWORK_ERROR`, `TRELLO_ERROR`) are logged (`turbo_activity_read_failed`) and swallowed so the cycle goes on with the saved `last_activity_at`.
  - If `read.refused`: merge `activity_unsupported = now` under `turbo.lock` and log `turbo_activity_unsupported` once.
- **Filtering and server-clock anchoring:**
  - Fetch human board members via `notify.input_members(project, max_age(turbo.poll_interval(project, "poll_seconds")))` (every board member except `notify.kankan_member_id(project)`).
  - Keep actions with `action.member_id in members`.
  - For each qualifying action with a valid ISO `action.date`:
    - If `read.response_date is not None`: `age = max(0.0, (read.response_date - parsed_date).total_seconds())`; `event_at = now - age` (eliminates host-vs-Trello clock skew, matching `fastpoll.observe`).
    - Otherwise: `event_at = min(parsed_date.timestamp(), now)`.
  - Under `turbo.lock` (reloading current `turbo.json` first per the merge-on-save rule): advance `last_activity_at = max(last_activity_at, max_event_at)` when qualifying actions exist (never moving it backwards, so an old action from before the idle window keeps `now - event_at >= idle_seconds` and never briefly wakes turbo), and advance `activity_cursor` to the newest action `date` across all returned actions (or `read.response_date` formatted as ISO UTC ms if empty and cursor was empty).

### 5.2 Optional Power-Up passive presence

#### Browser side (`site/power-up/connector.js`)

Extend `site/power-up/connector.js` while keeping `section.html` and its card-level `presenceProbeAt` one-write probe completely intact and independent:

- Define `THROTTLE_MS = 30000`, `STORAGE_PREFIX = 'kankan.turboActivitySentAt:'`, per-board in-memory maps `lastSentByBoard` and `inFlightByBoard`, and `recordActivity(t)`:
  - Derive board key `boardId = (typeof t.getContext === 'function' && t.getContext()?.board) || 'default'`.
  - Read `now = Date.now()`. Check `inFlightByBoard.get(boardId)`, `lastSentByBoard.get(boardId)`, and best-effort `sessionStorage.getItem(STORAGE_PREFIX + boardId)` (wrapped in `try/catch`). If in flight or `now - lastSent < THROTTLE_MS`, return immediately.
  - Set `inFlightByBoard.set(boardId, true)` **before** any async permission check (preventing concurrent `board-buttons` and `card-back-section` calls on card load from racing past the guard).
  - Resolve `const canWrite = typeof t.memberCanWriteToModel === 'function' ? Promise.resolve(t.memberCanWriteToModel('board')) : Promise.resolve(true);`.
  - When `canWrite` resolves truthy: record `lastSentByBoard.set(boardId, now)` and best-effort `sessionStorage.setItem(...)`, then invoke `t.set('board', 'shared', 'turboActivityAt', now)`.
  - Swallow all errors with `.catch(() => {})` and always clear `inFlightByBoard.delete(boardId)` in `.finally(...)` (whether `canWrite` was falsy, succeeded, or rejected).
  - **No `setInterval` or periodic timer** is ever registered: writes happen only on Trello capability invocations triggered by user navigation.
- Register two capabilities in `window.TrelloPowerUp.initialize({...})`:
  - `'board-buttons': (t) => { recordActivity(t); return []; }` — triggered by Trello when the user loads/opens the board; returns `[]` synchronously so no extra header button appears, and the 30-second per-board throttle prevents any re-evaluation loop if `t.set` causes Trello to re-query capabilities.
  - `'card-back-section': (t) => { recordActivity(t); return { title: 'kankan', icon: ..., content: { type: 'iframe', url: t.signUrl('./section.html'), height: 54 } }; }` — triggered whenever a user opens any card (works even on existing Power-Up registrations that only enabled **Card Back Section**; enabling **Board Buttons** in Trello app admin adds board-open detection before opening a card).

#### Python side (`trello.py`, `boardreader.py`, `turbo.py`)

- In `kankan/trello.py`:
  - Add `plugin_data: List[Dict[str, Any]] = field(default_factory=list)` to `Snapshot`.
  - In `decode_snapshot`: populate `snap.plugin_data = [entry for entry in raw_pd if isinstance(entry, dict)]` when `isinstance(data.get("pluginData"), list)` else `[]`.
  - Extend `Read` with `plugin_data_refused: bool = False`.
  - Extend `_board_read(self, board_id: str, members: bool = False, retry: bool = True, plugin_data: bool = False)` and `read_board(..., plugin_data: bool = False)`:
    - Build params from `BOARD_WITH_MEMBERS_PARAMS if members else _BOARD_PARAMS`, adding `"pluginData": "true"` when `plugin_data` is `True`.
    - On HTTP 400 when `plugin_data` is `True`:
      - Retry once **without** `pluginData=true` (keeping `members` if requested; when `retry` is `False` — `members_only=True` — if this retry still answers 400, return `(None, date, refused=True, plugin_data_refused=False)`).
      - If the retry without `pluginData` answers 200: validate `memberships` when `members` is `True` (stripping invalid `memberships` and setting `refused=True` if malformed), and return with `plugin_data_refused=True`.
      - If the retry without `pluginData` also answers 400 and `retry` is `True` and `members` was `True`: fall back to plain `_BOARD_PARAMS` and return `refused=True, plugin_data_refused=False` (so a board refusing memberships does not falsely mark `pluginData` refused; the next read checks `pluginData` independently).
    - On HTTP 200 when `plugin_data` is `True` and `"pluginData"` is present in `data` but is not a `list`: strip `"pluginData"` and mark `plugin_data_refused=True`. (An absent `"pluginData"` key or empty list `[]` is treated as valid empty data, not a refusal.)
- In `kankan/boardreader.py`:
  - Add `BOARD_PLUGIN_DATA = "board_plugin_data"` capability constant (stored in `board-capabilities.json` alongside `BOARD_MEMBERSHIPS`).
  - In `_fetch_board(self, members_only: bool = False)`: pass `plugin_data=self._capable(BOARD_PLUGIN_DATA)` for **both** normal board reads and `members_only=True` reads (so a cold `members_only=True` fetch never caches a board unit lacking `pluginData`!). When `read.plugin_data_refused` is `True`, call `self._refuse(BOARD_PLUGIN_DATA)`.
  - Because the full board payload is cached in `board-cache/board.json`, `pluginData` arrives in the existing single B3 request with zero extra HTTP calls.
- In `kankan/turbo.py`, extract `turboActivityAt` from `snapshot.plugin_data` on **every** cycle (even when `turbo_mode=no` or `board_enabled=False`, so `powerup_last_raw` stays seeded and never falsely wakes turbo later):
  - Scan entries where `entry.get("scope", "board") == "board"`, `entry.get("access", "shared") == "shared"`, and `isinstance(entry.get("value"), str)`.
  - Parse JSON safely (ignore non-JSON or non-dict values); accept `val = obj.get("turboActivityAt")` when `isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val) and val > 0`.
  - Take `raw = max(found)` (milliseconds), or `None` if none found.
  - **Clock-skew rules (F§6.1):**
    - If `raw is None`: no Power-Up update.
    - If `raw == state["powerup_last_raw"]`: unchanged value — do nothing (never re-wakes across polls or restarts).
    - If `raw != state["powerup_last_raw"]`:
      - Previous `prev = state["powerup_last_raw"]`; set `state["powerup_last_raw"] = raw`.
      - If `startup or prev is None`: we cannot assume the write happened just now (it may have happened hours ago while stopped or before `pluginData` was first seen), so clamp `candidate = min(raw / 1000.0, now)` and advance `last_activity_at = max(last_activity_at or 0.0, candidate)` when `candidate > (last_activity_at or 0.0)`.
      - If `not startup and prev is not None` (live running cycle — `raw` changed between two consecutive polls): the user just opened the board or a card right now, so even if their browser clock lags behind the host clock (or two browsers have different clocks), set `candidate = now` (also capping fast clocks at `now`) and update `last_activity_at = max(last_activity_at or 0.0, candidate)`.

## 6. `Global Commands` integration

**Implements F§2, F§3, F§5, F§6.**

### 6.1 Item format and matching

- Canonical names:
  - Active: `Enable turbo mode 🟢` (`TURBO_NAME_ON`)
  - Inactive/paused/off: `Enable turbo mode 🔴` (`TURBO_NAME_OFF`)
- Matcher `_TURBO_ITEM = re.compile(r"enable turbo mode(?:\s*(?:\U0001F7E2|\U0001F534)\uFE0F?)?", re.IGNORECASE)`:
  - Matches `item.name.strip()` case-insensitively with optional whitespace and optional `🟢` / `🔴` (tolerating an optional Unicode variation selector `\uFE0F`).
- In `globalcommands.py`, add key `TURBO_KEY = ("", "turbo")` placed at **index 0** of `order` (`list[Wanted]`) ahead of all per-harness `pause` and `reserve` entries.
- Update `globalcommands._position(items, order, key, harnesses)` directly (do **not** add `TURBO_KEY` to `parse`, so `commands()`, `paused_items`, `mirror_reserves` and pause/reserve `_write` stay untouched):
  - Inside `_position`, recognize `turbo.matches_item(item.name)` as `TURBO_KEY` so missing `pause`/`reserve` items compute `previous` after `Enable turbo mode` instead of inserting above it.
  - When computing position for index 0 with `following` non-empty: return `(0.0 + min(following)) / 2` when `min(following) > 0`, else `min(following) - _STEP` (always `Optional[float]`, matching `TrelloClient.create_check_item`'s type signature). Existing items keep their board position if the user dragged them elsewhere.

### 6.2 Dispatcher step flow (`globalcommands.run`)

In `globalcommands.run(project, snapshot)`:
1. Keep a module-level `_started: set[str]` (keyed by `str(project.paths.kankan_dir)`) so the dispatcher's first cycle passes `startup=True` to `turbo` and later cycles pass `startup=False`.
2. **Missing-card creation gated on `Retry-After`:** Before calling `_created(project, list_id)` when `not found`, check `turbo.in_rate_limit_backoff(project, now)`: if `rate_limit` is set and `now < rate_limit["retry_until"]`, skip `_created` for this cycle (avoiding `POST /1/cards` during Trello's `Retry-After` window).
3. When `kankan_list is None or kankan_list.closed` or `len(found) != 1`:
   - Call `turbo.tick_without_card(project, snapshot, startup=startup)` which:
     - Runs `observe_activity` (always refreshing `powerup_last_raw`, plus throttled `board_user_activity` when enabled & `idle_minutes > 0`).
     - Handles both ceiling transitions under `turbo.lock`:
       - `yes`→`no` (`not turbo_mode and not ceiling_active`): sets `ceiling_active = True`, `initialized = True`, `restore_tick = False`, `ceiling_unticked = False`, and `ceiling_entered_at = clock.iso(clock.now())` (so pre-existing ticks made while `turbo_mode=yes` are not mistaken for new user refusals when the card returns).
       - `no`→`yes` (`turbo_mode and ceiling_active`): clears `ceiling_active = False`, `ceiling_entered_at = None`, `ceiling_unticked = False`, `ceiling_refusals = []`, and sets `restore_tick = True` when `board_enabled and rate_limit is None`.
     - Leaves pending board unticks/comments safely deferred until a single open `Global Commands` card exists.
   - Return as today (existing pause/reserve behaviour unchanged).
4. When `len(found) == 1` (`card = found[0]`):
   - Collect `matching = [item for item in checklists.items(card, COMMANDS) if turbo.matches_item(item.name)]`.
   - Call `turbo.reconcile(project, snapshot, card, matching, startup=startup)` which returns a `Wanted` entry for `TURBO_KEY` plus callbacks/actions:
     a. **Step a (Activity observation):** Run `observe_activity(project, snapshot, startup=startup)` outside `turbo.lock`, merging only `last_activity_at`, `activity_cursor`, `activity_read_at`, `activity_unsupported` and `powerup_last_raw` into a freshly reloaded `turbo.json` under `turbo.lock`.
     b. **Step b (State machine):** Reload `turbo.json` under `turbo.lock` (so any 429 that fired during step a immediately enters Branch A!):
        - **Branch A (`rate_limit` present with `pending_untick`):** ignore board ticks (stale-tick protection). If `matching` is non-empty and none are ticked, clear `pending_untick = False`; otherwise schedule untick once `now >= rate_limit["retry_until"]`.
        - **Branch B (`not turbo_mode` — config ceiling `no`):**
          - First entry (`not ceiling_active`): set `ceiling_active = True`, `initialized = True`, `restore_tick = False`, `ceiling_entered_at = clock.iso(clock.now())`, `ceiling_unticked = (bool(matching) and not any_ticked)`. Release lock briefly if `any_ticked` to seed `handled_refusal_ids` with any existing non-kankan `complete` M11 `check_item_actions(card.id)` IDs (re-merging under lock). Schedule silent untick of any ticked matching items (no refusal comment).
          - Already in `ceiling_active`:
            - If `any_ticked`: keep `board_enabled` unchanged; schedule untick. Outside lock, read live M11 `check_item_actions(card.id)` to find the newest non-kankan `complete` action for a matching item whose `action.date >= ceiling_entered_at` (when `ceiling_entered_at` is set) and whose `action.id` is not in `handled_refusal_ids` and not already in `ceiling_refusals`.
              - If such a new M11 `action.id` is found (or if M11 returns no matching action and `ceiling_unticked` is `True` — fallback for fake boards or freshly created ticked items): append `{"action_id": action_id_or_none, "op_id": f"turbo-ceiling-{uuid4().hex[:12]}", "file": source, "pending_untick": True, "pending_comment": True}` to `ceiling_refusals` and set `ceiling_unticked = False`.
            - Else if `matching`: set `ceiling_unticked = True` and clear `pending_untick = False` on all `ceiling_refusals` entries.
        - **Branch C (`turbo_mode` is `True`, no pending rate-limit untick):**
          - If `ceiling_active`: config just flipped `no`→`yes`. Clear `ceiling_active = False`, `ceiling_entered_at = None`, `ceiling_unticked = False`, `ceiling_refusals = []`. If `board_enabled` and `rate_limit is None` and not `any_ticked`: set `restore_tick = True`. Do not overwrite `board_enabled` from the currently unticked box.
          - Else if `not initialized`: first run on new board or upgrade. Set `initialized = True`. If `matching`: set `board_enabled = any_ticked`; else `board_enabled = True`. If `board_enabled`: set `last_activity_at = now` (full idle window).
          - Else if `restore_tick`: if `any_ticked`, clear `restore_tick = False`; else keep `restore_tick = True` (retry ticking).
          - Else (steady state):
            - If `matching`:
              - If `any_ticked` and not `board_enabled`: user ticked! Set `board_enabled = True`, `rate_limit = None`, `last_activity_at = now`.
              - Else if not `any_ticked` and `board_enabled`: user unticked! Set `board_enabled = False`.
            - (If `not matching`: item/checklist deleted — preserve `board_enabled`, `last_activity_at`, `rate_limit`.)
        - Compute `want_ticked = turbo_mode and board_enabled and rate_limit is None`, `active = is_active_from_state(...)`, `want_name = TURBO_NAME_ON if active else TURBO_NAME_OFF`.
        - Save state under `turbo.lock` and log transitions (`turbo_enabled`, `turbo_disabled`, `turbo_paused_idle`, `turbo_resumed_idle`).
     c. **Step c (Board writes — never holding `turbo.lock`, reloading and merging by `op_id` on every completion):** Using `_Writer` semantics (log `global_commands_write_failed` on refusal, stop on `NETWORK_ERROR`, propagate `CONFIG_ERROR`):
        1. **Pending unticks** (rate-limit once `now >= retry_until`, or ceiling refusal / `turbo_mode=no` enforcement): untick every ticked matching item via `set_check_item(card.id, item.id, False)`. When all succeed, reload `turbo.json` under `turbo.lock` and clear `pending_untick` only for matching `op_id` (and set `ceiling_unticked = True` if still in `ceiling_active`).
        2. **Pending `restore_tick`**: when `matching` is non-empty, tick the first matching item via `set_check_item(card.id, item.id, True)`; on success reload under `turbo.lock` and clear `restore_tick` only if still `board_enabled and rate_limit is None`.
        3. **Indicator renames**: for every matching item whose `item.name.strip() != want_name` (skipping items whose pending untick just failed, matching `global-pause` ordering), call `rename_check_item(card.id, item.id, want_name)` — `rename_check_item` sends only `name`, preserving any concurrent tick state.
        4. **Missing item creation**: include `Wanted(TURBO_KEY, want_name, want_ticked)` at index 0 of `globalcommands`'s `order` list; update `_write` / `_create` to return a `turbo_result` confirming whether `TURBO_KEY` was newly created with `checked=want_ticked` or whether the live reread showed all matching items already in `want_ticked` state. Reload under `turbo.lock` and clear `pending_untick` (only if `not want_ticked` and confirmed created unticked or live-reread unticked, matching `op_id`) or `restore_tick` (only if `want_ticked` and confirmed created ticked or live-reread ticked).
        5. **Pending comments** (rate-limit comment once `now >= retry_until`; every entry in `ceiling_refusals` with `pending_comment=True`):
           - Read `comments = project.board.thread(card.id, LIVE)` once per cycle when any comment is pending, and check `any(c.text.rstrip().endswith(trello.marker(op_id)) for c in comments)`.
           - If absent, post via `project.trello.add_comment(card.id, text, op_id)` (letting `add_comment` append `trello.marker(op_id)` and handle `_write_once` recovery — never pre-appending the marker):
             - **Rate-limit comment:** `text = notify.with_mention(project, card.id, base_text)` (mentioning board admins when `Global Commands` has no card members, or notifying members if someone joined). Includes HTTP method, sanitized path, local timestamp (`messages.local_time(at)`), `Retry-After` if present, re-enable instruction, and recommendation to leave it off or set `turbo_mode=no` if frequent.
             - **Ceiling refusal comment:** plain `text` (no mention) naming the properties file that sets `turbo_mode=no`.
           - Once confirmed present or posted, reload `turbo.json` under `turbo.lock`: for rate-limit, clear `pending_comment = False` only if `rate_limit["op_id"] == op_id`; for `ceiling_refusals`, match by `op_id`, clear `pending_comment = False`, append `action_id` to `handled_refusal_ids` (only `if action_id:`, capped at 50), and drop completed entries (`not pending_untick and not pending_comment`).

### 6.3 `Global Commands` description

Update `messages.GLOBAL_DESC` (used by `settings_setup.ensure_global_card` in `init`, `doctor`, and missing-card creation):
- Replace `"It takes effect within about half a minute, while kankan is running."` with `"It takes effect within one polling cycle, while kankan is running."`
- Add the `Enable turbo mode` paragraph explaining the one-third polling interval reduction, `🟢` (active) vs. `🔴` (off or paused for inactivity), automatic pause after inactivity and resume on user interaction, and automatic disabling with a comment on Trello rate limits.

## 7. `kankan status`, `kankan doctor` and `kankan init`

**Implements F§7.**

- **`kankan/diag.py`:**
  - `diag.status(project)` adds `"turbo": turbo.status_entry(project)`.
  - `turbo.status_entry(project, now=None)` reads `turbo.json` and `project.settings` only (no Trello read), recomputing elapsed/remaining idle minutes against `clock.now()` so `kankan status` is accurate even when kankan is stopped:
    - Precedence: `not configured` (`reason="config"`) → `rate_limit is not None` (`reason="rate_limit"`) → `not board_enabled` (`reason="user"`) → `idle_minutes > 0 and last_activity_at is not None and elapsed >= idle_minutes * 60` (`state="paused", reason="idle"`) → active (`state="on", reason=None`).
    - Clamping & rounding: `elapsed = max(0.0, current - last_activity_at)` when `last_activity_at is not None`; when active with `idle_minutes > 0`, `idle_remaining_minutes = idle_minutes` if `last_activity_at is None` else `max(1, math.ceil((idle_minutes * 60 - elapsed) / 60))`; when paused, `idle_elapsed_minutes = math.floor(elapsed / 60)`.
    - `configured_source`: `project.settings.source("turbo_mode")` (in `status_text` when `reason == "config"`, fall back to `f"{tune.TUNE_DIR}/{tune.LOCAL_FILE}"` if `None`).
    - Returns dict with keys: `configured`, `configured_source`, `board_enabled`, `active`, `state`, `reason`, `idle_minutes`, `last_activity_at` (ISO UTC or `None`), `idle_elapsed_minutes`, `idle_remaining_minutes`, `rate_limit` (`{"at": iso_utc, "method", "path", "retry_after"}` or `None`).
  - `diag.status_text(data)` renders the `Turbo:` line right after `if data.get("usage_reserve"):` (after `Paused:` when no reserve is shown) and before `if data.get("usage"):`, using `messages.STATUS_TURBO_*` templates and `_clock(...)` (machine's local time zone):
    - `Turbo: on` (when `idle_minutes == 0`)
    - `Turbo: on (pauses in {remaining}m if idle)`
    - `Turbo: paused (idle for {elapsed}m)`
    - `Turbo: off (disabled by Trello rate limit at {at})`
    - `Turbo: off`
    - `Turbo: off (disabled by turbo_mode=no in {file})`
- **`kankan/doctor.py`:**
  - Add `"turbo.json"` to `_state_files`.
  - Existing `global-commands-card` check automatically updates `Global Commands` description when outdated (and changes nothing when report-only); existing `settings_problems` check automatically reports invalid `turbo_mode` or `turbo_idle_minutes`.
- **`kankan/init.py`:**
  - Existing `ensure_global_card` call creates `Global Commands` with the updated `GLOBAL_DESC` and no checklist items (with `project.trello.on_rate_limit = None` per §4.2); existing `tune.ensure_structure` adds both settings to both properties files.

## 8. Board requirements

Revise [`aispecs/kanban_requirements.md`](kanban_requirements.md) in the implementing commit:
- **B3:** Document optional `pluginData=true` on the bound board read (falling back to omitting `pluginData` on HTTP 400 or non-list `pluginData`, recorded in `board-capabilities.json` as `board_plugin_data`), returning board-level shared Power-Up entries (`scope`, `access`, `value`).
- **M15 (new, SHOULD):** Read all board actions after an optional ISO timestamp (`GET /1/boards/{id}/actions?filter=all&fields=idMemberCreator,date,type&limit=1000[&since=<date>]`), ordered newest first by date, with response `Date` header, to detect non-kankan board member activity for turbo-mode inactivity pausing. HTTP 400/404 degrades gracefully (retried after 24 hours).
- **C8 / C9 / M1 / M11:** Note `Global Commands`'s `Enable turbo mode 🟢`/`🔴` item creation, renaming, unticking, updated description, notifying rate-limit comment (with operation marker recovery), plain `turbo_mode=no` refusal comment, and M11 `check_item_actions` deduplication.
- **Power-Up section:** Document board-level shared `pluginData` (`turboActivityAt`, written via `t.set("board", "shared", ...)` from `board-buttons` and `card-back-section` with a 30-second per-board throttle and no OAuth, separate from card-level `presenceProbeAt`).

## 9. Test strategy

- **Fake Trello (`tests/fakes/fake_trello.py`):**
  - Support `pluginData=true` on `GET /1/boards/{id}` with `self.board_plugin_data = "serve" | "refuse" | "ignore"` and helper `set_board_plugin_data(board_id, plugin_id, value_dict)`.
  - Support `filter=all` on `GET /1/boards/{id}/actions` returning all recorded board actions (card creates, moves, edits, comments, check-item changes, attachments, member changes) with `self.refuse_board_user_activity = False`.
  - Support injecting HTTP 429 with optional `Retry-After` (seconds or HTTP date) on any endpoint including attachment downloads.
- **Unit & fake-board tests (`tests/test_turbo.py`, new):** Cover all 16 acceptance scenarios of [turbo-mode F§9](turbo-mode_spec_functional.md#9-acceptance-tests):
  - `poll_interval` math (`60→20`, `20→6`, `3→1`, `5→1`, `10→3`, `1→1`, `2→1`), non-polling keys unchanged, timeouts (`fast_window_seconds`, `_horizon`, `failed` back-off, `login_poll_minutes`, `stopall`/`agents_up` slack, `diag.py` `2 * poll` staleness grace) unchanged.
  - Default enabled on new board / upgrade (`init` creates card only, first cycle adds ticked `Enable turbo mode 🟢` at index 0, `pause` items inserted below it), manual toggle, persistence across restarts.
  - `turbo_mode=no` live ceiling, silent initial untick (including when initial untick fails transiently or card is missing on entry — no false refusal comment), one plain refusal comment per distinct user tick (deduplicated across retries/restarts via M11 + marker, pending list preserving earlier comments if a second tick arrives), `no`→`yes` restoration respecting remembered choice and elapsed inactivity (including when toggled while card is missing), fresh board initialized with `turbo_mode=no`.
  - HTTP 429 auto-disable (while active and while paused for inactivity; even when retry succeeds; same-origin attachment download 429 vs. third-party redirect 429 ignored; credential/percent-encoded query redaction; admin mention vs. card members; `Retry-After` deferral including missing-card `_created` gating; stale-tick protection while untick pending; merge-on-save when 429 fires mid-reconcile; lost-response comment recovery via `trello.marker(op_id)`; concurrent 429s across threads/processes producing one comment; stopped-dispatcher read-only command 429 deferred to next cycle; `kankan destroy` and `kankan init` step 13 exclusions; missing/archived card recreated unticked with comment; duplicate cards / archived `kankan` list deferred; re-trigger after user re-tick; local `_RateBucket` pacing does not trigger).
  - User inactivity via board actions (kankan bot actions and `🟢`/`🔴` renames ignored; human actions on user lists wake; event-time vs. observation-time on startup after downtime — old actions don't wake, recent actions while stopped do wake; persistent failure spaces retries via `activity_read_at`; 400/404 graceful fallback).
  - Optional Power-Up presence (`pluginData=true` reading including `members_only=True` cold cache, `board_plugin_data` capability refusal fallback + memberships validation on retry, clock-skew clamping for fast clocks and non-startup `powerup_last_raw is None`, fresh live change from lagging clock, unchanged value on restart does not wake, non-shared or malformed JSON ignored, separation from card-level `presenceProbeAt`).
  - `turbo_idle_minutes` live changes (`0` resumes paused without enabling disabled, `0`→`30` pauses after long idle, equality boundary `<=`, unticking while paused).
  - Item deletion (active and paused), checklist deletion, renaming, emoji-only edits, duplicate matching items, duplicate `Global Commands` cards, write-failure recovery.
  - `kankan status` text & JSON (all states, precedence, ceiling/floor rounding, negative-elapsed clamping, `last_activity_at is None` remaining minutes, local timestamps, line order after `Usage reserve:` and before `Usage:`, recomputed while stopped).
- **Updated existing test modules:** `tests/test_globalcommands.py`, `tests/test_boardreader_reads.py`, `tests/test_boardreader_view.py`, `tests/test_boardreader_actions.py`, `tests/test_static_reads.py` (register `read_board_user_activity` in `READS`), `tests/test_trello.py`, `tests/test_fastpoll.py`, `tests/test_fastpoll_step.py`, `tests/test_dispatcher_cycle.py`, `tests/test_status.py`, `tests/test_tune_settings.py`, `tests/test_doctor.py`, `tests/test_init.py`, `tests/test_destroy_trello.py`, `tests/test_acceptance_index.py` (register all 16 `turbo-mode` scenarios).
- **Power-Up JS tests:** Add `tests/test_powerup_js.py` (skipped cleanly if `node` is unavailable) verifying `connector.js` registers both `board-buttons` (returns `[]`) and `card-back-section`, writes `turboActivityAt` on board/card open, enforces the 30-second per-board throttle, prevents concurrent `inFlight` races across `board-buttons` + `card-back-section`, respects read-only `memberCanWriteToModel('board') === false`, swallows rejected `t.set` promises, registers no `setInterval`, and keeps `section.html` untouched.
- **Live check (manual / live test):** Add a live test in `tests/live/test_trello_live.py` verifying `read_board(..., plugin_data=True)` and `read_board_user_activity(board_id, since=None, limit=5)` against Trello, and verify `site/power-up/` manually on the disposable board after deployment to GitHub Pages.
