"""Usage limits (agents technical §5.8; AF§12 test 11), harness prompts (agents T§9; AF§12 test 13), inactivity
(agents T§5.10) and Codex's prompts (AF§12 tests 15, 21, 22), in-process with a fake tmux and virtual time."""
import dataclasses
import json

import pytest

from kankan.refstore import card_ref
from kankan import boardsettings, dispatcher, instancestate, login
from kankan.cards import Record
from kankan.config import save_config
from tests.helpers import bind_project
from tests.launcher_fakes import make_launcher, release, run_steps

CLAUDE = "claude-opus55-medium"
CODEX = "codex-gpt61sol-high"


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch, virtual_time):
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=False, ready_settle_seconds=2,
                              wait_poll_seconds=5, poll_seconds=5, idle_ready_minutes=1, harness_ready_seconds=3)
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


def test_limit_sets_resume_label_and_stale_limit_ignored(project, fake, launchers):
    """A limit screen: ``limited`` (stalled) and `Resume <time>`; a prompt line then the ready screen below the
    message end the limit, remove the label and restore the state; kankan writes nothing because a limit ended. No
    new instance of the harness starts while one is limited. A stop pending 30 minutes posts `stoplimit-<task>`."""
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
    launcher.tmux.show("limit")
    instancestate.update_state(project.paths, launcher.instance, lambda state: setattr(state, "stop_requested", True))
    assert run_steps(launcher, 1805, seconds=1.0) is False
    stops = [c for c in fake.card_comments(card["id"]) if "kankan instance recover impl-claude-1 --kill" in c]
    assert len(stops) == 1 and "stop request pending for 30 minutes" in stops[0]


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
    run_steps(launcher, 50)
    assert "Error" not in label_names(fake, card["id"])
    run_steps(launcher, 15)
    assert "Error" in label_names(fake, card["id"])
    assert len([c for c in fake.card_comments(card["id"]) if "agent stopped without a signal" in c]) == 1

    slow = launchers("impl-claude-2")
    held = working(project, fake, slow, title="Held")
    fake.user_label(held["id"], project.cfg.labels["hold"])
    slow.tmux.show("ready")
    run_steps(slow, 10)
    assert slow.state == "suspending"
    run_steps(slow, 120)
    assert "Error" not in label_names(fake, held["id"])
    run_steps(slow, 70)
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
