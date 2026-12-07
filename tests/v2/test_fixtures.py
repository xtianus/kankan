"""The schema-2 test fixtures (plan Task 7): ``bind_project_v2`` with the minimal v2 ``Config``/``Project``, the fake
agent's instance scenarios, retirement notice and ``{turn}`` lookup, the version-1 board fixture and the v2 wrapper."""
import json
import os
import subprocess
import sys
import time

import pytest

from kankan import config as v1config
from kankan import gitutil
from kankan.config import registry_block
from kankan.errors import KankanError, Status
from kankan.v2 import build_cmd, tune
from kankan.v2.config import LABEL_NAMES, LIST_KEYS, LIST_NAMES, Config, load_config, save_config
from kankan.v2.project import Project
from tests.conftest import ROOT
from tests.v2.helpers import bind_project_v2

FAKE_AGENT = ROOT / "tests" / "fakes" / "fake_agent.py"

# operations technical §2.4, verbatim
CONFIG_KEYS = {"schema", "board_id", "board_short", "registry_id", "lists", "labels", "kankan_member_id",
               "integration_branch", "user_branch", "normalization", "agents", "credentials_path",
               "credentials_keys", "trello_base_url"}


def board_lists(fake, board_id):
    lists = [lst for lst in fake.state["lists"].values() if lst["idBoard"] == board_id and not lst["closed"]]
    return [lst["name"] for lst in sorted(lists, key=lambda lst: lst["pos"])]


@pytest.mark.parametrize("normalization", [True, False])
def test_bind_project_v2_board_layout(git_repo, fake_trello, monkeypatch, normalization):
    project = bind_project_v2(git_repo, fake_trello, monkeypatch, normalization=normalization)
    cfg = project.cfg
    # workflow technical §4.1: the default order, Normalization only when used
    expected = ["Analysis", "Blocked", "kankan", "Implementation", "Review", "Integration", "Done"]
    if normalization:
        expected.insert(0, "Normalization")
    assert board_lists(fake_trello, cfg.board_id) == expected
    assert cfg.normalization is normalization
    assert set(cfg.lists) == set(LIST_KEYS) - ({"normalization"} if not normalization else set())
    assert {key: fake_trello.state["lists"][ident]["name"] for key, ident in cfg.lists.items()} == \
        {key: LIST_NAMES[key] for key in cfg.lists}
    # workflow technical §4.2 and operations technical §2.1 step 4: the four labels and their colours
    labels = {key: fake_trello.state["labels"][ident] for key, ident in cfg.labels.items()}
    assert {key: (label["name"], label["color"]) for key, label in labels.items()} == {
        "hold": ("HOLD", "black"), "question": ("question", "sky"), "answer_needed": ("Answer needed", "blue"),
        "error": ("Error", "red")}
    assert {key: label["name"] for key, label in labels.items()} == LABEL_NAMES
    # workflow technical §4.5: the registry block
    block = registry_block(fake_trello.state["boards"][cfg.board_id]["desc"])
    assert block == {"registry-id": cfg.registry_id, "host": block["host"], "clone": str(git_repo),
                     "board-version": "2"}
    assert len(cfg.registry_id) == 32 and int(cfg.registry_id, 16) >= 0
    # operations technical §2.4: config.json has exactly the schema-2 keys
    raw = json.loads((project.paths.kankan_dir / "config.json").read_text())
    assert set(raw) == CONFIG_KEYS and raw["schema"] == 2 and raw["normalization"] is normalization
    assert (cfg.integration_branch, cfg.user_branch) == ("kankan-agents", "main")
    assert gitutil.out(git_repo, ["rev-parse", "kankan-agents"]) == gitutil.out(git_repo, ["rev-parse", "main"])
    assert gitutil.out(git_repo, ["config", "kankan.integrationBranch"]) == "kankan-agents"
    # the kankan.tune folder, committed (the local file is ignored), and a clean checkout
    tune_dir = git_repo / tune.TUNE_DIR
    assert (tune_dir / tune.COMMITTED_FILE).is_file() and (tune_dir / tune.LOCAL_FILE).is_file()
    assert gitutil.out(git_repo, ["status", "--porcelain"]) == ""
    assert "kankan.tune/config.properties" in gitutil.out(git_repo, ["ls-files"]).splitlines()
    # the project, opened again from config.json like v1's bind_project
    assert project.refs.schema == 2 and project.main_checkout == git_repo
    assert project.fake_board["id"] == cfg.board_id
    assert project.trello.timeout == 0.5


def test_bind_project_v2_writes_settings_to_the_tune_files(git_repo, fake_trello, monkeypatch):
    project = bind_project_v2(git_repo, fake_trello, monkeypatch, test_command="make check", push_main=True,
                              doc_globs=["*.md", "docs/**"], trello_timeout=2.5,
                              **{"workflow.skip-review-phase": True})
    settings = project.settings
    assert settings.get("test_command") == "make check" and settings.get("push_main") is True
    assert settings.get("doc_globs") == ["*.md", "docs/**"] and settings.get("trello_timeout") == 2.5
    assert settings.workflow_default("skip review phase") is True and settings.problems() == []
    tune_dir = git_repo / tune.TUNE_DIR
    # each key in the file its table row suggests: local keys in config.local.properties
    assert "test_command=make check" in (tune_dir / tune.COMMITTED_FILE).read_text().splitlines()
    assert "push_main=yes" in (tune_dir / tune.LOCAL_FILE).read_text().splitlines()
    assert gitutil.out(git_repo, ["status", "--porcelain"]) == ""
    with pytest.raises(ValueError):
        bind_project_v2(git_repo, fake_trello, monkeypatch, no_such_setting=1)


def test_project_settings_are_read_fresh(git_repo, fake_trello, monkeypatch):
    project = bind_project_v2(git_repo, fake_trello, monkeypatch)
    assert project.settings.get("test_timeout") == 1800
    tune.write_value(git_repo / tune.TUNE_DIR / tune.LOCAL_FILE, "test_timeout", "60")
    os.utime(git_repo / tune.TUNE_DIR / tune.LOCAL_FILE, ns=(time.time_ns() + 10**9,) * 2)  # a new mtime, surely
    assert project.settings.get("test_timeout") == 60


def test_project_paths_come_from_the_settings(git_repo, fake_trello, monkeypatch, tmp_path):
    project = bind_project_v2(git_repo, fake_trello, monkeypatch)
    assert project.paths.project == "proj"
    assert project.paths.worktree_root == tmp_path / "home" / "coding" / ".kankan" / "proj"
    tune.write_value(git_repo / tune.TUNE_DIR / tune.LOCAL_FILE, "project_name", "other")
    tune.write_value(git_repo / tune.TUNE_DIR / tune.LOCAL_FILE, "worktree_root", str(tmp_path / "trees"))
    project = Project.open(git_repo)
    assert (project.paths.project, project.paths.worktree_root) == ("other", tmp_path / "trees" / "other")
    tune.write_value(git_repo / tune.TUNE_DIR / tune.LOCAL_FILE, "project_name", "bad name")
    with pytest.raises(KankanError) as err:
        Project.open(git_repo)
    assert err.value.status == Status.CONFIG_ERROR


def test_project_open_from_a_linked_worktree_finds_the_main_checkout(git_repo, fake_trello, monkeypatch, tmp_path):
    project = bind_project_v2(git_repo, fake_trello, monkeypatch)
    linked = tmp_path / "linked"
    gitutil.out(git_repo, ["worktree", "add", "--detach", str(linked), "kankan-agents"])
    opened = Project.open(linked / "kankan.tune")
    assert opened.main_checkout == git_repo and opened.paths.repo == git_repo
    assert opened.paths.kankan_dir == project.paths.kankan_dir and opened.refs.schema == 2
    assert opened.cfg == project.cfg
    assert isinstance(opened.paths, v1config.Paths)  # shared helpers typed with v1 Paths take it


def test_config_round_trip_and_refusals(git_repo, fake_trello, monkeypatch):
    project = bind_project_v2(git_repo, fake_trello, monkeypatch, normalization=False)
    path = project.paths.kankan_dir / "config.json"
    raw = json.loads(path.read_text())
    assert Config.from_dict(raw).to_dict() == raw
    cfg = load_config(project.paths)
    cfg.agents = {"phases": {"impl": [{"type": "claude-sonnet46-high", "max": 2}]}, "teamreview": [], "order": 1}
    save_config(project.paths, cfg)
    assert load_config(project.paths) == cfg and set(json.loads(path.read_text())) == CONFIG_KEYS
    raw["credentials_keys"] = None
    assert Config.from_dict(raw).credentials_keys is None
    for change in ({"schema": None}, {"schema": 1}, {"lists": {**raw["lists"], "review": None}},
                   {"labels": {k: v for k, v in raw["labels"].items() if k != "question"}},
                   {"normalization": "yes"}, {"lists": {**raw["lists"], "normalization": raw["lists"]["done"]}}):
        bad = {k: v for k, v in {**raw, **change}.items() if v is not None or k != "schema"}
        path.write_text(json.dumps(bad))
        with pytest.raises(KankanError) as err:
            load_config(project.paths)
        assert err.value.status == Status.CONFIG_ERROR, change
    path.unlink()
    with pytest.raises(KankanError) as err:
        load_config(project.paths)
    assert err.value.status == Status.CONFIG_ERROR


# ---------------------------------------------------------------------- the fake agent

def run_fake(tmp_path, env, stdin="", args=("--type=codex",)):
    full = {**os.environ, **env}
    return subprocess.run([sys.executable, str(FAKE_AGENT), *args], input=stdin, capture_output=True, text=True,
                          env=full, cwd=tmp_path, timeout=30)


def started(log):
    return [json.loads(line) for line in log.read_text().splitlines() if json.loads(line)["event"] == "start"]


def test_fake_agent_picks_instance_scenario(tmp_path):
    scenarios = tmp_path / "scenarios"
    scenarios.mkdir()
    for name in ("impl-codex-1", "codex-1", "global"):
        (scenarios / f"{name}.json").write_text(json.dumps({"version": name}))
    env = {"FAKE_AGENT_SCENARIO_DIR": str(scenarios), "FAKE_AGENT_SCENARIO": str(scenarios / "global.json")}
    version = lambda extra: run_fake(tmp_path, {**env, **extra}, args=("--type=codex", "--version")).stdout.strip()
    assert version({"KANKAN_INSTANCE": "impl-codex-1", "KANKAN_SEAT": "codex-1"}) == "impl-codex-1"
    assert version({"KANKAN_INSTANCE": "impl-codex-2", "KANKAN_SEAT": "codex-1"}) == "codex-1"  # no file: the seat's
    assert version({"KANKAN_INSTANCE": "impl-codex-2"}) == "global"
    assert version({"KANKAN_SEAT": "codex-1"}) == "codex-1"  # v1 seats as before
    assert version({}) == "global"
    # the start event names the instance
    log = tmp_path / "agent.log"
    (scenarios / "impl-codex-1.json").write_text(json.dumps({"log": str(log)}))
    run_fake(tmp_path, {**env, "KANKAN_INSTANCE": "impl-codex-1"}, stdin="")
    assert started(log)[0]["instance"] == "impl-codex-1"


def write_kankan(bindir, script):
    bindir.mkdir(exist_ok=True)
    kankan = bindir / "kankan"
    kankan.write_text(f"#!/bin/sh\n{script}\n")
    kankan.chmod(0o755)


def test_fake_agent_reads_turn_from_kankan_task(tmp_path):
    bindir, log, out = tmp_path / "bin", tmp_path / "agent.log", tmp_path / "out.txt"
    write_kankan(bindir, 'echo "$@" >> ' + str(tmp_path / "calls.txt") +
                 '\necho \'{"ok": true, "status": "success", "message": "", "data": {"turn": "0123456789abcdef"}}\'')
    step = {"shell": f"echo turn={{turn}} >> {out}", "sleep": 0}
    scenario = tmp_path / "scenario.json"
    scenario.write_text(json.dumps({"log": str(log), "steps": [step, step, step, step]}))
    env = {"PATH": f"{bindir}:{os.environ['PATH']}", "FAKE_AGENT_SCENARIO": str(scenario)}
    # a v0.2 instance: the prompt has no token, so the turn comes from `kankan task --json`; a token wins
    run_fake(tmp_path, {**env, "KANKAN_INSTANCE": "analysis-codex-1"},
             stdin="New input on the card; run `kankan task` and answer it.\nturn `fedcba9876543210` now\n")
    assert out.read_text().splitlines() == ["turn=0123456789abcdef", "turn=fedcba9876543210"]
    assert (tmp_path / "calls.txt").read_text().splitlines() == ["task --json"]
    # a v1 seat keeps the empty value and never calls kankan, unless the step asks
    out.unlink()
    run_fake(tmp_path, {**env, "KANKAN_SEAT": "claude-qa"}, stdin="no token\n")
    assert out.read_text().splitlines() == ["turn="]
    scenario.write_text(json.dumps({"log": str(log), "steps": [{**step, "turn_from_task": True}]}))
    run_fake(tmp_path, {**env, "KANKAN_SEAT": "claude-qa"}, stdin="no token\n")
    assert out.read_text().splitlines() == ["turn=", "turn=0123456789abcdef"]
    # a failing kankan task gives the empty value, logged
    write_kankan(bindir, "exit 3")
    out.unlink()
    run_fake(tmp_path, {**env, "KANKAN_INSTANCE": "analysis-codex-1"}, stdin="no token\n")
    assert out.read_text().splitlines() == ["turn="]
    assert any(json.loads(line)["event"] == "turn_lookup_failed" for line in log.read_text().splitlines())


@pytest.mark.tmux
def test_fake_codex_retirement_notice_answered_with_one_key(tmux_server, tmp_path, agent_path):
    from kankan.v2.adapters import classify, load_adapter
    adapter = load_adapter(None, "codex")
    log = tmp_path / "agent.log"
    scenario = tmp_path / "scenario.json"
    scenario.write_text(json.dumps({"log": str(log), "retirement": 0.3, "steps": [{"sleep": 0.2}]}))
    tmux_server.new_session("fa", str(tmp_path), ["codex", "--scenario", str(scenario)])
    pane = tmux_server.pane_of_session("fa")

    def state():
        return classify(adapter, tmux_server.capture(pane))

    assert wait_for(lambda: state().state == "known"), tmux_server.capture(pane)
    assert (state().pattern, state().answer) == ("model_retirement", ["2"])
    tmux_server.send_keys(pane, state().answer)  # the shipped answer: the key alone, no Enter
    assert wait_for(lambda: state().state == "ready"), tmux_server.capture(pane)
    tmux_server.paste(pane, "do the task", "Enter")
    assert wait_for(lambda: any(json.loads(line)["event"] == "input" and json.loads(line)["line"] == "do the task"
                                for line in log.read_text().splitlines()))
    events = [json.loads(line) for line in log.read_text().splitlines()]
    assert [e["choice"] for e in events if e["event"] == "retirement_answer"] == ["use existing model"]


def wait_for(predicate, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.1)
    return False


# ---------------------------------------------------------------------- the v2 wrapper

def test_v2_wrapper_runs_v2_commands(git_repo, tmp_path):
    argv = build_cmd.command("skill", "show", "kankan-review")
    assert argv[:3] == [sys.executable, "-c", build_cmd.build.BOOTSTRAP] and argv[3] == "v2"
    # the agents' wrapper execs the command from any directory, here a clone holding a stray `kankan` package
    import shlex
    wrapper = tmp_path / "bin" / "kankan"
    wrapper.parent.mkdir()
    wrapper.write_text(f"#!/bin/sh\nexec {' '.join(shlex.quote(arg) for arg in build_cmd.command())} \"$@\"\n")
    wrapper.chmod(0o755)
    (git_repo / "kankan").mkdir()
    (git_repo / "kankan" / "__init__.py").write_text("raise SystemExit('the clone was imported')\n")
    env = {"PATH": f"{wrapper.parent}:/usr/bin:/bin", "HOME": str(tmp_path / "home"), "PYTHONPATH": str(ROOT)}
    result = subprocess.run(["kankan", "skill", "show", "kankan-review", "--json"], capture_output=True, text=True,
                            cwd=git_repo, env=env, timeout=60)
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    assert data["ok"] is True and data["data"]["skill"] == "kankan-review"  # a v0.2-only command
    result = subprocess.run(["kankan", "--help"], capture_output=True, text=True, cwd=git_repo, env=env, timeout=60)
    assert "usage: kankan v2" in result.stdout


# ---------------------------------------------------------------------- the version-1 board

def test_v1_board_fixture(git_repo, fake_trello, monkeypatch):
    from kankan import seats
    from kankan.config import load_config as load_v1
    from kankan.refstore import card_ref, seat_ref
    from kankan.seatstate import load_state
    from tests.fixtures.v1_board import build_v1_board
    board = build_v1_board(git_repo, fake_trello, monkeypatch)
    project, cfg = board.project, load_v1(board.project.paths)
    assert "schema" not in json.loads((project.paths.kankan_dir / "config.json").read_text())
    names = board_lists(fake_trello, cfg.board_id)
    assert names == ["kk: Backlog", "kk: Done", "kk: Blocked", "kk: Q&A",
                     *[f"kk: {seat} · {suffix}" for seat in ("claude-1", "codex-1")
                       for suffix in ("In Progress", "Implemented", "Review")], "kk: kankan"]
    assert "board-version" not in registry_block(fake_trello.state["boards"][cfg.board_id]["desc"])
    settings = [card["name"] for card in fake_trello.state["cards"].values() if card["idList"] == cfg.settings_list]
    assert {"Implementation Agents", "Review Agents", "Q&A Agents", "Instructions", "Alerts"} <= set(settings)
    assert set(cfg.seats) == set(board.seats) == {"claude-1", "codex-1", "claude-qa"}
    # the cards, where their records say
    lists = {role: fake_trello.state["cards"][card_id]["idList"] for role, card_id in board.cards.items()}
    backlog = sorted((card for card in fake_trello.state["cards"].values() if card["idList"] == cfg.backlog),
                     key=lambda card: card["pos"])
    assert [card["id"] for card in backlog] == [board.cards["backlog_1"], board.cards["backlog_2"]]
    assert lists["qa"] == cfg.qa_list and lists["done"] == cfg.done
    assert project.refs.read(card_ref(board.cards["done"])) is None
    expected = {"implemented": ("implemented", None, cfg.seats["claude-1"].implemented),
                "in_progress": ("impl", "codex-1", cfg.seats["codex-1"].in_progress),
                "review": ("review", "claude-1", cfg.seats["claude-1"].review),
                "blocked": ("parked", None, cfg.blocked)}
    for role, (phase, owner, list_id) in expected.items():
        meta = project.refs.read(card_ref(board.cards[role])).meta
        assert (meta["phase"], meta.get("owner"), meta["schema"], lists[role]) == (phase, owner, 1, list_id), role
        assert meta["branch"] == board.branches[role]
        assert gitutil.out(git_repo, ["rev-parse", f"{board.branches[role]}~1"]) == \
            gitutil.out(git_repo, ["rev-parse", "kankan-agents"])
    assert project.refs.read(card_ref(board.cards["implemented"])).meta["implementer_type"] == "claude"
    assert project.refs.read(card_ref(board.cards["blocked"])).meta["cause"] == "block"
    # quiescent: seat refs, state files and worktrees left behind by stopped seats, no flock held
    for seat in ("claude-1", "codex-1"):
        assert project.refs.read(seat_ref(seat)) is not None
        assert project.paths.seat_worktree(seat).is_dir()
        assert load_state(project.paths, seat).stop_requested is False
    assert seats.any_held(project.paths) == []
    assert seats.liveness(project, "claude-1") == "dead"


def test_v1_board_fixture_without_seat_refs_or_held_cards(git_repo, fake_trello, monkeypatch):
    from kankan import seats
    from kankan.config import load_config as load_v1
    from kankan.refstore import card_ref, seat_ref
    from tests.fixtures.v1_board import build_v1_board
    board = build_v1_board(git_repo, fake_trello, monkeypatch, seat_refs=False, held=False)
    project, cfg = board.project, load_v1(board.project.paths)
    assert all(project.refs.read(seat_ref(seat)) is None for seat in ("claude-1", "codex-1"))
    assert seats.liveness(project, "codex-1") == "free"
    # no record has an owner (operations technical §3 step 1), the cards stay in the seats' lists
    for role, list_id in (("in_progress", cfg.seats["codex-1"].in_progress), ("review", cfg.seats["claude-1"].review)):
        assert project.refs.read(card_ref(board.cards[role])) is None
        assert fake_trello.state["cards"][board.cards[role]]["idList"] == list_id
        assert gitutil.out(git_repo, ["rev-parse", "--verify", board.branches[role]])
    assert project.refs.read(card_ref(board.cards["implemented"])) is not None
