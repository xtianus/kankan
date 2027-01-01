"""kankan's verification with the suite warden (suite warden T§9): each row of the table, `--timeout`, a worktree
changed during the run, a moved integration branch, the setting off, and `integrate` without a passing verification."""
from __future__ import annotations

import time
from typing import Any, Iterator

import pytest

from kankan import integrate, messages, suitewarden
from kankan.config import atomic_write_json
from tests import suite_helpers
from tests.agent_helpers import Agents, record_of
from tests.conftest import git
from tests.test_integrate import FAILING, head, integrator, make_project


@pytest.fixture
def go(tmp_path):
    """The file a run waits for: until a test creates it, no run can end before `verify` looks at it."""
    return tmp_path / "go"


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch, go):
    command = f"while [ ! -e '{go}' ]; do sleep 0.05; done; {FAILING}"
    return make_project(git_repo, fake_trello, monkeypatch, suite_warden=True, test_command=command)


@pytest.fixture
def fake(fake_trello):
    return fake_trello


@pytest.fixture
def agents(project, fake, monkeypatch) -> Iterator[Agents]:
    found = Agents(project, fake, monkeypatch)
    with suite_helpers.cleanup(project, found):
        yield found


def card_agent(project, fake, agents, **files: str):
    card, agent = integrator(project, fake, agents, files or {"src/app.py": "print(1)\n"})
    agent.ok("sync")
    return card, agent


def fabricate(project, agent, tested: str, state: str, name: str = "T-abcd", **fields: Any):
    directory = suitewarden.ticket_dir(project.paths, name)
    directory.mkdir(parents=True)
    atomic_write_json(directory / "ticket.json", {
        "id": name, "kind": "verification", "instance": agent.instance, "task_id": str(agent.state().task["id"]),
        "card": agent.state().task["card"], "command": project.settings.get("test_command"), "head": tested,
        "state": state, "used": False,
        "notified": False, "submitted_at": time.time(), "ended_at": time.time(), "exit_code": 0, "seconds": 2,
        "limit": 60, "changed_files": [], "warnings": [], "reason": None, "runner": None, "board": {},
        "stop": None, "wait": None, "estimate": None, **fields})
    return directory


def verifications(agent) -> dict[str, Any]:
    return dict(agent.state().verifications)


def count(project) -> int:
    return len(suitewarden.tickets(project.paths))


def test_first_verify_submits_waits_and_a_later_one_records_the_pass(project, fake, agents, go):
    card, agent = card_agent(project, fake, agents)
    tested = head(agent)
    data = agent.ok("verify", "--tested", tested)
    assert data["waiting"] is True and data["ticket"] and data["until"]
    assert agent.signal() == "waitingtests" and verifications(agent) == {}
    go.touch()
    suite_helpers.finished(project, data["ticket"])
    done = agent.ok("verify", "--tested", tested)
    assert done["ok"] is True and done["skipped"] is False and "waiting" not in done
    assert verifications(agent)[tested]["ok"] and suite_helpers.read(project, data["ticket"])["used"]
    assert count(project) == 1
    # a used ticket counts once: another verify runs the tests again
    go.unlink()
    again = agent.ok("verify", "--tested", tested)
    assert again["waiting"] and again["ticket"] != data["ticket"]


def test_a_run_that_ends_before_the_wait_is_recorded_by_the_same_verify(project, fake, agents, go, monkeypatch):
    """T§9: the run ends between the submission and the wait, so the same `verify` records its result."""
    card, agent = card_agent(project, fake, agents)
    tested = head(agent)
    create = suitewarden.create
    created: list[dict[str, Any]] = []
    ended: list[dict[str, Any]] = []

    def end_before_the_wait(*args: Any, **kwargs: Any):
        directory, record = create(*args, **kwargs)
        created.append(record)
        go.touch()
        ended.append(suite_helpers.finished(project, record["id"]))
        return directory, record  # the open record, so that `verify` still goes through its wait

    monkeypatch.setattr(suitewarden, "create", end_before_the_wait)
    code, envelope = agent.run("verify", "--tested", tested)
    assert suitewarden.is_open(created[0]) and ended[0]["state"] == "passed"
    assert code == 0 and envelope["ok"] is True, envelope
    data = envelope["data"]
    assert data["ok"] is True and data["skipped"] is False and "waiting" not in data
    assert verifications(agent)[tested]["ok"] and suite_helpers.read(project, created[0]["id"])["used"]
    assert count(project) == 1 and agent.signal() != "waitingtests"


def test_open_ticket_renews_the_wait_with_the_given_timeout(project, fake, agents):
    card, agent = card_agent(project, fake, agents)
    tested = head(agent)
    directory = fabricate(project, agent, tested, "waiting", submitted_at=time.time())
    before = time.time()
    data = agent.ok("verify", "--tested", tested, "--timeout", "500")
    assert data["waiting"] and data["ticket"] == "T-abcd" and count(project) == 1
    record = suitewarden.read_ticket(directory)
    assert record is not None and 495 <= record["wait"]["until"] - before <= 505
    suitewarden.change_ticket(directory, lambda r: r.update(state="cancelled") is None)


@pytest.mark.parametrize("bad", ["0", "999999999"])
def test_timeout_out_of_range_is_a_usage_error(project, fake, agents, bad):
    card, agent = card_agent(project, fake, agents)
    code, envelope = agent.run("verify", "--tested", head(agent), "--timeout", bad)
    assert code != 0 and envelope["status"] == "usage_error" and count(project) == 0


@pytest.mark.parametrize("state", ["not_run", "stopped", "cancelled", "crashed"])
def test_ended_without_result_submits_a_new_one(project, fake, agents, state):
    card, agent = card_agent(project, fake, agents)
    tested = head(agent)
    fabricate(project, agent, tested, state)
    data = agent.ok("verify", "--tested", tested)
    assert data["waiting"] and data["ticket"] != "T-abcd" and count(project) == 2


@pytest.mark.parametrize("state,code", [("failed", 3), ("timeout", None)])
def test_failed_or_timed_out_returns_the_card(project, fake, agents, state, code):
    card, agent = card_agent(project, fake, agents)
    tested = head(agent)
    directory = fabricate(project, agent, tested, state, exit_code=code)
    (directory / "output.log").write_text("boom: the last line\n")
    status, envelope = agent.run("verify", "--tested", tested)
    assert status != 0 and envelope["status"] == "needs_action" and envelope["data"]["test_failed"] is True
    assert "boom" in envelope["data"]["output_tail"]
    assert record_of(project, card["id"]).stage == "impl" and agent.signal() == "done"
    assert verifications(agent)[tested]["ok"] is False


@pytest.mark.parametrize("code", integrate.CANNOT_RUN_CODES)
def test_a_command_that_could_not_run_keeps_the_card(project, fake, agents, code):
    """T§9: exit codes 126 and 127 are no test failure; the ticket is used up, so the next `verify` runs again."""
    card, agent = card_agent(project, fake, agents)
    tested = head(agent)
    directory = fabricate(project, agent, tested, "failed", exit_code=code)
    (directory / "output.log").write_text("setsid: failed to execute .venv/bin/python\n")
    status, envelope = agent.run("verify", "--tested", tested)
    assert status == 14 and envelope["status"] == "needs_action" and envelope["data"]["cannot_run"] is True
    assert "test_failed" not in envelope["data"] and "setsid" in envelope["data"]["output_tail"]
    record = record_of(project, card["id"])
    assert record.stage == "integration" and record.test_failures == 0 and record.holder == agent.instance
    assert verifications(agent) == {} and agent.signal() != "done"
    assert agent.run("integrate", "--tested", tested)[1]["status"] == "needs_action"  # an untested tip never merges
    again = agent.ok("verify", "--tested", tested)
    assert again["waiting"] and again["ticket"] != "T-abcd" and count(project) == 2


def test_worktree_changed_during_the_run_is_discarded(project, fake, agents):
    card, agent = card_agent(project, fake, agents)
    tested = head(agent)
    fabricate(project, agent, tested, "passed", changed_files=["src/app.py"])
    code, envelope = agent.run("verify", "--tested", tested)
    assert code != 0 and envelope["status"] == "needs_action" and "src/app.py" in envelope["message"]
    assert verifications(agent) == {}


def test_pass_needs_the_preconditions_again(project, fake, agents):
    card, agent = card_agent(project, fake, agents)
    tested = head(agent)
    fabricate(project, agent, tested, "passed")
    (agent.worktree / "src" / "app.py").write_text("changed\n")
    code, envelope = agent.run("verify", "--tested", tested)
    assert code != 0 and envelope["status"] == "needs_action" and verifications(agent) == {}


def test_a_refusal_after_the_run_keeps_the_pass_for_the_next_verify(project, fake, agents, monkeypatch):
    """T§9: the ticket is used up with its outcome, not by a check that fails before the outcome is recorded."""
    _, agent = card_agent(project, fake, agents)
    tested = head(agent)
    fabricate(project, agent, tested, "passed")
    checks = iter([[], ["changed meanwhile"]])
    with monkeypatch.context() as patch:
        patch.setattr(integrate, "_preconditions", lambda ctx, commit: next(checks))
        assert agent.run("verify", "--tested", tested)[1]["status"] == "needs_action"
    assert verifications(agent) == {}
    assert agent.ok("verify", "--tested", tested)["ok"] is True and count(project) == 1


def test_a_failure_that_left_changes_is_still_a_failure(project, fake, agents):
    """T§9: only a pass is discarded for the files that changed during the run."""
    _, agent = card_agent(project, fake, agents)
    tested = head(agent)
    fabricate(project, agent, tested, "failed", exit_code=1, changed_files=["report.xml"])
    assert agent.run("verify", "--tested", tested)[1]["data"]["test_failed"] is True


def test_integration_branch_moved_asks_for_a_sync(project, fake, agents):
    card, agent = card_agent(project, fake, agents)
    tested = head(agent)
    fabricate(project, agent, tested, "not_run")
    repo = project.paths.repo
    tip = git(repo, "rev-parse", "kankan-agents")
    tree = git(repo, "rev-parse", f"{tip}^{{tree}}")
    git(repo, "update-ref", "refs/heads/kankan-agents", git(repo, "commit-tree", tree, "-p", tip, "-m", "moved"))
    code, envelope = agent.run("verify", "--tested", tested)
    assert code != 0 and envelope["status"] == "needs_action" and "kankan sync" in envelope["message"]
    assert count(project) == 1


def test_integrate_refuses_without_a_passing_verification(project, fake, agents):
    card, agent = card_agent(project, fake, agents)
    tested = head(agent)
    agent.ok("verify", "--tested", tested)
    code, envelope = agent.run("integrate", "--tested", tested)
    assert code != 0 and envelope["status"] == "needs_action"
    assert record_of(project, card["id"]).stage == "integration"


def test_setting_off_runs_as_before(git_repo, fake_trello, monkeypatch):
    project = make_project(git_repo, fake_trello, monkeypatch, suite_warden=False)
    agents = Agents(project, fake_trello, monkeypatch)
    try:
        card, agent = card_agent(project, fake_trello, agents)
        data = agent.ok("verify", "--tested", head(agent))
        assert data["ok"] is True and "waiting" not in data and count(project) == 0
    finally:
        agents.release_all()


def test_verify_waiting_message(project, fake, agents):
    card, agent = card_agent(project, fake, agents)
    code, envelope = agent.run("verify", "--tested", head(agent))
    assert code == 0 and messages.VERIFY_WAITING.split("{")[0] in envelope["message"]
