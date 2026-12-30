"""Exact Git targets for an authorized card reset."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import TYPE_CHECKING

from kankan import gitutil, ibranches, worktrees
from kankan.errors import KankanError, Status
from kankan.refstore import validate_short_link

if TYPE_CHECKING:
    from kankan.project import Project

_HEADS = "refs/heads/"
_REMOTE = "origin"


def _blocked(detail: str) -> KankanError:
    return KankanError(Status.NEEDS_RECONCILIATION, detail)


def _pattern(short: str) -> re.Pattern[str]:
    return re.compile(rf"refs/heads/[0-9]{{2}}kankan-{re.escape(validate_short_link(short))}")


def _remote_heads(project: Project, short: str) -> dict[str, str]:
    repo = project.paths.repo
    remotes = gitutil.run(repo, ["remote"], timeout=10).stdout.splitlines()
    if _REMOTE not in remotes:
        return {}
    result = gitutil.run(repo, ["-c", "credential.helper=", "ls-remote", "--heads", _REMOTE,
                               f"refs/heads/*kankan-{short}"], check=False, timeout=30,
                         env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "/bin/false"})
    if result.returncode:
        raise _blocked("Could not verify card branches on origin.")
    pattern = _pattern(short)
    heads = {}
    for row in result.stdout.splitlines():
        oid, _, ref = row.partition("\t")
        if pattern.fullmatch(ref):
            heads[ref] = oid
    return heads


def verify_remote(project: Project, short: str) -> None:
    """Independently published remote heads require reconciliation."""
    remote = _remote_heads(project, short)
    if remote:
        descriptions = ", ".join(f"{ref} at {oid}" for ref, oid in sorted(remote.items()))
        raise _blocked("Resolve the unverified card branches on origin before reset: " + descriptions)


def inventory(project: Project, short: str, *, remote_verified: bool = False,
              verified_checkout: Path | None = None) -> dict[str, str]:
    """Freeze local targets after the publication remote has been checked."""
    pattern = _pattern(short)
    if not remote_verified:
        verify_remote(project, short)
    refs = gitutil.out(project.paths.repo, ["for-each-ref", "--format=%(refname) %(objectname)", _HEADS])
    local = dict(line.split(" ", 1) for line in refs.splitlines() if pattern.fullmatch(line.split(" ", 1)[0]))
    _validate(project, short, local, verified_checkout)
    return local


def _validate(project: Project, short: str, targets: dict[str, str], verified_checkout: Path | None = None) -> None:
    pattern = _pattern(short)
    protected = {project.cfg.user_branch, project.cfg.integration_branch, *ibranches.owned(project.refs)}
    checked_out = {entry.get("branch") for entry in worktrees.worktree_list(project.paths.repo)
                   if verified_checkout is None or entry.get("worktree") != str(verified_checkout)}
    for ref, oid in targets.items():
        branch = ref.removeprefix(_HEADS)
        if not pattern.fullmatch(ref) or branch in protected or not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", oid):
            raise _blocked(f"Reset cannot verify the card branch {ref}.")
        if ref in checked_out:
            raise _blocked(f"Reset is waiting for the checkout of {branch} to be released.")


def delete_inventory(project: Project, short: str, targets: dict[str, str]) -> None:
    """Apply the frozen inventory without moving a branch whose tip changed."""
    _validate(project, short, targets)
    repo = project.paths.repo
    for ref, expected in targets.items():
        actual = gitutil.rev(repo, ref)
        if actual is None:
            continue
        if actual != expected:
            raise _blocked(f"Card branch {ref} changed after reset authorization.")
        deleted = gitutil.run(repo, ["update-ref", "--no-deref", "-d", ref, expected], check=False, timeout=10)
        if deleted.returncode and gitutil.rev(repo, ref) is not None:
            raise _blocked(f"Could not delete the expected tip of {ref}.")
