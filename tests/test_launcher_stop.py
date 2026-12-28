"""The launcher's part of a graceful stop (agents technical §7.3 step 7, §7.6): an idle or waiting instance exits at
once keeping its card, first asking its agent to exit with the adapter's ``exit_command`` on a ready screen and
waiting up to ``exit_timeout_seconds`` for it, then ending it as before; a working one finishes its task first."""
from types import SimpleNamespace

import pytest

from kankan.refstore import card_ref
from kankan import boardsettings, costs, devindelivery, instancestate, screenwatch
from kankan.errors import KankanError, Status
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


def outage(project, monkeypatch):
    """The board is unreachable: its snapshot fails at every registry check."""
    def down(*args, **kwargs):
        raise KankanError(Status.NETWORK_ERROR, "Trello timed out")
    monkeypatch.setattr(project.board, "snapshot", down)


def failed_devin_delivery(launcher):
    launcher.harness = "devin"
    launcher.delivery = {"kind": "forward", "attempt": 2, "n": 1, "failed": True, "label_set": False, "devin": True,
                         "task_id": launcher.task["id"], "text": "held", "error_text": "could not confirm"}
    instancestate.update_state(launcher.project.paths, launcher.instance,
                               lambda state: setattr(state, "delivery", launcher.delivery))


def test_a_known_devin_delivery_failure_ends_a_graceful_stop_during_a_board_outage(
        project, fake_trello, launcher, monkeypatch):
    """Devin delivery T§4: the failure is local evidence; the stop keeps the card, publishes nothing to the board and
    does not wait for a board that cannot be reached."""
    card = start_task(project, fake_trello, launcher)
    failed_devin_delivery(launcher)
    checks = []
    monkeypatch.setattr(devindelivery, "evidence", lambda l, cls, delivery: checks.append(delivery))
    monkeypatch.setattr(screenwatch, "step", lambda *args, **kwargs: False)
    outage(project, monkeypatch)
    request_stop(project, launcher.instance)
    launcher.next_registry_check = 0.0
    assert run_steps(launcher, 1) is True
    assert checks == [launcher.delivery]
    assert launcher.load().stop_observation["reason"] == "delivery"
    assert Record.from_blob(project.refs.read(card_ref(card["id"])).meta).holder == launcher.instance
    assert launcher.load().task["card"] == card["id"] and launcher.load().delivery["failed"]
    assert project.cfg.labels["error"] not in fake_trello.state["cards"][card["id"]]["idLabels"]


def test_a_recheck_that_confirms_the_devin_delivery_keeps_the_stop_waiting_during_a_board_outage(
        project, fake_trello, launcher, monkeypatch):
    start_task(project, fake_trello, launcher)
    failed_devin_delivery(launcher)
    monkeypatch.setattr(screenwatch, "step", lambda *args, **kwargs: False)
    monkeypatch.setattr(devindelivery, "evidence", lambda *args: "confirmed")
    outage(project, monkeypatch)
    request_stop(project, launcher.instance)
    launcher.next_registry_check = 0.0
    assert run_steps(launcher, 1) is False
    assert launcher.load().stop_observation is None


def test_a_screen_block_is_reported_before_the_delivery_failure_during_a_board_outage(
        project, fake_trello, launcher, monkeypatch):
    start_task(project, fake_trello, launcher)
    failed_devin_delivery(launcher)
    monkeypatch.setattr(devindelivery, "evidence", lambda *args: None)
    monkeypatch.setattr(screenwatch, "step", lambda *args, **kwargs: True)
    outage(project, monkeypatch)
    request_stop(project, launcher.instance)
    launcher.next_registry_check = 0.0
    assert run_steps(launcher, 1) is True
    assert launcher.load().stop_observation["reason"] == "screen"


def test_a_pending_completion_is_not_cut_short_by_a_delivery_failure_during_a_board_outage(
        project, fake_trello, launcher, monkeypatch):
    start_task(project, fake_trello, launcher)
    failed_devin_delivery(launcher)
    instancestate.write_signal(project.paths, launcher.instance, launcher.task["id"], "done")
    monkeypatch.setattr(devindelivery, "evidence", lambda *args: None)
    monkeypatch.setattr(screenwatch, "step", lambda *args, **kwargs: False)
    outage(project, monkeypatch)
    request_stop(project, launcher.instance)
    launcher.next_registry_check = 0.0
    assert run_steps(launcher, 1) is False


def test_retired_draft_label_failure_keeps_assignment(project, fake_trello, launcher, monkeypatch):
    card = start_task(project, fake_trello, launcher)
    launcher.harness = "devin"
    launcher.delivery = {"kind": "prompt", "attempt": 2, "n": 1, "failed": True,
                         "label_set": True, "devin": True, "initial": True, "retired": True}
    monkeypatch.setattr(devindelivery, "retire_unsent", lambda unused, action: True)
    monkeypatch.setattr(devindelivery, "action_still_applies", lambda unused, action: True)
    monkeypatch.setattr(launcher, "clear_card_label", lambda *args: False)
    assert not launcher.give_back("hold")
    assert launcher.exit_now
    assert launcher.delivery["retired"]
    assert Record.from_blob(project.refs.read(card_ref(card["id"])).meta).holder == launcher.instance


def test_a_board_action_cancelled_during_label_cleanup_resumes_with_a_fresh_agent(
        project, fake_trello, launcher, monkeypatch):
    """The live action is checked again after the retired draft's delivery `Error` cleanup: a cancellation during
    that board call keeps the assignment and resumes its prompt in a fresh agent instead of releasing the card."""
    card = start_task(project, fake_trello, launcher)
    launcher.harness = "devin"
    launcher.delivery = {"kind": "prompt", "attempt": 2, "n": 1, "failed": True,
                         "label_set": True, "devin": True, "initial": True, "retired": True}
    error = project.cfg.labels["error"]
    hold = project.cfg.labels["hold"]
    fake_trello.user_label(card["id"], error)
    fake_trello.user_label(card["id"], hold)
    launcher.store.record_cause(card["id"], error, "delivery")
    monkeypatch.setattr(devindelivery, "unsent", lambda unused: True)
    monkeypatch.setattr(devindelivery, "retire_unsent", lambda unused, action: True)
    real_remove = project.trello.remove_label

    def remove_then_cancel(*args):
        result = real_remove(*args)
        fake_trello.user_label(card["id"], hold, add=False)
        return result

    monkeypatch.setattr(project.trello, "remove_label", remove_then_cancel)
    restarted = []
    restart_fresh = launcher.restart_fresh

    def fresh_spy():
        restarted.append(True)
        restart_fresh()

    monkeypatch.setattr(launcher, "restart_fresh", fresh_spy)
    launcher.user_action("hold")
    assert restarted == [True]
    assert Record.from_blob(project.refs.read(card_ref(card["id"])).meta).holder == launcher.instance
    assert error not in fake_trello.state["cards"][card["id"]]["idLabels"]
    assert launcher.delivery is None
    assert launcher.resume_state == "working" and not launcher.prompt_sent
    assert len(launcher.writes) == 1 and launcher.writes[0].kind == "prompt" and launcher.writes[0].initial
    state = launcher.load()
    assert state.suspend_requested is None and state.suspension_logged is None


# ---------------------------------------------------------------------- the token count (card-cost T§3.3)

def test_a_finished_task_ends_its_holding_with_its_tail(project, fake_trello, launcher):
    card = start_task(project, fake_trello, launcher)
    holding, = costs.load(project.paths, card["id"])["holdings"]
    assert holding["state"] == "open"
    instancestate.write_signal(project.paths, launcher.instance, launcher.task["id"], "done")
    launcher.tmux.show("ready")
    run_steps(launcher, 5)
    holding, = costs.load(project.paths, card["id"])["holdings"]
    assert (holding["state"], holding["worked"]) == ("ended", True)
    assert holding["until"] - holding["ended_at"] == costs.TAIL_SECONDS


def test_a_stop_that_keeps_the_card_leaves_its_holding_open(project, fake_trello, launcher):
    card = start_task(project, fake_trello, launcher)
    launcher.tmux.show("an unrecognized terminal")
    request_stop(project, launcher.instance)
    launcher.unknown_since = -100000
    assert run_steps(launcher, 1) is True
    assert [h["state"] for h in costs.load(project.paths, card["id"])["holdings"]] == ["open"]
