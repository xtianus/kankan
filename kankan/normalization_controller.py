"""Dispatcher-owned reset operations for the Normalization list."""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import subprocess
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from kankan import (cards, checklists, costs, dispatcherstate, gitutil, ibranches, instances, instancestate, messages,
                    labels, normalization_cleanup, normalization_git, normalization_reset, normalize, notify, procutil, worktrees)
from kankan.boardreader import LIVE
from kankan.config import project_lock
from kankan.errors import KankanError, Status
from kankan.normalization_reset import Lifecycle, Operation, Stage
from kankan.refstore import NORMALIZATION_PREFIX, Delete, Op, RefValue, Update, card_ref, instance_ref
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
             history: set[str]) -> bool | None:
    if card.id in history:
        return True
    if record is not None and (record.held == "active" or record.analysis or record.plan or record.merge):
        return True
    bot_id = notify.kankan_member_id(project)
    if any(item.member_id == bot_id and item.card_id == card.id and "`kankan:claim-" in item.text
           for item in project.board.live_comment_inventory(card.id)):
        return True
    phases = {project.cfg.lists[key] for key in ("analysis", "impl", "review", "integration")}
    done = project.cfg.lists["done"]
    tracked = phases | {done}
    uncertain = False
    last_list: str | None = None
    last_user_only = False
    for move in reversed(project.board.list_move_history(card.id)):
        before, after = move.data.get("listBefore"), move.data.get("listAfter")
        if not isinstance(before, dict) or not isinstance(after, dict):
            last_list = None
            last_user_only = False
            continue
        before_id, after_id = before.get("id"), after.get("id")
        if not isinstance(before_id, str) or not isinstance(after_id, str):
            last_list = None
            last_user_only = False
            continue
        if before_id in phases and after_id in tracked and move.member_id == bot_id:
            return True
        if before_id == done or after_id == done:
            uncertain = True
        if before_id in tracked and (before_id != last_list or not last_user_only):
            uncertain = True
        if after_id in tracked:
            from_safe = before_id not in tracked or (before_id == last_list and last_user_only)
            last_user_only = move.member_id != bot_id and after_id != done and from_safe
        else:
            last_user_only = True
        last_list = after_id
    if uncertain:
        from kankan import integrate
        targets = {project.cfg.integration_branch, *ibranches.owned(project.refs)}
        if any(integrate.card_merged(project.paths.repo, branch, card.short) for branch in targets):
            return True
    return None if uncertain else False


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
        exclude_member_ids=[notify.kankan_member_id(project)])
    if evidence.status != "confirmed" or not evidence.actions:
        return None

    def sort_key(action: Action) -> tuple[bool, datetime, str]:
        parsed = checklists._parse_iso(action.date)
        return (parsed is not None, parsed if parsed is not None else datetime.min.replace(tzinfo=timezone.utc),
                action.date)

    return max(evidence.actions, key=sort_key)


def _departed(project: Project, card: Card, boundary: str) -> bool:
    boundary_dt = checklists._parse_iso(boundary)
    for move in project.board.list_move_history(card.id):
        before = move.data.get("listBefore")
        if not (isinstance(before, dict) and before.get("id") == card.list_id):
            continue
        move_dt = checklists._parse_iso(move.date)
        if move_dt is not None and boundary_dt is not None:
            if move_dt >= boundary_dt:
                return True
        elif move.date >= boundary:
            return True
    return False


def _remove_labels(project: Project, card: Card, keep_question: bool) -> None:
    targets = labels.reset_label_ids(project, card, include_exempt=not keep_question)
    if keep_question:
        targets = [item for item in targets if item != project.cfg.labels["hold"]]
    labels.clear_reset_labels(project, card, label_ids=targets)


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
    setup_name = f"{RESET} (setup {operation.operation_id})"
    if item_id is None:
        tracked = checklists.create_tracked_item(project.board, card.id, checklists.USER_COMMANDS, setup_name,
                                                operation.data["before_items"],
                                                accept=lambda candidate: _inside(project, candidate))
        if tracked is not None:
            _advance(project, actor, state, value, operation, "setting_up", item_id=tracked[1].id)
        return
    tracked = checklists.find_by_id(fresh, item_id, checklist_name=checklists.USER_COMMANDS)
    if tracked is None:
        _advance(project, actor, state, value, operation, "setting_up", item_id=None,
                 before_items=sorted(checklists.item_ids(fresh)))
        return
    if tracked[1].name == setup_name:
        project.trello.rename_check_item(card.id, item_id, RESET)
        return
    if tracked[1].name != RESET:
        _advance(project, actor, state, value, operation, "setting_up", item_id=None,
                 before_items=sorted(checklists.item_ids(fresh)))
        return
    comment = normalize.comment_notifying_once(
        project, card.id, normalize.reset_offer_text(operation.data.get("integration_labels", [])),
        f"reset-offer-{operation.operation_id}")
    held = project.cfg.labels["hold"]
    check = checklists.reconcile_item_unticked(
        project.board, card.id, tracked[0].id, checklists.USER_COMMANDS, item_id, comment.date,
        accept=lambda candidate: _inside(project, candidate) and held in candidate.label_ids)
    if check.status != "settled" or check.card is None:
        return
    _advance(project, actor, state, value, operation, "offered", item_id=item_id, checklist_id=tracked[0].id,
             offer_activity=comment.date, prior_actions=list(check.action_ids))


def _obstacle(project: Project, card_id: str, operation: Operation, detail: str) -> None:
    digest = hashlib.sha256(detail.encode()).hexdigest()[:12]
    try:
        project.trello.comment_once(card_id, messages.NORMALIZATION_RESET_OBSTACLE.format(details=detail),
                                    f"reset-obstacle-{operation.operation_id}-{digest}")
    except KankanError as err:
        project.log("normalization_reset_notice_failed", card=card_id, detail=detail, error=err.message)


def _cleanup(project: Project, actor: cards.DispatcherActor, state: Lifecycle, value: RefValue,
             operation: Operation, card: Card) -> None:
    _hold(project, card)
    from kankan import blocks
    blocked = blocks.blocked_worktree(project.paths, card.short)
    blocked_identity = operation.data.get("blocked_identity")
    blocked_branch = operation.data.get("blocked_branch") or operation.data.get("old_branch")
    if blocked.exists() and (blocked_identity is None
                             or not worktrees.registered_linked(project.paths.repo, blocked)
                             or worktrees.recovery_identity(blocked) != tuple(blocked_identity)
                             or worktrees.current_branch(blocked) != blocked_branch):
        raise KankanError(Status.NEEDS_RECONCILIATION, f"Cannot verify the blocked checkout at {blocked}.")
    if "targets" not in operation.data:
        # Even a failed inventory retains the already-durable board authorization.
        targets = normalization_git.inventory(project, card.short, remote_verified=True,
                                              verified_checkout=blocked if blocked.exists() else None)
        _advance(project, actor, state, value, operation, "authorized_cleanup", targets=targets)
        return
    if blocked.exists():
        try:
            gitutil.run(project.paths.repo, ["worktree", "remove", "--force", str(blocked)], timeout=15)
        except subprocess.TimeoutExpired as err:
            raise KankanError(Status.NEEDS_RECONCILIATION, f"Timed out removing worktree {blocked}.") from err
    recovery_root = (project.paths.worktree_root / "normalization-recovery").resolve()
    combined: dict[str, dict[str, Any]] = {}
    for entry in state.recovery_checkouts:
        combined[entry["destination"]] = entry
    current_recovery = operation.data.get("recovery")
    if current_recovery is not None:
        expected_dest = project.paths.worktree_root / "normalization-recovery" / f"{card.short}-{operation.operation_id}"
        if Path(current_recovery["destination"]) != expected_dest:
            raise KankanError(Status.NEEDS_RECONCILIATION, "Reset recovery path does not match the journal.")
        cur_entry = {"destination": current_recovery["destination"], "tip": current_recovery["tip"],
                     "identity": list(current_recovery["identity"])}
        prior = combined.get(cur_entry["destination"])
        if prior is not None and (prior["tip"] != cur_entry["tip"] or prior["identity"] != cur_entry["identity"]):
            raise KankanError(Status.NEEDS_RECONCILIATION, "The saved reset worktree journal conflicts.")
        combined[cur_entry["destination"]] = cur_entry
    for entry in combined.values():
        saved = Path(entry["destination"])
        if (not saved.is_absolute() or ".." in saved.parts or saved.parent.resolve() != recovery_root
                or not saved.name.startswith(f"{card.short}-")):
            raise KankanError(Status.NEEDS_RECONCILIATION, "Reset recovery path does not match the journal.")
        if saved.exists() or saved.is_symlink():
            if (not worktrees.registered_linked(project.paths.repo, saved)
                    or worktrees.recovery_identity(saved) != tuple(entry["identity"])
                    or not worktrees.detached(saved) or gitutil.rev(saved, "HEAD") != entry["tip"]):
                raise KankanError(Status.NEEDS_RECONCILIATION, "The saved reset worktree changed.")
            try:
                gitutil.run(project.paths.repo, ["worktree", "remove", "--force", str(saved)], timeout=15)
            except subprocess.TimeoutExpired as err:
                raise KankanError(Status.NEEDS_RECONCILIATION, f"Timed out removing worktree {saved}.") from err
    normalization_git.delete_inventory(project, card.short, operation.data["targets"])
    result = normalization_cleanup.purge(project, card.id, card.short, card.board_id, notify.kankan_member_id(project),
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
    ignored_questions = sorted({
        found.id
        for checklist in fresh.checklists
        if checklist.name == checklists.USER_COMMANDS
        for found in checklist.items
        if found.name.strip() == checklists.QUESTION_DONE and found.id != item_id
    })
    item = checklists.find_by_id(fresh, item_id)
    if item is not None:
        project.trello.delete_check_item(item[0].id, item_id, card_id=card.id)
    _remove_labels(project, fresh, keep_question=False)
    costs.retire_publication(project.paths, card.id, clear=True)
    _advance(project, actor, state, value, operation, "finalizing", ignored_question_items=ignored_questions)


def _complete(project: Project, actor: cards.DispatcherActor, state: Lifecycle, value: RefValue,
              operation: Operation, card: Card, *, fresh_start: bool) -> None:
    if fresh_start:
        _hold(project, card)
        if not _inside(project, card):
            project.trello.move_card(card.id, project.cfg.lists["normalization"], "top")
        prepared = normalize.prepare_card(project, card.id, None, items=operation.data["defaults"],
                                           accept=lambda candidate: _inside(project, candidate))
        if prepared is None or project.cfg.labels["hold"] not in prepared.label_ids:
            return
        normalize.comment_notifying_once(project, card.id, messages.NORMALIZED,
                                         normalize.stay_op_id(card.id, operation.stay_id))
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
    _write(project, actor, replace(
        state, started=False if fresh_start else state.started, operation=settled,
        retained_branch=None if fresh_start else state.retained_branch,
        historical_before=None if fresh_start else state.historical_before,
        recovery_checkouts=[] if fresh_start else list(state.recovery_checkouts),
        ignored_question_items=(list(operation.data.get("ignored_question_items", []))
                                if fresh_start else list(state.ignored_question_items)),
        remote_confirmations=[] if fresh_start else list(state.remote_confirmations)), value)


def _retire(project: Project, operation: Operation) -> None:
    holder = operation.data.get("holder")
    if not isinstance(holder, str):
        return
    with instances.recovery_lock(project, holder):
        with project_lock(project.paths):
            if instances.held_records(project, holder):
                raise KankanError(Status.NEEDS_RECONCILIATION, f"Reset cannot retire a reused instance {holder}.")
        survivors = instances.recover_recorded(project, holder, operation.data.get("process"), kill_alive=True)
        checkout = project.paths.worktree_root / holder
        if (survivors or procutil.pids_with_cwd_under(str(checkout))
                or instances.liveness(project, holder) in {"alive", "unavailable"}
                or instances.running(project.paths, holder)):
            raise KankanError(Status.NEEDS_RECONCILIATION, f"Reset is waiting for instance {holder} to stop.")


def _preserve_checkout(project: Project, operation: Operation) -> None:
    recovery = operation.data.get("recovery")
    if recovery is not None:
        worktrees.preserve_checkout(project.paths.repo, Path(recovery["source"]), Path(recovery["destination"]),
                                    recovery["branch"], recovery["tip"], tuple(recovery["identity"]))


def _checkout_data(project: Project, holder: str, card: Card, ident: str, data: dict[str, Any]) -> dict[str, Any] | None:
    source = project.paths.worktree_root / holder
    if not source.exists():
        return None
    if not worktrees.registered_linked(project.paths.repo, source):
        raise KankanError(Status.NEEDS_RECONCILIATION, f"Cannot verify the worktree of {holder}.")
    branch = worktrees.current_branch(source)
    owned = ((branch is not None and branch == data.get("old_branch"))
             or (branch is None and data.get("detached_question") is True))
    dirty = bool(worktrees.dirty_files(source)) or worktrees.merge_in_progress(source)
    if not owned:
        if dirty:
            raise KankanError(Status.NEEDS_RECONCILIATION, f"Cannot establish ownership of the dirty checkout of {holder}.")
        return None
    if not dirty:
        if branch is not None:
            worktrees.detach(source)
        return None
    tip = gitutil.rev(source, "HEAD")
    if tip is None:
        raise KankanError(Status.NEEDS_RECONCILIATION, f"Cannot verify the worktree tip of {holder}.")
    destination = project.paths.worktree_root / "normalization-recovery" / f"{card.short}-{ident}"
    return {"source": str(source), "destination": str(destination), "branch": branch,
            "tip": tip, "identity": list(worktrees.recovery_identity(source))}


def _admit(project: Project, actor: cards.DispatcherActor, card: Card,
           current: tuple[Lifecycle, RefValue] | None, history: set[str]) -> None:
    if not _inside(project, card) or normalize.load(project.paths).get(card.id, {}).get("commented"):
        return
    value = project.refs.read(card_ref(card.id))
    record = cards.Record.from_blob(value.meta) if value is not None else None
    if current is None:
        started = _started(project, card, record, history)
        if started is None:
            ident = secrets.token_hex(8)
            ambiguous = Operation(ident, ident, "setting_up", {"history_unknown": True})
            _write(project, actor, Lifecycle(card.id, card.board_id, card.short, False, ambiguous), None)
            _hold(project, card)
            _obstacle(project, card.id, ambiguous, "Restore this card's prior workflow history so kankan can determine "
                      "whether it already started.")
            return
        if not started:
            return
    elif not current[0].started:
        return
    if record is not None and (cards.reassigning(record)
                               or normalization_reset.ordinary_entry(record, current[0] if current is not None else None)):
        return
    ident = secrets.token_hex(8)
    holder = record.holder if record is not None else None
    board_labels = project.board.snapshot(LIVE).labels
    integration_labels = ibranches.integration_labels(
        board_labels[label_id].name for label_id in card.label_ids if label_id in board_labels)
    task_state: instancestate.InstanceState | None = None
    if holder:
        try:
            task_state = instancestate.load_state(project.paths, holder)
        except ValueError:
            task_state = None
    task = (task_state.task or {}) if task_state is not None else {}
    data: dict[str, Any] = {"holder": holder, "process": instances.read_proc(project, holder) if holder else None,
            "integration_labels": integration_labels, "old_branch": record.branch if record is not None else None,
            "detached_question": bool(record is not None and record.kind == "question"
                                      and task.get("card") == card.id and task.get("assignment") == record.assignment)}
    from kankan import blocks
    blocked = blocks.blocked_worktree(project.paths, card.short)
    if (blocked.exists() and worktrees.registered_linked(project.paths.repo, blocked)
            and worktrees.merge_in_progress(blocked)):
        blocked_branch = worktrees.current_branch(blocked)
        if blocked_branch is not None and (
            (record is not None and record.branch and blocked_branch == record.branch)
            or re.fullmatch(rf"[0-9]{{2}}kankan-{re.escape(card.short)}", blocked_branch)
        ):
            data["blocked_identity"] = list(worktrees.recovery_identity(blocked))
            data["blocked_branch"] = blocked_branch
    previous = current[0].retained_branch if current is not None else None
    if record is not None and record.branch:
        previous = {"branch": record.branch, "integration_branch": record.integration_branch,
                    "label_snapshot": record.label_snapshot}
    state = Lifecycle(
        card.id, card.board_id, card.short, True, Operation(ident, ident, "setting_up", data),
        normalization_reset.request_marker(card.desc), previous,
        max([card.last_activity, *(item.date for item in project.board.live_comment_inventory(card.id))]),
        recovery_checkouts=list(current[0].recovery_checkouts) if current is not None else [],
        ignored_question_items=list(current[0].ignored_question_items) if current is not None else [],
        remote_confirmations=list(current[0].remote_confirmations) if current is not None else [])
    extra: list[Op] = [Delete(card_ref(card.id), value.oid)] if value is not None else []
    if holder:
        lease_ref = instance_ref(holder)
        lease_value = project.refs.read(lease_ref)
        if lease_value is not None:
            meta = {**lease_value.meta, "session": None}
            extra.append(Update(lease_ref, project.refs.write_blob(meta), lease_value.oid))
    _write(project, actor, state, current[1] if current is not None else None, extra)
    _hold(project, card)


def _card(project: Project, actor: cards.DispatcherActor, card_id: str, history: set[str]) -> None:
    cards._check_lease(project, actor)
    current = normalization_reset.read(project.refs, card_id)
    remote_error = None
    remote_checked: str | None = None
    if current is not None:
        state, value = current
        operation = state.operation
        if operation is not None and operation.stage == "setting_up" and not operation.data.get("retired"):
            cards._check_lease(project, actor)
            _retire(project, operation)
            cards._check_lease(project, actor)
            from kankan import suitewait
            suitewait.retire_card(project, card_id)
        if operation is not None and operation.stage == "authorized_cleanup":
            pre_card = project.board.card(card_id, LIVE)
            if pre_card is not None and not pre_card.closed and pre_card.board_id == state.board:
                remote_checked = value.oid
                cards._check_lease(project, actor)
                remote_targets: dict[str, str] = {}
                try:
                    remote_targets = normalization_git.verify_remote(
                        project, state.short, confirmed=state.remote_confirmations)
                except KankanError as err:
                    remote_error = err
                if remote_error is None and remote_targets and "targets" in operation.data:
                    cards._check_lease(project, actor)
                    try:
                        normalization_git.delete_remote_inventory(project, state.short, remote_targets)
                    except KankanError as err:
                        remote_error = err
    if current is None or current[0].operation is None:
        old = project.refs.read(card_ref(card_id))
        record = cards.Record.from_blob(old.meta) if old is not None else None
        if record is not None and record.merge:
            from kankan import integrate
            integrate.publish(project, card_id, record.integration_branch or project.cfg.integration_branch, record.merge)
    with project_lock(project.paths):
        cards._check_lease(project, actor)
        fresh = project.board.card(card_id, LIVE)
        current = normalization_reset.read(project.refs, card_id)
        if fresh is None or fresh.closed or fresh.board_id != project.cfg.board_id:
            if current is not None and current[0].operation is not None:
                project.log("normalization_reset_unavailable", card=card_id, detail=messages.NORMALIZATION_RESET_CARD_UNAVAILABLE)
            return
        if current is None or current[0].operation is None:
            _admit(project, actor, fresh, current, history)
            return
        state, value = current
        operation = state.operation
        assert operation is not None
        if state.board != fresh.board_id or state.short != fresh.short:
            raise KankanError(Status.NEEDS_RECONCILIATION, "Reset card identity changed.")
        if operation.data.get("history_unknown"):
            record_value = project.refs.read(card_ref(card_id))
            record = cards.Record.from_blob(record_value.meta) if record_value is not None else None
            if _started(project, fresh, record, history) is True:
                ready = replace(state, started=True, operation=None)
                _write(project, actor, ready, value)
            else:
                _hold(project, fresh)
            return
        if operation.stage == "settled":
            if not _inside(project, fresh):
                _write(project, actor, replace(state, operation=None), value)
            return
        if operation.stage == "setting_up":
            holder = operation.data.get("holder")
            if not operation.data.get("retired"):
                if isinstance(holder, str) and "recovery" not in operation.data:
                    recovery = _checkout_data(project, holder, fresh, operation.operation_id, operation.data)
                    _advance(project, actor, state, value, operation, "setting_up", recovery=recovery)
                    return
                _preserve_checkout(project, operation)
                costs.retire_publication(project.paths, fresh.id)

                def forget(dstate: dispatcherstate.DispatcherState) -> None:
                    for entries in (dstate.label_causes, dstate.ilabel_reported, dstate.branch_reported,
                                    dstate.overlap_reported, dstate.dependency_details, dstate.dependency_waits,
                                    dstate.convergence_failures, dstate.agents_reported, dstate.reserve_reported):
                        entries.pop(fresh.id, None)

                dispatcherstate.update(project.paths, forget)
                checkouts = list(state.recovery_checkouts)
                recovery = operation.data.get("recovery")
                if recovery is not None:
                    entry = {"destination": recovery["destination"], "tip": recovery["tip"],
                             "identity": list(recovery["identity"])}
                    checkouts = [item for item in checkouts if item["destination"] != entry["destination"]]
                    checkouts.append(entry)
                new = replace(operation, stage="setting_up", data={**operation.data, "retired": True})
                _write(project, actor, replace(state, operation=new, recovery_checkouts=checkouts), value)
                return
            if _inside(project, fresh):
                _setup(project, actor, state, value, operation, fresh)
            else:
                _advance(project, actor, state, value, operation, "preserving")
        elif operation.stage == "offered":
            item_id = operation.data["item_id"]
            if (not _inside(project, fresh) or project.cfg.labels["hold"] not in fresh.label_ids
                    or _departed(project, fresh, operation.data["offer_activity"])):
                _advance(project, actor, state, value, operation, "preserving")
            elif (action := _checked(project, fresh, operation, item_id)) is not None:
                last = project.board.card(card_id, LIVE)
                if (last is None or not _inside(project, last)
                        or project.cfg.labels["hold"] not in last.label_ids
                        or _departed(project, last, operation.data["offer_activity"])):
                    _advance(project, actor, state, value, operation, "preserving")
                elif _item(last, item_id) == (operation.data["checklist_id"], True):
                    defaults = normalize.default_items(project)
                    _advance(project, actor, state, value, operation, "authorized_cleanup", defaults=defaults,
                             authorization={"action": action.id, "member": action.member_id, "date": action.date})
        elif operation.stage == "preserving":
            _complete(project, actor, state, value, operation, fresh, fresh_start=False)
        elif operation.stage == "authorized_cleanup" and value.oid == remote_checked:
            try:
                if remote_error is not None:
                    _hold(project, fresh)
                    raise remote_error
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
    normal = snapshot.lists.get(list_id or "")
    if not project.cfg.normalization or normal is None or normal.closed:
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
    history: set[str] = set()
    log = project.paths.kankan_dir / "log.jsonl"
    if log.exists():
        for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if (isinstance(event, dict) and isinstance(event.get("card"), str)
                    and (event.get("event") in {"activated", "integrated"}
                         or (event.get("event") == "transition" and event.get("kind") in {
                             "analysis-complete", "question", "question-done", "implemented", "handoff",
                             "reviewed", "changes", "testsfailed", "block", "resolved"}))):
                history.add(event["card"])
    for card_id in sorted(candidate_ids | pending):
        try:
            _card(project, actor, card_id, history)
        except (KankanError, OSError) as err:
            project.log("normalization_reset_failed", card=card_id, error=str(err))
