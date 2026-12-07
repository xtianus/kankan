"""A logged-out harness with a real instance, a fake agent and a fake board (agents technical §8; the version 0.2
port of ``tests/test_login_e2e.py``): the instance becomes ``logged_out`` (stalled) keeping its card, the `Login`
card is created by the launcher elected coordinator while no dispatcher runs, and after the login the task's prompt
is sent again."""
import json

import pytest

from kankan.refstore import card_ref
from kankan.v2 import boardsettings, dispatcher, instancestate, login
from kankan.v2.config import save_config
from kankan.v2.tune import TUNE_DIR
from tests.launcher_helpers import wait_for
from tests.v2.helpers import bind_project_v2

pytestmark = [pytest.mark.tmux, pytest.mark.slow]

CLAUDE = "claude-opus55-medium"
PROMPT = "Run the current kankan task (kankan-implementation skill)."


@pytest.fixture
def chain(git_repo, fake_trello, monkeypatch, agent_path, tmux_server, tmp_path):
    monkeypatch.setenv("KANKAN_LOGIN_POLL_SECONDS", "1")
    monkeypatch.setenv("KANKAN_SCREEN_POLL", "0.2")
    project = bind_project_v2(git_repo, fake_trello, monkeypatch, normalization=False, ready_settle_seconds=1,
                              wait_poll_seconds=5, poll_seconds=5)
    project.cfg.agents = {"phases": {phase: [{"type": CLAUDE, "max": 1}]
                                     for phase in ("analysis", "impl", "review", "integration")}}
    save_config(project.paths, project.cfg)
    check = tmp_path / "login-check"
    check.write_text(f'#!/bin/sh\nexit "$(cat "{tmp_path}/check-result" 2>/dev/null || echo 1)"\n')
    check.chmod(0o755)
    (project.main_checkout / TUNE_DIR / "agents.json").write_text(json.dumps({"claude": {"login_check": [str(check)]}}))
    scenarios = tmp_path / "scenarios"
    scenarios.mkdir()
    monkeypatch.setenv("FAKE_AGENT_SCENARIO_DIR", str(scenarios))
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "ok")
    return project, fake_trello, tmux_server, tmp_path, scenarios


def login_cards(fake, project):
    return [c for c in fake.state["cards"].values()
            if c["idList"] == project.cfg.lists["kankan"] and c["name"] == "Login" and not c.get("closed")]


def test_logged_out_instance_keeps_its_card_and_resumes_after_the_login(chain):
    project, fake, tmux, tmp_path, scenarios = chain
    log = tmp_path / "agent.log"
    scenario = scenarios / "impl-claude-1.json"
    scenario.write_text(json.dumps({"log": str(log), "steps": [{"screen": "working", "sleep": 0.5,
                                                                 "final_screen": "logged_out"}]}))
    card = fake.add_card(project.cfg.lists["impl"], "First")
    dispatcher.cycle(project, start=lambda project, name: dispatcher.start_instance(project, name, tmux))
    assert wait_for(lambda: login.out(project.paths) == ["claude"], timeout=60)
    assert wait_for(lambda: instancestate.load_state(project.paths, "impl-claude-1").launcher_state == "logged_out",
                    timeout=20)
    assert instancestate.load_state(project.paths, "impl-claude-1").state == "stalled"
    assert project.refs.read(card_ref(card["id"])).meta["holder"] == "impl-claude-1"  # the card is kept
    assert wait_for(lambda: login_cards(fake, project), timeout=30)
    assert "Error" not in [fake.state["labels"][l]["name"] for l in fake.state["cards"][card["id"]]["idLabels"]]
    # the login comes back: the instance's task gets its prompt again
    scenario.write_text(json.dumps({"log": str(log), "steps": [{"screen": "working", "sleep": 0.5}]}))
    (tmp_path / "check-result").write_text("0")
    assert wait_for(lambda: login.out(project.paths) == [], timeout=60)
    assert wait_for(lambda: log.read_text().count(PROMPT) >= 2, timeout=60)
    assert wait_for(lambda: instancestate.load_state(project.paths, "impl-claude-1").state != "stalled", timeout=20)


def test_agent_that_starts_logged_out_waits_for_the_login(chain):
    """The port of v1's test of the same name (agents T§8): an agent showing the sign-in screen at its start makes the
    instance ``logged_out`` (stalled) without a failed start after its startup deadline; after the login the agent is
    restarted, becomes ready and activates the card it was given, whose prompt it receives once."""
    project, fake, tmux, tmp_path, scenarios = chain
    agents = project.main_checkout / TUNE_DIR / "agents.json"
    overrides = json.loads(agents.read_text())
    overrides["claude"]["start_timeout_seconds"] = 3
    agents.write_text(json.dumps(overrides))
    log = tmp_path / "agent.log"
    scenario = scenarios / "impl-claude-1.json"
    scenario.write_text(json.dumps({"log": str(log), "start_screen": "logged_out", "steps": [
        {"screen": "working", "sleep": 0.5}]}))
    card = fake.add_card(project.cfg.lists["impl"], "First")
    dispatcher.cycle(project, start=lambda project, name: dispatcher.start_instance(project, name, tmux))
    assert wait_for(lambda: login.out(project.paths) == ["claude"], timeout=60)
    assert wait_for(lambda: instancestate.load_state(project.paths, "impl-claude-1").launcher_state == "logged_out",
                    timeout=20)
    assert not wait_for(lambda: instancestate.load_state(project.paths, "impl-claude-1").launcher_state
                        != "logged_out", timeout=6)  # no failed start past the 3-second deadline
    assert "Error" not in [fake.state["labels"][l]["name"] for l in fake.state["cards"][card["id"]]["idLabels"]]
    assert not log.exists() or PROMPT not in log.read_text()
    scenario.write_text(json.dumps({"log": str(log), "steps": [{"screen": "working", "sleep": 0.5}]}))
    (tmp_path / "check-result").write_text("0")
    assert wait_for(lambda: login.out(project.paths) == [], timeout=60)
    assert wait_for(lambda: log.exists() and PROMPT in log.read_text(), timeout=60)
    assert project.refs.read(card_ref(card["id"])).meta["held"] == "active"
    assert log.read_text().count(PROMPT) == 1
