"""Card presence from the shared board snapshot (trello-power-up F§11)."""

from dataclasses import replace
from datetime import datetime, timezone

import pytest

from kankan import auditlog, fastpoll, fastpoll_titles, prefix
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
    assert fake_trello.state["cards"][card["id"]]["name"] == prefix.FAST_POLL + "Open card"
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


def test_presence_scope_includes_normalization_and_duplicate_controls(board, fake_trello, clock):
    from kankan import controlcards

    write_settings(board.main_checkout, {"fast_poll_power_up_id": PLUGIN})
    kankan_list = board.cfg.lists["kankan"]
    control = fake_trello.add_card(kankan_list, "Integration feature")
    controlcards.save(board.paths, {"cards": {"feature": control["id"]}})
    duplicate = fake_trello.add_card(kankan_list, control["name"])
    normalized = fake_trello.add_card(board.cfg.lists["normalization"], "✅ Work")
    alerts = fake_trello.add_card(kankan_list, "Alerts")
    done = fake_trello.add_card(board.cfg.lists["done"], "Done")
    for item in (control, duplicate, normalized, alerts, done):
        fake_trello.set_card_plugin_data(item["id"], PLUGIN, {"presenceAt": clock.time() * 1000})
    fastpoll.observe(board, board.board.snapshot(LIVE))
    assert {window.card_id: window.kind for window in fastpoll.windows(board)} == {
        control["id"]: fastpoll.CONTROL, duplicate["id"]: fastpoll.CONTROL, normalized["id"]: fastpoll.WORKFLOW,
    }
    assert fake_trello.state["cards"][normalized["id"]]["name"] == "🔥 ✅ Work"
    board.trello.move_card(normalized["id"], board.cfg.lists["done"])
    board.trello.move_card(control["id"], board.cfg.lists["analysis"])
    fastpoll.observe(board, board.board.snapshot(LIVE))
    assert [window.card_id for window in fastpoll.windows(board)] == [duplicate["id"]]
    assert fake_trello.state["cards"][normalized["id"]]["name"] == "✅ Work"


def test_login_global_and_workflow_windows_choose_fast_intervals(board, fake_trello, clock):
    from kankan import boardconfig, turbo

    write_settings(board.main_checkout, {"fast_poll_power_up_id": PLUGIN, "turbo_mode": "no",
                                        "wait_poll_seconds": 30, "fast_poll_seconds": 3})
    login = fake_trello.add_card(board.cfg.lists["kankan"], boardconfig.LOGIN_TITLE)
    commands = fake_trello.add_card(board.cfg.lists["kankan"], boardconfig.GLOBAL_TITLE)
    held = fake_trello.add_card(board.cfg.lists["impl"], "In progress")
    for item in (login, commands, held):
        fake_trello.set_card_plugin_data(item["id"], PLUGIN, {"presenceAt": clock.time() * 1000})
    fastpoll.observe(board, board.board.snapshot(LIVE))
    assert {window.card_id: window.kind for window in fastpoll.windows(board)} == {
        login["id"]: fastpoll.LOGIN, commands["id"]: fastpoll.GLOBAL_COMMANDS, held["id"]: fastpoll.WORKFLOW,
    }
    assert fastpoll.wait_interval(board, held["id"]) == 3
    assert fastpoll.login_interval(board) == 3
    assert fastpoll.needs_dispatcher_cycle(board)
    assert fastpoll.wait_interval(board, "absent") == turbo.poll_interval(board, "wait_poll_seconds") == 30


def test_workflow_activity_extends_window_without_power_up(board, fake_trello, clock):
    write_settings(board.main_checkout, {"fast_poll_power_up_id": "off", "turbo_mode": "no"})
    card = fake_trello.add_card(board.cfg.lists["review"], "Review")
    checklist = board.trello.create_checklist(card["id"], "Steps")
    item = board.trello.create_check_item(checklist.id, "Done", False)
    fastpoll.observe(board, board.board.snapshot(LIVE))
    assert fastpoll.windows(board) == []
    fake_trello.user_comment(card["id"], "Please review")
    clock.offset += 4
    fastpoll.observe(board, board.board.snapshot(LIVE))
    [window] = fastpoll.windows(board)
    for checked in (True, False):
        fake_trello.user_tick_check_item(card["id"], item.id, checked)
        clock.offset += 4
        fastpoll.observe(board, board.board.snapshot(LIVE))
        [extended] = fastpoll.windows(board)
        assert extended.card_id == window.card_id == card["id"]
        assert extended.expires_at > window.expires_at
        window = extended


@pytest.mark.parametrize("title_reconcile_first", [False, True])
def test_moved_setting_requires_a_new_timestamp_to_open_as_workflow(
    board, fake_trello, clock, title_reconcile_first, monkeypatch,
):
    from tests.test_fastpoll import IMPL, card

    monkeypatch.delenv("KANKAN_TEST_NO_CACHE", raising=False)
    write_settings(board.main_checkout, {"fast_poll_power_up_id": PLUGIN})
    setting = card(board, fake_trello, IMPL)
    fake_trello.set_card_plugin_data(setting["id"], PLUGIN, {"presenceAt": clock.time() * 1000})
    fastpoll.observe(board, board.board.snapshot(LIVE))
    assert [window.kind for window in fastpoll.windows(board)] == [fastpoll.SETTINGS]
    board.board.snapshot(LIVE)
    clock.offset += 2
    fake_trello.set_card_plugin_data(setting["id"], PLUGIN, {"presenceAt": clock.time() * 1000})
    fake_trello.user_move(setting["id"], board.cfg.lists["analysis"])
    if title_reconcile_first:
        fastpoll_titles._reconcile_one(board, setting["id"], force=True)
    fastpoll.observe(board, board.board.snapshot(LIVE))
    assert fastpoll.windows(board) == []
    assert not fake_trello.state["cards"][setting["id"]]["name"].startswith(prefix.FAST_POLL)
    clock.offset += 2
    fake_trello.set_card_plugin_data(setting["id"], PLUGIN, {"presenceAt": clock.time() * 1000})
    fastpoll.observe(board, board.board.snapshot(LIVE))
    assert [window.kind for window in fastpoll.windows(board)] == [fastpoll.WORKFLOW]


def test_opt_out_and_zero_duration_skip_power_up_reads(board, fake_trello, clock):
    fake_trello.add_board_plugin(board.cfg.board_id, PLUGIN, "kankan", fastpoll.CANONICAL_CONNECTOR_URL)
    card = fake_trello.add_card(board.cfg.lists["analysis"], "Open card")
    fake_trello.set_card_plugin_data(card["id"], PLUGIN, {"presenceAt": clock.time() * 1000})
    fastpoll.observe(board, board.board.snapshot(LIVE))
    [original] = fastpoll.windows(board)
    for settings in ({"fast_poll_power_up_id": "off"}, {"fast_poll_power_up_id": "", "fast_window_seconds": 0}):
        write_settings(board.main_checkout, settings)
        before = len(fake_trello.request_params)
        fastpoll.observe(board, board.board.snapshot(LIVE))
        requests = fake_trello.request_params[before:]
        assert not any(path.endswith("/plugins") or "card_pluginData" in params for _, path, params in requests)
        assert fastpoll.windows(board) == ([] if "fast_window_seconds" in settings else [original])


def test_held_card_shortens_an_already_scheduled_launcher_poll(board, fake_trello, clock, monkeypatch):
    from types import SimpleNamespace

    from kankan import forward, launcher
    from kankan.adapters import Classification
    from kankan.refstore import Create, card_ref
    from kankan.cards import Record

    write_settings(board.main_checkout, {"fast_poll_power_up_id": PLUGIN, "turbo_mode": "no",
                                        "wait_poll_seconds": 30, "fast_poll_seconds": 3})
    target = fake_trello.add_card(board.cfg.lists["impl"], "In progress")
    card_id = target["id"]
    task = {"card": card_id, "kind": "task"}
    holder = "impl-claude-1"
    metadata = Record(card=card_id, short=target["shortLink"], stage="impl", holder=holder)
    assert board.refs.transaction([Create(card_ref(card_id), board.refs.write_blob(metadata.to_dict()))])
    monkeypatch.setattr("kankan.instances.liveness", lambda project, instance: "alive")
    fake_trello.set_card_plugin_data(card_id, PLUGIN, {"presenceAt": clock.time() * 1000})
    fastpoll.observe(board, board.board.snapshot(LIVE))
    assert not fastpoll.needs_dispatcher_cycle(board)
    stub = SimpleNamespace(project=board, task=task, held_task=task, next_comment_poll=130.0,
                           last_comment_poll=100.0, take_signal=lambda: None, suspend_pending=lambda: False,
                           load=lambda: SimpleNamespace(pending_forward=None))
    stub.card_poll_interval = lambda: launcher.Launcher.card_poll_interval(stub)
    calls = []
    monkeypatch.setattr("kankan.approvalwait.reverted", lambda *args: False)
    monkeypatch.setattr(forward, "approval", lambda _: calls.append("poll") or True)
    for now in (102.0, 103.0):
        monkeypatch.setattr(forward.clock, "monotonic", lambda: now)
        forward.step(stub, Classification("unknown"))
        assert calls == (["poll"] if now == 103.0 else [])
    assert stub.next_comment_poll == 106.0


def test_discovery_failure_keeps_the_last_match_until_retry(board, clock, monkeypatch):
    from kankan.errors import KankanError, Status
    from kankan.trello import PluginsRead

    plugin = BoardPlugin(PLUGIN, "kankan", fastpoll.CANONICAL_CONNECTOR_URL)
    reads = []
    failing = False

    def discover(fresh):
        reads.append(fresh)
        if failing:
            raise KankanError(Status.TRELLO_ERROR, "temporarily unavailable")
        return PluginsRead([plugin])

    monkeypatch.setattr(board.board, "board_plugins", discover)
    fastpoll.observe(board, board.board.snapshot(LIVE))
    assert fastpoll.active_power_up_id(board) == PLUGIN
    failing = True
    assert fastpoll.resolve_power_up(board).plugin_id == PLUGIN
    assert fastpoll.resolve_power_up(board).plugin_id == PLUGIN
    assert len(reads) == 2
    failing = False
    clock.offset += board.settings.get("poll_seconds") + 1
    assert fastpoll.resolve_power_up(board).plugin_id == PLUGIN
    assert len(reads) == 3


def test_quiet_period_unaffected_by_presence_refreshes(board, fake_trello, clock, monkeypatch):
    """F§5, F§11 test 7: presence refreshes never move ``noticed_at``, delay the 10 s quiet period, or post comments."""
    import json

    from kankan import boardsettings, messages, trello
    from tests.test_fastpoll import IMPL, card, choose, kankan_comments

    monkeypatch.setattr(trello, "time", clock)
    write_settings(board.main_checkout, {"fast_poll_power_up_id": PLUGIN, "turbo_mode": "no",
                                         "fast_poll_seconds": 3, "settings_poll_seconds": 20,
                                         "fast_window_seconds": 60})

    def advance(seconds):
        clock.offset += seconds
        fake_trello.pass_time(seconds)

    advance(30)
    boardsettings.poll(board)
    impl = card(board, fake_trello, IMPL)["id"]
    applied = messages.SETTINGS_APPLIED.split("{", 1)[0]
    assert not kankan_comments(fake_trello, impl, applied)
    comments_before = len(fake_trello.card_comments(impl))
    state_path = board.paths.kankan_dir / "fast-poll.json"

    advance(21)
    fake_trello.set_card_plugin_data(impl, PLUGIN, {"presenceAt": clock.time() * 1000})
    boardsettings.poll(board)
    opened = json.loads(state_path.read_text())["windows"][impl]
    assert opened["noticed_at"] is None
    assert len(fake_trello.card_comments(impl)) == comments_before

    advance(4)
    ts_idle = clock.time() * 1000
    fake_trello.set_card_plugin_data(impl, PLUGIN, {"presenceAt": ts_idle})
    boardsettings.poll(board)
    refreshed = json.loads(state_path.read_text())["windows"][impl]
    assert refreshed["presence_at"] == ts_idle > opened["presence_at"]
    assert refreshed["noticed_at"] is None
    assert len(fake_trello.card_comments(impl)) == comments_before

    choose(fake_trello, impl, "claude", "claude-opus55-high")
    activity = fake_trello.state["cards"][impl]["dateLastActivity"]
    advance(5)
    ts_early = clock.time() * 1000
    fake_trello.set_card_plugin_data(impl, PLUGIN, {"presenceAt": ts_early})
    assert fake_trello.state["cards"][impl]["dateLastActivity"] == activity
    boardsettings.poll(board)
    assert not kankan_comments(fake_trello, impl, applied)
    early = json.loads(state_path.read_text())["windows"][impl]
    assert early["presence_at"] == ts_early
    assert early["noticed_at"] is not None

    advance(7)
    ts_latest = clock.time() * 1000
    fake_trello.set_card_plugin_data(impl, PLUGIN, {"presenceAt": ts_latest})
    assert fake_trello.state["cards"][impl]["dateLastActivity"] == activity
    boardsettings.poll(board)
    assert [c for c in kankan_comments(fake_trello, impl, applied) if "claude-opus55-high" in c]
    final = json.loads(state_path.read_text())["windows"][impl]
    assert final["presence_at"] == ts_latest > ts_early
    assert final["noticed_at"] == early["noticed_at"]


def test_disabling_power_up_stops_presence_reads_after_poll_seconds(board, fake_trello, clock, monkeypatch):
    """F§3, F§11 test 6: disabling the Power-Up on the board stops presence reads once ``poll_seconds`` elapses."""
    from kankan import boardreader, trello

    monkeypatch.delenv("KANKAN_TEST_NO_CACHE", raising=False)
    monkeypatch.setattr(boardreader, "time", clock)
    monkeypatch.setattr(trello, "time", clock)
    write_settings(board.main_checkout, {"fast_poll_power_up_id": "", "turbo_mode": "no",
                                         "poll_seconds": 20, "fast_window_seconds": 60})
    fake_trello.add_board_plugin(board.cfg.board_id, PLUGIN, "kankan", fastpoll.CANONICAL_CONNECTOR_URL)
    target = fake_trello.add_card(board.cfg.lists["analysis"], "Open card")
    fake_trello.set_card_plugin_data(target["id"], PLUGIN, {"presenceAt": clock.time() * 1000})
    fastpoll.observe(board, board.board.snapshot(LIVE))
    assert fastpoll.active_power_up_id(board) == PLUGIN
    [original] = fastpoll.windows(board)

    def advance(seconds):
        clock.offset += seconds
        fake_trello.pass_time(seconds)

    fake_trello.state["board_plugins"][board.cfg.board_id][PLUGIN]["enabled"] = False
    advance(10)
    fake_trello.set_card_plugin_data(target["id"], PLUGIN, {"presenceAt": clock.time() * 1000})
    before = len(fake_trello.request_params)
    fastpoll.observe(board, board.board.snapshot(LIVE))
    requests = fake_trello.request_params[before:]
    assert not any(path.endswith("/plugins") for _, path, _ in requests)
    assert any(params.get("card_pluginData") == "true" for _, _, params in requests)
    assert fastpoll.active_power_up_id(board) == PLUGIN
    [still_active] = fastpoll.windows(board)
    assert still_active.expires_at > original.expires_at

    advance(11)
    fake_trello.set_card_plugin_data(target["id"], PLUGIN, {"presenceAt": clock.time() * 1000})
    fastpoll.observe(board, board.board.snapshot(LIVE))
    assert fastpoll.active_power_up_id(board) is None
    assert not fastpoll.plugin_data_wanted(board)
    assert [window.expires_at for window in fastpoll.windows(board)] == [still_active.expires_at]

    before = len(fake_trello.request_params)
    fastpoll.observe(board, board.board.snapshot(LIVE))
    requests = fake_trello.request_params[before:]
    assert not any(path.endswith("/plugins") or "card_pluginData" in params for _, path, params in requests)
    advance(60)
    fastpoll.observe(board, board.board.snapshot(LIVE))
    assert fastpoll.windows(board) == []


@pytest.mark.parametrize("refusal", ["plugins", "card_plugin_data"])
def test_activity_triggers_keep_working_when_power_up_is_refused(board, fake_trello, clock, refusal):
    """F§7, F§11 test 7: refused discovery or card ``pluginData`` leaves comment and checklist triggers working."""
    import json

    if refusal == "plugins":
        write_settings(board.main_checkout, {"fast_poll_power_up_id": "", "turbo_mode": "no"})
        fake_trello.refuse_board_plugins = True
    else:
        write_settings(board.main_checkout, {"fast_poll_power_up_id": PLUGIN, "turbo_mode": "no"})
        fake_trello.card_plugin_data = "refuse"
    target = fake_trello.add_card(board.cfg.lists["review"], "Review")
    checklist = board.trello.create_checklist(target["id"], "Steps")
    item = board.trello.create_check_item(checklist.id, "Done", False)
    fake_trello.set_card_plugin_data(target["id"], PLUGIN, {"presenceAt": clock.time() * 1000})
    fastpoll.observe(board, board.board.snapshot(LIVE))
    assert fastpoll.windows(board) == []
    if refusal == "plugins":
        assert json.loads((board.paths.kankan_dir / "fast-poll.json").read_text())["plugins_unsupported_logged"] is True
        assert fastpoll.active_power_up_id(board) is None
    else:
        assert not board.board.card_plugin_data_available()

    fake_trello.user_comment(target["id"], "Please review")
    clock.offset += 4
    fastpoll.observe(board, board.board.snapshot(LIVE))
    [window] = fastpoll.windows(board)
    assert window.card_id == target["id"] and window.kind == fastpoll.WORKFLOW
    for checked in (True, False):
        fake_trello.user_tick_check_item(target["id"], item.id, checked)
        clock.offset += 4
        fastpoll.observe(board, board.board.snapshot(LIVE))
        [extended] = fastpoll.windows(board)
        assert extended.card_id == target["id"] and extended.expires_at > window.expires_at
        window = extended


def test_normalization_fire_prefix_lifecycle(board, fake_trello, clock, monkeypatch):
    """F§6, F§11 test 8: ``🔥 ✅ Card`` restores ``✅ `` without a second comment, drops only ``🔥 `` on expiry, and
    keeps ``🔥 `` when ``HOLD`` is removed."""
    from kankan import boardsettings, dispatcher, trello

    monkeypatch.setattr(trello, "time", clock)
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "ok")
    write_settings(board.main_checkout, {"fast_poll_power_up_id": PLUGIN, "turbo_mode": "no",
                                         "fast_window_seconds": 30})
    raw = fake_trello.add_card(board.cfg.lists["normalization"], "Card", desc="")
    fake_trello.set_card_plugin_data(raw["id"], PLUGIN, {"presenceAt": clock.time() * 1000})

    def norm_comments():
        return [c for c in fake_trello.card_comments(raw["id"]) if "this card is normalized" in c]

    def start(project, name):
        return True

    dispatcher.cycle(board, start=start)
    assert fake_trello.state["cards"][raw["id"]]["name"] == "🔥 ✅ Card"
    assert len(norm_comments()) == 1

    fake_trello.user_rename(raw["id"], "🔥 Card")
    dispatcher.cycle(board, start=start)
    assert fake_trello.state["cards"][raw["id"]]["name"] == "🔥 ✅ Card"
    assert board.cfg.labels["hold"] in fake_trello.state["cards"][raw["id"]]["idLabels"]
    assert len(norm_comments()) == 1

    clock.offset += 32
    fake_trello.pass_time(32)
    dispatcher.cycle(board, start=start)
    assert fastpoll.windows(board) == []
    assert fake_trello.state["cards"][raw["id"]]["name"] == "✅ Card"

    fake_trello.set_card_plugin_data(raw["id"], PLUGIN, {"presenceAt": clock.time() * 1000})
    dispatcher.cycle(board, start=start)
    assert fake_trello.state["cards"][raw["id"]]["name"] == "🔥 ✅ Card"
    assert [window.card_id for window in fastpoll.windows(board)] == [raw["id"]]

    fake_trello.user_label(raw["id"], board.cfg.labels["hold"], add=False)
    dispatcher.cycle(board, start=start)
    assert fake_trello.state["cards"][raw["id"]]["idList"] == board.cfg.lists["analysis"]
    assert fake_trello.state["cards"][raw["id"]]["name"] == "🔥 Card"
    assert [window.card_id for window in fastpoll.windows(board)] == [raw["id"]]
    assert len(norm_comments()) == 1


def test_card_plugin_data_permission_refusal_is_logged_once(board, fake_trello):
    write_settings(board.main_checkout, {"fast_poll_power_up_id": PLUGIN})
    fake_trello.inject("GET", f"/1/boards/{board.cfg.board_id}$", "403", times=1)

    assert not board.board.snapshot(LIVE).has_card_plugin_data
    assert not board.board.snapshot(LIVE).has_card_plugin_data

    events = [entry for entry in auditlog.read(board.paths) if entry["event"] == "card_plugin_data_refused"]
    assert [entry["status"] for entry in events] == [403]
