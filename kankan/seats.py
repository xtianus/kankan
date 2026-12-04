"""Seats: creation, occupation, liveness, recovery, process data (spec §7)."""

from __future__ import annotations

import fcntl
import os
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple, Union, cast

from kankan.boardreader import LIVE
from kankan import clock, faults, gitutil, listnames, procutil
from kankan.config import SeatConfig, atomic_write_json, project_lock, read_json, save_config
from kankan.errors import KankanError, Status
from kankan.refstore import CARD_PREFIX, Create, RefValue, Update, seat_ref, validate_seat
from kankan import messages

if TYPE_CHECKING:
    from kankan.config import Config, Paths
    from kankan.project import Project

AGENT_TYPES = ("claude", "codex")
KILL_GRACE = 5.0
LIST_SUFFIXES = (("in_progress", "In Progress"), ("implemented", "Implemented"), ("review", "Review"))


@dataclass
class Lease:
    seat: str
    type: str
    session: str
    seat_oid: str
    fd: int


def list_name(seat: str, suffix: str) -> str:
    return f"{seat} · {suffix}"


def seat_type(seat: str) -> str:
    return validate_seat(seat).rsplit("-", 1)[0]


def is_qa(seat: str) -> bool:
    """The Q&A pool's router ``<type>-qa`` or one of its members ``<type>-qaN`` (qapool T§29.2)."""
    return validate_seat(seat).rsplit("-", 1)[1].startswith("qa")


def qa_seat_name(agent_type: str) -> str:
    return f"{validate_type(agent_type)}-qa"


def validate_type(agent_type: str) -> str:
    if agent_type not in AGENT_TYPES:
        raise KankanError(Status.USAGE_ERROR, f"unknown agent type {agent_type!r} (expected claude or codex)")
    return agent_type


SUPERVISOR_ENV = "KANKAN_SUPERVISOR_PID"


def pane_sid() -> Optional[int]:
    """Session id of the kankan pane this process runs in, or None.

    Only a session whose leader is the kankan supervisor (tmux starts the pane command
    as a session leader) is recorded, so recovery can never target a session kankan
    did not create, such as the user's shell or a test runner.
    """
    supervisor = os.environ.get(SUPERVISOR_ENV, "")
    sid = os.getsid(0)
    if supervisor.isdigit() and int(supervisor) == sid:
        return sid
    return None


def _lock_path(project: Project, seat: str) -> Path:
    return project.paths.seats_dir / f"{seat}.lock"


def _proc_path(project: Project, seat: str) -> Path:
    return project.paths.seats_dir / f"{seat}.proc.json"


def _try_flock(project: Project, seat: str) -> Optional[int]:
    """Open the seat lock (non-inheritable) and try a non-blocking exclusive flock."""
    path = _lock_path(project, seat)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None
    return fd


def any_held(paths: Paths) -> List[str]:
    """Seats whose liveness lock is currently held by a launcher (no Project needed)."""
    held = []
    for lock in sorted(paths.seats_dir.glob("*.lock")) if paths.seats_dir.exists() else []:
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


def _release_fd(fd: int) -> None:
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def owned_cards(project: Project, seat: str, phases: Tuple[str, ...] = ("impl", "review")) -> List[RefValue]:
    refs = project.refs.list(CARD_PREFIX)
    return [value for value in refs.values() if value.meta.get("owner") == seat and value.meta.get("phase") in phases]


# Set on an agent's tmux session by `kankan seat start` and by restarts of seats being removed: the launcher then
# occupies only a registered seat and never re-creates one removed meanwhile (seat T§27.5).
EXISTING_ONLY_ENV = "KANKAN_SEAT_EXISTING_ONLY"


def existing_only() -> bool:
    return os.environ.get(EXISTING_ONLY_ENV) == "1"


def _refuse_unregistered(project: Project, seat: str) -> None:
    if seat not in project.cfg.seats:
        raise KankanError(Status.USAGE_ERROR, messages.SEAT_NOT_REGISTERED.format(seat=seat))


def _refuse_completing(project: Project, seat: str) -> None:
    """seat T§27.5: a seat whose removal is completing (``immediate``) is never occupied again."""
    seat_cfg = project.cfg.seats.get(seat)
    if seat_cfg is not None and seat_cfg.removing == "immediate":
        raise KankanError(Status.USAGE_ERROR, messages.SEAT_START_REMOVING.format(seat=seat))


def _candidates(project: Project, agent_type: str) -> List[str]:
    seats = sorted((name for name, sc in project.cfg.work_seats().items()
                    if sc.type == agent_type and not sc.removing),
                   key=lambda n: int(n.rsplit("-", 1)[1]))
    holding = {v.meta.get("owner") for v in project.refs.list(CARD_PREFIX).values()
               if v.meta.get("phase") in ("impl", "review")}
    return [s for s in seats if s in holding] + [s for s in seats if s not in holding]


def acquire(project: Project, agent_type: str, seat: Optional[str] = None, pids: Optional[dict[str, Any]] = None,
            create: bool = True) -> Lease:
    """Occupy a seat (§7.1–7.3) under the project lock and return its lease. A seat being removed is occupied
    only when named; with ``create`` false only a registered seat is (seat T§27.5)."""
    validate_type(agent_type)
    if seat is not None and seat_type(seat) != agent_type:
        raise KankanError(Status.USAGE_ERROR, f"seat {seat} is not of type {agent_type}")
    if seat is not None and is_qa(seat):
        return acquire_qa(project, agent_type, pids, create=create, seat=seat)
    with project_lock(project.paths):
        project.reload_config()
        if seat is not None and not create:
            _refuse_unregistered(project, seat)
        if seat is not None:
            _refuse_completing(project, seat)
            lease = _occupy(project, seat, agent_type, pids)
            if lease is None:
                raise KankanError(Status.CONFIG_ERROR, f"seat {seat} is in use or unavailable")
            return lease
        for name in _candidates(project, agent_type):
            lease = _occupy(project, name, agent_type, pids)
            if lease is not None:
                return lease
        existing = [n for n, sc in project.cfg.work_seats().items() if sc.type == agent_type]
        if len(existing) >= project.cfg.seat_cap:
            raise KankanError(Status.CONFIG_ERROR,
                              f"all {len(existing)} {agent_type} seats are busy and the per-type seat cap is "
                              f"{project.cfg.seat_cap}; stop an agent or raise seat_cap in config.json",
                              {"cap": project.cfg.seat_cap})
        numbers = [int(n.rsplit("-", 1)[1]) for n in existing] or [0]
        lease = _occupy(project, f"{agent_type}-{max(numbers) + 1}", agent_type, pids)
        if lease is None:
            raise KankanError(Status.INTERNAL_ERROR, "could not occupy a newly created seat")
        return lease


# A refusal the pool expects (stopping, a closed member): the launcher exits cleanly, so the supervisor and its tmux
# session go at once instead of keeping a fatal error on screen (qapool T§29.2, T§29.9).
POOL_REFUSED = {"qa_pool_refused": True}


def acquire_qa(project: Project, agent_type: str, pids: Optional[dict[str, Any]] = None, create: bool = True,
               seat: Optional[str] = None) -> Lease:
    """Occupy the Q&A seat ``seat`` (default the router ``<type>-qa``), the router registering itself when no Q&A
    seat exists (spec questions T§22.2, qapool T§29.2).

    Refuses (config_error, which the supervisor treats as fatal) without an open ``Q&A`` list, while the pool is
    stopping (qapool T§29.9), and for the router when another type's Q&A seat is the registered one: replacing it is a
    separate, explicit operation (the type change, qapool T§29.9). A member ``<type>-qaN`` is registered by the router only: it
    is refused when it is not registered or is marked for removal, so the supervisor of a closed member never
    brings it back. The list is read before the project lock and the recovery comment is posted after it, so the
    lock hold makes no Trello call and one transaction (questions T§22.3).
    """
    from kankan import qapool
    router = qa_seat_name(agent_type)
    name = validate_seat(seat) if seat is not None else router
    if not is_qa(name) or seat_type(name) != agent_type:
        raise KankanError(Status.USAGE_ERROR, messages.QA_SEAT_NOT_OF_TYPE.format(seat=name, type=agent_type))
    member = qapool.is_member(name)
    if qapool.stopping(project.paths):  # checked before the live list read too: a refusal comes at once
        raise KankanError(Status.CONFIG_ERROR, messages.QA_POOL_STOPPING.format(router=router), POOL_REFUSED)
    cfg = project.reload_config()
    info = project.board.list_info(cfg.qa_list, LIVE) if cfg.qa_list else None
    if info is None or info.closed:
        raise KankanError(Status.CONFIG_ERROR, messages.QA_LIST_UNAVAILABLE)
    with project_lock(project.paths):
        cfg = project.reload_config()
        if qapool.stopping(project.paths):
            raise KankanError(Status.CONFIG_ERROR, messages.QA_POOL_STOPPING.format(router=router), POOL_REFUSED)
        if member:
            _refuse_member(cfg, name, router)
        else:
            if not create:
                _refuse_unregistered(project, name)
            _refuse_completing(project, name)
            registered = cfg.qa_seat()
            if registered is not None and registered != name:
                raise KankanError(Status.CONFIG_ERROR,
                                  messages.QA_SEAT_OTHER.format(seat=name, registered=registered))
        recovered = project.refs.read(seat_ref(name)) is not None
        lease = _occupy(project, name, agent_type, pids, comment=False)
        if lease is None:
            raise KankanError(Status.CONFIG_ERROR, messages.SEAT_IN_USE.format(seat=name))
    if recovered:
        _comment_recovery(project, name, lease.seat_oid)
    return lease


def _refuse_member(cfg: Config, seat: str, router: str) -> None:
    """qapool T§29.2: a member starts only while registered and not marked for removal (any mode)."""
    seat_cfg = cfg.seats.get(seat)
    if seat_cfg is None or seat_cfg.role != "qa":
        raise KankanError(Status.CONFIG_ERROR, messages.QA_MEMBER_NOT_REGISTERED.format(seat=seat, router=router),
                          POOL_REFUSED)
    if seat_cfg.removing:
        raise KankanError(Status.CONFIG_ERROR, messages.QA_MEMBER_REMOVING.format(seat=seat, router=router),
                          POOL_REFUSED)


def _occupy(project: Project, seat: str, agent_type: str, pids: Optional[dict[str, Any]], comment: bool = True) -> Optional[Lease]:
    fd = _try_flock(project, seat)
    if fd is None:
        return None
    try:
        ref = seat_ref(seat)
        current = project.refs.read(ref)
        if current is not None:
            survivors = recover_dead(project, seat)
            if survivors:
                _release_fd(fd)
                return None
        ensure_created(project, seat, agent_type)
        session = secrets.token_hex(16)
        oid = project.refs.write_blob({"schema": 1, "kind": "seat", "seat": seat, "type": agent_type,
                                       "session": session, "created": clock.iso(clock.now())})
        ok = project.refs.transaction([Update(ref, oid, current.oid)] if current else [Create(ref, oid)])
        if not ok:
            raise KankanError(Status.NEEDS_RECONCILIATION, f"seat ref {ref} changed during occupation")
        if current is not None:
            project.log("seat_recovered", seat=seat, old=current.oid, new=oid)
            if comment:
                _comment_recovery(project, seat, oid)
        lease = Lease(seat=seat, type=agent_type, session=session, seat_oid=oid, fd=fd)
        info = {"launcher": os.getpid(), "sid": pane_sid()}
        info.update(pids or {})
        write_proc(project, seat, reset=True, **info)
        project.log("seat_acquired", seat=seat, session=session)
        return lease
    except BaseException:
        _release_fd(fd)
        raise


def occupy_admin(project: Project, seat: str) -> Lease:
    """A temporary lease of a stopped seat for an administrative completion (seat T§27.6): under the project
    lock, the seat flock and a fresh seat ref, without ``ensure_created`` or a recovery comment. Its process record
    holds the boot ID only (no launcher pid, no pane session), so a crash during the completion leaves nothing that
    a later ``recover_dead`` of the seat would kill outside it. ``NEEDS_ACTION`` while the seat runs or its seat ref
    exists (``stop_seat`` frees it first). Released with ``release``."""
    with project_lock(project.paths):
        fd = _try_flock(project, seat)
        if fd is None:
            raise KankanError(Status.NEEDS_ACTION, messages.SEAT_REMOVE_ALIVE.format(seat=seat))
        try:
            ref = seat_ref(seat)
            session = secrets.token_hex(16)
            oid = project.refs.write_blob({"schema": 1, "kind": "seat", "seat": seat, "type": seat_type(seat),
                                           "session": session, "created": clock.iso(clock.now()), "admin": True})
            if project.refs.read(ref) is not None or not project.refs.transaction([Create(ref, oid)]):
                raise KankanError(Status.NEEDS_ACTION, messages.SEAT_ADMIN_OCCUPIED.format(seat=seat))
            write_proc(project, seat, reset=True)
            project.log("seat_acquired_admin", seat=seat, session=session)
            return Lease(seat=seat, type=seat_type(seat), session=session, seat_oid=oid, fd=fd)
        except BaseException:
            _release_fd(fd)
            raise


def _comment_recovery(project: Project, seat: str, seat_oid: str) -> None:
    for value in owned_cards(project, seat, ("impl", "review", "qa")):
        try:
            project.trello.add_comment(value.meta["card"], messages.SEAT_RECOVERED.format(seat=seat),
                                       f"recover-{seat_oid[:12]}")
        except KankanError as err:
            project.log("comment_failed", card=value.meta.get("card"), error=err.message)


def release(project: Project, lease: Lease, *, retain: bool = False) -> None:
    """Conditionally delete the seat ref, then release the flock."""
    try:
        with project_lock(project.paths):
            if not retain:
                project.refs.delete(seat_ref(lease.seat), lease.seat_oid)
            project.log("seat_released", seat=lease.seat, session=lease.session)
    finally:
        _release_fd(lease.fd)


def ensure_created(project: Project, seat: str, agent_type: str) -> SeatConfig:
    """Idempotently find or create the seat's lists, register them and create its worktree."""
    validate_seat(seat)
    if is_qa(seat):
        return _ensure_qa_seat(project, seat, agent_type)
    with project_lock(project.paths):
        cfg = project.reload_config()
        existing = cfg.seats.get(seat)
        if existing is not None and existing.removing and not _lists_open(project, existing):
            # seat T§27.5: lists archived by a removal are never re-created, nor its entry rewritten without its flag
            raise KankanError(Status.USAGE_ERROR, messages.SEAT_START_REMOVING.format(seat=seat))
        if existing is None or not _lists_open(project, existing):
            snap_lists = project.board.snapshot(LIVE).lists
            ids = {}
            for attr, suffix in LIST_SUFFIXES:
                base = list_name(seat, suffix)
                desired = cfg.list_prefix + base
                current = snap_lists.get(getattr(existing, attr)) if existing else None
                if current is not None and not current.closed:
                    ids[attr] = current.id
                    continue
                match = listnames.find_for_adoption(cfg, snap_lists.values(), base)
                if match is None:
                    ids[attr] = project.trello.create_list(cfg.board_id, desired, exclude=snap_lists.keys()).id
                else:
                    if match.name != desired:
                        project.trello.rename_list(match.id, desired)
                    ids[attr] = match.id
            faults.point("after_seat_lists")
            existing = SeatConfig(type=agent_type, **ids)
            cfg.seats[seat] = existing
            save_config(project.paths, cfg)
            project.log("seat_created", seat=seat)
        ensure_worktree(project, seat)
        return existing


def _ensure_qa_seat(project: Project, seat: str, agent_type: str) -> SeatConfig:
    """Register the Q&A router (no lists) and create its worktree; a member (registered by the router only,
    qapool T§29.2) gets only its worktree."""
    from kankan import qapool
    with project_lock(project.paths):
        cfg = project.reload_config()
        existing = cfg.seats.get(seat)
        if existing is None and qapool.is_member(seat):
            raise KankanError(Status.CONFIG_ERROR, messages.QA_MEMBER_NOT_REGISTERED.format(
                seat=seat, router=qa_seat_name(agent_type)))
        if existing is None:
            other = cfg.qa_seat()
            if other is not None:
                raise KankanError(Status.CONFIG_ERROR, messages.QA_SEAT_OTHER.format(seat=seat, registered=other))
            existing = SeatConfig(type=agent_type, role="qa")
            cfg.seats[seat] = existing
            save_config(project.paths, cfg)
            project.log("seat_created", seat=seat, role="qa")
        ensure_worktree(project, seat)
        return existing


def _lists_open(project: Project, seat_cfg: SeatConfig) -> bool:
    for list_id in (seat_cfg.in_progress, seat_cfg.implemented, seat_cfg.review):
        info = project.board.list_info(list_id, LIVE)
        if info is None or info.closed:
            return False
    return True


def ensure_worktree(project: Project, seat: str) -> Path:
    path = project.paths.seat_worktree(seat)
    if path.exists() and (path / ".git").exists():
        return path
    gitutil.run(project.paths.repo, ["worktree", "prune"])
    path.parent.mkdir(parents=True, exist_ok=True)
    gitutil.run(project.paths.repo, ["worktree", "add", "--detach", str(path), project.cfg.integration_branch])
    return path


def read_proc(project: Project, seat: str) -> Optional[dict[str, Any]]:
    try:
        return cast("dict[str, Any] | None", read_json(_proc_path(project, seat), None))
    except ValueError:
        return None


def write_proc(project: Project, seat: str, reset: bool = False, **pids: Optional[int]) -> None:
    """Record pids (with start times), the pane session id and the boot id for recovery."""
    data = {} if reset else (read_proc(project, seat) or {})
    data["boot_id"] = procutil.boot_id()
    for name, pid in pids.items():
        if name == "sid":
            data["sid"] = pid
            data["sid_start"] = procutil.start_time(pid) if pid else None
        elif pid:
            data[name] = {"pid": pid, "start": procutil.start_time(pid)}
        else:
            data.pop(name, None)
    atomic_write_json(_proc_path(project, seat), data)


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


def recover_dead(project: Project, seat: str, kill_alive: bool = False) -> List[int]:
    """Terminate leftovers of a dead seat's pane session; return survivors (empty = recovered)."""
    proc = read_proc(project, seat)
    own = os.getpid()
    exclude = {own} | procutil.ancestors(own)
    survivors: List[int] = []
    if proc is None:
        project.log("proc_missing", seat=seat)
    elif proc.get("boot_id") != procutil.boot_id():
        project.log("seat_reboot", seat=seat)
    else:
        sid = proc.get("sid")
        leader_start = procutil.start_time(sid) if sid else None
        if sid and leader_start is not None and leader_start != proc.get("sid_start"):
            project.log("sid_reused", seat=seat, sid=sid)  # another process owns that pid now: kill nothing
        elif sid:
            survivors = procutil.terminate_session(sid, exclude, grace=KILL_GRACE)
        remaining = [(pid, start) for pid, start in _recorded_alive(proc) if pid not in exclude and pid not in survivors]
        if kill_alive:
            # only the recorded processes themselves (identity checked): never a whole unvalidated session
            survivors += procutil.terminate_pids(remaining, grace=KILL_GRACE)
        else:
            survivors += [pid for pid, _ in remaining]
        escaped = [pid for pid in procutil.pids_with_cwd_under(str(project.paths.seat_worktree(seat)))
                   if pid not in exclude]
        if escaped:
            project.log("seat_escapees", seat=seat, pids=escaped)
    entries = [{"pid": p, "start": start} for p in survivors if (start := procutil.start_time(p)) is not None]
    survivors = [entry["pid"] for entry in entries]  # a survivor without a start time has exited meanwhile
    if survivors:
        data = read_proc(project, seat) or {}
        data["unavailable"] = entries
        atomic_write_json(_proc_path(project, seat), data)
        project.log("seat_unavailable", seat=seat, pids=survivors)
    return survivors


def supervisor_running(project: Project, seat: str) -> bool:
    """The seat's recorded supervisor runs (qapool T§29.5 step 2): its pid is alive with the recorded start time, the
    record is of the current boot, and the supervisor has not given up restarting the launcher (``gave_up``)."""
    proc = read_proc(project, seat)
    if not isinstance(proc, dict) or proc.get("boot_id") != procutil.boot_id() or proc.get("gave_up"):
        return False
    entry = proc.get("supervisor")
    return isinstance(entry, dict) and entry.get("start") is not None \
        and procutil.alive(entry.get("pid"), entry["start"])


def liveness(project: Project, seat: str) -> str:
    """``alive`` (flock held), ``free`` (no ref), ``unavailable`` (survivors recorded) or ``dead``.

    Probes run under the project lock: a probe briefly holding a seat flock must never make a
    concurrent occupation believe the seat is alive (and create an extra seat).
    """
    with project_lock(project.paths):
        return _liveness(project, seat)


def _liveness(project: Project, seat: str) -> str:
    fd = _try_flock(project, seat)
    if fd is None:
        return "alive"
    try:
        if project.refs.read(seat_ref(seat)) is None:
            return "free"
        proc = read_proc(project, seat) or {}
        for entry in proc.get("unavailable") or []:
            if isinstance(entry, dict) and entry.get("start") is not None and procutil.alive(entry.get("pid"), entry["start"]):
                return "unavailable"
        return "dead"
    finally:
        _release_fd(fd)


RUNNING_LOCK_HELD = messages.RUNNING_LOCK_HELD
RUNNING_LOCK_UNREADABLE = messages.RUNNING_LOCK_UNREADABLE
RUNNING_RECORD_UNREADABLE = messages.RUNNING_RECORD_UNREADABLE
RUNNING_PID_PREFIX = messages.RUNNING_PID_PREFIX
_ABSENT = object()  # a missing file; JSON null is a malformed record, not an absent one


def running(paths: Paths, seat: str) -> List[str]:
    """Why ``seat`` counts as running, empty when it is stopped.

    The reasons are ``RUNNING_LOCK_HELD``, ``"pid <n>"`` and, when liveness cannot be established, the
    ``*_UNREADABLE`` tokens (never reported as stopped). Meant for destruction gates: it never creates a file
    (only a missing file counts as absent) and takes no project lock. A recorded process counts only with a
    start time, the same boot ID and the same start time.
    """
    validate_seat(seat)
    reasons: List[str] = []
    try:
        fd = os.open(paths.seats_dir / f"{seat}.lock", os.O_RDWR | os.O_CLOEXEC)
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
        proc = read_json(paths.seats_dir / f"{seat}.proc.json", _ABSENT)
    except (ValueError, OSError):
        proc = None
    if proc is _ABSENT:
        pass
    elif not isinstance(proc, dict):
        reasons.append(RUNNING_RECORD_UNREADABLE)
    elif proc.get("boot_id") == procutil.boot_id():
        entries: List[Any] = [proc.get(name) for name in ("supervisor", "launcher", "agent")]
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


def verify_owner(project: Project, seat: str, session: str) -> RefValue:
    value = project.refs.read(seat_ref(seat))
    if value is None or value.meta.get("session") != session:
        raise KankanError(Status.NOT_OWNER, f"this session no longer owns seat {seat}")
    return value


AGENT_FILE = "kankan-agent.json"


def _worktree_gitdir(worktree: Union[str, Path]) -> Optional[Path]:
    proc = gitutil.run(worktree, ["rev-parse", "--absolute-git-dir"], check=False)
    return Path(proc.stdout.strip()) if proc.returncode == 0 and proc.stdout.strip() else None


def write_agent_file(project: Project, seat: str, session: str, worktree: Union[str, Path]) -> None:
    """Seat and session for agents whose commands do not inherit the agent's environment (Codex runs them in a
    shared daemon): kept in the seat worktree's private git directory, never in the working tree."""
    gitdir = _worktree_gitdir(worktree)
    if gitdir is not None:
        from kankan.build import identity
        atomic_write_json(gitdir / AGENT_FILE, {"seat": seat, "session": session, "project": project.paths.project,
                                                **identity()})


def read_agent_file(cwd: Union[str, Path]) -> Optional[Dict[str, Any]]:
    gitdir = _worktree_gitdir(cwd)
    return read_json(gitdir / AGENT_FILE, None) if gitdir is not None else None


class AgentEnv:
    @staticmethod
    def from_environ(cwd: Optional[Union[str, Path]] = None) -> Tuple[str, str, str]:
        seat, session = os.environ.get("KANKAN_SEAT"), os.environ.get("KANKAN_SESSION")
        project = os.environ.get("KANKAN_PROJECT", "")
        if not seat or not session:
            data = read_agent_file(cwd or os.getcwd()) or {}
            seat, session, project = data.get("seat"), data.get("session"), data.get("project", "")
        if not seat or not session:
            raise KankanError(Status.USAGE_ERROR,
                              "agent commands need KANKAN_SEAT and KANKAN_SESSION (run them inside a kankan agent)")
        return validate_seat(seat), session, project
