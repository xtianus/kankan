"""A launcher's start with a held card and the robustness of the activation (review fixes of task 13): the after-lock
steps tolerate Trello failures and are retried live and after a restart (agents T§6.4); the implementer label is
added only by the activation that set ``implementer_type`` (workflow T§8.1); a restarted launcher writes ``starting``
with its task (derived ``working``, agents T§5.3); a resume finding a dirty worktree on another branch keeps the card
with `Error` and checks again once the `Error` is removed (workflow T§19.3; the fresh path is the instance block of
``test_dirty_worktree.py``). In-process with a fake tmux and virtual time."""
import math
from types import SimpleNamespace

import pytest

from kankan import gitutil
from kankan.errors import KankanError, Status
from kankan.refstore import card_ref
from kankan import activation, boardsettings, costs, forward, instances, instancestate, messages, notify, worktrees
from kankan.adapters import load_adapter
from kankan import launcher as launcher_mod
from kankan.cards import Record
from kankan.config import save_config
from kankan.launcher import Launcher
from tests.helpers import bind_project
from tests.fakes.fake_agent import devin_echo_rows
from tests.launcher_fakes import DraftTmux, FakeTmux, make_launcher, release, run_steps

CLAUDE = "claude-opus55-medium"
IMPL_CLAUDE = "impl: claude-opus55-medium"  # the implementer label (workflow T§8.1)
PROMPT = "Run the current kankan task (kankan-implementation skill)."


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch, virtual_time):
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=False, ready_settle_seconds=2,
                              wait_poll_seconds=5, poll_seconds=5, idle_ready_minutes=5)
    project.cfg.agents = {"phases": {phase: [{"type": CLAUDE, "max": 2}]
                                     for phase in ("analysis", "impl", "review", "integration")}}
    save_config(project.paths, project.cfg)
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "ok")
    return project


@pytest.fixture
def fake(fake_trello):
    return fake_trello


@pytest.fixture
def made(project):
    launchers = []
    yield launchers
    for launcher in launchers:
        release(project, launcher)


def record_of(project, card_id):
    value = project.refs.read(card_ref(card_id))
    return None if value is None else Record.from_blob(value.meta)


def reserve(project, card, instance, assignment, **fields):
    record = Record(card=card["id"], short=card["shortLink"], stage="impl", holder=instance, holder_type=CLAUDE,
                    assignment=assignment, held="assigned", **fields)
    current = project.refs.read(card_ref(card["id"]))
    oid = project.refs.write_blob(record.to_dict())
    if current is None:
        project.refs.create(card_ref(card["id"]), oid)
    else:
        assert project.refs.update(card_ref(card["id"]), oid, current.oid)


def activated(project, card, name="impl-claude-1", assignment="a" * 16, **fields):
    """``card`` activated by ``name``, whose launcher then disappears (its lease released)."""
    if project.refs.read(f"refs/agent-instances/{name}") is None:
        instances.create(project, name, CLAUDE)
    lease = instances.occupy(project, name)
    reserve(project, card, name, assignment, **fields)
    done = activation.activate(project, lease, card["id"], assignment)
    instances.release(project, lease)
    return done


def restarted(project, made, monkeypatch, name="impl-claude-1", tmux=None, adapter=None):
    """A launcher started through ``start()`` with a stand-in agent; ``seen["state"]`` is the instance state at the
    moment the agent is started."""
    monkeypatch.delenv("TMUX_PANE", raising=False)
    monkeypatch.setattr(launcher_mod.procutil, "set_child_subreaper", lambda: None)
    launcher = Launcher(project, tmux or FakeTmux(), name, adapter=adapter)
    seen = {}

    def spawn():
        seen["state"] = instancestate.load_state(project.paths, name)
        launcher.agent = SimpleNamespace(poll=lambda: None, pid=0)
        launcher.fresh_agent = True
        launcher.settled = True
    launcher.spawn_agent = spawn
    launcher.start()
    made.append(launcher)
    launcher.pane, launcher.session = "%1", f"kk-{name}"
    return launcher, seen


def label_names(fake, card_id):
    return [fake.state["labels"][l]["name"] for l in fake.state["cards"][card_id]["idLabels"]
            if l in fake.state["labels"]]


def claims(fake, card_id):
    return [text for text in fake.card_comments(card_id) if "started implementing" in text]


def failing(*args, **kwargs):
    raise KankanError(Status.NETWORK_ERROR, "Trello timed out")


def test_trello_failure_after_activation_keeps_the_task_and_retries(project, fake, made, monkeypatch):
    """Finding 1: the claim comment failing after the transaction does not strand the card: the launcher begins the
    task and sends the prompt, the task's ``after_lock`` keeps ``claim``, and the next board check posts it once.
    A members failure postpones the claim comment (members before the first comment)."""
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    launcher = make_launcher(project, "impl-claude-1")
    made.append(launcher)
    launcher.fresh_agent = True
    reserve(project, card, launcher.instance, "b" * 16)
    real = project.trello.comment_once
    monkeypatch.setattr(project.trello, "comment_once", failing)
    launcher.tmux.on_paste = lambda text: launcher.tmux.show("working") if text == PROMPT else None
    run_steps(launcher, 4)
    assert launcher.tmux.pastes == [PROMPT] and launcher.state == "working"
    assert record_of(project, card["id"]).held == "active"
    assert instancestate.load_state(project.paths, launcher.instance).task["after_lock"] == ["claim"]
    assert claims(fake, card["id"]) == []
    monkeypatch.setattr(project.trello, "comment_once", real)
    launcher.board_check(force=True)
    assert len(claims(fake, card["id"])) == 1
    assert instancestate.load_state(project.paths, launcher.instance).task["after_lock"] == []
    launcher.board_check(force=True)
    assert len(claims(fake, card["id"])) == 1

    other = fake.add_card(project.cfg.lists["impl"], "Members fail")
    instances.create(project, "impl-claude-2", CLAUDE)
    lease = instances.occupy(project, "impl-claude-2")
    reserve(project, other, lease.instance, "c" * 16)
    monkeypatch.setattr(notify, "ensure_members", failing)
    done = activation.activate(project, lease, other["id"], "c" * 16)
    instances.release(project, lease)
    assert done is not None and done.pending == ["members", "claim"]
    assert IMPL_CLAUDE in label_names(fake, other["id"])  # the label step is independent
    assert claims(fake, other["id"]) == []


def test_restart_reruns_the_after_lock_steps_and_writes_starting_with_its_task(project, fake, made, monkeypatch):
    """Findings 1 and 2: a launcher that crashed before the claim comment does it at its restart (``resume_held``),
    once; ``start()`` writes ``starting`` with the task already named, so the state says ``working`` while the agent
    starts (the dispatcher never sees the instance idle), and the prompt is sent alone once the agent is ready."""
    card = fake.add_card(project.cfg.lists["impl"], "Crash before the claim")
    real = project.trello.comment_once
    monkeypatch.setattr(project.trello, "comment_once", failing)
    done = activated(project, card)
    assert done is not None and done.pending == ["claim"]
    monkeypatch.setattr(project.trello, "comment_once", real)
    launcher, seen = restarted(project, made, monkeypatch)
    assert seen["state"].launcher_state == "starting" and seen["state"].state == "working"
    assert seen["state"].task["card"] == card["id"]
    assert len(claims(fake, card["id"])) == 1
    assert instancestate.load_state(project.paths, launcher.instance).task["after_lock"] == []
    launcher.tmux.on_paste = lambda text: launcher.tmux.show("working") if text == PROMPT else None
    run_steps(launcher, 4)
    assert launcher.tmux.pastes == [PROMPT] and launcher.state == "working"
    assert len(claims(fake, card["id"])) == 1


def test_implementer_label_removed_by_the_user_is_not_added_again(project, fake, made, monkeypatch):
    """Finding 5 (workflow T§8.1): the label is added by the activation that sets ``implementer_type``; after the
    user removed it, neither a restart of the holder nor a later activation of the card (back in Implementation with
    ``implementer_type`` kept) adds it again."""
    card = fake.add_card(project.cfg.lists["impl"], "Labelled once")
    done = activated(project, card)
    assert done.set_implementer and IMPL_CLAUDE in label_names(fake, card["id"])
    label_id = next(l for l in fake.state["cards"][card["id"]]["idLabels"] if fake.state["labels"][l]["name"] == IMPL_CLAUDE)
    fake.state["cards"][card["id"]]["idLabels"].remove(label_id)
    # a restart without a trace of the after-lock steps (an older state)
    instancestate.update_state(project.paths, "impl-claude-1", lambda state: state.task.pop("after_lock"))
    launcher, _ = restarted(project, made, monkeypatch)
    assert IMPL_CLAUDE not in label_names(fake, card["id"])
    assert len(claims(fake, card["id"])) == 1  # the claim comment is idempotent
    assert activation.release_active(project, launcher.held_lease, card["id"], "test")
    release(project, launcher)
    made.remove(launcher)

    again = activated(project, card, assignment="d" * 16, implementer_type=CLAUDE,
                      branch=record_of(project, card["id"]).branch)
    assert again is not None and not again.set_implementer
    assert IMPL_CLAUDE not in label_names(fake, card["id"])


def test_dirty_worktree_on_another_branch_holds_the_resume_until_the_error_is_removed(project, fake, made,
                                                                                       monkeypatch):
    """Finding 4, resume path (workflow T§19.3): a restarted launcher whose worktree has uncommitted changes on
    another branch than its card's sets `Error` with the comment, keeps the card and sends no prompt, checking again
    only when a board member removed the `Error`; then the card branch is checked out and the prompt sent once."""
    card = fake.add_card(project.cfg.lists["impl"], "Resume me")
    activated(project, card)
    worktree = project.paths.worktree_root / "impl-claude-1"
    branch = record_of(project, card["id"]).branch
    gitutil.out(worktree, ["checkout", "-q", "--detach"])
    (worktree / "left.txt").write_text("x")
    launcher, seen = restarted(project, made, monkeypatch)
    assert launcher.reconcile is not None and launcher.writes == []
    assert "Error" in label_names(fake, card["id"])
    comments = [text for text in fake.card_comments(card["id"]) if "is not resumed" in text]
    assert len(comments) == 1 and f"`{branch}`" in comments[0] and "`left.txt`" in comments[0]
    assert comments[0].count("@boardowner") == 1
    launcher.tmux.on_paste = lambda text: launcher.tmux.show("working") if text == PROMPT else None
    run_steps(launcher, 30)
    assert launcher.tmux.pastes == [] and launcher.state == "waiting_human"
    record = record_of(project, card["id"])
    assert record.holder == launcher.instance and record.held == "active"
    assert len([text for text in fake.card_comments(card["id"]) if "is not resumed" in text]) == 1
    (worktree / "left.txt").unlink()
    error = project.cfg.labels["error"]
    fake.state["cards"][card["id"]]["idLabels"].remove(error)
    run_steps(launcher, 10)
    assert worktrees.current_branch(worktree) == branch
    assert launcher.tmux.pastes == [PROMPT] and launcher.state == "working" and launcher.reconcile is None


def test_resume_refused_twice_comments_once_and_a_waiting_task_waits_again(project, fake, made, monkeypatch):
    """Round-2 minor fixes: the resume `Error`'s op-id names the holding, not the task ID, so a second restart before
    the `Error` is removed posts no second comment; once the worktree passes, a task that was `waitinguser` without
    new input re-enters ``waiting_human`` without a prompt (workflow T§19.3)."""
    card = fake.add_card(project.cfg.lists["impl"], "Waiting")
    activated(project, card)
    instancestate.update_state(project.paths, "impl-claude-1", lambda state: (
        setattr(state, "state", "waitinguser"), setattr(state, "launcher_state", "waiting_human")))
    worktree = project.paths.worktree_root / "impl-claude-1"
    gitutil.out(worktree, ["checkout", "-q", "--detach"])
    (worktree / "left.txt").write_text("x")
    first, _ = restarted(project, made, monkeypatch)
    assert first.reconcile is not None
    release(project, first)
    made.remove(first)
    instancestate.update_state(project.paths, "impl-claude-1", lambda state: (
        setattr(state, "state", "waitinguser"), setattr(state, "launcher_state", "waiting_human")))
    launcher, _ = restarted(project, made, monkeypatch)
    assert launcher.reconcile is not None and launcher.reconcile_waiting
    assert len([text for text in fake.card_comments(card["id"]) if "is not resumed" in text]) == 1
    run_steps(launcher, 5)
    (worktree / "left.txt").unlink()
    fake.state["cards"][card["id"]]["idLabels"].remove(project.cfg.labels["error"])
    run_steps(launcher, 10)
    assert launcher.reconcile is None and launcher.state == "waiting_human"
    assert launcher.tmux.pastes == [] and launcher.writes == []


def test_restart_reconciles_old_question_marker_for_converted_work(project, fake, made, monkeypatch):
    card = fake.add_card(project.cfg.lists["impl"], "Converted report")
    task = activated(project, card).task
    name = "impl-claude-1"

    def old_state(state):
        state.question_checkout = True
        state.task.update(kind="question", conversation="9" * 16, turn="a" * 16)

    instancestate.update_state(project.paths, name, old_state)
    report = project.paths.worktree_root / name / "report.md"
    report.write_text("keep this")
    launcher, _ = restarted(project, made, monkeypatch, name=name)
    assert launcher.task["id"] != task["id"]
    assert launcher.task["kind"] == "task" and "conversation" not in launcher.task and "turn" not in launcher.task
    assert launcher.load().question_checkout is False
    assert report.read_text() == "keep this"


def test_restart_finishes_integrated_card_without_a_done_skill(project, fake, made, monkeypatch):
    from tests.agent_helpers import Agents, configure

    configure(project, monkeypatch)
    agents = Agents(project, fake, monkeypatch)
    name = "integration-claude-1"
    card = fake.add_card(project.cfg.lists["integration"], "Integrated before restart")
    try:
        agent = agents.activate(card, "integration", name=name)
        agent.commit("README.md", "Documentation update.\n")
        tested = gitutil.rev(agent.worktree, "HEAD")
        agent.ok("task")
        agent.ok("sync")
        merge = agent.ok("integrate", "--tested", tested)["merge"]
    finally:
        agents.release_all()
    assert record_of(project, card["id"]).merge == merge
    launcher, _ = restarted(project, made, monkeypatch, name=name)
    run_steps(launcher, 5)
    assert fake.card_list(card["id"]) == project.cfg.lists["done"]
    assert record_of(project, card["id"]) is None
    assert launcher.tmux.pastes == []
    assert worktrees.current_branch(agent.worktree) is None


def test_restart_ends_the_partners_of_the_earlier_agent_before_resuming(project, fake, made, monkeypatch):
    """Strong-weak T§6.4: no partner of the earlier agent survives into the resumed task, whose new task id leaves
    the earlier attempt directories to be deleted; the partners' changes stay in the worktree."""
    from kankan import partners
    from tests.partner_helpers import ended, fake_attempt
    card = fake.add_card(project.cfg.lists["impl"], "Resumed with partners")
    activated(project, card)
    task_id = instancestate.load_state(project.paths, "impl-claude-1").task["id"]
    process, folder = fake_attempt(project.paths, "impl-claude-1", task_id)
    worktree = project.paths.worktree_root / "impl-claude-1"
    (worktree / "partner_change.py").write_text("x = 1\n")
    launcher, seen = restarted(project, made, monkeypatch)
    assert ended(process) and not partners.instance_dir(project.paths, "impl-claude-1").joinpath(task_id).exists()
    assert seen["state"].task["id"] != task_id
    assert (worktree / "partner_change.py").read_text() == "x = 1\n"


class DevinTmux(FakeTmux):
    """A restarted Devin pane: a new scrollback that starts with the earlier work, a ready composer, and the echo of
    each prompt submitted (the working screen). ``scrollback`` is what ``capture_history`` returns."""

    def __init__(self, layout="3000.18"):
        super().__init__("devin")
        self.layout = layout
        self.scrollback = ["Devin CLI", *devin_echo_rows("the earlier work of the previous pane", 160, layout)]
        self.on_paste = self.submitted

    def capture_history(self, pane, lines=2000):
        return "\n".join(self.scrollback)

    def paste(self, pane, text, submit_key="Enter", delay=0.0):
        super().paste(pane, text)

    def echo(self, text):
        self.scrollback.extend(("", *devin_echo_rows(text, 160, self.layout)))

    def submitted(self, text):
        """The composer's text is submitted: its echo joins the transcript and Devin works."""
        self.echo(text)
        self.show("working")


@pytest.mark.parametrize("layout,turn_ends", [("3000.18", False), ("3000.18", True), ("3000.17", False),
                                              ("3000.17", True), ("unknown", False)])
def test_the_prompt_of_a_resumed_devin_task_is_confirmed(project, fake, made, monkeypatch, layout, turn_ends):
    """devin-echo T§§2-3: a resumed task has no task activity to confirm it, only the echo or the working composer."""
    name = "impl-devin-1"
    card = fake.add_card(project.cfg.lists["impl"], "Resumed on Devin")
    activated(project, card, name=name)
    tmux = DraftTmux(layout=layout)
    launcher, _ = restarted(project, made, monkeypatch, name=name, tmux=tmux,
                            adapter=load_adapter(project.main_checkout, "devin"))
    assert launcher.task["resumed"]
    if turn_ends:
        tmux.on_paste = lambda text: tmux.finish()
    for _ in range(8):
        run_steps(launcher, 1)
        if tmux.submitted:
            break
    assert tmux.submitted == [PROMPT]
    run_steps(launcher, 3)  # well inside the confirmation interval
    assert launcher.delivery is None and launcher.writes == []
    assert instancestate.load_state(project.paths, name).delivery is None
    assert "Error" not in label_names(fake, card["id"])
    assert tmux.pastes == [PROMPT] and tmux.keys == []


@pytest.mark.parametrize("layout,held", [
    ("3000.18", "New comments on the card: use option B."),
    ("3000.18", "New comments on the card: " + "please use option B " * 12),
    ("3000.17", "New comments on the card: use option B.")], ids=["3000.18", "3000.18-wrapped", "3000.17"])
def test_an_uncertain_forward_after_a_restart_waits_for_manual_delivery(
        project, fake, made, monkeypatch, layout, held):
    """Devin delivery T§2: a Devin forward that was `sending` when the launcher died may or may not have been
    submitted. The restart keeps the journal `sending`, marks it `uncertain`, rebinds it to the new task ID and keeps
    its op-id; the ordinary resume prompt may be sent but neither acknowledges nor replays the forward; newer
    forwards wait behind it; only the exact fresh echo of the held forward confirms it, once."""
    name = "impl-devin-1"
    card = fake.add_card(project.cfg.lists["impl"], "Forwarded before the restart")
    activated(project, card, name=name)
    before = instancestate.load_state(project.paths, name).task["id"]
    cursor = "6b0000000000000000000001"
    op_id = f"fwd-{before}-c1"

    def waiting(state):
        state.state, state.launcher_state = "waitinguser", "waiting_human"
        state.pending_forward = {"card": card["id"], "task_id": before, "text": held, "status": "sending",
                                 "cursor": cursor, "attachment_cursor": None, "newest": "c1", "op_id": op_id,
                                 "head": None}
    instancestate.update_state(project.paths, name, waiting)
    tmux = DevinTmux(layout)
    launcher, seen = restarted(project, made, monkeypatch, name=name, tmux=tmux,
                               adapter=load_adapter(project.main_checkout, "devin"))
    assert launcher.harness == "devin"
    after = launcher.task["id"]
    assert after != before
    pending = instancestate.load_state(project.paths, name).pending_forward
    assert (pending["status"], pending["uncertain"], pending["task_id"], pending["op_id"]) == \
        ("sending", True, after, op_id)

    # the ordinary resume prompt goes alone: it is no evidence about the held forward
    run_steps(launcher, 6)
    assert tmux.pastes == [PROMPT]
    pending = instancestate.load_state(project.paths, name).pending_forward
    assert (pending["status"], pending["uncertain"], pending["op_id"]) == ("sending", True, op_id)
    assert "recovery_transcript" in pending
    assert "forwarded to the agent" not in " ".join(fake.card_comments(card["id"]))
    recovery = [text for text in fake.card_comments(card["id"]) if "restarted while forwarding" in text]
    assert len(recovery) == 1 and "c1" in recovery[0] and recovery[0].count("@boardowner") == 1
    assert "Error" in label_names(fake, card["id"])
    assert instancestate.load_state(project.paths, name).comment_cursor.get(card["id"], "") < cursor

    # a newer member comment waits: the journal is neither replaced nor does a second forward go out
    fake.user_comment(card["id"], "A newer comment.")
    launcher.next_comment_poll = 0
    forward.step(launcher, launcher.screen())
    run_steps(launcher, 4)
    assert tmux.pastes == [PROMPT]
    assert instancestate.load_state(project.paths, name).pending_forward == pending

    # the member submits the held forward by hand: its exact fresh echo confirms it, once
    tmux.submitted(held)
    run_steps(launcher, 4)
    state = instancestate.load_state(project.paths, name)
    assert state.pending_forward is None and state.comment_cursor[card["id"]] == cursor
    assert len([text for text in fake.card_comments(card["id"]) if text.startswith(messages.FORWARDED)]) == 1
    assert "Error" not in label_names(fake, card["id"])
    assert tmux.pastes == [PROMPT]
    run_steps(launcher, 4)
    assert len([text for text in fake.card_comments(card["id"]) if text.startswith(messages.FORWARDED)]) == 1


def uncertain_restart(project, fake, made, monkeypatch):
    """A restarted Devin pane holding an uncertain forward (journal `sending`, head recorded) whose resume prompt was
    delivered; the screen is ready again and no turn end is on record. Returns the launcher, its tmux, the card, the
    held text, the op-id and the journal's head."""
    name, head = "impl-devin-1", "a" * 40
    card = fake.add_card(project.cfg.lists["impl"], "Forwarded before the restart")
    activated(project, card, name=name)
    before = instancestate.load_state(project.paths, name).task["id"]
    held, cursor = "New comments on the card: use option B.", "6b0000000000000000000001"
    op_id = f"fwd-{before}-c1"

    def waiting(state):
        state.state, state.launcher_state = "waitinguser", "waiting_human"
        state.pending_forward = {"card": card["id"], "task_id": before, "text": held, "status": "sending",
                                 "cursor": cursor, "attachment_cursor": None, "newest": "c1", "op_id": op_id,
                                 "head": head}
    instancestate.update_state(project.paths, name, waiting)
    tmux = DevinTmux()
    launcher, _ = restarted(project, made, monkeypatch, name=name, tmux=tmux,
                            adapter=load_adapter(project.main_checkout, "devin"))
    run_steps(launcher, 6)
    pending = instancestate.load_state(project.paths, name).pending_forward
    assert tmux.pastes == [PROMPT] and "recovery_transcript" in pending and "recovery_sent_at" in pending
    tmux.show("ready")
    run_steps(launcher, 3)
    instancestate.update_state(project.paths, name, lambda state: setattr(state, "turn_ended_at", None))
    launcher.last_cls = "ready"
    return launcher, tmux, card, held, op_id, head


@pytest.mark.parametrize("case", ["none", "before", "same_second", "after", "detached_after", "unavailable"])
def test_a_restarted_manual_forward_arms_its_approval_wait_only_without_later_terminal_input(
        project, fake, made, monkeypatch, case):
    """Devin delivery T§2 and approval-wait T§2: the exact echo confirms the held forward and records its short turn.
    The approval wait is armed only when tmux proves that no terminal input happened at or after the recovery
    baseline; visible, detached, same-second or unreadable input cannot be attributed to the submit key alone."""
    from kankan import approvalwait
    launcher, tmux, card, held, op_id, head = uncertain_restart(project, fake, made, monkeypatch)
    sent = instancestate.load_state(project.paths, launcher.instance).pending_forward["recovery_sent_at"]
    armed = []
    real = approvalwait.arm

    def spy(launcher_, op, wall):
        pending = launcher_.load().pending_forward
        armed.append((op, wall, pending["head"], pending["status"], launcher_.screen().state))
        return real(launcher_, op, wall)
    monkeypatch.setattr(approvalwait, "arm", spy)
    base = math.floor(sent)
    if case == "before":
        tmux.activity = base - 1
    elif case in ("same_second", "after", "detached_after"):
        tmux.activity = base + (0 if case == "same_second" else 1)
    if case == "detached_after":
        monkeypatch.setattr(tmux, "client_activity", lambda session: None)
    elif case == "unavailable":
        monkeypatch.setattr(tmux, "session_activity", lambda session: None)
    assert launcher.load().turn_ended_at is None
    tmux.echo(held)  # the echo appears, the screen stays ready
    run_steps(launcher, 3)
    if case in ("none", "before"):
        assert armed == [(op_id, sent, head, "sending", "ready")]
    else:
        assert armed == []
    assert launcher.load().turn_ended_at is not None  # the short turn
    assert instancestate.load_state(project.paths, launcher.instance).pending_forward is None
    if case in ("none", "before"):
        assert not launcher.client_input_since(sent)
        tmux.activity = sent + 1  # anything typed after the recovered turn started is an intervention
        assert launcher.client_input_since(sent)


def test_two_terminal_inputs_between_polls_do_not_arm_the_recovered_approval_wait(
        project, fake, made, monkeypatch):
    """Review 3: the member submits the held forward and types again before the next launcher poll. Tmux exposes only
    the second input's timestamp, so it cannot be mistaken for the submission boundary."""
    from kankan import approvalwait
    launcher, tmux, card, held, op_id, head = uncertain_restart(project, fake, made, monkeypatch)
    sent = instancestate.load_state(project.paths, launcher.instance).pending_forward["recovery_sent_at"]
    monkeypatch.setattr(approvalwait, "arm", lambda *args: pytest.fail("armed with an ambiguous terminal boundary"))
    base = math.floor(sent)
    tmux.activity = base + 1  # the submit key, overwritten in tmux by the later input before kankan polls
    tmux.echo(held)
    tmux.activity = base + 2  # the only timestamp kankan can see: the member's second input
    run_steps(launcher, 3)
    assert instancestate.load_state(project.paths, launcher.instance).pending_forward is None
    assert launcher.load().turn_ended_at is not None


def test_a_restarted_manual_forward_without_a_recovery_baseline_is_not_armed(project, fake, made, monkeypatch):
    from kankan import approvalwait
    launcher, tmux, card, held, op_id, head = uncertain_restart(project, fake, made, monkeypatch)
    instancestate.update_state(project.paths, launcher.instance,
                               lambda state: state.pending_forward.pop("recovery_sent_at"))
    monkeypatch.setattr(approvalwait, "arm", lambda *args: pytest.fail("armed without a stable baseline"))
    tmux.echo(held)
    run_steps(launcher, 3)
    assert instancestate.load_state(project.paths, launcher.instance).pending_forward is None
    assert launcher.load().turn_ended_at is not None


@pytest.mark.parametrize("newer", [False, True])
def test_a_restarted_forward_removes_its_delivery_error_after_a_transient_failure(
        project, fake, made, monkeypatch, newer):
    """Devin delivery T§3: the confirmation keeps a cleanup obligation until the cause-checked removal succeeds, across
    a failed board call; a delivery error published meanwhile is newer and is never removed by it."""
    launcher, tmux, card, held, op_id, head = uncertain_restart(project, fake, made, monkeypatch)
    assert "Error" in label_names(fake, card["id"])
    real = project.trello.remove_label
    monkeypatch.setattr(project.trello, "remove_label", failing)
    tmux.echo(held)
    run_steps(launcher, 3)
    state = instancestate.load_state(project.paths, launcher.instance)
    assert state.pending_forward is None and state.comment_cursor[card["id"]] == "6b0000000000000000000001"
    assert "Error" in label_names(fake, card["id"])
    assert state.delivery_cleanup["card"] == card["id"]
    if newer:
        instancestate.update_state(project.paths, launcher.instance, lambda s: setattr(s, "delivery", {
            "kind": "forward", "attempt": 2, "n": 2, "failed": True, "label_set": True}))
    monkeypatch.setattr(project.trello, "remove_label", real)
    run_steps(launcher, 8)  # past wait_poll_seconds
    state = instancestate.load_state(project.paths, launcher.instance)
    assert state.delivery_cleanup is None
    assert ("Error" in label_names(fake, card["id"])) is newer


def test_the_delivery_cleanup_is_scoped_to_its_assignment(project, fake, made, monkeypatch):
    launcher, tmux, card, held, op_id, head = uncertain_restart(project, fake, made, monkeypatch)
    real = project.trello.remove_label
    monkeypatch.setattr(project.trello, "remove_label", failing)
    tmux.echo(held)
    run_steps(launcher, 3)
    obligation = instancestate.load_state(project.paths, launcher.instance).delivery_cleanup
    assert obligation["assignment"] == launcher.task["assignment"]
    monkeypatch.setattr(project.trello, "remove_label", real)
    other = {**obligation, "assignment": "f" * 16}
    instancestate.update_state(project.paths, launcher.instance, lambda s: setattr(s, "delivery_cleanup", other))
    launcher.next_cleanup_retry = 0.0
    launcher.retry_delivery_cleanup()
    assert instancestate.load_state(project.paths, launcher.instance).delivery_cleanup is None
    assert "Error" in label_names(fake, card["id"])  # another assignment's obligation never removes this error
    instancestate.update_state(project.paths, launcher.instance, lambda s: setattr(s, "delivery_cleanup", obligation))
    launcher.next_cleanup_retry = 0.0
    launcher.retry_delivery_cleanup()
    assert "Error" not in label_names(fake, card["id"])


@pytest.mark.parametrize("outage", [False, True])
def test_uncertain_restarted_forward_stops_with_assignment_retained(project, fake, made, monkeypatch, outage):
    from kankan import stopall
    launcher, tmux, card, held, op_id, head = uncertain_restart(project, fake, made, monkeypatch)
    assert "delivery failed" in stopall._state_line(project, launcher.instance)
    instancestate.update_state(project.paths, launcher.instance, lambda state: setattr(state, "stop_requested", True))
    if outage:
        launcher.board_unreachable = True
        launcher.next_registry_check = float("inf")
    assert launcher.step()
    assert record_of(project, card["id"]).holder == launcher.instance
    assert launcher.load().pending_forward["uncertain"]
    assert launcher.load().stop_observation["reason"] == "delivery"


def test_uncertain_forward_echo_during_outage_prevents_terminal_stop(project, fake, made, monkeypatch):
    launcher, tmux, card, held, op_id, head = uncertain_restart(project, fake, made, monkeypatch)
    tmux.echo(held)
    instancestate.update_state(project.paths, launcher.instance, lambda state: setattr(state, "stop_requested", True))
    launcher.board_unreachable = True
    launcher.next_registry_check = float("inf")
    assert not launcher.step()
    assert launcher.load().pending_forward["uncertain"]


def test_restart_clears_the_delivery_error_left_by_a_retired_initial_prompt(project, fake, made, monkeypatch):
    name = "impl-devin-1"
    card = fake.add_card(project.cfg.lists["impl"], "Retired initial prompt")
    activated(project, card, name=name)
    error = project.cfg.labels["error"]
    fake.user_label(card["id"], error)

    def retired(state):
        state.delivery = {"kind": "prompt", "attempt": 2, "n": 1, "failed": True, "label_set": True,
                          "devin": True, "initial": True, "retired": True}
        state.record_cause(card["id"], error, "delivery")

    instancestate.update_state(project.paths, name, retired)
    launcher, seen = restarted(project, made, monkeypatch, name=name, tmux=DevinTmux(),
                               adapter=load_adapter(project.main_checkout, "devin"))
    assert seen["state"].delivery_cleanup["card"] == card["id"]
    launcher.retry_delivery_cleanup(immediate=True)
    assert "Error" not in label_names(fake, card["id"])
    assert launcher.load().delivery_cleanup is None


# ---------------------------------------------------------------------- the token count (card-cost T§3.3)

def holdings(project, card_id):
    return costs.load(project.paths, card_id)["holdings"]


def test_a_resumed_task_goes_on_in_the_same_holding(project, fake, made, monkeypatch):
    card = fake.add_card(project.cfg.lists["impl"], "Resumed")
    activated(project, card)
    first, _ = restarted(project, made, monkeypatch)
    before, = holdings(project, card["id"])
    release(project, first)
    second, _ = restarted(project, made, monkeypatch)
    after, = holdings(project, card["id"])
    assert (after["id"], after["state"], after["started_at"]) == (before["id"], "open", before["started_at"])


def test_a_restart_without_a_card_ends_the_instances_holding(project, fake, made, monkeypatch):
    card = fake.add_card(project.cfg.lists["impl"], "Lost")
    activated(project, card)
    first, _ = restarted(project, made, monkeypatch)
    release(project, first)
    current = project.refs.read(card_ref(card["id"]))
    record = Record.from_blob(current.meta).evolve(holder=None, held=None, assignment=None)
    assert project.refs.update(card_ref(card["id"]), project.refs.write_blob(record.to_dict()), current.oid)
    restarted(project, made, monkeypatch)
    holding, = holdings(project, card["id"])
    assert holding["state"] == "ended" and holding["until"] == holding["ended_at"]
