"""Readers of the usage records each harness keeps of its own requests (card-cost T§2). They return values, write
nothing and know nothing of cards. Bad data never raises: it sets ``unreadable`` and leaves the rest of the answer."""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import stat
import tempfile
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Collection, Iterator, Mapping, Optional, Sequence

SESSION_STORES = {"claude": ("CLAUDE_CONFIG_DIR", ".claude"), "codex": ("CODEX_HOME", ".codex")}
KINDS = ("input", "cache_write", "cache_read", "output")
UNKNOWN_MODEL = "unknown"
DEVIN_BUSY_SECONDS = 5.0
# 3.10's ``fromisoformat`` takes a fraction of exactly 3 or 6 digits and no ``Z``; Devin writes nanoseconds
_FRACTION = re.compile(r"\.(\d+)")
_CLAUDE_KEYS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
_DEVIN_KEYS = ("input_tokens", "cache_creation_tokens", "cache_read_tokens", "output_tokens")


# ---------------------------------------------------------------------- values (T§2.1)

@dataclass
class Counts:
    """Tokens by kind; None when the harness did not report the kind."""
    input: Optional[int] = None
    cache_write: Optional[int] = None
    cache_read: Optional[int] = None
    output: Optional[int] = None

    def add(self, other: Counts) -> None:
        for kind in KINDS:
            value = getattr(other, kind)
            if value is not None:
                current = getattr(self, kind)
                setattr(self, kind, value if current is None else current + value)

    def as_dict(self) -> dict[str, Optional[int]]:
        return {kind: getattr(self, kind) for kind in KINDS}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Counts:
        return cls(**{kind: data.get(kind) if is_count(data.get(kind)) else None for kind in KINDS})


@dataclass
class Session:
    id: str
    parent: Optional[str] = None
    created_at: Optional[float] = None
    models: dict[str, Counts] = field(default_factory=dict)
    requests: int = 0
    uncounted: int = 0  # identifiable answers of the window of which no copy had usable usage

    def count(self, model: Optional[str], counts: Counts) -> None:
        self.models.setdefault(model or UNKNOWN_MODEL, Counts()).add(counts)


@dataclass
class Reading:
    sessions: list[Session] = field(default_factory=list)
    unreadable: bool = False
    failed: bool = False  # an I/O error, which may pass; always with ``unreadable``
    # the Codex threads the sessions descend from, not written since the window began: they tell only whose those are
    ancestors: list[Session] = field(default_factory=list)

    def fail(self) -> None:
        self.unreadable = self.failed = True

    def fail_database(self, err: Exception) -> None:
        """A busy or unreadable database may pass; a damaged one or a changed schema does not."""
        self.unreadable = True
        self.failed = self.failed or isinstance(err, OSError) \
            or (isinstance(err, sqlite3.OperationalError) and not str(err).startswith("no such "))


def sessions(harness: str, store: Path, cwd: str, since: float, until: float,
             leave_out: Collection[str] = ()) -> Reading:
    """Every session started in ``cwd`` before ``until`` that was written at or after ``since``, but those of
    ``leave_out``. They are left out before the requests are counted: the file of a fork repeats those of its parent,
    which must stay the parent's."""
    return _read(harness, store, cwd, None, since, until, frozenset(leave_out))


def by_id(harness: str, store: Path, cwd: str, ids: Collection[str], since: float, until: float) -> Reading:
    """The named sessions and the Codex threads that descend from them, whenever they were created."""
    return _read(harness, store, cwd, frozenset(ids), since, until)


def resolve_store(harness: str, env: Mapping[str, str], worktree: str) -> Optional[Path]:
    if harness not in SESSION_STORES:
        return None
    variable, default = SESSION_STORES[harness]
    value = env.get(variable)
    folder = Path(value).expanduser() if value else Path(env.get("HOME") or Path.home()) / default
    return (Path(worktree) / folder).resolve()


def store(harness: str, env: Mapping[str, str], worktree: str) -> Optional[Path]:
    """Where ``harness``, run in ``worktree`` with ``env``, keeps its records."""
    if harness != "devin":
        return resolve_store(harness, env, worktree)
    value = env.get("XDG_DATA_HOME")
    data = Path(value).expanduser() if value else Path(env.get("HOME") or Path.home()) / ".local" / "share"
    return (Path(worktree) / data / "devin" / "cli").resolve()


def _read(harness: str, folder: Path, cwd: str, ids: Optional[frozenset[str]], since: float, until: float,
          leave_out: frozenset[str] = frozenset()) -> Reading:
    reading = Reading()
    if harness == "claude":  # the only one whose requests are told apart across files
        _claude(reading, folder, cwd, ids, since, until, leave_out)
    elif harness in ("codex", "devin"):
        (_codex if harness == "codex" else _devin)(reading, folder, cwd, ids, since, until)
        reading.sessions = [s for s in reading.sessions if s.id not in leave_out]
    if ids is None:  # a session of the folder's next card must not be taken for one of this window
        reading.sessions = [s for s in reading.sessions if s.created_at is None or s.created_at < until]
    return reading


# ---------------------------------------------------------------------- shared checks

def is_count(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _numbers(data: Mapping[str, Any], keys: tuple[str, ...]) -> Optional[list[Optional[int]]]:
    """The values of ``keys``, None for a missing or null one; None as a whole when one is not a count."""
    values = [data.get(key) for key in keys]
    return values if all(value is None or is_count(value) for value in values) else None


def _time(value: Any) -> Optional[float]:
    """An aware ISO-8601 time as epoch seconds."""
    if not isinstance(value, str):
        return None
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    text = _FRACTION.sub(lambda m: "." + m[1][:6].ljust(6, "0"), text, count=1)
    try:
        parsed = datetime.fromisoformat(text)
        return parsed.timestamp() if parsed.tzinfo is not None else None
    except (ValueError, OverflowError, OSError):
        return None


def _decode(text: Any) -> Optional[dict[str, Any]]:
    try:
        data = json.loads(text)
    except (ValueError, TypeError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def _lines(reading: Reading, path: Path, wanted: tuple[str, ...] = ()) -> Iterator[dict[str, Any]]:
    """The objects of a JSON Lines file, of the lines holding one of ``wanted`` when given. A last line that is not
    complete JSON is left out: the harness may be writing it (T§2.1)."""
    bad = False  # a bad line counts only once another line follows it
    try:
        with path.open(encoding="utf-8", errors="replace") as stream:
            for line in stream:
                if bad:
                    reading.unreadable, bad = True, False
                if wanted and not any(word in line for word in wanted):
                    continue
                data = _decode(line)
                if data is not None:
                    yield data
                else:
                    try:
                        json.loads(line)
                    except (ValueError, RecursionError):
                        bad = bool(line.strip())
                    else:
                        reading.unreadable = True  # valid JSON of an unexpected shape
    except OSError:
        reading.fail()


def _scan(reading: Reading, folder: Path) -> list[os.DirEntry[str]]:
    try:
        with os.scandir(folder) as entries:
            return sorted(entries, key=lambda e: e.name)
    except (FileNotFoundError, NotADirectoryError):
        return []
    except OSError:
        reading.fail()
        return []


def _recent(reading: Reading, path: Path, since: float) -> bool:
    """Whether ``path`` is a file written at or after ``since``."""
    try:
        found = path.stat()
    except FileNotFoundError:
        return False
    except OSError:
        reading.fail()
        return False
    return stat.S_ISREG(found.st_mode) and found.st_mtime >= since


# ---------------------------------------------------------------------- Claude Code (T§2.2)

def _claude(reading: Reading, folder: Path, cwd: str, ids: Optional[frozenset[str]], since: float,
            until: float, leave_out: frozenset[str]) -> None:
    # the slug of ``partners.delete_session``
    project = folder / "projects" / re.sub(r"[^A-Za-z0-9-]", "-", cwd)
    files: dict[str, list[Path]] = {}
    for entry in _scan(reading, project):
        path = Path(entry.path)
        if entry.name.endswith(".jsonl"):
            files.setdefault(entry.name[:-len(".jsonl")], []).insert(0, path)
            continue
        for sub in _scan(reading, path / "subagents"):
            if sub.name.startswith("agent-") and sub.name.endswith(".jsonl"):
                files.setdefault(entry.name, []).append(Path(sub.path))
    # a named session is read however old it is; the others only when written since the window began
    oldest = since if ids is None else float("-inf")
    unanswered: dict[str, Session] = {}  # ids without usage so far, with the session that first showed them
    counted: set[str] = set()  # a fork copies earlier entries into its file: each id counts once per call
    for name, paths in sorted(files.items()):
        if name in leave_out or (ids is not None and name not in ids):
            continue
        readable = [path for path in paths if _recent(reading, path, oldest)]
        if not readable:
            continue
        session = Session(name)
        for path in readable:
            first: Optional[float] = None
            for data in _lines(reading, path):
                if first is None:
                    first = _time(data.get("timestamp"))
                if data.get("type") == "assistant":
                    _claude_answer(reading, session, data, since, until, unanswered, counted)
            if first is not None and (session.created_at is None or path == project / f"{name}.jsonl"):
                session.created_at = first
        reading.sessions.append(session)
    for session in unanswered.values():
        session.uncounted += 1


def _claude_answer(reading: Reading, session: Session, data: Mapping[str, Any], since: float, until: float,
                   unanswered: dict[str, Session], counted: set[str]) -> None:
    message = data.get("message")
    if not isinstance(message, dict):
        reading.unreadable = True
        return
    if message.get("model") == "<synthetic>":
        return
    key, at = message.get("id"), _time(data.get("timestamp"))
    if not isinstance(key, str) or at is None:
        reading.unreadable = True
        return
    if not since <= at < until or key in counted:
        return
    unanswered.setdefault(key, session)
    usage = message.get("usage")
    if usage is None:
        return
    parts = usage.get("iterations") if isinstance(usage, dict) else None
    if not isinstance(parts, list) or not parts:
        parts = [usage]
    found: list[tuple[Optional[str], Counts]] = []
    for part in parts:
        values = _numbers(part, _CLAUDE_KEYS) if isinstance(part, dict) else None
        if values is None or all(value is None for value in values):
            reading.unreadable = True
            continue
        model = part.get("model") or message.get("model")
        found.append((model if isinstance(model, str) else None, Counts(*values)))
    if not found:
        return
    counted.add(key)
    unanswered.pop(key, None)
    session.requests += 1
    for model, counts in found:
        session.count(model, counts)


# ---------------------------------------------------------------------- Codex (T§2.3)

def _rollouts(reading: Reading, folder: Path) -> Iterator[Path]:
    errors: list[OSError] = []
    for base, names, files in os.walk(folder / "sessions", onerror=errors.append):
        names.sort()
        for name in sorted(files):
            if name.startswith("rollout-") and name.endswith(".jsonl"):
                yield Path(base) / name
    if any(not isinstance(err, (FileNotFoundError, NotADirectoryError)) for err in errors):
        reading.fail()


def _codex_meta(path: Path) -> Optional[dict[str, Any]]:
    """The ``session_meta`` of the first line; a rollout without a readable one may belong to any folder."""
    with path.open(encoding="utf-8", errors="replace") as stream:
        data = _decode(stream.readline())
    if data is None or data.get("type") != "session_meta":
        return None
    meta = data.get("payload")
    return meta if isinstance(meta, dict) else None


def _codex_parent(meta: Mapping[str, Any]) -> Optional[str]:
    value: Any = meta.get("source")
    for key in ("subagent", "thread_spawn", "parent_thread_id"):
        value = value.get(key) if isinstance(value, dict) else None
    return value if isinstance(value, str) else None


def _codex_ancestors(reading: Reading, found: Mapping[str, Session], older: Sequence[Path], cwd: str
                     ) -> dict[str, Session]:
    """The threads those of ``found`` descend from that are only in ``older``, told by the id in the file's name."""
    ancestors: dict[str, Session] = {}
    waiting = [session.parent for session in found.values()]
    while waiting:
        sid = waiting.pop()
        if sid is None or sid in found or sid in ancestors:
            continue
        for path in older:
            if not path.name.endswith(f"-{sid}.jsonl"):
                continue
            try:
                meta = _codex_meta(path)
            except FileNotFoundError:
                continue
            except OSError:
                reading.fail()
                continue
            if meta is None:  # whose the threads below it are is not known
                reading.unreadable = True
            elif meta.get("cwd") == cwd and meta.get("id") == sid:
                ancestors[sid] = Session(sid, _codex_parent(meta), _time(meta.get("timestamp")))
                waiting.append(ancestors[sid].parent)
                break
    return ancestors


def _codex(reading: Reading, folder: Path, cwd: str, ids: Optional[frozenset[str]], since: float,
           until: float) -> None:
    found: dict[str, Session] = {}
    files: dict[str, list[Path]] = {}
    older: list[Path] = []
    for path in _rollouts(reading, folder):
        named = ids is not None and any(path.name.endswith(f"-{sid}.jsonl") for sid in ids)
        if not _recent(reading, path, float("-inf") if named else since):
            older.append(path)
            continue
        try:
            meta = _codex_meta(path)
        except OSError:
            if named:  # one of the asked sessions; any other may belong to another folder (T§2.1)
                reading.fail()
            continue
        if meta is None or meta.get("cwd") != cwd:
            continue
        sid = meta.get("id")  # ``session_id`` is that of the root thread
        if not isinstance(sid, str):
            reading.unreadable = True
            continue
        session = found.setdefault(sid, Session(sid, _codex_parent(meta)))
        at = _time(meta.get("timestamp"))
        if at is not None and (session.created_at is None or at < session.created_at):
            session.created_at = at
        files.setdefault(sid, []).append(path)
    ancestors = _codex_ancestors(reading, found, older, cwd)
    reading.ancestors = list(ancestors.values())
    if ids is not None:
        wanted = set(ids)
        threads = [*found.values(), *ancestors.values()]
        while True:
            more = {s.id for s in threads if s.parent in wanted and s.id not in wanted}
            if not more:
                break
            wanted |= more
        found = {sid: session for sid, session in found.items() if sid in wanted}
    for sid, session in sorted(found.items()):
        previous: Any = None
        for path in files[sid]:
            model: Optional[str] = None
            for data in _lines(reading, path, ('"token_count"', '"turn_context"')):
                payload = data.get("payload")
                if not isinstance(payload, dict):
                    continue
                if data.get("type") == "turn_context":
                    name = payload.get("model")
                    model = name if isinstance(name, str) else None
                elif data.get("type") == "event_msg" and payload.get("type") == "token_count":
                    previous = _codex_request(reading, session, data, payload.get("info"), model, previous,
                                              since, until)
        reading.sessions.append(session)


def _codex_request(reading: Reading, session: Session, data: Mapping[str, Any], info: Any, model: Optional[str],
                   previous: Any, since: float, until: float) -> Any:
    """Count one ``token_count`` event; returns the running total a repetition is told by."""
    if info is None:  # an event that only reports the rate limits
        return previous
    at = _time(data.get("timestamp"))
    if not isinstance(info, dict) or at is None:
        reading.unreadable = True
        return previous
    total = info.get("total_token_usage")
    if total is not None and total == previous:
        return previous
    if since <= at < until:
        last = info.get("last_token_usage")
        keys = ("input_tokens", "cached_input_tokens", "cache_write_input_tokens", "output_tokens")
        values = _numbers(last, keys) if isinstance(last, dict) else None
        if values is None or all(value is None for value in values):
            reading.unreadable = True
        else:
            total_input, cached, written, output = values
            fresh = None if total_input is None else max(0, total_input - (cached or 0) - (written or 0))
            session.requests += 1
            session.count(model, Counts(fresh, written, cached, output))
    return total


# ---------------------------------------------------------------------- Devin (T§2.4)

@contextmanager
def _devin_open(folder: Path) -> Iterator[Optional[sqlite3.Connection]]:
    """The database, or None when there is none, without creating or changing a file next to it. ``mode=ro`` alone does
    not ensure that for a WAL database: it creates a missing ``-shm`` or ``-wal`` and rebuilds a stale ``-shm``.
    ``readonly_shm`` avoids it but needs the ``-shm``. ``immutable`` avoids it but ignores the ``-wal``, so it serves
    only when there is no log content. Else a copy of both is read. Another program may remove the ``-shm`` before
    SQLite opens it: the way is then chosen again. When it removes the ``-wal`` too, an empty one can be left."""
    path = (folder / "sessions.db").resolve()
    if not path.is_file():
        yield None
        return
    with path.open("rb") as stream:
        wal_mode = stream.read(20)[18:20] == b"\x02\x02"
    with tempfile.TemporaryDirectory() as scratch:
        try:
            database = _devin_connect(path, wal_mode, Path(scratch).resolve())
        except sqlite3.OperationalError:
            if not wal_mode or _beside(path, "-shm").exists():
                raise
            database = _devin_connect(path, wal_mode, Path(scratch).resolve())
        with closing(database):
            yield database


def _beside(path: Path, suffix: str) -> Path:
    return path.with_name(path.name + suffix)


def _devin_connect(path: Path, wal_mode: bool, scratch: Path) -> sqlite3.Connection:
    """A connection that has opened its files, which SQLite does only at the first query."""
    query = "?mode=ro"
    if wal_mode:
        wal = _beside(path, "-wal")
        if wal.is_file() and _beside(path, "-shm").exists():
            query += "&readonly_shm=1"
        elif wal.is_file() and wal.stat().st_size:
            for source in (path, wal):
                shutil.copyfile(source, scratch / source.name)
            path = scratch / path.name
        else:
            query += "&immutable=1"
    database = sqlite3.connect(path.as_uri() + query, uri=True, timeout=DEVIN_BUSY_SECONDS)
    try:
        database.execute("select count(*) from sqlite_master").fetchone()
    except sqlite3.Error:
        database.close()
        raise
    return database


def _devin_sessions(database: sqlite3.Connection, cwd: str) -> list[tuple[Any, ...]]:
    return database.execute("select id, model, created_at, last_activity_at from sessions "
                            "where working_directory = ? order by created_at, id", (cwd,)).fetchall()


def _devin_messages(database: sqlite3.Connection, sid: str) -> Iterator[Any]:
    for (text,) in database.execute("select chat_message from message_nodes where session_id = ? order by row_id",
                                    (sid,)):
        yield text


def _devin(reading: Reading, folder: Path, cwd: str, ids: Optional[frozenset[str]], since: float,
           until: float) -> None:
    try:
        with _devin_open(folder) as database:
            if database is None:
                return
            for sid, model, created, active in _devin_sessions(database, cwd):
                if ids is not None and sid not in ids:
                    continue
                if not isinstance(sid, str) or not is_count(active) or not is_count(created):
                    reading.unreadable = True
                    continue
                if ids is None and active < int(since):  # the column holds whole seconds
                    continue
                session = Session(sid, created_at=float(created))
                seen: set[tuple[bool, str]] = set()
                for text in _devin_messages(database, sid):
                    _devin_answer(reading, session, _decode(text), model, since, until, seen)
                session.uncounted = len({key for _, key in seen}) - sum(counted for counted, _ in seen)
                reading.sessions.append(session)
    except (sqlite3.Error, OSError, ValueError) as err:
        reading.fail_database(err)


def _devin_answer(reading: Reading, session: Session, message: Optional[dict[str, Any]], default: Any, since: float,
                  until: float, seen: set[tuple[bool, str]]) -> None:
    """``seen`` holds (counted, id): the same request is stored in several rows."""
    if message is None:
        reading.unreadable = True
        return
    if message.get("role") != "assistant":
        return
    metadata = message.get("metadata")
    if not isinstance(metadata, dict):
        reading.unreadable = True
        return
    key = metadata.get("request_id") or message.get("message_id")
    at = _time(metadata.get("created_at"))
    if not isinstance(key, str) or at is None:
        reading.unreadable = True
        return
    if not since <= at < until:
        return
    seen.add((False, key))
    metrics = metadata.get("metrics")
    if metrics is None or (True, key) in seen:
        return
    values = _numbers(metrics, _DEVIN_KEYS) if isinstance(metrics, dict) else None
    if values is None or all(value is None for value in values):
        reading.unreadable = True
        return
    seen.add((True, key))
    name = metadata.get("generation_model") or default
    session.requests += 1
    session.count(name if isinstance(name, str) else None, Counts(*values))


def prompted(store: Path, cwd: str, text: str, since: float) -> tuple[set[str], Reading]:
    """The Devin sessions of ``cwd`` active since ``since`` whose first user messages (those before the model's first
    answer) hold ``text``, and a reading without sessions that says what was unreadable (T§4)."""
    found: set[str] = set()
    reading = Reading()
    try:
        with _devin_open(store) as database:
            if database is None:
                return found, reading
            for sid, _, _, active in _devin_sessions(database, cwd):
                if not isinstance(sid, str) or not is_count(active):
                    reading.unreadable = True
                    continue
                if active < int(since):
                    continue
                for raw in _devin_messages(database, sid):
                    message = _decode(raw)
                    if message is None:
                        reading.unreadable = True
                        continue
                    if message.get("role") == "assistant":
                        break
                    content = message.get("content")
                    if message.get("role") == "user" and isinstance(content, str) and text in content:
                        found.add(sid)
                        break
    except (sqlite3.Error, OSError, ValueError) as err:
        reading.fail_database(err)
    return found, reading
