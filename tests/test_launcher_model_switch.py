"""devin-harness T§5: an idle agent process started with another model UID than the one the next task's activation
recorded (a Devin name pointed at another model) is restarted before the task's prompt; the same model reuses the
process with a new conversation."""
from types import SimpleNamespace

import pytest

from kankan import procutil
from tests.launcher_fakes import make_launcher, release, run_steps

TASK = {"id": "a" * 16 + "-0", "card": "c1", "short": "abc", "phase": "impl", "kind": "task", "assignment": "a" * 16,
        "branch": "b", "worktree": "/tmp/w", "type": "claude-opus55-medium", "after_lock": []}


@pytest.fixture
def launcher(git_repo, fake_trello, monkeypatch):
    from tests.helpers import bind_project
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=False)
    instance = make_launcher(project, "impl-claude-1", state="idle")
    yield instance
    release(project, instance)


def idle_with_process(launcher, monkeypatch, model):
    spawned = []
    ended = []
    launcher.agent = SimpleNamespace(poll=lambda: None, pid=4242)
    launcher.launched_model = model
    launcher.fresh_agent = False
    monkeypatch.setattr(procutil, "terminate_agent_tree", lambda pid, *a, **k: ended.append((pid, k["own"])))
    monkeypatch.setattr(launcher, "own_children", lambda: {4242, 5151})  # 5151: a login check of the coordinator
    monkeypatch.setattr(procutil, "start_time", lambda pid: 0)

    def spawn():
        spawned.append(True)
        launcher.launched_model = spawned_model[0]
        launcher.fresh_agent = True
    spawned_model = [None]
    monkeypatch.setattr(launcher, "spawn_agent", spawn)
    return spawned, ended, spawned_model


def test_other_model_restarts_the_agent_and_sends_the_prompt_alone(launcher, monkeypatch):
    spawned, ended, spawned_model = idle_with_process(launcher, monkeypatch, "old-model")
    spawned_model[0] = "new-model"
    launcher.begin_task(dict(TASK, model="new-model"))
    assert ended == [(4242, {4242, 5151})] and spawned == [True]  # the launcher's own checks are spared
    assert [write.kind for write in launcher.writes] == ["prompt"]
    assert launcher.state == "starting" and launcher.resume_state == "working"
    assert launcher.derived() == "working"  # published with the card held, never as idle
    assert launcher.launched_model == "new-model"


def test_same_model_reuses_the_process_with_a_new_conversation(launcher, monkeypatch):
    spawned, ended, _ = idle_with_process(launcher, monkeypatch, "same-model")
    launcher.begin_task(dict(TASK, model="same-model"))
    assert ended == [] and spawned == []
    assert [write.kind for write in launcher.writes] == ["new_conversation", "prompt"]
    assert launcher.state == "working"


def test_task_without_a_model_reuses_the_process(launcher, monkeypatch):
    spawned, ended, _ = idle_with_process(launcher, monkeypatch, "old-model")
    launcher.begin_task(dict(TASK, model=None))
    assert ended == [] and spawned == []
    assert launcher.state == "working"


@pytest.mark.parametrize("settle", [10, 0])
def test_a_restart_at_activation_writes_once_on_the_new_ready_screen(launcher, monkeypatch, fake_trello, virtual_time,
                                                                     settle):
    """Team review: the step that activates the card restarts the agent and writes nothing on the old screen, also
    without a settle time; the prompt goes once, after the new process's ready screen has lasted
    ``ready_settle_seconds``."""
    setting = launcher.setting
    monkeypatch.setattr(launcher, "setting", lambda name: settle if name == "ready_settle_seconds" else setting(name))
    spawned, ended, spawned_model = idle_with_process(launcher, monkeypatch, "old-model")
    spawned_model[0] = "new-model"
    original = launcher.spawn_agent

    def spawn():
        original()
        launcher.settled = False  # as spawn_agent does for a harness without a status channel
        launcher.settle_ready = None
    monkeypatch.setattr(launcher, "spawn_agent", spawn)
    monkeypatch.setattr(launcher, "worktree_blocked", lambda: False)

    card = fake_trello.add_card(launcher.project.cfg.lists["impl"], "A task")["id"]

    def activate(card_id, assignment):
        launcher.begin_task(dict(TASK, card=card, model="new-model"))
        return True
    monkeypatch.setattr(launcher, "try_activate", activate)
    launcher.update(lambda state: setattr(state, "assignment_hint", {"card": card, "assignment": "a" * 16}))
    run_steps(launcher, 1)
    assert spawned == [True] and launcher.state == "starting" and launcher.tmux.pastes == []
    monkeypatch.setattr(launcher, "board_check", lambda: None)
    if settle:
        run_steps(launcher, 5)
        assert launcher.tmux.pastes == []  # the ready screen has not lasted long enough yet
    run_steps(launcher, 12)
    assert len(launcher.tmux.pastes) == 1 and launcher.state == "working"
