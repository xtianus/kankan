"""Card records of the phase workflow (workflow technical §3.2, §3.3, §5.1, §19): the schema-2 ``Record`` that the ref
``refs/agent-cards/<cardId>`` points to, the transition id and the comparison that recognizes one's own earlier change,
the transitions that change a record and move its card, and convergence, which completes what a transition left
pending and makes records follow the lists the user moves cards to.

Who acts is an ``Actor``: its lease is verified by every record transaction it makes. What other modules own is
passed in: the liveness of instances (``Liveness``) and the actor's state (``ActorState``: label causes and convergence
failure counts). Convergence does not suspend a live holder: it returns a ``suspend`` event for the holder's launcher."""
from __future__ import annotations

import re
import secrets
from copy import deepcopy
from dataclasses import asdict, dataclass, field, fields, replace
from typing import TYPE_CHECKING, Any, Callable, Literal, Mapping, NoReturn, Optional, Protocol, Sequence, Union

from kankan import clock, faults, gitutil
from kankan import turbo
from kankan.boardreader import LIVE, max_age
from kankan.config import project_lock
from kankan.errors import KankanError, Status
from kankan.refstore import (CARD_PREFIX, Create, Delete, Integration, Op, RefValue, Update, Verify, card_ref,
                             dispatcher_ref, instance_ref)
from kankan.trello import Card, Label, Snapshot
from kankan import attachments, checklists, inspector, labels, messages, worktrees
from kankan.analysis import reset_for_rework

if TYPE_CHECKING:
    from kankan.config import Paths
    from kankan.config import Config
    from kankan.project import Project

SCHEMA = 2


def _now() -> str:
    return clock.iso(clock.now())


@dataclass
class Record:
    """The fields of workflow T§3.2, in its order. A field that is ``None`` is left out of the blob, so ``None`` and a
    missing key mean the same, except where an empty value is itself a value: ``label_snapshot`` is ``None`` while the
    card has no card branch and ``[]`` when the branch was created for a card without an ``integration:`` label."""
    card: str
    short: str
    stage: str  # analysis, impl, review, integration, normalization, blocked, done
    kind: str = "task"  # task, question, merge_request
    holder: str | None = None
    assignment: str | None = None
    held: str | None = None  # assigned, active
    session: str | None = None
    holder_type: str | None = None
    branch: str | None = None
    integration_branch: str | None = None
    label_snapshot: list[str] | None = None
    implementer_type: str | None = None
    claim_order: int | None = None
    # workflow T§12.1: the assignment that gave ``claim_order``; ``release_unsent`` clears the order only while this
    # assignment is the record's own, unactivated (agents T§6.4)
    claim_assignment: str | None = None
    review_cycle: int = 0
    review_seq: int = 0
    test_failures: int = 0
    test_failure_seq: int = 0  # teamreview-loop T§3: raised with ``test_failures`` and never reset, like ``review_seq``
    analysis: dict[str, Any] | None = None
    plan: dict[str, Any] | None = None
    conversation: str | None = None
    handoff: dict[str, Any] | None = None
    merge_request: dict[str, Any] | None = None
    target_list: str | None = None
    from_list: str | None = None
    pending_comment: dict[str, str] | None = None  # {"op_id": "<kind>-<transition id>", "text": ...}
    merge: str | None = None
    tested: str | None = None
    cause: str | None = None
    block: dict[str, Any] | None = None
    pos: float | None = None
    # limit-reassign T§1: the reassignment offer of a holder stalled by a usage limit, and its handover journal
    limit_reassign: dict[str, Any] | None = None
    # limit-reassign T§5: a question reassigned with every input answered waits for a member input newer than ``at``
    qa_reassigned: dict[str, Any] | None = None
    created: str = field(default_factory=_now)
    updated: str = field(default_factory=_now)
    schema: int = SCHEMA
    nonce: str | None = None  # set by ``RefStore.write_blob``

    def to_dict(self) -> dict[str, Any]:
        return {key: value for key, value in asdict(self).items() if value is not None}

    @classmethod
    def from_blob(cls, data: dict[str, Any]) -> "Record":
        """The record of a blob read from a card ref; a record of another schema, or one without its card, is
        ``needs_reconciliation``. Keys this version does not know are ignored."""
        if not isinstance(data, dict) or data.get("schema") != SCHEMA:
            raise KankanError(Status.NEEDS_RECONCILIATION, "a card record of another schema",
                              {"schema": data.get("schema") if isinstance(data, dict) else None})
        known = {item.name for item in fields(cls)}
        try:
            return cls(**{key: value for key, value in data.items() if key in known})
        except TypeError as err:
            raise KankanError(Status.NEEDS_RECONCILIATION, f"a malformed card record: {err}") from err

    def evolve(self, **changes: Any) -> "Record":
        """A copy with ``changes`` applied (a name that is not a field is a ``TypeError``), no ``nonce`` (the new blob
        gets its own) and ``updated`` now."""
        return replace(deepcopy(self), **{"nonce": None, "updated": _now(), **changes})


def reassigning(record: Optional[Record]) -> bool:
    """A reassignment of a usage-limited holder accepted or released and not yet cleaned up (limit-reassign T§1, T§5):
    the card is out of assignments, stage changes and convergence until its gate clears."""
    data = record.limit_reassign if record is not None else None
    return isinstance(data, dict) and data.get("state") in ("accepted", "released")


def new_transition_id() -> str:
    """16 random hex characters, generated before the record's blob is written: the transition's op-id is
    ``"<kind>-<transition id>"`` (workflow T§5.1)."""
    return secrets.token_hex(8)


_TRANSITION_ID = re.compile(r"-[0-9a-f]{16}$")


def _effect(record: Record) -> dict[str, Any]:
    data = record.to_dict()
    data.pop("nonce", None)
    data.pop("updated", None)
    pending = data.get("pending_comment")
    if isinstance(pending, dict) and isinstance(pending.get("op_id"), str):
        data["pending_comment"] = {**pending, "op_id": _TRANSITION_ID.sub("-", pending["op_id"])}
    return data


def same_effect(first: Record, second: Record) -> bool:
    """Whether two records are the same change (workflow T§3.3): equal but for the ``nonce``, ``updated`` and the
    16-hex transition id at the end of ``pending_comment["op_id"]``, which each run generates for itself. The
    comment's text and the ``<kind>-`` before the id still have to match."""
    return _effect(first) == _effect(second)


# ---------------------------------------------------------------------- stages, lists and positions

CONVERGENCE_FAILURE_LIMIT = 3  # workflow T§5.1: a move failing this many times in a row gets `Error`
PHASE_STAGES = ("analysis", "impl", "review", "integration")
# A stage is named like the key of its list in ``config.json`` ``lists`` (workflow T§3.2, §4.1).
STAGES = ("normalization", *PHASE_STAGES, "blocked", "done")
# The lists a card is moved back to ``Analysis`` from (workflow F§6.2: "from a later list").
_AFTER_ANALYSIS = ("impl", "review", "integration", "blocked")
_RELEASED = {"holder": None, "assignment": None, "held": None, "session": None, "holder_type": None}
_SETTLED = {"target_list": None, "from_list": None, "pending_comment": None}

Pos = Literal["top", "bottom"]


def stage_list(cfg: Config, stage: str) -> str:
    """The list of a stage; ``internal_error`` for a stage without a list on this board."""
    list_id = cfg.lists.get(stage) if stage in STAGES else None
    if list_id is None:
        raise KankanError(Status.INTERNAL_ERROR, messages.TRANSITION_STAGE_LIST.format(stage=stage))
    return list_id


def list_stage(cfg: Config, list_id: str | None) -> str | None:
    """The stage of a list, None for a list outside the workflow (the ``kankan`` list, a user's list)."""
    return next((key for key, value in cfg.lists.items() if value == list_id and key in STAGES), None)


def move_pos(record: Record, from_stage: str | None) -> Pos:
    """Where a card entering ``record.stage`` from ``from_stage`` goes (workflow T§5.1 table, §5.3): ``Done`` and
    ``Normalization`` (a handoff) at the top; ``Implementation`` at the top when returning from review or integration,
    and a merge request from ``Normalization`` at the top unless it asked for the bottom; anything else at the bottom.
    Convergence completes a pending move with the same rule, so the record needs no direction of its own."""
    if record.stage in ("done", "normalization"):
        return "top"
    if record.stage == "impl":
        if from_stage in ("review", "integration"):
            return "top"
        if record.kind == "merge_request" and from_stage == "normalization":
            return "bottom" if (record.merge_request or {}).get("bottom") else "top"
    return "bottom"


# ---------------------------------------------------------------------- actors, state, results

@dataclass(frozen=True)
class InstanceActor:
    """An instance (its launcher or its agent's commands): its transactions verify its lease ``ref_oid``."""
    name: str
    ref_oid: str


@dataclass(frozen=True)
class DispatcherActor:
    """The dispatcher: its transactions verify the lease ``refs/agent-dispatcher`` at ``ref_oid``."""
    ref_oid: str


@dataclass(frozen=True)
class AdminActor:
    """A user command acting under the project lock (``reset``, ``reconcile --fix``, ``resolve --done``,
    ``merge-request``): it holds no lease."""


Actor = Union[InstanceActor, DispatcherActor, AdminActor]
Liveness = Callable[[str], str]  # instance name -> "alive", "free", "unavailable" or "dead" (agents T§4.2)


class ActorState(labels.CauseStore, Protocol):
    """The acting process's state (instance state or ``dispatcher.state.json``): the label causes it records and the
    convergence failures it counts (workflow T§19.2)."""

    def count_failure(self, card_id: str) -> int:
        """Count one more failed move of the card; return the count."""
        ...

    def reset_failures(self, card_id: str) -> None: ...


@dataclass(frozen=True)
class Event:
    """What convergence did or asks for. Kinds: ``moved`` (a pending move done), ``done`` (record deleted, the card
    confirmed in ``Done``), ``move_failed``, ``error`` (``Error`` set at the failure limit), ``followed`` (the record
    follows the user's move; ``detail`` is the new stage), ``closed`` (moved to ``Done`` by the user: labels removed,
    record deleted), ``out`` (out of the workflow: record deleted), ``suspend`` (the holder's card was moved by the
    user: its launcher suspends or releases it; ``detail`` is the holder), ``malformed``, ``read_failed`` (a Trello
    error on this card: its record is left alone until a later pass)."""
    kind: str
    card: str
    detail: str | None = None


@dataclass
class TransitionResult:
    ref: Optional[RefValue]  # the record after the transition; None once deleted (the card confirmed in `Done`)
    moved: bool
    recognized: bool = False  # a rerun found its own earlier change (workflow T§3.3)

    @property
    def written(self) -> RefValue:
        """The record after a transition that keeps one."""
        if self.ref is None:
            raise KankanError(Status.INTERNAL_ERROR, messages.TRANSITION_RECORD_DELETED)
        return self.ref


def _lease(actor: Actor) -> tuple[str, str] | None:
    if isinstance(actor, InstanceActor):
        return instance_ref(actor.name), actor.ref_oid
    if isinstance(actor, DispatcherActor):
        return dispatcher_ref(), actor.ref_oid
    return None


def _verify(actor: Actor) -> list[Op]:
    lease = _lease(actor)
    return [Verify(*lease)] if lease else []


def _actor_name(actor: Actor) -> str:
    if isinstance(actor, InstanceActor):
        return actor.name
    return "dispatcher" if isinstance(actor, DispatcherActor) else "admin"


def _check_lease(project: Project, actor: Actor) -> None:
    """``not_owner`` when the actor's lease was replaced: another session occupies the instance (or dispatcher)."""
    lease = _lease(actor)
    if lease is None:
        return
    current = project.refs.list_raw(lease[0]).get(lease[0])
    if current is None or current[0] != lease[1]:
        raise KankanError(Status.NOT_OWNER, messages.TRANSITION_NOT_OWNER.format(actor=_actor_name(actor)))


def parse_records(project: Project) -> dict[str, RefValue | KankanError]:
    """Every card record by card ID; a record that cannot be read is its error (``needs_reconciliation``)."""
    result: dict[str, RefValue | KankanError] = {}
    for ref, (oid, kind, body) in project.refs.list_raw(CARD_PREFIX).items():
        try:
            result[ref[len(CARD_PREFIX):]] = project.refs._parse(ref, oid, kind, body)
        except KankanError as err:
            result[ref[len(CARD_PREFIX):]] = err
    return result


# ---------------------------------------------------------------------- transitions (workflow T§5.1)

def transition(project: Project, actor: Actor, card: Card, expect: Optional[RefValue], new: Record,
               comment: Optional[str], kind: str, *, pos: Optional[Pos] = None, clear_kankan_labels: bool = False,
               extra_ops: Sequence[Op] = (), state: Optional[labels.CauseStore] = None) -> TransitionResult:
    """Change the card's record from ``expect`` (None: create it) to ``new`` and move the card to the list of
    ``new.stage``, in the order of workflow T§5.1: (1) under the project lock, a live read checks the card is still
    where the decision saw it (``ineligible`` otherwise: the user moved it); (2) a release detaches the releasing
    instance's worktree; (3) one ref transaction writes the record with its pending move and comment
    (``{op_id: "<kind>-<transition id>", text: comment}``), verifies the actor's lease and applies ``extra_ops``;
    (4) the move, at the position of the table (``pos``, when given, must agree with it), then the label changes
    (kankan's labels removed in ``Done`` or with ``clear_kankan_labels``; ``state`` forgets their causes); (5) the
    comment, once per op-id; (6) the record confirmed (pending fields cleared, ``pos`` recorded), or deleted in
    ``Done``. A crash after (3) leaves the rest to convergence. A rerun after an ambiguous failure recognizes its own
    record (``same_effect``) and completes it with the op-id stored there (workflow T§3.3)."""
    cfg = project.cfg
    target = stage_list(cfg, new.stage)
    ref = card_ref(card.id)
    with project_lock(project.paths):
        from kankan import normalization_reset
        if normalization_reset.gated(project.refs, card.id):
            raise KankanError(Status.INELIGIBLE, f"Normalization reset is in progress for {card.short}.")
        fresh = project.board.card(card.id, LIVE)
        current = project.refs.read(ref)
        if current is not None and (expect is None or current.oid != expect.oid):
            again = _rerun(project, actor, ref, current, expect, new, comment, kind, target, fresh,
                           clear_kankan_labels, state)
            if again is not None:
                return again
            # not this transition's record: it fails, and must fail before step 2 touches the worktree
            _diagnose(project, actor, card, expect, ())
        if fresh is None or not _where_expected(cfg, fresh, card, expect):
            raise KankanError(Status.INELIGIBLE, messages.TRANSITION_USER_MOVED.format(short=card.short or card.id))
        table = move_pos(new, list_stage(cfg, fresh.list_id))
        if pos is not None and pos != table and fresh.list_id != target:
            raise KankanError(Status.INTERNAL_ERROR, messages.TRANSITION_POS.format(pos=pos, stage=new.stage,
                                                                                    table=table))
        if expect is not None and isinstance(actor, InstanceActor) and expect.meta.get("holder") == actor.name \
                and new.holder != actor.name:
            _check_lease(project, actor)  # a fenced session never touches the worktree its successor uses
            _detach(project.paths, actor.name)
        pending = {"op_id": f"{kind}-{new_transition_id()}", "text": comment} if comment else None
        record = replace(new, target_list=target, from_list=fresh.list_id, pending_comment=pending, nonce=None)
        oid = project.refs.write_blob(record.to_dict())
        ops = [*_verify(actor), Update(ref, oid, expect.oid) if expect else Create(ref, oid), *extra_ops]
        if kind in {"analysis-complete", "question", "question-done"}:
            ops.append(normalization_reset.started_op(project.refs, fresh.id, fresh.board_id, fresh.short))
        if not project.refs.transaction(ops):
            _diagnose(project, actor, card, expect, extra_ops)
        faults.point("v2_transition_after_tx")
        value = project.refs.read_blob(oid)
        project.log("transition", card=card.id, actor=_actor_name(actor), kind=kind,
                    old=expect.oid if expect else None, new=oid, stage=new.stage)
        result, moved, _ = _complete(project, actor, ref, value, fresh, clear_labels=clear_kankan_labels,
                                     state=state, board_labels=None)
        return TransitionResult(result, moved)


def _where_expected(cfg: Config, fresh: Card, card: Card, expect: Optional[RefValue]) -> bool:
    """The card is open, on this board, in the list the decision saw (``card``) and, when it has a record, in the list
    of its stage or of its pending move (workflow T§5.1 step 1)."""
    if fresh.closed or fresh.board_id != cfg.board_id or fresh.list_id != card.list_id:
        return False
    if expect is None:
        return True
    try:
        record = Record.from_blob(expect.meta)
    except KankanError:
        return False
    return fresh.list_id in {cfg.lists.get(record.stage), record.target_list, record.from_list} - {None}


def _detach(paths: Paths, instance: str) -> None:
    """Workflow T§5.1 step 2: a releasing instance detaches its worktree, so the card branch is free for the next
    instance (its work is committed: the command checked it). A missing worktree has nothing checked out."""
    worktree = paths.worktree_root / instance
    if (worktree / ".git").exists():
        worktrees.detach(worktree)


def _diagnose(project: Project, actor: Actor, card: Card, expect: Optional[RefValue],
              extra_ops: Sequence[Op]) -> NoReturn:
    """Why the transaction failed (workflow T§3.3), re-reading the refs it named: a replaced lease is ``not_owner``, a
    moved branch ``main_moved``, a changed record ``ineligible`` (``already_claimed`` when creating it)."""
    _check_lease(project, actor)
    for op in extra_ops:
        if isinstance(op, Integration) and gitutil.rev(project.paths.repo, f"refs/heads/{op.branch}") != op.old:
            raise KankanError(Status.MAIN_MOVED, messages.TRANSITION_BRANCH_MOVED.format(branch=op.branch))
    short = card.short or card.id
    if expect is None:
        raise KankanError(Status.ALREADY_CLAIMED, messages.TRANSITION_ALREADY_CLAIMED.format(short=short))
    raise KankanError(Status.INELIGIBLE, messages.TRANSITION_RECORD_CHANGED.format(short=short))


def _settled_form(record: Record) -> Record:
    return replace(record, pos=None, target_list=None, from_list=None, pending_comment=None)


def _rerun(project: Project, actor: Actor, ref: str, current: RefValue, expect: Optional[RefValue], new: Record,
           comment: Optional[str], kind: str, target: str, fresh: Optional[Card], clear_labels: bool,
           state: Optional[labels.CauseStore]) -> Optional[TransitionResult]:
    """A rerun after an ambiguous failure (workflow T§3.3): the record is already what this transition would write,
    ignoring ``nonce``, ``updated`` and the transition id (and, for a record it creates, ``created``; ``from_list`` is
    the first run's). Still pending: complete it with the op-id stored in the record. Already confirmed: nothing to
    do. Anything else is not this transition's (None)."""
    try:
        found = Record.from_blob(current.meta)
    except KankanError:
        return None
    pending = {"op_id": f"{kind}-{new_transition_id()}", "text": comment} if comment else None
    probe = replace(new, target_list=target, from_list=found.from_list, pending_comment=pending,
                    created=found.created if expect is None else new.created)
    if same_effect(found, probe):
        _check_lease(project, actor)
        if fresh is None or fresh.closed or fresh.list_id not in {found.from_list, found.target_list}:
            # the user moved the card since: convergence posts the comment and follows the move (workflow T§19.2)
            raise KankanError(Status.INELIGIBLE, messages.TRANSITION_USER_MOVED.format(short=found.short))
        project.log("transition_recognized", card=found.card, actor=_actor_name(actor), kind=kind, ref=current.oid)
        result, moved, _ = _complete(project, actor, ref, current, fresh, clear_labels=clear_labels, state=state,
                                     board_labels=None)
        return TransitionResult(result, moved, recognized=True)
    if found.target_list is None and same_effect(_settled_form(found), _settled_form(probe)):
        _check_lease(project, actor)
        return TransitionResult(current, False, recognized=True)
    return None


def _board_labels(project: Project) -> Mapping[str, Label]:
    return project.board.snapshot(max_age(turbo.poll_interval(project, "poll_seconds"))).labels


def _complete(project: Project, actor: Actor, ref: str, value: RefValue, card: Card, *, clear_labels: bool,
              state: Optional[labels.CauseStore], board_labels: Optional[Mapping[str, Label]]
              ) -> tuple[Optional[RefValue], bool, Optional[KankanError]]:
    """Steps 4–6 of workflow T§5.1 for a record with a pending move whose card is in ``from_list`` or ``target_list``
    (the caller holds the project lock): the move, the labels, the comment, the confirmation (deletion in ``Done``).
    Shared by transitions, their reruns and convergence. Returns the record (None once deleted), whether the card was
    moved, and the error of a failed move (the comment then waits: it follows the move)."""
    cfg = project.cfg
    record = Record.from_blob(value.meta)
    moved = False
    if record.target_list is not None and card.list_id != record.target_list:
        try:
            card = project.trello.move_card(card.id, record.target_list,
                                            pos=move_pos(record, list_stage(cfg, card.list_id)))
        except KankanError as err:
            project.log("move_failed", card=card.id, target=record.target_list, error=err.message)
            return value, False, err
        moved = True
    closing = record.stage == "done"
    if closing or clear_labels:
        labels.clear_kankan_labels(project, card, board_labels if board_labels is not None else _board_labels(project),
                                   state)
    faults.point("v2_transition_after_move")
    posted = None
    try:
        if record.pending_comment:
            posted = project.trello.comment_once(card.id, record.pending_comment["text"],
                                                 record.pending_comment["op_id"])
        if closing and record.merge and cfg.labels["hold"] in card.label_ids:
            branch = record.integration_branch or cfg.integration_branch
            project.trello.comment_once(card.id, messages.HOLD_AFTER_INTEGRATION.format(branch=branch,
                                                                                        merge=record.merge),
                                        f"holdlate-{record.merge}")
    except KankanError as err:  # the comment stays pending: convergence posts it
        project.log("comment_failed", card=card.id, error=err.message)
        return value, moved, None
    faults.point("v2_transition_after_comment")
    if closing:
        from kankan import costs  # card-cost T§7.1: the card is in `Done`, moved there by kankan
        costs.guard(project.paths, "finish", card.id, costs.finish, project.paths, card.id, record.short, value.oid)
        return (None if _delete(project, actor, ref, value) else value), moved, None
    settled = record.evolve(pos=card.pos, **_SETTLED)
    if posted is not None and isinstance(record.block, dict) and record.block.get("comment") is None \
            and str((record.pending_comment or {}).get("op_id", "")).startswith("block-"):
        settled = settled.evolve(block={**record.block, "comment": posted.id})  # workflow T§13.1: the block comment
    oid = project.refs.write_blob(settled.to_dict())
    if project.refs.transaction([*_verify(actor), Update(ref, oid, value.oid)]):
        return project.refs.read_blob(oid), moved, None
    return value, moved, None


def _delete(project: Project, actor: Actor, ref: str, value: RefValue) -> bool:
    """Delete a record (conditional on its oid, verifying the actor's lease) and, when that succeeds, the card's
    attachment and conversation directories: its files are freed (workflow T§19.2). The card branch stays."""
    if not project.refs.transaction([*_verify(actor), Delete(ref, value.oid)]):
        return False
    attachments.discard(project.paths, value.meta.get("short", ""))
    if value.meta.get("conversation"):
        from kankan import qa  # qa imports this module
        qa.discard_conversation(project.paths, value.meta["conversation"])
    project.log("record_deleted", card=value.meta.get("card"), actor=_actor_name(actor), ref=value.oid)
    return True


# ---------------------------------------------------------------------- convergence (workflow T§19.2)

def converge(project: Project, actor: Actor, records: Mapping[str, RefValue | KankanError], snapshot: Snapshot, *,
             liveness: Liveness, state: Optional[ActorState] = None) -> list[Event]:
    """Converge the ``records`` (card ID -> record, as ``parse_records`` gives them) this actor converges: an
    instance its own held records, the dispatcher (or an admin) unheld records and records whose holder is not
    ``alive`` per ``liveness``, never a live holder's. A record the ``snapshot`` shows settled (its card open in the
    list of its stage, no pending move) is skipped without a read; any other is read again with its card, live, under
    the project lock, before any step. Pending moves are completed (failures counted in ``state``, ``Error`` at
    ``CONVERGENCE_FAILURE_LIMIT``) unless the user moved the card elsewhere; records follow the user's moves, except
    a held one, for which its holder gets a ``suspend`` event. Convergence never moves a card back."""
    events: list[Event] = []
    for card_id, value in records.items():
        if isinstance(value, KankanError):
            events.append(Event("malformed", card_id))
            continue
        try:
            record = Record.from_blob(value.meta)
        except KankanError:
            events.append(Event("malformed", card_id))
            continue
        if not _converges(actor, record, liveness) or _settled(project.cfg, record, snapshot.cards.get(card_id)):
            continue
        try:
            events += _converge_record(project, actor, card_id, liveness, state, snapshot.labels)
        except KankanError as err:
            if err.status == Status.NEEDS_RECONCILIATION:
                events.append(Event("malformed", card_id))
                continue
            # a card kankan cannot read (another board, a Trello failure) is never taken as gone (C4): its record
            # stays as it is, and the other records are still converged
            project.log("converge_failed", card=card_id, status=err.status.value, error=err.message)
            events.append(Event("read_failed", card_id))
    return events


def _converges(actor: Actor, record: Record, liveness: Liveness) -> bool:
    """Who converges (workflow T§19.2): the holder's launcher its held record; the dispatcher the others, so it never
    races an agent command finishing its own transition."""
    if reassigning(record):
        return False  # limit-reassign T§5: the handover's own pass converges it first
    if isinstance(actor, InstanceActor):
        return record.holder == actor.name
    return record.holder is None or liveness(record.holder) != "alive"


def _settled(cfg: Config, record: Record, card: Optional[Card]) -> bool:
    """The snapshot shows the card where its record expects it, with nothing pending: no step to take, so the snapshot,
    which may be a poll old, is enough and no card is read."""
    if card is None or card.closed or card.board_id != cfg.board_id or record.target_list is not None:
        return False
    return record.stage != "done" and card.list_id == cfg.lists.get(record.stage)


def _converge_record(project: Project, actor: Actor, card_id: str, liveness: Liveness, state: Optional[ActorState],
                     board_labels: Mapping[str, Label]) -> list[Event]:
    ref = card_ref(card_id)
    with project_lock(project.paths):
        value = project.refs.read(ref)  # the listing may be a cycle old
        if value is None:
            return []
        record = Record.from_blob(value.meta)
        if not _converges(actor, record, liveness):
            return []
        if not (record.stage == "done" and record.merge and project.settings.get("push_main")):
            return _converge_locked(project, actor, card_id, value, record, state, board_labels)
        _check_lease(project, actor)

    # The merge is durable, but a crash can leave origin behind. Attempt publication before discarding its record.
    from kankan import integrate
    integrate.publish(project, card_id, record.integration_branch or project.cfg.integration_branch, record.merge)
    with project_lock(project.paths):
        current = project.refs.read(ref)
        if current is None or current.oid != value.oid or not _converges(actor, record, liveness):
            return []
        _check_lease(project, actor)
        return _converge_locked(project, actor, card_id, current, record, state, board_labels)


def _converge_locked(project: Project, actor: Actor, card_id: str, value: RefValue, record: Record,
                     state: Optional[ActorState], board_labels: Mapping[str, Label]) -> list[Event]:
    cfg = project.cfg
    ref = card_ref(card_id)
    card = project.board.card(card_id, LIVE)
    gone = card is None or card.closed or card.board_id != cfg.board_id
    if record.target_list is not None:
        if card is not None and not gone and card.list_id in (record.from_list, record.target_list):
            return _finish_pending(project, actor, ref, value, card, state, board_labels)
        # elsewhere: the user's move prevails and the pending move is dropped; its comment is still posted
        if card is not None and not card.closed and record.pending_comment:
            try:
                project.trello.comment_once(card_id, record.pending_comment["text"],
                                            record.pending_comment["op_id"])
            except KankanError as err:
                project.log("comment_failed", card=card_id, error=err.message)
                return []
        record = record.evolve(**_SETTLED)
    elif card is not None and not gone and record.stage != "done" and card.list_id == cfg.lists.get(record.stage):
        return []
    if isinstance(actor, InstanceActor) and card is not None and not gone and cfg.normalization \
            and card.list_id == cfg.lists.get("normalization"):
        from kankan import normalization_reset
        try:
            lifecycle = normalization_reset.read(project.refs, card_id)
        except KankanError:
            return []
        lifecycle_state = lifecycle[0] if lifecycle is not None else None
        if not normalization_reset.ordinary_entry(record, lifecycle_state) and (
            record.held == "active" or record.analysis or record.plan or record.merge
            or (lifecycle_state is not None and lifecycle_state.started)
        ):
            return []
    if record.holder is not None and isinstance(actor, InstanceActor):
        if record.to_dict() != Record.from_blob(value.meta).to_dict():
            _write(project, actor, ref, value, record)
        return [Event("suspend", card_id, record.holder)]
    return _follow(project, actor, ref, value, record, card, state, board_labels)

def error_attribution(project: Project, detail: str, *, instance: Optional[str] = None,
                      task: Optional[Mapping[str, Any]] = None, screen: Optional[str] = None,
                      worktree: Any = None) -> Any:
    """The failure-time attribution of an ``Error`` that an agent attempt caused (inspector T§1), built while the
    instance still holds the task: its type, task ID, phase, the screen (the caller's capture, or the pane the
    instance's process record names) and the checkout's HEAD. A task without a type is ``unknown``; a missing
    screen records why. None while ``inspector_enabled`` is off. Never reads another instance's pane or checkout: the
    pane is read only while the instance's own state still holds ``task``, and the checkout is the task's own."""
    from kankan import inspector, inspectorstate
    if not inspector.enabled(project):
        return None  # off: no screen, revision or pane capture at all (inspector T§1)
    kind = (task or {}).get("type")
    screen_source = "launcher" if screen else None
    missing = None
    ownership_lost = False
    if not screen and instance and not task:
        ownership_lost = True
        missing = "no task owns the pane"
    elif not screen and instance:
        try:
            from kankan import instances, instancestate
            from kankan.tmux import Tmux
            held = instancestate.load_state(project.paths, instance).task
            pane = (instances.read_proc(project, instance) or {}).get("pane")
            if held is None or held.get("id") != (task or {}).get("id"):
                ownership_lost = True
                missing = "the pane no longer belongs to the failing task"
            elif pane:
                screen, screen_source = Tmux().capture(str(pane)), "pane"
                held = instancestate.load_state(project.paths, instance).task
                current_pane = (instances.read_proc(project, instance) or {}).get("pane")
                if held is None or held.get("id") != (task or {}).get("id") or current_pane != pane:
                    screen, screen_source = None, None
                    ownership_lost = True
                    missing = "the pane no longer belongs to the failing task"
            else:
                missing = "the instance has no recorded pane"
        except (KankanError, OSError, ValueError) as err:
            ownership_lost = True
            screen, screen_source = None, None
            missing = f"the pane could not be read: {getattr(err, 'message', str(err))}"
    if not screen:
        screen = None
        missing = missing or "no screen was captured"
    if worktree is None and task:
        worktree = task.get("worktree")
    if ownership_lost:
        worktree = None
    return inspector.Attribution(
        detail=detail, agent_type=str(kind) if kind else inspectorstate.UNKNOWN_AGENT,
        phase=(task or {}).get("phase"), task_id=(task or {}).get("id"), instance=instance, screen=screen,
        screen_source=screen_source, screen_missing=missing, revision=inspector.checkout_revision(worktree),
        revision_source="checkout" if worktree else None)


def _write(project: Project, actor: Actor, ref: str, value: RefValue, record: Record) -> bool:
    oid = project.refs.write_blob(record.to_dict())
    return project.refs.transaction([*_verify(actor), Update(ref, oid, value.oid)])


def _finish_pending(project: Project, actor: Actor, ref: str, value: RefValue, card: Card, state: Optional[ActorState],
                    board_labels: Mapping[str, Label]) -> list[Event]:
    card_id = card.id
    result, moved, failed = _complete(project, actor, ref, value, card, clear_labels=False, state=state,
                                      board_labels=board_labels)
    if failed is not None:
        events = [Event("move_failed", card_id)]
        if state is not None and state.count_failure(card_id) >= CONVERGENCE_FAILURE_LIMIT:
            try:
                labels.set_label(project, card_id, project.cfg.labels["error"], "convergence", state,
                                 comment=messages.CONVERGENCE_FAILED.format(error=failed.message),
                                 op_id=f"convfail-{value.oid}",
                                 attribution=inspector.no_agent(f"convergence: {failed.message}"))
            except KankanError as err:
                project.log("label_failed", card=card_id, error=err.message)
            events.append(Event("error", card_id))
        return events
    if state is not None:
        state.reset_failures(card_id)
    events = [Event("moved", card_id)] if moved else []
    if result is None:
        events.append(Event("done", card_id))
    return events


def _follow(project: Project, actor: Actor, ref: str, value: RefValue, record: Record, card: Optional[Card],
            state: Optional[ActorState], board_labels: Mapping[str, Label]) -> list[Event]:
    """The record follows the list the user moved its card to (workflow T§19.2), releasing any holder: a phase list
    or ``Normalization`` -> ``stage`` updated (leaving ``Blocked`` resets the counters and the block, T§13.3;
    moving from ``Integration`` to ``Implementation`` or ``Review`` starts a new review cycle; moving back
    to ``Analysis`` from a later list resets ``analysis`` and ``plan`` and unticks their approvals, T§7.3); ``Blocked``
    -> ``stage=blocked``; ``Done`` -> kankan's labels removed and the record deleted; any other list, archived,
    deleted or on another board -> out of the workflow, the record deleted. No card is moved, no lease but the
    actor's is verified."""
    cfg = project.cfg
    card_id = record.card
    gone = card is None or card.closed or card.board_id != cfg.board_id
    dest = None if card is None or gone else list_stage(cfg, card.list_id)
    if card is None or dest is None:
        if not _delete(project, actor, ref, value):
            return []
        return [Event("out", card_id)]
    if dest == "done":
        labels.clear_kankan_labels(project, card, board_labels, state)
        return [Event("closed", card_id)] if _delete(project, actor, ref, value) else []
    changes: dict[str, Any] = {**_RELEASED, **_SETTLED, "stage": dest, "cause": "user_move"}
    if record.merge is not None or record.tested is not None:
        changes.update(merge=None, tested=None)  # an integration the user moved back is over (workflow T§10.4)
    if dest == "blocked":
        changes.update(claim_order=None, claim_assignment=None)
    elif record.stage == "blocked":
        changes.update(review_cycle=0, test_failures=0, block=None)
        _merge_not_completed(project, card, record, value.oid)
    elif record.stage == "integration" and dest in ("impl", "review"):
        changes.update(review_cycle=0)
    if dest == "analysis" and record.stage in _AFTER_ANALYSIS:
        # ticks first: a crash before the record write repeats the unticking, never leaves stale approvals behind
        _untick_rework_items(project, card)
        changes.update(analysis=None, plan=None)
    if not _write(project, actor, ref, value, record.evolve(**changes)):
        return []
    project.log("record_followed", card=card_id, actor=_actor_name(actor), old_stage=record.stage, stage=dest)
    return [Event("followed", card_id, dest)]


def _untick_rework_items(project: Project, card: Card) -> None:
    """Untick the analysis approvals and ``Revised plan accepted`` in ``User Commands`` (workflow T§3.2, §7.3), so the
    reworked files wait for fresh approval."""
    wanted = set(reset_for_rework())
    for item in checklists.items(card, checklists.USER_COMMANDS):
        if item.name.strip() in wanted and item.state == "complete":
            project.trello.set_check_item(card.id, item.id, False)


def _merge_not_completed(project: Project, card: Card, record: Record, oid: str) -> None:
    """Workflow T§13.3: a card leaving ``Blocked`` while its blocked merge worktree has a merge in progress or
    uncommitted files gets one comment (it waits with ``merge not completed``, workflow T§5.4)."""
    worktree = project.paths.worktree_root / f"blocked-{record.short}"
    if not (worktree / ".git").exists():
        return
    if worktrees.merge_in_progress(worktree) or worktrees.dirty_files(worktree):
        try:
            project.trello.comment_once(card.id, messages.MERGE_NOT_COMPLETED.format(path=worktree), f"mergeopen-{oid}")
        except KankanError as err:
            project.log("comment_failed", card=card.id, error=err.message)
