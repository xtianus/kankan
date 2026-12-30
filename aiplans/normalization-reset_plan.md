# Normalization resets card state — implementation plan

Implements the approved [functional specification](../aispecs/normalization-reset_spec_functional.md) and its [technical specification](../aispecs/normalization-reset_spec_technical.md). Work through the stages against the integration branch at implementation time.

## Integration recheck

Checked against `kankan-agents` at `e288d5e` (0.3.64). Use the current normalization builder for both the preserve setup and the destructive reset defaults, including exclusions offered for disabled harnesses. Reuse the current Inspector shutdown and process-identity checks when fencing the old agent. Keep usage telemetry independent of reset cleanup and retire only pending publications belonging to the old card run. Extend the current acceptance index in place.

## Steps

1. **Persist entry and started history.** Add `kankan/normalization_reset.py` and the lifecycle ref in `kankan/refstore.py`. Register cleanup in `kankan/destroy.py`. Mark committed activation and genuine automatic phase exits via `activation.py`, `cards.py` and dispatcher routing. Handle upgraded records, cold history and same-stay repair as specified in T§1. Cover activation versus unsent assignment, ordinary routing versus automatic phase exits, legacy Done, missing legacy evidence, copy isolation and crash recovery in `test_normalization_reset.py` and cover ref validation and teardown in `test_refstore.py` and `test_destroy_local.py`.
2. **Fence the old run and preserve unfinished work.** Run reset admission and recovery before generic convergence or takeover. Wire the dispatch, launcher, command, report and suite boundaries in T§2 and reuse the instance and process retirement helpers. Keep branch-target provenance available to the existing branch checks. In `test_normalization_reset.py`, `test_dispatcher_crash.py` and `test_worktrees.py`, exercise active, assigned, stopped and stale holders, same-card suite cancellation, a dirty task with an unchanged branch tip, a detached question, an unfinished merge and an integration that already advanced. Verify former agents cannot publish and a retired checkout cannot be reused early.
3. **Implement temporary command and preserve path.** In `normalize.py`, `checklists.py`, `labels.py`, `messages.py` and the controller, connect hold/setup, exact item-ID tracking, live check evidence, marker-backed notification and one-shot preserve/authorize transitions. Use `workflow.py`, `integrate.py` and activation to suppress resurrection of a superseded merge request. Add fake-board cases for timeouts, an early unhold, an early or late tick, interruption while clearing an early tick, ambiguity, manual move, retained ticks and preserved branch-target errors. Retest `test_normalize.py`, `test_question_cards.py`, `test_integration_branches.py` and `test_limit_reassign.py`.
4. **Implement authorized cleanup.** Use verified checkout removal, expected-tip local/remote deletion, fresh paginated comments, bot-owned attachments, cache invalidation, default restoration and finalization from T§4. Exercise cancellation of pending publishers before the final inventory. Extend the fake for deletion/permission behavior, use real temporary repositories and a bare remote, and add cases for changing tips, recorded remote-only copies, unverified legacy refs, uncertain deletion, foreign worktrees, author-assisted deletion, overwritten defaults versus retained ticks, retired output that races finalization, and interruption before the final fresh comment. Check bot-authored comment deletion on a disposable board and exercise cross-account refusals on the fake board as specified in T§5, then record the observed contract in `aispecs/kanban_requirements.md`.
5. **Finish and verify.** Register F§4 in `tests/test_acceptance_index.py`, update the user manual's Normalization section and durable workflow notes, remove the proposal marks once implemented, and increment `kankan/VERSION` for the installed changes. Use this worktree's own environment for mypy and tests as described in [developer manual §1](../docs/developer-manual.md#1-setup-and-tests). Run focused tests during each step. Run the full parallel suite for the finished implementation. Submit it through the suite warden when the task selects it.

## Affected files

- `aiknowledge/live-tests.md`
- `aiknowledge/testing.md`
- `aiknowledge/workflow.md`
- `aiplans/normalization-reset_plan.md`
- `aiplans/v1-board-tests_plan.md`
- `aispecs/doctor-version_spec_technical.md`
- `aispecs/kanban_requirements.md`
- `aispecs/normalization-reset_spec_functional.md`
- `aispecs/normalization-reset_spec_technical.md`
- `aispecs/status-settings_spec_functional.md`
- `aispecs/status-settings_spec_technical.md`
- `aispecs/too-many-lists_spec_functional.md`
- `aispecs/too-many-lists_spec_technical.md`
- `aispecs/up-short-syntax_spec_technical.md`
- `aispecs/v1-board-tests_spec_functional.md`
- `aispecs/v1-board-tests_spec_technical.md`
- `aispecs/version-bump_spec_functional.md`
- `aispecs/version-bump_spec_technical.md`
- `aispecs/workflowops_spec_functional.md`
- `aispecs/workflowops_spec_technical.md`
- `docs/developer-manual.md`
- `docs/user-manual.md`
- `kankan/VERSION`
- `kankan/activation.py`
- `kankan/agentcmds.py`
- `kankan/boardreader.py`
- `kankan/cards.py`
- `kankan/checklists.py`
- `kankan/costs.py`
- `kankan/destroy.py`
- `kankan/dispatcher.py`
- `kankan/forcestart.py`
- `kankan/forward.py`
- `kankan/instances.py`
- `kankan/integrate.py`
- `kankan/labels.py`
- `kankan/launcher.py`
- `kankan/messages.py`
- `kankan/normalization_cleanup.py`
- `kankan/normalization_controller.py`
- `kankan/normalization_git.py`
- `kankan/normalization_reset.py`
- `kankan/normalize.py`
- `kankan/refstore.py`
- `kankan/skills/kankan-implementation/SKILL.md`
- `kankan/suitewait.py`
- `kankan/trello.py`
- `kankan/unheld.py`
- `kankan/workflow.py`
- `kankan/worktrees.py`
- `tests/fixtures/v1_board.json`
- `tests/fixtures/v1_board.py`
- `tests/fixtures/v1_pre_push`
- `tests/test_acceptance_index.py`
- `tests/test_block_resolve.py`
- `tests/test_board_version.py`
- `tests/test_config.py`
- `tests/test_destroy.py`
- `tests/test_destroy_gate.py`
- `tests/test_destroy_local.py`
- `tests/test_dispatcher_crash.py`
- `tests/test_doctor.py`
- `tests/test_fixtures.py`
- `tests/test_init.py`
- `tests/test_migrate.py`
- `tests/test_normalization_cleanup.py`
- `tests/test_normalization_reset.py`
- `tests/test_refstore.py`
- `tests/test_status.py`
- `tests/test_stop_start.py`
- `tests/test_worktrees.py`
