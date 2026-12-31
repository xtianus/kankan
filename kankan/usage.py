"""The usage allowance of the harnesses (harness-usage T§3-§5): reading it from each harness, the cache shared by the
projects of the machine, and the facts the dispatcher's choice uses."""

from __future__ import annotations

import hashlib
import json
import os
import re
import select
import signal
import subprocess
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Iterable, Mapping, Optional

from kankan import clock
from kankan.adapters import (DEVIN_USAGE_ROW, Adapter, adapter_types, installed, parse_resume, program,
                             shipped_sandbox)
from kankan.config_io import atomic_write_json, file_lock
from kankan.errors import KankanError
from kankan.tmux import Tmux

if TYPE_CHECKING:
    from kankan.project import Project


# ---------------------------------------------------------------------- the facts of a cycle (T§5)

@dataclass(frozen=True)
class Allowance:
    """What a harness has left, in percent, and when each window resets (epoch seconds, None when not known)."""
    short_left: float
    short_reset: Optional[float]
    week_left: float
    week_reset: Optional[float]
    short_name: str = field(default="5h", compare=False)  # as the harness calls them: `5h`, `day`, `2h`
    week_name: str = field(default="week", compare=False)

    def used_up(self) -> bool:
        """Nothing is left in one of the windows: the harness's paid types take no new card (F§4)."""
        return self.short_left <= 0 or self.week_left <= 0

    def back_at(self) -> Optional[float]:
        """When every used-up window has reset, None when the reset of one of them is not known."""
        resets = [reset for left, reset in ((self.short_left, self.short_reset), (self.week_left, self.week_reset))
                  if left <= 0]
        known = [reset for reset in resets if reset is not None]
        return max(known) if known and len(known) == len(resets) else None


@dataclass(frozen=True)
class UsageView:
    """The allowances of one dispatch cycle: ``allowances`` holds the known ones only, ``stale`` the harnesses to read
    before a paid type of theirs takes a card."""
    now: float = 0.0
    allowances: Mapping[str, Allowance] = field(default_factory=dict)
    stale: frozenset[str] = frozenset()


def _window(window: Optional[Mapping[str, Any]], now: float) -> tuple[float, Optional[float]]:
    """What is left of a window and its reset: a window not reported, or reset since the reading, is whole (F§2)."""
    if window is None:
        return 100.0, None
    reset = window.get("resets_at")
    if reset is not None and reset <= now:
        return 100.0, None
    return max(0.0, 100.0 - float(window["used"])), reset


def allowance(entry: Mapping[str, Any], now: float) -> Optional[Allowance]:
    """The allowance of a cache entry (``short``, ``week``, ``at``), None when unknown: never read with success, the
    last success older than ``KEEP_SECONDS``, or neither window reported."""
    at = entry.get("at")
    short, week = entry.get("short"), entry.get("week")
    if at is None or now - at > KEEP_SECONDS or (short is None and week is None):
        return None
    return Allowance(*_window(short, now), *_window(week, now),
                     short_name=(short or {}).get("name") or "5h", week_name=(week or {}).get("name") or "week")


# ---------------------------------------------------------------------- cache and scheduling (T§4)

READ_SECONDS = 30.0  # the deadline of a whole reading
FRESH_SECONDS = 120.0  # age of the last attempt beyond which a reading is repeated before handing over a card
BACKGROUND_SECONDS = 900.0  # age of the last attempt beyond which the background reading repeats it
KEEP_SECONDS = 1800.0  # age of the last successful reading beyond which the allowance is unknown


# ---------------------------------------------------------------------- reading (T§3)

LONG_MINUTES = 10080
SHORT_MINUTES = 1440
COMPOSER_SECONDS = 2.0  # how long the typed command may stay in Devin's composer before the submit key is sent again
ROWS_SECONDS = 5.0  # how long Devin's usage heading may show without rows
SCREEN_POLL = 0.25
_CODEX_REQUEST = 3
_CODEX_LINES = [
    json.dumps({"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "kankan", "version": "1"}}}),
    json.dumps({"method": "initialized"}),
    json.dumps({"id": _CODEX_REQUEST, "method": "account/rateLimits/read"}),
]
_CLAUDE_LINES = {"short": ("Current session:", "5h"), "week": ("Current week (all models):", "week")}
_DEVIN_ROWS = {"Daily": ("short", "day"), "Weekly": ("week", "week")}
_DEVIN_REPORT = re.compile(r"(?m)^[ \t]*Usage[ \t]*$((?:\n[ \t]*)*?(?:\n[ \t]*(?:Daily|Weekly)\b[^\n]*)*)")
_DEVIN_RESET = re.compile(r"resets in(?: [0-9]+[wdhms])+")
_DEVIN_COMPOSER = re.compile(r"(?m)^❭[ \t]+/usage[ \t]*$")


class UsageError(Exception):
    """A reading that failed, with a short reason that names nothing of the account."""


class UsageDisabled(UsageError):
    """The harness treated the command as a prompt, which spends tokens: it is not read again by this process."""


def _window_value(name: str, used: object, resets_at: Optional[float]) -> dict[str, Any]:
    if isinstance(used, bool) or not isinstance(used, (int, float)) or used != used:
        raise UsageError("unexpected usage value")
    return {"name": name, "used": min(100.0, max(0.0, float(used))), "resets_at": resets_at}


def _reset(text: Optional[str], now: datetime) -> Optional[float]:
    """The moment of a reset text, None without one; a text that cannot be read fails the reading."""
    if not text:
        return None
    found = parse_resume(text, now)
    if found is None:
        raise UsageError("unexpected reset")
    return found.timestamp()


def parse_claude(answer: str, now: datetime) -> dict[str, Any]:
    """The windows of the JSON answer of ``claude -p /usage``; lines for a single model are ignored."""
    try:
        data = json.loads(answer)
    except ValueError:
        raise UsageError("unexpected answer") from None
    if not isinstance(data, dict):
        raise UsageError("unexpected answer")
    if data.get("local_command") != "usage":
        raise UsageDisabled("the command was taken as a prompt")
    result = data.get("result")
    if data.get("num_turns") != 0 or data.get("is_error") is not False or not isinstance(result, str):
        raise UsageError("unexpected answer")
    windows: dict[str, Any] = {"short": None, "week": None}
    for line in result.splitlines():
        for key, (start, name) in _CLAUDE_LINES.items():
            if not line.startswith(start):
                continue
            used = re.match(r"\s*([0-9]+(?:\.[0-9]+)?)% used\b", line[len(start):])
            if used is None:
                raise UsageError("unexpected text")
            reset = re.search(r"\bresets\b.*$", line)
            windows[key] = _window_value(name, float(used.group(1)), _reset(reset and reset.group(0), now))
    return windows


def parse_codex(answer: str, now: datetime) -> dict[str, Any]:
    """The windows of the answer of ``account/rateLimits/read``, each by its duration."""
    try:
        limits = json.loads(answer)["result"]["rateLimits"]
        windows: dict[str, Any] = {"short": None, "week": None}
        for entry in (limits.get("primary"), limits.get("secondary")):
            if entry is None:
                continue
            minutes, resets = entry["windowDurationMins"], entry.get("resetsAt")
            if minutes <= SHORT_MINUTES:
                key = "short"
                name = "5h" if minutes == 300 else "day" if minutes == SHORT_MINUTES else f"{int(minutes // 60)}h"
            elif minutes >= LONG_MINUTES:
                key, name = "week", "week"
            else:
                continue
            windows[key] = _window_value(name, entry["usedPercent"], None if resets is None else float(resets))
    except (ValueError, TypeError, KeyError, AttributeError):
        raise UsageError("unexpected answer") from None
    return windows


def parse_devin(screen: str, now: datetime) -> dict[str, Any]:
    """The rows below the last ``Usage`` heading of Devin's screen."""
    reports = _DEVIN_REPORT.findall(screen)
    if not reports:
        raise UsageError("unexpected screen")
    windows: dict[str, Any] = {"short": None, "week": None}
    rows = [line for line in reports[-1].split("\n") if line.strip()]
    for line in rows:
        # the shared pattern also serves the limit detection, which searches a whole screen: here the row must be complete
        found = re.fullmatch(DEVIN_USAGE_ROW, line.rstrip())
        if found is None or (found.group(3) and not _DEVIN_RESET.fullmatch(found.group(3))):
            raise UsageError("unexpected screen")
        key, name = _DEVIN_ROWS[found.group(1)]
        windows[key] = _window_value(name, float(found.group(2)), _reset(found.group(3), now))
    return windows


def _end_group(proc: subprocess.Popen[bytes]) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    proc.wait()
    for stream in (proc.stdin, proc.stdout):
        if stream is not None:
            try:
                stream.close()
            except OSError:
                pass


_AGY_WINDOWS = dict.fromkeys(("5h", "5_hour", "5_hours", "5_hour_window", "five_hour", "session"), "short")
_AGY_WINDOWS.update(dict.fromkeys(("weekly", "week"), "week"))

_AGY_RESET = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt][0-9]{2}:[0-9]{2}:[0-9]{2}"
                        r"(?:\.[0-9]+)?(?:[Zz]|[+-][0-9]{2}:[0-9]{2})")
_AGY_FRACTION = re.compile(r"\.([0-9]+)")
_AGY_GROUP_ID = re.compile(r"(gemini|3p)[ _-]")
_AGY_GROUP_WORDS = {"gemini": re.compile(r"\bgemini\b"), "3p": re.compile(r"\b(?:claude|gpt)\b")}


def _agy_window(bucket: Mapping[str, Any]) -> Optional[str]:
    for field in ("window", "id", "name"):
        value = bucket.get(field)
        if isinstance(value, str):
            normalized = re.sub(r"[ -]+", "_", value.strip().lower())
            window = _AGY_WINDOWS.get(normalized)
            if window is None and field == "id" and normalized.startswith(("gemini_", "3p_")):
                window = _AGY_WINDOWS.get(normalized.split("_", 1)[1])
            if window is not None:
                return window
    return None


def _agy_reset(value: object) -> Optional[float]:
    if value is None or value == "":
        return None
    if not isinstance(value, str) or not _AGY_RESET.fullmatch(value):
        raise UsageError("unexpected reset")
    iso = value[:-1] + "+00:00" if value.endswith(("Z", "z")) else value
    iso = _AGY_FRACTION.sub(lambda m: "." + m[1][:6].ljust(6, "0"), iso, count=1)
    try:
        return datetime.fromisoformat(iso).timestamp()
    except (ValueError, OSError, OverflowError):
        raise UsageError("unexpected reset") from None


def parse_agy(answer: str, now: datetime) -> dict[str, Any]:
    """The most restrictive reported allowance for each Antigravity window."""
    try:
        payload = json.loads(answer)
        if payload["status"] != "SUCCESS":
            raise ValueError
        groups = payload["command"]["data"]["groups"]
    except (ValueError, KeyError, TypeError):
        raise UsageError("unexpected answer") from None
    if not isinstance(groups, list):
        raise UsageError("unexpected usage groups")
    windows: dict[str, Any] = {"short": None, "week": None}
    quotas: dict[str, dict[str, Any]] = {key: {"short": None, "week": None} for key in ("gemini", "3p")}
    for group in groups:
        if not isinstance(group, dict) or not isinstance(group.get("buckets"), list):
            raise UsageError("unexpected usage group")
        prefixes = {found[1] for bucket in group["buckets"]
                    if isinstance(bucket, dict) and isinstance(bucket.get("id"), str)
                    and (found := _AGY_GROUP_ID.match(bucket["id"].strip().lower()))}
        group_name = group.get("name")
        group_name = group_name.lower() if isinstance(group_name, str) else ""
        named = {key for key, words in _AGY_GROUP_WORDS.items() if words.search(group_name)}
        targets = prefixes or named or {"gemini", "3p"}
        for bucket in group["buckets"]:
            if not isinstance(bucket, dict):
                raise UsageError("unexpected usage bucket")
            name = _agy_window(bucket)
            if name is None:
                continue
            remaining = bucket.get("remaining_fraction")
            if isinstance(remaining, bool) or not isinstance(remaining, (int, float)) or not 0 <= remaining <= 1:
                raise UsageError("unexpected usage value")
            reset = _agy_reset(bucket.get("reset_time"))
            used = (1 - remaining) * 100
            for destination in [windows, *(quotas[target] for target in targets)]:
                current = destination[name]
                previous = current["resets_at"] if current is not None else None
                if current is None or used > current["used"] or (
                        used == current["used"] and reset is not None and (previous is None or reset > previous)):
                    destination[name] = _window_value("5h" if name == "short" else "week", used, reset)
    if all(value is None for value in windows.values()):
        raise UsageError("no recognized usage window")
    return {**windows, "groups": quotas}


def _converse(argv: list[str], lines: list[str], accept: Callable[[str], bool], env: Mapping[str, str], cwd: str,
              deadline: float) -> str:
    """Start ``argv`` in its own session, write ``lines``, keep the input open (none without lines, so that the program
    does not wait for it) and return the first output line ``accept`` recognizes. The process group is always ended."""
    try:
        proc = subprocess.Popen(argv, stdin=subprocess.PIPE if lines else subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, env=dict(env), cwd=cwd, start_new_session=True)
    except OSError:
        raise UsageError("cannot run the program") from None
    try:
        assert proc.stdout is not None
        if proc.stdin is not None:
            try:
                proc.stdin.write("".join(line + "\n" for line in lines).encode())
                proc.stdin.flush()
            except OSError:
                pass  # it may have answered and closed its input already
        buffer = b""
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise UsageError("timed out")
            if not select.select([proc.stdout], [], [], left)[0]:
                continue
            chunk = os.read(proc.stdout.fileno(), 65536)
            buffer += chunk
            *complete, buffer = buffer.split(b"\n")
            if not chunk and buffer:
                complete, buffer = [*complete, buffer], b""
            for raw in complete:
                line = raw.decode("utf-8", "replace")
                if accept(line):
                    return line
            if not chunk:
                raise UsageError("no answer")
    finally:
        _end_group(proc)


def _json_object(line: str) -> Optional[dict[str, Any]]:
    try:
        data = json.loads(line)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _devin_socket(adapter: Adapter) -> str:
    """One socket per cache directory and key, like the lock of a reading: a reading ends the server it finds there."""
    return "kankan-usage-" + hashlib.sha256(f"{_directory()}\n{cache_key(adapter)}".encode()).hexdigest()[:12]


def _read_devin_screen(adapter: Adapter, env: Mapping[str, str], cwd: str, deadline: float) -> str:
    """Run Devin on a tmux server of its own, type ``/usage`` and return the screen with its report."""
    from kankan.modelcheck import XDG_ROOTS
    config = Path(cwd) / "tmux.conf"
    config.write_text("")
    tmux = Tmux(_devin_socket(adapter), config=str(config))
    unset = [arg for key in (*XDG_ROOTS, "GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR") for arg in ("-u", key)]
    home = adapter.model_check_home.get("env")
    assigned = [f"{home}={env[home]}"] if home else []
    argv = ["timeout", "-k", "5", "60", "env", *unset, *assigned, *adapter.usage["command"]]
    try:
        tmux.run(["kill-server"], check=False)
        tmux.new_session("usage", cwd, argv, width=160, height=45)
        pane = tmux.pane_of_session("usage")

        def screen() -> str:
            if time.monotonic() >= deadline:
                raise UsageError("timed out")
            time.sleep(SCREEN_POLL)
            proc = tmux.run(["capture-pane", "-p", "-t", pane], check=False)
            if proc.returncode != 0:
                raise UsageError("the program ended")
            return proc.stdout

        while True:
            text = screen()
            if any(re.search(pattern, text, re.I | re.M) for pattern in adapter.ready) and "Starting session" not in text:
                break
        tmux.paste(pane, "/usage", adapter.submit_key, adapter.submit_delay_seconds)
        submitted, resent = time.monotonic(), False
        heading: Optional[float] = None
        previous = ""
        while True:
            text = screen()
            reports = _DEVIN_REPORT.findall(text)
            if reports:
                heading = heading or time.monotonic()
                rows = reports[-1].strip()
                if (rows and rows == previous) or (not rows and time.monotonic() - heading >= ROWS_SECONDS):
                    return text
                previous = rows
            elif not resent and time.monotonic() - submitted >= COMPOSER_SECONDS and _DEVIN_COMPOSER.search(text):
                tmux.send_keys(pane, [adapter.submit_key])
                resent = True
    except (KankanError, OSError):
        raise UsageError("cannot drive the program") from None
    finally:
        try:
            tmux.run(["kill-server"], check=False)
        except OSError:
            pass


def read(adapter: Adapter) -> dict[str, Any]:
    """The two windows of ``adapter``'s harness, each ``{"name", "used", "resets_at"}`` or None, read in an empty
    directory and, where the adapter has one, a private home. ``UsageError`` otherwise. The output is never logged."""
    from kankan.modelcheck import check_sandbox
    if not adapter.usage:
        raise UsageError("not supported")
    protocol, command = adapter.usage["protocol"], adapter.usage["command"]
    deadline = time.monotonic() + READ_SECONDS
    try:
        sandbox = check_sandbox(adapter.model_check_home)
    except OSError:
        raise UsageError("cannot prepare a private directory") from None
    try:
        work = sandbox.work.name
        if protocol == "claude-usage":
            answer = _converse(command, [], lambda line: _json_object(line) is not None, sandbox.env, work, deadline)
            return parse_claude(answer, clock.now())
        if protocol == "codex-app-server":
            answer = _converse(command, _CODEX_LINES,
                               lambda line: (_json_object(line) or {}).get("id") == _CODEX_REQUEST,
                               sandbox.env, work, deadline)
            return parse_codex(answer, clock.now())
        if protocol == "agy-json":
            try:
                result = subprocess.run(command, cwd=work, env=sandbox.env, stdin=subprocess.DEVNULL,
                                        capture_output=True, text=True, timeout=max(0.0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                raise UsageError("the program timed out") from None
            except (OSError, UnicodeError):
                raise UsageError("cannot read the program output") from None
            if result.returncode:
                raise UsageError("the program failed")
            return parse_agy(result.stdout, clock.now())
        screen = _read_devin_screen(adapter, sandbox.env, work, deadline)
        return parse_devin(screen, clock.now())
    finally:
        sandbox.cleanup()


# ---------------------------------------------------------------------- the cache

NOT_READ = "not read yet"
FAILED = "reading failed"
NOT_REPORTED = "not reported by the harness"
NOT_SUPPORTED = "not supported"


@dataclass
class _Step:
    """The readings the dispatch step of one project asked for (harness → cache key), and the harnesses whose reading
    of the step before has ended."""
    requested: dict[str, str] = field(default_factory=dict)
    ended: frozenset[str] = frozenset()


_RUNNING: dict[str, threading.Thread] = {}  # cache key -> the reading of this process
_DISABLED: set[str] = set()  # cache keys this process does not read again
_STEPS: dict[str, _Step] = {}  # project -> its current dispatch step


def _directory() -> Path:
    from kankan import boardsettings
    return boardsettings.checks_dir()


def _now() -> float:
    return clock.now().timestamp()


def _skipped() -> bool:
    return os.environ.get("KANKAN_SKIP_PREFLIGHT") == "1"


def cache_key(adapter: Adapter) -> str:
    """The harness's program, its ``usage`` object and the value of its home variable: harnesses of one program share
    an entry and a reading (agy-quota-groups T§5). The ``env``, ``files`` and ``from`` of the reading's private home
    count too when a configuration changes them from the shipped ones, so the other keys stay those of earlier
    versions."""
    variable = adapter.model_check_home.get("env")
    data: list[object] = [program(adapter.type), adapter.usage, os.environ.get(variable) if variable else None]
    sandbox = variable, tuple(adapter.model_check_home.get("files", [])), adapter.model_check_home.get("from")
    if sandbox != shipped_sandbox(adapter.type):
        data.append(sandbox)
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def _load() -> dict[str, Any]:
    """The cache; anything unreadable is empty."""
    try:
        data = json.loads((_directory() / "usage.json").read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _number(value: Any) -> Optional[float]:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _entry(data: Mapping[str, Any], key: str) -> dict[str, Any]:
    """The entry of ``key``, its unusable values left out."""
    raw = data.get(key)
    if not isinstance(raw, dict):
        return {}
    entry: dict[str, Any] = {name: _number(raw.get(name)) for name in ("at", "tried_at")}
    entry["error"] = raw.get("error")

    def windows(source: Mapping[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for name in ("short", "week"):
            window = source.get(name)
            used = _number(window.get("used")) if isinstance(window, dict) else None
            result[name] = None if used is None or not isinstance(window, dict) else {
                "name": str(window.get("name", "")), "used": used, "resets_at": _number(window.get("resets_at"))}
        return result

    entry.update(windows(raw))
    if "groups" in raw:
        groups = raw["groups"]
        entry["groups"] = {name: windows(group) for name, group in groups.items() if isinstance(group, dict)} \
            if isinstance(groups, dict) else {}
    return entry


def entry_of(data: Mapping[str, Any], adapter: Adapter) -> dict[str, Any]:
    """The cache entry of ``adapter`` with the windows of its own quota (agy-quota-groups T§5); one written before the
    quotas were told apart gives its merged windows to every harness of the program."""
    entry = _entry(data, cache_key(adapter))
    if adapter.quota_group and "groups" in entry:
        group = entry["groups"].get(adapter.quota_group, {})
        entry.update({name: group.get(name) for name in ("short", "week")})
    return entry


def _store(key: str, change: Mapping[str, Any]) -> None:
    with file_lock(_directory() / "usage.lock", what="usage cache lock"):
        data = _load()
        entry = _entry(data, key)
        if "at" in change and "groups" not in change:
            entry.pop("groups", None)
        data[key] = {**entry, **change}
        atomic_write_json(_directory() / "usage.json", data)


# ---------------------------------------------------------------------- scheduling

def _alive(key: str) -> bool:
    thread = _RUNNING.get(key)
    return thread is not None and thread.is_alive()


def _reading(project: Project, adapter: Adapter, key: str, requested: float) -> None:
    """One reading in its thread: under the key's lock, unless another process has tried since it was asked for.
    Never raises."""
    harness = adapter.type
    try:
        with file_lock(_directory() / "usage-locks" / f"{key}.lock", timeout=READ_SECONDS, what="usage reading lock"):
            tried = _entry(_load(), key).get("tried_at")
            if tried is not None and tried > requested:
                return
            started = time.monotonic()
            try:
                windows = read(adapter)
            except UsageError as err:
                if isinstance(err, UsageDisabled):
                    _DISABLED.add(key)
                    project.log("usage_disabled", harness=harness)
                project.log("usage_failed", harness=harness, reason=str(err))
                _store(key, {"tried_at": _now(), "error": str(err)})
                return
            now = _now()
            _store(key, {**windows, "at": now, "tried_at": now, "error": None})
            project.log("usage_read", harness=harness, short=windows.get("short"), week=windows.get("week"),
                        duration=round(time.monotonic() - started, 2))
    except Exception as err:  # noqa: BLE001 - a reading never stops the work
        try:
            project.log("usage_failed", harness=harness, reason=type(err).__name__)
        except Exception:  # noqa: BLE001 - nothing more can be said
            pass


def _adapters(project: Project) -> dict[str, Adapter]:
    from kankan import boardsettings
    return boardsettings.adapters_for(project)


def _logged_out(project: Project) -> set[str]:
    from kankan import login
    return login.harnesses_out(project.paths)


def _serving(project: Project) -> set[str]:
    from kankan import boardsettings
    from kankan.instances import PHASES
    return {harness for phase in PHASES for harness in boardsettings.serving(project, phase)}


def _start(project: Project, adapter: Adapter) -> str:
    """Start a reading of ``adapter``'s harness unless this process has one running. Returns its cache key."""
    key = cache_key(adapter)
    if not _alive(key):
        thread = threading.Thread(target=_reading, args=(project, adapter, key, _now()),
                                  name=f"usage-{adapter.type}", daemon=True)
        _RUNNING[key] = thread
        thread.start()
    return key


def _step(project: Project) -> _Step:
    return _STEPS.setdefault(str(project.paths.kankan_dir), _Step())


def refresh(project: Project, harnesses: Iterable[str]) -> None:
    """Read ``harnesses`` in background threads for the current dispatch step. Never raises."""
    if _skipped():
        return
    try:
        adapters = _adapters(project)
        logged_out = _logged_out(project)
        step = _step(project)
        started: dict[str, str] = {}
        for harness in sorted(set(harnesses)):
            adapter = adapters.get(harness)
            if adapter is not None and adapter.usage and harness not in logged_out \
                    and cache_key(adapter) not in _DISABLED:
                key = cache_key(adapter)
                if key not in started:
                    started[key] = _start(project, adapter)
                step.requested[harness] = started[key]
    except Exception as err:  # noqa: BLE001 - a reading never stops the work
        project.log("usage_failed", reason=type(err).__name__)


def _due(entry: Mapping[str, Any], now: float) -> bool:
    tried = entry.get("tried_at")
    if tried is None or now - tried > BACKGROUND_SECONDS:
        return True
    resets = [entry[name].get("resets_at") for name in ("short", "week") if entry.get(name)]
    return any(reset is not None and tried < reset <= now for reset in resets)


def refresh_due(project: Project) -> None:
    """The background reading (T§4) of every known harness that is installed and logged in, also one that serves no
    phase: the `Global Commands` card shows its resets (global-pause T§6)."""
    if _skipped():
        return
    adapters = _adapters(project)
    logged_out, data, now = _logged_out(project), _load(), _now()
    started: set[str] = set()
    for harness in sorted(set(adapters) - logged_out):
        adapter = adapters[harness]
        if not adapter.usage or not installed(adapter):
            continue
        key = cache_key(adapter)
        if key not in _DISABLED and key not in started and _due(entry_of(data, adapter), now):
            _start(project, adapter)
            started.add(key)


def begin_step(project: Project) -> None:
    """A dispatch step begins, before ``view``: the readings the step before asked for that have ended make their
    harness not stale for this step."""
    step = _step(project)
    step.ended = frozenset(key for key in step.requested.values() if not _alive(key))
    step.requested = {}


def requested(project: Project) -> bool:
    """Whether the current dispatch step asked for a reading."""
    return bool(_step(project).requested)


def pending(project: Project) -> bool:
    """Whether a reading the current dispatch step asked for still runs."""
    return any(_alive(key) for key in _step(project).requested.values())


def view(project: Project) -> UsageView:
    """The facts of a cycle (T§5): the known allowances and the stale harnesses."""
    now = _now()
    adapters = _adapters(project)
    data, logged_out, ended = _load(), _logged_out(project), _step(project).ended
    allowances: dict[str, Allowance] = {}
    stale: set[str] = set()
    for harness, adapter in adapters.items():
        if not adapter.usage:
            continue
        key = cache_key(adapter)
        entry = entry_of(data, adapter)
        known = allowance(entry, now)
        if known is not None:
            allowances[harness] = known
        tried = entry.get("tried_at")
        if _skipped() or harness in logged_out or key in ended or key in _DISABLED \
                or (known is not None and known.used_up()):
            continue
        if tried is None or now - tried > FRESH_SECONDS:
            stale.add(harness)
    return UsageView(now, allowances, frozenset(stale))


def resets(project: Project) -> dict[str, dict[str, tuple[str, float, float]]]:
    """Global-pause T§2, from the cache only: harness -> window (``short``, ``week``) -> its name, when it resets
    (rounded to the minute) and what is left of it in percent; only the windows whose reset is known and ahead."""
    from kankan.globalcommands import rounded
    data, now = _load(), _now()
    result: dict[str, dict[str, tuple[str, float, float]]] = {}
    for harness, adapter in _adapters(project).items():
        entry = entry_of(data, adapter) if adapter.usage else {}
        if allowance(entry, now) is None:
            continue
        for key in ("short", "week"):
            window = entry.get(key)
            left, reset = _window(window, now)
            if window is not None and reset is not None and rounded(reset) > now:
                result.setdefault(harness, {})[key] = (window["name"], rounded(reset), left)
    return result


def _iso(value: Optional[float]) -> Optional[str]:
    return None if value is None else clock.iso(datetime.fromtimestamp(value, timezone.utc))


def _status_window(window: Optional[Mapping[str, Any]], now: float) -> Optional[dict[str, Any]]:
    if window is None:
        return None
    left, reset = _window(window, now)
    return {"name": window["name"], "left": left, "resets_at": _iso(reset)}


def status_entries(project: Project) -> list[dict[str, Any]]:
    """``kankan status`` (T§8), from the cache only: one entry per harness that serves a phase, in harness order."""
    adapters = _adapters(project)
    data, now, serving = _load(), _now(), _serving(project)
    entries = []
    for harness in adapter_types(project.main_checkout, installed_only=False):
        if harness not in serving:
            continue
        adapter = adapters.get(harness)
        supported = adapter is not None and bool(adapter.usage)
        entry = entry_of(data, adapter) if adapter is not None and supported else {}
        failed = entry.get("error") is not None
        known = allowance(entry, now)
        reason: Optional[str] = None
        if not supported:
            reason = NOT_SUPPORTED
        elif known is None:
            at = entry.get("at")
            if failed:
                reason = FAILED
            elif at is not None and now - at <= KEEP_SECONDS:
                reason = NOT_REPORTED
            else:
                reason = NOT_READ
        entries.append({
            "harness": harness,
            "short": _status_window(entry.get("short"), now) if known is not None else None,
            "week": _status_window(entry.get("week"), now) if known is not None else None,
            "read_at": _iso(entry.get("at")), "failed": failed, "reason": reason})
    return entries
