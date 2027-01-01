"""The Inspector journal (inspector technical §1–§3): ``<gcd>/kankan/inspector/journal.json`` and its private files.

One record per error occurrence, keyed by a random occurrence ID; ``active`` maps a source card ID to its open
occurrence. A record outlives the end of its occurrence while a fix card's publication is unfinished and keeps the
identity of the fix card (``fix_cards``) so that its errors never start an inspection.

Every change is a read-modify-write under ``inspector/journal.lock``, an inner lock: it may be taken while the project
lock is held, never the other way round, and it is never held across Git, Trello or agent calls. A malformed journal
fails closed (``KankanError(INTERNAL_ERROR)``): Inspector writes stop, the existing error handling goes on, and
``kankan doctor`` and ``kankan reconcile`` report the file.

Occurrence states:

- ``queued``: waiting for an Inspector (``wait`` says why when it cannot start);
- ``running``: an attempt was reserved or runs (``attempt``);
- ``ready``: a validated actionable result waits for publication (``wait`` says why);
- ``publishing``: the fix card's creation was prepared or sent, or the card exists and its publication goes on;
- ``published``: the fix card is complete and the source link is settled (terminal);
- ``inconclusive``, ``failed``, ``unattributed``: a terminal outcome whose comment is or will be posted once;
- ``closed``: the occurrence ended before a fix card existed; any result was discarded (terminal).

A terminal record is dropped once nothing about it remains to be done, except its fix card's identity in
``fix_cards``."""

from __future__ import annotations

import dataclasses
import math
import secrets
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional, TypeVar

from kankan.config import Paths, atomic_write_json, file_lock, read_json
from kankan.errors import KankanError, Status

T = TypeVar("T")
DIR = "inspector"
FILE = "journal.json"
VERSION = 1

QUEUED = "queued"
RUNNING = "running"
READY = "ready"
PUBLISHING = "publishing"
PUBLISHED = "published"
INCONCLUSIVE = "inconclusive"
FAILED = "failed"
UNATTRIBUTED = "unattributed"
CLOSED = "closed"
STATES = (QUEUED, RUNNING, READY, PUBLISHING, PUBLISHED, INCONCLUSIVE, FAILED, UNATTRIBUTED, CLOSED)
TERMINAL = frozenset({PUBLISHED, INCONCLUSIVE, FAILED, UNATTRIBUTED, CLOSED})

# the causes of ``Occurrence.blocks``, as ``Attempt.blocked`` names them
BLOCK_LOGOUT = "logout"
BLOCK_LIMIT = "usage_limit"

# ``agent_type`` of an occurrence: None when no agent attempt failed, this value when one failed but its type is unknown
UNKNOWN_AGENT = "unknown"

# Publication ``create`` states (inspector T§3)
CREATE_NONE = "none"
CREATE_PREPARED = "prepared"  # the intent is persisted; no request was sent: safe to resume
CREATE_SENDING = "sending"  # persisted right before the single-attempt create: a crash leaves it ambiguous
CREATE_UNCERTAIN = "uncertain"  # the create's outcome is unknown: reconciliation by marker, never a second POST
CREATE_CREATED = "created"  # ``card_id`` is known


@dataclass
class Attempt:
    """One Inspector run (inspector T§2): reserved before the worker starts, then registered by it."""
    id: str
    agent_type: str
    harness: str
    model: str
    effort: str
    settings_key: str  # the setting card whose model and effort the candidate uses
    deadline: float  # wall-clock time after which the run is stopped
    reserved_at: str
    pid: Optional[int] = None  # the worker's process, registered by the worker itself
    boot_id: Optional[str] = None
    start_ticks: Optional[int] = None  # the process start time, against PID reuse
    status: str = "reserved"  # reserved, running, done, exited, timeout, unusable, blocked (logout or usage limit)
    exit_code: Optional[int] = None
    blocked: Optional[str] = None  # "logout" or "usage_limit" for a recognized temporary block
    suspended: bool = False  # `kankan stop` ended the worker: the next dispatcher launches it again (inspector T§2)


@dataclass
class Publication:
    """The fix card of an occurrence (inspector T§3)."""
    marker: str  # the machine-readable marker in the card's initial description
    list_id: str  # the exact starting list, kept when normalization settings change
    list_key: str  # "normalization" or "analysis"
    create: str = CREATE_NONE
    sending_at: Optional[str] = None  # the local time just before the create was sent (reconciliation bound)
    card_id: Optional[str] = None
    attachment_id: Optional[str] = None
    attachment_started: Optional[str] = None  # the upload's start, for attachment reconciliation
    attachment_refused: Optional[str] = None  # a definite rejection, reported once
    checklist_ok: bool = False  # the required Workflow items are confirmed (always True for Normalization)
    released: bool = False  # the readiness gate is open
    link_posted: bool = False
    link_failed: Optional[str] = None  # why the source link could not be posted (source card deleted)


@dataclass
class Occurrence:
    id: str
    card_id: str
    cause: str
    at: str  # the reporting time (ISO)
    seq: int  # the journal's order of recording, the tie-break after ``at``
    phase: Optional[str] = None
    task_id: Optional[str] = None
    agent_type: Optional[str] = None  # None: no agent attempt; UNKNOWN_AGENT: an attempt of unknown type
    harness: Optional[str] = None
    instance: Optional[str] = None
    revision: Optional[str] = None  # the pinned commit of the source checkout or integration branch
    revision_source: Optional[str] = None  # "checkout", "integration" or None (board evidence alone)
    pinned_ref: Optional[str] = None
    detail: str = ""  # the reported failure, redacted
    screen_file: Optional[str] = None  # relative to the occurrence's directory
    screen_source: Optional[str] = None  # "launcher", "pane" or None
    screen_at: Optional[str] = None
    screen_missing: Optional[str] = None  # why the failed agent's screen is absent
    state: str = QUEUED
    wait: Optional[str] = None  # why it does not progress (status)
    ended: Optional[str] = None  # why the occurrence ended (label gone, cause ended, card left the lists)
    retried: bool = False  # the one retry after an unexpected exit was spent
    # inspector-selection T§1: after a run met a logout or a usage limit, per reporting harness and per cause
    # (``BLOCK_LOGOUT``, which holds back its whole program, or ``BLOCK_LIMIT``) the wall time until which it does
    blocks: dict[str, dict[str, float]] = field(default_factory=dict)
    attempt: Optional[Attempt] = None
    result_file: Optional[str] = None  # the validated result, relative to the occurrence's directory
    publication: Optional[Publication] = None
    outcome_reason: Optional[str] = None  # the reason of a terminal inconclusive, failed or unattributed outcome
    outcome_posted: bool = False
    cleaned: bool = False  # the transient files and the pinned ref of a settled record are gone (inspector T§2)

    def terminal(self) -> bool:
        return self.state in TERMINAL

    def active_blocks(self, now: float) -> dict[str, dict[str, float]]:
        """``blocks`` without the expired deadlines."""
        active = {harness: {cause: until for cause, until in causes.items() if until > now}
                  for harness, causes in self.blocks.items()}
        return {harness: causes for harness, causes in active.items() if causes}

    @classmethod
    def from_dict(cls, data: Any) -> "Occurrence":
        if not isinstance(data, dict):
            raise ValueError("an occurrence is not an object")
        known = {item.name for item in dataclasses.fields(cls)}
        values = {key: value for key, value in data.items() if key in known}
        if isinstance(values.get("attempt"), dict):
            values["attempt"] = _build(Attempt, values["attempt"])
        if isinstance(values.get("publication"), dict):
            values["publication"] = _build(Publication, values["publication"])
        if "blocks" not in data:
            values["blocks"] = _legacy_blocks(data)
        blocks = values["blocks"]
        if not isinstance(blocks, dict) or not all(
                isinstance(harness, str) and harness and isinstance(causes, dict)
                and all(cause in (BLOCK_LOGOUT, BLOCK_LIMIT) and type(until) in (int, float)
                        and math.isfinite(until) for cause, until in causes.items())
                for harness, causes in blocks.items()):
            raise ValueError("malformed Inspector blocks")
        occurrence = cls(**values)
        if occurrence.state not in STATES or not isinstance(occurrence.id, str) or not isinstance(occurrence.card_id, str):
            raise ValueError(f"occurrence {occurrence.id!r} is malformed")
        return occurrence


def _legacy_blocks(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The one block of a record written before ``blocks`` (``not_before``, ``blocked_harness``, ``blocked_login``):
    a logout when ``blocked_login`` is true or its wait says so, else a usage limit."""
    until, harness = data.get("not_before"), data.get("blocked_harness")
    if until is None or not harness:
        return {}
    if not isinstance(harness, str):
        raise ValueError("malformed Inspector block harness")
    logout = data.get("blocked_login") is True or data.get("wait") == f"{harness} logout"
    return {harness: {BLOCK_LOGOUT if logout else BLOCK_LIMIT: until}}


def _build(kind: Any, data: dict[str, Any]) -> Any:
    known = {item.name for item in dataclasses.fields(kind)}
    return kind(**{key: value for key, value in data.items() if key in known})


@dataclass
class Journal:
    version: int = VERSION
    seq: int = 0
    active: dict[str, str] = field(default_factory=dict)  # source card ID -> open occurrence ID
    occurrences: dict[str, Occurrence] = field(default_factory=dict)
    fix_cards: dict[str, str] = field(default_factory=dict)  # fix card ID -> occurrence ID (kept after the record)

    def open_of(self, card_id: str) -> Optional[Occurrence]:
        occ_id = self.active.get(card_id)
        return self.occurrences.get(occ_id) if occ_id else None

    def new_occurrence(self, card_id: str, cause: str, at: str, **fields: Any) -> Occurrence:
        self.seq += 1
        occurrence = Occurrence(id=new_id(), card_id=card_id, cause=cause, at=at, seq=self.seq, **fields)
        self.occurrences[occurrence.id] = occurrence
        self.active[card_id] = occurrence.id
        return occurrence

    def end(self, occurrence: Occurrence, why: str) -> None:
        """End an occurrence: it is no longer active for its card; without a fix card it closes (its result goes). A
        running occurrence stays ``running`` with ``ended`` set until the dispatcher has stopped its worker and closes
        it: the worker may be alive, and its files must not go before it (inspector T§2)."""
        if self.active.get(occurrence.card_id) == occurrence.id:
            del self.active[occurrence.card_id]
        if occurrence.ended is None:
            occurrence.ended = why
        has_card = occurrence.publication is not None and occurrence.publication.create in (CREATE_CREATED,
                                                                                            CREATE_SENDING,
                                                                                            CREATE_UNCERTAIN)
        if not occurrence.terminal() and not has_card and occurrence.state != RUNNING:
            occurrence.state = CLOSED
            occurrence.wait = None

    def ordered(self) -> list[Occurrence]:
        """The occurrences oldest first: by reporting time, then by recording order."""
        return sorted(self.occurrences.values(), key=lambda o: (o.at, o.seq, o.id))

    def markers(self) -> dict[str, str]:
        """marker -> occurrence ID of every in-flight publication without a known card ID."""
        return {o.publication.marker: o.id for o in self.occurrences.values()
                if o.publication is not None and o.publication.card_id is None}

    def is_fix_card(self, card_id: str) -> bool:
        return card_id in self.fix_cards

    def to_dict(self) -> dict[str, Any]:
        return {"version": self.version, "seq": self.seq, "active": dict(self.active),
                "occurrences": {key: dataclasses.asdict(value) for key, value in self.occurrences.items()},
                "fix_cards": dict(self.fix_cards)}

    @classmethod
    def from_dict(cls, data: Any) -> "Journal":
        if not isinstance(data, dict) or data.get("version") != VERSION:
            raise ValueError("unknown journal version")
        occurrences = data.get("occurrences", {})
        active = data.get("active", {})
        fix_cards = data.get("fix_cards", {})
        if not isinstance(occurrences, dict) or not isinstance(active, dict) or not isinstance(fix_cards, dict):
            raise ValueError("a malformed journal")
        seq = data.get("seq", 0)
        if not isinstance(seq, int):
            raise ValueError("a malformed journal sequence")
        return cls(version=VERSION, seq=seq, active={str(k): str(v) for k, v in active.items()},
                   occurrences={str(k): Occurrence.from_dict(v) for k, v in occurrences.items()},
                   fix_cards={str(k): str(v) for k, v in fix_cards.items()})


def new_id() -> str:
    return secrets.token_hex(8)


def root(paths: Paths) -> Path:
    return paths.kankan_dir / DIR


def path(paths: Paths) -> Path:
    return root(paths) / FILE


def occurrence_dir(paths: Paths, occ_id: str) -> Path:
    """The private, size-bounded files of one occurrence: screen capture, brief, attempts and result."""
    return root(paths) / occ_id


def pinned_ref(occ_id: str) -> str:
    """The clone-local ref pinning an occurrence's source revision until its snapshot is made or it ends."""
    return f"refs/kankan-inspector/{occ_id}"


def exists(paths: Paths) -> bool:
    return path(paths).exists()


def load(paths: Paths) -> Journal:
    """The journal; a missing file is the empty journal, a malformed one ``internal_error`` (fail closed)."""
    file = path(paths)
    if not file.exists():
        return Journal()
    try:
        return Journal.from_dict(read_json(file, None))
    except (ValueError, TypeError) as err:
        raise KankanError(Status.INTERNAL_ERROR, f"the Inspector journal {file} is malformed: {err}") from err


def update(paths: Paths, fn: Callable[[Journal], T]) -> T:
    """Change the journal under its lock: a fresh read, ``fn``, an atomic save (private permissions)."""
    folder = root(paths)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with file_lock(folder / "journal.lock", timeout=30, what="Inspector journal lock"):
        journal = load(paths)
        result = fn(journal)
        atomic_write_json(path(paths), journal.to_dict())
        return result
