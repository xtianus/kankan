"""A ``waitinguser`` instance's card: its new comments forwarded to the agent, its approval ticks, and an answer typed
in the terminal (workflow technical §7.3, §8.2, §20.3; agents technical §5.6), the version 0.2 copy of
``kankan.forward``."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Dict, Optional

from kankan import clock, faults
from kankan.boardreader import LIVE, max_age
from kankan.config import project_lock
from kankan.errors import KankanError
from kankan.v2 import analysis, labels, messages, notify, unheld, workflow
from kankan.v2.cards import Record
from kankan.v2.instancestate import InstanceState

if TYPE_CHECKING:
    from kankan.trello import Card, Comment
    from kankan.v2.adapters import Classification
    from kankan.v2.launcher import Launcher


def _clear_waiting_labels(launcher: Launcher) -> None:
    """The `Answer needed` of a question (cause ``ask``) and the `Error` of a failure (cause ``fail``)."""
    launcher.clear_card_label("answer_needed", "ask")
    launcher.clear_card_label("error", "fail")


def _prompt(comments: list[Comment], added: Optional[list[dict[str, Any]]] = None) -> str:
    parts = [messages.FORWARD_INTRO] if comments else []
    parts += [messages.FORWARD_COMMENT.format(author=c.username or c.member_id, date=c.date, text=c.text)
              for c in comments]
    if added:
        lines = [messages.FORWARD_ATTACHMENT.format(
            name=entry.get("name"), where=entry.get("path") or entry.get("url") or entry.get("message") or "-",
            status=entry.get("status")) for entry in added]
        parts.append(messages.FORWARD_ATTACHMENTS + "\n" + "\n".join(lines))
    return "\n\n".join(parts)


def new_attachments(launcher: Launcher, card_id: str, after: str, fresh: Any) -> tuple[list[dict[str, Any]], str]:
    """The attachments board members other than kankan's account added to the card after ``after`` (an attachment
    date), the files among them downloaded (outside the project lock, within the download budget): what the forwarded
    prompt lists as name and local path (workflow T§20.3); and the newest date seen, the next ``after``."""
    project = launcher.project
    card = project.board.card(card_id, fresh)  # the poll's freshness: no extra Trello read per wait poll
    if card is None:
        return [], after
    members = notify.input_members(project, fresh)
    found = [att for att in card.attachment_items if att.member_id in members and (att.date or "") > after]
    if not found:
        return [], after
    from kankan.v2 import attachments
    return attachments.serve(project, card, {att.id for att in found}), max(att.date or "" for att in found)


def poll(launcher: Launcher) -> None:
    """The card's new comments since the cursor: a board member's (not kankan's) are queued as one forward; the
    cursor follows a quiet card. Comments arriving while working wait for the next wait (the cursor is read here
    only)."""
    project, task = launcher.project, launcher.held_task
    card_id = task["card"]
    state = launcher.load()
    pending = state.pending_forward
    if pending and pending.get("card") == card_id and pending.get("task_id") == task["id"]:
        return
    cursor = state.comment_cursor.get(card_id) or ""
    fresh = max_age(launcher.setting("wait_poll_seconds"))
    try:
        new, newest = project.board.new_comments(card_id, cursor, fresh)
        wanted = notify.answers(project, new, fresh) if new else []
        attachment_cursor = state.attachment_cursor.get(card_id) or cursor
        added, attachment_newest = new_attachments(launcher, card_id, attachment_cursor, fresh)
    except KankanError as err:
        launcher.log("comments_failed", error=err.message)
        return
    read_cursor = state.comment_cursor.get(card_id)

    def save(st: InstanceState) -> None:
        if st.comment_cursor.get(card_id) != read_cursor:
            return  # a cursor saved meanwhile (a question's comment) wins
        st.comment_cursor[card_id] = newest
        st.attachment_cursor[card_id] = attachment_newest
        if wanted or added:
            st.pending_forward = {"card": card_id, "task_id": task["id"], "text": _prompt(wanted, added),
                                  "status": "queued", "cursor": newest,
                                  "newest": wanted[-1].id if wanted else added[-1]["id"]}
    launcher.update(save)
    faults.point("v2_after_cursor_save")


def has_new_input(launcher: Launcher, record: Record) -> bool:
    """Workflow T§19.3: a board member's comment newer than the cursor, or the approval the step waits for ticked."""
    project = launcher.project
    card_id = record.card
    waiting = workflow.approval_waiting(record, record.stage)
    try:
        if waiting is not None:
            card = project.board.card(card_id, LIVE)
            if card is not None and unheld._ticked(card, waiting[0]):
                return True
        cursor = launcher.load().comment_cursor.get(card_id) or ""
        fresh = max_age(launcher.setting("wait_poll_seconds"))
        new, _ = project.board.new_comments(card_id, cursor, fresh)
        if new and notify.answers(project, new, fresh):
            return True
        card = project.board.card(card_id, fresh)
        members = notify.input_members(project, fresh)
        after = launcher.load().attachment_cursor.get(card_id) or cursor
        return card is not None and any(att.member_id in members and (att.date or "") > after
                                        for att in card.attachment_items)
    except KankanError as err:
        launcher.log("comments_failed", error=err.message)
        return True  # unreadable: prompt again rather than wait for nothing


def approval(launcher: Launcher) -> bool:
    """The approval item the held card's step waits for (workflow T§7.3, §8.2), read live: ticked, the step advances
    and the agent is told to go on, or the analysis completes without waking the agent. A tick that no longer
    applies (``on_tick`` None, the step already moved) is ignored. True when the task changed."""
    project, task = launcher.project, launcher.held_task
    from kankan.refstore import card_ref
    value = project.refs.read(card_ref(task["card"]))
    record = Record.from_blob(value.meta) if value is not None else None
    if record is None or record.holder != launcher.instance:
        return False
    waiting = workflow.approval_waiting(record, record.stage)
    if waiting is None:
        return False
    card = project.board.card(task["card"], LIVE)
    if card is None or not unheld._ticked(card, waiting[0]):
        return False
    found = unheld.dependencies(project, project.board.snapshot(max_age(launcher.setting("poll_seconds"))),
                                card.id) if record.stage == "analysis" else None
    actor = launcher.held_lease.actor()
    item = waiting[0]
    with project_lock(project.paths):
        fresh, value, record = unheld._live(project, task["card"])
        if fresh is None or value is None or record is None or record.holder != launcher.instance \
                or record.session != launcher.held_lease.session or fresh.list_id != card.list_id:
            return False
        now_waiting = workflow.approval_waiting(record, record.stage)
        if now_waiting is None or now_waiting[0] != item or not unheld._ticked(fresh, item):
            return False
        if record.stage == "impl":
            unheld._write(project, actor, value, record.evolve(plan={**(record.plan or {}), "revised_approved": True}))
            result: Any = "revised"
        else:
            progress = analysis.Progress.from_dict(record.analysis)
            result = analysis.on_tick(progress, progress.step[len("approve_"):], unheld.options(project, fresh))
            if result is None:
                launcher.log("approval_tick_ignored", card=card.id)
                return False
            if isinstance(result, analysis.Complete):
                if found is None:
                    return False
                unheld.complete_analysis(project, actor, fresh, value, record, result.progress, found)
            else:
                unheld._write(project, actor, value, record.evolve(analysis=result.progress.to_dict()))
    launcher.log("approval_ticked", card=card.id, item=item)
    if isinstance(result, analysis.Complete):
        launcher.end_task(clear_prefix=True)
        return True
    _clear_waiting_labels(launcher)
    launcher.writes.append(_write_of(messages.APPROVAL_TICKED.format(item=item)))
    launcher.set_state("working")
    return True


def _write_of(text: str) -> Any:
    from kankan.v2.launcher import Write
    return Write("forward", text)


def step(launcher: Launcher, cls: Classification) -> None:
    """One step of a ``waitinguser`` instance."""
    sig = launcher.take_signal()
    if sig is not None:
        launcher.handle_signal(sig)
        return
    if launcher.suspend_pending():
        # HOLD or a user move while waiting with a dirty worktree: the request goes first (agents T§5.6)
        if launcher.send_suspension(cls):
            _clear_waiting_labels(launcher)
        return
    now = clock.monotonic()
    if now >= launcher.next_comment_poll:
        launcher.next_comment_poll = now + launcher.setting("wait_poll_seconds")
        if launcher.held_task.get("kind") == "question":
            from kankan.v2 import qa  # workflow T§11.3: new input starts the next turn
            token = qa.waiting_poll(launcher)
            if token is not None:
                launcher.queue_turn(token)
                return
        else:
            try:
                if approval(launcher):
                    return
            except KankanError as err:
                launcher.log("approval_failed", error=err.message)
            poll(launcher)
    task = launcher.held_task
    pending: Optional[Dict[str, Any]] = launcher.load().pending_forward
    if pending and (pending.get("card") != task["card"] or pending.get("task_id") != task["id"]):
        launcher.log("forward_dropped_stale", card=pending.get("card"))
        launcher.update(lambda s: setattr(s, "pending_forward", None))
        pending = None
    if pending and pending.get("status") == "queued":
        if not launcher.can_write(cls, queue=True):
            return

        def mark_sending(state: InstanceState) -> None:
            if state.pending_forward is not None:
                state.pending_forward["status"] = "sending"
        launcher.update(mark_sending)
        faults.point("v2_before_forward_paste")
        launcher.paste(str(pending["text"]))
        launcher.update(lambda s: setattr(s, "pending_forward", None))
        _clear_waiting_labels(launcher)
        try:
            launcher.project.trello.comment_once(task["card"], messages.FORWARDED,
                                                 f"fwd-{task['id']}-{pending.get('newest')}")
        except KankanError as err:
            launcher.log("comment_failed", error=err.message)
        launcher.log("forwarded", card=task["card"])
        launcher.ready_since = None
        launcher.set_state("working")
        return
    if cls.state == "ready":
        launcher.waiting_saw_ready = True
    # an answer typed in the terminal: the agent stopped (ready) after asking and now works again
    if cls.state == "working" and launcher.waiting_saw_ready:
        _clear_waiting_labels(launcher)
        try:
            launcher.project.trello.comment_once(task["card"], messages.RESUMED,
                                                 f"resumed-{task['id']}-{int(clock.monotonic())}")
        except KankanError as err:
            launcher.log("comment_failed", error=err.message)
        launcher.log("resumed_from_terminal", card=task["card"])
        launcher.ready_since = None
        launcher.set_state("working")


def card_of(launcher: Launcher) -> Optional[Card]:
    return launcher.project.board.card(launcher.held_task["card"], LIVE)


__all__ = ["approval", "has_new_input", "poll", "step", "labels"]
