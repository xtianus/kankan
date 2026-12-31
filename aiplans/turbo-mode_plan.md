# Implementation plan for turbo mode

Implement [turbo-mode F](../aispecs/turbo-mode_spec_functional.md) and [turbo-mode T](../aispecs/turbo-mode_spec_technical.md) (card `U2hD3ZtS`). Checked against `kankan-agents` at `1b72c72` (`kankan/VERSION` is `0.3.71`; no new polling callers or conflicts affect the plan). Run the focused tests named in each step while working, then `.venv/bin/mypy` and the full parallel suite (`setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal`, or via `kankan suite submit` when `workflow.suite_warden` is true) at the end.

1. **Settings and messages (T§1, T§6.3, T§7).**
   - In [kankan/tune.py](../kankan/tune.py), add `turbo_mode` (`yes`/`no`, default `yes`, `local=True`) and `turbo_idle_minutes` (`int`, `>= 0`, default `30`, `local=True`) under `"Board polling"` right after `fast_window_seconds`.
   - In [kankan/messages.py](../kankan/messages.py), add `TUNE_DESCRIPTIONS` entries for both settings, update `GLOBAL_DESC` (replacing "within about half a minute" with "within one polling cycle" and documenting `Enable turbo mode 🟢`/`🔴`, inactivity pause/resume and Trello rate-limit auto-disable), and add `TURBO_RATE_LIMIT_COMMENT`, `TURBO_CEILING_COMMENT` and `STATUS_TURBO_*` templates.
   - Update [kankan.tune/config.properties](../kankan.tune/config.properties) with the two new commented default entries.
   - Note: `tests/test_acceptance_index.py` checks `docs/user-manual.md`'s Configuration reference table against `tune.SETTINGS`; it passes once step 7 updates `docs/user-manual.md`.
   - Tests: `tests/test_tune_settings.py`, `tests/test_init.py`, `tests/test_doctor.py`.

2. **Trello client, board reader and FakeTrello support (T§4.1, T§5.1, T§5.2).**
   - In [kankan/trello.py](../kankan/trello.py):
     - Add `RateLimitEvent`, `TrelloClient.on_rate_limit`, and `_report_rate_limit` (stripping query string, unquoting percent-encoding and redacting secrets), invoked on HTTP 429 in `_once` and on same-origin (`send_auth`) HTTP 429 in `_download_once` with `Retry-After` parsed (never in `_RateBucket.take`).
     - Add `plugin_data` to `Snapshot` and `decode_snapshot`, add `plugin_data_refused` to `Read`, and support `plugin_data=True` on `_board_read` / `read_board` with independent HTTP 400 fallback (validating `memberships` on the retry-without-`pluginData` 200 response) and non-list `pluginData` fallback.
     - Add `read_board_user_activity(board_id, since, limit=1000)` (`GET /1/boards/{id}/actions?filter=all&fields=idMemberCreator,date,type`).
   - In [kankan/boardreader.py](../kankan/boardreader.py):
     - Add `BOARD_PLUGIN_DATA = "board_plugin_data"` capability in `board-capabilities.json`, pass `plugin_data=self._capable(BOARD_PLUGIN_DATA)` in `_fetch_board` (for both normal and `members_only=True` reads), and record refusal on `read.plugin_data_refused`.
     - Add always-live `board_user_activity(since, limit=1000)`.
   - In [tests/test_static_reads.py](../tests/test_static_reads.py), register `read_board_user_activity` in `READS`.
   - In [tests/fakes/fake_trello.py](../tests/fakes/fake_trello.py):
     - Support `pluginData=true` (`board_plugin_data = "serve" | "refuse" | "ignore"` and `set_board_plugin_data`), `filter=all` on board actions (`refuse_board_user_activity`), and HTTP 429 injection with optional `Retry-After` on all endpoints including downloads.
   - Tests: `tests/test_trello.py`, `tests/test_boardreader_reads.py`, `tests/test_boardreader_view.py`, `tests/test_boardreader_actions.py`, `tests/test_static_reads.py`.

3. **Core turbo state, polling math, rate-limit hook and activity engine (T§2, T§3, T§4, T§5).**
   - Create [kankan/turbo.py](../kankan/turbo.py):
     - State file `<gcd>/kankan/turbo.json` with short lock `<gcd>/kankan/turbo.lock`, strict reload-and-merge-on-save discipline after every Trello I/O (matching `op_id` before clearing pending flags), `is_active`, `poll_interval` (`max(1, base // 3)` for `POLL_KEYS`), `on_rate_limit`, `in_rate_limit_backoff`, `status_entry` (with `elapsed >= 0` clamping, `last_activity_at is None` handling, and `configured_source` fallback), `matches_item`, `observe_activity` (board actions with server-clock anchoring and `activity_read_at` recorded on attempt + Power-Up `turboActivityAt` requiring `scope="board"` and `access="shared"`, always refreshing `powerup_last_raw`, and clamping whenever `startup or prev is None`), `reconcile` and `tick_without_card` (handling both `yes`→`no` and `no`→`yes` ceiling transitions, `ceiling_entered_at` + M11 seeding for pre-existing ticks, `ceiling_refusals` list, `pending_untick`, `restore_tick`, steady-state tick/untick, duplicate matching items, `project.board.thread(card.id, LIVE)` + `trello.marker(op_id)` deduplication with `project.trello.add_comment(card.id, text, op_id)`, and audit logs).
   - In [kankan/project.py](../kankan/project.py), wire `trello.on_rate_limit = partial(turbo.on_rate_limit, project)` inside `Project.open()` (leaving `kankan/destroy.py` unwired).
   - In [kankan/init.py](../kankan/init.py) step 13, set `project.trello.on_rate_limit = None` after `Project.open(paths.repo)` so a 429 during board setup does not disable turbo mode before first use.
   - In [kankan/doctor.py](../kankan/doctor.py), include `"turbo.json"` in `_state_files`.
   - Tests: create `tests/test_turbo.py` covering state persistence, merge-on-save under mid-reconcile 429, math, 429 handling, concurrency, redaction, `destroy`/`init` exclusions, board actions and Power-Up clock-skew logic.

4. **Wire effective polling intervals across callers (T§3.1).**
   - Update [kankan/launcher.py](../kankan/launcher.py) (`Launcher.setting`), [kankan/dispatcher.py](../kankan/dispatcher.py) (`wait_next_cycle` dynamic recomputation resetting `fast_started = now` on `_fast_step` and using `turbo.poll_interval` for `next_title`, plus cycle freshness/poll calls), [kankan/fastpoll.py](../kankan/fastpoll.py) (`_interval`, `settings_interval`, `observe` member freshness — keeping `_duration`, `_horizon` and `failed` back-off configured), [kankan/notify.py](../kankan/notify.py), [kankan/login.py](../kankan/login.py) (keeping `login_poll_minutes` unchanged), [kankan/cards.py](../kankan/cards.py), [kankan/unheld.py](../kankan/unheld.py), [kankan/agentcmds.py](../kankan/agentcmds.py) and [kankan/diag.py](../kankan/diag.py) (keeping `age > 2 * poll` staleness grace thresholds configured while updating `notify.input_members` freshness).
   - Verify `kankan/stopall.py`, `kankan/agents_up.py`, `kankan/fastpoll_titles.py` and `kankan/usage.py` keep configured values.
   - Tests: `tests/test_turbo.py`, `tests/test_fastpoll.py`, `tests/test_fastpoll_step.py`, `tests/test_dispatcher_cycle.py`.

5. **`Global Commands` integration and `kankan status` (T§6, T§7).**
   - Update [kankan/globalcommands.py](../kankan/globalcommands.py):
     - Gate `_created` on `not turbo.in_rate_limit_backoff(project, now)`, run `turbo.tick_without_card` when the `kankan` list is missing or `Global Commands` is unavailable/duplicated, and run `turbo.reconcile` when a single open card exists.
     - Place `TURBO_KEY` at index 0 of `Wanted`, teach `_position` to recognize `turbo.matches_item` as `TURBO_KEY` and return `min(following) - _STEP` (float) when `min(following) <= 0`, return explicit `TURBO_KEY` creation/live-reread confirmation from `_write`/`_create`, apply pending unticks before indicator renames, preserve user-reordered item positions, and post deduplicated comments via `add_comment(card.id, text, op_id)`.
   - Update [kankan/diag.py](../kankan/diag.py): add `"turbo"` to `diag.status` and print the `Turbo:` summary line in `status_text` after `Usage reserve:` (or `Paused:`) and before `Usage:`.
   - Tests: `tests/test_globalcommands.py`, `tests/test_status.py`, `tests/test_turbo.py`, `tests/test_destroy_trello.py`.

6. **Trello Power-Up passive presence (T§5.2).**
   - Update [site/power-up/connector.js](../site/power-up/connector.js) to add `'board-buttons'` (returning `[]`) and trigger throttled (30 s, per-board memory + `sessionStorage` keyed by `t.getContext()?.board`, setting `inFlight` before the async `memberCanWriteToModel('board')` check) `t.set('board', 'shared', 'turboActivityAt', Date.now())` from both `'board-buttons'` and `'card-back-section'` (swallowing write errors, no periodic timers, keeping `section.html` and `presenceProbeAt` unchanged).
   - Add `tests/test_powerup_js.py` to test `connector.js` under a mocked `TrelloPowerUp` environment (skipping cleanly if `node` is absent).
   - Tests: `tests/test_powerup_js.py`.

7. **Acceptance index, live test, documentation, specs and version (T§8, T§9).**
   - Register all 16 `turbo-mode` acceptance scenarios in [tests/test_acceptance_index.py](../tests/test_acceptance_index.py).
   - Add a live Trello read test for `read_board(..., plugin_data=True)` and `read_board_user_activity` in [tests/live/test_trello_live.py](../tests/live/test_trello_live.py).
   - Update [aispecs/kanban_requirements.md](../aispecs/kanban_requirements.md) with B3 `pluginData=true`, M15 board user actions, C8/C9/M1/M11 notes and Power-Up board-level shared data.
   - Update [docs/user-manual.md](../docs/user-manual.md) (documenting turbo mode, settings, `🟢`/`🔴`, inactivity pause, Power-Up presence, shared bot tokens, and explicitly recommending keeping turbo mode on unless automatically disabled often) and [docs/developer-manual.md](../docs/developer-manual.md) (§10 Power-Up capabilities including **Board Buttons** and `pluginData=true` verification).
   - Update [aiknowledge/globalcommands.md](../aiknowledge/globalcommands.md), [aiknowledge/trello.md](../aiknowledge/trello.md) and [aiknowledge/architecture.md](../aiknowledge/architecture.md).
   - Drop `(not implemented)` from the titles of [aispecs/turbo-mode_spec_functional.md](../aispecs/turbo-mode_spec_functional.md) and [aispecs/turbo-mode_spec_technical.md](../aispecs/turbo-mode_spec_technical.md) (and link the technical spec from the functional spec).
   - Increment [kankan/VERSION](../kankan/VERSION) (by one patch version above the integration branch's current value).
   - Run `.venv/bin/mypy`, `tests/test_acceptance_index.py`, and `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal`.

## Affected files

- kankan/turbo.py
- kankan/tune.py
- kankan/messages.py
- kankan/trello.py
- kankan/boardreader.py
- kankan/project.py
- kankan/init.py
- kankan/globalcommands.py
- kankan/dispatcher.py
- kankan/launcher.py
- kankan/fastpoll.py
- kankan/notify.py
- kankan/login.py
- kankan/cards.py
- kankan/unheld.py
- kankan/agentcmds.py
- kankan/diag.py
- kankan/doctor.py
- kankan/VERSION
- kankan.tune/config.properties
- site/power-up/connector.js
- tests/fakes/fake_trello.py
- tests/test_turbo.py
- tests/test_notify.py
- tests/test_question_cards.py
- tests/test_limit_reassign.py
- tests/test_limits.py
- tests/test_powerup_js.py
- tests/test_globalcommands.py
- tests/test_boardreader_reads.py
- tests/test_boardreader_view.py
- tests/test_boardreader_actions.py
- tests/test_static_reads.py
- tests/test_trello.py
- tests/test_fastpoll.py
- tests/test_fastpoll_step.py
- tests/test_dispatcher_cycle.py
- tests/test_status.py
- tests/test_tune_settings.py
- tests/test_doctor.py
- tests/test_init.py
- tests/test_destroy_trello.py
- tests/test_acceptance_index.py
- tests/live/test_trello_live.py
- aispecs/turbo-mode_spec_functional.md
- aispecs/turbo-mode_spec_technical.md
- aispecs/kanban_requirements.md
- aiplans/turbo-mode_plan.md
- aiknowledge/globalcommands.md
- aiknowledge/trello.md
- aiknowledge/architecture.md
- docs/user-manual.md
- docs/developer-manual.md
