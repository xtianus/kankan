"""The runner of a full test run (suite warden T§5, T§13): real detached runners with short shell commands, the ways a
run ends, its processes, the turn folder's failures and the order of two tickets."""
from __future__ import annotations

import os
import signal
import time
from pathlib import Path
from typing import Any, Iterator

import pytest

from kankan import gitutil, procutil, suiteturns, suitewarden
from kankan.project import Project
from kankan.refstore import card_ref
from tests.agent_helpers import CODEX, Agents, record_of, write_record
from tests.suite_helpers import (blocker, cleanup, directory, finished, gone, implementer, make_project, patch_runner,
                                 pid_of, read, set_setting, submit, suite, wait_for, wait_state)


@pytest.fixture
def project(git_repo: Path, fake_trello: Any, monkeypatch: Any) -> Project:
    return make_project(git_repo, fake_trello, monkeypatch)


@pytest.fixture
def agents(project: Project, fake_trello: Any, monkeypatch: Any) -> Iterator[Agents]:
    found = Agents(project, fake_trello, monkeypatch)
    with cleanup(project, found):
        yield found


@pytest.fixture
def lead(project: Project, fake_trello: Any, agents: Agents) -> Any:
    return implementer(project, fake_trello, agents)


def output(project: Project, ticket: str) -> str:
    return (directory(project, ticket) / "output.log").read_text()


def test_a_pass_records_the_output_the_history_and_releases_the_turn(project: Project, lead: Any) -> None:
    data = submit(lead, "echo hello; echo oops >&2")
    ticket = data["ticket"]
    record = finished(project, ticket)
    assert (record["state"], record["exit_code"], record["warnings"]) == ("passed", 0, [])
    assert "hello" in output(project, ticket) and "oops" in output(project, ticket)
    assert record["seconds"] >= 0 and record["changed_files"] == []
    assert suitewarden.expected_seconds(project.paths, record["command"]) == 1
    # the default turn folder is private to this test's HOME and holds no ticket once the run is over
    folder = suiteturns.folder(suiteturns.DEFAULT_FOLDER)
    assert str(folder).startswith(os.environ["HOME"]) and str(folder) == record["turn_folder"]
    assert not list(folder.glob("t-*.json"))
    assert suiteturns.TurnFolder(folder).try_turn()


def test_a_failure_keeps_the_exit_code(project: Project, lead: Any) -> None:
    ticket = submit(lead, "exit 3")["ticket"]
    record = finished(project, ticket)
    assert (record["state"], record["exit_code"]) == ("failed", 3)
    assert not suitewarden._history(project.paths, "exit 3").get("passes")


def test_the_time_limit_stops_the_suite_and_leaves_no_history(project: Project, lead: Any, tmp_path: Path) -> None:
    set_setting(project, test_timeout=1)
    pid_file = tmp_path / "pid"
    ticket = submit(lead, f"sleep 60 & echo $! > {pid_file}; wait")["ticket"]
    record = finished(project, ticket)
    assert record["state"] == "timeout" and 1 <= record["seconds"] < 8 and record["limit"] == 1
    assert gone(pid_of(pid_file))
    assert suitewarden.expected_seconds(project.paths, record["command"]) is None


def test_the_first_estimate_comes_back_from_submit(project: Project, lead: Any, tmp_path: Path) -> None:
    command, release = blocker(tmp_path)
    data = submit(lead, command)
    assert data["state"] in ("waiting", "running") and data["position"] == 1 and data["assumed"] is True
    assert data["wait_seconds"] == 0 and 25 <= data["end_seconds"] <= 30
    assert data["suggested_timeout_seconds"] == suiteturns.suggested(data["end_seconds"])
    assert data["starts_at"] and data["ends_at"] and data["reused"] is False
    release()
    assert finished(project, data["ticket"])["state"] == "passed"


def test_the_estimate_is_refreshed_while_the_suite_runs(project: Project, lead: Any, tmp_path: Path,
                                                        monkeypatch: Any) -> None:
    patch_runner(monkeypatch, ESTIMATE_SECONDS=0.3)
    command, release = blocker(tmp_path)
    ticket = submit(lead, command)["ticket"]
    wait_state(project, ticket, "running")
    first = wait_for(lambda: read(project, ticket)["estimate"])
    wait_for(lambda: read(project, ticket)["estimate"]["at"] > first["at"] + 0.3, what="a newer estimate")
    release()
    finished(project, ticket)


def test_a_run_waits_for_the_turn_of_another_worktree(project: Project, fake_trello: Any, agents: Agents,
                                                      lead: Any, tmp_path: Path) -> None:
    other = implementer(project, fake_trello, agents, name="impl-codex-1", agent_type=CODEX)
    command, release = blocker(tmp_path)
    first = submit(lead, command)["ticket"]
    wait_state(project, first, "running")
    second = submit(other, f"echo second >> {tmp_path}/order")
    assert second["position"] == 2 and second["wait_seconds"] > 0
    time.sleep(0.5)
    assert read(project, second["ticket"])["state"] == "waiting" and not (tmp_path / "order").exists()
    release()
    assert finished(project, first)["state"] == "passed"
    assert finished(project, second["ticket"])["state"] == "passed"
    assert read(project, second["ticket"])["started_at"] >= read(project, first)["started_at"]


@pytest.mark.parametrize("by,state", [("agent", "cancelled"), ("user", "stopped"), ("kankan", "cancelled")])
def test_stop_while_running_ends_the_processes_that_detach(project: Project, lead: Any, tmp_path: Path, by: str,
                                                           state: str) -> None:
    """F§11 test 9: the suite and whatever it started go, also a process that dropped the ticket's marker."""
    daemon, unmarked = tmp_path / "daemon", tmp_path / "unmarked"
    command = (f"setsid sleep 60 & echo $! > {daemon}; "
               f"env -i setsid sh -c 'echo $$ > {unmarked}; exec sleep 60' & sleep 60")
    ticket = submit(lead, command)["ticket"]
    pids = [pid_of(daemon), pid_of(unmarked)]
    wait_state(project, ticket, "running")
    record = suitewarden.end_ticket(directory(project, ticket), by, "asked")
    assert record is not None and (record["state"], record["reason"]) == (state, "asked")
    assert all(gone(pid) for pid in pids)
    assert finished(project, ticket)["state"] == state
    assert suitewarden.expected_seconds(project.paths, command) is None


def test_stop_while_waiting_never_starts_the_suite(project: Project, fake_trello: Any, agents: Agents, lead: Any,
                                                   tmp_path: Path) -> None:
    other = implementer(project, fake_trello, agents, name="impl-codex-1", agent_type=CODEX)
    command, release = blocker(tmp_path)
    first = submit(lead, command)["ticket"]
    wait_state(project, first, "running")
    second = submit(other, f"touch {tmp_path}/ran")["ticket"]
    record = suitewarden.end_ticket(directory(project, second), "user", "stopped by hand")
    assert record is not None and record["state"] == "stopped" and record["started_at"] is None
    assert finished(project, second)["state"] == "stopped"
    release()
    finished(project, first)
    assert not (tmp_path / "ran").exists()
    assert not (directory(project, second) / "output.log").exists()


def test_a_change_while_the_ticket_waits_means_not_run(project: Project, fake_trello: Any, agents: Agents, lead: Any,
                                                       tmp_path: Path) -> None:
    other = implementer(project, fake_trello, agents, name="impl-codex-1", agent_type=CODEX)
    command, release = blocker(tmp_path)
    first = submit(lead, command)["ticket"]
    wait_state(project, first, "running")
    second = submit(other, f"touch {tmp_path}/ran")["ticket"]
    (other.worktree / "new.py").write_text("x")
    release()
    record = finished(project, second)
    assert record["state"] == "not_run" and record["changed_files"] == ["new.py"] and "new.py" in record["reason"]
    assert not (tmp_path / "ran").exists()


def test_a_change_during_the_run_is_named_and_the_pass_is_not_recorded(project: Project, lead: Any) -> None:
    ticket = submit(lead, "echo more >> README.md")["ticket"]
    record = finished(project, ticket)
    assert (record["state"], record["changed_files"]) == ("passed", ["README.md"])
    assert not suitewarden._history(project.paths, record["command"]).get("passes")


@pytest.mark.parametrize("moves", [False, True], ids=["same-tip", "moved"])
def test_a_verification_does_not_run_when_the_integration_branch_moved(project: Project, fake_trello: Any,
                                                                       agents: Agents, lead: Any, tmp_path: Path,
                                                                       moves: bool) -> None:
    from kankan import agentcmds
    other = implementer(project, fake_trello, agents, name="impl-codex-1", agent_type=CODEX)
    command, release = blocker(tmp_path)
    first = submit(lead, command)["ticket"]
    wait_state(project, first, "running")
    repo = project.paths.repo
    tip = gitutil.out(repo, ["rev-parse", "kankan-agents"])
    other.env()
    ctx = agentcmds.context("suite")
    head, tree = suitewarden.worktree_state(ctx.worktree)
    folder, record = suitewarden.create(ctx, "verification", f"touch {tmp_path}/ran", head, tree,
                                        integration=("kankan-agents", tip))
    if moves:
        new = gitutil.out(repo, ["commit-tree", f"{tip}^{{tree}}", "-p", tip, "-m", "moved"])
        gitutil.out(repo, ["update-ref", "refs/heads/kankan-agents", new])
    release()
    final = finished(project, record["id"])
    assert final["state"] == ("not_run" if moves else "passed")
    assert (tmp_path / "ran").exists() is not moves


@pytest.mark.parametrize("how", ["released", "holder"])
def test_a_lost_owner_ends_the_run(project: Project, agents: Agents, lead: Any, tmp_path: Path, monkeypatch: Any,
                                   how: str) -> None:
    patch_runner(monkeypatch, OWNER_CHECK_SECONDS=0.2, OWNER_DEAD_SECONDS=0.5)
    pid_file = tmp_path / "pid"
    ticket = submit(lead, f"sleep 60 & echo $! > {pid_file}; wait")["ticket"]
    pid = pid_of(pid_file)
    wait_state(project, ticket, "running")
    if how == "released":
        from kankan import instances
        instances.release(project, agents.leases.pop())  # nobody holds the instance's lock any more
    else:
        card = read(project, ticket)["card"]
        record = record_of(project, card)
        assert record is not None and project.refs.read(card_ref(card)) is not None
        write_record(project, card, record.evolve(holder=None, assignment=None, session=None, held=None))
    record = finished(project, ticket)
    assert record["state"] == "cancelled" and "no longer works" in record["reason"]
    assert gone(pid)


def test_a_killed_runner_is_settled_as_crashed_with_its_leftovers(project: Project, fake_trello: Any, agents: Agents,
                                                                  lead: Any, tmp_path: Path) -> None:
    """F§11 test 23: the turn is free at once although processes of the suite are still alive."""
    own, unmarked = tmp_path / "own", tmp_path / "unmarked"
    command = (f"setsid sleep 60 & echo $! > {own}; "
               f"env -u {suitewarden.DIR_VAR} sleep 60 & echo $! > {unmarked}; sleep 60")
    ticket = submit(lead, command)["ticket"]
    pids = [pid_of(own), pid_of(unmarked)]
    record = wait_state(project, ticket, "running")
    wait_for(lambda: read(project, ticket)["suite"])
    os.kill(record["runner"]["pid"], signal.SIGKILL)
    wait_for(lambda: not procutil.alive(record["runner"]["pid"], record["runner"]["start"]))
    assert all(procutil.alive(pid, None) for pid in pids)
    folder = suiteturns.TurnFolder(Path(record["turn_folder"]))
    # the kernel drops the locks once the last thread of the killed runner is gone, a moment after it shows as dead
    wait_for(folder.try_turn, 2.0, "the turn free")
    folder.release_turn()
    settled = suitewarden.settle(directory(project, ticket))
    assert settled is not None and settled["state"] == "crashed"
    assert all(gone(pid) for pid in pids)


def test_orphans_of_gone_instances_are_ended(project: Project, lead: Any, tmp_path: Path) -> None:
    command, _ = blocker(tmp_path)
    ticket = submit(lead, command)["ticket"]
    wait_state(project, ticket, "running")
    assert suitewarden.end_orphans(project.paths, [lead.instance], "gone") == []
    assert suitewarden.end_orphans(project.paths, [], "gone") == [lead.instance]
    assert finished(project, ticket)["state"] == "cancelled"


def test_without_a_usable_turn_folder_the_suite_starts_at_once_with_a_warning(project: Project, lead: Any,
                                                                              tmp_path: Path) -> None:
    set_setting(project, suite_turn_folder=str(tmp_path / "missing"))
    data = submit(lead, "echo alone")
    record = finished(project, data["ticket"])
    assert record["state"] == "passed" and not (tmp_path / "missing").exists()
    [warning] = record["warnings"]
    assert "it does not exist" in warning and str(tmp_path / "missing") in warning


def test_a_folder_lost_while_the_ticket_waits_lets_it_run_after_the_limit(project: Project, fake_trello: Any,
                                                                          agents: Agents, lead: Any, tmp_path: Path,
                                                                          monkeypatch: Any) -> None:
    shared = tmp_path / "shared"
    shared.mkdir()
    set_setting(project, suite_turn_folder=str(shared))
    patch_runner(monkeypatch, FOLDER_LOST_SECONDS=1.0)
    other = implementer(project, fake_trello, agents, name="impl-codex-1", agent_type=CODEX)
    command, release = blocker(tmp_path)
    first = submit(lead, command)["ticket"]
    wait_state(project, first, "running")
    second = submit(other, f"touch {tmp_path}/ran")["ticket"]
    shared.rename(tmp_path / "unmounted")
    record = finished(project, second)
    assert record["state"] == "passed" and (tmp_path / "ran").exists()
    assert any("it does not exist" in warning for warning in record["warnings"])
    release()
    assert finished(project, first)["state"] == "passed"


def test_a_second_request_replaces_the_waiting_ticket_and_is_refused_while_running(
        project: Project, fake_trello: Any, agents: Agents, lead: Any, tmp_path: Path) -> None:
    """F§11 test 12."""
    other = implementer(project, fake_trello, agents, name="impl-codex-1", agent_type=CODEX)
    command, release = blocker(tmp_path)
    first = submit(lead, command)["ticket"]
    wait_state(project, first, "running")
    code, envelope = suite(lead, "submit", command="true")
    assert code == 14 and envelope["data"]["ticket"] == first
    waiting = submit(other, "true")["ticket"]
    replacement = submit(other, "echo again")["ticket"]
    record = finished(project, waiting)
    assert record["state"] == "cancelled" and replacement in record["reason"]
    release()
    finished(project, first)
    assert finished(project, replacement)["state"] == "passed"


def test_the_runner_refuses_a_directory_that_is_not_a_waiting_ticket(project: Project, lead: Any,
                                                                     tmp_path: Path, monkeypatch: Any) -> None:
    from kankan.errors import KankanError
    ticket = submit(lead, "true")["ticket"]
    finished(project, ticket)
    monkeypatch.chdir(project.paths.repo)
    for path in (str(directory(project, ticket)), str(tmp_path)):
        with pytest.raises(KankanError):
            suitewarden.run(path)
