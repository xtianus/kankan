"""Question cards in implementation instances (workflow technical §11): the
conversation of a question card (its directory ``<gcd>/kankan/conversations/<conversation>/`` with ``turn.json``,
``pending.json`` and ``lock``), the checkout, the inputs and what is new, and the turns.
Conversations run in implementation instances on the card record's ``conversation``.

Lock order (workflow T§3.4): the conversation lock (``lock``) before the project lock, before the instance-state
lock. A deletion of a conversation directory only tries the conversation lock (``discard_conversation``), so it may
run under the project lock; an operation holding the conversation lock deletes the directory on release when no
record names the conversation any more (``card_conversation_lock``)."""

from __future__ import annotations

import contextlib
import fcntl
import os
import re
import secrets
import shutil
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, Iterator, List, Optional, Tuple, TypeGuard, cast

from kankan import auditlog, clock, faults, gitutil
from kankan.boardreader import LIVE, Freshness, max_age
from kankan.config import Paths, atomic_write_json, read_json
from kankan.errors import KankanError, Status
from kankan.refstore import card_ref
from kankan.trello import MARKER_PREFIX, Card, Comment
from kankan import deps, dirtyworktree, instancestate, messages, notify, worktrees
from kankan.cards import Record
from kankan.screenwatch import KEYS_LINE

if TYPE_CHECKING:
    from kankan.instances import Lease
    from kankan.launcher import Launcher
    from kankan.project import Project

# A conversation ID is lowercase hex (16 characters, ``new_conversation``): it names a directory and is part of the
# comment markers ``kankan:qa-<conversation>-<turn>-<i>``, so it never contains a separator.
_CONVERSATION = re.compile(r"^[0-9a-f]{8,64}$")
CONVERSATIONS_DIR = "conversations"


# ---------------------------------------------------------------------- conversation directories (workflow T§11.3)

def valid_conversation(conversation: Any) -> TypeGuard[str]:
    return isinstance(conversation, str) and _CONVERSATION.fullmatch(conversation) is not None


def _root(paths: Paths) -> Path:
    return paths.kankan_dir / CONVERSATIONS_DIR


def conversation_dir(paths: Paths, conversation: str) -> Path:
    """``<gcd>/kankan/conversations/<conversation>``: ``lock``, ``turn.json`` and ``pending.json``."""
    if not valid_conversation(conversation):
        raise KankanError(Status.INTERNAL_ERROR, messages.QA_INVALID_CONVERSATION.format(conversation=conversation))
    return _root(paths) / conversation


class LockBusy(KankanError):
    """The conversation lock was not taken in time: another operation of the conversation holds it."""

    def __init__(self, path: Path) -> None:
        super().__init__(Status.INTERNAL_ERROR, messages.QA_LOCK_TIMEOUT.format(path=path))


CONVERSATION_LOCK_TIMEOUT = 60  # seconds a command, a turn start or an end waits for a conversation operation
_HELD: Dict[Tuple[str, int], int] = {}  # (lock path, thread ident) -> depth: reentrant within a thread
_HELD_GUARD = threading.Lock()


@contextlib.contextmanager
def conversation_lock(paths: Paths, conversation: str, timeout: float) -> Iterator[None]:
    """The conversation lock (``lock``), taken before the project lock; raises ``LockBusy`` when not taken within
    ``timeout``. Reentrant within a thread.

    ``discard_conversation`` deletes ``lock`` with the directory, so a waiter may obtain the flock of a deleted file
    while another process holds the flock of a re-created one: after every flock the open file must still be the one
    at the path, else the waiter starts again on the current file (re-creating it)."""
    path = conversation_dir(paths, conversation) / "lock"
    key = (str(path), threading.get_ident())
    with _HELD_GUARD:
        reentered = key in _HELD
        if reentered:
            _HELD[key] += 1
    if reentered:
        try:
            yield
        finally:
            with _HELD_GUARD:
                _HELD[key] -= 1
        return
    fd = _flock_current(path, clock.monotonic() + timeout)
    try:
        with _HELD_GUARD:
            _HELD[key] = 1
        try:
            yield
        finally:
            with _HELD_GUARD:
                del _HELD[key]
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _flock_current(path: Path, deadline: float) -> int:
    """An fd of the file now at ``path``, exclusively flocked."""
    while True:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
        except FileNotFoundError:  # the directory was deleted between mkdir and open
            if clock.monotonic() >= deadline:
                raise LockBusy(path)
            time.sleep(0.05)
            continue
        try:
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if clock.monotonic() >= deadline:
                        raise LockBusy(path)
                    time.sleep(0.05)
            try:
                current = os.stat(path).st_ino
            except FileNotFoundError:
                current = None
            if current == os.fstat(fd).st_ino:
                return fd
            fcntl.flock(fd, fcntl.LOCK_UN)
        except BaseException:
            os.close(fd)
            raise
        os.close(fd)


def conversations(paths: Paths) -> List[str]:
    """The names of the directories under ``<gcd>/kankan/conversations`` (none when it is missing)."""
    try:
        return sorted(name for name in os.listdir(_root(paths)) if (_root(paths) / name).is_dir())
    except FileNotFoundError:
        return []


def discard_conversation(paths: Paths, conversation: str) -> bool:
    """Delete a conversation directory without waiting: True when it is gone, False (and a log entry) when the ID is
    invalid, the conversation lock is busy, or the deletion fails. Callers may hold the project lock: the conversation
    lock is only tried (timeout 0), so the lock order is never waited on in reverse; a command holding it deletes the
    directory itself on release (``card_conversation_lock``)."""
    if not valid_conversation(conversation):
        auditlog.append(paths, "qa_discard_invalid", conversation=str(conversation))
        return False
    directory = conversation_dir(paths, conversation)
    if not directory.exists():
        return True
    try:
        with conversation_lock(paths, conversation, 0):
            shutil.rmtree(directory)
        return True
    except KankanError:
        auditlog.append(paths, "qa_discard_busy", conversation=conversation)
    except OSError as err:
        auditlog.append(paths, "qa_discard_failed", conversation=conversation, error=str(err))
    return False


def read_turn(paths: Paths, conversation: str) -> Optional[dict[str, Any]]:
    """The conversation's turn file (``turn.json``): ``token``, the turn's ``inputs`` (comment and attachment IDs with
    their dates), the first turn's ``context``, ``covered`` once an answer completed, the checkout's ``integration``
    commit and ``reflog`` length, the ``completed`` operations of the turn; None before the first turn."""
    return cast("dict[str, Any] | None", read_json(conversation_dir(paths, conversation) / "turn.json", None))


def write_turn(paths: Paths, conversation: str, data: dict[str, Any]) -> None:
    atomic_write_json(conversation_dir(paths, conversation) / "turn.json", data)


def new_conversation(project: Project, record: Record) -> str:
    """A new conversation ID (16 hex characters) for the activation of a question card (workflow T§11.1); the directory
    of the conversation an earlier holding left in the record is discarded (only tried: the caller may hold the
    project lock)."""
    if record.conversation:
        discard_conversation(project.paths, record.conversation)
    return secrets.token_hex(8)


def checkout(project: Project, instance: str, record: Record, branch: Optional[str] = None) -> str:
    """The question card's checkout (workflow T§11.2): the instance's worktree reset to a detached ``HEAD`` at the tip
    of the card's integration branch (``branch``, created or reopened by the caller for a labelled card; else the
    record's, else the default), its changes and untracked and ignored files discarded. Returns the commit."""
    base = branch or record.integration_branch or project.cfg.integration_branch
    tip = gitutil.rev(project.paths.repo, f"refs/heads/{base}")
    if tip is None:
        raise KankanError(Status.NEEDS_RECONCILIATION, messages.INTEGRATION_BRANCH_MISSING.format(branch=base))
    worktree = project.paths.worktree_root / instance
    if not worktrees.registered_linked(project.paths.repo, worktree):
        raise KankanError(Status.NEEDS_RECONCILIATION, messages.INSTANCE_WORKTREE_UNREGISTERED.format(path=worktree))
    if dirtyworktree.disposable_question(project, instance):
        commit, _ = worktrees.reset_detached(worktree, tip)
        return commit
    dirty = worktrees.dirty_files(worktree)
    if dirty:
        raise KankanError(Status.NEEDS_RECONCILIATION, messages.QA_DIRTY.format(files=", ".join(dirty)))
    gitutil.run(worktree, ["checkout", "-q", "--detach", "--no-overwrite-ignore", tip])
    return tip


# ---------------------------------------------------------------------- inputs and what is new (workflow T§11.3)

@dataclass
class Inputs:
    """IDs of comments and attachments: what a turn delivers, or the context of a first turn. ``dates`` gives the
    Trello date of comments by ID (those named here and the covered comment they are compared with), so comments are
    ordered by date, never by ID (Trello IDs within one second are not in creation order); it is saved with the turn,
    so ``coverage`` needs no Trello read."""
    comments: List[str] = field(default_factory=list)
    attachments: List[str] = field(default_factory=list)
    dates: Dict[str, str] = field(default_factory=dict, compare=False)

    def to_dict(self) -> dict[str, Any]:
        data: Dict[str, Any] = {"comments": list(self.comments), "attachments": list(self.attachments)}
        if self.dates:
            data["dates"] = dict(self.dates)
        return data

    @classmethod
    def from_dict(cls, data: Optional[dict[str, Any]]) -> "Inputs":
        data = data or {}
        dates = data.get("dates")
        return cls(list(data.get("comments") or []), list(data.get("attachments") or []),
                   dict(dates) if isinstance(dates, dict) else {})

    def __bool__(self) -> bool:
        return bool(self.comments or self.attachments)


CHUNK_PREFIX = re.compile(r"^([0-9]+)/([0-9]+)\n\n")  # "k/n" before each part of a split answer (workflow T§11.4)
# the marker of an answer or handoff part: ``kankan:qa-<conversation>-<turn>-<i>`` or ``kankan:qh-…``; groups: kind
# (``qa``/``qh``), conversation, turn, part index
QA_MARKER = re.compile("`" + re.escape(MARKER_PREFIX) + r"(q[ah])-([0-9a-f]{8,64})-([0-9a-f]+)-([0-9]+)`")
_FLOOR = datetime.min.replace(tzinfo=timezone.utc)


def _when(value: str) -> Optional[datetime]:
    """A Trello date (``2026-11-17T10:00:00.000Z``) as an aware datetime, None when unreadable."""
    try:
        result = datetime.fromisoformat((value or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return result if result.tzinfo is not None else result.replace(tzinfo=timezone.utc)


def by_date(comment: Comment) -> Tuple[datetime, int, str]:
    """Sort key of comments by Trello date (an unreadable date first), then ID."""
    return (_when(comment.date) or _FLOOR, len(comment.id), comment.id)


def candidates(project: Project, card: Card, comments: List[Comment], fresh: Optional[Freshness] = None) -> Inputs:
    """The items that can reach the agent: comments and attachments by board members other than kankan's account
    (``notify.input_members``), without comments carrying any kankan marker and without dependency attachments.
    Comments come by date, with the dates of every comment given (a covered comment may be no candidate any more)."""
    members = notify.input_members(project, fresh)
    marker = f"`{MARKER_PREFIX}"
    found = [c for c in sorted(comments, key=by_date) if c.member_id in members and marker not in c.text
             and not KEYS_LINE.match(c.text.strip().split("\n", 1)[0])]  # agents T§5.9: a `keys:` comment is no turn
    return Inputs([c.id for c in found],
                  [a.id for a in card.attachment_items if a.member_id in members and not deps.attachment_short(a.url)],
                  {c.id: c.date for c in comments if c.date})


def _dated(comment_ids: List[str], dates: Optional[Dict[str, str]]) -> bool:
    return dates is not None and bool(dates) and all(_when(dates.get(c) or "") is not None for c in comment_ids)


def _order(comment_id: str, dates: Optional[Dict[str, str]], dated: bool) -> Tuple[Any, ...]:
    if dated and dates is not None:
        return (_when(dates[comment_id]), len(comment_id), comment_id)
    return (len(comment_id), comment_id)  # Trello action IDs grow with time


def _comment_covered(comment_id: str, covered_comment: Optional[str], dates: Optional[Dict[str, str]] = None) -> bool:
    # everything up to the newest covered comment, by date, is covered
    if covered_comment is None:
        return False
    dated = _dated([comment_id, covered_comment], dates)
    return _order(comment_id, dates, dated) <= _order(covered_comment, dates, dated)


def uncovered(cands: Inputs, covered: Optional[dict[str, Any]]) -> Inputs:
    """The candidates not covered, with the dates of those and of the covered comment."""
    covered = covered or {}
    seen = set(covered.get("attachments") or [])
    comments = [c for c in cands.comments if not _comment_covered(c, covered.get("comment"), cands.dates)]
    named = comments + ([covered["comment"]] if covered.get("comment") else [])
    return Inputs(comments, [a for a in cands.attachments if a not in seen],
                  {c: cands.dates[c] for c in named if c in cands.dates})


def newest(comment_ids: List[str], dates: Optional[Dict[str, str]] = None) -> Optional[str]:
    """The newest of ``comment_ids`` by the Trello dates in ``dates`` (by ID when a date is missing)."""
    if not comment_ids:
        return None
    dated = _dated(comment_ids, dates)
    return max(comment_ids, key=lambda c: _order(c, dates, dated))


def coverage(previous: Optional[dict[str, Any]], inputs: Inputs, context: Optional[Inputs] = None) -> dict[str, Any]:
    """The ``covered`` value after an answer: the newest comment (by the dates the inputs carry) among the turn's
    inputs, its context and the previous ``covered``, and the union of the attachments."""
    previous = previous or {}
    context = context or Inputs()
    comments = list(inputs.comments) + list(context.comments)
    if previous.get("comment"):
        comments.append(previous["comment"])
    seen = set(previous.get("attachments") or []) | set(inputs.attachments) | set(context.attachments)
    return {"comment": newest(comments, {**context.dates, **inputs.dates}), "attachments": sorted(seen)}


def effective_covered(turn: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """What is covered: the turn file's ``covered`` once an answer completed; before that the first turn's context
    (the thread an earlier conversation answered), else None."""
    turn = turn or {}
    if turn.get("covered") is not None:
        return cast("dict[str, Any]", turn["covered"])
    if turn.get("context") is not None:
        return coverage(None, Inputs(), Inputs.from_dict(turn["context"]))
    return None


def first_turn(project: Project, card: Card, comments: List[Comment], covered: Optional[dict[str, Any]] = None
               ) -> Tuple[Inputs, Inputs]:
    """``(inputs, context)`` of a new conversation's first turn. With ``covered`` (the coverage of the conversation a
    reassignment discarded, limit-reassign T§5) the inputs are the candidates it does not cover and the others are
    context. Otherwise, when an earlier conversation answered the card (a comment by kankan's account carrying an
    answer or handoff marker), the inputs are the candidates dated after the latest such comment by Trello's dates
    (an unreadable date counts as after) and the others are context: the newest such comment (it covers the older
    ones) and every such attachment; otherwise every candidate is an input."""
    cands = candidates(project, card, comments)
    if covered is not None:
        inputs = uncovered(cands, covered)
        return inputs, _context_of(cands, inputs)
    me = notify.kankan_member_id(project)
    answers = [c for c in comments if c.member_id == me and QA_MARKER.search(c.text)]
    latest = max(answers, key=lambda c: (_when(c.date) or _FLOOR, c.id)) if answers else None
    latest_when = _when(latest.date) if latest is not None else None
    if latest is None or latest_when is None:
        return cands, Inputs()
    by_id = {c.id: c for c in comments}
    attachments_by_id = {a.id: a for a in card.attachment_items}

    def comment_new(comment_id: str) -> bool:
        when = _when(by_id[comment_id].date)
        return when is None or (when, comment_id) > (latest_when, latest.id)

    def attachment_new(attachment_id: str) -> bool:
        when = _when(attachments_by_id[attachment_id].date)
        return when is None or when > latest_when

    new_comments = [c for c in cands.comments if comment_new(c)]
    inputs = Inputs(new_comments, [a for a in cands.attachments if attachment_new(a)],
                    {c: cands.dates[c] for c in new_comments if c in cands.dates})
    return inputs, _context_of(cands, inputs)


def _context_of(cands: Inputs, inputs: Inputs) -> Inputs:
    """The context of a first turn: the newest candidate comment that is no input (it covers the older ones) and the
    candidate attachments that are no input."""
    newest_old = newest([c for c in cands.comments if c not in inputs.comments], cands.dates)
    return Inputs([newest_old] if newest_old else [], [a for a in cands.attachments if a not in inputs.attachments],
                  {newest_old: cands.dates[newest_old]} if newest_old in cands.dates else {})


def pending_inputs(project: Project, card_id: str, conversation: str, fresh: Optional[Freshness] = None) -> Inputs:
    """The inputs no completed answer covers yet (workflow T§11.3, T§11.7): the candidates against the turn file's
    coverage (before the first answer, every candidate the first turn's context does not cover)."""
    card, comments = project.board.card_thread(card_id, fresh or LIVE)  # one read for both (board-reads T§3)
    if card is None:
        return Inputs()
    return uncovered(candidates(project, card, comments, fresh), effective_covered(read_turn(project.paths,
                                                                                             conversation)))


# ---------------------------------------------------------------------- ownership and the conversation lock

def record_of(project: Project, card_id: str) -> Optional[Record]:
    """The card's record, None when it has none or it is malformed (reconcile reports it)."""
    try:
        value = project.refs.read(card_ref(card_id))
        return Record.from_blob(value.meta) if value is not None else None
    except KankanError:
        return None


def ours(record: Optional[Record], instance: str, session: str, conversation: Optional[str]) -> bool:
    """The record names this instance's session as the holder of the question conversation ``conversation``."""
    return record is not None and record.kind == "question" and record.holder == instance \
        and record.session == session and record.held == "active" and conversation is not None \
        and record.conversation == conversation


def drop_orphan(project: Project, card_id: str, conversation: str) -> None:
    """Delete a conversation directory that no record names any more (an end while the lock was held, or a lock taken
    after the end, which re-created it)."""
    record = record_of(project, card_id)
    if record is None or record.conversation != conversation:
        discard_conversation(project.paths, conversation)


@contextlib.contextmanager
def card_conversation_lock(project: Project, card_id: str, conversation: str, timeout: float) -> Iterator[None]:
    """``conversation_lock`` for an operation on the conversation of ``card_id``. On release it deletes the directory
    when no record names the conversation any more: an end while the lock was held could not delete it
    (``discard_conversation`` only tries the lock), and the operation may have re-created files in it. A crash (an
    exception that is not an ``Exception``, as a killed process) leaves the directory and its journal as they are."""
    with conversation_lock(project.paths, conversation, timeout):
        try:
            yield
        except Exception:
            _drop_logged(project, card_id, conversation)
            raise
        _drop_logged(project, card_id, conversation)


def _drop_logged(project: Project, card_id: str, conversation: str) -> None:
    try:
        drop_orphan(project, card_id, conversation)
    except KankanError as err:  # never hides the operation's own outcome; reconcile reports a leftover
        project.log("qa_drop_orphan_failed", card=card_id, conversation=conversation, error=err.message)


def ended(task: dict[str, Any]) -> KankanError:
    return KankanError(Status.NOT_OWNER, messages.QA_ENDED.format(short=task.get("short") or task["card"]))


# ---------------------------------------------------------------------- turns (workflow T§11.3)

def start_turn(project: Project, lease: Lease, task: dict[str, Any], inputs: Inputs,
               context: Optional[Inputs] = None) -> str:
    """Start a turn: under the conversation lock, check that the record still names this holding, write ``turn.json``
    (token, inputs, the first turn's context, the coverage and checkout carried over), then the task's ``turn`` in the
    instance state. The caller writes the prompt only afterwards. ``not_owner`` when the conversation ended or the task
    was replaced."""
    conversation = task.get("conversation")
    if not valid_conversation(conversation) or not ours(record_of(project, task["card"]), lease.instance,
                                                        lease.session, conversation):
        raise ended(task)  # checked before the lock too, so an ended conversation's directory is not re-created
    token = secrets.token_hex(8)
    with card_conversation_lock(project, task["card"], conversation, CONVERSATION_LOCK_TIMEOUT):
        if not ours(record_of(project, task["card"]), lease.instance, lease.session, conversation):
            raise ended(task)
        previous = read_turn(project.paths, conversation) or {}
        data: dict[str, Any] = {"token": token, "inputs": inputs.to_dict(), "run": task["id"],
                                "integration": previous.get("integration") or task.get("integration"),
                                "reflog": previous.get("reflog", task.get("reflog"))}
        for key in ("covered", "reported"):  # the coverage, and the HEAD the commit check already reported
            if previous.get(key) is not None:
                data[key] = previous[key]
        if context is None and previous.get("covered") is None and previous.get("context") is not None:
            context = Inputs.from_dict(previous["context"])  # no answer yet: the first turn's context stays
        if context is not None:
            data["context"] = context.to_dict()
        write_turn(project.paths, conversation, data)
        faults.point("v2_qa_after_turn_saved")

        def set_turn(state: instancestate.InstanceState) -> bool:
            if state.task and state.task.get("id") == task["id"]:
                state.task["turn"] = token
                return True
            return False
        if not instancestate.update_state(project.paths, lease.instance, set_turn):
            raise ended(task)
    task["turn"] = token
    project.log("qa_turn", instance=lease.instance, card=task["card"], conversation=conversation, turn=token,
                comments=len(inputs.comments), attachments=len(inputs.attachments))
    return token


def first(project: Project, lease: Lease, task: dict[str, Any]) -> str:
    """The first turn of a question card just activated (workflow T§11.3): its inputs and context from the thread
    (``first_turn``), against the coverage a reassignment kept on the card's record, which the turn then clears."""
    card, comments = project.board.card_thread(task["card"], LIVE)  # one read for both (board-reads T§3)
    if card is None:
        raise ended(task)
    record = record_of(project, task["card"])
    marker = record.qa_reassigned if record is not None and isinstance(record.qa_reassigned, dict) else None
    covered = (marker or {}).get("covered")  # limit-reassign T§5: what the discarded conversation had covered
    inputs, context = first_turn(project, card, comments, covered if isinstance(covered, dict) else None)
    token = start_turn(project, lease, task, inputs, context)
    if marker is not None:
        _clear_reassigned(project, lease, task["card"])
    return token


def _clear_reassigned(project: Project, lease: Lease, card_id: str) -> None:
    """The first turn took over: the reassigned-question marker leaves this holder's record (compare-and-swap)."""
    from kankan.config import project_lock
    with project_lock(project.paths):
        value = project.refs.read(card_ref(card_id))
        try:
            record = Record.from_blob(value.meta) if value is not None else None
        except KankanError:
            return
        if value is None or record is None or record.qa_reassigned is None or record.holder != lease.instance \
                or record.session != lease.session:
            return
        if not project.refs.update(card_ref(card_id), project.refs.write_blob(
                record.evolve(qa_reassigned=None).to_dict()), value.oid):
            project.log("qa_reassigned_clear_failed", card=card_id)


def reassigned_input(project: Project, card: Card, comments: List[Comment], marker: dict[str, Any]) -> bool:
    """A reassigned question whose old conversation answered (limit-reassign T§5) has an input: a candidate comment
    or attachment that the discarded conversation's coverage does not cover (without a recorded coverage: none)."""
    covered = marker.get("covered")
    if not isinstance(covered, dict):
        return False
    return bool(uncovered(candidates(project, card, comments), covered))


def answered(project: Project, conversation: str) -> bool:
    """An answer of the conversation completed (its coverage is recorded)."""
    return (read_turn(project.paths, conversation) or {}).get("covered") is not None


def new_flags(project: Project, conversation: Optional[str]) -> Inputs:
    """The inputs of the current turn, which ``task`` marks ``new`` (the same in every call of the turn)."""
    if not valid_conversation(conversation):
        return Inputs()
    return Inputs.from_dict((read_turn(project.paths, conversation) or {}).get("inputs"))


# ---------------------------------------------------------------------- the launcher's part (workflow T§11.3, §11.7)

def waiting_poll(launcher: Launcher) -> Optional[str]:
    """At each ``wait_poll_seconds`` poll of a ``waitinguser`` holder of a question card: the inputs that no answer
    covers, when one of them was not delivered in the current turn, start the next turn (all of them, so the inputs of
    a turn left unanswered come again). Returns the new turn's token, None when nothing is new."""
    project, task = launcher.project, launcher.held_task
    conversation = str(task.get("conversation") or "")
    if not valid_conversation(conversation):
        return None
    try:
        inputs = pending_inputs(project, task["card"], conversation, max_age(launcher.setting("wait_poll_seconds")))
        turn = read_turn(project.paths, conversation) or {}
        delivered = Inputs.from_dict(turn.get("inputs")) if turn.get("token") == task.get("turn") else Inputs()
        if not any(c not in delivered.comments for c in inputs.comments) \
                and not any(a not in delivered.attachments for a in inputs.attachments):
            return None
        return start_turn(project, launcher.held_lease, task, inputs)
    except KankanError as err:
        launcher.log("qa_poll_failed", status=err.status.value, error=err.message)
        return None


def resume(launcher: Launcher, task: dict[str, Any], record: Record) -> Optional[str]:
    """Workflow T§11.7, a launcher restarting with an active question card: the journal completed first (no signal:
    the launcher decides), then ``turn.json`` read. ``"handoff"`` when the completed journal handed the card over (the
    task is over); ``"waiting"`` when the latest answer covers every input (no prompt); ``"prompt"`` when a new turn
    started with the uncovered inputs (the first turn when none was saved); `"retry"` on a preparation failure."""
    from kankan import qa_answer  # qa_answer imports this module
    project, lease = launcher.project, launcher.held_lease
    conversation = str(record.conversation or "")
    task["conversation"] = conversation
    turn = read_turn(project.paths, conversation) if valid_conversation(conversation) else None
    for key in ("integration", "reflog"):
        if task.get(key) is None and turn is not None:
            task[key] = turn.get(key)
    try:
        if qa_answer.complete_pending(project, conversation, lease=lease, task=task) == "handoff":
            return "handoff"
        if task.get("question_label_removed") and not task.get("label_prompted"):
            card = project.board.card(task["card"], LIVE)
            if card is not None and project.cfg.labels["question"] not in card.label_ids:
                return "waiting"  # the board poll queues the handoff prompt once the new agent is ready
        if turn is None:
            first(project, lease, task)
            return "prompt"
        if answered(project, conversation) and not pending_inputs(project, task["card"], conversation):
            return "waiting"
        start_turn(project, lease, task, pending_inputs(project, task["card"], conversation))
    except KankanError as err:
        launcher.log("qa_resume_failed", status=err.status.value, error=err.message)
        return "retry"
    return "prompt"


def dropped(launcher: Launcher, previous: dict[str, Any]) -> None:
    """A question task the restarted launcher no longer holds: a handoff journal it left is completed (the transition
    happened), then the directory is deleted when no record names its conversation."""
    from kankan import qa_answer
    conversation = previous.get("conversation")
    if previous.get("kind") != "question" or not valid_conversation(conversation):
        return
    try:
        qa_answer.complete_pending(launcher.project, conversation, lease=launcher.held_lease, task=previous)
    except KankanError as err:
        launcher.log("qa_resume_failed", status=err.status.value, error=err.message)
    _drop_logged(launcher.project, previous["card"], conversation)


__all__ = ["CHUNK_PREFIX", "CONVERSATION_LOCK_TIMEOUT", "Inputs", "LockBusy", "QA_MARKER", "answered",
           "candidates", "card_conversation_lock", "checkout", "conversation_dir", "conversation_lock",
           "conversations", "coverage", "discard_conversation", "drop_orphan", "effective_covered", "ended", "first",
           "first_turn", "new_conversation", "new_flags", "ours", "pending_inputs", "read_turn", "record_of",
           "dropped", "resume", "start_turn", "uncovered", "waiting_poll", "write_turn"]
