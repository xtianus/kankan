"""The suite warden end to end (suite warden T§13): the real launcher and the fake agent in a private tmux server
(F§11 tests 1, 7 and 25), and the scenarios no single module shows, with in-process agent commands, real runners and
the launcher with a fake tmux (tests 1, 2, 5, 13, 14, 16, 26, 27 and 30)."""
from __future__ import annotations

import shutil
import time
from pathlib import Path
from typing import Any, Iterator

import pytest

from kankan import checklists, doctor, messages, prefix, suitewait, suitewarden, tune
from kankan.boardreader import LIVE
from kankan.project import Project
from tests import suite_helpers
from tests.agent_helpers import Agents
from tests.helpers import comments_with, write_settings
from tests.journeys import command, diagnostics, initialize
from tests.launcher_fakes import run_steps
from tests.launcher_helpers import agent_inputs, wait_for
from tests.test_suitewait import (enter, fake, finish, launcher, pasted, project, read, stop_items, suite_comments,
                                  ticket)

__all__ = ["fake", "launcher", "project"]  # the launcher fixtures of tests/test_suitewait.py

SUBMIT = "kankan suite submit --json && kankan suite wait --timeout 600 --json"


def blocking_command(tmp_path: Path, name: str = "go") -> tuple[str, Path, Path]:
    """A suite that writes ``started`` and runs until ``flag`` exists: (command, started, flag)."""
    started, flag = tmp_path / f"{name}.started", tmp_path / name
    return f"echo $$ > '{started}'; while [ ! -e '{flag}' ]; do sleep 0.1; done; echo SUITE-OUTPUT", started, flag


def journey(git_repo: Path, fake_trello: Any, monkeypatch: Any, tmux_server: Any, scenarios: Path,
            scripts: dict[str, list[str]], suite_command: str) -> Project:
    project = initialize(git_repo, fake_trello, monkeypatch, tmux_server, scenarios, scripts)
    write_settings(git_repo, {"suite_warden": True, "test_command": suite_command})
    return project


def tickets(project: Project) -> list[dict[str, Any]]:
    return [record for _, record in suitewarden.tickets(project.paths)]


def items_named(fake_trello: Any, card_id: str, name: str) -> list[dict[str, Any]]:
    return [item for checklist in fake_trello.state["checklists"].values() if checklist["idCard"] == card_id
            for item in checklist["checkItems"] if item["name"] == name]


@pytest.mark.tmux
@pytest.mark.slow
def test_an_implementer_waits_for_its_run_and_is_told_the_result(
        git_repo, fake_trello, monkeypatch, agent_path, tmux_server, tmp_path):
    """F§11 tests 1 and 7: the card shows 🧪, the unticked `Stop test suite` item and one comment while the agent
    waits; when the run ends the agent gets the result, the comment says how it ended and the item is gone."""
    scenarios = tmp_path / "scenarios"
    suite_command, started, flag = blocking_command(tmp_path)
    work = f"echo x > feature.txt && git add feature.txt && git commit -qm feature && {SUBMIT}"
    project = journey(git_repo, fake_trello, monkeypatch, tmux_server, scenarios,
                      {"impl-claude-1": [work, "kankan done --json"]}, suite_command)
    card = fake_trello.add_card(project.cfg.lists["impl"], "Run the suite", desc="x")
    command(git_repo, "up", "claude-opus55-medium:1")
    card_id = card["id"]

    def waiting() -> bool:
        return fake_trello.state["cards"][card_id]["name"].startswith(prefix.PREFIXES["waitingtests"]) \
            and bool(items_named(fake_trello, card_id, checklists.STOP_TEST_SUITE)) and started.exists() \
            and bool(comments_with(fake_trello, card_id, "full test run"))

    assert wait_for(waiting, 90), diagnostics(project, scenarios)
    [item] = items_named(fake_trello, card_id, checklists.STOP_TEST_SUITE)
    assert item["state"] == "incomplete"
    [comment] = comments_with(fake_trello, card_id, "full test run")
    assert "waits" in comment and "expected to" in comment
    flag.touch()
    assert wait_for(lambda: fake_trello.card_list(card_id) == project.cfg.lists["review"], 90), \
        diagnostics(project, scenarios)
    assert any("passed" in line for line in agent_inputs(scenarios / "impl-claude-1.log"))
    assert wait_for(lambda: not items_named(fake_trello, card_id, checklists.STOP_TEST_SUITE), 30)
    [comment] = comments_with(fake_trello, card_id, "full test run")
    assert "passed at" in comment
    [record] = tickets(project)
    assert record["state"] == "passed" and record["notified"] is True
    assert "SUITE-OUTPUT" in (suitewarden.ticket_dir(project.paths, record["id"]) / "output.log").read_text()


@pytest.mark.tmux
@pytest.mark.slow
def test_the_user_stops_the_run_from_the_card(
        git_repo, fake_trello, monkeypatch, agent_path, tmux_server, tmp_path):
    """F§11 test 25: a tick of `Stop test suite` ends the suite, the agent is told the user stopped it and does not
    ask again, the item disappears and the comment says so."""
    scenarios = tmp_path / "scenarios"
    suite_command, started, flag = blocking_command(tmp_path)
    project = journey(git_repo, fake_trello, monkeypatch, tmux_server, scenarios,
                      {"impl-claude-1": [SUBMIT, "kankan note 'stopped, going on' --json"]}, suite_command)
    card = fake_trello.add_card(project.cfg.lists["impl"], "Stop the suite", desc="x")
    command(git_repo, "up", "claude-opus55-medium:1")
    card_id = card["id"]
    assert wait_for(lambda: started.exists() and items_named(fake_trello, card_id, checklists.STOP_TEST_SUITE), 90), \
        diagnostics(project, scenarios)
    pid = suite_helpers.pid_of(started)
    [item] = items_named(fake_trello, card_id, checklists.STOP_TEST_SUITE)
    project.trello.set_check_item(card_id, item["id"], True)
    assert wait_for(lambda: comments_with(fake_trello, card_id, "stopped, going on"), 60), \
        diagnostics(project, scenarios)
    assert suite_helpers.gone(pid) and not flag.exists()
    lines = agent_inputs(scenarios / "impl-claude-1.log")
    assert any("The user stopped full test run" in line for line in lines), lines
    assert wait_for(lambda: not items_named(fake_trello, card_id, checklists.STOP_TEST_SUITE), 30)
    [comment] = comments_with(fake_trello, card_id, "full test run")
    assert "stopped by the user" in comment
    [record] = tickets(project)  # never asked for again
    assert record["state"] == "stopped"


@pytest.fixture
def agents_of(monkeypatch: Any) -> Iterator[Any]:
    made: list[tuple[Project, Agents]] = []

    def make(found: Project, fake_trello: Any) -> Agents:
        agents = Agents(found, fake_trello, monkeypatch)
        made.append((found, agents))
        return agents
    yield make
    for found, agents in made:
        with suite_helpers.cleanup(found, agents):
            pass


def interval_command(log: Path, name: str, seconds: float = 0.3) -> str:
    return f"echo '{name} start' >> '{log}'; sleep {seconds}; echo '{name} end' >> '{log}'"


@pytest.mark.parametrize("other_project", [False, True])
def test_two_agents_asking_at_once_run_one_after_the_other(
        git_repo, _git_repo_template, fake_trello, monkeypatch, tmp_path, agents_of, other_project):
    """F§11 tests 1 and 2: with nothing configured both get a ticket at once and the runs execute one after the other,
    in one project and in two projects of the user (one default turn folder)."""
    first = suite_helpers.make_project(git_repo, fake_trello, monkeypatch)
    one = suite_helpers.implementer(first, fake_trello, agents_of(first, fake_trello), name="impl-claude-1")
    log = tmp_path / "order"
    second = first
    if other_project:
        repo = tmp_path / "other" / "proj2"
        shutil.copytree(_git_repo_template, repo, symlinks=True)
        second = suite_helpers.make_project(repo, fake_trello, monkeypatch)
    two = suite_helpers.implementer(second, fake_trello, agents_of(second, fake_trello), name="impl-claude-2")
    hold, release = suite_helpers.blocker(tmp_path)
    a = suite_helpers.submit(one, f"{hold}; {interval_command(log, 'a', 1.5)}")
    b = suite_helpers.submit(two, interval_command(log, "b"))
    assert not a["reused"] and not b["reused"] and b["position"] == 2
    release()  # only now: the first run cannot end before the second agent has asked
    assert suite_helpers.finished(first, a["ticket"])["state"] == "passed"
    assert suite_helpers.finished(second, b["ticket"])["state"] == "passed"
    assert log.read_text().split("\n")[:4] == ["a start", "a end", "b start", "b end"]


def test_a_long_queue_time_leaves_the_whole_time_limit_to_the_run(
        git_repo, fake_trello, monkeypatch, tmp_path, agents_of):
    """F§11 test 16, the runner's half: a ticket waits longer than ``test_timeout``, and its run still passes."""
    found = suite_helpers.make_project(git_repo, fake_trello, monkeypatch, test_timeout=3)
    agents = agents_of(found, fake_trello)
    one = suite_helpers.implementer(found, fake_trello, agents, name="impl-claude-1")
    two = suite_helpers.implementer(found, fake_trello, agents, name="impl-claude-2")
    command_, release = suite_helpers.blocker(tmp_path)
    suite_helpers.set_setting(found, test_timeout=60)
    first = suite_helpers.submit(one, command_)["ticket"]
    suite_helpers.wait_state(found, first, "running")
    suite_helpers.set_setting(found, test_timeout=3)
    second = suite_helpers.submit(two, "sleep 1")["ticket"]
    time.sleep(3.5)
    release()
    assert suite_helpers.finished(found, second)["state"] == "passed"


def test_waiting_longer_than_the_inactivity_time_sets_no_error(project, fake, launcher):
    """F§11 test 16, the launcher's half: a ready screen for minutes while waiting is no inactivity."""
    write_settings(project.main_checkout, {"idle_ready_minutes": 1})
    ticket(project, launcher)
    enter(launcher)
    launcher.tmux.show("ready")
    run_steps(launcher, 200)
    assert launcher.state == "waiting_tests" and launcher.tmux.pastes == []
    assert project.cfg.labels["error"] not in fake.state["cards"][launcher.held_task["card"]]["idLabels"]


def test_a_user_comment_does_not_end_the_wait_and_reaches_the_agent_later(project, fake, launcher):
    """F§11 test 14."""
    directory = ticket(project, launcher)
    enter(launcher)
    card_id = launcher.held_task["card"]
    fake.user_comment(card_id, "one more thought")
    run_steps(launcher, 20)
    assert launcher.state == "waiting_tests" and launcher.tmux.pastes == [] and suitewarden.is_open(read(directory))
    finish(directory)
    assert "one more thought" not in pasted(launcher)
    launcher.tmux.show("ready")
    launcher.handle_signal({"kind": "waiting", "task_id": launcher.held_task["id"]})
    assert "one more thought" in pasted(launcher, 20)


def test_a_ticked_item_of_an_earlier_wait_does_not_stop_a_new_run(project, fake, launcher):
    """F§11 test 27: an item left ticked is replaced by an unticked one."""
    ticket(project, launcher, state="passed", ended_at=time.time(), notified=True)
    card_id = launcher.held_task["card"]
    card = project.board.card(card_id, LIVE)
    assert card is not None
    checklists.ensure_items(project.board, card, checklists.USER_COMMANDS, [(checklists.STOP_TEST_SUITE, True)])
    directory = ticket(project, launcher)
    enter(launcher)
    (item,) = stop_items(project, launcher)
    assert item.state == "incomplete"
    run_steps(launcher, 10)
    assert read(directory)["stop"] is None


def test_the_comment_and_the_queue_carry_a_warning(project, fake, launcher):
    """F§11 test 5: a run that did not wait for its turn says so on the card and in `kankan suite status`."""
    warning = messages.SUITE_WARNING_FOLDER.format(folder="/gone", reason="it does not exist")
    directory = ticket(project, launcher, warnings=[warning])
    enter(launcher)
    [comment] = suite_comments(fake, launcher.held_task["card"])
    assert warning in comment
    record = read(directory)
    assert warning in suitewarden.queue_text(project, suitewarden.queue(project))
    finish(directory)
    suitewait.sync_board(project, directory, waiting=False)
    assert warning in suitewait.comment_text(read(directory)) and record["warnings"]


def test_a_stopped_verification_leaves_the_card_and_its_count(git_repo, fake_trello, monkeypatch, tmp_path, agents_of):
    """F§11 test 26: the user's stop during kankan's verification is neither a pass nor a failure."""
    from tests.test_suite_verify import card_agent, head, record_of
    command_, started, _ = blocking_command(tmp_path)
    found = suite_helpers.make_project(git_repo, fake_trello, monkeypatch, test_command=command_)
    card, agent = card_agent(found, fake_trello, agents_of(found, fake_trello))
    tested = head(agent)
    data = agent.ok("verify", "--tested", tested)
    suite_helpers.pid_of(started)
    suitewarden.request_stop(suite_helpers.directory(found, data["ticket"]), "user", messages.SUITE_STOPPED_BY_USER)
    assert suite_helpers.finished(found, data["ticket"])["state"] == "stopped"
    code, envelope = agent.run("integrate", "--tested", tested)
    assert code != 0 and envelope["status"] == "needs_action"
    record = record_of(found, card["id"])
    assert record.stage == "integration" and record.test_failures == 0 and agent.state().verifications == {}


def test_a_local_turn_folder_applies_to_its_clone_only(
        git_repo, _git_repo_template, fake_trello, monkeypatch, tmp_path, agents_of):
    """F§11 test 30: ``config.local.properties`` names the folder of one clone; a project with the default folder does
    not take turns with it, and `kankan doctor` names the local file."""
    shared = tmp_path / "shared"
    shared.mkdir()
    first = suite_helpers.make_project(git_repo, fake_trello, monkeypatch)
    write_settings(git_repo, {"suite_turn_folder": str(shared)})
    assert str(shared) in (git_repo / tune.TUNE_DIR / tune.LOCAL_FILE).read_text()
    assert str(shared) not in (git_repo / tune.TUNE_DIR / tune.COMMITTED_FILE).read_text()
    checks = doctor.check_suite_warden(first, False)
    assert f"`{shared}` (set in `kankan.tune/{tune.LOCAL_FILE}`)" in checks[0].detail
    repo = tmp_path / "other" / "proj2"
    shutil.copytree(_git_repo_template, repo, symlinks=True)
    second = suite_helpers.make_project(repo, fake_trello, monkeypatch)
    one = suite_helpers.implementer(first, fake_trello, agents_of(first, fake_trello), name="impl-claude-1")
    two = suite_helpers.implementer(second, fake_trello, agents_of(second, fake_trello), name="impl-claude-2")
    command_, release = suite_helpers.blocker(tmp_path)
    held = suite_helpers.submit(one, command_)["ticket"]
    suite_helpers.wait_state(first, held, "running")
    assert suite_helpers.read(first, held)["turn_folder"] == str(shared)
    free = suite_helpers.submit(two, "true")["ticket"]
    assert suite_helpers.finished(second, free)["state"] == "passed"  # while the first still runs
    release()
    suite_helpers.finished(first, held)


@pytest.mark.parametrize("phase,end,maximum,expected", [
    ("impl", 720, 2, 1), ("impl", 180, 2, 0), ("impl", 720, 1, 0)])
def test_another_card_starts_only_beside_a_long_wait(git_repo, fake_trello, monkeypatch, phase, end, maximum, expected):
    """F§11 test 13: a run expected in 12 minutes lets a second instance of the type start within the maximum; 3 minutes
    or a full maximum start none (the integration phase: tests/test_suitewait.py)."""
    from kankan import boardsettings, dispatcher
    from kankan.config import save_config
    from tests.helpers import bind_project
    from tests.launcher_fakes import make_launcher, release
    from tests.test_launcher_resume import CLAUDE, reserve
    found = bind_project(git_repo, fake_trello, monkeypatch, normalization=False, suite_warden=True)
    found.cfg.agents = {"phases": {name: [{"type": CLAUDE, "max": maximum}]
                                   for name in ("analysis", "impl", "review", "integration")}}
    save_config(found.paths, found.cfg)
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "ok")
    card = fake_trello.add_card(found.cfg.lists[phase], "Held")
    fake_trello.add_card(found.cfg.lists[phase], "Queued")
    name = f"{phase}-claude-1"
    held = make_launcher(found, name)
    try:
        reserve(found, card, name, "a" * 16)
        run_steps(held, 4)
        ticket(found, held, estimate={"at": time.time(), "position": 1, "wait_seconds": 0, "end_seconds": end})
        held.update(lambda state: setattr(state, "state", "waitingtests"))
        started: list[str] = []

        def start(project_: Project, instance: str) -> bool:
            started.append(instance)
            return True
        dispatcher.cycle(found, start=start)
        assert len(started) == expected, started
    finally:
        release(found, held)


def test_turning_the_suite_warden_on_applies_to_the_next_run(git_repo, fake_trello, monkeypatch, agents_of):
    """F§11 test 29: after the user turns it on, the same agent's next full run takes a ticket, without a restart."""
    found = suite_helpers.make_project(git_repo, fake_trello, monkeypatch, suite_warden=False)
    agent = suite_helpers.implementer(found, fake_trello, agents_of(found, fake_trello))
    code, envelope = suite_helpers.suite(agent, "submit", command="true")
    assert code != 0 and envelope["status"] == "needs_action" and tickets(found) == []
    suite_helpers.set_setting(found, suite_warden=True)
    ticket_id = suite_helpers.submit(agent, "true")["ticket"]
    assert suite_helpers.finished(found, ticket_id)["state"] == "passed"
