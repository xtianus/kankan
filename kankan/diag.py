"""Diagnostics: ``kankan status`` (operations technical §9.1), the
rows of the owned `integration:` branches that ``status`` and ``doctor`` print, ``kankan reconcile`` (operations
technical §5.1) and ``kankan adapter check`` (agents technical §2.4)."""

from __future__ import annotations

import math
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Mapping, Optional, Tuple

from kankan import clock
from kankan import fastpoll, fastpoll_titles
from kankan import gitutil
from kankan import globalcommands
from kankan.boardreader import LIVE, max_age
from kankan.config import Paths, project_lock, read_json
from kankan.errors import KankanError, Status
from kankan.refstore import INSTANCE_PREFIX, card_ref
from kankan.trello import Card, Snapshot
from kankan.adapters import Adapter
from kankan.model_catalog import AgentType, cost, parse_type
from kankan import (adapters, auto_resume, boardconfig, boardsettings, cards, cardsections, config, controlcards, deps,
                    dispatcherstate, ibranches, instances, instancestate, login, messages, notify, overload_resume, prefix,
                    promptcache,
                    tune, turbo, usage, workflow, worktrees)
from kankan import reserve as reserves

if TYPE_CHECKING:
    from kankan.tmux import Tmux
    from kankan.project import Project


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
    """``YYYY-MM-DD hh:mm`` local time of a recorded time, or None."""
    when = _wall(value)
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(when)) if when is not None else None


def _percent(left: float) -> str:
    """A whole percentage that never overstates what is left, nor shows 0 while something is."""
    if 0 < left < 1:
        return "<1"
    return str(int(left + 1e-9))


def _usage_line(entry: Mapping[str, Any]) -> str:
    """harness-usage F§5: one harness's allowance, or why it is unknown."""
    if entry["reason"] is not None:
        return messages.STATUS_USAGE_UNKNOWN.format(harness=entry["harness"], reason=entry["reason"])
    windows = []
    for window in (entry["short"], entry["week"]):
        if window is None:
            continue
        reset = _clock(window["resets_at"])
        template = messages.STATUS_USAGE_WINDOW if reset is None else messages.STATUS_USAGE_WINDOW_RESET
        windows.append(template.format(name=window["name"], left=_percent(window["left"]), reset=reset))
    read_at = _wall(entry["read_at"])
    minutes = 0 if read_at is None else max(0, int((clock.now().timestamp() - read_at) // 60))
    line = messages.STATUS_USAGE_LINE_FAILED if entry["failed"] else messages.STATUS_USAGE_LINE
    return line.format(harness=entry["harness"], windows="; ".join(windows), minutes=minutes)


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


def _test_ticket(project: Project, name: str) -> Optional[Dict[str, Any]]:
    """The instance's full test run that is not over: its ticket, state, position and expected end (suite warden T§7)."""
    from kankan import suitewarden
    for directory, record in suitewarden.tickets(project.paths):
        if record.get("instance") == name and suitewarden.is_open(record):
            found = suitewarden.describe(directory, record)
            return {key: found[key] for key in ("ticket", "state", "position", "ends_at")}
    return None


def _instance_row(project: Project, name: str, type_name: str, holds: List[str], snap: Snapshot,
                  adapter: Optional[adapters.Adapter]) -> Dict[str, Any]:
    try:
        state = instancestate.load_state(project.paths, name)
    except ValueError:
        state = instancestate.InstanceState()
    liveness = instances.liveness(project, name)
    proc = instances.read_proc(project, name) or {}
    stopped_since = reminded_at = None
    if liveness == "alive" and state.state == "working" and isinstance(state.stopped, dict):
        since = state.stopped.get("since")
        if isinstance(since, str) and _wall(since) is not None:
            stopped_since = since
            reminded = state.stopped.get("reminded_at")
            if isinstance(reminded, str) and _wall(reminded) is not None:
                reminded_at = reminded
    row: Dict[str, Any] = {"instance": name, "type": type_name, "liveness": liveness,
                           "state": state.state if liveness == "alive" else None,
                           "stopped_since": stopped_since, "reminded_at": reminded_at,
                           "gave_up": bool(proc.get("gave_up")), "stop_requested": state.stop_requested,
                           "cards": [{"card": card_id, "short": snap.cards[card_id].short if card_id in snap.cards
                                      else None} for card_id in holds],
                           "cache": None, "status_last": None, "status_silent": False, "blocked": [],
                           "test_ticket": _test_ticket(project, name)}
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
    from kankan import dispatcher
    failures = state.start_failures or {}
    if dispatcher.not_starting(state, project.settings.get("start_failure_threshold")):
        row["blocked"].append({"kind": "agent not starting", "since": failures.get("since")})
    recovery = auto_resume.status_entry(state, holds) if liveness == "alive" else None
    if recovery is not None:
        row["quota_recovery"] = recovery
    overloaded = overload_resume.status_entry(state, holds) if liveness == "alive" else None
    if overloaded is not None:
        row["overload_recovery"] = overloaded
    return row


def _dependency_notes(project: Project, snap: Snapshot, card: Card, record: Optional[cards.Record],
                      members: set[str]) -> List[Dict[str, str]]:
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
    from kankan import integrate
    for short in deps.dependencies(card, members):
        dep = by_short.get(short)
        if dep is None or dep.board_id != snap.board_id or dep.list_id != cfg.lists["done"]:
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
    snap = project.board.snapshot(max_age(turbo.poll_interval(project, "poll_seconds")))
    journal = fastpoll_titles.view(project)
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
    from kankan import dispatcher
    maxima = dispatcher.maxima(project)
    state = dispatcherstate.load(project.paths)
    reasons = state.reasons
    members = notify.input_members(project, max_age(turbo.poll_interval(project, "poll_seconds")))
    dep_context = workflow.Context(project, snap, records, members=members,
                                   control_cards=controlcards.card_ids(project.paths))
    names = sorted(ref[len(INSTANCE_PREFIX):] for ref in project.refs.list_raw(INSTANCE_PREFIX))
    phases: List[Dict[str, Any]] = []
    for phase in instances.PHASES:
        types = []
        try:
            phase_types = boardsettings.phase_types(project, phase) if not adapter_error else []
        except KankanError:
            phase_types = []
        for agent_type in phase_types:
            types.append({"type": agent_type.name, "display": agent_type.display, "effort": agent_type.effort,
                          "max": maxima.get((phase, agent_type.harness), 1), "cost": cost(loaded, agent_type)})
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
            notes = (_dependency_notes(project, snap, card, records.get(card.id), members)
                     if dep_context.dependency_applies(card, records.get(card.id)) else [])
            if reason is None and not notes:
                continue
            entry: Dict[str, Any] = {"card": card.id, "short": card.short, "title": fastpoll_titles.effective_title(project, card, journal),
                                     "reason": reason, "dependencies_elsewhere": notes}
            details = state.dependency_details.get(card.id, {})
            if reason == workflow.DEPENDENCY and isinstance(details, dict) and details.get("phase") == phase:
                entry["dependencies"] = details.get("dependencies", [])
            if reason == workflow.INVALID_HEADINGS:
                parsed = cardsections.parse(card.desc, list(loaded), _offered(loaded),
                                            [h for h, a in loaded.items() if adapters.named_catalog(a)])
                entry["problems"] = cardsections.problems_text(parsed.problems)
            waiting.append(entry)
        phases.append({"phase": phase, "types": types, "instances": rows, "waiting": waiting})
    settings_state = boardsettings.load(project)
    kankan_list = snap.lists.get(cfg.lists["kankan"])
    return {
        "board": board,
        "dispatcher": _dispatcher(project),
        "max_default": boardsettings.DEFAULT_MAX,
        "phases": phases,
        "settings": {
            "effective": boardsettings.effective_lines(project) if not adapter_error else [],
            "errors": [{"card": ident, "name": entry.get("key"), "structural": entry.get("structural", []),
                        "probes": entry.get("probes", {})}
                       for ident, entry in settings_state.cards.items() if entry.get("invalid")],
            "adapter_error": adapter_error,
            "list_warning": None if kankan_list is not None and not kankan_list.closed
            else messages.STATUS_KANKAN_LIST_MISSING,
            **_optional_settings(project, settings_state, None if adapter_error else loaded),
        },
        "login": login.status_lines(project),
        # claude-model-checks F§2: the harnesses a model check's usage limit pauses, even with no card waiting
        "model_check_limits": {harness: {"reason": boardsettings.limit_text(episode, harness),
                                         "cause": episode.get("cause"), "reset": episode.get("reset"),
                                         "episode": episode.get("id")}
                               for harness, episode in sorted(boardsettings.limit_blocks(project).items())},
        "paused": {harness: None if end is None else clock.iso(datetime.fromtimestamp(end, timezone.utc))
                   for harness, end in globalcommands.paused(project).items()},
        "usage_reserve": [] if adapter_error else _reserve_entries(project),
        "turbo": turbo.status_entry(project),
        "usage": [] if adapter_error else usage.status_entries(project),
        "integration": integration_branches(project),
        "settings_problems": project.settings.problems(),
        "fast_poll": fast_poll_windows(project),
        "fast_poll_power_up_ambiguous": fastpoll.ambiguous_power_up(project),
        "inspector": _inspector_entries(project, snap),
        "settings_in_progress": settings_in_progress(project, settings_state) if not adapter_error else [],
    }


def _reserve_entries(project: Project) -> List[Dict[str, Any]]:
    """Usage-reserve T§10: the reserves that are on, with whether each holds and when it ends."""
    return [{"harness": harness, "limit": found.limit, "holds": found.holds,
             "until": None if found.until is None else clock.iso(datetime.fromtimestamp(found.until, timezone.utc))}
            for harness, found in reserves.in_force(project).items()]


def _reserve_item(entry: Mapping[str, Any]) -> str:
    if not entry["holds"]:
        return messages.STATUS_RESERVE_ITEM.format(harness=entry["harness"], limit=entry["limit"])
    if entry["until"] is None:
        return messages.STATUS_RESERVE_HOLDS.format(harness=entry["harness"], limit=entry["limit"])
    return messages.STATUS_RESERVE_UNTIL.format(harness=entry["harness"], limit=entry["limit"],
                                                until=_clock(entry["until"]))


def _optional_settings(project: Project, state: boardconfig.SettingsState, loaded: Optional[Mapping[str, Adapter]]
                       ) -> Dict[str, Optional[List[str]]]:
    """Status-settings T§1: the types in force on each optional card, in harness order; None for a list that cannot be
    determined in full. ``loaded`` is None when the harness definitions failed to load."""
    if loaded is None:
        return {key: None for key in boardconfig.OPTIONAL_KEYS}
    all_specs = boardsettings.specs(project, state, loaded)
    return {key: _optional_choice(project, state, all_specs[key], loaded) for key in boardconfig.OPTIONAL_KEYS}


def _optional_choice(project: Project, state: boardconfig.SettingsState, spec: boardconfig.CardSpec,
                     loaded: Mapping[str, Adapter]) -> Optional[List[str]]:
    """The types in force on one optional card, or None when any choice is unusable: `boardsettings.optional_types`
    drops such a choice, and copying the shortened list to `kankan up` would deselect it."""
    agents, key = project.cfg.agents, spec.key
    saved = boardsettings.saved_optional(agents, key)
    choices: Dict[str, Optional[str]] = {name.split("-", 1)[0]: name for name in saved}
    if (key in agents and agents[key] != saved) or len(choices) != len(saved):
        return None  # malformed: entries `saved_optional` filtered out, or two types of one harness
    choices.update(state.settings.get(key, {}).get("value", {}))
    if any(name and harness not in loaded for harness, name in choices.items()):
        return None  # `in_force` knows only the loaded harnesses
    names: List[str] = []
    for harness, name in boardconfig.in_force(state, spec).items():
        if not name:
            continue
        try:
            if parse_type(name, loaded).harness != harness:
                return None
        except KankanError:
            return None
        names.append(name)
    return names


def settings_in_progress(project: Project, state: Any) -> List[Dict[str, Any]]:
    """Setting-tree T§8: the harnesses whose setting checklist is a choice in progress, with the value in force, from
    ``board-settings.json`` (no Trello read)."""
    found: List[Dict[str, Any]] = []
    all_specs = boardsettings.specs(project, state, boardsettings.adapters_for(project))
    for key, record in state.settings.items():
        spec = all_specs.get(key)
        progress = record.get("progress") if isinstance(record, dict) else None
        if spec is None or not isinstance(progress, list):
            continue
        values = boardconfig.in_force(state, spec)
        found += [{"card": spec.title, "harness": harness, "value": values.get(harness)}
                  for harness in progress if harness in spec.harnesses]
    return found


def fast_poll_windows(project: Project) -> List[Dict[str, Any]]:
    """Fast-poll T§6: the open fast-poll windows, from ``fast-poll.json`` (no Trello read), with the seconds left
    before each closes, rounded up."""
    from kankan import fastpoll
    now = time.time()
    return [{"card": w.card_id, "name": w.name, "seconds_left": max(0, math.ceil(w.expires_at - now))}
            for w in fastpoll.windows(project)]


def _screen_tail(project: Project, name: str, tmux: Optional[Tmux]) -> List[str]:
    """The last ``tail_lines`` lines of an instance's pane (``status --verbose``); empty when it cannot be read."""
    from kankan.tmux import Tmux
    from kankan import tmux_names
    server = tmux or Tmux()
    proc = instances.read_proc(project, name) or {}
    session = str(proc.get("tmux_session") or tmux_names.session_name(project.settings, project.paths.project, name))
    try:
        screen = server.capture(server.pane_of_session(session))
    except KankanError:
        return []
    return adapters.tail(screen, project.settings.get("tail_lines")).split("\n")


def _offered(loaded: Dict[str, adapters.Adapter]) -> List[str]:
    from kankan.model_catalog import offered_types
    return [agent_type.name for adapter in loaded.values() for agent_type in offered_types(adapter)]


def cards_records(project: Project) -> Dict[str, Any]:
    from kankan import cards
    return dict(cards.parse_records(project))


def _instance_text(row: Dict[str, Any]) -> List[str]:
    cards_text = ", ".join(str(item["short"] or item["card"]) for item in row["cards"]) or "-"
    state = "stopped" if row.get("stopped_since") is not None else row["state"] or "-"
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
    ticket = row.get("test_ticket")
    if ticket is not None:
        parts.append(messages.STATUS_TEST_TICKET.format(ticket=ticket["ticket"], state=ticket["state"],
                                                        position=ticket["position"] or "-", end=ticket["ends_at"] or "-"))
    if row.get("stopped_since") is not None:
        since = _clock(row["stopped_since"])
        if row.get("reminded_at") is not None:
            parts.append(messages.STATUS_STOPPED_REMINDED.format(since=since, reminded=_clock(row["reminded_at"])))
        else:
            parts.append(messages.STATUS_STOPPED.format(since=since))
    if row["gave_up"]:
        parts.append(messages.STATUS_GAVE_UP)
    if row["stop_requested"]:
        parts.append(messages.STATUS_STOP_REQUESTED)
    lines = [" ".join(parts)]
    for blocked in row["blocked"]:
        lines.append(messages.STATUS_BLOCKED.format(kind=blocked["kind"], since=_clock(blocked["since"]) or "?"))
    if row.get("quota_recovery"):
        lines.append(auto_resume.status_text(row["quota_recovery"]))
    if row.get("overload_recovery"):
        lines.append(overload_resume.status_text(row["overload_recovery"]))
    lines += [f"      | {line}" for line in row.get("screen") or []]
    return lines


def _phase_line(phase: str, types: List[Dict[str, Any]], default: int) -> str:
    """Status-format technical §2: the phase's assignment as `kankan up` accepts it (``:<max>`` unless the maximum is
    the default), then the spelled-out description of each type."""
    if not types:
        return messages.STATUS_PHASE_EMPTY.format(phase=phase)
    entries = ",".join(item["type"] if item["max"] == default else f"{item['type']}:{item['max']}" for item in types)
    # devin-harness T§8: a free type's mark follows its description, never the copyable assignment
    descriptions = ",".join(messages.STATUS_TYPE.format(**item) + (messages.FREE_MARK if item.get("cost") == "free" else "")
                            for item in types)
    return messages.STATUS_PHASE.format(phase=phase, entries=entries, descriptions=descriptions)


def _inspector_entries(project: Project, snap: Any) -> List[Dict[str, Any]]:
    """Inspector T§4: the queued, running and waiting inspections and the fix cards whose publication is incomplete,
    from the journal alone, each with its source card's short link when the snapshot has it."""
    from kankan import inspector_dispatch
    entries = inspector_dispatch.status_entries(project)
    for entry in entries:
        card = snap.cards.get(entry.get("card")) if entry.get("card") else None
        entry["short"] = card.short if card is not None else None
    return entries


def inspector_lines(entries: List[Dict[str, Any]]) -> List[str]:
    lines: List[str] = []
    for entry in entries:
        if entry.get("state") == "error":
            lines.append(messages.STATUS_INSPECTOR_ERROR.format(reason=entry.get("reason")))
            continue
        details = [entry["state"]]
        if entry.get("agent_type"):
            details.append(str(entry["agent_type"]))
        if entry.get("fix_card"):
            details.append(messages.STATUS_INSPECTOR_FIX.format(card=entry["fix_card"]))
        if entry.get("link_failed"):
            details.append(messages.STATUS_INSPECTOR_LINK_FAILED.format(reason=entry["link_failed"]))
        if entry.get("uncertain"):
            details.append(messages.STATUS_INSPECTOR_UNCERTAIN)
        if entry.get("wait"):
            details.append(messages.STATUS_INSPECTOR_WAIT.format(reason=entry["wait"]))
        lines.append(f"  {entry.get('short') or entry.get('card')}  " + ", ".join(details))
    return lines


def _turbo_line(entry: Mapping[str, Any]) -> str:
    """turbo-mode F§7, T§7: one summary line for turbo mode."""
    state = entry.get("state")
    reason = entry.get("reason")
    if state == "on":
        if entry.get("idle_minutes", 0) > 0 and entry.get("idle_remaining_minutes") is not None:
            return messages.STATUS_TURBO_ON_IDLE.format(remaining=entry["idle_remaining_minutes"])
        return messages.STATUS_TURBO_ON
    if state == "paused":
        return messages.STATUS_TURBO_PAUSED.format(elapsed=entry.get("idle_elapsed_minutes", 0))
    if reason == "config":
        source = entry.get("configured_source") or f"{tune.TUNE_DIR}/{tune.LOCAL_FILE}"
        return messages.STATUS_TURBO_OFF_CONFIG.format(file=source)
    if reason == "rate_limit":
        rate_limit = entry.get("rate_limit") or {}
        return messages.STATUS_TURBO_OFF_RATE_LIMIT.format(at=_clock(rate_limit.get("at")) or "?")
    return messages.STATUS_TURBO_OFF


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
    lines.append(messages.STATUS_MAX_DEFAULT.format(max=data["max_default"]))
    for phase in data["phases"]:
        lines.append(_phase_line(phase["phase"], phase["types"], data["max_default"]))
        for row in phase["instances"]:
            lines += _instance_text(row)
        for row in phase["waiting"]:
            problems = f": {row['problems']}" if row.get("problems") else ""
            lines.append(f"    {row['short']}  {row['reason'] or '-':<26} {row['title']}{problems}")
            for dependency in row.get("dependencies", []):
                detail = ", ".join(dependency.get("problems") or []) or dependency.get("state", "")
                cycle = dependency.get("cycle") or []
                if cycle:
                    detail += " (" + " → ".join(cycle + [cycle[0]]) + ")"
                title = " ".join((dependency.get("title") or "").split())
                lines.append(messages.STATUS_DEPENDENCY_DETAIL.format(short=dependency["short"], title=title,
                                                                      detail=detail))
            for note in row["dependencies_elsewhere"]:
                lines.append(messages.STATUS_DEPENDENCY_ELSEWHERE.format(**note))
    settings = data["settings"]
    for key in boardconfig.OPTIONAL_KEYS:
        names = settings[key]
        lines.append(messages.STATUS_OPTIONAL_UNAVAILABLE.format(key=key) if names is None
                     else messages.STATUS_OPTIONAL.format(key=key, types=",".join(names)))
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
    for harness, limit in data.get("model_check_limits", {}).items():
        lines.append(messages.STATUS_MODEL_CHECK_LIMIT.format(reason=limit["reason"], harness=harness))
    if data.get("paused"):
        lines.append(messages.STATUS_PAUSED.format(harnesses=", ".join(
            harness if end is None else messages.STATUS_PAUSED_UNTIL.format(harness=harness, until=_clock(end))
            for harness, end in data["paused"].items())))
    if data.get("usage_reserve"):
        lines.append(messages.STATUS_RESERVE.format(harnesses=", ".join(map(_reserve_item, data["usage_reserve"]))))
    if isinstance(data.get("turbo"), Mapping):
        lines.append(_turbo_line(data["turbo"]))
    if data.get("usage"):
        lines.append(messages.STATUS_USAGE)
        lines += [f"  {_usage_line(entry)}" for entry in data["usage"]]
    branch_lines = integration_lines(data["integration"])
    if branch_lines:
        lines.append(messages.STATUS_IBRANCHES)
        lines += [f"  {line}" for line in branch_lines]
    for problem in data["settings_problems"]:
        lines.append(messages.STATUS_SETTINGS_PROBLEM.format(problem=problem))
    for entry in data.get("settings_in_progress") or []:
        if entry["value"]:  # `effective` shows a harness without a type (harness-enable T§9)
            lines.append(messages.STATUS_SETTINGS_PROGRESS.format(harness=entry["harness"], card=entry["card"],
                                                                  value=entry["value"]))
    inspections = inspector_lines(data.get("inspector") or [])
    if inspections:
        lines.append(messages.STATUS_INSPECTOR)
        lines += inspections
    ambiguous = data.get("fast_poll_power_up_ambiguous")
    if ambiguous:
        lines.append("Multiple kankan Power-Ups match (" + ", ".join(ambiguous)
                     + "). Select one with fast_poll_power_up_id.")
    windows = data.get("fast_poll") or []
    if windows:
        lines.append(messages.STATUS_FAST_POLL.format(windows=", ".join(
            messages.STATUS_FAST_POLL_WINDOW.format(name=w["name"] or w["card"], left=w["seconds_left"])
            for w in windows)))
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
        from kankan import tmux_names
        server = tmux or Tmux()
        proc = instances.read_proc(project, target) or {}
        session = str(proc.get("tmux_session") or tmux_names.session_name(project.settings, project.paths.project,
                                                                            target))
        screen = server.capture(server.pane_of_session(session))
    tail_lines = (tune.Settings.load(main_checkout).get("tail_lines") if main_checkout is not None
                  else int(tune.BY_KEY["tail_lines"].default))
    adapter = adapters.load_adapter(main_checkout, harness)
    result = adapters.classify(adapter, screen, tail_lines)
    channel = asdict(adapter.status) if adapter.status is not None else None
    last = None
    if instance is not None and channel is not None and paths is not None:
        last = instancestate.load_state(paths, instance).status_last
    data = {"harness": harness, "instance": instance, "state": result.state, "pattern": result.pattern,
            "answer": result.answer, "resume_at": result.resume_at.isoformat() if result.resume_at else None,
            "status": channel, "status_last": last, "background": result.background}
    lines = [f"{result.state} (pattern: {result.pattern})" if result.pattern else result.state]
    if result.background:
        lines.append(messages.ADAPTER_BACKGROUND.format(pattern=result.background))  # background-work T§4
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


# ---------------------------------------------------------------------- reconcile (operations T§5.1)

LABEL_AGE_DAYS = 7


@dataclass
class Issue:
    kind: str
    subject: str
    detail: str
    fixed: bool = False
    remedy: Optional[str] = None
    instance: Optional[str] = None


def _age_seconds(value: Any) -> Optional[float]:
    when = _wall(value)
    return time.time() - when if when is not None else None


def _merged_cards(repo: Path, branch: str, cache: Dict[str, set[str]]) -> set[str]:
    """The short links of the cards merged on the first-parent line of ``branch`` (``Kankan-Card`` trailers)."""
    if branch not in cache:
        from kankan import integrate
        found: set[str] = set()
        for merge in integrate.merges_on(repo, branch, 100000):
            found.update(short.strip() for short in merge["card"].split(",") if short.strip())
        cache[branch] = found
    return cache[branch]


def _closed_by_user(project: Project, card_id: str) -> bool:
    """Whether the card's last move into `Done` was made by a person other than kankan's account (an
    ``updateCard:idList`` action, operations T§5.1)."""
    done = project.cfg.lists["done"]
    for action in project.board.list_move_actions(card_id):
        after = (action.data.get("listAfter") or {}).get("id")
        if after == done:
            return action.member_id != project.cfg.kankan_member_id
    return False


def _done_without_merge(project: Project, snap: Snapshot, records: Dict[str, Any]) -> List[Issue]:
    cfg, repo = project.cfg, project.paths.repo
    from kankan import controlcards
    controls = controlcards.card_ids(project.paths)
    names = {label.id: label.name for label in snap.labels.values()}
    cache: Dict[str, set[str]] = {}
    issues: List[Issue] = []
    for card in sorted(snap.cards.values(), key=lambda c: c.pos):
        if card.list_id != cfg.lists["done"] or card.closed or card.id in controls \
                or cfg.labels["question"] in card.label_ids:
            continue
        record = records.get(card.id)
        if record is not None and record.kind == "question":
            continue
        labelled = ibranches.integration_labels([names.get(i, "") for i in card.label_ids])
        branch = (record.integration_branch if record is not None else None) \
            or (ibranches.label_branch_name(labelled[0]) if len(labelled) == 1 else None) or cfg.integration_branch
        if gitutil.rev(repo, f"refs/heads/{branch}") is None and branch != cfg.integration_branch:
            # an `integration:` branch the user deleted: its merges may have reached the default branch
            found = gitutil.run(repo, ["log", "--format=%H", f"--grep=Kankan-Card: {card.short}",
                                       f"refs/heads/{cfg.integration_branch}"], check=False).stdout.strip()
            if found:
                continue
        elif card.short in _merged_cards(repo, branch, cache):
            continue
        try:
            if _closed_by_user(project, card.id):
                continue
        except KankanError as err:
            project.log("reconcile_read_failed", card=card.id, error=err.message)
            continue
        issues.append(Issue("done_without_merge", card.id, messages.RECONCILE_DONE_WITHOUT_MERGE.format(
            short=card.short, branch=branch)))
    return issues


def _old_labels(project: Project, snap: Snapshot) -> List[Issue]:
    """`Answer needed` and `Error` set by kankan more than ``LABEL_AGE_DAYS`` ago that the card still carries, from
    every state that records them: the dispatcher's and each instance's label causes, the setting cards' errors and the
    card-instructions feedback."""
    from kankan import cardsections_feedback
    cfg = project.cfg
    watched = {cfg.labels["answer_needed"], cfg.labels["error"]}
    limit = LABEL_AGE_DAYS * 86400
    found: Dict[tuple[str, str], str] = {}

    def note(card_id: str, label_id: str, at: Any, cause: Any) -> None:
        age = _age_seconds(at)
        card = snap.cards.get(card_id)
        if age is None or age <= limit or card is None or label_id not in card.label_ids:
            return
        found.setdefault((card_id, label_id), messages.RECONCILE_OLD_LABEL.format(
            short=card.short, label=snap.labels[label_id].name if label_id in snap.labels else label_id,
            cause=cause or "?", since=at))

    def causes(table: Any) -> None:
        for card_id, entries in (table or {}).items():
            for label_id, entry in (entries or {}).items() if isinstance(entries, dict) else ():
                if label_id in watched and isinstance(entry, dict):
                    note(card_id, label_id, entry.get("at"), entry.get("cause"))
    causes(dispatcherstate.load(project.paths).label_causes)
    for ref in project.refs.list_raw(INSTANCE_PREFIX):
        try:
            causes(instancestate.load_state(project.paths, ref[len(INSTANCE_PREFIX):]).label_causes)
        except ValueError:
            continue
    for card_id, entry in boardsettings.load(project).cards.items():
        if isinstance(entry, dict) and entry.get("owned_error") and entry.get("error_at"):
            note(card_id, cfg.labels["error"], entry["error_at"], "setting card")
    for card_id, entry in cardsections_feedback.load(project.paths)["cards"].items():
        if entry.get("owned_error") and (entry.get("error_write_started") or entry.get("error_confirmed")):
            note(card_id, cfg.labels["error"], entry.get("at"), "card instructions")
    return [Issue("old_label", card_id, detail) for (card_id, _label), detail in sorted(found.items())]


def _foreign_commits(project: Project) -> List[Issue]:
    """Owned `integration:` branches whose first-parent commits since their creation include one that is neither a
    kankan merge (a `Kankan-Card` or `Kankan-Merge-Request` trailer) nor a reopen merge (workflow T§15.4)."""
    from kankan.refstore import integration_ref
    repo = project.paths.repo
    issues: List[Issue] = []
    fmt = ("%H%x01%P%x01%s%x01%(trailers:key=Kankan-Card,valueonly,separator=%x2c)%x01"
           "%(trailers:key=Kankan-Merge-Request,valueonly,separator=%x2c)%x02")
    for branch in ibranches.owned(project.refs):
        value = project.refs.read(integration_ref(branch))
        base = (value.meta if value is not None else {}).get("created_from")
        if not isinstance(base, str) or gitutil.rev(repo, f"refs/heads/{branch}") is None:
            continue
        proc = gitutil.run(repo, ["log", "--first-parent", f"--format={fmt}", f"{base}..refs/heads/{branch}"],
                           check=False)
        for entry in proc.stdout.split("\x02"):
            parts = entry.strip("\n").split("\x01")
            if len(parts) < 5:
                continue
            sha, parents, subject, card, request = parts
            reopen = subject == f"Reopen {branch}" and len(parents.split()) == 2
            if card.strip() or request.strip() or reopen:
                continue
            issues.append(Issue("foreign_commit", branch, messages.RECONCILE_FOREIGN_COMMIT.format(
                branch=branch, commit=sha[:12], subject=subject)))
    return issues


def _failed_pushes(project: Project) -> List[Issue]:
    from kankan import auditlog
    last: Dict[str, Dict[str, Any]] = {}
    for event in auditlog.read(project.paths):
        if event.get("event") in ("push_failed", "pushed") and event.get("branch"):
            last[str(event["branch"])] = event
    return [Issue("push_failed", branch, messages.RECONCILE_PUSH_FAILED.format(branch=branch, merge=event.get("merge")))
            for branch, event in sorted(last.items()) if event.get("event") == "push_failed"]


def _blocked_worktrees(project: Project) -> Dict[str, str]:
    """``blocked-<short>`` worktrees of this clone: short link -> path."""
    found: Dict[str, str] = {}
    for entry in worktrees.worktree_list(project.paths.repo):
        path = str(entry.get("worktree", ""))
        name = path.rsplit("/", 1)[-1]
        if name.startswith("blocked-"):
            found[name[len("blocked-"):]] = path
    return found


def _block_comment(project: Project, card_id: str) -> bool:
    """Whether kankan's account commented a block on the card (workflow T§13.1: ``kankan: <instance> blocked this
    card during <phase>``)."""
    for comment in project.board.thread(card_id, LIVE):
        if comment.member_id == project.cfg.kankan_member_id and comment.text.startswith("kankan: ") \
                and messages.RECONCILE_BLOCK_MARK in comment.text:
            return True
    return False


def _stranded(project: Project, snap: Snapshot, records: Dict[str, Any], liveness: Mapping[str, str]
              ) -> List[tuple[Card, str]]:
    """The stranded cards (operations F§5.1): phase-list cards held by an instance of another clone (an instance
    prefix and no local record), or by a dead instance (or none: its ref is gone) whose worktree is missing; `Blocked`
    cards without a local record or `blocked-<short>` worktree that kankan blocked (their worktree is in another
    clone). ``(card, why)``."""
    cfg = project.cfg
    journal = fastpoll_titles.view(project)
    phase_lists = {cfg.lists[phase] for phase in instances.PHASES}
    blocked = _blocked_worktrees(project)
    result: List[tuple[Card, str]] = []
    for card in sorted(snap.cards.values(), key=lambda c: c.pos):
        if card.closed:
            continue
        record = records.get(card.id)
        if card.list_id in phase_lists:
            if record is None and fastpoll_titles.has_instance_prefix(card, journal):  # `✅ ` and `🚦 ` are no instance's
                result.append((card, "another_clone"))
            elif record is not None and record.holder and liveness.get(record.holder, "free") in ("dead", "free") \
                    and not (project.paths.worktree_root / record.holder).exists():
                result.append((card, "worktree_lost"))
        elif card.list_id == cfg.lists["blocked"] and record is None and card.short not in blocked:
            try:
                if _block_comment(project, card.id):
                    result.append((card, "blocked_elsewhere"))
            except KankanError as err:
                project.log("reconcile_read_failed", card=card.id, error=err.message)
    return result


@dataclass
class _Detected:
    """What ``_detect`` found, with what ``_remedies`` needs: the card short links by card ID and the liveness of the
    instances that have a ref (an instance named by an issue and absent here does not exist)."""
    issues: List[Issue]
    shorts: Dict[str, str]
    liveness: Dict[str, str]


def _instance_liveness(project: Project) -> Dict[str, str]:
    """Instance name -> liveness, for the instance names that have a ref."""
    names = sorted(ref[len(INSTANCE_PREFIX):] for ref in project.refs.list_raw(INSTANCE_PREFIX))
    return {name: instances.liveness(project, name) for name in names if instances.NAME_RE.match(name)}


def _detect(project: Project, snap: Snapshot, raw: Dict[str, Any], liveness: Dict[str, str]) -> _Detected:
    """The detection of operations T§5.1 (reconcile-fix T§2): every inconsistency, read from the records, the
    instances, the worktrees and the live board snapshot."""
    from kankan import cards
    cfg = project.cfg
    issues: List[Issue] = []
    try:
        config.check_registry(cfg, snap.desc)
    except KankanError as err:
        issues.append(Issue("binding_invalid", cfg.board_short, err.message))
    records = workflow.parse_records(raw)[0]
    for card_id, value in raw.items():
        if isinstance(value, KankanError) or card_id not in records:
            issues.append(Issue("malformed_record", card_id, value.message if isinstance(value, KankanError)
                                else messages.RECONCILE_MALFORMED))
    poll = project.settings.get("poll_seconds")
    for card_id, record in sorted(records.items()):
        card = snap.cards.get(card_id)
        if card is None:
            try:
                card = project.board.card(card_id, LIVE)
            except KankanError as err:
                project.log("reconcile_read_failed", card=card_id, error=err.message)
                continue
        if card is None or card.closed or card.board_id != cfg.board_id:
            why = "deleted" if card is None else "archived" if card.closed else "on another board"
            issues.append(Issue("record_of_gone_card", card_id, messages.RECONCILE_GONE.format(
                short=record.short, why=why), instance=record.holder))
            continue
        expected = cfg.lists.get(record.stage)
        age = _age_seconds(record.updated)
        if expected and card.list_id != expected and (age is None or age > 2 * poll):
            issues.append(Issue("record_list_mismatch", card_id, messages.RECONCILE_LIST_MISMATCH.format(
                short=record.short, stage=record.stage, list=_list_name(snap, card.list_id)),
                                instance=record.holder))
        if record.holder and liveness.get(record.holder, "dead") != "alive":
            issues.append(Issue("holder_not_alive", card_id, messages.RECONCILE_HOLDER_NOT_ALIVE.format(
                short=record.short, holder=record.holder, state=liveness.get(record.holder, "unknown")),
                                instance=record.holder))
        if cards.reassigning(record) and (age is None or age > 2 * poll):
            data = record.limit_reassign or {}
            issues.append(Issue("reassignment_pending", card_id, messages.RECONCILE_REASSIGN_PENDING.format(
                short=record.short, state=data.get("state"), instance=data.get("instance")),
                                instance=data.get("instance")))
    journal = fastpoll_titles.view(project)
    from kankan import dispatcher
    phase_lists, rest_lists = dispatcher.stale_prefix_lists(project)
    for card in sorted(snap.cards.values(), key=lambda c: c.pos):
        held = records.get(card.id)
        holder_alive = held is not None and held.holder is not None and liveness.get(held.holder) == "alive"
        stale = ((card.list_id in phase_lists and fastpoll_titles.has_instance_prefix(card, journal))
                 or (card.list_id in rest_lists and fastpoll_titles.has_non_normalized_prefix(card, journal)))
        if stale and not holder_alive:
            issues.append(Issue("stale_prefix", card.id, messages.RECONCILE_STALE_PREFIX.format(short=card.short)))
    for card, why in _stranded(project, snap, records, liveness):
        issues.append(Issue("stranded_card", card.id, messages.RECONCILE_STRANDED.format(
            short=card.short, list=_list_name(snap, card.list_id), why=why)))
    issues += _done_without_merge(project, snap, records)
    for name, state in sorted(liveness.items()):
        if state in ("dead", "unavailable"):
            issues.append(Issue(f"instance_{state}", name, messages.RECONCILE_INSTANCE.format(instance=name,
                                                                                            state=state),
                                instance=name))
    members = notify.input_members(project, max_age(turbo.poll_interval(project, "poll_seconds")))
    dep_context = workflow.Context(project, snap, records, members=members,
                                   control_cards=controlcards.card_ids(project.paths))
    for card in sorted(snap.cards.values(), key=lambda c: c.pos):
        if card.list_id not in phase_lists or card.closed or not dep_context.dependency_applies(card, records.get(card.id)):
            continue
        result = dep_context.dependency(card)
        for short, reason in result.problems:
            issues.append(Issue("unsatisfiable_dependency", card.id, f"{card.short} -> {short}: {reason}"))
    shorts = {record.short for record in records.values()} | {card.short for card in snap.cards.values()}
    for short in sorted(s for s in shorts if s):
        found = worktrees.find_branches(project.paths.repo, short)
        if len(found) > 1:
            issues.append(Issue("several_branches", short, ", ".join(found)))
    blocked_shorts = {c.short for c in snap.cards.values() if c.list_id == cfg.lists["blocked"] and not c.closed}
    for short, path in sorted(_blocked_worktrees(project).items()):
        if short not in blocked_shorts:
            issues.append(Issue("stale_blocked_worktree", path, messages.RECONCILE_STALE_BLOCKED))
    issues += _old_labels(project, snap)
    issues += _failed_pushes(project)
    branches = integration_branches(project)
    for path in branches["default_checked_out"]:
        issues.append(Issue("integration_branch_checked_out", branches["default"], path))
    for row in branches["branches"]:
        for path in row["checked_out"]:
            issues.append(Issue("integration_branch_checked_out", row["branch"], path))
    issues += _foreign_commits(project)
    from kankan import attachments
    record_shorts = {record.short for record in records.values()}
    for name in attachments.directories(project.paths):
        if name not in record_shorts:
            issues.append(Issue("attachment_dir_without_record", name, messages.RECONCILE_ATTACHMENTS))
    by_card = {card.id: card.short for card in snap.cards.values()}
    by_card.update({card_id: record.short for card_id, record in records.items()})
    return _Detected(issues, by_card, liveness)


def reconcile(project: Project, fix: bool = False) -> List[Issue]:
    """Operations T§5.1, reconcile-fix T§2: report the inconsistencies from every record, instance, worktree and a
    live board read, each with its remedy; with ``fix``, repair the certain cases (skipping cards a live instance
    holds), then report again what remains, so that the result is the ``fixed`` issues followed by the remaining ones."""
    from kankan import cards
    cfg = project.reload_config()
    snap = project.board.snapshot(LIVE)
    raw = cards.parse_records(project)
    liveness = _instance_liveness(project)
    fixed: List[Issue] = []
    failures: Dict[str, Tuple[str, str]] = {}
    if fix:
        fixed, failures = _fix(project, snap, raw, liveness)
        cfg = project.reload_config()
        snap = project.board.snapshot(LIVE)
        raw = cards.parse_records(project)
        liveness = _instance_liveness(project)
    detected = _detect(project, snap, raw, liveness)
    inspections = _inspector_issues(project, fix)
    fixed += [issue for issue in inspections if issue.fixed]
    detected.issues.extend(issue for issue in inspections if not issue.fixed)
    _remedies(project, detected, fix, failures)
    return fixed + detected.issues


def _inspector_issues(project: Project, fix: bool) -> List[Issue]:
    """Inspector T§3–§4: the fix card creations of unknown outcome and the publications not complete yet; with ``fix``,
    a creation whose card is found by its marker and verified by its creation action is adopted first, and while no
    dispatcher runs the publications of known fix cards are continued (the dispatcher otherwise does it)."""
    from kankan import inspector_publish, inspectorstate, login
    issues: List[Issue] = []
    try:
        if fix:
            for entry in inspector_publish.unresolved(project):
                try:
                    if entry["fix_card"] is None and inspector_publish.reconcile(
                            project, entry["occurrence"]) == inspectorstate.CREATE_CREATED:
                        adopted = messages.RECONCILE_INSPECTOR_ADOPTED
                        issues.append(Issue("inspector_fix_card_adopted", entry["source"], adopted, True))
                except (KankanError, ValueError) as err:
                    project.log("inspector_publish_failed", occurrence=entry["occurrence"], error=str(err))
        if fix and not login.dispatcher_alive(project.paths):
            for entry in inspector_publish.unresolved(project):
                if entry["fix_card"] is None:
                    continue
                try:
                    source = project.board.card(entry["source"], LIVE)
                    inspector_publish.advance(project, entry["occurrence"], source)
                    if not any(e["occurrence"] == entry["occurrence"] for e in inspector_publish.unresolved(project)):
                        completed = messages.RECONCILE_INSPECTOR_COMPLETED
                        issues.append(Issue("inspector_publication_completed", entry["source"], completed, True))
                except (KankanError, ValueError) as err:
                    project.log("inspector_publish_failed", occurrence=entry["occurrence"], error=str(err))
        for entry in inspector_publish.unresolved(project):
            detail = messages.RECONCILE_INSPECTOR_DETAIL.format(reason=entry["reason"], marker=entry["marker"],
                                                                list=entry["list"])
            issues.append(Issue("inspector_publication", entry["source"], detail))
    except KankanError as err:
        issues.append(Issue("inspector_journal", "inspector", err.message))
    return issues


def _list_name(snap: Snapshot, list_id: Optional[str]) -> str:
    found = snap.lists.get(list_id) if list_id else None
    return found.name if found is not None else str(list_id)


def _fix(project: Project, snap: Snapshot, raw: Dict[str, Any], liveness: Mapping[str, str]
         ) -> Tuple[List[Issue], Dict[str, Tuple[str, str]]]:
    """``reconcile --fix``: convergence of the records no live instance holds (records of integrated cards in `Done`
    and of cards archived, deleted or on another board deleted), the stranded cards moved to the top of `Analysis`, the
    `Resume` labels collected, kankan's labels removed from `Done` cards, stale prefixes removed, orphan attachment
    directories, leftover `teamreview-*` worktrees and the partner attempts of instances that no longer exist (ended
    first, strong-weak T§6.4) deleted. Each step takes the project lock for its own short
    critical sections (workflow T§3.4). Also returns the reasons a repair of a card was skipped or failed (reconcile-fix
    T§2): card ID -> (``RECONCILE_REMEDY_SKIPPED`` or ``RECONCILE_REMEDY_FAILED``, reason)."""
    from kankan import cards, dispatcher, labels
    fixed: List[Issue] = []
    failures: Dict[str, Tuple[str, str]] = {}
    actor = cards.AdminActor()
    store = dispatcherstate.Store(project.paths)
    alive = instances.liveness_of(project)
    for event in cards.converge(project, actor, raw, snap, liveness=alive, state=store):
        if event.kind in ("out", "closed", "followed", "moved", "done"):
            fixed.append(Issue(f"record_{event.kind}", event.card, messages.RECONCILE_CONVERGED, True))
        elif event.kind == "read_failed":
            failures[event.card] = (messages.RECONCILE_REMEDY_FAILED, messages.RECONCILE_REASON_UNREAD)
    snap = project.board.snapshot(LIVE)
    records = workflow.parse_records(cards.parse_records(project))[0]
    stranded, stranded_failures = _fix_stranded(
        project, snap, records, {name: instances.liveness(project, name) for name in liveness})
    fixed += stranded
    failures.update(stranded_failures)
    snap = project.board.snapshot(LIVE)
    records = workflow.parse_records(cards.parse_records(project))[0]
    for label_id in labels.gc_resume_labels(project):
        fixed.append(Issue("resume_label_deleted", label_id, messages.RECONCILE_RESUME_DELETED, True))
    for card_id in dispatcher.repair_done_labels(project, snap, records, store):
        fixed.append(Issue("done_labels_removed", card_id, messages.RECONCILE_DONE_LABELS, True))

    def holder_alive(card_id: str) -> bool:
        record = records.get(card_id)
        return record is not None and record.holder is not None and alive(record.holder) == "alive"
    for card_id in dispatcher.remove_stale_prefixes(project, snap, holder_alive):
        fixed.append(Issue("stale_prefix_removed", card_id, messages.RECONCILE_PREFIX_REMOVED, True))
    for short in dispatcher.repair_orphan_attachments(project):
        fixed.append(Issue("attachment_dir_deleted", short, messages.RECONCILE_ATTACHMENTS, True))
    for name in dispatcher.repair_teamreview_worktrees(project, wait=True):
        fixed.append(Issue("teamreview_worktree_removed", name, messages.RECONCILE_TEAMREVIEW, True))
    from kankan import partners
    existing = [ref[len(INSTANCE_PREFIX):] for ref in project.refs.list_raw(INSTANCE_PREFIX)]  # read now, not before
    for name in partners.remove_orphans(project.paths, existing):
        fixed.append(Issue("partner_attempts_removed", name, messages.RECONCILE_PARTNERS, True))
    from kankan import suitewarden
    for name in suitewarden.end_orphans(project.paths, existing, messages.SUITE_INSTANCE_ENDED):
        fixed.append(Issue("full_test_run_ended", name, messages.RECONCILE_SUITE, True))
    project.log("reconcile_fix", fixed=len(fixed))
    return fixed, failures


def _fix_stranded(project: Project, snap: Snapshot, records: Dict[str, Any], liveness: Mapping[str, str]
                  ) -> Tuple[List[Issue], Dict[str, Tuple[str, str]]]:
    """The stranded cards moved to the top of `Analysis` with a comment saying their work was in another clone or
    lost, each checked again live under the project lock; the move releases a local record's holder (convergence then
    follows the move, workflow T§19.2) and the instance prefix is removed. Also returns why a card was skipped or
    refused (reconcile-fix T§2): card ID -> (how, reason)."""
    from kankan import cards
    cfg = project.cfg
    fixed: List[Issue] = []
    failures: Dict[str, Tuple[str, str]] = {}
    analysis = cfg.lists["analysis"]
    for card, why in _stranded(project, snap, records, liveness):
        with project_lock(project.paths):
            fresh = project.board.card(card.id, LIVE)
            value = project.refs.read(card_ref(card.id))
            if fresh is None or fresh.closed or fresh.list_id != card.list_id:
                failures[card.id] = (messages.RECONCILE_REMEDY_SKIPPED, messages.RECONCILE_REASON_MOVED)
                continue
            holder = value.meta.get("holder") if value is not None else None
            if isinstance(holder, str) and instances.liveness(project, holder) == "alive":
                failures[card.id] = (messages.RECONCILE_REMEDY_SKIPPED, messages.RECONCILE_REASON_TAKEN)
                continue
            text = messages.RECONCILE_STRANDED_LOST if why == "worktree_lost" else messages.RECONCILE_STRANDED_MOVED
            try:
                project.trello.move_card(card.id, analysis, "top")
                project.trello.comment_once(card.id, text.format(list=_list_name(snap, card.list_id)),
                                            f"stranded-{card.id}-{card.list_id}")
                fastpoll_titles.mutate_workflow_title(
                    project, card.id, lambda eff: prefix.plain_title(eff) if prefix.plain_title(eff) != eff else None)
            except KankanError as err:
                project.log("stranded_move_failed", card=card.id, error=err.message)
                failures[card.id] = (messages.RECONCILE_REMEDY_FAILED,
                                     messages.RECONCILE_REASON_REFUSED.format(error=err.message))
                continue
            project.log("stranded_card_moved", card=card.id, list=card.list_id, why=why)
        fixed.append(Issue("stranded_card_moved", card.id, messages.RECONCILE_STRANDED_FIXED.format(
            short=card.short, list=_list_name(snap, card.list_id)), True))
    if fixed:
        raw = cards.parse_records(project)
        cards.converge(project, cards.AdminActor(), raw, project.board.snapshot(LIVE),
                       liveness=instances.liveness_of(project), state=dispatcherstate.Store(project.paths))
    return fixed, failures


# The kinds `_detect` can emit that `_remedies` words explicitly (reconcile-fix T§3): a test checks the kinds of
# `Issue(...)` in this module against them.
REMEDY_KINDS = frozenset({
    "holder_not_alive", "instance_dead", "instance_unavailable", "reassignment_pending", "record_list_mismatch",
    "record_of_gone_card", "stale_prefix", "stranded_card", "attachment_dir_without_record", "done_without_merge",
    "unsatisfiable_dependency", "several_branches", "stale_blocked_worktree", "old_label", "push_failed",
    "integration_branch_checked_out", "foreign_commit", "binding_invalid", "malformed_record", "inspector_publication",
    "inspector_journal"})
_HOLDER_KINDS = frozenset({"holder_not_alive", "record_list_mismatch", "record_of_gone_card"})
_FIXABLE_KINDS = frozenset({"stale_prefix", "stranded_card", "attachment_dir_without_record"})
_UNREASONED_KINDS = frozenset({"stale_prefix", "attachment_dir_without_record"})


def _remedies(project: Project, detected: _Detected, fix: bool, failures: Mapping[str, Tuple[str, str]]) -> None:
    """Reconcile-fix T§3: set the ``remedy`` of every issue of ``detected`` (the repaired ones have none). The
    dispatcher, the stop record and the process record of each instance are read once."""
    from kankan import stopall
    running = login.dispatcher_alive(project.paths)
    start = "kankan start" if stopall.load_record(project.paths) is not None else "kankan up"
    gave_up: Dict[str, bool] = {}
    stranded = {issue.subject for issue in detected.issues if issue.kind == "stranded_card"}

    def given_up(name: str) -> bool:
        if name not in gave_up:
            gave_up[name] = bool((instances.read_proc(project, name) or {}).get("gave_up"))
        return gave_up[name]

    def repair(issue: Issue) -> str:
        if not fix:
            return messages.RECONCILE_REMEDY_FIX
        unknown = (messages.RECONCILE_REMEDY_FAILED, messages.RECONCILE_REMEDY_SEE_AUDIT)
        # prefix removal and attachment directories record no reason (reconcile-fix T§2)
        how, reason = unknown if issue.kind in _UNREASONED_KINDS else failures.get(issue.subject, unknown)
        return messages.RECONCILE_REMEDY_FIX_FAILED.format(how=how, reason=reason)

    def of_instance(name: str, card: Optional[str]) -> str:
        state = detected.liveness.get(name)
        if state is None:
            return messages.RECONCILE_REMEDY_RESET.format(instance=name, short=detected.shorts.get(card or "", card))
        if state == "unavailable":
            text = messages.RECONCILE_REMEDY_RECOVER.format(instance=name)
            return text if running else text + messages.RECONCILE_REMEDY_AND_START.format(start=start)
        if not running:
            return messages.RECONCILE_REMEDY_START.format(start=start)
        if given_up(name):
            return messages.RECONCILE_REMEDY_GAVE_UP.format(instance=name)
        return messages.RECONCILE_REMEDY_DISPATCHER_RESTARTS.format(instance=name)

    for issue in detected.issues:
        kind, name = issue.kind, issue.instance
        if issue.fixed:
            continue
        if kind in _FIXABLE_KINDS or (kind in _HOLDER_KINDS and name is None):
            text = repair(issue)
        elif kind == "holder_not_alive" and issue.subject in stranded:
            text = repair(issue)
        elif kind in _HOLDER_KINDS and name is not None and detected.liveness.get(name) == "alive":
            text = messages.RECONCILE_REMEDY_HELD_RUNNING
        elif kind in _HOLDER_KINDS and name is not None:
            text = of_instance(name, issue.subject)
        elif kind in ("instance_dead", "instance_unavailable") and name is not None:
            text = of_instance(name, None)
        elif kind == "reassignment_pending":
            text = messages.RECONCILE_REMEDY_REASSIGN_RUNNING if running \
                else messages.RECONCILE_REMEDY_START.format(start=start)
        elif kind == "done_without_merge":
            text = messages.RECONCILE_REMEDY_DONE_WITHOUT_MERGE
        elif kind == "unsatisfiable_dependency":
            text = messages.RECONCILE_REMEDY_DEPENDENCY
        elif kind == "several_branches":
            text = messages.RECONCILE_REMEDY_SEVERAL_BRANCHES
        elif kind == "stale_blocked_worktree":
            text = messages.RECONCILE_REMEDY_STALE_BLOCKED
        elif kind == "old_label":
            text = messages.RECONCILE_REMEDY_OLD_LABEL
        elif kind == "push_failed":
            text = messages.RECONCILE_REMEDY_PUSH_FAILED.format(branch=issue.subject)
        elif kind == "integration_branch_checked_out":
            text = messages.RECONCILE_REMEDY_CHECKED_OUT.format(path=issue.detail)
        elif kind == "foreign_commit":
            text = messages.RECONCILE_REMEDY_FOREIGN_COMMIT
        elif kind == "binding_invalid":
            text = messages.RECONCILE_REMEDY_DOCTOR
        elif kind == "malformed_record":
            text = messages.RECONCILE_REMEDY_MALFORMED
        elif kind == "inspector_publication":
            text = messages.RECONCILE_REMEDY_INSPECTOR
        elif kind == "inspector_journal":
            text = messages.RECONCILE_REMEDY_INSPECTOR_JOURNAL
        else:
            text = messages.RECONCILE_REMEDY_UNKNOWN
        issue.remedy = text


def issues_text(issues: List[Issue], fix: bool = False) -> str:
    """Reconcile-fix T§4: the repairs first, then the remaining issues grouped by remedy, each group followed by its
    remedy once."""
    if not issues:
        return messages.RECONCILE_NONE
    lines = [f"fixed {issue.kind}: {issue.subject} — {issue.detail}" for issue in issues if issue.fixed]
    remaining = [issue for issue in issues if not issue.fixed]
    if fix and not lines:
        lines.append(messages.RECONCILE_NOTHING_REPAIRED)
    groups: Dict[str, List[Issue]] = {}
    for issue in remaining:
        groups.setdefault(issue.remedy or "", []).append(issue)
    for remedy, members in groups.items():
        lines += [f"{issue.kind}: {issue.subject} — {issue.detail}" for issue in members]
        if remedy:
            lines.append(messages.RECONCILE_REMEDY_PREFIX + remedy)
    if fix and not remaining:
        lines.append(messages.RECONCILE_NONE_REMAIN)
    return "\n".join(lines)


def issues_data(issues: List[Issue]) -> List[Dict[str, Any]]:
    return [asdict(issue) for issue in issues]


__all__ = ["Issue", "adapter_check", "integration_branches", "integration_lines", "issues_data", "issues_text",
           "reconcile", "status", "status_text", "status_v1"]
