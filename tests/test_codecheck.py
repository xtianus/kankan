"""The version mismatch of an instance's launcher (agents technical §11; AF§12 test 18) and Claude Code's status line
recording the prompt cache of an instance (agents technical §5.7)."""
import json
import os
import subprocess
import sys

import pytest

from kankan import statusline
from kankan.refstore import card_ref
from kankan import boardsettings, build, codecheck, dispatcher, instances, procutil
from kankan.cards import Record
from kankan.config import save_config
from tests.helpers import bind_project
from tests.launcher_fakes import make_launcher, release, run_steps

CLAUDE = "claude-opus55-medium"


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch, virtual_time):
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=False, ready_settle_seconds=2,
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


OLD = {"code": "a" * 12, "version": "0.1.0", "package": "/old/kankan"}


def _record(main, pid=None, start=None, boot=None, identity=OLD):
    pid = os.getpid() if pid is None else pid
    start = procutil.start_time(os.getpid()) if start is None else start
    return {"boot_id": procutil.boot_id() if boot is None else boot, "identity": identity,
            main: {"pid": pid, "start": start}}


def _put(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, bytes):
        path.write_bytes(data)
    else:
        path.write_text(json.dumps(data))


def test_running_identities_lists_the_dispatcher_then_the_instances_by_name(project):
    for name in ("review-claude-1", "impl-claude-2", "impl-claude-10"):
        instances.write_proc(project, name, identity=OLD, launcher=os.getpid())
    dispatcher.write_proc(project)
    assert codecheck.running_identities(project.paths) == [
        ("dispatcher", build.identity()), ("impl-claude-10", OLD), ("impl-claude-2", OLD), ("review-claude-1", OLD)]


def test_running_identities_leaves_out_what_is_not_running(project):
    """A dead process, a reused PID, no start time, another boot (a reboot), no identity, malformed records and file
    names that are no instance name are left out, without an error."""
    folder = instances.instances_dir(project.paths)
    start = procutil.start_time(os.getpid())
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone_start = procutil.start_time(gone.pid)
    gone.wait()
    bad = [
        _record("launcher", pid=gone.pid, start=gone_start),
        _record("launcher", start=start + 1),
        {**_record("launcher"), "launcher": {"pid": os.getpid()}},
        {**_record("launcher"), "launcher": {"pid": os.getpid(), "start": str(start)}},
        {**_record("launcher"), "launcher": {"pid": str(os.getpid()), "start": start}},
        {**_record("launcher"), "launcher": {"pid": True, "start": start}},
        {**_record("launcher"), "launcher": {"pid": 10 ** 300, "start": start}},
        {**_record("launcher"), "launcher": os.getpid()},
        _record("agent"),
        _record("launcher", boot="another-boot"),
        _record("launcher", identity=None),
        _record("launcher", identity="0.1.0"),
        _record("launcher", identity={"version": "0.1.0"}),
        _record("launcher", identity={"code": ["a"]}),
        [1],
        b"{not json",
        b"\xff\xfe",
        b"[" * 100000,
    ]
    for number, data in enumerate(bad, 1):
        _put(folder / f"impl-claude-{number}.proc.json", data)
    (folder / "review-claude-1.proc.json").mkdir()
    for name in ("impl-claude-0", "other", "impl-claude-1.old"):
        _put(folder / f"{name}.proc.json", _record("launcher"))
    _put(project.paths.kankan_dir / "dispatcher.proc.json", _record("dispatcher", boot="another-boot"))
    assert codecheck.running_identities(project.paths) == []
    _put(folder / "analysis-claude-1.proc.json", _record("launcher"))
    assert codecheck.running_identities(project.paths) == [("analysis-claude-1", OLD)]


def test_running_identities_creates_no_file(project):
    before = sorted(project.paths.kankan_dir.rglob("*"))
    assert codecheck.running_identities(project.paths) == []
    assert sorted(project.paths.kankan_dir.rglob("*")) == before


def test_running_identities_sees_an_instance_just_occupied(project):
    instances.create(project, "impl-claude-1", CLAUDE)
    lease = instances.occupy(project, "impl-claude-1")
    try:
        assert codecheck.running_identities(project.paths) == [("impl-claude-1", build.identity())]
    finally:
        instances.release(project, lease)


def test_running_identities_sees_a_launcher(project):
    launcher = make_launcher(project, "impl-claude-1")
    try:
        assert codecheck.running_identities(project.paths) == [("impl-claude-1", build.identity())]
    finally:
        release(project, launcher)
