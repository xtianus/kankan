"""The dispatcher's state ``<gcd>/kankan/dispatcher.state.json`` (agents technical §6.1, workflow technical §3.1).

Fields: ``cycle`` (the completed cycles, which ``kankan up`` waits on), ``cycle_at`` (when the last one ended, for
``kankan status``'s cycle age, operations T§9.1), ``reasons`` (card ID -> the waiting reason of the last cycle),
``started`` (the instances started in the last cycle), ``label_causes`` (the `Answer needed`/`Error` the dispatcher
set, workflow T§4.2), ``ilabel_reported`` (card ID -> the label version reported, workflow T§15.3),
``branch_reported`` (card ID -> the card-branch condition reported, workflow T§5.4 rule 8),
``overlap_reported`` (waiting card ID -> reported blocker's short link, overlap-wait T§2),
``dependency_details`` (card ID -> ``{"phase", "dependencies"}`` of the last cycle's dependency wait, dependency-waits
T§4), ``agents_reported`` (card ID -> ``{"key", "episode", "posted"}`` of the report of a card no configured agent
may take, unavailable-agents T§3) and ``dependency_waits`` (card ID -> the comment journal of its current wait, dependency-waits T§3),
``reserve_reported`` (card ID -> ``{"phase", "op", "named", "posted"}`` of the comment on its wait for a usage reserve,
usage-reserve T§9),
``stop_requested`` (written by ``kankan stop --graceful`` and cleared by ``up``) and ``convergence_failures``.

Every change is a read-modify-write under ``dispatcher.state.lock`` (an inner lock, like an instance's state lock:
never taken before the project lock), so ``stop`` and ``up`` writing ``stop_requested`` meanwhile are never lost.
``Store`` is the dispatcher's ``cards.ActorState``: each cause or failure it records is written at once."""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, TypeVar

from kankan.config import Paths, atomic_write_json, file_lock, read_json
from kankan import labels

T = TypeVar("T")
FILE = "dispatcher.state.json"


@dataclass
class DispatcherState:
    cycle: int = 0
    cycle_at: Optional[str] = None
    reasons: dict[str, str] = field(default_factory=dict)
    started: list[str] = field(default_factory=list)
    label_causes: dict[str, Any] = field(default_factory=dict)
    ilabel_reported: dict[str, str] = field(default_factory=dict)
    branch_reported: dict[str, str] = field(default_factory=dict)  # card ID -> "<cause>-<sha8>" (T§5.4 rule 8)
    overlap_reported: dict[str, str] = field(default_factory=dict)
    dependency_details: dict[str, Any] = field(default_factory=dict)
    # card ID -> {"id": wait ID, "seq": publications begun, "signature": last published blockers or None,
    #             "pending": {"op", "signature", "parts", "posted"} or None} (dependency-waits T§3)
    dependency_waits: dict[str, Any] = field(default_factory=dict)
    stop_requested: bool = False
    convergence_failures: dict[str, int] = field(default_factory=dict)
    agents_reported: dict[str, Any] = field(default_factory=dict)
    reserve_reported: dict[str, Any] = field(default_factory=dict)
    gc_at: Optional[float] = None  # the last `Resume` collection (every 10 minutes, workflow T§4.2)

    @classmethod
    def from_dict(cls, data: Any) -> "DispatcherState":
        if not isinstance(data, dict):
            return cls()
        known = {item.name: item for item in dataclasses.fields(cls)}
        values = {key: value for key, value in data.items() if key in known}
        try:
            return cls(**values)
        except TypeError:
            return cls()


def path(paths: Paths) -> Path:
    return paths.kankan_dir / FILE


def load(paths: Paths) -> DispatcherState:
    """The state; a missing or malformed file is the empty state (``doctor`` reports a malformed one)."""
    try:
        return DispatcherState.from_dict(read_json(path(paths), {}))
    except ValueError:
        return DispatcherState()


def update(paths: Paths, fn: Callable[[DispatcherState], T]) -> T:
    """Change the state under its lock: a fresh read, ``fn``, an atomic save."""
    with file_lock(paths.kankan_dir / "dispatcher.state.lock", timeout=30, what="dispatcher state lock"):
        state = load(paths)
        result = fn(state)
        atomic_write_json(path(paths), dataclasses.asdict(state))
        return result


class Store:
    """The dispatcher's ``cards.ActorState`` (label causes and convergence failures), written through."""

    def __init__(self, paths: Paths) -> None:
        self.paths = paths

    def record_cause(self, card_id: str, label_id: str, cause: str,
                     details: Mapping[str, str] | None = None) -> None:
        update(self.paths, lambda state: labels.note_cause(state.label_causes, card_id, label_id, cause, details))

    def cause(self, card_id: str, label_id: str) -> str | None:
        return labels.cause_in(load(self.paths).label_causes, card_id, label_id)

    def forget_cause(self, card_id: str, label_id: str) -> None:
        update(self.paths, lambda state: labels.drop_cause(state.label_causes, card_id, label_id))

    def count_failure(self, card_id: str) -> int:
        def count(state: DispatcherState) -> int:
            state.convergence_failures[card_id] = state.convergence_failures.get(card_id, 0) + 1
            return state.convergence_failures[card_id]
        return update(self.paths, count)

    def reset_failures(self, card_id: str) -> None:
        if card_id in load(self.paths).convergence_failures:
            update(self.paths, lambda state: state.convergence_failures.pop(card_id, None))
