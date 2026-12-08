"""Integration branches: ownership, labels, creation and reopening (workflow technical §15)."""
import pytest

from kankan import gitutil
from kankan.errors import KankanError, Status
from kankan.faults import SimulatedCrash
from kankan.refstore import RefStore, Verify, instance_ref, integration_ref
from kankan.v2 import ibranches
from kankan.v2.cards import Record
from tests.conftest import git

DEFAULT = "kankan-agents"
USER = "main"
CARD = "65a1" + "0" * 18 + "e3"


@pytest.fixture
def store(git_repo):
    return RefStore(git_repo, DEFAULT, schema=2)


def commit(repo, parent, name="m"):
    tree = git(repo, "rev-parse", f"{parent}^{{tree}}")
    return git(repo, "commit-tree", tree, "-p", parent, "-m", name)


def advance(repo, branch, name="more"):
    """Move ``branch`` one commit forward (a file the branch did not have, so trees differ), return the new tip."""
    old = git(repo, "rev-parse", f"refs/heads/{branch}")
    git(repo, "checkout", "-q", "--detach", old)
    (repo / f"{name}.txt").write_text(name + "\n")
    git(repo, "add", f"{name}.txt")
    git(repo, "commit", "-qm", name)
    new = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", USER)
    git(repo, "update-ref", f"refs/heads/{branch}", new, old)
    return new


@pytest.fixture
def default_tip(git_repo):
    git(git_repo, "branch", DEFAULT, USER)
    return git(git_repo, "rev-parse", DEFAULT)


def lease(store):
    """A held instance's ref, whose value a transaction verifies."""
    ref = instance_ref("impl-claude-1")
    current = store.read(ref)
    if current is None:
        oid = store.write_blob({"schema": 2, "instance": "impl-claude-1"})
        store.create(ref, oid)
        return Verify(ref, oid)
    return Verify(ref, current.oid)


def rotated(store):
    """A verify of a lease that was rotated since: the instance ref holds another value."""
    old = lease(store)
    new = store.write_blob({"schema": 2, "instance": "impl-claude-1", "rotated": True})
    assert store.update(old.ref, new, old.oid)
    return old


# ---------------------------------------------------------------------- ownership (§15.2)

def test_create_branch_and_ownership_atomic(git_repo, store, default_tip, monkeypatch):
    monkeypatch.setenv("KANKAN_FAULT", "ibranch_before_tx")
    with pytest.raises(SimulatedCrash):
        ibranches.create(store, "cms-rework", default_tip, [])
    assert gitutil.rev(git_repo, "refs/heads/cms-rework") is None
    assert store.read(integration_ref("cms-rework")) is None
    monkeypatch.delenv("KANKAN_FAULT")
    # a branch that exists (the user's): nothing is created, and no ownership is recorded for it
    git(git_repo, "branch", "theirs", USER)
    assert ibranches.create(store, "theirs", default_tip, []) is False
    assert store.read(integration_ref("theirs")) is None
    assert gitutil.rev(git_repo, "refs/heads/theirs") == gitutil.rev(git_repo, USER)
    # an ownership ref that remains: the branch is not created beside it
    blob = store.write_blob({"schema": 2, "created_from": default_tip, "created_at": "2026-12-06T10:00:00Z"})
    store.create(integration_ref("gone"), blob)
    assert ibranches.create(store, "gone", default_tip, []) is False
    assert gitutil.rev(git_repo, "refs/heads/gone") is None
    assert store.read(integration_ref("gone")).oid == blob
    # a failing verify (the lease was rotated) applies nothing
    assert ibranches.create(store, "cms-rework", default_tip, [rotated(store)]) is False
    assert gitutil.rev(git_repo, "refs/heads/cms-rework") is None and store.read(integration_ref("cms-rework")) is None
    # the success: the branch at the default tip and the ownership blob in one transaction, with the lease verified
    assert ibranches.create(store, "cms-rework", default_tip, [lease(store)]) is True
    assert gitutil.rev(git_repo, "refs/heads/cms-rework") == default_tip
    meta = store.read(integration_ref("cms-rework")).meta
    assert meta["schema"] == 2 and meta["created_from"] == default_tip and meta["created_at"].endswith("Z")
    assert ibranches.owned(store) == ["cms-rework", "gone"]
    # and a repeat is refused, the branch exists
    assert ibranches.create(store, "cms-rework", default_tip, []) is False


def test_recreate_deleted_owned_branch_from_default_tip(git_repo, store, default_tip):
    assert ibranches.create(store, "cms-rework", default_tip, [])
    first = store.read(integration_ref("cms-rework"))
    git(git_repo, "branch", "-D", "cms-rework")
    newer = advance(git_repo, DEFAULT)
    assert ibranches.recreate(store, "cms-rework", newer, [lease(store)]) is True
    assert gitutil.rev(git_repo, "refs/heads/cms-rework") == newer
    again = store.read(integration_ref("cms-rework"))
    assert again.oid != first.oid and again.meta["created_from"] == newer and again.meta["schema"] == 2
    # the branch exists now (nothing deleted it): recreating moves nothing
    later = advance(git_repo, DEFAULT, "later")
    assert ibranches.recreate(store, "cms-rework", later, []) is False
    assert gitutil.rev(git_repo, "refs/heads/cms-rework") == newer
    assert store.read(integration_ref("cms-rework")).oid == again.oid
    # without an ownership ref there is nothing to recreate, and the branch is not created
    assert ibranches.recreate(store, "unknown", later, []) is False
    assert gitutil.rev(git_repo, "refs/heads/unknown") is None
    # a failing verify applies neither change
    git(git_repo, "branch", "-D", "cms-rework")
    assert ibranches.recreate(store, "cms-rework", later, [rotated(store)]) is False
    assert gitutil.rev(git_repo, "refs/heads/cms-rework") is None
    assert store.read(integration_ref("cms-rework")).oid == again.oid


def test_owned_lists_the_owned_branches_sorted(git_repo, store, default_tip):
    assert ibranches.owned(store) == []
    for name in ("zeta", "feature/a", "alpha"):
        assert ibranches.create(store, name, default_tip, [])
    git(git_repo, "branch", "theirs", USER)
    assert ibranches.owned(store) == ["alpha", "feature/a", "zeta"]


def test_ahead_behind_counts_commits_only_on_each_side(git_repo, store, default_tip):
    assert ibranches.ahead_behind(git_repo, DEFAULT, DEFAULT) == (0, 0)
    assert ibranches.create(store, "cms-rework", default_tip, [])
    for name in ("a", "b", "c"):
        advance(git_repo, "cms-rework", name)
    advance(git_repo, DEFAULT, "d")
    # (ahead, behind) of the branch: three commits only in it, one only in the default branch
    assert ibranches.ahead_behind(git_repo, DEFAULT, "cms-rework") == (3, 1)
    assert git(git_repo, "rev-list", "--left-right", "--count", f"{DEFAULT}...cms-rework") == "1\t3"
    assert ibranches.ahead_behind(git_repo, "cms-rework", DEFAULT) == (1, 3)


# ---------------------------------------------------------------------- reopening (§15.4)

def test_reopen_skips_equal_tip(git_repo, store, default_tip):
    assert ibranches.create(store, "cms-rework", default_tip, [])
    assert ibranches.reopen(store, "cms-rework", DEFAULT, []) is None
    assert gitutil.rev(git_repo, "refs/heads/cms-rework") == default_tip
    # a branch ahead of the default one, or diverged from it, has work that is not in: not reopened
    ahead = advance(git_repo, "cms-rework", "mine")
    assert ibranches.reopen(store, "cms-rework", DEFAULT, []) is None
    advance(git_repo, DEFAULT, "theirs")
    assert ibranches.reopen(store, "cms-rework", DEFAULT, []) is None
    assert gitutil.rev(git_repo, "refs/heads/cms-rework") == ahead


def test_reopen_strictly_behind_uses_default_tree(git_repo, store, default_tip):
    assert ibranches.create(store, "cms-rework", default_tip, [])
    new_default = advance(git_repo, DEFAULT, "integrated")
    reopened = ibranches.reopen(store, "cms-rework", DEFAULT, [lease(store)])
    assert reopened is not None and gitutil.rev(git_repo, "refs/heads/cms-rework") == reopened
    # a merge of the default branch into the branch that cannot conflict: the tree of the default tip, the old
    # branch tip as first parent (the first-parent line stays the branch's own), the default tip as second
    assert git(git_repo, "rev-parse", f"{reopened}^{{tree}}") == git(git_repo, "rev-parse", f"{new_default}^{{tree}}")
    assert git(git_repo, "rev-list", "--parents", "-n", "1", reopened).split() == [reopened, default_tip, new_default]
    assert git(git_repo, "log", "-1", "--format=%s%n%b", reopened).strip() == "Reopen cms-rework"
    assert "Kankan-Card" not in git(git_repo, "log", "-1", "--format=%B", reopened)
    assert ibranches.ahead_behind(git_repo, DEFAULT, "cms-rework") == (1, 0)
    # it is no longer behind: reopening again does nothing
    assert ibranches.reopen(store, "cms-rework", DEFAULT, []) is None


def test_reopen_failing_transaction_raises_and_a_user_branch_is_never_moved(git_repo, store, default_tip):
    assert ibranches.create(store, "cms-rework", default_tip, [])
    advance(git_repo, DEFAULT, "integrated")
    # the verified lease changed: not a quiet "nothing to do", and not_owner (workflow T§3.3), not main_moved
    with pytest.raises(KankanError) as exc:
        ibranches.reopen(store, "cms-rework", DEFAULT, [rotated(store)])
    assert exc.value.status == Status.NOT_OWNER
    assert gitutil.rev(git_repo, "refs/heads/cms-rework") == default_tip
    # the lease holds but the branch moved under the reopen: main_moved
    from kankan import faults
    real_point = faults.point

    def move_branch(name):
        if name == "ibranch_before_tx":
            git(git_repo, "update-ref", "refs/heads/cms-rework", git(git_repo, "rev-parse", DEFAULT))
        real_point(name)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(faults, "point", move_branch)
        with pytest.raises(KankanError) as exc:
            ibranches.reopen(store, "cms-rework", DEFAULT, [lease(store)])
    assert exc.value.status == Status.MAIN_MOVED
    git(git_repo, "branch", "theirs", default_tip)
    with pytest.raises(KankanError) as exc:
        ibranches.reopen(store, "theirs", DEFAULT, [])
    assert exc.value.status == Status.INTERNAL_ERROR
    assert gitutil.rev(git_repo, "refs/heads/theirs") == default_tip


# ---------------------------------------------------------------------- labels (§15.3)

def check(store, labels, record=None):
    return ibranches.label_branch(labels, record, default=DEFAULT, user=USER, store=store)


def test_label_validity_cases(git_repo, store, default_tip):
    assert ibranches.create(store, "cms-rework", default_tip, [])
    git(git_repo, "branch", "theirs", USER)
    # no integration label: the default integration branch, nothing to report (other labels are not ours)
    assert check(store, []) == (None, [])
    assert check(store, ["HOLD", "question", "Claude"]) == (None, [])
    # valid: a missing branch (kankan creates it), an owned one, the label as users type it
    assert check(store, ["integration:cms-rework"]) == ("cms-rework", [])
    assert check(store, ["HOLD", "integration:new-work"]) == ("new-work", [])
    assert check(store, ["  Integration:   26-cms  "]) == ("26-cms", [])
    assert check(store, ["INTEGRATION:feature/a"]) == ("feature/a", [])
    # a branch deleted by the user whose ownership remains is created again: valid
    git(git_repo, "branch", "-D", "cms-rework")
    assert check(store, ["integration:cms-rework"]) == ("cms-rework", [])
    # every example of WF§15 test 28
    for name in ("kankan-agents", "main", "26kankan-Ab12Cd34", "bad..name", "theirs", ""):
        branch, problems = check(store, [f"integration:{name}"])
        assert branch is None and len(problems) == 1, name
        assert name in problems[0] or name == "", problems
    problems = check(store, ["integration:cms-a", "integration:cms-b"])[1]
    assert check(store, ["integration:cms-a", "integration:cms-b"])[0] is None
    assert len(problems) == 1 and "cms-a" in problems[0] and "cms-b" in problems[0]
    # the same label twice is still two labels (two label objects of the card)
    assert len(check(store, ["integration:cms-a", "integration:cms-a"])[1]) == 1
    # a label added after the card branch exists: the record's snapshot was empty
    record = Record(card=CARD, short="Ab12Cd34", stage="impl", branch="26kankan-Ab12Cd34", integration_branch=DEFAULT,
                    label_snapshot=[])
    branch, problems = check(store, ["integration:cms-a"], record)
    assert branch is None and len(problems) == 1 and "integration:cms-a" in problems[0]
    assert check(store, ["HOLD"], record) == (None, [])
    # removed, replaced and renamed
    record = Record(card=CARD, short="Ab12Cd34", stage="impl", label_snapshot=["integration:cms-a"])
    assert check(store, ["integration:cms-a"], record) == ("cms-a", [])
    for labels in ([], ["integration:cms-b"], ["Integration:cms-a"], ["integration:cms-a", "integration:cms-c"]):
        branch, problems = check(store, labels, record)
        assert branch is None and problems, labels
    # a record without a snapshot (no card branch yet) allows any valid label; a label now removed or reserved reports
    assert check(store, ["integration:cms-z"], Record(card=CARD, short="Ab12Cd34", stage="analysis")) == ("cms-z", [])
    # fixing the labels makes the card valid again
    assert check(store, ["integration:cms-a"], record) == ("cms-a", [])


def test_snapshot_names_are_sorted_integration_label_names_only():
    assert ibranches.integration_labels(["b", "integration:z", "HOLD", " Integration:a "]) == [" Integration:a ",
                                                                                              "integration:z"]
    assert ibranches.integration_labels([]) == []
    assert ibranches.integration_labels(["integration"]) == []
    assert ibranches.label_branch_name("  Integration:  x/y ") == "x/y"
    assert ibranches.label_branch_name("integration:") == ""
