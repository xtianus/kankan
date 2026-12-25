# Findings of `kankan doctor` shown as they are found — technical specification

Implements the [functional specification](doctor-output_spec_functional.md) (cited `F§`). It changes [operations T§4](workflowops_spec_technical.md#4-kankan-doctor) ([§6](#6-changes-to-the-current-specification)). No Trello call is added, removed or changed: [`kanban_requirements.md`](kanban_requirements.md) is unchanged.

## 1. The `found` callback

**Implements F§2 items 1, 2 and 6.** `doctor.py` gains `Found = Callable[[Check], None]`. The functions that wait between two findings take a required last parameter `found: Found`, call it once per finding as soon as it is made, and return `None`: `machine_checks`, `check_harnesses`, `project_checks`, `online_checks`, `_repair_lists_and_labels`, `_setting_cards`, `_refresh_model_catalogs`, `_control_cards_in_phases`. A finding has one path out, so none can be both returned and reported.

The other check functions keep returning a `Check` or a list, and their caller passes each item to `found`. They are local and quick. `controlcards.run`, shared with the dispatcher, also keeps returning its list: projects have few `integration:` branches, so its findings may come together (F§2 item 1).

`run(cwd, *, fix, online, ask, interactive, found: Found = _ignore) -> List[Check]` keeps its return value. Its own callback appends the check to the list, then calls the caller's `found`. The live agents run, which uses the list, is unchanged.

- `machine_checks` calls its checks in today's order, one at a time. In `check_harnesses` the `harness:` finding is reported before the login check starts.
- `project_checks` turns each early return into `found(...)` and `return`. Its `except KankanError` around `online_checks` reports the `board` finding; the online findings already reported stay in the list (F§2 item 6). `BOARD_TOO_MANY_LISTS` is still raised.
- `online_checks` reports `credentials`, `account` and `binding` one by one.
- `_repair_lists_and_labels` reports its findings where it now appends them: those known before the repair are shown before it starts, also when the repair ends with `BOARD_TOO_MANY_LISTS`.
- `_refresh_model_catalogs` reports each harness's findings before it asks the next harness.

## 2. Setting cards and model checks

**Implements F§2 items 1 and 2.**
- `_setting_cards` passes `settings_setup.ensure` a `say` that reports a `FIXED` `setting-cards` finding per line. `ensure` already calls `say` once for each report it returns. When it returns none, `_setting_cards` reports the `OK` finding.
- `boardsettings.run_checks` gains the keyword `checked: Callable[[str, CheckStatus], None] | None = None`. In its loop over the types, after a type's check has run or was not due, it reads `check_status` once, stores it in the result and calls `checked(name, status)`. The `continue` of a type with nothing to run must not skip this. The other callers pass nothing.
- `_check_lines` is split: `_model_check(name, status) -> Check` builds one finding. `doctor` with repairs calls it from `checked`; `--no-fix` keeps `_check_lines`, sorted by name.
- `record_checks` and `drain_actions` still run once, after every model check. `effective`, `instructions-card`, `alerts-card` and `login-card` follow, each reported as it is made.

`say` can be called while `settings-construction.lock` is held, as it is for `kankan up`. `checked` is called outside every lock.

## 3. Report text

**Implements F§2 items 1 and 3.** `report_text` is split into `check_line(check) -> str`, one finding's line in today's format, and `closing_lines(checks) -> List[str]`, the "Manual steps:" and "Suggestions:" sections, empty when there are none. `report_text` joins the two and its result is unchanged; JSON and the live agents run use it.

## 4. Command line

**Implements F§2 items 3–5, F§3.** `_cmd_doctor`:
- **Without `--json`:** passes a `found` that prints `finding_rows` ([doctor-width T§2](doctor-width_spec_technical.md#2-where-it-is-used)) on stdout with `flush=True`, then prints `closing_lines`. With a `MANUAL` finding it raises `NEEDS_ACTION` with `DOCTOR_MANUAL_NEEDED` alone as the message, which `main` prints on stderr. Otherwise it returns `(data, None)`.
- **With `--json`:** passes no `found`. The message and `data` are built as today.

`CommandResult` accepts `tuple[CommandData, str | None]`. A `None` message means that the handler has already printed its text: `main` prints nothing for it on success without `--json`. An empty string keeps its meaning (print the data as JSON). `main` tests for `None` on the handler's own message, before it builds the envelope, where a `None` message becomes `""`.

**Closed output (F§3).** One helper prints findings, closing lines, the cache prompt and text errors. It escapes characters that the output encoding cannot represent. On a write error, it redirects the affected stream descriptor to `os.devnull` with `os.dup2` so buffer flushing at exit succeeds. If redirection also fails, it ignores the error. A failed findings write stops further findings and closing lines. If the cache prompt cannot be written, the run continues without deleting caches. The exit status is computed as usual, including when both streams share a closed pipe.

Flushing each finding puts the earlier findings above the cache prompt.

## 5. Test strategy

New tests in `tests/test_doctor.py` unless stated, with the fake board and stubbed commands. A test that checks "already shown" reads what `found` or stdout received from inside the stub of the slow step; no test sleeps.
- F§5 test 1: a stub of `doctor._run` records the findings reported when the login command is called.
- F§5 test 2, in `tests/test_phase_settings.py`: with two types needing a check, a stub of `_run_check` records the `checked` calls so far. A type whose check is not due is reported too, in its place, and the returned statuses equal the reported ones. In `tests/test_doctor.py`, a stub of `run_checks` that calls `checked` twice sees the first `model:` finding already reported before the second call.
- F§5 tests 3, 4, 5 and 7: `cli.main` with `capsys`, comparing stdout, stderr and the exit status. Test 5 covers both outcomes.
- F§5 test 6: the fake board fails after the credentials read; `run`'s list and the reported findings are equal and hold `credentials` and `board`.
- F§5 test 8: a subprocess or a real pipe whose reading end is closed after the first line, since `capsys` has no file descriptor to redirect.
- F§5 test 9: `ask` records the findings reported when it is called.

Existing tests to adapt:
- The direct calls of the functions of [§1](#1-the-found-callback) in `tests/test_doctor.py`, `tests/test_devin_board.py`, `tests/test_model_check_limits.py` and `tests/test_codex_model_checks.py` pass a list's `append`.
- The `run_checks` stub of the `project` fixture in `tests/test_doctor.py` accepts `checked`.

The nine acceptance tests are registered in `tests/test_acceptance_index.py` under `doctor-output`.

## 6. Changes to the current specification

- [Operations T§4](workflowops_spec_technical.md#4-kankan-doctor) gains a bullet: **Output:** each finding is reported through `found` as soon as it is made and printed on stdout; the manual steps and suggestions follow; `--json` prints only the envelope.
