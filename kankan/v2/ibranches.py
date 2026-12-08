"""Integration branches (workflow technical §15): the `integration:` labels of a card and their validity, the
ownership refs ``refs/agent-integration/<branch>`` and the creation, re-creation and reopening of an owned branch.

kankan alone moves an integration branch. It owns the default integration branch and, per card label, the branches it
created: ownership is the ref ``refs/agent-integration/<branch>``, written in the transaction that creates the branch.
Callers pass the acting holder's ``Verify`` ops, so a change by a process whose lease was rotated cannot apply.
"""
from __future__ import annotations

from typing import Iterable, Sequence

from kankan import clock, faults, gitutil
from kankan.errors import KankanError, Status
from kankan.gitutil import PathLike
from kankan.refstore import INTEGRATION_PREFIX, Create, Integration, Op, RefStore, Update, Verify, integration_ref
from kankan.v2 import messages, worktrees
from kankan.v2.cards import SCHEMA, Record

LABEL_PREFIX = "integration:"


# ---------------------------------------------------------------------- labels (§15.3)

def is_integration_label(name: str) -> bool:
    """An `integration:` label: its name, stripped, starts with ``integration:`` compared without case."""
    return name.strip()[:len(LABEL_PREFIX)].lower() == LABEL_PREFIX


def integration_labels(labels: Iterable[str]) -> list[str]:
    """The names, as written and sorted, of the `integration:` labels among a card's label names. This is also what
    the record's ``label_snapshot`` holds, so writing the snapshot and comparing with it cannot drift."""
    return sorted(name for name in labels if is_integration_label(name))


def label_branch_name(label: str) -> str:
    """The branch an `integration:` label names: the rest of the name after the prefix, stripped."""
    return label.strip()[len(LABEL_PREFIX):].strip()


def _quoted(names: Iterable[str]) -> str:
    return ", ".join(f"`{name}`" for name in names) or messages.ILABEL_NONE


def label_branch(labels: Iterable[str], record: Record | None, *, default: str, user: str,
                 store: RefStore) -> tuple[str | None, list[str]]:
    """The card's integration branch named by its labels, and the problems that make the labels invalid for the
    card. ``labels`` are the card's label names, ``record`` its record when it has one, ``default`` the default
    integration branch, ``user`` the user branch. Without problems the branch is the label's, or ``None`` when the card
    has no `integration:` label (it integrates into the default branch). With problems the branch is ``None``.

    The problems are those of workflow T§15.3: the label names changed since the card branch was created (the record's
    ``label_snapshot``), more than one label, a branch name that is empty, invalid or reserved, and an existing branch
    that kankan does not own. The comment of the report is built from them."""
    names = integration_labels(labels)
    problems: list[str] = []
    if record is not None and record.label_snapshot is not None and names != sorted(record.label_snapshot):
        problems.append(messages.ILABEL_CHANGED.format(before=_quoted(record.label_snapshot), after=_quoted(names)))
    if len(names) > 1:
        problems.append(messages.ILABEL_MANY.format(labels=_quoted(names)))
    elif names:
        branch = label_branch_name(names[0])
        if not branch:
            problems.append(messages.ILABEL_EMPTY.format(label=names[0].strip()))
        elif not _valid_branch(branch):
            problems.append(messages.ILABEL_INVALID.format(branch=branch))
        elif worktrees.reserved_branch(branch, default=default, user=user):
            problems.append(messages.ILABEL_RESERVED.format(branch=branch))
        elif _exists(store, branch) and store.read(integration_ref(branch)) is None:
            problems.append(messages.ILABEL_NOT_OWNED.format(branch=branch))
        elif not problems:
            return branch, []
    return None, problems


def _exists(store: RefStore, branch: str) -> bool:
    return gitutil.rev(store.repo, f"refs/heads/{branch}") is not None


def _valid_branch(branch: str) -> bool:
    try:
        integration_ref(branch)
    except KankanError:
        return False
    return True


# ---------------------------------------------------------------------- ownership (§15.2)

def owned(store: RefStore) -> list[str]:
    """The integration branches kankan owns (their ownership ref exists), sorted; the branch itself may be missing."""
    return sorted(ref[len(INTEGRATION_PREFIX):] for ref in store.list(INTEGRATION_PREFIX))


def _ownership_blob(store: RefStore, default_tip: str) -> str:
    return store.write_blob({"schema": SCHEMA, "created_from": default_tip, "created_at": clock.iso(clock.now())})


def create(store: RefStore, branch: str, default_tip: str, verify_ops: Sequence[Op]) -> bool:
    """Create ``branch`` at ``default_tip`` and record that kankan owns it, in one transaction with ``verify_ops``.
    False when it applied nothing: the branch or its ownership ref exists, or a verified ref changed."""
    ref = integration_ref(branch)
    blob = _ownership_blob(store, default_tip)
    faults.point("ibranch_before_tx")
    return store.transaction([*verify_ops, Integration(branch, default_tip), Create(ref, blob)])


def recreate(store: RefStore, branch: str, default_tip: str, verify_ops: Sequence[Op]) -> bool:
    """Create again, at ``default_tip``, a branch the user deleted whose ownership ref remains, and update the
    ownership blob, in one transaction with ``verify_ops``. False when it applied nothing: the branch exists, there is
    no ownership ref, or a verified ref changed."""
    ref = integration_ref(branch)
    current = store.read(ref)
    if current is None:
        return False
    blob = _ownership_blob(store, default_tip)
    faults.point("ibranch_before_tx")
    return store.transaction([*verify_ops, Integration(branch, default_tip), Update(ref, blob, current.oid)])


# ---------------------------------------------------------------------- reopening (§15.4)

def reopen(store: RefStore, branch: str, default: str, verify_ops: Sequence[Op]) -> str | None:
    """Reopen an owned ``branch`` that is strictly behind the default integration branch ``default`` (its tip differs
    from the default tip and is an ancestor of it: all its work is in): a merge commit "Reopen <branch>" whose tree is
    the default tip's (the merge cannot conflict), first parent the branch's tip and second parent the default tip,
    moved to in one transaction with ``verify_ops``. Returns the commit, or ``None`` when there is nothing to reopen
    (the tips are equal, the branch is ahead of or diverged from the default branch, or the branch does not exist).
    A transaction that applies nothing is diagnosed (workflow T§3.3), never ``None``: a verified ref (the acting lease)
    that changed is ``not_owner``, otherwise the branch moved: ``main_moved``. A branch kankan does not own is an
    internal error, since a user's branch is never moved."""
    if store.read(integration_ref(branch)) is None:
        raise KankanError(Status.INTERNAL_ERROR, messages.INTEGRATION_NOT_OWNED.format(branch=branch))
    repo = store.repo
    default_tip = gitutil.rev(repo, f"refs/heads/{default}")
    if default_tip is None:
        raise KankanError(Status.INTERNAL_ERROR, messages.INTEGRATION_BRANCH_MISSING.format(branch=default))
    tip = gitutil.rev(repo, f"refs/heads/{branch}")
    if tip is None or tip == default_tip or not gitutil.is_ancestor(repo, tip, default_tip):
        return None
    merge = gitutil.out(repo, ["commit-tree", f"{default_tip}^{{tree}}", "-p", tip, "-p", default_tip,
                               "-m", f"Reopen {branch}"])
    faults.point("ibranch_before_tx")
    if not store.transaction([*verify_ops, Integration(branch, merge, tip)]):
        for op in verify_ops:
            if isinstance(op, Verify) and store.list_raw(op.ref).get(op.ref, (None,))[0] != op.oid:
                raise KankanError(Status.NOT_OWNER, messages.INTEGRATION_REOPEN_NOT_OWNER.format(branch=branch))
        raise KankanError(Status.MAIN_MOVED, messages.INTEGRATION_REOPEN_FAILED.format(branch=branch))
    return merge


# ---------------------------------------------------------------------- divergence (§15.6)

def ahead_behind(repo: PathLike, default: str, branch: str) -> tuple[int, int]:
    """``(ahead, behind)`` of ``branch`` against the default integration branch ``default``: the commits only in
    ``branch`` and the commits only in ``default``. ``git rev-list --left-right --count default...branch`` prints them
    the other way round, behind first."""
    behind, ahead = gitutil.out(repo, ["rev-list", "--left-right", "--count",
                                       f"refs/heads/{default}...refs/heads/{branch}"]).split()
    return int(ahead), int(behind)
