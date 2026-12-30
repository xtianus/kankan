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
