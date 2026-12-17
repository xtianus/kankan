# Implementation plan for the fast-poll window on setting and control cards

Implement [fast-poll F§1–§10](../aispecs/fast-poll_spec_functional.md) and [fast-poll T§1–§7](../aispecs/fast-poll_spec_technical.md). Each step keeps the suite green. Run the focused tests named in a step while working on it, then `.venv/bin/mypy` and the full parallel suite at the end.

1. **Settings.** Add `fast_poll_seconds` (int, ≥ 1, default 3, local) and `fast_window_seconds` (int, ≥ 0, default 30, local) to `SETTINGS` in [tune.py](../kankan/tune.py) under `Board polling`, with their descriptions in [messages.py](../kankan/messages.py). Add both rows to the settings table and a short paragraph on the window next to the polling keys in [user-manual.md](../docs/user-manual.md). Run the layout maintenance on [kankan.tune/config.properties](../kankan.tune/config.properties) so it lists both keys commented out. Tests: `tests/test_tune_settings.py`, `tests/test_properties.py`, `tests/test_acceptance_index.py::test_config_reference_matches_settings`.

2. **Activity read and fake.** Add `TrelloClient.read_board_activity` (T§2) in [trello.py](../kankan/trello.py), returning the actions and the response date, and the always-live `BoardReader.board_activity` delegate in [boardreader.py](../kankan/boardreader.py). In [fake_trello.py](../tests/fakes/fake_trello.py), serve the board-wide read with the combined filter (`since`, `limit`, newest first, both action kinds with `idMemberCreator`, `data.card.id`, `data.checkItem`) and add a switch that answers 400. Add the SHOULD row and the endpoint mapping to [kanban_requirements.md](../aispecs/kanban_requirements.md) in the same commit as the client call. Add the shape check to [test_trello_live.py](../tests/live/test_trello_live.py). Tests: new cases in `tests/test_trello_v02.py` and `tests/test_fake_trello_actions.py`.

3. **Window state and observation.** Create [fastpoll.py](../kankan/fastpoll.py) with the state file and its flock, `windows`, `observe`, `settings_interval`, the back-off and the `unsupported` handling (T§3, T§4). Keep it fully annotated and under the global mypy checks. Tests: new `tests/test_fastpoll.py` with the unit cases of T§7.

4. **Settings poll.** In [boardsettings.py](../kankan/boardsettings.py), let `poll` take an optional `interval` (default `fastpoll.settings_interval(project)`), return whether its read succeeded, and call `fastpoll.observe` with the read's cards after a successful read. Callers that ignored the result keep doing so. Tests: `tests/test_phase_settings.py` (unchanged behaviour outside a window) and new integration cases in `tests/test_fastpoll.py` for F§9 tests 1–4, 7 and 11.

5. **Control-card ticks.** Give `controlcards.ticks` an optional `only: frozenset[str] | None` restricting the cards handled (T§5 step 4). Nothing else changes. Tests: `tests/test_controlcards.py`.

6. **Fast step and its callers.** Add `fastpoll.step` (T§5). In [dispatcher.py](../kankan/dispatcher.py), run it from the sleep loop of `main` every `fast_poll_seconds` while windows are open, catching `NETWORK_ERROR` and `TRELLO_ERROR` like the cycle and keeping the stop-request check. In [launcher.py](../kankan/launcher.py), shorten `next_duties` in `fallback_duties` while a settings window is open and no back-off is in force. Tests: dispatcher-loop cases in `tests/test_fastpoll.py` for F§9 tests 5, 6, 8, 9 and 10 (requests counted on the fake's log), and `tests/test_dispatcher_cycle.py` and `tests/test_launcher_process.py` unchanged.

7. **Status.** Add the `fast_poll` data and text line to `diag.status` in [diag.py](../kankan/diag.py) (T§6). Tests: `tests/test_status.py` for F§9 test 12.

8. **Index, documents, version.** Add the `fast-poll` entry (section 9, tests 1–12, naming the test functions) to [test_acceptance_index.py](../tests/test_acceptance_index.py). Update [workflow.md](../aiknowledge/workflow.md) or [architecture.md](../aiknowledge/architecture.md) with the window state and the fast step, and [trello.md](../aiknowledge/trello.md) once the live shape is observed. Note the live check of a real window in the [developer manual's live release check](../docs/developer-manual.md#35-live-run-with-real-agents). Increment [kankan/VERSION](../kankan/VERSION). Drop "(not implemented)" from both specification titles once done.

9. **Verification.** `.venv/bin/mypy` exits 0. Run `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal` and get a green run. If a tmux e2e test times out under load, rerun it alone and on the base before calling it a regression.

## Plan check

Checked against `kankan-agents` at `37a3eb7` (unchanged since the analysis, VERSION 0.2.65). The anchors hold: `boardsettings.poll` takes its interval from `settings_poll_seconds` in one place and logs `settings_read_failed` instead of raising, so step 4 replaces that line and turns the log into a returned failure; `BoardReader.settings_cards` returns every open card of the `kankan` list, control cards included, so its cards are the `kankan_cards` that `observe` needs; `dispatcher.main` sleeps in 1-second slices until `wait_poll_seconds` with the stop-request check, which is where step 6 runs the fast step; `Launcher.fallback_duties` sets `next_duties` from `settings_poll_seconds` in one place; `controlcards.ticks(project, snapshot, actor)` and `notify.input_members(project, fresh)` have the signatures the plan assumes.

## Affected files

- kankan/tune.py
- kankan/messages.py
- kankan/trello.py
- kankan/boardreader.py
- kankan/fastpoll.py
- kankan/boardsettings.py
- kankan/controlcards.py
- kankan/dispatcher.py
- kankan/launcher.py
- kankan/diag.py
- kankan/VERSION
- kankan.tune/config.properties
- tests/fakes/fake_trello.py
- tests/live/test_trello_live.py
- tests/test_fastpoll.py
- tests/test_fastpoll_step.py
- tests/test_trello_v02.py
- tests/test_fake_trello_actions.py
- tests/test_phase_settings.py
- tests/test_controlcards.py
- tests/test_status.py
- tests/test_tune_settings.py
- tests/test_properties.py
- tests/test_acceptance_index.py
- aispecs/fast-poll_spec_functional.md
- aispecs/fast-poll_spec_technical.md
- aispecs/kanban_requirements.md
- aiplans/fast-poll_plan.md
- aiknowledge/*.md
- docs/user-manual.md
- docs/developer-manual.md
