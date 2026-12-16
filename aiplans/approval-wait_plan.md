# Implementation plan for approval waits after forwarded comments

Implement [approval-wait F§1–§4](../aispecs/approval-wait_spec_functional.md) and [approval-wait T§1–§3](../aispecs/approval-wait_spec_technical.md). The plan was checked against the integration branch after the strong-weak (partners) and limit-reassign features were merged into it; the launcher delivery-confirmation, inactivity and approval paths it names are unchanged there.

1. Add the approval-wait command. Wire `wait` through [cli.py](../kankan/cli.py), [agentcmds.py](../kankan/agentcmds.py) and [messages.py](../kankan/messages.py). Share the approval-request and live checklist-item lookup between the command and recovery in [workflow.py](../kankan/workflow.py). Use the existing waiting signal and owner, list and hold checks. Add `wait` to `cli.AGENT_COMMANDS` (partner refusal) and to `agentcmds.PARTNER_RELEASING` (refused while a partner attempt of the task is active). Extend [test_agentcmds.py](../tests/test_agentcmds.py) to exercise the CLI and check all approval steps, a ticked item, a missing item, phase/kind rejection, holds, suspension, stale ownership, and dirty or previously committed changes to the artifact. Verify a successful wait leaves the approval, attachment, card comments and both cursors intact.
2. Recover lost waits in [launcher.py](../kankan/launcher.py). Record HEAD in the pending forward before its first paste and capture approval identity on confirmation. The board acknowledgement can retry independently. Discard the marker at the turn boundaries in the technical specification. At the grace deadline, check eligibility, clean worktree, fresh readiness and competing signals before returning to the existing waiting loop. Keep the existing inactivity rule for other turns, and for a turn with an active partner attempt (`partners.active`) or a pending limit reassignment (`limit_reassign.pending`). Discard the marker in `drop_reassigned_task` and `restart_fresh` as at task end and agent restart. Make the approval/input poll immediately due for these two return-to-wait paths and reuse ordinary prefix refresh. Adjust [forward.py](../kankan/forward.py) to handle renewed work after recovery without mistaking it for terminal input. Add fake-board and fake-screen coverage in [test_launcher_delivery.py](../tests/test_launcher_delivery.py) for forwarding, grace, concurrent replies and approval, acknowledgement failure, audit records, prefix and duplicate prevention. Put negative inactivity cases in [test_limits.py](../tests/test_limits.py), including dirty/unreadable worktrees, clean worktrees with a new commit, screen background activity, an active partner attempt, a pending limit reassignment, and unqualified turns. Cover stale observations, short turns confirmed by command activity, open harness episodes, suspension, signal priority, direct terminal input, background/reminder writes, and approval questions followed by a forwarded answer. Cover restart during the grace and replay with an intervening commit in [test_launcher_resume.py](../tests/test_launcher_resume.py).
3. Update the [analysis](../kankan/skills/kankan-analysis/SKILL.md) and [implementation](../kankan/skills/kankan-implementation/SKILL.md) skills with the three terminal reply paths by replacing the old approval instructions (step 3 of the analysis skill and the `approve_revised_plan` sentence of step 1 of the implementation skill, whose steps the strong-weak feature renumbered; step 2's reassigned-card rule at `approve_revised_plan` keeps working through the same reply paths). Add `wait` to the [workflow protocol](../kankan/skills/kankan-workflow/SKILL.md) and the CLI help. Update the command enumerations (which now include `partner`) and approval wording checks in [test_skill_files.py](../tests/test_skill_files.py), the refusal and releasing-command checks in [test_partners.py](../tests/test_partners.py), [test_skill_texts.py](../tests/test_skill_texts.py) and [test_board_version.py](../tests/test_board_version.py). Update C1 in [Kanban backend requirements](../aispecs/kanban_requirements.md) with the live read of the held card and approval item used for both wait paths. Remove the “(not implemented)” markers from the two feature specifications and increment [VERSION](../kankan/VERSION) in the runtime commit.
As implemented, the recovery lives in its own module, [approvalwait.py](../kankan/approvalwait.py), which the launcher calls from its working step, forward confirmation and pane writes. Its launcher-level tests are in [test_approval_wait.py](../tests/test_approval_wait.py) rather than spread over the delivery, inactivity and resume test files, and [test_acceptance_index.py](../tests/test_acceptance_index.py) traces the F§3 acceptance tests to them. The [user manual](../docs/user-manual.md) describes the recovery next to the inactivity rule.

4. Run the focused agent command, delivery and inactivity tests during development. Run `.venv/bin/mypy` and `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal` for the completed implementation. Follow the implementation workflow for team review and final handoff.

## Affected files

- aiknowledge/workflow.md
- aiplans/approval-wait_plan.md
- aispecs/approval-wait_spec_functional.md
- aispecs/approval-wait_spec_technical.md
- aispecs/kanban_requirements.md
- docs/developer-manual.md
- docs/user-manual.md
- kankan/VERSION
- kankan/agentcmds.py
- kankan/approvalwait.py
- kankan/cli.py
- kankan/forward.py
- kankan/launcher.py
- kankan/messages.py
- kankan/skills/kankan-analysis/SKILL.md
- kankan/skills/kankan-implementation/SKILL.md
- kankan/skills/kankan-workflow/SKILL.md
- kankan/workflow.py
- tests/test_acceptance_index.py
- tests/test_agentcmds.py
- tests/test_approval_wait.py
- tests/test_board_version.py
- tests/test_partners.py
- tests/test_skill_files.py
- tests/test_skill_texts.py
