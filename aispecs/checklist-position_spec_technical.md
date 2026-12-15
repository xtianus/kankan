# Position of the `User Commands` checklist — technical specification

Implements [checklist position F](checklist-position_spec_functional.md). It changes the writing rule of [workflow T§4.3](v0.2/workflow_spec_technical.md#43-checklists) and board requirement C7 ([kanban requirements](kanban_requirements.md)).

## 1. Cause

All the callers that add `User Commands` (`analysis`, `agentcmds`, `normalize.route`, `unheld`) go through `checklists.ensure_items`. Previously, it sent only the checklist name, so Trello placed the new checklist at the bottom of the card. The [Trello card checklist creation endpoint](https://developer.atlassian.com/cloud/trello/rest/api-group-cards/#api-cards-id-checklists-post) accepts a `pos` parameter.

## 2. The position sent

Implements [F§2](checklist-position_spec_functional.md#2-where-kankan-adds-user-commands).

- `TrelloClient.create_checklist(card_id, name, pos=None)`: with `pos` a number, the body adds `pos`; with `None` it stays `{"name": name}` and Trello puts the checklist at the bottom, as today. Write recovery (`_write_once` with the lookup by name) is unchanged: a checklist created by an ambiguous failure is found by name wherever it was placed.
- `checklists.position_above(card, name) -> float | None`: the position directly above the uppermost checklist named `name` on the card (exact name, as `_checklists`), or `None` when the card has none. With `target` that checklist and `above` the checklist of greatest `pos` lower than `target.pos` among all the card's checklists (any name), it returns `(above.pos + target.pos) / 2`, or `target.pos / 2` without `above`. Trello positions are positive, so the result is positive.
- `checklists.ensure_items`, when it must create the checklist and `checklist == USER_COMMANDS`, passes `pos=position_above(card, WORKFLOW)` computed from the live card it has just read; the other checklists (`Workflow`, `kankan`) are created as today, without `pos`. The position is computed only at creation: an existing `User Commands` checklist is never moved, and kankan sends no `PUT /1/checklists/{id}`.

### 2.1 Limitations

- Two checklists at the same position as `Workflow`, or positions so close that their midpoint equals one of them, leave `User Commands` at a tie with its neighbour; Trello then orders the tie by its own rule. Positions written by Trello's UI and API are spread far apart, so this needs a hand-crafted card; it is accepted.
- A `Workflow` checklist added or moved by the user between kankan's read and its write leaves `User Commands` relative to the position kankan read. It is accepted, like the other races of a single poll.

## 3. Board requirements

`aispecs/kanban_requirements.md` C7 adds: the creation may give the checklist's position (a positive number); kankan places `User Commands` directly above `Workflow` that way, and creates the other checklists without a position (at the bottom). The endpoint column adds `pos`. The implementation commit revises it, as the project rules require.

## 4. Test fake

`tests/fakes/fake_trello.py`, checklist creation (`POST /1/cards/{id}/checklists`): a numeric `pos` (number or numeric string) is stored as given. The value `top` places it above the card's first checklist. The value `bottom` and an absent `pos` place it after every existing checklist on the card. The card read returns checklists with their `pos`, which `checklists._checklists` uses to sort them.

## 5. Test strategy

- Unit tests in `tests/test_checklists.py` for `position_above`: no `Workflow` (`None`); `Workflow` alone (half its position); a checklist of the user's above `Workflow` (the midpoint); one below `Workflow` (ignored); two `Workflow` checklists (above the uppermost).
- `ensure_items` against the fake board: `User Commands` created on a card with `Workflow` sorts directly above it, with the user's checklists above and below staying in place ([F§3](checklist-position_spec_functional.md#3-acceptance-tests) tests 1 and 2); without `Workflow` it goes last (test 3); with `User Commands` already below `Workflow`, a new item is added and no checklist moves, and no `PUT` on a checklist is sent (test 4); a `Workflow` checklist created by `ensure_items` still sends no `pos`.
- `tests/test_trello_v02.py` (or `tests/test_trello.py`): `create_checklist` sends `pos` only when given.
- One existing flow test that routes a question card with `skip analysis phase` (test 5) or requests an approval asserts that `User Commands` comes before `Workflow` in the card's checklists in board order.
- Live check in `tests/live/test_trello_live.py`: create `Workflow`, then `User Commands` with `position_above`, and read the card: Trello returns `User Commands` with a lower `pos` than `Workflow`. It confirms that Trello honours a numeric `pos` on checklist creation.
