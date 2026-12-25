# Long findings of `kankan doctor` continue on the next row — implementation plan

Implements the [functional](../aispecs/doctor-width_spec_functional.md) (`F§`) and [technical](../aispecs/doctor-width_spec_technical.md) (`T§`) specifications. Commit once, at the end.

Checked against `kankan-agents` dd41f3b (0.3.10): it changes neither `kankan/doctor.py` nor `_cmd_doctor`, nor the specification passages of T§4. This branch starts from c246e0c (0.3.6).

1. **Tests first**, in `tests/test_doctor.py`, as in T§3: F§4 tests 1 to 7, and the other texts of T§3. See them fail, except those of F§4 tests 6 and 7, which protect what must not change and pass from the start.
2. **Wrapping** (T§1), in `kankan/doctor.py`: the two constants, the helper for the start of the line, `finding_rows`, and its name in `__all__`.
3. **Command line** (T§2), in `kankan/cli.py`: the `found` callback of `_cmd_doctor` prints `finding_rows`.
4. **Documents and version.**
   - Remove "(not implemented)" from both specification titles.
   - Apply the changes of T§4 to the operations and doctor-output specifications.
   - `tests/test_acceptance_index.py`: map the seven acceptance tests in `ACCEPTANCE` and add `'doctor-width': 4` to `SECTIONS`.
   - Set `kankan/VERSION` to 0.3.11, above the 0.3.10 of `kankan-agents`.
   - The user manual shows no output of `doctor` and does not change.
5. **Verify.** Create the worktree's `.venv` if it is missing. Run `.venv/bin/mypy` and `tests/test_doctor.py` with `tests/test_acceptance_index.py`, then the full suite as in the [developer manual §1](../docs/developer-manual.md#1-setup-and-tests). Try the change with `.venv/bin/kankan doctor --no-fix`, which writes nothing (the installed `kankan` would run the old code): above "Manual steps:" and "Suggestions:", a row over 120 characters holds a single word after the first two columns. A `running-version` manual step and exit status 14 are expected, because the running kankan is another version.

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
