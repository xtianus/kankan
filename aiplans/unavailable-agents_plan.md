# Error on unavailable agents — implementation plan

Implements the [functional specification](../aispecs/unavailable-agents_spec_functional.md) and the [technical specification](../aispecs/unavailable-agents_spec_technical.md). Checked against `kankan-agents` at `1b17828`; `kankan/VERSION` is `0.2.158`. The phase labels added there do not change rule 1: only `impl: <type>` (or a bare type) restricts a card.

The dispatcher already has the pattern to follow: `_branch_reports` in `kankan/dispatcher.py` (Error with a recorded cause, one comment, automatic removal). The two differences are the test, which is rule 1 of the type choice and not the waiting reason, and the episode in the comment's op-id.

Each step starts with its tests, which must fail first for the expected reason.

1. **The decision** (T§1). Create `kankan/agentreports.py` with `Stuck`, `UNKNOWN` and `stuck(card, phase, ctx)`, reusing `dispatcher._allowed`, `dispatcher.static_types`, `dispatcher.label_types` and `workflow.only_use` without changing them. Create `tests/test_agent_reports.py` with the unit tests of T§6: the five cases and their precedence, every temporary unavailability giving `None`, an unserved phase, question cards, an unresolved type (also when no type of the phase resolves), and the key.
2. **The texts** (T§4). Add the messages next to the other dispatcher reports in `kankan/messages.py` and the function that builds the comment in `kankan/agentreports.py`. Test the full text of each case against F§3, singular and plural.
3. **The recorded reports** (T§3). Add `agents_reported` to `DispatcherState` and to the module docstring of `kankan/dispatcherstate.py`. Test that a state file without it loads.
4. **The step** (T§2). Implement the step's work in `kankan/agentreports.py`, add the thin `_agent_reports` to `kankan/dispatcher.py` and insert `("agent_reports", _agent_reports)` in `STEPS`, in the order `settings`, `implementer_labels`, `agent_reports`, `inspector`. Update the expected order in `tests/test_dispatcher_cycle.py`. Test full cycles for F§5 tests 1 to 12, then the failure cases of T§6 (failed comment, crash before `posted`, one failing card, card corrected before the live read). Include a cycle without restricted cards, one of them with a `review: <type>` label, that builds no extra context.
5. **Acceptance index.** Add `unavailable-agents` to `ACCEPTANCE` and `SECTIONS` in `tests/test_acceptance_index.py`, with a test for each number of F§5.
6. **Documentation.**
   - `docs/user-manual.md`: in §5.1, after the sentence on the `only use` items, say what happens when no configured agent matches and how to fix it; in §7, next to the waiting reasons, that such a card has `Error`. No links to specifications.
   - `aispecs/unavailable-agents_spec_functional.md` and `aispecs/unavailable-agents_spec_technical.md`: drop "(not implemented)" from the titles.
   - `aispecs/workflow_spec_functional.md` §4.2, §4.3 and §14.2, `aispecs/workflowagents_spec_functional.md` §6, `aispecs/workflowagents_spec_technical.md` §6.2 and §6.3: one sentence each linking to this pair, without consolidating it.
   - `aiknowledge/workflow.md`: the `agent_reports` step, and that `workflow agent unavailable` alone does not tell a stuck card from a waiting one.
7. **Version and checks.** Raise `kankan/VERSION` to the next patch version above the integration branch, in the same commit as the code. Run the focused tests (`tests/test_agent_reports.py`, `tests/test_dispatcher_cycle.py`, `tests/test_choose_type.py`, `tests/test_acceptance_index.py`, `tests/test_inspector.py`), `.venv/bin/mypy`, then the full suite as in the [developer manual §1](../docs/developer-manual.md#1-setup-and-tests), with the worktree's own `.venv`. Existing tests that leave a card with an item no configured agent matches may now see an `Error` and one more comment: check that each is a stuck card under F§2 before changing its expectation.

## Affected files

- `aiknowledge/workflow.md`
- `aispecs/unavailable-agents_spec_functional.md`
- `aispecs/unavailable-agents_spec_technical.md`
- `aispecs/workflow_spec_functional.md`
- `aispecs/workflowagents_spec_functional.md`
- `aispecs/workflowagents_spec_technical.md`
- `docs/user-manual.md`
- `kankan/VERSION`
- `kankan/agentreports.py`
- `kankan/dispatcher.py`
- `kankan/dispatcherstate.py`
- `kankan/messages.py`
- `tests/test_acceptance_index.py`
- `tests/test_agent_reports.py`
- `tests/test_dispatcher_cycle.py`
