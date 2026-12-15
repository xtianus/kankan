# Agents' background work — implementation plan

Implements [background work functional](../aispecs/background-work_spec_functional.md) and [technical](../aispecs/background-work_spec_technical.md). Card `2s7YMcx2`. One commit at the end, with [`kankan/VERSION`](../kankan/VERSION) incremented (0.2.31 → next).

Checked at implementation start against `kankan-agents` at `84eeb5b` (2026-12-14): the integration branch has not moved since analysis, and the functions, tests and skill sections this plan names exist as described.

## 1. Adapter key and classification (T§2)

- `kankan/adapters.py`: add `background: List[str]` (default empty) to `Adapter`; validate it explicitly (a list, not a bare string; non-empty strings; compiling); add `Classification.background: Optional[str] = None`; add `background(adapter, text)` matching only the lines below the last `prompt_line` match of the tail; in `classify`, set `background` on a `ready` result.
- `kankan/adapters_default.json`: `claude.background = ["(^|·)\\s*[1-9]\\d*\\s+shells?\\s*(·|$)"]`, `codex.background = []`; mention the key in the `_comment` if it lists keys.
- Tests in `tests/test_adapters_v2.py` with saved screens built from [T§1](../aispecs/background-work_spec_technical.md#1-evidence): ready with `· 1 shell`, after the shell ended, stale `1 shell still running` above the composer, plural, working, the running-command panel (`unknown`), Codex ready, `0 shells`, a footer starting with the count, `· 1 shell ·` only above the composer; validation errors.

## 2. Instance state and messages (T§3)

- `kankan/instancestate.py`: `background_reminder: Optional[str] = None` in `InstanceState`, documented with the other fields.
- `kankan/messages.py`: `BACKGROUND_REMINDER` and `NO_SIGNAL_BACKGROUND` (with `{session}` and `{instance}`), texts of [F§3](../aispecs/background-work_spec_functional.md#3-what-kankan-does), each with a comment naming the spec section.

## 3. Launcher (T§3)

- `kankan/launcher.py` `check_inactivity`: at the limit, the reminder branch (state `working`, not a question, `cls.background`, `background_reminder != task["assignment"]`): wait while `can_write(cls)` is false without reporting; otherwise re-capture and re-classify the pane and re-read the state (signal, pending suspension), persist the assignment, then `paste`, log `background_reminder`, reset `ready_since`. Else the `Error` as today, with `NO_SIGNAL_BACKGROUND` when `cls.background` is set (session name as in `harness_question`; factor a small helper if both build it).
- Tests in `tests/test_limits.py` following `test_inactivity_timer_suspending_3x_and_logged_out_excluded`: F§5 tests 1–3, 5–10 and the `suspending` case, as listed in [T§7](../aispecs/background-work_spec_technical.md#7-test-strategy). Also: the shell ending while the reminder waits for quiet, a failing paste after the record, a merge-request card, a `waitinguser` round trip. Test 11 in `tests/test_unrecognized_screen.py` with the panel screen.

## 3a. `kankan note` while suspended (T§3a)

- `kankan/agentcmds.py` `note`: `locked_card(ctx, check=False)`, with a comment citing the exemption.
- Tests in `tests/test_agentcmds.py`: note on a held card with `HOLD` and on a moved card succeeds; after release `not_owner`.
- `aispecs/v0.2/workflowskills_spec_technical.md` §5.1 is not edited (feature files are consolidated on request); the technical file of this feature records the exemption.

## 4. `kankan adapter check` (T§4)

- `kankan/diag.py` `adapter_check`: `background` in the data, the `background work: <pattern>` line in the text; the line's text in `kankan/messages.py`.
- Test in `tests/test_status.py` on a saved screen.

## 5. Skill (T§5)

- `kankan/skills/kankan-workflow/SKILL.md`: the section `## Processes you start` before `## Suspension`, and the sentence added to `## Suspension`.
- Test in `tests/test_skill_texts.py`: the section and the sentence are present.

## 6. Live check of the pattern (T§1)

- Before committing, check on a scratch tmux server (`tmux -L <name>`, never an instance's session) a Claude Code ready screen with two background shells and, if possible, one without bypass mode; adjust the pattern and the tests if the footer differs. Record the screens in `docs/adapter-notes.md` under a dated heading, with the Claude Code version.

## 7. Documentation

- `docs/user-manual.md`: the reminder and the `Error` naming running background work where inactivity and `idle_ready_minutes` are described; that `kankan instance recover --kill` ends the agent's processes.
- `docs/adapter-notes.md`: [§6](#6-live-check-of-the-pattern-t1).
- `aiknowledge/architecture.md`: one line on the `background` key and the reminder in the launcher's inactivity rule.
- Mark both specification files as implemented (drop "(not implemented)" from their titles).

## 8. Verification

- `.venv/bin/mypy` exits 0.
- Full suite: `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal`.

## Affected files

- `kankan/adapters.py`
- `kankan/adapters_default.json`
- `kankan/instancestate.py`
- `kankan/messages.py`
- `kankan/launcher.py`
- `kankan/agentcmds.py`
- `kankan/diag.py`
- `kankan/skills/kankan-workflow/SKILL.md`
- `kankan/VERSION`
- `tests/test_adapters_v2.py`
- `tests/test_limits.py`
- `tests/test_unrecognized_screen.py`
- `tests/test_status.py`
- `tests/test_agentcmds.py`
- `tests/test_skill_texts.py`
- `tests/fixtures/screens/ready__claude_background_shell.txt`
- `tests/fixtures/screens/ready__claude_background_two_shells.txt`
- `tests/fixtures/screens/ready__claude_background_manual_mode.txt`
- `tests/fixtures/screens/ready__claude_background_ended.txt`
- `tests/fixtures/screens/ready__claude_background_stale_line.txt`
- `tests/fixtures/screens/working__claude_background_working.txt`
- `tests/fixtures/screens/unknown__claude_running_command_panel.txt`
- `docs/user-manual.md`
- `docs/adapter-notes.md`
- `aiknowledge/architecture.md`
- `aispecs/background-work_spec_functional.md`
- `aispecs/background-work_spec_technical.md`
- `aiplans/background-work_plan.md`
