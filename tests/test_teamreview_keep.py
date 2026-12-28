"""The wrapper of one request of a continuable team review conversation (teamreview-loop T§4)."""
import stat
import subprocess
import time
from pathlib import Path

import pytest

from kankan import procutil
from kankan.teamreview import WRAPPER

KEEP = WRAPPER.with_name("teamreview-keep.sh")


@pytest.fixture
def folder(tmp_path):
    result = tmp_path / "a request folder"
    result.mkdir()
    (result / "prompt.md").write_bytes(b"review this\r\n\x00\xff")
    return result


def run(folder, script, *args, prefix=()):
    """``script`` as the teammate's command, run by the wrapper."""
    return subprocess.run([*prefix, "bash", str(KEEP), str(folder), "--", "bash", "-c", script, "stand-in", *args],
                          capture_output=True, timeout=30)


def test_prompt_output_exit_code_and_arguments(folder):
    result = run(folder, 'cat; printf "[%s]" "$1" "$KANKAN_TEAMREVIEW_DIR" >&2; exit 23', "a name with spaces")
    expected = (folder / "prompt.md").read_bytes() + f"[a name with spaces][{folder}]".encode()
    assert result.returncode == 23
    assert result.stdout == expected == (folder / "output.log").read_bytes()
    assert (folder / "exit").read_text() == "23\n"


def test_files_are_private(folder):
    run(folder, 'echo answer > "$KANKAN_TEAMREVIEW_DIR/report.md"')
    for name in ("output.log", "exit"):
        assert stat.S_IMODE((folder / name).stat().st_mode) == 0o600, name
    assert not (folder / "exit.tmp").exists()


def test_nothing_starts_once_the_task_has_ended(tmp_path):
    folder = tmp_path / "task" / "teamreview" / "1"
    folder.mkdir(parents=True)
    (folder / "prompt.md").touch()
    (tmp_path / "task" / ".ended").touch()
    assert run(folder, "echo started").returncode == 1
    assert [entry.name for entry in folder.iterdir()] == ["prompt.md"]


def test_the_command_keeps_the_callers_umask(folder):
    expected = subprocess.run(["bash", "-c", "umask"], capture_output=True).stdout
    assert run(folder, "umask").stdout == expected


def test_report_is_printed_in_place_of_the_output(folder):
    result = run(folder, 'echo events; echo answer > "$KANKAN_TEAMREVIEW_DIR/report.md"')
    assert (result.returncode, result.stdout) == (0, b"answer\n")


def test_empty_report_prints_the_output(folder):
    result = run(folder, 'echo events; : > "$KANKAN_TEAMREVIEW_DIR/report.md"')
    assert (result.returncode, result.stdout) == (0, b"events\n")
    assert (folder / "report.md").read_bytes() == b""


@pytest.mark.parametrize("script", ["sleep 30", "trap 'exit 0' TERM; sleep 30 & wait"])
def test_a_stopped_request_records_no_exit_and_leaves_no_process(folder, script):
    result = run(folder, script, prefix=("timeout", "1"))
    assert result.returncode == 124
    assert not (folder / "exit").exists()
    deadline = time.monotonic() + 10
    while procutil.pids_with_env(f"KANKAN_TEAMREVIEW_DIR={folder}") and time.monotonic() < deadline:
        time.sleep(0.05)
    assert procutil.pids_with_env(f"KANKAN_TEAMREVIEW_DIR={folder}") == []


@pytest.mark.parametrize("args", [[], ["folder", "--"], ["folder", "cat", "x"]])
def test_usage(tmp_path, args):
    result = subprocess.run(["bash", str(KEEP), *args], capture_output=True, cwd=tmp_path, timeout=30)
    assert result.returncode == 2 and result.stderr.startswith(b"Usage:")
