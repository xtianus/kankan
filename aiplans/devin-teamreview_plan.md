# Devin teammates that answer — implementation plan

Implements [devin-teamreview functional](../aispecs/devin-teamreview_spec_functional.md) and [technical](../aispecs/devin-teamreview_spec_technical.md) specifications. Card `dacAgsV2`.

## Step 1 — the shipped Devin template

- In `kankan/adapters_default.json`, change `devin.teamreview` from `--permission-mode normal` to `--permission-mode dangerous` (technical §2). Leave the `model_check` template on `normal`.
- Tests in `tests/test_adapters_v2.py`:
  - The default Devin adapter's `teamreview` contains the adjacent pair `--permission-mode dangerous` and not `normal`.
  - A user adapter layer that sets `devin.teamreview` keeps its value. Reuse the `project(tmp_path, {...})` helper and enable Devin as `tests.helpers.enable_devin` does.

## Step 2 — the round's instruction

- `kankan/messages.py`: add `TEAMREVIEW_PREAMBLE` (with `{budget}` and `{minutes}`, ending with a blank line) and `TEAMREVIEW_PROMPT_UNREADABLE` (with `{path}` and `{error}`), next to the other `TEAMREVIEW_*` messages.
- `kankan/teamreview.py`:
  - Add `PROMPT_NAME = "kankan-teamreview-prompt.md"` and a helper `budget_minutes(minutes)` that returns `max(1, minutes * 2 // 3)`.
  - Read the caller's prompt first: in `prepare`, before `_snapshot`, read the prompt bytes (`Path.read_bytes` on the resolved path). On `OSError` (including `IsADirectoryError`), raise `KankanError(Status.NEEDS_ACTION, TEAMREVIEW_PROMPT_UNREADABLE)`. This way no snapshot is left behind.
  - After `_snapshot`, find the administrative directory with `_registration(project, path)`. Write the preamble and the prompt bytes with `os.open(..., O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0o600)`. Then pass the combined path to `teammates(..., prompt_file=<combined>)`. The existing `except KankanError` already removes the snapshot. Also catch `OSError`: remove the snapshot and raise `TEAMREVIEW_COPY_FAILED`, like `_snapshot` does.
  - Leave `teammates()` and `teamreview-run.sh` unchanged.
- Tests in `tests/test_teamreview.py`:
  - **Wrapper test:** update `test_teamreview_wrapper_redirects_prompt_to_stdin_and_preserves_exit_code`. `argv[2]` is the combined file under `.git/worktrees/<snapshot>/`. The output is the snapshot `cwd`, the preamble with 10 and 15, then the prompt unchanged. Add a non-ASCII line to the prompt.
  - **Budget:** with `teamreview_timeout_minutes` 30 and 1, the preamble shows 20/30 and 1/1. Unit-test `budget_minutes` as well.
  - **Unreadable prompt:** `kankan teamreview --file <missing>` and `--file <directory>` give `needs_action` with the message, and the snapshot path does not exist.
  - **Cleanup:** after `remove_snapshot`, the combined file no longer exists. During the round it is absent from the snapshot tree and the card worktree's `git status` is clean.

## Step 3 — documentation and version

- `docs/adapter-notes.md` (Devin "Print and permissions" bullet): add the `swe-2-1-xhigh` evidence of technical §1, and say that team review uses `dangerous` for that reason.
- `docs/user-manual.md` §4.2: add one or two sentences on the rules and time budget that kankan gives every teammate, and on Devin's read-only access being an instruction, not an enforcement.
- `kankan/VERSION`: 0.2.95 → 0.2.96 (or the next number at implementation time).
- `aispecs/kanban_requirements.md`: no change (nothing kankan requires from the board changes).

## Step 4 — verification

- `.venv/bin/mypy` exits 0.
- Full suite: `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal`.
- Optional manual check: install a build with Devin ticked on `Team Review Agents`, run `kankan teamreview --file <prompt> --json` from an analysis worktree, and run the Devin `argv` with `timeout`. It should print findings and no `rejected a tool call` warning (functional §3 tests 1–2).

## Affected files

- `kankan/adapters_default.json`
- `kankan/messages.py`
- `kankan/teamreview.py`
- `kankan/VERSION`
- `tests/test_teamreview.py`
- `tests/test_adapters_v2.py`
- `docs/adapter-notes.md`
- `docs/user-manual.md`
- `aispecs/devin-teamreview_spec_functional.md`
- `aispecs/devin-teamreview_spec_technical.md`
- `aiplans/devin-teamreview_plan.md`
