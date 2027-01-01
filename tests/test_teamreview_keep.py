"""The wrapper of one request of a continuable team review conversation (teamreview-loop T§4)."""
import os
import shutil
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


def run(folder, script, *args, prefix=(), answer="output.log", env=None):
    """``script`` as the teammate's command, run by the wrapper with ``answer`` as its answer file."""
    return subprocess.run(
        [*prefix, "bash", str(KEEP), str(folder), answer, "--", "bash", "-c", script, "stand-in", *args],
        capture_output=True, timeout=30, env=env)


def test_prompt_output_exit_code_and_arguments(folder):
    result = run(folder, 'cat; printf "[%s]" "$1" "$KANKAN_TEAMREVIEW_DIR" >&2; exit 23', "a name with spaces")
    expected = (folder / "prompt.md").read_bytes() + f"[a name with spaces][{folder}]".encode()
    assert result.returncode == 23
    assert result.stdout == expected == (folder / "output.log").read_bytes()
    assert (folder / "exit").read_text() == "23\n"


def test_files_are_private(folder):
    run(folder, 'echo answer > "$KANKAN_TEAMREVIEW_DIR/report.md"', answer="report.md")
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
    result = run(folder, 'echo events; echo answer > "$KANKAN_TEAMREVIEW_DIR/report.md"', answer="report.md")
    assert (result.returncode, result.stdout) == (0, b"answer\n")


def test_empty_report_prints_the_output_and_is_no_answer(folder):
    result = run(folder, 'echo events; : > "$KANKAN_TEAMREVIEW_DIR/report.md"', answer="report.md")
    assert (result.returncode, result.stdout) == (1, b"events\n")
    assert b"No answer" in result.stderr
    assert (folder / "exit").read_text() == "1\n"
    assert (folder / "report.md").read_bytes() == b""


def test_a_missing_report_is_no_answer_and_prints_the_output(folder):
    result = run(folder, "echo events", answer="report.md")
    assert (result.returncode, result.stdout) == (1, b"events\n")
    assert (folder / "exit").read_text() == "1\n"


@pytest.mark.parametrize("script", ["true", r"printf ' \n\t\n'"])
def test_a_blank_answer_is_no_answer(folder, script):
    assert run(folder, script).returncode == 1
    assert (folder / "exit").read_text() == "1\n"


def test_a_failing_command_keeps_its_exit_code_without_an_answer(folder):
    assert run(folder, "exit 7").returncode == 7
    assert (folder / "exit").read_text() == "7\n"


def test_a_second_run_is_refused_and_leaves_the_first_one(folder):
    assert run(folder, "echo first").returncode == 0
    second = run(folder, "echo second; exit 5")
    assert second.returncode == 1 and second.stdout == b""
    assert (folder / "output.log").read_bytes() == b"first\n"
    assert (folder / "exit").read_text() == "0\n"


def test_a_withdrawn_request_is_refused_and_never_runs(folder, tmp_path):
    (folder / "started").mkdir()
    ran = tmp_path / "ran"
    result = run(folder, f'touch "{ran}"')
    assert result.returncode == 1 and b"withdrawn" in result.stderr
    assert not ran.exists() and not (folder / "output.log").exists() and not (folder / "exit").exists()


def test_the_wrapper_carries_the_marker_when_it_claims_the_request(folder, tmp_path):
    """The deletion finds the wrapper by the environment it started with, before it claims."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    seen = tmp_path / "environ"
    mkdir = shutil.which("mkdir")
    (bin_dir / "mkdir").write_text(f'#!/bin/sh\ncat "/proc/$PPID/environ" > "{seen}"\nexec "{mkdir}" "$@"\n')
    (bin_dir / "mkdir").chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}
    env.pop("KANKAN_TEAMREVIEW_DIR", None)
    assert run(folder, "echo ok", env=env).returncode == 0
    assert f"KANKAN_TEAMREVIEW_DIR={folder}".encode() in seen.read_bytes().split(b"\0")


@pytest.mark.parametrize("blocked", ["exit.tmp", "exit"])
@pytest.mark.parametrize("script, status", [("echo answer", 1), ("echo answer; exit 7", 7)])
def test_a_marker_that_cannot_be_written(folder, script, status, blocked):
    (folder / blocked).mkdir()
    result = run(folder, script)
    assert (result.returncode, result.stdout) == (status, b"answer\n")
    assert b"delivered or recorded" in result.stderr
    assert not (folder / "exit").is_file()
    assert blocked != "exit" or list((folder / "exit").iterdir()) == []


def test_an_answer_that_cannot_be_printed_is_no_answer(folder):
    with open("/dev/full", "wb") as full:
        result = subprocess.run(["bash", str(KEEP), str(folder), "output.log", "--", "echo", "answer"],
                                stdout=full, stderr=subprocess.PIPE, timeout=30)
    assert result.returncode == 1
    assert b"delivered or recorded" in result.stderr
    assert (folder / "exit").read_text() == "1\n"


@pytest.mark.parametrize("script", ["sleep 30", "trap 'exit 0' TERM; sleep 30 & wait"])
def test_a_stopped_request_records_no_exit_and_leaves_no_process(folder, script):
    result = run(folder, script, prefix=("timeout", "1"))
    assert result.returncode == 124
    assert not (folder / "exit").exists()
    deadline = time.monotonic() + 10
    while procutil.pids_with_env(f"KANKAN_TEAMREVIEW_DIR={folder}") and time.monotonic() < deadline:
        time.sleep(0.05)
    assert procutil.pids_with_env(f"KANKAN_TEAMREVIEW_DIR={folder}") == []


@pytest.mark.parametrize("args", [[], ["folder", "--"], ["folder", "output.log", "--"], ["folder", "cat", "x", "y"]])
def test_usage(tmp_path, args):
    result = subprocess.run(["bash", str(KEEP), *args], capture_output=True, cwd=tmp_path, timeout=30)
    assert result.returncode == 2 and result.stderr.startswith(b"Usage:")
