import os
import pty
import subprocess
import time

import pytest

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
