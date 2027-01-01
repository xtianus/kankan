import io
from urllib.parse import urlparse

import pytest

from kankan import clock
from kankan import trello as trello_mod
from kankan.errors import KankanError, Status
from kankan.trello import DownloadTooLarge, TrelloClient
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
    board = fake.add_board("b", "free text")
    backlog = fake.add_list(board["id"], "Backlog")
    card = fake.add_card(backlog["id"], "First")
    fake.add_attachment(card["id"], "https://trello.com/c/Zz12Zz12/9-dep")
    fake.add_label(board["id"], "HOLD")
    return board, backlog, card


def client(fake, **kwargs):
    kwargs.setdefault("timeout", 0.25)
    return TrelloClient(KEY, TOKEN, base_url=fake.url, **kwargs)


def test_snapshot_single_request(fake, board, virtual_time):
    b, backlog, card = board
    before = fake.request_count
    snap = client(fake).snapshot(b["id"])
    assert fake.request_count == before + 1
    assert snap.desc == "free text"
    assert snap.lists[backlog["id"]].name == "Backlog"
    assert snap.cards[card["id"]].attachments == ["https://trello.com/c/Zz12Zz12/9-dep"]
    assert snap.cards[card["id"]].short == card["shortLink"]
    assert [l.name for l in snap.labels.values()] == ["HOLD"]


def test_retry_on_5xx_and_429(fake, board, virtual_time):
    b = board[0]
    fake.inject("GET", "/1/boards/", "500", times=2)
    assert client(fake).snapshot(b["id"]).board_id == b["id"]
    fake.inject("GET", "/1/boards/", "429", times=10)
    with pytest.raises(KankanError) as exc:
        client(fake).snapshot(b["id"])
    assert exc.value.status == Status.NETWORK_ERROR


def test_comment_not_duplicated_after_late_success(fake, board, virtual_time):
    card = board[2]
    fake.inject("POST", "/actions/comments", "late_success")
    comment = client(fake).add_comment(card["id"], "hello", "op123")
    texts = fake.card_comments(card["id"])
    assert len(texts) == 1 and texts[0].endswith("`kankan:op123`")
    assert comment.text == texts[0]


def test_create_list_late_success_no_duplicate(fake, board, virtual_time):
    b = board[0]
    fake.inject("POST", "^/1/lists$", "late_success")
    created = client(fake).create_list(b["id"], "claude-1 · In Progress")
    found = fake.list_by_name(b["id"], "claude-1 · In Progress")
    assert len(found) == 1 and found[0]["id"] == created.id


@pytest.mark.parametrize("fault", ["too_many_lists", "too_many_lists_json"])
def test_create_list_reports_board_list_limit_without_retry(fake, board, fault):
    fake.inject("POST", "^/1/lists$", fault)
    with pytest.raises(KankanError) as exc:
        client(fake).create_list(board[0]["id"], "kk: Review")
    err = exc.value
    assert err.status == Status.NEEDS_ACTION
    assert err.data == {"status": 403, "reason": "BOARD_TOO_MANY_LISTS"}
    assert err.message.startswith("Too many lists in board:")
    assert "`kk: Review`" in err.message and "archived lists" in err.message
    assert "credentials" not in err.message and "--reauth" not in err.message
    assert fake.requests == [("POST", "/1/lists")]


def test_trello_board_list_limit_on_another_request(fake):
    fake.inject("GET", "^/1/members/me$", "too_many_lists")
    with pytest.raises(KankanError) as exc:
        client(fake).me()
    assert exc.value.status == Status.NEEDS_ACTION
    assert exc.value.data == {"status": 403, "reason": "BOARD_TOO_MANY_LISTS"}
    assert exc.value.message.startswith("Too many lists in board:")
    assert exc.value.message.endswith("on GET /1/members/me")
    assert "credentials" not in exc.value.message and "--reauth" not in exc.value.message


def test_trello_invalid_token_keeps_credentials_error(fake):
    invalid = TrelloClient(KEY, "invalid-token", base_url=fake.url)
    with pytest.raises(KankanError) as exc:
        invalid.me()
    assert exc.value.status == Status.CONFIG_ERROR
    assert exc.value.message == "Trello refused the credentials (401) on GET /1/members/me"
    assert exc.value.data == {"status": 401}


def test_trello_other_create_list_403_keeps_credentials_error(fake, board):
    fake.inject("POST", "^/1/lists$", "403")
    with pytest.raises(KankanError) as exc:
        client(fake).create_list(board[0]["id"], "kk: Review")
    assert exc.value.status == Status.CONFIG_ERROR
    assert exc.value.message == "Trello refused the credentials (403) on POST /1/lists"
    assert exc.value.data == {"status": 403}


def test_create_label_late_success_no_duplicate(fake, board, virtual_time):
    b = board[0]
    fake.inject("POST", "^/1/labels$", "late_success")
    client(fake).create_label(b["id"], "Question", "blue")
    assert len(fake.label_by_name(b["id"], "Question")) == 1


def test_snapshot_more_than_50_labels(fake, board, virtual_time):
    b = board[0]
    for i in range(59):
        fake.add_label(b["id"], f"l{i}")
    assert len(client(fake).snapshot(b["id"]).labels) == 60


def test_retry_budget_bounded(fake, board, virtual_time):
    import time
    fake.inject("GET", "/1/boards/", "timeout", times=10)
    start = time.monotonic()
    with pytest.raises(KankanError) as exc:
        client(fake).snapshot(board[0]["id"])
    assert exc.value.status == Status.NETWORK_ERROR
    assert time.monotonic() + virtual_time[0] - start < 20


def test_move_card_verifies(fake, board, virtual_time):
    b, backlog, card = board
    done = fake.add_list(b["id"], "Done")
    trello = client(fake)
    moved = trello.move_card(card["id"], done["id"])
    assert moved.list_id == done["id"]
    fake.inject("GET", "/1/cards/", "stale_read")
    with pytest.raises(KankanError) as exc:
        trello.move_card(card["id"], backlog["id"])
    assert exc.value.status == Status.TRELLO_ERROR


def test_card_missing_is_none(fake, board, virtual_time):
    assert client(fake).card("a" * 24) is None
    assert client(fake).card(board[2]["shortLink"]).id == board[2]["id"]


def test_labels_add_remove_idempotent(fake, board, virtual_time):
    b, _, card = board
    trello = client(fake)
    label = trello.create_label(b["id"], "Error", "red")
    trello.add_label(card["id"], label.id)
    trello.add_label(card["id"], label.id)
    assert trello.card(card["id"]).label_ids == [label.id]
    trello.remove_label(card["id"], label.id)
    trello.remove_label(card["id"], label.id)
    assert trello.card(card["id"]).label_ids == []
    trello.delete_label(label.id)
    trello.delete_label(label.id)


def test_comments_paginated_oldest_first(fake, board, virtual_time):
    card = board[2]
    first = fake.user_comment(card["id"], "c0")
    for i in range(1, 120):
        fake.user_comment(card["id"], f"c{i}")
    comments = client(fake).comments(card["id"], since=first["id"])
    assert [c.text for c in comments] == [f"c{i}" for i in range(1, 120)]
    assert comments[0].username == "boardowner"


def test_lists_and_desc(fake, board, virtual_time):
    b = board[0]
    trello = client(fake)
    lst = trello.create_list(b["id"], "X")
    assert trello.list_info(lst.id).closed is False
    trello.archive_list(lst.id)
    assert trello.list_info(lst.id).closed is True
    assert trello.list_info("b" * 24) is None
    trello.set_board_desc(b["id"], "new")
    assert trello.board(b["shortLink"])["desc"] == "new"
    assert trello.me()["username"] == "kankanbot"


def test_bad_token_config_error(fake, board, virtual_time):
    with pytest.raises(KankanError) as exc:
        TrelloClient(KEY, "x" * 64, base_url=fake.url).me()
    assert exc.value.status == Status.CONFIG_ERROR


def test_credentials_never_in_errors(fake, board, virtual_time):
    fake.inject("GET", "/1/boards/", "500", times=10)
    with pytest.raises(KankanError) as exc:
        client(fake).snapshot(board[0]["id"])
    for err in (exc.value,):
        text = str(err) + repr(err.data)
        assert KEY not in text and TOKEN not in text
    with pytest.raises(KankanError) as exc:
        TrelloClient(KEY, TOKEN, base_url="http://127.0.0.1:1", timeout=0.2).me()
    assert KEY not in str(exc.value) and TOKEN not in str(exc.value)


def test_rate_bucket_waits(monkeypatch, virtual_time):
    from kankan.trello import _RateBucket
    bucket = _RateBucket(limit=3, window=10.0)
    for _ in range(4):
        bucket.take()
    assert virtual_time[0] >= 9.0


@pytest.fixture
def purge_transport(monkeypatch):
    from email.message import Message
    from urllib.error import HTTPError

    replies = {}
    sent = []

    def open_request(request, timeout):
        path = urlparse(request.full_url).path
        sent.append((path, clock.monotonic(), timeout))
        reply = replies[path].pop(0) if replies.get(path) else (200, None)
        code, hint = reply() if callable(reply) else reply
        headers = Message()
        if hint is not None:
            headers["Retry-After"] = hint
        if code != 200:
            raise HTTPError(request.full_url, code, "test response", headers, io.BytesIO())
        response = io.BytesIO(b"{}")
        response.status = code
        response.headers = headers
        return response

    monkeypatch.setattr(trello_mod._OPENER, "open", open_request)
    monkeypatch.setattr(trello_mod, "_BUCKET", trello_mod._RateBucket())
    return replies, sent


def test_purge_final_429_publishes_cooldown_and_scope_exit_clears_it(monkeypatch, purge_transport):
    from datetime import datetime, timezone

    replies, sent = purge_transport
    now = [0.0]
    monkeypatch.setattr(clock, "monotonic", lambda: now[0])
    monkeypatch.setattr(clock, "sleep", lambda delay: now.__setitem__(0, now[0] + delay))
    monkeypatch.setattr(clock, "now", lambda: datetime(2026, 12, 15, tzinfo=timezone.utc))
    replies.update({"/create": [(429, "Tue, 15 Dec 2026 00:00:20 GMT")],
                    "/move": [(429, "invalid"), (429, None)], "/last": [(429, "30")]})
    api = TrelloClient(KEY, TOKEN, max_retries=1, budget=3)
    with api.purge_requests():
        with pytest.raises(KankanError, match="rate limited"):
            api._ok("POST", "/create", retry=False)
        with pytest.raises(KankanError, match="rate limited"):
            api._ok("PUT", "/move")
        # The retry budget starts at admission after the 20-second pause.
        assert sent == [("/create", 0.0, 3.0), ("/move", 20.0, 3.0), ("/move", 21.0, 2.0)]
        api._ok("GET", "/confirm")
        assert sent[-1] == ("/confirm", 23.0, 3.0)
        with pytest.raises(KankanError, match="deadline reached waiting"):
            api._ok("GET", "/last")
        with api.deadline(24.0), pytest.raises(KankanError, match="deadline reached waiting"):
            api._ok("DELETE", "/blocked")
        assert [path for path, _, _ in sent].count("/last") == 1
        assert not any(path == "/blocked" for path, _, _ in sent)
    api._ok("GET", "/ordinary")
    assert sent[-1] == ("/ordinary", 23.0, 5.0)
    assert len(trello_mod._BUCKET.times) == 5


def test_purge_worker_rechecks_cooldown_after_window_and_can_be_cancelled(monkeypatch, purge_transport):
    from concurrent.futures import ThreadPoolExecutor
    from queue import Queue
    from threading import Condition, Event

    replies, sent = purge_transport
    now = [0.0]
    changed = Condition()
    waiting = Queue()
    monkeypatch.setattr(clock, "monotonic", lambda: now[0])
    monkeypatch.setattr(trello_mod, "_BUCKET", trello_mod._RateBucket(limit=1))
    real_wait = trello_mod.PurgeRequests.wait
    cancel_wait = Event()

    def wait_for_time(scope, delay, *, admitted):
        if cancel_wait.is_set():
            waiting.put(delay)
            real_wait(scope, delay, admitted=admitted)
            return
        with changed:
            until = now[0] + delay
            waiting.put(delay)
            assert changed.wait_for(lambda: now[0] >= until, timeout=5)

    def advance(at):
        with changed:
            now[0] = at
            changed.notify_all()

    monkeypatch.setattr(trello_mod.PurgeRequests, "wait", wait_for_time)
    in_flight = Event()
    release = Event()

    def limited():
        in_flight.set()
        assert release.wait(timeout=5)
        return 429, "25"

    replies["/limited"] = [limited]
    api = TrelloClient(KEY, TOKEN)
    with api.purge_requests() as scope, ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(api._ok, "POST", "/limited", retry=False)
        assert in_flight.wait(timeout=5)
        worker = pool.submit(api._ok, "PUT", "/worker")
        try:
            assert waiting.get(timeout=5) == 10.0
        finally:
            release.set()
        with pytest.raises(KankanError, match="rate limited"):
            first.result(timeout=5)
        scope.rate_limited(1.0)
        advance(10.0)
        assert waiting.get(timeout=5) == 15.0
        advance(25.0)
        worker.result(timeout=5)
        assert sent[-1] == ("/worker", 25.0, 5.0)
        cancel_wait.set()
        blocked = pool.submit(api._ok, "PUT", "/cancelled")
        assert waiting.get(timeout=5) == 10.0
        scope.cancel_workers()
        with pytest.raises(trello_mod.RequestCancelled):
            blocked.result(timeout=5)
        advance(35.0)
        api._ok("DELETE", "/destination")
        assert sent[-1] == ("/destination", 35.0, 5.0)


def test_create_card_with_description(fake, board):
    _, backlog, _ = board
    c = client(fake)
    card = c.create_card(backlog["id"], "t", desc="do X")
    assert card.desc == "do X"
    assert c.card(card.id).desc == "do X"


# ---------------------------------------------------------------------- attachments
CONTENT = bytes(range(256)) * 600  # 153 600 bytes, several socket reads


def _api_path(attachment) -> str:
    url = attachment["url"] if isinstance(attachment, dict) else attachment.url
    return urlparse(url).path


def _download(fake, attachment, max_bytes=10 ** 7, budget=15.0, **kwargs):
    out = io.BytesIO()
    written = client(fake, **kwargs).download(_api_path(attachment), out, max_bytes, clock.monotonic() + budget)
    return written, out.getvalue()


def test_attachments_fields_and_order(fake, board, virtual_time):
    card = board[2]
    link = fake.add_attachment(card["id"], "https://example.com/spec", name="Spec")
    upload = fake.upload(card["id"], "notes.txt", b"hello")
    link["pos"] = upload["pos"] + 1000
    found = client(fake).attachments(card["id"])
    assert [a.id for a in found][-2:] == [upload["id"], link["id"]]
    got_upload, got_link = found[-2], found[-1]
    assert got_upload.is_upload and got_upload.bytes == 5 and got_upload.file_name == "notes.txt"
    assert got_upload.member_id == fake.owner["id"] and got_upload.mime_type is None
    assert got_upload.url.endswith(f"/attachments/{upload['id']}/download/notes.txt")
    assert got_link.bytes is None and not got_link.is_upload and got_link.name == "Spec"
    assert got_link.url == "https://example.com/spec"
    assert got_upload.date == upload["date"] and all(a.date for a in found)
    assert trello_mod.ATTACHMENT_FIELDS.endswith(",date")  # the fake returns every field: the request must ask
    assert trello_mod._attachment({"id": "x"}).date == ""  # a payload without a date decodes to an empty one
    assert fake.requests[-1] == ("GET", f"/1/cards/{card['id']}/attachments")


def test_download_streams_content(fake, board, virtual_time):
    att = fake.upload(board[2]["id"], "data.bin", CONTENT, mime_type="application/octet-stream")
    assert _download(fake, att) == (len(CONTENT), CONTENT)
    assert fake.downloads[att["id"]] == 1


def test_download_too_large_by_content_length(fake, board, virtual_time):
    att = fake.upload(board[2]["id"], "data.bin", CONTENT)
    with pytest.raises(DownloadTooLarge):
        _download(fake, att, max_bytes=len(CONTENT) - 1)


def test_download_too_large_while_streaming(fake, board, virtual_time):
    att = fake.upload(board[2]["id"], "data.bin", CONTENT)
    fake.download_omit_length(att["id"])
    with pytest.raises(DownloadTooLarge):
        _download(fake, att, max_bytes=100_000)
    assert _download(fake, att, max_bytes=len(CONTENT)) == (len(CONTENT), CONTENT)


def test_download_retries_500_then_succeeds(fake, board, virtual_time):
    att = fake.upload(board[2]["id"], "data.bin", CONTENT)
    fake.inject("GET", "/download/", "500", times=2)
    assert _download(fake, att) == (len(CONTENT), CONTENT)


def test_download_truncated_is_retried_then_error(fake, board, virtual_time):
    att = fake.upload(board[2]["id"], "data.bin", CONTENT)
    fake.inject("GET", "/download/", "truncate", times=1)
    assert _download(fake, att) == (len(CONTENT), CONTENT)
    fake.inject("GET", "/download/", "truncate", times=1000)
    with pytest.raises(KankanError) as exc:
        _download(fake, att)
    assert exc.value.status == Status.NETWORK_ERROR
    assert fake.downloads[att["id"]] == 1


def test_download_404_is_error(fake, board, virtual_time):
    att = fake.upload(board[2]["id"], "data.bin", CONTENT)
    fake.remove_attachment(board[2]["id"], att["id"])
    with pytest.raises(KankanError) as exc:
        _download(fake, att)
    assert exc.value.message == "HTTP 404"
    assert KEY not in repr(exc.value.data) and TOKEN not in str(exc.value)


def test_download_same_origin_redirect_keeps_credential(fake, board, virtual_time):
    first = fake.upload(board[2]["id"], "a.bin", b"first")
    second = fake.upload(board[2]["id"], "b.bin", CONTENT)
    fake.redirect_download(first["id"], _api_path(second))  # relative Location, same origin
    assert _download(fake, first) == (len(CONTENT), CONTENT)
    downloads = [entry for entry in fake.auth_log if "/download/" in entry[1]]
    assert downloads == [("GET", _api_path(first), True), ("GET", _api_path(second), True)]


def test_download_cross_origin_redirect_drops_credential(fake, board, external_host, virtual_time):
    att = fake.upload(board[2]["id"], "a.bin", b"first")
    fake.redirect_download(att["id"], external_host.url + "/files/a.bin")
    assert _download(fake, att) == (len(external_host.content), external_host.content)
    path, headers = external_host.requests[0]
    assert path == "/files/a.bin"
    assert "authorization" not in {name.lower() for name in headers}


def test_download_too_many_redirects(fake, board, virtual_time):
    att = fake.upload(board[2]["id"], "a.bin", b"first")
    fake.redirect_download(att["id"], _api_path(att))
    with pytest.raises(KankanError) as exc:
        _download(fake, att)
    assert exc.value.message == "too many redirects"


def test_download_refused_redirect_scheme(fake, board, virtual_time):
    att = fake.upload(board[2]["id"], "a.bin", b"first")
    fake.redirect_download(att["id"], "file:///etc/passwd")
    with pytest.raises(KankanError):
        _download(fake, att)


def test_download_path_must_be_absolute(fake, virtual_time):
    with pytest.raises(KankanError):
        client(fake).download("@example.com/x", io.BytesIO(), 100, clock.monotonic() + 5)


def test_redirect_auth_policy():
    auth = trello_mod._redirect_auth
    assert auth("https://api.trello.com", "http://x.example/f") is None
    assert auth("https://api.trello.com", "https://x.example/f") is False
    assert auth("https://api.trello.com", "https://api.trello.com/1/x") is True
    assert auth("https://api.trello.com", "https://API.trello.com:443/1/x") is True
    assert auth("https://api.trello.com", "https://api.trello.com:8443/1/x") is False
    assert auth("http://127.0.0.1:1", "http://localhost:2/f") is False
    assert auth("https://api.trello.com", "file:///etc/passwd") is None
    assert auth("https://api.trello.com", "ftp://api.trello.com/x") is None


def test_json_call_does_not_follow_redirect(fake, external_host, virtual_time):
    fake.redirect_route("GET", "/1/members/me$", external_host.url)
    with pytest.raises(KankanError):
        client(fake).me()
    assert external_host.requests == []


def test_attach_link_and_upload(fake, board, virtual_time):
    card = board[2]
    trello = client(fake)
    link = trello.attach_link(card["id"], "https://example.com/doc", "Doc")
    assert link.url == "https://example.com/doc" and link.name == "Doc" and not link.is_upload
    assert link.member_id == fake.me["id"]
    upload = trello.upload_attachment(card["id"], 'my "notes".txt', b"line\r\n--x\r\n", "text/plain")
    assert upload.is_upload and upload.bytes == 11 and upload.mime_type == "text/plain"
    assert upload.file_name == 'my "notes".txt'
    assert _download(fake, upload) == (11, b"line\r\n--x\r\n")
    assert [a.id for a in trello.attachments(card["id"])][-2:] == [link.id, upload.id]


@pytest.mark.parametrize("location", ["http://[bad", "/1/café/x", "/1/a b"])
def test_download_malformed_redirect_is_error(fake, board, virtual_time, location):
    att = fake.upload(board[2]["id"], "a.bin", b"first")
    fake.redirect_download(att["id"], location)
    with pytest.raises(KankanError) as exc:
        _download(fake, att)
    assert exc.value.status == Status.TRELLO_ERROR


def test_settings_transport_round_trip(fake_trello):
    from kankan.trello import TrelloClient
    from tests.fakes.fake_trello import KEY, TOKEN
    fake = fake_trello
    board = fake.add_board()
    lst = fake.add_list(board['id'], 'settings')
    card = fake.add_card(lst['id'], 'implementation')
    client = TrelloClient(KEY, TOKEN, base_url=fake.url, timeout=.2)
    fake.inject('POST', r'/1/cards/.*/checklists$', 'late_success')
    check = client.create_checklist(card['id'], 'claude')
    fake.inject('POST', r'/1/checklists/.*/checkItems$', 'late_success')
    item = client.create_check_item(check.id, 'sonnet · high', True, 1024)
    snap = client.snapshot(board['id'])
    assert snap.response_date is not None
    assert snap.cards[card['id']].checklists[0].items[0].state == 'complete'
    read = client.settings_cards(lst['id'])
    assert read.list_available and read.response_date is not None
    assert read.cards[0].checklists[0].items[0].name == 'sonnet · high'
    assert len(fake.state['checklists']) == 1
    client.move_check_item(card['id'], item.id, 512)
    assert client.settings_cards(lst['id']).cards[0].checklists[0].items[0].pos == 512
    client.delete_check_item(check.id, item.id)
    client.delete_check_item(check.id, item.id)
    comment = client.add_comment(card['id'], 'feedback', 'transport-test')
    client.delete_comment(card['id'], comment.id)
    client.delete_comment(card['id'], comment.id)
    assert client.comments(card['id']) == []
    client.archive_list(lst['id'])
    assert not client.settings_cards(lst['id']).list_available
    client.unarchive_list(lst['id'])
    assert client.settings_cards(lst['id']).list_available
    assert not client.settings_cards('missing').list_available


def test_settings_missing_or_bad_server_date(fake_trello):
    from kankan.trello import TrelloClient
    from tests.fakes.fake_trello import KEY, TOKEN
    board = fake_trello.add_board()
    lst = fake_trello.add_list(board['id'], 'settings')
    client = TrelloClient(KEY, TOKEN, base_url=fake_trello.url)
    fake_trello.response_date = 'bad date'
    assert client.settings_cards(lst['id']).response_date is None
    fake_trello.response_date = None
    assert client.snapshot(board['id']).response_date is None


# ---------------------------------------------------------------------- Q&A capabilities


ATTACHMENT_FIELD_NAMES = "id,name,fileName,url,bytes,mimeType,idMember,isUpload,date"


def test_card_read_returns_attachment_fields(fake, board, virtual_time):
    card = board[2]
    upload = fake.upload(card["id"], "notes.txt", b"hello", "text/plain")
    trello = client(fake)
    read = trello.card(card["id"])
    assert read.attachments == ["https://trello.com/c/Zz12Zz12/9-dep", upload["url"]]
    link, got = read.attachment_items
    assert got.id == upload["id"] and got.name == "notes.txt" and got.file_name == "notes.txt"
    assert got.url == upload["url"] and got.bytes == 5 and got.mime_type == "text/plain"
    assert got.member_id == fake.owner["id"] and got.is_upload is True and got.date == upload["date"] != ""
    assert not link.is_upload and link.url == "https://trello.com/c/Zz12Zz12/9-dep"
    assert trello.snapshot(board[0]["id"]).cards[card["id"]].attachment_items == read.attachment_items  # board reader T§28.3


def test_move_card_bottom(fake, board, virtual_time):
    b, backlog, card = board
    done = fake.add_list(b["id"], "Done")
    first = fake.add_card(done["id"], "a")
    second = fake.add_card(done["id"], "b")
    before = fake.request_count
    moved = client(fake).move_card(card["id"], done["id"], "bottom")
    assert moved.list_id == done["id"]
    assert fake.request_count == before + 2  # the move and the verification read
    assert fake.requests[-1][0] == "GET" and fake.requests[-1][1] == f"/1/cards/{card['id']}"
    cards = sorted((c for c in fake.state["cards"].values() if c["idList"] == done["id"]), key=lambda c: c["pos"])
    assert [c["id"] for c in cards] == [first["id"], second["id"], card["id"]]


def test_move_card_default_top_unchanged(fake, board, virtual_time):
    b, backlog, card = board
    done = fake.add_list(b["id"], "Done")
    first = fake.add_card(done["id"], "a")
    client(fake).move_card(card["id"], done["id"])
    cards = sorted((c for c in fake.state["cards"].values() if c["idList"] == done["id"]), key=lambda c: c["pos"])
    assert [c["id"] for c in cards] == [card["id"], first["id"]]


def test_comment_text_matches_posted_text(fake, board, virtual_time):
    card = board[2]
    text = "1/2 hello"
    posted = client(fake).add_comment(card["id"], text, "op-1")
    assert posted.text == trello_mod.comment_text(text, "op-1") == f"{text}\n\n{trello_mod.marker('op-1')}"
    assert fake.card_comments(card["id"])[-1] == trello_mod.comment_text(text, "op-1")


def test_fake_rejects_long_comment(fake, board, virtual_time):
    card = board[2]
    trello = client(fake)
    assert trello_mod.COMMENT_MAX == 16384
    op = "op-long"
    fits = "x" * (trello_mod.COMMENT_MAX - len(trello_mod.comment_text("", op)))
    trello.add_comment(card["id"], fits, op)
    assert len(fake.card_comments(card["id"])[-1]) == 16384
    with pytest.raises(KankanError) as exc:
        trello.add_comment(card["id"], fits + "x", "op-long2")
    assert exc.value.status == Status.TRELLO_ERROR


def test_update_comment_edits_the_comment_and_marks_the_card(fake, board, virtual_time):
    card = board[2]
    trello = client(fake)
    comment = trello.add_comment(card["id"], "before", "op-edit")
    date = fake.state["comments"][comment.id]["date"]
    effects = []
    trello.on_write = effects.append

    assert trello.update_comment(card["id"], comment.id, "edited text") is True

    assert fake.state["comments"][comment.id]["data"]["text"] == "edited text"
    assert fake.state["comments"][comment.id]["date"] == date
    assert [c.text for c in trello.comments(card["id"])] == ["edited text"]
    updates = [params for method, path, params in fake.request_params
               if (method, path) == ("PUT", f"/1/actions/{comment.id}")]
    assert updates == [{"text": "edited text"}]
    assert effects[-1].kind == "comment_edit" and effects[-1].card_id == card["id"]

    raw = trello._ok("PUT", f"/1/actions/{comment.id}", body={"text": "edited again"})
    assert raw["id"] == comment.id and raw["type"] == "commentCard" and raw["data"]["text"] == "edited again"


def test_update_comment_false_when_the_comment_is_gone(fake, board, virtual_time):
    card = board[2]
    trello = client(fake)
    assert trello.update_comment(card["id"], "0" * 24, "edited") is False
    comment = trello.add_comment(card["id"], "before", "op-gone")
    trello.delete_comment(card["id"], comment.id)
    assert trello.update_comment(card["id"], comment.id, "edited") is False


def test_update_comment_edits_only_kankans_own_comment_actions(fake, board, virtual_time):
    card = board[2]
    trello = client(fake)
    foreign = fake.user_comment(card["id"], "foreign")
    with pytest.raises(KankanError):
        trello.update_comment(card["id"], foreign["id"], "edited")
    assert fake.state["comments"][foreign["id"]]["data"]["text"] == "foreign"

    checklist = trello.create_checklist(card["id"], "Workflow")
    item = trello.create_check_item(checklist.id, "skip review phase", False, 1)
    trello.set_check_item(card["id"], item.id, True)
    action_id = fake.state["card_actions"][card["id"]][-1]["id"]
    with pytest.raises(KankanError):
        trello.update_comment(card["id"], action_id, "edited")


# ---------------------------------------------------------------- board reader support (board reader Task 2)

def test_read_board_returns_raw_payload_and_send_time(fake, board):
    import time
    b, _, card = board
    c = client(fake)
    before = time.time()
    read = c.read_board(b["id"])
    after = time.time()
    assert before <= read.sent_at <= after and read.response_date is not None
    assert any(raw["id"] == card["id"] for raw in read.payload["cards"])


def test_send_time_is_taken_before_the_request(fake, board):
    import time
    b, _, _ = board
    fake.response_delay = 0.3
    fake.inject("GET", r"/1/boards/", "delay")
    started = time.time()
    read = client(fake, timeout=2).read_board(b["id"])
    assert read.sent_at - started < 0.2 and time.time() - read.sent_at >= 0.3


def test_decoders_same_result_for_raw_and_live(fake, board):
    b, _, card = board
    c = client(fake)
    read = c.read_board(b["id"])
    assert trello_mod.decode_snapshot(read.payload, read.response_date, b["id"]) == c.snapshot(b["id"])
    raw_card = c.read_card(card["id"])
    assert trello_mod.decode_card(raw_card.payload) == c.card(card["id"])


def test_board_nested_card_decodes_like_card_read(fake, board):
    b, _, card = board
    fake.add_attachment(card["id"], "https://example.com/second", "second")
    checklist = fake.add_checklist(card["id"], "Settings") if hasattr(fake, "add_checklist") else None
    c = client(fake)
    nested = c.snapshot(b["id"]).cards[card["id"]]
    single = c.card(card["id"])
    assert nested.attachment_items == single.attachment_items and len(single.attachment_items) == 2
    assert [a.url for a in nested.attachment_items] == nested.attachments
    if checklist is not None:
        assert [x.id for x in nested.checklists] == [x.id for x in single.checklists]


def test_attachment_items_ordered_by_pos(fake, board):
    b, _, card = board
    second = fake.add_attachment(card["id"], "https://example.com/second", "second")
    second["pos"] = 1.0  # moved first in the card
    c = client(fake)
    assert c.card(card["id"]).attachment_items[0].id == second["id"]
    assert c.snapshot(b["id"]).cards[card["id"]].attachment_items[0].id == second["id"]


def test_read_card_none_when_deleted(fake, board):
    _, _, card = board
    fake.user_delete(card["id"])
    assert client(fake).read_card(card["id"]).payload is None


def test_board_comment_actions_pages_and_card_ids(fake, board):
    b, _, card = board
    fake.shuffled_comment_ids = True
    made = [fake.user_comment(card["id"], f"m{i}") for i in range(3)]
    c = client(fake)
    page = c.read_board_comments(b["id"], since=made[0]["date"], limit=1)
    assert [raw["id"] for raw in page.payload] == [made[2]["id"]]
    comments = [trello_mod.decode_comment(raw) for raw in c.read_board_comments(b["id"]).payload]
    assert [x.id for x in comments] == [m["id"] for m in reversed(made)]
    assert {x.card_id for x in comments} == {card["id"]}


def test_newest_comment_action_empty_board(fake, board):
    b, _, _ = board
    assert client(fake).read_board_comments(b["id"], limit=1).payload == []


def test_comments_ordered_and_paged_by_date(fake, board):
    _, _, card = board
    fake.shuffled_comment_ids = True
    made = [fake.user_comment(card["id"], f"m{i}") for i in range(120)]  # three pages of 50
    got = client(fake).comments(card["id"])
    assert [x.id for x in got] == [m["id"] for m in made]
    since = client(fake).comments(card["id"], since=made[59]["date"])
    assert [x.id for x in since] == [m["id"] for m in made[60:]]
    raw = client(fake).read_comments(card["id"]).payload
    assert [r["id"] for r in raw] == [m["id"] for m in made]


def test_set_card_name(fake, board):
    """C11 (qapool T§29.10): a title written with set_card_name reads back unchanged, non-ASCII prefix included."""
    _, _, card = board
    c = client(fake)
    name = "\U0001F7E2\U0001F525 What is it?"
    assert c.set_card_name(card["id"], name).name == name
    assert c.card(card["id"]).name == name
    assert ("PUT", f"/1/cards/{card['id']}") in fake.requests


WRITE_EFFECTS = [
    ("move_card", lambda c, ids: c.move_card(ids["card"], ids["list"]), ("card", "card")),
    ("add_label", lambda c, ids: c.add_label(ids["card"], ids["label"]), ("card", "card")),
    ("remove_label", lambda c, ids: c.remove_label(ids["card"], ids["label"]), ("card", "card")),
    ("set_card_desc", lambda c, ids: c.set_card_desc(ids["card"], "d"), ("card", "card")),
    ("set_card_name", lambda c, ids: c.set_card_name(ids["card"], "n"), ("card", "card")),
    ("attach_link", lambda c, ids: c.attach_link(ids["card"], "https://example.com/x", "x"), ("card", "card")),
    ("add_comment", lambda c, ids: c.add_comment(ids["card"], "t", "op-1"), ("comment", "card")),
    ("create_card", lambda c, ids: c.create_card(ids["list"], "n"), ("card_set", "list")),
    ("delete_card", lambda c, ids: c.delete_card(ids["card"]), ("card_set", "card")),
    ("create_list", lambda c, ids: c.create_list(ids["board"], "L"), ("board", None)),
    ("archive_list", lambda c, ids: c.archive_list(ids["list"]), ("board", None)),
    ("set_board_desc", lambda c, ids: c.set_board_desc(ids["board"], "x"), ("board", None)),
    ("create_label", lambda c, ids: c.create_label(ids["board"], "L", "red"), ("board", None)),
]


@pytest.mark.parametrize("name,write,expected", WRITE_EFFECTS, ids=[w[0] for w in WRITE_EFFECTS])
def test_on_write_called_for_each_write_kind(fake, board, name, write, expected):
    b, backlog, card = board
    label = next(iter(l for l in fake.state["labels"].values() if l["idBoard"] == b["id"]))
    if name == "remove_label":
        fake.state["cards"][card["id"]]["idLabels"].append(label["id"])
    c = client(fake)
    effects = []
    c.on_write = effects.append
    write(c, {"card": card["id"], "list": backlog["id"], "board": b["id"], "label": label["id"]})
    kind, target = expected
    assert effects and effects[-1].kind == kind
    if target == "card":
        assert effects[-1].card_id == card["id"]


def test_on_write_check_items_mark_their_card(fake, board):
    _, _, card = board
    c = client(fake)
    checklist = c.create_checklist(card["id"], "Settings")
    effects = []
    c.on_write = effects.append
    item = c.create_check_item(checklist.id, "x", False, 1, card_id=card["id"])
    c.delete_check_item(checklist.id, item.id, card_id=card["id"])
    assert [(e.kind, e.card_id) for e in effects] == [("card", card["id"])] * 2


def test_on_write_check_item_without_card_marks_board(fake, board):
    _, _, card = board
    c = client(fake)
    checklist = c.create_checklist(card["id"], "Settings")
    effects = []
    c.on_write = effects.append
    c.create_check_item(checklist.id, "x", False, 1)
    assert effects[-1].kind == "board"


def test_on_write_called_after_timeout(fake, board):
    _, backlog, card = board
    c = client(fake, timeout=0.25)
    effects = []
    c.on_write = effects.append
    fake.inject("PUT", r"/1/cards/", "timeout", times=10)
    with pytest.raises(KankanError):
        c.move_card(card["id"], backlog["id"])
    assert effects and effects[-1].card_id == card["id"]


# ---------------------------------------------------------------- board-reads T§2, T§4, T§5: opt-in combined reads
def _spy(monkeypatch, c):
    sent = []
    original = c._request

    def request(method, path, params=None, *args, **kwargs):
        sent.append((method, path, dict(params or {})))
        return original(method, path, params, *args, **kwargs)
    monkeypatch.setattr(c, "_request", request)
    return sent


def test_card_read_parameters_with_and_without_comments(fake, board, monkeypatch):
    _, _, card = board
    c = client(fake)
    sent = _spy(monkeypatch, c)
    c.read_card(card["id"])
    c.read_card(card["id"], comments=True)
    assert sent[0][2] == trello_mod._CARD_PARAMS
    assert sent[1][2] == trello_mod.CARD_WITH_COMMENTS_PARAMS
    assert sent[1][2]["actions_limit"] == "1000" and sent[1][2]["fields"] == trello_mod._CARD_PARAMS["fields"]


def test_board_read_parameters_with_and_without_members(fake, board, monkeypatch):
    board_, _, _ = board
    c = client(fake)
    sent = _spy(monkeypatch, c)
    c.read_board(board_["id"])
    c.board_payload(board_["id"])
    c.read_board(board_["id"], members=True)
    assert sent[0][2] == sent[1][2] == trello_mod._BOARD_PARAMS
    assert "idMembers" not in sent[0][2]["card_fields"]
    assert sent[2][2] == trello_mod.BOARD_WITH_MEMBERS_PARAMS
    assert sent[2][2]["card_fields"].endswith(",idMembers") and sent[2][2]["memberships"] == "all"


def test_recovery_reads_keep_todays_parameters(fake, board, monkeypatch):
    """board-reads T§1: the client's own reads never send the combined parameters."""
    _, backlog, card = board
    c = client(fake)
    sent = _spy(monkeypatch, c)
    c.card(card["id"])
    c.comments(card["id"])
    c.find_comment(card["id"], "op-x")
    c.move_card(card["id"], backlog["id"])
    for _, path, params in sent:
        assert "actions" not in params and "memberships" not in params, (path, params)
        if path.endswith("/actions"):
            assert params["limit"] == "1000"  # M2's larger page is the only change they see


@pytest.mark.parametrize("mode,requests", [("refuse", 2), ("ignore", 1)])
def test_card_read_refused_combination(fake, board, mode, requests):
    _, _, card = board
    fake.user_comment(card["id"], "hello")
    fake.nested_comments = mode
    c = client(fake)
    before = fake.request_count
    read = c.read_card(card["id"], comments=True)
    assert read.refused and "actions" not in read.payload and read.payload["id"] == card["id"]
    assert fake.request_count - before == requests


def test_card_read_malformed_actions_is_a_refusal(fake, board, monkeypatch):
    _, _, card = board
    c = client(fake)
    original = c._request

    def request(method, path, params=None, *args, **kwargs):
        response = original(method, path, params, *args, **kwargs)
        if params and params.get("actions") == "commentCard":
            return type(response)(response.status, dict(response.payload, actions=[{"id": "x"}]), response.response_date)
        return response
    monkeypatch.setattr(c, "_request", request)
    read = c.read_card(card["id"], comments=True)
    assert read.refused and "actions" not in read.payload


def test_card_read_nested_400_then_404_is_gone_and_not_refused(fake, board):
    missing = "5f00000000000000000fffff"
    fake.inject("GET", f"/1/cards/{missing}$", "400")
    read = client(fake).read_card(missing, comments=True)
    assert read.payload is None and not read.refused


def test_card_read_nested_400_twice(fake, board):
    _, _, card = board
    fake.inject("GET", "/1/cards/Zz99Zz99$", "400", times=2)
    assert client(fake).read_card("Zz99Zz99", comments=True).payload is None  # a short link: gone
    fake.inject("GET", f"/1/cards/{card['id']}$", "400", times=2)
    with pytest.raises(KankanError) as err:
        client(fake).read_card(card["id"], comments=True)
    assert err.value.status == Status.TRELLO_ERROR


def test_card_read_nested_retry_200_is_refused(fake, board):
    _, _, card = board
    fake.inject("GET", f"/1/cards/{card['id']}$", "400")
    read = client(fake).read_card(card["id"], comments=True)
    assert read.refused and read.payload["id"] == card["id"]


def test_short_link_read_rejects_missing_archive_state(fake, board, monkeypatch):
    _, _, card = board
    c = client(fake)
    original = c._request

    def omit_archive_state(*args, **kwargs):
        response = original(*args, **kwargs)
        response.payload.pop("closed")
        return response

    monkeypatch.setattr(c, "_request", omit_archive_state)
    with pytest.raises(KankanError, match="invalid archive state") as error:
        c.read_card(card["shortLink"])
    assert error.value.status == Status.TRELLO_ERROR


def test_board_read_members_400_then_retry(fake, board):
    board_, _, _ = board
    fake.inject("GET", f"/1/boards/{board_['id']}$", "400")
    read = client(fake).read_board(board_["id"], members=True)
    assert read.refused and "memberships" not in read.payload and read.payload["cards"]


def test_comment_pages_of_1000_with_ties_at_the_boundary(fake, board):
    """board-reads T§4: comments sharing the boundary millisecond are neither lost nor duplicated."""
    _, _, card = board
    # 40 groups of 30 comments sharing a millisecond: the first page of 1000 ends inside a group
    made = [fake.user_comment(card["id"], f"m{i}", date=f"2026-12-01T10:00:{i // 30:02d}.000Z") for i in range(1200)]
    before = fake.request_count
    got = client(fake, timeout=5, max_retries=0).read_comments(card["id"]).payload
    assert sorted(a["id"] for a in got) == sorted(m["id"] for m in made) and len(got) == 1200
    assert [(a["date"], a["id"]) for a in got] == sorted((a["date"], a["id"]) for a in got)
    assert fake.request_count - before == 2


@pytest.mark.parametrize("count,requests", [(120, 1), (999, 1), (1000, 2), (1001, 2)])
def test_comment_page_counts(fake, board, count, requests):
    _, _, card = board
    for i in range(count):
        fake.user_comment(card["id"], f"m{i}", date=f"2026-12-01T{i // 3600:02d}:{(i // 60) % 60:02d}:{i % 60:02d}.000Z")
    before = fake.request_count
    assert len(client(fake, timeout=5, max_retries=0).read_comments(card["id"]).payload) == count
    assert fake.request_count - before == requests


def test_comment_pages_without_progress_fail(fake, board):
    _, _, card = board
    for i in range(1001):
        fake.user_comment(card["id"], f"m{i}", date="2026-12-01T10:00:00.000Z")
    with pytest.raises(KankanError, match="could not be paged"):
        client(fake, timeout=5, max_retries=0).read_comments(card["id"])


def test_just_after_adds_one_millisecond():
    assert trello_mod.just_after("2026-12-01T10:00:59.999Z") == "2026-12-01T10:01:00.000Z"
    assert trello_mod.just_after("2026-12-01T10:00:00.000Z") == "2026-12-01T10:00:00.001Z"


# ---------------------------------------------------------------- turbo-mode T§4.1, T§5.1, T§5.2
def test_rate_limit_hook_fires_before_sleep_even_when_retry_succeeds(fake, board, monkeypatch):
    b = board[0]
    c = client(fake)
    events = []
    seen_before_sleep = []
    c.on_rate_limit = events.append
    monkeypatch.setattr(clock, "sleep", lambda _s: seen_before_sleep.append(len(events)))
    fake.inject("GET", f"/1/boards/{b['id']}$", "429", times=1, retry_after="7")
    snap = c.snapshot(b["id"])
    assert snap.board_id == b["id"]
    assert seen_before_sleep == [1]
    assert events == [trello_mod.RateLimitEvent("GET", f"/1/boards/{b['id']}", 7.0)]


def test_rate_limit_hook_parses_retry_after_date_and_missing(fake, board, monkeypatch):
    from datetime import datetime, timezone
    b = board[0]
    c = client(fake)
    events = []
    sleeps = []
    c.on_rate_limit = events.append
    monkeypatch.setattr(clock, "now", lambda: datetime(2026, 12, 15, 0, 0, 0, tzinfo=timezone.utc))
    monkeypatch.setattr(clock, "sleep", sleeps.append)
    fake.inject("GET", f"/1/boards/{b['id']}$", "429", times=1, retry_after="Tue, 15 Dec 2026 00:00:25 GMT")
    c.snapshot(b["id"])
    fake.inject("GET", f"/1/boards/{b['id']}$", "429", times=1, retry_after=None)
    c.snapshot(b["id"])
    assert [e.retry_after for e in events] == [25.0, None]
    assert sleeps == [0.5, 0.5]  # non-purge _once retry delay keeps allow_date=False


def test_rate_limit_hook_sanitizes_query_percent_encoding_and_secrets(fake):
    from urllib.parse import quote
    c = client(fake)
    events = []
    c.on_rate_limit = events.append
    encoded_key = quote(KEY, safe="")
    encoded_path = f"/1/cards/%66{KEY[1:]}/{quote(TOKEN, safe='')}/%20x?key={KEY}&token={TOKEN}"
    c._report_rate_limit("POST", encoded_path, 3.0)
    assert events == [trello_mod.RateLimitEvent("POST", "/1/cards/[redacted]/[redacted]/ x", 3.0)]
    events.clear()
    c._report_rate_limit("GET", f"/1/test/{encoded_key}?token={TOKEN}", None)
    assert events == [trello_mod.RateLimitEvent("GET", "/1/test/[redacted]", None)]
    assert KEY not in events[0].path and TOKEN not in events[0].path


def test_rate_limit_hook_error_does_not_disrupt_retry(fake, board, virtual_time):
    b = board[0]
    c = client(fake)

    def boom(_event):
        raise RuntimeError("hook failed")
    c.on_rate_limit = boom
    fake.inject("GET", f"/1/boards/{b['id']}$", "429", times=1)
    assert c.snapshot(b["id"]).board_id == b["id"]


def test_rate_bucket_throttling_never_calls_rate_limit_hook(monkeypatch, virtual_time):
    c = trello_mod.TrelloClient(KEY, TOKEN)
    events = []
    c.on_rate_limit = events.append
    bucket = trello_mod._RateBucket(limit=2, window=10.0)
    monkeypatch.setattr(trello_mod, "_BUCKET", bucket)
    for _ in range(3):
        bucket.take()
    assert virtual_time[0] >= 9.0
    assert events == []


def test_download_429_same_origin_reports_and_retries(fake, board, virtual_time):
    att = fake.upload(board[2]["id"], "a.bin", CONTENT)
    c = client(fake)
    events = []
    c.on_rate_limit = events.append
    fake.inject("GET", "/download/", "429", times=1, retry_after="3")
    out = io.BytesIO()
    assert c.download(_api_path(att), out, 10 ** 7, clock.monotonic() + 15.0) == len(CONTENT)
    assert out.getvalue() == CONTENT
    assert events == [trello_mod.RateLimitEvent("GET", _api_path(att), 3.0)]


def test_download_429_same_origin_redirect_reports_redirected_path(fake, board, virtual_time):
    first = fake.upload(board[2]["id"], "a.bin", b"first")
    second = fake.upload(board[2]["id"], "b.bin", CONTENT)
    fake.redirect_download(first["id"], _api_path(second))
    fake.inject("GET", f"/attachments/{second['id']}/download/", "429", times=1, retry_after="2")
    c = client(fake)
    events = []
    c.on_rate_limit = events.append
    out = io.BytesIO()
    assert c.download(_api_path(first), out, 10 ** 7, clock.monotonic() + 15.0) == len(CONTENT)
    assert events == [trello_mod.RateLimitEvent("GET", _api_path(second), 2.0)]


def test_download_429_cross_origin_and_bounce_back_ignored(fake, board, virtual_time):
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    att = fake.upload(board[2]["id"], "a.bin", b"first")
    target = fake.upload(board[2]["id"], "b.bin", CONTENT)
    mode = ["429"]
    counts = {"429": 0}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if mode[0] == "429" and counts["429"] == 0:
                counts["429"] += 1
                self.send_response(429)
                self.send_header("Retry-After", "1")
                self.send_header("Content-Length", "0")
                self.end_headers()
            elif mode[0] == "bounce":
                self.send_response(302)
                self.send_header("Location", fake.url + _api_path(target))
                self.send_header("Content-Length", "0")
                self.end_headers()
            else:
                self.send_response(200)
                self.send_header("Content-Length", str(len(CONTENT)))
                self.end_headers()
                self.wfile.write(CONTENT)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        other_origin = f"http://localhost:{server.server_address[1]}"
        c = client(fake)
        events = []
        c.on_rate_limit = events.append
        fake.redirect_download(att["id"], other_origin + "/cdn/a.bin")
        out = io.BytesIO()
        assert c.download(_api_path(att), out, 10 ** 7, clock.monotonic() + 15.0) == len(CONTENT)
        assert counts["429"] == 1 and events == []

        mode[0] = "bounce"
        before_sleep = virtual_time[0]
        fake.inject("GET", f"/attachments/{target['id']}/download/", "429", times=1, retry_after="4")
        out = io.BytesIO()
        with pytest.raises(KankanError, match="HTTP 401"):
            c.download(_api_path(att), out, 10 ** 7, clock.monotonic() + 15.0)
        assert virtual_time[0] - before_sleep == 4.0 and events == []
    finally:
        server.shutdown()
        server.server_close()


def test_board_read_plugin_data_params_and_decode(fake, board, monkeypatch):
    b = board[0]
    fake.set_board_plugin_data(b["id"], "plug1", {"turboActivityAt": 123456})
    c = client(fake)
    sent = _spy(monkeypatch, c)
    plain = c.read_board(b["id"])
    with_pd = c.read_board(b["id"], plugin_data=True)
    with_both = c.read_board(b["id"], members=True, plugin_data=True)
    c.board_payload(b["id"])
    assert "pluginData" not in sent[0][2] and "pluginData" not in sent[3][2]
    assert sent[1][2] == dict(trello_mod._BOARD_PARAMS, pluginData="true")
    assert sent[2][2] == dict(trello_mod.BOARD_WITH_MEMBERS_PARAMS, pluginData="true")
    assert not plain.plugin_data_refused and "pluginData" not in plain.payload
    assert not with_pd.plugin_data_refused and len(with_pd.payload["pluginData"]) == 1
    assert not with_both.plugin_data_refused and not with_both.refused
    snap = trello_mod.decode_snapshot(
        dict(with_pd.payload, pluginData=[with_pd.payload["pluginData"][0], "bad", 42]),
        with_pd.response_date, b["id"],
    )
    assert len(snap.plugin_data) == 1
    assert trello_mod.decode_snapshot(dict(plain.payload, pluginData="oops"), None, b["id"]).plugin_data == []
    assert trello_mod.decode_snapshot(plain.payload, None, b["id"]).plugin_data == []


def test_board_read_plugin_data_fallbacks_and_members_independence(fake, board, monkeypatch):
    b = board[0]
    c = client(fake)

    # pluginData refused alone (members=False)
    fake.board_plugin_data = "refuse"
    before = fake.request_count
    read = c.read_board(b["id"], plugin_data=True)
    assert read.plugin_data_refused and not read.refused and "pluginData" not in read.payload
    assert fake.request_count - before == 2

    # pluginData refused with members=True (keeps valid memberships)
    before = fake.request_count
    read = c.read_board(b["id"], members=True, plugin_data=True)
    assert read.plugin_data_refused and not read.refused and isinstance(read.payload.get("memberships"), list)
    assert fake.request_count - before == 2

    # pluginData refused with members=True, retry=False (still retries without pluginData and validates memberships)
    before = fake.request_count
    read = c.read_board(b["id"], members=True, retry=False, plugin_data=True)
    assert read.plugin_data_refused and not read.refused and isinstance(read.payload.get("memberships"), list)
    assert fake.request_count - before == 2

    # memberships refused, pluginData served: must NOT falsely mark plugin_data_refused
    fake.board_plugin_data = "serve"
    fake.board_memberships = "refuse"
    before = fake.request_count
    read = c.read_board(b["id"], members=True, plugin_data=True)
    assert read.refused and not read.plugin_data_refused and "memberships" not in read.payload
    assert fake.request_count - before == 3

    # memberships refused, pluginData served, retry=False: returns (None, ..., refused=True, plugin_data_refused=False)
    before = fake.request_count
    read = c.read_board(b["id"], members=True, retry=False, plugin_data=True)
    assert read.payload is None and read.refused and not read.plugin_data_refused
    assert fake.request_count - before == 2

    # absent pluginData ("ignore") and empty list are NOT refusals
    fake.board_memberships = "serve"
    fake.board_plugin_data = "ignore"
    read = c.read_board(b["id"], plugin_data=True)
    assert not read.plugin_data_refused and "pluginData" not in read.payload
    fake.board_plugin_data = "serve"
    read = c.read_board(b["id"], plugin_data=True)
    assert not read.plugin_data_refused and read.payload["pluginData"] == []

    # retry without pluginData returns 200 with malformed memberships -> both refused flags set
    fake.board_plugin_data = "refuse"
    original = c._request

    def bad_memberships(method, path, params=None, *args, **kwargs):
        resp = original(method, path, params, *args, **kwargs)
        if params and params.get("memberships") == "all" and "pluginData" not in params and resp.status == 200:
            return type(resp)(resp.status, dict(resp.payload, memberships="invalid"), resp.response_date)
        return resp
    monkeypatch.setattr(c, "_request", bad_memberships)
    read = c.read_board(b["id"], members=True, plugin_data=True)
    assert read.plugin_data_refused and read.refused and "memberships" not in read.payload
    monkeypatch.setattr(c, "_request", original)

    # non-list pluginData on 200 strips key and sets plugin_data_refused
    fake.board_plugin_data = "serve"

    def bad_pd(method, path, params=None, *args, **kwargs):
        resp = original(method, path, params, *args, **kwargs)
        if params and params.get("pluginData") == "true" and resp.status == 200:
            return type(resp)(resp.status, dict(resp.payload, pluginData={"bad": 1}), resp.response_date)
        return resp
    monkeypatch.setattr(c, "_request", bad_pd)
    read = c.read_board(b["id"], members=True, plugin_data=True)
    assert read.plugin_data_refused and not read.refused and "pluginData" not in read.payload


def test_read_board_user_activity_params_types_and_refusals(fake, board, monkeypatch):
    b, backlog, card = board
    done = fake.add_list(b["id"], "Done")
    label = fake.add_label(b["id"], "Bug")
    c = client(fake)
    checklist = c.create_checklist(card["id"], "Workflow")
    item = c.create_check_item(checklist.id, "Check", False, 1)
    fake.user_comment(card["id"], "hi")
    fake.user_tick_check_item(card["id"], item.id)
    fake.user_move(card["id"], done["id"])
    fake.user_rename(card["id"], "Renamed")
    fake.user_label(card["id"], label["id"])
    fake.user_add_card_member(card["id"], fake.owner["id"])
    att = fake.add_attachment(card["id"], "https://example.com/x", "x")
    fake.remove_attachment(card["id"], att["id"])
    fake.user_archive(card["id"])

    sent = _spy(monkeypatch, c)
    read = c.read_board_user_activity(b["id"], since=None, limit=50)
    assert not read.refused and read.response_date is not None
    assert sent[-1][2] == {"filter": "all", "fields": "idMemberCreator,date,type", "limit": "50"}
    keys = [(a.date, a.id) for a in read.actions]
    assert keys == sorted(keys, reverse=True)
    types = {a.type for a in read.actions}
    assert {"createCard", "commentCard", "updateCheckItemStateOnCard", "updateCard",
            "addLabelToCard", "addMemberToCard", "addAttachmentToCard", "deleteAttachmentFromCard"} <= types

    since = read.actions[-1].date
    newer = c.read_board_user_activity(b["id"], since=since, limit=5)
    assert sent[-1][2]["since"] == since and sent[-1][2]["limit"] == "5"
    assert len(newer.actions) == 5 and all(a.date > since for a in newer.actions)

    fake.refuse_board_user_activity = True
    refused = c.read_board_user_activity(b["id"], since=None)
    assert refused.refused and refused.actions == []

    fake.refuse_board_user_activity = False
    fake.inject("GET", f"/1/boards/{b['id']}/actions$", "404")
    not_found = c.read_board_user_activity(b["id"], since=None)
    assert not_found.refused and not_found.actions == []

    original = c._request
    monkeypatch.setattr(c, "_request", lambda *a, **kw: trello_mod.Response(200, {"not": "a list"}))
    with pytest.raises(KankanError) as exc:
        c.read_board_user_activity(b["id"], since=None)
    assert exc.value.status == Status.TRELLO_ERROR
    monkeypatch.setattr(c, "_request", original)


# ---------------------------------------------------------------------- card pluginData and board Power-Ups
def test_board_read_card_plugin_data_params_and_decode(fake, board, monkeypatch):
    b, _, card = board
    fake.set_card_plugin_data(card["id"], "plug1", {"presenceAt": 123456})
    c = client(fake)
    sent = _spy(monkeypatch, c)
    plain = c.read_board(b["id"])
    with_cards = c.read_board(b["id"], members=True, plugin_data=True, card_plugin_data=True)
    assert "card_pluginData" not in sent[0][2]
    assert sent[1][2] == dict(trello_mod.BOARD_WITH_MEMBERS_PARAMS, pluginData="true", card_pluginData="true")
    assert not plain.card_plugin_data and not plain.card_plugin_data_refused
    assert with_cards.card_plugin_data and not with_cards.card_plugin_data_refused

    snap = trello_mod.decode_snapshot(with_cards.payload, with_cards.response_date, b["id"], with_cards.sent_at,
                                      with_cards.card_plugin_data)
    assert snap.sent_at == with_cards.sent_at and snap.has_card_plugin_data
    assert snap.cards[card["id"]].plugin_data == [trello_mod.PluginData("plug1", '{"presenceAt": 123456}')]
    assert snap.plugin_data == []  # the board's own entries are apart
    without = trello_mod.decode_snapshot(plain.payload, None, b["id"])
    assert without.sent_at is None and not without.has_card_plugin_data
    assert without.cards[card["id"]].plugin_data == []


def test_card_plugin_data_decoding_keeps_only_well_formed_entries():
    entries = ["bad", {"idPlugin": "", "value": "{}"}, {"idPlugin": "p", "value": 1}, {"value": "{}"},
               {"idPlugin": "p", "value": "{}"}, {"idPlugin": "q", "value": "x", "scope": "card", "access": "private"}]
    card = trello_mod.decode_card({"id": "c1", "pluginData": entries})
    assert card.plugin_data == [trello_mod.PluginData("p", "{}", "", ""),
                                trello_mod.PluginData("q", "x", "card", "private")]
    assert trello_mod.decode_card({"id": "c1", "pluginData": {"idPlugin": "p"}}).plugin_data == []


@pytest.mark.parametrize("members, retry", [(False, True), (True, True), (True, False)])
def test_card_plugin_data_refusal_is_dropped_first(fake, board, members, retry):
    b = board[0]
    fake.card_plugin_data = "refuse"
    c = client(fake)
    before = fake.request_count
    read = c.read_board(b["id"], members=members, retry=retry, plugin_data=True, card_plugin_data=True)
    assert fake.request_count - before == 2
    assert read.card_plugin_data_refused and not read.card_plugin_data
    assert not read.plugin_data_refused and not read.refused and read.payload["pluginData"] == []
    assert isinstance(read.payload.get("memberships"), list) == members


@pytest.mark.parametrize("status", [401, 403])
@pytest.mark.parametrize("board_readable", [True, False])
def test_card_plugin_data_permission_fallback_preserves_board_auth_errors(fake, board, status, board_readable):
    board_id = board[0]["id"]
    fake.inject("GET", f"/1/boards/{board_id}$", str(status), times=1 if board_readable else 2)
    c = client(fake)
    if board_readable:
        read = c.read_board(board_id, card_plugin_data=True)
        assert read.card_plugin_data_refused and not read.card_plugin_data
        assert read.payload["name"] == board[0]["name"]
    else:
        with pytest.raises(KankanError) as exc:
            c.read_board(board_id, card_plugin_data=True)
        assert exc.value.status == Status.CONFIG_ERROR
    assert [params.get("card_pluginData") for _, _, params in fake.request_params[-2:]] == ["true", None]


@pytest.mark.parametrize("attribute, flags, requests", [
    ("board_plugin_data", (False, True), 3),
    ("board_memberships", (True, False), 4),
])
def test_another_refusal_does_not_mark_card_plugin_data(fake, board, attribute, flags, requests):
    b = board[0]
    setattr(fake, attribute, "refuse")
    c = client(fake)
    before = fake.request_count
    read = c.read_board(b["id"], members=True, plugin_data=True, card_plugin_data=True)
    assert fake.request_count - before == requests
    assert not read.card_plugin_data_refused and not read.card_plugin_data
    assert (read.refused, read.plugin_data_refused) == flags


def test_card_plugin_data_retry_validates_memberships(fake, board, monkeypatch):
    b = board[0]
    fake.card_plugin_data = "refuse"
    c = client(fake)
    original = c._request

    def bad_memberships(method, path, params=None, *args, **kwargs):
        resp = original(method, path, params, *args, **kwargs)
        if resp.status == 200:
            return type(resp)(resp.status, dict(resp.payload, memberships="invalid"), resp.response_date)
        return resp
    monkeypatch.setattr(c, "_request", bad_memberships)
    read = c.read_board(b["id"], members=True, card_plugin_data=True)
    assert read.refused and read.card_plugin_data_refused and "memberships" not in read.payload


def test_read_board_plugins_params_refusals_and_errors(fake, board, monkeypatch):
    b = board[0]
    fake.add_board_plugin(b["id"], "p1", "kankan", "https://example.com/power-up/index.html")
    fake.add_board_plugin(b["id"], "p2", "off", "https://example.com/other", enabled=False)
    c = client(fake)
    read = c.read_board_plugins(b["id"])
    assert not read.refused and read.response_date is not None and [p["id"] for p in read.payload] == ["p1"]
    assert fake.request_params[-1][1:] == (f"/1/boards/{b['id']}/plugins", {"filter": "enabled"})

    fake.refuse_board_plugins = True
    refused = c.read_board_plugins(b["id"])
    assert refused.refused and refused.payload == []
    fake.refuse_board_plugins = False
    fake.inject("GET", f"/1/boards/{b['id']}/plugins$", "404")
    assert c.read_board_plugins(b["id"]).refused

    monkeypatch.setattr(c, "_request", lambda *a, **kw: trello_mod.Response(200, {"not": "a list"}))
    with pytest.raises(KankanError) as exc:
        c.read_board_plugins(b["id"])
    assert exc.value.status == Status.TRELLO_ERROR


@pytest.mark.parametrize("status", [401, 403])
def test_board_plugins_permission_refusal_is_unsupported(fake, board, status):
    board_id = board[0]["id"]
    fake.inject("GET", f"/1/boards/{board_id}/plugins$", str(status))
    result = client(fake).read_board_plugins(board_id)
    assert result.refused and result.payload == []
