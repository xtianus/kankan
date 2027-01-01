"""Agent instances (agents technical §4.1, §4.2, §4.4, §4.5, §4.6): names, the lease (flock, ref, session), liveness,
recovery of a dead predecessor's processes, the agent's environment and the instance state. Ports the lease,
orphan-process and PID-reuse cases of ``tests/test_seats.py``."""
import dataclasses
import json
import multiprocessing
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from kankan import auditlog, procutil
from kankan.errors import KankanError, Status
from kankan import gitutil
from kankan.refstore import Update, card_ref, instance_ref
from kankan import cards, instances, instancestate
from kankan.cards import InstanceActor, Record
from kankan.instancestate import InstanceState, load_state, update_state
from kankan.project import Project
from tests.helpers import MemoryState, bind_project

NAME = "impl-claude-1"
TYPE = "claude-opus55-high"
CARD = "a" * 24


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    monkeypatch.setattr(instances, "KILL_GRACE", 0.5)  # processes that ignore SIGTERM would cost 5 s each
    return bind_project(git_repo, fake_trello, monkeypatch)


def make(project, name=NAME, agent_type=TYPE):
    """The instance exists, as the dispatcher creates it: its ref with ``session: null``."""
    instances.create(project, name, agent_type)


def occupy(project, name=NAME, **pids):
    if project.refs.read(instance_ref(name)) is None:
        make(project, name)
    return instances.occupy(project, name, pids or None)


def die(lease, project=None, **proc):
    """The holder dies: the flock goes away but the instance ref stays."""
    os.close(lease.fd)
    if proc:
        instances.write_proc(project, lease.instance, reset=True, **proc)


def store(project, card_id, **fields):
    record = Record(card=card_id, short=card_id[:8], stage="impl", **fields)
    project.refs.create(card_ref(card_id), project.refs.write_blob(record.to_dict()))
    return card_id


def session_of(project, card_id):
    return Record.from_blob(project.refs.read(card_ref(card_id)).meta).session


# ---------------------------------------------------------------- names (§4.1)

@pytest.mark.parametrize("name", ["analysis-claude-1", "impl-codex-12", "review-claude-3", "integration-claude-1",
                                  "impl-a1b2-9"])
def test_valid_names(name):
    assert instances.NAME_RE.match(name)
    assert instances.parse_name(name)[0] in instances.PHASES


@pytest.mark.parametrize("name", ["claude-1", "claude-qa", "impl-claude-0", "impl-claude-01", "impl-Claude-1",
                                  "impl--1", "impl-claude", "qa-claude-1", "impl-claude-opus55-1", "impl-1-1",
                                  "Impl-claude-1", "impl-claude-1\n", "impl/claude-1", ""])
def test_invalid_names(name):
    assert not instances.NAME_RE.match(name)
    with pytest.raises(KankanError) as exc:
        instances.parse_name(name)
    assert exc.value.status == Status.USAGE_ERROR


def test_parse_name():
    assert instances.parse_name("integration-claude-12") == ("integration", "claude", 12)


def test_next_name_is_the_lowest_free_number(project):
    assert instances.next_name(project.refs, "impl", "claude") == "impl-claude-1"
    make(project, "impl-claude-1")
    make(project, "impl-claude-3")
    assert instances.next_name(project.refs, "impl", "claude") == "impl-claude-2"
    make(project, "impl-claude-2")
    assert instances.next_name(project.refs, "impl", "claude") == "impl-claude-4"
    assert instances.next_name(project.refs, "impl", "codex") == "impl-codex-1"  # another harness
    assert instances.next_name(project.refs, "review", "claude") == "review-claude-1"  # another phase


def test_next_name_rejects_a_phase_or_harness_that_makes_no_name(project):
    for phase, harness in (("qa", "claude"), ("impl", "Claude"), ("impl", "claude-opus"), ("impl", "")):
        with pytest.raises(KankanError) as exc:
            instances.next_name(project.refs, phase, harness)
        assert exc.value.status == Status.USAGE_ERROR


def test_next_name_ignores_a_malformed_instance_blob(project):
    oid = project.refs.write_blob({"schema": 1})  # another schema: the listing must not raise
    project.refs.create(instance_ref("impl-claude-1"), oid)
    assert instances.next_name(project.refs, "impl", "claude") == "impl-claude-2"


# ---------------------------------------------------------------- the ref (§4.2)

def test_created_ref_has_no_session(project):
    value = instances.create(project, "review-codex-2", "codex-gpt61sol-high")
    assert project.refs.read(instance_ref("review-codex-2")).oid == value.oid
    meta = value.meta
    assert meta["schema"] == 2 and meta["instance"] == "review-codex-2" and meta["phase"] == "review"
    assert meta["harness"] == "codex" and meta["type"] == "codex-gpt61sol-high"
    assert meta["session"] is None and meta["boot_id"] is None and meta["host"]
    assert meta["created"].endswith("Z")
    assert instances.liveness(project, "review-codex-2") == "free"
    with pytest.raises(KankanError) as exc:
        instances.create(project, "review-codex-2", "codex-gpt61sol-high")
    assert exc.value.status == Status.ALREADY_CLAIMED


def test_new_blob_is_what_the_dispatcher_creates_in_its_assignment():
    blob = instances.new_blob("analysis-claude-4", "claude-opus55-high")
    assert blob["session"] is None and blob["phase"] == "analysis" and blob["harness"] == "claude"
    assert blob["type"] == "claude-opus55-high" and blob["schema"] == 2


# ---------------------------------------------------------------- occupation (§4.2)

def test_occupy_needs_the_instance_ref(project):
    with pytest.raises(KankanError) as exc:
        instances.occupy(project, NAME)
    assert exc.value.status == Status.CONFIG_ERROR  # the supervisor does not restart a launcher refused like this
    assert project.refs.read(instance_ref(NAME)) is None


def test_occupy_takes_the_lease_and_records_its_identity(project):
    make(project)
    before = project.refs.read(instance_ref(NAME))
    lease = instances.occupy(project, NAME, {"supervisor": os.getpid()})
    value = project.refs.read(instance_ref(NAME))
    assert value.oid == lease.ref_oid != before.oid
    assert lease.instance == NAME and lease.phase == "impl" and lease.harness == "claude" and lease.type == TYPE
    assert len(lease.session) == 32 and int(lease.session, 16) >= 0
    assert value.meta["session"] == lease.session and value.meta["boot_id"] == procutil.boot_id()
    assert value.meta["type"] == TYPE and value.meta["created"] == before.meta["created"]
    assert value.meta["host"] and value.meta["phase"] == "impl"
    proc = instances.read_proc(project, NAME)
    assert proc["launcher"]["pid"] == os.getpid() and proc["supervisor"]["pid"] == os.getpid()
    assert proc["boot_id"] == procutil.boot_id()
    assert lease.actor() == InstanceActor(NAME, lease.ref_oid)
    assert instances.liveness(project, NAME) == "alive"
    assert any(e["event"] == "instance_acquired" for e in auditlog.read(project.paths))


def test_occupy_makes_no_trello_call(project, monkeypatch):
    make(project)
    monkeypatch.setattr(project, "trello", None)  # any use of the client would fail
    monkeypatch.setattr(project, "board", None)
    assert instances.occupy(project, NAME).instance == NAME


def test_occupy_rotates_session_and_fences_old(project, fake_trello):
    first = occupy(project)
    active = store(project, CARD, holder=NAME, held="active", session=first.session, assignment="x" * 16)
    assigned = store(project, "b" * 24, holder=NAME, held="assigned", assignment="y" * 16)
    other = store(project, "c" * 24, holder="impl-claude-2", held="active", session="other-session")
    unheld = store(project, "d" * 24)
    untouched = {key: project.refs.read(card_ref(key)).oid for key in (assigned, other, unheld)}
    assert session_of(project, assigned) is None
    die(first)

    second = instances.occupy(project, NAME)

    assert second.session != first.session and second.ref_oid != first.ref_oid
    assert session_of(project, active) == second.session  # the held=active record follows the new session
    assert session_of(project, assigned) is None  # held=assigned: session stays null until activation
    assert {key: project.refs.read(card_ref(key)).oid for key in untouched} == untouched  # no other record touched
    assert session_of(project, other) == "other-session"
    # the old session is fenced out: a transaction of the old lease is refused, the new lease's goes through
    raw = fake_trello.add_card(project.cfg.lists["impl"], "Task")
    card = project.board.card(raw["id"], cards.LIVE)
    held = Record(card=card.id, short=card.short, stage="impl", holder=NAME, held="active", session=second.session)
    project.refs.create(card_ref(card.id), project.refs.write_blob(held.to_dict()))
    expect = project.refs.read(card_ref(card.id))
    released = Record.from_blob(expect.meta).evolve(holder=None, assignment=None, held=None, session=None)
    with pytest.raises(KankanError) as exc:
        cards.transition(project, first.actor(), card, expect, released, None, "done")
    assert exc.value.status == Status.NOT_OWNER
    assert cards.transition(project, second.actor(), card, expect, released, None, "done").written


def test_occupy_one_transaction_leaves_everything_when_a_record_changes(project, monkeypatch):
    first = occupy(project)
    store(project, CARD, holder=NAME, held="active", session=first.session)
    die(first)
    before = project.refs.read(instance_ref(NAME)).oid
    real = project.refs.transaction
    changed = []

    def racing(ops):
        if not changed:  # a writer changes the record between our read and our transaction
            changed.append(True)
            value = project.refs.read(card_ref(CARD))
            newer = Record.from_blob(value.meta).evolve(review_seq=9)
            assert real([Update(card_ref(CARD), project.refs.write_blob(newer.to_dict()), value.oid)])
        return real(ops)

    monkeypatch.setattr(project.refs, "transaction", racing)
    with pytest.raises(KankanError) as exc:
        instances.occupy(project, NAME)
    assert exc.value.status == Status.NEEDS_RECONCILIATION
    assert project.refs.read(instance_ref(NAME)).oid == before  # the instance ref was not replaced either
    assert instances.liveness(project, NAME) == "dead"  # and the flock was given back


def test_malformed_card_record_is_skipped_by_occupation(project):
    first = occupy(project)
    project.refs.create(card_ref("e" * 24), project.refs.write_blob({"schema": 1, "card": "e" * 24}))
    active = store(project, CARD, holder=NAME, held="active", session=first.session)
    die(first)
    second = instances.occupy(project, NAME)
    assert session_of(project, active) == second.session


def test_live_instance_never_recovered(project):
    lease = occupy(project)
    assert instances.liveness(project, NAME) == "alive"
    with pytest.raises(KankanError) as exc:
        instances.occupy(project, NAME)
    assert exc.value.status == Status.CONFIG_ERROR
    assert project.refs.read(instance_ref(NAME)).oid == lease.ref_oid


def test_release_nulls_the_session_and_keeps_the_ref(project):
    lease = occupy(project)
    instances.release(project, lease)
    value = project.refs.read(instance_ref(NAME))
    assert value is not None and value.meta["session"] is None and value.meta["type"] == TYPE
    assert instances.liveness(project, NAME) == "free"
    with pytest.raises(KankanError) as exc:  # the released session is fenced like a replaced one
        instances.verify_owner(project, NAME, lease.session)
    assert exc.value.status == Status.NOT_OWNER
    assert instances.occupy(project, NAME).instance == NAME  # and the instance is occupied again


def test_release_leaves_a_lease_taken_over_meanwhile(project):
    lease = occupy(project)
    taken = project.refs.write_blob({**project.refs.read(instance_ref(NAME)).meta, "session": "f" * 32})
    assert project.refs.update(instance_ref(NAME), taken, lease.ref_oid)
    instances.release(project, lease)
    assert project.refs.read(instance_ref(NAME)).oid == taken
    assert instances.liveness(project, NAME) == "dead"  # a session whose launcher is gone, not ours to clear


def test_zombie_session_not_owner(project):
    lease = occupy(project)
    instances.verify_owner(project, NAME, lease.session)
    die(lease)
    assert instances.liveness(project, NAME) == "dead"
    new = instances.occupy(project, NAME)
    with pytest.raises(KankanError) as exc:
        instances.verify_owner(project, NAME, lease.session)
    assert exc.value.status == Status.NOT_OWNER
    assert instances.verify_owner(project, NAME, new.session).oid == new.ref_oid
    with pytest.raises(KankanError) as gone:
        instances.verify_owner(project, "impl-claude-9", new.session)
    assert gone.value.status == Status.NOT_OWNER


def test_boot_id_change_recovers(project):
    lease = occupy(project)
    os.close(lease.fd)
    proc_file = instances.proc_path(project.paths, NAME)
    data = json.loads(proc_file.read_text())
    data["boot_id"] = "another-boot"
    data["sid"] = 999999
    proc_file.write_text(json.dumps(data))
    instances.occupy(project, NAME)
    events = [e["event"] for e in auditlog.read(project.paths)]
    assert "instance_reboot" in events and "instance_recovered" in events


def test_first_occupation_recovers_nothing(project):
    occupy(project)
    events = [e["event"] for e in auditlog.read(project.paths)]
    assert "instance_recovered" not in events and "proc_missing" not in events


def test_flock_fd_not_inherited(project):
    assert os.get_inheritable(occupy(project).fd) is False


# ---------------------------------------------------------------- liveness (§4.2)

def test_liveness_states(project):
    assert instances.liveness(project, NAME) == "free"  # no ref
    make(project)
    assert instances.liveness(project, NAME) == "free"  # a ref whose session is null: never occupied
    lease = instances.occupy(project, NAME)
    assert instances.liveness(project, NAME) == "alive"  # the flock is held
    os.close(lease.fd)
    assert instances.liveness(project, NAME) == "dead"  # the ref names a session whose launcher is gone
    instances.write_proc(project, NAME, reset=True)
    data = instances.read_proc(project, NAME)
    survivor = subprocess.Popen(["sleep", "1000"])
    try:
        data["unavailable"] = [{"pid": survivor.pid, "start": procutil.start_time(survivor.pid)}]
        instances.proc_path(project.paths, NAME).write_text(json.dumps(data))
        assert instances.liveness(project, NAME) == "unavailable"  # processes of the recorded session survive
        survivor.kill()
        survivor.wait()
        assert instances.liveness(project, NAME) == "dead"  # they are gone: no longer unavailable
    finally:
        survivor.kill()
        survivor.wait()


def test_liveness_of_an_unreadable_ref_is_dead(project):
    project.refs.create(instance_ref(NAME), project.refs.write_blob({"schema": 1}))  # a blob of another schema
    assert instances.liveness(project, NAME) == "dead"  # never an exception: convergence asks for every holder


def test_liveness_of_a_name_that_is_no_instance_is_free_and_makes_no_file(project):
    for name in ("claude-1", "../impl-claude-1", "impl-claude-1\n"):
        assert instances.liveness(project, name) == "free"
    assert not (project.paths.kankan_dir / "instances").exists()


def test_a_process_record_that_is_not_an_object_is_no_record(project):
    make(project)
    path = instances.proc_path(project.paths, NAME)
    path.parent.mkdir(parents=True, exist_ok=True)
    for text in ("[]", "null", "{broken"):
        path.write_text(text)
        assert instances.read_proc(project, NAME) is None
        assert instances.liveness(project, NAME) == "free"  # no session, nothing recorded


def test_liveness_without_a_session_but_with_survivors_is_unavailable(project):
    make(project)
    survivor = subprocess.Popen(["sleep", "1000"])
    try:
        instances.write_proc(project, NAME, reset=True)
        data = instances.read_proc(project, NAME)
        data["unavailable"] = [{"pid": survivor.pid, "start": procutil.start_time(survivor.pid)}]
        instances.proc_path(project.paths, NAME).write_text(json.dumps(data))
        assert instances.liveness(project, NAME) == "unavailable"  # a replaced lease never frees a busy worktree
    finally:
        survivor.kill()
        survivor.wait()


def test_liveness_callable_drives_convergence(project, fake_trello):
    """``instances.liveness_of(project)`` is the ``liveness`` argument of ``cards.converge``: a record whose holder is
    alive is left to its launcher; once the launcher is gone the dispatcher follows the user's move of the card."""
    lease = occupy(project)
    raw = fake_trello.add_card(project.cfg.lists["review"], "Moved by the user")
    card = project.board.card(raw["id"], cards.LIVE)
    held = Record(card=card.id, short=card.short, stage="impl", holder=NAME, held="active", session=lease.session)
    project.refs.create(card_ref(card.id), project.refs.write_blob(held.to_dict()))
    actor = cards.AdminActor()

    def converge():
        return cards.converge(project, actor, cards.parse_records(project), project.board.snapshot(cards.LIVE),
                              liveness=instances.liveness_of(project), state=MemoryState())

    assert converge() == []
    die(lease)
    assert converge() == [cards.Event("followed", card.id, "review")]


def _hold_project_lock(repo, ready, seconds):
    from kankan.config import project_lock
    from kankan.config import discover
    with project_lock(discover(repo)):
        ready.set()
        time.sleep(seconds)


def test_liveness_serialized_with_occupation(project, git_repo):
    """A liveness probe must not grab the instance flock while an occupation holds the project lock."""
    instances.release(project, occupy(project))
    ctx = multiprocessing.get_context("fork")
    ready = ctx.Event()
    holder = ctx.Process(target=_hold_project_lock, args=(git_repo, ready, 1.0))
    holder.start()
    ready.wait(10)
    start = time.monotonic()
    assert instances.liveness(project, NAME) == "free"
    assert time.monotonic() - start >= 0.7
    holder.join()


def _occupy_worker(repo, barrier, queue, hold):
    instances.pane_sid = lambda: None
    project = Project.open(repo)
    barrier.wait()
    try:
        lease = instances.occupy(project, NAME)
        queue.put(lease.session)
        hold.wait(30)
    except KankanError as err:
        queue.put(err.status.value)


def test_parallel_occupation_has_one_winner(project, git_repo):
    make(project)
    ctx = multiprocessing.get_context("fork")
    barrier, queue, hold = ctx.Barrier(6), ctx.Queue(), ctx.Event()
    procs = [ctx.Process(target=_occupy_worker, args=(git_repo, barrier, queue, hold)) for _ in range(6)]
    for proc in procs:
        proc.start()
    results = [queue.get(timeout=60) for _ in procs]
    hold.set()
    for proc in procs:
        proc.join()
    winners = [r for r in results if r != Status.CONFIG_ERROR.value]
    assert len(winners) == 1 and results.count(Status.CONFIG_ERROR.value) == 5
    assert project.refs.read(instance_ref(NAME)).meta["session"] == winners[0]


# ---------------------------------------------------------------- recovering a dead predecessor (§4.2)

HELPER = """
import signal, subprocess, sys, time
subprocess.Popen(['sleep', '1000'])
subprocess.Popen([sys.executable, '-c', 'import signal,time;signal.signal(signal.SIGTERM,signal.SIG_IGN);time.sleep(1000)'])
print('ready', flush=True)
time.sleep(1000)
"""


def test_orphan_child_killed_before_reuse(project):
    lease = occupy(project)
    old = subprocess.Popen([sys.executable, "-c", HELPER], start_new_session=True, stdout=subprocess.PIPE, text=True)
    assert old.stdout.readline().strip() == "ready"
    die(lease, project, sid=old.pid, agent=old.pid)
    assert len(procutil.pids_in_session(old.pid)) == 3
    instances.occupy(project, NAME)
    old.wait(5)
    assert procutil.pids_in_session(old.pid) == []


def test_setsid_escapee_documented(project):
    lease = occupy(project)
    instances.ensure_worktree(project, NAME)
    escapee = subprocess.Popen(["sleep", "1000"], cwd=project.paths.worktree_root / NAME, start_new_session=True)
    try:
        die(lease, project, sid=999999)
        instances.occupy(project, NAME)
        assert escapee.poll() is None
        events = [e for e in auditlog.read(project.paths) if e["event"] == "instance_escapees"]
        assert events and escapee.pid in events[0]["pids"]
    finally:
        escapee.kill()
        escapee.wait()


RECOVER_FROM_CHILD = """
import os, sys
sys.path.insert(0, {root!r})
from kankan import instances
from kankan.project import Project
instances.KILL_GRACE = 0.5
project = Project.open({repo!r})
instances.pane_sid = lambda: os.getsid(0)
instances.write_proc(project, {name!r}, reset=True, sid=os.getsid(0))
lease = instances.occupy(project, {name!r})
print('acquired', lease.instance, flush=True)
"""


def test_recovery_excludes_own_ancestors(project, git_repo):
    lease = occupy(project)
    os.close(lease.fd)
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    child = RECOVER_FROM_CHILD.format(root=root, repo=str(git_repo), name=NAME)
    parent_script = ("import subprocess, sys, time\n"
                     "subprocess.Popen(['sleep', '1000'])\n"
                     f"r = subprocess.run([sys.executable, '-c', {child!r}], capture_output=True, text=True)\n"
                     "print(r.stdout.strip() or r.stderr[-500:], flush=True)\n"
                     "time.sleep(1000)\n")
    parent = subprocess.Popen([sys.executable, "-c", parent_script], start_new_session=True,
                              stdout=subprocess.PIPE, text=True)
    try:
        assert parent.stdout.readline().strip() == f"acquired {NAME}"
        assert parent.poll() is None
        assert procutil.pids_in_session(parent.pid) == [parent.pid]
    finally:
        parent.kill()
        parent.wait()


def test_survivor_marks_unavailable(project, monkeypatch):
    lease = occupy(project)
    die(lease, project, sid=999999)
    monkeypatch.setattr(procutil, "terminate_session", lambda sid, exclude, grace=5.0: [os.getpid()])
    with pytest.raises(KankanError) as exc:
        instances.occupy(project, NAME)
    assert exc.value.status == Status.CONFIG_ERROR
    assert instances.liveness(project, NAME) == "unavailable"  # the flock is given back, the survivors are recorded
    # the old session is fenced all the same: the rotation comes before the kill, and the instance is nobody's now
    assert project.refs.read(instance_ref(NAME)).oid != lease.ref_oid
    with pytest.raises(KankanError) as fenced:
        instances.verify_owner(project, NAME, lease.session)
    assert fenced.value.status == Status.NOT_OWNER


TAKE_PROJECT_LOCK = """
import sys
sys.path.insert(0, {root!r})
from kankan.config import project_lock
from kankan.errors import KankanError
from kankan.config import discover
try:
    with project_lock(discover({repo!r}), timeout=1):
        print('taken')
except KankanError:
    print('held')
"""


def takes_the_project_lock(repo):
    """Whether a new process (a forked one would inherit the in-process record of a lock held here) can take the
    project lock within a second."""
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    code = TAKE_PROJECT_LOCK.format(root=root, repo=str(repo))
    return subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30).stdout.strip()


def test_occupy_fences_first_and_kills_outside_the_project_lock(project, git_repo, monkeypatch):
    """The ref and the held=active records rotate under the project lock; the lock is then released (the flock stays,
    so probes see the instance alive) and the predecessor's processes are terminated without it (agents T§6.5)."""
    first = occupy(project)
    active = store(project, CARD, holder=NAME, held="active", session=first.session)
    old = subprocess.Popen([sys.executable, "-c", HELPER], start_new_session=True, stdout=subprocess.PIPE, text=True)
    assert old.stdout.readline().strip() == "ready"
    die(first, project, sid=old.pid, agent=old.pid)
    seen = {}
    real = procutil.terminate_session

    def terminate_and_look(sid, exclude, grace=5.0):
        try:
            instances.verify_owner(project, NAME, first.session)
            seen["old_session_fenced"] = False
        except KankanError as err:
            seen["old_session_fenced"] = err.status == Status.NOT_OWNER
        seen["record_session"] = session_of(project, active)
        seen["ref_session"] = project.refs.read(instance_ref(NAME)).meta["session"]
        seen["project_lock"] = takes_the_project_lock(git_repo)
        seen["liveness"] = instances.liveness(project, NAME)  # a probe during the kill: the flock is held
        seen["old_processes"] = len(procutil.pids_in_session(old.pid))
        return real(sid, exclude, grace=grace)

    monkeypatch.setattr(procutil, "terminate_session", terminate_and_look)
    second = instances.occupy(project, NAME)
    assert seen["old_session_fenced"] is True
    assert seen["ref_session"] == second.session != first.session and seen["record_session"] == second.session
    assert seen["project_lock"] == "taken"
    assert seen["liveness"] == "alive"
    assert seen["old_processes"] == 3  # still there when the old session was already fenced
    old.wait(5)
    assert procutil.pids_in_session(old.pid) == []  # and gone when occupy returned
    assert instances.read_proc(project, NAME)["launcher"]["pid"] == os.getpid()  # the new record, after the kill


def test_reused_sid_not_killed(project):
    lease = occupy(project)
    other = subprocess.Popen(["sleep", "1000"], start_new_session=True)
    try:
        os.close(lease.fd)
        data = json.loads(instances.proc_path(project.paths, NAME).read_text())
        data.update(sid=other.pid, sid_start=1)  # the recorded leader had another start time
        instances.proc_path(project.paths, NAME).write_text(json.dumps(data))
        instances.occupy(project, NAME)
        assert other.poll() is None
        assert any(e["event"] == "sid_reused" for e in auditlog.read(project.paths))
    finally:
        other.kill()
        other.wait()


def _recorded(project, name, *processes, boot_id=None):
    """A proc record of a dead launcher naming ``processes`` (pid, start time) as its unavailable survivors."""
    instances.write_proc(project, name, reset=True)
    data = instances.read_proc(project, name)
    data["unavailable"] = [{"pid": pid, "start": start} for pid, start in processes]
    if boot_id is not None:
        data["boot_id"] = boot_id
    instances.proc_path(project.paths, name).write_text(json.dumps(data))


def test_unavailable_kills_only_matching_boot_and_start_time(project):
    lease = occupy(project)
    os.close(lease.fd)
    mine = subprocess.Popen(["sleep", "1000"], start_new_session=True)
    recycled = subprocess.Popen(["sleep", "1000"], start_new_session=True)
    elsewhere = subprocess.Popen(["sleep", "1000"], start_new_session=True)
    try:
        # recycled: the recorded start time is not the one of the process that holds this PID now
        _recorded(project, NAME, (mine.pid, procutil.start_time(mine.pid)),
                  (recycled.pid, procutil.start_time(recycled.pid) - 1))
        assert instances.liveness(project, NAME) == "unavailable"
        assert instances.recover_dead(project, NAME, kill_alive=True) == []
        mine.wait(5)  # matching boot ID and start time: terminated
        assert recycled.poll() is None  # the PID was reused by another process: never killed
        # another boot: the PIDs mean nothing, nothing is killed
        _recorded(project, NAME, (elsewhere.pid, procutil.start_time(elsewhere.pid)), boot_id="another-boot")
        assert instances.recover_dead(project, NAME, kill_alive=True) == []
        assert elsewhere.poll() is None
        # the next occupation (the launcher's, AT§6.5) ends the survivors of an unavailable predecessor too
        _recorded(project, NAME, (elsewhere.pid, procutil.start_time(elsewhere.pid)))
        assert instances.liveness(project, NAME) == "unavailable"
        assert instances.occupy(project, NAME).instance == NAME
        elsewhere.wait(5)
        assert recycled.poll() is None
    finally:
        for process in (mine, recycled, elsewhere):
            process.kill()
            process.wait()


def test_recover_without_kill_reports_recorded_survivors_untouched(project):
    lease = occupy(project)
    os.close(lease.fd)
    survivor = subprocess.Popen(["sleep", "1000"], start_new_session=True)
    try:
        _recorded(project, NAME, (survivor.pid, procutil.start_time(survivor.pid)))
        assert instances.recover_dead(project, NAME) == [survivor.pid]
        assert survivor.poll() is None
        assert instances.liveness(project, NAME) == "unavailable"
    finally:
        survivor.kill()
        survivor.wait()


# ---------------------------------------------------------------- process data, running, held locks

def test_proc_record_holds_pane_tmux_session_identity_and_gave_up(project):
    from kankan.build import identity
    instances.write_proc(project, NAME, reset=True, supervisor=os.getpid(), launcher=os.getpid(), pane="%7",
                         tmux_session="kk-proj-impl-claude-1", identity=identity())
    proc = instances.read_proc(project, NAME)
    assert proc["boot_id"] == procutil.boot_id()
    assert proc["supervisor"] == proc["launcher"] == {"pid": os.getpid(), "start": procutil.start_time(os.getpid())}
    assert proc["pane"] == "%7" and proc["tmux_session"] == "kk-proj-impl-claude-1" and proc["identity"] == identity()
    assert "gave_up" not in proc
    # an update of the pids (or of one field) keeps the others
    instances.write_proc(project, NAME, agent=os.getpid())
    instances.write_proc(project, NAME, pane="%8")
    proc = instances.read_proc(project, NAME)
    assert proc["agent"]["pid"] == os.getpid() and proc["pane"] == "%8"
    assert proc["tmux_session"] == "kk-proj-impl-claude-1" and proc["identity"] == identity() and "launcher" in proc
    # `gave_up` (the supervisor's, cleared by `up` and `start`) and its time
    instances.write_proc(project, NAME, gave_up=True)
    proc = instances.read_proc(project, NAME)
    assert proc["gave_up"] is True and proc["gave_up_at"].endswith("Z") and proc["pane"] == "%8"
    assert not instances.supervisor_running(project, NAME)
    instances.write_proc(project, NAME, gave_up=False)
    proc = instances.read_proc(project, NAME)
    assert "gave_up" not in proc and "gave_up_at" not in proc and instances.supervisor_running(project, NAME)
    # an empty value removes a field; a pid of None removes that pid
    instances.write_proc(project, NAME, pane="", tmux_session="", identity={}, agent=None)
    proc = instances.read_proc(project, NAME)
    assert not {"pane", "tmux_session", "identity", "agent"} & set(proc) and "launcher" in proc
    # a recovery that records survivors keeps the rest of the record, and a new occupation starts a new one
    instances.write_proc(project, NAME, pane="%9", gave_up=True)
    instances.recover_dead(project, NAME)
    assert instances.read_proc(project, NAME)["pane"] == "%9"
    instances.write_proc(project, NAME, reset=True)
    assert set(instances.read_proc(project, NAME)) == {"boot_id"}


def test_running_reports_why_an_instance_counts_as_running(project):
    assert instances.running(project.paths, NAME) == []  # nothing recorded
    lease = occupy(project)
    assert instances.running(project.paths, NAME) == [instances.RUNNING_LOCK_HELD, f"pid {os.getpid()}"]
    os.close(lease.fd)
    assert instances.running(project.paths, NAME) == [f"pid {os.getpid()}"]  # recorded launcher still alive
    instances.write_proc(project, NAME, reset=True, launcher=None)
    assert instances.running(project.paths, NAME) == []
    data = instances.read_proc(project, NAME)
    data["launcher"] = {"pid": os.getpid(), "start": 1}  # a recycled PID
    data["boot_id"] = procutil.boot_id()
    instances.proc_path(project.paths, NAME).write_text(json.dumps(data))
    assert instances.running(project.paths, NAME) == []
    instances.proc_path(project.paths, NAME).write_text("[]")
    assert instances.running(project.paths, NAME) == [instances.RUNNING_RECORD_UNREADABLE]


def test_any_held_lists_instances_whose_flock_is_held(project):
    assert instances.any_held(project.paths) == []
    lease = occupy(project)
    make(project, "impl-claude-2")
    update_state(project.paths, "impl-claude-2", lambda state: None)  # its state lock file is no instance lock
    assert instances.any_held(project.paths) == [NAME]
    instances.release(project, lease)
    assert instances.any_held(project.paths) == []


def test_pane_sid_only_for_supervisor_led_session(monkeypatch):
    monkeypatch.delenv(instances.SUPERVISOR_ENV, raising=False)
    assert instances.pane_sid() is None
    monkeypatch.setenv(instances.SUPERVISOR_ENV, str(os.getpid()))
    if os.getsid(0) != os.getpid():
        assert instances.pane_sid() is None
    monkeypatch.setenv(instances.SUPERVISOR_ENV, str(os.getsid(0)))
    assert instances.pane_sid() == os.getsid(0)


def test_supervisor_running_needs_a_live_recorded_supervisor_that_has_not_given_up(project):
    assert not instances.supervisor_running(project, NAME)
    instances.write_proc(project, NAME, reset=True, supervisor=os.getpid())
    assert instances.supervisor_running(project, NAME)
    data = instances.read_proc(project, NAME)
    instances.proc_path(project.paths, NAME).write_text(json.dumps({**data, "gave_up": True}))
    assert not instances.supervisor_running(project, NAME)


# ---------------------------------------------------------------- the worktree (§4.5)

def test_ensure_worktree_is_detached_at_the_default_integration_tip(project):
    path = instances.ensure_worktree(project, NAME)
    assert path == project.paths.worktree_root / NAME and (path / ".git").exists()
    assert gitutil.out(path, ["rev-parse", "HEAD"]) == gitutil.out(project.paths.repo, ["rev-parse", "kankan-agents"])
    assert gitutil.run(path, ["symbolic-ref", "-q", "HEAD"], check=False).returncode != 0  # detached
    (path / "work.txt").write_text("kept\n")
    assert instances.ensure_worktree(project, NAME) == path  # kept across restarts
    assert (path / "work.txt").read_text() == "kept\n"


# ---------------------------------------------------------------- the agent's environment (§4.4)

def test_agent_env_from_the_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("KANKAN_INSTANCE", "review-codex-2")
    monkeypatch.setenv("KANKAN_SESSION", "s" * 32)
    monkeypatch.setenv("KANKAN_PROJECT", "/clone")
    monkeypatch.chdir(tmp_path)  # no worktree: the variables are enough
    assert instances.AgentEnv.from_environ() == ("review-codex-2", "s" * 32, "/clone")


def test_agent_env_missing(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(KankanError) as exc:
        instances.AgentEnv.from_environ()
    assert exc.value.status == Status.USAGE_ERROR and "KANKAN_INSTANCE" in exc.value.message


def test_agent_env_refuses_a_version_1_seat_name(monkeypatch, tmp_path):
    monkeypatch.setenv("KANKAN_INSTANCE", "claude-1")
    monkeypatch.setenv("KANKAN_SESSION", "s" * 32)
    monkeypatch.chdir(tmp_path)
    with pytest.raises(KankanError) as exc:
        instances.AgentEnv.from_environ()
    assert exc.value.status == Status.USAGE_ERROR


def test_agent_env_falls_back_to_the_file_in_the_worktrees_git_directory(project, monkeypatch):
    path = instances.ensure_worktree(project, NAME)
    instances.write_agent_file(project, NAME, "f" * 32, path)
    gitdir = gitutil.out(path, ["rev-parse", "--absolute-git-dir"])
    saved = json.loads((Path(gitdir) / "kankan-agent.json").read_text())
    assert saved["instance"] == NAME and saved["session"] == "f" * 32 and saved["project"] == str(project.paths.repo)
    assert "seat" not in saved
    assert not (path / "kankan-agent.json").exists()  # never in the working tree
    (path / "sub").mkdir()
    expected = (NAME, "f" * 32, str(project.paths.repo))
    assert instances.AgentEnv.from_environ(path) == expected
    assert instances.AgentEnv.from_environ(path / "sub") == expected  # any directory of the worktree
    monkeypatch.chdir(path)
    assert instances.AgentEnv.from_environ() == expected  # the current directory by default
    # the variables win when both exist
    monkeypatch.setenv("KANKAN_INSTANCE", "impl-claude-7")
    monkeypatch.setenv("KANKAN_SESSION", "e" * 32)
    assert instances.AgentEnv.from_environ(path)[:2] == ("impl-claude-7", "e" * 32)


def test_agent_file_is_private_to_its_worktree(project):
    path = instances.ensure_worktree(project, NAME)
    instances.write_agent_file(project, NAME, "f" * 32, path)
    for elsewhere in (project.paths.repo, project.paths.kankan_dir):  # the main checkout has its own git directory
        with pytest.raises(KankanError) as exc:
            instances.AgentEnv.from_environ(elsewhere)
        assert exc.value.status == Status.USAGE_ERROR


# ---------------------------------------------------------------- instance state (§4.6)

STATE_FIELDS = {"task", "assignment_hint", "launcher_state", "state", "signal", "label_causes", "comment_cursor",
                "verifications", "main_moved_count", "block_journal", "policy_seen", "verify_seen", "synced_with",
                "stop_requested",
                "suspend_requested", "delivery", "task_activity", "turn_ended_at", "status_last", "status_silent",
                "status_period", "screen_blocked", "prompt_cache", "prefix_written", "harness_prompt", "notes",
                "pending_forward", "worktree_blocked", "question_checkout", "limit_recovery", "overload"}


def test_state_has_the_fields_of_agents_technical_4_6(project):
    fields = {item.name for item in dataclasses.fields(InstanceState)}
    # `convergence_failures` is not in the table but convergence counts its failures in the actor's state (workflow T§19.2);
    # `attachment_cursor` (workflow T§20.3) is described with `comment_cursor` in the table's reused row;
    # `start_failures` is specified by assignment fallback T§2, which changes the table once consolidated
    assert fields == STATE_FIELDS | {"convergence_failures", "attachment_cursor", "start_failures",
                                     "stopped",  # agent-stops T§3.1, until consolidated
                                     "limit_episode",  # limit-reassign T§1, until consolidated
                                     "delivery_cleanup", "stop_comment", "stop_observation", "suspension_logged",
                                     "partner_command_at"}  # strong-weak T§7, until consolidated
    state = load_state(project.paths, NAME)  # no file: every field has its empty value
    assert state.task is None and state.launcher_state is None and state.state is None
    assert state.stop_requested is False and state.notes == {} and state.main_moved_count == 0


@pytest.mark.parametrize("saved,expected", [
    ({"agy_recovery": {"card": "old"}}, {"card": "old"}),
    ({"agy_recovery": {"card": "old"}, "limit_recovery": {"card": "new"}}, {"card": "new"}),
    ({"limit_recovery": {"card": "new"}}, {"card": "new"}),
    ({}, None),
], ids=["old-name", "both", "new-name", "none"])
def test_a_saved_quota_stall_survives_the_update(saved, expected):
    """auto-resume T§2 and §11: a saved ``agy_recovery`` is read as ``limit_recovery``."""
    assert InstanceState.from_dict(dict(saved)).limit_recovery == expected


def test_state_files_live_in_the_instances_directory(project):
    update_state(project.paths, NAME, lambda state: setattr(state, "launcher_state", "idle"))
    folder = project.paths.kankan_dir / "instances"
    assert json.loads((folder / f"{NAME}.state.json").read_text())["launcher_state"] == "idle"
    assert (folder / f"{NAME}.state.lock").exists()
    assert load_state(project.paths, NAME).launcher_state == "idle"
    assert not (project.paths.kankan_dir / "seats").exists()


def test_state_ignores_unknown_keys_and_a_name_that_is_no_instance(project):
    path = project.paths.kankan_dir / "instances" / f"{NAME}.state.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"launcher_state": "working", "pending_forward": {}, "qa_offer": None}))
    assert load_state(project.paths, NAME).launcher_state == "working"
    with pytest.raises(KankanError) as exc:
        load_state(project.paths, "../claude-1")
    assert exc.value.status == Status.USAGE_ERROR


def _state_worker(repo, field):
    project = Project.open(repo)
    for _ in range(50):
        def bump(state):
            state.verifications[field] = state.verifications.get(field, 0) + 1
        update_state(project.paths, NAME, bump)


def test_concurrent_state_updates_not_lost(project, git_repo):
    ctx = multiprocessing.get_context("fork")
    procs = [ctx.Process(target=_state_worker, args=(git_repo, f"p{i}")) for i in range(3)]
    for proc in procs:
        proc.start()
    for proc in procs:
        proc.join()
    assert load_state(project.paths, NAME).verifications == {"p0": 50, "p1": 50, "p2": 50}


def test_state_is_the_actor_state_of_convergence(project):
    """The label causes and the convergence failures an instance records survive in its state file."""
    def record(state):
        state.record_cause(CARD, "label-1", "question")
        state.record_cause(CARD, "label-2", "inactivity")
        assert state.count_failure(CARD) == 1 and state.count_failure(CARD) == 2
    update_state(project.paths, NAME, record)
    state = load_state(project.paths, NAME)
    assert state.cause(CARD, "label-1") == "question" and state.cause(CARD, "label-2") == "inactivity"
    assert state.cause(CARD, "label-3") is None and state.convergence_failures == {CARD: 2}
    update_state(project.paths, NAME, lambda st: (st.forget_cause(CARD, "label-1"), st.reset_failures(CARD)))
    state = load_state(project.paths, NAME)
    assert state.cause(CARD, "label-1") is None and state.cause(CARD, "label-2") == "inactivity"
    assert state.convergence_failures == {}
