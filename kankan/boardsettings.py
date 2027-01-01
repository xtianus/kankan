"""Phase setting cards at run time (agents technical §3.2–§3.6): the
durable judgement of the ``kankan`` list, the feedback journal, the shared settings poll, the effective agent types of
each phase and the model checks.

Model checks reuse the probe runner of ``kankan.modelcheck`` (``PolledCommand``, the isolated directories and the
output sanitization) and keep their results in the versioned cache ``~/.cache/kankan/v2/model-checks.json`` (locked by
``model-checks.lock``), shared by the projects of the machine. A check never runs
under a lock: ``run_needed_checks`` runs them in a background thread; their results reach the setting cards at the
next ``poll`` or ``refresh`` (``record_checks``)."""

from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import json
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Iterable, Literal, Mapping, Optional, Union

from kankan.boardreader import LIVE, max_age
from kankan.config import FileLockTimeout, Paths, atomic_write_json, file_lock, project_lock, read_json
from kankan.errors import KankanError, Status
from kankan.modelcheck import CheckSandbox, PolledCommand, check_sandbox, classify, confirm_logged_out, tail
from kankan.refstore import INTEGRATION_PREFIX
from kankan.trello import Card, Checklist, SettingsRead, marker
from kankan import boardconfig, fastpoll_titles, messages, notify, settingtree
from kankan.adapters import (Adapter, absent_harness, adapter_types, expand, installed, lacks_models, load_adapter,
                             named_catalog, optional_harness, catalog_levels, catalog_unread, program)
from kankan.boardconfig import KEYS, OPTIONAL_KEYS, PARTNERS, PHASES, TEAMREVIEW, CardSpec, SettingsState
from kankan.model_catalog import AgentType, moved_type, offered_types, parse_type

if TYPE_CHECKING:
    from kankan.project import Project

Origin = Literal["card", "seed", "card invalid: seed"]
# claude-model-checks T§2: ``limit`` (a usage limit), ``logged_out`` (confirmed by the login check) and ``failed`` (an
# unrecognized failure) come from a harness whose checks are classified (``classified``); all but ``ok`` and
# ``rejected`` are retried
CheckStatus = Literal["ok", "rejected", "timeout", "needed", "limit", "logged_out", "failed"]
CACHED = ("ok", "rejected", "timeout", "limit", "logged_out", "failed")
RESULT_FORMAT = 2  # a classified check result; a classified harness's `rejected` without it is checked again
DEFAULT_MAX = 5  # the maximum of a type given to `up` without one, or enabled only on its card (harness-enable F§4)
KEEP_COMMENTS = 10  # kankan's latest comments kept on a setting card (agents T§3.2)
VERSION_TTL = 60.0  # seconds a harness version observed by the checks is trusted before it is observed again


# ---------------------------------------------------------------------- configuration and state

def configured(agents: Mapping[str, Any], phase: str) -> list[tuple[str, str]]:
    """(harness, seed) of each type ``kankan up`` saved for ``phase`` (``config.json`` ``agents.phases``, agents
    T§7.1), in the order of ``up``."""
    phases = agents.get("phases") if isinstance(agents, Mapping) else None
    entries = phases.get(phase) if isinstance(phases, Mapping) else None
    result: list[tuple[str, str]] = []
    for entry in entries if isinstance(entries, list) else []:
        name = entry.get("type") if isinstance(entry, Mapping) else None
        if isinstance(name, str) and "-" in name:
            result.append((name.split("-", 1)[0], name))
    return result


def saved_teammates(agents: Mapping[str, Any]) -> list[str]:
    """The teammates ``kankan up`` saved (``agents.teamreview``), the seeds of ``Team Review Agents``."""
    return saved_optional(agents, TEAMREVIEW)


def saved_partners(agents: Mapping[str, Any]) -> list[str]:
    """The partners ``kankan up`` saved (``agents.partners``), the seeds of ``Partner Agents`` (strong-weak T§2)."""
    return saved_optional(agents, PARTNERS)


def saved_optional(agents: Mapping[str, Any], key: str) -> list[str]:
    """The types ``kankan up`` saved for an optional card (``agents.<key>``)."""
    names = agents.get(key) if isinstance(agents, Mapping) else None
    return [name for name in names if isinstance(name, str) and "-" in name] if isinstance(names, list) else []


def adapters_for(project: Project) -> dict[str, Adapter]:
    """Every harness with an adapter; ``config_error`` when one is invalid (agents T§2.1), except an optional one
    (Devin, devin-harness F§4 "Errors"): it is left out, as if not installed, and the other harnesses go on;
    ``parse_type`` and ``kankan doctor`` report its error."""
    adapters: dict[str, Adapter] = {}
    for harness in adapter_types(project.main_checkout):
        try:
            adapters[harness] = load_adapter(project.main_checkout, harness)
        except KankanError as error:
            if not optional_harness(harness):
                raise
            project.log("adapter_invalid", harness=harness, error=error.message)
    return adapters


@dataclasses.dataclass(frozen=True)
class View:
    """One saved reading of the settings and the adapters, shared by everything a dispatch pass judges by it
    (inspector-selection T§2)."""
    state: SettingsState
    adapters: dict[str, Adapter]


def view(project: Project) -> View:
    return View(load(project), adapters_for(project))


def specs(project: Project, state: SettingsState, adapters: Mapping[str, Adapter]) -> dict[str, CardSpec]:
    """The setting cards of agents T§3.1 with harness-enable T§3: every card has a checklist per harness with an
    adapter, on a phase card those configured for the phase first; a phase ``kankan up`` never named has none."""
    agents = project.cfg.agents
    known = adapter_types(project.main_checkout, installed_only=False)
    absent = tuple(harness for harness in known if harness not in adapters)

    def offered(harness: str) -> tuple[str, ...]:
        adapter = adapters.get(harness)
        return tuple(t.name for t in offered_types(adapter)) if adapter else ()

    def levels(names: Iterable[str]) -> dict[str, Any]:
        """``parts`` and ``levels`` of the harnesses whose adapter names its models (devin-harness T§6)."""
        found: dict[str, dict[str, tuple[str, ...]]] = {}
        for harness in names:
            adapter = adapters.get(harness)
            if adapter is not None and named_catalog(adapter):
                found[harness] = {t.name: tuple(adapter.models[t.model].get("levels", ())) for t in offered_types(adapter)}
        return {"parts": found, "levels": {harness: catalog_levels(adapters[harness]) for harness in found}}

    result: dict[str, CardSpec] = {}
    for phase in PHASES:
        types = dict(configured(agents, phase))
        if not types:
            result[phase] = CardSpec(phase, {}, {})
            continue
        harnesses = {harness: offered(harness) for harness in (*types, *adapters) if harness in adapters}
        leaving = () if phase in state.switched else tuple(harness for harness in known if harness not in types)
        result[phase] = CardSpec(phase, harnesses, {harness: types.get(harness) for harness in (*harnesses, *absent)},
                                 absent=absent, leaving=leaving, **levels(harnesses))
    for key in OPTIONAL_KEYS:
        seeds = {name.split("-", 1)[0]: name for name in saved_optional(agents, key)}
        result[key] = CardSpec(key, {harness: offered(harness) for harness in adapters},
                               {harness: seeds.get(harness) for harness in (*adapters, *absent)}, optional=True,
                               absent=absent, **levels(adapters))
    return {key: dataclasses.replace(spec, moved=_moved(state, spec, adapters)) for key, spec in result.items()}


def _moved(state: SettingsState, spec: CardSpec, adapters: Mapping[str, Adapter]) -> dict[str, tuple[str, tuple[str, ...]]]:
    """``CardSpec.moved``: the types in force that their harness no longer offers and another of its program does."""
    paths = state.paths.get(str(state.settings.get(spec.key, {}).get("card_id")), {})
    found: dict[str, tuple[str, tuple[str, ...]]] = {}
    for harness, name in boardconfig.in_force(state, spec).items():
        if name and harness in spec.harnesses and name not in spec.harnesses[harness] and moved_type(name, adapters):
            entry = paths.get(harness) or {}
            found[harness] = (name, tuple(entry.get("path") or ()) if entry.get("type") == name else ())
    return found


def _path(paths: Paths) -> Path:
    return paths.kankan_dir / "board-settings.json"


def load(project: Project) -> SettingsState:
    return _load(project.paths)


def _load(paths: Paths) -> SettingsState:
    try:
        return SettingsState.from_dict(read_json(_path(paths), {}))
    except (OSError, ValueError, TypeError, KeyError):
        return SettingsState()


def harnesses_on_cards(paths: Paths, agents: Mapping[str, Any]) -> list[str]:
    """The harnesses with a type in force on a setting card (``doctor``, harness-enable T§5), read without a board. The
    types an earlier version left on a phase card not converted yet do not count."""
    state = _load(paths)
    found: list[str] = []
    for key in KEYS:
        named = {harness for harness, _ in configured(agents, key)}
        for harness, name in state.settings.get(key, {}).get("value", {}).items():
            if name and (key in OPTIONAL_KEYS or key in state.switched or harness in named):
                found.append(harness)
    return list(dict.fromkeys(found))


def _save(project: Project, state: SettingsState) -> None:
    atomic_write_json(_path(project.paths), state.to_dict())


def kankan_list(project: Project) -> str:
    return project.cfg.lists["kankan"]


def owned_branches(project: Project) -> frozenset[str]:
    """The integration branches with an ownership ref: their control cards are reserved (workflow T§4.4)."""
    return frozenset(ref[len(INTEGRATION_PREFIX):] for ref in project.refs.list_raw(INTEGRATION_PREFIX))


# ---------------------------------------------------------------------- judgement and feedback

def _projection(project: Project, read: SettingsRead) -> tuple[dict[str, str], dict[str, dict[str, Any]]]:
    """The logical names of ``read``'s cards and the title journal's rename acknowledgements, from one view of the
    journal taken after the read (fast-poll-indicator T§4)."""
    journal = fastpoll_titles.view(project)
    return fastpoll_titles.effective_names(read.cards, journal), fastpoll_titles.title_acks(project, journal)


def apply_read(project: Project, read: SettingsRead, *, write: bool = True) -> boardconfig.Evaluation:
    """Judge ``read`` and, with ``write``, save the result (under the project lock)."""
    effective_names, title_acks = _projection(project, read)
    adapters = adapters_for(project)
    branches = owned_branches(project)
    evidence = _evidence(project, read, effective_names=effective_names, title_acks=title_acks) if write else {}
    error = project.cfg.labels["error"]

    def evaluate() -> boardconfig.Evaluation:
        state = load(project)
        previous = boardconfig.activity(state.last_date) if state.last_date else None
        trusted = read.list_available and read.response_date is not None and \
            (previous is None or read.response_date >= previous)
        if trusted:
            for card in read.cards:
                state.cards.setdefault(card.id, {})["observed_error"] = error in card.label_ids
        all_specs = specs(project, state, adapters)
        if write:
            # devin-harness T§5: a type renamed by the Devin list is renamed before the judgement, which then reads
            # the unchanged path as the value in force rather than as the user's choice
            _renames(project, state, all_specs, adapters)
        result = boardconfig.evaluate(read, state, all_specs, branches, evidence,
                                      effective_names=effective_names, title_acks=title_acks)
        if write:
            _save(project, result.state)
        return result
    if not write:
        return evaluate()
    with project_lock(project.paths):
        result = evaluate()
    if read.list_available:
        fastpoll_titles.retire_observed(project, read.cards)
    return result


def _evidence(project: Project, read: SettingsRead, *, effective_names: Optional[Mapping[str, str]] = None,
              title_acks: Optional[Mapping[str, Any]] = None) -> dict[str, Optional[list[boardconfig.UserTick]]]:
    """Setting-confirmation T§1: the board members' ticks and unticks of each settled setting card whose activity
    changed since its history was last covered; None for a card whose history could not be read. Reads Trello, so it
    runs before the project lock, on a lock-free copy of the state: ``boardconfig.evaluate`` filters the ticks again
    against the current cursor."""
    evidence: dict[str, Optional[list[boardconfig.UserTick]]] = {}
    if not read.list_available or read.response_date is None:
        return evidence
    state = load(project)
    for card in read.cards:
        name = (effective_names or {}).get(card.id, card.name)
        entry = state.cards.get(card.id, {}).get("confirm")
        if card.closed or entry is None or entry["key"] != boardconfig.BY_TITLE.get(name) \
                or entry["covered"] == card.last_activity:
            continue
        settled = boardconfig.settled_activity(card, state.trees, title_acks, effective_name=name)
        if settled is None or (read.response_date - settled).total_seconds() < boardconfig.SETTLE_SECONDS:
            continue
        try:
            me = notify.kankan_member_id(project)
            evidence[card.id] = [
                boardconfig.UserTick(action.id, action.date, str((action.data.get("checklist") or {}).get("id") or ""))
                for action in project.board.check_item_history(card.id, entry["since"]) if action.member_id != me]
        except KankanError as err:
            project.log("settings_history_failed", card=card.id, error=err.message)
            evidence[card.id] = None
    return evidence


def _prune(project: Project, card_id: str) -> None:
    comments = project.board.thread(card_id, LIVE)
    me = notify.kankan_member_id(project)
    # Alerts own their pruning (agents T§10); the repair notices of withdrawn ticks and flat conversions are kept.
    eligible = [c for c in comments if c.member_id == me and re.search(r"`kankan:(?!help`|alert-|retick-|tree-)[^`]+`\s*$", c.text)]
    for comment in eligible[:-KEEP_COMMENTS]:
        project.trello.delete_comment(card_id, comment.id)


def _pending_action(project: Project, ident: str) -> tuple[Optional[dict[str, Any]], dict[str, Any]]:
    """Under the project lock: the pending action ``ident`` (None when done meanwhile) and a copy of its card's
    record."""
    with project_lock(project.paths):
        state = load(project)
        action = next((a for a in state.pending if a["id"] == ident), None)
        record = dict(state.cards.get(action["card_id"], {})) if action else {}
        return (dict(action) if action else None), record


def _finish_action(project: Project, action: Mapping[str, Any], changes: Mapping[str, Any], *,
                   prune: bool = False) -> None:
    """Under the project lock: apply ``changes`` to the card's current record and drop the action."""
    with project_lock(project.paths):
        state = load(project)
        record = state.cards.get(action["card_id"])
        if record is not None:
            record.update(changes)
        state.pending = [a for a in state.pending if a["id"] != action["id"]]
        if prune:
            state.pending.append(dataclasses.asdict(boardconfig.SettingsAction(
                "prune-" + action["id"], "prune", action["card_id"], action["revision"])))
        _save(project, state)


def _drain_one(project: Project, ident: str) -> None:
    error = project.cfg.labels["error"]
    action, record = _pending_action(project, ident)
    if action is None:
        return
    card_id, kind = action["card_id"], action["kind"]
    card = project.board.card(card_id, LIVE)
    if card is None:
        _finish_action(project, action, {})
        return
    if kind == "add_error" and record.get("invalid"):
        if error in card.label_ids and not (record.get("error_confirmed") or record.get("error_write_started")):
            # The label appeared after the judgement, before our first write: it belongs to a person.
            _finish_action(project, action, {"owned_error": False, "observed_error": True})
            return
        with project_lock(project.paths):  # recorded before the write: a crash after it still owns the label
            state = load(project)
            current = state.cards.get(card_id)
            if current is not None:
                current["error_write_started"] = True
                _save(project, state)
        project.trello.add_label(card_id, error)
        _finish_action(project, action, {"error_confirmed": True, "observed_error": True})
    elif kind == "remove_error" and not record.get("invalid") and record.get("owned_error"):
        changes: dict[str, Any] = {"owned_error": False, "error_confirmed": False, "error_write_started": False}
        if record.get("error_confirmed") or record.get("error_write_started"):
            project.trello.remove_label(card_id, error)
            changes["observed_error"] = False
        _finish_action(project, action, changes)
    elif kind == "comment":
        me = notify.kankan_member_id(project)
        existing = next((c for c in project.board.thread(card_id, LIVE)
                         if c.member_id == me and c.text.rstrip().endswith(marker(ident))), None)
        if not existing:
            mention = notify.mention(project, card_id) if record.get("invalid") and action.get("mention", True) else ""
            project.trello.add_comment(card_id, action["text"] + ("\n" + mention if mention else ""), ident,
                                       member_id=me)
        _finish_action(project, action, {}, prune=True)
    else:
        _finish_action(project, action, {})


def drain_actions(project: Project) -> None:
    """Post the pending feedback (agents T§3.2): the project lock is taken only to read an action and to record what
    was done, never across a Trello read or write; the comments are idempotent through their op-id marker. One failed
    action never blocks the others. ``settings-feedback.lock`` keeps one drainer at a time."""
    with file_lock(project.paths.kankan_dir / "settings-feedback.lock", what="settings feedback lock"):
        with project_lock(project.paths):
            pending = load(project).pending
            ids = [a["id"] for a in pending]
        for ident in ids:
            try:
                _drain_one(project, ident)
            except KankanError as err:
                project.log("settings_feedback_failed", action=ident, error=err.message)
        with project_lock(project.paths):
            pruning = [a for a in load(project).pending if a["kind"] == "prune"]
        for action in pruning:
            try:
                _prune(project, action["card_id"])
                with project_lock(project.paths):
                    state = load(project)
                    state.pending = [a for a in state.pending if a["id"] != action["id"]]
                    _save(project, state)
            except KankanError as err:
                project.log("settings_prune_failed", card=action["card_id"], error=err.message)


def ensure_alerts_members(project: Project, read: SettingsRead) -> None:
    """Workflow T§20.1: each open `Alerts` card of the ``kankan`` list gets members once, whatever
    ``add_card_members`` says, and the other cards of the list never do. A card is recorded in ``members_done`` only
    when nothing more is due, so a Trello failure retries at the next read; the IDs of other cards, recorded by an
    earlier version, are dropped."""
    if not read.list_available:
        return
    present = {card.id for card in read.cards if not card.closed and card.name == messages.ALERTS_TITLE}
    done = set(load(project).members_done)
    handled = {card_id for card_id in sorted(present - done) if notify.ensure_members(project, card_id, always=True)}
    if handled or done - present:
        with project_lock(project.paths):
            state = load(project)
            state.members_done = sorted((set(state.members_done) | handled) & present)
            _save(project, state)


def _judge(project: Project, read: SettingsRead) -> None:
    apply_read(project, read)
    ensure_alerts_members(project, read)
    record_checks(project)
    drain_actions(project)


def poll(project: Project, interval: Optional[int] = None, *, observe: bool = True) -> Optional[KankanError]:
    """The settings read of the dispatcher (and of a launcher while no dispatcher runs): at most one per ``interval``
    for the project, reserved under the project lock (agents T§3.2). The interval is ``settings_poll_seconds``, or
    ``fast_poll_seconds`` while a setting card's fast-poll window is open (fast-poll T§5). After a successful read,
    the read's cards feed the fast-poll windows (``fastpoll.observe``). Never raises a Trello or configuration error:
    it is logged and returned (None when the read succeeded or was not due)."""
    from kankan import fastpoll
    if interval is None:
        interval = fastpoll.settings_interval(project)
    last = load(project).last_fast_read  # lock-free pre-check: callers poll often, the reservation is rarely due
    if last is not None and time.time() - last < interval:
        return None
    now = time.time()
    with project_lock(project.paths):
        state = load(project)
        if state.last_fast_read is not None and now - state.last_fast_read < interval:
            return None
        state.last_fast_read = now
        _save(project, state)
    try:
        snap = project.board.snapshot(max_age(interval))
        list_id = kankan_list(project)
        info = snap.lists.get(list_id)
        read = (SettingsRead(sorted((card for card in snap.cards.values() if card.list_id == list_id),
                                    key=lambda card: card.pos), snap.response_date, True)
                if info is not None and not info.closed else SettingsRead([], None, False))
        _judge(project, read)
        tree_step(project, read)
        if observe:
            fastpoll.observe(project, snap)
    except KankanError as err:
        project.log("settings_read_failed", error=err.message)
        return err
    return None


# ---------------------------------------------------------------------- choice trees (setting-tree T§4, T§6)

def apply_tree_ops(project: Project, card_id: str, checklist_id: str, ops: list[settingtree.Op]) -> None:
    """The writes of ``settingtree.edits`` (C8), in their order."""
    for op in ops:
        if op.kind == "create":
            project.trello.create_check_item(checklist_id, op.name, op.ticked, op.pos, card_id=card_id)
        elif op.kind == "tick":
            project.trello.set_check_item(card_id, op.item_id, op.ticked)
        elif op.kind == "move":
            project.trello.move_check_item(card_id, op.item_id, op.pos)
        else:
            project.trello.delete_check_item(checklist_id, op.item_id, card_id=card_id)


def record_tree(project: Project, card_id: str, user_activity: str, replaced: Iterable[str] = ()) -> None:
    """Setting-tree T§3, T§4 step 5: read the card back after kankan's tree writes and keep the activity they left,
    so that the judgement waits for the user's last activity, not for kankan's. ``replaced`` are the IDs of the
    checklists whose path kankan replaced: the ticks made on them so far get no confirmation (setting-confirmation
    T§3)."""
    card = project.board.card(card_id, LIVE)
    if card is None or card.closed or boardconfig.activity(user_activity) is None:
        return
    with project_lock(project.paths):
        state = load(project)
        effective = fastpoll_titles.effective_name(card, fastpoll_titles.view(project))
        state.trees[card_id] = {"user_activity": user_activity, "own_activity": card.last_activity,
                                "own_fp": boardconfig.inputs_fingerprint(card, effective_name=effective)}
        confirm = state.cards.get(card_id, {}).get("confirm")
        if confirm is not None:
            confirm["replaced"].update({checklist_id: card.last_activity for checklist_id in replaced})
        _save(project, state)


def stored_path(project: Project, card_id: str, harness: str) -> Optional[tuple[str, list[str]]]:
    """devin-harness T§6: the type in force of ``harness`` on the card and its shown path, as kankan last wrote or
    judged it complete; None when unknown."""
    entry = load(project).paths.get(card_id, {}).get(harness)
    if not isinstance(entry, dict) or not isinstance(entry.get("type"), str) or not isinstance(entry.get("path"), list):
        return None
    return entry["type"], [str(item) for item in entry["path"]]


def remember_path(project: Project, card_id: str, harness: str, type_name: str, path: list[str]) -> None:
    """Record ``type_name`` and its ``path`` as the card's for ``harness`` (``stored_path``), under the project lock."""
    entry = {"type": type_name, "path": list(path)}
    with project_lock(project.paths):
        state = load(project)
        if state.paths.get(card_id, {}).get(harness) != entry:
            state.paths.setdefault(card_id, {})[harness] = entry
            _save(project, state)


def tree_target(spec: CardSpec, in_force: Optional[str], harness: str, tree: settingtree.Tree) -> Optional[str]:
    """The type of a path kankan writes in place of an unusable choice: the value in force when still offered,
    otherwise the seed when offered, otherwise none (the empty tree)."""
    for candidate in (in_force, spec.seeds.get(harness)):
        if candidate is not None and candidate in tree.offered:
            return candidate
    return None


# harness-enable T§6, what kankan writes on a checklist: a type (its path), OPEN (the ticked switch with the first level)
# or None (disabled)
OPEN: tuple[()] = ()
Target = Union[str, tuple[()], None]


def tree_layout(harness: str, tree: settingtree.Tree, target: Target) -> settingtree.Layout:
    return settingtree.layout_of(harness, tree, tree.path_of(target) if isinstance(target, str) else target)


def tree_entries(checklist: Checklist) -> list[settingtree.Entry]:
    return [(item.name, item.state == "complete", item.pos) for item in checklist.items]


NO_TREE = settingtree.Tree.of(())  # of a harness whose adapter is not loaded


def _tree_plan(card: Card, spec: CardSpec, values: boardconfig.Values) -> list[tuple[Checklist, list[settingtree.Op],
                                                                                       Optional[str]]]:
    """For each checklist of ``card``: the writes that bring it to its layout, and the conversion comment of a flat
    checklist with an unusable tick (setting-tree T§4 step 2, T§6). Invalid checklists are left alone. The checklist
    of a ``leaving`` harness is brought to the unticked switch, and so is that of an ``absent`` one whose switch is
    unticked (harness-enable T§6)."""
    plan: list[tuple[Checklist, list[settingtree.Op], Optional[str]]] = []
    for harness in spec.absent:
        matches = [c for c in card.checklists if c.name == harness]
        leaving = harness in spec.leaving
        if len(matches) == 1 and (leaving or not settingtree.enabled(tree_entries(matches[0]), harness,
                                                                     bool(values.get(harness)))):
            ops = settingtree.edits(matches[0].items, tree_layout(harness, NO_TREE, None), tick_path=leaving)
            if ops:
                plan.append((matches[0], ops, None))
    for harness, offered in spec.harnesses.items():
        matches = [c for c in card.checklists if c.name == harness]
        if len(matches) != 1:
            continue
        checklist = matches[0]
        tree = spec.tree(harness)
        in_force = values.get(harness)
        read = settingtree.read(tree, tree_entries(checklist), harness, bool(in_force))
        comment: Optional[str] = None
        if harness in spec.leaving:
            ops = settingtree.edits(checklist.items, tree_layout(harness, tree, None), tick_path=True)
        elif read.kind == "flat":
            ticked = [boardconfig.item_name(i.name) for i in checklist.items
                      if i.state == "complete" and "-" in boardconfig.item_name(i.name)]
            if len(ticked) == 1 and ticked[0] in offered:
                target: Target = ticked[0]
            elif in_force is None:
                target = None  # none is a real value (a disabled harness): keep it
            else:
                target = (tree_target(spec, in_force, harness, tree) if ticked else None) or OPEN
            if ticked and target != ticked[0] or len(ticked) > 1:
                shown = boardconfig.display_one(None, spec.key) if target is None else \
                    boardconfig.display({harness: target or None}, spec.key)
                comment = messages.SETTINGS_TREE_CONVERTED.format(harness=harness, target=shown)
            ops = settingtree.edits(checklist.items, tree_layout(harness, tree, target), tick_path=True)
        elif read.kind == "invalid":
            continue
        else:
            ops = settingtree.edits(checklist.items, read.layout)
        if ops:
            plan.append((checklist, ops, comment))
    return plan


def tree_step(project: Project, read: SettingsRead) -> None:
    """Setting-tree T§4: bring the checklists of the setting cards of ``read`` to their layout, and convert the flat
    ones (T§6). Skipped while ``up`` or ``doctor`` holds the construction lock. Each card is read live before the
    writes; the user's activity of that read is kept for the judgement (``record_tree``)."""
    from kankan import settings_setup
    if not read.list_available:
        return
    with contextlib.ExitStack() as stack:
        try:
            stack.enter_context(settings_setup.construction_lock(project, blocking=False))
        except FileLockTimeout:
            return  # `up` or `doctor` is building: the next poll steps
        state = load(project)
        all_specs = specs(project, state, adapters_for(project))
        building = {intent.get("card_id") for intent in state.construction.values()}
        effective_names, _ = _projection(project, read)
        titles: dict[str, int] = {}
        for card in read.cards:
            name = effective_names.get(card.id, card.name)
            if not card.closed:
                titles[name] = titles.get(name, 0) + 1
        for card in read.cards:
            name = effective_names.get(card.id, card.name)
            key = boardconfig.BY_TITLE.get(name)
            if key is None or key not in all_specs or card.closed or titles[name] > 1 \
                    or card.id in building or key in state.construction:
                continue
            spec = all_specs[key]
            _remember_complete(project, state, card, spec)
            if _tree_plan(card, spec, boardconfig.in_force(state, spec)) and not _tree_card(project, card.id, spec):
                continue
            if key in PHASES and spec.harnesses and key not in state.switched:
                with project_lock(project.paths):
                    state = load(project)
                    mark_switched(state, spec)
                    _save(project, state)


def mark_switched(state: SettingsState, spec: CardSpec) -> None:
    """harness-enable T§7: every checklist of phase card ``spec`` has its switch. The types an earlier version left for
    the harnesses that ``kankan up`` does not name go, and from here on the card decides which harnesses serve the
    phase. The caller saves."""
    if spec.key not in PHASES or spec.key in state.switched:
        return
    value = state.settings.get(spec.key, {}).get("value", {})
    for harness in spec.leaving:
        value.pop(harness, None)
    state.switched.append(spec.key)


def _remember_complete(project: Project, state: SettingsState, card: Card, spec: CardSpec) -> None:
    """devin-harness T§6 "Catalog changes": the complete paths of a named catalog's checklists, as judged, recorded
    (``stored_path``) so that a path the catalog later moves or withdraws is still recognized."""
    for harness in spec.parts:
        matches = [c for c in card.checklists if c.name == harness]
        if len(matches) != 1 or harness in spec.leaving:
            continue
        read = settingtree.read(spec.tree(harness), tree_entries(matches[0]), harness,
                                bool(boardconfig.in_force(state, spec).get(harness)))
        path = [item for _, item in read.path]
        if read.kind == "complete" and read.type is not None and \
                state.paths.get(card.id, {}).get(harness) != {"type": read.type, "path": path}:
            remember_path(project, card.id, harness, read.type, path)


def tree_user_activity(project: Project, card: Card, trees: Mapping[str, Any], effective_name: str, *,
                       title_acks: Optional[Mapping[str, Any]] = None) -> str:
    acks = title_acks if title_acks is not None else fastpoll_titles.title_acks(project)
    settled = boardconfig.settled_activity(card, trees, acks,
                                           effective_name=effective_name)
    return (settled.isoformat()
            if settled is not None and settled != boardconfig.activity(card.last_activity)
            else card.last_activity)


def _tree_card(project: Project, card_id: str, spec: CardSpec) -> bool:
    """Write the plan of the card as read live; False when the card is gone."""
    live = project.board.card(card_id, LIVE)
    if live is None or live.closed:
        return False
    state = load(project)
    eff = fastpoll_titles.effective_name(live, fastpoll_titles.view(project))
    plan = _tree_plan(live, spec, boardconfig.in_force(state, spec))
    if not plan:
        return True
    user_activity = tree_user_activity(project, live, state.trees, eff)
    for checklist, ops, comment in plan:
        apply_tree_ops(project, card_id, checklist.id, ops)
        if comment:
            project.trello.comment_once(card_id, comment, f"tree-{card_id}-{checklist.id}")
    record_tree(project, card_id, user_activity)
    return True


def refresh(project: Project) -> SettingsRead:
    """A live judgement (``doctor``, ``up``, ``status``); errors propagate."""
    read = project.board.settings_cards(kankan_list(project), LIVE)
    _judge(project, read)
    return read


# ---------------------------------------------------------------------- effective values (agents T§3.5)

def _effective(project: Project, state: SettingsState, adapters: Mapping[str, Adapter], phase: str,
               harness: str) -> tuple[AgentType, Origin]:
    seed = dict(configured(project.cfg.agents, phase)).get(harness)
    record = state.settings.get(phase, {})
    values = record.get("value", {})
    stored = values.get(harness)
    if harness in values and stored is None:
        seed = None  # disabled on the card
    if stored:
        try:
            return parse_type(stored, adapters), "card"
        except KankanError:
            pass  # withdrawn by the catalog: the card is judged again and the seed stands in meanwhile
    if seed is None:
        raise KankanError(Status.CONFIG_ERROR, messages.SETTINGS_NO_SEED.format(phase=phase, harness=harness))
    try:
        agent_type = parse_type(seed, adapters)
    except KankanError as err:
        raise KankanError(Status.CONFIG_ERROR, messages.SETTINGS_SEED_INVALID.format(
            phase=phase, harness=harness, type=seed, error=err.message))
    invalid = bool(stored) or bool(record.get("invalid") and record.get("card_id"))
    return agent_type, "card invalid: seed" if invalid else "seed"


def effective(project: Project, phase: str, harness: str) -> tuple[AgentType, Origin]:
    """The type ``harness`` runs in ``phase``: the value in force of the phase card, or the seed while the card was
    never valid. ``config_error`` when the harness has neither (it does not serve the phase)."""
    return _effective(project, load(project), adapters_for(project), phase, harness)


def serving(project: Project, phase: str, state: Optional[SettingsState] = None) -> list[str]:
    """harness-enable T§5: the harnesses with a type in force on the card of ``phase``: those ``kankan up`` named for
    it, in its order, then those enabled only on the card, in kankan's harness order. No adapter is loaded."""
    types = dict(configured(project.cfg.agents, phase))
    if not types:
        return []
    state = load(project) if state is None else state
    values = {**types, **state.settings.get(phase, {}).get("value", {})}
    others = [harness for harness in adapter_types(project.main_checkout, installed_only=False) if harness not in types] \
        if phase in state.switched else []
    return [harness for harness in (*types, *others) if values.get(harness)]


def phase_types(project: Project, phase: str, seen: Optional[View] = None) -> list[AgentType]:
    """The types of ``phase`` (agents T§3.5): the effective type of each serving harness, in the order of ``serving``.
    A harness without a usable type is left out and logged. ``seen``: the settings view to read, else a fresh one."""
    names = serving(project, phase) if seen is None else serving(project, phase, seen.state)
    seen = seen or view(project)
    state, adapters = seen.state, seen.adapters
    result: list[AgentType] = []
    for harness in names:
        try:
            result.append(_effective(project, state, adapters, phase, harness)[0])
        except KankanError as err:
            project.log("settings_type_unavailable", phase=phase, harness=harness, error=err.message)
    return result


def teammates(project: Project, seen: Optional[View] = None) -> list[AgentType]:
    """The teammates of team review: per harness, the type ticked in force on `Team Review Agents`, or the saved
    teammates while the card was never valid."""
    return optional_types(project, TEAMREVIEW, seen)


def partners(project: Project, seen: Optional[View] = None) -> list[AgentType]:
    """The partners of strong-weak collaboration: per harness, the type ticked in force on `Partner Agents`, or the
    saved partners while the card was never valid (strong-weak T§2)."""
    return optional_types(project, PARTNERS, seen)


def optional_types(project: Project, key: str, seen: Optional[View] = None) -> list[AgentType]:
    """The types ticked in force on an optional card (``OPTIONAL_KEYS``), one per harness at most."""
    seen = seen or view(project)
    state, adapters = seen.state, seen.adapters
    spec = specs(project, state, adapters)[key]
    result: list[AgentType] = []
    for harness, name in boardconfig.in_force(state, spec).items():
        if name:
            try:
                result.append(parse_type(name, adapters))
            except KankanError as err:
                project.log("settings_type_unavailable", phase=key, harness=harness, error=err.message)
    return result


def absence_reasons(project: Project, seen: View, harness: str) -> list[str]:
    """Inspector-selection T§2: why no setting card gives ``harness`` a usable type, by the settings in force. Each card
    that accounts for it counts once: a choice in progress, else an explicit disablement, else a configured choice that
    cannot be resolved. A phase ``kankan up`` never named, an unswitched phase that does not name ``harness`` and an
    optional choice never set disable nothing. With no such card the harness is unconfigured."""
    progress: list[str] = []
    disabled: list[str] = []
    unavailable: list[str] = []
    for key in KEYS:
        record = seen.state.settings.get(key, {})
        stored = record.get("value", {})
        if key in PHASES:
            types = dict(configured(project.cfg.agents, key))
            if not types or harness not in types and key not in seen.state.switched:
                continue
            seed = types.get(harness)
        else:
            seed = {name.split("-", 1)[0]: name for name in saved_optional(project.cfg.agents, key)}.get(harness)
        card = boardconfig.TITLES[key]
        if harness in (record.get("progress") or ()):
            progress.append(card)
        elif harness in stored and stored[harness] is None:
            if key in PHASES or seed:
                disabled.append(card)
        else:
            choice = stored.get(harness)
            names = (choice, seed) if key in PHASES and choice != seed else (choice or seed,)
            for name in filter(None, names):
                try:
                    parse_type(name, seen.adapters)
                except KankanError:
                    unavailable.append(messages.INSPECTOR_TYPE_UNAVAILABLE.format(type=name, card=card))
                else:
                    break
    reasons: list[str] = []
    if progress:
        reasons.append(messages.STATUS_NOT_IN_USE.format(harness=harness, card=", ".join(progress)))
    if disabled:
        reasons.append(messages.INSPECTOR_DISABLED.format(harness=harness, cards=", ".join(disabled)))
    reasons.extend(unavailable)
    return reasons or [messages.INSPECTOR_UNCONFIGURED.format(harness=harness)]


def effective_lines(project: Project) -> list[str]:
    """What ``status``, ``up`` and ``doctor`` print: each effective value with its origin (agents T§3.4), and the
    harnesses without one, disabled or with their choice in progress (harness-enable T§9)."""
    state, adapters = load(project), adapters_for(project)
    all_specs = specs(project, state, adapters)
    lines: list[str] = []

    def choosing(key: str, harness: str) -> bool:
        return harness in (state.settings.get(key, {}).get("progress") or ())

    for phase in PHASES:
        for harness, name in boardconfig.in_force(state, all_specs[phase]).items():
            if name is None:
                lines.append(messages.STATUS_NOT_IN_USE.format(harness=harness, card=all_specs[phase].title)
                             if choosing(phase, harness)
                             else messages.SETTINGS_EFFECTIVE_DISABLED.format(phase=phase, harness=harness))
                continue
            try:
                agent_type, origin = _effective(project, state, adapters, phase, harness)
                lines.append(messages.SETTINGS_EFFECTIVE.format(phase=phase, harness=harness, type=agent_type.name,
                                                                origin=origin))
            except KankanError as err:
                lines.append(err.message)
    for key in OPTIONAL_KEYS:
        record = state.settings.get(key, {})
        stored = record.get("value", {})
        seed_origin: Origin = "card invalid: seed" if record.get("invalid") and record.get("card_id") else "seed"
        for harness, name in boardconfig.in_force(state, all_specs[key]).items():
            if name is None and choosing(key, harness):
                lines.append(messages.STATUS_NOT_IN_USE.format(harness=harness, card=all_specs[key].title))
                continue
            origin = "card" if harness in stored else seed_origin
            template = messages.SETTINGS_EFFECTIVE if name else messages.SETTINGS_EFFECTIVE_NONE
            lines.append(template.format(phase=key, harness=harness, type=name, origin=origin))
    return lines


# ---------------------------------------------------------------------- model checks (agents T§3.6)

def checks_dir() -> Path:
    return Path.home() / ".cache" / "kankan" / "v2"


def check_cache_path() -> Path:
    return checks_dir() / "model-checks.json"


def _read_checks() -> dict[str, Any]:
    """The cache; anything unreadable is empty, unknown keys are kept and ignored."""
    try:
        data = json.loads(check_cache_path().read_text())
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    for name in ("versions", "results"):
        if not isinstance(data.get(name, {}), dict):
            data[name] = {}
    return data


def _change_checks(fn: Callable[[dict[str, Any]], None]) -> None:
    with file_lock(checks_dir() / "model-checks.lock", what="model check cache lock"):
        data = _read_checks()
        data.setdefault("versions", {})
        data.setdefault("results", {})
        fn(data)
        atomic_write_json(check_cache_path(), data)


def _version_key(adapter: Adapter) -> str:
    return json.dumps([adapter.type, adapter.version_command])


def _template_hash(adapter: Adapter) -> str:
    return hashlib.sha256(json.dumps(adapter.model_check).encode()).hexdigest()[:16]


def _check_key(adapter: Adapter, version: str, agent_type: AgentType) -> str:
    """Harness, harness version, ``model_check`` template, model and effort (agents T§3.6)."""
    return hashlib.sha256(json.dumps([adapter.type, version, adapter.model_check, agent_type.model,
                                      agent_type.effort]).encode()).hexdigest()


def _observed(adapter: Adapter, data: Optional[Mapping[str, Any]] = None) -> Optional[dict[str, Any]]:
    entry = (data if data is not None else _read_checks()).get("versions", {}).get(_version_key(adapter))
    return entry if isinstance(entry, dict) and isinstance(entry.get("version"), str) else None


def _result(adapter: Adapter, agent_type: AgentType, data: Optional[Mapping[str, Any]] = None) -> Optional[dict[str, Any]]:
    """The cached result for the harness's current version, None when a check is needed: none was made, it was made
    before the harness last changed to this version (a return to an earlier version checks again), or it is an
    unclassified rejection of a harness whose checks are now classified (claude-model-checks T§2)."""
    data = data if data is not None else _read_checks()
    observed = _observed(adapter, data)
    if not observed or not observed["version"]:
        return None
    entry = data.get("results", {}).get(_check_key(adapter, observed["version"], agent_type))
    if not isinstance(entry, dict) or entry.get("status") not in CACHED:
        return None
    if classified(adapter) and entry["status"] == "rejected" and entry.get("format") != RESULT_FORMAT:
        return None
    if _number(entry.get("started")) < _number(observed.get("since")):
        return None
    return entry


def _number(value: Any) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


def check_status(project: Project, agent_type: AgentType, *, seen: Optional[View] = None) -> CheckStatus:
    """The model check of ``agent_type`` for its harness's current version: a read of the cache, no process, no lock
    of the project. ``needed`` when there is none (or the harness version is not known yet)."""
    try:
        adapter = (seen.adapters.get(agent_type.harness) if seen is not None
                   else load_adapter(project.main_checkout, agent_type.harness))
    except KankanError:
        return "needed"
    entry = _result(adapter, agent_type) if adapter is not None else None
    status: CheckStatus = entry["status"] if entry else "needed"
    return status


def _observe_version(adapter: Adapter) -> str:
    observed = _observed(adapter)
    if observed and time.time() - float(observed.get("observed", 0)) < VERSION_TTL:
        return str(observed["version"])
    started = time.time()
    command = PolledCommand(adapter.version_command, adapter.model_check_timeout_seconds)
    while True:
        finished, code = command.poll_exit()
        if finished:
            break
        time.sleep(0.02)
    command.output.seek(0)
    version = command.output.read(4096).decode("utf-8", "replace").strip() if code == 0 and not command.timed_out else ""
    command.output.close()

    def put(data: dict[str, Any]) -> None:
        old = data["versions"].get(_version_key(adapter))
        old = old if isinstance(old, dict) else {}
        if _number(old.get("observed")) > started:
            return  # a newer observation finished first
        # ``since``: when the harness changed to its last known version; a result started earlier is not for it
        known, since = old.get("known", old.get("version") or ""), _number(old.get("since"))
        if version and version != known:
            known, since = version, started
        data["versions"][_version_key(adapter)] = {"version": version, "observed": started, "known": known,
                                                   "since": since}
    _change_checks(put)
    return version


def _due(entry: Optional[Mapping[str, Any]], force: bool, login_entry: Optional[Mapping[str, Any]] = None) -> bool:
    """Whether a check is due: none for this version, ``force``, a retryable result whose ``retry_at`` has come, or a
    confirmed logout once the harness logged in again after that check (``login_entry``: the project's login record
    of the harness; while login handling holds the block, the logout is not checked again)."""
    if entry is None or force:
        return True
    status = entry.get("status")
    if status in ("timeout", "limit", "failed"):
        return _number(entry.get("retry_at")) <= time.time()
    if status == "logged_out":
        from kankan import login
        login_entry = login_entry or {}
        recovered = login._parse(login_entry.get("recovered_at"))
        return not login_entry.get("since") and recovered is not None and recovered > _number(entry.get("started"))
    return False


def _login_entry(project: Project, harness: str) -> dict[str, Any]:
    from kankan import login
    entry = (login.load(project.paths).get("harnesses") or {}).get(program(harness))
    return entry if isinstance(entry, dict) else {}


def _run_check(adapter: Adapter, agent_type: AgentType, version: str, *, force: bool = False,
               login_entry: Optional[Mapping[str, Any]] = None) -> Optional[dict[str, Any]]:
    """One check in an empty temporary directory with a private home (agents T§3.6); None when another process runs
    the same check or, once its lock is held, the check is no longer due (another process has just made it)."""
    import fcntl
    key = _check_key(adapter, version, agent_type)
    lock_path = checks_dir() / "model-check-locks" / f"{key}.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_CLOEXEC, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return None
        current = _result(adapter, agent_type)
        if current is not None and current.get("version") == version and not _due(current, force, login_entry):
            return None
        started = time.time()
        sandbox = check_sandbox(adapter.model_check_home)
        try:
            entry = _probe(adapter, agent_type, sandbox)
        finally:
            sandbox.cleanup()
        now = time.time()
        entry.update({
            "harness": adapter.type, "version": version, "template": _template_hash(adapter),
            "model": agent_type.model, "effort": agent_type.effort, "started": started,
            "at": datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")})
        if classified(adapter):
            entry["format"] = RESULT_FORMAT
        if entry["status"] in ("timeout", "limit", "failed"):
            reset = entry.get("reset")
            entry["retry_at"] = reset if isinstance(reset, float) and reset > now \
                else now + adapter.model_check_retry_seconds

        def put(data: dict[str, Any]) -> None:
            old = data["results"].get(key)
            if isinstance(old, dict) and _number(old.get("started")) > started:
                return  # a check started later has already finished: it is the current evidence
            data["results"][key] = entry
        _change_checks(put)
        return entry
    finally:
        os.close(fd)


def classified(adapter: Adapter) -> bool:
    """Whether ``adapter``'s checks are classified (claude-model-checks T§1): it has ``model_rejected`` patterns, or
    it names its models from a catalog (Devin, devin-harness T§9), whose offered models exist, so that an unrecognized
    failure (a logout, a limit) is retried and never read as a rejection."""
    return bool(adapter.model_rejected) or named_catalog(adapter)


def _probe(adapter: Adapter, agent_type: AgentType, sandbox: CheckSandbox) -> dict[str, Any]:
    """Run the probe in ``sandbox`` and read its outcome (claude-model-checks T§1): ``status`` and, by status, the
    redacted ``message`` of a rejection or the ``cause`` and optional ``reset`` (epoch seconds) of a usage limit. A
    harness whose checks are not ``classified`` keeps the earlier reading: any failed exit is a rejection."""
    work = sandbox.work.name
    command = PolledCommand(expand(adapter.model_check, model=agent_type.model, effort=agent_type.effort),
                            adapter.model_check_timeout_seconds, cwd=work, env=sandbox.env, output_dir=work)
    try:
        if command.process is None:
            return {"status": "timeout", "message": "cannot run the model check"}
        while True:
            finished, code = command.poll_exit()
            if finished:
                break
            time.sleep(0.05)
        if command.timed_out:
            return {"status": "timeout", "message": ""}
        if not classified(adapter):
            return {"status": "ok", "message": ""} if code == 0 else \
                {"status": "rejected", "message": sandbox.message(command.output)}
        probe = classify(adapter, tail(command.output), agent_type.model, agent_type.effort,
                         datetime.now(timezone.utc))
    finally:
        command.output.close()
    if probe.auth and confirm_logged_out(adapter.login_check, adapter.login_check_out, cwd=work, env=sandbox.env):
        return {"status": "logged_out", "message": ""}
    if probe.cause is not None:
        return {"status": "limit", "message": "", "cause": probe.cause,
                "reset": probe.reset.timestamp() if probe.reset is not None else None}
    if probe.rejection is not None:
        return {"status": "rejected", "message": sandbox.redact(probe.rejection)}
    return {"status": "ok" if code == 0 else "failed", "message": ""}


def effective_types(project: Project) -> list[AgentType]:
    """Every type in force: the types of each phase, the teammates and the partners, each once."""
    found: dict[str, AgentType] = {}
    for phase in PHASES:
        for agent_type in phase_types(project, phase):
            found.setdefault(agent_type.name, agent_type)
    for key in OPTIONAL_KEYS:
        for agent_type in optional_types(project, key):
            found.setdefault(agent_type.name, agent_type)
    return list(found.values())


def run_checks(project: Project, *, force: bool = False,
               checked: Callable[[str, CheckStatus], None] | None = None) -> dict[str, CheckStatus]:
    """Run the checks the effective types need, in this thread (``doctor`` in the foreground, with ``force`` every
    one); never under a lock. Returns the status of each type by name. ``checked`` is called with each type's name
    and status in turn, as soon as its check has run or was not due, before the next type's check."""
    adapters = adapters_for(project)
    types = effective_types(project)
    versions = {harness: _observe_version(adapters[harness]) for harness in {t.harness for t in types} if harness in adapters}
    logins = {harness: _login_entry(project, harness) for harness in versions}
    statuses: dict[str, CheckStatus] = {}
    for agent_type in types:
        adapter, version = adapters.get(agent_type.harness), versions.get(agent_type.harness)
        if adapter is not None and version and _due(_result(adapter, agent_type), force, logins.get(agent_type.harness)):
            entry = _run_check(adapter, agent_type, version, force=force, login_entry=logins.get(agent_type.harness))
            project.log("model_check", type=agent_type.name, version=version,
                        status=entry["status"] if entry else "busy")
        status = statuses[agent_type.name] = check_status(project, agent_type)
        if checked is not None:
            checked(agent_type.name, status)
    return statuses


_RUNNING: dict[str, threading.Thread] = {}
_RUNNING_GUARD = threading.Lock()


def run_needed_checks(project: Project) -> threading.Thread:
    """Start the needed checks in a background thread (one per project and process; a call while it runs returns
    it): checks never delay ``HOLD``, user moves or stop requests (agents F§4.5). The thread never raises; it logs."""
    key = str(project.paths.kankan_dir)

    def body() -> None:
        try:
            run_checks(project)
        except Exception as err:  # noqa: BLE001 - a background check never ends its process
            project.log("model_checks_failed", error=f"{type(err).__name__}: {err}")
    with _RUNNING_GUARD:
        running = _RUNNING.get(key)
        if running is not None and running.is_alive():
            return running
        thread = threading.Thread(target=body, name="kankan-model-checks", daemon=True)
        _RUNNING[key] = thread
        thread.start()
        return thread


def record_checks(project: Project) -> None:
    """Bring the model checks of the types in force to the board (agents T§3.6, claude-model-checks T§3): a rejected
    type sets `Error` on its setting cards with the harness's message, from whichever process ran its check, and any
    other result clears the rejection kankan recorded; a usage limit opens or keeps the harness's limit episode, whose
    alert is posted once; a confirmed logout is handed to the login handling. Posting and the login record are
    written after the project lock is released."""
    adapters = adapters_for(project)
    logins: dict[str, dict[str, Any]] = {}
    with project_lock(project.paths):
        data = _read_checks()  # read under the lock: an episode is never converged from an older snapshot
        state = load(project)
        all_specs = specs(project, state, adapters)
        results: dict[str, dict[str, Optional[dict[str, Any]]]] = {}  # harness -> type name -> result
        changed = False
        renamed = _renames(project, state, all_specs, adapters)
        changed |= bool(renamed)
        for key, spec in all_specs.items():
            card_id = state.settings.get(key, {}).get("card_id")
            entries: dict[str, tuple[str, Optional[dict[str, Any]]]] = {}
            costs: dict[str, str] = {}
            for harness, name in boardconfig.in_force(state, spec).items():
                adapter = adapters.get(harness)
                agent_type = None
                if adapter is not None and name:
                    try:
                        agent_type = parse_type(name, adapters)
                    except KankanError:
                        agent_type = None
                if adapter is None or agent_type is None or name is None:
                    continue
                changed |= _remember(state, key, harness, agent_type, adapter)
                if _refused(state, key, harness, agent_type, adapter):
                    costs[harness] = name
                entry = _result(adapter, agent_type, data)
                results.setdefault(harness, {})[name] = entry
                entries[harness] = (name, entry)
            if card_id:
                changed |= _record_costs(state, key, card_id, costs)
                changed |= _record_probes(state, key, card_id, entries)
        changed |= _converge_episodes(state, results, adapters)
        due_alerts = []
        for episode in state.limit_episodes.values():
            if episode.get("alert") is None:
                episode["alert"] = "claimed"  # one alert per episode, claimed before it is posted
                due_alerts.append(dict(episode))
                changed = True
        for harness, by_type in results.items():
            logins[harness] = {name: entry for name, entry in by_type.items()
                               if entry is not None and entry["status"] == "logged_out"}
        if changed:
            _save(project, state)
    for harness, found in logins.items():
        if found:
            _mark_logged_out(project, harness, found)
    for episode in due_alerts:
        from kankan import alerts
        harness = str(episode["id"]).rsplit("-", 1)[0]
        alerts.post(project, "model_check_limit", messages.MODEL_CHECK_LIMIT_ALERT.format(
            reason=limit_text(episode), harness=messages.HARNESS_CLI.get(harness, harness)), episode=episode["id"])


# ---------------------------------------------------------------------- Devin: renames and free models (devin-harness)

def _remember(state: SettingsState, key: str, harness: str, agent_type: AgentType, adapter: Adapter) -> bool:
    """devin-harness T§5, T§8: record the model UID of the type in force of a named catalog and, the first time kankan
    sees that type in force, whether its model was free then (``chosen_free``)."""
    if not named_catalog(adapter):
        return False
    changed = False
    models = state.models.setdefault(key, {})
    if models.get(harness) != agent_type.model:
        models[harness] = agent_type.model
        changed = True
    chosen = state.chosen_free.setdefault(key, {})
    if chosen.get(harness, {}).get("type") != agent_type.name:
        model = adapter.models.get(agent_type.model)
        chosen[harness] = {"type": agent_type.name, "free": bool(model and model.get("cost") == "free")}
        changed = True
    return changed


def _refused(state: SettingsState, key: str, harness: str, agent_type: AgentType, adapter: Adapter) -> bool:
    """devin-harness T§8: the type in force was chosen while free and its model is no longer free."""
    chosen = state.chosen_free.get(key, {}).get(harness, {})
    model = adapter.models.get(agent_type.model)
    return bool(chosen.get("type") == agent_type.name and chosen.get("free") and model is not None
                and model.get("cost") == "paid")


def cost_refused(project: Project, key: str, agent_type: AgentType, seen: Optional[View] = None) -> bool:
    """devin-harness T§8: ``agent_type`` is the type in force of card ``key`` and refused for its cost: the harness
    takes no new card there (no teammate or partner attempt on an optional card). Besides the refusal the judgement
    of the setting card recorded, the current catalog is read: a reading that found the model paid refuses it before
    the next judgement records it."""
    state = seen.state if seen else load(project)
    card_id = state.settings.get(key, {}).get("card_id")
    costs = state.cards.get(card_id, {}).get("costs", {}) if card_id else {}
    return costs.get(agent_type.harness) == agent_type.name or _refused_now(project, state, key, agent_type, seen)


def _refused_now(project: Project, state: SettingsState, key: str, agent_type: AgentType,
                 seen: Optional[View] = None) -> bool:
    """devin-harness T§8: the refusal judged from the cached catalog, read only for a type chosen while free."""
    chosen = state.chosen_free.get(key, {}).get(agent_type.harness, {})
    if chosen.get("type") != agent_type.name or not chosen.get("free"):
        return False
    try:
        adapter = (seen.adapters.get(agent_type.harness) if seen is not None
                   else load_adapter(project.main_checkout, agent_type.harness))
    except KankanError:
        return False
    return adapter is not None and _refused(state, key, agent_type.harness, agent_type, adapter)


def _record_costs(state: SettingsState, key: str, card_id: str, costs: Mapping[str, str]) -> bool:
    """devin-harness T§8: the cost refusals of one setting card (``costs``: harness -> type), a comment for each new
    one."""
    def comment(harness: str, name: str) -> tuple[str, str]:
        return (boardconfig.fingerprint([card_id, harness, name, "no-longer-free"]),
                messages.SETTINGS_NO_LONGER_FREE.format(harness=harness, type=name))
    return _record_cause(state, key, card_id, "costs", costs, comment)


def _record_cause(state: SettingsState, key: str, card_id: str, cause: str, entries: Mapping[str, str],
                  comment: Callable[[str, str], tuple[str, str]]) -> bool:
    """Bring ``cause`` of a setting card's record to ``entries`` (harness -> type): the comment (op-id, text) of each new
    entry (a notifying comment, workflow F§14.1: it gets ``notify.mention``), `Error` with the card's validity.
    Whether it changed."""
    record = state.cards.setdefault(card_id, {})
    before = dict(record.get(cause, {}))
    if before == dict(entries):
        return False
    record[cause] = dict(entries)
    record["invalid"] = boardconfig.card_invalid(record)
    revision = state.settings.get(key, {}).get("revision", 0)
    for harness, name in entries.items():
        if before.get(harness) != name:
            ident, text = comment(harness, name)
            state.pending.append(dataclasses.asdict(boardconfig.SettingsAction(ident, "comment", card_id, revision, text)))
    _converge_error(state, card_id, record, revision, [cause, dict(entries)])
    return True


def _missing_programs(project: Project, state: SettingsState, adapters: Mapping[str, Adapter]
                      ) -> dict[str, dict[str, str]]:
    """Per card key, the types in force (harness -> type) that cannot run: their program is not installed, or their
    harness has no model in the catalog read (agy-quota-groups T§2); before that reading it is not judged. A harness
    left out because its list is invalid is not one of them: ``doctor`` reports its error."""
    def missing(harness: str) -> bool:
        adapter = adapters.get(harness)
        if adapter is not None:
            return not installed(adapter)
        if not absent_harness(project.main_checkout, harness):
            return False
        return not lacks_models(project.main_checkout, harness) or not catalog_unread(harness)

    values = {key: boardconfig.in_force(state, spec) for key, spec in specs(project, state, adapters).items()}
    gone = {harness for harness in {h for by_harness in values.values() for h, name in by_harness.items() if name}
            if missing(harness)}
    return {key: {harness: name for harness, name in by_harness.items() if name and harness in gone}
            for key, by_harness in values.items()}


def record_installed(project: Project) -> None:
    """harness-enable T§8: `Error` and a comment on each setting card with a type in force whose program is not
    installed, or whose harness has no model (agy-quota-groups T§2), removed once it can run or the type is no longer
    in force. Only the dispatcher calls it: its ``PATH`` is the
    one the instances get. Skipped with ``KANKAN_SKIP_PREFLIGHT=1``, like ``agents_up.preflight``."""
    if os.environ.get("KANKAN_SKIP_PREFLIGHT") == "1":
        return
    adapters = adapters_for(project)

    def due(state: SettingsState) -> list[tuple[str, str, dict[str, str]]]:
        found = []
        for key, entries in _missing_programs(project, state, adapters).items():
            card_id = state.settings.get(key, {}).get("card_id")
            if card_id and state.cards.get(card_id, {}).get("missing", {}) != entries:
                found.append((key, str(card_id), entries))
        return found

    if not due(load(project)):
        return

    def comment(harness: str, name: str) -> tuple[str, str]:
        # numbered by time: a program removed again later is told again
        ident = boardconfig.fingerprint([harness, name, "not-installed", time.time_ns()])
        if lacks_models(project.main_checkout, harness):
            return ident, messages.SETTINGS_NO_MODELS.format(type=name, harness=harness)
        return ident, messages.SETTINGS_NOT_INSTALLED.format(type=name, harness=harness,
                                                             program=_program(project, harness))

    with project_lock(project.paths):
        state = load(project)
        for key, card_id, entries in due(state):
            _record_cause(state, key, card_id, "missing", entries, comment)
        _save(project, state)
    drain_actions(project)


def _program(project: Project, harness: str) -> str:
    """The missing program of ``harness``: its parent's when an inheriting harness lacks that one, else its own; the
    name of its program when the adapter cannot be read."""
    main = program(harness)
    try:
        if main != harness:
            parent = load_adapter(project.main_checkout, main, names=False)
            if not installed(parent):
                return parent.command[0]
        return load_adapter(project.main_checkout, harness, names=False).command[0]
    except (KankanError, IndexError):
        return main


def _converge_error(state: SettingsState, card_id: str, record: dict[str, Any], revision: int, cause: Any) -> None:
    kind = None
    if record["invalid"] and not record.get("observed_error"):
        record["owned_error"] = True
        kind = "add_error"
    elif not record["invalid"] and record.get("owned_error"):
        kind = "remove_error"
    if kind:
        state.pending = [a for a in state.pending
                         if a["card_id"] != card_id or a["kind"] not in ("add_error", "remove_error")]
        ident = boardconfig.fingerprint([card_id, revision, kind, cause])
        state.pending.append(dataclasses.asdict(boardconfig.SettingsAction(ident, kind, card_id, revision)))


def accept_cost(project: Project, key: str, agent_type: AgentType) -> bool:
    """devin-harness T§8 "End": ``kankan up`` names ``agent_type`` for card ``key`` while its cost refusal is active:
    record that the user accepts the cost, end the refusal (`Error` removed when nothing else holds) and comment
    ``SETTINGS_COST_ACCEPTED``. False when no refusal of that type is active. Under the project lock."""
    with project_lock(project.paths):
        state = load(project)
        card_id = state.settings.get(key, {}).get("card_id")
        record = state.cards.get(card_id, {}) if card_id else {}
        costs = dict(record.get("costs", {}))
        if not card_id or (costs.get(agent_type.harness) != agent_type.name
                           and not _refused_now(project, state, key, agent_type)):
            return False
        state.chosen_free.setdefault(key, {})[agent_type.harness] = {"type": agent_type.name, "free": False}
        costs.pop(agent_type.harness, None)
        _record_costs(state, key, card_id, costs)
        revision = state.settings.get(key, {}).get("revision", 0)
        ident = boardconfig.fingerprint([card_id, agent_type.name, "cost-accepted", time.time_ns()])
        state.pending.append(dataclasses.asdict(boardconfig.SettingsAction(
            ident, "comment", card_id, revision, messages.SETTINGS_COST_ACCEPTED.format(type=agent_type.name))))
        _save(project, state)
    return True


def _renames(project: Project, state: SettingsState, all_specs: Mapping[str, CardSpec],
             adapters: Mapping[str, Adapter]) -> list[tuple[str, str, str]]:
    """devin-harness T§5 "Renames": a type in force (card value or seed) of a named catalog that no longer parses but
    whose recorded model UID is offered under another name is replaced by that name, in ``board-settings.json`` and
    in ``config.json``'s saved types, with the comment ``SETTINGS_RENAMED`` on the card. Under the project lock.
    Returns ``(key, old, new)`` for each rename."""
    renamed: list[tuple[str, str, str]] = []
    for key, spec in all_specs.items():
        for harness, name in boardconfig.in_force(state, spec).items():
            adapter = adapters.get(harness)
            uid = state.models.get(key, {}).get(harness)
            if adapter is None or not named_catalog(adapter) or not name or not uid or uid not in adapter.models:
                continue
            try:
                parse_type(name, adapters)
                continue
            except KankanError:
                pass
            new = next((t.name for t in offered_types(adapter) if t.model == uid), None)
            if new is None or new == name:
                continue
            value = state.settings.get(key, {}).get("value", {})
            if value.get(harness) == name:
                value[harness] = new
            chosen = state.chosen_free.get(key, {}).get(harness)
            if chosen and chosen.get("type") == name:
                chosen["type"] = new
            _rename_saved(project, key, name, new)
            card_id = state.settings.get(key, {}).get("card_id")
            if card_id:
                ident = f"rename-{card_id}-{boardconfig.name_hash(uid)}-{new}"
                revision = state.settings.get(key, {}).get("revision", 0)
                state.pending.append(dataclasses.asdict(boardconfig.SettingsAction(
                    ident, "comment", card_id, revision, messages.SETTINGS_RENAMED.format(harness=harness, old=name, new=new))))
            project.log("settings_renamed", key=key, harness=harness, old=name, new=new, model=uid)
            renamed.append((key, name, new))
    return renamed


def _rename_saved(project: Project, key: str, old: str, new: str) -> None:
    """The saved types of ``kankan up`` (``config.json`` ``agents``: the seeds) renamed ``old`` -> ``new`` for card
    ``key``. The caller holds the project lock."""
    from kankan.config import save_config
    cfg = project.reload_config()
    agents = cfg.agents if isinstance(cfg.agents, dict) else {}
    changed = False
    if key in PHASES:
        for entry in (agents.get("phases") or {}).get(key) or []:
            if isinstance(entry, dict) and entry.get("type") == old:
                entry["type"] = new
                changed = True
    elif isinstance(agents.get(key), list):
        agents[key] = [new if name == old else name for name in agents[key]]
        changed = new in agents[key]
    if changed:
        cfg.agents = agents
        save_config(project.paths, cfg)
        project.cfg.agents = agents


def _rejection_id(card_id: str, harness: str, probe: Mapping[str, Any]) -> str:
    """The op-id of a rejection comment: the probe with sorted keys, as ``board-settings.json`` stores it, so the id of
    a probe read back matches the id it was queued with."""
    return boardconfig.fingerprint([card_id, harness, dict(sorted(probe.items())), "rejected"])


def _record_probes(state: SettingsState, key: str, card_id: str,
                   entries: Mapping[str, tuple[str, Optional[dict[str, Any]]]]) -> bool:
    """The rejections of one setting card (``key``): its ``probes``, a comment for each new one, the pending comment
    of each one that no longer holds cancelled, and `Error` added or removed with the card's validity."""
    record = state.cards.setdefault(card_id, {})
    probes = dict(record.get("probes", {}))
    before = dict(probes)
    for harness in list(probes):
        if harness not in entries:
            probes.pop(harness)
    for harness, (name, entry) in entries.items():
        if entry is not None and entry["status"] == "rejected":
            probes[harness] = {"type": name, "version": entry.get("version", ""), "message": str(entry.get("message", ""))}
        else:
            probes.pop(harness, None)
    if probes == before:
        return False
    record["probes"] = probes
    record["invalid"] = boardconfig.card_invalid(record)
    revision = state.settings.get(key, {}).get("revision", 0)
    obsolete = {_rejection_id(card_id, harness, probe)
                for harness, probe in before.items() if probes.get(harness) != probe}
    state.pending = [a for a in state.pending if not (a["kind"] == "comment" and a["id"] in obsolete)]
    template = messages.SETTINGS_REJECTED_BY_KEY.get(key, messages.SETTINGS_REJECTED)
    for harness, probe in probes.items():
        if before.get(harness) != probe:
            ident = _rejection_id(card_id, harness, probe)
            text = template.format(harness=harness, type=probe["type"], message=probe["message"])
            state.pending.append(dataclasses.asdict(boardconfig.SettingsAction(ident, "comment", card_id, revision, text)))
    kind = None
    if record["invalid"] and not record.get("observed_error"):
        record["owned_error"] = True
        kind = "add_error"
    elif not record["invalid"] and record.get("owned_error"):
        kind = "remove_error"
    if kind:
        state.pending = [a for a in state.pending
                         if a["card_id"] != card_id or a["kind"] not in ("add_error", "remove_error")]
        ident = boardconfig.fingerprint([card_id, revision, kind, probes])
        state.pending.append(dataclasses.asdict(boardconfig.SettingsAction(ident, kind, card_id, revision)))
    return True


def _converge_episodes(state: SettingsState, results: Mapping[str, Mapping[str, Optional[dict[str, Any]]]],
                       adapters: Mapping[str, Adapter]) -> bool:
    """claude-model-checks T§3: one active usage-limit episode per harness. A limit result of a type in force opens
    it or joins it; a contributing type leaves it once it passed, has another definitive outcome (a rejection, a
    confirmed logout) or is no longer in force, and the episode ends when none is left. A retry that fails without a
    new limit keeps the episode and its cause."""
    changed = False
    for harness in sorted(set(results) | set(state.limit_episodes)):
        by_type = results.get(harness, {})
        limited = {name: entry for name, entry in by_type.items() if entry is not None and entry["status"] == "limit"}
        episode = state.limit_episodes.get(harness)
        if episode is None:
            if not limited:
                continue
            state.limit_counter += 1
            episode = {"id": f"{harness}-{state.limit_counter}", "opened": time.time(), "contributors": [],
                       "cause": None, "reset": None, "alert": None}
            state.limit_episodes[harness] = episode
            changed = True
        contributors = set(episode["contributors"]) | set(limited)
        for name in list(contributors):
            entry = by_type.get(name)
            if name not in by_type or (entry is not None and entry["status"] in ("ok", "rejected", "logged_out")):
                contributors.discard(name)
        if not contributors:
            del state.limit_episodes[harness]
            changed = True
            continue
        update: dict[str, Any] = {"contributors": sorted(contributors)}
        if limited:
            newest = max(limited.values(), key=lambda entry: _number(entry.get("started")))
            update.update(cause=newest.get("cause"), reset=newest.get("reset"))
        if any(episode.get(name) != value for name, value in update.items()):
            episode.update(update)
            changed = True
    return changed


def _mark_logged_out(project: Project, harness: str, found: Mapping[str, dict[str, Any]]) -> None:
    """A confirmed logout found by a model check after the harness's last recovery starts the login handling (agents
    T§8) without an instance; an older one was already handled."""
    from kankan import login
    entry = _login_entry(project, harness)
    if entry.get("since"):
        return
    recovered = login._parse(entry.get("recovered_at")) or 0.0
    if any(_number(result.get("started")) > recovered for result in found.values()):
        adapter = adapters_for(project).get(harness)
        login.mark_out(project, harness, None, excerpt=messages.MODEL_CHECK_LOGGED_OUT,
                       login_files=adapter.login_files if adapter is not None else None)


def limit_blocks(project: Project) -> dict[str, dict[str, Any]]:
    """The harnesses whose new work the model checks' usage-limit episode pauses (claude-model-checks T§2), with the
    episode (``id``, ``cause``, ``reset``)."""
    return {harness: dict(episode) for harness, episode in load(project).limit_episodes.items()}


def limit_text(episode: Mapping[str, Any], harness: Optional[str] = None) -> str:
    """The reason of a usage-limit episode: the harness's command-line name, the cause and, when stated for that
    cause and still ahead, its reset."""
    harness = harness or str(episode.get("id", "")).rsplit("-", 1)[0]
    name = messages.HARNESS_CLI.get(harness, harness)
    cause = episode.get("cause") or "usage limit"
    reset = episode.get("reset")
    if isinstance(reset, (int, float)) and not isinstance(reset, bool) and reset > time.time():
        when = datetime.fromtimestamp(reset, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        return messages.MODEL_CHECK_LIMIT_RESET.format(name=name, cause=cause, reset=when)
    return messages.MODEL_CHECK_LIMIT.format(name=name, cause=cause)
