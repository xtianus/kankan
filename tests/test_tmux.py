import contextlib
import os
import pty
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from kankan import auto_resume as recovery, resume_input
from kankan.errors import KankanError, Status
from kankan.tmux import Tmux, session_name

pytestmark = pytest.mark.tmux


def wait_for(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return False


def test_session_name_sanitized(tmux_server, tmp_path):
    name = session_name("ai-", "studio.ghezzi.net", "claude-1")
    assert name == "ai-studio_ghezzi_net-claude-1"
    tmux_server.new_session(name, str(tmp_path), ["sleep", "30"])
    assert tmux_server.has_session(name)
    assert name in tmux_server.sessions()
    tmux_server.rename_session(name, "ai-other")
    assert tmux_server.has_session("ai-other") and not tmux_server.has_session(name)


def test_paste_multiline_arrives_whole(tmux_server, tmp_path):
    tmux_server.new_session("paste", str(tmp_path), ["cat"])
    pane = tmux_server.pane_of_session("paste")
    tmux_server.paste(pane, "first line\nsecond line\nthird line", "Enter")
    assert wait_for(lambda: "third line" in tmux_server.capture(pane))
    screen = tmux_server.capture(pane)
    assert screen.index("first line") < screen.index("second line") < screen.index("third line")
    assert not [b for b in tmux_server.buffers() if b.startswith("kankan-")]


def test_interrupt_keys_refused(tmux_server, tmp_path):
    tmux_server.new_session("keys", str(tmp_path), ["cat"])
    pane = tmux_server.pane_of_session("keys")
    with pytest.raises(KankanError):
        tmux_server.send_keys(pane, ["Escape"])
    with pytest.raises(KankanError):
        tmux_server.send_keys(pane, ["C-c"])


def test_options_and_activity(tmux_server, tmp_path):
    tmux_server.new_session("opt", str(tmp_path), ["sleep", "30"])
    tmux_server.set_option("opt", "@kankan_repo", "/x/y")
    assert tmux_server.get_option("opt", "@kankan_repo") == "/x/y"
    assert tmux_server.client_activity("opt") is None


def test_sessions_with_option_in_one_call(tmux_server, tmp_path):
    """Names and a user option are read atomically, so a rename between two calls cannot hide a session."""
    tmux_server.new_session("one", str(tmp_path), ["sleep", "60"])
    tmux_server.new_session("two", str(tmp_path), ["sleep", "60"])
    tmux_server.set_option("one", "@kankan_repo", "/x/y")
    assert tmux_server.sessions_with_option("@kankan_repo") == {"one": "/x/y", "two": ""}


def test_sessions_with_option_reads_non_ascii_values_in_the_c_locale(tmux_server, tmp_path, monkeypatch):
    tmux_server.new_session("one", str(tmp_path), ["sleep", "60"])
    tmux_server.set_option("one", "@kankan_repo", "/x/é y")
    monkeypatch.setenv("LC_ALL", "C")
    monkeypatch.delenv("TMUX", raising=False)
    assert tmux_server.sessions_with_option("@kankan_repo") == {"one": "/x/é y"}
    (target, owner), = tmux_server.session_targets_with_option("@kankan_repo").values()
    assert target.startswith("$") and owner == "/x/é y"


def test_sessions_with_option_does_not_cut_a_value_at_a_next_line_character(monkeypatch):
    """U+0085 is how a byte of ``Å`` reads in ISO-8859-1, and ``splitlines`` would cut there."""
    tmux = Tmux()
    output = "one\t/x/\u00c3\x85 y\ntwo\t\n"
    monkeypatch.setattr(tmux, "run", lambda args, **kwargs: subprocess.CompletedProcess(args, 0, output, ""))
    assert tmux.sessions_with_option("@kankan_repo") == {"one": "/x/\u00c3\x85 y", "two": ""}


@pytest.mark.parametrize("error", ["no server running on /tmp/x/default",
                                   "error connecting to /tmp/x/default (No such file or directory)"])
def test_strict_sessions_with_option_is_empty_without_a_server(monkeypatch, error):
    tmux = Tmux()
    monkeypatch.setattr(tmux, "run", lambda args, **kwargs: subprocess.CompletedProcess(args, 1, "", error + "\n"))
    assert tmux.sessions_with_option("@kankan_repo", strict=True) == {}


@pytest.mark.parametrize("error", ["error connecting to /tmp/x/default (Permission denied)", "lost server", ""])
def test_strict_sessions_with_option_raises_when_tmux_cannot_answer(monkeypatch, error):
    tmux = Tmux()
    monkeypatch.setattr(tmux, "run", lambda args, **kwargs: subprocess.CompletedProcess(args, 1, "", error + "\n"))
    with pytest.raises(KankanError) as err:
        tmux.sessions_with_option("@kankan_repo", strict=True)
    assert err.value.status is Status.NEEDS_ACTION and (error or "exit code 1") in err.value.message
    assert tmux.sessions_with_option("@kankan_repo") == {}


def test_paste_waits_the_submit_delay_before_a_nonempty_submit_key(monkeypatch):
    events = []
    tmux = Tmux()
    monkeypatch.setattr(tmux, "run", lambda args, **kwargs: events.append(args[0]))
    monkeypatch.setattr(tmux, "send_keys", lambda pane, keys: events.append("submit"))
    monkeypatch.setattr("kankan.tmux.clock.sleep", lambda seconds: events.append(seconds))
    tmux.paste("%1", "message", "Enter", 0.05)
    assert events == ["load-buffer", "paste-buffer", "delete-buffer", 0.05, "submit"]
    events.clear()
    tmux.paste("%1", "message", None, 0.05)
    assert events == ["load-buffer", "paste-buffer", "delete-buffer"]


def test_session_activity_retains_terminal_input_after_detach(tmux_server, tmp_path):
    session = "activity"
    tmux_server.new_session(session, str(tmp_path), ["cat"])
    master, terminal = pty.openpty()
    try:
        with subprocess.Popen(["tmux", "-L", tmux_server.socket, "attach-session", "-t", session],
                              stdin=terminal, stdout=terminal, stderr=terminal,
                              env={**os.environ, "TERM": "xterm"}) as client:
            try:
                assert wait_for(lambda: tmux_server.client_activity(session) is not None)
                attached_at = tmux_server.session_activity(session)
                assert attached_at is not None
                assert wait_for(lambda: time.time() >= attached_at + 1)
                pane = tmux_server.pane_of_session(session)
                tmux_server.paste(pane, "automated input")
                assert tmux_server.session_activity(session) == attached_at
                os.write(master, b" ")
                assert wait_for(lambda: (tmux_server.session_activity(session) or 0) > attached_at)
                typed_at = tmux_server.session_activity(session)
                tmux_server.run(["detach-client", "-s", session])
                assert client.wait(timeout=5) == 0
                assert tmux_server.client_activity(session) is None
                assert tmux_server.session_activity(session) == typed_at
            finally:
                if client.poll() is None:
                    client.terminate()
    finally:
        os.close(terminal)
        os.close(master)
    assert tmux_server.session_activity("missing") is None


# ---------------------------------------------------------------------- guarded input (agy-quota-resume T§3)

SCREENS = Path(__file__).parent / "fixtures" / "screens"
# Shows the screen file in raw mode (again on SIGUSR1) and appends every byte it reads to the log.
RECORDER = """
import os, signal, sys, tty
def draw(*_):
    with open(sys.argv[1], encoding="utf-8", newline="") as handle:
        os.write(1, ("\\x1b[2J\\x1b[3J\\x1b[H" + handle.read().replace("\\n", "\\r\\n")).encode())
tty.setraw(0)
log = os.open(sys.argv[2], os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
signal.signal(signal.SIGUSR1, draw)
draw()
while data := os.read(0, 1024):
    os.write(log, data)
"""


class Recorder:
    """A pane running ``RECORDER`` on a fixture, its cursor in the composer; ``screen`` is the parsed capture."""

    def __init__(self, server, tmp_path, fixture, harness="agy"):
        self.server, self.layout = server, resume_input.LAYOUTS[harness]
        self.source, self.log = tmp_path / "screen.txt", tmp_path / "keys.log"
        self.text = (SCREENS / f"{fixture}.txt").read_text(encoding="utf-8").rstrip("\n")
        self.cursor = self.composer_cursor()
        self.write(self.text)
        server.new_session("agy", str(tmp_path), [sys.executable, "-c", RECORDER, str(self.source), str(self.log)])
        self.pane = server.pane_of_session("agy")
        self.settle()
        assert wait_for(self.log.exists)

    def composer_cursor(self):
        screen = self.layout.parse(self.text)
        composer = screen.composer
        assert composer is not None
        drafted = composer.typed and not screen.idle  # the placeholder of an empty Codex or Devin line is no draft
        return len(composer.text[0].rstrip()) if drafted else 2, composer.top + 1

    def write(self, text):
        column, row = self.cursor
        self.source.write_text(f"{text}\x1b[{row + 1};{column + 1}H", encoding="utf-8")

    def settle(self):
        """Wait until the pane shows the screen file's last row with its cursor in place."""
        last = [row for row in self.text.split("\n") if row.strip()][-1].rstrip()
        assert wait_for(lambda: last in self.server.capture(self.pane) and self.position() == self.cursor)
        self.screen = self.layout.parse(self.server.capture(self.pane))

    def redraw(self, text):
        self.text = text
        self.write(text)
        os.kill(self.server.pane_pid(self.pane), signal.SIGUSR1)
        self.settle()

    def position(self):
        out = self.server.run(["display-message", "-p", "-t", self.pane, "#{cursor_x} #{cursor_y}"]).stdout.split()
        return int(out[0]), int(out[1])

    def activity(self):
        return self.server.watchers(self.pane)[1]

    def send(self, step, **changes):
        args = {"checks": step.checks, "cursor": step.cursor, "activity": self.activity()}
        args.update({"text": recovery.PROMPT} if step.kind == "paste" else
                    {"key": "Down" if step.kind == "move" else "Enter"})
        args.update(changes)
        return self.server.guarded_input(self.pane, **args)

    def received(self):
        """Every byte the pane's program got: a sentinel key sent last shows that nothing else is under way."""
        self.server.send_keys(self.pane, ["z"])
        assert wait_for(lambda: self.log.read_bytes().endswith(b"z"))
        data = self.log.read_bytes()[:-1]
        self.log.write_bytes(b"")
        return data


@pytest.fixture
def utf8(monkeypatch):
    """The screens' box drawing must reach the captures as it is (the server starts with this locale)."""
    monkeypatch.setenv("LC_ALL", "C.UTF-8")


@pytest.fixture
def menu(tmux_server, tmp_path, utf8):
    return Recorder(tmux_server, tmp_path, "limit__agy_quota_dialog")


@contextlib.contextmanager
def attached(server, session, *, already_detached=False):
    """A client attached to ``session``; yields the terminal's side, to type on."""
    master, terminal = pty.openpty()
    try:
        with subprocess.Popen(["tmux", "-L", server.socket, "attach-session", "-t", session],
                              stdin=terminal, stdout=terminal, stderr=terminal,
                              env={**os.environ, "TERM": "xterm"}) as client:
            try:
                assert wait_for(lambda: server.client_activity(session) is not None)
                yield master
                if not already_detached:
                    server.run(["detach-client", "-s", session])
                assert client.wait(timeout=5) == 0
            finally:
                if client.poll() is None:
                    client.terminate()
    finally:
        os.close(terminal)
        os.close(master)


# which of a move's guard patterns match: the selected option alone of the four, the heading, the footer, the composer
MOVE_ROWS_SEEN = [True, False, False, False, True, True, True]


def test_guarded_input_sends_one_key_to_the_screen_it_was_built_for(menu):
    step = resume_input.make_step("move", menu.screen)
    assert menu.screen.selected == 0 and [bool(row) for _, row in step.checks] == MOVE_ROWS_SEEN
    assert menu.send(step) == "sent"
    assert menu.received() == b"\x1b[B"


def test_guarded_input_withholds_when_another_row_got_selected(menu):
    step = resume_input.make_step("move", menu.screen)
    menu.redraw(menu.text.replace("> Upgrade to AI Ultra", "  Upgrade to AI Ultra")
                .replace("  Add AI credits", "> Add AI credits"))
    assert menu.send(step) == "withheld"
    assert menu.received() == b""
    assert menu.send(resume_input.make_step("move", menu.screen)) == "sent"
    assert menu.received() == b"\x1b[B"


def test_guarded_input_withholds_a_moved_selection_below_a_quoted_one(tmux_server, tmp_path, utf8):
    """The transcript above the menu quotes the selected row: its first match does not move with the selection."""
    pane = Recorder(tmux_server, tmp_path, "limit__agy_quota_dialog")
    quoted = pane.text.replace("Upgrade to AI Ultra:\n\n", "Upgrade to AI Ultra:\n> Not now\n")
    assert quoted != pane.text
    selected = quoted.replace("> Upgrade to AI Ultra", "  Upgrade to AI Ultra").replace("  Not now\n", "> Not now\n")
    pane.redraw(selected)
    step = resume_input.make_step("confirm", pane.screen)
    assert pane.screen.selected == 3
    pane.redraw(quoted)
    assert pane.screen.selected == 0
    assert pane.send(step) == "withheld"
    assert pane.received() == b""


def test_guarded_input_withholds_a_key_once_the_composer_behind_the_menu_has_text(menu):
    step = resume_input.make_step("move", menu.screen)
    drafted = menu.text.replace("\n>\n", "\n> half a thought\n")
    assert drafted != menu.text
    menu.redraw(drafted)
    assert menu.screen.selected == 0 and menu.screen.composer.typed
    assert menu.send(step) == "withheld"
    assert menu.received() == b""


def test_guarded_input_withholds_when_the_menu_is_only_in_the_scrollback(menu):
    step = resume_input.make_step("move", menu.screen)
    menu.redraw(menu.text + "\n" * 60 + "later output")
    assert "> Upgrade to AI Ultra" in menu.server.capture_history(menu.pane)
    assert "> Upgrade to AI Ultra" not in menu.server.capture(menu.pane)
    assert menu.send(step) == "withheld"
    assert menu.received() == b""


def test_guarded_input_withholds_for_another_activity_or_cursor(menu):
    step = resume_input.make_step("move", menu.screen)
    assert menu.send(step, activity=menu.activity() - 1) == "withheld"
    column, row = menu.position()
    assert menu.send(step, cursor=(column + 1, row)) == "withheld"
    assert menu.send(step, cursor=(column, row + 1)) == "withheld"
    assert menu.received() == b""
    assert menu.send(step, cursor=(column, row)) == "sent"
    assert menu.received() == b"\x1b[B"


def test_guarded_input_withholds_while_a_client_is_attached(menu):
    server = menu.server
    server.run(["set-option", "-w", "-t", "=agy:", "window-size", "manual"])  # the client must not reflow the screen
    step = resume_input.make_step("move", menu.screen)
    with attached(server, "agy"):
        assert server.watchers(menu.pane)[0] == 1
        assert resume_input.LAYOUTS["agy"].parse(server.capture(menu.pane)).rows == menu.screen.rows
        assert menu.send(step) == "withheld"
    assert menu.received() == b""
    assert server.watchers(menu.pane)[0] == 0
    assert menu.send(step) == "sent"
    assert menu.received() == b"\x1b[B"


def test_guarded_input_withholds_in_copy_mode(menu):
    step = resume_input.make_step("move", menu.screen)
    menu.server.run(["copy-mode", "-t", menu.pane])
    assert menu.send(step) == "withheld"
    menu.server.run(["send-keys", "-X", "-t", menu.pane, "cancel"])
    assert menu.received() == b""
    assert menu.send(step) == "sent"
    assert menu.received() == b"\x1b[B"


def test_guarded_input_withholds_on_a_dead_pane(menu):
    server = menu.server
    step = resume_input.make_step("move", menu.screen)
    server.run(["set-option", "-w", "-t", "=agy:", "remain-on-exit", "on"])
    os.kill(server.pane_pid(menu.pane), signal.SIGKILL)

    def shown(value):
        return server.run(["display-message", "-p", "-t", menu.pane, value]).stdout.strip()
    assert wait_for(lambda: shown("#{pane_dead}") == "1")
    # tmux's own line may have scrolled the screen: the rows as they are now, so that only the death withholds
    rows = resume_input.LAYOUTS["agy"].parse(server.capture(menu.pane)).rows
    checks = tuple((pattern, resume_input.first_row(rows, pattern)) for pattern, _ in step.checks)
    assert [bool(row) for _, row in checks] == MOVE_ROWS_SEEN
    assert all(shown("#{C/r:" + pattern + "}") == str(row) for pattern, row in checks)
    assert menu.send(step, checks=checks) == "withheld"


def test_guarded_paste_has_no_enter_and_leaves_no_buffer(tmux_server, tmp_path, utf8):
    pane = Recorder(tmux_server, tmp_path, "limit__agy_quota_limit")
    step = resume_input.make_step("paste", pane.screen)
    assert step.cursor == pane.position()
    assert pane.send(step, activity=pane.activity() - 1) == "withheld"
    assert not [name for name in tmux_server.buffers() if name.startswith("kankan-")]
    assert pane.received() == b""
    assert pane.send(step) == "sent"
    assert not [name for name in tmux_server.buffers() if name.startswith("kankan-")]
    assert pane.received() == b"resume"


def test_guarded_submit_needs_exactly_the_draft(tmux_server, tmp_path, utf8):
    pane = Recorder(tmux_server, tmp_path, "unknown__agy_quota_resume_draft")
    step = resume_input.make_step("submit", pane.screen)
    pane.redraw(pane.text.replace("\n> resume\n", "\n> resume now\n"))
    assert pane.send(step) == "withheld"
    assert pane.received() == b""
    pane.redraw(pane.text.replace("\n> resume now\n", "\n> resume\n"))
    assert pane.send(step) == "sent"
    assert pane.received() == b"\r"


@pytest.mark.parametrize("character", [",", "#", "}"])
def test_guarded_input_escapes_format_characters(tmux_server, tmp_path, utf8, character):
    pane = Recorder(tmux_server, tmp_path, "unknown__codex_draft_suspend_80", "codex")
    pane.redraw(pane.text.replace("fixture-model default", "fixture" + character + "model"))
    row = next(i for i, value in enumerate(pane.screen.rows) if "fixture" + character + "model" in value)
    check = resume_input._literal_row(pane.screen.rows, row)
    assert check is not None
    step = resume_input.Step("submit", (check,), pane.position())
    assert pane.send(step) == "sent"
    assert pane.received() == b"\r"


LINES = {"codex": ("ready__codex_ruled_idle", "unknown__codex_draft_resume", "› resume"),
         "devin": ("ready__devin_ruled_idle", "unknown__devin_draft_resume", "❭ resume")}


@pytest.mark.parametrize("harness", LINES)
def test_guarded_paste_of_codex_and_devin_needs_the_empty_line(tmux_server, tmp_path, utf8, harness):
    """auto-resume F§7 test 3: a character typed after the capture withholds the paste."""
    pane = Recorder(tmux_server, tmp_path, LINES[harness][0], harness)
    step = resume_input.make_step("paste", pane.screen)
    assert step.cursor == pane.position() and [bool(row) for _, row in step.checks] == [True]
    idle = pane.text
    column, row = pane.cursor
    pane.cursor = (column + 1, row)
    rows = idle.split("\n")
    rows[row] = rows[row][:2] + "x"  # in place of the placeholder
    pane.redraw("\n".join(rows))
    assert pane.send(step) == "withheld"
    assert pane.received() == b""
    pane.cursor = (column, row)
    pane.redraw(idle)
    assert pane.send(step) == "sent"
    assert pane.received() == b"resume"


@pytest.mark.parametrize("harness", LINES)
def test_guarded_submit_of_codex_and_devin_needs_exactly_the_draft(tmux_server, tmp_path, utf8, harness):
    """auto-resume F§7 test 3: a character typed behind the pasted `resume` withholds the submit key."""
    _, fixture, line = LINES[harness]
    pane = Recorder(tmux_server, tmp_path, fixture, harness)
    step = resume_input.make_step("submit", pane.screen)
    column, row = pane.cursor
    drafted = pane.text
    assert line in drafted.split("\n")[row]
    pane.cursor = (column + 1, row)
    pane.redraw(drafted.replace(line, line + "x"))
    assert pane.send(step) == "withheld"
    assert pane.received() == b""
    pane.cursor = (column, row)
    pane.redraw(drafted)
    assert pane.send(step) == "sent"
    assert pane.received() == b"\r"


def test_guarded_wrapped_suspension_checks_each_row(tmux_server, tmp_path, utf8):
    pane = Recorder(tmux_server, tmp_path, "unknown__codex_draft_suspend_80", "codex")
    lines = pane.text.split("\n")
    bottom = pane.screen.composer.top + len(pane.screen.composer.text) + 1
    pane.cursor = (len(lines[bottom - 1].rstrip()), bottom - 1)
    pane.redraw("\n".join(lines))
    step = resume_input.make_step("submit", pane.screen, pane.screen.composer.typed)
    assert step.valid
    original = pane.text
    pane.redraw(original.replace("  on HOLD.", "  on FOLD."))
    assert wait_for(lambda: "on FOLD." in tmux_server.capture(pane.pane))
    assert pane.send(step) == "withheld"
    changed = original.split("\n")
    changed.insert(bottom, "  additional text")
    pane.redraw("\n".join(changed))
    assert wait_for(lambda: "additional text" in tmux_server.capture(pane.pane))
    assert pane.send(step) == "withheld"
    assert pane.received() == b""
    pane.redraw(original)
    assert wait_for(lambda: "additional text" not in tmux_server.capture(pane.pane))
    assert pane.send(step) == "sent"
    assert pane.received() == b"\r"


def test_guarded_single_row_suspension_checks_text(tmux_server, tmp_path, utf8):
    pane = Recorder(tmux_server, tmp_path, "unknown__codex_draft_suspend_80", "codex")
    lines = pane.text.split("\n")
    top = pane.screen.composer.top
    lines[top + 1] = "› kankan: yield"
    lines.pop(top + 2)
    pane.cursor = (len(lines[top + 1]), top + 1)
    pane.redraw("\n".join(lines))
    step = resume_input.make_step("submit", pane.screen, "kankan: yield")
    assert step.valid
    original = pane.text
    pane.redraw(original.replace("yield", "field"))
    assert wait_for(lambda: "kankan: field" in tmux_server.capture(pane.pane))
    assert pane.send(step) == "withheld"
    assert pane.received() == b""
    pane.redraw(original)
    assert pane.send(step) == "sent"
    assert pane.received() == b"\r"


def test_guarded_input_sends_nothing_without_the_pane_or_the_server(menu):
    """tmux evaluates the guard of a missing pane to false; a text it cannot load is withheld, a failed guarded
    command is uncertain."""
    step = resume_input.make_step("move", menu.screen)
    activity = menu.activity()
    assert menu.server.watchers("%999") is None
    assert menu.server.guarded_input("%999", checks=step.checks, activity=activity, key="Down") == "withheld"
    assert menu.server.guarded_input("%999", checks=step.checks, activity=activity, text="resume") == "withheld"
    assert menu.received() == b""
    menu.server.run(["kill-server"])
    assert menu.server.watchers(menu.pane) is None
    assert menu.server.guarded_input(menu.pane, checks=step.checks, activity=activity, key="Down") == "uncertain"
    assert menu.server.guarded_input(menu.pane, checks=step.checks, activity=activity, text="resume") == "withheld"


@pytest.mark.parametrize("arguments", [
    {"key": "Escape"}, {"key": "C-c"}, {}, {"key": "Down", "text": "resume"}])
def test_guarded_input_refuses_forbidden_keys_before_any_tmux_command(monkeypatch, arguments):
    tmux = Tmux()
    monkeypatch.setattr(tmux, "run", lambda *args, **kwargs: pytest.fail("a tmux command was run"))
    with pytest.raises(KankanError):
        tmux.guarded_input("%1", **{"checks": [], "activity": 0, **arguments})


def test_kankans_keys_and_pastes_leave_the_session_activity_alone(tmux_server, tmp_path):
    tmux_server.new_session("quiet", str(tmp_path), ["cat"])
    pane = tmux_server.pane_of_session("quiet")
    clients, created = tmux_server.watchers(pane)
    assert clients == 0
    assert wait_for(lambda: time.time() >= created + 1)
    tmux_server.send_keys(pane, ["a", "Down", "Enter"])
    tmux_server.paste(pane, "automated input", None)
    assert tmux_server.watchers(pane) == (0, created)
    with attached(tmux_server, "quiet") as master:
        clients, joined = tmux_server.watchers(pane)
        assert clients == 1
        assert wait_for(lambda: time.time() >= joined + 1)
        os.write(master, b" ")
        assert wait_for(lambda: tmux_server.watchers(pane)[1] > joined)
        typed = tmux_server.watchers(pane)[1]
    assert tmux_server.watchers(pane) == (0, typed)


def test_terminal_activity_tracks_attach_typing_and_detach(tmux_server, tmp_path):
    from kankan.tmux import TerminalActivity
    session = "terminal-activity"
    tmux_server.new_session(session, str(tmp_path), ["cat"])
    pane = tmux_server.pane_of_session(session)
    assert tmux_server.terminal_activity(session) == TerminalActivity(None, None, False)
    tmux_server.paste(pane, "automatic")
    tmux_server.send_keys(pane, ["Enter"])
    assert tmux_server.terminal_activity(session) == TerminalActivity(None, None, False)
    with attached(tmux_server, session) as master:
        initial = tmux_server.terminal_activity(session)
        assert initial.attached and initial.attached_at == initial.activity and initial.activity is not None
        assert wait_for(lambda: time.time() >= initial.activity + 1)
        os.write(master, b"x")
        assert wait_for(lambda: tmux_server.terminal_activity(session).activity > initial.activity)
        typed = tmux_server.terminal_activity(session)
    detached = tmux_server.terminal_activity(session)
    assert not detached.attached and detached.attached_at == initial.attached_at and detached.activity == typed.activity


def test_terminal_activity_tracks_detach_prefix_before_client_leaves(tmux_server, tmp_path):
    session = "terminal-detach-prefix"
    tmux_server.new_session(session, str(tmp_path), ["cat"])
    with attached(tmux_server, session, already_detached=True) as master:
        initial = tmux_server.terminal_activity(session)
        assert initial.attached and initial.activity is not None
        assert wait_for(lambda: time.time() >= initial.activity + 1)
        os.write(master, b"\x02")
        assert wait_for(lambda: tmux_server.terminal_activity(session).activity > initial.activity)
        prefix = tmux_server.terminal_activity(session)
        assert prefix.attached and prefix.activity > initial.activity
        os.write(master, b"d")
        assert wait_for(lambda: not tmux_server.terminal_activity(session).attached)
