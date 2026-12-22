"""Fast-poll windows on setting and control cards (fast-poll T§3–§5).

A board member's tick, untick or comment on a setting card or a control card of the ``kankan`` list opens a window
on that card. While it is open the card is checked every ``fast_poll_seconds``; it closes ``fast_window_seconds``
after kankan noticed the last activity (``noticed_at``, the local time of the read that found it), or once the card
leaves the list. An activity opens or extends a window only while it is younger than the opening horizon,
``fast_window_seconds + settings_poll_seconds + wait_poll_seconds``, so a first activity noticed at the usual pace
still opens a full window while one left over from a stopped kankan opens none. The state lives in ``<gcd>/kankan/fast-poll.json`` under
the short flock ``fast-poll.lock``, never held during a Trello request. The file is never required: a missing or
malformed one is empty state, and deleting it only closes the windows. This module writes nothing to the board; the
title indicator of the open windows is ``fastpoll_titles``'s, run after each observation (fast-poll-indicator T§3).
Each window has an ``opening_id``, kept while the window is extended and new at each opening (T§2)."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable, Optional

from kankan import notify
from kankan.boardreader import max_age
from kankan.config import atomic_write_json, file_lock, read_json
from kankan.errors import KankanError, Status
from kankan.trello import MARKER_PREFIX, Action, Card

if TYPE_CHECKING:
    from kankan.cards import Actor
    from kankan.project import Project

SETTINGS = "settings"
CONTROL = "control"
UNSUPPORTED_RETRY = 24 * 3600  # a refused activity read is tried again after a day (fast-poll T§2)
ACTIVITY_TYPES = ("commentCard", "updateCheckItemStateOnCard")
TRANSIENT = (Status.NETWORK_ERROR, Status.TRELLO_ERROR)

_malformed_logged: set[str] = set()


@dataclass(frozen=True)
class Window:
    """An open window: the card, its ``kind`` (``settings`` or ``control``), its title when last seen and the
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
            "unsupported": None}


def _number(value: Any) -> Optional[float]:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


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
        for card_id, record in windows.items():
            if (isinstance(record, dict) and record.get("kind") in (SETTINGS, CONTROL)
                    and _number(record.get("noticed_at")) is not None):  # earlier versions' ``activity_at`` is dropped
                window = {"kind": record["kind"], "name": str(record.get("name") or ""),
                          "noticed_at": float(record["noticed_at"])}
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
    return int(project.settings.get("fast_poll_seconds"))


def _open(state: dict[str, Any], duration: int, now: float) -> list[Window]:
    if duration <= 0:
        return []
    result = [Window(card_id, record["kind"], record["name"], record["noticed_at"] + duration)
              for card_id, record in state["windows"].items()]
    return sorted((w for w in result if w.expires_at > now), key=lambda w: (w.expires_at, w.card_id))


def windows(project: Project) -> list[Window]:
    """The windows not yet expired, soonest to close first; none while ``fast_window_seconds`` is 0. A changed
    duration applies at once: the expiry is computed at each call."""
    return _open(_load(project), _duration(project), time.time())


def _opening_id(record: dict[str, Any]) -> str:
    """The record's opening identifier; a record of an earlier version has one derived from ``noticed_at``, stored
    before that time is first extended."""
    return str(record.get("opening_id") or f"legacy-{record['noticed_at']}")


def open_openings(project: Project, now: Optional[float] = None) -> dict[str, str]:
    """The opening identifier of each open window, by card ID."""
    state = _load(project)
    current = time.time() if now is None else now
    return {w.card_id: _opening_id(state["windows"][w.card_id])
            for w in _open(state, _duration(project), current)}


def drop_window(project: Project, card_id: str, why: str) -> None:
    """Close the card's window, if it has one."""
    with _lock(project):
        state = _load(project)
        if card_id in state["windows"]:
            _close(project, state, [card_id], why)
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
        return min(_interval(project), int(project.settings.get("settings_poll_seconds")))
    return int(project.settings.get("settings_poll_seconds"))


def _close(project: Project, state: dict[str, Any], card_ids: Iterable[str], why: str) -> None:
    for card_id in list(card_ids):
        record = state["windows"].pop(card_id, None)
        if record is not None:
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


def _watched(project: Project, cards: Iterable[Card]) -> dict[str, tuple[str, str]]:
    """The cards of ``cards`` that can have a window: the setting cards (by their title, or by the card the
    judgement recorded for a key) and the control cards (``control-cards.json``), with their kind and title."""
    from kankan import boardconfig, boardsettings, controlcards, fastpoll_titles  # they import this module
    journal = fastpoll_titles.view(project)
    sent_at = project.board.last_card_sent_at
    judged = {record.get("card_id") for record in boardsettings.load(project).settings.values()
              if isinstance(record, dict)}
    control = set(controlcards.load(project.paths)["cards"].values())
    result: dict[str, tuple[str, str]] = {}
    for card in cards:
        name = fastpoll_titles.effective_name(card.id, card.name, journal, sent_at=sent_at.get(card.id))
        if card.id in control:
            result[card.id] = (CONTROL, name)
        elif name.strip() in boardconfig.BY_TITLE or card.id in judged:
            result[card.id] = (SETTINGS, name)
    return result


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


def observe(project: Project, kankan_cards: Iterable[Card]) -> None:
    """Fast-poll T§4: drop the windows whose card left the ``kankan`` list or that expired, then, at most once per
    ``fast_poll_seconds`` across processes, read the board's ticks, unticks and comments since the cursor and open or
    extend the windows of the setting and control cards a board member acted on younger than the opening horizon,
    setting their ``noticed_at`` to the time of this read. Never raises a Trello error: a failed read starts the
    back-off. Then, whatever the outcome and with no lock held, reconcile the title indicators
    (fast-poll-indicator T§3)."""
    from kankan import fastpoll_titles  # imports this module
    observed = list(kankan_cards)
    _observe(project, observed)
    fastpoll_titles.reconcile(project, observed)


def _observe(project: Project, kankan_cards: Iterable[Card]) -> None:
    cards = [card for card in kankan_cards if not card.closed]
    present = {card.id for card in cards}
    duration, now = _duration(project), time.time()
    with _lock(project):
        state = _load(project)
        if duration <= 0:
            if state["windows"]:
                _close(project, state, state["windows"], "off")
                _save(project, state)
            return
        before = len(state["windows"])
        expired = {w for w in state["windows"]} - {w.card_id for w in _open(state, duration, now)}
        _close(project, state, [c for c in state["windows"] if c not in present], "left")
        _close(project, state, expired, "expired")
        due = state["read_at"] is None or now - state["read_at"] >= _interval(project)
        backoff = state["backoff_until"] is not None and now < state["backoff_until"]
        refused = state["unsupported"] is not None and now - state["unsupported"] < UNSUPPORTED_RETRY
        if not due or backoff or refused:
            if len(state["windows"]) != before:
                _save(project, state)
            return
        state["read_at"] = now  # the reservation: one read per interval for every process of the project
        _save(project, state)
        cursor = state["cursor"]
    watched = _watched(project, cards)
    try:
        read = project.board.board_activity(cursor or None, 1000 if cursor else 1)  # the first read only places the cursor
        read_at = time.time()
        actions = [a for a in read.actions if a.type in ACTIVITY_TYPES]
        relevant = [a for a in actions if (a.data.get("card") or {}).get("id") in watched]
        members = notify.input_members(project, max_age(project.settings.get("poll_seconds"))) if relevant else set()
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
            kind, name = watched[card_id]
            record = state["windows"].get(card_id)
            if record is None:
                state["windows"][card_id] = {"kind": kind, "name": name, "noticed_at": read_at,
                                             "opening_id": uuid.uuid4().hex}
                project.log("fast_poll_open", card=card_id, name=name, kind=kind)
            else:
                # an expired record not yet closed starts a new opening; otherwise keep the id, set before
                # ``noticed_at`` moves
                expired_now = record["noticed_at"] + duration <= read_at
                record["opening_id"] = uuid.uuid4().hex if expired_now else _opening_id(record)
                record["noticed_at"] = max(record["noticed_at"], read_at)
                record["name"] = name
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
    from kankan import boardsettings, controlcards  # both import this module
    interval = _interval(project)
    try:
        snap = project.board.snapshot(max_age(interval))
    except KankanError as err:
        if err.status not in TRANSIENT:
            raise
        failed(project, err)
        return
    kankan_list = project.cfg.lists["kankan"]
    observe(project, [c for c in snap.cards.values() if c.list_id == kankan_list and not c.closed])
    current = windows(project)
    if backing_off(project):
        return
    if any(w.kind == SETTINGS for w in current):
        error = boardsettings.poll(project, interval=interval)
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
