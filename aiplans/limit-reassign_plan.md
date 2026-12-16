# Reassign a card stalled by a usage limit — implementation plan

Use the approved [functional specification](../aispecs/limit-reassign_spec_functional.md) and the [technical specification](../aispecs/limit-reassign_spec_technical.md). Implement in the order below and commit after the complete feature passes validation.

Checked against `kankan-agents` at 463591c (usage-limit detection at the start of a line, and the `no_changes` policy for merges that change no file). Two points change how this plan is carried out, not its steps:

- The limit evidence of step 1 locates limit lines with the anchored matcher (`adapters._limit_match` over `Adapter.limit_lines`), never with the raw `limit` patterns, so a limit sentence in the agent's own reply neither starts nor continues an episode.
- The already-merged check of steps 2 and 3 uses the merge history of the integration branch (`integrate.card_merged`, the card's `Kankan-Card` merge on the first-parent line) besides the record's `merge` and `done` markers, rather than a separate detection. A Review or Integration WIP followed by its restoration leaves the branch tree unchanged, so the card's `diff_paths`, its policy (including `no_changes`) and its `Kankan-Tested` trailer stay what they were before the reassignment.

## 1. Track and offer a usage-limit reassignment

Add the typed operation state and optional record fields in `kankan/limit_reassign.py`, `kankan/cards.py` and `kankan/instancestate.py`. Extend usage-limit classification and held-card polling in `kankan/adapters.py`, its bundled screen patterns in `kankan/adapters_default.json` where needed, and `kankan/launcher.py`. Reuse `kankan/checklists.py`, `kankan/labels.py` and the existing board-client operations. Give the offer a stable identity and exact item ID, and make add and withdrawal recoverable. Extract the static type-choice logic in `kankan/dispatcher.py` so this check can ignore the implementer label without altering normal assignment. Add comments and waiting reasons to `kankan/messages.py`.

In `tests/test_adapters_v2.py`, `tests/test_limits.py` and the new `tests/test_limit_reassign.py`, cover a new limit, moved estimate, resume and immediately subsequent new limit, withdrawal of an unticked item, no offer for logout or cardless stall, ambiguous add and restart, late tick, conflicting restrictions and an alternative that is temporarily unavailable.

## 2. Quiesce, save and fence the assignment

Add the short process stop barrier and PID-safe recovery to `kankan/procutil.py` and its call sites in `kankan/launcher.py`. Implement validated, replayable Git operations in `kankan/worktrees.py`. Coordinate rechecks and the accepted state in `kankan/limit_reassign.py`. Reuse the force-release mutations with `kankan/admin.py` and rotate the launcher lease with `kankan/instances.py`. Apply command binding checks in `kankan/agentcmds.py`, preserve the old credential for the detached harness during retirement, and wire recovery and destructive-operation checks into `kankan/dirtyworktree.py`, `kankan/diag.py`, `kankan/stopall.py` and `kankan/destroy.py`. Use `kankan/teamreview.py` to coordinate retired snapshot cleanup. Integrate completed-merge closeout through `kankan/integrate.py`.

In `tests/test_worktrees.py` and `tests/test_limit_reassign.py`, use registered temporary worktrees to cover staged and unstaged edits, deletion and untracked files, clean state, Review and Integration restoration, merge discard and refusal on unexpected branches. Inject stops between journal writes, WIP and restoration ref updates, cleanup, detach and release. In `tests/test_procutil.py`, `tests/test_launcher_process.py`, `tests/test_launcher_resume.py`, `tests/test_launcher_stop.py`, `tests/test_admin.py`, `tests/test_fencing.py` and `tests/test_dirty_worktree.py`, cover root and child writers, lock owners, PID reuse, resume during acceptance, invalid old credentials, an externally resumed old conversation, graceful stop and interrupted retirement. Use the existing fake harness suite for lifecycle behavior.

## 3. Converge board changes and resume phase work

Run reassignment convergence before ordinary dispatch work in `kankan/dispatcher.py`. Gate record transitions in `kankan/cards.py`, queue eligibility in `kankan/workflow.py`, final activation in `kankan/activation.py` and unheld automatic steps in `kankan/unheld.py`. Make board cleanup idempotent and preserve card placement. Keep analysis and revised-plan state and use the existing approval and comment cutoffs. Handle pending answers and handoffs and restore question input coverage with `kankan/qa.py` and `kankan/qa_answer.py`. Keep traceable results and correct stall/retirement status in `kankan/diag.py`, and clear retired forwarding via `kankan/forward.py` and launcher state. Update the bundled workflow, analysis, implementation, review and integration skills with their continuation rules.

Extend `tests/test_dispatcher_crash.py`, `tests/test_analysis_steps.py`, `tests/test_question_cards.py`, `tests/test_qa_answer.py`, `tests/test_integrate.py`, `tests/test_merge_request.py`, `tests/test_skill_texts.py` and `tests/test_status.py` for retries during each board effect, queue and title state, an approval-only wait, a delivered but unfinished revision, question closure or conversion, a partially posted answer and already completed integration. Cover analysis, implementation task, merge request, question, review and integration in `tests/test_limit_reassign.py`.

## 4. Document the implemented behavior and validate

Update C1/C7/C8, C11, T3 and M1/M2/M11 usage as applicable in `aispecs/kanban_requirements.md` in the same commit, with the existing endpoints. Add the user-facing command to `docs/user-manual.md` and document the runtime recovery path in `docs/developer-manual.md`. Remove the implementation markers from this feature's specification pair when the behavior is verified. Increment `kankan/VERSION`.

Run focused tests first, then `.venv/bin/mypy`, `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal` and `git diff --check`. The real-board release check remains the project's existing release procedure.

The implementation calls `checklists`, `labels`, `instances`, `qa`, `qa_answer`, `integrate`, `forward` and `teamreview` without changing them: the launcher's own task drop clears the forwarding state, retirement removes the team review snapshot, and `kankan diag` reports an operation left pending. `dirtyworktree` reports the worktree of an instance with a pending handover or retirement as pending; `stopall`, `destroy` and manual instance recovery are left unchanged, the launcher's next start completing the operation first (see the known limitations below).

## Known limitations

The implementation leaves these points of the technical specification out ([limit-reassign T§7](../aispecs/limit-reassign_spec_technical.md#7-known-limitations)):

- **Offer creation (§1).** The create substep is not journalled apart from `offering`: a lost add answer is recovered by adopting the one unchecked item with the reserved name, and a crash or lost answer between the add and recording its ID, followed by a member's tick of that item within the same poll interval, deletes the ticked item as stale (the member ticks the fresh offer). Ambiguous duplicates are deleted rather than deferred. A login transition pauses the offer (no acceptance on a logged-out screen) without withdrawing it; a re-login that starts a new harness process ends the episode. A withdrawal whose board write fails keeps the operation `withdrawing`: its tick is never acted on, and the launcher's poll and the dispatcher's pass retry the withdrawal.
- **Stop barrier (§2).** The stopped PIDs are not written to the instance's recovery state: after a launcher crash while they are stopped, the next launcher's occupation ends the old agent tree as it does for any dead launcher. `instances.occupy` does not rebind an accepted record; the recovering launcher completes the operation under its own lease.
- **Replay checks (§2, §3).** Before each Git mutation, including the replay shortcuts, a step checks that the worktree still has the card branch checked out and that the branch and `HEAD` are at the journalled tip, WIP or restoration; the restoration also checks that the worktree's content is still the WIP's (or already the restoration's) before its hard reset, and the release checks that the old checkout is clean and detached at the journalled `head`. Any mismatch stops for reconciliation without touching the files; this includes a restoration whose hard reset was interrupted half-way (some files at the WIP, others restored), which a person finishes by hand. The original index and worktree trees are not journalled, so uncommitted changes made on the card branch between a failed save attempt and its retry are saved with the retry's WIP (kept, not reported), and those made during a failed merge discard are discarded with the merge.
- **Entry points (§4).** `kankan release --force` refuses a pending operation, `kankan diag` reports it, and the dirty-worktree check reports the instance's worktree as pending (never removed, no card taken) while an accepted handover or a retirement marker exists. Manual instance recovery and `kankan stop` fence or stop the launcher, and its next start completes the operation first (the owner's recovery path); `kankan destroy` needs every process stopped, keeps worktrees with changes by its own checks and removes the operation with the card records. Launcher startup completes an accepted operation before `resume_held`, or exits with `needs_reconciliation` and a `launcher_failed` alert when it cannot, then cleans a marked old checkout. An operation stopped this way (the card branch moved or checked out again since the journal) has no automatic exit and no command to cancel it (`release --force` refuses it): a person either puts the branch back at the journalled commit and detaches the old checkout, keeping any newer commit on another branch, so that the next start completes the handover, or removes the operation from the card's record ref by hand; until then the card stays gated and `kankan diag` reports it. While an operation is pending the launcher skips its board checks, so a move, `HOLD` or archive of the card applies only after the release.
- **Questions (§5).** QA posting journals are not fenced by the operation gate beyond the recheck under the conversation lock before acceptance, which also rechecks `Question done` and the question label.
- **Tests (§6).** Not covered by automated tests: a crash at the offer-add fault points, the dispatch and activation of an unanswered reassigned question end to end, `Question done` or label removal on a reassigned question, a merge request after its merge was discarded, and a stop requested after the release.

## Affected files

- aiknowledge/workflow.md
- aispecs/kanban_requirements.md
- aispecs/limit-reassign_spec_functional.md
- aispecs/limit-reassign_spec_technical.md
- docs/developer-manual.md
- docs/user-manual.md
- kankan/VERSION
- kankan/activation.py
- kankan/adapters.py
- kankan/admin.py
- kankan/agentcmds.py
- kankan/cards.py
- kankan/diag.py
- kankan/dirtyworktree.py
- kankan/dispatcher.py
- kankan/gitutil.py
- kankan/instancestate.py
- kankan/launcher.py
- kankan/limit_reassign.py
- kankan/messages.py
- kankan/procutil.py
- kankan/qa.py
- kankan/refstore.py
- kankan/skills/kankan-analysis/SKILL.md
- kankan/skills/kankan-implementation/SKILL.md
- kankan/skills/kankan-integration/SKILL.md
- kankan/skills/kankan-review/SKILL.md
- kankan/skills/kankan-workflow/SKILL.md
- kankan/unheld.py
- kankan/workflow.py
- kankan/worktrees.py
- tests/test_adapters_v2.py
- tests/test_dispatcher_cycle.py
- tests/test_instances.py
- tests/test_limit_reassign.py
- tests/test_procutil.py
- tests/test_records.py
- tests/test_skill_texts.py
- tests/test_worktrees.py
