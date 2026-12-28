"""A fake partner harness for strong-weak tests (strong-weak T§14): it reads its prompt on stdin and acts on the
``FAKE: <action> [args]`` lines of the brief, in order. Its arguments are those of the adapter's partner templates
(``--model``, ``--effort``, optionally ``--resume <session>`` and ``--report <file>``).

Actions: ``write <path> <text>`` (a file in the working directory), ``say <text>`` (standard output), ``sleep <s>``,
``exit <code>``, ``limit`` (a usage-limit error, exit 1), ``logout`` (a logged-out error, exit 1), ``refuse-fork``
(exit 1 at once with the diagnostic Claude Code prints for an unknown session, when started with ``--resume``),
``grandchild <pidfile>`` (a sleeping process in the same session, its pid written to the file), ``tool <pidfile>`` (a
sleeping process in a Unix session of its own, as the harnesses run their tool calls), ``kill-runner`` (``SIGKILL`` to the parent, the runner), ``env <file>`` (the
environment as JSON), ``argv <file>`` (the arguments as JSON), ``kankan <file> <args…>`` (run ``kankan <args> --json``,
its exit code and output written to the file, run without ``KANKAN_PARTNER``), ``usage <model> <input> <cache_write>
<cache_read> <output>`` (one request of the model, recorded as the harness the partner plays would: a Claude Code
transcript entry with ``--session-id``, the events of a Codex rollout with ``--json``, a row of Devin's database under
``XDG_DATA_HOME`` with ``--export``; the session is the one the partner reports)."""

import json
import os
import re
import signal
import sqlite3
import subprocess
import sys
import time
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _append(path: Path, *entries: dict) -> None:
    with path.open("a") as handle:
        handle.writelines(json.dumps(entry) + "\n" for entry in entries)


def _claude_usage(path: Path, model: str, numbers: list) -> None:
    usage = dict(zip(("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens"),
                     numbers))
    _append(path, {"type": "assistant", "timestamp": _now(),
                   "message": {"id": f"msg_{uuid.uuid4().hex}", "model": model, "usage": usage}})


def _codex_usage(path: Path, session: str, model: str, numbers: list) -> None:
    fresh, written, cached, output = numbers
    if not path.stat().st_size:
        _append(path, {"type": "session_meta", "payload": {"id": session, "cwd": os.getcwd(), "timestamp": _now()}})
    last = {"input_tokens": fresh + written + cached, "cached_input_tokens": cached,
            "cache_write_input_tokens": written, "output_tokens": output}
    total = {"total_tokens": time.time_ns()}  # only has to differ from the previous event's
    _append(path, {"type": "turn_context", "payload": {"model": model}},
            {"type": "event_msg", "timestamp": _now(),
             "payload": {"type": "token_count", "info": {"total_token_usage": total, "last_token_usage": last}}})


def _devin_usage(session: str, model: str, numbers: list) -> None:
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "devin" / "cli"
    data.mkdir(parents=True, exist_ok=True)
    now = int(time.time())
    metrics = dict(zip(("input_tokens", "cache_creation_tokens", "cache_read_tokens", "output_tokens"), numbers))
    message = {"role": "assistant", "metadata": {"request_id": uuid.uuid4().hex, "created_at": _now(),
                                                 "generation_model": model, "metrics": metrics}}
    with closing(sqlite3.connect(data / "sessions.db", timeout=10)) as database, database:
        database.execute("create table if not exists sessions (id text primary key, model text, "
                         "working_directory text, created_at integer, last_activity_at integer)")
        database.execute("create table if not exists message_nodes "
                         "(row_id integer primary key, session_id text, chat_message text)")
        database.execute("insert or ignore into sessions values (?, ?, ?, ?, ?)",
                         (session, model, os.getcwd(), now, now))
        database.execute("insert into message_nodes (session_id, chat_message) values (?, ?)",
                         (session, json.dumps(message)))


def main() -> int:
    args = sys.argv[1:]
    prompt = sys.stdin.read()
    report = args[args.index("--report") + 1] if "--report" in args else None
    resume = args[args.index("--resume") + 1] if "--resume" in args else None
    if "-r" in args:
        resume = args[args.index("-r") + 1]
    structured = "--json" in args
    forked = "--fork" in args
    said = []
    session = args[args.index("--session-id") + 1] if "--session-id" in args else None
    record = None  # the file of the session's records
    exported = resume or str(uuid.uuid4())
    if structured:
        session = resume if resume and not forked else str(uuid.uuid4())
        print(json.dumps({"type": "thread.started", "thread_id": session}), flush=True)
        store = Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex")))
        folder = store / "sessions" / "2026" / "12" / "18"
        folder.mkdir(parents=True, exist_ok=True)
        record = folder / f"rollout-2026-12-18T12-00-00-{session}.jsonl"
        record.touch()
    elif session or (resume and "--export" not in args):  # a Claude continuation appends to the resumed file
        session = session or resume
        store = Path(os.environ.get("CLAUDE_CONFIG_DIR", str(Path.home() / ".claude")))
        folder = store / "projects" / re.sub(r"[^A-Za-z0-9-]", "-", os.getcwd())
        folder.mkdir(parents=True, exist_ok=True)
        record = folder / f"{session}.jsonl"
        record.touch()
    for line in prompt.splitlines():
        if not line.startswith("FAKE: "):
            continue
        action, _, rest = line[len("FAKE: "):].partition(" ")
        if action == "write":
            path, _, text = rest.partition(" ")
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            with open(path, "w") as handle:
                handle.write(text + "\n")
        elif action == "say":
            said.append(rest)
            if not structured:
                print(rest, flush=True)
        elif action == "sleep":
            time.sleep(float(rest))
        elif action == "exit":
            return int(rest)
        elif action == "limit":
            print("Error: You've hit your session limit · resets 3pm (Europe/Rome)", flush=True)
            return 1
        elif action == "logout":
            message = ("error: your access token has expired; please sign in again" if structured
                       else "API Error: Invalid API key · Please run /login")
            print(message, flush=True)
            return 1
        elif action == "refuse-resume" and resume and not forked:
            print("No conversation found with session ID: " + resume, file=sys.stderr, flush=True)
            return 1
        elif action == "json-limit":
            message = "Error: You've hit your session limit · resets 3pm (Europe/Rome)"
            print(json.dumps({"type": "error", "message": message}), flush=True)
            print(json.dumps({"type": "item.completed",
                              "item": {"type": "agent_message", "text": "x" * (1024 * 1024)}}), flush=True)
            return 1
        elif action == "json-logout":
            message = "your access token has expired; please sign in again"
            print(json.dumps({"type": "turn.failed", "error": {"message": message}}), flush=True)
            return 1
        elif action == "turn-then-exit":
            print(json.dumps({"type": "turn.started"}), flush=True)
            print(json.dumps({"type": "item.completed", "item": {"type": "agent_message",
                              "text": "You've hit your session limit · resets 3pm (Europe/Rome)"}}), flush=True)
            return 1
        elif action == "refuse-fork" and forked:
            print("No conversation found with session ID: " + args[args.index("--resume") + 1], file=sys.stderr,
                  flush=True)
            return 1
        elif action in ("grandchild", "tool"):
            child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"],
                                     start_new_session=action == "tool")
            with open(rest, "w") as handle:
                handle.write(str(child.pid))
        elif action == "kill-runner":
            os.kill(os.getppid(), signal.SIGKILL)
        elif action == "env":
            with open(rest, "w") as handle:
                json.dump(dict(os.environ), handle)
        elif action == "usage":
            model, *values = rest.split()
            numbers = [int(value) for value in values]
            if structured:
                _codex_usage(record, session, model, numbers)
            elif record is not None:
                _claude_usage(record, model, numbers)
            else:
                _devin_usage(exported, model, numbers)
        elif action == "argv":
            with open(rest, "w") as handle:
                json.dump(args, handle)
        elif action == "kankan":
            path, _, command = rest.partition(" ")
            from kankan import build
            env = {key: value for key, value in os.environ.items() if key != "KANKAN_PARTNER"}  # a partner dropping it
            done = subprocess.run(build.command(*command.split(), "--json"), capture_output=True, text=True, env=env)
            with open(path, "w") as handle:
                json.dump({"code": done.returncode, "out": done.stdout, "err": done.stderr}, handle)
    if "--export" in args:
        Path(args[args.index("--export") + 1]).write_text(json.dumps({"session_id": exported}))
    if structured:
        print(json.dumps({"type": "item.completed", "item": {"type": "agent_message",
                          "text": "\n".join(said or ["done"])}}), flush=True)
    if report is not None:
        with open(report, "w") as handle:
            handle.write("\n".join(said or ["done"]) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
