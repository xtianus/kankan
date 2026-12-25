"""The suite warden (suite warden T§4–§6): the project's private tickets for full test runs, their runner, logs and
history, the ways tickets end, and the functions behind ``kankan suite``. A ticket of kind ``release`` (release T§4.3)
belongs to a process of the user instead of an instance: its ``owner``.

A ticket lives in ``<gcd>/kankan/suite/tickets/<id>/`` (``ticket.json``, ``output.log``, ``runner.log``). Its runner
(``kankan suite-run <ticket dir>``, detached) waits for its turn in the turn folder (``suiteturns``), runs the suite and
records the outcome: there is no daemon. Every write of ``ticket.json`` holds the ticket's own lock, and a final state
never changes. The settings are read once, when a ticket is submitted: the runner uses the copies in the record.
"""

from __future__ import annotations

import contextlib
import hashlib
import math
import os
import secrets
import shutil
import signal
import statistics
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Iterator, Mapping, Optional, Sequence

from kankan import auditlog, build, clock, gitutil, messages, procutil, suiteturns
from kankan.config_io import atomic_write_json, file_lock, read_json
from kankan.errors import KankanError, Status

if TYPE_CHECKING:
    from kankan.agentcmds import AgentContext
    from kankan.config import Paths
    from kankan.project import Project
    from kankan.tune import Settings

OPEN = ("starting", "waiting", "running", "stopping")
FINAL = ("passed", "failed", "timeout", "not_run", "stopped", "cancelled", "crashed")
DIR_VAR = "KANKAN_SUITE_DIR"  # marks every process of a run; nothing reads it to decide what to do

LOCK_TIMEOUT = 30.0
START_HANDSHAKE_SECONDS = 10.0
START_LOST_SECONDS = 30.0  # a `starting` record without a runner is a `submit` that died
FIRST_ESTIMATE_SECONDS = 15.0
WAIT_POLL_SECONDS = 1.0
RUN_POLL_SECONDS = 0.2
OWNER_CHECK_SECONDS = 10.0
OWNER_DEAD_SECONDS = 60.0
FOLDER_LOST_SECONDS = 60.0
ESTIMATE_SECONDS = 10.0
KILL_GRACE = 5.0
DRAIN_ROUNDS = 3
END_SECONDS = 15.0
WAIT_MAX = 24 * 3600
REUSE_SECONDS = 24 * 3600
KEEP_LOGS = 20
KEEP_DURATIONS = 10
KEEP_PASSES = 20
CHANGED_FILES_MAX = 200


# ---------------------------------------------------------------------- paths, records and locks (T§4)

def root(paths: Paths) -> Path:
    return paths.kankan_dir / "suite"


def tickets_dir(paths: Paths) -> Path:
    return root(paths) / "tickets"


def ticket_dir(paths: Paths, ticket: str) -> Path:
    return tickets_dir(paths) / ticket


def read_ticket(directory: Path) -> Optional[dict[str, Any]]:
    try:
        data = read_json(directory / "ticket.json", None)
    except (ValueError, OSError):
        return None
    return data if isinstance(data, dict) else None


def change_ticket(directory: Path, change: Callable[[dict[str, Any]], bool]) -> Optional[dict[str, Any]]:
    """Read, change and write ``ticket.json`` under the ticket's lock; ``change`` returns whether to write. The state
    of a final record never changes: what else ``change`` did is kept (``wait``, ``notified``, ``board``). Returns the
    record as it is afterwards; None for a ticket that is gone, whose directory is not created again."""
    if not (directory / "ticket.json").is_file():
        return None
    with file_lock(directory / ".lock", LOCK_TIMEOUT, what="suite ticket lock"):
        record = read_ticket(directory)
        if record is None:
            return None
        state = record.get("state")
        if change(record):
            if state in FINAL:
                record["state"] = state
            atomic_write_json(directory / "ticket.json", record)
        return record


def tickets(paths: Paths) -> list[tuple[Path, dict[str, Any]]]:
    """Every ticket of the project, oldest first."""
    try:
        folders = list(tickets_dir(paths).iterdir())
    except (FileNotFoundError, NotADirectoryError):
        return []
    found = [(folder, record) for folder in folders if (record := read_ticket(folder)) is not None]
    return sorted(found, key=lambda item: (float(item[1].get("submitted_at") or 0), item[0].name))


def is_open(record: Mapping[str, Any]) -> bool:
    return record.get("state") in OPEN


def latest(paths: Paths, instance: str, task_id: str) -> Optional[tuple[Path, dict[str, Any]]]:
    """The newest ticket of a task, settled when it is open."""
    found = [item for item in tickets(paths) if item[1].get("instance") == instance
             and item[1].get("task_id") == task_id]
    if not found:
        return None
    directory, record = found[-1]
    return directory, settle(directory) or record


def enabled(project: Project) -> bool:
    """The only test of the setting ``suite_warden`` (T§2)."""
    return bool(project.settings.get("suite_warden"))


def _finish(record: dict[str, Any], state: str, **fields: Any) -> bool:
    """For ``change_ticket``: the final state, unless the ticket already has one."""
    if not is_open(record):
        return False
    record.update(state=state, ended_at=time.time(), **fields)
    return True


# ---------------------------------------------------------------------- the tested state (T§4)

def worktree_state(worktree: Path) -> tuple[str, str]:
    """``(HEAD, tree)`` of the worktree as it is, uncommitted and untracked files included and ignored ones left out:
    the tree is written from a copy of the index, which itself is not touched."""
    head = gitutil.out(worktree, ["rev-parse", "HEAD"])
    index = Path(gitutil.out(worktree, ["rev-parse", "--path-format=absolute", "--git-path", "index"]))
    with tempfile.TemporaryDirectory(prefix="kankan-suite-") as folder:
        copy = Path(folder) / "index"
        if index.exists():
            shutil.copyfile(index, copy)
        env = {**os.environ, "GIT_INDEX_FILE": str(copy)}
        gitutil.run(worktree, ["add", "-A"], env=env)
        return head, gitutil.out(worktree, ["write-tree"], env=env)


def is_clean(worktree: Path, head: str, tree: str) -> bool:
    return gitutil.rev(worktree, f"{head}^{{tree}}") == tree


def _changed_files(record: Mapping[str, Any]) -> list[str]:
    """What differs from the state the ticket was given for; a failure to tell counts as a change (T§4)."""
    worktree = Path(str(record["worktree"]))
    try:
        head, tree = worktree_state(worktree)
        if (head, tree) == (record["head"], record["tree"]):
            return []
        names = gitutil.run(worktree, ["diff", "--name-only", "-z", str(record["tree"]), tree]).stdout.split("\0")
    except (KankanError, OSError, UnicodeDecodeError) as err:
        return [messages.SUITE_STATE_UNKNOWN.format(error=str(err)[:200])]
    return ((["HEAD"] if head != record["head"] else []) + [name for name in names if name])[:CHANGED_FILES_MAX]


# ---------------------------------------------------------------------- history and reuse (T§4)

def _history_key(command: str) -> str:
    return hashlib.sha256(command.encode("utf-8", "surrogateescape")).hexdigest()


def _history(paths: Paths, command: str) -> dict[str, Any]:
    try:
        data = read_json(root(paths) / "history.json", {})
    except (ValueError, OSError):
        data = {}
    entry = data.get(_history_key(command)) if isinstance(data, dict) else None
    return entry if isinstance(entry, dict) else {}


def _add_history(paths: Paths, record: Mapping[str, Any], seconds: float, passed_clean: bool) -> None:
    path = root(paths) / "history.json"
    with file_lock(root(paths) / "history.lock", LOCK_TIMEOUT, what="suite history lock"):
        try:
            data = read_json(path, {})
        except ValueError:
            data = {}
        data = data if isinstance(data, dict) else {}
        key = _history_key(str(record["command"]))
        entry = data.get(key)
        entry = entry if isinstance(entry, dict) else {}
        entry["durations"] = [*(entry.get("durations") or []), round(seconds, 1)][-KEEP_DURATIONS:]
        if passed_clean:
            entry["passes"] = [*(entry.get("passes") or []), {"commit": record["head"], "ticket": record["id"],
                                                              "ended_at": time.time()}][-KEEP_PASSES:]
        data[key] = entry
        atomic_write_json(path, data)


def expected_seconds(paths: Paths, command: str) -> Optional[int]:
    """The median of the latest complete runs of ``command`` (F§4); None without any."""
    durations = [float(value) for value in _history(paths, command).get("durations") or []
                 if isinstance(value, (int, float))]
    return max(1, round(statistics.median(durations))) if durations else None


def _earlier_pass(paths: Paths, command: str, worktree: Path, head: str, tree: str) -> Optional[dict[str, Any]]:
    """F§3: the record of a run of the last 24 hours that passed ``command`` at this commit, when nothing is
    uncommitted and its log still exists."""
    if not is_clean(worktree, head, tree):
        return None
    for entry in reversed(_history(paths, command).get("passes") or []):
        if entry.get("commit") != head or time.time() - float(entry.get("ended_at") or 0) >= REUSE_SECONDS:
            continue
        directory = ticket_dir(paths, str(entry.get("ticket")))
        record = read_ticket(directory)
        if record is not None and record.get("state") == "passed" and record.get("head") == head \
                and record.get("command") == command and (directory / "output.log").is_file():
            return record
    return None


def _retain(paths: Paths) -> None:
    """The finished tickets that go (T§4): the newest ``KEEP_LOGS`` with a log stay; another one goes once the agent
    and the card know how it ended, or a day after its end."""
    kept = 0
    for directory, record in reversed(tickets(paths)):
        if is_open(record):
            continue
        if (directory / "output.log").is_file() and kept < KEEP_LOGS:
            kept += 1
            continue
        board = record.get("board") or {}
        told = bool(record.get("notified")) and (not board or bool(board.get("settled")))
        if told or time.time() - float(record.get("ended_at") or 0) > 24 * 3600:
            shutil.rmtree(directory, ignore_errors=True)


# ---------------------------------------------------------------------- processes and endings (T§5)

def _marker(directory: Path) -> str:
    return f"{DIR_VAR}={directory}"


def _members(directory: Path, record: Mapping[str, Any], exclude: Sequence[int] = ()) -> list[int]:
    """What is left of a run: the runner's session, the suite's, and the processes that carry the ticket's marker."""
    found = set(procutil.detached_members(record.get("runner"), _marker(directory)))
    found.update(procutil.detached_session(record.get("suite")))
    return sorted(found - set(exclude))


def _runner_alive(record: Mapping[str, Any]) -> bool:
    runner = record.get("runner")
    return isinstance(runner, Mapping) and runner.get("boot_id") == procutil.boot_id() \
        and procutil.alive(runner.get("pid"), runner.get("start"))


def settle(directory: Path) -> Optional[dict[str, Any]]:
    """The ticket's record, marked ``crashed`` when it is open and its runner is gone; the processes the runner left
    are then ended (F§8)."""
    record = read_ticket(directory)
    if record is None or not is_open(record):
        return record
    if record.get("runner") is None:
        if time.time() - float(record.get("submitted_at") or 0) < START_LOST_SECONDS:
            return record
    elif _runner_alive(record):
        return record
    # the runner records its result before it exits: a final record read under the lock is that result
    final = change_ticket(directory, lambda r: (r.get("runner") is None or not _runner_alive(r))
                          and _finish(r, "crashed", reason=messages.SUITE_CRASHED))
    if final is not None and final.get("state") == "crashed":
        procutil.drain(lambda: _members(directory, record), DRAIN_ROUNDS, KILL_GRACE)
    return final


def settle_all(paths: Paths) -> list[tuple[Path, dict[str, Any]]]:
    """Every ticket of the project, the open ones settled."""
    return [(directory, (settle(directory) if is_open(record) else record) or record)
            for directory, record in tickets(paths)]


def request_stop(directory: Path, by: str, reason: str) -> Optional[dict[str, Any]]:
    """Ask the runner to end the ticket; ``by`` is ``user``, ``agent`` or ``kankan``. The first request counts."""
    def ask(record: dict[str, Any]) -> bool:
        if not is_open(record) or record.get("stop"):
            return False
        record["stop"] = {"by": by, "reason": reason, "at": time.time()}
        return True
    return change_ticket(directory, ask)


def _stop_state(stop: Mapping[str, Any]) -> str:
    return "stopped" if stop.get("by") == "user" else "cancelled"


def end_ticket(directory: Path, by: str, reason: str, seconds: float = END_SECONDS) -> Optional[dict[str, Any]]:
    """Ask for the end of a ticket, wait for its runner, then end what is left of it and mark the record."""
    record = request_stop(directory, by, reason)
    return _await_end(directory, record, time.monotonic() + seconds)


def _await_end(directory: Path, record: Optional[dict[str, Any]], deadline: float) -> Optional[dict[str, Any]]:
    if record is None:
        return None
    while is_open(record) and time.monotonic() < deadline and (record.get("runner") is None or _runner_alive(record)):
        time.sleep(0.05)
        record = read_ticket(directory) or record
    if not is_open(record):
        return record
    # the state first, so that a runner killed below, or one still in its handshake, finds the ticket ended
    stop = record.get("stop") or {}
    final = change_ticket(directory, lambda r: _finish(r, _stop_state(stop), reason=stop.get("reason")))
    procutil.drain(lambda: _members(directory, final or record or {}), DRAIN_ROUNDS, KILL_GRACE)
    return final


def end_tickets(paths: Paths, instance: Optional[str], reason: str, task_id: Optional[str] = None,
                releases: bool = False) -> list[str]:
    """End every open ticket of an instance (of one task, or all; of every instance with None), waiting ``END_SECONDS``
    in all for their runners. Called wherever the instance's partners are ended (T§5). A release's ticket belongs to no
    instance: only ``releases`` with every instance includes it (``kankan destroy``). Returns the tickets ended."""
    every = releases and instance is None and task_id is None
    asked = []
    for directory, record in tickets(paths):
        if record.get("kind") == "release" and not every:
            continue
        if is_open(record) and instance in (None, record.get("instance")) and task_id in (None, record.get("task_id")):
            asked.append((directory, request_stop(directory, "kankan", reason)))
    deadline = time.monotonic() + END_SECONDS
    ended = []
    for directory, asked_record in asked:
        if _await_end(directory, asked_record, deadline) is not None:
            ended.append(directory.name)
    return ended


def end_orphans(paths: Paths, existing: Sequence[str], reason: str) -> list[str]:
    """``reconcile --fix``: the open tickets of instances that no longer exist are ended. Returns those instances."""
    gone = sorted({str(record.get("instance")) for _, record in tickets(paths)
                   if is_open(record) and record.get("kind") != "release" and record.get("instance") not in existing})
    for instance in gone:
        end_tickets(paths, instance, reason)
    return gone


# ---------------------------------------------------------------------- what a command says of a ticket (T§6)

def times(record: Mapping[str, Any]) -> dict[str, Any]:
    """The runner's last estimate, brought to now: ``position``, ``wait_seconds``, ``end_seconds`` (each None without
    an estimate), ``assumed`` and ``overdue``."""
    estimate = record.get("estimate")
    if not isinstance(estimate, Mapping) or not is_open(record):
        return {"position": None, "wait_seconds": None, "end_seconds": None, "assumed": False, "overdue": False}
    age = max(0.0, time.time() - float(estimate.get("at") or 0))
    return {"position": estimate.get("position"),
            "wait_seconds": max(0, round(float(estimate.get("wait_seconds") or 0) - age)),
            "end_seconds": max(0, round(float(estimate.get("end_seconds") or 0) - age)),
            "assumed": bool(estimate.get("assumed")), "overdue": bool(estimate.get("overdue"))}


def suggested_timeout(record: Mapping[str, Any]) -> int:
    """F§3: one and a half times the time until the run ends; without an estimate yet, the ticket's own duration."""
    end = times(record)["end_seconds"]
    return suiteturns.suggested(end if end is not None else record.get("expected") or suiteturns.ASSUMED_SECONDS)


def describe(directory: Path, record: Mapping[str, Any]) -> dict[str, Any]:
    """The fields of ``submit``, ``wait`` and ``status`` (T§6)."""
    found = times(record)
    now = clock.now().timestamp()
    data: dict[str, Any] = {
        "ticket": record.get("id"), "kind": record.get("kind"), "state": record.get("state"), **found,
        "starts_at": _iso(now + found["wait_seconds"]) if found["wait_seconds"] is not None else None,
        "ends_at": _iso(now + found["end_seconds"]) if found["end_seconds"] is not None else None,
        "suggested_timeout_seconds": suggested_timeout(record) if is_open(record) else None,
        "log": _log_path(directory, record), "warnings": list(record.get("warnings") or [])}
    if not is_open(record):
        data["ended_at"] = _iso(float(record.get("ended_at") or now))
        data["result"] = {"exit_code": record.get("exit_code"), "seconds": record.get("seconds"),
                          "changed_files": list(record.get("changed_files") or []), "reason": record.get("reason"),
                          "stopped_by_user": record.get("state") == "stopped"}
    return data


def _log_path(directory: Path, record: Mapping[str, Any]) -> Optional[str]:
    path = directory / "output.log"
    return str(path) if record.get("started_at") or path.is_file() else None


def _iso(at: float) -> str:
    from datetime import datetime, timezone
    return clock.iso(datetime.fromtimestamp(at, timezone.utc))


def duration_text(seconds: Optional[float]) -> str:
    """``4 min 2 s``, ``45 s``, ``1 h 5 min``."""
    whole = max(0, round(seconds or 0))
    if whole < 60:
        return f"{whole} s"
    if whole < 3600:
        return f"{whole // 60} min" + (f" {whole % 60} s" if whole % 60 else "")
    return f"{whole // 3600} h" + (f" {whole % 3600 // 60} min" if whole % 3600 // 60 else "")


def status_text(paths: Paths, instance: str) -> Optional[str]:
    """The instance's open ticket on one line, for the states a graceful stop prints (F§8)."""
    for _, record in tickets(paths):
        if record.get("instance") == instance and is_open(record):
            end = times(record)["end_seconds"]
            return messages.SUITE_STATUS_TEXT.format(ticket=record["id"], end=duration_text(end)) if end is not None \
                else messages.SUITE_STATUS_TEXT_NO_ESTIMATE.format(ticket=record["id"])
    return None


def files_text(names: Sequence[Any]) -> str:
    shown = ", ".join(f"`{name}`" for name in names[:10])
    return shown + (messages.SUITE_MORE_FILES.format(count=len(names) - 10) if len(names) > 10 else "")


def state_text(directory: Path, record: Mapping[str, Any]) -> str:
    """One paragraph about the ticket for the agent or the user: the queue and estimates (F§3, F§4) or the result."""
    if not is_open(record):
        return "\n".join([result_text(directory, record), *map(str, record.get("warnings") or [])])
    return progress_text(directory, record, messages.SUITE_SUGGESTED.format(seconds=suggested_timeout(record)))


def progress_text(directory: Path, record: Mapping[str, Any], suggestion: str = "") -> str:
    """Where an open ticket is, with its warnings; ``suggestion`` is the time an agent is told to wait."""
    name = str(record.get("id"))
    data = describe(directory, record)
    if data["position"] is None:
        text = messages.SUITE_OPEN_NO_ESTIMATE.format(ticket=name, state=record.get("state"))
    elif record.get("state") in ("running", "stopping"):
        text = messages.SUITE_RUNNING.format(ticket=name, end=duration_text(data["end_seconds"]))
    else:
        text = messages.SUITE_WAITING.format(ticket=name, position=data["position"],
                                             wait=duration_text(data["wait_seconds"]),
                                             end=duration_text(data["end_seconds"]))
    if data["assumed"]:
        text += messages.SUITE_ASSUMED
    if data["overdue"]:
        text += messages.SUITE_OVERDUE
    return "\n".join([text + suggestion, *data["warnings"]])


def result_text(directory: Path, record: Mapping[str, Any]) -> str:
    """How a finished ticket ended, for the agent (F§5)."""
    state = str(record.get("state"))
    fields = {"ticket": record.get("id"), "code": record.get("exit_code"), "reason": record.get("reason"),
              "seconds": duration_text(record.get("seconds")), "limit": duration_text(record.get("limit"))}
    text = messages.SUITE_RESULTS[state].format(**fields)
    changed = record.get("changed_files") or []
    if changed and state != "not_run":
        text += " " + messages.SUITE_CHANGED_DURING.format(files=files_text(changed))
    log = _log_path(directory, record)
    if log is not None:
        text += " " + messages.SUITE_LOG.format(log=log)
    return text


# ---------------------------------------------------------------------- submitting (T§5, T§6)

def _require_enabled(project: Project) -> None:
    if not enabled(project):
        raise KankanError(Status.NEEDS_ACTION, messages.SUITE_OFF)


def _command(project: Project, given: Sequence[str]) -> str:
    """The project's test command, or the one after ``--`` in a project without it (T§6)."""
    configured = str(project.settings.get("test_command") or "").strip()
    if configured:
        if given:
            raise KankanError(Status.USAGE_ERROR, messages.SUITE_COMMAND_CONFIGURED.format(command=configured))
        return configured
    import shlex
    text = (given[0] if len(given) == 1 else shlex.join(given)).strip() if given else ""
    if not text:
        raise KankanError(Status.USAGE_ERROR, messages.SUITE_COMMAND_MISSING)
    return text


def submit(ctx: AgentContext, given: Sequence[str] = (), again: bool = False) -> dict[str, Any]:
    """``kankan suite submit [--again] [-- <command>]``: a ticket for a full run of the worktree as it is now, or the
    result of an earlier pass of the same clean commit (F§3)."""
    from kankan import agentcmds, partners
    _require_enabled(ctx.project)
    command = _command(ctx.project, given)
    agentcmds.record_activity(ctx)
    partners.require_none_active(ctx.project, ctx.instance, str(ctx.task["id"]))
    refuse_suspended(ctx)
    paths = ctx.project.paths
    head, tree = worktree_state(ctx.worktree)
    if not again and _busy_ticket(paths, ctx.worktree) is None:
        earlier = _earlier_pass(paths, command, ctx.worktree, head, tree)
        if earlier is not None:
            # no ticket of its own: one still waiting for an older state of the worktree is of no use any more
            _replace_waiting(paths, ctx.worktree, str(earlier["id"]))
            directory = ticket_dir(paths, str(earlier["id"]))
            ctx.log("suite_reused", ticket=earlier["id"], commit=head)
            return {**describe(directory, earlier), "reused": True}
    directory, record = create(ctx, "run", command, head, tree)
    return {**describe(directory, record), "reused": False}


def refuse_suspended(ctx: AgentContext) -> None:
    from kankan import agentcmds
    reason = agentcmds._suspend_cause(ctx.state())
    if reason:
        raise KankanError(Status.ON_HOLD, messages.SUSPEND_REQUEST.format(
            reason=messages.SUSPEND_REASONS.get(reason, reason)).removeprefix("kankan: "))


def _worktree_tickets(paths: Paths, worktree: Path) -> list[tuple[Path, dict[str, Any]]]:
    result = []
    for directory, record in tickets(paths):
        if is_open(record) and record.get("worktree") == str(worktree):
            current = settle(directory) or record
            if is_open(current):
                result.append((directory, current))
    return result


def _busy_ticket(paths: Paths, worktree: Path) -> Optional[str]:
    """The worktree's ticket whose suite is executing; refused with ``needs_action`` by the caller (F§3)."""
    busy = [record for _, record in _worktree_tickets(paths, worktree) if record["state"] in ("running", "stopping")]
    if busy:
        raise KankanError(Status.NEEDS_ACTION, messages.SUITE_BUSY.format(ticket=busy[-1]["id"]),
                          {"ticket": busy[-1]["id"]})
    return None


def _replace_waiting(paths: Paths, worktree: Path, new: str) -> None:
    for directory, _ in _worktree_tickets(paths, worktree):
        end_ticket(directory, "kankan", messages.SUITE_REPLACED.format(ticket=new))


def _new_ticket(paths: Paths, settings: Settings, worktree: Path, command: str, head: str, tree: str, kind: str,
                owner_fields: Mapping[str, Any], log: Callable[..., None],
                before: Optional[Callable[[str], None]] = None) -> tuple[Path, dict[str, Any]]:
    """What a new ticket needs whoever asks for it: its record, its runner started and, normally, its first estimate
    (T§5). ``before`` runs under the submit lock with the new ticket's id, before the ticket exists. A record that ends
    ``crashed`` is for the caller to report."""
    root(paths).mkdir(parents=True, exist_ok=True)
    root(paths).chmod(0o700)
    with file_lock(root(paths) / "submit.lock", LOCK_TIMEOUT + END_SECONDS, what="suite submit lock"):
        ticket = _new_id(paths)
        if before is not None:
            before(ticket)
        directory = ticket_dir(paths, ticket)
        directory.mkdir(parents=True, mode=0o700)
        turn_folder = suiteturns.folder(str(settings.get("suite_turn_folder")))
        record: dict[str, Any] = {
            "id": ticket, "kind": kind, **owner_fields, "command": command,
            "worktree": str(worktree), "head": head, "tree": tree, "turn_folder": str(turn_folder),
            "create_folder": suiteturns.is_default(turn_folder),
            "longest_turn": int(settings.get("suite_longest_turn_minutes")) * 60,
            "limit": int(settings.get("test_timeout")), "expected": expected_seconds(paths, command),
            "state": "starting", "reason": None, "warnings": [], "exit_code": None, "seconds": None,
            "submitted_at": time.time(), "started_at": None, "ended_at": None, "changed_files": [],
            "estimate": None, "runner": None, "suite": None, "shared": None, "stop": None, "wait": None,
            "notified": False, "used": False, "board": {}}
        atomic_write_json(directory / "ticket.json", record)
        process = _launch(directory, worktree)
    log("suite_submitted", ticket=ticket, ticket_kind=kind, head=head)
    return directory, _first_estimate(directory, record, process)


def create(ctx: AgentContext, kind: str, command: str, head: str, tree: str,
           integration: Optional[tuple[str, str]] = None) -> tuple[Path, dict[str, Any]]:
    """An agent's new ticket (``_new_ticket``), in place of the one still waiting for its worktree. ``integration`` is
    the branch and tip a verification depends on."""
    project, paths = ctx.project, ctx.project.paths

    def replace(ticket: str) -> None:
        _busy_ticket(paths, ctx.worktree)
        _replace_waiting(paths, ctx.worktree, ticket)

    owner = {"instance": ctx.instance, "session": ctx.session, "assignment": ctx.task.get("assignment"),
             "task_id": str(ctx.task["id"]), "card": ctx.card_id, "short": ctx.short,
             "integration_branch": integration[0] if integration else None,
             "integration_tip": integration[1] if integration else None}
    directory, record = _new_ticket(paths, project.settings, ctx.worktree, command, head, tree, kind, owner, ctx.log,
                                    replace)
    if record.get("state") == "crashed":
        raise KankanError(Status.NEEDS_ACTION, messages.SUITE_NOT_STARTED.format(
            ticket=record["id"], log=directory / "runner.log"), {"ticket": record["id"]})
    return directory, record


def create_release(project: Project, worktree: Path, command: str) -> tuple[Path, dict[str, Any]]:
    """The ticket of ``kankan release`` for a full run of ``command`` in ``worktree`` (release T§4.3): owned by this
    process, and waiting for its turn only when the suite warden is on. An earlier pass is never reused."""
    paths = project.paths
    head, tree = worktree_state(worktree)
    pid = os.getpid()
    owner = {"instance": None, "session": None, "assignment": None, "task_id": None, "card": None, "short": None,
             "integration_branch": None, "integration_tip": None, "turn": enabled(project),
             "owner": {"boot_id": procutil.boot_id(), "pid": pid, "start": procutil.start_time(pid)}}
    directory, record = _new_ticket(paths, project.settings, worktree, command, head, tree, "release", owner,
                                    project.log)
    if record.get("state") == "crashed":
        text = messages.SUITE_RESULTS["crashed"].format(ticket=record["id"], reason=record.get("reason"))
        raise KankanError(Status.NEEDS_ACTION, f"{text} {messages.SUITE_LOG.format(log=directory / 'runner.log')}",
                          {"ticket": record["id"]})
    return directory, record


def _new_id(paths: Paths) -> str:
    while True:
        ticket = f"T-{secrets.token_hex(2)}"
        if not ticket_dir(paths, ticket).exists():
            return ticket


def _launch(directory: Path, worktree: Path) -> Optional[subprocess.Popen[bytes]]:
    """Start the ticket's runner in a session of its own; None when it could not be started."""
    env = {**os.environ, DIR_VAR: str(directory)}
    with open(directory / "runner.log", "ab") as log:
        try:
            return subprocess.Popen(build.command("suite-run", str(directory)), cwd=str(worktree), env=env,
                                    stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True,
                                    close_fds=True)
        except OSError as err:
            log.write(f"{err}\n".encode())
            return None


def _first_estimate(directory: Path, record: dict[str, Any], process: Optional[subprocess.Popen[bytes]]
                    ) -> dict[str, Any]:
    """Wait for the runner's handshake, then for its first estimate or an outcome. A runner that never recorded its
    identity is ended, and its ticket is ``crashed``."""
    begun = time.monotonic()
    while True:
        record = read_ticket(directory) or record
        if not is_open(record) or record.get("estimate") is not None:
            return record
        waited = time.monotonic() - begun
        gone = process is None or process.poll() is not None
        if record.get("runner") is None and (gone or waited >= START_HANDSHAKE_SECONDS):
            if process is not None:
                procutil.terminate_session(process.pid, set(), grace=KILL_GRACE)
            return change_ticket(directory, lambda r: _finish(r, "crashed", reason=messages.SUITE_CRASHED)) or record
        if gone or waited >= FIRST_ESTIMATE_SECONDS:
            return settle(directory) or record
        time.sleep(0.05)


# ---------------------------------------------------------------------- waiting, status, cancelling (T§6)

def verification(ctx: AgentContext, tested: str, command: str) -> Optional[tuple[Path, dict[str, Any]]]:
    """This task's newest verification of the commit with this command, unless its outcome was already used (T§9)."""
    found = [(directory, record) for directory, record in tickets(ctx.project.paths)
             if record.get("kind") == "verification" and record.get("instance") == ctx.instance
             and record.get("task_id") == str(ctx.task["id"])]
    if not found:
        return None
    directory, record = max(found, key=lambda item: float(item[1].get("submitted_at") or 0))
    record = settle(directory) or record
    if record.get("used") or record.get("head") != tested or record.get("command") != command:
        return None
    return directory, record


def output_tail(directory: Path, characters: int) -> str:
    try:
        with open(directory / "output.log", "rb") as log:
            log.seek(0, os.SEEK_END)
            log.seek(max(0, log.tell() - characters * 4))
            return log.read().decode("utf-8", "replace")[-characters:]
    except OSError:
        return ""


def _own_ticket(ctx: AgentContext, ticket: Optional[str]) -> tuple[Path, dict[str, Any]]:
    """The ticket an agent means: the one it names, of its own task, or its task's newest."""
    if ticket is None:
        found = latest(ctx.project.paths, ctx.instance, str(ctx.task["id"]))
        if found is None:
            _require_enabled(ctx.project)  # without a ticket to speak of, a project without the suite warden says so
            raise KankanError(Status.NEEDS_ACTION, messages.SUITE_NO_TICKET)
        return found
    directory, record = _named(ctx.project.paths, ticket)
    if record.get("instance") != ctx.instance or record.get("task_id") != str(ctx.task["id"]):
        raise KankanError(Status.USAGE_ERROR, messages.SUITE_NOT_YOURS.format(ticket=ticket))
    return directory, record


def _named(paths: Paths, ticket: str) -> tuple[Path, dict[str, Any]]:
    for directory, record in tickets(paths):  # never a path made from the argument
        if directory.name.lower() == ticket.lower():
            return directory, settle(directory) or record
    raise KankanError(Status.USAGE_ERROR, messages.SUITE_UNKNOWN.format(ticket=ticket))


def begin_wait(directory: Path, seconds: Optional[int], automatic: bool = False) -> Optional[dict[str, Any]]:
    """Record until when the agent waits: ``seconds`` from now, or the suggested time."""
    def put(record: dict[str, Any]) -> bool:
        if not is_open(record):
            return False
        timeout = seconds if seconds is not None else suggested_timeout(record)
        record["wait"] = {"until": time.time() + timeout, "automatic": automatic}
        return True
    return change_ticket(directory, put)


def mark_notified(directory: Path) -> None:
    change_ticket(directory, lambda record: record.update(notified=True) is None)


def mark_used(directory: Path) -> None:
    """A verification's outcome was taken: another ``kankan verify`` runs the tests again (T§9)."""
    change_ticket(directory, lambda record: record.update(used=True, notified=True) is None)


def check_timeout(seconds: Optional[int]) -> None:
    if seconds is not None and not 1 <= seconds <= WAIT_MAX:
        raise KankanError(Status.USAGE_ERROR, messages.SUITE_TIMEOUT_RANGE.format(maximum=WAIT_MAX))


def wait(ctx: AgentContext, ticket: Optional[str] = None, timeout: Optional[int] = None) -> dict[str, Any]:
    """``kankan suite wait``: the result when the run is over; otherwise the instance waits for it and the agent ends
    its turn (signal ``waitingtests``)."""
    from kankan import agentcmds, partners
    check_timeout(timeout)
    agentcmds.record_activity(ctx)
    directory, record = _own_ticket(ctx, ticket)
    partners.require_none_active(ctx.project, ctx.instance, str(ctx.task["id"]))
    refuse_suspended(ctx)
    if is_open(record):
        record = begin_wait(directory, timeout) or record
    if not is_open(record):
        mark_notified(directory)
        return {**describe(directory, record), "waiting": False}
    agentcmds.signal(ctx, "waitingtests", {"ticket": record["id"]})
    return {**describe(directory, record), "waiting": True, "until": _iso(float(record["wait"]["until"]))}


def status(ctx: AgentContext, ticket: Optional[str] = None) -> dict[str, Any]:
    """``kankan suite status`` of an agent: its ticket and the queue."""
    from kankan import agentcmds
    agentcmds.record_activity(ctx)
    directory, record = _own_ticket(ctx, ticket)
    return {**describe(directory, record), "queue": queue(ctx.project)}


def cancel(ctx: AgentContext, ticket: Optional[str] = None) -> dict[str, Any]:
    """``kankan suite cancel`` of an agent: its ticket ended, whether it waits or runs."""
    from kankan import agentcmds
    agentcmds.record_activity(ctx)
    directory, record = _own_ticket(ctx, ticket)
    if is_open(record):
        record = end_ticket(directory, "agent", messages.SUITE_CANCELLED_BY_AGENT) or record
        ctx.log("suite_cancelled", ticket=record.get("id"), state=record.get("state"))
    mark_notified(directory)
    return describe(directory, read_ticket(directory) or record)


def user_cancel(project: Project, ticket: str) -> dict[str, Any]:
    """``kankan suite cancel <ticket>`` in a terminal: the same as the tick of `Stop test suite` (F§5.3)."""
    directory, record = _named(project.paths, ticket)
    if is_open(record):
        record = end_ticket(directory, "user", messages.SUITE_STOPPED_BY_USER) or record
        project.log("suite_stopped_by_user", ticket=record.get("id"), by="command")
    return describe(directory, record)


def queue(project: Project) -> list[dict[str, Any]]:
    """The queue the project's participants see (F§7.3): the tickets of the turn folder in force, with the card and
    instance of the project's own, then the project's open tickets that are not in that folder."""
    paths = project.paths
    own = {str(record["shared"]): (directory, record) for directory, record in settle_all(paths)
           if is_open(record) and record.get("shared")}
    rows: list[dict[str, Any]] = []
    shown = set()
    try:
        folder = suiteturns.TurnFolder(suiteturns.folder(str(project.settings.get("suite_turn_folder"))))
        try:
            snapshot = folder.snapshot()
        finally:
            folder.close()
    except suiteturns.FolderError:
        snapshot = None
    for shared in snapshot.tickets if snapshot is not None else ():
        assert snapshot is not None
        found = suiteturns.estimate(shared.name, snapshot, time.time())
        row = {"position": found.position, "state": shared.state or "unknown", "end_seconds": found.end_seconds,
               "ends_at": _iso(time.time() + found.end_seconds), "ticket": None, "short": None, "instance": None,
               "kind": None, "warnings": []}
        if shared.name in own:
            _, record = own[shared.name]
            shown.add(record["id"])
            row.update(_own_fields(record))
        rows.append(row)
    rows.sort(key=lambda row: row["position"])
    for directory, record in tickets(paths):
        if is_open(record) and record["id"] not in shown:
            data = describe(directory, record)
            rows.append({"position": data["position"], "end_seconds": data["end_seconds"], "ends_at": data["ends_at"],
                         **_own_fields(record)})
    return rows


def _own_fields(record: Mapping[str, Any]) -> dict[str, Any]:
    return {"state": record.get("state"), "kind": record.get("kind"), "ticket": record.get("id"),
            "short": record.get("short"),
            "instance": record.get("instance"), "warnings": list(record.get("warnings") or [])}


def queue_text(project: Project, rows: Sequence[Mapping[str, Any]]) -> str:
    lines = [] if enabled(project) else [messages.SUITE_OFF]
    if not rows and lines:
        return lines[0]
    if not rows:
        return messages.SUITE_QUEUE_EMPTY
    for row in rows:
        if not row["ticket"]:
            owner = messages.SUITE_QUEUE_OTHER
        elif row.get("kind") == "release":
            owner = messages.SUITE_QUEUE_RELEASE.format(ticket=row["ticket"])
        else:
            owner = messages.SUITE_QUEUE_OWN.format(ticket=row["ticket"], short=row["short"], instance=row["instance"])
        end = time.strftime("%H:%M", time.localtime(time.time() + row["end_seconds"])) \
            if row["end_seconds"] is not None else "?"
        lines.append(messages.SUITE_QUEUE_LINE.format(position=row["position"] or "-", owner=owner,
                                                      state=row["state"], end=end))
        lines += [f"   {warning}" for warning in row["warnings"]]
    return "\n".join(lines)


def open_ticket(paths: Paths, instance: str, task_id: str) -> Optional[str]:
    """The id of the task's open ticket, if any (the releasing commands refuse or end it, T§6)."""
    found = latest(paths, instance, task_id)
    return str(found[1]["id"]) if found is not None and is_open(found[1]) else None


def task_ticket(paths: Paths, instance: str, task_id: str) -> Optional[dict[str, Any]]:
    """``test_ticket`` of ``kankan task`` (T§12): the task's open or not yet notified ticket."""
    found = latest(paths, instance, task_id)
    if found is None or (not is_open(found[1]) and found[1].get("notified")):
        return None
    return describe(*found)


# ---------------------------------------------------------------------- the runner (T§5)

class _Owner(threading.Thread):
    """Checks every ``OWNER_CHECK_SECONDS`` that the ticket still has an owner, apart from the runner's loop: the check
    takes the project lock, which may be held for a while, and must not delay a stop or the time limit."""

    def __init__(self, record: Mapping[str, Any]) -> None:
        super().__init__(daemon=True)
        self.record = record
        self.lost = False
        self.done = threading.Event()

    def run(self) -> None:
        dead_since: Optional[float] = None
        while not self.done.wait(OWNER_CHECK_SECONDS):
            try:
                holds, alive = self.look()
            except Exception:  # noqa: BLE001 - a record or a repository that cannot be read changes nothing
                continue
            dead_since = None if alive else dead_since if dead_since is not None else time.monotonic()
            if not holds or (dead_since is not None and time.monotonic() - dead_since >= OWNER_DEAD_SECONDS):
                self.lost = True
                return

    def look(self) -> tuple[bool, bool]:
        """Whether the ticket is still its owner's and the owner lives. A release's owner is its process, without the
        project: a dead one loses the ticket at once, there being no instance to come back."""
        if self.record.get("kind") == "release":
            owner = self.record["owner"]
            alive = owner["boot_id"] == procutil.boot_id() and procutil.alive(owner["pid"], owner["start"])
            return alive, alive
        from kankan import agentcmds, instances
        from kankan.project import Project as ProjectClass
        project = ProjectClass.open(str(self.record["worktree"]))
        value, record = agentcmds._read_record(project, str(self.record["card"]))
        holds = agentcmds._bound(record, str(self.record["instance"]), str(self.record["session"]),
                                 {"assignment": self.record["assignment"]}) if value is not None else False
        return holds, instances.liveness(project, str(self.record["instance"])) == "alive"


class _Ended(Exception):
    """The ticket ends before its suite does: ``state`` and ``reason`` of the record."""

    def __init__(self, state: str, reason: Optional[str]) -> None:
        super().__init__(state)
        self.state = state
        self.reason = reason


class _Runner:
    def __init__(self, paths: Paths, directory: Path, record: dict[str, Any]) -> None:
        self.paths = paths
        self.directory = directory
        self.record = record
        self.folder: Optional[suiteturns.TurnFolder] = None
        self.own: Optional[suiteturns.OwnTicket] = None
        self.owner = _Owner(record)
        self.terminated = False
        self.estimated: Optional[tuple[suiteturns.Estimate, float]] = None

    # ---- the ticket's record

    def change(self, **fields: Any) -> None:
        self.record = change_ticket(self.directory, lambda r: r.update(fields) is None) or self.record

    def warn(self, text: str) -> None:
        self.change(warnings=[*(self.record.get("warnings") or []), text])

    def write_estimate(self, found: suiteturns.Estimate) -> None:
        """At a change, and at least every ``ESTIMATE_SECONDS`` (T§7: the dispatcher reads only the record)."""
        now = time.time()
        if self.estimated is not None:
            old, at = self.estimated
            same = (old.position, old.assumed, old.overdue) == (found.position, found.assumed, found.overdue) \
                and abs(at + old.end_seconds - now - found.end_seconds) < 5
            if same and now - at < ESTIMATE_SECONDS:
                return
        self.estimated = (found, now)
        self.change(estimate={"position": found.position, "wait_seconds": found.wait_seconds,
                              "end_seconds": found.end_seconds, "assumed": found.assumed, "overdue": found.overdue,
                              "at": now})

    # ---- why it may end early

    def check_end(self) -> None:
        stop = (read_ticket(self.directory) or self.record).get("stop")
        if stop:
            raise _Ended(_stop_state(stop), stop.get("reason"))
        if self.terminated:
            raise _Ended("cancelled", messages.SUITE_RUNNER_TERMINATED)
        if self.owner.lost:
            raise _Ended("cancelled", messages.RELEASE_OWNER_LOST if self.record.get("kind") == "release"
                         else messages.SUITE_OWNER_LOST)

    def pause(self, seconds: float) -> None:
        until = time.monotonic() + seconds
        while (left := until - time.monotonic()) > 0:
            self.check_end()
            time.sleep(min(RUN_POLL_SECONDS, left))

    # ---- the turn

    def open_folder(self) -> suiteturns.TurnFolder:
        """The turn folder with the ticket's place in it, taken again when it was lost (T§3.5)."""
        if self.own is not None and self.own.lost():
            self.leave()
        if self.folder is None:
            self.folder = suiteturns.TurnFolder(Path(str(self.record["turn_folder"])), bool(self.record["create_folder"]))
        if self.own is None:
            self.own = self.folder.add(self.record.get("expected"), int(self.record["limit"]))
            self.change(shared=self.own.name)
        return self.folder

    def leave(self) -> None:
        """Give back the place and the turn; never raises."""
        if self.own is not None:
            self.own.close()
            self.own = None
        if self.folder is not None:
            self.folder.release_turn()
            self.folder.close()
            self.folder = None

    def without_turn(self, reason: str) -> None:
        self.warn(messages.SUITE_WARNING_FOLDER.format(folder=self.record["turn_folder"], reason=reason))
        self.leave()
        self.running_estimate(self.record.get("expected"), 0)

    def take_turn(self) -> None:
        """Wait for the turn (T§3.5); returns with it, or with the warning of a run that goes without. A release with
        the suite warden off takes no turn and no shared ticket (release T§4.3)."""
        if not self.record.get("turn", True):
            return self.running_estimate(self.record.get("expected"), 0)
        try:
            self.open_folder()
        except suiteturns.FolderError as err:
            return self.without_turn(err.reason)
        seen = suiteturns.Observations()
        broken_since: Optional[float] = None
        while True:
            self.check_end()
            try:
                folder = self.open_folder()
                assert self.own is not None
                self.own.heartbeat()
                snapshot = folder.snapshot()
                self.write_estimate(suiteturns.estimate(self.own.name, snapshot, time.time(),
                                                        self.record.get("expected")))
                answer = suiteturns.decide(self.own.name, snapshot, seen, time.time(), time.monotonic(),
                                           float(self.record["longest_turn"]))
                if answer == "overrun" or (answer == "try" and folder.try_turn()):
                    self.own.update("running", time.time())
                    if answer == "overrun":
                        self.warn(messages.SUITE_WARNING_OVERRUN)
                    return
                broken_since = None
            except suiteturns.FolderError as err:
                self.leave()
                now = time.monotonic()
                broken_since = now if broken_since is None else broken_since
                if now - broken_since >= FOLDER_LOST_SECONDS:
                    return self.without_turn(err.reason)
            self.pause(WAIT_POLL_SECONDS)

    # ---- the suite

    def before_suite(self) -> None:
        """T§5 step 3: the state to test is still there, and a verification can still be used."""
        changed = _changed_files(self.record)
        if changed:
            self.change(changed_files=changed)
            raise _Ended("not_run", messages.SUITE_WORKTREE_CHANGED.format(files=files_text(changed)))
        branch, tip = self.record.get("integration_branch"), self.record.get("integration_tip")
        if branch and gitutil.rev(self.paths.repo, f"refs/heads/{branch}") != tip:
            raise _Ended("not_run", messages.SUITE_BRANCH_MOVED.format(branch=branch))

    def members(self) -> list[int]:
        """Also the runner's descendants: as a child subreaper it adopts what the suite detached (T§5)."""
        found = {*_members(self.directory, self.record, exclude=(os.getpid(),)), *procutil.descendants(os.getpid())}
        return sorted(pid for pid in found if not procutil.is_zombie(pid))

    def end_suite(self, child: subprocess.Popen[bytes]) -> None:
        self.change(state="stopping")
        procutil.drain(self.members, DRAIN_ROUNDS, KILL_GRACE)
        child.poll()

    def run_suite(self) -> dict[str, Any]:
        """T§5 steps 4 and 5: the fields of the final record."""
        limit = float(self.record["limit"])
        expected = self.record.get("expected")
        with open(self.directory / "output.log", "wb") as output:
            child = subprocess.Popen(["bash", "-c", str(self.record["command"])], cwd=str(self.record["worktree"]),
                                     stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                                     start_new_session=True)
        begun, started_at = time.monotonic(), time.time()
        self.change(state="running", started_at=started_at,
                    suite={**procutil.detached_identity(), "pid": child.pid, "sid": child.pid,
                           "start": procutil.start_time(child.pid)})
        state = reason = None
        while child.poll() is None:
            elapsed = time.monotonic() - begun
            try:
                self.check_end()
            except _Ended as end:
                state, reason = end.state, end.reason
            else:
                if elapsed >= limit:
                    state = "timeout"
            if state is not None:
                self.end_suite(child)
                break
            self.running_estimate(expected, elapsed)
            if self.own is not None:
                with contextlib.suppress(suiteturns.FolderError):
                    self.own.heartbeat()
            procutil.reap_adopted({child.pid})
            time.sleep(RUN_POLL_SECONDS)
        seconds = time.monotonic() - begun
        if state is not None:
            return {"state": state, "reason": reason, "seconds": round(seconds, 1)}
        _end_group(child.pid)
        code = child.returncode
        return {"state": "passed" if code == 0 else "failed", "exit_code": code, "seconds": round(seconds, 1)}

    def running_estimate(self, expected: Optional[int], elapsed: float) -> None:
        length = expected if expected is not None else suiteturns.ASSUMED_SECONDS
        overdue = elapsed >= length
        left = math.ceil(elapsed / 2 if overdue else length - elapsed)
        self.write_estimate(suiteturns.Estimate(position=1, wait_seconds=0, end_seconds=left,
                                                assumed=expected is None, overdue=overdue))

    def run(self) -> None:
        self.owner.start()
        try:
            try:
                self.take_turn()
                self.before_suite()
                outcome = self.run_suite()
            except _Ended as end:
                outcome = {"state": end.state, "reason": end.reason}
            if outcome["state"] in ("passed", "failed"):
                outcome["changed_files"] = _changed_files(self.record)
            self.finish(outcome)
        finally:
            self.owner.done.set()
            self.leave()

    def finish(self, outcome: dict[str, Any]) -> None:
        """The result is on disk before the turn is given back (T§5 step 6)."""
        final = change_ticket(self.directory, lambda r: _finish(r, **outcome)) or self.record
        self.record = final
        auditlog.append(self.paths, "suite_ended", instance=final.get("instance"), card=final.get("card"),
                        ticket=final.get("id"), state=final.get("state"), seconds=final.get("seconds"),
                        reason=final.get("reason"))
        if final.get("state") not in ("passed", "failed"):
            return
        clean = final["state"] == "passed" and not final.get("changed_files") \
            and is_clean(Path(str(final["worktree"])), str(final["head"]), str(final["tree"]))
        _add_history(self.paths, final, float(final.get("seconds") or 0), clean)


def _end_group(pgid: int) -> None:
    """What the suite left in its own process group after a normal exit, as ``integrate`` does for a verification."""
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(pgid, sig)
        except (ProcessLookupError, PermissionError):
            return
        if sig == signal.SIGTERM:
            time.sleep(0.5)


def run(directory_arg: str) -> int:
    """``kankan suite-run <ticket dir>``, hidden: the runner of a ticket in state ``starting``. Exit 0 once the final
    state is recorded; ``usage_error`` for anything else."""
    from kankan.config import Paths as PathsClass
    directory = Path(directory_arg).resolve()
    try:
        paths = PathsClass.discover(os.getcwd(), raw={})
    except KankanError:
        paths = None
    record = read_ticket(directory)
    if paths is None or record is None or directory.parent != tickets_dir(paths).resolve() \
            or record.get("state") != "starting" or record.get("runner") is not None:
        raise KankanError(Status.USAGE_ERROR, messages.SUITE_RUN_REFUSED.format(path=directory_arg))
    procutil.set_child_subreaper()
    identity = procutil.detached_identity()
    record = change_ticket(directory, lambda r: r.get("state") == "starting" and r.get("runner") is None
                           and r.update(runner=identity, state="waiting") is None) or record
    if record.get("runner") != identity:
        return 1  # `submit` gave up on this runner meanwhile
    runner = _Runner(paths, directory, record)
    signal.signal(signal.SIGTERM, lambda *_: setattr(runner, "terminated", True))
    try:
        runner.run()
    except Exception as err:  # noqa: BLE001 - whatever failed, the waiting agent is told and nothing is left behind
        import traceback
        traceback.print_exc()
        procutil.drain(lambda: _members(directory, runner.record, exclude=(os.getpid(),)), DRAIN_ROUNDS, KILL_GRACE)
        change_ticket(directory, lambda r: _finish(r, "crashed", reason=messages.SUITE_CRASHED))
        auditlog.append(paths, "suite_crashed", ticket=directory.name, error=repr(err)[:300])
        return 1
    _retain(paths)
    return 0


def iterate_open(paths: Paths) -> Iterator[tuple[Path, dict[str, Any]]]:
    """The project's open tickets, settled."""
    for directory, record in tickets(paths):
        if is_open(record):
            current = settle(directory) or record
            if is_open(current):
                yield directory, current
