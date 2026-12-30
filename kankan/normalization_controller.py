"""Dispatcher-owned reset operations for the Normalization list."""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from kankan import (auditlog, cards, checklists, costs, dispatcherstate, gitutil, ibranches, instances, messages,
                    labels, normalization_cleanup, normalization_git, normalization_reset, normalize, worktrees)
from kankan.boardreader import LIVE
from kankan.config import project_lock
from kankan.errors import KankanError, Status
from kankan.normalization_reset import Lifecycle, Operation, Stage
from kankan.refstore import NORMALIZATION_PREFIX, Delete, Op, RefValue, card_ref
from kankan.trello import Action, Card, Snapshot

if TYPE_CHECKING:
    from kankan.project import Project

RESET = checklists.RESET_CARD


def _write(project: Project, actor: cards.DispatcherActor, state: Lifecycle, expected: RefValue | None,
           extra: list[Op] | None = None) -> None:
    if not project.refs.transaction([*cards._verify(actor), normalization_reset.write_op(project.refs, state, expected),
                                     *(extra or [])]):
        raise KankanError(Status.NEEDS_RECONCILIATION, f"Reset journal changed for {state.card}.")


def _started(project: Project, card: Card, record: cards.Record | None,
             history: set[str]) -> bool:
    if card.id in history:
        return True
    if record is not None and (record.held == "active" or record.analysis or record.plan or record.merge):
        return True
    bot_id = project.cfg.kankan_member_id
    return bool(bot_id) and any(
        item.member_id == bot_id and item.card_id == card.id and "`kankan:claim-" in item.text
        for item in project.board.live_comment_inventory(card.id)
    )


def _inside(project: Project, card: Card) -> bool:
    return not card.closed and card.board_id == project.cfg.board_id and card.list_id == project.cfg.lists["normalization"]


def _hold(project: Project, card: Card) -> None:
    hold = project.cfg.labels["hold"]
    if hold not in card.label_ids:
        project.trello.add_label(card.id, hold)


def _item(card: Card, item_id: str) -> tuple[str, bool] | None:
    for checklist in card.checklists:
        if checklist.name == checklists.USER_COMMANDS:
            for item in checklist.items:
                if item.id == item_id and item.name == RESET:
                    return checklist.id, item.state == "complete"
    return None


def _advance(project: Project, actor: cards.DispatcherActor, state: Lifecycle, value: RefValue,
             operation: Operation, stage: Stage, **data: Any) -> None:
    new = replace(operation, stage=stage, data={**operation.data, **data})
    _write(project, actor, replace(state, operation=new), value)


def _checked(project: Project, card: Card, operation: Operation, item_id: str) -> Action | None:
    held = project.cfg.labels["hold"]
    members = {member_id for member_id, _, _ in project.board.members(LIVE)}
    evidence = checklists.confirm_item_tick(
        project.board, card.id, operation.data["checklist_id"], checklists.USER_COMMANDS, item_id,
        operation.data["offer_activity"], operation.data["prior_actions"], members,
        lambda candidate: _inside(project, candidate) and held in candidate.label_ids,
        exclude_member_ids=[project.cfg.kankan_member_id])
    if evidence.status != "confirmed":
        return None
    boundary = operation.data["offer_activity"]
    candidates = [action for action in evidence.actions if action.date > boundary]
    if not candidates:
        return None
    for move in project.board.list_move_history(card.id):
        before = move.data.get("listBefore")
        if move.date >= boundary and isinstance(before, dict) and before.get("id") == card.list_id:
            return None
    return max(candidates, key=lambda action: action.date)


def _remove_labels(project: Project, card: Card, keep_question: bool) -> None:
    targets = labels.reset_label_ids(project, card, include_exempt=not keep_question)
    labels.clear_reset_labels(project, card, label_ids=[item for item in targets if item != project.cfg.labels["hold"]])


def _setup(project: Project, actor: cards.DispatcherActor, state: Lifecycle, value: RefValue,
           operation: Operation, card: Card) -> None:
    _hold(project, card)
    _remove_labels(project, card, keep_question=True)
    fresh = normalize.prepare_card(project, card.id, None, ignore_marker=True,
                                   accept=lambda candidate: _inside(project, candidate))
    if fresh is None:
        return
    if "before_items" not in operation.data:
        ids = [item.id for checklist in fresh.checklists for item in checklist.items]
        _advance(project, actor, state, value, operation, "setting_up", before_items=ids)
        return
    item_id = operation.data.get("item_id")
    if item_id is None:
        tracked = checklists.create_tracked_item(project.board, card.id, checklists.USER_COMMANDS, RESET,
                                                operation.data["before_items"],
                                                accept=lambda candidate: _inside(project, candidate))
        if tracked is not None:
            _advance(project, actor, state, value, operation, "setting_up", item_id=tracked[1].id)
        return
    comment = normalize.comment_notifying_once(
        project, card.id, normalize.reset_offer_text(operation.data.get("integration_labels", [])),
        f"reset-offer-{operation.operation_id}")
    tracked = checklists.find_by_id(fresh, item_id, checklist_name=checklists.USER_COMMANDS)
    if tracked is None:
        return
    held = project.cfg.labels["hold"]
    check = checklists.reconcile_item_unticked(
        project.board, card.id, tracked[0].id, checklists.USER_COMMANDS, item_id, comment.date,
        accept=lambda candidate: _inside(project, candidate) and held in candidate.label_ids)
    if check.status != "settled" or check.card is None:
        return
    _advance(project, actor, state, value, operation, "offered", item_id=item_id, checklist_id=tracked[0].id,
             offer_activity=max(comment.date, check.card.last_activity), prior_actions=list(check.action_ids))


def _obstacle(project: Project, card_id: str, operation: Operation, detail: str) -> None:
    digest = hashlib.sha256(detail.encode()).hexdigest()[:12]
    project.trello.comment_once(card_id, messages.NORMALIZATION_RESET_OBSTACLE.format(details=detail),
                                f"reset-obstacle-{operation.operation_id}-{digest}")


def _cleanup(project: Project, actor: cards.DispatcherActor, state: Lifecycle, value: RefValue,
             operation: Operation, card: Card) -> None:
    _hold(project, card)
    if "targets" not in operation.data:
        # Even a failed inventory retains the already-durable board authorization.
        targets = normalization_git.inventory(project, card.short)
        _advance(project, actor, state, value, operation, "authorized_cleanup", targets=targets)
        return
    recovery = operation.data.get("recovery")
    if recovery is not None:
        saved = Path(recovery["destination"])
        if saved.exists():
            if (not worktrees.registered_linked(project.paths.repo, saved)
                    or worktrees.recovery_identity(saved) != tuple(recovery["identity"])
                    or not worktrees.detached(saved) or gitutil.rev(saved, "HEAD") != recovery["tip"]):
                raise KankanError(Status.NEEDS_RECONCILIATION, "The saved reset worktree changed.")
            gitutil.run(project.paths.repo, ["worktree", "remove", "--force", str(saved)], timeout=15)
    normalization_git.delete_inventory(project, card.short, operation.data["targets"])
    result = normalization_cleanup.purge(project, card.id, card.short, card.board_id, project.cfg.kankan_member_id,
                                         notice_prefix=f"reset-obstacle-{operation.operation_id}-")
    if not result.complete:
        for obstacle in result.obstacles:
            detail = (f"Ask the author to remove {obstacle.detail}." if obstacle.kind == "comment" else obstacle.detail)
            _obstacle(project, card.id, operation, detail)
        return
    item_id = operation.data["item_id"]
    if not checklists.reset_checklists(project.board, card.id, operation.data["defaults"],
                                     exclude_item_ids=[item_id],
                                     accept=lambda candidate: candidate.board_id == state.board and not candidate.closed):
        return
    fresh = project.board.card(card.id, LIVE)
    if fresh is None or fresh.closed or fresh.board_id != state.board:
        return
    item = checklists.find_by_id(fresh, item_id)
    if item is not None:
        project.trello.delete_check_item(item[0].id, item_id, card_id=card.id)
    _remove_labels(project, fresh, keep_question=False)
    costs.retire_publication(project.paths, card.id, clear=True)
    _advance(project, actor, state, value, operation, "finalizing")


def _complete(project: Project, actor: cards.DispatcherActor, state: Lifecycle, value: RefValue,
              operation: Operation, card: Card, *, fresh_start: bool) -> None:
    if fresh_start:
        _hold(project, card)
        if not _inside(project, card):
            project.trello.move_card(card.id, project.cfg.lists["normalization"], "top")
        normalize.ensure_prefix(project, card.id)
        project.trello.comment_once(card.id, normalize.notifying(project, card.id, normalize.messages.NORMALIZED),
                                    f"reset-complete-{operation.operation_id}")
    else:
        item_id = operation.data.get("item_id")
        if isinstance(item_id, str):
            item = checklists.find_by_id(card, item_id)
            if item is not None:
                if item[1].state == "complete":
                    project.trello.comment_once(card.id, messages.NORMALIZATION_RESET_AMBIGUOUS,
                                                f"reset-preserve-{operation.operation_id}")
                project.trello.delete_check_item(item[0].id, item_id, card_id=card.id)
    entries = normalize.load(project.paths)
    if _inside(project, card) or fresh_start:
        entries[card.id] = {"stay": operation.stay_id, "commented": True}
    else:
        entries.pop(card.id, None)
    normalize.save(project.paths, entries)
    settled = replace(operation, stage="settled", data={})
    _write(project, actor, replace(state, started=False, operation=settled,
                                   retained_branch=None if fresh_start else state.retained_branch), value)


def _retire(project: Project, operation: Operation) -> None:
    holder = operation.data.get("holder")
    if not isinstance(holder, str):
        return
    if instances.held_records(project, holder):
        raise KankanError(Status.NEEDS_RECONCILIATION, f"Reset cannot retire a reused instance {holder}.")
    if instances.recover_recorded(project, holder, operation.data.get("process"), kill_alive=True):
        raise KankanError(Status.NEEDS_RECONCILIATION, f"Reset is waiting for instance {holder} to stop.")


def _preserve_checkout(project: Project, operation: Operation) -> None:
    recovery = operation.data.get("recovery")
    if recovery is not None:
        worktrees.preserve_checkout(project.paths.repo, Path(recovery["source"]), Path(recovery["destination"]),
                                    recovery["branch"], recovery["tip"], tuple(recovery["identity"]))


def _checkout_data(project: Project, holder: str, card: Card, ident: str) -> dict[str, Any] | None:
    source = project.paths.worktree_root / holder
    if not source.exists():
        return None
    if not worktrees.registered_linked(project.paths.repo, source):
        raise KankanError(Status.NEEDS_RECONCILIATION, f"Cannot verify the worktree of {holder}.")
    tip = gitutil.rev(source, "HEAD")
    if tip is None:
        raise KankanError(Status.NEEDS_RECONCILIATION, f"Cannot verify the worktree tip of {holder}.")
    destination = project.paths.worktree_root / "normalization-recovery" / f"{card.short}-{ident}"
    return {"source": str(source), "destination": str(destination), "branch": worktrees.current_branch(source),
            "tip": tip, "identity": worktrees.recovery_identity(source)}


def _admit(project: Project, actor: cards.DispatcherActor, card: Card,
           current: tuple[Lifecycle, RefValue] | None, history: set[str]) -> None:
    if not _inside(project, card) or normalize.load(project.paths).get(card.id, {}).get("commented"):
        return
    value = project.refs.read(card_ref(card.id))
    record = cards.Record.from_blob(value.meta) if value is not None else None
    if current is None and not _started(project, card, record, history):
        return
    if current is not None and not current[0].started:
        return
    if record is not None and (cards.reassigning(record) or record.merge
                               or (record.stage == "normalization" and (record.handoff or record.merge_request))):
        return
    ident = secrets.token_hex(8)
    holder = record.holder if record is not None else None
    board_labels = project.board.snapshot(LIVE).labels
    integration_labels = ibranches.integration_labels(
        board_labels[label_id].name for label_id in card.label_ids if label_id in board_labels)
    data = {"holder": holder, "process": instances.read_proc(project, holder) if holder else None,
            "integration_labels": integration_labels}
    previous = current[0].retained_branch if current is not None else None
    if record is not None and record.branch:
        previous = {"branch": record.branch, "integration_branch": record.integration_branch,
                    "label_snapshot": record.label_snapshot}
    state = Lifecycle(card.id, card.board_id, card.short, True, Operation(ident, ident, "setting_up", data),
                      normalization_reset.request_marker(card.desc), previous, card.last_activity)
    extra: list[Op] = [Delete(card_ref(card.id), value.oid)] if value is not None else []
    _write(project, actor, state, current[1] if current is not None else None, extra)
    _hold(project, card)


def _card(project: Project, actor: cards.DispatcherActor, card_id: str, history: set[str]) -> None:
    current = normalization_reset.read(project.refs, card_id)
    if current is not None:
        state, value = current
        operation = state.operation
        if operation is not None and operation.stage == "setting_up" and not operation.data.get("retired"):
            _retire(project, operation)
    with project_lock(project.paths):
        cards._check_lease(project, actor)
        fresh = project.board.card(card_id, LIVE)
        current = normalization_reset.read(project.refs, card_id)
        if fresh is None or fresh.closed or fresh.board_id != project.cfg.board_id:
            return
        if current is None or current[0].operation is None:
            _admit(project, actor, fresh, current, history)
            return
        state, value = current
        operation = state.operation
        assert operation is not None
        if state.board != fresh.board_id or state.short != fresh.short:
            raise KankanError(Status.NEEDS_RECONCILIATION, "Reset card identity changed.")
        if operation.stage == "settled":
            if not _inside(project, fresh):
                _write(project, actor, replace(state, operation=None), value)
            return
        if operation.stage == "setting_up":
            holder = operation.data.get("holder")
            if not operation.data.get("retired"):
                if isinstance(holder, str) and "recovery" not in operation.data:
                    recovery = _checkout_data(project, holder, fresh, operation.operation_id)
                    _advance(project, actor, state, value, operation, "setting_up", recovery=recovery)
                    return
                _preserve_checkout(project, operation)
                costs.retire_publication(project.paths, fresh.id)

                def forget(state: dispatcherstate.DispatcherState) -> None:
                    for entries in (state.label_causes, state.ilabel_reported, state.branch_reported,
                                    state.overlap_reported, state.dependency_details, state.dependency_waits,
                                    state.convergence_failures, state.agents_reported, state.reserve_reported):
                        entries.pop(fresh.id, None)

                dispatcherstate.update(project.paths, forget)
                _advance(project, actor, state, value, operation, "setting_up", retired=True)
                return
            if _inside(project, fresh):
                _setup(project, actor, state, value, operation, fresh)
            else:
                _advance(project, actor, state, value, operation, "preserving")
        elif operation.stage == "offered":
            item_id = operation.data["item_id"]
            if not _inside(project, fresh) or project.cfg.labels["hold"] not in fresh.label_ids:
                _advance(project, actor, state, value, operation, "preserving")
            elif (action := _checked(project, fresh, operation, item_id)) is not None:
                defaults = normalize.default_items(project)
                _advance(project, actor, state, value, operation, "authorized_cleanup", defaults=defaults,
                         authorization={"action": action.id, "member": action.member_id, "date": action.date})
        elif operation.stage == "preserving":
            _complete(project, actor, state, value, operation, fresh, fresh_start=False)
        elif operation.stage == "authorized_cleanup":
            try:
                _cleanup(project, actor, state, value, operation, fresh)
            except KankanError as err:
                if err.status != Status.NEEDS_RECONCILIATION:
                    raise
                _obstacle(project, card_id, operation, err.message)
        elif operation.stage == "finalizing":
            _complete(project, actor, state, value, operation, fresh, fresh_start=True)


def run(project: Project, actor: cards.DispatcherActor, snapshot: Snapshot) -> None:
    """Admit returning cards and resume durable operations independent of their current list."""
    list_id = project.cfg.lists.get("normalization")
    candidate_ids = {card.id for card in snapshot.cards.values() if card.list_id == list_id and not card.closed}
    if not project.cfg.normalization:
        candidate_ids.clear()
    pending = set()
    for ref, row in project.refs.list_raw(NORMALIZATION_PREFIX).items():
        card_id = ref.removeprefix(NORMALIZATION_PREFIX)
        try:
            lifecycle = Lifecycle.from_blob(project.refs._parse(ref, *row).meta, card_id)
        except KankanError as err:
            project.log("normalization_reset_failed", card=card_id, error=err.message)
            continue
        if lifecycle.operation is not None:
            pending.add(card_id)
    if not candidate_ids and not pending:
        return
    history = {event["card"] for event in auditlog.read(project.paths) if isinstance(event.get("card"), str)
               and (event.get("event") in {"activated", "integrated"}
                    or (event.get("event") == "transition"
                        and event.get("kind") in {"analysis-complete", "question", "question-done"}))}
    for card_id in sorted(candidate_ids | pending):
        try:
            _card(project, actor, card_id, history)
        except (KankanError, OSError) as err:
            project.log("normalization_reset_failed", card=card_id, error=str(err))
