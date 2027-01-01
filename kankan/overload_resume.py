"""Automatic recovery of an agent stopped by a temporary error of its model service (auto-resume T§7).

A harness whose adapter has ``temporary_error`` patterns (Codex) retries by itself and then ends the turn with an error
message, above an idle input line. The launcher sees it in ``observe`` (every step, before the board is checked) and types
``resume`` 10 minutes later (``act``), at most ``ATTEMPTS`` times in a row; then the card gets `Error`. The instance stays
``working``: while the error is the last thing the agent shows (``active``), its idle screen means neither a question, nor
an abandoned approval, nor inactivity.

The record (``Overload``) stays in memory, so a restarted agent counts anew; ``InstanceState.overload`` shows it to
`kankan status` while it is active."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Optional

from kankan import clock, labels, messages, resume_input
from kankan.adapters import Adapter, Classification, temporary_error
from kankan.errors import KankanError
from kankan.resume_input import PROMPT, Request, Screen, Typing

if TYPE_CHECKING:
    from kankan.instancestate import InstanceState, OverloadRecovery
    from kankan.launcher import Launcher

CAUSE = "overload"
WAIT = timedelta(minutes=10)  # between an error and the next `resume`
ATTEMPTS = 6
WORKED = WAIT.total_seconds()  # this much work since the last error starts the count anew
RECOVERED_SECONDS = 10.0  # work that removes the `Error`
NEW_ERROR_SECONDS = 3.0  # an error still shown this long after a submission answers it
ERROR_CHARS = 300


@dataclass
class Overload:
    """What the launcher knows of the current agent process."""
    error: Optional[str] = None  # the message; None without a record
    active: bool = False  # it is the last thing the agent shows
    went_on: bool = False  # something else was shown since, after a submission or work
    next_at: Optional[datetime] = None
    attempts: int = 0
    gave_up: Optional[datetime] = None
    reported: bool = False  # the `Error` of this give-up is on the card
    next_report: float = 0.0
    reason: Optional[str] = None
    typing: Typing = field(default_factory=Typing)
    submitted_at: float = 0.0  # wall time of the newest `resume`
    worked: float = 0.0  # seconds of work since the last error
    polled: Optional[float] = None  # the previous step, when the agent worked in it
    work_since: Optional[float] = None
    clear_error: bool = False  # the agent works again: an `Error` of this cause goes


# ---------------------------------------------------------------------- the screen

def message(adapter: Adapter, screen: Screen) -> Optional[str]:
    """The temporary error that ended the turn: the last block of rows above the input line begins with it."""
    if screen.composer is None or screen.working:
        return None
    rows = list(screen.rows[:screen.composer.top])
    while rows and not rows[-1].strip():
        rows.pop()
    first = len(rows)
    while first and rows[first - 1].strip():
        first -= 1
    return temporary_error(adapter, " ".join(row.strip() for row in rows[first:]))


# ---------------------------------------------------------------------- the record

def new_process(launcher: Launcher) -> None:
    """The agent process changed, or its task ended: nothing is recovered and nothing was counted."""
    launcher.overload = Overload()
    if launcher.load().overload is not None:
        launcher.update(lambda state: setattr(state, "overload", None))


def active(launcher: Launcher) -> bool:
    return launcher.overload.active


def stops(launcher: Launcher) -> bool:
    """A graceful stop ends the launcher at once, with its card: nothing goes on in the agent."""
    return launcher.overload.active and launcher.stop_requested() and not launcher.completion_pending()


def _publish(launcher: Launcher) -> None:
    record, task = launcher.overload, launcher.task
    shown: Optional[OverloadRecovery] = None
    if record.active and record.error is not None and task is not None:
        shown = {"card": task["card"], "assignment": str(task.get("assignment") or ""), "error": record.error,
                 "next_at": None if record.next_at is None else clock.iso(record.next_at), "attempts": record.attempts,
                 "gave_up": None if record.gave_up is None else clock.iso(record.gave_up), "reason": record.reason}
    if launcher.load().overload != shown:
        launcher.update(lambda state: setattr(state, "overload", shown))


def _end(launcher: Launcher, reason: str) -> None:
    record = launcher.overload
    if record.error is None:
        return
    launcher.log("overload_ended", card=(launcher.task or {}).get("card"), reason=reason, attempts=record.attempts)
    launcher.overload = Overload(polled=record.polled, work_since=record.work_since, clear_error=record.clear_error)
    _publish(launcher)


def observe(launcher: Launcher, cls: Classification) -> None:
    """Every step, before the board is checked: only local reads and the instance state."""
    layout = resume_input.layout(launcher.harness)
    if layout is None or not launcher.adapter.temporary_error:
        return
    record, now = launcher.overload, clock.monotonic()
    signalled = launcher.take_signal_peek()
    screen = layout.parse(launcher.last_screen)
    if screen.working:
        record.worked += now - record.polled if record.polled is not None else 0.0
        record.polled = now
        record.work_since = record.work_since if record.work_since is not None else now
    else:
        record.polled = record.work_since = None
    if launcher.task is not None and (signalled or (record.work_since is not None
                                                    and now - record.work_since >= RECOVERED_SECONDS)):
        record.clear_error = True
    if launcher.task is None or signalled or launcher.state not in ("working", "suspending") or cls.state == "limit":
        _end(launcher, "signal" if signalled else "state")
        return
    _count_anew(launcher)  # before a new error: a command and the error can come between two polls
    from kankan import suitewait
    if record.active and suitewait.outstanding(launcher):
        _end(launcher, "test_run")  # asked for since the error, which opens no record over one: the agent waits for it
        return
    error = message(launcher.adapter, screen) if cls.state in ("ready", "unknown", "working") else None
    if error is None:
        _without_error(launcher, screen.working)
    elif record.active:
        if record.reason == "withheld" and record.typing.phase == "paste" and screen.idle:
            record.typing = Typing()  # the withheld draft was cleared, so a suspension can now go through
        # an empty input line: the error answers the `resume`; the text still in it: the submit key had no effect
        bound = NEW_ERROR_SECONDS if screen.idle else launcher.confirm_seconds()
        if record.typing.phase == "submit" and now - record.typing.since >= bound:
            _again(launcher, error)
        elif record.gave_up is not None and _told(launcher, record.gave_up.timestamp()):
            record.attempts = 0  # the user continued the agent, which met the error again before this poll
            _again(launcher, error)
    elif _clear_to_act(launcher):
        if record.error is None or record.went_on:
            _again(launcher, error)
        else:  # the same error, after a redraw
            record.active = True
            _publish(launcher)


def _clear_to_act(launcher: Launcher) -> bool:
    """No input of kankan is on its way, and no full test run of the task is open or untold: that is a wait."""
    from kankan import suitewait
    return not launcher.writes and launcher.awaiting is None and launcher.delivery is None \
        and not suitewait.outstanding(launcher)


def _count_anew(launcher: Launcher) -> None:
    """The agent got somewhere since the last `resume`: a command of its task, or enough work."""
    record = launcher.overload
    if not record.attempts or (record.active and record.gave_up is not None):  # the report quotes the count
        return
    if _told(launcher, record.submitted_at) or record.worked >= WORKED:
        record.attempts = 0


def _told(launcher: Launcher, since: float) -> bool:
    """The agent ran a kankan command of its task after ``since``."""
    activity = launcher.load().task_activity
    return activity is not None and activity["task_id"] == launcher.held_task["id"] and activity["at"] > since


def _without_error(launcher: Launcher, working: bool) -> None:
    """Something else is the last thing shown: the record rests, and keeps its count until the agent got somewhere."""
    record = launcher.overload
    if record.error is None:
        return
    if record.typing.phase == "submit" or working:
        record.went_on = True
    if record.went_on and not record.attempts:
        _end(launcher, "went_on")
    elif record.active:
        record.active = False
        _publish(launcher)


def _again(launcher: Launcher, error: str, reason: Optional[str] = None) -> None:
    """A new error, or a `resume` whose delivery failed: the next one is due later, or there is none."""
    record = launcher.overload
    record.error, record.active, record.went_on = error, True, False
    record.typing, record.reason, record.worked = Typing(), reason, 0.0
    now = clock.now()
    if record.attempts < ATTEMPTS:
        record.next_at, record.gave_up = now + WAIT, None
        launcher.log("overload_seen", card=launcher.held_task["card"], error=error, attempts=record.attempts)
    else:
        record.next_at, record.gave_up, record.reported = None, now, False
        launcher.log("overload_gave_up", card=launcher.held_task["card"], error=error, attempts=record.attempts)
    _publish(launcher)


# ---------------------------------------------------------------------- the recovery

def act(launcher: Launcher) -> None:
    """In ``working`` or ``suspending`` with an active record, after the signal and a pending suspension: at most one
    input per step once the next attempt is due."""
    record = launcher.overload
    if record.gave_up is not None:
        _report(launcher)
        return
    if record.typing.phase == "submit":
        return  # ``observe`` sees what follows
    if record.next_at is None or clock.now() < record.next_at:
        return

    def fail(reason: str) -> None:
        record.attempts += 1
        record.submitted_at = clock.now().timestamp()  # an older command of the agent does not reset the count
        launcher.log("overload_input_failed", card=launcher.held_task["card"], reason=reason)
        typing = record.typing
        _again(launcher, str(record.error), reason if reason == "withheld" else None)
        if reason == "withheld" and typing.phase == "paste":
            # The guarded submit key did not reach tmux. Keep checking the same draft
            # after the backoff so a withheld submit can reach the limit too.
            typing.withheld_since = None
            record.typing = typing

    def submitted() -> None:
        record.attempts += 1
        record.submitted_at = record.typing.submitted_at
        launcher.note_kankan_message()  # it sets the agent to work (agent-stops T§3.3)
        _publish(launcher)

    def allowed() -> bool:
        try:  # an agent already asked to give the card back goes on with that
            return resume_input.allowed(launcher, None if record.typing.phase == "paste"
                                        or launcher.held_task.get("suspend_cause") else False)
        except KankanError as err:
            launcher.log("overload_check_failed", error=err.message)
            return False

    resume_input.drive(launcher, record.typing, Request(
        text=PROMPT, reason=lambda reason: _reason(launcher, reason), fail=fail, allowed=allowed,
        event="overload_input", card=launcher.held_task["card"], submitted=submitted,
        validate_paste=lambda screen: message(launcher.adapter, screen) is not None, bound_withheld=True))


def _reason(launcher: Launcher, reason: Optional[str]) -> None:
    if launcher.overload.reason != reason:
        launcher.overload.reason = reason
        _publish(launcher)


def _report(launcher: Launcher) -> None:
    """`Error` and one comment for each give-up, retried until the board takes them."""
    record, now = launcher.overload, clock.monotonic()
    if record.reported or record.gave_up is None or now < record.next_report:
        return
    task, project = launcher.held_task, launcher.project
    text = messages.OVERLOAD_GAVE_UP.format(attempts=record.attempts, session=launcher.session_name(),
                                            error=str(record.error).replace("`", "'")[:ERROR_CHARS])
    try:
        labels.set_label(project, task["card"], project.cfg.labels["error"], CAUSE, launcher.store, comment=text,
                         op_id=f"overload-{task['id']}-{int(record.gave_up.timestamp())}",
                         attribution=launcher.attribution(text))
    except KankanError as err:
        launcher.log("label_failed", error=err.message)
        record.next_report = now + launcher.setting("wait_poll_seconds")
        return
    record.reported = True


def settle(launcher: Launcher) -> None:
    """With the board at hand: the `Error` goes once the agent works again or told kankan something, also after a
    restart and when an earlier removal failed."""
    record, now = launcher.overload, clock.monotonic()
    if not record.clear_error or launcher.task is None or now < record.next_report:
        return
    label = launcher.project.cfg.labels["error"]
    if launcher.load().cause(launcher.task["card"], label) == CAUSE and not launcher.clear_card_label("error", CAUSE):
        record.next_report = now + launcher.setting("wait_poll_seconds")
        return
    record.clear_error = False


# ---------------------------------------------------------------------- `kankan status`

def status_entry(state: InstanceState, held: list[str]) -> Optional[dict[str, Any]]:
    """The ``overload_recovery`` of `kankan status` (operations T§9.1)."""
    record = state.overload
    if record is None or record["card"] not in held or state.launcher_state not in ("working", "suspending") \
            or record["assignment"] != str((state.task or {}).get("assignment") or ""):
        return None
    return {key: record[key] for key in ("reason", "next_at", "attempts", "gave_up")}


def status_text(entry: dict[str, Any]) -> str:
    if entry["gave_up"] is not None:
        return messages.STATUS_OVERLOAD_GAVE_UP.format(attempts=entry["attempts"])
    if entry["reason"] is not None:
        return messages.STATUS_OVERLOAD_WAITING.format(reason=messages.OVERLOAD_RECOVERY_REASONS[entry["reason"]])
    at = datetime.fromisoformat(entry["next_at"].replace("Z", "+00:00")) if entry["next_at"] else None
    return messages.STATUS_OVERLOAD_RECOVERY.format(
        at=at.astimezone().strftime("%Y-%m-%d %H:%M") if at is not None else "?")
