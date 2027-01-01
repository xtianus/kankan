"""Usage limits (agents technical §5.8; AF§12 test 11), harness prompts (agents T§9; AF§12 test 13), inactivity
(agents T§5.10) and Codex's prompts (AF§12 tests 15, 21, 22), in-process with a fake tmux and virtual time."""
import dataclasses
import json
import math
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from kankan.errors import KankanError, Status
from kankan.refstore import card_ref
from kankan import agentcmds, boardsettings, checklists, clock, dispatcher, instancestate, labels, limit_reassign, login
from kankan.cards import Record
from kankan.config import save_config
from tests.helpers import bind_project, enable_agy
from tests.launcher_fakes import make_launcher, release, run_steps
from tests.test_approval_wait import forward as forward_comment, holding
from tests.test_suitewait import finish as finish_run, ticket

CLAUDE = "claude-opus55-medium"
CODEX = "codex-gpt61sol-high"


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch, virtual_time):
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=False, ready_settle_seconds=2,
                              wait_poll_seconds=5, poll_seconds=5, idle_ready_minutes=1, harness_ready_seconds=3,
                              trello_timeout=2)
    project.cfg.agents = {"phases": {phase: [{"type": CLAUDE, "max": 3}]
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


def working(project, fake, launcher, title="Task", holder_type=CLAUDE):
    card = fake.add_card(project.cfg.lists["impl"], title)
    record = Record(card=card["id"], short=card["shortLink"], stage="impl", holder=launcher.instance,
                    holder_type=holder_type, assignment=card["id"][-16:].rjust(16, "0"), held="assigned")
    project.refs.create(card_ref(card["id"]), project.refs.write_blob(record.to_dict()))
    launcher.tmux.on_paste = lambda text: launcher.tmux.show("working") \
        if text.startswith("Run the current kankan task") else None
    launcher.fresh_agent = True
    run_steps(launcher, 4)
    assert launcher.state == "working"
    return card


def record_of(project, card_id):
    value = project.refs.read(card_ref(card_id))
    return None if value is None else Record.from_blob(value.meta)


def label_names(fake, card_id):
    return [fake.state["labels"][l]["name"] for l in fake.state["cards"][card_id]["idLabels"]
            if l in fake.state["labels"]]


@pytest.mark.slow
def test_limit_sets_resume_label_and_stale_limit_ignored(project, fake, launchers, virtual_time, monkeypatch):
    """A limit screen: ``limited`` (stalled) and `Resume <time>`; a prompt line then the ready screen below the
    message end the limit, remove the label and restore the state; kankan writes nothing because a limit ended. No
    new instance of the harness starts while one is limited. A stop pending 30 minutes posts one
    `stoplimit-<task>` comment, nothing before 30 minutes and no second one."""
    launcher = launchers()
    card = working(project, fake, launcher)
    pastes = len(launcher.tmux.pastes)
    launcher.tmux.show("limit")
    run_steps(launcher, 2)
    assert launcher.state == "limited"
    assert instancestate.load_state(project.paths, launcher.instance).state == "stalled"
    assert [name for name in label_names(fake, card["id"]) if name.startswith("Resume ")]
    # no new instance of the harness while it is limited
    queued = fake.add_card(project.cfg.lists["impl"], "Queued")
    started = []
    dispatcher.cycle(project, start=lambda project, name: started.append(name) or True)
    assert started == [] and project.refs.read(card_ref(queued["id"])) is None
    # the stale-limit rule: a submitted prompt line and the ready screen below the message
    launcher.tmux.show("  ⎿  You've hit your session limit · resets 11pm\n❯ go on\n✶ Working… (3s · esc to interrupt)")
    run_steps(launcher, 2)
    assert launcher.state == "working"
    assert not [name for name in label_names(fake, card["id"]) if name.startswith("Resume ")]
    assert len(launcher.tmux.pastes) == pastes
    # a stop pending 30 minutes while limited: one comment with the command that stops it now
    # the real clock is frozen, in whole seconds, so that only the sleeps pass time and 1,800 s is exact
    start = math.ceil(clock.monotonic())
    virtual_time[0] = math.ceil(virtual_time[0])
    base = start - virtual_time[0]
    monkeypatch.setattr(clock, "monotonic", lambda: base + virtual_time[0])
    launcher.tmux.show("limit")
    instancestate.update_state(project.paths, launcher.instance, lambda state: setattr(state, "stop_requested", True))

    def stops():
        return [c for c in fake.card_comments(card["id"]) if "kankan instance recover impl-claude-1 --kill" in c]

    assert run_steps(launcher, 6, seconds=290) is False  # steps at 0 to 1,450 s
    assert launcher.limit_stop_since == start
    assert run_steps(launcher, 1, seconds=59) is False  # the step at 1,740 s
    assert stops() == []
    assert run_steps(launcher, 1, seconds=1) is False  # the step at 1,799 s
    assert stops() == []
    assert clock.monotonic() - start == 1800
    assert run_steps(launcher, 1, seconds=290) is False  # the step at 1,800 s
    assert len(stops()) == 1 and "stop request pending for 30 minutes" in stops()[0]
    assert run_steps(launcher, 3, seconds=290) is False
    assert len(stops()) == 1 and "stop request pending for 30 minutes" in stops()[0]


@pytest.fixture
def utc_timezone(monkeypatch):
    with monkeypatch.context() as timezone_patch:
        timezone_patch.setenv("TZ", "UTC")
        time.tzset()
        yield
    time.tzset()


def test_agy_quota_notice_stalls_beyond_inactivity_and_recovers(
        project, fake, launchers, monkeypatch, agent_path, utc_timezone):
    enable_agy(agent_path)
    agent_type = "agy-geminihelium-high"
    project.cfg.agents = {"phases": {phase: [{"type": agent_type, "max": 3}, {"type": CODEX, "max": 3}]
                                     for phase in ("analysis", "impl", "review", "integration")}}
    save_config(project.paths, project.cfg)
    fixed_now = datetime(2026, 12, 31, 1, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "now", lambda: fixed_now)
    launcher = launchers("impl-agy-1", harness="agy", agent_type=agent_type)
    card = working(project, fake, launcher, holder_type=agent_type)
    screen = (Path(__file__).parent / "fixtures/screens/limit__agy_quota_limit.txt").read_text()

    def offers():
        return [(checklist["name"], item["state"])
                for checklist in fake.state["checklists"].values() if checklist["idCard"] == card["id"]
                for item in checklist["checkItems"] if item["name"] == limit_reassign.ITEM]

    pastes = list(launcher.tmux.paste_calls)
    keys = list(launcher.tmux.keys)
    raw_keys = launcher.tmux.sent_keys()
    launcher.tmux.show(screen)
    run_steps(launcher, 8)
    limit_reassign.converge(project)
    clock.sleep((launcher.setting("idle_ready_minutes") + 1) * 60)
    run_steps(launcher, 8)
    limit_reassign.converge(project)
    assert launcher.state == "limited"
    assert instancestate.load_state(project.paths, launcher.instance).state == "stalled"
    assert record_of(project, card["id"]).holder == launcher.instance
    reset = datetime(2026, 12, 31, 3, 16, tzinfo=timezone.utc)
    assert [name for name in label_names(fake, card["id"]) if name.startswith("Resume ")] == [
        labels.resume_label_name(reset)]
    assert offers() == [(checklists.USER_COMMANDS, "incomplete")]
    assert "Error" not in label_names(fake, card["id"])
    assert not [comment for comment in fake.card_comments(card["id"])
                if "agent stopped without a signal" in comment]

    assert launcher.tmux.paste_calls == pastes
    assert launcher.tmux.keys == keys
    assert launcher.tmux.sent_keys() == raw_keys

    # a bare echo of `resume` shows no progress: the stall, its label and the offer stay (agy-quota-resume F§2)
    position = screen.index("─" * 10)
    launcher.tmux.show(screen[:position] + "> resume\n" + screen[position:])
    for _ in range(12):
        run_steps(launcher, 1)
        limit_reassign.converge(project)
    assert launcher.state == "limited"
    assert [name for name in label_names(fake, card["id"]) if name.startswith("Resume ")] == [
        labels.resume_label_name(reset)]
    assert offers() == [(checklists.USER_COMMANDS, "incomplete")]
    assert launcher.tmux.paste_calls == pastes
    assert launcher.tmux.sent_keys() == raw_keys

    # the user's own `resume` with the agent working on it ends the stall
    launcher.tmux.show((Path(__file__).parent / "fixtures/screens/working__agy_quota_resume_echo.txt").read_text())
    for _ in range(12):
        run_steps(launcher, 1)
        limit_reassign.converge(project)
    assert launcher.state == "working"
    assert instancestate.load_state(project.paths, launcher.instance).limit_recovery is None
    assert record_of(project, card["id"]).holder == launcher.instance
    assert not [name for name in label_names(fake, card["id"]) if name.startswith("Resume ")]
    assert offers() == []
    assert "Error" not in label_names(fake, card["id"])


def test_hold_during_a_limit_is_queued_and_sent_on_resumption(project, fake, launchers):
    """Workflow F§12 "During a usage limit": `HOLD` set while the holder is limited sends nothing to the stalled
    agent and keeps the card held; once the limit ends, the suspension request is pasted once."""
    launcher = launchers()
    card = working(project, fake, launcher)
    pastes = len(launcher.tmux.pastes)
    launcher.tmux.show("limit")
    run_steps(launcher, 2)
    assert launcher.state == "limited"
    fake.user_label(card["id"], project.cfg.labels["hold"])
    run_steps(launcher, 10)
    assert launcher.state == "limited" and len(launcher.tmux.pastes) == pastes
    assert record_of(project, card["id"]).holder == launcher.instance
    launcher.tmux.show("ready")
    for _ in range(12):
        run_steps(launcher, 1)
        if launcher.state == "suspending":
            break
    assert launcher.state == "suspending"
    yields = [text for text in launcher.tmux.pastes[pastes:] if "kankan yield" in text]
    assert yields == ["kankan: commit your work in progress and run `kankan yield`; the card was put on HOLD."]
    assert fake.state["cards"][card["id"]]["idList"] == project.cfg.lists["impl"]


def test_harness_prompt_becomes_question(project, fake, launchers):
    """AF§12 test 13: a harness prompt opens an episode (nothing written while it shows); the ready screen held for
    ``harness_ready_seconds`` without a signal makes it a question: `Answer needed`, the comment with the excerpt and
    the cache note, ``waitinguser``. A signal arriving in time ends the episode without a question."""
    launcher = launchers()
    card = working(project, fake, launcher)
    launcher.tmux.show("harness")
    run_steps(launcher, 2)
    launcher.tmux.show("blocked")
    run_steps(launcher, 5)
    assert launcher.state == "waiting_human"
    assert "Answer needed" in label_names(fake, card["id"])
    asked = [c for c in fake.card_comments(card["id"]) if "blocked an operation that it asks to confirm" in c]
    assert len(asked) == 1 and "Claude Code" in asked[0] and "Prompt cache" in asked[0]

    other = launchers("impl-claude-2")
    second = working(project, fake, other, title="Second")
    other.tmux.show("harness")
    run_steps(other, 2)
    other.tmux.show("ready")
    run_steps(other, 1)
    instancestate.write_signal(project.paths, other.instance, other.task["id"], "continue")
    run_steps(other, 6)
    assert other.state == "working" and "Answer needed" not in label_names(fake, second["id"])


def test_inactivity_timer_suspending_3x_and_logged_out_excluded(project, fake, launchers, monkeypatch):
    """Agents T§5.10: a ready screen without a signal for ``idle_ready_minutes`` sets `Error` (cause
    ``inactivity``) once; while suspending the time is three times as long; time logged out does not count."""
    launcher = launchers()
    card = working(project, fake, launcher)
    launcher.tmux.show("ready")
    run_steps(launcher, 1, seconds=49)  # two steps, at 0 and 49 s: little real time adds to the virtual time
    run_steps(launcher, 1)
    assert "Error" not in label_names(fake, card["id"])
    run_steps(launcher, 75)
    assert "Error" in label_names(fake, card["id"])
    [stopped] = [c for c in fake.card_comments(card["id"]) if "agent stopped without a signal" in c]
    assert stopped.count("@boardowner") == 1

    slow = launchers("impl-claude-2")
    held = working(project, fake, slow, title="Held")
    fake.user_label(held["id"], project.cfg.labels["hold"])
    slow.tmux.show("ready")
    run_steps(slow, 10)
    assert slow.state == "suspending"
    run_steps(slow, 1, seconds=119)
    run_steps(slow, 1)
    assert "Error" not in label_names(fake, held["id"])
    run_steps(slow, 200)
    assert "Error" in label_names(fake, held["id"])

    out = launchers("impl-claude-3")
    third = working(project, fake, out, title="Third")
    # the login check confirms the logged-out screen (`false` exits 1: logged out)
    out.adapter = dataclasses.replace(out.adapter, login_check_confirms=True, login_check=["false"],
                                      login_restart=False)
    out.tmux.show("ready")
    run_steps(out, 40)
    out.tmux.show("logged_out")
    for _ in range(20):
        run_steps(out, 1)
        if out.state == "logged_out":
            break
        import time
        time.sleep(0.05)
    assert out.state == "logged_out"
    run_steps(out, 100)
    assert "Error" not in label_names(fake, third["id"])
    login.recover(project, "claude", "test", force=True)
    out.tmux.show("ready")
    run_steps(out, 2)
    assert out.state == "working" and out.tmux.pastes[-1].startswith("Run the current kankan task")
    out.tmux.show("ready")
    run_steps(out, 40)
    assert "Error" not in label_names(fake, third["id"])


def test_codex_prompt_only_when_ready_and_new_ignored_still_prompts(project, fake, launchers):
    """AF§12 test 21 (and the "only once ready" part of test 15): `/new` then the prompt, each only on a ready screen
    (never on the splash or while working); the location dialog after `/new` is answered and the prompt follows; a
    `/new` Codex ignores (it stays ready) still gets the prompt. Tests 15 and 22 proper follow."""
    project.cfg.agents = {"phases": {phase: [{"type": CODEX, "max": 2}]
                                     for phase in ("analysis", "impl", "review", "integration")}}
    save_config(project.paths, project.cfg)
    codex = launchers("impl-codex-1", harness="codex", agent_type=CODEX)
    codex.adapter = dataclasses.replace(codex.adapter, status=None)
    codex.tmux.show("splash")
    card = fake.add_card(project.cfg.lists["impl"], "Codex task")
    record = Record(card=card["id"], short=card["shortLink"], stage="impl", holder=codex.instance,
                    holder_type=CODEX, assignment="c" * 16, held="assigned")
    project.refs.create(card_ref(card["id"]), project.refs.write_blob(record.to_dict()))

    def react(text):
        if text == "/new":
            codex.tmux.show("new")
        elif text.startswith("Run the current kankan task"):
            codex.tmux.show("working")
    codex.tmux.on_paste = react
    run_steps(codex, 4)
    assert codex.tmux.pastes == []  # the splash is not ready
    codex.tmux.show("ready")
    run_steps(codex, 2)
    assert codex.tmux.pastes == ["/new"]
    run_steps(codex, 1)
    assert codex.tmux.keys == [["Enter"]]
    codex.tmux.show("ready")
    run_steps(codex, 3)
    assert codex.tmux.pastes == ["/new", "Run the current kankan task (kankan-implementation skill)."]
    assert codex.state == "working"

    ignored = launchers("impl-codex-2", harness="codex", agent_type=CODEX)
    ignored.adapter = dataclasses.replace(ignored.adapter, status=None)
    other = fake.add_card(project.cfg.lists["impl"], "Ignored /new")
    record = Record(card=other["id"], short=other["shortLink"], stage="impl", holder=ignored.instance,
                    holder_type=CODEX, assignment="d" * 16, held="assigned")
    project.refs.create(card_ref(other["id"]), project.refs.write_blob(record.to_dict()))
    ignored.tmux.on_paste = lambda text: ignored.tmux.show("working") if text.startswith("Run") else None
    run_steps(ignored, 6)
    assert ignored.tmux.pastes == ["/new", "Run the current kankan task (kankan-implementation skill)."]


def starting(launcher):
    """The launcher just after it started its agent (a stand-in process): ``starting``, first write not settled."""
    from types import SimpleNamespace
    launcher.agent = SimpleNamespace(poll=lambda: None, pid=0)
    launcher.fresh_agent = True
    launcher.settled = False
    launcher.set_state("starting")


def test_restarted_codex_gets_the_prompt_alone_once_ready(project, fake, launchers):
    """AF§12 test 15: a Codex instance restarted for a task it holds gets the task prompt only once its screen is
    ready, and without `/new` (a fresh conversation)."""
    codex = launchers("impl-codex-1", harness="codex", agent_type=CODEX, state=None)
    codex.adapter = dataclasses.replace(codex.adapter, status=None)
    card = fake.add_card(project.cfg.lists["impl"], "Restarted")
    record = Record(card=card["id"], short=card["shortLink"], stage="impl", holder=codex.instance, holder_type=CODEX,
                    assignment="e" * 16, held="active", session=codex.held_lease.session)
    project.refs.create(card_ref(card["id"]), project.refs.write_blob(record.to_dict()))
    codex.resume_held()
    starting(codex)
    assert codex.load().state == "working"
    codex.tmux.show("splash")
    codex.tmux.on_paste = lambda text: codex.tmux.show("working") if text.startswith("Run") else None
    run_steps(codex, 4)
    assert codex.tmux.pastes == []
    codex.tmux.show("ready")
    run_steps(codex, 6)
    assert codex.tmux.pastes == ["Run the current kankan task (kankan-implementation skill)."]
    assert codex.state == "working"


def test_codex_trust_window_answered_then_first_prompt(project, fake, launchers):
    """AF§12 test 22: a Codex instance started in a folder it is asked to trust answers the trust window (its worktree
    is under kankan's root) and gets its first prompt once Codex is ready, alone and once."""
    codex = launchers("impl-codex-1", harness="codex", agent_type=CODEX, state=None)
    codex.adapter = dataclasses.replace(codex.adapter, status=None)
    starting(codex)
    card = fake.add_card(project.cfg.lists["impl"], "Trusted")
    record = Record(card=card["id"], short=card["shortLink"], stage="impl", holder=codex.instance, holder_type=CODEX,
                    assignment="f" * 16, held="assigned")
    project.refs.create(card_ref(card["id"]), project.refs.write_blob(record.to_dict()))
    codex.tmux.show("trust")
    run_steps(codex, 3)
    assert len(codex.tmux.keys) == 1 and codex.tmux.pastes == []
    codex.tmux.show("ready")
    codex.tmux.on_paste = lambda text: codex.tmux.show("working") if text.startswith("Run") else None
    run_steps(codex, 8)
    assert codex.tmux.pastes == ["Run the current kankan task (kankan-implementation skill)."]
    assert len(codex.tmux.keys) == 1 and codex.state == "working"


def confirm(launcher, state, tries=40):
    """Steps until ``launcher.state`` is ``state``: the login check runs as a real process."""
    import time
    for _ in range(tries):
        run_steps(launcher, 1)
        if launcher.state == state:
            return True
        time.sleep(0.05)
    return False


def test_login_words_with_a_passing_check_are_no_logout(project, fake, launchers):
    """The port of v1's test of the same name (agents T§8, F§11 test 11): a logged-out screen that Claude's login
    check contradicts is no logout: the harness is not marked out, the instance keeps working and the other rules
    apply (here the screen is read again without the login words)."""
    launcher = launchers()
    card = working(project, fake, launcher)
    launcher.adapter = dataclasses.replace(launcher.adapter, login_check_confirms=True, login_check=["true"])
    launcher.tmux.show("logged_out")
    assert not confirm(launcher, "logged_out")
    assert login.out(project.paths) == [] and launcher.state == "working"
    events = [json.loads(line)["event"] for line in (project.paths.kankan_dir / "log.jsonl").read_text().splitlines()]
    assert "login_pattern_unconfirmed" in events
    assert record_of(project, card["id"]).holder == launcher.instance


def test_stop_while_logged_out_exits_at_once_keeping_the_card(project, fake, launchers):
    """The port of v1's stop during the pause (agents T§7.6, §8): a stop request to a ``logged_out`` instance ends
    its launcher at once; the card keeps its holder (``held=active``) and the instance state its task."""
    launcher = launchers()
    card = working(project, fake, launcher)
    launcher.adapter = dataclasses.replace(launcher.adapter, login_check_confirms=True, login_check=["false"],
                                           login_restart=False)
    launcher.tmux.show("logged_out")
    assert confirm(launcher, "logged_out")
    assert login.out(project.paths) == ["claude"]
    instancestate.update_state(project.paths, launcher.instance, lambda state: setattr(state, "stop_requested", True))
    assert run_steps(launcher, 1) is True
    record = record_of(project, card["id"])
    assert record.holder == launcher.instance and record.held == "active"
    assert instancestate.load_state(project.paths, launcher.instance).task["card"] == card["id"]


# ---------------------------------------------------------------------- stopped agents (agent-stops F§3-F§5)

from kankan import auditlog, launcher as launcher_mod, messages  # noqa: E402

SAVED = Path(__file__).parent / "fixtures" / "screens"
BACKGROUND = (SAVED / "ready__claude_background_shell.txt").read_text()  # ready, `· 1 shell` in the footer


def reminders(launcher):
    return launcher.tmux.pastes.count(messages.BACKGROUND_REMINDER)


def comments_with(fake, card_id, text):
    return [c for c in fake.card_comments(card_id) if text in c]


def background_error(launcher):
    return messages.NO_SIGNAL_BACKGROUND.format(session=launcher.session, instance=launcher.instance)


def on_reminder_due(launcher, action):
    """Run ``action`` once, when the reminder may be written (its ``can_write`` passed): just before the recheck."""
    original, fired = launcher.can_write, []

    def can_write(cls, queue=False):
        allowed = original(cls, queue)
        if allowed and not fired:
            fired.append(True)
            action()
        return allowed
    launcher.can_write = can_write
    return fired


def stop_pastes(launcher):
    return [text for text in launcher.tmux.pastes if text.startswith("kankan: you stopped")]


def advance(launcher, seconds):
    run_steps(launcher, 1, seconds=seconds)
    run_steps(launcher, 1)


def ten_minutes(launcher):
    """The default inactivity time, so that the reminder (2 minutes) and `Error` (10 minutes) are apart."""
    setting = launcher.setting
    launcher.setting = lambda key: 10 if key == "idle_ready_minutes" else setting(key)


def takes_messages(launcher):
    """The agent works on every message of kankan except the reminder, which it ignores."""
    launcher.tmux.on_paste = lambda text: None if text.startswith("kankan: you stopped") \
        else launcher.tmux.show("working")


def stop_comments(fake, card):
    return comments_with(fake, card["id"], "agent stopped without a signal")


@pytest.fixture
def virtual_wall(virtual_time, monkeypatch):
    """The launcher's wall clock follows virtual time, so that terminal use "a minute before the stop" can be told."""
    monkeypatch.setattr(launcher_mod, "_wall", lambda: time.time() + virtual_time[0])


def test_agent_resuming_by_itself_gets_nothing(project, fake, launchers):
    """F§5 test 6: the background work ends and the agent takes a turn before the inactivity time."""
    launcher = launchers()
    card = working(project, fake, launcher)
    launcher.tmux.show(BACKGROUND)
    run_steps(launcher, 1, seconds=39)  # two steps, 39 s apart: little real time adds to the virtual time
    run_steps(launcher, 1)
    launcher.tmux.show("working")
    run_steps(launcher, 5)
    launcher.tmux.show(BACKGROUND)
    run_steps(launcher, 1, seconds=39)
    run_steps(launcher, 1)
    assert reminders(launcher) == 0 and "Error" not in label_names(fake, card["id"])


def test_agent_stops_6_clean_completion_after_the_reminder(project, fake, launchers):
    """F§8-6: a reminded agent that finishes leaves nothing on the card about the stop."""
    launcher = launchers()
    card = working(project, fake, launcher)
    ten_minutes(launcher)
    launcher.tmux.show("ready")
    advance(launcher, 125)
    assert len(stop_pastes(launcher)) == 1
    comments = fake.card_comments(card["id"])
    launcher.tmux.show("working")
    run_steps(launcher, 2)
    instancestate.write_signal(project.paths, launcher.instance, launcher.task["id"], "done")
    launcher.tmux.show("ready")
    run_steps(launcher, 3)
    advance(launcher, 900)
    assert len(stop_pastes(launcher)) == 1 and "Error" not in label_names(fake, card["id"])
    assert fake.card_comments(card["id"]) == comments


def test_agent_stops_7_ignored_reminder_error_ten_minutes_later(project, fake, launchers):
    """F§8-7: by default the reminder comes after 2 minutes and `Error` 10 minutes after it, naming the session."""
    launcher = launchers()
    card = working(project, fake, launcher)
    ten_minutes(launcher)
    launcher.tmux.show("ready")
    advance(launcher, 110)
    assert not stop_pastes(launcher)
    advance(launcher, 15)
    assert len(stop_pastes(launcher)) == 1 and "Error" not in label_names(fake, card["id"])
    advance(launcher, 590)
    assert "Error" not in label_names(fake, card["id"])
    advance(launcher, 15)
    assert "Error" in label_names(fake, card["id"])
    assert comments_with(fake, card["id"], messages.NO_SIGNAL_REMINDED.format(session=launcher.session))
    assert len(stop_pastes(launcher)) == 1


def test_agent_stops_16_one_minute_inactivity_time(project, fake, launchers):
    """F§8-16: with an inactivity time of 1 minute, the reminder comes after it and `Error` one minute later."""
    launcher = launchers()
    card = working(project, fake, launcher)
    launcher.tmux.show("ready")
    advance(launcher, 50)
    assert not stop_pastes(launcher)
    advance(launcher, 15)
    [text] = stop_pastes(launcher)
    assert text == messages.STOP_REMINDER.format(way_out=messages.way_out("impl", "task"))
    assert any(e.get("event") == "stop_reminder" and e.get("text") == text for e in auditlog.read(project.paths))
    advance(launcher, 45)
    assert "Error" not in label_names(fake, card["id"])
    advance(launcher, 20)
    assert len(stop_pastes(launcher)) == 1
    assert comments_with(fake, card["id"], messages.NO_SIGNAL_REMINDED.format(session=launcher.session))


def test_agent_stops_8_work_after_the_reminder_times_error_from_the_new_stop(project, fake, launchers):
    """F§8-8: after half an hour of work, no second reminder and `Error` 10 minutes after the new stop."""
    launcher = launchers()
    card = working(project, fake, launcher)
    ten_minutes(launcher)
    launcher.tmux.show("ready")
    advance(launcher, 125)
    launcher.tmux.show("working")
    run_steps(launcher, 1, seconds=1800)
    launcher.tmux.show("ready")
    advance(launcher, 590)
    assert "Error" not in label_names(fake, card["id"])
    advance(launcher, 15)
    assert len(stop_pastes(launcher)) == 1
    assert comments_with(fake, card["id"], messages.NO_SIGNAL_REMINDED.format(session=launcher.session))


def test_agent_stops_17_second_error_after_work_has_its_own_operation(project, fake, launchers, monkeypatch):
    """F§8-17: a stop after an `Error` is reported again, by a new comment with a distinct operation."""
    launcher = launchers()
    card = working(project, fake, launcher)
    actual, ops = labels.set_label, []

    def spy(*args, **kwargs):
        if "op_id" in kwargs and str(kwargs["op_id"]).startswith("inactive-"):
            ops.append(kwargs["op_id"])
        return actual(*args, **kwargs)
    monkeypatch.setattr(labels, "set_label", spy)
    launcher.tmux.show("ready")
    advance(launcher, 61)
    advance(launcher, 61)
    assert len(stop_comments(fake, card)) == 1
    launcher.tmux.show("working")
    run_steps(launcher, 2)
    launcher.tmux.show("ready")
    advance(launcher, 61)
    assert len(stop_pastes(launcher)) == 1
    assert len(stop_comments(fake, card)) == 2 and len(ops) == 2 and ops[0] != ops[1]


def test_agent_stops_9_reply_to_a_question_rearms_the_reminder(project, fake, launchers):
    """F§8-9: reminded, asks, gets the forwarded answer, stops again: a new reminder."""
    launcher = launchers()
    card = working(project, fake, launcher)
    launcher.tmux.show("ready")
    advance(launcher, 61)
    assert len(stop_pastes(launcher)) == 1
    launcher.tmux.show("working")
    run_steps(launcher, 2)
    instancestate.write_signal(project.paths, launcher.instance, launcher.task["id"], "waiting")
    run_steps(launcher, 1)
    launcher.tmux.show("ready")
    run_steps(launcher, 2)
    assert launcher.state == "waiting_human"
    fake.user_comment(card["id"], "Go on.")
    takes_messages(launcher)
    for _ in range(30):
        run_steps(launcher, 1)
        if launcher.state == "working":
            break
    assert launcher.state == "working" and "Go on." in launcher.tmux.pastes[-1]
    run_steps(launcher, 2)
    launcher.tmux.show("ready")
    advance(launcher, 61)
    assert len(stop_pastes(launcher)) == 2


def test_agent_stops_9_restarted_agent_can_be_reminded_again(project, fake, launchers):
    """F§8-9: a launcher restarted on its card gives the agent the task again, which allows a new reminder."""
    first = launchers()
    card = working(project, fake, first)
    first.tmux.show("ready")
    advance(first, 61)
    assert len(stop_pastes(first)) == 1
    task = dict(first.task)
    release(project, first)
    restarted = launchers(state=None)
    record = record_of(project, card["id"])
    value = project.refs.read(card_ref(card["id"]))
    project.refs.update(card_ref(card["id"]), project.refs.write_blob(
        dataclasses.replace(record, session=restarted.held_lease.session).to_dict()), value.oid)
    restarted.resume_held()
    starting(restarted)
    restarted.tmux.on_paste = lambda text: restarted.tmux.show("working") if text.startswith("Run") else None
    run_steps(restarted, 6)
    assert restarted.state == "working" and restarted.task["id"] != task["id"]
    restarted.tmux.show("ready")
    advance(restarted, 61)
    assert len(stop_pastes(restarted)) == 1


def test_agent_stops_9_approval_tick_rearms_the_reminder(project, fake, launchers):
    """F§8-9: reminded at an approval step, waits again, gets the approval tick, stops again: a new reminder."""
    launcher, card = holding(project, fake, launchers, "approve_revised_plan")
    takes_messages(launcher)
    forward_comment(launcher, fake, card)
    draft = project.paths.worktree_root / launcher.instance / "draft.md"
    draft.write_text("changed\n")  # an edited file: no return to the wait, so the reminder is written
    launcher.tmux.show("ready")
    advance(launcher, 61)
    assert stop_pastes(launcher) == [messages.REMINDER_APPROVAL]
    draft.unlink()
    launcher.tmux.show("working")
    run_steps(launcher, 2)
    instancestate.write_signal(project.paths, launcher.instance, launcher.task["id"], "waiting")
    launcher.tmux.show("ready")
    run_steps(launcher, 2)
    assert launcher.state == "waiting_human"
    found = checklists.find(project.trello.card(card["id"]), checklists.USER_COMMANDS, "Revised plan accepted")
    fake.user_tick_check_item(card["id"], found.id)
    tick = messages.APPROVAL_TICKED.format(item="Revised plan accepted")
    for _ in range(30):
        run_steps(launcher, 1)
        if tick in launcher.tmux.pastes[-1]:
            break
    assert launcher.state == "working" and tick in launcher.tmux.pastes[-1]
    run_steps(launcher, 2)
    launcher.tmux.show("ready")
    advance(launcher, 61)
    assert len(stop_pastes(launcher)) == 2


def test_agent_stops_9_full_test_run_result_rearms_the_reminder(project, fake, launchers):
    """F§8-9: reminded, waits for a full test run, gets its result, stops again: a new reminder."""
    launcher = launchers()
    working(project, fake, launcher)
    takes_messages(launcher)
    launcher.tmux.show("ready")
    advance(launcher, 61)
    assert len(stop_pastes(launcher)) == 1
    launcher.tmux.show("working")
    run_steps(launcher, 2)
    directory = ticket(project, launcher, wait=10 ** 6)
    instancestate.write_signal(project.paths, launcher.instance, launcher.task["id"], "waitingtests")
    launcher.tmux.show("ready")
    run_steps(launcher, 3)
    assert launcher.state == "waiting_tests"
    pastes = len(launcher.tmux.pastes)
    finish_run(directory)
    for _ in range(30):
        run_steps(launcher, 1)
        if len(launcher.tmux.pastes) > pastes:
            break
    assert launcher.state == "working" and len(launcher.tmux.pastes) > pastes
    assert directory.name in launcher.tmux.pastes[-1]
    run_steps(launcher, 2)
    launcher.tmux.show("ready")
    advance(launcher, 61)
    assert len(stop_pastes(launcher)) == 2


def test_agent_stops_10_background_process(project, fake, launchers):
    """F§8-10: a shown process gets text B, and the `Error` comment names it."""
    launcher = launchers()
    card = working(project, fake, launcher)
    launcher.tmux.show(BACKGROUND)
    advance(launcher, 61)
    assert reminders(launcher) == 1 and not stop_pastes(launcher)
    advance(launcher, 60)
    assert comments_with(fake, card["id"], background_error(launcher))


@pytest.mark.parametrize("why", ["hold", "moved"])
def test_agent_stops_11_suspension_request_repeated_then_error(project, fake, launchers, why):
    """F§8-11: the request is repeated once with its real reason, and `Error` takes three inactivity times."""
    launcher = launchers()
    card = working(project, fake, launcher)
    if why == "hold":
        fake.user_label(card["id"], project.cfg.labels["hold"])
    else:
        fake.user_move(card["id"], project.cfg.lists["analysis"])
    launcher.tmux.show("ready")
    run_steps(launcher, 7)
    assert launcher.state == "suspending"
    request = messages.SUSPEND_REQUEST.format(reason=messages.SUSPEND_REASONS[why])
    advance(launcher, 61)
    assert launcher.tmux.pastes.count(request) == 2 and not stop_pastes(launcher)
    advance(launcher, 160)
    assert "Error" not in label_names(fake, card["id"])
    advance(launcher, 25)
    assert launcher.tmux.pastes.count(request) == 2 and "Error" in label_names(fake, card["id"])
    assert comments_with(fake, card["id"], messages.NO_SIGNAL_REMINDED.format(session=launcher.session))


def test_agent_stops_11_delivered_request_still_counts_once_working_again(project, fake, launchers):
    """F§8-11: after a question and its answer the state is `working`, but the request still rules the reminder and
    the threefold time."""
    launcher = launchers()
    card = working(project, fake, launcher)
    fake.user_label(card["id"], project.cfg.labels["hold"])
    launcher.tmux.show("ready")
    run_steps(launcher, 7)
    assert launcher.state == "suspending"
    fake.user_label(card["id"], project.cfg.labels["hold"], add=False)
    instancestate.write_signal(project.paths, launcher.instance, launcher.task["id"], "waiting")
    run_steps(launcher, 3)
    assert launcher.state == "waiting_human"
    fake.user_comment(card["id"], "Go on.")
    takes_messages(launcher)
    for _ in range(30):
        run_steps(launcher, 1)
        if launcher.state == "working":
            break
    assert launcher.state == "working" and launcher.load().task["suspend_cause"] == "hold"
    request = messages.SUSPEND_REQUEST.format(reason=messages.SUSPEND_REASONS["hold"])
    run_steps(launcher, 2)
    launcher.tmux.on_paste = None  # the repeated request is ignored
    launcher.tmux.show("ready")
    advance(launcher, 61)
    assert launcher.tmux.pastes.count(request) == 2 and not stop_pastes(launcher)
    advance(launcher, 160)
    assert "Error" not in label_names(fake, card["id"])
    advance(launcher, 25)
    assert "Error" in label_names(fake, card["id"])


def test_agent_stops_12_question_gets_reminder_no_error(project, fake, launchers):
    """F§8-12: a question agent gets the reminder and never `Error`."""
    launcher = launchers()
    card = working(project, fake, launcher)
    launcher.task["kind"] = "question"
    launcher.tmux.show("ready")
    advance(launcher, 61)
    advance(launcher, 90)
    assert len(stop_pastes(launcher)) == 1 and "kankan answer" in stop_pastes(launcher)[0]
    assert "`kankan handoff` when the card is to be implemented" in stop_pastes(launcher)[0]
    assert "Error" not in label_names(fake, card["id"])


def assert_no_reminder_then_error(fake, launcher, card):
    """With the default time: no reminder, and `Error` at 10 minutes without "also after a reminder"."""
    advance(launcher, 130)
    assert not stop_pastes(launcher) and "Error" not in label_names(fake, card["id"])
    advance(launcher, 480)
    assert not stop_pastes(launcher)
    assert comments_with(fake, card["id"], messages.NO_SIGNAL.format(session=launcher.session))


@pytest.mark.parametrize("when", ["attached_before", "typed_after"])
def test_agent_stops_13_user_at_the_terminal_around_the_stop(project, fake, launchers, virtual_wall, when):
    """F§8-13: opening the terminal just before the stop, or typing after it, suppresses the reminder."""
    launcher = launchers()
    card = working(project, fake, launcher)
    ten_minutes(launcher)
    if when == "attached_before":
        launcher.tmux.attached_at, launcher.tmux.attached = launcher_mod._wall() - 30, True
    launcher.tmux.show("ready")
    run_steps(launcher, 1)
    if when == "typed_after":
        launcher.tmux.activity = launcher_mod._wall()
    assert_no_reminder_then_error(fake, launcher, card)


def test_agent_stops_13_turn_typed_while_working(project, fake, launchers, virtual_wall):
    """F§8-13: a turn of several minutes that the user typed into is theirs, also long after the typing."""
    launcher = launchers()
    card = working(project, fake, launcher)
    ten_minutes(launcher)
    launcher.tmux.activity = launcher_mod._wall()
    run_steps(launcher, 1)
    run_steps(launcher, 1, seconds=300)
    launcher.tmux.show("ready")
    assert_no_reminder_then_error(fake, launcher, card)


def test_agent_stops_13_watching_a_stopped_agent_keeps_the_next_reminder(project, fake, launchers, virtual_wall):
    """F§3: the user looks at a stopped agent and detaches (`Ctrl-B d`), and it goes on by itself: its next stop is
    reminded, since nobody set it to work."""
    launcher = launchers()
    working(project, fake, launcher)
    ten_minutes(launcher)
    launcher.tmux.show("ready")
    run_steps(launcher, 2)
    launcher.tmux.attached_at, launcher.tmux.attached = launcher_mod._wall(), True
    run_steps(launcher, 1, seconds=20)
    launcher.tmux.attached, launcher.tmux.activity = False, launcher_mod._wall()  # the detach keys move the activity
    run_steps(launcher, 2)
    launcher.tmux.show("working")
    run_steps(launcher, 1, seconds=300)
    assert not launcher.terminal_turn
    launcher.tmux.show("ready")
    advance(launcher, 125)
    assert len(stop_pastes(launcher)) == 1


def test_agent_stops_13_attaching_and_detaching_alone_keeps_the_reminder(project, fake, launchers, virtual_wall):
    """F§3: watching a working agent (attach, ten minutes, `Ctrl-B d`) is not typing: a later stop is reminded."""
    launcher = launchers()
    working(project, fake, launcher)
    launcher.tmux.attached_at, launcher.tmux.attached = launcher_mod._wall(), True
    run_steps(launcher, 1, seconds=600)
    run_steps(launcher, 1)
    assert not launcher.terminal_turn
    launcher.tmux.attached, launcher.tmux.activity = False, launcher_mod._wall()  # the detach keys move the activity
    run_steps(launcher, 1, seconds=120)
    launcher.tmux.show("ready")
    advance(launcher, 61)
    assert len(stop_pastes(launcher)) == 1


def test_agent_stops_13_detach_seen_between_its_two_keys_keeps_the_reminder(project, fake, launchers, virtual_wall):
    """F§3: a step between the two keys of `Ctrl-B d` sees the client still attached: that is not typing either."""
    launcher = launchers()
    working(project, fake, launcher)
    ten_minutes(launcher)
    launcher.tmux.attached_at, launcher.tmux.attached = launcher_mod._wall(), True
    run_steps(launcher, 1)
    launcher.tmux.activity = launcher_mod._wall()  # Ctrl-B
    run_steps(launcher, 1)
    assert launcher.terminal_input_seen is not None and not launcher.terminal_turn
    launcher.tmux.attached, launcher.tmux.activity = False, launcher_mod._wall()  # d
    run_steps(launcher, 1, seconds=300)
    run_steps(launcher, 1)
    assert launcher.terminal_input_seen is None and not launcher.terminal_turn
    launcher.tmux.show("ready")
    advance(launcher, 125)
    assert len(stop_pastes(launcher)) == 1


@pytest.mark.parametrize("confirmation", ["stays", "types_on"])
def test_agent_stops_13_key_counts_once_the_user_stays_or_types_on(project, fake, launchers, virtual_wall, confirmation):
    """F§3: a key is a message once the user stays attached for five seconds, or presses another before leaving."""
    launcher = launchers()
    working(project, fake, launcher)
    ten_minutes(launcher)
    launcher.tmux.attached_at, launcher.tmux.attached = launcher_mod._wall(), True
    run_steps(launcher, 1)
    launcher.tmux.activity = launcher_mod._wall()
    run_steps(launcher, 1, seconds=6 if confirmation == "stays" else 1)
    assert launcher.terminal_input_seen is not None and not launcher.terminal_turn
    if confirmation == "types_on":
        launcher.tmux.activity = launcher_mod._wall()
    run_steps(launcher, 1)
    assert launcher.terminal_turn
    launcher.tmux.attached = False
    run_steps(launcher, 1, seconds=300)
    launcher.tmux.show("ready")
    advance(launcher, 125)
    assert not stop_pastes(launcher)


def test_agent_stops_13_replacement_client_drops_the_old_candidate(project, fake, launchers, virtual_wall):
    """T§2.3: a key of a client that left does not confirm the first key of the next client."""
    launcher = launchers()
    working(project, fake, launcher)
    ten_minutes(launcher)
    launcher.tmux.attached_at, launcher.tmux.attached = launcher_mod._wall(), True
    run_steps(launcher, 1)
    launcher.tmux.activity = launcher_mod._wall()
    run_steps(launcher, 1)
    candidate = launcher.terminal_input_seen
    assert candidate is not None and not launcher.terminal_turn
    # The first client left and another attached and typed between the two polls.
    launcher.tmux.attached_at = launcher_mod._wall()
    replacement_activity = launcher.tmux.attached_at + 1
    launcher.tmux.activity = replacement_activity
    run_steps(launcher, 1)
    assert launcher.terminal_input_seen is not None
    assert launcher.terminal_input_seen[0] == replacement_activity and not launcher.terminal_turn
    launcher.tmux.attached = False
    run_steps(launcher, 1, seconds=300)
    run_steps(launcher, 1)
    assert not launcher.terminal_turn
    launcher.tmux.show("ready")
    advance(launcher, 125)
    assert len(stop_pastes(launcher)) == 1


@pytest.mark.parametrize("wait", ["waiting", "waitingtests", "limit", "logged_out", "no_card"])
def test_agent_stops_14_no_reminder_while_waiting_or_unable(project, fake, launchers, wait):
    """F§8-14: waiting, limited, logged out or without a card: no reminder and no `Error`, however long."""
    launcher = launchers()
    if wait == "no_card":
        launcher.tmux.show("ready")
        advance(launcher, 900)
        assert launcher.tmux.pastes == []
        return
    card = working(project, fake, launcher)
    if wait in ("waiting", "waitingtests"):
        if wait == "waitingtests":
            ticket(project, launcher, wait=10 ** 6)
        instancestate.write_signal(project.paths, launcher.instance, launcher.task["id"], wait)
        launcher.tmux.show("ready")
        run_steps(launcher, 3)
        expected = "waiting_human" if wait == "waiting" else "waiting_tests"
    elif wait == "limit":
        launcher.tmux.show("limit")
        run_steps(launcher, 2)
        expected = "limited"
    else:
        launcher.adapter = dataclasses.replace(launcher.adapter, login_check_confirms=True, login_check=["false"],
                                               login_restart=False)
        launcher.tmux.show("logged_out")
        assert confirm(launcher, "logged_out")
        expected = "logged_out"
    assert launcher.state == expected
    pastes = list(launcher.tmux.pastes)
    advance(launcher, 900)
    assert launcher.state == expected and launcher.tmux.pastes == pastes
    assert "Error" not in label_names(fake, card["id"])


def test_agent_stops_14_unstarted_gets_no_reminder(project, fake, launchers):
    """F§8-14: an agent that never got its task is not stopped."""
    launcher = launchers()
    working(project, fake, launcher)
    launcher.unsent_pending = "hold"
    launcher.tmux.show("ready")
    launcher.check_inactivity(launcher.screen())
    assert launcher.stopped_mono is None


def test_agent_stops_14_time_starts_anew_after_a_limit(project, fake, launchers):
    """F§3: a stop, then a usage limit, then ready again: the two minutes (here one) count from the new stop."""
    launcher = launchers()
    working(project, fake, launcher)
    launcher.tmux.show("ready")
    advance(launcher, 45)
    launcher.tmux.show("limit")
    run_steps(launcher, 2)
    assert launcher.state == "limited"
    advance(launcher, 300)
    launcher.tmux.show("ready")
    for _ in range(12):
        run_steps(launcher, 1)
        if launcher.state == "working":
            break
    assert launcher.state == "working"
    advance(launcher, 40)
    assert not stop_pastes(launcher)
    advance(launcher, 25)
    assert len(stop_pastes(launcher)) == 1


def test_agent_stops_15_harness_prompt_takes_precedence(project, fake, launchers):
    """F§8-15: after a harness prompt the stop becomes a question, also when that wait exceeds the reminder delay."""
    launcher = launchers()
    card = working(project, fake, launcher)
    setting = launcher.setting
    launcher.setting = lambda key: 200 if key == "harness_ready_seconds" else setting(key)
    launcher.tmux.show("harness")
    run_steps(launcher, 1)
    launcher.tmux.show("ready")
    advance(launcher, 150)
    assert not stop_pastes(launcher) and "Error" not in label_names(fake, card["id"])
    advance(launcher, 60)
    assert not stop_pastes(launcher) and "Error" not in label_names(fake, card["id"])
    assert launcher.state == "waiting_human" and "Answer needed" in label_names(fake, card["id"])


@pytest.mark.parametrize("change", ["signal", "suspension", "screen"])
def test_agent_stops_19_reminder_rechecked_before_the_paste(project, fake, launchers, change):
    """F§8-19: a signal, a pending suspension or a screen at work found just before the paste cancels the reminder."""
    launcher = launchers()
    card = working(project, fake, launcher)
    launcher.tmux.show("ready")

    def act():
        if change == "signal":
            instancestate.write_signal(project.paths, launcher.instance, launcher.task["id"], "waiting")
        elif change == "suspension":
            fake.user_label(card["id"], project.cfg.labels["hold"])
            instancestate.update_state(project.paths, launcher.instance, lambda state: setattr(
                state, "suspend_requested", {"task_id": launcher.task["id"], "reason": "hold"}))
        else:
            launcher.tmux.show("working")
    fired = on_reminder_due(launcher, act)
    advance(launcher, 61)
    assert fired and not stop_pastes(launcher) and not launcher.reminder_attempted
    assert "Error" not in label_names(fake, card["id"])
    if change == "suspension":
        run_steps(launcher, 3)
        assert launcher.state == "suspending" and not stop_pastes(launcher)
        assert messages.SUSPEND_REQUEST.format(reason=messages.SUSPEND_REASONS["hold"]) in launcher.tmux.pastes


def test_agent_stops_19_finished_just_before_the_reminder(project, fake, launchers):
    """F§8-19: an agent that signals done just before the two minutes end gets nothing."""
    launcher = launchers()
    card = working(project, fake, launcher)
    ten_minutes(launcher)
    launcher.tmux.show("ready")
    advance(launcher, 110)
    instancestate.write_signal(project.paths, launcher.instance, launcher.task["id"], "done")
    advance(launcher, 30)
    assert not stop_pastes(launcher) and "Error" not in label_names(fake, card["id"])


def test_agent_stops_20_stop_is_published_with_its_times(project, fake, launchers):
    """F§8-20: `stopped` appears after a minute, gains the reminder time, outlasts `Error` and goes with work."""
    launcher = launchers()
    card = working(project, fake, launcher)
    ten_minutes(launcher)
    launcher.tmux.show("ready")
    advance(launcher, 45)
    assert launcher.load().stopped is None
    advance(launcher, 20)
    first = launcher.load().stopped
    assert first and first["since"] and first["reminded_at"] is None
    advance(launcher, 60)
    reminded = launcher.load().stopped
    assert len(stop_pastes(launcher)) == 1
    assert reminded["since"] == first["since"] and reminded["reminded_at"]
    advance(launcher, 610)
    assert "Error" in label_names(fake, card["id"]) and launcher.load().stopped == reminded
    launcher.tmux.show("working")
    run_steps(launcher, 1)
    assert launcher.load().stopped is None


def test_agent_stops_21_short_stops_are_never_published(project, fake, launchers):
    """F§8-21: an agent that never stops for a minute is never shown as stopped."""
    launcher = launchers()
    working(project, fake, launcher)
    ten_minutes(launcher)
    for _ in range(3):
        launcher.tmux.show("ready")
        advance(launcher, 45)
        assert launcher.load().stopped is None
        launcher.tmux.show("working")
        run_steps(launcher, 2)
    assert launcher.load().stopped is None


def test_reminder_paste_failure_does_not_claim_delivery(project, fake, launchers):
    """T§3.6: a failed paste is not retried, and neither status nor `Error` claims a reminder."""
    launcher = launchers()
    card = working(project, fake, launcher)
    launcher.tmux.show("ready")
    attempts = []
    events = []
    original_log = launcher.log
    def fail(pane, text, submit_key="Enter", submit_delay_seconds=0):
        attempts.append(text)
        raise KankanError(Status.INTERNAL_ERROR, "paste failed")
    def log(event, **fields):
        events.append((event, fields))
        original_log(event, **fields)
    launcher.tmux.paste = fail
    launcher.log = log
    advance(launcher, 61)
    assert launcher.reminder_attempted and launcher.reminded_wall is None
    assert launcher.load().stopped is not None
    assert launcher.load().stopped["reminded_at"] is None
    advance(launcher, 60)
    assert len(attempts) == 1
    assert comments_with(fake, card["id"], messages.NO_SIGNAL.format(session=launcher.session))
    assert not comments_with(fake, card["id"], messages.NO_SIGNAL_REMINDED.format(session=launcher.session))
    assert [event for event, _ in events].count("stop_reminder_failed") == 1
    assert not any(event == "stop_reminder" for event, _ in events)


def test_a_false_limit_of_an_idle_instance_ends_at_the_next_screen_check(project, fake, launchers):
    """limit-detection F§2 (last item), F§3.3: an idle instance left ``limited`` by a limit sentence in its agent's
    prose returns to ``idle`` at its next poll of the unchanged screen, writing nothing; meanwhile no Claude Code
    instance starts in another phase, and one starts once the instance has recovered."""
    screen = (Path(__file__).parent / "fixtures" / "screens" / "ready__claude_prose_mentions_limit.txt").read_text()
    launcher = launchers()
    launcher.prev_state = "idle"
    launcher.set_state("limited")
    assert instancestate.load_state(project.paths, launcher.instance).state == "stalled"
    queued = fake.add_card(project.cfg.lists["analysis"], "Queued")
    started = []
    dispatcher.cycle(project, start=lambda project, name: started.append(name) or True)
    assert started == [] and project.refs.read(card_ref(queued["id"])) is None
    launcher.tmux.show(screen)
    run_steps(launcher, 1)
    assert launcher.state == "idle"
    assert instancestate.load_state(project.paths, launcher.instance).state == "idle"
    assert launcher.tmux.pastes == [] and launcher.tmux.keys == [] and launcher.tmux.sent_keys() == []
    dispatcher.cycle(project, start=lambda project, name: started.append(name) or True)
    assert started == ["analysis-claude-1"]


# ---------------------------------------------------------------------- cardless recovery (false-usage-limits F§3)
from kankan import activation, limit_reassign  # noqa: E402

LIMIT_AFTER_WORK = "  ⎿  You've hit your session limit · resets 11pm\n" + "─" * 30 + "\n❯ "


def finish(project, launcher, card):
    """The agent's `kankan done`: the record is released, then the task's signal is written (agents T§5.3)."""
    value = project.refs.read(card_ref(card["id"]))
    released = Record.from_blob(value.meta).evolve(**activation.HOLDER_FIELDS)
    assert project.refs.update(card_ref(card["id"]), project.refs.write_blob(released.to_dict()), value.oid)
    instancestate.write_signal(project.paths, launcher.instance, launcher.task["id"], "done")


def persist_limited(project, launcher, *, prev_state, episode):
    """A legacy instance stalled by a limit without a card (the state a false limit once left behind)."""
    launcher.prev_state = prev_state
    launcher.set_state("limited")
    instancestate.update_state(project.paths, launcher.instance, lambda state: setattr(state, "limit_episode", episode))
    assert launcher.task is None
    assert instancestate.load_state(project.paths, launcher.instance).state == "stalled"


def quiet_pane(launcher):
    return launcher.tmux.pastes == [] and launcher.tmux.keys == [] and launcher.tmux.sent_keys() == []


@pytest.mark.parametrize("screen", ["limit", LIMIT_AFTER_WORK])
@pytest.mark.parametrize("working_polls", [1, 2])
def test_a_limit_in_the_closing_output_never_stalls_the_finished_instance(project, fake, launchers, screen,
                                                                           working_polls):
    """false-usage-limits F§3, F§4.3: the agent's `done` starts ``closing`` while its screen works; once the screen
    reads as a limit, at the first closing poll (the finished task still present) or after the task was cleared, the
    instance becomes ``idle``, never ``limited``: no episode, no `Resume` label and nothing written to the pane;
    repeated polls of the unchanged screen leave it ``idle``."""
    launcher = launchers()
    card = working(project, fake, launcher)
    pastes = list(launcher.tmux.pastes)
    finish(project, launcher, card)
    run_steps(launcher, working_polls)  # the signal makes the instance `closing`; the second poll clears the task
    assert launcher.state == "closing" and (launcher.task is None) == (working_polls == 2)
    launcher.tmux.show(screen)
    states = []
    for _ in range(8):
        run_steps(launcher, 1)
        states.append(launcher.state)
    assert "limited" not in states and states[0] == "idle" and set(states) == {"idle"} and launcher.task is None
    stored = instancestate.load_state(project.paths, launcher.instance)
    assert stored.state == "idle" and stored.limit_episode is None
    assert not [name for name in label_names(fake, card["id"]) if name.startswith("Resume ")]
    assert launcher.tmux.pastes == pastes and launcher.tmux.keys == [] and launcher.tmux.sent_keys() == []


@pytest.mark.parametrize("prev_state", ["working", "closing", None])
@pytest.mark.parametrize("episode", [None, {"id": "stale", "pid": 0, "start": None, "resumes": 0, "card": None,
                                            "assignment": None, "since": "2026-12-18T16:09:19Z"}])
def test_a_cardless_stalled_instance_recovers_to_idle_whatever_it_was_before(project, fake, launchers, prev_state,
                                                                               episode):
    """false-usage-limits F§3, F§4.4: a legacy ``limited`` instance without a card and without a retirement marker
    returns to ``idle`` at its first poll with the limit text still visible, whichever state it came from: its stale
    episode is cleared, nothing is written to the pane and no card changes."""
    launcher = launchers()
    persist_limited(project, launcher, prev_state=prev_state, episode=episode)
    before = json.dumps(fake.state["cards"], sort_keys=True, default=str)
    launcher.tmux.show("limit")
    run_steps(launcher, 1)
    assert launcher.state == "idle" and launcher.prev_state is None
    stored = instancestate.load_state(project.paths, launcher.instance)
    assert stored.state == "idle" and stored.launcher_state == "idle" and stored.limit_episode is None
    assert quiet_pane(launcher) and json.dumps(fake.state["cards"], sort_keys=True, default=str) == before
    run_steps(launcher, 3)
    assert launcher.state == "idle" and quiet_pane(launcher)


def test_an_idle_cardless_instance_drops_a_stale_unmarked_episode(project, fake, launchers):
    """false-usage-limits F§3: an ``idle`` instance without a card does not keep a stale limit episode, and its old
    conversation's limit text does not stall it."""
    launcher = launchers()
    instancestate.update_state(project.paths, launcher.instance,
                               lambda state: setattr(state, "limit_episode", {"id": "stale", "card": None}))
    launcher.tmux.show("limit")
    run_steps(launcher, 2)
    assert launcher.state == "idle"
    assert instancestate.load_state(project.paths, launcher.instance).limit_episode is None
    assert quiet_pane(launcher)


def test_recovery_comes_before_the_blocked_screen_early_return(project, fake, launchers):
    """false-usage-limits T§2: a cardless ``limited`` instance whose agent now shows an unrecognized screen already
    blocked by the screen watch recovers to ``idle`` all the same, and the watch's own record is kept."""
    launcher = launchers()
    launcher.tmux.show("unknown")
    run_steps(launcher, 400)  # the screen watch's episode begins at the first unrecognized classification
    blocked = instancestate.load_state(project.paths, launcher.instance).screen_blocked
    assert blocked is not None
    persist_limited(project, launcher, prev_state="working", episode={"id": "stale", "card": None})
    run_steps(launcher, 1)
    assert launcher.state == "idle"
    stored = instancestate.load_state(project.paths, launcher.instance)
    assert stored.limit_episode is None and stored.screen_blocked == blocked


def test_another_phase_starts_once_the_cardless_instance_has_recovered(project, fake, launchers):
    """false-usage-limits F§3, F§4.4: a cardless stalled instance blocks the harness in every phase until its next
    poll; after the poll the dispatcher starts the harness again."""
    launcher = launchers()
    persist_limited(project, launcher, prev_state="working", episode=None)
    fake.add_card(project.cfg.lists["analysis"], "Queued")
    started = []
    dispatcher.cycle(project, start=lambda project, name: started.append(name) or True)
    assert started == []
    launcher.tmux.show("limit")
    run_steps(launcher, 1)
    assert launcher.state == "idle"
    dispatcher.cycle(project, start=lambda project, name: started.append(name) or True)
    assert started == ["analysis-claude-1"]


def assign_next(project, fake, launcher, holder_type, mark):
    """A new card assigned to the idle ``launcher``, as the dispatcher's hint leaves it (agents T§6.4)."""
    card = fake.add_card(project.cfg.lists["impl"], "Next")
    record = Record(card=card["id"], short=card["shortLink"], stage="impl", holder=launcher.instance,
                    holder_type=holder_type, assignment=mark * 16, held="assigned")
    project.refs.create(card_ref(card["id"]), project.refs.write_blob(record.to_dict()))
    instancestate.update_state(project.paths, launcher.instance, lambda state: setattr(
        state, "assignment_hint", {"card": card["id"], "record": "x", "assignment": mark * 16}))
    return card


def test_the_next_card_is_delivered_after_a_closeout_on_a_limit_screen(project, fake, launchers):
    """false-usage-limits F§4.3: after a closeout on a limit-looking screen the next assignment opens a new
    conversation and delivers its task prompt once the composer is ready; a genuine limit on that later card is a new
    episode of that card."""
    launcher = launchers()
    first = working(project, fake, launcher)
    finish(project, launcher, first)
    run_steps(launcher, 2)
    launcher.tmux.show(LIMIT_AFTER_WORK)
    run_steps(launcher, 6)
    assert launcher.state == "idle" and instancestate.load_state(project.paths, launcher.instance).limit_episode is None
    launcher.tmux.pastes.clear()
    launcher.tmux.show("ready")
    second = assign_next(project, fake, launcher, CLAUDE, "n")
    launcher.tmux.on_paste = lambda text: launcher.tmux.show("working") \
        if text.startswith("Run the current kankan task") else None
    run_steps(launcher, 8)
    assert launcher.tmux.pastes[0] == "/clear" and launcher.tmux.pastes[-1].startswith("Run the current kankan task")
    assert launcher.state == "working" and launcher.task["card"] == second["id"]
    launcher.tmux.show("limit")
    run_steps(launcher, 2)
    assert launcher.state == "limited"
    episode = limit_reassign.episode(launcher)
    assert episode is not None and episode["card"] == second["id"] and "retire" not in episode
    assert [name for name in label_names(fake, second["id"]) if name.startswith("Resume ")]


def test_the_next_card_is_delivered_after_a_legacy_recovery(project, fake, launchers):
    """false-usage-limits F§4.4: a recovered legacy instance still showing its old limit text takes the next
    assignment: the new-conversation command and the task prompt follow once its composer is ready."""
    launcher = launchers()
    persist_limited(project, launcher, prev_state="working", episode={"id": "stale", "card": None})
    launcher.tmux.show(LIMIT_AFTER_WORK)
    run_steps(launcher, 1)
    assert launcher.state == "idle"
    second = assign_next(project, fake, launcher, CLAUDE, "m")
    launcher.tmux.on_paste = lambda text: launcher.tmux.show("working") \
        if text.startswith("Run the current kankan task") else None
    launcher.tmux.show("ready")
    run_steps(launcher, 8)
    assert launcher.tmux.pastes[0] == "/clear" and launcher.tmux.pastes[-1].startswith("Run the current kankan task")
    assert launcher.state == "working" and launcher.task["card"] == second["id"]


@pytest.mark.parametrize("kind", ["done", "released"])
def test_a_limit_read_before_the_completion_signal_is_consumed_never_stalls_the_instance(project, fake, launchers,
                                                                                          kind):
    """false-usage-limits T§2: the agent ran `kankan done` (or released the card) and its closing output reads as a
    limit on the very poll that first sees the signal: the signal is consumed by the working path, so the instance
    closes out to ``idle`` and is never ``limited`` on a card it already released."""
    launcher = launchers()
    card = working(project, fake, launcher)
    pastes = list(launcher.tmux.pastes)
    launcher.tmux.show(LIMIT_AFTER_WORK)
    finish(project, launcher, card)
    if kind != "done":
        instancestate.write_signal(project.paths, launcher.instance, launcher.task["id"], kind)
    states = []
    for _ in range(8):
        run_steps(launcher, 1)
        states.append(launcher.state)
    assert "limited" not in states and states[-1] == "idle" and launcher.task is None
    stored = instancestate.load_state(project.paths, launcher.instance)
    assert stored.state == "idle" and stored.limit_episode is None
    assert not [name for name in label_names(fake, card["id"]) if name.startswith("Resume ")]
    assert launcher.tmux.pastes == pastes and launcher.tmux.keys == [] and launcher.tmux.sent_keys() == []


@pytest.mark.parametrize("kind", ["done", "released"])
@pytest.mark.parametrize("boundary", ["during_check", "after_limited"])
def test_a_completion_signal_written_after_the_limit_opened_still_ends_it(project, fake, launchers, kind, boundary):
    """false-usage-limits T§2: the signal of the held task lands right after the completion check of the poll that
    opened the limit (or on a later poll): the limit ends, the working path consumes the signal and the instance
    closes out to ``idle`` instead of staying ``limited`` on a card it released, so the dispatcher starts again."""
    launcher = launchers()
    card = working(project, fake, launcher)
    pastes = list(launcher.tmux.pastes)

    def complete():
        finish(project, launcher, card)
        if kind != "done":
            instancestate.write_signal(project.paths, launcher.instance, launcher.task["id"], kind)
    original = launcher.completion_pending
    fired = []

    def completion_pending():
        pending = original()
        if boundary == "during_check" and not pending and not fired:
            fired.append(True)
            complete()  # the signal lands after this check read none
        return pending
    launcher.completion_pending = completion_pending
    launcher.tmux.show(LIMIT_AFTER_WORK)
    run_steps(launcher, 1)
    assert launcher.state == "limited" and launcher.task is not None  # the race is exercised
    if boundary == "after_limited":
        complete()
    states = []
    for _ in range(8):
        run_steps(launcher, 1)
        states.append(launcher.state)
    assert states[-1] == "idle" and launcher.task is None
    stored = instancestate.load_state(project.paths, launcher.instance)
    assert stored.state == "idle" and stored.limit_episode is None
    assert not [name for name in label_names(fake, card["id"]) if name.startswith("Resume ")]
    assert launcher.tmux.pastes == pastes and launcher.tmux.keys == [] and launcher.tmux.sent_keys() == []
    fake.add_card(project.cfg.lists["analysis"], "Queued")
    started = []
    dispatcher.cycle(project, start=lambda project, name: started.append(name) or True)
    assert started == ["analysis-claude-1"]


@pytest.mark.parametrize("kind", ["done", "released"])
@pytest.mark.parametrize("start", ["working", "limited"])
def test_queued_writes_never_hold_back_a_pending_completion_signal(project, fake, launchers, kind, start):
    """false-usage-limits T§2: a queued write (a forwarded prompt) cannot be sent on a limit screen, and the step
    must not return through ``flush`` while the held task's completion signal waits: the working path consumes the
    signal, drops the writes and closes the instance out to ``idle``."""
    launcher = launchers()
    card = working(project, fake, launcher)
    pastes = list(launcher.tmux.pastes)
    launcher.tmux.show(LIMIT_AFTER_WORK)
    if start == "limited":
        run_steps(launcher, 1)
        assert launcher.state == "limited" and launcher.task is not None
    launcher.writes.append(launcher_mod.Write("prompt", "queued forwarded comment", forwarded="fwd-queued"))
    finish(project, launcher, card)
    if kind != "done":
        instancestate.write_signal(project.paths, launcher.instance, launcher.task["id"], kind)
    for _ in range(8):
        run_steps(launcher, 1)
    assert launcher.state == "idle" and launcher.task is None and launcher.writes == []
    stored = instancestate.load_state(project.paths, launcher.instance)
    assert stored.state == "idle" and stored.limit_episode is None and stored.signal is None
    assert launcher.tmux.pastes == pastes


@pytest.mark.parametrize("kind", ["done", "released"])
def test_a_completion_signal_ends_a_limit_while_the_screen_is_blocked(project, fake, launchers, kind):
    """false-usage-limits T§2: the held task's completion signal ends an open limit also while the agent's screen is
    unrecognized and blocked by the screen watch, so the dispatcher starts the harness again and the working path
    closes the instance out to ``idle`` once the screen is readable."""
    launcher = launchers()
    card = working(project, fake, launcher)
    launcher.tmux.show(LIMIT_AFTER_WORK)
    run_steps(launcher, 1)
    assert launcher.state == "limited" and launcher.task is not None
    launcher.tmux.show("unknown")
    run_steps(launcher, 400)  # the screen watch blocks the unrecognized screen
    assert instancestate.load_state(project.paths, launcher.instance).screen_blocked is not None
    assert launcher.state == "limited"  # the precondition: the limit is still open
    pastes = list(launcher.tmux.pastes)
    title = fake.state["cards"][card["id"]]["name"]
    finish(project, launcher, card)
    if kind != "done":
        instancestate.write_signal(project.paths, launcher.instance, launcher.task["id"], kind)
    run_steps(launcher, 3)
    stored = instancestate.load_state(project.paths, launcher.instance)
    assert launcher.state != "limited" and stored.launcher_state != "limited"
    assert stored.screen_blocked is not None  # the screen is still blocked
    assert not [name for name in label_names(fake, card["id"]) if name.startswith("Resume ")]
    assert fake.state["cards"][card["id"]]["name"] == title  # no working prefix on the released card
    assert launcher.tmux.pastes == pastes
    fake.add_card(project.cfg.lists["analysis"], "Queued")
    started = []
    dispatcher.cycle(project, start=lambda project, name: started.append(name) or True)
    assert started == ["analysis-claude-1"]
    launcher.tmux.show("ready")
    run_steps(launcher, 8)
    assert launcher.state == "idle" and launcher.task is None
    stored = instancestate.load_state(project.paths, launcher.instance)
    assert stored.signal is None and stored.limit_episode is None


@pytest.mark.parametrize("kind", ["done", "released"])
def test_a_late_closeout_leaves_the_successor_holders_prefix(project, fake, launchers, kind):
    """false-usage-limits T§2: the card is already held by another instance, which wrote its own working prefix,
    when the old launcher closes out behind a limit screen that stays visible: the closeout removes no prefix."""
    from kankan import prefix
    launcher = launchers()
    card = working(project, fake, launcher)
    launcher.tmux.show(LIMIT_AFTER_WORK)
    run_steps(launcher, 1)
    assert launcher.state == "limited" and launcher.task is not None
    finish(project, launcher, card)
    if kind != "done":
        instancestate.write_signal(project.paths, launcher.instance, launcher.task["id"], "released")
    value = project.refs.read(card_ref(card["id"]))  # the successor takes the card and writes its prefix
    taken = Record.from_blob(value.meta).evolve(holder="impl-claude-2", holder_type=CLAUDE, assignment="s" * 16,
                                                held="assigned")
    assert project.refs.update(card_ref(card["id"]), project.refs.write_blob(taken.to_dict()), value.oid)
    title = prefix.wanted("working", False) + prefix.plain_title(fake.state["cards"][card["id"]]["name"])
    fake.state["cards"][card["id"]]["name"] = title
    run_steps(launcher, 8)
    assert launcher.state == "idle" and launcher.task is None
    assert fake.state["cards"][card["id"]]["name"] == title
    assert card["id"] not in instancestate.load_state(project.paths, launcher.instance).prefix_written



def test_a_closeout_that_cannot_read_the_card_record_leaves_the_title(project, fake, launchers, monkeypatch):
    """false-usage-limits T§2: closeout cannot tell whether another instance holds the card, so it leaves the
    title alone (a prefix without a live holder is the dispatcher's stale-prefix cleanup) and still forgets the
    prefix it wrote."""
    from kankan import prefix
    launcher = launchers()
    card = working(project, fake, launcher)
    title = prefix.wanted("working", False) + prefix.plain_title(fake.state["cards"][card["id"]]["name"])
    fake.state["cards"][card["id"]]["name"] = title
    read = project.refs.read

    def failing(ref, *args, **kwargs):
        if ref == card_ref(card["id"]):
            raise KankanError(Status.INTERNAL_ERROR, "git cat-file failed")
        return read(ref, *args, **kwargs)
    monkeypatch.setattr(project.refs, "read", failing)
    launcher.clear_prefix(card["id"])
    assert fake.state["cards"][card["id"]]["name"] == title
    assert card["id"] not in instancestate.load_state(project.paths, launcher.instance).prefix_written

# ---------------------------------------------------------------------- the reported Devin screen (F§4.1, F§4.3)
DEVIN = "devin-swe21-medium"
DEVIN_PROSE = (Path(__file__).parent / "fixtures" / "screens" / "ready__devin_prose_mentions_limit.txt").read_text()


@pytest.fixture
def devin_launcher(project, launchers, agent_path):
    from tests.helpers import enable_devin
    enable_devin(agent_path)  # devin-harness T§3, T§5: the installed harness and its model catalog
    project.cfg.agents = {"phases": {"impl": [{"type": DEVIN, "max": 1}]}}
    save_config(project.paths, project.cfg)
    return launchers("impl-devin-1", harness="devin", agent_type=DEVIN)


def test_the_next_task_is_delivered_after_the_reported_devin_summary(project, fake, devin_launcher):
    """false-usage-limits F§4.1, F§4.3: Devin finishes a card and its wrapped closing summary stays on screen above
    the ready composer: the instance closes out to ``idle`` without ever stalling, then the next assignment opens a
    new conversation and delivers the task prompt."""
    launcher = devin_launcher
    first = working(project, fake, launcher, holder_type=DEVIN)
    finish(project, launcher, first)
    launcher.tmux.show(DEVIN_PROSE)
    states = []
    for _ in range(8):
        run_steps(launcher, 1)
        states.append(launcher.state)
    assert "limited" not in states and states[-1] == "idle" and launcher.task is None
    assert instancestate.load_state(project.paths, launcher.instance).limit_episode is None
    second = assign_next(project, fake, launcher, DEVIN, "d")
    launcher.tmux.pastes.clear()
    pickup = []
    for _ in range(8):
        run_steps(launcher, 1)
        pickup.append(launcher.state)
    assert launcher.tmux.pastes[0] == launcher.adapter.new_conversation and launcher.tmux.pastes[-1].startswith("Run the current kankan task")
    assert "limited" not in states and "limited" not in pickup
    assert launcher.state == "working" and launcher.task["card"] == second["id"]


def test_a_genuine_limit_visible_at_the_next_assignment_stalls_the_held_card(project, fake, devin_launcher):
    """false-usage-limits T§2: a screen that still reads as a limit after the assignment follows the held-card rules:
    a new episode of the new card and its `Resume` label, and the task prompt is never pasted."""
    launcher = devin_launcher
    launcher.tmux.show("ready")
    run_steps(launcher, 2)
    assert launcher.state == "idle"
    second = assign_next(project, fake, launcher, DEVIN, "e")
    launcher.tmux.pastes.clear()
    launcher.tmux.show("limit")
    run_steps(launcher, 8)
    assert launcher.state == "limited" and launcher.task["card"] == second["id"]
    episode = limit_reassign.episode(launcher)
    assert episode is not None and episode["card"] == second["id"] and "retire" not in episode
    assert not [text for text in launcher.tmux.pastes if text.startswith("Run the current kankan task")]


def resume_names(fake, card):
    return [name for name in label_names(fake, card["id"]) if name.startswith("Resume ")]


def test_limit_label_tracks_missing_changed_and_restored_estimates(project, fake, launchers):
    """A confirmed missing estimate clears the label; unknown screens do not, and restoration works."""
    launcher = launchers()
    card = working(project, fake, launcher)
    first = "  ⎿  You've hit your session limit · resets 11pm\n" + "─" * 30 + "\n❯ "
    second = first.replace("11pm", "10pm")
    missing = "  ⎿  You've hit your session limit\n" + "─" * 30 + "\n❯ "
    launcher.tmux.show(first)
    run_steps(launcher, 2)
    original = resume_names(fake, card)
    assert len(original) == 1
    launcher.tmux.show("unknown")
    run_steps(launcher, 2)
    assert resume_names(fake, card) == original
    launcher.tmux.show(missing)
    run_steps(launcher, 2)
    assert launcher.state == "limited" and resume_names(fake, card) == []
    run_steps(launcher, 5)
    assert resume_names(fake, card) == []
    launcher.tmux.show(first)
    run_steps(launcher, 2)
    assert resume_names(fake, card) == original
    launcher.tmux.show(second)
    run_steps(launcher, 2)
    changed = resume_names(fake, card)
    assert len(changed) == 1 and changed != original
    launcher.tmux.show(first)
    run_steps(launcher, 2)
    assert resume_names(fake, card) == original


@pytest.mark.parametrize("operation", ["clear_label", "set_label"])
def test_limit_label_replacement_retries_a_failed_write(project, fake, launchers, monkeypatch, operation):
    """A failed replacement is logged and a later observation leaves one correct label."""
    from kankan import labels
    launcher = launchers()
    card = working(project, fake, launcher)
    first = "  ⎿  You've hit your session limit · resets 11pm\n" + "─" * 30 + "\n❯ "
    launcher.tmux.show(first)
    run_steps(launcher, 2)
    original = resume_names(fake, card)
    assert len(original) == 1
    real = getattr(labels, operation)
    failed = []

    def fail_once(*args, **kwargs):
        if not failed:
            failed.append(True)
            raise KankanError(Status.INTERNAL_ERROR, "injected label failure")
        return real(*args, **kwargs)

    monkeypatch.setattr(labels, operation, fail_once)
    launcher.tmux.show(first.replace("11pm", "10pm"))
    run_steps(launcher, 1)
    assert failed
    old_id = next(label_id for label_id in fake.state["labels"]
                  if fake.state["labels"][label_id]["name"] == original[0])
    causes = instancestate.load_state(project.paths, launcher.instance).label_causes
    if operation == "clear_label":
        assert resume_names(fake, card) == original
        assert causes[card["id"]][old_id]["cause"] == "limit"
    else:
        assert resume_names(fake, card) == []
        assert old_id not in causes.get(card["id"], {})
    assert any(entry.get("event") == "label_failed" for entry in auditlog.read(project.paths))
    for _ in range(10):
        run_steps(launcher, 1)
        current = resume_names(fake, card)
        if len(current) == 1 and current != original:
            break
    assert len(current) == 1 and current != original


def test_owned_label_recovered_after_cache_loss(project, fake, launchers):
    """A restarted launcher's empty in-memory cache must reconcile its persisted ownership."""
    launcher = launchers()
    card = working(project, fake, launcher)
    launcher.tmux.show("limit")
    run_steps(launcher, 2)
    original = resume_names(fake, card)
    assert len(original) == 1
    assert instancestate.load_state(project.paths, launcher.instance).label_causes[card["id"]]
    launcher.resume_label = launcher.resume_window = None
    run_steps(launcher, 2)
    assert resume_names(fake, card) == original
    launcher.tmux.show("  ⎿  You've hit your session limit\n" + "─" * 30 + "\n❯ ")
    run_steps(launcher, 3)
    assert resume_names(fake, card) == []
    assert card["id"] not in instancestate.load_state(project.paths, launcher.instance).label_causes


def test_legacy_label_unchanged_estimate_migrates_assignment(project, fake, launchers):
    launcher = launchers()
    card = working(project, fake, launcher)
    launcher.tmux.show("limit")
    run_steps(launcher, 2)
    original = resume_names(fake, card)
    assert len(original) == 1
    causes = instancestate.load_state(project.paths, launcher.instance).label_causes[card["id"]]
    label_id = next(iter(causes))
    launcher.store.record_cause(card["id"], label_id, "limit")
    launcher.resume_label = launcher.resume_window = None
    run_steps(launcher, 2)
    assert resume_names(fake, card) == original
    causes = instancestate.load_state(project.paths, launcher.instance).label_causes[card["id"]]
    assert causes[label_id]["assignment"] == launcher.task["assignment"]
    launcher.tmux.show("working")
    run_steps(launcher, 3)
    assert resume_names(fake, card) == []
    assert card["id"] not in instancestate.load_state(project.paths, launcher.instance).label_causes


@pytest.mark.parametrize("observation", ["working", "missing", "changed"])
def test_legacy_limit_label_reconciled(project, fake, launchers, observation):
    launcher = launchers()
    card = working(project, fake, launcher)
    screen = "  ⎿  You've hit your session limit · resets 11pm\n" + "─" * 30 + "\n❯ "
    launcher.tmux.show(screen)
    run_steps(launcher, 2)
    original = resume_names(fake, card)
    assert len(original) == 1
    causes = instancestate.load_state(project.paths, launcher.instance).label_causes[card["id"]]
    old_id = next(iter(causes))
    launcher.store.record_cause(card["id"], old_id, "limit")
    launcher.resume_label = launcher.resume_window = None
    launcher.tmux.show({"working": "working", "missing": "  ⎿  You've hit your session limit\n" + "─" * 30 + "\n❯ ",
                        "changed": screen.replace("11pm", "10pm")}[observation])
    run_steps(launcher, 3)
    current = resume_names(fake, card)
    causes = instancestate.load_state(project.paths, launcher.instance).label_causes.get(card["id"], {})
    assert old_id not in causes
    if observation == "changed":
        assert len(current) == 1 and current != original
        assert len(causes) == 1
        assert next(iter(causes.values()))["assignment"] == launcher.task["assignment"]
    else:
        assert current == []
        assert causes == {}


def test_foreign_assignment_limit_label_remains_unowned(project, fake, launchers):
    launcher = launchers()
    card = working(project, fake, launcher)
    launcher.tmux.show("limit")
    run_steps(launcher, 2)
    original = resume_names(fake, card)
    assert len(original) == 1
    causes = instancestate.load_state(project.paths, launcher.instance).label_causes[card["id"]]
    label_id = next(iter(causes))
    launcher.store.record_cause(card["id"], label_id, "limit", {"assignment": "f" * 16})
    launcher.resume_label = launcher.resume_window = None
    assert label_id not in launcher.owned_limit_labels(card["id"])
    launcher.tmux.show("working")
    run_steps(launcher, 3)
    assert resume_names(fake, card) == original
    causes = instancestate.load_state(project.paths, launcher.instance).label_causes[card["id"]]
    assert causes[label_id]["assignment"] == "f" * 16


def test_failed_end_limit_removal_is_retried(project, fake, launchers, monkeypatch):
    from kankan import labels
    launcher = launchers()
    card = working(project, fake, launcher)
    launcher.tmux.show("limit")
    run_steps(launcher, 2)
    assert resume_names(fake, card)
    real = labels.clear_label
    failed = []

    def fail_once(*args, **kwargs):
        if not failed:
            failed.append(True)
            raise KankanError(Status.INTERNAL_ERROR, "injected removal failure")
        return real(*args, **kwargs)

    monkeypatch.setattr(labels, "clear_label", fail_once)
    launcher.tmux.show("working")
    run_steps(launcher, 1)
    assert failed
    assert any(e.get("event") == "label_failed" for e in auditlog.read(project.paths))
    for _ in range(10):
        run_steps(launcher, 1)
        if not resume_names(fake, card):
            break
    assert resume_names(fake, card) == []


def test_passed_estimate_does_not_remove_stalled_label(project, fake, launchers, monkeypatch):
    from datetime import timedelta
    from kankan import clock
    launcher = launchers()
    card = working(project, fake, launcher)
    launcher.tmux.show("limit")
    run_steps(launcher, 2)
    original = resume_names(fake, card)
    assert len(original) == 1
    now = clock.now()
    monkeypatch.setattr(clock, "now", lambda: now + timedelta(days=2))
    run_steps(launcher, 3)
    assert launcher.state == "limited" and resume_names(fake, card) == original


def test_equivalent_limit_windows_keep_owned_label_without_writes(project, fake, launchers, monkeypatch):
    from kankan import labels
    launcher = launchers()
    card = working(project, fake, launcher)
    screen = "  ⎿  You've hit your session limit · resets 11pm\n" + "─" * 30 + "\n❯ "
    launcher.tmux.show(screen)
    run_steps(launcher, 2)
    original = resume_names(fake, card)
    assert len(original) == 1

    def unexpected(*args, **kwargs):
        pytest.fail("an equivalent estimate must not replace the label")

    monkeypatch.setattr(labels, "clear_label", unexpected)
    monkeypatch.setattr(labels, "set_label", unexpected)
    launcher.tmux.show(screen.replace("11pm", "11:00pm"))
    run_steps(launcher, 3)
    launcher.tmux.show(screen)
    run_steps(launcher, 3)
    assert resume_names(fake, card) == original


def test_absent_owned_label_is_forgotten_without_removal(project, fake, launchers, monkeypatch):
    launcher = launchers()
    card = working(project, fake, launcher)
    launcher.tmux.show("limit")
    run_steps(launcher, 2)
    label_id = next(i for i in fake.state["cards"][card["id"]]["idLabels"]
                    if fake.state["labels"][i]["name"].startswith("Resume "))
    fake.user_label(card["id"], label_id, add=False)

    def unexpected(*args, **kwargs):
        pytest.fail("already absent label must be verified before forgetting its cause")

    monkeypatch.setattr(project.trello, "remove_label", unexpected)
    launcher.tmux.show("  ⎿  You've hit your session limit\n" + "─" * 30 + "\n❯ ")
    run_steps(launcher, 3)
    assert label_id not in instancestate.load_state(project.paths, launcher.instance).label_causes.get(card["id"], {})


def test_failed_cleanup_retried_on_logout(project, fake, launchers, monkeypatch):
    from kankan import labels
    launcher = launchers()
    card = working(project, fake, launcher)
    launcher.tmux.show("limit")
    run_steps(launcher, 2)
    assert resume_names(fake, card)
    real = labels.clear_label
    failures = []

    def fail_once(*args, **kwargs):
        if not failures:
            failures.append(True)
            raise KankanError(Status.INTERNAL_ERROR, "injected cleanup failure")
        return real(*args, **kwargs)

    monkeypatch.setattr(labels, "clear_label", fail_once)
    launcher.adapter = dataclasses.replace(launcher.adapter, login_check_confirms=True, login_check=["false"],
                                           login_restart=False)
    launcher.tmux.show("logged_out")
    assert confirm(launcher, "logged_out")
    for _ in range(10):
        run_steps(launcher, 1)
        if failures and not resume_names(fake, card):
            break
    assert failures and resume_names(fake, card) == []


def test_pending_removal_does_not_clear_newly_applicable_label(project, fake, launchers, monkeypatch):
    from kankan import labels
    launcher = launchers()
    card = working(project, fake, launcher)
    launcher.tmux.show("limit")
    run_steps(launcher, 2)
    original = resume_names(fake, card)
    real = labels.clear_label
    failures = []

    def fail_once(*args, **kwargs):
        if not failures:
            failures.append(True)
            raise KankanError(Status.INTERNAL_ERROR, "injected cleanup failure")
        return real(*args, **kwargs)

    monkeypatch.setattr(labels, "clear_label", fail_once)
    launcher.tmux.show("  ⎿  You've hit your session limit\n" + "─" * 30 + "\n❯ ")
    run_steps(launcher, 1)
    assert failures
    launcher.tmux.show("limit")
    run_steps(launcher, 5)
    assert resume_names(fake, card) == original


def test_failed_replacement_then_original_estimate_reapplies_label(project, fake, launchers, monkeypatch):
    from kankan import labels
    launcher = launchers()
    card = working(project, fake, launcher)
    screen = "  ⎿  You've hit your session limit · resets 11pm\n" + "─" * 30 + "\n❯ "
    launcher.tmux.show(screen)
    run_steps(launcher, 2)
    original = resume_names(fake, card)
    assert len(original) == 1
    real = labels.set_label
    failures = []

    def fail_once(*args, **kwargs):
        if not failures:
            failures.append(True)
            raise KankanError(Status.INTERNAL_ERROR, "injected add failure")
        return real(*args, **kwargs)

    monkeypatch.setattr(labels, "set_label", fail_once)
    launcher.tmux.show(screen.replace("11pm", "10pm"))
    run_steps(launcher, 1)
    assert failures and resume_names(fake, card) == []
    launcher.tmux.show(screen)
    run_steps(launcher, 3)
    assert resume_names(fake, card) == original


@pytest.mark.parametrize("preexisting", [False, True])
def test_ambiguous_add_is_owned_but_manual_label_is_not(project, fake, launchers, monkeypatch, preexisting):
    from kankan import labels, clock
    from kankan.adapters import classify
    launcher = launchers()
    card = working(project, fake, launcher)
    launcher.tmux.show("limit")
    if preexisting:
        cls = classify(launcher.adapter, launcher.tmux.text, now=clock.now())
        label_id = labels.resume_label(project, cls.resume_at)
        fake.user_label(card["id"], label_id)
    else:
        real = project.trello.add_label
        failures = []

        def ambiguous(*args, **kwargs):
            result = real(*args, **kwargs)
            if not failures:
                failures.append(True)
                raise KankanError(Status.INTERNAL_ERROR, "lost response")
            return result

        monkeypatch.setattr(project.trello, "add_label", ambiguous)
    run_steps(launcher, 4)
    assert len(resume_names(fake, card)) == 1
    causes = instancestate.load_state(project.paths, launcher.instance).label_causes.get(card["id"], {})
    assert bool(causes) is (not preexisting)
    if not preexisting:
        assert failures
    launcher.tmux.show("working")
    run_steps(launcher, 3)
    assert bool(resume_names(fake, card)) is preexisting


def test_restart_reconciles_owned_limit_label(project, fake, launchers, monkeypatch):
    from kankan import labels
    first = launchers()
    card = working(project, fake, first)
    first.tmux.show("limit")
    run_steps(first, 2)
    original = resume_names(fake, card)
    assert len(original) == 1
    release(project, first)
    restarted = launchers(state=None)
    value = project.refs.read(card_ref(card["id"]))
    record = Record.from_blob(value.meta)
    assert project.refs.update(card_ref(card["id"]), project.refs.write_blob(
        dataclasses.replace(record, session=restarted.held_lease.session).to_dict()), value.oid)
    restarted.resume_held()
    restarted.set_state("working")
    restarted.tmux.show("limit")
    real = labels.set_label

    def no_duplicate(*args, **kwargs):
        pytest.fail("recovery must not reapply an already owned label")

    monkeypatch.setattr(labels, "set_label", no_duplicate)
    run_steps(restarted, 3)
    assert resume_names(fake, card) == original
    monkeypatch.setattr(labels, "set_label", real)
    restarted.tmux.show("  ⎿  You've hit your session limit\n" + "─" * 30 + "\n❯ ")
    run_steps(restarted, 3)
    assert resume_names(fake, card) == []


@pytest.mark.parametrize("change", ["assignment", "session", "holder"])
def test_limit_label_cleanup_is_fenced_from_successor(project, fake, launchers, change):
    launcher = launchers()
    card = working(project, fake, launcher)
    launcher.tmux.show("limit")
    run_steps(launcher, 2)
    original = resume_names(fake, card)
    value = project.refs.read(card_ref(card["id"]))
    record = Record.from_blob(value.meta)
    updates = {"assignment": "f" * 16} if change == "assignment" else (
        {"session": "successor"} if change == "session" else {"holder": "impl-claude-2"})
    assert project.refs.update(card_ref(card["id"]), project.refs.write_blob(record.evolve(**updates).to_dict()), value.oid)
    launcher.tmux.show("  ⎿  You've hit your session limit · resets 10pm\n" + "─" * 30 + "\n❯ ")
    run_steps(launcher, 2)
    assert resume_names(fake, card) == original


def test_failed_limit_cleanup_retries_on_hold(project, fake, launchers, monkeypatch):
    from kankan import labels
    launcher = launchers()
    card = working(project, fake, launcher)
    launcher.tmux.show("limit")
    run_steps(launcher, 2)
    fake.user_label(card["id"], project.cfg.labels["hold"])
    real = labels.clear_label
    failures = []

    def fail_once(*args, **kwargs):
        if not failures:
            failures.append(True)
            raise KankanError(Status.INTERNAL_ERROR, "injected removal failure")
        return real(*args, **kwargs)

    monkeypatch.setattr(labels, "clear_label", fail_once)
    launcher.tmux.show("working")
    for _ in range(10):
        run_steps(launcher, 1)
        if failures and not resume_names(fake, card):
            break
    assert failures and resume_names(fake, card) == []


def test_stop_error_retries_same_operation_after_board_failure(project, fake, launchers, monkeypatch):
    """T§3.6: an `Error` that the board refuses is posted again under the same operation."""
    launcher = launchers()
    working(project, fake, launcher)
    launcher.tmux.show("ready")
    launcher.terminal_turn = True
    actual = labels.set_label
    ops = []
    def fail_once(*args, **kwargs):
        ops.append(kwargs["op_id"])
        if len(ops) == 1:
            raise KankanError(Status.INTERNAL_ERROR, "temporary failure")
        return actual(*args, **kwargs)
    monkeypatch.setattr(labels, "set_label", fail_once)
    advance(launcher, 61)
    assert len(ops) == 1 and not launcher.inactivity_reported
    advance(launcher, 6)
    assert len(ops) == 2 and ops[0] == ops[1] and launcher.inactivity_reported


def test_stop_cannot_write_still_publishes_and_reports(project, fake, launchers, monkeypatch):
    """T§3.6: a terminal that takes no write does not hide the stop or hold back its `Error`."""
    launcher = launchers()
    card = working(project, fake, launcher)
    launcher.tmux.show("ready")
    monkeypatch.setattr(launcher, "can_write", lambda cls, queue=False: False)
    advance(launcher, 61)
    assert launcher.load().stopped is not None
    assert "Error" in label_names(fake, card["id"]) and not stop_pastes(launcher)


def test_stop_is_reported_while_a_suspension_cannot_be_written(project, fake, launchers, monkeypatch):
    """T§3.5: a request that the terminal does not take leaves the stop shown and reported."""
    launcher = launchers()
    card = working(project, fake, launcher)
    monkeypatch.setattr(launcher, "can_write", lambda cls, queue=False: False)
    fake.user_label(card["id"], project.cfg.labels["hold"])
    launcher.tmux.show("ready")
    run_steps(launcher, 7)
    assert launcher.load().suspend_requested is not None and launcher.state == "working"
    advance(launcher, 61)
    assert launcher.load().stopped is not None
    assert comments_with(fake, card["id"], messages.NO_SIGNAL.format(session=launcher.session))


def test_stop_is_reported_while_a_suspension_cannot_be_confirmed(project, fake, launchers, monkeypatch):
    """T§3.5: a request whose live check keeps failing leaves the stop shown and reported, without a reminder."""
    launcher = launchers()
    card = working(project, fake, launcher)

    def offline(*args):
        raise KankanError(Status.NETWORK_ERROR, "offline")
    monkeypatch.setattr(agentcmds, "live_suspension", offline)
    fake.user_label(card["id"], project.cfg.labels["hold"])
    launcher.tmux.show("ready")
    run_steps(launcher, 7)
    assert launcher.load().suspend_requested is not None and launcher.state == "working"
    advance(launcher, 61)
    assert launcher.load().stopped is not None and not stop_pastes(launcher)
    assert comments_with(fake, card["id"], messages.NO_SIGNAL.format(session=launcher.session))


def test_uncertain_error_does_not_swallow_the_next_one(project, fake, launchers, monkeypatch):
    """T§3.6 step 8: a comment posted although its answer was lost, then work and another stop: a second comment."""
    launcher = launchers()
    card = working(project, fake, launcher)
    launcher.tmux.show("ready")
    launcher.terminal_turn = True
    actual, calls = labels.set_label, []

    def answer_lost(*args, **kwargs):
        result = actual(*args, **kwargs)
        if str(kwargs.get("op_id")).startswith("inactive-"):
            calls.append(kwargs["op_id"])
            if len(calls) == 1:
                raise KankanError(Status.NETWORK_ERROR, "answer lost")
        return result
    monkeypatch.setattr(labels, "set_label", answer_lost)
    advance(launcher, 61)
    assert len(calls) == 1 and len(stop_comments(fake, card)) == 1
    launcher.tmux.show("working")
    run_steps(launcher, 2)
    launcher.tmux.show("ready")
    advance(launcher, 61)
    assert len(stop_comments(fake, card)) == 2 and calls[0] != calls[-1]


def test_uncertain_error_survives_unknown_screen(project, fake, launchers, monkeypatch):
    launcher = launchers()
    card = working(project, fake, launcher)
    launcher.tmux.show("ready")
    launcher.terminal_turn = True
    actual, calls = labels.set_label, []

    def answer_lost(*args, **kwargs):
        result = actual(*args, **kwargs)
        if str(kwargs.get("op_id")).startswith("inactive-"):
            calls.append(kwargs["op_id"])
            if len(calls) == 1:
                raise KankanError(Status.NETWORK_ERROR, "answer lost")
        return result
    monkeypatch.setattr(labels, "set_label", answer_lost)
    advance(launcher, 61)
    assert len(calls) == 1 and len(stop_comments(fake, card)) == 1
    launcher.tmux.show("unknown")
    run_steps(launcher, 1)
    launcher.tmux.show("ready")
    advance(launcher, 61)
    assert len(calls) == 2 and calls[0] == calls[1]
    assert len(stop_comments(fake, card)) == 1 and launcher.inactivity_reported


def test_work_during_a_board_outage_ends_the_stop(project, fake, launchers, monkeypatch):
    """T§3.4: the stop is not shown, nor its time kept, once the agent works while the board is unreachable."""
    launcher = launchers()
    working(project, fake, launcher)
    ten_minutes(launcher)
    launcher.tmux.show("ready")
    advance(launcher, 65)
    assert launcher.load().stopped is not None
    monkeypatch.setattr(launcher, "board_ready", lambda cls: False)
    launcher.tmux.show("working")
    run_steps(launcher, 1)
    assert launcher.load().stopped is None and launcher.stopped_mono is None


def test_stop_beginning_in_a_board_outage_is_shown_and_timed_from_its_return(project, fake, launchers, monkeypatch,
                                                                              virtual_wall):
    """T§3.4: a stop that begins in an outage is shown with its own time; reminder and `Error` wait for the board."""
    launcher = launchers()
    card = working(project, fake, launcher)
    ten_minutes(launcher)
    board_ready = launcher.board_ready
    monkeypatch.setattr(launcher, "board_ready", lambda cls: False)
    launcher.tmux.show("ready")
    began = launcher_mod._wall()
    run_steps(launcher, 1)
    advance(launcher, 45)
    assert launcher.load().stopped is None
    advance(launcher, 20)
    first = launcher.load().stopped
    assert first and first["reminded_at"] is None
    since = datetime.fromisoformat(first["since"].replace("Z", "+00:00")).timestamp()
    assert abs(since - began) <= 3
    advance(launcher, 1200)
    assert launcher.load().stopped == first
    assert not stop_pastes(launcher) and "Error" not in label_names(fake, card["id"])
    monkeypatch.setattr(launcher, "board_ready", board_ready)
    run_steps(launcher, 3)
    assert not stop_pastes(launcher) and "Error" not in label_names(fake, card["id"])
    advance(launcher, 105)
    assert not stop_pastes(launcher)
    advance(launcher, 20)
    assert len(stop_pastes(launcher)) == 1
    reminded = launcher.load().stopped
    assert reminded["since"] == first["since"] and reminded["reminded_at"]
    advance(launcher, 570)
    assert "Error" not in label_names(fake, card["id"])
    advance(launcher, 40)
    assert "Error" in label_names(fake, card["id"]) and len(stop_comments(fake, card)) == 1


@pytest.mark.parametrize("why", ["signal", "write", "harness"])
def test_no_stop_is_shown_in_a_board_outage_while_something_is_pending(project, fake, launchers, monkeypatch, why):
    """T§3.4: a waiting signal, a queued write or an open harness episode keep an outage from showing a stop."""
    launcher = launchers()
    working(project, fake, launcher)
    ten_minutes(launcher)
    monkeypatch.setattr(launcher, "board_ready", lambda cls: False)
    if why == "signal":
        instancestate.write_signal(project.paths, launcher.instance, launcher.task["id"], "waiting")
    elif why == "write":
        launcher.writes.append(launcher_mod.Write("prompt", "Go on."))
    else:
        launcher.harness_episode = {"op": "x", "excerpt": "", "seen_at": 0.0, "ready_since": None}
    launcher.tmux.show("ready")
    advance(launcher, 120)
    assert launcher.load().stopped is None and launcher.stopped_mono is None


def test_harness_prompt_under_an_unwritable_suspension_becomes_a_question(project, fake, launchers, monkeypatch):
    """T§3.5: a pending suspension that cannot be written does not turn a harness prompt into `Error`."""
    launcher = launchers()
    card = working(project, fake, launcher)
    monkeypatch.setattr(launcher, "can_write", lambda cls, queue=False: False)
    fake.user_label(card["id"], project.cfg.labels["hold"])
    run_steps(launcher, 7)
    assert launcher.load().suspend_requested is not None
    launcher.tmux.show("harness")
    run_steps(launcher, 2)
    launcher.tmux.show("ready")
    advance(launcher, 30)
    assert "Answer needed" in label_names(fake, card["id"]) and "Error" not in label_names(fake, card["id"])


def test_harness_prompt_ends_a_shown_stop(project, fake, launchers):
    """T§3.4: an agent that waits for an answer to its harness is not shown as stopped."""
    launcher = launchers()
    working(project, fake, launcher)
    ten_minutes(launcher)
    launcher.tmux.show("ready")
    advance(launcher, 65)
    assert launcher.load().stopped is not None
    launcher.tmux.show("harness")
    run_steps(launcher, 1)
    assert launcher.load().stopped is None
