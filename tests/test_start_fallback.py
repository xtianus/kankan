"""Assignment fallback when an agent does not start (assignment fallback F and T): the launcher counts its failed
starts in a row, the dispatcher pauses the instance's type in its phase, gives back the unbegun card another type may
take and posts alert A9. In-process launchers with a fake tmux and virtual time."""
import json

import pytest

from kankan import (admin, agents_up, alerts, boardsettings, clock, diag, dispatcher, instances, instancestate, login,
                    tmux_names)
from kankan.adapters import Classification
from kankan.config import save_config
from kankan.errors import KankanError
from kankan.launcher import Launcher
from kankan.refstore import card_ref, instance_ref
from kankan.tune import TUNE_DIR
from kankan.cards import Record
from tests.helpers import bind_project, write_settings
from tests.launcher_fakes import FakeTmux, make_launcher, release
from tests.launcher_helpers import wait_for

CLAUDE = "claude-opus55-medium"
CODEX = "codex-gpt61sol-high"
DEADLINE = "it was not ready before its startup deadline"


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch, virtual_time):
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=False, ready_settle_seconds=2,
                           wait_poll_seconds=5, poll_seconds=5)
    project.cfg.agents = {"phases": {phase: [{"type": CODEX, "max": 1}, {"type": CLAUDE, "max": 1}]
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


@pytest.fixture
def posted(monkeypatch):
    found = []
    monkeypatch.setattr(alerts, "post", lambda project, kind, text, instance=None: found.append(
        (kind, instance, text)) or True)
    return found


class Starts(list):
    def __call__(self, project, name):
        self.append(name)
        return True


def cycle(project, starts=None):
    return dispatcher.cycle(project, start=starts if starts is not None else Starts())


def record_of(project, card_id):
    value = project.refs.read(card_ref(card_id))
    return None if value is None else Record.from_blob(value.meta)


def set_threshold(project, value):
    write_settings(project.main_checkout, {"start_failure_threshold": value})


def stopped_instance(project, name="impl-codex-1", agent_type=CODEX, count=3, reason=DEADLINE):
    """An instance whose launcher is not running (between two supervisor restarts), with ``count`` failed starts."""
    instances.create(project, name, agent_type)
    instancestate.update_state(project.paths, name, lambda state: setattr(state, "start_failures", {
        "count": count, "since": "2026-12-12T10:00:00+00:00", "reason": reason, "reported": None}))


def launcher_of(project, made, name="impl-codex-1", agent_type=CODEX):
    launcher = make_launcher(project, name, harness=name.split("-")[1], agent_type=agent_type, state="starting")
    made.append(launcher)
    return launcher


def fail(launcher, reason=DEADLINE):
    with pytest.raises(KankanError):
        launcher.failed_start(reason)


def error_on(project, fake, card_id):
    return project.cfg.labels["error"] in fake.state["cards"][card_id]["idLabels"]


def failures(project, name="impl-codex-1"):
    return instancestate.load_state(project.paths, name).start_failures


# ---------------------------------------------------------------------- counting failed starts (T§2)

def test_failed_start_of_a_held_card_mentions_its_creator(project, fake, made):
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    launcher = launcher_of(project, made)
    launcher.task = {"card": card["id"], "id": "task-1"}
    fail(launcher)
    [text] = [c for c in fake.card_comments(card["id"]) if DEADLINE in c]
    assert error_on(project, fake, card["id"]) and text.count("@boardowner") == 1
    launcher.task = None


def test_failed_start_counts_and_keeps_since(project, made):
    launcher = launcher_of(project, made)
    fail(launcher, "the agent exited before it was ready")
    first = failures(project)
    instancestate.update_state(project.paths, launcher.instance,
                               lambda state: state.start_failures.update(reported=first["since"]))
    clock.sleep(30)
    fail(launcher)
    second = failures(project)
    assert second["count"] == 2
    assert second["since"] == first["since"] and second["reported"] == first["since"]
    assert second["reason"] == DEADLINE


def test_agent_ready_clears_the_count(project, made):
    launcher = launcher_of(project, made)
    fail(launcher)
    launcher.agent_ready()
    state = instancestate.load_state(project.paths, launcher.instance)
    assert state.start_failures is None and state.launcher_state == "idle"


def test_logged_out_deadline_is_no_failure(project, made, monkeypatch):
    launcher = launcher_of(project, made)
    fail(launcher)
    monkeypatch.setattr(login, "harness_out", lambda project, harness: True)
    launcher.agent = None
    launcher.start_deadline = clock.monotonic() - 1
    launcher.startup_step(Classification(state="unknown"))
    assert failures(project)["count"] == 1


def test_count_survives_a_new_launcher(project, made):
    launcher = launcher_of(project, made)
    fail(launcher)
    fail(launcher)
    again = Launcher(project, FakeTmux("codex"), launcher.instance)
    assert again.load().start_failures["count"] == 2


def test_up_start_and_recover_clear_the_count(project, made):
    """`kankan up` and `kankan start` (which runs `up`) clear the count in ``clear_stale``, for every instance, given
    up or not; `kankan instance recover`, with and without ``kill``, clears it too."""
    launcher = launcher_of(project, made)
    fail(launcher)
    release(project, launcher)
    agents_up.clear_stale(project, None)
    assert failures(project) is None
    for kill in (False, True):
        fail(launcher)
        assert failures(project)["count"] == 1
        admin.instance_recover(project, launcher.instance, kill=kill, tmux=None)
        assert failures(project) is None


# ---------------------------------------------------------------------- the paused type (T§4)

def test_not_starting_follows_the_threshold():
    state = instancestate.InstanceState(start_failures={"count": 2, "since": "x", "reason": DEADLINE})
    assert not dispatcher.not_starting(state, 3)
    assert dispatcher.not_starting(state, 2) and dispatcher.not_starting(state, 1)
    assert not dispatcher.not_starting(instancestate.InstanceState(), 1)


def test_idle_step_keeps_a_dead_not_starting_instance(project, posted):
    stopped_instance(project)
    report = cycle(project)
    assert "impl-codex-1" not in report.removed
    assert project.refs.read(instance_ref("impl-codex-1")) is not None


def test_idle_step_removes_it_once_the_count_is_cleared(project, posted):
    stopped_instance(project)
    cycle(project)
    admin.instance_recover(project, "impl-codex-1")
    report = cycle(project)
    assert "impl-codex-1" in report.removed
    assert project.refs.read(instance_ref("impl-codex-1")) is None


def test_recovery_restarts_a_cardless_not_starting_instance_unless_gave_up(project, posted):
    stopped_instance(project)
    stopped_instance(project, "impl-codex-2", count=1)
    starts = Starts()
    cycle(project, starts)
    assert starts == ["impl-codex-1"]  # the one below the threshold is an ordinary stopped instance
    instances.write_proc(project, "impl-codex-1", gave_up=True)
    starts = Starts()
    cycle(project, starts)
    assert starts == []
    assert project.refs.read(instance_ref("impl-codex-1")) is not None  # given up, the type stays paused


def test_threshold_changes_apply_next_cycle(project):
    """Lowered, the pause applies; raised above the count, it ends; set to 1, one failed start pauses the type
    (F§7 test 8)."""
    stopped_instance(project, count=2)

    def paused():
        return [view.not_starting for view in dispatcher.instance_views(project, {})] == [True]
    assert not paused()
    set_threshold(project, 2)
    assert paused()
    set_threshold(project, 5)
    assert not paused()
    instancestate.update_state(project.paths, "impl-codex-1", lambda state: state.start_failures.update(count=1))
    set_threshold(project, 1)
    assert paused()


def test_type_takes_cards_again_after_a_successful_start(project, fake, made, posted):
    """F§7 tests 2 and 3: while the Codex instance does not start, a card goes to Claude; once its agent started, the
    next card goes to Codex again (first in the order of `up`)."""
    launcher = launcher_of(project, made)
    for _ in range(3):
        fail(launcher)
    first = fake.add_card(project.cfg.lists["impl"], "First")
    cycle(project)
    assert record_of(project, first["id"]).holder_type == CLAUDE
    second = fake.add_card(project.cfg.lists["impl"], "Second")
    report = cycle(project)  # Claude busy with the first card, Codex paused
    assert record_of(project, second["id"]) is None
    assert report.reasons[second["id"]] == f"type {CODEX} not starting"
    launcher.agent_ready()
    cycle(project)
    assert record_of(project, second["id"]).holder == "impl-codex-1"


def test_status_row_shows_agent_not_starting(project, capsys):
    stopped_instance(project)
    data = diag.status(project)
    row = next(phase for phase in data["phases"] if phase["phase"] == "impl")["instances"][0]
    assert {"kind": "agent not starting", "since": "2026-12-12T10:00:00+00:00"} in row["blocked"]
    assert "blocked: agent not starting since 2026-12-12" in diag.status_text(data)


# ---------------------------------------------------------------------- giving back the card and alert A9 (T§3, T§5)

def a9(short=None, begun=False, kept=False):
    """The problem text of F§5 for impl-codex-1, with its variant."""
    head = ("the agent of impl-codex-1 failed to start 3 times in a row: it was not ready before its startup "
            "deadline. ")
    tail = f"{CODEX} takes no card in implementation until impl-codex-1 starts its agent."
    if short is None:
        return head + tail
    if begun:
        return head + f"Card {short}, which it had begun, stays with it; " + tail
    if kept:
        return head + f"Card {short} stays with it because only {CODEX} may take it; " + tail
    return head + f"Card {short} was given back to the queue; " + tail


def held_card(project, fake, held="assigned", labels=(), holder="impl-codex-1", holder_type=CODEX):
    raw = fake.add_card(project.cfg.lists["impl"], "Task")
    for name in labels:
        found = [label for label in fake.state["labels"].values() if label["name"] == name]
        label = found[0] if found else fake.add_label(project.cfg.board_id, name, "orange")
        fake.user_label(raw["id"], label["id"])
    record = Record(card=raw["id"], short=raw["shortLink"], stage="impl", holder=holder, holder_type=holder_type,
                    assignment="a" * 16, held=held, kind="task")
    project.refs.create(card_ref(raw["id"]), project.refs.write_blob(record.to_dict()))
    return raw


def label_id(fake, name):
    return next(label["id"] for label in fake.state["labels"].values() if label["name"] == name)


def a9s(posted):
    return [(instance, text) for kind, instance, text in posted if kind == "start_failing"]


def events(project, name):
    from kankan import auditlog
    return [entry for entry in auditlog.read(project.paths) if entry.get("event") == name]


def test_soft_assigned_card_is_released_and_a9_says_given_back(project, fake, posted):
    stopped_instance(project)
    raw = held_card(project, fake)
    report = cycle(project)
    record = record_of(project, raw["id"])
    assert record.holder_type == CLAUDE and record.holder == "impl-claude-1"  # dispatched in the same cycle
    assert raw["id"] in [a.card for a in report.assignments]
    assert fake.card_comments(raw["id"]) == [] and fake.state["cards"][raw["id"]]["idLabels"] == []
    assert a9s(posted) == [("impl-codex-1", a9(raw["shortLink"]))]
    [released] = events(project, "assignment_released_not_starting")
    assert released["instance"] == "impl-codex-1" and released["card"] == raw["id"] and released["count"] == 3


def test_label_restricted_card_is_kept_and_a9_says_stays(project, fake, posted):
    stopped_instance(project)
    raw = held_card(project, fake, labels=[CODEX])
    cycle(project)
    cycle(project)
    assert record_of(project, raw["id"]).holder == "impl-codex-1"
    assert a9s(posted) == [("impl-codex-1", a9(raw["shortLink"], kept=True))]
    assert len(events(project, "assignment_kept_not_starting")) == 1  # once per episode


def test_kept_card_released_after_label_removed_without_second_a9(project, fake, posted):
    stopped_instance(project)
    raw = held_card(project, fake, labels=[CODEX])
    cycle(project)
    fake.user_label(raw["id"], label_id(fake, CODEX), add=False)
    cycle(project)
    assert record_of(project, raw["id"]).holder_type == CLAUDE
    assert len(a9s(posted)) == 1


def test_item_ticked_meanwhile_keeps_the_card(project, fake, posted, monkeypatch):
    name = "review-codex-1"
    stopped_instance(project, name)
    raw = fake.add_card(project.cfg.lists["review"], "Task")
    record = Record(card=raw["id"], short=raw["shortLink"], stage="review", holder=name, holder_type=CODEX,
                    assignment="a" * 16, held="assigned", kind="task")
    project.refs.create(card_ref(record.card), project.refs.write_blob(record.to_dict()))
    checklist = project.trello.create_checklist(record.card, "Workflow")
    item = project.trello.create_check_item(checklist.id, "only use codex for review", checked=False)
    original = dispatcher.recover

    def recover_then_tick(*args, **kwargs):
        fake.user_tick_check_item(record.card, item.id)
        return original(*args, **kwargs)
    monkeypatch.setattr(dispatcher, "recover", recover_then_tick)
    cycle(project)
    assert record_of(project, record.card).holder == name
    [(instance, text)] = a9s(posted)
    assert instance == name
    assert f"Card {record.short} stays with it because only {CODEX} may take it" in text


def test_new_restricting_label_after_snapshot_keeps_the_card(project, fake, posted, monkeypatch):
    stopped_instance(project)
    raw = held_card(project, fake)
    original = dispatcher.recover

    def recover_then_create_label(*args, **kwargs):
        label = fake.add_label(project.cfg.board_id, CODEX, "orange")
        fake.user_label(raw["id"], label["id"])
        return original(*args, **kwargs)

    monkeypatch.setattr(dispatcher, "recover", recover_then_create_label)
    cycle(project)
    assert record_of(project, raw["id"]).holder == "impl-codex-1"
    assert a9s(posted) == [("impl-codex-1", a9(raw["shortLink"], kept=True))]


@pytest.mark.parametrize("reset", ["ready", "recover"])
def test_cleared_episode_cannot_release_the_card(project, fake, made, posted, monkeypatch, reset):
    launcher = launcher_of(project, made)
    for _ in range(3):
        fail(launcher)
    raw = held_card(project, fake)
    original = dispatcher.release_unsent

    def clear_then_release(*args, **kwargs):
        if reset == "ready":
            launcher.agent_ready()
        else:
            admin.instance_recover(project, launcher.instance)
        return original(*args, **kwargs)

    monkeypatch.setattr(dispatcher, "release_unsent", clear_then_release)
    cycle(project)
    assert failures(project) is None
    assert record_of(project, raw["id"]).holder == launcher.instance
    assert a9s(posted) == []


@pytest.mark.tmux
def test_recover_closes_given_up_session_and_frees_capacity(project, fake, posted, tmux_server):
    name = "impl-codex-1"
    stopped_instance(project)
    workdir = str(project.paths.repo)
    session = tmux_names.session_name(project.settings, project.paths.project, name)
    tmux_server.new_session(session, workdir, ["sleep", "600"])
    tmux_server.set_option(session, tmux_names.REPO_OPTION, workdir)
    instances.write_proc(project, name, gave_up=True, tmux_session=session)
    raw = fake.add_card(project.cfg.lists["impl"], "Codex task")
    label = fake.add_label(project.cfg.board_id, CODEX, "orange")
    fake.user_label(raw["id"], label["id"])

    admin.instance_recover(project, name, tmux=tmux_server)
    assert not tmux_server.has_session(session)
    assert not instances.read_proc(project, name).get("gave_up")
    assert name in dispatcher.cycle(project, start=Starts(), tmux=tmux_server).removed
    cycle(project)
    assert record_of(project, raw["id"]).holder_type == CODEX


def test_activation_race_leaves_the_record(project, fake, posted, monkeypatch):
    """The launcher activates the card after the cycle's records were read: ``release_unsent`` finds the record
    changed, and A9 reports the begun card."""
    stopped_instance(project)
    raw = held_card(project, fake)
    original = dispatcher.recover

    def recover_then_activate(project, *args, **kwargs):
        value = project.refs.read(card_ref(raw["id"]))
        active = Record.from_blob(value.meta).evolve(held="active")
        project.refs.update(card_ref(raw["id"]), project.refs.write_blob(active.to_dict()), value.oid)
        return original(project, *args, **kwargs)
    monkeypatch.setattr(dispatcher, "recover", recover_then_activate)
    cycle(project)
    record = record_of(project, raw["id"])
    assert record.holder == "impl-codex-1" and record.held == "active"
    assert a9s(posted) == [("impl-codex-1", a9(raw["shortLink"], begun=True))]


def test_active_record_untouched_and_a9_says_begun(project, fake, posted):
    stopped_instance(project)
    raw = held_card(project, fake, held="active")
    cycle(project)
    record = record_of(project, raw["id"])
    assert record.holder == "impl-codex-1" and record.held == "active" and record.assignment == "a" * 16
    assert a9s(posted) == [("impl-codex-1", a9(raw["shortLink"], begun=True))]


def test_cardless_instance_posts_a9_without_card_sentence(project, posted):
    stopped_instance(project)
    cycle(project)
    assert a9s(posted) == [("impl-codex-1", a9())]


def test_a9_once_per_episode_across_cycles_and_a_restart(project, fake, posted):
    stopped_instance(project)
    held_card(project, fake)
    cycle(project)
    instancestate.update_state(project.paths, "impl-codex-1",
                               lambda state: instancestate.count_start_failure(state, DEADLINE, "2026-12-12T11:00Z"))
    cycle(project)  # a new Cycle over the same files, as after a dispatcher restart
    assert len(a9s(posted)) == 1
    assert failures(project)["reported"] == "2026-12-12T10:00:00+00:00"
    # a new episode: the agent started, then failed three times again
    instancestate.update_state(project.paths, "impl-codex-1", lambda state: setattr(state, "start_failures", None))
    for _ in range(3):
        instancestate.update_state(project.paths, "impl-codex-1", lambda state: instancestate.count_start_failure(
            state, DEADLINE, "2026-12-12T12:00:00+00:00"))
    cycle(project)
    assert len(a9s(posted)) == 2


# ---------------------------------------------------------------------- end to end (T§8 integration)

@pytest.fixture
def real_project(git_repo, fake_trello, monkeypatch):
    """Real time, for the supervisor, launcher and fake agent processes."""
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=False, ready_settle_seconds=1,
                           wait_poll_seconds=5, poll_seconds=5, start_failure_threshold=2)
    project.cfg.agents = {"phases": {phase: [{"type": CODEX, "max": 1}, {"type": CLAUDE, "max": 1}]
                                     for phase in ("analysis", "impl", "review", "integration")}}
    save_config(project.paths, project.cfg)
    (project.main_checkout / TUNE_DIR / "agents.json").write_text(json.dumps({"codex": {"start_timeout_seconds": 2}}))
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "ok")
    return project


@pytest.mark.tmux
@pytest.mark.slow
def test_never_ready_agent_falls_back_to_other_type(real_project, fake_trello, tmux_server, agent_path, tmp_path,
                                                    monkeypatch, posted):
    """F§7 test 1 with real processes: the Codex agent (first in the order of `up`) never shows a screen kankan
    knows; after two failed starts its card goes to Claude, which activates it; the Codex instance is shown
    `blocked: agent not starting` and A9 is posted once."""
    project = real_project
    monkeypatch.setenv("KANKAN_SCREEN_POLL", "0.2")
    scenarios = tmp_path / "scenarios"
    scenarios.mkdir()
    (scenarios / "impl-codex-1.json").write_text(json.dumps({"start_screen": "unknown"}))
    (scenarios / "impl-claude-1.json").write_text(json.dumps({"steps": [{"screen": "working", "sleep": 1}]}))
    tmux_server.run(["start-server"], check=False)
    monkeypatch.setenv("FAKE_AGENT_SCENARIO_DIR", str(scenarios))
    card = fake_trello.add_card(project.cfg.lists["impl"], "Real task")

    def start(project, name):
        return dispatcher.start_instance(project, name, tmux_server)
    dispatcher.cycle(project, start=start)
    assert record_of(project, card["id"]).holder == "impl-codex-1"

    def activated_by_claude():
        dispatcher.cycle(project, start=start)
        record = record_of(project, card["id"])
        return record is not None and record.holder == "impl-claude-1" and record.held == "active"
    assert wait_for(activated_by_claude, timeout=90, interval=1.0)
    dispatcher.cycle(project, start=start)
    row = next(row for phase in diag.status(project)["phases"] if phase["phase"] == "impl"
               for row in phase["instances"] if row["instance"] == "impl-codex-1")
    assert [blocked["kind"] for blocked in row["blocked"]] == ["agent not starting"]
    assert [instance for instance, _ in a9s(posted)] == ["impl-codex-1"]
    assert f"Card {card['shortLink']} was given back to the queue" in a9s(posted)[0][1]
