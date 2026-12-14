# Board with too many lists — implementation plan

Implements [too-many-lists F](../aispecs/too-many-lists_spec_functional.md) and [T](../aispecs/too-many-lists_spec_technical.md). Each step keeps the suite green; run the touched test files serially while working, the full suite at the end (`workflow.tests` is `full`).

## 1. Fake Trello faults (T§6)

- In `tests/fakes/fake_trello.py`, handle the faults `too_many_lists` (403, plain body `BOARD_TOO_MANY_LISTS`) and `too_many_lists_json` (403, JSON body with `error: BOARD_TOO_MANY_LISTS`) next to the existing `400/401/403` faults.
- Tests: none of their own; used by the next steps.

## 2. Client detection and messages (T§2, T§3)

- `kankan/messages.py`: `TOO_MANY_LISTS` (`{name}`) and `TRELLO_TOO_MANY_LISTS` (`{method}`, `{path}`), worded as in T§3 and F§2.
- `kankan/trello.py`: the constant `BOARD_TOO_MANY_LISTS`, the predicate `_too_many_lists`, the `NEEDS_ACTION` raise in `_request` before the 401/403 mapping, and the re-raise with the list name in `create_list` around `_write_once`.
- Tests in `tests/test_trello.py`: `create_list` under both faults (status, message naming the list, data `reason`, one POST and no board read for `find`); another request under the fault (`TRELLO_TOO_MANY_LISTS`); injected `401` and plain `403` still `CONFIG_ERROR` with `refused the credentials`; the new messages contain neither `credentials` nor `--reauth`.

## 3. Commands (T§4)

No production change expected; the tests show the behaviour of F§3 and F§5.

- `tests/test_init.py`: the fault on the second `POST /1/lists` → status 14 and `Too many lists in board`; rerun without the fault → each workflow list exists once, the first created one reused.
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
- Increment `kankan/VERSION` (0.2.31 → 0.2.32, or the next free number on the integration branch).
- Checks: `.venv/bin/mypy` exits 0; full suite `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal`.

## Affected files

- `kankan/trello.py`
- `kankan/messages.py`
- `kankan/VERSION`
- `tests/fakes/fake_trello.py`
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
