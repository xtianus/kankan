"""The version mismatch of an instance's launcher (agents technical §11; AF§12 test 18) and Claude Code's status line
recording the prompt cache of an instance (agents technical §5.7)."""
import json
import os

import pytest

from kankan import statusline
from kankan.refstore import card_ref
from kankan.v2 import boardsettings, codecheck, instances
from kankan.v2.cards import Record
from kankan.v2.config import save_config
from tests.v2.helpers import bind_project_v2
from tests.v2.launcher_fakes import make_launcher, release, run_steps

CLAUDE = "claude-opus55-medium"


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch, virtual_time):
    project = bind_project_v2(git_repo, fake_trello, monkeypatch, normalization=False, ready_settle_seconds=2,
                              wait_poll_seconds=5, poll_seconds=5)
    project.cfg.agents = {"phases": {phase: [{"type": CLAUDE, "max": 2}]
                                     for phase in ("analysis", "impl", "review", "integration")}}
    save_config(project.paths, project.cfg)
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "ok")
    return project


def test_version_mismatch_error_and_comment_once(project, fake_trello, monkeypatch):
    """The launcher finds the installed kankan changed: `Error` (cause ``code``) and one comment per pair of
    identities and card, naming `kankan instance recover <instance> --kill`; a new launcher on the installed code
    removes the `Error` once its agent started; without a card only the audit log says it."""
    fake = fake_trello
    launcher = make_launcher(project, "impl-claude-1")
    try:
        card = fake.add_card(project.cfg.lists["impl"], "Task")
        record = Record(card=card["id"], short=card["shortLink"], stage="impl", holder=launcher.instance,
                        holder_type=CLAUDE, assignment="a" * 16, held="assigned")
        project.refs.create(card_ref(card["id"]), project.refs.write_blob(record.to_dict()))
        launcher.tmux.on_paste = lambda text: launcher.tmux.show("working") if text.startswith("Run") else None
        run_steps(launcher, 6)
        assert launcher.state == "working"
        installed = {"code": "new-code", "version": "9.9.9", "package": "/elsewhere"}
        monkeypatch.setattr(codecheck, "installed_identity", lambda: dict(installed))
        run_steps(launcher, 30)
        error = project.cfg.labels["error"]
        assert error in fake.state["cards"][card["id"]]["idLabels"]
        found = [c for c in fake.card_comments(card["id"]) if "is installed, so the agent's commands" in c]
        assert len(found) == 1 and "`kankan instance recover impl-claude-1 --kill`" in found[0]
        assert "9.9.9" in found[0]
        # another installed code: a new report; the same pair: none
        installed["code"] = "newer-code"
        run_steps(launcher, 12)
        assert len([c for c in fake.card_comments(card["id"]) if "is installed, so the agent's" in c]) == 2
        # the new launcher runs the installed code: its agent started, the Error goes
        monkeypatch.setattr(codecheck, "installed_identity", lambda: {**launcher.code_identity})
        launcher.agent_ready()
        assert error not in fake.state["cards"][card["id"]]["idLabels"]
    finally:
        release(project, launcher)


def test_statusline_records_the_cache_of_an_instance(project, tmp_path, monkeypatch):
    """`kankan statusline` run by an instance's Claude Code (``KANKAN_INSTANCE``, or the agent file of its worktree)
    writes ``instances/<instance>.cache.json``, with the agent process when it is an ancestor; the seat records of
    version 1 are untouched."""
    instances.create(project, "impl-claude-1", CLAUDE)
    worktree = instances.ensure_worktree(project, "impl-claude-1")
    instances.write_agent_file(project, "impl-claude-1", "s" * 32, worktree)
    instances.write_proc(project, "impl-claude-1", agent=os.getpid())
    monkeypatch.delenv("KANKAN_INSTANCE", raising=False)
    monkeypatch.delenv("KANKAN_SEAT", raising=False)
    statusline.run(json.dumps({"prompt_cache": {"expires_at": 1999999999, "ttl": 300}}), str(worktree))
    path = project.paths.kankan_dir / "instances" / "impl-claude-1.cache.json"
    data = json.loads(path.read_text())
    assert data["expires_at"] == 1999999999 and data["agent"]["pid"] == os.getpid()
    monkeypatch.setenv("KANKAN_INSTANCE", "impl-claude-1")
    statusline.run(json.dumps({"prompt_cache": {"expires_at": 2000000000}}), str(project.paths.repo))
    assert json.loads(path.read_text())["expires_at"] == 2000000000
