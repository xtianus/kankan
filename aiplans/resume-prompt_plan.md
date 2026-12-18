# Implementation plan for resume prompts while waiting for the user

Implement [resume-prompt F§1–§6](../aispecs/resume-prompt_spec_functional.md) and [resume-prompt T§1–§7](../aispecs/resume-prompt_spec_technical.md). Checked against `kankan-agents` at 4782a7b (Codex model checks, reconcile fix): neither changes the modules, fixtures or skill sentences below. Each step keeps the suite green; run the focused tests of the step while working and the full suite at the end.

1. **Reading the submitted prompt.** Add `last_submitted_prompt` to [adapters.py](../kankan/adapters.py) (T§2) and the synthetic fixtures `working__claude_resume_while_waiting.txt` and `working__codex_resume_while_waiting.txt` under `tests/fixtures/screens/`. Cover it in [test_adapters_v2.py](../tests/test_adapters_v2.py) with the existing `working__*_limit_resumed_working.txt` fixtures, the new ones, a forwarded paste and a single prompt line; check that [test_fixtures.py](../tests/test_fixtures.py) classifies the new fixtures `working`. Record in [adapter notes](../docs/adapter-notes.md) that the new fixtures are synthetic.
2. **Client input since the wait.** Move `_client_input_since` from [approvalwait.py](../kankan/approvalwait.py) to `Launcher.client_input_since` in [launcher.py](../kankan/launcher.py) and use it from both; add `waiting_since_wall`, set by `set_state` when the state becomes `waiting_human` and by `approvalwait._recovered` (T§3). [test_approval_wait.py](../tests/test_approval_wait.py) keeps passing unchanged except its `terminal` case, which sets the fake client activity after the wait began.
3. **Not an answer.** Add `RESUME_PROMPT` and `resume_not_answer` to [forward.py](../kankan/forward.py) and call it in `step` (T§1, T§3): the `resume_prompt` check before `approvalwait.reverted` (dropping the recovery marker), the `no_client_input` check after it and before the terminal-answer branch; with a reason, log `resume_not_answer`, reset `waiting_saw_ready` and `ready_since`, and change nothing else. Write [test_resume_prompt.py](../tests/test_resume_prompt.py) with F§5 tests 1–9 as T§7 lists them, including the two usage-limit orderings of T§4 through `track_limit` and a resume after an approval-wait recovery. Trace F§5 in [test_acceptance_index.py](../tests/test_acceptance_index.py).
4. **Skills.** Add the resume-prompt bullet to [kankan-workflow](../kankan/skills/kankan-workflow/SKILL.md) and reword the "Resumed at an approval step" sentence of [kankan-analysis](../kankan/skills/kankan-analysis/SKILL.md) step 3 and the "Resumed at `approve_revised_plan`" sentence of [kankan-implementation](../kankan/skills/kankan-implementation/SKILL.md) step 1 as T§5 says, keeping each skill's step name. Update the approval-reply texts these tests pin in [test_skill_texts.py](../tests/test_skill_texts.py) and [test_skill_files.py](../tests/test_skill_files.py).
5. **Documentation and version.** Describe the behaviour in the [user manual](../docs/user-manual.md) next to the usage-limit paragraph and the answers typed in the terminal (F§4, without technical references), add the rule to [aiknowledge/workflow.md](../aiknowledge/workflow.md), remove "(not implemented)" from both resume-prompt specifications and increment [kankan/VERSION](../kankan/VERSION) (0.2.71 on `kankan-agents` when the plan was checked, so 0.2.72). The board use does not change, so [kanban requirements](../aispecs/kanban_requirements.md) stay as they are.
6. **Checks.** Run `.venv/bin/mypy` and `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal`. In the live release check, run F§5 test 1 for both harnesses with `tmux send-keys` and capture the screen once to confirm the prompt echo T§2 relies on; if a harness echoes differently, add its override and a real fixture.

## Affected files

- aiknowledge/workflow.md
- aiplans/resume-prompt_plan.md
- aispecs/resume-prompt_spec_functional.md
- aispecs/resume-prompt_spec_technical.md
- docs/adapter-notes.md
- docs/user-manual.md
- kankan/VERSION
- kankan/adapters.py
- kankan/approvalwait.py
- kankan/forward.py
- kankan/launcher.py
- kankan/skills/kankan-analysis/SKILL.md
- kankan/skills/kankan-implementation/SKILL.md
- kankan/skills/kankan-workflow/SKILL.md
- tests/fixtures/screens/working__claude_resume_while_waiting.txt
- tests/fixtures/screens/working__codex_resume_while_waiting.txt
- tests/test_acceptance_index.py
- tests/test_adapters_v2.py
- tests/test_approval_wait.py
- tests/test_fixtures.py
- tests/test_resume_prompt.py
- tests/test_skill_files.py
- tests/test_skill_texts.py
