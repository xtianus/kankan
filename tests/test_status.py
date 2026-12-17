"""``kankan status`` and ``kankan adapter check`` of version 0.2 (operations technical §9.1, agents technical §2.4;
operations functional §10 tests 3, 10 and 20)."""
import json

import pytest

from kankan import gitutil
from kankan.refstore import instance_ref
from kankan import cli as v2_cli
from kankan import diag, dispatcher, dispatcherstate, ibranches, instances, instancestate, messages, workflow
from tests.fixtures.v1_board import build_v1_board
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


def test_status_on_a_version_1_board_names_migrate(git_repo, fake_trello, monkeypatch, capsys):
    """Operations F§10 test 3: `kankan status` in a clone of a version-1 board reports it with "run `kankan
    migrate`"."""
    build_v1_board(git_repo, fake_trello, monkeypatch)
    monkeypatch.chdir(git_repo)
    code, out, err = run(capsys, ["status"])
    assert code == 0, err
    assert "Board: version 1" in out and "run `kankan migrate`" in out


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


def test_adapter_check_file_runs_offline_on_v1_board(git_repo, fake_trello, monkeypatch, capsys, tmp_path):
    """Operations F§10 test 20, agents T§2.4: `adapter check` on a saved screen runs on a version-1 board and offline
    (no Trello request), needs `--harness`, and an override in `kankan.tune/agents.json` changes the
    classification."""
    build_v1_board(git_repo, fake_trello, monkeypatch)
    monkeypatch.chdir(git_repo)
    screen = tmp_path / "screen.txt"
    screen.write_text("Working on it... MAGIC-MARKER\n")
    before = len(fake_trello.requests)
    code, out, err = run(capsys, ["adapter", "check", str(screen)])
    assert code != 0 and "--harness" in err
    code, out, err = run(capsys, ["adapter", "check", str(screen), "--harness", "claude", "--json"])
    assert code == 0, err
    assert json.loads(out)["data"]["state"] == "unknown"
    tune_dir = git_repo / "kankan.tune"
    tune_dir.mkdir(exist_ok=True)
    (tune_dir / "agents.json").write_text(json.dumps({"claude": {"ready": ["MAGIC-MARKER"]}}))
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
        "kind": "settings", "name": "Analysis Agents", "activity_at": now - 11.5}}}))
    window_seconds = project.settings.get("fast_window_seconds")
    data = diag.status(project)
    assert data["fast_poll"] == [{"card": card["id"], "name": "Analysis Agents",
                                  "seconds_left": window_seconds - 11}]  # 18.5 s left, rounded up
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
