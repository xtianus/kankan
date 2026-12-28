"""Answers and handoffs of question cards (workflow technical §11.4-§11.6): splitting long texts into parts, the answer journal (``pending.json``), ``answer``, ``handoff``,
``make-task``, the commit check and the completion of a journal after a crash (``complete_pending``).

Lock order: the conversation lock, then the project lock, then the instance-state lock (workflow T§3.4). The project
lock is never held while parts are posted: each part is posted after a live read of the card and of its record, under
the conversation lock only; each project lock hold is one record write or one transition."""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, List, Optional, Tuple, cast

from kankan import faults, gitutil
from kankan.boardreader import LIVE
from kankan.config import atomic_write_json, project_lock, read_json
from kankan.errors import KankanError, Status
from kankan.refstore import Update, card_ref
from kankan.trello import COMMENT_MAX, Card, comment_text
from kankan import cards, checklists, instancestate, labels, messages, notify, qa, worktrees
from kankan.cards import Record

if TYPE_CHECKING:
    from kankan.config import Paths
    from kankan.instances import Lease
    from kankan.project import Project

# the marker prefix of each kind: ``kankan:qa-<conversation>-<turn>-<i>``, ``kankan:qh-…``
KINDS = {"answer": "qa", "handoff": "qh"}
SIGNALS = {"answer": "waiting", "handoff": "done"}  # agents T§5.3
LOCK_TIMEOUT = qa.CONVERSATION_LOCK_TIMEOUT
# reflog actions that create commits (``git reflog`` subjects such as ``commit (amend): …``), workflow T§11.5
_COMMIT_ACTIONS = {"commit", "merge", "cherry-pick", "revert", "rebase", "am", "pull"}
RELEASED: dict[str, Any] = {"holder": None, "assignment": None, "held": None, "session": None, "holder_type": None}


@dataclass
class Holding:
    """Who acts on the conversation: the instance's lease (an agent command's, or its launcher's after a restart) and
    the task of the instance state it acts for."""
    project: Project
    lease: Lease
    task: dict[str, Any]

    @property
    def conversation(self) -> str:
        return str(self.task.get("conversation") or "")

    @property
    def card_id(self) -> str:
        return str(self.task["card"])

    @property
    def worktree(self) -> Path:
        return self.project.paths.worktree_root / self.lease.instance

    def record(self) -> Optional[Record]:
        return qa.record_of(self.project, self.card_id)

    def ours(self, record: Optional[Record] = None) -> bool:
        return qa.ours(record if record is not None else self.record(), self.lease.instance, self.lease.session,
                       self.conversation)

    def ended(self) -> KankanError:
        return qa.ended(self.task)


# ---------------------------------------------------------------------- parts (workflow T§11.4)

class _TooFewOpIds(Exception):
    """``chunks`` needs more op-ids than it was given."""


def _units(text: str) -> int:
    """A text's length as Trello counts it: UTF-16 code units (a character outside the BMP counts twice)."""
    return len(text.encode("utf-16-le")) // 2


def _fit(rest: str, budget: int) -> int:
    """The number of leading characters of ``rest`` whose UTF-16 length is at most ``budget``."""
    if _units(rest[:budget]) <= budget:
        return min(budget, len(rest))
    used = 0
    for index, ch in enumerate(rest):
        used += 2 if ord(ch) > 0xFFFF else 1
        if used > budget:
            return index
    return len(rest)


def _cut(rest: str, limit: int) -> Tuple[int, int]:
    """Where to split ``rest`` so the head has at most ``limit`` characters: ``(end of head, separator length)``, at
    the last blank line, else the last newline, else a hard cut."""
    for separator in ("\n\n", "\n"):
        index = rest.rfind(separator, 1, limit + len(separator))
        if index > 0:
            return index, len(separator)
    return limit, 0


def chunks(text: str, *, mention: str, op_ids: List[str], note: str = "") -> List[str]:
    """The comment texts of ``text``: each ``trello.comment_text(part, op_ids[i])`` is at most ``COMMENT_MAX``
    characters as Trello counts them (UTF-16 code units). A text that fits is one comment without a prefix; a longer
    one is split at paragraph boundaries, then lines, then characters, each part with its ``k/n`` prefix. Only the
    last part carries ``mention`` and then ``note`` (each after a blank line: the cache note, counted in the budget).
    ``usage_error`` for an empty text; ``_TooFewOpIds`` when ``op_ids`` has fewer entries than the parts."""
    text = text.rstrip()
    if not text.strip():
        raise KankanError(Status.USAGE_ERROR, messages.QA_EMPTY)
    tail = (f"\n\n{mention}" if mention else "") + (f"\n\n{note}" if note else "")
    if _units(comment_text(text + tail, op_ids[0])) <= COMMENT_MAX:
        return [text + tail]
    digits = len(str(len(op_ids)))
    reserve = f"{'9' * digits}/{'9' * digits}\n\n"  # room for the longest prefix ``k/n``
    pieces: List[str] = []
    rest = text
    while True:
        if len(pieces) >= len(op_ids):
            raise _TooFewOpIds()
        op_id = op_ids[len(pieces)]
        last_budget = COMMENT_MAX - _units(comment_text(reserve + tail, op_id))
        size = _units(rest)
        if size <= last_budget:
            pieces.append(rest)
            break
        budget = COMMENT_MAX - _units(comment_text(reserve, op_id))
        if budget <= 0 or last_budget <= 0:
            raise KankanError(Status.INTERNAL_ERROR, messages.QA_NO_ROOM)
        end, skip = _cut(rest, _fit(rest, budget if size > budget else last_budget))
        pieces.append(rest[:end])
        rest = rest[end + skip:]
    count = len(pieces)
    return [f"{index}/{count}\n\n{piece}" + (tail if index == count else "")
            for index, piece in enumerate(pieces, 1)]


def op_id(kind: str, conversation: str, turn: str, index: int) -> str:
    return f"{KINDS[kind]}-{conversation}-{turn}-{index}"


def plan(text: str, mention: str, kind: str, conversation: str, turn: str, note: str = "") -> Tuple[List[str], List[str]]:
    """The part texts and their op-ids."""
    count = len(text) // 8000 + 2
    while True:
        ops = [op_id(kind, conversation, turn, index) for index in range(1, count + 1)]
        try:
            pieces = chunks(text, mention=mention, op_ids=ops, note=note)
        except _TooFewOpIds:
            count *= 2
            continue
        return pieces, ops[:len(pieces)]


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


# ---------------------------------------------------------------------- the journal (workflow T§11.4)

def _pending_path(paths: Paths, conversation: str) -> Path:
    return qa.conversation_dir(paths, conversation) / "pending.json"


def read_pending(paths: Paths, conversation: str) -> Optional[dict[str, Any]]:
    """``pending.json``: ``kind``, ``turn``, ``hash``, ``conversation``, ``card``, ``instance``, the turn's ``inputs``
    and ``context``, the planned ``chunks`` and their ``ops``, the comment IDs already ``posted``; None when no
    operation is pending."""
    return cast("dict[str, Any] | None", read_json(_pending_path(paths, conversation), None))


def _save_pending(paths: Paths, pending: dict[str, Any]) -> None:
    atomic_write_json(_pending_path(paths, pending["conversation"]), pending)


def _drop_pending(paths: Paths, conversation: str) -> None:
    try:
        os.unlink(_pending_path(paths, conversation))
    except FileNotFoundError:
        pass


def _completed(turn_data: dict[str, Any], kind: Optional[str]) -> Optional[dict[str, Any]]:
    """The operation of ``kind`` completed in the current turn (recorded in ``turn.json``), if any."""
    entries: list[dict[str, Any]] = turn_data.get("completed") or []
    return next((entry for entry in entries if entry.get("kind") == kind), None)


# ---------------------------------------------------------------------- checks (workflow T§11.4, skills T§5.2)

def _bound(holding: Holding) -> None:
    """The record still names this holding's conversation and the instance state still has its task."""
    project = holding.project
    if not holding.ours():
        qa.drop_orphan(project, holding.card_id, holding.conversation)
        raise holding.ended()
    current = instancestate.load_state(project.paths, holding.lease.instance).task or {}
    if current.get("id") != holding.task.get("id") or current.get("conversation") != holding.conversation:
        raise holding.ended()
    cards._check_lease(project, holding.lease.actor())


def check_checkout(holding: Holding, turn: str) -> dict[str, Any]:
    """Under the conversation lock: the binding, the turn token, a checkout without changes and ``HEAD`` at the
    recorded integration commit (``needs_action``, saying how to restore it), after a live read of the card (a card
    that left `Implementation` or got `HOLD` is ``not_owner`` first). Returns ``turn.json``."""
    _live_card(holding)
    turn_data = qa.read_turn(holding.project.paths, holding.conversation) or {}
    if not turn or turn_data.get("token") != turn:
        raise KankanError(Status.NEEDS_ACTION, messages.QA_STALE_TURN.format(turn=turn),
                          {"turn": turn, "current": turn_data.get("token")})
    dirty = worktrees.dirty_files(holding.worktree)
    if dirty:
        raise KankanError(Status.NEEDS_ACTION, messages.QA_DIRTY.format(files=", ".join(dirty)), {"files": dirty})
    integration = turn_data.get("integration") or holding.task.get("integration")
    if integration and gitutil.rev(holding.worktree, "HEAD") != integration:
        raise KankanError(Status.NEEDS_ACTION, messages.QA_HEAD_MOVED.format(integration=integration),
                          {"integration": integration})
    return turn_data


def _live_card(holding: Holding) -> Card:
    """A live read of the card: still in `Implementation`, open, on this board and without `HOLD`, and the record
    still the holding's (``not_owner`` otherwise: a late part is never posted)."""
    project = holding.project
    cfg = project.cfg
    card = project.board.card(holding.card_id, LIVE)
    if card is None or card.closed or card.board_id != cfg.board_id or card.list_id != cfg.lists["impl"] \
            or cfg.labels["hold"] in card.label_ids:
        raise holding.ended()
    _bound(holding)
    return card


# ---------------------------------------------------------------------- posting (workflow T§11.4)

def _post_parts(holding: Holding, pending: dict[str, Any]) -> List[str]:
    """Post the parts not yet posted, each after a live read (``_live_card``); ``comment_once`` skips a part already
    posted before a crash."""
    project = holding.project
    for index, (piece, op) in enumerate(zip(pending["chunks"], pending["ops"])):
        if index < len(pending["posted"]):
            continue
        _live_card(holding)
        comment = project.trello.comment_once(holding.card_id, piece, op)
        pending["posted"].append(comment.id)
        _save_pending(project.paths, pending)
        faults.point("v2_qa_after_part")
    return list(pending["posted"])


def _post(holding: Holding, text: str, turn: str, kind: str, note: str) -> Tuple[List[str], bool]:
    """Under the conversation lock (held by the caller): the checks, the journal, the parts not yet posted. Returns the
    posted comment IDs and whether this operation had already completed in this turn."""
    project = holding.project
    conversation = holding.conversation
    turn_data = check_checkout(holding, turn)
    digest = text_hash(text)
    done = _completed(turn_data, kind)
    if done is not None:
        if done.get("hash") != digest:
            raise KankanError(Status.NEEDS_ACTION, messages.QA_ALREADY_POSTED.format(kind=kind))
        return list(done.get("posted") or []), True
    pending = read_pending(project.paths, conversation)
    if pending is not None and pending.get("turn") != turn:
        # an older turn's operation that was never completed: completed first, never dropped
        _complete_locked(holding, pending, turn_data, signal=False)
        _bound(holding)
        pending = None
    if pending is not None and (pending.get("kind"), pending.get("hash")) != (kind, digest):
        raise KankanError(Status.NEEDS_ACTION, messages.QA_PENDING_OTHER.format(kind=pending.get("kind")))
    if pending is None:
        if not text.strip():
            raise KankanError(Status.USAGE_ERROR, messages.QA_EMPTY)
        pieces, ops = plan(text, notify.mention(project, holding.card_id), kind, conversation, turn, note)
        pending = {"kind": kind, "turn": turn, "hash": digest, "conversation": conversation, "card": holding.card_id,
                   "instance": holding.lease.instance, "inputs": turn_data.get("inputs") or {},
                   "context": turn_data.get("context"), "chunks": pieces, "ops": ops, "posted": []}
        _save_pending(project.paths, pending)
    return _post_parts(holding, pending), False


def post(holding: Holding, turn: str, text: str, kind: str = "answer", note: str = "") -> List[str]:
    """Post an answer (``kind="answer"``) or a handoff summary: the checks, the journal, the parts. Returns the comment
    IDs of every part; the completion (coverage, transition, signal) is ``run``'s."""
    _precheck(holding)
    with qa.card_conversation_lock(holding.project, holding.card_id, holding.conversation, LOCK_TIMEOUT):
        return _post(holding, text, turn, kind, note)[0]


def _precheck(holding: Holding) -> None:
    if not qa.valid_conversation(holding.task.get("conversation")) or not holding.ours():
        raise holding.ended()  # before the conversation lock, so an ended conversation is not re-created


# ---------------------------------------------------------------------- completion

def _record_completed(project: Project, pending: dict[str, Any]) -> None:
    """Record the operation in ``turn.json`` (a repeated command of this turn finds it), then delete
    ``pending.json``."""
    conversation = pending["conversation"]
    turn_data = qa.read_turn(project.paths, conversation) or {}
    if turn_data.get("token") == pending["turn"]:
        completed = [entry for entry in turn_data.get("completed") or [] if entry.get("kind") != pending["kind"]]
        completed.append({"kind": pending["kind"], "hash": pending["hash"], "posted": pending["posted"]})
        turn_data["completed"] = completed
        qa.write_turn(project.paths, conversation, turn_data)
    _drop_pending(project.paths, conversation)


def handed_off(record: Optional[Record], posted: List[str]) -> bool:
    """The handoff transition of these summary comments happened (the record carries them as its ``handoff``)."""
    return record is not None and record.kind == "task" and (record.handoff or {}).get("comments") == list(posted)


def drop_question_marks(project: Project, card: Card) -> None:
    """The `question` label and the `Question done` item removed (workflow T§11.6); a `Workflow` checklist and an
    `integration:` label stay. The caller holds the project lock."""
    if project.cfg.labels["question"] in card.label_ids:
        project.trello.remove_label(card.id, project.cfg.labels["question"])
    for checklist in card.checklists:
        if checklist.name == checklists.USER_COMMANDS:
            for item in checklist.items:
                if item.name.strip() == checklists.QUESTION_DONE:
                    project.trello.delete_check_item(checklist.id, item.id, card_id=card.id)


def handoff_stage(project: Project) -> str:
    """Workflow T§11.6: `Normalization` (top) when normalization is used and the list is open, else `Analysis`."""
    cfg = project.cfg
    if not cfg.normalization or not cfg.lists.get("normalization"):
        return "analysis"
    found = project.board.snapshot(LIVE).lists.get(cfg.lists["normalization"])
    return "normalization" if found is not None and not found.closed else "analysis"


def _handoff_transition(holding: Holding, posted: List[str]) -> str:
    """The handoff, in one project lock hold: a live read of the card (still in `Implementation`, without `HOLD`),
    the `question` label and `Question done` removed, then the transition (``kind=task``, ``conversation`` cleared,
    ``handoff`` the summary's comment IDs, the instance released) to the top of `Normalization` or the bottom of
    `Analysis`. Returns the stage."""
    project = holding.project
    stage = handoff_stage(project)
    with project_lock(project.paths):
        card = _live_card(holding)
        value = project.refs.read(card_ref(holding.card_id))
        record = holding.record()
        if value is None or record is None:
            raise holding.ended()
        drop_question_marks(project, card)
        faults.point("v2_qa_after_handoff_marks")
        new = record.evolve(stage=stage, kind="task", conversation=None, handoff={"comments": list(posted)},
                            **RELEASED)
        cards.transition(project, holding.lease.actor(), card, value, new, None, "handoff")
    project.log("qa_handoff", instance=holding.lease.instance, card=holding.card_id,
                conversation=holding.conversation, stage=stage, comments=list(posted))
    return stage


def _finish(holding: Holding, pending: dict[str, Any], *, signal: bool) -> None:
    """After the parts, the caller holding the conversation lock: for an answer, the coverage written into
    ``turn.json`` (the binding checked under the project lock); for a handoff, its transition (skipped when it already
    happened). Then the signal (only for the current turn), the completion record, and the commit check."""
    project = holding.project
    conversation = pending["conversation"]
    if pending["kind"] == "answer":
        with project_lock(project.paths):
            _bound(holding)
            turn_data = qa.read_turn(project.paths, conversation) or {}
            faults.point("v2_qa_before_covered")
            covered = qa.coverage(turn_data.get("covered"), qa.Inputs.from_dict(pending.get("inputs")),
                                  qa.Inputs.from_dict(pending["context"]) if pending.get("context") else None)
            if covered != turn_data.get("covered"):
                turn_data["covered"] = covered
                qa.write_turn(project.paths, conversation, turn_data)
                project.log("qa_answered", instance=holding.lease.instance, card=holding.card_id,
                            conversation=conversation, turn=pending["turn"], covered=covered)
            faults.point("v2_qa_after_covered")
    elif not handed_off(holding.record(), pending["posted"]):
        _handoff_transition(holding, pending["posted"])
    else:
        cards._check_lease(project, holding.lease.actor())  # the transition happened earlier
    current = (qa.read_turn(project.paths, conversation) or {}).get("token") == pending["turn"]
    committed = commit_check(holding, pending["kind"])
    if signal and current:
        # only the current turn is signalled: an older turn is over, its signal would replace a newer one
        instancestate.write_signal(project.paths, holding.lease.instance, holding.task["id"], SIGNALS[pending["kind"]],
                                   {"turn": pending["turn"], "comments": list(pending["posted"]),
                                    "committed": committed})
        faults.point("v2_qa_after_signal")
    _record_completed(project, pending)


def run(holding: Holding, turn: str, text: str, kind: str) -> dict[str, Any]:
    """``answer`` or ``handoff``: the parts posted, then the completion. The cache note ends an answer's last part
    (computed mid-turn, workflow T§20.4)."""
    project = holding.project
    _precheck(holding)
    note = cache_note(holding) if kind == "answer" else ""
    with qa.card_conversation_lock(project, holding.card_id, holding.conversation, LOCK_TIMEOUT):
        ids, done = _post(holding, text, turn, kind, note)
        if not done:
            if kind == "handoff":
                faults.point("v2_qa_after_handoff_summary")
            pending = read_pending(project.paths, holding.conversation)
            if pending is None:  # saved by _post
                raise KankanError(Status.INTERNAL_ERROR, "no pending operation after posting")
            _finish(holding, pending, signal=True)
    result: dict[str, Any] = {"card": holding.card_id, "turn": turn, "comments": ids}
    if kind == "handoff":
        result["stage"] = (holding.record() or Record(card="", short="", stage="")).stage
    return result


def cache_note(holding: Holding) -> str:
    """The cache note of an answer's last part, computed mid-turn (workflow T§20.4)."""
    from kankan import boardsettings, promptcache
    try:
        adapter = boardsettings.adapters_for(holding.project)[holding.lease.harness]
        return promptcache.note_text(holding.project, holding.lease.instance, adapter, mid_turn=True)
    except (KankanError, KeyError) as err:
        holding.project.log("cache_note_failed", instance=holding.lease.instance, error=str(err))
        return ""


def complete_pending(project: Project, conversation: str, *, lease: Lease, task: dict[str, Any],
                     signal: bool = False, timeout: float = LOCK_TIMEOUT) -> Optional[str]:
    """Complete the journal of ``conversation`` (workflow T§11.4): after a crash (the next launcher, or the next
    ``answer``), the parts not yet posted, then the completion. A handoff whose transition already happened only
    completes its record. An operation of an older turn is completed without a signal. Returns the completed kind
    when it concerns the current turn, ``"handoff"`` for any completed handoff (the conversation is over), else None.
    ``not_owner`` when the conversation ended; ``qa.LockBusy`` when the lock is not taken within ``timeout`` (a
    command is still posting)."""
    if not qa.valid_conversation(conversation) or not _pending_path(project.paths, conversation).exists():
        return None
    holding = Holding(project, lease, {**task, "conversation": conversation})
    with qa.card_conversation_lock(project, holding.card_id, conversation, timeout):
        pending = read_pending(project.paths, conversation)
        if pending is None:
            return None
        turn_data = qa.read_turn(project.paths, conversation) or {}
        kind = _complete_locked(holding, pending, turn_data, signal=signal)
        current = turn_data.get("token") == pending.get("turn")
        return kind if kind is not None and (current or kind == "handoff") else None


def _complete_locked(holding: Holding, pending: dict[str, Any], turn_data: dict[str, Any], *,
                     signal: bool) -> Optional[str]:
    """Under the conversation lock: complete ``pending`` (the remaining parts, then the completion); None when it had
    already completed (``turn.json`` records it) and is only removed."""
    project = holding.project
    conversation = pending["conversation"]
    done = _completed(turn_data, pending.get("kind"))
    if turn_data.get("token") == pending.get("turn") and done is not None and done.get("hash") == pending.get("hash"):
        project.log("qa_pending_dropped", card=holding.card_id, conversation=conversation, turn=pending.get("turn"))
        _drop_pending(project.paths, conversation)
        return None
    if not (pending["kind"] == "handoff" and handed_off(holding.record(), pending["posted"])):
        _post_parts(holding, pending)
    _finish(holding, pending, signal=signal and turn_data.get("token") == pending.get("turn"))
    project.log("qa_pending_completed", instance=holding.lease.instance, card=holding.card_id,
                conversation=conversation, kind=pending["kind"], turn=pending["turn"])
    return cast(str, pending["kind"])


# ---------------------------------------------------------------------- the commit check (workflow T§11.5)

def commit_check(holding: Holding, kind: str = "answer") -> bool:
    """After a turn (``answer``, ``handoff``, the agent's turn ending): the checkout's ``HEAD`` against the recorded
    integration commit, and the commit-creating entries of its ``HEAD`` reflog since the recorded length (a commit
    amended or reset away is still seen). A commit sets `Error` (cause ``qa_commit``), one comment per conversation and
    ``HEAD``; the recorded length advances so each commit is reported once. The caller holds the conversation lock.
    True when a commit was found now."""
    project = holding.project
    conversation = holding.conversation
    turn_data = qa.read_turn(project.paths, conversation)
    if turn_data is None or not (holding.worktree / ".git").exists():
        return False
    integration = turn_data.get("integration") or holding.task.get("integration")
    recorded = turn_data.get("reflog")
    baseline = int(recorded if recorded is not None else holding.task.get("reflog") or 0)
    head = gitutil.rev(holding.worktree, "HEAD")
    subjects = worktrees.reflog_subjects(holding.worktree)
    newer = subjects[:max(0, len(subjects) - baseline)]  # newest first
    created = any(s.split(":", 1)[0].split(" ", 1)[0] in _COMMIT_ACTIONS for s in newer)
    moved = bool(integration) and head != integration and head != turn_data.get("reported")
    if not created and not moved:
        return False
    text = (messages.QA_COMMITTED_HANDOFF if kind == "handoff" else messages.QA_COMMITTED).format(
        instance=holding.lease.instance)
    try:
        labels.set_label(project, holding.card_id, project.cfg.labels["error"], "qa_commit",
                         instancestate.Store(project.paths, holding.lease.instance), comment=text,
                         op_id=f"qacommit-{conversation}-{head}",
                         attribution=cards.error_attribution(project, text, instance=holding.lease.instance,
                                                             task=holding.task, worktree=holding.worktree))
    except KankanError as err:
        project.log("label_failed", card=holding.card_id, error=err.message)
        return True
    current = qa.read_turn(project.paths, conversation)
    if current is not None:
        current.update(reflog=len(subjects), reported=head)
        qa.write_turn(project.paths, conversation, current)
    project.log("qa_commit", instance=holding.lease.instance, card=holding.card_id, conversation=conversation,
                head=head)
    return True


def turn_ended(project: Project, lease: Lease, task: dict[str, Any]) -> Optional[str]:
    """The launcher saw the agent's turn end (workflow T§11.4, §11.5): the journal of the turn completed when a command
    left it (the lock only tried: a command still posting completes it itself), then the commit check. Returns the
    completed kind of the current turn, if any."""
    conversation = str(task.get("conversation") or "")
    if not qa.valid_conversation(conversation):
        return None
    holding = Holding(project, lease, task)
    try:
        kind = complete_pending(project, conversation, lease=lease, task=task, timeout=0)
        if kind == "handoff":
            return kind
        with qa.card_conversation_lock(project, holding.card_id, conversation, 0):
            if holding.ours():
                commit_check(holding)
        return kind
    except KankanError as err:
        project.log("qa_turn_end_failed", instance=lease.instance, card=holding.card_id, status=err.status.value,
                    error=err.message)
        return None


# ---------------------------------------------------------------------- make-task (workflow T§11.6)

def make_task(holding: Holding, turn: str) -> dict[str, Any]:
    """``kankan make-task --turn <t>``: the question becomes a task for a requested non-code file, kept by this
    instance in the same agent conversation. Under the conversation lock: the checks of ``answer``; under the project
    lock: the `question` label and `Question done` removed, the card branch created or reused from the card's
    integration branch and checked out in this worktree (``activation.prepare``), the implementer label, the record
    (``kind=task``, ``conversation`` cleared, ``implementer_type``, ``claim_order`` when missing), and last the task in
    the instance state (``kind=task``, the branch; the question checkout flag cleared). The conversation directory is
    discarded on release of the lock."""
    from kankan import activation, dispatcher
    project = holding.project
    _precheck(holding)
    with qa.card_conversation_lock(project, holding.card_id, holding.conversation, LOCK_TIMEOUT):
        check_checkout(holding, turn)
        snap = project.board.snapshot(LIVE)  # the label names, read outside the project lock (WT§3.4)
        with project_lock(project.paths):
            card = _live_card(holding)
            value = project.refs.read(card_ref(holding.card_id))
            record = holding.record()
            if value is None or record is None:
                raise holding.ended()
            names = [snap.labels[label].name for label in card.label_ids if label in snap.labels]
            prepared = activation.prepare(project, holding.lease, card, record.evolve(kind="task", conversation=None),
                                          holding.worktree, names)
            if isinstance(prepared, activation.Failure):
                raise KankanError(Status.NEEDS_RECONCILIATION, prepared.comment, {"cause": prepared.cause})
            drop_question_marks(project, card)
            holder_type = record.holder_type or holding.lease.type
            changes: dict[str, Any] = dict(prepared, kind="task", conversation=None, implementer_type=holder_type)
            if record.claim_order is None:
                records = {found.card: found for found in _records(project)}
                changes.update(claim_order=dispatcher.next_claim(project, records), claim_assignment=record.assignment)
            new = record.evolve(**changes)
            oid = project.refs.write_blob(new.to_dict())
            if not project.refs.transaction([*cards._verify(holding.lease.actor()),
                                             Update(card_ref(holding.card_id), oid, value.oid)]):
                cards._check_lease(project, holding.lease.actor())
                raise holding.ended()
            faults.point("v2_qa_after_make_task_tx")
            task_id = holding.task["id"]

            def put(state: instancestate.InstanceState) -> None:
                if state.task and state.task.get("id") == task_id:
                    for key in ("conversation", "turn", "integration", "reflog", "question_label_removed",
                                "label_prompted"):
                        state.task.pop(key, None)
                    state.task.update(kind="task", branch=new.branch, integration_branch=new.integration_branch)
                state.question_checkout = False
            instancestate.update_state(project.paths, holding.lease.instance, put)
        from kankan import costs  # card-cost T§3.3: from here on the task's own phase
        costs.guard(project.paths, "begin", holding.card_id, costs.begin, project.paths,
                    {**holding.task, "kind": "task"}, holding.lease.instance, holding.lease.harness, os.environ)
        try:  # after the project lock: the label's board read (WT§3.4)
            activation.implementer_label(project, holding.card_id, holder_type)
        except KankanError as err:
            project.log("label_failed", card=holding.card_id, error=err.message)
        try:
            project.trello.comment_once(holding.card_id, messages.QA_MADE_TASK.format(
                instance=holding.lease.instance, branch=new.branch), f"maketask-{holding.conversation}")
        except KankanError as err:
            project.log("comment_failed", card=holding.card_id, error=err.message)
    project.log("qa_made_task", instance=holding.lease.instance, card=holding.card_id, branch=new.branch)
    return {"card": holding.card_id, "kind": "task", "branch": new.branch, "step": "implement"}


def _records(project: Project) -> List[Record]:
    found = []
    for value in cards.parse_records(project).values():
        if isinstance(value, KankanError):
            continue
        try:
            found.append(Record.from_blob(value.meta))
        except KankanError:
            continue
    return found


__all__ = ["Holding", "chunks", "commit_check", "complete_pending", "handed_off", "make_task", "plan", "post",
           "read_pending", "run", "text_hash", "turn_ended"]
