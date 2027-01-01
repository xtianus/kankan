import pytest

pytestmark = pytest.mark.trello_live


def test_live_snapshot_move_label_comment(live_board, run_prefix):
    client, board, created = live_board
    me = client.me()
    assert me["id"]
    first = client.create_list(board["id"], f"{run_prefix} A")
    created["lists"].append(first.id)
    second = client.create_list(board["id"], f"{run_prefix} B")
    created["lists"].append(second.id)
    card = client.create_card(first.id, f"{run_prefix} card")
    created["cards"].append(card.id)
    label = client.create_label(board["id"], f"{run_prefix} label", "green")
    created["labels"].append(label.id)
    snap = client.snapshot(board["id"])
    assert card.id in snap.cards and first.id in snap.lists and label.id in snap.labels
    assert client.list_info(first.id).name == f"{run_prefix} A"
    moved = client.move_card(card.id, second.id)
    assert moved.list_id == second.id
    client.add_label(card.id, label.id)
    client.add_label(card.id, label.id)
    assert label.id in client.card(card.short).label_ids
    client.remove_label(card.id, label.id)
    comment = client.add_comment(card.id, "live test", f"{run_prefix}-op")
    again = client.add_comment(card.id, "live test", f"{run_prefix}-op")
    assert comment.text.endswith(f"`kankan:{run_prefix}-op`")
    comments = client.comments(card.id)
    assert any(c.id == comment.id for c in comments) and again.id
    desc = client.board(board["id"])["desc"]
    client.set_board_desc(board["id"], desc)
    assert client.member(me["username"])["id"] == me["id"]
    assert client.card_creator(card.id)[0] == me["id"]  # the token's owner created it
    assert me["id"] in {member_id for member_id, _, _ in client.board_members(board["id"])}
    client.delete_label(label.id)
    created["labels"].remove(label.id)
    client.archive_list(second.id)
    assert client.list_info(second.id).closed


def test_live_attachments(live_board, run_prefix):
    """Upload, link, listing and download on real Trello; pins the download URL shape `download_path` accepts."""
    import io

    from kankan import attachments, clock
    from kankan.trello import DownloadTooLarge
    client, board, created = live_board
    lst = client.create_list(board["id"], f"{run_prefix} attachments")
    created["lists"].append(lst.id)
    card = client.create_card(lst.id, f"{run_prefix} attachments")
    created["cards"].append(card.id)
    content = b"hello attachments\n"
    client.upload_attachment(card.id, "kankan probe.txt", content, "text/plain")
    client.attach_link(card.id, "https://example.com/spec.html", "spec link")
    upload, link = client.attachments(card.id)
    assert upload.is_upload and upload.bytes == len(content) == 18 and upload.member_id == client.me()["id"]
    assert not link.is_upload and link.url == "https://example.com/spec.html"
    path = attachments.download_path(client.base_url, upload.url, card.id, upload.id)
    assert path is not None, upload.url
    buf = io.BytesIO()
    assert client.download(path, buf, 1024, clock.monotonic() + 30) == len(content)
    assert buf.getvalue() == content
    with pytest.raises(DownloadTooLarge):
        client.download(path, io.BytesIO(), 4, clock.monotonic() + 30)


def test_live_settings_checklist_and_comment_deletion(live_board, run_prefix):
    client, board, created = live_board
    lst = client.create_list(board['id'], f'{run_prefix} settings')
    created['lists'].append(lst.id)
    card = client.create_card(lst.id, f'{run_prefix} implementation')
    created['cards'].append(card.id)
    checklist = client.create_checklist(card.id, 'codex')
    item = client.create_check_item(checklist.id, 'model · high', True, 1024)
    read = client.settings_cards(lst.id)
    assert read.list_available and read.response_date is not None
    assert read.cards[0].checklists[0].items[0].state == 'complete'
    snap = client.snapshot(board['id'])
    assert any(c.id == checklist.id for c in snap.cards[card.id].checklists)
    client.move_check_item(card.id, item.id, 512)
    comment = client.add_comment(card.id, 'settings feedback', f'{run_prefix}-settings')
    client.delete_comment(card.id, comment.id)
    assert all(c.id != comment.id for c in client.comments(card.id))
    client.delete_check_item(checklist.id, item.id)
    client.archive_list(lst.id)
    assert not client.settings_cards(lst.id).list_available
    client.unarchive_list(lst.id)
    assert client.settings_cards(lst.id).list_available


def test_live_create_checklist_at_numeric_position(live_board, run_prefix):
    from kankan import checklists

    client, board, created = live_board
    lst = client.create_list(board["id"], f"{run_prefix} checklist position")
    created["lists"].append(lst.id)
    card = client.create_card(lst.id, f"{run_prefix} checklist position")
    created["cards"].append(card.id)
    created["cards"].append(card.id)
    workflow = client.create_checklist(card.id, checklists.WORKFLOW)
    current = client.card(card.id)
    assert current is not None
    pos = checklists.position_above(current, checklists.WORKFLOW)
    assert pos is not None
    commands = client.create_checklist(card.id, checklists.USER_COMMANDS, pos=pos)

    saved = client.card(card.id)
    assert saved is not None
    positions = {c.id: c.pos for c in saved.checklists}
    assert positions[commands.id] < positions[workflow.id]


def test_live_qa_capabilities(live_board, run_prefix):
    """The comment length limit, `pos=bottom` moves and the C1 attachment fields (with `date`) on real Trello."""
    from kankan import trello as trello_mod
    from kankan.errors import KankanError
    client, board, created = live_board
    lst = client.create_list(board["id"], f"{run_prefix} qa")
    created["lists"].append(lst.id)
    other = client.create_list(board["id"], f"{run_prefix} qa target")
    created["lists"].append(other.id)
    card = client.create_card(lst.id, f"{run_prefix} qa card")
    created["cards"].append(card.id)
    resident = client.create_card(other.id, f"{run_prefix} resident")
    created["cards"].append(resident.id)
    # M1: 16 384 characters are accepted, one more is rejected
    op = f"{run_prefix}-long"
    fits = "x" * (trello_mod.COMMENT_MAX - len(trello_mod.comment_text("", op)))
    posted = client.add_comment(card.id, fits, op)
    assert len(posted.text) == trello_mod.COMMENT_MAX
    with pytest.raises(KankanError):
        client.add_comment(card.id, fits + "x", f"{op}2")
    # C3: pos=bottom puts the card after the cards already in the list
    moved = client.move_card(card.id, other.id, "bottom")
    assert moved.list_id == other.id and moved.pos > client.card(resident.id).pos
    # C1 and F2: the attachment fields, with the creation date
    client.upload_attachment(card.id, "kankan_qa.txt", b"qa\n", "text/plain")
    client.attach_link(card.id, "https://example.com/qa", "qa link")
    read = client.card(card.short)
    assert len(read.attachment_items) == 2 and len(read.attachments) == 2
    for item in read.attachment_items + client.attachments(card.id):
        assert item.id and item.url and item.member_id and item.date.startswith("20")
    upload = next(a for a in read.attachment_items if a.is_upload)
    assert upload.file_name == "kankan_qa.txt" and upload.bytes == 3


def test_card_desc_update_round_trip(live_board, run_prefix):
    """C9 (card instructions T§23.8): a description written with set_card_desc reads back unchanged."""
    client, board, created = live_board
    lst = client.create_list(board["id"], f"{run_prefix} desc")
    created["lists"].append(lst.id)
    card = client.create_card(lst.id, f"{run_prefix} desc card", "old")
    created["cards"].append(card.id)
    text = "spec\n\n```\n## agent: claude review\nInstructions for claude review go here.\n```\n"
    assert client.set_card_desc(card.id, text).desc == text
    assert client.card(card.id).desc == text


def _actions(client, board_id, **params):
    """M7: the board's comment actions, newest first (board reader technical §28.9)."""
    query = {"filter": "commentCard", "limit": "1000", **{k: str(v) for k, v in params.items()}}
    return client._ok("GET", f"/1/boards/{board_id}/actions", query)


def test_live_board_comment_actions(live_board, run_prefix):
    """Board reader Task 0: M7 pages and `since` exclusive; `since`/`before` naming a deleted comment; the same
    action IDs, ordered by creation, in the board-wide and the per-card read; edits and deletions not reported."""
    client, board, created = live_board
    lst = client.create_list(board["id"], f"{run_prefix} m7")
    created["lists"].append(lst.id)
    card = client.create_card(lst.id, f"{run_prefix} m7")
    created["cards"].append(card.id)
    ids = [client.add_comment(card.id, f"m7 {i}", f"{run_prefix}-m7-{i}").id for i in range(4)]
    # Action IDs of one second are NOT ordered by creation (only their first 8 hex digits, the second, are):
    # M7 orders by and filters `since`/`before` on each action's date (milliseconds), which follows creation.
    listed = _actions(client, board["id"], since=ids[0])
    dates = {a["id"]: a["date"] for a in listed}
    assert [a["id"] for a in listed][:3] == [ids[3], ids[2], ids[1]]
    assert dates[ids[1]] < dates[ids[2]] < dates[ids[3]]
    newest = _actions(client, board["id"], limit=1)
    assert [a["id"] for a in newest] == [ids[-1]]
    after_first = [a["id"] for a in _actions(client, board["id"], since=ids[0])]
    assert after_first[:3] == [ids[3], ids[2], ids[1]] and ids[0] not in after_first  # newest first, exclusive
    page = [a["id"] for a in _actions(client, board["id"], since=ids[0], limit=2)]
    assert page == [ids[3], ids[2]]
    rest = [a["id"] for a in _actions(client, board["id"], since=ids[0], before=page[-1], limit=2)]
    assert rest == [ids[1]]
    per_card = [c.id for c in client.comments(card.id)]
    assert sorted(per_card) == sorted(ids)
    assert all(a["data"]["card"]["id"] == card.id for a in _actions(client, board["id"], since=ids[0]))
    client.delete_comment(card.id, ids[1])
    after_delete = [a["id"] for a in _actions(client, board["id"], since=ids[1])]
    # A deleted cursor falls back to the second in its ID: nothing later is lost, but earlier comments of that
    # second come back too, so a cursor keeps its date and the reader filters on it.
    assert ids[1] not in after_delete and {ids[2], ids[3]} <= set(after_delete)
    before_deleted = [a["id"] for a in _actions(client, board["id"], before=ids[1], since=ids[0])]
    assert ids[2] not in before_deleted and ids[3] not in before_deleted
    assert client.update_comment(card.id, ids[2], "m7 edited") is True
    again = {a["id"]: a for a in _actions(client, board["id"], since=ids[0])}
    assert set(again) == {ids[2], ids[3]} and again[ids[2]]["data"]["text"] == "m7 edited"  # no new action
    assert again[ids[2]]["date"] == dates[ids[2]]  # an edit keeps the date
    by_date = [a["id"] for a in _actions(client, board["id"], since=dates[ids[2]])]
    assert by_date == [ids[3]]  # since=<ISO date> is accepted and exclusive
    per_card = [a["id"] for a in client._ok("GET", f"/1/cards/{card.id}/actions",
                                            {"filter": "commentCard", "since": dates[ids[2]]})]
    assert per_card == [ids[3]]


def test_live_attachment_pos_in_board_and_card_reads(live_board, run_prefix):
    """Board reader Task 0: `pos`, `date` and `idMember` of attachments in the nested board read and the card read."""
    client, board, created = live_board
    lst = client.create_list(board["id"], f"{run_prefix} pos")
    created["lists"].append(lst.id)
    card = client.create_card(lst.id, f"{run_prefix} pos")
    created["cards"].append(card.id)
    client.attach_link(card.id, "https://example.com/a", "a")
    client.attach_link(card.id, "https://example.com/b", "b")
    fields = "id,name,fileName,url,bytes,mimeType,idMember,isUpload,pos,date"
    data = client._ok("GET", f"/1/boards/{board['id']}", {"cards": "open", "card_fields": "name",
                                                         "card_attachments": "true", "card_attachment_fields": fields,
                                                         "checklists": "all"})
    nested = next(c for c in data["cards"] if c["id"] == card.id)["attachments"]
    assert len(nested) == 2 and all("pos" in a and "date" in a and "idMember" in a for a in nested)
    single = client._ok("GET", f"/1/cards/{card.id}", {"attachments": "true", "attachment_fields": fields})
    assert [a["id"] for a in sorted(single["attachments"], key=lambda a: a["pos"])] == \
        [a["id"] for a in sorted(nested, key=lambda a: a["pos"])]
    assert "checklists" in data


def test_live_board_reader_comments_and_attachment_order(live_board, run_prefix, tmp_path, monkeypatch):
    """Board reader Task 12: the comment log and the attachment order through `BoardReader` on real Trello."""
    from kankan.boardreader import LIVE, BoardReader, max_age
    monkeypatch.delenv("KANKAN_TEST_NO_CACHE", raising=False)
    client, board, created = live_board
    reader = BoardReader(tmp_path / "kankan", client, board["id"])
    client.on_write = reader.on_write
    lst = client.create_list(board["id"], f"{run_prefix} reader")
    created["lists"].append(lst.id)
    card = client.create_card(lst.id, f"{run_prefix} reader")
    created["cards"].append(card.id)
    first = client.add_comment(card.id, "r0", f"{run_prefix}-r0")
    _, point = reader.new_comments(card.id, first.date, LIVE)
    made = [client.add_comment(card.id, f"r{i}", f"{run_prefix}-r{i}") for i in range(1, 4)]
    comments, point = reader.new_comments(card.id, point, max_age(60))  # kankan's comments marked the log
    assert [c.id for c in comments] == [m.id for m in made] and point == made[-1].date
    assert reader.new_comments(card.id, point, LIVE)[0] == []
    a = client.attach_link(card.id, "https://example.com/a", "a")
    b = client.attach_link(card.id, "https://example.com/b", "b")
    order = [x.id for x in reader.card(card.id, LIVE).attachment_items]
    assert order == [a.id, b.id] == [x.id for x in reader.snapshot(LIVE).cards[card.id].attachment_items]


def test_live_card_read_with_nested_comments(live_board, run_prefix):
    """board-reads T§9.4: C1 with the full fields and the nested comments, as the board reader sends it."""
    client, board, created = live_board
    lst = client.create_list(board["id"], f"{run_prefix} nested")
    created["lists"].append(lst.id)
    card = client.create_card(lst.id, f"{run_prefix} nested")
    created["cards"].append(card.id)
    client.attach_link(card.id, "https://example.com/nested.html", "nested link")
    checklist = client.create_checklist(card.id, "Workflow")
    client.create_check_item(checklist.id, "item", False, card_id=card.id)
    posted = [client.add_comment(card.id, f"nested {i}", f"{run_prefix}-n{i}") for i in range(3)]
    read = client.read_card(card.id, comments=True)
    assert not read.refused
    payload = read.payload
    for field in ("name", "desc", "idBoard", "idList", "pos", "idLabels", "url", "shortLink", "closed",
                  "dateLastActivity", "idMembers"):
        assert field in payload, field
    assert [a["url"] for a in payload["attachments"]] == ["https://example.com/nested.html"]
    assert [c["name"] for c in payload["checklists"]] == ["Workflow"]
    actions = payload["actions"]
    assert [a["id"] for a in actions] == [c.id for c in reversed(posted)]  # newest first
    for action in actions:
        assert action["type"] == "commentCard" and action["data"]["card"]["id"] == card.id
        assert action["idMemberCreator"] and action["memberCreator"]["username"] and action["date"]


def test_live_board_read_with_memberships(live_board, run_prefix):
    """board-reads T§9.4: B3's members variant returns B6's memberships and each open card's members."""
    client, board, created = live_board
    lst = client.create_list(board["id"], f"{run_prefix} members")
    created["lists"].append(lst.id)
    card = client.create_card(lst.id, f"{run_prefix} members")
    created["cards"].append(card.id)
    read = client.read_board(board["id"], members=True)
    assert not read.refused
    nested = {(m["idMember"], m["member"]["username"], m["memberType"]) for m in read.payload["memberships"]}
    assert nested == set(client.board_members(board["id"]))
    assert all(isinstance(c.get("idMembers"), list) for c in read.payload["cards"])
    assert any(c["id"] == card.id for c in read.payload["cards"])


def test_live_comment_page_of_1000_and_before(live_board, run_prefix):
    """board-reads T§9.4: M2 with ``limit=1000`` returns 60 comments in one page, newest first; ``before`` is
    exclusive and returns only older comments."""
    from kankan.trello import _COMMENT_PARAMS, COMMENT_PAGE, just_after
    client, board, created = live_board
    lst = client.create_list(board["id"], f"{run_prefix} page")
    created["lists"].append(lst.id)
    card = client.create_card(lst.id, f"{run_prefix} page")
    created["cards"].append(card.id)
    posted = [client.add_comment(card.id, f"page {i}", f"{run_prefix}-p{i}") for i in range(60)]
    page = client._ok("GET", f"/1/cards/{card.id}/actions", dict(_COMMENT_PARAMS, limit=str(COMMENT_PAGE)))
    assert len(page) == 60 and [a["id"] for a in page] == [c.id for c in reversed(posted)]
    middle = page[30]["date"]
    older = client._ok("GET", f"/1/cards/{card.id}/actions",
                       dict(_COMMENT_PARAMS, limit=str(COMMENT_PAGE), before=middle))
    assert older and all(a["date"] < middle for a in older)
    including = client._ok("GET", f"/1/cards/{card.id}/actions",
                           dict(_COMMENT_PARAMS, limit=str(COMMENT_PAGE), before=just_after(middle)))
    assert page[30]["id"] in {a["id"] for a in including}
    assert [c["id"] for c in client.read_comments(card.id).payload] == [c.id for c in posted]


def test_live_board_activity_has_both_action_types(live_board, run_prefix):
    """Fast-poll T§2 (M13): one board-wide read with the combined filter returns the comments and the check-item
    state changes, each with its author, its date and `data.card.id`."""
    client, board, created = live_board
    lst = client.create_list(board["id"], f"{run_prefix} m13")
    created["lists"].append(lst.id)
    card = client.create_card(lst.id, f"{run_prefix} m13")
    created["cards"].append(card.id)
    checklist = client.create_checklist(card.id, "Workflow")
    item = client.create_check_item(checklist.id, "skip all tests", False, 1024)
    client.set_check_item(card.id, item.id, True)
    client.add_comment(card.id, "m13", f"{run_prefix}-m13")
    read = client.read_board_activity(board["id"], None)
    assert not read.refused and read.response_date is not None
    mine = [a for a in read.actions if a.data.get("card", {}).get("id") == card.id]
    assert {a.type for a in mine} == {"commentCard", "updateCheckItemStateOnCard"}
    assert all(a.member_id and a.date for a in mine)
    assert [a.date for a in read.actions] == sorted((a.date for a in read.actions), reverse=True)


def test_live_fast_poll_window_opens_after_a_late_notice(live_board, run_prefix, tmp_path, monkeypatch):
    """Fast-poll T§7 Live: a member's tick noticed after the window's own duration (but within the opening horizon)
    still opens a full window, counted from the read that noticed it; a second tick extends it and silence closes it.
    Only the bot's credentials are configured, so the bot stands for the board member (`notify.input_members`); the
    rest is the production path, with real Trello reads, dates and `Date` headers."""
    import time

    from kankan import fastpoll, gitutil, notify, tune
    from kankan.boardreader import LIVE, BoardReader
    from kankan.config import Config, Paths
    from kankan.project import Project
    from kankan.refstore import RefStore
    from kankan.trello import ActivityRead
    from tests.helpers import write_settings

    client, board, created = live_board
    repo = tmp_path / "proj"
    repo.mkdir()
    gitutil.out(repo, ["init", "-q", "-b", "main"])
    tune.ensure_structure(repo)
    # a horizon of 6 + 5 + 5 = 16 s
    write_settings(repo, {"fast_window_seconds": 6, "fast_poll_seconds": 1, "settings_poll_seconds": 5,
                          "wait_poll_seconds": 5})
    paths = Paths.discover(repo, raw={})
    paths.kankan_dir.mkdir(parents=True, exist_ok=True)
    me = client.me()["id"]
    cfg = Config(board_id=board["id"], board_short=board.get("shortLink", ""), registry_id="live", lists={},
                 labels={}, kankan_member_id=me)
    reader = BoardReader(paths.kankan_dir, client, board["id"])
    client.on_write = reader.on_write
    project = Project(paths=paths, cfg=cfg, main_checkout=repo, refs=RefStore(repo, "kankan-agents", schema=2),
                      trello=client, board=reader)
    monkeypatch.setattr(notify, "input_members", lambda project, fresh=None: {me})
    activity_returns: list[float] = []
    board_activity = reader.board_activity

    def timed_board_activity(since: str | None, limit: int = 1000) -> ActivityRead:
        read = board_activity(since, limit)
        activity_returns.append(time.time())
        return read

    monkeypatch.setattr(reader, "board_activity", timed_board_activity)

    lst = client.create_list(board["id"], f"{run_prefix} fastpoll")
    created["lists"].append(lst.id)
    cfg.lists["kankan"] = lst.id  # the title indicator checks the card's list
    card = client.create_card(lst.id, "Analysis Agents")
    created["cards"].append(card.id)
    checklist = client.create_checklist(card.id, "claude")
    first = client.create_check_item(checklist.id, "item one", False, 1024)
    second = client.create_check_item(checklist.id, "item two", False, 2048)

    def observe() -> list[fastpoll.Window]:
        watched = reader.snapshot(LIVE).cards[card.id]
        fastpoll.observe(project, [watched])
        return fastpoll.windows(project)

    assert observe() == []  # the first read only places the cursor
    client.set_check_item(card.id, first.id, True)
    time.sleep(9)  # past the window's 6 s, within the 16 s horizon
    activity_read_count = len(activity_returns)
    opened = observe()
    assert [w.card_id for w in opened] == [card.id]
    assert len(activity_returns) > activity_read_count
    noticed_read_returned_at = activity_returns[activity_read_count]
    assert 5.9 <= opened[0].expires_at - noticed_read_returned_at <= 7  # counted from that activity read
    client.set_check_item(card.id, second.id, True)
    time.sleep(1.5)
    extended = observe()
    assert [w.card_id for w in extended] == [card.id] and extended[0].expires_at > opened[0].expires_at
    time.sleep(7)
    assert observe() == []  # closed 6 s after the last notice


def test_live_check_item_history_of_a_card(live_board, run_prefix):
    """Setting-confirmation T§1 (M11): the card's action history has every tick and untick, also a round trip and the
    ones of a deleted item, with ``data.checklist.id``, the author and a millisecond date near the card's activity;
    ``since`` and ``before`` are exclusive and page over it."""
    client, board, created = live_board
    lst = client.create_list(board["id"], f"{run_prefix} m11")
    created["lists"].append(lst.id)
    card = client.create_card(lst.id, f"{run_prefix} m11")
    created["cards"].append(card.id)
    first, second = client.create_checklist(card.id, "devin"), client.create_checklist(card.id, "claude")
    kept = client.create_check_item(first.id, "paid", False, 1024)
    deleted = client.create_check_item(second.id, "medium", False, 1024)
    created_ticked = client.create_check_item(second.id, "high", True, 2048)
    client.set_check_item(card.id, kept.id, True)
    client.set_check_item(card.id, kept.id, False)
    client.set_check_item(card.id, deleted.id, True)
    client.delete_check_item(second.id, deleted.id)
    client.delete_check_item(second.id, created_ticked.id)

    params = {"filter": "updateCheckItemStateOnCard", "fields": "type,idMemberCreator,date,data", "limit": "1000"}
    rows = client._ok("GET", f"/1/cards/{card.id}/actions", params)
    assert [(r["data"]["checkItem"]["id"], r["data"]["checkItem"]["state"]) for r in rows] == [
        (deleted.id, "complete"), (kept.id, "incomplete"), (kept.id, "complete")]
    assert [r["data"]["checklist"]["id"] for r in rows] == [second.id, first.id, first.id]
    assert {r["idMemberCreator"] for r in rows} == {client.me()["id"]}
    middle = rows[1]["date"]
    assert [r["id"] for r in client._ok("GET", f"/1/cards/{card.id}/actions", dict(params, since=middle))] == [rows[0]["id"]]
    assert [r["id"] for r in client._ok("GET", f"/1/cards/{card.id}/actions", dict(params, before=middle))] == [rows[2]["id"]]
    page = client._ok("GET", f"/1/cards/{card.id}/actions", dict(params, limit="2"))
    assert [r["id"] for r in page] == [r["id"] for r in rows[:2]]
    assert [a.id for a in client.check_item_history(card.id, middle, page=2)] == [r["id"] for r in rows[:2]]
    client._ok("DELETE", f"/1/checklists/{second.id}")  # the actions of a deleted checklist keep its ID too
    left = client.check_item_history(card.id, rows[-1]["date"])
    assert [(a.id, a.data["checklist"]["id"]) for a in left] == [(r["id"], r["data"]["checklist"]["id"]) for r in rows]


def test_live_card_rename_activity_and_archived(live_board, run_prefix):
    """Fast-poll indicator T§5: observe rename activity and rename an archived card by ID."""
    import time

    client, board, created = live_board
    lst = client.create_list(board["id"], f"{run_prefix} rename")
    created["lists"].append(lst.id)
    card = client.create_card(lst.id, f"{run_prefix} rename")
    created["cards"].append(card.id)
    before = client.card(card.id)
    assert before is not None
    time.sleep(1.1)
    renamed = client.set_card_name(card.id, f"\U0001F525 {before.name}")
    after = client.card(card.id)
    assert renamed.name == f"\U0001F525 {before.name}"
    assert after is not None and after.name == renamed.name
    assert renamed.last_activity and after.last_activity == renamed.last_activity
    print(f"Rename advanced dateLastActivity: {renamed.last_activity != before.last_activity}")

    client.archive_card(card.id)
    archived = client.card(card.id)
    assert archived is not None and archived.closed is True and archived.name == renamed.name
    cleaned = client.set_card_name(card.id, before.name)
    archived_after = client.card(card.id)
    assert cleaned.closed is True and cleaned.name == before.name
    assert archived_after is not None and archived_after.closed is True and archived_after.name == before.name


def test_live_rename_check_item_preserves_state_and_position(live_board, run_prefix):
    """Global-pause T§8: renaming an item preserves its tick and its position."""
    client, board, created = live_board
    lst = client.create_list(board["id"], f"{run_prefix} rename item")
    created["lists"].append(lst.id)
    card = client.create_card(lst.id, f"{run_prefix} rename item")
    created["cards"].append(card.id)
    checklist = client.create_checklist(card.id, "Commands")
    first = client.create_check_item(checklist.id, "first", False, 1024)
    target = client.create_check_item(checklist.id, "old", True, 2048)
    last = client.create_check_item(checklist.id, "last", False, 3072)
    client.rename_check_item(card.id, target.id, "new")
    read = client.card(card.id)
    [found] = [c for c in read.checklists if c.id == checklist.id]
    assert [i.id for i in found.items] == [first.id, target.id, last.id]
    renamed = found.items[1]
    assert renamed.name == "new" and renamed.state == "complete" and renamed.pos == target.pos


def test_live_archived_card_takes_the_usage_file_and_comment(live_board, run_prefix):
    """card-cost T§9: F4, F5, M1 and M2 on an archived card, which a finished card may be when its report is posted."""
    client, board, created = live_board
    lst = client.create_list(board["id"], f"{run_prefix} usage")
    created["lists"].append(lst.id)
    card = client.create_card(lst.id, f"{run_prefix} usage")
    created["cards"].append(card.id)
    client.archive_card(card.id)
    first = client.upload_attachment(card.id, "card-cost.md", b"one\n")
    client.delete_attachment(card.id, first.id)
    second = client.upload_attachment(card.id, "card-cost.md", b"three\n")
    assert [(a.id, a.bytes) for a in client.attachments(card.id)] == [(second.id, 6)]
    posted = client.comment_once(card.id, "tokens", f"{run_prefix}-usage")
    assert client.comment_once(card.id, "tokens", f"{run_prefix}-usage").id == posted.id
    live = client.card(card.id)
    assert live is not None and live.closed


def test_live_board_plugin_data_and_user_activity(live_board):
    """Turbo mode T§9 (B3 pluginData, M15): read-only check that `read_board(..., members=True, plugin_data=True)`
    is accepted and decodes `plugin_data`, and `read_board_user_activity` returns `Action` entries newest first."""
    from kankan.trello import Action, decode_snapshot

    client, board, _ = live_board
    board_read = client.read_board(board["id"], members=True, plugin_data=True)
    assert not board_read.refused
    assert not board_read.plugin_data_refused
    snap = decode_snapshot(board_read.payload, board_read.response_date, board["id"], board_read.sent_at)
    assert isinstance(snap.plugin_data, list)
    assert all(isinstance(entry, dict) for entry in snap.plugin_data)

    activity = client.read_board_user_activity(board["id"], since=None, limit=10)
    assert not activity.refused
    assert activity.response_date is not None
    assert isinstance(activity.actions, list)
    assert all(isinstance(a, Action) for a in activity.actions)
    assert len(activity.actions) <= 10
    assert [a.date for a in activity.actions] == sorted((a.date for a in activity.actions), reverse=True)


def test_live_board_card_plugin_data_and_plugins(live_board):
    """Trello Power-Up T§8.3 (B3 card_pluginData, B10): read-only check that `read_board` accepts
    `card_plugin_data=True` alongside Turbo's `plugin_data=True` and decodes card `plugin_data`, and
    `read_board_plugins` returns the board's enabled plugins list."""
    from kankan.trello import PluginData, decode_snapshot

    client, board, _ = live_board
    board_read = client.read_board(board["id"], members=True, plugin_data=True, card_plugin_data=True)
    assert not board_read.refused
    assert not board_read.plugin_data_refused
    assert not board_read.card_plugin_data_refused
    assert board_read.card_plugin_data
    snap = decode_snapshot(board_read.payload, board_read.response_date, board["id"], board_read.sent_at,
                           board_read.card_plugin_data)
    assert snap.has_card_plugin_data
    assert snap.sent_at == board_read.sent_at
    assert isinstance(snap.plugin_data, list)
    assert all(isinstance(entry, dict) for entry in snap.plugin_data)
    assert all(
        isinstance(card.plugin_data, list) and all(isinstance(entry, PluginData) for entry in card.plugin_data)
        for card in snap.cards.values()
    )

    plugins_read = client.read_board_plugins(board["id"])
    assert not plugins_read.refused
    assert isinstance(plugins_read.payload, list)
    for plugin in plugins_read.payload:
        assert isinstance(plugin, dict)
        assert isinstance(plugin.get("id"), str) and plugin["id"]
        assert plugin.get("name") is None or isinstance(plugin["name"], str)
        assert plugin.get("iframeConnectorUrl") is None or isinstance(plugin["iframeConnectorUrl"], str)
