"""Returning a previously started card to Normalization."""

from kankan import checklists, dispatcher, normalization_controller, normalization_reset
from kankan.boardreader import LIVE
from tests.helpers import bind_project


def prepare(git_repo, fake, monkeypatch):
    project = bind_project(git_repo, fake, monkeypatch)
    card = fake.add_card(project.cfg.lists["normalization"], "Returning task")
    assert project.refs.transaction([
        normalization_reset.started_op(project.refs, card["id"], project.cfg.board_id, card["shortLink"])
    ])
    actor = dispatcher.occupy_lease(project)
    return project, card, actor


def step(project, actor):
    normalization_controller.run(project, actor, project.board.snapshot(LIVE))


def offer(project, actor, card_id):
    for _ in range(8):
        step(project, actor)
        current = normalization_reset.read(project.refs, card_id)
        if current and current[0].operation and current[0].operation.stage == "offered":
            return current[0].operation
    raise AssertionError("reset offer did not settle")


def test_unhold_preserves_comments_and_ticks(git_repo, fake_trello, monkeypatch):
    fake = fake_trello
    project, card, actor = prepare(git_repo, fake, monkeypatch)
    card_id = card["id"]
    project.trello.add_comment(card_id, "Keep this", "reset-preserve-test")
    operation = offer(project, actor, card_id)
    live = project.board.card(card_id, LIVE)
    assert live is not None
    item = checklists.find(live, checklists.WORKFLOW, "skip analysis phase")
    assert item is not None
    fake.user_tick_check_item(card_id, item.id)
    fake.user_tick_check_item(card_id, operation.data["item_id"])
    fake.user_label(card_id, project.cfg.labels["hold"], add=False)
    step(project, actor)
    step(project, actor)
    live = project.board.card(card_id, LIVE)
    assert live is not None
    assert checklists.find_by_id(live, operation.data["item_id"]) is None
    preserved = checklists.find_by_id(live, item.id)
    assert preserved is not None and preserved[1].state == "complete"
    assert any(comment.text.startswith("Keep this") for comment in project.board.live_comment_inventory(card_id))


def test_authorized_reset_restores_defaults_and_removes_comments(git_repo, fake_trello, monkeypatch):
    fake = fake_trello
    project, card, actor = prepare(git_repo, fake, monkeypatch)
    card_id = card["id"]
    project.trello.add_comment(card_id, "Old comment", "reset-cleanup-test")
    operation = offer(project, actor, card_id)
    live = project.board.card(card_id, LIVE)
    assert live is not None
    item = checklists.find(live, checklists.WORKFLOW, "skip analysis phase")
    assert item is not None
    fake.user_tick_check_item(card_id, item.id)
    member = fake.add_member("reset-user")
    fake.add_board_member(project.cfg.board_id, member)
    fake.user_tick_check_item(card_id, operation.data["item_id"], member_id=member["id"])
    for _ in range(8):
        step(project, actor)
    current = normalization_reset.read(project.refs, card_id)
    assert current is not None and current[0].operation is not None
    assert current[0].operation.stage == "settled"
    live = project.board.card(card_id, LIVE)
    assert live is not None
    restored = checklists.find_by_id(live, item.id)
    assert restored is not None and restored[1].state == "incomplete"
    assert checklists.find_by_id(live, operation.data["item_id"]) is None
    comments = project.board.live_comment_inventory(card_id)
    assert len(comments) == 1 and "this card is normalized" in comments[0].text


def test_preserved_merge_request_marker_does_not_restore_merge_routing(git_repo, fake_trello, monkeypatch):
    from kankan import normalize, workflow

    fake = fake_trello
    project, card, actor = prepare(git_repo, fake, monkeypatch)
    card_id = card["id"]
    marker = "kankan-merge-request: feature 0123456789abcdef kankan-agents request"
    fake.state["cards"][card_id]["desc"] = marker
    offer(project, actor, card_id)
    fake.user_label(card_id, project.cfg.labels["hold"], add=False)
    step(project, actor)
    step(project, actor)
    live = project.board.card(card_id, LIVE)
    assert live is not None and live.desc == marker
    snapshot = project.board.snapshot(LIVE)
    assert workflow.Context(project, snapshot, {}).kind(live, None) == "task"
    assert normalize.route_normalized(project, actor, card_id) == "analysis"


def test_cleanup_resumes_after_manual_departure(git_repo, fake_trello, monkeypatch):
    fake = fake_trello
    project, card, actor = prepare(git_repo, fake, monkeypatch)
    card_id = card["id"]
    operation = offer(project, actor, card_id)
    member = fake.add_member("reset-user")
    fake.add_board_member(project.cfg.board_id, member)
    fake.user_tick_check_item(card_id, operation.data["item_id"], member_id=member["id"])
    step(project, actor)
    current = normalization_reset.read(project.refs, card_id)
    assert current is not None and current[0].operation is not None
    assert current[0].operation.stage == "authorized_cleanup"
    fake.user_move(card_id, project.cfg.lists["impl"])
    fake.user_label(card_id, project.cfg.labels["hold"], add=False)
    for _ in range(6):
        step(project, actor)
    live = project.board.card(card_id, LIVE)
    assert live is not None and live.list_id == project.cfg.lists["normalization"]
    assert project.cfg.labels["hold"] in live.label_ids


def test_new_card_does_not_get_a_reset_offer(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch)
    card = fake_trello.add_card(project.cfg.lists["normalization"], "New card")
    actor = dispatcher.occupy_lease(project)
    step(project, actor)
    assert normalization_reset.read(project.refs, card["id"]) is None


def test_git_reset_refuses_a_tip_changed_after_inventory(git_repo, fake_trello, monkeypatch):
    import pytest
    from kankan import gitutil, normalization_git
    from kankan.errors import KankanError

    project = bind_project(git_repo, fake_trello, monkeypatch)
    short = "abcdefgh"
    ref = f"refs/heads/26kankan-{short}"
    gitutil.run(git_repo, ["update-ref", ref, "HEAD"])
    inventory = normalization_git.inventory(project, short)
    gitutil.run(git_repo, ["commit", "--allow-empty", "-m", "New tip"])
    gitutil.run(git_repo, ["update-ref", ref, "HEAD"])
    with pytest.raises(KankanError, match="changed after reset authorization"):
        normalization_git.delete_inventory(project, short, inventory)
    assert gitutil.rev(git_repo, ref) == gitutil.rev(git_repo, "HEAD")


def test_reset_fences_held_record_and_preserves_dirty_checkout(git_repo, fake_trello, monkeypatch):
    from kankan import cards, gitutil, worktrees
    from kankan.refstore import card_ref

    project, card, actor = prepare(git_repo, fake_trello, monkeypatch)
    card_id = card["id"]
    short = card["shortLink"]
    holder = "impl-codex-1"
    branch = f"26kankan-{short}"
    checkout = project.paths.worktree_root / holder
    checkout.parent.mkdir(parents=True, exist_ok=True)
    gitutil.run(git_repo, ["worktree", "add", "-b", branch, str(checkout)])
    tip = gitutil.rev(git_repo, f"refs/heads/{branch}")
    (checkout / "unfinished.txt").write_text("unfinished", encoding="utf-8")
    old = cards.Record(card=card_id, short=short, stage="impl", holder=holder, held="active", assignment="old",
                       session="old", branch=branch, plan={"path": "old-plan.md"})
    project.refs.create(card_ref(card_id), project.refs.write_blob(old.to_dict()))
    operation = offer(project, actor, card_id)
    assert project.refs.read(card_ref(card_id)) is None
    recovered = project.paths.worktree_root / "normalization-recovery" / f"{short}-{operation.operation_id}"
    assert (recovered / "unfinished.txt").read_text(encoding="utf-8") == "unfinished"
    assert worktrees.detached(recovered)
    assert gitutil.rev(git_repo, f"refs/heads/{branch}") == tip


def test_unknown_remote_card_branch_stops_inventory(git_repo, fake_trello, monkeypatch, tmp_path):
    import pytest
    from kankan import gitutil, normalization_git
    from kankan.errors import KankanError

    project = bind_project(git_repo, fake_trello, monkeypatch)
    remote = tmp_path / "remote.git"
    gitutil.run(git_repo, ["init", "--bare", str(remote)])
    gitutil.run(git_repo, ["remote", "add", "origin", str(remote)])
    gitutil.run(git_repo, ["push", "origin", "HEAD:refs/heads/26kankan-abcdefgh"])
    with pytest.raises(KankanError, match="unverified card branches on origin"):
        normalization_git.inventory(project, "abcdefgh")


def test_lost_stay_file_keeps_settled_reset_epoch(git_repo, fake_trello, monkeypatch):
    from kankan import normalize

    project, card, actor = prepare(git_repo, fake_trello, monkeypatch)
    card_id = card["id"]
    offer(project, actor, card_id)
    fake_trello.user_label(card_id, project.cfg.labels["hold"], add=False)
    step(project, actor)
    step(project, actor)
    entries = normalize.load(project.paths)
    stay = entries[card_id]["stay"]
    (project.paths.kankan_dir / normalize.FILE).unlink()
    fake_trello.user_label(card_id, project.cfg.labels["hold"])
    normalizer = normalize.Normalizer(project, actor, project.board.snapshot(LIVE), {}, {})
    normalizer.run()
    assert normalize.load(project.paths)[card_id]["stay"] == stay


def test_preserve_offer_names_removed_integration_label(git_repo, fake_trello, monkeypatch):
    from kankan import cards, gitutil
    from kankan.refstore import card_ref

    project, card, actor = prepare(git_repo, fake_trello, monkeypatch)
    card_id = card["id"]
    short = card["shortLink"]
    branch = f"26kankan-{short}"
    gitutil.run(git_repo, ["branch", branch])
    gitutil.run(git_repo, ["branch", "non-default"])
    label = project.trello.create_label(project.cfg.board_id, "integration:non-default", "blue")
    fake_trello.user_label(card_id, label.id)
    previous = cards.Record(card=card_id, short=short, stage="impl", branch=branch,
                            integration_branch="non-default", label_snapshot=["integration:non-default"])
    project.refs.create(card_ref(card_id), project.refs.write_blob(previous.to_dict()))
    offer(project, actor, card_id)
    live = project.board.card(card_id, LIVE)
    assert live is not None and label.id not in live.label_ids
    assert any("restore the removed label" in comment.text and "integration:non-default" in comment.text
               for comment in project.board.live_comment_inventory(card_id))
    fake_trello.user_label(card_id, label.id)
    fake_trello.user_label(card_id, project.cfg.labels["hold"], add=False)
    step(project, actor)
    step(project, actor)
    assert normalization_reset.previous_branch(project.refs, card_id)["integration_branch"] == "non-default"
    assert gitutil.rev(git_repo, f"refs/heads/{branch}") is not None


def test_legacy_return_from_done_with_missing_history_stays_held(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch)
    card = fake_trello.add_card(project.cfg.lists["done"], "Legacy card")
    card_id = card["id"]
    fake_trello.user_move(card_id, project.cfg.lists["normalization"])
    actor = dispatcher.occupy_lease(project)
    step(project, actor)
    current = normalization_reset.read(project.refs, card_id)
    assert current is not None and current[0].operation is not None
    assert current[0].operation.data["history_unknown"]
    live = project.board.card(card_id, LIVE)
    assert live is not None and project.cfg.labels["hold"] in live.label_ids
    assert checklists.find(live, checklists.USER_COMMANDS, checklists.RESET_CARD) is None


def test_reset_merge_request_uses_task_defaults_and_routing(git_repo, fake_trello, monkeypatch):
    from kankan import normalize

    fake = fake_trello
    project, card, actor = prepare(git_repo, fake, monkeypatch)
    card_id = card["id"]
    marker = "kankan-merge-request: feature 0123456789abcdef kankan-agents request"
    fake.state["cards"][card_id]["desc"] = marker
    operation = offer(project, actor, card_id)
    live = project.board.card(card_id, LIVE)
    assert live is not None
    skips = [checklists.find(live, checklists.WORKFLOW, name)
             for name in ("skip analysis phase", "skip review phase")]
    for item in skips:
        assert item is not None
        fake.user_tick_check_item(card_id, item.id)
    member = fake.add_member("reset-user")
    fake.add_board_member(project.cfg.board_id, member)
    fake.user_tick_check_item(card_id, operation.data["item_id"], member_id=member["id"])
    for _ in range(8):
        step(project, actor)
    live = project.board.card(card_id, LIVE)
    assert live is not None and live.desc == marker
    for name in ("skip analysis phase", "skip review phase"):
        item = checklists.find(live, checklists.WORKFLOW, name)
        assert item is not None and item.state == "incomplete"
    fake.user_label(card_id, project.cfg.labels["hold"], add=False)
    assert normalize.route_normalized(project, actor, card_id) == "analysis"
