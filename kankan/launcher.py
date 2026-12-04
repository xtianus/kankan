"""``kankan launcher``: holds the seat, starts the agent and drives its cycle (spec §8.3–§8.6).

The launcher shares the pane's terminal with the agent, so it never prints while the
agent runs: events go to the audit log. It is single-threaded (``preexec_fn`` is used
to prepare the agent process).
"""

from __future__ import annotations

import os
import signal
import subprocess
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, NoReturn, Optional, Set, Tuple

from kankan.boardconfig import CheckRequest
from kankan.boardreader import LIVE, max_age
from kankan import boardconfig, boardsettings, cards, cardsections_feedback, clock, labels, login, messages, model_catalog, modelcheck, notify, procutil, seats, workflow
from kankan.adapters import Adapter, Classification, ModelEffort, classify, expiring, harness_excerpt, load_adapter, start_command, tail
from kankan.config import Config, check_lists, check_registry
from kankan.errors import KankanError, Status
from kankan.modelcheck import CheckResult
from kankan.project import Project
from kankan.seats import Lease
from kankan.seatstate import SeatState, load_state, update_state
from kankan.tmux import Tmux, session_name
from kankan.trello import Snapshot

STATES = ("starting", "idle", "working", "waiting_human", "limited", "suspending", "closing", "stopping", "logged_out")
FROZEN_STATES = ("working", "suspending", "waiting_human", "closing", "limited", "qa_waiting")  # agentlogin T§13 "Freeze"
PAUSE_TIMERS = ("ready_since", "unknown_since", "waiting_since", "closing_since", "working_since", "idle_since",
                "start_deadline", "settle_ready")


def _screen_poll() -> float:
    """Seconds between two steps of the main loop: 1 s. Tests shorten it with ``KANKAN_SCREEN_POLL`` (a number
    from 0.05 to 1; any other value is ignored), since their launchers run as real processes (developer manual §1)."""
    try:
        value = float(os.environ.get("KANKAN_SCREEN_POLL", ""))
    except ValueError:
        return 1.0
    return value if 0.05 <= value <= 1.0 else 1.0


SCREEN_POLL = _screen_poll()
FATAL_EXIT = 3  # configuration problems: the supervisor does not restart the launcher
# Restart phase at the moment the old agent was found dead → how it ended (audit event `agent_restart`).
RESTART_ENDINGS = {'wait_exit': 'exit_command', 'term': 'sigterm', 'kill': 'sigkill'}


def _wall() -> float:
    return time.time()


def _supervisor_pid() -> Optional[int]:
    """The parent, only if it is the kankan supervisor (never record e.g. the user's shell)."""
    parent = os.getppid()
    return parent if os.environ.get("KANKAN_SUPERVISOR_PID") == str(parent) else None


class Launcher:
    PLANNED_RESTART_STATES: tuple[str, ...] = ('idle',)  # states in which a changed pair gets a fresh CLI version for a restart
    next_comment_poll: float  # set by forward.step (read with a default until then)

    def __init__(self, project: Project, adapter: Adapter, tmux: Tmux, agent_type: str, seat: Optional[str] = None) -> None:
        self.project: Project = project
        self.adapter: Adapter = adapter
        self.tmux: Tmux = tmux
        self.type: str = agent_type
        self.wanted_seat: Optional[str] = seat
        self.lease: Optional[Lease] = None
        self.agent: Optional[subprocess.Popen] = None
        self.pane: Optional[str] = os.environ.get("TMUX_PANE")
        self.session: Optional[str] = None
        self.state: str = "starting"
        self.prev_state: Optional[str] = None
        self.task: Optional[dict[str, Any]] = None
        self.pending_writes: list[Any] = []  # texts to paste, in order, for the current assignment
        self.next_tick: float = 0.0
        self.next_board_check: float = 0.0
        self.ready_since: Optional[float] = None
        self.unknown_since: Optional[float] = None
        self.inactivity_reported: bool = False
        self.known_answered: Optional[str] = None
        self.trust_warned: bool = False
        self.stop_after_task: bool = False
        self.stop_error: Optional[str] = None  # the configuration error that made the launcher stop (alerts T§30.3)
        self.seat_name: Optional[str] = seat
        self.idle_since: float = clock.monotonic()
        self.resume_label: Optional[str] = None
        self.last_screen: str = ""
        self.next_lease_check: float = 0.0
        self.adapters: dict[Any, Any] = {}
        self.versions: dict[Any, Any] = {}
        self.version_due: dict[Any, Any] = {}
        self.version_known: set[Any] = set()
        self.catalogs: dict[Any, Any] = {}
        self.probes: dict[Any, Any] = {}
        self.restart: Optional[Dict[str, Any]] = None  # the phases of a planned restart (``restart_step``)
        self.running_pair: Optional[ModelEffort] = None
        self.spawning_pair: Optional[ModelEffort] = None
        self.start_deadline: Optional[float] = None
        self.unsafe: bool = False
        self.assignment_version_pair: Optional[Tuple[Tuple[str, str, str], ...]] = None
        self.prepared: Optional[dict[str, Any]] = None  # claimed task whose activation has not succeeded yet (keeps its pinned pair)
        self.next_activation: float = 0.0
        self.next_flush: float = 0.0
        self.exit_now: bool = False
        self.refresh_error: Optional[tuple[Status, str]] = None
        self.recorded_checks: dict[Any, Any] = {}
        # the login pause (T§31.11, agentlogin T§3, T§13)
        self.coordinator: Optional[login.Coordinator] = None
        self.login_check: Optional[login.Check] = None
        self.login_in_until: float = 0.0  # a passing login check: a logged-out screen counts as unknown until then
        self.pause_since: Optional[float] = None
        self.pause_types: Set[str] = set()
        self.login_restarting: bool = False
        self.resend: bool = False  # the pending prompt is sent again to an active task (no revalidation)
        self.settle_required: bool = False
        self.settle_ready: Optional[float] = None
        self.next_expiring_note: float = 0.0
        self.harness: Optional[Dict[str, Any]] = None  # agentlogin T§7: the harness prompt seen during this task

    # ------------------------------------------------------------------ helpers
    @property
    def cfg(self) -> Config:
        return self.project.cfg

    @property
    def held_lease(self) -> Lease:
        """The seat's lease, held from start to shutdown."""
        if self.lease is None:
            raise KankanError(Status.INTERNAL_ERROR, messages.INTERNAL_STATE.format(what="the launcher holds no seat"))
        return self.lease

    @property
    def held_task(self) -> Dict[str, Any]:
        """The assigned task, in the states that have one."""
        if self.task is None:
            raise KankanError(Status.INTERNAL_ERROR, messages.INTERNAL_STATE.format(what="the launcher has no task"))
        return self.task

    def log(self, event: str, /, **fields: Any) -> None:
        self.project.log(event, seat=self.lease.seat if self.lease else None, **fields)

    def set_state(self, state: str) -> None:
        if state != self.state:
            self.log("launcher_state", old=self.state, new=state)
        self.state = state
        if self.lease:
            update_state(self.project.paths, self.held_lease.seat, lambda s: setattr(s, "launcher_state", state))

    def screen(self) -> Classification:
        text = self.tmux.capture(self.pane) if self.pane else ""
        self.last_screen = text
        return classify(self.adapter, text, self.cfg.tail_lines, clock.now())

    def quiet(self) -> bool:
        """No attached client typed during the last ``write_quiet_seconds``."""
        if not self.session:
            return True
        activity = self.tmux.client_activity(self.session)
        return activity is None or _wall() - activity >= self.cfg.write_quiet_seconds

    def can_write(self, cls: Classification, queue: bool = False) -> bool:
        ready = cls.state == "ready" or (queue and self.adapter.queue_while_working and cls.state == "working")
        if ready and self.settle_required:  # agentlogin T§13: the first write after a login restart
            now = clock.monotonic()
            if cls.state != "ready":
                self.settle_ready = None
                return False
            self.settle_ready = self.settle_ready or now
            if now - self.settle_ready < self.cfg.ready_settle_seconds:
                return False
            self.settle_required, self.settle_ready = False, None
        elif self.settle_required:
            self.settle_ready = None
        return ready and self.quiet()

    def paste(self, text: str) -> None:
        self.tmux.paste(self.pane, text, self.adapter.submit_key)
        self.log("pane_write", text=text[:200])

    # ------------------------------------------------------------------ startup
    def start(self) -> None:
        """§8.3: checks, seat occupation, session rename, agent start."""
        procutil.set_child_subreaper()
        snap = self.project.board.snapshot(LIVE)
        check_registry(self.cfg, snap.desc)
        check_lists(self.cfg, snap.lists)
        from kankan import worktrees
        main_wts = worktrees.main_checked_out(self.project.paths.repo, self.cfg.integration_branch)
        pids = {"launcher": os.getpid(), "supervisor": _supervisor_pid(), "sid": seats.pane_sid()}
        self.lease = self.acquire(pids)
        self.seat_name = self.lease.seat  # kept after shutdown releases the lease (alerts T§30.3)
        self.project.reload_config()
        # A stale stop of a previous run is cleared before `starting` is published: a stop requested once the seat
        # shows `starting` must never be erased (`kankan seat stop <seat>` during startup).
        update_state(self.project.paths, self.held_lease.seat, lambda s: setattr(s, "stop_requested", False))
        self.set_state('starting')
        if main_wts:
            self.log("main_checked_out", paths=[str(p) for p in main_wts])
        self._resume_block_journal()
        if self.pane:
            current = self.tmux.run(["display-message", "-p", "-t", self.pane, "#{session_name}"]).stdout.strip()
            wanted = session_name("ai-", self.project.paths.project, self.held_lease.seat)
            if current != wanted:
                if self.tmux.has_session(wanted):
                    owner = self.tmux.get_option(wanted, "@kankan_repo")
                    raise KankanError(Status.CONFIG_ERROR, f"tmux session {wanted} already exists"
                                      + (f" for {owner}; set project_name in config.json" if owner else ""))
                self.tmux.rename_session(current, wanted)
            self.session = wanted
            self.tmux.set_option(wanted, "@kankan_repo", str(self.project.paths.repo))
        self._drop_interrupted_forward()
        def clear_restart(state: SeatState) -> None:
            state.planned_restart = None
            state.running_selection = None
        update_state(self.project.paths, self.held_lease.seat, clear_restart)
        self.check_start_deadline = clock.monotonic() + self.adapter.model_check_timeout_seconds
        boardsettings.apply_read(self.project, boardsettings.from_snapshot(self.project, snap), boardsettings.adapters_for(self.project.paths))
        self.settings_step()

    def acquire(self, pids: Dict[str, Optional[int]]) -> Lease:
        """Occupy the seat (hook: the Q&A launcher occupies its ``<type>-qa`` seat)."""
        return seats.acquire(self.project, self.type, self.wanted_seat, pids=pids, create=not seats.existing_only())

    def _resume_block_journal(self) -> None:
        state = load_state(self.project.paths, self.held_lease.seat)
        if state.block_journal:
            try:
                from kankan import integrate
                integrate.resume_block(self.project, self.held_lease)
            except KankanError as err:
                self.log("block_resume_failed", error=err.message)

    def _drop_interrupted_forward(self) -> None:
        """A forward recorded as ``sending`` may have reached the agent: never send it twice (§14.3)."""
        def drop(state: SeatState) -> bool:
            if state.pending_forward and state.pending_forward.get("status") == "sending":
                state.pending_forward = None
                return True
            return False
        if update_state(self.project.paths, self.held_lease.seat, drop):
            self.log("forward_dropped")

    def spawn_agent(self, pair: ModelEffort) -> None:
        worktree = self.project.paths.seat_worktree(self.held_lease.seat)
        seats.write_agent_file(self.project, self.held_lease.seat, self.held_lease.session, worktree)
        env = dict(os.environ)
        env.update(KANKAN_SEAT=self.held_lease.seat, KANKAN_SESSION=self.held_lease.session,
                   KANKAN_PROJECT=self.project.paths.project)
        from kankan.agents_cmd import agent_path
        env["PATH"] = agent_path(env.get("PATH", "/usr/bin:/bin"), self.project.paths)
        env.pop("KANKAN_SUPERVISOR_PID", None)
        launcher_pid = os.getpid()

        def child_setup() -> None:
            procutil.set_pdeathsig(signal.SIGKILL)
            if os.getppid() != launcher_pid:
                os._exit(1)
            for sig in (signal.SIGINT, signal.SIGTSTP, signal.SIGQUIT):
                signal.signal(sig, signal.SIG_DFL)

        command = self.agent_command(pair)
        if self.pane and os.isatty(1):
            # The old agent has exited; discard its visible ready prompt before watching the replacement.
            os.write(1, b"\x1b[2J\x1b[H")
        self.agent = subprocess.Popen(command, cwd=str(worktree), env=env, preexec_fn=child_setup)
        self.spawning_pair = pair
        self.start_deadline = clock.monotonic() + self.adapter.start_timeout_seconds
        self.ready_since = self.unknown_since = None
        self.known_answered = None
        self.inactivity_reported = False
        seats.write_proc(self.project, self.held_lease.seat, agent=self.agent.pid)
        self.log("agent_started", pid=self.agent.pid, command=command)

    def agent_command(self, pair: ModelEffort) -> List[str]:
        """The agent's command line (hook: Q&A seats add the cache reporter's settings)."""
        return start_command(self.adapter, pair)

    def own_children(self) -> Set[int]:
        objects = [self.agent, *(p.process for p in self.versions.values()), *(p.process for p in self.catalogs.values()),
                   *(p.process for _, p in self.probes.values()), self.login_check.process if self.login_check else None]
        return {p.pid for p in objects if p is not None} | modelcheck.poll_retired() \
            | (self.coordinator.children() if self.coordinator else set())

    def own_roles(self) -> Tuple[str, ...]:
        """The board-settings roles whose pairs this seat runs; the others never start a check or a restart."""
        return ('implementation', 'review')

    def settings_step(self) -> None:
        self.adapters = boardsettings.adapters_for(self.project.paths)
        self.adapter = self.adapters[self.type]
        requests = boardsettings.poll(self.project, self.adapters)
        state = boardconfig.load(self.project.paths)
        own = self.own_roles()
        values = {role: value for role, value in boardconfig._values(
            state, boardconfig.schema(self.adapters, boardconfig.ROLES)).items() if role in own}
        requests = [request for request in requests if request.role in own]
        if not requests:
            requests = [boardconfig.CheckRequest(role, name, pair, state.settings.get(role, {}).get('revision', 0))
                        for role, value in values.items() for name, pair in value.items()]
        now = clock.monotonic()
        for name, pending in list(self.versions.items()):
            version = pending.poll()
            if version is not None:
                self.versions.pop(name)
                self.version_due[name] = now + self.adapters[name].model_check_retry_seconds
                if version:
                    self.version_known.add(name)
                    catalog = model_catalog.start_refresh(self.project.paths, name, version)
                    if catalog:
                        self.catalogs[name] = catalog
                else:
                    self.version_known.discard(name)
        for name, pending in list(self.catalogs.items()):
            if pending.poll():
                self.catalogs.pop(name)
                self.adapters[name] = load_adapter(self.project.paths, name, read_only=True)
        for name, adapter in self.adapters.items():
            if name not in self.versions and now >= self.version_due.get(name, 0):
                self.versions[name] = modelcheck.start_version(adapter)
        pair = values.get('implementation', {}).get(self.type)
        # A claim that needs a restart gets a fresh polled CLI version before it is eligible.
        if self.running_pair and self.state in self.PLANNED_RESTART_STATES:
            changed = tuple(sorted((r, p.model, p.effort) for r, value in values.items()
                                   if (p := value.get(self.type)) is not None and p != self.running_pair))
            if changed and changed != self.assignment_version_pair and self.type not in self.versions:
                self.assignment_version_pair = changed
                self.versions[self.type] = modelcheck.start_version(self.adapter)
        for key, (request, pending) in list(self.probes.items()):
            result = pending.poll()
            if result is not None:
                boardsettings.record_check(self.project, request, result)
                self.probes.pop(key)
        for request in requests:
            name = request.agent_type
            if name not in self.version_known or name in self.versions or name in self.catalogs:
                continue
            adapter = self.adapters[name]
            result = modelcheck.cached(adapter, request.pair)
            if result is None:
                self.record_cached(request, modelcheck.CheckResult('unchecked', modelcheck._version(adapter)), now)
            if result and result.status in ('passed', 'failed'):
                self.record_cached(request, result, now)
                continue
            key = (name, request.pair.model, request.pair.effort, modelcheck._version(adapter))
            if key not in self.probes:
                pending = modelcheck.start(adapter, request.pair)
                if pending:
                    self.probes[key] = (request, pending)
        if state.pending:
            boardsettings.drain_actions(self.project)

    def record_cached(self, request: CheckRequest, result: CheckResult, now: float) -> None:
        """Record an unchanged cached result at most once per settings poll interval (each record takes the project lock)."""
        key = (request.role, request.agent_type, request.pair, request.revision)
        value = (result.status, result.version, result.message)
        previous = self.recorded_checks.get(key)
        if previous and previous[0] == value and now - previous[1] < self.cfg.settings_poll_seconds:
            return
        boardsettings.record_check(self.project, request, result)
        self.recorded_checks[key] = (value, now)

    def refresh_settings(self) -> None:
        """Reload local configuration and poll the board settings; an error never ends a running task."""
        try:
            self.project.reload_config()
            self.settings_step()
        except KankanError as err:
            if (err.status, err.message) != self.refresh_error:
                self.log("settings_refresh_failed", status=err.status.value, error=err.message)
            self.refresh_error = (err.status, err.message)
            if err.status == Status.CONFIG_ERROR:
                self.config_stop(err)  # as a configuration error in a tick: stop once the seat is idle
            return
        self.refresh_error = None

    def startup_roles(self) -> List[str]:
        """The roles whose pairs may start the agent, in order (hook): the held card's role, else both."""
        refs = workflow.card_refs(self.project)
        held = [v.meta.get('phase') for v in refs.values() if v.meta.get('owner') == self.held_lease.seat and v.meta.get('phase') in ('impl', 'review')]
        if held:
            return ['review' if 'review' in held else 'implementation']
        return ['implementation', 'review']

    def startup_step(self, cls: Classification) -> None:
        if self.agent is None:
            roles = self.startup_roles()
            if self.type in self.version_known and self.type not in self.versions and self.type not in self.catalogs:
                for role in roles:
                    pair = boardconfig.effective(self.project.paths, role).get(self.type)
                    if pair and not boardsettings.role_block(self.project, self.type, role, pair):
                        self.spawn_agent(pair)
                        return
            pending = self.type in self.versions or self.type in self.catalogs or any(key[0] == self.type for key in self.probes)
            if not pending or clock.monotonic() >= self.check_start_deadline:
                self.failed_start('no verified model/effort combination is available')
            return
        if self.agent.poll() is not None:
            self.failed_start('agent exited before readiness')
        if self.start_deadline is not None and clock.monotonic() >= self.start_deadline:
            self.failed_start('agent did not become ready before its startup deadline')
        if cls.state == 'ready':
            self.agent_ready()

    def agent_ready(self) -> None:
        running = self.running_pair = self.spawning_pair
        if running is None:  # set by spawn_agent before the agent can be ready
            raise KankanError(Status.INTERNAL_ERROR, messages.INTERNAL_STATE.format(what="no agent was spawned"))

        def record_running(state: SeatState) -> None:
            state.running_selection = running.to_dict()
            state.planned_restart = None
        update_state(self.project.paths, self.held_lease.seat, record_running)
        state = load_state(self.project.paths, self.held_lease.seat)
        for card_id, causes in state.label_causes.items():
            if causes.get(self.cfg.label_error, {}).get('cause') == 'startup':
                try:
                    labels.clear_label(self.project, card_id, self.cfg.label_error, 'startup', self.held_lease.seat)
                except KankanError as err:
                    self.log("label_failed", error=err.message)
        self.set_state('idle')
        self.next_tick = 0.0

    def failed_start(self, reason: str, survivors: Optional[List[int]] = None) -> NoReturn:
        if survivors:
            self.mark_unavailable(survivors)
        prepared = self.prepared
        pair = ModelEffort(prepared['model'], prepared['effort']) if prepared else self.spawning_pair
        # a planned restart without a card (the Q&A seat between conversations) has no card to label
        if prepared and pair and prepared.get('card') and prepared.get('ref_oid'):
            try:
                card = self.project.board.card(prepared['card'], LIVE)
                if card:
                    text = messages.MODEL_START_FAILED.format(type=self.type, model=pair.model, effort=pair.effort, reason=reason)
                    if self.cfg.label_error not in card.label_ids:
                        labels.set_label(self.project, card.id, self.cfg.label_error, 'startup', self.held_lease.seat,
                                         comment=text, op_id='startup-' + prepared['ref_oid'])
                    else:
                        self.project.trello.comment_once(card.id, text, 'startup-' + prepared['ref_oid'])
            except KankanError as err:
                self.log("label_failed", error=err.message)
        raise KankanError(Status.NEEDS_ACTION, messages.MODEL_START_UNAVAILABLE.format(reason=reason))

    def begin_restart(self, prepared: Dict[str, Any]) -> None:
        self.prepared = prepared
        agent = self.agent
        if agent is None:  # a restart replaces a running agent
            raise KankanError(Status.INTERNAL_ERROR, messages.INTERNAL_STATE.format(what="no agent to restart"))
        self.restart = {'phase': 'exit', 'pid': agent.pid, 'start': procutil.start_time(agent.pid),
                        'targets': procutil.agent_tree(agent.pid, procutil.start_time(agent.pid),
                            keep=self.adapter.restart_keep, own=self.own_children())}
        update_state(self.project.paths, self.held_lease.seat, lambda state: setattr(state, 'planned_restart', dict(prepared)))
        self.set_state('starting')

    def restart_step(self, cls: Classification) -> bool:
        restart, agent, prepared = self.restart, self.agent, self.prepared
        if restart is None or agent is None or prepared is None:  # set by begin_restart, then spawn_agent
            raise KankanError(Status.INTERNAL_ERROR, messages.INTERNAL_STATE.format(what="no restart in progress"))
        now = clock.monotonic()
        if restart['phase'] == 'ready':
            if agent.poll() is not None:
                self.failed_start('replacement agent exited before readiness')
            if self.start_deadline is not None and now >= self.start_deadline:  # set by spawn_agent
                self.failed_start('replacement agent did not become ready before its startup deadline')
            if cls.state == 'ready':
                self.agent_ready()
                self.restart = None
                self.after_restart_ready(cls)
                self.login_restarting = False
                return True
            return False
        if agent.poll() is None:
            if restart['phase'] == 'exit':
                if self.can_write(cls):
                    self.paste(self.adapter.exit_command)
                    restart.update(phase='wait_exit', deadline=now+self.adapter.exit_timeout_seconds)
                    return False
                if not restart.get('force'):
                    return False
                # agentlogin T§5: a screen that is not ready gets no exit command; the agent is terminated
                restart.update(phase='wait_exit', deadline=now)
            if now >= restart.get('deadline', now+1):
                sig = signal.SIGKILL if restart['phase'] == 'term' else signal.SIGTERM
                if procutil.alive(restart['pid'], restart['start']):
                    os.kill(restart['pid'], sig)
                if restart['phase'] == 'kill':
                    self.failed_start('old agent survived termination', [restart['pid']])
                restart.update(phase='kill' if sig == signal.SIGKILL else 'term', deadline=now+(2 if sig == signal.SIGKILL else seats.KILL_GRACE))
            return False
        # How the old agent ended, recorded once: its exit command, a signal, or on its own before the command.
        restart.setdefault('ended', RESTART_ENDINGS.get(restart['phase'], 'died'))
        targets = dict(restart['targets'])
        targets.update(procutil.agent_tree(restart['pid'], restart['start'], keep=self.adapter.restart_keep, own=self.own_children()))
        live = [(pid, start) for pid, start in targets.items() if pid != restart['pid'] and procutil.alive(pid, start)]
        restart['targets'] = list(targets.items())
        if live:
            if restart['phase'] not in ('cleanup_term', 'cleanup_kill'):
                procutil._signal_all([pid for pid, _ in live], signal.SIGTERM)
                restart.update(phase='cleanup_term', deadline=now+seats.KILL_GRACE)
            elif now >= restart['deadline']:
                if restart['phase'] == 'cleanup_kill':
                    self.failed_start('agent descendants survived termination', [pid for pid, _ in live])
                procutil._signal_all([pid for pid, _ in live], signal.SIGKILL)
                restart.update(phase='cleanup_kill', deadline=now+2)
            return False
        pair = ModelEffort(prepared['model'], prepared['effort'])
        self.log("agent_restart", old_pid=restart['pid'], ended=restart['ended'], model=pair.model, effort=pair.effort)
        self.spawn_agent(pair)
        restart['phase'] = 'ready'
        return False

    def after_restart_ready(self, cls: Classification) -> None:
        """The replacement agent is ready (hook): activate the prepared task; after a login restart, send the held
        task's prompt again once the screen has settled (agentlogin T§5)."""
        if self.login_restarting:
            self.prepared = None
            if self.task is not None:
                self.pending_writes = [messages.PROMPT]
                self.resend = True
                self.settle_required, self.settle_ready = True, None
            return
        if login.paused(self.project.paths):
            return  # agentlogin T§3: the claimed task is activated by idle() after the pause
        self.activate(cls)  # a transient failure keeps self.prepared; idle() retries it

    def trust_allowed(self) -> bool:
        worktree = os.path.realpath(self.project.paths.seat_worktree(self.held_lease.seat))
        root = os.path.realpath(self.project.paths.worktree_root)
        return worktree.startswith(root + os.sep)

    # ------------------------------------------------------------------ main loop
    def run(self) -> int:
        try:
            self.start()
            while True:
                if self.agent is not None and self.agent.poll() is not None and self.state != "starting":
                    self.log("agent_exited", code=self.agent.returncode)
                    return 0
                if self.step():
                    return 0
                clock.sleep(SCREEN_POLL)
        finally:
            self.shutdown()

    def mark_unavailable(self, survivors: List[int]) -> None:
        from kankan.config import atomic_write_json
        data = seats.read_proc(self.project, self.held_lease.seat) or {}
        # A survivor without a start time has exited: recording it would let pid reuse pass for it.
        entries = [{'pid': pid, 'start': start} for pid in set(survivors) if (start := procutil.start_time(pid)) is not None]
        if not entries:
            return
        data['unavailable'] = entries
        atomic_write_json(self.project.paths.seats_dir / f'{self.held_lease.seat}.proc.json', data)
        self.unsafe = True

    def shutdown(self) -> None:
        for pending in [*self.versions.values(), *self.catalogs.values(), *(pending for _, pending in self.probes.values())]:
            pending.cancel()
        if self.login_check is not None:
            self.login_check.cancel()
        if self.coordinator is not None:
            self.coordinator.cancel()
        if self.lease is not None:
            try:
                self.thaw()  # a frozen agent must receive the termination below (agentlogin T§13)
            except Exception:  # noqa: BLE001 - shutdown must release the seat flock
                pass
            # Stop and failed-start paths obey the same descendant invariant as a completed restart.
            pid = self.agent.pid if self.agent is not None else 0
            started = procutil.start_time(pid) if pid else 0
            survivors = procutil.terminate_agent_tree(pid, started, grace=seats.KILL_GRACE,
                keep=self.adapter.restart_keep, own=self.own_children())
            if self.agent is not None:
                self.agent.poll()  # Popen alone owns this exit status.
            sid = os.getsid(0)
            if sid == seats.pane_sid():
                survivors += procutil.terminate_session(sid, {os.getpid(), os.getppid()} | self.own_children(), grace=seats.KILL_GRACE)
            if survivors:
                self.log('agent_leftovers', pids=survivors)
                self.mark_unavailable(survivors)
            try:
                self.set_state("stopped")
                update_state(self.project.paths, self.held_lease.seat, lambda state: setattr(state, 'running_selection', None))
            except Exception:  # noqa: BLE001 - shutdown must release the seat flock
                pass
            seat, retained = self.held_lease.seat, self.unsafe
            seats.release(self.project, self.held_lease, retain=retained)
            self.lease = None
            if not retained:
                self.complete_removal(seat)

    def complete_removal(self, seat: str) -> None:
        """seat T§27.5: after releasing the seat, complete its graceful removal when no work is left. An immediate
        removal is completed by the command that killed this launcher; a failure is saved as ``remove_error``."""
        from kankan import seatremove
        try:
            seat_cfg = self.project.reload_config().seats.get(seat)
            if seat_cfg is None or seat_cfg.removing != "graceful" or seatremove.has_work(self.project, seat):
                return
            seatremove.complete(self.project, seat)
            self.log("seat_removed_by_launcher")
        except Exception as err:  # noqa: BLE001 - shutdown must finish; the next `up` or `seat remove` retries
            self.log("seat_remove_failed", error=str(err))

    def removing_mode(self) -> Optional[str]:
        """The seat's removal mode, read again from ``config.json`` (another process writes it)."""
        try:
            seat_cfg = self.project.reload_config().seats.get(self.held_lease.seat)
        except KankanError:
            return None
        return seat_cfg.removing if seat_cfg is not None else None

    def drained(self) -> bool:
        """seat T§27.5: a seat being removed gracefully exits once it holds no card."""
        from kankan import seatremove
        return self.removing_mode() == "graceful" and not seatremove.has_work(self.project, self.held_lease.seat)


    def step(self) -> bool:
        """One pass: returns True when the launcher must exit."""
        if self.exit_now:
            return True
        self.refresh_settings()
        if self.lease_revoked():
            return True
        procutil.reap_adopted(self.own_children())
        if self.state == 'starting' and self.stop_requested():
            self.release_on_stop(self.prepared)
            return True
        cls = self.screen() if self.agent is not None or self.state != 'starting' else Classification('unknown')
        cls, held = self.login_step(cls)
        if held is not None:
            return held
        dialog = self.answer_dialogs(cls)
        if self.state == "starting":
            if self.restart:
                self.restart_step(cls)
            else:
                self.startup_step(cls)
            return self.exit_now
        if dialog:
            self.periodic_board_check()
            return False
        self.track_limit(cls)
        if self.state == "limited":
            return (self.stop_requested() or self.drained()) and not self.task
        if self.state == "idle":
            return self.idle(cls)
        if self.state == "logged_out":
            return False
        self.periodic_board_check()
        if self.state in ("working", "suspending"):
            self.working(cls)
        elif self.state == "waiting_human":
            self.waiting_human(cls)
        elif self.state == "closing":
            self.closing(cls)
        return False

    def lease_revoked(self) -> bool:
        """Every poll interval: the seat ref must still name this session (``seat recover``, §15.4)."""
        now = clock.monotonic()
        if now < self.next_lease_check:
            return False
        self.next_lease_check = now + self.cfg.poll_seconds
        try:
            seats.verify_owner(self.project, self.held_lease.seat, self.held_lease.session)
        except KankanError:
            self.log("lease_revoked")
            return True
        return False

    def answer_dialogs(self, cls: Classification) -> bool:
        if cls.state == "trust":
            if not self.trust_allowed():
                if not self.trust_warned:
                    self.log("trust_not_answered", worktree=str(self.project.paths.seat_worktree(self.held_lease.seat)))
                    self.trust_warned = True
                return True
            if self.quiet() and self.known_answered != "trust":
                self.tmux.send_keys(self.pane, cls.answer or [])
                self.known_answered = "trust"
                self.log("trust_answered")
            return True
        if cls.state == "known":
            if self.quiet() and self.known_answered != cls.pattern:
                self.tmux.send_keys(self.pane, cls.answer or [])
                self.known_answered = cls.pattern
                self.log("dialog_answered", dialog=cls.pattern)
            return True
        self.known_answered = None
        return False

    def stop_requested(self) -> bool:
        return self.stop_after_task or load_state(self.project.paths, self.held_lease.seat).stop_requested

    # ------------------------------------------------------------------ idle
    def idle(self, cls: Classification) -> bool:
        if self.pending_writes:
            self.flush_assignment(cls)
            return self.exit_now
        if self.stop_requested():
            self.release_on_stop(self.prepared)
            self.log("stop_honoured")
            return True
        if self.prepared is not None:
            # A claimed task never gets a new tick: it would be chosen again as a resume with the current pair.
            if clock.monotonic() >= self.next_activation:
                self.activate(cls)
            return self.exit_now
        now = clock.monotonic()
        if self.cfg.idle_exit_minutes and now - self.idle_since >= self.cfg.idle_exit_minutes * 60 \
                and not self.removing_mode():  # seat T§27.5: a seat being removed stays until it has finished
            self.log("idle_exit")
            return True
        if now < self.next_tick:
            return False
        self.next_tick = now + self.cfg.poll_seconds
        try:
            if self.type in self.versions or self.type in self.catalogs:
                self.next_tick = now  # Check again after the nonblocking preparation completes.
                return False
            try:
                task = workflow.tick(self.project, self.held_lease, defer_assignment=True)
            finally:
                poll_done(self, "board")
        except KankanError as err:
            self.log("tick_failed", status=err.status.value, error=err.message)
            if err.status == Status.CONFIG_ERROR:
                self.config_stop(err)
                return True
            if err.status == Status.NOT_OWNER:
                return True
            return False
        if self.gc_due():
            self.gc_resume_labels()
        if task is None:
            if self.drained():
                self.log("seat_drained")
                return True
            return False
        pair = ModelEffort(task['model'], task['effort'])
        self.prepared = task
        if pair != self.running_pair:
            self.begin_restart(task)
            return False
        self.activate(cls)
        return self.exit_now

    def activate(self, cls: Classification) -> None:
        """Activate ``self.prepared``, with the error handling of a tick (retry, exit on NOT_OWNER/CONFIG_ERROR)."""
        prepared = self.prepared
        if prepared is None:  # called with a claimed task only
            raise KankanError(Status.INTERNAL_ERROR, messages.INTERNAL_STATE.format(what="no claimed task to activate"))
        try:
            task = workflow.activate_task(self.project, self.held_lease, prepared)
        except KankanError as err:
            self.log("activation_failed", status=err.status.value, error=err.message)
            if err.status in (Status.CONFIG_ERROR, Status.NOT_OWNER):
                if err.status == Status.CONFIG_ERROR:
                    self.config_stop(err)
                self.prepared = None
                self.exit_now = True
            else:
                self.next_activation = clock.monotonic() + self.cfg.poll_seconds
            return
        self.prepared = None
        if task is not None:
            self.assign(task, cls)
        elif self.stop_requested():
            self.release_on_stop(prepared)

    def release_on_stop(self, prepared: Optional[dict[str, Any]]) -> None:
        """A stop arrived before the prompt (hook): give back a fresh claim."""
        self.release_unsent(prepared)

    def release_unsent(self, prepared: Optional[dict[str, Any]]) -> None:
        """A stop arrived before the prompt: give back a fresh, untouched claim (others stay held for a resume)."""
        self.prepared = None
        if not prepared:
            return
        try:
            if workflow.release_unsent(self.project, self.held_lease, prepared):
                self.log("stop_yield", card=prepared.get('card'))
        except KankanError as err:
            self.log("stop_yield_failed", status=err.status.value, error=err.message)

    def assign(self, task: Dict[str, Any], cls: Classification) -> None:
        self.task = task
        self.ready_since = None
        self.unknown_since = None
        self.inactivity_reported = False
        self.harness = None
        self.pending_writes = [self.adapter.new_conversation, messages.PROMPT]
        self.flush_assignment(cls)

    def flush_assignment(self, cls: Classification) -> None:
        """Send the new-conversation command, then the prompt, each only when the pane is ready."""
        if not self.can_write(cls):
            return
        now = clock.monotonic()
        if now < self.next_flush:
            return
        stopping = self.stop_requested()
        try:
            active = None if stopping else (self.held_task if self.resend else self.refresh_assignment(self.held_task))
        except KankanError as err:
            self.log('assignment_recheck_failed', error=err.message)
            if err.status not in (Status.CONFIG_ERROR, Status.NOT_OWNER):
                self.next_flush = now + self.cfg.poll_seconds  # retried at the tick's pace
                return
            self.stop_after_task = True
            if err.status == Status.CONFIG_ERROR:
                self.config_stop(err)
            active = None
        if active is None:
            if stopping:
                self.release_on_stop(self.task)
            task_id = self.task.get('id') if self.task else None
            def cancel(state: SeatState) -> None:
                if state.task and state.task.get('id') == task_id:
                    state.task = None
                    state.signal = None
            update_state(self.project.paths, self.held_lease.seat, cancel)
            self.pending_writes = []
            self.task = None
            self.resend = False
            self.state = 'idle'
            self.next_tick = 0.0
            return
        self.task = active
        text = self.pending_writes.pop(0)
        self.paste(text)
        if not self.pending_writes:
            self.resend = False
            self.set_state("working")
            self.working_since = clock.monotonic()
        else:
            clock.sleep(1.0)

    def refresh_assignment(self, task: dict[str, Any]) -> Optional[dict[str, Any]]:
        """Revalidate an unsent assignment before each write (hook); None cancels it."""
        return workflow.refresh_task(self.project, self.held_lease, task)

    # ------------------------------------------------------------------ working
    def take_signal(self) -> Optional[dict[str, Any]]:
        def take(state: SeatState) -> Optional[Dict[str, Any]]:
            sig = state.signal
            if sig is None:
                return None
            state.signal = None
            return sig
        sig = update_state(self.project.paths, self.held_lease.seat, take)
        if sig is None:
            return None
        if not self.task or sig.get("task_id") != self.task["id"]:
            self.log("stale_signal_ignored", signal=sig, task=self.task["id"] if self.task else None)
            return None
        return sig

    def working(self, cls: Classification) -> None:
        sig = self.take_signal()
        if sig is not None:
            self.log("signal_received", kind=sig["kind"])
            self.harness_passed()
            if sig["kind"] in ("ask", "fail"):
                self.set_state("waiting_human")
                self.waiting_since = clock.monotonic()
                self.waiting_saw_ready = False  # the agent usually keeps working a moment after asking
            else:
                self.set_state("closing")
                self.closing_since = clock.monotonic()
            return
        if self.state == "working" and self.suspend_pending():
            if self.can_write(cls, queue=True):
                self.paste(messages.SUSPEND_REQUEST)
                self.clear_suspend_request()
                self.set_state("suspending")
                self.ready_since = None
            return
        if self.harness_step(cls):
            return
        self.check_inactivity(cls)

    def check_inactivity(self, cls: Classification) -> None:
        now = clock.monotonic()
        limit = self.cfg.idle_ready_minutes * 60 * (3 if self.state == "suspending" else 1)
        if cls.state == "ready":
            self.ready_since = self.ready_since or now
        else:
            self.ready_since = None
        if cls.state == "unknown":
            self.unknown_since = self.unknown_since or now
        else:
            self.unknown_since = None
        if self.inactivity_reported or not self.task:
            return
        message = None
        if self.ready_since and now - self.ready_since >= limit:
            message = messages.NO_SIGNAL
        elif self.unknown_since and now - self.unknown_since >= limit:
            message = messages.UNKNOWN_SCREEN.format(seat=self.held_lease.seat)
        if message:
            self.report_inactivity(message)

    def report_inactivity(self, message: str) -> None:
        """The agent stopped without a signal or shows an unknown screen (hook): ``Error`` once per task."""
        self.inactivity_reported = True
        try:
            labels.set_label(self.project, self.held_task["card"], self.cfg.label_error, "inactivity", self.held_lease.seat,
                             comment=message, op_id=f"inactive-{self.held_task['id']}")
        except KankanError as err:
            self.log("label_failed", error=err.message)

    # suspension requests are recorded in seat state by HOLD/user-move detection
    def suspend_pending(self) -> bool:
        return bool(load_state(self.project.paths, self.held_lease.seat).suspend_requested)

    def clear_suspend_request(self) -> None:
        """The request was pasted: remember its cause on the task (yield reads it) and clear it."""
        def clear(state: SeatState) -> None:
            reason = (state.suspend_requested or {}).get("reason")
            if state.task is not None and reason:
                state.task["suspend_cause"] = reason
            state.suspend_requested = None
        update_state(self.project.paths, self.held_lease.seat, clear)

    def request_suspend(self, reason: str) -> None:
        if self.state not in ("working", "limited", "waiting_human"):
            return
        task_id = self.task["id"] if self.task else None

        def mark(state: SeatState) -> None:
            if not state.suspend_requested:
                state.suspend_requested = {"task_id": task_id, "reason": reason}
        update_state(self.project.paths, self.held_lease.seat, mark)
        self.log("suspend_requested", reason=reason)

    # ------------------------------------------------------------------ harness prompts (agentlogin T§7)
    def harness_step(self, cls: Classification) -> bool:
        """A harness prompt opens an episode (no write while it shows); a ready screen without a signal for
        ``harness_ready_seconds`` afterwards is a stop: the effects of ``ask``. True while the prompt shows."""
        now = clock.monotonic()
        if cls.state == "harness_prompt":
            op, excerpt = harness_excerpt(self.adapter, self.last_screen)
            if self.harness is None or self.harness.get("excerpt") != excerpt:
                self.harness = {"op": op, "excerpt": excerpt, "seen_at": time.time(), "ready_since": None}
                self.log("harness_prompt", card=self.task["card"] if self.task else None, op=op, excerpt=excerpt)
            self.harness["ready_since"] = None
            return True
        if self.harness is None or not self.task:
            return False
        if cls.state != "ready":
            self.harness["ready_since"] = None
            return False
        self.harness["ready_since"] = self.harness["ready_since"] or now
        if now - self.harness["ready_since"] >= self.cfg.harness_ready_seconds:
            episode, self.harness = self.harness, None
            try:
                self.harness_question(episode)
            except KankanError as err:
                self.log("harness_question_failed", error=err.message)
            return True
        return False

    def harness_passed(self) -> None:
        if self.harness is not None:
            self.log("harness_prompt_passed", op=self.harness.get("op"))
            self.harness = None

    def harness_text(self, episode: Dict[str, Any]) -> str:
        excerpt = (episode.get("excerpt") or "").replace("`", "'")[-1500:]
        return messages.HARNESS_QUESTION.format(seat=self.held_lease.seat, cli=messages.HARNESS_CLI.get(self.type, self.type),
                                                excerpt=excerpt, session=self.session or session_name(
                                                    "ai-", self.project.paths.project, self.held_lease.seat))

    def harness_question(self, episode: Dict[str, Any]) -> None:
        """The effects of ``ask`` (functional §13.2): ``Question``, the comment, ``waiting_human`` with the comment
        cursor at the comment, so the user's reply is forwarded as instructions."""
        task, seat = self.held_task, self.held_lease.seat
        card_id = task["card"]
        self.project.trello.add_label(card_id, self.cfg.label_question)
        mention = notify.mention(self.project, card_id)
        text = self.harness_text(episode) + (f" {mention}" if mention else "")
        comment = self.project.trello.comment_once(card_id, text, f"harness-{task['id']}-{int(episode['seen_at'])}")

        def record(state: SeatState) -> None:
            state.label_causes.setdefault(card_id, {})[self.cfg.label_question] = {"cause": "ask", "at": clock.iso(clock.now())}
            state.comment_cursor[card_id] = comment.date or comment.id
        update_state(self.project.paths, seat, record)
        self.log("harness_question", card=card_id, op=episode.get("op"))
        self.set_state("waiting_human")
        self.waiting_since = clock.monotonic()
        self.waiting_saw_ready = True

    # ------------------------------------------------------------------ the login pause (T§31.11, agentlogin T§3, T§13)
    def login_step(self, cls: Classification) -> Tuple[Classification, Optional[bool]]:
        """Login duties of every pass: the coordinator, the advance warning, a logged-out screen, and the pause. Returns
        the classification to go on with, and the step's result while the launcher holds (None: go on)."""
        paths = self.project.paths
        if self.coordinator is None:
            self.coordinator = login.Coordinator(self.project, self.tmux, self.log)
        self.coordinator.step()
        now = clock.monotonic()
        if self.last_screen and now >= self.next_expiring_note:
            left = expiring(self.adapter, self.last_screen, self.cfg.tail_lines)
            if left:
                self.next_expiring_note = now + 60
                login.note_expiring(paths, self.type, left)
        if cls.state == "logged_out":
            cls = self.confirm_logged_out(cls)
        data = login.load(paths)
        out = login.paused(paths, data)
        if out:
            if self.pause_since is None:
                self.pause_begin(cls)
            self.pause_types |= set(out)
            # an agent starts during the pause (no write but its startup dialogs); it claims nothing
            if self.state == "starting":
                return cls, None
            return cls, self.pause_exit()
        if self.pause_since is not None:
            self.pause_end(data)
            return cls, False  # the next pass starts with the resumed state
        if self.state == "logged_out":  # the record was cleared without this launcher seeing the pause
            self.pause_types = {self.type}
            self.pause_since = now
            self.pause_end(data)
            return cls, False
        return cls, None

    def confirm_logged_out(self, cls: Classification) -> Classification:
        """T§31.11 "Confirmation": the login check confirms a logged-out screen without blocking; while it runs, or
        when it says logged in, the screen counts as unknown (no write)."""
        if self.state == "logged_out":
            return cls
        own = (login.load(self.project.paths).get("types") or {}).get(self.type) or {}
        if not own.get("since"):
            now = clock.monotonic()
            if now < self.login_in_until:
                return self.without_login_words()
            if self.adapter.login_check_confirms and self.adapter.login_check:
                if self.login_check is None:
                    self.login_check = login.Check(list(self.adapter.login_check))
                result = self.login_check.poll()
                if result is None:
                    return Classification("unknown")
                self.login_check = None
                if result == "in":
                    self.log("login_pattern_unconfirmed", pattern=cls.pattern, excerpt=tail(self.last_screen, 15))
                    self.login_in_until = now + self.cfg.login_poll_minutes * 60
                    return self.without_login_words()
        if own.get("since") and self.state == "starting":
            self.start_deadline = None
            return cls
        card = self.task["card"] if self.task else (self.prepared or {}).get("card")
        login.mark_out(self.project, self.type, self.held_lease.seat, card, excerpt=tail(self.last_screen, 15),
                       pattern=cls.pattern, login_files=self.adapter.login_files)
        if self.state == "starting":
            self.start_deadline = None  # T§31.11 "startup": no failed start while logged out
        else:
            self.prev_state = self.state if self.state != "limited" else self.prev_state
            self.set_state("logged_out")
        return cls

    def without_login_words(self) -> Classification:
        """The screen classified without the ``logged_out`` group: login words the login check contradicts leave the
        other rules to apply (functional §31.8, agentlogin T§13)."""
        import dataclasses
        return classify(dataclasses.replace(self.adapter, logged_out=[]), self.last_screen, self.cfg.tail_lines, clock.now())

    def pause_exit(self) -> bool:
        """agentlogin F§3: operator controls go on during the pause; a seat holding nothing honours a stop or a
        graceful removal (hook)."""
        if self.task or self.prepared or self.pending_writes:
            return False
        if self.stop_requested():
            self.log("stop_honoured")
            return True
        if self.drained():
            self.log("seat_drained")
            return True
        return False

    def pause_begin(self, cls: Classification) -> None:
        """agentlogin T§13 "Freeze": a seat holding work whose own screen is not logged out stops its agent's tree."""
        self.pause_since = clock.monotonic()
        self.log("login_pause_entered", state=self.state)
        if self.agent is None or self.agent.poll() is not None or cls.state == "logged_out" \
                or self.state not in FROZEN_STATES or not self.task:
            return
        targets = procutil.agent_tree(self.agent.pid, procutil.start_time(self.agent.pid),
                                      keep=self.adapter.restart_keep, own=self.own_children() - {self.agent.pid})
        update_state(self.project.paths, self.held_lease.seat,
                     lambda state: setattr(state, "login_frozen", [[pid, start] for pid, start in targets]))
        procutil._signal_all([pid for pid, _ in targets], signal.SIGSTOP)
        self.log("agent_frozen", pids=[pid for pid, _ in targets])

    def thaw(self) -> None:
        frozen = load_state(self.project.paths, self.held_lease.seat).login_frozen
        if not frozen:
            return
        procutil._signal_all([pid for pid, start in frozen if procutil.alive(pid, start)], signal.SIGCONT)
        update_state(self.project.paths, self.held_lease.seat, lambda state: setattr(state, "login_frozen", None))
        self.log("agent_thawed", pids=[pid for pid, _ in frozen])

    def pause_end(self, data: Dict[str, Any]) -> None:
        """After the final recovery: wake the agent, move the timers past the pause, and restart the agents of the
        types that were logged out (agentlogin T§5)."""
        since = self.pause_since or clock.monotonic()
        delta = clock.monotonic() - since
        self.thaw()
        for name in PAUSE_TIMERS:
            value = getattr(self, name, None)
            if isinstance(value, float):
                setattr(self, name, value + delta)
        types = self.pause_types | set((data.get("last_pause") or {}).get("types") or [])
        self.pause_since, self.pause_types = None, set()
        self.log("login_pause_ended", seconds=round(delta, 1), restart=self.type in types)
        if self.type in types:
            self.restart_after_login()
        elif self.state == "logged_out":
            self.set_state(self.prev_state or "idle")

    def restart_after_login(self) -> None:
        if self.state == "starting":
            if self.restart is None and self.agent is not None:
                agent = self.agent
                procutil.terminate_agent_tree(agent.pid, procutil.start_time(agent.pid), grace=seats.KILL_GRACE,
                                              keep=self.adapter.restart_keep, own=self.own_children())
                agent.poll()
                self.agent = None  # startup_step starts it again with its pair
            self.start_deadline = None
            return
        if self.agent is None or self.running_pair is None:
            return
        if not self.adapter.login_restart:
            if self.task is not None and self.state in ("working", "suspending", "logged_out"):
                self.pending_writes, self.resend = [messages.PROMPT], True
                self.set_state("idle")
            elif self.state == "logged_out":
                self.set_state(self.prev_state or "idle")
            return
        self.login_restart()

    def login_restart(self) -> None:
        """A planned restart with the running pair (hook): the held task's prompt follows (``after_restart_ready``)."""
        pair = self.running_pair
        if pair is None:
            return
        prepared: Dict[str, Any] = {"model": pair.model, "effort": pair.effort}
        if self.task is not None:
            from kankan.refstore import card_ref
            value = self.project.refs.read(card_ref(self.task["card"]))
            if value is not None:
                prepared.update(card=self.task["card"], ref_oid=value.oid)
        self.login_restarting = True
        self.log("login_restart", card=self.task["card"] if self.task else None)
        self.begin_restart(prepared)
        if self.restart is not None:
            self.restart["force"] = True

    # ------------------------------------------------------------------ board checks while busy
    def periodic_board_check(self) -> None:
        now = clock.monotonic()
        if now < self.next_board_check or not self.task:
            return
        self.next_board_check = now + self.cfg.poll_seconds
        try:
            snap = self.project.board.snapshot(max_age(self.cfg.poll_seconds))
            check_registry(self.cfg, snap.desc)
            boardsettings.apply_read(self.project, boardsettings.from_snapshot(self.project, snap), self.adapters or boardsettings.adapters_for(self.project.paths))
            boardsettings.drain_actions(self.project)
        except KankanError as err:
            if err.status == Status.CONFIG_ERROR:
                self.registry_lost(err.message)
            else:
                self.log("board_check_failed", error=err.message)
            return
        finally:
            poll_done(self, "board")
        card = snap.cards.get(self.task["card"])
        if card is not None and self.cfg.label_hold in card.label_ids:
            self.request_suspend("hold")
        if self.state in ("working", "suspending", "limited", "waiting_human"):
            self.check_user_move(snap)
        try:  # card instructions T§23.3; after HOLD and user moves, which a failure here must never skip
            cardsections_feedback.sweep(self.project, snap)
            cardsections_feedback.drain(self.project)
        except KankanError as err:
            self.log("sections_action_failed", error=err.message)

    def check_user_move(self, snap: Snapshot) -> None:
        """§14.6: an in-progress card moved out of the seat's lists, archived or deleted by the user."""
        from kankan.refstore import card_ref
        value = self.project.refs.read(card_ref(self.held_task["card"]))
        if value is None or value.meta.get("owner") != self.held_lease.seat:
            return
        card = snap.cards.get(self.held_task["card"])
        meta = value.meta
        if card is not None and card.list_id in (meta.get("target_list"), meta.get("from_list")):
            return
        if card is None:
            card = self.project.board.card(self.held_task["card"], max_age(self.cfg.poll_seconds))
            if card is not None and not card.closed and card.list_id in (meta.get("target_list"), meta.get("from_list")):
                return
        self.request_suspend("user_moved")

    def config_stop(self, err: KankanError) -> None:
        """Stop once the seat is idle because of a configuration error; the first one is the alert of the exit
        (alerts T§30.3, ``launcher_stopped``)."""
        self.stop_after_task = True
        if self.stop_error is None:
            self.stop_error = err.message

    def registry_lost(self, problem: str = "") -> None:
        if self.stop_after_task:
            return
        self.stop_after_task = True
        self.log("registry_lost")
        if self.task:
            try:
                self.project.trello.add_comment(self.task["card"], messages.REGISTRY_LOST.format(seat=self.held_lease.seat),
                                                f"registry-lost-{self.task['id']}")
            except KankanError as err:
                self.log("comment_failed", error=err.message)
        from kankan import alerts
        alerts.post(self.project, "registry_lost", problem or messages.REGISTRY_LOST.format(seat=self.held_lease.seat),
                    seat=self.held_lease.seat)

    # ------------------------------------------------------------------ waiting for a human
    def waiting_human(self, cls: Classification) -> None:
        from kankan import forward
        forward.step(self, cls)

    # ------------------------------------------------------------------ limits
    def track_limit(self, cls: Classification) -> None:
        if cls.state == "limit" and self.state not in ("limited", "starting"):
            self.prev_state = self.state
            self.set_state("limited")
            if self.task and cls.resume_at is not None:
                try:
                    self.resume_label = labels.resume_label(self.project, cls.resume_at)
                    labels.set_label(self.project, self.task["card"], self.resume_label, "limit", self.held_lease.seat)
                except KankanError as err:
                    self.log("label_failed", error=err.message)
        elif cls.state in ("working", "ready") and self.state == "limited":
            # ready too: the agent may resume and finish between two polls; unknown keeps it limited
            self.set_state(self.prev_state or "working")
            if self.task and self.resume_label:
                try:
                    labels.clear_label(self.project, self.task["card"], self.resume_label, "limit", self.held_lease.seat)
                except KankanError as err:
                    self.log("label_failed", error=err.message)
            self.resume_label = None
        if self.state == "limited":
            # HOLD while limited: queue the request, read on resumption (§9.4)
            self.periodic_board_check()

    def gc_due(self) -> bool:
        now = clock.monotonic()
        due = now >= getattr(self, "next_gc", 0.0)
        if due:
            self.next_gc = now + 600
        return due

    def gc_resume_labels(self) -> None:
        try:
            labels.gc_resume_labels(self.project)
        except KankanError as err:
            self.log("resume_gc_failed", error=err.message)

    # ------------------------------------------------------------------ closing
    def closing(self, cls: Classification) -> None:
        if self.task is not None:
            def clear(state: SeatState) -> None:
                state.task = None
                state.pending_forward = None
                state.suspend_requested = None
            update_state(self.project.paths, self.held_lease.seat, clear)
            self.task = None
            try:
                cards.converge(self.project, self.held_lease)
            except KankanError as err:
                self.log("converge_failed", error=err.message)
        if cls.state in ("ready", "unknown") or clock.monotonic() - self.closing_since > 60:
            self.idle_since = clock.monotonic()
            self.next_tick = 0.0
            self.set_state("idle")


def poll_done(launcher: Launcher, kind: str) -> None:
    """Test hook (``KANKAN_TEST_READS=1``): an audit entry when one of the launcher's polls completed, so tests wait
    for polls instead of counting Trello requests, which another process's shared read may answer (board reader
    technical §28.10)."""
    if os.environ.get("KANKAN_TEST_READS") == "1":
        launcher.log("poll_done", kind=kind)  # ``log`` adds the seat


def main(agent_type: str, seat: Optional[str]) -> int:
    for sig in (signal.SIGINT, signal.SIGTSTP, signal.SIGQUIT):
        signal.signal(sig, signal.SIG_IGN)
    from kankan import alerts
    project = Project.open(os.getcwd())
    launcher: Optional[Launcher] = None
    seat_name = seat
    try:
        adapter = load_adapter(project.paths, agent_type)
        kind = Launcher
        if seat and seats.is_qa(seat):  # the Q&A router and the pool's members (qapool T§29.2)
            from kankan.qa_launcher import QaLauncher
            kind = QaLauncher
        launcher = kind(project, adapter, Tmux(), agent_type, seat)
        code = launcher.run()
    except KankanError as err:
        project.log("launcher_error", status=err.status.value, error=err.message)
        print(f"kankan launcher: {err.status.value}: {err.message}", flush=True)
        if (err.data or {}).get("qa_pool_refused"):
            return 0  # an expected refusal of the Q&A pool (stopping, a closed member): the supervisor ends too
        seat_name = _seat_of(launcher, seat)
        if err.status in (Status.CONFIG_ERROR, Status.USAGE_ERROR):
            alerts.post(project, "launcher_stopped", err.message, seat=seat_name)  # alerts T§30.3, A1
            return FATAL_EXIT
        if err.status != Status.NETWORK_ERROR:  # A2; a network error could not be posted anyway
            alerts.post(project, "launcher_failed", err.message, seat=seat_name)
        return 2
    except Exception as err:
        alerts.post(project, "launcher_failed", alerts.problem_of(err), seat=_seat_of(launcher, seat))
        raise
    if launcher.stop_error is not None:  # stopped by a configuration error caught in the loop (alerts T§30.3, A1)
        alerts.post(project, "launcher_stopped", launcher.stop_error, seat=_seat_of(launcher, seat))
    return code


def _seat_of(launcher: Optional[Launcher], seat: Optional[str]) -> Optional[str]:
    """The seat a launcher held (taken at start when none was given), else the one it was asked for."""
    return (getattr(launcher, "seat_name", None) if launcher is not None else None) or seat
