"""Per-instance state ``<gcd>/kankan/instances/<instance>.state.json`` (agents technical §4.6).

The only writer is ``update_state``: it holds ``<instance>.state.lock`` around a fresh read, the caller's change and an
atomic save. The state lock is inner to the project lock (workflow T§3.4): ``fn`` must not take the project lock or
make a Trello call; a caller that has to (convergence) loads the state, does its work, then saves with ``update_state``.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, ContextManager, Dict, Mapping, Optional, TypedDict, TypeVar

from kankan.config import Paths, atomic_write_json, file_lock, read_json
from kankan.refstore import validate_instance
from kankan import labels

T = TypeVar("T")

INSTANCES_DIR = "instances"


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
    devin: bool
    board_keys: bool
    task_id: str
    pane: str
    pid: int
    process_start: int | None
    transcript: str
    signal: dict[str, Any] | None
    task_activity: TaskActivity | None
    initial: bool
    retired: bool
    retry_sent: bool
    suspension_withheld: bool
    error_text: str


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


class LimitRecovery(TypedDict):
    """The stall of an agent kankan resumes after a usage limit (agy-quota-resume T§2, auto-resume T§2); times are ISO
    texts with their zone."""
    card: str
    assignment: str
    pid: int  # the agent process that reported the limit
    start: int | None
    token: str | None  # the reset as the report states it
    missing: bool  # the newest report states no reset
    observed_at: str
    reset_at: str | None
    attempted: str | None  # the reset of the newest `resume`
    not_before: str | None
    previous: str  # the launcher state before the stall
    declined: bool  # the user deleted the reassignment offer
    released: bool  # a restarted agent got its prompt back after the reset
    reason: str | None  # why recovery waits, a key of ``messages.QUOTA_RECOVERY_REASONS``


class OverloadRecovery(TypedDict):
    """The temporary error of its model service that stopped the agent (auto-resume T§7), for `kankan status`."""
    card: str
    assignment: str
    error: str
    next_at: str | None  # the next `resume`, None after the last attempt
    attempts: int
    gave_up: str | None
    reason: str | None  # why the next `resume` waits, a key of ``messages.QUOTA_RECOVERY_REASONS``


@dataclass
class InstanceState:
    """The fields of agents technical §4.6, plus ``convergence_failures``: convergence counts the failed moves of a
    card in the state of the process acting (workflow T§19.2), so the state is a ``cards.ActorState``."""
    task: dict[str, Any] | None = None  # id, card, phase, kind, assignment, prompted_at, integration_branch, ...
    assignment_hint: dict[str, Any] | None = None  # the dispatcher's assignment for an idle instance
    # starting, idle, working, waiting_human, waiting_tests, limited, suspending, closing, stopping, logged_out; None while no
    # launcher has written the state (the instance has not started)
    launcher_state: Optional[str] = None
    state: Optional[str] = None  # shown to the user: working, waitinguser, waitingtests, idle, stalled (derived, agents T§5.3)
    signal: dict[str, Any] | None = None  # {task_id, kind, payload}
    label_causes: dict[str, dict[str, dict[str, str]]] = field(default_factory=dict)
    comment_cursor: Dict[str, str] = field(default_factory=dict)
    attachment_cursor: Dict[str, str] = field(default_factory=dict)  # newest forwarded attachment date (T§20.3)
    verifications: dict[str, dict[str, Any]] = field(default_factory=dict)
    main_moved_count: int = 0
    block_journal: dict[str, Any] | None = None
    policy_seen: Optional[str] = None  # the verification policy the task last returned (workflow T§10.2)
    verify_seen: Optional[bool] = None  # whether the task last required kankan verification (test-runs T§2)
    synced_with: Optional[str] = None  # the integration branch tip `kankan sync` merged (workflow T§10.1)
    stop_requested: bool = False
    suspend_requested: dict[str, Any] | None = None
    suspension_logged: dict[str, Any] | None = None  # {assignment, reason}
    stop_observation: dict[str, Any] | None = None  # {reason, at}
    stop_comment: dict[str, Any] | None = None  # {assignment, card, text, op}
    delivery: DeliveryState | None = None
    # {card, assignment} for a confirmed Devin delivery whose delivery error still needs removal (devin-delivery T§2)
    delivery_cleanup: dict[str, Any] | None = None
    task_activity: TaskActivity | None = None
    turn_ended_at: Optional[float] = None  # wall time of the agent's last turn end (agents T§5.7)
    # strong-weak T§7: wall time the last `kankan partner` command of the instance returned, which a request of the
    # lead's harness follows; it advances the estimated cache expiry during a long turn
    partner_command_at: Optional[float] = None
    status_last: StatusLast | None = None
    status_silent: bool = False
    status_period: StatusPeriod | None = None
    screen_blocked: dict[str, Any] | None = None  # {since, fingerprint, reported, comment_id, error_set} (§5.9)
    worktree_blocked: dict[str, Any] | None = None  # {since, files}: a dirty worktree without a card (§5.9)
    question_checkout: bool = False  # the worktree holds a question card's checkout (workflow T§11.2)
    prompt_cache: dict[str, Any] | None = None
    prefix_written: Dict[str, str] = field(default_factory=dict)  # card ID -> the last title prefix written for it
    harness_prompt: dict[str, Any] | None = None  # {seen_at, operation, choices} (§9)
    notes: Dict[str, str] = field(default_factory=dict)
    convergence_failures: Dict[str, int] = field(default_factory=dict)
    # comments read for a `waitinguser` holder and not yet pasted: {card, task_id, text, status, cursor, newest}
    # (workflow T§20.3); ``status`` ``sending`` while the paste may have reached the agent, never sent twice
    pending_forward: dict[str, Any] | None = None
    # the agent's failed starts in a row (assignment fallback T§2): {count, since (ISO, first failure of the streak),
    # reason (the last one), reported (the ``since`` alert A9 was posted for, or None), kept (card IDs whose kept
    # record was logged)}; cleared by a start, `up`, `start` and `instance recover`
    start_failures: dict[str, Any] | None = None
    # agent-stops T§3.1: {"since": ISO UTC, "reminded_at": ISO UTC or None} while the agent has been stopped without a
    # signal for at least a minute (`kankan status` shows it), None otherwise
    stopped: dict[str, Any] | None = None
    # limit-reassign T§1, T§4: the usage-limit episode of the harness process (id, pid, start, card, assignment,
    # after_resume) and, after a reassignment, the retirement of the old conversation and worktree (``retire``)
    limit_episode: dict[str, Any] | None = None
    limit_recovery: LimitRecovery | None = None  # auto-resume T§2
    overload: OverloadRecovery | None = None  # auto-resume T§7: only while the error is the last thing the agent shows

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "InstanceState":
        """The state of ``data``; keys this version does not know are dropped."""
        known = {item.name for item in dataclasses.fields(cls)}
        data = dict(data or {})
        if "agy_recovery" in data:  # the name before kankan resumed other harnesses than Antigravity
            data.setdefault("limit_recovery", data["agy_recovery"])
        return cls(**{key: value for key, value in data.items() if key in known})

    # ``cards.ActorState`` (which includes ``labels.CauseStore``): label causes and convergence failure counts

    def record_cause(self, card_id: str, label_id: str, cause: str,
                     details: Mapping[str, str] | None = None) -> None:
        labels.note_cause(self.label_causes, card_id, label_id, cause, details)

    def cause(self, card_id: str, label_id: str) -> str | None:
        return labels.cause_in(self.label_causes, card_id, label_id)

    def forget_cause(self, card_id: str, label_id: str) -> None:
        labels.drop_cause(self.label_causes, card_id, label_id)

    def count_failure(self, card_id: str) -> int:
        self.convergence_failures[card_id] = self.convergence_failures.get(card_id, 0) + 1
        return self.convergence_failures[card_id]

    def reset_failures(self, card_id: str) -> None:
        self.convergence_failures.pop(card_id, None)


SIGNALS = ("done", "released", "waiting", "continue", "waitingtests")  # agents technical §5.3, suite warden T§7


class Store:
    """An instance's ``cards.ActorState`` written through to its state file: each label cause or convergence failure
    it records is saved at once (under the state lock), like ``dispatcherstate.Store``."""

    def __init__(self, paths: Paths, instance: str) -> None:
        self.paths = paths
        self.instance = instance

    def record_cause(self, card_id: str, label_id: str, cause: str,
                     details: Mapping[str, str] | None = None) -> None:
        update_state(self.paths, self.instance, lambda state: state.record_cause(card_id, label_id, cause, details))

    def cause(self, card_id: str, label_id: str) -> str | None:
        return load_state(self.paths, self.instance).cause(card_id, label_id)

    def forget_cause(self, card_id: str, label_id: str) -> None:
        update_state(self.paths, self.instance, lambda state: state.forget_cause(card_id, label_id))

    def count_failure(self, card_id: str) -> int:
        return update_state(self.paths, self.instance, lambda state: state.count_failure(card_id))

    def reset_failures(self, card_id: str) -> None:
        if card_id in load_state(self.paths, self.instance).convergence_failures:
            update_state(self.paths, self.instance, lambda state: state.reset_failures(card_id))


def write_signal(paths: Paths, instance: str, task_id: str, kind: str,
                 payload: Optional[dict[str, Any]] = None) -> None:
    """An agent command's outcome for the launcher (agents technical §5.3): ``kind`` is one of ``SIGNALS``; the
    launcher takes it only while ``task_id`` is its current task's."""
    if kind not in SIGNALS:
        raise ValueError(f"unknown signal {kind!r}")
    update_state(paths, instance, lambda state: setattr(state, "signal",
                                                        {"task_id": task_id, "kind": kind, "payload": payload or {}}))


def instances_dir(paths: Paths) -> Path:
    """``<gcd>/kankan/instances``: the state, lock and process files of every instance (workflow T§3.1)."""
    return paths.kankan_dir / INSTANCES_DIR


def _path(paths: Paths, instance: str) -> Path:
    return instances_dir(paths) / f"{validate_instance(instance)}.state.json"


def load_state(paths: Paths, instance: str) -> InstanceState:
    """The state of ``instance``: empty when it has no file; ``ValueError`` when the file is not a JSON object (a
    malformed state is reported by ``doctor``, never silently replaced)."""
    data = read_json(_path(paths, instance), {})
    if not isinstance(data, dict):
        raise ValueError(f"{_path(paths, instance)} is not a JSON object")
    return InstanceState.from_dict(data)


def state_lock(paths: Paths, instance: str) -> ContextManager[None]:
    return file_lock(instances_dir(paths) / f"{validate_instance(instance)}.state.lock", timeout=30,
                     what="instance state lock")


def update_state(paths: Paths, instance: str, fn: Callable[[InstanceState], T]) -> T:
    with state_lock(paths, instance):
        state = load_state(paths, instance)
        result = fn(state)
        atomic_write_json(_path(paths, instance), dataclasses.asdict(state))
        return result


def count_start_failure(state: InstanceState, reason: str, now: str) -> int:
    """One more failed start in ``state`` (assignment fallback T§2): ``since`` and ``reported`` kept within the streak,
    so that a failed start between two dispatcher cycles does not begin a new episode. Returns the count."""
    current = state.start_failures or {}
    count = int(current.get("count") or 0) + 1
    state.start_failures = {**current, "count": count, "since": current.get("since") or now, "reason": reason,
                            "reported": current.get("reported")}
    return count


def clear_start_failures(paths: Paths, instance: str) -> None:
    """End the instance's streak of failed starts (`up`, `start`, `instance recover`); a state without one is left
    unwritten."""
    with state_lock(paths, instance):
        state = load_state(paths, instance)
        if state.start_failures is not None:
            state.start_failures = None
            atomic_write_json(_path(paths, instance), dataclasses.asdict(state))


def reset_state(paths: Paths, instance: str) -> None:
    """Start the state of a new instance empty: a state file left by an earlier instance of the same name (a
    ``stop_requested``, a task) never applies to it."""
    with file_lock(instances_dir(paths) / f"{validate_instance(instance)}.state.lock", timeout=30,
                   what="instance state lock"):
        atomic_write_json(_path(paths, instance), dataclasses.asdict(InstanceState()))
