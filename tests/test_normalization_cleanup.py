"""Board-side cleanup of an authorized normalization reset."""

from kankan import normalization_cleanup
from kankan.boardreader import LIVE
from kankan.errors import KankanError, Status
from tests.helpers import bind_project


def test_purge_deletes_bot_attachments_and_preserves_user_attachments(git_repo, fake_trello, monkeypatch):
    fake = fake_trello
    project = bind_project(git_repo, fake, monkeypatch, normalization=False)
    card = fake.add_card(project.cfg.lists["impl"], "Reset")
    fake.user_comment(card["id"], "old")
    fake.upload(card["id"], "bot.txt", b"bot", member_id=fake.me["id"])
    user = fake.add_member("reset-user")
    fake.upload(card["id"], "user.txt", b"user", member_id=user["id"])

    result = normalization_cleanup.purge(project, card["id"], card["shortLink"], project.cfg.board_id, fake.me["id"])

    assert result.complete
    assert project.board.live_comment_inventory(card["id"]) == []
    remaining = project.board.card(card["id"], LIVE)
    assert remaining is not None
    assert [item.name for item in remaining.attachment_items] == ["user.txt"]


def test_purge_reports_refused_comment_then_continues_after_author_removes_it(git_repo, fake_trello, monkeypatch):
    fake = fake_trello
    project = bind_project(git_repo, fake, monkeypatch, normalization=False)
    card = fake.add_card(project.cfg.lists["impl"], "Reset")
    comment = fake.user_comment(card["id"], "user comment")
    delete = project.trello.delete_comment

    def refuse(card_id, comment_id):
        if comment_id == comment["id"]:
            raise KankanError(Status.TRELLO_ERROR, "forbidden", {"status": 403})
        delete(card_id, comment_id)

    monkeypatch.setattr(project.trello, "delete_comment", refuse)
    result = normalization_cleanup.purge(project, card["id"], card["shortLink"], project.cfg.board_id, fake.me["id"])
    assert not result.complete
    assert [(item.kind, item.item_id) for item in result.obstacles] == [("comment", comment["id"])]
    fake.user_delete_comment(comment["id"])
    assert normalization_cleanup.purge(project, card["id"], card["shortLink"], project.cfg.board_id,
                                       fake.me["id"]).complete


def test_purge_rejects_wrong_bound_identity(git_repo, fake_trello, monkeypatch):
    fake = fake_trello
    project = bind_project(git_repo, fake, monkeypatch, normalization=False)
    card = fake.add_card(project.cfg.lists["impl"], "Reset")
    fake.user_comment(card["id"], "keep")
    result = normalization_cleanup.purge(project, card["id"], "badshort", project.cfg.board_id, fake.me["id"])
    assert not result.complete
    assert result.obstacles[0].kind == "card"
    assert len(project.board.live_comment_inventory(card["id"])) == 1
