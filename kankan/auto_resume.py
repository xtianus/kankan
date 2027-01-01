"""Automatic recovery of an instance stalled by a usage limit (agy-quota-resume and auto-resume specifications).

It serves every harness with a layout in ``resume_input``: Antigravity, Codex and Devin. The launcher of the stalled
holder observes every report of the blocking limit (``observe``, before anything of a step can return), pins its reset to
an absolute time in ``InstanceState.limit_recovery`` and, once it is due, submits ``resume``, or the suspension request of
a card the user suspended meanwhile (``act``). Devin is first asked for its usage report, which states the reset.
``resume_input.drive`` types the text, after closing Antigravity's quota menu through `Not now`.

The agent process never outlives its launcher, so the evidence of the input in progress (``Attempt``) stays in memory;
the report, its deadline, the attempted reset, the state before the stall and a declined offer survive a restart, whose
replayed prompt waits for the deadline (``Attempt.hold``)."""
from __future__ import annotations

import dataclasses
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Optional

from kankan import clock, messages, resume_input
from kankan.adapters import (DEVIN_QUOTA_BANNER, Classification, clean, devin_echo_row, devin_usage_reset, limit_line,
                             parse_resume, program, reset_zone)
from kankan.errors import KankanError
from kankan.resume_input import PROMPT, USAGE, Request, Screen, Typing

if TYPE_CHECKING:
    from kankan.instancestate import InstanceState, LimitRecovery
    from kankan.launcher import Launcher, Write

PRECISION = timedelta(minutes=1)  # a reset shown to the minute is due when that minute has ended
LATE = timedelta(minutes=10)  # a report first seen after a longer gap between polls does not date a clock time
EXPIRED_ESTIMATE = timedelta(hours=1)  # the attempted clock time repeated this soon is the old estimate, not tomorrow's
LABEL_CUTOFF = timedelta(hours=1)  # as ``labels.gc_resume_labels``
WORK_SECONDS = 10.0  # a turn that works this long continues; a shorter one may still meet the limit again
SETTLE_SECONDS = 3.0  # a ready screen this long after some work, or an answer, ended the turn

_RESET = re.compile(r"\bresets?\s+(.+?)[.\s]*$", re.I)
# the reset of a report that goes on after it: the end of its sentence, or of the row
_RESET_SENTENCE = re.compile(r"\b(?:resets?|try\s+again)\s+(.+?)(?:\.(?=\s|$)|$)", re.I)
_ZONE = re.compile(r"\([^()]*\)")
_DATED = re.compile(r"\b(?:mon|tues?|wed(?:nes)?|thu(?:rs?)?|fri|sat(?:ur)?|sun)(?:day)?\b"
                    r"|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+\d", re.I)


def supported(launcher: Launcher) -> bool:
    """kankan resumes this harness by itself."""
    return resume_input.layout(launcher.harness) is not None


def parse(launcher: Launcher) -> Screen:
    """The pane as this step captured it."""
    layout = resume_input.layout(launcher.harness)
    assert layout is not None
    return layout.parse(launcher.last_screen)


def current_notice(launcher: Launcher, cls: Classification) -> Classification:
    """A limit on the idle screen of an agent whose card's first prompt is still to be sent is an older turn's: the
    screen takes the prompt, and a limit that still holds is reported again (auto-resume T§5). Devin's usage report can
    push the notice it was asked for off the screen: as the last thing shown it stands for the notice."""
    if not supported(launcher):
        return cls
    if cls.state == "ready" and launcher.recovery.usage.phase == "submit":
        return _usage_notice(launcher) or cls
    if cls.state != "limit" or not _unprompted(launcher) or not parse(launcher).idle:
        return cls
    return Classification("ready")


def _usage_notice(launcher: Launcher) -> Optional[Classification]:
    """The limit that the report kankan asked for shows, unless something was submitted since."""
    if open_record(launcher) is None or launcher.recovery.typing.phase == "submit":
        return None
    screen = parse(launcher)
    report = screen.below_echo(USAGE)
    if not screen.idle or any(devin_echo_row(row) for row in report):
        return None
    found = devin_usage_reset([f"┃ {USAGE}", *report], clock.now())
    return None if found is None else Classification("limit", DEVIN_QUOTA_BANNER, resume_at=found[0],
                                                     resume_window=found[1])


def _unprompted(launcher: Launcher) -> bool:
    return launcher.task is not None and launcher.unstarted() and (
        launcher.unsent_pending is not None or any(write.initial for write in launcher.writes))


# ---------------------------------------------------------------------- the deadline

def reset_token(row: Optional[str]) -> Optional[str]:
    """The reset Antigravity's blocking row states, normalized; None when it states none."""
    match = _RESET.search(clean(row or ""))
    return " ".join(match.group(1).split()) if match else None


def window_token(window: Optional[str]) -> Optional[str]:
    """The same of a ``Classification.resume_window``, which joins wrapped rows and can contain the ones after it."""
    match = _RESET_SENTENCE.search(clean(window or ""))
    return re.sub(r"^at\s+", "", " ".join(match.group(1).split()), flags=re.I) if match else None


def _token(launcher: Launcher, cls: Classification) -> Optional[str]:
    return reset_token(cls.limit_row) if program(launcher.harness) == "agy" else window_token(cls.resume_window)


def _relative(token: str) -> bool:
    return re.match(r"in\b", token, re.I) is not None


def _clock_only(token: str) -> bool:
    return not _relative(token) and _DATED.search(_ZONE.sub("", token)) is None


def resolve(token: str, observed: datetime, *, late: bool = False) -> Optional[datetime]:
    """The absolute reset of a report first seen at ``observed``. None when it has no usable time, when its clock time
    cannot be dated (``late``) and when it falls in a daylight-saving change."""
    text = f"resets {token}"
    if _relative(token):
        return parse_resume(text, observed)
    if late and _clock_only(token):
        return None
    # a clock time equal to the current minute is this minute, not tomorrow's
    at = parse_resume(text, observed.replace(second=0, microsecond=0) - timedelta(microseconds=1))
    if at is None:
        return None
    if reset_zone(text) is None:
        at = at.replace(tzinfo=None)
        first, second = at.replace(fold=0).astimezone(), at.replace(fold=1).astimezone()
    else:
        first, second = at.replace(fold=0), at.replace(fold=1)
    return first if first.utcoffset() == second.utcoffset() else None


def _time(value: object) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


def deadline(record: LimitRecovery) -> Optional[datetime]:
    """The reset of the current report, None while it is unknown."""
    return None if record.get("missing") else _time(record.get("reset_at"))


def due(record: LimitRecovery) -> Optional[datetime]:
    """When recovery may start: the end of the displayed minute, and at least one poll after an earlier attempt."""
    reset = deadline(record)
    if reset is None:
        return None
    after = _time(record.get("not_before"))
    return max(reset + PRECISION, after) if after is not None else reset + PRECISION


# ---------------------------------------------------------------------- the state

@dataclass
class Attempt:
    """What the launcher knows of the current agent process; ``hold`` is a restarted agent whose prompt waits."""
    hold: bool = False
    polled: Optional[datetime] = None
    typing: Typing = field(default_factory=Typing)
    usage: Typing = field(default_factory=Typing)  # of Devin's `/usage` for this report
    work_since: Optional[float] = None
    ready_since: Optional[float] = None
    lost_since: Optional[float] = None  # neither working nor ready since then
    unsent: list[Write] = field(default_factory=list)  # a held replacement's prompt, dropped for a suspension
    worked: bool = False
    suspended: bool = False  # the submitted text was a suspension request, recorded in the task as ``suspend_cause``


def new_process(launcher: Launcher) -> None:
    """The agent process changed: nothing seen on the old pane counts."""
    launcher.recovery = Attempt(hold=launcher.recovery.hold, polled=launcher.recovery.polled, unsent=launcher.recovery.unsent)


def current(launcher: Launcher) -> Optional[LimitRecovery]:
    """The recovery of the held assignment, also after its release (``released``)."""
    if not supported(launcher) or launcher.task is None:
        return None
    record = launcher.load().limit_recovery
    if record is None or record.get("assignment") != launcher.task.get("assignment"):
        return None
    return record


def open_record(launcher: Launcher) -> Optional[LimitRecovery]:
    """The recovery that still owns the stalled turn."""
    record = current(launcher)
    return None if record is None or record.get("released") or launcher.recovery.worked else record


def _save(launcher: Launcher, record: Optional[LimitRecovery]) -> None:
    launcher.update(lambda state: setattr(state, "limit_recovery", record))


def clear(launcher: Launcher) -> None:
    if not supported(launcher):
        return
    launcher.recovery = Attempt(polled=launcher.recovery.polled)
    if launcher.load().limit_recovery is not None:
        _save(launcher, None)


def _reason(launcher: Launcher, record: LimitRecovery, reason: Optional[str]) -> None:
    if record.get("reason") != reason:
        record["reason"] = reason
        _save(launcher, record)
        if reason is not None:
            launcher.log("auto_resume_waiting", card=record["card"], reason=reason)


def _fail(launcher: Launcher, record: LimitRecovery, reason: str) -> None:
    """The attempt stopped: the user continues in the terminal, or a new report starts another one."""
    launcher.recovery.typing.failed, launcher.recovery.typing.phase = reason, "idle"
    launcher.log("auto_resume_stopped", card=record["card"], reason=reason)
    _reason(launcher, record, "draft" if reason == "withdrawn" else reason)


# ---------------------------------------------------------------------- observation

def observe(launcher: Launcher, cls: Classification) -> None:
    """Every step, before the board is checked: a report of the quota is dated by its first sight, also during an
    outage. Only local reads and the instance state."""
    if not supported(launcher):
        return
    attempt, now = launcher.recovery, clock.now()
    late = attempt.polled is not None and now - attempt.polled > LATE
    attempt.polled = now
    if launcher.task is None or launcher.state in ("starting", "logged_out", "stopping", "closing", "idle"):
        return
    record = current(launcher)
    if cls.state != "limit":
        if record is not None:
            _progress(launcher, record, cls)
        return
    if launcher.completion_pending():
        return
    if record is None and _unprompted(launcher):
        return  # an older turn's notice: this card's prompt has started no turn
    if attempt.worked:
        record = None  # the turn went on before this report, for example during an outage: a new stall
    attempt.work_since = attempt.ready_since = None
    token = _token(launcher, cls)
    from kankan.limit_reassign import agent_identity
    pid, start = agent_identity(launcher)
    if attempt.typing.phase == "submit" and not attempt.worked:
        if not _answered_by_limit(launcher):
            return  # still the old notice: the echo is not drawn yet
        launcher.log("auto_resume_repeated", card=launcher.task["card"])
        if attempt.suspended:
            _forget_cause(launcher)  # the request waits for the new reset, and is withdrawn when the user undoes the change
    elif record is not None and not record.get("released") and (record["pid"], record["start"]) == (pid, start):
        known = record.get("token")
        if token == known or token is None:
            if bool(record.get("missing")) != (token is None):
                record["missing"] = token is None
                _save(launcher, record)
            return
        found, old = resolve(token, now, late=late), _time(record.get("reset_at"))
        if known is not None and _relative(token) and _relative(known) and found is not None and old is not None \
                and abs(found - old) < 2 * PRECISION:
            return  # the same countdown, redrawn
    asked = attempt.usage if token is not None and attempt.typing.phase != "submit" else Typing()
    launcher.recovery = Attempt(hold=attempt.hold, polled=now, unsent=attempt.unsent, usage=asked)
    reset = resolve(token, now, late=late) if token is not None else None
    attempted = _time(record["attempted"]) if record is not None else None
    earlier = attempted or (_time(record["reset_at"]) if record is not None else None)
    if reset is not None and earlier is not None and token is not None:
        same_clock = _clock_only(token) and reset.astimezone().strftime("%H:%M") == earlier.astimezone().strftime("%H:%M")
        repeated = same_clock and timedelta() <= now - earlier < EXPIRED_ESTIMATE
        if attempted is None:
            reset = earlier if repeated else reset  # a replacement repeats the reset that just passed: not tomorrow's
        elif repeated or reset <= attempted:
            reset = None  # the estimate already used, not a new one
    fresh: LimitRecovery = {
        "card": launcher.task["card"], "assignment": str(launcher.task.get("assignment") or ""), "pid": pid,
        "start": start, "token": token, "missing": token is None, "observed_at": clock.iso(now),
        "reset_at": reset.isoformat() if reset is not None else None,
        "attempted": record["attempted"] if record is not None else None,
        "not_before": record["not_before"] if record is not None else None,
        "previous": (launcher.state if launcher.state != "limited" else record["previous"] if record is not None
                     else launcher.prev_state or "working"),
        "declined": record is not None and record["declined"], "released": False, "reason": None}
    _save(launcher, fresh)
    launcher.log("auto_resume_reported", card=fresh["card"], reset_at=fresh["reset_at"], token=token)


def _answered_by_limit(launcher: Launcher) -> bool:
    """The limit on the screen answers the submitted text: it stands below an echo that was not there before."""
    screen, typing = parse(launcher), launcher.recovery.typing
    if not screen.new_echo(typing.text, typing.echoes, typing.answer):
        return False
    return screen.selected is not None or any(limit_line(launcher.adapter, row) for row in screen.below_echo(typing.text))


def _progress(launcher: Launcher, record: LimitRecovery, cls: Classification) -> None:
    """Whether the interrupted turn goes on: some seconds of work, a turn that worked or answered and ended, or an
    agent command of the task after the submission. An echo alone, or work that meets the quota at once, is none."""
    attempt, now = launcher.recovery, clock.monotonic()
    screen = parse(launcher)
    if cls.state == "working" and screen.working:
        attempt.ready_since = attempt.lost_since = None
        attempt.work_since = attempt.work_since if attempt.work_since is not None else now
        attempt.worked = attempt.worked or now - attempt.work_since >= WORK_SECONDS
    elif cls.state == "ready" and (attempt.work_since is not None or _answered(attempt, screen)):
        attempt.lost_since = None
        attempt.ready_since = attempt.ready_since if attempt.ready_since is not None else now
        attempt.worked = attempt.worked or now - attempt.ready_since >= SETTLE_SECONDS
    else:
        attempt.ready_since = None
        attempt.lost_since = attempt.lost_since if attempt.lost_since is not None else now
        if now - attempt.lost_since >= launcher.confirm_seconds():
            attempt.work_since = None  # some other screen followed the work: ``act`` reports it
    if attempt.typing.phase == "submit" and launcher.task is not None:
        activity = launcher.load().task_activity
        if activity and activity["task_id"] == launcher.task["id"] and activity["at"] > attempt.typing.submitted_at:
            attempt.worked = True
    if attempt.worked and launcher.state != "limited":
        clear(launcher)


def _answered(attempt: Attempt, screen: Screen) -> bool:
    typing = attempt.typing
    return typing.phase == "submit" and screen.new_echo(typing.text, typing.echoes, typing.answer) \
        and bool(screen.below_echo(typing.text))


def holds(launcher: Launcher) -> bool:
    """A ready or working screen does not end the stall yet."""
    return open_record(launcher) is not None


def unresolved(launcher: Launcher, cls: Classification) -> bool:
    """The stall behind a reassignment offer still stands although the notice left the screen with the menu."""
    attempt = launcher.recovery
    return cls.state == "ready" and not attempt.hold and attempt.work_since is None and attempt.typing.phase != "submit" \
        and open_record(launcher) is not None


def entered(launcher: Launcher) -> None:
    """The launcher became ``limited``: the state to return to, also after a restart."""
    record = open_record(launcher)
    if record is not None and launcher.prev_state is not None and record["previous"] != launcher.prev_state:
        record["previous"] = launcher.prev_state
        _save(launcher, record)


def estimate(launcher: Launcher, cls: Classification) -> Optional[Classification]:
    """``cls`` with the pinned reset for the `Resume` label; None when the label is left as it is (a reset past the
    cleanup's cutoff)."""
    record = open_record(launcher)
    if record is None:
        return cls
    reset = deadline(record)
    if reset is not None and clock.now() - reset > LABEL_CUTOFF:
        return None
    return dataclasses.replace(cls, resume_at=reset, resume_window=None if reset is None else reset.isoformat())


def decline(launcher: Launcher) -> None:
    """The user deleted the reassignment offer: kept across a restart of the agent."""
    record = open_record(launcher)
    if record is not None:
        record["declined"] = True
        _save(launcher, record)


def declined(launcher: Launcher) -> bool:
    record = open_record(launcher)
    return record is not None and record["declined"]


# ---------------------------------------------------------------------- restart, login, reassignment

def waited(launcher: Launcher, state: InstanceState, assignment: Optional[str]) -> bool:
    """Before the stall, or by an unread signal, the agent already waited for the user."""
    record = state.limit_recovery
    if not supported(launcher) or record is None or record.get("released") \
            or record.get("assignment") != assignment:
        return False
    signal, task = state.signal, state.task
    return record["previous"] == "waiting_human" or (signal is not None and task is not None
                                                     and signal.get("kind") == "waiting"
                                                     and signal.get("task_id") == task.get("id"))


def _forget_reason(launcher: Launcher, record: LimitRecovery) -> None:
    """A new agent: the reason was about the previous one's screen."""
    if record["reason"] is not None:
        record["reason"] = None
        _save(launcher, record)


def started(launcher: Launcher) -> None:
    """After ``resume_held``: the prompt of a card still stalled waits for the deadline (``hold``)."""
    if not supported(launcher):
        return
    if current(launcher) is None:
        clear(launcher)
        return
    record = open_record(launcher)
    launcher.recovery.hold = launcher.reconcile is None and record is not None
    if record is not None:
        _forget_reason(launcher, record)


def relogin(launcher: Launcher) -> bool:
    """After a login: the prompt sent again waits for the deadline too. True when the stall goes on."""
    record = open_record(launcher)
    if record is None or launcher.reconcile is not None:
        return False
    launcher.recovery.hold = True
    _forget_reason(launcher, record)
    if record["previous"] == "waiting_human":
        if launcher.prev_state != "starting":  # else ``resume_held`` decided the writes, new input included
            launcher.writes = []
            launcher.waiting_saw_ready = True
    return True


def previous(launcher: Launcher) -> str:
    record = open_record(launcher)
    return "waiting_human" if record is not None and record["previous"] == "waiting_human" else "working"


def retire_due(launcher: Launcher) -> None:
    """The former conversation of a reassigned card ends at its known reset, without any input."""
    episode = launcher.load().limit_episode
    marker = episode.get("retire") if isinstance(episode, dict) else None
    at = _time(marker.get("due")) if isinstance(marker, dict) else None
    if at is not None and clock.now() >= at:
        from kankan import limit_reassign
        limit_reassign.retire(launcher)


# ---------------------------------------------------------------------- the recovery

def act(launcher: Launcher, cls: Classification) -> None:
    """In ``limited`` with a card, after its board checks: at most one input per step once the reset is due."""
    record, attempt = open_record(launcher), launcher.recovery
    if record is None:
        return
    typing, now = attempt.typing, clock.monotonic()
    if typing.phase == "submit":
        if attempt.work_since is None and attempt.ready_since is None \
                and now - typing.since >= launcher.confirm_seconds():
            _fail(launcher, record, "delivery")
        return
    if _ask_usage(launcher, record, cls):
        return
    at = due(record)
    if at is None:
        _reason(launcher, record, typing.failed or "unknown_reset")
        return
    if clock.now() < at:
        _reason(launcher, record, None)
        return
    if attempt.work_since is not None or launcher.pane is None or launcher.session is None:
        return  # the user continued the turn by hand
    pending = launcher.suspend_pending()
    if attempt.hold and pending is not None:
        _release(launcher, record)  # nothing to resume: the suspension is delivered as after any restart
        return
    if typing.failed in ("withdrawn", "draft") and parse(launcher).idle:
        typing.failed = None  # the unsubmitted request was cleared from the composer
    if typing.failed == "menu" and parse(launcher).idle:
        typing.failed = None  # the user closed the menu
    if typing.failed is not None:
        _reason(launcher, record, "draft" if typing.failed == "withdrawn" else typing.failed)
        return
    # asked before the stall to give the card back: asked again, whatever the board says now (agent-stops F§2)
    asked = launcher.held_task.get("suspend_cause")
    cause = asked or (pending or {}).get("reason")
    text = messages.SUSPEND_REQUEST.format(reason=messages.SUSPEND_REASONS.get(cause, cause)) if cause else PROMPT
    if typing.phase == "paste":
        if typing.text.split() != text.split() and typing.text != PROMPT:
            _fail(launcher, record, "withdrawn")  # the unsubmitted request remains in the composer
            return
        text = typing.text  # a pasted resume still goes first, and a request keeps its spacing
    elif cause:
        screen = parse(launcher)
        # A visible echo may look identical to the new draft in tmux's first-match search.
        echoes = [screen.rows[index] for index in screen.echoes(text)
                  if screen.rows[index].startswith(screen.layout.marker + " ")]
        if echoes:
            spacing = 1
            for row in echoes:
                body = row[len(screen.layout.marker):].lstrip()
                first_word = body.split(maxsplit=1)[0]
                rest = body[len(first_word):]
                spacing = max(spacing, len(rest) - len(rest.lstrip()))
            text = (" " * (spacing + 1)).join(text.split())
    before = record["attempted"], record["not_before"]

    def submitting() -> None:
        record["attempted"] = record["reset_at"]
        record["not_before"] = clock.iso(clock.now() + timedelta(seconds=launcher.setting("wait_poll_seconds")))
        _save(launcher, record)
        if text != PROMPT:
            launcher.forget_turn()
            if not asked:
                _note_cause(launcher, str(cause))

    def withheld() -> None:
        record["attempted"], record["not_before"] = before
        _save(launcher, record)
        if text != PROMPT and not asked:
            _forget_cause(launcher)

    def submitted() -> None:
        attempt.suspended = text != PROMPT and not asked
        launcher.note_kankan_message()  # it sets the agent to work (agent-stops T§3.3)

    resume_input.drive(launcher, typing, Request(
        text=text, reason=lambda reason: _reason(launcher, record, reason),
        fail=lambda reason: _fail(launcher, record, reason),
        allowed=lambda: _allowed(launcher, cls, None if asked else pending is not None),
        event="auto_resume_input", card=record["card"], submitting=submitting, withheld=withheld, submitted=submitted,
        release=(lambda: _release(launcher, record)) if attempt.hold else None))


def _note_cause(launcher: Launcher, cause: str) -> None:
    """Before the request reaches the agent, whose `kankan yield` finds it at once (agent-stops T§1.2)."""
    launcher.mark_task(suspend_cause=cause)


def _forget_cause(launcher: Launcher) -> None:
    task = launcher.held_task
    task.pop("suspend_cause", None)

    def drop(state: InstanceState) -> None:
        if state.task is not None and state.task.get("id") == task["id"]:
            state.task.pop("suspend_cause", None)
    launcher.update(drop)


def _ask_usage(launcher: Launcher, record: LimitRecovery, cls: Classification) -> bool:
    """Devin's quota notice states no reset: its usage report is asked for once per notice. True while that goes on.
    While the text stands in the composer, Devin's suggestion below it can hide the notice from the classifier."""
    attempt = launcher.recovery
    usage = attempt.usage
    notice = cls.state == "limit" and cls.pattern == DEVIN_QUOTA_BANNER and _token(launcher, cls) is None
    if attempt.hold or usage.failed or usage.phase == "submit" or not (notice or usage.phase == "paste"):
        return False

    def fail(reason: str) -> None:
        if usage.phase == "paste" and _user_came(launcher, usage):
            # its submit key was not sent and the report calls no model: asked anew, once ``drive`` allows a paste again
            attempt.usage = Typing()
            return
        usage.failed, usage.phase = reason, "idle"
        launcher.log("auto_resume_stopped", card=record["card"], reason="usage")
    resume_input.drive(launcher, usage, Request(
        text=USAGE, reason=lambda reason: _reason(launcher, record, reason), fail=fail, allowed=lambda: True,
        event="auto_resume_usage_asked", card=record["card"]))
    return True


def _user_came(launcher: Launcher, typing: Typing) -> bool:
    """A user is on the pane, or was since the input sequence began."""
    assert launcher.pane is not None
    watch = launcher.tmux.watchers(launcher.pane)
    return watch is not None and (watch[0] > 0 or watch[1] != typing.activity)


def _allowed(launcher: Launcher, cls: Classification, suspension: Optional[bool]) -> bool:
    """The live checks of an input. A request to reassign the card is settled first."""
    from kankan import limit_reassign
    try:
        launcher.next_reassign_poll = 0.0
        limit_reassign.poll(launcher, cls)
        if launcher.task is None or launcher.state != "limited" or limit_reassign.pending(launcher) is not None:
            return False
        return resume_input.allowed(launcher, suspension)
    except KankanError as err:
        launcher.log("auto_resume_check_failed", error=err.message)
        return False


def _release(launcher: Launcher, record: LimitRecovery) -> None:
    """The replacement agent's screen is ready after the reset: the task goes on as after any restart."""
    record["released"], record["reason"] = True, None
    record["attempted"] = record["reset_at"]
    _save(launcher, record)
    launcher.recovery = Attempt(polled=launcher.recovery.polled)
    launcher.log("auto_resume_released", card=record["card"])
    launcher.leave_limit()


def status_entry(state: InstanceState, held: list[str]) -> Optional[dict[str, Any]]:
    """The ``quota_recovery`` of `kankan status` for a stalled instance (operations T§9.1)."""
    record, task = state.limit_recovery, state.task or {}
    if record is None or record.get("released") or record["card"] not in held \
            or state.launcher_state not in ("limited", "starting") \
            or record["assignment"] != str(task.get("assignment") or ""):
        return None
    reset = deadline(record)
    reason = record["reason"] or ("unknown_reset" if reset is None else None)
    if reason is None and ((state.suspend_requested or {}).get("task_id") == task.get("id") or task.get("suspend_cause")):
        reason = "suspension"
    return {"reason": reason, "reset_at": None if reset is None else reset.isoformat()}


def status_text(entry: dict[str, Any]) -> str:
    reset = _time(entry["reset_at"])
    when = reset.astimezone().strftime("%Y-%m-%d %H:%M") if reset is not None else "?"
    if entry["reason"] is None:
        return messages.STATUS_QUOTA_RECOVERY.format(reset=when)
    return messages.STATUS_QUOTA_WAITING.format(
        reason=messages.QUOTA_RECOVERY_REASONS[entry["reason"]].format(reset=when))
