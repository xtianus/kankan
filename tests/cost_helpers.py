"""Writers of invented Claude Code, Codex and Devin usage records in the real file formats (card-cost T§2), for the
tests that need the counting to read something. Times are epoch seconds; no real record is ever copied."""
import json
import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


def iso(at: float) -> str:
    return datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _write(path: Path, records, mtime: float) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r, separators=(",", ":")) + "\n" for r in records))
    os.utime(path, (mtime, mtime))
    return path


def slug(cwd: str) -> str:
    return re.sub(r"[^A-Za-z0-9-]", "-", cwd)


def claude_answer(key: str, at: float, model: str = "claude-a", i=1, w=2, r=3, o=4) -> dict:
    return {"type": "assistant", "timestamp": iso(at), "message": {"id": key, "model": model, "usage": {
        "input_tokens": i, "cache_creation_input_tokens": w, "cache_read_input_tokens": r, "output_tokens": o}}}


def claude_session(store: Path, cwd: str, name: str, *answers) -> Path:
    """A transcript; its creation time is that of the first record, its file time that of the last."""
    last = max((datetime.fromisoformat(a["timestamp"][:-1] + "+00:00").timestamp() for a in answers), default=0)
    return _write(Path(store) / "projects" / slug(cwd) / f"{name}.jsonl", answers, last + 1)


def codex_session(store: Path, cwd: str, sid: str, at: float, *requests, parent=None, model="gpt-a") -> Path:
    """``requests``: ``(time, input, cached, output)`` each."""
    source = "exec" if parent is None else {"subagent": {"thread_spawn": {"parent_thread_id": parent}}}
    records = [{"timestamp": iso(at), "type": "session_meta", "payload": {
        "id": sid, "session_id": parent or sid, "cwd": cwd, "timestamp": iso(at), "source": source}},
        {"timestamp": iso(at), "type": "turn_context", "payload": {"model": model}}]
    total = 0
    for when, i, cached, o in requests:
        total += i + o
        records.append({"timestamp": iso(when), "type": "event_msg", "payload": {"type": "token_count", "info": {
            "total_token_usage": {"total_tokens": total}, "last_token_usage": {
                "input_tokens": i, "cached_input_tokens": cached, "output_tokens": o}}}})
    last = max([at, *(r[0] for r in requests)])
    day = datetime.fromtimestamp(at, timezone.utc)
    name = f"rollout-{day:%Y-%m-%dT%H-%M-%S}-{sid}.jsonl"
    return _write(Path(store) / "sessions" / f"{day:%Y}" / f"{day:%m}" / f"{day:%d}" / name, records, last + 1)


def devin_session(store: Path, cwd: str, sid: str, at: float, *requests, prompt: str = "do it",
                  model: str = "devin-a") -> Path:
    """``requests``: ``(time, input, cache_read, output)`` each; ``prompt`` is the first user message."""
    Path(store).mkdir(parents=True, exist_ok=True)
    path = Path(store) / "sessions.db"
    database = sqlite3.connect(path)
    with database:
        database.execute("create table if not exists sessions (id text, working_directory text, model text, "
                         "created_at integer, last_activity_at integer)")
        database.execute("create table if not exists message_nodes (row_id integer primary key, session_id text, "
                         "chat_message text)")
        last = max([at, *(r[0] for r in requests)])
        database.execute("insert into sessions values (?, ?, ?, ?, ?)", (sid, cwd, model, int(at), int(last) + 1))
        messages = [{"role": "user", "content": prompt}]
        for number, (when, i, read, o) in enumerate(requests):
            messages.append({"role": "assistant", "metadata": {
                "request_id": f"{sid}-{number}", "created_at": iso(when), "metrics": {
                    "input_tokens": i, "cache_read_tokens": read, "output_tokens": o}}})
        for message in messages:
            database.execute("insert into message_nodes (session_id, chat_message) values (?, ?)",
                             (sid, json.dumps(message)))
    database.close()
    return path
