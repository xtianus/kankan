"""Partners of strong-weak collaboration in implementation (strong-weak T§5–§9): the attempts an implementer (the lead)
starts with ``kankan partner``, their records and files, the runner that runs each partner in its own Unix session,
the waits that keep the lead's cache warm, the ways attempts end, and the refusal of agent commands run by a partner.

An attempt lives in ``<gcd>/kankan/partners/<instance>/<task_id>/<n>/`` (``attempt.json``, ``brief.md``,
``context.md``, ``prompt.md``, ``report.md``, ``output.log``). ``partner start``, ``end_attempts`` and the active check
of the releasing commands hold the instance's partner lock (``<gcd>/kankan/partners/<instance>.lock``); every write of
``attempt.json`` holds the attempt's own lock, which the runner takes alone (the partner lock is held by ``start``
until the runner has recorded its session). A final status never moves back.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import shutil
import signal
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Iterator, Mapping, Optional, Sequence

from kankan import auditlog, build, messages, procutil
from kankan.config_io import atomic_write_json, file_lock, read_json
from kankan.errors import KankanError, Status

if TYPE_CHECKING:
    from kankan.adapters import Adapter
    from kankan.agentcmds import AgentContext
    from kankan.config import Paths
    from kankan.model_catalog import AgentType
    from kankan.project import Project

ACTIVE = ("starting", "running", "stopping")
FINAL = ("done", "failed", "timeout", "stopped", "lost")
# F§7: the type is left out for the rest of the task after one of these failures
FAILURES_EXCLUDING = {"usage_limit": "usage limit", "logged_out": "logged out", "launch_failed": "failed to start"}
START_HANDSHAKE_SECONDS = 10.0  # T§6.3: the runner records its session within this time
FORK_START_SECONDS = 10.0  # T§6.3 step 5: a fork that fails this soon, without a limit or a logout, was refused
PARTNER_WAIT_MARGIN = 60.0  # T§7: a wait ends this long before the lead's cache expires
PARTNER_WAIT_MAX = 480.0  # T§7: below the workflow skill's 540-second bounded wait
POLL_SECONDS = 1.0
HOLD_READ_SECONDS = 10.0  # the age of the shared board view `partner wait` accepts for `HOLD`
LOCK_TIMEOUT = 60.0
REPORT_LIMIT = 1024 * 1024  # as agentcmds.REPORT_LIMIT: a brief, and the report copied from the output
ENV_VAR = "KANKAN_PARTNER"  # T§9: set in the partner's environment, `<instance>/<task_id>/<n>`
DIR_VAR = "KANKAN_PARTNER_DIR"  # T§6.4: the attempt's directory, unique on the machine: marks the attempt's processes
INSTANCE_VARS = ("KANKAN_INSTANCE", "KANKAN_SESSION", "KANKAN_PROJECT")
RUNNER_POLL_SECONDS = 0.2
KILL_GRACE = 5.0  # as instances.KILL_GRACE
RUNNER_STOP_SECONDS = 2 * KILL_GRACE + 5.0  # a runner told to stop drains its processes (SIGTERM, grace, SIGKILL)
DRAIN_ROUNDS = 3  # processes started while a drain signals the others are ended in a further round


# ---------------------------------------------------------------------- paths and locks

def root(paths: Paths) -> Path:
    return paths.kankan_dir / "partners"


def instance_dir(paths: Paths, instance: str) -> Path:
    return root(paths) / instance


def task_dir(paths: Paths, instance: str, task_id: str) -> Path:
    return instance_dir(paths, instance) / task_id


@contextlib.contextmanager
def partner_lock(paths: Paths, instance: str) -> Iterator[None]:
    """The instance's partner lock (T§5)."""
    root(paths).mkdir(parents=True, exist_ok=True)
    with file_lock(root(paths) / f"{instance}.lock", LOCK_TIMEOUT, what="partner lock"):
        yield


def _attempt_lock(directory: Path) -> contextlib.AbstractContextManager[None]:
    return file_lock(directory / ".lock", LOCK_TIMEOUT, what="partner attempt lock")


# ---------------------------------------------------------------------- records (T§8)

def read_attempt(directory: Path) -> Optional[dict[str, Any]]:
    try:
        data = read_json(directory / "attempt.json", None)
    except (ValueError, NotADirectoryError):
        return None
    return data if isinstance(data, dict) else None


def change_attempt(directory: Path, change: Callable[[dict[str, Any]], bool]) -> Optional[dict[str, Any]]:
    """Read, change and write ``attempt.json`` under the attempt's lock; ``change`` returns whether to write. A record
    already final is never changed. Returns the record as it is afterwards (None when there is none)."""
    with _attempt_lock(directory):
        record = read_attempt(directory)
        if record is None:
            return None
        if record.get("status") in FINAL:
            return record
        if change(record):
            atomic_write_json(directory / "attempt.json", record)
        return record


def _finish(record: dict[str, Any], status: str, **fields: Any) -> bool:
    record.update(status=status, ended_at=time.time(), **fields)
    return True


def _entries(folder: Path) -> list[Path]:
    """The entries of ``folder``, sorted; none when it does not exist or is removed while it is listed (another task's
    launcher deletes the directory of a task that ended, T§6.4)."""
    try:
        return sorted(folder.iterdir())
    except (FileNotFoundError, NotADirectoryError):
        return []


def attempts(paths: Paths, instance: str, task_id: str) -> list[tuple[Path, dict[str, Any]]]:
    """The attempts of a task, by id."""
    found = []
    folder = task_dir(paths, instance, task_id)
    for directory in _entries(folder):
        record = read_attempt(directory) if directory.name.isdigit() else None
        if record is not None:
            found.append((directory, record))
    return sorted(found, key=lambda item: int(item[0].name))


def next_id(folder: Path, current: list[tuple[Path, dict[str, Any]]]) -> int:
    """The id of the next attempt: past every numbered directory, also one whose preparation was interrupted before
    its record was published (it is left in place and goes with the task's directory), so ids may skip."""
    names = [int(d.name) for d in _entries(folder) if d.name.isdigit()]
    return 1 + max(names + [int(r.get("id") or 0) for _, r in current], default=0)


def every_attempt(paths: Paths) -> Iterator[tuple[str, Path, dict[str, Any]]]:
    """``(instance, directory, record)`` of every attempt of the project."""
    base = root(paths)
    for folder in _entries(base):
        for task in _entries(folder):
            for directory in _entries(task):
                record = read_attempt(directory) if directory.name.isdigit() else None
                if record is not None:
                    yield folder.name, directory, record


def summary(record: Mapping[str, Any]) -> dict[str, Any]:
    """What ``partner list``, ``wait`` and ``stop`` report of an attempt."""
    return {key: record.get(key) for key in ("id", "type", "mode", "mode_reason", "status", "failure", "exit_code",
                                              "started_at", "deadline", "ended_at", "report")}


# ---------------------------------------------------------------------- liveness (T§6.4)

def session_members(record: Mapping[str, Any]) -> list[int]:
    """The processes left in the attempt's session that are not zombies and started no earlier than its runner, so a
    session id reused since is never taken for the attempt's. A runner of another boot has no process left: its
    identifiers mean nothing now."""
    runner = record.get("runner")
    if not isinstance(runner, Mapping) or not isinstance(runner.get("sid"), int):
        return []
    if runner.get("boot_id", procutil.boot_id()) != procutil.boot_id():
        return []
    started = runner.get("start")
    members = []
    for pid in procutil.pids_in_session(runner["sid"]):
        begun = procutil.start_time(pid)
        if begun is not None and (not isinstance(started, int) or begun >= started):
            members.append(pid)
    return members


def members(record: Mapping[str, Any]) -> list[int]:
    """Every process left of the attempt (T§6.4): its session's, and those carrying its ``KANKAN_PARTNER_DIR`` in their
    environment, which the harnesses pass to the tool calls they run in sessions of their own. The same pins apply:
    this boot, started no earlier than the runner."""
    found = set(session_members(record))
    runner = record.get("runner")
    if not isinstance(runner, Mapping) or runner.get("boot_id", procutil.boot_id()) != procutil.boot_id():
        return sorted(found)
    marker = _marker(record)
    started = runner.get("start")
    for pid in procutil.pids_with_env(marker) if marker else []:
        begun = procutil.start_time(pid)
        if begun is not None and (not isinstance(started, int) or begun >= started):
            found.add(pid)
    return sorted(found)


def _marker(record: Mapping[str, Any]) -> Optional[str]:
    """The ``KANKAN_PARTNER_DIR=<attempt dir>`` entry of the attempt's processes (the instance and task id alone may
    repeat in another project), when the record names it."""
    directory = record.get("directory")
    return f"{DIR_VAR}={directory}" if directory else None


def end_members(record: Mapping[str, Any], exclude: Sequence[int] = ()) -> list[int]:
    """End every process of the attempt but ``exclude`` (``SIGTERM``, the grace, ``SIGKILL``); returns survivors."""
    left: list[int] = []
    for _ in range(DRAIN_ROUNDS):
        left = [pid for pid in members(record) if pid not in exclude]
        if not left:
            return []
        procutil.terminate_pids([(pid, procutil.start_time(pid)) for pid in left], grace=KILL_GRACE)
    return [pid for pid in members(record) if pid not in exclude]


def _settled(directory: Path, record: dict[str, Any]) -> dict[str, Any]:
    """The record, marked ``lost`` when it is active but nothing of it is left: a session without a process, or a
    ``starting`` record without a runner well past the handshake (a ``start`` that died)."""
    if record.get("status") not in ACTIVE:
        return record
    if record.get("runner") is None:
        if time.time() - float(record.get("started_at") or 0) < 3 * START_HANDSHAKE_SECONDS:
            return record
    elif members(record):
        return record
    # a record deleted meanwhile (its task's directory removed, T§6.4) is gone: never locked, which would recreate it
    gone = {**record, "status": "lost"}
    if not (directory / "attempt.json").exists():
        return gone
    return change_attempt(directory, lambda r: r.get("status") in ACTIVE and _finish(r, "lost")) or gone


def any_active(paths: Paths) -> bool:
    """Whether any attempt of the project is still active (an immediate stop has partners left to end)."""
    return bool(active_instances(paths))


def active_instances(paths: Paths) -> list[str]:
    """The instances, existing or not, with an attempt still active."""
    return sorted({instance for instance, directory, record in every_attempt(paths)
                   if _settled(directory, record).get("status") in ACTIVE})


def active(paths: Paths, instance: str, task_id: str) -> list[int]:
    """The ids of the task's attempts still active, each checked against its session."""
    return [int(record["id"]) for directory, record in attempts(paths, instance, task_id)
            if _settled(directory, record).get("status") in ACTIVE]


def require_none_active(project: Project, instance: str, task_id: str) -> None:
    """T§5: the releasing and turn-ending commands refuse while an attempt of the task is active."""
    with partner_lock(project.paths, instance):
        ids = active(project.paths, instance, task_id)
    if ids:
        raise KankanError(Status.NEEDS_ACTION, messages.PARTNER_ACTIVE.format(ids=", ".join(map(str, ids))))


# ---------------------------------------------------------------------- refusing agent commands (T§9)

def partner_of_this_process(cwd: Optional[str] = None) -> Optional[str]:
    """The attempt (``<instance>/<task_id>/<n>``) whose partner runs this command: ``KANKAN_PARTNER``, or a runner of an
    active attempt of the project among this process's ancestors; None for any other command."""
    named = os.environ.get(ENV_VAR)
    if named:
        return named
    from kankan.config import Paths as PathsClass
    try:
        paths = PathsClass.discover(cwd or os.getcwd(), raw={})
    except (KankanError, OSError):
        return None
    if not root(paths).is_dir():
        return None
    runners: dict[tuple[int, Optional[int]], str] = {}
    for instance, directory, record in every_attempt(paths):
        runner = record.get("runner")
        if record.get("status") in ACTIVE and isinstance(runner, Mapping) and isinstance(runner.get("pid"), int):
            runners[(runner["pid"], runner.get("start"))] = f"{instance}/{directory.parent.name}/{directory.name}"
    if not runners:
        return None
    for pid in procutil.ancestors(os.getpid()):
        found = runners.get((pid, procutil.start_time(pid)))
        if found is not None:
            return found
    return None


def refuse(attempt: str, command: str, cwd: Optional[str] = None) -> KankanError:
    """The refusal of an agent command run by a partner, logged when the project can be found; it changes nothing."""
    from kankan.config import Paths as PathsClass
    try:
        auditlog.append(PathsClass.discover(cwd or os.getcwd(), raw={}), "partner_command_refused", partner=attempt,
                        command=command)
    except (KankanError, OSError):
        pass
    return KankanError(Status.NOT_OWNER, messages.PARTNER_COMMAND_REFUSED)


# ---------------------------------------------------------------------- availability (T§5)

@dataclass
class Availability:
    available: list[dict[str, Any]] = field(default_factory=list)
    left_out: list[dict[str, Any]] = field(default_factory=list)
    types: dict[str, AgentType] = field(default_factory=dict)


def availability(project: Project, instance: str, task_id: str, lead_harness: str) -> Availability:
    """The partner types in force on `Partner Agents` that this task may use, and the others with their reason."""
    from kankan import boardsettings, instances, login
    from kankan.adapters import load_adapter
    excluded = {str(record.get("type")): FAILURES_EXCLUDING[str(record.get("failure"))]
                for _, record in attempts(project.paths, instance, task_id)
                if record.get("failure") in FAILURES_EXCLUDING}
    path = instances.agent_path(project.paths)
    result = Availability()
    limits = boardsettings.limit_blocks(project)
    logged_out = set(login.out(project.paths))
    for agent_type in boardsettings.partners(project):
        reason: Optional[str] = None
        try:
            adapter = load_adapter(project.main_checkout, agent_type.harness)
        except KankanError:
            adapter, reason = None, "no command"
        if adapter is not None and not adapter.partner:
            reason = "no command"
        elif adapter is not None and shutil.which(adapter.partner[0], path=path) is None:
            reason = "not installed"
        elif adapter is not None:
            # claude-model-checks T§2: a logout and a usage limit pause the harness's partners too
            status = boardsettings.check_status(project, agent_type)
            if agent_type.harness in logged_out or status == "logged_out":
                reason = "logged out"
            elif agent_type.harness in limits or status == "limit":
                reason = "usage limit"
            else:
                reason = "model rejected" if status == "rejected" else None if status == "ok" else "model not verified"
        if reason is None and agent_type.name in excluded:
            reason = excluded[agent_type.name]
        if reason is None and boardsettings.cost_refused(project, boardsettings.PARTNERS, agent_type):
            reason = "no longer free"  # devin-harness T§8: `partner start` refuses it like any type left out
        if reason is not None:
            result.left_out.append({"type": agent_type.name, "reason": reason})
            continue
        assert adapter is not None
        result.types[agent_type.name] = agent_type
        result.available.append({"type": agent_type.name, "harness": agent_type.harness, "model": agent_type.model,
                                 "effort": agent_type.effort,
                                 "fork": agent_type.harness == lead_harness and bool(adapter.partner_fork)})
    return result


# ---------------------------------------------------------------------- modes, prompt and context (T§6.2)

def choose_mode(partner_harness: str, lead_harness: str, adapter: Adapter, env: Mapping[str, str]
                ) -> tuple[str, Optional[str], Optional[str]]:
    """``(mode, mode_reason, session)``: fork from the lead's conversation when the partner's harness is the lead's,
    the adapter has a fork template and the lead's tools see its conversation id; brief mode otherwise."""
    if partner_harness != lead_harness:
        return "brief", "other harness", None
    if not adapter.partner_fork:
        return "brief", "no fork template", None
    session = env.get(adapter.session_env) if adapter.session_env else None
    if not session:
        return "brief", "no session id", None
    return "fork", None, session


def prompt_text(mode: str, context_path: Path, brief: str) -> str:
    """What the partner reads on its standard input: the preamble, the context file in brief mode, the brief."""
    pointer = messages.PARTNER_CONTEXT_POINTER.format(path=context_path) + "\n" if mode == "brief" else ""
    return messages.PARTNER_PREAMBLE + "\n" + pointer + messages.PARTNER_BRIEF_HEADING + brief


def context_text(data: Mapping[str, Any]) -> str:
    """The context file of brief mode, from ``kankan task``'s data: no test policy (the brief names the tests)."""
    none = messages.PARTNER_CONTEXT_NONE
    lines = [messages.PARTNER_CONTEXT_TITLE.format(short=data.get("short"), title=data.get("title")), "",
             str(data.get("url") or ""), "", messages.PARTNER_CONTEXT_DATA, "", messages.PARTNER_CONTEXT_DESC, "",
             str(data.get("desc") or none).strip(), "", messages.PARTNER_CONTEXT_FILES, ""]
    files = data.get("files") or []
    lines += [f"- {f.get('artifact')}: `{f.get('path')}`" for f in files] or [none]
    lines += ["", messages.PARTNER_CONTEXT_REVIEWS, ""]
    reviews = data.get("reviews") or []
    lines += [f"- review {r.get('n')} by {r.get('type')}: " + (f"`{r['path']}`" if r.get("path") else
                                                               str(r.get("status") or "no local copy"))
              for r in reviews] or [none]
    lines += ["", messages.PARTNER_CONTEXT_ATTACHMENTS, ""]
    found = data.get("attachments") or []
    lines += [f"- {a.get('name')} ({a.get('status')})" + (f": `{a['path']}`" if a.get("path") else
                                                         f": {a['url']}" if a.get("url") else "")
              for a in found] or [none]
    lines += ["", messages.PARTNER_CONTEXT_COMMENTS, ""]
    comments = data.get("comments") or []
    for comment in comments:
        lines += [f"### {comment.get('author')} ({comment.get('date')})", "", str(comment.get("text") or "").strip(),
                  ""]
    if not comments:
        lines.append(none)
    return "\n".join(lines).rstrip() + "\n"


# ---------------------------------------------------------------------- the command (T§5)

def _touch(ctx: AgentContext) -> None:
    """T§7: the time this `partner` command returns, which the lead's next request follows."""
    from kankan import instancestate
    now = time.time()
    instancestate.update_state(ctx.project.paths, ctx.instance, lambda state: setattr(state, "partner_command_at", now))


def _enabled(ctx: AgentContext, card: Any) -> bool:
    """The task's frozen choice (T§4), frozen here when no earlier command of the task did."""
    from kankan import agentcmds, checklists, instancestate
    options = {item: checklists.option(card, item, ctx.project.settings) for item in checklists.WORKFLOW_ITEMS}
    enabled = agentcmds.partners_enabled(ctx.task, ctx.phase, ctx.kind, options)
    task_id = ctx.task["id"]

    stored = [enabled]

    def put(state: Any) -> None:
        if state.task and state.task.get("id") == task_id and enabled is not None:
            stored[0] = state.task.setdefault("partners_enabled", enabled)  # the value frozen first wins
    instancestate.update_state(ctx.project.paths, ctx.instance, put)
    return bool(stored[0])


def _skipped(ctx: AgentContext) -> Optional[str]:
    """``partner list``'s ``skipped``: from the frozen choice, or, when no command of the task froze it yet, from a
    live read of the card (without the list and `HOLD` checks, so the lead can list its attempts under `HOLD`) that
    freezes it (T§4)."""
    from kankan import agentcmds
    from kankan.config_io import project_lock
    frozen = ctx.task.get("partners_enabled")
    if not isinstance(frozen, bool) and agentcmds.partners_enabled(ctx.task, ctx.phase, ctx.kind, {}) is not None:
        with project_lock(ctx.project.paths):
            card, _, _ = agentcmds.locked_card(ctx, check=False)
        frozen = _enabled(ctx, card)
    return messages.PARTNER_SKIPPED_REASON if frozen is False else None


def list_attempts(ctx: AgentContext) -> dict[str, Any]:
    """``kankan partner list``."""
    try:
        paths = ctx.project.paths
        skipped = _skipped(ctx)
        found = availability(ctx.project, ctx.instance, ctx.task["id"], ctx.lease.harness) if skipped is None \
            else Availability()
        settings = ctx.project.settings
        records = [summary(_settled(d, r)) for d, r in attempts(paths, ctx.instance, ctx.task["id"])]
        return {"available": found.available, "left_out": found.left_out, "skipped": skipped,
                "max_parallel": settings.get("partner_max_parallel"),
                "timeout_seconds": settings.get("partner_timeout_minutes") * 60, "attempts": records}
    finally:
        _touch(ctx)


def _brief(path: str) -> str:
    target = Path(path).expanduser()
    try:
        if not target.is_file() or target.stat().st_size > REPORT_LIMIT:
            raise OSError
        return target.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        raise KankanError(Status.USAGE_ERROR, messages.PARTNER_BRIEF_INVALID.format(path=path, limit=REPORT_LIMIT)) \
            from None


def partner_env(instance: str, task_id: str, n: int, directory: Path, env: Optional[Mapping[str, str]] = None
                ) -> dict[str, str]:
    """The partner's environment (T§6.3 step 2): the lead's, without the instance's variables, with ``KANKAN_PARTNER``
    and ``KANKAN_PARTNER_DIR``."""
    result = {key: value for key, value in (os.environ if env is None else env).items() if key not in INSTANCE_VARS}
    result[ENV_VAR] = f"{instance}/{task_id}/{n}"
    result[DIR_VAR] = str(directory)
    return result


def start(ctx: AgentContext, type_name: str, brief_path: str) -> dict[str, Any]:
    """``kankan partner start --type <type> --brief <file>`` (T§5): one attempt started."""
    from kankan import agentcmds, instances
    from kankan.adapters import load_adapter
    from kankan.config_io import project_lock
    try:
        project, paths, task_id = ctx.project, ctx.project.paths, str(ctx.task["id"])
        with project_lock(paths):
            card, _, _ = agentcmds.locked_card(ctx)  # live: in its list (``ineligible``), no `HOLD` (``on_hold``)
        if not _enabled(ctx, card):
            raise KankanError(Status.NEEDS_ACTION, messages.PARTNER_SKIPPED)
        found = availability(project, ctx.instance, task_id, ctx.lease.harness)
        agent_type = found.types.get(type_name)
        if agent_type is None:
            names = ", ".join(entry["type"] for entry in found.available) or messages.PARTNER_NONE_AVAILABLE
            raise KankanError(Status.USAGE_ERROR, messages.PARTNER_TYPE_UNAVAILABLE.format(type=type_name,
                                                                                         available=names))
        brief = _brief(brief_path)
        adapter = load_adapter(project.main_checkout, agent_type.harness)
        mode, reason, session = choose_mode(agent_type.harness, ctx.lease.harness, adapter, os.environ)
        # the context is read before the lock (it reads the board): every attempt has it, for a refused fork too
        data = agentcmds.task_data(project, ctx.state(), ctx.record, instance=ctx.instance, downloads=False)
        context = context_text(data)
        limit = int(project.settings.get("partner_max_parallel"))
        timeout = int(project.settings.get("partner_timeout_minutes")) * 60
        with partner_lock(paths, ctx.instance):
            instances.verify_owner(project, ctx.instance, ctx.session)
            if (ctx.state().task or {}).get("id") != task_id:
                raise KankanError(Status.NOT_OWNER, messages.AGENT_NOT_OWNER.format(task=task_id))
            current = attempts(paths, ctx.instance, task_id)
            running = [r for d, r in current if _settled(d, r).get("status") in ACTIVE]
            if len(running) >= limit:
                raise KankanError(Status.NEEDS_ACTION, messages.PARTNER_LIMIT.format(active=len(running), limit=limit))
            if any(r.get("type") == type_name and r.get("failure") in FAILURES_EXCLUDING for _, r in current):
                # an attempt of the type failed since the availability read: it is left out now
                names = ", ".join(entry["type"] for entry in found.available if entry["type"] != type_name)
                raise KankanError(Status.USAGE_ERROR, messages.PARTNER_TYPE_UNAVAILABLE.format(
                    type=type_name, available=names or messages.PARTNER_NONE_AVAILABLE))
            n = next_id(task_dir(paths, ctx.instance, task_id), current)
            directory = task_dir(paths, ctx.instance, task_id) / str(n)
            directory.mkdir(parents=True)
            (directory / "brief.md").write_text(brief, encoding="utf-8")
            (directory / "context.md").write_text(context, encoding="utf-8")
            (directory / "prompt.md").write_text(prompt_text(mode, directory / "context.md", brief), encoding="utf-8")
            now = time.time()
            record: dict[str, Any] = {
                "id": n, "task_id": task_id, "instance": ctx.instance, "card": ctx.card_id, "type": agent_type.name,
                "harness": agent_type.harness, "model": agent_type.model, "effort": agent_type.effort, "mode": mode,
                "mode_reason": reason, "session": session, "worktree": str(ctx.worktree), "directory": str(directory),
                "brief_sha256": hashlib.sha256(brief.encode()).hexdigest(), "started_at": now,
                "deadline": now + timeout, "runner": None, "status": "starting", "failure": None,
                "exit_code": None, "ended_at": None, "report": str(directory / "report.md")}
            atomic_write_json(directory / "attempt.json", record)
            record = _launch(directory, record, partner_env(ctx.instance, task_id, n, directory),
                             ctx.worktree)
        ctx.log("partner_started", id=n, type=agent_type.name, mode=record.get("mode"),
                mode_reason=record.get("mode_reason"))
        if record.get("status") == "failed":
            raise KankanError(Status.NEEDS_ACTION, messages.PARTNER_LAUNCH_FAILED.format(
                id=n, reason=record.get("failure")), summary(record))
        return {"id": n, "mode": record.get("mode"), "report": record["report"], "deadline": record["deadline"]}
    finally:
        _touch(ctx)


def _launch(directory: Path, record: dict[str, Any], env: Mapping[str, str], worktree: Path) -> dict[str, Any]:
    """Spawn the runner in a session of its own and wait for its handshake (the caller holds the partner lock)."""
    log = open(directory / "runner.log", "ab")
    try:
        process = subprocess.Popen(build.command("partner-run", str(directory)), cwd=str(worktree), env=dict(env),
                                   stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True,
                                   close_fds=True)
    except OSError as err:
        return change_attempt(directory, lambda r: _finish(r, "failed", failure="launch_failed",
                                                           error=str(err)[:300])) or record
    finally:
        log.close()
    deadline = time.monotonic() + START_HANDSHAKE_SECONDS
    while time.monotonic() < deadline:
        current = read_attempt(directory) or record
        if current.get("status") != "starting":
            return current
        if process.poll() is not None:
            break
        time.sleep(0.05)
    procutil.terminate_session(process.pid, set(), grace=KILL_GRACE)
    late = read_attempt(directory)
    if late is not None and late.get("runner") is not None:
        end_members(late)  # a runner that claimed the attempt after the last read may have started a tool already
    process.poll()
    # a handshake published after the last read lost the race: the session is ended, so the attempt failed
    return change_attempt(directory, lambda r: r.get("status") in ACTIVE
                          and _finish(r, "failed", failure="launch_failed")) or record


def wait_seconds(project: Project, instance: str, adapter: Adapter, now: Optional[float] = None) -> float:
    """T§7: until shortly before the lead's cache expires, at most ``PARTNER_WAIT_MAX``. An exact expiry is used as
    reported; an estimate counts from the later of the last turn end and the last returned `partner` command."""
    from kankan import instancestate, promptcache
    now = time.time() if now is None else now
    expiry, exact = promptcache.expiry(project, instance, adapter)
    if not exact:
        state = instancestate.load_state(project.paths, instance)
        bases = [float(x) for x in (state.turn_ended_at, state.partner_command_at) if x is not None]
        expiry = max(bases) + promptcache.lifetime_seconds(adapter) if bases else None
    if expiry is None:
        return PARTNER_WAIT_MAX
    return max(0.0, min(PARTNER_WAIT_MAX, expiry - now - PARTNER_WAIT_MARGIN))


def _attention(ctx: AgentContext) -> Optional[str]:
    from kankan import instancestate
    from kankan.boardreader import max_age
    if instancestate.load_state(ctx.project.paths, ctx.instance).suspend_requested:
        return "suspend"
    card = ctx.project.board.card(ctx.card_id, max_age(HOLD_READ_SECONDS))
    if card is not None and ctx.project.cfg.labels.get("hold") in card.label_ids:
        return "hold"
    return None


def wait(ctx: AgentContext, ids: Sequence[int] = (), *, sleep: Callable[[float], None] = time.sleep
         ) -> dict[str, Any]:
    """``kankan partner wait [--id <n>…]`` (T§7): until a watched attempt ends, ``wait_seconds`` pass, or the card
    needs attention (`HOLD`, a suspension request)."""
    from kankan import instances
    from kankan.adapters import load_adapter
    try:
        paths, task_id = ctx.project.paths, str(ctx.task["id"])
        known = {int(r["id"]) for _, r in attempts(paths, ctx.instance, task_id)}
        unknown = [n for n in ids if n not in known]
        if unknown:
            raise KankanError(Status.USAGE_ERROR, messages.PARTNER_NO_SUCH.format(ids=", ".join(map(str, unknown))))
        watched = set(ids) or set(active(paths, ctx.instance, task_id))
        seconds = wait_seconds(ctx.project, ctx.instance, load_adapter(ctx.project.main_checkout, ctx.lease.harness))
        end = time.monotonic() + seconds
        ended: list[int] = []
        attention: Optional[str] = None
        next_hold = 0.0
        while True:
            instances.verify_owner(ctx.project, ctx.instance, ctx.session)
            current = {int(r["id"]): _settled(d, r) for d, r in attempts(paths, ctx.instance, task_id)}
            # an attempt whose record went (its task ended meanwhile) has ended too
            ended = sorted(n for n in watched if current.get(n, {"status": "lost"}).get("status") in FINAL)
            if ended or not watched:
                break
            if time.monotonic() >= next_hold:
                attention = _attention(ctx)
                next_hold = time.monotonic() + HOLD_READ_SECONDS
                if attention is not None:
                    break
            if time.monotonic() >= end:
                break
            sleep(POLL_SECONDS)
        records = [summary(r) for _, r in attempts(paths, ctx.instance, task_id)]
        return {"attempts": records, "ended": ended, "wait_seconds": round(seconds), "attention": attention}
    finally:
        _touch(ctx)


def stop(ctx: AgentContext, ids: Sequence[int] = (), every: bool = False) -> dict[str, Any]:
    """``kankan partner stop --id <n>… | --all`` (T§6.4)."""
    try:
        if not ids and not every:
            raise KankanError(Status.USAGE_ERROR, messages.PARTNER_STOP_USAGE)
        task_id = str(ctx.task["id"])
        known = {int(r["id"]) for _, r in attempts(ctx.project.paths, ctx.instance, task_id)}
        unknown = [n for n in ids if n not in known]
        if unknown:
            raise KankanError(Status.USAGE_ERROR, messages.PARTNER_NO_SUCH.format(ids=", ".join(map(str, unknown))))
        end_attempts(ctx.project.paths, ctx.instance, task_id, None if every else list(ids))
        records = [summary(r) for _, r in attempts(ctx.project.paths, ctx.instance, task_id)
                   if every or int(r["id"]) in ids]
        return {"attempts": records}
    finally:
        _touch(ctx)


# ---------------------------------------------------------------------- ending attempts (T§6.4)

def end_attempts(paths: Paths, instance: str, task_id: Optional[str] = None, ids: Optional[Sequence[int]] = None,
                 ) -> dict[int, str]:
    """End the active attempts of an instance (of one task, or all; only ``ids`` when given): each marked ``stopping``,
    its runner sent ``SIGTERM``, then whatever is left of its session ended, and the record made ``stopped`` (``lost``
    when nothing was left). The records stay. Returns the final status of each attempt ended."""
    result: dict[int, str] = {}
    folder = instance_dir(paths, instance)
    with partner_lock(paths, instance):
        if task_id is not None:
            tasks = [task_id]
        else:
            tasks = [d.name for d in _entries(folder) if d.is_dir()]
        for task in tasks:
            for directory, record in attempts(paths, instance, task):
                if record.get("status") not in ACTIVE or (ids is not None and int(record["id"]) not in ids):
                    continue
                result[int(record["id"])] = _end_one(paths, instance, directory, record)
    return result


def _end_one(paths: Paths, instance: str, directory: Path, record: dict[str, Any]) -> str:
    runner = record.get("runner") if isinstance(record.get("runner"), Mapping) else None
    if not members(record):
        final = change_attempt(directory, lambda r: _finish(r, "lost")) or record
        return str(final.get("status"))
    change_attempt(directory, lambda r: r.update(status="stopping") is None)
    if runner is not None and isinstance(runner.get("pid"), int):
        # the runner drains the attempt's processes and records `stopped` itself; whatever it leaves is ended here
        procutil.signal_pinned(runner["pid"], runner.get("start"), signal.SIGTERM)
        deadline = time.monotonic() + RUNNER_STOP_SECONDS
        while time.monotonic() < deadline and procutil.alive(runner["pid"], runner.get("start")):
            time.sleep(0.05)
    end_members(record)
    final = change_attempt(directory, lambda r: _finish(r, "stopped")) or record
    auditlog.append(paths, "partner_ended", instance=instance, card=record.get("card"), id=record.get("id"),
                    status=final.get("status"), failure=final.get("failure"),
                    seconds=round(time.time() - float(record.get("started_at") or time.time())))
    return str(final.get("status"))


def remove_task(paths: Paths, instance: str, task_id: str) -> None:
    """The task's directory deleted once its attempts ended (``end_task``, a retired reassignment)."""
    shutil.rmtree(task_dir(paths, instance, task_id), ignore_errors=True)


def end_other_tasks(paths: Paths, instance: str, keep: Optional[str]) -> None:
    """A restarted launcher (T§6.4): the attempts of every task but ``keep`` ended and their directories deleted."""
    folder = instance_dir(paths, instance)
    for task in _entries(folder):
        if task.is_dir() and task.name != keep:
            end_attempts(paths, instance, task.name)
            remove_task(paths, instance, task.name)


def remove_orphans(paths: Paths, existing: Sequence[str]) -> list[str]:
    """``reconcile --fix`` and ``destroy`` (T§6.4): the attempts of instances that no longer exist ended and their
    directories deleted. Returns the instances cleaned."""
    cleaned = []
    base = root(paths)
    for folder in _entries(base):
        if folder.is_dir() and folder.name not in existing:
            end_attempts(paths, folder.name)
            with partner_lock(paths, folder.name):  # the lock file stays: a waiter on it must keep the same lock
                shutil.rmtree(folder, ignore_errors=True)
            cleaned.append(folder.name)
    return cleaned


# ---------------------------------------------------------------------- the runner (T§6.3)

class _Stop:
    requested = False


def run(directory_arg: str, cwd: Optional[str] = None) -> int:
    """``kankan partner-run <attempt dir>``: run the partner of a ``starting`` attempt to its end. Exit 0 once the final
    status is recorded; ``usage_error`` for a directory that is not a managed attempt waiting for its runner."""
    from kankan.config import Paths as PathsClass
    directory = Path(directory_arg).resolve()
    try:
        paths = PathsClass.discover(cwd or os.getcwd(), raw={})
    except KankanError:
        paths = None
    record = read_attempt(directory)
    if paths is None or record is None or directory.parent.parent.parent != root(paths).resolve() \
            or not directory.name.isdigit() or record.get("status") != "starting" or record.get("runner") is not None:
        raise KankanError(Status.USAGE_ERROR, messages.PARTNER_RUN_REFUSED.format(path=directory_arg))
    me = os.getpid()
    identity = {"pid": me, "start": procutil.start_time(me), "sid": os.getsid(0), "boot_id": procutil.boot_id()}
    record = change_attempt(directory, lambda r: r.get("status") == "starting" and r.get("runner") is None
                            and r.update(runner=identity, status="running") is None) or record
    if record.get("status") != "running" or record.get("runner") != identity:
        return 1  # the start gave up on this runner meanwhile
    stop = _Stop()
    signal.signal(signal.SIGTERM, lambda *_: setattr(stop, "requested", True))
    outcome = _run_partner(paths, directory, record, stop)
    final = change_attempt(directory, lambda r: _finish(r, **outcome)) or record
    auditlog.append(paths, "partner_ended", instance=record.get("instance"), card=record.get("card"),
                    id=record.get("id"), status=final.get("status"), failure=final.get("failure"),
                    seconds=round(time.time() - float(record.get("started_at") or time.time())))
    return 0


def _drain(record: Mapping[str, Any]) -> None:
    """Every other process of the attempt ended (T§6.3 step 4): of the runner's session, and the tool calls the partner
    ran in sessions of their own."""
    end_members(record, exclude=(os.getpid(),))


def _run_partner(paths: Paths, directory: Path, record: dict[str, Any], stop: _Stop) -> dict[str, Any]:
    """Run the partner (a fork refused at start falls back to brief mode once); the fields of its final status."""
    from kankan.adapters import expand, load_adapter, partner_failure
    adapter = load_adapter(paths.repo, str(record["harness"]))
    mode = str(record.get("mode"))
    output, report = directory / "output.log", directory / "report.md"
    while True:
        template = adapter.partner_fork if mode == "fork" else adapter.partner
        argv = expand(template, model=str(record["model"]), effort=str(record["effort"]),
                      session=str(record.get("session") or ""), report=str(report))
        began = time.monotonic()
        try:
            with open(directory / "prompt.md", "rb") as stdin, open(output, "wb") as stdout:
                child = subprocess.Popen(argv, cwd=str(record["worktree"]), stdin=stdin, stdout=stdout,
                                         stderr=subprocess.STDOUT, env=dict(os.environ))
        except OSError as err:
            return {"status": "failed", "failure": "launch_failed", "error": str(err)[:300]}
        status: Optional[str] = None
        while child.poll() is None:
            if stop.requested:
                status = "stopped"
            elif time.time() >= float((read_attempt(directory) or record)["deadline"]):
                status = "timeout"
            if status is not None:
                _drain(record)
                child.wait()
                break
            time.sleep(RUNNER_POLL_SECONDS)
        fast = time.monotonic() - began < FORK_START_SECONDS  # measured at the exit, before the drain
        _drain(record)
        code = child.returncode
        # a fork refused at start (an unknown session, a thread not loaded) prints its own diagnostic: a fast failure
        # is taken for a refusal unless it is a usage limit or a logout, which no other mode would escape
        if status is None and mode == "fork" and code != 0 and fast and not stop.requested \
                and partner_failure(adapter, _tail(output)) is None:
            mode = "brief"
            brief = (directory / "brief.md").read_text(encoding="utf-8")
            (directory / "prompt.md").write_text(prompt_text(mode, directory / "context.md", brief), encoding="utf-8")
            change_attempt(directory, lambda r: r.update(mode="brief", mode_reason="fork refused") is None)
            continue
        break
    if "{report}" not in " ".join(template) or not report.is_file():
        _copy_report(output, report)
    if status is not None:
        return {"status": status, "exit_code": code}
    if code == 0:
        return {"status": "done", "exit_code": code}
    return {"status": "failed", "exit_code": code, "failure": partner_failure(adapter, _tail(output)) or "exit"}


def _tail(output: Path) -> str:
    try:
        return output.read_bytes()[-REPORT_LIMIT:].decode("utf-8", "replace")
    except OSError:
        return ""


def _copy_report(output: Path, report: Path) -> None:
    """T§6.3 step 6: the end of the partner's output is its report."""
    try:
        data = output.read_bytes()[-REPORT_LIMIT:]
    except OSError:
        data = b""
    report.write_bytes(data)
