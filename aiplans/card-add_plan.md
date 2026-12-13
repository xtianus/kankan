# Agent card creation implementation plan

Implement the approved [functional specification](../aispecs/card-add_spec_functional.md) using the [technical specification](../aispecs/card-add_spec_technical.md).

## 1. Add the project-scoped command

Register `card add` as self-checking in `kankan/cli.py`, put help and output text in `kankan/messages.py`, and implement validation and placement in `kankan/cardadd.py`. Use one live board snapshot for binding and destination lookup. Use the existing title prefix and board configuration rules. Extend `TrelloClient.create_card` for numeric placement and typed handling of malformed create responses while keeping its single-attempt write. Map creation uncertainty at the command boundary. Add the open-list and create response requirements to `aispecs/kanban_requirements.md` in the same commit as the API changes.

Add focused coverage in `tests/test_card_add.py` via `cli.main`. Exercise valid and invalid arguments, exact names and ID precedence, reserved and rejected titles, normal success with JSON and text output, preservation of multiline descriptions, binding/version failures, and definitive versus uncertain write outcomes. Extend `tests/fakes/fake_trello.py` to model explicit numeric placement and archived-list rejection where the tests need them. Assert that an injected late success causes a single create request and that the card still exists. Update `tests/test_board_version.py` to account for the self-checking command. Run the existing cases in `tests/test_trello.py` and `tests/test_trello_v02.py` to guard the existing create callers.

## 2. Teach the workflow skill and verify the feature

Add syntax, an explicit live-request example and uncertain-create handling to `kankan/skills/kankan-workflow/SKILL.md`. Show the `--pos=<value>` form for negative exponents. Add a short example in the task-preparation section of `docs/user-manual.md` and an entry in its command reference. Keep the existing rules for cards placed in workflow lists. Exercise normalization with a card created by the command in the fake-board tests.

Remove the implementation markers from both feature specifications once implemented and increment `kankan/VERSION` from the integration branch's 0.2.19 to 0.2.20 in the installed-program commit, and once more in each later commit that changes the installed program (0.2.21 for the fixes of review 1, 0.2.22 for those of review 2). Run `.venv/bin/mypy`, then `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal` for the full policy or the relevant tests for the focused policy. Apply the workflow's selected policy when implementing, when the branch includes runtime code.

## Affected files

- aiknowledge/testing.md
- aiknowledge/trello.md
- aispecs/card-add_spec_functional.md
- aispecs/card-add_spec_technical.md
- aispecs/kanban_requirements.md
- docs/user-manual.md
- kankan/VERSION
- kankan/cardadd.py
- kankan/cli.py
- kankan/messages.py
- kankan/skills/kankan-workflow/SKILL.md
- kankan/trello.py
- tests/fakes/fake_trello.py
- tests/test_board_version.py
- tests/test_card_add.py
- tests/test_skill_texts.py
