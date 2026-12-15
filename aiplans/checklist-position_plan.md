# Position of the `User Commands` checklist — implementation plan

Implements [checklist position F](../aispecs/checklist-position_spec_functional.md) as specified in [checklist position T](../aispecs/checklist-position_spec_technical.md). Checked against integration commit `c49b3d7`, which retains the relevant client and checklist flow and updates the live fixture cleanup. Run the card's permitted focused tests after the code is committed and run mypy across `kankan/`. Use the project virtualenv from the card worktree.

## 1. Trello client and fake (T§2, T§4)

- `kankan/trello.py` `create_checklist`: optional `pos: Optional[float] = None`, added to the body only when given.
- `tests/fakes/fake_trello.py` checklist creation: honour a numeric `pos` and `top`, as list creation does; `bottom` or none keeps the current rule.
- Tests in `tests/test_trello_v02.py`: `pos` sent only when given; the fake orders checklists by it.

## 2. Placement in `ensure_items` (T§2)

- `kankan/checklists.py`: add `position_above(card, name)`; `ensure_items` passes `pos=position_above(card, WORKFLOW)` when it creates `USER_COMMANDS`, from the live card it just read.
- Tests in `tests/test_checklists.py`: the `position_above` cases and the `ensure_items` cases of T§5 (functional tests 1 to 4).
- `tests/test_normalize.py`: the question card routed with `skip analysis phase` has `User Commands` before `Workflow` in board order (functional test 5).

## 3. Live check, requirements, version

- `tests/live/test_trello_live.py`: the live check of T§5 uses a tracked fixture list so the live-run cleanup can purge it. Run it in the live release check.
- `aispecs/kanban_requirements.md` C7: the optional `pos` (T§3), in the same commit.
- Increment `kankan/VERSION`. Drop "(not implemented)" from the two `checklist-position` titles.

## Affected files

- kankan/trello.py
- kankan/checklists.py
- kankan/VERSION
- tests/fakes/fake_trello.py
- tests/test_trello_v02.py
- tests/test_checklists.py
- tests/test_normalize.py
- tests/live/test_trello_live.py
- aispecs/kanban_requirements.md
- aispecs/checklist-position_spec_functional.md
- aispecs/checklist-position_spec_technical.md
