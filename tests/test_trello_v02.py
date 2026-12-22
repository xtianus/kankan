"""The Trello client capabilities the v0.2 workflow adds (workflow technical §2, §7.4): unticking, deleting
checklists and attachments, uploads recognized after an ambiguous failure, list repositioning, label rename and the
check-state and list-move action reads. All additive: the v1 methods keep their behaviour."""
from datetime import datetime, timedelta, timezone

import pytest

from kankan import clock
from kankan.errors import KankanError, Status
from kankan.trello import Action, TrelloClient
from tests.fakes.fake_trello import KEY, TOKEN, FakeTrello


@pytest.fixture
def virtual_time(monkeypatch):
    """Sleeps advance a virtual offset instead of blocking; monotonic includes it."""
    import time
    offset = [0.0]
    monkeypatch.setattr(clock, "sleep", lambda s: offset.__setitem__(0, offset[0] + s))
    monkeypatch.setattr(clock, "monotonic", lambda: time.monotonic() + offset[0])
    return offset


@pytest.fixture
def fake():
    with FakeTrello() as server:
        yield server


@pytest.fixture
def board(fake):
    board = fake.add_board("b")
    backlog = fake.add_list(board["id"], "Backlog")
    done = fake.add_list(board["id"], "Done")
    card = fake.add_card(backlog["id"], "First")
    return board, backlog, done, card


def client(fake, **kwargs):
    kwargs.setdefault("timeout", 0.25)
    return TrelloClient(KEY, TOKEN, base_url=fake.url, **kwargs)


def posts(fake, suffix):
    return sum(1 for method, path in fake.requests if method == "POST" and path.endswith(suffix))


def checklist_with_item(fake, card, checked=True):
    trello = client(fake)
    checklist = trello.create_checklist(card["id"], "Workflow")
    item = trello.create_check_item(checklist.id, "skip review phase", checked, 1)
    return trello, checklist, item


def item_state(fake, checklist_id, item_id):
    return next(i["state"] for i in fake.state["checklists"][checklist_id]["checkItems"] if i["id"] == item_id)


def parse(date):
    return datetime.fromisoformat(date.replace("Z", "+00:00"))


def test_create_checklist_sends_position_only_when_given(fake, board):
    card_id = board[3]["id"]
    trello = client(fake)
    workflow = trello.create_checklist(card_id, "Workflow")
    commands = trello.create_checklist(card_id, "User Commands", pos=workflow.pos / 2)

    path = f"/1/cards/{card_id}/checklists"
    assert [params for method, route, params in fake.request_params if (method, route) == ("POST", path)] == [
        {"name": "Workflow"}, {"name": "User Commands", "pos": workflow.pos / 2}]
    saved = trello.card(card_id)
    assert [c.id for c in sorted(saved.checklists, key=lambda checklist: checklist.pos)] == [
        commands.id, workflow.id]


def test_create_positioned_checklist_recovers_after_lost_response(fake, board, virtual_time):
    card_id = board[3]["id"]
    trello = client(fake)
    workflow = trello.create_checklist(card_id, "Workflow")
    fake.inject("POST", r"/checklists$", "late_success")
    before = len(fake.requests)

    commands = trello.create_checklist(card_id, "User Commands", pos=workflow.pos / 2)

    assert commands.pos == workflow.pos / 2
    assert fake.requests[before:] == [("POST", f"/1/cards/{card_id}/checklists"), ("GET", f"/1/cards/{card_id}")]


# ---------------------------------------------------------------- check items
def test_untick_sends_state_incomplete(fake, board):
    card = board[3]
    trello, checklist, item = checklist_with_item(fake, card, checked=True)
    assert item_state(fake, checklist.id, item.id) == "complete"
    trello.set_check_item(card["id"], item.id, False)
    assert ("PUT", f"/1/cards/{card['id']}/checkItem/{item.id}") in fake.requests
    assert item_state(fake, checklist.id, item.id) == "incomplete"
    trello.set_check_item(card["id"], item.id, True)
    assert item_state(fake, checklist.id, item.id) == "complete"


def test_tick_check_item_of_v1_still_ticks(fake, board):
    card = board[3]
    trello, checklist, item = checklist_with_item(fake, card, checked=False)
    trello.tick_check_item(card["id"], item.id)
    assert item_state(fake, checklist.id, item.id) == "complete"


def test_fake_refuses_an_unknown_check_item_state(fake, board):
    card = board[3]
    trello, _, item = checklist_with_item(fake, card)
    with pytest.raises(KankanError) as err:
        trello._ok("PUT", f"/1/cards/{card['id']}/checkItem/{item.id}", body={"state": "done"})
    assert err.value.data["status"] == 400


def test_create_check_item_twice_creates_one(fake, board, virtual_time):
    """The response of the first request is lost after the item was created: the retry finds the item by its name
    instead of creating a second one (``_write_once``)."""
    card = board[3]
    trello = client(fake)
    checklist = trello.create_checklist(card["id"], "Workflow")
    fake.inject("POST", r"/checkItems$", "late_success")
    item = trello.create_check_item(checklist.id, "skip review phase", False, 1)
    assert [i["name"] for i in fake.state["checklists"][checklist.id]["checkItems"]] == ["skip review phase"]
    assert item.name == "skip review phase" and posts(fake, "/checkItems") == 1


def test_create_check_item_without_pos_goes_last(fake, board):
    card = board[3]
    trello = client(fake)
    checklist = trello.create_checklist(card["id"], "Workflow")
    first = trello.create_check_item(checklist.id, "one", False)
    second = trello.create_check_item(checklist.id, "two", False, card_id=card["id"])
    assert 0 < first.pos < second.pos
    assert [i.name for i in trello.card(card["id"]).checklists[0].items] == ["one", "two"]


# ---------------------------------------------------------------- deletions
def test_delete_checklist_removes_it_and_a_missing_one_is_success(fake, board):
    card = board[3]
    trello, checklist, _ = checklist_with_item(fake, card)
    other = trello.create_checklist(card["id"], "User Commands")
    trello.delete_checklist(checklist.id, card_id=card["id"])
    assert [c.name for c in trello.card(card["id"]).checklists] == ["User Commands"]
    trello.delete_checklist(checklist.id)  # already gone: success
    assert other.id in fake.state["checklists"]


def test_delete_attachment_removes_it_and_a_missing_one_is_success(fake, board):
    card = board[3]
    trello = client(fake)
    keep = trello.upload_attachment(card["id"], "keep.md", b"keep")
    drop = trello.upload_attachment(card["id"], "drop.md", b"drop")
    trello.delete_attachment(card["id"], drop.id)
    assert [a.id for a in trello.attachments(card["id"])] == [keep.id]
    trello.delete_attachment(card["id"], drop.id)  # already gone: success


def test_delete_checklist_and_attachment_mark_units(fake, board):
    _, _, _, card = board
    trello, checklist, _ = checklist_with_item(fake, card)
    attachment = trello.upload_attachment(card["id"], "a.md", b"a")
    other = trello.create_checklist(card["id"], "Other")
    effects = []
    trello.on_write = effects.append
    trello.delete_attachment(card["id"], attachment.id)
    trello.delete_checklist(checklist.id, card_id=card["id"])
    assert [(e.kind, e.card_id) for e in effects] == [("card", card["id"])] * 2
    del effects[:]
    trello.delete_checklist(other.id)  # the card is not known: the board unit is marked
    assert [(e.kind, e.card_id) for e in effects] == [("board", None)]


def test_set_check_item_marks_its_card(fake, board):
    card = board[3]
    trello, _, item = checklist_with_item(fake, card)
    effects = []
    trello.on_write = effects.append
    trello.set_check_item(card["id"], item.id, False)
    assert [(e.kind, e.card_id) for e in effects] == [("card", card["id"])]


# ---------------------------------------------------------------- uploads recognized after an ambiguous failure (T§7.4)
def test_upload_without_op_started_is_a_single_attempt(fake, board, virtual_time):
    card = board[3]
    fake.inject("POST", r"/attachments$", "timeout", times=1)
    with pytest.raises(KankanError) as err:
        client(fake).upload_attachment(card["id"], "plan.md", b"plan")
    assert err.value.status == Status.NETWORK_ERROR
    assert posts(fake, "/attachments") == 1 and fake.state["cards"][card["id"]]["attachments"] == []


def test_upload_mime_type_defaults_to_markdown(fake, board):
    card = board[3]
    upload = client(fake).upload_attachment(card["id"], "plan.md", b"# plan\n")
    assert upload.is_upload and upload.mime_type == "text/markdown" and upload.bytes == 7


@pytest.mark.parametrize("fault,expected_posts", [("late_success", 1), ("timeout", 2)])
def test_upload_after_timeout_finds_kankans_uploaded_attachment_ignoring_user_uploads(fake, board, virtual_time, fault,
                                                                                    expected_posts):
    """``late_success``: the upload was applied and its response lost, so the retry finds it and uploads once;
    ``timeout``: it never reached Trello, so the retry uploads. Either way exactly one attachment of kankan's account
    is added after ``op_started``: an older upload of kankan with the same name and size and a person's upload of the
    same name and size (added after ``op_started``) are never taken for it."""
    card = board[3]
    content = b"the analysis file\n"
    older = fake.upload(card["id"], "plan.md", content, "text/markdown", member_id=fake.me["id"])
    op_started = parse(older["date"]) + timedelta(milliseconds=1)
    person = fake.upload(card["id"], "plan.md", content, "text/markdown")  # the human owner's
    fake.inject("POST", r"/attachments$", fault, times=1)
    result = client(fake).upload_attachment(card["id"], "plan.md", content, "text/markdown", op_started=op_started,
                                            member_id=fake.me["id"])
    assert posts(fake, "/attachments") == expected_posts
    assert result.id not in (older["id"], person["id"]) and result.member_id == fake.me["id"]
    mine_after = [a for a in fake.state["cards"][card["id"]]["attachments"]
                  if a["idMember"] == fake.me["id"] and parse(a["date"]) >= op_started]
    assert [a["id"] for a in mine_after] == [result.id]
    assert len(fake.state["cards"][card["id"]]["attachments"]) == 3


def test_upload_after_timeout_ignores_an_attachment_of_another_size_or_name(fake, board, virtual_time):
    card = board[3]
    op_started = datetime.now(timezone.utc)
    fake.upload(card["id"], "plan.md", b"another size", "text/markdown", member_id=fake.me["id"])
    fake.upload(card["id"], "other.md", b"the file", "text/markdown", member_id=fake.me["id"])
    fake.add_attachment(card["id"], "https://example.com/plan.md", "plan.md", member_id=fake.me["id"])
    fake.inject("POST", r"/attachments$", "timeout", times=1)  # never applied: nothing on the card is its upload
    result = client(fake).upload_attachment(card["id"], "plan.md", b"the file", op_started=op_started,
                                            member_id=fake.me["id"])
    assert result.bytes == 8 and result.file_name == "plan.md" and result.is_upload
    assert posts(fake, "/attachments") == 2 and len(fake.state["cards"][card["id"]]["attachments"]) == 4


def test_upload_with_op_started_gives_up_like_the_single_attempt_when_it_never_succeeds(fake, board, virtual_time):
    card = board[3]
    fake.inject("POST", r"/attachments$", "timeout", times=100)
    with pytest.raises(KankanError) as err:
        client(fake).upload_attachment(card["id"], "plan.md", b"plan", op_started=datetime.now(timezone.utc),
                                       member_id=fake.me["id"])
    assert err.value.status == Status.NETWORK_ERROR


# ---------------------------------------------------------------- lists and labels (migrate)
def test_set_list_pos_and_rename_label(fake, board):
    b, backlog, done, _ = board
    label = fake.add_label(b["id"], "old name")
    trello = client(fake)
    effects = []
    trello.on_write = effects.append
    trello.set_list_pos(done["id"], 512.5)
    trello.rename_label(label["id"], "new name")
    assert trello.list_info(done["id"]).pos == 512.5
    assert fake.state["labels"][label["id"]]["name"] == "new name" and fake.state["labels"][label["id"]]["color"] == "red"
    assert [e.kind for e in effects] == ["board", "board"]
    assert ("PUT", f"/1/lists/{done['id']}/pos") in fake.requests and ("PUT", f"/1/labels/{label['id']}") in fake.requests


def test_rename_a_missing_label_is_an_error(fake, board):
    with pytest.raises(KankanError) as err:
        client(fake).rename_label("0" * 24, "x")
    assert err.value.status == Status.TRELLO_ERROR


# ---------------------------------------------------------------- action reads
def test_check_item_actions_newest_first_with_the_member_and_the_item(fake, board):
    card = board[3]
    trello, checklist, item = checklist_with_item(fake, card, checked=False)
    other = trello.create_check_item(checklist.id, "skip all tests", False, 2)
    assert trello.check_item_actions(card["id"]) == []
    fake.user_tick_check_item(card["id"], item.id)
    trello.set_check_item(card["id"], item.id, False)  # kankan unticks after handling
    fake.user_tick_check_item(card["id"], other.id)
    actions = trello.check_item_actions(card["id"])
    assert all(isinstance(a, Action) and a.type == "updateCheckItemStateOnCard" for a in actions)
    assert [(a.member_id, a.data["checkItem"]["id"], a.data["checkItem"]["state"]) for a in actions] == [
        (fake.owner["id"], other.id, "complete"), (fake.me["id"], item.id, "incomplete"),
        (fake.owner["id"], item.id, "complete")]
    assert [a.date for a in actions] == sorted((a.date for a in actions), reverse=True)
    assert len({a.id for a in actions}) == 3 and all(a.id for a in actions)
    assert [a.id for a in trello.check_item_actions(card["id"], limit=1)] == [actions[0].id]


def ticks_at(fake, card, trello, item, dates):
    """One owner tick or untick per date of ``dates`` (oldest first), with those action dates; returns their IDs."""
    for index in range(len(dates)):
        fake.user_tick_check_item(card["id"], item.id, index % 2 == 0)
    rows = fake.state["card_actions"][card["id"]]
    for row, date in zip(rows, dates):
        row["date"] = date
    return [row["id"] for row in rows]


def at(millisecond):
    return f"2026-12-01T10:00:00.{millisecond:03d}Z"


def history_requests(fake, card):
    return [path for method, path in fake.requests if method == "GET" and path == f"/1/cards/{card['id']}/actions"]


def test_check_item_history_includes_since_and_only_later_actions(fake, board):
    card = board[3]
    trello, _, item = checklist_with_item(fake, card, checked=False)
    ids = ticks_at(fake, card, trello, item, [at(1), at(2), at(3)])
    for since in (at(2), "2026-12-01T11:00:00.002+01:00"):
        actions = trello.check_item_history(card["id"], since)
        assert [a.id for a in actions] == [ids[2], ids[1]]
    assert all(a.type == "updateCheckItemStateOnCard" and a.member_id == fake.owner["id"] for a in actions)
    assert trello.check_item_history(card["id"], at(4)) == []


def test_check_item_history_pages_over_equal_dates_and_drops_repeats(fake, board):
    card = board[3]
    trello, _, item = checklist_with_item(fake, card, checked=False)
    # newest first, the two actions of at(2) fall on both sides of the first page of three
    ids = ticks_at(fake, card, trello, item, [at(1), at(2), at(2), at(3), at(4)])
    actions = trello.check_item_history(card["id"], at(1), page=3)
    assert [a.id for a in actions] == ids[::-1]
    assert len(history_requests(fake, card)) == 3


def test_check_item_history_full_page_without_progress_is_an_error(fake, board):
    card = board[3]
    trello, _, item = checklist_with_item(fake, card, checked=False)
    ticks_at(fake, card, trello, item, [at(1), at(1), at(1)])
    with pytest.raises(KankanError) as err:
        trello.check_item_history(card["id"], at(1), page=2)
    assert err.value.status == Status.TRELLO_ERROR


@pytest.mark.parametrize("damage", [{"id": ""}, {"date": ""}, {"date": "yesterday"}, {"idMemberCreator": ""},
                                    {"type": ""}])
def test_check_item_history_malformed_action_is_an_error(fake, board, monkeypatch, damage):
    trello = client(fake)
    row = {"id": "a1", "type": "updateCheckItemStateOnCard", "date": at(1), "idMemberCreator": "m1", "data": {}}
    monkeypatch.setattr(trello, "_ok", lambda *args, **kwargs: [{**row, **damage}])
    with pytest.raises(KankanError) as err:
        trello.check_item_history(board[3]["id"], at(1))
    assert err.value.status == Status.TRELLO_ERROR


def test_check_item_history_answer_that_is_no_list_is_an_error(fake, board, monkeypatch):
    trello = client(fake)
    monkeypatch.setattr(trello, "_ok", lambda *args, **kwargs: {})
    with pytest.raises(KankanError) as err:
        trello.check_item_history(board[3]["id"], at(1))
    assert err.value.status == Status.TRELLO_ERROR


def test_check_item_actions_request_is_unchanged(fake, board, monkeypatch):
    trello = client(fake)
    asked = []
    monkeypatch.setattr(trello, "_ok", lambda *args, **kwargs: asked.append(args) or [])
    trello.check_item_actions(board[3]["id"])
    assert asked == [("GET", f"/1/cards/{board[3]['id']}/actions",
                      {"filter": "updateCheckItemStateOnCard", "limit": "50",
                       "fields": "type,idMemberCreator,date,data"})]


def test_board_activity_has_comments_and_ticks_newest_first_with_the_response_date(fake, board):
    card = board[3]
    trello, _, item = checklist_with_item(fake, card, checked=False)
    first = fake.user_comment(card["id"], "hello")
    fake.user_tick_check_item(card["id"], item.id)
    read = trello.read_board_activity(card["idBoard"], None)
    assert not read.refused and read.response_date is not None
    assert [a.type for a in read.actions] == ["updateCheckItemStateOnCard", "commentCard"]
    assert [a.date for a in read.actions] == sorted((a.date for a in read.actions), reverse=True)
    assert all(a.member_id == fake.owner["id"] and a.data["card"]["id"] == card["id"] for a in read.actions)
    assert read.actions[1].id == first["id"] and read.actions[0].data["checkItem"]["id"] == item.id


def test_board_activity_since_is_exclusive_and_limit_applies(fake, board):
    card = board[3]
    trello = client(fake)
    comments = [fake.user_comment(card["id"], f"m{i}") for i in range(3)]
    read = trello.read_board_activity(card["idBoard"], comments[0]["date"])
    assert [a.id for a in read.actions] == [comments[2]["id"], comments[1]["id"]]
    assert [a.id for a in trello.read_board_activity(card["idBoard"], None, limit=1).actions] == [comments[2]["id"]]


def test_board_activity_400_is_a_refusal_not_an_error(fake, board):
    fake.refuse_board_activity = True
    read = client(fake).read_board_activity(board[3]["idBoard"], None)
    assert read.refused and read.actions == []


def test_a_position_change_or_a_comment_is_no_check_item_action(fake, board):
    card = board[3]
    trello, _, item = checklist_with_item(fake, card, checked=False)
    trello.move_check_item(card["id"], item.id, 5)
    fake.user_comment(card["id"], "a comment")
    assert trello.check_item_actions(card["id"]) == []


def test_list_move_actions_name_the_mover_and_the_lists(fake, board):
    _, backlog, done, card = board
    trello = client(fake)
    assert trello.list_move_actions(card["id"]) == []
    fake.user_move(card["id"], done["id"])
    trello.move_card(card["id"], backlog["id"])
    fake.user_comment(card["id"], "a comment")
    actions = trello.list_move_actions(card["id"])
    assert [(a.type, a.member_id, a.data["listBefore"]["id"], a.data["listAfter"]["id"]) for a in actions] == [
        ("updateCard", fake.me["id"], done["id"], backlog["id"]),
        ("updateCard", fake.owner["id"], backlog["id"], done["id"])]
    assert actions[0].date > actions[1].date and actions[0].id != actions[1].id


def test_a_move_to_the_same_list_is_no_list_move(fake, board):
    _, backlog, _, card = board
    fake.user_move(card["id"], backlog["id"])
    assert client(fake).list_move_actions(card["id"]) == []
