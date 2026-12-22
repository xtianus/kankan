import os
import subprocess
import sys
import time

from kankan import procutil


def test_start_time_and_session():
    assert procutil.start_time(os.getpid()) > 0
    assert procutil.session_id(os.getpid()) == os.getsid(0)
    assert procutil.alive(os.getpid(), procutil.start_time(os.getpid()))
    assert not procutil.alive(os.getpid(), 1)
    assert len(procutil.boot_id()) >= 32


def test_terminate_session_kills_ignoring_child():
    script = ("import signal,subprocess,sys,time\n"
              "subprocess.Popen(['sleep','1000'])\n"
              "subprocess.Popen([sys.executable,'-c','import signal,time;signal.signal(signal.SIGTERM,signal.SIG_IGN);time.sleep(1000)'])\n"
              "time.sleep(1000)\n")
    leader = subprocess.Popen([sys.executable, "-c", script], start_new_session=True)
    time.sleep(0.5)
    members = procutil.pids_in_session(leader.pid)
    assert len(members) == 3
    survivors = procutil.terminate_session(leader.pid, exclude=set(), grace=0.5)
    leader.wait(5)
    assert survivors == []
    assert procutil.pids_in_session(leader.pid) == []


def test_ancestors_contains_parent():
    if os.getppid() > 1:
        assert os.getppid() in procutil.ancestors(os.getpid())
    assert 1 not in procutil.ancestors(os.getpid())


def test_subreaper_does_not_consume_owned_exit_status():
    code = '''
import subprocess,sys,time
from kankan import procutil
procutil.set_child_subreaper()
owned=subprocess.Popen([sys.executable,'-c','import time; time.sleep(.1); raise SystemExit(7)'])
parent=subprocess.Popen([sys.executable,'-c',"import subprocess; subprocess.Popen(['sleep','.05'])"])
parent.wait()
time.sleep(.2)
reaped=procutil.reap_adopted({owned.pid})
assert len(reaped) == 1 and reaped[0] not in (owned.pid, parent.pid), reaped
assert owned.wait() == 7
zombies=[pid for pid in procutil.all_pids() if procutil.parent_pid(pid) == __import__('os').getpid()
         and open(f'/proc/{pid}/stat').read().rsplit(')', 1)[1].split()[0] == 'Z']
assert zombies == [], zombies
'''
    result = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, timeout=5)
    assert result.returncode == 0, result.stderr


def test_reap_adopted_does_nothing_outside_a_subreaper():
    """A process that never called ``set_child_subreaper`` (an xdist worker running an in-process launcher) adopts no
    orphan: its exited children are its own, and their ``Popen`` keeps their exit status."""
    code = '''
import subprocess,sys,time
from kankan import procutil
child=subprocess.Popen([sys.executable,'-c','raise SystemExit(5)'])
time.sleep(.3)
assert procutil.reap_adopted(set()) == []
assert child.wait() == 5
'''
    result = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, timeout=5)
    assert result.returncode == 0, result.stderr


def test_freeze_tree_stops_and_thaws_the_agent_tree():
    """limit-reassign T§2: the agent and its descendants are stopped, then continued."""
    script = ("import subprocess,sys,time\n"
              "subprocess.Popen(['sleep','1000'])\n"
              "sys.stdout.write('ready\\n');sys.stdout.flush()\n"
              "time.sleep(1000)\n")
    agent = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, text=True)
    try:
        assert agent.stdout is not None and agent.stdout.readline() == "ready\n"
        frozen, reason = procutil.freeze_tree(agent.pid, procutil.start_time(agent.pid), keep=[], own={agent.pid},
                                              deadline=time.monotonic() + 5)
        assert reason is None and len(frozen) == 2
        assert all(procutil.stopped(pid) for pid, _ in frozen)
        procutil.thaw(frozen)
        time.sleep(0.1)
        assert not any(procutil.stopped(pid) for pid, _ in frozen)
    finally:
        procutil.terminate_agent_tree(agent.pid, procutil.start_time(agent.pid), grace=1, keep=[], own=set())
        agent.wait(5)


def test_freeze_tree_leaves_a_job_stopped_before_the_barrier_stopped():
    """Review 3 finding 3: a child suspended before the barrier is not signalled nor continued by the thaw."""
    script = ("import os,signal,subprocess,sys,time\n"
              "child=subprocess.Popen(['sleep','1000']);os.kill(child.pid,signal.SIGSTOP)\n"
              "sys.stdout.write('ready\\n');sys.stdout.flush()\n"
              "time.sleep(1000)\n")
    agent = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, text=True)
    try:
        assert agent.stdout is not None and agent.stdout.readline() == "ready\n"
        tree = procutil.agent_tree(agent.pid, procutil.start_time(agent.pid), keep=[], own={agent.pid})
        child = next(pid for pid, _ in tree if pid != agent.pid)
        assert procutil.stopped(child)
        frozen, reason = procutil.freeze_tree(agent.pid, procutil.start_time(agent.pid), keep=[], own={agent.pid},
                                              deadline=time.monotonic() + 5)
        assert reason is None and [pid for pid, _ in frozen] == [agent.pid]
        procutil.thaw(frozen)
        time.sleep(0.2)
        assert not procutil.stopped(agent.pid) and procutil.stopped(child)
    finally:
        procutil.terminate_agent_tree(agent.pid, procutil.start_time(agent.pid), grace=1, keep=[], own=set())
        agent.wait(5)


def test_freeze_tree_defers_on_a_busy_git_command():
    """A Git (or kankan) command in the tree may hold a lock: nothing stays stopped and the reason is given."""
    agent = subprocess.Popen(["bash", "-c", "exec -a git sleep 1000"])
    try:
        time.sleep(0.3)
        frozen, reason = procutil.freeze_tree(agent.pid, procutil.start_time(agent.pid), keep=[], own={agent.pid},
                                              deadline=time.monotonic() + 5)
        assert frozen == [] and "Git or kankan command" in reason
        time.sleep(0.1)
        assert not procutil.stopped(agent.pid)
    finally:
        agent.kill()
        agent.wait(5)


def test_busy_command_is_recognized_by_its_program():
    """A path argument ending in a directory named kankan is no kankan command; ``python -m kankan`` is."""
    plain = subprocess.Popen(["sleep", "1000", "/home/user/kankan"])
    module = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(1000)", "-m", "kankanx"])
    try:
        time.sleep(0.2)
        assert not procutil.busy_command(plain.pid) and not procutil.busy_command(module.pid)
        assert not procutil.busy_command(os.getpid())
    finally:
        for process in (plain, module):
            process.kill()
            process.wait(5)


def test_busy_command_recognizes_an_installed_kankan(tmp_path):
    """The console-script wrapper of an installed kankan (``python -c '... from kankan.cli import main ...'``) and a
    shell running a script named ``kankan`` are kankan commands."""
    script = tmp_path / "kankan"
    script.write_text("#!/bin/sh\nsleep 1000\n")
    script.chmod(0o755)
    wrapper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(1000)  # from kankan.cli import main",
                                "note", "x"])
    shell = subprocess.Popen([str(script)])
    git_child = subprocess.Popen(["env", "LC_ALL=C", "sh", "-c", "sleep 1000"])
    try:
        time.sleep(0.2)
        assert procutil.busy_command(wrapper.pid) and procutil.busy_command(shell.pid)
        assert not procutil.busy_command(git_child.pid)
    finally:
        for process in (wrapper, shell, git_child):
            process.kill()
            process.wait(5)
