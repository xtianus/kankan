"""Fast-poll windows on setting and control cards (fast-poll T§3–§4, F§9 tests 1–4, 7, 8, 11): observation of a board
member's activity, the window state and its closing, the back-off, and the settings read at the fast interval."""

import json
import time as real_time

import pytest

from kankan import boardsettings, fastpoll, messages
from kankan.boardreader import LIVE
from kankan.errors import KankanError, Status
from tests.helpers import write_settings
from tests.test_phase_settings import AGENTS, IMPL, age, card, choose, kankan_comments, tick, ticked, up  # noqa: F401
from tests.test_phase_settings import project  # noqa: F401  (the fixture)


class Clock:
    """The wall clock of ``fastpoll`` (and ``boardsettings``): the real time plus an offset the test advances, so that
    the fake's action dates and response dates (real time) stay consistent with it."""

    def __init__(self) -> None:
        self.offset = 0.0

    def time(self) -> float:
        return real_time.time() + self.offset


@pytest.fixture
def clock(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(fastpoll, "time", clock)
    monkeypatch.setattr(boardsettings, "time", clock)
    return clock


@pytest.fixture
def board(project, fake_trello, clock):
    """A board with the five phase setting cards created by ``up`` (kankan's own account ticks the seeds)."""
    up(project)
    return project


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
    [checklist] = [c for c in fake.state["checklists"].values() if c["idCard"] == target["id"]][:1]
    item = checklist["checkItems"][0]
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


def test_f9_8_other_cards_never_have_a_window(board, fake_trello, clock):
    prime(board, clock)
    kankan_list = board.cfg.lists["kankan"]
    other = fake_trello.add_card(board.cfg.lists["analysis"], "a task card")
    fake_trello.user_comment(other["id"], "hello")
    alerts = fake_trello.add_card(kankan_list, "Alerts")
    fake_trello.user_comment(alerts["id"], "hello")
    question = fake_trello.add_card(board.cfg.lists["analysis"], "a question")
    fake_trello.state["cards"][question["id"]]["idLabels"].append(board.cfg.labels["question"])
    fake_trello.user_comment(question["id"], "why?")
    observe(board, clock)
    assert fastpoll.windows(board) == []


def test_activity_older_than_the_window_opens_nothing(board, fake_trello, clock):
    prime(board, clock)
    tick_by_member(fake_trello, board)
    backdate(fake_trello, 60, board)  # noticed 60 s after it happened, with a window of 30 s
    observe(board, clock)
    assert fastpoll.windows(board) == []


def test_activity_age_comes_from_the_response_date(board, fake_trello, clock):
    prime(board, clock)
    tick_by_member(fake_trello, board)
    backdate(fake_trello, 10, board)
    observe(board, clock)
    left = names(board)[IMPL].expires_at - clock.time()
    assert 17 < left < 21.5  # 30 s from the activity, which was 10 s old (the Date header has whole seconds)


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
    clock.offset += 31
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
    clock.offset += 31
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
    usual = board.settings.get("settings_poll_seconds")
    assert fastpoll.settings_interval(board) == usual
    prime(board, clock)
    tick_by_member(fake_trello, board)
    observe(board, clock)
    assert fastpoll.settings_interval(board) == board.settings.get("fast_poll_seconds")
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
    assert fastpoll.settings_interval(project) == project.settings.get("fast_poll_seconds")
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
    clock.offset += 31
    assert fastpoll.windows(board) == []
    assert fastpoll.settings_interval(board) == board.settings.get("settings_poll_seconds")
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
    assert fastpoll.settings_interval(board) == 5
