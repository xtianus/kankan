"""Linux process helpers based on /proc (start times, sessions, termination, PDEATHSIG)."""

from __future__ import annotations

import ctypes
import os
import re
import signal
import time
from typing import Any, Callable, Iterable, List, Mapping, Optional, Set

PR_SET_PDEATHSIG = 1


def boot_id() -> str:
    with open("/proc/sys/kernel/random/boot_id") as handle:
        return handle.read().strip()


def _stat_fields(pid: int) -> Optional[List[str]]:
    """Fields of /proc/<pid>/stat after the command name; index 0 is field 3 (state)."""
    try:
        with open(f"/proc/{pid}/stat") as handle:
            data = handle.read()
    except (FileNotFoundError, ProcessLookupError, PermissionError):
        return None
    return data[data.rindex(")") + 2:].split()


def start_time(pid: int) -> Optional[int]:
    fields = _stat_fields(pid)
    return int(fields[19]) if fields else None


def session_id(pid: int) -> Optional[int]:
    fields = _stat_fields(pid)
    return int(fields[3]) if fields else None


def parent_pid(pid: int) -> Optional[int]:
    fields = _stat_fields(pid)
    return int(fields[1]) if fields else None


def is_zombie(pid: int) -> bool:
    fields = _stat_fields(pid)
    return fields is None or fields[0] in ("Z", "X")


def alive(pid: Optional[int], started: Optional[int]) -> bool:
    """True if ``pid`` exists, is not a zombie and has the recorded start time."""
    if not pid:
        return False
    fields = _stat_fields(pid)
    if fields is None or fields[0] in ("Z", "X"):
        return False
    return started is None or int(fields[19]) == started


def all_pids() -> List[int]:
    return [int(name) for name in os.listdir("/proc") if name.isdigit()]


def pids_in_session(sid: int) -> List[int]:
    result = []
    for pid in all_pids():
        fields = _stat_fields(pid)
        if fields and int(fields[3]) == sid and fields[0] not in ("Z", "X"):
            result.append(pid)
    return result


def pids_with_env(entry: str) -> List[int]:
    """The processes that are not zombies whose environment holds ``entry`` (``NAME=value``) exactly; processes of
    other users, whose environment cannot be read, are left out."""
    wanted = entry.encode()
    result = []
    for pid in all_pids():
        try:
            with open(f"/proc/{pid}/environ", "rb") as handle:
                found = wanted in handle.read().split(b"\x00")
        except OSError:
            continue
        if found and not is_zombie(pid):
            result.append(pid)
    return result


def ancestors(pid: int) -> Set[int]:
    result = set()
    current = parent_pid(pid)
    while current and current not in result and current > 1:
        result.add(current)
        current = parent_pid(current)
    return result


def pids_with_cwd_under(path: str) -> List[int]:
    real = os.path.realpath(path)
    result = []
    for pid in all_pids():
        try:
            cwd = os.readlink(f"/proc/{pid}/cwd")
        except OSError:
            continue
        if (cwd == real or cwd.startswith(real + os.sep)) and not is_zombie(pid):
            result.append(pid)
    return result


def _signal_all(pids: Iterable[int], sig: int) -> None:
    """Send ``sig``; a ``SIGTERM`` is followed by ``SIGCONT``, so a stopped process receives it."""
    for pid in pids:
        try:
            os.kill(pid, sig)
            if sig == signal.SIGTERM:
                os.kill(pid, signal.SIGCONT)
        except (ProcessLookupError, PermissionError):
            pass


def _reap(pids: Iterable[int]) -> List[int]:
    reaped = []
    for pid in pids:
        try:
            child, _ = os.waitpid(pid, os.WNOHANG)
            if child:
                reaped.append(child)
        except ChildProcessError:
            pass
    return reaped


_SUBREAPER = False  # set by ``set_child_subreaper``: only then does ``reap_adopted`` collect anything


def set_child_subreaper() -> None:
    global _SUBREAPER
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(36, 1, 0, 0, 0) != 0:  # PR_SET_CHILD_SUBREAPER
        raise OSError(ctypes.get_errno(), 'prctl(PR_SET_CHILD_SUBREAPER) failed')
    _SUBREAPER = True


def reap_adopted(own: Set[int]) -> List[int]:
    """Reap the exited children of a child subreaper that are not in ``own``: the orphans it adopted. A process that is
    no subreaper has no adopted children, only its own, whose exit status their ``Popen`` must read: nothing is reaped
    (an in-process launcher in a test, beside a model check running in another thread)."""
    if not _SUBREAPER:
        return []
    try:
        # Peek only (WNOWAIT collects nothing): without any exited child there is nothing to scan /proc for.
        if os.waitid(os.P_ALL, 0, os.WEXITED | os.WNOHANG | os.WNOWAIT) is None:
            return []
    except ChildProcessError:
        return []
    return _reap(pid for pid in all_pids() if pid not in own and parent_pid(pid) == os.getpid())


def agent_tree(agent_pid: int, started: Optional[int], *, keep: List[str], own: Set[int]) -> list[tuple[int, int | None]]:
    """Snapshot identities in the agent tree and adopted orphans, excluding shared services and owned probes."""
    pids = all_pids()
    parents = {pid: parent_pid(pid) for pid in pids}
    protected = set(own) - {agent_pid}
    for pid in pids:
        try:
            with open(f'/proc/{pid}/cmdline', 'rb') as handle:
                command = handle.read().replace(b'\x00', b' ').decode('utf-8', 'replace')
            if any(re.search(pattern, command) for pattern in keep):
                protected.add(pid)
        except OSError:
            pass
    changed = True
    while changed:
        additions = {pid for pid, parent in parents.items() if parent in protected} - protected
        changed = bool(additions)
        protected.update(additions)
    roots = {pid for pid, parent in parents.items() if parent == os.getpid() and pid not in own}
    if alive(agent_pid, started):
        roots.add(agent_pid)
    changed = True
    while changed:
        additions = {pid for pid, parent in parents.items() if parent in roots} - roots
        changed = bool(additions)
        roots.update(additions)
    return [(pid, start_time(pid)) for pid in roots if pid not in protected and pid != os.getpid()
            and pid not in ancestors(os.getpid()) and alive(pid, start_time(pid))]


def terminate_agent_tree(agent_pid: int, started: Optional[int], *, grace: float, keep: List[str], own: Set[int]) -> List[int]:
    targets = agent_tree(agent_pid, started, keep=keep, own=own)
    _signal_all([pid for pid, _ in targets], signal.SIGTERM)
    deadline = time.monotonic() + grace
    while time.monotonic() < deadline and any(alive(pid, start) for pid, start in targets):
        _reap(pid for pid, _ in targets if pid not in own)
        time.sleep(.05)
    _signal_all([pid for pid, start in targets if alive(pid, start)], signal.SIGKILL)
    deadline = time.monotonic()+2
    while time.monotonic() < deadline and any(alive(pid, start) for pid, start in targets):
        _reap(pid for pid, _ in targets if pid not in own)
        time.sleep(.05)
    return [pid for pid, start in targets if alive(pid, start)]


def terminate_session(sid: int, exclude: Set[int], grace: float = 5.0) -> List[int]:
    """SIGTERM every process of session ``sid`` (except ``exclude``), then SIGKILL; return survivors."""
    def targets() -> list[int]:
        return [pid for pid in pids_in_session(sid) if pid not in exclude]

    pending = targets()
    if not pending:
        return []
    _signal_all(pending, signal.SIGTERM)
    deadline = time.monotonic() + grace
    while time.monotonic() < deadline:
        _reap(pending)
        if not targets():
            return []
        time.sleep(0.05)
    _signal_all(targets(), signal.SIGKILL)
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        _reap(pending)
        if not targets():
            return []
        time.sleep(0.05)
    return targets()


def terminate_pids(pids: Iterable[tuple[int, int | None]], grace: float = 5.0) -> List[int]:
    """SIGTERM then SIGKILL individual ``(pid, start_time)`` processes still matching; return survivors."""
    targets = [(pid, start) for pid, start in pids if alive(pid, start)]
    _signal_all([pid for pid, _ in targets], signal.SIGTERM)
    deadline = time.monotonic() + grace
    while time.monotonic() < deadline and any(alive(p, s) for p, s in targets):
        _reap(pid for pid, _ in targets)
        time.sleep(0.05)
    _signal_all([pid for pid, start in targets if alive(pid, start)], signal.SIGKILL)
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and any(alive(p, s) for p, s in targets):
        _reap(pid for pid, _ in targets)
        time.sleep(0.05)
    return [pid for pid, start in targets if alive(pid, start)]


# ---------------------------------------------------------------------- detached runners (strong-weak T§6.4, suite warden T§5)

def detached_identity() -> dict[str, Any]:
    """What a detached runner records of itself, so that it is found again whatever its PID means later."""
    me = os.getpid()
    return {"pid": me, "start": start_time(me), "sid": os.getsid(0), "boot_id": boot_id()}


def detached_session(runner: Any) -> List[int]:
    """The processes left in the session of ``runner`` (``detached_identity``) that are not zombies and started no
    earlier than it, so a session id reused since is never taken for the runner's. A runner of another boot has no
    process left: its identifiers mean nothing now."""
    if not isinstance(runner, Mapping) or not isinstance(runner.get("sid"), int):
        return []
    if runner.get("boot_id", boot_id()) != boot_id():
        return []
    return _not_older(pids_in_session(runner["sid"]), runner.get("start"))


def detached_members(runner: Any, marker: Optional[str]) -> List[int]:
    """Every process left of a detached runner: its session's, and those carrying ``marker`` (``NAME=value``) in their
    environment, which reaches the processes started in sessions of their own. The same pins apply."""
    found = set(detached_session(runner))
    if marker and isinstance(runner, Mapping) and runner.get("boot_id", boot_id()) == boot_id():
        found.update(_not_older(pids_with_env(marker), runner.get("start")))
    return sorted(found)


def _not_older(pids: Iterable[int], started: Any) -> List[int]:
    result = []
    for pid in pids:
        begun = start_time(pid)
        if begun is not None and (not isinstance(started, int) or begun >= started):
            result.append(pid)
    return result


def descendants(pid: int) -> Set[int]:
    """The children of ``pid``, their children and so on, zombies included."""
    children: dict[int, list[int]] = {}
    for other in all_pids():
        parent = parent_pid(other)
        if parent is not None:
            children.setdefault(parent, []).append(other)
    found: Set[int] = set()
    pending = [pid]
    while pending:
        for child in children.get(pending.pop(), []):
            if child not in found:
                found.add(child)
                pending.append(child)
    return found


def drain(members: Callable[[], Iterable[int]], rounds: int, grace: float) -> List[int]:
    """End every process ``members`` finds, looking again after each round for those started meanwhile (``SIGTERM``,
    the grace, ``SIGKILL``); returns the survivors."""
    for _ in range(rounds):
        left = list(members())
        if not left:
            return []
        terminate_pids([(pid, start_time(pid)) for pid in left], grace=grace)
    return list(members())


def set_pdeathsig(sig: int = signal.SIGKILL) -> None:
    """Ask the kernel to send ``sig`` to this process when its parent dies."""
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(PR_SET_PDEATHSIG, sig, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "prctl(PR_SET_PDEATHSIG) failed")


# ---------------------------------------------------------------------- the stop barrier (limit-reassign T§2)

# programs that must not be frozen mid-way: a kankan command (it may hold a kankan lock) or a Git command (it may hold a
# Git lock or be writing the worktree), recognized by the base name of ``argv[0]`` (and ``python -m kankan``)
BUSY_PROGRAMS = ("git", "kankan")


def arguments(pid: int) -> List[str]:
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as handle:
            raw = handle.read()
    except OSError:
        return []
    return [part.decode("utf-8", "replace") for part in raw.split(b"\x00") if part]


INTERPRETERS = ("sh", "bash", "dash", "zsh", "env")


def busy_command(pid: int) -> bool:
    """A Git or kankan command: ``argv[0]`` named ``git`` or ``kankan``; for an interpreter (a shell, ``env``,
    Python), its script named so, ``-m kankan``, or the console-script form of an installed kankan
    (``python -c '... from kankan.cli import main ...'``)."""
    args = arguments(pid)
    if not args:
        return False
    program = os.path.basename(args[0])
    if program in BUSY_PROGRAMS:
        return True
    if program not in INTERPRETERS and not program.startswith("python"):
        return False
    rest = args[1:]
    for index, arg in enumerate(rest):
        if arg == "-m" and index + 1 < len(rest):
            return rest[index + 1].split(".")[0] == "kankan"
        if arg == "-c" and index + 1 < len(rest):
            return "from kankan.cli import" in rest[index + 1]
        if arg.startswith("-") or "=" in arg:  # an option, or an assignment of ``env``
            continue
        name = os.path.basename(arg)
        if program == "env" and name not in BUSY_PROGRAMS:
            return busy_name(name, rest[index + 1:])
        return name in BUSY_PROGRAMS
    return False


def busy_name(program: str, rest: List[str]) -> bool:
    """``env``'s command: a busy program, or an interpreter running one."""
    if program.startswith("python") or program in INTERPRETERS:
        return any(os.path.basename(arg) in BUSY_PROGRAMS for arg in rest if not arg.startswith("-")) \
            or any(arg == "-m" and index + 1 < len(rest) and rest[index + 1].split(".")[0] == "kankan"
                   for index, arg in enumerate(rest))
    return False


def stopped(pid: int) -> bool:
    fields = _stat_fields(pid)
    return fields is not None and fields[0] in ("T", "t")


def _signal_pinned(pid: int, started: Optional[int], sig: int) -> bool:
    """Send ``sig`` to ``pid`` only while it is still the process started at ``started``: through a pidfd opened and
    checked first, so a reused PID never receives it. False when the process is gone or another one."""
    try:
        fd = os.pidfd_open(pid)
    except OSError:
        return False
    try:
        if not alive(pid, started):
            return False
        signal.pidfd_send_signal(fd, sig)
        return True
    except OSError:
        return False
    finally:
        os.close(fd)


def signal_pinned(pid: int, started: Optional[int], sig: int) -> bool:
    """``sig`` to ``pid`` only while it is the process started at ``started`` (a partner's runner, strong-weak T§6.4)."""
    return _signal_pinned(pid, started, sig)


def freeze_tree(agent_pid: int, started: Optional[int], *, keep: List[str], own: Set[int], deadline: float
                ) -> tuple[list[tuple[int, int | None]], Optional[str]]:
    """Stop the agent's process tree (limit-reassign T§2's writers) with ``SIGSTOP``: the root first, then its
    descendants and adopted processes; each identity is pinned while it is signalled. The tree is rescanned after
    every stop has been confirmed, until a scan finds no new process, so a child forked meanwhile is stopped too.
    A process already stopped (a suspended job) is not signalled and stays stopped afterwards.
    Returns ``(stopped, reason)``: the processes stopped here, and why the barrier failed (a busy kankan or Git command in
    the tree, a live process that cannot be signalled or does not stop, the deadline), in which case every process
    stopped here is continued again and the list is empty."""
    frozen: list[tuple[int, int | None]] = []
    seen: Set[int] = set()
    reason: Optional[str] = None
    try:
        while reason is None:
            fresh = [(pid, start) for pid, start in agent_tree(agent_pid, started, keep=keep, own=own)
                     if pid not in seen]
            if not fresh:
                break  # a scan after every stop was confirmed: the tree is complete
            fresh.sort(key=lambda item: item[0] != agent_pid)  # the root first
            for pid, start in fresh:
                seen.add(pid)
                if stopped(pid):  # a job stopped before the barrier: left stopped, never continued by ``thaw``
                    if busy_command(pid):
                        reason = f"process {pid} is running a Git or kankan command"
                        break
                    continue
                if _signal_pinned(pid, start, signal.SIGSTOP):
                    frozen.append((pid, start))
                elif alive(pid, start):
                    reason = f"process {pid} could not be stopped"
                    break
            for pid, start in frozen:
                while reason is None and alive(pid, start) and not stopped(pid):
                    if time.monotonic() > deadline:
                        reason = f"process {pid} did not stop"
                    time.sleep(0.01)
                if reason is None and alive(pid, start) and busy_command(pid):
                    reason = f"process {pid} is running a Git or kankan command"
            if reason is None and time.monotonic() > deadline:
                reason = "the agent's processes did not stop in time"
    except BaseException:
        thaw(frozen)
        raise
    if reason is not None:
        thaw(frozen)
        return [], reason
    return frozen, None


def thaw(frozen: Iterable[tuple[int, int | None]]) -> None:
    """Continue the processes ``freeze_tree`` stopped (those still the same process)."""
    for pid, start in frozen:
        _signal_pinned(pid, start, signal.SIGCONT)
