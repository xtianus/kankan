# Implementation plan: partner session continuation (`kankan partner continue`)

**Specifications:**
- Functional: [`aispecs/partner-continue_spec_functional.md`](../aispecs/partner-continue_spec_functional.md)
- Technical: [`aispecs/partner-continue_spec_technical.md`](../aispecs/partner-continue_spec_technical.md)

## Integration branch check

Checked against `kankan-agents` at `bbe0aaf`. The intervening adapter-models display change leaves the partner runtime and adapter templates untouched. Add the user manual changes to the partner section and keep the integration branch's model catalog guidance when integrating. Use 0.2.81 as the version baseline, and check the integration branch again before choosing the implementation version.

## Steps

### 1. Adapters and JSONL diagnostic detection
- Add `partner_continue: List[str]` to `Adapter` in `kankan/adapters.py`, wire it through loading/overrides/copying (clearing inherited `partner_continue`/`partner_fork` when an override sets `partner: []`), and update `_check_partner` to validate `{partner_session}`/`{export}` and `partner_continue` with contiguous `full_access` argument matching.
- Update `kankan/adapters_default.json` with the verified `partner`, `partner_fork` and `partner_continue` templates for `claude`, `codex` and `devin` (including `--export {export}` on Devin's `partner` and `partner_continue`).
- **Files:** `kankan/adapters.py`, `kankan/adapters_default.json`, `tests/test_adapters_v2.py`.
- **Tests:** `.venv/bin/python -m pytest tests/test_adapters_v2.py`.

### 2. Core continuation logic, crash-safe session recording and runner (`kankan/partners.py`)
- Add messages in `kankan/messages.py` for `partner continue` CLI help, `PARTNER_CONTINUE_PREAMBLE` (preserving no-commit/no-branch-change/no-stash/no-reset/no-kankan rules), continuation started output, and refusal/continuability messages.
- Update `kankan/partners.py`:
  - Introduce `_new_record(...)` shared by `start` and `continue_attempt`, adding `continues`, `partner_session`, `session_store`, `abandoned_sessions` and `session_deleted`.
  - Implement lineage-based `continuability(...)` (grouping by `continues` parent links, verifying model/effort match and `partner_continue` executable on `PATH`, checking `active`/`lost`/`resume_refused`/`type unavailable`/`session not kept`/`superseded`) and extend `summary(...)`, `list_attempts`, `wait`, `stop` and `availability` to compute continuability from one settled snapshot of the task.
  - Implement `continue_prompt_text` and `continue_attempt(ctx, parent_id, brief_path)` with live card/`HOLD`/delegation checks, brief validation, task-scoped `usage_error` lookup, and `partner_lock`-serialized teardown-fence (`.ended`), chain-eligibility (checked before `partner_max_parallel`), parallel-limit and launch checks.
  - Update `_run_partner` for crash-safe session recording: pre-spawn UUID persistence + `abandoned_sessions` on fork fallback (Claude), prompt `thread.started` polling + `!= lead_session` guard (Codex), and `--export` JSON `"session_id"` extraction on both `partner` and `partner_continue` (Devin).
  - Add `_diagnostic_text(output)` (scanning plain stderr lines + recognized Codex `error`/`turn.failed` JSONL events while ignoring `agent_message` prose) and update `mode == "continue"` failure classification (`usage_limit`/`logged_out` first, then startup `resume_refused` when no `turn.started` occurred, then `exit`; never falling back to brief mode; readable fallback report when Codex omits `{report}`).
- Add `partner continue --id <n> --brief <file>` and human-readable continuability output for `list`/`wait` in `kankan/cli.py`.
- **Files:** `kankan/partners.py`, `kankan/cli.py`, `kankan/messages.py`.
- **Tests:** unit tests in step 5.

### 3. Session cleanup, teardown fencing and immediate-stop inventory
- Implement `delete_session(...)` in `kankan/partners.py` with strict session-id validation, `partner_session != lead_session` guard, persisted `session_store` resolution, path-containment checks, exact Codex `rollout-YYYY-MM-DDTHH-MM-SS-<id>.jsonl` filename matching, Devin no-op, and retry-safe `session_deleted` marking (`_mark_session_deleted` only when all deletions succeed and no process in `members(record)` survives).
- Implement `delete_task_sessions(...)` (including Codex `output.log` recovery extraction when `partner_session` is `None`), teardown `.ended` fence, and `instances_with_sessions(paths)`.
- Wire `delete_sessions: bool = False` into `end_attempts` (passing `delete_sessions=True` from `stopall.py`, `instances.py` and `launcher.py` shutdown/login-restart/dead-agent paths, keeping `False` for `partner stop`), update `remove_task`, `end_other_tasks` and `remove_orphans`, and include `instances_with_sessions` in `stopall.py`'s inventory so immediate `kankan stop` cleans up final-only kept sessions.
- Preserve the existing task-state invalidation before normal launcher task cleanup. Include Codex recovery from `output.log` in the final-only inventory case.
- **Files:** `kankan/partners.py`, `kankan/launcher.py`, `kankan/stopall.py`, `kankan/instances.py`, `kankan/destroy.py`.
- **Tests:** `tests/test_partner_ending.py` in step 5 (also exercising `diag.reconcile --fix`, `destroy.destroy` and `limit_reassign.retire` via shared helpers).

### 4. Skill, documentation and version
- Update `kankan/skills/kankan-partners/SKILL.md` with session-continuation guidance (continue on wrong/inaccurate/incomplete results with a focused brief noting discarded/edited changes; start fresh only when refused or subtask differs; `resume_refused` does not consume the one-retry budget; wrong/incomplete results and `resume_refused` count in `<f> failed`, and every continuation counts in `Partner outcome:`).
- Update `docs/adapter-notes.md` (2026-12-18 observations for Claude Code 2.1.352, Codex 0.179.0 and Devin 3000.17.20), `docs/developer-manual.md` and `docs/user-manual.md`.
- Drop `(not implemented)` from `aispecs/partner-continue_spec_functional.md` and `aispecs/partner-continue_spec_technical.md`.
- Increment `kankan/VERSION`.
- **Files:** `kankan/skills/kankan-partners/SKILL.md`, `docs/adapter-notes.md`, `docs/developer-manual.md`, `docs/user-manual.md`, `aispecs/partner-continue_spec_functional.md`, `aispecs/partner-continue_spec_technical.md`, `kankan/VERSION`.

### 5. Fake-harness, E2E and acceptance-index tests, type-check and full verification
- Ensure the worktree's own `.venv` exists per developer manual §1 before running mypy or pytest.
- Extend `tests/fakes/fake_partner.py` and `tests/partner_helpers.py` for `partner_continue`, `--session-id`, `--export`, `--json` (`thread.started`/`turn.started`), simulated Claude/Codex session files under isolated `CLAUDE_CONFIG_DIR`/`CODEX_HOME`, and `refuse-resume`/`json-limit`/`json-logout`/`turn-then-exit` actions.
- Add tests to `tests/test_partners.py`, `tests/test_partner_runner.py`, `tests/test_partner_ending.py`, `tests/test_partners_e2e.py`, `tests/test_skill_texts.py` and `tests/test_acceptance_index.py` covering every acceptance test in `aispecs/partner-continue_spec_functional.md` §7.
- Run `.venv/bin/mypy`. After committing, refresh `kankan task --json` and apply its test policy. For `full`, run `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal`. For `focused`, run the affected tests.

## Affected files
- `aiknowledge/architecture.md`
- `aiplans/partner-continue_plan.md`
- `kankan/adapters.py`
- `kankan/adapters_default.json`
- `kankan/partners.py`
- `kankan/cli.py`
- `kankan/messages.py`
- `kankan/launcher.py`
- `kankan/stopall.py`
- `kankan/instances.py`
- `kankan/destroy.py`
- `kankan/skills/kankan-partners/SKILL.md`
- `kankan/VERSION`
- `aispecs/partner-continue_spec_functional.md`
- `aispecs/partner-continue_spec_technical.md`
- `docs/adapter-notes.md`
- `docs/developer-manual.md`
- `docs/user-manual.md`
- `tests/fakes/fake_partner.py`
- `tests/partner_helpers.py`
- `tests/test_adapters_v2.py`
- `tests/test_partners.py`
- `tests/test_partner_runner.py`
- `tests/test_partner_ending.py`
- `tests/test_partners_e2e.py`
- `tests/test_skill_texts.py`
- `tests/test_acceptance_index.py`
