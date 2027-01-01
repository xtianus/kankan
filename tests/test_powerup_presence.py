"""Card presence from the shared board snapshot (trello-power-up F§11)."""

from dataclasses import replace
from datetime import datetime, timezone

from kankan import fastpoll, prefix
from kankan.boardreader import LIVE
from kankan.trello import BoardPlugin, PluginData
from tests.helpers import write_settings
from tests.test_fastpoll import board, clock, project  # noqa: F401 (fixtures)

PLUGIN = "kankan-test-powerup"


def test_discovers_and_reads_card_presence_in_one_board_snapshot(board, fake_trello, clock):
    fake_trello.add_board_plugin(board.cfg.board_id, PLUGIN, "kankan", fastpoll.CANONICAL_CONNECTOR_URL)
    card = fake_trello.add_card(board.cfg.lists["analysis"], "Open card")
    fake_trello.set_card_plugin_data(card["id"], PLUGIN, {"presenceAt": clock.time() * 1000})
    snap = board.board.snapshot(LIVE)
    assert not snap.has_card_plugin_data
    before = len(fake_trello.request_params)
    fastpoll.observe(board, snap)
    reads = [(path, params) for method, path, params in fake_trello.request_params[before:]
             if method == "GET" and params.get("card_pluginData") == "true"]
    assert [path for path, _ in reads] == [f"/1/boards/{board.cfg.board_id}"]
    [window] = fastpoll.windows(board)
    assert (window.card_id, window.kind) == (card["id"], fastpoll.WORKFLOW)
    assert fake_trello.state["cards"][card["id"]]["name"] == prefix.FAST_POLL + card["name"]
    assert fastpoll.needs_dispatcher_cycle(board)


def test_same_cached_timestamp_expires_and_new_presence_refreshes(board, fake_trello, clock):
    write_settings(board.main_checkout, {"fast_poll_power_up_id": PLUGIN})
    card = fake_trello.add_card(board.cfg.lists["review"], "Review card")
    other = fake_trello.add_card(board.cfg.lists["integration"], "Other card")
    for item in (card, other):
        fake_trello.set_card_plugin_data(item["id"], PLUGIN, {"presenceAt": clock.time() * 1000})
    snap = board.board.snapshot(LIVE)
    fastpoll.observe(board, snap)
    expiries = {window.card_id: window.expires_at for window in fastpoll.windows(board)}
    assert expiries.keys() == {card["id"], other["id"]}
    clock.offset += 10
    fastpoll.observe(board, snap)
    assert {window.card_id: window.expires_at for window in fastpoll.windows(board)} == expiries
    refresh = clock.time()
    fake_trello.set_card_plugin_data(card["id"], PLUGIN, {"presenceAt": refresh * 1000})
    fresh = replace(board.board.snapshot(LIVE), sent_at=refresh,
                    response_date=datetime.fromtimestamp(refresh, timezone.utc))
    fastpoll.observe(board, fresh)
    refreshed = {window.card_id: window.expires_at for window in fastpoll.windows(board)}
    assert refreshed[card["id"]] > expiries[card["id"]]
    assert refreshed[other["id"]] == expiries[other["id"]]
    clock.offset += board.settings.get("fast_window_seconds")
    fastpoll.observe(board, fresh)
    assert fastpoll.windows(board) == []


def test_discovery_priority_and_ambiguity():
    canonical = BoardPlugin("one", "another name", fastpoll.CANONICAL_CONNECTOR_URL + "?version=1")
    fork = BoardPlugin("two", " kankan ", "https://example.com/power-up/index.html")
    name = BoardPlugin("three", "KANKAN", "")
    assert fastpoll.match_kankan_plugin([name, fork, canonical]) == ("one", [])
    assert fastpoll.match_kankan_plugin([name, fork]) == ("two", [])
    assert fastpoll.match_kankan_plugin([name]) == ("three", [])
    assert fastpoll.match_kankan_plugin([canonical, replace(canonical, id="zero")]) == (None, ["one", "zero"])


def test_filters_presence_and_caps_future_skew(board, fake_trello, clock):
    write_settings(board.main_checkout, {"fast_poll_power_up_id": PLUGIN})
    card = fake_trello.add_card(board.cfg.lists["impl"], "In progress")
    snap = board.board.snapshot(LIVE)
    snap.sent_at = now = clock.time()
    snap.response_date = datetime.fromtimestamp(now, timezone.utc)
    target = snap.cards[card["id"]]
    target.plugin_data = [
        PluginData(PLUGIN, '{"presenceAt": true}'),
        PluginData(PLUGIN, '{"presenceAt": 1e999}'),
        PluginData(PLUGIN, "malformed"),
        PluginData("other", '{"presenceAt": 1}'),
        PluginData(PLUGIN, '{"presenceAt": 2}', access="private"),
        PluginData(PLUGIN, '{"presenceAt": 3}', scope="board"),
    ]
    assert fastpoll.extract_presence_ms(target, PLUGIN) is None
    target.plugin_data.append(PluginData(PLUGIN, '{"presenceAt": %s}' % ((now + 31) * 1000)))
    fastpoll.observe(board, snap)
    assert fastpoll.windows(board) == []
    target.plugin_data[-1] = PluginData(PLUGIN, '{"presenceAt": %s}' % ((now + 25) * 1000))
    fastpoll.observe(board, snap)
    [window] = fastpoll.windows(board)
    assert window.expires_at == now + board.settings.get("fast_window_seconds")
    write_settings(board.main_checkout, {"fast_poll_power_up_id": "off"})
    assert not fastpoll.plugin_data_wanted(board)
    fastpoll.observe(board, snap)
    assert fastpoll.windows(board) == [window]
