"""The launcher's part of a graceful stop (agents technical §7.3 step 7, §7.6): an idle or waiting instance exits at
once keeping its card, first asking its agent to exit with the adapter's ``exit_command`` on a ready screen and
waiting up to ``exit_timeout_seconds`` for it, then ending it as before; a working one finishes its task first."""
from types import SimpleNamespace

import pytest

from kankan.refstore import card_ref
from kankan import boardsettings, instancestate
from kankan.cards import Record
from kankan.config import save_config
from tests.helpers import bind_project
from tests.launcher_fakes import make_launcher, release, run_steps

CLAUDE = "claude-opus55-medium"


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch, virtual_time):
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=False, ready_settle_seconds=2,
                              write_quiet_seconds=20, wait_poll_seconds=5, poll_seconds=5, idle_ready_minutes=1)
    project.cfg.agents = {"phases": {phase: [{"type": CLAUDE, "max": 2}]
                                     for phase in ("analysis", "impl", "review", "integration")}}
    save_config(project.paths, project.cfg)
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "ok")
    return project


@pytest.fixture
def launcher(project):
    made = make_launcher(project, "impl-claude-1")
    yield made
    release(project, made)


class Agent:
    """The agent process as the launcher sees it: running until it exits."""

    def __init__(self):
        self.code = None
        self.pid = 0

    def poll(self):
        return self.code


def request_stop(project, instance):
    instancestate.update_state(project.paths, instance, lambda state: setattr(state, "stop_requested", True))


def exits_on(launcher, agent, command="/exit"):
    def react(text):
        if text == command:
            agent.code = 0
    launcher.tmux.on_paste = react


def test_idle_stop_sends_the_exit_command_and_ends_when_the_agent_exits(project, launcher):
    agent = launcher.agent = Agent()
    exits_on(launcher, agent)
    request_stop(project, launcher.instance)
    assert run_steps(launcher, 3) is True
    assert launcher.tmux.pastes == ["/exit"]
    state = instancestate.load_state(project.paths, launcher.instance)
    assert state.launcher_state == "stopping" and state.state == "idle"


def test_stop_waits_for_a_ready_screen_and_gives_up_after_the_exit_timeout(project, launcher):
    """The exit command is never typed over a screen that is not ready; an agent that does not exit within
    ``exit_timeout_seconds`` (20) is ended by the shutdown as before."""
    launcher.agent = Agent()
    launcher.tmux.show("working")
    request_stop(project, launcher.instance)
    assert run_steps(launcher, 5) is False
    assert launcher.tmux.pastes == []
    launcher.tmux.show("ready")
    assert run_steps(launcher, 10) is False
    assert launcher.tmux.pastes == ["/exit"]  # once
    assert run_steps(launcher, 20) is True


def test_waiting_instance_stops_keeping_its_card(project, fake_trello, launcher):
    """Agents T§7.3 step 7: a `waitinguser` instance exits at once on a graceful stop, keeping its card (the record
    still names it; the next start resumes it); its card keeps the waiting prefix."""
    card = fake_trello.add_card(project.cfg.lists["impl"], "Task")
    record = Record(card=card["id"], short=card["shortLink"], stage="impl", holder=launcher.instance,
                    holder_type=CLAUDE, assignment="a" * 16, held="assigned")
    project.refs.create(card_ref(card["id"]), project.refs.write_blob(record.to_dict()))

    def react(text):
        if text.startswith("Run the current kankan task"):
            launcher.tmux.show("working")
    launcher.tmux.on_paste = react
    run_steps(launcher, 6)
    instancestate.write_signal(project.paths, launcher.instance, launcher.task["id"], "waiting")
    launcher.tmux.show("ready")
    run_steps(launcher, 2)
    assert launcher.state == "waiting_human"
    name = fake_trello.state["cards"][card["id"]]["name"]
    agent = launcher.agent = Agent()
    exits_on(launcher, agent)
    launcher.tmux.pastes.clear()
    request_stop(project, launcher.instance)
    assert run_steps(launcher, 3) is True
    assert launcher.tmux.pastes == ["/exit"]
    value = Record.from_blob(project.refs.read(card_ref(card["id"])).meta)
    assert value.holder == launcher.instance and value.held == "active"
    assert fake_trello.state["cards"][card["id"]]["name"] == name
    assert instancestate.load_state(project.paths, launcher.instance).task["card"] == card["id"]


def test_without_an_agent_process_the_stop_is_immediate(project, launcher):
    request_stop(project, launcher.instance)
    assert run_steps(launcher, 1) is True
    assert launcher.tmux.pastes == []


def start_task(project, fake_trello, launcher):
    card = fake_trello.add_card(project.cfg.lists["impl"], "Task")
    record = Record(card=card["id"], short=card["shortLink"], stage="impl", holder=launcher.instance,
                    holder_type=CLAUDE, assignment="a" * 16, held="assigned")
    project.refs.create(card_ref(card["id"]), project.refs.write_blob(record.to_dict()))

    def react(text):
        if text.startswith("Run the current kankan task"):
            launcher.tmux.show("working")
    launcher.tmux.on_paste = react
    run_steps(launcher, 6)
    assert launcher.state == "working"
    return card


def test_working_instance_finishes_first(project, fake_trello, launcher):
    """A working instance goes on with its task under a stop request; once the task ends it stops like an idle one,
    with the exit command."""
    start_task(project, fake_trello, launcher)
    agent = launcher.agent = Agent()
    launcher.tmux.pastes.clear()
    exits_on(launcher, agent)
    request_stop(project, launcher.instance)
    assert run_steps(launcher, 5) is False
    assert launcher.tmux.pastes == []
    instancestate.write_signal(project.paths, launcher.instance, launcher.task["id"], "done")
    launcher.tmux.show("ready")
    assert run_steps(launcher, 5) is True
    assert launcher.tmux.pastes == ["/exit"]


def test_stop_while_the_resume_waits_for_reconciliation(project, fake_trello, launcher):
    """Workflow T§19.3 and agents T§7.3: an instance whose resumed card waits for reconciliation (`Error` on the
    card) is a waiting one: a stop types the exit command and exits keeping the card."""
    card = start_task(project, fake_trello, launcher)
    launcher.reconcile = SimpleNamespace(cause="worktree", comment="")
    agent = launcher.agent = Agent()
    launcher.tmux.pastes.clear()
    launcher.tmux.show("ready")
    exits_on(launcher, agent)
    request_stop(project, launcher.instance)
    assert launcher.reconcile_step(launcher.screen()) is False
    assert launcher.tmux.pastes == ["/exit"]
    assert launcher.reconcile_step(launcher.screen()) is True
    assert Record.from_blob(project.refs.read(card_ref(card["id"])).meta).holder == launcher.instance


def test_a_blocked_started_task_ends_the_graceful_stop_and_resumes_on_start(project, fake_trello, launcher):
    card = start_task(project, fake_trello, launcher)
    launcher.tmux.show("an unrecognized terminal")
    request_stop(project, launcher.instance)
    launcher.unknown_since = -100000
    assert run_steps(launcher, 1) is True
    assert Record.from_blob(project.refs.read(card_ref(card["id"])).meta).holder == launcher.instance
    state = launcher.load()
    assert state.stop_observation["reason"] == "screen"
    assert state.task["card"] == card["id"]
    release(project, launcher)
    resumed = make_launcher(project, launcher.instance, state=None)
    try:
        resumed.resume_held()
        assert resumed.task["card"] == card["id"]
        assert resumed.task["resumed"]
    finally:
        release(project, resumed)


@pytest.mark.parametrize("reason", ["stop", "hold", "moved"])
def test_an_unsent_initial_prompt_is_given_back_on_graceful_stop_hold_and_move(
        project, fake_trello, launcher, monkeypatch, reason):
    card = start_task(project, fake_trello, launcher)
    launcher.harness = "devin"
    launcher.delivery = {"kind": "prompt", "attempt": 1, "n": 0, "failed": False,
                         "label_set": False, "devin": True, "initial": True}
    from kankan import devindelivery
    monkeypatch.setattr(devindelivery, "unsent", lambda unused: True)
    monkeypatch.setattr(devindelivery, "retire_unsent", lambda unused, action: True)
    monkeypatch.setattr(devindelivery, "action_still_applies", lambda unused, action: True)
    if reason == "hold":
        fake_trello.user_label(card["id"], project.cfg.labels["hold"])
    elif reason == "moved":
        fake_trello.user_move(card["id"], project.cfg.lists["blocked"])
    assert launcher.give_back(reason)
    assert Record.from_blob(project.refs.read(card_ref(card["id"])).meta).holder is None
    if reason == "hold":
        assert project.cfg.labels["hold"] in fake_trello.state["cards"][card["id"]]["idLabels"]
    if reason == "moved":
        assert fake_trello.state["cards"][card["id"]]["idList"] == project.cfg.lists["blocked"]


def test_unsent_draft_is_kept_when_retirement_cannot_be_proven(project, fake_trello, launcher, monkeypatch):
    card = start_task(project, fake_trello, launcher)
    launcher.harness = "devin"
    launcher.delivery = {"kind": "prompt", "attempt": 1, "n": 0, "failed": False,
                         "label_set": False, "devin": True, "initial": True}
    from kankan import devindelivery
    monkeypatch.setattr(devindelivery, "retire_unsent", lambda unused, action: False)
    assert not launcher.give_back("stop")
    assert Record.from_blob(project.refs.read(card_ref(card["id"])).meta).holder == launcher.instance
    assert launcher.delivery is not None
