import multiprocessing
import subprocess

import pytest

from kankan.errors import KankanError, Status
from kankan.refstore import (Create, Delete, Integration, Main, RefStore, Update, Verify, card_ref, dispatcher_ref,
                             instance_ref, integration_ref, seat_ref, validate_branch, validate_card_id,
                             validate_instance, validate_seat, validate_short_link)
from tests.conftest import git

CARD = "65a1" + "0" * 18 + "e3"


def _worker(repo, barrier, queue):
    store = RefStore(repo, "main")
    oid = store.write_blob({"schema": 1, "phase": "impl", "owner": multiprocessing.current_process().name})
    barrier.wait()
    try:
        store.create(card_ref(CARD), oid)
        queue.put("ok")
    except KankanError as err:
        queue.put(err.status.value)


def test_parallel_create_exactly_one_wins(git_repo):
    ctx = multiprocessing.get_context("fork")
    barrier = ctx.Barrier(20)
    queue = ctx.Queue()
    procs = [ctx.Process(target=_worker, args=(git_repo, barrier, queue), name=f"w{i}") for i in range(20)]
    for proc in procs:
        proc.start()
    results = [queue.get(timeout=60) for _ in procs]
    for proc in procs:
        proc.join()
    assert results.count("ok") == 1
    assert results.count("already_claimed") == 19


def test_create_retry_recognizes_own_ref(git_repo):
    store = RefStore(git_repo, "main")
    oid = store.write_blob({"schema": 1, "phase": "impl"})
    store.create(card_ref(CARD), oid)
    store.create(card_ref(CARD), oid)
    assert store.read(card_ref(CARD)).oid == oid


def test_write_blob_adds_nonce(git_repo):
    store = RefStore(git_repo, "main")
    first = store.write_blob({"schema": 1})
    second = store.write_blob({"schema": 1})
    assert first != second


def test_conditional_update_rejects_replaced_ref(git_repo):
    store = RefStore(git_repo, "main")
    ref = card_ref(CARD)
    b1, b2, b3 = (store.write_blob({"schema": 1, "n": i}) for i in range(3))
    store.create(ref, b1)
    assert store.update(ref, b3, b1)
    assert not store.update(ref, b2, b1)
    assert store.read(ref).oid == b3
    assert not store.delete(ref, b1)
    assert store.delete(ref, b3)
    assert store.read(ref) is None


def test_transaction_all_or_nothing(git_repo):
    store = RefStore(git_repo, "main")
    seat, card = seat_ref("claude-1"), card_ref(CARD)
    s1, b1, b2, wrong = (store.write_blob({"schema": 1, "n": i}) for i in range(4))
    store.create(seat, s1)
    store.create(card, b1)
    assert not store.transaction([Verify(seat, wrong), Update(card, b2, b1)])
    assert store.read(card).oid == b1
    assert store.transaction([Verify(seat, s1), Update(card, b2, b1)])
    assert store.read(card).oid == b2


def test_transaction_create_delete(git_repo):
    store = RefStore(git_repo, "main")
    b1 = store.write_blob({"schema": 1})
    other = card_ref("a" * 24)
    assert store.transaction([Create(other, b1)])
    assert not store.transaction([Create(other, b1)])
    assert store.transaction([Delete(other, b1)])
    assert store.list("refs/agent-cards/") == {}


def test_malformed_blob_needs_reconciliation(git_repo):
    store = RefStore(git_repo, "main")
    head = git(git_repo, "rev-parse", "HEAD")
    git(git_repo, "update-ref", card_ref(CARD), head)
    with pytest.raises(KankanError) as exc:
        store.read(card_ref(CARD))
    assert exc.value.status == Status.NEEDS_RECONCILIATION
    bad = store.write_blob({"schema": 2})
    git(git_repo, "update-ref", card_ref(CARD), bad)
    with pytest.raises(KankanError):
        store.read(card_ref(CARD))


def test_validators_reject_injection():
    for func, bad in ((validate_seat, "claude-1;rm"), (validate_card_id, "x" * 24), (validate_short_link, "Ab12Cd3")):
        with pytest.raises(KankanError) as exc:
            func(bad)
        assert exc.value.status == Status.USAGE_ERROR
    assert validate_seat("codex-12") == "codex-12"
    assert validate_short_link("Ab12Cd34") == "Ab12Cd34"


def test_list_prefix(git_repo):
    store = RefStore(git_repo, "main")
    oid = store.write_blob({"schema": 1, "phase": "impl"})
    store.create(card_ref(CARD), oid)
    listed = store.list("refs/agent-cards/")
    assert list(listed) == [card_ref(CARD)]
    assert listed[card_ref(CARD)].meta["phase"] == "impl"


def test_blob_refs_survive_gc_and_fsck(git_repo):
    store = RefStore(git_repo, "main")
    ref = card_ref(CARD)
    b1, b2 = store.write_blob({"schema": 1, "n": 1}), store.write_blob({"schema": 1, "n": 2})
    store.create(ref, b1)
    head = git(git_repo, "rev-parse", "HEAD")
    tree = git(git_repo, "rev-parse", "HEAD^{tree}")
    new = subprocess.run(["git", "-C", str(git_repo), "commit-tree", tree, "-p", head, "-m", "m"],
                         capture_output=True, text=True, check=True).stdout.strip()
    assert store.transaction([Update(ref, b2, b1), Main(new, head)])
    git(git_repo, "gc", "-q", "--prune=now")
    result = subprocess.run(["git", "-C", str(git_repo), "fsck", "--no-dangling"], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert store.read(ref).meta["n"] == 2
    assert git(git_repo, "rev-parse", "main") == new


def test_seat_name_accepts_qa_only():
    assert validate_seat("claude-qa") == "claude-qa"
    for bad in ("claude-q", "claude-qa1", "claude-QA", "claude-qa;x", "-qa", "claude-"):
        with pytest.raises(KankanError):
            validate_seat(bad)
    assert seat_ref("codex-qa") == "refs/agent-seats/codex-qa"


# ---------------------------------------------------------------------- v0.2: schema, namespaces, Integration op


def test_refstore_schema_2_and_delete_exact_accepts_v2_refs(git_repo):
    v1, v2 = RefStore(git_repo, "main"), RefStore(git_repo, "main", schema=2)
    old = v1.write_blob({"schema": 1, "n": 1})
    new = v2.write_blob({"schema": 2, "n": 2})
    v1.create(card_ref(CARD), old)
    v2.create(instance_ref("impl-claude-1"), new)
    v2.create(integration_ref("cms-rework"), new)
    v2.create(dispatcher_ref(), new)
    # each store reads its own schema and refuses the other (v1 default stays 1, so v1 code never reads schema 2)
    assert v1.read(card_ref(CARD)).meta["n"] == 1
    assert v2.read(instance_ref("impl-claude-1")).meta["n"] == 2
    for store, ref in ((v1, instance_ref("impl-claude-1")), (v1, dispatcher_ref()), (v2, card_ref(CARD))):
        with pytest.raises(KankanError) as exc:
            store.read(ref)
        assert exc.value.status == Status.NEEDS_RECONCILIATION
    with pytest.raises(KankanError):
        v1.list("refs/agent-integration/")
    with pytest.raises(KankanError):
        v1.read_blob(new)
    assert v2.read_blob(new).meta["n"] == 2
    assert list(v2.list("refs/agent-integration/")) == ["refs/agent-integration/cms-rework"]
    assert list(v2.list(dispatcher_ref())) == [dispatcher_ref()]
    refs = {card_ref(CARD): old, instance_ref("impl-claude-1"): new, integration_ref("cms-rework"): new,
            dispatcher_ref(): new}
    assert v2.delete_exact(refs) is None
    for prefix in ("refs/agent-cards/", "refs/agent-instances/", "refs/agent-integration/", "refs/agent-dispatcher"):
        assert git(git_repo, "for-each-ref", prefix) == ""


def test_delete_exact_takes_unusual_v2_names_but_no_other_ref(git_repo):
    store = RefStore(git_repo, "main", schema=2)
    head = git(git_repo, "rev-parse", "HEAD")
    for name in ("refs/agent-instances/leftover", "refs/agent-integration/a/b"):
        git(git_repo, "update-ref", name, head)
    assert store.delete_exact({"refs/agent-instances/leftover": head, "refs/agent-integration/a/b": head}) is None
    for bad in ("refs/heads/main", "refs/agent-dispatcher/x", "refs/agent-dispatcherx", "refs/agent-other/x"):
        with pytest.raises(KankanError) as exc:
            store.delete_exact({bad: head})
        assert exc.value.status == Status.INTERNAL_ERROR
    assert git(git_repo, "rev-parse", "main") == head


def test_v2_ref_names_are_checked(git_repo):
    assert instance_ref("impl-claude-12") == "refs/agent-instances/impl-claude-12"
    assert integration_ref("feature/cms") == "refs/agent-integration/feature/cms"
    assert dispatcher_ref() == "refs/agent-dispatcher"
    assert validate_instance("integration-codex-3") == "integration-codex-3"
    for bad in ("impl-claude-0", "impl-claude", "Impl-claude-1", "seat-claude-1", "impl-claude-1;x", "impl-1-claude"):
        with pytest.raises(KankanError) as exc:
            validate_instance(bad)
        assert exc.value.status == Status.USAGE_ERROR
    for bad in ("bad..name", "-x", "a b", "x.lock", "", "x/", "HEAD", "@{-1}", "x\nupdate refs/heads/main a b"):
        with pytest.raises(KankanError) as exc:
            validate_branch(bad)
        assert exc.value.status == Status.USAGE_ERROR
    store = RefStore(git_repo, "main", schema=2)
    blob = store.write_blob({"schema": 2})
    for ref in ("refs/agent-integration/bad..name", "refs/agent-instances/nope", "refs/agent-dispatcher/x",
                "refs/agent-dispatcherx", "refs/agent-integration/"):
        with pytest.raises(KankanError):
            store.create(ref, blob)
        with pytest.raises(KankanError):
            store.read(ref)


def test_branch_check_does_not_expand_a_previous_branch_name(git_repo, monkeypatch):
    """``git check-ref-format --branch '@{-1}'`` prints the previous branch inside a repository: that is not a name."""
    git(git_repo, "checkout", "-q", "-b", "other")
    git(git_repo, "checkout", "-q", "main")
    monkeypatch.chdir(git_repo)
    with pytest.raises(KankanError):
        validate_branch("@{-1}")
    assert validate_branch("other") == "other"


def test_integration_op_creates_branch_and_refuses_moved_branch(git_repo):
    store = RefStore(git_repo, "main", schema=2)
    head = git(git_repo, "rev-parse", "HEAD")
    tree = git(git_repo, "rev-parse", "HEAD^{tree}")

    def commit(parent):
        return git(git_repo, "commit-tree", tree, "-p", parent, "-m", "m")

    second, third = commit(head), commit(head)
    # old=None: create; the branch exists already, so a second create is refused (no ref moves)
    assert store.transaction([Integration("cms-rework", head)])
    assert git(git_repo, "rev-parse", "refs/heads/cms-rework") == head
    assert not store.transaction([Integration("cms-rework", second)])
    assert git(git_repo, "rev-parse", "refs/heads/cms-rework") == head
    # old set: update, refused when the branch is not at old
    assert store.transaction([Integration("cms-rework", second, head)])
    assert not store.transaction([Integration("cms-rework", third, head)])
    assert git(git_repo, "rev-parse", "refs/heads/cms-rework") == second
    # Integration moves any branch, the default one included, and is atomic with other ops
    ref = card_ref(CARD)
    blob = store.write_blob({"schema": 2, "n": 1})
    assert not store.transaction([Create(ref, blob), Integration("cms-rework", third, head)])
    assert store.read(ref) is None
    assert store.transaction([Create(ref, blob), Integration("kankan-agents", head)])
    assert git(git_repo, "rev-parse", "refs/heads/kankan-agents") == head
    # the branch is user input: an invalid name is refused before any git call, whatever the other ops
    for bad in ("bad..name", "a b", "x\nupdate refs/heads/main " + head):
        with pytest.raises(KankanError) as exc:
            store.transaction([Integration(bad, head)])
        assert exc.value.status == Status.USAGE_ERROR
    assert git(git_repo, "rev-parse", "main") == head
    # v1's Main still updates the store's integration branch
    assert RefStore(git_repo, "cms-rework").transaction([Main(third, second)]) is True
    assert git(git_repo, "rev-parse", "refs/heads/cms-rework") == third


def test_normalization_lifecycle_cas_and_validation(git_repo):
    from kankan.normalization_reset import Lifecycle, Operation, read, started_op, write_op

    store = RefStore(git_repo, "main", schema=2)
    board = "b" * 24
    assert store.transaction([started_op(store, CARD, board, "abcdefgh")])
    lifecycle, old = read(store, CARD)
    assert lifecycle.started
    offered = Lifecycle(CARD, board, "abcdefgh", True, Operation("stay", "operation", "setting_up", {}))
    first = write_op(store, offered, old)
    stale = write_op(store, offered, old)
    assert store.transaction([first])
    assert not store.transaction([stale])
    assert read(store, CARD)[0] == offered

    malformed = offered.to_blob()
    malformed["operation"]["stage"] = "unknown"
    from kankan.refstore import normalization_ref

    ref = normalization_ref(CARD)
    current = store.read(ref)
    assert store.update(ref, store.write_blob(malformed), current.oid)
    with pytest.raises(KankanError) as error:
        read(store, CARD)
    assert error.value.status == Status.NEEDS_RECONCILIATION
