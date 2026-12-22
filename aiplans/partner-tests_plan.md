# Judge test failures caused by load on evidence — implementation plan

**Specification:** [functional](../aispecs/partner-tests_spec_functional.md) and [technical](../aispecs/partner-tests_spec_technical.md). References `F§n` and `T§n` point to them. This plan covers only the amendment about failures that may come from load: F§4.2, F§6 examples 2 and 8, F§7 items 9, 14 and 15, F§8, and T§1, T§5–§8. The rest of the feature is implemented, and its plan is in Git history.

**Checked against `kankan-agents` 64e40a3**, version 0.2.141. The integration branch changed test-suite speed infrastructure and advanced `kankan/VERSION`; apart from that version line, it changed none of the files of this plan. The change is text that agents read, plus its tests: how kankan runs partners, the isolated rerun, the verdict and failed-attempt rules, the test-failure counter and the order of team review and tests stay as they are.

Keep the added text short, since every lead and partner reads it. Create the worktree's own `.venv` first ([developer manual §1](../docs/developer-manual.md#1-setup-and-tests)). Write the tests of each step before its text and see them fail.

## 1. The partner's rules (F§4.2, T§5)

`kankan/messages.py`, `PARTNER_RULES`: in the test-run paragraph, right after "each failing test with its error and likely cause", add one sentence asking, for each failing test, whether the error is about time (an expired wait or timeout, a passed deadline, an event that had not happened yet when the test checked) or about unexpected state (an extra or missing process, file, record or value that waiting would not change), or that the output does not tell, because it does not show whether waiting would have changed what the test found, and to quote the values that show it. Leave the isolated-rerun sentence as it is. Both preambles include `PARTNER_RULES`, so nothing else changes.

Tests: `tests/test_partners.py`, `test_the_prompts_hold_the_test_run_paragraph_and_the_lead_wording`: add phrases for the two kinds of error and for the quoted values to the tuple it checks in the fresh and the continued prompt.

## 2. The lead's skill (F§4.2, T§6)

`kankan/skills/kankan-partners/SKILL.md`, section "Test runs":
- First paragraph: the report the brief asks for gives each failing test with its error, its likely cause and whether the error is about time or about unexpected state, with the values that show it.
- Second paragraph: keep "A failing test whose isolated rerun passed still makes the run fail" and replace the sentence that starts "If you judge from the report that a failure comes from load" with the rules, in this order:
  1. that pass alone is not evidence of load, since a test that depends on what ran before it also passes alone;
  2. judge a failure caused by load only when its error is about time (same definition as step 1); when that holds for every failing test, you may give the same run, on the same state, to a partner once more as a new run, whose verdict replaces the older one (the section's existing rule, that you run the tests yourself when no type is available, covers a repeated run too);
  3. an error that shows unexpected state is not load: never repeat the run just to see whether it fails again;
  4. a test that fails in the same way in the repeated run is not load, whatever its error says;
  5. for a failure that is not load, or whose error does not tell: the implementer finds the cause before the next full run and, when the report is not enough, has a partner make a run that records what earlier tests leave behind (processes, files, environment), on the smallest group of tests that reproduces the failure, or on the full suite when no smaller group does; the reviewer or integrator reports the failure as usual with the evidence from the partner's report.

Keep each paragraph on one line. The front matter does not change, so `LOADER.md` does not either. The other skills need no change: the integration skill already builds its `tests-failed` summary from the partner's report, and the implementation skill already gives the runs that look for a cause to partners.

Tests: `tests/test_skill_texts.py`, a new `test_partner_skill_judges_load_on_evidence`, which reads only the "Test runs" section and checks each of the five rules and the kind of error in the brief. The card names `tests/test_skill_files.py`, but the checks of this section are in `tests/test_skill_texts.py` (`test_partner_test_runs_and_outcome_order`), so the new one goes beside them.

## 3. Acceptance index

`tests/test_acceptance_index.py`, `ACCEPTANCE["partner-tests"]`: add items 14 and 15, both pointing to `skill_texts:partner_skill_judges_load_on_evidence`. Item 9 keeps its target, which step 1 extends. Until this step, `test_acceptance_index_has_every_number` fails, because the specification already has the two items.

## 4. Manual and version (T§7)

- `docs/user-manual.md` §4.2, the paragraph that starts "Every test run of the implementation, review and integration phases": the report also says whether each error is about time or about unexpected state, and the agent has a failed run repeated because of load only once, and only when the errors are about time.
- `kankan/VERSION`: increment above the integration branch's 0.2.141, and again in each later commit that changes the installed program.

## 5. Checks

Run `.venv/bin/mypy` (exit 0) and the full suite: `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal`. When a partner runs it, prefix the command with `env -u KANKAN_PARTNER`. The card's acceptance points 1–3 are covered by step 2's test and point 4 by step 1's.

## Affected files

- `kankan/messages.py`
- `kankan/skills/kankan-partners/SKILL.md`
- `kankan/VERSION`
- `tests/test_partners.py`
- `tests/test_phase_settings.py`
- `tests/live/test_trello_live.py`
- `tests/test_skill_texts.py`
- `tests/test_acceptance_index.py`
- `docs/user-manual.md`
- `aispecs/partner-tests_spec_functional.md`
- `aispecs/partner-tests_spec_technical.md`
- `aiplans/partner-tests_plan.md`
