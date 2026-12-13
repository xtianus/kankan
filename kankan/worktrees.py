"""Branches and worktrees (workflow technical §17, §11.2, §11.5), copied from ``kankan/worktrees.py``.

Nothing here reads the project configuration: the branch names (the card's integration branch, the default integration
branch, the user branch) and the paths come from the caller."""

from __future__ import annotations

import re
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


def dirty_files(worktree: PathLike) -> List[str]:
    """Modified tracked files and untracked files not ignored (§11 "clean worktree")."""
    raw = gitutil.run(worktree, ["status", "--porcelain=v1", "-z", "--untracked-files=normal"]).stdout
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


def detach(worktree: PathLike) -> None:
    gitutil.run(worktree, ["checkout", "-q", "--detach"])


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


def reset_detached(worktree: PathLike, commit: str) -> Tuple[str, int]:
    """Discard everything in a worktree that holds no user work (the question checkout of workflow T§11.2): reset
    tracked files, remove untracked and ignored files, and detach ``HEAD`` at ``commit``. Returns the commit and the
    length of the ``HEAD`` reflog afterwards."""
    gitutil.run(worktree, ["reset", "-q", "--hard"])
    gitutil.run(worktree, ["clean", "-q", "-ffdx"])  # -ff: also nested repositories
    gitutil.run(worktree, ["checkout", "-q", "--detach", commit])
    return gitutil.out(worktree, ["rev-parse", "HEAD"]), reflog_length(worktree)
