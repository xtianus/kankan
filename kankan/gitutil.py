"""Thin wrapper around the git command line (argument lists only, never a shell)."""

from __future__ import annotations

import contextlib
import contextvars
import os
import subprocess
from pathlib import Path
from typing import Any, Iterator, List, Mapping, Optional, Union

from kankan import clock
from kankan.errors import KankanError, Status

PathLike = Union[str, Path]

# the monotonic time no Git command started in this context may run past (``deadline``), or None
_DEADLINE: contextvars.ContextVar[Optional[float]] = contextvars.ContextVar("gitutil_deadline", default=None)


@contextlib.contextmanager
def deadline(at: Optional[float]) -> Iterator[None]:
    """Within the block, every Git command is cut off at the monotonic time ``at`` (``subprocess.TimeoutExpired``,
    also raised before starting one once ``at`` has passed): a bounded write window (limit-reassign T§2). Nested
    blocks keep the earlier deadline; ``None`` lifts it (a ref transaction is never cut off half-way)."""
    previous = _DEADLINE.get()
    token = _DEADLINE.set(None if at is None else at if previous is None else min(previous, at))
    try:
        yield
    finally:
        _DEADLINE.reset(token)


@contextlib.contextmanager
def uninterrupted() -> Iterator[None]:
    """A Git write in a ``deadline`` block: refused (``subprocess.TimeoutExpired``) once the deadline has passed, and
    otherwise never cut off once started, so it cannot leave a lock file (``index.lock``, a ref lock) behind."""
    _bounded([], None)
    with deadline(None):
        yield


def _lockless(env: Mapping[str, str] | Mapping[bytes, bytes] | None
              ) -> Mapping[str, str] | Mapping[bytes, bytes] | None:
    """Under a deadline a command may be cut off: it takes no optional lock (``git status`` refreshing the index), so
    a killed read leaves no lock file behind."""
    if _DEADLINE.get() is None:
        return env
    if env is None:
        return {**os.environ, "GIT_OPTIONAL_LOCKS": "0"}
    text: dict[str, str] = {key: value for key, value in env.items() if isinstance(key, str) and isinstance(value, str)}
    if len(text) == len(env):
        return {**text, "GIT_OPTIONAL_LOCKS": "0"}
    raw: dict[bytes, bytes] = {key: value for key, value in env.items()
                               if isinstance(key, bytes) and isinstance(value, bytes)}
    return {**raw, b"GIT_OPTIONAL_LOCKS": b"0"} if len(raw) == len(env) else env


def _bounded(args: List[str], timeout: float | None) -> float | None:
    at = _DEADLINE.get()
    if at is None:
        return timeout
    left = at - clock.monotonic()
    if left <= 0:
        raise subprocess.TimeoutExpired(["git", *args], 0)
    return left if timeout is None else min(timeout, left)


def run(repo: PathLike, args: List[str], input: Optional[str] = None, check: bool = True,
        env: Mapping[str, str] | Mapping[bytes, bytes] | None = None,
        timeout: float | None = None) -> subprocess.CompletedProcess[str]:
    """Run ``git -C repo args``; on failure with ``check`` raise INTERNAL_ERROR with git's stderr."""
    proc = subprocess.run(["git", "-C", str(repo), *args], input=input, capture_output=True, text=True,
                          env=_lockless(env), timeout=_bounded(args, timeout))
    if check and proc.returncode != 0:
        raise KankanError(Status.INTERNAL_ERROR, f"git {args[0]} failed: {proc.stderr.strip()}",
                          {"args": args, "stderr": proc.stderr.strip()})
    return proc


def out(repo: PathLike, args: List[str], **kwargs: Any) -> str:
    """Return the stdout of ``run``, passing through its keyword arguments."""
    return run(repo, args, **kwargs).stdout.strip()


def rev(repo: PathLike, name: str) -> Optional[str]:
    """Resolve ``name`` to a full object id, or None if it does not exist."""
    proc = run(repo, ["rev-parse", "--verify", "-q", name], check=False)
    return proc.stdout.strip() if proc.returncode == 0 else None


def is_ancestor(repo: PathLike, ancestor: str, descendant: str) -> bool:
    return run(repo, ["merge-base", "--is-ancestor", ancestor, descendant], check=False).returncode == 0


def run_bytes(repo: PathLike, args: List[str], check: bool = True,
              env: Mapping[str, str] | Mapping[bytes, bytes] | None = None,
              timeout: float | None = None, *, input: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
    """Like ``run`` but with raw bytes output (file names that are not UTF-8, or that hold ``\\r``)."""
    proc = subprocess.run(["git", "-C", str(repo), *args], input=input, capture_output=True, env=_lockless(env),
                          timeout=_bounded(args, timeout))
    if check and proc.returncode != 0:
        stderr = proc.stderr.decode("utf-8", "replace").strip()
        raise KankanError(Status.INTERNAL_ERROR, f"git {args[0]} failed: {stderr}", {"args": args, "stderr": stderr})
    return proc
