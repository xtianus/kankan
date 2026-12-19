# Dependency waits — implementation plan

Card RwtGfCdv follows [dependency-waits F§1–§4](../aispecs/dependency-waits_spec_functional.md) and [dependency-waits T§1–§5](../aispecs/dependency-waits_spec_technical.md).

Checked against integration commit `493da86` on `kankan-agents`. Its partner-continuation changes in `messages.py` and the user manual are outside the dependency sections. Use the existing dispatcher lease for the comment journal and coordinate the new wait reporting with the existing overlap reporter. The baseline runtime version is 0.2.83.

## 1. Evaluate attached cards and cycles

In `deps.py`, implement the typed target results and the same-board, configured-list rules. Build the per-pass graph view with the shared lookup and qualified edges. Route card reads through the existing board reader and expose structured non-success HTTP status from `trello.py` where dependency lookup needs it. Make the task-kind and qualifying attachment checks reusable in `workflow.py` so dispatcher, launcher and diagnostics agree.

Use `tests/test_deps.py` for direct states and graph cases from T§1. Cover repeated attachments, creator filters, self-links, terminal nodes, shared descendants, multiple direct links into a cycle, ordinary waits and target lookups that are inconclusive. Use `tests/test_trello.py` for structured HTTP status and existing short-link absence behavior.

## 2. Carry dependency results through routing and diagnostics

Update `workflow.py`, `dispatcher.py`, `activation.py`, `unheld.py`, `agentcmds.py` and `forward.py` to share evaluation inputs, preserve the pre-lock reads and compare the source gate before routing. Capture an evaluation for dependency-gate cards and persist the effective wait reasons and details together in `dispatcherstate.py`. In `diag.py` and `messages.py`, format the text/JSON wait and diagnostic rows while retaining the existing Done merge warning.

Extend `tests/test_eligibility.py`, `tests/test_agentcmds.py` and `tests/test_dispatcher_cycle.py` for managed-to-user-list moves, dependency gate timing and queued fixes. Use `tests/test_launcher_activation.py` to cover a dependency becoming blocked after assignment and `tests/test_dispatcher_crash.py` for lock boundaries and attachment races. Use `tests/test_status.py` plus `tests/test_reconcile.py` for the shared outcomes, phase and kind exclusions, and compatibility with saved status that pre-dates the change.

## 3. Publish and recover dependency comments

Implement the journal and post-dispatch step in `dispatcherstate.py` and `dispatcher.py`; keep text in `messages.py`. Use journaled operation markers, the existing comment write/lookup methods, and bounded parts when needed. Add named replay and wait-change checks to `tests/test_dispatcher_crash.py` and `tests/test_dispatcher_cycle.py`. Verify changes while `HOLD` masks a wait, a partial board read, a restart after a successful POST, overlapping snapshots during a move or attachment edit, repeated waits with identical blockers, and comments with enough attachments to span multiple parts.

## 4. Document and verify

- Mark both feature specs implemented after the runtime matches them. Update the dependency references in the user manual and record the evaluation/reporting division in the workflow knowledge base. Update C1/C2, M1/M2 and D1–D3 as applicable in `aispecs/kanban_requirements.md` in the same commit as the board behavior changes. Increment `kankan/VERSION` in each commit that changes the installed package.
- Set up this implementation worktree's own `.venv` as described in [developer manual §1](../docs/developer-manual.md#1-setup-and-tests). Run `.venv/bin/mypy` and the touched tests plus the adjacent dispatcher, activation, forwarding, board-reader and Trello suites identified by the final diff. Refresh `kankan task` after committing and follow its test policy. If it calls for a full run, use `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal`.

## Affected files

- aispecs/dependency-waits_spec_functional.md
- aispecs/dependency-waits_spec_technical.md
- aispecs/kanban_requirements.md
- aiknowledge/workflow.md
- docs/user-manual.md
- kankan/VERSION
- kankan/activation.py
- kankan/agentcmds.py
- kankan/deps.py
- kankan/diag.py
- kankan/dispatcher.py
- kankan/dispatcherstate.py
- kankan/forward.py
- kankan/messages.py
- kankan/trello.py
- kankan/unheld.py
- kankan/workflow.py
- tests/test_agentcmds.py
- tests/test_deps.py
- tests/test_dispatcher_crash.py
- tests/test_dispatcher_cycle.py
- tests/test_eligibility.py
- tests/test_launcher_activation.py
- tests/test_reconcile.py
- tests/test_status.py
- tests/test_trello.py
