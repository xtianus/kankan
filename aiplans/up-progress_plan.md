# Progress messages of `kankan up` — implementation plan

Implements [up-progress functional](../aispecs/up-progress_spec_functional.md) (`F§`) and [up-progress technical](../aispecs/up-progress_spec_technical.md) (`T§`). Card: Up messages (Gac3bd35). Tests policy of the card: focused (the tests of what changes and what depends on it); the full suite is skipped.

Checked against `kankan-agents` at `a89070e` (v0.2.9). The integration branch is already in the card branch, and the planned entry points match its code. At plan handoff kankan reports `tests: none` because the branch contains only documentation. Re-read the policy once the implementation changes the installed package.

## Steps

1. **Messages** (T§1). Add the progress constants of the T§1 table to `kankan/messages.py`, next to the `UP_*` and `SETTINGS_*` groups.
2. **First line and checks** (T§2, T§3). In `kankan/agents_up.py`: `up(..., announced=False)` saying `UP_PROGRESS_START`; `preflight(..., say=_quiet)` saying the installation and harness lines before their checks, also when `KANKAN_SKIP_PREFLIGHT=1`; `UP_PROGRESS_SAVING` and `UP_PROGRESS_BOARD` in `up`. In `kankan/cli.py`: `main` says `UP_PROGRESS_START` for `up` before `check_board_version`; `_cmd_up` passes `announced=True`.
   - Tests (`tests/test_up.py`): the ordered sequence of the first `up`; `announced=True`; preflight failure stops after the harness line. CLI test (`tests/test_cli_entry.py`): the start line once and before the board check (spy returning the real project), a single JSON envelope on stdout with `--json`. Update the exact-stderr assertions of refused `up` in `tests/test_board_version.py`. `tests/test_stop_start.py`: `start_all` with a stop record and the real `up` says the start line once (T§7).
3. **Setting cards** (T§4). In `kankan/settings_setup.py`: `progress` parameter on `apply_seeds`, `_construct`, `_build`; the creating, checklist, ticking and unticking lines at the points T§4 names; `ensure` unchanged. `up` passes `say=say` and `progress=say`; keep `.get(harness)` lookups and narrow the target before formatting.
   - Tests (`tests/test_phase_settings.py`, judged baseline through its `judge`/`choose` helpers; creating lines in `tests/test_up.py`): creating line right before each `SETTINGS_CREATED`; ticking before `SETTINGS_TICKED` on a changed seed; checklist line when a harness joins a phase; unticking on `teamreview=`; `ensure` says no progress line; the report's `settings` unchanged.
4. **Dispatcher and waits** (T§5). In `kankan/agents_up.py`: `start_dispatcher(..., say=_quiet)` with the starting / already-running lines, called through `functools.partial` from `up`; `UP_PROGRESS_CYCLE` and the `_Heartbeat` helper (`HEARTBEAT_SECONDS = 15`) in both loops of `wait_started`.
   - Tests: `start_dispatcher` with `tmux_server` (start, then already running); `wait_started` with the injected clock and sleep and the dispatcher lock held: cycle at 40 s gives 15 and 30 only, restart of the count for the instances wait, nothing under 15 s, a 31 s jump gives both missed lines, the cycle line says 110 s with the default polling.
5. **Specification, manual, version.** Add the progress bullet to [agents F§7.1](../aispecs/v0.2/workflowagents_spec_functional.md#71-kankan-up) and [agents T§7.1](../aispecs/v0.2/workflowagents_spec_technical.md#71-kankan-up) as F§4 and T§6 state, and drop "(not implemented)" from both up-progress titles. Add one sentence to the user manual's starting-agents section (`docs/user-manual.md` §4.1): `kankan up` prints what it is doing on the error output, a line every 15 seconds while it waits. Increment `kankan/VERSION` (0.2.9 → 0.2.10). No change to `aispecs/kanban_requirements.md` (no Trello call changes).
6. **Checks.** `.venv/bin/mypy` exits 0. For the focused run, use `setsid -w` to isolate the process tests in `tests/test_stop_start.py`. Run that file together with `tests/test_up.py`, `tests/test_doctor.py`, `tests/test_autostart.py`, `tests/test_cli_entry.py`, `tests/test_board_version.py` and `tests/test_phase_settings.py`.

## Affected files

- kankan/messages.py
- kankan/agents_up.py
- kankan/settings_setup.py
- kankan/cli.py
- kankan/VERSION
- tests/test_up.py
- tests/test_cli_entry.py
- tests/test_board_version.py
- tests/test_phase_settings.py
- tests/test_stop_start.py
- docs/user-manual.md
- aispecs/up-progress_spec_functional.md
- aispecs/up-progress_spec_technical.md
- aispecs/v0.2/workflowagents_spec_functional.md
- aispecs/v0.2/workflowagents_spec_technical.md
