"""The launcher's task start and confirmed delivery (agents technical §5.5), in-process with a fake tmux and virtual
time: activation from the hint or the record scan, the new-conversation command then the prompt, confirmation, the
second attempt and `Error`, a stop before the prompt, the attached user's typing, and signals (agents T§5.3)."""
import subprocess
import time

import pytest

from kankan.refstore import card_ref
from kankan import activation, boardsettings, instancestate
from kankan.cards import SCHEMA, Record
from kankan.config import save_config
from tests.helpers import bind_project, enable_devin
from tests.fakes.fake_agent import SCREENS
from tests.launcher_fakes import DraftTmux, make_launcher, release, run_steps

CLAUDE = "claude-opus55-medium"
DEVIN = "devin-swe21-medium"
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
def launchers(project, agent_path):
    made = []

    def make(name="impl-claude-1", **kwargs):
        if kwargs.get("harness") == "devin":
            enable_devin(agent_path)
        launcher = make_launcher(project, name, **kwargs)
        made.append(launcher)
        return launcher
    yield make
    for launcher in made:
        release(project, launcher)


def record_of(project, card_id):
    value = project.refs.read(card_ref(card_id))
    return None if value is None else Record.from_blob(value.meta)


def reserve(project, card, instance, assignment, stage="impl", holder_type=CLAUDE, **fields):
    record = Record(card=card["id"], short=card["shortLink"], stage=stage, holder=instance, holder_type=holder_type,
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
    [refused] = [text for text in fake.card_comments(card["id"]) if "did not take the task prompt twice" in text]
    assert refused.count("@boardowner") == 1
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


# ------------------------------------------------------------------ Devin: a pasted text kept in the composer
# (devin-delivery F§1 and F§5, T§1-3): the pane is a DraftTmux, which keeps the pasted text until a submit takes it.

def devin_task(project, fake, launchers, ignore_submits=0, title="Task", layout="3000.18"):
    """A Devin instance with a card assigned and a fresh agent, so that the task prompt is the first paste."""
    tmux = DraftTmux(ignore_submits, layout)
    launcher = launchers("impl-devin-1", harness="devin", agent_type=DEVIN, tmux=tmux)
    launcher.fresh_agent = True
    card = fake.add_card(project.cfg.lists["impl"], title)
    reserve(project, card, launcher.instance, "d" * 16, holder_type=DEVIN)
    return launcher, card, tmux


def run_until(launcher, condition, limit=40):
    for _ in range(limit):
        if condition():
            return
        run_steps(launcher, 1)
    assert condition()


def delivery_errors(fake, card_id):
    return [text for text in fake.card_comments(card_id) if "could not confirm submission to Devin" in text]


def acknowledgements(fake, card_id):
    return [text for text in fake.card_comments(card_id) if "forwarded to the agent" in text]


def screen_blocks(fake, card_id):
    return [text for text in fake.card_comments(card_id) if "shows a screen kankan does not recognize" in text]


# ------------------------------------------------------------------ Devin: what counts as received (devin-echo T§§2-3)

KNOWN_LAYOUTS = ["3000.18", "3000.17"]
REPLIES = {
    "short": "New comments on the card: use option B.",
    "wider than the pane": "New comments on the card: " + "please keep option B " * 12 + "x" * 200,
    "lines and a blank one": "New comments on the card:\n\nuse option B.\n  and keep the old name.",
}


def ends_turn_at_once(tmux):
    """Devin finishes its turn before kankan's next poll: only the echo can show that it took the text."""
    tmux.on_paste = lambda text: tmux.finish()


def delivered_quietly(launcher, fake, card_id):
    assert launcher.delivery is None and launcher.writes == []
    assert delivery_errors(fake, card_id) == []
    assert launcher.project.cfg.labels["error"] not in fake.state["cards"][card_id]["idLabels"]


@pytest.mark.parametrize("turn_ends", [False, True])
@pytest.mark.parametrize("layout", KNOWN_LAYOUTS)
def test_a_devin_task_prompt_is_confirmed_in_each_layout(project, fake, launchers, layout, turn_ends):
    launcher, card, tmux = devin_task(project, fake, launchers, layout=layout)
    if turn_ends:
        ends_turn_at_once(tmux)
    run_until(launcher, lambda: tmux.submitted == [PROMPT])
    run_steps(launcher, 3)  # well inside the confirmation interval
    delivered_quietly(launcher, fake, card["id"])
    assert tmux.pastes == [PROMPT] and tmux.keys == []


@pytest.mark.parametrize("turn_ends", [False, True])
@pytest.mark.parametrize("reply", list(REPLIES))
@pytest.mark.parametrize("layout", KNOWN_LAYOUTS)
def test_a_devin_forward_is_confirmed_in_each_layout(project, fake, launchers, layout, reply, turn_ends):
    held = REPLIES[reply]
    launcher, card, tmux, _ = waiting_devin(project, fake, launchers, ignore_submits=0, held=held, layout=layout)
    if turn_ends:
        ends_turn_at_once(tmux)
    run_until(launcher, lambda: tmux.submitted == [PROMPT, held])
    run_steps(launcher, 3)
    delivered_quietly(launcher, fake, card["id"])
    assert launcher.load().pending_forward is None
    assert len(acknowledgements(fake, card["id"])) == 1
    assert tmux.pastes == [PROMPT, held] and tmux.keys == []


def test_an_unknown_devin_layout_is_confirmed_by_the_working_composer(project, fake, launchers):
    launcher, card, tmux, held = waiting_devin(project, fake, launchers, ignore_submits=0, layout="unknown")
    delivered_quietly(launcher, fake, card["id"])  # the task prompt
    run_until(launcher, lambda: tmux.submitted == [PROMPT, held])
    run_steps(launcher, 3)
    delivered_quietly(launcher, fake, card["id"])
    assert launcher.load().pending_forward is None
    assert len(acknowledgements(fake, card["id"])) == 1
    assert tmux.pastes == [PROMPT, held] and tmux.keys == []


def test_terminal_use_keeps_an_unknown_devin_layout_unconfirmed(project, fake, launchers):
    """Somebody used the terminal after the send: the working composer may be their turn, so the existing report."""
    launcher, card, tmux, held = waiting_devin(project, fake, launchers, ignore_submits=0, layout="unknown")
    tmux.on_paste = lambda text: setattr(tmux, "activity", time.time())
    run_until(launcher, lambda: (launcher.delivery or {}).get("failed"))
    assert tmux.submitted == [PROMPT, held] and tmux.mode == "working"
    assert "Check the composer and transcript" in delivery_errors(fake, card["id"])[0]
    assert acknowledgements(fake, card["id"]) == []
    assert launcher.load().pending_forward["status"] == "sending"


def test_a_devin_pasted_prompt_is_submitted_by_the_key_alone_without_a_second_paste(project, fake, launchers):
    """The paste's Enter is lost: the composer keeps the prompt, which is no unrecognized screen. After the confirmation
    interval kankan sends `Enter` alone; Devin takes the text, its echo confirms the delivery, nothing is pasted twice."""
    launcher, card, tmux = devin_task(project, fake, launchers, ignore_submits=1)
    run_until(launcher, lambda: tmux.draft == PROMPT)
    assert tmux.paste_calls == [(PROMPT, "Enter", 0.05)]  # the Devin adapter's submit delay goes with the paste
    run_steps(launcher, 5)
    assert tmux.keys == [] and launcher.delivery is not None and not launcher.delivery["failed"]
    run_steps(launcher, 40)
    assert tmux.pastes == [PROMPT] and tmux.keys == [["Enter"]] and tmux.submitted == [PROMPT]
    assert launcher.state == "working" and launcher.delivery is None and launcher.writes == []
    assert project.cfg.labels["error"] not in fake.state["cards"][card["id"]]["idLabels"]
    assert instancestate.load_state(project.paths, launcher.instance).screen_blocked is None


def test_a_devin_draft_gets_one_submit_only_retry_then_the_delivery_error(project, fake, launchers):
    """Both submits are lost: one `Enter` alone, no second paste, and then `Error` for the delivery with the
    instruction to submit the draft by hand, never a screen block."""
    launcher, card, tmux = devin_task(project, fake, launchers, ignore_submits=99)
    run_steps(launcher, 70)
    assert tmux.pastes == [PROMPT] and tmux.keys == [["Enter"]] and tmux.draft == PROMPT
    assert project.cfg.labels["error"] in fake.state["cards"][card["id"]]["idLabels"]
    errors = delivery_errors(fake, card["id"])
    assert len(errors) == 1 and "Press Enter to submit the draft you see" in errors[0]
    assert errors[0].count("@boardowner") == 1
    assert f"❭ {PROMPT}" in errors[0]
    assert screen_blocks(fake, card["id"]) == []
    assert instancestate.load_state(project.paths, launcher.instance).screen_blocked is None
    assert launcher.delivery["failed"] is True


def test_removing_the_delivery_error_with_the_same_draft_allows_a_fresh_pair_of_submit_only_attempts(
        project, fake, launchers):
    launcher, card, tmux = devin_task(project, fake, launchers, ignore_submits=99)
    run_steps(launcher, 70)
    error = project.cfg.labels["error"]
    assert error in fake.state["cards"][card["id"]]["idLabels"] and tmux.keys == [["Enter"]]
    fake.user_label(card["id"], error, add=False)
    launcher.next_board_check = 0.0
    run_steps(launcher, 70)
    assert tmux.pastes == [PROMPT] and tmux.keys == [["Enter"]] * 3  # a pair more, the text never pasted again
    assert error in fake.state["cards"][card["id"]]["idLabels"] and len(delivery_errors(fake, card["id"])) == 2
    assert screen_blocks(fake, card["id"]) == []
    tmux.user_enter()  # the member submits by hand: the delivery is confirmed and the error goes
    run_steps(launcher, 4)
    assert launcher.state == "working" and launcher.delivery is None and tmux.submitted == [PROMPT]
    assert error not in fake.state["cards"][card["id"]]["idLabels"]
    assert tmux.pastes == [PROMPT]


def test_an_edited_or_uncertain_draft_is_left_untouched(project, fake, launchers):
    """The member typed into the kept draft: kankan cannot attribute the composer to its paste, so it sends neither the
    key nor the text again and reports the delivery with the inspect instruction."""
    launcher, card, tmux = devin_task(project, fake, launchers, ignore_submits=99)
    run_until(launcher, lambda: tmux.draft == PROMPT)
    tmux.type(" and a correction")
    run_steps(launcher, 40)
    assert tmux.pastes == [PROMPT] and tmux.keys == [] and tmux.draft == PROMPT + " and a correction"
    errors = delivery_errors(fake, card["id"])
    assert len(errors) == 1 and "Check the composer and transcript" in errors[0]
    assert project.cfg.labels["error"] in fake.state["cards"][card["id"]]["idLabels"]
    assert screen_blocks(fake, card["id"]) == []
    # nothing changes afterwards either
    run_steps(launcher, 30)
    assert tmux.pastes == [PROMPT] and tmux.keys == [] and len(delivery_errors(fake, card["id"])) == 1


def test_an_old_echo_of_the_same_text_does_not_confirm_a_new_draft(project, fake, launchers):
    """The transcript already holds an earlier submission of the same text: only a new echo counts, so the unsent draft
    is retried and reported, never taken for delivered."""
    launcher, card, tmux = devin_task(project, fake, launchers, ignore_submits=99)
    tmux.echo(PROMPT)
    run_steps(launcher, 70)
    assert tmux.submitted == [] and tmux.pastes == [PROMPT] and tmux.keys == [["Enter"]]
    assert launcher.delivery is not None and launcher.delivery["failed"] is True
    assert len(delivery_errors(fake, card["id"])) == 1


def test_the_submit_only_retry_waits_for_the_attached_user_to_stop_typing(project, fake, launchers):
    """Operations F§10 test 20 for the retry: a client that typed within ``write_quiet_seconds`` postpones the key."""
    from kankan import launcher as launcher_mod
    launcher, card, tmux = devin_task(project, fake, launchers, ignore_submits=1)
    run_until(launcher, lambda: tmux.draft == PROMPT)
    tmux.activity = launcher_mod._wall()
    run_steps(launcher, 17)  # past the confirmation interval, inside the quiet period
    assert tmux.keys == [] and tmux.draft == PROMPT
    tmux.activity -= 30  # client activity uses wall time, independent of the test clock
    run_steps(launcher, 12)
    assert tmux.keys == [["Enter"]] and tmux.pastes == [PROMPT]
    run_steps(launcher, 4)
    assert tmux.submitted == [PROMPT] and launcher.state == "working"


@pytest.mark.parametrize("obstacle", [None, "dirty checkout", "manual submit"])
def test_unsent_devin_release_rechecks_the_frozen_process_and_worktree(
        project, fake, launchers, monkeypatch, obstacle):
    from pathlib import Path
    from kankan import procutil

    launcher, card, tmux = devin_task(project, fake, launchers, ignore_submits=99)
    with subprocess.Popen(["sleep", "30"]) as process:
        launcher.agent = process
        try:
            run_until(launcher, lambda: tmux.draft == PROMPT)
            launcher.update(lambda state: setattr(state, "stop_requested", True))
            if obstacle == "dirty checkout":
                (Path(launcher.held_task["worktree"]) / "work.txt").write_text("private work")
            elif obstacle == "manual submit":
                freeze = procutil.freeze_tree

                def freeze_and_submit(*args, **kwargs):
                    result = freeze(*args, **kwargs)
                    tmux.user_enter()
                    return result
                monkeypatch.setattr(procutil, "freeze_tree", freeze_and_submit)
            launcher.screen()
            assert launcher.give_back("stop") is (obstacle is None)
            assert record_of(project, card["id"]).holder == (launcher.instance if obstacle else None)
            assert (process.poll() is None) is (obstacle is not None)
            if obstacle:
                assert not procutil.stopped(process.pid)
        finally:
            if process.poll() is None:
                process.kill()
            launcher.agent = None


def waiting_devin(project, fake, launchers, ignore_submits, held="New comments on the card: use option B.",
                  layout="3000.18"):
    """A Devin instance that took its task prompt and waits for a member (``waiting_human``), with the member's reply
    queued as a forward of one line; the pane's next draft is ignored as ``ignore_submits`` says."""
    launcher, card, tmux = devin_task(project, fake, launchers, ignore_submits=[0, ignore_submits], layout=layout)
    run_until(launcher, lambda: launcher.state == "working" and launcher.delivery is None and tmux.submitted)
    tmux.finish()
    task_id = launcher.task["id"]
    instancestate.write_signal(project.paths, launcher.instance, task_id, "waiting")
    run_steps(launcher, 3)
    assert launcher.state == "waiting_human"
    def queue(state):
        state.pending_forward = {"card": card["id"], "task_id": task_id, "text": held, "status": "queued",
                                 "cursor": "6b0000000000000000000001", "attachment_cursor": None,
                                 "newest": "c1", "op_id": f"fwd-{task_id}-c1", "head": None}
    instancestate.update_state(project.paths, launcher.instance, queue)
    return launcher, card, tmux, held


def test_graceful_stop_allows_the_started_devin_forward_to_retry(project, fake, launchers):
    launcher, _, tmux, held = waiting_devin(project, fake, launchers, ignore_submits=1)
    run_until(launcher, lambda: tmux.draft == held)
    launcher.update(lambda state: setattr(state, "stop_requested", True))
    assert not run_steps(launcher, 25)
    assert tmux.submitted == [PROMPT, held]
    assert tmux.keys == [["Enter"]]


def test_cancelled_hold_rearms_a_devin_forward_retry(project, fake, launchers):
    launcher, card, tmux, held = waiting_devin(project, fake, launchers, ignore_submits=1)
    run_until(launcher, lambda: tmux.draft == held)
    hold = project.cfg.labels["hold"]
    fake.user_label(card["id"], hold)
    run_until(launcher, lambda: (launcher.delivery or {}).get("failed"))
    assert tmux.keys == []
    assert launcher.suspend_pending()
    fake.user_label(card["id"], hold, add=False)
    run_until(launcher, lambda: tmux.submitted == [PROMPT, held])
    assert tmux.keys == [["Enter"]]


@pytest.mark.parametrize("turn_ends", [False, True])
def test_a_manual_submit_before_the_retry_is_acknowledged_once(project, fake, launchers, turn_ends):
    """A forward whose paste stayed in the composer is submitted by the member before the retry: kankan acknowledges
    it once, sends no key and no second paste, also when Devin finished a short turn before the next poll."""
    launcher, card, tmux, held = waiting_devin(project, fake, launchers, ignore_submits=99)
    run_until(launcher, lambda: tmux.draft == held)
    run_steps(launcher, 3)
    assert tmux.keys == [] and launcher.delivery is not None and launcher.delivery["text"] == held
    tmux.user_enter()
    if turn_ends:
        tmux.finish()
    run_steps(launcher, 3)
    assert tmux.submitted == [PROMPT, held] and tmux.pastes == [PROMPT, held] and tmux.keys == []
    assert len(acknowledgements(fake, card["id"])) == 1
    assert instancestate.load_state(project.paths, launcher.instance).pending_forward is None
    run_steps(launcher, 20)  # nothing more is sent or acknowledged
    assert tmux.pastes == [PROMPT, held] and tmux.keys == []
    assert len(acknowledgements(fake, card["id"])) == 1
    assert project.cfg.labels["error"] not in fake.state["cards"][card["id"]]["idLabels"]


def test_a_devin_forward_kept_in_the_composer_is_retried_by_the_key_alone(project, fake, launchers):
    launcher, card, tmux, held = waiting_devin(project, fake, launchers, ignore_submits=1)
    run_steps(launcher, 40)
    assert tmux.pastes == [PROMPT, held] and tmux.keys == [["Enter"]] and tmux.submitted == [PROMPT, held]
    assert len(acknowledgements(fake, card["id"])) == 1


def test_a_devin_forward_with_an_ambiguous_line_break_gets_no_retry(project, fake, launchers):
    from pathlib import Path

    held = ("Reply with OK and do not use tools. This is a scratch delivery layout check.\n"
            "Keep this sample URL unchanged: https://example.com/kankan-devin-delivery-\n"
            "sample-extension.\nSecond paragraph marker.")
    launcher, card, tmux, _ = waiting_devin(project, fake, launchers, ignore_submits=99, held=held)
    run_until(launcher, lambda: tmux.draft == held)
    # This capture also renders the edited draft with the break in the URL removed.
    tmux.draft = held.replace("delivery-\n", "delivery-")
    tmux.cover((Path(__file__).parent / "fixtures/screens/unknown__devin_delivery_wrapped_draft.txt").read_text())

    run_until(launcher, lambda: (launcher.delivery or {}).get("failed"))
    assert tmux.keys == [] and tmux.pastes == [PROMPT, held]
    assert acknowledgements(fake, card["id"]) == []


def test_a_devin_forward_submitted_with_other_line_breaks_is_acknowledged(
        project, fake, launchers, monkeypatch):
    """devin-echo T§2: whitespace is not compared, so the wrapped echo of a reply whose line break differs counts."""
    from pathlib import Path

    screens = Path(__file__).parent / "fixtures/screens"
    held = ("Reply with OK and do not use tools. This is a scratch delivery layout check.\n"
            "Keep this sample URL unchanged: https://example.com/kankan-devin-delivery-sample-extension.\n"
            "Second paragraph marker.")
    launcher, card, tmux, _ = waiting_devin(project, fake, launchers, ignore_submits=99, held=held)
    layout = "kankan-pane-capture 80 32 0 2000 2000\n"
    baseline = layout + (screens / "ready__devin_delivery_narrow_baseline.txt").read_text()
    submitted = layout + (screens / "working__devin_delivery_wrapped_echo.txt").read_text()
    monkeypatch.setattr(tmux, "capture_history", lambda *args: baseline)
    run_until(launcher, lambda: tmux.draft == held)
    tmux.draft = held.replace("delivery-sample", "delivery-\nsample")
    tmux.user_enter()
    tmux.cover(submitted.removeprefix(layout))
    monkeypatch.setattr(tmux, "capture_history", lambda *args: submitted)
    run_until(launcher, lambda: launcher.load().pending_forward is None)

    assert launcher.load().comment_cursor[card["id"]] == "6b0000000000000000000001"
    assert len(acknowledgements(fake, card["id"])) == 1 and launcher.delivery is None
    assert tmux.pastes == [PROMPT, held] and tmux.keys == []


def test_an_edited_devin_forward_with_changed_words_is_not_acknowledged(project, fake, launchers):
    """The member changed a word of the kept reply and submitted it: the echo is not kankan's text, and the work it
    starts counts for nothing because the terminal was used."""
    launcher, card, tmux, held = waiting_devin(project, fake, launchers, ignore_submits=99)
    run_until(launcher, lambda: tmux.draft == held)
    tmux.draft = held.replace("option B", "option C")
    tmux.user_enter()
    run_until(launcher, lambda: (launcher.delivery or {}).get("failed"))

    state = launcher.load()
    assert state.pending_forward["status"] == "sending"
    assert state.comment_cursor.get(card["id"], "") < state.pending_forward["cursor"]
    assert acknowledgements(fake, card["id"]) == []
    assert tmux.pastes == [PROMPT, held] and tmux.keys == []


def test_a_devin_draft_with_a_possible_invisible_edit_gets_no_retry(project, fake, launchers, monkeypatch):
    from kankan import launcher as launcher_mod

    launcher, card, tmux = devin_task(project, fake, launchers, ignore_submits=99)
    run_until(launcher, lambda: tmux.draft == PROMPT)
    tmux.type(" ")
    sent_at = launcher.delivery["sent_at"]
    tmux.activity = sent_at + 1
    monkeypatch.setattr(launcher_mod, "_wall", lambda: sent_at + 60)

    run_until(launcher, lambda: (launcher.delivery or {}).get("failed"))
    assert tmux.keys == [] and tmux.submitted == []
    assert "Check the composer and transcript" in delivery_errors(fake, card["id"])[0]


def test_earlier_turn_activity_does_not_confirm_an_edited_devin_forward(project, fake, launchers):
    launcher, card, tmux, held = waiting_devin(project, fake, launchers, ignore_submits=99)
    run_until(launcher, lambda: tmux.draft == held)
    delivery = launcher.delivery
    before = launcher.load().comment_cursor.get(card["id"])
    tmux.type(" edited by a member")
    launcher.update(lambda state: setattr(state, "task_activity", {
        "task_id": launcher.held_task["id"], "turn": "earlier-turn", "at": delivery["sent_at"] + 1,
    }))

    run_until(launcher, lambda: (launcher.delivery or {}).get("failed"))
    assert launcher.load().comment_cursor.get(card["id"]) == before
    assert launcher.load().pending_forward["status"] == "sending"
    assert acknowledgements(fake, card["id"]) == []
    assert tmux.submitted == [PROMPT] and tmux.keys == []

    tmux.draft = held
    tmux.user_enter()
    run_until(launcher, lambda: launcher.load().pending_forward is None)
    assert launcher.load().comment_cursor[card["id"]] == "6b0000000000000000000001"
    assert len(acknowledgements(fake, card["id"])) == 1


def test_forward_activity_without_an_attributable_echo_does_not_confirm(monkeypatch):
    from types import SimpleNamespace
    from kankan import devindelivery
    from kankan.adapters import Classification

    launcher = SimpleNamespace(task={"resumed": False}, last_screen=SCREENS["devin"]["ready"])
    delivery = {"text": "a member reply", "initial": False}
    monkeypatch.setattr(devindelivery, "current", lambda *args: True)
    monkeypatch.setattr(devindelivery, "history", lambda *args: "")
    monkeypatch.setattr(devindelivery, "devin_new_echo", lambda *args: False)
    monkeypatch.setattr(devindelivery, "activity", lambda *args: True)
    for draft in ("unknown", "empty"):
        monkeypatch.setattr(devindelivery, "composer", lambda *args: draft)
        assert devindelivery.evidence(launcher, Classification("unknown"), delivery) == draft


def test_devin_operator_input_counts_same_second_and_detached_activity():
    from types import SimpleNamespace
    from kankan import devindelivery

    tmux = SimpleNamespace(session_activity=lambda session: 100.0)
    launcher = SimpleNamespace(session="session", tmux=tmux)
    assert devindelivery.operator_input(launcher, 100.9)
    tmux.session_activity = lambda session: 99.0
    assert not devindelivery.operator_input(launcher, 100.9)
    tmux.session_activity = lambda session: None
    assert devindelivery.operator_input(launcher, 100.9)


def test_devin_excerpt_draft_is_not_acknowledged(project, fake, launchers):
    rule = "─" * 40
    held = "reply\n" + rule + "\n❭ Guide Devin while it works\n" + rule + "\n  SWE-2.1 Medium · bypass"
    launcher, card, tmux, _ = waiting_devin(project, fake, launchers, ignore_submits=99, held=held)
    run_until(launcher, lambda: tmux.draft == held)
    run_steps(launcher, 40)
    assert acknowledgements(fake, card["id"]) == []
    assert tmux.submitted == [PROMPT] and tmux.draft == held
    assert launcher.load().pending_forward["status"] == "sending"


def test_board_keys_changed_unknown_devin_forward_is_not_confirmed(project, fake, launchers):
    launcher, card, tmux, held = waiting_devin(project, fake, launchers, ignore_submits=99, layout="unknown")
    run_until(launcher, lambda: tmux.draft == held)
    launcher.send_user_key("x")
    launcher.send_user_key("Enter")
    run_until(launcher, lambda: (launcher.delivery or {}).get("failed"))
    assert tmux.submitted == [PROMPT, held + "x"]
    assert "Check the composer and transcript" in delivery_errors(fake, card["id"])[0]
    assert acknowledgements(fake, card["id"]) == []
    assert launcher.load().pending_forward["status"] == "sending"


def test_board_enter_confirms_unchanged_devin_forward_by_echo(project, fake, launchers):
    launcher, card, tmux, held = waiting_devin(project, fake, launchers, ignore_submits=99)
    run_until(launcher, lambda: tmux.draft == held)
    launcher.send_user_key("Enter")
    run_steps(launcher, 3)
    assert tmux.submitted == [PROMPT, held]
    assert len(acknowledgements(fake, card["id"])) == 1
    assert launcher.load().pending_forward is None


def test_old_working_box_above_unknown_controls_does_not_confirm_forward(project, fake, launchers):
    launcher, card, tmux, held = waiting_devin(project, fake, launchers, ignore_submits=99, layout='unknown')
    run_until(launcher, lambda: tmux.draft == held)
    rule = '─' * 40
    tmux.cover('\n'.join([rule, '❭ Guide Devin while it works', rule, 'SWE-2.1 Medium · bypass',
                           rule, '» Type here', rule, 'unknown footer']))
    run_until(launcher, lambda: (launcher.delivery or {}).get('failed'))
    assert acknowledgements(fake, card['id']) == []
    assert tmux.submitted == [PROMPT] and tmux.draft == held
    assert 'Check the composer and transcript' in delivery_errors(fake, card['id'])[0]


# ---------------------------------------------------------------------- a lost task (done-prefix F§4, T§2)
def working_card(project, fake, launchers, instance="impl-claude-1", stage="impl"):
    """A launcher of ``instance`` working on a card of ``stage``, whose title carries the working prefix."""
    card = fake.add_card(project.cfg.lists[stage], "Task")
    launcher = launchers(instance)
    reserve(project, card, launcher.instance, "c" * 16, stage=stage)
    launcher.fresh_agent = True
    works_on_prompt(launcher)
    run_steps(launcher, 4)
    assert launcher.state == "working"
    assert title_of(fake, card) == "\U0001F477 Task"
    return launcher, card


def title_of(fake, card):
    return fake.state["cards"][card["id"]]["name"]


def change_record(project, card, **changes):
    value = project.refs.read(card_ref(card["id"]))
    record = Record.from_blob(value.meta).evolve(**changes)
    assert project.refs.update(card_ref(card["id"]), project.refs.write_blob(record.to_dict()), value.oid)


def integrated_card(project, fake, launchers):
    """An integration task after `kankan integrate`, before `kankan done`: the record is ``done`` with its merge and
    the move to `Done` pending, and still names the integrator."""
    launcher, card = working_card(project, fake, launchers, "integration-claude-1", "integration")
    merge = subprocess.run(["git", "rev-parse", "HEAD"], cwd=project.paths.repo, check=True, capture_output=True,
                           text=True).stdout.strip()
    change_record(project, card, stage="done", merge=merge, tested=merge, from_list=project.cfg.lists["integration"],
                  target_list=project.cfg.lists["done"],
                  pending_comment={"op_id": f"integrated-{merge}", "text": "integrated"})
    assert not launcher.held_task.get("integration_closeout")
    launcher.board_check(force=True)  # the launcher's own convergence wins over `kankan done`
    assert record_of(project, card["id"]) is None and launcher.task is not None
    assert fake.state["cards"][card["id"]]["idList"] == project.cfg.lists["done"]
    assert title_of(fake, card) == "\U0001F477 Task"
    return launcher, card


def test_a_card_moved_to_done_by_the_launcher_loses_its_prefix_when_the_task_is_lost(project, fake, launchers):
    launcher, card = integrated_card(project, fake, launchers)
    launcher.board_check(force=True)
    assert launcher.task is None
    assert title_of(fake, card) == "Task"


def test_a_card_the_user_moved_from_done_loses_its_prefix_when_the_task_is_lost(project, fake, launchers):
    launcher, card = integrated_card(project, fake, launchers)
    released = fake.add_list(project.cfg.board_id, "Released")
    fake.user_move(card["id"], released["id"])
    launcher.board_check(force=True)
    assert launcher.task is None
    assert title_of(fake, card) == "Task"
    assert fake.state["cards"][card["id"]]["idList"] == released["id"]


@pytest.mark.parametrize("changes", [{"holder": "impl-claude-2", "assignment": "d" * 16},
                                     {"session": "another-session"}], ids=["another-holder", "another-session"])
def test_a_card_taken_by_another_holder_keeps_its_prefix_when_the_task_is_lost(project, fake, launchers, changes):
    launcher, card = working_card(project, fake, launchers)
    change_record(project, card, **changes)
    launcher.board_check(force=True)
    assert launcher.task is None
    assert title_of(fake, card) == "\U0001F477 Task"


def test_a_lost_task_with_an_unreadable_record_leaves_the_title(project, fake, launchers):
    launcher, card = working_card(project, fake, launchers)
    value = project.refs.read(card_ref(card["id"]))
    blob = project.refs.write_blob({"schema": SCHEMA})  # parses as a blob, not as a record: no card
    assert project.refs.update(card_ref(card["id"]), blob, value.oid)
    launcher.board_check(force=True)
    assert launcher.task is None
    assert title_of(fake, card) == "\U0001F477 Task"


def test_a_lost_task_whose_record_has_no_holder_loses_the_prefix(project, fake, launchers):
    launcher, card = working_card(project, fake, launchers)
    change_record(project, card, **activation.HOLDER_FIELDS)
    launcher.board_check(force=True)
    assert launcher.task is None
    assert title_of(fake, card) == "Task"


def test_a_done_signal_keeps_the_normalized_mark(project, fake, launchers):
    launcher, card = working_card(project, fake, launchers)
    fake.state["cards"][card["id"]]["name"] = "\u2705 Task"
    change_record(project, card, **activation.HOLDER_FIELDS)
    instancestate.write_signal(project.paths, launcher.instance, launcher.task["id"], "done")
    launcher.tmux.show("ready")
    run_steps(launcher, 8)
    assert launcher.state == "idle" and launcher.task is None
    assert title_of(fake, card) == "\u2705 Task"


@pytest.mark.parametrize(("title", "expected"), [
    ("\U0001F6A6 Task", "Task"),
    ("\U0001F477 \U0001F6A6 Task", "Task"),
    ("\u2705 \U0001F6A6 Task", "\u2705 Task"),
    ("\U0001F6A6 \u2705 Task", "\u2705 Task"),
    ("\U0001F477 \u2705 \U0001F6A6 Task", "\u2705 Task"),
])
def test_clear_prefix_removes_waiting_prefix_and_keeps_normalized_mark(project, fake, launchers, title, expected):
    launcher, card = working_card(project, fake, launchers)
    fake.state["cards"][card["id"]]["name"] = title
    change_record(project, card, **activation.HOLDER_FIELDS)
    launcher.clear_prefix(card["id"])
    assert title_of(fake, card) == expected
