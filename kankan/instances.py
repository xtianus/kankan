"""Agent instances: names, leases, liveness, recovery of a dead predecessor, process data, the worktree and the agent's
environment (agents technical §4.1, §4.2, §4.4, §4.5).

An instance is named ``<phase>-<harness>-<n>``. Its ref ``refs/agent-instances/<instance>`` exists for as long as the
instance does: the dispatcher creates it with ``session: null`` (``new_blob``, ``create``) and removes it with the
instance. A launcher ``occupy``'s the instance: the flock ``instances/<instance>.lock`` is held for the launcher's life
and the ref gets a new session, which fences every earlier session (every agent command and every record transaction
verifies the ref's oid). Nothing here makes a Trello call.
"""

from __future__ import annotations

import fcntl
import os
import re
import secrets
import socket
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, ContextManager, Dict, List, Literal, Optional, Tuple, Union, cast

from kankan import build, clock, gitutil, procutil
from kankan.config import Paths, atomic_write_json, file_lock, project_lock, read_json
from kankan.errors import KankanError, Status
from kankan.refstore import INSTANCE_PREFIX, Op, RefStore, RefValue, Update, card_ref, instance_ref
from kankan import messages, worktrees
from kankan.cards import InstanceActor, Record, parse_records
from kankan.instancestate import instances_dir

if TYPE_CHECKING:
    from kankan.project import Project

PHASES = ("analysis", "impl", "review", "integration")
# agents technical §4.1 (``\Z`` and not ``$``, which would also match before a trailing newline)
NAME_RE = re.compile(r"^(analysis|impl|review|integration)-[a-z][a-z0-9]*-[1-9][0-9]*\Z")
KILL_GRACE = 5.0

Liveness = Literal["alive", "free", "unavailable", "dead"]


@dataclass
class Lease:
    """The occupation of an instance by this process: the flock ``fd`` and the session in the instance ref at ``ref_oid``."""
    instance: str
    phase: str
    harness: str
    type: str  # the instance's agent type, as its ref records it
    session: str
    ref_oid: str
    fd: int

    def actor(self) -> InstanceActor:
        """The actor of this lease for ``cards.transition`` and ``cards.converge``."""
        return InstanceActor(self.instance, self.ref_oid)


# ---------------------------------------------------------------------- names (§4.1)

def parse_name(name: str) -> Tuple[str, str, int]:
    """``(phase, harness, n)`` of an instance name; ``usage_error`` when it is not one (a version-1 seat name such as
    ``claude-1`` included)."""
    if not isinstance(name, str) or not NAME_RE.match(name):
        raise KankanError(Status.USAGE_ERROR, f"invalid instance: {name!r}")
    phase, harness, number = name.split("-")
    return phase, harness, int(number)


def next_name(store: RefStore, phase: str, harness: str) -> str:
    """The name of a new instance of ``harness`` in ``phase``: the lowest ``n`` for which no
    ``refs/agent-instances/<name>`` exists (the caller holds the project lock)."""
    parse_name(f"{phase}-{harness}-1")
    taken = {ref[len(INSTANCE_PREFIX):] for ref in store.list_raw(INSTANCE_PREFIX)}
    number = 1
    while f"{phase}-{harness}-{number}" in taken:
        number += 1
    return f"{phase}-{harness}-{number}"


# ---------------------------------------------------------------------- the ref (§4.2)

def new_blob(name: str, agent_type: str, *, session: Optional[str] = None, boot_id: Optional[str] = None,
             created: Optional[str] = None) -> dict[str, Any]:
    """The blob of an instance ref: the dispatcher creates it with ``session: null`` in its assignment transaction (agents
    technical §6.4), a launcher's occupation replaces it with a session and its boot ID."""
    phase, harness, _ = parse_name(name)
    return {"schema": 2, "instance": name, "phase": phase, "harness": harness, "type": agent_type, "session": session,
            "host": socket.gethostname(), "boot_id": boot_id, "created": created or clock.iso(clock.now())}


def create(project: Project, name: str, agent_type: str) -> RefValue:
    """Create the ref of a new instance, with ``session: null`` (``already_claimed`` when it exists)."""
    oid = project.refs.write_blob(new_blob(name, agent_type))
    project.refs.create(instance_ref(name), oid)
    return project.refs.read_blob(oid)


# ---------------------------------------------------------------------- files and locks

def proc_path(paths: Paths, instance: str) -> Path:
    """``instances/<instance>.proc.json``: the process record (supervisor, launcher and agent with start times, the pane
    session, ``gave_up``)."""
    return instances_dir(paths) / f"{instance}.proc.json"


def _lock_path(paths: Paths, instance: str) -> Path:
    return instances_dir(paths) / f"{instance}.lock"


def _try_flock(paths: Paths, instance: str) -> Optional[int]:
    """Open the instance lock (non-inheritable) and try a non-blocking exclusive flock."""
    path = _lock_path(paths, instance)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None
    return fd


def _release_fd(fd: int) -> None:
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def any_held(paths: Paths) -> List[str]:
    """Instances whose lease flock is currently held by a launcher (no Project needed)."""
    held = []
    folder = instances_dir(paths)
    for lock in sorted(folder.glob("*.lock")) if folder.exists() else []:
        if not NAME_RE.match(lock.stem):  # `<instance>.state.lock`, `.block.lock`...: not the lease
            continue
        fd = os.open(lock, os.O_RDWR | os.O_CLOEXEC)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            held.append(lock.stem)
        else:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)
    return held


SUPERVISOR_ENV = "KANKAN_SUPERVISOR_PID"


def pane_sid() -> Optional[int]:
    """Session id of the kankan pane this process runs in, or None.

    Only a session whose leader is the kankan supervisor (tmux starts the pane command as a session leader) is
    recorded, so recovery can never target a session kankan did not create, such as the user's shell or a test runner.
    """
    supervisor = os.environ.get(SUPERVISOR_ENV, "")
    sid = os.getsid(0)
    if supervisor.isdigit() and int(supervisor) == sid:
        return sid
    return None


def held_records(project: Project, instance: str) -> dict[str, RefValue]:
    """The card records ``instance`` holds (card ID -> record); a record that cannot be read is skipped (``reconcile``
    reports it)."""
    return {card_id: value for card_id, value in parse_records(project).items()
            if isinstance(value, RefValue) and value.meta.get("holder") == instance}


# ---------------------------------------------------------------------- occupation (§4.2)

def recovery_lock(project: Project, name: str) -> ContextManager[None]:
    """Prevent replacement occupation while recovery targets the previous instance outside the project lock."""
    parse_name(name)
    return file_lock(project.paths.kankan_dir / f"instance-recovery-{name}.lock", what="instance recovery lock")


def occupy(project: Project, name: str, pids: Optional[dict[str, Any]] = None) -> Lease:
    with recovery_lock(project, name):
        return _occupy(project, name, pids)


def _occupy(project: Project, name: str, pids: Optional[dict[str, Any]]) -> Lease:
    """Occupy the instance ``name`` for the launcher of this process (agents technical §4.2, §6.5).

    Under the project lock: the flock (non-blocking; held until ``release``) and one ref transaction that replaces
    the instance ref with a new session, this boot's ID and this host, and rewrites the ``session`` of every record
    the instance holds with ``held=active`` (a record ``held=assigned`` keeps ``session: null`` until its activation,
    agents T§6.4). The old session is thereby fenced out. Then the project lock is released, the flock kept (so
    liveness probes and other occupations see the instance alive), and outside the lock a dead predecessor's
    processes are terminated (``recover_dead`` with ``kill_alive``: the session's processes and the recorded
    survivors of an ``unavailable`` predecessor, each checked against its boot ID and start time) before the
    launcher reuses the worktree; the process record is then rewritten. A kill never waits under the project lock.

    ``config_error`` (which the supervisor does not retry) when the instance does not exist, is alive elsewhere, or
    has processes that survive the kill (the flock is given back, the survivors stay recorded and ``liveness`` says
    ``unavailable``; the ref was rotated already, so the old session is fenced all the same);
    ``needs_reconciliation`` when a ref changed under the transaction. The flock is taken inside the project lock, as
    liveness probes do (``liveness``), so a probe never makes an occupation believe the instance is alive. No Trello
    call."""
    phase, harness, _ = parse_name(name)
    with project_lock(project.paths):
        from kankan import normalization_reset
        if name in normalization_reset.retiring_instances(project.refs):
            raise KankanError(Status.CONFIG_ERROR, messages.INSTANCE_IN_USE.format(instance=name))
        fd = _try_flock(project.paths, name)
        if fd is None:
            raise KankanError(Status.CONFIG_ERROR, messages.INSTANCE_IN_USE.format(instance=name))
        try:
            ref = instance_ref(name)
            current = project.refs.read(ref)
            if current is None:
                raise KankanError(Status.CONFIG_ERROR, messages.INSTANCE_NOT_REGISTERED.format(instance=name))
            recovering = current.meta.get("session") is not None or read_proc(project, name) is not None
            session = secrets.token_hex(16)
            meta = {key: value for key, value in current.meta.items() if key != "nonce"}
            meta.update(session=session, boot_id=procutil.boot_id(), host=socket.gethostname())
            oid = project.refs.write_blob(meta)
            ops: List[Op] = [Update(ref, oid, current.oid)]
            for card_id, value in held_records(project, name).items():
                if value.meta.get("held") == "active":
                    record = Record.from_blob(value.meta).evolve(session=session)
                    ops.append(Update(card_ref(card_id), project.refs.write_blob(record.to_dict()), value.oid))
            if not project.refs.transaction(ops):
                raise KankanError(Status.NEEDS_RECONCILIATION, messages.INSTANCE_REF_CHANGED.format(ref=ref))
        except BaseException:
            _release_fd(fd)
            raise
    try:
        if recovering:
            if recover_dead(project, name, kill_alive=True):
                raise KankanError(Status.CONFIG_ERROR, messages.INSTANCE_IN_USE.format(instance=name))
            project.log("instance_recovered", instance=name, old=current.oid, new=oid)
        info: dict[str, Any] = {"launcher": os.getpid(), "sid": pane_sid()}
        info.update(pids or {})
        # the identity is recorded here, so `doctor` sees the instance while its worktree is prepared (doctor
        # version T§1)
        write_proc(project, name, reset=True, identity=build.identity(), **info)
        project.log("instance_acquired", instance=name, session=session)
    except BaseException:
        _release_fd(fd)
        raise
    return Lease(instance=name, phase=phase, harness=harness, type=str(meta.get("type", "")), session=session,
                 ref_oid=oid, fd=fd)


def release(project: Project, lease: Lease) -> None:
    """Give the lease back, at a launcher's exit: the instance ref stays (it lives as long as the instance, which the
    dispatcher removes) with its session cleared, so the released session is fenced and the instance is ``free``; a
    ref replaced meanwhile (``instance recover``, another occupation) is left alone. Then the flock is released."""
    try:
        with project_lock(project.paths):
            ref = instance_ref(lease.instance)
            current = project.refs.read(ref)
            if current is not None and current.oid == lease.ref_oid:
                meta = {key: value for key, value in current.meta.items() if key != "nonce"}
                meta["session"] = None
                project.refs.update(ref, project.refs.write_blob(meta), current.oid)
            project.log("instance_released", instance=lease.instance, session=lease.session)
    finally:
        _release_fd(lease.fd)


def verify_owner(project: Project, instance: str, session: str) -> RefValue:
    """The instance ref when it names ``session``; ``not_owner`` otherwise (the session was replaced, or released)."""
    value = project.refs.read(instance_ref(instance))
    if value is None or value.meta.get("session") != session:
        raise KankanError(Status.NOT_OWNER, messages.INSTANCE_NOT_OWNER.format(instance=instance))
    return value


# ---------------------------------------------------------------------- the worktree (§4.5)

def ensure_worktree(project: Project, instance: str) -> Path:
    """The instance's worktree ``<worktree_root>/<project>/<instance>``, created detached at the default integration
    branch's tip at the instance's first start and kept across restarts."""
    parse_name(instance)
    path = project.paths.worktree_root / instance
    if path.exists() or path.is_symlink():
        if worktrees.registered_linked(project.paths.repo, path):
            return path
        raise KankanError(Status.NEEDS_RECONCILIATION, messages.INSTANCE_WORKTREE_UNREGISTERED.format(path=path))
    gitutil.run(project.paths.repo, ["worktree", "prune"])
    path.parent.mkdir(parents=True, exist_ok=True)
    gitutil.run(project.paths.repo, ["worktree", "add", "--detach", str(path), project.cfg.integration_branch])
    return path


# ---------------------------------------------------------------------- process data and recovery

def read_proc(project: Project, instance: str) -> Optional[dict[str, Any]]:
    try:
        data = read_json(proc_path(project.paths, instance), None)
    except ValueError:
        return None
    return cast("dict[str, Any]", data) if isinstance(data, dict) else None


def write_proc(project: Project, instance: str, reset: bool = False, *, pane: Optional[str] = None,
               tmux_session: Optional[str] = None, identity: Optional[dict[str, Any]] = None,
               gave_up: Optional[bool] = None, **pids: Optional[int]) -> None:
    """Change the process record ``instances/<instance>.proc.json`` (agents technical §4.2): the boot ID is always
    set, and what is not named is kept (``reset`` starts a new record).

    ``supervisor``, ``launcher`` and ``agent`` take a pid and record it with its start time (``None`` removes it);
    ``sid`` takes the pane's session ID and records its leader's start time. ``pane`` (the tmux pane ID),
    ``tmux_session`` and ``identity`` (the launcher's code identity, ``build.identity()``) are kept as given: an empty
    value removes the field, ``None`` leaves it as it is. ``gave_up`` True records that the supervisor gave up
    (with ``gave_up_at``), False removes both: ``kankan up`` and ``kankan start`` clear it."""
    data = {} if reset else (read_proc(project, instance) or {})
    data["boot_id"] = procutil.boot_id()
    for name, pid in pids.items():
        if name == "sid":
            data["sid"] = pid
            data["sid_start"] = procutil.start_time(pid) if pid else None
        elif pid:
            data[name] = {"pid": pid, "start": procutil.start_time(pid)}
        else:
            data.pop(name, None)
    for key, value in (("pane", pane), ("tmux_session", tmux_session), ("identity", identity)):
        if value:
            data[key] = value
        elif value is not None:
            data.pop(key, None)
    if gave_up:
        data["gave_up"] = True
        data["gave_up_at"] = clock.iso(clock.now())
    elif gave_up is not None:
        data.pop("gave_up", None)
        data.pop("gave_up_at", None)
    atomic_write_json(proc_path(project.paths, instance), data)


def _recorded_alive(proc: dict[str, Any]) -> List[tuple[Any, ...]]:
    """Recorded ``(pid, start_time)`` pairs whose process still exists with that start time."""
    result = []
    for name in ("supervisor", "launcher", "agent"):
        entry = proc.get(name)
        if isinstance(entry, dict) and procutil.alive(entry.get("pid"), entry.get("start")):
            result.append((entry["pid"], entry.get("start")))
    for entry in proc.get("unavailable") or []:
        # Without a start time the identity cannot be checked: a reused pid must never be signalled.
        if isinstance(entry, dict) and entry.get("start") is not None and procutil.alive(entry.get("pid"), entry["start"]) \
                and (entry["pid"], entry["start"]) not in result:
            result.append((entry["pid"], entry["start"]))
    return result


def recover_dead(project: Project, instance: str, kill_alive: bool = False) -> List[int]:
    return recover_recorded(project, instance, read_proc(project, instance), kill_alive)


def recover_recorded(project: Project, instance: str, proc: Optional[dict[str, Any]], kill_alive: bool) -> List[int]:
    """Terminate leftovers of a dead instance's pane session; return survivors (empty = recovered).

    Nothing is terminated when the record is of another boot (its PIDs mean nothing) or the recorded session leader
    has another start time (its PID was reused). With ``kill_alive`` the recorded processes themselves are terminated
    too, each only while it still has the recorded start time; without it they are reported as survivors. Survivors are
    recorded as ``unavailable`` in the process record."""
    from kankan import partners, suitewarden
    partners.end_attempts(project.paths, instance, delete_sessions=True)
    suitewarden.end_tickets(project.paths, instance, messages.SUITE_INSTANCE_ENDED)
    own = os.getpid()
    exclude = {own} | procutil.ancestors(own)
    survivors: List[int] = []
    if proc is None:
        project.log("proc_missing", instance=instance)
    elif proc.get("boot_id") != procutil.boot_id():
        project.log("instance_reboot", instance=instance)
    else:
        sid = proc.get("sid")
        leader_start = procutil.start_time(sid) if sid else None
        if sid and leader_start is not None and leader_start != proc.get("sid_start"):
            project.log("sid_reused", instance=instance, sid=sid)  # another process owns that pid now: kill nothing
        elif sid:
            survivors = procutil.terminate_session(sid, exclude, grace=KILL_GRACE)
        remaining = [(pid, start) for pid, start in _recorded_alive(proc) if pid not in exclude and pid not in survivors]
        if kill_alive:
            # only the recorded processes themselves (identity checked): never a whole unvalidated session
            survivors += procutil.terminate_pids(remaining, grace=KILL_GRACE)
        else:
            survivors += [pid for pid, _ in remaining]
        escaped = [pid for pid in procutil.pids_with_cwd_under(str(project.paths.worktree_root / instance))
                   if pid not in exclude]
        if escaped:
            project.log("instance_escapees", instance=instance, pids=escaped)
    entries = [{"pid": p, "start": start} for p in survivors if (start := procutil.start_time(p)) is not None]
    survivors = [entry["pid"] for entry in entries]  # a survivor without a start time has exited meanwhile
    if survivors:
        data = read_proc(project, instance) or {}
        data["unavailable"] = entries
        atomic_write_json(proc_path(project.paths, instance), data)
        project.log("instance_unavailable", instance=instance, pids=survivors)
    return survivors


def supervisor_running(project: Project, instance: str) -> bool:
    """The instance's recorded supervisor runs: its pid is alive with the recorded start time, the record is of the
    current boot, and the supervisor has not given up restarting the launcher (``gave_up``)."""
    proc = read_proc(project, instance)
    if not isinstance(proc, dict) or proc.get("boot_id") != procutil.boot_id() or proc.get("gave_up"):
        return False
    entry = proc.get("supervisor")
    return isinstance(entry, dict) and entry.get("start") is not None \
        and procutil.alive(entry.get("pid"), entry["start"])


# ---------------------------------------------------------------------- liveness (§4.2)

def liveness(project: Project, instance: str) -> Liveness:
    """``alive`` (the flock is held), ``unavailable`` (no flock but recorded processes of the instance survive),
    ``free`` (no flock, and no ref or a ref with no session: nothing of it runs), or ``dead`` (the ref names a session
    whose launcher is gone; also a ref that cannot be read, since nothing can be told to hold it).

    Probes run under the project lock: a probe briefly holding the instance flock must never make a concurrent
    occupation believe the instance is alive. A name that is no instance name (a record naming a version-1 seat, say)
    is ``free``: nothing of it runs, and no file is made for it."""
    if not NAME_RE.match(instance):
        return "free"
    with project_lock(project.paths):
        return _liveness(project, instance)


def liveness_of(project: Project) -> Callable[[str], Liveness]:
    """``liveness`` for ``project`` as the callable ``cards.converge`` takes: instance name -> liveness."""
    return partial(liveness, project)


def _liveness(project: Project, instance: str) -> Liveness:
    fd = _try_flock(project.paths, instance)
    if fd is None:
        return "alive"
    try:
        try:
            value = project.refs.read(instance_ref(instance))
        except KankanError as err:
            if err.status != Status.NEEDS_RECONCILIATION:
                raise
            return "dead"
        if value is None:
            return "free"
        proc = read_proc(project, instance) or {}
        for entry in proc.get("unavailable") or []:
            if isinstance(entry, dict) and entry.get("start") is not None and procutil.alive(entry.get("pid"), entry["start"]):
                return "unavailable"
        return "free" if value.meta.get("session") is None else "dead"
    finally:
        _release_fd(fd)


RUNNING_LOCK_HELD = messages.RUNNING_LOCK_HELD
RUNNING_LOCK_UNREADABLE = messages.RUNNING_LOCK_UNREADABLE
RUNNING_RECORD_UNREADABLE = messages.RUNNING_RECORD_UNREADABLE
RUNNING_PID_PREFIX = messages.RUNNING_PID_PREFIX
_ABSENT = object()  # a missing file; JSON null is a malformed record, not an absent one


def running(paths: Paths, instance: str) -> List[str]:
    """Why ``instance`` counts as running, empty when it is stopped.

    The reasons are ``RUNNING_LOCK_HELD``, ``"pid <n>"`` and, when liveness cannot be established, the
    ``*_UNREADABLE`` tokens (never reported as stopped). Meant for destruction gates: it never creates a file
    (only a missing file counts as absent) and takes no project lock. A recorded process counts only with a
    start time, the same boot ID and the same start time.
    """
    parse_name(instance)
    return running_files(_lock_path(paths, instance), proc_path(paths, instance))


def running_files(lock: Path, record: Path, names: Tuple[str, ...] = ("supervisor", "launcher", "agent")) -> List[str]:
    """``running`` for any flock ``lock`` and process record ``record`` (an instance's, the dispatcher's with ``names``
    ``("supervisor", "dispatcher")``, a version-1 seat's): ``names`` are the record's process entries, besides its
    ``unavailable`` list. Creates no file and takes no project lock."""
    reasons: List[str] = []
    try:
        fd = os.open(lock, os.O_RDWR | os.O_CLOEXEC)
    except FileNotFoundError:
        fd = -1
    except OSError:
        fd = -1
        reasons.append(RUNNING_LOCK_UNREADABLE)
    if fd >= 0:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            reasons.append(RUNNING_LOCK_HELD)
        except OSError:
            reasons.append(RUNNING_LOCK_UNREADABLE)
        else:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)
    try:
        proc = read_json(record, _ABSENT)
    except (ValueError, OSError):
        proc = None
    if proc is _ABSENT:
        pass
    elif not isinstance(proc, dict):
        reasons.append(RUNNING_RECORD_UNREADABLE)
    elif proc.get("boot_id") == procutil.boot_id():
        entries: List[Any] = [proc.get(name) for name in names]
        unavailable = proc.get("unavailable")
        entries += unavailable if isinstance(unavailable, list) else []
        for entry in entries:
            if not isinstance(entry, dict) or entry.get("start") is None:
                continue
            pid = entry.get("pid")
            reason = f"{RUNNING_PID_PREFIX}{pid}"
            if isinstance(pid, int) and not isinstance(pid, bool) and procutil.alive(pid, entry["start"]) \
                    and reason not in reasons:
                reasons.append(reason)
    return reasons


# ---------------------------------------------------------------------- the agent's environment (§4.4)

AGENT_FILE = "kankan-agent.json"


def _worktree_gitdir(worktree: Union[str, Path]) -> Optional[Path]:
    proc = gitutil.run(worktree, ["rev-parse", "--absolute-git-dir"], check=False)
    return Path(proc.stdout.strip()) if proc.returncode == 0 and proc.stdout.strip() else None


def write_agent_file(project: Project, instance: str, session: str, worktree: Union[str, Path]) -> None:
    """Instance and session for agents whose commands do not inherit the agent's environment (Codex runs them in a
    shared daemon): kept in the worktree's private git directory, never in the working tree."""
    gitdir = _worktree_gitdir(worktree)
    if gitdir is not None:
        from kankan.build import identity
        atomic_write_json(gitdir / AGENT_FILE, {"instance": instance, "session": session,
                                                "project": str(project.paths.repo), **identity()})


def read_agent_file(cwd: Union[str, Path]) -> Optional[Dict[str, Any]]:
    gitdir = _worktree_gitdir(cwd)
    return read_json(gitdir / AGENT_FILE, None) if gitdir is not None else None


class AgentEnv:
    @staticmethod
    def from_environ(cwd: Optional[Union[str, Path]] = None) -> Tuple[str, str, str]:
        """``(instance, session, project)`` of the agent running this command: ``KANKAN_INSTANCE``, ``KANKAN_SESSION``
        and ``KANKAN_PROJECT`` (the clone path), or when the variables are absent the ``kankan-agent.json`` of the git
        directory of the worktree holding ``cwd`` (default: the current directory)."""
        instance, session = os.environ.get("KANKAN_INSTANCE"), os.environ.get("KANKAN_SESSION")
        project = os.environ.get("KANKAN_PROJECT", "")
        if not instance or not session:
            data = read_agent_file(cwd or os.getcwd()) or {}
            instance, session, project = data.get("instance"), data.get("session"), data.get("project", "")
        if not instance or not session:
            raise KankanError(Status.USAGE_ERROR, messages.AGENT_ENV_MISSING)
        parse_name(instance)
        return instance, session, project


def agent_path(paths: Paths, path: Optional[str] = None) -> str:
    """The agents' ``PATH`` (agents technical §4.4): ``<gcd>/kankan/bin``, holding only a ``kankan`` wrapper that execs
    this installation's kankan v0.2 (``build.command()``), comes first, so agents run the launcher's kankan
    without seeing its interpreter's tools. ``path`` defaults to this process's ``PATH``."""
    import shlex

    from kankan import build
    path = os.environ.get("PATH", "/usr/bin:/bin") if path is None else path
    bin_dir = paths.kankan_dir / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    wrapper = bin_dir / "kankan"
    content = f"#!/bin/sh\nexec {' '.join(shlex.quote(arg) for arg in build.command())} \"$@\"\n"
    if not wrapper.exists() or wrapper.read_text() != content:
        tmp = bin_dir / f".kankan.{os.getpid()}"
        tmp.write_text(content)
        tmp.chmod(0o755)
        os.replace(tmp, wrapper)
    here = str(bin_dir)
    return os.pathsep.join([here] + [part for part in path.split(os.pathsep) if part and part != here])
