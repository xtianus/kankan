"""``kankan destroy`` of version 0.2: the board inventory (operations F§7 "What is removed and kept", T§7 "On the
board"), ported from ``tests/test_destroy_board.py``: kankan's eight lists are emptied and kept, none archived."""

import os
from pathlib import Path

import pytest

from kankan import messages as trello_messages
from kankan.config import REGISTRY_START, write_registry_block
from kankan.errors import KankanError, Status
from kankan.trello import TrelloClient
from kankan import adapters, destroy, labels, messages
from tests.helpers import bind_project

LISTS = ("Normalization", "Analysis", "Blocked", "kankan", "Implementation", "Review", "Integration", "Done")


@pytest.fixture
def kproject(git_repo, fake_trello, monkeypatch):
    return bind_project(git_repo, fake_trello, monkeypatch)


def setup_board(project, fake):
    """kankan's lists by name, and a foreign ``Ideas`` list."""
    names = dict(zip(("normalization", "analysis", "blocked", "kankan", "impl", "review", "integration", "done"),
                     LISTS))
    ids = {names[key]: list_id for key, list_id in project.cfg.lists.items()}
    ids["Ideas"] = fake.add_list(project.cfg.board_id, "Ideas")["id"]
    return ids


def plan_of(project):
    return destroy.board_plan(destroy.Ctx.open(project.paths.repo))


def set_desc(project, fake, desc):
    fake.state["boards"][project.cfg.board_id]["desc"] = desc


SECRET_NAME = "Zanzibar Quokka Board 7f3e"


def secret_name(project, fake):
    fake.state["boards"][project.cfg.board_id]["name"] = SECRET_NAME


def edit_route(fake, monkeypatch, edit):
    """Let ``edit(method, path, params, payload)`` change each fake response payload in place."""
    original = fake.route

    def route(method, path, params):
        status, payload = original(method, path, params)
        edit(method, path, params, payload)
        return status, payload
    monkeypatch.setattr(fake, "route", route)


def is_board_read(path, params):
    """``TrelloClient.board`` (fields only), as opposed to the nested read (``lists`` asked)."""
    return path.count("/") == 3 and not params.get("lists")


def is_nested_read(path, params):
    return path.count("/") == 3 and bool(params.get("lists"))


def assert_needs_action(project, message):
    with pytest.raises(KankanError) as err:
        plan_of(project)
    assert err.value.status == Status.NEEDS_ACTION
    assert err.value.message == message
    return err.value


def only_gets(fake):
    assert {method for method, _ in fake.requests} == {"GET"}


# --- resume_time --------------------------------------------------------------------------------------------

def test_resume_time_strict():
    assert labels.resume_time("Resume 2026-11-20 10:00").strftime("%Y-%m-%d %H:%M") == "2026-11-20 10:00"
    assert labels.resume_time("Resume 2026-11-20 10:00").tzinfo is not None
    for name in ("Resume hiring", "Resume 2026-1-2 3:04", "XResume 2026-11-20 10:00", "resume 2026-11-20 10:00",
                 "Resume 2026-11-20 10:00 ", "2026-11-20 10:00"):
        assert labels.resume_time(name) is None, name


# --- Inventory ----------------------------------------------------------------------------------------------

def test_board_plan_cards_open_and_archived(kproject, fake_trello):
    ids = setup_board(kproject, fake_trello)
    secret_name(kproject, fake_trello)
    backlog = [fake_trello.add_card(ids["Analysis"], f"b{i}")["id"] for i in range(3)]
    archived = fake_trello.add_card(ids["Done"], "old")["id"]
    fake_trello.user_archive(archived)
    review = [fake_trello.add_card(ids["Review"], f"r{i}")["id"] for i in range(2)]
    settings = fake_trello.add_card(ids["kankan"], "Settings")["id"]
    idea = fake_trello.add_card(ids["Ideas"], "idea")["id"]
    plan, reason = plan_of(kproject)
    assert reason is None
    assert {key: sorted(value) for key, value in plan.cards.items() if value} == {
        ids["Analysis"]: sorted(backlog), ids["Done"]: [archived], ids["Review"]: sorted(review),
        ids["kankan"]: [settings]}
    assert all(idea not in value for value in plan.cards.values())
    assert plan.seat_lists == []
    assert plan.board_id == kproject.cfg.board_id and plan.short == kproject.cfg.board_short
    assert plan.name == SECRET_NAME and plan.has_block is True
    assert plan.list_names[ids["Analysis"]] == "kk: Analysis" and plan.list_names[ids["Review"]] == "kk: Review"
    assert plan.kept_lists == [(ids[name], "kk: " + name) for name in LISTS]
    assert SECRET_NAME not in repr(plan)  # the board name is never shown
    assert any(path.endswith("/cards/closed") for _, path in fake_trello.requests)
    only_gets(fake_trello)


def test_board_plan_without_normalization(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=False)
    stray = fake_trello.add_list(project.cfg.board_id, "Normalization")["id"]
    card = fake_trello.add_card(stray, "the user's")["id"]
    plan, _ = plan_of(project)
    assert stray not in plan.cards and all(card not in cards for cards in plan.cards.values())
    assert [name for _, name in plan.kept_lists] == ["kk: " + name for name in LISTS if name != "Normalization"]


def test_board_plan_resume_labels(kproject, fake_trello):
    ids = setup_board(kproject, fake_trello)
    board_id = kproject.cfg.board_id
    unused = fake_trello.add_label(board_id, "Resume 2026-11-20 10:00")["id"]
    on_target = fake_trello.add_label(board_id, "Resume 2026-11-22 08:00")["id"]
    others = [fake_trello.add_label(board_id, name)["id"]
              for name in ("Resume hiring", "Resume 2026-1-2 3:04", "XResume 2026-11-20 10:00")]
    kept = fake_trello.add_label(board_id, "Resume 2026-11-21 09:00")["id"]
    card = fake_trello.add_card(ids["Analysis"], "waiting")["id"]
    fake_trello.user_label(card, on_target)
    outside = fake_trello.add_card(ids["Ideas"], "idea")["id"]
    fake_trello.user_label(outside, kept)
    fake_trello.user_label(outside, others[0])
    fake_trello.user_archive(outside)
    plan, _ = plan_of(kproject)
    assert sorted(plan.labels) == sorted([unused, on_target])
    assert plan.kept_labels == ["Resume 2026-11-21 09:00"]
    only_gets(fake_trello)


def test_board_plan_agent_type_labels(kproject, fake_trello):
    """Phase labels F§5: every agent type label, whoever carries it; the user's look-alikes stay."""
    ids = setup_board(kproject, fake_trello)
    board_id = kproject.cfg.board_id
    agent = [fake_trello.add_label(board_id, name)["id"]
             for name in ("analysis: claude-opus56-high", "impl: claude-opus56-low", "review: devin-swe21-medium",
                          "integ: claude-sonnet56-low", "claude-opus55-medium")]
    others = [fake_trello.add_label(board_id, name)["id"]
              for name in ("review: needs-more-work", "claude-code-review", "integration: claude-sonnet56-low",
                           "impl: nosuch-opus56-low", "Review overflow")]
    outside = fake_trello.add_card(ids["Ideas"], "idea")["id"]
    for label_id in agent[:2] + others[:1]:
        fake_trello.user_label(outside, label_id)
    plan, _ = plan_of(kproject)
    assert sorted(plan.labels) == sorted(agent)
    assert plan.kept_labels == []
    only_gets(fake_trello)


@pytest.mark.parametrize("damage", ["malformed", "read_error"])
def test_board_plan_with_an_unreadable_adapter_file(kproject, fake_trello, damage):
    """Phase labels T§5: the shipped harnesses serve when an adapter file cannot be read."""
    setup_board(kproject, fake_trello)
    label = fake_trello.add_label(kproject.cfg.board_id, "review: devin-swe21-medium")["id"]
    override = Path(os.path.expanduser("~")) / ".config" / "kankan" / "agents.json"
    override.parent.mkdir(parents=True, exist_ok=True)
    if damage == "malformed":
        override.write_text("not json")
    else:
        override.unlink(missing_ok=True)
        override.mkdir()  # reading a directory fails, also as root
    with pytest.raises(KankanError):
        adapters.adapter_types(kproject.paths.repo, installed_only=False)
    plan, _ = plan_of(kproject)
    assert plan.labels == [label]


def test_board_plan_duplicate_names(kproject, fake_trello):
    ids = setup_board(kproject, fake_trello)
    twin = fake_trello.add_list(kproject.cfg.board_id, "Analysis")["id"]
    ours = fake_trello.add_card(ids["Analysis"], "ours")["id"]
    fake_trello.add_card(twin, "theirs")
    plan, _ = plan_of(kproject)
    assert plan.cards[ids["Analysis"]] == [ours]
    assert twin not in plan.cards and twin not in [ident for ident, _ in plan.kept_lists]


def test_board_plan_renamed_list(kproject, fake_trello):
    ids = setup_board(kproject, fake_trello)
    fake_trello.state["lists"][ids["Analysis"]]["name"] = "Todo"
    plan, _ = plan_of(kproject)
    assert (ids["Analysis"], "Todo") in plan.kept_lists
    assert plan.list_names[ids["Analysis"]] == "Todo"


# --- Ownership ----------------------------------------------------------------------------------------------

def test_board_plan_other_clone(kproject, fake_trello):
    setup_board(kproject, fake_trello)
    set_desc(kproject, fake_trello, write_registry_block("test board", {"registry-id": "someone-else"}))
    assert plan_of(kproject) == (None, "another clone")


def test_board_plan_absent_block_ours(kproject, fake_trello):
    ids = setup_board(kproject, fake_trello)
    set_desc(kproject, fake_trello, "test board")
    card = fake_trello.add_card(ids["Analysis"], "left")["id"]
    plan, reason = plan_of(kproject)
    assert reason is None and plan.has_block is False and plan.cards[ids["Analysis"]] == [card]


def test_board_plan_malformed_block(kproject, fake_trello):
    setup_board(kproject, fake_trello)
    secret_name(kproject, fake_trello)
    set_desc(kproject, fake_trello, f"{SECRET_NAME}\n\n{REGISTRY_START}\nregistry-id: x\n")
    err = assert_needs_action(kproject, messages.DESTROY_REGISTRY_MALFORMED)
    assert SECRET_NAME not in str(err) and SECRET_NAME not in repr(err.data)


# --- Errors -------------------------------------------------------------------------------------------------

def test_board_plan_no_configuration(git_repo, fake_trello):
    assert destroy.board_plan(destroy.Ctx.open(git_repo)) == (None, "no configuration")


def test_board_plan_no_credentials(kproject, fake_trello, monkeypatch):
    monkeypatch.delenv("KANKAN_TRELLO_KEY")
    monkeypatch.delenv("KANKAN_TRELLO_TOKEN")
    assert plan_of(kproject) == (None, "unreadable: credentials")
    assert fake_trello.requests == []


@pytest.mark.parametrize("fault", ["401", "403", "404"])
def test_board_plan_unreadable(kproject, fake_trello, fault):
    setup_board(kproject, fake_trello)
    fake_trello.inject("GET", rf"^/1/boards/{kproject.cfg.board_id}$", fault)
    assert plan_of(kproject) == (None, f"unreadable: {fault}")


def test_board_plan_missing_board(kproject, fake_trello):
    setup_board(kproject, fake_trello)
    del fake_trello.state["boards"][kproject.cfg.board_id]
    assert plan_of(kproject) == (None, "unreadable: 404")


def assert_transient(project):
    with pytest.raises(KankanError) as err:
        plan_of(project)
    assert err.value.status == Status.NEEDS_ACTION
    assert err.value.message == messages.DESTROY_TRELLO_TRANSIENT
    assert err.value.data is None


@pytest.mark.parametrize("fault", ["503", "429", "timeout"])
def test_transient_error_is_not_local_only(kproject, fake_trello, virtual_time, fault):
    setup_board(kproject, fake_trello)
    fake_trello.timeout_delay = 0.6
    fake_trello.inject("GET", rf"^/1/boards/{kproject.cfg.board_id}$", fault, times=10)
    assert_transient(kproject)
    assert not any(path.endswith("/cards/closed") for _, path in fake_trello.requests)
    fake_trello.faults.clear()
    fake_trello.inject("GET", r"/cards/closed$", fault, times=10)
    assert_transient(kproject)
    assert any(path.endswith("/cards/closed") for _, path in fake_trello.requests)
    only_gets(fake_trello)


def test_full_page_of_archived_cards_refuses(kproject, fake_trello, monkeypatch):
    setup_board(kproject, fake_trello)
    lst = fake_trello.add_list(kproject.cfg.board_id, "Archive")
    for i in range(3):
        fake_trello.add_card(lst["id"], f"a{i}")["closed"] = True
    original = TrelloClient.closed_cards
    monkeypatch.setattr(TrelloClient, "closed_cards", lambda self, board_id, limit=1000: original(self, board_id, limit=3))
    with pytest.raises(KankanError) as err:
        plan_of(kproject)
    assert err.value.status == Status.NEEDS_ACTION
    assert err.value.message == trello_messages.TOO_MANY_ARCHIVED_CARDS.format(limit=3)
    only_gets(fake_trello)


@pytest.mark.parametrize("fault", ["404", "500"])
def test_failed_archived_read_is_not_local_only(kproject, fake_trello, virtual_time, fault):
    """A 404 after the board was read is not an unreadable board: nothing may fall back to the local state only."""
    setup_board(kproject, fake_trello)
    fake_trello.inject("GET", r"/cards/closed$", fault, times=10)
    assert_transient(kproject)


# --- Strict reads -------------------------------------------------------------------------------------------

def test_board_plan_empty_desc_is_absent_block(kproject, fake_trello):
    setup_board(kproject, fake_trello)
    set_desc(kproject, fake_trello, "")
    plan, reason = plan_of(kproject)
    assert reason is None and plan.has_block is False


@pytest.mark.parametrize("change", [{"desc": None}, {"desc": 3}, {"name": None}, {"name": ""}, {"name": 7},
                                    {"name": "   "}, {"name": "\t\n"}])
def test_board_read_incomplete(kproject, fake_trello, monkeypatch, change):
    """A board read without a string description or a usable name is no evidence of ownership."""
    setup_board(kproject, fake_trello)
    secret_name(kproject, fake_trello)

    def edit(method, path, params, payload):
        if is_board_read(path, params):
            for key, value in change.items():
                if value is None:
                    payload.pop(key, None)
                else:
                    payload[key] = value
    edit_route(fake_trello, monkeypatch, edit)
    err = assert_needs_action(kproject, messages.DESTROY_BOARD_INCOMPLETE)
    assert SECRET_NAME not in str(err)


@pytest.mark.parametrize("desc", [
    write_registry_block("test board", {"registry-id": "someone-else"}), "test board",
    f"test board\n\n{REGISTRY_START}\n"])
def test_nested_read_disagrees_on_ownership(kproject, fake_trello, monkeypatch, desc):
    setup_board(kproject, fake_trello)

    def edit(method, path, params, payload):
        if is_nested_read(path, params):
            payload["desc"] = desc
    edit_route(fake_trello, monkeypatch, edit)
    assert_needs_action(kproject, messages.DESTROY_BOARD_CHANGED)


def drop_cards(params, payload):
    payload.pop("cards")


def drop_id_labels(params, payload):
    payload["cards"][0].pop("idLabels")


def drop_id_list(params, payload):
    payload["cards"][0]["idList"] = None


def drop_desc(params, payload):
    payload.pop("desc")


def drop_labels(params, payload):
    payload.pop("labels")


def drop_lists(params, payload):
    payload.pop("lists")


def drop_list_closed(params, payload):
    payload["lists"][0].pop("closed")


def drop_label_name(params, payload):
    payload["labels"][0].pop("name")


@pytest.mark.parametrize("drop", [drop_cards, drop_id_labels, drop_id_list, drop_desc, drop_labels, drop_lists,
                                  drop_list_closed, drop_label_name])
def test_nested_read_incomplete(kproject, fake_trello, monkeypatch, drop):
    """An open card in ``Ideas`` keeps its Resume label only if the read shows it: a missing field stops."""
    ids = setup_board(kproject, fake_trello)
    label = fake_trello.add_label(kproject.cfg.board_id, "Resume 2026-11-21 09:00")["id"]
    card = fake_trello.add_card(ids["Ideas"], "idea")["id"]
    fake_trello.user_label(card, label)

    def edit(method, path, params, payload):
        if is_nested_read(path, params):
            drop(params, payload)
    edit_route(fake_trello, monkeypatch, edit)
    assert_needs_action(kproject, messages.DESTROY_BOARD_INCOMPLETE)


def test_card_moved_and_archived_between_reads(kproject, fake_trello, monkeypatch):
    """Open in ``Analysis`` for the nested read, archived in ``Ideas`` for the archived read: no side wins."""
    ids = setup_board(kproject, fake_trello)
    label = fake_trello.add_label(kproject.cfg.board_id, "Resume 2026-11-21 09:00")["id"]
    card = fake_trello.add_card(ids["Analysis"], "moving")["id"]
    original = fake_trello.route

    def route(method, path, params):
        if path.endswith("/cards/closed"):
            row = fake_trello.state["cards"][card]
            row.update(idList=ids["Ideas"], closed=True, idLabels=[label])
        return original(method, path, params)
    monkeypatch.setattr(fake_trello, "route", route)
    assert_needs_action(kproject, messages.DESTROY_BOARD_CHANGED)


def test_card_labels_differ_between_reads(kproject, fake_trello, monkeypatch):
    ids = setup_board(kproject, fake_trello)
    label = fake_trello.add_label(kproject.cfg.board_id, "Resume 2026-11-21 09:00")["id"]
    card = fake_trello.add_card(ids["Ideas"], "idea")["id"]
    fake_trello.user_archive(card)

    def edit(method, path, params, payload):
        if is_nested_read(path, params):  # the same card, open and without the label
            payload["cards"].append({"id": card, "idList": ids["Ideas"], "idLabels": []})
        if path.endswith("/cards/closed"):
            payload[0]["idLabels"] = [label]
    edit_route(fake_trello, monkeypatch, edit)
    assert_needs_action(kproject, messages.DESTROY_BOARD_CHANGED)


@pytest.mark.parametrize("err, expected", [
    (KankanError(Status.CONFIG_ERROR, "Trello refused the credentials (401) on GET /1/boards/x"), "401"),
    (KankanError(Status.CONFIG_ERROR, "Trello refused the credentials (403) on GET /1/boards/x"), "403"),
    (KankanError(Status.CONFIG_ERROR, "Trello refused the credentials (400) on GET /1/boards/x"), None),
    (KankanError(Status.CONFIG_ERROR, "something else"), None),
    (KankanError(Status.CONFIG_ERROR, "x", {"status": 401}), "401"),
    (KankanError(Status.CONFIG_ERROR, "x (401)", {"status": 500}), None),
    (KankanError(Status.TRELLO_ERROR, "x", {"status": 404}), "404"),
    (KankanError(Status.TRELLO_ERROR, "x (401)", {"status": 400}), None),
    (KankanError(Status.NEEDS_ACTION, "Too many lists in board", {"status": 403, "reason": "BOARD_TOO_MANY_LISTS"}), None),
    (KankanError(Status.NETWORK_ERROR, "x"), None),
])
def test_unreadable_status(err, expected):
    assert destroy._unreadable_status(err) == expected


def duplicate_label_rows(fake, monkeypatch, label_id, names):
    """The nested read lists ``label_id`` once per name, in order."""
    def edit(method, path, params, payload):
        if is_nested_read(path, params):
            payload["labels"] = [row for row in payload["labels"] if row["id"] != label_id]
            payload["labels"] += [{"id": label_id, "name": name, "color": None} for name in names]
    edit_route(fake, monkeypatch, edit)


def test_label_rows_same_id_different_names(kproject, fake_trello, monkeypatch):
    setup_board(kproject, fake_trello)
    label = fake_trello.add_label(kproject.cfg.board_id, "Roadmap")["id"]
    duplicate_label_rows(fake_trello, monkeypatch, label, ["Resume 2026-11-20 10:00", "Roadmap"])
    assert_needs_action(kproject, messages.DESTROY_BOARD_INCOMPLETE)


def test_label_rows_identical_duplicates_collapse(kproject, fake_trello, monkeypatch):
    setup_board(kproject, fake_trello)
    label = fake_trello.add_label(kproject.cfg.board_id, "Resume 2026-11-20 10:00")["id"]
    duplicate_label_rows(fake_trello, monkeypatch, label, ["Resume 2026-11-20 10:00"] * 2)
    plan, _ = plan_of(kproject)
    assert plan.labels == [label]


def test_list_rows_same_id_different_state(kproject, fake_trello, monkeypatch):
    ids = setup_board(kproject, fake_trello)
    review = ids["Review"]

    def edit(method, path, params, payload):
        if is_nested_read(path, params):
            payload["lists"].append({"id": review, "name": "Review", "closed": True, "pos": 1})
    edit_route(fake_trello, monkeypatch, edit)
    assert_needs_action(kproject, messages.DESTROY_BOARD_INCOMPLETE)
