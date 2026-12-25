"""Shared project paths, atomic JSON, file locks and registry-block operations."""

from __future__ import annotations

import contextlib
import errno
import fcntl
import json
import os
import re
import stat
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ContextManager, Iterator, Optional, Tuple

from kankan import clock, faults, gitutil
from kankan.errors import KankanError, Status

REGISTRY_START = "--- kankan-registry ---"
REGISTRY_END = "--- end kankan-registry ---"


def atomic_write_json(path: Path, obj: object, *, sort_keys: bool = True) -> None:
    """Write JSON to a temp file in the same directory, fsync, then rename over ``path``."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.")
    try:
        os.write(fd, (json.dumps(obj, indent=2, sort_keys=sort_keys, default=str) + "\n").encode())
        os.fsync(fd)
        os.close(fd)
        fd = -1
        faults.point("before_replace")
        os.replace(tmp, path)
    finally:
        if fd >= 0:
            os.close(fd)
        if os.path.exists(tmp):
            os.unlink(tmp)


def read_json(path: Path, default: object) -> Any:
    try:
        with open(path) as handle:
            return json.load(handle)
    except FileNotFoundError:
        return default


@dataclass
class Paths:
    repo: Path
    gcd: Path
    kankan_dir: Path
    project: str
    worktree_root: Path

    @classmethod
    def discover(cls, cwd: gitutil.PathLike, raw: dict[str, Any] | None = None) -> "Paths":
        # bytes read as file names, so that a non-ASCII folder is found whatever the locale
        proc = gitutil.run_bytes(cwd, ["rev-parse", "--path-format=absolute", "--git-common-dir"], check=False)
        if proc.returncode != 0:
            raise KankanError(Status.CONFIG_ERROR, f"{cwd} is not inside a Git repository")
        gcd = Path(os.fsdecode(proc.stdout.strip()))
        first = os.fsdecode(gitutil.run_bytes(cwd, ["worktree", "list", "--porcelain"]).stdout.split(b"\n", 1)[0])
        repo = Path(first.split(" ", 1)[1]) if first.startswith("worktree ") else gcd.parent
        kankan_dir = gcd / "kankan"
        if raw is None:
            raw = read_json(kankan_dir / "config.json", {}) or {}
        project = raw.get("project_name") or repo.name
        root = raw.get("worktree_root")
        worktree_root = Path(root) if root else Path(os.path.expanduser("~")) / "coding" / ".kankan" / project
        return cls(repo=repo, gcd=gcd, kankan_dir=kankan_dir, project=project, worktree_root=worktree_root)

    @property
    def seats_dir(self) -> Path:
        return self.kankan_dir / "seats"

    def seat_worktree(self, seat: str) -> Path:
        return self.worktree_root / seat

    def blocked_worktree(self, short: str) -> Path:
        return self.worktree_root / f"blocked-{short}"


def user_credentials_path() -> Path:
    return Path(os.path.expanduser("~")) / ".config" / "kankan" / "credentials"


class CredentialsNotFound(KankanError):
    """No complete Trello credential pair was found."""


_LOCK_DEPTH: dict[str, list[int]] = {}
_LOCK_GUARD = threading.Lock()


class FileLockTimeout(KankanError):
    """The file lock was busy until the caller's deadline."""


@contextlib.contextmanager
def file_lock(path: Path, timeout: float = 60, what: str = "lock", nofollow: bool = False) -> Iterator[None]:
    """Exclusive flock with a polling deadline; reentrant within one process. The file is never deleted.

    With ``nofollow`` (``kankan destroy``) neither the lock file nor its directory may be a symbolic link and the
    lock must be a regular file: both are opened with ``O_NOFOLLOW``, the file relative to its directory's
    descriptor, and anything else raises ``OSError`` before a file is created anywhere."""
    key = str(path)
    with _LOCK_GUARD:
        entry = _LOCK_DEPTH.get(key)
        if entry is not None and entry[1] == threading.get_ident():
            entry[2] += 1
            reentered = True
        else:
            reentered = False
    if reentered:
        try:
            yield
        finally:
            with _LOCK_GUARD:
                _LOCK_DEPTH[key][2] -= 1
        return
    if nofollow:
        fd = open_nofollow(Path(path), os.O_RDWR | os.O_CREAT)
    else:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    deadline = clock.monotonic() + timeout
    try:
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if clock.monotonic() >= deadline:
                    raise FileLockTimeout(Status.INTERNAL_ERROR, f"timed out waiting for the {what} ({path})")
                import time
                time.sleep(0.05)
        with _LOCK_GUARD:
            _LOCK_DEPTH[key] = [fd, threading.get_ident(), 1]
        try:
            yield
        finally:
            with _LOCK_GUARD:
                del _LOCK_DEPTH[key]
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def open_nofollow(path: Path, flags: int) -> int:
    """Open ``path`` without following a symbolic link at its last two components: the parent directory is created
    if absent (never through a link) and opened with ``O_DIRECTORY | O_NOFOLLOW``, the file relative to it with
    ``O_NOFOLLOW | O_NONBLOCK`` (a FIFO never blocks). Anything but a regular file raises ``OSError``."""
    path = Path(path)
    try:
        os.mkdir(path.parent, 0o700)
    except FileExistsError:
        pass
    parent = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        fd = os.open(path.name, flags | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, 0o600, dir_fd=parent)
    finally:
        os.close(parent)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(errno.EINVAL, "not a regular file", str(path))
    except BaseException:
        os.close(fd)
        raise
    return fd


def project_lock(paths: Paths, timeout: float = 60, nofollow: bool = False) -> ContextManager[None]:
    return file_lock(paths.kankan_dir / "project.lock", timeout, "project lock", nofollow=nofollow)


def registry_block(desc: str) -> dict[str, str] | None:
    match = re.search(re.escape(REGISTRY_START) + r"\n(.*?)\n?" + re.escape(REGISTRY_END), desc or "", re.S)
    if not match:
        return None
    result = {}
    for line in match.group(1).splitlines():
        if ":" in line:
            name, value = line.split(":", 1)
            result[name.strip()] = value.strip()
    return result


def write_registry_block(desc: str, fields: dict[str, str]) -> str:
    """Replace (or append) only the delimited registry block in a board description."""
    block = REGISTRY_START + "\n" + "".join(f"{k}: {v}\n" for k, v in fields.items()) + REGISTRY_END
    pattern = re.compile(re.escape(REGISTRY_START) + r".*?" + re.escape(REGISTRY_END), re.S)
    if pattern.search(desc or ""):
        return pattern.sub(lambda _: block, desc, count=1)
    desc = desc or ""
    if desc and not desc.endswith("\n"):
        desc += "\n"
    if desc:
        desc += "\n"
    return desc + block + "\n"


def registry_state(desc: str) -> Tuple[str, Optional[str]]:
    """Classify the registry block of a board description: absent, valid (with its registry-id) or malformed."""
    desc = desc or ""
    starts, ends = desc.count(REGISTRY_START), desc.count(REGISTRY_END)
    if starts == 0 and ends == 0:
        return "absent", None
    if starts != 1 or ends != 1 or desc.index(REGISTRY_START) > desc.index(REGISTRY_END):
        return "malformed", None
    match = re.search(re.escape(REGISTRY_START) + r"\n(.*?)\n?" + re.escape(REGISTRY_END), desc, re.S)
    ids = [line.split(":", 1)[1].strip() for line in (match.group(1).splitlines() if match else [])
           if ":" in line and line.split(":", 1)[0].strip() == "registry-id"]
    # one registry-id line, never two (even equal): a second one makes the owner ambiguous
    return ("valid", ids[0]) if len(ids) == 1 and ids[0] else ("malformed", None)


def remove_registry_block(desc: str) -> str:
    """Inverse of ``write_registry_block``: drop the block and, for a block at the end, the separator it added.

    A block in the middle is removed alone, leaving the text around it byte for byte.
    """
    desc = desc or ""
    match = re.search(re.escape(REGISTRY_START) + r".*?" + re.escape(REGISTRY_END), desc, re.S)
    if not match:
        return desc
    before, after = desc[:match.start()], desc[match.end():]
    if after not in ("", "\n"):
        return before + after
    return before[:-2] if before.endswith("\n\n") else before
