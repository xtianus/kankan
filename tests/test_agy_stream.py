import json
import subprocess
import sys

import pytest

from kankan import agy_stream, teamreview


SESSION = "d2411f69-6c47-4daf-a3b6-a60fe512cd12"


def write_events(path, *events):
    path.write_text("".join(json.dumps(event) + "\n" for event in events), encoding="utf-8")


def test_nested_result_and_session(tmp_path):
    output = tmp_path / "output"
    write_events(output, {"event": "result", "result": {"conversation_id": SESSION,
                 "status": "SUCCESS", "response": "review"}})
    assert agy_stream.extract_conversation_id(output, strict=True) == SESSION
    assert agy_stream.extract_result(output) == ("SUCCESS", "review", None)


def test_result_error_and_fallback(tmp_path):
    output = tmp_path / "output"
    write_events(output, {"event": "agent_response", "text_delta": "first"},
                 {"event": "agent_response", "text_delta": " second"},
                 {"event": "result", "result": {"status": "SUCCESS"}})
    assert agy_stream.extract_result(output) == ("SUCCESS", "first second", None)
    write_events(output, {"event": "result", "result": {"status": "ERROR", "error": "quota exhausted"}})
    assert agy_stream.extract_result(output) == ("ERROR", None, "quota exhausted")
    assert agy_stream.extract_error(output) == ("quota exhausted", False)


def test_malformed_and_partial_events(tmp_path):
    output = tmp_path / "output"
    output.write_text('{"event":"result","result":null}\n{"event":"init","conversation_id":"bad"}\n'
                      '{"event":"result","result":{"status":"SUCCESS"}', encoding="utf-8")
    assert agy_stream.extract_result(output) == (None, None, None)
    assert agy_stream.extract_conversation_id(output, strict=True) is None


@pytest.mark.parametrize("report", [False, True])
@pytest.mark.parametrize("status", ["SUCCESS", "ERROR"])
def test_cli_encodes_prompt_and_handles_nested_result(tmp_path, report, status):
    child = tmp_path / "child.py"
    events = [
        {"event": "init", "conversation_id": SESSION},
        {"event": "result", "result": {"status": status, "response": "the review", "error": "failure"}},
    ]
    child.write_text('import json, sys\n'
                     'message = json.loads(sys.stdin.readline())\n'
                     'assert message == {"event":"user", "message":{"content":"hello"}}\n'
                     f'print({json.dumps(events[0])!r})\nprint({json.dumps(events[1])!r})\n',
                     encoding="utf-8")
    target = tmp_path / "report.md"
    command = [sys.executable, "-m", "kankan.agy_stream"]
    if report:
        command.extend(["--report", str(target)])
    command.extend(["--", sys.executable, str(child)])
    result = subprocess.run(command, input="hello", text=True, capture_output=True)
    if status == "SUCCESS":
        assert result.returncode == 0
        if report:
            assert target.read_text(encoding="utf-8") == "the review"
            assert json.loads(result.stdout.splitlines()[0])["conversation_id"] == SESSION
        else:
            assert result.stdout == "the review"
    else:
        assert result.returncode != 0
        assert "failure" in result.stderr
        assert not target.exists()


@pytest.mark.parametrize("report", [False, True])
def test_cli_rejects_empty_success_response(tmp_path, report):
    child = tmp_path / "child.py"
    child.write_text('import json, sys\n'
                     'sys.stdin.readline()\n'
                     'print(json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": ""}}))\n',
                     encoding="utf-8")
    target = tmp_path / "report.md"
    command = [sys.executable, "-m", "kankan.agy_stream"]
    if report:
        command.extend(["--report", str(target)])
    command.extend(["--", sys.executable, str(child)])
    result = subprocess.run(command, input="hello", text=True, capture_output=True)
    assert result.returncode != 0
    assert not target.exists()
    assert result.stderr.strip() == "agy did not return a successful result"


def test_teamreview_wraps_stream_command(tmp_path):
    command = ["agy", "--input-format", "stream-json"]
    wrapped = teamreview.with_prompt(command, tmp_path / "prompt", harness="agy")
    assert wrapped[-len(command):] == command
    assert "kankan.agy_stream" in wrapped
    assert "--report" not in wrapped


def test_prompt_encoding():
    assert json.loads(agy_stream.encode_prompt("hello\nworld")) == {
        "event": "user", "message": {"content": "hello\nworld"}}
    assert not agy_stream.is_agy_stream(["agy", "--input-format"])


def test_non_agy_stream_command_keeps_its_protocol(tmp_path):
    command = ["custom-harness", "--input-format", "stream-json"]
    wrapped = teamreview.with_prompt(command, tmp_path / "prompt", harness="claude")
    assert wrapped[4:] == command


def test_complete_final_result_without_newline_is_read_after_exit(tmp_path):
    output = tmp_path / "output"
    output.write_text(json.dumps({"event": "result", "result": {
        "conversation_id": SESSION, "status": "SUCCESS", "response": "complete"}}))
    assert agy_stream.extract_result(output) == ("SUCCESS", "complete", None)
    assert agy_stream.extract_conversation_id(output, strict=True) is None


def test_closed_consumer_stops_the_stream_child(tmp_path):
    import os
    import signal
    import time
    import uuid

    from kankan import procutil

    marker = tmp_path / "terminated"
    ready = tmp_path / "ready"
    child = tmp_path / "child.py"
    marker_var = "KANKAN_TEST_STREAM_CLEANUP"
    marker_value = uuid.uuid4().hex
    env_entry = f"{marker_var}={marker_value}"
    child.write_text(
        "import json, os, signal, sys\nfrom pathlib import Path\n"
        "from kankan import procutil\n"
        "signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGTERM})\n"
        "signal.signal(signal.SIGTERM, signal.SIG_DFL)\n"
        "pid = os.getpid()\n"
        "started = procutil.start_time(pid)\n"
        "if started is None:\n"
        "    sys.exit(1)\n"
        f"ready = Path({str(ready)!r})\n"
        "temporary = ready.with_suffix('.tmp')\n"
        "temporary.write_text(json.dumps([pid, started]))\n"
        "temporary.replace(ready)\n"
        "print('output', flush=True)\n"
        "received = signal.sigtimedwait({signal.SIGTERM}, 20)\n"
        "if received is None or received.si_signo != signal.SIGTERM:\n"
        "    sys.exit(1)\n"
        f"Path({str(marker)!r}).write_text(json.dumps([pid, started]))\n"
    )

    def child_identity(path):
        try:
            identity = json.loads(path.read_text())
            if (isinstance(identity, list) and len(identity) == 2
                    and all(type(value) is int for value in identity)
                    and identity[0] > 0 and identity[1] >= 0):
                return tuple(identity)
        except (OSError, ValueError):
            pass
        return None

    def live_children():
        directory = str(tmp_path)
        own_pids = {os.getpid(), os.getppid()}
        with_env = set(procutil.pids_with_env(env_entry))
        candidates = [(pid, procutil.start_time(pid))
                      for pid in procutil.pids_with_cwd_under(directory)
                      if pid not in own_pids and pid in with_env]
        # Recheck directory and env marker after capturing start times in case a PID was reused.
        in_directory = set(procutil.pids_with_cwd_under(directory))
        still_with_env = set(procutil.pids_with_env(env_entry))
        return [(pid, started) for pid, started in candidates
                if pid in in_directory and pid in still_with_env
                and started is not None and procutil.alive(pid, started)]

    command = [sys.executable, "-m", "kankan.agy_stream", "--report", str(tmp_path / "report"),
               "--", sys.executable, str(child)]
    bridge = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, cwd=tmp_path,
                              env={**os.environ, marker_var: marker_value})
    try:
        assert bridge.stdout is not None
        bridge.stdout.close()
        assert bridge.wait(timeout=10) != 0
        assert ready.exists(), "child did not publish readiness"
        identity = child_identity(ready)
        assert identity is not None, "invalid child identity"
        assert marker.exists(), "child did not record SIGTERM"
        assert child_identity(marker) == identity, "termination marker has a different identity"
        assert not procutil.alive(*identity), "child survived bridge exit"
        assert not live_children(), "fixture process survived bridge exit"
    finally:
        test_failed = sys.exc_info()[0] is not None
        try:
            if bridge.poll() is None:
                bridge.send_signal(signal.SIGTERM)
                try:
                    bridge.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    bridge.kill()
                    bridge.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired) as error:
            if not test_failed:
                raise
            print(f"bridge cleanup failed: {error}", file=sys.stderr)
        finally:
            primary_failure = sys.exc_info()[0] is not None
            live = live_children()
            unsignalled = [pid for pid, started in live
                           if not procutil.signal_pinned(pid, started, signal.SIGKILL)
                           and procutil.alive(pid, started)]
            # If pinned signaling is unavailable, let the fixture's own wait expire.
            deadline = time.monotonic() + (22 if unsignalled else 2)
            while live and time.monotonic() < deadline:
                live = [(pid, started) for pid, started in live if procutil.alive(pid, started)]
                if live:
                    time.sleep(0.01)
            if live:
                message = f"child cleanup timed out: {live}"
                if primary_failure:
                    print(message, file=sys.stderr)
                else:
                    pytest.fail(message)
