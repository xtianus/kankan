"""The launcher's task start and confirmed delivery (agents technical §5.5), in-process with a fake tmux and virtual
time: activation from the hint or the record scan, the new-conversation command then the prompt, confirmation, the
second attempt and `Error`, a stop before the prompt, the attached user's typing, and signals (agents T§5.3)."""
import time

import pytest

from kankan.refstore import card_ref
from kankan import activation, boardsettings, instancestate
from kankan.cards import Record
from kankan.config import save_config
from tests.helpers import bind_project
from tests.launcher_fakes import make_launcher, release, run_steps

CLAUDE = "claude-opus55-medium"
PROMPT = "Run the current kankan task (kankan-implementation skill)."


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch, virtual_time):
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=False, ready_settle_seconds=2,
                              write_quiet_seconds=20, wait_poll_seconds=5, poll_seconds=5, idle_ready_minutes=1)
    project.cfg.agents = {"phases": {phase: [{"type": CLAUDE, "max": 2}]
                                     for phase in ("analysis", "impl", "review", "integration")}}
    save_config(project.paths, project.cfg)
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "ok")
    return project


@pytest.fixture
def fake(fake_trello):
    return fake_trello


@pytest.fixture
def launchers(project):
    made = []

    def make(name="impl-claude-1", **kwargs):
        launcher = make_launcher(project, name, **kwargs)
        made.append(launcher)
        return launcher
    yield make
    for launcher in made:
        release(project, launcher)


def record_of(project, card_id):
    value = project.refs.read(card_ref(card_id))
    return None if value is None else Record.from_blob(value.meta)


def reserve(project, card, instance, assignment, stage="impl", **fields):
    record = Record(card=card["id"], short=card["shortLink"], stage=stage, holder=instance, holder_type=CLAUDE,
                    assignment=assignment, held="assigned", **fields)
    project.refs.create(card_ref(card["id"]), project.refs.write_blob(record.to_dict()))
    return record


def hint(project, instance, card_id, assignment):
    instancestate.update_state(project.paths, instance, lambda state: setattr(
        state, "assignment_hint", {"card": card_id, "record": "x", "assignment": assignment}))


def works_on_prompt(launcher):
    def react(text):
        if text.startswith("Run the current kankan task"):
            launcher.tmux.show("working")
    launcher.tmux.on_paste = react


def test_hint_activates_then_new_conversation_and_confirmed_prompt(project, fake, launchers):
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    launcher = launchers()
    reserve(project, card, launcher.instance, "a" * 16)
    hint(project, launcher.instance, card["id"], "a" * 16)
    works_on_prompt(launcher)
    run_steps(launcher, 6)
    assert launcher.tmux.pastes == ["/clear", PROMPT]
    assert launcher.state == "working" and launcher.writes == [] and launcher.delivery is None
    state = instancestate.load_state(project.paths, launcher.instance)
    assert state.assignment_hint is None and state.state == "working" and state.task["card"] == card["id"]
    assert record_of(project, card["id"]).held == "active"
    # the working prefix was written once
    assert fake.state["cards"][card["id"]]["name"].startswith("\U0001F477 ")


def test_record_scan_activates_without_hint_and_fresh_agent_gets_the_prompt_alone(project, fake, launchers):
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    launcher = launchers()
    launcher.fresh_agent = True
    reserve(project, card, launcher.instance, "b" * 16)
    works_on_prompt(launcher)
    run_steps(launcher, 4)
    assert launcher.tmux.pastes == [PROMPT]
    assert record_of(project, card["id"]).held == "active"


def stop_after_clear(project, launcher):
    def react(text):
        if text == "/clear":
            instancestate.update_state(project.paths, launcher.instance,
                                       lambda state: setattr(state, "stop_requested", True))
    launcher.tmux.on_paste = react


def test_stop_between_new_conversation_and_prompt_gives_the_card_back(project, fake, launchers):
    """Agents T§5.5: the new-conversation command sent, a stop before the prompt gives the card back unstarted like
    ``release_unsent``: the ``claim_order`` this assignment gave is cleared (workflow T§12.1), one given by an earlier
    assignment is kept; the prefix is removed and the launcher exits."""
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    launcher = launchers()
    reserve(project, card, launcher.instance, "c" * 16, claim_order=3, claim_assignment="c" * 16)
    stop_after_clear(project, launcher)
    assert run_steps(launcher, 6) is True
    assert launcher.tmux.pastes == ["/clear"]
    record = record_of(project, card["id"])
    assert record.holder is None and record.held is None
    assert record.claim_order is None and record.claim_assignment is None
    assert not fake.state["cards"][card["id"]]["name"].startswith("\U0001F477")
    assert instancestate.load_state(project.paths, launcher.instance).task is None

    other = fake.add_card(project.cfg.lists["impl"], "Older order")
    second = launchers("impl-claude-2")
    reserve(project, other, second.instance, "e" * 16, claim_order=5, claim_assignment="f" * 16)
    stop_after_clear(project, second)
    assert run_steps(second, 6) is True
    record = record_of(project, other["id"])
    assert record.holder is None and record.claim_order == 5 and record.claim_assignment == "f" * 16


def test_give_back_that_cannot_release_keeps_the_task(project, fake, launchers):
    """A give-back whose release fails while the record still names the instance (here a dirty worktree) does not
    end the task locally: the card stays ``active`` with this holder and the instance state keeps the task, so a
    restarted launcher resumes it."""
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    launcher = launchers()
    reserve(project, card, launcher.instance, "g" * 16)

    def dirty_after_clear(text):
        if text == "/clear":
            (project.paths.worktree_root / launcher.instance / "scratch.txt").write_text("x")
            instancestate.update_state(project.paths, launcher.instance,
                                       lambda state: setattr(state, "stop_requested", True))
    launcher.tmux.on_paste = dirty_after_clear
    assert run_steps(launcher, 6) is True
    record = record_of(project, card["id"])
    assert record.holder == launcher.instance and record.held == "active"
    assert instancestate.load_state(project.paths, launcher.instance).task["card"] == card["id"]
    assert launcher.task is not None


def test_prompt_unconfirmed_twice_sets_error_then_removal_retries_and_work_recovers(project, fake, launchers):
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    launcher = launchers()
    launcher.fresh_agent = True
    reserve(project, card, launcher.instance, "d" * 16)
    run_steps(launcher, 40)
    assert launcher.tmux.pastes == [PROMPT, PROMPT]
    error = project.cfg.labels["error"]
    assert error in fake.state["cards"][card["id"]]["idLabels"]
    assert any("did not take the task prompt twice" in text for text in fake.card_comments(card["id"]))
    fake.user_label(card["id"], error, add=False)
    run_steps(launcher, 10)
    assert launcher.tmux.pastes == [PROMPT, PROMPT, PROMPT]
    launcher.tmux.show("working")
    run_steps(launcher, 2)
    assert launcher.state == "working" and launcher.delivery is None


def test_attached_user_typing_postpones_writes(project, fake, launchers):
    """Operations F§10 test 20: while a client attached to the session typed within ``write_quiet_seconds``, kankan
    writes nothing; then it writes."""
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    launcher = launchers()
    launcher.fresh_agent = True
    reserve(project, card, launcher.instance, "e" * 16)
    launcher.tmux.activity = time.time()
    run_steps(launcher, 5)
    assert launcher.tmux.pastes == []
    launcher.tmux.activity = time.time() - 60
    run_steps(launcher, 2)
    assert launcher.tmux.pastes == [PROMPT]


def test_signals_of_the_task_only(project, fake, launchers):
    """Agents T§5.3: a signal of another task is ignored; ``waiting`` makes the instance ``waitinguser``; ``done``
    closes the task (prefix removed) and the instance is idle again."""
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    launcher = launchers()
    reserve(project, card, launcher.instance, "f" * 16)
    works_on_prompt(launcher)
    run_steps(launcher, 6)
    task_id = launcher.task["id"]
    instancestate.write_signal(project.paths, launcher.instance, "other-0", "done")
    run_steps(launcher, 2)
    assert launcher.state == "working"
    instancestate.write_signal(project.paths, launcher.instance, task_id, "waiting")
    run_steps(launcher, 2)
    assert launcher.state == "waiting_human"
    assert instancestate.load_state(project.paths, launcher.instance).state == "waitinguser"
    launcher.tmux.show("working")
    run_steps(launcher, 1)
    launcher.tmux.show("ready")
    run_steps(launcher, 1)
    instancestate.write_signal(project.paths, launcher.instance, task_id, "done")
    # the agent's `done` releases the record before its signal
    value = project.refs.read(card_ref(card["id"]))
    released = Record.from_blob(value.meta).evolve(**activation.HOLDER_FIELDS)
    assert project.refs.update(card_ref(card["id"]), project.refs.write_blob(released.to_dict()), value.oid)
    run_steps(launcher, 4)
    assert launcher.state == "idle" and launcher.task is None
    assert not fake.state["cards"][card["id"]]["name"].startswith(("\U0001F477", "\U0001F7E2", "⚪"))


def test_failed_give_back_on_hold_sends_no_prompt_until_the_hold_is_undone(project, fake, launchers):
    """Round-2 minor fix: `HOLD` added between the new-conversation command and the prompt, with a give-back that
    cannot release the card (a dirty worktree): the prompt is dropped, not pasted in the same pass; the give-back is
    retried at the board checks; once `HOLD` is removed the prompt is queued again and sent."""
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    launcher = launchers()
    reserve(project, card, launcher.instance, "h" * 16)
    scratch = project.paths.worktree_root / launcher.instance / "scratch.txt"

    def hold_after_clear(text):
        if text == "/clear":
            scratch.write_text("x")
            fake.user_label(card["id"], project.cfg.labels["hold"])
            launcher.next_board_check = 0.0
        elif text == PROMPT:
            launcher.tmux.show("working")
    launcher.tmux.on_paste = hold_after_clear
    run_steps(launcher, 20)
    assert launcher.tmux.pastes == ["/clear"] and launcher.writes == []
    assert launcher.unsent_pending == "hold"
    assert record_of(project, card["id"]).held == "active"
    scratch.unlink()
    fake.state["cards"][card["id"]]["idLabels"].remove(project.cfg.labels["hold"])
    run_steps(launcher, 10)
    assert launcher.tmux.pastes == ["/clear", PROMPT] and launcher.unsent_pending is None


def test_give_back_cancelled_before_the_new_conversation_sends_it_too(project, fake, launchers):
    """Round 3, finding 3: when the failed give-back held back the new-conversation command as well (the user was
    typing, so nothing was sent yet), undoing `HOLD` sends `/clear` and then the prompt, as an activation does."""
    from kankan import launcher as launcher_mod
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    launcher = launchers()
    launcher.tmux.activity = launcher_mod._wall()  # an attached user typing: no write yet
    reserve(project, card, launcher.instance, "i" * 16)
    hint(project, launcher.instance, card["id"], "i" * 16)
    run_steps(launcher, 1)
    assert launcher.task is not None and launcher.tmux.pastes == []
    scratch = project.paths.worktree_root / launcher.instance / "scratch.txt"
    scratch.write_text("x")
    fake.user_label(card["id"], project.cfg.labels["hold"])
    launcher.next_board_check = 0.0
    run_steps(launcher, 3)
    assert launcher.unsent_pending == "hold" and launcher.writes == []
    scratch.unlink()
    fake.state["cards"][card["id"]]["idLabels"].remove(project.cfg.labels["hold"])
    launcher.tmux.activity = None
    works_on_prompt(launcher)
    run_steps(launcher, 10)
    assert launcher.tmux.pastes == ["/clear", PROMPT]


def test_hold_after_poll_stops_the_pending_task_prompt(project, fake, launchers):
    from kankan import clock

    card = fake.add_card(project.cfg.lists["impl"], "Held before the paste")
    launcher = launchers()
    reserve(project, card, launcher.instance, "7" * 16)
    run_steps(launcher, 1)
    assert launcher.tmux.pastes == ["/clear"]
    launcher.next_board_check = clock.monotonic() + 120
    fake.user_label(card["id"], project.cfg.labels["hold"])
    run_steps(launcher, 3)
    assert launcher.tmux.pastes == ["/clear"]
    assert record_of(project, card["id"]).holder is None


def test_idle_launcher_refuses_later_registry_takeover_before_activation(project, fake, launchers):
    from kankan import clock
    from kankan.config import registry_block, write_registry_block
    from kankan.errors import KankanError, Status

    launcher = launchers()
    run_steps(launcher, 1)
    board = fake.state["boards"][project.cfg.board_id]
    block = registry_block(board["desc"])
    board["desc"] = write_registry_block(board["desc"], {**block, "registry-id": "different-registry"})
    card = fake.add_card(project.cfg.lists["impl"], "No new work")
    reserve(project, card, launcher.instance, "8" * 16)
    clock.sleep(6)
    with pytest.raises(KankanError) as err:
        launcher.step()
    assert err.value.status == Status.CONFIG_ERROR and err.value.data["board_registry"] == "different-registry"
    assert launcher.tmux.pastes == []
    assert record_of(project, card["id"]).held == "assigned"
