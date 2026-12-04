import json
import os
import signal
import stat
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import pytest

from kankan import adapters
from kankan.errors import KankanError, Status


STATUS_CONFIG = {
    "channel": "osc",
    "osc": 7501,
    "require": {"app": "codex"},
    "values": {"idle": "ready", "done": "ready", "working": "busy", "clear": "exited"},
    "confirm": {"new_conversation": ["busy", "ready"], "prompt": ["busy"]},
}


def _override(status):
    path = Path.home() / ".config" / "kankan" / "agents.json"
    data = json.loads(path.read_text())
    data["codex"]["status"] = status
    path.write_text(json.dumps(data))


def test_adapter_status_config():
    _override(STATUS_CONFIG)
    config = adapters.load_adapter(None, "codex").status
    assert config is not None
    assert config.osc == 7501 and config.key == "state"
    assert config.require == {"app": "codex"}
    assert config.settle_seconds == 2 and config.confirm_seconds == 15 and config.silent_seconds == 20
    assert config.confirm == {"new_conversation": ("busy", "ready"), "prompt": ("busy",)}
    assert adapters.load_adapter(None, "claude").status is None


def test_codex_blocked_status_keeps_the_start_gate_closed():
    from kankan.agentstatus import Event, OscParser

    config = adapters.load_adapter(None, "codex").status
    assert config is not None
    assert OscParser(config).feed(b"\x1b]7501;state=blocked:app=codex\x07", 1.0) == [Event("busy", "blocked", 1.0)]


@pytest.mark.parametrize(("key", "value"), [
    ("unknown", "osc"),
    ("channel", "hook"),
    ("osc", True),
    ("key", 7501),
    ("require", {"app": True}),
    ("values", {"ready": "working"}),
    ("confirm", {"answer": ["ready"]}),
    ("confirm", {"prompt": "busy"}),
    ("confirm", {"prompt": ["working"]}),
    ("confirm_seconds", 0),
    ("settle_seconds", False),
    ("silent_seconds", float("inf")),
])
def test_adapter_status_rejects_invalid_key(key, value):
    _override(dict(STATUS_CONFIG, **{key: value}))
    with pytest.raises(KankanError, match=f"status[.]{key}") as caught:
        adapters.load_adapter(None, "codex")
    assert caught.value.status == Status.CONFIG_ERROR


def test_adapter_status_null_override(tmp_path):
    from kankan.config import Paths

    _override(STATUS_CONFIG)
    paths = Paths(tmp_path, tmp_path / ".git", tmp_path / "kankan", "test", tmp_path / "worktrees")
    paths.kankan_dir.mkdir()
    (paths.kankan_dir / "agents.json").write_text('{"codex": {"status": null}}')
    assert adapters.load_adapter(paths, "codex").status is None


def _config():
    _override(STATUS_CONFIG)
    return adapters.load_adapter(None, "codex").status


def test_osc_parser_recognizes_split_frames_and_both_terminators():
    from kankan.agentstatus import Event, OscParser

    parser = OscParser(_config())
    assert parser.feed(b"unrelated output\x1b", at=1) == []
    assert parser.feed(b"]7501;state=idl", at=2) == []
    assert parser.feed(b"e:app=codex\x07\x1b]7501;state=clear\x1b", at=3) == [Event("ready", "idle", 3)]
    assert parser.feed(b"\\other output", at=4) == [Event("exited", "clear", 4)]


def test_osc_parser_ignores_other_channels_and_reports_an_unknown_value():
    from kankan.agentstatus import Event, OscParser, UnknownValue

    parser = OscParser(_config())
    assert parser.feed(b"\x1b]133;state=idle:app=codex\x07\x1b]7501;?\x07"
                       b"\x1b]7501;state=idle\x07\x1b]7501;state=idle:app=other\x07"
                       b"\x1b]7501;state=clear:app=other\x07"
                       b"\x1b]7501;state=sleep:app=codex\x07"
                       b"\x1b]7501;state=done:app=codex\x07", at=1) == [
        UnknownValue("sleep"), Event("ready", "done", 1),
    ]


def test_osc_parser_discards_oversized_sequences_and_resynchronizes():
    from kankan.agentstatus import Event, OscParser

    parser = OscParser(_config())
    assert parser.feed(b"\x1b]7501;state=idle:more=" + b"x" * 4096, at=1) == []
    assert parser.feed(b":app=codex\x07\x1b]7501;state=working:app=codex\x07", at=2) == [
        Event("busy", "working", 2),
    ]
    assert parser.feed(b"\x1b]7501;state=idle:more=" + b"x" * 4096 + b":app=codex\x07", at=3) == []


def test_match_requires_events_after_the_write_and_preserves_order():
    from kankan.agentstatus import Event, match

    events = [Event("busy", "working", 1), Event("ready", "idle", 3),
              Event("busy", "working", 4), Event("exited", "clear", 5)]
    assert not match(("busy", "ready"), events, since=1)
    assert match(("ready", "busy"), events, since=1)
    assert match(("busy", "exited"), events, since=3)
    assert not match(("busy", "exited"), events, since=4)
    # A single read can contain multiple events stamped with the same time.
    assert match(("busy", "ready"), [events[2], Event("ready", "idle", 4)], since=3)


def _wait_for(predicate, seconds=4):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.025)
    return False


@pytest.mark.tmux
def test_tmux_channel_reads_while_listening_and_closes_pipe(tmux_server, tmp_path):
    from kankan.agentstatus import OscChannel

    code = "import sys; [print('\x1b]7501;state=working:app=codex\x07', flush=True) for line in sys.stdin]"
    tmux_server.new_session("status", str(tmp_path), [sys.executable, "-u", "-c", code])
    pane = tmux_server.pane_of_session("status")
    path = tmp_path / "seat's status #{}.fifo"
    path.write_text("stale regular file")
    channel = OscChannel(_config(), tmux_server, pane, path)
    captured = []
    try:
        assert channel.listen("start", time.monotonic() + 10)
        assert tmux_server.pane_pipe(pane)
        assert stat.S_ISFIFO(path.lstat().st_mode) and stat.S_IMODE(path.lstat().st_mode) == 0o600

        # Feed raw output through the pipe before the reader starts, as Popen can.
        tmux_server.paste(pane, "trigger")
        channel.start_reader()
        assert _wait_for(lambda: captured.extend(channel.events()) or captured)
        assert [event.status for event in captured] == ["busy"]
        channel.stop()
        assert not tmux_server.pane_pipe(pane)
        assert channel.events() == []
    finally:
        channel.close()
    assert not path.exists()


@pytest.mark.tmux
def test_tmux_channel_keeps_an_existing_user_pipe(tmux_server, tmp_path):
    from kankan.agentstatus import OscChannel

    tmux_server.new_session("status", str(tmp_path), ["cat"])
    pane = tmux_server.pane_of_session("status")
    tmux_server.pipe_open(pane, "exec cat >/dev/null")
    channel = OscChannel(_config(), tmux_server, pane, tmp_path / "status.fifo")
    try:
        assert not channel.listen("start", time.monotonic() + 10)
        assert channel.pipe_busy
    finally:
        channel.close()
    assert tmux_server.pane_pipe(pane)


@pytest.mark.tmux
def test_osc_channel_drops_oldest_events_when_the_queue_is_full(tmux_server, tmp_path):
    from kankan.agentstatus import OscChannel

    tmux_server.new_session("status", str(tmp_path), ["cat"])
    path = tmp_path / "status.fifo"
    channel = OscChannel(_config(), tmux_server, tmux_server.pane_of_session("status"), path)
    unknown = []
    try:
        assert channel.listen("start", time.monotonic() + 10)
        channel.start_reader()
        frames = (b"\x1b]7501;state=working:app=codex\x07" + b"\x1b]7501;state=idle:app=codex\x07" * 256
                  + b"\x1b]7501;state=sleep:app=codex\x07")
        with path.open("wb", buffering=0) as writer:
            assert writer.write(frames) == len(frames)
        assert _wait_for(lambda: unknown.extend(channel.unknown_values()) or unknown)
        assert channel.overflowed and unknown == ["sleep"]
        assert [event.status for event in channel.events()] == ["ready"] * 255
    finally:
        channel.close()


@contextmanager
def _channel_process(tmux_server, pane, path, seconds):
    helper = """
import time
from pathlib import Path
from kankan.agentstatus import OscChannel, StatusConfig
from kankan.tmux import Tmux
channel = OscChannel(StatusConfig('osc', 7501, {{'idle': 'ready'}}), Tmux({socket!r}), {pane!r}, Path({path!r}))
started = time.time()
deadline = started + {seconds}
assert channel.listen('start', time.monotonic() + {seconds})
channel.start_reader()
print(started, deadline, flush=True)
time.sleep(20)
""".format(socket=tmux_server.socket, pane=pane, path=str(path), seconds=seconds)
    with subprocess.Popen([sys.executable, "-c", helper], stdout=subprocess.PIPE, text=True) as child:
        try:
            started, deadline = map(float, child.stdout.readline().split())
            assert tmux_server.pane_pipe(pane)
            yield child, started, deadline
        finally:
            child.kill()
            child.wait(timeout=5)


@pytest.mark.tmux
def test_tmux_channel_hard_deadline_applies_to_a_stopped_reader(tmux_server, tmp_path):
    code = "import time\nwhile True: print('data', flush=True); time.sleep(.02)"
    tmux_server.new_session("status", str(tmp_path), [sys.executable, "-c", code])
    pane = tmux_server.pane_of_session("status")
    with _channel_process(tmux_server, pane, tmp_path / "status.fifo", seconds=2) as (child, _, _):
        os.kill(child.pid, signal.SIGSTOP)
        assert _wait_for(lambda: not tmux_server.pane_pipe(pane))


@pytest.mark.tmux
@pytest.mark.parametrize("expired", [False, True])
def test_restarting_launcher_handles_only_its_stale_pipe(git_repo, fake_trello, monkeypatch, tmux_server, tmp_path,
                                                        expired):
    from kankan import auditlog, gitutil, seats
    from kankan.launcher import Launcher
    from kankan.seatstate import load_state, update_state
    from tests.helpers import bind_project

    gitutil.run(git_repo, ["branch", "kankan-agents"])
    project = bind_project(git_repo, fake_trello, monkeypatch, integration_branch="kankan-agents")
    launcher = Launcher(project, adapters.load_adapter(project.paths, "codex"), tmux_server, "codex")
    launcher.lease = seats.acquire(project, "codex")
    seat = launcher.held_lease.seat
    tmux_server.new_session("stale-status", str(tmp_path), ["cat"])
    launcher.pane = pane = tmux_server.pane_of_session("stale-status")
    path = project.paths.seats_dir / f"{seat}.status.fifo"

    with _channel_process(tmux_server, pane, path, seconds=1.5 if expired else 10) as (child, started, deadline):
        def leave_stale_period(state):
            state.status_period = {"pid": child.pid, "started": started, "hard_deadline": deadline}
            state.status_silent = True
            state.delivery = {"kind": "prompt", "attempt": 2, "n": 1, "failed": True, "label_set": True}
            state.task_activity = {"task_id": "old-task", "turn": None, "at": started}
        update_state(project.paths, seat, leave_stale_period)
        child.kill()
        child.wait(timeout=5)
        if expired:
            assert _wait_for(lambda: time.time() >= deadline)
            # tmux drops an expired output pipe once it writes again.
            tmux_server.paste(pane, "wake the old pipe")
            assert _wait_for(lambda: not tmux_server.pane_pipe(pane))
            tmux_server.pipe_open(pane, "exec cat >/dev/null")
        assert tmux_server.pane_pipe(pane)

        launcher.reset_start_state()
        assert tmux_server.pane_pipe(pane) == expired
        state = load_state(project.paths, seat)
        assert state.status_period is None and not state.status_silent
        assert state.delivery is None and state.task_activity is None
        assert any(event["event"] == "status_period_closed" and event["reason"] == "replaced"
                   for event in auditlog.read(project.paths))
    seats.release(project, launcher.held_lease)
