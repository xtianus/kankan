"""Automatic recovery of an Antigravity instance stalled by its quota (agy-quota-resume F§3), in-process with a fake
pane that behaves as Antigravity was observed, the fake board and virtual time. The guard on a real tmux server is in
``test_tmux.py``."""
import dataclasses
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from kankan import auto_resume as recovery, resume_input
from kankan import boardsettings, clock, instancestate, labels, login, messages, qa_answer
from kankan import launcher as launcher_mod
from kankan.cards import Record
from kankan.config import save_config
from kankan.errors import KankanError, Status
from kankan.launcher import Launcher
from kankan.refstore import card_ref
from tests.helpers import bind_project, enable_agy, enable_devin
from tests.launcher_fakes import AgyTmux, CodexTmux, DevinTmux, make_launcher, release, run_steps
from tests.test_limit_reassign import comments_with
from tests.test_question_cards import question_card, with_question_done

AGY = "agy-geminihelium-high"
CLAUDE = "claude-opus55-medium"
TYPES = {"agy": AGY, "codex": "codex-gpt61sol-high", "devin": "devin-swe21-medium"}
FAKES = {"agy": AgyTmux, "codex": CodexTmux, "devin": DevinTmux}
SCREENS = Path(__file__).parent / "fixtures" / "screens"
START = datetime(2026, 12, 31, 0, 42).astimezone()
PROMPT = "Run the current kankan task (kankan-implementation skill)."
CLOSE = ["Down", "Down", "Down", "Enter"]  # from `Upgrade to AI Ultra` to a confirmed `Not now`
FULL = [*CLOSE, "resume", "Enter"]
USAGE = ["/usage", "Enter"]  # Devin states its reset only in its usage report
RESUMED = {"agy": FULL, "codex": ["resume", "Enter"], "devin": [*USAGE, "resume", "Enter"]}  # a whole recovery
ASKED = {"agy": [], "codex": [], "devin": USAGE}  # typed as soon as the stall is seen


@pytest.fixture(autouse=True)
def no_code_check(monkeypatch):
    """The launcher's code check hashes the installed package at every step, most of these long runs' time;
    ``test_codecheck.py`` covers it."""
    monkeypatch.setattr(Launcher, "check_code", lambda self: None)


@pytest.fixture
def wall(monkeypatch, virtual_time):
    """The wall clock follows the virtual time from ``START``; ``wall(day, hour, minute)`` moves it there."""
    monkeypatch.setattr(clock, "now", lambda: START + timedelta(seconds=virtual_time[0]))

    def move(hour, minute=0, day=31):
        month, year = (12, 2026) if day == 31 else (1, 2027)
        virtual_time[0] = (datetime(year, month, day, hour, minute).astimezone() - START).total_seconds()
    return move


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch, wall, agent_path):
    enable_agy(agent_path)
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=False, ready_settle_seconds=2,
                           wait_poll_seconds=5, poll_seconds=5, idle_ready_minutes=1, write_quiet_seconds=3)
    project.cfg.agents = {"phases": {phase: [{"type": AGY, "max": 3}, {"type": CLAUDE, "max": 3}]
                                     for phase in ("analysis", "impl", "review", "integration")}}
    save_config(project.paths, project.cfg)
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "ok")
    return project


@pytest.fixture
def fake(fake_trello):
    return fake_trello


@pytest.fixture
def launcher(project):
    launcher = make_launcher(project, "impl-agy-1", harness="agy", agent_type=AGY, tmux=AgyTmux())
    yield launcher
    release(project, launcher)


def assign(project, fake, launcher, kind="task", card=None, holder_type=AGY):
    """A card assigned to ``launcher``, which has not seen it yet."""
    card = card or fake.add_card(project.cfg.lists["impl"], "Task")
    record = Record(card=card["id"], short=card["shortLink"], stage="impl", kind=kind, holder=launcher.instance,
                    holder_type=holder_type, assignment=card["id"][-16:].rjust(16, "0"), held="assigned")
    project.refs.create(card_ref(card["id"]), project.refs.write_blob(record.to_dict()))
    return card


def held(project, fake, launcher, kind="task", card=None, holder_type=AGY):
    """A card ``launcher`` works on: its prompt was submitted and the agent works."""
    card = assign(project, fake, launcher, kind, card, holder_type)
    launcher.fresh_agent = True
    run_steps(launcher, 6)
    assert launcher.state == "working"
    return card


def state_of(project, launcher):
    return instancestate.load_state(project.paths, launcher.instance)


def label_names(fake, card):
    return [fake.state["labels"][l]["name"] for l in fake.state["cards"][card["id"]]["idLabels"]
            if l in fake.state["labels"]]


def reason(project, launcher):
    entry = recovery.status_entry(state_of(project, launcher), [launcher.held_task["card"]])
    return entry["reason"] if entry else None


def record_of(project, card):
    return Record.from_blob(project.refs.read(card_ref(card["id"])).meta)


def offer_items(fake, card):
    return [(checklist["id"], item["id"]) for checklist in fake.state["checklists"].values()
            if checklist["idCard"] == card["id"] for item in checklist["checkItems"]
            if item["name"] == "Reassign to another agent"]


def resume_labels(fake, card):
    return [name for name in label_names(fake, card) if name.startswith("Resume ")]


def reset_at(project, launcher):
    value = state_of(project, launcher).limit_recovery["reset_at"]
    return None if value is None else datetime.fromisoformat(value).astimezone().strftime("%Y-%m-%d %H:%M")


def step_until(launcher, done, limit=120):
    for _ in range(limit):
        if done():
            return
        run_steps(launcher, 1)
    raise AssertionError(f"not reached: {launcher.state}, {launcher.tmux.inputs}\n{launcher.tmux.text}")


def inputs_until(launcher, count):
    step_until(launcher, lambda: len(launcher.tmux.inputs) >= count)


def go_waiting(project, launcher):
    instancestate.write_signal(project.paths, launcher.instance, launcher.task["id"], "waiting")
    launcher.tmux.finish()
    run_steps(launcher, 3)
    assert launcher.state == "waiting_human"


def request_stop(project, launcher):
    instancestate.update_state(project.paths, launcher.instance, lambda state: setattr(state, "stop_requested", True))


def take_board_down(project, launcher, patch):
    def down(*args, **kwargs):
        raise KankanError(Status.NETWORK_ERROR, "Trello timed out")
    patch.setattr(project.board, "snapshot", down)
    launcher.next_registry_check = 0.0


@pytest.fixture
def restart(project, monkeypatch):
    """The launcher gone and started again with a new agent process on a ready pane."""
    made = []

    def start(old, prepare=None):
        release(project, old)
        monkeypatch.delenv("TMUX_PANE", raising=False)
        monkeypatch.setattr(launcher_mod.procutil, "set_child_subreaper", lambda: None)
        monkeypatch.setattr(launcher_mod.procutil, "terminate_agent_tree", lambda *args, **kwargs: [])
        launcher = Launcher(project, type(old.tmux)(), old.instance)
        launcher.adapter = old.adapter
        if prepare is not None:
            prepare(launcher.tmux)

        def spawn():
            recovery.new_process(launcher)  # as the real ``spawn_agent``
            # an identity of its own, as a replacement's: a pid above the kernel's limit
            launcher.agent = SimpleNamespace(poll=lambda: None, pid=5_000_000)
            launcher.fresh_agent = launcher.settled = True
        launcher.spawn_agent = spawn
        made.append(launcher)
        launcher.start()
        launcher.pane, launcher.session = "%1", f"kk-{old.instance}"
        return launcher
    yield start
    for launcher in made:
        release(project, launcher)


@pytest.fixture
def stalled(project, fake, launcher):
    """A held card whose agent met the quota at 00:42, with the menu open and the reset at 3:16."""
    card = held(project, fake, launcher)
    launcher.tmux.exhaust()
    run_steps(launcher, 8)
    assert launcher.state == "limited"
    return card


def test_the_menu_is_closed_and_one_resume_continues_the_task(project, fake, launcher, stalled, wall):
    """F§3 test 1: nothing is sent before the end of the displayed minute; then three single moves, one confirmation on
    `Not now`, the prompt and its submission; the stall, its label and the offer end when the task goes on."""
    tmux = launcher.tmux
    assert "Resume 2026-12-31 03:16" in label_names(fake, stalled)
    wall(3, 16)
    run_steps(launcher, 30)
    assert tmux.inputs == []
    launcher.reminder_attempted, launcher.reminded_wall = True, 1.0  # reminded before the stall
    run_steps(launcher, 60)
    assert tmux.inputs == ["Down", "Down", "Down", "Enter", "resume", "Enter"]
    assert not launcher.reminder_attempted and launcher.reminded_wall is None  # `resume` sets it to work
    assert launcher.state == "working"
    assert not [name for name in label_names(fake, stalled) if name.startswith("Resume ")]
    assert state_of(project, launcher).limit_recovery is None and state_of(project, launcher).limit_episode is None
    assert tmux.pastes == ["Run the current kankan task (kankan-implementation skill)."]


@pytest.mark.parametrize("selected", [0, 1, 2, 3, None], ids=["upgrade", "credits", "model", "not-now", "closed"])
def test_recovery_from_each_menu_position(project, launcher, stalled, wall, selected):
    """F§3 test 1: from each selected row, and with the menu already closed below the visible notice."""
    tmux = launcher.tmux
    tmux.menu = selected
    tmux.render()
    wall(3, 17)
    run_steps(launcher, 60)
    moves = [] if selected is None else ["Down"] * (3 - selected) + ["Enter"]
    assert tmux.inputs == [*moves, "resume", "Enter"]
    assert launcher.state == "working" and state_of(project, launcher).limit_recovery is None


UNKNOWN_MENUS = {
    "another-order": lambda text: text.replace("  Add AI credits\n", "  Swapped\n").replace(
        "  Switch model\n", "  Add AI credits\n").replace("  Swapped\n", "  Switch model\n"),
    "extra-option": lambda text: text.replace("  Not now\n", "  Buy seats\n  Ask an administrator\n  Not now\n"),
    "two-markers": lambda text: text.replace("\n  Not now\n", "\n> Not now\n"),
    "no-marker": lambda text: text.replace("> Upgrade", "  Upgrade"),
    "changed-footer": lambda text: text.replace("enter Select", "enter Confirm"),
}


@pytest.mark.parametrize("form", UNKNOWN_MENUS)
def test_an_unknown_menu_gets_no_input(project, launcher, stalled, wall, form):
    """F§3 test 2: an unrecognized, reordered or ambiguous menu leaves the agent stalled with its reason."""
    tmux = launcher.tmux
    tmux.mangle = UNKNOWN_MENUS[form]
    tmux.render()
    wall(3, 17)
    run_steps(launcher, 40)
    assert tmux.inputs == [] and launcher.state == "limited" and reason(project, launcher) == "screen"


@pytest.mark.parametrize("stride", [0, 2], ids=["no-effect", "skips-a-row"])
def test_a_move_that_fails_is_never_confirmed(project, launcher, stalled, wall, stride):
    """F§3 test 2: the selection does not move by one row; once the user closes the menu recovery goes on."""
    tmux = launcher.tmux
    tmux.stride = stride
    wall(3, 17)
    run_steps(launcher, 60)
    assert tmux.inputs == ["Down"] and reason(project, launcher) == "menu"
    tmux.menu = None
    tmux.render()
    run_steps(launcher, 60)
    assert tmux.inputs == ["Down", "resume", "Enter"] and launcher.state == "working"


@pytest.mark.parametrize("menu", [0, None], ids=["menu-open", "menu-closed"])
def test_a_draft_is_preserved(project, launcher, stalled, wall, menu):
    """F§3 test 2: a draft defers every input, also the menu dismissal."""
    tmux = launcher.tmux
    tmux.menu, tmux.draft = menu, "half a thought"
    tmux.render()
    wall(3, 17)
    run_steps(launcher, 40)
    assert tmux.inputs == [] and tmux.draft == "half a thought" and reason(project, launcher) == "draft"
    tmux.draft = ""
    tmux.render()
    run_steps(launcher, 60)
    assert tmux.inputs == (FULL if menu == 0 else ["resume", "Enter"]) and launcher.state == "working"


@pytest.mark.parametrize("after", [0, 1, 4], ids=["before", "between-moves", "before-paste"])
def test_an_attached_client_defers_input(project, launcher, stalled, wall, after):
    """F§3 test 2: no competing input while a user is attached; the reason clears once they detach."""
    tmux = launcher.tmux
    wall(3, 17)
    inputs_until(launcher, after)
    tmux.clients = 1
    run_steps(launcher, 30)
    assert tmux.inputs == FULL[:after] and reason(project, launcher) == "attached"
    tmux.clients = 0
    run_steps(launcher, 60)
    assert tmux.inputs == FULL and launcher.state == "working"


@pytest.mark.parametrize("trace", ["attached", "detached-again"])
def test_a_user_after_the_paste_prevents_the_submission(project, launcher, stalled, wall, trace):
    """F§3 test 2: the composer's text may be the user's once someone used the terminal."""
    tmux = launcher.tmux
    wall(3, 17)
    inputs_until(launcher, 5)
    if trace == "attached":
        tmux.clients = 1
        run_steps(launcher, 3)
        tmux.clients = 0
    else:
        tmux.activity = clock.now().timestamp()
    run_steps(launcher, 60)
    assert tmux.inputs == FULL[:5] and tmux.draft == "resume" and reason(project, launcher) == "delivery"


def test_recent_activity_of_a_detached_user_defers_until_quiet(launcher, stalled, wall):
    """F§3 test 2: the session's activity counts also after the user detached."""
    wall(3, 17)
    launcher.tmux.activity = clock.now().timestamp()
    run_steps(launcher, 2)
    assert launcher.tmux.inputs == []
    run_steps(launcher, 60)
    assert launcher.tmux.inputs == FULL


@pytest.mark.parametrize("index,change", [(0, {"menu": 1}), (3, {"menu": 0}), (4, {"draft": "x"}),
                                          (5, {"draft": "resume now"})], ids=["move", "confirm", "paste", "submit"])
def test_the_guard_withholds_a_screen_that_changed(project, launcher, stalled, wall, index, change):
    """F§3 test 2: the screen changes between the last capture and the input: nothing is sent, a later poll goes on."""
    tmux, saved = launcher.tmux, {}
    wall(3, 17)
    inputs_until(launcher, index)

    def redraw():
        tmux.before_input = None
        saved.update({name: getattr(tmux, name) for name in change})
        tmux.__dict__.update(change)
        tmux.render()
    tmux.before_input = redraw
    step_until(launcher, lambda: tmux.before_input is None)
    assert tmux.inputs == FULL[:index]
    assert state_of(project, launcher).limit_recovery["attempted"] is None
    tmux.__dict__.update(saved)
    tmux.render()
    run_steps(launcher, 60)
    assert tmux.inputs == FULL and launcher.state == "working"


@pytest.mark.parametrize("index", [0, 3, 4, 5], ids=["move", "confirm", "paste", "submit"])
def test_a_lost_answer_of_tmux_is_resolved_by_the_screen(launcher, stalled, wall, index):
    """F§3 test 7: the input arrived although tmux did not say so: it is not sent again."""
    launcher.tmux.outcomes = ["sent"] * index + ["lost"]
    wall(3, 17)
    run_steps(launcher, 90)
    assert launcher.tmux.inputs == FULL and launcher.state == "working"


@pytest.mark.parametrize("index,expected", [(0, "menu"), (3, "menu"), (4, "delivery"), (5, "delivery")],
                         ids=["move", "confirm", "paste", "submit"])
def test_an_input_without_effect_is_never_repeated(project, launcher, stalled, wall, index, expected):
    """F§3 test 7: an uncertain input that shows no effect leaves the agent stalled with a reason."""
    launcher.tmux.outcomes = ["sent"] * index + ["failed"]
    wall(3, 17)
    run_steps(launcher, 120)
    assert launcher.tmux.inputs == FULL[:index] and launcher.tmux.outcomes == []
    assert launcher.state == "limited" and reason(project, launcher) == expected


def test_a_bare_echo_is_no_progress(project, fake, launcher, stalled, wall):
    """F§3 test 4: `resume` is echoed and nothing happens: the stall, its offer and one attempt stay."""
    tmux = launcher.tmux
    tmux.answer = lambda text: tmux.finish()
    wall(3, 17)
    run_steps(launcher, 200)
    assert tmux.inputs == FULL and launcher.state == "limited" and reason(project, launcher) == "delivery"
    assert len(offer_items(fake, stalled)) == 1


def test_an_agent_command_after_the_submission_is_progress(project, launcher, stalled, wall):
    """F§3 test 1: a command of the task newer than the submission ends the stall."""
    tmux = launcher.tmux
    tmux.answer = lambda text: tmux.finish()
    wall(3, 17)
    inputs_until(launcher, 6)
    activity = {"task_id": launcher.task["id"], "turn": None, "at": clock.now().timestamp() + 1}
    instancestate.update_state(project.paths, launcher.instance, lambda s: setattr(s, "task_activity", activity))
    run_steps(launcher, 5)
    assert launcher.state == "working" and state_of(project, launcher).limit_recovery is None


def test_a_limit_soon_after_resume_keeps_the_episode_and_its_offer(project, fake, launcher, stalled, wall):
    """F§3 test 4: a few seconds of work, then the quota again: the same episode and offer, the new deadline and one
    more `resume` after it."""
    tmux = launcher.tmux
    episode, offer = state_of(project, launcher).limit_episode["id"], offer_items(fake, stalled)
    wall(3, 17)
    inputs_until(launcher, 6)
    run_steps(launcher, 3)
    tmux.exhaust("8:16 AM")
    run_steps(launcher, 10)
    assert launcher.state == "limited" and state_of(project, launcher).limit_episode["id"] == episode
    assert offer_items(fake, stalled) == offer and reset_at(project, launcher) == "2026-12-31 08:16"
    assert resume_labels(fake, stalled) == ["Resume 2026-12-31 08:16"]
    wall(8, 16)
    run_steps(launcher, 20)
    assert tmux.inputs == FULL
    wall(8, 17)
    run_steps(launcher, 60)
    assert tmux.inputs == FULL * 2 and launcher.state == "working"


def test_the_same_clock_time_right_after_an_attempt_is_no_new_reset(project, fake, launcher, stalled, wall):
    """F§3 test 4: the old estimate repeated cannot cause repeated submissions."""
    tmux = launcher.tmux
    tmux.answer = lambda text: tmux.exhaust("3:16 AM")
    wall(3, 17)
    run_steps(launcher, 60)
    wall(23, 0)
    run_steps(launcher, 30)
    assert tmux.inputs == FULL and launcher.state == "limited" and reason(project, launcher) == "unknown_reset"
    assert resume_labels(fake, stalled) == []


def test_the_same_clock_time_the_next_evening_is_tomorrow(project, launcher, stalled, wall):
    """F§3 test 3: long after the attempt a `3:16 AM` answering it means the following morning."""
    tmux = launcher.tmux
    wall(3, 17)
    inputs_until(launcher, 6)
    run_steps(launcher, 2)
    tmux.show("unknown")
    run_steps(launcher, 2)
    wall(22, 0)
    launcher.recovery.polled = clock.now()  # polls went on in between: the new report is dated by this sight
    tmux.exhaust("3:16 AM")
    run_steps(launcher, 8)
    assert reset_at(project, launcher) == "2027-01-01 03:16" and tmux.inputs == FULL
    wall(3, 17, day=1)
    run_steps(launcher, 60)
    assert tmux.inputs == FULL * 2


@pytest.mark.parametrize("menu", [True, False], ids=["menu-open", "menu-closed"])
def test_no_input_without_a_usable_reset_until_one_is_reported(project, fake, launcher, wall, menu):
    """F§3 test 4: the stall keeps its offer; a reset reported later permits recovery."""
    card = held(project, fake, launcher)
    tmux = launcher.tmux
    tmux.exhaust("soon", menu=menu)
    run_steps(launcher, 8)
    assert launcher.state == "limited" and len(offer_items(fake, card)) == 1 and resume_labels(fake, card) == []
    wall(9, 0)
    run_steps(launcher, 40)
    assert tmux.inputs == [] and reason(project, launcher) == "unknown_reset"
    tmux.exhaust("10:00 AM", menu=menu)
    run_steps(launcher, 8)
    assert reset_at(project, launcher) == "2026-12-31 10:00"
    wall(10, 1)
    run_steps(launcher, 60)
    assert tmux.inputs == (FULL if menu else ["resume", "Enter"]) and launcher.state == "working"


def test_a_removed_reset_stops_recovery(project, fake, launcher, stalled, wall):
    """F§3 test 4: the reset leaves the report before the first attempt."""
    tmux = launcher.tmux
    tmux.reset = "soon"
    tmux.render()
    run_steps(launcher, 8)
    wall(4, 0)
    run_steps(launcher, 40)
    assert tmux.inputs == [] and reason(project, launcher) == "unknown_reset" and resume_labels(fake, stalled) == []


def test_a_report_during_an_outage_is_dated_then(project, fake, launcher, wall, monkeypatch):
    """F§3 test 3: seen before midnight while the board is down, resumed when it returns after the reset."""
    held(project, fake, launcher)
    tmux = launcher.tmux
    wall(23, 50)
    run_steps(launcher, 1)
    with monkeypatch.context() as patch:
        take_board_down(project, launcher, patch)
        tmux.exhaust("3:16 AM")
        run_steps(launcher, 3)
        assert reset_at(project, launcher) == "2027-01-01 03:16"
        wall(3, 30, day=1)
        run_steps(launcher, 10)
        assert tmux.inputs == []
    run_steps(launcher, 90)
    assert tmux.inputs == FULL and launcher.state == "working"


def test_a_clock_time_first_seen_after_a_gap_is_undated(project, fake, launcher, wall):
    """F§3 test 3: without a reliable sight the notice may be old: no guess of tomorrow."""
    held(project, fake, launcher)
    wall(3, 0)
    launcher.tmux.exhaust("3:16 AM")
    run_steps(launcher, 8)
    assert reset_at(project, launcher) is None and reason(project, launcher) == "unknown_reset"
    assert launcher.tmux.inputs == []


@pytest.mark.parametrize("after_reset", [False, True], ids=["before-the-reset", "after-the-reset"])
def test_a_restart_waits_for_the_reset_then_sends_the_task_prompt_once(project, launcher, stalled, wall, restart,
                                                                        after_reset):
    """F§3 test 3: the replacement agent gets the held task's prompt at the saved time, never `resume`."""
    if after_reset:
        wall(4, 0)
    new = restart(launcher)
    if not after_reset:
        run_steps(new, 10)
        wall(3, 16)
        run_steps(new, 10)
        assert new.state == "limited" and new.tmux.pastes == []
        assert state_of(project, new).state == "stalled"
        wall(3, 17)
    run_steps(new, 30)
    assert new.tmux.pastes == [PROMPT] and new.tmux.inputs == [] and new.state == "working"


@pytest.mark.parametrize("after", [4, 6], ids=["menu-confirmed", "submitted"])
def test_a_restart_during_recovery_sends_only_the_task_prompt(launcher, stalled, wall, restart, after):
    """F§3 test 7: the old conversation's inputs are never repeated in the replacement."""
    wall(3, 17)
    inputs_until(launcher, after)
    new = restart(launcher)
    run_steps(new, 30)
    assert new.tmux.pastes == [PROMPT] and new.tmux.inputs == []


def test_a_restarted_stall_keeps_the_user_wait(project, fake, launcher, wall, restart):
    """F§3 test 5: a stall that began while waiting for the user waits again, without a prompt."""
    held(project, fake, launcher)
    go_waiting(project, launcher)
    launcher.tmux.exhaust()
    run_steps(launcher, 8)
    assert launcher.state == "limited"
    new = restart(launcher)
    wall(3, 17)
    run_steps(new, 30)
    assert new.state == "waiting_human" and new.tmux.pastes == [] and new.tmux.inputs == []


def test_a_restart_with_an_unknown_reset_waits(project, fake, launcher, wall, restart):
    """F§3 test 3: a replacement waits for manual recovery if the deadline is unknown."""
    held(project, fake, launcher)
    launcher.tmux.exhaust("soon", menu=False)
    run_steps(launcher, 8)
    new = restart(launcher)
    wall(9, 0)
    run_steps(new, 30)
    assert new.state == "limited" and new.tmux.pastes == [] and new.tmux.inputs == []
    assert reason(project, new) == "unknown_reset"


def test_a_declined_offer_stays_declined_across_a_restart(project, fake, launcher, stalled, restart):
    """F§3 test 4: the replacement meeting the same quota offers nothing again."""
    [(checklist, item)] = offer_items(fake, stalled)
    project.trello.delete_check_item(checklist, item, card_id=stalled["id"])
    run_steps(launcher, 8)
    assert state_of(project, launcher).limit_episode["declined"]
    new = restart(launcher)
    run_steps(new, 6)
    new.tmux.exhaust()
    run_steps(new, 12)
    assert new.state == "limited" and state_of(project, new).limit_episode["declined"]
    assert offer_items(fake, stalled) == []


def put_hold(project, fake, launcher, card):
    fake.user_label(card["id"], project.cfg.labels["hold"])


def move_card(project, fake, launcher, card):
    fake.user_move(card["id"], project.cfg.lists["review"])


def tick_reassign(project, fake, launcher, card):
    [(_, item)] = offer_items(fake, card)
    fake.user_tick_check_item(card["id"], item)


def complete(project, fake, launcher, card):
    instancestate.write_signal(project.paths, launcher.instance, launcher.task["id"], "done")


@pytest.mark.parametrize("after", [0, 1, 5], ids=["before", "between-moves", "after-paste"])
@pytest.mark.parametrize("event", [tick_reassign, complete])
def test_a_reassignment_or_completion_ends_the_inputs(project, fake, launcher, stalled, wall, event, after):
    """F§3 test 5: the request is honoured before any further input."""
    wall(3, 17)
    inputs_until(launcher, after)
    event(project, fake, launcher, stalled)
    run_steps(launcher, 60)
    assert launcher.tmux.inputs == FULL[:after]
    if event is tick_reassign:
        assert record_of(project, stalled).holder is None and launcher.task is None
    else:
        assert launcher.task is None and launcher.state == "idle"


@pytest.mark.parametrize("after", [0, 1], ids=["before", "between-moves"])
@pytest.mark.parametrize("event,cause", [(put_hold, "hold"), (move_card, "moved")], ids=["hold", "moved"])
def test_a_suspended_card_gets_the_request_in_place_of_resume(project, fake, launcher, stalled, wall, event, cause,
                                                              after):
    """auto-resume F§7 test 8: the menu is closed and the suspension request is typed, never `resume`."""
    wall(3, 17)
    inputs_until(launcher, after)
    event(project, fake, launcher, stalled)
    run_steps(launcher, 60)
    request = messages.SUSPEND_REQUEST.format(reason=messages.SUSPEND_REASONS[cause])
    assert launcher.tmux.inputs == [*CLOSE, request, "Enter"]
    assert launcher.state == "suspending" and launcher.held_task["suspend_cause"] == cause
    assert state_of(project, launcher).suspend_requested is None


def test_a_resume_already_pasted_is_submitted_before_the_request(project, fake, launcher, stalled, wall):
    """auto-resume F§7 test 8: `resume` stood in the input line when the card was put on `HOLD`: it is submitted and
    the request follows once the turn goes on."""
    wall(3, 17)
    inputs_until(launcher, 5)
    put_hold(project, fake, launcher, stalled)
    run_steps(launcher, 60)
    assert launcher.tmux.inputs == FULL
    assert launcher.tmux.pastes[-1] == messages.SUSPEND_REQUEST.format(reason=messages.SUSPEND_REASONS["hold"])
    assert launcher.state == "suspending"


@pytest.mark.parametrize("after", [0, 1, 5], ids=["before", "between-moves", "after-paste"])
def test_a_graceful_stop_exits_with_the_card_held(project, launcher, stalled, wall, after):
    """F§3 test 5: nothing is typed, not even the exit command."""
    wall(3, 17)
    inputs_until(launcher, after)
    pastes = list(launcher.tmux.pastes)
    request_stop(project, launcher)
    assert run_steps(launcher, 1) is True
    assert launcher.tmux.inputs == FULL[:after] and launcher.tmux.pastes == pastes
    assert record_of(project, stalled).holder == launcher.instance


def test_a_graceful_stop_during_a_board_outage(project, launcher, stalled, monkeypatch):
    """F§3 test 5: the stop does not wait for the board."""
    take_board_down(project, launcher, monkeypatch)
    request_stop(project, launcher)
    pastes = list(launcher.tmux.pastes)
    assert run_steps(launcher, 1) is True
    assert launcher.tmux.inputs == [] and launcher.tmux.pastes == pastes
    assert record_of(project, stalled).holder == launcher.instance


def test_a_graceful_stop_during_the_replacements_start(project, launcher, stalled, restart):
    """F§3 test 5: the retained card's replacement is not ready yet."""
    new = restart(launcher, prepare=lambda tmux: tmux.show("unknown"))
    request_stop(project, new)
    assert run_steps(new, 1) is True
    assert new.tmux.pastes == [] and new.tmux.inputs == []
    assert record_of(project, stalled).holder == new.instance


def test_a_reassigned_conversation_is_retired_at_the_reset_without_input(project, fake, launcher, stalled, wall):
    """F§3 test 8: the former terminal is left alone until the known reset."""
    tick_reassign(project, fake, launcher, stalled)
    run_steps(launcher, 12)
    assert launcher.task is None and launcher.state == "limited"
    wall(3, 16)
    run_steps(launcher, 8)
    assert launcher.state == "limited"
    wall(3, 17)
    run_steps(launcher, 5)
    assert launcher.state == "idle" and state_of(project, launcher).limit_episode is None
    assert launcher.tmux.inputs == []


def test_a_reassigned_conversation_with_an_unknown_reset_is_not_retired(project, fake, launcher, stalled, wall):
    """F§3 test 8: without a known reset the manual retirement applies."""
    launcher.tmux.reset = "soon"
    launcher.tmux.render()
    run_steps(launcher, 8)
    tick_reassign(project, fake, launcher, stalled)
    run_steps(launcher, 12)
    wall(23, 0, day=1)
    run_steps(launcher, 10)
    assert launcher.state == "limited" and state_of(project, launcher).limit_episode["retire"]
    assert launcher.tmux.inputs == []


@pytest.mark.parametrize("closing", ["question-done", "pending-answer"])
def test_a_question_being_closed_or_answered_gets_no_input(project, fake, launcher, wall, closing):
    """F§3 test 5: `Question done` or an answer still in its journal comes first."""
    card = question_card(project, fake)
    with_question_done(project, card)
    held(project, fake, launcher, kind="question", card=card)
    launcher.tmux.exhaust()
    run_steps(launcher, 8)
    assert launcher.state == "limited"
    conversation = record_of(project, card).conversation
    if closing == "question-done":
        launcher.last_board_check = float("inf")
        launcher.next_board_check = float("inf")  # the check of the input itself, before the card is closed
        [item] = [item["id"] for checklist in fake.state["checklists"].values() if checklist["idCard"] == card["id"]
                  for item in checklist["checkItems"] if item["name"] == "Question done"]
        fake.user_tick_check_item(card["id"], item)
    else:
        qa_answer._save_pending(project.paths, {"conversation": conversation, "card": card["id"], "kind": "answer"})
    wall(3, 17)
    run_steps(launcher, 40)
    assert launcher.tmux.inputs == []
    if closing == "pending-answer":
        qa_answer._pending_path(project.paths, conversation).unlink()
        run_steps(launcher, 60)
        assert launcher.tmux.inputs == FULL


@pytest.mark.parametrize("ending", ["long-turn", "short-turn"])
def test_a_stall_while_waiting_returns_to_the_wait(project, fake, launcher, wall, ending):
    """F§3 test 5: the recovered turn does not answer the pending question for the user."""
    held(project, fake, launcher)
    go_waiting(project, launcher)
    tmux = launcher.tmux
    tmux.exhaust()
    run_steps(launcher, 8)
    wall(3, 17)
    inputs_until(launcher, 6)
    run_steps(launcher, 15 if ending == "long-turn" else 2)
    tmux.finish("Done.")
    run_steps(launcher, 10)
    assert launcher.state == "waiting_human" and tmux.inputs == FULL and tmux.pastes == [PROMPT]
    assert state_of(project, launcher).limit_recovery is None


def test_the_resume_label_follows_the_report(project, fake, launcher, stalled):
    """F§3 test 4: a new reset replaces the label, an unknown one removes it."""
    launcher.tmux.exhaust("5:00 AM")
    run_steps(launcher, 8)
    assert resume_labels(fake, stalled) == ["Resume 2026-12-31 05:00"]
    launcher.tmux.reset = "soon"
    launcher.tmux.render()
    run_steps(launcher, 8)
    assert resume_labels(fake, stalled) == []


def test_an_expired_resume_label_is_not_created_again(project, fake, launcher, stalled, wall):
    """F§3 test 3: the cleanup removed a label over an hour past: a launcher that forgot it does not recreate it."""
    launcher.tmux.clients = 1  # recovery stays deferred
    wall(4, 30)
    run_steps(launcher, 3)
    card = fake.state["cards"][stalled["id"]]
    card["idLabels"] = [i for i in card["idLabels"] if not fake.state["labels"][i]["name"].startswith("Resume ")]
    launcher.resume_label = launcher.resume_window = None
    run_steps(launcher, 12)
    assert resume_labels(fake, stalled) == []


# ---------------------------------------------------------------------- pure functions

@pytest.mark.parametrize("token,expected,late", [
    ("3:16 AM", "2026-12-31 03:16", None),  # the current minute is not tomorrow's
    ("3:15 AM", "2027-01-01 03:15", None),
    ("in 2h 5m", "2026-12-31 05:21", "2026-12-31 05:21"),
    ("Jan 6 at 3:16 AM", "2027-01-06 03:16", "2027-01-06 03:16"),
    ("Mon 3:16 PM", "2027-01-04 15:16", "2027-01-04 15:16"),
    ("soon", None, None),
])
def test_resolve(token, expected, late):
    observed = datetime(2026, 12, 31, 3, 16, 20).astimezone()
    for gap, value in ((False, expected), (True, late)):
        found = recovery.resolve(token, observed, late=gap)
        assert (None if found is None else found.strftime("%Y-%m-%d %H:%M")) == value


def test_resolve_in_the_zone_of_the_report():
    observed = datetime(2026, 12, 31, 3, 0, tzinfo=timezone.utc)
    assert recovery.resolve("3:16 AM (UTC)", observed) == datetime(2026, 12, 31, 3, 16, tzinfo=timezone.utc)


@pytest.fixture
def rome(monkeypatch):
    with monkeypatch.context() as patch:
        patch.setenv("TZ", "Europe/Rome")
        time.tzset()
        yield
    time.tzset()


@pytest.mark.parametrize("month,day", [(3, 29), (10, 25)], ids=["gap", "fold"])
def test_resolve_leaves_a_daylight_saving_change_unknown(rome, month, day):
    """F§3 test 3: a clock time skipped or repeated by the change is ambiguous."""
    observed = datetime(2026, month, day, 1, 30).astimezone()
    assert recovery.resolve("2:30 AM", observed) is None
    assert recovery.resolve("4:30 AM", observed).strftime("%H:%M") == "04:30"


@pytest.mark.parametrize("row,token", [
    ("  Wait until quota resets 10:16 PM", "10:16 PM"),
    ("⚠ You've reached your Google AI Pro quota limit. Resets 3:16 AM.", "3:16 AM"),
    ("You have hit your usage limit, resets in 2h 5m.", "in 2h 5m"),
    ("Quota limit reached  (Google AI Pro)", None),
    (None, None),
])
def test_reset_token(row, token):
    assert recovery.reset_token(row) == token


@pytest.mark.parametrize("name,selected,composer,ready,echoes", [
    ("limit__agy_quota_dialog", 0, [">"], False, 0),
    ("limit__agy_quota_limit", None, [">"], True, 0),
    ("ready__agy_quota_interrupted", None, [">"], True, 0),
    ("unknown__agy_quota_resume_draft", None, ["> resume"], False, 0),
    ("working__agy_quota_resume_echo", None, [">"], False, 1),
])
def test_parse_the_captured_screens(name, selected, composer, ready, echoes):
    screen = resume_input.LAYOUTS["agy"].parse((SCREENS / f"{name}.txt").read_text())
    assert screen.selected == selected and [row.rstrip() for row in screen.composer.text] == composer
    assert screen.idle == ready and len(screen.echoes()) == echoes


def test_every_captured_quota_screen_is_covered():
    assert len(list(SCREENS.glob("*agy_quota*.txt"))) == 5


@pytest.mark.parametrize("waiting", [False, True], ids=["working", "waiting"])
def test_a_logout_keeps_the_deadline_and_the_wait(project, fake, launcher, wall, waiting):
    """F§3 tests 3 and 5: a logout during the stall withdraws the offer and the label but keeps the reset; after the
    login the card stays stalled until then, and only the task's prompt is sent, or none to an agent that waited."""
    card = held(project, fake, launcher)
    if waiting:
        go_waiting(project, launcher)
    launcher.tmux.exhaust()
    run_steps(launcher, 8)
    assert offer_items(fake, card) and resume_labels(fake, card)
    pastes = list(launcher.tmux.pastes)
    login.mark_out(project, "agy", launcher.instance)
    launcher.tmux.show("Error: not signed in; run 'agy login' to sign in")
    run_steps(launcher, 8)
    assert launcher.state == "logged_out" and not offer_items(fake, card) and not resume_labels(fake, card)
    login.recover(project, "agy", "terminal", force=True)
    launcher.tmux = AgyTmux()
    run_steps(launcher, 10)
    assert launcher.state == "limited" and launcher.tmux.pastes == [] and launcher.tmux.inputs == []
    assert reset_at(project, launcher) == "2026-12-31 03:16"
    wall(3, 17)
    run_steps(launcher, 20)
    assert launcher.state == ("waiting_human" if waiting else "working") and launcher.tmux.inputs == []
    assert launcher.tmux.pastes == ([] if waiting else pastes[-1:])


def test_a_notice_older_than_the_cards_prompt_opens_no_recovery(project, fake, launcher, wall):
    """F§3 test 8: the idle instance still shows the menu when its next card arrives: nothing of it is that card's."""
    tmux = launcher.tmux
    tmux.exhaust()
    run_steps(launcher, 4)
    card = assign(project, fake, launcher)
    launcher.fresh_agent = True
    run_steps(launcher, 12)
    assert launcher.held_task["card"] == card["id"] and state_of(project, launcher).limit_recovery is None
    wall(3, 17)
    run_steps(launcher, 60)
    assert state_of(project, launcher).limit_recovery is None
    assert tmux.inputs == [] and tmux.pastes == [] and tmux.keys == []


def test_a_card_after_a_retired_replacement_recovers_with_resume(project, fake, launcher, stalled, wall, restart):
    """F§3 test 8: the wait of a replacement's prompt ends with its card: the next stall is an ordinary one."""
    new = restart(launcher)
    run_steps(new, 6)
    new.tmux.exhaust()
    run_steps(new, 12)
    assert new.recovery.hold and new.state == "limited"
    tick_reassign(project, fake, new, stalled)
    run_steps(new, 12)
    assert new.task is None and new.state == "limited"
    wall(3, 17)
    step_until(new, lambda: new.state != "limited")
    new.tmux = AgyTmux()  # the fresh agent's pane
    step_until(new, lambda: new.state == "idle")
    held(project, fake, new)
    new.tmux.exhaust()
    run_steps(new, 8)
    wall(3, 17, day=1)
    run_steps(new, 60)
    assert new.tmux.inputs == FULL and new.tmux.pastes == [PROMPT] and new.state == "working"


@pytest.mark.parametrize("turn,expected", [("submitted", "delivery"), ("by-hand", "screen")])
def test_work_followed_by_an_unknown_screen_needs_manual_recovery(project, launcher, stalled, wall, turn, expected):
    """F§3 tests 4 and 7: a few seconds of work prove nothing once another screen follows them."""
    tmux = launcher.tmux
    if turn == "submitted":
        wall(3, 17)
        inputs_until(launcher, 6)
    else:
        tmux.menu = None
        tmux.work()
    run_steps(launcher, 3)
    tmux.show("Something else entirely")
    run_steps(launcher, 3)
    if turn == "by-hand":
        wall(3, 17)
    run_steps(launcher, 45)
    assert reason(project, launcher) == expected and launcher.state == "limited"
    assert tmux.inputs == (FULL if turn == "submitted" else [])


@pytest.mark.parametrize("hour,minute", [(4, 30), (3, 30)], ids=["long-passed", "just-passed"])
def test_a_turn_continued_by_hand_during_an_outage_can_stall_again(project, launcher, stalled, wall, monkeypatch,
                                                                   hour, minute):
    """F§3 tests 3 and 4: the turn went on by hand while the board was down: the next notice, with the same clock
    time, is a new stall that recovers."""
    tmux = launcher.tmux
    tmux.clients = 1
    wall(hour, minute)
    run_steps(launcher, 3)
    with monkeypatch.context() as patch:
        take_board_down(project, launcher, patch)
        tmux.menu = None
        tmux.work()
        run_steps(launcher, 15)
        tmux.exhaust("3:16 AM")
        run_steps(launcher, 3)
        assert reset_at(project, launcher) == "2027-01-01 03:16"
    tmux.clients = 0
    run_steps(launcher, 20)
    assert tmux.inputs == [] and launcher.state == "limited"
    wall(3, 17, day=1)
    run_steps(launcher, 60)
    assert tmux.inputs == FULL and launcher.state == "working"


@pytest.mark.parametrize("after_reset", [False, True], ids=["undone-before-the-reset", "undone-after-the-reset"])
def test_an_undone_hold_lets_recovery_go_on(project, fake, launcher, stalled, wall, after_reset):
    """F§3 test 5: `HOLD` stops the inputs; removing it withdraws the suspension the stalled agent never got."""
    tmux = launcher.tmux
    put_hold(project, fake, launcher, stalled)
    run_steps(launcher, 12)
    assert launcher.suspend_pending() and reason(project, launcher) == "suspension"
    if after_reset:
        tmux.clients = 1  # the request is typed at the reset, unless something holds it back
        wall(3, 17)
        run_steps(launcher, 20)
        assert tmux.inputs == [] and reason(project, launcher) == "attached"
    fake.user_label(stalled["id"], project.cfg.labels["hold"], add=False)
    run_steps(launcher, 12)
    assert not launcher.suspend_pending()
    tmux.clients = 0
    if not after_reset:
        wall(3, 17)
    run_steps(launcher, 90)
    assert tmux.inputs == FULL and launcher.state == "working" and tmux.pastes == [PROMPT]


def test_a_replacement_repeating_a_just_passed_time_keeps_it(project, launcher, stalled, wall, restart):
    """F§3 test 3: the reset passed minutes ago and nothing was tried yet: the replacement's same clock time is that
    reset, not tomorrow's."""
    wall(3, 20)
    new = restart(launcher)
    run_steps(new, 1)
    new.tmux.exhaust("3:16 AM")
    run_steps(new, 2)
    assert reset_at(project, new) == "2026-12-31 03:16"


def test_only_an_empty_composer_lifts_a_failed_move(project, launcher, stalled, wall):
    """F§3 test 2: a redraw kankan does not know is no sign that the user closed the menu."""
    tmux = launcher.tmux
    tmux.stride = 0
    wall(3, 17)
    run_steps(launcher, 40)
    assert tmux.inputs == ["Down"] and reason(project, launcher) == "menu"
    tmux.mangle = UNKNOWN_MENUS["changed-footer"]
    tmux.render()
    run_steps(launcher, 40)
    assert tmux.inputs == ["Down"] and reason(project, launcher) == "menu"
    tmux.mangle, tmux.menu = None, None
    tmux.render()
    run_steps(launcher, 60)
    assert tmux.inputs == ["Down", "resume", "Enter"] and launcher.state == "working"


def test_a_logout_during_a_start_keeps_the_prompt_for_new_input(project, fake, launcher, wall, restart):
    """F§3 tests 3 and 5: a waiting card with a new comment gets its prompt after the reset, also when the
    replacement was logged out before it was ready."""
    card = held(project, fake, launcher)
    go_waiting(project, launcher)
    launcher.tmux.exhaust()
    run_steps(launcher, 8)
    assert launcher.state == "limited"
    fake.user_comment(card["id"], "A newer comment.")
    new = restart(launcher, prepare=lambda tmux: tmux.show("unknown"))
    login.mark_out(project, "agy", new.instance)
    new.tmux.show("Error: not signed in; run 'agy login' to sign in")
    run_steps(new, 8)
    assert new.state == "logged_out"
    new.tmux = AgyTmux()
    login.recover(project, "agy", "terminal", force=True)
    run_steps(new, 12)
    assert new.state == "limited" and new.tmux.pastes == []
    wall(3, 17)
    run_steps(new, 30)
    assert new.tmux.pastes == [PROMPT] and new.tmux.inputs == [] and new.state == "working"


@pytest.mark.parametrize("token,clock_only", [
    ("3:16 AM (Europe/Monaco)", True),  # zone names are no weekday or month
    ("3:16 AM (America/Juneau)", True),
    ("Mon 3:16 PM", False),
    ("Tuesday 3 PM", False),
    ("Jan 6 at 3 AM", False),
])
def test_a_clock_time_is_told_from_a_dated_one(token, clock_only):
    """F§3 test 3: only a time without a date depends on when it was first seen."""
    assert recovery._clock_only(token) is clock_only


def test_a_refused_reassignment_stops_blocking_the_inputs(project, fake, launcher, stalled, wall):
    """F§3 test 5: with no other permitted type the tick is undone and recovery goes on."""
    project.cfg.agents = {"phases": {"impl": [{"type": AGY, "max": 3}]}}
    save_config(project.paths, project.cfg)
    wall(3, 17)
    inputs_until(launcher, 1)
    tick_reassign(project, fake, launcher, stalled)
    run_steps(launcher, 60)
    assert len(comments_with(fake, stalled["id"], "reassigning it needs an agent type other than")) == 1
    assert record_of(project, stalled).holder == launcher.instance
    assert launcher.tmux.inputs == FULL and launcher.state == "working"


def test_a_quota_after_progress_in_an_outage_is_a_new_stall(project, launcher, stalled, wall, monkeypatch):
    """F§3 tests 3 and 4: the submitted turn worked while the board was down and its output scrolled the `resume`
    echo away: the next notice is a new stall, not the answer still awaited."""
    tmux = launcher.tmux
    wall(3, 17)
    inputs_until(launcher, 6)
    with monkeypatch.context() as patch:
        take_board_down(project, launcher, patch)
        run_steps(launcher, 15)
        tmux.transcript = ["The output of the turn."]
        tmux.exhaust("8:16 AM")
        run_steps(launcher, 3)
        assert reset_at(project, launcher) == "2026-12-31 08:16"
    run_steps(launcher, 20)
    assert tmux.inputs == FULL and launcher.state == "limited"
    wall(8, 17)
    run_steps(launcher, 60)
    assert tmux.inputs == FULL * 2 and launcher.state == "working"


def test_a_question_with_a_further_turn_queued_opens_a_recovery(project, fake, launcher, wall):
    """F§3 test 1: only the card's first prompt makes a notice an older turn's: a queued turn of a started question
    card does not."""
    card = question_card(project, fake)
    with_question_done(project, card)
    held(project, fake, launcher, kind="question", card=card)
    launcher.tmux.exhaust()
    launcher.queue_turn("next")
    run_steps(launcher, 8)
    assert launcher.state == "limited" and reset_at(project, launcher) == "2026-12-31 03:16"
    wall(3, 17)
    run_steps(launcher, 60)
    assert launcher.tmux.inputs == FULL


@pytest.mark.parametrize("case", ["undone", "standing", "waiting"])
def test_a_hold_on_a_held_replacement(project, fake, launcher, wall, restart, case):
    """F§3 test 5: an undone `HOLD` gives the replacement its prompt back, once; a standing one is delivered in its
    place; a replacement that was waiting for the user has no prompt to get back."""
    card = held(project, fake, launcher)
    if case == "waiting":
        go_waiting(project, launcher)
    launcher.tmux.exhaust()
    run_steps(launcher, 8)
    new = restart(launcher)
    run_steps(new, 6)
    assert new.recovery.hold and new.state == "limited"
    put_hold(project, fake, new, card)
    run_steps(new, 12)
    assert new.suspend_pending()
    if case != "standing":
        fake.user_label(card["id"], project.cfg.labels["hold"], add=False)
        run_steps(new, 12)
        assert not new.suspend_pending()
    assert new.tmux.pastes == []
    wall(3, 17)
    run_steps(new, 30)
    suspension = messages.SUSPEND_REQUEST.format(reason=messages.SUSPEND_REASONS["hold"])
    assert new.tmux.pastes == {"undone": [PROMPT], "standing": [suspension], "waiting": []}[case]
    assert new.tmux.inputs == [] and new.state == ("waiting_human" if case == "waiting" else
                                                   "suspending" if case == "standing" else "working")


def test_a_hold_undone_while_logged_out_leaves_no_suspension(project, fake, launcher, stalled, wall):
    """F§3 tests 3 and 5: the `HOLD` of a stall is removed before the login returns: only the task's prompt follows
    the reset."""
    put_hold(project, fake, launcher, stalled)
    run_steps(launcher, 12)
    assert launcher.suspend_pending()
    login.mark_out(project, "agy", launcher.instance)
    launcher.tmux.show("Error: not signed in; run 'agy login' to sign in")
    run_steps(launcher, 8)
    assert launcher.state == "logged_out"
    fake.user_label(stalled["id"], project.cfg.labels["hold"], add=False)
    run_steps(launcher, 12)
    assert not launcher.suspend_pending()
    login.recover(project, "agy", "terminal", force=True)
    launcher.tmux = AgyTmux()
    run_steps(launcher, 10)
    assert launcher.state == "limited" and launcher.tmux.pastes == []
    wall(3, 17)
    run_steps(launcher, 30)
    assert launcher.tmux.pastes == [PROMPT] and launcher.tmux.inputs == [] and launcher.state == "working"


def test_a_url_is_text_of_the_composer(project, launcher, stalled, wall):
    """F§3 test 2: a draft that is only a URL is a draft, and a submitted `resume` with a URL is another prompt."""
    tmux = launcher.tmux
    tmux.draft = "https://example.com/page"
    tmux.render()
    assert resume_input.LAYOUTS["agy"].parse(tmux.text).composer.typed
    wall(3, 17)
    run_steps(launcher, 40)
    assert tmux.inputs == [] and reason(project, launcher) == "draft"
    tmux.draft, tmux.transcript = "", [tmux.RULE, "> resume https://example.com"]
    tmux.render()
    assert resume_input.LAYOUTS["agy"].parse(tmux.text).echoes() == []
    tmux.transcript = [tmux.RULE, "> resume"]
    tmux.render()
    assert len(resume_input.LAYOUTS["agy"].parse(tmux.text).echoes()) == 1


def test_a_restart_drops_the_previous_agents_reason(project, launcher, stalled, wall, restart):
    """F§3 test 6: what the old agent's screen blocked says nothing about its replacement."""
    launcher.tmux.stride = 0
    wall(3, 17)
    run_steps(launcher, 40)
    assert reason(project, launcher) == "menu"
    new = restart(launcher, prepare=lambda tmux: tmux.show("unknown"))
    run_steps(new, 3)
    assert new.state == "starting" and reason(project, new) is None



def test_a_new_report_keeps_a_held_replacements_dropped_prompt(project, fake, launcher, stalled, wall, restart):
    """F§3 test 5: the replacement meets the quota with a later reset while `HOLD` has its prompt set aside: undoing
    the `HOLD` still gives the prompt back."""
    new = restart(launcher)
    run_steps(new, 6)
    put_hold(project, fake, new, stalled)
    run_steps(new, 12)
    assert new.suspend_pending() and new.writes == []
    new.tmux.exhaust("8:16 AM")
    run_steps(new, 8)
    assert reset_at(project, new) == "2026-12-31 08:16"
    fake.user_label(stalled["id"], project.cfg.labels["hold"], add=False)
    run_steps(new, 12)
    assert [write.text for write in new.writes] == [PROMPT] and not new.suspend_pending()
    wall(8, 17)
    run_steps(new, 30)
    assert new.tmux.inputs == CLOSE


@pytest.mark.parametrize("undone", ["during-the-logout", "after-the-login"])
def test_a_hold_on_a_replacement_that_started_logged_out(project, fake, launcher, stalled, wall, restart, undone):
    """F§3 tests 3 and 5: a `HOLD` added while the replacement is logged out and removed again, before or after the
    login, leaves the task's prompt to be sent once at the reset."""
    new = restart(launcher, prepare=lambda tmux: tmux.show("unknown"))
    login.mark_out(project, "agy", new.instance)
    new.tmux.show("Error: not signed in; run 'agy login' to sign in")
    run_steps(new, 8)
    assert new.state == "logged_out" and new.prev_state == "starting"
    put_hold(project, fake, new, stalled)
    run_steps(new, 12)
    assert new.suspend_pending()
    if undone == "during-the-logout":
        fake.user_label(stalled["id"], project.cfg.labels["hold"], add=False)
        run_steps(new, 12)
        assert not new.suspend_pending()
    assert new.tmux.pastes == []
    new.tmux = AgyTmux()
    login.recover(project, "agy", "terminal", force=True)
    run_steps(new, 12)
    assert new.state == "limited" and new.tmux.pastes == []
    if undone == "after-the-login":
        fake.user_label(stalled["id"], project.cfg.labels["hold"], add=False)
        run_steps(new, 12)
        assert not new.suspend_pending()
    wall(3, 17)
    run_steps(new, 30)
    assert new.tmux.pastes == [PROMPT] and new.tmux.inputs == [] and new.state == "working"


def test_a_login_drops_the_reason_of_the_agent_before_it(project, launcher, stalled, wall, restart):
    """F§3 test 6: the agent restarted by the login has no failed menu to report."""
    new = restart(launcher)
    run_steps(new, 6)
    new.tmux.exhaust()
    new.tmux.stride = 0
    run_steps(new, 8)  # the notice is dated before the clock moves on
    wall(3, 17)
    run_steps(new, 40)
    assert reason(project, new) == "menu"
    login.mark_out(project, "agy", new.instance)
    new.tmux.show("Error: not signed in; run 'agy login' to sign in")
    run_steps(new, 8)
    assert new.state == "logged_out"
    new.tmux = AgyTmux()
    new.tmux.show("unknown")
    login.recover(project, "agy", "terminal", force=True)
    run_steps(new, 3)
    assert new.state == "starting" and reason(project, new) is None


def test_an_agy3p_agent_recovers_like_an_agy_one(project, fake, wall):
    """agy-quota-groups T§7: recovery goes by the program, and the instance keeps its own harness."""
    agy3p = "agy3p-opus55-high"
    launcher = make_launcher(project, "impl-agy3p-1", harness="agy3p", agent_type=agy3p, tmux=AgyTmux())
    try:
        card = held(project, fake, launcher, holder_type=agy3p)
        launcher.tmux.exhaust()
        run_steps(launcher, 8)
        assert launcher.state == "limited" and state_of(project, launcher).limit_recovery is not None
        assert "Resume 2026-12-31 03:16" in label_names(fake, card)
        wall(3, 16)
        run_steps(launcher, 90)
        assert launcher.tmux.inputs == FULL
        assert launcher.state == "working" and state_of(project, launcher).limit_recovery is None
    finally:
        release(project, launcher)


# ---------------------------------------------------------------------- Codex and Devin (auto-resume F§7)

@pytest.fixture
def harnessed(project, agent_path):
    """A launcher of a harness on its own fake pane, with Claude Code as the other type a card can be reassigned to."""
    made = []

    def make(harness):
        if harness == "devin":
            enable_devin(agent_path)
        project.cfg.agents = {"phases": {phase: [{"type": TYPES[harness], "max": 3}, {"type": CLAUDE, "max": 3}]
                                         for phase in ("analysis", "impl", "review", "integration")}}
        save_config(project.paths, project.cfg)
        launcher = make_launcher(project, f"impl-{harness}-1", harness=harness, agent_type=TYPES[harness],
                                 tmux=FAKES[harness]())
        launcher.adapter = dataclasses.replace(launcher.adapter, status=None)  # no status pipe on the fake pane
        made.append(launcher)
        return launcher
    yield make
    for launcher in made:
        release(project, launcher)


def quota(launcher, hour=3, minute=16):
    """The limit ends the turn, its reset at ``hour:minute`` of the first day; Devin's is what `/usage` then counts
    down to."""
    tmux = launcher.tmux
    if tmux.harness == "devin":
        left = datetime(2026, 12, 31, hour, minute).astimezone() - clock.now()
        minutes = int(left.total_seconds() // 60) + 1
        tmux.exhaust(f"{minutes // 60}h {minutes % 60}m")
    else:
        tmux.exhaust(f"{(hour - 1) % 12 + 1}:{minute:02d} {'AM' if hour < 12 else 'PM'}")


def without_reset(launcher):
    """A limit that states no reset, also in Devin's report."""
    tmux = launcher.tmux
    if tmux.harness == "devin":
        tmux.usage = None
        tmux.exhaust()
    else:
        tmux.exhaust("")  # Codex then names no time


def stalled_on(project, fake, launcher, reset=quota):
    """A held card whose agent met the limit at 00:42."""
    card = held(project, fake, launcher, holder_type=TYPES[launcher.tmux.harness])
    reset(launcher)
    run_steps(launcher, 14)
    assert launcher.state == "limited"
    return card


def once(launcher, effect):
    """The agent's next answer to a submitted text is ``effect``."""
    def answer(text):
        launcher.tmux.answer = None
        effect()
    launcher.tmux.answer = answer


@pytest.mark.parametrize("harness", ["codex", "devin"])
def test_a_limit_is_waited_out_and_resumed_once(project, fake, harnessed, wall, harness):
    """auto-resume F§7 tests 1 and 2: stalled with the `Resume` label and the offer, nothing typed before the end of
    the displayed minute, then one `resume` to the same conversation; the stall, label and offer end."""
    launcher = harnessed(harness)
    tmux = launcher.tmux
    card = stalled_on(project, fake, launcher)
    assert resume_labels(fake, card) == ["Resume 2026-12-31 03:16"] and len(offer_items(fake, card)) == 1
    assert reason(project, launcher) is None and reset_at(project, launcher) == "2026-12-31 03:16"
    wall(3, 16)
    run_steps(launcher, 30)
    assert tmux.inputs == ASKED[harness]
    wall(3, 18)
    run_steps(launcher, 60)
    assert tmux.inputs == RESUMED[harness] and launcher.state == "working"
    assert resume_labels(fake, card) == [] and offer_items(fake, card) == []
    assert state_of(project, launcher).limit_recovery is None and state_of(project, launcher).limit_episode is None
    assert tmux.pastes == [PROMPT]


def test_old_codex_progress_text_does_not_block_quota_recovery(project, fake, harnessed, wall):
    launcher = harnessed("codex")
    tmux = launcher.tmux

    def exhaust(launcher):
        tmux.finish("", "• It shows Working (0s • esc to interrupt) during a turn.")
        quota(launcher)

    stalled_on(project, fake, launcher, reset=exhaust)
    wall(3, 18)
    step_until(launcher, lambda: tmux.inputs == RESUMED["codex"])


def test_devins_report_gives_the_reset_when_it_pushes_the_notice_off_the_screen(project, fake, harnessed, wall):
    """auto-resume F§7 tests 2 and 4, as seen in a real pane of 19 rows: the report alone stands for the notice, also
    after a limit that answered the `resume`."""
    launcher = harnessed("devin")
    tmux = launcher.tmux
    tmux.height = 17
    card = stalled_on(project, fake, launcher)
    assert "exhausted" not in tmux.text
    assert resume_labels(fake, card) == ["Resume 2026-12-31 03:16"] and reset_at(project, launcher) == "2026-12-31 03:16"
    once(launcher, lambda: quota(launcher, 8, 16))
    wall(3, 18)
    run_steps(launcher, 40)
    assert reset_at(project, launcher) == "2026-12-31 08:16" and tmux.inputs == [*RESUMED["devin"], *USAGE]
    wall(8, 18)
    run_steps(launcher, 60)
    assert tmux.inputs == [*RESUMED["devin"], *RESUMED["devin"]] and launcher.state == "working"
    tmux.finish("Done.")
    run_steps(launcher, 10)
    assert launcher.state != "limited" and state_of(project, launcher).limit_recovery is None


def test_devins_report_is_not_asked_for_while_a_user_is_attached(project, fake, harnessed):
    """auto-resume F§7 test 2."""
    launcher = harnessed("devin")
    tmux = launcher.tmux
    held(project, fake, launcher, holder_type=TYPES["devin"])
    tmux.clients = 1
    quota(launcher)
    run_steps(launcher, 30)
    assert tmux.inputs == [] and launcher.state == "limited" and reason(project, launcher) == "attached"
    tmux.clients = 0
    run_steps(launcher, 30)
    assert tmux.inputs == USAGE and reset_at(project, launcher) == "2026-12-31 03:16"


def test_a_draft_defers_devins_report(project, fake, harnessed):
    """auto-resume F§7 tests 2 and 3: a draft is left alone, the report is asked for once it is gone."""
    launcher = harnessed("devin")
    tmux = launcher.tmux
    held(project, fake, launcher, holder_type=TYPES["devin"])
    quota(launcher)
    tmux.draft = "half a thought"
    tmux.render()
    run_steps(launcher, 30)
    assert tmux.inputs == [] and tmux.draft == "half a thought" and reason(project, launcher) == "draft"
    tmux.draft = ""
    tmux.render()
    run_steps(launcher, 30)
    assert tmux.inputs == USAGE


@pytest.mark.parametrize("trace", ["attached", "detached-again", "at-the-submit-key"])
def test_devins_report_is_asked_for_again_after_a_user_came_before_its_submit_key(project, fake, harnessed, trace):
    """auto-resume F§2: the user left and the input line is empty again: kankan goes on by itself."""
    launcher = harnessed("devin")
    tmux = launcher.tmux
    held(project, fake, launcher, holder_type=TYPES["devin"])
    quota(launcher)
    step_until(launcher, lambda: tmux.inputs == USAGE[:1])

    def attach():
        tmux.before_input = None
        tmux.clients = 1
    if trace == "attached":
        tmux.clients = 1
    elif trace == "detached-again":
        tmux.activity = clock.now().timestamp()
    else:
        tmux.before_input = attach  # between kankan's last capture and the guard
    run_steps(launcher, 30)
    tmux.clients = 0
    run_steps(launcher, 30)
    assert tmux.inputs == USAGE[:1] and tmux.draft == "/usage"  # not submitted, and nothing typed behind it
    tmux.draft = ""
    tmux.render()
    run_steps(launcher, 60)
    assert tmux.inputs == [*USAGE[:1], *USAGE] and state_of(project, launcher).limit_recovery["reset_at"] is not None


@pytest.mark.parametrize("harness", ["agy", "codex", "devin"])
def test_a_guard_that_stays_withheld_shows_why_and_sends_nothing(project, fake, harnessed, wall, monkeypatch, harness):
    """auto-resume F§5: as on a pane left in copy mode: nothing reaches it, and `status` says that the input is
    withheld, for Devin already at the question for its report."""
    launcher = harnessed(harness)
    tmux = launcher.tmux
    monkeypatch.setattr(tmux, "guarded_input", lambda *args, **kwargs: "withheld")
    stalled_on(project, fake, launcher)
    wall(3, 18)
    run_steps(launcher, 60)
    assert tmux.inputs == [] and launcher.state == "limited" and reason(project, launcher) == "withheld"


@pytest.mark.parametrize("harness", ["codex", "devin"])
@pytest.mark.parametrize("blocker", ["attached", "draft"])
def test_a_user_or_a_draft_holds_the_resume_back(project, fake, harnessed, wall, harness, blocker):
    """auto-resume F§7 test 3: nothing is typed and `status` says why; the draft is left as it is."""
    launcher = harnessed(harness)
    tmux = launcher.tmux
    stalled_on(project, fake, launcher)
    if blocker == "attached":
        tmux.clients = 1
    else:
        tmux.draft = "half a thought"
        tmux.render()
    wall(3, 18)
    run_steps(launcher, 40)
    assert tmux.inputs == ASKED[harness] and reason(project, launcher) == blocker
    if blocker == "attached":
        tmux.clients = 0
    else:
        assert tmux.draft == "half a thought"
        tmux.draft = ""
        tmux.render()
    run_steps(launcher, 60)
    assert tmux.inputs == RESUMED[harness] and launcher.state == "working"


@pytest.mark.parametrize("harness", ["codex", "devin"])
def test_a_new_reset_after_resume_gets_one_more(project, fake, harnessed, wall, harness):
    """auto-resume F§7 test 4: the limit is still there after `resume`: the label shows the new time, Devin is asked
    for its report again, and one more `resume` follows the new reset."""
    launcher = harnessed(harness)
    tmux = launcher.tmux
    card = stalled_on(project, fake, launcher)
    once(launcher, lambda: quota(launcher, 8, 16))
    wall(3, 18)
    run_steps(launcher, 40)
    assert launcher.state == "limited" and reset_at(project, launcher) == "2026-12-31 08:16"
    assert resume_labels(fake, card) == ["Resume 2026-12-31 08:16"] and len(offer_items(fake, card)) == 1
    assert tmux.inputs == [*RESUMED[harness], *ASKED[harness]]
    wall(8, 16)
    run_steps(launcher, 20)
    assert tmux.inputs == [*RESUMED[harness], *ASKED[harness]]
    wall(8, 18)
    run_steps(launcher, 60)
    assert tmux.inputs == [*RESUMED[harness], *RESUMED[harness]] and launcher.state == "working"


@pytest.mark.parametrize("effect", ["answer", "limit"])
def test_an_older_echo_that_scrolls_off_hides_no_answer(project, fake, harnessed, wall, effect):
    """auto-resume F§7 tests 1 and 4 in a low pane: the second `resume` is answered between two polls, and the echo of
    the first one leaves the screen as the new one appears: one echo before, one after."""
    launcher = harnessed("codex")
    tmux = launcher.tmux
    tmux.height = 12
    stalled_on(project, fake, launcher)
    once(launcher, lambda: quota(launcher, 8, 16))
    wall(3, 18)
    run_steps(launcher, 40)
    assert tmux.text.count("› resume") == 1 and reset_at(project, launcher) == "2026-12-31 08:16"
    once(launcher, (lambda: quota(launcher, 13, 16)) if effect == "limit" else (lambda: tmux.finish("", "• Done.")))
    wall(8, 18)
    run_steps(launcher, 40)
    assert tmux.text.count("› resume") == 1 and tmux.inputs == [*RESUMED["codex"], *RESUMED["codex"]]
    if effect == "limit":
        assert reset_at(project, launcher) == "2026-12-31 13:16" and reason(project, launcher) is None
    else:
        assert launcher.state != "limited" and state_of(project, launcher).limit_recovery is None


@pytest.mark.parametrize("harness,again", [("codex", "same"), ("codex", "none"), ("devin", "none")])
def test_no_further_resume_without_a_new_reset(project, fake, harnessed, wall, harness, again):
    """auto-resume F§7 test 4: the same time within the hour, or none, is no new reset."""
    launcher = harnessed(harness)
    stalled_on(project, fake, launcher)
    once(launcher, (lambda: quota(launcher)) if again == "same" else (lambda: without_reset(launcher)))
    wall(3, 18)
    run_steps(launcher, 60)
    typed = [*RESUMED[harness], *ASKED[harness]]
    assert launcher.tmux.inputs == typed and reason(project, launcher) == "unknown_reset"
    wall(23, 0)
    run_steps(launcher, 30)
    assert launcher.tmux.inputs == typed and launcher.state == "limited"


@pytest.mark.parametrize("harness", ["codex", "devin"])
def test_a_limit_without_a_reset_waits_for_the_user(project, fake, harnessed, wall, harness):
    """auto-resume F§7 test 5: no label, the offer, and nothing typed but Devin's report."""
    launcher = harnessed(harness)
    card = stalled_on(project, fake, launcher, without_reset)
    assert resume_labels(fake, card) == [] and len(offer_items(fake, card)) == 1
    wall(23, 0, day=1)
    run_steps(launcher, 40)
    assert launcher.tmux.inputs == ASKED[harness] and reason(project, launcher) == "unknown_reset"


@pytest.mark.parametrize("harness", ["codex", "devin"])
def test_a_limit_while_waiting_keeps_the_question_open(project, fake, harnessed, wall, harness):
    """auto-resume F§7 test 6: after the reset `resume` is typed and the card keeps `Answer needed`."""
    launcher = harnessed(harness)
    card = held(project, fake, launcher, holder_type=TYPES[harness])
    labels.set_label(project, card["id"], project.cfg.labels["answer_needed"], "ask",  # as `kankan ask` does
                     instancestate.Store(project.paths, launcher.instance))
    go_waiting(project, launcher)
    quota(launcher)
    run_steps(launcher, 14)
    assert launcher.state == "limited"
    wall(3, 18)
    run_steps(launcher, 40)
    launcher.tmux.finish("Done.")
    run_steps(launcher, 10)
    assert launcher.tmux.inputs == RESUMED[harness] and launcher.state == "waiting_human"
    assert "Answer needed" in label_names(fake, card) and launcher.tmux.pastes == [PROMPT]


@pytest.mark.parametrize("harness", ["codex", "devin"])
@pytest.mark.parametrize("known", [True, False], ids=["known-reset", "unknown-reset"])
def test_a_graceful_stop_ends_a_stall_at_once(project, fake, harnessed, harness, known):
    """auto-resume F§7 test 7: the card stays with the instance and nothing is typed, not even the exit command."""
    launcher = harnessed(harness)
    card = stalled_on(project, fake, launcher, quota if known else without_reset)
    typed, pastes = list(launcher.tmux.inputs), list(launcher.tmux.pastes)
    request_stop(project, launcher)
    assert run_steps(launcher, 1) is True
    assert launcher.tmux.inputs == typed and launcher.tmux.pastes == pastes
    assert record_of(project, card).holder == launcher.instance


@pytest.mark.parametrize("harness", ["codex", "devin"])
def test_a_restarted_stall_gets_its_task_again_after_the_reset(project, fake, harnessed, wall, restart, harness):
    """auto-resume F§7 test 7: the replacement is stalled until the reset and then gets the prompt, never `resume`."""
    launcher = harnessed(harness)
    stalled_on(project, fake, launcher)
    new = restart(launcher)
    run_steps(new, 10)
    wall(3, 16)
    run_steps(new, 10)
    assert new.state == "limited" and new.tmux.pastes == [] and new.tmux.inputs == []
    wall(3, 18)
    run_steps(new, 30)
    assert new.tmux.pastes == [PROMPT] and new.tmux.inputs == [] and new.state == "working"


def request_text(cause):
    return messages.SUSPEND_REQUEST.format(reason=messages.SUSPEND_REASONS[cause])


@pytest.mark.parametrize("harness", ["agy", "codex", "devin"])
@pytest.mark.parametrize("event,cause", [(put_hold, "hold"), (move_card, "moved")], ids=["hold", "moved"])
def test_a_suspended_card_is_asked_for_at_the_reset(project, fake, harnessed, wall, harness, event, cause):
    """auto-resume F§7 test 8: the request replaces `resume`; `suspend_cause` is saved before the submit key and the
    instance turns to `suspending` only once the turn goes on."""
    launcher = harnessed(harness)
    tmux = launcher.tmux
    card = stalled_on(project, fake, launcher)
    event(project, fake, launcher, card)
    run_steps(launcher, 12)
    assert tmux.inputs == ASKED[harness] and reason(project, launcher) == "suspension"
    seen = []

    def look():
        if tmux.draft.startswith("kankan:"):
            seen.append(state_of(project, launcher).task.get("suspend_cause"))
    tmux.before_input = look
    wall(3, 18)
    step_until(launcher, lambda: tmux.inputs[-2:] == [request_text(cause), "Enter"])
    assert seen == [cause] and "resume" not in tmux.inputs
    run_steps(launcher, 2)
    assert launcher.state == "limited" and state_of(project, launcher).suspend_requested is not None
    run_steps(launcher, 30)
    assert launcher.state == "suspending" and tmux.inputs[-2:] == [request_text(cause), "Enter"]
    assert tmux.inputs.count(request_text(cause)) == 1 and tmux.pastes == [PROMPT]
    assert state_of(project, launcher).suspend_requested is None
    assert state_of(project, launcher).task["suspend_cause"] == cause
    assert record_of(project, card).holder == launcher.instance


@pytest.mark.parametrize("harness", ["codex", "devin"])
def test_an_undone_hold_resumes(project, fake, harnessed, wall, harness):
    """auto-resume F§7 test 8: with `HOLD` removed before the reset the agent gets `resume`."""
    launcher = harnessed(harness)
    card = stalled_on(project, fake, launcher)
    put_hold(project, fake, launcher, card)
    run_steps(launcher, 12)
    fake.user_label(card["id"], project.cfg.labels["hold"], add=False)
    run_steps(launcher, 12)
    wall(3, 18)
    run_steps(launcher, 60)
    assert launcher.tmux.inputs == RESUMED[harness] and launcher.state == "working"


@pytest.mark.parametrize("harness", ["agy", "codex", "devin"])
def test_the_request_is_sent_again_after_the_next_reset(project, fake, harnessed, wall, harness):
    """auto-resume F§7 test 8: the limit is still there after the request: `suspend_cause` goes, the request stays
    pending and is typed after the new reset."""
    launcher = harnessed(harness)
    tmux = launcher.tmux
    card = stalled_on(project, fake, launcher)
    put_hold(project, fake, launcher, card)
    run_steps(launcher, 12)
    once(launcher, lambda: quota(launcher, 8, 16))
    wall(3, 18)
    run_steps(launcher, 40)
    assert tmux.inputs.count(request_text("hold")) == 1 and launcher.state == "limited"
    assert "suspend_cause" not in state_of(project, launcher).task and launcher.suspend_pending()
    assert reset_at(project, launcher) == "2026-12-31 08:16"
    wall(8, 18)
    run_steps(launcher, 60)
    requests = [" ".join(text.split()) for text in tmux.inputs]
    assert requests.count(request_text("hold")) == 2 and "resume" not in tmux.inputs
    assert launcher.state == "suspending"


@pytest.mark.parametrize("harness", ["agy", "codex", "devin"])
def test_a_withheld_request_leaves_no_suspend_cause(project, fake, harnessed, wall, harness):
    """auto-resume F§7 test 8: a screen that changed before the submit key: nothing reached the agent."""
    launcher = harnessed(harness)
    tmux = launcher.tmux
    card = stalled_on(project, fake, launcher)
    put_hold(project, fake, launcher, card)
    run_steps(launcher, 12)
    changed = []

    def change():
        if tmux.draft.startswith("kankan:"):
            changed.append(tmux.draft)
            tmux.draft += " x"
            tmux.render()
            tmux.before_input = None
    tmux.before_input = change
    wall(3, 18)
    step_until(launcher, lambda: changed)
    assert tmux.inputs[-1] == request_text("hold") and "suspend_cause" not in state_of(project, launcher).task
    assert launcher.suspend_pending()
    tmux.draft = changed[0]
    tmux.render()
    run_steps(launcher, 60)
    assert tmux.inputs[-2:] == [request_text("hold"), "Enter"] and launcher.state == "suspending"


@pytest.mark.parametrize("harness", ["codex", "devin"])
def test_a_reassigned_stall_is_retired_without_input(project, fake, harnessed, wall, harness):
    """auto-resume F§7 test 9: nothing is typed into the old conversation, and the instance is idle after the reset."""
    launcher = harnessed(harness)
    card = stalled_on(project, fake, launcher)
    tick_reassign(project, fake, launcher, card)
    run_steps(launcher, 12)
    assert launcher.task is None and launcher.state == "limited"
    wall(3, 18)
    run_steps(launcher, 8)
    assert launcher.state == "idle" and launcher.tmux.inputs == ASKED[harness]
    assert state_of(project, launcher).limit_episode is None


def test_codexs_cheaper_model_offer_is_refused_during_a_stall(project, fake, harnessed, wall):
    """auto-resume F§7 test 14: the current model is kept and the recovery goes on."""
    launcher = harnessed("codex")
    tmux = launcher.tmux
    stalled_on(project, fake, launcher)
    tmux.show((SCREENS / "known__codex_model_switch.txt").read_text())
    run_steps(launcher, 8)
    assert tmux.keys == [["3"]] and tmux.inputs == [] and launcher.state == "limited"
    tmux.render()
    wall(3, 18)
    run_steps(launcher, 60)
    assert tmux.inputs == RESUMED["codex"] and launcher.state == "working"


@pytest.mark.parametrize("harness", ["codex", "devin"])
def test_an_unknown_screen_during_a_stall_gets_no_error(project, fake, harnessed, wall, harness):
    """auto-resume F§7 test 15: no `Error` for it, and `status` says that the screen is not recognized."""
    launcher = harnessed(harness)
    card = stalled_on(project, fake, launcher)
    launcher.tmux.show("Something else entirely")
    wall(3, 18)
    run_steps(launcher, 40)
    clock.sleep((launcher.setting("screen_blocked_minutes") + 1) * 60)
    run_steps(launcher, 10)
    assert launcher.state == "limited" and reason(project, launcher) == "screen"
    assert "Error" not in label_names(fake, card) and launcher.tmux.inputs == ASKED[harness]


@pytest.mark.parametrize("harness", ["codex", "devin"])
def test_an_older_notice_does_not_stall_the_next_card(project, fake, harnessed, harness):
    """auto-resume T§5: an idle instance still shows a limit when it takes a card: the prompt is sent, and a limit
    that still holds is reported again."""
    launcher = harnessed(harness)
    tmux = launcher.tmux
    quota(launcher)
    run_steps(launcher, 4)
    assign(project, fake, launcher, holder_type=TYPES[harness])
    launcher.fresh_agent = True
    run_steps(launcher, 12)
    assert tmux.pastes == [PROMPT] and tmux.inputs == [] and launcher.state == "working"
    assert state_of(project, launcher).limit_recovery is None


@pytest.mark.parametrize("harness", ["codex", "devin"])
def test_a_prompt_answered_by_a_limit_is_not_sent_again(project, fake, harnessed, wall, harness):
    """auto-resume F§7 tests 1 and 2: the card's prompt met the limit: after the reset `resume` follows it."""
    launcher = harnessed(harness)
    tmux = launcher.tmux
    once(launcher, lambda: quota(launcher))
    assign(project, fake, launcher, holder_type=TYPES[harness])
    launcher.fresh_agent = True
    run_steps(launcher, 20)
    assert launcher.state == "limited" and launcher.delivery is None and launcher.writes == []
    wall(3, 18)
    run_steps(launcher, 60)
    assert tmux.pastes == [PROMPT] and tmux.inputs == RESUMED[harness] and launcher.state == "working"


@pytest.mark.parametrize("harness", ["codex", "devin"])
def test_nothing_is_typed_after_a_failed_delivery(project, fake, harnessed, wall, harness):
    """auto-resume T§4: whether the agent got the earlier input is unknown, so the user decides; once that is settled
    the recovery goes on."""
    launcher = harnessed(harness)
    card = held(project, fake, launcher, holder_type=TYPES[harness])
    if harness == "codex":
        launcher.report_delivery_failure("prompt")
        assert "Error" in label_names(fake, card)
    else:  # its own record, without the text whose echo would settle it
        launcher.delivery = {"kind": "prompt", "attempt": 2, "n": 1, "failed": True, "label_set": False}
    quota(launcher)
    run_steps(launcher, 14)
    wall(3, 18)
    run_steps(launcher, 30)
    assert launcher.state == "limited" and launcher.tmux.inputs == [] and reason(project, launcher) == "delivery"
    if harness == "codex":
        fake.user_label(card["id"], project.cfg.labels["error"], add=False)
    else:
        launcher.delivery = None
    run_steps(launcher, 60)
    assert launcher.tmux.inputs == RESUMED[harness][:2]  # `resume`, or Devin's report, whose countdown starts now


def test_a_devin_limit_without_the_prompts_echo_does_not_confirm_it(project, fake, harnessed, wall):
    """auto-resume T§5: a notice that no echo ties to the prompt says nothing about it, and nothing is typed while its
    delivery is unresolved."""
    launcher = harnessed("devin")
    tmux = launcher.tmux

    def unechoed():
        tmux.transcript = list(tmux.HEADER)
        quota(launcher)
    once(launcher, unechoed)
    assign(project, fake, launcher, holder_type=TYPES["devin"])
    launcher.fresh_agent = True
    run_steps(launcher, 20)
    assert launcher.state == "limited" and launcher.delivery is not None
    wall(3, 18)
    run_steps(launcher, 60)
    assert "resume" not in tmux.inputs


def test_stop_when_limit_first_seen_during_outage_without_reset(project, fake, harnessed, monkeypatch):
    launcher = harnessed("codex")
    card = held(project, fake, launcher, holder_type=TYPES["codex"])
    take_board_down(project, launcher, monkeypatch)
    launcher.tmux.exhaust(None)
    run_steps(launcher, 1)
    request_stop(project, launcher)
    assert run_steps(launcher, 1)
    assert record_of(project, card).holder == launcher.instance


def test_undone_hold_after_paste_recovers_after_draft_cleared(project, fake, harnessed, wall):
    launcher = harnessed("codex")
    tmux = launcher.tmux
    card = stalled_on(project, fake, launcher)
    put_hold(project, fake, launcher, card)
    run_steps(launcher, 12)
    wall(3, 18)
    step_until(launcher, lambda: launcher.recovery.typing.phase == "paste")
    assert tmux.draft == request_text("hold")
    fake.user_label(card["id"], project.cfg.labels["hold"], add=False)
    launcher.next_board_check = 0.0
    run_steps(launcher, 12)
    assert tmux.draft == request_text("hold") and "Enter" not in tmux.inputs
    tmux.draft = ""
    tmux.render()
    step_until(launcher, lambda: tmux.inputs[-2:] == ["resume", "Enter"])
    assert tmux.inputs.count(request_text("hold")) == 1
