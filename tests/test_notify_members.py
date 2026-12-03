"""Notifications through card members (notifications F§3, F§4, F§12; T§2, T§3)."""

import pytest

from kankan import boardsettings, boardconfig, cardsections_feedback as fb, notify
from kankan.adapters import adapter_types
from kankan.cardsections import fingerprint, parse
from kankan.config import project_lock
from kankan.errors import KankanError, Status

OBSERVER = {"id": "6b00000000000000000000aa", "username": "watcher", "fullName": "Watcher"}
COLLEAGUE = {"id": "6b00000000000000000000bb", "username": "colleague", "fullName": "Colleague"}


@pytest.fixture
def env(kproject, fake_trello, virtual_time):
    fake_trello.add_board_member(kproject.cfg.board_id, OBSERVER, "observer")
    fake_trello.add_board_member(kproject.cfg.board_id, COLLEAGUE, "normal")
    return kproject, fake_trello


def _members(fake, card_id):
    return fake.state["cards"][card_id]["idMembers"]


def test_card_without_members_gets_admins_and_normal_members_but_not_kankan_or_observers(env):
    project, fake = env
    card = fake.add_card(project.cfg.backlog, "c")
    assert notify.ensure_members(project, card["id"]) is True
    assert sorted(_members(fake, card["id"])) == sorted([fake.owner["id"], COLLEAGUE["id"]])
    assert notify.mention(project, card["id"]) == ""
    before = len([r for r in fake.requests if r[0] == "POST"])
    assert notify.ensure_members(project, card["id"]) is True  # members present: nothing written
    assert len([r for r in fake.requests if r[0] == "POST"]) == before


def test_card_with_a_member_keeps_exactly_that_member(env):
    project, fake = env
    card = fake.add_card(project.cfg.backlog, "c")
    fake.user_add_card_member(card["id"], fake.owner["id"])
    assert notify.ensure_members(project, card["id"]) is True
    assert _members(fake, card["id"]) == [fake.owner["id"]]
    assert notify.mention(project, card["id"]) == ""


def test_members_removed_by_the_user_are_never_added_back_and_nobody_is_mentioned(env):
    project, fake = env
    card = fake.add_card(project.cfg.backlog, "c")
    notify.ensure_members(project, card["id"])
    for member in list(_members(fake, card["id"])):
        fake.user_remove_card_member(card["id"], member)
    assert notify.ensure_members(project, card["id"]) is True
    assert _members(fake, card["id"]) == []
    assert notify.mention(project, card["id"]) == ""


def test_kankan_as_only_member_counts_as_no_members(env):
    project, fake = env
    card = fake.add_card(project.cfg.backlog, "c")
    fake.user_add_card_member(card["id"], fake.me["id"])
    assert notify.mention(project, card["id"]) == "@boardowner"
    notify.ensure_members(project, card["id"])
    assert fake.owner["id"] in _members(fake, card["id"])


def test_failed_add_goes_on_and_the_mention_falls_back_to_the_creator(env):
    project, fake = env
    card = fake.add_card(project.cfg.backlog, "c")
    fake.inject("POST", rf"/1/cards/{card['id']}/idMembers", "404", times=10)
    assert notify.ensure_members(project, card["id"]) is False
    assert _members(fake, card["id"]) == []
    assert notify.mention(project, card["id"]) == "@boardowner"


def test_failing_history_read_never_silences(env, monkeypatch):
    project, fake = env
    card = fake.add_card(project.cfg.backlog, "c")

    def broken(card_id):
        raise KankanError(Status.TRELLO_ERROR, "boom")
    monkeypatch.setattr(project.board, "member_history", broken)
    assert notify.mention(project, card["id"]) == "@boardowner"
    assert notify.ensure_members(project, card["id"]) is False


def test_invalid_headings_get_members_before_the_error_comment(env):
    project, fake = env
    card = fake.add_card(project.cfg.backlog, "c", desc="spec\n## agent: cluade\nx\n")
    read = project.trello.card(card["id"])
    types = adapter_types(project.paths)
    with project_lock(project.paths):
        fb.record_invalid_locked(project, read, fingerprint(read.desc, types), parse(read.desc, types).problems)
    fb.drain(project)
    assert fake.owner["id"] in _members(fake, card["id"])
    posted = [c.text for c in project.trello.comments(card["id"]) if "kankan:sections-" in c.text]
    assert len(posted) == 1 and "@" not in posted[0]


def test_kankan_list_cards_get_members_once_and_a_failure_retries(env):
    project, fake = env
    lst = fake.add_list(project.cfg.board_id, "kankan")
    first = fake.add_card(lst["id"], "implementation")
    second = fake.add_card(lst["id"], "Instructions")
    fake.inject("POST", rf"/1/cards/{second['id']}/idMembers", "404", times=10)
    boardsettings.ensure_list_members(project, project.trello.settings_cards(lst["id"]))
    assert fake.owner["id"] in _members(fake, first["id"]) and _members(fake, second["id"]) == []
    assert boardconfig.load(project.paths).members_done == [first["id"]]
    fake.faults.clear()
    reads = len(fake.requests)
    boardsettings.ensure_list_members(project, project.trello.settings_cards(lst["id"]))
    assert fake.owner["id"] in _members(fake, second["id"])
    assert sorted(boardconfig.load(project.paths).members_done) == sorted([first["id"], second["id"]])
    assert not any(first["id"] in path for _, path in fake.requests[reads:])  # recorded: not read again
    fake.user_move(first["id"], project.cfg.backlog)
    boardsettings.ensure_list_members(project, project.trello.settings_cards(lst["id"]))
    assert boardconfig.load(project.paths).members_done == [second["id"]]  # left the list: forgotten


def test_one_refused_member_does_not_stop_the_others(env):
    project, fake = env
    card = fake.add_card(project.cfg.backlog, "c")
    real = project.trello.add_card_member

    def add(card_id, member_id):
        if member_id == fake.owner["id"]:
            raise KankanError(Status.TRELLO_ERROR, "refused")
        real(card_id, member_id)
    project.trello.add_card_member = add
    assert notify.ensure_members(project, card["id"]) is False
    assert _members(fake, card["id"]) == [COLLEAGUE["id"]]


def test_setting_card_comment_after_members_from_any_drain(env):
    project, fake = env
    lst = fake.add_list(project.cfg.board_id, "kankan")
    card = fake.add_card(lst["id"], "implementation")
    with project_lock(project.paths):
        state = boardconfig.load(project.paths)
        state.cards[card["id"]] = {"invalid": True}
        state.pending.append({"id": "c1", "kind": "comment", "card_id": card["id"], "text": "bad value",
                              "revision": 1})
        boardsettings._save(project, state)
    boardsettings.drain_actions(project)  # as the claim path does, before any ensure_list_members
    assert fake.owner["id"] in _members(fake, card["id"])
    posted = [c.text for c in project.trello.comments(card["id"]) if "bad value" in c.text]
    assert len(posted) == 1 and "@" not in posted[0]


def test_old_human_membership_survives_a_full_page_of_bot_actions(env):
    project, fake = env
    card = fake.add_card(project.cfg.backlog, "c")
    fake.user_add_card_member(card["id"], fake.owner["id"])
    fake.user_remove_card_member(card["id"], fake.owner["id"])
    for _ in range(500):
        fake.user_add_card_member(card["id"], fake.me["id"])
        fake.user_remove_card_member(card["id"], fake.me["id"])
    assert notify.ensure_members(project, card["id"])
    assert _members(fake, card["id"]) == []
    assert notify.mention(project, card["id"]) == ""
