"""The login pause and harness prompts with real launchers, fake agents and a fake board (agentlogin F§11)."""

import json

import pytest

from kankan import auditlog, login, messages
from kankan.config import save_config
from tests.helpers import bind_project
from tests.launcher_helpers import agent_events, launcher_state, proc_info, seat_session, start_agent, wait_for

pytestmark = [pytest.mark.tmux, pytest.mark.slow]

FAST = dict(poll_seconds=1, write_quiet_seconds=0, idle_ready_minutes=0.2, qa_poll_seconds=1, harness_ready_seconds=1,
            ready_settle_seconds=1)
COMMIT_AND_DONE = "echo x > f.txt && git add f.txt && git commit -qm work && kankan done --json"


@pytest.fixture
def chain(git_repo, fake_trello, monkeypatch, agent_path, tmux_server, tmp_path):
    monkeypatch.setenv("KANKAN_LOGIN_POLL_SECONDS", "1")
    project = bind_project(git_repo, fake_trello, monkeypatch, **FAST)
    project.cfg.settings_list = fake_trello.add_list(project.fake_board["id"], "kankan")["id"]
    save_config(project.paths, project.cfg)
    check = tmp_path / "login-check"
    check.write_text(f'#!/bin/sh\nexit "$(cat "{tmp_path}/check-result" 2>/dev/null || echo 1)"\n')
    check.chmod(0o755)
    (project.paths.kankan_dir / "agents.json").write_text(json.dumps({"claude": {"login_check": [str(check)]}}))
    return project, fake_trello, tmux_server, tmp_path


def names(fake, card_id):
    return [fake.state["labels"][l]["name"] for l in fake.state["cards"][card_id]["idLabels"] if l in fake.state["labels"]]


def login_cards(fake, project):
    return [c for c in fake.state["cards"].values() if c["idList"] == project.cfg.settings_list and c["name"] == "Login"]


def rewrite_scenario(tmp_path, log, scenario):
    """The scenario file of the agent writing ``log`` (a restarted fake agent reads it again from step 0)."""
    for path in tmp_path.glob("scenario-*.json"):
        data = json.loads(path.read_text())
        if data.get("log") == str(log):
            path.write_text(json.dumps(dict(scenario, log=str(log))))
            return
    raise AssertionError("scenario not found")


def stopped(pid):
    with open(f"/proc/{pid}/stat") as handle:
        return handle.read().rsplit(")", 1)[1].split()[0] == "T"


def test_logged_out_agent_pauses_everything_and_resumes_after_the_login(chain):
    project, fake, tmux, tmp_path = chain
    first = fake.add_card(project.cfg.backlog, "first")
    _, claude_log = start_agent(tmux, project, tmp_path=tmp_path, scenario={"steps": [{"screen": "working", "sleep": 0.5,
                                                                    "final_screen": "logged_out"}]})
    assert wait_for(lambda: login.paused(project.paths) == ["claude"], timeout=40)
    assert wait_for(lambda: launcher_state(project, "claude-1") == "logged_out", timeout=10)
    assert wait_for(lambda: login_cards(fake, project), timeout=20)
    card = login_cards(fake, project)[0]
    assert "Agents paused: claude is logged out" in card["desc"] and "Tasks waiting:" in card["desc"]
    assert "Error" not in names(fake, first["id"])
    assert not any("logged out" in text for text in fake.card_comments(first["id"]))
    # a seat of another type takes no card during the pause, and keeps its own task frozen
    second = fake.add_card(project.cfg.backlog, "second")
    _, codex_log = start_agent(tmux, project, agent_type="codex", tmp_path=tmp_path, scenario={"steps": [{"shell": COMMIT_AND_DONE}]})
    assert wait_for(lambda: launcher_state(project, "codex-1") == "idle", timeout=40)
    assert not wait_for(lambda: fake.card_list(second["id"]) != project.cfg.backlog, timeout=4)
    # the login comes back: the claude agent restarts and gets the prompt again; the codex seat claims again
    rewrite_scenario(tmp_path, claude_log, {"steps": [{"shell": COMMIT_AND_DONE}]})
    (tmp_path / "check-result").write_text("0")
    implemented = {seat: project.reload_config().seats[seat].implemented for seat in ("claude-1", "codex-1")}
    assert wait_for(lambda: fake.card_list(first["id"]) == implemented["claude-1"], timeout=60)
    assert wait_for(lambda: fake.card_list(second["id"]) == implemented["codex-1"], timeout=60)
    assert login.paused(project.paths) == []
    assert wait_for(lambda: fake.state["cards"][card["id"]]["closed"], timeout=20)
    starts = [e for e in agent_events(claude_log) if e["event"] == "start"]
    prompts = [e for e in agent_events(claude_log) if e["event"] == "input" and e["line"] == messages.PROMPT]
    assert len(starts) == 2 and len(prompts) == 2  # restarted once, the prompt sent again once
    texts = [t for c in login_cards(fake, project) for t in fake.card_comments(c["id"])]
    assert any(t.startswith(messages.LOGIN_RESUMED) for t in texts)
    assert "Error" not in names(fake, first["id"])


def test_held_task_of_another_type_is_frozen_until_the_login(chain):
    project, fake, tmux, tmp_path = chain
    work = fake.add_card(project.cfg.backlog, "work")
    _, codex_log = start_agent(tmux, project, agent_type="codex", tmp_path=tmp_path,
                               scenario={"steps": [{"shell": "sleep 4 && " + COMMIT_AND_DONE, "sleep": 0.2}]})
    assert wait_for(lambda: launcher_state(project, "codex-1") == "working", timeout=40)
    login.mark_out(project, "claude", "claude-1", None)  # a claude agent found logged out elsewhere
    pid = proc_info(project, "codex-1")["agent"]["pid"]
    assert wait_for(lambda: stopped(pid), timeout=10)
    assert not wait_for(lambda: fake.card_list(work["id"]) != project.reload_config().seats["codex-1"].in_progress,
                        timeout=6)
    (tmp_path / "check-result").write_text("0")
    assert wait_for(lambda: fake.card_list(work["id"]) == project.reload_config().seats["codex-1"].implemented, timeout=40)
    assert "Error" not in names(fake, work["id"])
    starts = [e for e in agent_events(codex_log) if e["event"] == "start"]
    assert len(starts) == 1  # another type is thawed, not restarted


def test_agent_that_starts_logged_out_waits_for_the_login(chain):
    project, fake, tmux, tmp_path = chain
    (project.paths.kankan_dir / "agents.json").write_text(json.dumps({"claude": {
        "login_check": json.loads((project.paths.kankan_dir / "agents.json").read_text())["claude"]["login_check"],
        "start_timeout_seconds": 3}}))
    _, log = start_agent(tmux, project, tmp_path=tmp_path, scenario={"start_screen": "logged_out"})
    assert wait_for(lambda: login.paused(project.paths) == ["claude"], timeout=40)
    assert not wait_for(lambda: launcher_state(project, "claude-1") != "starting", timeout=6)  # no failed start
    rewrite_scenario(tmp_path, log, {})
    (tmp_path / "check-result").write_text("0")
    assert wait_for(lambda: launcher_state(project, "claude-1") == "idle", timeout=40)


def test_harness_prompt_then_stop_is_a_question(chain):
    project, fake, tmux, tmp_path = chain
    card = fake.add_card(project.cfg.backlog, "c")
    _, log = start_agent(tmux, project, tmp_path=tmp_path, scenario={"steps": [
        {"screen": "harness", "sleep": 0, "wait_input": True, "final_screen": "blocked"},
        {"shell": COMMIT_AND_DONE}]})
    assert wait_for(lambda: any(e["event"] == "harness_prompt" for e in auditlog.read(project.paths)), timeout=40)
    tmux.send_keys(tmux.pane_of_session(seat_session(project, "claude-1")), ["Enter"])
    assert wait_for(lambda: "Question" in names(fake, card["id"]), timeout=40)
    assert wait_for(lambda: any("blocked an operation" in t and "Dangerous rm operation on '*'" in t
                                for t in fake.card_comments(card["id"])), timeout=10)  # posted after the label
    assert "Error" not in names(fake, card["id"])
    assert wait_for(lambda: launcher_state(project, "claude-1") == "waiting_human", timeout=10)
    fake.user_comment(card["id"], "yes, go on without rm")
    assert wait_for(lambda: any(e["event"] == "input" and "go on without rm" in e["line"] for e in agent_events(log)),
                    timeout=30)
    assert wait_for(lambda: "Question" not in names(fake, card["id"]), timeout=10)
    assert wait_for(lambda: fake.card_list(card["id"]) == project.reload_config().seats["claude-1"].implemented,
                    timeout=40)


def test_no_conversation_opens_during_the_pause(chain, monkeypatch):
    from tests.helpers import add_qa_list, add_questions_seed
    project, fake, tmux, tmp_path = chain
    add_questions_seed()
    qa_list = add_qa_list(project, fake)
    login.mark_out(project, "claude", "claude-1", None)
    question = fake.add_card(qa_list, "how", desc="how does it work?")
    from tests.launcher_helpers import start_qa_agent
    scenario = {"steps": [{"shell": "kankan answer --turn {turn} --file {file}", "text": "It works like this."}]}
    scenarios = tmp_path / "scenarios"  # the router, or a member the pool opens while the router restarts
    scenarios.mkdir()
    for seat in ("claude-qa", "claude-qa2", "claude-qa3"):
        (scenarios / f"{seat}.json").write_text(json.dumps(scenario))
    monkeypatch.setenv("FAKE_AGENT_SCENARIO_DIR", str(scenarios))
    start_qa_agent(tmux, project, scenario=scenario, tmp_path=tmp_path)
    assert wait_for(lambda: launcher_state(project, "claude-qa") == "idle", timeout=40)
    assert not wait_for(lambda: any("It works like this." in t for t in fake.card_comments(question["id"])), timeout=6)
    (tmp_path / "check-result").write_text("0")
    assert wait_for(lambda: any("It works like this." in t for t in fake.card_comments(question["id"])), timeout=60)


def test_login_words_with_a_passing_check_are_no_logout(chain):
    """F§11 test 11: the other rules apply (here: the stop without a signal)."""
    project, fake, tmux, tmp_path = chain
    (tmp_path / "check-result").write_text("0")
    card = fake.add_card(project.cfg.backlog, "c")
    start_agent(tmux, project, tmp_path=tmp_path, scenario={"steps": [
        {"screen": "working", "sleep": 0.5, "final_screen": "logged_out"}]})
    assert wait_for(lambda: "Error" in names(fake, card["id"]), timeout=60)
    assert wait_for(lambda: any(t.startswith(messages.NO_SIGNAL) for t in fake.card_comments(card["id"])), timeout=10)
    assert login.paused(project.paths) == [] and not login_cards(fake, project)
    assert any(e["event"] == "login_pattern_unconfirmed" for e in map(json.loads, project.paths.kankan_dir.joinpath(
        "log.jsonl").read_text().splitlines()))


def test_stop_of_an_idle_seat_during_the_pause(chain):
    from kankan.seatstate import update_state
    project, fake, tmux, tmp_path = chain
    start_agent(tmux, project, agent_type="codex", tmp_path=tmp_path)
    assert wait_for(lambda: launcher_state(project, "codex-1") == "idle", timeout=40)
    login.mark_out(project, "claude", "claude-1", None)
    update_state(project.paths, "codex-1", lambda state: setattr(state, "stop_requested", True))
    assert wait_for(lambda: launcher_state(project, "codex-1") == "stopped", timeout=20)


def test_harness_prompt_then_done_leaves_the_card_alone(chain):
    """F§11 test 14: the agent goes on after the prompt and signals: nothing on the card."""
    project, fake, tmux, tmp_path = chain
    card = fake.add_card(project.cfg.backlog, "c")
    start_agent(tmux, project, tmp_path=tmp_path, scenario={"steps": [
        {"screen": "harness", "sleep": 1, "shell": "sleep 3 && " + COMMIT_AND_DONE}]})
    assert wait_for(lambda: fake.card_list(card["id"]) == project.reload_config().seats["claude-1"].implemented,
                    timeout=40)
    assert "Question" not in names(fake, card["id"])
    assert not any("blocked an operation" in t for t in fake.card_comments(card["id"]))
    def events():
        log = project.paths.kankan_dir.joinpath("log.jsonl").read_text().splitlines()
        return [json.loads(line)["event"] for line in log]
    assert wait_for(lambda: "harness_prompt_passed" in events(), timeout=20)
    assert "harness_prompt" in events() and "harness_question" not in events()
