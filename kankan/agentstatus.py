"""Short-lived channels for the agent's own status statements (agents technical §5.5)."""

from __future__ import annotations

import os
import re
import select
import shlex
import stat
import threading
import time
from abc import ABC, abstractmethod
from collections import deque
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, TypeAlias

from kankan.errors import KankanError
from kankan.tmux import Tmux

Status: TypeAlias = Literal["ready", "busy", "exited"]
STATUSES = ("ready", "busy", "exited")

_OSC_START = b"\x1b]"
_OSC_END = re.compile(rb"[\x07\x1b]")
_MAX_SEQUENCE_BYTES = 4096
_READ_BYTES = 65536
_EVENT_LIMIT = 256
_READ_POLL_SECONDS = 0.05
_DRAIN_SECONDS = 0.25


@dataclass(frozen=True)
class StatusConfig:
    channel: Literal["osc"]
    osc: int
    values: dict[str, Status]
    key: str = "state"
    require: dict[str, str] = field(default_factory=dict)
    confirm: dict[str, tuple[Status, ...]] = field(default_factory=dict)
    settle_seconds: float = 2
    confirm_seconds: float = 15
    silent_seconds: float = 20


@dataclass(frozen=True)
class Event:
    status: Status
    value: str
    at: float  # local monotonic time


@dataclass(frozen=True)
class UnknownValue:
    value: str


class OscParser:
    def __init__(self, config: StatusConfig) -> None:
        self.config: StatusConfig = config
        self._prefix: bytes = f"\x1b]{config.osc};".encode()
        self._carry: bytes = b""

    def feed(self, chunk: bytes, at: float) -> list[Event | UnknownValue]:
        data = self._carry + chunk
        self._carry = b""
        events: list[Event | UnknownValue] = []
        cursor = 0
        while cursor < len(data):
            start = data.find(_OSC_START, cursor)
            if start < 0:
                # The ESC of the next OSC can be the last byte in a read.
                self._carry = b"\x1b" if data.endswith(b"\x1b") else b""
                break
            boundary = _OSC_END.search(data, start + len(_OSC_START))
            if boundary is None or boundary.group() == b"\x1b" and boundary.end() == len(data):
                if len(data) - start <= _MAX_SEQUENCE_BYTES:
                    self._carry = data[start:]
                elif data.endswith(b"\x1b"):
                    self._carry = b"\x1b"
                break
            end = boundary.start()
            if boundary.group() == b"\x1b":
                if data[boundary.end():boundary.end() + 1] != b"\\":
                    cursor = end  # a new escape, possibly a new OSC
                    continue
                cursor = boundary.end() + 1
            else:
                cursor = boundary.end()
            if cursor - start <= _MAX_SEQUENCE_BYTES and data.startswith(self._prefix, start):
                event = self._event(data[start + len(self._prefix):end], at)
                if event is not None:
                    events.append(event)
        return events

    def _event(self, payload: bytes, at: float) -> Event | UnknownValue | None:
        fields = {}
        for field in payload.decode(errors="replace").split(":"):
            key, separator, value = field.partition("=")
            if separator:
                fields[key] = value
        value_or_none = fields.get(self.config.key)
        if value_or_none is None:
            return None
        status = self.config.values.get(value_or_none)
        clear = fields.get("state") == "clear" and status == "exited"
        for key, expected in self.config.require.items():
            if fields.get(key) != expected and (not clear or key in fields):
                return None
        if status is None:
            return UnknownValue(value_or_none)
        return Event(status, value_or_none, at)


def match(sequence: Sequence[Status], events: Iterable[Event], since: float) -> bool:
    """Match an ordered subsequence of events after the write; events in one read can share a timestamp."""
    index = 0
    latest = since
    for event in events:
        if index == len(sequence):
            break
        if event.at > since and event.at >= latest and event.status == sequence[index]:
            index += 1
            latest = event.at
    return index == len(sequence)


class Channel(ABC):
    @abstractmethod
    def listen(self, reason: str, hard_deadline: float) -> bool:
        """Open a period until an absolute monotonic deadline."""

    @abstractmethod
    def events(self) -> list[Event]:
        """Drain status events without waiting for input."""

    @abstractmethod
    def stop(self) -> None:
        """End the listening period, preserving events until they are drained."""

    @abstractmethod
    def close(self) -> None:
        """Release resources at launcher exit."""


class OscChannel(Channel):
    def __init__(self, config: StatusConfig, tmux: Tmux, pane: str | None, path: Path) -> None:
        self.config: StatusConfig = config
        self.tmux: Tmux = tmux
        self.pane: str | None = pane
        self.path: Path = path
        self.pipe_busy: bool = False
        self.pipe_error: str | None = None
        self.overflowed: bool = False
        self._deadline: float = 0
        self._drain_until: float | None = None
        self._fd: int | None = None
        self._fifo_identity: tuple[int, int] | None = None
        self._reader: threading.Thread | None = None
        self._queue: deque[Event | UnknownValue] = deque(maxlen=_EVENT_LIMIT)
        self._lock: threading.Lock = threading.Lock()

    def _open_fifo(self) -> int:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            if not stat.S_ISFIFO(self.path.lstat().st_mode):
                self.path.unlink()
                os.mkfifo(self.path, 0o600)
        except FileNotFoundError:
            os.mkfifo(self.path, 0o600)
        fd = os.open(self.path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        try:
            info = os.fstat(fd)
            if not stat.S_ISFIFO(info.st_mode):
                raise OSError(f"{self.path} is not a FIFO")
            os.fchmod(fd, 0o600)
            self._fifo_identity = info.st_dev, info.st_ino
        except BaseException:
            os.close(fd)
            raise
        return fd

    def listen(self, reason: str, hard_deadline: float) -> bool:
        self.stop()
        self.pipe_error = None
        self.overflowed = False
        self.pipe_busy = False
        self._queue.clear()
        pane = self.pane
        if pane is None:
            return False
        fd = None
        try:
            if self.tmux.pane_pipe(pane):
                self.pipe_busy = True
                return False
            fd = self._open_fifo()
            duration = hard_deadline - time.monotonic()
            if duration <= 0:
                return False
            redirect = shlex.quote(f"exec cat > {shlex.quote(str(self.path))}")
            # pipe-pane expands tmux formats before passing the command to the shell.
            command = f"exec timeout -s KILL {max(duration, 0.000001):.6f} sh -c {redirect}".replace("#", "##")
            self.tmux.pipe_open(pane, command)
            if not self.tmux.pane_pipe(pane):
                self.pipe_error = "tmux did not open the status pipe"
                return False
            self._fd = fd
            self._deadline = hard_deadline
            self._drain_until = None
            return True
        except (OSError, KankanError) as err:
            self.pipe_error = str(err)
            return False
        finally:
            if fd is not None and self._fd is None:
                os.close(fd)

    def start_reader(self) -> None:
        """Start after Popen so its preexec_fn never forks while this thread is running."""
        if self._fd is not None and self._reader is None:
            reader = threading.Thread(target=self._read, args=(self._fd,), daemon=True)
            try:
                reader.start()
            except RuntimeError as err:
                self.pipe_error = str(err)
            else:
                self._reader = reader

    def _read(self, fd: int) -> None:
        parser = OscParser(self.config)
        try:
            while True:
                deadline = self._drain_until if self._drain_until is not None else self._deadline
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                readable, _, _ = select.select([fd], [], [], min(_READ_POLL_SECONDS, remaining))
                if not readable:
                    continue
                try:
                    chunk = os.read(fd, _READ_BYTES)
                except BlockingIOError:
                    continue
                if not chunk:
                    break
                events = parser.feed(chunk, time.monotonic())
                if events:
                    with self._lock:
                        self.overflowed |= len(self._queue) + len(events) > _EVENT_LIMIT
                        self._queue.extend(events)
        except (OSError, ValueError) as err:
            self.pipe_error = str(err)
        finally:
            os.close(fd)

    def events(self) -> list[Event]:
        with self._lock:
            events = [entry for entry in self._queue if isinstance(entry, Event)]
            self._queue = deque((entry for entry in self._queue if isinstance(entry, UnknownValue)), maxlen=_EVENT_LIMIT)
        return events

    def unknown_values(self) -> list[str]:
        with self._lock:
            values = [entry.value for entry in self._queue if isinstance(entry, UnknownValue)]
            self._queue = deque((entry for entry in self._queue if isinstance(entry, Event)), maxlen=_EVENT_LIMIT)
        return values

    def stop(self) -> None:
        fd = self._fd
        if fd is None:
            return
        try:
            if self.pane is not None and time.monotonic() < self._deadline:
                self.tmux.pipe_close(self.pane)
                if self.tmux.pane_pipe(self.pane):
                    self.pipe_error = "tmux did not close the status pipe"
        except (OSError, KankanError) as err:
            self.pipe_error = str(err)
        finally:
            self._drain_until = time.monotonic() + _DRAIN_SECONDS
            if self._reader is None:
                self._read(fd)
            else:
                self._reader.join()
                self._reader = None
            self._fd = None

    def close(self) -> None:
        self.stop()
        if self._fifo_identity is not None:
            try:
                info = self.path.lstat()
                if (info.st_dev, info.st_ino) == self._fifo_identity and stat.S_ISFIFO(info.st_mode):
                    self.path.unlink()
            except FileNotFoundError:
                pass
            except OSError as err:
                self.pipe_error = str(err)
            self._fifo_identity = None
