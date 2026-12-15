# Three review loops — implementation plan

[Functional specification](../aispecs/review-loops_spec_functional.md) · [Technical specification](../aispecs/review-loops_spec_technical.md)

1. In `kankan/agentcmds.py`, compare the incremented `review_cycle` against one limit and pass that limit to the comment template in `kankan/messages.py`. Use `review_seq` for attachment names as before. Update the command docstring.
2. Rename and extend the fake-board test in `tests/test_agentcmds.py` for the fourth-report boundary. Cover a clean review after three reports, a reset cycle whose first attachment number is greater than one, and retry after a crash during the fourth-report transition. Update the three references to the renamed test in `tests/test_acceptance_index.py`.
3. Update the outcome guidance in `kankan/skills/kankan-implementation/SKILL.md` and describe the three returns and fourth-report routing in `docs/user-manual.md`. Mark the feature specifications implemented and increment `kankan/VERSION` in the implementation commit.
4. Check types with `.venv/bin/mypy`. Follow the card's test policy. For focused verification, run the changed review tests, the acceptance index, the blocked-card convergence and third integration test-failure cases, and the skill tests.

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
