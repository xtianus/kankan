# Board with too many lists — technical specification

Implements [too-many-lists F](too-many-lists_spec_functional.md). It changes the error mapping of the Trello client ([operations T§8](v0.2/workflowops_spec_technical.md#8-errors-and-recovery)) and relies on one more behaviour of the board product ([kanban requirements](kanban_requirements.md) L1).

## 1. Trello's answer

At its limit of lists (3000, archived lists included), Trello answers `POST /1/lists` with HTTP 403 and an error body that contains the token `BOARD_TOO_MANY_LISTS` (observed on the test board, 2026-12-14; the exact shape of the body, plain text or JSON, was not recorded). kankan recognises the answer by the status 403 and the token anywhere in the body text, so either shape is matched. The body is already read, redacted and cut to its first 200 characters by `TrelloClient._once`; Trello's error bodies are short, so the cut keeps the token; a body with the token past its 200th character would keep today's message, an accepted limitation.

## 2. Client

- `trello.py` gets a constant `BOARD_TOO_MANY_LISTS = "BOARD_TOO_MANY_LISTS"` and a predicate `_too_many_lists(status, payload) -> bool`: `status == 403` and the token is in `str(payload)` (a string body as `_once` returns it, or a decoded JSON value, should a caller hand one).
- `TrelloClient._request`, before its 401/403 mapping: when `_too_many_lists` holds, it raises `KankanError(Status.NEEDS_ACTION, messages.TRELLO_TOO_MANY_LISTS.format(method=method, path=path), {"status": 403, "reason": BOARD_TOO_MANY_LISTS})`. Every other 401/403 keeps raising `CONFIG_ERROR` with `Trello refused the credentials ({status}) on {method} {path}`, unchanged.
- `TrelloClient.create_list` wraps its `_write_once` call: a `KankanError` whose data has `reason == BOARD_TOO_MANY_LISTS` is raised again as `KankanError(Status.NEEDS_ACTION, messages.TOO_MANY_LISTS.format(name=name), same data)`, so the user sees the name of the list kankan was creating. `_write_once` re-raises any error other than `NETWORK_ERROR` at once, so `find` is not called and nothing is retried; the `@_reports("board")` hook still reports the write, which only costs one extra board read.
- `NEEDS_ACTION` (exit 14) is chosen over `CONFIG_ERROR`: the credentials and configuration are valid, and the user can fix the board and run the command again ([workflow skill statuses](v0.2/workflowskills_spec_technical.md)). Agents never create lists, so no agent sees it.

## 3. Messages

`messages.py` gets two texts, one line each, without credentials or `--reauth`:

- `TOO_MANY_LISTS` (with `{name}`) starts with `Too many lists in board:` and says Trello refused to create the named list because the board reached its list limit, including archived lists. It gives the two ways to free room from F§2 using lists outside kankan's workflow, including the Trello menu path and the warning about permanently deleting cards, and tells the user to run the command again.
- `TRELLO_TOO_MANY_LISTS` (with `{method}`, `{path}`): the same text for a request that is not a list creation (no list name; it ends with `on {method} {path}`). No production path reaches it today; it keeps any future caller from reporting the answer as refused credentials.

## 4. Commands

The CLI prints the propagated `KankanError` and exits with the code of its status.

- `init`: before writing a new registry ID to the board, save the board ID and registry ID in `init-binding.json` in the clone's kankan state directory under the project lock. Before creating lists on a first setup, save the normalization and list prefix choices in the same record. When the live board returns the same pair on a rerun, use that registry ID for the binding check and use the recorded choices as defaults. Older records with just the IDs use the usual defaults. Remove the pending record after saving the configuration. The rerun finds lists by their saved IDs on a configured board and offers adoption by exact name for lists without saved IDs. [Operations T§2.1](v0.2/workflowops_spec_technical.md#21-kankan-init)
- `doctor`: `_repair_lists_and_labels` calls `ensure_lists` only with `fix` and online. `project_checks` passes the list-limit error through to the CLI, which exits with status 14 and the list creation message. Without `fix`, the missing list appears in the manual checks.
- `migrate`: `Migration.lists` calls `ensure_lists` before any card moves or the board version is written; its journal makes the rerun resume, and `ensure_lists` adopts the list created before the refusal by its exact name.
- `destroy`: `_unreadable_status` looks only at `CONFIG_ERROR` (and a 404 `TRELLO_ERROR`): a `NEEDS_ACTION` answer is never taken for an unreadable board, so its behaviour for 401/403 is unchanged.

## 5. Board requirement

[Kanban requirements](kanban_requirements.md) L1 adds: at the board's limit of lists, list creation answers 403 with `BOARD_TOO_MANY_LISTS` in its body, which kankan reports as a board without room, not as refused credentials. The B9 row is unaffected. The knowledge base ([live tests](../aiknowledge/live-tests.md), [Trello notes](../aiknowledge/trello.md)) stops saying that `TrelloClient` reports this answer as refused credentials, and the [user manual](../docs/user-manual.md#7-diagnostics) gets one bullet on the error and how to free room.

## 6. Test strategy

- Fake Trello: a new fault `too_many_lists` answers 403 with the plain body `BOARD_TOO_MANY_LISTS`, and `too_many_lists_json` with `{"message": "Board has too many lists", "error": "BOARD_TOO_MANY_LISTS"}`, so both shapes are covered.
- Client (`tests/test_trello.py`): `create_list` under each fault raises `NEEDS_ACTION` with `TOO_MANY_LISTS` naming the list, data `reason`, and makes a single POST (no find, no retry); another request under the fault raises `TRELLO_TOO_MANY_LISTS`; the injected plain `403` and `401` still raise `CONFIG_ERROR` with `refused the credentials`; the message contains neither `credentials` nor `--reauth`.
- `init` (`tests/test_init.py`): the second list creation refused → exit status 14 and `Too many lists in board`; rerun without the fault → every list once, the first one reused.
- `doctor` (`tests/test_doctor.py`): a deleted workflow list and the fault → `NEEDS_ACTION` from the repair; `--no-fix` → the usual manual check, no error.
- `migrate` (`tests/test_migrate.py`): the second list creation refused → `NEEDS_ACTION`, no card moved, board version still 1; rerun → completes with the first created list reused.
- `destroy` (`tests/test_destroy_board.py`): `_unreadable_status` of the `NEEDS_ACTION` error is `None`; the existing 401/403 cases are unchanged.
- No live test: the test board cannot be brought to 3000 lists on purpose.
