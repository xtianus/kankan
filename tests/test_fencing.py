"""Fencing of a pending integration by recovery or forced release (operations functional §10, case 12)."""
import pytest

from kankan import admin, faults
from kankan.refstore import card_ref, instance_ref
from tests.conftest import git
from tests.agent_helpers import Agents, configure, record_of
from tests.helpers import bind_project


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=False, test_command="")
    configure(project, monkeypatch)
    return project


@pytest.fixture
def ready_to_integrate(project, fake_trello, monkeypatch):
    agents = Agents(project, fake_trello, monkeypatch)
    try:
        card = fake_trello.add_card(project.cfg.lists["integration"], "Card")
        agent = agents.activate(card, "integration")
        tested = agent.commit("src/a.py", "a\n")
        agent.ok("task")
        agent.ok("sync")
        agent.ok("verify", "--tested", tested)
        yield card, agent, tested
    finally:
        agents.release_all()


def recover(project, instance):
    """What ``kankan instance recover`` writes, without its project lock: the instance ref's session replaced with
    ``null``. Used inside a command that holds the lock, where the real command would wait for it: the ref's
    ``Verify`` in the command's transaction is what fences a recover landing between its checks and its write."""
    ref = instance_ref(instance)
    current = project.refs.read(ref)
    meta = {key: value for key, value in current.meta.items() if key != "nonce"}
    meta["session"] = None
    assert project.refs.update(ref, project.refs.write_blob(meta), current.oid)


@pytest.mark.parametrize("when", ["before_command", "before_transaction"])
def test_recover_during_integrate_cannot_advance_branch(project, ready_to_integrate, monkeypatch, when):
    """Operations F§10 test 12: a recover before the command is ``not_owner`` at identification; one racing the
    command (here between its checks and its transaction) fails the transaction's `Verify` of the instance ref:
    ``not_owner``, the integration branch and the record unchanged."""
    card, agent, tested = ready_to_integrate
    tip = git(project.paths.repo, "rev-parse", "kankan-agents")
    record = project.refs.read(card_ref(card["id"])).oid
    if when == "before_command":
        assert admin.instance_recover(project, agent.instance)["cards"] == [card["id"]]
    else:
        real = faults.point

        def racing(name):
            if name == "v2_before_integrate_tx":
                recover(project, agent.instance)
            real(name)
        monkeypatch.setattr(faults, "point", racing)
    code, envelope = agent.run("integrate", "--tested", tested)
    assert code == 31 and envelope["status"] == "not_owner", envelope
    assert git(project.paths.repo, "rev-parse", "kankan-agents") == tip
    assert project.refs.read(card_ref(card["id"])).oid == record
    assert record_of(project, card["id"]).merge is None


def test_force_release_during_integrate_cannot_advance_branch(project, fake_trello, ready_to_integrate, monkeypatch):
    card, agent, tested = ready_to_integrate
    tip = git(project.paths.repo, "rev-parse", "kankan-agents")
    real = faults.point

    def release_before_commit(name):
        if name == "v2_before_integrate_tx":
            # Run the real release in-process to exercise the transaction fence at this boundary.
            assert admin.release_force(project, card["shortLink"], force=True)["old_holder"] == agent.instance
        real(name)

    monkeypatch.setattr(faults, "point", release_before_commit)
    code, envelope = agent.run("integrate", "--tested", tested)
    assert code == 31 and envelope["status"] == "not_owner", envelope
    assert git(project.paths.repo, "rev-parse", "kankan-agents") == tip
    record = record_of(project, card["id"])
    assert record.holder is None and record.merge is None
    assert project.refs.read(instance_ref(agent.instance)).meta["session"] is None
    assert fake_trello.card_list(card["id"]) == project.cfg.lists["integration"]
