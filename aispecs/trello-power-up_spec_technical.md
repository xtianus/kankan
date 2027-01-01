# kankan Trello Power-Up and card-open fast polling — technical specification

Implements [trello-power-up F§1–§11](trello-power-up_spec_functional.md). Changes [fast-poll T§1–§7](fast-poll_spec_technical.md), [fast-poll-indicator T§2–§4](fast-poll-indicator_spec_technical.md#2-ownership-and-title-updates), [board-reads T§5, T§7](board-reads_spec_technical.md#5-the-board-read), [operations T§2.5, T§6, T§9.1](workflowops_spec_technical.md#25-settings), [agents T§5.2, T§6.1–§6.2, T§8](workflowagents_spec_technical.md#61-process), [turbo-mode T§5.2 and T§9](turbo-mode_spec_technical.md#52-optional-power-up-passive-presence) (the connector keeps turbo mode's board-level `turboActivityAt` signal; `section.html` loses its `presenceProbeAt` probe) and [kanban requirements](kanban_requirements.md) (B3, B10, M13, Power-Up section).

Turbo mode ([turbo-mode T§3, T§5.2](turbo-mode_spec_technical.md#3-effective-polling-intervals)) already reads the board-level `pluginData=true` in B3 (`Snapshot.plugin_data`, `Read.plugin_data_refused`, capability `board_plugin_data`) and scales `poll_seconds`, `wait_poll_seconds`, `settings_poll_seconds` and `fast_poll_seconds` through `turbo.poll_interval`. This feature adds the **card-level** `card_pluginData=true` beside it, under distinct names, and every interval below is the turbo-scaled one.

## 1. Static Power-Up on GitHub Pages (`site/power-up/`)

**Implements F§1–§2.** Static files live under `site/power-up/` and are published to `https://xtianus.github.io/kankan/power-up/` by `.github/workflows/pages.yml` when changes land on `main`. No backend service, Cloudflare Worker or OAuth 2.0 flow is added.

### 1.1 Files and connector

- `site/power-up/index.html`: unchanged connector entry point loading `https://p.trellocdn.com/power-up.min.js` and `./connector.js`.
- `site/power-up/connector.js`: retains the 30-second per-board throttle for `turboActivityAt`. Both capabilities suppress repeat invocations in the same tab within 20 seconds of the previous invocation, using memory and tab-scoped sessionStorage. The board-button guard is per board and the card-back guard is per board and card. This keeps presence-triggered redraws from counting as Turbo activity. The first invocation in a separate tab can still report activity. The section uses height `40`, title `kankan`, the existing icon and `t.signUrl('./section.html')`.
- `site/power-up/icon.svg`: unchanged icon.
- `site/power-up/section.html`: replaces the manual `#probe` button with a minimal status container (`<p id="status" role="status"></p>`) and loads `https://p.trellocdn.com/power-up.min.js`, `./presence.js` and `./section.js`. It removes default margins and uses 12 px text with a 16 px line height, allowing two lines in the 40 px frame.
- `site/power-up/presence.js`: pure dual-environment module (`module.exports` under Node for offline unit tests, `window.KankanPresence` in the browser) implementing the presence controller.
- `site/power-up/section.js`: thin browser bootstrap that safely resolves `window.localStorage` inside a `try/catch` (passing `null` when the getter itself throws `SecurityError` in strict iframe contexts), creates the controller with `window.TrelloPowerUp.iframe()`, `document`, `storage`, `Date.now`, `setTimeout`, `clearTimeout`, `Math.random`, and renders status text into `#status`.

### 1.2 Shared card data, guards and reload-loop prevention

- **Data contract:** `t.set('card', 'shared', 'presenceAt', timestampMs)` where `timestampMs` is `Date.now()` (finite positive Unix epoch milliseconds). Using `card` scope keeps each card isolated and far below Trello's 4,096-character scope/visibility limit. Replaces `presenceProbeAt`. It is independent of the board-level `turboActivityAt`, which the connector (not the section iframe) writes; a section remount caused by any Trello data change, including that board-level write, goes through the same throttled mount flow below and writes nothing within the refresh interval.
- **Constants:** `PRESENCE_KEY = 'presenceAt'`, `REFRESH_INTERVAL_MS = 15000`, `MAX_JITTER_MS = 2000`, `STORAGE_PREFIX = 'kankan:presence:'`, `MAX_FUTURE_SKEW_MS = 5000`.
- **Context & storage key:** Read `boardId` and `cardId` from `t.getContext()` (`ctx.board` and `ctx.card`). Only use browser storage when both are non-empty strings, forming `kankan:presence:<boardId>:<cardId>` (never falling back to `undefined`). All `storage.getItem`, `storage.setItem`, and `storage.removeItem` calls are wrapped in `try/catch` so blocked or throwing browser storage degrades cleanly to Trello's shared data.
- **Observer and archive guards:** On mount and before each write, await `t.memberCanWriteToModel('card')` and check `await t.card('closed')` (catching errors safely). If the viewer cannot write, set a sticky `readonly = true` flag, emit `readonly`, publish nothing, and schedule no timers (subsequent `visibilitychange` events leave `readonly` intact and do not overwrite status with `paused`). If `card.closed` is true, clear the status, publish nothing and schedule no timers. The `t.render` callback rechecks a card last seen archived or a check already in progress, allowing reporting to resume after a restore. Showing the tab again also rechecks the card.
- **Visibility guard:** If `document.visibilityState === 'hidden'` (or `document.hidden`), clear any pending timer, emit `paused` (unless `readonly`), and publish nothing—including when Trello reloads the iframe while the tab is hidden. Listen to `visibilitychange`: becoming hidden pauses immediately; becoming visible immediately invokes `sync()`.
- **Reentrancy protection:** Track `inFlight` and `pendingSync` flags, and clear any active timer at the start of `sync()`. If `sync()` is called while an earlier `sync()` is awaiting Trello promises, set `pendingSync = true` and return; when the active call finishes, run one follow-up `sync()` if `pendingSync` is set and not disposed/hidden/readonly. A visibility pause or page departure abandons the current check so a late result cannot set status or schedule another refresh.
- **Mount / `sync({ force = false })` flow (preventing reload loops and clock-skew stalls):**
  1. Abort if `disposed`, `readonly`, or hidden; check `t.memberCanWriteToModel('card')` and `t.card('closed')`.
  2. Read `localTs` from `localStorage` (0 if unavailable, invalid, `<= 0`, or `> now + MAX_FUTURE_SKEW_MS`).
  3. Read `trelloTs` from `await t.get('card', 'shared', PRESENCE_KEY)` (catching errors as 0; valid iff finite number `> 0`).
  4. **Remote future-skew handling:** If `!force` and `trelloTs > now + MAX_FUTURE_SKEW_MS`: do **not** write immediately (avoiding a cross-view ping-pong reload loop) and do **not** stall for the full skew; schedule a timer for `REFRESH_INTERVAL_MS + jitter` that invokes `sync({ force: true })` (which still respects `localTs` if this browser profile just wrote, so a reload never loops, and stores the retry deadline when local storage is available so repeated section remounts do not restart the wait).
  5. Compute `effectiveTs` as the newest valid timestamp among `localTs`, the current section’s own last write, and `trelloTs` when the retry is unforced.
  6. If `effectiveTs > 0` and `now - effectiveTs < REFRESH_INTERVAL_MS`:
     - `delay = Math.min(REFRESH_INTERVAL_MS, Math.max(0, REFRESH_INTERVAL_MS - (now - effectiveTs)))`.
     - Schedule next `sync({ force: false })` after `delay + Math.floor(random() * MAX_JITTER_MS)` (never earlier than `delay`), emit `active`, and return **without writing**.
  7. Otherwise (`effectiveTs === 0` or `now - effectiveTs >= REFRESH_INTERVAL_MS`):
     - Re-check `!disposed`, `!readonly`, and not hidden after any awaited calls.
     - Capture `prevRaw` from `localStorage` (string or `null`) and `writeTs = now()`.
     - Optimistically write `String(writeTs)` to `localStorage` **before** awaiting `t.set(...)`, preventing a reload race where Trello remounts the iframe before `.then()` executes.
     - If reading shared data failed and storage cannot retain the timestamp, defer the first write on this mount by one refresh interval. This keeps a remount from publishing immediately again.
     - Call `await t.set('card', 'shared', PRESENCE_KEY, writeTs)`.
     - On success: emit `active` and schedule next `sync({ force: false })` after `REFRESH_INTERVAL_MS + jitter`.
     - On failure: compare-and-restore `localStorage` only if the current stored value still equals `String(writeTs)` (calling `removeItem` when `prevRaw === null`, otherwise `setItem(key, prevRaw)` so a newer write from another tab in the same profile is never clobbered), emit `error`, and schedule retry after `REFRESH_INTERVAL_MS + jitter`.
- **Reload outcome:** When `t.set()` triggers Trello's card-back section reload, the freshly mounted iframe observes `localTs == writeTs` (when storage works) and `trelloTs == writeTs` (even when storage is blocked), takes step 6, writes nothing, and schedules the next refresh in ~15 seconds.
- **Close / unload:** The `pagehide` listener suspends presence and clears the pending timer. A persisted `pageshow` resumes presence. These listeners perform **no** `t.set()` or `t.remove()`, leaving the last timestamp in place so concurrent views keep refreshing and a final view's timestamp ages out naturally.

## 2. Configuration (`kankan/tune.py`, `kankan/messages.py`)

**Implements F§3, F§8.** Add one `Board polling` setting to `tune.SETTINGS`, its description in `messages.TUNE_DESCRIPTIONS`, and its row in `docs/user-manual.md` (verified by `test_config_reference_matches_settings`):

| Key | Values | Default | Local | Kind |
|---|---|---|---|---|
| `fast_poll_power_up_id` | Trello Power-Up ID, `off` to disable, or empty to discover the enabled kankan Power-Up | `""` | yes | `power_up_id` |

- Parsing in `tune._parse`: `kind == "power_up_id"` accepts `""` (auto-discover), exact lowercase `"off"` (disabled), or a non-empty identifier matching `^[A-Za-z0-9_-]+$` while **rejecting** non-lowercase spellings of `"off"` (i.e. `raw.lower() == "off"` and `raw != "off"` raises `ValueError` so `"OFF"`/`"Off"` is reported as invalid rather than silently treated as a pinned Power-Up ID). Not in `STRICT_KEYS`: invalid values fall back to `""` and are reported in `project.settings.problems()` (`kankan status` and `kankan doctor`).
- Update `messages.TUNE_DESCRIPTIONS["fast_poll_seconds"]` and `["fast_window_seconds"]` to reflect the expanded active-list scope and card-open presence trigger, and regenerate `docs/user-manual.md`'s config reference table in the same commit as the `tune.py` change.

## 3. Board read, plugin discovery and caching (`kankan/trello.py`, `kankan/boardreader.py`, `kankan/project.py`)

**Implements F§1, F§3, F§7.**

### 3.1 Data models (`kankan/trello.py`)

- `PluginData` (frozen dataclass): `plugin_id: str`, `value: str`, `scope: str = "card"`, `access: str = "shared"`.
- `BoardPlugin` (frozen dataclass): `id: str`, `name: str`, `connector_url: str`.
- `PluginsRead` (frozen dataclass): `plugins: list[BoardPlugin]`, `refused: bool = False`.
- `Card` gains `plugin_data: list[PluginData] = field(default_factory=list)`. `_card()` decodes `data.get("pluginData")` when it is a list, keeping entries that are dicts with non-empty string `idPlugin` and string `value` (preserving `scope` and `access` strings when present, defaulting to `""` if omitted by the API).
- `Snapshot` gains `sent_at: Optional[float] = None` (populated by `decode_snapshot` with `sent_at`) and `has_card_plugin_data: bool = False` (true when the board read included `card_pluginData=true`). Its existing board-level `plugin_data` (turbo mode) is unchanged.
- `Read` gains `card_plugin_data_refused: bool = False` and `card_plugin_data: bool = False` (retaining `refused` for `board_memberships` / `nested_comments` and turbo mode's `plugin_data_refused` for `board_plugin_data`).

### 3.2 B3 with `card_pluginData=true`

- `_board_read(board_id, members=False, retry=True, plugin_data=False, card_plugin_data=False)` and `read_board(board_id, members=False, retry=True, plugin_data=False, card_plugin_data=False)` keep turbo mode's parameters and order and add `card_plugin_data` last (keyword); `_board_read` returns a fifth element, `card_plugin_data_refused`, and `read_board` also sets `Read.card_plugin_data` (whether the answer came from a request with `card_pluginData=true`):
  - `members=True` adds `idMembers` to `card_fields` and `memberships=all&memberships_member=true&memberships_member_fields=username`.
  - `plugin_data=True` adds the board-level `pluginData=true` (turbo mode, unchanged).
  - `card_plugin_data=True` adds `card_pluginData=true`.
- **Optional card data refusal:** `card_pluginData` is dropped first, then turbo mode's existing chain runs unchanged:
  1. When a request with `card_plugin_data=True` receives HTTP 400, 401 or 403, retry the same request without `card_pluginData` (keeping `members` and `plugin_data`). If 200: `card_plugin_data_refused=True`, `card_plugin_data=False`, preserving whether the refusal came from HTTP 400 or a permission refusal (HTTP 401 or 403), and the answer is validated as usual (`_memberships_valid`, non-list board `pluginData`).
  2. If that retry is also 400, continue with turbo mode's chain as if `card_pluginData` had never been asked (drop `pluginData`, then `members`), with `card_plugin_data_refused=False` so the next read independently tests `card_plugin_data`. A 401 or 403 from the retry surfaces as a credentials error.
  - When `retry=False` (`members_only` fetch in `BoardReader`), `BoardReader` passes `card_plugin_data=False` so a 400 tests only what turbo mode's chain tests; the `board.json` it stores carries `card_plugin_data: false` and is a cache miss for a reader that wants card data (below).
  - A nested card whose `pluginData` is missing or not a list decodes with empty `plugin_data`; it is never a refusal.
- **`BoardReader` persistence and `_fetch_board()`:**
  - Add capability `CARD_PLUGIN_DATA = "card_plugin_data"` in `<gcd>/kankan/board-capabilities.json` alongside `nested_comments`, `board_memberships` and turbo mode's `board_plugin_data`.
  - In `_fetch_board(members_only=False)`: pass `card_plugin_data=self._capable(CARD_PLUGIN_DATA) and wants_plugin_data()` (and `False` with `members_only`); persist `CARD_PLUGIN_DATA` with its HTTP status whenever `read.card_plugin_data_refused` is true, independently of `read.refused` (`BOARD_MEMBERSHIPS`) and `read.plugin_data_refused` (`BOARD_PLUGIN_DATA`). A refusal from HTTP 400 stays permanent until `<gcd>/kankan/board-capabilities.json` is deleted; a permission refusal (HTTP 401 or 403) is logged once when recorded as `card_plugin_data_refused` in the project audit log and expires after `UNSUPPORTED_RETRY` (24 hours), after which `card_pluginData=true` is tried again. Older records without a status also expire after 24 hours. Store `card_plugin_data: bool` in the `board.json` cache document (`_store_all` / `_load` preserve `read.card_plugin_data`). Unbound readers (`init`, `destroy`) and `board_payload()` never send `card_pluginData=true`.
- **Cache-miss check on `card_plugin_data`:** In `BoardReader._board(fresh)`, when `wants_plugin_data()` is `True` and `CARD_PLUGIN_DATA` is not refused, a cached `board.json` whose stored `card_plugin_data` flag is `False` is treated as a cache miss (matching how `BoardReader.members()` treats a `board.json` lacking `memberships`), ensuring switching `fast_poll_power_up_id` on or activating discovery takes effect on the next `snapshot()` without waiting for the old cache to expire.
- **Snapshot patching preservation:** In `BoardReader._apply(snap, card_id, card)` (used at both patch call sites in `snapshot()`), when replacing an existing open card in `snap.cards[card_id]` with a fresher `card` whose `plugin_data` is empty while the replaced card had non-empty `plugin_data`, copy the board card's `plugin_data` onto `card` so C1 reads never erase Power-Up timestamps from B3.

### 3.3 Board plugin discovery (`GET /1/boards/{id}/plugins?filter=enabled`)

- `TrelloClient.read_board_plugins(board_id) -> Read`: requests `GET /1/boards/{id}/plugins?filter=enabled`.
  - HTTP 400, 401, 403 or 404: returns `Read([], sent_at, response_date, refused=True)`. Authentication errors on the ordinary board read still surface.
  - HTTP 200 with a JSON list: returns `Read(payload, sent_at, response_date)`. Malformed non-list payload raises `TRELLO_ERROR`.
- `BoardReader.board_plugins(fresh: Freshness) -> PluginsRead`:
  - Uses cache unit `"plugins"` (`board-cache/plugins.json`) under its own fetch lock `board-plugins.fetch.lock`.
  - Inside its fetch function (matching `_refresh_log` in `boardreader.py`), check any stored `"plugins"` document first: if `unsupported` is `True` and `sent_at - checked_at < UNSUPPORTED_RETRY` (24 hours), return the stored unsupported record without hitting Trello—even under `LIVE` or `KANKAN_TEST_NO_CACHE=1`. After 24 hours, probe again.
  - Decodes each dict entry into `BoardPlugin(id, name, connector_url)` where `name` falls back to `(entry.get("listing") or {}).get("name", "")` and `connector_url` is `entry.get("iframeConnectorUrl", "")`.
- Add `"read_board_plugins"` to `tests/test_static_reads.py`'s `READS` tuple so only `BoardReader` calls it.

### 3.4 Zero-HTTP `wants_plugin_data` wiring (lock-free and test-safe)

- `BoardReader.__init__` accepts an optional `wants_plugin_data: Optional[Callable[[], bool]] = None`.
- `Project.open` wires `wants_plugin_data` to `lambda: fastpoll.plugin_data_wanted(project)`.
- **`fastpoll.plugin_data_wanted(project)` performs ZERO Trello HTTP requests and takes NO `fast-poll.lock`:** it reads only `project.settings` (`fast_window_seconds > 0` and `fast_poll_power_up_id`) and, when `fast_poll_power_up_id == ""`, checks the cached `discovered_power_up_id` field stored in `fast-poll.json` (`_load(project)`).
  - Consequently, `BoardReader.snapshot()` NEVER issues an unexpected `/plugins` HTTP request (keeping `launcher.board_ready()`, `kankan reconcile`, `kankan card read`, and all existing `BoardReader` tests—including under `KANKAN_TEST_NO_CACHE=1`—completely unaffected and preserving `board-reads T§2.4`'s single-fetch-lock invariant).
  - Plugin discovery (`board_plugins(max_age(poll_seconds))`) runs exclusively inside `fastpoll.observe()` (outside `fast-poll.lock`, §5.3). When `observe()` discovers a Power-Up ID for the first time (transitioning `discovered_power_up_id` from `None` to a non-empty ID) and the snapshot it was handed had `snap.has_card_plugin_data == False`, `observe()` saves the discovered ID and reads one fresh `snapshot(LIVE)` (with `card_pluginData=true`, catching transient errors cleanly) so even the first poll cycle after enabling the Power-Up immediately detects open cards. On every subsequent read, `plugin_data_wanted()` already sees `discovered_power_up_id` locally and includes `card_pluginData=true` in the single B3 read.

## 4. Power-Up resolution and timestamp parsing (`kankan/fastpoll.py`)

**Implements F§3, F§5, F§7.**

- `CANONICAL_CONNECTOR_URL = "https://xtianus.github.io/kankan/power-up/index.html"`
- `PRESENCE_KEY = "presenceAt"`, `MAX_FUTURE_SKEW_SECONDS = 30.0`.
- **URL normalization (`_norm_url`):** `urllib.parse.urlsplit`; lowercase scheme and hostname, omit default port (`443` for `https`, `80` for `http`), drop query and fragment, keep path.
- **Discovery matching (`match_kankan_plugin`):** Given enabled `BoardPlugin` entries with non-empty `id`:
  1. Tier 1: `_norm_url(p.connector_url) == _norm_url(CANONICAL_CONNECTOR_URL)`.
  2. Tier 2: `p.name.strip().lower() == "kankan"` and `urlsplit(p.connector_url).path.endswith("/power-up/index.html")`.
  3. Tier 3: `p.name.strip().lower() == "kankan"`.
  At the first tier with at least one match: a single match returns `(plugin.id, [])`; multiple matches return `(None, sorted(ids))` (ambiguous). No match returns `(None, [])`.
- **`resolve_power_up(project) -> PowerUpResolution(plugin_id, discovered_id, ambiguous_ids, unsupported)` (called outside `fast-poll.lock`):**
  - `fast_window_seconds <= 0` or `fast_poll_power_up_id == "off"` → `(None, None, [], False)`, sends no plugin read.
  - `fast_poll_power_up_id` non-empty → `(raw, None, [], False)`, sends no plugin read.
  - `fast_poll_power_up_id == ""` → calls `project.board.board_plugins(max_age(project.settings.get("poll_seconds")))` inside `try/except KankanError`:
    - On transient `NETWORK_ERROR`/`TRELLO_ERROR`: logs `fast_poll_plugins_failed` once per process per episode, defers retries for one polling interval, and falls back to the previously stored `discovered_power_up_id` from `_load(project)` so a temporary plugin-endpoint outage does not break presence reads.
    - On `refused`: returns `(None, None, [], True)` (logged once via `fast_poll_plugins_unsupported`).
    - On success: runs `match_kankan_plugin(read.plugins)` and returns `(plugin_id, plugin_id, ambiguous_ids, False)`.
- **Timestamp extraction (`extract_presence_ms(card, plugin_id)`):**
  - Iterates `card.plugin_data` where `entry.plugin_id == plugin_id`, `entry.scope in ("", "card")`, and `entry.access in ("", "shared")`.
  - Parses `json.loads(entry.value)` (ignoring non-JSON or non-dict values).
  - Accepts `value = obj.get("presenceAt")` iff `isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value > 0`.
  - Returns `max` valid value across matching entries, or `None`.
- **Freshness & expiry mapping (cached-snapshot safe):**
  - Anchor local time: `read_at = snap.sent_at` when observing a `Snapshot` with `sent_at is not None` (else `time.time()`), so a cached snapshot's `response_date` is always paired with that snapshot's own send time rather than a later wall-clock time—preventing cached reads from sliding `presence_origin` forward or resurrecting expired timestamps.
  - Reference server time: `ref_now = response_date.timestamp()` when `response_date is not None`, else `read_at`.
  - `age = ref_now - (presence_ms / 1000.0)`.
  - Fresh iff `-MAX_FUTURE_SKEW_SECONDS <= age < duration`.
  - Clamped age: `clamped_age = max(0.0, age)` (so tolerated future timestamps up to 30 s ahead never extend expiry beyond `fast_window_seconds`).
  - Local origin: `origin = read_at - clamped_age`.

## 5. Expanded window state and observation (`kankan/fastpoll.py`)

**Implements F§4–§5, F§7.**

### 5.1 Window kinds and eligibility

- Window kinds: `SETTINGS = "settings"`, `CONTROL = "control"`, `GLOBAL_COMMANDS = "global_commands"`, `LOGIN = "login"`, `WORKFLOW = "workflow"`. `KANKAN_KINDS = (SETTINGS, CONTROL, GLOBAL_COMMANDS, LOGIN)`. `ALL_KINDS = (*KANKAN_KINDS, WORKFLOW)`.
- Active workflow list IDs (`_workflow_list_ids(project)`): `{project.cfg.lists[k] for k in ("analysis", "impl", "review", "integration", "blocked") if project.cfg.lists.get(k)}`, adding `project.cfg.lists["normalization"]` **only when `project.cfg.normalization` is true and `"normalization"` is in `project.cfg.lists`**.
- `classify_card(project, card, *, journal, judged_ids, control_ids, control_names, archived_lists) -> Optional[tuple[str, str]]`:
  - Returns `None` if `card.closed`, `card.board_id != project.cfg.board_id`, or `card.list_id in archived_lists`.
  - If `card.list_id == project.cfg.lists["kankan"]`:
    - `name = fastpoll_titles.effective_name(card, journal)`.
    - Returns `None` if `name in (boardconfig.ALERTS_TITLE, boardconfig.INSTRUCTIONS_TITLE)`.
    - Returns `(CONTROL, name)` if its ID or ordinary title identifies a registered control card; `(SETTINGS, name)` if `name.strip() in boardconfig.BY_TITLE or card.id in judged_ids`; `(GLOBAL_COMMANDS, name)` if `name == boardconfig.GLOBAL_TITLE`; `(LOGIN, name)` if `name == boardconfig.LOGIN_TITLE`; otherwise `None`.
  - If `card.list_id in _workflow_list_ids(project)`:
    - Returns `None` if its ID or ordinary title identifies a registered control card.
    - Returns `(WORKFLOW, fastpoll_titles.effective_title(project, card, journal))`.
  - Otherwise (`Done`, disabled `Normalization`, non-kankan lists): returns `None`.
- Export `is_eligible_card(project, card, *, expected_kind=None, archived_lists=()) -> bool` so `fastpoll_titles` shares the exact same rule:
  - Classifies `card` via `classify_card(...)`; returns `False` if `None`.
  - When `expected_kind` is given: if `expected_kind in KANKAN_KINDS`, requires the current kind to be in `KANKAN_KINDS` (closing the window if moved out of `kankan`); if `expected_kind == WORKFLOW`, requires the current kind to be `WORKFLOW` (closing the window if moved into `kankan` or `Done`).

### 5.2 State schema (`<gcd>/kankan/fast-poll.json`)

`_number(value)` enforces `isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)`.

Each entry of `windows[card_id]` (loaded in `_load` for `kind in ALL_KINDS` whenever `noticed_at` is a finite number OR both `presence_at` and `presence_origin` are finite numbers):
- `kind`: one of `ALL_KINDS`;
- `name`: ordinary logical card name;
- `noticed_at`: `float | None` (local wall-clock time of the M13 read that noticed user activity);
- `presence_at`: `float | None` (latest accepted `presenceAt` epoch ms);
- `presence_origin`: `float | None` (local wall-clock origin `read_at - clamped_age` corresponding to `presence_at`);
- `opening_id`: `str` (preserved across extensions and refreshes, regenerated on a new opening).

Top-level additions to `fast-poll.json` (loaded/validated in `_load`):
- `discovered_power_up_id`: `str | None` (latest discovered ID when `fast_poll_power_up_id == ""`, read locally by `plugin_data_wanted()`);
- `ambiguous_power_up`: `list[str]` (empty unless discovery matched >1 app; surfaced by `diag.status` without Trello calls);
- `plugins_unsupported_logged`: `bool` (logs `fast_poll_plugins_unsupported` once);
- `suppressed_presence`: `dict[str, float]` (`card_id -> presence_at_ms` suppressed when a `KANKAN_KINDS` card leaves `kankan` or when an expired window’s last stamp is still fresh by server time because of the future-skew clamp).

**Expiry calculation (`_open`):** For each window, `base = max(v for v in (record.get("noticed_at"), record.get("presence_origin")) if v is not None)`. `expires_at = base + duration`. A window is open iff `duration > 0` and `expires_at > now`. Backward compatibility: existing records with `noticed_at` only load seamlessly; legacy records with only `activity_at` are dropped as before.

**`drop_window(project, card_id, why, *, presence_at=None)`:** When closing a window whose `record["kind"] in KANKAN_KINDS` with `why == "left"`, records `max` of any existing `record.get("presence_at")` and `presence_at` into `suppressed_presence[card_id]`, so a drop triggered by `fastpoll_titles._reconcile_one()` before `observe()` still prevents immediate reopening as a `WORKFLOW` window from the old `kankan`-list timestamp.

### 5.3 Observation flow (`observe(project, cards_or_snapshot, *, response_date=None)`)

- Accepts either a `Snapshot` (production callers: `dispatcher`, `boardsettings.poll`, `fastpoll.step`, providing all open cards, `snapshot.lists` archived state, `snapshot.response_date`, `snapshot.sent_at`, and `snapshot.has_card_plugin_data`) or an `Iterable[Card]` (backward-compatible for existing unit tests).
- **Phase 1 (outside `fast-poll.lock` — no Trello I/O under locks):**
  1. Check `duration = _duration(project)`. If `duration > 0`, resolve Power-Up via `resolution = resolve_power_up(project)` (which may call `board_plugins(max_age(poll_seconds))` under `board-plugins.fetch.lock`, never holding `fast-poll.lock`).
  2. If `resolution.discovered_id` is non-empty, the previously stored `discovered_power_up_id` was `None`, and we were given a `Snapshot` with `snap.has_card_plugin_data == False`, persist `discovered_power_up_id` under `fast-poll.lock` and fetch one fresh `snap = project.board.snapshot(LIVE)` when the capability is available, so the first discovery cycle can see `pluginData`. During fast-poll back-off, keep the last discovery decision and defer both these reads.
  3. Build `watched = _watched(project, cards, archived_lists=archived_lists)`.
- **Phase 2 (under `fast-poll.lock` — local state update & presence evaluation):**
  1. If `duration <= 0`: close all windows (`why="off"`), clear `ambiguous_power_up` and `discovered_power_up_id`, save, unlock, reconcile titles (`list(snap.cards.values())` or `observed_cards`), return.
  2. Persist discovery metadata (`discovered_power_up_id`, `ambiguous_power_up`, logging `fast_poll_power_up_ambiguous` once per distinct sorted ID list and `fast_poll_plugins_unsupported` once).
  3. Drop expired windows (`why="expired"`), windows absent from `watched` (`why="left"`), and windows whose recorded `kind in KANKAN_KINDS` while `watched[card_id][0] not in KANKAN_KINDS` (or `kind == WORKFLOW` while `watched[card_id][0] != WORKFLOW`) (`why="left"`, recording the card's current/recorded `presence_at` into `suppressed_presence` for `KANKAN_KINDS` leaving `kankan`).
  4. Prune `suppressed_presence`: drop entries whose card is absent from `watched` or, when the snapshot has the wanted card data, whose extracted `presenceAt` is missing or already expired (`age >= duration`).
  5. **Presence trigger (independent of M13 rate-limit and M13 refusal):** If `not backing_off` and `resolution.plugin_id` is set, inspect `extract_presence_ms(card, resolution.plugin_id)` for every card in `watched`. For each fresh timestamp `ts_ms` strictly greater than `suppressed_presence.get(card_id, 0)`:
     - Clear any `suppressed_presence` entry for `card_id`.
     - If no window (or existing window expired at `read_at`): open window with `noticed_at=None, presence_at=ts_ms, presence_origin=origin, opening_id=uuid4().hex`, log `fast_poll_open(..., trigger="presence")`.
     - If already open: update `name`; only if `record.get("presence_at") is None or ts_ms > record["presence_at"]`, advance `presence_at = ts_ms` and `presence_origin = max(record.get("presence_origin") or origin, origin)`. Unchanged timestamps never move `presence_origin`.
  6. Reserve `read_at` for M13 if due (`read_at` at least the smallest of `fast_poll_seconds`, `wait_poll_seconds` and `settings_poll_seconds` old), not backed off, and M13 not `unsupported`; save state and release `fast-poll.lock`.
- **Phase 3 (outside `fast-poll.lock` — M13 activity trigger, independent of Power-Up presence):**
  - If M13 was reserved in Phase 2 step 6: run `project.board.board_activity(...)` and `notify.input_members(...)`, re-acquire `fast-poll.lock`, and for each counted member action on any card in `watched` younger than `_horizon(project, duration)` (`fast_window_seconds + settings_poll_seconds + wait_poll_seconds`), clear `suppressed_presence[card_id]` and open or extend the card's window (`noticed_at = max(old_noticed_at, read_at)`, keeping `opening_id` when already open and unexpired).
- **Phase 4 (outside all locks):** Run `fastpoll_titles.reconcile(project, observed_cards, archived_lists=archived_lists)` where `observed_cards = list(snap.cards.values())` (or `list(kankan_cards)` for iterable callers).

## 6. Fast-poll scheduling, launchers, dispatcher and title projection

**Implements F§6–§7.**

### 6.1 Shared helpers (`kankan/fastpoll.py`)

- `open_windows_meta(project: Project, now: Optional[float] = None) -> dict[str, tuple[str, str]]`: returns `card_id -> (opening_id, kind)` for each open window (used by `fastpoll_titles._reconcile_one` alongside existing `open_openings`).
- Every interval here is turbo-scaled: `_interval(project)` is already `turbo.poll_interval(project, "fast_poll_seconds")`, and the normal interval is `turbo.poll_interval(project, "wait_poll_seconds")` (written `wait` below).
- `wait_interval(project: Project, card_id: str) -> int`: returns `min(_interval(project), wait)` when `card_id` has an open window and `not backing_off(project)`, else `wait`.
- `login_interval(project: Project) -> float`: returns `float(min(_interval(project), wait))` when any open window has `kind == LOGIN` and `not backing_off(project)`, else `float(wait)` (today's `login.Coordinator.interval()` value).
- `needs_dispatcher_cycle(project: Project) -> bool`: returns `False` when `backing_off(project)`; otherwise `True` iff any open window has `kind in (GLOBAL_COMMANDS, LOGIN)` or has `kind == WORKFLOW` and its card is unheld (reads `project.refs.read(card_ref(card_id))`, parses via `cards.Record.from_blob(value.meta)` inside `try/except KankanError`, and checks `record.holder` via `instances.liveness(project, record.holder) == "alive"`).

### 6.2 Dispatcher (`kankan/dispatcher.py`, `kankan/boardsettings.py`)

- **`boardsettings.poll(project, interval=None, *, observe=True)`:** fetches `snap = project.board.snapshot(max_age(interval))` once, builds `SettingsRead` for `kankan_list(project)` from `snap` (identical to `settings_cards` with zero extra reads), runs `_judge` and `tree_step`, and when `observe=True` calls `fastpoll.observe(project, snap)`.
- **`dispatcher._settings(cycle)`:** calls `fastpoll.observe(project, cycle.snapshot)` first (observing all active lists from `cycle.snapshot` on every regular cycle with zero extra B3 reads; note `_control_cards` does not refresh `cycle.snapshot` beforehand, and any newly created control card is picked up on the next poll), then calls `boardsettings.poll(project, observe=False)` even when the observation raises a `KankanError`. Observation errors are logged and fast checks back off. If `boardsettings.poll` returns a transient `KankanError` while windows are open, call `fastpoll.failed(project, error)`.
- **Transient failure back-off in `dispatcher.cycle()` and `dispatcher.main()`:** when a transient `NETWORK_ERROR`/`TRELLO_ERROR` occurs in `dispatcher.main()` (`_read`) or inside `cycle()`'s `control_cards`, `global_commands`, or `settings` steps while `fastpoll.windows(project)` is non-empty, call `fastpoll.failed(project, err)` so early cycle wake backs off cleanly to `wait_poll_seconds`.
- **`dispatcher.wait_next_cycle(project, actor, report, next_title)`:** keeps its current loop, which recomputes `deadline = started + turbo.poll_interval(project, "wait_poll_seconds")` on each 1-second tick and also ends on `stop_requested` or `readings_ended(project, report)`:
  - When `fastpoll.needs_dispatcher_cycle(project)` is true, the tick's deadline becomes `min(deadline, started + turbo.poll_interval(project, "fast_poll_seconds"))`; reaching it returns at once so `dispatcher.main` runs the next `cycle()` at the fast interval (without a redundant `_fast_step` on that tick). A `title_due` *before* that deadline still runs `_fast_step(project, actor)` as today.
  - Otherwise the loop is unchanged: `_fast_step(project, actor)` every fast interval (and on `title_due`).
- **`fastpoll._check_windows(project, actor)`:** passes `snap` (the full `Snapshot`) to `observe(project, snap)`, backing off fast checks on observation errors. It runs `boardsettings.poll(project, interval=interval, observe=False)` for `SETTINGS`, `controlcards.ticks(..., only=controls)` for `CONTROL`, and—when `actor is not None` and any `GLOBAL_COMMANDS` window is open—`globalcommands.run(project, snap)` inside `try/except KankanError` (calling `failed(project, err)` on `TRANSIENT`).

### 6.3 Launchers and held-card pollers (`kankan/launcher.py`, `kankan/forward.py`, `kankan/qa.py`, `kankan/screenwatch.py`, `kankan/limit_reassign.py`, `kankan/login.py`)

- Add `Launcher.card_poll_interval() -> int`: calls `fastpoll.wait_interval(self.project, self.task["card"])` when `self.task` is set, else `self.setting("wait_poll_seconds")` (which is already turbo-scaled).
- Track last poll monotonic timestamps (`last_board_check`, `last_comment_poll`, `last_reconcile_check`, `last_cleanup_retry`, `last_keys_poll`, `last_reassign_poll`) alongside `next_*` so that when a fast-poll window opens mid-wait, `now >= min(next_*, last_* + interval)` fires within `fast_poll_seconds` instead of waiting out the remaining `wait_poll_seconds` timer.
- Use `interval = launcher.card_poll_interval()` for both scheduling and `BoardReader` freshness (`max_age(interval)`) in:
  - `launcher.board_check` (also driving `suitewait.board_step`, `HOLD`, moves, `question` label, and `delivery_label_removed`);
  - `launcher.reconcile_step`, `launcher.retry_delivery_cleanup`, and `launcher.qa_resume_record` retries;
  - `forward.step`, `forward.poll`, `forward.has_new_input`;
  - `qa.waiting_poll`;
  - `screenwatch._keys_poll`;
  - `limit_reassign.poll`.
- In `login.Coordinator`: update `interval()` (today `float(turbo.poll_interval(self.project, "wait_poll_seconds"))`) to return `fastpoll.login_interval(self.project)`, and track `self.last_card = 0.0` so `card_step()` checks `if now < min(self.next_card, self.last_card + self.interval()): return`, waking immediately when a `LOGIN` fast-poll window opens mid-wait.
- **Shared budget:** All launchers share `<gcd>/kankan/board-cache/` (`board.json` and `log.json`). Because `BoardReader` serves concurrent `max_age(fast_poll_seconds)` callers from one fetch under its fetch locks, multiple simultaneously open held cards share one snapshot and one board comment-log refresh per `fast_poll_seconds`.

### 6.4 Title indicator and ordinary-name projection (`kankan/fastpoll_titles.py`, `kankan/login.py`, `kankan/diag.py`)

- **`fastpoll_titles.reconcile(project, observed_cards=None, *, archived_lists=None)` and `_reconcile_one`:**
  - Use `fastpoll.open_windows_meta(project, now)` to obtain `(opening_id, window_kind)` per card.
  - Check eligibility via `fastpoll.is_eligible_card(project, fresh, expected_kind=window_kind, archived_lists=archived)`. When `archived_lists` is not passed by the caller (for example during a standalone `title_due` reconcile), use the shared board snapshot at the effective `poll_seconds` interval to look up that list and keep its card presence. Use a live snapshot when a card has moved out of the kankan list and presence data is needed to suppress the old signal *inside* the existing retryable `try/except KankanError` block so transient errors schedule a retry rather than aborting `reconcile()`.
  - When dropping an ineligible window, pass `presence_at=fastpoll.extract_presence_ms(fresh, ...)` (if available) to `fastpoll.drop_window(project, card_id, why)` so `suppressed_presence` is recorded for moved `kankan`-list cards.
- **`kankan/login.py` (the `Login` card lookups that compare `c.name == messages.LOGIN_TITLE`, in `Coordinator` and the module-level lookup):** read `journal = fastpoll_titles.view(self.project)` *after* `settings_cards(..., LIVE)` returns (preserving the `recent_removal` fence), and compare `fastpoll_titles.effective_name(c, journal) == messages.LOGIN_TITLE`.
- `dispatcher._overlap_reports` and `deps.Evaluator` already project the blocker and target titles through `fastpoll_titles.effective_title` ([waiting-prefix T§](waiting-prefix_spec_technical.md)); they need no change.
- **`kankan/diag.py` (`status`):** read `fastpoll.ambiguous_power_up(project)` (from `fast-poll.json`, zero Trello requests), include `"fast_poll_power_up_ambiguous": [...]` in JSON output, and print a human-readable warning naming the matching IDs and `fast_poll_power_up_id` when non-empty.
- **No effect on setting-card quiet period:** `fastpoll.observe` never alters `board-settings.json` activity baselines or `noticed_at` for presence refreshes. Confirm during plan §1 live verification that Trello Power-Up `t.set()` writes do not advance `dateLastActivity` on the card (if Trello ever did advance it, record it in `aiknowledge/trello.md` and handle it before proceeding).

## 7. Board requirements, knowledge base, documentation and version

**Implements F§8.**

- **`aispecs/kanban_requirements.md`** (updated in the same commit as the Trello client/boardreader changes, per `AGENTS.md`):
  - **B3:** beside turbo mode's board-level `pluginData=true`, document optional `card_pluginData=true` on the bound board reader when Power-Up presence is active, and its 400/401/403 fallback (dropped first, before `pluginData` and memberships) recorded as `card_plugin_data` in `board-capabilities.json` (HTTP 400 permanent; HTTP 401/403 logged and retried after 24 hours).
  - **B10 (SHOULD — Board enabled Power-Ups):** `GET /1/boards/{id}/plugins?filter=enabled` returning enabled Power-Ups with `id`, `name`, `iframeConnectorUrl` (refusal 400/401/403/404 falls back gracefully; pinning `fast_poll_power_up_id` bypasses discovery).
  - **M13:** widen documented scope from setting/control cards to all active kankan lists (excluding `Done`, archived lists, `Alerts`, `Instructions`, and unrecognized `kankan` cards).
  - **Power-Up section:** keep the board-level `turboActivityAt` bullet and replace the card-level one-write probe bullet with the implemented automatic presence contract (`card-back-section`, `t.memberCanWriteToModel('card')`, `t.card('closed')`, `t.get`/`t.set('card', 'shared', 'presenceAt', ...)`, reload-on-write behaviour).
- **`aiknowledge/trello.md`:** record live-observed `GET /1/boards/{id}/plugins?filter=enabled` response shape for private Workspace Power-Ups and live-observed `presenceAt` refresh & `dateLastActivity` behaviour on the disposable board.
- **`docs/developer-manual.md` §10:** update from one-write probe to implemented Pages-only automatic presence, Workspace enablement for testing, auto-discovery vs `fast_poll_power_up_id`, refresh cadence & brief-open analysis, and end-to-end live verification procedure (with an explicit subsection heading referenced by `LIVE_CHECKS[("trello-power-up", 11)]`).
- **`docs/user-manual.md` §9.5 & Appendix B:** update fast-poll prose and config reference table.
- **`kankan/VERSION`:** bump version above the integration branch (`0.3.82` when this plan was checked) for the changes inside `kankan/`.

## 8. Test strategy

**Implements F§9, F§11.**

### 8.1 Fake Trello (`tests/fakes/fake_trello.py`)

- Beside the board-level `pluginData=true` support turbo mode added, support `card_pluginData=true` on `GET /1/boards/{id}` returning per-card `pluginData: [{id, idPlugin, idModel, scope, access, value}]` when set via helper `set_card_plugin_data(card_id, plugin_id, value, *, scope="card", access="shared")`.
- Add `self.card_plugin_data = "serve"` mode (`"serve"`, `"refuse"` returning 400 when `card_pluginData=true`, `"ignore"` returning 200 without `pluginData`).
- Support `GET /1/boards/{id}/plugins` (honouring `filter=enabled`) with helper `add_board_plugin(board_id, plugin_id, name, connector_url, *, enabled=True)` and `self.refuse_board_plugins = False` (400/404).

### 8.2 Offline automated tests

- **Browser Power-Up logic tests (`tests/test_powerup_js.py`, which turbo mode created for `connector.js`):** keep turbo mode's connector tests, updating the expected `card-back-section` height to `40`, and replace `test_section_html_probe_unchanged` with a check that `section.html` loads `presence.js` and `section.js`, has no `#probe` button and writes neither `presenceProbeAt` nor `turboActivityAt`. Add tests that run Node against `site/power-up/presence.js` with mocked `t`, `document`, `localStorage`, and fake clock (skipped cleanly without `node`, like turbo mode's):
  - immediate write on open, no second write across 3+ simulated iframe reloads (both with working `localStorage` and with `localStorage` throwing `SecurityError`, plus `section.js` getter throwing `SecurityError`);
  - per-board, per-card `localStorage` key isolation (and safe bypass when `t.getContext()` omits IDs);
  - concurrent views on the same card across two controllers sharing fake Trello state (closing view 1 leaves timestamp intact and view 2 continues refreshing);
  - `pagehide` suspends presence and stops timers without clearing Trello data, and a persisted `pageshow` resumes it;
  - observer (`memberCanWriteToModel('card') -> false`) never calls `t.set`, reports `readonly`, and stays `readonly` across hide/show; archived card (`t.card('closed') -> true`) publishes nothing;
  - background tab (`visibilityState = 'hidden'`) pauses refreshes, stays paused if reloaded while hidden, and refreshes immediately on returning visible when `>= 15s` elapsed (or after remaining throttle when `< 15s`);
  - reentrant `sync()` calls during awaited Trello promises never double-write;
  - remote clock skew far ahead (`trelloTs > now + 5s`) waits one ~15s cycle then refreshes via `force=true` without stalling or ping-pong looping;
  - transient `t.set` rejection compare-and-restores `localStorage` (`removeItem` for `null`, preserving newer writes from another tab), emits `error`, and retries on the next 15-second cycle.
- **BoardReader & Trello tests (`tests/test_trello.py`, `tests/test_boardreader_reads.py`):**
  - B3 sends `card_pluginData=true` only when `wants_plugin_data()` returns `True` (zero extra `/plugins` or `card_pluginData` requests in existing `BoardReader` / `KANKAN_TEST_NO_CACHE=1` paths);
  - cached `board.json` with `plugin_data=False` is treated as a cache miss once `want_plugins` turns `True`;
  - 400 refusal isolation between `board_memberships` (including `_memberships_valid` on step-1 retry) and `card_plugin_data`, persisted independently in `board-capabilities.json`;
  - `snapshot()` preserves B3 `plugin_data` inside `_apply()` at both patch sites when a fresher C1 card unit lacks `plugin_data`;
  - `board_plugins` caching at `poll_seconds`, 400/401/403/404 unsupported caching respected even under `LIVE`/`KANKAN_TEST_NO_CACHE=1` and retried after 24 hours;
  - static read guard (`tests/test_static_reads.py`) updated with `read_board_plugins`.
- **Config, presence & discovery tests (`tests/test_config.py`, `tests/test_powerup_presence.py`, `tests/test_status.py`):**
  - `fast_poll_power_up_id` parsing (`""`, `"off"`, valid ID, rejecting `"OFF"`/`"Off"` and whitespace/bad chars with fallback to `""` and `status`/`doctor` reporting);
  - discovery tiers 1/2/3, case-insensitive `kankan`, first-discovery immediate snapshot refresh, ambiguity logging + `kankan status` reporting, disable on board taking effect after `poll_seconds`, transient `/plugins` outage fallback to cached ID;
  - pinned `fast_poll_power_up_id` ignoring other Power-Ups, `off` stopping reads and letting open windows expire naturally, `fast_window_seconds=0` immediate close;
  - malformed JSON, missing/non-numeric/negative/NaN/`>30s` future timestamps ignored; `0..30s` future timestamps accepted and capped to current time;
  - cached snapshot (`snap.sent_at` + `snap.response_date`) does not slide `presence_origin` or resurrect expired timestamps;
  - repeated polls with unchanged `presenceAt` never extend expiry; newer `presenceAt` extends expiry keeping `opening_id`; wall-clock expiry during Trello outage followed by `🔥 ` cleanup on recovery;
  - setting-card 10-second quiet period unaffected by presence refreshes.
- **Expanded scope, titles & acceleration tests (`tests/test_fastpoll.py`, `tests/test_fastpoll_step.py`, `tests/test_fastpoll_titles.py`, `tests/test_dispatcher_cycle.py`, `tests/test_login.py`, `tests/test_powerup_presence.py`):**
  - opening or commenting/ticking/unticking on cards in `Normalization` (when `cfg.normalization` is true), `Analysis`, `Implementation`, `Review`, `Integration`, `Blocked`, `Global Commands`, `Login`, setting cards and control cards opens/extends windows and adds `🔥 `;
  - `Done`, archived lists, non-kankan lists, `Alerts`, `Instructions`, unrecognized `kankan` cards, archived cards, `cfg.normalization=False`, and misplaced control cards never open windows;
  - moving a `kankan`-list card out of `kankan` (whether detected by `observe()` or by `fastpoll_titles._reconcile_one()` via `drop_window()`) closes its window and suppresses immediate reopen from its old timestamp; moving a workflow card to `Done` closes its window even while open in Trello;
  - `Normalization` `🔥 ✅ Card` lifecycle (`HOLD` removal, manual `✅ ` removal, expiry) and `kankan reconcile --fix`; `Login` recognition under `🔥 `; overlap/dependency title projection;
  - dispatcher early wake in `wait_next_cycle` for unheld workflow / `Global Commands` / `Login` windows (including `title_due` before `effective_deadline`, and back-off on transient errors in both `_read` and non-fatal steps);
  - launcher fast-poll interval (`fastpoll.wait_interval`) with `last_*` clamping for `board_check` (`HOLD`, moves, `Stop test suite`), `forward`, `qa`, `qa_resume_record`, `screenwatch`, `limit_reassign`, and `login.Coordinator` (`last_card` clamping);
  - multi-window shared request count across launchers and dispatcher;
  - update `fast-poll` F§9 test 8 (`tests/test_fastpoll.py`) and `tests/test_acceptance_index.py` (adding `trello-power-up` section 11 tests 1–11, mapping test 11 in `LIVE_CHECKS` to an exact heading in `docs/developer-manual.md`, and keeping `ACCEPTANCE["fast-poll"][8]` aligned).

### 8.3 Live verification (disposable board `available6` and `tests/live/test_trello_live.py`)

- **Pre-implementation live gate (card requirement):** Before implementing the fast-poll trigger, verify on the authorized disposable board (`available6`) with the bot's credentials that:
  1. the **kankan** Power-Up is enabled and readable via `GET /1/boards/{id}?cards=open&card_pluginData=true` (one board read);
  2. `GET /1/boards/{id}/plugins?filter=enabled` returns the enabled Power-Up's `id`, `name` and `iframeConnectorUrl` (recording the exact observed fields in `aiknowledge/trello.md`; if Trello omits private Workspace apps or `iframeConnectorUrl` from `/plugins` for a bot, adjust discovery accordingly before proceeding);
  3. writing shared card `pluginData` via `t.set()` does not advance `dateLastActivity` on the card.
- **Post-implementation live acceptance check (F§11 Test 11):** On `available6` with the updated `site/power-up/` published on GitHub Pages, verify automatic refresh in one board read, multi-session different cards & duplicated card, close/browser-quit expiry, observer access, iframe reloads without loops, blocked storage, background-tab pause & foreground resume, discovery vs disabled opt-out, default (`60s`) vs short (`10s`) window cadence with brief opens, and card-open/comment/checkbox fast-poll triggers.
- Add a live API test in `tests/live/test_trello_live.py` verifying `read_board(..., card_plugin_data=True)` (together with turbo mode's `plugin_data=True`) and `read_board_plugins(...)` against the live test board.
- Run `.venv/bin/mypy` (must exit 0) and the full test suite (`setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal`).
