# kankan Trello Power-Up and card-open fast polling — implementation plan

Implements [trello-power-up functional](../aispecs/trello-power-up_spec_functional.md) and [trello-power-up technical](../aispecs/trello-power-up_spec_technical.md).

The current integration branch already includes Turbo mode and the waiting title prefix. Preserve the board-level Turbo activity signal and the existing waiting-title projection while adding card-level presence.

## 1. Pre-implementation live verification on the authorized test board

Before implementing the fast-poll trigger (required by card `yecoQbdR`), verify against the authorized disposable board (`available6`) using the existing bot credentials:
- `GET /1/boards/{id}?cards=open&card_pluginData=true` returns the kankan Power-Up's card `pluginData` in one board read without per-card requests;
- `GET /1/boards/{id}/plugins?filter=enabled` returns the enabled Power-Up's `id`, `name` and `iframeConnectorUrl` (record exact observed fields in `aiknowledge/trello.md`; if Trello restricts private Workspace app fields for the bot, note the exact response shape and confirm discovery tier behaviour before step 4);
- Power-Up `t.set()` shared card writes do not advance the card's `dateLastActivity` (record observation in `aiknowledge/trello.md`).

Files: `aiknowledge/trello.md` (initial live observations).

## 2. Automatic Pages-only Power-Up (`site/power-up/`) and JS unit tests

Implement automatic 15-second presence refresh in `site/power-up/`:
- Add `site/power-up/presence.js` implementing the reload-loop-safe controller (`presenceAt` in `card`/`shared` scope, `t.getContext()` board/card IDs, sticky `memberCanWriteToModel('card')` observer guard and `t.card('closed')` check, `inFlight`/`pendingSync` reentrancy guard, per-board/per-card `localStorage` throttle with optimistic pre-write and compare-and-restore on failure, safe `t.get()` fallback when storage is blocked, `REFRESH_INTERVAL_MS = 15000` with `MAX_JITTER_MS = 2000` and `force=true` remote-future-skew handling, `visibilitychange` pause/immediate foreground resume and hidden-reload guard, `pagehide`/`beforeunload` cleanup leaving the timestamp intact).
- Add `site/power-up/section.js` (wrapping `window.localStorage` access in `try/catch`), replace the manual `#probe` button in `site/power-up/section.html` with the quiet status element, and adjust `site/power-up/connector.js` height to `40`.
- Extend the existing Turbo connector tests with offline Node-driven tests in `tests/test_powerup_js.py` covering reload-loop prevention (with working and throwing `localStorage` and throwing getter), per-card/per-board isolation, missing context IDs, concurrent views, unload preservation, sticky observer guard, archived cards, reentrancy, background-tab pause/resume/hidden reload, remote future clock skew, and compare-and-restore transient write failure.

Tests: `.venv/bin/python -m pytest -q tests/test_powerup_js.py`.
Files: `site/power-up/connector.js`, `site/power-up/section.html`, `site/power-up/section.js`, `site/power-up/presence.js`, `tests/test_powerup_js.py`.

## 3. Configuration setting, Trello client, BoardReader and fake Trello

Add configuration and board-read support (independently runnable and green):
- Add `fast_poll_power_up_id` (`power_up_id` kind: empty, exact lowercase `off`, or `[A-Za-z0-9_-]+` rejecting non-lowercase `off`, `local=True`) to `kankan/tune.py`, add/update descriptions in `kankan/messages.py`, and regenerate the config reference table in `docs/user-manual.md` in the same step so `test_config_reference_matches_settings` stays green.
- Add `PluginData`, `BoardPlugin`, `PluginsRead`, `Card.plugin_data`, `Snapshot.sent_at`, `Snapshot.has_card_plugin_data`, `Read.card_plugin_data`, `Read.card_plugin_data_refused`, `card_plugin_data` parameter and 400 capability isolation (including `_memberships_valid` on step-1 retry) on `TrelloClient._board_read`/`read_board` (retry without the card flag first, then retain Turbo’s board-level and membership fallback), and `TrelloClient.read_board_plugins` in `kankan/trello.py`.
- Update `kankan/boardreader.py`: add `CARD_PLUGIN_DATA` capability in `board-capabilities.json`, optional `wants_plugin_data` callback, `card_plugin_data: bool` cache-miss check on `board.json`, `"plugins"` cache unit in `board_plugins()` with 24-hour unsupported cooldown enforced inside its fetch function (even under `LIVE`/`KANKAN_TEST_NO_CACHE=1`), and preserve B3 `plugin_data` inside `_apply()` when patching a card from a fresher C1 card unit.
- Update `tests/test_static_reads.py` (`READS` includes `read_board_plugins`), `tests/fakes/fake_trello.py` (`card_pluginData=true`, `card_plugin_data` refusal mode, `/plugins?filter=enabled`, helpers), and `aispecs/kanban_requirements.md` (B3, B10, M13, Power-Up section) in the same commit.
- Add unit tests in `tests/test_trello.py`, `tests/test_boardreader_reads.py`, and `tests/test_config.py`.

Tests: `.venv/bin/python -m pytest -q tests/test_static_reads.py tests/test_trello.py tests/test_boardreader_reads.py tests/test_config.py tests/test_acceptance_index.py`.
Files: `kankan/tune.py`, `kankan/messages.py`, `kankan/trello.py`, `kankan/boardreader.py`, `docs/user-manual.md`, `aispecs/kanban_requirements.md`, `tests/test_static_reads.py`, `tests/fakes/fake_trello.py`, `tests/test_trello.py`, `tests/test_boardreader_reads.py`, `tests/test_config.py`.

## 4. Power-Up discovery, presence freshness and expanded fast-poll windows

Implement Power-Up resolution, presence observation, `project.py` wiring and the expanded active-list scope:
- In `kankan/fastpoll.py`, add `match_kankan_plugin`, `resolve_power_up` (always called outside `fast-poll.lock`), zero-HTTP/lock-free `plugin_data_wanted`, `ambiguous_power_up`, and `extract_presence_ms` with the 30-second future-skew tolerance (capped to current time; rejected beyond 30 s) and `snap.sent_at` anchoring so cached snapshots never slide expiry.
- Wire `wants_plugin_data=lambda: fastpoll.plugin_data_wanted(project)` in `kankan/project.py`.
- Expand `classify_card` / `is_eligible_card` to all active unarchived kankan lists (`Normalization` only when `cfg.normalization` is true, `Analysis`, `Implementation`, `Review`, `Integration`, `Blocked`, and setting/control/`Global Commands`/`Login` in `kankan`, excluding `Done`, archived lists, `Alerts`, `Instructions`, unrecognized `kankan` cards and misplaced control cards).
- Update `fast-poll.json` schema (`_load` with `math.isfinite`, all five kinds, nullable `noticed_at`, `presence_at`, `presence_origin`, `discovered_power_up_id`, `ambiguous_power_up`, `plugins_unsupported_logged`, `suppressed_presence`) and `drop_window()` (recording `suppressed_presence` when a `KANKAN_KINDS` card leaves `kankan`).
- Decouple presence evaluation (with first-discovery `LIVE` snapshot refresh) from M13 rate-limiting and M13 refusal inside `observe(project, cards_or_snapshot)` while keeping M13 working across the expanded scope when the Power-Up is absent or disabled.
- Add `open_windows_meta`, `wait_interval`, `login_interval`, and `needs_dispatcher_cycle` (parsing `refs/agent-card/<id>` blobs via `cards.Record.from_blob`); surface `fast_poll_power_up_ambiguous` in `kankan/diag.py` (`kankan status`).

Tests: `.venv/bin/python -m pytest -q tests/test_fastpoll.py tests/test_powerup_presence.py tests/test_status.py`.
Files: `kankan/fastpoll.py`, `kankan/project.py`, `kankan/diag.py`, `kankan/messages.py`, `tests/test_powerup_presence.py`, `tests/test_fastpoll.py`, `tests/test_status.py`.

## 5. Dispatcher, launcher, login and title-indicator integration

Wire fast-poll observation, acceleration and title projection across all callers:
- Update `kankan/boardsettings.py` (`poll` reads `snapshot` once, passes full `Snapshot` to `fastpoll.observe`, accepts `observe=True`) and `kankan/dispatcher.py` (`_settings` calls `fastpoll.observe(project, cycle.snapshot)` before `boardsettings.poll(project, observe=False)`; `wait_next_cycle` wakes early when `fastpoll.needs_dispatcher_cycle(project)` is true while still honouring `title_due` before `effective_deadline`; transient failures in `_read`, `control_cards`, `global_commands` or `settings` trigger `fastpoll.failed` when windows are open).
- Update `kankan/fastpoll.py` (`_check_windows` handles `GLOBAL_COMMANDS` when `actor is not None` inside `try/except KankanError`).
- Update `kankan/launcher.py`, `kankan/forward.py`, `kankan/qa.py`, `kankan/screenwatch.py`, `kankan/limit_reassign.py`, and `kankan/login.py` to use `fastpoll.wait_interval` / `fastpoll.login_interval` with `last_*` / `last_card` clamping (including `qa_resume_record` retries) so opening a window accelerates held-card and `Login` polls immediately while sharing the board cache and comment log.
- Update `kankan/fastpoll_titles.py` (`reconcile` accepts `archived_lists`, `_reconcile_one` uses `fastpoll.open_windows_meta` and `fastpoll.is_eligible_card`, wraps `list_info` in retryable error handling, and passes `presence_at` to `drop_window`), `kankan/login.py` (reading journal *after* `settings_cards(..., LIVE)` for `effective_name`). Preserve the existing title projection in `deps.Evaluator` and `dispatcher._overlap_reports`.

Tests: `.venv/bin/python -m pytest -q tests/test_fastpoll_step.py tests/test_fastpoll_titles.py tests/test_dispatcher_cycle.py tests/test_login.py tests/test_settingtree_board.py`.
Files: `kankan/boardsettings.py`, `kankan/dispatcher.py`, `kankan/fastpoll.py`, `kankan/fastpoll_titles.py`, `kankan/launcher.py`, `kankan/forward.py`, `kankan/qa.py`, `kankan/screenwatch.py`, `kankan/limit_reassign.py`, `kankan/login.py`, `tests/test_fastpoll_step.py`, `tests/test_fastpoll_titles.py`, `tests/test_dispatcher_cycle.py`, `tests/test_login.py`, `tests/test_powerup_presence.py`.

## 6. Documentation, acceptance index, version bump and live checks

- Update `docs/developer-manual.md` §10 (Pages-only automatic presence, Workspace testing enablement, discovery vs `fast_poll_power_up_id`, cadence & brief-open behaviour, disposable-board verification steps with an explicit heading matching `LIVE_CHECKS[("trello-power-up", 11)]`), `docs/user-manual.md` §9.5 prose, and `aiknowledge/trello.md`.
- Drop `(not implemented)` from `aispecs/trello-power-up_spec_functional.md`, `aispecs/trello-power-up_spec_technical.md`, and `aiplans/trello-power-up_plan.md`.
- Update `tests/test_acceptance_index.py` (add `trello-power-up` §11 tests 1–11 with test 11 in `LIVE_CHECKS`, and keep `ACCEPTANCE["fast-poll"][8]` aligned with the updated test) and add live API checks in `tests/live/test_trello_live.py`.
- Raise `kankan/VERSION` above the integration branch at implementation time and verify `python3 -I kankan.tune/check-version.py kankan-agents`.
- Run `.venv/bin/mypy` and the live acceptance checks on `available6`. Use the refreshed kankan test policy after committing, with focused runs delegated to partners when available and any full suite submitted to the suite warden.

Tests: `.venv/bin/mypy`, the tests selected by kankan, `python3 -I kankan.tune/check-version.py kankan-agents`, and live verification on `available6`.
Files: `docs/developer-manual.md`, `docs/user-manual.md`, `aiknowledge/trello.md`, `aispecs/trello-power-up_spec_functional.md`, `aispecs/trello-power-up_spec_technical.md`, `aiplans/trello-power-up_plan.md`, `tests/test_acceptance_index.py`, `tests/live/test_trello_live.py`, `kankan/VERSION`.

## Affected files

- aiknowledge/architecture.md
- aiplans/trello-power-up_plan.md
- aiknowledge/trello.md
- aispecs/board-reads_spec_technical.md
- aispecs/fast-poll_spec_technical.md
- aispecs/kanban_requirements.md
- aispecs/trello-power-up_spec_functional.md
- aispecs/trello-power-up_spec_technical.md
- docs/developer-manual.md
- docs/user-manual.md
- kankan/VERSION
- kankan/boardreader.py
- kankan/boardsettings.py
- kankan/diag.py
- kankan/dispatcher.py
- kankan/fastpoll.py
- kankan/fastpoll_titles.py
- kankan/forward.py
- kankan/launcher.py
- kankan/limit_reassign.py
- kankan/login.py
- kankan/messages.py
- kankan/project.py
- kankan/qa.py
- kankan/screenwatch.py
- kankan/trello.py
- kankan/tune.py
- site/power-up/connector.js
- site/power-up/presence.js
- site/power-up/section.html
- site/power-up/section.js
- tests/fakes/fake_trello.py
- tests/live/test_trello_live.py
- tests/test_acceptance_index.py
- tests/test_agy_quota_resume.py
- tests/test_boardreader_reads.py
- tests/test_config.py
- tests/test_dispatcher_cycle.py
- tests/test_fastpoll.py
- tests/test_fastpoll_cadence.py
- tests/test_fastpoll_step.py
- tests/test_fastpoll_titles.py
- tests/test_inspector_dispatch.py
- tests/test_limit_reassign.py
- tests/test_login.py
- tests/test_powerup_js.py
- tests/test_powerup_presence.py
- tests/test_static_reads.py
- tests/test_status.py
- tests/test_trello.py
- tests/test_tune_settings.py
- tests/test_waiting_prefix.py
