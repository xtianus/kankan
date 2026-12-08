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


def with_question_done(project, card):
    from kankan.boardreader import LIVE
    from kankan.v2 import checklists
    checklists.ensure_items(project.trello, project.board.card(card["id"], LIVE), checklists.USER_COMMANDS,
                            [(checklists.QUESTION_DONE, False)])


def test_make_task_keeps_instance_and_conversation(project, fake, agents):
    """Workflow T§11.6, F§15 test 19 (its report part): `make-task` turns the question into a task of the same
    instance: the `question` label and `Question done` removed, the card branch created from the integration branch
    and checked out in the same worktree, the implementer label, ``claim_order``; the agent commits the file and sends
    the card to review."""
    from kankan.boardreader import LIVE
    from kankan.v2 import checklists
    card = question_card(project, fake)
    with_question_done(project, card)
    agent = agents.activate(card, "impl", kind="question")
    task = agent.state().task
    conversation = task["conversation"]
    token = qa.first(project, agent.lease, task)
    (agent.worktree / "notes.txt").write_text("x")
    code, envelope = agent.run("make-task", "--turn", token)
    assert envelope["status"] == "needs_action"  # the checkout must be clean
    (agent.worktree / "notes.txt").unlink()
    code, envelope = agent.run("make-task", "--turn", "0" * 16)
    assert envelope["status"] == "needs_action"  # not the current turn
    data = agent.ok("make-task", "--turn", token)
    record = record_of(project, card["id"])
    assert record.kind == "task" and record.conversation is None and record.holder == agent.instance
    assert record.branch == data["branch"] and record.branch.endswith(card["shortLink"])
    assert record.integration_branch == "kankan-agents" and record.label_snapshot == []
    assert record.implementer_type == agent.lease.type and record.claim_order is not None
    assert worktrees.current_branch(agent.worktree) == record.branch
    state = agent.state()
    assert state.task["kind"] == "task" and state.task["branch"] == record.branch and "turn" not in state.task
    assert state.question_checkout is False and state.signal["kind"] == "continue"
    raw = fake.state["cards"][card["id"]]
    assert project.cfg.labels["question"] not in raw["idLabels"]
    assert checklists.find(project.board.card(card["id"], LIVE), checklists.USER_COMMANDS,
                           checklists.QUESTION_DONE) is None
    type_label = next(label["id"] for label in fake.state["labels"].values() if label["name"] == agent.lease.type)
    assert type_label in raw["idLabels"]
    assert conversation not in qa.conversations(project.paths)
    assert agent.ok("task")["kind"] == "task"
    agent.commit("report.md", "The report.\n")
    agent.ok("done")
    assert record_of(project, card["id"]).stage == "review"
    assert fake.card_list(card["id"]) == project.cfg.lists["review"]


def test_committed_checkout_sets_error_and_next_card_discards(project, fake, agents):
    """Workflow F§15 test 21, T§11.5: a question agent that committed gets `Error` (cause ``qa_commit``) when its turn
    ends, one comment per conversation and HEAD; a commit amended, or reset away before the check, is still seen
    through the commit-creating reflog entries; the conversation goes on, and the next card's reset discards it."""
    from kankan.v2 import messages, qa_answer
    card = question_card(project, fake)
    agent = agents.activate(card, "impl", kind="question")
    task = agent.state().task
    integration = task["integration"]
    qa.first(project, agent.lease, task)
    error = project.cfg.labels["error"]
    text = messages.QA_COMMITTED.format(instance=agent.instance)

    def reports():
        return sum(comment.startswith(text) for comment in fake.card_comments(card["id"]))

    def turn_end():
        qa_answer.turn_ended(project, agent.lease, agent.state().task)

    turn_end()
    assert reports() == 0 and error not in fake.state["cards"][card["id"]]["idLabels"]
    agent.commit("stray.txt", "stray\n")
    turn_end()
    assert reports() == 1 and error in fake.state["cards"][card["id"]]["idLabels"]
    assert agent.state().label_causes[card["id"]][error]["cause"] == "qa_commit"
    turn_end()
    assert reports() == 1  # reported once
    gitutil.out(agent.worktree, ["commit", "-q", "--amend", "-m", "amended"])
    turn_end()
    assert reports() == 2  # another HEAD
    gitutil.out(agent.worktree, ["reset", "-q", "--hard", integration])
    turn_end()
    assert reports() == 2  # back at the integration commit, nothing new committed
    agent.commit("again.txt", "again\n")
    gitutil.out(agent.worktree, ["reset", "-q", "--hard", integration])
    turn_end()
    assert reports() == 3  # committed and reset away before the check: the reflog shows it
    assert record_of(project, card["id"]).holder == agent.instance  # the conversation goes on
    assert agent.state().task["conversation"] == task["conversation"]

    agent.commit("left.txt", "left\n")
    activation.release_active(project, agent.lease, card["id"], "test")
    following = question_card(project, fake, "Next?")
    agents.activate(following, "impl", kind="question")
    assert head(agent.worktree) == tip(project) and not (agent.worktree / "left.txt").exists()


def test_task_marks_the_turn_inputs_new(project, fake, agents):
    """Skills T§6, workflow T§11.3: `task` returns the turn and the integration commit, and marks the turn's inputs
    `new`, the same in every call of the turn; the next turn marks only its own inputs."""
    card = question_card(project, fake)
    asked = fake.user_comment(card["id"], "and X?")["id"]
    attached = fake.add_attachment(card["id"], "https://example.com/doc")["id"]
    agent = agents.activate(card, "impl", kind="question")
    token = qa.first(project, agent.lease, agent.state().task)
    for _ in range(2):
        data = agent.ok("task")
        assert data["turn"] == token and data["integration"] == agent.state().task["integration"]
        assert [(c["id"], c["new"]) for c in data["comments"] if c["role"] == "user"] == [(asked, True)]
        assert [(a["id"], a["new"]) for a in data["attachments"]] == [(attached, True)]
    agent.ok("answer", "--turn", token, "X is fine.")
    later = fake.user_comment(card["id"], "and Y?")["id"]
    inputs = qa.pending_inputs(project, card["id"], agent.state().task["conversation"])
    assert inputs.comments == [later] and inputs.attachments == []
    second = qa.start_turn(project, agent.lease, agent.state().task, inputs)
    data = agent.ok("task")
    assert data["turn"] == second
    assert [(c["id"], c["new"]) for c in data["comments"] if c["role"] == "user"] == [(asked, False), (later, True)]
    assert [c["role"] for c in data["comments"] if "X is fine." in c["text"]] == ["agent"]
