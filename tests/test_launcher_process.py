"""The launcher as a process (agents technical §5.1, §6.5): its exit codes and alerts, the supervisor's restarts and
give-up with A3 (AF§12 test 17; OF§10 test 14), and one real instance in tmux started by the dispatcher, activating
its assignment found by the record scan and delivering the prompt to a fake agent (review focus 1)."""
import json
import os
import time
from types import SimpleNamespace

import pytest

from kankan.refstore import card_ref
from kankan import alerts, boardsettings, dispatcher, instances, instancestate, launcher, supervisor
from kankan.cards import Record
from kankan.config import save_config
from kankan.tune import TUNE_DIR
from tests.launcher_helpers import agent_inputs, wait_for
from tests.helpers import bind_project, write_settings

CLAUDE = "claude-opus55-medium"
CODEX = "codex-gpt61sol-high"
PROMPT = "Run the current kankan task (kankan-implementation skill)."


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=False, ready_settle_seconds=1,
                              wait_poll_seconds=5, poll_seconds=5)
    project.cfg.agents = {"phases": {phase: [{"type": CLAUDE, "max": 2}]
                                     for phase in ("analysis", "impl", "review", "integration")}}
    save_config(project.paths, project.cfg)
    return project


@pytest.fixture
def posted(monkeypatch):
    found = []
    monkeypatch.setattr(alerts, "post", lambda project, kind, text, instance=None: found.append((kind, instance))
                        or True)
    return found


def test_launcher_exits_fatal_with_a1_on_configuration_errors(project, fake_trello, posted, monkeypatch):
    """An instance that is not registered, or a board of another version, stops the launcher with ``FATAL_EXIT``
    (the supervisor does not restart it) and alert A1."""
    monkeypatch.setattr(launcher.signal, "signal", lambda *args: None)
    monkeypatch.setattr(launcher.procutil, "set_child_subreaper", lambda: None)
    assert launcher.main("impl-claude-9", cwd=str(project.paths.repo)) == launcher.FATAL_EXIT
    assert posted == [("launcher_stopped", "impl-claude-9")]
    board = fake_trello.state["boards"][project.cfg.board_id]
    board["desc"] = board["desc"].replace("board-version: 2", "board-version: 3")
    assert "board-version: 3" in board["desc"]
    instances.create(project, "impl-claude-1", CLAUDE)
    assert launcher.main("impl-claude-1", cwd=str(project.paths.repo)) == launcher.FATAL_EXIT
    assert posted[-1] == ("launcher_stopped", "impl-claude-1")
    assert instances.read_proc(project, "impl-claude-1") is None  # stopped before occupying its lease


def test_supervisor_restarts_then_gives_up_with_a3(project, posted, monkeypatch):
    """A launcher failing with a code other than 0 and ``FATAL_EXIT`` is restarted; the sixth failure within ten
    minutes gives up: ``gave_up`` in the process record (the other fields kept) and alert A3 naming the instance."""
    instances.create(project, "impl-claude-1", CLAUDE)
    instances.write_proc(project, "impl-claude-1", supervisor=os.getpid())
    started = []

    class Child:
        def wait(self):
            return 2

    class GaveUp(Exception):
        pass

    def sleep(seconds):
        if seconds >= 3600:
            raise GaveUp

    def popen(argv, **kwargs):
        started.append(argv)
        return Child()
    monkeypatch.setattr(supervisor, "subprocess", SimpleNamespace(Popen=popen))
    monkeypatch.setattr(supervisor, "time", SimpleNamespace(sleep=sleep, monotonic=time.monotonic))
    monkeypatch.setattr(supervisor, "_ignore_job_signals", lambda: None)
    with pytest.raises(GaveUp):
        supervisor.run(str(project.paths.repo), "impl-claude-1")
    assert len(started) == supervisor.MAX_RESTARTS + 1
    assert all(argv[-2:] == ["launcher", "--instance=impl-claude-1"] for argv in started)
    record = instances.read_proc(project, "impl-claude-1")
    assert record["gave_up"] is True and record["supervisor"]["pid"] == os.getpid()
    assert posted == [("instance_given_up", "impl-claude-1")]


def test_supervisor_lets_rapid_startup_failures_reach_the_threshold(project, posted, monkeypatch):
    name = "impl-claude-1"
    cwd = str(project.paths.repo)
    write_settings(project.main_checkout, {"start_failure_threshold": 7})
    instances.create(project, name, CLAUDE)
    monkeypatch.setattr(launcher.signal, "signal", lambda *args: None)
    monkeypatch.setattr(launcher.Launcher, "run", lambda self: self.failed_start("the agent exited before it was ready"))

    class GaveUp(Exception):
        pass

    def sleep(seconds):
        if seconds == 3600:
            raise GaveUp

    def popen(*args, **kwargs):
        return SimpleNamespace(wait=lambda: launcher.main(name, cwd))

    monkeypatch.setattr(supervisor, "subprocess", SimpleNamespace(Popen=popen))
    monkeypatch.setattr(supervisor, "time", SimpleNamespace(sleep=sleep, monotonic=lambda: 0))
    with pytest.raises(GaveUp):
        supervisor.run(cwd, name)
    assert instancestate.load_state(project.paths, name).start_failures["count"] == 7
    assert posted == [("launcher_failed", name)] * 7 + [("instance_given_up", name)]
    assert instances.read_proc(project, name)["gave_up"] is True


@pytest.mark.tmux
@pytest.mark.slow
def test_dispatcher_starts_an_instance_that_activates_and_delivers(project, fake_trello, tmux_server, agent_path,
                                                                     tmp_path, monkeypatch):
    """Review focus 1 with real processes: the dispatcher's cycle reserves the card for a new instance and starts its
    session (no hint); the launcher occupies the lease, renames the session, starts the fake agent, finds the
    assignment by its record scan, activates it once and delivers the prompt; the status line records the cache."""
    monkeypatch.setenv("KANKAN_SCREEN_POLL", "0.2")
    scenarios = tmp_path / "scenarios"
    scenarios.mkdir()
    log = tmp_path / "agent.log"
    (scenarios / "impl-claude-1.json").write_text(json.dumps({"log": str(log), "steps": [
        {"screen": "working", "sleep": 1}]}))
    tmux_server.run(["start-server"], check=False)
    monkeypatch.setenv("FAKE_AGENT_SCENARIO_DIR", str(scenarios))
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "ok")
    card = fake_trello.add_card(project.cfg.lists["impl"], "Real task")
    dispatcher.cycle(project, start=lambda project, name: dispatcher.start_instance(project, name, tmux_server))
    record = Record.from_blob(project.refs.read(card_ref(card["id"])).meta)
    assert record.holder == "impl-claude-1" and record.held == "assigned"

    def active():
        value = project.refs.read(card_ref(card["id"]))
        return value is not None and value.meta.get("held") == "active"
    assert wait_for(active, timeout=60)
    assert wait_for(lambda: log.exists() and "Run the current kankan task (kankan-implementation skill)."
                    in log.read_text(), timeout=60)
    assert wait_for(lambda: instancestate.load_state(project.paths, "impl-claude-1").state == "working", timeout=30)
    claims = [c for c in fake_trello.card_comments(card["id"]) if "impl-claude-1 started implementing" in c]
    assert len(claims) == 1
    proc = instances.read_proc(project, "impl-claude-1")
    assert proc["identity"]["code"] and proc["tmux_session"]
    assert wait_for(lambda: (project.paths.kankan_dir / "instances" / "impl-claude-1.cache.json").exists(),
                    timeout=30)


@pytest.mark.tmux
@pytest.mark.slow
def test_codex_status_channel_gates_the_first_write_and_confirms_the_prompt(project, fake_trello, tmux_server,
                                                                           agent_path, tmp_path, monkeypatch):
    """Agents T§5.5 with Codex's status channel (OSC 7501) on: through a splash that discards input, the first write
    waits for a ready statement held for ``settle_seconds`` (the start's status period closes ``ready``), the prompt
    is confirmed by the channel's busy statement (its period closes ``confirmed``), the channel is never declared
    silent, and the fresh agent receives the prompt alone and once (AF§12 test 15)."""
    monkeypatch.setenv("KANKAN_SCREEN_POLL", "0.2")
    project.cfg.agents = {"phases": {phase: [{"type": CODEX, "max": 1}]
                                     for phase in ("analysis", "impl", "review", "integration")}}
    save_config(project.paths, project.cfg)
    (project.main_checkout / TUNE_DIR / "agents.json").write_text(json.dumps({"codex": {"status": {
        "settle_seconds": 0.4, "silent_seconds": 0.8, "confirm_seconds": 3}}}))
    scenarios = tmp_path / "scenarios"
    scenarios.mkdir()
    log = tmp_path / "agent.log"
    (scenarios / "impl-codex-1.json").write_text(json.dumps({"log": str(log), "status": True, "splash": 2,
                                                             "steps": [{"screen": "working", "sleep": 1}]}))
    tmux_server.run(["start-server"], check=False)
    monkeypatch.setenv("FAKE_AGENT_SCENARIO_DIR", str(scenarios))
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "ok")
    card = fake_trello.add_card(project.cfg.lists["impl"], "Codex task")
    dispatcher.cycle(project, start=lambda project, name: dispatcher.start_instance(project, name, tmux_server))
    assert Record.from_blob(project.refs.read(card_ref(card["id"])).meta).holder == "impl-codex-1"

    def events(name):
        lines = (project.paths.kankan_dir / "log.jsonl").read_text().splitlines()
        return [entry for entry in map(json.loads, lines)
                if entry.get("event") == name and entry.get("instance") == "impl-codex-1"]
    assert wait_for(lambda: log.exists() and PROMPT in log.read_text(), timeout=60)
    assert wait_for(lambda: any(e.get("reason") == "confirmed" for e in events("status_period_closed")), timeout=30)
    reasons = [e.get("reason") for e in events("status_period_closed")]
    assert reasons.index("ready") < reasons.index("confirmed")
    assert [e.get("reason") for e in events("status_period_opened")][:2] == ["start", "confirmation"]
    assert events("status_channel_silent") == [] and events("write_unconfirmed") == []
    assert agent_inputs(log) == [PROMPT]
    assert wait_for(lambda: instancestate.load_state(project.paths, "impl-codex-1").state == "working", timeout=30)
