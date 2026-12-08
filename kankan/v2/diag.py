"""Diagnostics of version 0.2, adapted from ``kankan/diag.py``: ``kankan status`` (operations technical §9.1), the
rows of the owned `integration:` branches that ``status`` and ``doctor`` print, and ``kankan adapter check`` (agents
technical §2.4). ``kankan reconcile`` (operations technical §5.1) is in ``kankan/v2/reconcile.py``."""

from __future__ import annotations

import time
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from kankan import gitutil
from kankan.boardreader import max_age
from kankan.config import Paths, read_json
from kankan.errors import KankanError, Status
from kankan.refstore import INSTANCE_PREFIX
from kankan.trello import Card, Snapshot
from kankan.v2 import (adapters, boardsettings, cardsections, config, deps, dispatcherstate, ibranches, instances,
                       instancestate, login, messages, prefix, promptcache, tune, workflow, worktrees)

if TYPE_CHECKING:
    from kankan.tmux import Tmux
    from kankan.v2.project import Project


def _wall(value: Any) -> Optional[float]:
    """A time recorded as epoch seconds or as an ISO date."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return (parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)).timestamp()
    return None


def _clock(value: Any) -> Optional[str]:
    """``hh:mm`` local time of a recorded time, or None."""
    when = _wall(value)
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(when)) if when is not None else None


# ---------------------------------------------------------------------- integration branches (workflow T§15.6)

def integration_branches(project: Project) -> Dict[str, Any]:
    """The default integration branch and each owned `integration:` branch: whether it exists, its commits ahead of
    and behind the default integration branch, and the worktrees that have it checked out (a warning: only kankan may
    move it). A deleted owned branch is information: the next labelled card creates it again."""
    repo, default = project.paths.repo, project.cfg.integration_branch
    rows: List[Dict[str, Any]] = []
    default_exists = gitutil.rev(repo, f"refs/heads/{default}") is not None
    for branch in ibranches.owned(project.refs):
        row: Dict[str, Any] = {"branch": branch, "exists": gitutil.rev(repo, f"refs/heads/{branch}") is not None,
                               "ahead": None, "behind": None, "checked_out": []}
        if row["exists"]:
            if default_exists:
                row["ahead"], row["behind"] = ibranches.ahead_behind(repo, default, branch)
            row["checked_out"] = [str(path) for path in worktrees.branch_checked_out(repo, branch)]
        rows.append(row)
    checked = [str(path) for path in worktrees.branch_checked_out(repo, default)] if default_exists else []
    return {"default": default, "default_exists": default_exists, "default_checked_out": checked, "branches": rows}


def integration_lines(data: Dict[str, Any]) -> List[str]:
    lines: List[str] = []
    for row in data["branches"]:
        if not row["exists"]:
            lines.append(messages.STATUS_IBRANCH_DELETED.format(branch=row["branch"]))
        elif row["ahead"] is None:
            lines.append(messages.STATUS_IBRANCH_NO_DEFAULT.format(branch=row["branch"], default=data["default"]))
        else:
            lines.append(messages.STATUS_IBRANCH.format(branch=row["branch"], ahead=row["ahead"], behind=row["behind"],
                                                        default=data["default"]))
        for path in row["checked_out"]:
            lines.append(messages.STATUS_IBRANCH_CHECKED_OUT.format(branch=row["branch"], path=path))
    for path in data["default_checked_out"]:
        lines.append(messages.STATUS_IBRANCH_CHECKED_OUT.format(branch=data["default"], path=path))
    return lines


# ---------------------------------------------------------------------- status (operations T§9.1)

def _dispatcher(project: Project) -> Dict[str, Any]:
    state = dispatcherstate.load(project.paths)
    try:
        proc = read_json(project.paths.kankan_dir / "dispatcher.proc.json", None)
    except ValueError:
        proc = None
    at = _wall(state.cycle_at)
    return {"running": login.dispatcher_alive(project.paths), "cycle": state.cycle, "cycle_at": state.cycle_at,
            "cycle_age": int(time.time() - at) if at is not None else None,
            "gave_up": bool(isinstance(proc, dict) and proc.get("gave_up")),
            "stop_requested": state.stop_requested}


def _instance_row(project: Project, name: str, type_name: str, holds: List[str], snap: Snapshot,
                  adapter: Optional[adapters.Adapter]) -> Dict[str, Any]:
    try:
        state = instancestate.load_state(project.paths, name)
    except ValueError:
        state = instancestate.InstanceState()
    liveness = instances.liveness(project, name)
    proc = instances.read_proc(project, name) or {}
    row: Dict[str, Any] = {"instance": name, "type": type_name, "liveness": liveness,
                           "state": state.state if liveness == "alive" else None,
                           "gave_up": bool(proc.get("gave_up")), "stop_requested": state.stop_requested,
                           "cards": [{"card": card_id, "short": snap.cards[card_id].short if card_id in snap.cards
                                      else None} for card_id in holds],
                           "cache": None, "status_last": None, "status_silent": False, "blocked": []}
    if adapter is not None:
        when, exact = promptcache.expiry(project, name, adapter)
        row["cache"] = {"warm": when is not None and when > time.time(), "until": when, "exact": exact}
        if adapter.status is not None:
            row["status_last"] = state.status_last
            row["status_silent"] = state.status_silent
    screen = state.screen_blocked or {}
    since = _wall(screen.get("since"))
    if since is not None and time.time() - since >= project.settings.get("screen_blocked_minutes") * 60:
        row["blocked"].append({"kind": "unrecognized screen", "since": screen.get("since")})
    if state.worktree_blocked is not None:
        row["blocked"].append({"kind": "worktree dirty", "since": state.worktree_blocked.get("since"),
                               "files": state.worktree_blocked.get("files") or []})
    return row


def _dependency_notes(project: Project, snap: Snapshot, card: Card, record: Optional[Any]) -> List[Dict[str, str]]:
    """Workflow F§7.5: the dependencies of ``card`` that are in `Done` but integrated into another branch than the
    card's own integration branch, whose merge (`Kankan-Card: <dep>`) is not in the card's branch yet. `Done` cards
    have no record: the dependency's branch is its `integration:` label, else the default."""
    cfg = project.cfg
    labels = {label.id: label.name for label in snap.labels.values()}
    own, problems = ibranches.label_branch([labels.get(i, "") for i in card.label_ids], record,
                                           default=cfg.integration_branch, user=cfg.user_branch, store=project.refs)
    target = own or cfg.integration_branch
    if problems:
        return []
    by_short = {c.short: c for c in snap.cards.values()}
    notes: List[Dict[str, str]] = []
    from kankan.v2 import integrate
    for short in deps.dependencies(card):
        dep = by_short.get(short)
        if dep is None or dep.list_id != cfg.lists["done"]:
            continue
        names = ibranches.integration_labels([labels.get(i, "") for i in dep.label_ids])
        branch = ibranches.label_branch_name(names[0]) if len(names) == 1 else cfg.integration_branch
        if branch == target or not branch:
            continue
        if gitutil.rev(project.paths.repo, f"refs/heads/{target}") is not None \
                and integrate.card_merged(project.paths.repo, target, short) is not None:
            continue
        notes.append({"dependency": short, "branch": branch, "target": target})
    return notes


def status(project: Project, *, verbose: bool = False, tmux: Optional[Tmux] = None) -> Dict[str, Any]:
    """Operations technical §9.1: the dispatcher, per phase its types, instances and waiting cards (the reasons of the
    dispatcher's last cycle, for the cards still in that phase's list), the setting cards, the login state, the owned
    `integration:` branches, the settings problems, the board version and binding. The board is read at
    ``max_age(poll_seconds)``. ``verbose`` adds the last screen lines of the blocked instances."""
    cfg = project.reload_config()
    snap = project.board.snapshot(max_age(project.settings.get("poll_seconds")))
    board: Dict[str, Any] = {"version": config.BOARD_VERSION, "bound": True, "problem": None}
    try:
        config.check_registry(cfg, snap.desc)
    except config.BoardVersionError as err:
        board.update(version=err.board_version, problem=err.message)
    except KankanError as err:
        board.update(bound=False, problem=err.message)
    raw = cards_records(project)
    records = workflow.parse_records(raw)[0]
    try:
        loaded = boardsettings.adapters_for(project)
        adapter_error = None
    except KankanError as err:
        loaded, adapter_error = {}, err.message
    from kankan.v2 import dispatcher
    maxima = dispatcher.maxima(cfg.agents)
    reasons = dispatcherstate.load(project.paths).reasons
    names = sorted(ref[len(INSTANCE_PREFIX):] for ref in project.refs.list_raw(INSTANCE_PREFIX))
    phases: List[Dict[str, Any]] = []
    for phase in instances.PHASES:
        types = []
        try:
            phase_types = boardsettings.phase_types(project, phase) if not adapter_error else []
        except KankanError:
            phase_types = []
        for agent_type in phase_types:
            types.append({"type": agent_type.name, "display": agent_type.display,
                          "max": maxima.get((phase, agent_type.harness), 1)})
        rows = []
        for name in names:
            try:
                name_phase, harness, _ = instances.parse_name(name)
            except KankanError:
                continue
            if name_phase != phase:
                continue
            value = project.refs.read(instances.instance_ref(name))
            holds = [card_id for card_id, record in records.items() if record.holder == name]
            row = _instance_row(project, name, str((value.meta if value else {}).get("type") or ""), holds, snap,
                                loaded.get(harness))
            if verbose and row["blocked"]:
                row["screen"] = _screen_tail(project, name, tmux)
            rows.append(row)
        list_id = cfg.lists.get(phase)
        waiting = []
        for card in sorted((c for c in snap.cards.values() if c.list_id == list_id and not c.closed),
                           key=lambda c: c.pos):
            reason = reasons.get(card.id)
            notes = _dependency_notes(project, snap, card, records.get(card.id))
            if reason is None and not notes:
                continue
            entry: Dict[str, Any] = {"card": card.id, "short": card.short, "title": prefix.plain_title(card.name),
                                     "reason": reason, "dependencies_elsewhere": notes}
            if reason == workflow.INVALID_HEADINGS:
                parsed = cardsections.parse(card.desc, list(loaded), _offered(loaded))
                entry["problems"] = cardsections.problems_text(parsed.problems)
            waiting.append(entry)
        phases.append({"phase": phase, "types": types, "instances": rows, "waiting": waiting})
    settings_state = boardsettings.load(project)
    kankan_list = snap.lists.get(cfg.lists["kankan"])
    return {
        "board": board,
        "dispatcher": _dispatcher(project),
        "phases": phases,
        "settings": {
            "effective": boardsettings.effective_lines(project) if not adapter_error else [],
            "errors": [{"card": ident, "name": entry.get("key"), "structural": entry.get("structural", []),
                        "probes": entry.get("probes", {})}
                       for ident, entry in settings_state.cards.items() if entry.get("invalid")],
            "adapter_error": adapter_error,
            "list_warning": None if kankan_list is not None and not kankan_list.closed
            else messages.STATUS_KANKAN_LIST_MISSING,
        },
        "login": login.status_lines(project),
        "integration": integration_branches(project),
        "settings_problems": project.settings.problems(),
    }


def _screen_tail(project: Project, name: str, tmux: Optional[Tmux]) -> List[str]:
    """The last ``tail_lines`` lines of an instance's pane (``status --verbose``); empty when it cannot be read."""
    from kankan.tmux import Tmux
    from kankan.v2 import tmux_names
    server = tmux or Tmux()
    proc = instances.read_proc(project, name) or {}
    session = str(proc.get("tmux_session") or tmux_names.session_name(project.settings, project.paths.project, name))
    try:
        screen = server.capture(server.pane_of_session(session))
    except KankanError:
        return []
    return adapters.tail(screen, project.settings.get("tail_lines")).split("\n")


def _offered(loaded: Dict[str, adapters.Adapter]) -> List[str]:
    from kankan.v2.model_catalog import offered_types
    return [agent_type.name for adapter in loaded.values() for agent_type in offered_types(adapter)]


def cards_records(project: Project) -> Dict[str, Any]:
    from kankan.v2 import cards
    return dict(cards.parse_records(project))


def _instance_text(row: Dict[str, Any]) -> List[str]:
    cards_text = ", ".join(str(item["short"] or item["card"]) for item in row["cards"]) or "-"
    state = row["state"] or "-"
    parts = [f"    {row['instance']:<22} {row['liveness']:<11} {state:<12} {cards_text}"]
    cache = row.get("cache")
    if cache is not None:
        parts.append(messages.STATUS_CACHE_WARM.format(time=time.strftime("%H:%M", time.localtime(cache["until"])))
                     if cache["warm"] else messages.STATUS_CACHE_COLD)
    if row.get("status_silent"):
        parts.append(messages.STATUS_CHANNEL_SILENT)
    elif row.get("status_last"):
        last = row["status_last"]
        parts.append(messages.STATUS_CHANNEL_LAST.format(status=last.get("status"),
                                                         age=max(0, int(time.time() - float(last.get("at") or 0)))))
    if row["gave_up"]:
        parts.append(messages.STATUS_GAVE_UP)
    if row["stop_requested"]:
        parts.append(messages.STATUS_STOP_REQUESTED)
    lines = [" ".join(parts)]
    for blocked in row["blocked"]:
        lines.append(messages.STATUS_BLOCKED.format(kind=blocked["kind"], since=_clock(blocked["since"]) or "?"))
    lines += [f"      | {line}" for line in row.get("screen") or []]
    return lines


def status_text(data: Dict[str, Any]) -> str:
    lines: List[str] = []
    board = data["board"]
    lines.append(messages.STATUS_BOARD.format(version=board["version"]) +
                 (f": {board['problem']}" if board["problem"] else ""))
    dispatcher = data["dispatcher"]
    if dispatcher["running"]:
        age = dispatcher["cycle_age"]
        lines.append(messages.STATUS_DISPATCHER_RUNNING.format(cycle=dispatcher["cycle"],
                                                               age="-" if age is None else f"{age}s"))
    else:
        lines.append(messages.STATUS_DISPATCHER_GAVE_UP if dispatcher["gave_up"] else messages.STATUS_DISPATCHER_STOPPED)
    for phase in data["phases"]:
        types = ", ".join(messages.STATUS_TYPE.format(**item) for item in phase["types"]) or "-"
        lines.append(messages.STATUS_PHASE.format(phase=phase["phase"], types=types))
        for row in phase["instances"]:
            lines += _instance_text(row)
        for row in phase["waiting"]:
            problems = f": {row['problems']}" if row.get("problems") else ""
            lines.append(f"    {row['short']}  {row['reason'] or '-':<26} {row['title']}{problems}")
            for note in row["dependencies_elsewhere"]:
                lines.append(messages.STATUS_DEPENDENCY_ELSEWHERE.format(**note))
    settings = data["settings"]
    lines.append(messages.STATUS_SETTINGS)
    lines += [f"  {line}" for line in settings["effective"]]
    if settings["adapter_error"]:
        lines.append(f"  {settings['adapter_error']}")
    for error in settings["errors"]:
        lines.append(messages.STATUS_SETTING_ERROR.format(name=error["name"] or error["card"]))
    if settings["list_warning"]:
        lines.append(f"  {settings['list_warning']}")
    login_state = data["login"]
    for harness, since in login_state["logged_out"].items():
        lines.append(messages.STATUS_LOGGED_OUT.format(harness=harness, since=login.human(since)))
    for harness, ends in login_state["attempts"].items():
        lines.append(messages.STATUS_LOGIN_ATTEMPT.format(harness=harness, ends=ends))
    for harness, warning in login_state["expiring"].items():
        lines.append(messages.STATUS_LOGIN_EXPIRES.format(harness=harness, left=warning["left"]))
    branch_lines = integration_lines(data["integration"])
    if branch_lines:
        lines.append(messages.STATUS_IBRANCHES)
        lines += [f"  {line}" for line in branch_lines]
    for problem in data["settings_problems"]:
        lines.append(messages.STATUS_SETTINGS_PROBLEM.format(problem=problem))
    return "\n".join(lines)


def status_v1(paths: Paths, err: config.BoardVersionError) -> tuple[Dict[str, Any], str]:
    """``status`` in a clone still configured by another version: the board version and the step to take
    (operations functional §3, test 3)."""
    data = {"board": {"version": err.board_version, "bound": True, "problem": err.message}}
    return data, messages.STATUS_BOARD.format(version=err.board_version) + f": {err.message}"


# ---------------------------------------------------------------------- adapter check (agents T§2.4)

def adapter_check(target: str, harness: Optional[str], paths: Optional[Paths], *, saved: bool,
                  project: Optional[Project] = None, tmux: Optional[Tmux] = None) -> tuple[Dict[str, Any], str]:
    """Classify a saved screen (``saved``: ``harness`` required, offline, no binding needed) or the pane of the
    instance ``target`` of ``project``, on its last ``tail_lines`` lines."""
    main_checkout = paths.repo if paths is not None else None
    instance: Optional[str] = None
    if saved:
        if not harness:
            raise KankanError(Status.USAGE_ERROR, messages.ADAPTER_NEEDS_HARNESS)
        screen = Path(target).read_text(errors="replace")
    else:
        if project is None:
            raise KankanError(Status.CONFIG_ERROR, messages.ADAPTER_NO_PROJECT)
        _phase, instance_harness, _ = instances.parse_name(target)
        if harness and harness != instance_harness:
            raise KankanError(Status.USAGE_ERROR, messages.ADAPTER_HARNESS_MISMATCH.format(
                instance=target, harness=instance_harness))
        harness, instance = instance_harness, target
        from kankan.tmux import Tmux
        from kankan.v2 import tmux_names
        server = tmux or Tmux()
        proc = instances.read_proc(project, target) or {}
        session = str(proc.get("tmux_session") or tmux_names.session_name(project.settings, project.paths.project,
                                                                            target))
        screen = server.capture(server.pane_of_session(session))
    tail_lines = tune.Settings.load(main_checkout).get("tail_lines") if main_checkout is not None else 30
    adapter = adapters.load_adapter(main_checkout, harness)
    result = adapters.classify(adapter, screen, tail_lines)
    channel = asdict(adapter.status) if adapter.status is not None else None
    last = None
    if instance is not None and channel is not None and paths is not None:
        last = instancestate.load_state(paths, instance).status_last
    data = {"harness": harness, "instance": instance, "state": result.state, "pattern": result.pattern,
            "answer": result.answer, "resume_at": result.resume_at.isoformat() if result.resume_at else None,
            "status": channel, "status_last": last}
    lines = [f"{result.state} (pattern: {result.pattern})" if result.pattern else result.state]
    import json
    lines.append(messages.ADAPTER_STATUS_CHANNEL.format(config=json.dumps(channel) if channel is not None
                                                        else messages.ADAPTER_STATUS_DISABLED))
    if instance is None:
        lines.append(messages.ADAPTER_STATUS_SAVED_SCREEN)
    elif channel is not None:
        if last is None:
            lines.append(messages.ADAPTER_STATUS_NO_EVENT)
        else:
            lines.append(messages.ADAPTER_STATUS_LAST.format(status=last.get("status"), age=max(
                0, int(time.time() - float(last.get("at") or 0)))))
    return data, "\n".join(lines)


__all__ = ["adapter_check", "integration_branches", "integration_lines", "status", "status_text", "status_v1"]
