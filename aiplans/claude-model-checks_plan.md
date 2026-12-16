# Claude model checks — implementation plan

Implement the [functional specification](../aispecs/claude-model-checks_spec_functional.md) and [technical specification](../aispecs/claude-model-checks_spec_technical.md).

1. Implement probe classification in `modelcheck.py` and wire it into `boardsettings.py`. Reuse adapter signals and add one-shot diagnostic matching where needed in `adapters.py` and `adapters_default.json`. Build on `adapters.partner_failure`, which already strips one-shot error labels (`_ERROR_LABEL`) before the line-anchored limit match. It applies the raw `logged_out` patterns, which include `login expired` and `oauth token expired`. The probe therefore consults `login_expiring` and keeps a pattern match as only a candidate for the bounded authentication check. Partner failure classification keeps its current behaviour. Use a bounded check for explicit authentication diagnostics. The existing `login.Check` treats every completed nonzero exit as logged out, so verify a definitive signed-out response in the one-shot path. Add deterministic cases for conflicting reset lines, future expiry warnings (including a fixture where the advance-expiry text sits next to a `logged_out` pattern), confirmed logout, ambiguous failures and explicit model and effort rejections. Extend the existing redaction regression with a recognized rejection containing a credential echo.
2. Update the cache reader and scheduler in `boardsettings.py` and its result types. Keep old successes usable, re-probe legacy Claude rejections, and distinguish retries due on the same CLI version from checks due after a version change. Recheck eligibility inside the per-key lock and prevent old in-flight writes from supplying current evidence. Test with the fake CLI and a controlled clock, including duplicate combinations, multiple distinct model and effort values, a combination selected only on `Partner Agents` (part of `effective_types`), and an eligible Codex type. Cover period-based retry and a reliable reset.
3. Reconcile project-level limit episodes, login transitions and setting feedback through `boardsettings.py`, its settings state in `boardconfig.py`, and the existing login and Alerts mechanisms. Use `messages.py` for descriptions and actionable text, including separate rejection guidance for Team Review and Partner Agents. Every function that special-cases `TEAMREVIEW` must also handle `PARTNERS` or `OPTIONAL_KEYS`, as the AST test in `tests/test_phase_settings.py` enforces. Test five cards sharing the incident's selection, stale pending comments and owned Error labels, preservation of independent errors and unrelated labels, one alert across repeated checks and worker restarts, and a distinct alert on recurrence after recovery.
4. Thread the read-side result into `dispatcher.py`, `teamreview.py`, `partners.py` (`availability`, which maps `check_status` to `model rejected` / `model not verified` and should report the usage limit and a confirmed logout), `diag.py` and `doctor.py`. In the dispatcher, apply the project block and the reason selection in `choose_type`'s rule-2 loop, where `ctx.check` and `ctx.logged_out` are read today. Leave `_allowed` and `static_types` unchanged, because limit reassignment (`limit_reassign.py`) uses it to count permitted types whatever their check state. Exercise waiting-card reasons, the project reason with an empty queue, Codex fallback, teammate skips, the partner list reason and doctor convergence on the same fake scenario. Check that a limit reassignment still counts a blocked Claude type as permitted. Verify successful retry on 2.1.348 with the original ticks and a real explicit rejection from the fake command after the next version change. Preserve normal dispatch rules, the existing interactive limit recovery path and limit reassignment.
5. Update the amendment titles and canonical specification links when the change ships. Rename the functional specification's `## 3. Acceptance` to `## 3. Acceptance tests` and register its scenarios in `tests/test_acceptance_index.py` (`ACCEPTANCE` and `SECTIONS`), as strong-weak and approval-wait are. Update `aiknowledge/boardsettings.md` and `aiknowledge/alerts.md` for the new statuses, the episode state and the alert kind. Update the [Kanban requirements](../aispecs/kanban_requirements.md) in the same commit if the implementation changes a board dependency. Increment `kankan/VERSION` from the merged 0.2.62. Run the focused fake-harness regressions, then `.venv/bin/mypy` and `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal`.

## Affected files

- aispecs/claude-model-checks_spec_functional.md
- aispecs/claude-model-checks_spec_technical.md
- aispecs/workflowagents_spec_functional.md
- aispecs/workflowagents_spec_technical.md
- aispecs/workflowops_spec_functional.md
- aispecs/workflowops_spec_technical.md
- kankan/VERSION
- kankan/adapters.py
- kankan/adapters_default.json
- kankan/alerts.py
- kankan/boardconfig.py
- kankan/boardsettings.py
- kankan/diag.py
- kankan/dispatcher.py
- kankan/doctor.py
- kankan/messages.py
- kankan/modelcheck.py
- kankan/teamreview.py
- kankan/workflow.py
- kankan/partners.py
- tests/fakes/fake_agent.py
- tests/test_phase_settings.py
- tests/test_partners.py
- tests/test_acceptance_index.py
- tests/test_model_check_limits.py
- tests/test_choose_type.py
- tests/test_teamreview.py
- docs/user-manual.md
- docs/adapter-notes.md
- aiknowledge/boardsettings.md
- aiknowledge/alerts.md
