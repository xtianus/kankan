"""Per-seat state ``<gcd>/kankan/seats/<seat>.state.json``.

The only writer is ``update_state``: it holds ``<seat>.state.lock`` around a fresh
read, the caller's change and an atomic save.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Optional, TypedDict, TypeVar

from kankan.config import Paths, atomic_write_json, file_lock, read_json

T = TypeVar("T")


class StatusPeriod(TypedDict):
    pid: int
    started: float
    hard_deadline: float


class StatusLast(TypedDict):
    status: str
    value: str
    at: float


class _DeliveryAttempt(TypedDict, total=False):
    text: str
    sent_at: float


class DeliveryState(_DeliveryAttempt):
    kind: str
    attempt: int
    n: int
    failed: bool
    label_set: bool


class TaskActivity(TypedDict):
    task_id: str
    turn: str | None
    at: float


@dataclass
class SeatState:
    task: dict[str, Any] | None = None
    running_selection: dict[str, Any] | None = None
    planned_restart: dict[str, Any] | None = None
    launcher_state: str = "stopped"
    convergence_failures: Dict[str, int] = field(default_factory=dict)
    pending_forward: dict[str, Any] | None = None
    block_journal: dict[str, Any] | None = None
    signal: dict[str, Any] | None = None
    label_causes: dict[str, dict[str, dict[str, str]]] = field(default_factory=dict)
    comment_cursor: Dict[str, str] = field(default_factory=dict)
    verifications: dict[str, dict[str, Any]] = field(default_factory=dict)
    stop_requested: bool = False
    main_moved_count: int = 0
    suspend_requested: dict[str, Any] | None = None
    notes: Dict[str, str] = field(default_factory=dict)
    turn_ended_at: Optional[float] = None  # Q&A pool: wall time of the agent's last turn end (qapool T§29.3)
    qa_offer: dict[str, Any] | None = None  # Q&A pool: the card the router offers this seat (qapool T§29.4)
    login_frozen: list[list[Any]] | None = None  # agentlogin T§13: [pid, start] of the agent tree stopped by the pause
    status_period: StatusPeriod | None = None
    status_last: StatusLast | None = None
    status_silent: bool = False
    delivery: DeliveryState | None = None
    task_activity: TaskActivity | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "SeatState":
        known = {f.name for f in dataclasses.fields(cls)}
        return cls(**{k: v for k, v in (data or {}).items() if k in known})


def _path(paths: Paths, seat: str) -> Path:
    return paths.seats_dir / f"{seat}.state.json"


def load_state(paths: Paths, seat: str) -> SeatState:
    return SeatState.from_dict(read_json(_path(paths, seat), {}))


def update_state(paths: Paths, seat: str, fn: Callable[[SeatState], T]) -> T:
    with file_lock(paths.seats_dir / f"{seat}.state.lock", timeout=30, what="seat state lock"):
        state = load_state(paths, seat)
        result = fn(state)
        atomic_write_json(_path(paths, seat), dataclasses.asdict(state))
        return result
