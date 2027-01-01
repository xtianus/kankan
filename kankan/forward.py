"""A ``waitinguser`` instance's card: its new comments forwarded to the agent, its approval ticks, and an answer typed
in the terminal (workflow technical §7.3, §8.2, §20.3; agents technical §5.6)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Dict, Optional

from kankan import clock, faults
from kankan.boardreader import LIVE, max_age
from kankan.config import project_lock
from kankan.errors import KankanError
from kankan import analysis, labels, messages, notify, unheld, workflow
from kankan.cards import Record
from kankan.instancestate import InstanceState

if TYPE_CHECKING:
    from kankan.trello import Card, Comment
    from kankan.adapters import Classification
    from kankan.launcher import Launcher


# resume-prompt T§1: the resume word, used by whoever types it, by hand (user manual) or kankan itself
RESUME_PROMPT = "resume"


def is_resume_prompt(text: Optional[str]) -> bool:
    """A submitted prompt whose whole text, stripped and in any letter case, is the resume word (resume-prompt F§2)."""
    return text is not None and text.strip().casefold() == RESUME_PROMPT.casefold()


def resume_not_answer(launcher: Launcher, reason: str) -> None:
    """A working screen of a waiting instance that is no answer typed in the terminal (resume-prompt T§3): the wait
    stays as it is, and the next ready screen arms the check again."""
    task = launcher.held_task
    launcher.log("resume_not_answer", card=task["card"], task=task["id"], reason=reason)
    launcher.waiting_saw_ready = False
    launcher.ready_since = None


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
    from kankan import attachments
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
    from kankan import normalization_reset
    boundary = normalization_reset.historical_boundary(project.refs, card_id)
    cursor = max(state.comment_cursor.get(card_id) or "", boundary)
    fresh = max_age(launcher.card_poll_interval())
    try:
        new, newest = project.board.new_comments(card_id, cursor, fresh)
        wanted = notify.answers(project, new, fresh, recheck=True) if new else []
        attachment_cursor = max(state.attachment_cursor.get(card_id) or cursor, boundary)
        added, attachment_newest = new_attachments(launcher, card_id, attachment_cursor, fresh)
    except KankanError as err:
        launcher.log("comments_failed", error=err.message)
        return
    read_cursor = state.comment_cursor.get(card_id)

    def save(st: InstanceState) -> None:
        if st.comment_cursor.get(card_id) != read_cursor:
            return  # a cursor saved meanwhile (a question's comment) wins
        if wanted or added:
            newest_input = wanted[-1].id if wanted else added[-1]["id"]
            st.pending_forward = {"card": card_id, "task_id": task["id"], "text": _prompt(wanted, added),
                                  "status": "queued", "cursor": newest, "attachment_cursor": attachment_newest,
                                  "newest": newest_input, "op_id": f"fwd-{task['id']}-{newest_input}"}
        else:
            st.comment_cursor[card_id] = newest
            st.attachment_cursor[card_id] = attachment_newest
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
        from kankan import normalization_reset
        boundary = normalization_reset.historical_boundary(project.refs, card_id)
        cursor = max(launcher.load().comment_cursor.get(card_id) or "", boundary)
        fresh = max_age(launcher.card_poll_interval())
        new, _ = project.board.new_comments(card_id, cursor, fresh)
        if new and notify.answers(project, new, fresh):
            return True
        card = project.board.card(card_id, fresh)
        members = notify.input_members(project, fresh)
        after = max(launcher.load().attachment_cursor.get(card_id) or cursor, boundary)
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
    if card is None or launcher.input_block(card, record.stage) or not unheld._ticked(card, waiting[0]):
        return False
    found = unheld.dependencies(project, project.board.snapshot(max_age(launcher.setting("poll_seconds"))),
                                card) if record.stage == "analysis" else None
    actor = launcher.held_lease.actor()
    item = waiting[0]
    with project_lock(project.paths):
        fresh, value, record = unheld._live(project, task["card"])
        if fresh is None or value is None or record is None or record.holder != launcher.instance \
                or record.session != launcher.held_lease.session or launcher.input_block(fresh, record.stage):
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
    from kankan.launcher import Write
    return Write("forward", text)


def forward_op_id(pending: dict[str, Any]) -> str:
    return str(pending.get("op_id") or f"fwd-{pending['task_id']}-{pending.get('newest')}")


def confirm(launcher: Launcher, op_id: str, *, clean_delivery: bool = False) -> None:
    """Commit cursor advancement with the delivery status before acknowledging it on the board."""
    task = launcher.held_task

    def save(state: InstanceState) -> None:
        pending = state.pending_forward
        if pending and pending.get("task_id") == task["id"] and forward_op_id(pending) == op_id:
            card = task["card"]
            state.comment_cursor[card] = max(state.comment_cursor.get(card, ""), pending["cursor"])
            if pending.get("attachment_cursor") is not None:
                state.attachment_cursor[card] = max(state.attachment_cursor.get(card, ""), pending["attachment_cursor"])
            pending["status"] = "confirmed"
            if clean_delivery:
                launcher.remember_delivery_cleanup(state)
    launcher.update(save)
    acknowledge(launcher)


def acknowledge(launcher: Launcher) -> None:
    task = launcher.held_task
    pending = launcher.load().pending_forward
    if not pending or pending.get("task_id") != task["id"] or pending.get("status") != "confirmed":
        return
    op_id = forward_op_id(pending)
    _clear_waiting_labels(launcher)
    try:
        launcher.project.trello.comment_once(task["card"], messages.FORWARDED, op_id)
    except KankanError as err:
        launcher.log("comment_failed", error=err.message)
        return

    def clear(state: InstanceState) -> None:
        if state.pending_forward == pending:
            state.pending_forward = None
    launcher.update(clear)
    launcher.log("forwarded", card=task["card"])


def uncertain_pending(state: InstanceState) -> dict[str, Any] | None:
    """The current assignment's held forward, once the new pane has a recovery baseline."""
    task, pending = state.task, state.pending_forward
    if task and pending and pending.get("task_id") == task["id"] and pending.get("card") == task["card"] \
            and pending.get("uncertain") and pending.get("status") == "sending" and "recovery_transcript" in pending:
        return pending
    return None


def uncertain_echo(launcher: Launcher, pending: dict[str, Any]) -> bool:
    from kankan import devindelivery
    from kankan.adapters import devin_new_echo

    return devin_new_echo(pending["recovery_transcript"], devindelivery.history(launcher), pending["text"])


def reconcile_uncertain(launcher: Launcher, cls: Classification) -> None:
    """Resume the assigned card without replaying a forward that might have reached the previous pane."""
    pending = uncertain_pending(launcher.load())
    task = launcher.held_task
    if pending is None:
        return  # the restarted agent has yet to receive its ordinary resume prompt
    op_id = forward_op_id(pending)
    if uncertain_echo(launcher, pending):
        from kankan import approvalwait, devindelivery

        sent = pending.get("recovery_sent_at")
        if sent is None:  # no stable baseline for the turn: it gets no approval-wait recovery
            launcher.log("approval_turn_skipped", card=task["card"], reason="recovery_unavailable")
        elif devindelivery.operator_input(launcher, float(sent)):
            # The last input could be a second keypress after submission, even if the client detached.
            launcher.log("approval_turn_skipped", card=task["card"], reason="terminal_input_uncertain")
        else:
            approvalwait.arm(launcher, op_id, float(sent))
        if cls.state == "ready":
            launcher.last_cls = "working"  # a short turn is recorded by the next ready screen
        launcher.note_kankan_message()
        confirm(launcher, op_id, clean_delivery=True)
        launcher.retry_delivery_cleanup(immediate=True)
        launcher.log("delivery_recovered", card=task["card"])
        if launcher.state == "waiting_human":
            launcher.set_state("working")
        return
    error = launcher.project.cfg.labels["error"]
    cause = launcher.store.cause(task["card"], error)
    if cause == "screen" or (cause == "delivery" and pending.get("recovery_published")):
        return
    held = pending["text"]
    text = messages.DEVIN_FORWARD_UNCERTAIN.format(input=pending["newest"], session=launcher.session)
    if len(held) <= 4000:
        text += "\n\n" + "\n".join(f"    {line}" for line in held.split("\n"))
    try:
        labels.set_label(launcher.project, task["card"], error, "delivery", launcher.store, comment=text,
                         op_id=f"delivery-uncertain-{op_id}", attribution=launcher.attribution(text))
    except KankanError as err:
        launcher.log("label_failed", error=err.message)
        return

    def published(state: InstanceState) -> None:
        if state.pending_forward == pending:
            state.pending_forward["recovery_published"] = True
    launcher.update(published)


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
    if now >= min(launcher.next_comment_poll, launcher.last_comment_poll + launcher.card_poll_interval()):
        launcher.last_comment_poll = now
        launcher.next_comment_poll = now + launcher.card_poll_interval()
        if launcher.held_task.get("kind") == "question":
            from kankan import qa  # workflow T§11.3: new input starts the next turn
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
    if pending and not pending.get("uncertain") and pending.get("status") in ("queued", "sending"):
        from kankan.launcher import Write
        text = str(pending["text"])
        if task.get("resumed") and launcher.fresh_agent:
            text = f"{launcher.task_prompt(task['phase'])}\n\n{text}"
        launcher.writes.append(Write("prompt", text, forwarded=forward_op_id(pending), pending_forward=True))
        launcher.flush(cls)
        return
    from kankan import approvalwait
    from kankan.adapters import last_submitted_prompt

    def submitted_prompt() -> tuple[bool, Optional[str]]:
        if launcher.adapter.type == "devin":  # the pane can hide the prompt's first rows or all of it (devin-echo T§4)
            from kankan import devindelivery
            try:
                history = devindelivery.history(launcher)
            except KankanError as err:
                launcher.log("resume_check_deferred", error=err.message)
                return False, None
            prompt = last_submitted_prompt(launcher.adapter, history)
            if prompt is not None:
                return True, prompt
        return True, last_submitted_prompt(launcher.adapter, launcher.last_screen)

    # resume-prompt T§3: a resume prompt is no answer, nor the classifier's reversal of a recovered approval wait
    if cls.state == "working" and (launcher.waiting_saw_ready or launcher.recovered is not None):
        captured, prompt = submitted_prompt()
        if not captured:
            return
        if is_resume_prompt(prompt):
            launcher.recovered = None
            resume_not_answer(launcher, "resume_prompt")
            return
    if approvalwait.reverted(launcher, cls):  # approval-wait T§2.4: the screen took the recovery back
        return
    if cls.state == "ready":
        launcher.waiting_saw_ready = True
    # an answer typed in the terminal: the agent stopped (ready) after asking and now works again
    if cls.state == "working" and launcher.waiting_saw_ready:
        if not launcher.client_input_since(launcher.waiting_since_wall):  # only a person attached can answer
            resume_not_answer(launcher, "no_client_input")
            return
        _clear_waiting_labels(launcher)
        try:
            launcher.project.trello.comment_once(task["card"], messages.RESUMED,
                                                 f"resumed-{task['id']}-{int(clock.monotonic())}")
        except KankanError as err:
            launcher.log("comment_failed", error=err.message)
        launcher.log("resumed_from_terminal", card=task["card"])
        launcher.terminal_turn = True
        launcher.ready_since = None
        launcher.set_state("working")


def card_of(launcher: Launcher) -> Optional[Card]:
    return launcher.project.board.card(launcher.held_task["card"], LIVE)


__all__ = ["RESUME_PROMPT", "approval", "has_new_input", "is_resume_prompt", "poll", "resume_not_answer", "step",
           "labels"]
