# Claude model checks — implementation plan

Implement the [functional specification](../aispecs/claude-model-checks_spec_functional.md) and [technical specification](../aispecs/claude-model-checks_spec_technical.md).

1. Implement probe classification in `modelcheck.py` and wire it into `boardsettings.py`. Reuse adapter signals and add one-shot diagnostic matching where needed in `adapters.py` and `adapters_default.json`. Use a bounded check for explicit authentication diagnostics. The existing `login.Check` treats every completed nonzero exit as logged out, so verify a definitive signed-out response in the one-shot path. Add deterministic cases for conflicting reset lines, future expiry warnings, confirmed logout, ambiguous failures and explicit model and effort rejections. Extend the existing redaction regression with a recognized rejection containing a credential echo.
2. Update the cache reader and scheduler in `boardsettings.py` and its result types. Keep old successes usable, re-probe legacy Claude rejections, and distinguish retries due on the same CLI version from checks due after a version change. Recheck eligibility inside the per-key lock and prevent old in-flight writes from supplying current evidence. Test with the fake CLI and a controlled clock, including duplicate combinations, multiple distinct model and effort values, and an eligible Codex type. Cover period-based retry and a reliable reset.
3. Reconcile project-level limit episodes, login transitions and setting feedback through `boardsettings.py`, its settings state in `boardconfig.py`, and the existing login and Alerts mechanisms. Use `messages.py` for descriptions and actionable text, including separate Team Review rejection guidance. Test five cards sharing the incident's selection, stale pending comments and owned Error labels, preservation of independent errors and unrelated labels, one alert across repeated checks and worker restarts, and a distinct alert on recurrence after recovery.
4. Thread the read-side result into `dispatcher.py`, `teamreview.py`, `diag.py` and `doctor.py`. Exercise waiting-card reasons, the project reason with an empty queue, Codex fallback, teammate skips and doctor convergence on the same fake scenario. Verify successful retry on 2.1.348 with the original ticks and a real explicit rejection from the fake command after the next version change. Preserve normal dispatch rules and the existing interactive limit recovery path.
5. Update the amendment titles and canonical specification links when the change ships. Update the [Kanban requirements](../aispecs/kanban_requirements.md) in the same commit if the implementation changes a board dependency. Increment `kankan/VERSION`. Run the focused fake-harness regressions, then `.venv/bin/mypy` and `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal`.

## Affected files

- aispecs/claude-model-checks_spec_functional.md
- aispecs/claude-model-checks_spec_technical.md
- aispecs/workflowagents_spec_functional.md
- aispecs/workflowagents_spec_technical.md
- aispecs/workflowops_spec_functional.md
- aispecs/workflowops_spec_technical.md
- aispecs/kanban_requirements.md
- kankan/VERSION
- kankan/adapters.py
- kankan/adapters_default.json
- kankan/alerts.py
- kankan/boardconfig.py
- kankan/boardsettings.py
- kankan/diag.py
- kankan/dispatcher.py
- kankan/doctor.py
- kankan/login.py
- kankan/messages.py
- kankan/modelcheck.py
- kankan/teamreview.py
- tests/fakes/fake_agent.py
- tests/test_phase_settings.py
