"""Observe fast-poll windows on active cards (trello-power-up T§4–§6).

Presence expires from the timestamp's local origin. Member activity expires from the time kankan noticed it.
The state lives in `fast-poll.json`, with updates serialized by `fast-poll.lock`. Trello reads and title
reconciliation run outside that lock.
"""

from __future__ import annotations

import json
import math
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from typing import TYPE_CHECKING, Any, Iterable, Optional

from kankan import notify
from kankan import turbo
from kankan.boardreader import LIVE, max_age
from kankan.config import atomic_write_json, file_lock, read_json
from kankan.errors import KankanError, Status
from kankan.trello import MARKER_PREFIX, Action, BoardPlugin, Card, Snapshot

if TYPE_CHECKING:
    from kankan.cards import Actor
    from kankan.fastpoll_titles import JournalView
    from kankan.project import Project

SETTINGS = "settings"
CONTROL = "control"
GLOBAL_COMMANDS = "global_commands"
LOGIN = "login"
WORKFLOW = "workflow"
KANKAN_KINDS = (SETTINGS, CONTROL, GLOBAL_COMMANDS, LOGIN)
ALL_KINDS = (*KANKAN_KINDS, WORKFLOW)
CANONICAL_CONNECTOR_URL = "https://xtianus.github.io/kankan/power-up/index.html"
PRESENCE_KEY = "presenceAt"
MAX_FUTURE_SKEW_SECONDS = 30
_plugins_retry_at: dict[Path, float] = {}

UNSUPPORTED_RETRY = 24 * 3600  # a refused activity read is tried again after a day (fast-poll T§2)
ACTIVITY_TYPES = ("commentCard", "updateCheckItemStateOnCard")
TRANSIENT = (Status.NETWORK_ERROR, Status.TRELLO_ERROR)

_malformed_logged: set[str] = set()


@dataclass(frozen=True)
class Window:
    """An open window: the card, its kind (settings, control, workflow, global commands or login), its title and the
    wall-clock time it closes at without further activity."""
    card_id: str
    kind: str
    name: str
    expires_at: float


def _path(project: Project) -> Path:
    return project.paths.kankan_dir / "fast-poll.json"


def _lock(project: Project) -> Any:
    return file_lock(project.paths.kankan_dir / "fast-poll.lock", what="fast-poll lock")


def _empty() -> dict[str, Any]:
    return {"cursor": "", "read_at": None, "windows": {}, "backoff_until": None, "failing": False,
            "unsupported": None, "discovered_power_up_id": None, "ambiguous_power_up": [],
            "plugins_unsupported_logged": False, "suppressed_presence": {}}


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return float(value) if math.isfinite(value) else None
    except OverflowError:
        return None


def _load(project: Project) -> dict[str, Any]:
    """The state; a missing file is empty, a malformed one too (logged once per process)."""
    path = _path(project)
    try:
        data = read_json(path, None)
        if data is None:
            return _empty()
        if not isinstance(data, dict):
            raise ValueError("not an object")
        state = _empty()
        state["cursor"] = data.get("cursor") if isinstance(data.get("cursor"), str) else ""
        for key in ("read_at", "backoff_until", "unsupported"):
            state[key] = _number(data.get(key))
        state["failing"] = data.get("failing") is True
        windows = data.get("windows")
        if not isinstance(windows, dict):
            raise ValueError("windows is not an object")
        discovered = data.get("discovered_power_up_id")
        if isinstance(discovered, str) and discovered:
            state["discovered_power_up_id"] = discovered
        ambiguous = data.get("ambiguous_power_up")
        if isinstance(ambiguous, list):
            state["ambiguous_power_up"] = sorted({item for item in ambiguous if isinstance(item, str) and item})
        state["plugins_unsupported_logged"] = data.get("plugins_unsupported_logged") is True
        suppressed = data.get("suppressed_presence")
        if isinstance(suppressed, dict):
            state["suppressed_presence"] = {key: ts for key, value in suppressed.items()
                                            if (ts := _number(value)) is not None and ts > 0}
        for card_id, record in windows.items():
            if not isinstance(record, dict) or record.get("kind") not in ALL_KINDS:
                continue
            noticed = _number(record.get("noticed_at"))
            presence = _number(record.get("presence_at"))
            origin = _number(record.get("presence_origin"))
            if presence is None or origin is None:
                presence = origin = None
            if noticed is None and origin is None:
                continue
            window = {"kind": record["kind"], "name": str(record.get("name") or ""),
                      "noticed_at": noticed, "presence_at": presence, "presence_origin": origin}
            opening_id = record.get("opening_id")
            if isinstance(opening_id, str) and opening_id:
                window["opening_id"] = opening_id
            state["windows"][card_id] = window
        return state
    except (OSError, ValueError, TypeError) as err:
        if str(path) not in _malformed_logged:
            _malformed_logged.add(str(path))
            project.log("fast_poll_state_malformed", error=str(err))
        return _empty()


def _save(project: Project, state: dict[str, Any]) -> None:
    atomic_write_json(_path(project), state)


def _duration(project: Project) -> int:
    return int(project.settings.get("fast_window_seconds"))


def _interval(project: Project) -> int:
    return turbo.poll_interval(project, "fast_poll_seconds")


def _expiry(record: dict[str, Any], duration: int) -> float:
    return max(float(value) for value in (record.get("noticed_at"), record.get("presence_origin"))
               if value is not None) + duration


def _open(state: dict[str, Any], duration: int, now: float) -> list[Window]:
    if duration <= 0:
        return []
    result = [Window(card_id, record["kind"], record["name"], _expiry(record, duration))
              for card_id, record in state["windows"].items()]
    return sorted((w for w in result if w.expires_at > now), key=lambda w: (w.expires_at, w.card_id))


def windows(project: Project) -> list[Window]:
    """The windows not yet expired, soonest to close first; none while ``fast_window_seconds`` is 0. A changed
    duration applies at once: the expiry is computed at each call."""
    return _open(_load(project), _duration(project), time.time())


def _opening_id(record: dict[str, Any]) -> str:
    """The record's opening identifier; a record of an earlier version has one derived from ``noticed_at``, stored
    before that time is first extended."""
    return str(record.get("opening_id") or f"legacy-{record.get('noticed_at') or record.get('presence_origin')}")


def open_openings(project: Project, now: Optional[float] = None) -> dict[str, str]:
    """The opening identifier of each open window, by card ID."""
    return {card_id: metadata[0] for card_id, metadata in open_windows_meta(project, now).items()}


def open_windows_meta(project: Project, now: Optional[float] = None) -> dict[str, tuple[str, str]]:
    state = _load(project)
    current = time.time() if now is None else now
    return {window.card_id: (_opening_id(state["windows"][window.card_id]), window.kind)
            for window in _open(state, _duration(project), current)}


def drop_window(project: Project, card_id: str, why: str, *, presence_at: Optional[float] = None) -> None:
    """Close the card's window, if it has one."""
    with _lock(project):
        state = _load(project)
        if card_id in state["windows"]:
            _close(project, state, [card_id], why, {card_id: presence_at})
            _save(project, state)


def backing_off(project: Project) -> bool:
    """A failed fast check's back-off is in force: no fast check runs until it passes."""
    until = _load(project)["backoff_until"]
    return until is not None and time.time() < until


def settings_interval(project: Project) -> int:
    """The interval of the settings read: ``fast_poll_seconds`` while a setting card's window is open and no back-off
    is in force, otherwise ``settings_poll_seconds`` (fast-poll T§5)."""
    state, now = _load(project), time.time()
    fast = any(w.kind == SETTINGS for w in _open(state, _duration(project), now))
    if fast and not (state["backoff_until"] is not None and now < state["backoff_until"]):
        return min(_interval(project), turbo.poll_interval(project, "settings_poll_seconds"))
    return turbo.poll_interval(project, "settings_poll_seconds")


def _close(project: Project, state: dict[str, Any], card_ids: Iterable[str], why: str,
           presence: Optional[dict[str, Optional[float]]] = None) -> None:
    for card_id in list(card_ids):
        record = state["windows"].pop(card_id, None)
        if record is not None:
            moved_out = why == "left" and record["kind"] in KANKAN_KINDS
            if why == "expired" or moved_out:
                suppressed = state["suppressed_presence"]
                latest = (presence or {}).get(card_id) if moved_out else None
                timestamp = max(record.get("presence_at") or 0, latest or 0, suppressed.get(card_id, 0))
                if timestamp:
                    suppressed[card_id] = timestamp
            project.log("fast_poll_close", card=card_id, name=record["name"], why=why)


def failed(project: Project, err: KankanError) -> None:
    """A fast check failed: no fast check runs for ``max(settings_poll_seconds, wait_poll_seconds)``. Logged once per
    episode; the windows' ``noticed_at`` times stay, so they still expire on time."""
    pause = max(int(project.settings.get("settings_poll_seconds")), int(project.settings.get("wait_poll_seconds")))
    with _lock(project):
        state = _load(project)
        state["backoff_until"] = time.time() + pause
        if not state["failing"]:
            project.log("fast_poll_failed", status=err.status.value, error=err.message)
        state["failing"] = True
        _save(project, state)


def _workflow_list_ids(project: Project) -> set[str]:
    keys: tuple[str, ...] = ("analysis", "impl", "review", "integration", "blocked")
    if project.cfg.normalization:
        keys += ("normalization",)
    return {project.cfg.lists[key] for key in keys if project.cfg.lists.get(key)}


def classify_card(project: Project, card: Card, *, journal: JournalView, judged_ids: set[str],
                  control_ids: set[str], control_names: set[str], archived_lists: Iterable[str]) -> Optional[tuple[str, str]]:
    from kankan import boardconfig, fastpoll_titles
    if card.closed or card.board_id != project.cfg.board_id or card.list_id in archived_lists:
        return None
    name = fastpoll_titles.effective_name(card, journal)
    is_control = card.id in control_ids or name in control_names
    if card.list_id == project.cfg.lists["kankan"]:
        if name in (boardconfig.ALERTS_TITLE, boardconfig.INSTRUCTIONS_TITLE):
            return None
        if is_control:
            return CONTROL, name
        if name.strip() in boardconfig.BY_TITLE or card.id in judged_ids:
            return SETTINGS, name
        if name == boardconfig.GLOBAL_TITLE:
            return GLOBAL_COMMANDS, name
        if name == boardconfig.LOGIN_TITLE:
            return LOGIN, name
    elif card.list_id in _workflow_list_ids(project) and not is_control:
        return WORKFLOW, fastpoll_titles.effective_title(project, card, journal)
    return None


def _watched(project: Project, cards: Iterable[Card], *,
             archived_lists: Iterable[str] = ()) -> dict[str, tuple[str, str]]:
    from kankan import boardsettings, controlcards, fastpoll_titles
    journal = fastpoll_titles.view(project)
    judged = {str(record["card_id"]) for record in boardsettings.load(project).settings.values()
              if isinstance(record, dict) and record.get("card_id")}
    control = controlcards.load(project.paths)["cards"]
    control_ids = set(control.values())
    control_names = {controlcards.title(branch) for branch in control}
    result = {}
    for card in cards:
        classification = classify_card(project, card, journal=journal, judged_ids=judged,
                                       control_ids=control_ids, control_names=control_names,
                                       archived_lists=archived_lists)
        if classification is not None:
            result[card.id] = classification
    return result


def _same_scope(previous: str, current: str) -> bool:
    return (previous == WORKFLOW) == (current == WORKFLOW)


def is_eligible_card(project: Project, card: Card, *, expected_kind: Optional[str] = None,
                     archived_lists: Iterable[str] = ()) -> bool:
    classification = _watched(project, [card], archived_lists=archived_lists).get(card.id)
    return classification is not None and (expected_kind is None or _same_scope(expected_kind, classification[0]))


def _connector(value: str) -> tuple[str, str, Optional[int], str]:
    try:
        parts = urlsplit(value)
        port = parts.port
        if (parts.scheme, port) in (("https", 443), ("http", 80)):
            port = None
        return parts.scheme.lower(), (parts.hostname or "").lower(), port, parts.path
    except ValueError:
        return "", "", None, ""


def match_kankan_plugin(plugins: Iterable[BoardPlugin]) -> tuple[Optional[str], list[str]]:
    enabled = [plugin for plugin in plugins if plugin.id]
    canonical = _connector(CANONICAL_CONNECTOR_URL)
    named = [plugin for plugin in enabled if plugin.name.strip().lower() == "kankan"]
    tiers = (
        [plugin for plugin in enabled if _connector(plugin.connector_url) == canonical],
        [plugin for plugin in named if _connector(plugin.connector_url)[3].endswith("/power-up/index.html")],
        named,
    )
    for matches in tiers:
        ids = sorted({plugin.id for plugin in matches})
        if ids:
            return (ids[0], []) if len(ids) == 1 else (None, ids)
    return None, []


@dataclass(frozen=True)
class PowerUpResolution:
    plugin_id: Optional[str] = None
    discovered_id: Optional[str] = None
    ambiguous_ids: tuple[str, ...] = ()
    unsupported: bool = False


def active_power_up_id(project: Project) -> Optional[str]:
    raw = str(project.settings.get("fast_poll_power_up_id"))
    if _duration(project) <= 0 or raw == "off":
        return None
    return raw or _load(project)["discovered_power_up_id"]


def plugin_data_wanted(project: Project) -> bool:
    return active_power_up_id(project) is not None


def ambiguous_power_up(project: Project) -> list[str]:
    if _duration(project) <= 0 or project.settings.get("fast_poll_power_up_id"):
        return []
    return list(_load(project)["ambiguous_power_up"])


def resolve_power_up(project: Project) -> PowerUpResolution:
    raw = str(project.settings.get("fast_poll_power_up_id"))
    if _duration(project) <= 0 or raw == "off":
        return PowerUpResolution()
    if raw:
        return PowerUpResolution(plugin_id=raw)
    path = _path(project)
    interval = turbo.poll_interval(project, "poll_seconds")
    now = time.time()
    state = _load(project)
    previous = state["discovered_power_up_id"]
    fallback = PowerUpResolution(previous, previous, tuple(state["ambiguous_power_up"]))
    if now < _plugins_retry_at.get(path, 0):
        return fallback
    try:
        read = project.board.board_plugins(max_age(interval))
    except KankanError as err:
        if err.status not in TRANSIENT:
            raise
        if path not in _plugins_retry_at:
            project.log("fast_poll_plugins_failed", error=err.message)
        _plugins_retry_at[path] = now + interval
        return fallback
    _plugins_retry_at.pop(path, None)
    if read.refused:
        return PowerUpResolution(unsupported=True)
    plugin_id, ambiguous = match_kankan_plugin(read.plugins)
    return PowerUpResolution(plugin_id, plugin_id, tuple(ambiguous))


def extract_presence_ms(card: Card, plugin_id: Optional[str]) -> Optional[float]:
    timestamps = []
    for entry in card.plugin_data:
        if (not plugin_id or entry.plugin_id != plugin_id or entry.scope not in ("", "card")
                or entry.access not in ("", "shared")):
            continue
        try:
            value = json.loads(entry.value)
        except (ValueError, TypeError):
            continue
        timestamp = _number(value.get(PRESENCE_KEY)) if isinstance(value, dict) else None
        if timestamp is not None and timestamp > 0:
            timestamps.append(timestamp)
    return max(timestamps, default=None)


def wait_interval(project: Project, card_id: str) -> int:
    wait = turbo.poll_interval(project, "wait_poll_seconds")
    if not backing_off(project) and any(window.card_id == card_id for window in windows(project)):
        return min(wait, _interval(project))
    return wait


def login_interval(project: Project) -> float:
    wait = turbo.poll_interval(project, "wait_poll_seconds")
    if not backing_off(project) and any(window.kind == LOGIN for window in windows(project)):
        return float(min(wait, _interval(project)))
    return float(wait)


def needs_dispatcher_cycle(project: Project) -> bool:
    from kankan import cards, instances
    from kankan.refstore import card_ref
    if backing_off(project):
        return False
    for window in windows(project):
        if window.kind in (LOGIN, GLOBAL_COMMANDS):
            return True
        if window.kind != WORKFLOW:
            continue
        try:
            value = project.refs.read(card_ref(window.card_id))
            record = cards.Record.from_blob(value.meta) if value is not None else None
            if record is None or not record.holder or instances.liveness(project, record.holder) != "alive":
                return True
        except KankanError:
            continue
    return False


def _parse(value: str) -> Optional[datetime]:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


def _counts(action: Action, watched: dict[str, tuple[str, str]], members: set[str]) -> Optional[str]:
    """The card ID of a member's activity on a watched card, or None. A comment with kankan's op-id marker is
    kankan's, as for forwarding (workflow T§20.3)."""
    card = action.data.get("card")
    card_id = card.get("id") if isinstance(card, dict) else None
    if not isinstance(card_id, str) or card_id not in watched or action.type not in ACTIVITY_TYPES:
        return None
    if action.member_id not in members:
        return None
    if action.type == "commentCard" and f"`{MARKER_PREFIX}" in str(action.data.get("text") or ""):
        return None
    return card_id


def _horizon(project: Project, duration: int) -> int:
    """The opening horizon (fast-poll T§4 step 6): an activity at least this old opens and extends nothing."""
    return (duration + int(project.settings.get("settings_poll_seconds"))
            + int(project.settings.get("wait_poll_seconds")))


def observe(project: Project, cards_or_snapshot: Iterable[Card] | Snapshot, *,
            response_date: Optional[datetime] = None) -> None:
    """Observe card presence and member actions, then reconcile the title indicators."""
    from kankan import fastpoll_titles
    snap = cards_or_snapshot if isinstance(cards_or_snapshot, Snapshot) else None
    duration = _duration(project)
    state = _load(project)
    previous = state["discovered_power_up_id"]
    backed_off = state["backoff_until"] is not None and time.time() < state["backoff_until"]
    # Iterable callers supply card data directly and do not initiate discovery.
    if snap is not None and not backed_off:
        resolution = resolve_power_up(project)
    else:
        resolution = PowerUpResolution(active_power_up_id(project), previous, tuple(state["ambiguous_power_up"]))
    if (snap is not None and not backed_off and not snap.has_card_plugin_data
            and resolution.discovered_id and resolution.discovered_id != previous):
        with _lock(project):
            state = _load(project)
            state["discovered_power_up_id"] = resolution.discovered_id
            _save(project, state)
        try:
            if project.board.card_plugin_data_available():
                snap = project.board.snapshot(LIVE)
        except KankanError as err:
            if err.status not in TRANSIENT:
                raise
            failed(project, err)
    now = time.time()
    if snap is not None:
        observed = list(snap.cards.values())
        archived = {entry.id for entry in snap.lists.values() if entry.closed}
        read_at = snap.sent_at if snap.sent_at is not None else now
        response_date = snap.response_date
    else:
        assert not isinstance(cards_or_snapshot, Snapshot)
        observed = list(cards_or_snapshot)
        archived = set()
        read_at = now
    watched = _watched(project, observed, archived_lists=archived)
    reference = response_date.timestamp() if response_date is not None else read_at
    timestamps = {card.id: extract_presence_ms(card, resolution.plugin_id) for card in observed}
    have_presence_data = resolution.plugin_id is not None and (snap is None or snap.has_card_plugin_data)
    cursor = _observe_presence(project, watched, timestamps, resolution, duration, now, read_at, reference,
                               have_presence_data=have_presence_data)
    if cursor is not None:
        _observe_activity(project, watched, cursor)
    fastpoll_titles.reconcile(project, observed, archived_lists=archived)


def _observe_presence(project: Project, watched: dict[str, tuple[str, str]], timestamps: dict[str, Optional[float]],
                      resolution: PowerUpResolution, duration: int, now: float, read_at: float,
                      reference: float, *, have_presence_data: bool) -> Optional[str]:
    with _lock(project):
        state = _load(project)
        before = json.dumps(state)
        records = state["windows"]
        if duration <= 0:
            _close(project, state, records, "off")
            state.update(discovered_power_up_id=None, ambiguous_power_up=[], suppressed_presence={})
            if json.dumps(state) != before:
                _save(project, state)
            return None
        if resolution.ambiguous_ids and list(resolution.ambiguous_ids) != state["ambiguous_power_up"]:
            project.log("fast_poll_power_up_ambiguous", ids=list(resolution.ambiguous_ids))
        if resolution.unsupported and not state["plugins_unsupported_logged"]:
            project.log("fast_poll_plugins_unsupported")
            state["plugins_unsupported_logged"] = True
        state["discovered_power_up_id"] = resolution.discovered_id
        state["ambiguous_power_up"] = list(resolution.ambiguous_ids)
        _close(project, state, [card for card, record in records.items()
                                if card not in watched or not _same_scope(record["kind"], watched[card][0])],
               "left", timestamps)
        _close(project, state, [card for card, record in records.items() if _expiry(record, duration) <= now], "expired")
        suppressed = state["suppressed_presence"]
        backoff = state["backoff_until"] is not None and now < state["backoff_until"]
        for card in suppressed.copy():
            stamp = timestamps.get(card)
            if card not in watched or (have_presence_data
                                       and (stamp is None or reference - stamp / 1000 >= duration)):
                suppressed.pop(card)
        if not backoff:
            for card, (kind, name) in watched.items():
                timestamp = timestamps.get(card)
                if timestamp is None or timestamp <= suppressed.get(card, 0):
                    continue
                age = reference - timestamp / 1000
                origin = read_at - max(0.0, age)
                if age < -MAX_FUTURE_SKEW_SECONDS or age >= duration or origin + duration <= now:
                    continue
                suppressed.pop(card, None)
                record = records.get(card)
                if record is None:
                    records[card] = {"kind": kind, "name": name, "noticed_at": None, "presence_at": timestamp,
                                     "presence_origin": origin, "opening_id": uuid.uuid4().hex}
                    project.log("fast_poll_open", card=card, name=name, kind=kind, trigger="presence")
                else:
                    record.update(kind=kind, name=name)
                    if record.get("presence_at") is None or timestamp > record["presence_at"]:
                        record.update(presence_at=timestamp,
                                      presence_origin=max(record.get("presence_origin") or origin, origin))
        interval = min(_interval(project), turbo.poll_interval(project, "wait_poll_seconds"),
                       turbo.poll_interval(project, "settings_poll_seconds"))
        due = state["read_at"] is None or now - state["read_at"] >= interval
        refused = state["unsupported"] is not None and now - state["unsupported"] < UNSUPPORTED_RETRY
        cursor = None
        if due and not backoff and not refused:
            state["read_at"] = now
            cursor = str(state["cursor"])
        if json.dumps(state) != before:
            _save(project, state)
        return cursor


def _observe_activity(project: Project, watched: dict[str, tuple[str, str]], cursor: str) -> None:
    try:
        read = project.board.board_activity(cursor or None, 1000 if cursor else 1)  # the first read only places the cursor
        read_at = time.time()
        actions = [a for a in read.actions if a.type in ACTIVITY_TYPES]
        relevant = [a for a in actions if (a.data.get("card") or {}).get("id") in watched]
        members = notify.input_members(project, max_age(turbo.poll_interval(project, "poll_seconds"))) if relevant else set()
    except KankanError as err:
        if err.status not in TRANSIENT:
            raise
        failed(project, err)
        return
    with _lock(project):
        state = _load(project)
        if read.refused:
            if state["unsupported"] is None:
                project.log("fast_poll_unsupported")
            state["unsupported"] = read_at
            _save(project, state)
            return
        state["unsupported"], state["failing"], state["backoff_until"] = None, False, None
        newest = max((a.date for a in actions), default="")
        if not state["cursor"]:
            # the first read only places the cursor: history never opens a window
            state["cursor"] = newest or (read.response_date.strftime("%Y-%m-%dT%H:%M:%S.000Z")
                                         if read.response_date is not None else "")
            _save(project, state)
            return
        duration = _duration(project)
        if duration <= 0:
            _save(project, state)
            return
        server_now = read.response_date
        horizon = _horizon(project, duration)
        for action in sorted(actions, key=lambda a: (a.date, a.id)):
            card_id = _counts(action, watched, members)
            when = _parse(action.date)
            if card_id is None or when is None:
                continue
            age = max(0.0, (server_now - when).total_seconds()) if server_now is not None else 0.0
            if age >= horizon:
                continue
            state["suppressed_presence"].pop(card_id, None)
            kind, name = watched[card_id]
            record = state["windows"].get(card_id)
            if record is None or _expiry(record, duration) <= read_at:
                state["windows"][card_id] = {"kind": kind, "name": name, "noticed_at": read_at,
                                             "opening_id": uuid.uuid4().hex}
                project.log("fast_poll_open", card=card_id, name=name, kind=kind)
            else:
                record["opening_id"] = _opening_id(record)
                record["noticed_at"] = max(record.get("noticed_at") or read_at, read_at)
                record.update(kind=kind, name=name)
        if newest > state["cursor"]:
            state["cursor"] = newest
        _save(project, state)


def step(project: Project, actor: Optional[Actor] = None) -> None:
    """Fast-poll T§5: while a window is open and no back-off is in force, one shared snapshot at
    ``fast_poll_seconds``, the activity read, then the settings read at the fast interval (a settings window) and,
    for the dispatcher (``actor``), the ticks of the control cards with a window. Title work that is due
    (fast-poll-indicator T§3) runs even with no open window or under back-off; with none due, an idle step makes no
    request."""
    from kankan import fastpoll_titles  # imports this module
    title_due = fastpoll_titles.due(project)  # independent of the windows and the back-off
    if not windows(project) or backing_off(project):
        if title_due:
            fastpoll_titles.reconcile(project)
        return
    _check_windows(project, actor)
    if fastpoll_titles.due(project):  # for example a window that expired during the settings read
        fastpoll_titles.reconcile(project)


def _check_windows(project: Project, actor: Optional[Actor]) -> None:
    from kankan import boardsettings, controlcards, globalcommands
    interval = _interval(project)
    try:
        snap = project.board.snapshot(max_age(interval))
    except KankanError as err:
        if err.status not in TRANSIENT:
            raise
        failed(project, err)
        return
    try:
        observe(project, snap)
    except KankanError as err:
        failed(project, err)
        return
    current = windows(project)
    if backing_off(project):
        return
    if any(w.kind == SETTINGS for w in current):
        error = boardsettings.poll(project, interval=interval, observe=False)
        if error is not None:
            if error.status in TRANSIENT:
                failed(project, error)
            return
    controls = frozenset(w.card_id for w in current if w.kind == CONTROL)
    if actor is not None and controls:
        try:
            controlcards.ticks(project, snap, actor, only=controls)
        except KankanError as err:
            if err.status not in TRANSIENT:
                raise
            failed(project, err)
    if actor is not None and any(window.kind == GLOBAL_COMMANDS for window in current):
        try:
            globalcommands.run(project, snap)
        except KankanError as err:
            if err.status not in TRANSIENT:
                raise
            failed(project, err)
