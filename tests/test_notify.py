"""Notifications through card members for the version 0.2 project (notifications F§3, F§4, F§12; T§2, T§3): the same
rules as version 1's, typed for the schema-2 ``Project``, polling at the ``poll_seconds`` setting."""
import pytest

from kankan.boardreader import max_age
from kankan.errors import KankanError, Status
from kankan import notify
from tests.helpers import bind_project

OBSERVER = {"id": "6b00000000000000000000aa", "username": "watcher", "fullName": "Watcher"}
COLLEAGUE = {"id": "6b00000000000000000000bb", "username": "colleague", "fullName": "Colleague"}


@pytest.fixture
def env(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch)
    fake_trello.add_board_member(project.cfg.board_id, OBSERVER, "observer")
    fake_trello.add_board_member(project.cfg.board_id, COLLEAGUE, "normal")
    return project, fake_trello


def _card(env, **kwargs):
    project, fake = env
    return fake.add_card(project.cfg.lists["analysis"], "c", **kwargs)


def _members(fake, card_id):
    return fake.state["cards"][card_id]["idMembers"]


def test_card_without_members_gets_admins_and_normal_members_but_not_kankan_or_observers(env):
    project, fake = env
    card = _card(env)
    assert notify.ensure_members(project, card["id"]) is True
    assert sorted(_members(fake, card["id"])) == sorted([fake.owner["id"], COLLEAGUE["id"]])
    assert notify.mention(project, card["id"]) == ""
    before = len([r for r in fake.requests if r[0] == "POST"])
    assert notify.ensure_members(project, card["id"]) is True  # members present: nothing written
    assert len([r for r in fake.requests if r[0] == "POST"]) == before


def test_card_with_a_member_keeps_exactly_that_member(env):
    project, fake = env
    card = _card(env)
    fake.user_add_card_member(card["id"], fake.owner["id"])
    assert notify.ensure_members(project, card["id"]) is True
    assert _members(fake, card["id"]) == [fake.owner["id"]]
    assert notify.mention(project, card["id"]) == ""


def test_members_removed_by_the_user_are_never_added_back_and_nobody_is_mentioned(env):
    project, fake = env
    card = _card(env)
    notify.ensure_members(project, card["id"])
    for member in list(_members(fake, card["id"])):
        fake.user_remove_card_member(card["id"], member)
    assert notify.ensure_members(project, card["id"]) is True
    assert _members(fake, card["id"]) == []
    assert notify.mention(project, card["id"]) == ""


def test_kankan_as_only_member_counts_as_no_members(env):
    project, fake = env
    card = _card(env)
    fake.user_add_card_member(card["id"], fake.me["id"])
    assert notify.mention(project, card["id"]) == "@boardowner"
    notify.ensure_members(project, card["id"])
    assert fake.owner["id"] in _members(fake, card["id"])


def test_failed_add_goes_on_and_the_mention_falls_back_to_the_creator(env):
    project, fake = env
    card = _card(env)
    fake.inject("POST", rf"/1/cards/{card['id']}/idMembers", "404", times=10)
    assert notify.ensure_members(project, card["id"]) is False
    assert _members(fake, card["id"]) == []
    assert notify.mention(project, card["id"]) == "@boardowner"


def test_failing_history_read_never_silences(env, monkeypatch):
    project, fake = env
    card = _card(env)

    def broken(card_id):
        raise KankanError(Status.TRELLO_ERROR, "boom")
    monkeypatch.setattr(project.board, "member_history", broken)
    assert notify.mention(project, card["id"]) == "@boardowner"
    assert notify.ensure_members(project, card["id"]) is False


def test_old_human_membership_survives_a_full_page_of_bot_actions(env):
    project, fake = env
    card = _card(env)
    fake.user_add_card_member(card["id"], fake.owner["id"])
    fake.user_remove_card_member(card["id"], fake.owner["id"])
    for _ in range(500):
        fake.user_add_card_member(card["id"], fake.me["id"])
        fake.user_remove_card_member(card["id"], fake.me["id"])
    assert notify.ensure_members(project, card["id"])
    assert _members(fake, card["id"]) == []
    assert notify.mention(project, card["id"]) == ""


def test_answers_are_the_comments_of_board_members_other_than_kankan(env):
    project, fake = env
    card = _card(env)
    fake.user_comment(card["id"], "an answer", member_id=fake.owner["id"])
    fake.user_comment(card["id"], "from an observer", member_id=OBSERVER["id"])
    fake.user_comment(card["id"], "kankan: a note `kankan:op-1`", member_id=fake.owner["id"])
    fake.user_comment(card["id"], "from kankan's account", member_id=fake.me["id"])
    outsider = fake.add_member("outsider")  # a Trello user who is not a member of the board (open commenting)
    fake.user_comment(card["id"], "from outside the board", member_id=outsider["id"])
    texts = [comment.text for comment in notify.answers(project, project.trello.comments(card["id"]))]
    # an observer is a board member; kankan's own comments and an outsider's never reach the agent (workflow F§14.3)
    assert texts == ["an answer", "from an observer"]


def test_the_members_are_read_at_the_poll_seconds_setting(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch, poll_seconds=7)
    ages = []
    real = project.board.members
    monkeypatch.setattr(project.board, "members", lambda fresh: ages.append(fresh) or real(fresh))
    card = fake_trello.add_card(project.cfg.lists["analysis"], "c")
    notify.ensure_members(project, card["id"])
    assert ages == [max_age(7)]
    ages.clear()
    monkeypatch.setattr(project.board, "admins", lambda fresh: ages.append(fresh) or [])
    by_kankan = fake_trello.add_card(project.cfg.lists["analysis"], "made by kankan", creator=fake_trello.me["id"])
    notify.recipients(project, by_kankan["id"])  # no human creator: the admins are asked
    assert ages == [max_age(7)]


def test_kankans_account_is_read_from_trello_when_the_configuration_has_none(env):
    project, fake = env
    project.cfg.kankan_member_id = ""
    assert notify.kankan_member_id(project) == fake.me["id"] == project.cfg.kankan_member_id
    assert not hasattr(project.cfg, "kankan_username")  # version 1's field, not part of schema 2


def test_answers_reread_the_roster_live_for_an_unknown_author(env, monkeypatch):
    """A person who joined after the kept roster (refreshed by every board read, board-reads T§5.2) and replied is
    not dropped: an unknown author makes the roster read live once; an outsider is still never forwarded."""
    monkeypatch.delenv("KANKAN_TEST_NO_CACHE", raising=False)
    project, fake = env
    card = _card(env)
    project.board.snapshot(max_age(60))  # keeps the roster
    newcomer = fake.add_member("newcomer")
    fake.add_board_member(project.cfg.board_id, newcomer)
    fake.user_comment(card["id"], "a reply from a new member", member_id=newcomer["id"])
    outsider = fake.add_member("outsider")
    fake.user_comment(card["id"], "from outside the board", member_id=outsider["id"])
    ages = []
    real = project.board.members
    monkeypatch.setattr(project.board, "members", lambda fresh: ages.append(fresh) or real(fresh))
    texts = [c.text for c in notify.answers(project, project.trello.comments(card["id"]), max_age(60))]
    assert texts == ["a reply from a new member"] and len(ages) == 2 and ages[1].live
    ages.clear()
    known = [c for c in project.trello.comments(card["id"]) if c.member_id == newcomer["id"]]
    assert notify.answers(project, known, max_age(60)) and len(ages) == 1  # every author known: no live read
