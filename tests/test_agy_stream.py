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
    child.write_text('import json, sys\n'
                     'message = json.loads(sys.stdin.readline())\n'
                     'assert message == {"event":"user", "message":{"content":"hello"}}\n'
                     f'print(json.dumps({{"event":"init", "conversation_id":"{SESSION}"}}))\n'
                     f'print(json.dumps({{"event":"result", "result":{{"status":"{status}", '
                     '"response":"the review", "error":"failure"}}}))\n', encoding="utf-8")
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


def test_teamreview_wraps_stream_command(tmp_path):
    command = ["agy", "--input-format", "stream-json"]
    wrapped = teamreview.with_prompt(command, tmp_path / "prompt")
    assert wrapped[-len(command):] == command
    assert "kankan.agy_stream" in wrapped
    assert "--report" not in wrapped


def test_prompt_encoding():
    assert json.loads(agy_stream.encode_prompt("hello\nworld")) == {
        "event": "user", "message": {"content": "hello\nworld"}}
    assert not agy_stream.is_agy_stream(["agy", "--input-format"])
