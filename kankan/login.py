"""Logged-out agents, the login pause and the `Login` card (technical §31.11, agentlogin technical §3–§6, §13).

``<gcd>/kankan/agent-login.json``, changed only under ``agent-login.lock`` through ``change``:

- ``types``: per agent type ``since`` (the type is logged out while it is set), ``host``, ``seat``, ``card``,
  ``episode`` (a counter), ``recovered_at``, ``resend_blocked``, ``stored_login_mtime``, ``announced`` (the episode
  whose comment was posted),
  ``last_check``/``last_check_result`` and ``expiring = {left, seen_at, host, notified_day}``;
- ``pause_types``: the types logged out during the current pause; ``last_pause = {id, types, ended_at, announced}``
  once it ended, so every launcher knows which seats restart;
- ``coordinator = {pid, start}``: the launcher that runs the checks, the attempts and the card;
- ``login_card = {id, created_at, cursor}``, ``attempts = {type: {...}}``, ``commands_done`` (action IDs).
"""

from __future__ import annotations

import os
import re
import signal
import socket
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional, Tuple, TypeVar

from kankan import clock, messages, procutil
from kankan.adapters import Adapter, classify, tail
from kankan.boardreader import LIVE, max_age
from kankan.config import Paths, atomic_write_json, file_lock, project_lock, read_json
from kankan.errors import KankanError, Status
from kankan.tmux import Tmux, session_name

if TYPE_CHECKING:
    from kankan.project import Project
    from kankan.trello import Comment

T = TypeVar("T")

LOGIN_TIMEOUT = 15.0  # seconds for a login check, as ``doctor`` (T§31.11 "Confirmation")
NO_LOOP_SECONDS = 300  # a new episode this soon after a recovery blocks the automatic restart (F§5 "No loop")
WARNING_KEEP_SECONDS = 3600  # the card stays an hour after the advance warning was last seen (F§6)
LINK_WAIT_SECONDS = 30  # an attempt that shows no link in this time failed (T§4 "Reading the link")
STATUS_KEEP_SECONDS = 5  # the wrapper keeps the pane this long after the command exits
DONE_KEEP = 200  # used command action IDs kept
COMMAND = re.compile(r"^\s*(login(?:\s+(?P<type>\S+))?|code:\s*(?P<code>\S+)|resume)\s*$", re.I)


# ---------------------------------------------------------------- the record
def _path(paths: Paths) -> Path:
    return paths.kankan_dir / "agent-login.json"


def load(paths: Paths) -> Dict[str, Any]:
    data = read_json(_path(paths), {}) or {}
    return data if isinstance(data, dict) else {}


def change(paths: Paths, fn: Callable[[Dict[str, Any]], T]) -> T:
    with file_lock(paths.kankan_dir / "agent-login.lock", timeout=30, what="agent login lock"):
        data = load(paths)
        result = fn(data)
        atomic_write_json(_path(paths), data)
        return result


def _types(data: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    types = data.setdefault("types", {})
    return types if isinstance(types, dict) else {}


def paused(paths: Paths, data: Optional[Dict[str, Any]] = None) -> List[str]:
    """The logged-out types (agentlogin T§3): the project is paused while this is not empty."""
    data = load(paths) if data is None else data
    return sorted(name for name, entry in (data.get("types") or {}).items() if isinstance(entry, dict) and entry.get("since"))


def host() -> str:
    return socket.gethostname()


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(value: Optional[str]) -> Optional[float]:
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return None


def human(value: Optional[str]) -> str:
    """``2026-12-03 10:15 UTC``."""
    stamp = _parse(value)
    if stamp is None:
        return value or "?"
    return datetime.fromtimestamp(stamp, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _hm(stamp: float) -> str:
    return datetime.fromtimestamp(stamp, timezone.utc).strftime("%H:%M UTC")


def mark_out(project: Project, agent_type: str, seat: Optional[str], card: Optional[str], *, excerpt: str = "",
             pattern: Optional[str] = None, login_files: Optional[List[str]] = None) -> bool:
    """The type is logged out (T§31.11 "Record"): True when this starts an episode. Written under the project lock,
    so a transition an agent command is running completes before the pause is published (agentlogin T§3)."""
    stamp = now_iso()

    def mark(data: Dict[str, Any]) -> bool:
        entry = _types(data).setdefault(agent_type, {})
        if entry.get("since"):
            return False
        recovered = _parse(entry.get("recovered_at"))
        entry.update(since=stamp, host=host(), seat=seat, card=card, expiring=None, episode=int(entry.get("episode") or 0) + 1,
                     stored_login_mtime=files_mtime(login_files or []))
        if recovered is not None and time.time() - recovered < NO_LOOP_SECONDS:
            entry["resend_blocked"] = True
        pauses = data.setdefault("pause_types", [])
        if agent_type not in pauses:
            pauses.append(agent_type)
        if not data.get("pause_id"):  # a counter: two pauses can start within one second
            data["pause_count"] = int(data.get("pause_count") or 0) + 1
            data["pause_id"] = f"{data['pause_count']}-{stamp}"
        return True
    with project_lock(project.paths):
        started = change(project.paths, mark)
    if started:
        project.log("agent_logged_out", seat=seat, type=agent_type, card=card, pattern=pattern, excerpt=excerpt[-1500:])
    return started


def recover(project: Project, agent_type: str, means: str, *, force: bool = False) -> bool:
    """The type is logged in again (agentlogin T§5): True when its ``since`` was cleared. With ``resend_blocked`` only a
    forced recovery (a successful attempt, ``resume``) clears it (T§13 "No loop"). When the last type recovers, the
    pause becomes ``last_pause``."""
    stamp = now_iso()

    def clear(data: Dict[str, Any]) -> bool:
        entry = _types(data).get(agent_type)
        if not entry or not entry.get("since"):
            return False
        entry["last_check_result"] = "in"
        if entry.get("resend_blocked") and not force:
            return False
        entry.update(since=None, recovered_at=stamp, resend_blocked=False)
        if not paused(project.paths, data):
            data["last_pause"] = {"id": data.get("pause_id") or stamp, "types": list(data.get("pause_types") or []),
                                  "ended_at": stamp, "announced": False}
            data["pause_types"], data["pause_id"] = [], None
        return True
    done = change(project.paths, clear)
    if done:
        project.log("agent_logged_in", type=agent_type, means=means)
    return done


def note_expiring(paths: Paths, agent_type: str, left: str) -> None:
    """An advance login warning seen on a screen (T§31.11 "Advance warning")."""
    def note(data: Dict[str, Any]) -> None:
        entry = _types(data).setdefault(agent_type, {})
        if entry.get("since"):
            return
        old = entry.get("expiring") or {}
        entry["expiring"] = {"left": left, "seen_at": now_iso(), "host": host(), "notified_day": old.get("notified_day")}
    change(paths, note)


def expiring_fresh(entry: Dict[str, Any], now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """The type's advance warning while it was seen in the last hour."""
    warning = entry.get("expiring") or None
    seen = _parse((warning or {}).get("seen_at"))
    if warning is None or seen is None or (now or time.time()) - seen > WARNING_KEEP_SECONDS:
        return None
    return dict(warning)


def files_mtime(files: List[str]) -> Optional[float]:
    """The newest modification time of the stored login files (agentlogin T§5), None when none exists."""
    times = []
    for name in files:
        try:
            times.append(os.stat(expand_path(name)).st_mtime)
        except OSError:
            continue
    return max(times) if times else None


_VAR = re.compile(r"\$\{(?P<name>[A-Za-z_][A-Za-z0-9_]*)(?::-(?P<default>[^}]*))?\}")


def expand_path(name: str) -> str:
    """``${VAR:-default}`` and ``~`` in an adapter path (``login_files``)."""
    value = _VAR.sub(lambda m: os.environ.get(m.group("name")) or (m.group("default") or ""), name)
    return os.path.expanduser(value)


def poll_seconds(project: Project) -> float:
    """``login_poll_minutes`` in seconds; tests shorten it with ``KANKAN_LOGIN_POLL_SECONDS`` (0.5 to 60)."""
    try:
        value = float(os.environ.get("KANKAN_LOGIN_POLL_SECONDS", ""))
        if 0.5 <= value <= 60:
            return value
    except ValueError:
        pass
    return float(project.cfg.login_poll_minutes * 60)


# ---------------------------------------------------------------- login checks without blocking the launcher
class Check:
    """A login check running in the background (T§31.11 "Confirmation"): ``poll`` gives ``in``, ``out`` or ``unknown``
    (no answer within ``LOGIN_TIMEOUT``), None while it runs."""

    def __init__(self, argv: List[str]) -> None:
        self.started: float = clock.monotonic()
        self.process: Optional[subprocess.Popen[bytes]] = None
        try:
            self.process = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                            stderr=subprocess.DEVNULL, start_new_session=True)
        except OSError:
            self.process = None

    def poll(self) -> Optional[str]:
        if self.process is None:
            return "unknown"
        code = self.process.poll()
        if code is not None:
            return "in" if code == 0 else "out"
        if clock.monotonic() - self.started >= LOGIN_TIMEOUT:
            self.cancel()
            return "unknown"
        return None

    def cancel(self) -> None:
        if self.process is not None and self.process.poll() is None:
            try:
                os.killpg(self.process.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            self.process.wait()


# ---------------------------------------------------------------- commands on the card and the login output
def parse_command(text: str) -> Optional[Tuple[str, Optional[str]]]:
    """``("login", type or None)``, ``("code", code)``, ``("resume", None)`` from a comment's first line."""
    first = (text or "").strip().split("\n", 1)[0]
    match = COMMAND.match(first)
    if not match:
        return None
    word = match.group(1).split(":")[0].split()[0].lower()
    if word == "code":
        return "code", match.group("code")
    if word == "resume":
        return "resume", None
    return "login", (match.group("type") or None)


def extract_link(adapter: Adapter, text: str) -> Optional[Tuple[str, Optional[str]]]:
    """The sign-in link and, for a device login, the code the user enters (agentlogin T§4), from a raw capture."""
    if not adapter.login_url:
        return None
    url = re.search(adapter.login_url, text, re.I | re.M)
    if not url:
        return None
    code = None
    if adapter.login_user_code:
        found = re.search(adapter.login_user_code, text, re.I | re.M)
        if not found:
            return None
        code = found.group("code")
    return url.group(0), code


def attempt_session(paths: Paths, agent_type: str) -> str:
    return session_name("kk-", paths.project, f"login-{agent_type}")


def probe_session(paths: Paths, agent_type: str) -> str:
    return session_name("kk-", paths.project, f"probe-{agent_type}")


def kill_sessions(tmux: Tmux, paths: Paths) -> List[str]:
    """``kankan stop`` and ``destroy``: end the login attempts and probes of the project (agentlogin T§4)."""
    prefixes = (session_name("kk-", paths.project, "login-"), session_name("kk-", paths.project, "probe-"))
    killed = []
    try:
        names = tmux.sessions()
    except Exception:  # noqa: BLE001 - no tmux server: nothing to end
        return []
    for name in names:
        if name.startswith(prefixes):
            tmux.kill_session(name)
            killed.append(name)
    if killed:
        def forget(data: Dict[str, Any]) -> None:
            data["attempts"] = {}
            data.pop("probes", None)
        change(paths, forget)
    return killed


def waiting_tasks(project: Project) -> List[Dict[str, str]]:
    """The tasks held by seats (agentlogin F§4.2): card id, title and url when known."""
    from kankan.seatstate import load_state
    found = []
    for seat in sorted(project.cfg.seats):
        task = load_state(project.paths, seat).task
        if task and task.get("card"):
            short = task.get("short")
            found.append({"seat": seat, "card": task["card"], "title": str(task.get("title") or ""),
                          "url": str(task.get("url") or (f"https://trello.com/c/{short}" if short else ""))})
    return found


def card_desc(project: Project, data: Dict[str, Any], tasks: List[Dict[str, str]], now: Optional[float] = None) -> str:
    """The `Login` card's description (agentlogin F§4.2), deterministic for one state."""
    types = data.get("types") or {}
    out = paused(project.paths, data)
    lines = []
    for name in out:
        entry = types[name]
        lines.append(messages.LOGIN_DESC_OUT.format(type=name, host=entry.get("host") or host(),
                                                    since=human(entry.get("since"))))
    warned = sorted(name for name, entry in types.items() if name not in out and expiring_fresh(entry, now))
    for name in warned:
        warning = types[name]["expiring"]
        lines.append(messages.LOGIN_DESC_EXPIRING.format(type=name, host=warning.get("host") or host(),
                                                         left=warning.get("left"), seen=human(warning.get("seen_at"))))
    lines.append("")
    if tasks:
        lines.append(messages.LOGIN_DESC_WAITING)
        lines += [f"- {task['url'] or task['card']}" + (f" ({task['title']})" if task["title"] else "") for task in tasks]
    else:
        lines.append(messages.LOGIN_DESC_NONE_WAITING)
    concerned = out + warned
    for name in concerned:
        adapter = _adapter(project, name)
        command = "login" if len(concerned) == 1 else f"login {name}"
        login = " ".join(adapter.login_command) if adapter and adapter.login_command else f"{name} /login"
        seat = next((s for s in sorted(project.cfg.seats) if s.startswith(f"{name}-")), f"{name}-1")
        lines += ["", messages.LOGIN_DESC_HOW.format(type=name), messages.LOGIN_DESC_BOARD.format(command=command),
                  messages.LOGIN_DESC_TERMINAL.format(host=host(), login=login,
                                                      session=session_name("ai-", project.paths.project, seat))]
    lines += ["", messages.LOGIN_DESC_END]
    return "\n".join(lines)


def _adapter(project: Project, agent_type: str) -> Optional[Adapter]:
    from kankan.adapters import load_adapter
    try:
        return load_adapter(project.paths, agent_type, read_only=True)
    except KankanError:
        return None


def project_types(project: Project) -> List[str]:
    """The agent types kankan knows for this project (its adapters)."""
    from kankan.adapters import adapter_types
    return sorted(adapter_types(project.paths))


# ---------------------------------------------------------------- the coordinator (agentlogin T§3–§6)
class Coordinator:
    """The login duties of one launcher of the project: elected by PID, it runs the login checks and probes, the
    attempts and the `Login` card. ``step`` is called on every pass of its launcher and never blocks for long."""

    def __init__(self, project: Project, tmux: Tmux, log: Callable[..., None]) -> None:
        self.project: Project = project
        self.tmux: Tmux = tmux
        self.log: Callable[..., None] = log
        self.checks: Dict[str, Check] = {}
        self.next_check: Dict[str, float] = {}
        self.probes: Dict[str, Dict[str, Any]] = {}
        self.next_card: float = 0.0
        self.retry_at: float = 0.0
        self.pid: int = os.getpid()
        self.start: Optional[int] = procutil.start_time(self.pid)

    @property
    def paths(self) -> Paths:
        return self.project.paths

    # ------------------------------------------------------------ election
    @staticmethod
    def needed(data: Dict[str, Any]) -> bool:
        types = data.get("types") or {}
        return any(isinstance(e, dict) and (e.get("since") or e.get("expiring")) for e in types.values()) \
            or bool(data.get("login_card")) or bool(data.get("attempts")) \
            or bool((data.get("last_pause") or {}) and not (data.get("last_pause") or {}).get("announced"))

    def elected(self, data: Dict[str, Any]) -> bool:
        current = data.get("coordinator") or {}
        if current.get("pid") == self.pid and current.get("start") == self.start:
            return True
        if current.get("pid") and procutil.alive(current.get("pid"), current.get("start")):
            return False

        def take(record: Dict[str, Any]) -> bool:
            held = record.get("coordinator") or {}
            if held.get("pid") and (held.get("pid"), held.get("start")) != (self.pid, self.start) \
                    and procutil.alive(held.get("pid"), held.get("start")):
                return False
            record["coordinator"] = {"pid": self.pid, "start": self.start}
            return True
        taken = change(self.paths, take)
        if taken:
            self.log("login_coordinator")
        return taken

    def cancel(self) -> None:
        for check in self.checks.values():
            check.cancel()
        self.checks = {}
        for agent_type in list(self.probes):
            self.end_probe(agent_type)

    def children(self) -> set[int]:
        return {check.process.pid for check in self.checks.values() if check.process is not None}

    # ------------------------------------------------------------ one pass
    def step(self) -> None:
        """One pass; a failure is logged and the duties wait ``qa_poll_seconds``: never the launcher's end."""
        if clock.monotonic() < self.retry_at:
            return
        try:
            data = load(self.paths)
            if not self.needed(data) or not self.elected(data):
                return
            self.check_types(data)
            self.attempts_step()
            self.card_step()
        except KankanError as err:
            self.log("login_coordinator_failed", status=err.status.value, error=err.message)
            self.retry_at = clock.monotonic() + self.project.cfg.qa_poll_seconds
        except Exception as err:  # noqa: BLE001 - a launcher holding a task must survive its login duties
            self.log("login_coordinator_failed", status="internal_error", error=repr(err))
            self.retry_at = clock.monotonic() + self.project.cfg.qa_poll_seconds

    # ------------------------------------------------------------ checks and probes (agentlogin T§5)
    def check_types(self, data: Dict[str, Any]) -> None:
        now = clock.monotonic()
        for agent_type in paused(self.paths, data):
            adapter = _adapter(self.project, agent_type)
            if adapter is None:
                continue
            check = self.checks.get(agent_type)
            if check is not None:
                result = check.poll()
                if result is None:
                    continue
                self.checks.pop(agent_type)
                self.log("login_check", type=agent_type, result=result)

                def note(record: Dict[str, Any], result: str = result) -> None:
                    entry = _types(record).get(agent_type) or {}
                    entry.update(last_check=now_iso(), last_check_result=result)
                change(self.paths, note)
                if result == "in":
                    recover(self.project, agent_type, "check")
                continue
            if now < self.next_check.get(agent_type, 0.0):
                continue
            self.next_check[agent_type] = now + poll_seconds(self.project)
            if adapter.login_check_confirms and adapter.login_check:
                self.checks[agent_type] = Check(list(adapter.login_check))
            elif not adapter.login_check_confirms and agent_type not in self.probes:
                entry = (data.get("types") or {}).get(agent_type) or {}
                mtime = files_mtime(adapter.login_files)
                if mtime is not None and mtime != entry.get("stored_login_mtime"):
                    self.start_probe(agent_type, adapter, mtime)
        for agent_type in list(self.probes):
            self.probe_step(agent_type)

    def start_probe(self, agent_type: str, adapter: Adapter, mtime: float) -> None:
        name = probe_session(self.paths, agent_type)
        self.tmux.kill_session(name)
        seat = next((s for s in sorted(self.project.cfg.seats) if s.startswith(f"{agent_type}-")), None)
        cwd = self.paths.seat_worktree(seat) if seat else self.paths.repo
        if not Path(cwd).is_dir():
            cwd = self.paths.repo
        self.tmux.new_session(name, str(cwd), list(adapter.command), width=120, height=40)
        self.tmux.set_option(name, "@kankan_repo", str(self.paths.repo))
        self.probes[agent_type] = {"session": name, "started": clock.monotonic(), "mtime": mtime, "ready": False}
        self.log("login_probe_started", type=agent_type, session=name)

    def probe_step(self, agent_type: str) -> None:
        probe = self.probes[agent_type]
        adapter = _adapter(self.project, agent_type)
        try:
            screen = self.tmux.capture(self.tmux.pane_of_session(probe["session"]))
        except Exception:  # noqa: BLE001 - the probe's agent exited: no conclusion
            screen = None
        if adapter is None or screen is None:
            self.end_probe(agent_type)
            return
        state = classify(adapter, screen, self.project.cfg.tail_lines).state
        if state == "logged_out":
            self.end_probe(agent_type)
            mtime = probe["mtime"]

            def keep(record: Dict[str, Any]) -> None:
                entry = _types(record).get(agent_type) or {}
                entry["stored_login_mtime"] = mtime
            change(self.paths, keep)
            self.log("login_probe", type=agent_type, result="out")
            return
        probe["ready"] = probe["ready"] or state == "ready"
        if clock.monotonic() - probe["started"] >= self.project.cfg.login_probe_seconds:
            self.end_probe(agent_type)
            self.log("login_probe", type=agent_type, result="in" if probe["ready"] else "unknown")
            if probe["ready"]:
                recover(self.project, agent_type, "probe")

    def end_probe(self, agent_type: str) -> None:
        probe = self.probes.pop(agent_type, None)
        if probe:
            self.tmux.kill_session(probe["session"])

    # ------------------------------------------------------------ attempts (agentlogin T§4)
    def status_path(self, agent_type: str) -> Path:
        return self.paths.kankan_dir / f"login-{agent_type}.status"

    def start_attempt(self, agent_type: str, adapter: Adapter) -> None:
        name = attempt_session(self.paths, agent_type)
        self.tmux.kill_session(name)
        status = self.status_path(agent_type)
        status.unlink(missing_ok=True)
        wrapper = ['sh', '-c', f'"$@"; echo $? > {_quote(str(status))}.tmp && mv {_quote(str(status))}.tmp '
                   f'{_quote(str(status))}; sleep {STATUS_KEEP_SECONDS}', 'kankan-login', *adapter.login_command]
        self.tmux.new_session(name, str(self.paths.repo), wrapper, env={"BROWSER": "/bin/false"}, width=200, height=50)
        self.tmux.set_option(name, "@kankan_repo", str(self.paths.repo))
        started = time.time()
        attempt = {"session": name, "started_at": started,
                   "expires_at": started + self.project.cfg.login_attempt_minutes * 60,
                   "link_posted": False, "code_sent": False}

        def put(record: Dict[str, Any]) -> None:
            record.setdefault("attempts", {})[agent_type] = attempt
        change(self.paths, put)
        self.log("login_attempt_started", type=agent_type, session=name)

    def end_attempt(self, agent_type: str, text: Optional[str], op: str) -> None:
        attempt = (load(self.paths).get("attempts") or {}).get(agent_type) or {}
        if attempt.get("session"):
            self.tmux.kill_session(attempt["session"])
        self.status_path(agent_type).unlink(missing_ok=True)

        def drop(record: Dict[str, Any]) -> None:
            (record.get("attempts") or {}).pop(agent_type, None)
        change(self.paths, drop)
        if text:
            self.post(text, f"login-{op}-{agent_type}-{int(attempt.get('started_at') or 0)}")

    def capture(self, session: str) -> Optional[str]:
        if not self.tmux.has_session(session):
            return None
        result = self.tmux.run(["capture-pane", "-p", "-J", "-t", f"={session}:"], check=False)
        return result.stdout if result.returncode == 0 else None

    def attempts_step(self) -> None:
        attempts = dict(load(self.paths).get("attempts") or {})
        now = time.time()
        for agent_type, attempt in attempts.items():
            adapter = _adapter(self.project, agent_type)
            screen = self.capture(attempt["session"])
            last = _last_line(screen or "")
            status = self.status_path(agent_type)
            if status.exists():
                try:
                    exit_code = int(status.read_text().strip() or "1")
                except ValueError:
                    exit_code = 1
                self.log("login_attempt_ended", type=agent_type, code=exit_code)
                if exit_code == 0:
                    self.end_attempt(agent_type, messages.LOGIN_ATTEMPT_OK.format(type=agent_type), "ok")
                    self.succeeded(agent_type)
                else:
                    self.end_attempt(agent_type, messages.LOGIN_ATTEMPT_FAILED.format(type=agent_type, line=last), "failed")
                continue
            if screen is None:
                self.log("login_attempt_ended", type=agent_type, code=None)
                self.end_attempt(agent_type, messages.LOGIN_ATTEMPT_FAILED.format(type=agent_type, line=last or "-"),
                                 "failed")
                continue
            if now >= attempt["expires_at"]:
                self.log("login_attempt_expired", type=agent_type)
                self.end_attempt(agent_type, messages.LOGIN_ATTEMPT_EXPIRED.format(type=agent_type), "expired")
                continue
            if attempt.get("link_posted") or adapter is None:
                continue
            found = extract_link(adapter, screen)
            if found is None:
                if now - attempt["started_at"] >= LINK_WAIT_SECONDS:
                    self.end_attempt(agent_type, messages.LOGIN_ATTEMPT_FAILED.format(type=agent_type, line=last or "-"),
                                     "failed")
                continue
            url, code = found
            ends = _hm(attempt["expires_at"])
            text = (messages.LOGIN_LINK_DEVICE.format(url=url, type=agent_type, code=code, ends=ends) if code
                    else messages.LOGIN_LINK_CLAUDE.format(url=url, type=agent_type, ends=ends))
            self.post(text, f"login-link-{agent_type}-{int(attempt['started_at'])}")

            def posted(record: Dict[str, Any]) -> None:
                current = (record.get("attempts") or {}).get(agent_type)
                if current and current.get("started_at") == attempt["started_at"]:
                    current["link_posted"] = True
            change(self.paths, posted)

    def succeeded(self, agent_type: str) -> None:
        """A successful attempt recovers a logged-out type at once, also a blocked one (agentlogin T§5); after an advance
        warning the warning is over."""
        if not recover(self.project, agent_type, "attempt", force=True):
            def clear(record: Dict[str, Any]) -> None:
                entry = _types(record).get(agent_type)
                if entry is not None:
                    entry["expiring"] = None
            change(self.paths, clear)

    # ------------------------------------------------------------ the card (agentlogin T§6)
    def card_step(self) -> None:
        data = load(self.paths)
        types = data.get("types") or {}
        now = time.time()
        for agent_type in paused(self.paths, data):
            entry = types[agent_type]
            if entry.get("announced") == entry.get("episode"):
                continue
            concerned = paused(self.paths, data)
            command = "login" if len(concerned) == 1 else f"login {agent_type}"
            text = messages.LOGIN_REFUSED_AGAIN.format(type=agent_type) if entry.get("resend_blocked") \
                else messages.LOGIN_PAUSED.format(type=agent_type, host=entry.get("host") or host(), command=command)
            self.post(text, f"login-paused-{agent_type}-{entry.get('episode')}-{entry.get('since')}")

            def announced(record: Dict[str, Any], name: str = agent_type, episode: Any = entry.get("episode")) -> None:
                _types(record)[name]["announced"] = episode
            self.mark(announced)
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        for agent_type, entry in types.items():
            warning = expiring_fresh(entry, now)
            if entry.get("since") or warning is None or warning.get("notified_day") == today:
                continue
            command = "login" if len([n for n, e in types.items() if expiring_fresh(e, now) or e.get("since")]) == 1 \
                else f"login {agent_type}"
            self.post(messages.LOGIN_EXPIRING.format(type=agent_type, host=warning.get("host") or host(),
                                                     left=warning.get("left"), command=command),
                      f"login-expiring-{agent_type}-{today}")

            def notified(record: Dict[str, Any], name: str = agent_type) -> None:
                warned = _types(record)[name].get("expiring")
                if warned:
                    warned["notified_day"] = today
            self.mark(notified)
            self.log("agent_login_expiring", type=agent_type, left=warning.get("left"))
        last = data.get("last_pause") or {}
        if last and not last.get("announced"):
            if data.get("login_card"):
                self.post(messages.LOGIN_RESUMED, f"login-resumed-{last.get('id')}")
            self.mark(lambda r: (r.get("last_pause") or {}).update(announced=True))
        data = load(self.paths)
        if not data.get("login_card"):
            return
        if not self.card_needed(data, now):
            self.archive(data)
            return
        if clock.monotonic() < self.next_card:
            return
        self.next_card = clock.monotonic() + self.project.cfg.qa_poll_seconds
        card = self.ensure_card()
        if card is None:
            return
        self.commands(card)

    def card_needed(self, data: Dict[str, Any], now: float) -> bool:
        return bool(paused(self.paths, data)) or bool(data.get("attempts")) \
            or any(expiring_fresh(entry, now) for entry in (data.get("types") or {}).values())

    def mark(self, fn: Callable[[Dict[str, Any]], Any]) -> None:
        change(self.paths, fn)

    def ensure_card(self) -> Optional[str]:
        """The open `Login` card of the `kankan` list (the upper one of two), created on top when missing, with its
        members and a current description; None when the `kankan` list is unavailable."""
        from kankan import notify
        list_id = self.project.cfg.settings_list
        if not list_id:
            return None
        data = load(self.paths)
        known = (data.get("login_card") or {}).get("id")
        read = self.project.board.settings_cards(list_id, LIVE)
        if not read.list_available:
            return None
        found = sorted((c for c in read.cards if c.name == messages.LOGIN_TITLE and not c.closed), key=lambda c: c.pos)
        card = next((c for c in found if c.id == known), None) or (found[0] if found else None)
        desc = card_desc(self.project, data, waiting_tasks(self.project))
        if card is None:
            created = self.project.trello._write_once(
                lambda: self.project.trello.create_card(list_id, messages.LOGIN_TITLE, desc, pos="top"),
                lambda: next((c for c in self.project.board.settings_cards(list_id, LIVE).cards
                              if c.name == messages.LOGIN_TITLE and not c.closed), None))
            self.log("login_card_created", card=created.id)
            notify.ensure_members(self.project, created.id)
            card_id = created.id
        else:
            card_id = card.id
            if card.desc.strip() != desc.strip():
                self.project.trello.set_card_desc(card_id, desc)
        if known != card_id:
            stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")

            def put(record: Dict[str, Any]) -> None:
                record["login_card"] = {"id": card_id, "created_at": now_iso(), "cursor": stamp}
            change(self.paths, put)
        return card_id

    def post(self, text: str, op_id: str) -> None:
        card_id = self.ensure_card()
        if card_id is None:
            self.log("login_comment_skipped", reason="no kankan list", op=op_id)
            return
        self.project.trello.comment_once(card_id, text, op_id)

    def archive(self, data: Dict[str, Any]) -> None:
        card_id = (data.get("login_card") or {}).get("id")
        if card_id:
            card = self.project.board.card(card_id, LIVE)
            if card is not None and not card.closed:
                self.project.trello.archive_card(card_id)
                self.log("login_card_archived", card=card_id)

        def clear(record: Dict[str, Any]) -> None:
            record["login_card"] = None
            record["commands_done"] = []
        change(self.paths, clear)

    # ------------------------------------------------------------ commands (agentlogin F§4.4, T§4 "Commands")
    def commands(self, card_id: str) -> None:
        from kankan import notify
        data = load(self.paths)
        cursor = (data.get("login_card") or {}).get("cursor") or ""
        comments, point = self.project.board.new_comments(card_id, cursor, max_age(self.project.cfg.qa_poll_seconds))
        me = notify.kankan_member_id(self.project)
        done = set(data.get("commands_done") or [])
        for comment in comments:
            if comment.member_id == me or comment.id in done:
                continue
            command = parse_command(comment.text)
            if command is None:
                continue

            def used(record: Dict[str, Any], action: str = comment.id) -> None:
                kept = list(record.get("commands_done") or [])
                record["commands_done"] = (kept + [action])[-DONE_KEEP:]
            change(self.paths, used)
            self.run_command(comment, command)

        def advance(record: Dict[str, Any]) -> None:
            if record.get("login_card") and record["login_card"].get("id") == card_id and point:
                record["login_card"]["cursor"] = point
        change(self.paths, advance)

    def is_admin(self, member_id: str) -> bool:
        members = self.project.board.members(max_age(self.project.cfg.poll_seconds))
        return any(mid == member_id and kind == "admin" for mid, _, kind in members)

    def run_command(self, comment: Comment, command: Tuple[str, Optional[str]]) -> None:
        kind, value = command
        reply = f"login-reply-{comment.id}"
        if not self.is_admin(comment.member_id):
            self.log("login_command_refused", member=comment.username, command=kind)
            self.post(messages.LOGIN_NOT_ADMIN, reply)
            return
        self.log("login_command", member=comment.username, command=kind)
        data = load(self.paths)
        types = data.get("types") or {}
        if kind == "resume":
            for agent_type in paused(self.paths, data):
                if types[agent_type].get("resend_blocked"):
                    recover(self.project, agent_type, "resume", force=True)
            return
        if kind == "code":
            self.send_code(value or "", reply)
            return
        concerned = [n for n, e in types.items() if e.get("since") or expiring_fresh(e)]
        chosen = value.lower() if value else (concerned[0] if len(concerned) == 1 else None)
        if chosen is None:
            choices = ", ".join(f"`login {name}`" for name in (concerned or project_types(self.project)))
            self.post(messages.LOGIN_WHICH_TYPE.format(choices=choices), reply)
            return
        agent_type = chosen
        if agent_type not in project_types(self.project):
            self.post(messages.LOGIN_NOT_NEEDED.format(type=agent_type, reason=messages.LOGIN_NOT_CONFIGURED), reply)
            return
        if agent_type not in concerned:
            self.post(messages.LOGIN_NOT_NEEDED.format(type=agent_type, reason=messages.LOGIN_NOT_OUT), reply)
            return
        adapter = _adapter(self.project, agent_type)
        if adapter is None or not adapter.login_command:
            self.post(messages.LOGIN_NO_COMMAND.format(type=agent_type, host=host()), reply)
            return
        self.start_attempt(agent_type, adapter)

    def send_code(self, code: str, reply: str) -> None:
        for agent_type, attempt in (load(self.paths).get("attempts") or {}).items():
            adapter = _adapter(self.project, agent_type)
            if adapter is None or not adapter.login_code_prompt or attempt.get("code_sent"):
                continue
            screen = self.capture(attempt["session"]) or ""
            if not re.search(adapter.login_code_prompt, screen, re.I):
                continue
            self.tmux.paste(self.tmux.pane_of_session(attempt["session"]), code, "Enter")

            def sent(record: Dict[str, Any], name: str = agent_type) -> None:
                current = (record.get("attempts") or {}).get(name)
                if current:
                    current["code_sent"] = True
            change(self.paths, sent)
            self.log("login_code_sent", type=agent_type)  # never the code itself
            self.post(messages.LOGIN_CODE_SENT.format(type=agent_type), reply)
            return
        self.post(messages.LOGIN_NO_ATTEMPT, reply)


def _quote(text: str) -> str:
    return "'" + text.replace("'", "'\\''") + "'"


def _last_line(screen: str) -> str:
    rows = [row.strip() for row in tail(screen, 40).split("\n") if row.strip()]
    return (rows[-1] if rows else "")[:200].replace("`", "'")


# ---------------------------------------------------------------- held agent commands (agentlogin T§13)
def wait_while_paused(paths: Paths, poll: float = 1.0) -> None:
    """Agent commands other than ``task`` wait while the project is paused, so their signals and card updates come
    after the pause."""
    while paused(paths):
        time.sleep(poll)


def card_orphan(project: Project) -> Optional[str]:
    """``doctor``: the open `Login` card when nothing keeps it (no pause, no warning, no attempt), else None."""
    list_id = project.cfg.settings_list
    if not list_id:
        return None
    data = load(project.paths)
    if paused(project.paths, data) or data.get("attempts") \
            or any(expiring_fresh(e) for e in (data.get("types") or {}).values() if isinstance(e, dict)):
        return None
    read = project.board.settings_cards(list_id, LIVE)
    found = [c for c in read.cards if c.name == messages.LOGIN_TITLE and not c.closed] if read.list_available else []
    return found[0].id if found else None


def status_lines(project: Project) -> Dict[str, Any]:
    """``kankan status`` (agentlogin F§8): the pause, the attempts and the warnings."""
    data = load(project.paths)
    out = paused(project.paths, data)
    types = data.get("types") or {}
    return {
        "paused": out,
        "logged_out": {name: types[name].get("since") for name in out},
        "attempts": {name: _hm(float(a.get("expires_at") or 0)) for name, a in (data.get("attempts") or {}).items()},
        "expiring": {name: {"left": w["left"], "seen_at": w.get("seen_at")}
                     for name, e in types.items() if isinstance(e, dict) and (w := expiring_fresh(e))},
    }
