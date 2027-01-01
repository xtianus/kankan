"""The readers of the harness records (card-cost T§2, T§11), over invented records."""
import json
import os
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest

from kankan import partners, tokenusage
from kankan.tokenusage import Counts, Reading

CWD = "/work/tree.one/impl-claude-1"
SLUG = "-work-tree-one-impl-claude-1"
BASE = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc).timestamp()
SINCE, UNTIL = BASE, BASE + 3600


def iso(offset: float, digits: int = 3) -> str:
    text = datetime.fromtimestamp(BASE + offset, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    return f"{text}.{'1' * digits}Z"


def write(path: Path, *records, tail: str = "", mtime: float = BASE + 100) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [r if isinstance(r, str) else json.dumps(r, separators=(",", ":")) for r in records]
    path.write_text("".join(line + "\n" for line in lines) + tail)
    os.utime(path, (mtime, mtime))
    return path


def ids(reading):
    return [s.id for s in reading.sessions]


# ---------------------------------------------------------------------- values

def test_counts_add_keeps_unreported_kinds():
    total = Counts()
    total.add(Counts(input=1, output=None))
    total.add(Counts(input=2, cache_read=3))
    assert total.as_dict() == {"input": 3, "cache_write": None, "cache_read": 3, "output": None}
    assert Counts.from_dict(total.as_dict()) == total
    assert Counts.from_dict({"input": True, "output": -1}) == Counts()


def test_partners_exports_the_moved_helpers():
    assert partners.resolve_store is tokenusage.resolve_store
    assert partners.SESSION_STORES is tokenusage.SESSION_STORES


def test_store_of_each_harness(tmp_path):
    env = {"HOME": str(tmp_path)}
    assert tokenusage.store("claude", env, CWD) == tmp_path / ".claude"
    assert tokenusage.store("codex", {"CODEX_HOME": str(tmp_path / "c")}, CWD) == tmp_path / "c"
    assert tokenusage.store("devin", env, CWD) == tmp_path / ".local/share/devin/cli"
    assert tokenusage.store("devin", {"XDG_DATA_HOME": str(tmp_path / "x")}, CWD) == tmp_path / "x/devin/cli"
    assert tokenusage.store("other", env, CWD) is None


def test_missing_stores_are_empty_not_unreadable(tmp_path):
    for harness in ("claude", "codex", "devin", "other"):
        reading = tokenusage.sessions(harness, tmp_path / "none", CWD, SINCE, UNTIL)
        assert (reading.sessions, reading.unreadable) == ([], False)
    assert tokenusage.prompted(tmp_path / "none", CWD, "x", SINCE) == (set(), Reading())


# ---------------------------------------------------------------------- Claude Code

def usage(i=1, w=2, r=3, o=4, **more):
    return {"input_tokens": i, "cache_creation_input_tokens": w, "cache_read_input_tokens": r, "output_tokens": o,
            **more}


def answer(key, at=10, model="claude-a", **more):
    return {"type": "assistant", "timestamp": iso(at),
            "message": {"id": key, "model": model, "usage": usage(), **more}}


def claude(tmp_path, name="s1", *records, **kwargs):
    return write(tmp_path / "projects" / SLUG / f"{name}.jsonl", *records, **kwargs)


def read_claude(tmp_path, since=SINCE, until=UNTIL):
    return tokenusage.sessions("claude", tmp_path, CWD, since, until)


def test_claude_counts_each_message_id_once_also_across_files(tmp_path):
    claude(tmp_path, "s1", answer("m1"), answer("m1"), answer("m2"))
    claude(tmp_path, "s2", answer("m1"), answer("m3"))  # a fork copies the parent's entries
    reading = read_claude(tmp_path)
    assert [(s.id, s.requests, s.uncounted) for s in reading.sessions] == [("s1", 2, 0), ("s2", 1, 0)]
    assert reading.sessions[0].models == {"claude-a": Counts(2, 4, 6, 8)}
    assert not reading.unreadable


def test_claude_advisor_iterations_are_counted_under_their_model(tmp_path):
    iterations = [dict(usage(1, 0, 0, 5), type="message"),
                  dict(usage(100, 0, 0, 7), type="advisor_message", model="claude-advisor")]
    record = answer("m1")
    record["message"]["usage"] = usage(1, 0, 0, 5, iterations=iterations)
    claude(tmp_path, "s1", record)
    session = read_claude(tmp_path).sessions[0]
    assert session.requests == 1
    assert session.models == {"claude-a": Counts(1, 0, 0, 5), "claude-advisor": Counts(100, 0, 0, 7)}


def test_claude_bad_iteration_leaves_the_others_counted(tmp_path):
    record = answer("m1")
    record["message"]["usage"] = usage(1, 0, 0, 5, iterations=[usage(1, 0, 0, 5), {"model": "x", "output_tokens": "?"}])
    claude(tmp_path, "s1", record)
    reading = read_claude(tmp_path)
    assert reading.unreadable and reading.sessions[0].models == {"claude-a": Counts(1, 0, 0, 5)}


def test_claude_synthetic_entries_and_answers_without_usage(tmp_path):
    silent = answer("m2")
    del silent["message"]["usage"]
    claude(tmp_path, "s1", answer("m1", model="<synthetic>"), silent, {"type": "user", "timestamp": iso(1)})
    session = read_claude(tmp_path).sessions[0]
    assert (session.requests, session.uncounted, session.models) == (0, 1, {})


def silent_answer(key, at=10):
    record = answer(key, at)
    del record["message"]["usage"]
    return record


def test_claude_answers_without_usage_are_uncounted_not_unreadable(tmp_path):
    claude(tmp_path, "s1", answer("m1"), silent_answer("m2"), silent_answer("m2"))
    reading = read_claude(tmp_path)
    assert [(s.requests, s.uncounted) for s in reading.sessions] == [(1, 1)]
    assert not reading.unreadable and not reading.failed


def test_claude_usage_on_a_later_copy_satisfies_the_answer(tmp_path):
    claude(tmp_path, "s1", silent_answer("m1"), answer("m1"), silent_answer("m1"), silent_answer("m2"))
    claude(tmp_path, "s2", answer("m2"))
    reading = read_claude(tmp_path)
    assert [(s.id, s.requests, s.uncounted) for s in reading.sessions] == [("s1", 1, 0), ("s2", 1, 0)]


def refuse(monkeypatch, name):
    """Opening the file ``name`` fails with an I/O error, also when the tests run as root."""
    original = Path.open

    def failing(self, *args, **kwargs):
        if self.name == name:
            raise OSError(5, "Input/output error")
        return original(self, *args, **kwargs)
    monkeypatch.setattr(Path, "open", failing)


def test_claude_io_errors_fail_and_malformed_records_do_not(tmp_path, monkeypatch):
    claude(tmp_path, "s1", "{broken", answer("m1"))
    reading = read_claude(tmp_path)
    assert reading.unreadable and not reading.failed
    refuse(monkeypatch, "s1.jsonl")
    reading = read_claude(tmp_path)
    assert reading.unreadable and reading.failed


def test_claude_subagent_files_count_in_their_session(tmp_path):
    claude(tmp_path, "s1", answer("m1"))
    write(tmp_path / "projects" / SLUG / "s1" / "subagents" / "agent-a.jsonl", answer("m2", model=None))
    session, = read_claude(tmp_path).sessions
    assert session.requests == 2 and set(session.models) == {"claude-a", "unknown"}


def test_claude_window_limits_old_files_and_later_sessions(tmp_path):
    claude(tmp_path, "s1", answer("before", -1), answer("first", 0), answer("last", 3599), answer("after", 3600))
    claude(tmp_path, "old", answer("o"), mtime=BASE - 1)
    claude(tmp_path, "later", answer("l", 3700), mtime=BASE + 3800)
    write(tmp_path / "projects" / "-another-folder" / "x.jsonl", answer("x"))
    reading = read_claude(tmp_path)
    assert ids(reading) == ["s1"]
    assert reading.sessions[0].requests == 2
    assert reading.sessions[0].created_at == BASE - 1 + 0.111


def test_claude_by_id_reads_the_named_sessions_however_old_or_late(tmp_path):
    claude(tmp_path, "old", answer("o"), mtime=BASE - 1)
    claude(tmp_path, "later", answer("l", 3700), mtime=BASE + 3800)
    claude(tmp_path, "other", answer("z"))
    reading = tokenusage.by_id("claude", tmp_path, CWD, ["old", "later", "gone"], SINCE, UNTIL + 1000)
    assert ids(reading) == ["later", "old"] and not reading.unreadable


def test_claude_partial_last_line_is_ignored(tmp_path):
    claude(tmp_path, "s1", answer("m1"), tail='{"type":"assist')
    reading = read_claude(tmp_path)
    assert reading.sessions[0].requests == 1 and not reading.unreadable


def test_claude_bad_records_are_unreadable_and_leave_the_rest(tmp_path):
    cases = [
        "{broken", "[1]", {"type": "assistant", "message": "text"},
        answer("b1", model="claude-a", usage=usage(i=-1)), answer("b2", usage=usage(o=True)),
        answer("b3", usage="none"), {**answer("b4"), "timestamp": "nonsense"},
    ]
    for number, case in enumerate(cases):
        root = tmp_path / str(number)
        claude(root, "s1", case, answer("good"))
        reading = read_claude(root)
        assert reading.unreadable, case
        assert reading.sessions[0].requests == 1, case


def test_an_unreadable_file_does_not_hide_the_readable_ones(tmp_path):
    claude(tmp_path, "a", answer("m1"))
    claude(tmp_path, "b", answer("m2")).chmod(0)
    reading = read_claude(tmp_path)
    if os.geteuid():
        assert reading.unreadable
    assert reading.sessions[0].requests == 1


# ---------------------------------------------------------------------- Codex

def meta(sid, cwd=CWD, at=1, parent=None):
    source = "exec" if parent is None else {"subagent": {"thread_spawn": {"parent_thread_id": parent}}}
    return {"timestamp": iso(at), "type": "session_meta",
            "payload": {"id": sid, "session_id": parent or sid, "cwd": cwd, "timestamp": iso(at), "source": source}}


def context(model):
    return {"timestamp": iso(2), "type": "turn_context", "payload": {"model": model}}


def tokens(total, at=10, i=100, cached=60, write_=10, o=5, info=True):
    last = {"input_tokens": i, "cached_input_tokens": cached, "output_tokens": o, "reasoning_output_tokens": 3}
    if write_ is not None:
        last["cache_write_input_tokens"] = write_
    payload = {"type": "token_count", "info": None if not info else {
        "total_token_usage": {"total_tokens": total}, "last_token_usage": last}}
    return {"timestamp": iso(at), "type": "event_msg", "payload": payload}


def codex(tmp_path, sid, *records, **kwargs):
    return write(tmp_path / "sessions" / "2026" / "12" / "20" / f"rollout-2026-12-20T10-00-00-{sid}.jsonl",
                 *records, **kwargs)


def read_codex(tmp_path, since=SINCE, until=UNTIL):
    return tokenusage.sessions("codex", tmp_path, CWD, since, until)


def test_codex_last_usage_repeats_model_changes_and_mapping(tmp_path):
    codex(tmp_path, "t1", meta("t1"), context("gpt-a"), tokens(100, info=False), tokens(100), tokens(100),
          context("gpt-b"), tokens(250, write_=None, i=20, cached=30, o=7), {"type": "response_item", "payload": {}})
    session, = read_codex(tmp_path).sessions
    assert (session.requests, session.uncounted) == (2, 0)
    assert session.models == {"gpt-a": Counts(30, 10, 60, 5), "gpt-b": Counts(0, None, 30, 7)}


def test_codex_model_without_turn_context_is_unknown(tmp_path):
    codex(tmp_path, "t1", meta("t1"), tokens(1))
    assert list(read_codex(tmp_path).sessions[0].models) == ["unknown"]


def test_codex_window_and_other_folders(tmp_path):
    codex(tmp_path, "t1", meta("t1"), tokens(1, at=-5), tokens(2, at=0), tokens(3, at=3600))
    codex(tmp_path, "else", meta("else", cwd="/elsewhere"), "{broken", tokens(1))
    codex(tmp_path, "old", meta("old"), tokens(1), mtime=BASE - 1)
    codex(tmp_path, "later", meta("later", at=3700), tokens(1, at=3701), mtime=BASE + 3800)
    codex(tmp_path, "nometa", "{broken", tokens(1))
    reading = read_codex(tmp_path)
    assert ids(reading) == ["t1"] and reading.sessions[0].requests == 1 and not reading.unreadable


def test_codex_by_id_includes_descendant_threads(tmp_path):
    codex(tmp_path, "root", meta("root"), tokens(1), mtime=BASE - 1)
    codex(tmp_path, "child", meta("child", parent="root"), tokens(1))
    codex(tmp_path, "grand", meta("grand", parent="child"), tokens(1))
    codex(tmp_path, "other", meta("other"), tokens(1))
    reading = tokenusage.by_id("codex", tmp_path, CWD, ["root"], SINCE, UNTIL)
    assert ids(reading) == ["child", "grand", "root"]
    assert [s.parent for s in reading.sessions] == ["root", "child", None]
    assert ids(tokenusage.by_id("codex", tmp_path, CWD, ["gone"], SINCE, UNTIL)) == []


def test_codex_an_ancestor_not_written_since_is_told_apart_from_the_sessions(tmp_path):
    codex(tmp_path, "root", meta("root"), tokens(1), mtime=BASE - 1)
    codex(tmp_path, "child", meta("child", parent="root"), tokens(1))
    reading = read_codex(tmp_path)
    assert ids(reading) == ["child"] and not reading.unreadable
    assert [(s.id, s.parent, s.requests) for s in reading.ancestors] == [("root", None, 0)]


def test_codex_an_old_ancestor_with_a_damaged_first_line_is_unreadable(tmp_path):
    codex(tmp_path, "root", tail="{broken\n", mtime=BASE - 1)
    codex(tmp_path, "child", meta("child", parent="root"), tokens(1))
    reading = read_codex(tmp_path)
    assert ids(reading) == ["child"] and (reading.unreadable, reading.failed) == (True, False)
    assert reading.ancestors == []


def test_codex_by_id_finds_a_descendant_through_an_old_thread(tmp_path):
    codex(tmp_path, "root", meta("root"), tokens(1))
    codex(tmp_path, "child", meta("child", parent="root"), tokens(1), mtime=BASE - 1)
    codex(tmp_path, "grand", meta("grand", parent="child"), tokens(1))
    reading = tokenusage.by_id("codex", tmp_path, CWD, ["root"], SINCE, UNTIL)
    assert ids(reading) == ["grand", "root"]


def test_codex_bad_events_and_partial_line(tmp_path):
    codex(tmp_path, "t1", meta("t1"), tokens(1), tail='{"type":"event_msg","payload":{"type":"token_count"')
    assert not read_codex(tmp_path).unreadable
    bad = {"timestamp": iso(10), "type": "event_msg", "payload": {"type": "token_count", "info": {"other": 1}}}
    codex(tmp_path, "t2", meta("t2"), bad, '"token_count"', tokens(1))
    reading = read_codex(tmp_path)
    second = reading.sessions[1]
    assert reading.unreadable and (second.requests, second.uncounted) == (1, 0) and not reading.failed


def test_codex_unreadable_first_line_fails_only_for_a_named_session(tmp_path, monkeypatch):
    path = codex(tmp_path, "t1", meta("t1"), tokens(1))
    refuse(monkeypatch, path.name)
    other = read_codex(tmp_path)
    assert (other.sessions, other.unreadable, other.failed) == ([], False, False)
    named = tokenusage.by_id("codex", tmp_path, CWD, ["t1"], SINCE, UNTIL)
    assert (named.sessions, named.unreadable, named.failed) == ([], True, True)


# ---------------------------------------------------------------------- Devin

def stamp(offset):
    return iso(offset, digits=9)


def reply(request, at=10, model="swe-a", i=5, cached=7, o=2, metrics=True):
    metadata = {"request_id": request, "created_at": stamp(at), "generation_model": model}
    if metrics:
        metadata["metrics"] = {"input_tokens": i, "cache_creation_tokens": None, "cache_read_tokens": cached,
                               "output_tokens": o}
    return {"role": "assistant", "message_id": "m-" + request, "metadata": metadata}


def devin(tmp_path, sid, *messages, cwd=CWD, created=BASE, active=BASE + 100, model="swe-default"):
    path = tmp_path / "sessions.db"
    database = sqlite3.connect(path)
    database.execute("create table if not exists sessions (id text, working_directory text, model text, "
                     "created_at integer, last_activity_at integer)")
    database.execute("create table if not exists message_nodes (row_id integer primary key autoincrement, "
                     "session_id text, chat_message text)")
    database.execute("insert into sessions values (?, ?, ?, ?, ?)", (sid, cwd, model, int(created), int(active)))
    for message in messages:
        text = message if isinstance(message, str) else json.dumps(message)
        database.execute("insert into message_nodes (session_id, chat_message) values (?, ?)", (sid, text))
    database.commit()
    database.close()


def test_devin_repeated_rows_null_kinds_nanoseconds_and_models(tmp_path):
    devin(tmp_path, "d1", reply("r1"), reply("r1"), reply("r1"), reply("r2", model=None),
          reply("r3", metrics=False), {"role": "user", "content": "hi"})
    reading = tokenusage.sessions("devin", tmp_path, CWD, SINCE, UNTIL)
    session, = reading.sessions
    assert (session.requests, session.uncounted, session.created_at) == (2, 1, BASE)
    assert session.models == {"swe-a": Counts(5, None, 7, 2), "swe-default": Counts(5, None, 7, 2)}
    assert not reading.unreadable


def test_devin_window_folders_and_later_sessions(tmp_path):
    devin(tmp_path, "d1", reply("a", at=-1), reply("b", at=0), reply("c", at=3600))
    devin(tmp_path, "elsewhere", reply("x"), cwd="/elsewhere")
    devin(tmp_path, "idle", reply("y"), active=BASE - 10)
    devin(tmp_path, "later", reply("z"), created=BASE + 3600, active=BASE + 3700)
    assert [(s.id, s.requests) for s in tokenusage.sessions("devin", tmp_path, CWD, SINCE, UNTIL).sessions] \
        == [("d1", 1)]
    named = tokenusage.by_id("devin", tmp_path, CWD, ["later", "idle", "gone", "elsewhere"], SINCE, UNTIL)
    assert ids(named) == ["idle", "later"]


def test_devin_bad_rows_and_database(tmp_path):
    devin(tmp_path, "d1", "{broken", reply("a", i=-1), reply("b"), {"role": "assistant", "metadata": "x"})
    reading = tokenusage.sessions("devin", tmp_path, CWD, SINCE, UNTIL)
    assert reading.unreadable and not reading.failed and reading.sessions[0].requests == 1
    (tmp_path / "bad").mkdir()
    (tmp_path / "bad" / "sessions.db").write_text("not a database" * 100)
    broken = tokenusage.sessions("devin", tmp_path / "bad", CWD, SINCE, UNTIL)
    assert broken.unreadable and not broken.failed and broken.sessions == []
    assert tokenusage.prompted(tmp_path / "bad", CWD, "x", SINCE) == (set(), Reading(unreadable=True))


def test_devin_usage_on_another_row_satisfies_the_request(tmp_path):
    devin(tmp_path, "d1", reply("a", metrics=False), reply("a"), reply("b", metrics=False))
    reading = tokenusage.sessions("devin", tmp_path, CWD, SINCE, UNTIL)
    assert [(s.requests, s.uncounted) for s in reading.sessions] == [(1, 1)]
    assert not reading.unreadable


def test_devin_io_error_fails(tmp_path, monkeypatch):
    devin(tmp_path, "d1", reply("a"))

    def locked(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(sqlite3, "connect", locked)
    reading = tokenusage.sessions("devin", tmp_path, CWD, SINCE, UNTIL)
    assert reading.unreadable and reading.failed


def snapshot(folder):
    return {path.name: path.read_bytes() for path in folder.iterdir()}


@pytest.mark.parametrize("retained", [True, False])
def test_devin_wal_database_without_shm_is_read_and_left_alone(tmp_path, retained):
    live, store = tmp_path / "live", tmp_path / "store"
    live.mkdir()
    store.mkdir()
    devin(live, "d1", reply("a"))
    holder = sqlite3.connect(live / "sessions.db")
    holder.execute("pragma journal_mode=wal")
    holder.execute("insert into message_nodes (session_id, chat_message) values (?, ?)",
                   ("d1", json.dumps(reply("b"))))
    holder.commit()
    if retained:  # as after a crash: the second request is only in the -wal
        for name in ("sessions.db", "sessions.db-wal"):
            shutil.copyfile(live / name, store / name)
        holder.close()
    else:
        holder.close()
        shutil.copyfile(live / "sessions.db", store / "sessions.db")
    before = snapshot(store)
    assert set(before) == ({"sessions.db", "sessions.db-wal"} if retained else {"sessions.db"})
    reading = tokenusage.sessions("devin", store, CWD, SINCE, UNTIL)
    assert not reading.unreadable and [s.requests for s in reading.sessions] == [2]
    assert tokenusage.prompted(store, CWD, "x", SINCE) == (set(), Reading())
    assert snapshot(store) == before


@pytest.mark.parametrize("shm,logged", [(b"", True), (b"x" * 32768, True), (b"", False)])
def test_devin_wal_database_with_a_stale_shm_is_read_and_left_alone(tmp_path, shm, logged):
    live, store = tmp_path / "live", tmp_path / "store"
    live.mkdir()
    store.mkdir()
    devin(live, "d1", reply("a"))
    holder = sqlite3.connect(live / "sessions.db")
    holder.execute("pragma journal_mode=wal")
    holder.execute("insert into message_nodes (session_id, chat_message) values (?, ?)",
                   ("d1", json.dumps(reply("b"))))
    holder.commit()
    if logged:  # the second request is only in the -wal
        for name in ("sessions.db", "sessions.db-wal"):
            shutil.copyfile(live / name, store / name)
        holder.close()
    else:
        holder.close()
        shutil.copyfile(live / "sessions.db", store / "sessions.db")
    (store / "sessions.db-shm").write_bytes(shm)
    before = snapshot(store)
    reading = tokenusage.sessions("devin", store, CWD, SINCE, UNTIL)
    assert not reading.unreadable and [s.requests for s in reading.sessions] == [2]
    assert snapshot(store) == before


def test_devin_wal_database_whose_shm_goes_before_it_is_opened_is_still_read(tmp_path, monkeypatch):
    live, store = tmp_path / "live", tmp_path / "store"
    live.mkdir()
    store.mkdir()
    devin(live, "d1", reply("a"))
    holder = sqlite3.connect(live / "sessions.db")
    holder.execute("pragma journal_mode=wal")
    holder.execute("insert into message_nodes (session_id, chat_message) values (?, ?)",
                   ("d1", json.dumps(reply("b"))))
    holder.commit()
    for name in ("sessions.db", "sessions.db-wal", "sessions.db-shm"):
        shutil.copyfile(live / name, store / name)
    holder.close()
    before = snapshot(store)
    del before["sessions.db-shm"]
    connect = sqlite3.connect

    def removing(*args, **kwargs):
        (store / "sessions.db-shm").unlink(missing_ok=True)
        return connect(*args, **kwargs)
    monkeypatch.setattr(tokenusage.sqlite3, "connect", removing)
    reading = tokenusage.sessions("devin", store, CWD, SINCE, UNTIL)
    assert not reading.unreadable and [s.requests for s in reading.sessions] == [2]
    assert snapshot(store) == before


def test_devin_prompted_looks_at_the_first_user_messages_only(tmp_path):
    def user(text):
        return {"role": "user", "content": text}
    devin(tmp_path, "briefed", {"role": "system", "content": "rules"}, user("rules"), user("read /t/context.md"),
          reply("a"))
    devin(tmp_path, "mentions", user("hello"), reply("b"), user("/t/context.md"))
    devin(tmp_path, "stale", user("/t/context.md"), active=BASE - 10)
    devin(tmp_path, "elsewhere", user("/t/context.md"), cwd="/elsewhere")
    assert tokenusage.prompted(tmp_path, CWD, "/t/context.md", SINCE) == ({"briefed"}, Reading())


def _agy_varint(value):
    result = bytearray()
    while value >= 128:
        result.append((value & 127) | 128)
        value >>= 7
    return bytes(result + bytes([value]))


def _agy_field(number, value):
    if isinstance(value, bytes):
        return _agy_varint(number * 8 + 2) + _agy_varint(len(value)) + value
    return _agy_varint(number * 8) + _agy_varint(value)


def test_agy_sqlite_usage_and_fractional_creation(tmp_path):
    import json
    import sqlite3
    from kankan import tokenusage

    folder = tmp_path / "store"
    (folder / "conversations").mkdir(parents=True)
    workspace = tmp_path / "work"
    workspace.mkdir()
    with sqlite3.connect(folder / "conversation_summaries.db") as db:
        db.execute("create table conversation_summaries (conversation_id text, workspace_uris text, last_modified_time text)")
        db.execute("insert into conversation_summaries values (?, ?, ?)",
                   ("abc", json.dumps([workspace.as_uri()]), "2027-01-01 00:00:00+00:00"))
        db.execute("insert into conversation_summaries values (?, ?, ?)",
                   ("missing", json.dumps([workspace.as_uri()]), "2027-01-01 00:00:00+00:00"))
    stamp = lambda sec, ns: _agy_field(1, _agy_field(1, sec) + _agy_field(2, ns))
    usage = _agy_field(2, 20) + _agy_field(3, 5) + _agy_field(5, 80)
    with sqlite3.connect(folder / "conversations" / "abc.db") as db:
        db.execute("create table steps (idx integer, step_type integer, metadata blob)")
        db.execute("insert into steps values (0, 1, ?)", (stamp(100, 500000000),))
        db.execute("insert into steps values (1, 15, ?)", (stamp(101, 250000000) + _agy_field(9, usage),))
    reading = tokenusage.sessions("agy", folder, str(workspace), 100.0, 102.0)
    assert not reading.unreadable
    assert len(reading.sessions) == 1
    session = reading.sessions[0]
    assert session.created_at == 100.5 and session.requests == 1
    assert session.models["unknown"].as_dict() == {
        "input": 20, "cache_write": None, "cache_read": 80, "output": 5}
    assert not tokenusage.sessions("agy", folder, str(workspace), 100, 100.5).sessions
    assert tokenusage.by_id("agy", folder, str(workspace), ["abc"], 101.25, 101.26).sessions[0].requests == 1


def test_agy_malformed_protobuf_is_unreadable(tmp_path):
    import json
    import sqlite3
    from kankan import tokenusage

    (tmp_path / "conversations").mkdir()
    with sqlite3.connect(tmp_path / "conversation_summaries.db") as db:
        db.execute("create table conversation_summaries (conversation_id text, workspace_uris text, last_modified_time text)")
        db.execute("insert into conversation_summaries values (?, ?, ?)",
                   ("abc", json.dumps([tmp_path.as_uri()]), "2027-01-01 00:00:00+00:00"))
    with sqlite3.connect(tmp_path / "conversations" / "abc.db") as db:
        db.execute("create table steps (idx integer, step_type integer, metadata blob)")
        db.execute("insert into steps values (0, 15, ?)", (b"\x0a\x7f",))
    assert tokenusage.sessions("agy", tmp_path, str(tmp_path), 0, 2000000000).unreadable


def test_agy3p_reads_the_store_of_agy(tmp_path):
    """agy-quota-groups T§7: the harnesses of one program keep one store, read in the same way."""
    import json
    import sqlite3
    from kankan import tokenusage

    home = tmp_path / "home"
    env = {"HOME": str(home)}
    folder = tokenusage.store("agy3p", env, str(tmp_path))
    assert folder == tokenusage.store("agy", env, str(tmp_path))
    (folder / "conversations").mkdir(parents=True)
    workspace = tmp_path / "work"
    workspace.mkdir()
    with sqlite3.connect(folder / "conversation_summaries.db") as db:
        db.execute("create table conversation_summaries (conversation_id text, workspace_uris text, last_modified_time int)")
        db.execute("insert into conversation_summaries values (?, ?, ?)", ("abc", json.dumps([workspace.as_uri()]), 101))
    with sqlite3.connect(folder / "conversations" / "abc.db") as db:
        db.execute("create table steps (idx integer, step_type integer, metadata blob)")
        db.execute("insert into steps values (0, 15, ?)",
                   (_agy_field(1, _agy_field(1, 101)) + _agy_field(9, _agy_field(2, 20)),))
    for reading in (tokenusage.sessions("agy3p", folder, str(workspace), 100.0, 102.0),
                    tokenusage.by_id("agy3p", folder, str(workspace), ["abc"], 100.0, 102.0)):
        assert not reading.unreadable and [(s.id, s.requests) for s in reading.sessions] == [("abc", 1)]


@pytest.mark.parametrize("model", ["gemini-helium-low", "gemma-4-high", "claude-opus-5-5-high", "gpt-oss-120b"])
def test_agy_recognizes_the_model_ids_of_both_quotas(model):
    from kankan import tokenusage

    assert tokenusage._agy_model({35: [model.encode()]}, {}) == model
