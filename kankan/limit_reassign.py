"""Reassigning a card whose holder is stalled by a usage limit (limit-reassign functional and technical specification).

The launcher of the stalled holder owns the offer and the handover: it tracks the usage-limit episode of its harness
process (``InstanceState.limit_episode``), offers the `Reassign to another agent` item independently of any
`Resume` label, and on a tick quiesces the harness, saves or discards the worktree's work, detaches it and releases the
card, fencing the old conversation by rotating the instance session. The dispatcher converges the board cleanup of a
released card (item, labels, prefix, comment) and withdraws stale offers before it dispatches anything.

The operation lives in the card record (``Record.limit_reassign``): ``op`` (its ID), ``state`` (``offering``,
``offered``, ``withdrawing``, ``accepted``, ``released``), the original ``instance``, ``assignment``, ``session``, ``holder_type``,
source ``list``, ``stage`` and ``kind``, the ``episode`` ID, the offer's ``checklist`` and ``item`` IDs; once
accepted the handover journal (``tip``, ``worktree``, ``branch``, ``disposition``, ``restore``, ``wip``,
``restored``, ``discarded``, ``detached``); once released the ``labels`` to remove. An ``accepted`` or ``released``
operation gates the card: no assignment, stage change or old agent command acts on it until the gate is cleared.

Lock order: the conversation lock of a question card, then the project lock, then the instance-state lock."""
from __future__ import annotations

import contextlib
import secrets
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Iterator, Optional

from kankan import fastpoll_titles
from kankan import (agy_quota_resume, checklists, clock, faults, gitutil, instancestate, messages, partners, prefix, procutil, suitewarden,
                    worktrees)
from kankan.boardreader import LIVE
from kankan.cards import Record, reassigning
from kankan.config import project_lock
from kankan.errors import KankanError, Status
from kankan.refstore import Op, Update, Verify, VerifyBranch, card_ref, instance_ref
from kankan.trello import Card, CheckItem

if TYPE_CHECKING:
    from kankan.adapters import Classification
    from kankan.instances import Lease
    from kankan.launcher import Launcher
    from kankan.project import Project

ITEM = messages.LIMIT_REASSIGN_ITEM
OFFERING, OFFERED, ACCEPTED, RELEASED = "offering", "offered", "accepted", "released"
WITHDRAWING = "withdrawing"  # an offer whose withdrawal failed: retried by the launcher and the dispatcher, never ticked
GATED = (ACCEPTED, RELEASED)
PHASES = ("analysis", "impl", "review", "integration")
FREEZE_SECONDS = 10.0  # the bounded stop barrier (limit-reassign T§2)
WRITE_WINDOW_SECONDS = 180.0  # the bounded write window: from the stop barrier to acceptance, or to the release
SUBJECT = "WIP: reassign {short}"


def new_id() -> str:
    return secrets.token_hex(8)


def payload(record: Optional[Record]) -> Optional[dict[str, Any]]:
    data = record.limit_reassign if record is not None else None
    return data if isinstance(data, dict) and data.get("op") else None


def gated(record: Optional[Record]) -> bool:
    """An accepted or released reassignment: the card is out of assignments, stage changes and old commands."""
    return reassigning(record)


def _current(record: Record, data: dict[str, Any]) -> bool:
    """The operation still belongs to the record's assignment (its holder, assignment and session)."""
    return (record.holder == data.get("instance") and record.assignment == data.get("assignment")
            and record.session == data.get("session"))


# ---------------------------------------------------------------------- record writes

def _read(project: Project, card_id: str) -> tuple[Any, Optional[Record]]:
    value = project.refs.read(card_ref(card_id))
    if value is None:
        return None, None
    try:
        return value, Record.from_blob(value.meta)
    except KankanError:
        return value, None


def _change(project: Project, card_id: str, change: Callable[[Record], Optional[Record]],
            lease: Optional[Lease] = None, extra: Callable[[Record], list[Op]] | None = None) -> Optional[Record]:
    """Under the project lock: read the record, let ``change`` decide its new form (None: nothing to write), write it
    by compare-and-swap (with ``lease`` verified and the ``extra`` operations). Returns the record written, or None."""
    with project_lock(project.paths):
        value, record = _read(project, card_id)
        if value is None or record is None:
            return None
        new = change(record)
        if new is None:
            return None
        ops: list[Op] = []
        if lease is not None:
            ops.append(Verify(instance_ref(lease.instance), lease.ref_oid))
        ops.append(Update(card_ref(card_id), project.refs.write_blob(new.to_dict()), value.oid))
        if extra is not None:
            ops += extra(record)
        if not project.refs.transaction(ops):
            return None
        return new


def _journal(project: Project, card_id: str, op: str, **fields: Any) -> Optional[dict[str, Any]]:
    """Record a handover step of the accepted operation ``op``; the payload written, or None when it is not current."""
    def change(record: Record) -> Optional[Record]:
        data = payload(record)
        if data is None or data["op"] != op or data.get("state") != ACCEPTED:
            return None
        return record.evolve(limit_reassign={**data, **fields})
    written = _change(project, card_id, change)
    return payload(written)


def _clear(project: Project, card_id: str, op: str) -> bool:
    def change(record: Record) -> Optional[Record]:
        data = payload(record)
        if data is None or data["op"] != op:
            return None
        return record.evolve(limit_reassign=None)
    return _change(project, card_id, change) is not None


# ---------------------------------------------------------------------- the offer (limit-reassign T§1)

def _offer_items(card: Card) -> list[CheckItem]:
    return [item for item in checklists.items(card, checklists.USER_COMMANDS) if item.name.strip() == ITEM]


def _find_item(card: Card, data: dict[str, Any]) -> Optional[CheckItem]:
    return next((item for item in checklists.items(card, checklists.USER_COMMANDS) if item.id == data.get("item")),
                None)


def _checklist_of(card: Card, item_id: str) -> Optional[str]:
    for checklist in card.checklists:
        if any(item.id == item_id for item in checklist.items):
            return checklist.id
    return None


def _delete_items(project: Project, card: Card, items: list[CheckItem]) -> None:
    for item in items:
        checklist = _checklist_of(card, item.id)
        if checklist is not None:
            project.trello.delete_check_item(checklist, item.id, card_id=card.id)


def _create_offer(project: Project, card_id: str, data: dict[str, Any]) -> Optional[dict[str, Any]]:
    """The create substep of an ``offering`` operation: a lone unticked item of the reserved name is this offer (an
    answer lost after the add); otherwise stale items of the name go and one unticked item is added. Then the record
    enters ``offered`` with the item's IDs. A card that is gone retires the operation."""
    card = project.board.card(card_id, LIVE)
    if card is None or card.closed:
        _clear(project, card_id, data["op"])
        return None
    found = _offer_items(card)
    if len(found) == 1 and found[0].state != "complete":
        item = found[0]
        checklist = _checklist_of(card, item.id)
    else:
        _delete_items(project, card, found)
        faults.point("limit_reassign_before_offer_add")
        existing = [c for c in sorted(card.checklists, key=lambda c: c.pos) if c.name == checklists.USER_COMMANDS]
        if existing:
            target = existing[0]
        else:
            target = project.trello.create_checklist(card_id, checklists.USER_COMMANDS,
                                                     pos=checklists.position_above(card, checklists.WORKFLOW))
        item = project.trello.create_check_item(target.id, ITEM, False, card_id=card_id)
        checklist = target.id
    faults.point("limit_reassign_after_offer_add")

    def change(record: Record) -> Optional[Record]:
        current = payload(record)
        if current is None or current["op"] != data["op"] or current.get("state") != OFFERING:
            return None
        return record.evolve(limit_reassign={**current, "state": OFFERED, "checklist": checklist, "item": item.id})
    written = _change(project, card_id, change)
    return payload(written)


def withdraw(project: Project, card_id: str, data: dict[str, Any]) -> bool:
    """Retire an unaccepted offer: its item deleted (an ``offering`` one: every item of the reserved name), then the
    payload cleared. A card that is gone needs no board write. False when a board write failed (retried later)."""
    if data.get("state") in GATED:
        return False
    try:
        card = project.board.card(card_id, LIVE)
        if card is not None:
            if data.get("item"):
                item = _find_item(card, data)
                if item is not None:
                    project.trello.delete_check_item(data.get("checklist") or _checklist_of(card, item.id) or "",
                                                     item.id, card_id=card_id)
            else:
                _delete_items(project, card, [item for item in _offer_items(card) if item.state != "complete"])
    except KankanError as err:
        if err.status == Status.CONFIG_ERROR:
            raise
        project.log("limit_reassign_withdraw_failed", card=card_id, error=err.message)
        _mark_withdrawing(project, card_id, data["op"])
        return False
    _clear(project, card_id, data["op"])
    project.log("limit_reassign_withdrawn", card=card_id, op=data["op"])
    return True


def _mark_withdrawing(project: Project, card_id: str, op: str) -> None:
    """A failed withdrawal is kept as ``withdrawing`` (a local write): its item's tick is never acted on, and the
    launcher's poll and the dispatcher's pass retry the withdrawal whatever the assignment and episode."""
    def change(record: Record) -> Optional[Record]:
        data = payload(record)
        if data is None or data["op"] != op or data.get("state") not in (OFFERING, OFFERED):
            return None
        return record.evolve(limit_reassign={**data, "state": WITHDRAWING})
    _change(project, card_id, change)


# ---------------------------------------------------------------------- the episode (limit-reassign T§1)

def agent_identity(launcher: Launcher) -> tuple[int, Optional[int]]:
    pid = launcher.agent.pid if launcher.agent is not None else 0
    return pid, procutil.start_time(pid) if pid else None


def episode(launcher: Launcher) -> Optional[dict[str, Any]]:
    return launcher.load().limit_episode


def _set_episode(launcher: Launcher, value: Optional[dict[str, Any]]) -> None:
    launcher.update(lambda state: setattr(state, "limit_episode", value))


def observe_limit(launcher: Launcher, cls: Classification) -> None:
    """A usage-limit screen: the current episode goes on, or a new one begins (another harness process, or a limit
    below evidence that the agent resumed from an earlier one). An episode ending this way retires its offer, or the
    former conversation after a reassignment."""
    current = episode(launcher)
    pid, start = agent_identity(launcher)
    if current is not None:
        same_process = current.get("pid") == pid and current.get("start") == start
        seen = int(current.get("resumes") or 0)
        # an unresolved Antigravity stall goes on through kankan's own `resume` (agy-quota-resume T§4)
        resumed = cls.limit_resumes > seen and not (current.get("retire") is None and agy_quota_resume.holds(launcher))
        if same_process and not resumed:
            if cls.limit_resumes != seen:  # earlier limit lines scrolled out of the capture: a lower baseline
                _set_episode(launcher, {**current, "resumes": cls.limit_resumes})
            return
        if current.get("retire") is not None:
            if same_process:
                retire(launcher)  # the old conversation resumed and hit a new limit: it is still retired first
            return
        end_episode(launcher, current)
    task = launcher.task
    fresh = {"id": new_id(), "pid": pid, "start": start, "resumes": cls.limit_resumes,
             "card": task["card"] if task else None,
             "assignment": task.get("assignment") if task else None, "since": clock.iso(clock.now())}
    if agy_quota_resume.declined(launcher):
        fresh["declined"] = True
    _set_episode(launcher, fresh)


def end_episode(launcher: Launcher, current: Optional[dict[str, Any]] = None) -> None:
    """The agent resumed, logged out or its process changed: the unaccepted offer of the held card is withdrawn."""
    current = current or episode(launcher)
    cards = []
    if current is not None and current.get("card"):
        cards.append(str(current["card"]))
    if launcher.task is not None and launcher.task["card"] not in cards:
        cards.append(str(launcher.task["card"]))
    for card_id in cards:
        _, record = _read(launcher.project, card_id)
        data = payload(record)
        assignment = launcher.task.get("assignment") if launcher.task is not None else None
        if data is not None and data.get("instance") == launcher.instance \
                and data.get("assignment") == assignment and data.get("state") in (OFFERING, OFFERED, WITHDRAWING):
            withdraw(launcher.project, card_id, data)  # a failure leaves it ``withdrawing``: retried, never ticked
    if current is not None:
        _set_episode(launcher, None)


def observe_resume(launcher: Launcher) -> bool:
    """The limit ended (``working`` or ``ready`` below it). True when the instance had given its card away: the
    former conversation is retired and the launcher starts a fresh one instead of resuming its state."""
    if pending(launcher) is not None:
        return True  # the handover is completed first (``poll``): the launcher stays ``limited``, the card gated
    current = episode(launcher)
    if current is not None and current.get("retire") is not None:
        retire(launcher)
        return True
    end_episode(launcher, current)
    return False


def pending(launcher: Launcher) -> Optional[dict[str, Any]]:
    """The accepted, not yet released operation of the launcher's card, if any (its handover goes on)."""
    task = launcher.task
    if task is None:
        return None
    _, record = _read(launcher.project, task["card"])
    data = payload(record)
    if record is None or data is None or data.get("state") != ACCEPTED or data.get("instance") != launcher.instance:
        return None
    return {**data, "card": record.card}


# ---------------------------------------------------------------------- the launcher's poll (limit-reassign T§1, T§2)

def poll(launcher: Launcher, cls: Classification) -> None:
    """On the held-card poll schedule while ``limited`` with a card: offer the item, finish an interrupted offer,
    read its tick and accept or reject a request, independently of `Resume` labels. Errors are logged and retried."""
    now = clock.monotonic()
    if now < min(launcher.next_reassign_poll, launcher.last_reassign_poll + launcher.card_poll_interval()):
        return
    launcher.last_reassign_poll = now
    launcher.next_reassign_poll = now + launcher.card_poll_interval()
    try:
        data = pending(launcher)
        if data is not None:
            _complete(launcher, data, None)  # an earlier attempt failed: retried live, not only after a restart
            return
        _poll(launcher, cls)
    except KankanError as err:
        if err.status == Status.CONFIG_ERROR:
            raise
        launcher.log("limit_reassign_failed", status=err.status.value, error=err.message)


def _poll(launcher: Launcher, cls: Classification) -> None:
    project, task = launcher.project, launcher.task
    current = episode(launcher)
    if task is None or current is None or current.get("retire") is not None or current.get("card") != task["card"]:
        return
    if not _stalled(launcher, cls) or task.get("phase") not in PHASES:
        return  # an unrecognized or logged-out screen pauses the offer; a reset estimate or label is not required
    card_id = task["card"]
    _, record = _read(project, card_id)
    if record is None or record.holder != launcher.instance or record.session != launcher.held_lease.session:
        return
    data = payload(record)
    if data is not None and data.get("state") in GATED:
        return
    if data is not None and (data.get("state") == WITHDRAWING or not _current(record, data)
                             or data.get("episode") != current["id"]):
        withdraw(project, card_id, data)
        return
    card = project.board.card(card_id, LIVE)
    closing = _integrated(project, record) or task.get("integration_closeout")
    misplaced = card is None or card.closed or card.list_id != project.cfg.lists.get(record.stage) \
        or project.cfg.labels["hold"] in card.label_ids
    if closing or misplaced:
        if data is not None:
            withdraw(project, card_id, data)  # the move, `HOLD` or closeout rules apply as usual
        return
    assert card is not None
    if data is None:
        if current.get("declined"):
            return
        _offer(launcher, card, record, current)
        return
    if data.get("state") == OFFERING:
        _create_offer(project, card_id, data)
        return
    item = _find_item(card, data)
    if item is None:  # the user deleted the offered item: declined for the rest of the episode
        _clear(project, card_id, data["op"])
        _set_episode(launcher, {**current, "declined": True})
        agy_quota_resume.decline(launcher)
        launcher.log("limit_reassign_declined", card=card_id, op=data["op"])
        return
    if item.state == "complete":
        request(launcher, cls, card, record, data)


def _stalled(launcher: Launcher, cls: Classification) -> bool:
    return cls.state == "limit" or agy_quota_resume.unresolved(launcher, cls)


def requested(card: Card, record: Record) -> bool:
    """The card's reassignment is asked for and not settled yet."""
    data = payload(record)
    item = _find_item(card, data) if data is not None and data.get("state") == OFFERED else None
    return item is not None and item.state == "complete"


def question_settling(project: Project, card: Card, record: Record) -> bool:
    """The question is being closed or converted, or an answer of it is being posted."""
    from kankan import qa_answer
    return _closing_question(project, card) or bool(
        record.conversation and qa_answer.read_pending(project.paths, record.conversation) is not None)


def _offer(launcher: Launcher, card: Card, record: Record, current: dict[str, Any]) -> None:
    op = new_id()
    data = {"op": op, "state": OFFERING, "card": card.id, "instance": launcher.instance, "assignment": record.assignment,
            "session": record.session, "holder_type": record.holder_type, "list": card.list_id,
            "stage": record.stage, "kind": record.kind, "episode": current["id"]}

    def change(fresh: Record) -> Optional[Record]:
        if payload(fresh) is not None or fresh.holder != launcher.instance or fresh.assignment != record.assignment \
                or fresh.session != record.session:
            return None
        return fresh.evolve(limit_reassign=data)
    if _change(launcher.project, card.id, change, launcher.held_lease) is None:
        return
    launcher.log("limit_reassign_offering", card=card.id, op=op)
    if _create_offer(launcher.project, card.id, data) is not None:
        launcher.log("limit_reassign_offered", card=card.id, op=op)


# ---------------------------------------------------------------------- a request (limit-reassign T§2)

def other_types(project: Project, card: Card, record: Record) -> list[str]:
    """The configured types other than the holder's that the phase and the card's agent items permit, without
    the implementer label and whatever their availability (Integration: the phase configuration alone)."""
    from kankan import boardsettings, dispatcher
    allowed = dispatcher.static_types(card, record.stage, boardsettings.phase_types(project, record.stage))
    if isinstance(allowed, str):
        return []
    return [agent_type.name for agent_type in allowed if agent_type.name != record.holder_type]


def request(launcher: Launcher, cls: Classification, card: Card, record: Record, data: dict[str, Any]) -> None:
    project = launcher.project
    if not other_types(project, card, record):
        reject(launcher, card, record, data)
        return
    if record.kind == "question":
        if _closing_question(project, card):
            return  # closure or conversion is handled first, by the usual question rules
        from kankan import qa_answer
        conversation = record.conversation
        if conversation and qa_answer.read_pending(project.paths, conversation) is not None:
            return  # a posting journal of an answer or handoff completes first (the launcher's QA path)
    accept(launcher, cls, card, record, data)


def _closing_question(project: Project, card: Card) -> bool:
    """`Question done` ticked or the question label removed: the usual question rules apply first."""
    done = checklists.find(card, checklists.USER_COMMANDS, checklists.QUESTION_DONE)
    return (done is not None and done.state == "complete") or project.cfg.labels["question"] not in card.label_ids


def _integrated(project: Project, record: Record) -> bool:
    """The card's merge is recorded, or already on its integration branch (a merge whose record is repaired by the
    integration closeout, as ``integrate`` adopts it): no reassignment then."""
    if record.merge is not None or record.stage == "done":
        return True
    if record.stage != "integration":
        return False
    from kankan import integrate
    target = record.integration_branch or project.cfg.integration_branch
    tip = gitutil.rev(project.paths.repo, f"refs/heads/{record.branch}") if record.branch else None
    if not target or tip is None:
        return False
    # the merge of this tip (an earlier merge of a card integrated again does not count)
    return any(merge["card"] == record.short and merge["second"] == tip
               for merge in integrate.merges_on(project.paths.repo, str(target), 10000))


def reject(launcher: Launcher, card: Card, record: Record, data: dict[str, Any]) -> None:
    """No other permitted type: the card stays with its holder, the tick is undone and the reason commented, once per
    tick (the tick's M11 action names the comment, so a replay neither comments twice nor undoes a later tick)."""
    project = launcher.project
    actions = project.board.check_item_actions(card.id)
    tick = next((action for action in actions
                 if (action.data.get("checkItem") or {}).get("id") == data["item"]), None)
    if tick is None or (tick.data.get("checkItem") or {}).get("state") != "complete":
        return  # the tick's action is not readable yet: a later poll binds it
    text = messages.LIMIT_REASSIGN_NO_OTHER_TYPE.format(instance=launcher.instance, type=record.holder_type or "?",
                                                        phase=messages.PHASE_NAMES.get(record.stage, record.stage),
                                                        item=ITEM)
    project.trello.comment_once(card.id, text, f"limitreassign-reject-{tick.id}")
    live = project.board.card(card.id, LIVE)
    item = _find_item(live, data) if live is not None else None
    latest = next((action for action in project.board.check_item_actions(card.id)
                   if (action.data.get("checkItem") or {}).get("id") == data["item"]), None)
    if item is not None and item.state == "complete" and latest is not None and latest.id == tick.id:
        project.trello.set_check_item(card.id, item.id, False)
    launcher.log("limit_reassign_rejected", card=card.id, op=data["op"], tick=tick.id)


def _obstacle(launcher: Launcher, card_id: str, data: dict[str, Any], reason: str, category: str) -> None:
    """Once per obstacle category and operation (the reason's details, a PID or a command, may change between polls):
    a comment, the item left ticked, the request retried."""
    launcher.log("limit_reassign_deferred", card=card_id, op=data["op"], reason=reason)
    key = f"{data['op']}-{category}"
    if key in launcher.reassign_reported:
        return
    launcher.reassign_reported.add(key)
    try:
        launcher.project.trello.comment_once(card_id, messages.LIMIT_REASSIGN_OBSTACLE.format(
            reason=reason, instance=launcher.instance), f"limitreassign-obstacle-{key}")
    except KankanError as err:
        launcher.log("comment_failed", card=card_id, error=err.message)


def _question_checkout(launcher: Launcher, record: Record) -> bool:
    return record.kind == "question" and launcher.load().question_checkout


def accept(launcher: Launcher, cls: Classification, card: Card, record: Record, data: dict[str, Any]) -> None:
    """Accept a request: preflight the checkout and recheck the board live, then under the conversation lock (a
    question) and the project lock, stop the harness's process tree, recheck the local state and compare-and-swap the operation to ``accepted`` (the
    start of the handover); then save or discard the work, detach the worktree, mark the old checkout for retirement,
    continue the processes and release the card."""
    project = launcher.project
    worktree = project.paths.worktree_root / launcher.instance
    question = _question_checkout(launcher, record)
    branch = None if question else record.branch
    reason = worktrees.handoff_obstacle(project.paths.repo, worktree, branch, None)
    if reason is not None:
        _obstacle(launcher, card.id, data, reason, "worktree")
        return
    cancel = _board_recheck(project, card.id, data)
    if cancel is not None:
        launcher.log("limit_reassign_cancelled", card=card.id, op=data["op"], reason=cancel)
        return
    # suite warden T§5: before the stop barrier, which refuses while the runner, a kankan command, is in the tree
    suitewarden.end_tickets(project.paths, launcher.instance, messages.SUITE_REASSIGNED)
    if record.kind == "question" and record.conversation:
        from kankan import qa
        try:
            with qa.card_conversation_lock(project, card.id, record.conversation, 0):
                accepted, frozen, end = _accept_locked(launcher, card, data, worktree, branch, question)
        except qa.LockBusy:
            launcher.log("limit_reassign_deferred", card=card.id, op=data["op"], reason="conversation busy")
            return
    else:
        accepted, frozen, end = _accept_locked(launcher, card, data, worktree, branch, question)
    if accepted is None:
        return
    _complete(launcher, {**accepted, "card": card.id}, frozen, end)


def _window_end(launcher: Launcher) -> float:
    """The end of a write window starting now (limit-reassign T§2)."""
    return clock.monotonic() + WRITE_WINDOW_SECONDS


@contextlib.contextmanager
def _window(project: Project, end: float) -> Iterator[None]:
    """The bounded write window (limit-reassign T§2): every Git read and board request in the block stops at the
    monotonic time ``end``; a Git write is only refused once it has passed, never cut off once started."""
    with gitutil.deadline(end), project.trello.deadline(end):
        yield


def _freeze(launcher: Launcher, card_id: str, data: dict[str, Any], end: float
            ) -> Optional[list[tuple[int, int | None]]]:
    """The stop barrier on the agent's process tree; None (and a comment) when it cannot be set up now."""
    if launcher.agent is None:
        return []
    frozen, reason = procutil.freeze_tree(launcher.agent.pid, procutil.start_time(launcher.agent.pid),
                                          keep=launcher.adapter.restart_keep, own=launcher.own_children(),
                                          deadline=min(clock.monotonic() + FREEZE_SECONDS, end))
    if reason is not None:
        _obstacle(launcher, card_id, data, reason, "processes")
        return None
    return frozen


def _complete(launcher: Launcher, data: dict[str, Any], frozen: Optional[list[tuple[int, int | None]]],
              end: Optional[float] = None) -> bool:
    """The accepted operation's handover and release, with the old processes stopped until the release is committed
    (a retry stops them again first), within the write window ending at ``end`` (a new one for a retry). A failure
    or the window's end leaves the operation accepted, the card gated and the instance ``limited``: the processes
    continue, then the obstacle is reported, and the next poll goes on from the journal. True when released."""
    card_id = data["card"]
    if end is None:
        end = _window_end(launcher)
    if frozen is None:
        suitewarden.end_tickets(launcher.project.paths, launcher.instance, messages.SUITE_REASSIGNED)
        frozen = _freeze(launcher, card_id, data, end)
        if frozen is None:
            return False
    released = False
    problem: Optional[str] = None
    try:
        with _window(launcher.project, end):
            done = handover(launcher.project, card_id, data)
            if done is not None:
                _mark_retirement(launcher, {**done, "card": card_id})
        if done is None:
            return False
        stopped = frozen
        released = release(launcher, card_id, done["op"], end, on_commit=lambda: procutil.thaw(stopped))
        if not released:
            launcher.log("limit_reassign_release_deferred", card=card_id, op=data["op"])
    except (KankanError, OSError, subprocess.SubprocessError) as err:
        if isinstance(err, KankanError) and err.status == Status.CONFIG_ERROR:
            raise
        problem = getattr(err, "message", None) or str(err)
    finally:
        procutil.thaw(frozen)
    if problem is not None:
        _obstacle(launcher, card_id, data, problem, "handover")
    return released


def _accept_locked(launcher: Launcher, card: Card, data: dict[str, Any], worktree: Path, branch: Optional[str],
                   question: bool) -> tuple[Optional[dict[str, Any]], list[tuple[int, int | None]], float]:
    """Under the project lock: the stop barrier, the live rechecks and the CAS to ``accepted``, all within the write
    window (a recheck cut off by its end, or one that ends past it, defers the request with the processes continued);
    the accepted payload, the processes stopped and the window's end."""
    project = launcher.project
    with project_lock(project.paths):
        end = _window_end(launcher)
        frozen = _freeze(launcher, card.id, data, end)
        if frozen is None:
            return None, [], end
        try:
            try:
                with _window(project, end):
                    cancel = _recheck(launcher, data, worktree, branch)
                    if cancel is None:
                        value, record = _read(project, card.id)
                        assert value is not None and record is not None
                        tip = gitutil.rev(worktree, "HEAD")
                        merge = worktrees.merge_in_progress(worktree)
                if cancel is None and clock.monotonic() >= end:
                    cancel = "the write window ended"
            except (subprocess.TimeoutExpired, KankanError) as err:
                if isinstance(err, KankanError) and err.status != Status.NETWORK_ERROR:
                    raise
                cancel = f"the write window ended: {getattr(err, 'message', None) or err}"
            if cancel is not None:
                procutil.thaw(frozen)
                launcher.log("limit_reassign_cancelled", card=card.id, op=data["op"], reason=cancel)
                return None, [], end
            assert value is not None and record is not None
            disposition = "question" if question else "merge" if merge else "save"
            accepted = {**data, "state": ACCEPTED, "tip": tip, "worktree": str(worktree), "branch": branch,
                        "disposition": disposition, "restore": record.stage in ("review", "integration"),
                        "short": record.short, "accepted_at": clock.iso(clock.now())}
            new = record.evolve(limit_reassign=accepted)
            ops: list[Op] = [Verify(instance_ref(launcher.instance), launcher.held_lease.ref_oid),
                             Update(card_ref(card.id), project.refs.write_blob(new.to_dict()), value.oid)]
            if clock.monotonic() >= end:  # the acceptance never commits past the window
                procutil.thaw(frozen)
                launcher.log("limit_reassign_cancelled", card=card.id, op=data["op"], reason="the write window ended")
                return None, [], end
            if not project.refs.transaction(ops):
                procutil.thaw(frozen)
                return None, [], end
        except BaseException:
            procutil.thaw(frozen)
            raise
    faults.point("limit_reassign_after_accept")
    launcher.log("limit_reassign_accepted", card=card.id, op=data["op"], disposition=disposition, tip=tip)
    return accepted, frozen, end


def _recheck(launcher: Launcher, data: dict[str, Any], worktree: Path, branch: Optional[str]) -> Optional[str]:
    """Under the project lock with the writers stopped, the local conditions (screen, episode, worktree, record,
    lease, integration, a pending answer): the reason to cancel, or None (limit-reassign T§2)."""
    project = launcher.project
    cls = launcher.screen()
    current = episode(launcher)
    if not _stalled(launcher, cls) or current is None or current.get("id") != data["episode"] \
            or cls.limit_resumes > int(current.get("resumes") or 0):
        return "the agent resumed"
    reason = worktrees.handoff_obstacle(project.paths.repo, worktree, branch, None)
    if reason is not None:
        return reason
    value, record = _read(project, data.get("card") or launcher.held_task["card"])
    fresh = payload(record)
    if record is None or fresh is None or fresh["op"] != data["op"] or fresh.get("state") != OFFERED \
            or not _current(record, fresh) or record.session != launcher.held_lease.session:
        return "the assignment changed"
    if _integrated(project, record):
        return "the card was integrated"
    if record.kind == "question" and record.conversation:
        from kankan import qa_answer
        if qa_answer.read_pending(project.paths, record.conversation) is not None:
            return "an answer is being posted"
    return None


def _board_recheck(project: Project, card_id: str, data: dict[str, Any]) -> Optional[str]:
    """Before the project lock and the stop barrier: the live board conditions of the request, or the reason to
    cancel (limit-reassign T§2). The lock does not cover the board (a member may change it right after the
    acceptance too), so a slow board never holds the lock; changes after this read apply after the release."""
    _, record = _read(project, card_id)
    fresh = payload(record)
    if record is None or fresh is None or fresh["op"] != data["op"] or fresh.get("state") != OFFERED:
        return "the assignment changed"
    card = project.board.card(card_id, LIVE)
    if card is None or card.closed or card.list_id != fresh.get("list") \
            or project.cfg.labels["hold"] in card.label_ids:
        return "the card moved or got HOLD"
    item = _find_item(card, fresh)
    if item is None or item.state != "complete":
        return "the request was withdrawn"
    if record.kind == "question" and _closing_question(project, card):
        return "the question was closed or converted"
    if not other_types(project, card, record):
        return "no other type is permitted"
    return None


# ---------------------------------------------------------------------- the worktree handover (limit-reassign T§3)

def handover(project: Project, card_id: str, data: dict[str, Any]) -> Optional[dict[str, Any]]:
    """The Git steps of an accepted operation, each journalled in the record so that a replay goes on from the last
    one: save (and in Review and Integration restore), or discard the merge or the question checkout, then detach.
    None when the operation is no longer current."""
    worktree = Path(data["worktree"])
    branch, tip, op = data.get("branch"), data.get("tip"), data["op"]
    short = data.get("short") or card_id
    if data.get("detached"):
        if branch is not None and worktrees.where_checked_out(project.paths.repo, branch) is not None:
            raise KankanError(Status.NEEDS_RECONCILIATION, f"{branch} was checked out again after the handover")
        _check_final(worktree, branch, data, data.get("head"))
        return data
    if not worktrees.registered_linked(project.paths.repo, worktree):
        raise KankanError(Status.NEEDS_RECONCILIATION, f"{worktree} is no longer a registered worktree")
    if data["disposition"] == "question":
        # the accepted question checkout only: detached at the journalled commit (another checkout is never purged)
        if not worktrees.detached(worktree) or gitutil.rev(worktree, "HEAD") != tip:
            raise KankanError(Status.NEEDS_RECONCILIATION,
                              f"{worktree} is no longer the question checkout at {(tip or '?')[:12]}")
        worktrees.expect_no_operation(worktree, None)
        worktrees.reset_detached(worktree, "HEAD", timeout=worktrees.HANDOFF_TIMEOUT)
    elif data["disposition"] == "merge":
        if not data.get("discarded"):
            assert branch is not None and tip is not None
            worktrees.discard_merge(worktree, branch, tip)
            data = _journal(project, card_id, op, discarded=True) or {}
            if not data:
                return None
    else:
        assert branch is not None and tip is not None
        if "wip" not in data:
            wip = worktrees.save_wip(worktree, branch, tip, SUBJECT.format(short=short), op)
            faults.point("limit_reassign_after_wip")
            data = _journal(project, card_id, op, wip=wip) or {}
            if not data:
                return None
        if data.get("wip") and data.get("restore") and not data.get("restored"):
            restored = worktrees.restore_before_wip(worktree, branch, tip, data["wip"],
                                                    f"Restore the branch before WIP: reassign {short}", op)
            data = _journal(project, card_id, op, restored=restored) or {}
            if not data:
                return None
    expected = final_tip(data)
    if branch is not None and worktrees.current_branch(worktree) == branch:
        assert expected is not None
        worktrees.expect_checkout(worktree, branch, expected)  # a commit made since is never handed over
        worktrees.detach(worktree, timeout=worktrees.HANDOFF_TIMEOUT)
    _check_final(worktree, branch, data, gitutil.rev(worktree, "HEAD"))
    dirty = worktrees.dirty_files(worktree)
    if dirty or worktrees.merge_in_progress(worktree) or not worktrees.detached(worktree):
        raise KankanError(Status.NEEDS_RECONCILIATION,
                          f"the worktree {worktree} is not clean and detached after the handover: {', '.join(dirty)}")
    if branch is not None and worktrees.where_checked_out(project.paths.repo, branch) is not None:
        raise KankanError(Status.NEEDS_RECONCILIATION, f"{branch} is still checked out")
    faults.point("limit_reassign_before_detached_journal")
    return _journal(project, card_id, op, detached=True, head=expected)


def final_tip(data: dict[str, Any]) -> Optional[str]:
    """The commit the handover leaves the card branch (and the detached checkout) at: the restoration, the WIP, or
    the tip accepted (nothing saved, a discarded merge, a question checkout)."""
    return data.get("restored") or data.get("wip") or data.get("tip")


def _check_final(worktree: Path, branch: Optional[str], data: dict[str, Any], head: Optional[str]) -> None:
    """The checkout's ``HEAD`` (``head``) and the card branch are at the operation's final tip: a commit made outside
    the journal is never released (limit-reassign T§3), it is left for reconciliation."""
    expected = final_tip(data)
    found = gitutil.rev(worktree, f"refs/heads/{branch}") if branch is not None else expected
    if expected is None or head != expected or found != expected:
        raise KankanError(Status.NEEDS_RECONCILIATION,
                          f"{branch or worktree} moved to {((found if found != expected else head) or '?')[:12]} "
                          f"instead of {(expected or '?')[:12]} during the handover: left for reconciliation")


def _check_handed_over(worktree: Path, head: Optional[str]) -> None:
    """The old checkout is still as the handover left it (clean, detached, at the journalled ``head``) when the card
    is released, with no Git operation or lock file there; anything else is left for reconciliation."""
    worktrees.expect_no_operation(worktree, None)
    dirty = worktrees.dirty_files(worktree)
    if dirty or worktrees.merge_in_progress(worktree) or not worktrees.detached(worktree) \
            or gitutil.rev(worktree, "HEAD") != head:
        raise KankanError(Status.NEEDS_RECONCILIATION,
                          f"the worktree {worktree} changed after the handover: {', '.join(dirty) or 'HEAD moved'}")


def _mark_retirement(launcher: Launcher, data: dict[str, Any]) -> None:
    """Before the old processes continue: the old checkout to clean when the former conversation is retired."""
    worktree = Path(data["worktree"])
    marker = {"op": data["op"], "card": data.get("card") or launcher.held_task["card"], "worktree": str(worktree),
              "branch": data.get("branch"), "head": data.get("head"), "reflog": worktrees.reflog_length(worktree)}
    recovery = agy_quota_resume.open_record(launcher)
    due = agy_quota_resume.due(recovery) if recovery is not None else None
    if due is not None:
        marker["due"] = due.isoformat()  # agy-quota-resume T§2: the conversation is retired then, without any input

    def put(state: instancestate.InstanceState) -> None:
        current = state.limit_episode or {"id": data["episode"]}
        state.limit_episode = {**current, "retire": marker}
    launcher.update(put)


# ---------------------------------------------------------------------- the release (limit-reassign T§4)

def _labels_to_remove(project: Project, card: Optional[Card], record: Record) -> list[str]:
    """The card's `Resume` labels and, for a task in Implementation, its implementer labels (by type name)."""
    if card is None:
        return []
    from kankan import labels as labels_module
    snap = project.board.snapshot(LIVE)
    found = []
    for label_id in card.label_ids:
        label = snap.labels.get(label_id)
        if label is None:
            continue
        if labels_module.resume_time(label.name) is not None:
            found.append(label_id)
        elif record.stage == "impl" and record.kind == "task" and _type_label(project, label.name):
            found.append(label_id)
    return found


def _type_label(project: Project, name: str) -> bool:
    from kankan import boardsettings
    from kankan.model_catalog import parse_type
    from kankan import labels as labels_module
    adapters = boardsettings.adapters_for(project)
    text = labels_module.implementer_label_type(name)
    if text is None or text.split("-", 1)[0] not in adapters:
        return False
    try:
        parse_type(text, adapters)
    except KankanError:
        return False
    return True


def release(launcher: Launcher, card_id: str, op: str, end: Optional[float] = None,
            on_commit: Optional[Callable[[], None]] = None) -> bool:
    """Release the handed-over card in one ref transaction: the record loses its holder (and in Implementation its
    implementer type), its operation becomes ``released`` with the labels to remove, and the instance ref gets a new
    session (fencing the old conversation's commands; the launcher keeps its lease with the new session). Then the
    launcher drops the task and stays ``limited`` without a card; the board cleanup is the dispatcher's alone (one
    writer, so it never runs twice at once). Everything before the transaction stays within the write window ending
    at ``end``, and the transaction also verifies the card branch at the handover's final commit; ``on_commit`` runs
    as soon as it is committed (the old processes continue before the cleanup that follows)."""
    project = launcher.project
    lease = launcher.held_lease
    if end is None:
        end = _window_end(launcher)
    _, before = _read(project, card_id)
    if before is None:
        return False
    with _window(project, end):  # the board reads stay outside the project lock (limit-reassign T§2)
        card = project.board.card(card_id, LIVE)
        labels = _labels_to_remove(project, card, before)
    session = new_id() + new_id()
    with project_lock(project.paths, timeout=max(0.0, end - clock.monotonic())), _window(project, end):
        value, record = _read(project, card_id)
        data = payload(record)
        if value is None or record is None or data is None or data["op"] != op or data.get("state") != ACCEPTED \
                or not data.get("detached") or record.holder != launcher.instance \
                or (record.stage, record.kind) != (before.stage, before.kind):
            return False
        ref = project.refs.read(instance_ref(launcher.instance))
        if ref is None or ref.oid != lease.ref_oid:
            return False
        branch = data.get("branch")
        if branch and worktrees.where_checked_out(project.paths.repo, branch) is not None:
            return False  # the old processes checked the branch out again: left for reconciliation
        _check_handed_over(Path(data["worktree"]), data.get("head"))
        _check_final(Path(data["worktree"]), branch, data, data.get("head"))
        question = record.kind == "question"
        released = {**data, "state": RELEASED, "labels": labels,
                    "previous": record.holder, "released_at": clock.iso(clock.now())}
        changes: dict[str, Any] = {"holder": None, "assignment": None, "held": None, "session": None,
                                   "holder_type": None, "limit_reassign": released}
        if record.stage == "impl" and record.kind == "task":
            changes["implementer_type"] = None
        if question:
            # limit-reassign T§5: the old conversation goes (its posting journal settled before acceptance); a
            # question whose answers cover every input waits for a new member input
            # (the dispatch check derives the wait from the current inputs against this coverage)
            covered = _covered(project, record)
            answered = _answered(project, record)
            if covered is not None or answered:
                changes["qa_reassigned"] = {"at": released["released_at"], "covered": covered, "answered": answered}
            changes["conversation"] = None
        new = record.evolve(**changes)
        meta = {key: item for key, item in ref.meta.items() if key != "nonce"}
        meta["session"] = session
        instance_oid = project.refs.write_blob(meta)
        ops: list[Op] = [Update(card_ref(card_id), project.refs.write_blob(new.to_dict()), value.oid),
                         Update(instance_ref(launcher.instance), instance_oid, ref.oid)]
        if branch:
            ops.append(VerifyBranch(branch, data["head"]))  # a branch moved since the check is never released
        if clock.monotonic() >= end or not project.refs.transaction(ops):
            return False
        lease.session, lease.ref_oid = session, instance_oid
    if on_commit is not None:
        on_commit()
    if question and record.conversation:
        from kankan import qa
        qa.discard_conversation(project.paths, record.conversation)
    faults.point("limit_reassign_after_release")
    launcher.log("limit_reassign_released", card=card_id, op=op)
    launcher.drop_reassigned_task()
    return True


def _covered(project: Project, record: Record) -> Optional[dict[str, Any]]:
    """The inputs the question's conversation covered (its completed answers, or its first turn's context), kept
    across the reassignment so the replacement's first turn and the dispatch check compare with them."""
    from kankan import qa
    conversation = record.conversation
    if not qa.valid_conversation(conversation):
        return None
    return qa.effective_covered(qa.read_turn(project.paths, conversation))


def _answered(project: Project, record: Record) -> bool:
    """The question's conversation completed an answer: the description is answered, and the replacement is due only
    for inputs its coverage leaves out."""
    from kankan import qa
    conversation = record.conversation
    return qa.valid_conversation(conversation) and qa.answered(project, conversation)


def _work_text(data: dict[str, Any]) -> str:
    branch, short = data.get("branch") or "", data.get("short") or ""
    if data.get("disposition") == "question":
        return messages.LIMIT_REASSIGN_QUESTION
    if data.get("disposition") == "merge":
        return messages.LIMIT_REASSIGN_MERGE
    if data.get("restored"):
        return messages.LIMIT_REASSIGN_RESTORED.format(
            wip=data["wip"], branch=branch, restored=data["restored"],
            phase=messages.PHASE_NAMES.get(str(data.get("stage")), "review"))
    if data.get("wip"):
        return messages.LIMIT_REASSIGN_WIP.format(wip=data["wip"], branch=branch, short=short)
    return messages.LIMIT_REASSIGN_NOTHING


def finish_release(project: Project, card_id: str) -> bool:
    """The board cleanup of a released operation (each effect replayable): the offered item and the recorded labels
    removed, the old holder's title prefix cleared, one comment; then the gate is cleared by compare-and-swap. A card
    that is gone needs no board write. True when the gate was cleared."""
    _, record = _read(project, card_id)
    data = payload(record)
    if record is None or data is None or data.get("state") != RELEASED:
        return False
    card = project.board.card(card_id, LIVE)
    if card is not None:
        item = _find_item(card, data)
        if item is not None:
            project.trello.delete_check_item(data.get("checklist") or _checklist_of(card, item.id) or "", item.id,
                                             card_id=card_id)
        for label_id in data.get("labels") or []:
            if label_id in card.label_ids:
                project.trello.remove_label(card_id, label_id)
        fastpoll_titles.mutate_workflow_title(
            project, card_id, lambda eff: prefix.plain_title(eff) if prefix.plain_title(eff) != eff else None)
        faults.point("limit_reassign_before_comment")
        text = messages.LIMIT_REASSIGN_DONE.format(instance=data.get("previous") or data.get("instance"),
                                                   work=_work_text(data))
        project.trello.comment_once(card_id, text, f"limitreassign-{data['op']}")
    cleared = _clear(project, card_id, data["op"])
    if cleared:
        project.log("limit_reassign_cleaned", card=card_id, op=data["op"])
    return cleared


def converge(project: Project) -> list[str]:
    """The dispatcher's pass before convergence and dispatch: finish the board cleanup of released operations and
    withdraw offers whose assignment ended or whose withdrawal failed (``withdrawing``). An accepted operation is left to its holder's launcher (which completes
    it, also after a restart). Returns the cards whose gate was cleared."""
    from kankan import cards
    cleared: list[str] = []
    for card_id, value in cards.parse_records(project).items():
        if isinstance(value, KankanError):
            continue
        try:
            record = Record.from_blob(value.meta)
        except KankanError:
            continue
        data = payload(record)
        if data is None:
            continue
        try:
            if data.get("state") == RELEASED:
                if finish_release(project, card_id):
                    cleared.append(card_id)
            elif data.get("state") == WITHDRAWING \
                    or (data.get("state") in (OFFERING, OFFERED) and not _current(record, data)):
                withdraw(project, card_id, data)
        except KankanError as err:
            if err.status == Status.CONFIG_ERROR:
                raise
            project.log("limit_reassign_converge_failed", card=card_id, error=err.message)
    return cleared


# ---------------------------------------------------------------------- recovery and retirement (limit-reassign T§4)

def instance_pending(project: Project, instance: str) -> bool:
    """The instance's worktree is still part of a reassignment: an accepted handover of one of its cards, or an old
    checkout marked for retirement. Its worktree is neither removed nor treated as an ordinary dirty worktree."""
    marker = instancestate.load_state(project.paths, instance).limit_episode
    if isinstance(marker, dict) and marker.get("retire") is not None:
        return True
    from kankan import activation
    return any((payload(record) or {}).get("state") == ACCEPTED
               and (payload(record) or {}).get("instance") == instance
               for record in activation.assigned_to(project, instance, ("active", "assigned")))


def drop_retirement(project: Project, instance: str) -> bool:
    """The dispatcher's removal of an instance with no launcher left (limit-reassign T§4, agents T§6.6): nothing
    restarts a cardless instance, so its retirement marker would keep it forever. The marker is cleared under the
    state lock unless an accepted operation names the instance; the old checkout is neither detached nor cleaned, and
    is then judged as any worktree. True when a marker was dropped."""
    from kankan import activation
    if any((payload(record) or {}).get("state") == ACCEPTED and (payload(record) or {}).get("instance") == instance
           for record in activation.assigned_to(project, instance, ("active", "assigned"))):
        return False

    def drop(state: instancestate.InstanceState) -> Optional[dict[str, Any]]:
        current = state.limit_episode
        if not isinstance(current, dict) or current.get("retire") is None:
            return None
        state.limit_episode = None
        return current
    dropped = instancestate.update_state(project.paths, instance, drop)
    if dropped is not None:
        project.log("limit_reassign_retirement_dropped", instance=instance, marker=dropped.get("retire"))
    return dropped is not None


def recover(launcher: Launcher) -> None:
    """At the launcher's start, before the held task resumes: an accepted operation of a card this instance holds is
    completed (its old processes were ended by the occupation), and an old checkout marked for retirement is
    cleaned. An operation that cannot be completed stops the start (NEEDS_RECONCILIATION): the held task never
    resumes on a card being given away, and the next start tries again."""
    from kankan import activation
    project = launcher.project
    for record in activation.assigned_to(project, launcher.instance, ("active", "assigned")):
        data = payload(record)
        if data is None or data.get("state") != ACCEPTED or data.get("instance") != launcher.instance:
            continue
        if not _complete(launcher, {**data, "card": record.card}, []):
            _, fresh = _read(project, record.card)
            still = payload(fresh)
            if still is None or still.get("state") != ACCEPTED or still.get("instance") != launcher.instance:
                continue  # completed or ended meanwhile: nothing pending
            launcher.log("limit_reassign_recovery_failed", card=record.card, op=data["op"])
            raise KankanError(Status.NEEDS_RECONCILIATION, messages.RECONCILE_REASSIGN_PENDING.format(
                short=record.short, instance=launcher.instance, state=ACCEPTED))
    current = episode(launcher)
    if current is not None and current.get("retire") is not None:
        # the occupation ended the old agent tree; a checkout that cannot be cleaned stops the start, marker kept
        _clean_retired(launcher, current["retire"])
    _set_episode(launcher, None)  # a new process: a new episode when it is limited again


def _clean_retired(launcher: Launcher, marker: dict[str, Any]) -> None:
    """The old checkout after its conversation ended: detached again if the old conversation checked the card branch
    out (its commits stay, the movement is logged), then its tracked changes and untracked non-ignored files cleared."""
    project = launcher.project
    worktree = Path(marker["worktree"])
    if not worktrees.registered_linked(project.paths.repo, worktree):
        return
    branch = marker.get("branch")
    if branch and worktrees.current_branch(worktree) == branch:
        launcher.log("limit_reassign_branch_reclaimed", branch=branch, head=gitutil.rev(worktree, "HEAD"))
        worktrees.detach(worktree)
    if worktrees.reflog_length(worktree) != marker.get("reflog"):
        launcher.log("limit_reassign_old_checkout_moved", head=gitutil.rev(worktree, "HEAD"))
    worktrees.clean_detached(worktree)  # refuses a checkout that is not detached
    dirty = worktrees.dirty_files(worktree)
    if dirty or worktrees.merge_in_progress(worktree):
        raise KankanError(Status.NEEDS_RECONCILIATION,
                          f"the old checkout {worktree} is not clean after its retirement: {', '.join(dirty)}")


def retire(launcher: Launcher) -> None:
    """The stalled conversation of a card given away resumed (or hit a new limit after resuming): its process tree is
    ended, the old checkout cleaned, team review leftovers removed, and a fresh agent starts without a card."""
    if pending(launcher) is not None:
        return  # not released yet: the conversation is retired only once the card has gone (``poll`` completes it)
    current = episode(launcher)
    marker = (current or {}).get("retire")
    launcher.log("limit_reassign_retiring", card=(marker or {}).get("card"))
    agent = launcher.agent
    survivors: list[int] = []
    # strong-weak T§6.4: the stalled conversation's partners (none is active once the stop barrier let the
    # acceptance through) end first, and the retired task's attempt directories go
    partners.end_other_tasks(launcher.project.paths, launcher.instance, keep=None)
    suitewarden.end_tickets(launcher.project.paths, launcher.instance, messages.SUITE_REASSIGNED)
    if agent is not None:
        survivors = procutil.terminate_agent_tree(agent.pid, procutil.start_time(agent.pid),
                                                  grace=launcher.kill_grace(), keep=launcher.adapter.restart_keep,
                                                  own=set())
        agent.poll()
    failure = f"processes {', '.join(map(str, survivors))} survived" if survivors else None
    if failure is None and marker is not None:
        try:
            _clean_retired(launcher, marker)
        except (KankanError, OSError, subprocess.SubprocessError) as err:
            if isinstance(err, KankanError) and err.status == Status.CONFIG_ERROR:
                raise
            failure = getattr(err, "message", None) or str(err)
    if failure is not None:
        # no fresh agent while an old writer may live or the old checkout is not clean: the launcher fails (alert,
        # exit 2) and its supervisor restarts it within its restart limit; the occupation ends the old tree and the
        # start cleans the marked checkout first (``recover``)
        launcher.log("limit_reassign_retire_failed", error=failure)
        raise KankanError(Status.NEEDS_RECONCILIATION, messages.LIMIT_REASSIGN_RETIRE_FAILED.format(
            instance=launcher.instance, reason=failure))
    launcher.remove_teamreview()
    _set_episode(launcher, None)
    launcher.resume_label = launcher.resume_window = None
    launcher.restart_fresh()
