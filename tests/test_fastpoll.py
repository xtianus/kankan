"""Fast-poll windows on setting and control cards (fast-poll T§3–§4, F§9 tests 1–4, 7, 8, 11): observation of a board
member's activity, the window state and its closing, the back-off, and the settings read at the fast interval. Also the title
indicator of the windows (fast-poll-indicator F§3 checks 1, 3, 4 and 6)."""

import json
import time as real_time
from datetime import datetime, timedelta, timezone

import pytest

from kankan import agentcmds, boardsettings, diag, dispatcherstate, fastpoll, fastpoll_titles, messages, prefix, turbo, workflow
from kankan.boardreader import LIVE
from kankan.cards import Record
from kankan.errors import KankanError, Status
from kankan.instancestate import InstanceState
from tests.helpers import write_settings
from tests.test_phase_settings import (AGENTS, IMPL, age, choose, has_error, kankan_comments, tick, ticked,  # noqa: F401
                                       up)
from tests.test_phase_settings import project  # noqa: F401  (the fixture)


class Clock:
    """The wall clock of ``fastpoll``, ``fastpoll_titles`` and ``boardsettings``: the real time plus an offset the test
    advances, so that the fake's action dates and response dates (real time) stay consistent with it."""

    def __init__(self) -> None:
        self.offset = 0.0

    def time(self) -> float:
        return real_time.time() + self.offset


@pytest.fixture
def clock(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(fastpoll, "time", clock)
    monkeypatch.setattr(fastpoll_titles, "time", clock)
    monkeypatch.setattr(boardsettings, "time", clock)
    return clock


@pytest.fixture
def board(project, fake_trello, clock):
    """A board with the five phase setting cards created by ``up`` (kankan's own account ticks the seeds)."""
    up(project)
    return project


def card(project, fake, title):
    """The open card of the ``kankan`` list with the ordinary title ``title``, with or without its indicator."""
    [found] = [c for c in fake.state["cards"].values()
               if c["idList"] == project.cfg.lists["kankan"] and not c["closed"]
               and c["name"].removeprefix(prefix.FAST_POLL) == title]
    return found


def title_of(fake, card_id):
    return fake.state["cards"][card_id]["name"]


def renames(fake, card_id):
    """The titles kankan sent for the card, in order (refused requests included)."""
    return [params["name"] for method, path, params in fake.request_params
            if method == "PUT" and path == f"/1/cards/{card_id}" and "name" in params]


def kankan_cards(project):
    return project.board.settings_cards(project.cfg.lists["kankan"], LIVE).cards


def observe(project, clock, advance=None):
    """One observation at the next fast interval: the read is rate-limited to one per ``fast_poll_seconds``."""
    clock.offset += advance if advance is not None else project.settings.get("fast_poll_seconds") + 0.1
    fastpoll.observe(project, kankan_cards(project))


def prime(project, clock):
    """The first read of a state without a cursor: it only places the cursor."""
    observe(project, clock)
    assert fastpoll.windows(project) == []


def activity_reads(fake):
    return [r for r in fake.requests if r[0] == "GET" and r[1].endswith("/actions")
            and r[1].startswith("/1/boards/")]


def tick_by_member(fake, project, title=IMPL):
    target = card(project, fake, title)
    checklists = [c for c in fake.state["checklists"].values() if c["idCard"] == target["id"]]
    checklist = next(c for c in checklists if len(c["checkItems"]) > 1)  # of an enabled harness
    item = sorted(checklist["checkItems"], key=lambda i: i["pos"])[1]  # the first after the switch
    fake.user_tick_check_item(target["id"], item["id"], item["state"] != "complete")
    return target


def backdate(fake, seconds, project):
    """Make the newest recorded check-item action of each card ``seconds`` old, with the cursor moved before it."""
    from datetime import datetime, timedelta, timezone
    path = project.paths.kankan_dir / "fast-poll.json"
    state = json.loads(path.read_text())
    old = datetime.now(timezone.utc) - timedelta(seconds=seconds + 120)
    state["cursor"] = old.strftime("%Y-%m-%dT%H:%M:%S.000Z")
    path.write_text(json.dumps(state))
    for actions in fake.state["card_actions"].values():
        if actions:
            stamp = datetime.now(timezone.utc) - timedelta(seconds=seconds)
            actions[-1]["date"] = stamp.strftime("%Y-%m-%dT%H:%M:%S.") + f"{stamp.microsecond // 1000:03d}Z"


def names(project):
    return {w.name: w for w in fastpoll.windows(project)}


# ---------------------------------------------------------------------------------------------- unit cases (T§7)

def test_first_read_places_the_cursor_and_opens_nothing(board, fake_trello, clock):
    tick_by_member(fake_trello, board)  # history before the first read
    observe(board, clock)
    assert fastpoll.windows(board) == []
    assert json.loads((board.paths.kankan_dir / "fast-poll.json").read_text())["cursor"]


def test_member_tick_untick_and_comment_open_and_extend_a_window(board, fake_trello, clock):
    prime(board, clock)
    target = tick_by_member(fake_trello, board)
    observe(board, clock)
    first = names(board)[IMPL]
    assert first.kind == "settings" and first.card_id == target["id"]
    clock.offset += 10
    tick_by_member(fake_trello, board)  # an untick
    observe(board, clock)
    second = names(board)[IMPL]
    assert second.expires_at > first.expires_at
    clock.offset += 10
    fake_trello.user_comment(target["id"], "a remark")
    observe(board, clock)
    assert names(board)[IMPL].expires_at > second.expires_at


def test_activity_never_moves_the_window_back(board, fake_trello, clock):
    prime(board, clock)
    tick_by_member(fake_trello, board)
    observe(board, clock)
    before = names(board)[IMPL].expires_at
    observe(board, clock)  # nothing new
    assert names(board)[IMPL].expires_at == before


def test_kankan_account_and_marked_comments_open_nothing(board, fake_trello, clock):
    prime(board, clock)
    target = card(board, fake_trello, IMPL)
    [checklist] = [c for c in fake_trello.state["checklists"].values() if c["idCard"] == target["id"]][:1]
    item = checklist["checkItems"][0]
    fake_trello.user_tick_check_item(target["id"], item["id"], item["state"] != "complete", member_id=fake_trello.me["id"])
    fake_trello.user_comment(target["id"], "applied: x", member_id=fake_trello.me["id"])
    fake_trello.user_comment(target["id"], "from a member\n\n`kankan:fwd-abc`")
    observe(board, clock)
    assert fastpoll.windows(board) == []


def test_f9_8_activity_opens_windows_only_on_eligible_cards(board, fake_trello, clock):
    prime(board, clock)
    kankan_list = board.cfg.lists["kankan"]
    other = fake_trello.add_card(board.cfg.lists["analysis"], "a task card")
    fake_trello.user_comment(other["id"], "hello")
    alerts = fake_trello.add_card(kankan_list, "Alerts")
    fake_trello.user_comment(alerts["id"], "hello")
    question = fake_trello.add_card(board.cfg.lists["analysis"], "a question")
    fake_trello.state["cards"][question["id"]]["idLabels"].append(board.cfg.labels["question"])
    fake_trello.user_comment(question["id"], "why?")
    done = fake_trello.add_card(board.cfg.lists["done"], "Done")
    fake_trello.user_comment(done["id"], "hello")
    clock.offset += board.settings.get("fast_poll_seconds") + 0.1
    fastpoll.observe(board, board.board.snapshot(LIVE))
    assert {window.card_id for window in fastpoll.windows(board)} == {other["id"], question["id"]}


def test_activity_older_than_the_window_still_opens_a_window_counted_from_noticing(board, fake_trello, clock):
    write_settings(board.main_checkout, {"fast_window_seconds": 30})
    prime(board, clock)
    tick_by_member(fake_trello, board)
    backdate(fake_trello, 40, board)  # noticed 40 s after it happened, with a window of 30 s: it is the usual pace
    observe(board, clock)
    left = names(board)[IMPL].expires_at - clock.time()
    assert 28 < left <= 30.5  # the window counts its 30 s from the read that noticed the activity


def test_activity_older_than_the_opening_horizon_opens_nothing(board, fake_trello, clock):
    assert board.settings.get("fast_window_seconds") + board.settings.get("settings_poll_seconds") \
        + board.settings.get("wait_poll_seconds") == 100  # the horizon of the default settings
    prime(board, clock)
    tick_by_member(fake_trello, board)
    backdate(fake_trello, 120, board)  # left over from a stopped kankan: far past the horizon
    observe(board, clock)
    assert fastpoll.windows(board) == []


def test_the_opening_horizon_follows_the_three_settings(board, fake_trello, clock):
    write_settings(board.main_checkout, {"fast_window_seconds": 10, "settings_poll_seconds": 5, "wait_poll_seconds": 5})
    prime(board, clock)
    tick_by_member(fake_trello, board)
    backdate(fake_trello, 25, board)  # past the horizon of 10 + 5 + 5 = 20 s
    observe(board, clock)
    assert fastpoll.windows(board) == []
    tick_by_member(fake_trello, board)
    backdate(fake_trello, 14, board)  # inside it, though older than the window of 10 s
    observe(board, clock)
    left = names(board)[IMPL].expires_at - clock.time()
    assert 8 < left <= 10.5
    write_settings(board.main_checkout, {"wait_poll_seconds": 50})  # a longer pace widens the horizon again
    clock.offset += 20
    fastpoll.observe(board, kankan_cards(board))  # the first window expired meanwhile
    tick_by_member(fake_trello, board)
    backdate(fake_trello, 40, board)  # 10 + 5 + 50 = 65 s now
    observe(board, clock)
    assert IMPL in names(board)


@pytest.mark.parametrize("seconds, opens", [(96, True), (106, False)])
def test_activity_age_comes_from_the_response_date(board, fake_trello, clock, seconds, opens):
    prime(board, clock)
    tick_by_member(fake_trello, board)
    backdate(fake_trello, seconds, board)  # the horizon of the default settings is 100 s (the Date header has whole seconds)
    observe(board, clock)
    if not opens:
        assert fastpoll.windows(board) == []
        return
    left = names(board)[IMPL].expires_at - clock.time()
    assert 58 < left <= 60.5  # the age decides whether it counts; the expiry is noticed_at plus the duration


def test_an_extension_moves_noticed_at_to_the_later_read(board, fake_trello, clock):
    path = board.paths.kankan_dir / "fast-poll.json"
    prime(board, clock)
    target = tick_by_member(fake_trello, board)
    observe(board, clock)
    first = json.loads(path.read_text())["windows"][target["id"]]["noticed_at"]
    assert abs(first - clock.time()) < 2
    clock.offset += 10
    tick_by_member(fake_trello, board)
    observe(board, clock)
    second = json.loads(path.read_text())["windows"][target["id"]]["noticed_at"]
    assert second - first > 9.5
    assert abs(names(board)[IMPL].expires_at - (second + board.settings.get("fast_window_seconds"))) < 0.001


def test_a_state_file_with_activity_at_records_loads_with_no_window(board, fake_trello, clock):
    target = card(board, fake_trello, IMPL)
    path = board.paths.kankan_dir / "fast-poll.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"cursor": "", "windows": {target["id"]: {
        "kind": "settings", "name": IMPL, "activity_at": clock.time()}}}))  # what earlier versions wrote
    assert fastpoll.windows(board) == []


def test_leaving_the_list_archiving_and_expiry_close_the_window(board, fake_trello, clock):
    prime(board, clock)
    for title in (IMPL, "Review Agents", "Analysis Agents"):
        tick_by_member(fake_trello, board, title)
    observe(board, clock)
    assert set(names(board)) == {IMPL, "Review Agents", "Analysis Agents"}
    fake_trello.user_move(card(board, fake_trello, IMPL)["id"], board.cfg.lists["analysis"])
    fake_trello.user_archive(card(board, fake_trello, "Review Agents")["id"])
    observe(board, clock)
    assert set(names(board)) == {"Analysis Agents"}
    clock.offset += 61
    assert fastpoll.windows(board) == []
    observe(board, clock)
    assert json.loads((board.paths.kankan_dir / "fast-poll.json").read_text())["windows"] == {}


def test_f9_11_window_seconds_zero_clears_windows_and_reads_nothing(board, fake_trello, clock):
    prime(board, clock)
    tick_by_member(fake_trello, board)
    observe(board, clock)
    assert fastpoll.windows(board)
    write_settings(board.main_checkout, {"fast_window_seconds": 0})
    reads = len(activity_reads(fake_trello))
    tick_by_member(fake_trello, board)
    observe(board, clock)
    assert fastpoll.windows(board) == []
    assert len(activity_reads(fake_trello)) == reads
    write_settings(board.main_checkout, {"fast_window_seconds": 30})
    prime_again = len(activity_reads(fake_trello))
    observe(board, clock)  # the cursor was cleared with the windows? it is kept: the earlier ticks are history now
    assert len(activity_reads(fake_trello)) == prime_again + 1
    tick_by_member(fake_trello, board)
    observe(board, clock)
    assert IMPL in names(board)


def test_the_read_is_rate_limited_to_one_per_fast_interval(board, fake_trello, clock):
    prime(board, clock)
    reads = len(activity_reads(fake_trello))
    for _ in range(3):
        fastpoll.observe(board, kankan_cards(board))
    assert len(activity_reads(fake_trello)) == reads
    clock.offset += 3.1
    fastpoll.observe(board, kankan_cards(board))
    assert len(activity_reads(fake_trello)) == reads + 1


def test_a_refusal_marks_unsupported_and_is_tried_again_a_day_later(board, fake_trello, clock):
    prime(board, clock)
    fake_trello.refuse_board_activity = True
    tick_by_member(fake_trello, board)
    observe(board, clock)
    assert fastpoll.windows(board) == []
    state = json.loads((board.paths.kankan_dir / "fast-poll.json").read_text())
    assert state["unsupported"] is not None
    reads = len(activity_reads(fake_trello))
    observe(board, clock)
    assert len(activity_reads(fake_trello)) == reads  # not tried again within the day
    fake_trello.refuse_board_activity = False
    clock.offset += 24 * 3600 + 1
    observe(board, clock)
    assert len(activity_reads(fake_trello)) == reads + 1


def test_a_failure_starts_the_back_off_and_windows_still_expire(board, fake_trello, clock):
    prime(board, clock)
    tick_by_member(fake_trello, board)
    observe(board, clock)
    assert IMPL in names(board)
    fastpoll.failed(board, KankanError(Status.NETWORK_ERROR, "down"))
    fastpoll.failed(board, KankanError(Status.NETWORK_ERROR, "down"))
    assert fastpoll.backing_off(board)
    events = [e for e in __import__("kankan.auditlog", fromlist=["read"]).read(board.paths)
              if e.get("event") == "fast_poll_failed"]
    assert len(events) == 1  # once per episode
    reads = len(activity_reads(fake_trello))
    observe(board, clock)  # inside the back-off: no read
    assert len(activity_reads(fake_trello)) == reads
    clock.offset += 61
    assert fastpoll.windows(board) == []  # expires although no check succeeded meanwhile
    clock.offset += 60
    assert not fastpoll.backing_off(board)


def test_a_malformed_state_file_reads_as_empty(board, fake_trello, clock):
    (board.paths.kankan_dir / "fast-poll.json").write_text("{not json")
    assert fastpoll.windows(board) == []
    (board.paths.kankan_dir / "fast-poll.json").write_text('["a list"]')
    assert fastpoll.windows(board) == []
    prime(board, clock)  # rewritten on the next read


def test_settings_interval_is_fast_inside_a_settings_window_only(board, fake_trello, clock):
    usual = turbo.poll_interval(board, "settings_poll_seconds")
    assert fastpoll.settings_interval(board) == usual
    prime(board, clock)
    tick_by_member(fake_trello, board)
    observe(board, clock)
    assert fastpoll.settings_interval(board) == turbo.poll_interval(board, "fast_poll_seconds")
    fastpoll.failed(board, KankanError(Status.TRELLO_ERROR, "x"))
    assert fastpoll.settings_interval(board) == usual
    clock.offset += 31 + 60
    assert fastpoll.settings_interval(board) == usual


# ------------------------------------------------------------------------------ setting cards through ``poll``

def settle(fake):
    age(fake)  # every card's last activity is older than 10 seconds


def test_f9_1_a_run_of_changes_is_judged_at_the_fast_interval(board, fake_trello, clock):
    boardsettings.poll(board)  # the usual read: places the cursor
    clock.offset += 31
    boardsettings.poll(board)
    assert fastpoll.windows(board) == []
    choose(fake_trello, card(board, fake_trello, IMPL)["id"], "claude", "claude-opus55-high")
    clock.offset += 31
    boardsettings.poll(board)  # noticed at the usual pace: the window opens
    assert IMPL in names(board)
    impl = card(board, fake_trello, IMPL)["id"]
    applied = messages.SETTINGS_APPLIED.split("{", 1)[0]
    reads = len(fake_trello.requests)
    clock.offset += 3.1
    boardsettings.poll(board)  # due after the fast interval, but the change is not 10 s old: not judged yet
    assert len(fake_trello.requests) > reads  # a settings read well inside settings_poll_seconds
    assert 3.1 < board.settings.get("settings_poll_seconds")
    assert not kankan_comments(fake_trello, impl, applied)
    settle(fake_trello)
    clock.offset += 3.1
    boardsettings.poll(board)  # one fast interval later, the change is 10 s old: judged and applied
    assert [c for c in kankan_comments(fake_trello, impl, applied) if "claude-opus55-high" in c]


def test_f9_1_outside_a_window_the_usual_interval_holds(board, fake_trello, clock):
    boardsettings.poll(board)
    reads = len(fake_trello.requests)
    clock.offset += 5
    boardsettings.poll(board)  # 5 s later, no window: not due
    assert len(fake_trello.requests) == reads


def test_f9_2_a_comment_opens_a_window_on_a_setting_card(board, fake_trello, clock):
    boardsettings.poll(board)
    clock.offset += 31
    boardsettings.poll(board)
    fake_trello.user_comment(card(board, fake_trello, "Analysis Agents")["id"], "a remark")
    clock.offset += 31
    boardsettings.poll(board)
    assert "Analysis Agents" in names(board)


def test_f9_2_a_tick_on_partner_agents_opens_a_window_and_a_later_tick_is_judged_fast(project, fake_trello, clock):
    """F§2: `Partner Agents` (and `Team Review Agents`) take the window like the phase cards."""
    up(project, teamreview=["codex-gpt61sol-high"], partners=["claude-haiku55-low"])
    boardsettings.poll(project)
    clock.offset += 31
    boardsettings.poll(project)
    tick_by_member(fake_trello, project, "Partner Agents")
    clock.offset += 31
    boardsettings.poll(project)
    assert names(project)["Partner Agents"].kind == "settings"
    assert fastpoll.settings_interval(project) == turbo.poll_interval(project, "fast_poll_seconds")
    clock.offset += 20
    tick_by_member(fake_trello, project, "Team Review Agents")
    observe(project, clock)
    assert {"Partner Agents", "Team Review Agents"} <= set(names(project))


def test_f9_3_the_window_closes_without_activity(board, fake_trello, clock):
    boardsettings.poll(board)
    clock.offset += 31
    boardsettings.poll(board)
    tick_by_member(fake_trello, board)
    clock.offset += 31
    boardsettings.poll(board)
    assert IMPL in names(board)
    clock.offset += 61
    assert fastpoll.windows(board) == []
    assert fastpoll.settings_interval(board) == turbo.poll_interval(board, "settings_poll_seconds")
    tick_by_member(fake_trello, board)
    clock.offset += 31
    boardsettings.poll(board)
    assert IMPL in names(board)  # a new window


def test_f9_4_kankans_own_changes_open_no_window(board, fake_trello, clock):
    boardsettings.poll(board)
    clock.offset += 31
    up(board, agents=json.loads(json.dumps(AGENTS)))  # kankan's account ticks and comments
    clock.offset += 31
    boardsettings.poll(board)
    assert fastpoll.windows(board) == []


def test_f9_4_a_doctor_retick_of_a_withdrawn_item_opens_no_window(project, fake_trello, clock, isolated_home):
    from kankan import settings_setup
    from tests.test_phase_settings import judge, override_models
    up(project)
    judge(project, fake_trello)
    impl = card(project, fake_trello, IMPL)["id"]
    choose(fake_trello, impl, "claude", "claude-sonnet5-medium")
    judge(project, fake_trello)
    choose(fake_trello, impl, "claude", "claude-opus55-medium")  # ticked, not judged yet
    (project.paths.kankan_dir / "fast-poll.json").unlink(missing_ok=True)
    prime(project, clock)  # the member's ticks are history
    override_models(isolated_home, "claude", {"claude-opus-5-5"})
    settings_setup.ensure(project)  # kankan re-ticks the value in force and comments
    assert ticked(fake_trello, impl, "claude") == ["claude-sonnet5-medium"]
    observe(project, clock)
    assert fastpoll.windows(project) == []


def test_f9_7_description_label_and_comment_edits_open_nothing(board, fake_trello, clock):
    boardsettings.poll(board)
    clock.offset += 31
    boardsettings.poll(board)
    target = card(board, fake_trello, IMPL)
    target["desc"] = "edited"
    fake_trello.user_label(target["id"], board.cfg.labels["hold"])
    comment = fake_trello.user_comment(target["id"], "x")
    clock.offset += 31
    boardsettings.poll(board)  # the comment itself counts: consume it, then edit only
    fastpoll_state = (board.paths.kankan_dir / "fast-poll.json")
    fastpoll_state.unlink()
    boardsettings.poll(board)  # a fresh state: the first read places the cursor
    clock.offset += 31
    fake_trello.user_edit_comment(comment["id"], "edited text")
    target["desc"] = "edited again"
    clock.offset += 31
    boardsettings.poll(board)
    assert fastpoll.windows(board) == []


def test_f9_11_fast_poll_seconds_sets_the_interval_and_the_feature_returns(board, fake_trello, clock):
    boardsettings.poll(board)
    clock.offset += 31
    boardsettings.poll(board)
    write_settings(board.main_checkout, {"fast_poll_seconds": 5, "fast_window_seconds": 0})
    tick_by_member(fake_trello, board)
    clock.offset += 31
    boardsettings.poll(board)
    assert fastpoll.windows(board) == []
    write_settings(board.main_checkout, {"fast_window_seconds": 30})
    tick_by_member(fake_trello, board)
    clock.offset += 31
    boardsettings.poll(board)
    assert IMPL in names(board)
    assert fastpoll.settings_interval(board) == turbo.poll_interval(board, "fast_poll_seconds")


# ------------------------------------------------------------------------------- the card's scenario (F§9 tests 13, 14)

ANALYSIS = "Analysis Agents"


def shown(fake, card_id, harness):
    [checklist] = [c for c in fake.state["checklists"].values() if c["idCard"] == card_id and c["name"] == harness]
    return [(i["name"], i["state"] == "complete") for i in sorted(checklist["checkItems"], key=lambda i: i["pos"])]


def test_f9_13_a_first_change_noticed_late_still_opens_a_window_that_catches_the_next_tick(board, fake_trello, clock):
    """The card's scenario: with the usual pace of 30 s, a member's first change is noticed after the window's own
    duration; the window counts from noticing, so a second tick a moment later is answered within one fast interval."""
    write_settings(board.main_checkout, {"settings_poll_seconds": 30, "fast_window_seconds": 30})
    boardsettings.poll(board)  # the usual read places the cursor
    clock.offset += 31
    boardsettings.poll(board)
    target = card(board, fake_trello, ANALYSIS)["id"]
    tick(fake_trello, target, "claude", None, False)  # the member unticks `opus`
    backdate(fake_trello, 40, board)  # noticed 40 s later, as the usual pace does
    settle(fake_trello)
    clock.offset += 31
    assert boardsettings.poll(board) is None  # judged and answered: the families are offered
    assert ("fable", False) in shown(fake_trello, target, "claude")
    [window] = fastpoll.windows(board)
    assert window.card_id == target and 28 < window.expires_at - clock.time() <= 30.5
    [checklist] = [c for c in fake_trello.state["checklists"].values() if c["idCard"] == target and c["name"] == "claude"]
    [item] = [i for i in checklist["checkItems"] if i["name"] == "sonnet"]
    fake_trello.user_tick_check_item(target, item["id"], True)  # the second tick, 2 s later
    clock.offset += board.settings.get("fast_poll_seconds") + 0.1  # one fast interval
    fastpoll.step(board)
    assert shown(fake_trello, target, "claude")[:3] == [("claude enabled", True), ("sonnet", True), ("55", False)]


def test_f9_14_an_activity_older_than_the_horizon_opens_no_window_and_is_judged_by_the_usual_poll(board, fake_trello, clock):
    boardsettings.poll(board)
    clock.offset += 31
    boardsettings.poll(board)
    impl = card(board, fake_trello, IMPL)["id"]
    choose(fake_trello, impl, "claude", "claude-opus55-high")
    stamp = datetime.now(timezone.utc) - timedelta(seconds=120)
    for actions in fake_trello.state["card_actions"].values():
        for action in actions:
            action["date"] = stamp.strftime("%Y-%m-%dT%H:%M:%S.") + f"{stamp.microsecond // 1000:03d}Z"
    settle(fake_trello)
    clock.offset += 31
    boardsettings.poll(board)
    assert fastpoll.windows(board) == []  # 120 s old: past the 100 s horizon of the default settings
    applied = messages.SETTINGS_APPLIED.split("{", 1)[0]
    assert [c for c in kankan_comments(fake_trello, impl, applied) if "claude-opus55-high" in c]


# ------------------------------------------------------------ the title indicator (fast-poll-indicator F§3, T§5)

REVIEW = "Review Agents"
FIRE = prefix.FAST_POLL


def open_window(project, fake, clock, title=REVIEW):
    """A member's tick on the setting card opens its window, and with it the indicator."""
    prime(project, clock)
    card_id = tick_by_member(fake, project, title)["id"]
    observe(project, clock)
    assert title_of(fake, card_id) == FIRE + title
    return card_id


def expire(project, clock):
    """The windows expire and the next observation cleans up."""
    observe(project, clock, advance=project.settings.get("fast_window_seconds") + 1)
    assert fastpoll.windows(project) == []


def test_ac1_the_indicator_is_added_once_and_removed_at_expiry(board, fake_trello, clock):
    review = open_window(board, fake_trello, clock)
    assert [c["id"] for c in fake_trello.state["cards"].values() if c["name"].startswith(FIRE)] == [review]
    assert [w["name"] for w in diag.fast_poll_windows(board)] == [REVIEW]  # the ordinary name, as status shows it
    first = names(board)[REVIEW].expires_at
    clock.offset += 10
    tick_by_member(fake_trello, board, REVIEW)
    observe(board, clock)
    assert names(board)[REVIEW].expires_at > first
    assert title_of(fake_trello, review) == FIRE + REVIEW
    assert renames(fake_trello, review) == [FIRE + REVIEW]
    assert [w["name"] for w in diag.fast_poll_windows(board)] == [REVIEW]
    expire(board, clock)
    assert title_of(fake_trello, review) == REVIEW
    assert renames(fake_trello, review) == [FIRE + REVIEW, REVIEW]


@pytest.mark.parametrize("how", ["off", "move", "archive"])
def test_ac3_disabling_moving_or_archiving_removes_the_indicator_until_a_new_window(board, fake_trello, clock, how):
    review = open_window(board, fake_trello, clock)
    if how == "off":
        write_settings(board.main_checkout, {"fast_window_seconds": 0})
    elif how == "move":
        fake_trello.user_move(review, board.cfg.lists["analysis"])
    else:
        fake_trello.user_archive(review)
    observe(board, clock)
    assert fastpoll.windows(board) == []
    assert title_of(fake_trello, review) == REVIEW
    if how == "off":
        write_settings(board.main_checkout, {"fast_window_seconds": 30})
    elif how == "move":
        fake_trello.user_move(review, board.cfg.lists["kankan"])
    else:
        fake_trello.state["cards"][review]["closed"] = False
    observe(board, clock)
    assert fastpoll.windows(board) == [] and title_of(fake_trello, review) == REVIEW
    tick_by_member(fake_trello, board, REVIEW)
    observe(board, clock)
    assert title_of(fake_trello, review) == FIRE + REVIEW


def test_ac4_cleanup_keeps_a_saved_title_edit_and_another_prefix(board, fake_trello, clock):
    review = open_window(board, fake_trello, clock)
    workflow_prefix = next(iter(prefix.PREFIXES.values()))
    fake_trello.user_rename(review, f"{FIRE}{workflow_prefix}{REVIEW} (edited)")
    expire(board, clock)
    assert title_of(fake_trello, review) == f"{workflow_prefix}{REVIEW} (edited)"


def test_ac6_a_setting_ticked_under_the_indicator_is_judged_at_the_fast_interval(board, fake_trello, clock):
    boardsettings.poll(board)  # places the cursor
    clock.offset += 31
    boardsettings.poll(board)
    choose(fake_trello, card(board, fake_trello, IMPL)["id"], "claude", "claude-opus55-high")
    clock.offset += 31
    boardsettings.poll(board)  # noticed at the usual pace: the window opens and the title gets the indicator
    impl = card(board, fake_trello, IMPL)["id"]
    assert title_of(fake_trello, impl) == FIRE + IMPL
    assert IMPL in names(board)
    settle(fake_trello)
    clock.offset += 3.1
    boardsettings.poll(board)  # one fast interval later
    applied = messages.SETTINGS_APPLIED.split("{", 1)[0]
    assert [c for c in kankan_comments(fake_trello, impl, applied) if "claude-opus55-high" in c]
    assert not has_error(board, fake_trello, impl)


def test_ac6_adding_and_removing_the_indicator_never_opens_or_extends_a_window(board, fake_trello, clock):
    review = open_window(board, fake_trello, clock)
    expires = names(board)[REVIEW].expires_at
    for _ in range(2):  # the rename moved the card's activity; no observation may count it
        observe(board, clock)
    assert names(board)[REVIEW].expires_at == expires
    expire(board, clock)
    for _ in range(2):
        observe(board, clock)
    assert fastpoll.windows(board) == []
    assert renames(fake_trello, review) == [FIRE + REVIEW, REVIEW]


def test_a_moved_card_awaiting_cleanup_shows_its_ordinary_title(board, fake_trello, clock):
    """Fast-poll-indicator T§4: status and ``kankan task --json`` never show the indicator."""
    review = open_window(board, fake_trello, clock)
    fake_trello.user_move(review, board.cfg.lists["impl"])  # no observation yet: the title keeps the indicator
    assert title_of(fake_trello, review) == FIRE + REVIEW
    dispatcherstate.update(board.paths, lambda state: state.reasons.__setitem__(review, workflow.HOLD))
    [waiting] = [row for phase in diag.status(board)["phases"] if phase["phase"] == "impl" for row in phase["waiting"]
                 if row["card"] == review]
    assert waiting["title"] == REVIEW
    record = Record(card=review, short=board.board.card(review, LIVE).short, stage="impl")
    data = agentcmds.task_data(board, InstanceState(task={"phase": "impl"}), record, downloads=False)
    assert data["title"] == REVIEW
    assert title_of(fake_trello, review) == FIRE + REVIEW  # reading changes nothing


def test_turbo_intervals_do_not_reduce_windows_horizon_or_failure_backoff(board, clock, monkeypatch):
    from kankan import turbo
    write_settings(board.main_checkout, {"fast_poll_seconds": 6, "settings_poll_seconds": 30,
                                         "wait_poll_seconds": 15, "fast_window_seconds": 60})
    active = [True]
    monkeypatch.setattr(turbo, "is_active", lambda project, now=None: active[0])
    assert fastpoll._interval(board) == 2
    assert fastpoll.settings_interval(board) == 10
    assert fastpoll._duration(board) == 60
    assert fastpoll._horizon(board, 60) == 105
    before = clock.time()
    fastpoll.failed(board, KankanError(Status.NETWORK_ERROR, "down"))
    assert fastpoll._load(board)["backoff_until"] == pytest.approx(before + 30, abs=0.1)
    active[0] = False
    assert fastpoll._interval(board) == 6
    assert fastpoll.settings_interval(board) == 30
    assert fastpoll._duration(board) == 60
    assert fastpoll._horizon(board, 60) == 105


def test_effective_interval_tracks_active_idle_and_disabled_states(board, monkeypatch):
    write_settings(board.main_checkout, {"fast_poll_seconds": 6, "settings_poll_seconds": 30,
                                         "turbo_idle_minutes": 30, "turbo_mode": True})
    state = turbo._empty()
    state["last_activity_at"] = 1000.0
    monkeypatch.setattr(turbo, "_load", lambda project: state)
    now = [1000.0]
    monkeypatch.setattr(turbo, "_now_ts", lambda value: now[0])
    assert (fastpoll._interval(board), fastpoll.settings_interval(board)) == (2, 10)
    now[0] += 1800
    assert (fastpoll._interval(board), fastpoll.settings_interval(board)) == (6, 30)
    now[0] = 1000.0
    state["board_enabled"] = False
    assert (fastpoll._interval(board), fastpoll.settings_interval(board)) == (6, 30)
