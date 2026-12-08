"""``kankan destroy`` of version 0.2: the context and the running-agents gate (operations F§7 step 1, T§7), ported
from ``tests/test_destroy_gate.py``: instances and the dispatcher instead of seats, a version-1 clone's seats too."""

import fcntl
import json
import os
import shlex

import pytest

from kankan import procutil
from kankan.errors import KankanError, Status
from kankan.refstore import instance_ref
from kankan.v2 import agents_up, destroy, instances, messages
from tests.helpers import NoTmux
from tests.v2.helpers import bind_project_v2

IMPL = "impl-claude-1"


@pytest.fixture
def vproject(git_repo, fake_trello, monkeypatch):
    return bind_project_v2(git_repo, fake_trello, monkeypatch)


@pytest.fixture
def locks():
    fds = []
    yield fds
    for fd in fds:
        os.close(fd)


def hold(path, fds):
    """The flock on ``path`` held as a running launcher or dispatcher holds it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    fds.append(fd)


class FakeTmux:
    def __init__(self, sessions):
        self.sessions = sessions

    def sessions_with_option(self, option):
        return dict(self.sessions)


class BrokenTmux:
    def sessions_with_option(self, option):
        raise OSError("no tmux")


def instances_dir(project):
    return project.paths.kankan_dir / "instances"


def write_proc(project, name, folder=None, **entries):
    path = (folder or instances_dir(project)) / f"{name}.proc.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"boot_id": procutil.boot_id(), **entries}))


def me():
    pid = os.getpid()
    return {"pid": pid, "start": procutil.start_time(pid)}


def tree(root):
    return sorted(str(p.relative_to(root)) for p in root.rglob("*"))


def config_path(project):
    return project.paths.kankan_dir / "config.json"


def ctx_of(project):
    return destroy.Ctx.open(project.paths.repo)


# --- the gate ------------------------------------------------------------------------------------------------

def test_gate_running_instance(vproject, locks):
    instances.create(vproject, IMPL, "claude-opus55-medium")
    hold(instances_dir(vproject) / f"{IMPL}.lock", locks)
    entries = destroy.gate(ctx_of(vproject), NoTmux())
    assert entries == [{"what": f"instance {IMPL} is running (lock held)", "remedy": "kankan stop"}]


def test_gate_instance_without_ref_from_its_files(vproject):
    write_proc(vproject, "review-codex-7", agent=me())
    assert vproject.refs.read(instance_ref("review-codex-7")) is None
    entries = destroy.gate(ctx_of(vproject), NoTmux())
    assert len(entries) == 1 and "review-codex-7" in entries[0]["what"]
    write_proc(vproject, "review-codex-7", agent={"pid": os.getpid()})  # no start time: not counted
    assert destroy.gate(ctx_of(vproject), NoTmux()) == []


def test_gate_recorded_process_other_boot_ignored(vproject):
    write_proc(vproject, IMPL, agent=me(), boot_id="other")
    assert destroy.gate(ctx_of(vproject), NoTmux()) == []


def test_gate_dispatcher_lock_and_process(vproject, locks):
    hold(vproject.paths.kankan_dir / "dispatcher.lock", locks)
    entries = destroy.gate(ctx_of(vproject), NoTmux())
    assert entries == [{"what": "the dispatcher is running (lock held)", "remedy": "kankan stop"}]
    os.close(locks.pop())
    assert destroy.gate(ctx_of(vproject), NoTmux()) == []
    write_proc(vproject, "dispatcher", folder=vproject.paths.kankan_dir, dispatcher=me())
    entries = destroy.gate(ctx_of(vproject), NoTmux())
    assert len(entries) == 1 and entries[0]["what"] == f"the dispatcher is running (pid {os.getpid()})"


def test_gate_session_and_unit(vproject):
    unit = agents_up.unit_path(vproject.paths)
    unit.parent.mkdir(parents=True, exist_ok=True)
    unit.write_text("[Service]\n")
    tmux = FakeTmux({"kk-proj-impl-claude-1": str(vproject.paths.repo), "other": "/elsewhere"})
    entries = destroy.gate(ctx_of(vproject), tmux)
    assert [entry["remedy"] for entry in entries] == ["kankan stop", "kankan stop"]
    assert "kk-proj-impl-claude-1" in entries[0]["what"] and unit.name in entries[1]["what"]


def test_gate_resolve_session_is_closed_by_hand(vproject):
    """`kankan stop` never closes a `kankan resolve` session (agents T§7.3): its remedy is tmux's."""
    name = f"kkx-{vproject.paths.project}-resolve-Ab12Cd34"
    entries = destroy.gate(ctx_of(vproject), FakeTmux({name: str(vproject.paths.repo)}))
    assert entries == [{"what": f"tmux session {name} of this project", "remedy": f"tmux kill-session -t {name}"}]


def test_gate_unreachable_tmux_is_no_session(vproject):
    assert destroy.gate(ctx_of(vproject), BrokenTmux()) == []


def test_gate_no_config_remedies(vproject, locks):
    hold(instances_dir(vproject) / f"{IMPL}.lock", locks)
    write_proc(vproject, IMPL, agent=me())
    unit = agents_up.unit_path(vproject.paths)
    unit.parent.mkdir(parents=True, exist_ok=True)
    unit.write_text("[Service]\n")
    config_path(vproject).unlink()
    ctx = ctx_of(vproject)
    assert ctx.cfg is None and ctx.reason
    entries = destroy.gate(ctx, FakeTmux({"ai-x": str(vproject.paths.repo)}))
    by = {entry["what"].split()[0]: entry["remedy"] for entry in entries}
    assert len(entries) == 3 and "kankan stop" not in "".join(by.values())
    lock = shlex.quote(str(instances_dir(vproject) / f"{IMPL}.lock"))
    assert by["instance"] == f"kill the process holding {lock} (see `fuser {lock}`); kill {os.getpid()}"
    assert by["tmux"] == "tmux kill-session -t ai-x"
    assert by["autostart"].startswith("systemctl --user disable --now ") and by["autostart"].endswith(f"rm {unit}")


def test_gate_creates_no_files(vproject):
    instances.create(vproject, IMPL, "claude-opus55-medium")
    before = tree(vproject.paths.kankan_dir)
    assert destroy.gate(ctx_of(vproject), NoTmux()) == []
    assert tree(vproject.paths.kankan_dir) == before
    assert not (vproject.paths.kankan_dir / "dispatcher.lock").exists()


def test_running_files_does_not_take_a_lock(vproject, locks, monkeypatch):
    hold(instances_dir(vproject) / f"{IMPL}.lock", locks)
    write_proc(vproject, IMPL, launcher=me())

    def forbidden(*args, **kwargs):
        raise AssertionError("no kankan lock may be taken")

    monkeypatch.setattr(instances, "project_lock", forbidden)
    monkeypatch.setattr("kankan.config.file_lock", forbidden)
    reasons = instances.running(vproject.paths, IMPL)
    assert reasons == ["lock held", f"pid {os.getpid()}"]


def test_known_seats_lists_instances_and_seats(vproject):
    folder = instances_dir(vproject)
    folder.mkdir(parents=True, exist_ok=True)
    for name in (f"{IMPL}.lock", f"{IMPL}.state.lock", "review-codex-2.code-mismatch.lock", "junk.txt", "Bad.lock",
                 "claude-1.lock"):
        (folder / name).write_text("")
    (folder / "analysis-claude-3.block").mkdir()
    seats = vproject.paths.seats_dir
    seats.mkdir(parents=True)
    (seats / "codex-1.state.json").write_text("{}")
    instances.create(vproject, "integration-claude-1", "claude-opus55-medium")
    assert destroy.known_seats(ctx_of(vproject)) == [
        "analysis-claude-3", "codex-1", IMPL, "integration-claude-1", "review-codex-2"]


def test_known_seats_propagates_ref_listing_failure(vproject, monkeypatch):
    ctx = ctx_of(vproject)
    assert destroy.known_seats(ctx) == []

    def broken(prefix):
        raise KankanError(Status.INTERNAL_ERROR, "git for-each-ref failed")
    monkeypatch.setattr(ctx.refs, "list_raw", broken)
    with pytest.raises(KankanError):
        destroy.known_seats(ctx)


def test_gate_remedies_are_shell_quoted(vproject, monkeypatch):
    spaced = vproject.paths.repo.parent / "home dir"
    spaced.mkdir()
    monkeypatch.setenv("HOME", str(spaced))
    unit = agents_up.unit_path(vproject.paths)
    unit.parent.mkdir(parents=True, exist_ok=True)
    unit.write_text("[Service]\n")
    config_path(vproject).unlink()
    entries = destroy.gate(ctx_of(vproject), FakeTmux({"my session": str(vproject.paths.repo)}))
    remedies = [entry["remedy"] for entry in entries]
    assert "tmux kill-session -t 'my session'" in remedies
    assert any(remedy.endswith(f"rm '{unit}'") for remedy in remedies)


def test_gate_missing_credentials_uses_direct_remedies(vproject, monkeypatch):
    monkeypatch.delenv("KANKAN_TRELLO_KEY")
    monkeypatch.delenv("KANKAN_TRELLO_TOKEN")
    entries = destroy.gate(ctx_of(vproject), FakeTmux({"ai-x": str(vproject.paths.repo)}))
    assert [entry["remedy"] for entry in entries] == ["tmux kill-session -t ai-x"]


def deny(monkeypatch, module, name, suffix):
    """Make ``module.name`` raise PermissionError for paths ending in ``suffix`` (deterministic under root)."""
    real = getattr(module, name)

    def guarded(path, *args, **kwargs):
        if str(path).endswith(suffix):
            raise PermissionError(13, "denied", str(path))
        return real(path, *args, **kwargs)

    monkeypatch.setattr(module, name, guarded)


def test_gate_unreadable_lock_blocks(vproject, monkeypatch):
    lock = instances_dir(vproject) / f"{IMPL}.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text("")
    deny(monkeypatch, os, "open", f"{IMPL}.lock")
    entries = destroy.gate(ctx_of(vproject), NoTmux())
    assert len(entries) == 1 and entries[0]["what"].startswith(f"instance {IMPL}: liveness cannot be established")
    remedy = entries[0]["remedy"]
    quoted = shlex.quote(str(lock))
    assert f"chmod u+rw {quoted}" in remedy
    rest = remedy.replace(quoted, "<lock>")
    assert "rm " not in rest and "remove" not in rest


@pytest.mark.parametrize("content", ["{broken", "[1]", "null"])
def test_gate_malformed_record_blocks(vproject, content):
    path = instances_dir(vproject) / f"{IMPL}.proc.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    entries = destroy.gate(ctx_of(vproject), NoTmux())
    assert len(entries) == 1 and "proc.json" in entries[0]["remedy"]


def test_gate_malformed_dispatcher_record_blocks(vproject):
    (vproject.paths.kankan_dir / "dispatcher.proc.json").write_text("[1]")
    entries = destroy.gate(ctx_of(vproject), NoTmux())
    assert len(entries) == 1 and entries[0]["what"].startswith("the dispatcher: liveness cannot be established")


# --- the context -----------------------------------------------------------------------------------------------

def test_ctx_open_with_config_has_trello(vproject):
    ctx = ctx_of(vproject)
    assert ctx.reason is None and ctx.trello is not None and ctx.version == 2 and ctx.usable
    assert ctx.refs.integration_branch == "kankan-agents" and ctx.cfg.user_branch == "main"
    assert [name for _, name in ctx.cfg.kept_lists] == ["Normalization", "Analysis", "Blocked", "kankan",
                                                         "Implementation", "Review", "Integration", "Done"]
    assert ctx.cfg.seat_lists == ()


def test_ctx_open_lists_without_normalization(git_repo, fake_trello, monkeypatch):
    project = bind_project_v2(git_repo, fake_trello, monkeypatch, normalization=False)
    assert "Normalization" not in [name for _, name in ctx_of(project).cfg.kept_lists]


def test_ctx_open_worktree_root_from_tune(git_repo, fake_trello, monkeypatch, tmp_path):
    project = bind_project_v2(git_repo, fake_trello, monkeypatch, worktree_root=str(tmp_path / "wt"),
                              project_name="named")
    assert ctx_of(project).paths.worktree_root == tmp_path / "wt" / "named"


def test_ctx_open_without_config(vproject):
    config_path(vproject).unlink()
    ctx = ctx_of(vproject)
    assert ctx.cfg is None and ctx.reason and ctx.trello is None
    assert ctx.refs.integration_branch == "kankan-agents"  # git config kankan.integrationBranch


def test_ctx_open_integration_branch_default(vproject):
    config_path(vproject).unlink()
    from kankan import gitutil
    gitutil.run(vproject.paths.repo, ["config", "--unset", "kankan.integrationBranch"])
    assert ctx_of(vproject).refs.integration_branch == "kankan-agents"
    gitutil.run(vproject.paths.repo, ["config", "kankan.integrationBranch", "agents-x"])
    assert ctx_of(vproject).refs.integration_branch == "agents-x"


@pytest.mark.parametrize("content", ["{not json", "[1, 2]"])
def test_ctx_open_unparsable(vproject, content):
    config_path(vproject).write_text(content)
    ctx = ctx_of(vproject)
    assert ctx.cfg is None and "config.json" in ctx.reason and ctx.open_error is None


def test_ctx_open_config_is_a_directory(vproject):
    config_path(vproject).unlink()
    config_path(vproject).mkdir()
    ctx = ctx_of(vproject)
    assert ctx.cfg is None and "config.json" in ctx.reason


def test_ctx_open_invalid_schema_2(vproject):
    data = json.loads(config_path(vproject).read_text())
    del data["lists"]["analysis"]
    config_path(vproject).write_text(json.dumps(data))
    ctx = ctx_of(vproject)
    assert ctx.cfg is None and "lists.analysis" in ctx.reason and ctx.trello is None and not ctx.usable


def test_ctx_open_newer_schema_refuses(vproject):
    data = json.loads(config_path(vproject).read_text())
    data["schema"] = 3
    config_path(vproject).write_text(json.dumps(data))
    ctx = ctx_of(vproject)
    assert ctx.cfg is None and ctx.open_error is not None
    with pytest.raises(KankanError) as caught:
        destroy.destroy(ctx, tmux=NoTmux(), ask=lambda prompt: None, say=lambda text: None, confirm=[])
    assert "upgrade kankan" in caught.value.message


def test_ctx_open_without_credentials(vproject, monkeypatch):
    monkeypatch.delenv("KANKAN_TRELLO_KEY")
    monkeypatch.delenv("KANKAN_TRELLO_TOKEN")
    ctx = ctx_of(vproject)
    assert ctx.cfg is not None and ctx.trello is None and ctx.trello_reason


# --- a version-1 clone -----------------------------------------------------------------------------------------

def v1_config(project, **changes):
    """Replace the configuration by a version-1 one (no ``schema``) naming the seat ``claude-1``."""
    data = {"board_id": project.cfg.board_id, "board_short": project.cfg.board_short,
            "registry_id": project.cfg.registry_id, "backlog": project.cfg.lists["analysis"],
            "done": project.cfg.lists["done"], "integration_branch": "kankan-agents", "user_branch": "main",
            "trello_base_url": project.cfg.trello_base_url,
            "seats": {"claude-1": {"type": "claude", "in_progress": project.cfg.lists["impl"]}}}
    data.update(changes)
    config_path(project).write_text(json.dumps(data))


def test_ctx_open_version_1(vproject, tmp_path):
    v1_config(vproject, worktree_root=str(tmp_path / "v1root"))
    ctx = ctx_of(vproject)
    assert ctx.version == 1 and ctx.cfg.seats == ("claude-1",) and ctx.usable
    assert ctx.cfg.seat_lists == (vproject.cfg.lists["impl"],)
    assert [name for _, name in ctx.cfg.kept_lists] == ["Backlog", "Done"]
    assert ctx.paths.worktree_root == tmp_path / "v1root"


@pytest.mark.parametrize("role", [None, "qa"])
def test_ctx_open_version_1_seat_role(vproject, role):
    """A seat whose role is null works on cards, so its lists are targeted; a Q&A seat's lists are not."""
    v1_config(vproject, seats={"claude-1": {"type": "claude", "in_progress": vproject.cfg.lists["impl"],
                                            "role": role}})
    ctx = ctx_of(vproject)
    assert ctx.usable and ctx.cfg.seats == ("claude-1",)
    assert ctx.cfg.seat_lists == ((vproject.cfg.lists["impl"],) if role is None else ())


@pytest.mark.parametrize("seats_value", ['"x"', '{"claude-1": "x"}', '{"claude-1": {"in_progress": 3}}'])
def test_ctx_open_version_1_bad_seats(vproject, seats_value):
    v1_config(vproject, seats=json.loads(seats_value))
    ctx = ctx_of(vproject)
    assert ctx.version == 1 and ctx.cfg is None and "seats" in ctx.reason


@pytest.mark.parametrize("field,value", [("board_id", False), ("trello_base_url", None), ("trello_timeout", "5"),
                                         ("trello_timeout", True), ("worktree_root", 5), ("project_name", 5),
                                         ("backlog", []), ("credentials_keys", ["a"])])
def test_ctx_open_version_1_invalid_fields(vproject, field, value, tmp_path):
    """A rejected version-1 configuration is not used for the paths either: a custom ``worktree_root`` beside the
    invalid field is ignored, the default root kept."""
    v1_config(vproject, worktree_root=str(tmp_path / "v1root"))
    custom_root = ctx_of(vproject).paths.worktree_root
    assert custom_root == tmp_path / "v1root"
    config_path(vproject).unlink()
    default_root = ctx_of(vproject).paths.worktree_root
    v1_config(vproject, **({"worktree_root": str(tmp_path / "v1root")} if field != "worktree_root" else {}),
              **{field: value})
    ctx = ctx_of(vproject)
    assert ctx.cfg is None and field in ctx.reason and ctx.trello is None and not ctx.usable
    assert ctx.paths.project == vproject.paths.repo.name and ctx.paths.worktree_root == default_root


def test_ctx_open_version_1_no_board(vproject):
    config_path(vproject).write_text(json.dumps({"seats": {"claude-1": {"type": "claude"}}}))
    ctx = ctx_of(vproject)
    assert ctx.version == 1 and ctx.cfg is None and ctx.reason == "no board"
    assert destroy.known_seats(ctx) == []


def test_gate_version_1_seat(vproject, locks):
    v1_config(vproject)
    hold(vproject.paths.seats_dir / "claude-1.lock", locks)
    hold(vproject.paths.seats_dir / "codex-2.lock", locks)
    entries = destroy.gate(ctx_of(vproject), NoTmux())
    lock = shlex.quote(str(vproject.paths.seats_dir / "codex-2.lock"))
    assert entries == [
        {"what": "version-1 seat claude-1 is running (lock held)", "remedy": "kankan stop"},
        {"what": "version-1 seat codex-2 is running (lock held)",
         "remedy": f"kill the process holding {lock} (see `fuser {lock}`)"}]


# --- Version-1 seat lists and backlog (ported from the version-1 tests) --------------------------------------------

def v1_seat_lists(project, **changes):
    """A version-1 configuration whose seat ``claude-1`` has three lists of the board: In Progress, Implemented and
    Review are the version-0.2 ``impl``, ``review`` and ``integration`` lists."""
    lists = project.cfg.lists
    v1_config(project, seats={"claude-1": {"type": "claude", "in_progress": lists["impl"],
                                           "implemented": lists["review"], "review": lists["integration"]}},
              **changes)
    return lists["impl"], lists["review"], lists["integration"]


def test_board_plan_version_1_closed_seat_list_not_archived_again(vproject, fake_trello):
    in_progress, implemented, review = v1_seat_lists(vproject)
    fake_trello.state["lists"][implemented]["closed"] = True
    plan, reason = destroy.board_plan(ctx_of(vproject))
    assert reason is None and sorted(plan.seat_lists) == sorted([in_progress, review])


def test_version_1_reopened_seat_list_stops(vproject, fake_trello):
    from tests.v2.destroy_helpers import Script, run
    _, _, review = v1_seat_lists(vproject)
    fake_trello.state["lists"][review]["closed"] = True
    phrase = f"destroy {fake_trello.state['boards'][vproject.cfg.board_id]['name']}"
    start = len(fake_trello.requests)

    def reopen():
        fake_trello.state["lists"][review]["closed"] = False
        return phrase
    with pytest.raises(KankanError) as caught:
        run(vproject.paths.repo, Script(reopen))
    assert caught.value.status == Status.NEEDS_ACTION
    assert caught.value.message.startswith(messages.DESTROY_BOARD_CHANGED_AFTER)
    assert not [r for r in fake_trello.requests[start:] if r[0] != "GET"]
    assert config_path(vproject).exists()


def test_version_1_bad_backlog_is_local_only(vproject):
    from tests.v2.destroy_helpers import Script, run
    v1_config(vproject, backlog=[])
    said = []
    assert run(vproject.paths.repo, Script(None), said=said) == {"cancelled": True}
    assert messages.DESTROY_SKIP_NO_CONFIG in "\n".join(said)
