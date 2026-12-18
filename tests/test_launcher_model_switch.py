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
