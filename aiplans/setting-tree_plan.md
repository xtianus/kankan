# Setting cards as choice trees — implementation plan

Implements [setting-tree functional](../aispecs/setting-tree_spec_functional.md) and [technical](../aispecs/setting-tree_spec_technical.md).

**Prerequisite:** the fast-poll window (card `7XnIwKPz`) is integrated into `kankan-agents` and merged into the card branch (commit `46e3624`). Step 5 relies on its `boardsettings.poll(project, interval=...)`, which `fastpoll.step` calls, and on `fastpoll.observe`, which counts only `updateCheckItemStateOnCard` and comments by board members other than kankan's account.

Run the tests of each step serially while working. Run the full suite once at the end, in parallel. Keep `.venv/bin/mypy` at exit 0 after every step.

## Step 1 — the pure tree module

- New `kankan/settingtree.py` ([T§1](../aispecs/setting-tree_spec_technical.md#1-the-tree-of-a-harness), [T§2](../aispecs/setting-tree_spec_technical.md#2-reading-a-checklist)):
  - `Tree.of`, `options`, `complete` and `path_of`, with automatic levels and `BASE`;
  - `read`, which returns a `TreeRead` with `kind`, `path`, `type`, `problem` and `layout`;
  - `edits(items, layout, *, tick_path=False)`, which returns creates, moves and deletes. It also ticks the path only with `tick_path`, which the writes of `settings_setup` and the flat conversion use;
  - the orphan rule of T§2: ticked items below an unticked path item are dropped from the layout, and a hand-made ticked item is `invalid`.
- `kankan/adapters.py`: refuse the variant `base`.
- `kankan/messages.py`: `SETTINGS_TREE_TWO_TICKS`.
- Tests: new `tests/test_settingtree.py` with the unit cases of [T§10](../aispecs/setting-tree_spec_technical.md#10-test-strategy), plus an adapter-validation case in the existing adapters tests.

## Step 2 — judgement

- `kankan/boardconfig.py`:
  - `_validate` uses `settingtree.read`, with the table of [T§3](../aispecs/setting-tree_spec_technical.md#3-judgement), and keeps the flat rules for `flat`;
  - the record's `progress` is written for valid cards and cleared on invalid or missing ones;
  - `SettingsState.trees`, with validation in `from_dict` and removal with the card's records;
  - `evaluate` uses `user_activity` when the card's date and fingerprint match `own_activity` and `own_fp`.
- Tests: the evaluator cases of T§10 in `tests/test_settingtree.py` (pure, no fake Trello).

## Step 3 — kankan's own writes in construction

- `kankan/settings_setup.py` ([T§5](../aispecs/setting-tree_spec_technical.md#5-help-text), [T§6](../aispecs/setting-tree_spec_technical.md#6-existing-boards), [T§7](../aispecs/setting-tree_spec_technical.md#7-paths-written-by-kankan)):
  - `_build` creates complete paths and rewrites outdated help descriptions;
  - `_tick` writes the seed path;
  - `_sync_checklist` repairs withdrawn complete paths and truncates incomplete ones;
  - flat checklists are converted, with `SETTINGS_TREE_CONVERTED` for several ticks;
  - `construction_lock(project, blocking=False)`;
  - `trees` is recorded after the writes.
- `kankan/boardsettings.py`: `_prune` keeps `tree-` op-ids.
- `kankan/messages.py`: the help texts and `SETTINGS_TREE_CONVERTED`.
- Tests: `up` creation and seeds, `doctor` withdrawal and conversion (F§8 tests 10–12). Adjust the existing tests in `tests/test_phase_settings.py` and the other tests that build or tick flat type items, so that they read paths: `rg -l "opus55-medium|gpt61sol" tests`.

## Step 4 — the tree step

- `kankan/boardsettings.py`: `tree_step(project, read)` ([T§4](../aispecs/setting-tree_spec_technical.md#4-the-tree-step)):
  - non-blocking lock;
  - live read before and after the writes;
  - `edits` without ticks, then `trees` recorded under the project lock.
  `poll` and `_construct` call it, and `refresh` does not.
  - It converts flat checklists with `tick_path=True` in the order of T§6, and judges a flat checklist by its full-type items only.
  - `user_activity` comes from the live read just before the writes.
- `tests/fakes/fake_trello.py`: deleting a check item moves the card's `dateLastActivity`.
- Tests:
  - the untick, tick and effort sequence at the usual pace, including the orphans left below an untick;
  - the step skipped under the construction lock;
  - a user tick racing the writes;
  - incomplete paths with a withdrawn option;
  - flat conversion on `Team Review Agents` with one tick, which keeps the teammate;
  - an interrupted conversion.
- `kankan/migrate.py` is unchanged: it keeps writing full-type ticks, which the next tree step converts. Test that a migrated board ends with complete paths after the first poll.

## Step 5 — the fast pace

- Check that `fastpoll.step` reaches `tree_step` through `boardsettings.poll`, with no change to `fastpoll`.
- Tests: F§8 tests 2, 3 and 9 with an open window and a controllable clock. The answer comes one fast interval after the user's step, the "applied" comment 10–13 s after the last tick, and kankan's rewrites do not extend the window (the fake Trello records kankan's account as the author of its writes).

## Step 6 — status, documents, version

- `kankan/diag.py`: `settings_in_progress` and its text line, next to the `fast_poll` windows of the status data. `kankan/messages.py`: `STATUS_SETTINGS_PROGRESS`. Test: F§8 test 6.
- `tests/test_acceptance_index.py`: the `setting-tree` entry (section 8, 13 tests).
- `aispecs/kanban_requirements.md`: the C8 usage text ([T§9](../aispecs/setting-tree_spec_technical.md#9-board-requirements)), in the commit that adds the tree writes.
- `docs/user-manual.md` §4.2: describe the choice tree in place of "tick exactly one type", and the empty checklist of the optional cards.
- `aiknowledge/boardsettings.md`: the tree, the tree step, `trees` and `progress`.
- `kankan/VERSION`: increment.
- Drop "(not implemented)" from both specification titles.
- Run `.venv/bin/mypy`, then the full suite: `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal`.

## Affected files

- kankan/settingtree.py
- kankan/boardconfig.py
- kankan/boardsettings.py
- kankan/settings_setup.py
- kankan/adapters.py
- kankan/diag.py
- kankan/messages.py
- kankan/VERSION
- tests/test_settingtree.py
- tests/fakes/fake_trello.py
- tests/test_phase_settings.py
- tests/test_settingtree_board.py
- tests/helpers.py
- tests/test_up.py
- tests/test_doctor.py
- tests/test_model_check_limits.py
- tests/test_fake_trello_actions.py
- tests/test_migrate.py
- tests/test_acceptance_index.py
- tests/test_adapters_v2.py
- tests/test_status.py
- aispecs/setting-tree_spec_functional.md
- aispecs/setting-tree_spec_technical.md
- aispecs/kanban_requirements.md
- docs/user-manual.md
- aiknowledge/boardsettings.md
