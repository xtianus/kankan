# Reading and editing a card's description — implementation plan

Implement the [functional specification](../aispecs/card-edit_spec_functional.md) with the [technical specification](../aispecs/card-edit_spec_technical.md) (F and T below). Everything goes in one commit at the end, because the board requirements, the version and the installed program change together.

## 1. The two operations

Write the tests of T§6 for this step first, in `tests/test_card_edit.py`, reusing the fixtures and the `run` helper style of `tests/test_card_add.py`.

- `kankan/cardadd.py`: move the blank description check to `check_description`, called by `check_content`. `kankan/inspector_publish.py` uses `check_content` and must behave as before.
- `kankan/cardedit.py`, new: the card argument (T§2), the lookup in one live snapshot with the binding check, `read`, and `edit` with its checks and write under `project_lock` (T§3) and its error mapping (T§4).
- `kankan/messages.py`: help texts, results and refusals beside the other `CARD_*` texts, worded as in F§§2–4.

Check that the fake board can put an open card in an archived list and answer a truncated, lost or redirected `PUT`. Its fault injection and the `route` wrappers of `tests/test_card_add.py` should be enough. Extend `tests/fakes/fake_trello.py` only if a case cannot be expressed.

## 2. The command line

- `kankan/cli.py`: the `read` and `edit` parsers, the dispatch on the action in `_cmd_card`, the plain output of `read` (T§1), the two pairs in `LAUNCHER_COMMANDS`, and the comment above `SELF_CHECKING_COMMANDS`.
- `tests/test_board_version.py`: both commands in the self-checking cases.
- `tests/test_agentcmds.py`: `card read` and `card edit` in the parameters of the hand-over tests, beside `card add`.
- `tests/test_build.py`: extend the `card add` tests for a called copy to `card read` and `card edit`: handed over by default, run in the copy with `KANKAN_OWN_CODE=1` or when the launcher's kankan cannot start.

## 3. Instructions and documents

- `kankan/skills/kankan-workflow/SKILL.md`: the new section and the rule in "Processes you start" (T§5). `tests/test_skill_texts.py`: update the assertion on that rule and add one test for the new section (the explicit-request rule, reading before editing, the quoting advice, no workaround after a refusal, one repetition only when the message says it is safe, never `fail` or `block` for it).
- `aispecs/background-work_spec_technical.md`: the quoted rule, with the wording of the skill.
- `AGENTS.md`: the line of T§5.
- `docs/user-manual.md`: extend the paragraph on asking an agent to add a card with a request to change one, the lists and held cards where it is refused, and the warning that the last write wins. Add both commands to the command table.
- `docs/developer-manual.md` §1, `aispecs/kankan-path_spec_functional.md` §§2–3 and `aispecs/kankan-path_spec_technical.md` §§1–2 and §6: name the two commands where `card add` is named as handed over.
- `aispecs/kanban_requirements.md`: B3, C1 and C9, in the same commit as the code.
- `aiknowledge/architecture.md` (the commands handed over) and `aiknowledge/trello.md` (how `card edit` treats unclear answers).
- Remove "(not implemented)" from the titles of both specification files.

## 4. Version and verification

- Increment `kankan/VERSION` from the integration branch's value (0.3.6 when this plan was written).
- Create the worktree's `.venv` when it is missing (developer manual §1). While working, run `tests/test_card_edit.py`, `tests/test_card_add.py`, `tests/test_agentcmds.py`, `tests/test_board_version.py`, `tests/test_build.py`, `tests/test_skill_texts.py` and the Inspector publication tests.
- Run `.venv/bin/mypy`, which must exit 0.
- Run the full suite once at the end, as the card's test policy asks: `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal`.
- Check the acceptance list F§5 against the tests.

## Affected files

- AGENTS.md
- aiknowledge/architecture.md
- aiknowledge/trello.md
- aispecs/background-work_spec_technical.md
- aispecs/card-edit_spec_functional.md
- aispecs/card-edit_spec_technical.md
- aispecs/kanban_requirements.md
- aispecs/kankan-path_spec_functional.md
- aispecs/kankan-path_spec_technical.md
- docs/developer-manual.md
- docs/user-manual.md
- kankan/VERSION
- kankan/cardadd.py
- kankan/cardedit.py
- kankan/cli.py
- kankan/messages.py
- kankan/skills/kankan-workflow/SKILL.md
- tests/fakes/fake_trello.py
- tests/test_agentcmds.py
- tests/test_board_version.py
- tests/test_build.py
- tests/test_card_edit.py
- tests/test_skill_texts.py
