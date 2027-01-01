"""The pace of a held card's pollers once a fast-poll window opens (trello-power-up T§6.3, T§8.2): a window opened
during an already scheduled wait shortens it, and several held cards share one board read per interval with the
dispatcher. The reply poll's case is in ``test_powerup_presence``."""

import time
from types import SimpleNamespace

import pytest

from kankan import boardreader, clock as kankan_clock, dispatcher, fastpoll, launcher, limit_reassign, qa, screenwatch
from kankan import trello
from kankan.adapters import Classification
from kankan.boardreader import LIVE, max_age
from kankan.cards import Record
from kankan.errors import KankanError, Status
from kankan.refstore import card_ref
from tests.helpers import write_settings
from tests.launcher_fakes import make_launcher, release
from tests.test_fastpoll import board, clock, project  # noqa: F401 (fixtures)

PLUGIN = "kankan-test-powerup"


@pytest.fixture
def ticks(monkeypatch):
    """The monotonic time of the held-card pollers alone, set by the test: the request pacing and the deadlines of
    the Trello client keep the real one, which must go on advancing."""
    now = [100.0]
    stub = SimpleNamespace(**vars(kankan_clock))
    stub.monotonic = lambda: now[0]
    for module in (launcher, limit_reassign, screenwatch):
        monkeypatch.setattr(module, "clock", stub)
    return now


@pytest.fixture
def holding(board, fake_trello, ticks):
    """``holding(name)``: a launcher of ``name`` that holds an implementation card of its own, and the card's
    record."""
    write_settings(board.main_checkout, {"fast_poll_power_up_id": PLUGIN, "turbo_mode": "no",
                                         "wait_poll_seconds": 30, "fast_poll_seconds": 3})
    made = []

    def make(name):
        held = make_launcher(board, name, state="working")
        made.append(held)
        target = fake_trello.add_card(board.cfg.lists["impl"], f"Task of {name}")
        record = Record(card=target["id"], short=target["shortLink"], stage="impl", holder=name,
                        session=held.held_lease.session)
        board.refs.create(card_ref(target["id"]), board.refs.write_blob(record.to_dict()))
        held.task = {"id": f"task-{name}", "card": target["id"], "kind": "task", "phase": "impl"}
        return held, record

    yield make
    for held in made:
        release(board, held)


def open_windows(board, fake_trello, clock, *held):
    for item in held:
        fake_trello.set_card_plugin_data(item.task["card"], PLUGIN, {"presenceAt": clock.time() * 1000})
    fastpoll.observe(board, board.board.snapshot(LIVE))
    assert {window.card_id for window in fastpoll.windows(board)} == {item.task["card"] for item in held}
    assert not fastpoll.needs_dispatcher_cycle(board)  # held cards are their launchers' business


def board_check(held, record, patch, reached):
    def snapshot(fresh):
        reached.append(fresh)
        raise KankanError(Status.TRELLO_ERROR, "the poll went past its schedule")

    patch.setattr(held.project.board, "snapshot", snapshot)
    held.board_check()


def keys_poll(held, record, patch, reached):
    def card(card_id, fresh):
        reached.append(fresh)

    patch.setattr(held.project.board, "card", card)
    screenwatch._keys_poll(held, {})


def reassign_poll(held, record, patch, reached):
    patch.setattr(limit_reassign, "_poll", lambda *args: reached.append(None))
    limit_reassign.poll(held, Classification("unknown"))


def resume_retry(held, record, patch, reached):
    """A whole launcher step, since the retry's schedule is checked there; ``resume_question`` stays real, so that it
    schedules the next retry."""
    def resume(*args):
        reached.append(None)
        return "retry"

    held.qa_resume_record = record
    patch.setattr(qa, "resume", resume)
    patch.setattr(held, "board_check", lambda: None)  # it has its own schedule, checked above
    patch.setattr(held, "fallback_duties", lambda: None)
    assert held.step() is False


@pytest.mark.parametrize("poll,last,following,freshness", [
    (board_check, "last_board_check", "next_board_check", max_age(3)),
    (resume_retry, "last_comment_poll", "next_comment_poll", None),
    (keys_poll, "last_keys_poll", "next_keys_poll", max_age(3)),
    (reassign_poll, "last_reassign_poll", "next_reassign_poll", None),
], ids=["board_check", "qa_resume_record", "screenwatch_keys", "limit_reassign"])
def test_window_opened_during_a_scheduled_wait_shortens_it(board, fake_trello, clock, ticks, holding, monkeypatch,
                                                           poll, last, following, freshness):
    held, record = holding("impl-claude-1")
    setattr(held, last, 100.0)
    setattr(held, following, 130.0)
    reached = []

    def run(now):
        ticks[0] = now
        with monkeypatch.context() as patch:
            poll(held, record, patch, reached)

    run(104.0)
    assert reached == []  # without a window the ordinary wait stands
    open_windows(board, fake_trello, clock, held)
    run(104.0)  # the fast interval has already passed since the last poll
    assert reached == [freshness]
    assert getattr(held, following) == 107.0
    run(106.0)
    assert reached == [freshness]
    run(107.0)
    assert reached == [freshness] * 2
    assert getattr(held, following) == 110.0


def test_held_cards_and_the_dispatcher_share_one_board_read_per_interval(board, fake_trello, clock, ticks, holding,
                                                                          monkeypatch):
    first, _ = holding("impl-claude-1")
    second, _ = holding("impl-claude-2")
    # the board reader's cache is the subject here, and its age runs on a wall clock only the test advances, so that a
    # slow machine cannot age a read out within an interval
    monkeypatch.delenv("KANKAN_TEST_NO_CACHE", raising=False)
    wall = [time.time()]
    monkeypatch.setattr(clock, "time", lambda: wall[0])
    monkeypatch.setattr(boardreader, "time", clock)
    monkeypatch.setattr(trello, "time", clock)
    open_windows(board, fake_trello, clock, first, second)
    actor = dispatcher.occupy_lease(board)
    asked = []
    snapshot = board.board.snapshot

    def spy(fresh):
        asked.append(fresh)
        return snapshot(fresh)

    monkeypatch.setattr(board.board, "snapshot", spy)
    pollers = [lambda: dispatcher._fast_step(board, actor), first.board_check, second.board_check]

    def interval(order):
        """Every poller once, 4 s after the last time; returns the board reads sent."""
        ticks[0] += 4
        wall[0] += 4
        fake_trello.pass_time(4)
        before = len(fake_trello.request_params)
        for poller in order:
            seen = len(asked)
            poller()
            assert max_age(3) in asked[seen:]
        return [params for method, path, params in fake_trello.request_params[before:]
                if method == "GET" and path == f"/1/boards/{board.cfg.board_id}" and "cards" in params]

    for _ in range(2):  # the first polls write the title prefixes, and a write makes the next read fetch again
        interval(pollers)
    for turn in range(len(pollers)):  # each poller in turn is the one that finds the cached read too old
        assert len(interval(pollers[turn:] + pollers[:turn])) == 1
    assert len(fastpoll.windows(board)) == 2
