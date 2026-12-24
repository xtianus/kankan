"""`kankan stop` and `kankan start` of version 0.2 (agents technical §7.3, §7.4; operations functional §10): the
immediate stop keeps cards, records and refs and comments on held cards; the graceful stop stops the dispatcher
first, waits for the instances and refuses other code; a clone still of version 1 has its seats stopped; `start`
restores what `stop` stopped."""
import json
import os
import subprocess
import sys

import pytest

from kankan.errors import KankanError, Status
from kankan.refstore import card_ref, instance_ref
from kankan import agents_up, dispatcherstate, doctor, instances, instancestate, stopall, tmux_names
from kankan.cards import Record
from tests.conftest import ROOT
from tests.helpers import bind_project

OPUS = "claude-opus55-medium"
AGENTS = {"phases": {phase: [{"type": OPUS, "max": 2}] for phase in ("analysis", "impl", "review", "integration")},
          "teamreview": [], "order": ["analysis", "impl", "review", "integration"]}

HOLDER = """
import json, os, sys, time
sys.path.insert(0, {root!r})
from kankan import instances, instancestate
from kankan.project import Project
project = Project.open({repo!r})
lease = instances.occupy(project, {name!r})
identity = {identity!r}
if identity:
    instances.write_proc(project, {name!r}, identity=identity)
print("held", flush=True)
while True:
    time.sleep(0.05)
    if {mode!r} == "obey" and instancestate.load_state(project.paths, {name!r}).stop_requested:
        instances.release(project, lease)
        sys.exit(0)
"""


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch, tmux_server):
    from kankan.config import save_config
    monkeypatch.setenv("KANKAN_TMUX_SOCKET", tmux_server.socket)
    monkeypatch.setattr(instances, "KILL_GRACE", 0.5)
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=False, wait_poll_seconds=1)
    project.cfg.agents = dict(AGENTS)
    save_config(project.paths, project.cfg)
    return project


@pytest.fixture
def holders():
    started = []
    yield started
    for proc in started:
        if proc.poll() is None:
            proc.kill()
        proc.wait()


def hold(project, holders, name, mode="obey", identity=None):
    if project.refs.read(instance_ref(name)) is None:
        instances.create(project, name, OPUS)
    proc = subprocess.Popen([sys.executable, "-c", HOLDER.format(root=str(ROOT), repo=str(project.paths.repo),
                                                                name=name, mode=mode, identity=identity)],
                            start_new_session=True, stdout=subprocess.PIPE, text=True)
    assert proc.stdout.readline().strip() == "held"
    holders.append(proc)
    return proc


def hold_card(project, fake, name, list_key="impl", title="Task"):
    card = fake.add_card(project.cfg.lists[list_key], title)
    record = Record(card=card["id"], short=card["shortLink"], stage="impl", holder=name, holder_type=OPUS,
                    assignment="a" * 16, held="assigned")
    project.refs.create(card_ref(card["id"]), project.refs.write_blob(record.to_dict()))
    instancestate.update_state(project.paths, name, lambda state: setattr(
        state, "task", {"id": "t-1", "card": card["id"], "short": card["shortLink"], "kind": "task"}))
    return card


def yes(text):
    return True


def test_stop_immediate_keeps_cards_and_comments(project, fake_trello, holders, tmux_server):
    """Agents T§7.3 step 6: each instance holding a card gets a comment (op-id ``stop-<task>``); the dispatcher's
    and the instances' sessions are killed (a `kankan resolve` session is kept), the processes ended; records and
    refs are kept, so the next start resumes the cards; ``stop.json`` records autostart."""
    holder = hold(project, holders, "impl-claude-1", mode="stubborn")
    card = hold_card(project, fake_trello, "impl-claude-1")
    before = project.refs.read(card_ref(card["id"])).meta
    repo = str(project.paths.repo)
    for name in (tmux_names.dispatcher_session(project.paths.project),
                 tmux_names.session_name(project.settings, project.paths.project, "impl-claude-1"),
                 tmux_names.resolve_session(project.settings, project.paths.project, card["shortLink"])):
        tmux_server.new_session(name, repo, ["sleep", "600"])
        tmux_server.set_option(name, tmux_names.REPO_OPTION, repo)
    report = stopall.stop_all(project, confirm=yes, say=lambda text: None, tmux=tmux_server)
    assert report["stopped"] == ["impl-claude-1"]
    assert holder.wait(timeout=10) is not None
    comments = [c for c in fake_trello.card_comments(card["id"]) if "`kankan stop` stopped impl-claude-1" in c]
    assert len(comments) == 1 and "stop-t-1" in comments[0]
    assert project.refs.read(card_ref(card["id"])).meta == before
    assert project.refs.read(instance_ref("impl-claude-1")).meta.get("session")  # dead, resumed at the next start
    assert instances.liveness(project, "impl-claude-1") == "dead"
    remaining = tmux_names.project_sessions(tmux_server, project.paths.repo)
    assert remaining == [tmux_names.resolve_session(project.settings, project.paths.project, card["shortLink"])]
    assert dispatcherstate.load(project.paths).stop_requested
    record = stopall.load_record(project.paths)
    assert record["autostart"] is False and record["at"]
    assert "kankan start" in stopall.report_text(report)
    # a second stop has nothing to do and keeps the record
    again = stopall.stop_all(project, confirm=lambda text: pytest.fail("asked"), say=lambda text: None,
                             tmux=tmux_server)
    assert again["nothing_to_stop"] and stopall.load_record(project.paths) == record


def test_stop_cancelled_changes_nothing(project, holders, tmux_server):
    hold(project, holders, "impl-claude-1")
    asked = []
    report = stopall.stop_all(project, confirm=lambda text: asked.append(text) or False, say=lambda text: None,
                              tmux=tmux_server)
    assert report == {"cancelled": True} and "impl-claude-1" in asked[0] and "[y/N]" in asked[0]
    assert instances.liveness(project, "impl-claude-1") == "alive"
    assert stopall.load_record(project.paths) is None


def test_stop_graceful_waits_and_prints_states(project, fake_trello, holders, tmux_server):
    """The dispatcher's stop is requested first; every instance gets ``stop_requested`` and is waited for, its state
    printed; cards stay held."""
    hold(project, holders, "impl-claude-1")
    hold(project, holders, "review-claude-1")
    said = []
    report = stopall.stop_all(project, graceful=True, confirm=yes, say=said.append, tmux=tmux_server, poll=0.1)
    assert sorted(report["stopped"]) == ["impl-claude-1", "review-claude-1"]
    assert dispatcherstate.load(project.paths).stop_requested
    assert any("impl-claude-1:" in line for line in said)
    assert instances.liveness(project, "impl-claude-1") == "free"


def test_stop_state_line_prioritizes_screen_block(project, monkeypatch):
    state = instancestate.InstanceState(task=None, launcher_state="working", screen_blocked={"blocked": True},
                                        delivery={"failed": True, "devin": True})
    monkeypatch.setattr(instancestate, "load_state", lambda paths, name: state)
    assert "screen-blocked" in stopall._state_line(project, "impl-devin-1")
    state.screen_blocked = None
    assert "delivery failed" in stopall._state_line(project, "impl-devin-1")
    state.delivery = None
    assert "working" in stopall._state_line(project, "impl-devin-1")


def test_stop_state_line_treats_screen_recovery_metadata_as_recognized(project, monkeypatch):
    """The metadata kept for a failed recovery publication is not an active block: it masks neither a current
    delivery failure nor the ordinary launcher state."""
    state = instancestate.InstanceState(task=None, launcher_state="working",
                                        screen_blocked={"blocked": False, "logged": True, "error_set": True},
                                        delivery={"failed": True, "devin": True})
    monkeypatch.setattr(instancestate, "load_state", lambda paths, name: state)
    assert "delivery failed" in stopall._state_line(project, "impl-devin-1")
    state.delivery = None
    assert "working" in stopall._state_line(project, "impl-devin-1")


def test_stop_report_includes_observed_reason():
    report = {"graceful": True, "stopped": ["impl-devin-1"], "already_stopped": [],
              "sessions_closed": [], "autostart": "disabled", "remaining": [],
              "stop_observations": {"impl-devin-1": "screen"}}
    assert "impl-devin-1: screen-blocked" in stopall.report_text(report)


def test_stop_graceful_refuses_other_code(project, holders, tmux_server):
    """Agents T§7.3 step 2: an alive instance whose process record names another kankan makes `--graceful` a
    ``usage_error`` naming it with both versions; nothing changes."""
    hold(project, holders, "impl-claude-1", identity={"code": "0" * 12, "version": "0.1.1", "package": "/old/kankan"})
    with pytest.raises(KankanError) as err:
        stopall.stop_all(project, graceful=True, confirm=lambda text: pytest.fail("asked"), say=lambda text: None,
                         tmux=tmux_server)
    assert err.value.status == Status.USAGE_ERROR
    assert "impl-claude-1 runs kankan 0.1.1 from /old/kankan" in err.value.message
    assert "without --graceful" in err.value.message
    assert not instancestate.load_state(project.paths, "impl-claude-1").stop_requested
    assert stopall.load_record(project.paths) is None


def test_doctor_running_version_after_a_stop(project, holders, tmux_server):
    """Doctor version F§5 test 5: the stopped instances' records no longer count."""
    holder = hold(project, holders, "impl-claude-1", mode="stubborn",
                  identity={"code": "0" * 12, "version": "0.1.1", "package": "/old/kankan"})
    assert doctor.check_running_version(project.paths).status == doctor.MANUAL
    stopall.stop_all(project, confirm=yes, say=lambda text: None, tmux=tmux_server)
    assert holder.wait(timeout=10) is not None
    check = doctor.check_running_version(project.paths)
    assert (check.status, check.detail) == (doctor.SKIPPED, "kankan is not running")


def test_stop_needs_yes_without_a_terminal(project, holders, monkeypatch, capsys):
    from kankan import cli
    hold(project, holders, "impl-claude-1")
    monkeypatch.chdir(project.paths.repo)
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    assert cli.main(["stop"]) == Status.USAGE_ERROR.exit_code
    assert "--yes" in capsys.readouterr().err
    assert instances.liveness(project, "impl-claude-1") == "alive"
    assert cli.main(["stop", "--yes", "--graceful"]) == 0
    assert instances.liveness(project, "impl-claude-1") == "free"


def test_stop_disables_autostart_and_start_restores(project, monkeypatch, tmux_server):
    """`stop` records that autostart was enabled and disables it; `start` runs `up` with the saved configuration,
    enables autostart again and deletes the record; without a record `start` prints the commands."""
    calls = []
    monkeypatch.setattr(agents_up, "systemctl", lambda *args: calls.append(args))
    unit = agents_up.unit_path(project.paths)
    unit.parent.mkdir(parents=True, exist_ok=True)
    unit.write_text("[Unit]\n")
    report = stopall.stop_all(project, confirm=yes, say=lambda text: None, tmux=tmux_server)
    assert report["autostart"] == "disabled" and not unit.exists()
    assert ("disable", agents_up.unit_name(project.paths)) in calls
    assert stopall.load_record(project.paths)["autostart"] is True
    ups = []
    started = stopall.start_all(project, up=lambda project: ups.append(project) or {"started": ["impl-claude-1"]})
    assert len(ups) == 1 and started["autostart"] == "enabled" and unit.exists()
    assert started["up"].startswith("kankan up analysis=")
    assert stopall.load_record(project.paths) is None
    with pytest.raises(KankanError) as err:
        stopall.start_all(project, up=lambda project: pytest.fail("started"))
    assert err.value.status == Status.NEEDS_ACTION
    assert f"kankan up analysis={OPUS}:2" in err.value.message


def test_start_runs_up_with_the_saved_configuration(project, monkeypatch, tmux_server):
    from kankan.config import atomic_write_json
    atomic_write_json(stopall.record_path(project.paths), {"autostart": False, "at": "2026-12-08T00:00:00Z"})
    seen = []

    def fake_up(project, items, **kwargs):
        seen.append(items)
        return {"started": [], "agents": project.cfg.agents}
    monkeypatch.setattr(agents_up, "up", fake_up)
    report = stopall.start_all(project)
    assert seen == [[]] and report["autostart"] == "unchanged"


def test_start_announces_up_once(project, monkeypatch):
    from kankan.config import atomic_write_json
    atomic_write_json(stopall.record_path(project.paths), {"autostart": False, "at": "2026-12-08T00:00:00Z"})
    monkeypatch.setattr(agents_up, "start_dispatcher", lambda *args, **kwargs: True)
    monkeypatch.setattr(agents_up, "wait_started", lambda *args, **kwargs: ([], []))
    lines = []
    stopall.start_all(project, say=lines.append)
    assert lines[0] == "kankan up: checking the agent configuration..."
    assert lines.count(lines[0]) == 1
    assert "updating the setting cards on the board..." in lines


# ---------------------------------------------------------------------- a clone still of version 1

def test_stop_on_v1_board_stops_seats(git_repo, fake_trello, monkeypatch, tmux_server, capsys):
    """Agents T§7.3: `stop` is exempt from the board-version refusal; in a clone still configured by version 1 it
    stops the version-1 seats, gracefully (their stop request obeyed) or immediately (their processes ended)."""
    from kankan import cli
    from tests.fixtures.v1_board import build_v1_board
    from tests.fixtures.v1_board import hold as hold_v1
    monkeypatch.setenv("KANKAN_TMUX_SOCKET", tmux_server.socket)
    monkeypatch.setattr(instances, "KILL_GRACE", 0.5)
    board = build_v1_board(git_repo, fake_trello, monkeypatch, held=False)
    v1 = board.project
    monkeypatch.chdir(git_repo)
    obeying = hold_v1(v1, "claude-1")
    assert cli.main(["stop", "--graceful", "--yes"]) == 0
    assert obeying.wait(timeout=20) == 0
    out = capsys.readouterr().out
    assert "claude-1" in out
    assert "the board is of version 1: run `kankan migrate`, then `kankan up` to start the agents\n" in out
    stubborn = hold_v1(v1, "codex-1", mode="stubborn")
    repo = str(git_repo)
    tmux_server.new_session("kk-proj-codex-1", repo, ["sleep", "600"])
    tmux_server.set_option("kk-proj-codex-1", "@kankan_repo", repo)
    assert cli.main(["stop", "--yes"]) == 0
    assert stubborn.wait(timeout=20) is not None
    assert not tmux_server.has_session("kk-proj-codex-1")
    state = json.loads((v1.paths.seats_dir / "codex-1.state.json").read_text())
    assert state["stop_requested"] is True
    assert os.path.exists(v1.paths.kankan_dir / "config.json")  # the clone is still version 1's


def test_stop_graceful_on_v1_board_refuses_other_code(git_repo, fake_trello, monkeypatch, tmux_server, capsys):
    """Agents T§7.3 step 2 on a version-1 clone: a seat whose current launcher's seat file (``kankan-agent.json``,
    same session as the seat ref) names another kankan makes `--graceful` a usage error; nothing is changed."""
    from kankan.refstore import RefStore, seat_ref
    from kankan import cli
    from tests.fixtures.v1_board import build_v1_board
    from tests.fixtures.v1_board import hold as hold_v1
    monkeypatch.setenv("KANKAN_TMUX_SOCKET", tmux_server.socket)
    board = build_v1_board(git_repo, fake_trello, monkeypatch, held=False)
    v1 = board.project
    monkeypatch.chdir(git_repo)
    holder = hold_v1(v1, "claude-1")
    try:
        session = RefStore(git_repo, "kankan-agents", schema=1).read(seat_ref("claude-1")).meta["session"]
        gitdir = instances._worktree_gitdir(v1.paths.seat_worktree("claude-1"))
        (gitdir / instances.AGENT_FILE).write_text(json.dumps({
            "seat": "claude-1", "session": session, "code": "0" * 12, "version": "0.1.1", "package": "/old/kankan"}))
        assert cli.main(["stop", "--graceful", "--yes"]) == Status.USAGE_ERROR.exit_code
        err = capsys.readouterr().err
        assert "claude-1 runs kankan 0.1.1 from /old/kankan" in err
        assert holder.poll() is None
        state = v1.paths.seats_dir / "claude-1.state.json"
        assert not (state.exists() and json.loads(state.read_text()).get("stop_requested"))
    finally:
        holder.kill()
        holder.wait()


def test_stop_immediate_ends_the_partners_of_every_instance(project, fake_trello, holders, tmux_server):
    """Strong-weak T§6.4: an immediate stop leaves no partner process, a held instance's nor a free one's; the
    records stay, so the resumed lead's `partner list` shows what was stopped."""
    from kankan import partners
    from tests.partner_helpers import ended, fake_attempt
    hold(project, holders, "impl-claude-1", mode="stubborn")
    hold_card(project, fake_trello, "impl-claude-1")
    instances.create(project, "impl-claude-2", OPUS)
    held, held_folder = fake_attempt(project.paths, "impl-claude-1", "t-1")
    free, free_folder = fake_attempt(project.paths, "impl-claude-2", "t-9")
    stopall.stop_all(project, confirm=yes, say=lambda text: None, tmux=tmux_server)
    assert ended(held) and ended(free)
    assert partners.read_attempt(held_folder)["status"] == partners.read_attempt(free_folder)["status"] == "stopped"


def test_stop_immediate_with_only_a_partner_left_ends_it(project, holders, tmux_server):
    """A partner that outlived its launcher is reason enough to stop: `nothing_to_stop` counts active attempts."""
    from kankan import partners
    from tests.partner_helpers import ended, fake_attempt
    instances.create(project, "impl-claude-2", OPUS)
    orphan, folder = fake_attempt(project.paths, "impl-claude-2", "t-9")
    report = stopall.stop_all(project, confirm=yes, say=lambda text: None, tmux=tmux_server)
    assert not report.get("nothing_to_stop") and ended(orphan)
    assert partners.read_attempt(folder)["status"] == "stopped"


def test_stop_immediate_ends_the_partners_of_an_instance_that_no_longer_exists(project, holders, tmux_server):
    """An orphan attempt (its instance deleted, `reconcile --fix` not run yet) is ended too."""
    from kankan import partners
    from tests.partner_helpers import ended, fake_attempt
    orphan, folder = fake_attempt(project.paths, "impl-claude-9", "t-3")
    report = stopall.stop_all(project, confirm=yes, say=lambda text: None, tmux=tmux_server)
    assert not report.get("nothing_to_stop") and ended(orphan)
    assert partners.read_attempt(folder)["status"] == "stopped"


def test_stop_then_start_keeps_the_switches_enabled_on_the_cards(project, fake_trello, monkeypatch, tmux_server):
    """harness-enable F§11 test 7: `kankan stop` followed by `kankan start` runs `up` without a list, so a switch
    the user ticked on a setting card is not reset to the saved configuration."""
    monkeypatch.setattr(agents_up, "start_dispatcher", lambda *args, **kwargs: True)
    monkeypatch.setattr(agents_up, "wait_started", lambda *args, **kwargs: ([], []))
    monkeypatch.setattr(agents_up, "systemctl", lambda *args: [])
    agents_up.up(project, [])
    [impl] = [card for card in fake_trello.state["cards"].values()
              if card["idList"] == project.cfg.lists["kankan"] and card["name"] == "Implementation Agents"]
    [checklist] = [c for c in fake_trello.state["checklists"].values()
                   if c["idCard"] == impl["id"] and c["name"] == "codex"]
    [switch] = [item for item in checklist["checkItems"] if item["name"] == "codex enabled"]
    assert switch["state"] == "incomplete"
    fake_trello.user_tick_check_item(impl["id"], switch["id"], True)
    unit = agents_up.unit_path(project.paths)
    unit.parent.mkdir(parents=True, exist_ok=True)
    unit.write_text("[Unit]\n")
    stopped = stopall.stop_all(project, confirm=yes, say=lambda text: None, tmux=tmux_server)
    assert stopped["autostart"] == "disabled"
    stopall.start_all(project)
    [checklist] = [c for c in fake_trello.state["checklists"].values()
                   if c["idCard"] == impl["id"] and c["name"] == "codex"]
    items = {item["name"]: item["state"] == "complete" for item in checklist["checkItems"]}
    assert items["codex enabled"] is True
