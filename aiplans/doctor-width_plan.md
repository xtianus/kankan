# Long findings of `kankan doctor` continue on the next row — implementation plan

Implements the [functional](../aispecs/doctor-width_spec_functional.md) (`F§`) and [technical](../aispecs/doctor-width_spec_technical.md) (`T§`) specifications. Commit once, at the end.

Checked against `kankan-agents` c246e0c.

1. **Tests first**, in `tests/test_doctor.py`, as in T§3: F§4 tests 1 to 7, a text with a line break and an empty text. See them fail, except those of F§4 tests 6 and 7, which protect what must not change and pass from the start.
2. **Wrapping** (T§1), in `kankan/doctor.py`: the two constants, the helper for the start of the line, `finding_rows`, and its name in `__all__`.
3. **Command line** (T§2), in `kankan/cli.py`: the `found` callback of `_cmd_doctor` prints `finding_rows`.
4. **Documents and version.**
   - Remove "(not implemented)" from both specification titles.
   - `aispecs/workflowops_spec_functional.md` §4 and `aispecs/workflowops_spec_technical.md` §4: where they say how findings are printed, add that long ones continue on the next row, with a link to the new specification.
   - `aispecs/doctor-output_spec_functional.md` §2 item 1 and `aispecs/doctor-output_spec_technical.md` §4: one link each to the new specification.
   - `tests/test_acceptance_index.py`: map the seven acceptance tests in `ACCEPTANCE` and add `'doctor-width': 4` to `SECTIONS`.
   - Increment `kankan/VERSION` above the version of `kankan-agents`.
   - The user manual shows no output of `doctor` and does not change.
5. **Verify.** Create the worktree's `.venv` if it is missing. Run `.venv/bin/mypy` and `tests/test_doctor.py` with `tests/test_acceptance_index.py`, then the full suite as in the [developer manual §1](../docs/developer-manual.md#1-setup-and-tests). Run `.venv/bin/kankan doctor --no-fix`, which writes nothing, and check that rows over 120 characters hold a single word after the first two columns.

## Affected files

- `aiplans/doctor-width_plan.md`
- `aispecs/doctor-output_spec_functional.md`
- `aispecs/doctor-output_spec_technical.md`
- `aispecs/doctor-width_spec_functional.md`
- `aispecs/doctor-width_spec_technical.md`
- `aispecs/workflowops_spec_functional.md`
- `aispecs/workflowops_spec_technical.md`
- `kankan/VERSION`
- `kankan/cli.py`
- `kankan/doctor.py`
- `tests/test_acceptance_index.py`
- `tests/test_doctor.py`
