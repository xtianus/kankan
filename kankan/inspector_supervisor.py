"""Attempt-scoped Inspector process supervision.

The caller supplies a control pipe and writes the authorization record before sending
one byte on that pipe.  The pipe must have no other writers.
"""

from __future__ import annotations

import os
import select
import signal
import subprocess
import time
from pathlib import Path
from typing import Any, ContextManager

from kankan import procutil
from kankan.config_io import atomic_write_json, file_lock, read_json

START_GRACE = 15.0
CLEANUP_GRACE = 10.0


def lock_attempt(folder: Path, timeout: float = START_GRACE) -> ContextManager[None]:
    return file_lock(folder / "supervisor.lock", timeout=timeout, what="Inspector launch lock")


def _direct_children() -> list[int]:
    with open(f"/proc/{os.getpid()}/task/{os.getpid()}/children") as handle:
        return [int(pid) for pid in handle.read().split()]


def _signal_and_reap(sig: int) -> bool:
    """Signal unreaped direct children before reaping, then report kernel ECHILD."""
    for pid in _direct_children():
        try:
            os.kill(pid, sig)
            if sig == signal.SIGTERM:
                os.kill(pid, signal.SIGCONT)
        except ProcessLookupError:
            pass
        try:
            os.waitpid(pid, os.WNOHANG)
        except ChildProcessError:
            pass
    try:
        os.waitid(os.P_ALL, 0, os.WEXITED | os.WNOHANG | os.WNOWAIT)
    except ChildProcessError:
        return True
    return False


def _cleanup() -> bool:
    start = time.monotonic()
    while time.monotonic() - start < CLEANUP_GRACE:
        sig = signal.SIGTERM if time.monotonic() - start < 1.0 else signal.SIGKILL
        if _signal_and_reap(sig):
            return True
        time.sleep(0.05)
    return _signal_and_reap(signal.SIGKILL)


def supervise(folder: Path, control: int, argv: list[str], cwd: str, deadline: float) -> int:
    """Run an authorized harness and write an identity-bound cleanup result.

    The authorization must contain pid, start, boot_id and generation. A stop
    record with the same generation revokes the authorization. The child uses
    this process's stdin, stdout, stderr and environment.
    """
    signal.signal(signal.SIGCHLD, signal.SIG_DFL)
    procutil.set_child_subreaper()
    os.set_inheritable(control, False)
    window = max(0.0, min(START_GRACE, deadline - time.time()))
    limit = time.monotonic() + window
    ready, _, _ = select.select([control], [], [], window)
    started = bool(ready) and os.read(control, 1) == b"S"
    with lock_attempt(folder, max(0.0, limit - time.monotonic())):
        auth: Any = read_json(folder / "supervisor.json", None)
        launch: Any = read_json(folder / "launch.json", None)
        revoked: Any = read_json(folder / "supervisor-stop.json", None)
        if not isinstance(auth, dict) or auth.get("pid") != os.getpid() \
                or auth.get("start") != procutil.start_time(os.getpid()) \
                or auth.get("boot_id") != procutil.boot_id() \
                or not isinstance(auth.get("generation"), str) or not isinstance(launch, dict) \
                or launch.get("generation") != auth["generation"] or launch.get("boot_id") != auth["boot_id"]:
            return 1
        ready_after_start, _, _ = select.select([control], [], [], 0)
        control_closed = bool(ready_after_start) and not os.read(control, 1)
        if not started or control_closed or time.monotonic() >= limit or time.time() >= deadline \
                or (isinstance(revoked, dict) and revoked.get("generation") == auth["generation"]):
            atomic_write_json(folder / "supervisor-result.json", {**auth, "clean": True, "exit_code": None})
            return 1
        try:
            child = subprocess.Popen(argv, cwd=cwd, close_fds=True)
        except OSError:
            atomic_write_json(folder / "supervisor-result.json", {**auth, "clean": True, "exit_code": None})
            return 1
    exit_code = None
    try:
        while time.time() < deadline:
            # Peek without reaping: its PID must remain reserved until cleanup signals it.
            event = os.waitid(os.P_PID, child.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
            if event is not None:
                exit_code = event.si_status if event.si_code == os.CLD_EXITED else -event.si_status
                break
            readable, _, _ = select.select([control], [], [], 0.1)
            if readable and not os.read(control, 1):
                break
            stop: Any = read_json(folder / "supervisor-stop.json", None)
            if isinstance(stop, dict) and stop.get("generation") == auth["generation"]:
                break
    finally:
        clean = _cleanup()
        atomic_write_json(folder / "supervisor-result.json", {**auth, "clean": clean, "exit_code": exit_code})
        os.close(control)
    return 0 if clean else 1


if __name__ == "__main__":
    import sys

    attempt, fd, cwd, deadline, *command = sys.argv[1:]
    raise SystemExit(supervise(Path(attempt), int(fd), command, cwd, float(deadline)))
