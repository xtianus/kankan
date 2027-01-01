"""Threads, members, the token's member, card creators and the always-live reads (board reader technical §28.2)."""
import json
import time

import pytest

from kankan.boardreader import LIVE, NESTED_COMMENTS, BoardReader, max_age
from kankan.errors import KankanError
from kankan.trello import PluginData, TrelloClient, WriteEffect
from tests.fakes.fake_trello import KEY, TOKEN


@pytest.fixture
def env(fake_trello, tmp_path, monkeypatch):
    monkeypatch.delenv("KANKAN_TEST_NO_CACHE", raising=False)
    fake = fake_trello
    board = fake.add_board()
    backlog = fake.add_list(board["id"], "Backlog")
    card = fake.add_card(backlog["id"], "c")
    client = TrelloClient(KEY, TOKEN, base_url=fake.url, timeout=2)
    reader = BoardReader(tmp_path / "kankan", client, board["id"])
    client.on_write = reader.on_write
    return fake, client, reader, board, card


def gets(fake, needle):
    return sum(1 for method, path in fake.requests if method == "GET" and needle in path)


def test_thread_cached_and_ordered_by_date(env):
    fake, _, reader, _, card = env
    fake.shuffled_comment_ids = True
    made = [fake.user_comment(card["id"], f"m{i}") for i in range(5)]
    assert [c.id for c in reader.thread(card["id"], max_age(60))] == [m["id"] for m in made]
    reader.thread(card["id"], max_age(60))
    assert fake.request_count == 1  # one card read with the nested comments


@pytest.mark.parametrize("write", ["post", "delete"])
def test_thread_marked_by_comment_post_and_delete(env, write):
    fake, client, reader, _, card = env
    first = fake.user_comment(card["id"], "first")
    reader.thread(card["id"], max_age(60))
    if write == "post":
        client.add_comment(card["id"], "kankan", "op-1")
    else:
        client.delete_comment(card["id"], first["id"])
    texts = [c.text for c in reader.thread(card["id"], max_age(60))]
    assert ("first" in texts) == (write == "post") and any("kankan" in t for t in texts) == (write == "post")


def test_members_and_admins_cached(env):
    fake, _, reader, _, _ = env
    assert {m[0] for m in reader.members(max_age(60))} == {fake.owner["id"], fake.me["id"]}
    assert [a[0] for a in reader.admins(max_age(60))] == [fake.owner["id"]]
    assert fake.member_reads() == 1


def test_me_cached_per_token_and_live_replaces(env):
    fake, _, reader, _, _ = env
    assert reader.me(max_age(3600))["id"] == fake.me["id"]
    reader.me(max_age(3600))
    assert gets(fake, "/members/me") == 1
    reader.me(LIVE)
    assert gets(fake, "/members/me") == 2


def test_me_live_after_revoked_credentials(env, tmp_path):
    fake, _, reader, board, _ = env
    reader.me(max_age(3600))
    other = TrelloClient(KEY, "revoked" + "0" * 57, base_url=fake.url, timeout=2)
    revoked = BoardReader(tmp_path / "kankan", other, board["id"])
    with pytest.raises(KankanError):
        revoked.me(LIVE)
    with pytest.raises(KankanError):
        revoked.me(max_age(3600))  # another token never gets the kept member


def test_card_creator_cached_forever(env):
    fake, _, reader, _, card = env
    assert reader.card_creator(card["id"]) == reader.card_creator(card["id"])
    assert gets(fake, "/actions") == 1


def test_always_live_reads_never_stored(env, tmp_path):
    fake, _, reader, board, card = env
    for _ in range(2):
        reader.closed_cards()
        reader.board_payload()
        reader.card_place(card["id"])
        reader.board_info(board["shortLink"])
        reader.member("boardowner")
    assert gets(fake, "/cards/closed") == 2 and gets(fake, f"/cards/{card['id']}") == 2
    assert not (tmp_path / "kankan" / "board-cache" / "board.json").exists()


# ---------------------------------------------------------------- board-reads T§2, T§3: the card and its comments
def requests_since(fake, before):
    return fake.request_count - before


def comments(fake, card, n, **kwargs):
    return [fake.user_comment(card["id"], f"m{i}", **kwargs) for i in range(n)]


def test_card_thread_one_request_for_both(env):
    """F§4 tests 1 and 2: neither kept, the card and 10 comments cost one request; both kept, none."""
    fake, _, reader, _, card = env
    made = comments(fake, card, 10)
    got, thread = reader.card_thread(card["id"], max_age(60))
    assert got.id == card["id"] and [c.id for c in thread] == [m["id"] for m in made]
    assert fake.request_count == 1
    assert reader.card_thread(card["id"], max_age(60))[1] == thread and fake.request_count == 1


@pytest.mark.parametrize("kept", ["card", "thread"])
def test_card_thread_one_unit_kept_costs_one_request(env, kept):
    """F§4 test 2: with one unit kept, one request; a cached unit is never combined with a fetched one."""
    fake, _, reader, _, card = env
    comments(fake, card, 2)
    reader.card_thread(card["id"], max_age(60))
    (reader._cache / ("threads" if kept == "card" else "cards") / f"{card['id']}.json").unlink()
    before = fake.request_count
    got, thread = reader.card_thread(card["id"], max_age(60))
    assert got.id == card["id"] and len(thread) == 2 and requests_since(fake, before) == 1


def test_card_thread_live_always_requests(env):
    fake, _, reader, _, card = env
    reader.card_thread(card["id"], max_age(60))
    reader.card_thread(card["id"], LIVE)
    assert fake.request_count == 2


def test_card_and_thread_fill_each_other(env):
    """F§4 test 3: after a card read, the thread at that age needs no request, and the other way round; a live read
    sends one."""
    fake, _, reader, _, card = env
    comments(fake, card, 3)
    reader.card(card["id"], max_age(60))
    assert len(reader.thread(card["id"], max_age(60))) == 3 and fake.request_count == 1
    reader.thread(card["id"], LIVE)
    assert fake.request_count == 2
    other = fake.add_card(card["idList"], "other")
    reader.thread(other["id"], max_age(60))
    assert reader.card(other["id"], max_age(60)).id == other["id"] and fake.request_count == 3
    reader.card(other["id"], LIVE)
    assert fake.request_count == 4


def test_stored_card_unit_has_no_actions(env):
    fake, _, reader, _, card = env
    comments(fake, card, 2)
    reader.card(card["id"], LIVE)
    assert "actions" not in reader._load(f"card:{card['id']}").payload
    assert len(reader._load(f"thread:{card['id']}").payload) == 2


@pytest.mark.parametrize("refused", [False, True])
def test_deleted_card_same_result_with_and_without_the_capability(env, refused):
    """F§2.5: ``card_thread`` gives ``(None, [])``; ``thread`` and ``new_comments`` raise M2's 404, as before."""
    from kankan.errors import KankanError
    fake, _, reader, _, card = env
    if refused:
        reader._refuse(NESTED_COMMENTS)
    gone = "5f00000000000000000fffff"
    assert reader.card_thread(gone, max_age(60)) == (None, [])
    for read in (lambda: reader.thread(gone, max_age(60)), lambda: reader._thread_after(gone, "", max_age(60))):
        with pytest.raises(KankanError) as err:
            read()
        assert (err.value.data or {}).get("status") == 404
    assert reader._capable(NESTED_COMMENTS) != refused


def test_card_thread_short_link(env):
    fake, _, reader, _, card = env
    comments(fake, card, 2)
    got, thread = reader.card_thread(card["shortLink"], max_age(60))
    assert got.id == card["id"] and len(thread) == 2 and fake.request_count == 1
    assert reader.card_thread("Zz99Zz99", max_age(60)) == (None, [])


@pytest.mark.parametrize("count,requests", [(120, 1), (999, 1), (1000, 2), (1001, 2), (1500, 2)])
def test_whole_thread_request_counts(env, count, requests):
    """F§4 tests 5 and 6: up to 999 comments in one request, 1000 or more in two, every comment returned."""
    fake, _, reader, _, card = env
    made = [fake.user_comment(card["id"], f"m{i}", date=f"2026-12-01T{i // 3600:02d}:{(i // 60) % 60:02d}:{i % 60:02d}.000Z")
            for i in range(count)]
    _, thread = reader.card_thread(card["id"], max_age(60))
    assert sorted(c.id for c in thread) == sorted(m["id"] for m in made) and len(thread) == count
    assert fake.request_count == requests
    reader.card(card["id"], LIVE)  # the card alone: never more than one request
    assert fake.request_count == requests + 1


def test_whole_thread_ties_at_the_nested_boundary(env):
    fake, _, reader, _, card = env
    made = [fake.user_comment(card["id"], f"m{i}", date=f"2026-12-01T10:00:{i // 30:02d}.000Z") for i in range(1200)]
    thread = reader.thread(card["id"], max_age(60))
    assert sorted(c.id for c in thread) == sorted(m["id"] for m in made) and len(thread) == 1200


def test_card_read_alone_keeps_no_incomplete_thread(env):
    fake, _, reader, _, card = env
    for i in range(1000):
        fake.user_comment(card["id"], f"m{i}", date=f"2026-12-01T10:{i // 60:02d}:{i % 60:02d}.000Z")
    reader.card(card["id"], LIVE)
    assert fake.request_count == 1 and reader._load(f"thread:{card['id']}") is None


@pytest.mark.parametrize("mode,first", [("refuse", 3), ("ignore", 2)])
def test_capability_refused_once_then_separate_reads(env, tmp_path, mode, first):
    """F§4 test 8: a refused combined read costs one extra request the first time, none later, also for another
    process; the separate reads then serve the card and its thread."""
    fake, client, reader, board, card = env
    made = comments(fake, card, 2)
    fake.nested_comments = mode
    got, thread = reader.card_thread(card["id"], LIVE)
    assert got.id == card["id"] and [c.id for c in thread] == [m["id"] for m in made]
    assert fake.request_count == first and not reader._capable(NESTED_COMMENTS)
    other = BoardReader(tmp_path / "kankan", client, board["id"])
    before = fake.request_count
    assert len(other.card_thread(card["id"], LIVE)[1]) == 2 and requests_since(fake, before) == 2
    assert all(q.get("actions") is None for _, _, q in fake.request_params[-2:])
    data = json.loads((tmp_path / "kankan" / "board-capabilities.json").read_text())
    assert data["board_id"] == board["id"] and "refused_at" in data[NESTED_COMMENTS]


@pytest.mark.parametrize("kept,requests", [(None, 2), ("card", 1), ("thread", 1), ("both", 0)])
def test_card_thread_refused_costs(env, kept, requests):
    """board-reads T§3: with the capability refused, each missing unit costs its own read."""
    fake, _, reader, _, card = env
    reader._refuse(NESTED_COMMENTS)
    comments(fake, card, 2)
    if kept in ("card", "both"):
        reader.card(card["id"], max_age(60))
    if kept in ("thread", "both"):
        reader.thread(card["id"], max_age(60))
    before = fake.request_count
    got, thread = reader.card_thread(card["id"], max_age(60))
    assert got.id == card["id"] and len(thread) == 2 and requests_since(fake, before) == requests


@pytest.mark.parametrize("mode,kept,requests", [("refuse", "card", 2), ("ignore", "card", 2),
                                                 ("refuse", "thread", 2), ("ignore", "thread", 1)])
def test_card_thread_first_refusal_with_one_unit_kept(env, mode, kept, requests):
    """F§2.5, F§4 test 8 (review 3): with one unit kept, the first refused combined read costs at most one request
    more than the separate read of the missing unit, and the kept unit stands in for the one the refused read did not
    bring. The card is kept from the board view, as a snapshot leaves it."""
    fake, _, reader, _, card = env
    made = comments(fake, card, 2)
    if kept == "card":
        reader.snapshot(max_age(60))
    else:
        reader.thread(card["id"], max_age(60))
        (reader._cache / "cards" / f"{card['id']}.json").unlink()
    fake.nested_comments = mode
    before = fake.request_count
    got, thread = reader.card_thread(card["id"], max_age(60))
    assert got.id == card["id"] and [c.id for c in thread] == [m["id"] for m in made]
    assert requests_since(fake, before) == requests and not reader._capable(NESTED_COMMENTS)


def test_card_thread_card_kept_deleted_during_the_refused_read(env, monkeypatch):
    """A kept card deleted before the first refused combined read (400, then M2's 404): ``card_thread`` confirms with
    one plain C1 that the card is gone; the capability is unchanged."""
    from kankan.trello import Read
    fake, client, reader, _, card = env
    reader.card(card["id"], max_age(60))
    (reader._cache / "threads" / f"{card['id']}.json").unlink()
    original = client.read_card
    monkeypatch.setattr(client, "read_card", lambda card_id, comments=False, **kw:
                        Read(None, time.time(), None, True) if comments else original(card_id, comments, **kw))
    with fake.lock:
        del fake.state["cards"][card["id"]]
    before = fake.request_count
    assert reader.card_thread(card["id"], max_age(60)) == (None, [])
    assert reader._capable(NESTED_COMMENTS) and requests_since(fake, before) == 2  # M2, then the plain C1
    assert fake.request_params[-1][2].get("actions") is None


def test_card_thread_kept_board_card_overtaken_during_m2(env, monkeypatch):
    """A card kept from the board view whose board unit is marked while M2 answers the first refusal is not
    returned: the card is read again (review 3, team review)."""
    from kankan.trello import WriteEffect
    fake, client, reader, _, card = env
    comments(fake, card, 1)
    reader.snapshot(max_age(60))
    fake.nested_comments = "refuse"
    with fake.lock:
        fake.state["cards"][card["id"]]["name"] = "renamed"
    original = client.read_comments

    def marked(*args, **kwargs):
        reader.on_write(WriteEffect("board"))
        return original(*args, **kwargs)
    monkeypatch.setattr(client, "read_comments", marked)
    got, thread = reader.card_thread(card["id"], max_age(60))
    assert got.name == "renamed" and len(thread) == 1
    before = fake.request_count
    assert reader.card(card["id"], max_age(60)).name == "renamed"
    assert requests_since(fake, before) == 0  # the replacement C1 is stored as the card unit (review 3 bis)


def test_card_thread_kept_board_card_overtaken_before_acceptance(env, monkeypatch):
    """A board-only write after the check that follows M2 and before the fallback's result is accepted (while the
    refusal is recorded) rejects the card kept from the board view: the card is read again, never returned stale
    (board-reads T§2.4, F§4 test 9; review 3 bis)."""
    from kankan.trello import WriteEffect
    fake, client, reader, _, card = env
    comments(fake, card, 1)
    reader.snapshot(max_age(60))
    fake.nested_comments = "refuse"
    original = reader._refuse
    pending = [True]

    def refuse(name):
        if pending:
            pending.pop()
            with fake.lock:
                fake.state["cards"][card["id"]]["name"] = "renamed"
            reader.on_write(WriteEffect("board"))
        original(name)
    monkeypatch.setattr(reader, "_refuse", refuse)
    got, thread = reader.card_thread(card["id"], max_age(60))
    assert got.name == "renamed" and len(thread) == 1
    assert reader.card(card["id"], max_age(60)).name == "renamed"


def test_unbound_reader_sends_no_combined_read(fake_trello):
    fake = fake_trello
    board = fake.add_board()
    card = fake.add_card(fake.add_list(board["id"], "Backlog")["id"], "c")
    client = TrelloClient(KEY, TOKEN, base_url=fake.url, timeout=2)
    reader = BoardReader.unbound(client, board["id"])
    reader.card(card["id"], LIVE)
    reader.members(LIVE)
    reader.board_payload()
    assert all("actions" not in q and "memberships" not in q for _, _, q in fake.request_params)


# ---------------------------------------------------------------- marks across the two units (T§2.4, F§4 test 9)
def _during_card_read(client, monkeypatch, action):
    original = client.read_card
    pending = [action]

    def read(id_or_short, comments=False, **kw):
        result = original(id_or_short, comments, **kw)
        if pending:
            pending.pop()()
        return result
    monkeypatch.setattr(client, "read_card", read)


@pytest.mark.parametrize("write", ["move", "comment", "edit"])
def test_write_during_combined_read_refetches_asked_units(env, monkeypatch, write):
    fake, client, reader, board, card = env
    first = fake.user_comment(card["id"], "first")
    done = fake.add_list(board["id"], "Done")
    actions = {"move": lambda: client.move_card(card["id"], done["id"]),
               "comment": lambda: client.add_comment(card["id"], "by kankan", "op-1"),
               "edit": lambda: client.delete_comment(card["id"], first["id"])}
    _during_card_read(client, monkeypatch, actions[write])
    got, thread = reader.card_thread(card["id"], max_age(60))
    texts = [c.text for c in thread]
    if write == "move":
        assert got.list_id == done["id"]
    elif write == "comment":
        assert any(t.startswith("by kankan") for t in texts)
    else:
        assert "first" not in texts


def test_write_to_the_thread_during_a_card_read_leaves_the_thread_out(env, monkeypatch):
    """A rejected unit the caller did not ask for is not stored, and the read goes on."""
    fake, client, reader, _, card = env
    fake.user_comment(card["id"], "first")
    _during_card_read(client, monkeypatch, lambda: client.add_comment(card["id"], "by kankan", "op-1"))
    assert reader.card(card["id"], max_age(60)).id == card["id"] and fake.nested_reads == 1
    assert reader._load(f"thread:{card['id']}") is None
    assert any(c.text.startswith("by kankan") for c in reader.thread(card["id"], max_age(60)))


def test_slower_combined_fetch_never_replaces_newer_units(env):
    from kankan.trello import Read
    fake, client, reader, _, card = env
    old = client.read_card(card["id"], comments=True)
    reader.thread(card["id"], LIVE)
    newer = reader._load(f"thread:{card['id']}").sent_at
    stale = reader._card_fetch(card["id"])
    stale.store = [(k, Read(r.payload, old.sent_at, r.response_date)) for k, r in stale.store]
    assert reader._store_all(stale.store) == set()  # skipped, not rejected
    assert reader._load(f"thread:{card['id']}").sent_at == newer


def test_comment_deleted_during_the_continuation_is_never_returned(env, monkeypatch):
    """board-reads T§2.5 and F§4 test 9: the merged thread carries the card read's send time, so a deletion during
    the M2 continuation rejects it and the thread is read again without the deleted comment."""
    from kankan import boardreader
    from kankan.trello import Read
    fake, client, reader, _, card = env
    monkeypatch.setattr(boardreader, "NESTED_COMMENTS_MAX", 3)
    made = comments(fake, card, 5)
    original_card, original_comments = client.read_card, client.read_comments

    def limited(card_id, comments=False, **kw):  # a full nested page of 3, as a card of 1000 comments has on Trello
        read = original_card(card_id, comments, **kw)
        if comments and isinstance(read.payload, dict):
            return Read(dict(read.payload, actions=read.payload["actions"][:3]), read.sent_at, read.response_date)
        return read
    deleted = []

    def continuation(card_id, since=None, before=None):
        if not deleted:
            deleted.append(made[0]["id"])
            client.delete_comment(card_id, made[0]["id"])  # marks the thread after the card read was sent
        return original_comments(card_id, since, before)
    monkeypatch.setattr(client, "read_card", limited)
    monkeypatch.setattr(client, "read_comments", continuation)
    thread = reader.thread(card["id"], max_age(60))
    assert [c.id for c in thread] == [m["id"] for m in made[1:]] and fake.nested_reads == 2
    assert reader._load(f"thread:{card['id']}").sent_at > reader._marks()[f"thread:{card['id']}"]


# ---------------------------------------------------------------- a refusal on a read of the comments alone (review 1)
def _comments_alone(reader, card_id, how, fresh=max_age(60)):
    if how == "thread":
        return len(reader.thread(card_id, fresh))
    return len(reader._thread_after(card_id, "", fresh).payload)  # new_comments outside the log (T§6.3)


@pytest.mark.parametrize("mode", ["refuse", "ignore"])
@pytest.mark.parametrize("how", ["thread", "after"])
def test_comments_alone_refused_costs_one_extra_request(env, tmp_path, how, mode):
    """F§2.5, F§4 test 8: the refused nested read (a 400, or a 200 without the comments) is not read again plainly
    when only the comments are needed, so the first refusal costs one request more than M2 alone, and later reads,
    by any process, none."""
    fake, client, reader, board, card = env
    comments(fake, card, 2)
    fake.nested_comments = mode
    assert _comments_alone(reader, card["id"], how) == 2
    assert fake.request_count == 2 and not reader._capable(NESTED_COMMENTS)
    other = BoardReader(tmp_path / "kankan", client, board["id"])
    before = fake.request_count
    assert _comments_alone(other, card["id"], how, LIVE) == 2 and requests_since(fake, before) == 1


@pytest.mark.parametrize("how", ["thread", "after"])
def test_comments_alone_after_a_refusal_recorded_while_waiting(env, monkeypatch, how):
    """A reader that chose the nested read and then finds the refusal recorded by another process sends M2 alone."""
    fake, _, reader, _, card = env
    comments(fake, card, 2)
    reader._refuse(NESTED_COMMENTS)
    real, calls = reader._capable, []
    monkeypatch.setattr(reader, "_capable", lambda name: real(name) if calls or calls.append(name) else True)
    assert _comments_alone(reader, card["id"], how) == 2 and fake.request_count == 1


@pytest.mark.parametrize("mode", ["refuse", "ignore"])
def test_comments_alone_refused_leaves_the_thread_for_a_waiting_reader(env, tmp_path, mode):
    """The first refused read (a 400, or a 200 without the comments: review 2) leaves the thread stored and the
    refusal recorded, which is what a reader that waited for its fetch lock finds: a later reader sends nothing."""
    fake, client, reader, board, card = env
    comments(fake, card, 2)
    fake.nested_comments = mode
    assert _comments_alone(reader, card["id"], "thread") == 2 and fake.request_count == 2
    other = BoardReader(tmp_path / "kankan", client, board["id"])
    assert _comments_alone(other, card["id"], "thread") == 2 and fake.request_count == 2


@pytest.mark.parametrize("how", ["thread", "after"])
def test_comments_alone_400_then_a_deleted_card_records_no_refusal(env, monkeypatch, how):
    """A refused nested read whose M2 answers 404 raises M2's error and leaves the capability unchanged."""
    from kankan.trello import Read
    fake, client, reader, _, _ = env
    gone = "5f00000000000000000fffff"
    monkeypatch.setattr(client, "read_card", lambda card_id, comments=False, **kw: Read(None, 0.0, None, True))
    with pytest.raises(KankanError) as err:
        _comments_alone(reader, gone, how)
    assert (err.value.data or {}).get("status") == 404 and reader._capable(NESTED_COMMENTS)


@pytest.mark.parametrize("how", ["thread", "after"])
def test_comments_alone_answered_without_comments_serves_an_overlapping_reader(env, tmp_path, monkeypatch, how):
    """Review 2: a C1 answered 200 without the comments is followed by M2 inside the fetch lock, so a reader that
    runs as soon as the refusal is recorded sends at most M2 (``after`` keeps its comments in memory only, as for a
    400), and the whole thread is read once."""
    fake, client, reader, board, card = env
    comments(fake, card, 2)
    fake.nested_comments = "ignore"
    other = BoardReader(tmp_path / "kankan", client, board["id"])
    real = reader._refuse

    def then_other(name):
        real(name)
        assert _comments_alone(other, card["id"], how) == 2  # as soon as the refusal is visible (team review)
    monkeypatch.setattr(reader, "_refuse", then_other)
    assert _comments_alone(reader, card["id"], how) == 2
    assert fake.request_count == (2 if how == "thread" else 3)


@pytest.mark.parametrize("how", ["thread", "after"])
def test_comments_alone_by_short_link_answered_without_comments_reads_m2_once(env, how):
    """Team review: the M2 that follows a C1 answered without the comments keeps the key the caller asked for."""
    fake, _, reader, _, card = env
    comments(fake, card, 2)
    fake.nested_comments = "ignore"
    assert _comments_alone(reader, card["shortLink"], how) == 2 and fake.request_count == 2


def test_board_user_activity_reads_live_with_since_limit_and_refusal(env):
    fake, _, reader, board, card = env
    first = fake.user_comment(card["id"], "one")
    second = fake.user_comment(card["id"], "two")
    all_actions = reader.board_user_activity(None, limit=10)
    assert not all_actions.refused and all_actions.actions[0].id == second["id"]
    after = reader.board_user_activity(first["date"], limit=1)
    assert [a.id for a in after.actions] == [second["id"]]
    assert fake.request_params[-1][2]["filter"] == "all"
    assert not (reader.state_dir / "board-cache" / "board.json").exists()
    fake.refuse_board_user_activity = True
    refused = reader.board_user_activity(None)
    assert refused.refused and refused.actions == []


# ---------------------------------------------------------------------- card pluginData and board Power-Ups
PRESENCE = [PluginData("plug1", '{"presenceAt": 5}')]


def board_queries(fake, board):
    return [q for method, path, q in fake.request_params if method == "GET" and path == f"/1/boards/{board['id']}"]


def capabilities(reader):
    path = reader.state_dir / "board-capabilities.json"
    return json.loads(path.read_text()) if path.exists() else {}


def test_card_plugin_data_is_asked_only_when_wanted(env):
    fake, _, reader, board, card = env
    fake.set_card_plugin_data(card["id"], "plug1", {"presenceAt": 5})
    snap = reader.snapshot(LIVE)  # no callback
    assert not snap.has_card_plugin_data and snap.cards[card["id"]].plugin_data == []
    reader.wants_plugin_data = lambda: False
    assert not reader.snapshot(LIVE).has_card_plugin_data
    assert all("card_pluginData" not in q for q in board_queries(fake, board))
    assert gets(fake, "/plugins") == 0


def test_board_cached_without_plugin_data_is_a_miss_once_wanted(env):
    fake, client, reader, board, card = env
    fake.set_card_plugin_data(card["id"], "plug1", {"presenceAt": 5})
    wanted = [False]
    reader.wants_plugin_data = lambda: wanted[0]
    first = reader.snapshot(max_age(60))
    wanted[0] = True
    second = reader.snapshot(max_age(60))
    third = reader.snapshot(max_age(60))
    assert len(board_queries(fake, board)) == 2 and board_queries(fake, board)[1]["card_pluginData"] == "true"
    assert second.has_card_plugin_data and second.cards[card["id"]].plugin_data == PRESENCE
    assert third.has_card_plugin_data and third.sent_at == second.sent_at > first.sent_at
    wanted[0] = False  # a board with the data serves a reader that does not want it
    reader.snapshot(max_age(60))
    assert len(board_queries(fake, board)) == 2


def test_members_only_read_asks_no_card_plugin_data(env):
    fake, _, reader, board, _ = env
    reader.wants_plugin_data = lambda: True
    reader.members(max_age(60))
    assert "card_pluginData" not in board_queries(fake, board)[0]
    assert reader.snapshot(max_age(60)).has_card_plugin_data and len(board_queries(fake, board)) == 2


def test_card_plugin_data_refusal_is_recorded_alone(env):
    fake, _, reader, board, _ = env
    fake.card_plugin_data = "refuse"
    reader.wants_plugin_data = lambda: True
    assert not reader.snapshot(LIVE).has_card_plugin_data
    assert set(capabilities(reader)) - {"format", "board_id"} == {"card_plugin_data"}
    before = fake.request_count
    reader.snapshot(LIVE)
    reader.snapshot(max_age(60))  # the board kept without the data is no miss once refused
    assert fake.request_count - before == 1 and "card_pluginData" not in board_queries(fake, board)[-1]
    path = reader.state_dir / "board-capabilities.json"
    stored = json.loads(path.read_text())
    stored["card_plugin_data"]["refused_at"] -= 86401
    path.write_text(json.dumps(stored))
    assert not reader.card_plugin_data_available()


@pytest.mark.parametrize("status", [401, 403])
def test_card_plugin_permission_refusal_expires_and_cached_board_is_refetched(env, status, caplog):
    fake, _, reader, board, card = env
    fake.set_card_plugin_data(card["id"], "plug1", {"presenceAt": 5})
    fake.inject("GET", f"/1/boards/{board['id']}$", str(status), times=1)
    reader.wants_plugin_data = lambda: True
    assert not reader.snapshot(max_age(3600)).has_card_plugin_data
    assert capabilities(reader)["card_plugin_data"]["status"] == status
    assert f"HTTP {status}" in caplog.text
    before = len(board_queries(fake, board))
    assert not reader.snapshot(max_age(3600)).has_card_plugin_data
    assert len(board_queries(fake, board)) == before

    path = reader.state_dir / "board-capabilities.json"
    stored = json.loads(path.read_text())
    stored["card_plugin_data"]["refused_at"] -= 86401
    path.write_text(json.dumps(stored))
    snap = reader.snapshot(max_age(3600))
    assert snap.has_card_plugin_data and snap.cards[card["id"]].plugin_data == PRESENCE
    assert len(board_queries(fake, board)) == before + 1
    assert board_queries(fake, board)[-1]["card_pluginData"] == "true"


def test_old_card_plugin_refusal_is_retried_after_cooldown(env):
    _, _, reader, _, _ = env
    reader._refuse("card_plugin_data")
    assert not reader.card_plugin_data_available()
    path = reader.state_dir / "board-capabilities.json"
    stored = json.loads(path.read_text())
    stored["card_plugin_data"]["refused_at"] -= 86401
    path.write_text(json.dumps(stored))
    assert reader.card_plugin_data_available()


def test_memberships_refusal_does_not_record_card_plugin_data(env):
    fake, _, reader, board, _ = env
    fake.board_memberships = "refuse"
    reader.wants_plugin_data = lambda: True
    reader.snapshot(LIVE)
    assert set(capabilities(reader)) - {"format", "board_id"} == {"board_memberships"}
    assert reader.snapshot(LIVE).has_card_plugin_data


def test_unbound_reader_asks_no_card_plugin_data(env):
    fake, client, _, board, _ = env
    unbound = BoardReader(None, client, board["id"], wants_plugin_data=lambda: True)
    unbound.snapshot(LIVE)
    assert "card_pluginData" not in board_queries(fake, board)[-1]


def test_snapshot_patched_from_a_newer_card_unit_keeps_plugin_data(env):
    fake, _, reader, _, card = env
    fake.set_card_plugin_data(card["id"], "plug1", {"presenceAt": 5})
    reader.wants_plugin_data = lambda: True
    reader.snapshot(max_age(60))
    fake.user_rename(card["id"], "renamed")
    reader.card(card["id"], LIVE)
    patched = reader.snapshot(max_age(60)).cards[card["id"]]
    assert patched.name == "renamed" and patched.plugin_data == PRESENCE


def test_snapshot_patched_card_by_card_keeps_plugin_data(env, monkeypatch):
    fake, client, reader, board, card = env
    fake.set_card_plugin_data(card["id"], "plug1", {"presenceAt": 5})
    reader.wants_plugin_data = lambda: True
    original = client.read_board

    def overtaken(*args, **kwargs):
        read = original(*args, **kwargs)
        reader.on_write(WriteEffect("card", card["id"]))
        return read
    monkeypatch.setattr(client, "read_board", overtaken)
    patched = reader.snapshot(max_age(60)).cards[card["id"]]
    assert len(board_queries(fake, board)) == 2 and gets(fake, f"/1/cards/{card['id']}") == 1
    assert patched.plugin_data == PRESENCE


def test_board_plugins_decoded_and_cached(env):
    fake, _, reader, board, _ = env
    fake.add_board_plugin(board["id"], "p1", "kankan", "https://example.com/index.html")
    fake.add_board_plugin(board["id"], "p2", "", "")["listing"] = {"name": "Listed"}
    read = reader.board_plugins(max_age(60))
    assert not read.refused
    assert [(p.id, p.name, p.connector_url) for p in read.plugins] == [
        ("p1", "kankan", "https://example.com/index.html"), ("p2", "Listed", "")]
    assert reader.board_plugins(max_age(60)) == read and gets(fake, "/plugins") == 1
    reader.board_plugins(LIVE)
    assert gets(fake, "/plugins") == 2


def test_refused_board_plugins_are_asked_again_after_a_day(env, monkeypatch):
    fake, _, reader, _, _ = env
    fake.refuse_board_plugins = True
    assert reader.board_plugins(max_age(60)).refused
    fake.refuse_board_plugins = False
    assert reader.board_plugins(LIVE).refused
    monkeypatch.setenv("KANKAN_TEST_NO_CACHE", "1")
    assert reader.board_plugins(max_age(60)).refused and gets(fake, "/plugins") == 1
    path = reader.state_dir / "board-cache" / "plugins.json"
    stored = json.loads(path.read_text())
    stored["payload"]["checked_at"] -= 86401
    path.write_text(json.dumps(stored))
    assert not reader.board_plugins(LIVE).refused and gets(fake, "/plugins") == 2


def test_malformed_power_up_cache_does_not_break_discovery(env):
    fake, _, reader, board, _ = env
    fake.add_board_plugin(board["id"], "p1", "kankan", "https://example.com/index.html")
    reader.board_plugins(LIVE)
    path = reader.state_dir / "board-cache" / "plugins.json"
    stored = json.loads(path.read_text())
    stored["payload"] = {"unsupported": True, "checked_at": float("inf"), "plugins": None}
    path.write_text(json.dumps(stored))
    assert [plugin.id for plugin in reader.board_plugins(max_age(60)).plugins] == ["p1"]
    assert gets(fake, "/plugins") == 2
