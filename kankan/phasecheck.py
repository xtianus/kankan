"""The phase check (branch-check T§1-§5): the project's own command (``phase_check_command``), run by the agent
commands that end a phase, before the card goes on. A refusal is ``needs_action`` and changes nothing on the card.

``agentcmds`` and ``integrate`` import this module inside the functions that use it: it imports both."""

from __future__ import annotations

import os

from kankan import agentcmds, gitutil, integrate, messages, worktrees
from kankan.agentcmds import AgentContext
from kankan.config import project_lock
from kankan.errors import KankanError, Status

TIME_LIMIT = 120  # seconds
OUTPUT_LIMIT = 16000  # characters kept of the command's output: room for a list of more than 150 commits


def command(ctx: AgentContext) -> str:
    """The command to run for this agent command: empty without the setting and for a rerun, whose first run already
    moved the card."""
    return "" if ctx.rerun else str(ctx.project.settings.get("phase_check_command") or "").strip()


def _require_branch(ctx: AgentContext) -> None:
    branch, current = ctx.record.branch or "", worktrees.current_branch(ctx.worktree)
    if not branch or current != branch:
        raise KankanError(Status.NEEDS_ACTION, messages.AGENT_NOT_ON_BRANCH.format(
            current=f"`{current}`" if current else "a detached HEAD", branch=branch))


def run(ctx: AgentContext) -> None:
    """Run the check on the committed tip of the card branch, which must be checked out and clean before and after
    (T§3). The caller does not hold the project lock, and repeats its own checks under it afterwards."""
    text = command(ctx)
    if not text:
        return
    with project_lock(ctx.project.paths):
        agentcmds.locked_card(ctx)
    _require_branch(ctx)
    agentcmds.require_clean(ctx.worktree)
    head = gitutil.out(ctx.worktree, ["rev-parse", "HEAD"]).strip()
    agentcmds.record_activity(ctx)
    env = {**os.environ, "KANKAN_PHASE": ctx.phase, "KANKAN_INTEGRATION_BRANCH": integrate.integration_branch(ctx),
           "KANKAN_MAIN_CHECKOUT": str(ctx.project.main_checkout)}
    ok, timed_out, code, output = integrate.run_command(text, ctx.worktree, TIME_LIMIT, OUTPUT_LIMIT, env)
    ctx.log("phase_check", phase=ctx.phase, ok=ok, timed_out=timed_out, exit_code=code)
    if not ok:
        how = messages.PHASE_CHECK_TIMED_OUT.format(seconds=TIME_LIMIT) if timed_out \
            else messages.PHASE_CHECK_EXIT.format(code=code)
        raise KankanError(Status.NEEDS_ACTION, messages.PHASE_CHECK_REFUSED.format(
            phase=ctx.phase, how=how, output=output.strip() or messages.PHASE_CHECK_NO_OUTPUT,
            next=messages.PHASE_CHECK_NEXT[ctx.phase]),
            {"phase_check": {"phase": ctx.phase, "exit_code": code, "timed_out": timed_out}, "output_tail": output})
    branch = ctx.record.branch
    if worktrees.current_branch(ctx.worktree) != branch or gitutil.rev(ctx.worktree, "HEAD") != head:
        raise KankanError(Status.NEEDS_ACTION, messages.PHASE_CHECK_MOVED.format(branch=branch, head=head))
    agentcmds.require_clean(ctx.worktree)
