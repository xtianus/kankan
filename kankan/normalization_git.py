"""Exact Git targets for an authorized card reset."""

from __future__ import annotations

import os
import re
import subprocess
import urllib.parse
from pathlib import Path
from typing import TYPE_CHECKING, Mapping, Sequence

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


def strip_credentials(url: str) -> str:
    """Strip userinfo credentials from a remote URL without altering paths or queries."""
    value = url.strip()
    if "://" in value:
        parsed = urllib.parse.urlsplit(value)
        if "@" in parsed.netloc:
            netloc = parsed.netloc.rsplit("@", 1)[-1]
            return urllib.parse.urlunsplit((parsed.scheme, netloc, parsed.path, parsed.query, parsed.fragment))
        return value
    match = re.fullmatch(r"[^/@:\s]+(?::[^/@\s]*)?@([^/\s]+:.*)", value)
    if match:
        return match.group(1)
    return value


def _canonical_remote(repo: Path, remote: str = _REMOTE) -> str:
    """Canonical credential-free URL for ``remote``, falling back to ``remote`` when unavailable."""
    try:
        result = gitutil.run(repo, ["remote", "get-url", remote], check=False, timeout=10)
    except subprocess.TimeoutExpired:
        return remote
    if result.returncode or not result.stdout.strip():
        return remote
    return strip_credentials(result.stdout)


def _remote_heads(project: Project, short: str) -> dict[str, str]:
    repo = project.paths.repo
    try:
        remotes = gitutil.run(repo, ["remote"], timeout=10).stdout.splitlines()
    except subprocess.TimeoutExpired as err:
        raise _blocked("Timed out while checking remotes on origin.") from err
    if _REMOTE not in remotes:
        return {}
    try:
        result = gitutil.run(repo, ["-c", "credential.helper=", "ls-remote", "--heads", _REMOTE,
                                   f"refs/heads/*kankan-{short}"], check=False, timeout=30,
                             env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "/bin/false"})
    except subprocess.TimeoutExpired as err:
        raise _blocked("Timed out while verifying card branches on origin.") from err
    if result.returncode:
        raise _blocked("Could not verify card branches on origin.")
    pattern = _pattern(short)
    heads = {}
    for row in result.stdout.splitlines():
        oid, _, ref = row.partition("\t")
        if pattern.fullmatch(ref):
            heads[ref] = oid
    return heads


def verify_remote(project: Project, short: str, *,
                  confirmed: Sequence[Mapping[str, str]] = ()) -> dict[str, str]:
    """Return confirmed remote heads to delete; unverified remote heads require reconciliation."""
    remote = _remote_heads(project, short)
    if not remote:
        return {}
    accepted_remotes = {_canonical_remote(project.paths.repo, _REMOTE), _REMOTE}
    allowed: dict[str, str] = {}
    unverified: list[str] = []
    for ref, oid in sorted(remote.items()):
        if any(entry.get("remote") in accepted_remotes and entry.get("ref") == ref and entry.get("tip") == oid
               for entry in confirmed):
            allowed[ref] = oid
        else:
            unverified.append(f"{ref} at {oid}")
    if unverified:
        raise _blocked("Resolve the unverified card branches on origin before reset: " + ", ".join(unverified))
    return allowed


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


def _validate(project: Project, short: str, targets: dict[str, str], verified_checkout: Path | None = None, *,
              check_worktrees: bool = True) -> None:
    pattern = _pattern(short)
    protected = {project.cfg.user_branch, project.cfg.integration_branch, *ibranches.owned(project.refs)}
    checked_out = ({entry.get("branch") for entry in worktrees.worktree_list(project.paths.repo)
                    if verified_checkout is None or entry.get("worktree") != str(verified_checkout)}
                   if check_worktrees else set())
    for ref, oid in targets.items():
        branch = ref.removeprefix(_HEADS)
        if not pattern.fullmatch(ref) or branch in protected or not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", oid):
            raise _blocked(f"Reset cannot verify the card branch {ref}.")
        if check_worktrees and ref in checked_out:
            raise _blocked(f"Reset is waiting for the checkout of {branch} to be released.")


def delete_remote_inventory(project: Project, short: str, targets: Mapping[str, str]) -> None:
    """Delete confirmed remote heads with an expected-tip lease, re-reading after every outcome."""
    if not targets:
        return
    _validate(project, short, dict(targets), check_worktrees=False)
    repo = project.paths.repo
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "/bin/false"}
    for ref, expected in sorted(targets.items()):
        timed_out = False
        try:
            gitutil.run(
                repo,
                ["-c", "credential.helper=", "push", f"--force-with-lease={ref}:{expected}", _REMOTE, f":{ref}"],
                check=False, timeout=30, env=env)
        except subprocess.TimeoutExpired:
            timed_out = True
        actual = _remote_heads(project, short).get(ref)
        if actual is None:
            continue
        if actual != expected:
            raise _blocked(f"Remote card branch {ref} changed after reset confirmation.")
        if timed_out:
            raise _blocked(f"Timed out deleting {ref} on origin; the expected tip is still present.")
        raise _blocked(f"Could not delete the expected tip of {ref} on origin.")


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
