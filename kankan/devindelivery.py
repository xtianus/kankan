"""Delivery evidence and draft recovery for Devin (devin-delivery T§§1–3)."""

from __future__ import annotations

import math
import signal
from pathlib import Path
from typing import TYPE_CHECKING, Any

from kankan import activation, clock, faults, instances, labels, messages, procutil, worktrees
from kankan.adapters import Classification, clean, devin_composer, devin_new_echo, devin_working_composer
from kankan.boardreader import LIVE
from kankan.errors import KankanError
from kankan.instancestate import DeliveryState, InstanceState

if TYPE_CHECKING:
    from kankan.launcher import Launcher, Write

FREEZE_SECONDS = 2.0


def composer(launcher: Launcher, expected: str | None = None) -> str:
    return devin_composer(launcher.last_screen, expected)


def history(launcher: Launcher) -> str:
    return launcher.tmux.capture_history(launcher.pane) if launcher.pane is not None else ""


def generation(launcher: Launcher) -> tuple[str, int, int | None]:
    pid = launcher.agent.pid if launcher.agent is not None else 0
    return launcher.pane or "", pid, procutil.start_time(pid) if pid else None


def current(launcher: Launcher, delivery: DeliveryState) -> bool:
    return bool(launcher.task and delivery.get("task_id") == launcher.task["id"]
                and generation(launcher) == (delivery.get("pane"), delivery.get("pid"),
                                             delivery.get("process_start")))


def send(launcher: Launcher, write: Write) -> None:
    """Journal delivery and the forward together before the first pane write."""
    from kankan import approvalwait
    from kankan.launcher import AwaitingWrite, _wall

    head = approvalwait.baseline(launcher) if write.pending_forward else None
    try:
        instances.verify_owner(launcher.project, launcher.instance, launcher.held_lease.session)
    except KankanError as err:
        launcher.log("input_check_failed", error=err.message)
        return
    transcript = history(launcher)
    if launcher.screen().state != "ready" or composer(launcher) != "empty" or not launcher.quiet():
        return
    pane, pid, started = generation(launcher)
    sent_at = _wall()
    delivery: DeliveryState = {
        "kind": write.kind, "attempt": 1, "n": launcher.delivery_failures, "failed": False, "label_set": False,
        "text": write.text, "sent_at": sent_at, "devin": True, "task_id": launcher.held_task["id"], "pane": pane,
        "pid": pid, "process_start": started, "transcript": transcript, "initial": write.initial,
    }

    def save(state: InstanceState) -> None:
        delivery["signal"] = state.signal
        delivery["task_activity"] = state.task_activity
        state.delivery = delivery
        pending = state.pending_forward
        if write.pending_forward and pending is not None:
            pending["status"] = "sending"
            pending.setdefault("head", head)
        if pending and pending.get("uncertain") and "recovery_transcript" not in pending:
            pending["recovery_transcript"] = transcript
            pending["recovery_sent_at"] = sent_at

    launcher.update(save)
    launcher.delivery = delivery
    launcher.awaiting = AwaitingWrite(write.kind, clock.monotonic(), sent_at)
    launcher.prompt_sent = True
    if write.pending_forward:
        faults.point("v2_before_forward_paste")
    launcher.paste(write.text)


def activity(launcher: Launcher, delivery: DeliveryState) -> bool:
    state = launcher.load()
    observed = state.task_activity
    signal_now = state.signal
    return bool((observed and observed != delivery.get("task_activity") and observed["task_id"] == delivery.get("task_id")
                 and observed["at"] >= delivery.get("sent_at", float("inf")))
                or (signal_now and signal_now.get("task_id") == delivery.get("task_id")
                    and signal_now != delivery.get("signal")))


def evidence(launcher: Launcher, cls: Classification, delivery: DeliveryState) -> str | None:
    """Return confirmation or the composer state, using only the pane and local task state."""
    if not current(launcher, delivery) or delivery.get("retired") \
            or cls.state not in ("ready", "working", "unknown", "draft", "ambiguous", "limit"):
        return None
    expected = delivery.get("text", "")
    draft = composer(launcher, expected)
    echo = (cls.state in ("ready", "working") or draft != "unknown") and devin_new_echo(
        delivery.get("transcript", ""), history(launcher), expected)
    # Only a fresh initial prompt has no preceding turn that could account for task activity.
    initial = delivery.get("initial") and not (launcher.task or {}).get("resumed")
    # ``send`` pastes only into an empty composer of a ready screen, so work without terminal use is the text's own turn
    # (devin-echo T§3), whatever layout its echo has.
    if echo or (not delivery.get("board_keys") and devin_working_composer(launcher.last_screen)
                and not operator_input(launcher, delivery["sent_at"])) \
            or (initial and draft == "empty" and activity(launcher, delivery)):
        return "confirmed"
    return None if cls.state == "limit" else draft  # a limit that no echo ties to this prompt says nothing about it


def operator_input(launcher: Launcher, sent_at: float) -> bool:
    """Treat same-second activity and an unavailable session as uncertain."""
    if not launcher.session:
        return True
    observed = launcher.tmux.session_activity(launcher.session)
    return observed is None or observed >= math.floor(sent_at)


def check(launcher: Launcher, cls: Classification, delivery: DeliveryState) -> None:
    draft = evidence(launcher, cls, delivery)
    if draft is None:
        return
    if draft == "confirmed":
        if cls.state == "ready":
            launcher.last_cls = "working"
        launcher.complete_write("confirmed")
        return
    if delivery["failed"]:
        if draft != "unknown":
            publish_failure(launcher, delivery)
        return
    awaiting = launcher.awaiting
    if awaiting is not None and clock.monotonic() < awaiting.sent_at + launcher.confirm_seconds():
        return
    if awaiting is not None:
        launcher.awaiting = None
        launcher.log("write_unconfirmed", kind=delivery["kind"], attempt=delivery["attempt"],
                     card=launcher.held_task["card"])
    if draft == "unknown":
        return  # the ordinary screen watch owns unknown layouts
    if draft == "draft" and operator_input(launcher, delivery["sent_at"]):
        if not launcher.quiet():
            return
        draft = "ambiguous"  # the pane can hide edits consisting only of trailing spaces
    if delivery["attempt"] <= 1 and draft == "draft":
        if launcher.suspend_pending() is None:
            return  # flush rechecks the draft and the board before it submits the key
        delivery = {**delivery, "suspension_withheld": True}
    fail(launcher, delivery, draft)


def retry(launcher: Launcher, delivery: DeliveryState) -> None:
    from kankan.launcher import AwaitingWrite, _wall

    key = launcher.adapter.submit_key
    stopping = launcher.stop_requested()
    if launcher.awaiting is not None or delivery["failed"] \
            or launcher.suspend_pending() or not launcher.quiet() or not launcher.input_allowed():
        return
    cls = launcher.screen()
    check(launcher, cls, delivery)
    if cls.state not in ("ready", "working", "unknown") or launcher.delivery is not delivery \
            or not current(launcher, delivery) or not launcher.quiet() \
            or operator_input(launcher, delivery["sent_at"]) \
            or composer(launcher, delivery.get("text")) != "draft":
        return
    if not stopping and launcher.stop_requested() and unsent(launcher):
        # Give the next pass a chance to retire an initial draft before sending another key.
        return
    if not key:
        fail(launcher, delivery, "draft")
        return
    try:
        instances.verify_owner(launcher.project, launcher.instance, launcher.held_lease.session)
    except KankanError as err:
        launcher.log("input_check_failed", error=err.message)
        return
    retry_at = _wall()
    launcher.save_delivery({**delivery, "attempt": delivery["attempt"] + 1, "retry_sent": True})
    launcher.awaiting = AwaitingWrite(delivery["kind"], clock.monotonic(), delivery.get("sent_at", retry_at))
    launcher.forget_turn()
    launcher.tmux.send_keys(launcher.pane, [key])
    launcher.last_write_at, launcher.last_write_mono = retry_at, clock.monotonic()
    launcher.log("delivery_submit_retry", card=launcher.held_task["card"], attempt=delivery["attempt"] + 1)


def fail(launcher: Launcher, delivery: DeliveryState, draft: str) -> None:
    launcher.delivery_failures += 1
    recovery = messages.DEVIN_DELIVERY_ENTER if draft == "draft" else messages.DEVIN_DELIVERY_INSPECT
    excerpt = "\n".join(line.replace("`", "'") for line in clean(launcher.last_screen).splitlines()[-15:])
    failed: DeliveryState = {
        **delivery, "n": launcher.delivery_failures, "failed": True, "label_set": False,
        "error_text": messages.DEVIN_DELIVERY_FAILED.format(
            instance=launcher.instance, session=launcher.session, recovery=recovery, excerpt=excerpt),
    }
    launcher.save_delivery(failed)
    launcher.log("delivery_failed", kind=delivery["kind"], card=launcher.held_task["card"])
    publish_failure(launcher, failed)


def publish_failure(launcher: Launcher, delivery: DeliveryState) -> None:
    task = launcher.held_task
    label = launcher.project.cfg.labels["error"]
    if delivery["label_set"] or launcher.store.cause(task["card"], label) == "screen":
        return
    text = delivery.get("error_text", "")
    try:
        labels.set_label(launcher.project, task["card"], label, "delivery", launcher.store, comment=text,
                         op_id=f"delivery-{task['id']}-{delivery['n']}", attribution=launcher.attribution(text))
    except KankanError as err:
        launcher.log("label_failed", error=err.message)
        return
    launcher.save_delivery({**delivery, "label_set": True})


def unsent(launcher: Launcher) -> bool:
    delivery = launcher.delivery
    return bool(delivery and delivery.get("initial") and current(launcher, delivery)
                and not (launcher.task or {}).get("resumed") and not activity(launcher, delivery)
                and (delivery.get("retired") or (composer(launcher, delivery.get("text")) == "draft"
                     and not (delivery.get("retry_sent") and launcher.awaiting is not None))))


def action_still_applies(launcher: Launcher, reason: str) -> bool:
    task = launcher.held_task
    if reason == "stop":
        return launcher.stop_requested()
    card = launcher.project.board.card(task["card"], LIVE)
    if reason == "question":
        return card is not None and launcher.project.cfg.labels["question"] in card.label_ids
    return launcher.input_block(card, task["phase"]) == reason


def retire_unsent(launcher: Launcher, reason: str) -> bool:
    """Freeze and recheck the original process before retiring a proven unsent draft."""
    from kankan.launcher import _wall

    delivery, agent = launcher.delivery, launcher.agent
    if delivery is None or agent is None or not unsent(launcher):
        return False
    if delivery.get("retired"):
        return True
    _, pid, started = generation(launcher)
    task, lease = launcher.held_task, launcher.held_lease
    worktree = Path(task["worktree"])
    if not procutil.alive(pid, started) or not launcher.quiet() or operator_input(launcher, delivery["sent_at"]) \
            or worktrees.dirty_files(worktree):
        return False
    before = launcher.last_screen
    frozen, problem = procutil.freeze_tree(pid, started, keep=launcher.adapter.restart_keep,
                                          own=launcher.own_children(), deadline=clock.monotonic() + FREEZE_SECONDS)
    if problem is not None:
        launcher.log("unsent_draft_retirement_deferred", reason=problem)
        return False
    retiring = False
    try:
        instances.verify_owner(launcher.project, launcher.instance, lease.session)
        if not activation.still_held(launcher.project, lease, task["card"]) or worktrees.dirty_files(worktree):
            return False
        with launcher.project.trello.deadline(clock.monotonic() + FREEZE_SECONDS):
            if not action_still_applies(launcher, reason):
                return False
        cls = launcher.screen()
        if cls.state not in ("ready", "working", "unknown") or before != launcher.last_screen \
                or not unsent(launcher) or not procutil.alive(pid, started) \
                or not procutil.stopped(pid) or operator_input(launcher, delivery["sent_at"]):
            return False
        if devin_new_echo(delivery.get("transcript", ""), history(launcher), delivery.get("text", "")):
            return False
        targets = procutil.agent_tree(pid, started, keep=launcher.adapter.restart_keep, own=launcher.own_children())
        if not targets or any(not procutil.stopped(target) for target, _ in targets) \
                or operator_input(launcher, delivery["sent_at"]):
            return False
        retiring = True
        for target, start in targets:
            procutil.signal_pinned(target, start, signal.SIGKILL)
        deadline = clock.monotonic() + FREEZE_SECONDS
        while any(procutil.alive(target, start) for target, start in targets):
            if clock.monotonic() >= deadline:
                launcher.log("unsent_draft_retirement_deferred", reason="agent processes survived retirement")
                launcher.exit_now = True
                return False
            clock.sleep(0.01)
        agent.poll()
        launcher.awaiting = None
        launcher.save_delivery({**delivery, "retired": True})
        launcher.log("unsent_draft_retired", card=task["card"], at=_wall())
        return True
    except KankanError as err:
        launcher.log("unsent_draft_retirement_deferred", reason=err.message)
        return False
    finally:
        if not retiring:
            procutil.thaw(frozen)
