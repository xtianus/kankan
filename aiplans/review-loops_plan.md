# Three review loops — implementation plan

[Functional specification](../aispecs/review-loops_spec_functional.md) · [Technical specification](../aispecs/review-loops_spec_technical.md)

1. In `kankan/agentcmds.py`, use one review limit for routing and for the comment template in `kankan/messages.py`. Update the command docstring. Rename and extend the fake-board test in `tests/test_agentcmds.py` for the fourth-report boundary, and cover a clean review after three reports and a reset cycle whose first attachment number is greater than one. Update the three references to the renamed test in `tests/test_acceptance_index.py`. Run these cases along with the blocked-card convergence test and the third integration test-failure test.
2. Update the outcome guidance in `kankan/skills/kankan-implementation/SKILL.md` and describe the three returns and fourth-report routing in `docs/user-manual.md`. Run the skill tests. Mark the feature specifications implemented and increment `kankan/VERSION` in the implementation commit.
3. Check types with `.venv/bin/mypy` and run the project's parallel suite with `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal`. In particular, verify that the acceptance index resolves its test references.

## Affected files

- aispecs/review-loops_spec_functional.md
- aispecs/review-loops_spec_technical.md
- docs/user-manual.md
- kankan/VERSION
- kankan/agentcmds.py
- kankan/messages.py
- kankan/skills/kankan-implementation/SKILL.md
- tests/test_acceptance_index.py
- tests/test_agentcmds.py
