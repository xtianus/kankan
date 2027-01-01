# Agents that stop before finishing — implementation plan

Implements [agent-stops functional](../aispecs/agent-stops_spec_functional.md) (`F§`) and [technical](../aispecs/agent-stops_spec_technical.md) (`T§`). Card `J3Lr3ufz`.

Every step leaves the program working, `.venv/bin/mypy` at exit 0, and the named focused tests green.

## Revision against `kankan-agents` (implementation, `check_plan`)

The card branch starts at `75f529a`; `kankan-agents` is 251 commits ahead (version `0.3.89`). The plan stays sound; what changed in the code it touches:

- `agentcmds._still_bound` now also checks `normalization_reset.gated` and `instances.verify_owner`: the live suspension read of `yield_` (T§1.1 step 3) runs after it, under the same `project_lock`, unchanged in intent.
- `Launcher.board_check`'s `cancel_suspension` now clears `suspend_requested` for `devin` **or** while an Antigravity quota recovery holds the card (`agy-quota-resume` T§2, `recovering`), and then restores `self.agy.unsent`. Step 1 makes the clearing unconditional and keeps the `recovering` restoration of the unsent writes as it is.
- `agy-quota-resume`: while its record holds (`state == "limited"` and `agy_quota_resume.holds`), the launcher skips `screenwatch` and never reaches `working()`, so no reminder, `stopped` status or `Error` applies; when recovery returns the launcher to `working`, `set_state` has already cleared the stop state (T§3.4), so a later stop begins anew. `agy_quota_resume.Attempt.ready_since` is its own field and is not touched.
- `Launcher.end_task` takes `worked=` and `drop_reassigned_task` also clears `agy_recovery`: the stop-state resets of T§3.4 are added beside them.
- `kankan/tmux.py` already has `client_activity`, `session_activity` and `watchers` (used by `can_write`, Devin delivery and `guarded_input`); `terminal_activity` is added next to them without changing them. `guarded_input` compares `session_activity`, which the reminder's `paste` does not change.
- `tests/launcher_fakes.py`: `FakeTmux` now has `client_activity`, `session_activity`, and subclasses (`DraftTmux`, the Antigravity fake with `watchers`/`guarded_input`) set `self.activity` when a person types. `terminal_activity` goes on `FakeTmux` so every subclass inherits it.
- `tests/test_resume_prompt.py` asserts `launcher.ready_since is None` after a resume that is no answer: `ready_since` keeps its meaning (T§3.2), so it stays green; it is run with the focused tests of step 3.
- `kankan/VERSION` is raised above `kankan-agents` at the time of the last commit.

## Steps

0. **Bring the card branch up to date.** Merge `kankan-agents` into `26kankan-J3Lr3ufz` (`git merge --no-ff kankan-agents`), create the worktree's `.venv`, and check `.venv/bin/mypy` exits 0 before any change.

1. **Refuse `kankan yield` without a suspension (T§1).**
   - `kankan/messages.py`: add `WAY_OUT_ANALYSIS`, `WAY_OUT_WORK`, `WAY_OUT_INTEGRATION`, `WAY_OUT_QUESTION`, `way_out(phase, kind)`, and `AGENT_YIELD_NOT_SUSPENDED`.
   - `kankan/agentcmds.py`: remove `"yield"` from `PARTNER_RELEASING` and `SUITE_ENDING`; add `_delivered_suspend_cause(state, task_id)`; allow `_remember` to store `cause` in `task["command"]`; in `yield_`, check delivered suspension or live board suspension (`HOLD`, moved, archived/deleted/other-board, `question` on analysis task card) before partner checks, `require_clean`, and suite cancellation; on refusal, clear any stale `state.suspend_requested` for the task, log `yield_refused`, and raise `Status.NEEDS_ACTION` with `AGENT_YIELD_NOT_SUSPENDED`; on acceptance, check `partners.require_none_active` (for `PARTNER_PHASES`), check `require_clean` (for non-question cards), release under `project_lock`, then call `suitewarden.end_tickets` outside `project_lock` (for `PARTNER_PHASES`) before signalling `released`; reuse stored `cause` on `ctx.rerun`.
   - `kankan/launcher.py`: in `send_suspension`, persist `state.task["suspend_cause"]` (and update `self.task["suspend_cause"]`) **before** `paste`, and clear `state.suspend_requested` after `paste` succeeds; in `board_check`, have `cancel_suspension` clear `state.suspend_requested = None` for all harnesses (leaving `state.task["suspend_cause"]` intact, and keeping the `recovering` restoration of `self.agy.unsent`).
   - Tests: `tests/test_agentcmds.py` (F§8 tests 1, 2, 4, 5; update `test_yield_needs_clean_worktree_and_is_recognized_when_repeated` to suspend the card first; add dirty-worktree, stale-`suspend_requested`, and removed-before-paste refusal cases), `tests/test_partners.py` (update `test_releasing_and_turn_ending_commands_refuse_while_a_partner_runs` to put `HOLD` on the card for `yield` and add unsuspended `yield` with active partner returning the F§2 refusal), `tests/test_suitewarden.py` (F§8 test 3; update `test_commands_that_give_the_card_up_end_the_ticket` to put `HOLD` on the card for `yield` and add refused `yield` leaving the ticket open), `tests/test_suspension.py` (`send_suspension` race safety and `cancel_suspension` on all harnesses).

2. **Terminal user-activity helper (T§2.1–T§2.2).**
   - `kankan/tmux.py`: add `TerminalActivity` dataclass and `Tmux.terminal_activity(session) -> TerminalActivity` reading `#{session_last_attached}\t#{session_activity}\t#{session_attached}` in one call.
   - `tests/launcher_fakes.py`: add `attached_at`, `attached`, and `FakeTmux.terminal_activity(session)`.
   - Tests: `tests/test_tmux.py` (detached session, automated `paste`/`send-keys`, attach-only, typing, and retention after detach).

3. **Instance state, launcher stop tracking, reminders and repeated `Error` (T§2.3, T§3).**
   - `kankan/instancestate.py`: replace `background_reminder: Optional[str] = None` with `stopped: dict[str, Any] | None = None`.
   - `kankan/messages.py`: add `STOP_REMINDER`, `STOP_REMINDER_QUESTION`, `REMINDER_APPROVAL`, `NO_SIGNAL_REMINDED`, and update `NO_SIGNAL` to include the `tmux attach -t {session}` instruction.
   - `kankan/launcher.py`: add `REMINDER_DELAY_SECONDS = 120.0`, `STOPPED_STATUS_SECONDS = 60.0`, `USER_RECENT_SECONDS = 60.0`; track `stopped_mono`, `stopped_wall`, `stopped_published`, `reminder_attempted`, `reminded_wall`, `terminal_turn`, `kankan_message_wall`, `seen_terminal_activity`, `inactivity_reports`, `pending_inactivity_op`, `next_inactivity_retry`; add `terminal_activity()`, `track_terminal_input()`, `user_at_terminal()`, `note_kankan_message()`, `clear_stopped()`, `publish_stopped()`, `_approval_waiting()`, `send_reminder()`, `report_inactivity()`; wire `note_kankan_message()` into `complete_write`, `flush` (`kind == "forward"` without `awaiting`), and `send_suspension` (after paste); clear both in-memory and persisted stop state in `start`, `set_state` (outside `working`/`suspending`), `after_login`, `handle_signal`, `end_task`, `drop_reassigned_task`, and when `dialog` or `screenwatch.step` returns true; set `terminal_turn = True` in `recover_delivery`, on typing while attached (`track_terminal_input`); suppress inactivity while `harness_episode is not None` or `unstarted()`; replace `background_reminder_due`/`remind_background` with the 2-minute reminder (`suspension` from reloaded `suspend_cause` → `approval` → `background` → `stop`), checked atomically under `state_lock` before paste, with `reminder_attempted` set before paste and `reminded_wall` / `state.stopped["reminded_at"]` / `stop_reminder` audit log recorded after paste succeeds, and `"cant_write"` falling through to status publication and `Error` at `limit`; re-arm `inactivity_reported = False` on `cls.state == "working"` and retry transient `labels.set_label` failures with a stable `pending_inactivity_op`.
   - `kankan/forward.py`: set `launcher.terminal_turn = True` on `resumed_from_terminal`; call `launcher.note_kankan_message()` in `reconcile_uncertain`.
   - `kankan/suitewait.py`: set `launcher.terminal_turn = True` when client input leaves `waiting_tests` for `working`; in `forgotten`, bypass `next_suite_check` throttle on the first step crossing `FORGOTTEN_SECONDS` (or `RESUMED_SECONDS` when a wait is active).
   - `kankan/approvalwait.py`: clear `state.stopped = None` in `_check`'s `persist` callback and call `launcher.clear_stopped()` in `_recovered`.
   - Tests: `tests/test_instances.py` (`test_state_has_the_fields_of_agents_technical_4_6`), `tests/test_limits.py` (F§8 tests 6–19 and all edge cases in T§7), `tests/test_approval_wait.py` (update inactivity assertions for Text C reminder and updated `NO_SIGNAL` text), and `tests/test_resume_prompt.py` and `tests/test_agy_quota_resume.py` run unchanged as regression checks.

4. **`kankan status` stopped state and times (T§4).**
   - `kankan/messages.py`: add `STATUS_STOPPED` and `STATUS_STOPPED_REMINDED`.
   - `kankan/diag.py`: add `stopped_since` and `reminded_at` to `_instance_row` (keeping `state == "working"`, non-null only when `liveness == "alive"` and `state.state == "working"`); update `_instance_text` to print `stopped` in column 3 and `(stopped since ...)` / `(stopped since ..., reminded at ...)` when `stopped_since` is set.
   - Tests: `tests/test_status.py` (F§8 tests 20–21, including before/after 1 minute, before/after reminder, after `Error`, working again, dead/non-working instance, JSON fields).

5. **Skills (T§5).**
   - `kankan/skills/kankan-workflow/SKILL.md`: add `## Finishing your turn` (naming successful `kankan yield` among turn-ending commands), update the suite-warden sentence to `"an accepted yield"`, and add the refusal sentence in `## Suspension`.
   - `kankan/skills/kankan-review/SKILL.md`: add the rule in step 2 (after the pass bullets) that an incomplete review is never a reason to stop, yield, or ask whether to go on.
   - Tests: `tests/test_skill_texts.py` (F§8 test 22 and the updated suite-warden sentence).

6. **Documents, acceptance index and version (T§6, T§7).**
   - `aispecs/kanban_requirements.md`: document the live card read in `kankan yield` under `C1`.
   - `docs/user-manual.md`: update the inactivity bullet for reminders, repeated `Error`, `kankan status`, and `kankan yield` suspension checks.
   - `aiknowledge/architecture.md`: update the inactivity bullet for `InstanceState.stopped`, per-message reminders, `Tmux.terminal_activity`, and `yield_` suspension checks.
   - `aispecs/agent-stops_spec_functional.md` and `aispecs/agent-stops_spec_technical.md`: drop `(not implemented)` from both titles.
   - `tests/test_acceptance_index.py`: add `"agent-stops"` (section 8, tests 1–22) to `ACCEPTANCE` and `SECTIONS`.
   - `kankan/VERSION`: raise to the next version above `kankan-agents`.

7. **Verification.**
   - Create `.venv` if missing, run `.venv/bin/mypy` (must exit 0).
   - Run `python3 -I kankan.tune/check-version.py kankan-agents`.
   - Run the tests required by the card's workflow (`setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal` or focused tests / `kankan suite submit` per `workflow.tests` and `workflow.suite_warden`).

## Affected files

- `aiknowledge/architecture.md`
- `aiplans/agent-stops_plan.md`
- `aispecs/agent-stops_spec_functional.md`
- `aispecs/agent-stops_spec_technical.md`
- `aispecs/kanban_requirements.md`
- `docs/user-manual.md`
- `kankan.tune/config.properties`
- `kankan/VERSION`
- `kankan/agentcmds.py`
- `kankan/agy_quota_resume.py`
- `kankan/approvalwait.py`
- `kankan/diag.py`
- `kankan/forward.py`
- `kankan/instancestate.py`
- `kankan/launcher.py`
- `kankan/messages.py`
- `kankan/skills/kankan-review/SKILL.md`
- `kankan/skills/kankan-workflow/SKILL.md`
- `kankan/suitewait.py`
- `kankan/tmux.py`
- `tests/launcher_fakes.py`
- `tests/test_acceptance_index.py`
- `tests/test_agentcmds.py`
- `tests/test_agy_quota_resume.py`
- `tests/test_approval_wait.py`
- `tests/test_instances.py`
- `tests/test_limits.py`
- `tests/test_partners.py`
- `tests/test_resume_prompt.py`
- `tests/test_skill_texts.py`
- `tests/test_status.py`
- `tests/test_suitewait.py`
- `tests/test_suitewarden.py`
- `tests/test_suspension.py`
- `tests/test_teamreview_loop.py`
- `tests/test_tmux.py`
