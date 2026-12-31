"""Partners of strong-weak collaboration in implementation, review and integration (strong-weak T§5–§9, partner-tests
T§1): the attempts a phase agent (the lead)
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
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Iterator, Mapping, Optional, Sequence

from kankan import auditlog, build, messages, procutil
from kankan.adapters import program
from kankan.config_io import atomic_write_json, file_lock, read_json
from kankan.errors import KankanError, Status
from kankan.tokenusage import SESSION_STORES as SESSION_STORES, resolve_store as resolve_store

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
SESSION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
RESUME_REFUSALS = ("no conversation found with session id", "no rollout found for thread",
                   "thread/resume failed", "no session found matching", "conversation not found")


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


def summary(record: Mapping[str, Any], eligibility: tuple[bool, Optional[str]] = (False, None)) -> dict[str, Any]:
    """What ``partner list``, ``wait`` and ``stop`` report of an attempt."""
    result = {key: record.get(key) for key in ("id", "type", "mode", "mode_reason", "status", "failure", "exit_code",
                                             "started_at", "deadline", "ended_at", "report", "continues")}
    result["can_continue"], result["continue_reason"] = eligibility
    return result


# ---------------------------------------------------------------------- liveness (T§6.4)

def session_members(record: Mapping[str, Any]) -> list[int]:
    """The processes left in the session of the attempt's runner (``procutil.detached_session``)."""
    return procutil.detached_session(record.get("runner"))


def members(record: Mapping[str, Any]) -> list[int]:
    """Every process left of the attempt (T§6.4): its session's, and those carrying its ``KANKAN_PARTNER_DIR`` in their
    environment, which the harnesses pass to the tool calls they run in sessions of their own."""
    return procutil.detached_members(record.get("runner"), _marker(record))


def _marker(record: Mapping[str, Any]) -> Optional[str]:
    """The ``KANKAN_PARTNER_DIR=<attempt dir>`` entry of the attempt's processes (the instance and task id alone may
    repeat in another project), when the record names it."""
    directory = record.get("directory")
    return f"{DIR_VAR}={directory}" if directory else None


def end_members(record: Mapping[str, Any], exclude: Sequence[int] = ()) -> list[int]:
    """End every process of the attempt but ``exclude`` (``SIGTERM``, the grace, ``SIGKILL``); returns survivors."""
    return procutil.drain(lambda: [pid for pid in members(record) if pid not in exclude], DRAIN_ROUNDS, KILL_GRACE)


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


def instances_with_sessions(paths: Paths) -> list[str]:
    """Include finished attempts, and the conversations of a team review loop, when an immediate stop inventories work
    left to clean up."""
    from kankan import reviewloop
    found = {instance for instance, directory, record in every_attempt(paths)
             if program(str(record.get("harness"))) in (*SESSION_STORES, "agy") and not record.get("session_deleted")
             and (session_ids(directory, record)
                  or (program(str(record.get("harness"))) == "agy" and record.get("session_store")))}
    found.update(folder.name for folder in _entries(root(paths))
                 if any(reviewloop.has_sessions(task) for task in _entries(folder)))
    return sorted(found)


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
    adapters: dict[str, Adapter] = field(default_factory=dict)
    path: Optional[str] = None


def availability(project: Project, instance: str, task_id: str, lead_harness: str) -> Availability:
    """The partner types in force on `Partner Agents` that this task may use, and the others with their reason."""
    from kankan import boardsettings, globalcommands, instances, login, reserve as reserves
    from kankan.adapters import load_adapter
    from kankan.model_catalog import is_free
    excluded = {str(record.get("type")): FAILURES_EXCLUDING[str(record.get("failure"))]
                for _, record in attempts(project.paths, instance, task_id)
                if record.get("failure") in FAILURES_EXCLUDING}
    path = instances.agent_path(project.paths)
    result = Availability(path=path)
    limits = boardsettings.limit_blocks(project)
    logged_out = login.harnesses_out(project.paths)
    paused = globalcommands.paused(project)
    reserved = reserves.left_out(project)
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
        if agent_type.harness in paused:
            reason = messages.PARTNER_PAUSED  # global-pause T§5: `partner start` and `partner continue` refuse it
        if reason is None and agent_type.name in excluded:
            reason = excluded[agent_type.name]
        if reason is None and boardsettings.cost_refused(project, boardsettings.PARTNERS, agent_type):
            reason = "no longer free"  # devin-harness T§8: `partner start` refuses it like any type left out
        if reason is None and agent_type.harness in reserved:
            assert adapter is not None
            if not is_free({agent_type.harness: adapter}, agent_type):
                reason = reserved[agent_type.harness]  # usage-reserve T§7: the last test
        if reason is not None:
            result.left_out.append({"type": agent_type.name, "reason": reason})
            continue
        assert adapter is not None
        result.types[agent_type.name] = agent_type
        result.adapters[agent_type.harness] = adapter
        result.available.append({"type": agent_type.name, "harness": agent_type.harness, "model": agent_type.model,
                                 "effort": agent_type.effort, "can_continue": bool(adapter.partner_continue),
                                 "fork": agent_type.harness == lead_harness and bool(adapter.partner_fork)})
    return result


def _excluded_types(records: Sequence[Mapping[str, Any]]) -> set[str]:
    return {str(r["type"]) for r in records if r.get("failure") in FAILURES_EXCLUDING}


def continuability(records: Sequence[Mapping[str, Any]], found: Availability
                   ) -> dict[int, tuple[bool, Optional[str]]]:
    """Eligibility from one task snapshot. A continuation inherits the root of its earlier parent."""
    roots: dict[int, int] = {}
    chains: dict[int, list[Mapping[str, Any]]] = {}
    for r in sorted(records, key=lambda record: int(record["id"])):
        n = int(r["id"])
        parent = r.get("continues")
        root_id = roots.get(parent, n) if isinstance(parent, int) else n
        roots[n] = root_id
        chains.setdefault(root_id, []).append(r)
    excluded = _excluded_types(records)
    result: dict[int, tuple[bool, Optional[str]]] = {}
    for chain in chains.values():
        running = any(r.get("status") in ACTIVE for r in chain)
        refused = any(r.get("failure") == "resume_refused" for r in chain)
        latest = int(chain[-1]["id"])
        for r in chain:
            n = int(r["id"])
            name, harness = str(r.get("type")), str(r.get("harness"))
            agent_type = found.types.get(name)
            adapter = found.adapters.get(harness)
            template = adapter.partner_continue if adapter else []
            reason: Optional[str] = None
            if running:
                reason = "active"
            elif r.get("status") == "lost":
                reason = "lost"
            elif refused:
                reason = "resume refused"
            elif agent_type is None or name in excluded or adapter is None \
                    or (agent_type.harness, agent_type.model, agent_type.effort) != (harness, r.get("model"), r.get("effort")) \
                    or (template and shutil.which(template[0], path=found.path) is None):
                reason = "type unavailable"
            elif not template or not owned_session(r, r.get("partner_session")) or r.get("session_deleted"):
                reason = "session not kept"
            elif n != latest:
                reason = f"superseded by {latest}"
            elif _has_live_partner(r):
                reason = "active"
            result[n] = (reason is None, reason)
    return result


def _summaries(records: Sequence[Mapping[str, Any]], found: Availability) -> list[dict[str, Any]]:
    eligible = continuability(records, found)
    return [summary(r, eligible[int(r["id"])]) for r in records]


def _has_live_partner(record: Mapping[str, Any]) -> bool:
    # The runner can still be writing its final audit entry after it has drained the harness.
    runner = record.get("runner")
    pid = runner.get("pid") if isinstance(runner, Mapping) else None
    return any(member != pid for member in members(record))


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


def continue_prompt_text(brief: str) -> str:
    return messages.PARTNER_CONTINUE_PREAMBLE + "\n" + messages.PARTNER_BRIEF_HEADING + brief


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
    return (messages.PARTNER_SKIPPED_REASON.format(item=messages.partner_skip_item(ctx.phase))
            if frozen is False else None)


def list_attempts(ctx: AgentContext) -> dict[str, Any]:
    """``kankan partner list``."""
    try:
        paths = ctx.project.paths
        skipped = _skipped(ctx)
        found = availability(ctx.project, ctx.instance, ctx.task["id"], ctx.lease.harness) if skipped is None \
            else Availability()
        settings = ctx.project.settings
        records = [_settled(d, r) for d, r in attempts(paths, ctx.instance, ctx.task["id"])]
        return {"available": found.available, "left_out": found.left_out, "skipped": skipped,
                "max_parallel": settings.get("partner_max_parallel"),
                "timeout_seconds": settings.get("partner_timeout_minutes") * 60,
                "attempts": _summaries(records, found)}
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


def check_start_owner(ctx: AgentContext, task_id: str, folder: Path) -> None:
    from kankan import instances
    instances.verify_owner(ctx.project, ctx.instance, ctx.session)
    if (ctx.state().task or {}).get("id") != task_id or (folder / ".ended").is_file():
        raise KankanError(Status.NOT_OWNER, messages.AGENT_NOT_OWNER.format(task=task_id))


def _check_parallel(ctx: AgentContext, records: Sequence[Mapping[str, Any]]) -> None:
    limit = int(ctx.project.settings.get("partner_max_parallel"))
    running = sum(r.get("status") in ACTIVE for r in records)
    if running >= limit:
        raise KankanError(Status.NEEDS_ACTION, messages.PARTNER_LIMIT.format(active=running, limit=limit))


def _new_record(ctx: AgentContext, n: int, directory: Path, agent_type: AgentType, brief: str,
                **session_fields: Any) -> dict[str, Any]:
    from kankan import costs
    now = time.time()
    timeout = int(ctx.project.settings.get("partner_timeout_minutes")) * 60
    return {
        "id": n, "task_id": str(ctx.task["id"]), "instance": ctx.instance, "card": ctx.card_id,
        "row": costs.row_of(ctx.kind, ctx.phase),
        "type": agent_type.name, "harness": agent_type.harness, "model": agent_type.model, "effort": agent_type.effort,
        "worktree": str(ctx.worktree), "directory": str(directory),
        "brief_sha256": hashlib.sha256(brief.encode()).hexdigest(), "started_at": now, "deadline": now + timeout,
        "runner": None, "status": "starting", "failure": None, "exit_code": None, "ended_at": None,
        "report": str(directory / "report.md"), "continues": None, "partner_session": None, "session_store": None,
        "abandoned_sessions": [], "session_deleted": False, **session_fields,
    }


def _publish(ctx: AgentContext, directory: Path, record: dict[str, Any]) -> None:
    """Write the new attempt, and note it in the card's token counts (card-cost T§4)."""
    from kankan import costs
    atomic_write_json(directory / "attempt.json", record)
    costs.guard(ctx.project.paths, "start_attempt", ctx.card_id, costs.start_attempt, ctx.project.paths, record,
                ctx.short)


def start(ctx: AgentContext, type_name: str, brief_path: str) -> dict[str, Any]:
    """``kankan partner start --type <type> --brief <file>`` (T§5): one attempt started."""
    from kankan import agentcmds
    from kankan.config_io import project_lock
    try:
        project, paths, task_id = ctx.project, ctx.project.paths, str(ctx.task["id"])
        with project_lock(paths):
            card, _, _ = agentcmds.locked_card(ctx)  # live: in its list (``ineligible``), no `HOLD` (``on_hold``)
        if not _enabled(ctx, card):
            raise KankanError(Status.NEEDS_ACTION,
                             messages.PARTNER_SKIPPED.format(item=messages.partner_skip_item(ctx.phase)))
        found = availability(project, ctx.instance, task_id, ctx.lease.harness)
        agent_type = found.types.get(type_name)
        if agent_type is None:
            names = ", ".join(entry["type"] for entry in found.available) or messages.PARTNER_NONE_AVAILABLE
            raise KankanError(Status.USAGE_ERROR, messages.PARTNER_TYPE_UNAVAILABLE.format(type=type_name,
                                                                                         available=names))
        brief = _brief(brief_path)
        adapter = found.adapters[agent_type.harness]
        mode, reason, session = choose_mode(agent_type.harness, ctx.lease.harness, adapter, os.environ)
        # the context is read before the lock (it reads the board): every attempt has it, for a refused fork too
        data = agentcmds.task_data(project, ctx.state(), ctx.record, instance=ctx.instance, downloads=False)
        context = context_text(data)
        folder = task_dir(paths, ctx.instance, task_id)
        with partner_lock(paths, ctx.instance):
            check_start_owner(ctx, task_id, folder)
            current = [(d, _settled(d, r)) for d, r in attempts(paths, ctx.instance, task_id)]
            records = [r for _, r in current]
            _check_parallel(ctx, records)
            if type_name in _excluded_types(records):
                # an attempt of the type failed since the availability read: it is left out now
                names = ", ".join(entry["type"] for entry in found.available if entry["type"] != type_name)
                raise KankanError(Status.USAGE_ERROR, messages.PARTNER_TYPE_UNAVAILABLE.format(
                    type=type_name, available=names or messages.PARTNER_NONE_AVAILABLE))
            n = next_id(folder, current)
            directory = folder / str(n)
            directory.mkdir(parents=True)
            (directory / "brief.md").write_text(brief, encoding="utf-8")
            (directory / "context.md").write_text(context, encoding="utf-8")
            (directory / "prompt.md").write_text(prompt_text(mode, directory / "context.md", brief), encoding="utf-8")
            lead_session = os.environ.get(adapter.session_env) if adapter.session_env else None
            record = _new_record(ctx, n, directory, agent_type, brief, mode=mode, mode_reason=reason,
                                 session=session, lead_session=lead_session)
            _publish(ctx, directory, record)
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


def continue_attempt(ctx: AgentContext, parent_id: int, brief_path: str) -> dict[str, Any]:
    """Resume the latest eligible attempt of a chain in the same partner session."""
    from kankan import agentcmds
    from kankan.config_io import project_lock
    try:
        project, paths, task_id = ctx.project, ctx.project.paths, str(ctx.task["id"])
        with project_lock(paths):
            card, _, _ = agentcmds.locked_card(ctx)
        if not _enabled(ctx, card):
            raise KankanError(Status.NEEDS_ACTION,
                             messages.PARTNER_SKIPPED.format(item=messages.partner_skip_item(ctx.phase)))
        brief = _brief(brief_path)
        missing = messages.PARTNER_NO_SUCH.format(ids=parent_id)
        if not any(r["id"] == parent_id for _, r in attempts(paths, ctx.instance, task_id)):
            raise KankanError(Status.USAGE_ERROR, missing)
        found = availability(project, ctx.instance, task_id, ctx.lease.harness)
        folder = task_dir(paths, ctx.instance, task_id)
        with partner_lock(paths, ctx.instance):
            check_start_owner(ctx, task_id, folder)
            current = [(d, _settled(d, r)) for d, r in attempts(paths, ctx.instance, task_id)]
            records = [r for _, r in current]
            parent = next((r for r in records if r["id"] == parent_id), None)
            if parent is None:
                raise KankanError(Status.USAGE_ERROR, missing)
            eligible, reason = continuability(records, found)[parent_id]
            if not eligible:
                raise KankanError(Status.NEEDS_ACTION, messages.PARTNER_CONTINUE_REFUSED.format(
                    id=parent_id, type=parent["type"], reason=reason))
            _check_parallel(ctx, records)
            agent_type = found.types[parent["type"]]
            template = found.adapters[agent_type.harness].partner_continue
            n = next_id(folder, current)
            directory = folder / str(n)
            directory.mkdir(parents=True)
            (directory / "brief.md").write_text(brief, encoding="utf-8")
            (directory / "prompt.md").write_text(continue_prompt_text(brief), encoding="utf-8")
            session = parent["partner_session"]
            record = _new_record(ctx, n, directory, agent_type, brief, mode="continue", mode_reason=None,
                                 continues=parent_id, session=session, lead_session=_lead_session(parent),
                                 partner_session=None if has_placeholder(template, "export") else session,
                                 session_store=parent.get("session_store"))
            _publish(ctx, directory, record)
            record = _launch(directory, record, partner_env(ctx.instance, task_id, n, directory), ctx.worktree)
        ctx.log("partner_started", id=n, type=agent_type.name, mode="continue", continues=parent_id)
        if record.get("failure") == "launch_failed":
            raise KankanError(Status.NEEDS_ACTION, messages.PARTNER_LAUNCH_FAILED.format(
                id=n, reason=record["failure"]), summary(record, (False, "type unavailable")))
        return {"id": n, "continues": parent_id, "mode": "continue", "report": record["report"],
                "deadline": record["deadline"]}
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
        found = availability(ctx.project, ctx.instance, task_id, ctx.lease.harness) \
            if current and _skipped(ctx) is None else Availability()
        return {"attempts": _summaries(list(current.values()), found), "ended": ended,
                "wait_seconds": round(seconds), "attention": attention}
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
        records = [_settled(d, r) for d, r in attempts(ctx.project.paths, ctx.instance, task_id)]
        found = availability(ctx.project, ctx.instance, task_id, ctx.lease.harness) \
            if records and _skipped(ctx) is None else Availability()
        return {"attempts": [r for r in _summaries(records, found) if every or int(r["id"]) in ids]}
    finally:
        _touch(ctx)


# ---------------------------------------------------------------------- ending attempts (T§6.4)

def end_attempts(paths: Paths, instance: str, task_id: Optional[str] = None, ids: Optional[Sequence[int]] = None,
                 *, delete_sessions: bool = False) -> dict[int, str]:
    """End the active attempts of an instance (of one task, or all; only ``ids`` when given): each marked ``stopping``,
    its runner sent ``SIGTERM``, then whatever is left of its session ended, and the record made ``stopped`` (``lost``
    when nothing was left). Whole-task teardown fences new attempts and cleans up transcripts. The records stay."""
    from kankan import instancestate
    result: dict[int, str] = {}
    folder = instance_dir(paths, instance)
    teardown = delete_sessions and ids is None
    with partner_lock(paths, instance):
        if task_id is not None:
            tasks = [task_id]
        else:
            tasks = [d.name for d in _entries(folder) if d.is_dir()]
            if teardown:
                # The lead may be about to start its very first partner and have no task directory yet.
                try:
                    current = (instancestate.load_state(paths, instance).task or {}).get("id")
                except (ValueError, KankanError):
                    current = None
                if isinstance(current, str) and current not in tasks:
                    tasks.append(current)
        for task in tasks:
            result.update(_end_task_attempts(paths, instance, task, ids, teardown))
            if teardown:
                delete_task_sessions(paths, instance, task)
    return result


def _end_task_attempts(paths: Paths, instance: str, task_id: str, ids: Optional[Sequence[int]],
                       teardown: bool) -> dict[int, str]:
    """Called under the partner lock, so the fence and the last process stop precede any new attempt."""
    if teardown:
        folder = task_dir(paths, instance, task_id)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / ".ended").touch()
    result = {}
    for directory, record in attempts(paths, instance, task_id):
        if ids is not None and int(record["id"]) not in ids:
            continue
        if record.get("status") in ACTIVE:
            result[int(record["id"])] = _end_one(paths, instance, directory, record)
        elif teardown:
            end_members(record)
    return result


def reopen_task(paths: Paths, instance: str, task_id: str) -> None:
    """Re-enable new starts after a lead process is replaced within the same task."""
    from kankan import instancestate, reviewloop
    with partner_lock(paths, instance):
        state = instancestate.load_state(paths, instance)
        if not state.stop_requested and (state.task or {}).get("id") == task_id:
            fence = task_dir(paths, instance, task_id) / ".ended"
            if fence.is_file():
                # a conversation of the team review loop that stays is retried at the task's end (teamreview-loop T§6)
                reviewloop.delete_sessions(paths, task_dir(paths, instance, task_id))
                if _delete_attempt_sessions(paths, instance, task_id):
                    fence.unlink()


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


def delete_session(harness: str, partner_session: str, worktree: str, *,
                   lead_session: Optional[str] = None, session_store: Optional[str] = None,
                   env: Optional[Mapping[str, str]] = None) -> bool:
    """Delete a recorded Claude transcript or Codex rollout, or leave it for a later retry on I/O failure."""
    if not owned_session({"lead_session": lead_session}, partner_session):
        return False
    try:
        store = Path(session_store) if session_store else \
            resolve_store(harness, os.environ if env is None else env, worktree)
        if store is not None and store != store.resolve():
            return False
        if program(harness) == "agy":
            from kankan import tokenusage
            store = Path(session_store) if session_store else tokenusage.store("agy", os.environ if env is None else env, worktree)
            if store is None or store.resolve() != store or store.parts[-2:] != (".gemini", "antigravity-cli"):
                return False
            target = store / "conversations" / f"{partner_session}.db"
            if target.resolve() != target:
                return False
            child_env = dict(os.environ if env is None else env)
            child_env["HOME"] = str(store.parent.parent)
            result = subprocess.run(["agy", "conversations", "clean", "--yes", partner_session], env=child_env,
                                    timeout=15, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return result.returncode == 0 and not target.exists()
        if harness == "claude" and store is not None:
            if not worktree:
                return False
            projects = store / "projects"
            project = projects / re.sub(r"[^A-Za-z0-9-]", "-", worktree)
            transcript = project / f"{partner_session}.jsonl"
            subagents = project / partner_session
            if project.resolve() != project or not all(
                    target.resolve() == target and not target.is_symlink()
                    for target in (transcript, subagents)):
                return False
            transcript.unlink(missing_ok=True)
            try:
                shutil.rmtree(subagents)
            except FileNotFoundError:
                pass
        elif harness == "codex" and store is not None:
            sessions = store / "sessions"
            if sessions.resolve() != sessions:
                return False
            try:
                sessions.stat()
            except FileNotFoundError:
                return True
            rollout = re.compile(r"rollout-\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2}-"
                                 + re.escape(partner_session) + r"\.jsonl")
            errors: list[OSError] = []
            for folder, _, files in os.walk(sessions, onerror=errors.append):
                for name in files:
                    if not rollout.fullmatch(name):
                        continue
                    target = Path(folder) / name
                    try:
                        if stat.S_ISREG(target.lstat().st_mode) and target.resolve() == target:
                            target.unlink()
                    except FileNotFoundError:
                        pass
            if errors:
                return False
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired):
        return False
    return True  # Devin's hidden sessions cannot be deleted with its CLI.


def session_ids(directory: Path, record: Mapping[str, Any]) -> set[str]:
    session = record.get("partner_session")
    if session is None and record.get("harness") == "codex" and record.get("session_store"):
        # A hard-killed runner may have written the event before it could record the id.
        session = extract_codex_thread_id(directory / "output.log")
    if session is None and program(str(record.get("harness"))) == "agy" and record.get("session_store"):
        from kankan import agy_stream
        session = agy_stream.extract_conversation_id(directory / "output.log", strict=True)
    candidates = [session, *(record.get("abandoned_sessions") or [])]
    return {sid for sid in candidates if isinstance(sid, str) and sid and sid != _lead_session(record)}


def _mark_session_deleted(directory: Path) -> None:
    with _attempt_lock(directory):
        record = read_attempt(directory)
        if record is not None and not record.get("session_deleted"):
            record["session_deleted"] = True
            atomic_write_json(directory / "attempt.json", record)


def delete_task_sessions(paths: Paths, instance: str, task_id: str) -> bool:
    """Clean up the sessions of the task's partners and of its team review loop (teamreview-loop T§6), while the
    caller holds the partner lock."""
    from kankan import reviewloop
    results = [_delete_attempt_sessions(paths, instance, task_id),
               reviewloop.delete_sessions(paths, task_dir(paths, instance, task_id))]
    return all(results)


def _delete_attempt_sessions(paths: Paths, instance: str, task_id: str) -> bool:
    """Clean up session ids after processes end."""
    current = attempts(paths, instance, task_id)
    if any(members(record) for _, record in current):
        # Continuations share a transcript with earlier attempts. Keep it until every writer has stopped.
        return False
    from kankan import costs
    for directory, record in current:  # before any deletion: a runner that was killed counted nothing (card-cost T§4)
        costs.guard(paths, "count_attempt", record.get("card"), costs.count_uncounted, paths, directory, record)
    results: dict[tuple[str, str, str, Optional[str], Optional[str]], bool] = {}
    clean = True
    for directory, record in current:
        if record.get("session_deleted"):
            continue
        deleted = True
        harness, worktree = str(record.get("harness")), str(record.get("worktree") or "")
        lead, store = _lead_session(record), record.get("session_store")
        ids = session_ids(directory, record)
        if program(harness) == "agy" and not ids:
            from kankan import tokenusage
            root = Path(store) if store else tokenusage.store(harness, os.environ, worktree)
            if root is not None:
                recovered = costs.find_agy_attempt(directory, record, root)
                if recovered.failed:
                    clean = False
                    continue
                ids = {session.id for session in recovered.sessions}
        for session in ids:
            if not owned_session(record, session):
                continue
            key = (harness, session, worktree, lead, store)
            if key not in results:
                results[key] = delete_session(harness, session, worktree, lead_session=lead, session_store=store)
            deleted = results[key] and deleted
        if deleted:
            _mark_session_deleted(directory)
        else:
            clean = False
    return clean


def remove_task(paths: Paths, instance: str, task_id: str) -> None:
    """Remove records once all partner processes and recorded sessions have been cleaned up."""
    with partner_lock(paths, instance):
        _remove_task(paths, instance, task_id)


def _remove_task(paths: Paths, instance: str, task_id: str) -> bool:
    folder = task_dir(paths, instance, task_id)
    _end_task_attempts(paths, instance, task_id, None, teardown=True)
    if not delete_task_sessions(paths, instance, task_id):
        return False
    shutil.rmtree(folder, ignore_errors=True)
    return not folder.exists()


def end_other_tasks(paths: Paths, instance: str, keep: Optional[str]) -> None:
    """A restarted launcher (T§6.4): the attempts of every task but ``keep`` ended and their directories deleted."""
    folder = instance_dir(paths, instance)
    with partner_lock(paths, instance):
        for task in _entries(folder):
            if task.is_dir() and task.name != keep:
                _remove_task(paths, instance, task.name)


def remove_orphans(paths: Paths, existing: Sequence[str], *, strict: bool = False) -> list[str]:
    """``reconcile --fix`` and ``destroy`` (T§6.4): the attempts of instances that no longer exist ended and their
    directories deleted. Returns the instances cleaned."""
    cleaned = []
    base = root(paths)
    for folder in _entries(base):
        if folder.is_dir() and folder.name not in existing:
            with partner_lock(paths, folder.name):  # the lock file stays: a waiter on it must keep the same lock
                pending = [task for task in _entries(folder) if task.is_dir()
                           and not _remove_task(paths, folder.name, task.name)]
                if pending:
                    if strict:
                        raise KankanError(Status.NEEDS_ACTION, messages.PARTNER_CLEANUP_PENDING.format(
                            instance=folder.name))
                    continue
                shutil.rmtree(folder, ignore_errors=True)
                if not folder.exists():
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
    identity = procutil.detached_identity()
    record = change_attempt(directory, lambda r: r.get("status") == "starting" and r.get("runner") is None
                            and r.update(runner=identity, status="running") is None) or record
    if record.get("status") != "running" or record.get("runner") != identity:
        return 1  # the start gave up on this runner meanwhile
    stop = _Stop()
    signal.signal(signal.SIGTERM, lambda *_: setattr(stop, "requested", True))
    outcome = _run_partner(paths, directory, record, stop)
    from kankan import costs
    costs.guard(paths, "count_attempt", record.get("card"), costs.count_ended, paths, directory, record, outcome)
    final = change_attempt(directory, lambda r: _finish(r, **outcome)) or record
    auditlog.append(paths, "partner_ended", instance=record.get("instance"), card=record.get("card"),
                    id=record.get("id"), status=final.get("status"), failure=final.get("failure"),
                    seconds=round(time.time() - float(record.get("started_at") or time.time())))
    return 0


def _drain(record: Mapping[str, Any]) -> None:
    """Every other process of the attempt ended (T§6.3 step 4): of the runner's session, and the tool calls the partner
    ran in sessions of their own."""
    end_members(record, exclude=(os.getpid(),))


def _lead_session(record: Mapping[str, Any]) -> Optional[str]:
    session = record.get("lead_session") or (record.get("session") if record.get("mode") == "fork" else None)
    return session if isinstance(session, str) else None


def owned_session(record: Mapping[str, Any], session: Any) -> bool:
    return isinstance(session, str) and SESSION_ID.fullmatch(session) is not None and session != _lead_session(record)


def has_placeholder(template: Sequence[str], field: str) -> bool:
    return any("{" + field + "}" in arg for arg in template)


def _output_events(output: Path, *, strict: bool = False) -> Iterator[tuple[str, Optional[dict[str, Any]]]]:
    try:
        with output.open(encoding="utf-8", errors="replace") as stream:
            for line in stream:
                try:
                    event = json.loads(line) if line.lstrip().startswith("{") else None
                except ValueError:
                    event = None
                yield line, event if isinstance(event, dict) else None
    except (FileNotFoundError, NotADirectoryError, IsADirectoryError):
        return
    except OSError:
        if strict:
            raise


def extract_codex_thread_id(output: Path, *, strict: bool = False) -> Optional[str]:
    """``strict`` raises the ``OSError`` of a file that exists and cannot be read."""
    for _, event in _output_events(output, strict=strict):
        if event is None:
            continue
        if event.get("type") == "thread.started":
            session = event.get("thread_id")
            return session if isinstance(session, str) else None
        if event.get("type") in ("turn.started", "item.started", "item.completed"):
            break
    return None


def _diagnostic_text(output: Path) -> tuple[str, bool]:
    """Scan all diagnostics once, ignoring structured agent messages, and detect a started Codex turn."""
    diagnostics = []
    turn_started = False
    for line, event in _output_events(output):
        if event is None:
            diagnostics.append(line.rstrip("\n"))
        elif event.get("type") == "turn.started":
            turn_started = True
        elif event.get("type") in ("error", "turn.failed"):
            error = event.get("error")
            for message in (event.get("message"), error.get("message") if isinstance(error, dict) else error):
                if isinstance(message, str):
                    diagnostics.append(message)
    return "\n".join(diagnostics), turn_started


def _codex_report(output: Path) -> str:
    """A Codex adapter without a report file still returns the text of its completed reply."""
    reply = ""
    for _, event in _output_events(output):
        if event is not None and event.get("type") == "item.completed":
            item = event.get("item")
            if isinstance(item, dict) and item.get("type") == "agent_message" and isinstance(item.get("text"), str):
                reply = item["text"]
    return reply.rstrip("\n") + "\n" if reply else ""


def _capture_codex_session(directory: Path, record: dict[str, Any], output: Path) -> None:
    if record.get("partner_session") is None:
        session = extract_codex_thread_id(output)
        if owned_session(record, session):
            change_attempt(directory, lambda r: r.update(partner_session=session) is None)
            record["partner_session"] = session


def _capture_export(directory: Path, record: Mapping[str, Any], export: Path) -> None:
    try:
        data = read_json(export, None)
    except (OSError, ValueError):
        data = None
    if isinstance(data, dict):
        session = data.get("session_id")
        expected = record.get("partner_session") or (record.get("session") if record["mode"] == "continue" else None)
        if owned_session(record, session) and (expected is None or session == expected):
            change_attempt(directory, lambda r: r.update(partner_session=session) is None)
    with contextlib.suppress(OSError):
        export.unlink(missing_ok=True)


def _run_partner(paths: Paths, directory: Path, record: dict[str, Any], stop: _Stop) -> dict[str, Any]:
    """Run the partner (a fork refused at start falls back to brief mode once); the fields of its final status."""
    from kankan import agy_stream, tokenusage
    from kankan.adapters import expand, load_adapter, partner_failure
    harness, worktree = str(record["harness"]), str(record["worktree"])
    try:
        adapter = load_adapter(paths.repo, harness)
    except KankanError as err:
        return {"status": "failed", "failure": "launch_failed", "error": err.message[:300]}
    mode = str(record.get("mode"))
    output, report = directory / "output.log", directory / "report.md"
    export = directory / "export.json"
    env = dict(os.environ)
    failure: Optional[str] = None
    while True:
        template = {"fork": adapter.partner_fork, "continue": adapter.partner_continue}.get(mode, adapter.partner)
        if not template:
            return {"status": "failed", "failure": "launch_failed"}
        use_agy_stream = program(harness) == "agy" and agy_stream.is_agy_stream(template)
        if use_agy_stream:
            if mode == "continue" and record.get("session_store"):
                env["HOME"] = str(Path(record["session_store"]).parent.parent)
            store = tokenusage.store("agy", env, worktree)
            fields = {"session_store": str(store) if store is not None else None}
            change_attempt(directory, lambda r: r.update(fields) is None)
            record.update(fields)
            (directory / "prompt.ndjson").write_bytes(agy_stream.encode_prompt((directory / "prompt.md").read_text(encoding="utf-8")))
        new_session = has_placeholder(template, "partner_session")
        codex_json = harness == "codex" and "--json" in template
        capture_codex = codex_json and mode != "continue"
        capture_export = has_placeholder(template, "export")
        if mode == "continue" and record.get("session_store") and harness in SESSION_STORES:
            env[SESSION_STORES[harness][0]] = str(record["session_store"])
        if new_session or capture_codex:
            store = resolve_store(harness, env, worktree)
            session = str(uuid.uuid4()) if new_session else None
            while session is not None and session == _lead_session(record):
                session = str(uuid.uuid4())
            fields = {"partner_session": session, "session_store": str(store) if store is not None else None}
            change_attempt(directory, lambda r: r.update(fields) is None)
            record.update(fields)
        argv = expand(template, model=str(record["model"]), effort=str(record["effort"]),
                      session=str(record.get("session") or ""), report=str(report),
                      partner_session=str(record.get("partner_session") or ""), export=str(export))
        began = time.monotonic()
        try:
            with open(directory / ("prompt.ndjson" if use_agy_stream else "prompt.md"), "rb") as stdin, open(output, "wb") as stdout:
                child = subprocess.Popen(argv, cwd=worktree, stdin=stdin, stdout=stdout,
                                         stderr=subprocess.STDOUT, env=env)
        except OSError as err:
            return {"status": "failed", "failure": "launch_failed", "error": str(err)[:300]}
        status: Optional[str] = None
        while child.poll() is None:
            if use_agy_stream and not record.get("partner_session"):
                found = agy_stream.extract_conversation_id(output, strict=True)
                if owned_session(record, found):
                    change_attempt(directory, lambda r: r.update(partner_session=found) is None)
                    record["partner_session"] = found
            if capture_codex:
                _capture_codex_session(directory, record, output)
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
        if capture_codex:
            _capture_codex_session(directory, record, output)
        if capture_export:
            _capture_export(directory, record, export)
        code = child.returncode
        if use_agy_stream:
            found = agy_stream.extract_conversation_id(output, strict=True)
            if owned_session(record, found) and not record.get("partner_session"):
                change_attempt(directory, lambda r: r.update(partner_session=found) is None)
                record["partner_session"] = found
            result_status, response, _ = agy_stream.extract_result(output)
            if code == 0 and result_status == "SUCCESS" and response:
                report.write_text(response, encoding="utf-8")
            else:
                code = code or 1
        diagnostic = ""
        turn_started = False
        failure = None
        if code != 0 and status is None:
            if use_agy_stream:
                diagnostic, turn_started = agy_stream.extract_error(output)
            elif codex_json:
                diagnostic, turn_started = _diagnostic_text(output)
            else:
                diagnostic = _tail(output)
            failure = partner_failure(adapter, diagnostic)
        # a fork refused at start (an unknown session, a thread not loaded) prints its own diagnostic: a fast failure
        # is taken for a refusal unless it is a usage limit or a logout, which no other mode would escape
        if status is None and mode == "fork" and code != 0 and fast and not turn_started and not stop.requested \
                and failure is None:
            abandoned = list(record.get("abandoned_sessions") or [])
            session = record.get("partner_session")
            if isinstance(session, str) and owned_session(record, session):
                abandoned.append(session)
                change_attempt(directory, lambda r: r.update(abandoned_sessions=abandoned) is None)
                if not _has_live_partner(record):
                    delete_session(harness, session, worktree, lead_session=_lead_session(record),
                                   session_store=record.get("session_store"))
            mode = "brief"
            report.unlink(missing_ok=True)
            brief = (directory / "brief.md").read_text(encoding="utf-8")
            (directory / "prompt.md").write_text(prompt_text(mode, directory / "context.md", brief), encoding="utf-8")
            fallback = {"mode": "brief", "mode_reason": "fork refused", "partner_session": None,
                        "abandoned_sessions": abandoned}
            change_attempt(directory, lambda r: r.update(fallback) is None)
            record.update(fallback)
            continue
        break
    if use_agy_stream:
        if diagnostic:
            report.write_text(diagnostic[-REPORT_LIMIT:] + "\n", encoding="utf-8")
    elif "{report}" not in " ".join(template) or not report.is_file():
        _copy_report(output, report, (diagnostic + "\n" if diagnostic else _codex_report(output)) if codex_json else "")
    if status is not None:
        return {"status": status, "exit_code": code}
    if code == 0:
        return {"status": "done", "exit_code": code}
    if failure is None and mode == "continue" and not turn_started \
            and (fast or any(phrase in diagnostic.lower() for phrase in RESUME_REFUSALS)):
        failure = "resume_refused"
    return {"status": "failed", "exit_code": code, "failure": failure or "exit"}


def _tail_bytes(output: Path) -> bytes:
    try:
        with output.open("rb") as stream:
            length = stream.seek(0, os.SEEK_END)
            stream.seek(max(0, length - REPORT_LIMIT))
            return stream.read(REPORT_LIMIT)
    except OSError:
        return b""


def _tail(output: Path) -> str:
    return _tail_bytes(output).decode("utf-8", "replace")


def _copy_report(output: Path, report: Path, diagnostic: str = "") -> None:
    """T§6.3 step 6: the end of the partner's output is its report."""
    data = diagnostic.encode("utf-8")[-REPORT_LIMIT:] if diagnostic else _tail_bytes(output)
    report.write_bytes(data)
