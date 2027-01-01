"""Logged-out harnesses and the `Login` card (agents functional §8, technical §8): a logged-out harness stops
only its own agents; the project is never paused.

``<gcd>/kankan/agent-login.json``, changed only under ``agent-login.lock`` (a leaf lock) through ``change``:

- ``harnesses.<harness>``: ``since`` (logged out while it is set), ``episode`` (a counter, for op-ids), ``host``,
  ``instance``, ``recovered_at``, ``resend_blocked``, ``stored_login_mtime``, ``announced`` (the episode whose comment
  was posted), ``resumed`` (the episode whose recovery was announced), ``last_check``/``last_check_result`` and
  ``expiring = {left, seen_at, host, notified_day}``;
- ``coordinator = {pid, start}``: the process that runs the checks, the probes, the attempts and the card;
- ``login_card = {id, created_at, cursor}``, ``attempts.<harness>``, ``commands_done`` (comment IDs).

The coordinator is the dispatcher while it is alive, otherwise one launcher elected by process identity
(``coordinate``)."""

from __future__ import annotations

import fcntl
import os
import re
import signal
import socket
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional, Tuple, TypeVar

from kankan import clock, procutil, fastpoll, fastpoll_titles
from kankan import turbo
from kankan.boardreader import LIVE, max_age
from kankan.config import Paths, atomic_write_json, file_lock, read_json
from kankan.errors import KankanError
from kankan.refstore import INSTANCE_PREFIX
from kankan.tmux import Tmux
from kankan import messages, notify, tmux_names
from kankan.adapters import Adapter, adapter_types, classify, load_adapter, program, shipped_types, tail

if TYPE_CHECKING:
    from kankan.trello import Card, Comment
    from kankan.project import Project

T = TypeVar("T")

LOGIN_TIMEOUT = 15.0  # seconds for a login check (agents T§8 "Detection")
NO_LOOP_SECONDS = 300  # a new logout this soon after a recovery blocks the automatic restart (agents F§8 "Recovery")
WARNING_KEEP_SECONDS = 3600  # the card stays an hour after the advance warning was last seen
LINK_WAIT_SECONDS = 30  # an attempt that shows no link in this time failed
STATUS_KEEP_SECONDS = 5  # the wrapper keeps the pane this long after the command exits
DONE_KEEP = 200  # used command comment IDs kept
COMMAND = re.compile(r"^\s*(login(?:\s+(?P<harness>\S+))?|code:\s*(?P<code>\S+)|resume)\s*$", re.I)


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


def _harnesses(data: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    harnesses = data.setdefault("harnesses", {})
    return harnesses if isinstance(harnesses, dict) else {}


def out(paths: Paths, data: Optional[Dict[str, Any]] = None) -> List[str]:
    """The logged-out programs, sorted, as the `Login` card and ``kankan status`` name them (agy-quota-groups T§6)."""
    data = load(paths) if data is None else data
    return sorted(name for name, entry in (data.get("harnesses") or {}).items()
                  if isinstance(entry, dict) and entry.get("since"))


def harnesses_out(paths: Paths) -> set[str]:
    """Every harness of the logged-out programs: harnesses that share a program share its login (agy-quota-groups T§6)."""
    programs = set(out(paths))
    return programs | {harness for harness in shipped_types() if program(harness) in programs}


def harness_out(project: Project, harness: str) -> bool:
    """Whether ``harness`` is logged out: its agents wait, the dispatcher gives its types no card (agents T§8)."""
    return program(harness) in out(project.paths)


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


def mark_out(project: Project, harness: str, instance: Optional[str], *, excerpt: str = "",
             pattern: Optional[str] = None, login_files: Optional[List[str]] = None) -> bool:
    """``harness`` is logged out (found by ``instance``'s launcher): True when this starts an episode. A new episode
    within ``NO_LOOP_SECONDS`` of a recovery sets ``resend_blocked``: no automatic restart."""
    harness, stamp = program(harness), now_iso()

    def mark(data: Dict[str, Any]) -> bool:
        entry = _harnesses(data).setdefault(harness, {})
        if entry.get("since"):
            return False
        recovered = _parse(entry.get("recovered_at"))
        entry.update(since=stamp, host=host(), instance=instance, expiring=None,
                     episode=int(entry.get("episode") or 0) + 1, stored_login_mtime=files_mtime(login_files or []))
        entry["resend_blocked"] = recovered is not None and time.time() - recovered < NO_LOOP_SECONDS
        return True
    started = change(project.paths, mark)
    if started:
        project.log("agent_logged_out", instance=instance, harness=harness, pattern=pattern, excerpt=excerpt[-1500:])
    return started


def recover(project: Project, harness: str, means: str, *, force: bool = False) -> bool:
    """``harness`` is logged in again: True when its ``since`` was cleared. With ``resend_blocked`` only a forced
    recovery (a successful attempt, ``resume``) clears it."""
    harness, stamp = program(harness), now_iso()

    def clear(data: Dict[str, Any]) -> bool:
        entry = _harnesses(data).get(harness)
        if not entry or not entry.get("since"):
            return False
        entry["last_check_result"] = "in"
        if entry.get("resend_blocked") and not force:
            return False
        entry.update(since=None, recovered_at=stamp, resend_blocked=False)
        return True
    done = change(project.paths, clear)
    if done:
        project.log("agent_logged_in", harness=harness, means=means)
    return done


def note_expiring(paths: Paths, harness: str, left: str) -> None:
    """An advance login warning seen on a screen (agents T§8 "Advance warning")."""
    def note(data: Dict[str, Any]) -> None:
        entry = _harnesses(data).setdefault(program(harness), {})
        if entry.get("since"):
            return
        old = entry.get("expiring") or {}
        entry["expiring"] = {"left": left, "seen_at": now_iso(), "host": host(), "notified_day": old.get("notified_day")}
    change(paths, note)


def expiring_fresh(entry: Dict[str, Any], now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """The harness's advance warning while it was seen in the last hour."""
    warning = entry.get("expiring") or None
    seen = _parse((warning or {}).get("seen_at"))
    if warning is None or seen is None or (now or time.time()) - seen > WARNING_KEEP_SECONDS:
        return None
    return dict(warning)


def files_mtime(files: List[str]) -> Optional[float]:
    """The newest modification time of the stored login files, None when none exists."""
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
    return float(project.settings.get("login_poll_minutes") * 60)


# ---------------------------------------------------------------- login checks without blocking the caller
class Check:
    """A login check running in the background: ``poll`` gives ``in``, ``out`` or ``unknown`` (no answer within
    ``LOGIN_TIMEOUT``), None while it runs."""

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
    """``("login", harness or None)``, ``("code", code)``, ``("resume", None)`` from a comment's first line."""
    first = (text or "").strip().split("\n", 1)[0]
    match = COMMAND.match(first)
    if not match:
        return None
    word = match.group(1).split(":")[0].split()[0].lower()
    if word == "code":
        return "code", match.group("code")
    if word == "resume":
        return "resume", None
    return "login", (match.group("harness") or None)


def extract_link(adapter: Adapter, text: str) -> Optional[Tuple[str, Optional[str]]]:
    """The sign-in link and, for a device login, the code the user enters, from a raw capture."""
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


def attempt_session(project: Project, harness: str) -> str:
    return tmux_names.login_session(project.settings, project.paths.project, harness)


def probe_session(project: Project, harness: str) -> str:
    return tmux_names.probe_session(project.settings, project.paths.project, harness)


def kill_sessions(tmux: Tmux, project: Project) -> List[str]:
    """``kankan stop`` and ``destroy``: end the login attempts and probes of the project, found by their
    ``@kankan_repo`` (agents T§4.3) and their name."""
    middle = f"{tmux_names.sanitize_project(project.paths.project)}-"
    try:
        names = tmux_names.project_sessions(tmux, project.paths.repo)
    except Exception:  # noqa: BLE001 - no tmux server: nothing to end
        return []
    killed = []
    for name in names:
        rest = name.split(middle, 1)[1] if middle in name else ""
        if rest.startswith(("login-", "probe-")):
            tmux.kill_session(name)
            killed.append(name)
    if killed:
        def forget(data: Dict[str, Any]) -> None:
            data["attempts"] = {}
        change(project.paths, forget)
    return killed


def _instances(project: Project, harness: str) -> List[str]:
    """The instances of every harness that has ``harness``'s program."""
    from kankan.instances import parse_name
    names = []
    for ref in project.refs.list_raw(INSTANCE_PREFIX):
        name = ref[len(INSTANCE_PREFIX):]
        try:
            if program(parse_name(name)[1]) == program(harness):
                names.append(name)
        except KankanError:
            continue
    return sorted(names)


def waiting_cards(project: Project, harness: str) -> List[str]:
    """The cards that wait for ``harness``'s program (agents F§8): held by an instance of one of its harnesses, or
    unheld with the implementer label of one. Their URLs."""
    from kankan.cards import parse_records
    from kankan.instances import parse_name
    found = []
    for value in parse_records(project).values():
        if isinstance(value, KankanError):
            continue
        meta = value.meta
        holder, implementer = meta.get("holder"), meta.get("implementer_type")
        try:
            held = isinstance(holder, str) and program(parse_name(holder)[1]) == program(harness)
        except KankanError:
            held = False
        labelled = not holder and isinstance(implementer, str) \
            and program(implementer.split("-", 1)[0]) == program(harness) \
            and meta.get("stage") == "impl"
        if held or labelled:
            found.append(f"https://trello.com/c/{meta.get('short')}")
    return sorted(found)


def card_desc(project: Project, data: Dict[str, Any], now: Optional[float] = None) -> str:
    """The `Login` card's description, deterministic for one state."""
    harnesses = data.get("harnesses") or {}
    logged_out = out(project.paths, data)
    lines = []
    for name in logged_out:
        entry = harnesses[name]
        lines.append(messages.LOGIN_DESC_OUT.format(harness=name, host=entry.get("host") or host(),
                                                    since=human(entry.get("since"))))
        if entry.get("resend_blocked"):
            lines.append(messages.LOGIN_DESC_BLOCKED.format(harness=name))
    warned = sorted(name for name, entry in harnesses.items() if name not in logged_out and expiring_fresh(entry, now))
    for name in warned:
        warning = harnesses[name]["expiring"]
        lines.append(messages.LOGIN_DESC_EXPIRING.format(harness=name, host=warning.get("host") or host(),
                                                         left=warning.get("left"), seen=human(warning.get("seen_at"))))
    waiting = sorted({url for name in logged_out for url in waiting_cards(project, name)})
    lines.append("")
    if waiting:
        lines.append(messages.LOGIN_DESC_WAITING)
        lines += [f"- {url}" for url in waiting]
    else:
        lines.append(messages.LOGIN_DESC_NONE_WAITING)
    concerned = logged_out + warned
    for name in concerned:
        adapter = _adapter(project, name)
        if adapter and not adapter.login_command and adapter.login_terminal:
            lines += ["", messages.LOGIN_DESC_HOW.format(harness=name),
                      messages.LOGIN_DESC_TERMINAL_ONLY.format(host=host(), login=adapter.login_terminal, harness=name)]
            continue
        command = "login" if len(concerned) == 1 else f"login {name}"
        login = " ".join(adapter.login_command) if adapter and adapter.login_command else f"{name} /login"
        instances = _instances(project, name)
        terminal = messages.LOGIN_DESC_TERMINAL.format(
            host=host(), login=login, session=tmux_names.session_name(project.settings, project.paths.project,
                                                                      instances[0])) \
            if instances else messages.LOGIN_DESC_TERMINAL_ALONE.format(host=host(), login=login)
        lines += ["", messages.LOGIN_DESC_HOW.format(harness=name), messages.LOGIN_DESC_BOARD.format(command=command),
                  terminal]
    lines += ["", messages.LOGIN_DESC_END]
    return "\n".join(lines)


def _adapter(project: Project, harness: str) -> Optional[Adapter]:
    try:
        return load_adapter(project.main_checkout, harness, names=False)
    except KankanError:
        return None


def project_harnesses(project: Project) -> List[str]:
    """The harnesses kankan knows for this project (its adapters) that have a login of their own."""
    return sorted(harness for harness in adapter_types(project.main_checkout) if program(harness) == harness)


def dispatcher_alive(paths: Paths) -> bool:
    """Whether a dispatcher holds its flock ``dispatcher.lock`` (agents T§6.1). Never called by the dispatcher."""
    lock = paths.kankan_dir / "dispatcher.lock"
    try:
        fd = os.open(lock, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    except OSError:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    finally:
        os.close(fd)
    return False


# ---------------------------------------------------------------- the coordinator (agents T§8)
class Coordinator:
    """The login duties of one process of the project: the login checks and probes, the attempts and the `Login`
    card. ``step`` is called on every pass of the dispatcher or of a launcher and never blocks for long."""

    def __init__(self, project: Project, tmux: Tmux, log: Callable[..., None]) -> None:
        self.project: Project = project
        self.tmux: Tmux = tmux
        self.log: Callable[..., None] = log
        self.checks: Dict[str, Check] = {}
        self.next_check: Dict[str, float] = {}
        self.probes: Dict[str, Dict[str, Any]] = {}
        self.next_card: float = 0.0
        self.last_card: float = 0.0
        self.retry_at: float = 0.0
        self.pid: int = os.getpid()
        self.start: Optional[int] = procutil.start_time(self.pid)

    @property
    def paths(self) -> Paths:
        return self.project.paths

    def interval(self) -> float:
        return fastpoll.login_interval(self.project)

    # ------------------------------------------------------------ election
    @staticmethod
    def needed(data: Dict[str, Any]) -> bool:
        harnesses = data.get("harnesses") or {}
        return any(isinstance(e, dict) and (e.get("since") or e.get("expiring")
                                            or (e.get("episode") and e.get("resumed") != e.get("episode")))
                   for e in harnesses.values()) \
            or bool(data.get("login_card")) or bool(data.get("attempts"))

    def elected(self, data: Dict[str, Any], *, force: bool = False) -> bool:
        """Whether this process coordinates; ``force`` (the dispatcher) takes over from a live launcher."""
        current = data.get("coordinator") or {}
        if current.get("pid") == self.pid and current.get("start") == self.start:
            return True
        if not force and current.get("pid") and procutil.alive(current.get("pid"), current.get("start")):
            return False

        def take(record: Dict[str, Any]) -> bool:
            held = record.get("coordinator") or {}
            if not force and held.get("pid") and (held.get("pid"), held.get("start")) != (self.pid, self.start) \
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
        for harness in list(self.probes):
            self.end_probe(harness)

    def children(self) -> set[int]:
        return {check.process.pid for check in self.checks.values() if check.process is not None}

    # ------------------------------------------------------------ one pass
    def step(self, is_dispatcher: bool = True) -> None:
        """One pass; a failure is logged and the duties wait ``wait_poll_seconds``: never the caller's end."""
        if clock.monotonic() < self.retry_at:
            return
        try:
            if not is_dispatcher and dispatcher_alive(self.paths):
                self.cancel()  # the dispatcher coordinates
                return
            data = load(self.paths)
            if not self.needed(data) or not self.elected(data, force=is_dispatcher):
                return
            self.check_harnesses(data)
            self.attempts_step()
            self.card_step()
        except KankanError as err:
            self.log("login_coordinator_failed", status=err.status.value, error=err.message)
            self.retry_at = clock.monotonic() + self.interval()
        except Exception as err:  # noqa: BLE001 - a dispatcher or launcher must survive its login duties
            self.log("login_coordinator_failed", status="internal_error", error=repr(err))
            self.retry_at = clock.monotonic() + self.interval()

    # ------------------------------------------------------------ checks and probes
    def check_harnesses(self, data: Dict[str, Any]) -> None:
        now = clock.monotonic()
        for harness in out(self.paths, data):
            adapter = _adapter(self.project, harness)
            if adapter is None:
                continue
            check = self.checks.get(harness)
            if check is not None:
                result = check.poll()
                if result is None:
                    continue
                self.checks.pop(harness)
                self.log("login_check", harness=harness, result=result)

                def note(record: Dict[str, Any], result: str = result, name: str = harness) -> None:
                    entry = _harnesses(record).get(name) or {}
                    entry.update(last_check=now_iso(), last_check_result=result)
                change(self.paths, note)
                if result == "in":
                    recover(self.project, harness, "check")
                continue
            if now < self.next_check.get(harness, 0.0):
                continue
            self.next_check[harness] = now + poll_seconds(self.project)
            if adapter.login_check_confirms and adapter.login_check:
                self.checks[harness] = Check(list(adapter.login_check))
            elif not adapter.login_check_confirms and harness not in self.probes:
                entry = (data.get("harnesses") or {}).get(harness) or {}
                mtime = files_mtime(adapter.login_files)
                if mtime is not None and mtime != entry.get("stored_login_mtime"):
                    self.start_probe(harness, adapter, mtime)
        for harness in list(self.probes):
            self.probe_step(harness)

    def start_probe(self, harness: str, adapter: Adapter, mtime: float) -> None:
        """For a harness whose login check cannot confirm (Codex): start an agent in a hidden session; it is logged
        in when it shows no sign-in screen within ``login_probe_seconds``."""
        name = probe_session(self.project, harness)
        self.tmux.kill_session(name)
        worktrees = [self.paths.worktree_root / instance for instance in _instances(self.project, harness)]
        cwd = next((path for path in worktrees if path.is_dir()), self.paths.repo)
        self.tmux.new_session(name, str(cwd), list(adapter.command), width=120, height=40)
        self.tmux.set_option(name, tmux_names.REPO_OPTION, str(self.paths.repo))
        self.probes[harness] = {"session": name, "started": clock.monotonic(), "mtime": mtime, "ready": False}
        self.log("login_probe_started", harness=harness, session=name)

    def probe_step(self, harness: str) -> None:
        probe = self.probes[harness]
        adapter = _adapter(self.project, harness)
        try:
            screen: Optional[str] = self.tmux.capture(self.tmux.pane_of_session(probe["session"]))
        except Exception:  # noqa: BLE001 - the probe's agent exited: no conclusion
            screen = None
        if adapter is None or screen is None:
            self.end_probe(harness)
            return
        state = classify(adapter, screen, self.project.settings.get("tail_lines")).state
        if state == "logged_out":
            self.end_probe(harness)
            mtime = probe["mtime"]

            def keep(record: Dict[str, Any]) -> None:
                entry = _harnesses(record).get(harness) or {}
                entry["stored_login_mtime"] = mtime
            change(self.paths, keep)
            self.log("login_probe", harness=harness, result="out")
            return
        probe["ready"] = probe["ready"] or state == "ready"
        if clock.monotonic() - probe["started"] >= self.project.settings.get("login_probe_seconds"):
            self.end_probe(harness)
            self.log("login_probe", harness=harness, result="in" if probe["ready"] else "unknown")
            if probe["ready"]:
                recover(self.project, harness, "probe")

    def end_probe(self, harness: str) -> None:
        probe = self.probes.pop(harness, None)
        if probe:
            self.tmux.kill_session(probe["session"])

    # ------------------------------------------------------------ attempts
    def status_path(self, harness: str) -> Path:
        return self.paths.kankan_dir / f"login-{harness}.status"

    def start_attempt(self, harness: str, adapter: Adapter) -> None:
        """Run the harness's login command in a session of its own, never in an agent's session."""
        name = attempt_session(self.project, harness)
        self.tmux.kill_session(name)
        status = self.status_path(harness)
        status.unlink(missing_ok=True)
        wrapper = ["sh", "-c", f'"$@"; echo $? > {_quote(str(status))}.tmp && mv {_quote(str(status))}.tmp '
                   f"{_quote(str(status))}; sleep {STATUS_KEEP_SECONDS}", "kankan-login", *adapter.login_command]
        self.tmux.new_session(name, str(self.paths.repo), wrapper, env={"BROWSER": "/bin/false"}, width=200, height=50)
        self.tmux.set_option(name, tmux_names.REPO_OPTION, str(self.paths.repo))
        started = time.time()
        attempt = {"session": name, "started_at": started,
                   "expires_at": started + self.project.settings.get("login_attempt_minutes") * 60,
                   "link_posted": False, "code_sent": False}

        def put(record: Dict[str, Any]) -> None:
            record.setdefault("attempts", {})[harness] = attempt
        change(self.paths, put)
        self.log("login_attempt_started", harness=harness, session=name)

    def end_attempt(self, harness: str, text: Optional[str], op: str) -> None:
        attempt = (load(self.paths).get("attempts") or {}).get(harness) or {}
        if attempt.get("session"):
            self.tmux.kill_session(attempt["session"])
        self.status_path(harness).unlink(missing_ok=True)

        def drop(record: Dict[str, Any]) -> None:
            (record.get("attempts") or {}).pop(harness, None)
        change(self.paths, drop)
        if text:
            self.post(text, f"login-{op}-{harness}-{int(attempt.get('started_at') or 0)}",
                      mention=op in ("failed", "expired"))

    def capture(self, session: str) -> Optional[str]:
        if not self.tmux.has_session(session):
            return None
        result = self.tmux.run(["capture-pane", "-p", "-J", "-t", f"={session}:"], check=False)
        return result.stdout if result.returncode == 0 else None

    def attempts_step(self) -> None:
        attempts = dict(load(self.paths).get("attempts") or {})
        now = time.time()
        for harness, attempt in attempts.items():
            adapter = _adapter(self.project, harness)
            screen = self.capture(attempt["session"])
            last = _last_line(screen or "")
            status = self.status_path(harness)
            if status.exists():
                try:
                    exit_code = int(status.read_text().strip() or "1")
                except ValueError:
                    exit_code = 1
                self.log("login_attempt_ended", harness=harness, code=exit_code)
                if exit_code == 0:
                    self.end_attempt(harness, messages.LOGIN_ATTEMPT_OK.format(harness=harness), "ok")
                    self.succeeded(harness)
                else:
                    self.end_attempt(harness, messages.LOGIN_ATTEMPT_FAILED.format(harness=harness, line=last), "failed")
                continue
            if screen is None:
                self.log("login_attempt_ended", harness=harness, code=None)
                self.end_attempt(harness, messages.LOGIN_ATTEMPT_FAILED.format(harness=harness, line=last or "-"),
                                 "failed")
                continue
            if now >= attempt["expires_at"]:
                self.log("login_attempt_expired", harness=harness)
                self.end_attempt(harness, messages.LOGIN_ATTEMPT_EXPIRED.format(harness=harness), "expired")
                continue
            if attempt.get("link_posted") or adapter is None:
                continue
            found = extract_link(adapter, screen)
            if found is None:
                if now - attempt["started_at"] >= LINK_WAIT_SECONDS:
                    self.end_attempt(harness, messages.LOGIN_ATTEMPT_FAILED.format(harness=harness, line=last or "-"),
                                     "failed")
                continue
            url, code = found
            ends = _hm(attempt["expires_at"])
            text = (messages.LOGIN_LINK_DEVICE.format(url=url, harness=harness, code=code, ends=ends) if code
                    else messages.LOGIN_LINK_CLAUDE.format(url=url, harness=harness, ends=ends))
            self.post(text, f"login-link-{harness}-{int(attempt['started_at'])}")

            def posted(record: Dict[str, Any], name: str = harness) -> None:
                current = (record.get("attempts") or {}).get(name)
                if current and current.get("started_at") == attempt["started_at"]:
                    current["link_posted"] = True
            change(self.paths, posted)

    def succeeded(self, harness: str) -> None:
        """A successful attempt recovers a logged-out harness at once, also a blocked one; after an advance warning
        the warning is over."""
        if not recover(self.project, harness, "attempt", force=True):
            def clear(record: Dict[str, Any]) -> None:
                entry = _harnesses(record).get(harness)
                if entry is not None:
                    entry["expiring"] = None
            change(self.paths, clear)

    # ------------------------------------------------------------ the card
    def card_step(self) -> None:
        data = load(self.paths)
        harnesses = data.get("harnesses") or {}
        now = time.time()
        logged_out = out(self.paths, data)
        for harness in logged_out:
            entry = harnesses[harness]
            if entry.get("announced") == entry.get("episode"):
                continue
            command = "login" if len(logged_out) == 1 else f"login {harness}"
            text = messages.LOGIN_REFUSED_AGAIN.format(harness=harness) if entry.get("resend_blocked") \
                else messages.LOGIN_OUT.format(harness=harness, host=entry.get("host") or host(), command=command)
            self.post(text, f"login-out-{harness}-{entry.get('episode')}-{entry.get('since')}", mention=True)

            def announced(record: Dict[str, Any], name: str = harness, episode: Any = entry.get("episode")) -> None:
                _harnesses(record)[name]["announced"] = episode
            change(self.paths, announced)
        for harness, entry in harnesses.items():
            if not isinstance(entry, dict) or entry.get("since") or not entry.get("episode") \
                    or entry.get("resumed") == entry.get("episode"):
                continue
            if data.get("login_card") and entry.get("announced") == entry.get("episode"):
                self.post(messages.LOGIN_RESUMED.format(harness=harness),
                          f"login-resumed-{harness}-{entry.get('episode')}")

            def resumed(record: Dict[str, Any], name: str = harness, episode: Any = entry.get("episode")) -> None:
                _harnesses(record)[name]["resumed"] = episode
            change(self.paths, resumed)
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        for harness, entry in harnesses.items():
            warning = expiring_fresh(entry, now) if isinstance(entry, dict) else None
            if entry.get("since") or warning is None or warning.get("notified_day") == today:
                continue
            concerned = [n for n, e in harnesses.items() if isinstance(e, dict) and (expiring_fresh(e, now) or e.get("since"))]
            command = "login" if len(concerned) == 1 else f"login {harness}"
            self.post(messages.LOGIN_EXPIRING.format(harness=harness, host=warning.get("host") or host(),
                                                     left=warning.get("left"), command=command),
                      f"login-expiring-{harness}-{today}", mention=True)

            def notified(record: Dict[str, Any], name: str = harness) -> None:
                warned = _harnesses(record)[name].get("expiring")
                if warned:
                    warned["notified_day"] = today
            change(self.paths, notified)
            self.log("agent_login_expiring", harness=harness, left=warning.get("left"))
        data = load(self.paths)
        if not self.card_needed(data, now):
            if data.get("login_card"):
                self.archive(data)
            return
        if clock.monotonic() < min(self.next_card, self.last_card + self.interval()):
            return
        self.last_card = clock.monotonic()
        self.next_card = self.last_card + self.interval()
        card = self.ensure_card()
        if card is not None:
            self.commands(card)

    def card_needed(self, data: Dict[str, Any], now: float) -> bool:
        return bool(out(self.paths, data)) or bool(data.get("attempts")) \
            or any(expiring_fresh(entry, now) for entry in (data.get("harnesses") or {}).values() if isinstance(entry, dict))

    def ensure_card(self) -> Optional[str]:
        """The open `Login` card of the `kankan` list (the upper one of two), created on top when missing, with
        a current description and no card members (card-members F§2); None when the `kankan` list is unavailable."""
        list_id = self.project.cfg.lists["kankan"]
        data = load(self.paths)
        known = (data.get("login_card") or {}).get("id")
        read = self.project.board.settings_cards(list_id, LIVE)
        if not read.list_available:
            return None
        journal = fastpoll_titles.view(self.project)
        found = sorted((c for c in read.cards if fastpoll_titles.effective_name(c, journal) == messages.LOGIN_TITLE and not c.closed), key=lambda c: c.pos)
        card = next((c for c in found if c.id == known), None) or (found[0] if found else None)
        desc = card_desc(self.project, data)
        if card is None:
            def find_created() -> Optional[Card]:
                fresh = self.project.board.settings_cards(list_id, LIVE)
                current_journal = fastpoll_titles.view(self.project)
                return next((candidate for candidate in fresh.cards
                             if fastpoll_titles.effective_name(candidate, current_journal) == messages.LOGIN_TITLE
                             and not candidate.closed), None)

            created = self.project.trello._write_once(
                lambda: self.project.trello.create_card(list_id, messages.LOGIN_TITLE, desc, pos="top"),
                find_created)
            self.log("login_card_created", card=created.id)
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

    def post(self, text: str, op_id: str, mention: bool = False) -> None:
        """Comment on the `Login` card; ``mention`` for the comments that need someone to sign in (card-members F§3)."""
        card_id = self.ensure_card()
        if card_id is None:
            self.log("login_comment_skipped", reason="no kankan list", op=op_id)
            return
        plain = text
        # a function: a comment already posted does not pay for its mention
        self.project.trello.comment_once(
            card_id, (lambda: notify.with_mention(self.project, card_id, plain)) if mention else plain, op_id)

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

    # ------------------------------------------------------------ commands
    def commands(self, card_id: str) -> None:
        data = load(self.paths)
        cursor = (data.get("login_card") or {}).get("cursor") or ""
        comments, point = self.project.board.new_comments(card_id, cursor, LIVE)  # read once per interval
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
        members = self.project.board.members(max_age(turbo.poll_interval(self.project, "poll_seconds")))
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
        harnesses = data.get("harnesses") or {}
        if kind == "resume":
            for harness in out(self.paths, data):
                if harnesses[harness].get("resend_blocked"):
                    recover(self.project, harness, "resume", force=True)
            return
        if kind == "code":
            self.send_code(value or "", reply)
            return
        concerned = [n for n, e in harnesses.items() if isinstance(e, dict) and (e.get("since") or expiring_fresh(e))]
        chosen = program(value.lower()) if value else (concerned[0] if len(concerned) == 1 else None)
        if chosen is None:
            choices = ", ".join(f"`login {name}`" for name in (concerned or project_harnesses(self.project)))
            self.post(messages.LOGIN_WHICH_HARNESS.format(choices=choices), reply)
            return
        if chosen not in project_harnesses(self.project):
            self.post(messages.LOGIN_NOT_NEEDED.format(harness=chosen, reason=messages.LOGIN_NOT_CONFIGURED), reply)
            return
        if chosen not in concerned:
            self.post(messages.LOGIN_NOT_NEEDED.format(harness=chosen, reason=messages.LOGIN_NOT_OUT), reply)
            return
        adapter = _adapter(self.project, chosen)
        if adapter is None or not adapter.login_command:
            text = ("kankan: " + messages.LOGIN_DESC_TERMINAL_ONLY.format(
                host=host(), login=adapter.login_terminal, harness=chosen)
                if adapter and adapter.login_terminal else messages.LOGIN_NO_COMMAND.format(harness=chosen, host=host()))
            self.post(text, reply)
            return
        self.start_attempt(chosen, adapter)

    def send_code(self, code: str, reply: str) -> None:
        for harness, attempt in (load(self.paths).get("attempts") or {}).items():
            adapter = _adapter(self.project, harness)
            if adapter is None or not adapter.login_code_prompt or attempt.get("code_sent"):
                continue
            screen = self.capture(attempt["session"]) or ""
            if not re.search(adapter.login_code_prompt, screen, re.I):
                continue
            self.tmux.paste(self.tmux.pane_of_session(attempt["session"]), code, "Enter")

            def sent(record: Dict[str, Any], name: str = harness) -> None:
                current = (record.get("attempts") or {}).get(name)
                if current:
                    current["code_sent"] = True
            change(self.paths, sent)
            self.log("login_code_sent", harness=harness)  # never the code itself
            self.post(messages.LOGIN_CODE_SENT.format(harness=harness), reply)
            return
        self.post(messages.LOGIN_NO_ATTEMPT, reply)


def _quote(text: str) -> str:
    return "'" + text.replace("'", "'\\''") + "'"


def _last_line(screen: str) -> str:
    rows = [row.strip() for row in tail(screen, 40).split("\n") if row.strip()]
    return (rows[-1] if rows else "")[:200].replace("`", "'")


# ---------------------------------------------------------------- one coordinator per process and project
_COORDINATORS: Dict[str, Coordinator] = {}


def coordinate(project: Project, is_dispatcher: bool, tmux: Optional[Tmux] = None) -> Coordinator:
    """One pass of the login duties (agents T§8 "Coordinator"), called on every pass of the dispatcher
    (``is_dispatcher``) and of each launcher: a launcher acts only while no dispatcher is alive and when it wins the
    election. The coordinator of this process (kept across calls, with its running checks and probes) is returned."""
    key = str(project.paths.kankan_dir)
    coordinator = _COORDINATORS.get(key)
    if coordinator is None or coordinator.pid != os.getpid():
        coordinator = Coordinator(project, tmux or Tmux(), project.log)
        _COORDINATORS[key] = coordinator
    coordinator.project = project
    if tmux is not None:
        coordinator.tmux = tmux
    coordinator.step(is_dispatcher)
    return coordinator


def card_orphan(project: Project) -> Optional[str]:
    """``doctor``: the open `Login` card when nothing keeps it (no harness out, no warning, no attempt), else None."""
    data = load(project.paths)
    if out(project.paths, data) or data.get("attempts") \
            or any(expiring_fresh(e) for e in (data.get("harnesses") or {}).values() if isinstance(e, dict)):
        return None
    read = project.board.settings_cards(project.cfg.lists["kankan"], LIVE)
    journal = fastpoll_titles.view(project)
    found = [c for c in read.cards if fastpoll_titles.effective_name(c, journal) == messages.LOGIN_TITLE and not c.closed] if read.list_available else []
    return found[0].id if found else None


def status_lines(project: Project) -> Dict[str, Any]:
    """``kankan status``: the logged-out harnesses, the attempts and the warnings."""
    data = load(project.paths)
    logged_out = out(project.paths, data)
    harnesses = data.get("harnesses") or {}
    return {
        "logged_out": {name: harnesses[name].get("since") for name in logged_out},
        "attempts": {name: _hm(float(a.get("expires_at") or 0)) for name, a in (data.get("attempts") or {}).items()},
        "expiring": {name: {"left": w["left"], "seen_at": w.get("seen_at")}
                     for name, e in harnesses.items() if isinstance(e, dict) and (w := expiring_fresh(e))},
    }
