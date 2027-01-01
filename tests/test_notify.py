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
    project = bind_project(git_repo, fake_trello, monkeypatch, add_card_members=True)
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


@pytest.mark.parametrize("turbo_mode, effective_poll", [(True, 2), (False, 7)])
def test_the_members_are_read_at_the_poll_seconds_setting(git_repo, fake_trello, monkeypatch, turbo_mode, effective_poll):
    project = bind_project(git_repo, fake_trello, monkeypatch, poll_seconds=7, add_card_members=True,
                           turbo_mode=turbo_mode)
    ages = []
    real = project.board.members
    monkeypatch.setattr(project.board, "members", lambda fresh: ages.append(fresh) or real(fresh))
    card = fake_trello.add_card(project.cfg.lists["analysis"], "c")
    notify.ensure_members(project, card["id"])
    assert ages == [max_age(effective_poll)]
    ages.clear()
    monkeypatch.setattr(project.board, "admins", lambda fresh: ages.append(fresh) or [])
    by_kankan = fake_trello.add_card(project.cfg.lists["analysis"], "made by kankan", creator=fake_trello.me["id"])
    notify.recipients(project, by_kankan["id"])  # no human creator: the admins are asked
    assert ages == [max_age(effective_poll)]


def test_kankans_account_is_read_from_trello_when_the_configuration_has_none(env):
    project, fake = env
    project.cfg.kankan_member_id = ""
    assert notify.kankan_member_id(project) == fake.me["id"] == project.cfg.kankan_member_id
    assert not hasattr(project.cfg, "kankan_username")  # version 1's field, not part of schema 2


def _roster_reads(fake):
    """Requests that read the board's members: B6, or B3 with the memberships (board-reads T§5)."""
    return sum(1 for m, p, q in fake.request_params
               if m == "GET" and (p.endswith("/memberships") or q.get("memberships") == "all"))


def test_a_member_who_joins_after_the_kept_roster_is_forwarded_and_an_outsider_costs_one_read(
        git_repo, fake_trello, monkeypatch):
    """board-reads F§3 (review 1): a board read keeps the roster; a person who joins the board and replies within its
    freshness is still forwarded, because the poller checks an unknown author against the roster read live. An
    outsider's comment costs that read once: the cursor then moves past it."""
    from kankan import forward
    from kankan.boardreader import LIVE
    from kankan.launcher import Launcher
    from tests.agent_helpers import Agents, configure
    from tests.launcher_fakes import FakeTmux
    fake = fake_trello
    project = bind_project(git_repo, fake, monkeypatch, normalization=False)
    configure(project, monkeypatch)
    agents = Agents(project, fake, monkeypatch)
    try:
        card = fake.add_card(project.cfg.lists["impl"], "Waiting")
        agent = agents.activate(card, "impl")
        agent.ok("ask", "Who can answer?")
        monkeypatch.delenv("KANKAN_TEST_NO_CACHE", raising=False)
        project.board.snapshot(LIVE)  # keeps the roster, without the person who joins next
        joiner = fake.add_member("joiner")
        fake.add_board_member(project.cfg.board_id, joiner)
        fake.user_comment(card["id"], "a late reply", member_id=joiner["id"])
        launcher = Launcher(project, FakeTmux(), agent.instance)
        launcher.lease = agent.lease
        launcher.task = agent.state().task
        before = _roster_reads(fake)
        forward.poll(launcher)
        pending = agent.state().pending_forward
        assert pending is not None and "a late reply" in pending["text"]
        assert _roster_reads(fake) == before + 1
        forward.confirm(launcher, forward.forward_op_id(pending))
        outsider = fake.add_member("outsider")
        fake.user_comment(card["id"], "from outside the board", member_id=outsider["id"])
        before = _roster_reads(fake)
        forward.poll(launcher)
        assert agent.state().pending_forward is None and _roster_reads(fake) == before + 1
        forward.poll(launcher)  # the cursor moved past the outsider's comment: no read for it again
        assert _roster_reads(fake) == before + 1
    finally:
        agents.release_all()


def test_with_the_setting_off_nothing_is_requested_unless_always(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch)
    card = fake_trello.add_card(project.cfg.lists["analysis"], "c")
    before = len(fake_trello.requests)
    assert notify.ensure_members(project, card["id"]) is True
    assert len(fake_trello.requests) == before
    assert _members(fake_trello, card["id"]) == []
    assert notify.ensure_members(project, card["id"], always=True) is True
    assert _members(fake_trello, card["id"]) == [fake_trello.owner["id"]]


def test_with_mention_adds_a_paragraph_only_to_a_card_that_never_had_members(env):
    project, fake = env
    bare = _card(env)
    assert notify.with_mention(project, bare["id"], "text") == "text\n\n@boardowner"
    held = _card(env)
    fake.user_add_card_member(held["id"], fake.owner["id"])
    assert notify.with_mention(project, held["id"], "text") == "text"
    fake.user_remove_card_member(held["id"], fake.owner["id"])
    assert notify.with_mention(project, held["id"], "text") == "text"


def test_with_mention_cuts_the_text_and_never_the_mention(env):
    project, _ = env
    card = _card(env)
    text = notify.with_mention(project, card["id"], "x" * 500, room=100)
    assert len(text) == 100
    assert text.endswith(f"{notify.TRUNCATED}\n\n@boardowner")
    assert notify.with_mention(project, card["id"], "short", room=100) == "short\n\n@boardowner"
