# Normalizing a card again — implementation plan

Implements the [functional](../aispecs/renormalize_spec_functional.md) (`F§`) and [technical](../aispecs/renormalize_spec_technical.md) (`T§`) specifications. Commit once, at the end.

Checked against `kankan-agents` 3e2fd37 (0.3.11), which this branch has merged and which offers the `do not use` boxes. Checked again when implementation started: `kankan-agents` is still at 3e2fd37 and the plan holds; the version is therefore 0.3.12.

A trial of steps 2 to 4 in a throwaway copy of 3e2fd37 passed mypy, and tests like those of F§6 1, 2, 7 and 9 failed without the change and passed with it. In `tests/test_normalize.py`, `test_checklists.py`, `test_records.py` and `test_card_add.py`, only the tests named in step 1 as needing a change failed.

## Steps

1. **Tests first.**
   - In `tests/test_normalize.py`, add the tests of T§6. The fake board's `inject` refuses a request (`400`), and `user_move` with a list made by `add_list` gives the list of the user.
   - `test_normalization_steps_and_stays`: the entry's `stay` is any non-empty text, the same after the `✅ ` is removed by hand and different in the next stay. Its last part uses no record: the second comment comes without one.
   - `tests/test_records.py`: remove `normalization_stay` from the three places that name it, and read a blob that still has it.
   - Run both files and see the new expectations fail. F§6 tests 3 and 8, and the removal of `✅ ` by hand, protect what must not change and may pass from the start.
2. **When a card is normalized** (T§1), in `kankan/normalize.py`: the new check, used in `_one` and `normalize`. Update the module's docstring, which says that the prefix appears only once everything else is on the card.
3. **The identifier of a stay** (T§2): `_stay` in `kankan/normalize.py`, without the record; remove `normalization_stay` from `kankan/cards.py`, and the imports no longer used.
4. **The ticks of the added boxes** (T§3): `wanted_items` in `kankan/normalize.py`, with its docstring.
5. **Documents and version.**
   - Remove "(not implemented)" from both specification titles and apply T§7. The functional specification then says `do not use` itself, so in the paragraph "Names of the agent boxes" of the technical one keep only what it says about the `only use` boxes and `FORMER_NAMES`.
   - `tests/test_acceptance_index.py`: map the nine tests in `ACCEPTANCE` and add `'renormalize': 6` to `SECTIONS`.
   - `docs/user-manual.md`, section on `Normalization`: a card that comes back is prepared again, keeps its ticks and gets the missing boxes.
   - `aiknowledge/workflow.md`, the `normalize` item: the entry in `normalization.json` tells the current stay, the title alone does not.
   - `kankan/VERSION`: the next version after the one of `kankan-agents` at that moment.
6. **Verify.** Create the worktree's `.venv` if it is missing. Run `.venv/bin/mypy`, then the changed test files, then the full suite as in the [developer manual §1](../docs/developer-manual.md#1-setup-and-tests).

## Affected files

- `aiknowledge/workflow.md`
- `aiplans/renormalize_plan.md`
- `aispecs/partner-tests_spec_technical.md`
- `aispecs/renormalize_spec_functional.md`
- `aispecs/renormalize_spec_technical.md`
- `aispecs/strong-weak_spec_functional.md`
- `aispecs/strong-weak_spec_technical.md`
- `aispecs/workflow_spec_functional.md`
- `aispecs/workflow_spec_technical.md`
- `docs/user-manual.md`
- `kankan/VERSION`
- `kankan/cards.py`
- `kankan/normalize.py`
- `tests/test_acceptance_index.py`
- `tests/test_normalize.py`
- `tests/test_records.py`
