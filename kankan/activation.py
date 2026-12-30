"""The activation of an assignment by its instance's launcher (agents technical §6.4), and the releases a launcher
makes of a card it activated (agents technical §5.5, §5.6).

The dispatcher reserves a card for an instance (record ``held=assigned``, ``holder``, ``holder_type``,
``assignment``); the instance's launcher finds it through its ``assignment_hint`` or by listing the records
(``assigned_to``), then ``activate`` does the rest: before the project lock the reads that need Trello beyond the card
(the cycle's context, the card's dependencies) and the worktree; under the lock one live read of the card, the
eligibility rules 2 to 10 (workflow technical §5.4) with the reservation itself discounted, the agent items and
the implementer label against ``holder_type``, the card's preparation (branch, review head, conversation) and the
transaction ``Verify`` own instance ref + ``Update`` record ``held=active`` with the lease's session, the instance state
naming the task written just before it; after the lock the members, the agent type label and the claim comment. A
failed recheck gives the reservation back with ``dispatcher.release_unsent``, the only release that clears the
``claim_order`` it gave.

The project lock is never held across a Trello read other than the card's live read, a wait for an agent or a
process kill (``instances.occupy`` is never called here)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

from kankan import gitutil, normalization_reset
from kankan.boardreader import LIVE
from kankan.config import check_registry, project_lock
from kankan.errors import KankanError, Status
from kankan.refstore import Update, card_ref, instance_ref
from kankan.trello import Card, Snapshot
from kankan import (boardsettings, cards, deps, dirtyworktree, dispatcher, forcestart, ibranches, instancestate, labels, messages,
                    notify, qa, tune, workflow, worktrees)
from kankan.cards import Record
from kankan.instances import Lease, parse_name
from kankan.adapters import adapter_types, named_catalog, optional_harness
from kankan.model_catalog import parse_type

if TYPE_CHECKING:
    from kankan.project import Project

HOLDER_FIELDS: dict[str, Any] = {"holder": None, "assignment": None, "held": None, "session": None,
                                 "holder_type": None}
REVIEW_NAME = re.compile(r"^review_(\d+)\.md$")


def task_prompt(phase: str) -> str:
    """The task prompt of ``phase`` (agents technical §5.5): "Run the current kankan task (<phase skill> skill).";
    a question card is answered with the implementation skill."""
    return messages.TASK_PROMPT.format(skill=tune.PHASE_SKILLS[phase][0])


def task_id(assignment: str, restarts: int = 0) -> str:
    """The task's ID (skills technical §6): its assignment plus a counter of the launcher's restarts during it."""
    return f"{assignment}-{restarts}"


@dataclass
class Failure:
    """A preparation that cannot be done: the card gets `Error` (``cause``) with ``comment`` after the lock."""
    cause: str
    comment: str


@dataclass
class Activated:
    """An activated task: ``task`` as written to the instance state, ``record`` the record written;
    ``set_implementer`` when this activation set the record's ``implementer_type`` (only then is the implementer
    label added in Implementation, workflow T§8.1; the other phases' labels are phase-labels T§2); ``pending`` the
    after-lock steps a Trello failure left to retry."""
    task: dict[str, Any]
    record: Record
    claim: Optional[str] = None
    notes: list[str] = field(default_factory=list)
    set_implementer: bool = False
    pending: list[str] = field(default_factory=list)


# The key of ``prepare``'s result holding the task's fields of a question card (its checkout), not the record's.
TASK_FIELDS = "_task"


# The steps after the activation's transaction, in this order (the members before the claim comment, notifications
# F§3); the task's ``after_lock`` lists those still to do (``label``: the agent type label of the task's phase;
# ``force_start``: the deletion of the `Force start` item, force-start T§5, listed only when the card has it).
AFTER_LOCK_STEPS = ("members", "label", "claim", "force_start")


def assigned_to(project: Project, instance: str, held: tuple[str, ...] = ("assigned",)) -> list[Record]:
    """The records naming ``instance`` as holder with ``held`` in ``held`` (the idle launcher's scan, agents T§6.4:
    an assignment whose hint was lost to a dispatcher crash is still found), oldest first. One ``for-each-ref``."""
    found = []
    for value in cards.parse_records(project).values():
        if isinstance(value, KankanError):
            continue
        try:
            record = Record.from_blob(value.meta)
        except KankanError:
            continue
        if record.holder == instance and record.held in held:
            found.append(record)
    return sorted(found, key=lambda record: (record.updated, record.card))


def _mine(record: Optional[Record], instance: str, assignment: str) -> bool:
    return record is not None and record.holder == instance and record.assignment == assignment \
        and record.held == "assigned" and record.target_list is None


def _read(project: Project, card_id: str) -> tuple[Any, Optional[Record]]:
    value = project.refs.read(card_ref(card_id))
    if value is None:
        return None, None
    try:
        return value, Record.from_blob(value.meta)
    except KankanError:
        return value, None


def type_match(card: Card, record: Record, phase: str, ctx: workflow.Context) -> Optional[str]:
    """The agent items and the implementer label against the record's ``holder_type`` (agents T§6.4): None when
    they allow it, else the waiting reason (``workflow agents conflict``)."""
    holder_type = record.holder_type or ""
    if not all(item.accepts(holder_type) for item in workflow.agent_items(card, phase)):
        return dispatcher.CONFLICT
    if phase == "impl" and ctx.kind(card, record) != "question":
        labelled = dispatcher.label_types(card, ctx)
        if len(labelled) > 1 or (labelled and labelled[0].name != holder_type):
            return dispatcher.CONFLICT
    return None


def recheck(card: Card, record: Record, phase: str, ctx: workflow.Context) -> Optional[str]:
    """Rules 2 to 10 of workflow T§5.4 (rule 8 without the activating instance's own worktree) with the reservation
    discounted, then the type match: None when the card may still be activated, else the reason."""
    unheld = record.evolve(**HOLDER_FIELDS)
    reason = workflow.eligibility(card, unheld, phase, ctx.snapshot, ctx)
    if reason != workflow.ELIGIBLE:
        return reason
    return type_match(card, record, phase, ctx)


# ---------------------------------------------------------------------- preparation (workflow T§15.4, §17)

def _free_branch(project: Project, branch: str, mine: Path, short: str) -> Optional[Failure]:
    """The card branch checked out in another worktree is freed (workflow T§17): the card's own clean
    ``<worktree_root>/blocked-<short>`` worktree without a merge is removed, another clean worktree (a released dead
    holder's) is detached; one with uncommitted changes or a merge in progress is `Error` (cause
    ``branch_elsewhere``)."""
    own_blocked = (project.paths.worktree_root / f"blocked-{short}").resolve()
    for path in worktrees.branch_checked_out(project.paths.repo, branch):
        if path.resolve() == mine.resolve():
            continue
        if worktrees.merge_in_progress(path) or worktrees.dirty_files(path):
            return Failure("branch_elsewhere", messages.ACTIVATION_BRANCH_ELSEWHERE.format(branch=branch, path=path))
        if path.resolve() == own_blocked:
            worktrees.remove_if_clean(project.paths.repo, path)
        else:
            worktrees.detach(path)
        project.log("branch_freed", branch=branch, worktree=str(path))
    return None


def _integration_branch(project: Project, lease: Lease, label: Optional[str]) -> None:
    """The labelled integration branch, created, recreated or reopened when the card branch is created (workflow
    T§15.4), in transactions verifying the lease."""
    if label is None:
        return
    store, cfg = project.refs, project.cfg
    default_tip = gitutil.rev(project.paths.repo, f"refs/heads/{cfg.integration_branch}")
    if default_tip is None:
        raise KankanError(Status.NEEDS_RECONCILIATION,
                          messages.INTEGRATION_BRANCH_MISSING.format(branch=cfg.integration_branch))
    verify = cards._verify(lease.actor())
    exists = gitutil.rev(project.paths.repo, f"refs/heads/{label}") is not None
    owned = label in ibranches.owned(store)
    if not exists and not owned:
        ibranches.create(store, label, default_tip, verify)
    elif not exists:
        ibranches.recreate(store, label, default_tip, verify)
    else:
        ibranches.reopen(store, label, cfg.integration_branch, verify)


def prepare(project: Project, lease: Lease, card: Card, record: Record, worktree: Path,
            label_names: list[str]) -> dict[str, Any] | Failure:
    """The record changes of the card's preparation, the caller holding the project lock: the card branch (created at
    the tip of its integration branch when the record has none, workflow T§17) checked out in the worktree, its
    integration branch and label snapshot; the review head in review; a conversation for a question card (whose
    checkout is the question card's own, workflow T§11)."""
    cfg = project.cfg
    if not worktrees.registered_linked(project.paths.repo, worktree):
        return Failure("worktree", messages.INSTANCE_WORKTREE_UNREGISTERED.format(path=worktree))
    label, problems = ibranches.label_branch(label_names, record, default=cfg.integration_branch,
                                             user=cfg.user_branch, store=project.refs)
    if problems:
        return Failure("integration_label", "; ".join(problems))
    if record.kind == "question":
        # workflow T§11.1-§11.2: a new conversation, and the checkout of the tip of the card's integration branch
        # (created or reopened first for a labelled card), reset for every question card
        _integration_branch(project, lease, label)
        base = label or cfg.integration_branch
        commit = qa.checkout(project, lease.instance, record, base)
        # limit-reassign T§5: the new turn takes over from a reassigned question's marker
        # limit-reassign T§5: a reassigned question's marker stays on the card until its first turn takes over
        return {"conversation": qa.new_conversation(project, record),
                TASK_FIELDS: {"integration": commit, "reflog": worktrees.reflog_length(worktree),
                              "integration_branch": base}}
    changes: dict[str, Any] = {}
    branch = record.branch
    if branch is None:
        found = worktrees.find_branches(project.paths.repo, card.short)
        if len(found) > 1:
            return Failure("branches", messages.ACTIVATION_BRANCHES.format(branches=", ".join(found)))
        dirty = _dirty_elsewhere(worktree, found[0] if found else None, messages.ACTIVATION_WORKTREE_DIRTY)
        if dirty is not None:
            return dirty  # before the branch is created (workflow T§17, §19.3)
        base = label or cfg.integration_branch
        if record.kind == "merge_request":
            # workflow T§14 step 4: the target recorded at creation, or the one the card's machine line names when
            # the record lacks it (one the dispatcher created after a `merge-request` stopped early); a label
            # changed since is `Error` by the label rule (T§15.3), never a merge into another branch
            request = record.merge_request or workflow.parse_request(card.desc)
            expected = record.integration_branch or (request or {}).get("target")
            if expected is not None and base != expected:
                return Failure("integration_label", messages.ACTIVATION_MR_TARGET.format(
                    target=expected, base=base))
            if record.merge_request is None and request is not None:
                changes["merge_request"] = request
            if record.label_snapshot is None:  # a record the dispatcher created: the labels it is created with
                changes["label_snapshot"] = sorted(ibranches.integration_labels(label_names))
        _integration_branch(project, lease, label)  # a merge request's target created or reopened (T§15.4)
        branch = worktrees.prepare_branch(project.paths.repo, card.short, base)
        changes.update(branch=branch, integration_branch=base)
        if record.kind != "merge_request":  # a merge request keeps the snapshot recorded at its creation
            changes.update(label_snapshot=sorted(ibranches.integration_labels(label_names)))
    elif gitutil.rev(project.paths.repo, f"refs/heads/{branch}") is None:
        return Failure("branch_missing", messages.ACTIVATION_BRANCH_MISSING.format(branch=branch))
    else:
        dirty = _dirty_elsewhere(worktree, branch, messages.ACTIVATION_WORKTREE_DIRTY)
        if dirty is not None:
            return dirty
    failure = _free_branch(project, branch, worktree, record.short)
    if failure is not None:
        return failure
    # Persist this before attaching any writable branch, including during make-task conversion.
    instancestate.update_state(project.paths, lease.instance, lambda state: setattr(state, "question_checkout", False))
    worktrees.checkout(worktree, branch)
    return changes


def _dirty_elsewhere(worktree: Path, branch: Optional[str], text: str) -> Optional[Failure]:
    """Workflow T§19.3: a worktree with uncommitted changes on another branch than ``branch`` is never checked out
    over: `Error` (cause ``worktree``, status ``needs_reconciliation``) naming its branch and files."""
    current = worktrees.current_branch(worktree)
    if branch is not None and current == branch:
        return None
    dirty = worktrees.dirty_files(worktree)
    if not dirty:
        return None
    files = ", ".join(f"`{name}`" for name in dirty[:10]) + (f" and {len(dirty) - 10} more" if len(dirty) > 10 else "")
    return Failure("worktree", text.format(path=worktree, current=f"`{current}`" if current else "a detached HEAD",
                                           files=files, branch=branch or "?"))


def resume_worktree(project: Project, record: Record, worktree: Path) -> Optional[Failure]:
    """Workflow T§19.3, a launcher resuming a card it holds: the worktree on the card branch is kept as it is; a
    clean worktree on another branch gets the card branch (freed elsewhere first); a dirty one on another branch is a
    ``Failure`` (cause ``worktree``), as is a card branch that no longer exists. Under the project lock."""
    branch = record.branch
    if not worktrees.registered_linked(project.paths.repo, worktree):
        return Failure("worktree", messages.INSTANCE_WORKTREE_UNREGISTERED.format(path=worktree))
    if record.kind == "question" or not branch or worktrees.current_branch(worktree) == branch:
        return None
    with project_lock(project.paths):
        if gitutil.rev(project.paths.repo, f"refs/heads/{branch}") is None:
            return Failure("branch_missing", messages.ACTIVATION_BRANCH_MISSING.format(branch=branch))
        failure = _dirty_elsewhere(worktree, branch, messages.RESUME_WORKTREE_DIRTY) \
            or _free_branch(project, branch, worktree, record.short)
        if failure is not None:
            return failure
        worktrees.checkout(worktree, branch)
    project.log("resume_checkout", card=record.card, branch=branch, worktree=str(worktree))
    return None


# ---------------------------------------------------------------------- activation (agents T§6.4)

def _context(project: Project) -> workflow.Context:
    snapshot = project.board.snapshot(LIVE)
    check_registry(project.cfg, snapshot.desc)
    dispatcher.check_lists(project, snapshot)
    return dispatcher.context(project, snapshot)


def highest_review(project: Project, card: Card) -> int:
    """The highest numbered report uploaded by kankan, or zero when there is none."""
    member = notify.kankan_member_id(project)
    highest = 0
    for attachment in card.attachment_items:
        if not attachment.is_upload or attachment.member_id != member:
            continue
        for name in (attachment.file_name, attachment.name):
            match = REVIEW_NAME.fullmatch(name or "")
            if match:
                highest = max(highest, int(match.group(1)))
    return highest


def activate(project: Project, lease: Lease, card_id: str, assignment: str,
             store: Optional[instancestate.Store] = None, *, restarts: int = 0) -> Optional[Activated]:
    """Activate the assignment ``assignment`` of ``card_id`` to the lease's instance (agents T§6.4): None when the
    record no longer holds it (nothing to do) or when the card was given back (``release_unsent``): rules 2 to 10 no
    longer pass, including rule 8, the card branch, which the dispatcher reports on the card; or a preparation that
    cannot be done, which leaves the card's labels alone (a dirty worktree is the instance's block,
    ``dirtyworktree``). The instance state names the task before the record says ``held=active``."""
    instance = lease.instance
    value, record = _read(project, card_id)
    if record is None or not _mine(record, instance, assignment):
        project.log("activation_gone", instance=instance, card=card_id, assignment=assignment)
        return None
    phase = record.stage
    pre = project.board.card(card_id, LIVE)
    list_id = project.cfg.lists.get(phase)
    if pre is None or pre.closed or pre.list_id != list_id:
        _give_back(project, lease, card_id, assignment, "moved")
        return None
    ctx = _context(project)
    source = ctx.dependency_input(pre, record)
    status = ctx.dependency(pre, refresh=True) if phase == "impl" else deps.DepStatus()
    worktree = instancestate_worktree(project, instance)
    ctx = replace(dispatcher._fresh_context(project, ctx, pre, {card_id: status}), own_worktree=worktree)
    early = recheck(pre, record, phase, ctx)  # also reads, outside the lock, the comments an approval may need
    if early is not None:
        _give_back(project, lease, card_id, assignment, early)
        return None
    if phase == "review" and not project.cfg.kankan_member_id:
        notify.kankan_member_id(project)  # Resolve the account before taking the project lock.
    failure: Optional[Failure] = None
    with project_lock(project.paths):
        if normalization_reset.gated(project.refs, card_id):
            return None
        fresh = project.board.card(card_id, LIVE)
        value, record = _read(project, card_id)
        if record is None or value is None or not _mine(record, instance, assignment):
            return None
        if fresh is None or fresh.closed or fresh.list_id != list_id:
            reason: Optional[str] = "moved"
        else:
            fresh_ctx = replace(dispatcher._fresh_context(project, ctx, fresh, {card_id: status}),
                                own_worktree=worktree)
            if fresh_ctx.dependency_input(fresh, record) != source:
                reason = "dependency_inputs_changed"
            else:
                model, unverified = _verified_model(project, record, fresh_ctx)
                reason = recheck(fresh, record, phase, fresh_ctx) or unverified
        if reason is not None:
            _give_back(project, lease, card_id, assignment, reason)
            return None
        assert fresh is not None
        if record.kind != "question" and dirtyworktree.disposable_question(project, instance):
            # workflow T§11.2: what the last question conversation left in the worktree is discarded
            worktrees.reset_detached(worktree, "HEAD")
            project.log("question_checkout_discarded", instance=instance, card=card_id)
        prepared = prepare(project, lease, fresh, record, worktree, ctx.label_names(fresh))
        if isinstance(prepared, Failure):
            failure = prepared
        else:
            changes = dict(prepared)
            task_fields = changes.pop(TASK_FIELDS, {})
            set_implementer = phase == "impl" and record.kind == "task" and record.implementer_type is None \
                and bool(record.holder_type)
            if set_implementer:
                changes["implementer_type"] = record.holder_type
            if phase == "review":
                changes["review_seq"] = max(record.review_seq, highest_review(project, fresh))
            new = record.evolve(held="active", session=lease.session, cause=None, **changes)
            extra: dict[str, Any] = {"integration_branch": new.integration_branch or project.cfg.integration_branch}
            if phase == "review" and new.branch:  # workflow T§9: the card branch tip at activation
                extra["review_head"] = gitutil.rev(project.paths.repo, f"refs/heads/{new.branch}")
            ident = task_id(assignment, restarts)
            labelled = set_implementer or (phase != "impl" and record.kind != "question")  # phase-labels T§2
            steps = [step for step in AFTER_LOCK_STEPS if (step != "label" or labelled)
                     and (step != "force_start" or forcestart.present(fresh))]
            task = {"id": ident, "card": card_id, "short": record.short, "phase": phase,
                    "kind": record.kind, "assignment": assignment, "branch": new.branch,
                    "worktree": str(worktree), "type": record.holder_type, "after_lock": steps,
                    "model": model, **extra}
            if new.kind == "question":
                task.update(conversation=new.conversation, turn=None, **task_fields)

            def put(state: instancestate.InstanceState) -> None:
                state.task = task
                state.assignment_hint = None
                state.signal = None
                state.launcher_state, state.state = "working", "working"
                state.task_activity = None
                state.delivery = None
                state.question_checkout = record.kind == "question"
                state.worktree_blocked = None
                # workflow T§10: the integration counters and records are the task's
                state.main_moved_count = 0
                state.policy_seen, state.verify_seen, state.synced_with = None, None, None
                state.verifications = {}
            started = normalization_reset.started_op(project.refs, card_id, fresh.board_id, fresh.short)
            instancestate.update_state(project.paths, instance, put)
            oid = project.refs.write_blob(new.to_dict())
            if not project.refs.transaction([*cards._verify(lease.actor()), Update(card_ref(card_id), oid, value.oid),
                                             started]):
                instancestate.update_state(project.paths, instance, _forget_task(ident))
                project.log("activation_failed", instance=instance, card=card_id, status="already_claimed")
                return None
            project.log("activated", instance=instance, card=card_id, assignment=assignment, phase=phase)
    if failure is not None:
        # nothing on the card: a branch condition is rule 8, reported by the dispatcher once per condition (workflow
        # T§5.4); a dirty worktree is this instance's block (``dirtyworktree``), which its launcher reports
        release = dispatcher.release_unsent(project, lease.actor(), card_id, assignment)
        project.log("activation_refused", instance=instance, card=card_id, cause=failure.cause, released=release,
                    status=Status.NEEDS_RECONCILIATION.value)
        return None
    activated = Activated(task=task, record=new, set_implementer=set_implementer)
    after_lock(project, lease, activated)
    return activated


def instancestate_worktree(project: Project, instance: str) -> Path:
    from kankan import instances
    return instances.ensure_worktree(project, instance)


def _forget_task(task_id_: str) -> Any:
    def forget(state: instancestate.InstanceState) -> None:
        if state.task and state.task.get("id") == task_id_:
            state.task = None
            state.launcher_state, state.state = "idle", "idle"
    return forget


def _give_back(project: Project, lease: Lease, card_id: str, assignment: str, reason: str) -> None:
    released = dispatcher.release_unsent(project, lease.actor(), card_id, assignment)
    project.log("activation_released", instance=lease.instance, card=card_id, assignment=assignment, reason=reason,
                released=released)


def _verified_model(project: Project, record: Record, ctx: workflow.Context) -> tuple[Optional[str], Optional[str]]:
    """devin-harness T§5: the model UID the holder's type names at activation, kept in the task so that the agent
    restarts with it while the task lasts, even when the Devin list renames or remaps the type meanwhile; and None, or
    ``not verified`` when that model is a Devin one that has not passed its model check: a Devin list entry pointed
    the name at another model after the reservation, and the card goes back until the new model is checked. Another
    harness's names always mean the model checked at the reservation."""
    try:
        adapters = boardsettings.adapters_for(project)
        agent_type = parse_type(record.holder_type or "", adapters)
    except KankanError:
        # a Devin type that no longer resolves (or a Devin list made invalid) names no checked model
        return None, dispatcher.NOT_VERIFIED if optional_harness((record.holder_type or "").split("-", 1)[0]) else None
    adapter = adapters.get(agent_type.harness)
    if adapter is not None and named_catalog(adapter) and ctx.check(agent_type) != "ok":
        return agent_type.model, dispatcher.NOT_VERIFIED
    return agent_type.model, None


def claim_text(project: Project, instance: str, record: Record) -> str:
    """The claim comment (workflow T§20.2), with the skills note when the phase's skills are overridden or
    extended."""
    phase = record.stage
    verb = messages.CLAIM_VERBS["question" if record.kind == "question" else phase]
    harness = parse_name(instance)[1]
    try:
        agent_type = parse_type(record.holder_type or "", boardsettings.adapters_for(project))
        model, effort = agent_type.display or agent_type.model, agent_type.effort
    except KankanError:
        model, effort = record.holder_type or "?", "?"
    fields = dict(instance=instance, verb=verb, harness=harness, model=model, effort=effort, branch=record.branch)
    text = (messages.CLAIM if record.branch else messages.CLAIM_NO_BRANCH).format(**fields)
    try:
        note = tune.claim_note(project.main_checkout, phase)
    except ValueError:
        note = ""
    return f"{text} {note}" if note else text


def _agent_type_label(project: Project, name: str, holder_type: str, snap: Snapshot) -> str:
    """The ID of the board label ``name``, created on demand with the colour of ``holder_type``'s harness."""
    color: Optional[str] = None
    if not any(label.name == name for label in snap.labels.values()):
        try:
            color = boardsettings.adapters_for(project)[holder_type.split("-", 1)[0]].label_color or None
        except KeyError:
            pass
    return labels.find_or_create_label(project, name, color, snap)


def implementer_label(project: Project, card_id: str, holder_type: str, *, snapshot: Snapshot | None = None) -> None:
    """The implementer label (workflow T§8.1): the board label ``impl: <type>``, created on demand with the harness's
    colour, added to the card. Migration supplies the live snapshot whose binding it checked."""
    snap = snapshot if snapshot is not None else project.board.snapshot(LIVE)
    label_id = _agent_type_label(project, labels.implementer_label_name(holder_type), holder_type, snap)
    card = project.board.card(card_id, LIVE)
    if card is not None and label_id not in card.label_ids:
        project.trello.add_label(card_id, label_id)


def phase_label(project: Project, card_id: str, phase: str, holder_type: str) -> None:
    """The agent type label of a phase other than Implementation (phase-labels T§2): the card gets the label of
    ``holder_type``, then loses the other labels of that phase, so a failure in between leaves two labels, never none.
    The same type again writes nothing; a card no longer on the board is left alone."""
    snap = project.board.snapshot(LIVE)
    card = snap.cards.get(card_id)
    if card is None:
        return
    harnesses = adapter_types(project.main_checkout, installed_only=False)
    current = [snap.labels[label_id] for label_id in card.label_ids if label_id in snap.labels
               and labels.is_agent_label(snap.labels[label_id].name, harnesses, phase)]
    name = labels.agent_label_name(phase, holder_type)
    if not any(label.name == name for label in current):
        project.trello.add_label(card_id, _agent_type_label(project, name, holder_type, snap))
    for label in current:
        if label.name != name:
            project.trello.remove_label(card_id, label.id)


def after_lock(project: Project, lease: Lease, activated: Activated) -> None:
    """After the activation's transaction (agents T§6.4): the steps of the task's ``after_lock`` list (``finish``).
    A Trello failure never undoes the activation: the failed steps stay listed, and the launcher retries them at its
    board checks and after a restart."""
    activated.pending = finish(project, lease, activated.record, activated.task, activated)


def finish(project: Project, lease: Lease, record: Record, task: dict[str, Any],
           activated: Optional[Activated] = None) -> list[str]:
    """Run the after-lock steps still listed in ``task["after_lock"]``, each on its own: ``members`` (the card's
    members, workflow F§14.1, before its first comment, so a failed ``members`` postpones ``claim``), ``label``
    (the agent type label of the task's phase: in Implementation the implementer label, listed only when the activation
    set ``implementer_type``, so that a label the user removed later is never added again, workflow T§8.1; in the other
    phases ``phase_label``, listed for every task and merge request card, phase-labels T§2), ``claim`` (the claim
    comment, op-id ``claim-<assignment>``, idempotent) and ``force_start`` (force-start T§5, independent of ``claim``).
    The steps left are written back to the task (here and in the instance state) and returned."""
    with project_lock(project.paths):
        _, current = _read(project, record.card)
        if (normalization_reset.gated(project.refs, record.card) or current is None
                or current.assignment != record.assignment or current.session != lease.session):
            return []
        return _finish_bound(project, lease, record, task, activated)


def _finish_bound(project: Project, lease: Lease, record: Record, task: dict[str, Any],
                  activated: Optional[Activated]) -> list[str]:
    pending = [step for step in task.get("after_lock") or [] if step in AFTER_LOCK_STEPS]
    done: list[str] = []
    for step in pending:
        if step == "claim" and "members" in pending and "members" not in done:
            continue
        try:
            if step == "members":
                notify.ensure_members(project, record.card)
            elif step == "label" and record.holder_type:
                if task.get("phase") == "impl":
                    implementer_label(project, record.card, record.holder_type)
                else:
                    phase_label(project, record.card, task["phase"], record.holder_type)
            elif step == "claim":
                text = claim_text(project, lease.instance, record)
                project.trello.comment_once(record.card, text, f"claim-{record.assignment}")
                if activated is not None:
                    activated.claim = text
            elif step == "force_start":
                forcestart.clear(project, record.card)
        except KankanError as err:
            project.log("after_lock_failed", instance=lease.instance, card=record.card, step=step,
                        status=err.status.value, error=err.message)
            continue
        done.append(step)
    remaining = [step for step in pending if step not in done]
    if remaining != list(task.get("after_lock") or []):
        task["after_lock"] = remaining
        ident = task.get("id")

        def put(state: instancestate.InstanceState) -> None:
            if state.task and state.task.get("id") == ident:
                state.task["after_lock"] = remaining
        instancestate.update_state(project.paths, lease.instance, put)
    return remaining


# ---------------------------------------------------------------------- releases after activation (agents T§5.5, §5.6)

def release_active(project: Project, lease: Lease, card_id: str, reason: str, *, detach: bool = True,
                   unsent: bool = False) -> bool:
    """Give back a card this instance activated, where it is (the record's holder fields cleared, stage and list
    unchanged): for the direct release of a ``waitinguser`` holder (a question card, or a task card with a clean
    worktree), which keeps ``claim_order``, and with ``unsent`` for a task whose prompt was never delivered (a stop or
    a user's change between the activation and the prompt, agents T§5.5), which gives the card back unstarted like
    ``dispatcher.release_unsent``: ``claim_order`` is cleared when this assignment gave it (workflow T§12.1). Under
    the project lock, the record must still name this instance and session; the worktree is detached first when it
    is clean. The transaction verifies the instance ref. False when the record no longer names this holder, or the
    worktree is dirty (the caller then asks the agent to yield)."""
    with project_lock(project.paths):
        value, record = _read(project, card_id)
        if value is None or record is None or record.holder != lease.instance or record.session != lease.session:
            return False
        if detach and record.kind != "question":
            worktree = project.paths.worktree_root / lease.instance
            if (worktree / ".git").exists():
                if worktrees.dirty_files(worktree):
                    return False
                if record.branch and worktrees.current_branch(worktree) == record.branch:
                    worktrees.detach(worktree)
        changes = dict(HOLDER_FIELDS)
        if unsent and record.claim_assignment is not None and record.claim_assignment == record.assignment:
            changes.update(claim_order=None, claim_assignment=None)
        oid = project.refs.write_blob(record.evolve(**changes).to_dict())
        if not project.refs.transaction([*cards._verify(lease.actor()), Update(card_ref(card_id), oid, value.oid)]):
            return False
    project.log("released", instance=lease.instance, card=card_id, reason=reason, unsent=unsent)
    return True


def still_held(project: Project, lease: Lease, card_id: str) -> bool:
    """The card's record still names this instance and session as its holder."""
    _, record = _read(project, card_id)
    return record is not None and record.holder == lease.instance and record.session == lease.session


__all__ = ["Activated", "Failure", "activate", "assigned_to", "claim_text", "finish", "recheck", "release_active",
           "resume_worktree", "still_held", "task_id", "task_prompt", "type_match", "instance_ref"]
