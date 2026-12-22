# Deletion of obsolete labels by `kankan doctor` — implementation plan

Implements [obsolete labels F](../aispecs/obsolete-labels_spec_functional.md) as specified in [obsolete labels T](../aispecs/obsolete-labels_spec_technical.md). Checked against `kankan-agents` at `64e40a3`. Create the worktree's `.venv` first ([developer manual §1](../docs/developer-manual.md#1-setup-and-tests)). In each step write the tests before the code.

## 1. Recognize and find the labels (T§1, T§2)

- `tests/test_labels.py`: the name table of `is_dynamic`; `obsolete_labels` for labels on no card, on an open card in a kankan list, in a user list and in an archived list, and on an archived card; no `cards/closed` request without candidates; a card archived, restored or given the label while `closed_cards` runs (wrap the reader's `closed_cards`); a label of `cfg.labels` renamed to a dynamic name.
- `kankan/labels.py`: `is_dynamic` and `obsolete_labels`. Update the module docstring. `model_catalog`, `devin_catalog` and `adapters` do not import `labels`, so module-level imports create no cycle.

## 2. Reason of the full archived page (T§3)

- `tests/test_destroy_trello.py`: the full page error has `data["reason"]`.
- `kankan/trello.py`: the constant `TOO_MANY_ARCHIVED` beside `BOARD_TOO_MANY_LISTS`; `closed_cards` passes it as the error's data. Check that `destroy` treats the error as before (`tests/test_destroy_board.py`, `tests/test_destroy_run.py`).

## 3. The doctor check (T§3)

- `tests/test_doctor.py`: F§6 tests 1, 5, 6 and 7. Check also that a run with `fix` and nothing obsolete sends no `DELETE`.
- `kankan/messages.py`: the five texts.
- `kankan/doctor.py`: `_obsolete_labels(project, fix, found)`, called last in `online_checks`.

## 4. Documents and version

- `tests/test_acceptance_index.py`: the entry `obsolete-labels` with the seven scenarios.
- `aispecs/kanban_requirements.md`: T2 and C10 (T§4), in the same commit as the code.
- `aispecs/workflow_spec_functional.md` §4.2, `aispecs/workflow_spec_technical.md` §4.2, `aispecs/workflowops_spec_functional.md` §4 and `aispecs/workflowops_spec_technical.md` §4: the changes listed in F§5 and T§6, with links to the feature's files.
- Drop "(not implemented)" from the two `obsolete-labels` titles.
- `docs/user-manual.md`: the paragraph on `kankan doctor` in the troubleshooting list says that it deletes unused `impl:` and `Resume` labels, and that archived cards count.
- `aiknowledge/trello.md`: one line on which labels `doctor` deletes and why `integration:` labels stay.
- Increment `kankan/VERSION`.

## 5. Checks

- `.venv/bin/mypy` exits 0.
- The focused tests of the files above, then the full suite as the card's workflow asks: `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal`.

## Affected files

- kankan/labels.py
- kankan/trello.py
- kankan/doctor.py
- kankan/messages.py
- kankan/VERSION
- tests/test_labels.py
- tests/test_destroy_trello.py
- tests/test_doctor.py
- tests/test_acceptance_index.py
- tests/test_partners.py
- aispecs/obsolete-labels_spec_functional.md
- aispecs/obsolete-labels_spec_technical.md
- aispecs/kanban_requirements.md
- aispecs/workflow_spec_functional.md
- aispecs/workflow_spec_technical.md
- aispecs/workflowops_spec_functional.md
- aispecs/workflowops_spec_technical.md
- docs/user-manual.md
- aiknowledge/trello.md
