"""Integration branches end to end (workflow technical §14, §15): a merge request into an `integration:` branch is
implemented, integrated with its `Kankan-Merge-Request` trailer, published with ``push_main`` and its card branch
deleted with ``delete_card_branches``; a failed push is logged and commented, never undone."""
import os
import subprocess

from kankan import auditlog
from kankan.v2 import integrate
from kankan.v2.cards import AdminActor
from tests.conftest import git
from tests.v2.agent_helpers import CODEX, Agents, configure, record_of
from tests.v2.helpers import bind_project_v2, comments_with


def test_integration_branch_journeys(git_repo, fake_trello, monkeypatch, tmp_path):
    """Workflow F§15 tests 26, 27, 31."""
    project = bind_project_v2(git_repo, fake_trello, monkeypatch, normalization=False, test_command="",
                              push_main="yes", delete_card_branches="yes")
    configure(project, monkeypatch)
    fake = fake_trello
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    git(git_repo, "remote", "add", "origin", str(origin))
    git(git_repo, "checkout", "-q", "-b", "my-work", "main")
    (git_repo / "work.py").write_text("work\n")
    git(git_repo, "add", ".")
    git(git_repo, "commit", "-qm", "my work")
    git(git_repo, "checkout", "-q", "main")
    commit = git(git_repo, "rev-parse", "my-work")
    os.chdir(git_repo)
    card = integrate.merge_request(project, AdminActor(), "my-work", "26-cms")
    agents = Agents(project, fake, monkeypatch)
    try:
        implementer = agents.activate({"id": card.id, "shortLink": card.short}, "impl", kind="merge_request")
        assert implementer.ok("task")["merge_request"]["commit"] == commit
        git(implementer.worktree, "merge", "-q", "--no-ff", "--no-edit", commit)
        implementer.ok("done", "--skip-review")
        assert fake.card_list(card.id) == project.cfg.lists["integration"]
        branch = record_of(project, card.id).branch

        integrator = agents.activate({"id": card.id, "shortLink": card.short}, "integration",
                                     name="integration-codex-1", agent_type=CODEX, kind="merge_request")
        integrator.ok("task")
        integrator.ok("sync")
        tested = git(integrator.worktree, "rev-parse", "HEAD")
        assert integrator.ok("verify", "--tested", tested)["skipped"] is True
        data = integrator.ok("integrate", "--tested", tested)
        merge = data["merge"]
        assert data["integration_branch"] == "26-cms" and git(git_repo, "rev-parse", "26-cms") == merge
        assert git(git_repo, "rev-parse", "kankan-agents") != merge  # the default branch untouched
        message = git(git_repo, "log", "-1", "--format=%B", merge)
        assert f"Kankan-Card: {card.short}" in message and "Kankan-Merge-Request: my-work" in message
        assert git(origin, "rev-parse", "refs/heads/26-cms") == merge  # push_main
        integrator.ok("done")
        assert fake.card_list(card.id) == project.cfg.lists["done"] and record_of(project, card.id) is None
        assert git(git_repo, "rev-parse", "--verify", "-q", f"refs/heads/{branch}", check=False) == ""
        assert len(comments_with(fake, card.id, "integrated into `26-cms`")) == 1

        git(git_repo, "remote", "set-url", "origin", str(tmp_path / "missing.git"))
        task = fake.add_card(project.cfg.lists["integration"], "Task")
        second = agents.activate(task, "integration", name="integration-claude-1")
        second.commit("src/a.py", "a\n")
        second.ok("task")
        second.ok("sync")
        head = git(second.worktree, "rev-parse", "HEAD")
        second.ok("verify", "--tested", head)
        merge = second.ok("integrate", "--tested", head)["merge"]
        assert git(git_repo, "rev-parse", "kankan-agents") == merge  # never undone
        failed = [e for e in auditlog.read(project.paths) if e["event"] == "push_failed"]
        assert len(failed) == 1 and failed[0]["merge"] == merge and failed[0]["branch"] == "kankan-agents"
        assert len(comments_with(fake, task["id"], "`git push origin kankan-agents` failed")) == 1
        second.ok("done")
    finally:
        agents.release_all()
