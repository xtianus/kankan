# Hold before implementation — implementation plan

Card `4fJmDJVD`. Implements [hold-before-implementation F](../aispecs/hold-before-implementation_spec_functional.md) as described in [hold-before-implementation T](../aispecs/hold-before-implementation_spec_technical.md). Each step leaves the tests it names passing. Write the tests of a step before its code.

Create this worktree's `.venv` first ([developer manual §1](../docs/developer-manual.md#1-setup-and-tests)).

## 1. The option (T§1)

- `kankan/checklists.py`: the constant and its place in `WORKFLOW_ITEMS`.
- `kankan/workflow.py`: the predicate `hold_before_implementation`.
- `docs/user-manual.md`: the row of the configuration reference, which a test compares with `tune.SETTINGS`. `kankan.tune/config.properties`: the two documentation lines, in the form kankan writes them.
- Tests: the exact tuple in `tests/test_checklists.py`; key and default in `tests/test_tune_settings.py`; scripted answers and the new question in `tests/test_init.py`; the predicate (item ticked, unticked, missing with each default, `question` label, question record) in `tests/test_hold_before_implementation.py`.

## 2. `HOLD` in the transition (T§2)

- `kankan/cards.py`: `Record.pending_hold`, `_SETTLED`, `_settled_form`, the step in `_complete` with the fault point `v2_transition_after_hold`, and the docstrings of `transition` and `_complete`.
- `kankan/labels.py`: the docstring of `clear_causes`.
- Tests in `tests/test_transitions.py` and `tests/test_convergence.py`: the order of the two requests, a crash at each point, a failing label request, `HOLD` removed after the arrival, a move by the user while pending.

## 3. Completion of the analysis (T§3)

- `kankan/unheld.py`: `complete_analysis` and `_completions`.
- `kankan/agentcmds.py`: `_complete` carries `pending_hold` of the first run in a rerun.
- `kankan/launcher.py`: `board_check` reads the record again before it acts on `HOLD`.
- Tests: `tests/test_agentcmds.py` for `kankan done` and its rerun; `tests/test_hold_before_implementation.py` for F§6 tests 2 to 6 and 9 to 12. Include the approval ticked while the launcher holds the card (in `tests/test_suspension.py`, next to the existing approval test), and check there that the analyst gets no suspension request.

## 4. Leaving `Normalization` (T§4)

- `kankan/normalize.py`: the `release` entry, `route_normalized`, `route_card` (which tells whether the move settled), `_resume_release`, the guard on pending records in `_one` and `normalize`, and the module docstring describing `normalization.json`.
- Tests in `tests/test_normalize.py`: F§6 tests 1, 7 and 8, with and without a record, and an interruption after each step. Write first the test of a move refused for two whole dispatcher cycles on a previously started card: a single interruption does not show the problem, because convergence runs before normalization and repairs it.

## 5. Documents and version

- `docs/user-manual.md`: a paragraph on analysing a batch and releasing it, next to the one on `Workflow` options, including dependent cards and that `HOLD` has to be removed once more on a card that skips the analysis; the sentences on where a dependent card waits and on merge requests.
- `aispecs/hold-before-implementation_spec_functional.md` and `aispecs/hold-before-implementation_spec_technical.md`: drop "(not implemented)".
- `aispecs/workflow_spec_functional.md` §4.2, §4.3, §5, §5.1, §6.2, §9.3, §9.6, §12, §15 and §17, `aispecs/workflowops_spec_functional.md` §2.1 and §2.5, `aispecs/dependency-waits_spec_functional.md` §2 and `aispecs/workflow_spec_technical.md` §3.2, §4.3, §5.1, §6 and §7.5: one sentence each that links to this feature, as earlier features did. No consolidation.
- `aiknowledge/workflow.md`: how `pending_hold` and the `release` entry work.
- `tests/test_acceptance_index.py`: the section of this feature.
- `kankan/VERSION`: raise it above the integration branch's.

## 6. Verification

Run `.venv/bin/mypy`, then the test files named above (`tests/test_acceptance_index.py` also compares the manual's configuration reference with the settings) together with `tests/test_dispatcher_cycle.py`, `tests/test_dispatcher_crash.py`, `tests/test_question_cards.py`, `tests/test_waiting_prefix.py`, `tests/test_eligibility.py`, `tests/test_normalization_reset.py`, `tests/test_phase_check.py` and `tests/test_limit_reassign.py`, in parallel with `-n 16 --dist worksteal`. The card skips the full suite: follow the test policy of `kankan task`.

## Affected files

- `aiknowledge/workflow.md`
- `aiplans/hold-before-implementation_plan.md`
- `aispecs/dependency-waits_spec_functional.md`
- `aispecs/hold-before-implementation_spec_functional.md`
- `aispecs/hold-before-implementation_spec_technical.md`
- `aispecs/workflow_spec_functional.md`
- `aispecs/workflow_spec_technical.md`
- `aispecs/workflowops_spec_functional.md`
- `docs/user-manual.md`
- `kankan.tune/config.properties`
- `kankan/VERSION`
- `kankan/agentcmds.py`
- `kankan/cards.py`
- `kankan/checklists.py`
- `kankan/labels.py`
- `kankan/launcher.py`
- `kankan/normalize.py`
- `kankan/unheld.py`
- `kankan/workflow.py`
- `tests/test_acceptance_index.py`
- `tests/test_agentcmds.py`
- `tests/test_checklists.py`
- `tests/test_convergence.py`
- `tests/test_hold_before_implementation.py`
- `tests/test_init.py`
- `tests/test_normalize.py`
- `tests/test_suspension.py`
- `tests/test_transitions.py`
- `tests/test_tune_settings.py`
