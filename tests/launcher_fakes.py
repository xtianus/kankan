"""In-process launchers for tests: a fake tmux showing a chosen screen and recording kankan's writes, and a launcher
holding its instance's lease without an agent process (agents technical §12: timer-heavy cases run in-process with
``virtual_time``)."""

import re
import time
from types import SimpleNamespace

from kankan import clock
from kankan import instances
from kankan.launcher import Launcher
from kankan.tmux import TerminalActivity
from tests.fakes.fake_agent import SCREENS, devin_echo_rows


class FakeTmux:
    """Shows ``screen`` (a key of the fake agent's screens or a text) and records pastes and keys."""

    def __init__(self, harness="claude"):
        self.harness = harness
        self.text = SCREENS[harness]["ready"]
        self.pastes = []
        self.paste_calls = []  # (text, submit key, submit delay) of each paste
        self.keys = []
        self.attached_at = None
        self.attached = False
        self.activity = None  # wall time of the attached user's last keystroke
        self.on_paste = None  # called with the text: the agent's reaction
        self.runs = []  # other tmux commands, such as the `send-keys` of a `keys:` answer

    def show(self, name_or_text):
        self.text = SCREENS[self.harness].get(name_or_text, name_or_text).replace("{n}", "3")

    def capture(self, pane):
        return self.text

    def capture_history(self, pane, lines=2000):
        """The pane's scrollback and screen (``tmux capture-pane -S``); the screen alone unless a fake keeps more."""
        return self.text

    def paste(self, pane, text, submit_key="Enter", submit_delay_seconds=0):
        self.pastes.append(text)
        self.paste_calls.append((text, submit_key, submit_delay_seconds))
        if self.on_paste is not None:
            self.on_paste(text)

    def send_keys(self, pane, keys):
        self.keys.append(list(keys))

    def terminal_activity(self, session):
        if self.attached_at is not None:
            return TerminalActivity(self.attached_at, max(self.attached_at, self.activity)
                                    if self.activity is not None else self.attached_at, self.attached)
        if self.activity is not None:
            return TerminalActivity(self.activity - 1, self.activity, True)
        return TerminalActivity(None, None, False)

    def client_activity(self, session):
        return self.activity

    def session_activity(self, session):
        return self.activity if self.activity is not None else 0

    def pane_pipe(self, pane):
        return False

    def pipe_close(self, pane):
        pass

    def run(self, args, **kwargs):
        self.runs.append(list(args))
        return SimpleNamespace(stdout="", returncode=0)

    def sent_keys(self):
        return [args[-1] for args in self.runs if args and args[0] == "send-keys"]


class DraftTmux(FakeTmux):
    """A Devin pane whose composer keeps what is pasted until a submit succeeds (devin-delivery T§1): the usage
    banner, the transcript rows as Devin draws them (``layout`` 3000.18, 3000.17 or unknown, devin-echo T§5), the
    composer between two rules and the footer. A pasted text and its Enter, or an Enter sent by ``send_keys``, is ignored while fewer submits than
    ``ignore_submits`` were ignored for that draft (an int for every draft, or a list for the successive drafts, then
    0); a submitted text is echoed in the transcript and in the scrollback ``capture_history`` returns, and Devin
    works. ``type`` and ``user_enter`` are a person's keys and Enter in the attached pane (the Enter never ignored):
    they update the session activity, which kankan's own ``paste`` and ``send_keys`` leave alone. ``cover`` shows
    another screen over the composer, which keeps its draft."""

    RULE = "─" * 40
    FOOTER = "  SWE-2.1 Medium · bypass"
    WIDTH = 160  # the pane's columns, as ``capture_history`` reports them

    def __init__(self, ignore_submits=0, layout="3000.18"):
        super().__init__("devin")
        self.layout = layout
        self.ignore_submits = ignore_submits
        self.draft = ""
        self.mode = "ready"  # "working" while Devin works on a submitted text
        self.transcript = []
        self.scrollback = ["Devin CLI v3000.17.20"]
        self.submitted = []  # the texts Devin took
        self.refusals = 0  # submits ignored, all drafts
        self.drafts = 0  # drafts begun
        self.refused = 0  # submits ignored for the current draft
        self.covering = None
        self.render()

    def render(self):
        rows = self.draft.split("\n") if self.draft else []
        if rows:
            composer = ["❭ " + rows[0]] + ["  " + row for row in rows[1:]]
        elif self.mode == "working":
            composer = ["❭ Guide Devin while it works"]
        else:
            composer = ["❭ Ask Devin to build features, fix bugs, or work on your code"]
        lines = [SCREENS["devin"]["ready"].split("\n")[0], *self.transcript]
        if self.mode == "working":
            lines.append("⠋ Thinking · 3s (esc twice to interrupt)")
        self.text = "\n".join([*lines, self.RULE, *composer, self.RULE, self.FOOTER])

    def capture(self, pane):
        return self.covering if self.covering is not None else self.text

    def capture_history(self, pane, lines=2000):
        return f"kankan-pane-capture {self.WIDTH} 40 0 2000 {lines}\n" + "\n".join(self.scrollback)

    def cover(self, text):
        self.covering = SCREENS["devin"].get(text, text)

    def uncover(self):
        self.covering = None

    def finish(self):
        """Devin ends its turn: the ready screen, the draft kept."""
        self.mode = "ready"
        self.render()

    def echo(self, text):
        """The text of an earlier submission, as the transcript and the scrollback keep it."""
        rows = devin_echo_rows(text, self.WIDTH, self.layout)
        self.transcript += rows
        self.scrollback += rows
        self.render()

    def type(self, text):
        """A person types into the composer: a new draft when it is empty, else appended to it."""
        self.activity = time.time()
        self.append(text)

    def append(self, text):
        """Keys or a paste into the composer."""
        if not self.draft:
            self.drafts += 1
            self.refused = 0
        self.draft += text
        self.render()

    def allowed_refusals(self):
        if isinstance(self.ignore_submits, list):
            index = self.drafts - 1
            return self.ignore_submits[index] if 0 <= index < len(self.ignore_submits) else 0
        return self.ignore_submits

    def enter(self, forced=False):
        if not self.draft:
            return
        if not forced and self.refused < self.allowed_refusals():
            self.refused += 1
            self.refusals += 1
            return
        text, self.draft = self.draft, ""
        self.submitted.append(text)
        self.mode = "working"
        self.echo(text)

    def user_enter(self):
        self.activity = time.time()
        self.enter(forced=True)

    def paste(self, pane, text, submit_key="Enter", submit_delay_seconds=0):
        if text:
            self.append(text)
        if submit_key == "Enter":
            self.enter()
        super().paste(pane, text, submit_key, submit_delay_seconds)

    def run(self, args, **kwargs):
        result = super().run(args, **kwargs)
        if args[:2] == ["send-keys", "-t"]:
            if len(args) == 5 and args[3] == "-l":
                self.append(args[4])
            elif args[-1] == "Enter":
                self.enter(forced=True)
        return result

    def send_keys(self, pane, keys):
        super().send_keys(pane, keys)
        for key in keys:
            if key == "Enter":
                self.enter()


class AgyTmux(FakeTmux):
    """An Antigravity pane as observed (agy-quota-resume T§3): the transcript, the composer between two rules, the quota
    menu below it and the footer, which shows ``? for shortcuts`` only on an empty composer. ``guarded_input`` evaluates
    the guard on the pane as tmux does and applies the input. ``answer`` is called with each submitted text and sets
    the reaction; ``before_input`` runs between kankan's last capture and the guard; ``outcomes`` overrides the next
    results: ``lost`` (applied, reported uncertain) or ``failed`` (not applied, reported uncertain). ``mangle`` changes
    the drawn screen (an unknown layout) and ``stride`` the rows one `Down` moves."""

    RULE = "─" * 60
    LOWER = "─" * 40 + " ctx 34% " + "─" * 11
    OPTIONS = (("Upgrade to AI Ultra", "You can upgrade to a Google AI Ultra plan to receive higher rate limits."),
               ("Add AI credits", "Purchase top-up credits in your browser"),
               ("Switch model", "Continue with another available model (/model)"),
               ("Not now", "Wait until quota resets {reset}"))

    def __init__(self):
        super().__init__("agy")
        self.transcript = []
        self.draft = ""
        self.mode = "ready"
        self.menu = None  # the selected option while the quota menu is open
        self.reset = "3:16 AM"
        self.clients = 0
        self.inputs = []  # the keys and texts the guard let through
        self.outcomes = []
        self.before_input = None
        self.answer = None
        self.ignore_keys = False
        self.mangle = None
        self.stride = 1
        self.render()

    def render(self):
        lines = [*self.transcript, "", self.RULE, *(["> " + self.draft] if self.draft else [">"]), self.LOWER]
        self.cursor = (2 + len(self.draft), len(lines) - 2)
        if self.menu is not None:
            lines += ["Antigravity CLI  quota limit reached", "Quota limit reached  (Google AI Pro)", ""]
            for index, (name, detail) in enumerate(self.OPTIONS):
                lines += [("> " if index == self.menu else "  ") + name, "  " + detail.format(reset=self.reset)]
            lines += ["", "Keyboard: ↑/↓ Navigate  enter Select  esc Close", "", " " * 30 + "Gemini Neon · high"]
        else:
            footer = "esc to cancel" if self.mode == "working" else "" if self.draft else "? for shortcuts"
            lines.append(f"{footer:<30}Gemini Neon · high")
        self.text = "\n".join(lines)
        if self.mangle is not None:
            self.text = self.mangle(self.text)

    def exhaust(self, reset="3:16 AM", menu=True):
        """The quota ends the turn: the notice in the transcript, and the menu."""
        self.reset, self.mode, self.menu = reset, "ready", 0 if menu else None
        self.transcript += ["", f"⚠  You've reached your Google AI Pro quota limit. Resets {reset}.",
                            "You can upgrade to a Google AI Ultra plan to receive higher rate limits.", "Upgrade to AI Ultra:"]
        self.render()

    def work(self):
        self.mode = "working"
        self.render()

    def finish(self, *rows):
        self.mode = "ready"
        self.transcript += rows
        self.render()

    def submit(self, text):
        self.transcript += ["", self.RULE, "> " + text]
        self.mode = "working"
        self.render()
        if self.answer is not None:
            self.answer(text)

    def paste(self, pane, text, submit_key="Enter", submit_delay_seconds=0):
        super().paste(pane, text, submit_key, submit_delay_seconds)
        self.submit(text)

    def watchers(self, pane):
        return self.clients, int(self.activity or 0)

    def guarded_input(self, pane, *, checks, activity, cursor=None, text=None, key=None):
        if self.before_input is not None:
            self.before_input()
        rows = self.text.split("\n")
        seen = [next((n for n, row in enumerate(rows, 1) if re.search(pattern, row.rstrip())), 0)
                for pattern, _ in checks]
        if self.clients or int(self.activity or 0) != activity or (cursor is not None and cursor != self.cursor) \
                or seen != [row for _, row in checks]:
            return "withheld"
        outcome = self.outcomes.pop(0) if self.outcomes else "sent"
        if outcome == "failed":
            return "uncertain"
        self.inputs.append(text or key)
        if not self.ignore_keys:
            self.apply(text, key)
        return "uncertain" if outcome == "lost" else outcome

    def apply(self, text, key):
        if text is not None:
            self.draft += text
        elif self.menu is not None and key == "Down":
            self.menu = (self.menu + self.stride) % len(self.OPTIONS)
        elif self.menu is not None and key == "Enter":
            assert self.menu == 3, "kankan confirmed an option other than `Not now`"
            self.menu = None
        elif key == "Enter":
            text, self.draft = self.draft, ""
            self.submit(text)
            return
        self.render()


class CodexTmux(AgyTmux):
    """A Codex pane as captured (``ready__codex_ruled_idle``, ``…_error_*``): the footer shows only under an empty input
    line, also during work, when a row above the input line says so. A long draft wraps at ``width``."""

    def __init__(self, width=150):
        self.width, self.height = width, 0  # ``height`` cuts the visible screen, 0 shows everything
        super().__init__()
        self.harness = "codex"

    def pipe_open(self, pane, command):
        pass

    def wrapped(self, mark):
        words, rows = self.draft.split(" "), [mark + " "]
        for word in words:
            if len(rows[-1]) + len(word) > self.width:
                rows.append("  ")
            rows[-1] += word + " "
        rows[-1] = rows[-1][:-1]
        return rows

    def render(self):
        rule = "─" * self.width
        working = ["", "• Working (12s • esc to interrupt)"] if self.mode == "working" else []
        box = self.wrapped("›") if self.draft else ["› Ask Codex to do anything"]
        lines = [*self.transcript, *working, "", rule, *box, rule, "  fixture-model default · /tmp/x · Fix the tests",
                 "" if self.draft else "  ← for agents · ? for shortcuts"]
        gone = max(0, len(lines) - self.height) if self.height else 0  # scrolled off the visible screen
        lines = lines[gone:]
        row = len(self.transcript) + len(working) + 1 + len(box) - gone
        self.cursor = (len(box[-1]) if self.draft else 2, row)
        self.text = "\n".join(lines)
        if self.mangle is not None:
            self.text = self.mangle(self.text)

    def exhaust(self, reset="7:04 PM", menu=False):
        again = f"Try again at {reset}." if reset else "Ask your workspace owner for more credits."
        self.fail(f"You’ve hit your usage limit. {again}")

    def fail(self, error="unexpected status 503 Service Unavailable: fixture error, url: http://127.0.0.1:8080/v1"):
        """The turn ends with an error message of Codex."""
        self.finish("", "■ " + error)

    def submit(self, text):
        self.transcript += ["", "› " + text]
        self.mode = "working"
        self.render()
        if self.answer is not None:
            self.answer(text)


class DevinTmux(AgyTmux):
    """A Devin pane as captured (``ready__devin_ruled_idle``, ``…_usage_report``); its quota notice and report are those of
    ``limit__devin_quota_exhausted`` and ``ready__devin_usage_exhausted``. ``usage`` is the reset `/usage` reports for the
    used-up allowance, None when it shows none used up. ``height`` cuts the visible screen, 0 shows everything."""

    HEADER = ("  Devin CLI", "  v3000.18.13", " ● /tmp/x")  # an echo is found after rows that were there before

    def __init__(self):
        self.usage, self.height = "1d 13h", 0
        super().__init__()
        self.harness = "devin"
        self.transcript = list(self.HEADER)
        self.render()

    def exhaust(self, reset=None, menu=False):
        """The notice; the reset comes only with `/usage`, unless ``reset`` replaces its report."""
        self.usage = reset if reset is not None else self.usage
        self.mode = "ready"
        self.finish("", " ▲ Quota exhausted", "   Your weekly usage quota has been exhausted. Visit https://app.devin.ai/",
                    "   settings/usage to purchase on-demand usage or turn on auto-reload.")

    def render(self):
        rule = "─" * 150
        resting = "Guide Devin while it works" if self.mode == "working" \
            else "Ask Devin to build features, fix bugs, or work on your code"
        lines = [*self.transcript, "", rule, "❭ " + (self.draft or resting), rule, "SWE-2.1 XHigh · bypass"]
        if self.draft == "/usage":
            lines.append("┃ /usage              Show session usage of credits / ACUs")
        gone = max(0, len(lines) - self.height) if self.height else 0  # scrolled off the visible screen
        lines = lines[gone:]
        self.cursor = (2 + len(self.draft), len(self.transcript) + 2 - gone)
        self.text = "\n".join(lines)
        if self.mangle is not None:
            self.text = self.mangle(self.text)

    def submit(self, text):
        self.transcript += ["", f"┃ {text}" + " " * 40 + "20:43", ""]
        if text == "/usage":
            self.report()
            return
        self.mode = "working"
        self.render()
        if self.answer is not None:
            self.answer(text)

    def report(self):
        used, reset = ("100", self.usage) if self.usage else ("40", "0d 05h")
        self.finish(" Usage", f" Daily   ■■■■■■■■■■■■■■■■■■■■  {used}% used · resets in {reset}",
                    " Weekly  ■■■■■■■■■■■■■■■■■■■■  10% used · resets in 5d 02h", "", " This session",
                    " Agent messages  16 messages", " Model           Fixture Medium", "", " ● /tmp/x")


def make_launcher(project, name, *, harness="claude", agent_type="claude-opus55-medium", state="idle", tmux=None):
    """A launcher of ``name`` (created when missing) that holds its lease, with a fake tmux and no agent: ready to
    ``step``; ``fresh_agent`` False, so a task starts with the new-conversation command. ``tmux`` replaces the fake."""
    if project.refs.read(f"refs/agent-instances/{name}") is None:
        instances.create(project, name, agent_type)
    tmux = tmux if tmux is not None else FakeTmux(harness)
    launcher = Launcher(project, tmux, name)
    launcher.lease = instances.occupy(project, name)
    instances.ensure_worktree(project, name)
    launcher.pane = "%1"
    launcher.session = f"kk-{name}"
    launcher.settled = True
    if state is not None:
        launcher.set_state(state)
    return launcher


def run_steps(launcher, count=1, seconds=1.0):
    """``count`` steps, ``seconds`` of virtual time apart; returns True when a step asked to exit."""
    for _ in range(count):
        if launcher.step():
            return True
        clock.sleep(seconds)
    return False


def release(project, launcher):
    if launcher.lease is not None:
        instances.release(project, launcher.lease)
        launcher.lease = None
