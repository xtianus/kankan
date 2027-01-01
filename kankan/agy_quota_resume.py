"""Automatic recovery of an Antigravity instance stalled by its usage quota (agy-quota-resume specification).

The launcher of the stalled holder observes every report of the blocking quota (``observe``, before anything of a step
can return), pins its reset to an absolute time in ``InstanceState.agy_recovery`` and, once it is due, closes the quota
menu through `Not now` and submits ``resume`` (``act``). Each key or paste goes through ``Tmux.guarded_input``, which
checks the pane again inside the tmux server.

The agent process never outlives its launcher, so the evidence of the input in progress (``Attempt``) stays in memory;
the report, its deadline, the attempted reset, the state before the stall and a declined offer survive a restart, whose
replayed prompt waits for the deadline (``Attempt.hold``)."""
from __future__ import annotations

import dataclasses
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Optional

from kankan import clock, messages
from kankan.adapters import Classification, clean, limit_line, parse_resume, plain, program, reset_zone
from kankan.boardreader import LIVE
from kankan.errors import KankanError

if TYPE_CHECKING:
    from kankan.cards import Record
    from kankan.instancestate import AgyRecovery, InstanceState
    from kankan.launcher import Launcher, Write

HARNESS = "agy"  # the program (agy-quota-groups T§7): every harness of it recovers alike
PROMPT = "resume"
OPTIONS = ("Upgrade to AI Ultra", "Add AI credits", "Switch model", "Not now")
NOT_NOW = OPTIONS.index("Not now")
PRECISION = timedelta(minutes=1)  # a reset shown to the minute is due when that minute has ended
LATE = timedelta(minutes=10)  # a report first seen after a longer gap between polls does not date a clock time
EXPIRED_ESTIMATE = timedelta(hours=1)  # the attempted clock time repeated this soon is the old estimate, not tomorrow's
LABEL_CUTOFF = timedelta(hours=1)  # as ``labels.gc_resume_labels``
WORK_SECONDS = 10.0  # a turn that works this long continues; a shorter one may still meet the quota again
SETTLE_SECONDS = 3.0  # a ready screen this long after some work, or an answer, ended the turn
STABLE_SECONDS = 2.0  # an empty composer this long before the paste
RETRY_SECONDS = 5.0  # after a withheld input

_RULE = re.compile(r"^─{5,}(?: [^─]{1,30} ─+)?\s*$")  # the lower rule may hold the context used: ``── ctx 34% ──``
_READY = re.compile(r"^\? for shortcuts\b")
_WORKING = re.compile(r"^esc to cancel\b")
_ECHO = re.compile(rf"^> {PROMPT}\s*$", re.I)
_HEADING = re.compile(r"^Quota limit reached +\(.+\)\s*$")
_BANNER = re.compile(r"^Antigravity CLI +quota limit reached\s*$")
_KEYBOARD = re.compile(r"^Keyboard: ↑/↓ Navigate +enter Select +esc Close\s*$")
_DETAILS = (re.compile(r"^  You can upgrade to a .+ plan to receive higher rate limits\.\s*$"),
            re.compile(r"^  Purchase top-up credits in your browser\s*$"),
            re.compile(r"^  Continue with another available model \(/model\)\s*$"),
            re.compile(r"^  Wait until quota resets .+$"))
_TIP = re.compile(r"^\s*[└⎿]")
_RESET = re.compile(r"\bresets?\s+(.+?)[.\s]*$", re.I)
_ZONE = re.compile(r"\([^()]*\)")
_DATED = re.compile(r"\b(?:mon|tues?|wed(?:nes)?|thu(?:rs?)?|fri|sat(?:ur)?|sun)(?:day)?\b"
                    r"|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+\d", re.I)


# ---------------------------------------------------------------------- the screen

@dataclass(frozen=True)
class Composer:
    top: int  # the row of the rule above
    text: tuple[str, ...]  # the input rows, the first one with its ``>``

    @property
    def empty(self) -> bool:
        return len(self.text) == 1 and self.text[0].rstrip() == ">"


@dataclass(frozen=True)
class Screen:
    """A capture of Antigravity's pane. ``selected`` is the option of the quota menu, None without the exact menu."""
    rows: tuple[str, ...]
    composer: Optional[Composer]
    footer: str = ""
    selected: Optional[int] = None

    def echoes(self) -> list[int]:
        """The rows of the submitted ``resume`` prompts in the transcript."""
        end = self.composer.top if self.composer is not None else 0
        return [index for index in range(1, end) if _ECHO.match(self.rows[index]) and _RULE.match(self.rows[index - 1])]


def _composer(rows: list[str], end: int) -> Optional[Composer]:
    """The composer whose lower rule is the last non-blank row before ``end``."""
    bottom = next((index for index in range(end - 1, -1, -1) if rows[index].strip()), None)
    if bottom is None or not _RULE.match(rows[bottom]):
        return None
    top = next((index for index in range(bottom - 1, -1, -1) if _RULE.match(rows[index])), None)
    if top is None or bottom - top < 2 or not rows[top + 1].startswith(">"):
        return None
    return Composer(top, tuple(rows[top + 1:bottom]))


def _menu(rows: list[str]) -> Optional[tuple[int, Optional[Composer]]]:
    """The selected option and the composer behind the quota menu; None unless the menu is exactly the known one."""
    heading = next((index for index in range(len(rows) - 1, 0, -1) if _HEADING.match(rows[index])), None)
    if heading is None or not _BANNER.match(rows[heading - 1]):
        return None
    below = [row for row in rows[heading + 1:] if row.strip()]
    expected = 2 * len(OPTIONS)
    if not expected < len(below) <= expected + 2 or not _KEYBOARD.match(below[expected]):  # and one status row
        return None
    selected = []
    for index, option in enumerate(OPTIONS):
        row = below[2 * index].rstrip()
        if row == f"> {option}":
            selected.append(index)
        elif row != f"  {option}":
            return None
        if not _DETAILS[index].match(below[2 * index + 1]):
            return None
    return (selected[0], _composer(rows, heading - 1)) if len(selected) == 1 else None


def parse(text: str) -> Screen:
    rows = plain(text).split("\n")
    menu = _menu(rows)
    if menu is not None:
        return Screen(tuple(rows), menu[1], selected=menu[0])
    last = next((index for index in range(len(rows) - 1, -1, -1) if rows[index].strip()), None)
    if last is None:
        return Screen(tuple(rows), None)
    footer = "" if _RULE.match(rows[last]) else rows[last]
    return Screen(tuple(rows), _composer(rows, last if footer else last + 1), footer)


def _first(rows: tuple[str, ...], pattern: str) -> int:
    """The 1-based row of the first match, 0 without one: what tmux's ``#{C/r:<pattern>}`` answers."""
    return next((index + 1 for index, row in enumerate(rows) if re.search(pattern, row.rstrip())), 0)


@dataclass(frozen=True)
class Step:
    """One input: ``kind`` is ``move``, ``confirm``, ``paste``, ``submit`` or ``release`` (no input)."""
    kind: str
    checks: tuple[tuple[str, int], ...] = ()
    cursor: Optional[tuple[int, int]] = None


def _step(kind: str, screen: Screen) -> Step:
    """``kind`` with what the tmux server must still see: patterns read alike by Python and by POSIX, without the
    characters ``,``, ``}`` and ``#`` of tmux formats."""
    if kind in ("move", "confirm"):
        assert screen.selected is not None
        # every option: a selection that moved is seen also where the transcript quotes the selected row
        patterns = [*(f"^> {option} *$" for option in OPTIONS), "^Quota limit reached +[(]", "^Keyboard. ", "^> *$"]
        return Step(kind, tuple((pattern, _first(screen.rows, pattern)) for pattern in patterns))
    assert screen.composer is not None
    pattern, column = ("^> *$", 2) if kind != "submit" else (f"^> {PROMPT} *$", 2 + len(PROMPT))
    patterns = [pattern, "^[?] for shortcuts"]
    return Step(kind, tuple((item, _first(screen.rows, item)) for item in patterns), (column, screen.composer.top + 1))


# ---------------------------------------------------------------------- the deadline

def reset_token(row: Optional[str]) -> Optional[str]:
    """The reset the blocking row states, normalized; None when it states none."""
    match = _RESET.search(clean(row or ""))
    return " ".join(match.group(1).split()) if match else None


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


def deadline(record: AgyRecovery) -> Optional[datetime]:
    """The reset of the current report, None while it is unknown."""
    return None if record.get("missing") else _time(record.get("reset_at"))


def due(record: AgyRecovery) -> Optional[datetime]:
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
    phase: str = "idle"  # idle, move, confirm, paste, submit: the input whose effect is awaited
    since: float = 0.0
    before: Optional[int] = None  # the option selected before the last move
    activity: Optional[float] = None  # the session's activity when the input sequence began
    echoes: int = 0
    submitted_at: float = 0.0
    failed: Optional[str] = None
    next_try: float = 0.0
    empty_since: Optional[float] = None
    odd_since: Optional[float] = None
    work_since: Optional[float] = None
    ready_since: Optional[float] = None
    lost_since: Optional[float] = None  # neither working nor ready since then
    unsent: list[Write] = field(default_factory=list)  # a held replacement's prompt, dropped for a suspension
    worked: bool = False


def new_process(launcher: Launcher) -> None:
    """The agent process changed: nothing seen on the old pane counts."""
    launcher.agy = Attempt(hold=launcher.agy.hold, polled=launcher.agy.polled, unsent=launcher.agy.unsent)


def current(launcher: Launcher) -> Optional[AgyRecovery]:
    """The recovery of the held assignment, also after its release (``released``)."""
    if program(launcher.harness) != HARNESS or launcher.task is None:
        return None
    record = launcher.load().agy_recovery
    if record is None or record.get("assignment") != launcher.task.get("assignment"):
        return None
    return record


def open_record(launcher: Launcher) -> Optional[AgyRecovery]:
    """The recovery that still owns the stalled turn."""
    record = current(launcher)
    return None if record is None or record.get("released") or launcher.agy.worked else record


def _save(launcher: Launcher, record: Optional[AgyRecovery]) -> None:
    launcher.update(lambda state: setattr(state, "agy_recovery", record))


def clear(launcher: Launcher) -> None:
    if program(launcher.harness) != HARNESS:
        return
    launcher.agy = Attempt(polled=launcher.agy.polled)
    if launcher.load().agy_recovery is not None:
        _save(launcher, None)


def _reason(launcher: Launcher, record: AgyRecovery, reason: Optional[str]) -> None:
    if record.get("reason") != reason:
        record["reason"] = reason
        _save(launcher, record)
        if reason is not None:
            launcher.log("agy_quota_waiting", card=record["card"], reason=reason)


def _fail(launcher: Launcher, record: AgyRecovery, reason: str) -> None:
    """The attempt stopped: the user continues in the terminal, or a new report starts another one."""
    launcher.agy.failed, launcher.agy.phase = reason, "idle"
    launcher.log("agy_quota_stopped", card=record["card"], reason=reason)
    _reason(launcher, record, reason)


# ---------------------------------------------------------------------- observation

def observe(launcher: Launcher, cls: Classification) -> None:
    """Every step, before the board is checked: a report of the quota is dated by its first sight, also during an
    outage. Only local reads and the instance state."""
    if program(launcher.harness) != HARNESS:
        return
    attempt, now = launcher.agy, clock.now()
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
    if record is None and launcher.unstarted() and (
            launcher.unsent_pending is not None or any(write.initial for write in launcher.writes)):
        return  # an older turn's notice: this card's prompt has started no turn
    if attempt.worked:
        record = None  # the turn went on before this report, for example during an outage: a new stall
    attempt.work_since = attempt.ready_since = None
    token = reset_token(cls.limit_row)
    from kankan.limit_reassign import agent_identity
    pid, start = agent_identity(launcher)
    if attempt.phase == "submit" and not attempt.worked:
        if not _answered_by_limit(launcher):
            return  # still the old notice: the echo is not drawn yet
        launcher.log("agy_quota_repeated", card=launcher.task["card"])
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
    launcher.agy = Attempt(hold=attempt.hold, polled=now, unsent=attempt.unsent)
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
    fresh: AgyRecovery = {
        "card": launcher.task["card"], "assignment": str(launcher.task.get("assignment") or ""), "pid": pid,
        "start": start, "token": token, "missing": token is None, "observed_at": clock.iso(now),
        "reset_at": reset.isoformat() if reset is not None else None,
        "attempted": record["attempted"] if record is not None else None,
        "not_before": record["not_before"] if record is not None else None,
        "previous": (launcher.state if launcher.state != "limited" else record["previous"] if record is not None
                     else launcher.prev_state or "working"),
        "declined": record is not None and record["declined"], "released": False, "reason": None}
    _save(launcher, fresh)
    launcher.log("agy_quota_reported", card=fresh["card"], reset_at=fresh["reset_at"], token=token)


def _answered_by_limit(launcher: Launcher) -> bool:
    """The limit on the screen answers the submitted ``resume``: it stands below an echo that was not there before."""
    screen = parse(launcher.last_screen)
    echoes = screen.echoes()
    if len(echoes) <= launcher.agy.echoes:
        return False
    assert screen.composer is not None
    return screen.selected is not None or any(
        limit_line(launcher.adapter, row) for row in screen.rows[echoes[-1] + 1:screen.composer.top])


def _progress(launcher: Launcher, record: AgyRecovery, cls: Classification) -> None:
    """Whether the interrupted turn goes on: some seconds of work, a turn that worked or answered and ended, or an
    agent command of the task after the submission. An echo alone, or work that meets the quota at once, is none."""
    attempt, now = launcher.agy, clock.monotonic()
    screen = parse(launcher.last_screen)
    if cls.state == "working" and _WORKING.match(screen.footer):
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
    if attempt.phase == "submit" and launcher.task is not None:
        activity = launcher.load().task_activity
        if activity and activity["task_id"] == launcher.task["id"] and activity["at"] > attempt.submitted_at:
            attempt.worked = True
    if attempt.worked and launcher.state != "limited":
        clear(launcher)


def _answered(attempt: Attempt, screen: Screen) -> bool:
    echoes = screen.echoes()
    if attempt.phase != "submit" or len(echoes) <= attempt.echoes or screen.composer is None:
        return False
    return any(row.strip() and not _TIP.match(row) for row in screen.rows[echoes[-1] + 1:screen.composer.top])


def holds(launcher: Launcher) -> bool:
    """A ready or working screen does not end the stall yet."""
    return open_record(launcher) is not None


def unresolved(launcher: Launcher, cls: Classification) -> bool:
    """The stall behind a reassignment offer still stands although the notice left the screen with the menu."""
    attempt = launcher.agy
    return cls.state == "ready" and not attempt.hold and attempt.work_since is None and attempt.phase != "submit" \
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
    record = state.agy_recovery
    if program(launcher.harness) != HARNESS or record is None or record.get("released") \
            or record.get("assignment") != assignment:
        return False
    signal, task = state.signal, state.task
    return record["previous"] == "waiting_human" or (signal is not None and task is not None
                                                     and signal.get("kind") == "waiting"
                                                     and signal.get("task_id") == task.get("id"))


def _forget_reason(launcher: Launcher, record: AgyRecovery) -> None:
    """A new agent: the reason was about the previous one's screen."""
    if record["reason"] is not None:
        record["reason"] = None
        _save(launcher, record)


def started(launcher: Launcher) -> None:
    """After ``resume_held``: the prompt of a card still stalled waits for the deadline (``hold``)."""
    if program(launcher.harness) != HARNESS:
        return
    if current(launcher) is None:
        clear(launcher)
        return
    record = open_record(launcher)
    launcher.agy.hold = launcher.reconcile is None and record is not None
    if record is not None:
        _forget_reason(launcher, record)


def relogin(launcher: Launcher) -> bool:
    """After a login: the prompt sent again waits for the deadline too. True when the stall goes on."""
    record = open_record(launcher)
    if record is None or launcher.reconcile is not None:
        return False
    launcher.agy.hold = True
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
    record, attempt = open_record(launcher), launcher.agy
    if record is None:
        return
    if launcher.suspend_pending() and not attempt.hold:
        _reason(launcher, record, "suspension")
        return
    now = clock.monotonic()
    overdue = now - attempt.since >= launcher.confirm_seconds()
    if attempt.phase == "submit":
        if attempt.work_since is None and attempt.ready_since is None and overdue:
            _fail(launcher, record, "delivery")
        return
    at = due(record)
    if at is None:
        _reason(launcher, record, attempt.failed or "unknown_reset")
        return
    if clock.now() < at:
        _reason(launcher, record, None)
        return
    if attempt.work_since is not None or launcher.pane is None or launcher.session is None:
        return  # the user continued the turn by hand
    if attempt.hold and launcher.suspend_pending():
        _release(launcher, record)  # nothing to resume: the suspension is delivered as after any restart
        return
    screen = parse(launcher.last_screen)
    if attempt.failed == "menu" and screen.composer is not None and screen.composer.empty and _READY.match(screen.footer):
        attempt.failed = None  # the user closed the menu
    if attempt.failed is not None:
        _reason(launcher, record, attempt.failed)
        return
    if not _untouched(launcher, record):
        return
    step = _next(launcher, record, screen, overdue)
    if step is None or now < attempt.next_try:
        return
    if not _allowed(launcher, cls):
        attempt.next_try = now + launcher.setting("wait_poll_seconds")
        return
    # the board requests took time: the same input must still be the right one on a new capture
    screen = parse(launcher.tmux.capture(launcher.pane))
    if _kind(attempt, screen) != step.kind:
        return
    _send(launcher, record, _step(step.kind, screen), screen)


def _untouched(launcher: Launcher, record: AgyRecovery) -> bool:
    """Nobody is attached, and the session has been quiet since before the input sequence began."""
    attempt = launcher.agy
    assert launcher.pane is not None
    watch = launcher.tmux.watchers(launcher.pane)
    if watch is None:
        return False
    clients, activity = watch
    quiet = clock.now().timestamp() - activity >= max(2.0, float(launcher.setting("write_quiet_seconds")))
    if attempt.phase == "paste" and (clients or activity != attempt.activity):
        _fail(launcher, record, "delivery")  # the text in the composer may be the user's by now
        return False
    if clients:
        _reason(launcher, record, "attached")
        attempt.activity = None
        return False
    if not quiet:
        return False
    if attempt.activity != activity:
        attempt.activity, attempt.phase = activity, "idle"
    return True


def _kind(attempt: Attempt, screen: Screen) -> Optional[str]:
    """The input ``screen`` asks for next, None when it allows none."""
    composer = screen.composer
    if composer is None:
        return None
    if attempt.phase == "paste":
        text = [row.rstrip() for row in composer.text]
        return "submit" if screen.selected is None and text == [f"> {PROMPT}"] and not _READY.match(screen.footer) else None
    if not composer.empty:
        return None
    if screen.selected is not None:
        return "confirm" if screen.selected == NOT_NOW else "move"
    if not _READY.match(screen.footer):
        return None
    return "release" if attempt.hold else "paste"


def _next(launcher: Launcher, record: AgyRecovery, screen: Screen, overdue: bool) -> Optional[Step]:
    """The next input, or None while an effect is awaited or the screen allows none, with the reason to show."""
    attempt, now = launcher.agy, clock.monotonic()
    kind = _kind(attempt, screen)
    if attempt.phase == "paste":
        if kind is None and overdue:
            _fail(launcher, record, "delivery")
        return None if kind is None else _step(kind, screen)
    if attempt.phase in ("move", "confirm") and screen.selected is not None:
        moved = attempt.phase == "move" and screen.selected == (attempt.before or 0) + 1
        if not moved:
            if overdue or (attempt.phase == "move" and screen.selected != attempt.before):
                _fail(launcher, record, "menu")
            return None
    if kind is None:
        attempt.empty_since = None
        if screen.composer is not None and not screen.composer.empty:
            attempt.odd_since = None
            _reason(launcher, record, "draft")
            return None
        attempt.odd_since = attempt.odd_since if attempt.odd_since is not None else now
        if now - attempt.odd_since >= launcher.confirm_seconds():
            _reason(launcher, record, "screen")
        return None
    attempt.odd_since = None
    _reason(launcher, record, None)
    if kind in ("paste", "release"):
        attempt.phase = "idle"
        attempt.empty_since = attempt.empty_since if attempt.empty_since is not None else now
        if now - attempt.empty_since < STABLE_SECONDS:
            return None
    return _step(kind, screen)


def _held_record(launcher: Launcher) -> Optional[Record]:
    from kankan.cards import Record
    from kankan.refstore import card_ref
    task = launcher.held_task
    value = launcher.project.refs.read(card_ref(task["card"]))
    record = Record.from_blob(value.meta) if value is not None else None
    if record is None or record.holder != launcher.instance or record.assignment != task.get("assignment") \
            or record.session != launcher.held_lease.session:
        return None
    return record


def _allowed(launcher: Launcher, cls: Classification) -> bool:
    """The live board and local conditions of an input. A request to reassign the card is settled first."""
    from kankan import instances, limit_reassign, normalization_reset
    project = launcher.project
    try:
        launcher.next_reassign_poll = 0.0
        limit_reassign.poll(launcher, cls)
        if launcher.task is None or launcher.state != "limited" or limit_reassign.pending(launcher) is not None:
            return False
        card_id = launcher.task["card"]
        if normalization_reset.gated(project.refs, card_id):
            return False
        card = project.board.card(card_id, LIVE)
        blocked = launcher.input_block(card, launcher.task["phase"])
        record = _held_record(launcher)
        if record is None or limit_reassign.gated(record):
            return False
        if blocked is None and card is not None and record.stage == "analysis" and record.kind == "task" \
                and project.cfg.labels["question"] in card.label_ids:
            blocked = "question"
        if blocked is not None:
            launcher.user_action(blocked)
            return False
        assert card is not None
        if limit_reassign.requested(card, record):
            return False
        if record.kind == "question" and limit_reassign.question_settling(project, card, record):
            return False
        instances.verify_owner(project, launcher.instance, launcher.held_lease.session)
    except KankanError as err:
        launcher.log("agy_quota_check_failed", error=err.message)
        return False
    return not (launcher.stop_requested() or launcher.completion_pending() or launcher.suspend_pending())


def _send(launcher: Launcher, record: AgyRecovery, step: Step, screen: Screen) -> None:
    """One guarded input. A failure of the guarded command is treated as a sent input: only its visible effect goes on
    from here, and nothing is sent twice. A withheld input reached nothing and is tried again."""
    attempt = launcher.agy
    if step.kind == "release":
        _release(launcher, record)
        return
    assert launcher.pane is not None and attempt.activity is not None
    attempted, not_before = record.get("attempted"), record.get("not_before")
    if step.kind == "paste":
        attempt.echoes = len(screen.echoes())
    if step.kind == "submit":
        record["attempted"] = record["reset_at"]
        record["not_before"] = clock.iso(clock.now() + timedelta(seconds=launcher.setting("wait_poll_seconds")))
        _save(launcher, record)
        attempt.submitted_at = clock.now().timestamp()
    launcher.forget_turn()
    outcome = launcher.tmux.guarded_input(
        launcher.pane, checks=step.checks, cursor=step.cursor, activity=int(attempt.activity),
        text=PROMPT if step.kind == "paste" else None,
        key={"move": "Down", "confirm": "Enter", "submit": launcher.adapter.submit_key}.get(step.kind))
    launcher.log("agy_quota_input", card=record["card"], step=step.kind, outcome=outcome)
    if outcome == "withheld":
        attempt.next_try = clock.monotonic() + RETRY_SECONDS
        if step.kind == "submit":
            record["attempted"], record["not_before"] = attempted, not_before
            _save(launcher, record)
        return
    attempt.phase, attempt.since, attempt.before = step.kind, clock.monotonic(), screen.selected
    if step.kind == "submit":
        launcher.fresh_agent = False
        launcher.note_write(PROMPT)
        launcher.note_kankan_message()  # it sets the agent to work (agent-stops T§3.3)


def _release(launcher: Launcher, record: AgyRecovery) -> None:
    """The replacement agent's screen is ready after the reset: the task goes on as after any restart."""
    record["released"], record["reason"] = True, None
    record["attempted"] = record["reset_at"]
    _save(launcher, record)
    launcher.agy = Attempt(polled=launcher.agy.polled)
    launcher.log("agy_quota_released", card=record["card"])
    launcher.leave_limit()


def status_entry(state: InstanceState, held: list[str]) -> Optional[dict[str, Any]]:
    """The ``quota_recovery`` of `kankan status` for a stalled instance (operations T§9.1)."""
    record = state.agy_recovery
    if record is None or record.get("released") or record["card"] not in held \
            or state.launcher_state not in ("limited", "starting") \
            or record["assignment"] != str((state.task or {}).get("assignment") or ""):
        return None
    reset = deadline(record)
    return {"reason": record["reason"] or ("unknown_reset" if reset is None else None),
            "reset_at": None if reset is None else reset.isoformat()}


def status_text(entry: dict[str, Any]) -> str:
    reset = _time(entry["reset_at"])
    when = reset.astimezone().strftime("%Y-%m-%d %H:%M") if reset is not None else "?"
    if entry["reason"] is None:
        return messages.STATUS_QUOTA_RECOVERY.format(reset=when)
    return messages.STATUS_QUOTA_WAITING.format(reason=messages.QUOTA_RECOVERY_REASONS[entry["reason"]])
