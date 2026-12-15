# Board with too many lists — implementation plan

Implements [too-many-lists F](../aispecs/too-many-lists_spec_functional.md) and [T](../aispecs/too-many-lists_spec_technical.md). Checked against `kankan-agents` at `857b38d`. The Trello client still reads the error body before mapping 401 and 403, and its newer purge retry logic applies only to transient errors. The test policy is read again once the branch contains code changes.

## 1. Fake Trello faults (T§6)

- In `tests/fakes/fake_trello.py`, handle the faults `too_many_lists` (403, plain body `BOARD_TOO_MANY_LISTS`) and `too_many_lists_json` (403, JSON body with `error: BOARD_TOO_MANY_LISTS`) next to the existing `400/401/403` faults.
- Tests: none of their own; used by the next steps.

## 2. Client detection and messages (T§2, T§3)

- `kankan/messages.py`: `TOO_MANY_LISTS` (`{name}`) and `TRELLO_TOO_MANY_LISTS` (`{method}`, `{path}`), worded as in T§3 and F§2.
- `kankan/trello.py`: the constant `BOARD_TOO_MANY_LISTS`, the predicate `_too_many_lists`, the `NEEDS_ACTION` raise in `_request` before the 401/403 mapping, and the re-raise with the list name in `create_list` around `_write_once`.
- Tests in `tests/test_trello.py`: `create_list` under both faults (status, message naming the list, data `reason`, one POST and no board read for `find`); another request under the fault (`TRELLO_TOO_MANY_LISTS`); injected `401` and plain `403` still `CONFIG_ERROR` with `refused the credentials`; the new messages contain neither `credentials` nor `--reauth`.

## 3. Commands (T§4)

The CLI tests showed that a first `init` needs a pending binding record for a rerun and that `doctor` needs to propagate the list-limit error through its report handler. Implement both as described in T§4.

- `tests/test_init.py`: the fault on the second `POST /1/lists` → status 14 and `Too many lists in board`; rerun without the fault → each workflow list exists once, the first created one reused. Repeat interactively with a custom prefix and with no prefix, accepting the pending prefix and checking that the adopted list keeps its ID. Check that a retry without a terminal also reuses the saved prefix and preserves the choice to skip normalization.
- `tests/test_doctor.py`: a deleted workflow list and the fault → `NEEDS_ACTION` from the repair; `--no-fix` → the usual manual check.
- `tests/test_migrate.py`: the fault on the second list creation → `NEEDS_ACTION`, no card moved, board version still 1; rerun → migration completes, the list created first reused.
- `tests/test_destroy_board.py`: add the `NEEDS_ACTION` error carrying `reason: BOARD_TOO_MANY_LISTS` to the `_unreadable_status` cases, expecting `None`.

If a test shows that a command catches the error and turns it into something else, fix that command so it propagates the `NEEDS_ACTION` error, and add the file to the affected files.

## 4. Specifications, documentation, version

- `aispecs/v0.2/workflowops_spec_functional.md` §8: the row of F§4; `aispecs/v0.2/workflowops_spec_technical.md` §8: the matching mechanism row (client `_request`/`create_list`, `NEEDS_ACTION`).
- `aispecs/kanban_requirements.md` L1: the 403 `BOARD_TOO_MANY_LISTS` behaviour kankan relies on (T§5).
- `docs/user-manual.md` §7: one bullet on `Too many lists in board` and how to free room.
- `aiknowledge/live-tests.md` and `aiknowledge/trello.md`: the answer is reported as a board without room, not as refused credentials.
- Drop "(not implemented)" from both titles of the feature's specification files.
- Increment `kankan/VERSION` from 0.2.34 to 0.2.35.
- Run `.venv/bin/mypy` and the tests allowed by the card workflow. For a full run, use `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal` with the live Trello marker excluded when the shared test board is in use.

## Affected files

- `aiplans/too-many-lists_plan.md`
- `kankan/trello.py`
- `kankan/messages.py`
- `kankan/init.py`
- `kankan/doctor.py`
- `kankan/VERSION`
- `tests/fakes/fake_trello.py`
- `tests/live/e2e_support.py`
- `tests/test_trello.py`
- `tests/test_init.py`
- `tests/test_doctor.py`
- `tests/test_migrate.py`
- `tests/test_destroy_board.py`
- `aispecs/too-many-lists_spec_functional.md`
- `aispecs/too-many-lists_spec_technical.md`
- `aispecs/v0.2/workflowops_spec_functional.md`
- `aispecs/v0.2/workflowops_spec_technical.md`
- `aispecs/kanban_requirements.md`
- `docs/user-manual.md`
- `aiknowledge/live-tests.md`
- `aiknowledge/trello.md`
