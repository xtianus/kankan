"""Branches and worktrees (workflow technical §17, §11.2, §11.5).

Nothing here reads the project configuration: the branch names (the card's integration branch, the default integration
branch, the user branch) and the paths come from the caller."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any, List, Optional, Tuple

from kankan import clock, gitutil
from kankan.errors import KankanError, Status
from kankan.gitutil import PathLike
from kankan.refstore import validate_short_link


def branch_name(short: str, year: Optional[int] = None) -> str:
    year = clock.now().year if year is None else year
    return f"{year % 100:02d}kankan-{validate_short_link(short)}"


CARD_BRANCH = re.compile(r"^\d\dkankan-[A-Za-z0-9]{8}$")


def reserved_branch(name: str, *, default: str, user: str) -> bool:
    """Names an ``integration:`` label may not take (workflow T§15.3): the default integration branch, the user branch
    and the card branches."""
    return name in (default, user) or bool(CARD_BRANCH.match(name))


def find_branches(repo: PathLike, short: str) -> List[str]:
    pattern = f"refs/heads/??kankan-{validate_short_link(short)}"
    out = gitutil.out(repo, ["for-each-ref", "--format=%(refname:short)", pattern])
    return sorted(line for line in out.splitlines() if line)


def prepare_branch(repo: PathLike, short: str, base: str, year: Optional[int] = None) -> str:
    """Reuse the single ``??kankan-<short>`` branch, or create one at ``base``, the tip of the card's integration
    branch (a branch name or a commit)."""
    found = find_branches(repo, short)
    if len(found) > 1:
        raise KankanError(Status.NEEDS_RECONCILIATION, f"more than one branch for card {short}: {', '.join(found)}",
                          {"branches": found})
    if found:
        return found[0]
    name = branch_name(short, year)
    gitutil.run(repo, ["branch", name, base])
    return name


def current_branch(worktree: PathLike) -> Optional[str]:
    proc = gitutil.run(worktree, ["symbolic-ref", "-q", "--short", "HEAD"], check=False)
    return proc.stdout.strip() or None if proc.returncode == 0 else None


def checkout(worktree: PathLike, branch: str) -> None:
    if current_branch(worktree) == branch:
        return
    gitutil.run(worktree, ["checkout", "-q", branch])


def dirty_files(worktree: PathLike, untracked: str = "normal") -> List[str]:
    """Modified tracked files and untracked files not ignored (§11 "clean worktree"); only tracked ones with
    ``untracked="no"``."""
    raw = gitutil.run(worktree, ["status", "--porcelain=v1", "-z", f"--untracked-files={untracked}"]).stdout
    result = []
    entries = raw.split("\0")
    index = 0
    while index < len(entries):
        entry = entries[index]
        index += 1
        if not entry:
            continue
        status, path = entry[:2], entry[3:]
        result.append(path)
        if status[0] in "RC":
            index += 1  # skip the rename source
    return result


def detach(worktree: PathLike, timeout: Optional[float] = None) -> None:
    with gitutil.uninterrupted():
        gitutil.run(worktree, ["checkout", "-q", "--detach"], timeout=timeout)


def worktree_list(repo: PathLike) -> list[dict[str, Any]]:
    current: dict[str, Any]
    result, current = [], {}
    for line in gitutil.out(repo, ["worktree", "list", "--porcelain"]).splitlines() + [""]:
        if not line:
            if current:
                result.append(current)
            current = {}
            continue
        key, _, value = line.partition(" ")
        current[key] = value or True
    return result


def registered_linked(repo: PathLike, path: Path) -> bool:
    """Verify both ends of a linked worktree's registration, without following a symlink at the worktree path."""
    gitfile = path.parent.resolve() / path.name / ".git"
    if path.is_symlink() or gitfile.is_symlink() or not gitfile.is_file():
        return False
    gitdir = gitutil.run(repo, ["rev-parse", "--resolve-git-dir", str(gitfile)], check=False)
    if gitdir.returncode:
        return False
    admin = Path(gitdir.stdout.strip()).resolve()
    common = Path(gitutil.out(repo, ["rev-parse", "--path-format=absolute", "--git-common-dir"])).resolve()
    if admin.parent != common / "worktrees":
        return False
    try:
        registered = Path((admin / "gitdir").read_text().strip())
    except (OSError, ValueError):
        return False
    if registered.is_absolute():
        return registered == gitfile
    return (admin / registered).resolve() == gitfile


def detached(worktree: PathLike) -> bool:
    """Git's exit status 1 from symbolic-ref means a detached HEAD."""
    return gitutil.run(worktree, ["symbolic-ref", "-q", "HEAD"], check=False).returncode == 1


def where_checked_out(repo: PathLike, branch: str) -> Optional[Path]:
    for entry in worktree_list(repo):
        if entry.get("branch") == f"refs/heads/{branch}":
            return Path(entry["worktree"])
    return None


def merge_in_progress(worktree: PathLike) -> bool:
    return gitutil.rev(worktree, "MERGE_HEAD") is not None


def branch_checked_out(repo: PathLike, branch: str) -> List[Path]:
    """Every worktree that has ``branch`` checked out (``init`` and ``doctor`` report the default integration branch
    and the owned branches, workflow T§16)."""
    return [Path(e["worktree"]) for e in worktree_list(repo) if e.get("branch") == f"refs/heads/{branch}"]


def commits_ahead(repo: PathLike, branch: str, base: str) -> int:
    """The commits of ``branch`` that ``base`` (the card's integration branch) does not have."""
    return int(gitutil.out(repo, ["rev-list", "--count", f"{base}..{branch}"]))


def remove_if_clean(repo: PathLike, worktree: Path) -> bool:
    """Remove a worktree when it exists and has no uncommitted changes; True when it was removed."""
    if (worktree / ".git").exists() and not dirty_files(worktree):
        gitutil.run(repo, ["worktree", "remove", str(worktree)])
        return True
    return False


def reflog_subjects(worktree: PathLike) -> List[str]:
    """The subjects of the worktree's own ``HEAD`` reflog, newest first (empty when it has none), e.g.
    ``commit (amend): …``. An entry may have an empty subject (the one of ``git worktree add``)."""
    proc = gitutil.run(worktree, ["reflog", "show", "--format=>%gs", "HEAD"], check=False)
    return [line[1:] for line in proc.stdout.splitlines() if line.startswith(">")] if proc.returncode == 0 else []


def reflog_length(worktree: PathLike) -> int:
    """The number of entries in the worktree's own ``HEAD`` reflog (0 when it has none)."""
    return len(reflog_subjects(worktree))


def reset_detached(worktree: PathLike, commit: str, timeout: Optional[float] = None) -> Tuple[str, int]:
    """Discard everything in a worktree that holds no user work (the question checkout of workflow T§11.2): reset
    tracked files, remove untracked and ignored files, and detach ``HEAD`` at ``commit``. Returns the commit and the
    length of the ``HEAD`` reflog afterwards. Under a ``gitutil.deadline`` each write starts only before it, and
    ``timeout`` bounds each one (limit-reassign T§2)."""
    for args in (["reset", "-q", "--hard"], ["clean", "-q", "-ffdx"],  # -ff: also nested repositories
                 ["checkout", "-q", "--detach", commit]):
        with gitutil.uninterrupted():
            gitutil.run(worktree, args, timeout=timeout)
    return gitutil.out(worktree, ["rev-parse", "HEAD"]), reflog_length(worktree)


# ---------------------------------------------------------------------- the handover of a reassigned card (limit-reassign T§3)

HANDOFF_TIMEOUT = 120.0  # seconds for one Git command of the handover
REASSIGN_TRAILER = "Kankan-Reassign"
RESTORE_TRAILER = "Kankan-Reassign-Restore"
KANKAN_IDENT = {"GIT_AUTHOR_NAME": "kankan", "GIT_AUTHOR_EMAIL": "kankan@localhost",
                "GIT_COMMITTER_NAME": "kankan", "GIT_COMMITTER_EMAIL": "kankan@localhost"}
# Git operations a handover cannot take over: their state files in the worktree's private git directory
_UNSUPPORTED = (("rebase-merge", "rebase"), ("rebase-apply", "rebase"), ("CHERRY_PICK_HEAD", "cherry-pick"),
                ("REVERT_HEAD", "revert"), ("BISECT_LOG", "bisect"), ("sequencer", "sequencer"))


def git_dir(worktree: PathLike) -> Path:
    """The worktree's private git directory."""
    return Path(gitutil.out(worktree, ["rev-parse", "--absolute-git-dir"], timeout=HANDOFF_TIMEOUT))


def _common_dir(worktree: PathLike) -> Path:
    return Path(gitutil.out(worktree, ["rev-parse", "--path-format=absolute", "--git-common-dir"],
                            timeout=HANDOFF_TIMEOUT))


def handoff_obstacle(repo: PathLike, worktree: Path, branch: Optional[str], tip: Optional[str]) -> Optional[str]:
    """Why kankan cannot hand over ``worktree`` now, or None: it must be a registered linked worktree with ``branch``
    checked out at ``tip`` (detached when ``branch`` is None), without a Git operation other than a merge in progress
    and without a Git lock file (an index, ``HEAD`` or branch lock: another writer is at work)."""
    if not registered_linked(repo, worktree):
        return f"{worktree} is not a registered worktree"
    if branch is not None and current_branch(worktree) != branch:
        return f"{worktree} does not have {branch} checked out"
    if branch is None and not detached(worktree):
        return f"{worktree} is not detached"
    if tip is not None and gitutil.rev(worktree, "HEAD") != tip:
        return f"{worktree} is not at {tip[:12]}"
    return operation_obstacle(worktree, branch, merge_ok=True)


def operation_obstacle(worktree: PathLike, branch: Optional[str], *, merge_ok: bool) -> Optional[str]:
    """A Git operation in progress in ``worktree`` that a handover cannot take over (a merge too, unless
    ``merge_ok``), or a Git lock file (an index, ``HEAD`` or ``branch`` lock: another writer is at work); None
    otherwise."""
    private = git_dir(worktree)
    unsupported = _UNSUPPORTED if merge_ok else (("MERGE_HEAD", "merge"), *_UNSUPPORTED)
    for name, what in unsupported:
        if (private / name).exists():
            return f"a {what} is in progress in {worktree}"
    locks = [private / "index.lock", private / "HEAD.lock", private / "ORIG_HEAD.lock"]  # a reset writes ORIG_HEAD
    if branch is not None:
        locks.append(_common_dir(worktree) / "refs" / "heads" / f"{branch}.lock")
    for lock in locks:
        if lock.exists():
            return f"{lock} exists: another Git command is writing"
    return None


def expect_no_operation(worktree: PathLike, branch: Optional[str], *, merge_ok: bool = False) -> None:
    """Before a replayed Git mutation of the handover: a Git operation started since the acceptance (a cherry-pick,
    a rebase, a new merge) or a lock file is never reset away; its files, index and metadata stay, for
    reconciliation (limit-reassign T§3)."""
    reason = operation_obstacle(worktree, branch, merge_ok=merge_ok)
    if reason is not None:
        raise KankanError(Status.NEEDS_RECONCILIATION, f"{reason}: left for reconciliation")


def _on_branch(worktree: PathLike, branch: str) -> None:
    """The worktree still has ``branch`` checked out: another branch at the same commit is never touched."""
    found = current_branch(worktree)
    if found != branch:
        raise KankanError(Status.NEEDS_RECONCILIATION,
                          f"{worktree} has {found or 'a detached HEAD'} checked out instead of {branch}: "
                          "left for reconciliation")


def expect_checkout(worktree: PathLike, branch: str, head: str) -> None:
    """The worktree has ``branch`` checked out, and the branch and ``HEAD`` are still at ``head`` (a replay never
    overwrites newer work nor touches another checkout), with no Git operation or lock file there since the
    acceptance."""
    _on_branch(worktree, branch)
    expect_no_operation(worktree, branch)
    found = gitutil.rev(worktree, f"refs/heads/{branch}")
    if found != head or gitutil.rev(worktree, "HEAD") != head:
        raise KankanError(Status.NEEDS_RECONCILIATION,
                          f"{branch} moved to {(found or '?')[:12]} instead of {head[:12]}: left for reconciliation")


def recovery_identity(worktree: Path) -> tuple[str, str]:
    """Return the private Git directory and index digest for a journaled recovery move."""
    private = git_dir(worktree)
    index = private / "index"
    digest = hashlib.sha256(index.read_bytes()).hexdigest() if index.exists() else "absent"
    return str(private.resolve()), digest


def preserve_checkout(repo: PathLike, source: Path, destination: Path, branch: Optional[str],
                      tip: str, identity: tuple[str, str]) -> None:
    """Move a verified linked checkout to recovery, preserving files, index and merge state.

    The caller journals both paths, branch, tip and recovery_identity before calling and
    prevents other processes from writing the checkout. A replay accepts a completed move
    only when its private Git directory and index match the journal.
    """
    if source.exists() and destination.exists():
        raise KankanError(Status.NEEDS_RECONCILIATION, "both recovery worktree paths exist")
    target = source if source.exists() else destination
    if not registered_linked(repo, target) or recovery_identity(target) != identity:
        raise KankanError(Status.NEEDS_RECONCILIATION, f"recovery checkout identity changed: {target}")
    current = current_branch(target)
    if current not in (branch, None) or gitutil.rev(target, "HEAD") != tip:
        raise KankanError(Status.NEEDS_RECONCILIATION, f"recovery checkout changed: {target}")
    if branch is not None and gitutil.rev(repo, f"refs/heads/{branch}") != tip:
        raise KankanError(Status.NEEDS_RECONCILIATION, f"recovery branch changed: {branch}")
    expect_no_operation(target, current, merge_ok=True)
    if target == source:
        if current != branch:
            raise KankanError(Status.NEEDS_RECONCILIATION, f"source checkout changed: {source}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        _write(repo, ["worktree", "move", str(source), str(destination)])
    if branch is not None and current_branch(destination) == branch:
        # Updating HEAD directly keeps unmerged index entries and MERGE_HEAD intact.
        _write(destination, ["update-ref", "--no-deref", "HEAD", tip, tip])
    if (not registered_linked(repo, destination) or recovery_identity(destination) != identity
            or not detached(destination) or gitutil.rev(destination, "HEAD") != tip
            or (branch is not None and gitutil.rev(repo, f"refs/heads/{branch}") != tip)):
        raise KankanError(Status.NEEDS_RECONCILIATION, f"recovery checkout verification failed: {destination}")


def _combined_tree(worktree: PathLike) -> str:
    """The tree of everything in the worktree (staged, unstaged and untracked non-ignored files), written through a
    temporary copy of the index so the real index is left alone."""
    with tempfile.TemporaryDirectory(prefix="kankan-reassign-") as scratch:
        index = Path(scratch) / "index"
        real = git_dir(worktree) / "index"
        if real.exists():
            shutil.copyfile(real, index)
        env = {**os.environ, "GIT_INDEX_FILE": str(index)}
        gitutil.run(worktree, ["add", "-A", "--", ":/"], env=env, timeout=HANDOFF_TIMEOUT)
        return gitutil.out(worktree, ["write-tree"], env=env, timeout=HANDOFF_TIMEOUT)


def _commit(worktree: PathLike, tree: str, parents: List[str], message: str) -> str:
    """A commit made by kankan: ``commit-tree`` runs no hook, and signing is off."""
    env = {**os.environ, **KANKAN_IDENT}
    args = ["commit-tree", "--no-gpg-sign", tree]
    for parent in parents:
        args += ["-p", parent]
    return gitutil.out(worktree, [*args, "-F", "-"], input=message, env=env, timeout=HANDOFF_TIMEOUT)


def _trailers(worktree: PathLike, commit: str) -> dict[str, str]:
    body = gitutil.out(worktree, ["log", "-1", "--format=%B", commit], timeout=HANDOFF_TIMEOUT)
    found: dict[str, str] = {}
    for line in body.splitlines():
        key, sep, value = line.partition(": ")
        if sep and key in (REASSIGN_TRAILER, RESTORE_TRAILER):
            found[key] = value.strip()
    return found


def _parents(worktree: PathLike, commit: str) -> List[str]:
    return gitutil.out(worktree, ["rev-list", "--parents", "-n1", commit], timeout=HANDOFF_TIMEOUT).split()[1:]


def _write(worktree: PathLike, args: List[str]) -> str:
    """A Git command of the handover that writes the index, the worktree or a ref: started only within the write
    window, and never cut off by it once started (limit-reassign T§2)."""
    with gitutil.uninterrupted():
        return gitutil.out(worktree, args, timeout=HANDOFF_TIMEOUT)


def _cas_branch(worktree: PathLike, branch: str, new: str, old: str) -> None:
    _write(worktree, ["update-ref", "-m", "kankan: reassign", f"refs/heads/{branch}", new, old])


def applied_wip(worktree: PathLike, branch: str, tip: str, op_id: str) -> Optional[str]:
    """The WIP commit of operation ``op_id`` when the branch already points at it (a save whose journal write did not
    happen): first parent ``tip`` and the operation's trailer, no restoration marker."""
    head = gitutil.rev(worktree, f"refs/heads/{branch}")
    if head is None or head == tip:
        return None
    parents = _parents(worktree, head)
    trailers = _trailers(worktree, head)
    if parents and parents[0] == tip and trailers.get(REASSIGN_TRAILER) == op_id and RESTORE_TRAILER not in trailers:
        return head
    return None


def save_wip(worktree: Path, branch: str, tip: str, subject: str, op_id: str) -> Optional[str]:
    """Commit everything uncommitted on ``branch`` (at ``tip``) as one WIP commit by kankan, the way ``git stash`` keeps
    it: the tree of the worktree with its staged, unstaged and untracked non-ignored files, first parent ``tip``, and
    a second parent holding the staged tree when it differs from both ``tip`` and the worktree. The branch moves by
    compare-and-swap from ``tip``, then the index follows it, so the worktree is clean and unchanged on disk. None when
    there is nothing to save. A branch already at this operation's WIP returns it (a replay); its index must still
    hold a tree the WIP's history keeps (the one saved, or already the WIP's), or the reset would lose a later staged
    edit: left for reconciliation."""
    again = applied_wip(worktree, branch, tip, op_id)
    if again is not None:
        expect_checkout(worktree, branch, again)
        kept = {gitutil.out(worktree, ["rev-parse", f"{commit}^{{tree}}"], timeout=HANDOFF_TIMEOUT)
                for commit in [tip, *_parents(worktree, again)[1:], again]}
        with gitutil.uninterrupted():  # write-tree may rewrite the index (its cache tree)
            index = gitutil.run(worktree, ["write-tree"], check=False, timeout=HANDOFF_TIMEOUT)  # fails if unmerged
        if index.returncode != 0 or index.stdout.strip() not in kept:
            raise KankanError(Status.NEEDS_RECONCILIATION,
                              f"the index of {worktree} changed since the WIP commit {again[:12]}: "
                              "left for reconciliation")
        _write(worktree, ["reset", "-q"])  # the index follows; files stay on disk
        return again
    expect_checkout(worktree, branch, tip)
    combined = _combined_tree(worktree)
    staged = _write(worktree, ["write-tree"])
    original = gitutil.out(worktree, ["rev-parse", f"{tip}^{{tree}}"], timeout=HANDOFF_TIMEOUT)
    if combined == original and staged == original:
        return None
    parents = [tip]
    if staged not in (original, combined):
        parents.append(_commit(worktree, staged, [tip], f"index on {subject}\n\n{REASSIGN_TRAILER}: {op_id}-index\n"))
    wip = _commit(worktree, combined, parents, f"{subject}\n\n{REASSIGN_TRAILER}: {op_id}\n")
    _cas_branch(worktree, branch, wip, tip)
    _write(worktree, ["reset", "-q"])
    return wip


def restore_before_wip(worktree: Path, branch: str, tip: str, wip: str, subject: str, op_id: str) -> str:
    """After a WIP commit in Review or Integration: a follow-up commit with the tree of ``tip`` (the branch before the
    WIP) and the WIP as its parent, by compare-and-swap from ``wip``; the index and worktree follow it, so the scratch
    files leave the worktree and stay in the WIP's history. A branch already at this operation's restoration returns
    it."""
    head = gitutil.rev(worktree, f"refs/heads/{branch}")
    tree = gitutil.out(worktree, ["rev-parse", f"{tip}^{{tree}}"], timeout=HANDOFF_TIMEOUT)
    if head is not None and head != wip and _parents(worktree, head)[:1] == [wip] \
            and _trailers(worktree, head).get(RESTORE_TRAILER) == wip:
        restored = head
        expect_checkout(worktree, branch, restored)
    else:
        expect_checkout(worktree, branch, wip)
        restored = None
    # the files on disk are the WIP's (or already the restoration's): anything else is newer work, never reset away
    combined = _combined_tree(worktree)
    staged = _write(worktree, ["write-tree"])  # the real index on its own
    wip_tree = gitutil.out(worktree, ["rev-parse", f"{wip}^{{tree}}"], timeout=HANDOFF_TIMEOUT)
    if combined not in (wip_tree, tree) or staged not in (wip_tree, tree):
        raise KankanError(Status.NEEDS_RECONCILIATION,
                          f"{worktree} changed since the WIP commit {wip[:12]}: left for reconciliation")
    if restored is None:
        restored = _commit(worktree, tree, [wip],
                           f"{subject}\n\n{REASSIGN_TRAILER}: {op_id}\n{RESTORE_TRAILER}: {wip}\n")
        _cas_branch(worktree, branch, restored, wip)
    _write(worktree, ["reset", "-q", "--hard"])
    return restored


def discard_merge(worktree: Path, branch: str, tip: str) -> None:
    """Abandon an unfinished merge: reset to the pre-merge ``tip`` and remove untracked non-ignored leftovers (ignored
    files and nested repositories stay). The merge metadata must be gone afterwards. Refused when the worktree no
    longer has ``branch`` checked out (another branch at the same commit is never cleaned) or ``HEAD`` is no longer at
    ``tip``: a commit made since is never thrown away. A replay after a reset whose clean failed finishes the clean."""
    _on_branch(worktree, branch)
    expect_no_operation(worktree, branch, merge_ok=True)
    if gitutil.rev(worktree, "HEAD") != tip:
        raise KankanError(Status.NEEDS_RECONCILIATION, f"{worktree} moved away from {tip[:12]}: not discarded")
    _write(worktree, ["reset", "-q", "--hard", tip])
    _write(worktree, ["clean", "-q", "-fd"])
    if merge_in_progress(worktree):
        raise KankanError(Status.NEEDS_RECONCILIATION, f"the merge in {worktree} could not be discarded")


def clean_detached(worktree: Path) -> None:
    """The changes left in a detached worktree after its card was handed over: tracked changes reset and untracked
    non-ignored files removed (ignored files and nested repositories stay)."""
    if not detached(worktree):
        raise KankanError(Status.NEEDS_RECONCILIATION, f"{worktree} is not detached")
    _write(worktree, ["reset", "-q", "--hard"])
    _write(worktree, ["clean", "-q", "-fd"])
