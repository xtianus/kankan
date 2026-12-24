from __future__ import annotations

import fcntl
import json
import os
import random
import signal
import stat
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path

import pytest

from kankan import suiteturns as st

ROOT = Path(__file__).resolve().parent.parent
NOW = 1_000_000.0
LONGEST = 7200.0


def ticket(seq, state="waiting", *, started=None, expected=100, limit=1800, mtime=0.0):
    if state is None:
        return st.SharedTicket(f"t-{seq:010d}-00000000.json", seq, None, 0.0, None, None, None, mtime)
    return st.SharedTicket(f"t-{seq:010d}-00000000.json", seq, state, 0.0, started, expected, limit, mtime)


def snap(*tickets, held=False):
    return st.Snapshot(tuple(sorted(tickets, key=lambda t: (t.seq, t.name))), held)


def decide(me, snapshot, seen, monotonic, now=NOW, longest=LONGEST):
    return st.decide(me.name, snapshot, seen, now, monotonic, longest)


# ---------------------------------------------------------------------- decide

def test_the_first_ticket_tries_and_the_next_waits():
    first, second = ticket(1), ticket(2)
    assert decide(first, snap(first, second), st.Observations(), 0) == "try"
    assert decide(second, snap(first, second), st.Observations(), 0) == "wait"


def test_foreign_ticket_keeps_its_place():
    foreign, mine = ticket(1, None), ticket(2)
    assert decide(mine, snap(foreign, mine), st.Observations(), 0) == "wait"


def test_a_running_ticket_blocks_until_it_expires():
    running, mine = ticket(1, "running", started=NOW - 100, limit=60), ticket(2)
    assert decide(mine, snap(running, mine, held=True), st.Observations(), 0) == "wait"
    expired = replace(running, started_at=NOW - 60 - 301)
    assert decide(mine, snap(expired, mine, held=True), st.Observations(), 0) == "overrun"
    assert decide(mine, snap(expired, mine), st.Observations(), 0) == "try"


def test_the_readers_longest_turn_limits_an_announced_limit():
    running, mine = ticket(1, "running", started=NOW - 700, limit=100000), ticket(2)
    assert decide(mine, snap(running, mine, held=True), st.Observations(), 0, longest=600) == "overrun"


def test_expiry_counts_from_the_first_sight_when_the_clock_disagrees():
    running, mine = ticket(1, "running", started=NOW, limit=1), ticket(2)
    seen = st.Observations()
    assert decide(mine, snap(running, mine, held=True), seen, 0) == "wait"
    assert decide(mine, snap(running, mine, held=True), seen, 302) == "overrun"


def test_an_unexplained_holder_expires_after_the_longest_turn():
    mine = ticket(1)
    seen = st.Observations()
    assert decide(mine, snap(mine, held=True), seen, 0, longest=100) == "wait"
    assert decide(mine, snap(mine, held=True), seen, 100, longest=100) == "wait"
    assert decide(mine, snap(mine, held=True), seen, 101, longest=100) == "overrun"


def test_a_free_turn_not_taken_passes_over_the_stale_tickets_at_once():
    stale_a, stale_b, mine = ticket(1), ticket(2), ticket(3)
    seen = st.Observations()
    assert decide(mine, snap(stale_a, stale_b, mine), seen, 0) == "wait"
    assert decide(mine, snap(stale_a, stale_b, mine), seen, 59) == "wait"
    assert decide(mine, snap(stale_a, stale_b, mine), seen, 60) == "try"
    assert seen.passed == {stale_a.name, stale_b.name}


def test_only_stale_tickets_are_passed_over_when_there_are_some():
    stale, alive, mine = ticket(1), ticket(2), ticket(3)
    seen = st.Observations()
    decide(mine, snap(stale, alive, mine), seen, 0)
    assert decide(mine, snap(stale, replace(alive, mtime=50), mine), seen, 50) == "wait"
    assert decide(mine, snap(stale, replace(alive, mtime=50), mine), seen, 60) == "wait"
    assert seen.passed == {stale.name}


def test_without_a_stale_ticket_one_is_passed_over_per_minute():
    first, second, mine = ticket(1), ticket(2), ticket(3)
    seen = st.Observations()

    def look(at):
        return decide(mine, snap(replace(first, mtime=at), replace(second, mtime=at), mine), seen, at)

    for at in range(0, 60, 10):
        assert look(at) == "wait"
    assert look(60) == "wait"
    assert seen.passed == {first.name}
    assert look(61) == "wait"
    assert seen.passed == {first.name}
    assert look(120) == "try"


def test_a_live_ticket_behind_stale_ones_gets_a_second_minute():
    stale, live, mine = ticket(1), ticket(2), ticket(3)
    seen = st.Observations()
    seen.passed.add(stale.name)

    def look(at):
        return decide(mine, snap(stale, replace(live, mtime=at), mine), seen, at)

    for at in range(0, 120, 10):
        assert look(at) == "wait"
    assert live.name not in seen.passed
    assert look(120) == "try"


def test_the_availability_time_restarts_after_an_interruption():
    first, mine = ticket(1), ticket(2)
    seen = st.Observations()
    decide(mine, snap(first, mine), seen, 0)
    decide(mine, snap(first, mine, held=True), seen, 30)
    assert decide(mine, snap(first, mine), seen, 70) == "wait"
    assert not seen.passed


def test_a_ticket_not_in_the_queue_waits():
    other = ticket(1)
    assert st.decide("gone", snap(other), st.Observations(), NOW, 0, LONGEST) == "wait"


# ---------------------------------------------------------------------- estimate

def test_estimate_counts_the_running_and_the_earlier_waiting():
    running = ticket(1, "running", started=NOW - 40, expected=100)
    ahead, mine, behind = ticket(2, expected=50), ticket(3, expected=20), ticket(4, expected=1000)
    assert st.estimate(mine.name, snap(running, ahead, mine, behind), NOW) == st.Estimate(3, 110, 130, False, False)


def test_estimate_assumes_30_seconds_without_history_and_for_foreign_tickets():
    foreign, mine = ticket(1, None), ticket(2, expected=None)
    assert st.estimate(mine.name, snap(foreign, mine), NOW) == st.Estimate(2, 30, 60, True, False)


def test_estimate_of_an_overdue_run():
    running, mine = ticket(1, "running", started=NOW - 200, expected=100), ticket(2, expected=10)
    assert st.estimate(mine.name, snap(running, mine), NOW) == st.Estimate(2, 100, 110, False, True)


def test_estimate_of_the_own_running_ticket():
    other = ticket(1, expected=500)
    mine = ticket(2, "running", started=NOW - 30, expected=100)
    assert st.estimate(mine.name, snap(other, mine), NOW) == st.Estimate(1, 0, 70, False, False)


def test_estimate_without_a_turn():
    assert st.estimate(None, snap(), NOW, 45) == st.Estimate(1, 0, 45, False, False)
    assert st.estimate("gone", snap(ticket(1)), NOW) == st.Estimate(1, 0, 30, True, False)


def test_suggested():
    assert st.suggested(30) == 45
    assert st.suggested(0) == 1
    assert st.suggested(3) == 5


# ---------------------------------------------------------------------- the simulation

class Runner:
    def __init__(self, seq, arrival, duration, pause):
        self.seq, self.arrival, self.duration, self.pause = seq, arrival, duration, pause
        self.name = f"t-{seq:010d}-00000000.json"
        self.seen = st.Observations()
        self.state = None  # None before arrival, "waiting", "running", "done"
        self.started = self.ran = None
        self.holds = False
        self.mtime = 0.0
        self.left = duration

    def paused(self, clock):
        return self.pause is not None and self.pause[0] <= clock < self.pause[1]

    def shared(self):
        return st.SharedTicket(self.name, self.seq, self.state, 0.0, self.started, 100, 1000, self.mtime)


def simulate(runners, rng, ticks=20000):
    holder = None
    order = []
    for clock in range(ticks):
        for runner in runners:
            if runner.state is None and runner.arrival == clock:
                runner.state, runner.mtime = "waiting", clock
        active = [r for r in runners if r.state in ("waiting", "running") and not r.paused(clock)]
        rng.shuffle(active)
        for runner in active:
            if clock - runner.mtime >= st.HEARTBEAT_SECONDS:
                runner.mtime = clock
            if runner.state == "running":
                runner.left -= 1
                if runner.left <= 0:
                    runner.state = "done"
                    if runner.holds:
                        holder = None
                continue
            queue = snap(*[r.shared() for r in runners if r.state in ("waiting", "running")], held=holder is not None)
            answer = st.decide(runner.name, queue, runner.seen, clock, clock, 1200)
            if answer == "try" and holder is None:
                holder, runner.holds = runner, True
            elif answer != "overrun":
                continue
            runner.state, runner.started, runner.ran, runner.mtime = "running", clock, clock, clock
            order.append(runner)
        together = [r for r in runners if r.state == "running" and r.pause is None]
        assert len(together) <= 1, f"two never-paused runners at {clock}"
        if all(r.state == "done" for r in runners):
            return order
    raise AssertionError(f"not all tickets ran: {[(r.seq, r.state) for r in runners]}")


@pytest.mark.parametrize("seed", range(200))
def test_random_queues_with_paused_runners(seed):
    rng = random.Random(seed)
    arrival = 0
    runners = []
    for seq in range(1, rng.randint(3, 8)):
        arrival += rng.randint(0, 40)
        pause = None
        if rng.random() < 0.35:
            begin = arrival + rng.randint(1, 100)
            pause = (begin, begin + rng.randint(1, 3000))
        runners.append(Runner(seq, arrival, rng.randint(5, 200), pause))
    order = simulate(runners, rng)
    calm = [r.seq for r in order if r.pause is None]
    assert calm == sorted(calm)


def test_a_paused_container_with_a_running_and_a_waiting_ticket():
    running = Runner(1, 0, 50, (10, 5000))
    waiting = Runner(2, 1, 50, (10, 5000))
    third, fourth = Runner(3, 2, 30, None), Runner(4, 3, 30, None)
    order = simulate([running, waiting, third, fourth], random.Random(1))
    assert [r.seq for r in order] == [1, 3, 4, 2]
    # expiry of the holder (limit 1000 + 300, capped at the reader's 1200) and one minute for the waiting one
    assert 1200 < third.ran <= 1200 + 60 + 15
    assert third.ran < fourth.ran < 1400


def test_stale_tickets_cost_one_minute_in_all():
    stuck = [Runner(seq, 0, 10, (0, 2000)) for seq in (1, 2, 3, 4)]
    live = Runner(5, 0, 10, None)
    simulate([*stuck, live], random.Random(3))
    assert live.ran <= 60 + 2 * st.HEARTBEAT_SECONDS


# ---------------------------------------------------------------------- files, locks and processes

@pytest.fixture
def turns(tmp_path):
    path = tmp_path / "turns"
    path.mkdir()
    return path


def mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


def test_folder_and_default(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    path = st.folder("~/.config/kankan//suitewarden/")
    assert path == tmp_path / ".config/kankan/suitewarden"
    assert st.is_default(path)
    assert not st.is_default(tmp_path / "other")


def test_default_folder_is_created_private_and_a_named_one_is_not(tmp_path):
    missing = tmp_path / "a" / "b"
    with pytest.raises(st.FolderError) as err:
        st.TurnFolder(missing)
    assert err.value.reason == "it does not exist"
    old = os.umask(0o022)
    try:
        st.TurnFolder(missing, create=True).close()
    finally:
        os.umask(old)
    assert mode(missing) == 0o700 and mode(missing.parent) == 0o700


def test_files_have_mode_0644_whatever_the_umask(turns):
    old = os.umask(0o077)
    try:
        folder = st.TurnFolder(turns)
        own = folder.add(10, 100)
        assert folder.try_turn()
    finally:
        os.umask(old)
    for name in ("queue.lock", "turn.lock", own.name):
        assert mode(turns / name) == 0o644, name
    assert (turns / own.name).stat().st_size == 512
    own.close()
    folder.close()


def test_add_snapshot_update_and_close(turns):
    folder = st.TurnFolder(turns)
    first, second = folder.add(None, 1800), folder.add(42, 1800)
    assert (first.seq, second.seq) == (1, 2)
    tickets = folder.snapshot().tickets
    assert [t.name for t in tickets] == [first.name, second.name]
    assert tickets[0].expected is None and tickets[0].state == "waiting" and tickets[1].expected == 42
    second.update("running", 1234.5)
    assert folder.snapshot().tickets[1].started_at == 1234.5
    assert not first.lost()
    first.close()
    first.close()
    assert [t.name for t in folder.snapshot().tickets] == [second.name]
    assert folder.add(1, 1).seq == 3


def test_a_lock_is_held_through_the_rename(turns, monkeypatch):
    real = os.rename
    locked = []

    def rename(source, target):
        real(source, target)
        fd = os.open(target, os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
            locked.append(False)
        except BlockingIOError:
            locked.append(True)
        finally:
            os.close(fd)

    monkeypatch.setattr(os, "rename", rename)
    st.TurnFolder(turns).add(1, 1).close()
    assert locked == [True]


def test_the_turn_is_exclusive(turns):
    one, two = st.TurnFolder(turns), st.TurnFolder(turns)
    assert one.try_turn()
    assert not two.try_turn()
    assert two.snapshot().turn_held
    one.release_turn()
    assert two.try_turn()
    assert one.snapshot().turn_held
    two.close()
    assert not one.snapshot().turn_held


def test_heartbeat_and_lost(turns, monkeypatch):
    folder = st.TurnFolder(turns)
    own = folder.add(1, 1)
    os.utime(turns / own.name, (1, 1))
    own.heartbeat()
    assert (turns / own.name).stat().st_mtime == 1
    monkeypatch.setattr(st, "HEARTBEAT_SECONDS", 0)
    own.heartbeat()
    assert (turns / own.name).stat().st_mtime > 1
    (turns / own.name).unlink()
    assert own.lost()
    own.close()


def test_only_dead_files_of_the_own_user_are_cleaned(turns):
    folder = st.TurnFolder(turns)
    dead = turns / "t-0000000007-deadbeef.json"
    unfinished = turns / ".new-cafecafe"
    dead.write_text("{}")
    unfinished.write_text("")
    other = turns / "note.txt"
    other.write_text("keep")
    assert folder.add(1, 1).seq == 1
    assert not dead.exists() and not unfinished.exists() and other.exists()


def test_contents_are_clamped_and_unknown_formats_are_foreign(turns):
    folder = st.TurnFolder(turns)
    held = []

    def forge(seq, text):
        path = turns / f"t-{seq:010d}-0000000{seq}.json"
        path.write_bytes(text if isinstance(text, bytes) else text.encode())
        fd = os.open(path, os.O_RDONLY)
        fcntl.flock(fd, fcntl.LOCK_EX)
        held.append(fd)

    good = {"format": 1, "state": "running", "created_at": 5, "started_at": 1e10, "expected_seconds": 10 ** 9,
            "limit_seconds": -3}
    forge(1, json.dumps(good))
    forge(2, json.dumps({**good, "format": 2}))
    forge(3, "not json at all")
    forge(4, b"[" * 5000)
    forge(5, json.dumps({**good, "expected_seconds": "rm -rf /"}))
    forge(6, b'{"format": 1, "state": "waiting", "created_at": NaN, "limit_seconds": 1}')
    forge(7, json.dumps({**good, "state": "running; echo"}))
    before = time.time()
    tickets = folder.snapshot().tickets
    for fd in held:
        os.close(fd)
    assert [t.seq for t in tickets] == [1, 2, 3, 4, 5, 6, 7]
    first = tickets[0]
    assert (first.expected, first.limit) == (86400, 1)
    assert before <= first.started_at <= time.time()
    assert all(t.foreign for t in tickets[1:])


def test_links_fifos_and_directories_are_not_tickets_and_not_locks(turns, tmp_path):
    folder = st.TurnFolder(turns)
    target = tmp_path / "target"
    target.write_text("{}")
    fd = os.open(target, os.O_RDONLY)
    fcntl.flock(fd, fcntl.LOCK_EX)
    (turns / "t-0000000001-aaaaaaaa.json").symlink_to(target)
    os.mkfifo(turns / "t-0000000002-bbbbbbbb.json")
    (turns / "t-0000000003-cccccccc.json").mkdir()
    assert folder.snapshot().tickets == ()
    assert folder.add(1, 1).seq == 1
    os.close(fd)
    (turns / "turn.lock").symlink_to(target)
    with pytest.raises(st.FolderError) as err:
        folder.try_turn()
    assert err.value.reason == "it cannot be locked"
    with pytest.raises(st.FolderError):
        folder.snapshot()
    (turns / "queue.lock").unlink()
    os.mkfifo(turns / "queue.lock")
    with pytest.raises(st.FolderError):
        folder.add(1, 1)
    assert target.read_text() == "{}"


def test_an_oversized_file_is_read_only_in_part(turns, monkeypatch):
    folder = st.TurnFolder(turns)
    path = turns / "t-0000000001-aaaaaaaa.json"
    path.write_bytes(b'{"format": 1, "x": "' + b"a" * 10_000_000 + b'"}')
    fd = os.open(path, os.O_RDONLY)
    fcntl.flock(fd, fcntl.LOCK_EX)
    sizes = []
    real = os.pread
    monkeypatch.setattr(os, "pread", lambda f, n, o: sizes.append(n) or real(f, n, o))
    assert folder.snapshot().tickets[0].foreign
    assert sizes and max(sizes) <= 4096
    os.close(fd)


def test_only_the_lowest_thousand_names_are_read(turns, monkeypatch):
    monkeypatch.setattr(st, "MAX_NAMES", 2)
    folder = st.TurnFolder(turns)
    owned = [folder.add(1, 1) for _ in range(3)]
    assert [t.seq for t in folder.snapshot().tickets] == [1, 2]
    for own in owned:
        own.close()


def test_a_held_queue_lock_makes_the_folder_unusable(turns, monkeypatch):
    monkeypatch.setattr(st, "QUEUE_TIMEOUT", 0.1)
    folder = st.TurnFolder(turns)
    fd = os.open(turns / "queue.lock", os.O_RDONLY)
    fcntl.flock(fd, fcntl.LOCK_EX)
    with pytest.raises(st.FolderError) as err:
        folder.add(1, 1)
    assert err.value.reason == "it cannot be locked"
    os.close(fd)


def test_the_folder_removed_during_a_wait(turns):
    folder = st.TurnFolder(turns)
    own = folder.add(1, 1)
    for path in turns.iterdir():
        path.unlink()
    turns.rmdir()
    assert own.lost()
    for call in (folder.snapshot, folder.try_turn, lambda: folder.add(1, 1)):
        with pytest.raises(st.FolderError) as err:
            call()
        assert err.value.reason == "it does not exist"
    own.close()


def test_the_default_folder_is_recreated(tmp_path):
    path = tmp_path / "default"
    folder = st.TurnFolder(path, create=True)
    for entry in path.iterdir():
        entry.unlink()
    path.rmdir()
    assert folder.add(1, 1).seq == 1


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores permissions")
def test_a_folder_that_cannot_be_written(turns):
    turns.chmod(0o500)
    try:
        with pytest.raises(st.FolderError) as err:
            st.TurnFolder(turns)
        assert err.value.reason == "it cannot be written"
        assert st.check(turns).problem == "it cannot be written"
    finally:
        turns.chmod(0o700)


def test_a_file_in_place_of_the_folder(tmp_path):
    path = tmp_path / "file"
    path.write_text("")
    with pytest.raises(st.FolderError) as err:
        st.TurnFolder(path)
    assert err.value.reason == "it cannot be written"
    assert st.check(path).problem == "it cannot be written"


HOLDER = """
import subprocess, sys, time
from pathlib import Path
from kankan import suiteturns as st
folder = st.TurnFolder(Path(sys.argv[1]))
ticket = folder.add(10, 100)
assert folder.try_turn()
child = subprocess.Popen(["sleep", "60"], close_fds=False)
print(child.pid, flush=True)
time.sleep(60)
"""


def python(code, *args, prefix=()):
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    return subprocess.Popen([*prefix, sys.executable, "-c", code, *args], env=env, stdout=subprocess.PIPE, text=True,
                            cwd="/")


def test_a_killed_holder_frees_its_ticket_and_turn_while_its_child_lives(turns):
    holder = python(HOLDER, str(turns))
    child = int(holder.stdout.readline())
    try:
        folder = st.TurnFolder(turns)
        assert folder.snapshot().turn_held and len(folder.snapshot().tickets) == 1
        holder.send_signal(signal.SIGKILL)
        holder.wait()
        os.kill(child, 0)
        assert folder.snapshot() == st.Snapshot((), False)
        assert folder.try_turn()
    finally:
        holder.kill()
        os.kill(child, signal.SIGKILL)


PARTICIPANT = """
import sys, time
from pathlib import Path
from kankan import suiteturns as st
folder = st.TurnFolder(Path(sys.argv[1]))
ticket = folder.add(1, 60)
print(ticket.name, flush=True)
seen = st.Observations()
while True:
    answer = st.decide(ticket.name, folder.snapshot(), seen, time.time(), time.monotonic(), 600)
    if answer == "try" and folder.try_turn():
        break
    ticket.heartbeat()
    time.sleep(0.05)
ticket.update("running", time.time())
log = open(sys.argv[2], "a")
print("start", ticket.name, file=log, flush=True)
time.sleep(0.4)
print("end", ticket.name, file=log, flush=True)
ticket.close()
folder.close()
"""


def run_queue(turns, log, prefixes):
    folder = st.TurnFolder(turns)
    assert folder.try_turn()  # held until all have their ticket
    names, processes = [], []
    for prefix in prefixes:
        process = python(PARTICIPANT, str(turns), str(log), prefix=prefix)
        processes.append(process)
        names.append(process.stdout.readline().strip())
    folder.release_turn()
    for process in processes:
        assert process.wait(timeout=30) == 0
    assert log.read_text().splitlines() == [f"{what} {name}" for name in names for what in ("start", "end")]


def test_participants_run_one_at_a_time_in_the_order_of_their_tickets(turns, tmp_path):
    run_queue(turns, tmp_path / "log", [(), (), ()])


def test_two_pid_namespaces_share_the_queue(turns, tmp_path):
    unshare = ("unshare", "-Upf")
    try:
        allowed = subprocess.run([*unshare, "true"], capture_output=True).returncode == 0
    except OSError:
        allowed = False
    if not allowed:
        pytest.skip("user namespaces are not allowed")
    run_queue(turns, tmp_path / "log", [(), unshare, ()])


# ---------------------------------------------------------------------- checks

def test_check(tmp_path, turns):
    assert st.check(turns).problem is None
    assert list(turns.iterdir()) == []
    missing = tmp_path / "missing"
    assert st.check(missing).problem == "it does not exist"
    assert not missing.exists()
    assert st.check(missing, create=True).problem is None
    assert mode(missing) == 0o700


def test_check_reports_a_lock_that_does_not_hold(turns, monkeypatch):
    monkeypatch.setattr(st.fcntl, "flock", lambda *args: None)
    assert st.check(turns).problem == "it cannot be locked"


@pytest.mark.parametrize("kind, network", [("ext4", None), ("nfs4", "nfs4"), ("fuse.sshfs", "fuse.sshfs"),
                                           ("cifs", "cifs")])
def test_check_reads_the_filesystem_of_the_longest_mount_point(turns, tmp_path, monkeypatch, kind, network):
    table = tmp_path / "mountinfo"
    point = str(turns.resolve()).replace(" ", "\\040")
    table.write_text("1 0 8:1 / / rw - ext4 /dev/a rw\n"
                     f"2 1 0:2 / {point} rw shared:1 - {kind} server rw\n"
                     f"3 1 0:3 / {point}-other rw - nfs server rw\n")
    monkeypatch.setattr(st, "MOUNTINFO", str(table))
    assert st.check(turns).network == network


def test_commands(tmp_path):
    assert st.commands(Path("/data/a b")) == ["mkdir -p '/data/a b'", "chmod 1777 '/data/a b'"]
