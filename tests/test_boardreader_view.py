"""The board view and the card, list and settings reads of the board reader (board reader technical §28.2–§28.4)."""
import json
import time

import pytest

from kankan import boardreader
from kankan.boardreader import BOARD_MEMBERSHIPS, BOARD_PLUGIN_DATA, LIVE, BoardReader, max_age
from kankan.trello import TrelloClient
from tests.fakes.fake_trello import KEY, TOKEN


@pytest.fixture
def env(fake_trello, tmp_path, monkeypatch):
    monkeypatch.delenv("KANKAN_TEST_NO_CACHE", raising=False)
    fake = fake_trello
    board = fake.add_board()
    backlog = fake.add_list(board["id"], "Backlog")
    done = fake.add_list(board["id"], "Done")
    cards = [fake.add_card(backlog["id"], f"c{i}") for i in range(6)]
    client = TrelloClient(KEY, TOKEN, base_url=fake.url, timeout=2)
    reader = BoardReader(tmp_path / "kankan", client, board["id"])
    client.on_write = reader.on_write
    return fake, client, reader, board, backlog, done, cards


def board_reads(fake):
    return sum(1 for method, path in fake.requests if method == "GET" and path.startswith("/1/boards/")
               and path.count("/") == 3)


def card_reads(fake):
    return sum(1 for method, path in fake.requests if method == "GET" and path.startswith("/1/cards/")
               and path.count("/") == 3)


def test_view_served_from_cache(env):
    fake, _, reader, *_ = env
    reader.snapshot(max_age(60))
    reader.snapshot(max_age(60))
    assert board_reads(fake) == 1


def test_view_merges_fresher_card_unit(env):
    fake, _, reader, _, _, done, cards = env
    reader.snapshot(max_age(60))
    fake.user_move(cards[0]["id"], done["id"])
    reader.card(cards[0]["id"], LIVE)
    assert reader.snapshot(max_age(60)).cards[cards[0]["id"]].list_id == done["id"] and board_reads(fake) == 1


@pytest.mark.parametrize("moved", [1, 2])
def test_view_after_moves_reads_the_board_once(env, moved):
    """board-reads F§4 test 4: after kankan moves cards of a fresh view, the next view costs one board request,
    whether one card or two moved, and no card read."""
    fake, client, reader, _, _, done, cards = env
    reader.snapshot(max_age(60))
    for card in cards[:moved]:
        client.move_card(card["id"], done["id"])
    before, card_before = fake.request_count, card_reads(fake)
    snap = reader.snapshot(max_age(60))
    assert all(snap.cards[c["id"]].list_id == done["id"] for c in cards[:moved])
    assert fake.request_count - before == 1 and board_reads(fake) == 2 and card_reads(fake) == card_before


def test_view_four_moved_cards_one_board_read(env):
    fake, client, reader, _, _, done, cards = env
    reader.snapshot(max_age(60))
    for card in cards[:4]:
        client.move_card(card["id"], done["id"])
    snap = reader.snapshot(max_age(60))
    assert all(snap.cards[c["id"]].list_id == done["id"] for c in cards[:4]) and board_reads(fake) == 2


def test_view_response_date_oldest_part(env):
    fake, _, reader, _, _, _, cards = env
    first = reader.snapshot(max_age(60))
    time.sleep(1.1)
    reader.card(cards[0]["id"], LIVE)
    assert reader.snapshot(max_age(60)).response_date == first.response_date


@pytest.mark.parametrize("how", ["archive", "delete"])
def test_view_fresher_closed_or_deleted_card_removed(env, how):
    fake, _, reader, _, _, _, cards = env
    reader.snapshot(max_age(60))
    (fake.user_archive if how == "archive" else fake.user_delete)(cards[0]["id"])
    reader.card(cards[0]["id"], LIVE)
    assert cards[0]["id"] not in reader.snapshot(max_age(60)).cards


def test_view_card_moved_to_other_board_removed(env):
    fake, _, reader, _, _, _, cards = env
    reader.snapshot(max_age(60))
    other = fake.add_board("other")
    other_list = fake.add_list(other["id"], "X")
    fake.state["cards"][cards[0]["id"]].update(idBoard=other["id"], idList=other_list["id"])
    reader.card(cards[0]["id"], LIVE)
    assert cards[0]["id"] not in reader.snapshot(max_age(60)).cards


def test_view_never_adds_unlisted_card(env):
    fake, _, reader, _, backlog, _, _ = env
    reader.snapshot(max_age(60))
    new = fake.add_card(backlog["id"], "new")
    reader.card(new["id"], LIVE)
    assert new["id"] not in reader.snapshot(max_age(60)).cards


def test_card_none_when_deleted_closed_when_archived(env):
    fake, _, reader, _, _, _, cards = env
    fake.user_archive(cards[0]["id"])
    fake.user_delete(cards[1]["id"])
    assert reader.card(cards[0]["id"], LIVE).closed is True
    assert reader.card(cards[1]["id"], LIVE) is None


def test_card_answered_from_fresh_board_unit(env):
    fake, _, reader, _, _, _, cards = env
    reader.snapshot(max_age(60))
    before = card_reads(fake)
    assert reader.card(cards[0]["id"], max_age(60)).name == "c0" and card_reads(fake) == before


def test_card_by_short_link_reads_live(env):
    fake, _, reader, _, _, _, cards = env
    assert reader.card(cards[0]["shortLink"], max_age(60)).id == cards[0]["id"]


def test_list_info_from_view_and_deleted_list_none(env):
    fake, _, reader, board, backlog, done, _ = env
    assert reader.list_info(backlog["id"], max_age(60)).name == "Backlog"
    assert reader.list_info("f" * 24, max_age(60)) is None
    assert board_reads(fake) == 1


def test_settings_cards_from_view_with_checklists(env):
    fake, client, reader, board, _, _, _ = env
    settings = fake.add_list(board["id"], "Settings")
    card = fake.add_card(settings["id"], "Implementation Agents")
    checklist = client.create_checklist(card["id"], "claude")
    read = reader.settings_cards(settings["id"], max_age(60))
    assert read.list_available and [c.id for c in read.cards] == [card["id"]]
    assert [x.id for x in read.cards[0].checklists] == [checklist.id] and read.response_date is not None
    fake.state["lists"][settings["id"]]["closed"] = True
    assert reader.settings_cards(settings["id"], LIVE).list_available is False


def test_attachments_ordered_by_pos_from_board_and_card_read(env):
    fake, _, reader, _, _, _, cards = env
    first = fake.add_attachment(cards[0]["id"], "https://example.com/a", "a")
    second = fake.add_attachment(cards[0]["id"], "https://example.com/b", "b")
    second["pos"] = first["pos"] / 2
    view = reader.snapshot(LIVE).cards[cards[0]["id"]]
    assert [a.id for a in view.attachment_items] == [second["id"], first["id"]]
    assert [a.id for a in reader.card(cards[0]["id"], LIVE).attachment_items] == [second["id"], first["id"]]


def test_board_read_prunes_old_absent_card_files(env, tmp_path, monkeypatch):
    fake, _, reader, _, _, _, cards = env
    reader.card(cards[0]["id"], LIVE)
    reader.thread(cards[0]["id"], LIVE) if hasattr(reader, "thread") else None
    fake.user_delete(cards[0]["id"])
    path = tmp_path / "kankan" / "board-cache" / "cards" / f"{cards[0]['id']}.json"
    assert path.exists()
    later = time.time() + 2 * 86400
    real = time.time
    monkeypatch.setattr(boardreader.time, "time", lambda: later)
    reader.snapshot(LIVE)
    assert not path.exists()
    monkeypatch.setattr(boardreader.time, "time", real)


def test_card_cached_open_contradicted_by_newer_board_read(env):
    """An open card unit is not served once a newer board read no longer lists the card (Codex review)."""
    fake, _, reader, _, _, _, cards = env
    reader.card(cards[0]["id"], LIVE)
    fake.user_archive(cards[0]["id"])
    time.sleep(0.01)
    reader.snapshot(LIVE)
    assert reader.card(cards[0]["id"], max_age(60)).closed is True


def test_view_stale_negative_card_unit_is_patched_not_removed(env):
    """A card unit showing the card archived, invalidated by a later card mark, is re-read, not trusted."""
    fake, client, reader, _, _, _, cards = env
    reader.snapshot(LIVE)
    fake.user_archive(cards[0]["id"])
    reader.card(cards[0]["id"], LIVE)  # closed card unit, newer than the board unit
    fake.state["cards"][cards[0]["id"]]["closed"] = False  # restored by the user
    client.set_card_desc(cards[0]["id"], "changed")  # kankan's write marks the card
    assert reader.snapshot(max_age(60)).cards[cards[0]["id"]].desc == "changed"


def test_view_response_date_unknown_when_a_part_has_none(env, monkeypatch):
    fake, client, reader, _, _, _, cards = env
    fake.response_date = None
    reader.snapshot(LIVE)
    fake.response_date = "auto"
    reader.card(cards[0]["id"], LIVE)
    assert reader.snapshot(max_age(60)).response_date is None


# ---------------------------------------------------------------- board-reads T§5: members from the board read
def test_board_read_fills_members_and_card_members(env):
    fake, _, reader, *_ = env
    snap = reader.snapshot(max_age(60))
    assert all(card.member_ids == [] for card in snap.cards.values())
    assert {m[0] for m in reader.members(max_age(60))} == {fake.owner["id"], fake.me["id"]}
    assert fake.request_count == 1 and fake.member_reads() == 1


def test_members_from_the_board_unit_without_a_members_unit(env):
    """board-reads F§4 test 7: right after a fresh board view and with no members kept separately, no request."""
    fake, _, reader, *_ = env
    reader.snapshot(max_age(60))
    (reader._cache / "members.json").unlink()
    assert [a[0] for a in reader.admins(max_age(60))] == [fake.owner["id"]] and fake.request_count == 1


def test_members_miss_reads_the_board(env):
    fake, _, reader, *_ = env
    reader.members(max_age(60))
    assert board_reads(fake) == 1 and not any(p.endswith("/memberships") for _, p in fake.requests)
    reader.snapshot(max_age(60))
    assert fake.request_count == 1  # the members' read also refreshed the board view


def test_members_with_a_board_unit_stored_before_this_change(env):
    fake, _, reader, *_ = env
    reader.snapshot(max_age(60))
    path = reader._cache / "board.json"
    document = json.loads(path.read_text())
    document["payload"].pop("memberships")
    path.write_text(json.dumps(document))
    (reader._cache / "members.json").unlink()
    assert reader.snapshot(max_age(60)).cards and fake.request_count == 1  # it still serves the view
    reader.members(max_age(60))
    assert fake.request_count == 2 and board_reads(fake) == 2


@pytest.mark.parametrize("mode,first", [("refuse", 2), ("ignore", 1)])
def test_members_capability_refused(env, mode, first):
    fake, _, reader, *_ = env
    reader._refuse(BOARD_PLUGIN_DATA)  # isolate the memberships fallback from pluginData=true (turbo-mode T§5.2)
    fake.board_memberships = mode
    reader.snapshot(LIVE)
    assert fake.request_count == first and not reader._capable(BOARD_MEMBERSHIPS)
    reader.snapshot(LIVE)
    assert fake.request_count == first + 1
    assert {m[0] for m in reader.members(max_age(60))} == {fake.owner["id"], fake.me["id"]}
    assert sum(1 for _, p in fake.requests if p.endswith("/memberships")) == 1


def test_members_refused_during_the_members_read_falls_back_to_b6(env):
    fake, _, reader, *_ = env
    fake.board_memberships = "refuse"
    assert {m[0] for m in reader.members(max_age(60))} == {fake.owner["id"], fake.me["id"]}
    assert [p for _, p in fake.requests][-1].endswith("/memberships")


def test_board_unit_rejected_does_not_refetch_members(env, monkeypatch):
    """board-reads T§5.3: the members read asks for the members unit only."""
    fake, client, reader, board, _, done, _ = env
    original = client.read_board

    def read(board_id, members=False, **kw):
        result = original(board_id, members, **kw)
        client.set_board_desc(board_id, "changed during the read")  # marks the board unit, not the members
        monkeypatch.setattr(client, "read_board", original)
        return result
    monkeypatch.setattr(client, "read_board", read)
    reader.members(max_age(60))
    assert board_reads(fake) == 1 and reader._load("board") is None and reader._load("members") is not None


@pytest.mark.parametrize("mode", ["refuse", "ignore"])
def test_members_alone_refused_costs_one_extra_request(env, tmp_path, mode):
    """F§2.5, F§4 test 8 (review 1): the refused board read (a 400, or a 200 without the memberships) is not read
    again plainly when only the members are needed: B3 refused, then B6, both under the board fetch lock, so a
    reader that waited for it finds the members (review 2); later live reads, by any process, B6 alone."""
    fake, client, reader, board, *_ = env
    reader._refuse(BOARD_PLUGIN_DATA)  # isolate the memberships fallback from pluginData=true (turbo-mode T§5.2)
    fake.board_memberships = mode
    assert {m[0] for m in reader.members(max_age(60))} == {fake.owner["id"], fake.me["id"]}
    assert fake.request_count == 2 and not reader._capable(BOARD_MEMBERSHIPS)
    waiter = BoardReader(tmp_path / "kankan", client, board["id"])
    assert {m[0] for m in waiter.members(max_age(60))} == {fake.owner["id"], fake.me["id"]}
    assert fake.request_count == 2
    other = BoardReader(tmp_path / "kankan", client, board["id"])
    other.members(LIVE)
    assert fake.request_count == 3 and [p for _, p in fake.requests][-1].endswith("/memberships")


def test_members_alone_after_a_refusal_recorded_while_waiting(env, monkeypatch):
    fake, _, reader, *_ = env
    reader._refuse(BOARD_MEMBERSHIPS)
    real, calls = reader._capable, []
    monkeypatch.setattr(reader, "_capable", lambda name: real(name) if calls or calls.append(name) else True)
    assert {m[0] for m in reader.members(max_age(60))} == {fake.owner["id"], fake.me["id"]}
    assert fake.request_count == 1 and [p for _, p in fake.requests][-1].endswith("/memberships")


def test_members_alone_answered_without_memberships_serves_an_overlapping_reader(env, tmp_path, monkeypatch):
    """Review 2: a B3 answered 200 without the memberships is followed by B6 inside the board fetch lock, so a reader
    that runs as soon as the refusal is recorded finds the members: B3 and one B6 for both readers."""
    fake, client, reader, board, *_ = env
    fake.board_memberships = "ignore"
    other = BoardReader(tmp_path / "kankan", client, board["id"])
    real = reader._refuse

    def then_other(name):
        real(name)
        other.members(max_age(60))  # as soon as the refusal is visible (team review)
    monkeypatch.setattr(reader, "_refuse", then_other)
    assert {m[0] for m in reader.members(max_age(60))} == {fake.owner["id"], fake.me["id"]}
    assert fake.request_count == 2


# ---------------------------------------------------------------- turbo-mode T§5.2: pluginData on the board read
def test_plugin_data_cached_on_normal_and_cold_members_only_reads(env):
    fake, _, reader, board, *_ = env
    fake.set_board_plugin_data(board["id"], "plug1", {"turboActivityAt": 999000})
    snap = reader.snapshot(max_age(60))
    assert snap.plugin_data and json.loads(snap.plugin_data[0]["value"]) == {"turboActivityAt": 999000}
    assert reader.snapshot(max_age(60)).plugin_data == snap.plugin_data and fake.request_count == 1

    # Cold cache filled by members(max_age(60)) must also request pluginData=true
    (reader._cache / "board.json").unlink()
    (reader._cache / "members.json").unlink()
    reader.members(max_age(60))
    assert fake.request_count == 2 and fake.request_params[-1][2].get("pluginData") == "true"
    cached_snap = reader.snapshot(max_age(60))
    assert cached_snap.plugin_data and fake.request_count == 2


def test_plugin_data_capability_refused_independently_of_memberships(env, tmp_path):
    fake, client, reader, board, *_ = env
    fake.board_plugin_data = "refuse"
    snap = reader.snapshot(LIVE)
    assert snap.plugin_data == [] and fake.request_count == 2
    assert not reader._capable(BOARD_PLUGIN_DATA) and reader._capable(BOARD_MEMBERSHIPS)
    assert {m[0] for m in reader.members(max_age(60))} == {fake.owner["id"], fake.me["id"]}
    assert fake.request_count == 2  # memberships still served from the same read
    reader.snapshot(LIVE)
    assert fake.request_count == 3 and "pluginData" not in fake.request_params[-1][2]
    data = json.loads((tmp_path / "kankan" / "board-capabilities.json").read_text())
    assert "refused_at" in data[BOARD_PLUGIN_DATA] and BOARD_MEMBERSHIPS not in data


def test_memberships_refusal_does_not_refuse_plugin_data(env):
    fake, _, reader, board, *_ = env
    fake.board_memberships = "refuse"
    fake.set_board_plugin_data(board["id"], "plug1", {"turboActivityAt": 123})
    assert {m[0] for m in reader.members(max_age(60))} == {fake.owner["id"], fake.me["id"]}
    assert fake.request_count == 3  # memberships+pluginData 400 -> memberships 400 -> B6
    assert not reader._capable(BOARD_MEMBERSHIPS) and reader._capable(BOARD_PLUGIN_DATA)
    snap = reader.snapshot(LIVE)
    assert snap.plugin_data and fake.request_params[-1][2].get("pluginData") == "true"


def test_plugin_data_ignore_does_not_refuse_and_unbound_omits(env):
    fake, _, reader, *_ = env
    fake.board_plugin_data = "ignore"
    assert reader.snapshot(LIVE).plugin_data == [] and reader._capable(BOARD_PLUGIN_DATA)
    unbound = BoardReader.unbound(TrelloClient(KEY, TOKEN, base_url=fake.url, timeout=2), fake.add_board()["id"])
    unbound.board_payload()
    assert "pluginData" not in fake.request_params[-1][2]


def test_plugin_data_and_memberships_both_refused_on_members_only_read(env, monkeypatch):
    fake, client, reader, board, *_ = env
    fake.board_plugin_data = "refuse"
    original = client._request

    def bad_memberships(method, path, params=None, *args, **kwargs):
        resp = original(method, path, params, *args, **kwargs)
        if params and params.get("memberships") == "all" and "pluginData" not in params and resp.status == 200:
            return type(resp)(resp.status, dict(resp.payload, memberships="invalid"), resp.response_date)
        return resp
    monkeypatch.setattr(client, "_request", bad_memberships)
    assert {m[0] for m in reader.members(max_age(60))} == {fake.owner["id"], fake.me["id"]}
    assert not reader._capable(BOARD_PLUGIN_DATA) and not reader._capable(BOARD_MEMBERSHIPS)
