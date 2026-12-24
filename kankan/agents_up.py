"""``kankan up`` of version 0.2 (agents technical §7.1): the agent
configuration (types of each phase with their maximum, the teammates of team review) is validated and saved, the
setting cards take its seeds, stale stop requests and give-ups are cleared, and the dispatcher is started; ``up``
then waits for its next cycle and for the instances that cycle started. Instance creation is the dispatcher's alone,
so parallel ``up`` commands start one dispatcher and no duplicate instance."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Mapping, Optional, Tuple

from kankan.config import Paths, atomic_write_json, file_lock, project_lock, read_json
from kankan.errors import KankanError, Status
from kankan.refstore import INSTANCE_PREFIX
from kankan.tmux import Tmux
from kankan import (alerts, boardsettings, build, dispatcher, dispatcherstate, instances, instancestate, login,
                       messages, settings_setup, tmux_names, usage)
from kankan.adapters import Adapter
from kankan.boardsettings import DEFAULT_MAX
from kankan.config import save_config
from kankan.model_catalog import AgentType, parse_type

if TYPE_CHECKING:
    from kankan.project import Project

PHASES = ("analysis", "impl", "review", "integration")
PHASE_ALIASES = {"analysis": "analysis", "impl": "impl", "implementation": "impl", "review": "review",
                 "integration": "integration"}
TEAMREVIEW = "teamreview"
PARTNERS = "partners"  # strong-weak T§3
DISPATCHER_START_SECONDS = 30.0  # the dispatcher's session must hold dispatcher.lock within this time
CYCLE_SLACK_SECONDS = 90.0  # added to wait_poll_seconds for the dispatcher's next completed cycle
START_SLACK_SECONDS = 30.0  # added to the adapter's start_timeout_seconds for an instance's agent (agents T§7.1)
POLL_SECONDS = 0.5
HEARTBEAT_SECONDS = 15

Say = Callable[[str], None]


def _quiet(text: str) -> None:
    pass


LEGACY_MAX = 1  # the maximum of a saved entry without one, as the dispatcher reads it


@dataclass
class Wanted:
    """What the arguments of ``up`` name: per phase the (type, max) entries, the teammates and the partners (None:
    not given), the order in which the phases were named (explicit ones first, inherited ones after) and the shared
    list as given."""
    phases: Dict[str, List[Tuple[str, int]]] = field(default_factory=dict)
    teamreview: Optional[List[str]] = None
    partners: Optional[List[str]] = None
    order: List[str] = field(default_factory=list)
    shared: List[Tuple[str, int]] = field(default_factory=list)


def _entries(value: str, word: str) -> List[Tuple[str, int]]:
    """``<type>[:<max>][,…]`` of a shared argument or a phase assignment; an empty entry is a ``usage_error`` naming
    ``word``, the argument or the assignment key."""
    entries: List[Tuple[str, int]] = []
    for part in value.split(","):
        name, colon, count = part.strip().partition(":")
        if not name:
            raise KankanError(Status.USAGE_ERROR, messages.UP_EMPTY_ENTRY.format(word=word))
        maximum = DEFAULT_MAX
        if colon:
            try:
                maximum = int(count) if count.isascii() and count.isdigit() else 0
            except ValueError:  # beyond the interpreter's limit on the digits of an integer conversion
                maximum = 0
            if maximum < 1:
                raise KankanError(Status.USAGE_ERROR, messages.UP_BAD_MAX.format(word=part.strip()))
        entries.append((name, maximum))
    return entries


def parse_wanted(items: List[str]) -> Wanted:
    """``<type>[:<max>][,…]`` (the shared list), ``<phase>=<type>[:<max>][,…]``, ``teamreview=[<type>,…]`` and
    ``partners=[<type>,…]`` (up-short-syntax technical §§1–2, strong-weak T§3), syntax only: ``usage_error``. The
    phases and the teammates not named take the shared list, phase overrides winning wherever they stand; the
    partners never do."""
    wanted = Wanted()
    for item in items:
        key, equals, value = item.partition("=")
        if not equals:
            wanted.shared += _entries(item, item)
            continue
        if key in (TEAMREVIEW, PARTNERS):
            if getattr(wanted, key) is not None:
                raise KankanError(Status.USAGE_ERROR, messages.UP_REPEATED.format(key=key))
            names = [name.strip() for name in value.split(",") if name.strip()]
            for name in names:
                if ":" in name:
                    template = messages.UP_TEAMREVIEW_MAX if key == TEAMREVIEW else messages.UP_PARTNERS_MAX
                    raise KankanError(Status.USAGE_ERROR, template.format(word=name))
            setattr(wanted, key, names)
            continue
        phase = PHASE_ALIASES.get(key)
        if phase is None:
            raise KankanError(Status.USAGE_ERROR, messages.UP_UNKNOWN_KEY.format(key=key))
        if phase in wanted.phases:
            raise KankanError(Status.USAGE_ERROR, messages.UP_REPEATED.format(key=key))
        if not value.strip():
            raise KankanError(Status.USAGE_ERROR, messages.UP_EMPTY_LIST.format(key=key))
        wanted.phases[phase] = _entries(value, key)
        wanted.order.append(phase)
    if wanted.shared:
        for phase in PHASES:
            if phase not in wanted.phases:
                wanted.phases[phase] = list(wanted.shared)
                wanted.order.append(phase)
        if wanted.teamreview is None:
            wanted.teamreview = [name for name, _ in wanted.shared]
    return wanted


def _types(names: List[str], adapters: Mapping[str, Adapter], label: str) -> List[AgentType]:
    """The types of one list, valid and at most one per harness (``usage_error`` naming ``label`` and the harness)."""
    types = [parse_type(name, adapters) for name in names]
    harnesses = [agent_type.harness for agent_type in types]
    for harness in dict.fromkeys(harnesses):
        if harnesses.count(harness) > 1:
            raise KankanError(Status.USAGE_ERROR, messages.UP_HARNESS_TWICE.format(phase=label, harness=harness))
    return types


def validate(wanted: Wanted, adapters: Mapping[str, Adapter]
             ) -> Tuple[Dict[str, List[AgentType]], Optional[List[AgentType]], Optional[List[AgentType]]]:
    """Every type valid; at most one type per harness in the shared list, a phase, the teammates or the partners
    (``usage_error``). The shared list is checked even when every phase overrides it. Returns the phases' types,
    the teammates and the partners (None: not given)."""
    _types([name for name, _ in wanted.shared], adapters, messages.UP_SHARED_LIST)
    phases = {phase: _types([name for name, _ in entries], adapters, phase)
              for phase, entries in wanted.phases.items()}
    teamreview = None if wanted.teamreview is None else _types(wanted.teamreview, adapters, TEAMREVIEW)
    partners = None if wanted.partners is None else _types(wanted.partners, adapters, PARTNERS)
    return phases, teamreview, partners


def merged(saved: Mapping[str, Any], wanted: Wanted) -> Dict[str, Any]:
    """The configuration to save: the named phases replace the saved ones; omitted ``teamreview`` or ``partners``
    keeps the saved teammates or partners. The first ``up`` must name the four phases (``usage_error``). ``order`` lists the phases in the order
    they were last named, the others after them in their saved order."""
    found = saved.get("phases")
    old_phases: Dict[str, Any] = found if isinstance(found, dict) else {}
    if not old_phases:
        missing = [phase for phase in PHASES if phase not in wanted.phases]
        if missing:
            raise KankanError(Status.USAGE_ERROR, messages.UP_FIRST_NEEDS_ALL.format(
                missing=", ".join(missing), example=messages.UP_EXAMPLE))
    phases = {phase: list(old_phases.get(phase, [])) for phase in PHASES if phase in old_phases}
    for phase, entries in wanted.phases.items():
        phases[phase] = [{"type": name, "max": maximum} for name, maximum in entries]
    saved_order = [phase for phase in saved.get("order", []) if phase in PHASES] \
        if isinstance(saved.get("order"), list) else []
    order = list(dict.fromkeys(wanted.order + saved_order + [phase for phase in PHASES if phase in phases]))
    teamreview = wanted.teamreview if wanted.teamreview is not None else boardsettings.saved_teammates(saved)
    partners = wanted.partners if wanted.partners is not None else boardsettings.saved_partners(saved)
    return {"phases": {phase: phases[phase] for phase in PHASES if phase in phases}, "teamreview": list(teamreview),
            "partners": list(partners), "order": order}


def up_command(agents: Mapping[str, Any]) -> str:
    """The ``kankan up …`` that names the saved configuration (``kankan start`` without a record prints it)."""
    found = agents.get("phases")
    phases: Dict[str, Any] = found if isinstance(found, dict) else {}
    order = [phase for phase in agents.get("order", []) if phase in phases] if isinstance(agents.get("order"), list) \
        else []
    words = []
    for phase in list(dict.fromkeys(order + [phase for phase in PHASES if phase in phases])):
        # a saved 1, also the legacy one of an entry without a maximum, stays explicit: replayed, it keeps capacity
        entries = [str(entry["type"]) if entry.get("max", LEGACY_MAX) == DEFAULT_MAX
                   else f"{entry['type']}:{entry.get('max', LEGACY_MAX)}"
                   for entry in phases[phase] if isinstance(entry, dict) and entry.get("type")]
        words.append(f"{phase}={','.join(entries)}")
    teamreview = boardsettings.saved_teammates(agents)
    if teamreview:
        words.append(f"{TEAMREVIEW}={','.join(teamreview)}")
    partners = boardsettings.saved_partners(agents)
    if partners:
        words.append(f"{PARTNERS}={','.join(partners)}")
    return "kankan up " + " ".join(words) if words else ""


# ---------------------------------------------------------------------- checks before saving

def harnesses_of(agents: Mapping[str, Any]) -> List[str]:
    found: List[str] = []
    for phase in PHASES:
        found += [harness for harness, _ in boardsettings.configured(agents, phase)]
    found += [name.split("-", 1)[0] for name in boardsettings.saved_teammates(agents)]
    found += [name.split("-", 1)[0] for name in boardsettings.saved_partners(agents)]
    return list(dict.fromkeys(found))


def preflight(project: Project, agents: Mapping[str, Any], adapters: Mapping[str, Adapter], say: Say = _quiet) -> None:
    """The offline checks of agents T§7.1 (a minimal ``doctor.preflight``): the command of each harness the
    configuration needs is on the agents' ``PATH`` (the adapter's loading already refused a command without its
    full-access arguments). Skipped with ``KANKAN_SKIP_PREFLIGHT=1`` (tests)."""
    say(messages.UP_PROGRESS_INSTALLATION)
    skip = os.environ.get("KANKAN_SKIP_PREFLIGHT") == "1"
    path = None if skip else instances.agent_path(project.paths)
    if path is not None:
        check_import(project, path)
    harnesses = harnesses_of(agents)
    say(messages.UP_PROGRESS_HARNESSES.format(harnesses=", ".join(harnesses)))
    if path is None:
        return
    missing = [f"{harness} ({adapters[harness].command[0]})" for harness in harnesses
               if harness in adapters and shutil.which(adapters[harness].command[0], path=path) is None]
    if missing:
        raise KankanError(Status.CONFIG_ERROR, messages.UP_HARNESS_MISSING.format(harnesses=", ".join(missing)))


IMPORT_CHECK_SECONDS = 60.0


def check_import(project: Project, path: str) -> None:
    """The import check of agents T§7.1: this installation's kankan, started as the dispatcher and the launchers are
    (``build.command``, the clone as working directory, the agents' ``PATH``), answers ``--version``; otherwise
    ``config_error`` with what it printed, before anything is saved or started."""
    argv = build.command("--version")
    try:
        proc = subprocess.run(argv, cwd=str(project.paths.repo), env=dict(os.environ, PATH=path),
                              capture_output=True, text=True, timeout=IMPORT_CHECK_SECONDS, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as err:
        raise KankanError(Status.CONFIG_ERROR, messages.UP_KANKAN_BROKEN.format(output=str(err)))
    if proc.returncode != 0:
        output = (proc.stderr or proc.stdout).strip().splitlines()[-5:]
        raise KankanError(Status.CONFIG_ERROR, messages.UP_KANKAN_BROKEN.format(output="\n".join(output)))


def _overlap(one: Path, other: Path) -> bool:
    return one == other or one in other.parents or other in one.parents


def check_worktree_root(project: Project) -> None:
    """The worktree root must not overlap kankan's state directory ``<gcd>/kankan``, in either direction
    (``config_error``): instances' worktrees there would be removed with kankan's state, or hide it."""
    root = Path(os.path.realpath(project.paths.worktree_root))
    state = Path(os.path.realpath(project.paths.kankan_dir))
    if _overlap(root, state):
        raise KankanError(Status.CONFIG_ERROR, messages.UP_WORKTREE_ROOT_OVERLAP.format(root=root, state=state))


# ---------------------------------------------------------------------- stale stops and give-ups

def instance_names(project: Project) -> List[str]:
    return sorted(ref[len(INSTANCE_PREFIX):] for ref in project.refs.list_raw(INSTANCE_PREFIX))


def clear_stale(project: Project, tmux: Optional[Tmux]) -> List[str]:
    """Agents T§7.1: ``stop_requested`` cleared in ``dispatcher.state.json`` and in every instance's state, and
    ``gave_up`` in every process record, the given-up supervisors' sessions closed (they keep their pane open to
    show the error), so the dispatcher starts them again; every instance's failed starts in a row are forgotten
    (assignment fallback T§2). Returns the instances (or ``dispatcher``) given up."""
    def clear(state: dispatcherstate.DispatcherState) -> None:
        state.stop_requested = False
    dispatcherstate.update(project.paths, clear)
    given_up: List[str] = []
    for name in instance_names(project):
        if not instances.NAME_RE.match(name):
            continue
        if instancestate.load_state(project.paths, name).stop_requested:
            instancestate.update_state(project.paths, name, lambda state: setattr(state, "stop_requested", False))
        instancestate.clear_start_failures(project.paths, name)  # assignment fallback F§4: the pause ends
        proc = instances.read_proc(project, name)
        if proc and proc.get("gave_up"):
            with instances.recovery_lock(project, name):
                proc = instances.read_proc(project, name)
                if proc and proc.get("gave_up"):
                    given_up.append(name)
                    if tmux is not None:
                        recorded = str(proc.get("tmux_session") or "")
                        for target in tmux_names.instance_session_targets(project, tmux, name, recorded):
                            tmux.kill_session_id(target)
                    instances.write_proc(project, name, gave_up=False)
    path = project.paths.kankan_dir / "dispatcher.proc.json"
    try:
        proc = read_json(path, None)
    except ValueError:
        proc = None
    if isinstance(proc, dict) and proc.get("gave_up"):
        given_up.append("dispatcher")
        _kill(project, tmux, [tmux_names.dispatcher_session(project.paths.project)])
        proc.pop("gave_up", None)
        proc.pop("gave_up_at", None)
        atomic_write_json(path, proc)
    if given_up:
        project.log("up_cleared_gave_up", instances=given_up)
    return given_up


def _kill(project: Project, tmux: Optional[Tmux], names: List[str]) -> None:
    if tmux is None:
        return
    mine = set(tmux_names.project_sessions(tmux, project.paths.repo))
    for name in names:
        if name in mine:
            tmux.kill_session(name)


# ---------------------------------------------------------------------- the dispatcher

def start_dispatcher(project: Project, tmux: Tmux, *, say: Say = _quiet) -> bool:
    """Under ``dispatcher-start.lock`` (never nested with the project lock), start the session ``kankan-<project>``
    running ``kankan supervisor --dispatcher`` with ``@kankan_repo`` set, unless a dispatcher holds
    ``dispatcher.lock`` or its session exists (one being started). True when a session was created."""
    repo = str(project.paths.repo)
    session = tmux_names.dispatcher_session(project.paths.project)
    with file_lock(project.paths.kankan_dir / "dispatcher-start.lock", timeout=60, what="dispatcher start lock"):
        if login.dispatcher_alive(project.paths) or session in tmux_names.project_sessions(tmux, repo):
            say(messages.UP_DISPATCHER_RUNNING)
            return False
        say(messages.UP_PROGRESS_DISPATCHER)
        tmux.new_session(session, repo, build.command("supervisor", "--dispatcher"),
                         env={"PATH": instances.agent_path(project.paths)})
        tmux.set_option(session, tmux_names.REPO_OPTION, repo)
    project.log("dispatcher_session_started", session=session)
    return True


class _Heartbeat:
    def __init__(self, say: Say, clock_now: Callable[[], float]) -> None:
        self.say: Say = say
        self.clock_now: Callable[[], float] = clock_now
        self.started_at: float = clock_now()
        self.next_seconds: int = HEARTBEAT_SECONDS

    def beat(self) -> None:
        elapsed = self.clock_now() - self.started_at
        while elapsed >= self.next_seconds:
            self.say(messages.UP_PROGRESS_STILL.format(seconds=self.next_seconds))
            self.next_seconds += HEARTBEAT_SECONDS


def wait_started(project: Project, before: int, tmux: Optional[Tmux], *, adapters: Mapping[str, Adapter],
                 say: Say = _quiet, clock_now: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep) -> Tuple[List[str], List[str]]:
    """Wait for the dispatcher's next completed cycle (its ``cycle`` counter beyond ``before``), then for each
    instance that cycle started to have its agent ready (``launcher_state`` past ``starting``) within the adapter's
    ``start_timeout_seconds`` plus 30 seconds. While the last cycle left a card waiting for the usage of a harness
    (harness-usage T§7) the wait goes on, its deadline grown once by ``usage.READ_SECONDS``, and collects the
    instances of every cycle. Returns (started, not started); ``needs_action`` when no cycle completes in time."""
    session = tmux_names.dispatcher_session(project.paths.project)
    cycle_seconds = project.settings.get("wait_poll_seconds") + CYCLE_SLACK_SECONDS
    say(messages.UP_PROGRESS_CYCLE.format(seconds=int(cycle_seconds)))
    heartbeat = _Heartbeat(say, clock_now)
    deadline = heartbeat.started_at + cycle_seconds
    start_by = clock_now() + DISPATCHER_START_SECONDS
    seen = before
    started: List[str] = []
    reading = False
    while True:
        state = dispatcherstate.load(project.paths)
        if state.cycle > seen:
            seen = state.cycle
            started += [name for name in state.started if instances.NAME_RE.match(name) and name not in started]
            if dispatcher.READING_USAGE not in state.reasons.values():
                break
            if not reading:
                reading = True
                deadline += usage.READ_SECONDS
        if seen == before:
            alive = login.dispatcher_alive(project.paths)
            if not alive and clock_now() >= start_by and (
                    tmux is None or session not in tmux_names.project_sessions(tmux, project.paths.repo)):
                raise KankanError(Status.NEEDS_ACTION, messages.UP_DISPATCHER_NOT_STARTED.format(session=session))
        if clock_now() >= deadline:
            if seen == before:
                raise KankanError(Status.NEEDS_ACTION, messages.UP_NO_CYCLE.format(session=session))
            say(messages.UP_READING_USAGE)
            break
        heartbeat.beat()
        sleep(POLL_SECONDS)
    if started:
        say(messages.UP_WAITING_INSTANCES.format(instances=", ".join(started)))
    heartbeat = _Heartbeat(say, clock_now)
    limits = {}
    for name in started:
        harness = instances.parse_name(name)[1]
        timeout = adapters[harness].start_timeout_seconds if harness in adapters else 120
        limits[name] = clock_now() + timeout + START_SLACK_SECONDS
    pending = list(started)
    while pending:
        for name in list(pending):
            launcher_state = instancestate.load_state(project.paths, name).launcher_state
            if launcher_state not in (None, "starting"):
                pending.remove(name)
        if not pending or all(clock_now() >= limits[name] for name in pending):
            break
        heartbeat.beat()
        sleep(POLL_SECONDS)
    ready = [name for name in started if name not in pending]
    return ready, pending


# ---------------------------------------------------------------------- up

Starter = Callable[["Project", Tmux], bool]
Waiter = Callable[..., Tuple[List[str], List[str]]]


def up(project: Project, items: List[str], *, tmux: Optional[Tmux] = None, say: Say = _quiet,
       start: Optional[Starter] = None, wait: Optional[Waiter] = None, announced: bool = False) -> Dict[str, Any]:
    """``kankan up`` (agents T§7.1). ``start`` and ``wait`` replace the dispatcher's start and the wait (tests)."""
    if not announced:
        say(messages.UP_PROGRESS_START)
    tmux = tmux or Tmux()
    wanted = parse_wanted(items)
    adapters = boardsettings.adapters_for(project)
    named_types, teamreview, partners = validate(wanted, adapters)
    with project_lock(project.paths):
        cfg = project.reload_config()
        saved = cfg.agents if isinstance(cfg.agents, dict) else {}
        if not items and not (saved.get("phases") if isinstance(saved, dict) else None):
            raise KankanError(Status.USAGE_ERROR, messages.UP_NOTHING_SAVED.format(example=messages.UP_EXAMPLE))
        agents = merged(saved, wanted) if items else dict(saved)
    check_worktree_root(project)
    preflight(project, agents, adapters, say=say)
    say(messages.UP_PROGRESS_SAVING)
    with settings_setup.construction_lock(project):
        # held from the save to the end of the construction: an overlapping `up` saves and ticks before or after
        with project_lock(project.paths):
            # merged again with the configuration as it is now: an `up` that saved meanwhile keeps its phases
            cfg = project.reload_config()
            current = cfg.agents if isinstance(cfg.agents, dict) else {}
            agents = merged(current, wanted) if items else dict(current or agents)
            cfg.agents = agents
            save_config(project.paths, cfg)
        project.cfg.agents = agents
        say(messages.UP_PROGRESS_BOARD)
        reports = settings_setup.apply_seeds(project, agents, teamreview, partners=partners,
                                             named=list(wanted.phases), say=say, progress=say)
    accepted = _accept_costs(project, named_types, teamreview, partners)
    alerts.reset(project)
    given_up = clear_stale(project, tmux)
    before = dispatcherstate.load(project.paths).cycle
    started_session = (start or partial(start_dispatcher, say=say))(project, tmux)
    ready, failed = (wait or wait_started)(project, before, tmux, adapters=adapters, say=say)
    project.log("up", agents=agents, dispatcher_started=started_session, started=ready, failed=failed,
                given_up=given_up)
    report = {"agents": agents, "dispatcher_started": started_session, "started": ready, "not_started": failed,
              "given_up_cleared": given_up, "settings": reports, "effective": boardsettings.effective_lines(project),
              "cost_accepted": accepted,
              "free": free_types(adapters, [t for types in named_types.values() for t in types]
                                 + (teamreview or []) + (partners or []))}
    if failed:
        raise KankanError(Status.NEEDS_ACTION, messages.UP_NOT_STARTED.format(instances=", ".join(failed)), report)
    return report


def up_text(report: Dict[str, Any]) -> str:
    lines = [messages.UP_SAVED.format(command=up_command(report["agents"]))]
    lines.append(messages.UP_DISPATCHER_STARTED if report["dispatcher_started"] else messages.UP_DISPATCHER_RUNNING)
    lines += [f"  {line}" for line in report.get("effective", [])]
    if report["started"]:
        lines.append(messages.UP_STARTED.format(instances=", ".join(report["started"])))
    if report["given_up_cleared"]:
        lines.append(messages.UP_GAVE_UP_CLEARED.format(instances=", ".join(report["given_up_cleared"])))
    if report.get("free"):
        lines.append(messages.UP_FREE.format(types=", ".join(name + messages.FREE_MARK for name in report["free"])))
    if report.get("cost_accepted"):
        lines.append(messages.UP_COST_ACCEPTED.format(types=", ".join(report["cost_accepted"])))
    return "\n".join(lines)


def free_types(adapters: Mapping[str, Adapter], types: List[AgentType]) -> List[str]:
    """devin-harness T§8 "Marks": the names among ``types`` whose model the catalog says is free, each once."""
    found: List[str] = []
    for agent_type in types:
        adapter = adapters.get(agent_type.harness)
        model = adapter.models.get(agent_type.model) if adapter is not None else None
        if model is not None and model.get("cost") == "free" and agent_type.name not in found:
            found.append(agent_type.name)
    return found


def _accept_costs(project: Project, phases: Mapping[str, List[AgentType]], teamreview: Optional[List[AgentType]],
                  partners: Optional[List[AgentType]]) -> List[str]:
    """devin-harness T§8 "End": a type this ``up`` names for a card whose cost refusal of that type is active is
    accepted with its cost (``boardsettings.accept_cost``). Returns ``<card key>=<type>`` for each acceptance."""
    named: List[Tuple[str, AgentType]] = [(phase, t) for phase, types in phases.items() for t in types]
    named += [(TEAMREVIEW, t) for t in teamreview or []] + [(PARTNERS, t) for t in partners or []]
    return [f"{key}={agent_type.name}" for key, agent_type in named
            if boardsettings.cost_refused(project, key, agent_type) and boardsettings.accept_cost(project, key, agent_type)]


def start_help(cwd: Path, intro: str) -> str:
    """The commands that start the agents: ``kankan init <board-url>`` first in an unbound clone, then the ``up`` of
    the saved configuration (or its example)."""
    from kankan.config import discover, load_config
    lines = [intro]
    try:
        agents = load_config(discover(cwd)).agents
    except KankanError:
        lines.append("  kankan init <board-url>")
        agents = {}
    command = up_command(agents) if isinstance(agents, dict) else ""
    lines.append(f"  {command or messages.UP_EXAMPLE}")
    return "\n".join(lines)



# ---------------------------------------------------------------------- autostart (agents T§7.2)

def unit_name(paths: Paths) -> str:
    """``kankan-up@<project>.service``, the project name sanitized as in session names."""
    return f"kankan-up@{tmux_names.sanitize_project(paths.project)}.service"


def unit_path(paths: Paths) -> Path:
    return Path(os.path.expanduser("~")) / ".config" / "systemd" / "user" / unit_name(paths)


SYSTEM_PATH = ("/usr/local/bin", "/usr/bin", "/bin")


def unit_search_path(project: Project) -> str:
    """The unit's ``PATH``: the directories of ``kankan`` and of each harness's command, as this process finds
    them (a harness can be enabled on a card later), then the system directories."""
    found: List[str] = []
    for command in ["kankan"] + [adapter.command[0] for adapter in boardsettings.adapters_for(project).values()
                                 if adapter.command]:
        where = shutil.which(command)
        if where:
            found.append(str(Path(where).parent))
    return os.pathsep.join(dict.fromkeys(found + list(SYSTEM_PATH)))


def unit_exec() -> str:
    """The unit's command: this installation's kankan, the bootstrap quoted for systemd, running ``up``."""
    return f'{sys.executable} -c "{build.BOOTSTRAP}" up'


def unit_content(project: Project) -> str:
    """The unit ``autostart enable`` writes (deterministic for a project, its configuration and this ``PATH``): a
    oneshot running ``kankan up`` without arguments in the clone, so it starts the saved configuration."""
    return (f"[Unit]\nDescription=kankan agents for {project.paths.project}\nAfter=network-online.target\n\n"
            f"[Service]\nType=oneshot\nRemainAfterExit=yes\nWorkingDirectory={project.paths.repo}\n"
            f"Environment=PATH={unit_search_path(project)}\n"
            f"ExecStart={unit_exec()}\n\n[Install]\nWantedBy=default.target\n")


def systemctl(*args: str) -> None:
    try:
        proc = subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as err:
        raise KankanError(Status.NEEDS_ACTION, messages.SYSTEMCTL_FAILED.format(args=" ".join(args), error=err))
    if proc.returncode != 0:
        raise KankanError(Status.NEEDS_ACTION, messages.SYSTEMCTL_FAILED.format(args=" ".join(args),
                                                                               error=proc.stderr.strip()))


def autostart_enable(project: Project) -> List[str]:
    """Write the unit, reload systemd and enable it; a warning when lingering is off (the agents start at login)."""
    if not boardsettings.configured(project.cfg.agents, "impl"):
        raise KankanError(Status.USAGE_ERROR, messages.UP_NOTHING_SAVED.format(example=messages.UP_EXAMPLE))
    path = unit_path(project.paths)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(unit_content(project))
    systemctl("daemon-reload")
    systemctl("enable", unit_name(project.paths))
    warnings = []
    if shutil.which("loginctl"):
        proc = subprocess.run(["loginctl", "show-user", os.environ.get("USER", ""), "-p", "Linger"],
                              capture_output=True, text=True)
        if proc.stdout.strip() == "Linger=no":
            warnings.append(messages.AUTOSTART_NO_LINGER)
    project.log("autostart_enabled", unit=unit_name(project.paths))
    return warnings


def autostart_disable(paths: Paths) -> bool:
    """Disable and delete the unit; True when there was one. ``needs_action`` when ``systemctl`` fails."""
    path = unit_path(paths)
    if not path.exists():
        return False
    systemctl("disable", unit_name(paths))
    path.unlink()
    systemctl("daemon-reload")
    return True
