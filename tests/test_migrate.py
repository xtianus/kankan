"""Upgrade a real v1 clone against the fake Trello API (operations F§3, T§3)."""

import json

import pytest

from kankan import __version__, cli, faults, gitutil
from kankan.config import atomic_write_json, file_lock, read_json, registry_block, write_registry_block
from kankan.refstore import CARD_PREFIX, SEAT_PREFIX, RefStore, card_ref
from kankan import boardsettings, init, settings_setup, tune
from kankan.boardreader import LIVE
from kankan.config import LIST_NAMES, load_config
from kankan.project import Project
from tests.fixtures.v1_board import build_v1_board
from tests.helpers import checklist_types
from tests.fixtures.v1_board import put_card_ref


def invoke(*args):
    return cli.main(list(args))


@pytest.fixture
def v1(git_repo, fake_trello, monkeypatch):
    board = build_v1_board(git_repo, fake_trello, monkeypatch, held=False)
    monkeypatch.chdir(git_repo)
    return board


def set_old_config(v1, **changes):
    path = v1.project.paths.kankan_dir / "config.json"
    raw = read_json(path, {})
    raw.update(changes)
    atomic_write_json(path, raw)


def old_ticks(v1, title, harness, name):
    """Choose one v1 checklist item through the Trello API."""
    project = v1.project
    setting = next(c for c in project.trello.settings_cards(project.cfg.settings_list).cards if c.name == title)
    checklist = next(c for c in setting.checklists if c.name == harness)
    assert any(item.name == name for item in checklist.items)
    for item in checklist.items:
        project.trello.set_check_item(setting.id, item.id, item.name == name)


def ordered_cards(fake, list_id):
    return [card["id"] for card in sorted(fake.state["cards"].values(), key=lambda c: c["pos"])
            if card["idList"] == list_id and not card["closed"]]


def card_moves(fake, since, card_id):
    return sum((method, path) == ("PUT", f"/1/cards/{card_id}") for method, path in fake.requests[since:])


def assert_card_conversion(v1, fake, cfg, since):
    cards = v1.cards
    analysis = ordered_cards(fake, cfg.lists["analysis"])
    assert set(analysis[:2]) == {cards["review"], cards["in_progress"]}
    assert analysis[2:4] == [cards["backlog_1"], cards["backlog_2"]]
    assert cards["qa"] in analysis[4:]
    assert cfg.labels["question"] in fake.state["cards"][cards["qa"]]["idLabels"]
    assert ordered_cards(fake, cfg.lists["review"])[-1] == cards["implemented"]
    for role in ("review", "in_progress"):
        comments = fake.card_comments(cards[role])
        assert len(comments) == 1
        assert comments[0].startswith("kankan:") and "`kankan:migrate-" in comments[0]
    for role in ("backlog_1", "backlog_2", "qa", "implemented", "in_progress", "review"):
        assert card_moves(fake, since, cards[role]) == 1


def test_migrate_full(v1, fake_trello, capsys):
    fake = fake_trello
    old = v1.project.cfg
    paths = v1.project.paths
    assert invoke("up", "--json") == 40
    assert "run `kankan migrate`" in json.loads(capsys.readouterr().out)["message"]
    assert invoke("status", "--json") == 0
    assert "run `kankan migrate`" in json.loads(capsys.readouterr().out)["message"]
    before = fake.add_list(old.board_id, "User list before")
    before["pos"] = 512
    ideas = fake.add_list(old.board_id, "Ideas")
    idea = fake.add_card(ideas["id"])
    adoption = fake.add_list(old.board_id, "Review")
    existing = fake.add_card(adoption["id"])
    old_settings = {card.id for card in v1.project.trello.settings_cards(old.settings_list).cards
                    if card.name in {"Implementation Agents", "Review Agents", "Q&A Agents"}}
    positions = [lst["pos"] for lst in (before, ideas)]
    old_lists = {old.backlog, old.qa_list, *old.seat_lists()}
    set_old_config(v1, project_name="old-name", worktree_root=str(paths.worktree_root),
                   test_command="old test command", test_timeout=123, push_main=True)
    layout = paths.repo / "kankan.tune"
    layout.mkdir()
    (layout / "config.properties").write_text("# user's line\ntest_command=custom test command\n")
    (layout / "config.local.properties").write_text("poll_seconds=25\n")
    for name in ("qa-answered.json", "qa-pool.json", "title-prefixes.json", "card-sections.json"):
        (paths.kankan_dir / name).write_text("{}")
    hook = paths.gcd / "hooks" / "pre-push"
    hook.write_text("#!/bin/sh\n# kankan pre-push hook\n")
    old_ticks(v1, "Implementation Agents", "claude", "sonnet · medium")
    old_ticks(v1, "Review Agents", "claude", "opus · high")
    since = len(fake.requests)

    assert invoke("migrate", "--json") == 0
    output = capsys.readouterr()
    cfg = load_config(paths)
    steps = [line for line in output.err.splitlines() if line.startswith(("1.", "2.", "3.", "4.", "5.", "6.", "7."))]
    assert len(steps) == 7
    assert cfg.lists["review"] == adoption["id"]
    assert (cfg.lists["done"], cfg.lists["blocked"], cfg.lists["kankan"]) == (old.done, old.blocked, old.settings_list)
    active = sorted((l for l in fake.state["lists"].values() if not l["closed"]), key=lambda l: l["pos"])
    assert [l["name"] for l in active] == [before["name"], *("kk: " + name for name in LIST_NAMES.values()),
                                           ideas["name"]]
    assert tune.file_value(paths.repo / "kankan.tune" / "config.properties", "list_prefix") == "kk:"
    assert [lst["pos"] for lst in (before, ideas)] == positions
    assert fake.state["cards"][idea["id"]]["idList"] == ideas["id"]
    assert ordered_cards(fake, cfg.lists["review"])[0] == existing["id"]
    assert all(fake.state["lists"][ident]["closed"] for ident in old_lists)
    assert cfg.labels["answer_needed"] == old.label_question
    assert fake.state["labels"][old.label_question]["name"] == "Answer needed"
    assert_card_conversion(v1, fake, cfg, since)
    project = Project.open(paths.repo)
    implemented = project.refs.read(card_ref(v1.cards["implemented"])).meta
    assert implemented["schema"] == 2 and implemented["stage"] == "review" and implemented["kind"] == "task"
    assert implemented["branch"] == v1.branches["implemented"] and implemented.get("analysis") is None
    assert implemented["implementer_type"] == "claude-sonnet55-medium"
    assert "impl: claude-sonnet55-medium" in [fake.state["labels"][ident]["name"]
                                       for ident in fake.state["cards"][v1.cards["implemented"]]["idLabels"]]

    settings = {card.name: card for card in project.trello.settings_cards(cfg.lists["kankan"]).cards}
    expected = {"Analysis Agents": "claude-sonnet55-medium", "Implementation Agents": "claude-sonnet55-medium",
                "Integration Agents": "claude-sonnet55-medium", "Review Agents": "claude-opus55-high"}
    for title, agent_type in expected.items():
        check = next(c for c in settings[title].checklists if c.name == "claude")
        assert [i.name for i in check.items if i.state == "complete"] == [agent_type]
    assert all(fake.state["cards"][ident]["closed"] for ident in old_settings)
    assert "Q&A Agents" not in settings
    assert settings["Instructions"].desc == settings_setup.instructions_text(project)

    committed = layout / "config.properties"
    local = layout / "config.local.properties"
    assert tune.file_value(committed, "test_command") == "custom test command"
    assert "# user's line" in committed.read_text()
    assert tune.file_value(committed, "test_timeout") == "123"
    assert tune.file_value(committed, "push_main") == "yes"
    assert tune.file_value(local, "project_name") == "old-name"
    assert tune.file_value(local, "worktree_root") == str(paths.worktree_root)
    assert tune.file_value(local, "poll_seconds") == "25"
    assert tune.file_value(committed, "poll_seconds") is None
    assert not paths.seats_dir.exists()
    assert not project.refs.list_raw(SEAT_PREFIX)
    assert all(not paths.seat_worktree(name).exists() for name in v1.seats)
    for name in ("qa.json", "qa-answered.json", "qa-pool.json", "title-prefixes.json", "board-settings.json",
                 "card-sections.json"):
        assert not (paths.kankan_dir / name).exists()
    assert hook.read_text() == init.hook_content()
    assert registry_block(fake.state["boards"][old.board_id]["desc"])["board-version"] == "2"
    assert [(method, path) for method, path in fake.requests[since:] if method != "GET"][-1] == (
        "PUT", f"/1/boards/{old.board_id}")
    assert invoke("migrate") == 0
    assert "nothing to migrate" in capsys.readouterr().out
    # setting-tree T§6: migrate writes full-type ticks; the first poll turns them into complete paths
    project = Project.open(paths.repo)
    project.cfg.agents = {"phases": {phase: [{"type": "claude-sonnet55-medium", "max": 1}]
                                     for phase in ("analysis", "impl", "review", "integration")}}  # as `kankan up` saves
    boardsettings.tree_step(project, project.board.settings_cards(cfg.lists["kankan"], LIVE))
    for title, agent_type in expected.items():
        [checklist] = [c for c in fake.state["checklists"].values()
                       if c["idCard"] == settings[title].id and c["name"] == "claude"]
        assert checklist_types(checklist) == [agent_type]
        assert not any("-" in item["name"] for item in checklist["checkItems"])
        first = min(checklist["checkItems"], key=lambda item: item["pos"])
        assert (first["name"], first["state"]) == ("claude enabled", "complete")  # harness-enable T§7
        others = [c for c in fake.state["checklists"].values()
                  if c["idCard"] == settings[title].id and c["name"] != "claude"]
        assert all([(i["name"], i["state"]) for i in c["checkItems"]] == [(f"{c['name']} enabled", "incomplete")]
                   for c in others)  # harness-enable F§8: `up` names no other harness


def test_migrate_board_list_limit_preserves_cards_and_reuses_first_list(v1, fake_trello, capsys):
    fake = fake_trello
    old = v1.project.cfg
    board = fake.state["boards"][old.board_id]
    original_desc = board["desc"]
    before_lists = set(fake.state["lists"])
    card_lists = {ident: card["idList"] for ident, card in fake.state["cards"].items()}
    fake.inject("POST", "^/1/lists$", "too_many_lists", skip=1)

    assert invoke("migrate", "--json") == 14
    error = json.loads(capsys.readouterr().out)
    assert error["status"] == "needs_action"
    assert error["message"].startswith("Too many lists in board:")
    assert {ident: card["idList"] for ident, card in fake.state["cards"].items()} == card_lists
    assert board["desc"] == original_desc
    [first] = fake.state["lists"].keys() - before_lists

    assert invoke("migrate", "--json") == 0
    cfg = load_config(v1.project.paths)
    assert cfg.lists["normalization"] == first
    assert registry_block(board["desc"])["board-version"] == "2"


def test_migrate_carries_a_v1_list_prefix_over(v1, fake_trello, capsys):
    """The version-1 `list_prefix` names the phase lists, without its trailing space, and is saved for `init`."""
    paths = v1.project.paths
    set_old_config(v1, list_prefix="ai: ")
    assert invoke("migrate", "--json") == 0
    capsys.readouterr()
    cfg = load_config(paths)
    names = {key: fake_trello.state["lists"][ident]["name"] for key, ident in cfg.lists.items()}
    assert names == {key: "ai: " + LIST_NAMES[key] for key in cfg.lists}
    assert tune.file_value(paths.repo / "kankan.tune" / "config.properties", "list_prefix") == "ai:"


@pytest.mark.parametrize("point, occurrence",
                         [(f"migrate_step_{n}", 1) for n in range(1, 8)] +
                         [(f"migrate_card_{when}", n) for when in ("before", "after") for n in range(1, 7)])
def test_migrate_interrupted_after_each_step_reruns_cleanly(v1, fake_trello, monkeypatch, point, occurrence):
    seen = 0
    real = faults.point

    def crash(name):
        nonlocal seen
        if name == point:
            seen += 1
            if seen == occurrence:
                raise faults.SimulatedCrash(name)
        real(name)

    since = len(fake_trello.requests)
    with monkeypatch.context() as fault:
        fault.setattr(faults, "point", crash)
        with pytest.raises(faults.SimulatedCrash, match=point):
            invoke("migrate")
    assert invoke("migrate") == 0
    cfg = load_config(v1.project.paths)
    assert_card_conversion(v1, fake_trello, cfg, since)
    assert cfg.migration["done"] == list(range(1, 8))


def test_migrate_verifies_a_card_move_after_its_reply_is_lost(v1, fake_trello):
    ident = v1.cards["backlog_2"]  # the first card moved to the top of Analysis
    fake_trello.inject("PUT", f"^/1/cards/{ident}$", "late_success")
    since = len(fake_trello.requests)

    assert invoke("migrate") == 0

    cfg = load_config(v1.project.paths)
    assert_card_conversion(v1, fake_trello, cfg, since)


def test_migrate_preserves_duplicate_v1_setting_cards_until_user_chooses(v1, fake_trello, capsys):
    project = v1.project
    title = "Implementation Agents"
    old_ticks(v1, title, "claude", "sonnet · medium")
    original = next(c for c in project.trello.settings_cards(project.cfg.settings_list).cards if c.name == title)
    duplicate = fake_trello.add_card(project.cfg.settings_list, title)
    check = project.trello.create_checklist(duplicate["id"], "claude")
    project.trello.create_check_item(check.id, "opus · high", True, card_id=duplicate["id"])

    assert invoke("migrate", "--json") == 14
    result = json.loads(capsys.readouterr().out)
    assert title in result["message"] and "Keep one open card" in result["message"]
    assert not fake_trello.state["cards"][original.id]["closed"]
    assert not fake_trello.state["cards"][duplicate["id"]]["closed"]
    assert fake_trello.card_list(v1.cards["backlog_1"]) == project.cfg.backlog

    project.trello.archive_card(duplicate["id"])
    assert invoke("migrate") == 0
    migrated = Project.open(project.paths.repo)
    setting = next(c for c in migrated.trello.settings_cards(migrated.cfg.lists["kankan"]).cards if c.name == title)
    claude = next(c for c in setting.checklists if c.name == "claude")
    assert [i.name for i in claude.items if i.state == "complete"] == ["claude-sonnet55-medium"]


def test_migrate_refuses_live_seat(v1, fake_trello, capsys):
    paths = v1.project.paths
    since = len(fake_trello.requests)
    with file_lock(paths.seats_dir / "claude-1.lock"):
        assert invoke("migrate", "--json") == 14
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "needs_action"
    assert "claude-1" in result["message"] and "kankan stop --graceful" in result["message"]
    assert all(method == "GET" for method, _ in fake_trello.requests[since:])


def test_migrate_refuses_held_card_ref(git_repo, fake_trello, monkeypatch, capsys):
    build_v1_board(git_repo, fake_trello, monkeypatch)
    monkeypatch.chdir(git_repo)
    since = len(fake_trello.requests)
    assert invoke("migrate", "--json") == 14
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "needs_action"
    assert "held" in result["message"] and "kankan stop --graceful" in result["message"]
    assert all(method == "GET" for method, _ in fake_trello.requests[since:])


def test_migrate_refuses_other_clone(v1, fake_trello, capsys):
    board = fake_trello.state["boards"][v1.project.cfg.board_id]
    board["desc"] = write_registry_block(board["desc"], {"registry-id": "different-registry"})
    since = len(fake_trello.requests)
    assert invoke("migrate", "--json") == 14
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "needs_action"
    assert "another clone" in result["message"]
    assert all(method == "GET" for method, _ in fake_trello.requests[since:])


def test_dirty_seat_worktree_is_reported_without_forcing_removal(v1, fake_trello, capsys):
    paths = v1.project.paths
    worktree = paths.seat_worktree("claude-1")
    dirty = worktree / "uncommitted"
    dirty.write_text("keep my work")
    assert invoke("migrate", "--json") == 14
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "needs_action" and str(worktree) in result["message"]
    assert dirty.read_text() == "keep my work"
    assert "board-version" not in registry_block(fake_trello.state["boards"][v1.project.cfg.board_id]["desc"])
    dirty.unlink()
    assert invoke("migrate", "--json") == 0
    assert not worktree.exists()


def test_blocked_records_preserved_as_schema_2(v1, fake_trello):
    paths = v1.project.paths
    old = v1.project.refs
    blocked_ref = card_ref(v1.cards["blocked"])
    blocked = old.read(blocked_ref)
    block = {"comment": "abc", "phase": "implementation", "merge": True}
    assert old.update(blocked_ref, old.write_blob({**blocked.meta, "integration_branch": "existing-base",
                                                 "block": block}), blocked.oid)
    backlog = fake_trello.state["cards"][v1.cards["backlog_1"]]
    backlog_ref = card_ref(backlog["id"])
    put_card_ref(v1.project, backlog["id"], backlog["shortLink"], phase="queued", branch="backlog-branch",
                 integration_branch="existing-base")
    assert invoke("migrate") == 0
    converted = RefStore(paths.repo, v1.project.cfg.integration_branch, schema=2).list(CARD_PREFIX)
    assert converted[blocked_ref].meta["stage"] == "blocked"
    assert converted[blocked_ref].meta["branch"] == v1.branches["blocked"]
    assert converted[blocked_ref].meta["block"] == block
    assert converted[backlog_ref].meta["stage"] == "analysis"
    assert converted[backlog_ref].meta["branch"] == "backlog-branch"
    assert all(converted[ref].meta["integration_branch"] == "existing-base" for ref in (blocked_ref, backlog_ref))


def test_blocked_merge_worktree_follows_v2_settings(v1, fake_trello, tmp_path, monkeypatch):
    from kankan import integrate

    project = v1.project
    paths = project.paths
    blocked_ref = card_ref(v1.cards["blocked"])
    value = project.refs.read(blocked_ref)
    short = value.meta["short"]
    old_path = paths.blocked_worktree(short)
    repo = paths.repo
    gitutil.out(repo, ["worktree", "add", str(old_path), v1.branches["blocked"]])
    for checkout, text in ((repo, "main\n"), (old_path, "blocked\n")):
        (checkout / "conflict.txt").write_text(text)
        gitutil.out(checkout, ["add", "conflict.txt"])
        gitutil.out(checkout, ["commit", "-m", text.strip()])
    assert gitutil.run(old_path, ["merge", "main"], check=False).returncode == 1
    merge_head = gitutil.rev(old_path, "MERGE_HEAD")
    conflict = gitutil.out(old_path, ["ls-files", "-u"])
    assert merge_head and conflict
    set_old_config(v1, worktree_root=str(paths.worktree_root))
    override = tmp_path / "new-root"
    layout = repo / "kankan.tune"
    layout.mkdir()
    (layout / "config.local.properties").write_text(f"worktree_root={override}\n")
    assert invoke("migrate") == 0
    new_path = Project.open(repo).paths.blocked_worktree(short)
    assert new_path == override / repo.name / old_path.name
    assert not old_path.exists()
    assert gitutil.rev(new_path, "MERGE_HEAD") == merge_head
    assert gitutil.out(new_path, ["ls-files", "-u"]) == conflict
    assert Project.open(repo).refs.read(blocked_ref).meta["block"]["merge"] is True

    (new_path / "conflict.txt").write_text("both changes\n")
    gitutil.out(new_path, ["add", "conflict.txt"])
    gitutil.out(new_path, ["commit", "--no-edit"])

    def interrupt_after_removal(*_args):
        raise faults.SimulatedCrash("blocked worktree removed")

    with monkeypatch.context() as fault:
        fault.setattr(integrate, "_resolved", interrupt_after_removal)
        with pytest.raises(faults.SimulatedCrash, match="blocked worktree removed"):
            invoke("resolve", short, "--done")
    assert not new_path.exists()
    assert invoke("resolve", short, "--done") == 0
    assert fake_trello.card_list(v1.cards["blocked"]) == load_config(paths).lists["integration"]


def test_version_on_v1_board(v1, capsys):
    with pytest.raises(SystemExit) as exc:
        invoke("--version")
    assert exc.value.code == 0
    assert capsys.readouterr().out == f"kankan {__version__}\n"


def test_v3_board_upgrade_message(v1, fake_trello, capsys):
    board = fake_trello.state["boards"][v1.project.cfg.board_id]
    block = registry_block(board["desc"])
    board["desc"] = write_registry_block(board["desc"], {**block, "board-version": "3"})
    since = len(fake_trello.requests)
    assert invoke("migrate", "--json") == 40
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "config_error" and "upgrade kankan" in result["message"]
    assert all(method == "GET" for method, _ in fake_trello.requests[since:])


def test_migrate_cleans_up_stopped_pool_member(v1):
    project = v1.project
    paths = project.paths
    name = "claude-qa2"
    set_old_config(v1, seats={**project.cfg.to_dict()["seats"], name: {"type": "claude", "role": "qa"}})
    worktree = paths.seat_worktree(name)
    gitutil.out(paths.repo, ["worktree", "add", "--detach", str(worktree), "main"])
    assert invoke("migrate") == 0
    assert not worktree.exists()


def test_migrate_detects_pool_starting_session(v1, tmux_server, monkeypatch, capsys):
    from kankan.tmux_names import REPO_OPTION

    monkeypatch.setenv("KANKAN_TMUX_SOCKET", tmux_server.socket)
    name = "kkx-proj-claude-qa2-starting-abcdef"
    tmux_server.run(["new-session", "-d", "-s", name, "sleep 30"])
    tmux_server.run(["set-option", "-t", name, REPO_OPTION, str(v1.project.paths.repo)])
    assert invoke("migrate", "--json") == 14
    assert name in json.loads(capsys.readouterr().out)["message"]


def test_migrate_refuses_pending_v1_qa_handoff(v1, fake_trello, capsys):
    paths = v1.project.paths
    pending = paths.kankan_dir / "qa" / "old-conversation" / "pending.json"
    pending.parent.mkdir(parents=True)
    pending.write_text('{"kind": "handoff"}')
    assert invoke("migrate", "--json") == 14
    assert "pending" in json.loads(capsys.readouterr().out)["message"]
    assert pending.exists()
    assert "board-version" not in registry_block(fake_trello.state["boards"][v1.project.cfg.board_id]["desc"])


@pytest.mark.parametrize("settled", [True, False], ids=["already-confirmed", "unconfirmed-move"])
def test_migrate_v1_qa_handoff_move(v1, fake_trello, settled, capsys):
    project = v1.project
    ident = v1.cards["qa"]
    card = fake_trello.state["cards"][ident]
    comment = project.trello.comment_once(ident, "kankan: handoff summary", "qh-settled-handoff")
    ref = card_ref(ident)
    old = put_card_ref(project, ident, card["shortLink"], phase="parked", cause="handoff",
                       from_list=project.cfg.qa_list, target_list=project.cfg.backlog, pos="bottom",
                       handoff=[comment.id])
    if settled:
        project.trello.move_card(ident, project.cfg.backlog, pos="bottom")
        confirmed = {key: value for key, value in old.meta.items() if key not in ("from_list", "pos", "nonce")}
        assert project.refs.update(ref, project.refs.write_blob(confirmed), old.oid)
        old = project.refs.read(ref)
        assert old.meta["target_list"] == project.cfg.backlog and "from_list" not in old.meta
        assert invoke("migrate", "--json") == 0
        migrated = Project.open(project.paths.repo)
        record = migrated.refs.read(ref).meta
        assert record["stage"] == "analysis" and record["kind"] == "task"
        assert record["handoff"] == {"comments": [comment.id]}
        assert fake_trello.card_list(ident) == migrated.cfg.lists["analysis"]
    else:
        since = len(fake_trello.requests)
        assert invoke("migrate", "--json") == 14
        result = json.loads(capsys.readouterr().out)
        assert result["status"] == "needs_action" and ref in result["message"]
        assert project.refs.read(ref).oid == old.oid
        assert fake_trello.card_list(ident) == project.cfg.qa_list
        assert all(method == "GET" for method, _ in fake_trello.requests[since:])


@pytest.mark.parametrize("local_conversion", [False, True], ids=["v1-config", "pending-board-version"])
def test_init_reauth_renews_a_v1_binding(v1, fake_trello, tmp_path, monkeypatch, capsys, local_conversion):
    from kankan import config as v1_config
    from tests.fakes.fake_trello import KEY, TOKEN

    cfg_path = v1.project.paths.kankan_dir / "config.json"
    old_file = tmp_path / "old.properties"
    old_file.write_text(f"custom.key={KEY}\ncustom.token={TOKEN}\n")
    set_old_config(v1, credentials_path=str(old_file), credentials_keys=["custom.key", "custom.token"],
                   migration={"from": 1, "done": [1], "cards": {}})
    monkeypatch.delenv("KANKAN_TRELLO_KEY")
    monkeypatch.delenv("KANKAN_TRELLO_TOKEN")
    if local_conversion:
        with monkeypatch.context() as fault:
            fault.setenv("KANKAN_FAULT", "migrate_step_6")
            with pytest.raises(faults.SimulatedCrash, match="migrate_step_6"):
                invoke("migrate")
        assert load_config(v1.project.paths).migration["done"] == list(range(1, 7))
        desc = fake_trello.state["boards"][v1.project.cfg.board_id]["desc"]
        assert "board-version" not in registry_block(desc)
    old_raw = read_json(cfg_path, {})
    fake_trello.token = TOKEN[:-1] + "1"
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    answers = iter([KEY, fake_trello.token])
    monkeypatch.setattr("builtins.input", lambda _prompt: next(answers))
    since = len(fake_trello.requests)
    assert invoke("init", "--reauth") == 0
    assert all(method == "GET" for method, _ in fake_trello.requests[since:])
    assert v1_config.user_credentials_path().stat().st_mode & 0o777 == 0o600
    expected = dict(old_raw)
    if local_conversion:
        expected.update(credentials_path=None, credentials_keys=None)
    else:
        expected.pop("credentials_path")
        expected.pop("credentials_keys")
        old_cfg = v1_config.Config.v1_binding(v1_config.read_v1(v1.project.paths))
        assert v1_config.load_credentials(old_cfg) == (KEY, fake_trello.token)
    assert read_json(cfg_path, {}) == expected
    assert old_file.read_text() == f"custom.key={KEY}\ncustom.token={TOKEN}\n"
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    assert invoke("migrate") == 0
    assert Project.open(v1.project.paths.repo).trello.me()["id"] == fake_trello.me["id"]
    assert "credentials" in capsys.readouterr().out


def test_migrate_recovers_when_final_board_write_succeeds_without_reply(v1, fake_trello, monkeypatch, capsys):
    from kankan.trello import TrelloClient

    path = v1.project.paths
    board_id = v1.project.cfg.board_id
    set_desc = TrelloClient.set_board_desc

    def lose_reply(client, ident, desc):
        on_disk = load_config(path)
        assert on_disk.migration["done"] == list(range(1, 7))
        set_desc(client, ident, desc)
        raise faults.SimulatedCrash("board version write")

    with monkeypatch.context() as operation:
        operation.setattr(TrelloClient, "set_board_desc", lose_reply)
        with pytest.raises(faults.SimulatedCrash, match="board version write"):
            invoke("migrate")
    assert registry_block(fake_trello.state["boards"][board_id]["desc"])["board-version"] == "2"
    assert load_config(path).migration["done"] == list(range(1, 7))
    since = len(fake_trello.requests)
    foreign = write_registry_block(fake_trello.state["boards"][board_id]["desc"],
                                   {"registry-id": "foreign", "board-version": "2"})
    original = fake_trello.state["boards"][board_id]["desc"]
    fake_trello.state["boards"][board_id]["desc"] = foreign
    assert invoke("migrate") == 14
    assert load_config(path).migration["done"] == list(range(1, 7))
    fake_trello.state["boards"][board_id]["desc"] = original
    assert invoke("migrate") == 0
    assert "nothing to migrate" in capsys.readouterr().out
    assert load_config(path).migration["done"] == list(range(1, 8))
    assert all(method == "GET" for method, _ in fake_trello.requests[since:])


def test_migrate_normalization_answer_is_saved_and_json_is_clean(v1, fake_trello, monkeypatch, capsys):
    board_id = v1.project.cfg.board_id
    ordinary = fake_trello.add_list(board_id, "Normalization")
    card = fake_trello.add_card(ordinary["id"])
    prompts = []

    def decline():
        prompts.append(True)
        return "n"

    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", decline)
    with monkeypatch.context() as fault:
        fault.setenv("KANKAN_FAULT", "migrate_step_2")
        with pytest.raises(faults.SimulatedCrash, match="migrate_step_2"):
            invoke("migrate", "--json")
    assert invoke("migrate", "--json") == 0
    out = capsys.readouterr()
    assert json.loads(out.out)["data"] == {"migrated": True}
    assert "Use the Normalization list? [Y/n]" in out.err
    assert len(prompts) == 1
    cfg = load_config(v1.project.paths)
    assert not cfg.normalization and "normalization" not in cfg.lists
    assert not ordinary["closed"] and fake_trello.state["cards"][card["id"]]["idList"] == ordinary["id"]


def test_migrate_rechecks_binding_after_normalization_prompt(v1, fake_trello, monkeypatch, capsys):
    board = fake_trello.state["boards"][v1.project.cfg.board_id]

    def take_over_while_prompted():
        board["desc"] = write_registry_block(board["desc"], {"registry-id": "foreign", "board-version": "2"})
        return "y"

    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", take_over_while_prompted)
    since = len(fake_trello.requests)

    assert invoke("migrate", "--json") == 14
    assert "another clone" in json.loads(capsys.readouterr().out)["message"]
    assert all(method == "GET" for method, _ in fake_trello.requests[since:])


def test_migrate_checks_binding_in_implementer_label_snapshot(v1, fake_trello, monkeypatch, capsys):
    from kankan.trello import TrelloClient

    cfg = v1.project.cfg
    ident = v1.cards["implemented"]
    original_list = fake_trello.card_list(ident)
    original_labels = list(fake_trello.state["cards"][ident]["idLabels"])
    old_ticks(v1, "Implementation Agents", "claude", "sonnet · medium")
    board = fake_trello.state["boards"][cfg.board_id]
    read_card = TrelloClient.read_card
    takeover_at = None

    def take_over_after_card_read(client, id_or_short, comments=False, **kw):
        nonlocal takeover_at
        read = read_card(client, id_or_short, comments, **kw)
        if id_or_short == ident and takeover_at is None:
            board["desc"] = write_registry_block(board["desc"], {"registry-id": "foreign", "board-version": "2"})
            takeover_at = len(fake_trello.requests)
        return read

    monkeypatch.setattr(TrelloClient, "read_card", take_over_after_card_read)

    assert invoke("migrate", "--json") == 14
    assert takeover_at is not None
    assert "another clone" in json.loads(capsys.readouterr().out)["message"]
    assert fake_trello.card_list(ident) == original_list
    assert fake_trello.state["cards"][ident]["idLabels"] == original_labels
    assert all(method == "GET" for method, _ in fake_trello.requests[takeover_at:])


def test_migration_does_not_remove_worktree_at_seat_symlink_target(v1, tmp_path):
    paths = v1.project.paths
    seat = paths.seat_worktree("claude-1")
    other = tmp_path / "other-worktree"
    gitutil.out(paths.repo, ["worktree", "move", str(seat), str(other)])
    seat.symlink_to(other, target_is_directory=True)
    assert invoke("migrate", "--json") == 14
    assert other.is_dir()
