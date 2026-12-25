"""The administration commands of version 0.2 (operations technical §5.2; agents technical §7.5): `instance recover`,
`reset`, `claims` and `purge-remote`."""
import json
import subprocess

import pytest

from kankan.errors import KankanError, Status
from kankan.refstore import card_ref, instance_ref
from kankan import admin, instances
from kankan.cards import Record
from tests.conftest import git
from tests.helpers import bind_project, lease_ref

OPUS = "claude-opus55-medium"


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    return bind_project(git_repo, fake_trello, monkeypatch, normalization=False)


def held(project, fake, instance, *, title="\U0001F477 Task", branch=None, claim_order=None, held_as="active"):
    card = fake.add_card(project.cfg.lists["impl"], title)
    session = project.refs.read(instance_ref(instance)).meta.get("session") if held_as == "active" else None
    record = Record(card=card["id"], short=card["shortLink"], stage="impl", holder=instance, holder_type=OPUS,
                    assignment="a" * 16, held=held_as, session=session, branch=branch, claim_order=claim_order)
    project.refs.create(card_ref(card["id"]), project.refs.write_blob(record.to_dict()))
    return card


def record_of(project, card_id):
    return Record.from_blob(project.refs.read(card_ref(card_id)).meta)


def audit(project, event):
    return [json.loads(line) for line in (project.paths.kankan_dir / "log.jsonl").read_text().splitlines()
            if f'"event": "{event}"' in line]


def test_instance_recover_fences_the_session_and_keeps_the_card(project, fake_trello):
    """Agents T§7.5: the instance ref's session becomes ``null`` (the ref stays, compare-and-swap), the record keeps its
    holder, the held card gets one comment (op-id ``admin-recover-<old ref oid>``), the audit log records it."""
    instances.create(project, "impl-claude-1", OPUS)
    old = lease_ref(project, instance_ref("impl-claude-1"))
    card = held(project, fake_trello, "impl-claude-1")
    data = admin.instance_recover(project, "impl-claude-1")
    assert data == {"instance": "impl-claude-1", "killed": False, "fenced": True, "cards": [card["id"]]}
    ref = project.refs.read(instance_ref("impl-claude-1"))
    assert ref is not None and ref.meta["session"] is None
    assert record_of(project, card["id"]).holder == "impl-claude-1"
    comments = [c for c in fake_trello.card_comments(card["id"]) if "instance recover" in c]
    assert len(comments) == 1 and f"admin-recover-{old}" in comments[0]
    assert audit(project, "admin_instance_recover")[-1]["old"] == old
    assert admin.instance_recover(project, "impl-claude-1")["fenced"] is False  # nothing more to fence
    assert len([c for c in fake_trello.card_comments(card["id"]) if "instance recover" in c]) == 1
    with pytest.raises(KankanError) as err:
        admin.instance_recover(project, "impl-claude-9")
    assert err.value.status == Status.USAGE_ERROR


def test_instance_recover_kill_ends_the_processes(project, tmux_server, monkeypatch):
    """With ``--kill`` the instance's session is killed and its recorded processes terminated first."""
    import sys
    from kankan import tmux_names
    monkeypatch.setattr(instances, "KILL_GRACE", 0.5)
    instances.create(project, "impl-claude-1", OPUS)
    lease_ref(project, instance_ref("impl-claude-1"))
    stubborn = subprocess.Popen([sys.executable, "-c", "import signal, time\nsignal.signal(signal.SIGTERM, "
                                 "signal.SIG_IGN)\nprint('up', flush=True)\ntime.sleep(600)"],
                                start_new_session=True, stdout=subprocess.PIPE, text=True)
    try:
        assert stubborn.stdout.readline().strip() == "up"
        instances.write_proc(project, "impl-claude-1", reset=True, launcher=stubborn.pid)
        session = tmux_names.session_name(project.settings, project.paths.project, "impl-claude-1")
        tmux_server.new_session(session, str(project.paths.repo), ["sleep", "600"])
        tmux_server.set_option(session, tmux_names.REPO_OPTION, str(project.paths.repo))
        data = admin.instance_recover(project, "impl-claude-1", kill=True, tmux=tmux_server)
        assert data["killed"] and stubborn.wait(timeout=10) is not None
        assert not tmux_server.has_session(session)
        assert project.refs.read(instance_ref("impl-claude-1")).meta["session"] is None
    finally:
        if stubborn.poll() is None:
            stubborn.kill()
        stubborn.wait()


def test_reset_rotates_only_when_holder_set(project, fake_trello):
    """Operations T§5.2: in one transaction the record loses holder, assignment, held, session and holder type
    (``claim_order`` stays) and the holder's instance ref its session; a record without holder leaves every
    instance ref alone. The prefix is removed and the card stays in its list."""
    instances.create(project, "impl-claude-1", OPUS)
    instances.create(project, "impl-claude-2", OPUS)
    lease_ref(project, instance_ref("impl-claude-1"))
    other = lease_ref(project, instance_ref("impl-claude-2"))
    card = held(project, fake_trello, "impl-claude-1", claim_order=4)
    data = admin.reset(project, f"https://trello.com/c/{card['shortLink']}/12-task")
    assert data["old_holder"] == "impl-claude-1"
    record = record_of(project, card["id"])
    assert (record.holder, record.assignment, record.held, record.session, record.holder_type) == (None,) * 5
    assert record.claim_order == 4 and record.stage == "impl"
    assert project.refs.read(instance_ref("impl-claude-1")).meta["session"] is None
    assert project.refs.read(instance_ref("impl-claude-2")).oid == other
    stored = fake_trello.state["cards"][card["id"]]
    assert stored["name"] == "Task" and stored["idList"] == project.cfg.lists["impl"]
    assert any("kankan reset" in c and "admin-reset-" in c for c in fake_trello.card_comments(card["id"]))
    assert audit(project, "admin_reset")[-1]["old_holder"] == "impl-claude-1"
    # a record without holder: no instance ref changes
    refs = {name: project.refs.read(instance_ref(name)).oid for name in ("impl-claude-1", "impl-claude-2")}
    admin.reset(project, card["shortLink"])
    assert {name: project.refs.read(instance_ref(name)).oid for name in refs} == refs
    with pytest.raises(KankanError) as err:
        admin.reset(project, "Zz99Zz99")
    assert err.value.status == Status.USAGE_ERROR


def test_reset_detaches_a_clean_worktree_of_a_stopped_instance(project, fake_trello):
    instances.create(project, "impl-claude-1", OPUS)
    worktree = instances.ensure_worktree(project, "impl-claude-1")
    git(worktree, "checkout", "-q", "-b", "kankan-AbCd1234")
    card = held(project, fake_trello, "impl-claude-1", branch="kankan-AbCd1234", held_as="assigned")
    (worktree / "scratch.txt").write_text("x")
    assert admin.reset(project, card["shortLink"])["detached"] is False  # dirty: kept
    assert git(worktree, "symbolic-ref", "-q", "--short", "HEAD") == "kankan-AbCd1234"
    (worktree / "scratch.txt").unlink()
    record = record_of(project, card["id"]).evolve(holder="impl-claude-1", held="assigned")
    project.refs.update(card_ref(card["id"]), project.refs.write_blob(record.to_dict()),
                        project.refs.read(card_ref(card["id"])).oid)
    real = admin.project_lock
    held_during = []

    def watched(paths, *args, **kwargs):
        lock = real(paths, *args, **kwargs)

        class Watch:
            def __enter__(self):
                lock.__enter__()
                held_during.append([])
                return self

            def __exit__(self, *exc):
                held_during[-1].append(git(worktree, "symbolic-ref", "-q", "--short", "HEAD", check=False))
                return lock.__exit__(*exc)
        return Watch()
    import kankan.admin as admin_module
    admin_module.project_lock = watched
    try:
        assert admin.reset(project, card["shortLink"])["detached"] is True
    finally:
        admin_module.project_lock = real
    assert held_during[-1] == [""]  # detached before the project lock was released (operations T§5.2)
    assert git(worktree, "symbolic-ref", "-q", "--short", "HEAD", check=False) == ""


def test_claims_lists_every_record(project, fake_trello):
    instances.create(project, "impl-claude-1", OPUS)
    lease_ref(project, instance_ref("impl-claude-1"))
    card = held(project, fake_trello, "impl-claude-1", branch="kankan-AbCd1234")
    from kankan import instancestate
    instancestate.update_state(project.paths, "impl-claude-1", lambda state: setattr(state, "state", "working"))
    rows = admin.claims(project)  # a stopped instance's stale state file is not shown
    assert len(rows) == 1
    row = rows[0]
    assert row["short"] == card["shortLink"] and row["stage"] == "impl" and row["holder"] == "impl-claude-1"
    assert row["holder_state"] == "dead" and row["branch"] == "kankan-AbCd1234"
    assert row["integration_branch"] == "kankan-agents" and row["age"].endswith("s")
    text = admin.claims_text(rows)
    assert card["shortLink"] in text and "impl-claude-1" in text and "kankan-agents" in text


def test_purge_remote_deletes_agent_refs(project, tmp_path):
    """Operations T§5.2: every ``refs/agent-*`` of the remote is deleted, with ``KANKAN_PUSH=1`` and without the
    hook, which refuses them; branches stay."""
    from kankan import init
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    git(project.paths.repo, "remote", "add", "elsewhere", str(remote))
    git(project.paths.repo, "push", "-q", "elsewhere", "main", "HEAD:refs/agent-cards/x", "HEAD:refs/agent-instances/y")
    hook = project.paths.gcd / "hooks" / "pre-push"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(init.hook_content())
    hook.chmod(0o755)
    data = admin.purge_remote(project, "elsewhere")
    assert sorted(data["deleted"]) == ["refs/agent-cards/x", "refs/agent-instances/y"]
    assert git(remote, "for-each-ref", "--format=%(refname)") == "refs/heads/main"
    assert admin.purge_remote(project, "elsewhere")["deleted"] == []


@pytest.mark.parametrize("argv", [["release", "Ab12Cd34"], ["release", "Ab12Cd34", "--force"], ["release", "--force"]])
def test_cli_release_takes_no_card_and_changes_nothing(project, fake_trello, monkeypatch, capsys, argv):
    """Release F§6 and F§8 test 20: the former command names ``kankan reset`` and frees nothing."""
    from kankan import cli, messages
    instances.create(project, "impl-claude-1", OPUS)
    lease_ref(project, instance_ref("impl-claude-1"))
    card = held(project, fake_trello, "impl-claude-1")
    before = (project.refs.read(card_ref(card["id"])).oid, project.refs.read(instance_ref("impl-claude-1")).oid)
    monkeypatch.chdir(project.paths.repo)
    argv = [card["shortLink"] if word == "Ab12Cd34" else word for word in argv]
    assert cli.main(argv) == Status.USAGE_ERROR.exit_code
    assert messages.RELEASE_NO_CARD in capsys.readouterr().err
    after = (project.refs.read(card_ref(card["id"])).oid, project.refs.read(instance_ref("impl-claude-1")).oid)
    assert after == before


def test_cli_reset_frees_the_card(project, fake_trello, monkeypatch, capsys):
    """Release F§6 and F§8 test 20."""
    from kankan import cli
    instances.create(project, "impl-claude-1", OPUS)
    lease_ref(project, instance_ref("impl-claude-1"))
    card = held(project, fake_trello, "impl-claude-1")
    monkeypatch.chdir(project.paths.repo)
    assert cli.main(["reset", card["shortLink"]]) == 0
    assert f"freed {card['shortLink']} from impl-claude-1" in capsys.readouterr().out
    assert record_of(project, card["id"]).holder is None
    assert project.refs.read(instance_ref("impl-claude-1")).meta["session"] is None
    assert cli.main(["claims"]) == 0


def test_recover_kill_rechecks_lease_after_resolving_tmux_target(project, tmux_server, monkeypatch):
    from kankan import tmux_names

    name = "impl-claude-1"
    instances.create(project, name, OPUS)
    lease_ref(project, instance_ref(name))
    session = tmux_names.session_name(project.settings, project.paths.project, name)
    tmux_server.new_session(session, str(project.paths.repo), ["sleep", "600"])
    tmux_server.set_option(session, tmux_names.REPO_OPTION, str(project.paths.repo))
    original_run = tmux_server.run
    replacement = []

    def run(args, *rest, **kwargs):
        result = original_run(args, *rest, **kwargs)
        if "list-sessions" in args and not replacement:
            replacement.append(lease_ref(project, instance_ref(name)))
        return result

    monkeypatch.setattr(tmux_server, "run", run)
    with pytest.raises(KankanError) as err:
        admin.instance_recover(project, name, kill=True, tmux=tmux_server)
    assert err.value.status == Status.INELIGIBLE
    assert tmux_server.has_session(session)
    assert project.refs.read(instance_ref(name)).oid == replacement[0]


def test_recover_pins_tmux_session_when_name_is_reused(project, tmux_server, monkeypatch):
    from kankan import tmux_names

    name = "impl-claude-1"
    instances.create(project, name, OPUS)
    lease_ref(project, instance_ref(name))
    session = tmux_names.session_name(project.settings, project.paths.project, name)

    def start():
        tmux_server.new_session(session, str(project.paths.repo), ["sleep", "600"])
        tmux_server.set_option(session, tmux_names.REPO_OPTION, str(project.paths.repo))

    start()
    other = "keeps-tmux-running"
    tmux_server.new_session(other, str(project.paths.repo), ["sleep", "600"])
    original_run = tmux_server.run
    replaced = False

    def run(args, *rest, **kwargs):
        nonlocal replaced
        if args[0] == "kill-session" and not replaced:
            original_run(["kill-session", "-t", f"={session}"])
            start()
            replaced = True
        return original_run(args, *rest, **kwargs)

    monkeypatch.setattr(tmux_server, "run", run)
    assert admin.instance_recover(project, name, kill=True, tmux=tmux_server)["killed"]
    assert replaced and tmux_server.has_session(session)
