"""The administration commands (operations technical §5.2; agents technical §7.5): ``kankan instance recover``, ``kankan release --force``, ``kankan claims`` and
``kankan purge-remote``. Each runs its ref changes under the project lock and is recorded in the audit log; kills
and Trello calls happen outside the lock."""

from __future__ import annotations

import datetime
import os
import re
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from kankan import fastpoll_titles
from kankan import clock, gitutil
from kankan.boardreader import LIVE
from kankan.config import project_lock
from kankan.errors import KankanError, Status
from kankan.refstore import Op, RefValue, Update, card_ref, instance_ref
from kankan.tmux import Tmux
from kankan import cards, dispatcher, instances, instancestate, messages, prefix, tmux_names, worktrees
from kankan.cards import Record

if TYPE_CHECKING:
    from kankan.project import Project

_SHORT = re.compile(r"^(?:https?://trello\.com/c/)?([A-Za-z0-9]{8})(?:[/?#].*)?$")


def _without_session(value: RefValue) -> Dict[str, Any]:
    meta = {key: item for key, item in value.meta.items() if key != "nonce"}
    meta["session"] = None
    return meta


# ---------------------------------------------------------------------- instance recover (agents T§7.5)

def instance_recover(project: Project, instance: str, kill: bool = False, tmux: Optional[Tmux] = None
                     ) -> Dict[str, Any]:
    """With ``kill`` or for a paused instance whose supervisor gave up, end the session and its recorded processes
    (boot ID and start times checked; survivors: ``needs_action``); then, under the project lock, replace the instance ref's session with
    ``null`` by compare-and-swap, fencing every process of the old session; the ref and the records' holder stay, so
    the dispatcher restarts the instance and its launcher resumes the card. Each held card gets a comment (op-id
    ``admin-recover-<old ref oid>``)."""
    instances.parse_name(instance)
    with instances.recovery_lock(project, instance):
        proc = instances.read_proc(project, instance)
        given_up = bool(proc and proc.get("gave_up")) and dispatcher.not_starting(
            instancestate.load_state(project.paths, instance), project.settings.get("start_failure_threshold"))
        killed = kill or given_up
        value, fenced, held = _recover_instance(project, instance, killed, tmux, clear_gave_up=given_up)
    for card_id in held if fenced else ():
        try:
            project.trello.comment_once(card_id, messages.ADMIN_INSTANCE_RECOVERED.format(instance=instance),
                                        f"admin-recover-{value.oid}")
        except KankanError as err:
            project.log("comment_failed", card=card_id, error=err.message)
    return {"instance": instance, "killed": killed, "fenced": fenced, "cards": sorted(held)}


def _recover_instance(project: Project, instance: str, kill: bool, tmux: Optional[Tmux], *, clear_gave_up: bool
                      ) -> tuple[RefValue, bool, dict[str, RefValue]]:
    ref = instance_ref(instance)
    value = project.refs.read(ref)
    if value is None:
        raise KankanError(Status.USAGE_ERROR, messages.ADMIN_NO_INSTANCE.format(instance=instance))
    if kill:
        tmux = tmux or Tmux()
        proc = instances.read_proc(project, instance)
        try:
            targets = tmux_names.instance_session_targets(project, tmux, instance, str((proc or {}).get("tmux_session") or ""))
        except KankanError:
            targets = []
        with project_lock(project.paths):
            current = project.refs.read(ref)
            if current is None or current.oid != value.oid:
                raise KankanError(Status.INELIGIBLE, messages.ADMIN_REF_CHANGED.format(instance=instance))
        for target in targets:
            tmux.kill_session_id(target)
        survivors = instances.recover_recorded(project, instance, proc, kill_alive=True)
        if survivors:
            raise KankanError(Status.NEEDS_ACTION, messages.ADMIN_SURVIVORS.format(instance=instance, pids=survivors),
                              {"pids": survivors})
    with project_lock(project.paths):
        current = project.refs.read(ref)
        if current is None or current.oid != value.oid:
            raise KankanError(Status.INELIGIBLE, messages.ADMIN_REF_CHANGED.format(instance=instance))
        fenced = current.meta.get("session") is not None
        if fenced and not project.refs.update(ref, project.refs.write_blob(
                _without_session(current)), current.oid):
            raise KankanError(Status.INELIGIBLE, messages.ADMIN_REF_CHANGED.format(instance=instance))
        held = instances.held_records(project, instance)
        if clear_gave_up:
            instances.write_proc(project, instance, gave_up=False)
        instancestate.clear_start_failures(project.paths, instance)
        project.log("admin_instance_recover", instance=instance, kill=kill, old=value.oid, fenced=fenced,
                    session=value.meta.get("session"))
    return value, fenced, held


# ---------------------------------------------------------------------- release --force (operations T§5.2)

def _find_record(project: Project, card: str) -> RefValue:
    match = _SHORT.match(card.strip())
    if not match:
        raise KankanError(Status.USAGE_ERROR, messages.ADMIN_BAD_CARD.format(card=card))
    short = match.group(1)
    for card_id, value in cards.parse_records(project).items():
        if isinstance(value, KankanError):
            continue
        if value.meta.get("short") == short or card_id == short:
            return value
    raise KankanError(Status.USAGE_ERROR, messages.ADMIN_NO_RECORD.format(card=short))


def release_force(project: Project, card: str, force: bool) -> Dict[str, Any]:
    """Under the project lock: clear the record's holder (assignment, held, session and holder type with it;
    ``claim_order`` stays), in the same transaction as the holder's instance ref losing its session when ``holder``
    was set (fencing its agent commands and a pending ``integrate``); then detach the old holder's worktree when the
    instance is ``free`` or ``dead`` and the worktree is clean and on the card branch. After the lock, the card's
    title prefix is removed and the release commented. The card stays where it is."""
    if not force:
        raise KankanError(Status.USAGE_ERROR, messages.ADMIN_RELEASE_NEEDS_FORCE)
    with project_lock(project.paths):
        value = _find_record(project, card)
        record = Record.from_blob(value.meta)
        if cards.reassigning(record):  # limit-reassign T§4: its owner or the dispatcher completes the handover
            raise KankanError(Status.NEEDS_ACTION, messages.LIMIT_REASSIGN_PENDING.format(
                short=record.short, state=(record.limit_reassign or {}).get("state")))
        holder = record.holder
        new = record.evolve(holder=None, assignment=None, held=None, session=None, holder_type=None)
        ops: List[Op] = [Update(card_ref(record.card), project.refs.write_blob(new.to_dict()), value.oid)]
        if holder:
            ref = project.refs.read(instance_ref(holder)) if instances.NAME_RE.match(holder) else None
            if ref is not None and ref.meta.get("session") is not None:
                ops.append(Update(instance_ref(holder), project.refs.write_blob(_without_session(ref)), ref.oid))
        if not project.refs.transaction(ops):
            raise KankanError(Status.INELIGIBLE, messages.ADMIN_RECORD_CHANGED.format(card=record.short))
        detached = False
        # the liveness probe made under the lock we hold (``instances._liveness``), so no launcher occupies the
        # instance between the probe and the detach
        if holder and instances.NAME_RE.match(holder) and instances._liveness(project, holder) in ("free", "dead"):
            worktree = project.paths.worktree_root / holder
            if worktree.exists() and record.branch and worktrees.current_branch(worktree) == record.branch \
                    and not worktrees.dirty_files(worktree):
                worktrees.detach(worktree)
                detached = True
        project.log("admin_release", card=record.card, old_holder=holder, old=value.oid, detached=detached)
    # the Trello writes after the lock (workflow T§3.4), as a transition's comment: the prefix and the comment
    trello_card = project.board.card(record.card, LIVE)
    if trello_card is not None:
        fastpoll_titles.mutate_workflow_title(
            project, record.card, lambda eff: prefix.plain_title(eff) if prefix.plain_title(eff) != eff else None)
        try:
            project.trello.comment_once(record.card, messages.ADMIN_RELEASED, f"admin-release-{value.oid}")
        except KankanError as err:
            project.log("comment_failed", card=record.card, error=err.message)
    return {"card": record.card, "short": record.short, "old_holder": holder, "detached": detached}


# ---------------------------------------------------------------------- claims

def _age(updated: Optional[str]) -> str:
    if not updated:
        return "?"
    try:
        then = datetime.datetime.fromisoformat(updated.replace("Z", "+00:00"))
    except ValueError:
        return "?"
    seconds = max(0, int((clock.now() - then).total_seconds()))
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if seconds >= size:
            return f"{seconds // size}{unit}"
    return f"{seconds}s"


def claims(project: Project) -> List[Dict[str, Any]]:
    """Every record: card, stage, holder and its state, age (``updated``), card branch and integration branch."""
    rows: List[Dict[str, Any]] = []
    for card_id, value in sorted(cards.parse_records(project).items()):
        if isinstance(value, KankanError):
            rows.append({"card": card_id, "error": value.message})
            continue
        meta = value.meta
        holder = meta.get("holder")
        state: Optional[str] = None
        if holder and instances.NAME_RE.match(holder):
            # the state file only while the instance runs: a stopped instance's file keeps its last state
            state = instances.liveness(project, holder)
            if state == "alive":
                state = instancestate.load_state(project.paths, holder).state or state
        rows.append({"card": card_id, "short": meta.get("short"), "stage": meta.get("stage"), "kind": meta.get("kind"),
                     "holder": holder, "holder_state": state, "held": meta.get("held"),
                     "age": _age(meta.get("updated")), "branch": meta.get("branch"),
                     "integration_branch": meta.get("integration_branch") or project.cfg.integration_branch})
    return rows


def claims_text(rows: List[Dict[str, Any]]) -> str:
    if not rows:
        return messages.ADMIN_NO_CLAIMS
    lines = []
    for row in rows:
        if "error" in row:
            lines.append(f"{row['card']}: {row['error']}")
            continue
        holder = f"{row['holder']} ({row['holder_state'] or '?'}, {row['held']})" if row["holder"] else "-"
        lines.append(f"{row['short']} {row['stage']:<12} {holder:<40} {row['age']:>5}  "
                     f"{row['branch'] or '-'} -> {row['integration_branch']}")
    return "\n".join(lines)


# ---------------------------------------------------------------------- purge-remote

def purge_remote(project: Project, remote: str = "origin") -> Dict[str, Any]:
    """Delete from ``remote`` the ``refs/agent-*`` published by mistake. The pushes pass ``--no-verify``: this
    version's ``pre-push`` hook refuses ``refs/agent-*`` even with ``KANKAN_PUSH=1``, which they also set."""
    env = dict(os.environ, KANKAN_PUSH="1", GIT_TERMINAL_PROMPT="0")
    out = gitutil.out(project.paths.repo, ["ls-remote", remote, "refs/agent-*"], timeout=120, env=env)
    deleted = []
    for line in out.splitlines():
        ref = line.split("\t", 1)[1] if "\t" in line else ""
        if ref.startswith("refs/agent-"):
            gitutil.run(project.paths.repo, ["push", "--no-verify", "-q", remote, "--delete", ref], timeout=120,
                        env=env)
            deleted.append(ref)
    project.log("purge_remote", remote=remote, deleted=deleted)
    return {"remote": remote, "deleted": deleted}
