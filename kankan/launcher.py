"""The launcher of one agent instance (agents technical §5).

``kankan launcher --instance <instance>`` runs under the instance's supervisor in its tmux pane: it occupies the
instance's lease, renames the session, starts the agent with the instance type's model and effort, and then runs one
step every ``SCREEN_POLL``: the lease check, the code check, the screen's classification, delivery confirmation, known
dialogs and the trust window, usage limits, the card's checks every ``wait_poll_seconds`` and the handler of its
launcher state. An idle instance activates the assignment the dispatcher reserved for it (``activation``), from its
``assignment_hint`` or by listing the records; a working one watches its agent's signals, suspension requests,
harness prompts and inactivity; a ``waitinguser`` one forwards the card's new comments and approval ticks
(``forward``).

The launcher claims no card itself and never exits when idle: the dispatcher assigns cards and manages idle
instances."""

from __future__ import annotations

import dataclasses
import math
import os
import signal
import subprocess
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, NoReturn, Optional, Set

from kankan import agentcmds, build, clock, devindelivery, fastpoll, fastpoll_titles, faults, partners, procutil
from kankan.agentstatus import Event, OscChannel, match
from kankan import turbo
from kankan.boardreader import LIVE, max_age
from kankan.config import atomic_write_json, check_registry, project_lock
from kankan.errors import KankanError, Status
from kankan.refstore import card_ref
from kankan.tmux import TerminalActivity, Tmux
from kankan.trello import Card
from kankan import (activation, alerts, approvalwait, auto_resume, boardsettings, cards, costs, dirtyworktree, dispatcher,
                    instances, labels, limit_reassign, login, messages, modelcheck, overload_resume, prefix, promptcache,
                    resume_input, reviewloop, screenwatch, suitewait, suitewarden, teamreview, tmux_names)
from kankan.adapters import Adapter, Classification, classify, clean, expiring, harness_excerpt, \
    load_adapter, parse_resume, start_command, tail
from kankan.instancestate import (DeliveryState, InstanceState, StatusLast, Store, count_start_failure, load_state,
                                 update_state)
from kankan.model_catalog import parse_type
from kankan.project import Project
from kankan.supervisor import START_FAILED_EXIT


def _screen_poll() -> float:
    """Seconds between two steps: 1 s; tests shorten it with ``KANKAN_SCREEN_POLL`` (0.05 to 1)."""
    try:
        value = float(os.environ.get("KANKAN_SCREEN_POLL", ""))
    except ValueError:
        return 1.0
    return value if 0.05 <= value <= 1.0 else 1.0


SCREEN_POLL = _screen_poll()
FATAL_EXIT = 3  # configuration problems: the supervisor does not restart the launcher (agents T§5.1)
LIMIT_STOP_REPORT_SECONDS = 1800  # agents T§5.8: a stop request pending this long in `limited` is reported
CONFIRM_SECONDS = 15.0  # agents T§5.5, for a harness without a status channel
REMINDER_DELAY_SECONDS = 120.0  # agent-stops F§3: a stopped agent is reminded after this time (not configurable)
STOPPED_STATUS_SECONDS = 60.0  # agent-stops F§5: shorter stops are not shown by `kankan status`
TERMINAL_INPUT_CONFIRM_SECONDS = 5.0  # agent-stops T§2.3: a key counts as typed when its client stays this long
USER_RECENT_SECONDS = 60.0  # agent-stops F§3: terminal use this long before a stop means the user is there
CLOSING_SECONDS = 60.0
# agents T§5.3: the derived state of each launcher state (``starting`` depends on the task)
DERIVED = {"idle": "idle", "working": "working", "suspending": "working", "closing": "working",
           "waiting_human": "waitinguser", "waiting_tests": "waitingtests", "limited": "stalled", "logged_out": "stalled"}
# agents T§5.7: the states in which a ready status or screen ends the agent's turn (`waiting_human`: after `kankan ask`)
TURN_STATES = ("working", "suspending", "waiting_human", "waiting_tests")


def _wall() -> float:
    return time.time()


def _supervisor_pid() -> Optional[int]:
    """The parent, only if it is the kankan supervisor (never record e.g. the user's shell)."""
    parent = os.getppid()
    return parent if os.environ.get(instances.SUPERVISOR_ENV) == str(parent) else None


@dataclass(frozen=True)
class AwaitingWrite:
    kind: str  # new_conversation, prompt
    sent_at: float  # monotonic
    wall_at: float


@dataclass
class Write:
    kind: str  # new_conversation, prompt
    text: str
    forwarded: Optional[str] = None  # a question turn's op-id: "forwarded to the agent" once confirmed (workflow T§11.3)
    pending_forward: bool = False
    question_label_removed: bool = False
    initial: bool = False
    suite: Optional[str] = None  # the ticket whose result the text gives (suite warden T§7)


class AgentStartError(KankanError):
    """The launcher reached an agent startup failure and counted it."""


class Launcher:
    """One instance's launcher. ``tmux`` may be a fake in tests, ``pane`` None outside tmux."""

    def __init__(self, project: Project, tmux: Tmux, instance: str, adapter: Optional[Adapter] = None) -> None:
        self.project = project
        self.tmux = tmux
        self.instance = instance
        self.harness = instances.parse_name(instance)[1]
        self.adapter: Adapter = adapter or load_adapter(project.main_checkout, self.harness)
        self.lease: Optional[instances.Lease] = None
        self.store = Store(project.paths, instance)
        self.agent: Optional[subprocess.Popen[bytes]] = None
        self.coordinator: Optional[login.Coordinator] = None
        self.pane: Optional[str] = os.environ.get("TMUX_PANE")
        self.session: Optional[str] = None
        self.state = "starting"
        self.prev_state: Optional[str] = None
        self.task: Optional[Dict[str, Any]] = None
        self.writes: List[Write] = []
        self.prompt_sent = False
        self.fresh_agent = False
        self.launched_model: Optional[str] = None  # the model UID the running agent process was started with
        self.awaiting: Optional[AwaitingWrite] = None
        self.delivery: Optional[DeliveryState] = None
        self.delivery_failures = 0
        self.next_flush = 0.0
        self.settle_ready: Optional[float] = None
        self.settled = False
        self.status_channel: Optional[OscChannel] = None
        self.status_silent = False
        self.status_listening = False
        self.status_events: deque[Event] = deque(maxlen=256)
        self.status_ready_since: Optional[float] = None
        self.start_deadline: Optional[float] = None
        self.ready_since: Optional[float] = None
        # agent-stops T§3.2: the current stop, its reminder and its `Error`
        self.stopped_mono: Optional[float] = None
        self.stopped_wall: Optional[float] = None
        self.stopped_published = False
        self.reminder_attempted = False
        self.reminded_wall: Optional[float] = None
        self.terminal_turn = False
        self.kankan_message_wall = _wall()
        self.seen_terminal_activity: Optional[float] = None
        self.terminal_input_seen: Optional[tuple[float, float]] = None  # unconfirmed: tmux time, monotonic time seen
        self.inactivity_reports = 0
        self.pending_inactivity_op: Optional[str] = None
        self.next_inactivity_retry = 0.0
        self.next_suspension_retry = 0.0
        self.last_cls = "unknown"
        self.turn_recorded = False  # the status path recorded a turn end in this step (it prevails over the screen)
        self.screen_stale = False  # this step's screen predates a turn start confirmed by status: it ends no turn
        self.inactivity_reported = False
        self.waiting_saw_ready = False
        self.closing_since = 0.0
        self.known_answered: Optional[str] = None
        self.trust_warned = False
        self.harness_episode: Optional[Dict[str, Any]] = None
        self.resume_label: Optional[str] = None
        self.resume_window: Optional[str] = None
        self.limit_stop_since: Optional[float] = None
        self.limit_stop_reported = False
        self.next_board_check = 0.0
        self.last_board_check = 0.0
        self.next_cleanup_retry = 0.0
        self.last_cleanup_retry = 0.0
        self.next_registry_check = 0.0
        self.registry_loss: Optional[KankanError] = None
        self.board_unreachable = False
        self.next_scan = 0.0
        self.next_lease_check = 0.0
        self.next_comment_poll = 0.0
        self.last_comment_poll = 0.0
        self.next_keys_poll = 0.0
        self.last_keys_poll = 0.0
        self.next_duties = 0.0
        self.last_duties = 0.0
        self.next_expiring_note = 0.0
        self.login_check: Optional[login.Check] = None
        self.login_in_until = 0.0
        self.last_screen = ""
        self.last_screen_task: Optional[str] = None  # the task held when ``last_screen`` was read (inspector T§1)
        self.last_write_at: Optional[float] = None  # wall time of kankan's last write (agents T§5.9)
        self.last_write_mono: Optional[float] = None
        self.unknown_since: Optional[float] = None  # monotonic start of the current unrecognized screen
        self.last_write_text = ""
        self.exit_now = False
        # a graceful stop of an idle or waiting instance (agents T§7.3 step 7): the deadline of its agent's exit, the
        # exit command typed once, and the user-visible state kept meanwhile
        self.stop_deadline: Optional[float] = None
        self.exit_sent = False
        self.stop_shown = "idle"
        self.code_identity: Dict[str, Any] = build.identity()
        self.next_code_check = 0.0
        self.code_reported: Set[tuple[str, str]] = set()
        self.unsafe = False
        self.reconcile: Optional[activation.Failure] = None  # a resume refused by the worktree (workflow T§19.3)
        self.reconcile_attempt = 0
        self.reconcile_waiting = False  # the resumed task was `waitinguser` (workflow T§19.3)
        self.next_reconcile_check = 0.0
        self.last_reconcile_check = 0.0
        self.unsent_pending: Optional[str] = None  # a give-back that could not release the card yet (agents T§5.5)
        self.unsent_writes: List[Write] = []  # the writes it held back, sent if the user undoes the change
        self.suspended_writes: List[Write] = []  # the same for a suspension request not yet sent (agent-stops T§1.2)
        self.next_worktree_check = 0.0
        self.qa_prompted = False  # the agent process got the question task's prompt (workflow T§11.3)
        self.qa_resume_record: Optional[cards.Record] = None
        self.next_reassign_poll = 0.0  # limit-reassign T§1: the offer's poll, on the held-card schedule
        self.last_reassign_poll = 0.0
        self.steps = 0  # the passes of ``step``: a screen of the pass that confirmed a forward is stale
        # approval-wait T§2: the forwarded turn that may return to its approval wait, its grace and the throttle of its
        # checks; after a recovery, what tells a classifier reversal from a new turn
        self.approval_turn: Optional[Dict[str, Any]] = None
        self.recovery_since: Optional[float] = None
        self.next_recovery_check = 0.0
        self.recovered: Optional[Dict[str, Any]] = None
        # resume-prompt T§3: the wall time of the last entry to ``waiting_human`` (in memory only; the start before any)
        self.waiting_since_wall = _wall()
        # suite warden T§7: the wait for a full test run: its start, a ready screen seen since, the throttle of its checks,
        # and in ``working`` the continuous ready screen of an agent that forgot to wait
        self.suite_since_wall = _wall()
        self.suite_saw_ready = False
        self.next_suite_check = 0.0
        self.suite_ready_since: Optional[float] = None
        # auto-resume T§5, T§7: the recoveries of the current agent process, from a usage limit and a temporary error
        self.recovery = auto_resume.Attempt()
        self.overload = overload_resume.Overload()
        self.reassign_reported: Set[str] = set()  # obstacles to a reassignment already commented

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def task_prompt(phase: str) -> str:
        """"Run the current kankan task (<phase skill> skill)." (agents T§5.5)."""
        return activation.task_prompt(phase)

    @property
    def held_lease(self) -> instances.Lease:
        if self.lease is None:
            raise KankanError(Status.INTERNAL_ERROR, "the launcher holds no lease")
        return self.lease

    @property
    def held_task(self) -> Dict[str, Any]:
        if self.task is None:
            raise KankanError(Status.INTERNAL_ERROR, "the launcher has no task")
        return self.task

    def setting(self, key: str) -> Any:
        return turbo.poll_interval(self.project, key) if key in turbo.POLL_KEYS else self.project.settings.get(key)

    def card_poll_interval(self) -> int:
        from kankan import fastpoll
        if self.task is None:
            return int(self.setting("wait_poll_seconds"))
        return fastpoll.wait_interval(self.project, self.task["card"])

    def attribution(self, detail: str, task: Optional[Dict[str, Any]] = None) -> Any:
        """The Inspector's failure-time attribution of an ``Error`` this launcher reports (inspector T§1): the failing
        task's type, the screen last read while that very task was held (a screen read under another assignment is
        never passed: ``cards.error_attribution`` then reads the pane under its ownership check) and the HEAD of the
        task's own checkout."""
        task = task if task is not None else self.task
        mine = task is not None and self.last_screen_task is not None and self.last_screen_task == task.get("id")
        return cards.error_attribution(
            self.project, detail, instance=self.instance, task=task,
            screen=(self.last_screen or None) if mine else None, worktree=(task or {}).get("worktree"))

    def log(self, event: str, /, **fields: Any) -> None:
        self.project.log(event, instance=self.instance, **fields)

    def load(self) -> InstanceState:
        return load_state(self.project.paths, self.instance)

    def update(self, fn: Callable[[InstanceState], Any]) -> Any:
        return update_state(self.project.paths, self.instance, fn)

    def derived(self, state: Optional[str] = None) -> str:
        state = state or self.state
        if state == "stopping":  # the instance keeps showing what it was until it exits
            return self.stop_shown
        if state == "starting":
            return "stalled" if self.recovery.hold else "working" if self.task else "idle"
        return DERIVED.get(state, "idle")

    def set_state(self, state: str, also: Optional[Callable[[InstanceState], None]] = None) -> None:
        old = self.derived()
        if state != self.state:
            self.log("launcher_state", old=self.state, new=state)
            if state == "waiting_human":
                self.waiting_since_wall = _wall()  # resume-prompt T§3
        self.state = state
        if state not in ("working", "suspending"):
            self.ready_since = self.stopped_mono = self.stopped_wall = None
            self.stopped_published = False
            self.pending_inactivity_op = None
        derived = self.derived()

        def put(s: InstanceState) -> None:
            s.launcher_state, s.state = state, derived
            if state not in ("working", "suspending"):
                s.stopped = None
            if state == "idle" and not s.notes.get("idle_since"):
                s.notes["idle_since"] = clock.iso(clock.now())
            elif state != "idle":
                s.notes.pop("idle_since", None)
            if also is not None:
                also(s)
        self.update(put)
        if derived != old and self.task is not None:
            self.refresh_prefix()

    def screen(self) -> Classification:
        text = self.tmux.capture(self.pane) if self.pane is not None else ""
        self.last_screen = text or ""
        self.last_screen_task = self.task.get("id") if self.task else None
        cls = classify(self.adapter, self.last_screen, self.setting("tail_lines"), clock.now())
        return auto_resume.current_notice(self, cls)

    def quiet(self) -> bool:
        """No attached client typed during the last ``write_quiet_seconds`` (operations F§10 test 20)."""
        if not self.session:
            return True
        activity = self.tmux.client_activity(self.session)
        return activity is None or _wall() - activity >= self.setting("write_quiet_seconds")

    def client_input_since(self, wall: float) -> bool:
        """An attached tmux client typed after ``wall`` (the activity the quiet check reads); ``tmux send-keys`` and
        kankan's own writes set none (approval-wait T§2.4, resume-prompt T§3)."""
        if not self.session:
            return False
        activity = self.tmux.client_activity(self.session)
        return activity is not None and activity > wall

    def can_write(self, cls: Classification, queue: bool = False) -> bool:
        """A write is allowed on a ready screen (or a queued one while working, when the adapter allows it), with no
        user typing; the first write after a start waits ``ready_settle_seconds`` of uninterrupted ready screen when
        the harness has no status channel (agents T§5.5)."""
        ready = cls.state == "ready" or (queue and self.adapter.queue_while_working and cls.state == "working")
        if not self.settled:
            if cls.state != "ready":
                self.settle_ready = None
                return False
            now = clock.monotonic()
            self.settle_ready = self.settle_ready if self.settle_ready is not None else now
            if now - self.settle_ready < self.setting("ready_settle_seconds"):
                return False
            self.settled = True
        return ready and self.quiet() and (self.harness != "devin" or devindelivery.composer(self) == "empty")

    def forget_turn(self) -> None:
        """Approval-wait T§2.1: a later write to the pane, a signal, a suspension, the end of the task or a restart
        ends the eligibility of the forwarded turn, and of a recovery's reversal."""
        approvalwait.drop(self)
        self.recovered = None

    def paste(self, text: str) -> None:
        self.forget_turn()
        if self.adapter.submit_delay_seconds:
            self.tmux.paste(self.pane, text, self.adapter.submit_key, self.adapter.submit_delay_seconds)
        else:
            self.tmux.paste(self.pane, text, self.adapter.submit_key)
        self.fresh_agent = False
        self.note_write(text)
        self.log("pane_write", text=text[:200])

    def note_write(self, text: str) -> None:
        self.last_write_at, self.last_write_mono, self.last_write_text = _wall(), clock.monotonic(), text

    def send_user_key(self, key: str) -> None:
        """A key a board member asked for in a `keys:` comment (agents T§5.9): sent as given, `Escape` included,
        since the user chose it (kankan's own writes never send it)."""
        if self.pane is None:
            return
        if self.delivery and self.delivery.get("devin") and not self.delivery.get("board_keys"):
            self.save_delivery({**self.delivery, "board_keys": True})
        self.forget_turn()
        self.tmux.run(["send-keys", "-t", self.pane, *(["-l"] if len(key) == 1 else []), key])
        self.note_write(key)

    def stop_requested(self) -> bool:
        return bool(self.load().stop_requested)

    # ------------------------------------------------------------------ startup
    def start(self) -> None:
        """Occupy the lease, rename the session, prepare the worktree, start the agent (agents T§6.5)."""
        procutil.set_child_subreaper()
        self.lease = instances.occupy(self.project, self.instance, {"supervisor": _supervisor_pid()})
        previous = self.load()

        def reset(state: InstanceState) -> None:
            state.stopped = None
            state.status_period = None
            state.status_silent = False
            if not (state.task and (state.screen_blocked or {}).get("card") == state.task.get("card")):
                state.screen_blocked = None
            elif state.screen_blocked is not None:
                state.screen_blocked["blocked"] = False  # keep only the old episode's recovery duties
            state.harness_prompt = None
        self.update(reset)
        if previous.status_period and previous.status_period.get("pid") != os.getpid() and self.pane:
            if _wall() < previous.status_period["hard_deadline"] and self.tmux.pane_pipe(self.pane):
                self.tmux.pipe_close(self.pane)
        worktree = instances.ensure_worktree(self.project, self.instance)
        if previous.block_journal is not None:
            # workflow T§13.1: a `kankan block` interrupted by a crash is finished before the held card resumes (its
            # worktree would otherwise get the card branch back, which the blocked-merge worktree needs)
            from kankan import blocks
            try:
                blocks.resume_block(self.project, self.held_lease)
            except KankanError as err:
                self.log("block_resume_failed", status=err.status.value, error=err.message)
            previous = self.load()
        # limit-reassign T§4: an interrupted reassignment completes, and a retired checkout is cleaned, before the
        # held task resumes or anything checks out
        limit_reassign.recover(self)
        previous = self.load()
        # strong-weak T§6.4: no partner of an earlier agent survives into this one; a resumed task has a new task id,
        # so the earlier tasks' attempt directories go (the partners' changes stay in the worktree)
        partners.end_other_tasks(self.project.paths, self.instance, keep=None)
        # suite warden T§5: no full test run of an earlier agent either
        suitewarden.end_tickets(self.project.paths, self.instance, messages.SUITE_INSTANCE_ENDED)
        # the held task first, so that ``starting`` is written with it (derived ``working``, agents T§5.3): the
        # dispatcher never sees this instance idle while it resumes a card
        self.resume_held(previous)
        auto_resume.started(self)
        self.post_stop_comment()
        self.set_state("starting")
        if self.pane is not None:
            current = self.tmux.run(["display-message", "-p", "-t", self.pane, "#{session_name}"]).stdout.strip()
            wanted = tmux_names.session_name(self.project.settings, self.project.paths.project, self.instance)
            if current != wanted:
                tmux_names.check_name_free(self.tmux, wanted, self.project.paths.repo)
                self.tmux.rename_session(current, wanted)
            self.session = wanted
            self.tmux.set_option(wanted, "@kankan_repo", str(self.project.paths.repo))
        instances.write_agent_file(self.project, self.instance, self.held_lease.session, worktree)
        instances.write_proc(self.project, self.instance, pane=self.pane, tmux_session=self.session,
                             identity=self.code_identity)
        self.spawn_agent()

    def agent_command(self) -> List[str]:
        # devin-harness T§5: while the task lasts the agent restarts with the model UID it started with, also after
        # the Devin list renamed its type (the old name no longer parses) or pointed the name at another model
        started = (self.load().task or {}).get("model")
        try:
            agent_type = parse_type(self.held_lease.type, boardsettings.adapters_for(self.project))
            model, effort = agent_type.model, agent_type.effort
        except KankanError:
            if not isinstance(started, str) or not started:
                raise
            model, effort = started, self.held_lease.type.rsplit("-", 1)[-1]
        if isinstance(started, str) and started:
            model = started
        command = start_command(self.adapter, model, effort)
        self.launched_model = model
        if self.adapter.prompt_cache.get("reporter") == "claude_status_line":
            command += ["--settings", '{"statusLine": {"type": "command", "command": "kankan statusline"}}']
        return command

    def spawn_agent(self) -> None:
        self.forget_turn()  # approval-wait T§2.1: a restarted agent's turn is new
        auto_resume.new_process(self)
        overload_resume.new_process(self)
        worktree = self.project.paths.worktree_root / self.instance
        env = dict(os.environ)
        env.update(KANKAN_INSTANCE=self.instance, KANKAN_SESSION=self.held_lease.session,
                   KANKAN_PROJECT=self.project.paths.project)
        env["PATH"] = instances.agent_path(self.project.paths, env.get("PATH"))
        env.pop(instances.SUPERVISOR_ENV, None)
        launcher_pid = os.getpid()

        def child_setup() -> None:
            procutil.set_pdeathsig(signal.SIGKILL)
            if os.getppid() != launcher_pid:
                os._exit(1)
            for sig in (signal.SIGINT, signal.SIGTSTP, signal.SIGQUIT):
                signal.signal(sig, signal.SIG_DFL)

        command = self.agent_command()
        self.status_silent = False
        self.settled = self.adapter.status is not None  # a status channel gates the first write instead
        self.settle_ready = None
        self.fresh_agent = True
        self.qa_prompted = False
        self.last_cls = "unknown"  # the first ready screen of a new process ends no turn of its predecessor

        def fresh(state: InstanceState) -> None:
            state.status_silent = False
            state.turn_ended_at = None  # agents T§5.7: a restarted agent is cold
            state.partner_command_at = None  # strong-weak T§7: so is the estimate a partner command advanced
        self.update(fresh)
        listening = self.open_status_period("start", self.adapter.start_timeout_seconds + 10)
        self.agent = subprocess.Popen(command, cwd=str(worktree), env=env, preexec_fn=child_setup)
        if listening and self.status_channel is not None:
            self.status_channel.start_reader()
        self.start_deadline = clock.monotonic() + self.adapter.start_timeout_seconds
        instances.write_proc(self.project, self.instance, agent=self.agent.pid)
        self.log("agent_started", pid=self.agent.pid, command=command)

    def startup_step(self, cls: Classification) -> None:
        if self.agent is not None and self.agent.poll() is not None:
            self.failed_start("the agent exited before it was ready")
        if self.status_gate(cls):
            self.agent_ready()
            return
        if self.start_deadline is not None and clock.monotonic() >= self.start_deadline \
                and not login.harness_out(self.project, self.harness):
            self.close_status_period("deadline")
            self.failed_start("it was not ready before its startup deadline", screen=True)

    def agent_ready(self) -> None:
        self.log("agent_ready")
        state = self.load()
        for card_id, causes in list(state.label_causes.items()):
            if (causes.get(self.project.cfg.labels["error"]) or {}).get("cause") == "startup":
                try:
                    labels.clear_label(self.project, card_id, self.project.cfg.labels["error"], "startup", self.store)
                except KankanError as err:
                    self.log("label_failed", error=err.message)
        from kankan import codecheck
        installed = codecheck.installed_identity()
        if installed is not None and installed["code"] == self.code_identity.get("code"):
            codecheck.clear(self.project, self.instance)  # agents T§11: the instance runs the installed kankan
        def started(s: InstanceState) -> None:
            s.start_failures = None  # assignment fallback T§2: in the update that makes the instance ready
        target = (self.resume_state or "working") if self.task is not None else "idle"
        if self.recovery.hold:  # agy-quota-resume T§2: the task's prompt waits for the quota's reset
            self.prev_state, target = target, "limited"
        self.set_state(target, also=started)
        self.resume_state = None

    resume_state: Optional[str] = None

    def failed_start(self, reason: str, screen: bool = False) -> NoReturn:
        """The agent did not start: the held card (if any) gets `Error` (cause ``startup``) with the screen's last
        lines when the start timed out; the launcher fails (the supervisor restarts it)."""
        self.close_status_period("failed")
        count = self.update(lambda state: count_start_failure(state, reason, clock.now().isoformat(timespec="microseconds")))
        self.log("start_failure_counted", count=count, reason=reason)
        text = messages.START_FAILED.format(instance=self.instance, reason=reason)
        if screen:
            lines = [line.replace("`", "'") for line in clean(self.last_screen).splitlines() if line.strip()]
            text = messages.START_FAILED_SCREEN.format(text=text, excerpt="\n".join(lines[-15:]))
            self.log("start_screen", lines=lines[-15:])
        if self.task is not None:
            try:
                labels.set_label(self.project, self.task["card"], self.project.cfg.labels["error"], "startup",
                                 self.store, comment=text, op_id=f"startup-{self.task['id']}",
                                 attribution=self.attribution(text))
            except KankanError as err:
                self.log("label_failed", error=err.message)
        raise AgentStartError(Status.NEEDS_ACTION, text)

    # ------------------------------------------------------------------ status channel (agents T§5.5)
    def open_status_period(self, reason: str, duration: float) -> bool:
        config = self.adapter.status
        if config is None or self.status_silent or self.pane is None:
            return False
        self.close_status_period("replaced")
        if self.status_channel is None:
            path = self.project.paths.kankan_dir / "instances" / f"{self.instance}.status.fifo"
            self.status_channel = OscChannel(config, self.tmux, self.pane, path)
        now = _wall()
        if not self.status_channel.listen(reason, clock.monotonic() + duration):
            if self.status_channel.pipe_error:
                self.log("status_pipe_failed", error=self.status_channel.pipe_error)
            return False
        self.status_listening = True
        self.status_events.clear()
        self.status_ready_since = None
        self.update(lambda state: setattr(state, "status_period",
                                          {"pid": os.getpid(), "started": now, "hard_deadline": now + duration}))
        self.log("status_period_opened", reason=reason)
        return True

    def read_status_events(self) -> None:
        channel = self.status_channel
        if channel is None:
            return
        events = channel.events()
        self.status_events.extend(events)
        if events:
            last = events[-1]
            record: StatusLast = {"status": last.status, "value": last.value,
                                  "at": _wall() + last.at - clock.monotonic()}
            self.update(lambda state: setattr(state, "status_last", record))
            if last.status == "ready" and self.state in TURN_STATES:
                self.record_turn_end(record["at"])
                self.turn_recorded = True
        unknown = channel.unknown_values()
        if unknown:
            self.log("status_value_unknown", value=unknown[0])
            self.mark_status_silent()

    def mark_status_silent(self) -> None:
        if not self.status_silent:
            self.status_silent = True
            self.update(lambda state: setattr(state, "status_silent", True))
            self.log("status_channel_silent")

    def close_status_period(self, reason: str) -> None:
        channel = self.status_channel
        if channel is None or not self.status_listening:
            return
        channel.stop()
        self.read_status_events()
        self.status_listening = False
        self.update(lambda state: setattr(state, "status_period", None))
        self.log("status_period_closed", reason=reason)

    def status_gate(self, cls: Classification) -> bool:
        """Before the first write after a start: a ready screen, and with a status channel a ready statement held
        for ``settle_seconds`` (a silent channel falls back to the screen)."""
        channel = self.status_channel
        if channel is None or not self.status_listening:
            return cls.state == "ready"
        config = channel.config
        self.read_status_events()
        if self.status_silent:
            self.close_status_period("ready" if cls.state == "ready" else "replaced")
            return cls.state == "ready"
        now = clock.monotonic()
        if cls.state != "ready":
            self.status_ready_since = None
            return False
        self.status_ready_since = now if self.status_ready_since is None else self.status_ready_since
        last = self.status_events[-1] if self.status_events else None
        if last is None and now - self.status_ready_since >= config.silent_seconds:
            self.mark_status_silent()
        if not self.status_silent and not (last is not None and last.status == "ready"
                                           and now - last.at >= config.settle_seconds):
            return False
        self.close_status_period("ready")
        return True

    # ------------------------------------------------------------------ resuming a held card (workflow T§19.3)
    def resume_held(self, before: Optional[InstanceState] = None) -> None:
        """At start: the task of a card this instance holds ``active`` resumes (its record's session was rotated by
        ``occupy``), with the task ID's restart counter increased; a ``waitinguser`` task without new input goes back
        to waiting without a prompt. A task in the state whose record no longer names this instance is dropped.
        ``before`` is the state as the previous launcher left it (read before this one wrote ``starting``)."""
        from kankan import forward
        state = before or self.load()
        held = activation.assigned_to(self.project, self.instance, ("active",))
        previous = state.task or {}
        if not held:
            if state.task is not None:
                from kankan import qa
                qa.dropped(self, previous)
                self.log("task_dropped", task=previous.get("id"))
            paths = self.project.paths
            costs.guard(paths, "stop_others", None, costs.stop_others, paths, self.instance)
            def clear(s: InstanceState) -> None:
                s.task = None
                s.delivery = None
                s.screen_blocked = None
                s.suspension_logged = None
                s.limit_recovery = s.overload = None
            self.update(clear)
            return
        record = held[0]
        restarts = 0
        if previous.get("assignment") == record.assignment:
            try:
                restarts = int(str(previous.get("id", "")).rsplit("-", 1)[1]) + 1
            except (IndexError, ValueError):
                restarts = 1
        worktree = self.project.paths.worktree_root / self.instance
        same = previous.get("assignment") == record.assignment
        # the after-lock steps a crash or a Trello failure left (agents T§6.4); without a trace of them, the
        # idempotent members and claim comment are done again (never the implementer label, workflow T§8.1)
        steps = list(previous.get("after_lock") or []) if same and "after_lock" in previous else ["members", "claim"]
        integrated = record.stage == "done" and record.merge is not None
        task = {**(previous if same else {}), "id": activation.task_id(record.assignment or "", restarts),
                "card": record.card, "short": record.short, "phase": "integration" if integrated else record.stage,
                "kind": record.kind,
                "assignment": record.assignment, "branch": record.branch, "worktree": str(worktree),
                "type": record.holder_type, "resumed": True, "after_lock": steps,
                "integration_branch": record.integration_branch or self.project.cfg.integration_branch}
        if integrated:
            task.update(integration_closeout=True, after_lock=[])
        task.pop("suspend_cause", None)  # a restarted agent needs its own request if the live condition persists
        if task.get("label_prompted") and state.delivery and messages.QA_LABEL_REMOVED_PROMPT in state.delivery.get("text", ""):
            task.pop("label_prompted")
        if record.kind != "question" and same and previous.get("kind") == "question":
            from kankan import qa
            for key in ("conversation", "turn", "integration", "reflog", "question_label_removed", "label_prompted"):
                task.pop(key, None)
            if qa.valid_conversation(previous.get("conversation")):
                qa.drop_orphan(self.project, record.card, previous["conversation"])
        waiting = state.state == "waitinguser" or state.launcher_state == "waiting_human" \
            or auto_resume.waited(self, state, record.assignment)
        pending = state.pending_forward
        uncertain_forward = bool(self.harness == "devin" and same and pending and pending.get("card") == record.card
                                 and pending.get("status") == "sending")
        replay_forward = bool(not uncertain_forward and same and pending and pending.get("card") == record.card
                              and pending.get("status") in ("queued", "sending"))
        self.task = task

        def put(s: InstanceState) -> None:
            s.task = task
            s.signal = None
            s.suspend_requested = None
            if same and s.delivery and s.delivery.get("retired"):
                self.remember_delivery_cleanup(s)
            s.delivery = None
            if not same:
                s.suspension_logged = None
                s.screen_blocked = None
            if record.kind != "question":
                s.question_checkout = False
            pending = s.pending_forward
            if same and pending and pending.get("card") == record.card and pending.get("task_id") == previous.get("id"):
                pending["op_id"] = forward.forward_op_id(pending)
                pending["task_id"] = task["id"]
                if pending.get("status") == "sending":
                    pending.setdefault("head", None)  # approval-wait T§2.1: a legacy journal has no usable baseline
                    if uncertain_forward:
                        pending["uncertain"] = True
                        pending.pop("recovery_transcript", None)
                        pending.pop("recovery_published", None)
                    else:
                        pending["status"] = "queued"
        self.update(put)
        self.count_from_now(task)
        self.log("task_resumed", card=record.card, task=task["id"], waiting=waiting)
        if integrated:
            self.board_check(force=True)
            return
        if steps:
            activation.finish(self.project, self.held_lease, record, task)
        failure = activation.resume_worktree(self.project, record, worktree)
        if failure is not None:
            self.resume_state = "waiting_human"
            self.reconcile_waiting = waiting
            self.hold_for_reconciliation(failure)
            return
        if record.kind == "question":
            self.resume_question(task, record)
            return
        if replay_forward or (waiting and not uncertain_forward and not self.new_input(record)
                              and not (self.harness == "devin" and self.store.cause(
                                  record.card, self.project.cfg.labels["error"]) == "delivery")):
            self.resume_state = "waiting_human"
            self.waiting_saw_ready = True
            return
        self.resume_state = "working"
        self.writes = [Write("prompt", activation.task_prompt(record.stage))]
        self.prompt_sent = False

    def resume_question(self, task: Dict[str, Any], record: cards.Record) -> None:
        """Workflow T§11.7: the journal completed, then no prompt when the latest answer covers every input, otherwise
        a new turn with the uncovered inputs and the task prompt (the agent rebuilds its context from the thread)."""
        from kankan import qa
        outcome = qa.resume(self, task, record)
        self.update(lambda s: setattr(s, "task", task) if s.task and s.task.get("id") == task["id"] else None)
        if outcome == "retry":
            self.qa_resume_record = record
            self.last_comment_poll = clock.monotonic()
            self.next_comment_poll = self.last_comment_poll + self.card_poll_interval()
            self.resume_state = "working"
            return
        self.qa_resume_record = None
        if outcome == "handoff":
            self.task = None
            self.update(lambda s: setattr(s, "task", None))
            self.log("task_dropped", task=task["id"], reason="handed_off")
            return
        if outcome == "waiting":
            self.resume_state = "waiting_human"
            self.waiting_saw_ready = True
            return
        self.resume_state = "working"
        self.writes = [Write("prompt", activation.task_prompt(record.stage))]
        self.prompt_sent = False

    def hold_for_reconciliation(self, failure: activation.Failure) -> None:
        """Workflow T§19.3: the held card cannot be resumed in this worktree (``needs_reconciliation``): the card gets
        `Error` with the failure's comment and keeps its holder; the agent gets no prompt. The worktree is checked
        again when a board member removes that `Error` (``reconcile_step``), never in a loop."""
        task = self.held_task
        self.reconcile = failure
        self.reconcile_attempt += 1
        self.writes = []
        self.prompt_sent = False
        self.log("resume_refused", card=task["card"], status=Status.NEEDS_RECONCILIATION.value, cause=failure.cause)
        try:
            # one comment per holding and report: a restart repeats the first op-id (no new comment), a check after
            # the `Error` was removed that fails again comments anew
            labels.set_label(self.project, task["card"], self.project.cfg.labels["error"], failure.cause, self.store,
                             comment=failure.comment,
                             op_id=f"resume-{failure.cause}-{task['assignment']}-{self.reconcile_attempt}",
                             attribution=self.attribution(failure.comment, task))
        except KankanError as err:
            self.log("label_failed", error=err.message)

    def reconcile_step(self, cls: Classification) -> bool:
        """While the resume waits for the worktree: a stop exits keeping the card, as a waiting instance does
        (``stop_step``); every ``wait_poll_seconds``, once the card has no `Error` any more, the worktree is checked
        again and the task's prompt queued when it passes."""
        if self.stop_requested():
            self.log("stop_honoured")
            return self.stop_step(cls)
        now = clock.monotonic()
        if now < min(self.next_reconcile_check, self.last_reconcile_check + self.card_poll_interval()):
            return self.exit_now
        self.last_reconcile_check = now
        self.next_reconcile_check = now + self.card_poll_interval()
        task = self.held_task
        try:
            card = self.project.board.card(task["card"], LIVE)
        except KankanError as err:
            self.log("board_check_failed", error=err.message)
            return self.exit_now
        if card is None or self.project.cfg.labels["error"] in card.label_ids:
            return self.exit_now
        value = self.project.refs.read(card_ref(task["card"]))
        if value is None:
            return self.exit_now
        record = cards.Record.from_blob(value.meta)
        failure = activation.resume_worktree(self.project, record, self.project.paths.worktree_root / self.instance)
        if failure is not None:
            self.hold_for_reconciliation(failure)
            return self.exit_now
        self.reconcile = None
        self.log("resume_reconciled", card=task["card"], waiting=self.reconcile_waiting)
        if self.reconcile_waiting and not self.new_input(record):
            # workflow T§19.3: a `waitinguser` task without new input waits again, without a prompt
            self.waiting_saw_ready = True
            self.set_state("waiting_human")
            return self.exit_now
        self.writes = [Write("prompt", activation.task_prompt(task["phase"]))]
        self.prompt_sent = False
        self.set_state("working")
        return self.exit_now

    def new_input(self, record: cards.Record) -> bool:
        """A board member's comment after the card's comment cursor, or a ticked approval item, arrived while the
        launcher was away (workflow T§19.3)."""
        from kankan import forward
        return forward.has_new_input(self, record)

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

    def own_children(self) -> Set[int]:
        """The children this process polls across steps, which ``procutil.reap_adopted`` must leave to their ``Popen``
        (agents T§4.2): the agent, its login check, the login coordinator's checks and the retired model checks. The
        launcher is a child subreaper, so every orphan of the agent's tree (a daemonized test tmux
        server, a background shell) becomes its child, and a zombie it never reaps counts against the user's task
        limit. Every other child of the launcher is waited for within the step that starts it, and the launcher's only
        other thread (the status reader) starts no process: a thread added later that starts one must register it
        here, or the scan could take its exit status."""
        own = {self.agent.pid} if self.agent is not None else set()
        if self.login_check is not None and self.login_check.process is not None:
            own.add(self.login_check.process.pid)
        if self.coordinator is not None:
            own |= self.coordinator.children()
        return own | modelcheck.poll_retired()

    def shutdown(self) -> None:
        if self.status_channel is not None:
            try:
                self.close_status_period("replaced")
                self.status_channel.close()
            except (OSError, KankanError) as err:
                self.log("status_pipe_failed", error=str(err))
        if self.lease is None:
            return
        pid = self.agent.pid if self.agent is not None else 0
        started = procutil.start_time(pid) if pid else 0
        # strong-weak T§6.4: the partners first, so that the tree kill does not reach an adopted runner before it
        # drains its session and records the stop
        partners.end_attempts(self.project.paths, self.instance, delete_sessions=True)
        suitewarden.end_tickets(self.project.paths, self.instance, messages.SUITE_INSTANCE_ENDED)
        survivors = procutil.terminate_agent_tree(pid, started, grace=instances.KILL_GRACE,
                                                  keep=self.adapter.restart_keep, own=set())
        if self.agent is not None:
            self.agent.poll()
        procutil.reap_adopted(self.own_children())
        sid = os.getsid(0)
        if sid == instances.pane_sid():
            survivors += procutil.terminate_session(sid, {os.getpid(), os.getppid()}, grace=instances.KILL_GRACE)
        if survivors:
            self.log("agent_leftovers", pids=survivors)
            data = instances.read_proc(self.project, self.instance) or {}
            data["unavailable"] = [{"pid": pid, "start": start} for pid in set(survivors)
                                   if (start := procutil.start_time(pid)) is not None]
            atomic_write_json(instances.proc_path(self.project.paths, self.instance), data)
        try:
            self.update(lambda state: setattr(state, "launcher_state", "stopped"))
        except Exception:  # noqa: BLE001 - shutdown must release the lease
            pass
        instances.release(self.project, self.held_lease)
        self.lease = None

    def step(self) -> bool:
        """One pass (agents T§5.2): True when the launcher must exit."""
        if self.exit_now:
            return True
        self.steps += 1
        self.turn_recorded = False
        self.screen_stale = False
        if self.lease_revoked():
            return True
        procutil.reap_adopted(self.own_children())
        cls = self.screen() if self.agent is not None or self.state != "starting" else Classification("unknown")
        auto_resume.observe(self, cls)  # before the board check: an outage does not delay a report's date
        overload_resume.observe(self, cls)
        if not self.board_ready(cls):
            return self.outage_step(cls)
        self.check_code()
        self.fallback_duties()
        cls = self.login_step(cls)
        if self.state == "logged_out":
            if self.task is not None and limit_reassign.pending(self) is None:
                self.board_check()
            return self.stop_requested()  # agents T§7.6: a stop exits at once, keeping the card
        self.check_delivery(cls)
        if self.task is not None:
            self.retry_delivery_cleanup()
        if self.harness == "devin" and self.task is not None and cls.state in ("ready", "working"):
            from kankan import forward
            forward.reconcile_uncertain(self, cls)
        cls = self.delivery_screen(cls)
        dialog = self.answer_dialogs(cls)
        if self.state == "stopping":
            return self.stop_step(cls)
        if self.state == "starting":
            if self.stop_requested() and (self.task is None or self.recovery.hold):
                return True
            self.startup_step(cls)
            return self.exit_now
        if self.task is None and self.state in ("closing", "idle", "limited"):
            self.recover_cardless_limit()  # false-usage-limits T§2: before the dialog and screen-watch returns
        self.end_completed_limit()  # false-usage-limits T§2: also before the dialog and screen-watch returns
        if dialog:
            if self.state in ("working", "suspending"):
                self.track_terminal_input()
            self.clear_stopped()
            return False
        recovering = self.state == "limited" and auto_resume.holds(self)
        # agy-quota-resume T§3: recovery reports a screen it does not know itself; a draft below an error hides the
        # prompt. Blocked: no write, no forwarding; the card's checks go on
        if not recovering and not self.draft_over_error(cls) and screenwatch.step(self, cls):
            if self.state in ("working", "suspending"):
                self.track_terminal_input()
            self.clear_stopped(keep_report=True)
            if self.task is not None:
                self.board_check()
            if self.stop_requested():
                if self.completion_pending():
                    self.working(cls)
                    self.closing(cls)
                fresh = self.screen()
                self.check_delivery(fresh)
                fresh = self.delivery_screen(fresh)
                if fresh.state == "unknown":
                    return self.stop_blocked("screen")
                screenwatch.step(self, fresh)
            return self.exit_now
        self.track_turn(cls)
        self.track_limit(cls)
        if self.state == "limited":
            stopping = self.stop_requested()
            recovering = auto_resume.holds(self)
            if not recovering:
                self.report_limit_stop(stopping)
            if self.task is not None:
                limit_reassign.poll(self, cls)
            if self.task is not None and limit_reassign.pending(self) is None:
                self.board_check()  # limit-reassign T§2: board changes apply after a pending handover's release
            if self.task is None:
                if not stopping and self.state == "limited":
                    auto_resume.retire_due(self)
            elif recovering and self.state == "limited" and limit_reassign.pending(self) is None:
                if stopping:  # agy-quota-resume F§2: nothing is typed, the card stays held
                    self.log("stop_honoured", task=self.task.get("id"))
                    return True
                auto_resume.act(self, cls)
            return self.exit_now or (stopping and self.task is None)
        if self.state == "idle":
            return self.idle(cls)
        if self.task is not None:
            self.board_check()
        if self.stop_requested() and not self.completion_pending():
            from kankan import forward
            if (self.delivery and self.delivery.get("devin") and self.delivery["failed"]) \
                    or (self.delivery is None and self.harness == "devin" and forward.uncertain_pending(self.load())):
                return self.stop_blocked("delivery")
        if self.exit_now:
            return True
        if self.task is not None:
            overload_resume.settle(self)
            if overload_resume.stops(self):
                self.log("stop_honoured", task=self.task["id"])
                return True
        if self.reconcile is not None and self.task is not None:
            return self.reconcile_step(cls)
        if self.qa_resume_record is not None and self.task is not None and self.state != "suspending" \
                and not self.suspend_pending():
            if clock.monotonic() >= min(self.next_comment_poll, self.last_comment_poll + self.card_poll_interval()):
                self.resume_question(self.task, self.qa_resume_record)
                if self.resume_state is not None:
                    self.set_state(self.resume_state)
                    self.resume_state = None
            return False
        if self.writes and not self.completion_pending():  # false-usage-limits T§2: the signal ends the task first
            return self.flush(cls)
        if self.state in ("working", "suspending"):
            self.working(cls)
        elif self.state == "waiting_human":
            if self.stop_requested():  # agents T§7.3 step 7: a waiting instance exits at once, keeping its card
                self.log("stop_honoured", task=self.task.get("id") if self.task else None)
                return self.stop_step(cls)
            from kankan import forward
            forward.step(self, cls)
        elif self.state == "waiting_tests":  # a graceful stop waits for the result (suite warden F§8)
            suitewait.step(self, cls)
        elif self.state == "closing":
            self.closing(cls)
        return self.exit_now

    def outage_step(self, cls: Classification) -> bool:
        """The board is unreachable: only local evidence and the pane are served. A graceful stop rechecks a failed
        Devin delivery against the screen and the transcript (publishing nothing), then keeps the card and exits,
        reporting an actual screen block before the delivery failure (devin-delivery T§4)."""
        if self.state in ("working", "suspending"):
            self.track_terminal_input()
            if overload_resume.active(self):
                self.clear_stopped()
            else:
                self.outage_stop(self.delivery_screen(cls))
        stopping = self.stop_requested()
        if stopping and (self.recovery.hold or auto_resume.holds(self)) \
                and not self.completion_pending():
            return True
        if overload_resume.stops(self):
            return True
        delivery = self.delivery
        failed = stopping and delivery is not None and delivery.get("devin") and delivery["failed"]
        recovered = failed and delivery is not None and devindelivery.evidence(self, cls, delivery) == "confirmed"
        from kankan import forward
        uncertain = forward.uncertain_pending(self.load()) if stopping and self.harness == "devin" and delivery is None else None
        uncertain_recovered = uncertain is not None and forward.uncertain_echo(self, uncertain)
        blocked = self.state not in ("starting", "stopping", "logged_out") \
            and not (self.state == "limited" and auto_resume.holds(self)) and not self.draft_over_error(cls) \
            and screenwatch.step(self, self.delivery_screen(cls), publish=False)
        if blocked and stopping:
            return self.stop_blocked("screen", release=False)
        if ((failed and not recovered) or (uncertain is not None and not uncertain_recovered)) \
                and not self.completion_pending():
            return self.stop_blocked("delivery", release=False)
        return False

    def draft_over_error(self, cls: Classification) -> bool:
        """The screen is unrecognized only for the draft below a temporary error (auto-resume T§7)."""
        if cls.state != "unknown" or not overload_resume.active(self):
            return False
        self.unknown_since = None
        return True

    def outage_stop(self, cls: Classification) -> None:
        """Follow the agent's stop while the board is unreachable, since `kankan status` needs no board: only its time
        is kept and shown. The wait for the reminder or `Error` starts once the board answers, so that an agent that
        forgot to wait is put back to waiting first (agent-stops T§3.4)."""
        if cls.state != "ready":
            self.went_on(cls)
        elif self.take_signal_peek():
            self.clear_stopped()
        elif self.task and self.harness_episode is None and not self.unstarted() and not self.writes \
                and self.reconcile is None and self.qa_resume_record is None:
            now = clock.monotonic()
            self.begin_stop(now)
            self.publish_stop_if_due(now)

    def delivery_screen(self, cls: Classification) -> Classification:
        if self.harness == "devin" and cls.state in ("unknown", "ready", "working"):
            delivery = self.delivery
            draft = devindelivery.composer(self, delivery.get("text") if delivery is not None else None)
            if delivery is not None and draft in ("draft", "ambiguous"):
                return Classification(draft)
            if draft != "empty" and (cls.state == "ready" or delivery is not None):
                return Classification("unknown")
        return cls

    def lease_revoked(self) -> bool:
        """Every poll interval: the instance ref still names this session (agents T§5.2 step 2)."""
        now = clock.monotonic()
        if now < self.next_lease_check:
            return False
        self.next_lease_check = now + self.setting("poll_seconds")
        try:
            instances.verify_owner(self.project, self.instance, self.held_lease.session)
        except KankanError:
            self.log("lease_revoked")
            return True
        return False

    def board_ready(self, cls: Classification) -> bool:
        """Check board binding, version and lists while idle as well as while holding a card."""
        now = clock.monotonic()
        if self.registry_loss is None and now >= self.next_registry_check:
            self.next_registry_check = now + self.setting("wait_poll_seconds")
            try:
                snapshot = self.project.board.snapshot(LIVE)
                check_registry(self.project.cfg, snapshot.desc)
                dispatcher.check_lists(self.project, snapshot)
            except KankanError as err:
                if "board_registry" in (err.data or {}):
                    self.registry_loss = err
                elif err.status not in (Status.NETWORK_ERROR, Status.TRELLO_ERROR):
                    raise
                self.log("board_check_failed", error=err.message)
                self.board_unreachable = True
            else:
                self.board_unreachable = False
        if self.registry_loss is not None:
            if self.task is not None and cls.state == "working":
                return False  # let the current agent turn finish without writing to the board or the pane
            raise self.registry_loss
        return not self.board_unreachable

    def check_code(self) -> None:
        """Agents T§11: the version check (``codecheck``), at most every poll interval."""
        from kankan import codecheck
        codecheck.step(self)

    def trust_allowed(self) -> bool:
        worktree = os.path.realpath(self.project.paths.worktree_root / self.instance)
        root = os.path.realpath(self.project.paths.worktree_root)
        return worktree.startswith(root + os.sep)

    def answer_dialogs(self, cls: Classification) -> bool:
        """Known dialogs are answered with their keys once per appearance (Codex's model retirement notice: "Use
        existing model", logged with its text); the trust window only under ``worktree_root`` (agents T§5.9)."""
        if cls.state == "trust":
            if not self.trust_allowed():
                if not self.trust_warned:
                    self.log("trust_not_answered", worktree=str(self.project.paths.worktree_root / self.instance))
                    self.trust_warned = True
                return True
            if self.quiet() and self.known_answered != "trust":
                self.forget_turn()
                self.tmux.send_keys(self.pane, cls.answer or [])
                self.known_answered = "trust"
                self.log("trust_answered")
            return True
        if cls.state == "known":
            if self.quiet() and self.known_answered != cls.pattern:
                self.forget_turn()
                self.tmux.send_keys(self.pane, cls.answer or [])
                self.known_answered = cls.pattern
                lines = [line for line in clean(self.last_screen).splitlines() if line.strip()]
                self.log("dialog_answered", dialog=cls.pattern, keys=cls.answer, text=lines[-15:])
            return True
        self.known_answered = None
        return False

    # ------------------------------------------------------------------ the dispatcher's duties as a fallback
    def fallback_duties(self) -> None:
        """While no dispatcher is alive, a launcher reads the setting cards (agents T§3.2) and may be elected login
        coordinator (agents T§8); with a dispatcher alive both are the dispatcher's. While a setting card's fast-poll
        window is open, the settings read runs every ``fast_poll_seconds`` (fast-poll T§5). Due title work of the
        fast-poll indicator has its own check, apart from the settings read's interval (fast-poll-indicator T§3)."""
        now = clock.monotonic()
        interval = fastpoll.settings_interval(self.project)
        if now >= min(self.next_duties, self.last_duties + interval):
            self.last_duties = now
            self.next_duties = now + interval
            try:
                if not login.dispatcher_alive(self.project.paths):
                    boardsettings.poll(self.project)
            except KankanError as err:
                self.log("settings_fallback_failed", status=err.status.value, error=err.message)
        if fastpoll_titles.due(self.project) and not login.dispatcher_alive(self.project.paths):
            try:
                fastpoll_titles.reconcile(self.project)
            except KankanError as err:
                self.log("fast_poll_title_fallback_failed", status=err.status.value, error=err.message)
        if self.pane is not None and isinstance(self.tmux, Tmux):  # the coordinator drives real tmux sessions
            self.coordinator = login.coordinate(self.project, is_dispatcher=False, tmux=self.tmux)

    # ------------------------------------------------------------------ logged-out harness (agents T§8)
    def login_step(self, cls: Classification) -> Classification:
        """A logged-out screen, confirmed by the harness's ``login_check`` when it has ``login_check_confirms``:
        ``mark_out``, the instance ``logged_out`` (``stalled``), keeping its card and agent; the advance warning;
        the recovery once the harness is no longer out (the agent restarted when the adapter says so, the task's
        prompt sent again)."""
        now = clock.monotonic()
        if self.last_screen and now >= self.next_expiring_note:
            left = expiring(self.adapter, self.last_screen, self.setting("tail_lines"))
            if left:
                self.next_expiring_note = now + 60
                login.note_expiring(self.project.paths, self.harness, left)
        if cls.state == "logged_out":
            cls = self.confirm_logged_out(cls)
        if self.state == "logged_out":
            if self.task is not None and limit_reassign.pending(self) is not None:
                limit_reassign.poll(self, cls)
                if limit_reassign.pending(self) is not None:
                    return cls
            if not login.harness_out(self.project, self.harness):
                current = limit_reassign.episode(self)
                if self.task is None and current is not None and current.get("retire") is not None:
                    limit_reassign.retire(self)
                    self.last_screen = ""
                    self.last_screen_task = None
                    return Classification("unknown")
                self.after_login()
        return cls

    def without_login_words(self) -> Classification:
        return classify(dataclasses.replace(self.adapter, logged_out=[]), self.last_screen,
                        self.setting("tail_lines"), clock.now())

    def confirm_logged_out(self, cls: Classification) -> Classification:
        if self.state == "logged_out":
            return cls
        if not login.harness_out(self.project, self.harness):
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
                    self.log("login_pattern_unconfirmed", pattern=cls.pattern)
                    self.login_in_until = now + self.setting("login_poll_minutes") * 60
                    return self.without_login_words()
        login.mark_out(self.project, self.harness, self.instance, excerpt=tail(self.last_screen, 15),
                       pattern=cls.pattern, login_files=self.adapter.login_files)
        if self.state == "starting":
            self.start_deadline = None  # no failed start while logged out
            self.close_status_period("replaced")
        self.prev_state = self.state if self.state != "limited" else self.prev_state
        if self.task is not None and limit_reassign.pending(self) is None:
            current = limit_reassign.episode(self)
            if current is None or current.get("retire") is None:
                limit_reassign.end_episode(self, current)
            self.clear_limit_labels(self.task["card"])
            self.resume_label = self.resume_window = None
        self.set_state("logged_out")  # an agent that starts logged out too: the recovery restarts it (agents T§8)
        return cls

    def after_login(self) -> None:
        """The harness is logged in again: the agent restarts when the adapter says so, and the task's prompt is sent
        again (comments added meanwhile are forwarded at the next wait)."""
        self.log("login_recovered", restart=self.adapter.login_restart)
        self.note_kankan_message()
        self.ready_since = None
        self.inactivity_reported = False
        self.reset_delivery()
        if self.task is not None and self.prev_state != "starting" and self.reconcile is None:
            # an agent that started logged out keeps the writes its start decided (resume_held)
            self.writes = [Write("prompt", activation.task_prompt(self.task["phase"]))]
            self.prompt_sent = False
            self.task["resumed"] = True
        held = auto_resume.relogin(self)  # agy-quota-resume T§2: the quota's deadline outlives the logout
        if (self.adapter.login_restart or self.prev_state == "starting") and self.agent is not None:
            # agents T§8: each launcher of the harness restarts its agent; one that never became ready always does
            agent = self.agent
            partners.end_attempts(self.project.paths, self.instance, delete_sessions=True)
            suitewarden.end_tickets(self.project.paths, self.instance, messages.SUITE_INSTANCE_ENDED)
            survivors = procutil.terminate_agent_tree(agent.pid, procutil.start_time(agent.pid), grace=instances.KILL_GRACE,
                                                      keep=self.adapter.restart_keep, own=set())
            agent.poll()
            if not survivors and self.task is not None:
                partners.reopen_task(self.project.paths, self.instance, str(self.task["id"]))
            if self.task is not None:
                self.resume_state = "waiting_human" if self.reconcile is not None else self.resume_state \
                    if self.prev_state == "starting" and self.resume_state \
                    else auto_resume.previous(self) if held else "working"
            self.set_state("starting")
            self.spawn_agent()
            return
        if held:
            self.prev_state = auto_resume.previous(self)
            self.set_state("limited")
            return
        self.set_state("idle" if self.task is None else "waiting_human" if self.reconcile is not None else "working")

    # ------------------------------------------------------------------ idle: activation (agents T§6.4)
    def stop_step(self, cls: Classification) -> bool:
        """A graceful stop of an idle or waiting instance (agents T§7.3 step 7): the launcher enters ``stopping``, types
        the adapter's ``exit_command`` once on a ready screen and waits up to ``exit_timeout_seconds`` for its agent to
        exit; then (or at once without an agent process) it exits, and its shutdown ends what is left. The card, if
        any, stays held. True when the launcher must exit."""
        if self.state != "stopping":
            self.stop_shown = self.derived()
            self.stop_deadline = clock.monotonic() + self.adapter.exit_timeout_seconds
            self.exit_sent = False
            self.set_state("stopping")
        if self.agent is None or self.agent.poll() is not None:
            return True
        if not self.exit_sent and cls.state == "ready" and self.quiet() \
                and (self.harness != "devin" or devindelivery.composer(self) == "empty"):
            self.paste(self.adapter.exit_command)
            self.exit_sent = True
        return self.stop_deadline is not None and clock.monotonic() >= self.stop_deadline

    def stop_blocked(self, reason: str, *, release: bool = True) -> bool:
        """A blocked pane cannot finish its turn during graceful stop."""
        self.update(lambda state: setattr(state, "stop_observation", {"reason": reason, "at": _wall()}))
        task = self.task
        if task is None or not activation.still_held(self.project, self.held_lease, task["card"]):
            return True
        if release and self.unstarted() and self.give_back("stop"):
            return True
        detail = messages.STOP_DELIVERY_REASON if reason == "delivery" else messages.STOP_SCREEN_REASON
        text = messages.STOP_BLOCKED.format(instance=self.instance, reason=detail)
        operation = {"assignment": task["assignment"], "card": task["card"], "text": text,
                     "op": f"stop-blocked-{task['id']}"}

        def remember(state: InstanceState) -> None:
            if not state.stop_comment or state.stop_comment.get("assignment") != task["assignment"]:
                state.stop_comment = operation

        self.update(remember)
        self.post_stop_comment()
        return True

    def post_stop_comment(self) -> None:
        operation = self.load().stop_comment
        if operation is None or self.task is None or operation.get("assignment") != self.task.get("assignment"):
            return
        try:
            with self.project.trello.deadline(clock.monotonic() + 2.0):
                self.project.trello.comment_once(operation["card"], operation["text"], operation["op"])
        except KankanError as err:
            self.log("comment_failed", error=err.message)
            return
        self.update(lambda state: setattr(state, "stop_comment", None))

    def idle(self, cls: Classification) -> bool:
        if self.stop_requested():
            self.log("stop_honoured")
            return self.stop_step(cls)
        if self.harness == "devin" and self.last_write_text and cls.state in ("ready", "working", "unknown") \
                and devindelivery.composer(self, self.last_write_text) == "draft":
            self.retire_devin_conversation()
            return self.exit_now
        hint = self.load().assignment_hint
        now = clock.monotonic()
        candidates: List[tuple[str, str]] = []
        if hint:
            candidates.append((str(hint.get("card")), str(hint.get("assignment"))))
        if now >= self.next_scan:
            self.next_scan = now + self.setting("wait_poll_seconds")
            candidates += [(record.card, record.assignment or "")
                           for record in activation.assigned_to(self.project, self.instance)]
        if (candidates or now >= self.next_worktree_check) and self.worktree_blocked():
            for card_id, assignment in candidates:  # given back as it came: nothing on the card
                released = dispatcher.release_unsent(self.project, self.held_lease.actor(), card_id, assignment)
                self.log("assignment_refused", card=card_id, reason="dirty_worktree", released=released)
            candidates = []
        for card_id, assignment in candidates:
            if self.try_activate(card_id, assignment):
                break
        if hint:
            self.update(lambda state: setattr(state, "assignment_hint", None)
                        if state.assignment_hint == hint else None)
        if self.task is not None and self.state != "starting":  # a restarted agent writes once its new screen is ready
            return self.flush(cls)
        return False

    def worktree_blocked(self) -> bool:
        """Agents T§5.9: at each idle poll (every ``wait_poll_seconds``) and before an assignment is accepted, the
        worktree is checked; uncommitted changes block the instance (alert A8 once per episode) until it is clean."""
        self.next_worktree_check = clock.monotonic() + self.setting("wait_poll_seconds")
        return dirtyworktree.check(self.project, self.instance)

    def try_activate(self, card_id: str, assignment: str) -> bool:
        try:
            done = activation.activate(self.project, self.held_lease, card_id, assignment, self.store)
        except KankanError as err:
            if err.status == Status.CONFIG_ERROR:
                raise
            # an error the activation did not expect gives the assignment back (agents T§6.4, nothing on the card):
            # kept, the card would be retried by this launcher forever; an activated record is left alone
            try:
                released = dispatcher.release_unsent(self.project, self.held_lease.actor(), card_id, assignment)
            except KankanError as release_err:
                released = False
                self.log("release_unsent_failed", card=card_id, error=release_err.message)
            self.log("activation_failed", card=card_id, status=err.status.value, error=err.message, released=released)
            return False
        if done is None:
            return False
        self.begin_task(done.task)
        return True

    def restart_for_model(self, task: Dict[str, Any]) -> bool:
        """devin-harness T§5: an idle agent process started with another model UID than the one the activation
        recorded for ``task`` (a Devin name pointed at another model) is ended and started again with the new
        model, so that the next card does not run on the old one. The card stays held; the new process is a fresh
        agent, which gets the prompt alone."""
        model = task.get("model")
        agent = self.agent
        if agent is None or agent.poll() is not None or not isinstance(model, str) or not model \
                or self.launched_model in (None, model):
            return False
        self.log("agent_restarted_for_model", old=self.launched_model, new=model)
        partners.end_attempts(self.project.paths, self.instance, delete_sessions=True)
        suitewarden.end_tickets(self.project.paths, self.instance, messages.SUITE_INSTANCE_ENDED)
        # the launcher's own probes (login checks of the coordinator) are not part of the agent's tree
        survivors = procutil.terminate_agent_tree(agent.pid, procutil.start_time(agent.pid), grace=instances.KILL_GRACE,
                                                  keep=self.adapter.restart_keep, own=self.own_children())
        agent.poll()
        if not survivors:
            partners.reopen_task(self.project.paths, self.instance, str(task["id"]))
        self.resume_state = "working"
        self.set_state("starting")
        self.spawn_agent()
        return True

    def count_from_now(self, task: Dict[str, Any], activated: bool = False) -> None:
        """The agent's tokens belong to the task's card (card-cost T§3.3)."""
        paths = self.project.paths
        costs.guard(paths, "begin", task["card"], costs.begin, paths, task, self.instance, self.harness, os.environ,
                    activated=activated)

    def begin_task(self, task: Dict[str, Any]) -> None:
        self.note_kankan_message()
        self.inactivity_reports = 0
        self.forget_turn()
        self.count_from_now(task, activated=True)
        auto_resume.clear(self)
        self.task = task  # before a restart, so that `starting` is published with the card held
        restarted = self.restart_for_model(task)
        self.ready_since = None
        self.inactivity_reported = False
        self.harness_episode = None
        self.delivery_failures = 0
        self.prompt_sent = False
        self.reset_delivery()
        prompt = Write("prompt", activation.task_prompt(task["phase"]), initial=True)
        self.writes = [prompt] if self.fresh_agent else [Write("new_conversation", self.adapter.new_conversation),
                                                         prompt]
        if not restarted:
            self.set_state("working")
        self.refresh_prefix()

    # ------------------------------------------------------------------ writes and confirmed delivery (agents T§5.5)
    def flush(self, cls: Classification) -> bool:
        """Send the pending writes, each on a ready screen, confirming the prompt. A stop before the prompt gives the
        card back unstarted; once the prompt is sent the task counts as started."""
        if not self.writes:
            return self.exit_now
        if self.stop_requested() and self.unstarted():
            released = self.give_back("stop")
            if released or not self.prompt_sent:
                self.log("stop_honoured")
                return True
        if self.delivery and self.delivery.get("devin"):
            if not self.delivery["failed"] and not self.exit_now:
                devindelivery.retry(self, self.delivery)
            return self.exit_now
        if self.awaiting is not None or (self.delivery and self.delivery["failed"]):
            return self.exit_now
        if not self.can_write(cls) or clock.monotonic() < self.next_flush:
            return self.exit_now
        write = self.writes[0]
        if not self.input_allowed():
            return self.exit_now
        if write.kind == "prompt" and self.held_task.get("kind") == "question" and not self.held_task.get("turn"):
            from kankan import qa
            try:
                qa.first(self.project, self.held_lease, self.held_task)
            except KankanError as err:
                self.log("qa_turn_failed", status=err.status.value, error=err.message)
                self.next_flush = clock.monotonic() + self.setting("wait_poll_seconds")
                return self.exit_now
            if not self.input_allowed():
                return self.exit_now
        if self.harness == "devin" and write.kind == "prompt":
            devindelivery.send(self, write)
            return self.exit_now
        config = self.adapter.status
        channel_confirms = config is not None and bool(config.confirm.get(write.kind))
        if write.kind == "prompt" or channel_confirms:
            if channel_confirms and config is not None:
                if self.open_status_period("confirmation", config.confirm_seconds + 10) \
                        and self.status_channel is not None:
                    self.status_channel.start_reader()
            attempt = self.delivery["attempt"] if self.delivery else 1
            wall_at = _wall()
            self.save_delivery({"kind": write.kind, "attempt": attempt, "n": self.delivery_failures, "failed": False,
                                "label_set": False, "text": write.text, "sent_at": wall_at})
            self.awaiting = AwaitingWrite(write.kind, clock.monotonic(), wall_at)
        if write.kind == "prompt":
            self.prompt_sent = True
        if write.pending_forward:
            head = approvalwait.baseline(self) if "head" not in (self.load().pending_forward or {}) else None

            def mark_sending(state: InstanceState) -> None:
                if state.pending_forward is not None:
                    state.pending_forward["status"] = "sending"
                    state.pending_forward.setdefault("head", head)  # approval-wait T§2.1: kept across retries
            self.update(mark_sending)
            faults.point("v2_before_forward_paste")
        self.paste(write.text)
        if self.awaiting is None:
            self.writes.pop(0)
            if write.kind == "forward":
                self.note_kankan_message()
            self.next_flush = clock.monotonic() + 1.0
        return self.exit_now

    def input_block(self, card: Optional[Card], phase: str) -> Optional[str]:
        cfg = self.project.cfg
        if card is None or card.closed or card.board_id != cfg.board_id:
            return "gone"
        if card.list_id != cfg.lists.get(phase):
            return "moved"
        if cfg.labels["hold"] in card.label_ids:
            return "hold"
        return None

    def input_allowed(self) -> bool:
        """Recheck the live card immediately before sending a task input."""
        task = self.held_task
        try:
            card = self.project.board.card(task["card"], LIVE)
        except KankanError as err:
            self.log("input_check_failed", card=task["card"], error=err.message)
            return False
        reason = self.input_block(card, task["phase"])
        if reason is not None:
            self.user_action(reason)
            return False
        return True

    def unstarted(self) -> bool:
        """The task's prompt is still to be sent for the first time: the card can go back unstarted."""
        if self.harness == "devin" and devindelivery.unsent(self):
            return True
        return self.unsent_pending is not None or (not self.prompt_sent and not (self.task or {}).get("resumed")
                                                   and any(write.kind == "prompt" and (self.harness != "devin"
                                                           or write.initial) for write in self.writes))

    def save_delivery(self, delivery: Optional[DeliveryState]) -> None:
        self.delivery = delivery
        self.update(lambda state: setattr(state, "delivery", delivery))

    def reset_delivery(self, reason: str = "replaced") -> None:
        self.close_status_period(reason)
        self.awaiting = None
        if self.delivery is not None:
            self.save_delivery(None)

    def activity_since(self, sent_at: float) -> bool:
        """The agent ran an agent command for the task since ``sent_at`` (``task_activity`` or a signal)."""
        if not self.task:
            return False
        state = self.load()
        activity, sig = state.task_activity, state.signal
        return bool((activity and activity["task_id"] == self.task["id"] and activity["at"] >= sent_at)
                    or (sig and sig.get("task_id") == self.task["id"]))

    def confirm_seconds(self) -> float:
        return self.adapter.status.confirm_seconds if self.adapter.status is not None else CONFIRM_SECONDS

    def check_delivery(self, cls: Classification) -> None:
        if self.delivery is None:
            return
        if self.delivery.get("devin"):
            devindelivery.check(self, cls, self.delivery)
            return
        if self.delivery["failed"]:
            if cls.state == "working":
                self.recover_delivery()
            return
        awaiting = self.awaiting
        if awaiting is None:
            return
        self.read_status_events()
        kind = awaiting.kind
        deadline = awaiting.sent_at + self.confirm_seconds()
        config = self.adapter.status

        def timely_match() -> bool:
            sequence = config.confirm.get(kind) if config is not None else None
            return bool(sequence) and match(sequence or [], (e for e in self.status_events if e.at <= deadline),
                                            awaiting.sent_at)
        by_status = timely_match()
        if by_status or (kind == "prompt" and cls.state == "working") or self.activity_since(awaiting.wall_at):
            self.complete_write("confirmed")  # its closing drain may read the turn's ready event
            if by_status and kind == "prompt":
                # agents T§5.7: the turn began, so the next ready screen ends it even unseen working, unless a ready
                # event already did; this step's screen was captured before the status and ends nothing
                self.screen_stale = True
                if not self.turn_recorded:
                    self.last_cls = "working"
        elif clock.monotonic() >= deadline:
            self.close_status_period("timeout")
            self.awaiting = None
            attempt = self.delivery["attempt"]
            self.log("write_unconfirmed", kind=kind, attempt=attempt, card=(self.task or {}).get("card"))
            if attempt == 1:
                self.save_delivery({"kind": kind, "attempt": 2, "n": self.delivery_failures, "failed": False,
                                    "label_set": False})
            else:
                self.report_delivery_failure(kind)

    def complete_write(self, reason: str) -> None:
        delivery = self.delivery
        sent_wall = delivery.get("sent_at") if delivery and delivery.get("devin") else None
        if sent_wall is None:
            sent_wall = self.awaiting.wall_at if self.awaiting is not None else _wall()
        self.close_status_period(reason)
        self.awaiting = None
        write = self.writes.pop(0) if self.writes else None
        if self.delivery is not None:
            self.delivery = None

            def clear_delivery(state: InstanceState) -> None:
                state.delivery = None
                if self.harness == "devin" and write is not None and write.kind == "prompt" \
                        and not (state.pending_forward or {}).get("uncertain"):
                    self.remember_delivery_cleanup(state)

            self.update(clear_delivery)
        if write is not None and write.kind in ("prompt", "forward"):
            self.note_kankan_message()
        if write is not None and write.kind == "prompt":
            self.log("prompt_delivered", card=(self.task or {}).get("card"))
            self.qa_prompted = True
            if write.question_label_removed and self.task:
                self.mark_task(label_prompted=True)
            if write.pending_forward and write.forwarded and self.task:
                from kankan import forward
                approvalwait.arm(self, write.forwarded, sent_wall)  # before the journal's acknowledgement clears it
                forward.confirm(self, write.forwarded)
            elif write.forwarded and self.task:
                from kankan import forward
                forward._clear_waiting_labels(self)
                try:
                    self.project.trello.comment_once(self.task["card"], messages.FORWARDED, write.forwarded)
                except KankanError as err:
                    self.log("comment_failed", error=err.message)
            if self.harness == "devin":
                self.retry_delivery_cleanup(immediate=True)
            elif self.task and self.delivery_failures > 0:
                self.clear_card_label("error", "delivery")
            if write.suite:
                suitewait.delivered(self, write.suite)
            self.ready_since = None
            if self.state != "suspending":
                self.set_state("working")

    def report_delivery_failure(self, kind: str) -> None:
        task = self.held_task
        self.delivery_failures += 1
        failed: DeliveryState = {"kind": kind, "attempt": 2, "n": self.delivery_failures, "failed": True,
                                 "label_set": False}
        self.save_delivery(failed)
        self.log("delivery_failed", kind=kind, card=task["card"])
        what = messages.DELIVERY_WHAT_PROMPT if kind == "prompt" else \
            messages.DELIVERY_WHAT_NEW.format(command=self.adapter.new_conversation)
        lines = [line.replace("`", "'") for line in clean(self.last_screen).splitlines() if line.strip()]
        text = messages.DELIVERY_FAILED.format(instance=self.instance, what=what, excerpt="\n".join(lines[-15:]),
                                               session=self.session, prompt=activation.task_prompt(task["phase"]))
        try:
            labels.set_label(self.project, task["card"], self.project.cfg.labels["error"], "delivery", self.store,
                             comment=text, op_id=f"delivery-{task['id']}-{self.delivery_failures}",
                             attribution=self.attribution(text, task))
            failed["label_set"] = True
        except KankanError as err:
            self.log("label_failed", error=err.message)
        self.save_delivery(failed)

    def recover_delivery(self) -> None:
        """The agent works after a failed delivery (the user typed the prompt): the task goes on."""
        task = self.held_task
        self.terminal_turn = True
        if self.writes and self.writes[0].pending_forward:
            self.writes.clear()
            self.reset_delivery()
            self.clear_card_label("error", "delivery")
            return
        self.writes.clear()
        self.reset_delivery()
        self.clear_card_label("error", "delivery")
        try:
            self.project.trello.comment_once(task["card"], messages.DELIVERY_RECOVERED,
                                             f"delivery-ok-{task['id']}-{self.delivery_failures}")
        except KankanError as err:
            self.log("comment_failed", error=err.message)
        self.log("delivery_recovered", card=task["card"])
        self.set_state("working")

    def delivery_label_removed(self, card: Any) -> None:
        """`Error` removed by hand after a failed delivery: two more attempts."""
        delivery = self.delivery
        if delivery and delivery["failed"] and delivery["label_set"] \
                and self.project.cfg.labels["error"] not in card.label_ids:
            if delivery.get("devin"):
                if (self.load().screen_blocked or {}).get("blocked") or self.store.cause(
                        card.id, self.project.cfg.labels["error"]) != "delivery":
                    return
                self.save_delivery({**delivery, "attempt": 0, "failed": False, "label_set": False})
            else:
                self.reset_delivery()
            self.log("delivery_retry_requested", card=card.id)

    def clear_card_label(self, key: str, cause: str) -> bool:
        """Remove the label the launcher set for ``cause``; False when the board refused (the label may remain)."""
        if self.task is None:
            return True
        try:
            labels.clear_label(self.project, self.task["card"], self.project.cfg.labels[key], cause, self.store)
        except KankanError as err:
            self.log("label_failed", error=err.message)
            return False
        return True

    def remember_delivery_cleanup(self, state: InstanceState) -> None:
        """A confirmed delivery removes its `Error` (cause ``delivery``): the obligation is journaled first, so that a
        board failure or a restart does not leave the error on a card whose delivery succeeded (devin-delivery T§3)."""
        task = self.task
        if task is None or state.cause(task["card"], self.project.cfg.labels["error"]) != "delivery":
            return
        state.delivery_cleanup = {"card": task["card"], "assignment": task.get("assignment")}

    def newer_delivery_error(self, state: InstanceState) -> bool:
        """A delivery error published after the confirmation (a failed delivery or an uncertain forward's report)."""
        pending = state.pending_forward
        return bool((state.delivery and (state.delivery.get("failed") or state.delivery.get("label_set")))
                    or (pending and pending.get("status") == "sending" and pending.get("recovery_published")))

    def retry_delivery_cleanup(self, *, immediate: bool = False) -> None:
        """Remove the journaled delivery `Error` once the board accepts it, at most every ``wait_poll_seconds`` (or
        ``fast_poll_seconds``, clamped to ``wait_poll_seconds``, while the held card has a fast-poll window); the
        obligation is dropped, never executed, when the task or card changed or a newer delivery error exists."""
        now = clock.monotonic()
        if not immediate and now < min(self.next_cleanup_retry, self.last_cleanup_retry + self.card_poll_interval()):
            return
        self.last_cleanup_retry = now
        self.next_cleanup_retry = now + self.card_poll_interval()
        state = self.load()
        obligation = state.delivery_cleanup
        if obligation is None:
            return
        task = self.task

        def drop() -> None:
            self.update(lambda s: setattr(s, "delivery_cleanup", None) if s.delivery_cleanup == obligation else None)

        if task is None or task["card"] != obligation["card"] \
                or task.get("assignment") != obligation.get("assignment") or self.newer_delivery_error(state):
            drop()
            return
        if self.clear_card_label("error", "delivery"):
            drop()

    # ------------------------------------------------------------------ the card (agents T§5.2 step 9)
    def board_check(self, *, force: bool = False) -> None:
        """Every ``wait_poll_seconds`` (or ``fast_poll_seconds``, clamped to ``wait_poll_seconds``, while the held card
        has a fast-poll window): the card's convergence, `HOLD`, user moves, the `question` label on a held analysis
        card, a removed delivery `Error`, and the title prefix (refreshed when the cache expiry passes). A task whose
        card is lost removes the prefix when no other holder has the card (done-prefix T§2)."""
        now = clock.monotonic()
        if not force and now < min(self.next_board_check, self.last_board_check + self.card_poll_interval()):
            return
        self.last_board_check = now
        self.next_board_check = now + self.card_poll_interval()
        task = self.held_task
        card_id = task["card"]
        value = self.project.refs.read(card_ref(card_id))
        record = None
        from kankan import normalization_reset
        if normalization_reset.gated(self.project.refs, card_id):
            return
        unreadable = False
        if value is not None:
            try:
                record = cards.Record.from_blob(value.meta)
            except KankanError:
                unreadable = True
        if record is None or record.holder != self.instance or record.session != self.held_lease.session:
            if self.take_signal_peek():
                return  # the agent's own release: its signal ends the task
            self.log("task_lost", card=card_id)
            if self.state == "closing":  # a `done` signal already taken (a handoff's): as ``closing()`` ends it
                self.end_task(clear_prefix=True, state="closing")
            else:
                unheld = not unreadable and (record is None or record.holder is None)
                self.end_task(clear_prefix=unheld)
            return
        self.retry_limit_label_cleanup()
        try:
            snapshot = self.project.board.snapshot(LIVE if force else max_age(self.card_poll_interval()))
            check_registry(self.project.cfg, snapshot.desc)
            observed = snapshot.cards.get(card_id)
            if (self.project.cfg.normalization and observed is not None
                    and observed.list_id == self.project.cfg.lists.get("normalization")
                    and record.stage != "normalization" and not record.merge):
                return
            if task.get("after_lock"):
                activation.finish(self.project, self.held_lease, record, task)  # agents T§6.4: failed steps retried
            raw: Dict[str, Any] = {card_id: value}
            events = cards.converge(self.project, self.held_lease.actor(), raw, snapshot,
                                    liveness=instances.liveness_of(self.project), state=self.store)
            if task.get("integration_closeout") and any(event.kind == "done" for event in events):
                from kankan import integrate
                integrate.leave_worktree(self.project, Path(task["worktree"]), record.branch)
                integrate.delete_card_branch(self.project, record.branch, task["integration_branch"])
                self.end_task(clear_prefix=True)
                return
            card = self.project.board.card(card_id, LIVE)
        except KankanError as err:
            if err.status == Status.CONFIG_ERROR:
                raise
            self.log("board_check_failed", error=err.message)
            return
        if any(event.kind == "suspend" for event in events) or card is None or card.closed:
            self.user_action("gone" if card is None or card.closed else "moved")
            return
        if self.project.cfg.labels["hold"] in card.label_ids:
            self.user_action("hold")
            return
        if record.stage == "analysis" and record.kind == "task" \
                and self.project.cfg.labels["question"] in card.label_ids:
            self.user_action("question")
            return
        if record.kind == "question" and self.question_checks(card):
            return
        if self.unsent_pending is not None:  # the user undid the change before the card could be given back
            self.log("give_back_cancelled", card=card_id, reason=self.unsent_pending)
            self.unsent_pending = None
            self.writes = self.unsent_writes or [Write("prompt", activation.task_prompt(task["phase"]), initial=True)]
            self.unsent_writes = []
        pending_state = self.load()
        if pending_state.suspension_logged is not None or pending_state.suspend_requested is not None:
            # agy-quota-resume T§2: a stalled agent did not get the request, which would keep its recovery waiting
            recovering = self.state in ("limited", "logged_out") and auto_resume.holds(self)

            def cancel_suspension(state: InstanceState) -> None:
                state.suspension_logged = None
                state.suspend_requested = None
            self.update(cancel_suspension)
            if recovering and self.recovery.hold and not self.writes:
                self.writes, self.recovery.unsent = self.recovery.unsent, []
            delivery = self.delivery
            if delivery and delivery.get("suspension_withheld") and devindelivery.composer(
                    self, delivery.get("text")) == "draft":
                self.save_delivery({**delivery, "failed": False, "label_set": False, "suspension_withheld": False})
                self.clear_card_label("error", "delivery")
        if self.suspended_writes and not self.writes:  # the user undid the change before the request was sent
            self.writes, self.suspended_writes = self.suspended_writes, []
        self.delivery_label_removed(card)
        suitewait.board_step(self, card)
        from kankan import forward
        forward.acknowledge(self)
        self.refresh_prefix(card)

    # ------------------------------------------------------------------ question cards (workflow T§11)
    def queue_turn(self, token: str) -> None:
        """A question turn's prompt (workflow T§11.3): the task prompt for an agent not yet prompted for this task (a
        restarted one), else the short turn prompt; confirmed as a task prompt, then "forwarded to the agent"."""
        task = self.held_task
        text = messages.QA_TURN_PROMPT if self.qa_prompted else activation.task_prompt(task["phase"])
        self.writes.append(Write("prompt", text, forwarded=f"fwd-{task.get('conversation')}-{token}"))
        self.prompt_sent = False

    def question_checks(self, card: Any) -> bool:
        """At each board check of a held question card: `Question done` ticked ends it; a removed `question` label is
        noted for `task` at once and, as soon as the agent waits for the user (at once, or after the turn it is
        working on), prompts it once with a new turn to hand the card over or confirm by an answer (workflow T§11.3,
        F§7). True when the task ended."""
        from kankan import checklists
        item = checklists.find(card, checklists.USER_COMMANDS, checklists.QUESTION_DONE)
        if item is not None and item.state == "complete":
            return self.question_done(card)
        task = self.held_task
        if self.project.cfg.labels["question"] in card.label_ids:
            return False
        if not task.get("question_label_removed"):
            self.mark_task(question_label_removed=True)
            self.log("question_label_removed", card=card.id)
        if not task.get("label_prompted") and self.state == "waiting_human" and not self.writes:
            self.prompt_label_removed()
        return False

    def mark_task(self, **fields: Any) -> None:
        task = self.held_task
        task.update(fields)
        task_id = task["id"]

        def mark(state: InstanceState) -> None:
            if state.task and state.task.get("id") == task_id:
                state.task.update(fields)
        self.update(mark)

    def prompt_label_removed(self) -> None:
        """The removed-label prompt in a new turn (with the inputs no answer covers, if any), so that the agent's
        `handoff` or confirming `answer` has a turn of its own."""
        from kankan import qa
        task = self.held_task
        try:
            inputs = qa.pending_inputs(self.project, task["card"], str(task.get("conversation") or ""))
            qa.start_turn(self.project, self.held_lease, task, inputs)
        except KankanError as err:
            self.log("qa_turn_failed", status=err.status.value, error=err.message)
            return
        text = messages.QA_LABEL_REMOVED_PROMPT
        if not self.qa_prompted:
            text = f"{activation.task_prompt(task['phase'])} {text}"
        self.writes.append(Write("prompt", text, question_label_removed=True))
        self.prompt_sent = False

    def question_done(self, card: Any) -> bool:
        """`Question done` ticked on the held card (workflow T§11.6): an answer still in its journal is completed
        first, then the card goes to the top of `Done` (kankan's labels cleared, the record deleted after confirmation
        and the conversation directory with it); the instance is released, ``closing`` until ready when its agent
        works. False when it must wait (an answer still being posted, a failed move)."""
        from kankan import qa_answer
        task = self.held_task
        try:
            qa_answer.complete_pending(self.project, str(task.get("conversation") or ""), lease=self.held_lease,
                                       task=task, timeout=0)
        except KankanError as err:
            if isinstance(err, qa_answer.qa.LockBusy):
                return False  # a command is still posting: the next board check
            self.log("qa_pending_failed", status=err.status.value, error=err.message)
            if err.status in (Status.NETWORK_ERROR, Status.TRELLO_ERROR):
                return False  # the journal's remaining parts first: the next board check
        try:
            value = self.project.refs.read(card_ref(task["card"]))
            if value is None:
                return False
            record = cards.Record.from_blob(value.meta)
            cards.transition(self.project, self.held_lease.actor(), card, value,
                             record.evolve(stage="done", **activation.HOLDER_FIELDS), None, "question-done",
                             state=self.store)
        except KankanError as err:
            self.log("question_done_failed", status=err.status.value, error=err.message)
            return False
        self.log("question_done", card=card.id, working=self.state != "waiting_human")
        if self.state == "waiting_human":
            self.end_task(clear_prefix=True)
        else:
            self.closing_since = clock.monotonic()
            self.end_task(clear_prefix=True, state="closing")
        return True

    def question_turn_ended(self) -> None:
        """The agent's turn ended on a question card (workflow T§11.4, §11.5): a journal its command left completed,
        then the commit check."""
        from kankan import qa_answer
        kind = qa_answer.turn_ended(self.project, self.held_lease, self.held_task)
        if kind == "answer" and self.state == "working":
            self.waiting_saw_ready = True
            self.set_state("waiting_human")
        elif kind == "handoff":
            self.closing_since = clock.monotonic()
            self.end_task(clear_prefix=True, state="closing")

    def take_signal_peek(self) -> bool:
        sig = self.load().signal
        return bool(sig and self.task and sig.get("task_id") == self.task["id"])

    def user_action(self, reason: str) -> None:
        """`HOLD`, a move, an archive or the `question` label on the held card (workflow T§19): a task whose prompt
        is not yet sent is given back; a ``waitinguser`` holder on a question card or with a clean worktree is
        released directly; otherwise the suspension request is sent (now or at the next ready screen)."""
        if suitewarden.end_tickets(self.project.paths, self.instance, messages.SUITE_CARD_ACTION, str(self.held_task["id"])):
            suitewait.leave(self)
        devin_delivery = bool(self.delivery and self.delivery.get("devin"))
        if devin_delivery and self.unstarted():
            if self.give_back(reason) or self.exit_now or self.delivery is None:
                return
        if not devin_delivery and self.unstarted():
            if not self.give_back(reason):  # retried at the next board check
                if self.unsent_pending is None:
                    self.unsent_writes = list(self.writes)  # `/clear` too when it was not sent yet
                self.unsent_pending = reason
                self.writes.clear()  # the prompt is not pasted meanwhile
                self.reset_delivery()
            return
        if self.reconcile is not None:  # the agent never got this task: the card is released where it is
            if activation.release_active(self.project, self.held_lease, self.held_task["card"], reason,
                                         detach=False):
                self.log("released_unresumed", reason=reason)
                self.reconcile = None
                self.end_task(clear_prefix=True, worked=False)
            return
        if self.writes and not devin_delivery:  # Devin reconciles a write before suspending
            if self.recovery.hold:
                self.recovery.unsent = list(self.writes)  # sent after all when the change is undone before the reset
            else:  # not the one already pasted, nor a forward, which its journal queues again
                unsent = self.writes[1:] if self.awaiting is not None else self.writes
                self.suspended_writes = [write for write in unsent if not write.pending_forward]
            self.writes.clear()
            self.reset_delivery()
        if not devin_delivery and self.state in ("waiting_human", "waiting_tests") and self.release_waiting(reason):
            return
        task = self.held_task
        marker = {"assignment": task["assignment"], "reason": reason}

        def mark(state: InstanceState) -> bool:
            if not state.suspend_requested and not (state.task or {}).get("suspend_cause"):
                state.suspend_requested = {"task_id": task["id"], "reason": reason}
                if state.suspension_logged != marker:
                    state.suspension_logged = marker
                    return True
            return False
        if self.update(mark):
            self.log("suspend_requested", reason=reason)

    def release_waiting(self, reason: str) -> bool:
        if activation.release_active(self.project, self.held_lease, self.held_task["card"], reason):
            self.log("released_waiting", reason=reason)
            self.end_task(clear_prefix=True)
            return True
        return False

    def give_back(self, reason: str) -> bool:
        """The task's prompt was never sent: the card goes back unstarted (agents T§5.5), its ``claim_order``
        cleared like ``release_unsent`` (workflow T§12.1). False, keeping the task, when the record still names this
        instance but could not be released (a dirty worktree, a lost transaction); a record that names another
        holder ends the task here."""
        task = self.held_task
        retire = bool(self.delivery and self.delivery.get("devin"))
        if retire:
            if not devindelivery.retire_unsent(self, reason):
                return False
            if not self.clear_card_label("error", "delivery"):
                self.exit_now = True  # the retired draft is journaled for the next launcher
                return False
            try:
                if not devindelivery.action_still_applies(self, reason):
                    self.restart_after_draft()
                    return False
            except KankanError as err:
                self.log("board_check_failed", error=err.message)
                self.exit_now = True
                return False
        released = activation.release_active(self.project, self.held_lease, task["card"], reason, unsent=True)
        self.log("released_unsent", card=task["card"], reason=reason, released=released)
        if not released and activation.still_held(self.project, self.held_lease, task["card"]):
            self.log("give_back_failed", card=task["card"], reason=reason)
            if retire:
                self.exit_now = True
            return False
        self.writes.clear()
        self.reset_delivery()
        self.unsent_pending = None
        self.end_task(clear_prefix=released, worked=False)
        if retire and reason != "stop":
            self.restart_fresh()
        return True

    def restart_after_draft(self) -> None:
        self.restart_fresh()
        self.resume_state = "working"
        self.writes = [Write("prompt", activation.task_prompt(self.held_task["phase"]), initial=True)]
        self.prompt_sent = False

    def retire_devin_conversation(self) -> None:
        agent = self.agent
        if agent is None:
            return
        survivors = procutil.terminate_agent_tree(agent.pid, procutil.start_time(agent.pid),
                                                  grace=self.kill_grace(), keep=self.adapter.restart_keep,
                                                  own=self.own_children())
        agent.poll()
        if survivors:
            self.exit_now = True
        else:
            self.restart_fresh()

    def suspend_pending(self) -> Optional[Dict[str, Any]]:
        pending = self.load().suspend_requested
        if pending and self.task and pending.get("task_id") == self.task["id"]:
            return pending
        return None

    def send_suspension(self, cls: Classification) -> bool:
        """The pending suspension request is pasted when the screen allows it: True when sent."""
        pending = self.suspend_pending()
        if pending is None or (self.delivery and self.delivery.get("devin")) or not self.can_write(cls, queue=True):
            return False
        task = self.held_task
        now = clock.monotonic()
        if now < self.next_suspension_retry:
            return False
        try:
            value = self.project.refs.read(card_ref(task["card"]))
            record = cards.Record.from_blob(value.meta) if value is not None else None
            cause = agentcmds.live_suspension(self.project, task["card"], record) if (
                record is not None and record.holder == self.instance and record.session == self.held_lease.session
            ) else None
        except KankanError as err:
            if err.status == Status.CONFIG_ERROR:
                raise
            self.log("board_check_failed", error=err.message)
            self.next_suspension_retry = now + self.setting("wait_poll_seconds")
            return False
        if cause is None:
            self.next_board_check = 0.0
            return False

        def save(state: InstanceState) -> bool:
            # before the paste: an agent that yields at once finds the request on disk (agent-stops T§1.2)
            if (state.task is None or state.task.get("id") != task["id"]
                    or (state.suspend_requested or {}).get("task_id") != task["id"]):
                return False
            state.task["suspend_cause"] = cause
            return True
        if not self.update(save):
            return False
        task["suspend_cause"] = cause
        reason = messages.SUSPEND_REASONS.get(cause, cause)
        self.paste(messages.SUSPEND_REQUEST.format(reason=reason))

        def clear(state: InstanceState) -> None:
            if (state.suspend_requested or {}).get("task_id") == task["id"]:
                state.suspend_requested = None
        self.update(clear)
        self.suspended_writes = []
        self.note_kankan_message()
        self.set_state("suspending")
        return True

    # ------------------------------------------------------------------ title prefixes (agents T§5.3, workflow T§4.6)
    def refresh_prefix(self, card: Any = None) -> None:
        """The held card's prefix follows the derived state; it is written only when the wanted prefix differs from
        the one kankan last wrote, so a prefix the user removed is not put back until the state changes."""
        if self.task is None or self.completion_pending():
            return  # false-usage-limits T§2: the agent released the card, whose prefix end_task clears
        card_id = self.task["card"]
        derived = self.derived()
        warm = derived == "waitinguser" and promptcache.warm(self.project, self.instance, self.adapter)
        want = prefix.wanted(derived, warm)
        if self.load().prefix_written.get(card_id) == want:
            return
        try:
            if fastpoll_titles.mutate_workflow_title(self.project, card_id,
                                                     lambda name: want + prefix.plain_title(name),
                                                     live_check=lambda fresh: not fresh.closed) is None:
                return
        except KankanError as err:
            self.log("prefix_failed", error=err.message)
            return
        self.update(lambda state: state.prefix_written.__setitem__(card_id, want))

    def clear_prefix(self, card_id: str) -> None:
        """Remove the released card's instance-state and waiting prefixes (a ``✅ `` stays, done-prefix T§2,
        waiting-prefix T§5), unless another instance already holds the card or the record cannot be read: a closeout
        late behind a blocked or limit screen leaves the successor's prefix alone, and a prefix left without a live
        holder is the dispatcher's stale-prefix cleanup (false-usage-limits T§2)."""
        holder: Optional[str] = None
        try:
            value = self.project.refs.read(card_ref(card_id))
            holder = cards.Record.from_blob(value.meta).holder if value is not None else None
        except KankanError as err:
            self.log("prefix_holder_unread", card=card_id, error=err.message)
            holder = "?"
        try:
            if holder is not None and holder != self.instance:
                self.log("prefix_left_to_holder", card=card_id, holder=holder)
            else:
                fastpoll_titles.mutate_workflow_title(self.project, card_id, prefix.without_non_normalized_prefixes,
                                                      live_check=lambda fresh: not fresh.closed)
        except KankanError as err:
            self.log("prefix_failed", error=err.message)
        self.update(lambda state: state.prefix_written.pop(card_id, None))

    # ------------------------------------------------------------------ working (agents T§5.3, §5.10, §9)
    def take_signal(self) -> Optional[Dict[str, Any]]:
        def take(state: InstanceState) -> Optional[Dict[str, Any]]:
            sig, state.signal = state.signal, None
            return sig
        sig = self.update(take)
        if sig is None:
            return None
        if not self.task or sig.get("task_id") != self.task["id"]:
            self.log("stale_signal_ignored", signal=sig, task=self.task["id"] if self.task else None)
            return None
        return dict(sig)

    def handle_signal(self, sig: Dict[str, Any]) -> None:
        self.clear_stopped()
        kind = sig.get("kind")
        self.log("signal_received", kind=kind)
        self.harness_passed()
        self.forget_turn()
        if kind in ("done", "released"):
            self.closing_since = clock.monotonic()
            self.set_state("closing")
        elif kind == "waiting":
            self.waiting_saw_ready = False  # the agent usually keeps working a moment after asking
            self.set_state("waiting_human")
            if (sig.get("payload") or {}).get("approval_wait"):
                self.next_comment_poll = 0.0  # approval-wait T§1: a tick or input that came meanwhile, at once
        elif kind == "waitingtests":
            suitewait.enter(self)
        elif kind == "continue":
            current = self.load().task  # `make-task` changed the task (workflow T§11.6)
            if current is not None and self.task is not None and current.get("id") == self.task["id"]:
                self.task = current

    def working(self, cls: Classification) -> None:
        self.track_terminal_input()
        sig = self.take_signal()
        if sig is not None:
            self.handle_signal(sig)
            return
        stalled = overload_resume.active(self)  # its idle screen is no stop, question or end of a turn (auto-resume T§7)
        if stalled:
            self.clear_stopped()
        if self.state == "working" and self.suspend_pending():
            if stalled and self.overload.typing.phase == "paste":
                overload_resume.act(self)
                return
            if not self.send_suspension(cls) and not stalled and not self.harness_step(cls):
                self.check_inactivity(cls)  # a terminal that takes no write does not hide the stop
            return
        if stalled:
            overload_resume.act(self)
            return
        if self.harness_step(cls):
            return
        if suitewait.forgotten(self, cls):
            return
        if approvalwait.step(self, cls):
            return
        self.check_inactivity(cls)

    def track_turn(self, cls: Classification) -> None:
        """The end of the agent's turn (working, then ready) for the estimated cache expiry (agents T§5.7), and on a
        question card for its journal and commit check (workflow T§11.5)."""
        if self.screen_stale:  # a ready event of the confirming poll ended the turn: the question check is due
            if self.turn_recorded and self.task is not None and self.task.get("kind") == "question" \
                    and self.lease is not None:
                self.question_turn_ended()
            return
        if cls.state == "ready" and self.last_cls == "working" and self.task is not None \
                and self.task.get("kind") == "question" and self.lease is not None:
            self.question_turn_ended()
        if cls.state == "ready" and self.last_cls == "working" and not self.turn_recorded:
            if self.adapter.status is None or (not self.status_listening and self.state in TURN_STATES):
                self.record_turn_end(_wall())
        if cls.state in ("ready", "working"):
            self.last_cls = cls.state

    def record_turn_end(self, at: float) -> None:
        """The agent's turn ended at wall time ``at`` (agents T§5.7): persisted, then a waiting card's prefix turns
        warm at once."""
        self.update(lambda state: setattr(state, "turn_ended_at", at))
        if self.derived() == "waitinguser":
            self.refresh_prefix()

    def terminal_activity(self) -> TerminalActivity:
        return self.tmux.terminal_activity(self.session_name())

    def track_terminal_input(self) -> None:
        """Note that the user typed in the terminal since kankan's last message: the turn is the user's. Attaching or
        detaching alone does not count. The prefix key of a detach looks like typing until the client is gone, so a
        key counts once another one follows or the client has stayed attached for a while (agent-stops T§2.3)."""
        ta = self.terminal_activity()
        if not ta.attached or ta.activity is None or ta.attached_at is None or ta.activity <= ta.attached_at:
            self.terminal_input_seen = None
            return
        now = clock.monotonic()
        seen = self.terminal_input_seen
        if seen is not None and seen[0] <= ta.attached_at:
            seen = self.terminal_input_seen = None  # of an earlier client, which detached between two steps
        if self.seen_terminal_activity is None or ta.activity > self.seen_terminal_activity:
            self.seen_terminal_activity = ta.activity
            if ta.activity < math.floor(self.kankan_message_wall):
                return
            if seen is None:
                self.terminal_input_seen = (ta.activity, now)
                return
        elif seen is None or now - seen[1] < TERMINAL_INPUT_CONFIRM_SECONDS:
            return
        self.terminal_turn = True
        self.terminal_input_seen = None

    def user_at_terminal(self) -> bool:
        """The user deals with the agent directly, so no reminder is written: they started the turn, or opened the
        terminal or typed in it since shortly before the stop (agent-stops F§3)."""
        if self.terminal_turn:
            return True
        activity = self.terminal_activity().activity
        return self.stopped_wall is not None and activity is not None \
            and activity >= math.floor(self.stopped_wall - USER_RECENT_SECONDS)

    def clear_stopped(self, *, keep_report: bool = False) -> None:
        """The agent is not stopped any more: a later stop begins anew (agent-stops T§3.4)."""
        self.ready_since = self.stopped_mono = self.stopped_wall = None
        if not keep_report:
            self.pending_inactivity_op = None
        if self.stopped_published:
            self.stopped_published = False
            self.update(lambda state: setattr(state, "stopped", None))

    def note_kankan_message(self) -> None:
        """kankan wrote a message that sets the agent to work: it may be reminded again (agent-stops T§3.3)."""
        self.reminder_attempted = False
        self.reminded_wall = None
        self.terminal_turn = False
        self.kankan_message_wall = _wall()
        self.seen_terminal_activity = self.terminal_activity().activity
        self.terminal_input_seen = None
        self.inactivity_reported = False
        self.clear_stopped()

    def begin_stop(self, now: float) -> None:
        """Keep the time of the first ready screen of a stop."""
        if self.stopped_mono is None:
            self.stopped_mono = self.ready_since if self.ready_since is not None else now
            self.stopped_wall = _wall()

    def publish_stop_if_due(self, now: float) -> None:
        if not self.stopped_published and self.stopped_mono is not None \
                and now - self.stopped_mono >= STOPPED_STATUS_SECONDS:
            self.publish_stopped()

    def publish_stopped(self) -> None:
        """Save the stop, and its reminder if any, for `kankan status`."""
        if self.stopped_wall is None:
            return

        def iso(wall: float) -> str:
            return clock.iso(datetime.fromtimestamp(wall, timezone.utc))
        stopped = {"since": iso(self.stopped_wall),
                   "reminded_at": iso(self.reminded_wall) if self.reminded_wall is not None else None}
        self.update(lambda state: setattr(state, "stopped", stopped))
        self.stopped_published = True

    def _approval_waiting(self, task: Dict[str, Any]) -> bool:
        """A file of the held card waits for the user's approval, by the local record."""
        from kankan import workflow
        value = self.project.refs.read(card_ref(task["card"]))
        record = cards.Record.from_blob(value.meta) if value is not None else None
        return bool(record is not None and record.holder == self.instance
                    and record.assignment == task.get("assignment") and record.stage == task.get("phase")
                    and workflow.approval_waiting(record, record.stage) is not None)

    def send_reminder(self, cls: Classification, now: float) -> str:
        """Write the reminder that fits the stopped agent (agent-stops F§3, T§3.6 step 6), after checking everything
        again: ``sent``, ``abort`` (the next step decides), ``user`` (at the terminal) or ``cant_write`` (including
        a failed paste)."""
        if not self.can_write(cls):
            return "user" if self.user_at_terminal() else "cant_write"
        fresh = self.screen()
        if fresh.state != "ready":
            return "abort"
        if self.user_at_terminal():
            return "user"
        task = self.held_task

        def check(state: InstanceState) -> tuple[bool, Optional[str]]:
            valid = (state.task or {}).get("id") == task["id"] and (state.signal or {}).get("task_id") != task["id"]
            if self.state == "working" and (state.suspend_requested or {}).get("task_id") == task["id"]:
                valid = False
            return valid, agentcmds._delivered_suspend_cause(state, str(task["id"]))
        valid, cause = self.update(check)
        if not valid:
            return "abort"
        if cause is not None:
            kind, text = "suspension", messages.SUSPEND_REQUEST.format(reason=messages.SUSPEND_REASONS.get(cause, cause))
        elif self._approval_waiting(task):
            kind, text = "approval", messages.REMINDER_APPROVAL
        elif fresh.background is not None:
            kind, text = "background", messages.BACKGROUND_REMINDER
        else:
            kind = "stop"
            template = messages.STOP_REMINDER_QUESTION if task.get("kind") == "question" else messages.STOP_REMINDER
            text = template.format(way_out=messages.way_out(str(task.get("phase") or ""),
                                                            str(task.get("kind") or "task")))
        self.reminder_attempted = True  # before the paste: a failing one is not repeated
        self.ready_since = now
        try:
            self.paste(text)
        except (KankanError, OSError) as err:
            self.log("stop_reminder_failed", card=task["card"], task=task["id"], kind=kind, error=str(err))
            return "cant_write"
        self.reminded_wall = _wall()
        self.publish_stopped()
        fields: Dict[str, Any] = {"card": task["card"], "task": task["id"], "kind": kind, "text": text}
        if kind == "background" and fresh.background:
            fields["pattern"] = fresh.background
        self.log("stop_reminder", **fields)
        return "sent"

    def went_on(self, cls: Classification) -> None:
        """The screen is not ready: the stop is over, and an agent at work has its next stop reported again."""
        if cls.state == "working":
            self.inactivity_reported = False
        self.clear_stopped(keep_report=cls.state != "working")

    def check_inactivity(self, cls: Classification) -> None:
        """An agent whose screen stays ready without a signal gets one reminder per message of kankan, is shown as
        stopped by `kankan status`, and after ``idle_ready_minutes`` (×3 when asked to give the card back) gets `Error`
        (cause ``inactivity``), again after each later stop; never on a question card (agent-stops T§3.6)."""
        if not self.task or self.harness_episode is not None or self.unstarted():
            self.clear_stopped()
            return
        if cls.state != "ready":
            self.went_on(cls)
            return
        now = clock.monotonic()
        self.begin_stop(now)
        if self.ready_since is None:
            self.ready_since = now
        if self.inactivity_reported:
            self.publish_stop_if_due(now)
            return
        cause = agentcmds._delivered_suspend_cause(self.load(), str(self.task["id"]))
        idle = self.setting("idle_ready_minutes") * 60
        limit = idle * (3 if self.state == "suspending" or cause is not None else 1)
        # a queued suspension goes before a reminder, also while the board cannot confirm it: the stop is still reported
        queued = self.state == "working" and self.suspend_pending() is not None
        if not self.reminder_attempted and not queued \
                and now - self.ready_since >= min(REMINDER_DELAY_SECONDS, idle) and not self.user_at_terminal():
            if self.send_reminder(cls, now) in ("sent", "abort"):
                return
        self.publish_stop_if_due(now)
        if now - self.ready_since < limit:
            return
        if self.task.get("kind") == "question":
            self.inactivity_reported = True  # the conversation goes on (agents T§5.10)
            return
        if now < self.next_inactivity_retry:
            return
        if self.pending_inactivity_op is None:
            self.inactivity_reports += 1  # also when this report stays uncertain: the next stop gets its own comment
            self.pending_inactivity_op = f"inactive-{self.task['id']}-{self.inactivity_reports}"
        if cls.background:
            comment = messages.NO_SIGNAL_BACKGROUND.format(session=self.session_name(), instance=self.instance)
        elif self.reminded_wall is not None:
            comment = messages.NO_SIGNAL_REMINDED.format(session=self.session_name())
        else:
            comment = messages.NO_SIGNAL.format(session=self.session_name())
        try:
            labels.set_label(self.project, self.task["card"], self.project.cfg.labels["error"], "inactivity",
                             self.store, comment=comment, op_id=self.pending_inactivity_op,
                             attribution=self.attribution(comment))
        except KankanError as err:
            self.log("label_failed", error=err.message)
            self.next_inactivity_retry = now + self.setting("wait_poll_seconds")
            return
        self.inactivity_reported = True
        self.pending_inactivity_op = None

    def session_name(self) -> str:
        """The instance's tmux session, as `tmux attach -t` takes it."""
        return self.session or tmux_names.session_name(self.project.settings, self.project.paths.project, self.instance)

    def harness_step(self, cls: Classification) -> bool:
        """A harness prompt opens an episode (no write while it shows); a ready screen held for
        ``harness_ready_seconds`` without a signal afterwards is a question (agents T§9). True while it shows."""
        now = clock.monotonic()
        if cls.state == "harness_prompt":
            self.clear_stopped()  # it waits for an answer
            op, excerpt = harness_excerpt(self.adapter, self.last_screen)
            if self.harness_episode is None or self.harness_episode.get("excerpt") != excerpt:
                self.harness_episode = {"op": op, "excerpt": excerpt, "seen_at": _wall(), "ready_since": None}
                self.log("harness_prompt", card=self.task["card"] if self.task else None, op=op)
            self.harness_episode["ready_since"] = None
            return True
        if self.harness_episode is None or not self.task:
            return False
        if cls.state != "ready":
            self.harness_episode["ready_since"] = None
            return False
        self.harness_episode["ready_since"] = self.harness_episode["ready_since"] or now
        if now - self.harness_episode["ready_since"] >= self.setting("harness_ready_seconds"):
            episode, self.harness_episode = self.harness_episode, None
            try:
                self.harness_question(episode)
            except KankanError as err:
                self.log("harness_question_failed", error=err.message)
            return True
        return False

    def harness_passed(self) -> None:
        if self.harness_episode is not None:
            self.log("harness_prompt_passed", op=self.harness_episode.get("op"))
            self.harness_episode = None

    def harness_question(self, episode: Dict[str, Any]) -> None:
        """The effects of ``ask``: `Answer needed` (cause ``ask``; none on a question card, which answers through its
        comments), the comment with the cache note, ``waitinguser`` with the comment cursor at the comment."""
        task = self.held_task
        card_id = task["card"]
        excerpt = (episode.get("excerpt") or "").replace("`", "'")[-1500:]
        text = messages.HARNESS_QUESTION.format(instance=self.instance, excerpt=excerpt, session=self.session_name(),
                                                cli=messages.HARNESS_CLI.get(self.harness, self.harness))
        text += "\n" + promptcache.note_text(self.project, self.instance, self.adapter, mid_turn=False)
        op_id = f"harness-{task['id']}-{int(episode['seen_at'])}"
        if task.get("kind") != "question":
            labels.set_label(self.project, card_id, self.project.cfg.labels["answer_needed"], "ask", self.store)
        from kankan import notify
        mention = notify.mention(self.project, card_id)
        comment = self.project.trello.comment_once(card_id, f"{text} {mention}".rstrip(), op_id)
        self.update(lambda state: state.comment_cursor.__setitem__(card_id, comment.date or comment.id))
        self.log("harness_question", card=card_id, op=episode.get("op"))
        self.waiting_saw_ready = True
        self.set_state("waiting_human")

    # ------------------------------------------------------------------ usage limits (agents T§5.8)
    def recover_cardless_limit(self) -> None:
        """False-usage-limits T§2: without a card, a limit episode that does not await retirement is stale, and a
        ``limited`` instance returns to ``idle`` whatever the screen shows. No pane input and no card effect; stale
        offers of ended assignments are the dispatcher reconciliation's."""
        current = self.load().limit_episode
        if isinstance(current, dict) and current.get("retire") is not None:
            return  # limit-reassign T§4: the former conversation stays limited until it resumes and is retired
        if self.state != "limited" and current is None:
            return
        self.prev_state = None
        self.resume_label = self.resume_window = None
        self.limit_stop_since, self.limit_stop_reported = None, False
        if self.state == "limited":
            self.log("limit_cardless_recovered", episode=(current or {}).get("id"))
            self.set_state("idle", also=lambda state: setattr(state, "limit_episode", None))
        else:
            self.log("limit_episode_dropped", episode=current.get("id") if isinstance(current, dict) else None)
            self.update(lambda state: setattr(state, "limit_episode", None))

    def completion_pending(self) -> bool:
        """The held task's `done` (also a question's handoff) or `released` signal is waiting for the working path,
        which ends the task: a limit read on that poll belongs to the closing output, a limit already open ends, also
        when the signal came after the poll that opened it, and queued writes wait (false-usage-limits T§2)."""
        if self.task is None:
            return False
        sig = self.load().signal
        return bool(sig and sig.get("task_id") == self.task["id"] and sig.get("kind") in ("done", "released"))

    def track_limit(self, cls: Classification) -> None:
        completing = cls.state == "limit" and self.completion_pending()
        if cls.state == "limit" and not completing:
            if self.state == "closing" or (self.state == "idle" and self.task is None):
                return  # false-usage-limits T§2: a finished task's output or an old conversation opens no limit
            if self.state != "limited":
                if resume_input.layout(self.harness) is not None and self.delivery is not None \
                        and not self.delivery["failed"] and not self.delivery.get("devin") \
                        and self.writes and self.writes[0].kind == "prompt":
                    self.complete_write("confirmed")  # the limit answered the prompt: it is not sent again
                self.prev_state = self.state
                self.set_state("limited")
                auto_resume.entered(self)
            self.refresh_resume_label(cls)
            limit_reassign.observe_limit(self, cls)
        elif (completing or cls.state in ("working", "ready")) and self.state == "limited":
            # adapters.classify ends a stale limit: a prompt line and the ready screen, or working, below it; the held
            # task's completion signal ends it too, so the working path consumes the signal (false-usage-limits T§2)
            if completing or not auto_resume.holds(self):
                self.end_limit()

    def end_completed_limit(self) -> None:
        """False-usage-limits T§2: the held task's completion signal ends an open limit also while a dialog or a
        blocked screen returns before limit tracking, so the harness is not held back while the signal waits for
        the working path."""
        if self.task is not None and self.state == "limited" and self.completion_pending():
            self.end_limit()

    def end_limit(self) -> None:
        """Leave ``limited`` for the state before it, clearing every owned ``Resume`` label; an accepted reassignment
        keeps the instance limited until its conversation is retired (limit-reassign T§4)."""
        self.limit_stop_since, self.limit_stop_reported = None, False
        if limit_reassign.observe_resume(self):  # limit-reassign T§4: the card was given away, a fresh agent starts
            return
        suspended = self.recovery.suspended
        auto_resume.clear(self)
        self.leave_limit(suspended)

    def leave_limit(self, suspended: bool = False) -> None:
        """The state before the limit, without its labels; ``suspending`` when the recovery asked the agent to give the
        card back (auto-resume T§6)."""
        waited = self.prev_state == "waiting_human"
        if resume_input.layout(self.harness) is not None and waited and self.last_cls == "working":
            self.waiting_saw_ready = False  # the recovered turn goes on: its end is not the user's answer
        if suspended and self.task is not None:
            self.update(lambda state: setattr(state, "suspend_requested", None))
            self.suspended_writes = []
            self.set_state("suspending")
            if waited:
                from kankan import forward
                forward._clear_waiting_labels(self)
        else:
            self.set_state(self.prev_state or "working")
        if self.task:
            self.clear_limit_labels(self.task["card"])
        self.resume_label = self.resume_window = None

    def owned_limit_labels(self, card_id: str) -> Set[str]:
        """Own current-assignment limit labels and legacy unassigned causes on the held card, never other
        assignments."""
        causes = self.load().label_causes.get(card_id, {})
        assignment = str(self.task.get("assignment") or "") if self.task is not None else ""
        return {label_id for label_id, entry in causes.items()
                if entry.get("cause") == "limit" and (entry.get("assignment") == assignment or
                    ("assignment" not in entry and self.task is not None and self.task.get("card") == card_id))}

    def clear_limit_labels(self, card_id: str, keep: Optional[str] = None) -> bool:
        """Remove or forget this assignment's owned ``limit`` labels other than ``keep``; False when one may remain.

        Ownership is rechecked against the current record before each retry. An already absent label is forgotten
        after a live read proves its absence; a label the launcher does not own is never touched."""
        task = self.task
        if task is None or task["card"] != card_id or limit_reassign.pending(self) is not None:
            return True
        def assignment_current() -> bool:
            value = self.project.refs.read(card_ref(card_id))
            record = None
            if value is not None:
                try:
                    record = cards.Record.from_blob(value.meta)
                except KankanError:
                    record = None
            if record is None:
                return False
            if record.holder is None and record.assignment is None and record.session is None:
                return True
            return record.holder == self.instance and record.session == self.held_lease.session \
                and record.assignment == task.get("assignment")
        if not assignment_current():
            return False
        owned = self.owned_limit_labels(card_id)
        if keep is not None:
            owned.discard(keep)
        complete = True
        for label_id in sorted(owned):
            try:
                card = self.project.board.card(card_id, LIVE)
                if card is None or label_id not in card.label_ids:
                    self.store.forget_cause(card_id, label_id)
                    continue
                if not assignment_current():
                    return False
                if not labels.clear_label(self.project, card_id, label_id, "limit", self.store):
                    complete = False
            except KankanError as err:
                self.log("label_failed", error=err.message)
                complete = False
        return complete

    def retry_limit_label_cleanup(self) -> None:
        """After ``end_limit`` and during logout, retry removals of owned limit labels on the held-card schedule."""
        if self.task is None or self.state == "limited":
            return
        card = self.task["card"]
        if not self.owned_limit_labels(card):
            self.resume_label = self.resume_window = None
            return
        if self.clear_limit_labels(card):
            self.resume_label = self.resume_window = None

    def refresh_resume_label(self, cls: Classification) -> None:
        """Track the blocking limit's estimate on the card, independently of the reassignment offer."""
        if self.task is None:
            return
        estimated = auto_resume.estimate(self, cls)
        if estimated is None:
            return
        pinned, cls = estimated is not cls, estimated
        task = self.task
        card = task["card"]
        try:
            if cls.resume_at is None or cls.resume_window is None:
                if self.clear_limit_labels(card):
                    self.resume_label = self.resume_window = None
                return
            if self.resume_window is not None:
                if cls.resume_window == self.resume_window:
                    return
                now = clock.now()
                if not pinned and parse_resume(cls.resume_window, now) == parse_resume(self.resume_window, now):
                    return
            new_label = labels.resume_label(self.project, cls.resume_at)
            live = self.project.board.card(card, LIVE)
            present = set(live.label_ids) if live is not None else set()
            owned = self.owned_limit_labels(card)
            if new_label in owned and new_label not in present:
                self.store.forget_cause(card, new_label)
                owned.discard(new_label)
            self.resume_label = self.resume_window = None
            if not self.clear_limit_labels(card, keep=new_label):
                return
            if new_label in present:
                cause = self.load().label_causes.get(card, {}).get(new_label, {})
                if new_label in owned and "assignment" not in cause:
                    self.store.record_cause(card, new_label, "limit", {"assignment": str(task.get("assignment") or "")})
                self.resume_label = new_label if new_label in owned else None
                self.resume_window = cls.resume_window
                return
            details = {"assignment": str(task.get("assignment") or "")}
            self.store.record_cause(card, new_label, "limit", details)
            labels.set_label(self.project, card, new_label, "limit", self.store, details=details)
            self.resume_label = new_label
            self.resume_window = cls.resume_window
        except KankanError as err:
            self.log("label_failed", error=err.message)

    def report_limit_stop(self, stopping: bool) -> None:
        """A stop request pending ``LIMIT_STOP_REPORT_SECONDS`` in ``limited`` with a card: one comment
        (``stoplimit-<task>``) with the command that stops the instance now."""
        if not stopping or not self.task:
            self.limit_stop_since, self.limit_stop_reported = None, False
            return
        now = clock.monotonic()
        self.limit_stop_since = self.limit_stop_since if self.limit_stop_since is not None else now
        if self.limit_stop_reported or now - self.limit_stop_since < LIMIT_STOP_REPORT_SECONDS:
            return
        text = messages.LIMIT_STOP_PENDING.format(instance=self.instance,
                                                  minutes=int((now - self.limit_stop_since) // 60))
        try:
            self.project.trello.comment_once(self.task["card"], text, f"stoplimit-{self.task['id']}")
        except KankanError as err:
            self.log("limit_stop_report_failed", error=err.message)
            return
        self.limit_stop_reported = True
        self.log("limit_stop_pending", card=self.task["card"])

    # ------------------------------------------------------------------ the end of a task
    def closing(self, cls: Classification) -> None:
        if self.task is not None:
            self.end_task(clear_prefix=True, state="closing")
        if cls.state in ("ready", "unknown", "limit") or clock.monotonic() - self.closing_since > CLOSING_SECONDS:
            self.set_state("idle")

    def end_task(self, *, clear_prefix: bool, state: str = "idle", worked: bool = True) -> None:
        """The task is over (done, released, lost): the prefix removed when this launcher released the card, or lost it
        and no other holder has it (done-prefix T§2), the team-review worktree removed (skills T§9.1), the state
        cleared; the next task opens a new conversation. ``worked``: False when the agent never got the task."""
        task = self.task
        if task is None:
            return
        self.note_kankan_message()
        self.inactivity_reports = 0
        if clear_prefix:
            self.clear_prefix(task["card"])
        self.forget_turn()
        paths = self.project.paths
        costs.guard(paths, "end", task["card"], costs.end, paths, task, self.instance, self.harness, worked=worked)
        self.remove_teamreview(str(task["id"]))
        self.writes.clear()
        self.suspended_writes = []
        self.reset_delivery()
        self.harness_episode = None
        self.task = None
        self.qa_resume_record = None

        def clear(s: InstanceState) -> None:
            s.task = None
            s.pending_forward = None
            s.suspend_requested = None
            s.suspension_logged = None
            s.signal = None
            s.harness_prompt = None
            s.limit_recovery = None
        self.update(clear)
        auto_resume.clear(self)
        overload_resume.new_process(self)
        # strong-weak T§6.4: after the task is cleared from the state, so a `partner start` waiting for the partner
        # lock finds no task, and every attempt it could have started is ended here
        partners.remove_task(self.project.paths, self.instance, str(task["id"]))
        suitewarden.end_tickets(self.project.paths, self.instance, messages.SUITE_TASK_ENDED, str(task["id"]))
        self.log("task_ended", card=task["card"], task=task["id"])
        self.set_state(state)

    def drop_reassigned_task(self) -> None:
        """Limit-reassign T§4: the card was released to another agent while this one is stalled. The task, its
        buffered writes, signals and verifications go; the instance stays ``limited`` without a card, and its title
        prefix and labels are the board cleanup's (``limit_reassign.finish_release``)."""
        task = self.task
        self.note_kankan_message()
        self.inactivity_reports = 0
        self.forget_turn()
        self.writes.clear()
        self.reset_delivery()
        self.harness_episode = None
        self.task = None
        self.qa_resume_record = None
        self.unsent_pending, self.unsent_writes, self.suspended_writes = None, [], []
        self.reconcile = None
        self.resume_label = self.resume_window = None
        self.prev_state = None

        def clear(s: InstanceState) -> None:
            s.task = None
            s.pending_forward = None
            s.suspend_requested = None
            s.suspension_logged = None
            s.signal = None
            s.harness_prompt = None
            s.question_checkout = False
            s.limit_recovery = s.overload = None
            s.verifications = {}
            if task is not None:
                s.prefix_written.pop(task["card"], None)
        self.update(clear)
        auto_resume.clear(self)
        overload_resume.new_process(self)
        if task is not None:
            paths = self.project.paths  # card-cost F§2.2: what the stalled agent does afterwards is not the card's
            costs.guard(paths, "end", task["card"], costs.end, paths, task, self.instance, self.harness, tail=0)
            self.log("task_ended", card=task["card"], task=task["id"], reason="reassigned")

    def kill_grace(self) -> float:
        return float(instances.KILL_GRACE)

    def restart_fresh(self) -> None:
        """Limit-reassign T§4: after the retired conversation ended, a fresh agent without a card (its fallback
        credential rewritten with the current session), going through the usual ready/idle start; without an agent
        process (tests) the instance becomes idle at once."""
        self.forget_turn()
        self.reset_delivery()
        self.writes.clear()
        self.ready_since = None
        self.prev_state = None
        if self.agent is None:
            self.set_state("idle")
            return
        worktree = self.project.paths.worktree_root / self.instance
        instances.write_agent_file(self.project, self.instance, self.held_lease.session, worktree)
        self.set_state("starting")
        self.spawn_agent()

    def remove_teamreview(self, task_id: Optional[str] = None) -> None:
        """``task_id``: the ended task, whose teammates are withdrawn and ended before the snapshot goes."""
        path = self.project.paths.worktree_root / (teamreview.PREFIX + self.instance)
        lease = self.lease
        if lease is None or not path.exists():
            return
        with teamreview.snapshot_lock(self.project.paths, self.instance):
            with project_lock(self.project.paths):
                try:
                    instances.verify_owner(self.project, self.instance, lease.session)
                except KankanError as err:
                    if err.status is Status.NOT_OWNER:
                        return
                    raise
            if task_id is not None:
                paths = self.project.paths
                try:
                    reviewloop.withdraw(paths, self.instance, partners.task_dir(paths, self.instance, task_id))
                except (KankanError, OSError) as err:  # the next replacement, task end or repair removes it
                    self.log("teamreview_removal_deferred", path=str(path), error=getattr(err, "message", None) or str(err))
                    return
            if teamreview.remove_snapshot(self.project, self.instance):
                self.log("teamreview_removed", path=str(path))


def main(instance: str, cwd: Optional[str] = None) -> int:
    """``kankan launcher --instance <instance>``: a configuration error stops it with ``FATAL_EXIT`` and alert A1
    (A4 for a binding taken over); another failure posts A2 and lets the supervisor restart it."""
    for sig in (signal.SIGINT, signal.SIGTSTP, signal.SIGQUIT):
        signal.signal(sig, signal.SIG_IGN)
    try:
        project = Project.open(cwd or os.getcwd())
    except KankanError as err:
        print(f"kankan launcher: {err.status.value}: {err.message}", flush=True)
        return FATAL_EXIT if err.status in (Status.CONFIG_ERROR, Status.USAGE_ERROR) else 2
    launcher: Optional[Launcher] = None
    try:
        from kankan.config import check_registry
        check_registry(project.cfg, project.board.snapshot(LIVE).desc)  # the binding and the board version (OT§3)
        launcher = Launcher(project, Tmux(), instance)
        code = launcher.run()
    except KankanError as err:
        project.log("launcher_error", instance=instance, status=err.status.value, error=err.message)
        print(f"kankan launcher: {err.status.value}: {err.message}", flush=True)
        if err.status in (Status.CONFIG_ERROR, Status.USAGE_ERROR):
            kind = "registry_lost" if "board_registry" in (err.data or {}) else "launcher_stopped"
            alerts.post(project, kind, err.message, instance=instance)
            return FATAL_EXIT
        if err.status != Status.NETWORK_ERROR:
            alerts.post(project, "launcher_failed", err.message, instance=instance)
        return START_FAILED_EXIT if isinstance(err, AgentStartError) else 2
    except Exception as err:
        alerts.post(project, "launcher_failed", alerts.problem_of(err), instance=instance)
        raise
    return code


__all__ = ["FATAL_EXIT", "Launcher", "main", "Path"]
