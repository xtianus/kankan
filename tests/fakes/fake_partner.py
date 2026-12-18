"""A fake partner harness for strong-weak tests (strong-weak T§14): it reads its prompt on stdin and acts on the
``FAKE: <action> [args]`` lines of the brief, in order. Its arguments are those of the adapter's partner templates
(``--model``, ``--effort``, optionally ``--resume <session>`` and ``--report <file>``).

Actions: ``write <path> <text>`` (a file in the working directory), ``say <text>`` (standard output), ``sleep <s>``,
``exit <code>``, ``limit`` (a usage-limit error, exit 1), ``logout`` (a logged-out error, exit 1), ``refuse-fork``
(exit 1 at once with the diagnostic Claude Code prints for an unknown session, when started with ``--resume``),
``grandchild <pidfile>`` (a sleeping process in the same session, its pid written to the file), ``tool <pidfile>`` (a
sleeping process in a Unix session of its own, as the harnesses run their tool calls), ``kill-runner`` (``SIGKILL`` to the parent, the runner), ``env <file>`` (the
environment as JSON), ``argv <file>`` (the arguments as JSON), ``kankan <file> <args…>`` (run ``kankan <args> --json``,
its exit code and output written to the file, run without ``KANKAN_PARTNER``)."""

import json
import os
import re
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path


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
    if structured:
        session = resume if resume and not forked else str(uuid.uuid4())
        print(json.dumps({"type": "thread.started", "thread_id": session}), flush=True)
        store = Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex")))
        folder = store / "sessions" / "2026" / "12" / "18"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"rollout-2026-12-18T12-00-00-{session}.jsonl").touch()
    elif session:
        store = Path(os.environ.get("CLAUDE_CONFIG_DIR", str(Path.home() / ".claude")))
        folder = store / "projects" / re.sub(r"[^A-Za-z0-9-]", "-", os.getcwd())
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{session}.jsonl").touch()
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
        Path(args[args.index("--export") + 1]).write_text(json.dumps({"session_id": resume or str(uuid.uuid4())}))
    if structured:
        print(json.dumps({"type": "item.completed", "item": {"type": "agent_message",
                          "text": "\n".join(said or ["done"])}}), flush=True)
    if report is not None:
        with open(report, "w") as handle:
            handle.write("\n".join(said or ["done"]) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
