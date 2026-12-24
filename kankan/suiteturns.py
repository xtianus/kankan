"""The suite warden's turn folder (suite warden T§3): shared tickets, their order, the estimate, and taking or passing
over a turn. Participants share nothing but this folder, so liveness comes from advisory locks, never from process IDs.

The file names, the meaning of the three locks, "a ticket whose lock is free is dead" and the heartbeat are the contract
between versions; only the JSON content of a ticket has a version. The module knows no project, card or board. What the
folder holds is untrusted: only numbers are taken from it."""

from __future__ import annotations

import contextlib
import errno
import fcntl
import json
import math
import os
import re
import shlex
import stat
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator, Optional

DEFAULT_FOLDER = "~/.config/kankan/suitewarden"
ASSUMED_SECONDS = 30  # the expected duration of a run without a history (F§4)

FORMAT = 1
QUEUE_TIMEOUT = 5.0  # for `queue.lock`; longer makes the folder unusable
QUEUE_POLL_SECONDS = 0.02
HEARTBEAT_SECONDS = 20.0
STALE_SECONDS = 60.0  # a ticket whose modification time has not changed for this long is passed over first
PASS_SECONDS = 60.0  # the turn available but not taken for this long
GRACE_SECONDS = 300.0  # beyond the limit a participant announced
READ_RETRIES = 3
READ_RETRY_SECONDS = 0.02
MAX_NAMES = 1000
MAX_BYTES = 4096
CONTENT_BYTES = 512
MAX_SECONDS = 86400
MAX_TIME = 10 ** 11
MAX_SEQ = 10 ** 10 - 1

QUEUE_LOCK = "queue.lock"
TURN_LOCK = "turn.lock"
TICKET_NAME = re.compile(r"t-(\d{10})-[0-9a-f]{8}\.json")
NEW_PREFIX = ".new-"

NOT_EXIST = "it does not exist"
NOT_WRITABLE = "it cannot be written"
NOT_LOCKABLE = "it cannot be locked"

OPEN_FLAGS = os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
NETWORK_TYPES = frozenset({"nfs", "nfs4", "cifs", "smb3", "smbfs", "9p", "afs", "ceph", "glusterfs", "lustre"})
MOUNTINFO = "/proc/self/mountinfo"


class FolderError(Exception):
    """The turn folder cannot be used; ``reason`` completes "the turn folder cannot be used (...)"."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _error(err: OSError, default: str = NOT_WRITABLE) -> FolderError:
    return FolderError(NOT_EXIST if isinstance(err, FileNotFoundError) else default)


def folder(raw: str) -> Path:
    """The path of a ``suite_turn_folder`` value, expanded and normalized."""
    return Path(os.path.normpath(os.path.expanduser(raw)))


def is_default(path: Path) -> bool:
    return path == folder(DEFAULT_FOLDER)


@dataclass(frozen=True)
class SharedTicket:
    name: str
    seq: int
    state: Optional[str]  # "waiting" or "running"; None for a foreign ticket (unreadable or of another format)
    created_at: float
    started_at: Optional[float]
    expected: Optional[int]
    limit: Optional[int]
    mtime: float

    @property
    def foreign(self) -> bool:
        return self.state is None


@dataclass(frozen=True)
class Snapshot:
    tickets: tuple[SharedTicket, ...]  # the live ones only, by (seq, name)
    turn_held: bool


@dataclass(frozen=True)
class Estimate:
    position: int
    wait_seconds: int
    end_seconds: int
    assumed: bool
    overdue: bool


# ---------------------------------------------------------------------- files and locks (T§3.2)

def _open_regular(path: Path) -> int:
    """A read-only descriptor of the regular file at ``path``; ``OSError`` for anything else."""
    fd = os.open(path, os.O_RDONLY | OPEN_FLAGS)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise OSError(errno.EINVAL, "not a regular file", str(path))
    return fd


def _open_lock(path: Path) -> int:
    """A lock file, created only when missing: ``fs.protected_regular`` refuses ``O_CREAT`` on another user's file."""
    while True:
        try:
            return _open_regular(path)
        except FileNotFoundError:
            pass
        try:
            fd = os.open(path, os.O_RDONLY | os.O_CREAT | os.O_EXCL | OPEN_FLAGS, 0o644)
        except FileExistsError:
            continue
        try:
            os.fchmod(fd, 0o644)
        except OSError:
            os.close(fd)
            raise
        return fd


def _same_file(fd: int, path: Path) -> bool:
    """Whether ``path`` still leads to the file of ``fd``; ``OSError`` when that cannot be told."""
    try:
        found = os.stat(path, follow_symlinks=False)
    except (FileNotFoundError, NotADirectoryError):
        return False
    held = os.fstat(fd)
    return (held.st_dev, held.st_ino) == (found.st_dev, found.st_ino)


def _lock_file(path: Path, timeout: float) -> Optional[int]:
    """``path`` locked exclusively, waiting up to ``timeout``; None when another holds it. The inode is compared after
    locking, and the lock taken again when the file was replaced."""
    deadline = time.monotonic() + timeout
    while True:
        fd = _open_lock(path)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if _same_file(fd, path):
                return fd
        except BlockingIOError:
            if time.monotonic() >= deadline:
                os.close(fd)
                return None
            os.close(fd)
            time.sleep(QUEUE_POLL_SECONDS)
            continue
        except BaseException:
            os.close(fd)
            raise
        os.close(fd)


def _probe(fd: int) -> bool:
    """Whether the file of ``fd`` is locked exclusively by another descriptor."""
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    except OSError as err:
        raise FolderError(NOT_LOCKABLE) from err
    fcntl.flock(fd, fcntl.LOCK_UN)
    return False


@contextlib.contextmanager
def _queue_lock(path: Path) -> Iterator[None]:
    try:
        fd = _lock_file(path / QUEUE_LOCK, QUEUE_TIMEOUT)
    except OSError as err:
        raise _error(err, NOT_LOCKABLE) from err
    if fd is None:
        raise FolderError(NOT_LOCKABLE)
    try:
        yield
    finally:
        os.close(fd)


# ---------------------------------------------------------------------- contents (T§3.3, T§3.4)

def _number(value: Any, low: float, high: float) -> float:
    """``value`` clamped to ``low``…``high``; ``ValueError`` when it is no finite number."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("not a number")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("not finite")
    return min(max(value, low), high)


def _parse(data: bytes, now: float) -> Optional[tuple[str, float, Optional[float], Optional[int], int]]:
    """``(state, created_at, started_at, expected, limit)`` of a ticket of this format, clamped; None otherwise."""
    try:
        content = json.loads(data.decode("utf-8"))
        if not isinstance(content, dict) or type(content.get("format")) is not int or content["format"] != FORMAT:
            return None
        state = content.get("state")
        if state not in ("waiting", "running"):
            return None
        started = content.get("started_at")
        expected = content.get("expected_seconds")
        return (state, _number(content.get("created_at"), 0, MAX_TIME),
                None if started is None else _number(started, 0, now),
                None if expected is None else int(_number(expected, 1, MAX_SECONDS)),
                int(_number(content.get("limit_seconds"), 1, MAX_SECONDS)))
    except (ValueError, RecursionError):
        return None


def _valid_json(data: bytes) -> bool:
    try:
        json.loads(data.decode("utf-8"))
    except (ValueError, RecursionError):
        return False
    return True


def _read(path: Path, seq: int) -> Optional[SharedTicket]:
    """The ticket at ``path`` when it is live; None when it is dead, gone or no readable regular file."""
    try:
        fd = _open_regular(path)
    except OSError:
        return None
    try:
        if not _probe(fd):
            return None
        data = os.pread(fd, MAX_BYTES, 0)
        for _ in range(READ_RETRIES):  # a rewrite may be read half done
            if _valid_json(data):
                break
            time.sleep(READ_RETRY_SECONDS)
            data = os.pread(fd, MAX_BYTES, 0)
        mtime = os.fstat(fd).st_mtime
    except OSError as err:
        raise _error(err) from err
    finally:
        os.close(fd)
    parsed = _parse(data, time.time())
    if parsed is None:
        return SharedTicket(path.name, seq, None, mtime, None, None, None, mtime)
    state, created, started, expected, limit = parsed
    return SharedTicket(path.name, seq, state, created, started, expected, limit, mtime)


# ---------------------------------------------------------------------- the folder

class OwnTicket:
    """The participant's own ticket: its descriptor holds the lock for the ticket's whole life."""

    def __init__(self, path: Path, fd: int, seq: int, expected: Optional[int], limit: int, created: float) -> None:
        self.name = path.name
        self.seq = seq
        self._path = path
        self._fd = fd
        self._expected = expected
        self._limit = limit
        self._created = created
        self._state = "waiting"
        self._started: Optional[float] = None
        self._written = 0.0

    def _write(self) -> None:
        """Rewrite the content in place (a rename would lose the lock); its new mtime is the heartbeat."""
        content = {"format": FORMAT, "state": self._state, "created_at": self._created, "started_at": self._started,
                   "expected_seconds": self._expected, "limit_seconds": self._limit}
        data = json.dumps(content).encode("ascii").ljust(CONTENT_BYTES)
        try:
            os.pwrite(self._fd, data, 0)
        except OSError as err:
            raise _error(err) from err
        self._written = time.monotonic()

    def update(self, state: str, started_at: Optional[float] = None) -> None:
        self._state = state
        self._started = started_at
        self._write()

    def heartbeat(self) -> None:
        if time.monotonic() - self._written >= HEARTBEAT_SECONDS:
            self._write()

    def lost(self) -> bool:
        """Whether the path no longer leads to this ticket (the folder was emptied or remounted)."""
        try:
            return not _same_file(self._fd, self._path)
        except OSError as err:
            raise _error(err) from err

    def close(self) -> None:
        """Delete the ticket and release it."""
        if self._fd < 0:
            return
        with contextlib.suppress(OSError):
            if _same_file(self._fd, self._path):
                os.unlink(self._path)
        with contextlib.suppress(OSError):
            os.close(self._fd)
        self._fd = -1


class TurnFolder:
    """The turn folder at ``path``; ``create`` (the default folder only) creates it when missing."""

    def __init__(self, path: Path, create: bool = False) -> None:
        self.path = path
        self._create = create
        self._turn = -1
        self._ensure()
        with _queue_lock(path):  # a folder that cannot be locked is told at once
            pass

    def _ensure(self) -> None:
        try:
            if self._create:
                _make_folder(self.path)
            mode = os.stat(self.path).st_mode
        except OSError as err:
            raise _error(err) from err
        if not stat.S_ISDIR(mode) or not os.access(self.path, os.W_OK | os.X_OK):
            raise FolderError(NOT_WRITABLE)

    def _names(self) -> list[str]:
        try:
            return os.listdir(self.path)
        except OSError as err:
            raise _error(err) from err

    def _live(self) -> list[SharedTicket]:
        matches = sorted(filter(None, map(TICKET_NAME.fullmatch, self._names())), key=lambda found: found.group(0))
        tickets = (_read(self.path / found.group(0), int(found.group(1))) for found in matches[:MAX_NAMES])
        return [ticket for ticket in tickets if ticket is not None]

    def _clean(self) -> None:
        """Delete this user's dead tickets and unfinished files (under the queue lock); others are left alone."""
        for name in self._names():
            if not (name.startswith(NEW_PREFIX) or TICKET_NAME.fullmatch(name)):
                continue
            path = self.path / name
            with contextlib.suppress(OSError):
                fd = _open_regular(path)
                try:
                    if os.fstat(fd).st_uid == os.geteuid():
                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        os.unlink(path)
                finally:
                    os.close(fd)

    def add(self, expected: Optional[int], limit: int) -> OwnTicket:
        """A new ticket at the end of the queue, never visible unlocked or incomplete."""
        self._ensure()
        with _queue_lock(self.path):
            self._clean()
            seq = min(1 + max((ticket.seq for ticket in self._live()), default=0), MAX_SEQ)
            suffix = os.urandom(4).hex()
            new = self.path / f"{NEW_PREFIX}{suffix}"
            final = self.path / f"t-{seq:010d}-{suffix}.json"
            try:
                fd = os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL | OPEN_FLAGS, 0o644)
            except OSError as err:
                raise _error(err) from err
            ticket = OwnTicket(final, fd, seq, expected, limit, int(time.time()))
            try:
                os.fchmod(fd, 0o644)
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                ticket._write()
                os.rename(new, final)
            except BaseException as err:
                with contextlib.suppress(OSError):
                    os.unlink(new)
                os.close(fd)
                if isinstance(err, OSError):
                    raise _error(err) from err
                raise
        return ticket

    def snapshot(self) -> Snapshot:
        self._ensure()
        tickets = self._live()
        try:
            fd = _open_regular(self.path / TURN_LOCK)
        except FileNotFoundError:
            held = False
        except OSError as err:
            raise FolderError(NOT_LOCKABLE) from err
        else:
            try:
                held = _probe(fd)
            finally:
                os.close(fd)
        return Snapshot(tuple(tickets), held)

    def try_turn(self) -> bool:
        """Take ``turn.lock`` without waiting and keep it; False when another holds it."""
        if self._turn >= 0:
            return True
        self._ensure()
        try:
            fd = _lock_file(self.path / TURN_LOCK, 0)
        except OSError as err:
            raise _error(err, NOT_LOCKABLE) from err
        if fd is None:
            return False
        self._turn = fd
        return True

    def release_turn(self) -> None:
        if self._turn >= 0:
            with contextlib.suppress(OSError):
                os.close(self._turn)
            self._turn = -1

    def close(self) -> None:
        self.release_turn()


def _make_folder(path: Path) -> None:
    """Create ``path`` and its missing parents with mode 0700, whatever the umask."""
    if path.is_dir():
        return
    if path.parent != path:
        _make_folder(path.parent)
    try:
        os.mkdir(path, 0o700)
    except FileExistsError:
        return
    os.chmod(path, 0o700)


# ---------------------------------------------------------------------- the turn (T§3.5)

class Observations:
    """What one runner remembers between its looks at the queue, by its monotonic clock."""

    def __init__(self) -> None:
        self.running_since: dict[str, float] = {}  # ticket name -> first seen running
        self.free_since: Optional[float] = None  # the turn available without interruption
        self.unexplained_since: Optional[float] = None  # `turn.lock` held with no live running ticket
        self.changed: dict[str, tuple[float, float]] = {}  # ticket name -> (mtime, when it was seen to change)
        self.passed: set[str] = set()  # tickets passed over for the rest of this wait


def _expired(ticket: SharedTicket, seen: Observations, now: float, monotonic: float, longest_turn: float) -> bool:
    elapsed = monotonic - seen.running_since[ticket.name]
    if ticket.started_at is not None:
        elapsed = max(elapsed, now - ticket.started_at)
    allowed = longest_turn if ticket.limit is None else min(ticket.limit + GRACE_SECONDS, longest_turn)
    return elapsed > allowed


def decide(me: str, snapshot: Snapshot, seen: Observations, now: float, monotonic: float, longest_turn: float) -> str:
    """``wait``, ``try`` (take `turn.lock`, and go on waiting when that fails) or ``overrun`` (start without it) for
    the ticket ``me``. Updates ``seen`` and does nothing else."""
    for ticket in snapshot.tickets:
        if ticket.name not in seen.changed or seen.changed[ticket.name][0] != ticket.mtime:
            seen.changed[ticket.name] = (ticket.mtime, monotonic)
    running = [ticket for ticket in snapshot.tickets if ticket.state == "running" and ticket.name != me]
    seen.running_since = {t.name: seen.running_since.get(t.name, monotonic) for t in running}
    expired = [_expired(ticket, seen, now, monotonic, longest_turn) for ticket in running]
    if snapshot.turn_held and not running:
        if seen.unexplained_since is None:
            seen.unexplained_since = monotonic
    else:
        seen.unexplained_since = None
    blocked_by_run = not all(expired)
    explained = bool(running) and all(expired) or (
        seen.unexplained_since is not None and monotonic - seen.unexplained_since > longest_turn)
    available = not blocked_by_run and (not snapshot.turn_held or explained)
    if not available:
        seen.free_since = None
    elif seen.free_since is None:
        seen.free_since = monotonic

    mine = next((ticket for ticket in snapshot.tickets if ticket.name == me), None)
    if mine is None:
        return "wait"

    def ahead() -> list[SharedTicket]:
        return [t for t in snapshot.tickets if (t.seq, t.name) < (mine.seq, mine.name) and t.state != "running"
                and t.name not in seen.passed]

    def stale(ticket: SharedTicket) -> bool:
        return monotonic - seen.changed[ticket.name][1] >= STALE_SECONDS

    lower = ahead()
    if lower and seen.free_since is not None and monotonic - seen.free_since >= PASS_SECONDS:
        passing = [t for t in lower if stale(t)]
        # a live ticket behind stale ones has to pass them over itself first: it gets a second minute, so that no
        # runner behind it, which may have passed them already, overtakes it
        behind = any((t.seq, t.name) < (lower[0].seq, lower[0].name) and stale(t) for t in snapshot.tickets
                     if t.state != "running")
        if not passing and (not behind or monotonic - seen.free_since >= 2 * PASS_SECONDS):
            passing = lower[:1]
        if passing:
            seen.passed.update(t.name for t in passing)
            seen.free_since = monotonic  # the next one ahead gets its own time to take the turn
            lower = ahead()
    if lower or not available:
        return "wait"
    return "overrun" if snapshot.turn_held else "try"


# ---------------------------------------------------------------------- the estimate (T§3.6)

def estimate(me: Optional[str], snapshot: Snapshot, now: float, expected: Optional[int] = None) -> Estimate:
    """Position, wait and end of the ticket ``me``; without a ticket in the queue (no turn folder), a run of
    ``expected`` seconds that starts at once."""
    mine = next((ticket for ticket in snapshot.tickets if ticket.name == me), None)
    if mine is None:
        own = ASSUMED_SECONDS if expected is None else expected
        return Estimate(1, 0, math.ceil(own), expected is None, False)
    assumed = False
    overdue = False

    def duration(ticket: SharedTicket) -> float:
        nonlocal assumed
        if ticket.expected is None:
            assumed = True
            return ASSUMED_SECONDS
        return ticket.expected

    def left(ticket: SharedTicket) -> float:
        nonlocal overdue
        total = duration(ticket)
        elapsed = 0.0 if ticket.started_at is None else max(0.0, now - ticket.started_at)
        if total > elapsed:
            return total - elapsed
        overdue = True
        return elapsed / 2  # F§4: expected to last 1.5 times what it has lasted so far

    if mine.state == "running":
        end = left(mine)
        return Estimate(1, 0, math.ceil(end), assumed, overdue)
    ahead = [t for t in snapshot.tickets if t.name != me
             and (t.state == "running" or (t.seq, t.name) < (mine.seq, mine.name))]
    wait = sum(left(t) if t.state == "running" else duration(t) for t in ahead)
    end = wait + duration(mine)
    return Estimate(1 + len(ahead), math.ceil(wait), math.ceil(end), assumed, overdue)


def suggested(end_seconds: float) -> int:
    """The suggested time to wait for a run that ends in ``end_seconds``."""
    return max(1, math.ceil(1.5 * end_seconds))


# ---------------------------------------------------------------------- checks (T§10)

@dataclass(frozen=True)
class Check:
    problem: Optional[str]  # why the folder cannot be used
    network: Optional[str]  # its filesystem type when that is a network filesystem


def _filesystem(path: Path) -> Optional[str]:
    """The type of the longest mount point containing ``path``, from the mount table."""
    target = os.path.realpath(path)
    best, found = -1, None
    try:
        with open(MOUNTINFO, encoding="utf-8", errors="surrogateescape") as handle:
            lines = handle.read().splitlines()
    except OSError:
        return None
    for line in lines:
        fields = line.split()
        if "-" not in fields or len(fields) < 5:
            continue
        point = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), fields[4])
        kind = fields.index("-") + 1
        inside = target == point or target.startswith(point.rstrip("/") + "/")
        if inside and len(point) >= best and kind < len(fields):  # a later mount over the same point wins
            best, found = len(point), fields[kind]
    return found


def _lock_problem(path: Path) -> Optional[str]:
    try:
        fd, name = tempfile.mkstemp(prefix=".check-", dir=path)
    except OSError as err:
        return _error(err).reason
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        second = os.open(name, os.O_RDONLY | OPEN_FLAGS)
        try:
            fcntl.flock(second, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return None
        finally:
            os.close(second)
        return NOT_LOCKABLE
    except OSError:
        return NOT_LOCKABLE
    finally:
        os.close(fd)
        with contextlib.suppress(OSError):
            os.unlink(name)


def check(path: Path, create: bool = False) -> Check:
    """Whether the folder exists, can be written and holds a lock, and whether it is on a network filesystem."""
    problem: Optional[str] = None
    try:
        if create:
            _make_folder(path)
        if not stat.S_ISDIR(os.stat(path).st_mode):
            problem = NOT_WRITABLE
    except OSError as err:
        problem = _error(err).reason
    if problem is None:
        problem = _lock_problem(path)
    kind = _filesystem(path)
    network = kind if kind is not None and (kind in NETWORK_TYPES or kind.startswith("fuse.")) else None
    return Check(problem, network)


def commands(path: Path) -> list[str]:
    """The commands that prepare a shared turn folder."""
    quoted = shlex.quote(str(path))
    return [f"mkdir -p {quoted}", f"chmod 1777 {quoted}"]
