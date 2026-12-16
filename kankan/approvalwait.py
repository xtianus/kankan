"""Approval waits after forwarded comments (approval-wait functional and technical specification).

A board input forwarded to an agent waiting for an approval starts a turn (``waiting_human`` → ``working``). The agent
ends that turn with a signal (``ask``, ``done`` with the same path, or ``wait``); when it stops without one, the
launcher returns it to the same approval wait after ``GRACE_SECONDS`` of fresh, continuous readiness instead of
applying the inactivity rule (T§2), provided the turn did no observable work: a clean worktree at the commit recorded
before the paste, no background work shown, no partner attempt and no limit reassignment.

The launcher keeps the turn's marker (``Launcher.approval_turn``) in memory: armed when the delivery of a board-input
forward is confirmed while the record waits for an approval, discarded by any later write to the pane, a signal, a
suspension, the end of the task or an agent restart. The commit recorded before the first paste lives in the pending
forward's journal (``pending_forward["head"]``): absent before the paste, None when it could not be read (a legacy
journal replayed after a restart gets None too), so that a replay never takes a later commit as its baseline.

Lock order: the project lock, then the instance-state lock; the title prefix is refreshed after both."""
from __future__ import annotations

import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

from kankan import clock, gitutil, limit_reassign, partners, worktrees
from kankan.boardreader import LIVE
from kankan.cards import Record, reassigning
from kankan.config import project_lock
from kankan.errors import KankanError
from kankan.instancestate import InstanceState
from kankan.refstore import card_ref
from kankan import instances, workflow

if TYPE_CHECKING:
    from kankan.adapters import Classification
    from kankan.launcher import Launcher

GRACE_SECONDS = 15.0  # F§2: continuous readiness before a lost wait is recovered


def worktree_head(worktree: Path) -> Optional[str]:
    """The worktree's HEAD commit, None when it cannot be read."""
    try:
        proc = gitutil.run(worktree, ["rev-parse", "--verify", "HEAD"], check=False)
    except (OSError, ValueError):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout.strip() or None


def _worktree(launcher: Launcher) -> Path:
    task = launcher.held_task
    return Path(task["worktree"]) if task.get("worktree") else launcher.project.paths.worktree_root / launcher.instance


def baseline(launcher: Launcher) -> Optional[str]:
    """The HEAD to record in the pending forward before its first paste (T§2.1)."""
    return worktree_head(_worktree(launcher))


def drop(launcher: Launcher) -> None:
    """Discard the turn's marker and its grace (a write, a signal, a suspension, the end of the task, a restart)."""
    launcher.approval_turn = None
    launcher.recovery_since = None
    launcher.next_recovery_check = 0.0  # the throttle is per candidate turn (T§2.3): a new turn is checked at its grace


def arm(launcher: Launcher, op_id: str, sent_wall: float) -> None:
    """The delivery of the forward ``op_id`` is confirmed (before its cursors and acknowledgement are saved): the turn
    is eligible when its task is a task card whose record waits for an approval and its pre-paste HEAD is known."""
    from kankan import forward
    drop(launcher)
    task = launcher.task
    if task is None or task.get("kind", "task") != "task" or launcher.state == "suspending":
        return
    pending = launcher.load().pending_forward
    if not pending or pending.get("task_id") != task["id"] or forward.forward_op_id(pending) != op_id:
        return
    head = pending.get("head")
    if not head:
        launcher.log("approval_turn_skipped", card=task["card"], reason="head_unavailable")
        return
    value = launcher.project.refs.read(card_ref(task["card"]))
    try:
        record = Record.from_blob(value.meta) if value is not None else None
    except KankanError:
        record = None
    request = workflow.approval_request(record, record.stage) if record is not None else None
    if record is None or request is None:
        return
    launcher.approval_turn = {"task_id": task["id"], "card": task["card"], "assignment": record.assignment,
                              "item": request.item, "requested_at": request.requested_at, "head": head,
                              "sent_wall": sent_wall, "armed_step": launcher.steps, "ready_wall": None}


def _client_input_since(launcher: Launcher, wall: float) -> bool:
    """An attached tmux client typed after ``wall`` (the activity the quiet check reads)."""
    if not launcher.session:
        return False
    activity = launcher.tmux.client_activity(launcher.session)
    return activity is not None and activity > wall


def _fresh_ready(launcher: Launcher, cls: Classification) -> bool:
    turn = launcher.approval_turn
    return turn is not None and launcher.steps > turn["armed_step"] and cls.state == "ready" and not cls.background


def step(launcher: Launcher, cls: Classification) -> bool:
    """In the working state, after signals, suspension and harness prompts: True when the turn returned to the
    approval wait. False otherwise, and the ordinary inactivity rule goes on (T§2.2)."""
    turn = launcher.approval_turn
    if turn is None:
        return False
    task = launcher.task
    if launcher.state != "working" or task is None or task.get("id") != turn["task_id"]:
        drop(launcher)
        return False
    if launcher.inactivity_reported or launcher.writes or launcher.awaiting is not None \
            or launcher.harness_episode is not None or not _fresh_ready(launcher, cls):
        launcher.recovery_since = None  # the grace counts continuous fresh readiness only
        return False
    if _client_input_since(launcher, turn["sent_wall"]):
        launcher.log("approval_turn_dropped", card=turn["card"], reason="terminal_input")
        drop(launcher)
        return False
    now = clock.monotonic()
    if launcher.recovery_since is None:
        launcher.recovery_since = now
        turn["ready_wall"] = time.time()  # the turn end estimated for a turn too brief to observe (T§2.2)
    if now - launcher.recovery_since < GRACE_SECONDS or now < launcher.next_recovery_check:
        return False
    launcher.next_recovery_check = now + float(launcher.setting("wait_poll_seconds"))
    try:
        verdict = _check(launcher, turn)
    except KankanError as err:  # a transient read: checked again later, the inactivity rule untouched
        launcher.log("approval_recovery_deferred", card=turn["card"], error=err.message)
        return False
    if verdict != "ok":
        launcher.log("approval_recovery_refused", card=turn["card"], reason=verdict)
        if verdict in ("dirty", "head_moved", "merge", "lost", "request_changed"):
            drop(launcher)
        return False
    _recovered(launcher, turn)
    return True


def _merging(worktree: Path) -> Optional[bool]:
    """A merge in progress (``MERGE_HEAD``): True, False, or None when git cannot tell."""
    try:
        proc = gitutil.run(worktree, ["rev-parse", "-q", "--verify", "MERGE_HEAD"], check=False)
    except (OSError, ValueError):
        return None
    if proc.returncode == 0:
        return True
    return False if proc.returncode == 1 and not proc.stderr.strip() else None


def _check(launcher: Launcher, turn: dict[str, Any]) -> str:
    """``ok`` when the turn can return to its wait, otherwise the reason; persists the waiting state on ``ok``."""
    project, task = launcher.project, launcher.held_task
    if partners.active(project.paths, launcher.instance, str(task["id"])):
        return "partner"
    if limit_reassign.pending(launcher) is not None:
        return "reassign"
    with project_lock(project.paths):
        instances.verify_owner(project, launcher.instance, launcher.held_lease.session)
        value = project.refs.read(card_ref(task["card"]))
        record = Record.from_blob(value.meta) if value is not None else None
        if record is None or record.holder != launcher.instance or record.session != launcher.held_lease.session \
                or record.assignment != turn["assignment"] or record.stage != task.get("phase") \
                or reassigning(record):
            return "lost"
        request = workflow.approval_request(record, record.stage)
        if request is None or request.item != turn["item"] or request.requested_at != turn["requested_at"]:
            return "request_changed"
        card = project.board.card(task["card"], LIVE)
        if card is None or launcher.input_block(card, record.stage) is not None \
                or (record.stage == "analysis" and project.cfg.labels["question"] in card.label_ids):
            return "card"
        if workflow.approval_item(card, request) is None:
            return "item_missing"
        worktree = _worktree(launcher)
        try:
            dirty = worktrees.dirty_files(worktree)
        except (KankanError, OSError, ValueError):
            return "unreadable"
        if dirty:
            return "dirty"
        head = worktree_head(worktree)
        if head is None:
            return "unreadable"
        if head != turn["head"]:
            return "head_moved"
        merging = _merging(worktree)
        if merging is None:
            return "unreadable"
        if merging:
            return "merge"
        fresh = launcher.screen()
        if fresh.state != "ready" or fresh.background:
            launcher.recovery_since = None
            return "not_ready"
        derived = launcher.derived("waiting_human")

        def persist(state: InstanceState) -> bool:
            current = state.task or {}
            if current.get("id") != task["id"]:
                return False
            if (state.signal and state.signal.get("task_id") == task["id"]) \
                    or (state.suspend_requested and state.suspend_requested.get("task_id") == task["id"]) \
                    or current.get("suspend_cause"):
                return False
            state.launcher_state, state.state = "waiting_human", derived
            state.notes.pop("idle_since", None)
            ended = state.turn_ended_at
            if turn.get("ready_wall") is not None and (ended is None or ended < turn["sent_wall"]):
                state.turn_ended_at = turn["ready_wall"]
            return True
        if not launcher.update(persist):
            return "signal"
    return "ok"


def _recovered(launcher: Launcher, turn: dict[str, Any]) -> None:
    """After the locks: the launcher's own state follows what ``_check`` persisted (T§2.4)."""
    if launcher.state != "waiting_human":
        launcher.log("launcher_state", old=launcher.state, new="waiting_human")
    launcher.state = "waiting_human"
    drop(launcher)
    launcher.ready_since = None
    launcher.waiting_saw_ready = True
    launcher.next_comment_poll = 0.0  # the approval, then pending inputs, at once
    launcher.recovered = {"task_id": turn["task_id"], "wall": time.time()}
    launcher.log("approval_wait_recovered", card=turn["card"], task=turn["task_id"], item=turn["item"])
    launcher.refresh_prefix()


def reverted(launcher: Launcher, cls: Classification) -> bool:
    """While waiting after a recovery: a working screen with no delivery and no terminal input since is the
    classifier's reversal, and the instance silently works again (T§2.4). True when it did."""
    recovered = launcher.recovered
    if recovered is None or cls.state != "working":
        return False
    launcher.recovered = None
    task = launcher.task
    if task is None or task.get("id") != recovered["task_id"] or _client_input_since(launcher, recovered["wall"]):
        return False
    launcher.log("approval_wait_reverted", card=task["card"], task=task["id"])
    launcher.ready_since = None
    launcher.set_state("working")
    return True
