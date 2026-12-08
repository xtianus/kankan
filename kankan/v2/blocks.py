"""``kankan block`` (workflow technical §13.1), the version 0.2 copy of the block part of ``kankan.integrate``.

Without a merge in progress the card goes to the bottom of `Blocked` from a clean, detached worktree. With a merge in
progress (``MERGE_HEAD``) the unfinished merge is moved to the worktree ``<worktree_root>/blocked-<shortLink>`` by the
block journal (``BLOCK_STEPS``), under the instance's block lock (an outer lock, workflow T§3.4): each step is recorded
in the instance state's ``block_journal`` when it is done, so a crash resumes at the step it stopped, through the
agent's repeated ``kankan block`` or the launcher's ``resume_block`` at its start. The snapshot of the merge is kept in
``<gcd>/kankan/instances/<instance>.block/`` until the card is blocked.

The abort step discards the merge with ``git reset --hard`` and ``git clean -fd`` (the snapshot holds every change)
rather than ``git merge --abort``: it is idempotent when resumed and leaves no untracked file in the worktree."""

from __future__ import annotations

import contextlib
import hashlib
import os
import shutil
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterator, Optional

from kankan import faults, gitutil
from kankan.boardreader import LIVE
from kankan.config import Paths, file_lock, project_lock
from kankan.errors import KankanError, Status
from kankan.gitutil import PathLike
from kankan.refstore import card_ref
from kankan.v2 import agentcmds, cards, instancestate, messages, worktrees
from kankan.v2.cards import Record
from kankan.v2.config import LIST_NAMES
from kankan.v2.instances import Lease
from kankan.v2.instancestate import InstanceState

if TYPE_CHECKING:
    from kankan.v2.agentcmds import AgentContext
    from kankan.v2.project import Project

BLOCK_STEPS = ("snapshot", "abort", "blocked_wt", "restore", "transition")
BLOCK_LOCK_TIMEOUT = 30


def blocked_worktree(paths: Paths, short: str) -> Path:
    """The worktree of a card's blocked merge, ``<worktree_root>/blocked-<shortLink>`` (workflow T§3.1)."""
    return paths.worktree_root / f"blocked-{short}"


def _snapshot_dir(paths: Paths, instance: str) -> Path:
    return instancestate.instances_dir(paths) / f"{instance}.block"


def conflicts(worktree: PathLike) -> list[str]:
    """The files still in conflict (``git diff --name-only --diff-filter=U``)."""
    out = gitutil.out(worktree, ["diff", "--name-only", "--diff-filter=U", "-z"])
    return [path for path in out.split("\0") if path]


@contextlib.contextmanager
def _block_lock(paths: Paths, instance: str) -> Iterator[None]:
    """One block journal run per instance at a time: a concurrent run could delete the only snapshot."""
    try:
        lock = file_lock(instancestate.instances_dir(paths) / f"{instance}.block.lock", timeout=BLOCK_LOCK_TIMEOUT,
                         what="block lock")
        lock.__enter__()
    except KankanError as err:
        raise KankanError(Status.NEEDS_ACTION, messages.BLOCK_BUSY, {"detail": err.message}) from err
    try:
        yield
    finally:
        lock.__exit__(None, None, None)


# ---------------------------------------------------------------------- the command

def block(ctx: AgentContext, reason: str, key: str) -> dict[str, Any]:
    """``kankan block "<reason>"`` in implementation, review or integration: with a merge in progress, or with a
    journal an earlier run left, the block journal; otherwise a clean worktree, detached, and the card to `Blocked`."""
    project = ctx.project
    with _block_lock(project.paths, ctx.instance):
        journal = ctx.state().block_journal
        if journal is not None and journal.get("task_id") != ctx.task["id"]:
            run_journal(project, ctx.lease, None)  # an earlier task's block, finished first
            journal = None
        if journal is None and worktrees.merge_in_progress(ctx.worktree):
            with project_lock(project.paths):
                # `HOLD`, the list and the lease checked before the worktree is touched: a refusal leaves the merge
                # where it is and no journal
                agentcmds.locked_card(ctx)
            journal = {"card": ctx.card_id, "short": ctx.short, "branch": ctx.record.branch, "reason": reason,
                       "phase": ctx.phase, "key": key, "task_id": ctx.task["id"], "done": []}

            def put(state: InstanceState) -> None:
                state.block_journal = journal
            instancestate.update_state(project.paths, ctx.instance, put)
        if journal is not None:
            result = run_journal(project, ctx.lease, ctx)
        else:
            result = _block_clean(ctx, reason, key)
    ctx.log("blocked", merge=bool(journal))
    agentcmds.signal(ctx, "done")
    return result


def _first_block_comment(project: Project, card_id: str) -> Optional[str]:
    """The block comment ID a first run's confirmation recorded (``cards._complete``) on the card's current record, so
    a rerun's record is the first run's and is recognized; None otherwise (the confirmation records it)."""
    current = project.refs.read(card_ref(card_id))
    if current is None:
        return None
    try:
        found = (Record.from_blob(current.meta).block or {}).get("comment")
    except KankanError:
        return None
    return str(found) if found else None


def _blocked(record: Record, comment: Optional[str], merge: bool, phase: str) -> Record:
    return record.evolve(stage="blocked", claim_order=None, claim_assignment=None, cause="blocked",
                         block={"comment": comment, "merge": merge, "phase": phase}, **agentcmds.HOLDER_FIELDS)


def _block_clean(ctx: AgentContext, reason: str, key: str) -> dict[str, Any]:
    """A block without a merge in progress: the comment names the phase and how to overrule; the transition's
    confirmation records its ID in ``block.comment`` (null until then, after a crash before it, until convergence
    completes the transition)."""
    agentcmds.require_clean(ctx.worktree)
    project = ctx.project
    phase = ctx.phase
    with project_lock(project.paths):
        fresh, value, record = agentcmds.locked_card(ctx)
        overrule = messages.BLOCK_OVERRULE.format(list=LIST_NAMES[phase])
        text = messages.BLOCKED_PHASE.format(instance=ctx.instance, phase=messages.PHASE_NAMES[phase], reason=reason,
                                             overrule=overrule)
        first = _first_block_comment(project, ctx.card_id) if ctx.rerun else None
        agentcmds._remember(ctx, key, value)
        cards.transition(project, ctx.lease.actor(), fresh, value, _blocked(record, first, False, phase),
                         agentcmds.fit(agentcmds._with_mention(project, ctx.card_id, text)), "block")
    return {"card": ctx.card_id, "stage": "blocked", "merge": False, "blocked_worktree": None, "conflicts": []}


def resume_block(project: Project, lease: Lease) -> Optional[dict[str, Any]]:
    """Finish an interrupted ``block`` with a merge (the launcher, at its start, before it resumes a held card):
    None when the instance has no journal."""
    with _block_lock(project.paths, lease.instance):
        if instancestate.load_state(project.paths, lease.instance).block_journal is None:
            return None
        return run_journal(project, lease, None)


# ---------------------------------------------------------------------- the journal

def _mark(paths: Paths, instance: str, step: str, **extra: Any) -> dict[str, Any]:
    def mark(state: InstanceState) -> dict[str, Any]:
        journal = state.block_journal
        if journal is None:  # the journal is written before its first step
            raise KankanError(Status.INTERNAL_ERROR, messages.BLOCK_NO_JOURNAL)
        if step not in journal["done"]:
            journal["done"].append(step)
        journal.update(extra)
        return dict(journal)
    return instancestate.update_state(paths, instance, mark)


def run_journal(project: Project, lease: Lease, ctx: Optional[AgentContext]) -> dict[str, Any]:
    """Run the steps of the instance's block journal that are not done yet (``ctx``: the agent command's binding, or
    None for the launcher), then forget the journal and the snapshot."""
    paths = project.paths
    instance = lease.instance
    journal = instancestate.load_state(paths, instance).block_journal
    if journal is None:  # callers run it only for a saved journal
        raise KankanError(Status.INTERNAL_ERROR, messages.BLOCK_NO_JOURNAL)
    worktree = paths.worktree_root / instance
    snap = _snapshot_dir(paths, instance)
    blocked = blocked_worktree(paths, journal["short"])
    if "snapshot" not in journal["done"]:
        journal = _take_snapshot(paths, instance, worktree, snap)
    if "abort" not in journal["done"]:
        # the snapshot holds every change: discard the merge and the files (reset also ends the merge), then detach
        gitutil.run(worktree, ["reset", "-q", "--hard", "HEAD"])
        gitutil.run(worktree, ["clean", "-fdq"])
        if worktrees.current_branch(worktree) is not None:
            worktrees.detach(worktree)
        faults.point("block_abort")
        journal = _mark(paths, instance, "abort")
    if "blocked_wt" not in journal["done"]:
        if not (blocked / ".git").exists():
            gitutil.run(paths.repo, ["worktree", "prune"])
            blocked.parent.mkdir(parents=True, exist_ok=True)
            gitutil.run(paths.repo, ["worktree", "add", "-q", str(blocked), journal["branch"]])
        if not worktrees.merge_in_progress(blocked):
            gitutil.run(blocked, ["merge", "--no-commit", "--no-ff", journal["merge_head"]], check=False)
        faults.point("block_blocked_wt")
        journal = _mark(paths, instance, "blocked_wt")
    if "restore" not in journal["done"]:
        _restore(blocked, snap, journal)
        faults.point("block_restore")
        journal = _mark(paths, instance, "restore")
    if "transition" not in journal["done"]:
        try:
            _transition(project, lease, journal, ctx)
        except KankanError as err:
            if _still_held(project, instance, journal):
                raise  # `HOLD`, or a lease lost to a new session of this instance (whose launcher resumes it)
            _drop(project, instance, journal, snap, blocked, err)
            if ctx is None:
                return {"card": journal["card"], "dropped": True, "blocked_worktree": str(blocked)}
            raise KankanError(err.status, messages.BLOCK_DROPPED.format(error=err.message, path=blocked,
                                                                        short=journal["short"]),
                              {"blocked_worktree": str(blocked)}) from err
        faults.point("block_transition")
        journal = _mark(paths, instance, "transition")
    if snap.exists():
        shutil.rmtree(snap)
    instancestate.update_state(paths, instance, lambda state: setattr(state, "block_journal", None))
    project.log("blocked_merge", instance=instance, card=journal["card"], worktree=str(blocked))
    return {"card": journal["card"], "stage": "blocked", "merge": True, "blocked_worktree": str(blocked),
            "conflicts": list(journal.get("conflicts") or [])}


def _still_held(project: Project, instance: str, journal: dict[str, Any]) -> bool:
    """Whether the journal's card is still held by the instance (by any of its sessions) or its transition was
    written (``expect``), so the journal can still finish."""
    if journal.get("expect"):
        return True
    current = project.refs.read(card_ref(journal["card"]))
    if current is None:
        return False
    try:
        return Record.from_blob(current.meta).holder == instance
    except KankanError:
        return False


def _drop(project: Project, instance: str, journal: dict[str, Any], snap: Path, blocked: Path,
          err: KankanError) -> None:
    """Review r1: a card no longer held when the journal reaches its transition (the user moved it, convergence
    released it): the unfinished merge stays in the blocked worktree, already restored and checked, where the user
    finishes it with `kankan resolve`; the journal and the snapshot are forgotten so later blocks work."""
    if snap.exists():
        shutil.rmtree(snap)
    instancestate.update_state(project.paths, instance, lambda state: setattr(state, "block_journal", None))
    project.log("block_journal_dropped", instance=instance, card=journal["card"], worktree=str(blocked),
                error=err.message)


def _take_snapshot(paths: Paths, instance: str, worktree: Path, snap: Path) -> dict[str, Any]:
    """Step 1: ``MERGE_HEAD``, the conflicting and deleted files, a copy of the index and of every modified, added
    and untracked file (ignored files excluded), and the worktree's digest."""
    if snap.exists():
        shutil.rmtree(snap)
    (snap / "files").mkdir(parents=True)
    head = gitutil.rev(worktree, "HEAD")
    merge_head = gitutil.rev(worktree, "MERGE_HEAD")
    for name in ("MERGE_MSG", "MERGE_MODE"):
        source = _git_path(worktree, name)
        if source.exists():
            shutil.copy2(source, snap / name)
    shutil.copy2(_git_path(worktree, "index"), snap / "index")
    deleted, files = [], _status_entries(worktree)
    for path in files:
        full = worktree / path
        if full.is_symlink() or full.exists():
            if full.is_dir() and not full.is_symlink():
                continue
            _copy(full, snap / "files" / path)
        else:
            deleted.append(path)
    found = conflicts(worktree)
    faults.point("block_snapshot")
    return _mark(paths, instance, "snapshot", head=head, merge_head=merge_head, files=files, deleted=deleted,
                 digest=worktree_digest(worktree), conflicts=found)


def _restore(blocked: Path, snap: Path, journal: dict[str, Any]) -> None:
    """Step 4: the snapshot's index, merge files and files put back in the blocked worktree, the deleted files
    removed, the index refreshed; the digest must equal the snapshot's (``needs_reconciliation`` otherwise, the
    snapshot kept)."""
    shutil.copy2(snap / "index", _git_path(blocked, "index"))
    for name in ("MERGE_MSG", "MERGE_MODE"):
        if (snap / name).exists():
            shutil.copy2(snap / name, _git_path(blocked, name))
    for path in journal["files"]:
        source = snap / "files" / path
        if source.is_symlink() or source.exists():
            _copy(source, blocked / path)
    for path in journal["deleted"]:
        target = blocked / path
        if target.is_symlink() or target.is_file():
            target.unlink()
    gitutil.run(blocked, ["update-index", "-q", "--refresh"], check=False)
    if worktree_digest(blocked) != journal["digest"]:
        raise KankanError(Status.NEEDS_RECONCILIATION, messages.BLOCK_RESTORE_DIFFERS.format(
            blocked=blocked, snapshot=snap), {"blocked": str(blocked), "snapshot": str(snap)})


def _transition(project: Project, lease: Lease, journal: dict[str, Any], ctx: Optional[AgentContext]) -> None:
    """Step 5: the card to the bottom of `Blocked` with the comment of a blocked merge. The record is read again under
    the project lock: an agent command's binding (``ctx``), or for the launcher the record its instance holds
    (``occupy`` rewrote its session) or, once the transition was written, the record it started from (``expect`` in
    the journal), so ``cards.transition`` recognizes its own change."""
    card_id = journal["card"]
    short = journal["short"]
    phase = journal["phase"]
    text = messages.BLOCKED_MERGE.format(instance=lease.instance, phase=messages.PHASE_NAMES[phase],
                                         reason=journal["reason"], files=", ".join(journal.get("conflicts") or [])
                                         or messages.BLOCKED_NO_FILES, short=short)
    with project_lock(project.paths):
        if ctx is not None:
            fresh, value, record = agentcmds.locked_card(ctx)
            agentcmds._remember(ctx, journal["key"], value)
            rerun = ctx.rerun
        else:
            current = project.refs.read(card_ref(card_id))
            if current is None:
                raise KankanError(Status.INELIGIBLE, messages.AGENT_CARD_LEFT.format(short=short, list="Blocked"))
            held = Record.from_blob(current.meta)
            rerun = not (held.holder == lease.instance and held.held == "active")
            if rerun and journal.get("expect"):
                value = project.refs.read_blob(str(journal["expect"]))
            elif rerun:
                raise KankanError(Status.INELIGIBLE, messages.BLOCK_NOT_HELD.format(short=short))
            else:
                value = current
            record = Record.from_blob(value.meta)
            fresh_card = project.board.card(card_id, LIVE)
            if fresh_card is None:
                raise KankanError(Status.INELIGIBLE, messages.AGENT_CARD_LEFT.format(short=short, list="Blocked"))
            fresh = fresh_card
        instancestate.update_state(project.paths, lease.instance, _expect(value.oid))
        first = _first_block_comment(project, card_id) if rerun else None
        comment = agentcmds.fit(agentcmds._with_mention(project, card_id, text))
        cards.transition(project, lease.actor(), fresh, value, _blocked(record, first, True, phase), comment, "block")


def _expect(oid: str) -> Any:
    """Record in the journal the record the transition starts from (before its transaction)."""
    def put(state: InstanceState) -> None:
        if state.block_journal is not None:
            state.block_journal["expect"] = oid
    return put


# ---------------------------------------------------------------------- files

def _git_path(worktree: PathLike, name: str) -> Path:
    path = Path(gitutil.out(worktree, ["rev-parse", "--git-path", name]))
    return path if path.is_absolute() else Path(worktree) / path


def _status_entries(worktree: PathLike) -> list[str]:
    raw = gitutil.run(worktree, ["status", "--porcelain=v1", "-z", "--untracked-files=all"]).stdout
    parts = raw.split("\0")
    paths, index = [], 0
    while index < len(parts):
        entry = parts[index]
        index += 1
        if not entry:
            continue
        paths.append(entry[3:])
        if entry[0] in "RC":
            paths.append(parts[index])
            index += 1
    return sorted(set(paths))


def _untracked(worktree: PathLike) -> list[str]:
    out = gitutil.run(worktree, ["ls-files", "--others", "--exclude-standard", "-z"]).stdout
    return sorted(path for path in out.split("\0") if path)


def worktree_digest(worktree: PathLike) -> str:
    """Digest of the whole uncommitted state: status, unstaged and staged diffs, untracked contents."""
    digest = hashlib.sha256()
    for args in (["status", "--porcelain=v2", "-z", "--untracked-files=all"], ["diff", "--binary"],
                 ["diff", "--cached", "--binary"]):
        digest.update(subprocess.run(["git", "-C", str(worktree), *args], capture_output=True).stdout)
        digest.update(b"\0\0")
    for path in _untracked(worktree):
        full = Path(worktree) / path
        digest.update(path.encode() + b"\0")
        digest.update(os.readlink(full).encode() if full.is_symlink() else full.read_bytes())
        digest.update(str(os.lstat(full).st_mode & 0o111).encode())
    return digest.hexdigest()


def _copy(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_symlink() or target.exists():
        if target.is_dir() and not target.is_symlink():
            shutil.rmtree(target)
        else:
            target.unlink()
    if source.is_symlink():
        os.symlink(os.readlink(source), target)
    else:
        shutil.copy2(source, target)
