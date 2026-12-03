"""Task choice, eligibility and preparation before involving the agent (spec §9, §11)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Set, Tuple

from kankan.boardreader import LIVE, max_age
from kankan import (boardconfig, boardsettings, cardsections, cardsections_feedback, gitutil, labels, messages, modelcheck,
                    notify, qa, worktrees)
from kankan.adapters import ModelEffort, adapter_types
from kankan.cards import (CardMeta, Phase, converge, implemented_destination, no_description, parse_refs,
                          target_list_for, transition)
from kankan.config import check_lists, check_registry, project_lock
from kankan.errors import KankanError, Status
from kankan.refstore import CARD_PREFIX, RefValue
from kankan.seats import Lease
from kankan.seatstate import load_state, update_state
from kankan.trello import Card, Snapshot

if TYPE_CHECKING:
    from kankan.seatstate import SeatState
    from kankan.config import Config
    from kankan.project import Project


@dataclass
class Claimed:
    meta: CardMeta
    moved: bool


@dataclass
class Choice:
    kind: str  # impl, review, resume_impl, resume_review, hold_yield, hold_wip, moved_yield, moved_wip
    card: Card
    ref: Optional[RefValue]

    @property
    def held_ref(self) -> RefValue:
        """ref of a choice of any kind but impl, which always has one."""
        if self.ref is None:
            raise KankanError(Status.INTERNAL_ERROR, f"choice {self.kind} of card {self.card.id} without a ref")
        return self.ref


def card_refs(project: Project) -> Dict[str, RefValue]:
    """Valid card refs by card id (malformed ones are left to reconcile)."""
    return {ref[len(CARD_PREFIX):]: value for ref, value in parse_refs(project).items()
            if isinstance(value, RefValue)}


def has_hold(project: Project, card: Card) -> bool:
    return project.cfg.label_hold in card.label_ids


def deps_satisfied(project: Project, snap: Snapshot, card: Card) -> bool:
    from kankan import deps
    try:
        return deps.dep_status(project, snap, card).ok
    except KankanError as err:
        project.log("deps_unreadable", card=card.id, error=err.message)
        return False


def _own_choices(project: Project, lease: Lease, snap: Snapshot, refs: Dict[str, RefValue]) -> List[Choice]:
    result = []
    for phase in (Phase.REVIEW.value, Phase.IMPL.value):
        for card_id, value in sorted(refs.items()):
            meta = value.meta
            if meta.get("owner") != lease.seat or meta.get("phase") != phase:
                continue
            card = snap.cards.get(card_id)
            if card is None or card.list_id not in (meta.get("target_list"), meta.get("from_list")):
                # §14.6: moved out of the seat's lists, archived or deleted by the user
                fetched = card or project.board.card(card_id, LIVE) or _gone_card(card_id, meta)
                dirty = worktrees.dirty_files(project.paths.seat_worktree(lease.seat))
                result.append(Choice("moved_wip" if dirty else "moved_yield", fetched, value))
                continue
            if card.list_id != meta.get("target_list"):
                continue  # lagging move: convergence completes it
            if has_hold(project, card):
                dirty = worktrees.dirty_files(project.paths.seat_worktree(lease.seat))
                result.append(Choice("hold_wip" if dirty else "hold_yield", card, value))
            else:
                result.append(Choice(f"resume_{phase}", card, value))
    return result


def _gone_card(card_id: str, meta: dict[str, Any]) -> Card:
    """Placeholder for a card deleted on Trello (``closed`` and no list)."""
    return Card(id=card_id, short=meta.get("short", ""), board_id="", name="", desc="", url="", list_id="",
                pos=0, label_ids=[], attachments=[], closed=True, last_activity="", )


def review_candidates(project: Project, lease: Lease, snap: Snapshot, refs: Dict[str, RefValue]) -> List[Choice]:
    implemented_lists = {sc.implemented for sc in project.cfg.work_seats().values()}
    result = []
    for card in sorted(snap.cards.values(), key=lambda c: c.pos):
        if card.list_id not in implemented_lists or has_hold(project, card):
            continue
        value = refs.get(card.id)
        if value is None:
            continue
        meta = value.meta
        if meta.get("phase") not in (Phase.IMPLEMENTED.value, Phase.PARKED.value) or not meta.get("implementer"):
            continue
        if meta.get("implementer_type") == lease.type:
            continue
        result.append(Choice("review", card, value))
    return result


def backlog_candidates(project: Project, snap: Snapshot, refs: Dict[str, RefValue]) -> List[Choice]:
    result = []
    for card in sorted(snap.cards.values(), key=lambda c: c.pos):
        if card.list_id != project.cfg.backlog or has_hold(project, card):
            continue
        value = refs.get(card.id)
        if value is not None and value.meta.get("phase") != Phase.PARKED.value:
            continue
        if no_description(card) and not _handoff_fields(value):
            continue
        if not deps_satisfied(project, snap, card):
            continue
        result.append(Choice("impl", card, value))
    return result


def choose(project: Project, lease: Lease, snap: Snapshot, refs: Dict[str, RefValue], skip: Optional[Set[str]] = None
           ) -> Optional[Choice]:
    """Priority (§9.1): own work, then review, then Backlog from the top; a seat being removed takes only its own
    work (seat T§27.5)."""
    skip = skip or set()
    groups = [lambda: _own_choices(project, lease, snap, refs)]
    if not _removing(project.cfg, lease.seat):
        groups += [lambda: review_candidates(project, lease, snap, refs), lambda: backlog_candidates(project, snap, refs)]
    for group in groups:
        for choice in group():
            if choice.card.id not in skip:
                return choice
    return None


def _removing(cfg: Config, seat: str) -> bool:
    seat_cfg = cfg.seats.get(seat)
    return seat_cfg is not None and bool(seat_cfg.removing)


def _check_sections(project: Project, card: Card) -> None:
    """card instructions T§23.3: refuse a card whose agent headings are invalid; clear a fixed card's report.

    Runs inside the project lock of the claim, on the card of the claim's fresh board read."""
    types = adapter_types(project.paths)
    parsed = cardsections.parse(card.desc, types)
    if not parsed.valid:
        cardsections_feedback.record_invalid_locked(project, card, cardsections.fingerprint(card.desc, types), parsed.problems)
        raise KankanError(Status.INELIGIBLE, f"card {card.short} has invalid agent headings")
    if card.id in cardsections_feedback.load(project.paths)["cards"]:
        cardsections_feedback.clear_at_claim_locked(project, card)


def claim_impl(project: Project, lease: Lease, choice: Choice, pair: Optional[ModelEffort] = None) -> Optional[Claimed]:
    """Claim a Backlog card: branch check, ref transition, HOLD recheck, branch checkout."""
    card = choice.card
    _check_sections(project, card)
    repo = project.paths.repo
    worktree = project.paths.seat_worktree(lease.seat)
    try:
        existing = worktrees.find_branches(repo, card.short)
        if len(existing) > 1:
            raise KankanError(Status.NEEDS_RECONCILIATION, "branches", {"branches": existing})
    except KankanError as err:
        if err.status == Status.NEEDS_RECONCILIATION:
            data = err.data or {}
            labels.set_label(project, card.id, project.cfg.label_error, "branches", lease.seat,
                             comment=messages.BRANCH_CONFLICT.format(branches=", ".join(data["branches"])),
                             op_id=f"branches-{card.id}-{'-'.join(data['branches'])}")
            raise KankanError(Status.INELIGIBLE, f"card {card.short} has more than one branch")
        raise
    if worktrees.dirty_files(worktree):
        raise KankanError(Status.NEEDS_RECONCILIATION, f"worktree {worktree} is not clean; cannot start a new card")
    branch = existing[0] if existing else worktrees.branch_name(card.short)
    meta = CardMeta(phase=Phase.IMPL.value, card=card.id, short=card.short, owner=lease.seat, session=lease.session,
                    implementer=lease.seat, implementer_type=lease.type, branch=branch,
                    target_list=target_list_for(project.cfg, Phase.IMPL.value, lease.seat, None),
                    **_handoff_fields(choice.ref))
    with project_lock(project.paths):
        result = transition(project, lease, card, choice.ref, meta,
                            messages.CLAIMED.format(seat=lease.seat, branch=branch) + _claim_selection(lease, pair, "implementation"))
        try:
            qa.record_remove(project.paths, card.id)  # questions T§22.2: right after the claim's transaction
        except OSError as err:  # the claim stands: a stale entry only makes reconcile report the card
            project.log("qa_record_remove_failed", card=card.id, error=str(err))
    fresh = project.board.card(card.id, LIVE)
    if fresh is not None and has_hold(project, fresh):
        park = CardMeta.from_dict(result.written.meta).evolve(phase=Phase.PARKED.value, owner=None, cause="yield",
                                                           target_list=project.cfg.backlog)
        transition(project, lease, card, result.ref, park, messages.HOLD_AFTER_CLAIM)
        return None
    branch = worktrees.prepare_branch(repo, card.short, project.cfg.integration_branch)
    worktrees.checkout(worktree, branch)
    return Claimed(CardMeta.from_dict(result.written.meta), result.moved)


def _handoff_fields(value: Optional[RefValue]) -> dict[str, Any]:
    """questions T§22.7: a claim from a parked ref carrying a handoff keeps its summary's comment IDs and its
    conversation, so ``task`` gives the same handoff after a restart."""
    meta = value.meta if value is not None else {}
    if meta.get("phase") != Phase.PARKED.value or not meta.get("handoff"):
        return {}
    return {"handoff": meta["handoff"], "conversation": meta.get("conversation")}


def _free_branch_for_review(project: Project, lease: Lease, card: Card, value: RefValue) -> None:
    """§11 start of review: a clean blocked-* worktree is removed; an unfinished merge waits; elsewhere is an error."""
    repo = project.paths.repo
    branch = value.meta.get("branch")
    where = worktrees.where_checked_out(repo, branch) if branch is not None else None
    if where is None or where.resolve() == project.paths.seat_worktree(lease.seat).resolve():
        return
    if where.name == f"blocked-{card.short}":
        if worktrees.merge_in_progress(where) or worktrees.dirty_files(where):
            project.trello.comment_once(card.id, messages.MERGE_NOT_COMPLETED.format(path=where),
                                       f"mergeopen-{value.oid}")
            raise KankanError(Status.INELIGIBLE, f"merge not completed in {where}")
        gitutil.run(repo, ["worktree", "remove", str(where)])
        project.log("blocked_worktree_removed", card=card.id, path=str(where))
        return
    labels.set_label(project, card.id, project.cfg.label_error, "branch_elsewhere", lease.seat,
                     comment=messages.BRANCH_ELSEWHERE.format(branch=branch, path=where),
                     op_id=f"elsewhere-{value.oid}")
    raise KankanError(Status.INELIGIBLE, f"branch {branch} is checked out in {where}")


def claim_review(project: Project, lease: Lease, choice: Choice, pair: Optional[ModelEffort] = None) -> Optional[Claimed]:
    """Claim a card in an Implemented list for review (§9.2, §11)."""
    card, value = choice.card, choice.held_ref
    _check_sections(project, card)
    worktree = project.paths.seat_worktree(lease.seat)
    if worktrees.dirty_files(worktree):
        raise KankanError(Status.NEEDS_RECONCILIATION, f"worktree {worktree} is not clean; cannot start a review")
    _free_branch_for_review(project, lease, card, value)
    meta = CardMeta.from_dict(value.meta).evolve(
        phase=Phase.REVIEW.value, owner=lease.seat, session=lease.session, cause=None,
        target_list=target_list_for(project.cfg, Phase.REVIEW.value, lease.seat, None))
    result = transition(project, lease, card, value, meta, messages.REVIEW_CLAIMED.format(
        seat=lease.seat, branch=meta.branch, implementer=meta.implementer) + _claim_selection(lease, pair, "review"))
    fresh = project.board.card(card.id, LIVE)
    if fresh is not None and has_hold(project, fresh):
        with project_lock(project.paths):  # seat T§27.3: the destination of this moment
            phase, target, cause = implemented_destination(project.reload_config(), meta.implementer)
            back = CardMeta.from_dict(result.written.meta).evolve(phase=phase, owner=None, session=None, cause=cause,
                                                               target_list=target)
            transition(project, lease, card, result.ref, back, messages.HOLD_AFTER_CLAIM_REVIEW
                       if phase == Phase.IMPLEMENTED.value else messages.HOLD_AFTER_CLAIM_REVIEW_BACKLOG)
        return None
    if meta.branch is None:  # a card under review always has its branch
        raise KankanError(Status.INTERNAL_ERROR, f"card {card.short} has no branch")
    worktrees.checkout(worktree, meta.branch)
    return Claimed(CardMeta.from_dict(result.written.meta), result.moved)


def _prepare_resume(project: Project, lease: Lease, choice: Choice) -> None:
    worktree = project.paths.seat_worktree(lease.seat)
    branch = choice.held_ref.meta.get("branch")
    if worktrees.current_branch(worktree) != branch:
        if worktrees.dirty_files(worktree):
            raise KankanError(Status.NEEDS_RECONCILIATION, f"worktree {worktree} is dirty and not on {branch}")
        if branch is None:  # held work always has its branch
            raise KankanError(Status.INTERNAL_ERROR, f"card {choice.card.short} has no branch")
        worktrees.checkout(worktree, branch)


def task_role(choice: Choice) -> str:
    phase = choice.ref.meta.get("phase") if choice.ref else None
    return 'review' if choice.kind in ('review', 'resume_review') or phase == 'review' else 'implementation'


def _claim_selection(lease: Lease, pair: Optional[ModelEffort], role: str) -> str:
    return messages.CLAIM_SELECTION.format(role='reviewing' if role == 'review' else 'implementing',
                                         type=lease.type, model=pair.model, effort=pair.effort) if pair else ''


def tick(project: Project, lease: Lease, *, defer_assignment: bool = False) -> Optional[dict[str, Any]]:
    """One launcher iteration without the agent: checks, convergence, choice and preparation.

    Returns the task dict stored in seat state, or None when nothing was assigned.
    """
    cfg = project.reload_config()
    snap = project.board.snapshot(max_age(cfg.poll_seconds))  # before the lock (board reader T§28.8)
    check_registry(cfg, snap.desc)
    check_lists(cfg, snap.lists)
    if converge(project, lease, snap):
        snap = project.board.snapshot(max_age(cfg.poll_seconds))  # the steps marked their cards
    adapters = boardsettings.adapters_for(project.paths)
    boardsettings.apply_read(project, boardsettings.from_snapshot(project, snap), adapters)
    boardsettings.drain_actions(project)
    cardsections_feedback.sweep(project, snap)
    cardsections_feedback.drain(project)
    refs = card_refs(project)
    skip: Set[str] = set()
    while True:
        choice = choose(project, lease, snap, refs, skip)
        if choice is None:
            return None
        skip.add(choice.card.id)
        try:
            role = task_role(choice)
            pair = boardconfig.effective(project.paths, role).get(lease.type)
            cleanup = choice.kind in ('hold_yield', 'moved_yield')
            if not cleanup:
                if pair is None:
                    continue
                if not defer_assignment:
                    modelcheck.check(adapters[lease.type], pair)
                if boardsettings.role_block(project, lease.type, role, pair):
                    continue
            if choice.kind == "impl":
                # notifications T§3: before the claim and its comment, outside the project lock (network writes)
                notify.ensure_members(project, choice.card.id)
            with project_lock(project.paths):
                from kankan import seats
                seats.verify_owner(project, lease.seat, lease.session)
                if load_state(project.paths, lease.seat).stop_requested:
                    return None
                fresh = project.board.snapshot(LIVE)
                check_registry(cfg, fresh.desc)
                current_refs = card_refs(project)
                # Recheck eligibility after any outside-lock model check; the flag of a removal is written by
                # another process, so the configuration is read again here (seat T§27.5).
                candidates = _own_choices(project, lease, fresh, current_refs)
                if not _removing(project.reload_config(), lease.seat):
                    candidates += review_candidates(project, lease, fresh, current_refs) + backlog_candidates(project, fresh, current_refs)
                updated = next((candidate for candidate in candidates if candidate.card.id == choice.card.id and candidate.kind == choice.kind), None)
                if updated is None:
                    continue
                if not cleanup:
                    current_pair = boardconfig.effective(project.paths, role).get(lease.type)
                    if pair is None or current_pair != pair or boardsettings.role_block(project, lease.type, role, pair):
                        continue
                task = _prepare(project, lease, updated, pair=pair)
        except KankanError as err:
            if err.status in (Status.ALREADY_CLAIMED, Status.INELIGIBLE):
                project.log("claim_skipped", card=choice.card.id, reason=err.message)
                cardsections_feedback.drain(project)  # the report of invalid headings, in the same cycle
                refs = card_refs(project)
                continue
            raise
        if task is not None:
            return task if defer_assignment else activate_task(project, lease, task)
        if choice.kind in ("impl", "review"):
            return None
        refs = card_refs(project)


def _prepare(project: Project, lease: Lease, choice: Choice, pair: Optional[ModelEffort] = None) -> Optional[Dict[str, Any]]:
    def store(project: Project, lease: Lease, kind: str, card: Card, branch: Optional[str], resumed: bool
              ) -> Dict[str, Any]:
        from kankan.refstore import card_ref
        value = project.refs.read(card_ref(card.id))
        return {"kind": kind, "card": card.id, "short": card.short, "branch": branch, "resumed": resumed,
                "role": task_role(choice), "model": pair.model if pair else None, "effort": pair.effort if pair else None,
                "ref_oid": value.oid if value else None, "session": lease.session}
    kind = choice.kind
    if kind == "hold_yield":
        from kankan import agentcmds
        agentcmds.kankan_yield(project, lease, choice.card, choice.held_ref)
        _forget_task(project, lease, choice.card.id)
        project.log("hold_yield", card=choice.card.id)
        return None
    if kind == "impl":
        claimed = claim_impl(project, lease, choice, pair)
        if claimed is None or not claimed.moved:
            return None
        return store(project, lease, "impl", choice.card, claimed.meta.branch, resumed=False)
    if kind == "review":
        claimed = claim_review(project, lease, choice, pair)
        if claimed is None or not claimed.moved:
            return None
        return store(project, lease, "review", choice.card, claimed.meta.branch, resumed=False)
    if kind == "hold_wip":
        return store(project, lease, "hold_wip", choice.card, choice.held_ref.meta.get("branch"), resumed=True)
    if kind in ("moved_yield", "moved_wip"):
        cause = _user_cause(project, choice.card)
        if kind == "moved_yield":
            from kankan import agentcmds
            agentcmds.kankan_yield(project, lease, None if cause == "user_deleted" else choice.card, choice.held_ref, cause)
            _forget_task(project, lease, choice.card.id)
            project.log("user_move_yield", card=choice.card.id, cause=cause)
            return None
        task = store(project, lease, "hold_wip", choice.card, choice.held_ref.meta.get("branch"), resumed=True)
        task["suspend_cause"] = "user_moved"
        return task
    _prepare_resume(project, lease, choice)
    return store(project, lease, kind.replace("resume_", ""), choice.card, choice.held_ref.meta.get("branch"),
                       resumed=True)


def _validate_prepared(project: Project, lease: Lease, prepared: Dict[str, Any]
                       ) -> Optional[Tuple[Dict[str, Any], Card]]:
    """Called under the project lock, both at activation and immediately before pane writes."""
    from kankan import agentcmds, seats
    from kankan.refstore import card_ref
    cfg = project.reload_config()
    seats.verify_owner(project, lease.seat, lease.session)
    if prepared.get('session') != lease.session or load_state(project.paths, lease.seat).stop_requested:
        return None
    snap = project.board.snapshot(LIVE)
    check_registry(cfg, snap.desc)
    check_lists(cfg, snap.lists)
    value = project.refs.read(card_ref(prepared['card']))
    if value is None or ('ref_oid' in prepared and value.oid != prepared['ref_oid']) or value.meta.get('owner') != lease.seat:
        return None
    role = 'review' if value.meta.get('phase') == 'review' else 'implementation'
    if value.meta.get('phase') not in ('impl', 'review') or prepared.get('role', role) != role:
        return None
    card = snap.cards.get(prepared['card']) or project.board.card(prepared['card'], LIVE)
    gone = card is None or card.closed or card.list_id != value.meta.get('target_list')
    held = card is not None and has_hold(project, card)
    task = dict(prepared)
    if gone or held:
        dirty = worktrees.dirty_files(project.paths.seat_worktree(lease.seat))
        if not dirty:
            cause = _user_cause(project, card or _gone_card(prepared['card'], value.meta)) if gone else 'yield'
            agentcmds.kankan_yield(project, lease, card, value, cause)
            return None
        task['kind'] = 'hold_wip'
        task['suspend_cause'] = 'user_moved' if gone else 'hold'
    card = card or _gone_card(prepared['card'], value.meta)
    return task, card


def activate_task(project: Project, lease: Lease, prepared: dict[str, Any]) -> Optional[dict[str, Any]]:
    with project_lock(project.paths):
        validated = _validate_prepared(project, lease, prepared)
        if validated is None:
            return None
        task, card = validated
        return _store_task(project, lease, task['kind'], card, task['branch'], task['resumed'], prepared=task)


def refresh_task(project: Project, lease: Lease, task: dict[str, Any]) -> Optional[dict[str, Any]]:
    """Revalidate an activated but unsent assignment, retaining its task ID and pinned pair."""
    with project_lock(project.paths):
        validated = _validate_prepared(project, lease, dict(task, session=lease.session))
        if validated is None:
            return None
        updated = {key: value for key, value in validated[0].items() if key != 'session'}
        def replace(state: SeatState) -> Optional[Dict[str, Any]]:
            if state.task and state.task.get('id') == task['id']:
                state.task = updated
                return updated
            return None
        return update_state(project.paths, lease.seat, replace)


def release_unsent(project: Project, lease: Lease, prepared: dict[str, Any]) -> bool:
    """A stop arrived between a fresh claim and its prompt: give the untouched card back (board settings T§21.3 Restart step 6).

    Resumed work, a WIP-only task, a dirty worktree, a changed ref or a card no longer where the claim put it
    stay as they are: the seat keeps them for its next start (or the user-move path handles them).
    """
    from kankan import agentcmds, seats
    from kankan.refstore import card_ref
    if prepared.get('resumed') or prepared.get('kind') not in ('impl', 'review') or not prepared.get('ref_oid'):
        return False
    with project_lock(project.paths):
        seats.verify_owner(project, lease.seat, lease.session)
        value = project.refs.read(card_ref(prepared['card']))
        if value is None or value.oid != prepared['ref_oid'] or value.meta.get('owner') != lease.seat:
            return False
        if worktrees.dirty_files(project.paths.seat_worktree(lease.seat)):
            return False
        card = project.board.card(prepared['card'], LIVE)
        if card is None or card.closed or card.list_id != value.meta.get('target_list'):
            return False
        agentcmds.kankan_yield(project, lease, card, value)
        def clear(state: SeatState) -> None:
            if state.task and state.task.get('card') == prepared['card']:
                state.task = None
                state.signal = None
        update_state(project.paths, lease.seat, clear)
    project.log("stop_yield", seat=lease.seat, card=prepared['card'])
    return True


def _forget_task(project: Project, lease: Lease, card_id: str) -> None:
    """The seat yielded the card without its agent: drop the task a previous launcher run left in the seat state,
    so `status` and the agent commands no longer see it (the cleanup runs only while the launcher has no task)."""
    def clear(state: SeatState) -> None:
        if state.task and state.task.get('card') == card_id:
            state.task = None
            state.signal = None
    update_state(project.paths, lease.seat, clear)


def _user_cause(project: Project, card: Card) -> str:
    if card.closed and not card.list_id:
        return "user_deleted"
    return "user_archived" if card.closed else "user_moved"


def _store_task(project: Project, lease: Lease, kind: str, card: Card, branch: Optional[str], resumed: bool, *,
                prepared: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    task = {"id": uuid.uuid4().hex[:12], "kind": kind, "card": card.id, "short": card.short, "branch": branch,
            "resumed": resumed}
    if prepared:
        task.update({key: prepared[key] for key in ("role", "model", "effort", "suspend_cause", "ref_oid") if key in prepared})

    def store(state: SeatState) -> None:
        state.task = task
        state.signal = None
    update_state(project.paths, lease.seat, store)
    project.log("task_assigned", seat=lease.seat, **task)
    return task


def active_types(project: Project) -> Set[str]:
    from kankan import seats
    return {sc.type for name, sc in project.cfg.work_seats().items() if seats.liveness(project, name) == "alive"}


def waiting_reasons(project: Project, snap: Snapshot, refs: Dict[str, RefValue], types: Optional[Set[str]] = None
                    ) -> Dict[str, str]:
    """Why cards in Backlog, Implemented or ``Q&A`` lists are not being picked up."""
    reasons = {}
    implemented_lists = {sc.implemented for sc in project.cfg.work_seats().values()}
    types = active_types(project) if types is None else types
    qa_alive = None
    known: list[list[str]] = []
    qa_record: list[dict[str, dict[str, Any]]] = []
    def qa_waits_for_description(card: Card, value: Optional[RefValue]) -> bool:
        from kankan import qapool
        if not no_description(card) or (value is not None and value.meta.get("phase") == Phase.QA.value):
            return False
        if not qa_record:
            qa_record.append(qapool.load_record(project.paths))
        return qapool.waits_for_description(qa_record[0].get(card.id), value, True)
    def heading_types() -> List[str]:
        if not known:
            known.append(adapter_types(project.paths))
        return known[0]
    for card in snap.cards.values():
        value = refs.get(card.id)
        phase = value.meta.get("phase") if value else None
        if project.cfg.qa_list and card.list_id == project.cfg.qa_list:
            # questions F§22.2–22.3: an unfinished handoff (parked, move pending) is not taken either
            if has_hold(project, card):
                reasons[card.id] = "hold"
            elif phase not in (None, Phase.PARKED.value, Phase.QA.value) or \
                    (phase == Phase.PARKED.value and value is not None and value.meta.get("from_list")):
                reasons[card.id] = "ineligible_phase"
            elif qa_waits_for_description(card, value):
                reasons[card.id] = "no_description"
            else:
                if qa_alive is None:
                    from kankan import seats
                    qa_seat = project.cfg.qa_seat()
                    qa_alive = qa_seat is not None and seats.liveness(project, qa_seat) == "alive"
                if not qa_alive:
                    reasons[card.id] = "no_qa_seat"
        elif card.list_id == project.cfg.backlog:
            if has_hold(project, card):
                reasons[card.id] = "hold"
            elif phase not in (None, Phase.PARKED.value):
                reasons[card.id] = "ineligible_phase"
            elif no_description(card) and not _handoff_fields(value):
                reasons[card.id] = "no_description"
            elif not cardsections.parse(card.desc, heading_types()).valid:
                reasons[card.id] = "invalid_headings"
            elif not deps_satisfied(project, snap, card):
                reasons[card.id] = "deps"
        elif card.list_id in implemented_lists:
            if has_hold(project, card):
                reasons[card.id] = "hold"
            elif phase not in (Phase.IMPLEMENTED.value, Phase.PARKED.value) or not (value and value.meta.get("implementer")):
                reasons[card.id] = "ineligible_phase"
            elif not cardsections.parse(card.desc, heading_types()).valid:
                reasons[card.id] = "invalid_headings"
            elif not (types - {value.meta.get("implementer_type")}):
                reasons[card.id] = "no_reviewer_type"
    for card in snap.cards.values():
        if card.id in reasons:
            continue
        if card.list_id == project.cfg.backlog:
            eligible, role = types, 'implementation'
        elif card.list_id in implemented_lists:
            value = refs.get(card.id)
            eligible, role = types - {value.meta.get('implementer_type')} if value else set(), 'review'
        else:
            continue
        if eligible:
            role_pairs = boardconfig.effective(project.paths, role)
            blocks = [boardsettings.role_block(project, name, role, role_pairs[name]) if name in role_pairs else 'model_check_unverified' for name in eligible]
            if all(blocks):
                reasons[card.id] = 'model_check_failed' if 'model_check_failed' in blocks else 'model_check_unverified'
    return reasons
