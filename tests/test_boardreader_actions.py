"""The v0.2 additions through the board reader (workflow technical §2): the check-state and list-move action reads are
always live and never stored; kankan's writes to checklists mark the units a cached read could show them through."""
import pytest

from kankan.boardreader import LIVE, BoardReader, max_age
from kankan.trello import TrelloClient
from tests.fakes.fake_trello import KEY, TOKEN


@pytest.fixture
def env(fake_trello, tmp_path, monkeypatch):
    monkeypatch.delenv("KANKAN_TEST_NO_CACHE", raising=False)  # the cache is what these tests are about
    fake = fake_trello
    board = fake.add_board()
    backlog = fake.add_list(board["id"], "Backlog")
    done = fake.add_list(board["id"], "Done")
    card = fake.add_card(backlog["id"], "c")
    client = TrelloClient(KEY, TOKEN, base_url=fake.url, timeout=2)
    reader = BoardReader(tmp_path / "kankan", client, board["id"])
    client.on_write = reader.on_write
    return fake, client, reader, board, backlog, done, card


def action_reads(fake):
    return sum(1 for method, path in fake.requests if method == "GET" and path.endswith("/actions"))


def stored(reader):
    return sorted(str(p) for p in reader.state_dir.rglob("*") if p.is_file())


def test_check_item_actions_and_list_move_actions_are_live_and_unstored(env):
    fake, client, reader, _, _, done, card = env
    checklist = client.create_checklist(card["id"], "kankan")
    item = client.create_check_item(checklist.id, "Merge into main", False, 1, card_id=card["id"])
    fake.user_tick_check_item(card["id"], item.id)
    fake.user_move(card["id"], done["id"])
    before = stored(reader)
    marks = (reader.state_dir / "board-marks.json").read_bytes()
    reads = action_reads(fake)
    for _ in range(2):  # a second call is a second request: nothing is served from a cache
        ticks = reader.check_item_actions(card["id"])
        moves = reader.list_move_actions(card["id"])
    assert action_reads(fake) == reads + 4
    assert [(a.member_id, a.data["checkItem"]["state"]) for a in ticks] == [(fake.owner["id"], "complete")]
    assert [(a.member_id, a.data["listAfter"]["id"]) for a in moves] == [(fake.owner["id"], done["id"])]
    assert len(reader.check_item_actions(card["id"], limit=1)) == 1
    assert stored(reader) == before and (reader.state_dir / "board-marks.json").read_bytes() == marks


def test_check_item_history_is_live_and_unstored(env):
    fake, client, reader, _, _, _, card = env
    checklist = client.create_checklist(card["id"], "kankan")
    item = client.create_check_item(checklist.id, "Merge into main", False, 1, card_id=card["id"])
    fake.user_tick_check_item(card["id"], item.id)
    before = stored(reader)
    reads = action_reads(fake)
    for _ in range(2):
        history = reader.check_item_history(card["id"], "2000-01-01T00:00:00Z")
    assert action_reads(fake) == reads + 2
    assert [(a.member_id, a.data["checklist"]["id"]) for a in history] == [(fake.owner["id"], checklist.id)]
    assert stored(reader) == before


def card_items(card):
    return [(item.name, item.state) for checklist in card.checklists for item in checklist.items]


def test_write_marks_checklist_units(env):
    """A cached read is never served after a write to a checklist: through the card unit and through the board's."""
    fake, client, reader, _, _, _, card = env
    checklist = client.create_checklist(card["id"], "Workflow")
    item = client.create_check_item(checklist.id, "skip review phase", True, 1, card_id=card["id"])
    assert card_items(reader.card(card["id"], LIVE)) == [("skip review phase", "complete")]
    reader.snapshot(LIVE)
    gets = sum(1 for method, path in fake.requests if method == "GET")
    assert card_items(reader.card(card["id"], max_age(60))) == [("skip review phase", "complete")]
    assert reader.snapshot(max_age(60)).cards[card["id"]].checklists
    assert sum(1 for method, path in fake.requests if method == "GET") == gets  # served from the cache

    client.set_check_item(card["id"], item.id, False)
    assert card_items(reader.card(card["id"], max_age(60))) == [("skip review phase", "incomplete")]
    assert card_items(reader.snapshot(max_age(60)).cards[card["id"]]) == [("skip review phase", "incomplete")]

    client.set_check_item(card["id"], item.id, True)
    assert card_items(reader.card(card["id"], max_age(60))) == [("skip review phase", "complete")]

    client.delete_check_item(checklist.id, item.id, card_id=card["id"])
    assert card_items(reader.card(card["id"], max_age(60))) == []
    assert card_items(reader.snapshot(max_age(60)).cards[card["id"]]) == []


def test_a_check_item_deleted_without_its_card_marks_the_board_view(env):
    fake, client, reader, _, _, _, card = env
    checklist = client.create_checklist(card["id"], "Workflow")
    item = client.create_check_item(checklist.id, "skip review phase", True, 1, card_id=card["id"])
    assert card_items(reader.snapshot(LIVE).cards[card["id"]]) == [("skip review phase", "complete")]
    client.delete_check_item(checklist.id, item.id)
    assert card_items(reader.snapshot(max_age(60)).cards[card["id"]]) == []


def test_attachment_deletion_marks_the_card(env):
    fake, client, reader, _, _, _, card = env
    attachment = client.upload_attachment(card["id"], "plan.md", b"plan")
    assert len(reader.card(card["id"], LIVE).attachments) == 1
    client.delete_attachment(card["id"], attachment.id)
    assert reader.card(card["id"], max_age(60)).attachments == []


def test_board_user_activity_is_live_and_unstored(env):
    fake, _, reader, _, _, done, card = env
    fake.user_comment(card["id"], "hello")
    fake.user_move(card["id"], done["id"])
    before = stored(reader)
    reads = action_reads(fake)
    first = reader.board_user_activity(None)
    second = reader.board_user_activity(None)
    assert action_reads(fake) == reads + 2
    assert not first.refused and first.actions == second.actions
    assert {a.type for a in first.actions} >= {"createCard", "commentCard", "updateCard"}
    assert stored(reader) == before
