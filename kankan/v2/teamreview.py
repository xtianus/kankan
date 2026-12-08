"""Prepare detached worktree snapshots and teammate invocations (skills T§9.1)."""

from __future__ import annotations

import os
import shlex
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from kankan import gitutil
from kankan.config import project_lock
from kankan.errors import KankanError, Status
from kankan.v2 import boardsettings, checklists, instances, messages, worktrees
from kankan.v2.adapters import expand, load_adapter

if TYPE_CHECKING:
    from kankan.v2.agentcmds import AgentContext
    from kankan.v2.project import Project

PREFIX = "teamreview-"
WRAPPER = Path(__file__).resolve().parent / "scripts" / "teamreview-run.sh"


@dataclass(frozen=True)
class Teammate:
    type: str
    harness: str
    model: str
    effort: str
    argv: list[str]
    display: str


@dataclass(frozen=True)
class TeamReview:
    cwd: str | None
    skipped: str | None
    timeout_seconds: int
    teammates: list[Teammate]
    notes: list[str]

    def text(self) -> str:
        summary = self.skipped or messages.TEAMREVIEW_READY.format(cwd=self.cwd, seconds=self.timeout_seconds)
        return "\n".join([summary, *(t.display for t in self.teammates), *self.notes])


def _path(project: Project, instance: str) -> Path:
    instances.parse_name(instance)
    return project.paths.worktree_root.resolve() / (PREFIX + instance)


def _registered_here(project: Project, path: Path) -> bool:
    """Verify the checkout still belongs to this repository's registration at this particular path."""
    dotgit = path / ".git"
    if not dotgit.is_file() or dotgit.is_symlink():
        return False
    result = gitutil.run_bytes(project.paths.repo, ["rev-parse", "--resolve-git-dir", str(dotgit)], check=False)
    if result.returncode != 0:
        return False
    admin = Path(os.fsdecode(result.stdout.removesuffix(b"\n"))).resolve()
    if admin.parent != (project.paths.gcd / "worktrees").resolve():
        return False
    try:
        registered = os.fsdecode((admin / "gitdir").read_bytes().removesuffix(b"\n"))
    except OSError:
        return False
    return (admin / registered).resolve() == dotgit


def remove_snapshot(project: Project, instance: str) -> bool:
    """Remove only a registered detached worktree at the snapshot path. Leave any foreign occupant in place."""
    path = _path(project, instance)
    if path.is_symlink() or (path.exists() and not _registered_here(project, path)):
        return False
    if not any(entry.get("worktree") == str(path) and entry.get("detached")
               for entry in worktrees.worktree_list(project.paths.repo)):
        return False
    return gitutil.run(project.paths.repo, ["worktree", "remove", "--force", str(path)], check=False).returncode == 0


def snapshot(project: Project, instance: str) -> Path:
    """Copy the working state at the author's HEAD without writing to that checkout or its index."""
    path = _path(project, instance)
    author = path.parent / instance
    read_only = ["--no-optional-locks", "-c", "core.fsmonitor=false"]
    head = gitutil.out(author, ["rev-parse", "HEAD"])
    diff = gitutil.run_bytes(author, [*read_only, "diff", "--binary", "--no-ext-diff", "--no-textconv",
                                     "--src-prefix=a/", "--dst-prefix=b/", head, "--"]).stdout
    untracked = gitutil.run_bytes(author, [*read_only, "ls-files", "--others", "--exclude-standard", "-z"]).stdout
    remove_snapshot(project, instance)
    if os.path.lexists(path):
        raise KankanError(Status.NEEDS_ACTION, messages.TEAMREVIEW_OCCUPIED.format(path=path))
    gitutil.run(project.paths.repo, ["-c", f"core.hooksPath={os.devnull}", "worktree", "add", "--detach", str(path), head])
    try:
        if diff:
            gitutil.run_bytes(path, ["apply", "--index", "--whitespace=nowarn"], input=diff)
        for name in untracked.split(b"\0"):
            if not name or name.endswith(b"/"):  # ls-files reports nested repositories as directory entries
                continue
            relative = os.fsdecode(name)
            target = path / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(author / relative, target, follow_symlinks=False)
    except OSError as err:
        remove_snapshot(project, instance)
        raise KankanError(Status.INTERNAL_ERROR, messages.TEAMREVIEW_COPY_FAILED.format(error=err)) from err
    except KankanError:
        remove_snapshot(project, instance)
        raise
    return path


def teammates(project: Project, caller_harness: str, prompt_file: Path | None = None, *,
              cwd: Path | None = None, skip_reason: str | None = None) -> TeamReview:
    """Resolve effective settings and local commands, without starting a harness or running a model check."""
    notes: list[str] = []
    available: list[Teammate] = []
    if skip_reason is None:
        for agent_type in boardsettings.teammates(project):
            harness = agent_type.harness
            if harness == caller_harness:
                notes.append(messages.TEAMREVIEW_OWN_HARNESS.format(harness=harness))
                continue
            adapter = load_adapter(project.main_checkout, harness)
            argv = expand(adapter.teamreview, model=agent_type.model, effort=agent_type.effort)
            if not argv:
                notes.append(messages.TEAMREVIEW_NO_COMMAND.format(harness=harness))
                continue
            if shutil.which(argv[0]) is None:
                notes.append(messages.TEAMREVIEW_NOT_INSTALLED.format(harness=harness))
                continue
            if boardsettings.check_status(project, agent_type) == "rejected":
                notes.append(messages.TEAMREVIEW_MODEL_REJECTED.format(harness=harness))
                continue
            if prompt_file is not None:
                argv = ["bash", str(WRAPPER), str(prompt_file.expanduser().resolve()), "--", *argv]
            available.append(Teammate(agent_type.name, harness, agent_type.model, agent_type.effort, argv,
                                      shlex.join(argv)))
    if not available and skip_reason is None:
        skip_reason = messages.TEAMREVIEW_NO_TEAMMATE
    return TeamReview(str(cwd) if cwd is not None else None, skip_reason,
                      project.settings.get("teamreview_timeout_minutes") * 60, available, notes)


def prepare(ctx: AgentContext, prompt_file: Path | None = None) -> TeamReview:
    """Read the held card's current workflow option and prepare the isolated review round."""
    from kankan.v2.agentcmds import locked_card

    project = ctx.project
    with project_lock(project.paths):
        card, _, _ = locked_card(ctx)
        item = messages.TEAMREVIEW_SKIP_OPTION.format(phase=messages.PHASE_NAMES[ctx.phase])
        skip_reason = item if checklists.option(card, item, project.settings) else None
        return teammates(project, ctx.lease.harness, prompt_file, cwd=snapshot(project, ctx.instance),
                         skip_reason=skip_reason)
