"""The comment log and ``new_comments`` (board reader technical §28.7). Comment points are dates; the fake gives
comment IDs of one second out of creation order, so no test passes by comparing IDs."""
import time

import pytest

from kankan import boardreader
from kankan.boardreader import LIVE, BoardReader, max_age
from kankan.errors import KankanError
from kankan.trello import TrelloClient
from tests.fakes.fake_trello import KEY, TOKEN


@pytest.fixture
def env(fake_trello, tmp_path, monkeypatch):
    monkeypatch.delenv("KANKAN_TEST_NO_CACHE", raising=False)
    fake = fake_trello
    fake.shuffled_comment_ids = True
    board = fake.add_board()
    lst = fake.add_list(board["id"], "Q&A")
    card = fake.add_card(lst["id"], "a")
    other = fake.add_card(lst["id"], "b")
    client = TrelloClient(KEY, TOKEN, base_url=fake.url, timeout=2)
    reader = BoardReader(tmp_path / "kankan", client, board["id"])
    client.on_write = reader.on_write
    return fake, client, reader, card, other


def board_comment_reads(fake):
    return sum(1 for m, p in fake.requests if m == "GET" and p.startswith("/1/boards/") and p.endswith("/actions"))


def card_comment_reads(fake):
    """Requests that read a card's comments: M2, or C1 with the nested comments (board-reads T§6.3)."""
    return sum(1 for m, p in fake.requests if m == "GET" and p.startswith("/1/cards/")
               and (p.endswith("/actions") or p.count("/") == 3))


@pytest.fixture
def small_page(monkeypatch):
    """A log page of one comment: the log starts at the board's newest comment, as a board with more than a page of
    comments does, so the cards outside the log are reachable with a few comments."""
    monkeypatch.setattr(boardreader, "LOG_PAGE", 1)


def ids(comments):
    return [c.id for c in comments]


def test_log_start_sets_cursor_and_horizon(env, small_page):
    fake, _, reader, card, _ = env
    old = fake.user_comment(card["id"], "old")
    comments, point = reader.new_comments(card["id"], old["date"], LIVE)
    assert comments == [] and point == old["date"]
    log = reader._load("log").payload
    assert log["cursor"] == old["date"] == log["horizon"]


def test_log_start_keeps_a_page_with_the_whole_history(env):
    """board-reads T§6.1: fewer comments than a page are the board's whole history: the horizon is ``ORIGIN``."""
    fake, _, reader, card, other = env
    made = [fake.user_comment(c["id"], f"m{i}") for i, c in enumerate([card, other] * 5)]
    reader.new_comments(card["id"], "", LIVE)
    log = reader._load("log").payload
    assert log["horizon"] == "origin" and log["cursor"] == made[-1]["date"]
    assert sorted(a["id"] for a in log["entries"]) == sorted(m["id"] for m in made)


def test_log_start_full_page_horizon_is_its_oldest_date(env, monkeypatch):
    fake, _, reader, card, _ = env
    monkeypatch.setattr(boardreader, "LOG_PAGE", 4)
    made = [fake.user_comment(card["id"], f"m{i}") for i in range(6)]
    reader.new_comments(card["id"], made[-1]["date"], LIVE)
    log = reader._load("log").payload
    assert log["horizon"] == made[2]["date"] and len(log["entries"]) == 4


def test_waiting_card_inside_the_start_window_needs_no_card_read(env):
    """board-reads F§4 test 10: the first request keeps the latest comments, so an agent whose last seen reply is
    among them gets its new replies from the log."""
    fake, _, reader, card, other = env
    seen = fake.user_comment(card["id"], "seen")
    for i in range(20):
        fake.user_comment(other["id"], f"o{i}")
    new = fake.user_comment(card["id"], "new reply")
    comments, point = reader.new_comments(card["id"], seen["date"], LIVE)
    assert ids(comments) == [new["id"]] and point >= new["date"] and card_comment_reads(fake) == 0


def test_log_start_empty_board_origin(env):
    _, _, reader, card, _ = env
    comments, point = reader.new_comments(card["id"], "", LIVE)
    assert comments == [] and point == "" and reader._load("log").payload["horizon"] == "origin"


def test_origin_serves_empty_after_without_card_read(env):
    fake, _, reader, card, _ = env
    reader.new_comments(card["id"], "", LIVE)
    for _ in range(3):
        reader.new_comments(card["id"], "", LIVE)
    new = fake.user_comment(card["id"], "first ever")
    comments, point = reader.new_comments(card["id"], "", LIVE)
    assert ids(comments) == [new["id"]] and point == new["date"] and card_comment_reads(fake) == 0


def test_refresh_since_exclusive_and_ordered_by_date(env):
    fake, _, reader, card, other = env
    first = fake.user_comment(card["id"], "first")
    _, point = reader.new_comments(card["id"], first["date"], LIVE)
    made = [fake.user_comment(card["id"], f"m{i}") for i in range(6)]
    fake.user_comment(other["id"], "other card")
    comments, point = reader.new_comments(card["id"], point, LIVE)
    assert ids(comments) == [m["id"] for m in made] and point > made[-1]["date"]


def test_refresh_pages_full_pages(env, monkeypatch):
    fake, _, reader, card, _ = env
    monkeypatch.setattr(boardreader, "LOG_PAGE", 2)
    start = fake.user_comment(card["id"], "start")
    _, point = reader.new_comments(card["id"], start["date"], LIVE)
    made = [fake.user_comment(card["id"], f"m{i}") for i in range(5)]
    comments, _ = reader.new_comments(card["id"], point, LIVE)
    assert ids(comments) == [m["id"] for m in made]


def test_no_new_comment_advances_send_time_only(env):
    fake, _, reader, card, _ = env
    start = fake.user_comment(card["id"], "start")
    reader.new_comments(card["id"], start["date"], LIVE)
    first = reader._load("log")
    time.sleep(0.01)
    reader.new_comments(card["id"], start["date"], LIVE)
    second = reader._load("log")
    assert second.payload["cursor"] == first.payload["cursor"] and second.sent_at > first.sent_at


def test_served_from_cached_log(env):
    fake, _, reader, card, _ = env
    start = fake.user_comment(card["id"], "start")
    reader.new_comments(card["id"], start["date"], max_age(60))
    reader.new_comments(card["id"], start["date"], max_age(60))
    assert board_comment_reads(fake) == 1


def test_serving_point_never_below_after(env):
    """A caller whose previous call used the card read is ahead of the log: it is not moved back and gets no
    comment twice."""
    fake, _, reader, card, _ = env
    start = fake.user_comment(card["id"], "start")
    reader.new_comments(card["id"], start["date"], LIVE)  # the log's cursor is ``start``
    later = fake.user_comment(card["id"], "later")
    comments, point = reader.new_comments(card["id"], later["date"], max_age(60))  # served by the stale log
    assert comments == [] and point == later["date"]


def test_fallback_for_after_older_than_horizon(env, small_page):
    fake, _, reader, card, _ = env
    before = fake.user_comment(card["id"], "before the log")
    missed = fake.user_comment(card["id"], "missed")
    reader.new_comments(card["id"], missed["date"], LIVE)  # log starts at ``missed``
    comments, point = reader.new_comments(card["id"], before["date"], LIVE)
    assert ids(comments) == [missed["id"]] and point == missed["date"] and card_comment_reads(fake) == 1


def test_fallback_card_without_new_comment_gets_servable_point(env, small_page):
    fake, _, reader, card, other = env
    fake.user_comment(other["id"], "elsewhere")
    comments, point = reader.new_comments(card["id"], "", LIVE)  # empty after, horizon not origin: card read
    assert comments == [] and point == reader._load("log").payload["cursor"]
    reader.new_comments(card["id"], point, LIVE)
    assert card_comment_reads(fake) == 1  # served by the log from then on


def test_fallback_comment_between_log_and_card_read_covered(env, monkeypatch, small_page):
    fake, client, reader, card, other = env
    fake.user_comment(other["id"], "elsewhere")
    original = client.read_card
    late = {}

    def card_read(card_id, comments=False, **kw):
        late["c"] = fake.user_comment(card["id"], "arrived between the reads")
        return original(card_id, comments, **kw)
    monkeypatch.setattr(client, "read_card", card_read)
    comments, point = reader.new_comments(card["id"], "", LIVE)
    assert ids(comments) == [late["c"]["id"]] and point == late["c"]["date"]
    monkeypatch.setattr(client, "read_card", original)
    again, _ = reader.new_comments(card["id"], point, LIVE)
    assert again == []  # never given twice


def test_pruning_moves_horizon_and_keeps_the_newest_page(env, monkeypatch):
    """board-reads T§6.1: an entry older than a day is dropped only outside the newest page."""
    fake, _, reader, card, _ = env
    monkeypatch.setattr(boardreader, "LOG_PAGE", 2)
    start = fake.user_comment(card["id"], "start")
    _, point = reader.new_comments(card["id"], start["date"], LIVE)
    old = fake.user_comment(card["id"], "old")
    newer = fake.user_comment(card["id"], "newer")
    newest = fake.user_comment(card["id"], "newest")
    reader.new_comments(card["id"], point, LIVE)
    later = time.time() + 2 * 86400
    monkeypatch.setattr(boardreader.time, "time", lambda: later)
    reader.new_comments(card["id"], point, LIVE)
    log = reader._load("log").payload
    assert [a["id"] for a in log["entries"]] == [newer["id"], newest["id"]] and log["horizon"] == old["date"]


def test_quiet_board_keeps_the_start_window(env, monkeypatch):
    fake, _, reader, card, _ = env
    made = [fake.user_comment(card["id"], f"m{i}") for i in range(3)]
    reader.new_comments(card["id"], "", LIVE)
    later = time.time() + 2 * 86400
    monkeypatch.setattr(boardreader.time, "time", lambda: later)
    reader.new_comments(card["id"], "", LIVE)
    log = reader._load("log").payload
    assert [a["id"] for a in log["entries"]] == [m["id"] for m in made] and log["horizon"] == "origin"


def test_polled_card_never_falls_behind_horizon(env, monkeypatch):
    fake, _, reader, card, other = env
    fake.user_comment(other["id"], "x")
    _, point = reader.new_comments(card["id"], "", LIVE)
    fake.user_comment(other["id"], "y")
    _, point = reader.new_comments(card["id"], point, LIVE)
    later = time.time() + 2 * 86400
    monkeypatch.setattr(boardreader.time, "time", lambda: later)
    reads = card_comment_reads(fake)
    reader.new_comments(card["id"], point, LIVE)
    assert card_comment_reads(fake) == reads


def test_card_unpolled_24h_costs_one_card_read(env, monkeypatch, small_page):
    fake, _, reader, card, other = env
    fake.user_comment(other["id"], "x")
    _, stale_point = reader.new_comments(card["id"], "", LIVE)
    fake.user_comment(other["id"], "y")
    reader.new_comments(other["id"], stale_point, LIVE)
    fake.user_comment(other["id"], "z")  # the newest page (one entry) is never pruned
    later = time.time() + 2 * 86400
    monkeypatch.setattr(boardreader.time, "time", lambda: later)
    reader.new_comments(other["id"], stale_point, LIVE)  # prunes "y": the horizon passes ``stale_point``
    reads = card_comment_reads(fake)
    reader.new_comments(card["id"], stale_point, LIVE)
    assert card_comment_reads(fake) == reads + 1


def test_edit_and_delete_not_reflected_in_log(env):
    fake, _, reader, card, _ = env
    start = fake.user_comment(card["id"], "start")
    _, point = reader.new_comments(card["id"], start["date"], LIVE)
    made = fake.user_comment(card["id"], "original")
    comments, _ = reader.new_comments(card["id"], point, LIVE)
    fake.user_edit_comment(made["id"], "edited")
    again, _ = reader.new_comments(card["id"], point, LIVE)
    assert [c.text for c in again] == ["original"] and ids(again) == ids(comments)


def test_comment_post_marks_log(env):
    fake, client, reader, card, _ = env
    start = fake.user_comment(card["id"], "start")
    _, point = reader.new_comments(card["id"], start["date"], max_age(60))
    client.add_comment(card["id"], "by kankan", "op-1")
    comments, _ = reader.new_comments(card["id"], point, max_age(60))
    assert len(comments) == 1 and comments[0].text.startswith("by kankan")  # the log was marked, not served stale


def test_m7_unsupported_falls_back_to_card_reads(env):
    fake, _, reader, card, _ = env
    fake.inject("GET", r"^/1/boards/[^/]+/actions$", "404", times=100)
    made = fake.user_comment(card["id"], "x")
    comments, point = reader.new_comments(card["id"], "", LIVE)
    assert ids(comments) == [made["id"]] and point == made["date"] and card_comment_reads(fake) == 1


def test_m7_transient_error_fails_and_retries(env):
    fake, client, reader, card, _ = env
    client.budget = 0.5
    fake.inject("GET", r"^/1/boards/[^/]+/actions$", "500", times=100)
    with pytest.raises(KankanError):
        reader.new_comments(card["id"], "", LIVE)
    fake.faults.clear()
    assert reader.new_comments(card["id"], "", LIVE)[0] == []


def test_m7_unsupported_probed_once_a_day(env):
    fake, _, reader, card, _ = env
    fake.inject("GET", r"^/1/boards/[^/]+/actions$", "404", times=100)
    reader.new_comments(card["id"], "", LIVE)
    reader.new_comments(card["id"], "", LIVE)
    assert board_comment_reads(fake) == 1


def test_outside_the_log_one_card_read_fills_the_thread(env, small_page):
    """board-reads T§6.3: a card outside the log is served by one nested card read, which stores both units."""
    fake, _, reader, card, other = env
    older = fake.user_comment(card["id"], "older")
    reply = fake.user_comment(card["id"], "reply")
    fake.user_comment(other["id"], "newest")
    comments, point = reader.new_comments(card["id"], older["date"], max_age(60))
    assert ids(comments) == [reply["id"]] and card_comment_reads(fake) == 1
    assert ids(reader.thread(card["id"], max_age(60))) == [older["id"], reply["id"]]
    assert reader.card(card["id"], max_age(60)).id == card["id"] and card_comment_reads(fake) == 1


def test_outside_the_log_cached_thread_older_than_the_log_stops_at_its_newest(env, small_page):
    """A thread older than the log does not advance the point to the log's cursor; the next poll reads again, and a
    reply between two polls is delivered exactly once."""
    fake, _, reader, card, other = env
    first = fake.user_comment(card["id"], "first")
    reader.thread(card["id"], LIVE)  # the thread unit, older than the log read below
    time.sleep(0.01)
    reply = fake.user_comment(card["id"], "reply")
    fake.user_comment(other["id"], "newest")
    reader.new_comments(other["id"], "", LIVE)  # starts the log: horizon after ``first``
    comments, point = reader.new_comments(card["id"], "", max_age(60))
    assert ids(comments) == [first["id"]] and point == first["date"]  # the cached thread, not past its newest
    seen = list(ids(comments))
    comments, point = reader.new_comments(card["id"], point, LIVE)
    seen += ids(comments)
    comments, _ = reader.new_comments(card["id"], point, LIVE)
    seen += ids(comments)
    assert seen == [first["id"], reply["id"]]


def test_outside_the_log_thread_read_during_the_log_read_stops_at_its_newest(env, small_page, monkeypatch):
    """Review 3: another process stores the card's thread after the log read started but before its request reached
    Trello, and a reply then arrives with a newer comment elsewhere. The thread does not cover the log's cursor, so
    the point stops at its newest comment and the next poll delivers the reply exactly once."""
    fake, client, reader, card, other = env
    first = fake.user_comment(card["id"], "first")
    fake.user_comment(other["id"], "older elsewhere")
    second = BoardReader(reader.state_dir, client, reader.board_id)
    original = client.read_board_comments
    replies = []

    def overlapped(*args, **kwargs):
        if not replies:
            second.thread(card["id"], LIVE)  # stored with a send time after the log read's
            replies.append(fake.user_comment(card["id"], "reply"))
            fake.user_comment(other["id"], "newest")
        return original(*args, **kwargs)
    monkeypatch.setattr(client, "read_board_comments", overlapped)
    seen, point = [], first["date"]
    for fresh in (max_age(60), LIVE, LIVE):
        comments, point = reader.new_comments(card["id"], point, fresh)
        seen += ids(comments)
    assert seen == [replies[0]["id"]]


def test_outside_the_log_full_nested_page_continues_from_after(env, small_page, monkeypatch):
    fake, client, reader, card, other = env
    monkeypatch.setattr(boardreader, "NESTED_COMMENTS_MAX", 3)
    original = client.read_card

    def limited(card_id, comments=False, **kw):  # a nested page of 3, as a card of 1000 comments has on Trello
        read = original(card_id, comments, **kw)
        if comments and isinstance(read.payload, dict):
            return type(read)(dict(read.payload, actions=read.payload["actions"][:3]), read.sent_at,
                              read.response_date, read.refused)
        return read
    monkeypatch.setattr(client, "read_card", limited)
    seen = fake.user_comment(card["id"], "seen")
    made = [fake.user_comment(card["id"], f"m{i}") for i in range(5)]
    fake.user_comment(other["id"], "newest")
    comments, _ = reader.new_comments(card["id"], seen["date"], max_age(60))
    assert ids(comments) == [m["id"] for m in made]
    assert reader._load(f"thread:{card['id']}") is None  # the suffix answers this call only


def test_outside_the_log_full_nested_page_reads_only_the_comments_below_it(env, small_page, monkeypatch):
    """board-reads T§6.3 (review 1): the M2 continuation starts below the nested page, so a full M2 page never
    repeats the nested comments: one card read and one comment read."""
    from kankan import trello
    fake, client, reader, card, other = env
    monkeypatch.setattr(boardreader, "NESTED_COMMENTS_MAX", 3)
    monkeypatch.setattr(trello, "COMMENT_PAGE", 4)  # the boundary comment is read again: 3 of a page of 4
    original = client.read_card

    def limited(card_id, comments=False, **kw):  # a nested page of 3, as a card of 1000 comments has on Trello
        read = original(card_id, comments, **kw)
        if comments and isinstance(read.payload, dict):
            return type(read)(dict(read.payload, actions=read.payload["actions"][:3]), read.sent_at,
                              read.response_date, read.refused)
        return read
    monkeypatch.setattr(client, "read_card", limited)
    seen = fake.user_comment(card["id"], "seen")
    made = [fake.user_comment(card["id"], f"m{i}") for i in range(5)]
    fake.user_comment(other["id"], "newest")
    before = card_comment_reads(fake)
    comments, _ = reader.new_comments(card["id"], seen["date"], max_age(60))
    assert ids(comments) == [m["id"] for m in made]
    assert card_comment_reads(fake) - before == 2  # C1 with the newest 3, M2 with the 2 below them
    m2 = [q for m, p, q in fake.request_params if p.endswith(f"/cards/{card['id']}/actions")]
    assert len(m2) == 1 and m2[0].get("before") and m2[0].get("since")
