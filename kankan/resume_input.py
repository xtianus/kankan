"""The input line of each harness kankan resumes by itself, and the guarded typing of one text into it (auto-resume
technical §3–4).

``LAYOUTS`` maps a program to its ``Layout``, which parses a visible capture into a ``Screen``. ``drive`` types one text
(``Request``), at most one input per step: an empty input line that nobody touches, the live board check, a new capture,
a paste, then the submit key once the input line holds exactly the text. Each input goes through ``Tmux.guarded_input``,
which checks the pane again inside the tmux server. ``Typing`` keeps the evidence of the sequence in progress."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Callable, Optional

from kankan import adapters, clock
from kankan.adapters import plain, program
from kankan.boardreader import LIVE

if TYPE_CHECKING:
    from kankan.cards import Record
    from kankan.launcher import Launcher

PROMPT = "resume"
USAGE = "/usage"  # Devin's usage report
PINNED = (PROMPT, USAGE)  # the texts whose row the tmux server checks: a longer one can wrap
STABLE_SECONDS = 2.0  # an empty composer this long before the paste
RETRY_SECONDS = 5.0  # after a withheld input
ECHO_CHARS = 20  # the first row of a wrapped echo has at least these characters of its text

OPTIONS = ("Upgrade to AI Ultra", "Add AI credits", "Switch model", "Not now")
NOT_NOW = OPTIONS.index("Not now")


@dataclass(frozen=True)
class Composer:
    top: int  # the row of the rule above
    text: tuple[str, ...]  # the input rows, the first one with its marker

    @property
    def typed(self) -> str:
        """What the rows hold, without the marker and any whitespace: how the harness wraps a text does not matter."""
        return "".join("".join([self.text[0][1:], *self.text[1:]]).split())


@dataclass(frozen=True)
class Screen:
    """A capture of the pane. ``selected`` is the option of Antigravity's quota menu, None without the exact menu."""
    layout: Layout
    rows: tuple[str, ...]
    composer: Optional[Composer]
    idle: bool = False  # the empty input line of an agent at rest
    working: bool = False
    selected: Optional[int] = None

    def echoes(self, text: str = PROMPT) -> list[int]:
        """The rows of the transcript where a submitted ``text`` begins."""
        return [] if self.composer is None else self.layout.echoes(self.rows[:self.composer.top], text)

    def new_echo(self, text: str, echoes: int, answer: tuple[str, ...]) -> bool:
        """``text`` was submitted since the screen showed ``echoes`` echoes and ``answer`` below the last of them. In a
        low pane an older echo can scroll off as the new one appears: then something else follows the last echo."""
        found = len(self.echoes(text))
        return found > echoes or (found > 0 and bool(answer) and self.below_echo(text)[:len(answer)] != answer)

    def below_echo(self, text: str) -> tuple[str, ...]:
        """The transcript below the last echo of ``text``, the rows of the echo itself and the harness's hints apart."""
        found = self.echoes(text)
        if not found or self.composer is None:
            return ()
        rows = self.rows[found[-1]:self.composer.top]
        end = self.layout.echo_end(rows)
        return tuple(row for row in rows[end:] if row.strip() and not self.layout.hint.match(row))

    def holds(self, text: str) -> bool:
        return self.composer is not None and not self.idle and self.composer.typed == "".join(text.split())

    def blank(self) -> bool:
        """The input line is empty."""
        return self.composer is not None and (self.idle or self.working or self.composer.typed == "")


def _last(rows: list[str]) -> Optional[int]:
    return next((index for index in range(len(rows) - 1, -1, -1) if rows[index].strip()), None)


def _begins(row: str, text: str) -> bool:
    """The echo row ``row``, without its mark, shows the beginning of ``text``."""
    row = " ".join(row.split())
    text = " ".join(text.split())
    return row.casefold() == text.casefold() or (len(row) >= ECHO_CHARS and text.startswith(row))


class Layout:
    """One harness's input line. ``marker`` begins its first row."""
    marker = ""
    hint = re.compile(r"(?!)")  # transcript rows that are no answer of the agent
    idle_guard = ""  # a pattern that only the empty input line of an agent at rest matches

    def parse(self, text: str) -> Screen:
        raise NotImplementedError

    def echoes(self, rows: tuple[str, ...], text: str) -> list[int]:
        raise NotImplementedError

    def echo_end(self, rows: tuple[str, ...]) -> int:
        """Of ``rows``, which begin with an echo: how many belong to it. A wrapped echo ends at a blank row."""
        return 1

    def paste_checks(self) -> list[str]:
        return [self.idle_guard]

    def submit_checks(self, text: str) -> list[str]:
        pinned = [f"^{self.marker} {text} *$"] if text in PINNED else []
        return [*pinned, self.idle_guard]


class _Antigravity(Layout):
    """An empty ``>`` row between two rules and ``? for shortcuts`` in the footer; the quota menu replaces the footer."""
    marker = ">"
    hint = re.compile(r"^\s*[└⎿]")
    idle_guard = "^[?] for shortcuts"
    RULE = re.compile(r"^─{5,}(?: [^─]{1,30} ─+)?\s*$")  # the lower rule may hold the context used: ``── ctx 34% ──``
    READY = re.compile(r"^\? for shortcuts\b")
    WORKING = re.compile(r"^esc to cancel\b")
    HEADING = re.compile(r"^Quota limit reached +\(.+\)\s*$")
    BANNER = re.compile(r"^Antigravity CLI +quota limit reached\s*$")
    KEYBOARD = re.compile(r"^Keyboard: ↑/↓ Navigate +enter Select +esc Close\s*$")
    DETAILS = (re.compile(r"^  You can upgrade to a .+ plan to receive higher rate limits\.\s*$"),
               re.compile(r"^  Purchase top-up credits in your browser\s*$"),
               re.compile(r"^  Continue with another available model \(/model\)\s*$"),
               re.compile(r"^  Wait until quota resets .+$"))

    def _composer(self, rows: list[str], end: int) -> Optional[Composer]:
        """The composer whose lower rule is the last non-blank row before ``end``."""
        bottom = _last(rows[:end])
        if bottom is None or not self.RULE.match(rows[bottom]):
            return None
        top = next((index for index in range(bottom - 1, -1, -1) if self.RULE.match(rows[index])), None)
        if top is None or bottom - top < 2 or not rows[top + 1].startswith(">"):
            return None
        return Composer(top, tuple(rows[top + 1:bottom]))

    def _menu(self, rows: list[str]) -> Optional[tuple[int, Optional[Composer]]]:
        """The selected option and the composer behind the quota menu; None unless the menu is exactly the known one."""
        heading = next((index for index in range(len(rows) - 1, 0, -1) if self.HEADING.match(rows[index])), None)
        if heading is None or not self.BANNER.match(rows[heading - 1]):
            return None
        below = [row for row in rows[heading + 1:] if row.strip()]
        expected = 2 * len(OPTIONS)
        if not expected < len(below) <= expected + 2 or not self.KEYBOARD.match(below[expected]):  # and one status row
            return None
        selected = []
        for index, option in enumerate(OPTIONS):
            row = below[2 * index].rstrip()
            if row == f"> {option}":
                selected.append(index)
            elif row != f"  {option}":
                return None
            if not self.DETAILS[index].match(below[2 * index + 1]):
                return None
        return (selected[0], self._composer(rows, heading - 1)) if len(selected) == 1 else None

    def parse(self, text: str) -> Screen:
        rows = plain(text).split("\n")
        menu = self._menu(rows)
        if menu is not None:
            return Screen(self, tuple(rows), menu[1], selected=menu[0])
        last = _last(rows)
        if last is None:
            return Screen(self, tuple(rows), None)
        footer = "" if self.RULE.match(rows[last]) else rows[last]
        composer = self._composer(rows, last if footer else last + 1)
        empty = composer is not None and len(composer.text) == 1 and composer.text[0].rstrip() == ">"
        return Screen(self, tuple(rows), composer, idle=empty and self.READY.match(footer) is not None,
                      working=self.WORKING.match(footer) is not None)

    def echoes(self, rows: tuple[str, ...], text: str) -> list[int]:
        return [index for index in range(1, len(rows)) if rows[index].startswith("> ")
                and _begins(rows[index][2:], text) and self.RULE.match(rows[index - 1])]


class _Codex(Layout):
    """A ``›`` row between two rules, then status rows; the last one is the footer, drawn only under an empty line."""
    marker = "›"
    idle_guard = "^ *← for agents"
    RULE = re.compile(r"^─{5,}")
    FOOTER = re.compile(r"^\s*← for agents · \? for shortcuts")
    WORKING = re.compile(r"^[•◦] .*\([^()]*\besc to interrupt\b[^()]*\)\s*$")

    def parse(self, text: str) -> Screen:
        rows = plain(text).split("\n")
        rules = [index for index, row in enumerate(rows) if self.RULE.match(row)]
        if len(rules) < 2 or rules[-1] - rules[-2] < 2 or not rows[rules[-2] + 1].startswith("›"):
            return Screen(self, tuple(rows), None)
        top, bottom = rules[-2], rules[-1]
        composer = Composer(top, tuple(rows[top + 1:bottom]))
        idle = len(composer.text) == 1 and any(self.FOOTER.match(row) for row in rows[bottom + 1:])
        progress = _last(rows[:top])
        working = progress is not None and self.WORKING.match(rows[progress]) is not None
        return Screen(self, tuple(rows), composer, idle=idle and not working, working=working)

    def echoes(self, rows: tuple[str, ...], text: str) -> list[int]:
        return [index for index, row in enumerate(rows) if row.startswith("› ") and _begins(row[2:], text)]

    def echo_end(self, rows: tuple[str, ...]) -> int:
        return next((index for index, row in enumerate(rows) if index and not row.startswith("  ")), len(rows))


class _Devin(Layout):
    """A ``❭`` row between two rules, then the model's row, which a draft leaves there."""
    marker = "❭"
    hint = re.compile(r"^\s*● ")
    idle_guard = "^❭ Ask Devin to build features. fix bugs. or work on your code"
    RESTING = re.compile(r"^❭ ask devin\b", re.I)

    def parse(self, text: str) -> Screen:
        rows = adapters.devin_rows(text)
        span = adapters.devin_composer_span(rows)
        if span is None:
            return Screen(self, tuple(rows), None)
        composer = Composer(span[0] - 1, tuple(rows[span[0]:span[1]]))
        idle = adapters.devin_composer(text) == "empty" and self.RESTING.match(composer.text[0]) is not None
        return Screen(self, tuple(rows), composer, idle=idle, working=adapters.devin_working_composer(text))

    def echoes(self, rows: tuple[str, ...], text: str) -> list[int]:
        found = []
        for index, row in enumerate(rows):
            if adapters.devin_echo_row(row) and (index == 0 or not adapters.devin_echo_row(rows[index - 1])):
                if _begins(adapters.devin_echo_text([row])[0], text):
                    found.append(index)
        return found

    def echo_end(self, rows: tuple[str, ...]) -> int:
        return next((index for index, row in enumerate(rows) if not adapters.devin_echo_row(row)), len(rows))


LAYOUTS: dict[str, Layout] = {"agy": _Antigravity(), "codex": _Codex(), "devin": _Devin()}


def layout(harness: str) -> Optional[Layout]:
    """The layout of ``harness``; None for a harness kankan types nothing into (Claude Code)."""
    return LAYOUTS.get(program(harness))


# ---------------------------------------------------------------------- the guard

@dataclass(frozen=True)
class Step:
    """One input: ``kind`` is ``move``, ``confirm``, ``paste``, ``submit`` or ``release`` (no input)."""
    kind: str
    checks: tuple[tuple[str, int], ...] = ()
    cursor: Optional[tuple[int, int]] = None
    valid: bool = True


def first_row(rows: tuple[str, ...], pattern: str) -> int:
    """The 1-based row of the first match, 0 without one: what tmux's ``#{C/r:<pattern>}`` answers."""
    return next((index + 1 for index, row in enumerate(rows) if re.search(pattern, row.rstrip())), 0)


def _literal_row(rows: tuple[str, ...], index: int) -> Optional[tuple[str, int]]:
    row = rows[index].rstrip()
    escaped = "".join("\\" + char if char in r".[]\*^$+?(){}|" else char for char in row)
    pattern = "^" + escaped + " *$"
    return (pattern, index + 1) if first_row(rows, pattern) == index + 1 else None


def make_step(kind: str, screen: Screen, text: str = PROMPT) -> Step:
    """Build the tmux guard with patterns read alike by Python and POSIX regex engines."""
    if kind in ("move", "confirm"):
        assert screen.selected is not None
        # every option: a selection that moved is seen also where the transcript quotes the selected row
        patterns = [*(f"^> {option} *$" for option in OPTIONS), "^Quota limit reached +[(]", "^Keyboard. ", "^> *$"]
        return Step(kind, tuple((pattern, first_row(screen.rows, pattern)) for pattern in patterns))
    assert screen.composer is not None
    cursor: Optional[tuple[int, int]] = None
    if kind == "submit":
        patterns = screen.layout.submit_checks(text)
        if len(screen.composer.text) == 1:
            cursor = (2 + len(text), screen.composer.top + 1)
        if text not in PINNED:
            checks = [(item, first_row(screen.rows, item)) for item in patterns]
            top = screen.composer.top
            bottom = top + len(screen.composer.text) + 1
            if len(screen.composer.text) > 1:
                cursor = (len(screen.composer.text[-1].rstrip()), bottom - 1)
            for index in range(top + 1, bottom):
                check = _literal_row(screen.rows, index)
                if check is None:
                    return Step(kind, valid=False)
                checks.append(check)
            # The top and bottom rules can be identical. In that case use the first
            # status row below the composer to detect an added continuation row.
            boundary = _literal_row(screen.rows, bottom)
            if boundary is None:
                footer = next((index for index in range(bottom + 1, len(screen.rows))
                               if screen.rows[index].strip()), None)
                if footer is not None:
                    boundary = _literal_row(screen.rows, footer)
                    if boundary is None:
                        return Step(kind, valid=False)
            if boundary is not None:
                checks.append(boundary)
            return Step(kind, tuple(checks), cursor)
    else:
        patterns = screen.layout.paste_checks()
        cursor = (2, screen.composer.top + 1)
    return Step(kind, tuple((item, first_row(screen.rows, item)) for item in patterns), cursor)


# ---------------------------------------------------------------------- the sequence

@dataclass
class Typing:
    """The input sequence in progress, as far as it was seen on the pane."""
    phase: str = "idle"  # idle, move, confirm, paste, submit: the input whose effect is awaited
    text: str = PROMPT  # of the paste in progress
    since: float = 0.0
    before: Optional[int] = None  # the option selected before the last move
    activity: Optional[float] = None  # the session's activity when the input sequence began
    echoes: int = 0  # of the text, before the paste
    answer: tuple[str, ...] = ()  # below the last of them, before the paste
    submitted_at: float = 0.0  # wall time
    failed: Optional[str] = None
    next_try: float = 0.0
    empty_since: Optional[float] = None
    odd_since: Optional[float] = None
    withheld_since: Optional[float] = None


def _nothing() -> None:
    return None


@dataclass(frozen=True)
class Request:
    """What ``drive`` types and whom it tells. ``reason`` gets why it waits (a key of ``QUOTA_RECOVERY_REASONS``, or
    None), ``fail`` the end of a sequence whose effect is uncertain. ``submitting`` runs before the submit key,
    ``withheld`` when that key was not sent after all, ``submitted`` once it may have been. With ``release`` nothing is
    typed: it is called instead, when the paste would be due."""
    text: str
    reason: Callable[[Optional[str]], None]
    fail: Callable[[str], None]
    allowed: Callable[[], bool]
    event: str  # the log event of an input
    card: str
    submitting: Callable[[], None] = field(default=_nothing)
    withheld: Callable[[], None] = field(default=_nothing)
    submitted: Callable[[], None] = field(default=_nothing)
    release: Optional[Callable[[], None]] = None
    validate_paste: Optional[Callable[[Screen], bool]] = None
    bound_withheld: bool = False


def drive(launcher: Launcher, typing: Typing, request: Request) -> None:
    """At most one input towards the submission of ``request.text``; what follows the submission is the caller's."""
    shape = layout(launcher.harness)
    if shape is None or launcher.pane is None or launcher.session is None or typing.phase == "submit":
        return
    if launcher.delivery is not None:  # an earlier input may still reach the agent
        if launcher.delivery["failed"]:
            request.reason("delivery")
        return
    now = clock.monotonic()
    overdue = now - typing.since >= launcher.confirm_seconds()
    if not _untouched(launcher, typing, request):
        return
    screen = shape.parse(launcher.last_screen)
    step = _next(launcher, typing, request, screen, overdue)
    if step is None or now < typing.next_try:
        return
    if launcher.awaiting is not None or not request.allowed():
        typing.next_try = now + launcher.setting("wait_poll_seconds")
        return
    # the board requests took time: the same input must still be the right one on a new capture
    screen = shape.parse(launcher.tmux.capture(launcher.pane))
    if _kind(typing, request, screen) != step.kind:
        return
    if step.kind == "paste" and request.validate_paste is not None and not request.validate_paste(screen):
        return
    _send(launcher, typing, request, make_step(step.kind, screen, request.text), screen)


def _untouched(launcher: Launcher, typing: Typing, request: Request) -> bool:
    """Nobody is attached, and the session has been quiet since before the input sequence began."""
    assert launcher.pane is not None
    watch = launcher.tmux.watchers(launcher.pane)
    if watch is None:
        return False
    clients, activity = watch
    quiet = clock.now().timestamp() - activity >= max(2.0, float(launcher.setting("write_quiet_seconds")))
    if typing.phase == "paste" and (clients or activity != typing.activity):
        request.fail("delivery")  # the text in the composer may be the user's by now
        return False
    if clients:
        request.reason("attached")
        typing.activity = None
        return False
    if not quiet:
        return False
    if typing.activity != activity:
        typing.activity, typing.phase = activity, "idle"
        typing.withheld_since = None
    return True


def _kind(typing: Typing, request: Request, screen: Screen) -> Optional[str]:
    """The input ``screen`` asks for next, None when it allows none."""
    if screen.composer is None:
        return None
    if typing.phase == "paste":
        return "submit" if screen.selected is None and screen.holds(request.text) else None
    if screen.selected is not None:
        return None if not screen.blank() else "confirm" if screen.selected == NOT_NOW else "move"
    if not screen.idle:
        return None
    return "paste" if request.release is None else "release"


def _next(launcher: Launcher, typing: Typing, request: Request, screen: Screen, overdue: bool) -> Optional[Step]:
    """The next input, or None while an effect is awaited or the screen allows none, with the reason to show."""
    now = clock.monotonic()
    kind = _kind(typing, request, screen)
    if typing.phase == "paste":
        if kind is None and overdue:
            request.fail("delivery")
        return None if kind is None else make_step(kind, screen, request.text)
    if typing.phase in ("move", "confirm") and screen.selected is not None:
        moved = typing.phase == "move" and screen.selected == (typing.before or 0) + 1
        if not moved:
            if overdue or (typing.phase == "move" and screen.selected != typing.before):
                request.fail("menu")
            return None
    if kind is None:
        typing.empty_since = None
        if screen.composer is not None and not screen.blank():
            typing.odd_since = None
            request.reason("draft")
            return None
        typing.odd_since = typing.odd_since if typing.odd_since is not None else now
        if now - typing.odd_since >= launcher.confirm_seconds():
            request.reason("screen")
        return None
    typing.odd_since = None
    if typing.withheld_since is None:
        request.reason(None)
    if kind in ("paste", "release"):
        typing.phase = "idle"
        typing.empty_since = typing.empty_since if typing.empty_since is not None else now
        if now - typing.empty_since < STABLE_SECONDS:
            return None
    return make_step(kind, screen, request.text)


def _send(launcher: Launcher, typing: Typing, request: Request, step: Step, screen: Screen) -> None:
    """One guarded input. A failure of the guarded command is treated as a sent input: only its visible effect goes on
    from here, and nothing is sent twice. A withheld input reached nothing and is tried again."""
    if not step.valid:
        if step.kind == "submit":
            request.fail("draft")
        else:
            request.reason("screen")
        return
    if step.kind == "release":
        assert request.release is not None
        request.release()
        return
    assert launcher.pane is not None and typing.activity is not None
    if step.kind == "paste":
        typing.text, typing.echoes = request.text, len(screen.echoes(request.text))
        typing.answer = screen.below_echo(request.text)
    if step.kind == "submit":
        request.submitting()
        typing.submitted_at = clock.now().timestamp()
    outcome = launcher.tmux.guarded_input(
        launcher.pane, checks=step.checks, cursor=step.cursor, activity=int(typing.activity),
        text=request.text if step.kind == "paste" else None,
        key={"move": "Down", "confirm": "Enter", "submit": launcher.adapter.submit_key}.get(step.kind))
    launcher.log(request.event, card=request.card, step=step.kind, outcome=outcome,
                 **({} if request.text == PROMPT else {"text": request.text}))
    if outcome == "withheld":
        now = clock.monotonic()
        typing.withheld_since = typing.withheld_since if typing.withheld_since is not None else now
        request.reason("withheld")
        typing.next_try = now + RETRY_SECONDS
        if step.kind == "submit":
            request.withheld()
        if request.bound_withheld and now - typing.withheld_since >= launcher.confirm_seconds():
            request.fail("withheld")
        return
    typing.withheld_since = None
    request.reason(None)
    typing.phase, typing.since, typing.before = step.kind, clock.monotonic(), screen.selected
    if step.kind == "submit":
        launcher.fresh_agent = False
        launcher.note_write(request.text)
        request.submitted()


# ---------------------------------------------------------------------- the board

def held_record(launcher: Launcher) -> Optional[Record]:
    from kankan.cards import Record
    from kankan.refstore import card_ref
    task = launcher.held_task
    value = launcher.project.refs.read(card_ref(task["card"]))
    record = Record.from_blob(value.meta) if value is not None else None
    if record is None or record.holder != launcher.instance or record.assignment != task.get("assignment") \
            or record.session != launcher.held_lease.session:
        return None
    return record


def allowed(launcher: Launcher, suspension: Optional[bool]) -> bool:
    """The live board and local conditions of an input: the card still asks for a suspension (``suspension``), or asks
    for none (False). None: the agent was already asked to give the card back, so neither matters. Raises
    ``KankanError`` when the board does not answer."""
    from kankan import instances, limit_reassign, normalization_reset
    project = launcher.project
    card_id = launcher.held_task["card"]
    if normalization_reset.gated(project.refs, card_id):
        return False
    card = project.board.card(card_id, LIVE)
    blocked = launcher.input_block(card, launcher.held_task["phase"])
    record = held_record(launcher)
    if record is None or limit_reassign.gated(record):
        return False
    if blocked is None and card is not None and record.stage == "analysis" and record.kind == "task" \
            and project.cfg.labels["question"] in card.label_ids:
        blocked = "question"
    if suspension is False and blocked is not None:
        launcher.user_action(blocked)
        return False
    if suspension and blocked is None:
        launcher.next_board_check = 0.0  # it withdraws the request
        return False
    if card is not None:
        if limit_reassign.requested(card, record):
            return False
        if record.kind == "question" and limit_reassign.question_settling(project, card, record):
            return False
    instances.verify_owner(project, launcher.instance, launcher.held_lease.session)
    if launcher.stop_requested() or launcher.completion_pending():
        return False
    return suspension is None or (launcher.suspend_pending() is not None) == suspension
