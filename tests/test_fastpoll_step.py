"""The fast step of the fast-poll window (fast-poll T§5, T§7; fast-poll F§9 tests 5, 6, 9 and 10), its callers (the
dispatcher's sleep loop, the launcher's fallback duties) and ``controlcards.ticks(only=)``. Also the title indicator
through both callers (fast-poll-indicator F§3 checks 2, 4 and 5)."""
import json
import types

import pytest

from kankan import (boardsettings, checklists, controlcards, dispatcher, fastpoll, fastpoll_titles, gitutil, ibranches,
                    launcher, login, prefix, turbo)
from kankan.boardreader import LIVE
from kankan.errors import KankanError, Status
from tests.helpers import bind_project, dispatcher_actor, write_settings
from tests.test_controlcards import commit_on
from tests.test_fastpoll import renames, title_of

WINDOW = 30
FAST = 3


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch, fast_poll_seconds=FAST, fast_window_seconds=WINDOW)
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "ok")
    return project


@pytest.fixture
def fake(fake_trello):
    return fake_trello


class Clock:
    """A controllable wall clock for ``kankan.fastpoll`` and ``kankan.fastpoll_titles`` (the server dates of the fake
    stay real, so an action's age is about 0)."""

    def __init__(self, monkeypatch):
        import time
        self.offset = 0.0
        self._real = time.time
        wall = types.SimpleNamespace(time=lambda: self._real() + self.offset)
        monkeypatch.setattr(fastpoll, "time", wall)
        monkeypatch.setattr(fastpoll_titles, "time", wall)

    def advance(self, seconds):
        self.offset += seconds


@pytest.fixture
def clock(monkeypatch):
    return Clock(monkeypatch)


def kankan_cards(project):
    snap = project.board.snapshot(LIVE)
    kankan = project.cfg.lists["kankan"]
    return [c for c in snap.cards.values() if c.list_id == kankan and not c.closed]


def observe(project):
    fastpoll.observe(project, kankan_cards(project))


def control_card(project, branch="cms"):
    """An owned branch with work pending and its control card; returns (actor, card ID)."""
    repo = project.paths.repo
    default = project.cfg.integration_branch
    assert ibranches.create(project.refs, branch, gitutil.rev(repo, f"refs/heads/{default}"), [])
    commit_on(repo, branch, f"{branch} work", "Kankan-Card: Ab12Cd34")
    commit_on(repo, default, f"{default} work")
    actor = dispatcher_actor(project)
    controlcards.run(project, project.board.snapshot(LIVE), actor)
    return actor, controlcards.load(project.paths)["cards"][branch]


def member_tick(project, fake, card_id, name, ticked=True):
    item = checklists.find(project.board.card(card_id, LIVE), checklists.KANKAN, name)
    fake.user_tick_check_item(card_id, item.id, ticked)


def ticked(project, card_id):
    return [item.name for item in checklists.items(project.board.card(card_id, LIVE), checklists.KANKAN)
            if item.state == "complete"]


def prime(project, clock):
    """The first activity read only places the cursor: every later action counts."""
    observe(project)
    clock.advance(FAST + 1)


def board_reads(fake, kind):
    return [path for _, path in fake.requests if path.startswith(f"/1/boards/") and path.endswith(kind)]


def activity_reads(fake):
    return [p for m, p, q in fake.request_params if m == "GET" and p.endswith("/actions")
            and p.startswith("/1/boards/") and "updateCheckItemStateOnCard" in q.get("filter", "")]


def test_step_without_windows_sends_no_request(project, fake):
    before = len(fake.requests)
    fastpoll.step(project, dispatcher_actor(project))
    assert len(fake.requests) == before


def test_f9_5_control_tick_handled_within_one_fast_step_and_untick_does_not_extend(project, fake, clock):
    """F§9 test 5: the first tick opens the window at the usual pace; the second is handled by one fast step; kankan's
    untick leaves the window to close 30 s after the member's last tick."""
    actor, card_id = control_card(project)
    default = project.cfg.integration_branch
    update, merge = controlcards.items(default)
    prime(project, clock)
    member_tick(project, fake, card_id, update)
    observe(project)  # the usual pace notices it and opens the window
    assert [w.card_id for w in fastpoll.windows(project)] == [card_id]
    controlcards.run(project, project.board.snapshot(LIVE), actor)  # the cycle handles `Update from` and unticks it
    assert ticked(project, card_id) == []
    clock.advance(10)
    member_tick(project, fake, card_id, merge)
    clock.advance(FAST)
    fastpoll.step(project, actor)  # one fast step handles it
    requests = [c for c in fake.state["cards"].values() if c["name"] == f"Merge branch cms into {default}"]
    assert len(requests) == 1 and ticked(project, card_id) == []
    (window,) = fastpoll.windows(project)
    # kankan's own untick (made after the step noticed the tick) is not activity: another read leaves the expiry
    clock.advance(FAST + 1)
    observe(project)
    assert fastpoll.windows(project) == [window]
    clock.advance(WINDOW)
    assert fastpoll.windows(project) == []


def test_f9_6_control_card_moved_to_done_closes_its_window(project, fake, clock):
    actor, card_id = control_card(project)
    update, _ = controlcards.items(project.cfg.integration_branch)
    prime(project, clock)
    member_tick(project, fake, card_id, update)
    observe(project)
    assert len(fastpoll.windows(project)) == 1
    clock.advance(FAST + 1)
    repo, default = project.paths.repo, project.cfg.integration_branch
    gitutil.out(repo, ["update-ref", f"refs/heads/{default}", gitutil.rev(repo, "refs/heads/cms")])
    controlcards.run(project, project.board.snapshot(LIVE), actor)
    assert fake.state["cards"][card_id]["idList"] == project.cfg.lists["done"]
    fastpoll.step(project, actor)
    assert fastpoll.windows(project) == []


@pytest.mark.parametrize("how", ["move", "archive", "delete"])
def test_f9_6_card_leaving_the_kankan_list_loses_its_window(project, fake, clock, how):
    actor, card_id = control_card(project)
    update, _ = controlcards.items(project.cfg.integration_branch)
    prime(project, clock)
    member_tick(project, fake, card_id, update)
    observe(project)
    assert len(fastpoll.windows(project)) == 1
    clock.advance(FAST + 1)
    if how == "move":
        fake.user_move(card_id, project.cfg.lists["impl"])
    elif how == "archive":
        fake.user_archive(card_id)
    else:
        fake.user_delete(card_id)
    observe(project)
    assert fastpoll.windows(project) == []


def test_f9_9_failure_backs_off_and_the_window_still_expires(project, fake, clock):
    actor, card_id = control_card(project)
    update, merge = controlcards.items(project.cfg.integration_branch)
    prime(project, clock)
    member_tick(project, fake, card_id, update)
    observe(project)
    assert len(fastpoll.windows(project)) == 1
    clock.advance(FAST + 1)
    fake.inject("GET", r"/1/boards/[^/]+$", "503", times=50)
    fake.inject("GET", r"/1/boards/[^/]+/actions", "503", times=50)
    fastpoll.step(project, actor)
    assert fastpoll.backing_off(project)
    sent = len(fake.requests)
    clock.advance(FAST + 1)
    fastpoll.step(project, actor)  # still backing off: no fast check
    assert len(fake.requests) == sent
    clock.advance(WINDOW)  # no check succeeded, the window still closes 30 s after the last activity
    assert fastpoll.windows(project) == []


def test_f9_9_a_429_waits_and_sends_no_fast_check_meanwhile(project, fake, clock):
    actor, card_id = control_card(project)
    update, _ = controlcards.items(project.cfg.integration_branch)
    prime(project, clock)
    member_tick(project, fake, card_id, update)
    observe(project)
    clock.advance(FAST + 1)
    fake.inject("GET", r"/1/boards/[^/]+$", "429", times=50)
    fastpoll.step(project, actor)
    assert fastpoll.backing_off(project)
    sent = len(fake.requests)
    fastpoll.step(project, actor)
    assert len(fake.requests) == sent


def test_f9_10_all_windows_cost_one_snapshot_and_one_activity_read(project, fake, clock, monkeypatch):
    from kankan import boardconfig
    actor, first = control_card(project, "cms")
    _, second = control_card(project, "cms2")
    kankan = project.cfg.lists["kankan"]
    setting_ids = []
    for title in boardconfig.TITLES.values():
        card = fake.add_card(kankan, title)
        setting_ids.append(card["id"])
        fake.add_checklist(card["id"], "x", ["item"]) if hasattr(fake, "add_checklist") else None
    prime(project, clock)
    for card_id in [first, second] + setting_ids:
        fake.user_comment(card_id, "hello")
    observe(project)
    assert len(fastpoll.windows(project)) == 2 + len(setting_ids)
    # the board reader's cache, which the tests switch off, is what shares one snapshot between the step and the
    # settings read at the fast interval
    monkeypatch.delenv("KANKAN_TEST_NO_CACHE", raising=False)
    polls = []
    real_poll = boardsettings.poll
    monkeypatch.setattr(boardsettings, "poll", lambda project, interval=None, **kwargs: polls.append(interval) or real_poll(
        project, interval=interval, **kwargs))
    clock.advance(FAST + 1)
    before_activity = len(activity_reads(fake))
    before = len(fake.requests)
    fastpoll.step(project, actor)
    new = [path for _, path in fake.requests[before:]]
    boards = [p for p in new if p == f"/1/boards/{project.cfg.board_id}"]
    assert polls == [turbo.poll_interval(project, "fast_poll_seconds")]  # the settings read ran at the effective interval
    assert len(boards) <= 1  # one snapshot (none when the cache is fresh enough) for the step and the settings read
    assert len(activity_reads(fake)) - before_activity == 1


def test_fast_step_swallows_transient_errors_and_reraises_others(project, monkeypatch):
    actor = dispatcher_actor(project)

    def failing(status):
        def step(project, actor):
            raise KankanError(status, "boom")
        return step

    monkeypatch.setattr(fastpoll, "step", failing(Status.NETWORK_ERROR))
    dispatcher._fast_step(project, actor)
    monkeypatch.setattr(fastpoll, "step", failing(Status.TRELLO_ERROR))
    dispatcher._fast_step(project, actor)
    monkeypatch.setattr(fastpoll, "step", failing(Status.CONFIG_ERROR))
    with pytest.raises(KankanError):
        dispatcher._fast_step(project, actor)


def test_dispatcher_loop_runs_the_fast_step_every_interval_and_stops_at_once(project, monkeypatch, git_repo):
    """The sleep loop between two cycles runs the fast step every ``fast_poll_seconds`` and ends on a stop
    request."""
    from kankan import dispatcherstate
    state = {"now": 0.0, "cycles": 0, "steps": []}
    monkeypatch.setattr(dispatcher.time, "monotonic", lambda: state["now"])

    def sleep(seconds):
        state["now"] += seconds
        if state["now"] >= 50:  # the second wait: a stop request
            dispatcherstate.update(project.paths, lambda s: setattr(s, "stop_requested", True))

    monkeypatch.setattr(dispatcher.time, "sleep", sleep)

    def cycle(project, actor):
        state["cycles"] += 1

    monkeypatch.setattr(dispatcher, "cycle", cycle)
    monkeypatch.setattr(dispatcher, "_fast_step", lambda project, actor: state["steps"].append(state["now"]))
    monkeypatch.setattr(dispatcher, "occupy_lease", lambda project: dispatcher_actor(project))
    wait = project.settings.get("wait_poll_seconds")
    dispatcher.main(str(git_repo))
    # a fast step about every FAST seconds inside the wait between two cycles
    assert state["cycles"] >= 1 and state["steps"]
    gaps = [round(b - a) for a, b in zip(state["steps"], state["steps"][1:])]
    effective_fast = turbo.poll_interval(project, "fast_poll_seconds")
    assert min(gaps, default=effective_fast) == effective_fast
    assert state["now"] < 50 + 1  # stopped at once when the request arrived


def test_launcher_fallback_duties_use_the_fast_interval_during_a_settings_window(project, monkeypatch):
    seen = []
    monkeypatch.setattr(login, "dispatcher_alive", lambda paths: False)
    monkeypatch.setattr(boardsettings, "poll", lambda project, interval=None: seen.append(interval))
    stub = types.SimpleNamespace(project=project, next_duties=0.0, last_duties=0.0, pane=None, tmux=None, coordinator=None,
                                 setting=project.settings.get, log=lambda *a, **k: None)
    now = [100.0]
    normal = project.settings.get("settings_poll_seconds")
    monkeypatch.setattr(launcher.clock, "monotonic", lambda: now[0])
    monkeypatch.setattr(fastpoll, "settings_interval", lambda project: normal)
    launcher.Launcher.fallback_duties(stub)  # type: ignore[arg-type]
    assert stub.next_duties == 100.0 + normal
    monkeypatch.setattr(fastpoll, "settings_interval", lambda project: FAST)
    now[0] += FAST
    launcher.Launcher.fallback_duties(stub)  # type: ignore[arg-type]
    assert stub.next_duties == now[0] + FAST
    assert len(seen) == 2


# ------------------------------------------------------------ the title indicator (fast-poll-indicator F§3, T§5)

FIRE = prefix.FAST_POLL
PATHS = ["dispatcher", "launcher"]


def open_window(project, fake, clock, card_id):
    """A member's comment opens the card's window, and with it the indicator."""
    original = title_of(fake, card_id)
    prime(project, clock)
    fake.user_comment(card_id, "hello")
    observe(project)
    assert title_of(fake, card_id) == FIRE + original
    return original


def title_pass(path, project, monkeypatch):
    """One pass of the dispatcher's fast step, or of a launcher's fallback duties while no dispatcher runs."""
    if path == "dispatcher":
        dispatcher._fast_step(project, dispatcher_actor(project))
        return
    monkeypatch.setattr(login, "dispatcher_alive", lambda paths: False)
    monkeypatch.setattr(boardsettings, "poll", lambda project, interval=None: None)
    stub = types.SimpleNamespace(project=project, next_duties=0.0, last_duties=0.0, pane=None, tmux=None, coordinator=None,
                                 setting=project.settings.get, log=lambda *a, **k: None)
    launcher.Launcher.fallback_duties(stub)  # type: ignore[arg-type]


def test_ac2_overlapping_windows_each_remove_their_own_indicator(project, fake, clock):
    actor, control = control_card(project)
    setting = fake.add_card(project.cfg.lists["kankan"], "Review Agents")["id"]
    control_title = title_of(fake, control)
    open_window(project, fake, clock, setting)
    clock.advance(10)
    fake.user_comment(control, "hello")
    observe(project)
    assert title_of(fake, setting) == FIRE + "Review Agents"
    assert title_of(fake, control) == FIRE + control_title
    clock.advance(WINDOW - 10 + 1)  # the setting card's window has expired, the control card's has not
    fastpoll.step(project, actor)
    assert title_of(fake, setting) == "Review Agents"
    assert title_of(fake, control) == FIRE + control_title
    clock.advance(10)
    assert fastpoll.windows(project) == []
    fastpoll.step(project, actor)  # no window is open: the due title work still runs
    assert title_of(fake, control) == control_title


def test_ac4_a_fire_of_the_user_survives_cleanup(project, fake, clock):
    actor, card_id = control_card(project)
    mine = FIRE + title_of(fake, card_id)
    fake.user_rename(card_id, mine)
    assert open_window(project, fake, clock, card_id) == mine
    clock.advance(WINDOW + 1)
    fastpoll.step(project, actor)
    assert title_of(fake, card_id) == mine
    fastpoll.step(project, actor)
    assert renames(fake, card_id) == [FIRE + mine, mine]


@pytest.mark.parametrize("backed_off", [False, True])
@pytest.mark.parametrize("path", PATHS)
def test_ac5_the_final_windows_expiry_cleans_up_on_both_paths(project, fake, clock, monkeypatch, path, backed_off):
    actor, card_id = control_card(project)
    original = open_window(project, fake, clock, card_id)
    clock.advance(WINDOW + 1)
    if backed_off:
        fastpoll.failed(project, KankanError(Status.NETWORK_ERROR, "down"))
        assert fastpoll.backing_off(project)
    assert fastpoll.windows(project) == []
    reads = len(activity_reads(fake))
    title_pass(path, project, monkeypatch)
    assert title_of(fake, card_id) == original
    assert len(activity_reads(fake)) == reads


@pytest.mark.parametrize("path", PATHS)
def test_ac5_an_outage_across_expiry_is_retried_until_the_indicator_is_gone(project, fake, clock, monkeypatch, path):
    actor, card_id = control_card(project)
    original = open_window(project, fake, clock, card_id)
    clock.advance(WINDOW + 1)
    fake.inject("GET", r"/1/cards/", "503", times=100)
    fake.inject("PUT", r"/1/cards/", "503", times=100)
    title_pass(path, project, monkeypatch)
    assert title_of(fake, card_id) == FIRE + original
    sent = len(fake.requests)
    title_pass(path, project, monkeypatch)  # the retry has its own deadline: nothing before it
    assert len(fake.requests) == sent
    fake.faults.clear()
    clock.advance(project.settings.get("poll_seconds") + 1)
    title_pass(path, project, monkeypatch)
    assert title_of(fake, card_id) == original


def test_ac5_a_window_opening_before_the_cleanup_retry_keeps_one_indicator(project, fake, clock):
    write_settings(project.main_checkout, {"poll_seconds": 5})  # the retry comes while the new window is open
    actor, card_id = control_card(project)
    original = open_window(project, fake, clock, card_id)
    clock.advance(WINDOW + 1)
    fake.inject("PUT", r"/1/cards/", "503", times=100)
    fastpoll.step(project, actor)
    assert title_of(fake, card_id) == FIRE + original
    fake.faults.clear()
    fake.user_comment(card_id, "again")
    observe(project)
    assert [w.card_id for w in fastpoll.windows(project)] == [card_id]
    clock.advance(6)
    fastpoll.step(project, actor)
    assert title_of(fake, card_id) == FIRE + original
    clock.advance(WINDOW + 1)
    fastpoll.step(project, actor)
    assert title_of(fake, card_id) == original


def test_check_windows_backs_off_on_observation_error(project, monkeypatch):
    def refused(*args, **kwargs):
        raise KankanError(Status.CONFIG_ERROR, "activity refused")

    monkeypatch.setattr(fastpoll, "observe", refused)
    fastpoll._check_windows(project, dispatcher_actor(project))
    assert fastpoll.backing_off(project)


def test_global_commands_fast_check_and_transient_backoff(project, monkeypatch):
    from kankan import globalcommands

    window = fastpoll.Window("global", fastpoll.GLOBAL_COMMANDS, "Global Commands", 9999999999)
    monkeypatch.setattr(fastpoll, "observe", lambda *args: None)
    monkeypatch.setattr(fastpoll, "windows", lambda *args: [window])
    calls = []

    def failing_run(*args):
        calls.append(True)
        raise KankanError(Status.NETWORK_ERROR, "offline")

    monkeypatch.setattr(globalcommands, "run", failing_run)
    fastpoll._check_windows(project, dispatcher_actor(project))
    assert calls == [True]
    assert fastpoll.backing_off(project)


@pytest.mark.parametrize("status", [401, 403])
def test_discovery_refusal_preserves_comment_trigger(project, fake, clock, status):
    from kankan import boardconfig

    card = fake.add_card(project.cfg.lists["kankan"], next(iter(boardconfig.TITLES.values())))
    fake.inject("GET", r"/1/boards/[^/]+/plugins$", str(status), times=10)
    fastpoll.observe(project, project.board.snapshot(LIVE))
    assert fastpoll._load(project)["plugins_unsupported_logged"]
    clock.advance(FAST + 1)
    fake.user_comment(card["id"], "hello")
    fastpoll.observe(project, project.board.snapshot(LIVE))
    assert card["id"] in {window.card_id for window in fastpoll.windows(project)}


@pytest.mark.parametrize(("wait", "settings"), [(20, 40), (40, 20)])
def test_activity_read_caps_fast_interval_at_ordinary_cadence(project, fake, clock, wait, settings, monkeypatch):
    from kankan import boardconfig

    now = clock._real()
    monkeypatch.setattr(clock, "_real", lambda: now)
    write_settings(project.main_checkout, {
        "turbo_mode": False, "fast_poll_seconds": 100, "wait_poll_seconds": wait, "settings_poll_seconds": settings,
    })
    card = fake.add_card(project.cfg.lists["kankan"], next(iter(boardconfig.TITLES.values())))
    fake.user_comment(card["id"], "before the first read", date="2020-01-01T00:00:00.000Z")
    observe(project)
    reads = len(activity_reads(fake))

    fake.user_comment(card["id"], "hello")
    clock.advance(min(wait, settings) - 1)
    observe(project)
    assert len(activity_reads(fake)) == reads
    assert fastpoll.windows(project) == []

    clock.advance(2)
    observe(project)
    assert len(activity_reads(fake)) == reads + 1
    assert card["id"] in {window.card_id for window in fastpoll.windows(project)}
