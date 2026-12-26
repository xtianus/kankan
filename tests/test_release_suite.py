"""The tickets of kind ``release`` (release T§4.3; F§3.2, F§8 tests 9–11): a ticket owned by the calling process
instead of an instance, with the suite warden on and off, its ends and what leaves it alone. The tests of the command
itself use these tickets too."""
from __future__ import annotations

import contextlib
import io
import json
import signal
import subprocess
import sys
from pathlib import Path
from typing import Any, Iterator

import pytest

from kankan import cli, gitutil, messages, procutil, releasecard, stopall, suitewarden
from kankan import release as release_module
from kankan.config import save_config
from kankan.config_io import FileLockTimeout
from kankan.errors import Status
from tests.agent_helpers import Agents
from tests.suite_helpers import (blocker, cleanup, finished, gone, implementer, integrate_card, make_project,
                                 patch_runner, pid_of, read, release_cli, release_env, release_tickets, set_local,
                                 set_setting, submit, tip, wait_state)


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    return make_project(git_repo, fake_trello, monkeypatch)


@pytest.fixture
def agents(project, fake_trello, monkeypatch):
    agents = Agents(project, fake_trello, monkeypatch)
    with cleanup(project, agents):
        yield agents


def folder(project: Any) -> Path:
    """A linked worktree as the release folder."""
    path = project.paths.worktree_root / "release"
    if not path.exists():
        gitutil.run(project.paths.repo, ["worktree", "add", "--detach", str(path), "main"])
    return path


def release(project: Any, command: str = "true") -> str:
    return str(suitewarden.create_release(project, folder(project), command)[1]["id"])


def user(monkeypatch: Any, project: Any, *argv: str) -> tuple[int, dict[str, Any]]:
    """``kankan suite <argv>`` typed by the user in the main checkout."""
    for name in ("KANKAN_INSTANCE", "KANKAN_SESSION", "KANKAN_PROJECT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(project.main_checkout)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = cli.main(["suite", *argv, "--json"])
    return code, json.loads(out.getvalue().strip().splitlines()[-1])


def test_a_release_ticket_belongs_to_the_calling_process(project, agents):
    ticket = release(project)
    record = finished(project, ticket)
    assert record["state"] == "passed" and record["kind"] == "release" and record["turn"] is True
    for key in ("instance", "session", "assignment", "task_id", "card", "short"):
        assert record[key] is None
    assert record["owner"] == {"boot_id": procutil.boot_id(), "pid": record["owner"]["pid"],
                               "start": procutil.start_time(record["owner"]["pid"])}
    assert record["worktree"] == str(folder(project)) and record["notified"] is False and record["board"] == {}


def test_a_release_runs_again_although_the_commit_passed(project, agents):
    first = finished(project, release(project))
    second = finished(project, release(project))
    assert first["state"] == second["state"] == "passed" and first["id"] != second["id"]


def test_with_the_warden_off_a_release_does_not_wait_for_the_turn(project, agents, fake_trello, tmp_path):
    agent = implementer(project, fake_trello, agents)
    command, go = blocker(tmp_path)
    held = str(submit(agent, command)["ticket"])
    assert wait_state(project, held, "running")["shared"]

    set_setting(project, suite_warden=False)
    record = finished(project, release(project))
    assert record["state"] == "passed" and record["turn"] is False and record["shared"] is None
    assert not record["warnings"] and read(project, held)["state"] == "running"
    go()


def test_with_the_warden_on_a_release_waits_for_the_turn(project, agents, fake_trello, tmp_path):
    agent = implementer(project, fake_trello, agents)
    command, go = blocker(tmp_path)
    held = str(submit(agent, command)["ticket"])
    wait_state(project, held, "running")

    ticket = release(project)
    record = read(project, ticket)
    assert record["state"] == "waiting" and record["shared"] and not record["warnings"]
    rows = suitewarden.queue(project)
    assert [row["ticket"] for row in rows] == [held, ticket] and rows[1]["kind"] == "release"
    assert f"`{ticket}` (release)" in suitewarden.queue_text(project, rows)
    go()
    assert finished(project, ticket)["state"] == "passed"


def test_a_release_ticket_of_a_dead_owner_is_cancelled(project, agents, monkeypatch, tmp_path):
    patch_runner(monkeypatch, OWNER_CHECK_SECONDS=0.2)
    folder(project)
    command, _ = blocker(tmp_path)
    patch = "suitewarden.OWNER_CHECK_SECONDS = 0.2; "
    code = ("import sys, time; from pathlib import Path; from kankan import suitewarden; "
            "from kankan.project import Project; "
            f"suitewarden.build.command = lambda *a, **k: [sys.executable, '-c', "
            f"'import sys; from kankan import suitewarden; {patch}from kankan.cli import main; sys.exit(main())', *a]; "
            "p = Project.open(sys.argv[1]); "
            "ticket = suitewarden.create_release(p, p.paths.worktree_root / 'release', sys.argv[2])[1]; "
            "print(ticket['id'], flush=True); "
            "time.sleep(60)")
    owner = subprocess.Popen([sys.executable, "-c", code, str(project.main_checkout), command],
                             stdout=subprocess.PIPE, text=True)
    try:
        assert owner.stdout is not None
        ticket = owner.stdout.readline().strip()
        wait_state(project, ticket, "running")
        owner.kill()
        owner.wait()
        record = finished(project, ticket)
    finally:
        if owner.poll() is None:
            owner.kill()
            owner.wait()
    assert record["state"] == "cancelled" and record["reason"] == messages.RELEASE_OWNER_LOST


def test_kankan_stop_and_reconcile_leave_a_release_alone(project, agents, monkeypatch, tmp_path, tmux_server):
    monkeypatch.setenv("KANKAN_TMUX_SOCKET", tmux_server.socket)
    command, go = blocker(tmp_path)
    ticket = release(project, command)
    wait_state(project, ticket, "running")
    stopall.stop_all(project, confirm=lambda text: True, say=lambda text: None)
    assert suitewarden.end_orphans(project.paths, [], "gone") == []
    assert suitewarden.end_tickets(project.paths, "impl-claude-1", "gone") == []
    assert suitewarden.end_tickets(project.paths, None, "gone") == []
    assert read(project, ticket)["state"] == "running" and not read(project, ticket).get("stop")
    go()
    assert finished(project, ticket)["state"] == "passed"


def test_end_tickets_of_releases_includes_them(project, agents, tmp_path):
    command, _ = blocker(tmp_path)
    ticket = release(project, command)
    wait_state(project, ticket, "running")
    assert suitewarden.end_tickets(project.paths, None, "destroyed", releases=True) == [ticket]
    assert finished(project, ticket)["state"] == "cancelled"


def test_the_user_sees_and_cancels_a_release(project, agents, monkeypatch, tmp_path):
    set_setting(project, suite_warden=False)
    pidfile = tmp_path / "pid"
    ticket = release(project, f"sleep 60 & echo $! > '{pidfile}'; wait")
    wait_state(project, ticket, "running")
    pid = pid_of(pidfile)
    code, envelope = user(monkeypatch, project, "status")
    assert code == 0 and [row["ticket"] for row in envelope["data"]["queue"]] == [ticket]
    text = envelope["message"]
    assert messages.SUITE_OFF in text and f"`{ticket}` (release)" in text
    code, envelope = user(monkeypatch, project, "cancel", ticket)
    assert code == 0 and envelope["data"]["state"] == "stopped"
    assert gone(pid) and finished(project, ticket)["state"] == "stopped"


def test_the_time_limit_stops_a_release(project, agents):
    set_setting(project, test_timeout=1)
    record = finished(project, release(project, "sleep 60"), timeout=30)
    assert record["state"] == "timeout" and record["limit"] == 1


def test_a_release_runner_that_cannot_start_is_reported(project, agents, monkeypatch, reported):
    monkeypatch.setattr(suitewarden.build, "command", lambda *a, **k: ["/nonexistent-runner"])
    set_local(project, test_command="true")
    integrate_card(project)
    old = tip(project, "main")
    code, envelope, _ = release_cli(project, monkeypatch)
    assert code == 14 and envelope["data"]["reason"] == "crashed", envelope
    message = envelope["message"]
    assert "did not run to its end" in message and "Nothing was merged." in message and "runner.log" in message
    assert "kankan suite submit" not in message and tip(project, "main") == old and not reported
    assert not any(suitewarden.is_open(record) for _, record in suitewarden.tickets(project.paths))


# ---------------------------------------------------------------------- the command itself (F§8 tests 7, 9–11, 19)

@pytest.fixture
def reported(monkeypatch):
    """The fix card stubbed out: the failures it was given."""
    seen: list[releasecard.Failure] = []

    def report(project: Any, failure: releasecard.Failure) -> releasecard.Reported:
        seen.append(failure)
        return releasecard.Reported("card stub", card={"id": "c1", "short": "Zz99Zz99", "url": "u"})

    monkeypatch.setattr(releasecard, "report", report)
    monkeypatch.setattr(release_module, "POLL_SECONDS", 0.05)
    return seen


def test_a_failed_suite_keeps_the_log_and_reports_it(project, agents, monkeypatch, reported):
    set_local(project, test_command="echo broken-thing; exit 3")
    tested = integrate_card(project)
    old = tip(project, "main")
    code, envelope, progress = release_cli(project, monkeypatch)
    assert code == 14 and envelope["data"]["reason"] == "test_failed", envelope
    log = releasecard.state_dir(project.paths) / releasecard.LOG
    data = envelope["data"]
    assert data["test_failed"] is True and data["commit"] == tested and data["log"] == str(log)
    assert data["card"]["short"] == "Zz99Zz99" and "card_error" not in data
    assert log.read_text() == "broken-thing\n" and "broken-thing" in progress and str(log) in progress
    assert "card stub" in envelope["message"] and tip(project, "main") == old
    [failure] = reported
    assert failure.commit == tested and failure.branch == "kankan-agents" and failure.log == log
    assert failure.how == "exit code 3" and failure.command == "echo broken-thing; exit 3"
    assert release_tickets(project)[-1]["notified"] is True


@pytest.mark.parametrize("error", [
    OSError(28, "No space left on device"),
    FileLockTimeout(Status.INTERNAL_ERROR, "timed out waiting for the ticket lock"),
], ids=["full disk", "lock timeout"])
@pytest.mark.parametrize("command, passed", [("exit 3", False), ("true", True)], ids=["failed", "passed"])
def test_a_ticket_that_cannot_be_marked_keeps_the_outcome(project, agents, monkeypatch, reported, error, command,
                                                          passed):
    calls: list[Path] = []

    def mark_notified(directory: Path) -> None:
        calls.append(directory)
        raise error

    monkeypatch.setattr(suitewarden, "mark_notified", mark_notified)
    set_local(project, test_command=command)
    tested = integrate_card(project)
    old = tip(project, "main")
    code, envelope, _ = release_cli(project, monkeypatch)
    assert calls
    if passed:
        assert code == 0 and tip(project, "main") == tested and not reported, envelope
    else:
        assert code == 14 and envelope["data"]["reason"] == "test_failed", envelope
        assert len(reported) == 1 and tip(project, "main") == old


def test_the_log_of_a_failure_goes_at_the_next_release(project, agents, monkeypatch, reported):
    set_local(project, test_command="exit 1")
    integrate_card(project)
    log = releasecard.state_dir(project.paths) / releasecard.LOG
    release_cli(project, monkeypatch)
    assert log.is_file()
    set_local(project, test_command="true")
    assert release_cli(project, monkeypatch)[0] == 0 and not log.exists()


def test_a_release_past_the_time_limit_is_a_failure(project, agents, monkeypatch, reported):
    set_local(project, test_command="echo slow; sleep 60", test_timeout=1)
    integrate_card(project)
    code, envelope, progress = release_cli(project, monkeypatch)
    assert code == 14 and envelope["data"]["reason"] == "test_failed", envelope
    assert reported[0].how == "stopped by its time limit of 1 s" and "slow" in progress


def start_release(project: Any) -> "subprocess.Popen[str]":
    """``kankan release`` as a process of its own, a new session, the signals as a terminal leaves them."""
    def restore() -> None:
        signal.signal(signal.SIGINT, signal.SIG_DFL)

    return subprocess.Popen([sys.executable, "-m", "kankan", "release", "--json"], cwd=str(project.main_checkout),
                            env=release_env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            start_new_session=True, preexec_fn=restore)


@contextlib.contextmanager
def running(project: Any) -> Iterator["subprocess.Popen[str]"]:
    process = start_release(project)
    try:
        yield process
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()


def answer(process: "subprocess.Popen[str]") -> tuple[dict[str, Any], str]:
    out, err = process.communicate(timeout=30)
    return json.loads(out.strip().splitlines()[-1]), err


def wait_progress(process: "subprocess.Popen[str]", text: str) -> None:
    """Read the progress of a running release until ``text``."""
    assert process.stderr is not None
    seen = ""
    while text not in seen:
        line = process.stderr.readline()
        assert line, seen
        seen += line


def sleeper(pidfile: Path) -> str:
    """A suite that runs until it is stopped, with the pid of a process of its own in ``pidfile``."""
    return f"sleep 60 & echo $! > '{pidfile}'; wait"


@pytest.mark.parametrize("number", [signal.SIGINT, signal.SIGTERM, signal.SIGHUP])
def test_an_interrupted_release_ends_its_suite(project, agents, tmp_path, number):
    pidfile = tmp_path / "pid"
    set_local(project, test_command=sleeper(pidfile))
    integrate_card(project)
    old = tip(project, "main")
    with running(project) as process:
        wait_progress(process, "Running the full suite")  # the ticket is in the command's hands
        pid = pid_of(pidfile)
        process.send_signal(number)
        envelope, _ = answer(process)
    assert process.returncode == 14 and envelope["data"]["reason"] == "interrupted", envelope
    assert gone(pid) and tip(project, "main") == old
    [ticket] = release_tickets(project)
    assert ticket["state"] == "cancelled" and ticket["reason"] == messages.RELEASE_TICKET_REASON
    assert not (releasecard.state_dir(project.paths) / releasecard.LOG).exists()


def test_an_interrupted_preparation_leaves_no_process(project, agents, tmp_path):
    pidfile = tmp_path / "pid"
    set_local(project, test_command="true", release_prepare_command=sleeper(pidfile))
    integrate_card(project)
    with running(project) as process:
        pid = pid_of(pidfile)
        process.send_signal(signal.SIGTERM)
        envelope, _ = answer(process)
    assert envelope["data"]["reason"] == "interrupted" and gone(pid) and not release_tickets(project)


def test_a_killed_release_is_followed_at_once_by_another(project, agents, tmp_path, monkeypatch, reported):
    pidfile = tmp_path / "pid"
    set_local(project, test_command=sleeper(pidfile))
    tested = integrate_card(project)
    with running(project) as process:
        pid = pid_of(pidfile)
        process.kill()
        process.wait()
    set_local(project, test_command="true")
    code, envelope, _ = release_cli(project, monkeypatch)
    assert code == 0 and envelope["data"]["released"] is True, envelope
    assert tip(project, "main") == tested and gone(pid)
    first, second = release_tickets(project)
    assert first["state"] == "cancelled" and second["state"] == "passed"


def test_a_release_waits_behind_an_agents_run_and_shows_its_position(project, agents, fake_trello, tmp_path):
    agent = implementer(project, fake_trello, agents)
    command, go = blocker(tmp_path)
    held = str(submit(agent, command)["ticket"])
    wait_state(project, held, "running")
    set_local(project, test_command="true")
    integrate_card(project)
    with running(project) as process:
        wait_progress(process, "position 2")
        assert release_tickets(project)[0]["state"] == "waiting"
        go()
        envelope, _ = answer(process)
    assert envelope["data"]["released"] is True, envelope


def test_suite_cancel_ends_a_release(project, agents, monkeypatch, tmp_path):
    pidfile = tmp_path / "pid"
    set_local(project, test_command=sleeper(pidfile))
    integrate_card(project)
    old = tip(project, "main")
    with running(project) as process:
        pid = pid_of(pidfile)
        [ticket] = release_tickets(project)
        code, _ = user(monkeypatch, project, "cancel", ticket["id"])
        assert code == 0
        envelope, _ = answer(process)
    assert envelope["data"]["reason"] == "stopped" and "Nothing was merged" in envelope["message"], envelope
    assert gone(pid) and tip(project, "main") == old
    assert not (releasecard.state_dir(project.paths) / releasecard.LOG).exists()


def test_a_failed_release_with_the_board_unreachable_reports_it(project, agents, monkeypatch, fake_trello):
    set_local(project, test_command="echo broken-thing; exit 1", trello_timeout=2)
    integrate_card(project)
    project.cfg.trello_base_url = "http://127.0.0.1:9"
    save_config(project.paths, project.cfg)
    monkeypatch.setattr(release_module, "POLL_SECONDS", 0.05)
    code, envelope, progress = release_cli(project, monkeypatch)
    data = envelope["data"]
    assert code == 14 and data["test_failed"] is True and data["card_error"] and "card" not in data, envelope
    assert data["log"] in envelope["message"] and "broken-thing" in progress


def test_an_interruption_while_the_ticket_is_made_ends_it(project, agents, monkeypatch, tmp_path, reported):
    """Ctrl-C can arrive once the suite runs and before ``create_release`` has answered."""
    pidfile = tmp_path / "pid"
    set_local(project, test_command=sleeper(pidfile))
    integrate_card(project)
    real = suitewarden.create_release

    def interrupted(*args: Any) -> Any:
        real(*args)
        pid_of(pidfile)
        raise KeyboardInterrupt

    monkeypatch.setattr(suitewarden, "create_release", interrupted)
    code, envelope, _ = release_cli(project, monkeypatch)
    assert code == 14 and envelope["data"]["reason"] == "interrupted", envelope
    [ticket] = release_tickets(project)
    assert not suitewarden.is_open(ticket), ticket["state"]
    assert gone(pid_of(pidfile))
