# kankan partner session continuation — technical specification

**Date:** 2026-12-18
**Companion:** [`partner-continue_spec_functional.md`](partner-continue_spec_functional.md) — what users observe.
**Base:** [strong-weak T§5](strong-weak_spec_technical.md#5-the-kankan-partner-command), [T§6.1–§6.4](strong-weak_spec_technical.md#6-attempts), [T§8](strong-weak_spec_technical.md#8-records-and-audit), [T§10](strong-weak_spec_technical.md#10-adapters) and [T§12](strong-weak_spec_technical.md#12-skills), and [devin-harness T§2](devin-harness_spec_technical.md#2-adapter).

## 1. Overview and observed CLI evidence

Verified on 2026-12-18 against the installed harnesses (to be recorded in [`docs/adapter-notes.md`](../docs/adapter-notes.md)):

- **Claude Code 2.1.352:**
  - Dropping `--no-session-persistence` and passing `--session-id <uuid>` to `claude -p` persists the session to `$CLAUDE_CONFIG_DIR/projects/<encoded-worktree>/<uuid>.jsonl` (default `~/.claude/projects/...`), where `<encoded-worktree>` replaces every character outside `[A-Za-z0-9-]` with `-` (observed: `/tmp/claude-probe.dir_1-6XGMYK` → `-tmp-claude-probe-dir-1-6XGMYK`). Subagent transcripts, if any, live in sibling directory `<uuid>/`.
  - Fork mode accepts `--resume <lead-uuid> --fork-session --session-id <partner-uuid>` together: it copies the lead's conversation into a new session under `<partner-uuid>.jsonl` without modifying `<lead-uuid>.jsonl`.
  - `claude -p --resume <partner-uuid>` (without `--fork-session` or `--session-id`) resumes `<partner-uuid>` in place. An unknown id exits 1 quickly printing `No conversation found with session ID: <uuid>`.
- **Codex 0.179.0:**
  - Dropping `--ephemeral` and adding `--json` to `codex exec` and `codex exec fork <lead-id>` keeps `--output-last-message <report>` writing the clean final answer to `<report>`, while stdout emits JSONL whose first line at startup is `{"type":"thread.started","thread_id":"<uuid>"}` (for `fork`, a new UUID distinct from `<lead-id>`). The rollout file is written under `$CODEX_HOME/sessions/YYYY/MM/DD/rollout-YYYY-MM-DDTHH-MM-SS-<thread_id>.jsonl` (default `~/.codex/sessions/`).
  - `codex exec resume <partner-id>` with the same flags (`--dangerously-bypass-approvals-and-sandbox --skip-git-repo-check --model <model> -c model_reasoning_effort="<effort>" --json --output-last-message <report> -`) resumes in place. An unknown id exits 1 quickly printing `Error: thread/resume: thread/resume failed: no rollout found for thread id <id> (code -32600)`.
- **Devin 3000.17.20:**
  - `devin --process-model in-process --respect-workspace-trust false --permission-mode dangerous --model <model> --export <file> -p` persists the session in `~/.local/share/devin/cli/sessions.db` with `hidden = 1` and, on normal exit, writes ATIF JSON to `<file>` with top-level `"session_id": "<slug>"`.
  - `devin --process-model in-process --respect-workspace-trust false --permission-mode dangerous --model <model> -r <slug> --export <file> -p` resumes that exact session and exports the session id again on normal exit. An unknown id exits 1 quickly printing `Error: No session found matching '<id>'`.
  - `--continue` (`-c`) is not used because it resumes the most recent conversation in the worktree (unsafe with parallel partners or a Devin lead).
  - Because `devin -p` marks sessions `hidden = 1`, `devin list` omits them and `devin rm --force <slug>` exits 1 (`Error: no session found matching '<slug>'`). kankan does not edit `sessions.db` directly, so Devin partner sessions are not deleted on cleanup (F§5).

## 2. Adapters

**Amends [strong-weak T§10](strong-weak_spec_technical.md#10-adapters) and [devin-harness T§2](devin-harness_spec_technical.md#2-adapter).**

`Adapter` in `kankan/adapters.py` gains `partner_continue: List[str] = field(default_factory=list)`, loaded, overridden and copied alongside `partner` and `partner_fork`.

**Override merge compatibility.** When a user or test override explicitly sets `"partner": []` without specifying `"partner_continue"` (or `"partner_fork"`), `_merged` clears the inherited `partner_continue` (and `partner_fork`) to `[]` so legacy `"partner": []` overrides remain valid.

Validation in `adapters._check_partner`:
- `partner`: allowed `{model, effort, report, partner_session, export}`; required `_required(adapter, "model", "effort")`; each of `{report}`, `{partner_session}`, `{export}` at most once; must include `adapter.full_access` as an ordered contiguous subsequence (so multi-token full-access flags like Devin's `--permission-mode dangerous` stay adjacent).
- `partner_fork`: allowed `{model, effort, session, report, partner_session, export}`; required `_required(adapter, "model", "effort", "session")`; each optional placeholder at most once; must include `adapter.full_access` as a contiguous subsequence; requires non-empty `partner`.
- `partner_continue`: allowed `{model, effort, session, report, export}`; required `_required(adapter, "model", "effort", "session")` when non-empty; each optional placeholder at most once; must include `adapter.full_access` as a contiguous subsequence; requires non-empty `partner`. An empty list means the harness does not support continuing partner sessions.

Shipped defaults in `kankan/adapters_default.json`:
- **Claude Code:**
  - `partner`: `claude -p --dangerously-skip-permissions --model {model} --effort {effort} --session-id {partner_session}`
  - `partner_fork`: `claude -p --dangerously-skip-permissions --model {model} --effort {effort} --resume {session} --fork-session --session-id {partner_session}`
  - `partner_continue`: `claude -p --dangerously-skip-permissions --model {model} --effort {effort} --resume {session}`
- **Codex:**
  - `partner`: `codex exec --dangerously-bypass-approvals-and-sandbox --skip-git-repo-check --color never --model {model} -c model_reasoning_effort="{effort}" --json --output-last-message {report} -`
  - `partner_fork`: `codex exec fork {session} --dangerously-bypass-approvals-and-sandbox --skip-git-repo-check --model {model} -c model_reasoning_effort="{effort}" --json --output-last-message {report} -`
  - `partner_continue`: `codex exec resume {session} --dangerously-bypass-approvals-and-sandbox --skip-git-repo-check --model {model} -c model_reasoning_effort="{effort}" --json --output-last-message {report} -`
- **Devin:**
  - `partner`: `devin --process-model in-process --respect-workspace-trust false --permission-mode dangerous --model {model} --export {export} -p`
  - `partner_fork`: `[]`
  - `partner_continue`: `devin --process-model in-process --respect-workspace-trust false --permission-mode dangerous --model {model} -r {session} --export {export} -p`

**JSONL error detection (`adapters.partner_failure`).** When a partner runs with `--json` (Codex), usage-limit or logout errors may appear either on plain stderr lines or inside recognized JSONL diagnostic events (`type in ("error", "turn.failed")`, reading string `"message"` or nested `"error"."message"`). `partners._diagnostic_text(output_path)` scans the full `output.log` (not just the byte tail) for plain non-JSON lines and recognized error-event messages — ignoring `agent_message` prose so quoted limit text is not misclassified — and passes that combined text to `adapters.partner_failure`.

## 3. The `kankan partner continue` subcommand

**Amends [strong-weak T§5](strong-weak_spec_technical.md#5-the-kankan-partner-command).**

`cli.py` adds `partner continue --id <n> --brief <file>` (`--id` as `int`, required; `--brief` as `str`, required) and dispatches it to `partners.continue_attempt(ctx, args.id, args.brief)`.

Attempt ids are integer-numbered per task under `<gcd>/kankan/partners/<instance>/<task_id>/<n>/` (matching `partner wait --id` and `partner stop --id`). Each task sees only its own attempt directory: an id from another task that does not exist in the current task (or an id from before a restart whose task directory was removed) is absent and refused with `usage_error`.

`continue_attempt` runs the following checks in order (and touches `partner_command_at` in `finally`):
1. Common agent identification and task checks via `_agent("partner", args)`.
2. Live card read under `project_lock`: card in its list (`ineligible`), no `HOLD` (`on_hold`), `_enabled(ctx, card)` (`needs_action` with `messages.PARTNER_SKIPPED`).
3. Brief validation via `_brief(brief_path)` (`usage_error`).
4. Look up `parent_id` in `attempts(paths, ctx.instance, task_id)`: if absent, raise `KankanError(Status.USAGE_ERROR, messages.PARTNER_NO_SUCH.format(ids=str(parent_id)))`.
5. Load `availability(project, ctx.instance, task_id, ctx.lease.harness)` and `adapter = load_adapter(project.main_checkout, str(parent["harness"]))`.
6. Under `partner_lock(paths, ctx.instance)`:
   - Re-verify `instances.verify_owner(project, ctx.instance, ctx.session)`, `(ctx.state().task or {}).get("id") == task_id`, and that no teardown fence (`task_dir / ".ended"`) exists (`not_owner`).
   - Re-read `current = [(d, _settled(d, r)) for d, r in attempts(paths, ctx.instance, task_id)]`.
   - Re-look up `parent` in `current` (`usage_error` if gone).
   - Compute `continuability` for `current` (filtering `found.types` against any `FAILURES_EXCLUDING` recorded in `current` under the lock, and verifying that the available `AgentType` still matches `parent`'s `harness`, `model` and `effort`, and that `adapter.partner_continue` is non-empty with its executable on `PATH`).
   - Check chain/attempt eligibility **before** `partner_max_parallel` so a competing continuation in a 1-slot task receives the active-chain refusal rather than the parallel-limit error: if `not can_continue`, raise `KankanError(Status.NEEDS_ACTION, ...)` with a message naming the specific reason (active chain, superseded by attempt `<latest>`, lost, resume refused, session not kept, or partner type `<type>` unavailable).
   - Check `len(running) < partner_max_parallel` (`needs_action`, `messages.PARTNER_LIMIT`).
   - Allocate `n = next_id(...)`, create `<task_dir>/<n>/`, write `brief.md` and `prompt.md` (`continue_prompt_text(brief)` — no `context.md`), and build `attempt.json` via a shared `_new_record(...)` constructor (populated with `id`, `task_id`, `instance`, `card`, `type`, `harness`, `model`, `effort`, `worktree`, `directory`, `brief_sha256`, `started_at`, `deadline`, `runner=None`, `status="starting"`, `failure=None`, `exit_code=None`, `ended_at=None`, `report`, `continues=parent_id`, `mode="continue"`, `mode_reason=None`, `session=parent["partner_session"]`, `partner_session=None if "{export}" in " ".join(adapter.partner_continue) else parent["partner_session"]`, `session_store=parent.get("session_store")`, `abandoned_sessions=[]`, `session_deleted=False`).
   - Call `_launch(directory, record, partner_env(...), ctx.worktree)` under `partner_lock`.
7. Log `partner_started` (adding `continues=parent_id`).
8. If `record.get("status") == "failed"`, raise `KankanError(Status.NEEDS_ACTION, messages.PARTNER_LAUNCH_FAILED...)`.
9. Return `{"id": n, "continues": parent_id, "mode": "continue", "report": record["report"], "deadline": record["deadline"]}`.

Serializing step 6 under `partner_lock` ensures two concurrent continuations for the same parent produce at most one child; if the first child is still running, the second is refused as active, and if the first child already finished, the second is refused as superseded by that child.

## 4. Continuability and `partner list` / `wait` / `stop`

**Amends [strong-weak T§5](strong-weak_spec_technical.md#5-the-kankan-partner-command) and [T§8](strong-weak_spec_technical.md#8-records-and-audit).**

`partners.continuability(records, available_types_map, adapters)` computes `(can_continue: bool, reason: Optional[str])` for every attempt in a task from one settled snapshot of all attempts of the task (no live harness probe, ignoring `HOLD` and `partner_max_parallel`, F§3):

- **Chain lineage:** chains are grouped by following `continues` parent links back to their root `start` attempt id (not by bare `partner_session`, so unrelated harnesses/stores cannot collide and a timed-out Devin continuation without an exported session still belongs to its parent's chain).
- For each record `r` in chain `C`:
  1. If `r["status"] in ACTIVE` or any `m` in `C` has `m["status"] in ACTIVE` → `(False, "active")`.
  2. If `r["status"] == "lost"` → `(False, "lost")`.
  3. If any `m` in `C` has `m.get("failure") == "resume_refused"` → `(False, "resume refused")`.
  4. If `r["type"]` is not in `available_types_map`, OR the available `AgentType`'s `(harness, model, effort)` no longer matches `(r["harness"], r["model"], r["effort"])`, OR the harness adapter is missing/invalid or its `partner_continue[0]` is not on `PATH` → `(False, "type unavailable")`.
  5. If `not r.get("partner_session")` or `r.get("session_deleted")` or `not adapters[r["harness"]].partner_continue` or (`r["status"] == "failed"` and `r.get("failure") in FAILURES_EXCLUDING`) → `(False, "session not kept")`.
  6. Let `latest = max(int(m["id"]) for m in C)`. If `int(r["id"]) != latest` → `(False, f"superseded by {latest}")`.
  7. Otherwise → `(True, None)`.

`list_attempts`, `wait` and `stop` each build one settled snapshot of all task attempts, compute `continuability` over the whole task (loading `availability` even when `skipped` is set only for checking type availability, or treating all types as unavailable when skipped), attach `continues`, `can_continue` and `continue_reason` via `summary(...)`, and then (`stop` only) filter to the requested ids. `availability` also adds `"can_continue": bool(adapter.partner_continue)` on each entry of `available`.

`cli.py` updates the human-readable output of `partner list` and `partner wait` to include continuable attempt ids (or `[continuable]` beside each finished attempt that can be continued).

## 5. Attempts, session recording and runner

**Amends [strong-weak T§6.1–§6.3](strong-weak_spec_technical.md#6-attempts) and [T§8](strong-weak_spec_technical.md#8-records-and-audit).**

### 5.1 Files and prompt

- `start` writes `brief.md`, `context.md`, `prompt.md` as today.
- `continue_attempt` writes `brief.md` and `prompt.md` (`continue_prompt_text(brief)`), without `context.md`. `messages.PARTNER_CONTINUE_PREAMBLE` reminds the partner of its rules (do not commit, change branch, stash or reset; run no `kankan` command; change only allowed files; end with a short report) followed by the continuation brief.

### 5.2 Record fields (`attempt.json`)

Added fields (built via `_new_record`):
- `continues`: `int | None` (`None` for `start`, parent id for `continue`).
- `partner_session`: `str | None` (the partner's own verified session id, separate from `session`).
- `session_store`: `str | None` (resolved store root captured from the partner's launch environment: `CLAUDE_CONFIG_DIR` or `~/.claude` for Claude, `CODEX_HOME` or `~/.codex` for Codex, `None` for Devin).
- `abandoned_sessions`: `list[str]` (any pre-allocated partner session ids from a refused fork before brief fallback, so cleanup deletes them too).
- `session_deleted`: `bool` (default `False`).

### 5.3 Crash-safe recording of `partner_session` in `_run_partner`

1. **Template contains `{partner_session}` (Claude Code `partner` and `partner_fork`):**
   - **Before** `subprocess.Popen`, the runner generates `partner_sid = str(uuid.uuid4())` (ensuring `partner_sid != record.get("session")`) and persists `partner_session=partner_sid` and `session_store=_resolve_store(harness, os.environ)` into `attempt.json` via `change_attempt`. This closes the crash window where the child creates `<uuid>.jsonl` before the runner can record it.
   - If `subprocess.Popen` raises `OSError`, the attempt finishes with `failure="launch_failed"` (which marks `can_continue=False`).
   - If a `fork` fails fast and falls back to `brief`, the runner appends the unused fork UUID to `abandoned_sessions`, attempts immediate deletion of it, and allocates a fresh UUID for the `brief` retry before spawning.
2. **Codex JSONL `thread.started` (`partner` and `partner_fork`):**
   - Before spawn, persist `session_store=_resolve_store("codex", os.environ)`.
   - While polling the child (and once more after exit, including `timeout`/`stopped`), `_extract_codex_thread_id(output)` reads `output.log` for the first `{"type": "thread.started", "thread_id": "..."}` line and persists `partner_session=thread_id` promptly via `change_attempt` (only if non-empty and, for `fork`, `thread_id != record.get("session")`).
3. **Template contains `{export}` (Devin `partner` and `partner_continue`):**
   - Runner passes `export=str(directory / "export.json")` to `expand`.
   - After exit, if `export.json` exists and parses with a non-empty string `"session_id"`, the runner records `partner_session = data["session_id"]` and unlinks `export.json`. If the Devin attempt timed out or was stopped before writing `export.json`, `partner_session` stays `None` (so that attempt is not continuable, F§3).
4. **Claude/Codex `mode == "continue"`:**
   - `partner_session`, the lead's session id and `session_store` are inherited from the parent attempt when `attempt.json` is created. The runner uses that store for the resumed process.

### 5.4 Failure classification on `mode == "continue"`

When `mode == "continue"` finishes with `status is None and code != 0`:
1. Check `failure = partner_failure(adapter, _diagnostic_text(output))` first. If `"usage_limit"` or `"logged_out"`, return `{"status": "failed", "exit_code": code, "failure": failure}` (excludes the type; does not mark the session `resume_refused`).
2. Check startup/refusal evidence: let `turn_started = _codex_turn_started(output)` (whether Codex emitted `{"type": "turn.started"}`).
   - If `not turn_started` and `_has_resume_refused_diagnostic(output)` (matching `no conversation found with session id`, `no rollout found for thread`, `thread/resume failed`, or `no session found matching` in startup/stderr/error-event lines), OR (`fast` (`time.monotonic() - began < FORK_START_SECONDS`) and `not turn_started`), return `{"status": "failed", "exit_code": code, "failure": "resume_refused"}`.
3. Otherwise return `{"status": "failed", "exit_code": code, "failure": "exit"}`.

`mode == "continue"` **never** falls back to `brief` mode, and `resume_refused` is **not** in `FAILURES_EXCLUDING`. `OSError` from `subprocess.Popen` returns `failure: "launch_failed"`. When Codex exits without creating `{report}`, `_copy_report` uses the extracted diagnostics or the completed reply text when either is available, then falls back to the tail of `output.log`.

## 6. Session cleanup and teardown fencing

**Amends [strong-weak T§6.4](strong-weak_spec_technical.md#64-ending-attempts).**

`partners.delete_session(harness, partner_session, worktree, *, lead_session=None, session_store=None, env=None) -> bool` (returns `True` when deleted or already absent, `False` on guard rejection or I/O error):
- **Safety guards:** returns `False` without touching disk if `not partner_session`, if `lead_session` is set and `partner_session == lead_session`, or if `partner_session` does not match `^[A-Za-z0-9][A-Za-z0-9_-]*$`.
- **Claude Code (`harness == "claude"`):**
  - `store = Path(session_store) if session_store else Path((env or os.environ).get("CLAUDE_CONFIG_DIR") or (Path.home() / ".claude"))`
  - `project_dir = (store / "projects" / re.sub(r"[^A-Za-z0-9-]", "-", worktree)).resolve()`
  - Target file `project_dir / f"{partner_session}.jsonl"` and optional sibling dir `project_dir / partner_session`; verify both resolve strictly inside `project_dir` (containment check) before unlinking/removing. Missing targets count as success; unexpected `OSError` returns `False`.
- **Codex (`harness == "codex"`):**
  - `store = Path(session_store) if session_store else Path((env or os.environ).get("CODEX_HOME") or (Path.home() / ".codex"))`
  - `sessions_dir = (store / "sessions").resolve()`
  - Under `sessions_dir`, match only regular files whose filename matches `^rollout-\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2}-<re.escape(partner_session)>\.jsonl$` and whose resolved path stays inside `sessions_dir`. Unlink matches; missing counts as success; unexpected `OSError` returns `False`.
- **Devin (`harness == "devin"`) and other harnesses:** no-op, returns `True` (nothing to clean up).

`partners.delete_task_sessions(paths, instance, task_id)` (caller holds `partner_lock`, run after `end_attempts`):
- Scans `attempts(paths, instance, task_id)`.
- If `members(record)` is non-empty on any attempt, defers deletion for the task because earlier attempts may share a transcript with a surviving continuation.
- For a Codex record where `partner_session` is still `None` and `(directory / "output.log").is_file()`, extracts `thread_id` from `output.log` (guarded against `!= lead_session`) so a hard-killed runner's rollout file is still cleaned up.
- Deletes each unique `(harness, sid, worktree, lead_session, session_store)` across `partner_session` and `abandoned_sessions` (where `lead_session = record["session"] if record.get("mode") == "fork" else None`).
- Marks `session_deleted = True` via `_mark_session_deleted(directory)` (updating only `session_deleted` under `_attempt_lock`, without modifying `status` or any other final field) **only** when every session of that record returned `True` from `delete_session`, so transient I/O errors are retried on the next cleanup pass.

**Teardown fence:** `end_attempts(..., delete_sessions=True)` creates `task_dir / ".ended"` under `partner_lock` before ending processes and deleting sessions. It fences the currently assigned task even when no partner has run yet. Both `start` and `continue_attempt` check the fence under the same lock and raise `Status.NOT_OWNER` while it exists. After replacing the lead process for a held task, the launcher can reopen that task for fresh attempts. `partner stop` leaves the task open and preserves its sessions.

**Ending paths and immediate stop inventory:**
- `end_attempts(paths, instance, task_id=None, ids=None, *, delete_sessions: bool = False)`: when `delete_sessions=True` and `ids is None`, calls `delete_task_sessions` and writes `.ended` for each task under `partner_lock`.
- `remove_task(paths, instance, task_id)`: under `partner_lock`, writes `.ended`, ends the attempts and calls `delete_task_sessions`. It removes the task directory after successful cleanup. A cleanup failure leaves the records available for retry.
- `end_other_tasks(paths, instance, keep)` and `remove_orphans(paths, existing)` use the same locked teardown and removal for each affected task. `destroy` keeps the local records when partner cleanup needs a retry.
- `instances_with_sessions(paths) -> list[str]`: returns instances that have any attempt with an undeleted cleanable partner session (`claude` or `codex`). `stopall.py` includes `instances_with_sessions(project.paths)` alongside `active_instances(project.paths)` in its inventory so immediate `kankan stop` cleans up kept sessions even when all partner attempts already finished (`nothing_to_stop` does not skip session cleanup).
- Call sites passing `delete_sessions=True`: `stopall.py`, `instances.py` (`recover --kill` and dead-launcher reaping), and `launcher.py` (shutdown, login restart, dead agent). `launcher.end_task`, launcher start, `limit_reassign.retire`, `diag.reconcile --fix` and `destroy.destroy` clean up via `remove_task` / `end_other_tasks` / `remove_orphans`.

## 7. Skills and documentation

**Amends [strong-weak T§12](strong-weak_spec_technical.md#12-skills).**

- `kankan/skills/kankan-partners/SKILL.md`:
  - Steps 2–3: note that `partner list` and `partner wait` report `can_continue` and `continue_reason` for each attempt.
  - Step 4: instruct the lead that when a partner's result is wrong, inaccurate or incomplete, resume that partner's session with `kankan partner continue --id <n> --brief <file> --json` instead of starting a new attempt. The brief states only what to correct, add or check again (including any partner changes the lead discarded or edited), without repeating the original context. Start a new attempt only when continuing is refused (resume failure, session not kept, type unavailable) or when the subtask is different. A refused continuation request or `resume_refused` does not consume the one-retry budget; if the retry still fails, take the subtask over.
  - Step 6: clarify that every continuation is counted as an attempt in `Partner outcome:`, and that wrong/incomplete results (even after exit 0) and `resume_refused` failures count in `<f> failed`.
- `docs/adapter-notes.md`: record the 2026-12-18 observations for Claude Code 2.1.352, Codex 0.179.0 and Devin 3000.17.20.
- `docs/developer-manual.md` and `docs/user-manual.md`: update partner documentation and CLI reference (`kankan partner list|start|continue|wait|stop`).
- `kankan/VERSION`: increment patch version on implementation.

## 8. Test strategy

Extend [`tests/fakes/fake_partner.py`](../tests/fakes/fake_partner.py) and [`tests/partner_helpers.py`](../tests/partner_helpers.py) with `partner_continue` templates, `--session-id` / `--export` / `--json` support, simulated Claude/Codex session file creation under isolated `CLAUDE_CONFIG_DIR` / `CODEX_HOME`, and `FAKE: refuse-resume` / `FAKE: json-limit` / `FAKE: json-logout` / `FAKE: turn-then-exit` actions.

Test coverage:
- **`tests/test_adapters_v2.py`:** `partner_continue` placeholder & contiguous full-access validation, `{partner_session}`/`{export}` validation, legacy `partner: []` override compatibility, adapter copies, effort-in-model (Devin), JSONL diagnostic extraction (including quoted limit text ignored and error before long output), shipped defaults for Claude Code, Codex and Devin.
- **`tests/test_partners.py`:** `partner continue` from brief and fork parents (Claude/Codex brief & fork; Devin brief), chained continuations (`1 → 2 → 3`), `can_continue` and `continue_reason` across `list`/`wait`/`stop` (including Example 5 ordering and remapped model/effort), original vs child report preservation, all refusal checks (active chain before `partner_max_parallel`, concurrent race, superseded, session not kept / timed-out Devin / timed-out Devin continuation, excluded/removed type, unknown or other-task id → `usage_error`, `HOLD`, `partner_max_parallel`, `skip partner`, teardown `.ended` fence race).
- **`tests/test_partner_runner.py`:** `resume_refused` (never falls back to brief mode, type stays available, session marked uncontinuable), `usage_limit`/`logged_out` precedence (plain & JSONL), fast post-turn exit classified as `exit` rather than `resume_refused`, continuing `timeout`/`stopped`/`exit`-failed attempts, `lost` not continuable, partner command refusal inside a continuation, crash-safe pre-spawn Claude UUID / fork fallback abandoned UUID / Codex `output.log` recovery, `partner_session != lead_session` guard.
- **`tests/test_partner_ending.py`:** session cleanup on every ending path (`end_task`, launcher start, immediate `kankan stop` including final-only attempts with kept sessions, `instance recover --kill`, dead-launcher reaping, launcher shutdown/login restart, `reconcile --fix`, `destroy`, `limit_reassign.retire`), fork-mode safety test (lead session + forked partner session + continuation + unrelated user session → only partner session deleted), different launch vs cleanup `CLAUDE_CONFIG_DIR`/`CODEX_HOME`, similarly named Codex rollouts, retryable deletion failure keeping `session_deleted=False`, `partner stop` preserving session.
- **`tests/test_partners_e2e.py`:** real CLI end-to-end flow for `start` → `continue` → `wait` → `done` with separate reports and cleanup.
- **`tests/test_skill_texts.py` & `tests/test_acceptance_index.py`:** verify `kankan partner continue` instructions in `kankan-partners/SKILL.md` and map `partner-continue_spec_functional.md` §7 acceptance tests.
- Create the worktree's `.venv` per developer manual §1, type-check with `.venv/bin/mypy`, and run the full parallel pytest suite.
