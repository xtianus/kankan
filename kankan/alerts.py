"""Alerts A1–A9: problems of kankan's agents that belong to no card, posted on the `Alerts` card of the `kankan` list
(agents functional §10, technical §10; A9 in assignment fallback functional): an alert names an instance (or the
dispatcher), and the interval is the ``alert_min_interval_minutes`` setting.

``post`` is called on failure paths (the launchers and the dispatcher, the supervisor, the agent commands' code
check, ``kankan up`` without a terminal) and never raises: an alert never changes what kankan does. It takes the alerts lock, a leaf
lock, and bounds its Trello requests with ``TrelloClient.deadline``, so a failure path is delayed by at most
``TIMEOUT`` seconds.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import socket
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple, TypeGuard

from kankan import __version__, clock
from kankan.boardreader import LIVE
from kankan.config import Paths, atomic_write_json, file_lock, open_nofollow
from kankan.errors import KankanError
from kankan.trello import Card, Comment, marker
from kankan import messages

if TYPE_CHECKING:
    from kankan.project import Project

KINDS = tuple(messages.ALERT_TITLES)
REPEAT_HOURS = 24  # the repeat window, also the age of the cached board members
KEEP = 30  # kankan's alert comments kept on the card
TIMEOUT = 15.0  # seconds a post may add to a failure path, lock wait included
LOCK_TIMEOUT = 5.0
TEXT_LIMIT = 4000  # characters of problem text: the comment stays far below Trello's 16 384
_MARKER = re.compile(r"`kankan:alert-([0-9a-f]{16})-(\d+)-(\d+)`\s*$")
_COUNTER = re.compile(r"\+(\d+) since (\d{4}-\d\d-\d\d \d\d:\d\d) UTC$")


class _Unposted(Exception):
    """A reason, without a Trello error, why the alert cannot be posted (``no_list``)."""


def _record_path(paths: Paths) -> Any:
    return paths.kankan_dir / "alerts.json"


def _lock(paths: Paths) -> Any:
    return file_lock(paths.kankan_dir / "alerts.lock", timeout=LOCK_TIMEOUT, what="alerts lock", nofollow=True)


def _load(paths: Paths) -> Dict[str, Any]:
    """The record (agents T§10), read without following a symbolic link; anything unreadable starts afresh."""
    try:
        fd = open_nofollow(_record_path(paths), os.O_RDONLY)
    except FileNotFoundError:
        fd = -1
    data: Any = {}
    if fd >= 0:
        with os.fdopen(fd) as handle:
            try:
                data = json.load(handle)
            except ValueError:
                data = {}
    if not isinstance(data, dict):
        data = {}
    record: Dict[str, Any] = data
    alerts = record.get("alerts")
    record["alerts"] = {k: v for k, v in alerts.items() if isinstance(v, dict)} if isinstance(alerts, dict) else {}
    record.pop("card", None)
    people = record.get("people")
    if not (isinstance(people, dict) and isinstance(people.get("members"), list)):
        record["people"] = None
    return record


def _save(paths: Paths, data: Dict[str, Any]) -> None:
    atomic_write_json(_record_path(paths), data)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(value: Any) -> Optional[datetime]:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def key(kind: str, instance: Optional[str], text: str, episode: str = "") -> str:
    """The same alert: same kind, instance and problem text (never the counter, host, version or mention); with an
    ``episode`` (claude-model-checks T§3), that episode's alert, whatever its text, and never another episode's."""
    if episode:
        return hashlib.sha1(f"{kind}\0episode\0{episode}".encode()).hexdigest()[:16]
    return hashlib.sha1(f"{kind}\0{instance or ''}\0{text}".encode()).hexdigest()[:16]


def post(project: Project, kind: str, text: str, *, instance: Optional[str] = None, episode: str = "") -> bool:
    """Post alert ``kind`` with the problem ``text`` for ``instance`` (an instance name, ``dispatcher`` or None);
    True when a comment was posted. ``episode`` names the episode an alert belongs to. Never raises."""
    try:
        return _post(project, kind, text, instance, episode)
    except Exception as err:  # noqa: BLE001 - an alert never changes the caller's outcome
        with contextlib.suppress(Exception):
            project.log("alert_unposted", kind=kind, instance=instance, reason="error", error=f"{type(err).__name__}: {err}")
        return False


def reset(project: Project) -> None:
    """Let the next occurrence of every alert post at once (``up``, ``start``, ``stop``), keeping the counters."""
    paths = project.paths
    try:
        with _lock(paths):
            data = _load(paths)
            for entry in data["alerts"].values():
                entry["at"] = None
            data["people"] = None
            _save(paths, data)
    except Exception as err:  # noqa: BLE001 - a reset never stops a start
        with contextlib.suppress(Exception):
            project.log("alert_reset_failed", error=f"{type(err).__name__}: {err}")


def _post(project: Project, kind: str, text: str, instance: Optional[str], episode: str = "") -> bool:
    if kind not in KINDS:
        raise ValueError(f"unknown alert kind {kind!r}")
    end = clock.monotonic() + TIMEOUT
    instance = None if kind == "up_failed" else instance
    text = project.trello.redact(text).strip()[:TEXT_LIMIT]
    ident = key(kind, instance, text, episode)
    stack = contextlib.ExitStack()
    try:
        stack.enter_context(_lock(project.paths))
    except KankanError as err:
        project.log("alert_unposted", kind=kind, instance=instance, reason="busy", error=err.message)
        return False
    with stack:
        return _locked(project, kind, text, instance, ident, end)


def _locked(project: Project, kind: str, text: str, instance: Optional[str], ident: str, end: float) -> bool:
    paths = project.paths
    data = _load(paths)
    now = clock.now()
    horizon = now - timedelta(hours=REPEAT_HOURS)
    for name, entry in list(data["alerts"].items()):
        at = _parse(entry.get("at"))
        if entry.get("at") and (at is None or at < horizon):
            del data["alerts"][name]
    entry = data["alerts"].setdefault(ident, {"at": None, "pending": 0})
    pending = entry.get("pending")
    entry["pending"] = pending if isinstance(pending, int) and not isinstance(pending, bool) and pending >= 0 else 0
    at = _parse(entry.get("at"))
    interval = project.settings.get("alert_min_interval_minutes") * 60
    if at is not None and interval and (now - at).total_seconds() < interval:
        entry["pending"] += 1
        _save(paths, data)
        project.log("alert_suppressed", kind=kind, instance=instance, pending=entry["pending"])
        return False
    entry["at"] = _iso(now)  # the limit applies to attempts: an unreachable Trello is not retried every few seconds
    _save(paths, data)
    try:
        with project.trello.deadline(end):
            card_id, repeat = _publish(project, data, kind, text, instance, ident, entry, now)
    except (KankanError, OSError, _Unposted) as err:
        entry["pending"] += 1  # not shown: the next posted comment counts it
        _save(paths, data)
        reason = "no_list" if isinstance(err, _Unposted) else (
            err.status.value if isinstance(err, KankanError) else "os_error")
        error = err.message if isinstance(err, KankanError) else str(err)
        project.log("alert_unposted", kind=kind, instance=instance, reason=reason, error=error)
        return False
    project.log("alert_posted", kind=kind, instance=instance, card=card_id, repeat=repeat)
    return True


def _people(project: Project, data: Dict[str, Any], now: datetime, refresh: bool) -> List[Tuple[str, str, str]]:
    """The board's members (id, username, type), cached in the record for ``REPEAT_HOURS``; read again (board-reads T§5.3) when
    ``refresh``, missing or old. A failed read uses the cached list, or none."""
    cached = data.get("people") or {}
    members = [(str(m[0]), str(m[1]), str(m[2])) for m in cached.get("members", [])
               if isinstance(m, list) and len(m) == 3]
    at = _parse(cached.get("at"))
    if not refresh and at is not None and now - at < timedelta(hours=REPEAT_HOURS):
        return members
    try:
        fresh = project.board.members(LIVE)
    except KankanError as err:
        project.log("mention_failed", error=err.message)
        return members
    data["people"] = {"at": _iso(now), "members": [list(m) for m in fresh]}
    return list(fresh)


def _find_card(project: Project, data: Dict[str, Any], me: str, now: datetime
               ) -> Tuple[str, List[str], bool, List[Comment]]:
    """The `Alerts` card: (card ID, its members other than kankan, created now, its comments oldest first)."""
    list_id = project.cfg.lists.get("kankan")
    if not list_id:
        raise _Unposted("no kankan list configured")

    def usable(card: Optional[Card]) -> TypeGuard[Card]:
        return card is not None and not card.closed and card.list_id == list_id and card.name == messages.ALERTS_TITLE

    read = project.board.settings_cards(list_id, LIVE)
    if not read.list_available:
        raise _Unposted("the kankan list is missing or archived")
    for candidate in read.cards:  # settings_cards orders by position; a card may disappear after the list read
        if not usable(candidate):
            continue
        card, comments = project.board.card_thread(candidate.id, LIVE)
        if usable(card):
            return card.id, [m for m in card.member_ids or [] if m != me], False, comments
    created = project.trello._write_once(
        lambda: project.trello.create_card(list_id, messages.ALERTS_TITLE, messages.ALERTS_DESC, pos="top"),
        lambda: next((c for c in project.board.settings_cards(list_id, LIVE).cards
                      if c.name == messages.ALERTS_TITLE and not c.closed), None))
    project.log("alerts_card_created", card=created.id)
    added: List[str] = []
    for member_id, username, kind in _people(project, data, now, refresh=False):
        if kind not in ("admin", "normal") or member_id == me:
            continue
        try:  # workflow T§20.1 (ensure_members): every one tried, one refusal does not stop the others
            project.trello.add_card_member(created.id, member_id)
            added.append(member_id)
        except KankanError as err:
            project.log("card_member_failed", card=created.id, member=username, error=err.message)
    project.log("card_members_added", card=created.id, members=len(added))
    return created.id, added, True, []


def _previous(comments: List[Comment], me: str, ident: str, now: datetime) -> Optional[Comment]:
    """kankan's newest alert comment for ``ident`` within the repeat window."""
    horizon = now - timedelta(hours=REPEAT_HOURS)
    for comment in sorted(comments, key=lambda c: c.date, reverse=True):
        match = _MARKER.search(comment.text) if comment.member_id == me else None
        if match is None or match.group(1) != ident:
            continue
        date = _parse(comment.date)
        if date is not None and date >= horizon:
            return comment
    return None


def _counter(previous: Comment) -> Tuple[int, str]:
    """The counter and the ``since`` time of a previous alert comment's first line, else 0 and its date."""
    first = previous.text.split("\n", 1)[0].rstrip()
    match = _COUNTER.search(first)
    if match:
        return int(match.group(1)), match.group(2)
    date = _parse(previous.date) or clock.now()
    return 0, date.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M")


def _mention(project: Project, data: Dict[str, Any], card_id: str, members: List[str], created: bool, me: str,
             now: datetime, first: bool) -> str:
    """The mention (workflow F§14.1): none on a card with members or one that had some; else the admins."""
    if members:
        return ""
    if not created:
        try:
            if any(m != me for m in project.board.member_history(card_id)):
                project.log("mention_silenced", card=card_id)
                return ""
        except KankanError as err:  # an error never silences: the admins are mentioned
            project.log("members_read_failed", card=card_id, error=err.message)
    people = _people(project, data, now, refresh=first)
    return " ".join(f"@{username}" for member_id, username, kind in people
                    if kind == "admin" and member_id != me and username)


def _publish(project: Project, data: Dict[str, Any], kind: str, text: str, instance: Optional[str], ident: str,
             entry: Dict[str, Any], now: datetime) -> Tuple[str, int]:
    from kankan import notify
    me = notify.kankan_member_id(project)
    card_id, members, created, comments = _find_card(project, data, me, now)
    _save(project.paths, data)
    previous = _previous(comments, me, ident, now)
    if previous is None:
        entry["pending"] = 0  # the comment it would add to is gone
        repeat, since = 0, ""
    else:
        count, since = _counter(previous)
        repeat = count + 1 + entry["pending"]
    mention = _mention(project, data, card_id, members, created, me, now, first=previous is None)
    title = messages.ALERT_TITLES[kind] + (messages.ALERT_INSTANCE.format(instance=instance) if instance else "")
    first_line = messages.ALERT_FIRST_LINE.format(title=title)
    if repeat:
        first_line += messages.ALERT_REPEAT.format(count=repeat, since=since)
    parts = [first_line, text, messages.ALERT_ACTIONS[kind].format(subject=subject(instance), instance=instance or ""),
             messages.ALERT_FOOTER.format(host=socket.gethostname(), version=__version__)]
    if mention:
        parts.append(mention)
    op_id = f"alert-{ident}-{repeat}-{int(now.timestamp())}"
    new = next((c for c in comments if c.member_id == me and c.text.rstrip().endswith(marker(op_id))), None) \
        or project.trello.add_comment(card_id, "\n\n".join(parts), op_id, member_id=me)
    entry["pending"] = 0
    _save(project.paths, data)
    alert_comments = [c for c in comments if c.member_id == me and _MARKER.search(c.text) and c.id != new.id]
    if previous is not None and previous.id != new.id:  # the previous comment is replaced
        try:
            project.trello.delete_comment(card_id, previous.id)
            alert_comments = [c for c in alert_comments if c.id != previous.id]
        except KankanError as err:
            project.log("alert_previous_kept", card=card_id, comment=previous.id, error=err.message)
    surplus = len(alert_comments) + 1 - KEEP  # keep the newest KEEP: the new comment is the newest
    for comment in sorted(alert_comments, key=lambda c: c.date)[:max(surplus, 0)]:
        try:
            project.trello.delete_comment(card_id, comment.id)
        except KankanError as err:
            project.log("alert_prune_failed", card=card_id, comment=comment.id, error=err.message)
    return card_id, repeat


def subject(instance: Optional[str]) -> str:
    """What an alert's action text names: the instance, the dispatcher, or the project's agents."""
    if instance == "dispatcher":
        return messages.ALERT_SUBJECT_DISPATCHER
    return messages.ALERT_SUBJECT_INSTANCE.format(instance=instance) if instance else messages.ALERT_SUBJECT_NONE


def problem_of(err: BaseException) -> str:
    """The problem text of an unexpected exception: its type and message, no traceback or addresses, so the same
    failure gives the same alert."""
    text = re.sub(r" at 0x[0-9a-f]+", "", str(err))
    return messages.ALERT_UNEXPECTED.format(kind=type(err).__name__, error=text)[:TEXT_LIMIT]
