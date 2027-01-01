"""tmux sessions, screen capture and buffered pastes (agents technical §4.3, §5.5)."""

from __future__ import annotations

import re
import subprocess
import sys
import uuid
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence

from kankan import clock
from kankan.errors import KankanError, Status

FORBIDDEN_KEYS = {"escape", "esc", "c-c", "c-z", "c-\\", "c-d"}


def sanitize(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", name)


def session_name(prefix: str, project: str, suffix: str) -> str:
    return f"{prefix}{sanitize(project)}-{sanitize(suffix)}"


def _pane(pane: Optional[str]) -> str:
    if pane is None:
        raise KankanError(Status.INTERNAL_ERROR, "no tmux pane to write to")
    return pane


@dataclass(frozen=True)
class TerminalActivity:
    """Use of a session's terminal by people, in epoch seconds: the last attach, the last input (the attach itself when
    nothing was typed since), and whether a client is attached. kankan's own pastes and keys do not count."""
    attached_at: Optional[float]
    activity: Optional[float]
    attached: bool


class Tmux:
    def __init__(self, socket: str | None = None, config: str | None = None) -> None:
        # KANKAN_TMUX_SOCKET selects a private server (tests); inside a pane $TMUX is used.
        import os
        self.socket: str | None = socket or os.environ.get("KANKAN_TMUX_SOCKET") or None
        self.config: str | None = config  # replaces the user's configuration file for a server started by this object

    def _base(self) -> List[str]:
        return ["tmux"] + (["-L", self.socket] if self.socket else []) + (["-f", self.config] if self.config else [])

    def run(self, args: List[str], input: Optional[str] = None, check: bool = True) -> subprocess.CompletedProcess[str]:
        # as Python reads file names: whatever the locale, a folder keeps its bytes and nothing fails to decode
        proc = subprocess.run(self._base() + args, input=input, capture_output=True,
                              encoding=sys.getfilesystemencoding(), errors=sys.getfilesystemencodeerrors())
        if check and proc.returncode != 0:
            raise KankanError(Status.INTERNAL_ERROR, f"tmux {args[0]} failed: {proc.stderr.strip()}")
        return proc

    def has_session(self, name: str) -> bool:
        return self.run(["has-session", "-t", f"={name}"], check=False).returncode == 0

    def new_session(self, name: str, cwd: str, argv: List[str], env: Optional[Dict[str, str]] = None,
                    width: int = 200, height: int = 50) -> None:
        args = ["new-session", "-d", "-s", name, "-c", str(cwd), "-x", str(width), "-y", str(height)]
        for key, value in (env or {}).items():
            args += ["-e", f"{key}={value}"]
        self.run(args + ["--"] + list(argv))

    def rename_session(self, old: str, new: str) -> None:
        self.run(["rename-session", "-t", f"={old}", new])

    def kill_session(self, name: str) -> None:
        self.run(["kill-session", "-t", f"={name}"], check=False)

    def set_option(self, session: str, option: str, value: str) -> None:
        self.run(["set-option", "-t", f"={session}:", option, value])

    def get_option(self, session: str, option: str) -> Optional[str]:
        proc = self.run(["show-options", "-v", "-t", f"={session}:", option], check=False)
        return proc.stdout.strip() if proc.returncode == 0 else None

    def sessions(self) -> List[str]:
        proc = self.run(["list-sessions", "-F", "#{session_name}"], check=False)
        return proc.stdout.split() if proc.returncode == 0 else []

    def sessions_with_option(self, option: str, strict: bool = False) -> Dict[str, str]:
        """Session names with a user option's value ("" if unset), read in one call (atomic w.r.t. renames).
        A failure reads as no session; with ``strict``, only the absence of a server does."""
        # -u: in a non-UTF-8 locale tmux prints the tab and non-ASCII letters as "_"
        proc = self.run(["-u", "list-sessions", "-F", "#{session_name}\t#{" + option + "}"], check=False)
        if proc.returncode != 0:
            error = proc.stderr.strip()
            if strict and not (error.startswith("no server running on ")
                               or error.endswith("(No such file or directory)")):
                raise KankanError(Status.NEEDS_ACTION, error or f"tmux failed with exit code {proc.returncode}")
            return {}
        # not splitlines(), which also cuts at a byte of some letters read in a single-byte locale
        return dict((line.split("\t", 1) + [""])[:2] for line in proc.stdout.split("\n") if line)

    def session_targets_with_option(self, option: str) -> Dict[str, tuple[str, str]]:
        """Read each session name, stable session ID and option together."""
        # -u and split("\n"): as in sessions_with_option
        proc = self.run(["-u", "list-sessions", "-F", "#{session_name}\t#{session_id}\t#{" + option + "}"], check=False)
        if proc.returncode != 0:
            return {}
        found = {}
        for line in proc.stdout.split("\n"):
            name, target, owner = (line.split("\t", 2) + ["", ""])[:3]
            if target.startswith("$") and target[1:].isdigit():
                found[name] = (target, owner)
        return found

    def kill_session_id(self, target: str) -> None:
        self.run(["kill-session", "-t", target], check=False)

    def pane_of_session(self, name: str) -> str:
        proc = self.run(["list-panes", "-t", f"={name}", "-F", "#{pane_id}"], check=False)
        if proc.returncode != 0 or not proc.stdout.strip():
            raise KankanError(Status.CONFIG_ERROR, f"tmux session {name} not found")
        return proc.stdout.split()[0]

    def capture(self, pane: str) -> str:
        return self.run(["capture-pane", "-p", "-t", pane]).stdout

    def capture_history(self, pane: str, lines: int = 2000) -> str:
        """Bounded history with the pane geometry and scrollback counters from the same command queue."""
        layout = "kankan-pane-capture #{pane_width} #{pane_height} #{history_size} #{history_limit} " + str(lines)
        return self.run(["display-message", "-p", "-t", pane, layout, ";",
                         "capture-pane", "-p", "-t", pane, "-S", str(-lines)]).stdout

    def pane_pipe(self, pane: str) -> bool:
        proc = self.run(["display-message", "-p", "-t", pane, "#{pane_pipe}"], check=False)
        return proc.returncode == 0 and proc.stdout.strip() == "1"

    def pipe_open(self, pane: str, command: str) -> None:
        self.run(["pipe-pane", "-t", pane, command])

    def pipe_close(self, pane: str) -> None:
        self.run(["pipe-pane", "-t", pane], check=False)

    def paste(self, pane: Optional[str], text: str, submit_key: Optional[str] = "Enter",
              submit_delay_seconds: float = 0) -> None:
        """Send ``text`` whole through a uniquely named buffer, deleted after use, then submit. ``pane`` is None for
        a launcher outside tmux, which tests' fake ``Tmux`` objects accept; this one refuses it."""
        pane = _pane(pane)
        buffer = f"kankan-{uuid.uuid4().hex}"
        self.run(["load-buffer", "-b", buffer, "-"], input=text)
        try:
            self.run(["paste-buffer", "-d", "-p", "-b", buffer, "-t", pane])
        finally:
            self.run(["delete-buffer", "-b", buffer], check=False)
        if submit_key:
            if text and submit_delay_seconds:
                clock.sleep(submit_delay_seconds)
            self.send_keys(pane, [submit_key])

    def send_keys(self, pane: Optional[str], keys: List[str]) -> None:
        """Send named keys one by one; interrupt keys are refused (§8.6). ``pane`` as for ``paste``."""
        pane = _pane(pane)
        for key in keys:
            if key.lower() in FORBIDDEN_KEYS:
                raise KankanError(Status.INTERNAL_ERROR, f"kankan never sends {key} to an agent")
            self.run(["send-keys", "-t", pane, key])

    def terminal_activity(self, session: str) -> TerminalActivity:
        """The terminal use of ``session``, kept by tmux after a detach; all empty when nobody ever attached."""
        proc = self.run(["display-message", "-p", "-t", f"={session}:",
                         "#{session_last_attached}\t#{session_activity}\t#{session_attached}"], check=False)
        parts = proc.stdout.rstrip("\n").split("\t")
        if proc.returncode != 0 or len(parts) != 3 or not parts[0].isdigit():
            return TerminalActivity(None, None, False)
        attached_at = float(parts[0])
        activity = max(attached_at, float(parts[1])) if parts[1].isdigit() else attached_at
        return TerminalActivity(attached_at, activity, parts[2].isdigit() and int(parts[2]) > 0)

    def client_activity(self, session: str) -> Optional[float]:
        """Latest keyboard activity (epoch seconds) of the clients attached to ``session``."""
        proc = self.run(["list-clients", "-t", f"={session}", "-F", "#{client_activity}"], check=False)
        values = [float(v) for v in proc.stdout.split() if v.strip().isdigit()] if proc.returncode == 0 else []
        return max(values) if values else None

    def session_activity(self, session: str) -> Optional[float]:
        """Last session activity, retained after clients detach, in whole epoch seconds."""
        proc = self.run(["display-message", "-p", "-t", f"={session}:", "#{session_activity}"], check=False)
        value = proc.stdout.strip()
        return float(value) if proc.returncode == 0 and value.isdigit() else None

    def watchers(self, pane: str) -> Optional[tuple[int, int]]:
        """The clients that show ``pane``'s session or window, and the session's last activity (whole epoch seconds,
        kept after they detach; ``send-keys`` and ``paste-buffer`` do not change it). None when tmux does not tell."""
        proc = self.run(["display-message", "-p", "-t", pane,
                         "#{session_attached} #{window_active_clients} #{session_activity}"], check=False)
        values = proc.stdout.split()
        if proc.returncode != 0 or len(values) != 3 or not all(value.isdigit() for value in values):
            return None
        return max(int(values[0]), int(values[1])), int(values[2])

    def guarded_input(self, pane: str, *, checks: Sequence[tuple[str, int]], activity: int,
                      cursor: Optional[tuple[int, int]] = None, text: Optional[str] = None,
                      key: Optional[str] = None) -> str:
        """Paste ``text`` or send ``key``, in the tmux command that checks the pane (agy-quota-resume T§3): alive and
        in its normal mode, no client on it, the session's activity still ``activity``, the first visible row matching
        each regular expression of ``checks`` at its 1-based row (0: no row matches), the cursor at ``cursor``. The
        expressions are fixed texts without ``,``, ``}`` and ``#``. ``sent``, ``withheld`` when a check fails or the
        text could not be loaded, or ``uncertain`` when tmux failed after the command was given."""
        if (text is None) == (key is None) or (key or "").lower() in FORBIDDEN_KEYS:
            raise KankanError(Status.INTERNAL_ERROR, "a guarded input is one text or one permitted key")
        conditions = ["#{==:#{pane_dead},0}", "#{==:#{pane_in_mode},0}", "#{==:#{session_attached},0}",
                      "#{==:#{window_active_clients},0}", "#{==:#{session_activity}," + str(activity) + "}"]
        if cursor is not None:
            conditions.append("#{==:#{cursor_x} #{cursor_y}," + f"{cursor[0]} {cursor[1]}" + "}")
        for pattern, row in checks:
            if re.search(r"[,}#]", pattern):
                raise KankanError(Status.INTERNAL_ERROR, f"a guard pattern tmux cannot read: {pattern}")
            conditions.append("#{==:#{C/r:" + pattern + "}," + str(row) + "}")
        guard = conditions[0]
        for condition in conditions[1:]:
            guard = "#{&&:" + guard + "," + condition + "}"
        buffer = f"kankan-{uuid.uuid4().hex}"
        if text is not None:
            if self.run(["load-buffer", "-b", buffer, "-"], input=text, check=False).returncode != 0:
                return "withheld"
            command = f"paste-buffer -d -p -b {buffer} -t {pane}"
        else:
            command = f"send-keys -t {pane} {key}"
        try:
            proc = self.run(["if-shell", "-F", "-t", pane, guard, f"{command} ; display-message -p sent",
                             "display-message -p withheld"], check=False)
        finally:
            if text is not None:
                self.run(["delete-buffer", "-b", buffer], check=False)
        answer = proc.stdout.strip()
        return answer if proc.returncode == 0 and answer in ("sent", "withheld") else "uncertain"

    def buffers(self) -> List[str]:
        proc = self.run(["list-buffers", "-F", "#{buffer_name}"], check=False)
        return proc.stdout.split() if proc.returncode == 0 else []

    def pane_pid(self, pane: str) -> Optional[int]:
        proc = self.run(["display-message", "-p", "-t", pane, "#{pane_pid}"], check=False)
        return int(proc.stdout.strip()) if proc.returncode == 0 and proc.stdout.strip().isdigit() else None
