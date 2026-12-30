#!/usr/bin/env python3
"""Scripted stand-in for Claude Code / Codex: a line-oriented TUI driven by a JSON scenario.

Usage: fake_agent.py --type=<claude|codex|devin> --scenario <file.json>
(installed for tests as executables named ``claude`` and ``codex``, and ``devin`` by ``tests.helpers.enable_devin``).
As ``devin``, ``models list`` prints the JSON catalog of the scenario's ``devin_catalog`` file (default: the trimmed
fixture ``tests/fixtures/models/devin-models.json``) or fails with ``catalog_fail``; ``-p`` also appends the ``HOME`` it
sees to the scenario's ``probe_homes`` file.

Scenario: {"trust": bool, "log": path, "steps": [step, ...]}. Every received prompt (any line that
is not a new-conversation command) consumes the next step:
  {"do": [[argv...], ...], "shell": "bash text", "screen": "working|limit|known|unknown|ready",
   "sleep": seconds, "limit_text": "...", "spawn": "plain|setsid", "exit": true, "text": "...",
   "final_screen": "logged_out|blocked|..." (instead of ready after the step),
   "drop_prompt": true (consumes the step but ignores the input), "silent_work": true (omits OSC working)}
Top-level options include "start_screen" (instead of ready at startup), "status_line": false
(the status line command does not run; default true), "status": true (Codex OSC),
"splash": seconds (discard input while loading), "startup_blip": true or seconds (a startup busy period),
"status_values": {"idle": "..."} (overrides OSC values), "drop_new_conversation": true (ignore /new), and
"retirement": seconds (Codex's model retirement notice, shown that long after the agent first looks ready; a step's
"final_screen": "retirement" shows it after the step). The notice takes one key without Enter, as Codex does: `2`
("Use existing model") or `1`/Enter ("Try new model") closes it, other keys are ignored; logged as "retirement_answer".
Input written during the delay is read as dialog keys (a prompt's Enter tries the new model): use 0, or write only once
the notice is on screen.
With "status", Codex's trust window states blocked, then clear without app=codex once answered; a Codex `/new` states idle and nothing after the location dialog's answer, and a value equal to
the last one stated is not written again (Codex 0.174).
Devin draft mode ("devin_draft": true, devin only): the composer is a real editable one, as in Devin 3000.17.20. The
fake enables bracketed paste (ESC[?2004h) and reads raw keys. A paste (ESC[200~ ... ESC[201~) fills the composer, shown
as ``❭ text`` between the two rules (more lines indented), and nothing is echoed until a submit succeeds; a paste into
a non-empty draft is appended to it. Printable keys append, Backspace deletes, Ctrl-U clears, Enter submits (a real
keypress in an attached pane works as well as ``tmux send-keys``). A submit is ignored, leaving the draft as it is, while
fewer than ``ignore_submits`` were ignored for that draft (an int for every draft, or a list per successive draft, then
0) or when it comes less than ``ignore_submit_within`` seconds after the paste ended. Ignored submits are logged as
"submit_ignored" (n, text); a "paste" is logged with its text and a "draft_key" for each editing key. A successful
submit logs "input" (line = the draft, its lines joined by newlines), shows the text in the transcript as Devin 3000.18
rows (``┃ line``, wrapped to the pane, the first row ending in the time) under the usage banner of the ready and
working screens, and consumes the next step as any prompt does. An empty
draft's submit shows the ready screen. A scenario without "devin_draft" keeps the line-oriented input.
Commands run with the inherited environment (KANKAN_SEAT or KANKAN_INSTANCE, KANKAN_SESSION...). In ``do`` argv
items and in ``shell``, ``{turn}`` is replaced by the Q&A turn token found in the received prompt (``turn `<token>```)
or, when the prompt names none and the agent is a v0.2 instance (KANKAN_INSTANCE set) or the step or scenario says
"turn_from_task": true, by the ``turn`` of ``kankan task --json`` (v0.2 question prompts embed no token, workflow
T§11.3; empty when the command fails); ``{file}`` is replaced by a temporary file holding the step's ``text``.
Scenario per agent: ``<FAKE_AGENT_SCENARIO_DIR>/<KANKAN_INSTANCE>.json``, else ``<...>/<KANKAN_SEAT>.json``, else
FAKE_AGENT_SCENARIO / --scenario (each only when the file exists).
"""

import argparse
import json
import os
import re
import select
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time

TURN = re.compile(r"turn `([0-9a-f]{16})`")
DEVIN_MARKS = {"3000.18": "┃", "3000.17": "│", "unknown": "▌"}  # "unknown": a mark kankan does not know
DEVIN_TIME = "12:09"


def devin_echo_rows(text, width, layout="3000.18"):
    """The transcript rows of a submitted text in a Devin pane ``width`` columns wide: every row marked, long lines
    wrapped. Devin 3000.18 ends the first row with the time, one column before the edge, so that row wraps earlier."""
    mark, rows = DEVIN_MARKS[layout], []
    for line in text.split("\n"):
        indent = " " * 7 if layout != "3000.17" and not rows else ""  # the room of the time on the first row
        pieces = textwrap.wrap(line, width - 3, initial_indent=indent, replace_whitespace=False, expand_tabs=False)
        pieces = [pieces[0].removeprefix(indent), *pieces[1:]] if pieces else [""]
        rows += [f"{mark} {piece}".rstrip() for piece in pieces]
    if layout != "3000.17":
        rows[0] = rows[0].ljust(width - 1 - len(DEVIN_TIME)) + DEVIN_TIME
    return rows


SCREENS = {
    "agy": {
        "ready": "────────────────\n> \n────────────────\n? for shortcuts",
        "working": "⠋ Generating...\n────────────────\n> \n────────────────\nesc to cancel",
        "trust": "Do you trust the contents of this project?\n> Yes, I trust this folder\n↑/↓ Navigate · enter Confirm",
        "limit": "You've hit your usage limit · resets 11pm",
        "unknown": "Press any key to continue...",
    },
    "claude": {
        "ready": "────────────────\n❯ ",
        "working": "✶ Working… ({n}s · ↓ 10 tokens · esc to interrupt)",
        "trust": (" Accessing workspace:\n\n Quick safety check: Is this a project you created or one you trust?\n\n"
                  " ❯ No, exit\n   Yes, I trust this folder\n\n Enter to confirm · Esc to cancel"),
        "limit": "  ⎿  You've hit your session limit · resets 11pm",
        "unknown": "Press any key to continue...",
        "logged_out": ("❯ say hi\n\n● Login expired · Please run /login\n\n" + "─" * 40 +
                       "\n❯ Once fixed, resend your message\n" + "─" * 40 +
                       "\n  ⏵⏵ bypass permissions on (shift+tab to cycle)      Not logged in · run /login"),
        "harness": (" Dangerous rm operation on '*': Claude Code can't follow the directory changes in this command, so"
                    " it can't tell what that would remove\n ⚠ Claude Code will automatically block this request in"
                    " 0:27, to avoid holding up an unattended session\n\n Do you want to proceed?\n ❯ 1. Yes\n"
                    "   2. No"),
        "blocked": "● The rm command was blocked; I stopped here.\n\n" + "─" * 40 + "\n❯ ",
    },
    "codex": {
        "ready": "  ← for agents · ? for shortcuts\n› ",
        "splash": "  ? for shortcuts\n› ",
        "working": "• Working ({n}s • esc to interrupt)",
        "trust": ("  Folder access\n\n  Trust this folder? Codex can read, edit, and run files here.\n\n"
                  "› 1. Trust and continue\n  2. Back to Agent Command Center\n\n  enter continue · esc back"),
        "limit": "■ You've hit your usage limit. Try again at 11:05 PM.",
        "unknown": "Press any key to continue...",
        "known": ("  Switch to gpt-mini for lower credit usage?\n\n› 1. Switch\n  2. Keep current model\n"
                  "  3. Keep current model (never show again)\n\n  enter select · esc back"),
        "new": ("  Where should the new conversation run?\n› 1. Use current Git worktree\n"
                "  2. Create new Git worktree\n  enter select · esc back"),
        # Codex 0.172.0's model retirement notice (docs/adapter-notes.md, agents F§5.7)
        "retirement": (" GPT-5.6 Sol retires on December 23, 2026. Switch to GPT-6.2 Sol to continue working in Codex."
                       "\n\n › 1. Try new model\n   2. Use existing model\n\n Press enter to confirm"),
    },
    # Devin 3000.17.20 (docs/adapter-notes.md): the composer between two rules, the usage banner always on screen
    "devin": {
        "ready": ("  Pro · 100% remaining (resets in 9h 24m)\n" + "─" * 40 +
                  "\n❭ Ask Devin to build features, fix bugs, or work on your code\n" + "─" * 40 +
                  "\n  SWE-2.1 Medium · bypass"),
        "working": ("  Pro · 100% remaining (resets in 9h 24m)\n⠋ Thinking · {n}s (esc twice to interrupt)\n" + "─" * 40 +
                    "\n❭ Guide Devin while it works\n" + "─" * 40 + "\n  SWE-2.1 Medium · bypass"),
        "trust": "Refusing to run in an untrusted workspace",
        "limit": "  You've hit your usage limit · resets 11pm",
        "unknown": "Press any key to continue...",
    },
}
DEVIN_CATALOG = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "fixtures", "models",
                             "devin-models.json")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--type", default=os.path.basename(sys.argv[0]))
    parser.add_argument("--scenario", default=os.environ.get("FAKE_AGENT_SCENARIO"))
    args, _ = parser.parse_known_args()
    agent_type = args.type if args.type in SCREENS else "claude"
    # Per instance or seat: ``<FAKE_AGENT_SCENARIO_DIR>/<KANKAN_INSTANCE>.json``, else ``<...>/<KANKAN_SEAT>.json``,
    # when it exists (agents kankan starts itself, such as v0.2 instances or the Q&A pool's members), otherwise the
    # scenario of FAKE_AGENT_SCENARIO / --scenario.
    seat_dir = os.environ.get("FAKE_AGENT_SCENARIO_DIR")
    for name in (os.environ.get("KANKAN_INSTANCE"), os.environ.get("KANKAN_SEAT")):
        if seat_dir and name and os.path.exists(os.path.join(seat_dir, f"{name}.json")):
            args.scenario = os.path.join(seat_dir, f"{name}.json")
            break
    scenario = {}
    if args.scenario and os.path.exists(args.scenario):
        with open(args.scenario) as handle:
            scenario = json.load(handle)
    if agent_type in scenario and isinstance(scenario[agent_type], dict):
        scenario = dict(scenario, **scenario[agent_type])
    if '--version' in sys.argv:
        print(scenario.get('version', 'fake-v1'))
        return 0
    if agent_type == "agy":
        if "login" in sys.argv and "--status" in sys.argv:
            logged_in = bool(scenario.get("logged_in", True))
            print("Signed in as test@example.invalid (Google OAuth)." if logged_in else
                  "Error: not signed in; run 'agy login' to sign in")
            return 0 if logged_in else 1
        if "login" in sys.argv and "--no-browser" in sys.argv:
            print("https://accounts.google.com/o/oauth2/auth?test=1", flush=True)
            print("Paste the authorization code (or full callback URL) and press Enter:", flush=True)
            sys.stdin.readline()
            print("Signed in.", flush=True)
            return 0
        if "models" in sys.argv:
            if scenario.get("catalog_fail"):
                print("not signed in", file=sys.stderr)
                return 1
            path = scenario.get("agy_catalog") or os.path.join(
                os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "fixtures", "models", "agy-models.tsv")
            with open(path) as handle:
                sys.stdout.write(handle.read())
            return 0
        if "usage" in sys.argv:
            print(json.dumps(scenario.get("agy_usage", {"status": "SUCCESS", "command": {"data": {"groups": [
                {"name": "Gemini", "buckets": [{"window": "weekly", "remaining_fraction": 0.75,
                                                "reset_time": "2030-01-01T00:00:00Z"}]}]}}})))
            return 0
        if "conversations" in sys.argv and "clean" in sys.argv:
            from pathlib import Path
            (Path.home() / ".gemini" / "antigravity-cli" / "conversations" / (sys.argv[-1] + ".db")).unlink(missing_ok=True)
            return 0
        if "--input-format" in sys.argv and "stream-json" in sys.argv:
            import uuid
            conversation = sys.argv[sys.argv.index("--resume") + 1] if "--resume" in sys.argv else str(uuid.uuid4())
            message = json.loads(sys.stdin.readline())
            if scenario.get("stream_prompt"):
                with open(scenario["stream_prompt"], "w") as handle:
                    json.dump(message, handle)
            print(json.dumps({"event": "init", "conversation_id": conversation}), flush=True)
            print(json.dumps({"event": "result", "result": {"conversation_id": conversation,
                  "status": scenario.get("stream_status", "SUCCESS"),
                  "response": scenario.get("stream_response", "fake agy response")}}), flush=True)
            return 0
    if agent_type == 'devin' and 'auth' in sys.argv and 'status' in sys.argv:
        # `devin auth status` (devin-harness T§1): exit 0 logged in or not, only the output tells
        logged_in = bool(scenario.get('logged_in', True))
        print('Logged in (via Devin).' if logged_in else
              'Not logged in.\n  Credentials path: ~/.local/share/devin/credentials.toml\n'
              'Run `devin auth login` to authenticate.')
        return 0
    if 'auth' in sys.argv and 'status' in sys.argv:
        # `claude auth status`: "loggedIn" and the exit code follow ``logged_in`` (default true); ``auth_calls`` counts
        logged_in = bool(scenario.get('logged_in', True))
        if scenario.get('auth_calls'):
            with open(scenario['auth_calls'], 'a') as handle:
                handle.write('auth\n')
        print(json.dumps({"loggedIn": logged_in, "authMethod": "claude.ai"}))
        return 0 if logged_in else 1
    if 'login' in sys.argv and 'status' in sys.argv:
        # `codex login status`: the output and the exit code follow ``logged_in`` (default true); ``auth_calls`` counts
        logged_in = bool(scenario.get('logged_in', True))
        if scenario.get('auth_calls'):
            with open(scenario['auth_calls'], 'a') as handle:
                handle.write('auth\n')
        print('Logged in using ChatGPT' if logged_in else 'Not logged in')
        return 0 if logged_in else 1
    if agent_type == 'devin' and 'models' in sys.argv and 'list' in sys.argv:
        if scenario.get('catalog_fail'):
            print('Not logged in. Run devin auth login', file=sys.stderr)
            return 1
        with open(scenario.get('devin_catalog') or DEVIN_CATALOG) as handle:
            sys.stdout.write(handle.read())
        return 0
    if '-p' in sys.argv or 'exec' in sys.argv:
        time.sleep(float(scenario.get('probe_sleep', 0)))
        if scenario.get('probe_homes'):
            with open(scenario['probe_homes'], 'a') as handle:
                handle.write(os.environ.get('HOME', '') + '\n')
        if scenario.get('probe_calls'):
            with open(scenario['probe_calls'], 'a') as handle:
                handle.write(' '.join(sys.argv[1:]) + '\n')
        print(scenario.get('probe_message', 'OK'))
        return int(scenario.get('probe_exit', 0))
    if 'debug' in sys.argv and 'models' in sys.argv:
        print(json.dumps(scenario.get('catalog', {'models': []})))
        return 0
    screens = SCREENS[agent_type]
    log_path = scenario.get("log") or os.environ.get("FAKE_AGENT_LOG")
    steps = list(scenario.get("steps", []))
    status_enabled = agent_type == "codex" and scenario.get("status")
    status_values = scenario.get("status_values", {})

    def log(event, **fields):
        if log_path:
            with open(log_path, "a") as handle:
                handle.write(json.dumps({"t": time.time(), "event": event, **fields}) + "\n")

    def show(text):
        sys.stdout.write("\x1b[2J\x1b[H" + text)
        if not text.endswith(" "):
            sys.stdout.write("\n")
        sys.stdout.flush()

    last_status = [None]

    def emit_status(state):
        # Like Codex, state only changes: the same value twice in a row is written once.
        if status_enabled and state != last_status[0]:
            last_status[0] = state
            value = status_values.get(state, state)
            sys.stdout.write(f"\x1b]7501;state={value}:app=codex\x07")
            sys.stdout.flush()

    import signal

    def on_sigint(signum, frame):
        log("sigint")
    signal.signal(signal.SIGINT, on_sigint)
    draft = None
    if agent_type == "devin" and scenario.get("devin_draft"):
        draft = DevinDraft(screens, scenario, log)
        screens = draft.screens
        show = draft.wrap_show(show)
    log("start", type=agent_type, pid=os.getpid(), cwd=os.getcwd(), seat=os.environ.get("KANKAN_SEAT"),
        instance=os.environ.get("KANKAN_INSTANCE"), argv=sys.argv[1:])
    if scenario.get("trust"):
        show(screens["trust"])
        if status_enabled and agent_type == "codex":  # Codex 0.174's trust window, observed in tmux
            sys.stdout.write("\x1b]7501;state=blocked:app=codex:kind=permission:id=startup/trust\x07")
            sys.stdout.flush()
        line = sys.stdin.readline()
        if status_enabled and agent_type == "codex":
            sys.stdout.write("\x1b]7501;state=clear:id=startup/trust\x07")  # no app=codex, like the exit's clear
            sys.stdout.flush()
        log("trust_answer", line=line)
    if scenario.get('startup_exit'):
        return int(scenario.get('startup_exit'))
    if scenario.get('ready_delay'):
        time.sleep(float(scenario['ready_delay']))
    if agent_type == "codex" and scenario.get("splash"):
        show(screens["splash"])
        discard_input(float(scenario["splash"]))
    if draft:
        draft.start()
    start_screen = "unknown" if scenario.get("no_ready") else scenario.get("start_screen", "ready")
    show(screens[start_screen])
    if start_screen == "ready":
        emit_status("idle")
        if status_enabled and scenario.get("startup_blip"):
            time.sleep(0.1)
            emit_status("working")
            time.sleep(float(scenario["startup_blip"]))
            emit_status("idle")
    if agent_type == "codex" and scenario.get("retirement") is not None:
        time.sleep(float(scenario["retirement"]))  # Codex shows it a few seconds after first looking ready
        retirement_dialog(screens, show, log)
    while True:
        if draft:
            text = draft.read_submit(lambda: show(draft.draft_screen()))
            if text is None:
                log("eof")
                emit_status("clear")
                return 0
        else:
            line = sys.stdin.readline()
            if not line:
                log("eof")
                emit_status("clear")
                return 0
            text = line.rstrip("\n")
        log("input", line=text)
        if text == '/exit':
            log('exit_command')
            if not scenario.get('ignore_exit'):
                emit_status("clear")
                return 0
            show(screens['ready'])
            continue
        if text in ("/clear", "/new"):
            if agent_type == "codex" and text == "/new":
                if scenario.get("drop_new_conversation"):
                    continue
                emit_status("idle")
                show(screens["new"])
                answer = sys.stdin.readline()
                log("new_dialog_answer", line=answer.rstrip("\n"))
                log("new_conversation")
                show(screens["ready"])
                continue  # Codex 0.174 states nothing after the dialog's answer
            log("new_conversation")
            show(screens["ready"])
            emit_status("idle")
            continue
        if not text.strip():
            show(screens["ready"])
            continue
        step = steps.pop(0) if steps else {}
        if step.get("drop_prompt"):
            log("prompt_dropped")
            continue
        if not step.get("silent_work"):
            emit_status("working")
        status_line(scenario, log, step)  # Claude Code runs it after each request, also during a turn
        run_step(step, screens, show, log, text, scenario, draft)
        status_line(scenario, log, step)
        emit_status("done")
        if step.get("exit"):
            log("exit")
            emit_status("clear")
            return int(step.get("exit_code", 0))
        final = step.get("final_screen", "ready")
        if final == "retirement":
            retirement_dialog(screens, show, log)
        else:
            show(screens[final])


class DevinDraft:
    """Devin's editable composer for the scripted fake (see the module docstring, "Devin draft mode")."""

    PASTE_START = "\x1b[200~"
    PASTE_END = "\x1b[201~"

    def __init__(self, screens, scenario, log):
        self.log = log
        self.base = screens["devin"] if "devin" in screens else screens
        self.transcript = []
        self.screens = _TranscriptScreens(self.base, self.transcript)
        self.rule = "─" * 40
        self.footer = self.base["ready"].split("\n")[-1]
        self.banner = self.base["ready"].split("\n")[0]
        ignore = scenario.get("ignore_submits", 0)
        self.ignore = list(ignore) if isinstance(ignore, list) else None
        self.ignore_default = 0 if self.ignore is not None else int(ignore)
        self.within = float(scenario.get("ignore_submit_within", 0))
        self.text = ""
        self.buffer = ""
        self.paste_text = ""
        self.draft_index = -1  # the draft being edited (counts the drafts begun)
        self.ignored = 0
        self.paste_end = 0.0
        self.in_paste = False
        self.pending = b""
        self.decoder = None
        self.fd = sys.stdin.fileno()
        self.tty = os.isatty(self.fd)

    def start(self):
        """Raw keys without echo (Enter arrives as ``\\r``, a pasted newline as ``\\n``) and bracketed paste on."""
        import codecs
        self.decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        if self.tty:
            import termios
            import tty
            tty.setcbreak(self.fd, termios.TCSANOW)
            attrs = termios.tcgetattr(self.fd)
            attrs[0] &= ~(termios.ICRNL | termios.INLCR)
            termios.tcsetattr(self.fd, termios.TCSANOW, attrs)
            sys.stdout.write("\x1b[?2004h")
            sys.stdout.flush()

    def wrap_show(self, show):
        return show

    def draft_screen(self):
        rows = self.text.split("\n")
        composer = ["❭ " + rows[0]] + ["  " + row for row in rows[1:]]
        return "\n".join([self.banner] + self.transcript + [self.rule] + composer + [self.rule, self.footer])

    def allowed_ignores(self):
        if self.ignore is None:
            return self.ignore_default
        return int(self.ignore[self.draft_index]) if 0 <= self.draft_index < len(self.ignore) else 0

    def read_submit(self, redraw):
        """Edit the composer from the keys received until a submit succeeds; return its text (lines joined by newlines,
        empty for an empty draft), or None at end of input."""
        while True:
            submitted = self.process(redraw)
            if submitted is not None:
                return submitted
            data = os.read(self.fd, 4096)
            if not data:
                return None
            self.pending += data

    def process(self, redraw):
        text = self.decoder.decode(self.pending)
        self.pending = b""
        self.buffer += text
        while self.buffer:
            buffer = self.buffer
            if buffer.startswith(self.PASTE_START):
                self.buffer = buffer[len(self.PASTE_START):]
                self.in_paste = True
                self.paste_text = ""
                continue
            if self.in_paste:
                end = buffer.find(self.PASTE_END)
                if end < 0:
                    keep = max((n for n in range(1, len(self.PASTE_END)) if buffer.endswith(self.PASTE_END[:n])),
                               default=0)
                    self.paste_text += buffer[:len(buffer) - keep]
                    self.buffer = buffer[len(buffer) - keep:]
                    return None
                self.paste_text += buffer[:end]
                self.buffer = buffer[end + len(self.PASTE_END):]
                self.in_paste = False
                self.add_paste(self.paste_text.replace("\r\n", "\n").replace("\r", "\n"))
                redraw()
                continue
            char = buffer[0]
            if char == "\x1b":
                if len(buffer) == 1 or (buffer[1] == "[" and len(buffer) < 3) or self.PASTE_START.startswith(buffer):
                    return None  # an incomplete sequence: wait for the rest
                end = 2
                if buffer[1] == "[":
                    while end < len(buffer) and not "@" <= buffer[end] <= "~":
                        end += 1
                    if end >= len(buffer):
                        return None
                    end += 1
                self.buffer = buffer[end:]
                continue
            self.buffer = buffer[1:]
            if char in ("\r", "\n"):
                submitted = self.submit(redraw)
                if submitted is not None:
                    return submitted
            elif char in ("\x7f", "\x08"):
                self.log("draft_key", key="backspace")
                self.text = self.text[:-1]
                redraw()
            elif char == "\x15":
                self.log("draft_key", key="clear")
                self.text = ""
                redraw()
            elif char >= " ":
                self.begin_draft()
                self.log("draft_key", key=char)
                self.text += char
                redraw()
        return None

    def begin_draft(self):
        if not self.text:
            self.draft_index += 1
            self.ignored = 0

    def add_paste(self, text):
        joined = bool(self.text)
        self.begin_draft()
        self.text += text
        self.paste_end = time.monotonic()
        self.log("paste", text=text, joined=joined)

    def submit(self, redraw):
        if not self.text:
            return ""  # an empty composer: the caller shows the ready screen
        too_soon = time.monotonic() - self.paste_end < self.within
        if self.ignored < self.allowed_ignores() or too_soon:
            self.ignored += 1
            self.log("submit_ignored", n=self.ignored, text=self.text, too_soon=too_soon)
            redraw()
            return None
        text, self.text = self.text, ""
        self.transcript.extend(devin_echo_rows(text, shutil.get_terminal_size().columns))
        self.log("submit", text=text, ignored=self.ignored)
        return text


class _Screen(str):
    """A screen text with the transcript rows under its banner line. ``format`` fills the placeholders of the screen
    itself only, so that braces in the transcript stay as typed."""

    def __new__(cls, text, transcript):
        head, _, rest = text.partition("\n")
        value = super().__new__(cls, "\n".join([head, *transcript, rest]))
        value.template, value.transcript = text, list(transcript)
        return value

    def format(self, *args, **kwargs):
        head, _, rest = self.template.partition("\n")
        return "\n".join([head.format(*args, **kwargs), *self.transcript, rest.format(*args, **kwargs)])


class _TranscriptScreens(dict):
    """The Devin screens; the ready and working ones carry the transcript rows under the usage banner."""

    def __init__(self, base, transcript):
        super().__init__(base)
        self.transcript = transcript

    def __getitem__(self, name):
        text = super().__getitem__(name)
        if name in ("ready", "working") and self.transcript:
            return _Screen(text, self.transcript)
        return text


def read_key():
    """One key from the terminal, without waiting for Enter (cbreak mode when stdin is a terminal)."""
    if not os.isatty(sys.stdin.fileno()):
        return sys.stdin.read(1)
    import termios
    import tty
    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd, termios.TCSANOW)  # keeps input already typed
        return os.read(fd, 1).decode(errors="replace")
    finally:
        termios.tcsetattr(fd, termios.TCSANOW, saved)


def retirement_dialog(screens, show, log):
    """Codex's model retirement notice: shown until `2` ("Use existing model") or `1`/Enter ("Try new model"), each
    taken alone; other keys do nothing. Then the ready screen."""
    show(screens["retirement"])
    while True:
        key = read_key()
        if not key:
            return
        if key in ("1", "2", "\r", "\n"):
            break
        log("retirement_key_ignored", key=key)
    choice = "use existing model" if key == "2" else "try new model"
    log("retirement_answer", key=key, choice=choice)
    show(screens["ready"])


def discard_input(seconds):
    """Drain input bytes while the splash is on-screen, without buffering a later prompt."""
    deadline = time.monotonic() + seconds
    while (remaining := deadline - time.monotonic()) > 0:
        readable, _, _ = select.select([sys.stdin], [], [], remaining)
        if not readable:
            return
        if not os.read(sys.stdin.fileno(), 65536):
            time.sleep(max(0, deadline - time.monotonic()))
            return


def status_line(scenario, log, step=None):
    """With ``--settings`` naming a status line command (kankan's cache reporter), run it as Claude Code does, with
    ``prompt_cache.expires_at`` = now + the step's or else the scenario's ``cache_seconds`` (default 3600; ``null``
    reports no cache)."""
    if not scenario.get("status_line", True) or "--settings" not in sys.argv:
        return
    try:
        settings = json.loads(sys.argv[sys.argv.index("--settings") + 1])
        command = settings["statusLine"]["command"]
    except (IndexError, ValueError, KeyError, TypeError):
        return
    seconds = (step or {}).get("cache_seconds", scenario.get("cache_seconds", 3600))
    cache = None if seconds is None else {"expires_at": int(time.time() + seconds), "ttl": "1h", "warm": True}
    proc = subprocess.run(["sh", "-c", command], input=json.dumps({"prompt_cache": cache}), capture_output=True,
                          text=True)
    log("status_line", code=proc.returncode, expires_at=cache and cache["expires_at"])


def task_turn(log):
    """The ``turn`` of ``kankan task --json`` (v0.2 question cards, skills T§6); empty when it fails."""
    try:
        proc = subprocess.run(["kankan", "task", "--json"], capture_output=True, text=True, timeout=60)
        turn = json.loads(proc.stdout)["data"]["turn"]
        if isinstance(turn, str):
            log("turn_lookup", turn=turn)
            return turn
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as err:
        log("turn_lookup_failed", error=str(err))
        return ""
    log("turn_lookup_failed", error=f"no turn: {proc.stdout[-500:]}")
    return ""


def uses_turn(step):
    return any("{turn}" in item for argv in step.get("do", []) for item in argv) or "{turn}" in step.get("shell", "")


def substitute(step, prompt, scenario=None, log=lambda event, **fields: None):
    """``{turn}``: the token named in ``prompt``, else (for a v0.2 instance, or with "turn_from_task") the turn of
    ``kankan task --json``, looked up once at the first command that needs it (after the step's screen is shown),
    else empty; ``{file}``: a file holding ``text``."""
    found = TURN.search(prompt or "")
    values = {"{turn}": found.group(1) if found else ""}
    from_task = step.get("turn_from_task", (scenario or {}).get("turn_from_task",
                                                                bool(os.environ.get("KANKAN_INSTANCE"))))
    pending = [not found and from_task and uses_turn(step)]
    if "text" in step:
        handle = tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8")
        handle.write(step["text"])
        handle.close()
        values["{file}"] = handle.name

    def fill(item):
        if pending[0] and "{turn}" in item:
            pending[0] = False
            values["{turn}"] = task_turn(log)
        for key, value in values.items():
            item = item.replace(key, value)
        return item
    return fill


def run_step(step, screens, show, log, prompt="", scenario=None, draft=None):
    """Show the step's screen, run its commands, wait, optionally read input."""
    fill = substitute(step, prompt, scenario, log)
    screen = step.get("screen", "working")
    seconds = float(step.get("sleep", 0.5))
    if screen == "limit" and step.get("limit_text"):
        show(step["limit_text"])
    elif screen in screens:
        show(screens[screen].format(n=1))
    if step.get("spawn"):
        argv = list(step.get("spawn_argv") or ["sleep", "1000"])
        child = subprocess.Popen(argv, start_new_session=step["spawn"] == "setsid")
        log("spawned", pid=child.pid, mode=step["spawn"])
    for argv in step.get("do", []):
        argv = [fill(item) for item in argv]
        proc = subprocess.run(argv, capture_output=True, text=True)
        log("command", argv=argv, code=proc.returncode, out=proc.stdout[-2000:], err=proc.stderr[-2000:])
    if step.get("shell"):
        proc = subprocess.run(["bash", "-c", fill(step["shell"])], capture_output=True, text=True)
        log("shell", code=proc.returncode, out=proc.stdout[-2000:], err=proc.stderr[-2000:])
    deadline = time.time() + seconds
    while time.time() < deadline:
        time.sleep(0.1)
    if step.get("wait_input"):
        line = draft.read_submit(lambda: None) if draft else sys.stdin.readline()
        log("input", line=(line or "").rstrip("\n"), during=screen)
    if step.get("after_screen"):
        show(screens[step["after_screen"]].format(n=2))
        time.sleep(float(step.get("after_sleep", 0)))


if __name__ == "__main__":
    sys.exit(main())
