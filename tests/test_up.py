"""`kankan up` of version 0.2 (agents technical §7.1; agents functional §12 test 1): validation, saving the
configuration, the setting cards' seeds, stale stop requests and give-ups cleared, and the dispatcher started once
by parallel `up` commands."""
import json
import os
import sys
import threading

import pytest

from kankan.config import atomic_write_json
from kankan.errors import KankanError, Status
from kankan.refstore import INSTANCE_PREFIX
from kankan import agents_up, alerts, boardconfig, boardsettings, build, dispatcherstate, instances, instancestate, tmux_names
from kankan import dispatcher, messages, usage
from kankan import diag, settings_setup
from kankan.config import discover, file_lock, load_config
from kankan.project import Project
from tests.helpers import NoTmux
from tests.launcher_helpers import wait_for
from tests.helpers import bind_project, checklist_types, write_settings

OPUS_HIGH = "claude-opus55-high"
OPUS = "claude-opus55-medium"
CODEX = "codex-gpt61sol-high"
SONNET = "claude-sonnet5-medium"
FULL = [f"analysis={OPUS_HIGH}", f"impl={OPUS}:3,{CODEX}:2", f"review={CODEX}", f"integration={SONNET}",
        f"teamreview={CODEX}"]


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    return bind_project(git_repo, fake_trello, monkeypatch, normalization=False)


class Seams:
    """``up``'s dispatcher start and wait, recorded instead of run."""

    def __init__(self, ready=(), failed=()):
        self.starts = 0
        self.waits = []
        self.result = (list(ready), list(failed))

    def start(self, project, tmux):
        self.starts += 1
        return True

    def wait(self, project, before, tmux, **kwargs):
        self.waits.append(before)
        return self.result


def run_up(project, items, seams=None, **kwargs):
    seams = seams or Seams()
    return agents_up.up(Project.open(project.paths.repo), items, tmux=NoTmux(), start=seams.start, wait=seams.wait,
                        **kwargs)


def saved(project):
    return load_config(discover(project.paths.repo)).agents


def setting_cards(fake, project):
    return {card["name"]: card for card in fake.state["cards"].values()
            if card["idList"] == project.cfg.lists["kankan"] and not card["closed"]}


def test_up_announces_each_step_and_card_in_order(project):
    lines = []
    report = run_up(project, FULL, say=lines.append)
    assert lines[:5] == [
        "kankan up: checking the agent configuration...",
        "checking this kankan installation...",
        "checking harnesses (claude, codex)...",
        "saving the agent configuration",
        "updating the setting cards on the board...",
    ]
    cards = [boardconfig.TITLES[key] for key in boardconfig.KEYS]
    assert lines[5::2] == [f"creating card {title} in the kankan list..." for title in cards]
    reports = lines[6::2]
    assert [line.split(": created with ")[0] for line in reports] == cards
    assert report["settings"] == reports
    lines.clear()
    run_up(project, [], say=lines.append, announced=True)
    assert lines == [
        "checking this kankan installation...",
        "checking harnesses (claude, codex)...",
        "saving the agent configuration",
        "updating the setting cards on the board...",
    ]


def test_up_validation_errors(project, fake_trello, monkeypatch):
    """Agents F§12 test 1: invalid types, two types of one harness in a phase, a maximum below 1, an unknown phase,
    the first `up` without the four phases and an `up` without arguments and without a saved configuration are
    refused with nothing saved; `implementation=` names `impl`; the configuration is saved with its maximums,
    teammates and order, the four phase cards are created, and an `up` without arguments reuses it."""
    for items, needle in (([f"impl={OPUS}"], "names the four phases"),
                          ([f"analysis=claude-opus-high"] + FULL[1:], "claude-opus-high"),
                          ([f"analysis={OPUS},{OPUS_HIGH}"] + FULL[1:], "two types of claude"),
                          ([f"analysis={OPUS}:0"] + FULL[1:], "at least 1"),
                          (["qa=x"] + FULL, "unknown phase"),
                          (["analysis"] + FULL[1:], "`analysis` is not an agent type"),
                          (FULL + [f"analysis={OPUS}"], "twice"),
                          ([], "no agent configuration is saved")):
        with pytest.raises(KankanError) as err:
            run_up(project, items)
        assert err.value.status == Status.USAGE_ERROR, items
        assert needle in err.value.message, (items, err.value.message)
        assert saved(project) == {}
    with pytest.raises(KankanError) as err:
        run_up(project, [])
    assert "kankan up claude-opus55-medium," in err.value.message  # with an example
    items = [FULL[0], f"implementation={OPUS}:3,{CODEX}:2", *FULL[2:]]
    seams = Seams()
    report = run_up(project, items, seams)
    agents = saved(project)
    assert agents["phases"]["impl"] == [{"type": OPUS, "max": 3}, {"type": CODEX, "max": 2}]
    assert agents["phases"]["analysis"] == [{"type": OPUS_HIGH, "max": 5}]  # the default maximum
    assert agents["teamreview"] == [CODEX]
    assert agents["order"] == ["analysis", "impl", "review", "integration"]
    assert seams.starts == 1 and len(seams.waits) == 1
    assert report["agents"] == agents
    cards = setting_cards(fake_trello, project)
    assert {boardconfig.TITLES[phase] for phase in boardconfig.PHASES} <= set(cards)
    # a later `up` names one phase, first: only it changes; without `teamreview` the teammates stay
    run_up(project, [f"review={OPUS}:2"])
    again = saved(project)
    assert again["phases"]["review"] == [{"type": OPUS, "max": 2}] and again["teamreview"] == [CODEX]
    assert again["phases"]["impl"] == agents["phases"]["impl"]
    assert again["order"] == ["review", "analysis", "impl", "integration"]
    # without arguments: the saved configuration, unchanged; `teamreview=` empty clears the teammates
    run_up(project, [])
    assert saved(project) == again
    run_up(project, ["teamreview="])
    assert saved(project)["teamreview"] == []
    assert agents_up.up_command(saved(project)) == (
        f"kankan up review={OPUS}:2 analysis={OPUS_HIGH} impl={OPUS}:3,{CODEX}:2 integration={SONNET}")


OPUS_LOW = "claude-opus55-low"


def ticks(fake, project):
    """The ticked items of every setting card, by card title and checklist name."""
    return {title: {checklist["name"]: checklist_types(checklist)
                    for checklist in fake.state["checklists"].values() if checklist["idCard"] == card["id"]}
            for title, card in setting_cards(fake, project).items()}


def judged(project, fake, seconds=boardconfig.SETTLE_SECONDS + 20):
    """Every setting card old enough to be judged (agents F§4.3) and judged, as on a project configured a while ago."""
    fake.pass_time(seconds)
    boardsettings.refresh(Project.open(project.paths.repo))


def both(opus=5, codex=5):
    return [{"type": OPUS, "max": opus}, {"type": CODEX, "max": codex}]


def test_up_shared_list_with_an_override_on_a_fresh_project(project, fake_trello):
    """up-short-syntax F§4 test 1: the shared list configures every phase not named and the teammates, at the default
    maximum of 5; an argumentless `up` reuses it."""
    report = run_up(project, [f"{OPUS},{CODEX}", f"integration={OPUS_LOW}"])
    agents = saved(project)
    assert agents["phases"] == {"analysis": both(), "impl": both(), "review": both(),
                                "integration": [{"type": OPUS_LOW, "max": 5}]}
    assert agents["teamreview"] == [OPUS, CODEX]
    assert agents["order"] == ["integration", "analysis", "impl", "review"]
    assert report["agents"] == agents
    shared = {"claude": [OPUS], "codex": [CODEX]}
    assert ticks(fake_trello, project) == {"Analysis Agents": shared, "Implementation Agents": shared,
                                           "Review Agents": shared,
                                           "Integration Agents": {"claude": [OPUS_LOW], "codex": []},
                                           "Team Review Agents": shared,
                                           "Partner Agents": {"claude": [], "codex": []}}  # never from the shared list
    run_up(project, [])
    assert saved(project) == agents
    assert agents_up.up_command(agents) == f"kankan up integration={OPUS_LOW} analysis={OPUS},{CODEX} " \
        f"impl={OPUS},{CODEX} review={OPUS},{CODEX} teamreview={OPUS},{CODEX}"


def test_up_shared_arguments_maxima_and_overrides_in_any_place(project, fake_trello):
    """up-short-syntax F§4 test 2: a shared list spread over two arguments keeps its order and maxima; the overrides
    of a phase and of the teammates win wherever they stand."""
    items = [f"{OPUS}:2", f"{CODEX}:3", f"review={CODEX}:4", f"teamreview={OPUS_LOW}"]
    run_up(project, items)
    agents = saved(project)
    assert agents["phases"] == {"analysis": both(2, 3), "impl": both(2, 3), "review": [{"type": CODEX, "max": 4}],
                                "integration": both(2, 3)}
    assert agents["teamreview"] == [OPUS_LOW]
    assert ticks(fake_trello, project)["Team Review Agents"] == {"claude": [OPUS_LOW], "codex": []}
    run_up(project, items[2:] + items[:2])
    assert saved(project)["phases"] == agents["phases"] and saved(project)["teamreview"] == [OPUS_LOW]


def test_up_shared_list_replaces_a_configuration_and_clears_the_teammates(project, fake_trello, monkeypatch, capsys):
    """up-short-syntax F§4 test 3: on a configured project (its setting cards judged) the shared list replaces the
    four phases and an empty `teamreview=` clears every teammate; JSON reports the saved configuration."""
    from kankan import cli
    run_up(project, FULL)
    assert ticks(fake_trello, project)["Team Review Agents"] == {"claude": [], "codex": [CODEX]}
    judged(project, fake_trello)
    monkeypatch.setattr(agents_up, "start_dispatcher", lambda *args, **kwargs: True)
    monkeypatch.setattr(agents_up, "wait_started", lambda *args, **kwargs: ([], []))
    monkeypatch.chdir(project.paths.repo)
    assert cli.main(["up", "--json", f"{OPUS},{CODEX}", f"integration={OPUS_LOW}", "teamreview="]) == 0
    data = json.loads(capsys.readouterr().out)["data"]
    assert data["agents"]["phases"] == {"analysis": both(), "impl": both(), "review": both(),
                                        "integration": [{"type": OPUS_LOW, "max": 5}]}
    assert data["agents"]["teamreview"] == [] and saved(project) == data["agents"]
    cards = ticks(fake_trello, project)
    assert cards["Team Review Agents"] == {"claude": [], "codex": []}
    assert cards["Analysis Agents"] == {"claude": [OPUS], "codex": [CODEX]}
    assert cards["Integration Agents"]["claude"] == [OPUS_LOW]


def test_up_back_to_back_replaces_the_ticks_of_cards_not_judged_yet(project, fake_trello):
    """up-short-syntax F§2: a second `up` right after the first (its setting cards not settled nor judged) still
    ticks the supplied seeds and clears the teammates, though the value in force is already the new seed; a card
    this `up` does not supply keeps its ticks."""
    run_up(project, FULL)
    before = ticks(fake_trello, project)
    assert before["Team Review Agents"] == {"claude": [], "codex": [CODEX]}
    assert before["Analysis Agents"]["claude"] == [OPUS_HIGH]
    run_up(project, [f"analysis={OPUS}", "teamreview="])
    after = ticks(fake_trello, project)
    assert after["Team Review Agents"] == {"claude": [], "codex": []}
    assert after["Analysis Agents"]["claude"] == [OPUS]
    assert after["Review Agents"] == before["Review Agents"]
    run_up(project, [OPUS])
    after = ticks(fake_trello, project)
    assert all(after[title]["claude"] == [OPUS] for title in
               ("Analysis Agents", "Implementation Agents", "Review Agents", "Integration Agents"))
    assert after["Team Review Agents"] == {"claude": [OPUS], "codex": []}


def test_up_one_phase_alone_and_the_four_phases_without_teammates(project, fake_trello):
    """up-short-syntax F§4 test 4: one phase alone takes the default maximum and keeps the rest; on a fresh project
    it reports the missing phases, and the four phases without a shared list leave the teammates unselected."""
    with pytest.raises(KankanError) as err:
        run_up(project, [f"review={OPUS}"])
    assert err.value.status == Status.USAGE_ERROR and "missing: analysis, impl, integration" in err.value.message
    assert saved(project) == {}
    run_up(project, FULL[:4])
    assert saved(project)["teamreview"] == []
    assert ticks(fake_trello, project)["Team Review Agents"] == {"claude": [], "codex": []}
    before = saved(project)
    judged(project, fake_trello)
    run_up(project, [f"review={OPUS}"])
    after = saved(project)
    assert after["phases"]["review"] == [{"type": OPUS, "max": 5}]
    assert {phase: entries for phase, entries in after["phases"].items() if phase != "review"} == \
        {phase: entries for phase, entries in before["phases"].items() if phase != "review"}
    assert after["teamreview"] == before["teamreview"]
    review = ticks(fake_trello, project)["Review Agents"]
    assert review["claude"] == [OPUS] and review["codex"] == []  # harness-enable F§5


def test_up_refuses_invalid_short_syntax_and_changes_nothing(project, fake_trello):
    """up-short-syntax F§4 test 5: each invalid input is a usage error naming what is wrong; the configuration, the
    setting cards and the dispatcher stay as they were."""
    run_up(project, FULL)
    agents, cards = saved(project), ticks(fake_trello, project)
    for items, needle in (([f"{OPUS},{OPUS_LOW}"], "the shared list names two types of claude"),
                          ([f"{OPUS},{OPUS_LOW}", *FULL[:4]], "the shared list names two types of claude"),  # all overridden
                          ([f"{OPUS},"], f"{OPUS + ','!r} has an empty entry"),
                          ([f",{OPUS}"], "has an empty entry"),
                          ([f"{OPUS},,{CODEX}"], "has an empty entry"),
                          ([f"impl={OPUS},"], "'impl' has an empty entry"),
                          ([f"{OPUS}:0"], "at least 1"),
                          ([f"{OPUS}:x"], "at least 1"),
                          ([f"{OPUS}:" + "9" * 5000], "at least 1"),  # beyond Python's integer conversion limit
                          ([f"{OPUS}", f"teamreview={OPUS}:2"], "teamreview takes agent types without a maximum"),
                          ([f"{OPUS}", f"impl={OPUS}", f"implementation={CODEX}"], "implementation is given twice"),
                          ([f"{OPUS}", "review="], "review= names no agent type"),
                          ([f"{OPUS}", f"normalization={OPUS}"], "unknown phase 'normalization'"),
                          ([f"{OPUS}", f"teamreview={OPUS}", "teamreview="], "teamreview is given twice")):
        seams = Seams()
        with pytest.raises(KankanError) as err:
            run_up(project, items, seams)
        assert err.value.status == Status.USAGE_ERROR, items
        assert needle in err.value.message, (items, err.value.message)
        assert saved(project) == agents and ticks(fake_trello, project) == cards and seams.starts == 0, items


def test_up_one_shared_type_on_a_fresh_project(project, fake_trello):
    """up-short-syntax F§4 test 6: one shared type alone configures the four phases at 5 and the teammates."""
    run_up(project, [OPUS])
    agents = saved(project)
    assert agents["phases"] == {phase: [{"type": OPUS, "max": 5}] for phase in agents_up.PHASES}
    assert agents["teamreview"] == [OPUS]
    assert ticks(fake_trello, project)["Team Review Agents"]["claude"] == [OPUS]


def test_up_command_keeps_old_maxima_when_replayed(project):
    """up-short-syntax T§3: only the default maximum is omitted; a saved 1, and the 1 of a legacy entry without a
    maximum, stay explicit so that replaying the command keeps the capacity."""
    agents = {"phases": {"analysis": [{"type": OPUS, "max": 1}], "impl": [{"type": OPUS}, {"type": CODEX, "max": 5}],
                         "review": [{"type": CODEX, "max": 2}], "integration": [{"type": SONNET, "max": 5}]},
              "teamreview": [CODEX], "order": list(agents_up.PHASES)}
    command = agents_up.up_command(agents)
    assert command == (f"kankan up analysis={OPUS}:1 impl={OPUS}:1,{CODEX} review={CODEX}:2 integration={SONNET} "
                       f"teamreview={CODEX}")
    run_up(project, command.split()[2:])
    replayed = saved(project)
    assert replayed["phases"]["analysis"] == [{"type": OPUS, "max": 1}]
    assert replayed["phases"]["impl"] == [{"type": OPUS, "max": 1}, {"type": CODEX, "max": 5}]
    assert agents_up.up_command(replayed) == command


def test_up_refuses_a_worktree_root_overlapping_kankans_state(project):
    """The worktree root (``<worktree_root>/<project>``) must not contain ``<gcd>/kankan`` nor lie inside it."""
    write_settings(project.paths.repo, {"worktree_root": str(project.paths.repo.parent)})  # .../coding/proj = repo
    with pytest.raises(KankanError) as err:
        run_up(project, FULL)
    assert err.value.status == Status.CONFIG_ERROR and "overlaps" in err.value.message
    assert saved(project) == {}


def test_up_preflight_refuses_a_missing_harness(project, fake_trello, monkeypatch, tmp_path):
    monkeypatch.delenv("KANKAN_SKIP_PREFLIGHT")
    import shutil
    only_git = tmp_path / "only-git"
    only_git.mkdir()
    (only_git / "git").symlink_to(shutil.which("git"))
    monkeypatch.setenv("PATH", str(only_git))
    lines = []
    before = setting_cards(fake_trello, project)
    with pytest.raises(KankanError) as err:
        run_up(project, FULL, say=lines.append)
    assert err.value.status == Status.CONFIG_ERROR and "claude" in err.value.message and "codex" in err.value.message
    assert lines == [
        "kankan up: checking the agent configuration...",
        "checking this kankan installation...",
        "checking harnesses (claude, codex)...",
    ]
    assert saved(project) == {} and setting_cards(fake_trello, project) == before


def test_up_preflight_checks_that_kankan_imports(project, monkeypatch):
    """Agents T§7.1: an import check of kankan, run as the agents' processes run it: a broken installation is a
    ``config_error`` at once, nothing saved."""
    monkeypatch.delenv("KANKAN_SKIP_PREFLIGHT")
    monkeypatch.setattr(build, "command", lambda *args: [sys.executable, "-c", "import kankan.nonexistent"])
    with pytest.raises(KankanError) as err:
        run_up(project, FULL)
    assert err.value.status == Status.CONFIG_ERROR and "kankan.nonexistent" in err.value.message
    assert saved(project) == {}


def test_up_merges_again_under_the_saving_lock(project, monkeypatch):
    """Two `up` naming different phases at once: each saves its phases over the configuration as it is when it
    saves, so neither loses the other's change."""
    run_up(project, FULL)
    real = agents_up.check_worktree_root

    def concurrent(project_):
        real(project_)
        from kankan.config import save_config
        cfg = load_config(discover(project.paths.repo))
        cfg.agents = dict(cfg.agents, phases=dict(cfg.agents["phases"], review=[{"type": OPUS, "max": 5}]))
        save_config(project.paths, cfg)  # another `up` saved meanwhile
    monkeypatch.setattr(agents_up, "check_worktree_root", concurrent)
    run_up(project, [f"analysis={OPUS}:2"])
    agents = saved(project)
    assert agents["phases"]["analysis"] == [{"type": OPUS, "max": 2}]
    assert agents["phases"]["review"] == [{"type": OPUS, "max": 5}]


def test_up_holds_the_construction_lock_from_the_save_to_the_ticks(project, monkeypatch):
    """An overlapping `up` cannot save between another `up`'s save and its construction of the setting cards, so the
    cards never go back to a configuration saved earlier."""
    from kankan.config import FileLockTimeout, file_lock, save_config
    run_up(project, FULL)
    busy = []

    def held() -> bool:
        def probe() -> None:
            try:
                with file_lock(project.paths.kankan_dir / "settings-construction.lock", timeout=0.2):
                    busy.append(False)
            except FileLockTimeout:
                busy.append(True)
        thread = threading.Thread(target=probe)
        thread.start()
        thread.join()
        return busy[-1]

    real_apply = settings_setup.apply_seeds
    monkeypatch.setattr(agents_up, "save_config", lambda *args: (held(), save_config(*args)))
    monkeypatch.setattr(settings_setup, "apply_seeds", lambda *args, **kwargs: (held(), real_apply(*args, **kwargs))[1])
    run_up(project, [OPUS, "teamreview="])
    assert busy == [True, True]


def test_up_clears_gave_up_and_stale_stop_requested(project, tmux_server):
    """Agents T§7.1: `up` clears ``stop_requested`` of the dispatcher and of every instance, and ``gave_up`` of every
    process record, closing the given-up supervisors' sessions (they keep their pane open), so the dispatcher starts
    them again; the alerts' interval is reset."""
    instances.create(project, "impl-claude-1", OPUS)
    instances.create(project, "review-codex-1", CODEX)
    dispatcherstate.update(project.paths, lambda state: setattr(state, "stop_requested", True))
    instancestate.update_state(project.paths, "impl-claude-1", lambda state: setattr(state, "stop_requested", True))
    session = tmux_names.session_name(project.settings, project.paths.project, "review-codex-1")
    tmux_server.new_session(session, str(project.paths.repo), ["sleep", "600"])
    tmux_server.set_option(session, tmux_names.REPO_OPTION, str(project.paths.repo))
    instances.write_proc(project, "review-codex-1", tmux_session=session, gave_up=True)
    dsession = tmux_names.dispatcher_session(project.paths.project)
    tmux_server.new_session(dsession, str(project.paths.repo), ["sleep", "600"])
    tmux_server.set_option(dsession, tmux_names.REPO_OPTION, str(project.paths.repo))
    atomic_write_json(project.paths.kankan_dir / "dispatcher.proc.json", {"boot_id": "x", "gave_up": True,
                                                                           "gave_up_at": "2026-12-01T00:00:00Z"})
    other = "kk-someone-else"
    tmux_server.new_session(other, str(project.paths.repo), ["sleep", "600"])
    resets = []
    original = alerts.reset
    alerts.reset = lambda project: resets.append(project) or original(project)
    try:
        seams = Seams()
        report = agents_up.up(Project.open(project.paths.repo), FULL, tmux=tmux_server, start=seams.start,
                              wait=seams.wait)
    finally:
        alerts.reset = original
    assert sorted(report["given_up_cleared"]) == ["dispatcher", "review-codex-1"]
    assert not dispatcherstate.load(project.paths).stop_requested
    assert not instancestate.load_state(project.paths, "impl-claude-1").stop_requested
    assert "gave_up" not in instances.read_proc(project, "review-codex-1")
    assert instances.read_proc(project, "review-codex-1")["tmux_session"] == session
    proc = json.loads((project.paths.kankan_dir / "dispatcher.proc.json").read_text())
    assert "gave_up" not in proc and "gave_up_at" not in proc
    assert not tmux_server.has_session(session) and not tmux_server.has_session(dsession)
    assert tmux_server.has_session(other)  # no @kankan_repo: not this clone's
    assert len(resets) == 1


@pytest.mark.tmux
def test_dispatcher_announces_start_and_existing_session(project, tmux_server, monkeypatch):
    monkeypatch.setattr(build, "command", lambda *args: [sys.executable, "-c", "import time; time.sleep(60)"])
    lines = []
    assert agents_up.start_dispatcher(project, tmux_server, say=lines.append)
    assert not agents_up.start_dispatcher(project, tmux_server, say=lines.append)
    assert lines == ["starting the dispatcher...", "dispatcher already running"]


@pytest.mark.parametrize("cycle_at, ready_at, jump, cycle_beats, instance_beats", [
    (40, 60, 0.5, [15, 30], [15]),
    (5, 10, 0.5, [], []),
    (40, 45, 31, [15, 30], []),
])
def test_wait_started_reports_each_elapsed_interval(project, cycle_at, ready_at, jump, cycle_beats, instance_beats):
    now = 0.0
    name = "impl-claude-1"
    lines = []

    def sleep(seconds):
        nonlocal now
        before = now
        now += jump if now == 0 else seconds
        if before < cycle_at <= now:
            def finish(state):
                state.cycle += 1
                state.started = [name]
            dispatcherstate.update(project.paths, finish)
        if before < ready_at <= now:
            instancestate.update_state(project.paths, name, lambda state: setattr(state, "launcher_state", "idle"))

    with file_lock(project.paths.kankan_dir / "dispatcher.lock", what="dispatcher"):
        assert agents_up.wait_started(project, 0, None, adapters=boardsettings.adapters_for(project),
                                      say=lines.append, clock_now=lambda: now, sleep=sleep) == ([name], [])
    assert lines == [
        "waiting for the dispatcher's next cycle (up to 110 s)...",
        *(f"still waiting ({elapsed} s)" for elapsed in cycle_beats),
        f"Waiting for the agents of {name} to start...",
        *(f"still waiting ({elapsed} s)" for elapsed in instance_beats),
    ]


def test_up_waits_for_the_next_cycle_and_its_instances(project):
    """The wait: the dispatcher's next completed cycle, then the instances it started, past ``starting``; one that
    does not start in time is reported (``needs_action``)."""
    adapters = boardsettings.adapters_for(project)
    now = [0.0]

    def sleep(seconds):
        now[0] += seconds
        if now[0] == 1.0:
            def finish(state):
                state.cycle += 1
                state.started = ["impl-claude-1", "review-codex-1"]
            dispatcherstate.update(project.paths, finish)
            instancestate.update_state(project.paths, "impl-claude-1",
                                       lambda state: setattr(state, "launcher_state", "idle"))
            instancestate.update_state(project.paths, "review-codex-1",
                                       lambda state: setattr(state, "launcher_state", "starting"))
    with open(project.paths.kankan_dir / "dispatcher.lock", "w"):
        pass
    import fcntl
    fd = os.open(project.paths.kankan_dir / "dispatcher.lock", os.O_RDWR)
    fcntl.flock(fd, fcntl.LOCK_EX)  # a dispatcher runs
    try:
        ready, failed = agents_up.wait_started(project, 0, None, adapters=adapters, clock_now=lambda: now[0],
                                               sleep=sleep)
    finally:
        os.close(fd)
    assert ready == ["impl-claude-1"] and failed == ["review-codex-1"]
    assert now[0] >= adapters["codex"].start_timeout_seconds + 30


def test_up_without_a_dispatcher_reports_it(project):
    now = [0.0]
    with pytest.raises(KankanError) as err:
        agents_up.wait_started(project, 0, NoTmux(), adapters=boardsettings.adapters_for(project),
                               clock_now=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s))
    assert err.value.status == Status.NEEDS_ACTION and "did not start" in err.value.message


def test_cli_up_posts_a6_without_a_terminal(project, monkeypatch, capsys):
    from kankan import cli
    posted = []
    monkeypatch.setattr(alerts, "post", lambda project, kind, text, instance=None: posted.append((kind, text)) or True)
    monkeypatch.chdir(project.paths.repo)
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    assert cli.main(["up"]) == Status.USAGE_ERROR.exit_code
    assert posted and posted[0][0] == "up_failed" and "no agent configuration" in posted[0][1]
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    posted.clear()
    assert cli.main(["up"]) == Status.USAGE_ERROR.exit_code
    assert posted == []


@pytest.mark.tmux
@pytest.mark.slow
def test_ten_parallel_up_one_dispatcher_no_duplicate_instance(git_repo, fake_trello, monkeypatch, tmux_server,
                                                              agent_path, tmp_path):
    """Agents T§7.1: ten `kankan up` at once start one dispatcher (one session, one holder of ``dispatcher.lock``),
    which starts the one instance the board needs; every `up` waits for its cycle and none fails."""
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=False, ready_settle_seconds=1,
                              wait_poll_seconds=5, poll_seconds=5)
    # a value below the minimum is replaced by the default (20) without an error
    settings = Project.open(git_repo).settings
    assert settings.get("wait_poll_seconds") == 5 and settings.get("poll_seconds") == 5
    monkeypatch.setenv("KANKAN_SCREEN_POLL", "0.2")
    monkeypatch.setenv("KANKAN_TMUX_SOCKET", tmux_server.socket)
    scenarios = tmp_path / "scenarios"
    scenarios.mkdir()
    monkeypatch.setenv("FAKE_AGENT_SCENARIO_DIR", str(scenarios))
    tmux_server.run(["start-server"], check=False)
    items = [f"analysis={OPUS}", f"impl={OPUS}:3", f"review={OPUS}", f"integration={OPUS}"]
    agents_up.up(Project.open(git_repo), items, tmux=tmux_server, start=lambda project, tmux: False,
                 wait=lambda *args, **kwargs: ([], []))  # the configuration and the setting cards first
    from kankan import boardsettings
    assert boardsettings.run_checks(Project.open(git_repo)) == {OPUS: "ok"}  # verified: the first cycle assigns
    fake_trello.add_card(project.cfg.lists["impl"], "Real task")
    results, errors = [], []

    def one():
        try:
            results.append(agents_up.up(Project.open(git_repo), [], tmux=tmux_server))
        except Exception as err:  # noqa: BLE001 - collected for the assertion
            errors.append(err)
    threads = [threading.Thread(target=one) for _ in range(10)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=300)
    assert errors == [] and len(results) == 10
    assert sum(report["dispatcher_started"] for report in results) == 1
    sessions = tmux_names.project_sessions(tmux_server, git_repo)
    assert sessions.count(tmux_names.dispatcher_session(project.paths.project)) == 1
    assert wait_for(lambda: sorted(project.refs.list_raw(INSTANCE_PREFIX)) == [f"{INSTANCE_PREFIX}impl-claude-1"],
                    timeout=30)
    assert any(report["started"] == ["impl-claude-1"] for report in results), [(r["started"], r["not_started"]) for r in results]
    from kankan import login
    assert login.dispatcher_alive(project.paths)


def test_up_closes_owned_hidden_startup_before_clearing_gave_up(project, tmux_server):
    name = "review-codex-1"
    instances.create(project, name, CODEX)
    instances.write_proc(project, name, gave_up=True)
    owned = tmux_names.session_name(project.settings, project.paths.project, name, starting=True)
    foreign = owned.rsplit("-", 1)[0] + ("-123abc" if not owned.endswith("-123abc") else "-456def")
    for session, owner in [(owned, str(project.paths.repo)), (foreign, "/another/clone")]:
        tmux_server.new_session(session, str(project.paths.repo), ["sleep", "600"])
        tmux_server.set_option(session, tmux_names.REPO_OPTION, owner)

    assert agents_up.clear_stale(project, tmux_server) == [name]
    assert not tmux_server.has_session(owned) and tmux_server.has_session(foreign)
    assert not instances.read_proc(project, name).get("gave_up")


def test_up_partners_seed_clear_and_refusals(project, fake_trello):
    """strong-weak F§10 test 1: `partners=` seeds `Partner Agents` and clears the other checklists; an empty
    `partners=` clears every tick; two types of one harness or a maximum are refused with nothing changed; the shared
    list seeds no partner; an `up` without `partners=` keeps the ticks; the saved command replays them."""
    run_up(project, [f"{OPUS},{CODEX}"])
    assert saved(project)["partners"] == []
    assert ticks(fake_trello, project)["Partner Agents"] == {"claude": [], "codex": []}
    run_up(project, [f"partners={OPUS_LOW}"])
    agents = saved(project)
    assert agents["partners"] == [OPUS_LOW] and agents["teamreview"] == [OPUS, CODEX]
    assert ticks(fake_trello, project)["Partner Agents"] == {"claude": [OPUS_LOW], "codex": []}
    assert agents_up.up_command(agents).endswith(f"teamreview={OPUS},{CODEX} partners={OPUS_LOW}")
    cards = ticks(fake_trello, project)
    for items, needle in (([f"partners={OPUS_LOW},{OPUS}"], "partners names two types of claude"),
                          ([f"partners={OPUS_LOW}:2"], "partners takes agent types without a maximum"),
                          ([f"partners={OPUS}", "partners="], "partners is given twice")):
        seams = Seams()
        with pytest.raises(KankanError) as err:
            run_up(project, items, seams)
        assert err.value.status == Status.USAGE_ERROR, items
        assert needle in err.value.message, (items, err.value.message)
        assert saved(project) == agents and ticks(fake_trello, project) == cards and seams.starts == 0, items
    run_up(project, [f"review={CODEX}"])  # no `partners=`: the ticks stay
    assert saved(project)["partners"] == [OPUS_LOW]
    assert ticks(fake_trello, project)["Partner Agents"] == {"claude": [OPUS_LOW], "codex": []}
    run_up(project, [OPUS])  # a shared list alone does not seed partners
    assert saved(project)["partners"] == [OPUS_LOW]
    run_up(project, [f"partners={CODEX}"])  # a list ticks its types and clears the other checklists
    assert ticks(fake_trello, project)["Partner Agents"] == {"claude": [], "codex": [CODEX]}
    run_up(project, ["partners="])
    assert saved(project)["partners"] == []
    assert ticks(fake_trello, project)["Partner Agents"] == {"claude": [], "codex": []}


def test_up_preflight_covers_the_partners_harnesses():
    """strong-weak T§2: the partners' harnesses are among those preflight and the autostart `PATH` cover."""
    agents = {"phases": {phase: [{"type": OPUS, "max": 1}] for phase in agents_up.PHASES}, "teamreview": [],
              "partners": [CODEX]}
    assert agents_up.harnesses_of(agents) == ["claude", "codex"]


def test_up_text_marks_the_free_devin_types(project, agent_path):  # devin-harness T§8 "Marks", F§12 test 2
    from tests.helpers import enable_devin
    enable_devin(agent_path)
    adapters = boardsettings.adapters_for(project)
    wanted = agents_up.parse_wanted(["impl=devin-swe21-medium:1", "review=devin-opus55-medium:1"])
    phases, teamreview, partners = agents_up.validate(wanted, adapters)
    free = agents_up.free_types(adapters, [t for types in phases.values() for t in types])
    assert free == ["devin-swe21-medium"]
    report = {"agents": {"phases": {}}, "dispatcher_started": True, "started": [], "given_up_cleared": [], "free": free}
    assert "free models: devin-swe21-medium (free)" in agents_up.up_text(report)
    only_others = agents_up.validate(agents_up.parse_wanted([f"impl={OPUS}:1,{CODEX}:1"]), adapters)[0]
    assert agents_up.free_types(adapters, [t for types in only_others.values() for t in types]) == []
    assert "free models" not in agents_up.up_text({**report, "free": []})


def status_assignment(project, key):
    """Capture one complete assignment from the status report."""
    lines = diag.status_text(diag.status(Project.open(project.paths.repo))).splitlines()
    matches = [line for line in lines if line.startswith(f"{key}=")]
    assert len(matches) == 1, f"missing or duplicate {key} assignment in status"
    return matches[0]


def optional_effective(project, key):
    project = Project.open(project.paths.repo)
    state = boardsettings.load(project)
    specs = boardsettings.specs(project, state, boardsettings.adapters_for(project))
    return [value for value in boardconfig.in_force(state, specs[key]).values() if value]


def test_status_assignments_replay_independently(project, fake_trello):
    """Copied assignments restore each applied choice, a board override of the saved lists here, without changing the
    other optional setting."""
    run_up(project, [*FULL[:-1], f"teamreview={OPUS_HIGH},{CODEX}", f"partners={SONNET}"])
    judged(project, fake_trello)
    path = project.paths.kankan_dir / "board-settings.json"
    state = json.loads(path.read_text())
    state["settings"]["teamreview"]["value"]["claude"] = OPUS
    state["settings"]["partners"]["value"]["claude"] = OPUS_LOW
    atomic_write_json(path, state)
    lines = {key: status_assignment(project, key) for key in ("teamreview", "partners")}
    assert lines == {"teamreview": f"teamreview={OPUS},{CODEX}", "partners": f"partners={OPUS_LOW}"}
    run_up(project, [f"teamreview={OPUS_LOW}", f"partners={CODEX}"])
    judged(project, fake_trello)
    for key, other, expected, unchanged in (("teamreview", "partners", [OPUS, CODEX], [CODEX]),
                                             ("partners", "teamreview", [OPUS_LOW], [OPUS, CODEX])):
        run_up(project, [lines[key]])
        judged(project, fake_trello)
        reopened = Project.open(project.paths.repo)
        assert saved(reopened)[key] == expected
        assert optional_effective(reopened, key) == expected
        assert saved(reopened)[other] == unchanged
        assert optional_effective(reopened, other) == unchanged


@pytest.mark.parametrize("key,other", [("teamreview", "partners"), ("partners", "teamreview")])
def test_status_empty_assignment_clears_only_its_setting(project, fake_trello, key, other):
    """A copied empty assignment clears its list and preserves the other judged choice."""
    run_up(project, [*FULL[:-1], "teamreview=", "partners="])
    judged(project, fake_trello)
    line = status_assignment(project, key)
    assert line == f"{key}="
    run_up(project, [f"teamreview={OPUS}", f"partners={CODEX}"])
    judged(project, fake_trello)
    unchanged = [CODEX] if other == "partners" else [OPUS]
    run_up(project, [line])
    judged(project, fake_trello)
    reopened = Project.open(project.paths.repo)
    assert saved(reopened)[key] == [] and optional_effective(reopened, key) == []
    assert saved(reopened)[other] == unchanged and optional_effective(reopened, other) == unchanged


@pytest.mark.parametrize("key", ["teamreview", "partners"])
def test_status_read_preserves_cost_refusal_until_assignment_replayed(project, fake_trello, agent_path, key):
    """Reading a refused choice is read-only; replaying it accepts its cost for that setting."""
    from kankan.model_catalog import parse_type
    from tests.helpers import enable_devin
    from tests.test_devin_settings import FREE, SWE, change_cost

    enable_devin(agent_path)
    run_up(project, [*FULL[:-1], f"{key}={FREE}"])
    judged(project, fake_trello)
    change_cost(project, SWE, "High cost")
    judged(project, fake_trello)
    judged(project, fake_trello)
    agent_type = parse_type(FREE, boardsettings.adapters_for(project))
    assert boardsettings.cost_refused(project, key, agent_type)
    path = project.paths.kankan_dir / "board-settings.json"
    before = path.read_bytes()
    line = status_assignment(project, key)
    assert line == f"{key}={FREE}"
    assert path.read_bytes() == before
    assert boardsettings.cost_refused(project, key, agent_type)
    report = run_up(project, [line])
    assert report["cost_accepted"] == [f"{key}={FREE}"]
    assert not boardsettings.cost_refused(project, key, agent_type)


def test_up_prints_effective_values_and_the_harnesses_it_disables(project):
    """harness-enable F§5 and T§9: the report and text of `up` show the effective value of every harness, with
    `disabled` for a harness its list leaves out, next to the card reports of the switches it unticked."""
    run_up(project, FULL[:3] + [f"integration={CODEX}", FULL[4]])
    report = run_up(project, [f"integration={SONNET}"])
    assert "analysis: claude `claude-opus55-high` (seed)" in report["effective"]
    assert "integration: codex disabled" in report["effective"]
    assert "Integration Agents: disabled `codex`" in report["settings"]
    text = agents_up.up_text(report)
    assert "  analysis: claude `claude-opus55-high` (seed)" in text
    assert "  integration: codex disabled" in text


@pytest.mark.parametrize("reading_ends", [True, False])
def test_wait_started_goes_on_while_cards_wait_for_the_usage(project, reading_ends):
    """harness-usage T§7: the wait collects the instances of every cycle; its deadline grows once by
    ``usage.READ_SECONDS``, and after it a still waiting card is only reported."""
    now = [0.0]
    lines = []
    first_at = project.settings.get("wait_poll_seconds") + agents_up.CYCLE_SLACK_SECONDS - 1

    def cycle(started, reasons):
        def finish(state):
            state.cycle += 1
            state.started = started
            state.reasons = reasons
        dispatcherstate.update(project.paths, finish)
        for name in started:
            instancestate.update_state(project.paths, name, lambda state: setattr(state, "launcher_state", "idle"))

    def sleep(seconds):
        now[0] += seconds
        if now[0] == first_at:
            cycle(["impl-claude-1"], {"card": dispatcher.READING_USAGE})
        if reading_ends and now[0] == first_at + 5:
            cycle(["review-codex-1"], {"card": "max reached"})
        if not reading_ends and now[0] == first_at + 10:
            cycle([], {"card": dispatcher.READING_USAGE})  # the deadline does not grow again

    with file_lock(project.paths.kankan_dir / "dispatcher.lock", what="dispatcher"):
        ready, failed = agents_up.wait_started(project, 0, None, adapters=boardsettings.adapters_for(project),
                                               say=lines.append, clock_now=lambda: now[0], sleep=sleep)
    assert failed == []
    if reading_ends:
        assert ready == ["impl-claude-1", "review-codex-1"] and messages.UP_READING_USAGE not in lines
    else:
        assert ready == ["impl-claude-1"] and messages.UP_READING_USAGE in lines
        assert first_at + 1 + usage.READ_SECONDS <= now[0] <= first_at + 2 + usage.READ_SECONDS
