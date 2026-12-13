# Progress messages of `kankan up` — technical specification (not implemented)

Implements the [functional specification](up-progress_spec_functional.md) (cited `F§`). It changes [agents T§7.1](v0.2/workflowagents_spec_technical.md#71-kankan-up) ([§6](#6-changes-to-the-current-specification)). No Trello call is added, removed or changed: [`kanban_requirements.md`](kanban_requirements.md) is unchanged.

## 1. Output channel

**Implements F§3.** Every progress line goes through the `say` callback `agents_up.up` already takes (`Say = Callable[[str], None]`). The CLI passes `cli._say`, which prints to stderr with `flush=True`, so a line is visible before the step it announces starts, also with `--json` (the envelope stays on stdout) and under systemd (stderr goes to the journal). `stopall.start_all` already passes its `say` to `up`. The report (`up_text`, `start_text`) and the JSON `data` are unchanged; the progress lines are not added to `report["settings"]`.

The texts live in `kankan/messages.py`:

| Constant | Text |
|---|---|
| `UP_PROGRESS_START` | `kankan up: checking the agent configuration...` |
| `UP_PROGRESS_INSTALLATION` | `checking this kankan installation...` |
| `UP_PROGRESS_HARNESSES` | `checking harnesses ({harnesses})...` |
| `UP_PROGRESS_SAVING` | `saving the agent configuration` |
| `UP_PROGRESS_BOARD` | `updating the setting cards on the board...` |
| `SETTINGS_PROGRESS_CREATING` | `creating card {title} in the kankan list...` |
| `SETTINGS_PROGRESS_CHECKLIST` | `adding checklist {harness} to {title}...` |
| `SETTINGS_PROGRESS_TICKING` | `ticking {item} on {title}...` |
| `SETTINGS_PROGRESS_UNTICKING` | `unticking {harness} on {title}...` |
| `UP_PROGRESS_DISPATCHER` | `starting the dispatcher...` |
| `UP_PROGRESS_CYCLE` | `waiting for the dispatcher's next cycle (up to {seconds} s)...` |
| `UP_PROGRESS_STILL` | `still waiting ({seconds} s)` |

"dispatcher already running" reuses `UP_DISPATCHER_RUNNING`; the "Waiting for the agents of …" line is the existing `UP_WAITING_INSTANCES`.

## 2. The first line

**Implements F§2 item 1.** `cli.main` runs the live board version check (`check_board_version`, a Trello read) before the handler. For `args.command == "up"`, `main` calls `_say(messages.UP_PROGRESS_START)` after parsing and before that check, and `_cmd_up` calls `up(..., announced=True)`. `up` gains the keyword `announced: bool = False` and says `UP_PROGRESS_START` first when it is false, so `start_all` (whose own board check precedes it, F§3) and direct callers get the line from `up` itself. A `usage_error` from argument parsing (argparse, `removed_form`) comes before the line; one from `parse_wanted` comes after it. A board version refusal of `up` (`config_error` from `check_board_version`) now follows the line on stderr; the `--json` envelope is unchanged.

## 3. Checks and saving

**Implements F§2 items 2–5.**
- `preflight(project, agents, adapters, say=_quiet)` says `UP_PROGRESS_INSTALLATION` before `check_import` and `UP_PROGRESS_HARNESSES` (with `", ".join(harnesses_of(agents))`, whose order is the phases in `PHASES` order, each phase's entries in saved order, then the teammates, deduplicated) before the `shutil.which` check. With `KANKAN_SKIP_PREFLIGHT=1` both lines are still said and only the checks are skipped, so tests see the same sequence. `check_worktree_root` (local) runs before them and says nothing.
- `up` says `UP_PROGRESS_SAVING` before the second `project_lock` block that merges and saves, and `UP_PROGRESS_BOARD` before `settings_setup.apply_seeds`.

## 4. Setting cards

**Implements F§2 items 6–8, F§3 (`doctor`).** `settings_setup.apply_seeds` and `_construct` gain `progress: Callable[[str], None] = _quiet`, passed down to `_build`; `ensure` (used by `doctor`) passes none, so `doctor`'s output is unchanged. `up` passes both `say=say` (the existing reports, kept) and `progress=say`. Progress lines are said directly, never through `report`, so they are not returned among the reports. In `_build`:
- `existing is None`: `SETTINGS_PROGRESS_CREATING` (with `spec.title`) before the `_write_once` that creates the card.
- For each harness of an existing card (`existing is not None`) without a checklist of that name: `SETTINGS_PROGRESS_CHECKLIST` before `create_checklist`. A card being created gets no such line (its checklists are part of the creation).
- Where `_tick` is called (`not new and wanted.get(harness) != current.get(harness)`, the same condition that fills `ticked` and so the existing `SETTINGS_TICKED` line): bind `target = wanted.get(harness)` once; `SETTINGS_PROGRESS_TICKING` with `item=target` before `_tick` when `target` is a `str`, or `SETTINGS_PROGRESS_UNTICKING` with the harness when it is `None` (teammates cleared with `teamreview=`). The line follows the decision, not the board: when `_tick` finds the item already in the wanted state and writes nothing, the line is still said, as the `SETTINGS_TICKED` line it announces (F§2 item 8).

## 5. Dispatcher and waits

**Implements F§2 items 9–11 and the "still waiting" paragraph.**
- `start_dispatcher(project, tmux, *, say=_quiet)`: under `dispatcher-start.lock`, says `UP_DISPATCHER_RUNNING` when it returns `False` (a dispatcher holds `dispatcher.lock` or its session exists), otherwise `UP_PROGRESS_DISPATCHER` before `tmux.new_session`. `up` calls `(start or functools.partial(start_dispatcher, say=say))(project, tmux)`; the `start` seam of the tests keeps its `(project, tmux)` signature and says nothing.
- `wait_started` already takes `say`, `clock_now` and `sleep`. Before the cycle loop it says `UP_PROGRESS_CYCLE` with `seconds = int(wait_poll_seconds + CYCLE_SLACK_SECONDS)`. A small helper (`_Heartbeat(say, clock_now)`, `beat()` called once per poll iteration of each loop) says `UP_PROGRESS_STILL` with `seconds = 15 * n` for each `n`-th multiple of `HEARTBEAT_SECONDS = 15` passed since the wait began, catching up one line per multiple passed; a fresh helper is created after `UP_WAITING_INSTANCES`, so the count restarts for the instances wait. It is not called after the loop breaks, so no line follows the end of a wait, and a wait ending within 15 s says none. The heartbeat is driven by the poll loop, not by a thread: each iteration is a 0.5 s sleep plus local file reads and, in the cycle wait, a `tmux list-sessions`; a poll that blocks longer delays the line until it returns, which is accepted (the catch-up then says each missed multiple). An error raised by the cycle wait (`UP_DISPATCHER_NOT_STARTED`, `UP_NO_CYCLE`) follows the last line said.
- After a failure no further line is said since each line precedes its step (F§2 failure paragraph); `_cmd_up`'s A6 post without a terminal is unchanged.

## 6. Changes to the current specification

- [agents T§7.1](v0.2/workflowagents_spec_technical.md#71-kankan-up) gains a bullet: **Progress:** `up` says a line on stderr before each step and every 15 s during its waits, as in [up-progress T§1–§5](#1-output-channel); `doctor`'s card construction says none.

## 7. Test strategy

Unit tests in `tests/test_up.py` with the fake Trello and the existing `Seams` (which replace the dispatcher start and the wait, so they say no dispatcher or wait line), collecting `say` lines in a list (`KANKAN_SKIP_PREFLIGHT=1` stays set by the fixtures, §3):
- the first `up` (four phases, Claude and Codex): the exact ordered sequence from `UP_PROGRESS_START` to `UP_PROGRESS_BOARD`, then per card `SETTINGS_PROGRESS_CREATING` immediately followed by that card's `SETTINGS_CREATED` line; the report's `settings` unchanged;
- `announced=True`: no `UP_PROGRESS_START`;
- a preflight failure (missing harness command, with `KANKAN_SKIP_PREFLIGHT` unset and `check_import` stubbed as in the existing tests): the last line is `UP_PROGRESS_HARNESSES` and no `UP_PROGRESS_SAVING`.

Setting card tests in `tests/test_phase_settings.py`, whose helpers (`up`, `judge`, `choose`) give the cards a judged baseline before each change, as `test_later_up_ticks_another_seed_and_the_same_seed_changes_nothing` does: with a `progress` collector, a changed seed says `SETTINGS_PROGRESS_TICKING` before `SETTINGS_TICKED`, and no creating line; adding Codex to a phase that had only Claude says `SETTINGS_PROGRESS_CHECKLIST` before the checklist exists; `teamreview=[]` after teammates says `SETTINGS_PROGRESS_UNTICKING` per cleared harness; `ensure` creating a missing card says no progress line.

Dispatcher and wait tests in `tests/test_up.py`:
- `start_dispatcher` with `tmux_server`: `UP_PROGRESS_DISPATCHER` on a start, `UP_DISPATCHER_RUNNING` when the session exists;
- `wait_started` with an injected clock and sleep, the dispatcher alive (holding `dispatcher.lock` as `test_up_waits_for_the_next_cycle_and_its_instances` does, otherwise the wait fails at 30 s): the cycle line with 110 s by default; a cycle completing at 40 s gives "still waiting (15 s)" and "(30 s)" only; the instances wait restarts at 15 s; a wait ending before 15 s gives none; a sleep jumping 31 s gives both missed lines at once.

CLI tests in `tests/test_cli_entry.py` (`main` with `capsys`, the real `_cmd_up`, `check_board_version` wrapped by a spy that records the stderr seen so far and returns the real bound `Project`, `start_dispatcher` and `wait_started` stubbed): `UP_PROGRESS_START` is printed once, before the board check; with `--json` the progress lines are on stderr and stdout holds a single parseable envelope with the same `data` keys as before. `tests/test_board_version.py`: the exact-stderr assertions of a refused `up` expect `UP_PROGRESS_START` first; those of other commands are unchanged. `tests/test_stop_start.py`: `start_all` with a stop record, the real `up` (dispatcher start and wait stubbed) and a `say` collector receives `UP_PROGRESS_START` exactly once. The autostart journal (F§5 test 8) follows from the CLI path and stderr, and is checked by hand in the live release check, not by a unit test.
