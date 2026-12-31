"""Question cards in implementation instances (workflow technical §11): the checkout reset at every question card, the
conversation, the turns, the commit check, `Question done`, the handoff and the conversion, the removed `question`
label and the restarts (workflow functional §15 tests 19, 21, 32)."""
import pytest

from kankan import gitutil
from kankan import activation, costs, instancestate, qa, worktrees
from tests.agent_helpers import Agents, configure, record_of
from tests.helpers import bind_project


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=False)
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
    from kankan import ibranches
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
    from kankan import checklists
    checklists.ensure_items(project.board, project.board.card(card["id"], LIVE), checklists.USER_COMMANDS,
                            [(checklists.QUESTION_DONE, False)])


def test_make_task_keeps_instance_and_conversation(project, fake, agents):
    """Workflow T§11.6, F§15 test 19 (its report part): `make-task` turns the question into a task of the same
    instance: the `question` label and `Question done` removed, the card branch created from the integration branch
    and checked out in the same worktree, the implementer label, ``claim_order``; the agent commits the file and sends
    the card to review."""
    from kankan.boardreader import LIVE
    from kankan import checklists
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
    type_label = next(label["id"] for label in fake.state["labels"].values() if label["name"] == f"impl: {agent.lease.type}")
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
    from kankan import messages, qa_answer
    card = question_card(project, fake)
    agent = agents.activate(card, "impl", kind="question")
    task = agent.state().task
    integration = task["integration"]
    qa.first(project, agent.lease, task)
    error = project.cfg.labels["error"]
    text = messages.QA_COMMITTED.format(instance=agent.instance)

    def reports():
        found = [comment for comment in fake.card_comments(card["id"]) if comment.startswith(text)]
        assert all(comment.count("@boardowner") == 1 for comment in found)
        return len(found)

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



def test_first_turn_and_pending_inputs_read_card_and_comments_once(project, fake, agents):
    """board-reads T§9.2 and F§4 test 2: ``qa.first`` and the replies' collection read the card and its comments in
    one request."""
    card = question_card(project, fake)
    fake.user_comment(card["id"], "and X?")
    agent = agents.activate(card, "impl", kind="question")

    def reads(since):
        rows = fake.request_params[since:]
        return [(p, q.get("actions")) for m, p, q in rows if m == "GET" and p.startswith(f"/1/cards/{card['id']}")]
    since = len(fake.request_params)
    token = qa.first(project, agent.lease, agent.state().task)
    assert reads(since) == [(f"/1/cards/{card['id']}", "commentCard")]
    agent.ok("answer", "--turn", token, "X is fine.")
    later = fake.user_comment(card["id"], "and Y?")["id"]
    since = len(fake.request_params)
    inputs = qa.pending_inputs(project, card["id"], agent.state().task["conversation"])
    assert inputs.comments == [later] and reads(since) == [(f"/1/cards/{card['id']}", "commentCard")]

# ---------------------------------------------------------------------- the launcher (in-process, virtual time)

@pytest.fixture
def lproject(git_repo, fake_trello, monkeypatch, virtual_time):
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=False, ready_settle_seconds=2,
                              wait_poll_seconds=5, poll_seconds=5, idle_ready_minutes=1)
    configure(project, monkeypatch)
    return project


@pytest.fixture
def launcher(lproject):
    from tests.launcher_fakes import make_launcher, release
    made = make_launcher(lproject, "impl-claude-1")
    yield made
    release(lproject, made)


PROMPTS = ("Run the current kankan task", "New input on the card", "The user removed")


def held_question(project, fake, launcher, monkeypatch, name="Why?"):
    """A question card the launcher activated and whose agent took the prompt (working); returns the card and the
    in-process agent of the launcher's instance."""
    from kankan.refstore import card_ref
    from kankan.cards import Record
    from tests.agent_helpers import CLAUDE, Agent
    from tests.launcher_fakes import run_steps
    card = question_card(project, fake, name)
    with_question_done(project, card)
    record = Record(card=card["id"], short=card["shortLink"], stage="impl", kind="question", holder=launcher.instance,
                    holder_type=CLAUDE, assignment=card["id"][-16:].rjust(16, "0"), held="assigned")
    project.refs.create(card_ref(card["id"]), project.refs.write_blob(record.to_dict()))

    def react(text):
        if text.startswith(PROMPTS):
            launcher.tmux.show("working")
    launcher.tmux.on_paste = react
    launcher.fresh_agent = True
    run_steps(launcher, 6)
    assert launcher.state == "working" and launcher.task["card"] == card["id"], launcher.state
    return card, Agent(Agents(project, fake, monkeypatch), launcher.lease)


def answered_and_waiting(launcher, agent, text="It works like this."):
    from tests.launcher_fakes import run_steps
    agent.ok("answer", "--turn", agent.ok("task")["turn"], text)
    run_steps(launcher, 1)
    launcher.tmux.show("ready")
    run_steps(launcher, 2)
    assert launcher.state == "waiting_human"


def tick(fake, card_id, name):
    item = next(item for checklist in fake.state["checklists"].values() if checklist["idCard"] == card_id
                for item in checklist["checkItems"] if item["name"] == name)
    fake.user_tick_check_item(card_id, item["id"])


def test_question_done_while_working_goes_closing_then_idle(lproject, fake, launcher, monkeypatch):
    """Workflow T§11.6, F§15 test 1 (its end): `Question done` ticked while the holder waits for the user: the card goes
    to the top of `Done`, its record and conversation deleted, the instance idle; ticked while the agent works: the
    same, the instance `closing` until its screen is ready, then idle."""
    from kankan import checklists
    from tests.launcher_fakes import run_steps
    project = lproject
    done_list = project.cfg.lists["done"]
    earlier = fake.add_card(done_list, "earlier")
    card, agent = held_question(project, fake, launcher, monkeypatch)
    conversation = launcher.task["conversation"]
    answered_and_waiting(launcher, agent)
    tick(fake, card["id"], checklists.QUESTION_DONE)
    run_steps(launcher, 6)
    assert launcher.state == "idle" and launcher.task is None
    assert record_of(project, card["id"]) is None and conversation not in qa.conversations(project.paths)
    in_done = sorted((c for c in fake.state["cards"].values() if c["idList"] == done_list), key=lambda c: c["pos"])
    assert [c["id"] for c in in_done] == [card["id"], earlier["id"]]

    second, agent = held_question(project, fake, launcher, monkeypatch, "Another?")
    conversation = launcher.task["conversation"]
    assert launcher.tmux.pastes[-1] == activation.task_prompt("impl")
    tick(fake, second["id"], checklists.QUESTION_DONE)
    run_steps(launcher, 6)
    assert launcher.state == "closing" and launcher.task is None
    assert record_of(project, second["id"]) is None and conversation not in qa.conversations(project.paths)
    assert fake.card_list(second["id"]) == done_list
    code, envelope = agent.run("answer", "--turn", "0" * 16, "late")
    assert envelope["status"] in ("no_work", "not_owner")
    launcher.tmux.show("ready")
    run_steps(launcher, 2)
    assert launcher.state == "idle"


def test_label_removed_while_held_prompts_handoff(lproject, fake, launcher, monkeypatch):
    """Workflow T§11.3, §11.6, F§15 test 19: the `question` label removed while the holder waits: noted in `task` and
    the agent prompted to hand off; its `handoff` posts the summary and sends the card to `Analysis` as a task."""
    from kankan import messages
    from tests.launcher_fakes import run_steps
    project = lproject
    card, agent = held_question(project, fake, launcher, monkeypatch)
    answered = agent.ok("task")["turn"]
    answered_and_waiting(launcher, agent)
    fake.user_label(card["id"], project.cfg.labels["question"], add=False)
    run_steps(launcher, 6)
    assert launcher.tmux.pastes[-1] == messages.QA_LABEL_REMOVED_PROMPT and launcher.state == "working"
    data = agent.ok("task")
    assert data["question_label_removed"] is True and data["turn"] != answered  # a turn of its own
    run_steps(launcher, 6)
    assert launcher.tmux.pastes.count(messages.QA_LABEL_REMOVED_PROMPT) == 1  # prompted once
    result = agent.ok("handoff", "--turn", data["turn"], "Implement X as discussed.")
    assert result["stage"] == "analysis"
    run_steps(launcher, 2)
    assert launcher.state == "closing" and launcher.task is None
    record = record_of(project, card["id"])
    assert (record.kind, record.stage, record.holder, record.conversation) == ("task", "analysis", None, None)
    assert fake.card_list(card["id"]) == project.cfg.lists["analysis"]
    assert [c for c in fake.card_comments(card["id"]) if c.startswith("Implement X as discussed.")]
    assert fake.state["cards"][card["id"]]["name"] == "Why?"  # the status prefix removed


def test_label_removed_while_working_prompts_once_the_agent_waits(lproject, fake, launcher, monkeypatch):
    """Workflow F§7, T§11.3 (review fix 1b): a label removed while the agent works is noted in `task` at once; the
    prompt waits until the agent waits for the user, then comes once, in a new turn."""
    from kankan import messages
    from tests.launcher_fakes import run_steps
    project = lproject
    card, agent = held_question(project, fake, launcher, monkeypatch)
    pastes = len(launcher.tmux.pastes)
    fake.user_label(card["id"], project.cfg.labels["question"], add=False)
    run_steps(launcher, 6)
    assert len(launcher.tmux.pastes) == pastes and launcher.state == "working"
    assert agent.ok("task")["question_label_removed"] is True
    agent.ok("answer", "--turn", agent.ok("task")["turn"], "It works like this.")
    run_steps(launcher, 1)
    launcher.tmux.show("ready")
    # The next poll can deliver the deferred prompt as soon as the agent waits.
    run_steps(launcher, 6)
    assert launcher.tmux.pastes[-1] == messages.QA_LABEL_REMOVED_PROMPT and launcher.state == "working"
    assert launcher.tmux.pastes.count(messages.QA_LABEL_REMOVED_PROMPT) == 1


def test_label_removed_confirmation_answer_is_accepted(lproject, fake, launcher, monkeypatch):
    """Workflow F§7 (review fix 1a): an ambiguous request: the prompted agent asks for confirmation with `answer` in
    the prompt's new turn, which is accepted and makes the instance wait again; it is not prompted a second time."""
    from kankan import messages
    from tests.launcher_fakes import run_steps
    project = lproject
    card, agent = held_question(project, fake, launcher, monkeypatch)
    answered_and_waiting(launcher, agent)
    fake.user_label(card["id"], project.cfg.labels["question"], add=False)
    run_steps(launcher, 6)
    answered_and_waiting(launcher, agent, "Do you mean X or Y?")
    assert [c for c in fake.card_comments(card["id"]) if c.startswith("Do you mean X or Y?")]
    run_steps(launcher, 12)
    assert launcher.state == "waiting_human"
    assert launcher.tmux.pastes.count(messages.QA_LABEL_REMOVED_PROMPT) == 1
    fake.user_comment(card["id"], "X.")
    run_steps(launcher, 6)
    assert launcher.tmux.pastes[-1] == messages.QA_TURN_PROMPT


def test_label_removed_unheld_dispatcher_moves_without_summary(project, fake):
    """Workflow T§11.6, F§15 test 19 (its unheld part): the dispatcher moves an unheld question card whose `question`
    label was removed to `Analysis` with its comment, without summary; `Question done` removed, the record a task and
    the conversation ended."""
    from kankan.boardreader import LIVE
    from kankan import checklists, dispatcher, messages
    from kankan.cards import Record
    from tests.agent_helpers import write_record
    card = fake.add_card(project.cfg.lists["impl"], "Why?")
    with_question_done(project, card)
    conversation = "0123456789abcdef"
    write_record(project, card["id"], Record(card=card["id"], short=card["shortLink"], stage="impl", kind="question",
                                             conversation=conversation))
    qa.write_turn(project.paths, conversation, {"token": "a" * 16})

    class Starts(list):
        def __call__(self, project, name):
            return True
    report = dispatcher.cycle(project, start=Starts())
    assert (card["id"], "question_label_removed:analysis") in report.unheld
    assert fake.card_list(card["id"]) == project.cfg.lists["analysis"]
    comments = fake.card_comments(card["id"])
    assert any(c.startswith(messages.QUESTION_LABEL_REMOVED) for c in comments)
    assert not any("`kankan:qh-" in c for c in comments)
    record = record_of(project, card["id"])
    assert (record.kind, record.conversation, record.handoff) == ("task", None, None)
    assert checklists.find(project.board.card(card["id"], LIVE), checklists.USER_COMMANDS,
                           checklists.QUESTION_DONE) is None
    assert qa.conversations(project.paths) == []


def test_new_input_while_waiting_starts_the_next_turn(lproject, fake, launcher, monkeypatch):
    """Workflow T§11.3: a board member's comment while the holder waits starts the next turn with the short prompt,
    confirmed, then "forwarded to the agent" (op-id ``fwd-<conversation>-<turn>``); a comment while the agent works
    waits for the turn's end; the commit check runs when the agent's turn ends."""
    from kankan import messages
    from tests.launcher_fakes import run_steps
    project = lproject
    card, agent = held_question(project, fake, launcher, monkeypatch)
    first_turn = agent.ok("task")["turn"]
    early = fake.user_comment(card["id"], "also Y?")["id"]  # while working: no new turn yet
    run_steps(launcher, 6)
    assert agent.ok("task")["turn"] == first_turn
    answered_and_waiting(launcher, agent)
    assert launcher.load().turn_ended_at is not None  # agents T§5.7: the answered turn's end is recorded
    run_steps(launcher, 6)
    assert launcher.tmux.pastes[-1] == messages.QA_TURN_PROMPT and launcher.state == "working"
    data = agent.ok("task")
    assert data["turn"] != first_turn
    assert [c["id"] for c in data["comments"] if c.get("new")] == [early]
    conversation = launcher.task["conversation"]
    assert any(c.endswith(f"`kankan:fwd-{conversation}-{data['turn']}`") and c.startswith(messages.FORWARDED)
               for c in fake.card_comments(card["id"]))
    agent.commit("stray.txt", "x\n")
    launcher.tmux.show("ready")
    run_steps(launcher, 2)
    assert project.cfg.labels["error"] in fake.state["cards"][card["id"]]["idLabels"]
    assert any(c.startswith(messages.QA_COMMITTED.format(instance=launcher.instance))
               for c in fake.card_comments(card["id"]))


def test_make_task_signal_keeps_the_launcher_working_in_the_same_conversation(lproject, fake, launcher, monkeypatch):
    from tests.launcher_fakes import run_steps
    project = lproject
    card, agent = held_question(project, fake, launcher, monkeypatch)
    pastes = len(launcher.tmux.pastes)
    agent.ok("make-task", "--turn", agent.ok("task")["turn"])
    run_steps(launcher, 3)
    assert launcher.state == "working" and launcher.task["kind"] == "task"
    assert launcher.task["branch"] == record_of(project, card["id"]).branch
    assert len(launcher.tmux.pastes) == pastes  # no new conversation, no prompt


def restarted(project, old):
    """A new launcher of the same instance (a restart): it occupies the instance again and resumes its card."""
    from tests.launcher_fakes import FakeTmux
    from kankan import instances
    from kankan.launcher import Launcher
    instances.release(project, old.lease)
    old.lease = None
    new = Launcher(project, FakeTmux(), old.instance)
    new.lease = instances.occupy(project, old.instance)
    new.pane, new.session, new.settled = "%1", f"kk-{old.instance}", True
    new.resume_held()
    return new


def test_restart_completes_the_journal_and_waits_or_prompts(lproject, fake, launcher, monkeypatch):
    """Workflow T§11.7: a restarted launcher completes an answer left in its journal and waits without prompting the
    agent when the latest answer covers every input; with an uncovered input it starts a new turn with the task
    prompt."""
    from kankan import faults
    from kankan import instances
    project = lproject
    card, agent = held_question(project, fake, launcher, monkeypatch)
    token = agent.ok("task")["turn"]
    monkeypatch.setenv("KANKAN_FAULT", "v2_qa_after_part")
    long = (("word " * 199 + "word") + "\n\n") * 40
    from kankan import qa_answer
    holding = qa_answer.Holding(project, launcher.lease, agent.state().task)
    with pytest.raises(faults.SimulatedCrash):
        qa_answer.run(holding, token, long, "answer")
    monkeypatch.delenv("KANKAN_FAULT")
    new = restarted(project, launcher)
    try:
        assert new.resume_state == "waiting_human" and new.writes == []
        parts = [c for c in fake.card_comments(card["id"]) if "`kankan:qa-" in c]
        assert [c.split("\n", 1)[0] for c in parts] == ["1/3", "2/3", "3/3"]
        later = fake.user_comment(card["id"], "and Z?")["id"]
        again = restarted(project, new)
        new = again
        assert again.resume_state == "working"
        assert [w.text for w in again.writes] == [activation.task_prompt("impl")]
        turn = qa.read_turn(project.paths, again.task["conversation"])
        assert turn["inputs"]["comments"] == [later] and turn["token"] != token
    finally:
        if new.lease is not None:
            instances.release(project, new.lease)
            new.lease = None


def test_question_done_waits_for_a_journal_hit_by_a_trello_error(lproject, fake, launcher, monkeypatch):
    """Review fix 3: `Question done` while an answer's journal cannot be completed (a Trello error at a part) leaves
    the card in `Implementation` and retries at the next board check; the parts are all posted before the move."""
    from kankan import faults
    from kankan.errors import KankanError, Status
    from kankan import checklists, qa_answer
    from tests.launcher_fakes import run_steps
    project = lproject
    card, agent = held_question(project, fake, launcher, monkeypatch)
    token = agent.ok("task")["turn"]
    long = (("word " * 199 + "word") + "\n\n") * 40
    monkeypatch.setenv("KANKAN_FAULT", "v2_qa_after_part")
    with pytest.raises(faults.SimulatedCrash):
        qa_answer.run(qa_answer.Holding(project, launcher.lease, agent.state().task), token, long, "answer")
    monkeypatch.delenv("KANKAN_FAULT")
    real = project.trello.comment_once

    def failing(card_id, text, op_id):
        raise KankanError(Status.TRELLO_ERROR, "boom")
    monkeypatch.setattr(project.trello, "comment_once", failing)
    tick(fake, card["id"], checklists.QUESTION_DONE)
    run_steps(launcher, 6)
    assert fake.card_list(card["id"]) == project.cfg.lists["impl"] and launcher.task is not None
    monkeypatch.setattr(project.trello, "comment_once", real)
    run_steps(launcher, 6)
    assert fake.card_list(card["id"]) == project.cfg.lists["done"] and launcher.task is None
    parts = [c for c in fake.card_comments(card["id"]) if "`kankan:qa-" in c]
    assert [c.split("\n", 1)[0] for c in parts] == ["1/3", "2/3", "3/3"]


def test_make_task_clears_disposable_checkout_before_publishing_conversion(project, fake, agents, monkeypatch):
    from kankan import faults

    card = question_card(project, fake)
    agent = agents.activate(card, "impl", kind="question")
    token = qa.first(project, agent.lease, agent.state().task)
    monkeypatch.setenv("KANKAN_FAULT", "v2_qa_after_make_task_tx")
    with pytest.raises(faults.SimulatedCrash):
        agent.run("make-task", "--turn", token)
    assert record_of(project, card["id"]).kind == "task"
    assert worktrees.current_branch(agent.worktree) is not None
    assert agent.state().question_checkout is False


@pytest.mark.parametrize("names", [("integration:bad name",), ("integration:release-a", "integration:release-b")])
def test_make_task_rejects_problematic_integration_labels(project, fake, agents, names):
    card = question_card(project, fake)
    agent = agents.activate(card, "impl", kind="question")
    token = qa.first(project, agent.lease, agent.state().task)
    for name in names:
        fake.user_label(card["id"], fake.add_label(project.cfg.board_id, name, "purple")["id"])
    _, result = agent.run("make-task", "--turn", token)
    assert result["status"] == "needs_reconciliation"
    assert record_of(project, card["id"]).kind == "question"
    assert worktrees.current_branch(agent.worktree) is None


def test_question_first_turn_retries_before_pasting(lproject, fake, launcher, monkeypatch):
    from kankan.errors import KankanError, Status
    from tests.launcher_fakes import run_steps

    original = qa.first

    def unavailable(*args, **kwargs):
        raise KankanError(Status.NETWORK_ERROR, "first turn unavailable")

    monkeypatch.setattr(qa, "first", unavailable)
    _, agent = held_question(lproject, fake, launcher, monkeypatch)
    assert not launcher.tmux.pastes
    assert agent.state().task.get("turn") is None
    monkeypatch.setattr(qa, "first", original)
    run_steps(launcher, 10)
    assert launcher.tmux.pastes == [activation.task_prompt("impl")]
    assert agent.ok("task")["turn"]


def test_unconfirmed_question_label_prompt_is_retried_on_restart(lproject, fake, launcher, monkeypatch):
    from kankan import messages
    from tests.launcher_fakes import make_launcher, release, run_steps

    card, agent = held_question(lproject, fake, launcher, monkeypatch)
    answered_and_waiting(launcher, agent)
    launcher.tmux.on_paste = lambda _: None
    fake.user_label(card["id"], lproject.cfg.labels["question"], add=False)
    for _ in range(10):
        run_steps(launcher, 1)
        if launcher.tmux.pastes[-1] == messages.QA_LABEL_REMOVED_PROMPT:
            break
    assert launcher.tmux.pastes[-1] == messages.QA_LABEL_REMOVED_PROMPT
    previous = launcher.load()
    release(lproject, launcher)
    restarted = make_launcher(lproject, launcher.instance, state=None)
    try:
        restarted.resume_held(previous)
        restarted.set_state(restarted.resume_state)
        restarted.tmux.on_paste = lambda _: restarted.tmux.show("working")
        run_steps(restarted, 10)
        assert any(messages.QA_LABEL_REMOVED_PROMPT in text for text in restarted.tmux.pastes)
        assert restarted.load().task["label_prompted"] is True
    finally:
        release(lproject, restarted)


def test_failed_next_question_turn_on_resume_is_retried_before_prompt(lproject, fake, launcher, monkeypatch):
    from kankan.errors import KankanError, Status
    from tests.launcher_fakes import make_launcher, release, run_steps

    card, agent = held_question(lproject, fake, launcher, monkeypatch)
    answered_and_waiting(launcher, agent)
    fake.user_comment(card["id"], "One more question.")
    previous = launcher.load()
    release(lproject, launcher)
    restarted = make_launcher(lproject, launcher.instance, state=None)
    original = qa.start_turn

    def unavailable(*args, **kwargs):
        raise KankanError(Status.NETWORK_ERROR, "next turn unavailable")

    try:
        monkeypatch.setattr(qa, "start_turn", unavailable)
        restarted.resume_held(previous)
        restarted.set_state(restarted.resume_state)
        run_steps(restarted, 2)
        assert restarted.tmux.pastes == []
        monkeypatch.setattr(qa, "start_turn", original)
        restarted.tmux.on_paste = lambda _: restarted.tmux.show("working")
        run_steps(restarted, 12)
        assert restarted.tmux.pastes == [activation.task_prompt("impl")]
        assert restarted.load().task["turn"] != previous.task["turn"]
    finally:
        release(lproject, restarted)


def test_hold_during_question_turn_preparation_stops_task_prompt(lproject, fake, launcher, monkeypatch):
    from kankan.cards import Record
    from kankan.refstore import card_ref
    from tests.agent_helpers import CLAUDE, write_record
    from tests.launcher_fakes import run_steps

    card = question_card(lproject, fake)
    write_record(lproject, card["id"], Record(card=card["id"], short=card["shortLink"], stage="impl", kind="question",
                                           holder=launcher.instance, holder_type=CLAUDE, assignment="a" * 16,
                                           held="assigned"))
    first = qa.first

    def prepare(*args, **kwargs):
        token = first(*args, **kwargs)
        fake.user_label(card["id"], lproject.cfg.labels["hold"])
        return token

    monkeypatch.setattr(qa, "first", prepare)
    launcher.fresh_agent = True
    run_steps(launcher, 3)
    assert launcher.tmux.pastes == []
    assert lproject.refs.read(card_ref(card["id"])).meta.get("holder") is None


# ---------------------------------------------------------------------- the token count (card-cost T§7.1)

def test_question_done_is_a_finish(lproject, fake, launcher, monkeypatch):
    from kankan import checklists
    from tests.launcher_fakes import run_steps
    card, agent = held_question(lproject, fake, launcher, monkeypatch)
    answered_and_waiting(launcher, agent)
    assert costs.load(lproject.paths, card["id"])["finishes"] == []  # an answer is no finish
    tick(fake, card["id"], checklists.QUESTION_DONE)
    run_steps(launcher, 6)
    ledger = costs.load(lproject.paths, card["id"])
    [finish] = ledger["finishes"]
    assert finish["state"] == "due"
    assert [h["row"] for h in ledger["holdings"]] == ["question"]


def test_question_done_without_a_record_is_a_finish(project, fake):
    """A question card nobody holds has no record: the time of its finish identifies it, reported once."""
    from kankan import checklists, dispatcher
    card = question_card(project, fake)
    with_question_done(project, card)
    task = {"card": card["id"], "short": card["shortLink"], "assignment": "a" * 16, "kind": "question",
            "phase": "impl", "type": "claude-opus55-medium", "worktree": str(project.paths.repo)}
    costs.begin(project.paths, task, "impl-claude-1", "claude", {})
    costs.end(project.paths, task, "impl-claude-1", "claude", tail=0)
    tick(fake, card["id"], checklists.QUESTION_DONE)
    report = dispatcher.cycle(project, start=lambda *args, **kwargs: None)
    assert (card["id"], "question_done") in report.unheld
    assert record_of(project, card["id"]) is None
    [finish] = costs.load(project.paths, card["id"])["finishes"]
    assert finish["key"] == f"question-{finish['at']}"
