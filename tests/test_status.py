"""``kankan status`` and ``kankan adapter check`` of version 0.2 (operations technical §9.1, agents technical §2.4;
operations functional §10 tests 10 and 20)."""
import json
import time
from datetime import datetime, timezone

import pytest

from kankan import boardsettings, checklists, clock, gitutil, usage
from kankan import globalcommands
from kankan.config import atomic_write_json, save_config
from kankan.refstore import instance_ref
from kankan import cli as v2_cli
from kankan import diag, dispatcher, dispatcherstate, ibranches, inspectorstate, instances, instancestate, messages, tune, workflow
from tests.helpers import bind_project

OPUS = "claude-opus55-medium"


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=False)
    monkeypatch.chdir(git_repo)
    return project


def label(fake, project, name):
    return fake.add_label(project.cfg.board_id, name, "purple")["id"]


def add_label(fake, card, label_id):
    with fake.lock:
        fake.state["cards"][card["id"]].setdefault("idLabels", []).append(label_id)


def set_reasons(project, reasons):
    dispatcherstate.update(project.paths, lambda state: setattr(state, "reasons", reasons))


def test_dependency_details_match_the_saved_reason_and_phase(project, fake_trello):
    lists = project.cfg.lists
    names = ("Waiting", "Moved", "Held", "State from an older release")
    waiting, moved, held, old = [fake_trello.add_card(lists["impl"], name)["id"] for name in names]
    target = fake_trello.add_card(lists["review"], "Pending target")
    detail = {"short": target["shortLink"], "title": target["name"], "state": "pending", "problems": [], "cycle": []}

    def save(state):
        state.reasons = {waiting: workflow.DEPENDENCY, moved: workflow.DEPENDENCY, held: workflow.HOLD,
                         old: workflow.DEPENDENCY}
        state.dependency_details = {ident: {"phase": "impl", "dependencies": [detail]}
                                    for ident in (waiting, moved, held)}

    dispatcherstate.update(project.paths, save)
    fake_trello.user_move(moved, lists["review"])
    data = diag.status(project)
    rows = {row["card"]: row for phase in data["phases"] for row in phase["waiting"]}
    assert rows[waiting]["dependencies"] == [detail]
    assert all("dependencies" not in rows[ident] for ident in (moved, held, old))
    line, = [line for line in diag.status_text(data).splitlines() if target["shortLink"] in line]
    assert "Pending target" in line and "pending" in line


def owned_branch(project, branch, *, ahead=0):
    """An owned `integration:` branch created at the default integration branch's tip, with ``ahead`` commits."""
    repo = project.paths.repo
    tip = gitutil.rev(repo, "refs/heads/kankan-agents")
    assert ibranches.create(project.refs, branch, tip, [])
    for number in range(ahead):
        parent = gitutil.rev(repo, f"refs/heads/{branch}")
        tree = gitutil.out(repo, ["rev-parse", f"{parent}^{{tree}}"]).strip()
        commit = gitutil.out(repo, ["commit-tree", tree, "-p", parent, "-m", f"work {number}"]).strip()
        gitutil.out(repo, ["update-ref", f"refs/heads/{branch}", commit])


def run(capsys, argv):
    code = v2_cli.main(argv)
    out, err = capsys.readouterr()
    return code, out, err


def test_status_waiting_reasons_and_dependency_integrated_elsewhere(project, fake_trello, capsys, tmp_path):
    """Operations T§9.1: per phase the waiting cards with the reasons of the dispatcher's last cycle (only cards still
    in that phase's list), the branch reasons of workflow T§5.4 rule 8, the instance lines (`blocked: worktree dirty
    since <time>`), and a dependent card whose dependency integrated into another branch says so; a dependency whose
    merge is already in the dependent card's branch is not reported."""
    lists = project.cfg.lists
    other = fake_trello.add_card(lists["done"], "Other branch work")
    add_label(fake_trello, other, label(fake_trello, project, "integration:26-cmsfix"))
    merged = fake_trello.add_card(lists["done"], "Default branch work")
    dependent = fake_trello.add_card(lists["analysis"], "Dependent")
    fake_trello.add_attachment(dependent["id"], f"https://trello.com/c/{other['shortLink']}")
    fake_trello.add_attachment(dependent["id"], f"https://trello.com/c/{merged['shortLink']}")
    owned_branch(project, "26-cmsfix", ahead=1)
    held = fake_trello.add_card(lists["impl"], "On hold")
    branches = fake_trello.add_card(lists["impl"], "Two branches")
    missing = fake_trello.add_card(lists["review"], "Branch gone")
    elsewhere = fake_trello.add_card(lists["review"], "Branch elsewhere")
    busy = fake_trello.add_card(lists["integration"], "Busy")
    moved = fake_trello.add_card(lists["done"], "Moved since the cycle")
    set_reasons(project, {
        dependent["id"]: workflow.DEPENDENCY, held["id"]: workflow.HOLD, branches["id"]: workflow.BRANCHES,
        missing["id"]: workflow.BRANCH_MISSING, elsewhere["id"]: workflow.BRANCH_ELSEWHERE,
        busy["id"]: dispatcher.BUSY.format(type=OPUS), moved["id"]: workflow.HOLD})
    instances.create(project, "impl-claude-1", OPUS)
    instancestate.update_state(project.paths, "impl-claude-1", lambda state: setattr(
        state, "worktree_blocked", {"since": "2026-12-01T10:00:00Z", "files": ["a.txt"]}))

    data = diag.status(project)
    by_phase = {phase["phase"]: phase for phase in data["phases"]}
    reasons = {row["short"]: row["reason"] for phase in data["phases"] for row in phase["waiting"]}
    assert reasons == {dependent["shortLink"]: "dependency", held["shortLink"]: "hold",
                       branches["shortLink"]: "branches", missing["shortLink"]: "branch_missing",
                       elsewhere["shortLink"]: "branch_elsewhere", busy["shortLink"]: f"type {OPUS} busy"}
    assert [row["short"] for row in by_phase["review"]["waiting"]] == [missing["shortLink"], elsewhere["shortLink"]]
    notes = by_phase["analysis"]["waiting"][0]["dependencies_elsewhere"]
    assert notes == [{"dependency": other["shortLink"], "branch": "26-cmsfix", "target": "kankan-agents"}]
    row = by_phase["impl"]["instances"][0]
    assert row["instance"] == "impl-claude-1" and row["type"] == OPUS
    assert row["blocked"] == [{"kind": "worktree dirty", "since": "2026-12-01T10:00:00Z", "files": ["a.txt"]}]
    assert data["board"] == {"version": 2, "bound": True, "problem": None}

    code, out, err = run(capsys, ["status"])
    assert code == 0, err
    assert "blocked: worktree dirty since 2026-12-01" in out
    assert f"dependency {other['shortLink']} was integrated into 26-cmsfix, not yet into kankan-agents" in out
    for reason in ("branches", "branch_missing", "branch_elsewhere", f"type {OPUS} busy"):
        assert reason in out
    assert moved["shortLink"] not in out

    # the dependency's merge reaches the dependent card's branch: no longer reported
    repo = project.paths.repo
    tip = gitutil.rev(repo, "refs/heads/kankan-agents")
    tree = gitutil.out(repo, ["rev-parse", f"{tip}^{{tree}}"]).strip()
    side = gitutil.out(repo, ["commit-tree", tree, "-p", tip, "-m", "side"]).strip()
    merge = gitutil.out(repo, ["commit-tree", tree, "-p", tip, "-p", side, "-m",
                               f"Merge\n\nKankan-Card: {other['shortLink']}\n"]).strip()
    gitutil.out(repo, ["update-ref", "refs/heads/kankan-agents", merge])
    data = diag.status(project)
    assert [row["dependencies_elsewhere"] for phase in data["phases"] for row in phase["waiting"]
            if row["short"] == dependent["shortLink"]] == [[]]


def test_status_and_doctor_show_integration_branches(project, fake_trello, capsys, tmp_path):
    """Operations F§10 test 10 : each owned `integration:` branch with
    its commits ahead of and behind the default integration branch, a warning when one is checked out, a deleted one
    as information."""
    owned_branch(project, "26-cmsfix", ahead=2)
    owned_branch(project, "26-gone")
    repo = project.paths.repo
    gitutil.out(repo, ["branch", "-D", "26-gone"])
    worktree = tmp_path / "user-wt"
    gitutil.out(repo, ["worktree", "add", "-q", str(worktree), "26-cmsfix"])
    data = diag.integration_branches(project)
    rows = {row["branch"]: row for row in data["branches"]}
    assert rows["26-cmsfix"]["ahead"] == 2 and rows["26-cmsfix"]["behind"] == 0
    assert rows["26-cmsfix"]["checked_out"] == [str(worktree)]
    assert rows["26-gone"]["exists"] is False
    code, out, err = run(capsys, ["status"])
    assert code == 0, err
    assert "26-cmsfix: 2 ahead of, 0 behind kankan-agents" in out
    assert f"warning: 26-cmsfix is checked out in {worktree}" in out
    assert "26-gone: deleted" in out
    from kankan import doctor
    checks = doctor.check_branches(project, fix=False)
    details = {check.detail: check for check in checks if check.name.startswith("integration:")}
    assert "26-cmsfix: 2 ahead of, 0 behind kankan-agents" in details
    [warning] = [check for text, check in details.items() if "checked out" in text]
    assert warning.status == doctor.WARN and str(worktree) in warning.detail
    assert any(text.startswith("26-gone: deleted") for text in details)


def test_status_reports_a_board_of_another_version(project, fake_trello, capsys):
    """A schema-2 clone whose board says another version: status still runs and states it."""
    from kankan.config import registry_block, write_registry_block
    board = fake_trello.state["boards"][project.cfg.board_id]
    board["desc"] = write_registry_block(board["desc"], {**registry_block(board["desc"]), "board-version": "3"})
    code, out, err = run(capsys, ["status", "--json"])
    assert code == 0, err
    data = json.loads(out)["data"]
    assert data["board"]["version"] == 3 and "upgrade kankan" in data["board"]["problem"]


CLAUDE_READY = "╭────╮\n│ > │\n╰────╯\n  ? for shortcuts\n"


def test_adapter_check_file_runs_offline(project, fake_trello, capsys, tmp_path):
    """Operations F§10 test 20, agents T§2.4: `adapter check` on a saved screen runs offline (no Trello request),
    needs `--harness`, and an override in `kankan.tune/agents.json` changes the classification."""
    screen = tmp_path / "screen.txt"
    screen.write_text("Working on it... MAGIC-MARKER\n")
    before = len(fake_trello.requests)
    code, out, err = run(capsys, ["adapter", "check", str(screen)])
    assert code != 0 and "--harness" in err
    code, out, err = run(capsys, ["adapter", "check", str(screen), "--harness", "claude", "--json"])
    assert code == 0, err
    assert json.loads(out)["data"]["state"] == "unknown"
    (project.main_checkout / "kankan.tune" / "agents.json").write_text(
        json.dumps({"claude": {"ready": ["MAGIC-MARKER"]}}))
    code, out, err = run(capsys, ["adapter", "check", str(screen), "--harness", "claude"])
    assert code == 0, err
    assert out.startswith("ready (pattern: MAGIC-MARKER)")
    assert messages.ADAPTER_STATUS_SAVED_SCREEN in out
    assert len(fake_trello.requests) == before


def test_adapter_check_reports_background_work(isolated_home):
    """Background work F§3, T§4: a saved screen of Claude Code ready with a background shell reports the matching
    pattern in the data and the text; one without reports ``null`` and no line."""
    from pathlib import Path
    (isolated_home / ".config" / "kankan" / "agents.json").unlink(missing_ok=True)  # the shipped adapters alone
    screens = Path(__file__).parent / "fixtures" / "screens"
    data, text = diag.adapter_check(str(screens / "ready__claude_background_shell.txt"), "claude", None, saved=True)
    assert data["state"] == "ready" and data["background"]
    assert messages.ADAPTER_BACKGROUND.format(pattern=data["background"]) in text.split("\n")
    data, text = diag.adapter_check(str(screens / "ready__claude_background_stale_line.txt"), "claude", None,
                                    saved=True)
    assert data["state"] == "ready" and data["background"] is None and "background work" not in text


def test_adapter_check_of_an_instance_reads_its_pane(project, capsys):
    """Agents T§2.4: an instance's pane, captured from its session, with its last status when the harness has a
    status channel."""
    instances.create(project, "impl-claude-1", OPUS)

    class FakeTmux:
        def pane_of_session(self, session):
            assert session.endswith("-impl-claude-1")
            return "%1"

        def capture(self, pane):
            return "Working on it... MAGIC-MARKER\n"

    (project.main_checkout / "kankan.tune" / "agents.json").write_text(
        json.dumps({"claude": {"ready": ["MAGIC-MARKER"]}}))
    data, text = diag.adapter_check("impl-claude-1", None, project.paths, saved=False, project=project,
                                    tmux=FakeTmux())
    assert data["instance"] == "impl-claude-1" and data["harness"] == "claude" and data["state"] == "ready"
    assert project.refs.read(instance_ref("impl-claude-1")) is not None


def test_f9_12_status_lists_an_open_fast_poll_window_until_it_closes(project, fake_trello, capsys, monkeypatch):
    """Fast-poll F§8, F§9 test 12: the card's name and the seconds left (rounded up), in data and text; nothing once
    the window closes."""
    import time as real_time
    from types import SimpleNamespace
    from kankan import fastpoll
    now = real_time.time()
    clock = {"now": now}
    monkeypatch.setattr(fastpoll, "time", SimpleNamespace(time=lambda: clock["now"]))
    monkeypatch.setattr(diag, "time", SimpleNamespace(time=lambda: clock["now"], localtime=real_time.localtime,
                                                      strftime=real_time.strftime))
    card = fake_trello.add_card(project.cfg.lists["kankan"], "Analysis Agents")
    path = project.paths.kankan_dir / "fast-poll.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"cursor": "", "windows": {card["id"]: {
        "kind": "settings", "name": "Analysis Agents", "noticed_at": now - 11.5}}}))
    window_seconds = project.settings.get("fast_window_seconds")
    data = diag.status(project)
    assert data["fast_poll"] == [{"card": card["id"], "name": "Analysis Agents",
                                  "seconds_left": window_seconds - 11}]  # remaining seconds rounded up
    code, out, err = run(capsys, ["status"])
    assert code == 0, err
    assert "fast-poll windows: Analysis Agents (" in out and " s left)" in out
    clock["now"] = now + window_seconds  # past the expiry
    assert diag.status(project)["fast_poll"] == []
    code, out, err = run(capsys, ["status"])
    assert "fast-poll" not in out


def test_setting_tree_status_shows_a_choice_in_progress(project, fake_trello, capsys):
    """Setting-tree F§8 test 6: the value in force with ``choice in progress on <card>``, from the saved judgement."""
    path = project.paths.kankan_dir / "board-settings.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"settings": {"teamreview": {
        "value": {"codex": "codex-gpt61sol-high"}, "progress": ["codex"], "revision": 1}}}))
    data = diag.status(project)
    assert data["settings_in_progress"] == [{"card": "Team Review Agents", "harness": "codex",
                                             "value": "codex-gpt61sol-high"}]
    code, out, err = run(capsys, ["status"])
    assert code == 0, err
    assert "codex: `codex-gpt61sol-high` in force, choice in progress on Team Review Agents" in out


# ---------------------------------------------------------------------- phase lines (status-format F§3, F§6)
CODEX = "codex-gpt61sol-medium"
DEFAULT_MAX = 5
PHASE_LINE_IMPL_8 = f"impl={OPUS}:8,{CODEX}:8 (opus 5.5 medium, max 8),(gpt 6.1 sol medium, max 8)"
PHASE_LINE_DEFAULT = "{phase}=" + f"{OPUS},{CODEX} (opus 5.5 medium, max 5),(gpt 6.1 sol medium, max 5)"


@pytest.fixture
def seeded(git_repo, fake_trello, monkeypatch):
    """A bound project with the setting cards, as after `kankan up`: ``configure`` saves the phase lists and applies the
    seeds the way `up` does."""
    project = bind_project(git_repo, fake_trello, monkeypatch)
    monkeypatch.chdir(git_repo)
    return project


def configure(project, phases, teamreview=(), partners=()):
    from kankan import boardsettings, settings_setup
    from kankan.config import save_config
    from kankan.model_catalog import parse_type
    cfg = {"phases": phases, "teamreview": list(teamreview), "partners": list(partners)}
    project.cfg.agents = cfg
    save_config(project.paths, project.cfg)
    adapters = boardsettings.adapters_for(project)
    parsed = {key: [parse_type(name, adapters) for name in cfg[key]] or None for key in ("teamreview", "partners")}
    settings_setup.apply_seeds(project, cfg, parsed["teamreview"], partners=parsed["partners"])


def entries(max_by_phase):
    return {phase: [{"type": OPUS, "max": maximum}, {"type": CODEX, "max": maximum}]
            for phase, maximum in max_by_phase.items()}


def phase_lines(text):
    return [line for line in text.splitlines() if line.partition("=")[0] in instances.PHASES and "=" in line.split()[0]]


def test_phase_lines_show_up_assignments_and_the_default_maximum(seeded):
    """Status-format F§6 test 1: `max default: 5` after the dispatcher line, then per phase the `kankan up` assignment
    and the spelled-out descriptions with the effort; `:<max>` only where the maximum differs from the default."""
    configure(seeded, entries({"analysis": 5, "impl": 8, "review": 5, "integration": 5}))
    lines = diag.status_text(diag.status(seeded)).splitlines()
    assert lines[0] == "Board: version 2"
    assert lines[1] == "Dispatcher: not running"
    assert lines[2] == "max default: 5"
    assert phase_lines("\n".join(lines)) == [
        PHASE_LINE_DEFAULT.format(phase="analysis"), PHASE_LINE_IMPL_8,
        PHASE_LINE_DEFAULT.format(phase="review"), PHASE_LINE_DEFAULT.format(phase="integration")]


def test_phase_line_first_word_round_trips_through_up(seeded):
    """Status-format F§6 test 2: the first word of each phase line parses with `kankan up`'s parser into the saved
    (type, max) lists."""
    from kankan import agents_up
    saved = entries({"analysis": 5, "impl": 8, "review": 5, "integration": 5})
    configure(seeded, saved)
    words = [line.split()[0] for line in phase_lines(diag.status_text(diag.status(seeded)))]
    assert len(words) == 4
    wanted = agents_up.parse_wanted(words)
    assert wanted.phases == {phase: [(entry["type"], entry["max"]) for entry in saved[phase]] for phase in saved}


def test_phase_line_names_the_type_in_force_not_the_saved_one(seeded):
    """Status-format F§6 test 3: the type ticked and applied on the setting card is shown with its effort, while the
    saved configuration keeps the type `kankan up` wrote."""
    configure(seeded, entries({"analysis": 5, "impl": 5, "review": 5, "integration": 5}))
    path = seeded.paths.kankan_dir / "board-settings.json"
    state = json.loads(path.read_text())
    state["settings"]["review"]["value"] = {"claude": "claude-opus55-high", "codex": CODEX}
    path.write_text(json.dumps(state))
    text = diag.status_text(diag.status(seeded))
    assert f"review=claude-opus55-high,{CODEX} (opus 5.5 high, max 5),(gpt 6.1 sol medium, max 5)" in text
    assert seeded.cfg.agents["phases"]["review"][0]["type"] == OPUS


def test_phase_line_shows_a_legacy_entry_without_maximum_as_one(seeded):
    """Status-format F§6 test 4: a saved entry without `max` is read as 1: `:1` and `max 1`."""
    configure(seeded, {phase: [{"type": OPUS, "max": 5}] for phase in instances.PHASES})
    seeded.cfg.agents["phases"]["analysis"] = [{"type": OPUS}]
    from kankan.config import save_config
    save_config(seeded.paths, seeded.cfg)
    text = diag.status_text(diag.status(seeded))
    assert f"analysis={OPUS}:1 (opus 5.5 medium, max 1)" in text.splitlines()
    assert f"review={OPUS} (opus 5.5 medium, max 5)" in text.splitlines()


def test_phase_lines_without_adapters_show_a_dash(seeded, monkeypatch):
    """Status-format F§6 test 5: harness definitions that cannot be loaded give `<phase>=-`, with no descriptions."""
    from kankan import boardsettings
    from kankan.errors import KankanError, Status
    configure(seeded, entries({"analysis": 5, "impl": 5, "review": 5, "integration": 5}))

    def broken(project):
        raise KankanError(Status.CONFIG_ERROR, "no harness definitions")

    monkeypatch.setattr(boardsettings, "adapters_for", broken)
    text = diag.status_text(diag.status(seeded))
    assert phase_lines(text) == [f"{phase}=-" for phase in instances.PHASES]


def test_status_json_reports_the_default_maximum_and_the_effort(seeded, capsys):
    """Status-format F§6 test 6: `max_default` at the top and an `effort` on every type, next to what was reported."""
    configure(seeded, entries({"analysis": 5, "impl": 8, "review": 5, "integration": 5}))
    code, out, err = run(capsys, ["status", "--json"])
    assert code == 0, err
    data = json.loads(out)["data"]
    assert data["max_default"] == DEFAULT_MAX
    types = [item for phase in data["phases"] for item in phase["types"]]
    assert len(types) == 8
    assert all(item["effort"] == "medium" and {"type", "display", "max"} <= set(item) for item in types)
    assert {item["max"] for phase in data["phases"] if phase["phase"] == "impl" for item in phase["types"]} == {8}


# ---------------------------------------------------------------------- free models (devin-harness T§8 "Marks")

def devin_phases(*types):
    return {phase: [{"type": name, "max": 5} for name in types] for phase in instances.PHASES}


def test_a_free_devin_type_is_marked_after_its_description_not_in_the_assignment(seeded, agent_path):
    from tests.helpers import enable_devin
    enable_devin(agent_path)
    configure(seeded, devin_phases("devin-swe21-medium", OPUS))
    text = diag.status_text(diag.status(seeded))
    line = f"analysis=devin-swe21-medium,{OPUS} (SWE-2.1 Medium medium, max 5) (free),(opus 5.5 medium, max 5)"
    assert line in text.splitlines()
    assert "devin-swe21-medium (free)" not in text
    # the assignment, the first word, still parses with `kankan up`
    from kankan import agents_up
    words = [row.split()[0] for row in phase_lines(text)]
    assert agents_up.parse_wanted(words).phases["analysis"] == [("devin-swe21-medium", 5), (OPUS, 5)]


def test_a_paid_devin_type_carries_no_mark(seeded, agent_path):
    from tests.helpers import enable_devin
    enable_devin(agent_path)
    configure(seeded, devin_phases("devin-opus55fast-high"))
    text = diag.status_text(diag.status(seeded))
    assert "(free)" not in text
    assert "analysis=devin-opus55fast-high (" in text


def test_status_json_gives_each_type_its_cost(seeded, agent_path, capsys):
    from tests.helpers import enable_devin
    enable_devin(agent_path)
    phases = devin_phases("devin-swe21-medium", OPUS)  # one type per harness in a phase
    phases["impl"] = [{"type": "devin-opus55fast-high", "max": 5}]
    configure(seeded, phases)
    code, out, err = run(capsys, ["status", "--json"])
    assert code == 0, err
    found = {phase["phase"]: {item["type"]: item["cost"] for item in phase["types"]}
             for phase in json.loads(out)["data"]["phases"]}
    assert found["analysis"] == {"devin-swe21-medium": "free", OPUS: None}
    assert found["impl"] == {"devin-opus55fast-high": "paid"}


def test_instance_limit_reason_in_both_status_formats(project, fake_trello, capsys, monkeypatch, agent_path):
    import os
    from kankan import boardsettings, checklists
    from kankan.config import save_config
    from tests.helpers import enable_devin
    from tests.test_dispatcher_cycle import idle_instance

    enable_devin(agent_path)
    agent_type = "devin-swe21-medium"
    project.cfg.agents = {"phases": {"analysis": [{"type": agent_type, "max": 2}]}}
    save_config(project.paths, project.cfg)
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type, **kwargs: "ok")
    waiting = fake_trello.add_card(project.cfg.lists["analysis"], "Waiting for Devin")
    checklists.ensure_items(project.board, project.trello.card(waiting["id"]), "Workflow",
                            [("only use devin for analysis", True)])
    fds = [idle_instance(project, name, agent_type) for name in ("analysis-devin-1", "analysis-devin-2")]
    try:
        def limited(state):
            state.state = "stalled"
            state.launcher_state = "limited"
        instancestate.update_state(project.paths, "analysis-devin-1", limited)
        report = dispatcher.cycle(project, start=lambda project, name: True)
        assert not report.assignments
        reason = "devin usage limit (analysis-devin-1)"
        code, output, error = run(capsys, ["status", "--json"])
        assert code == 0, error
        data = json.loads(output)["data"]
        assert any(row["reason"] == reason for phase in data["phases"] for row in phase["waiting"])
        code, output, error = run(capsys, ["status"])
        assert code == 0, error
        assert reason in output

        def recovered(state):
            state.state = "waitinguser"
            state.launcher_state = "waitinguser"
        instancestate.update_state(project.paths, "analysis-devin-1", recovered)
        report = dispatcher.cycle(project, start=lambda project, name: True)
        [assignment] = report.assignments
        assert (assignment.card, assignment.instance) == (waiting["id"], "analysis-devin-2")
        data = diag.status(project)
        assert all(row["reason"] != reason for phase in data["phases"] for row in phase["waiting"])
    finally:
        for fd in fds:
            os.close(fd)


# ---------------------------------------------------------------------- stopped agents (agent-stops T§4)

@pytest.fixture
def stopped_instance(project):
    """A live instance whose persisted stop can be changed by a test."""
    import os
    from tests.test_dispatcher_cycle import idle_instance

    name = "impl-claude-1"
    project.cfg.agents = {"phases": {"impl": [{"type": OPUS, "max": 1}]}}
    save_config(project.paths, project.cfg)
    fds = [idle_instance(project, name, OPUS)]
    yield name, fds
    for fd in fds:
        os.close(fd)


@pytest.mark.parametrize("reminded", [None, "2026-12-27T19:09:00Z"])
def test_agent_stops_20_status_shows_stop_and_reminder(project, stopped_instance, capsys, reminded):
    """A stopped working agent shows its stop and any reminder in text and JSON."""
    name, _ = stopped_instance
    since = "2026-12-27T19:07:00Z"

    def save(state):
        state.state = "working"
        state.stopped = {"since": since, "reminded_at": reminded}
    instancestate.update_state(project.paths, name, save)
    code, output, error = run(capsys, ["status", "--json"])
    assert code == 0, error
    [row] = [item for phase in json.loads(output)["data"]["phases"] for item in phase["instances"]]
    assert (row["state"], row["stopped_since"], row["reminded_at"]) == ("working", since, reminded)
    code, output, error = run(capsys, ["status"])
    assert code == 0, error
    [line] = [line for line in output.splitlines() if name in line]
    expected = messages.STATUS_STOPPED_REMINDED.format(since=diag._clock(since), reminded=diag._clock(reminded)) \
        if reminded else messages.STATUS_STOPPED.format(since=diag._clock(since))
    assert line.split()[2] == "stopped"
    assert expected in line
    row.update(gave_up=True, stop_requested=True)
    assert diag._instance_text(row)[0].index(expected) < diag._instance_text(row)[0].index(messages.STATUS_GAVE_UP)


@pytest.mark.parametrize("case", ["none", "dead", "not working", "bad since", "bad reminder"])
def test_agent_stops_21_status_omits_invalid_or_inapplicable_stop(project, stopped_instance, capsys, case):
    """Absent, inapplicable and malformed stop timestamps are not displayed."""
    import os
    name, fds = stopped_instance
    since = "2026-12-27T19:07:00Z"

    def save(state):
        state.state = "idle" if case == "not working" else "working"
        state.stopped = None if case == "none" else {
            "since": "invalid" if case == "bad since" else since,
            "reminded_at": "invalid" if case == "bad reminder" else "2026-12-27T19:09:00Z"}
    instancestate.update_state(project.paths, name, save)
    if case == "dead":
        os.close(fds.pop())
    code, output, error = run(capsys, ["status", "--json"])
    assert code == 0, error
    [row] = [item for phase in json.loads(output)["data"]["phases"] for item in phase["instances"]]
    assert row["stopped_since"] == (since if case == "bad reminder" else None)
    assert row["reminded_at"] is None
    code, output, error = run(capsys, ["status"])
    assert code == 0, error
    [line] = [line for line in output.splitlines() if name in line]
    assert ("(stopped since " in line) == (case == "bad reminder")
    assert "reminded at" not in line
    assert (line.split()[2] == "stopped") == (case == "bad reminder")


# ---------------------------------------------------------------------- why no Inspector starts (inspector-selection F§2)

def test_status_explains_why_no_harness_can_inspect_and_then_shows_the_type(project, fake_trello, capsys, monkeypatch,
                                                                           agent_path):
    """inspector-selection F§3 tests 3–4: dispatch judges the saved settings and the active blockers; both status
    formats show its wait, its changes, and the selected type once the inspection starts."""
    from kankan import boardconfig, inspector, inspector_dispatch, inspector_run, labels
    from kankan.boardreader import LIVE
    from tests.agent_helpers import CLAUDE, CODEX, configure
    from tests.helpers import MemoryState, enable_devin, write_settings

    configure(project, monkeypatch)
    enable_devin(agent_path)
    write_settings(project.main_checkout, {"inspector_enabled": True})
    disabled = {phase: {"value": {"claude": None}} for phase in boardconfig.PHASES}
    atomic_write_json(project.paths.kankan_dir / "board-settings.json",
                      boardconfig.SettingsState(settings=disabled).to_dict())
    source = fake_trello.add_card(project.cfg.lists["impl"], "Failed")
    labels.set_label(project, source["id"], project.cfg.labels["error"], "inactivity", MemoryState(),
                     attribution=inspector.Attribution(detail="no signal", agent_type=CODEX, phase="impl",
                                                       task_id="t1", screen="screen\n", screen_source="launcher"))
    launched = []
    monkeypatch.setattr(inspector_run, "launch", lambda project, occ_id, attempt_id: launched.append(occ_id))

    def step():
        inspector_dispatch.step(project, project.board.snapshot(LIVE), {})

    def shown():
        """The wait and the type of the one inspection, as the JSON form and the text form give them."""
        code, output, error = run(capsys, ["status", "--json"])
        assert code == 0, error
        [entry] = json.loads(output)["data"]["inspector"]
        code, output, error = run(capsys, ["status"])
        assert code == 0, error
        lines = output.splitlines()
        line = lines[lines.index(messages.STATUS_INSPECTOR) + 1]
        assert source["shortLink"] in line
        return entry["wait"], entry["agent_type"], line

    globalcommands.save(project.paths, {"codex": {"always": {"until": None, "name": None}}})
    step()
    wait, agent_type, line = shown()
    assert agent_type is None and not launched
    for reason in ("claude is disabled on Analysis Agents", "codex paused", "devin does not support inspections",
                   "agy Inspector executable `agy` is not installed"):
        assert reason in wait and reason in line, reason
    assert "\n" not in wait

    def limited(journal):
        [occ] = journal.occurrences.values()
        occ.blocks = {"codex": {"usage_limit": time.time() + 600}}
    inspectorstate.update(project.paths, limited)
    globalcommands.save(project.paths, {})
    step()
    wait, agent_type, line = shown()
    blocked = "codex blocked during the last inspection run (usage limit)"
    assert blocked in wait and blocked in line and "codex paused" not in wait and not launched

    # Exercise actual setting-card attribution for cost and verification while Codex backs off.
    unverified = "claude-sonnet5-medium"
    settings = {**disabled,
                "analysis": {"card_id": "analysis-settings", "value": {"claude": CLAUDE}},
                "impl": {"value": {"claude": unverified}}}
    atomic_write_json(project.paths.kankan_dir / "board-settings.json",
                      boardconfig.SettingsState(settings=settings,
                                                cards={"analysis-settings": {"costs": {"claude": CLAUDE}}}).to_dict())
    with monkeypatch.context() as checks:
        checks.setattr(boardsettings, "check_status",
                       lambda project, agent_type, **kwargs: "needed" if agent_type.name == unverified else "ok")
        step()
    wait, agent_type, line = shown()
    assert agent_type is None and not launched
    for reason in (blocked, f"{CLAUDE} refused for its cost on Analysis Agents", f"{unverified} model not verified"):
        assert reason in wait and reason in line, reason

    atomic_write_json(project.paths.kankan_dir / "board-settings.json",
                      boardconfig.SettingsState(settings=disabled).to_dict())

    def clear_blocks(journal):
        [occ] = journal.occurrences.values()
        occ.blocks.clear()
    inspectorstate.update(project.paths, clear_blocks)
    step()
    wait, agent_type, line = shown()
    assert launched and wait is None and agent_type == CODEX
    assert CODEX in line and "waiting" not in line


@pytest.mark.parametrize("blocker", ["instance", "logout", "model check"])
def test_inspector_status_reads_saved_harness_blockers(project, fake_trello, capsys, monkeypatch, agent_path, blocker):
    """The real dispatch context exposes each saved blocker in both status formats."""
    import os
    from kankan import boardconfig, inspector, inspector_dispatch, inspector_run, labels, login
    from kankan.boardreader import LIVE
    from tests.agent_helpers import CODEX, configure
    from tests.helpers import MemoryState, enable_devin, write_settings
    from tests.test_dispatcher_cycle import idle_instance

    configure(project, monkeypatch)
    enable_devin(agent_path)
    write_settings(project.main_checkout, {"inspector_enabled": True})
    disabled = {phase: {"value": {"claude": None}} for phase in boardconfig.PHASES}
    episodes = {}
    if blocker == "model check":
        episodes = {"codex": {"id": "codex-1", "contributors": [], "cause": "model check quota"}}
    atomic_write_json(project.paths.kankan_dir / "board-settings.json",
                      boardconfig.SettingsState(settings=disabled, limit_episodes=episodes).to_dict())
    source = fake_trello.add_card(project.cfg.lists["impl"], "Failed")
    labels.set_label(project, source["id"], project.cfg.labels["error"], "inactivity", MemoryState(),
                     attribution=inspector.Attribution(detail="no signal", agent_type=CODEX, phase="impl",
                                                       task_id="t1", screen="screen\n", screen_source="launcher"))
    launched = []
    monkeypatch.setattr(inspector_run, "launch", lambda project, occ_id, attempt_id: launched.append(occ_id))
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type, **kwargs: "ok")
    fd = None
    if blocker == "instance":
        fd = idle_instance(project, "impl-codex-1", CODEX)

        def stall(state):
            state.state, state.launcher_state = "stalled", "limited"
        instancestate.update_state(project.paths, "impl-codex-1", stall)
        reason = "codex usage limit (impl-codex-1)"
    elif blocker == "logout":
        login.mark_out(project, "codex", "impl-codex-1")
        reason = "codex logged out"
    else:
        reason = "Codex model check quota"

    def inspector_line():
        code, output, error = run(capsys, ["status"])
        assert code == 0, error
        lines = output.splitlines()
        line = lines[lines.index(messages.STATUS_INSPECTOR) + 1]
        assert source["shortLink"] in line
        return line

    try:
        inspector_dispatch.step(project, project.board.snapshot(LIVE), {})
        code, output, error = run(capsys, ["status", "--json"])
        assert code == 0, error
        [entry] = json.loads(output)["data"]["inspector"]
        assert reason in entry["wait"] and entry["agent_type"] is None and not launched
        assert reason in inspector_line()

        if blocker == "instance":
            def recover(state):
                state.state, state.launcher_state = "idle", "idle"
            instancestate.update_state(project.paths, "impl-codex-1", recover)
            inspector_dispatch.step(project, project.board.snapshot(LIVE), {})
            code, output, error = run(capsys, ["status", "--json"])
            assert code == 0, error
            [entry] = json.loads(output)["data"]["inspector"]
            assert launched and entry["agent_type"] == CODEX and entry["wait"] is None
            line = inspector_line()
            assert CODEX in line and "waiting" not in line
    finally:
        if fd is not None:
            os.close(fd)


# ---------------------------------------------------------------------- Antigravity quota recovery (agy-quota-resume)

AGY_TYPE = "agy-geminihelium-high"
RESET = datetime(2026, 12, 31, 3, 16).astimezone()
ASSIGNMENT = "a" * 16


@pytest.fixture
def quota_stall(project, fake_trello, agent_path):
    """A running ``impl-agy-1``, stalled with the card it holds: ``show(state, **recovery)`` changes its saved state
    and returns its status row and the text lines of `kankan status` below the instance."""
    import os
    from kankan.cards import Record
    from kankan.refstore import card_ref
    from tests.helpers import enable_agy
    from tests.test_dispatcher_cycle import idle_instance

    enable_agy(agent_path)
    project.cfg.agents = {"phases": {"impl": [{"type": AGY_TYPE, "max": 1}]}}
    save_config(project.paths, project.cfg)
    card = fake_trello.add_card(project.cfg.lists["impl"], "Stalled")
    record = Record(card=card["id"], short=card["shortLink"], stage="impl", holder="impl-agy-1",
                    holder_type=AGY_TYPE, assignment=ASSIGNMENT, held="assigned")
    project.refs.create(card_ref(card["id"]), project.refs.write_blob(record.to_dict()))
    fds = [idle_instance(project, "impl-agy-1", AGY_TYPE)]

    def stall(state):
        state.state, state.launcher_state = "stalled", "limited"
        state.task = {"id": "t-0", "card": card["id"], "assignment": ASSIGNMENT, "phase": "impl"}
        state.limit_recovery = {
            "card": card["id"], "assignment": ASSIGNMENT, "pid": 1, "start": 1, "token": "3:16 AM", "missing": False,
            "observed_at": "2026-12-30T23:42:00Z", "reset_at": RESET.isoformat(), "attempted": None,
            "not_before": None, "previous": "working", "declined": False, "released": False, "reason": None}
    instancestate.update_state(project.paths, "impl-agy-1", stall)

    def show(change=None, **recovery):
        def apply(state):
            if change is not None:
                change(state)
            if recovery:
                state.limit_recovery.update(recovery)
        instancestate.update_state(project.paths, "impl-agy-1", apply)
        [row] = [row for phase in diag.status(project)["phases"] for row in phase["instances"]]
        lines = diag._instance_text(row)
        return row, lines[1:]
    yield show, fds
    for fd in fds:
        os.close(fd)


@pytest.mark.parametrize("reason", [None, *messages.QUOTA_RECOVERY_REASONS])
def test_status_says_what_a_stalled_agy_instance_waits_for(quota_stall, capsys, reason):
    show, _ = quota_stall
    missing = reason == "unknown_reset"
    # a suspension is not stored as a reason: it is the held task's pending request (auto-resume T§9)
    change = None if reason != "suspension" else \
        lambda state: setattr(state, "suspend_requested", {"task_id": "t-0", "reason": "hold"})
    row, lines = show(change, reason=None if reason == "suspension" else reason, missing=missing)
    assert row["quota_recovery"] == {"reason": reason, "reset_at": None if missing else RESET.isoformat()}
    expected = messages.STATUS_QUOTA_RECOVERY.format(reset="2026-12-31 03:16") if reason is None else \
        messages.STATUS_QUOTA_WAITING.format(
            reason=messages.QUOTA_RECOVERY_REASONS[reason].format(reset="2026-12-31 03:16"))
    assert lines == [expected]
    code, output, error = run(capsys, ["status", "--json"])
    assert code == 0, error
    [printed] = [item for phase in json.loads(output)["data"]["phases"] for item in phase["instances"]]
    assert printed["quota_recovery"] == row["quota_recovery"]
    code, output, error = run(capsys, ["status"])
    assert code == 0, error
    assert expected in output.splitlines()


@pytest.mark.parametrize("stored,expected", [(None, "suspension"), ("draft", "draft"), ("no-reset", "unknown_reset")])
def test_status_gives_a_pending_suspension_after_any_other_reason(quota_stall, stored, expected):
    """auto-resume F§5: the request already recorded with the task counts like a pending one, but whatever else holds
    the input back, an unknown reset included, is shown instead."""
    show, _ = quota_stall

    def asked(state):
        state.task["suspend_cause"] = "hold"
    row, lines = show(asked, reason=None if stored == "no-reset" else stored, missing=stored == "no-reset")
    assert row["quota_recovery"]["reason"] == expected
    assert lines == [messages.STATUS_QUOTA_WAITING.format(
        reason=messages.QUOTA_RECOVERY_REASONS[expected].format(reset="2026-12-31 03:16"))]


@pytest.mark.parametrize("case", ["another assignment", "another card", "released", "not stalled", "logged out",
                                  "no record", "dead"])
def test_status_omits_a_quota_recovery_that_is_not_the_stall_of_the_running_instance(quota_stall, case):
    import os
    show, fds = quota_stall
    assert "quota_recovery" in show()[0]
    change, fields = None, {}
    if case == "another assignment":
        fields = {"assignment": "b" * 16}
    elif case == "another card":
        fields = {"card": "0" * 24}
    elif case == "released":
        fields = {"released": True}
    elif case == "not stalled":
        def change(state):
            state.state, state.launcher_state = "working", "working"
    elif case == "logged out":
        def change(state):
            state.state, state.launcher_state = "stalled", "logged_out"
    elif case == "no record":
        def change(state):
            state.limit_recovery = None
    else:
        os.close(fds.pop())
    row, lines = show(change, **fields)
    assert "quota_recovery" not in row and lines == []


def test_status_has_no_quota_recovery_for_a_stalled_instance_of_another_harness(project, fake_trello):
    import os
    from tests.test_dispatcher_cycle import idle_instance

    fd = idle_instance(project, "impl-claude-1", "claude-opus55-medium")
    project.cfg.agents = {"phases": {"impl": [{"type": "claude-opus55-medium", "max": 1}]}}
    save_config(project.paths, project.cfg)
    try:
        def limited(state):
            state.state, state.launcher_state = "stalled", "limited"
        instancestate.update_state(project.paths, "impl-claude-1", limited)
        [row] = [row for phase in diag.status(project)["phases"] for row in phase["instances"]]
        assert row["state"] == "stalled" and "quota_recovery" not in row
        assert diag._instance_text(row)[1:] == []
    finally:
        os.close(fd)


# ---------------------------------------------------------------------- team review and partner lines (status-settings)

SONNET = "claude-sonnet5-medium"
OPUS_HIGH = "claude-opus55-high"
CODEX_HIGH = "codex-gpt61sol-high"


def stored_values(project, **values):
    """Replace the applied card values of the optional settings (harness -> type or None); {} leaves the saved seed."""
    path = project.paths.kankan_dir / "board-settings.json"
    state = json.loads(path.read_text())
    for key, value in values.items():
        state["settings"].setdefault(key, {})["value"] = value
    path.write_text(json.dumps(state))


def save_agents(project, **changes):
    from kankan.config import save_config
    project.cfg.agents.update(changes)
    save_config(project.paths, project.cfg)


def drop_harness(monkeypatch, harness):
    from kankan import boardsettings
    real = boardsettings.adapters_for
    monkeypatch.setattr(boardsettings, "adapters_for",
                        lambda project: {name: adapter for name, adapter in real(project).items() if name != harness})


def optional_lines(text):
    """The two lines immediately before `Setting cards:`."""
    lines = text.splitlines()
    end = lines.index(messages.STATUS_SETTINGS)
    return lines[end - 2:end]


def assert_settings(project, teamreview, partners):
    """Both JSON fields and both text lines for the expected lists (None: unavailable)."""
    data = diag.status(project)
    assert (data["settings"]["teamreview"], data["settings"]["partners"]) == (teamreview, partners)
    expected = [f"{key} unavailable" if names is None else f"{key}={','.join(names)}"
                for key, names in (("teamreview", teamreview), ("partners", partners))]
    assert optional_lines(diag.status_text(data)) == expected


@pytest.fixture
def optional(seeded):
    """``seeded`` with the four phases configured and both optional lists empty."""
    configure(seeded, entries({phase: 5 for phase in instances.PHASES}))
    return seeded


def test_optional_lines_show_full_types_in_harness_order_and_round_trip_through_up(seeded, capsys):
    """Status-settings F§3 test 1: both lists, saved in reverse order, are shown in harness order, and both lines
    parse together with `kankan up` into the same types."""
    from kankan import agents_up, boardsettings
    configure(seeded, entries({phase: 5 for phase in instances.PHASES}),
              teamreview=[CODEX_HIGH, OPUS_HIGH], partners=[CODEX, SONNET])
    teamreview, partners = [OPUS_HIGH, CODEX_HIGH], [SONNET, CODEX]
    assert_settings(seeded, teamreview, partners)
    lines = optional_lines(diag.status_text(diag.status(seeded)))
    wanted = agents_up.parse_wanted(lines)
    _, parsed_teamreview, parsed_partners = agents_up.validate(wanted, boardsettings.adapters_for(seeded))
    assert [t.name for t in parsed_teamreview] == teamreview and [t.name for t in parsed_partners] == partners
    code, out, err = run(capsys, ["status", "--json"])
    assert code == 0, err
    settings = json.loads(out)["data"]["settings"]
    assert (settings["teamreview"], settings["partners"]) == (teamreview, partners)


def test_optional_lines_with_nothing_selected_are_explicit_clearing_assignments(optional, capsys):
    """Status-settings F§3 test 2: both empty lists keep both assignments, which `kankan up` reads as [], not None."""
    from kankan import agents_up
    assert_settings(optional, [], [])
    wanted = agents_up.parse_wanted(optional_lines(diag.status_text(diag.status(optional))))
    assert wanted.teamreview == [] and wanted.partners == []
    code, out, err = run(capsys, ["status", "--json"])
    assert code == 0, err
    settings = json.loads(out)["data"]["settings"]
    assert settings["teamreview"] == [] and settings["partners"] == []


def test_optional_lines_show_the_applied_override_and_deselection_not_the_saved_lists(optional):
    """Status-settings F§3 test 2: an applied override and an applied deselection win over differing saved lists."""
    save_agents(optional, teamreview=[OPUS, CODEX], partners=[SONNET, CODEX])
    stored_values(optional, teamreview={"claude": OPUS_HIGH}, partners={"claude": None, "codex": None})
    assert_settings(optional, [OPUS_HIGH, CODEX], [])


def test_optional_lines_keep_the_last_applied_choice_while_an_edit_is_pending(optional):
    """Status-settings F§1: a choice in progress leaves the last applied choice visible."""
    save_agents(optional, teamreview=[CODEX], partners=[])
    stored_values(optional, teamreview={"claude": None, "codex": CODEX_HIGH}, partners={})
    path = optional.paths.kankan_dir / "board-settings.json"
    state = json.loads(path.read_text())
    state["settings"]["teamreview"]["progress"] = ["codex"]
    path.write_text(json.dumps(state))
    assert_settings(optional, [CODEX_HIGH], [])


@pytest.mark.parametrize("flags", [[], ["--verbose"]])
def test_optional_lines_follow_the_integration_rows(optional, fake_trello, capsys, flags):
    """Status-settings F§1: the lines come after the integration instance, waiting card and dependency rows, directly
    before `Setting cards:`."""
    card = fake_trello.add_card(optional.cfg.lists["integration"], "Waiting integration")
    target = fake_trello.add_card(optional.cfg.lists["review"], "Pending target")
    detail = {"short": target["shortLink"], "title": target["name"], "state": "pending", "problems": [], "cycle": []}

    def save(state):
        state.reasons = {card["id"]: workflow.DEPENDENCY}
        state.dependency_details = {card["id"]: {"phase": "integration", "dependencies": [detail]}}

    dispatcherstate.update(optional.paths, save)
    instances.create(optional, "integration-claude-1", OPUS)
    code, out, err = run(capsys, ["status", *flags])
    assert code == 0, err
    lines = out.splitlines()
    assert optional_lines(out) == ["teamreview=", "partners="]
    start = lines.index("teamreview=")
    for needle in ("integration-claude-1", card["shortLink"], target["shortLink"]):
        assert any(needle in line for line in lines[:start]), needle


def test_a_stale_type_makes_only_its_list_unavailable(optional):
    """Status-settings F§3 test 4: a type no longer offered hides the whole list it is in, not the other one."""
    stored_values(optional, teamreview={"claude": "claude-opus9-medium", "codex": CODEX},
                  partners={"claude": SONNET, "codex": None})
    assert_settings(optional, None, [SONNET])


def test_a_type_stored_under_another_harness_is_unavailable(optional):
    stored_values(optional, teamreview={"claude": CODEX}, partners={"claude": None, "codex": CODEX})
    assert_settings(optional, None, [CODEX])


@pytest.mark.parametrize("saved, stored, expected", [
    ([CODEX], {}, None),  # a saved choice alone
    ([], {"codex": CODEX}, None),  # a stored selection alone
    ([CODEX], {"codex": None}, []),  # an applied deselection overrides the saved type
], ids=["saved", "stored", "deselected"])
def test_a_choice_of_an_absent_harness(optional, monkeypatch, saved, stored, expected):
    """Status-settings F§3 test 4: a selection of a harness that is not installed makes the list unavailable."""
    save_agents(optional, teamreview=[], partners=saved)
    stored_values(optional, teamreview={}, partners=stored)
    drop_harness(monkeypatch, "codex")
    assert_settings(optional, [], expected)


def test_clearing_the_saved_list_disables_an_absent_harness(seeded, fake_trello, monkeypatch):
    """harness-enable F§5: `kankan up partners=` unticks the harness's switch, even when the harness is absent."""
    from kankan import boardconfig, boardsettings, settings_setup
    configure(seeded, entries({phase: 5 for phase in instances.PHASES}), partners=[CODEX])
    fake_trello.pass_time(boardconfig.SETTLE_SECONDS + 20)
    boardsettings.refresh(seeded)  # judged: the choice is stored, not only the seed
    drop_harness(monkeypatch, "codex")
    cfg = {**seeded.cfg.agents, "partners": []}
    save_agents(seeded, partners=[])
    settings_setup.apply_seeds(seeded, cfg, None, partners=[])
    state = json.loads((seeded.paths.kankan_dir / "board-settings.json").read_text())
    assert state["settings"]["partners"]["value"]["codex"] is None
    assert_settings(seeded, [], [])


@pytest.mark.parametrize("saved", [
    "claude-opus55-medium", [OPUS, 3], [OPUS, "claude"], [OPUS, OPUS_HIGH],
], ids=["not-a-list", "not-a-string", "no-dash", "two-of-a-harness"])
def test_malformed_saved_data_makes_only_its_list_unavailable(optional, saved):
    save_agents(optional, teamreview=saved, partners=[SONNET])
    stored_values(optional, teamreview={}, partners={})
    assert_settings(optional, None, [SONNET])


def test_a_missing_saved_list_is_empty(optional):
    del optional.cfg.agents["teamreview"]
    save_agents(optional, partners=[SONNET])
    stored_values(optional, teamreview={}, partners={})
    assert_settings(optional, [], [SONNET])


def test_optional_lines_without_adapters_are_unavailable(optional, monkeypatch):
    """Status-settings F§3 test 3: with no harness definitions neither line offers a clearing assignment."""
    from kankan import boardsettings
    from kankan.errors import KankanError, Status

    def broken(project):
        raise KankanError(Status.CONFIG_ERROR, "no harness definitions")

    monkeypatch.setattr(boardsettings, "adapters_for", broken)
    assert_settings(optional, None, None)
    data = diag.status(optional)
    assert data["settings"]["adapter_error"] == "no harness definitions"
    text = diag.status_text(data)
    assert "teamreview=" not in text and "partners=" not in text
    assert "no harness definitions" in text


def test_optional_lines_on_an_unbound_board(optional, fake_trello):
    """Status-settings F§2: the normal report has the settings even when the board is unbound."""
    save_agents(optional, teamreview=[CODEX], partners=[SONNET])
    stored_values(optional, teamreview={}, partners={})
    fake_trello.state["boards"][optional.cfg.board_id]["desc"] = ""
    assert diag.status(optional)["board"]["bound"] is False
    assert_settings(optional, [CODEX], [SONNET])


def test_status_reports_invalid_skip_rules(project, capsys):
    """review-skip F§8 test 3: `kankan status` shows the invalid setting."""
    path = project.main_checkout / tune.TUNE_DIR / tune.COMMITTED_FILE
    path.parent.mkdir(exist_ok=True)
    tune.write_value(path, "skip_objections_when", "effects = minor;")
    [problem] = diag.status(project)["settings_problems"]
    assert "skip_objections_when" in problem and "effects = minor;" in problem
    code, out, _ = run(capsys, ["status"])
    assert code == 0 and problem in out


def test_status_asks_to_rename_the_former_skip_all_tests_key(project, capsys):
    """Skip-focused-tests F§4 test 10: `kankan status` reports the former key with its line and the new key."""
    path = project.main_checkout / tune.TUNE_DIR / tune.COMMITTED_FILE
    path.parent.mkdir(exist_ok=True)
    path.write_text((path.read_text() if path.exists() else "") + "workflow.skip-all-tests=yes\n")
    problem = messages.TUNE_RENAMED_KEY.format(file=f"{tune.TUNE_DIR}/{tune.COMMITTED_FILE}",
                                               line=len(path.read_text().splitlines()), key="workflow.skip-all-tests",
                                               new="workflow.skip-focused-tests")
    assert diag.status(project)["settings_problems"] == [problem]
    code, out, _ = run(capsys, ["status"])
    assert code == 0 and problem in out


# ---------------------------------------------------------------------- harnesses enabled on the setting cards (harness-enable T§9)

def test_card_only_harness_has_maximum_five_and_the_phase_line_round_trips(seeded):
    """harness-enable F§11 test 5: a harness enabled only on a phase card is listed in the phase's types with
    `max 5`; the first word of the status line parses back as that assignment."""
    from kankan import agents_up
    from kankan.config import save_config
    configure(seeded, entries({"analysis": 2, "impl": 5, "review": 5, "integration": 5}))
    seeded.cfg.agents["phases"]["analysis"] = [{"type": OPUS, "max": 2}]
    save_config(seeded.paths, seeded.cfg)
    path = seeded.paths.kankan_dir / "board-settings.json"
    state = json.loads(path.read_text())
    state["settings"].setdefault("analysis", {}).setdefault("value", {})["codex"] = CODEX
    path.write_text(json.dumps(state))  # codex is enabled on the card alone
    data = diag.status(seeded)
    types = {item["type"]: item for item in data["phases"][0]["types"]}
    assert types[OPUS]["max"] == 2 and types[CODEX]["max"] == 5
    line = f"analysis={OPUS}:2,{CODEX} (opus 5.5 medium, max 2),(gpt 6.1 sol medium, max 5)"
    assert line in diag.status_text(data).splitlines()
    wanted = agents_up.parse_wanted([line.split()[0]])
    assert wanted.phases["analysis"] == [(OPUS, 2), (CODEX, 5)]


def test_disabled_and_not_in_use_status_lines_without_a_duplicate_progress_line(seeded):
    """harness-enable F§11 test 4 and T§9: a choice in progress of a harness without a type is shown as
    `not in use` once, the JSON entry keeps `value` null, and without the progress entry the line is `disabled`."""
    configure(seeded, entries({phase: 5 for phase in instances.PHASES}))
    path = seeded.paths.kankan_dir / "board-settings.json"
    state = json.loads(path.read_text())
    state["settings"]["review"]["value"] = {"claude": OPUS, "codex": None}
    state["settings"]["review"]["progress"] = ["codex"]
    path.write_text(json.dumps(state))
    data = diag.status(seeded)
    assert {"card": "Review Agents", "harness": "codex", "value": None} in data["settings_in_progress"]
    text = diag.status_text(data)
    assert "  codex: not in use, choice in progress on Review Agents" in text
    assert text.count("choice in progress on Review Agents") == 1
    assert "in force, choice in progress on Review Agents" not in text
    state["settings"]["review"].pop("progress")
    path.write_text(json.dumps(state))
    data = diag.status(seeded)
    assert data["settings_in_progress"] == []
    assert "  review: codex disabled" in diag.status_text(data)


# ---------------------------------------------------------------------- the usage section (harness-usage F§5, T§8)

def cache_reading(project, harness, short=None, week=None, age=65, error=None, read=True):
    """A cache entry as a reading ``age`` seconds old left it."""
    at = clock.now().timestamp() - age
    adapter = boardsettings.adapters_for(project)[harness]
    usage._store(usage.cache_key(adapter), {"short": short, "week": week, "at": at if read else None,
                                            "tried_at": at, "error": error})


def window(name, used, resets_at=None):
    return {"name": name, "used": used, "resets_at": resets_at}


def serve(monkeypatch, *harnesses):
    monkeypatch.setattr(boardsettings, "serving", lambda project, phase: list(harnesses) if phase == "impl" else [])


def usage_lines(project):
    lines = diag.status_text(diag.status(project)).splitlines()
    if messages.STATUS_USAGE not in lines:
        return []
    rows = lines[lines.index(messages.STATUS_USAGE) + 1:]
    return rows[:next((i for i, line in enumerate(rows) if not line.startswith("  ")), len(rows))]


def local(stamp):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(stamp))


def test_status_shows_the_usage_of_the_serving_harnesses(project, monkeypatch):
    serve(monkeypatch, "claude")
    reset = int(clock.now().timestamp()) + 7200
    cache_reading(project, "claude", window("5h", 59, reset), window("week", 49.0, reset + 3600))
    cache_reading(project, "codex", window("5h", 0), window("week", 0))  # serves no phase
    assert usage_lines(project) == [
        f"  claude: 5h 41% left, resets {local(reset)}; week 51% left, resets {local(reset + 3600)} (read 1 min ago)"]
    entry, = diag.status(project)["usage"]
    assert set(entry) == {"harness", "short", "week", "read_at", "failed", "reason"}
    assert entry["short"] == {"name": "5h", "left": 41.0, "resets_at": clock.iso(datetime.fromtimestamp(reset, timezone.utc))}
    assert (entry["harness"], entry["failed"], entry["reason"]) == ("claude", False, None)


@pytest.mark.parametrize("used, shown", [(100, "0"), (99.6, "<1"), (99, "1"), (33.3, "66"), (0.2, "99")])
def test_status_percentage_never_hides_or_invents_an_allowance(project, monkeypatch, used, shown):
    serve(monkeypatch, "claude")
    cache_reading(project, "claude", week=window("week", used))
    assert usage_lines(project) == [f"  claude: week {shown}% left (read 1 min ago)"]


def test_status_keeps_a_reading_when_the_last_attempt_failed(project, monkeypatch):
    serve(monkeypatch, "claude")
    cache_reading(project, "claude", window("5h", 10), age=600, error="timed out")
    assert usage_lines(project) == ["  claude: 5h 90% left (read 10 min ago, last reading failed)"]


def test_status_names_why_the_usage_is_unknown(project, monkeypatch):
    serve(monkeypatch, "claude", "codex")
    assert usage_lines(project) == ["  claude: unknown (not read yet)", "  codex: unknown (not read yet)"]
    cache_reading(project, "claude", error="no answer", read=False)
    cache_reading(project, "codex")
    assert usage_lines(project) == ["  claude: unknown (reading failed)",
                                    "  codex: unknown (not reported by the harness)"]
    assert [entry["reason"] for entry in diag.status(project)["usage"]] == ["reading failed",
                                                                            "not reported by the harness"]


def test_status_names_a_harness_without_a_usage_source(project, monkeypatch):
    serve(monkeypatch, "claude")
    loaded = boardsettings.adapters_for(project)
    loaded["claude"].usage = {}
    monkeypatch.setattr(boardsettings, "adapters_for", lambda project: loaded)
    assert usage_lines(project) == ["  claude: unknown (not supported)"]


def test_status_has_no_usage_section_without_a_serving_harness(project, monkeypatch):
    serve(monkeypatch)
    data = diag.status(project)
    assert data["usage"] == [] and messages.STATUS_USAGE not in diag.status_text(data).splitlines()


def test_status_shows_the_paused_harnesses(project, monkeypatch):
    """global-pause T§7: `paused` in the data, and the line before `Usage:` only while a harness is paused."""
    serve(monkeypatch, "claude")
    end = (int(clock.now().timestamp()) // 60 + 120) * 60
    assert diag.status(project)["paused"] == {}
    assert "Paused:" not in diag.status_text(diag.status(project))
    globalcommands.save(project.paths, {"claude": {"short": {"until": end, "name": "5h"}},
                                        "codex": {"always": {"until": None, "name": None}}})
    data = diag.status(project)
    assert data["paused"] == {"claude": clock.iso(datetime.fromtimestamp(end, timezone.utc)), "codex": None}
    lines = diag.status_text(data).splitlines()
    line = f"Paused: claude until {local(end)}, codex"
    assert line in lines and lines.index(line) < lines.index(messages.STATUS_USAGE)


def test_status_shows_what_keeps_a_ticked_card_waiting(project, fake_trello, monkeypatch):
    """force-start F§5: not the busy agent, which the tick ignores, but what remains."""
    project.cfg.agents = {"phases": {"impl": [{"type": OPUS, "max": 1}]}}
    save_config(project.paths, project.cfg)
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type, **kwargs: "ok")
    used_up = usage.UsageView(0.0, {"claude": usage.Allowance(0.0, None, 50.0, None)}, frozenset())
    monkeypatch.setattr(usage, "view", lambda project: used_up)
    instances.create(project, "impl-claude-1", OPUS)
    instancestate.update_state(project.paths, "impl-claude-1", lambda state: setattr(state, "state", "working"))
    monkeypatch.setattr(dispatcher, "recover", lambda *args: frozenset())
    cards = [fake_trello.add_card(project.cfg.lists["impl"], name)["id"] for name in ("Unticked", "Ticked")]
    checklists.ensure_items(project.board, project.trello.card(cards[1]), checklists.USER_COMMANDS,
                            [(checklists.FORCE_START, True)])
    dispatcher.cycle(project, start=lambda project, name: True)
    data = diag.status(project)
    reasons = {row["card"]: row["reason"] for phase in data["phases"] for row in phase["waiting"]}
    assert reasons[cards[1]].startswith("claude allowance used up")
    assert reasons[cards[0]] == dispatcher.BUSY.format(type=OPUS)


# ---------------------------------------------------------------------- the usage reserve (usage-reserve F§7, T§10)

def reserve_on(project, *harnesses):
    """The `reserve ...` items of ``harnesses`` ticked, as the dispatcher records it."""
    atomic_write_json(globalcommands.state_path(project.paths), {"pauses": {}, "reserves": sorted(harnesses)})


def reserve_line(project):
    lines = diag.status_text(diag.status(project)).splitlines()
    found = [line for line in lines if line.startswith("Usage reserve:")]
    return found[0] if found else None


def iso(stamp):
    return clock.iso(datetime.fromtimestamp(stamp, timezone.utc))


def test_status_shows_each_reserve_and_whether_it_holds(project, monkeypatch):
    """usage-reserve F§7: the line comes after `Paused:` and before `Usage:`, with the end while the reserve holds."""
    serve(monkeypatch, "claude", "codex")
    reset = int(clock.now().timestamp()) + 7200
    cache_reading(project, "claude", window("5h", 85, reset), window("week", 20, reset + 86400))
    cache_reading(project, "codex", window("5h", 10, reset), window("week", 20, reset + 86400))
    globalcommands.save(project.paths, {"devin": {"always": {"until": None, "name": None}}})
    pauses = json.loads(globalcommands.state_path(project.paths).read_text())["pauses"]
    atomic_write_json(globalcommands.state_path(project.paths), {"pauses": pauses, "reserves": ["claude", "codex"]})
    data = diag.status(project)
    assert data["usage_reserve"] == [{"harness": "claude", "limit": 80, "holds": True, "until": iso(reset - 1800)},
                                     {"harness": "codex", "limit": 80, "holds": False, "until": None}]
    line = f"Usage reserve: claude above 80% (in force until {local(reset - 1800)}), codex above 80%"
    assert reserve_line(project) == line
    lines = diag.status_text(data).splitlines()
    assert lines.index("Paused: devin") < lines.index(line) < lines.index(messages.STATUS_USAGE)


def test_status_reserve_with_an_unknown_end(project, monkeypatch):
    """usage-reserve F§7: a window without a known reset holds the reserve, with no end to show."""
    serve(monkeypatch, "claude")
    cache_reading(project, "claude", window("5h", 90))
    reserve_on(project, "claude")
    assert diag.status(project)["usage_reserve"] == [{"harness": "claude", "limit": 80, "holds": True, "until": None}]
    assert reserve_line(project) == "Usage reserve: claude above 80% (in force)"


def test_status_reserve_of_a_used_up_harness_does_not_hold(project, monkeypatch):
    """usage-reserve F§4: a used-up harness is used up, not reserved."""
    serve(monkeypatch, "claude")
    cache_reading(project, "claude", window("5h", 100, int(clock.now().timestamp()) + 7200))
    reserve_on(project, "claude")
    assert diag.status(project)["usage_reserve"] == [{"harness": "claude", "limit": 80, "holds": False, "until": None}]


def test_status_has_no_reserve_line_without_a_reserve_on(project, monkeypatch):
    """usage-reserve T§10: the list is empty and the line is not printed."""
    serve(monkeypatch, "claude")
    cache_reading(project, "claude", window("5h", 90))
    assert diag.status(project)["usage_reserve"] == []
    assert reserve_line(project) is None


# ---------------------------------------------------------------------- turbo mode (turbo-mode F§7, T§7)

def test_status_shows_the_turbo_line_after_paused_and_reserve_and_before_usage(project, monkeypatch):
    """turbo-mode F§7, T§7: `turbo` in the data, and the `Turbo:` line after `Paused:`/`Usage reserve:` and before
    `Usage:`."""
    serve(monkeypatch, "claude")
    cache_reading(project, "claude", window("5h", 90, int(clock.now().timestamp()) + 7200))
    data = diag.status(project)
    assert "turbo" in data and data["turbo"]["state"] == "on" and data["turbo"]["active"] is True
    lines = diag.status_text(data).splitlines()
    turbo_line = messages.STATUS_TURBO_ON_IDLE.format(remaining=30)
    assert turbo_line in lines and lines.index(turbo_line) < lines.index(messages.STATUS_USAGE)

    globalcommands.save(project.paths, {"devin": {"always": {"until": None, "name": None}}})
    pauses = json.loads(globalcommands.state_path(project.paths).read_text())["pauses"]
    atomic_write_json(globalcommands.state_path(project.paths), {"pauses": pauses, "reserves": ["claude"]})
    lines = diag.status_text(diag.status(project)).splitlines()
    reserve = next(line for line in lines if line.startswith("Usage reserve:"))
    assert lines.index("Paused: devin") < lines.index(reserve) < lines.index(turbo_line) \
        < lines.index(messages.STATUS_USAGE)

    atomic_write_json(globalcommands.state_path(project.paths), {"pauses": pauses, "reserves": []})
    lines = diag.status_text(diag.status(project)).splitlines()
    assert lines.index("Paused: devin") < lines.index(turbo_line) < lines.index(messages.STATUS_USAGE)


@pytest.mark.parametrize("groups, expected", [
    ([{"name": "Gemini Models", "buckets": [{"id": "gemini-5h", "remaining_fraction": 0}]},
      {"name": "Claude and GPT models", "buckets": [{"id": "3p-5h", "remaining_fraction": 0.75}]}],
     ["  agy: 5h 0% left (read 1 min ago)", "  agy3p: 5h 75% left (read 1 min ago)"]),
    ([{"name": "Gemini Models", "buckets": [{"id": "gemini-5h", "remaining_fraction": 0.6}]},
      {"name": "Claude and GPT models", "buckets": [{"id": "3p-5h", "remaining_fraction": 0}]}],
     ["  agy: 5h 60% left (read 1 min ago)", "  agy3p: 5h 0% left (read 1 min ago)"]),
    ([{"name": "Other", "buckets": [{"window": "5h", "remaining_fraction": 0.5}]},
      {"name": "New quota", "buckets": [{"window": "5h", "remaining_fraction": 0.25}]}],
     ["  agy: 5h 25% left (read 1 min ago)", "  agy3p: 5h 25% left (read 1 min ago)"]),
    ([{"name": "Claude and GPT models", "buckets": [{"id": "3p-5h", "remaining_fraction": 0.75}]}],
     ["  agy: unknown (not reported by the harness)", "  agy3p: 5h 75% left (read 1 min ago)"]),
])
def test_antigravity_group_usage_lines(project, monkeypatch, agent_path, tmp_path, groups, expected):
    """agy-quota-groups F§8 tests 4 and 10: both lines come from one Antigravity reading."""
    from tests.helpers import enable_agy

    enable_agy(agent_path)
    scenario = tmp_path / "usage.json"
    scenario.write_text(json.dumps({"agy": {"agy_usage": {"status": "SUCCESS", "command": {"data": {
        "groups": groups}}}}}))
    monkeypatch.setenv("FAKE_AGENT_SCENARIO", str(scenario))
    serve(monkeypatch, "agy", "agy3p")
    adapter = boardsettings.adapters_for(project)["agy"]
    reading = usage.read(adapter)
    usage._store(usage.cache_key(adapter), {**reading, "at": clock.now().timestamp() - 65})
    assert usage_lines(project) == expected


def test_reports_ambiguous_power_up_ids(project):
    atomic_write_json(project.paths.kankan_dir / "fast-poll.json",
                      {"windows": {}, "ambiguous_power_up": ["app2", "app1"]})
    data = diag.status(project)
    assert data["fast_poll_power_up_ambiguous"] == ["app1", "app2"]
    assert "Multiple kankan Power-Ups match (app1, app2). Select one with fast_poll_power_up_id." in diag.status_text(data)
