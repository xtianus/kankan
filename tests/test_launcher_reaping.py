"""The launcher reaps the orphans it adopts as a child subreaper (agents technical §4.2), leaving its own children,
whose exit status their ``Popen`` reads, alone."""
from types import SimpleNamespace

import pytest

from kankan import boardsettings, launcher as launcher_mod, modelcheck
from kankan.config import save_config
from tests.helpers import bind_project
from tests.launcher_fakes import make_launcher, release

CLAUDE = "claude-opus55-medium"


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch, virtual_time):
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=False, wait_poll_seconds=5,
                           poll_seconds=5)
    project.cfg.agents = {"phases": {phase: [{"type": CLAUDE, "max": 1}]
                                     for phase in ("analysis", "impl", "review", "integration")}}
    save_config(project.paths, project.cfg)
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "ok")
    return project


def test_step_and_shutdown_reap_adopted_children_except_own(project, monkeypatch):
    reaped = []
    monkeypatch.setattr(launcher_mod.procutil, "reap_adopted", lambda own: reaped.append(set(own)) or [])
    monkeypatch.setattr(launcher_mod.procutil, "terminate_agent_tree", lambda *args, **kwargs: [])
    monkeypatch.setattr(modelcheck, "poll_retired", lambda: {303})
    launcher = make_launcher(project, "impl-claude-1")
    try:
        launcher.agent = SimpleNamespace(pid=101, poll=lambda: None, returncode=None)
        launcher.coordinator = SimpleNamespace(children=lambda: {202})
        launcher.login_check = SimpleNamespace(process=SimpleNamespace(pid=404, poll=lambda: None))
        launcher.step()
        assert reaped and reaped[-1] >= {101, 202, 303, 404}
        launcher.agent, launcher.coordinator, launcher.login_check = None, None, None
        count = len(reaped)
        launcher.shutdown()
        assert len(reaped) == count + 1 and reaped[-1] == {303}
    finally:
        release(project, launcher)


def test_own_children_without_agent_or_coordinator(project, monkeypatch):
    monkeypatch.setattr(modelcheck, "poll_retired", lambda: set())
    launcher = make_launcher(project, "impl-claude-1")
    try:
        assert launcher.own_children() == set()
    finally:
        release(project, launcher)
