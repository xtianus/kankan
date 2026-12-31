# Automatic Antigravity quota recovery — implementation plan

Card [XiCMWEE5](https://trello.com/c/XiCMWEE5). Follow the [functional specification](../aispecs/agy-quota-resume_spec_functional.md) and [technical specification](../aispecs/agy-quota-resume_spec_technical.md).

## 0. Findings of the plan check

Checked against `kankan-agents` at `e43a8bf` (kankan 0.3.74, with the menu-free quota notice and turbo polling) and against Antigravity 1.6.7 in a disposable session on tmux 3.4. The design stands. These findings complete or simplify it, and the implementation amends the technical specification accordingly.

- **Continuation observed.** A turn interrupted with Escape continued its own task after `resume` was pasted and submitted. The quota was not exhausted, so the continuation after a real quota stop is not observed.
- **Screen contract.** Antigravity draws in the alternate screen without scrollback. The composer is a `>` row between two rules, with `? for shortcuts` directly below only while it is empty. A draft hides that footer, and a working turn replaces it with `esc to cancel`. A submitted prompt is echoed as `> <text>` below a rule in the transcript. The last status row of an interrupted turn disappears at the next submission, so a captured transcript tail is not a stable anchor.
- **Menu closed.** `tests/fixtures/screens/limit__agy_quota_limit.txt` is a real capture of the notice above an empty composer. It supplies the menu-closed fixture.
- **tmux activity.** `session_activity` does not change on `send-keys` or `paste-buffer`, so it serves as the baseline of the users' own activity.
- **No surviving pane across a launcher restart.** The launcher always starts a new agent, and the old one dies with its launcher. Pending input evidence therefore stays in memory. Only the report, its deadline, the attempted reset, the state before the stall and a decline are persisted.
- **Observation before the board check.** The report is read on every poll, also during a board outage, so its first sight dates it.
- **Same clock time after an attempt.** A response below a new `resume` echo is fresh. When it repeats the clock time that expired within the last hour, it is an unchanged expired estimate and counts as unknown. Otherwise it is the next occurrence.
- **Live acceptance.** The quota stop itself cannot be produced on demand without using up the account's five-hour allowance. The live checks above are done here. The end-to-end recovery is verified at the first real quota stop, from the launcher log, and the specification says so until then.

## 1. Capture live recovery evidence

Use the existing test-board procedure in the [developer manual](../docs/developer-manual.md#35-live-run-with-real-agents) with a disposable Antigravity assignment and the supported installed CLI. At an actual quota stop, capture the whole visible menu, confirm the effect of Down and `Not now`, and capture the resulting composer, including the warning if it remains. After the reported reset, submit exactly `resume` and verify progress on the same held task. Record the version, selection marker on each menu row, post-dismissal layout, whether the tmux history capture retains the submitted echo, and evidence of progress. Enable repeat attempts with an identical clock token only when a real post-resume limit capture demonstrates how to distinguish that fresh response from a redraw. Capture another rejected response when available. Keep the existing menu capture and add sanitized fixtures for the observed composer and responses in `tests/fixtures/screens/`. See §0 for what is already captured and what waits for a real quota stop.

## 2. Parse the blocked pane and persist the deadline

Implement the Antigravity-specific screen and reset recognition in `kankan/agy_quota_resume.py`, using the blocking diagnostic exposed by `kankan/adapters.py`. Extend `kankan/instancestate.py` with the typed recovery record. Reuse classification and normal label handling, with an absolute Antigravity deadline pinned to the observed report. Keep report identity and attempted reset across redraw and process restart, and share the existing `kankan/labels.py` expiry cutoff. Cover old state, ambiguous first observations, equivalent reset text, a genuinely new future reset with the same clock, duration redraw, midnight and restart in `tests/test_agy_quota_resume.py` and `tests/test_adapters_v2.py`.

## 3. Guard and observe each terminal action

Add the guarded tmux operation in `kankan/tmux.py`. Use it in `kankan/agy_quota_resume.py` for one navigation key per confirmed selection, confirmation of `Not now`, and separate verified prompt paste and submission. Persist input intent and use fresh evidence for each transition and for final confirmation. Use an isolated tmux server in `tests/test_tmux.py` and scripted pane captures in `tests/test_agy_quota_resume.py` to cover what advances tmux activity, client attach and detach, pane ID reuse, a redraw between each capture and its guarded action, hidden or wrapped draft text, unrecognized menus, ineffective movement, and interruption or failure between each input and its observation. Check that the only automatic confirmation target is `Not now`, and that a received draft or prompt cannot be duplicated by recovery.

## 4. Integrate with held work

Insert the recovery tick in `kankan/launcher.py` within the held-card loop and connect the saved deadline to held-card restart. Keep limit and board checks active while recovery owns the turn. Reuse `kankan/limit_reassign.py` for ownership, live tick and handover checks and to preserve its stop and retirement precedence. Use its existing retirement path at the saved deadline after a completed Antigravity reassignment. Add the user-visible reason to `kankan/diag.py` and `kankan/messages.py` if the strings belong with existing status messages. Add fake-board launcher coverage for loss of live board evidence, reassignment, both stop modes and their reporting, suspension and completion signals between input steps, clearing stalls and pending offers, and the task, question, merge-request and waiting-user cases. Include an analysis card converted to a question, a pending question answer journal, and a held approval. Cover logout and re-login, stale written status, operator-supplied keys, a previously declined offer across restart, and deadline-based retirement after release. Exercise a full restart before and after the reset, a failed continuation, and a second limit reported in the same capture as the automatic submission. Check `kankan status` text and JSON, and keep the Codex, Claude Code and Devin regression cases.

## 5. Document and verify

Remove the two proposal-title suffixes once implemented. Add the narrow Antigravity amendments to the linked specs, including the existing user-facing stop and usage recovery wording, and update the status and manual-recovery description in `docs/user-manual.md`. Record the live C1 pre-input use in `aispecs/kanban_requirements.md`. Raise `kankan/VERSION` in the same implementation change. Use the worktree's own `.venv` and run mypy, focused tests and the configured full suite according to the current card workflow. Record in the specification which part of the live check is still open (§0).

## Affected files

- `aiplans/agy-quota-resume_plan.md`
- `aiknowledge/architecture.md`
- `aispecs/agy-quota-resume_spec_functional.md`
- `aispecs/agy-quota-resume_spec_technical.md`
- `aispecs/agy-harness_spec_functional.md`
- `aispecs/agy-quota-dialog_spec_technical.md`
- `aispecs/false-usage-limits_spec_technical.md`
- `aispecs/kanban_requirements.md`
- `aispecs/limit-reassign_spec_functional.md`
- `aispecs/limit-reassign_spec_technical.md`
- `aispecs/resume-prompt_spec_functional.md`
- `aispecs/resume-prompt_spec_technical.md`
- `aispecs/workflow_spec_functional.md`
- `aispecs/workflow_spec_technical.md`
- `aispecs/workflowagents_spec_functional.md`
- `aispecs/workflowagents_spec_technical.md`
- `aispecs/workflowops_spec_functional.md`
- `aispecs/workflowops_spec_technical.md`
- `docs/adapter-notes.md`
- `docs/user-manual.md`
- `kankan/VERSION`
- `kankan/adapters.py`
- `kankan/agy_quota_resume.py`
- `kankan/diag.py`
- `kankan/instancestate.py`
- `kankan/labels.py`
- `kankan/launcher.py`
- `kankan/limit_reassign.py`
- `kankan/messages.py`
- `kankan/tmux.py`
- `tests/fixtures/screens/*__agy_quota_*.txt`
- `tests/launcher_fakes.py`
- `tests/test_adapters_v2.py`
- `tests/test_agy_quota_resume.py`
- `tests/test_instances.py`
- `tests/test_limit_reassign.py`
- `tests/test_limits.py`
- `tests/test_status.py`
- `tests/test_tmux.py`
