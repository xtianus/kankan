"""Question cards in implementation instances (workflow technical §11): the checkout reset at every question card, the
conversation, the turns, the commit check, `Question done`, the handoff and the conversion, the removed `question`
label and the restarts (workflow functional §15 tests 19, 21, 32)."""
import pytest

from kankan import gitutil
from kankan.v2 import activation, instancestate, qa, worktrees
from tests.v2.agent_helpers import Agents, configure, record_of
from tests.v2.helpers import bind_project_v2


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    project = bind_project_v2(git_repo, fake_trello, monkeypatch, normalization=False)
    configure(project, monkeypatch)
    return project


@pytest.fixture
def fake(fake_trello):
    return fake_trello


@pytest.fixture
def agents(project, fake, monkeypatch):
    found = Agents(project, fake, monkeypatch)
    yield found
    found.release_all()


def tip(project, branch="kankan-agents"):
    return gitutil.rev(project.paths.repo, f"refs/heads/{branch}")


def head(worktree):
    return gitutil.out(worktree, ["rev-parse", "HEAD"])


def advance(project, branch="kankan-agents", name="later.txt"):
    """A commit on ``branch`` made in a temporary worktree of the main clone."""
    path = project.paths.repo.parent / f"wt-{name}"
    gitutil.out(project.paths.repo, ["worktree", "add", "-q", str(path), branch])
    (path / name).write_text("x\n")
    gitutil.out(path, ["add", name])
    gitutil.out(path, ["commit", "-q", "-m", f"add {name}"])
    gitutil.out(project.paths.repo, ["worktree", "remove", "--force", str(path)])
    return tip(project, branch)


def question_card(project, fake, name="Why?"):
    card = fake.add_card(project.cfg.lists["impl"], name, desc="How does it work?")
    fake.user_label(card["id"], project.cfg.labels["question"])
    return card


def test_checkout_reset_at_each_question_card(project, fake, agents):
    """Workflow T§11.1-§11.2: each question card starts on a detached checkout of its integration branch's tip, with a
    new conversation; the next question card discards what the previous one left (a commit, changes, untracked
    files), and so does the next task card."""
    first = question_card(project, fake)
    agent = agents.activate(first, "impl", kind="question")
    worktree = agent.worktree
    task = agent.state().task
    record = record_of(project, first["id"])
    assert qa.valid_conversation(record.conversation) and len(record.conversation) == 16
    assert task["conversation"] == record.conversation and task["integration"] == tip(project)
    assert task["integration_branch"] == "kankan-agents" and task["reflog"] == worktrees.reflog_length(worktree)
    assert head(worktree) == tip(project) and worktrees.current_branch(worktree) is None
    assert agent.state().question_checkout is True
    # the agent leaves a commit, a change and untracked and ignored files behind
    agent.commit("stray.txt", "stray\n")
    (worktree / "stray.txt").write_text("changed\n")
    (worktree / "untracked.txt").write_text("x\n")
    released = activation.release_active(project, agent.lease, first["id"], "test")
    assert released and record_of(project, first["id"]).conversation == record.conversation

    moved = advance(project)
    second = question_card(project, fake, "And this?")
    agents.activate(second, "impl", kind="question")
    task = agent.state().task
    assert head(worktree) == moved == task["integration"]
    assert worktrees.dirty_files(worktree) == [] and not (worktree / "untracked.txt").exists()
    assert not (worktree / "stray.txt").exists()
    assert task["conversation"] != record.conversation

    # a question card activated again starts a new conversation, the old directory discarded
    qa.write_turn(project.paths, task["conversation"], {"token": "a" * 16})
    assert qa.conversations(project.paths) == [task["conversation"]]
    activation.release_active(project, agent.lease, second["id"], "test")
    agents.activate(second, "impl", kind="question")
    assert agent.state().task["conversation"] != task["conversation"]
    assert task["conversation"] not in qa.conversations(project.paths)

    # the next task card discards the question checkout's leftovers too
    (worktree / "untracked.txt").write_text("x\n")
    activation.release_active(project, agent.lease, second["id"], "test")
    work = fake.add_card(project.cfg.lists["impl"], "Work")
    agents.activate(work, "impl")
    assert worktrees.dirty_files(worktree) == [] and agent.state().question_checkout is False
    assert worktrees.current_branch(worktree) == record_of(project, work["id"]).branch


def test_question_card_on_integration_branch_checkout(project, fake, agents):
    """Workflow F§15 test 32 (its question part): a question card labelled `integration:26-cms` is answered on a
    checkout of `26-cms`, created from the default integration branch when needed and owned by kankan."""
    from kankan.v2 import ibranches
    card = question_card(project, fake)
    label = fake.add_label(project.cfg.board_id, "integration:26-cms", "green")
    fake.user_label(card["id"], label["id"])
    assert tip(project, "26-cms") is None
    agent = agents.activate(card, "impl", kind="question")
    task = agent.state().task
    assert tip(project, "26-cms") == tip(project) and "26-cms" in ibranches.owned(project.refs)
    assert task["integration_branch"] == "26-cms" and task["integration"] == tip(project, "26-cms")
    assert head(agent.worktree) == tip(project, "26-cms")
    data = agent.ok("task")
    assert data["integration_branch"] == "26-cms" and data["integration"] == tip(project, "26-cms")
    assert data["branch"] is None
    record = record_of(project, card["id"])
    assert record.branch is None and record.label_snapshot is None  # no card branch: nothing recorded
    assert instancestate.load_state(project.paths, agent.instance).question_checkout is True
