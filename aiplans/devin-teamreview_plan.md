# Devin teammates that answer — implementation plan

Implements [devin-teamreview functional](../aispecs/devin-teamreview_spec_functional.md) and [technical](../aispecs/devin-teamreview_spec_technical.md) specifications. Card `dacAgsV2`. The existing specification files ([skills T§9.1](../aispecs/workflowskills_spec_technical.md#91-kankan-teamreview), [devin-harness T§1–§2](../aispecs/devin-harness_spec_technical.md)) are not edited: the new pair supersedes them on these points until the user asks for consolidation. Drop the "(not implemented)" mark from both new files when done.

Checked against `kankan-agents` at `a4724d0` (`0.2.121`), merged into the card branch. `kankan/teamreview.py`, `tests/test_teamreview.py`, `_check_partner` in `kankan/adapters.py`, `devin.teamreview` in `kankan/adapters_default.json`, and the `TEAMREVIEW_*` messages in `kankan/messages.py` are unchanged; the plan remains sound with `kankan/VERSION` incremented from `0.2.121` to `0.2.122`.

## Step 1 — the shipped Devin template and the full-access helper

- In `kankan/adapters_default.json`, change `devin.teamreview` from `--permission-mode normal` to `--permission-mode dangerous` (technical §2). Leave `model_check` on `normal`.
- In `kankan/adapters.py`, add a helper `has_full_access(adapter, argv) -> bool`. It is true when `adapter.full_access` is non-empty and occurs in `argv` as a contiguous sequence. Use it in `_check_partner` in place of the inline test.
- Tests in `tests/test_adapters_v2.py`:
  - The default Devin `teamreview` contains the adjacent pair `--permission-mode dangerous` and not `normal`.
  - A user layer that sets `devin.teamreview` keeps its value.
  - `has_full_access` is true for a contiguous match and false for a split sequence and for an empty `full_access`.
  - The existing partner validation tests still pass.

## Step 2 — the round's instruction and the skip without `--file`

- `kankan/messages.py`: add, next to the other `TEAMREVIEW_*` messages:
  - `TEAMREVIEW_PREAMBLE` (`{budget}`, `{minutes}`; the rules of functional §2.2, findings asked by the budget, ending with a blank line);
  - `TEAMREVIEW_PROMPT_UNREADABLE` (`{path}`, `{error}`);
  - `TEAMREVIEW_NEEDS_PROMPT` (`{type}`).
- `kankan/teamreview.py`:
  - Add `PROMPT_NAME = "kankan-teamreview-prompt.md"` and `budget_minutes(minutes)`.
  - Restructure `prepare` in the order of technical §3: `_bound_card`, read the prompt (regular file, `OSError` → `needs_action`), `_snapshot`, write the combined prompt, `_bound_card`, evaluate the phase skip option, `teammates()`.
  - Write the combined prompt in a helper `_write_prompt(project, path, data, minutes) -> Path`. It finds the administrative directory with `_registration` (`None` → `TEAMREVIEW_REGISTRATION`), then uses `os.open` with `O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW` and `0o600`, and `os.fdopen(fd, "wb")` in a `with` block.
  - After the snapshot exists, remove it on any exception. Translate only the combined prompt write's `OSError` into `TEAMREVIEW_COPY_FAILED`.
  - In `teammates()`, when `prompt_file is None` and `adapters.has_full_access(adapter, adapter.teamreview)`, append `TEAMREVIEW_NEEDS_PROMPT` to `notes` and skip the teammate. The check comes after the own-harness, same-model and not-free checks and before the no-command and installed checks. Leave `teamreview-run.sh` unchanged.
- Tests in `tests/test_teamreview.py`, as listed in technical §5:
  - the updated wrapper test (binary capture; non-ASCII, CRLF, no final newline; the same combined path for every teammate; the path found through `_registration`);
  - the budget values;
  - the unreadable prompts (missing path, directory, FIFO), with an existing snapshot left untouched;
  - the lease and `HOLD` recheck with `--file`;
  - the injected write failure;
  - cleanup and replacement;
  - the Devin skip without `--file` and its listing with `--file`;
  - an overridden dangerous template skipped without `--file`;
  - a skipped round with `--file`;
  - the combined file's mode `0o600` and its `O_EXCL | O_NOFOLLOW` refusal;
  - the existing tests that call `teammates()` without a prompt file and expect Devin teammates (`test_a_teammate_running_the_callers_model_is_skipped_with_a_note`, `test_a_teammate_no_longer_free_is_skipped_with_a_note`) pass a prompt file, so that their expectations stay the same.

## Step 3 — documentation and version

- `docs/adapter-notes.md` (Devin "Print and permissions" bullet): add the evidence of technical §1, and say that team review uses `dangerous` for that reason.
- `docs/user-manual.md` §4.2: add one or two sentences on the rules and time budget kankan gives every teammate. Add that Devin's read-only access is an instruction, with access to the user's branches, settings and remotes, and that users can untick Devin on `Team Review Agents`.
- `docs/developer-manual.md` §3.5: add the Devin team review check of technical §4.
- `kankan/VERSION`: 0.2.121 → 0.2.122 (or the next number at implementation time).
- `aispecs/kanban_requirements.md`: no change.

## Step 4 — verification

- Run `.venv/bin/mypy`; it must exit 0.
- Run the full suite: `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal`.
- Required live check before handing over, in a scratch clone with no remote, never a card worktree (functional §3 test 1):
  1. Install the build with Devin ticked on `Team Review Agents`.
  2. Run `kankan teamreview --file <prompt> --json`.
  3. Run the Devin `argv` with `timeout`.

  It should print findings, show that a shell command ran, and give no `rejected a tool call` warning.

## Affected files

- `kankan/adapters_default.json`
- `kankan/adapters.py`
- `kankan/messages.py`
- `kankan/teamreview.py`
- `kankan/VERSION`
- `tests/test_teamreview.py`
- `tests/test_adapters_v2.py`
- `docs/adapter-notes.md`
- `docs/user-manual.md`
- `docs/developer-manual.md`
- `aispecs/devin-teamreview_spec_functional.md`
- `aispecs/devin-teamreview_spec_technical.md`
- `aiplans/devin-teamreview_plan.md`
