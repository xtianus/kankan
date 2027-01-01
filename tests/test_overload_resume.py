"""The recovery of a Codex agent stopped by a temporary error of its model service (auto-resume F§4, T§7), in-process
with a fake pane that behaves as Codex was observed, the fake board and virtual time. The F§7 tests of the errors are 7,
10, 11, 12 and 13; the guard on a real tmux server is in ``test_tmux.py``."""
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from kankan import adapters, boardsettings, clock, diag, instancestate, labels, messages, overload_resume, resume_input
from kankan import launcher as launcher_mod
from kankan.cards import Record
from kankan.config import save_config
from kankan.errors import KankanError, Status
from kankan.launcher import Launcher, Write
from kankan.refstore import card_ref
from tests.helpers import bind_project
from tests.launcher_fakes import CodexTmux, FakeTmux, make_launcher, release, run_steps
from tests.test_limit_reassign import comments_with
from tests.test_suitewait import finish as finish_run, ticket

CODEX = "codex-gpt61sol-high"
CLAUDE = "claude-opus55-medium"
SCREENS = Path(__file__).parent / "fixtures" / "screens"
START = datetime(2026, 12, 31, 0, 42).astimezone()
PROMPT = "Run the current kankan task (kankan-implementation skill)."
ERROR = "■ unexpected status 503 Service Unavailable: fixture error, url: http://127.0.0.1:8080/v1"
TYPED = ["resume", "Enter"]  # the inputs of one submitted `resume`


@pytest.fixture(autouse=True)
def no_code_check(monkeypatch):
    """The launcher's code check hashes the installed package at every step; ``test_codecheck.py`` covers it."""
    monkeypatch.setattr(Launcher, "check_code", lambda self: None)


@pytest.fixture(autouse=True)
def wall(monkeypatch, virtual_time):
    """The wall clock follows the virtual time from ``START``."""
    monkeypatch.setattr(clock, "now", lambda: START + timedelta(seconds=virtual_time[0]))


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch, agent_path):
    """The inactivity time of 1 minute is shorter than the 10 minutes between two attempts (F§7 test 10)."""
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=False, ready_settle_seconds=2,
                           wait_poll_seconds=5, poll_seconds=5, idle_ready_minutes=1, write_quiet_seconds=3)
    project.cfg.agents = {"phases": {phase: [{"type": CODEX, "max": 3}, {"type": CLAUDE, "max": 3}]
                                     for phase in ("analysis", "impl", "review", "integration")}}
    save_config(project.paths, project.cfg)
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "ok")
    return project


@pytest.fixture
def fake(fake_trello):
    return fake_trello


@pytest.fixture
def launcher(project):
    launcher = make_launcher(project, "impl-codex-1", harness="codex", agent_type=CODEX, tmux=CodexTmux())
    yield launcher
    release(project, launcher)


@pytest.fixture
def held(project, fake, launcher):
    """A card the Codex agent works on: its prompt was submitted and the agent works."""
    return hold_card(project, fake, launcher, CODEX)


@pytest.fixture
def restart(project, monkeypatch):
    """The launcher gone and started again with a new agent process on a ready pane."""
    made = []

    def start(old):
        release(project, old)
        monkeypatch.delenv("TMUX_PANE", raising=False)
        monkeypatch.setattr(launcher_mod.procutil, "set_child_subreaper", lambda: None)
        monkeypatch.setattr(launcher_mod.procutil, "terminate_agent_tree", lambda *args, **kwargs: [])
        launcher = Launcher(project, CodexTmux(), old.instance)

        def spawn():
            overload_resume.new_process(launcher)  # as the real ``spawn_agent``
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


def hold_card(project, fake, launcher, holder_type):
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    record = Record(card=card["id"], short=card["shortLink"], stage="impl", holder=launcher.instance,
                    holder_type=holder_type, assignment=card["id"][-16:].rjust(16, "0"), held="assigned")
    project.refs.create(card_ref(card["id"]), project.refs.write_blob(record.to_dict()))
    launcher.fresh_agent = True
    if launcher.harness == "claude":
        launcher.tmux.on_paste = lambda text: launcher.tmux.show("working")
    run_steps(launcher, 6)
    assert launcher.state == "working"
    return card


def state_of(project, launcher):
    return instancestate.load_state(project.paths, launcher.instance)


def shown(project, launcher):
    """The instance's row of `kankan status` and the lines under it."""
    [row] = [row for phase in diag.status(project)["phases"] for row in phase["instances"]
             if row["instance"] == launcher.instance]
    return row, diag._instance_text(row)[1:]


def has_error(project, fake, card):
    return project.cfg.labels["error"] in fake.state["cards"][card["id"]]["idLabels"]


def holder(project, card):
    return Record.from_blob(project.refs.read(card_ref(card["id"])).meta).holder


def pass_time(launcher, seconds, step=10):
    """The steps of ``seconds`` of virtual time; none of them asks to exit."""
    assert not run_steps(launcher, int(seconds // step), step)


def step_until(launcher, done, step=10, limit=150):
    for _ in range(limit):
        if done():
            return
        assert not run_steps(launcher, 1, step)
    raise AssertionError(f"not reached: {launcher.state}, {launcher.tmux.inputs}, {launcher.overload}\n"
                         f"{launcher.tmux.text}")


def fail_turn(launcher, error=None):
    """The turn ends with ``error``, and the launcher sees it."""
    launcher.tmux.fail(*([] if error is None else [error]))
    run_steps(launcher, 2)


def request_stop(project, launcher):
    instancestate.update_state(project.paths, launcher.instance, lambda state: setattr(state, "stop_requested", True))


def take_board_down(project, launcher, patch):
    def down(*args, **kwargs):
        raise KankanError(Status.NETWORK_ERROR, "Trello timed out")
    patch.setattr(project.board, "snapshot", down)
    launcher.next_registry_check = 0.0


def give_up(launcher):
    """The sixth `resume` meets the error again; the five before it are assumed."""
    fail_turn(launcher)
    launcher.overload.attempts = 5
    launcher.tmux.answer = lambda text: launcher.tmux.fail() if text == "resume" else None
    step_until(launcher, lambda: launcher.overload.gave_up is not None)
    run_steps(launcher, 3)
    launcher.tmux.answer = None


def assert_undisturbed(project, fake, launcher, card):
    """F§4 "Meanwhile": the instance is working, neither reminded nor shown as stopped, without `Error`, stall or
    reassignment offer."""
    state = state_of(project, launcher)
    assert launcher.state == "working" and state.state == "working" and state.stopped is None
    assert state.screen_blocked is None and state.limit_recovery is None and state.limit_episode is None
    assert launcher.tmux.pastes == [PROMPT] and not has_error(project, fake, card)
    names = [fake.state["labels"][i]["name"] for i in fake.state["cards"][card["id"]]["idLabels"]
             if i in fake.state["labels"]]
    assert not [name for name in names if name.startswith("Resume ")]
    assert not [item for checklist in fake.state["checklists"].values() if checklist["idCard"] == card["id"]
                for item in checklist["checkItems"] if item["name"] == "Reassign to another agent"]
    assert shown(project, launcher)[0]["stopped_since"] is None


# ---------------------------------------------------------------- recognition (F§7 tests 10, 12, 13; T§7)

@pytest.mark.parametrize("name,expected", [
    ("ready__codex_error_503", "■ unexpected status 503"),
    ("ready__codex_error_529", "■ unexpected status 529"),
    ("ready__codex_error_500", "■ We’re currently experiencing high demand"),
    ("ready__codex_error_429", "■ exceeded retry limit, last status: 429"),
    ("ready__codex_error_capacity", "■ Selected model is at capacity"),
    ("ready__codex_error_stream_closed", "■ stream disconnected before completion: stream closed"),
    ("ready__codex_error_stream_failed", "■ stream disconnected before completion: fixture"),
    ("ready__codex_error_after_resume", "■ unexpected status 503"),
    ("unknown__codex_draft_resume", None),
    ("unknown__codex_draft_home", None),
    ("ready__codex_error_content_filter", None),
    ("ready__codex_error_then_answer", None),
    ("ready__codex_ruled_idle", None),
    ("working__codex_resume_echo", None),
    ("limit__codex_usage_limit_ruled", None),
    ("limit__codex_usage_limit_ruled_narrow", None),
])
def test_the_captured_screens(name, expected):
    """F§7 tests 10 and 12: each captured error is recognized; the content filter, an answer after an error, a draft
    alone, work and a usage limit are not."""
    adapter = adapters.load_adapter(None, "codex", names=False)
    text = (SCREENS / f"{name}.txt").read_text()
    found = overload_resume.message(adapter, resume_input.LAYOUTS["codex"].parse(text))
    assert (found is None) == (expected is None), found
    if expected is not None:
        assert found.startswith(expected)
        assert adapters.classify(adapter, text, 30, START).state in ("ready", "unknown")


@pytest.mark.parametrize("block,recognized", [
    ("■ unexpected status 500 Internal Server Error: x", True),
    ("■ unexpected status 599: x", True),
    ("■ unexpected status 404 Not Found: x", False),
    ("■ unexpected status 429 Too Many Requests: x", False),
    ("■ exceeded retry limit, last status: 500 Internal Server Error", True),
    ("■ exceeded retry limit, last status: 401 Unauthorized", False),
    ("■ We're currently experiencing high demand, which may cause temporary errors.", True),
    ("■ Selected model is at capacity. Please try a different model.", True),
    ("■ stream disconnected before completion: stream closed before response.completed", True),
    ("■ stream disconnected before completion: Incomplete response returned, reason: content_filter", False),
    ("■ You’ve hit your usage limit. Try again at 9:45 PM.", False),
    ("• unexpected status 503 Service Unavailable", False),
    ("• The run stopped with: ■ unexpected status 503 Service Unavailable", False),
    ("unexpected status 503 Service Unavailable", False),
])
def test_the_table_of_errors(block, recognized):
    """F§7 test 12 (T§7): the status codes of the table, and no message of the agent's own reply."""
    adapter = adapters.load_adapter(None, "codex", names=False)
    assert adapters.temporary_error(adapter, block) == (block if recognized else None)


@pytest.mark.parametrize("harness", ["claude", "devin", "agy"])
def test_only_codex_ships_patterns(harness):
    """F§7 test 13 (F§1): the other harnesses have none."""
    assert adapters.load_adapter(None, harness, names=False).temporary_error == []


def override(tmp_path, change):
    (tmp_path / "kankan.tune").mkdir(exist_ok=True)
    (tmp_path / "kankan.tune" / "agents.json").write_text(json.dumps({"codex": {"temporary_error": change}}))
    return adapters.load_adapter(tmp_path, "codex", names=False)


@pytest.mark.parametrize("change,message", [
    ("■ boom", "temporary_error must be a list of non-empty strings"),
    ([""], "temporary_error must be a list of non-empty strings"),
    ([5], "temporary_error must be a list of non-empty strings"),
    (["("], "invalid adapter pattern '('"),
])
def test_the_adapter_key_is_validated(tmp_path, change, message):
    with pytest.raises(KankanError) as error:
        override(tmp_path, change)
    assert error.value.status is Status.CONFIG_ERROR and message in error.value.message


def test_the_adapter_key_is_overridable(tmp_path):
    assert override(tmp_path, ["■ boom"]).temporary_error == ["■ boom"]


# ---------------------------------------------------------------- F§7 test 10

@pytest.mark.parametrize("idle_minutes", [1, 5], ids=["error-limit-1m", "reminder-2m"])
def test_an_error_is_resumed_after_10_minutes(project, fake, launcher, held, monkeypatch, idle_minutes):
    """F§7 test 10: nothing is typed before 10 minutes, no reminder, `stopped` or `Error` meanwhile, the status line,
    then one `resume` and the agent goes on."""
    setting = launcher.setting
    monkeypatch.setattr(launcher, "setting",
                        lambda key: idle_minutes if key == "idle_ready_minutes" else setting(key))
    fail_turn(launcher)
    seen = clock.now()
    row, lines = shown(project, launcher)
    at = datetime.fromisoformat(row["overload_recovery"]["next_at"].replace("Z", "+00:00"))
    assert timedelta(minutes=9, seconds=55) < at - seen <= timedelta(minutes=10)
    assert row["overload_recovery"] == {"reason": None, "next_at": row["overload_recovery"]["next_at"], "attempts": 0,
                                        "gave_up": None}
    assert lines == [f"      overload: resumes by itself after {at.astimezone():%Y-%m-%d %H:%M}"]
    pass_time(launcher, 9 * 60)
    assert launcher.tmux.inputs == []
    assert_undisturbed(project, fake, launcher, held)
    step_until(launcher, lambda: len(launcher.tmux.inputs) == 2)
    assert launcher.tmux.inputs == TYPED and clock.now() - seen < timedelta(minutes=11)
    pass_time(launcher, 30)
    launcher.tmux.finish("• All done.")
    pass_time(launcher, 20)
    assert launcher.tmux.inputs == TYPED and "overload_recovery" not in shown(project, launcher)[0]
    assert_undisturbed(project, fake, launcher, held)


@pytest.mark.parametrize("obstacle", ["attached", "draft", "draft-first"])
def test_an_attached_user_or_a_draft_holds_the_resume_back(project, fake, launcher, held, obstacle):
    """F§7 test 10: nothing is typed while a user is attached or a draft stands in the input line, also past the
    inactivity time; `kankan status` says why. Afterwards the `resume` is typed."""
    expected = "attached" if obstacle == "attached" else "draft"
    draft = "" if obstacle == "attached" else "half a thought"
    if obstacle == "draft-first":  # the draft hides the footer when the error is first seen: the screen is unknown
        launcher.tmux.draft = draft
    fail_turn(launcher)
    if obstacle == "attached":
        launcher.tmux.clients = 1
    else:
        launcher.tmux.draft = draft
        launcher.tmux.render()
    pass_time(launcher, 15 * 60)
    assert launcher.tmux.inputs == [] and launcher.tmux.draft == draft
    assert_undisturbed(project, fake, launcher, held)
    row, lines = shown(project, launcher)
    assert row["overload_recovery"]["reason"] == expected
    assert lines == [f"      overload: {messages.QUOTA_RECOVERY_REASONS[expected]}"]
    launcher.tmux.clients, launcher.tmux.draft = 0, ""
    launcher.tmux.render()
    step_until(launcher, lambda: len(launcher.tmux.inputs) == 2)
    assert launcher.tmux.inputs == TYPED


@pytest.mark.parametrize("line", ["  attempt 2/3 passed", '  The text "esc to interrupt" is matched.',
                                  "• It shows Working (0s • esc to interrupt) during a turn."])
def test_progress_text_in_the_transcript_does_not_block_recovery(launcher, held, line):
    launcher.tmux.finish("", line)
    fail_turn(launcher)
    assert launcher.overload.active and launcher.overload.work_since is None
    step_until(launcher, lambda: launcher.tmux.inputs == TYPED)


@pytest.mark.parametrize("blocked", ["paste", "submit"])
def test_persistent_guard_refusal_counts_toward_give_up(project, fake, launcher, held, monkeypatch, blocked):
    original = launcher.tmux.guarded_input

    def guard(*args, **kwargs):
        step = "paste" if kwargs.get("text") is not None else "submit"
        return "withheld" if step == blocked else original(*args, **kwargs)

    monkeypatch.setattr(launcher.tmux, "guarded_input", guard)
    fail_turn(launcher)
    step_until(launcher, lambda: launcher.overload.reason == "withheld")
    assert shown(project, launcher)[0]["overload_recovery"]["reason"] == "withheld"
    step_until(launcher, lambda: launcher.overload.attempts == 1)
    pass_time(launcher, 60)
    assert shown(project, launcher)[0]["overload_recovery"]["reason"] == "withheld"
    step_until(launcher, lambda: has_error(project, fake, held), step=30, limit=200)
    assert launcher.overload.attempts == overload_resume.ATTEMPTS
    assert launcher.tmux.inputs == (["resume"] if blocked == "submit" else [])
    if blocked == "submit":
        fake.user_label(held["id"], project.cfg.labels["hold"])
        launcher.tmux.draft = ""
        launcher.tmux.render()
        step_until(launcher, lambda: launcher.state == "suspending")
        assert launcher.tmux.inputs == ["resume"]


def test_a_screen_the_recovery_does_not_know_is_reported(project, fake, launcher, held):
    """F§7 test 10 (T§7): with the footer gone and an empty composer nothing is typed and the reason is `screen`."""
    fail_turn(launcher)
    launcher.tmux.mangle = lambda text: text.replace("  ← for agents · ? for shortcuts", "  something new")
    launcher.tmux.render()
    pass_time(launcher, 15 * 60)
    assert launcher.tmux.inputs == [] and not has_error(project, fake, held)
    assert state_of(project, launcher).stopped is None


def test_a_hold_suspends_at_once(project, fake, launcher, held):
    """F§7 test 10: the suspension request is sent without waiting for the 10 minutes, and no `resume`."""
    fail_turn(launcher)
    fake.user_label(held["id"], project.cfg.labels["hold"])
    pass_time(launcher, 60)
    request = messages.SUSPEND_REQUEST.format(reason=messages.SUSPEND_REASONS["hold"])
    assert launcher.tmux.pastes == [PROMPT, request] and launcher.tmux.inputs == []
    assert launcher.state == "suspending" and state_of(project, launcher).task["suspend_cause"] == "hold"
    assert "overload_recovery" not in shown(project, launcher)[0]


def test_an_error_while_suspending_is_resumed(project, fake, launcher, held):
    """F§7 test 10 (F§4): an error during the suspension gets `resume`, also though the card is on `HOLD`."""
    fake.user_label(held["id"], project.cfg.labels["hold"])
    launcher.tmux.finish("• Still at it.")  # Codex takes the request at a ready screen
    step_until(launcher, lambda: len(launcher.tmux.pastes) == 2)
    pass_time(launcher, 10)
    fail_turn(launcher)
    assert launcher.state == "suspending" and shown(project, launcher)[0]["overload_recovery"]["attempts"] == 0
    step_until(launcher, lambda: len(launcher.tmux.inputs) == 2)
    assert launcher.tmux.inputs == TYPED and launcher.state == "suspending"
    assert state_of(project, launcher).task["suspend_cause"] == "hold" and holder(project, held) == launcher.instance


def test_a_restart_sends_the_task_at_once(project, fake, launcher, held, restart):
    """F§7 test 10: the new agent gets its task again, and the error is forgotten."""
    fail_turn(launcher)
    assert state_of(project, launcher).overload is not None
    new = restart(launcher)
    run_steps(new, 10)
    assert new.tmux.pastes == [PROMPT] and new.tmux.inputs == [] and new.state == "working"
    assert state_of(project, new).overload is None


def test_an_error_met_during_an_outage_is_not_shown_as_stopped(project, fake, launcher, held, monkeypatch):
    """F§7 test 10 (T§7): an error seen while the board is unreachable; no `stopped` and no input until it answers."""
    with monkeypatch.context() as patch:
        take_board_down(project, launcher, patch)
        fail_turn(launcher)
        pass_time(launcher, 12 * 60)
        state = state_of(project, launcher)
        assert state.overload is not None and state.stopped is None and launcher.tmux.inputs == []
    launcher.next_registry_check = 0.0
    step_until(launcher, lambda: len(launcher.tmux.inputs) == 2)
    assert launcher.tmux.inputs == TYPED


# ---------------------------------------------------------------- F§7 test 11

def test_six_attempts_then_error_and_one_comment(project, fake, launcher, held):
    """F§7 test 11: six `resume`, then `Error` with the comment of F§4, once; nothing is typed afterwards and no second
    `Error` for inactivity follows."""
    launcher.tmux.answer = lambda text: launcher.tmux.fail() if text == "resume" else None
    fail_turn(launcher)
    for attempt in range(1, 7):
        step_until(launcher, lambda: len(launcher.tmux.inputs) == 2 * attempt)
        run_steps(launcher, 5)
        assert not has_error(project, fake, held) or attempt == 6
    assert launcher.tmux.inputs == TYPED * 6
    comment = ("kankan: the agent keeps stopping on a temporary error of its model service, also after 6 attempts to "
               f"resume it: `{ERROR}`. Type `resume` in its tmux session `{launcher.session_name()}` to go on.")
    assert has_error(project, fake, held)
    assert len(comments_with(fake, held["id"], comment)) == 1
    row, lines = shown(project, launcher)
    assert row["overload_recovery"]["next_at"] is None and row["overload_recovery"]["gave_up"] is not None
    assert lines == ["      overload: gave up after 6 attempts, resume it in its terminal"]
    pass_time(launcher, 40 * 60, step=20)
    assert launcher.tmux.inputs == TYPED * 6 and launcher.tmux.pastes == [PROMPT]
    assert len(fake.card_comments(held["id"])) == len(set(fake.card_comments(held["id"])))
    assert len(comments_with(fake, held["id"], "temporary error")) == 1
    assert not comments_with(fake, held["id"], "without telling kankan")
    state = state_of(project, launcher)
    assert state.cause(held["id"], project.cfg.labels["error"]) == "overload" and state.stopped is None
    assert launcher.state == "working"


def test_the_quoted_error_is_cut_and_has_no_backticks(project, fake, launcher, held):
    """F§7 test 11 (T§7): at most 300 characters, backticks replaced."""
    launcher.tmux.width = 500
    error = "unexpected status 503 Service Unavailable: `x`" + " y" * 200
    launcher.overload.attempts = 6
    fail_turn(launcher, error)
    pass_time(launcher, 30)
    quoted = ("■ " + error).replace("`", "'")[:300]
    assert len(comments_with(fake, held["id"], f"resume it: `{quoted}`. Type `resume`")) == 1


@pytest.mark.parametrize("how", ["working", "restart", "signal"])
def test_the_error_label_goes_once_the_agent_works_again(project, fake, launcher, held, restart, how):
    """F§7 test 11: `resume` typed by hand makes the agent go on and `Error` goes after 10 s of work, also after a
    restart and with any signal."""
    give_up(launcher)
    assert has_error(project, fake, held)
    if how == "signal":
        instancestate.write_signal(project.paths, launcher.instance, launcher.task["id"], "waiting")
        launcher.tmux.finish()
        run_steps(launcher, 4)
        assert launcher.state == "waiting_human"
    else:
        if how == "restart":
            launcher = restart(launcher)
        else:
            launcher.tmux.submit("resume")
        run_steps(launcher, 7)
        assert has_error(project, fake, held)
        run_steps(launcher, 12)
    assert not has_error(project, fake, held) and state_of(project, launcher).overload is None


def test_another_cause_of_error_stays(project, fake, launcher, held):
    """F§7 test 11 (T§7): only an `Error` of this recovery is removed."""
    fake.user_label(held["id"], project.cfg.labels["error"])
    fail_turn(launcher)
    launcher.tmux.submit("resume")
    run_steps(launcher, 30)
    assert has_error(project, fake, held)


def test_a_second_give_up_posts_its_own_comment(project, fake, launcher, held):
    """F§7 test 11 (T§7): after a short recovery the count is kept, so the next error gives up again at once."""
    give_up(launcher)
    launcher.tmux.submit("resume")
    run_steps(launcher, 20)
    assert not has_error(project, fake, held)
    pass_time(launcher, 60)
    fail_turn(launcher)
    pass_time(launcher, 30)
    assert has_error(project, fake, held) and launcher.tmux.inputs == TYPED
    assert len(comments_with(fake, held["id"], "temporary error")) == 2


@pytest.mark.parametrize("segments,attempts", [((11,), 0), ((6, 5), 0), ((5, 4), 1), ((3,), 1)])
def test_ten_minutes_of_work_count_the_attempts_anew(project, fake, launcher, held, segments, attempts):
    """F§7 test 11: the work since the last error adds up, across screens that are not working."""
    fail_turn(launcher)
    step_until(launcher, lambda: len(launcher.tmux.inputs) == 2)
    for minutes in segments:
        launcher.tmux.work()
        pass_time(launcher, minutes * 60)
        launcher.tmux.finish()
        pass_time(launcher, 20)
    launcher.tmux.work()
    run_steps(launcher, 2)
    fail_turn(launcher)
    assert launcher.overload.attempts == attempts and launcher.overload.active


@pytest.mark.parametrize("activity", [False, True], ids=["no-command", "a-command"])
def test_a_kankan_command_counts_the_attempts_anew(project, fake, launcher, held, activity):
    """F§7 test 11: a command the agent ran for its card after the `resume` restarts the count."""
    fail_turn(launcher)
    step_until(launcher, lambda: len(launcher.tmux.inputs) == 2)
    launcher.tmux.work()
    run_steps(launcher, 2)
    if activity:
        value = {"task_id": launcher.held_task["id"], "turn": None, "at": clock.now().timestamp() + 1}
        instancestate.update_state(project.paths, launcher.instance,
                                   lambda state: setattr(state, "task_activity", value))
    run_steps(launcher, 2)
    fail_turn(launcher)
    assert launcher.overload.attempts == (0 if activity else 1)


def test_a_command_and_a_new_error_between_two_polls_count_anew(project, fake, launcher, held):
    """F§7 test 11: the launcher sees neither the work nor the command alone, only the error that followed them."""
    fail_turn(launcher)
    step_until(launcher, lambda: launcher.tmux.inputs[-1:] == ["resume"])

    def answer(text):
        value = {"task_id": launcher.held_task["id"], "turn": None, "at": clock.now().timestamp() + 1}
        instancestate.update_state(project.paths, launcher.instance,
                                   lambda state: setattr(state, "task_activity", value))
        launcher.tmux.fail()
    launcher.tmux.answer = answer
    step_until(launcher, lambda: launcher.tmux.inputs[-1:] == ["Enter"], step=1)
    run_steps(launcher, 6)
    assert launcher.overload.active and launcher.overload.attempts == 0


def test_a_command_after_the_give_up_starts_new_attempts(project, fake, launcher, held):
    """F§7 test 11: the user continued the agent, which ran a command and met the error again between two polls."""
    give_up(launcher)
    run_steps(launcher, 2)
    value = {"task_id": launcher.held_task["id"], "turn": None, "at": clock.now().timestamp() + 1}
    instancestate.update_state(project.paths, launcher.instance, lambda state: setattr(state, "task_activity", value))
    run_steps(launcher, 1)
    assert launcher.overload.gave_up is None and launcher.overload.attempts == 0
    assert launcher.overload.next_at is not None and has_error(project, fake, held)


@pytest.mark.parametrize("gone_up", [False, True], ids=["waiting", "given-up"])
def test_a_full_run_asked_for_since_the_error_ends_the_record(project, fake, launcher, held, gone_up):
    """F§7 test 12 (T§7): the user continued the agent, which submitted a run and met the error again between two
    polls: the run's result continues it, not `resume`."""
    if gone_up:
        give_up(launcher)
    else:
        fail_turn(launcher)
    typed = list(launcher.tmux.inputs)
    ticket(project, launcher, "waiting", wait=3600)
    pass_time(launcher, 15 * 60)
    assert not launcher.overload.active and launcher.tmux.inputs == typed
    assert state_of(project, launcher).overload is None


@pytest.mark.parametrize("lost", [False, True], ids=["not-written", "answer-lost"])
def test_a_failed_board_call_is_retried_and_the_comment_posted_once(project, fake, launcher, held, monkeypatch, lost):
    """F§7 test 11 (T§7): the `Error` is retried every ``wait_poll_seconds`` with the same operation."""
    real, calls = labels.set_label, []

    def flaky(*args, **kwargs):
        if args[3] != "overload":
            return real(*args, **kwargs)
        calls.append(kwargs["op_id"])
        if len(calls) == 1:
            if lost:
                real(*args, **kwargs)
            raise KankanError(Status.TRELLO_ERROR, "Trello failed")
        return real(*args, **kwargs)
    monkeypatch.setattr(labels, "set_label", flaky)
    give_up(launcher)
    pass_time(launcher, 60)
    assert len(calls) == 2 and calls[0] == calls[1]
    assert has_error(project, fake, held) and len(comments_with(fake, held["id"], "temporary error")) == 1
    assert launcher.overload.reported


# ---------------------------------------------------------------- F§7 tests 12, 13 and 7

def test_an_error_quoted_in_the_summary_types_nothing(project, fake, launcher, held):
    """F§7 test 12: the quoted message stands in the middle of the reply."""
    launcher.tmux.finish("", "• The last run stopped with:", "  " + ERROR, "  Everything passes now.")
    run_steps(launcher, 3)
    assert state_of(project, launcher).overload is None
    pass_time(launcher, 15 * 60)
    assert launcher.tmux.inputs == []


@pytest.mark.parametrize("kind", ["waiting", "done", "released", "waitingtests"])
def test_nothing_is_resumed_after_a_signal(project, fake, launcher, held, kind):
    """F§7 test 12 (F§4 "Nothing to resume"): the agent had asked, reported or finished before the error."""
    if kind == "waitingtests":
        ticket(project, launcher, "waiting", wait=3600)
    instancestate.write_signal(project.paths, launcher.instance, launcher.task["id"], kind)
    launcher.tmux.fail()
    pass_time(launcher, 15 * 60)
    assert launcher.tmux.inputs == [] and state_of(project, launcher).overload is None


def test_claude_code_gets_nothing_typed(project, fake):
    """F§7 test 13: a Claude Code agent stopped by an overload error is left to the reminder."""
    launcher = make_launcher(project, "impl-claude-1", harness="claude", agent_type=CLAUDE, tmux=FakeTmux("claude"))
    try:
        hold_card(project, fake, launcher, CLAUDE)
        launcher.tmux.on_paste = None
        launcher.tmux.show(ERROR + "\n" + "─" * 40 + "\n❯ \n" + "─" * 40 + "\n  ? for shortcuts\n")
        run_steps(launcher, 90, 10)
        assert "resume" not in launcher.tmux.pastes and not launcher.tmux.sent_keys()
        assert launcher.overload.error is None and state_of(project, launcher).overload is None
    finally:
        release(project, launcher)


@pytest.mark.parametrize("outage", [False, True], ids=["board", "outage"])
@pytest.mark.parametrize("phase", ["waiting", "gave-up"])
def test_a_graceful_stop_ends_at_once(project, fake, launcher, held, monkeypatch, phase, outage):
    """F§7 test 7: a graceful stop ends the instance at once with its card, also during a board outage."""
    if phase == "gave-up":
        give_up(launcher)
    else:
        fail_turn(launcher)
    inputs = list(launcher.tmux.inputs)
    if outage:
        take_board_down(project, launcher, monkeypatch)
    request_stop(project, launcher)
    assert run_steps(launcher, 2)
    assert launcher.tmux.inputs == inputs and holder(project, held) == launcher.instance
    assert state_of(project, launcher).task["card"] == held["id"]


def test_a_graceful_stop_waits_once_the_agent_went_on(project, fake, launcher, held):
    """F§7 test 7: the error is no longer the last thing shown, so the stop lets the turn finish."""
    fail_turn(launcher)
    launcher.tmux.submit("resume")
    run_steps(launcher, 3)
    request_stop(project, launcher)
    assert not run_steps(launcher, 5)


# ---------------------------------------------------------------- when no record opens (T§7)

def _no_obstacle(project, launcher):
    pass


def _write(project, launcher):
    launcher.writes = [Write("prompt", PROMPT)]


def _awaiting(project, launcher):
    launcher.awaiting = launcher_mod.AwaitingWrite("prompt", clock.monotonic(), clock.now().timestamp())


def _delivery(project, launcher):
    launcher.delivery = {"failed": False}


def _signal(project, launcher):
    instancestate.write_signal(project.paths, launcher.instance, launcher.task["id"], "continue")


def _run_open(project, launcher):
    ticket(project, launcher, "waiting")


def _run_untold(project, launcher):
    finish_run(ticket(project, launcher, "running"))


def _run_told(project, launcher):
    finish_run(ticket(project, launcher, "running"), notified=True)


@pytest.mark.parametrize("obstacle,opens", [
    (_no_obstacle, True), (_write, False), (_awaiting, False), (_delivery, False), (_signal, False),
    (_run_open, False), (_run_untold, False), (_run_told, True),
])
def test_what_keeps_a_record_from_opening(project, fake, launcher, held, obstacle, opens):
    """F§7 test 10 (T§7): not with an unconfirmed input, an unread signal, or a full test run open or untold."""
    launcher.tmux.fail()
    obstacle(project, launcher)
    overload_resume.observe(launcher, launcher.screen())
    assert launcher.overload.active is opens and (state_of(project, launcher).overload is not None) is opens


@pytest.mark.parametrize("first", [False, True], ids=["limit", "error-then-limit"])
def test_a_usage_limit_prevails(project, fake, launcher, held, first):
    """F§7 test 13 (F§4): a usage limit closes the error's record and is recovered by its own rules."""
    if first:
        fail_turn(launcher)
        assert launcher.overload.active
    launcher.tmux.exhaust("7:04 PM")
    run_steps(launcher, 8)
    assert launcher.state == "limited" and launcher.overload.error is None
    assert state_of(project, launcher).overload is None
    pass_time(launcher, 15 * 60)
    assert launcher.tmux.inputs == []


# ---------------------------------------------------------------- failed and unneeded inputs (T§7)

def test_a_resume_left_in_the_input_line_counts_as_an_attempt(project, fake, launcher, held):
    """F§7 test 11: the submit key had no effect: a failed attempt after ``confirm_seconds``, then `draft`."""
    launcher.tmux.outcomes = ["sent", "failed"]
    fail_turn(launcher)
    step_until(launcher, lambda: launcher.overload.typing.phase == "submit", step=1, limit=700)
    submitted = clock.monotonic()
    step_until(launcher, lambda: launcher.overload.typing.phase != "submit", step=1, limit=200)
    assert clock.monotonic() - submitted >= launcher.confirm_seconds()
    assert launcher.overload.attempts == 1 and launcher.overload.active
    assert launcher.overload.next_at - clock.now() > timedelta(minutes=9)
    pass_time(launcher, 15 * 60)
    assert launcher.tmux.inputs == ["resume"] and launcher.tmux.draft == "resume"
    assert shown(project, launcher)[0]["overload_recovery"]["reason"] == "draft"
    assert_undisturbed(project, fake, launcher, held)


def test_an_uncertain_paste_counts_as_an_attempt(project, fake, launcher, held):
    """F§7 test 11 (F§4): nothing arrived: the attempt counts and the next one is due 10 minutes later."""
    launcher.tmux.outcomes = ["failed"]
    fail_turn(launcher)
    step_until(launcher, lambda: launcher.overload.attempts == 1)
    assert launcher.tmux.inputs == [] and launcher.overload.next_at - clock.now() > timedelta(minutes=9)
    pass_time(launcher, 9 * 60)
    assert launcher.tmux.inputs == []
    step_until(launcher, lambda: len(launcher.tmux.inputs) == 2)
    assert launcher.tmux.inputs == TYPED and launcher.overload.attempts == 2


def test_old_activity_does_not_reset_an_uncertain_first_attempt(project, fake, launcher, held):
    """F§7 test 11: a command before an uncertain first paste cannot reset its attempt."""
    value = {"task_id": launcher.held_task["id"], "turn": None, "at": clock.now().timestamp()}
    instancestate.update_state(project.paths, launcher.instance, lambda state: setattr(state, "task_activity", value))
    launcher.tmux.outcomes = ["failed"]
    fail_turn(launcher)
    step_until(launcher, lambda: launcher.overload.attempts == 1)
    assert launcher.tmux.inputs == [] and value["at"] < launcher.overload.submitted_at
    launcher.tmux.work()
    run_steps(launcher, 2)
    fail_turn(launcher)
    assert launcher.overload.attempts == 1


@pytest.mark.parametrize("finished", [False, True], ids=["still-working", "done"])
def test_a_resume_typed_by_the_user_types_nothing(project, fake, launcher, held, finished):
    """F§7 test 11 (F§4): the agent went on by itself before the 10 minutes passed."""
    fail_turn(launcher)
    pass_time(launcher, 60)
    launcher.tmux.submit("resume")
    run_steps(launcher, 2)
    if finished:
        launcher.tmux.finish("• All done.")
    pass_time(launcher, 15 * 60)
    assert launcher.tmux.inputs == [] and state_of(project, launcher).overload is None


# ---------------------------------------------------------------- the record goes with its task and process (T§7)

@pytest.mark.parametrize("how", ["task-end", "reassigned", "new-agent"])
def test_the_record_is_cleared(project, fake, launcher, held, monkeypatch, how):
    """F§7 test 11: a task that ends, a reassigned card and a new agent process forget the error and the count."""
    fail_turn(launcher)
    launcher.overload.attempts = 3
    assert state_of(project, launcher).overload is not None
    if how == "task-end":
        launcher.end_task(clear_prefix=True)
    elif how == "reassigned":
        launcher.drop_reassigned_task()
    else:
        monkeypatch.setattr(launcher, "agent_command", lambda: [sys.executable, "-c", "pass"])
        launcher.spawn_agent()
        launcher.agent.wait()
    assert launcher.overload == overload_resume.Overload() and state_of(project, launcher).overload is None


@pytest.mark.parametrize("undo", [False, True])
def test_hold_after_retry_paste_submits_retry(project, fake, launcher, held, undo):
    fail_turn(launcher)
    step_until(launcher, lambda: launcher.overload.typing.phase == "paste", step=1, limit=700)
    fake.user_label(held["id"], project.cfg.labels["hold"])
    launcher.next_board_check = 0.0
    if undo:
        launcher.board_check()
        fake.user_label(held["id"], project.cfg.labels["hold"], add=False)
        launcher.next_board_check = 0.0
    step_until(launcher, lambda: launcher.overload.typing.phase == "submit", step=1)
    assert launcher.tmux.inputs == TYPED
    if not undo:
        launcher.tmux.finish("• Continuing.")
        step_until(launcher, lambda: launcher.state == "suspending", step=1)
        assert state_of(project, launcher).task["suspend_cause"] == "hold"
    else:
        assert not launcher.suspend_pending()


def test_retry_does_not_paste_if_error_clears_during_board_check(project, fake, launcher, held, monkeypatch):
    fail_turn(launcher)
    original = resume_input.allowed
    checked = []

    def cleared(*args, **kwargs):
        result = original(*args, **kwargs)
        checked.append(result)
        launcher.tmux.finish("", "• Completed.")
        return result

    monkeypatch.setattr(resume_input, "allowed", cleared)
    pass_time(launcher, 11 * 60, step=1)
    assert checked == [True]
    assert launcher.tmux.inputs == []
