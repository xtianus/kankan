"""A held card's user actions and inputs seen by its launcher (agents technical §5.6, workflow technical §7.3, §19,
§20.3), in-process with a fake tmux and virtual time: `HOLD` and moves (suspension request, or the direct release of
a ``waitinguser`` holder), resuming a waiting task, title prefixes, approval ticks, the `question` label on a held
analysis card, and forwarded comments (review focus 2: the user's action wins)."""
import dataclasses
import json
import os
import time

import pytest

from kankan.refstore import card_ref
from kankan import agentcmds, analysis, boardsettings, checklists, clock, instances, instancestate, prefix, promptcache
from kankan.errors import KankanError, Status
from kankan.adapters import Classification
from kankan.agentstatus import Event
from kankan.cards import Record
from kankan.launcher import AwaitingWrite, Write
from kankan.config import save_config
from tests.helpers import bind_project
from tests.launcher_fakes import make_launcher, release, run_steps

CLAUDE = "claude-opus55-medium"
CODEX = "codex-gpt61sol-high"
WORKING = prefix.PREFIXES["working"]
WARM = prefix.PREFIXES["waitinguser_warm"]
COLD = prefix.PREFIXES["waitinguser_cold"]


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch, virtual_time):
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=False, ready_settle_seconds=2,
                              wait_poll_seconds=5, poll_seconds=5, idle_ready_minutes=1)
    project.cfg.agents = {"phases": {phase: [{"type": CLAUDE, "max": 2}, {"type": CODEX, "max": 1}]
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


def working(project, fake, launcher, list_key="impl", stage="impl", title="Task", holder_type=CLAUDE, **fields):
    """A card activated by ``launcher`` whose agent took the prompt: the instance is working."""
    card = fake.add_card(project.cfg.lists[list_key], title)
    record = Record(card=card["id"], short=card["shortLink"], stage=stage, holder=launcher.instance,
                    holder_type=holder_type, assignment=card["id"][-16:].rjust(16, "0"), held="assigned", **fields)
    project.refs.create(card_ref(card["id"]), project.refs.write_blob(record.to_dict()))

    def react(text):
        if text.startswith("Run the current kankan task") or text.startswith("kankan:") or \
                text.startswith("New comments"):
            launcher.tmux.show("working")
    launcher.tmux.on_paste = react
    launcher.fresh_agent = True
    run_steps(launcher, 4)
    assert launcher.state == "working", launcher.state
    return card


def waiting(project, launcher):
    """The agent asked: signal ``waiting``, then its turn ends."""
    instancestate.write_signal(project.paths, launcher.instance, launcher.task["id"], "waiting")
    run_steps(launcher, 1)
    launcher.tmux.show("ready")
    run_steps(launcher, 1)
    assert launcher.state == "waiting_human"


def name_of(fake, card_id):
    return fake.state["cards"][card_id]["name"]


def test_waitinguser_clean_task_released_directly_dirty_gets_request(project, fake, launchers):
    """WF§15 tests 15, 18: `HOLD` on a waiting holder's task card: with a clean worktree the launcher releases it
    directly (record holder cleared, prefix removed, card left in its list, no message to the agent); with a dirty
    worktree it sends the suspension request, so the work is committed before the yield."""
    launcher = launchers()
    clean = working(project, fake, launcher, title="Clean")
    waiting(project, launcher)
    fake.user_label(clean["id"], project.cfg.labels["hold"])
    pastes = len(launcher.tmux.pastes)
    run_steps(launcher, 6)
    record = record_of(project, clean["id"])
    assert record.holder is None and fake.state["cards"][clean["id"]]["idList"] == project.cfg.lists["impl"]
    assert name_of(fake, clean["id"]) == "Clean" and launcher.task is None and launcher.state == "idle"
    assert len(launcher.tmux.pastes) == pastes

    other = launchers("impl-claude-2")
    dirty = working(project, fake, other, title="Dirty")
    waiting(project, other)
    (project.paths.worktree_root / other.instance / "wip.txt").write_text("work in progress")
    fake.user_label(dirty["id"], project.cfg.labels["hold"])
    run_steps(other, 6)
    assert other.tmux.pastes[-1] == ("kankan: commit your work in progress and run `kankan yield`; the card was put "
                                     "on HOLD.")
    assert other.state == "suspending" and record_of(project, dirty["id"]).holder == other.instance
    # the request is sent once
    run_steps(other, 12)
    assert sum("kankan yield" in text for text in other.tmux.pastes) == 1


def test_user_move_of_a_working_card_sends_the_request_once_and_never_moves_it_back(project, fake, launchers):
    launcher = launchers()
    card = working(project, fake, launcher)
    fake.user_move(card["id"], project.cfg.lists["blocked"])
    launcher.tmux.show("ready")
    run_steps(launcher, 12)
    assert sum("the card was moved by a user" in text for text in launcher.tmux.pastes) == 1
    assert fake.state["cards"][card["id"]]["idList"] == project.cfg.lists["blocked"]
    assert launcher.state == "suspending"


def test_resume_waitinguser_without_new_input_does_not_reprompt(project, fake, launchers):
    """Workflow T§19.3: a launcher restarted while its task waited for the user goes back to waiting without a
    prompt; with a board member's comment that arrived meanwhile it prompts the agent again."""
    launcher = launchers()
    card = working(project, fake, launcher)
    waiting(project, launcher)
    release(project, launcher)

    again = make_launcher(project, launcher.instance, state=None)
    try:
        again.resume_held()
        again.agent_ready()
        assert again.state == "waiting_human" and again.writes == []
        assert again.task["resumed"] is True and again.task["id"].endswith("-1")
        run_steps(again, 3)
        assert again.tmux.pastes == []
    finally:
        release(project, again)

    fake.user_comment(card["id"], "Use the second option.")
    third = make_launcher(project, launcher.instance, state=None)
    third.update(lambda state: setattr(state, "state", "waitinguser"))  # as the stopped launcher left it
    try:
        third.resume_held()
        third.agent_ready()
        assert third.state == "working"
        assert [w.text for w in third.writes] == ["Run the current kankan task (kankan-implementation skill)."]
    finally:
        release(project, third)


def test_prefix_follows_state_and_user_removal_not_undone(project, fake, launchers):
    """WF§15 test 24: the prefix follows the derived state (working, then waiting with a cold cache); a prefix the
    user removed is not put back while the state stays; the next state change writes its own; the end of the task
    removes it."""
    launcher = launchers()
    card = working(project, fake, launcher)
    assert name_of(fake, card["id"]) == WORKING + "Task"
    fake.state["cards"][card["id"]]["name"] = "Task (renamed)"  # the user edits the title and drops the prefix
    run_steps(launcher, 12)
    assert name_of(fake, card["id"]) == "Task (renamed)"
    waiting(project, launcher)
    run_steps(launcher, 1)
    # agents T§5.7: without a status channel the ready screen ends the turn, so the estimated expiry is warm
    assert launcher.load().turn_ended_at is not None
    assert name_of(fake, card["id"]) == WARM + "Task (renamed)"
    instancestate.write_signal(project.paths, launcher.instance, launcher.task["id"], "done")
    value = project.refs.read(card_ref(card["id"]))
    released = Record.from_blob(value.meta).evolve(holder=None, assignment=None, held=None, session=None,
                                                   holder_type=None)
    project.refs.update(card_ref(card["id"]), project.refs.write_blob(released.to_dict()), value.oid)
    run_steps(launcher, 4)
    assert name_of(fake, card["id"]) == "Task (renamed)"


def handed_over(project, card, progress):
    """The agent's hand-over (Task 14's `done --spec|--plan`) as it leaves the record: the step at its approval."""
    value = project.refs.read(card_ref(card["id"]))
    record = Record.from_blob(value.meta).evolve(analysis=progress)
    assert project.refs.update(card_ref(card["id"]), project.refs.write_blob(record.to_dict()), value.oid)


def tick(project, card_id, item, ticked=True):
    checklists.ensure_items(project.board, project.trello.card(card_id), checklists.USER_COMMANDS, [(item, ticked)])


def test_approval_tick_advances_or_completes_analysis_and_question_label_while_held_suspends(project, fake,
                                                                                               launchers):
    """Workflow T§7.3: while the step is `approve_A`, the waiting holder's poll reads the item: ticked, the step
    advances and the agent is told to go on; the last approval completes the analysis without waking the agent (the
    card moves to `Implementation`). The `question` label added to a held analysis card suspends it (T§7.1)."""
    analyst = launchers("analysis-claude-1")
    first = working(project, fake, analyst, list_key="analysis", stage="analysis", title="First",
                    analysis={"step": "classify"})
    handed_over(project, first, {"step": "approve_functional", "selected": {"functional": True},
                                 "files": {"functional": {"path": "aispecs/x_spec_functional.md"}}})
    waiting(project, analyst)
    tick(project, first["id"], analysis.APPROVAL_ITEMS["functional"])
    run_steps(analyst, 8)
    assert analyst.tmux.pastes[-1] == "kankan: `Functional spec accepted` ticked; go on with your task."
    assert record_of(project, first["id"]).analysis["step"] == "technical"
    assert analyst.state == "working"
    # an untick now changes nothing: the step never goes back
    tick(project, first["id"], analysis.APPROVAL_ITEMS["functional"], ticked=False)
    run_steps(analyst, 6)
    assert record_of(project, first["id"]).analysis["step"] == "technical"

    closer = launchers("analysis-claude-2")
    last = working(project, fake, closer, list_key="analysis", stage="analysis", title="Last",
                   analysis={"step": "classify"})
    handed_over(project, last, {"step": "approve_plan", "selected": {"functional": False, "technical": False,
                                                                      "plan": True},
                                "files": {"plan": {"path": "aiplans/x_plan.md"}}})
    waiting(project, closer)
    pastes = len(closer.tmux.pastes)
    tick(project, last["id"], analysis.APPROVAL_ITEMS["plan"])
    run_steps(closer, 8)
    assert fake.state["cards"][last["id"]]["idList"] == project.cfg.lists["impl"]
    assert len(closer.tmux.pastes) == pastes and closer.task is None and closer.state == "idle"

    asker = launchers("analysis-claude-3")
    asked = working(project, fake, asker, list_key="analysis", stage="analysis", title="Asked",
                    analysis={"step": "classify"})
    fake.user_label(asked["id"], project.cfg.labels["question"])
    asker.tmux.show("ready")
    run_steps(asker, 8)
    assert "given the `question` label" in asker.tmux.pastes[-1]


def test_waitinguser_answer_resumes_beside_working_instance(project, fake, launchers):
    """AF§12 test 5: a member's comment on the waiting instance's card is forwarded to its agent (one prompt, the
    `fwd-` comment, `Answer needed` of the question removed) while another instance keeps working undisturbed;
    kankan's own comments are not forwarded."""
    busy = launchers("impl-claude-1")
    working(project, fake, busy, title="Busy")
    asking = launchers("impl-claude-2")
    card = working(project, fake, asking, title="Asking")
    from kankan import labels
    labels.set_label(project, card["id"], project.cfg.labels["answer_needed"], "ask", asking.store)
    waiting(project, asking)
    run_steps(asking, 6)
    fake.user_comment(card["id"], "Take the blue one.")
    busy_pastes = list(busy.tmux.pastes)
    for _ in range(8):
        run_steps(asking, 1)
        run_steps(busy, 1)
    forwards = [text for text in asking.tmux.pastes if text.startswith("New comments on the card:")]
    assert len(forwards) == 1 and "Take the blue one." in forwards[0]
    assert asking.state == "working" and busy.state == "working" and busy.tmux.pastes == busy_pastes
    assert [c for c in fake.card_comments(card["id"]) if c.startswith("kankan: forwarded to the agent.")]
    assert project.cfg.labels["answer_needed"] not in fake.state["cards"][card["id"]]["idLabels"]


def test_approval_poll_does_not_consume_a_tick_under_hold(project, fake, launchers):
    from kankan import forward

    analyst = launchers("analysis-claude-1")
    card = working(project, fake, analyst, list_key="analysis", stage="analysis", analysis={"step": "classify"})
    handed_over(project, card, {"step": "approve_functional", "selected": {"functional": True},
                                "files": {"functional": {"path": "aispecs/x_spec_functional.md"}}})
    waiting(project, analyst)
    tick(project, card["id"], analysis.APPROVAL_ITEMS["functional"])
    fake.user_label(card["id"], project.cfg.labels["hold"])
    assert not forward.approval(analyst)
    assert record_of(project, card["id"]).analysis["step"] == "approve_functional"


def test_delivered_suspension_visible_to_task_and_yield(project, fake, launchers, monkeypatch):
    from tests.agent_helpers import Agent, Agents

    launcher = launchers()
    card = working(project, fake, launcher)
    fake.user_label(card["id"], project.cfg.labels["hold"])
    launcher.tmux.show("ready")
    for _ in range(10):
        run_steps(launcher, 1)
        if launcher.state == "suspending":
            break
    assert launcher.state == "suspending" and launcher.load().suspend_requested is None
    agent = Agent(Agents(project, fake, monkeypatch), launcher.lease)
    assert agent.ok("task")["kind"] == "hold_wip"
    assert agent.ok("yield")["cause"] == "hold"
    assert record_of(project, card["id"]).cause == "hold"


def test_unconfirmed_forward_does_not_consume_or_acknowledge_input(project, fake, launchers):
    from kankan import messages

    launcher = launchers()
    card = working(project, fake, launcher)
    waiting(project, launcher)
    before = launcher.load().comment_cursor.get(card["id"])
    launcher.tmux.on_paste = lambda _: None  # the pane does not accept the paste
    fake.user_comment(card["id"], "Keep this answer until delivery is confirmed.")
    for _ in range(10):
        run_steps(launcher, 1)
        if launcher.tmux.pastes[-1].startswith("New comments"):
            break
    assert launcher.tmux.pastes[-1].startswith("New comments")
    assert launcher.load().comment_cursor.get(card["id"]) == before
    assert not any(c.startswith(messages.FORWARDED) for c in fake.card_comments(card["id"]))
    launcher.tmux.show("working")
    run_steps(launcher, 2)
    assert launcher.load().comment_cursor.get(card["id"]) != before
    assert sum(c.startswith(messages.FORWARDED) for c in fake.card_comments(card["id"])) == 1


@pytest.mark.parametrize("point", ["v2_after_cursor_save", "v2_before_forward_paste"])
def test_forward_survives_crash_before_paste_and_new_task_id(project, fake, launchers, monkeypatch, point):
    """A crash once the forward is queued (``v2_after_cursor_save``) or just before its paste: the restarted
    launcher, under a new task ID, delivers the comment once and acknowledges it once."""
    from kankan import faults, messages

    launcher = launchers()
    card = working(project, fake, launcher)
    waiting(project, launcher)
    fake.user_comment(card["id"], "An answer after the ask.")
    monkeypatch.setenv("KANKAN_FAULT", point)
    with pytest.raises(faults.SimulatedCrash):
        run_steps(launcher, 12)
    monkeypatch.delenv("KANKAN_FAULT")
    previous = launcher.load()
    release(project, launcher)
    restarted = launchers(launcher.instance, state=None)
    restarted.fresh_agent = True
    restarted.resume_held(previous)
    restarted.set_state(restarted.resume_state)
    restarted.tmux.on_paste = lambda _: restarted.tmux.show("working")
    run_steps(restarted, 10)
    assert restarted.task["id"] != previous.task["id"]
    assert sum("An answer after the ask." in text for text in restarted.tmux.pastes) == 1
    assert sum(c.startswith(messages.FORWARDED) for c in fake.card_comments(card["id"])) == 1


def test_resumed_holder_receives_a_suspension_for_persistent_hold(project, fake, launchers):
    launcher = launchers()
    card = working(project, fake, launcher)
    fake.user_label(card["id"], project.cfg.labels["hold"])
    launcher.tmux.show("ready")
    for _ in range(10):
        run_steps(launcher, 1)
        if launcher.state == "suspending":
            break
    previous = launcher.load()
    assert previous.task["suspend_cause"] == "hold"
    release(project, launcher)

    restarted = launchers(launcher.instance, state=None)
    restarted.resume_held(previous)
    restarted.set_state(restarted.resume_state)
    run_steps(restarted, 10)
    assert restarted.state == "suspending"
    assert len(restarted.tmux.pastes) == 1 and "kankan yield" in restarted.tmux.pastes[0]


@pytest.fixture
def wall_time(monkeypatch, virtual_time):
    """Wall time advancing with the virtual offset, as monotonic time does."""
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + virtual_time[0])
    return virtual_time


class FakeStatusChannel:
    """A status channel whose periods always open and whose events are queued by the test."""

    def __init__(self, config):
        self.config = config
        self.pipe_error = None
        self.queued = []
        self.periods = []

    def listen(self, reason, hard_deadline):
        self.periods.append(reason)
        return True

    def start_reader(self):
        pass

    def events(self):
        events, self.queued = self.queued, []
        return events

    def unknown_values(self):
        return []

    def stop(self):
        pass


def codex_working(project, fake, launchers):
    launcher = launchers("impl-codex-1", harness="codex", agent_type=CODEX)
    assert launcher.adapter.status is not None
    launcher.status_channel = FakeStatusChannel(launcher.adapter.status)
    card = working(project, fake, launcher, holder_type=CODEX)
    assert launcher.status_channel.periods == ["confirmation"] and not launcher.status_listening
    return launcher, card


def test_codex_waiting_mid_turn_turns_warm_at_the_ready_screen_and_cold_at_expiry(project, fake, launchers,
                                                                                  wall_time):
    """Agents T§5.7 with a status channel: `kankan ask` signals `waiting` while the turn goes on (cold, no turn end);
    the ready screen after working records the turn end with no status period listening and the prefix turns warm at
    once; the estimated expiry passing during the wait turns it cold on the next board check."""
    launcher, card = codex_working(project, fake, launchers)
    instancestate.write_signal(project.paths, launcher.instance, launcher.task["id"], "waiting")
    run_steps(launcher, 1)
    assert launcher.state == "waiting_human" and launcher.load().turn_ended_at is None
    assert name_of(fake, card["id"]) == COLD + "Task"
    launcher.next_board_check = clock.monotonic() + 100  # the prefix must not wait for the board check
    launcher.tmux.show("ready")
    before = time.time()
    run_steps(launcher, 1)
    ended = launcher.load().turn_ended_at
    assert ended is not None and ended >= before
    assert name_of(fake, card["id"]) == WARM + "Task"
    launcher.next_board_check = 0.0
    wall_time[0] += promptcache.lifetime_seconds(launcher.adapter) + launcher.setting("wait_poll_seconds")
    run_steps(launcher, 1)
    assert launcher.state == "waiting_human" and launcher.load().turn_ended_at == ended
    assert name_of(fake, card["id"]) == COLD + "Task"


def test_codex_ready_event_while_waiting_records_the_event_time(project, fake, launchers, wall_time):
    """A `ready` status event read in `waiting_human` during a status period records the event's wall time and
    refreshes the prefix at once."""
    launcher, card = codex_working(project, fake, launchers)
    instancestate.write_signal(project.paths, launcher.instance, launcher.task["id"], "waiting")
    run_steps(launcher, 1)
    assert launcher.open_status_period("confirmation", 25)
    launcher.status_channel.queued.append(Event("ready", "idle", clock.monotonic() - 3))
    expected = time.time() - 3
    launcher.read_status_events()
    assert abs(launcher.load().turn_ended_at - expected) < 1
    assert name_of(fake, card["id"]) == WARM + "Task"


class ClosingStatusChannel(FakeStatusChannel):
    """Events held back until the period's closing drain (``stop``)."""

    def __init__(self, config):
        super().__init__(config)
        self.on_stop = []

    def stop(self):
        self.queued.extend(self.on_stop)
        self.on_stop = []


@pytest.mark.parametrize("event_seen", [True, "on_close", False])
def test_codex_short_turn_confirmed_by_status_records_its_end(project, fake, launchers, wall_time, event_seen):
    """A prompt confirmed by a `busy` event in a poll that shows the ready screen (the turn was too short for a
    working screen): the delivery check closes the listener, and the turn end is the `ready` event's earlier time when
    the period read one, also in its closing drain, else the time of the next poll's ready screen (the confirming
    poll's screen was captured before the status was read)."""
    launcher = launchers("impl-codex-1", harness="codex", agent_type=CODEX)
    channel = launcher.status_channel = ClosingStatusChannel(launcher.adapter.status)
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    record = Record(card=card["id"], short=card["shortLink"], stage="impl", holder=launcher.instance,
                    holder_type=CODEX, assignment=card["id"][-16:].rjust(16, "0"), held="assigned")
    project.refs.create(card_ref(card["id"]), project.refs.write_blob(record.to_dict()))

    def react(text):  # the agent's whole turn happens between two polls: the screen never shows working
        if text.startswith("Run the current kankan task"):
            now = clock.monotonic()
            channel.queued.append(Event("busy", "working", now + 0.1))
            (channel.on_stop if event_seen == "on_close" else channel.queued if event_seen else []).append(
                Event("ready", "idle", now + 0.2))
    launcher.tmux.on_paste = react
    launcher.fresh_agent = True
    for _ in range(8):
        before = time.time()
        run_steps(launcher, 1)
        if launcher.awaiting is None and launcher.state == "working":
            break
    assert channel.periods == ["confirmation"] and not launcher.status_listening
    if event_seen:
        ended = launcher.load().turn_ended_at
        assert ended is not None and ended < before  # the event's time, before the confirming poll
        run_steps(launcher, 1)
        assert launcher.load().turn_ended_at == ended  # the next ready screen does not move it
    else:
        assert launcher.load().turn_ended_at is None
        before = time.time()
        run_steps(launcher, 1)
        ended = launcher.load().turn_ended_at
        assert ended is not None and ended >= before


class SwitchingStatusChannel(FakeStatusChannel):
    """Reading a queued `busy` event switches the pane to working: the agent started after the poll's capture."""

    def __init__(self, config, tmux):
        super().__init__(config)
        self.tmux = tmux

    def events(self):
        events = super().events()
        if any(event.status == "busy" for event in events):
            self.tmux.show("working")
        return events


def test_codex_question_turn_ended_by_ready_event_in_the_confirming_poll(project, fake, launchers, wall_time):
    """Team review: `busy` and `ready` read together while confirming a question card's prompt end the turn, so its
    journal and commit check runs in that poll although the screen it captured is stale."""
    launcher, card = codex_working(project, fake, launchers)
    checks = []
    launcher.question_turn_ended = lambda: checks.append(launcher.load().turn_ended_at)
    launcher.task = dict(launcher.task, kind="question")
    launcher.last_cls = "ready"
    assert launcher.open_status_period("confirmation", 25)
    now = clock.monotonic()
    launcher.awaiting = AwaitingWrite("prompt", now - 1, time.time() - 1)
    launcher.delivery = {"kind": "prompt", "attempt": 1, "n": 0, "failed": False, "label_set": False}
    launcher.status_channel.queued += [Event("busy", "working", now - 0.75), Event("ready", "idle", now - 0.5)]
    launcher.turn_recorded = launcher.screen_stale = False
    launcher.check_delivery(Classification("ready"))
    launcher.track_turn(Classification("ready"))
    assert len(checks) == 1 and checks[0] is not None and launcher.last_cls == "ready"
    launcher.turn_recorded = launcher.screen_stale = False
    launcher.track_turn(Classification("ready"))
    assert len(checks) == 1  # the next ready screen starts no second check


def test_codex_ready_capture_before_busy_ends_no_turn(project, fake, launchers, wall_time):
    """Review 1: a poll captures the ready screen, then its delivery check reads `busy` while the agent starts
    working. That capture ends no turn: after a mid-turn `waiting` the card stays cold until the pane is ready."""
    launcher = launchers("impl-codex-1", harness="codex", agent_type=CODEX)
    channel = launcher.status_channel = SwitchingStatusChannel(launcher.adapter.status, launcher.tmux)
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    record = Record(card=card["id"], short=card["shortLink"], stage="impl", holder=launcher.instance,
                    holder_type=CODEX, assignment=card["id"][-16:].rjust(16, "0"), held="assigned")
    project.refs.create(card_ref(card["id"]), project.refs.write_blob(record.to_dict()))

    def react(text):  # the pane stays ready until the delivery check reads `busy`
        if text.startswith("Run the current kankan task"):
            channel.queued.append(Event("busy", "working", clock.monotonic() + 0.1))
    launcher.tmux.on_paste = react
    launcher.fresh_agent = True
    for _ in range(8):
        run_steps(launcher, 1)
        if launcher.awaiting is None and launcher.state == "working":
            break
    assert channel.periods == ["confirmation"] and not launcher.status_listening
    assert launcher.load().turn_ended_at is None
    instancestate.write_signal(project.paths, launcher.instance, launcher.task["id"], "waiting")
    run_steps(launcher, 2)
    assert launcher.state == "waiting_human" and launcher.load().turn_ended_at is None
    assert name_of(fake, card["id"]) == COLD + "Task"
    launcher.tmux.show("ready")
    run_steps(launcher, 1)
    assert launcher.load().turn_ended_at is not None
    assert name_of(fake, card["id"]) == WARM + "Task"


def test_claude_exact_expiry_prevails_over_the_estimate(project, fake, launchers, wall_time):
    """Claude Code's exact reading for the current agent process decides the prefix: warm before the reported
    expiry, cold after it on a board check while the estimate from the turn end would still be warm."""
    launcher = launchers()
    card = working(project, fake, launcher)
    instances.write_proc(project, launcher.instance, agent=os.getpid())  # this process stands for the agent
    agent = instances.read_proc(project, launcher.instance)["agent"]
    expires = time.time() + 60
    (instancestate.instances_dir(project.paths) / f"{launcher.instance}.cache.json").write_text(
        json.dumps({"agent": agent, "expires_at": expires}))
    waiting(project, launcher)
    assert launcher.load().turn_ended_at is not None
    run_steps(launcher, 1)
    assert name_of(fake, card["id"]) == WARM + "Task"
    launcher.next_board_check = 0.0
    wall_time[0] += 120
    run_steps(launcher, 1)
    assert launcher.load().turn_ended_at + promptcache.lifetime_seconds(launcher.adapter) > time.time()
    assert name_of(fake, card["id"]) == COLD + "Task"


def test_repeated_board_checks_log_one_suspend_requested(project, fake, launchers, monkeypatch):
    launcher = launchers()
    card = working(project, fake, launcher)
    events = []
    original_log = launcher.log

    def capture(event, **fields):
        events.append((event, fields))
        original_log(event, **fields)

    monkeypatch.setattr(launcher, "log", capture)
    fake.user_label(card["id"], project.cfg.labels["hold"])
    launcher.tmux.show("working")
    run_steps(launcher, 20)
    assert sum(event == "suspend_requested" for event, _ in events) == 1
    release(project, launcher)

    resumed = make_launcher(project, launcher.instance, state=None)
    try:
        monkeypatch.setattr(resumed, "log", capture)
        resumed.resume_held()
        resumed.agent_ready()
        resumed.tmux.show("working")
        run_steps(resumed, 12)
        assert sum(event == "suspend_requested" for event, _ in events) == 1
        assert record_of(project, card["id"]).holder == resumed.instance
    finally:
        release(project, resumed)


def test_suspension_cause_is_persisted_before_paste(project, fake, launchers):
    launcher = launchers()
    card = working(project, fake, launcher)
    observed = []
    def react(text):
        if "kankan yield" in text:
            state = launcher.load()
            observed.append((state.task.get("suspend_cause"), state.suspend_requested))
            fake.user_label(card["id"], project.cfg.labels["hold"], add=False)
    launcher.tmux.on_paste = react
    fake.user_label(card["id"], project.cfg.labels["hold"])
    launcher.tmux.show("ready")
    run_steps(launcher, 8)
    assert observed and observed[0][0] == "hold" and observed[0][1] is not None
    assert launcher.load().suspend_requested is None


@pytest.mark.parametrize("name,harness,agent_type", [("impl-claude-1", "claude", CLAUDE),
                                                     ("impl-codex-1", "codex", CODEX)])
def test_cancel_unsent_suspension_clears_request(project, fake, launchers, name, harness, agent_type):
    launcher = launchers(name, harness=harness, agent_type=agent_type)
    launcher.adapter = dataclasses.replace(launcher.adapter, status=None)  # the fake terminal has no status channel
    card = working(project, fake, launcher, holder_type=agent_type)
    fake.user_label(card["id"], project.cfg.labels["hold"])
    launcher.next_board_check = 0
    launcher.board_check()
    assert launcher.load().suspend_requested is not None
    fake.user_label(card["id"], project.cfg.labels["hold"], add=False)
    launcher.next_board_check = 0
    launcher.board_check()
    assert launcher.load().suspend_requested is None


def test_undone_hold_restores_the_write_it_held_back(project, fake, launchers):
    """Agent-stops T§1.2: an approval tick queued when `HOLD` arrives is sent when `HOLD` goes before the request."""
    launcher = launchers()
    card = working(project, fake, launcher)
    queued = Write("forward", "kankan: `Plan accepted` ticked; go on with your task.")
    launcher.writes = [queued]
    launcher.can_write = lambda cls, queue=False: False
    fake.user_label(card["id"], project.cfg.labels["hold"])
    launcher.next_board_check = 0
    launcher.board_check()
    assert launcher.writes == [] and launcher.load().suspend_requested is not None
    fake.user_label(card["id"], project.cfg.labels["hold"], add=False)
    launcher.next_board_check = 0
    launcher.board_check()
    assert launcher.writes == [queued] and launcher.suspended_writes == []
    assert launcher.load().suspend_requested is None


def test_sent_suspension_drops_the_writes_it_held_back(project, fake, launchers):
    launcher = launchers()
    card = working(project, fake, launcher)
    launcher.writes = [Write("forward", "kankan: `Plan accepted` ticked; go on with your task.")]
    fake.user_label(card["id"], project.cfg.labels["hold"])
    launcher.next_board_check = 0
    launcher.board_check()
    launcher.tmux.show("ready")
    run_steps(launcher, 2)
    assert launcher.state == "suspending" and launcher.suspended_writes == []


def queued_hold(project, fake, launcher):
    card = working(project, fake, launcher)
    queued = Write("forward", "held-back write")
    launcher.writes = [queued]
    fake.user_label(card["id"], project.cfg.labels["hold"])
    launcher.tmux.show("working")
    launcher.next_board_check = 0
    launcher.board_check()
    assert launcher.load().suspend_requested is not None and launcher.suspended_writes == [queued]
    return card, queued


def test_undone_hold_before_suspension_send(project, fake, launchers):
    launcher = launchers()
    card, queued = queued_hold(project, fake, launcher)
    fake.user_label(card["id"], project.cfg.labels["hold"], add=False)
    launcher.tmux.show("ready")
    cls = launcher.screen()
    pastes = len(launcher.tmux.pastes)
    assert not launcher.send_suspension(cls)
    assert len(launcher.tmux.pastes) == pastes
    assert "suspend_cause" not in launcher.load().task
    launcher.board_check()
    assert launcher.load().suspend_requested is None and launcher.writes == [queued]


def test_suspension_cleared_during_live_read(project, fake, launchers, monkeypatch):
    launcher = launchers()
    queued_hold(project, fake, launcher)
    original = agentcmds.live_suspension
    def clear(project, card_id, record):
        reason = original(project, card_id, record)
        launcher.update(lambda state: setattr(state, "suspend_requested", None))
        return reason
    monkeypatch.setattr(agentcmds, "live_suspension", clear)
    launcher.tmux.show("ready")
    pastes = len(launcher.tmux.pastes)
    assert not launcher.send_suspension(launcher.screen())
    assert len(launcher.tmux.pastes) == pastes and "suspend_cause" not in launcher.load().task


def test_suspension_live_read_failure_is_throttled(project, fake, launchers, monkeypatch, virtual_time):
    launcher = launchers()
    queued_hold(project, fake, launcher)
    original, calls = agentcmds.live_suspension, []
    def flaky(project, card_id, record):
        calls.append(clock.monotonic())
        if len(calls) == 1:
            raise KankanError(Status.NETWORK_ERROR, "offline")
        return original(project, card_id, record)
    monkeypatch.setattr(agentcmds, "live_suspension", flaky)
    launcher.tmux.show("ready")
    cls = launcher.screen()
    assert not launcher.send_suspension(cls)
    assert launcher.load().suspend_requested is not None
    assert not launcher.send_suspension(cls) and len(calls) == 1
    virtual_time[0] += 5
    assert launcher.send_suspension(cls) and len(calls) == 2


def test_suspension_uses_live_move_reason(project, fake, launchers):
    launcher = launchers()
    card, _ = queued_hold(project, fake, launcher)
    fake.user_label(card["id"], project.cfg.labels["hold"], add=False)
    fake.user_move(card["id"], project.cfg.lists["blocked"])
    launcher.tmux.show("ready")
    assert launcher.send_suspension(launcher.screen())
    assert launcher.load().task["suspend_cause"] == "moved"
