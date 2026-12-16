"""An instance's dirty worktree while it holds no card (agents technical §5.9, workflow technical §19.3): an instance
problem, not a card's. The idle launcher checks its worktree at each idle poll and before it accepts an assignment;
uncommitted changes (``worktrees.dirty_files``) open an episode ``worktree_blocked = {since, files}`` in the instance
state, logged and posted as alert A8 once per episode; the instance takes no card meanwhile (the dispatcher skips it as
it skips a blocked screen, while it still counts against the maximum), and the episode ends by itself once the
worktree is clean. The leftovers of a question card's checkout (``question_checkout``, workflow T§11.2) are no
block: the next activation discards them. The dispatcher's removal of an instance keeps a dirty worktree and reports
it the same way."""

from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from kankan import clock
from kankan.errors import KankanError
from kankan import alerts, instancestate, messages, worktrees

if TYPE_CHECKING:
    from kankan.project import Project

FILES_SHOWN = 20


UNREADABLE = "(Git cannot read the worktree)"
HANDOVER = "(a reassignment handover is pending)"


def disposable_question(project: Project, name: str) -> bool:
    """Only a registered, detached question checkout can be discarded."""
    worktree = project.paths.worktree_root / name
    return instancestate.load_state(project.paths, name).question_checkout \
        and worktrees.registered_linked(project.paths.repo, worktree) and worktrees.detached(worktree)


def dirty(project: Project, name: str) -> list[str]:
    """The uncommitted files of the instance's worktree that make it blocked: none without a worktree or for a
    question checkout's leftovers; a worktree Git cannot read counts as dirty (fail closed: never removed, no card
    taken)."""
    worktree = project.paths.worktree_root / name
    if not worktree.exists() and not worktree.is_symlink():
        return []
    from kankan import limit_reassign
    if limit_reassign.instance_pending(project, name):  # limit-reassign T§4: its owner completes it first
        return [HANDOVER]
    try:
        if not worktrees.registered_linked(project.paths.repo, worktree):
            return [UNREADABLE]
        if disposable_question(project, name):
            return []
        return worktrees.dirty_files(worktree)
    except KankanError:
        return [UNREADABLE]


def files_text(files: list[str]) -> str:
    shown = ", ".join(name if name in (UNREADABLE, HANDOVER) else f"`{name}`" for name in files[:FILES_SHOWN])
    return shown + (f" and {len(files) - FILES_SHOWN} more" if len(files) > FILES_SHOWN else "")


def check(project: Project, name: str, files: Optional[list[str]] = None, *, removing: bool = False) -> bool:
    """Open or end the instance's episode from its worktree (``files``, read now when None): True while blocked. A new
    episode is logged and posted as A8 (``removing``: the dispatcher kept the worktree instead of removing the
    instance, and says so); its end is logged."""
    found = dirty(project, name) if files is None else files

    def change(state: instancestate.InstanceState) -> tuple[bool, bool]:
        previous = state.worktree_blocked
        if not found:
            state.worktree_blocked = None
            return previous is not None, False
        if previous is None:
            state.worktree_blocked = {"since": clock.iso(clock.now()), "files": found[:FILES_SHOWN]}
            return False, True
        return False, False
    ended, began = instancestate.update_state(project.paths, name, change)
    if ended:
        project.log("worktree_clean", instance=name)
    if began:
        worktree = project.paths.worktree_root / name
        project.log("worktree_blocked", instance=name, worktree=str(worktree), files=found[:FILES_SHOWN])
        text = messages.WORKTREE_KEPT if removing else messages.WORKTREE_ALERT
        alerts.post(project, "worktree_dirty", text.format(path=worktree, files=files_text(found)), instance=name)
    return bool(found)


__all__ = ["check", "dirty", "files_text"]
