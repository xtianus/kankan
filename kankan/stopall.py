"""``kankan stop`` and ``kankan start`` (agents technical §7.3, §7.4): stop every instance of the clone and its dispatcher, immediately or gracefully, disable
autostart, and record what ``kankan start`` restores.

``stop`` is exempt from the board-version refusal: in a clone still configured by version 1 it stops the version-1
seats (``stop_v1``) with that version's files, read here without version 1's code, so the agents can be stopped
before ``kankan migrate``."""

from __future__ import annotations

import fcntl
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional

from kankan import build, clock, forward, inspector_dispatch, inspectorstate, partners, procutil
from kankan.config import Paths, atomic_write_json, file_lock, read_json
from kankan.errors import KankanError, Status
from kankan.refstore import RefStore, seat_ref
from kankan.tmux import Tmux
from kankan import agents_up, alerts, dispatcherstate, instances, instancestate, login, messages, suitewarden, tmux_names

if TYPE_CHECKING:
    from kankan.project import Project

RECORD = "stop.json"  # <gcd>/kankan/stop.json: what `kankan start` restores (agents T§7.3 step 4)
POLL_SECONDS = 1.0
REPORT_SECONDS = 5.0  # a graceful stop prints the instances' states this often
SETTLE_SECONDS = 5.0  # sessions close shortly after their supervisor exits
DISPATCHER_SLACK_SECONDS = 60.0  # added to wait_poll_seconds for the dispatcher to see its stop request

Say = Callable[[str], None]
Confirm = Callable[[str], bool]


@dataclass
class Inventory:
    liveness: Dict[str, str]  # instance -> alive, free, dead or unavailable
    sessions: List[str]  # this clone's tmux sessions (`@kankan_repo`)
    dispatcher: bool  # a dispatcher holds dispatcher.lock
    unit: bool  # the autostart unit is installed
    alive: List[str] = field(default_factory=list)
    partners: List[str] = field(default_factory=list)  # instances with partner processes or sessions left to clean up
    inspector: List[str] = field(default_factory=list)  # occurrences whose Inspector worker may run (inspector T§2)

    def nothing_to_stop(self) -> bool:
        return not self.alive and not self.sessions and not self.unit and not self.dispatcher \
            and "unavailable" not in self.liveness.values() and not self.partners and not self.inspector


def _sessions(tmux: Tmux, repo: Path) -> List[str]:
    try:
        return tmux_names.project_sessions(tmux, repo)
    except KankanError:
        return []  # no tmux server: no session


def _inspector_runs(project: Project) -> List[str]:
    """The occurrences with a registered Inspector worker: a worker outlives a dispatcher that crashed, so ``kankan
    stop`` must not find nothing to stop while one runs. An unreadable journal counts as one, to be safe."""
    if not inspectorstate.exists(project.paths):
        return []
    try:
        journal = inspectorstate.load(project.paths)
    except (KankanError, OSError):
        return ["(unreadable Inspector journal)"]
    from kankan import inspector_run
    return [o.id for o in journal.ordered()
            if o.state == inspectorstate.RUNNING and o.attempt is not None and (
                o.attempt.status == "running" or (o.attempt.status == "reserved" and
                inspector_run.launch_alive(project.paths, o.id, o.attempt)))]


def inventory(project: Project, tmux: Tmux) -> Inventory:
    names = [name for name in agents_up.instance_names(project) if instances.NAME_RE.match(name)]
    liveness: Dict[str, str] = {name: instances.liveness(project, name) for name in names}
    resolve = _resolve_marker(project.paths)  # `kankan resolve` sessions are the user's: never stopped
    return Inventory(inspector=_inspector_runs(project), liveness=liveness,
                     sessions=[name for name in _sessions(tmux, project.paths.repo) if resolve not in name],
                     dispatcher=login.dispatcher_alive(project.paths), unit=agents_up.unit_path(project.paths).exists(),
                     alive=[name for name, state in liveness.items() if state == "alive"],
                     partners=sorted(set(partners.active_instances(project.paths))
                                     | set(partners.instances_with_sessions(project.paths))))


def _other_code_error(others: List[Dict[str, Any]], key: str) -> KankanError:
    """A graceful stop never ends when a different kankan refuses the agents' commands: ``usage_error`` naming each
    with both versions and package directories (the code hashes only when the versions are equal)."""
    mine = build.identity()

    def side(info: Dict[str, Any], with_code: bool) -> str:
        text = messages.STOP_CODE_SIDE.format(version=info.get("version") or "?", package=info.get("package") or "?")
        return text + f" (code {info.get('code')})" if with_code else text
    listed = ", ".join(messages.STOP_OTHER_CODE_ONE.format(name=other[key], side=side(
        other, other.get("version") == mine["version"])) for other in others)
    command = side(mine, any(other.get("version") == mine["version"] for other in others))
    return KankanError(Status.USAGE_ERROR, messages.STOP_OTHER_CODE.format(agents=listed, command=command),
                       {"agents": others, "command": mine})


def refuse_other_code(project: Project, alive: List[str]) -> None:
    """Agents T§7.3 step 2: an alive instance whose process record's code identity differs from this command's."""
    mine = build.identity()["code"]
    others = []
    for name in alive:
        identity = (instances.read_proc(project, name) or {}).get("identity")
        if isinstance(identity, dict) and identity.get("code") and identity["code"] != mine:
            others.append({"instance": name, **identity})
    if others:
        raise _other_code_error(others, "instance")


def describe(inv: Inventory, graceful: bool) -> str:
    lines = [messages.STOP_WILL]
    if inv.inspector:
        lines.append("Inspector attempts: " + ", ".join(inv.inspector))
    if inv.dispatcher:
        lines.append(messages.STOP_WILL_DISPATCHER)
    if inv.alive:
        lines.append((messages.STOP_WILL_GRACEFUL if graceful else messages.STOP_WILL_NOW).format(
            instances=", ".join(inv.alive)))
    unavailable = [name for name, state in inv.liveness.items() if state == "unavailable"]
    if unavailable:
        lines.append(messages.STOP_WILL_LEFTOVERS.format(instances=", ".join(unavailable)))
    if inv.sessions:
        lines.append(messages.STOP_WILL_SESSIONS.format(sessions=", ".join(inv.sessions)))
    if inv.unit:
        lines.append(messages.STOP_WILL_AUTOSTART)
    return "\n".join(lines)


def record_path(paths: Paths) -> Path:
    return paths.kankan_dir / RECORD


def load_record(paths: Paths) -> Optional[Dict[str, Any]]:
    try:
        record = read_json(record_path(paths), None)
    except ValueError:
        return None
    return record if isinstance(record, dict) else None


def _resolve_marker(paths: Paths) -> str:
    return f"{tmux_names.sanitize_project(paths.project)}-resolve-"


def _terminate_record(proc: Any, exclude: set[int]) -> List[int]:
    """Terminate the processes a process record names (``supervisor``, ``launcher``, ``agent``, ``dispatcher`` and
    the pane's session), each only while it has the recorded start time, and never a record of another boot."""
    if not isinstance(proc, dict) or proc.get("boot_id") != procutil.boot_id():
        return []
    survivors: List[int] = []
    sid = proc.get("sid")
    if isinstance(sid, int) and sid and procutil.start_time(sid) == proc.get("sid_start"):
        survivors += procutil.terminate_session(sid, exclude, grace=instances.KILL_GRACE)
    pairs = [(entry["pid"], entry.get("start")) for name in ("supervisor", "launcher", "agent", "dispatcher")
             if isinstance(entry := proc.get(name), dict) and isinstance(entry.get("pid"), int)
             and entry.get("start") is not None and procutil.alive(entry["pid"], entry["start"])
             and entry["pid"] not in exclude]
    return survivors + procutil.terminate_pids(pairs, grace=instances.KILL_GRACE)


def _exclude() -> set[int]:
    own = os.getpid()
    return {own} | procutil.ancestors(own)


def _settle(tmux: Tmux, repo: Path, keep: Callable[[str], bool]) -> None:
    deadline = clock.monotonic() + SETTLE_SECONDS
    while [name for name in _sessions(tmux, repo) if not keep(name)] and clock.monotonic() < deadline:
        clock.sleep(0.2)


def _comment_stopped(project: Project, name: str) -> None:
    """Agents T§7.3 step 6: a comment on each card the instance holds (op-id ``stop-<task>``)."""
    task = instancestate.load_state(project.paths, name).task or {}
    for card_id, value in instances.held_records(project, name).items():
        task_id = task.get("id") if task.get("card") == card_id else None
        op = f"stop-{task_id or value.meta.get('assignment') or value.oid[:12]}"
        try:
            project.trello.comment_once(card_id, messages.STOP_IMMEDIATE_COMMENT.format(instance=name), op)
        except KankanError as err:
            project.log("stop_comment_failed", instance=name, card=card_id, error=err.message)


def _request_stop(project: Project, name: str) -> None:
    if not instancestate.load_state(project.paths, name).stop_requested:
        instancestate.update_state(project.paths, name, lambda state: setattr(state, "stop_requested", True))


def _state_line(project: Project, name: str) -> str:
    state = instancestate.load_state(project.paths, name)
    task = state.task
    work = f"{task.get('kind', 'task')} {task.get('short', task.get('card', ''))}" if task else messages.STOP_NO_TASK
    screen = state.screen_blocked or {}
    delivery = state.delivery
    if screen.get("blocked", screen.get("logged")):
        shown = "screen-blocked"
    elif (delivery and delivery.get("failed") and delivery.get("devin")) or (
            delivery is None and forward.uncertain_pending(state)):
        shown = "delivery failed"
    else:
        shown = state.launcher_state or "starting"
        if state.state == "waitingtests":  # what a graceful stop waits for, with the expected end (suite warden F§8)
            shown = suitewarden.status_text(project.paths, name) or shown
    return messages.STOP_STATE_LINE.format(instance=name, state=shown, work=work)


def _stop_dispatcher(project: Project, tmux: Tmux, graceful: bool, report: Dict[str, Any]) -> None:
    session = tmux_names.dispatcher_session(project.paths.project)
    dispatcherstate.update(project.paths, lambda state: setattr(state, "stop_requested", True))
    if graceful:
        deadline = clock.monotonic() + project.settings.get("wait_poll_seconds") + DISPATCHER_SLACK_SECONDS
        while login.dispatcher_alive(project.paths) and clock.monotonic() < deadline:
            clock.sleep(POLL_SECONDS)
    if session in _sessions(tmux, project.paths.repo):
        tmux.kill_session(session)
        report["sessions_closed"].append(session)
    try:
        proc = read_json(project.paths.kankan_dir / "dispatcher.proc.json", None)
    except ValueError:
        proc = None
    survivors = _terminate_record(proc, _exclude())
    if survivors or login.dispatcher_alive(project.paths):
        report["remaining"].append({"what": messages.STOP_DISPATCHER_LEFT.format(pids=survivors),
                                    "remedy": messages.STOP_REMEDY_RERUN})


def _wait_graceful(project: Project, names: List[str], say: Say, poll: float, report_every: float) -> List[str]:
    """Wait until no instance is alive, re-asserting the stop requests (a supervisor may restart a crashed launcher)
    and printing the states every ``report_every`` seconds; the instances still alive when interrupted."""
    next_report = 0.0
    try:
        while True:
            alive = [name for name in names if instances.liveness(project, name) == "alive"]
            if not alive:
                return []
            if clock.monotonic() >= next_report:
                next_report = clock.monotonic() + report_every
                for name in alive:
                    say(_state_line(project, name))
            for name in alive:
                _request_stop(project, name)
            clock.sleep(poll)
    except KeyboardInterrupt:
        say("")
        return [name for name in names if instances.liveness(project, name) == "alive"]


def stop_all(project: Project, *, graceful: bool = False, confirm: Confirm, say: Say,
             tmux: Optional[Tmux] = None, poll: float = POLL_SECONDS, report_every: float = REPORT_SECONDS
             ) -> Dict[str, Any]:
    """``kankan stop [--graceful]`` (agents T§7.3); ``needs_action`` when something still runs afterwards."""
    tmux = tmux or Tmux()
    inv = inventory(project, tmux)
    already = [name for name, state in inv.liveness.items() if state in ("dead", "free")]
    report: Dict[str, Any] = {"stopped": [], "already_stopped": already, "graceful": graceful, "sessions_closed": [],
                              "autostart": "already disabled", "remaining": [], "interrupted": False}
    if inv.nothing_to_stop():
        suitewarden.end_tickets(project.paths, None, messages.SUITE_INSTANCE_ENDED)  # left by an instance now gone
        project.log("stop_all", nothing=True)
        return dict(report, nothing_to_stop=True, record=load_record(project.paths) is not None)
    if graceful:
        refuse_other_code(project, inv.alive)
    if not confirm(describe(inv, graceful) + "\n" + messages.STOP_PROCEED):
        return {"cancelled": True}
    stop_started = clock.now().timestamp()
    alerts.reset(project)
    previous = load_record(project.paths) or {}
    atomic_write_json(record_path(project.paths), {"autostart": bool(inv.unit or previous.get("autostart")),
                                                   "at": clock.iso(clock.now())})
    if inv.unit:
        try:
            agents_up.autostart_disable(project.paths)
            report["autostart"] = "disabled"
        except KankanError as err:
            report["autostart"] = f"error: {err.message}"
            report["remaining"].append({"what": messages.STOP_AUTOSTART_LEFT.format(error=err.message),
                                        "remedy": f"systemctl --user disable {agents_up.unit_name(project.paths)}"})
    project.log("stop_all", instances=inv.alive, graceful=graceful, autostart=report["autostart"])
    _stop_dispatcher(project, tmux, graceful, report)
    try:
        inspector_dispatch.stop_runs(project)  # inspector T§2: the worker ends, its attempt stays recoverable
    except (KankanError, OSError) as err:
        project.log("inspector_stop_failed", error=str(err))
        report["remaining"].append({"what": f"Inspector stop failed: {err}",
                                    "remedy": "Retry stopping the project"})
    names = sorted(inv.liveness)
    resolve = _resolve_marker(project.paths)
    if graceful:
        if inv.alive:
            say(messages.STOP_WAITING)
        still = _wait_graceful(project, names, say, poll, report_every)
        if still:
            report["interrupted"] = True
            report["remaining"].append({"what": messages.STOP_STILL_RUNNING.format(instances=", ".join(still)),
                                        "remedy": messages.STOP_REMEDY_INTERRUPTED})
        else:
            _settle(tmux, project.paths.repo, lambda name: resolve in name)
            for name in inv.partners:
                partners.end_attempts(project.paths, name, delete_sessions=True)
            suitewarden.end_tickets(project.paths, None, messages.SUITE_INSTANCE_ENDED)
    else:
        for name in inv.alive:
            _comment_stopped(project, name)
            _request_stop(project, name)
        for name in _sessions(tmux, project.paths.repo):
            if resolve not in name:
                tmux.kill_session(name)
                report["sessions_closed"].append(name)
        exclude = _exclude()
        for name in sorted(set(names) | set(inv.partners)):
            # strong-weak T§6.4: every instance's partners end, also a free instance's (its launcher died without
            # ending them), one that becomes free meanwhile, whose recovery is then skipped, and those of an instance
            # that no longer exists (orphan attempts, which `reconcile --fix` deletes)
            partners.end_attempts(project.paths, name, delete_sessions=True)
            suitewarden.end_tickets(project.paths, name, messages.SUITE_INSTANCE_ENDED)
            if inv.liveness.get(name, "free") == "free":
                continue
            _settle_instance(project, name)
            survivors = instances.recover_dead(project, name, kill_alive=True) \
                if instances.liveness(project, name) != "free" else []
            survivors += _terminate_record(instances.read_proc(project, name), exclude)
            if survivors:
                report["remaining"].append({"what": messages.STOP_INSTANCE_LEFT.format(instance=name,
                                                                                         pids=survivors),
                                            "remedy": f"kankan instance recover {name} --kill"})
    if not graceful:  # also the full test runs of instances that no longer exist (suite warden T§5)
        suitewarden.end_tickets(project.paths, None, messages.SUITE_INSTANCE_ENDED)
    if not report["interrupted"]:
        report["sessions_closed"] += login.kill_sessions(tmux, project)
        for name in _sessions(tmux, project.paths.repo):  # an instance's session whose supervisor stayed
            if resolve not in name and name not in report["sessions_closed"]:
                tmux.kill_session(name)
                report["sessions_closed"].append(name)
    final = inventory(project, tmux)
    report["stopped"] = [name for name in inv.alive if final.liveness.get(name) in ("dead", "free")]
    if graceful:
        observations = {}
        for name in report["stopped"]:
            instance_state = instancestate.load_state(project.paths, name)
            observation = instance_state.stop_observation
            if isinstance(observation, dict) and observation.get("reason") in ("screen", "delivery"):
                at = observation.get("at")
                if isinstance(at, (int, float)) and at >= stop_started:
                    observations[name] = observation["reason"]
        if observations:
            report["stop_observations"] = observations
    if not report["interrupted"]:
        for name in final.alive:
            report["remaining"].append({"what": messages.STOP_INSTANCE_RUNNING.format(instance=name),
                                        "remedy": f"kankan instance recover {name} --kill"})
    if final.partners and not report["interrupted"]:
        report["remaining"].append({"what": messages.STOP_PARTNERS_LEFT.format(instances=", ".join(final.partners)),
                                    "remedy": messages.STOP_REMEDY_RERUN})
    for name, state in final.liveness.items():
        if state == "unavailable" and not any(name in entry["what"] for entry in report["remaining"]):
            report["remaining"].append({"what": messages.STOP_INSTANCE_LEFT.format(instance=name, pids="?"),
                                        "remedy": f"kankan instance recover {name} --kill"})
    if report["remaining"]:
        raise KankanError(Status.NEEDS_ACTION, report_text(report), report)
    return report


def _settle_instance(project: Project, name: str) -> None:
    """A launcher whose session was killed exits at once and releases its flock: wait a moment for it."""
    deadline = clock.monotonic() + SETTLE_SECONDS
    while instances.liveness(project, name) == "alive" and clock.monotonic() < deadline:
        clock.sleep(0.2)


def report_text(report: Dict[str, Any]) -> str:
    if report.get("cancelled"):
        return messages.STOP_CANCELLED
    lines = []
    if report.get("nothing_to_stop"):
        lines.append(messages.STOP_NOTHING)
        if report["already_stopped"]:
            lines.append(messages.STOP_ALREADY.format(instances=", ".join(report["already_stopped"])))
        if report.get("record"):
            lines.append(messages.STOP_RESTART)
        return "\n".join(lines)
    verb = messages.STOP_DONE_GRACEFUL if report["graceful"] else messages.STOP_DONE_NOW
    lines.append(verb.format(instances=", ".join(report["stopped"]) or "none"))
    for name, reason in report.get("stop_observations", {}).items():
        diagnosis = "screen-blocked" if reason == "screen" else "delivery failed"
        lines.append(f"{name}: {diagnosis}")
    if report["already_stopped"]:
        lines.append(messages.STOP_ALREADY.format(instances=", ".join(report["already_stopped"])))
    if report["sessions_closed"]:
        lines.append(messages.STOP_SESSIONS_CLOSED.format(sessions=", ".join(report["sessions_closed"])))
    lines.append(messages.STOP_AUTOSTART.format(autostart=report["autostart"]))
    for entry in report["remaining"]:
        lines.append(messages.STOP_REMAINING.format(what=entry["what"], remedy=entry["remedy"]))
    if not report["remaining"]:
        lines.append(report.get("restart_text") or messages.STOP_RESTART)
    return "\n".join(lines)


# ---------------------------------------------------------------------- kankan start (agents T§7.4)

def start_all(project: Project, say: Say = lambda text: None,
              up: Optional[Callable[["Project"], Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Restore what the last ``kankan stop`` stopped: ``up`` with the saved configuration, autostart when it was
    enabled; then the record is deleted. Without one: ``needs_action`` with the commands that start the agents."""
    record = load_record(project.paths)
    if record is None:
        raise KankanError(Status.NEEDS_ACTION, agents_up.start_help(project.paths.repo, messages.START_NO_RECORD))
    report = (up or (lambda project: agents_up.up(project, [], say=say)))(project)
    warnings: List[str] = []
    autostart = "unchanged"
    if record.get("autostart"):
        warnings = agents_up.autostart_enable(project)
        autostart = "enabled"
    record_path(project.paths).unlink(missing_ok=True)
    project.log("start_all", autostart=autostart, started=report.get("started"))
    return {"up": agents_up.up_command(project.cfg.agents), "started": report.get("started", []),
            "autostart": autostart, "warnings": warnings}


def start_text(report: Dict[str, Any]) -> str:
    lines = [messages.START_DONE.format(command=report["up"])]
    if report["started"]:
        lines.append(messages.UP_STARTED.format(instances=", ".join(report["started"])))
    lines.append(messages.STOP_AUTOSTART.format(autostart=report["autostart"]))
    return "\n".join(lines)


# ---------------------------------------------------------------------- version-1 seats (agents T§7.3)

def _v1_seat_alive(paths: Paths, seat: str) -> bool:
    """A version-1 seat is alive while its launcher holds the flock ``seats/<seat>.lock``."""
    try:
        fd = os.open(paths.seats_dir / f"{seat}.lock", os.O_RDWR | os.O_CLOEXEC)
    except OSError:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    finally:
        os.close(fd)
    return False


def _v1_request_stop(paths: Paths, seat: str) -> None:
    """``stop_requested`` in version 1's ``seats/<seat>.state.json``, under its ``.state.lock`` as version 1 writes it."""
    with file_lock(paths.seats_dir / f"{seat}.state.lock", timeout=30, what="seat state lock"):
        path = paths.seats_dir / f"{seat}.state.json"
        try:
            data = read_json(path, {})
        except ValueError:
            data = {}
        data = data if isinstance(data, dict) else {}
        if not data.get("stop_requested"):
            data["stop_requested"] = True
            atomic_write_json(path, data)


def _v1_other_code(paths: Paths, raw: Dict[str, Any], alive: List[str]) -> None:
    """The seat file of each alive seat's current launcher (its session is the seat ref's) records its code."""
    mine = build.identity()["code"]
    store = RefStore(paths.repo, str(raw.get("integration_branch") or "kankan-agents"), schema=1)
    others = []
    for seat in alive:
        try:
            value = store.read(seat_ref(seat))
        except KankanError:
            continue
        data = instances.read_agent_file(paths.seat_worktree(seat))
        if value is None or not isinstance(data, dict) or not data.get("code") \
                or data.get("session") != value.meta.get("session"):
            continue
        if data["code"] != mine:
            others.append({"seat": seat, **{key: data.get(key) for key in ("code", "version", "package")}})
    if others:
        raise _other_code_error(others, "seat")


def stop_v1(paths: Paths, raw: Dict[str, Any], *, graceful: bool = False, confirm: Confirm, say: Say,
            tmux: Optional[Tmux] = None, poll: float = POLL_SECONDS, report_every: float = REPORT_SECONDS
            ) -> Dict[str, Any]:
    """``kankan stop`` in a clone still configured by version 1: its seats (``config.json`` ``seats``), their
    sessions and the autostart unit. Graceful: ``stop_requested`` in each seat's state, re-asserted, until no seat
    holds its flock; immediate: every session of the clone killed, then the recorded processes terminated."""
    from kankan import auditlog
    tmux = tmux or Tmux()
    seats = sorted(raw.get("seats") or {}) if isinstance(raw.get("seats"), dict) else []
    alive = [seat for seat in seats if _v1_seat_alive(paths, seat)]
    sessions = _sessions(tmux, paths.repo)
    unit = agents_up.unit_path(paths).exists()
    report: Dict[str, Any] = {"stopped": [], "already_stopped": [s for s in seats if s not in alive],
                              "graceful": graceful, "sessions_closed": [], "autostart": "already disabled",
                              "remaining": [], "interrupted": False, "restart_text": messages.STOP_V1_RESTART}
    if not alive and not sessions and not unit:
        return dict(report, nothing_to_stop=True)
    if graceful:
        _v1_other_code(paths, raw, alive)
    inv = Inventory(liveness={seat: "alive" for seat in alive}, sessions=sessions, dispatcher=False, unit=unit,
                    alive=alive)
    if not confirm(describe(inv, graceful) + "\n" + messages.STOP_PROCEED):
        return {"cancelled": True}
    if unit:
        try:
            agents_up.autostart_disable(paths)
            report["autostart"] = "disabled"
        except KankanError as err:
            report["autostart"] = f"error: {err.message}"
            report["remaining"].append({"what": messages.STOP_AUTOSTART_LEFT.format(error=err.message),
                                        "remedy": f"systemctl --user disable {agents_up.unit_name(paths)}"})
    auditlog.append(paths, "stop_all_v1", seats=alive, graceful=graceful)
    for seat in alive:
        _v1_request_stop(paths, seat)
    if graceful and alive:
        say(messages.STOP_WAITING)
        next_report = 0.0
        try:
            while True:
                still = [seat for seat in alive if _v1_seat_alive(paths, seat)]
                if not still:
                    break
                for seat in still:
                    _v1_request_stop(paths, seat)
                if clock.monotonic() >= next_report:
                    next_report = clock.monotonic() + report_every
                    say(messages.STOP_V1_STATE_LINE.format(seat=", ".join(still)))
                clock.sleep(poll)
        except KeyboardInterrupt:
            still = [seat for seat in alive if _v1_seat_alive(paths, seat)]
            report["interrupted"] = True
            report["remaining"].append({"what": messages.STOP_STILL_RUNNING.format(instances=", ".join(still)),
                                        "remedy": messages.STOP_REMEDY_INTERRUPTED})
    if not report["interrupted"]:
        for name in _sessions(tmux, paths.repo):
            tmux.kill_session(name)
            report["sessions_closed"].append(name)
        exclude = _exclude()
        for seat in seats:
            try:
                proc = read_json(paths.seats_dir / f"{seat}.proc.json", None)
            except ValueError:
                proc = None
            deadline = clock.monotonic() + SETTLE_SECONDS
            while _v1_seat_alive(paths, seat) and clock.monotonic() < deadline:
                clock.sleep(0.2)
            survivors = _terminate_record(proc, exclude)
            if survivors or _v1_seat_alive(paths, seat):
                report["remaining"].append({"what": messages.STOP_SEAT_LEFT.format(seat=seat, pids=survivors),
                                            "remedy": messages.STOP_REMEDY_RERUN})
    report["stopped"] = [seat for seat in alive if not _v1_seat_alive(paths, seat)]
    if report["remaining"]:
        raise KankanError(Status.NEEDS_ACTION, report_text(report), report)
    return report
