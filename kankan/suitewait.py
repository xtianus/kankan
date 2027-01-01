"""An agent that waits for a full test run (suite warden T§7, T§8): the launcher's state ``waiting_tests``, the prompts
that resume the agent, the comment on the card and the item `Stop test suite` of its `User Commands`.

The ticket's record keeps what the card shows (``board``): ``base``, the comment's text when the wait began or was
renewed; ``comment_id``, ``comment_text`` (as last written) and ``comment_gone``; ``item_wanted``, ``item_id``,
``checklist_id`` and ``item_gone``; ``settled`` once the card needs nothing more. ``sync_board`` compares what is
wanted with what is written, so a call that failed is simply made again at the next poll."""

from __future__ import annotations

import fcntl
import os
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Mapping, Optional

from kankan import checklists, clock, messages, normalization_reset, partners, suitewarden, trello
from kankan.boardreader import LIVE
from kankan.config import project_lock
from kankan.errors import KankanError

if TYPE_CHECKING:
    from kankan.adapters import Classification
    from kankan.launcher import Launcher
    from kankan.project import Project
    from kankan.trello import Card, Checklist

FORGOTTEN_SECONDS = 60.0  # a ready screen this long after the agent stopped without telling that it waits
RESUMED_SECONDS = 15.0  # the same when the wait it had chosen is still running (the user worked in the terminal)
CHECK_SECONDS = 1.0
BOARD_SECONDS = 5.0  # what the board may delay a state change or a prompt


# ---------------------------------------------------------------------- the comment (T§8)

def _clock_time(at: float) -> str:
    return time.strftime("%H:%M", time.localtime(at))


def _what(record: Mapping[str, Any]) -> str:
    return messages.SUITE_COMMENT_VERIFICATION if record.get("kind") == "verification" else messages.SUITE_COMMENT_RUN


def waiting_text(record: Mapping[str, Any]) -> str:
    """The comment while the instance waits (F§5.2), with the times of the estimate as it is now."""
    found, now = suitewarden.times(record), time.time()
    fields = {"what": _what(record), "ticket": record["id"], "instance": record["instance"],
              "until": _clock_time(float((record.get("wait") or {}).get("until") or now))}
    if found["end_seconds"] is None:
        return messages.SUITE_COMMENT_NO_ESTIMATE.format(**fields)
    fields.update(end=_clock_time(now + found["end_seconds"]),
                  assumed=messages.SUITE_COMMENT_ASSUMED if found["assumed"] else "")
    if record.get("state") in ("running", "stopping"):
        return messages.SUITE_COMMENT_RUNNING.format(**fields)
    return messages.SUITE_COMMENT_QUEUED.format(**fields, position=found["position"],
                                                start=_clock_time(now + found["wait_seconds"]))


FINAL_TEXTS = {"passed": messages.SUITE_COMMENT_PASSED, "failed": messages.SUITE_COMMENT_FAILED,
               "timeout": messages.SUITE_COMMENT_TIMEOUT, "not_run": messages.SUITE_COMMENT_NOT_RUN,
               "stopped": messages.SUITE_COMMENT_STOPPED, "cancelled": messages.SUITE_COMMENT_CANCELLED,
               "crashed": messages.SUITE_COMMENT_CRASHED}


def comment_text(record: Mapping[str, Any]) -> str:
    """What the ticket's comment has to say now: how the run ended, or the wait as it began, with the warnings."""
    if suitewarden.is_open(record):
        text = str((record.get("board") or {}).get("base") or waiting_text(record))
    else:
        text = FINAL_TEXTS[str(record["state"])].format(
            what=_what(record), ticket=record["id"], at=_clock_time(float(record.get("ended_at") or time.time())),
            code=record.get("exit_code"), seconds=suitewarden.duration_text(record.get("seconds")),
            limit=suitewarden.duration_text(record.get("limit")), reason=record.get("reason"))
    return "\n\n".join([text, *map(str, record.get("warnings") or [])])


def _op_id(record: Mapping[str, Any]) -> str:
    return f"suite-{record['task_id']}-{record['id']}"


def _sync_comment(project: Project, record: Mapping[str, Any], board: dict[str, Any]) -> None:
    if board.get("comment_gone") or board.get("reset_retired") or not board.get("base"):
        return
    text = comment_text(record)
    if text == board.get("comment_text"):
        return
    op_id, card_id = _op_id(record), str(record["card"])
    if board.get("comment_id") is None:
        comment = project.trello.comment_once(card_id, text, op_id)
        board["comment_id"] = comment.id
        if comment.text.startswith(text):  # else posted by an attempt whose answer was lost: edited below
            board["comment_text"] = text
            return
    if project.trello.update_comment(card_id, str(board["comment_id"]), trello.comment_text(text, op_id)):
        board["comment_text"] = text
    else:
        board["comment_gone"] = True


# ---------------------------------------------------------------------- the item `Stop test suite` (T§8)

def _item_checklists(card: Card, board: Mapping[str, Any]) -> list[Checklist]:
    """The checklists an item of ours can be in: those named `User Commands`, and the one it was added to."""
    return [checklist for checklist in card.checklists
            if checklist.name == checklists.USER_COMMANDS or checklist.id == board.get("checklist_id")]


def _delete_items(project: Project, card: Card, board: Mapping[str, Any], only: Optional[str] = None) -> bool:
    """Delete the item ``only``, or every one of that name; True when there was one."""
    found = False
    for checklist in _item_checklists(card, board):
        for item in checklist.items:
            if item.name.strip() == checklists.STOP_TEST_SUITE and only in (None, item.id):
                project.trello.delete_check_item(checklist.id, item.id, card_id=card.id)
                found = True
    return found


def _sync_item(project: Project, directory: Path, record: Mapping[str, Any], board: dict[str, Any], waiting: bool) -> None:
    card_id = str(record["card"])
    if waiting:
        if board.get("item_id") or board.get("item_gone"):
            return
        card = project.board.card(card_id, LIVE)
        if card is None:
            return
        # whatever an earlier wait left, ticked or not, goes first: `ensure_items` would keep it with its tick
        if _delete_items(project, card, board):
            card = project.board.card(card_id, LIVE)  # `ensure_items` trusts the card it is given
            if card is None:
                return
        checklists.ensure_items(project.board, card, checklists.USER_COMMANDS, [(checklists.STOP_TEST_SUITE, False)])
        card = project.board.card(card_id, LIVE)
        for checklist in card.checklists if card is not None else []:
            if checklist.name != checklists.USER_COMMANDS:
                continue
            item = next((i for i in checklist.items if i.name.strip() == checklists.STOP_TEST_SUITE), None)
            if item is not None:
                board.update(item_id=item.id, checklist_id=checklist.id)
                return
        return
    if not board.get("item_wanted"):
        return
    # another ticket of the same card may be waited for by now, with an item of its own
    others = any(other != directory and suitewarden.is_open(found) and found.get("card") == card_id
                 for other, found in suitewarden.tickets(project.paths))
    if board.get("item_id") or not others:
        card = project.board.card(card_id, LIVE)
        if card is not None:
            _delete_items(project, card, board, board.get("item_id"))
    board.update(item_wanted=False, item_id=None, checklist_id=None, item_gone=False)


def sync_board(project: Project, directory: Path, waiting: bool) -> None:
    """Bring the card up to date with the ticket, making only the calls that are missing. A failure is logged and left
    for the next poll; another process doing the same is left to it."""
    with project_lock(project.paths):
        _sync_board_locked(project, directory, waiting)


def _sync_board_locked(project: Project, directory: Path, waiting: bool) -> None:
    record = suitewarden.read_ticket(directory)
    board = dict((record or {}).get("board") or {})
    if record is None or not board or board.get("settled"):
        return
    try:
        fd = os.open(directory / "board.lock", os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    except OSError:
        return  # the ticket was deleted meanwhile
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        record = suitewarden.read_ticket(directory) or record
        board = dict(record.get("board") or {})
        card_id = record.get("card")
        if isinstance(card_id, str) and normalization_reset.gated(project.refs, card_id):
            return
        before = dict(board)
        failed = False
        for part in (lambda: _sync_item(project, directory, record, board, waiting and suitewarden.is_open(record)),
                     lambda: _sync_comment(project, record, board)):
            try:
                with project.trello.deadline(clock.monotonic() + BOARD_SECONDS):
                    part()
            except KankanError as err:
                failed = True
                project.log("suite_board_failed", ticket=record["id"], card=record["card"], error=err.message)
        if not failed and not suitewarden.is_open(record) and not board.get("item_wanted"):
            board["settled"] = True
        if board != before:
            changes = {key: value for key, value in board.items() if before.get(key) != value}

            def put(current: dict[str, Any]) -> bool:
                current["board"] = {**(current.get("board") or {}), **changes}
                return True
            suitewarden.change_ticket(directory, put)
    finally:
        os.close(fd)


def retire_card(project: Project, card_id: str) -> None:
    """Settle old card publications before a reset permits any new card activity."""
    for directory, ticket in suitewarden.tickets(project.paths):
        if ticket.get("card") != card_id:
            continue
        if suitewarden.is_open(ticket):
            ticket = suitewarden.end_ticket(directory, "kankan", messages.SUITE_INSTANCE_ENDED) or ticket
            if suitewarden.is_open(ticket):
                from kankan.errors import Status
                raise KankanError(Status.NEEDS_RECONCILIATION, "Reset is waiting for the old suite ticket to stop.")
        if ticket.get("board"):
            def mark_retired(current: dict[str, Any]) -> bool:
                board = current.get("board") or {}
                if not board or board.get("settled") or board.get("reset_retired"):
                    return False
                current["board"] = {**board, "reset_retired": True}
                return True
            suitewarden.change_ticket(directory, mark_retired)
        sync_board(project, directory, waiting=False)


def _open_wait(directory: Path) -> None:
    """A wait begins or is renewed: the comment's text is made anew and an item of its own is wanted."""
    def put(record: dict[str, Any]) -> bool:
        board = dict(record.get("board") or {})
        board.update(base=waiting_text(record), item_wanted=True, item_id=None, item_gone=False)
        board.setdefault("checklist_id", None)  # kept on a renewed wait: an outage may have left its item there
        record["board"] = board
        return True
    suitewarden.change_ticket(directory, put)


def board_step(launcher: Launcher, card: Card) -> None:
    """At each poll of the held card (``Launcher.board_check``): the tick of `Stop test suite`, an item the user
    deleted, and what an outage left undone."""
    found = _task_ticket(launcher)
    if found is None:
        return
    directory, record = found
    waiting = waits(launcher)
    shown = record.get("board") or {}
    item_id = shown.get("item_id")
    if waiting and item_id and suitewarden.is_open(record):
        item = next((item for checklist in _item_checklists(card, shown) for item in checklist.items
                     if item.id == item_id), None)
        if item is None:
            suitewarden.change_ticket(directory, lambda r: r["board"].update(item_gone=True, item_id=None) is None)
        elif item.state == "complete" and not record.get("stop"):
            suitewarden.request_stop(directory, "user", messages.SUITE_STOPPED_BY_USER)
            launcher.log("suite_stopped_by_user", ticket=record["id"], by="tick")
            launcher.next_suite_check = 0.0
    sync_board(launcher.project, directory, waiting)


def sync_abandoned(project: Project, waiting_tasks: Mapping[str, Any]) -> None:
    """The dispatcher's step (T§8): tickets without a runner settled, and the card brought up to date for tickets whose
    instance is not alive or has another task (``waiting_tasks``: instance alive -> its task id)."""
    for directory, record in suitewarden.settle_all(project.paths):
        board = record.get("board") or {}
        if board and not board.get("settled") and waiting_tasks.get(str(record.get("instance"))) != record.get("task_id"):
            sync_board(project, directory, waiting=False)


# ---------------------------------------------------------------------- the launcher's state (T§7)

def waits(launcher: Launcher) -> bool:
    """The instance waits for a test run, also behind a usage limit or a logout."""
    return launcher.state == "waiting_tests" or (launcher.state in ("limited", "logged_out")
                                                 and launcher.prev_state == "waiting_tests")


def _task_ticket(launcher: Launcher) -> Optional[tuple[Path, dict[str, Any]]]:
    task = launcher.task
    if task is None or task.get("kind") == "question" or task.get("phase") == "analysis":
        return None
    return suitewarden.latest(launcher.project.paths, launcher.instance, str(task["id"]))


def outstanding(launcher: Launcher) -> bool:
    """A full test run of the task is not over, or the agent was not told its result."""
    found = _task_ticket(launcher)
    return found is not None and (suitewarden.is_open(found[1]) or not found[1].get("notified"))


def enter(launcher: Launcher) -> None:
    """The task's ticket is waited for: the item and the comment are put on the card, then the instance is
    ``waitingtests``. A ticket already over resumes the agent at once."""
    found = _task_ticket(launcher)
    if found is None:
        launcher.log("suite_wait_without_ticket", task=launcher.held_task["id"])
        return
    directory, record = found
    if not suitewarden.is_open(record):
        _deliver(launcher, directory, record)
        return
    _open_wait(directory)
    sync_board(launcher.project, directory, waiting=True)
    launcher.suite_saw_ready = False
    launcher.suite_since_wall = time.time()
    launcher.next_suite_check = 0.0
    launcher.set_state("waiting_tests")


def leave(launcher: Launcher, state: Optional[str] = None) -> None:
    """The wait is over for the agent: ``state`` is entered, when given, and the item goes."""
    launcher.ready_since = launcher.suite_ready_since = None
    if state is not None:
        launcher.set_state(state)
    found = _task_ticket(launcher)
    if found is not None:
        sync_board(launcher.project, found[0], waiting=False)


def result_prompt(record: Mapping[str, Any], result: str, phase: str) -> str:
    state, verification = record["state"], record.get("kind") == "verification"
    if state == "stopped":
        following = messages.SUITE_PROMPT_NEXT_STOPPED_INTEGRATION if phase == "integration" \
            else messages.SUITE_PROMPT_NEXT_STOPPED
    elif verification:
        following = messages.SUITE_PROMPT_NEXT_SYNC if state == "not_run" and not record.get("changed_files") \
            else messages.SUITE_PROMPT_NEXT_VERIFICATION
    elif state in ("not_run", "crashed", "cancelled"):
        following = messages.SUITE_PROMPT_NEXT_NOT_RUN
    else:
        following = messages.SUITE_PROMPT_NEXT
    return messages.SUITE_PROMPT_RESULT.format(result=result, next=following)


def _deliver(launcher: Launcher, directory: Path, record: Mapping[str, Any]) -> None:
    """Resume the agent with the result; ``notified`` is set when the write is confirmed."""
    text = "\n".join([suitewarden.result_text(directory, record), *map(str, record.get("warnings") or [])])
    _write(launcher, result_prompt(record, text, str(launcher.held_task.get("phase"))), str(record["id"]))


def _time_over(launcher: Launcher, directory: Path, record: Mapping[str, Any]) -> None:
    command = f"kankan suite wait --timeout {suitewarden.suggested_timeout(record)}"
    text = suitewarden.state_text(directory, record)
    suitewarden.change_ticket(directory, lambda r: r.update(wait=None) is None)
    _write(launcher, messages.SUITE_PROMPT_TIME_OVER.format(text=text, command=command), None)


def _write(launcher: Launcher, text: str, ticket: Optional[str]) -> None:
    from kankan.launcher import Write
    launcher.writes.append(Write("prompt", text, suite=ticket))
    leave(launcher, "working")


def delivered(launcher: Launcher, ticket: str) -> None:
    """The agent got the result of ``ticket`` (called when the write is confirmed)."""
    suitewarden.mark_notified(suitewarden.ticket_dir(launcher.project.paths, ticket))


def step(launcher: Launcher, cls: Classification) -> None:
    """One pass of an instance in ``waiting_tests``."""
    sig = launcher.take_signal()
    if sig is not None:
        launcher.handle_signal(sig)
        if launcher.state != "waiting_tests":
            leave(launcher)
        return
    if launcher.suspend_pending():
        if launcher.send_suspension(cls):
            leave(launcher)
        return
    now = clock.monotonic()
    if now >= launcher.next_suite_check:
        launcher.next_suite_check = now + CHECK_SECONDS
        found = _task_ticket(launcher)
        if found is None:  # its files were deleted by hand
            leave(launcher, "working")
            return
        directory, record = found
        if not suitewarden.is_open(record):
            _deliver(launcher, directory, record)
            return
        if time.time() >= float((record.get("wait") or {}).get("until") or 0):
            _time_over(launcher, directory, record)
            return
    if cls.state == "ready":
        launcher.suite_saw_ready = True
    elif cls.state == "working" and launcher.suite_saw_ready:
        if launcher.client_input_since(launcher.suite_since_wall):  # F§5.1: the user gave the agent something to do
            launcher.terminal_turn = True
            leave(launcher, "working")
        else:  # a resume prompt or the classifier, as in ``forward.resume_not_answer``
            launcher.suite_saw_ready = False


def forgotten(launcher: Launcher, cls: Classification) -> bool:
    """A working agent that stopped with a full test run not over, or over and not told (F§5): kankan waits on its
    behalf, or gives it the result. True when it did."""
    if cls.state != "ready" or cls.background or launcher.state != "working" or launcher.writes \
            or launcher.awaiting is not None or launcher.harness_episode is not None or launcher.task is None:
        launcher.suite_ready_since = None
        return False
    now = clock.monotonic()
    if launcher.suite_ready_since is None:
        launcher.suite_ready_since = now
    ready = now - launcher.suite_ready_since
    crossed = any(launcher.next_suite_check - CHECK_SECONDS - launcher.suite_ready_since < threshold <= ready
                  for threshold in (RESUMED_SECONDS, FORGOTTEN_SECONDS))
    if ready < RESUMED_SECONDS or (now < launcher.next_suite_check and not crossed):
        return False
    launcher.next_suite_check = now + CHECK_SECONDS
    found = _task_ticket(launcher)
    if found is None:
        return False
    directory, record = found
    open_ = suitewarden.is_open(record)
    chosen = open_ and float((record.get("wait") or {}).get("until") or 0) > time.time()
    if (not open_ and record.get("notified")) or (not chosen and ready < FORGOTTEN_SECONDS) \
            or partners.active(launcher.project.paths, launcher.instance, str(launcher.task["id"])):
        return False
    launcher.log("suite_wait_forgotten", ticket=record["id"], state=record["state"])
    if open_ and not chosen:
        suitewarden.begin_wait(directory, None, automatic=True)
    enter(launcher)
    return True
