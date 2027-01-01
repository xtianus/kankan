"""Turbo mode (turbo-mode F, T): state, polling interval reduction, HTTP 429 auto-disable,
user activity detection (board actions and optional Power-Up passive presence),
`Global Commands` reconciliation, and `kankan status` reporting.

State lives in ``<gcd>/kankan/turbo.json`` (format 1), guarded for writes by the short
advisory lock ``<gcd>/kankan/turbo.lock``, never held across any Trello HTTP request.
Every write after Trello I/O reloads ``turbo.json`` under the lock and merges only the
fields it owns (matching ``op_id`` before clearing pending flags)."""

from __future__ import annotations

import json
import math
import re
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

from kankan import clock, messages, notify, trello, tune
from kankan.boardreader import LIVE, max_age
from kankan.config import atomic_write_json, file_lock, read_json
from kankan.errors import KankanError, Status
from kankan.trello import Action, Card, CheckItem, RateLimitEvent, Snapshot

if TYPE_CHECKING:
    from kankan.project import Project

POLL_KEYS = frozenset({"poll_seconds", "wait_poll_seconds", "settings_poll_seconds", "fast_poll_seconds"})
TURBO_NAME_ON = "Enable turbo mode \U0001F7E2"
TURBO_NAME_OFF = "Enable turbo mode \U0001F534"
UNSUPPORTED_RETRY = 86400
HANDLED_REFUSAL_LIMIT = 50
_FORMAT = 1
_TURBO_ITEM = re.compile(r"enable turbo mode(?:\s*(?:\U0001F7E2|\U0001F534)\uFE0F?)?", re.IGNORECASE)
_TRANSIENT = (Status.NETWORK_ERROR, Status.TRELLO_ERROR)

_malformed_logged: set[str] = set()
_last_observed: dict[str, tuple[bool, bool]] = {}


def _path(project: Project) -> Path:
    return project.paths.kankan_dir / "turbo.json"


def _lock(project: Project) -> Any:
    return file_lock(project.paths.kankan_dir / "turbo.lock", what="turbo lock")


def _empty() -> dict[str, Any]:
    return {
        "format": _FORMAT,
        "initialized": False,
        "board_enabled": True,
        "last_activity_at": None,
        "activity_cursor": "",
        "activity_read_at": None,
        "activity_unsupported": None,
        "powerup_last_raw": None,
        "ceiling_active": False,
        "ceiling_entered_at": None,
        "ceiling_unticked": False,
        "restore_tick": False,
        "rate_limit": None,
        "pending_rate_limit_comments": [],
        "ceiling_refusals": [],
        "handled_refusal_ids": [],
    }


def _number(value: Any) -> Optional[float]:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        return float(value)
    return None


def _now_ts(now: Optional[float]) -> float:
    return clock.now().timestamp() if now is None else now


def _parse_iso(value: str) -> Optional[datetime]:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.astimezone(timezone.utc) if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


def _iso_ms(value: datetime) -> str:
    utc = value.astimezone(timezone.utc)
    return utc.strftime("%Y-%m-%dT%H:%M:%S.") + f"{utc.microsecond // 1000:03d}Z"


def _load_rate_limit(raw: Any) -> Optional[dict[str, Any]]:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("rate_limit is not an object")
    at = _number(raw.get("at"))
    method = raw.get("method")
    path = raw.get("path")
    retry_raw = raw.get("retry_after")
    retry_after = None if retry_raw is None else _number(retry_raw)
    if retry_raw is not None and retry_after is None:
        raise ValueError("rate_limit.retry_after is invalid")
    op_id = raw.get("op_id")
    if (at is None or not isinstance(method, str) or not isinstance(path, str)
            or not isinstance(op_id, str) or not op_id):
        raise ValueError("rate_limit is missing required fields")
    retry_until = _number(raw.get("retry_until"))
    if retry_until is None:
        retry_until = at + (retry_after or 0.0)
    return {
        "at": at,
        "method": method,
        "path": path,
        "retry_after": retry_after,
        "retry_until": retry_until,
        "op_id": op_id,
        "pending_untick": raw.get("pending_untick") is True,
        "pending_comment": raw.get("pending_comment") is True,
    }


def _load_ceiling_refusals(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        raise ValueError("ceiling_refusals is not a list")
    entries: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("ceiling_refusals entry is not an object")
        op_id = item.get("op_id")
        file_label = item.get("file")
        action_id = item.get("action_id")
        if (not isinstance(op_id, str) or not op_id or not isinstance(file_label, str)
                or (action_id is not None and not isinstance(action_id, str))):
            raise ValueError("ceiling_refusals entry is invalid")
        covered = item.get("covered_action_ids", [action_id] if action_id else [])
        if not isinstance(covered, list) or not all(isinstance(value, str) for value in covered):
            raise ValueError("ceiling_refusals covered_action_ids is invalid")
        entries.append({
            "covered_action_ids": covered,
            "action_id": action_id,
            "op_id": op_id,
            "file": file_label,
            "pending_untick": item.get("pending_untick") is True,
            "pending_comment": item.get("pending_comment") is True,
        })
    return entries


def _load(project: Project) -> dict[str, Any]:
    """Read ``turbo.json`` lock-free; a missing or malformed file returns defaults (malformed logged once)."""
    path = _path(project)
    try:
        data = read_json(path, None)
        if data is None:
            return _empty()
        if not isinstance(data, dict):
            raise ValueError("not an object")
        state = _empty()
        state["initialized"] = data.get("initialized") is True
        if "board_enabled" in data:
            if not isinstance(data["board_enabled"], bool):
                raise ValueError("board_enabled is not a boolean")
            state["board_enabled"] = data["board_enabled"]
        for key in ("last_activity_at", "activity_read_at", "activity_unsupported", "powerup_last_raw"):
            raw = data.get(key)
            if raw is not None:
                parsed = _number(raw)
                if parsed is None:
                    raise ValueError(f"{key} is not a number")
                state[key] = parsed
        cursor = data.get("activity_cursor")
        if cursor is not None and not isinstance(cursor, str):
            raise ValueError("activity_cursor is not a string")
        state["activity_cursor"] = cursor or ""
        state["ceiling_active"] = data.get("ceiling_active") is True
        entered = data.get("ceiling_entered_at")
        if entered is not None and not isinstance(entered, str):
            raise ValueError("ceiling_entered_at is not a string")
        state["ceiling_entered_at"] = entered
        state["ceiling_unticked"] = data.get("ceiling_unticked") is True
        state["restore_tick"] = data.get("restore_tick") is True
        state["rate_limit"] = _load_rate_limit(data.get("rate_limit"))
        pending = data.get("pending_rate_limit_comments", [])
        if not isinstance(pending, list):
            raise ValueError("pending_rate_limit_comments is not a list")
        for entry in pending:
            parsed_entry = _load_rate_limit(entry)
            if parsed_entry is None:
                raise ValueError("pending_rate_limit_comments entry is invalid")
            state["pending_rate_limit_comments"].append(parsed_entry)
        if "ceiling_refusals" in data:
            state["ceiling_refusals"] = _load_ceiling_refusals(data["ceiling_refusals"])
        if "handled_refusal_ids" in data:
            handled = data["handled_refusal_ids"]
            if not isinstance(handled, list) or not all(isinstance(entry, str) for entry in handled):
                raise ValueError("handled_refusal_ids is invalid")
            state["handled_refusal_ids"] = [entry for entry in handled if entry][-HANDLED_REFUSAL_LIMIT:]
        return state
    except (OSError, ValueError, TypeError) as err:
        if str(path) not in _malformed_logged:
            _malformed_logged.add(str(path))
            project.log("turbo_state_malformed", error=str(err))
        return _empty()


def _save(project: Project, state: dict[str, Any]) -> None:
    atomic_write_json(_path(project), state, sort_keys=False)


def _record_handled_refusal(state: dict[str, Any], action_id: Optional[str]) -> None:
    if not action_id:
        return
    handled: list[str] = list(state["handled_refusal_ids"])
    if action_id in handled:
        handled.remove(action_id)
    handled.append(action_id)
    state["handled_refusal_ids"] = handled[-HANDLED_REFUSAL_LIMIT:]


def _record_refusal_entry(state: dict[str, Any], entry: Mapping[str, Any]) -> None:
    for action_id in [*entry.get("covered_action_ids", []), entry.get("action_id")]:
        _record_handled_refusal(state, action_id)


def is_rate_limited(project: Project) -> bool:
    """Whether a rate-limit disable is active, including after backoff."""
    return _load(project)["rate_limit"] is not None


def _is_enabled_from_state(turbo_mode: bool, state: Mapping[str, Any]) -> bool:
    return turbo_mode and bool(state["board_enabled"]) and state["rate_limit"] is None


def _is_active_from_state(turbo_mode: bool, idle_minutes: int, state: Mapping[str, Any], current: float) -> bool:
    if not _is_enabled_from_state(turbo_mode, state):
        return False
    if idle_minutes <= 0:
        return True
    last_activity = state["last_activity_at"]
    if last_activity is None:
        return True
    return bool((current - float(last_activity)) < idle_minutes * 60)


def _log_transitions(project: Project, before_pair: tuple[bool, bool], turbo_mode: bool, idle_minutes: int,
                     state: Mapping[str, Any], current: float) -> None:
    after_enabled = _is_enabled_from_state(turbo_mode, state)
    after_active = _is_active_from_state(turbo_mode, idle_minutes, state, current)
    after_pair = (after_enabled, after_active)
    before_enabled, before_active = before_pair
    if not before_enabled and after_enabled:
        project.log("turbo_enabled", active=after_active)
    elif before_enabled and not after_enabled:
        reason = "config" if not turbo_mode else ("rate_limit" if state["rate_limit"] is not None else "user")
        project.log("turbo_disabled", reason=reason)
    elif before_enabled and after_enabled:
        if before_active and not after_active:
            project.log("turbo_paused_idle")
        elif not before_active and after_active:
            project.log("turbo_resumed_idle")
    _last_observed[str(project.paths.kankan_dir)] = after_pair


# ---------------------------------------------------------------------- public queries and hooks

def matches_item(name: str) -> bool:
    """Whether a ``Commands`` check-item name is the ``Enable turbo mode`` item (T§6.1)."""
    return _TURBO_ITEM.fullmatch(name.strip()) is not None


def is_active(project: Project, now: Optional[float] = None) -> bool:
    """Whether turbo mode is currently active (reducing board polling intervals to one third, T§3)."""
    if not project.settings.get("turbo_mode"):
        return False
    state = _load(project)
    idle_minutes = int(project.settings.get("turbo_idle_minutes"))
    return _is_active_from_state(True, idle_minutes, state, _now_ts(now))


def poll_interval(project: Project, key: str, now: Optional[float] = None) -> int:
    """The effective polling interval for ``key``: ``max(1, base // 3)`` while active and ``key`` in ``POLL_KEYS``."""
    base = int(project.settings.get(key))
    if key not in POLL_KEYS or not is_active(project, now):
        return base
    return max(1, base // 3)


def in_rate_limit_backoff(project: Project, now: Optional[float] = None) -> bool:
    """Whether an active HTTP 429 disable is still waiting out Trello's ``Retry-After`` window (T§6.2)."""
    rate_limit = _load(project)["rate_limit"]
    if rate_limit is None:
        return False
    return bool(_now_ts(now) < float(rate_limit["retry_until"]))


def on_rate_limit(project: Project, event: RateLimitEvent) -> None:
    """Record the first HTTP 429 response returned by Trello (T§4.3); writes only ``turbo.json``."""
    with _lock(project):
        if not project.settings.get("turbo_mode"):
            return
        state = _load(project)
        now = clock.now().timestamp()
        existing = state["rate_limit"]
        if existing is not None:
            if event.retry_after is not None:
                new_until = now + event.retry_after
                if new_until > float(existing["retry_until"]):
                    existing["retry_until"] = new_until
                    _save(project, state)
            return
        if not state["board_enabled"]:
            return
        state["initialized"] = True
        state["board_enabled"] = False
        state["restore_tick"] = False
        state["rate_limit"] = {
            "at": now,
            "method": event.method,
            "path": event.path,
            "retry_after": event.retry_after,
            "retry_until": now + (event.retry_after or 0.0),
            "op_id": f"turbo-429-{uuid.uuid4().hex[:12]}",
            "pending_untick": True,
            "pending_comment": True,
        }
        _save(project, state)
    project.log("turbo_rate_limited", method=event.method, path=event.path, retry_after=event.retry_after)


# ---------------------------------------------------------------------- activity observation (T§5)

def _extract_powerup_activity(plugin_data: list[dict[str, Any]]) -> Optional[float]:
    found: list[float] = []
    for entry in plugin_data:
        if not isinstance(entry, dict):
            continue
        if entry.get("scope", "board") != "board" or entry.get("access", "shared") != "shared":
            continue
        raw_value = entry.get("value")
        if not isinstance(raw_value, str):
            continue
        try:
            obj = json.loads(raw_value)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        value = obj.get("turboActivityAt")
        if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value > 0:
            found.append(float(value))
    return max(found) if found else None


def observe_activity(project: Project, snapshot: Snapshot, *, startup: bool) -> None:
    """Combine board ``pluginData`` (every cycle) and throttled ``board_user_activity`` (T§5)."""
    now = clock.now().timestamp()
    turbo_mode = bool(project.settings.get("turbo_mode"))
    idle_minutes = int(project.settings.get("turbo_idle_minutes"))
    base_poll = int(project.settings.get("poll_seconds"))
    raw_powerup = _extract_powerup_activity(snapshot.plugin_data)
    with _lock(project):
        state = _load(project)
        changed = False
        if raw_powerup is not None and raw_powerup != state["powerup_last_raw"]:
            prev = state["powerup_last_raw"]
            state["powerup_last_raw"] = raw_powerup
            candidate = min(raw_powerup / 1000.0, now) if (startup or prev is None) else now
            if state["last_activity_at"] is None or candidate > state["last_activity_at"]:
                state["last_activity_at"] = candidate
            changed = True
        enabled = _is_enabled_from_state(turbo_mode, state)
        active = _is_active_from_state(turbo_mode, idle_minutes, state, now)
        interval = max(1, base_poll // 3) if active else base_poll
        unsupported = state["activity_unsupported"]
        unsupported_active = unsupported is not None and (now - unsupported) < UNSUPPORTED_RETRY
        due = startup or state["activity_read_at"] is None or (now - state["activity_read_at"]) >= interval
        should_read = enabled and idle_minutes > 0 and not unsupported_active and due
        cursor: Optional[str] = state["activity_cursor"] or None
        if should_read:
            state["activity_read_at"] = now
            changed = True
        if changed:
            _save(project, state)
    if not should_read:
        return
    try:
        read = project.board.board_user_activity(cursor, limit=1000)
        if read.refused:
            with _lock(project):
                state = _load(project)
                if state["activity_unsupported"] is None:
                    project.log("turbo_activity_unsupported")
                state["activity_unsupported"] = now
                _save(project, state)
            return
        members = notify.input_members(project, max_age(interval))
        if any(action.member_id and action.member_id not in members for action in read.actions):
            kankan_member_id = _safe_kankan_member_id(project)
            if any(action.member_id and action.member_id not in members and action.member_id != kankan_member_id
                   for action in read.actions):
                members = notify.input_members(project, LIVE)
    except KankanError as err:
        if err.status in _TRANSIENT:
            project.log("turbo_activity_read_failed", status=err.status.value, error=err.message)
            return
        raise
    read_now = clock.now().timestamp()
    max_event_at: Optional[float] = None
    action_dates: list[str] = []
    for action in read.actions:
        if action.date:
            action_dates.append(action.date)
        if action.member_id not in members:
            continue
        parsed = _parse_iso(action.date)
        if parsed is None:
            continue
        if read.response_date is not None:
            age = max(0.0, (read.response_date - parsed).total_seconds())
            event_at = read_now - age
        else:
            event_at = min(parsed.timestamp(), read_now)
        if max_event_at is None or event_at > max_event_at:
            max_event_at = event_at
    with _lock(project):
        state = _load(project)
        merged = False
        if state["activity_unsupported"] is not None:
            state["activity_unsupported"] = None
            merged = True
        if max_event_at is not None and (state["last_activity_at"] is None or max_event_at > state["last_activity_at"]):
            state["last_activity_at"] = max_event_at
            merged = True
        if action_dates:
            epoch = datetime.min.replace(tzinfo=timezone.utc)
            newest = max(action_dates, key=lambda d: (_parse_iso(d) or epoch, d))
            current_cursor = state["activity_cursor"]
            if not current_cursor or ((_parse_iso(newest) or epoch), newest) > (
                    (_parse_iso(current_cursor) or epoch), current_cursor):
                state["activity_cursor"] = newest
                merged = True
        elif not state["activity_cursor"] and read.response_date is not None:
            state["activity_cursor"] = _iso_ms(read.response_date)
            merged = True
        if merged:
            _save(project, state)


# ---------------------------------------------------------------------- Global Commands reconciliation (T§6.2)

@dataclass
class ReconcilePlan:
    """What ``globalcommands._write`` applies and confirms for ``Enable turbo mode``."""
    name: str
    want_ticked: bool
    active: bool
    matching: list[CheckItem]
    untick_items: list[CheckItem] = field(default_factory=list)
    rate_limit_untick_op_id: Optional[str] = None
    ceiling_untick_op_ids: list[str] = field(default_factory=list)
    restore_tick: bool = False
    ceiling_active: bool = False
    rate_limit_backoff: bool = False
    pending_rate_limit_comment: Optional[dict[str, Any]] = None
    pending_ceiling_comments: list[dict[str, Any]] = field(default_factory=list)
    pending_rate_limit_comments: list[dict[str, Any]] = field(default_factory=list)


def _is_ticked(item: CheckItem) -> bool:
    return item.state == "complete"


def _read_check_item_actions(project: Project, card_id: str) -> Optional[list[Action]]:
    try:
        return project.board.check_item_actions(card_id)
    except KankanError as err:
        if err.status in _TRANSIENT:
            project.log("turbo_refusal_actions_failed", card=card_id, status=err.status.value, error=err.message)
            return None
        raise


def _safe_kankan_member_id(project: Project) -> Optional[str]:
    try:
        return notify.kankan_member_id(project)
    except KankanError as err:
        if err.status in _TRANSIENT:
            return None
        raise


def _matching_complete_actions(actions: list[Action], matching_ids: set[str], kankan_member: str) -> list[Action]:
    result: list[Action] = []
    for action in actions:
        if action.type != "updateCheckItemStateOnCard" or action.member_id == kankan_member:
            continue
        check_item = action.data.get("checkItem")
        if (isinstance(check_item, dict) and check_item.get("id") in matching_ids
                and check_item.get("state") == "complete"):
            result.append(action)
    return result


def _ceiling_source(project: Project) -> str:
    return project.settings.source("turbo_mode") or f"{tune.TUNE_DIR}/{tune.LOCAL_FILE}"


def tick_without_card(project: Project, snapshot: Snapshot, *, startup: bool) -> None:
    """Reconcile turbo activity and ceiling transitions when no single open ``Global Commands`` card exists."""
    observe_activity(project, snapshot, startup=startup)
    now = clock.now().timestamp()
    turbo_mode = bool(project.settings.get("turbo_mode"))
    idle_minutes = int(project.settings.get("turbo_idle_minutes"))
    key = str(project.paths.kankan_dir)
    with _lock(project):
        state = _load(project)
        before_pair = _last_observed.get(key, (
            _is_enabled_from_state(turbo_mode, state),
            _is_active_from_state(turbo_mode, idle_minutes, state, now),
        ))
        changed = False
        if not turbo_mode and not state["ceiling_active"]:
            state["ceiling_active"] = True
            state["initialized"] = True
            state["restore_tick"] = False
            state["ceiling_unticked"] = False
            state["ceiling_entered_at"] = _iso_ms(datetime.fromtimestamp(now, timezone.utc))
            changed = True
        elif turbo_mode and state["ceiling_active"]:
            state["ceiling_active"] = False
            state["ceiling_entered_at"] = None
            state["ceiling_unticked"] = False
            state["ceiling_refusals"] = []
            if state["board_enabled"] and state["rate_limit"] is None:
                state["restore_tick"] = True
                if state["last_activity_at"] is None:
                    state["last_activity_at"] = now
            changed = True
        if changed:
            _save(project, state)
    _log_transitions(project, before_pair, turbo_mode, idle_minutes, state, now)


def _plan_from_state(turbo_mode: bool, idle_minutes: int, state: Mapping[str, Any], matching: list[CheckItem],
                     now: float) -> ReconcilePlan:
    want_ticked = turbo_mode and bool(state["board_enabled"]) and state["rate_limit"] is None
    active = _is_active_from_state(turbo_mode, idle_minutes, state, now)
    name = TURBO_NAME_ON if active else TURBO_NAME_OFF
    ticked_items = [item for item in matching if _is_ticked(item)]
    rl = state["rate_limit"]
    untick_items: list[CheckItem] = []
    rl_untick_op_id: Optional[str] = None
    ceiling_untick_op_ids: list[str] = []
    if rl is not None and rl["pending_untick"]:
        if now >= rl["retry_until"]:
            untick_items = ticked_items
            rl_untick_op_id = rl["op_id"]
    elif not turbo_mode:
        untick_items = ticked_items
        ceiling_untick_op_ids = [entry["op_id"] for entry in state["ceiling_refusals"] if entry["pending_untick"]]
    pending_rl_comment = dict(rl) if (rl is not None and rl["pending_comment"] and now >= rl["retry_until"]) else None
    rate_limit_backoff = rl is not None and now < rl["retry_until"]
    pending_ceiling_comments = [dict(entry) for entry in state["ceiling_refusals"]
                                if entry["pending_comment"] and not rate_limit_backoff]
    pending_rl_comments = [dict(entry) for entry in state["pending_rate_limit_comments"]
                           if now >= entry["retry_until"]]
    return ReconcilePlan(
        name=name,
        want_ticked=want_ticked,
        active=active,
        matching=list(matching),
        untick_items=untick_items,
        rate_limit_untick_op_id=rl_untick_op_id,
        ceiling_untick_op_ids=ceiling_untick_op_ids,
        restore_tick=bool(state["restore_tick"]) and turbo_mode and bool(state["board_enabled"]) and rl is None,
        ceiling_active=bool(state["ceiling_active"]),
        rate_limit_backoff=rate_limit_backoff,
        pending_rate_limit_comments=pending_rl_comments,
        pending_rate_limit_comment=pending_rl_comment,
        pending_ceiling_comments=pending_ceiling_comments,
    )


def reconcile(project: Project, snapshot: Snapshot, card: Card, matching: list[CheckItem], *,
              startup: bool) -> ReconcilePlan:
    """Run step a (activity observation) and step b (state machine) for a single open ``Global Commands`` card."""
    observe_activity(project, snapshot, startup=startup)
    now = clock.now().timestamp()
    turbo_mode = bool(project.settings.get("turbo_mode"))
    idle_minutes = int(project.settings.get("turbo_idle_minutes"))
    any_ticked = any(_is_ticked(item) for item in matching)
    matching_ids = {item.id for item in matching}
    key = str(project.paths.kankan_dir)
    need_seed_m11 = False
    need_refusal_m11 = False
    with _lock(project):
        state = _load(project)
        before_pair = _last_observed.get(key, (
            _is_enabled_from_state(turbo_mode, state),
            _is_active_from_state(turbo_mode, idle_minutes, state, now),
        ))
        changed = False
        rl = state["rate_limit"]
        if rl is not None and rl["pending_untick"]:
            if matching and not any_ticked:
                rl["pending_untick"] = False
                changed = True
        elif not turbo_mode:
            if not state["ceiling_active"]:
                state["ceiling_active"] = True
                state["initialized"] = True
                state["restore_tick"] = False
                state["ceiling_entered_at"] = _iso_ms(datetime.fromtimestamp(now, timezone.utc))
                state["ceiling_unticked"] = bool(matching) and not any_ticked
                need_seed_m11 = any_ticked
                changed = True
            elif any_ticked:
                need_refusal_m11 = True
            elif matching:
                if not state["ceiling_unticked"]:
                    state["ceiling_unticked"] = True
                    changed = True
                remaining: list[dict[str, Any]] = []
                for entry in state["ceiling_refusals"]:
                    if entry["pending_untick"]:
                        entry["pending_untick"] = False
                        changed = True
                    if not entry["pending_untick"] and not entry["pending_comment"]:
                        _record_refusal_entry(state, entry)
                        changed = True
                    else:
                        remaining.append(entry)
                state["ceiling_refusals"] = remaining
        else:
            if state["ceiling_active"]:
                state["ceiling_active"] = False
                state["ceiling_entered_at"] = None
                state["ceiling_unticked"] = False
                state["ceiling_refusals"] = []
                if state["board_enabled"] and rl is None:
                    if state["last_activity_at"] is None:
                        state["last_activity_at"] = now
                    if not any_ticked:
                        state["restore_tick"] = True
                changed = True
            elif not state["initialized"]:
                state["initialized"] = True
                state["board_enabled"] = any_ticked if matching else True
                if state["board_enabled"]:
                    state["last_activity_at"] = now
                changed = True
            elif state["restore_tick"]:
                if not state["board_enabled"] or rl is not None:
                    state["restore_tick"] = False
                    changed = True
                elif any_ticked:
                    state["restore_tick"] = False
                    changed = True
            elif matching:
                if any_ticked and not state["board_enabled"]:
                    state["board_enabled"] = True
                    if rl is not None and rl["pending_comment"]:
                        state["pending_rate_limit_comments"].append(dict(rl))
                    state["rate_limit"] = None
                    state["last_activity_at"] = now
                    changed = True
                elif not any_ticked and state["board_enabled"]:
                    state["board_enabled"] = False
                    changed = True
        if changed:
            _save(project, state)
    if need_seed_m11:
        actions = _read_check_item_actions(project, card.id)
        member_id = _safe_kankan_member_id(project) if actions else None
        if actions and member_id is not None:
            seed_ids = [action.id for action in _matching_complete_actions(actions, matching_ids, member_id)
                        if action.id]
            if seed_ids:
                with _lock(project):
                    state = _load(project)
                    for action_id in reversed(seed_ids):
                        _record_handled_refusal(state, action_id)
                    _save(project, state)
    elif need_refusal_m11:
        actions = _read_check_item_actions(project, card.id)
        member_id = _safe_kankan_member_id(project) if actions else None
        source = _ceiling_source(project)
        with _lock(project):
            state = _load(project)
            rl_now = state["rate_limit"]
            if (rl_now is None or not rl_now["pending_untick"]) and state["ceiling_active"]:
                matched_ids: list[str] = []
                if actions is not None and member_id is not None:
                    entered_at = _parse_iso(state["ceiling_entered_at"]) if state["ceiling_entered_at"] else None
                    existing_ids = {action_id for entry in state["ceiling_refusals"]
                                    for action_id in [entry.get("action_id"), *entry["covered_action_ids"]]
                                    if action_id}
                    handled_ids = set(state["handled_refusal_ids"])
                    for action in _matching_complete_actions(actions, matching_ids, member_id):
                        if not action.id or action.id in handled_ids or action.id in existing_ids or action.id in matched_ids:
                            continue
                        if entered_at is not None:
                            action_at = _parse_iso(action.date)
                            if action_at is None or action_at < entered_at:
                                continue
                        matched_ids.append(action.id)
                fallback = next((entry for entry in state["ceiling_refusals"]
                                   if entry["pending_untick"] and entry["action_id"] is None), None)
                if fallback is not None and matched_ids:
                    fallback["action_id"] = matched_ids[0]
                    fallback["covered_action_ids"] = matched_ids
                    _save(project, state)
                elif fallback is None and (matched_ids or (state["ceiling_unticked"] and not any(
                        entry["pending_untick"] for entry in state["ceiling_refusals"]))):
                    state["ceiling_refusals"].append({
                        "action_id": matched_ids[0] if matched_ids else None,
                        "covered_action_ids": matched_ids,
                        "op_id": f"turbo-ceiling-{uuid.uuid4().hex[:12]}",
                        "file": source,
                        "pending_untick": True,
                        "pending_comment": True,
                    })
                    state["ceiling_unticked"] = False
                    _save(project, state)
    _log_transitions(project, before_pair, turbo_mode, idle_minutes, state, now)
    return _plan_from_state(turbo_mode, idle_minutes, state, matching, now)


def confirm_untick(project: Project, plan: ReconcilePlan) -> None:
    """Reload and merge ``pending_untick = False`` after all scheduled unticks succeeded (matching ``op_id``)."""
    if plan.rate_limit_untick_op_id is None and not plan.ceiling_untick_op_ids and not plan.ceiling_active:
        return
    with _lock(project):
        state = _load(project)
        changed = False
        if (plan.rate_limit_untick_op_id is not None and state["rate_limit"] is not None
                and state["rate_limit"]["op_id"] == plan.rate_limit_untick_op_id
                and state["rate_limit"]["pending_untick"]):
            state["rate_limit"]["pending_untick"] = False
            changed = True
        if plan.ceiling_active and state["ceiling_active"] and not state["ceiling_unticked"]:
            state["ceiling_unticked"] = True
            changed = True
        if plan.ceiling_untick_op_ids:
            op_ids = set(plan.ceiling_untick_op_ids)
            remaining: list[dict[str, Any]] = []
            for entry in state["ceiling_refusals"]:
                if entry["op_id"] in op_ids and entry["pending_untick"]:
                    entry["pending_untick"] = False
                    changed = True
                if not entry["pending_untick"] and not entry["pending_comment"]:
                    _record_refusal_entry(state, entry)
                    changed = True
                else:
                    remaining.append(entry)
            state["ceiling_refusals"] = remaining
        if changed:
            _save(project, state)


def confirm_restore_tick(project: Project) -> None:
    """Reload and clear ``restore_tick`` only while still ``board_enabled`` with no rate-limit disable."""
    with _lock(project):
        state = _load(project)
        if state["restore_tick"] and state["board_enabled"] and state["rate_limit"] is None:
            state["restore_tick"] = False
            _save(project, state)


def confirm_create(project: Project, plan: ReconcilePlan, outcome: Optional[str]) -> None:
    """Reload and clear pending flags only when creation or live reread confirmed ``outcome`` (``ticked``/``unticked``)."""
    if outcome not in ("ticked", "unticked"):
        return
    with _lock(project):
        state = _load(project)
        changed = False
        if outcome == "unticked" and not plan.want_ticked:
            if (plan.rate_limit_untick_op_id is not None and state["rate_limit"] is not None
                    and state["rate_limit"]["op_id"] == plan.rate_limit_untick_op_id
                    and state["rate_limit"]["pending_untick"]):
                state["rate_limit"]["pending_untick"] = False
                changed = True
            if plan.ceiling_active and state["ceiling_active"] and not state["ceiling_unticked"]:
                state["ceiling_unticked"] = True
                changed = True
            if plan.ceiling_untick_op_ids:
                op_ids = set(plan.ceiling_untick_op_ids)
                remaining: list[dict[str, Any]] = []
                for entry in state["ceiling_refusals"]:
                    if entry["op_id"] in op_ids and entry["pending_untick"]:
                        entry["pending_untick"] = False
                        changed = True
                    if not entry["pending_untick"] and not entry["pending_comment"]:
                        _record_refusal_entry(state, entry)
                        changed = True
                    else:
                        remaining.append(entry)
                state["ceiling_refusals"] = remaining
        elif outcome == "ticked" and plan.want_ticked:
            if state["restore_tick"] and state["board_enabled"] and state["rate_limit"] is None:
                state["restore_tick"] = False
                changed = True
        if changed:
            _save(project, state)


def _format_retry_after(seconds: float) -> str:
    if seconds == int(seconds):
        return str(int(seconds))
    return f"{seconds:.1f}".rstrip("0").rstrip(".")


def post_pending_comments(project: Project, card_id: str, plan: ReconcilePlan,
                          attempt: Callable[[str, Callable[[], object]], bool]) -> None:
    """Post deduplicated pending rate-limit and ceiling-refusal comments (T§6.2 step c.5)."""
    rate_limits = list(plan.pending_rate_limit_comments)
    if plan.pending_rate_limit_comment is not None:
        rate_limits.append(plan.pending_rate_limit_comment)
    refusals = plan.pending_ceiling_comments
    if not rate_limits and not refusals:
        return
    loaded: list[list[trello.Comment]] = []
    if not attempt("comments", lambda: loaded.append(project.board.thread(card_id, LIVE))):
        return
    comments = loaded[0]
    for rl in rate_limits:
        if in_rate_limit_backoff(project):
            return
        op_id = rl["op_id"]
        mark = trello.marker(op_id)
        if any(comment.text.rstrip().endswith(mark) for comment in comments):
            posted = True
        else:
            retry_note = (messages.TURBO_RATE_LIMIT_RETRY_AFTER.format(seconds=_format_retry_after(rl["retry_after"]))
                          if rl["retry_after"] is not None else "")
            base_text = messages.TURBO_RATE_LIMIT_COMMENT.format(
                method=rl["method"], path=rl["path"], at=messages.local_time(rl["at"]), retry_after_note=retry_note)
            text = notify.with_mention(project, card_id, base_text)
            if in_rate_limit_backoff(project):
                return
            posted = attempt("comment", partial(project.trello.add_comment, card_id, text, op_id))
        if posted:
            with _lock(project):
                state = _load(project)
                if state["rate_limit"] is not None and state["rate_limit"]["op_id"] == op_id:
                    if state["rate_limit"]["pending_comment"]:
                        state["rate_limit"]["pending_comment"] = False
                        _save(project, state)
                pending = state["pending_rate_limit_comments"]
                remaining_rl = [entry for entry in pending if entry["op_id"] != op_id]
                if len(remaining_rl) != len(pending):
                    state["pending_rate_limit_comments"] = remaining_rl
                    _save(project, state)
    for entry in refusals:
        if in_rate_limit_backoff(project):
            return
        op_id = entry["op_id"]
        mark = trello.marker(op_id)
        if any(comment.text.rstrip().endswith(mark) for comment in comments):
            posted = True
        else:
            text = messages.TURBO_CEILING_COMMENT.format(file=entry["file"])
            if in_rate_limit_backoff(project):
                return
            posted = attempt("comment", partial(project.trello.add_comment, card_id, text, op_id))
        if posted:
            with _lock(project):
                state = _load(project)
                changed = False
                remaining: list[dict[str, Any]] = []
                for current in state["ceiling_refusals"]:
                    if current["op_id"] == op_id:
                        if current["pending_comment"]:
                            current["pending_comment"] = False
                            changed = True
                        _record_refusal_entry(state, current)
                        if not current["pending_untick"] and not current["pending_comment"]:
                            changed = True
                            continue
                    remaining.append(current)
                if changed:
                    state["ceiling_refusals"] = remaining
                    _save(project, state)


# ---------------------------------------------------------------------- status reporting (T§7)

def status_entry(project: Project, now: Optional[float] = None) -> dict[str, Any]:
    """Lock-free status dictionary for ``kankan status``, recomputed against ``clock.now()``."""
    current = _now_ts(now)
    configured = bool(project.settings.get("turbo_mode"))
    configured_source = project.settings.source("turbo_mode")
    idle_minutes = int(project.settings.get("turbo_idle_minutes"))
    data = _load(project)
    board_enabled = bool(data["board_enabled"])
    last_activity = data["last_activity_at"]
    elapsed = max(0.0, current - last_activity) if last_activity is not None else None
    rate_limit = data["rate_limit"]
    if not configured:
        state, reason, active = "off", "config", False
    elif rate_limit is not None:
        state, reason, active = "off", "rate_limit", False
    elif not board_enabled:
        state, reason, active = "off", "user", False
    elif idle_minutes > 0 and elapsed is not None and elapsed >= idle_minutes * 60:
        state, reason, active = "paused", "idle", False
    else:
        state, reason, active = "on", None, True
    idle_remaining_minutes: Optional[int] = None
    idle_elapsed_minutes: Optional[int] = None
    if state == "on" and idle_minutes > 0:
        idle_remaining_minutes = (idle_minutes if elapsed is None
                                  else max(1, math.ceil((idle_minutes * 60 - elapsed) / 60)))
    elif state == "paused" and elapsed is not None:
        idle_elapsed_minutes = math.floor(elapsed / 60)
    return {
        "configured": configured,
        "configured_source": configured_source,
        "board_enabled": board_enabled,
        "active": active,
        "state": state,
        "reason": reason,
        "idle_minutes": idle_minutes,
        "last_activity_at": (clock.iso(datetime.fromtimestamp(last_activity, timezone.utc))
                             if last_activity is not None else None),
        "idle_elapsed_minutes": idle_elapsed_minutes,
        "idle_remaining_minutes": idle_remaining_minutes,
        "rate_limit": ({"at": clock.iso(datetime.fromtimestamp(rate_limit["at"], timezone.utc)),
                        "method": rate_limit["method"], "path": rate_limit["path"],
                        "retry_after": rate_limit["retry_after"]}
                       if rate_limit is not None else None),
    }
