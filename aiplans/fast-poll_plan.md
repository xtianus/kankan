# Implementation plan for the fast-poll window measured from noticing

Implement the revision of [fast-poll F§3, F§5, F§6 and F§9](../aispecs/fast-poll_spec_functional.md) and [fast-poll T§3, T§4, T§6 and T§7](../aispecs/fast-poll_spec_technical.md) (card QTpn3kkn, "Fast-poll window bug"). The first implementation of the feature is in Git history (commit 93740e4 and the plan before this one). Run the focused tests named in each step while working on it, then `.venv/bin/mypy` and the full parallel suite at the end.

1. **Window state counted from noticing.** In [fastpoll.py](../kankan/fastpoll.py), replace the window record's `activity_at` with `noticed_at` (T§3): `_load` keeps only records with a numeric `noticed_at`, so a file written by the previous version loads with no window, and `_open` computes the expiry from `noticed_at`. In `observe` (T§4 step 6), compute the opening horizon `fast_window_seconds + settings_poll_seconds + wait_poll_seconds` from `project.settings` at the call. Skip actions whose age is at or above the horizon, not the duration. Set or move `noticed_at` to `read_at` (the local time taken when the read returned), never back. Keep the age measured from the response `Date`, and 0 without one. Update the docstrings that mention the activity time, including the module docstring and `failed`. Tests in `tests/test_fastpoll.py`: rewrite `test_activity_older_than_the_window_opens_nothing` as two tests, an action backdated 40 s that opens a window with about 30 s left and an action backdated past the horizon that opens nothing. Add a case showing the horizon follows the three settings. Rewrite `test_activity_age_comes_from_the_response_date` so the age decides whether the action counts (just under the horizon opens) while the expiry is `noticed_at + duration`. Add an extension that moves `noticed_at` to the later read, and a state file with `activity_at` records loading with no window. Run `tests/test_fastpoll.py` and `tests/test_fastpoll_step.py`, and check that no other existing case relied on the old expiry.

2. **Status.** [diag.py](../kankan/diag.py) reads the windows through `fastpoll.windows`, so its code is unchanged. In `tests/test_status.py`, write `noticed_at` instead of `activity_at` in the hand-made state file. Tests: `tests/test_status.py`.

3. **The card's scenario and the stale activity (F§9 tests 13 and 14).** In `tests/test_fastpoll.py`, with `settings_poll_seconds=30` written through `write_settings`, test 13 does three things. A member's untick on `Analysis Agents` is backdated 40 s. `boardsettings.poll` answers and judges it and opens the window with about 30 s left. A second member tick 2 s later is read by `fastpoll.step` within one fast interval, and its `tree_step` answer is written in that step. Use the fixtures of `tests/test_settingtree_board.py` for a choice-tree card if the plain setting card has no tree answer to observe. Test 14: a member's tick backdated 120 s opens no window and is still judged by the usual poll. Add both tests to the `fast-poll` entry of [test_acceptance_index.py](../tests/test_acceptance_index.py). Tests: `tests/test_fastpoll.py`, `tests/test_acceptance_index.py`.

4. **Live test on the test board.** Add `test_live_fast_poll_window_opens_after_a_late_notice` to [test_trello_live.py](../tests/live/test_trello_live.py) as T§7 Live describes. It uses the `live_board` fixture and a temporary git repository with a `kankan.tune` holding the short settings. Build a `Project` directly from the live client and a `BoardReader` on the test board (see `Project.open` for the fields). Create a `kt-` list and an `Analysis Agents` card with a two-item checklist, recorded for cleanup. Patch `notify.input_members` to return the bot's ID (`client.me()`). Follow the steps: cursor, tick, 9 s, open with 5 to 6 s left, second tick, extended expiry after 1.5 s, closed after 7 s. Run it with `.venv/bin/python -m pytest -q -m trello_live -k fast_poll tests/live/test_trello_live.py`. The card asks for this test on the test board, so run it, report the outcome in a `kankan note`, and say so if no test board is configured.

5. **Documents and version.**
   - [user-manual.md](../docs/user-manual.md) §fast-poll paragraph: the first change is noticed at the usual pace and the window closes `fast_window_seconds` after kankan noticed the last activity. An activity noticed later than the window plus the usual pace opens no window.
   - [developer-manual.md](../docs/developer-manual.md) §3.5: rewrite the fast-poll release step as F§9 test 13 done through the Trello UI with `settings_poll_seconds=30`, and name the new live test.
   - [architecture.md](../aiknowledge/architecture.md): describe `fastpoll` with `noticed_at` and the opening horizon. Add to [live-tests.md](../aiknowledge/live-tests.md) that a live test of member activity treats the bot as a member by patching `notify.input_members`.
   - Increment [kankan/VERSION](../kankan/VERSION) to 0.2.69.
   - Drop the "(revision … not implemented)" marks from both specification titles, and drop the specs' revision paragraphs only if the user asks.
   - No Trello call changes, so [kanban_requirements.md](../aispecs/kanban_requirements.md) is unchanged.

## Affected files

- kankan/fastpoll.py
- kankan/VERSION
- kankan/messages.py
- kankan.tune/config.properties
- tests/test_fastpoll.py
- tests/test_fastpoll_step.py
- tests/test_status.py
- tests/test_acceptance_index.py
- tests/live/test_trello_live.py
- aispecs/fast-poll_spec_functional.md
- aispecs/fast-poll_spec_technical.md
- aiplans/fast-poll_plan.md
- aiknowledge/architecture.md
- aiknowledge/live-tests.md
- docs/user-manual.md
- docs/developer-manual.md
