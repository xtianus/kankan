"""Every path that ends an agent ends its partners first (strong-weak T§6.4): the launcher at the end of a task, at
shutdown and at start, recovery of a dead instance, `stop-all`, `reconcile --fix` and `destroy`."""
import pytest

from kankan import instances, partners
from tests.helpers import bind_project
from tests.launcher_fakes import make_launcher, release
from tests.partner_helpers import ended, fake_attempt


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    return bind_project(git_repo, fake_trello, monkeypatch, normalization=False)


@pytest.fixture
def launcher(project):
    made = make_launcher(project, "impl-claude-1")
    yield made
    release(project, made)


def test_end_task_ends_the_task_partners_and_deletes_their_directory(project, launcher):
    process, folder = fake_attempt(project.paths, "impl-claude-1", "t-0")
    other, kept = fake_attempt(project.paths, "impl-claude-1", "t-other")
    launcher.task = {"id": "t-0", "card": "c0", "phase": "impl"}
    launcher.end_task(clear_prefix=False)
    assert ended(process) and not folder.parent.exists()
    assert not ended(other, 0.2) and kept.exists()  # another task's attempt is not the ended task's
    partners.end_attempts(project.paths, "impl-claude-1")
    assert ended(other)


def test_shutdown_ends_every_partner_of_the_instance_before_its_tree(project, launcher, monkeypatch):
    from kankan import procutil
    process, folder = fake_attempt(project.paths, "impl-claude-1", "t-0")
    order = []
    monkeypatch.setattr(partners, "end_attempts",
                        lambda paths, instance, *a, **k: order.append("partners") or {})
    monkeypatch.setattr(procutil, "terminate_agent_tree", lambda *a, **k: order.append("tree") or [])
    launcher.shutdown()
    assert order[:2] == ["partners", "tree"]
    monkeypatch.undo()
    partners.end_attempts(project.paths, "impl-claude-1")
    assert ended(process) and partners.read_attempt(folder)["status"] == "stopped"


def test_recovering_a_dead_instance_ends_its_partners_and_keeps_the_records(project):
    instances.create(project, "impl-claude-2", "claude-opus55-medium")
    process, folder = fake_attempt(project.paths, "impl-claude-2", "t-0")
    instances.recover_dead(project, "impl-claude-2", kill_alive=True)
    assert ended(process) and partners.read_attempt(folder)["status"] == "stopped"


def test_reconcile_and_destroy_end_the_partners_of_instances_that_no_longer_exist(project):
    process, folder = fake_attempt(project.paths, "impl-claude-9", "t-0")
    survivor, kept = fake_attempt(project.paths, "impl-claude-1", "t-0")
    assert partners.remove_orphans(project.paths, ["impl-claude-1"]) == ["impl-claude-9"]
    assert ended(process) and not folder.parent.parent.exists()
    assert not ended(survivor, 0.2) and kept.exists()
    assert partners.remove_orphans(project.paths, []) == ["impl-claude-1"]  # destroy: none exists any more
    assert ended(survivor)


def test_reconcile_fix_reports_the_partner_cleanup(project):
    from kankan import diag
    process, _ = fake_attempt(project.paths, "impl-claude-9", "t-0")
    issues = diag.reconcile(project, fix=True)
    assert ended(process)
    assert any(issue.kind == "partner_attempts_removed" and issue.subject == "impl-claude-9" and issue.fixed
               for issue in issues), issues


def test_end_task_clears_the_task_before_ending_its_attempts(project, launcher, monkeypatch):
    """A `partner start` waiting for the partner lock while the task ends finds no task: the state is cleared first."""
    from kankan import instancestate
    seen = []
    monkeypatch.setattr(partners, "end_attempts", lambda paths, instance, *a, **k: seen.append(
        instancestate.load_state(paths, instance).task) or {})
    launcher.task = {"id": "t-0", "card": "c0", "phase": "impl"}
    instancestate.update_state(project.paths, "impl-claude-1", lambda s: setattr(s, "task", dict(launcher.task)))
    launcher.end_task(clear_prefix=False)
    assert seen == [None]
