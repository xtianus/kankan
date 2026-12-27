# Phase check, and the version increment of this repository — implementation plan

Implements the [functional](../aispecs/branch-check_spec_functional.md) (`F§`) and [technical](../aispecs/branch-check_spec_technical.md) (`T§`) specifications.

Checked against `kankan-agents` 45d2019 (0.3.33), which adds the usage reserve to the version this branch starts from (fdc737d, 0.3.32). The functions this plan changes are the same in both. The card branch does not merge it: the integrator does. Where both branches add to the same lines (the number of settings in `tests/test_tune_settings.py`, `SECTIONS` in `tests/test_acceptance_index.py`), the merge keeps both additions, and the number of settings is the sum. The files keep the name `branch-check` they had on the card; the feature is called phase check everywhere else.

Each step leaves the program working. In each step write the tests first and see them fail, then keep `.venv/bin/mypy` at exit 0 and the files named under "Tests" green. Commit once, at the end, unless the work is shared with partners.

## Steps

1. **The setting** (T§2).
   - `kankan/tune.py` and `kankan/messages.py`: `phase_check_command`. `kankan.tune/config.properties`: only its documentation lines, as `kankan doctor` writes them; the value comes in step 6. `docs/user-manual.md`: its row in Appendix B, which a test compares with the settings.
   - Tests: `tests/test_tune_settings.py`, `tests/test_acceptance_index.py`.
2. **Running the command** (T§3, T§5).
   - `kankan/integrate.py`: the `env` parameter of `run_command`. New `kankan/phasecheck.py`. `kankan/messages.py`: the messages `PHASE_CHECK_*`.
   - Tests: `tests/test_integrate.py`; new `tests/test_phase_check.py` for the variables, the time limit, `HOLD`, the branch and `HEAD`, the clean worktree and the messages.
3. **Implementation and review** (T§4).
   - `kankan/agentcmds.py`: `impl_done` and `review_done`.
   - Tests: `tests/test_phase_check.py`; `tests/test_agentcmds.py` and `tests/test_merge_request.py` unchanged.
4. **Analysis** (T§4).
   - `kankan/analysis.py`: `ends_analysis`. `kankan/agentcmds.py`: `analysis_done`, which runs the check when `ends_analysis` says so and not only in the branch of `_completes`.
   - Tests: `tests/test_analysis_steps.py`, `tests/test_phase_check.py`; `tests/test_approval_wait.py` unchanged.
5. **Integration** (T§4).
   - `kankan/integrate.py`: `sync` and `integrate`.
   - Tests: `tests/test_phase_check.py`, with the repeated and repaired merge and the moved integration branch; `tests/test_integrate.py` and `tests/test_integration_branches.py` unchanged.
6. **The script of this repository** (T§7, F§3).
   - New `kankan.tune/check-version.py`, and its value in `kankan.tune/config.properties`.
   - Tests: new `tests/test_check_version.py`.
7. **Skills** (T§6).
   - The five `SKILL.md` files named in T§6.
   - Tests: `tests/test_skill_texts.py`.
8. **Documents and version** (T§8).
   - Remove "(not implemented)" from both titles and make the changes listed in T§8. The user manual has no reference to the specifications, the plan or the developer manual.
   - `aiknowledge/architecture.md`: `kankan/phasecheck.py` among the modules, and that `integrate` and `agentcmds` import it inside functions. `aiknowledge/workflow.md`: where the check runs in each phase.
   - `tests/test_acceptance_index.py`: the scenarios of F§5, with the key `branch-check` and section 5.
   - `kankan/VERSION`: the next version after the one of `kankan-agents` at that moment (0.3.34 while it is at 0.3.33).
9. **Verify.** Create the worktree's `.venv` if it is missing. Run `.venv/bin/mypy`, then the full suite as in the [developer manual §1](../docs/developer-manual.md#1-setup-and-tests), or as the card's workflow asks. After the commit, run the script by hand on this card's own branch: it passes. Outside `aiplans/`, `git grep -n branch_check` finds nothing.

The check starts on this repository's own cards only when the user's checkout has the merged setting and script and the installed kankan is updated (F§3.4). Say so in the final comment on the card.

## Affected files

- `AGENTS.md`
- `aiknowledge/architecture.md`
- `aiknowledge/project.md`
- `aiknowledge/workflow.md`
- `aiplans/branch-check_plan.md`
- `aispecs/branch-check_spec_functional.md`
- `aispecs/branch-check_spec_technical.md`
- `aispecs/workflow_spec_functional.md`
- `aispecs/workflow_spec_technical.md`
- `aispecs/workflowops_spec_functional.md`
- `aispecs/workflowops_spec_technical.md`
- `aispecs/workflowskills_spec_functional.md`
- `aispecs/workflowskills_spec_technical.md`
- `docs/developer-manual.md`
- `docs/user-manual.md`
- `kankan.tune/check-version.py`
- `kankan.tune/config.properties`
- `kankan/VERSION`
- `kankan/agentcmds.py`
- `kankan/analysis.py`
- `kankan/doctor.py`
- `kankan/integrate.py`
- `kankan/messages.py`
- `kankan/phasecheck.py`
- `kankan/skills/kankan-analysis/SKILL.md`
- `kankan/skills/kankan-implementation/SKILL.md`
- `kankan/skills/kankan-integration/SKILL.md`
- `kankan/skills/kankan-review/SKILL.md`
- `kankan/skills/kankan-workflow/SKILL.md`
- `kankan/tune.py`
- `tests/test_acceptance_index.py`
- `tests/test_analysis_steps.py`
- `tests/test_check_version.py`
- `tests/test_doctor.py`
- `tests/test_integrate.py`
- `tests/test_phase_check.py`
- `tests/test_skill_texts.py`
- `tests/test_tune_settings.py`
