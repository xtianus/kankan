# Agent type labels for every phase — implementation plan

Implements [phase labels F](../aispecs/phase-labels_spec_functional.md) as specified in [phase labels T](../aispecs/phase-labels_spec_technical.md). Checked against `kankan-agents` at `6f52d71`, merged into the card branch: the harness switches it brought change how the types of a phase are found, not the fallback of step 3 (`ctx.phase_types` still gives them). Create the worktree's `.venv` first ([developer manual §1](../docs/developer-manual.md#1-setup-and-tests)). In each step write the tests first and see them fail.

## 1. Names and recognition (T§1)

- `tests/test_labels.py`: new rows of the `is_dynamic` table; `is_agent_label` with and without a phase; `agent_label_name`.
- `kankan/labels.py`: `AGENT_LABEL_PREFIXES`, `agent_label_name`, `is_agent_label`; `is_dynamic` built on it.

## 2. The label at activation (T§2)

- `tests/test_launcher_activation.py`: F§7 checks 1 to 6 and 8. `test_implementer_label_added_at_activation` asserts that an analysis activation adds no label: change it to expect no `impl:` label and one `analysis:` label.
- `kankan/activation.py`: the shared find, create and colour helper, `phase_label`, the condition of the `label` step in `activate`, the choice in `finish`, and the docstrings of `finish`, `Activated` and `AFTER_LOCK_STEPS`.
- Every activation outside Implementation now reads the board once more. Correct the tests that count requests or compare a card's exact labels: the launcher, qa and dispatcher files first, then those the full run of step 7 finds, since many files activate a card.

## 3. The reviewer preference (T§3)

- `tests/test_choose_type.py` and `tests/test_devin_catalog_refresh.py`: check 7, with the `analysis:` label added to the card before the `impl:` label, and a user label `claude-related` before it.
- `kankan/dispatcher.py`: the harness fallback in `choose_type`.

## 4. `kankan doctor` (T§4)

- `tests/test_labels.py`: replace the tests of the archived-cards read (`..._reads_no_archived_cards`, `..._sees_a_change_during_the_archived_read`) and rewrite `test_obsolete_labels_are_those_no_card_carries` to the new rule.
- `tests/test_doctor.py`: checks 9 to 11. `test_doctor_keeps_labels_that_any_card_carries` and `test_doctor_deletes_no_label_without_all_archived_cards` follow the new rule.
- `tests/test_destroy_trello.py`: the full-page error no longer has a reason. The other tests of `closed_cards` stay, since `destroy` uses it.
- The fake board already returns the open cards of archived lists and each list's `closed` state.
- `kankan/labels.py`, `kankan/doctor.py`, `kankan/messages.py`, `kankan/trello.py`.

## 5. `kankan destroy` (T§5)

- `tests/destroy_helpers.py`: agent type labels on a card of kankan's lists, on the card in `Ideas` and on no card. `tests/test_destroy.py`, `tests/test_destroy_board.py`, `tests/test_destroy_run.py`: check 12, a label that appears after the inventory, an unreadable adapter file.
- `kankan/adapters.py` (`shipped_types`), `kankan/destroy.py` (`board_plan`, the comments and docstrings that say "Resume label"), `kankan/messages.py` (the texts of T§5, and every other `destroy` text that tells the user which labels to delete by hand).

## 6. Documents and version

- The specification changes of T§8; drop "(not implemented)" from the two `phase-labels` titles.
- `aispecs/kanban_requirements.md` as in T§6, in the same commit as the code.
- `tests/test_acceptance_index.py`: the `phase-labels` entry with twelve checks and its count; the `obsolete-labels` targets renamed in step 4.
- `docs/user-manual.md`: §5.2 (the labels of all phases, and that only `impl:` has an effect), the paragraph on `kankan doctor` (archived cards and lists do not count) and the one on `kankan destroy`.
- `aiknowledge/trello.md`, `aiknowledge/destroy.md` and `aiknowledge/workflow.md`: the lines on labels.
- Increment `kankan/VERSION`.

## 7. Checks

- `.venv/bin/mypy` exits 0.
- The focused files of the steps above, then the full suite as the card's workflow asks: `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal`.

## Affected files

- `kankan/labels.py`
- `kankan/activation.py`
- `kankan/dispatcher.py`
- `kankan/adapters.py`
- `kankan/doctor.py`
- `kankan/destroy.py`
- `kankan/messages.py`
- `kankan/trello.py`
- `kankan/VERSION`
- `tests/destroy_helpers.py`
- `tests/test_labels.py`
- `tests/test_launcher_activation.py`
- `tests/test_choose_type.py`
- `tests/test_devin_catalog_refresh.py`
- `tests/test_doctor.py`
- `tests/test_destroy.py`
- `tests/test_destroy_board.py`
- `tests/test_destroy_run.py`
- `tests/test_destroy_trello.py`
- `tests/test_adapters_v2.py`
- `tests/test_acceptance_index.py`
- `aispecs/phase-labels_spec_functional.md`
- `aispecs/phase-labels_spec_technical.md`
- `aispecs/obsolete-labels_spec_functional.md`
- `aispecs/obsolete-labels_spec_technical.md`
- `aispecs/devin-harness_spec_technical.md`
- `aispecs/kanban_requirements.md`
- `aispecs/workflow_spec_functional.md`
- `aispecs/workflow_spec_technical.md`
- `aispecs/workflowagents_spec_technical.md`
- `aispecs/workflowops_spec_functional.md`
- `aispecs/workflowops_spec_technical.md`
- `docs/user-manual.md`
- `aiknowledge/destroy.md`
- `aiknowledge/trello.md`
- `aiknowledge/workflow.md`
