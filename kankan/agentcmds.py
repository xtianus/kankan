"""The agent commands (skills technical §5-§8; workflow technical §7-§9, §13.1).

Every command identifies its instance and session (``KANKAN_INSTANCE``/``KANKAN_SESSION`` or ``kankan-agent.json``),
checks its code identity against the launcher's first (``config_error`` and alert A5, agents T§11), then the instance
ref's session, then the task: the instance state's task and the card record's ``holder``, ``assignment`` and
``session`` must agree. The command binds to that task (``AgentContext``): every later check, under the project lock,
requires the same assignment, so a command of an earlier task finishing after the next one began changes nothing
(``not_owner``). A command outside its phases or kinds (``COMMANDS``) is a ``usage_error`` that changes nothing.

A command called through another copy of kankan than the launcher's is first handed to the launcher's kankan
(``run_as_launcher``, kankan-path T§2), so the code check only finds real upgrades.

Every command that changes Trello or a record does so under the project lock from a live read of the card, which must
still be in its list (``ineligible``) and without `HOLD` (``on_hold``); ``yield`` and ``note`` are exempt, and ``yield``
accepts only a suspended card (agent-stops T§1). A user's action during a
step wins: nothing is moved back or commented twice.

A releasing command (``done``, ``changes``, ``block``, ``question``, ``yield``) records its intent in the task before
its record transaction (``command``: the command's key and the record it started from). Repeated after an ambiguous
failure, when the record no longer names the instance, it starts again from that record, so ``cards.transition``
recognizes its own change (workflow T§3.3) and completes it with the op-id stored there: no second comment, move or
upload."""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence

from kankan import fastpoll_titles
from kankan import build, gitutil
from kankan import turbo
from kankan.boardreader import LIVE, max_age
from kankan.config import project_lock, read_json
from kankan.errors import KankanError, Status
from kankan.refstore import RefValue, Update, card_ref
from kankan.trello import MARKER_PREFIX, Attachment, Card, Comment
from kankan import (activation, analysis, attachments, boardsettings, cards, cardsections, cardsections_feedback,
                       checklists, instances, instancestate, labels, messages, notify, overlap,
                       promptcache, unheld, workflow, worktrees)
from kankan.cards import Record
from kankan.config import LIST_NAMES
from kankan.instances import Lease
from kankan.instancestate import InstanceState
from kankan.model_catalog import parse_type
from kankan.project import Project

# ---------------------------------------------------------------------- the table of skills technical §5.2

PHASES = ("analysis", "impl", "review", "integration")
KINDS = ("task", "question", "merge_request")
TASK_KINDS = ("task", "merge_request")


@dataclass(frozen=True)
class Command:
    """An agent command (or one form of ``done``) and the phases and card kinds it is for."""
    name: str
    phases: tuple[str, ...]
    kinds: tuple[str, ...]
    also: tuple[tuple[str, str], ...] = ()  # (phase, kind) pairs allowed beyond phases x kinds

    def allows(self, phase: str, kind: str) -> bool:
        return (phase in self.phases and kind in self.kinds) or (phase, kind) in self.also


PARTNER_PHASES = ("impl", "review", "integration")  # partner-tests T§3: the phases whose agents may use partners

# The agent commands (the question cards' ``answer``, ``handoff`` and ``make-task`` through ``qa_answer``, workflow
# T§11; ``block`` in ``blocks``; the integration commands and ``done`` in integration in ``integrate``, T§10).
COMMANDS: tuple[Command, ...] = (
    Command("task", PHASES, KINDS),
    Command("note", PHASES, KINDS),
    Command("ask", ("analysis", "impl", "review"), TASK_KINDS),
    Command("fail", PHASES, KINDS),
    Command("block", ("impl", "review", "integration"), TASK_KINDS),
    Command("yield", PHASES, KINDS),
    Command("question", ("analysis",), ("task",)),
    Command("done --spec", ("analysis",), ("task",)),
    Command("done --technical", ("analysis",), ("task",)),
    Command("done --plan", ("analysis", "impl"), ("task",)),
    Command("done --technical --plan", ("analysis",), ("task",)),
    Command("done", ("analysis", "impl", "review", "integration"), TASK_KINDS),
    Command("done --skip-review", ("impl",), ("merge_request",)),
    Command("changes", ("review",), TASK_KINDS),
    Command("answer", ("impl",), ("question",)),
    Command("handoff", ("impl",), ("question",)),
    Command("make-task", ("impl",), ("question",)),
    Command("teamreview", ("analysis", "impl"), TASK_KINDS),
    Command("sync", ("integration",), TASK_KINDS, also=(("impl", "merge_request"),)),
    Command("verify", ("integration",), TASK_KINDS),
    Command("integrate", ("integration",), TASK_KINDS),
    Command("tests-failed", ("integration",), TASK_KINDS),
    Command("partner", PARTNER_PHASES, TASK_KINDS),  # strong-weak T§5, partner-tests T§4
    Command("wait", ("analysis", "impl"), ("task",)),  # approval-wait T§1
    Command("suite", PARTNER_PHASES, TASK_KINDS),  # suite warden T§6
)
# strong-weak T§5, partner-tests T§4: the commands that give the card back, end the lead's turn or change the tested
# tip, refused while a partner runs
PARTNER_RELEASING = frozenset({"done", "block", "handoff", "make-task", "ask", "fail", "teamreview",
                               "wait", "changes", "tests-failed", "verify", "integrate", "sync"})
# suite warden T§6: with a full test run open, the first refuse and the second end the run and go on
# ``yield`` is in neither set: ``yield_`` checks partners and ends the run itself, only once the card is known to be
# suspended, so that a refused yield changes nothing (agent-stops T§1.2)
SUITE_REFUSED = frozenset({"done", "changes", "sync", "integrate", "tests-failed", "ask", "wait"})
SUITE_ENDING = frozenset({"block", "fail"})
BY_NAME: dict[str, Command] = {command.name: command for command in COMMANDS}
NAMES = frozenset(command.name.split()[0] for command in COMMANDS)  # the words the command line registers

NOTE_LIMIT = 16000
REPORT_LIMIT = 1024 * 1024
REVIEW_CYCLE_LIMIT = 4
HOLDER_FIELDS: dict[str, Any] = dict(activation.HOLDER_FIELDS)
_REVIEW_HEADER = re.compile(r"^# Review (\d+) by (\S+) \(")


def require(name: str, phase: str, kind: str) -> Command:
    """The command ``name`` when it is for ``phase`` and ``kind``; ``usage_error`` otherwise (skills T§5.1)."""
    command = BY_NAME.get(name)
    if command is None:
        raise KankanError(Status.USAGE_ERROR, messages.AGENT_DONE_FORMS)
    if not command.allows(phase, kind):
        pairs = [*((p, k) for p in command.phases for k in command.kinds), *command.also]
        allowed = ", ".join(messages.AGENT_USAGE_WHAT.format(kind=k.replace("_", "-"), phase=messages.PHASE_NAMES[p])
                            for p, k in pairs)
        what = messages.AGENT_USAGE_WHAT.format(kind=kind.replace("_", "-"), phase=messages.PHASE_NAMES.get(phase, phase))
        raise KankanError(Status.USAGE_ERROR, messages.AGENT_USAGE.format(command=name, what=what, allowed=allowed))
    return command


# ---------------------------------------------------------------------- the code identity (agents technical §11)

def _launcher_identity(instance: str, project_dir: str, cwd: str) -> Optional[dict[str, Any]]:
    """The code identity the instance's launcher recorded in its process record, or in the worktree's
    ``kankan-agent.json``; None when neither can be read."""
    from kankan.config import Paths
    try:
        paths = Paths.discover(project_dir or cwd, raw={})
    except KankanError:
        paths = None
    if paths is not None:
        proc = read_json(instances.proc_path(paths, instance), None)
        if isinstance(proc, dict) and isinstance(proc.get("identity"), dict) and proc["identity"].get("code"):
            return dict(proc["identity"])
    data = instances.read_agent_file(cwd)
    if isinstance(data, dict) and data.get("code") and data.get("instance") == instance:
        return {key: data.get(key) for key in ("code", "version", "package", "python")}
    return None


def _side(info: Mapping[str, Any], other: Mapping[str, Any]) -> str:
    text = messages.AGENT_CODE_SIDE.format(version=info.get("version") or "?", package=info.get("package") or "?")
    return f"{text} (code {info.get('code')})" if info.get("version") == other.get("version") else text


def check_code(instance: str, project_dir: str = "", cwd: Optional[str] = None, unavailable: bool = False) -> None:
    """Refuse (``config_error``) when this command runs other kankan code than the instance's launcher; the refusal
    posts alert A5 and reports the mismatch on the held card (``codecheck.report``), both best effort. With
    ``unavailable`` (the launcher's kankan is another copy and cannot be started) equal code does not excuse it."""
    cwd = cwd or os.getcwd()
    theirs = _launcher_identity(instance, project_dir, cwd)
    mine = build.identity()
    if theirs is None or (not unavailable and theirs.get("code") == mine["code"]):
        return
    problem = messages.AGENT_CODE_MISMATCH.format(instance=instance, launcher=_side(theirs, mine),
                                                  command=_side(mine, theirs))
    try:
        project = Project.open(project_dir or cwd)
    except Exception:  # noqa: BLE001 - a project that cannot be opened skips the reports; the refusal stays the same
        project = None
    if project is not None:
        from kankan import alerts, codecheck
        alerts.post(project, "code_mismatch", problem, instance=instance)
        try:
            codecheck.report(project, instance, theirs, mine)
        except Exception as err:  # noqa: BLE001 - a failed report must never hide the refusal
            project.log("code_mismatch_report_failed", instance=instance, error=repr(err)[:300])
    raise KankanError(Status.CONFIG_ERROR, problem, {"launcher": theirs, "command": mine})


OWN_CODE = "KANKAN_OWN_CODE"  # kankan-path T§3: non-empty runs the copy that was called
REDIRECTED = "redirected:"  # its value after a hand-over, followed by the package directory of the called copy


def run_as_launcher(command: str, argv: Sequence[str]) -> bool:
    """Replace this process with the launcher's kankan running ``argv`` when an agent called another copy
    (kankan-path T§2). Returns when the command is to run in this copy. True when the launcher's kankan is another
    copy and cannot be started, which ``check_code`` then refuses; False outside an agent, in the launcher's own
    package, when asked with ``KANKAN_OWN_CODE``, without a recorded identity or package, and after a hand-over
    (recorded in the audit log)."""
    own = os.environ.get(OWN_CODE, "")
    handed_over = own.startswith(REDIRECTED)
    if handed_over:
        del os.environ[OWN_CODE]  # the processes this command starts are unaffected
    elif own:
        return False
    try:
        instance, _, project_dir = instances.AgentEnv.from_environ()
    except KankanError:
        return False
    if handed_over:
        _log_redirected(instance, project_dir, command, own[len(REDIRECTED):])
        return False
    theirs = _launcher_identity(instance, project_dir, os.getcwd()) or {}
    package, python = theirs.get("package"), theirs.get("python")
    if not package or package == str(build.PACKAGE):
        return False
    if not python or not (Path(package) / "__init__.py").is_file():
        return True
    try:
        os.execve(python, build.command(*argv, python=python),
                  {**os.environ, OWN_CODE: f"{REDIRECTED}{build.PACKAGE}"})
    except OSError:  # an interpreter that is absent or not executable
        return True
    return False  # not reached: the process was replaced


def _log_redirected(instance: str, project_dir: str, command: str, called: str) -> None:
    from kankan import auditlog
    from kankan.config import Paths
    try:
        auditlog.append(Paths.discover(project_dir or os.getcwd(), raw={}), "command_redirected", instance=instance,
                        command=command, package=str(build.PACKAGE), called=called)
    except Exception:  # noqa: BLE001 - a record that cannot be written never stops the command
        pass


def check_code_first(unavailable: bool = False) -> None:
    """The code check of an agent command, run by the command line before anything else (skills T§5.1). A command
    run outside any agent (no instance) is left to the command itself, which answers ``usage_error``."""
    try:
        instance, _, project_dir = instances.AgentEnv.from_environ()
    except KankanError:
        return
    check_code(instance, project_dir, unavailable=unavailable)


# ---------------------------------------------------------------------- the context and the binding

@dataclass
class AgentContext:
    """The command's binding: its instance and session, the task current when it started and the card record that
    names it (or, for a command repeated after an ambiguous failure, the record its first run started from)."""
    project: Project
    instance: str
    session: str
    lease: Lease
    task: dict[str, Any]
    value: RefValue
    record: Record
    rerun: bool = False  # the record is the one the command's first run started from (``task["command"]``)

    @property
    def worktree(self) -> Path:
        return self.project.paths.worktree_root / self.instance

    @property
    def phase(self) -> str:
        return str(self.task["phase"])

    @property
    def kind(self) -> str:
        return self.record.kind

    @property
    def card_id(self) -> str:
        return str(self.task["card"])

    @property
    def short(self) -> str:
        return self.record.short or str(self.task.get("short") or self.card_id)

    def state(self) -> InstanceState:
        return instancestate.load_state(self.project.paths, self.instance)

    def log(self, event: str, **fields: Any) -> None:
        self.project.log(event, instance=self.instance, card=self.card_id, task=self.task["id"], **fields)


def _not_owner(task: Mapping[str, Any]) -> KankanError:
    return KankanError(Status.NOT_OWNER, messages.AGENT_NOT_OWNER.format(task=task.get("id")))


def _bound(record: Optional[Record], instance: str, session: str, task: Mapping[str, Any]) -> bool:
    # limit-reassign T§5: an accepted reassignment fences the old agent's commands at once
    return record is not None and record.holder == instance and record.session == session \
        and record.assignment == task.get("assignment") and record.held == "active" and not cards.reassigning(record)


def _read_record(project: Project, card_id: str) -> tuple[Optional[RefValue], Optional[Record]]:
    value = project.refs.read(card_ref(card_id))
    if value is None:
        return None, None
    return value, Record.from_blob(value.meta)


def command_key(name: str, *args: Any) -> str:
    """What makes a command run the same command: its name and arguments (a repeat after an ambiguous failure)."""
    return name + ":" + hashlib.sha1(repr(args).encode()).hexdigest()[:16]


def context(name: str, *, project: Optional[Project] = None, key: Optional[str] = None) -> AgentContext:
    """The context of agent command ``name`` (skills T§5.1): identification (``usage_error``), code identity
    (``config_error``), the instance ref's session (``not_owner``), the task (``no_work``), the command's phase and kind
    (``usage_error``), then the binding (``not_owner``). ``key`` is the command's ``command_key`` for a releasing
    command: when the record no longer names the instance but the task recorded that this command started from a
    record, the context carries that record (``rerun``)."""
    instance, session, project_dir = instances.AgentEnv.from_environ()
    check_code(instance, project_dir)
    if project is None:
        project = Project.open(project_dir or os.getcwd())
    ref = instances.verify_owner(project, instance, session)
    state = instancestate.load_state(project.paths, instance)
    task = state.task
    if not task:
        raise KankanError(Status.NO_WORK, messages.AGENT_NO_TASK)
    require(name, str(task.get("phase")), str(task.get("kind") or "task"))
    phase, harness, _ = instances.parse_name(instance)
    lease = Lease(instance=instance, phase=phase, harness=harness, type=str(ref.meta.get("type") or task.get("type")),
                  session=session, ref_oid=ref.oid, fd=-1)
    from kankan import normalization_reset
    if normalization_reset.gated(project.refs, str(task["card"])):
        raise _not_owner(task)
    value, record = _read_record(project, str(task["card"]))
    if value is not None and record is not None and _bound(record, instance, session, task):
        return _partners_checked(name, AgentContext(project, instance, session, lease, task, value, record))
    started = task.get("command") or {}
    if key is not None and started.get("key") == key and started.get("expect"):
        first = project.refs.read_blob(str(started["expect"]))
        first_record = Record.from_blob(first.meta)
        if _bound(first_record, instance, session, task):
            return _partners_checked(name, AgentContext(project, instance, session, lease, task, first, first_record,
                                                        rerun=True))
    raise _not_owner(task)


def _partners_checked(name: str, ctx: AgentContext) -> AgentContext:
    """strong-weak T§5, partner-tests T§4: a releasing or turn-ending command of a task in a partner phase refuses while
    a partner runs."""
    if ctx.phase in PARTNER_PHASES and name.split()[0] in PARTNER_RELEASING:
        from kankan import partners
        partners.require_none_active(ctx.project, ctx.instance, str(ctx.task["id"]))
    if ctx.phase in PARTNER_PHASES:
        _suite_checked(name.split()[0], ctx)
    return ctx


def _suite_checked(word: str, ctx: AgentContext) -> None:
    """Suite warden T§6: a command that changes the tested tip, gives the card on or waits for the user refuses while a
    full test run of the task is open; one that gives the card up ends the run."""
    if word not in SUITE_REFUSED and word not in SUITE_ENDING:
        return
    from kankan import suitewarden
    ticket = suitewarden.open_ticket(ctx.project.paths, ctx.instance, str(ctx.task["id"]))
    if ticket is None:
        return
    if word in SUITE_REFUSED:
        raise KankanError(Status.NEEDS_ACTION, messages.SUITE_OPEN.format(ticket=ticket), {"ticket": ticket})
    suitewarden.end_tickets(ctx.project.paths, ctx.instance, messages.SUITE_TASK_ENDED, str(ctx.task["id"]))


def _remember(ctx: AgentContext, key: str, value: RefValue, extra: Optional[Mapping[str, Any]] = None) -> None:
    """Record in the task that the command ``key`` starts its record change from ``value``, the record read under the
    project lock (see the module); ``extra`` is what a repeat of the command needs besides."""
    task_id, expect = ctx.task["id"], value.oid

    def put(state: InstanceState) -> None:
        if state.task and state.task.get("id") == task_id:
            state.task["command"] = {"key": key, "expect": expect, **(extra or {})}
    instancestate.update_state(ctx.project.paths, ctx.instance, put)


def _still_bound(ctx: AgentContext) -> tuple[RefValue, Record]:
    """Under the project lock: the card's record as it is now, still the binding's (``not_owner`` otherwise). A rerun
    gets the record its first run started from."""
    from kankan import normalization_reset
    if normalization_reset.gated(ctx.project.refs, ctx.card_id):
        raise _not_owner(ctx.task)
    instances.verify_owner(ctx.project, ctx.instance, ctx.session)
    if ctx.rerun:
        return ctx.value, ctx.record
    value, record = _read_record(ctx.project, ctx.card_id)
    if value is None or record is None or not _bound(record, ctx.instance, ctx.session, ctx.task):
        raise _not_owner(ctx.task)
    current = instancestate.load_state(ctx.project.paths, ctx.instance).task or {}
    if current.get("id") != ctx.task["id"]:
        raise _not_owner(ctx.task)
    return value, record


def locked_card(ctx: AgentContext, *, check: bool = True) -> tuple[Card, RefValue, Record]:
    """The caller holds the project lock: a live read of the card and the bound record (``not_owner``); with ``check``
    the card still in its list (``ineligible``) and without `HOLD` (``on_hold``). A rerun skips the list check: its
    transition recognizes where its first run left the card."""
    value, record = _still_bound(ctx)
    fresh = ctx.project.board.card(ctx.card_id, LIVE)
    cfg = ctx.project.cfg
    if fresh is None or fresh.closed or fresh.board_id != cfg.board_id:
        raise KankanError(Status.INELIGIBLE, messages.AGENT_CARD_LEFT.format(short=ctx.short,
                                                                            list=LIST_NAMES.get(ctx.phase, ctx.phase)))
    if check and not ctx.rerun:
        if fresh.list_id != cfg.lists.get(record.stage):
            raise KankanError(Status.INELIGIBLE, messages.AGENT_CARD_LEFT.format(
                short=ctx.short, list=LIST_NAMES.get(record.stage, record.stage)))
        if cfg.labels["hold"] in fresh.label_ids:
            raise KankanError(Status.ON_HOLD, messages.AGENT_ON_HOLD.format(short=ctx.short))
    return fresh, value, record


def write_record(ctx: AgentContext, value: RefValue, new: Record) -> RefValue:
    """A record change that moves nothing (the caller holds the project lock): one transaction verifying the instance
    ref. A rerun whose first run already wrote the same change (``cards.same_effect``) succeeds without writing."""
    project = ctx.project
    current = project.refs.read(card_ref(ctx.card_id))
    if ctx.rerun and current is not None and current.oid != value.oid:
        try:
            if cards.same_effect(Record.from_blob(current.meta), new):
                return current
        except KankanError:
            pass
    oid = project.refs.write_blob(new.to_dict())
    if not project.refs.transaction([*cards._verify(ctx.lease.actor()), Update(card_ref(ctx.card_id), oid, value.oid)]):
        cards._check_lease(project, ctx.lease.actor())
        raise _not_owner(ctx.task)
    return project.refs.read_blob(oid)


# ---------------------------------------------------------------------- activity and signals (agents technical §5.3)

def record_activity(ctx: AgentContext, turn: Optional[str] = None) -> None:
    """The agent ran a command for its task: delivery confirmation counts it (agents T§5.5)."""
    task_id, at = ctx.task["id"], time.time()

    def write(state: InstanceState) -> None:
        if state.task and state.task.get("id") == task_id:
            prior = state.task_activity
            if prior is None or prior["task_id"] != task_id or prior["at"] <= at:
                state.task_activity = {"task_id": task_id, "turn": turn, "at": at}
    instancestate.update_state(ctx.project.paths, ctx.instance, write)


def signal(ctx: AgentContext, kind: str, payload: Optional[dict[str, Any]] = None) -> None:
    """The command's outcome for the launcher (``done``, ``released``, ``waiting``, ``continue``)."""
    instancestate.write_signal(ctx.project.paths, ctx.instance, ctx.task["id"], kind, payload)
    record_activity(ctx)
    ctx.log("signal", kind=kind)


def _cursor(ctx: AgentContext, comment: Comment) -> None:
    """A command that makes the instance wait moves the comment cursor to its own comment: only later comments are
    forwarded (workflow T§20.3)."""
    card_id = ctx.card_id

    def put(state: InstanceState) -> None:
        state.comment_cursor[card_id] = comment.date or comment.id
    instancestate.update_state(ctx.project.paths, ctx.instance, put)


def fit(text: str) -> str:
    """A comment text cut to what fits in one Trello comment with its marker (workflow T§20.2)."""
    return notify.cut(text, notify.COMMENT_ROOM)


def cache_note(ctx: AgentContext) -> str:
    """The cache note of a comment that makes the instance wait, posted mid-turn (workflow T§20.4)."""
    try:
        adapter = boardsettings.adapters_for(ctx.project)[ctx.lease.harness]
        return promptcache.note_text(ctx.project, ctx.instance, adapter, mid_turn=True)
    except (KankanError, KeyError) as err:
        ctx.log("cache_note_failed", error=str(err))
        return ""


def _note_line(text: str, note: str) -> str:
    return f"{text}\n{note}" if note else text


def require_clean(worktree: Path) -> None:
    dirty = worktrees.dirty_files(worktree)
    if dirty:
        raise KankanError(Status.NEEDS_ACTION, messages.AGENT_NOT_CLEAN.format(files=", ".join(dirty)),
                          {"files": dirty})


def _detach(ctx: AgentContext) -> None:
    """Free the card branch before a release (workflow T§5.1 step 2), after checking the lease."""
    cards._check_lease(ctx.project, ctx.lease.actor())
    if (ctx.worktree / ".git").exists() and worktrees.current_branch(ctx.worktree) is not None:
        worktrees.detach(ctx.worktree)


# ---------------------------------------------------------------------- note, ask, fail

def note(ctx: AgentContext, text: str) -> dict[str, Any]:
    """``kankan note "<text>"``: the comment ``<instance>: <text>``, once per task and text."""
    if not text.strip():
        raise KankanError(Status.NEEDS_ACTION, messages.AGENT_NOTE_EMPTY)
    if len(text) > NOTE_LIMIT:
        raise KankanError(Status.NEEDS_ACTION, messages.AGENT_NOTE_TOO_LONG.format(length=len(text), limit=NOTE_LIMIT))
    record_activity(ctx)
    op_id = "note-" + hashlib.sha1(f"{ctx.task['id']}\0{text}".encode()).hexdigest()[:16]
    with project_lock(ctx.project.paths):
        # exempt from the list and `HOLD` checks like `yield`: a suspended holder reports half-done work before it
        # yields (background-work T§3a); the ownership checks still apply
        locked_card(ctx, check=False)
        comment = ctx.project.trello.comment_once(ctx.card_id, f"{ctx.instance}: {text}", op_id)
    return {"card": ctx.card_id, "comment": comment.id}


def _label_and_wait(ctx: AgentContext, text: str, label_key: str, cause: str, template: str) -> dict[str, Any]:
    """``ask`` or ``fail``: the label (its cause recorded for the launcher, which clears it when the answer is
    forwarded), the notifying comment ending with the cache note, the cursor at that comment, signal ``waiting``."""
    project = ctx.project
    record_activity(ctx)
    op_id = f"{cause}-" + hashlib.sha1(f"{ctx.task['id']}\0{text}".encode()).hexdigest()[:16]
    body = _note_line(template.format(instance=ctx.instance, text=text), cache_note(ctx))
    # the failure-time capture of an `fail` (inspector T§1), taken while this instance still owns its pane and before
    # the project lock; None for `ask` and while the Inspector is off
    attribution = cards.error_attribution(project, text, instance=ctx.instance, task=ctx.task,
                                          worktree=ctx.worktree) if label_key == "error" else None
    with project_lock(project.paths):
        fresh, _, _ = locked_card(ctx)
        label = project.cfg.labels[label_key]
        if label not in fresh.label_ids:  # a label already there (the user's, or another cause's) keeps its cause
            labels.set_label(project, ctx.card_id, label, cause, instancestate.Store(project.paths, ctx.instance),
                             attribution=attribution)
        comment = project.trello.comment_once(ctx.card_id, notify.with_mention(
            project, ctx.card_id, body, notify.COMMENT_ROOM), op_id)
    _cursor(ctx, comment)
    ctx.log(cause)
    signal(ctx, "waiting")
    return {"card": ctx.card_id, "comment": comment.id}


def ask(ctx: AgentContext, question: str) -> dict[str, Any]:
    return _label_and_wait(ctx, question, "answer_needed", "ask", messages.ASK)


def fail(ctx: AgentContext, reason: str) -> dict[str, Any]:
    return _label_and_wait(ctx, reason, "error", "fail", messages.FAIL)


# ---------------------------------------------------------------------- wait (approval-wait T§1)

def _suspended(ctx: AgentContext, card: Card) -> Optional[str]:
    """The reason of a suspension that goes before a return to waiting: one requested or sent, or the `question` label
    of a held analysis card (the launcher's question routing)."""
    reason = _suspend_cause(ctx.state())
    if reason:
        return reason
    if ctx.phase == "analysis" and ctx.project.cfg.labels["question"] in card.label_ids:
        return "question"
    return None


def _handed_over(ctx: AgentContext, request: workflow.ApprovalRequest) -> None:
    """The file of the pending approval is the one handed over: committed with the same blob, with no staged,
    unstaged or untracked change at its path (``needs_action`` naming the hand-over form otherwise)."""
    path = str(request.file["path"])
    changed = KankanError(Status.NEEDS_ACTION, messages.AGENT_APPROVAL_FILE_CHANGED.format(
        path=path, option=request.option), {"path": path, "option": request.option})
    status = gitutil.run(ctx.worktree, ["status", "--porcelain", "--untracked-files=all", "--", path], check=False)
    if status.returncode != 0 or status.stdout.strip():
        raise changed
    blob = gitutil.rev(ctx.worktree, f"HEAD:{path}")
    if blob != request.file.get("blob"):
        raise changed


def wait(ctx: AgentContext) -> dict[str, Any]:
    """``kankan wait``: after an explanation that changes nothing, the instance returns to the approval wait it was
    in (approval-wait T§1). Nothing on the card or in the record changes; the signal is ``waiting``, marked as an
    approval wait so that the launcher polls at once."""
    project = ctx.project
    record_activity(ctx)
    with project_lock(project.paths):
        fresh, _, record = locked_card(ctx)
        reason = _suspended(ctx, fresh)
        if reason is not None:
            raise KankanError(Status.ON_HOLD, messages.SUSPEND_REQUEST.format(
                reason=messages.SUSPEND_REASONS.get(reason, reason)).removeprefix("kankan: "))
        request = workflow.approval_request(record, ctx.phase)
        if request is None:
            step = (str((record.analysis or {}).get("step") or "-") if ctx.phase == "analysis"
                    else str(plan_step(record) or "-"))
            raise KankanError(Status.NEEDS_ACTION, messages.AGENT_NO_APPROVAL.format(step=step))
        if workflow.approval_item(fresh, request) is None:
            raise KankanError(Status.NEEDS_ACTION, messages.AGENT_APPROVAL_ITEM_MISSING.format(
                item=request.item, option=request.option, path=request.file["path"]))
        _handed_over(ctx, request)
    signal(ctx, "waiting", {"approval_wait": True})
    return {"card": ctx.card_id, "signal": "waiting"}


# ---------------------------------------------------------------------- yield

YIELD_CAUSES = {"hold": "hold", "moved": "user_move", "gone": "user_move", "question": "question"}


def _suspend_cause(state: InstanceState) -> str | None:
    cause = (state.task or {}).get("suspend_cause") or (state.suspend_requested or {}).get("reason")
    return cause if isinstance(cause, str) else None


def _delivered_suspend_cause(state: InstanceState, task_id: str) -> Optional[str]:
    """The reason of the suspension request written to the terminal of task ``task_id``, or None. A request only queued
    (``suspend_requested``) is not delivered: its condition may be gone (agent-stops T§1.1)."""
    task = state.task
    if not task or task.get("id") != task_id:
        return None
    cause = task.get("suspend_cause")
    return cause if isinstance(cause, str) and cause else None


def live_suspension(project: Project, card_id: str, record: Record) -> Optional[str]:
    """Why a live read shows the card suspended, or None (agent-stops T§1.1 step 3). Not through ``locked_card``,
    which refuses an archived or deleted card."""
    cfg = project.cfg
    fresh = project.board.card(card_id, LIVE)
    if fresh is None or fresh.closed or fresh.board_id != cfg.board_id:
        return "gone"
    if fresh.list_id != cfg.lists.get(record.stage):
        return "moved"
    if cfg.labels["hold"] in fresh.label_ids:
        return "hold"
    if record.stage == "analysis" and record.kind == "task" and cfg.labels["question"] in fresh.label_ids:
        return "question"
    return None


def _refuse_yield(ctx: AgentContext) -> KankanError:
    """The refusal of a ``yield`` without a suspension (agent-stops F§2), recorded in the audit log. A request queued
    for a condition since gone is dropped, so that no later command tells the agent to yield."""
    task_id = ctx.task["id"]

    def drop(state: InstanceState) -> None:
        if state.suspend_requested and state.suspend_requested.get("task_id") == task_id:
            state.suspend_requested = None
    instancestate.update_state(ctx.project.paths, ctx.instance, drop)
    ctx.log("yield_refused", phase=ctx.phase, kind=ctx.kind)
    return KankanError(Status.NEEDS_ACTION, messages.AGENT_YIELD_NOT_SUSPENDED.format(
        way_out=messages.way_out(ctx.phase, ctx.kind)))


def yield_(ctx: AgentContext, key: str) -> dict[str, Any]:
    """``kankan yield``: a suspended card released where it is (no move: this is how the holder honours `HOLD` and the
    user's moves), the worktree detached (clean on a task card), ``cause`` the suspension's reason. Without a suspension
    it is refused before anything else is checked or changed (agent-stops T§1.1); a repeat after an ambiguous failure
    keeps the first run's ``cause``, whether or not the suspension still holds."""
    project = ctx.project
    task_id = str(ctx.task["id"])
    state = ctx.state()
    saved = ((state.task or {}).get("command") or {}).get("cause") if ctx.rerun else None
    if isinstance(saved, str):
        cause = saved
    else:
        reason = _delivered_suspend_cause(state, task_id)
        if reason is None:
            with project_lock(project.paths):
                _, record = _still_bound(ctx)
                reason = live_suspension(project, ctx.card_id, record)
        if reason is None:
            raise _refuse_yield(ctx)
        cause = YIELD_CAUSES.get(reason, "yield")
    if ctx.phase in PARTNER_PHASES:
        from kankan import partners
        partners.require_none_active(project, ctx.instance, task_id)
        # outside the project lock, since ending a run waits for its runner (suite warden T§6); before the check of the
        # worktree, where the run may leave files; and before the release, since the launcher takes a card released
        # without the signal below for a lost one
        from kankan import suitewarden
        suitewarden.end_tickets(project.paths, ctx.instance, messages.SUITE_TASK_ENDED, task_id)
    if ctx.kind != "question":
        require_clean(ctx.worktree)
    with project_lock(project.paths):
        value, record = _still_bound(ctx)
        _remember(ctx, key, value, extra={"cause": cause})
        if ctx.kind != "question":
            _detach(ctx)
        write_record(ctx, value, record.evolve(cause=cause, **HOLDER_FIELDS))
    ctx.log("yielded", cause=cause)
    signal(ctx, "released")
    return {"card": ctx.card_id, "cause": cause}


# ---------------------------------------------------------------------- question (workflow technical §7.1)

def question(ctx: AgentContext, key: str) -> dict[str, Any]:
    """``kankan question``: the analyst classifies the card as a question: the `question` label, `Question done`
    unticked, ``kind=question``, the card branch deleted when it has no commit beyond its integration branch, and the
    card moved to the bottom of `Implementation`, releasing the analyst."""
    project = ctx.project
    with project_lock(project.paths):
        fresh, value, record = locked_card(ctx)
        if project.cfg.labels["question"] not in fresh.label_ids:
            project.trello.add_label(ctx.card_id, project.cfg.labels["question"])
        checklists.ensure_items(project.board, fresh, checklists.USER_COMMANDS, [(checklists.QUESTION_DONE, False)])
        empty = None
        if record.branch and unheld.CARD_BRANCH.match(record.branch):
            base = record.integration_branch or project.cfg.integration_branch
            tip = gitutil.rev(project.paths.repo, f"refs/heads/{record.branch}")
            if tip and worktrees.commits_ahead(project.paths.repo, tip, base) == 0:
                empty = tip
        new = record.evolve(kind="question", stage="impl", analysis=None,
                            branch=None if empty else record.branch, **HOLDER_FIELDS)
        _remember(ctx, key, value)
        _detach(ctx)
        cards.transition(project, ctx.lease.actor(), fresh, value, new, None, "question")
        if empty and record.branch:
            gitutil.run(project.paths.repo, ["update-ref", "-d", f"refs/heads/{record.branch}", empty], check=False)
    ctx.log("classified_question", branch_deleted=bool(empty))
    signal(ctx, "done")
    return {"card": ctx.card_id, "branch_deleted": bool(empty)}


# ---------------------------------------------------------------------- committed files (workflow technical §7.3)

@dataclass(frozen=True)
class Committed:
    """A file committed on the card branch: its path, the branch commit and the file's blob in it."""
    path: str
    commit: str
    blob: str

    @property
    def name(self) -> str:
        return Path(self.path).name


def committed(ctx: AgentContext, record: Record, path: str) -> Committed:
    """``path`` (relative to the worktree) tracked and committed on the card branch checked out in the worktree
    (``needs_action`` otherwise, workflow T§7.3 step 2)."""
    worktree = ctx.worktree
    branch = record.branch or ""
    rel = os.path.normpath(path)
    if os.path.isabs(rel):
        rel = os.path.relpath(rel, worktree)
    if ctx.rerun and branch:  # its first run detached the worktree: the file as committed on the branch
        tip = gitutil.rev(ctx.project.paths.repo, f"refs/heads/{branch}") or ""
        blob = gitutil.run(ctx.project.paths.repo, ["rev-parse", f"{tip}:{rel}"], check=False).stdout.strip()
        if not tip or not blob:
            raise KankanError(Status.NEEDS_ACTION, messages.AGENT_FILE_NOT_COMMITTED.format(path=path, branch=branch))
        return Committed(rel.replace(os.sep, "/"), tip, blob)
    current = worktrees.current_branch(worktree)
    if not branch or current != branch:
        raise KankanError(Status.NEEDS_ACTION, messages.AGENT_NOT_ON_BRANCH.format(
            current=f"`{current}`" if current else "a detached HEAD", branch=branch))
    tracked = gitutil.run(worktree, ["ls-files", "--error-unmatch", "--", rel], check=False)
    status = gitutil.run(worktree, ["status", "--porcelain", "--", rel], check=False)
    if tracked.returncode != 0 or status.returncode != 0 or status.stdout.strip():
        raise KankanError(Status.NEEDS_ACTION, messages.AGENT_FILE_NOT_COMMITTED.format(path=path, branch=branch))
    commit = gitutil.out(worktree, ["rev-parse", "HEAD"]).strip()
    blob = gitutil.out(worktree, ["rev-parse", f"HEAD:{rel}"]).strip()
    return Committed(rel.replace(os.sep, "/"), commit, blob)


def check_name(ctx: AgentContext, artifact: str, path: str) -> None:
    settings = ctx.project.settings
    spec_dir, plan_dir = str(settings.get("spec_dir")), str(settings.get("plan_dir"))
    if not analysis.file_name_ok(artifact, os.path.normpath(path).replace(os.sep, "/"), spec_dir, plan_dir):
        suffix = {"functional": "_spec_functional.md", "technical": "_spec_technical.md", "plan": "_plan.md"}[artifact]
        raise KankanError(Status.NEEDS_ACTION, messages.AGENT_FILE_NAME.format(
            path=path, artifact=messages.ANALYSIS_FILE_NAMES[artifact], suffix=suffix,
            folder=plan_dir if artifact == analysis.PLAN else spec_dir))


def _own_uploads(project: Project, card: Card, name: str) -> list[Attachment]:
    me = notify.kankan_member_id(project)
    return [att for att in card.attachment_items
            if att.is_upload and att.member_id == me and name in (att.file_name, att.name)]


def upload(ctx: AgentContext, card: Card, name: str, content: bytes) -> Attachment:
    """Attach ``content`` as ``name``, replacing kankan's own attachments of that name (a person's are kept,
    workflow T§7.4): a repeat after a crash converges to one attachment. An ambiguous failure inside the upload is
    resolved by ``upload_attachment`` from the time this call started."""
    found = replace_upload(ctx.project, card, name, content)
    ctx.log("attachment_uploaded", name=name, attachment=found.id)
    return found


def replace_upload(project: Project, card: Card, name: str, content: bytes) -> Attachment:
    """``upload`` without an agent's context."""
    started = datetime.now(timezone.utc)
    for old in _own_uploads(project, card, name):
        project.trello.delete_attachment(card.id, old.id)
    return project.trello.upload_attachment(card.id, name, content, op_started=started,
                                            member_id=notify.kankan_member_id(project))


def _file_content(ctx: AgentContext, file: Committed) -> bytes:
    """The committed file (``git show <commit>:<path>``), not the working file (workflow T§7.4)."""
    proc = subprocess.run(["git", "cat-file", "blob", file.blob], cwd=ctx.project.paths.repo, capture_output=True,
                          check=False)
    if proc.returncode != 0:
        raise KankanError(Status.NEEDS_ACTION, messages.AGENT_FILE_NOT_COMMITTED.format(path=file.path,
                                                                                       branch=ctx.record.branch))
    return proc.stdout


def _file_entry(file: Committed, attachment: Attachment) -> dict[str, Any]:
    return {"path": file.path, "commit": file.commit, "blob": file.blob, "attachment": attachment.id,
            "name": attachment.file_name or file.name}


# ---------------------------------------------------------------------- done in analysis (workflow technical §7.3, §7.5)

def _dependencies(ctx: AgentContext) -> Optional[unheld.Dependencies]:
    """The card's dependencies, outside the project lock (workflow T§3.4)."""
    project = ctx.project
    snap = project.board.snapshot(max_age(turbo.poll_interval(project, "poll_seconds")))
    card = project.board.card(ctx.card_id, LIVE)
    return unheld.dependencies(project, snap, card) if card is not None else None


def _complete(ctx: AgentContext, fresh: Card, value: RefValue, record: Record, progress: analysis.Progress,
              found: Optional[unheld.Dependencies]) -> bool:
    """Analysis complete: the analyst's worktree detached first (the waiting branch of ``complete_analysis`` does not
    move the card), then the summary and the move or the release (workflow T§7.5)."""
    _detach(ctx)
    if ctx.rerun:
        current = ctx.project.refs.read(card_ref(ctx.card_id))
        if current is not None and current.oid != value.oid:
            try:
                settled = Record.from_blob(current.meta)
            except KankanError:
                settled = None
            expected = record.evolve(analysis=analysis.Progress.from_dict(
                {**progress.to_dict(), "step": analysis.COMPLETE}).to_dict(), **HOLDER_FIELDS)
            if settled is not None and settled.target_list is None and cards.same_effect(settled, expected):
                return False  # the first run released the analyst and left the card waiting for its dependencies
            if settled is not None and settled.stage == "impl":
                # The first run committed the move. Let transition verify and finish that operation.
                cards.transition(ctx.project, ctx.lease.actor(), fresh, value, expected.evolve(stage="impl"),
                                 None, "analysis-complete")
                return True
    return unheld.complete_analysis(ctx.project, ctx.lease.actor(), fresh, value, record, progress, found)


def analysis_done(ctx: AgentContext, artifacts: Sequence[tuple[str, str]], key: str) -> dict[str, Any]:
    """``kankan done`` in analysis: hand over the files (``artifacts``: (artifact, path), in the order of the
    analysis), or complete the analysis (none). The last hand-over runs the phase check before anything is
    attached."""
    from kankan import phasecheck  # phasecheck imports this module
    project = ctx.project
    files = {}
    for artifact, path in artifacts:
        check_name(ctx, artifact, path)
        files[artifact] = committed(ctx, ctx.record, path)
    found: Optional[unheld.Dependencies] = None
    preview, checked = _analysis_outcome(ctx, ctx.record, project.board.card(ctx.card_id, LIVE),
                                         [a for a, _ in artifacts])
    if isinstance(preview, analysis.Refuse):
        raise KankanError(Status.NEEDS_ACTION, preview.message)
    if checked:
        phasecheck.run(ctx)
    if _completes(preview):
        require_clean(ctx.worktree)
        found = _dependencies(ctx)
    outcome = "continue"
    note = cache_note(ctx)
    with project_lock(project.paths):
        fresh, value, record = locked_card(ctx)
        result, last = _analysis_outcome(ctx, record, fresh, [a for a, _ in artifacts])
        if isinstance(result, analysis.Refuse):
            raise KankanError(Status.NEEDS_ACTION, result.message)
        if last and not checked and phasecheck.command(ctx):  # a skip item was ticked meanwhile
            raise KankanError(Status.NEEDS_ACTION, messages.PHASE_CHECK_NOW_LAST)
        effects = result.effects if isinstance(result, analysis.HandOver) else (result,)
        progress = result.progress.copy()
        progress.files.update({a: f for a, f in analysis.Progress.from_dict(record.analysis).files.items()
                               if a not in progress.files})
        if _completes(result):
            require_clean(ctx.worktree)
            _remember(ctx, key, value)
        request: Optional[str] = None
        for effect in effects:
            if isinstance(effect, analysis.Upload):
                file = files[effect.artifact]
                done_before = _uploaded_by_first_run(ctx, fresh, effect.artifact, file)
                if done_before is not None:  # a rerun: the first run's attachment, not a second upload
                    progress.files[effect.artifact] = done_before
                    continue
                attachment = upload(ctx, fresh, file.name, _file_content(ctx, file))
                progress.files[effect.artifact] = _file_entry(file, attachment)
                if effect.artifact == analysis.PLAN:
                    overlap.affected_files(project.paths.repo, file.commit, file.path,
                                           project.paths.kankan_dir / "affected-files.json")
            elif isinstance(effect, analysis.RequestApproval):
                request = effect.artifact
        if isinstance(effects[-1], analysis.Complete):
            moved = _complete(ctx, fresh, value, record, progress, found)
            outcome = "done"
            ctx.log("analysis_done", moved=moved)
        elif request is not None:
            item = analysis.APPROVAL_ITEMS[request]
            checklists.ensure_items(project.board, fresh, checklists.USER_COMMANDS, [(item, False)])
            file = files[request]
            text = messages.APPROVAL_REQUEST.format(instance=ctx.instance, name=file.name, path=file.path, item=item,
                                                    artifact=messages.ANALYSIS_FILE_NAMES[request])
            op_id = f"approval-{ctx.card_id}-{request}-" + hashlib.sha1(
                f"{file.commit}:{file.blob}".encode()).hexdigest()[:12]
            comment = project.trello.comment_once(ctx.card_id, notify.with_mention(
                project, ctx.card_id, _note_line(text, note)), op_id)
            progress.approval_requested_at = comment.date
            write_record(ctx, value, record.evolve(analysis=progress.to_dict()))
            _cursor(ctx, comment)
            outcome = "waiting"
        else:
            write_record(ctx, value, record.evolve(analysis=progress.to_dict()))
    signal(ctx, outcome)
    return {"card": ctx.card_id, "step": progress.step if outcome != "done" else analysis.COMPLETE,
            "signal": outcome}


def _uploaded_by_first_run(ctx: AgentContext, card: Card, artifact: str, file: Committed) -> Optional[dict[str, Any]]:
    """On a rerun, the entry the first run recorded for ``file`` when its attachment is still on the card: the rerun
    reuses it, so its record change is the first run's (``cards.same_effect``) and nothing is uploaded twice."""
    if not ctx.rerun:
        return None
    current = ctx.project.refs.read(card_ref(ctx.card_id))
    if current is None:
        return None
    try:
        entry = (Record.from_blob(current.meta).analysis or {}).get("files", {}).get(artifact)
    except KankanError:
        return None
    if not entry or entry.get("commit") != file.commit or entry.get("blob") != file.blob:
        return None
    return dict(entry) if any(att.id == entry.get("attachment") for att in card.attachment_items) else None


def _analysis_outcome(ctx: AgentContext, record: Record, card: Optional[Card], artifacts: Sequence[str]
                      ) -> tuple[analysis.HandOver | analysis.Complete | analysis.Refuse, bool]:
    """What the hand-over does, and whether it is the last of the analysis (the phase check runs)."""
    if card is None:
        raise KankanError(Status.INELIGIBLE, messages.AGENT_CARD_LEFT.format(short=ctx.short, list="Analysis"))
    progress = analysis.Progress.from_dict(record.analysis)
    options = unheld.options(ctx.project, card)
    result = analysis.hand_over(progress, artifacts, options) if artifacts else analysis.bare_done(progress, options)
    return result, not isinstance(result, analysis.Refuse) and analysis.ends_analysis(progress.step, result, options)


def _completes(result: analysis.HandOver | analysis.Complete | analysis.Refuse) -> bool:
    if isinstance(result, analysis.Complete):
        return True
    return isinstance(result, analysis.HandOver) and isinstance(result.effects[-1], analysis.Complete)


# ---------------------------------------------------------------------- done in implementation (workflow technical §8)

AUTO_REVISED_PLAN = "automatically approve implementation plan in implementation"


def plan_step(record: Record) -> Optional[str]:
    """The implementation step of a task card with a plan (workflow T§8.2): ``check_plan`` until the checked plan is
    handed over, ``approve_revised_plan`` while it waits for `Revised plan accepted`, then ``implement``; None for a
    card without a plan, a question card and a merge request."""
    if record.kind != "task" or not (record.analysis or {}).get("files", {}).get(analysis.PLAN):
        return None
    plan = record.plan or {}
    if not plan.get("revised"):
        return "check_plan"
    if plan.get("revised_approved"):
        return "implement"
    return "approve_revised_plan"


def _require_plan_step(step: Optional[str]) -> None:
    """``done --plan`` in implementation is for the steps ``check_plan`` and ``approve_revised_plan`` only (skills
    T§5.2): ``needs_action`` without a plan, and once the revised plan is approved (``implement``)."""
    if step is None:
        raise KankanError(Status.NEEDS_ACTION, messages.AGENT_NO_PLAN)
    if step not in ("check_plan", "approve_revised_plan"):
        raise KankanError(Status.NEEDS_ACTION, messages.AGENT_PLAN_APPROVED)


def revised_plan(ctx: AgentContext, path: str) -> dict[str, Any]:
    """``kankan done --plan <path>`` in implementation (workflow T§8.2): the checked plan replaces the plan's
    attachment and its affected files are parsed again; then approved at once (automatic approval, or `Revised plan
    accepted` already ticked: signal ``continue``) or requested (signal ``waiting``)."""
    project = ctx.project
    _require_plan_step(plan_step(ctx.record))
    check_name(ctx, analysis.PLAN, path)
    file = committed(ctx, ctx.record, path)
    note = cache_note(ctx)
    with project_lock(project.paths):
        fresh, value, record = locked_card(ctx)
        _require_plan_step(plan_step(record))
        attachment = upload(ctx, fresh, file.name, _file_content(ctx, file))
        overlap.affected_files(project.paths.repo, file.commit, file.path,
                               project.paths.kankan_dir / "affected-files.json")
        original = ((record.analysis or {}).get("files") or {}).get(analysis.PLAN) or {}
        plan: dict[str, Any] = {**(record.plan or {}), "path": file.path, "revised": True,
                                "file": _file_entry(file, attachment)}
        item = checklists.find(fresh, checklists.USER_COMMANDS, analysis.REVISED_PLAN_ITEM)
        if checklists.option(fresh, AUTO_REVISED_PLAN, project.settings) \
                or (item is not None and item.state == "complete"):
            plan.update(revised_approved=True, approval_requested_at=None)
            write_record(ctx, value, record.evolve(plan=plan))
            outcome = "continue"
        else:
            checklists.ensure_items(project.board, fresh, checklists.USER_COMMANDS,
                                    [(analysis.REVISED_PLAN_ITEM, False)])
            changed = messages.REVISED_PLAN_UNCHANGED if original.get("blob") == file.blob \
                else messages.REVISED_PLAN_CHANGED
            text = messages.REVISED_PLAN_REQUEST.format(instance=ctx.instance, path=file.path, changed=changed)
            op_id = f"revisedplan-{ctx.card_id}-" + hashlib.sha1(f"{file.commit}:{file.blob}".encode()).hexdigest()[:12]
            comment = project.trello.comment_once(ctx.card_id, notify.with_mention(
                project, ctx.card_id, _note_line(text, note)), op_id)
            plan.update(revised_approved=False, approval_requested_at=comment.date)
            write_record(ctx, value, record.evolve(plan=plan))
            _cursor(ctx, comment)
            outcome = "waiting"
    signal(ctx, outcome)
    return {"card": ctx.card_id, "step": "implement" if outcome == "continue" else "approve_revised_plan",
            "signal": outcome}


def impl_done(ctx: AgentContext, skip_review: bool, key: str) -> dict[str, Any]:
    """``kankan done`` (``--skip-review`` on a merge request) in implementation (workflow T§8.3)."""
    project = ctx.project
    record = ctx.record
    if skip_review and record.kind != "merge_request":
        raise KankanError(Status.USAGE_ERROR, messages.AGENT_USAGE.format(
            command="done --skip-review", what=messages.AGENT_USAGE_WHAT.format(kind=record.kind, phase="implementation"),
            allowed=messages.AGENT_USAGE_WHAT.format(kind="merge-request", phase="implementation")))
    require_clean(ctx.worktree)
    branch = record.branch or ""
    base = record.integration_branch or project.cfg.integration_branch
    if not branch or worktrees.commits_ahead(project.paths.repo, branch, base) < 1:
        raise KankanError(Status.NEEDS_ACTION, messages.AGENT_NO_COMMITS.format(branch=branch, base=base))
    step = plan_step(record)
    if step in ("check_plan", "approve_revised_plan"):
        raise KankanError(Status.NEEDS_ACTION, messages.AGENT_PLAN_STEP.format(step=step))
    from kankan import phasecheck  # phasecheck imports this module
    phasecheck.run(ctx)
    with project_lock(project.paths):
        fresh, value, record = locked_card(ctx)
        step = plan_step(record)
        if step in ("check_plan", "approve_revised_plan"):
            raise KankanError(Status.NEEDS_ACTION, messages.AGENT_PLAN_STEP.format(step=step))
        skip_item = checklists.find(fresh, checklists.WORKFLOW, "skip review phase")
        if skip_review and skip_item is not None and skip_item.state != "complete":
            project.trello.set_check_item(fresh.id, skip_item.id, True)
        stage = "integration" if skip_review or checklists.option(fresh, "skip review phase", project.settings) \
            else "review"
        new = record.evolve(stage=stage, **HOLDER_FIELDS)
        text = messages.IMPLEMENTED.format(instance=ctx.instance, branch=branch, list=LIST_NAMES[stage])
        _remember(ctx, key, value)
        cards.transition(project, ctx.lease.actor(), fresh, value, new, text, "implemented")
    signal(ctx, "done")
    return {"card": ctx.card_id, "stage": stage, "branch": branch}


# ---------------------------------------------------------------------- review (workflow technical §9)

def _check_review_head(ctx: AgentContext) -> None:
    require_clean(ctx.worktree)
    head = gitutil.out(ctx.worktree, ["rev-parse", "HEAD"]).strip()
    review_head = str(ctx.task.get("review_head") or "")
    if head != review_head:
        raise KankanError(Status.NEEDS_ACTION, messages.AGENT_HEAD_MOVED.format(head=head[:12],
                                                                               review_head=review_head[:12]))


def review_done(ctx: AgentContext, key: str) -> dict[str, Any]:
    """``kankan done`` in review: no problem found; the card goes to the bottom of `Integration`."""
    from kankan import phasecheck  # phasecheck imports this module
    _check_review_head(ctx)
    phasecheck.run(ctx)
    _check_review_head(ctx)
    project = ctx.project
    with project_lock(project.paths):
        fresh, value, record = locked_card(ctx)
        new = record.evolve(stage="integration", **HOLDER_FIELDS)
        _remember(ctx, key, value)
        cards.transition(project, ctx.lease.actor(), fresh, value, new,
                         messages.REVIEW_PASSED.format(instance=ctx.instance), "reviewed")
    signal(ctx, "done")
    return {"card": ctx.card_id, "stage": "integration"}


def read_report(ctx: AgentContext, path: str) -> str:
    """The review report (skills T§4.4): outside the worktree, readable UTF-8, not empty, at most 1 MiB."""
    where = Path(path).expanduser()
    if not where.is_absolute():
        where = Path(os.getcwd()) / where
    where = where.resolve()
    try:
        where.relative_to(ctx.worktree.resolve())
        raise KankanError(Status.NEEDS_ACTION, messages.AGENT_REPORT_INSIDE.format(path=path))
    except ValueError:
        pass
    try:
        size = where.stat().st_size
        if size > REPORT_LIMIT:
            raise KankanError(Status.NEEDS_ACTION, messages.AGENT_REPORT_TOO_LARGE.format(path=path, size=size,
                                                                                         limit=REPORT_LIMIT))
        data = where.read_bytes()
    except OSError as err:
        raise KankanError(Status.NEEDS_ACTION, messages.AGENT_REPORT_UNREADABLE.format(
            path=path, reason=err.strerror or type(err).__name__)) from err
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as err:
        raise KankanError(Status.NEEDS_ACTION, messages.AGENT_REPORT_NOT_UTF8.format(path=path)) from err
    if not text.strip():
        raise KankanError(Status.NEEDS_ACTION, messages.AGENT_REPORT_EMPTY.format(path=path))
    return text


def report_header(project: Project, n: int, agent_type: str) -> str:
    try:
        display = parse_type(agent_type, boardsettings.adapters_for(project)).display or agent_type
    except KankanError:
        display = agent_type
    return messages.REVIEW_HEADER.format(n=n, type=agent_type, display=display)


def changes(ctx: AgentContext, path: str, key: str) -> dict[str, Any]:
    """``kankan changes --file <report>`` (workflow T§9): the report attached as ``review_<n>.md`` behind its header,
    then the card to the top of `Implementation`, or, at the fourth report of the cycle, the end-of-cycle comment and
    the bottom of `Integration`. Activation seeds the sequence from existing uploads. A repeat on the same
    assignment finds the attachment by name and uploads nothing twice."""
    text = read_report(ctx, path)
    _check_review_head(ctx)
    project = ctx.project
    with project_lock(project.paths):
        fresh, value, record = locked_card(ctx)
        n = record.review_seq + 1
        name = f"review_{n}.md"
        agent_type = record.holder_type or ctx.lease.type
        content = f"{report_header(project, n, agent_type)}\n\n{text}".encode()
        if not _own_uploads(project, fresh, name):
            project.trello.upload_attachment(fresh.id, name, content, op_started=datetime.now(timezone.utc),
                                             member_id=notify.kankan_member_id(project))
        cycle = record.review_cycle + 1
        limit_reached = cycle >= REVIEW_CYCLE_LIMIT
        if limit_reached:  # before the card moves: a Trello failure leaves it in review, a repeat adds nothing twice
            labels.add_review_overflow(project, fresh.id)
        stage = "integration" if limit_reached else "impl"
        comment = messages.REVIEW_CYCLE_MAX.format(limit=REVIEW_CYCLE_LIMIT) if limit_reached else None
        new = record.evolve(stage=stage, review_seq=n, review_cycle=cycle, **HOLDER_FIELDS)
        _remember(ctx, key, value)
        cards.transition(project, ctx.lease.actor(), fresh, value, new, comment, "changes")
    ctx.log("review_reported", n=n, stage=stage)
    signal(ctx, "done")
    return {"card": ctx.card_id, "report": name, "stage": stage}


# ---------------------------------------------------------------------- done: the forms

def done(ctx: AgentContext, *, spec: Optional[str] = None, technical: Optional[str] = None,
         plan: Optional[str] = None, skip_review: bool = False, key: str = "") -> dict[str, Any]:
    """``kankan done`` in every form (skills T§5.2); the context already checked the form against the phase and the
    kind."""
    if ctx.phase == "analysis":
        artifacts = [(artifact, path) for artifact, path in
                     ((analysis.FUNCTIONAL, spec), (analysis.TECHNICAL, technical), (analysis.PLAN, plan)) if path]
        return analysis_done(ctx, artifacts, key)
    if ctx.phase == "impl":
        if plan:
            return revised_plan(ctx, plan)
        return impl_done(ctx, skip_review, key)
    if ctx.phase == "integration":
        from kankan import integrate  # integrate imports this module
        return integrate.done(ctx)
    return review_done(ctx, key)


def done_form(spec: Optional[str], technical: Optional[str], plan: Optional[str], skip_review: bool) -> str:
    """The name of the ``done`` form in ``COMMANDS``: ``usage_error`` for a combination that is none."""
    parts = [flag for flag, given in (("--spec", spec), ("--technical", technical), ("--plan", plan),
                                      ("--skip-review", skip_review)) if given]
    name = " ".join(["done", *parts])
    if name not in BY_NAME:
        raise KankanError(Status.USAGE_ERROR, messages.AGENT_DONE_FORMS)
    return name


# ---------------------------------------------------------------------- question cards (workflow technical §11)

def _holding(ctx: AgentContext) -> Any:
    from kankan import qa_answer
    return qa_answer.Holding(ctx.project, ctx.lease, dict(ctx.task))


def answer(ctx: AgentContext, turn: str, text: str) -> dict[str, Any]:
    """``kankan answer --turn <t>``: the answer posted (split into parts when long, each part once across crashes,
    the last ending with the cache note); the instance waits for the user (signal ``waiting``)."""
    from kankan import qa_answer
    record_activity(ctx, turn)
    return qa_answer.run(_holding(ctx), turn, text, "answer")


def handoff(ctx: AgentContext, turn: str, text: str) -> dict[str, Any]:
    """``kankan handoff --turn <t>``: the summary posted like an answer, then the card handed over as a task to the
    top of `Normalization` or the bottom of `Analysis`, the instance released (signal ``done``)."""
    from kankan import qa_answer
    record_activity(ctx, turn)
    return qa_answer.run(_holding(ctx), turn, text, "handoff")


def make_task(ctx: AgentContext, turn: str) -> dict[str, Any]:
    """``kankan make-task --turn <t>``: the question becomes a task of this instance on its card branch, in the same
    agent conversation (signal ``continue``)."""
    from kankan import qa_answer
    record_activity(ctx, turn)
    data = qa_answer.make_task(_holding(ctx), turn)
    signal(ctx, "continue")
    return data


# ---------------------------------------------------------------------- the task (skills technical §6)

def task(ctx: AgentContext) -> dict[str, Any]:
    """``kankan task``: the task's fields, with its policy and verification requirement recorded for integration."""
    record_activity(ctx)
    state = ctx.state()
    data = task_data(ctx.project, state, ctx.record, instance=ctx.instance,
                     still_held=lambda: _hold(ctx))
    policy_value = data.pop("_policy")
    verify_value = data.pop("_verify")
    enabled = data.pop("_partners_enabled")
    task_id = ctx.task["id"]

    def put(st: InstanceState) -> None:
        if st.task and st.task.get("id") == task_id:
            st.policy_seen = policy_value
            st.verify_seen = verify_value
            if enabled is not None:  # strong-weak T§4: frozen at the first read; a concurrent first read may win
                data["workflow"]["partners"] = bool(st.task.setdefault("partners_enabled", enabled))
    instancestate.update_state(ctx.project.paths, ctx.instance, put)
    return data


PARTNER_KINDS = ("task", "merge_request")  # strong-weak T§4: the kinds whose tasks may delegate


def partners_enabled(task: Mapping[str, Any], phase: str, kind: str, options: Mapping[str, bool]) -> Optional[bool]:
    """strong-weak T§4, partner-tests T§3: whether this task delegates. None outside a task of a task or merge-request
    card in a partner phase; otherwise the value frozen in the task, or the phase's `Workflow` item read now (ticked
    or its default) when the task has not stored one yet."""
    if phase not in PARTNER_PHASES or kind not in PARTNER_KINDS:
        return None
    frozen = task.get("partners_enabled")
    if isinstance(frozen, bool):
        return frozen
    return not options.get(messages.partner_skip_item(phase), False)


def _hold(ctx: AgentContext) -> attachments.Hold:
    """Whether the instance still holds the task's card, for ``attachments.for_task``."""
    try:
        value, record = _read_record(ctx.project, ctx.card_id)
    except KankanError:
        return attachments.Hold.OTHER
    if value is None:
        return attachments.Hold.GONE
    return attachments.Hold.HELD if _bound(record, ctx.instance, ctx.session, ctx.task) else attachments.Hold.OTHER


def _git_lines(repo: Path, args: list[str]) -> list[str]:
    proc = gitutil.run(repo, args, check=False)
    return [line for line in proc.stdout.splitlines() if line.strip()] if proc.returncode == 0 else []


def integration_context(repo: Path, branch: str, default: str, spec_dir: str, plan_dir: str) -> Optional[dict[str, Any]]:
    """The context of an integration branch (workflow T§15.5), from Git only: ``base`` (its merge-base with the
    default integration branch), the ``cards`` integrated since (first-parent merges with a ``Kankan-Card`` trailer,
    oldest first, without the merge requests that brought the default branch in) and the ``files`` changed since the
    base, specification files marked. Never a diff. None when the branch does not exist."""
    if gitutil.rev(repo, f"refs/heads/{branch}") is None:
        return None
    base = gitutil.run(repo, ["merge-base", f"refs/heads/{branch}", f"refs/heads/{default}"], check=False).stdout.strip()
    if not base:
        return {"branch": branch, "base": None, "cards": [], "files": []}
    log = gitutil.run(repo, ["log", "--first-parent", "--reverse", "--format=%H%x1f%s%x1f%(trailers:key=Kankan-Card,"
                             "valueonly,separator=%x2c)%x1f%(trailers:key=Kankan-Merge-Request,valueonly,"
                             "separator=%x2c)%x1e", f"{base}..refs/heads/{branch}"], check=False).stdout
    found = []
    for entry in log.split("\x1e"):
        parts = entry.strip("\n").split("\x1f")
        if len(parts) < 4:
            continue
        commit, subject, card, source = (part.strip() for part in parts[:4])
        if not card or source == default:
            continue
        found.append({"short": card, "title": subject, "merge": commit})
    folders = [folder.rstrip("/") + "/" for folder in (spec_dir, plan_dir) if folder]
    files = [{"path": path, "spec": any(path.startswith(folder) for folder in folders)}
             for path in _git_lines(repo, ["diff", "--name-only", base, f"refs/heads/{branch}"])]
    return {"branch": branch, "base": base, "cards": found, "files": files}


def _block_comment(text: str) -> bool:
    return text.startswith("kankan: ") and " blocked this card" in text.split("\n", 1)[0] \
        and f"`{MARKER_PREFIX}block-" in text


def thread(project: Project, comments: Iterable[Comment], *, historical_before: str = "") -> list[dict[str, Any]]:
    """The ``comments`` of the task, oldest first: ``role`` ``user`` for board members, ``kankan`` for kankan's
    comments (``agent`` for its answers and handoff summaries), people outside the board left out; ``block`` marks a
    block announcement, ``answers_block`` a later board member's comment, naming the newest block before it."""
    me = notify.kankan_member_id(project)
    members = notify.input_members(project)
    result = []
    last_block: Optional[str] = None
    for comment in comments:
        if comment.member_id == me:
            role = "agent" if re.search(r"`kankan:(qa|qh)-", comment.text) else "kankan"
        elif comment.member_id in members:
            role = "user"
        else:
            continue
        entry: dict[str, Any] = {"id": comment.id, "author": comment.username, "date": comment.date,
                                 "text": comment.text, "role": role, "block": False, "answers_block": None}
        if comment.date <= historical_before:
            entry["historical"] = True
        elif role == "kankan" and _block_comment(comment.text):
            entry["block"] = True
            last_block = comment.id
        elif role == "user":
            entry["answers_block"] = last_block
        result.append(entry)
    return result


def _reviews(project: Project, card: Card, inputs: list[dict[str, Any]], comments: list[dict[str, Any]],
             historical_before: str = "") -> list[dict[str, Any]]:
    """The review reports kankan attached (``review_<n>.md``), oldest first, with the type of their header line."""
    me = notify.kankan_member_id(project)
    mine = {att.id for att in card.attachment_items if att.is_upload and att.member_id == me
            and (not historical_before or (att.date or "") > historical_before)}
    found = []
    for entry in inputs:
        matched = activation.REVIEW_NAME.fullmatch(str(entry.get("name") or ""))
        if not matched or entry["id"] not in mine:
            continue
        n = int(matched.group(1))
        agent_type = "unknown"
        if entry.get("path"):
            try:
                with open(entry["path"], encoding="utf-8", errors="replace") as handle:
                    header = _REVIEW_HEADER.match(handle.readline())
                if header and int(header.group(1)) == n:
                    agent_type = header.group(2)
            except OSError:
                pass
        prefix_text = f"Review outcome: review_{n}.md"
        posted = any(c["text"].lstrip().startswith(prefix_text) or
                     c["text"].split(": ", 1)[-1].lstrip().startswith(prefix_text) for c in comments)
        found.append({"n": n, "path": entry.get("path"), "type": agent_type, "outcome_posted": posted})
    return sorted(found, key=lambda item: item["n"])


def _handoff(comments: Sequence[Comment], record: Record) -> Optional[str]:
    ids = list((record.handoff or {}).get("comments") or [])
    by_id = {comment.id: comment for comment in comments}
    texts = [re.sub(r"\n*`kankan:[^`]*`\s*$", "", by_id[ident].text) for ident in ids if ident in by_id]
    return "\n\n".join(texts) if texts else None


def _implementer_type(project: Project, card: Card, record: Record) -> Optional[str]:
    """The implementer label's type, bare (workflow T§8.1): the card's label naming an agent type (``impl: <type>`` or
    a bare ``<type>``), else the record's."""
    try:
        adapters = boardsettings.adapters_for(project)
        names = {label.id: label.name for label in project.board.snapshot(max_age(60)).labels.values()}
    except KankanError:
        return record.implementer_type
    found: list[str] = []
    for label_id in card.label_ids:
        text = labels.implementer_label_type(names.get(label_id, ""))
        if text is None:
            continue
        try:
            parse_type(text, adapters)
        except KankanError:
            continue
        if text not in found:  # `impl: <type>` and a bare `<type>` label bind the same type
            found.append(text)
    return found[0] if len(found) == 1 else record.implementer_type


def _instructions(phase: str, kind: str, branch: Optional[str], base: str, repo: Path) -> str:
    key = "question" if kind == "question" else ("hold_wip" if kind == "hold_wip" else phase)
    text = messages.TASK_INSTRUCTIONS[key]
    if phase == "integration" and kind != "hold_wip" and (not branch or worktrees.commits_ahead(repo, branch, base) < 1):
        text = messages.INSTRUCTIONS_NO_COMMIT.format(base=base)
    return text


def task_data(project: Project, state: InstanceState, record: Record, *, instance: Optional[str] = None,
              still_held: Optional[Callable[[], attachments.Hold]] = None, downloads: bool = True) -> dict[str, Any]:
    """The fields of ``kankan task`` (skills technical §6) for the task of ``state`` on the card of ``record``; the
    attachments are downloaded (outside the project lock) while ``still_held`` says the card is the instance's. The
    private keys ``_policy`` and ``_verify`` supply ``policy_seen`` and ``verify_seen``, and ``_partners_enabled`` the
    choice of strong-weak T§4 to freeze in the task (None when the task does not delegate). Without ``downloads`` the
    attachments are only listed with the copies already present (the partner context file, strong-weak T§6.2)."""
    current = state.task or {}
    cfg = project.cfg
    card, comments_raw = project.board.card_thread(record.card, LIVE)  # one read for both (board-reads T§3)
    if card is None or card.closed:
        raise KankanError(Status.INELIGIBLE, messages.AGENT_CARD_LEFT.format(
            short=record.short, list=LIST_NAMES.get(record.stage, record.stage)))
    settings = project.settings
    phase = str(current.get("phase") or record.stage)
    worktree = Path(str(current.get("worktree") or (project.paths.worktree_root / (instance or ""))))
    is_question = record.kind == "question"
    kind = "hold_wip" if _suspend_cause(state) and not is_question else record.kind
    integration_branch = record.integration_branch or current.get("integration_branch") or cfg.integration_branch
    branch = None if is_question else record.branch
    from kankan import integrate  # integrate imports this module
    options = {item: checklists.option(card, item, settings) for item in checklists.WORKFLOW_ITEMS}
    doc_globs = list(settings.get("doc_globs"))
    found_policy = integrate.card_policy(project, card, branch, integration_branch, settings)
    verify = integrate.verify_required(found_policy, settings.get("test_command"))
    workflow: dict[str, Any] = {
        "tests": integrate.phase_tests(phase, found_policy, verify, options[integrate.SKIP_FOCUSED]),
        "skip_focused_tests": options[integrate.SKIP_FOCUSED],
        "verify": verify,
        "teamreview": phase in ("analysis", "impl") and not is_question and not options.get(
            messages.TEAMREVIEW_SKIP_OPTION.format(phase=messages.PHASE_NAMES[phase]), False),
    }
    enabled = partners_enabled(current, phase, record.kind, options)
    workflow["partners"] = bool(enabled)
    from kankan import suitewarden
    test_ticket: Optional[dict[str, Any]] = None
    workflow["suite_warden"] = phase in PARTNER_PHASES and not is_question and suitewarden.enabled(project)
    if phase in PARTNER_PHASES and not is_question and instance and current.get("id"):
        test_ticket = suitewarden.task_ticket(project.paths, instance, str(current["id"]))
    step: Optional[str] = None
    progress = analysis.Progress.from_dict(record.analysis)
    if phase == "analysis":
        step = progress.step
        analysis_options = unheld.options(project, card)
        selected = analysis.selection(progress, analysis_options)
        workflow["analysis"] = {
            "selected": selected,
            "approval_needed": [a for a in selected
                                if not progress.auto.get(a, analysis_options.get(analysis.AUTO_ITEMS[a], False))]}
    elif phase == "impl":
        if not is_question:  # review-skip T§4: read from the main checkout at each `kankan task`
            workflow["skip_objections"] = [rule.as_json() for rule in settings.get("skip_objections_when")]
            from kankan import reviewloop  # reviewloop imports partners
            workflow["teamreview_rounds"] = reviewloop.max_rounds(record) if workflow["teamreview"] else None
        step = plan_step(record)
        workflow["revised_plan_approval"] = step is not None and not (record.plan or {}).get("revised_approved") \
            and not options.get(AUTO_REVISED_PLAN, False)
    if is_question:
        desc, instructions, problems = card.desc, None, None
    else:
        harnesses, types = cardsections_feedback.targets(project)
        parsed = cardsections.parse(card.desc, harnesses, types, cardsections_feedback.named(project))
        desc = parsed.spec
        if parsed.valid:
            instructions = cardsections.for_instance(parsed, phase, str(current.get("type") or ""))
            problems = None
        else:
            instructions, problems = None, cardsections.problems_text(parsed.problems)
    from kankan import normalization_reset
    boundary = normalization_reset.historical_boundary(project.refs, card.id)
    comments = thread(project, comments_raw, historical_before=boundary)
    active_comments = [comment for comment in comments if not comment.get("historical")]
    inputs = attachments.for_task(project, card, still_held or (lambda: attachments.Hold.HELD)) if downloads \
        else attachments.cached_entries(project, card)
    ilabel = record.integration_branch if record.integration_branch and record.integration_branch != \
        cfg.integration_branch else None
    data: dict[str, Any] = {
        "task_id": current.get("id"), "phase": phase, "kind": kind,
        **({"step": step} if step is not None else {}),
        "workflow": workflow,
        "test_ticket": test_ticket,
        "card_id": card.id, "short": card.short, "title": fastpoll_titles.effective_title(project, card), "url": card.url,
        "desc": desc, "card_instructions": instructions, "card_instructions_error": problems,
        "checklist": [{"checklist": name, "name": item.name.strip(), "ticked": item.state == "complete"}
                      for name in (checklists.WORKFLOW, checklists.USER_COMMANDS)
                      for item in checklists.items(card, name)],
        "files": [{"artifact": artifact, "path": file.get("path"), "commit": file.get("commit"),
                   "approved": bool(progress.approved.get(artifact))}
                  for artifact, file in progress.files.items()],
        "reviews": _reviews(project, card, inputs, active_comments, boundary),
        "review_cycle": record.review_cycle, "test_failures": record.test_failures,
        "implementer_type": _implementer_type(project, card, record),
        "handoff": _handoff([comment for comment in comments_raw if comment.date > boundary], record),
        "merge_request": ({"source": record.merge_request.get("source"), "commit": record.merge_request.get("commit")}
                          if record.kind == "merge_request" and record.merge_request else None),
        "branch": branch, "worktree": str(worktree), "integration_branch": integration_branch,
        "integration_context": integration_context(project.paths.repo, ilabel, cfg.integration_branch,
                                                   str(settings.get("spec_dir")), str(settings.get("plan_dir")))
        if ilabel else None,
        "dirty_files": worktrees.dirty_files(worktree) if (worktree / ".git").exists() else [],
        "resumed": bool(current.get("resumed")),
        "hold": cfg.labels["hold"] in card.label_ids,
        "doc_globs": doc_globs, "docs_only": found_policy == "docs_only",
        "no_changes": found_policy == "no_changes",
        "attachments": inputs,
        "comments": comments,
        "instructions": _instructions(phase, kind, branch, integration_branch, project.paths.repo),
        "_policy": found_policy,
        "_verify": verify,
        "_partners_enabled": enabled,
    }
    if is_question:
        from kankan import qa
        fresh_inputs = qa.new_flags(project, record.conversation)
        for entry in comments:
            entry["new"] = entry["id"] in fresh_inputs.comments
        for entry in inputs:
            entry["new"] = entry.get("id") in fresh_inputs.attachments
        data.update(turn=current.get("turn"), integration=current.get("integration"),
                    question_label_removed=bool(current.get("question_label_removed")))
    return data


def task_text(data: Mapping[str, Any]) -> str:
    """``kankan task`` without ``--json``: the task as readable text."""
    lines = [f"Task {data.get('task_id')}: {data.get('phase')} of a {data.get('kind')} card"
             + (f", step {data['step']}" if data.get("step") else ""),
             f"Card {data.get('short')}: {data.get('title')} ({data.get('url')})",
             f"Branch: {data.get('branch') or '-'} (integration branch {data.get('integration_branch')})",
             f"Worktree: {data.get('worktree')}",
             f"Workflow: {data.get('workflow')}",
             *([messages.SUITE_TASK_LINE.format(text=f"{data['test_ticket']['ticket']} {data['test_ticket']['state']}")]
               if data.get("test_ticket") else []),
             f"Next: {data.get('instructions')}", "", "Specification:", str(data.get("desc") or "").rstrip()]
    if data.get("card_instructions"):
        lines += ["", "Card instructions:", str(data["card_instructions"])]
    if data.get("card_instructions_error"):
        lines += ["", f"Card instructions invalid: {data['card_instructions_error']}"]
    for entry in data.get("files") or []:
        lines.append(f"File {entry['artifact']}: {entry['path']} ({'approved' if entry['approved'] else 'pending'})")
    for entry in data.get("attachments") or []:
        lines.append(f"Attachment {entry['name']}: {entry.get('path') or entry.get('url') or entry.get('message')} "
                     f"[{entry['status']}]")
    for comment in data.get("comments") or []:
        lines += ["", f"{comment['author']} ({comment['date']}, {comment['role']}):", comment["text"]]
    return "\n".join(lines)


__all__ = ["COMMANDS", "AgentContext", "Command", "answer", "changes", "check_code", "check_code_first", "context", "done",
           "done_form", "fail", "handoff", "integration_context", "make_task", "note", "question", "require",
           "run_as_launcher", "task", "task_data", "task_text", "thread", "yield_"]
