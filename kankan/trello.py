"""Trello REST client: retries, read-after-write, error classification, rate limiting.

This is the only module that talks to Trello (see ``aispecs/kanban_requirements.md``).
Credentials travel in the ``Authorization`` header, never in URLs, so they cannot
leak into error messages or logs. The header is never re-sent by urllib on a redirect
(``add_unredirected_header``), and no request follows redirects automatically: JSON calls
fail on a 3xx, downloads follow it themselves (``_redirect_auth``).
"""

from __future__ import annotations

import contextlib
import functools
import http.client
import inspect
import json
import re
import secrets
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from collections import deque
from dataclasses import dataclass, field
from typing import Any, BinaryIO, Callable, Collection, Dict, Iterator, List, Optional, Tuple, TypeVar, Union, cast

from kankan import clock, messages
from kankan.errors import KankanError, Status

MARKER_PREFIX = "kankan:"
BOARD_TOO_MANY_LISTS = "BOARD_TOO_MANY_LISTS"


def _too_many_lists(status: int, payload: Any) -> bool:
    return status == 403 and BOARD_TOO_MANY_LISTS in str(payload)


def marker(op_id: str) -> str:
    return f"`{MARKER_PREFIX}{op_id}`"


def comment_text(text: str, op_id: str) -> str:
    """The exact text ``add_comment`` sends: ``text``, a blank line and the op-id marker."""
    return f"{text}\n\n{marker(op_id)}"


@dataclass
class CheckItem:
    id: str
    name: str
    state: str
    pos: float


@dataclass
class Checklist:
    id: str
    card_id: str
    name: str
    pos: float
    items: list[CheckItem] = field(default_factory=list)


@dataclass(frozen=True)
class Response:
    status: int
    payload: Any
    response_date: Optional[datetime] = None

    def __iter__(self) -> Iterator[Any]:
        yield self.status
        yield self.payload


def _date(value: Any) -> Optional[datetime]:
    try:
        result = parsedate_to_datetime(value)
        return result.astimezone(timezone.utc) if result.tzinfo is not None else None
    except (TypeError, ValueError, OverflowError, AttributeError):
        return None


@dataclass(frozen=True)
class PluginData:
    """One Power-Up's ``pluginData`` entry of a card (trello-power-up T§3.1): ``value`` is the Power-Up's JSON text."""
    plugin_id: str
    value: str
    scope: str = "card"
    access: str = "shared"


@dataclass(frozen=True)
class BoardPlugin:
    """A Power-Up enabled on the board (trello-power-up T§3.3)."""
    id: str
    name: str
    connector_url: str


@dataclass(frozen=True)
class PluginsRead:
    """The board's enabled Power-Ups; ``refused`` when Trello does not give them (``plugins`` is then empty)."""
    plugins: List[BoardPlugin]
    refused: bool = False


@dataclass
class Card:
    id: str
    short: str
    board_id: str
    name: str
    desc: str
    url: str
    list_id: str
    pos: float
    label_ids: List[str]
    attachments: List[str]
    closed: bool
    last_activity: str
    checklists: list[Checklist] = field(default_factory=list)
    attachment_items: List["Attachment"] = field(default_factory=list)  # filled only by ``card()``
    member_ids: Optional[List[str]] = None  # ``idMembers``; None when the read did not ask for it
    # local time just before the request that read this row was sent; None for the answer of a write
    sent_at: Optional[float] = field(default=None, compare=False)
    # the Power-Ups' data of the card: filled only by a board read with ``card_pluginData=true``
    plugin_data: List[PluginData] = field(default_factory=list)


@dataclass
class TList:
    id: str
    name: str
    closed: bool
    pos: float


@dataclass
class Label:
    id: str
    name: str
    color: Optional[str]


@dataclass
class Snapshot:
    board_id: str
    desc: str
    lists: Dict[str, TList] = field(default_factory=dict)
    cards: Dict[str, Card] = field(default_factory=dict)
    labels: Dict[str, Label] = field(default_factory=dict)
    response_date: Optional[datetime] = None
    plugin_data: List[Dict[str, Any]] = field(default_factory=list)  # the board's own entries, not the cards'
    sent_at: Optional[float] = field(default=None, compare=False)  # local send time of the board read
    has_card_plugin_data: bool = False  # the board read asked for ``card_pluginData`` and was given it


@dataclass(frozen=True)
class SettingsRead:
    cards: list[Card]
    response_date: Optional[datetime]
    list_available: bool


@dataclass
class Comment:
    id: str
    member_id: str
    username: str
    date: str
    text: str
    card_id: Optional[str] = None


@dataclass(frozen=True)
class Action:
    """A card's action as ``check_item_actions`` and ``list_move_actions`` return it: ``member_id`` is whoever did it
    (a person, or kankan's own account) and ``data`` is Trello's action data, unchanged (workflow technical §2)."""
    id: str
    type: str
    date: str
    member_id: str
    data: dict[str, Any]


@dataclass(frozen=True)
class ActivityRead:
    """The board's check-item state changes and comments after a date (fast-poll T§2), newest first, with Trello's
    ``Date`` header. ``refused`` is set when Trello answered 400 or 404: ``actions`` is then empty."""
    actions: list[Action]
    response_date: Optional[datetime]
    refused: bool = False


@dataclass(frozen=True)
class RateLimitEvent:
    """An HTTP 429 response returned by Trello on the API origin (turbo-mode T§4.1)."""
    method: str
    path: str
    retry_after: Optional[float]


@dataclass(frozen=True)
class Read:
    """A raw read for the board reader: the undecoded payload (None when the object is gone), the local time taken
    just before the request was first sent, and Trello's ``Date`` header (operations technical §6)."""
    payload: Any
    sent_at: float
    response_date: Optional[datetime] = None
    refused: bool = False  # the board refused the combined read asked for: the payload is the plain read's (board-reads T§7)
    plugin_data_refused: bool = False  # the board refused ``pluginData=true`` (turbo-mode T§5.2)
    card_plugin_data_refused: bool = False  # the board refused ``card_pluginData=true`` (trello-power-up T§3.2)
    card_plugin_data: bool = False  # the payload answers a request with ``card_pluginData=true``
    card_plugin_data_refusal_status: Optional[int] = None  # HTTP status of a confirmed refusal


@dataclass(frozen=True)
class WriteEffect:
    """What a write changed, reported to ``TrelloClient.on_write`` (operations technical §6): ``card`` (one card's
    fields, labels, attachments or checklists), ``comment`` (a new comment of ``card_id``), ``comment_edit`` (a comment of
    ``card_id`` edited or deleted), ``card_set`` (a card created, deleted, archived or restored), ``board`` (lists,
    board description, labels, or a checklist write whose card is not known)."""
    kind: str
    card_id: Optional[str] = None
    list_id: Optional[str] = None


@dataclass
class Attachment:
    id: str
    name: str
    file_name: str
    url: str
    bytes: Optional[int]
    mime_type: Optional[str]
    member_id: str
    is_upload: bool
    pos: float
    date: str = ""


def upload_matches(item: Attachment, file_name: str, size: int, started: datetime, member_id: str) -> bool:
    """Whether ``item`` is ``member_id``'s upload of ``file_name`` with ``size`` bytes, made at or after ``started`` (to
    the millisecond): the provenance an upload of unknown outcome is recognized by (workflow technical §7.4)."""
    date = _iso_date(item.date)
    started = started.astimezone(timezone.utc).replace(microsecond=started.microsecond // 1000 * 1000)
    return (date is not None and date >= started and item.is_upload and item.member_id == member_id
            and item.file_name == file_name and item.bytes == size)


ATTACHMENT_FIELDS = "id,name,fileName,url,bytes,mimeType,idMember,isUpload,pos,date"
CARD_ATTACHMENT_FIELDS = ATTACHMENT_FIELDS  # with ``pos``: attachments come in the card's order
COMMENT_MAX = 16384  # Trello's limit on a comment's text


class DownloadTooLarge(Exception):
    """The content is larger than the download's ``max_bytes``."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Turn every 3xx into an ``HTTPError``: redirects are never followed automatically."""

    def redirect_request(self, req: urllib.request.Request, fp: Any, code: int, msg: str, headers: Any,
                         newurl: str) -> None:
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)
_REDIRECT_CODES = (301, 302, 303, 307, 308)
_MAX_REDIRECTS = 3


def _origin(url: str) -> Optional[Tuple[str, str, Optional[int]]]:
    """(scheme, host, effective port) of ``url``, or None when it cannot be parsed."""
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    if port is None:
        port = {"https": 443, "http": 80}.get(scheme)
    return scheme, (parts.hostname or "").lower(), port


def _redirect_auth(base_url: str, new_url: str) -> Optional[bool]:
    """Whether a download request to ``new_url`` carries the credential of ``base_url``.

    True for the origin of ``base_url`` (scheme, host, effective port), False for another
    http(s) origin, None (refuse) for any other scheme or for a downgrade from https to http.
    """
    base, new = _origin(base_url), _origin(new_url)
    if base is None or new is None or new[0] not in ("http", "https") or not new[1]:
        return None
    if new == base:
        return True
    if base[0] == "https" and new[0] != "https":
        return None
    return False


class _Transient(Exception):
    def __init__(self, reason: str, retry_after: Optional[float] = None, *, rate_limited: bool = False,
                 deadline_reached: bool = False) -> None:
        super().__init__(reason)
        self.reason: str = reason
        self.retry_after: Optional[float] = retry_after
        self.rate_limited = rate_limited
        self.deadline_reached = deadline_reached


class RequestCancelled(Exception):
    """A purge worker was cancelled before it could send another request."""

    def __init__(self, *, admitted: bool) -> None:
        super().__init__("purge worker cancelled")
        self.admitted = admitted


class PurgeRequests:
    """Shared cooldown and worker cancellation for one caller-owned purge."""

    def __init__(self) -> None:
        self._owner = threading.get_ident()
        self._cancelled = threading.Event()
        self._cooldown = 0.0
        self._consecutive = 0
        self._generation = 0

    def cancel_workers(self) -> None:
        with _BUCKET.lock:
            self._cancelled.set()

    def check_cancelled(self, *, admitted: bool) -> None:
        if self._cancelled.is_set() and threading.get_ident() != self._owner:
            raise RequestCancelled(admitted=admitted)

    def wait(self, delay: float, *, admitted: bool) -> None:
        if threading.get_ident() == self._owner:
            clock.sleep(delay)
        elif self._cancelled.wait(delay):
            raise RequestCancelled(admitted=admitted)

    def rate_limited(self, hint: float | None) -> None:
        with _BUCKET.lock:
            delay = min(0.5 * 2 ** min(self._consecutive, 3), 4.0) if hint is None else hint
            self._consecutive += 1
            self._generation += 1
            self._cooldown = max(self._cooldown, clock.monotonic() + delay)

    def succeeded(self, generation: int) -> None:
        with _BUCKET.lock:
            if generation == self._generation:
                self._consecutive = 0


@dataclass
class _PurgeAttempt:
    scope: PurgeRequests
    deadline: float | None
    budget: float
    admitted: bool = False
    generation: int = 0

    def admit(self, now: float) -> None:
        self.generation = self.scope._generation
        if not self.admitted:
            end = now + self.budget
            self.deadline = end if self.deadline is None else min(self.deadline, end)
            self.admitted = True


class _RateBucket:
    """Per-process sliding window: at most ``limit`` requests per ``window`` seconds."""

    def __init__(self, limit: int = 90, window: float = 10.0) -> None:
        self.limit: int = limit
        self.window: float = window
        self.times: deque[float] = deque()
        self.lock: threading.Lock = threading.Lock()

    def take(self, deadline: Optional[float] = None, *, purge: _PurgeAttempt | None = None) -> None:
        """Wait for a slot; with ``deadline`` (monotonic), give up as a transient failure instead of waiting past it."""
        while True:
            with self.lock:
                now = clock.monotonic()
                while self.times and now - self.times[0] >= self.window:
                    self.times.popleft()
                wait = 0.0 if len(self.times) < self.limit else self.window - (now - self.times[0])
                if purge is not None:
                    purge.scope.check_cancelled(admitted=purge.admitted)
                    wait = max(wait, purge.scope._cooldown - now)
                    if deadline is not None and now + wait >= deadline:
                        raise _Transient("deadline reached waiting for purge request admission", deadline_reached=True)
                if wait <= 0:
                    self.times.append(now)
                    if purge is not None:
                        purge.admit(now)
                    return
            if deadline is not None and now + wait >= deadline:
                raise _Transient("deadline reached waiting for the request rate limit")
            if purge is None:
                clock.sleep(max(wait, 0.01))
            else:
                # Bound each wait so even a very large Retry-After fits the platform timer.
                purge.scope.wait(min(wait, 60.0), admitted=purge.admitted)


_BUCKET = _RateBucket()


def _retry_after(value: str | None, *, allow_date: bool) -> float | None:
    if not value:
        return None
    if not allow_date:
        return float(value) if value.isdigit() else None
    value = value.strip()
    if value.isascii() and value.isdecimal():
        return float(value)
    date = _date(value)
    return None if date is None else max(0.0, (date - clock.now()).total_seconds())


def _card(data: dict[str, Any]) -> Card:
    raw_attachments = sorted(data.get("attachments", []), key=lambda a: a.get("pos") or 0)
    items = [_attachment(a) for a in raw_attachments] if all("id" in a for a in raw_attachments) else []
    return Card(id=data["id"], short=data.get("shortLink", ""), board_id=data.get("idBoard", ""),
                name=data.get("name", ""), desc=data.get("desc", ""), url=data.get("url", ""),
                list_id=data.get("idList", ""), pos=data.get("pos", 0), label_ids=list(data.get("idLabels", [])),
                attachments=[a.get("url", "") for a in raw_attachments],
                closed=bool(data.get("closed", False)), last_activity=data.get("dateLastActivity", ""),
                checklists=[_checklist(c, data["id"]) for c in data.get("checklists", [])], attachment_items=items,
                member_ids=list(data["idMembers"]) if isinstance(data.get("idMembers"), list) else None,
                plugin_data=_card_plugin_data(data.get("pluginData")))


def _card_plugin_data(raw: Any) -> List[PluginData]:
    """The well-formed entries of a card's ``pluginData``; anything else is left out."""
    if not isinstance(raw, list):
        return []
    entries = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        plugin_id, value = entry.get("idPlugin"), entry.get("value")
        if not isinstance(plugin_id, str) or not plugin_id or not isinstance(value, str):
            continue
        scope, access = entry.get("scope"), entry.get("access")
        entries.append(PluginData(plugin_id, value, scope if isinstance(scope, str) else "",
                                  access if isinstance(access, str) else ""))
    return entries


def decode_card(payload: Any, sent_at: Optional[float] = None) -> Optional[Card]:
    """A single-card read (C1) or a board-nested card, as ``TrelloClient.card`` returns it; None when gone.
    ``sent_at`` is the send time of the read the payload came from."""
    if payload is None:
        return None
    card = _card(payload)
    card.sent_at = sent_at
    return card


def decode_snapshot(data: Any, response_date: Optional[datetime], board_id: Optional[str],
                    sent_at: Optional[float] = None, card_plugin_data: bool = False) -> "Snapshot":
    """A nested board read, as ``TrelloClient.snapshot`` returns it; ``sent_at`` is the send time of that read and
    ``card_plugin_data`` whether it was given the cards' ``pluginData``."""
    snap = Snapshot(board_id=data.get("id", board_id), desc=data.get("desc", ""), response_date=response_date,
                    sent_at=sent_at, has_card_plugin_data=card_plugin_data)
    snap.lists = {l["id"]: _tlist(l) for l in data.get("lists", [])}
    snap.cards = {c["id"]: _card(c) for c in data.get("cards", [])}
    for card in snap.cards.values():
        card.sent_at = sent_at
    for raw in data.get("checklists", []):
        checklist = _checklist(raw)
        if checklist.card_id in snap.cards:
            card = snap.cards[checklist.card_id]
            if not any(existing.id == checklist.id for existing in card.checklists):
                card.checklists.append(checklist)
    snap.labels = {l["id"]: _label(l) for l in data.get("labels", [])}
    raw_pd = data.get("pluginData")
    snap.plugin_data = [entry for entry in raw_pd if isinstance(entry, dict)] if isinstance(raw_pd, list) else []
    return snap


def decode_comment(data: dict[str, Any]) -> "Comment":
    return _comment(data)


def comment_order(comment: Any) -> Tuple[str, str]:
    """Comments are ordered by their action date (milliseconds), never by ID: Trello's IDs of one second are not in
    creation order (operations technical §6). The ID only breaks a tie of equal dates."""
    return (comment.date, comment.id) if isinstance(comment, Comment) else (comment.get("date", ""), comment["id"])


def _shifted(date: str, milliseconds: int) -> str:
    """``date`` moved by ``milliseconds``, in Trello's format."""
    parsed = _iso_date(date)
    if parsed is None:
        raise KankanError(Status.TRELLO_ERROR, f"Trello actions: a malformed date {date!r}")
    moved = parsed + timedelta(milliseconds=milliseconds)
    return moved.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moved.microsecond // 1000:03d}Z"


def just_after(date: str) -> str:
    """The date one millisecond after ``date``, in Trello's format: an exclusive ``before`` that still includes the
    actions of ``date`` itself (board-reads T§4)."""
    return _shifted(date, 1)


def just_before(date: str) -> str:
    """The date one millisecond before ``date``, in Trello's format: an exclusive ``since`` that still includes the
    actions of ``date`` itself."""
    return _shifted(date, -1)


def _comment_actions_valid(actions: Any) -> bool:
    """A nested ``actions`` list whose entries each have an ``id``, a ``date`` and ``data`` (board-reads T§2.2)."""
    return isinstance(actions, list) and all(
        isinstance(a, dict) and isinstance(a.get("id"), str) and isinstance(a.get("date"), str)
        and isinstance(a.get("data"), dict) for a in actions)


def _memberships_valid(memberships: Any) -> bool:
    """A nested ``memberships`` list in B6's shape (board-reads T§5.1)."""
    return isinstance(memberships, list) and all(
        isinstance(m, dict) and isinstance(m.get("idMember"), str) and isinstance(m.get("memberType"), str)
        and isinstance(m.get("member"), dict) and isinstance(m["member"].get("username"), str) for m in memberships)


def _valid_closed_row(row: Any) -> bool:
    return (isinstance(row, dict) and isinstance(row.get("id"), str) and bool(row["id"])
            and isinstance(row.get("idList"), str) and bool(row["idList"]) and isinstance(row.get("idLabels"), list)
            and all(isinstance(label, str) for label in row["idLabels"]))


def _checkitem(data: dict[str, Any]) -> CheckItem:
    return CheckItem(data["id"], data.get("name", ""), data.get("state", "incomplete"), data.get("pos", 0))


def _checklist(data: dict[str, Any], card_id: str = "") -> Checklist:
    return Checklist(data["id"], data.get("idCard", card_id), data.get("name", ""), data.get("pos", 0),
                     sorted((_checkitem(item) for item in data.get("checkItems", [])), key=lambda item: item.pos))


def _open_lists(lists: Dict[str, TList]) -> List[TList]:
    return sorted((l for l in lists.values() if not l.closed), key=lambda l: l.pos)


def pos_after(lists: Dict[str, TList], list_id: str) -> Union[str, float]:
    """The ``pos`` right after ``list_id``: halfway to the next open list; ``bottom`` when it is the last open list or
    not open in ``lists``."""
    ordered = _open_lists(lists)
    index = next((i for i, l in enumerate(ordered) if l.id == list_id), None)
    if index is None or index == len(ordered) - 1:
        return "bottom"
    return (ordered[index].pos + ordered[index + 1].pos) / 2


def _tlist(data: dict[str, Any]) -> TList:
    return TList(id=data["id"], name=data.get("name", ""), closed=bool(data.get("closed", False)), pos=data.get("pos", 0))


def _label(data: dict[str, Any]) -> Label:
    return Label(id=data["id"], name=data.get("name", ""), color=data.get("color"))


def _attachment(data: dict[str, Any]) -> Attachment:
    size = data.get("bytes")
    return Attachment(id=data["id"], name=data.get("name") or "", file_name=data.get("fileName") or "",
                      url=data.get("url") or "", bytes=size if isinstance(size, int) and not isinstance(size, bool) else None,
                      mime_type=data.get("mimeType") or None, member_id=data.get("idMember") or "",
                      is_upload=bool(data.get("isUpload", False)), pos=data.get("pos") or 0,
                      date=data.get("date") or "")


def _multipart(file_name: str, content: bytes, mime_type: str) -> Tuple[bytes, str]:
    """A multipart/form-data body with one ``file`` field, and its Content-Type."""
    boundary = "kankan-" + secrets.token_hex(16)
    quoted = file_name.replace("\\", "\\\\").replace('"', '\\"').replace("\r", " ").replace("\n", " ")
    head = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{quoted}\"\r\n"
            f"Content-Type: {mime_type}\r\n\r\n").encode()
    return head + content + f"\r\n--{boundary}--\r\n".encode(), f"multipart/form-data; boundary={boundary}"


_CARD_PARAMS = {"attachments": "true", "attachment_fields": CARD_ATTACHMENT_FIELDS, "checklists": "all",
                "fields": "name,desc,idBoard,idList,pos,idLabels,url,shortLink,closed,dateLastActivity,idMembers"}
NESTED_COMMENTS_MAX = 1000  # Trello's largest ``actions_limit``: a full nested page may hide older comments
# C1 with the card's comments nested (board-reads T§2.1; newest first, M2's fields, ``actions_limit`` at most 1000)
CARD_WITH_COMMENTS_PARAMS = dict(_CARD_PARAMS, actions="commentCard", actions_limit=str(NESTED_COMMENTS_MAX),
                                 action_fields="idMemberCreator,data,date,type", action_memberCreator_fields="username")
_BOARD_PARAMS = {"fields": "name,desc", "lists": "all", "list_fields": "name,closed,pos", "cards": "open",
                 "card_fields": "name,desc,idBoard,idList,pos,idLabels,url,shortLink,closed,dateLastActivity",
                 "card_attachments": "true", "card_attachment_fields": ATTACHMENT_FIELDS, "labels": "all",
                 "labels_limit": "1000", "label_fields": "name,color", "checklists": "all"}
# B3 with the board's memberships in B6's shape and each open card's members (board-reads T§5.1)
BOARD_WITH_MEMBERS_PARAMS = dict(_BOARD_PARAMS, card_fields=_BOARD_PARAMS["card_fields"] + ",idMembers",
                                 memberships="all", memberships_member="true", memberships_member_fields="username")
COMMENT_PAGE = 1000  # M2's largest page
_COMMENT_PARAMS = {"filter": "commentCard", "fields": "idMemberCreator,data,date,type", "memberCreator_fields": "username"}


def _comment(data: dict[str, Any]) -> Comment:
    member = data.get("memberCreator") or {}
    inner = data.get("data") or {}
    return Comment(id=data["id"], member_id=data.get("idMemberCreator", ""), username=member.get("username", ""),
                   date=data.get("date", ""), text=inner.get("text", ""), card_id=(inner.get("card") or {}).get("id"))


def _action(data: Any) -> Action:
    if not isinstance(data, dict) or not isinstance(data.get("id"), str) or not data["id"]:
        raise KankanError(Status.TRELLO_ERROR, "Trello card actions: a malformed answer")
    member = data.get("memberCreator") or {}
    inner = data.get("data")
    return Action(id=data["id"], type=str(data.get("type") or ""), date=str(data.get("date") or ""),
                  member_id=str(data.get("idMemberCreator") or member.get("id") or ""),
                  data=inner if isinstance(inner, dict) else {})


def _iso_date(value: Any) -> Optional[datetime]:
    """An ISO 8601 date as Trello writes it (``2026-12-07T10:00:00.123Z``) in UTC; None when it is not one."""
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.astimezone(timezone.utc) if parsed.tzinfo is not None else None


# The data key of a ``TRELLO_ERROR`` raised for a truncated or unreadable answer of a successful status: the request
# may have been applied (card creation T§3).
MALFORMED_RESPONSE = "malformed_response"

_WriteMethod = TypeVar("_WriteMethod", bound=Callable[..., object])
_WriteResult = TypeVar("_WriteResult")


def _reports(kind: str, card: Optional[str] = None, list_: Optional[str] = None) -> Callable[[_WriteMethod], _WriteMethod]:
    """Report a write method's effect to ``on_write`` after it returns or raises (a raised write may have happened:
    a timeout leaves its outcome uncertain, and an extra mark only costs one more read). ``card``/``list_`` name the
    arguments holding the IDs; kind ``card_or_board`` is ``card`` when the card is known, else ``board``."""
    def wrap(method: _WriteMethod) -> _WriteMethod:
        signature = inspect.signature(method)

        @functools.wraps(method)
        def reporting(self: TrelloClient, *args: Any, **kwargs: Any) -> object:
            try:
                return method(self, *args, **kwargs)
            finally:
                if self.on_write is not None:
                    given = signature.bind(self, *args, **kwargs).arguments
                    card_id = given.get(card) if card else None
                    effect_kind = ("card" if card_id else "board") if kind == "card_or_board" else kind
                    self.on_write(WriteEffect(effect_kind, card_id, given.get(list_) if list_ else None))
        # The wrapper forwards the original arguments unchanged and returns the original result.
        return cast(_WriteMethod, reporting)
    return wrap


class TrelloClient:
    def __init__(self, key: str, token: str, base_url: str = "https://api.trello.com", timeout: float = 5.0,
                 max_retries: int = 4, budget: float = 15.0) -> None:
        self._auth: str = f'OAuth oauth_consumer_key="{key}", oauth_token="{token}"'
        self._secrets: Tuple[str, ...] = tuple(s for s in (key, token) if s)
        self.base_url: str = base_url.rstrip("/")
        self.timeout: float = timeout
        self.max_retries: int = max_retries
        self.budget: float = budget
        self.on_write: Optional[Callable[[WriteEffect], None]] = None  # installed by the board reader
        self.on_rate_limit: Optional[Callable[[RateLimitEvent], None]] = None  # installed by Project.open()
        self._deadline: Optional[float] = None  # monotonic time no request may pass (``deadline``)
        self._purge: PurgeRequests | None = None

    def _report_rate_limit(self, method: str, path: str, retry_after: Optional[float]) -> None:
        """Notify ``on_rate_limit`` with a sanitized method and path; hook errors never disturb retries."""
        hook = self.on_rate_limit
        if hook is None:
            return
        clean_path = self.redact(urllib.parse.unquote(path.split("?", 1)[0]))
        try:
            hook(RateLimitEvent(method, clean_path, retry_after))
        except Exception:
            pass

    @contextlib.contextmanager
    def purge_requests(self) -> Iterator[PurgeRequests]:
        """Enable a shared 429 cooldown while the caller owns this client."""
        if self._purge is not None:
            raise RuntimeError("client already has a purge request scope")
        scope = self._purge = PurgeRequests()
        try:
            yield scope
        finally:
            self._purge = None

    def redact(self, text: str) -> str:
        """``text`` without the API key and the token (a hostile or faulty server can echo them in an error body)."""
        for secret in self._secrets:
            text = text.replace(secret, "[redacted]")
        return text

    @contextlib.contextmanager
    def deadline(self, at: float) -> Iterator[None]:
        """Within the block, every request, its retries, the reread of ``_write_once`` and the rate-limit wait stop
        at the monotonic time ``at`` (``network_error``), and each attempt's socket timeout is at most the time left
        (an alert delays a failure path by a bounded time, agents T§10). Nested blocks keep the earlier deadline."""
        previous = self._deadline
        self._deadline = at if previous is None else min(previous, at)
        try:
            yield
        finally:
            self._deadline = previous

    def _until(self, seconds: float) -> float:
        """The monotonic end of a budget of ``seconds`` starting now, capped by the deadline."""
        end = clock.monotonic() + seconds
        return end if self._deadline is None else min(end, self._deadline)

    # ------------------------------------------------------------------ transport
    def _once(self, method: str, path: str, params: Optional[Dict[str, Any]], body: Optional[Dict[str, Any]],
              raw: Optional[Tuple[bytes, str]] = None, *, purge: _PurgeAttempt | None = None) -> Response:
        url = self.base_url + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        data = json.dumps(body).encode() if body is not None else None
        content_type = "application/json"
        if raw is not None:
            data, content_type = raw
        request = urllib.request.Request(url, data=data, method=method)
        request.add_unredirected_header("Authorization", self._auth)
        request.add_header("Accept", "application/json")
        if data is not None:
            request.add_header("Content-Type", content_type)
        if purge is None:
            _BUCKET.take(self._deadline)
            deadline = self._deadline
        else:
            _BUCKET.take(purge.deadline, purge=purge)
            deadline = purge.deadline
        timeout = self.timeout
        if deadline is not None:
            left = deadline - clock.monotonic()
            if left <= 0:
                raise _Transient("deadline reached", deadline_reached=purge is not None)
            timeout = min(timeout, left)
        try:
            with _OPENER.open(request, timeout=timeout) as response:
                payload = response.read()
                return Response(response.status, json.loads(payload) if payload else None, _date(response.headers.get("Date")))
        except urllib.error.HTTPError as err:
            if err.code == 429:
                header = err.headers.get("Retry-After") if err.headers else None
                event_retry_after = _retry_after(header, allow_date=True)
                retry_after = _retry_after(header, allow_date=purge is not None)
                err.close()
                self._report_rate_limit(method, path, event_retry_after)
                raise _Transient("rate limited (429)", retry_after, rate_limited=True)
            if err.code >= 500:
                raise _Transient(f"server error {err.code}")
            try:  # the error body is only a reason: a truncated one keeps the definite status; redacted before it
                # is shortened, so a cut credential leaves no fragment
                text = self.redact(err.read().decode("utf-8", "replace"))[:200]
            except (OSError, http.client.HTTPException):
                text = ""
            return Response(err.code, text)
        except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError, OSError) as err:
            reason = getattr(err, "reason", err)
            raise _Transient(f"connection failed: {type(reason).__name__}")
        except http.client.HTTPException:  # a truncated answer: the request may have been applied
            raise KankanError(Status.TRELLO_ERROR, f"{method} {path}: truncated response", {MALFORMED_RESPONSE: True})
        except ValueError:
            raise KankanError(Status.TRELLO_ERROR, f"{method} {path}: response is not JSON", {MALFORMED_RESPONSE: True})

    def _request(self, method: str, path: str, params: Optional[Dict[str, Any]] = None, body: Optional[Dict[str, Any]] = None,
                 retry: bool = True, ok_codes: Tuple[int, ...] = (200,), raw: Optional[Tuple[bytes, str]] = None) -> Response:
        """Send a request, retrying transient failures (if ``retry``) within the time budget.

        Returns ``(status, payload)`` for status codes in ``ok_codes`` or 404/400; maps the
        rest to KankanError.
        """
        deadline = self._until(self.budget)
        purge = None if self._purge is None else _PurgeAttempt(self._purge, self._deadline, self.budget)
        attempt = 0
        while True:
            try:
                if purge is None:
                    response = self._once(method, path, params, body, raw)
                else:
                    response = self._once(method, path, params, body, raw, purge=purge)
                    if 200 <= response.status < 300:
                        purge.scope.succeeded(purge.generation)
                status, payload = response
            except _Transient as err:
                attempt += 1
                delay = err.retry_after if err.retry_after is not None else min(0.5 * 2 ** (attempt - 1), 4.0)
                if purge is not None:
                    if err.rate_limited:
                        purge.scope.rate_limited(err.retry_after)
                        delay = 0.0  # Admission waits for the latest shared deadline.
                    if purge.deadline is not None:
                        deadline = purge.deadline
                if (err.deadline_reached or not retry or attempt > self.max_retries
                        or clock.monotonic() + delay >= deadline):
                    raise KankanError(Status.NETWORK_ERROR, f"Trello {method} {path.split('?')[0]}: {err.reason}",
                                      {"method": method, "path": path})
                if purge is None:
                    clock.sleep(delay)
                elif delay > 0:
                    purge.scope.wait(delay, admitted=purge.admitted)
                continue
            if status in ok_codes:
                return response
            if _too_many_lists(status, payload):
                raise KankanError(Status.NEEDS_ACTION, messages.TRELLO_TOO_MANY_LISTS.format(method=method, path=path),
                                  {"status": status, "reason": BOARD_TOO_MANY_LISTS})
            if status in (401, 403):
                raise KankanError(Status.CONFIG_ERROR, f"Trello refused the credentials ({status}) on {method} {path}",
                                  {"status": status})
            return response

    def _ok(self, method: str, path: str, params: Optional[Dict[str, Any]] = None, body: Optional[Dict[str, Any]] = None,
            retry: bool = True, raw: Optional[Tuple[bytes, str]] = None) -> Any:
        status, payload = self._request(method, path, params, body, retry, raw=raw)
        if status != 200:
            raise KankanError(Status.TRELLO_ERROR, f"Trello {method} {path}: HTTP {status}: {str(payload)[:120]}",
                              {"status": status})
        return payload

    def _write_once(self, do: Callable[[], _WriteResult], find: Callable[[], _WriteResult | None]) -> _WriteResult:
        """Non-idempotent write: never retry blindly; after a transient failure reread first."""
        deadline = self._until(self.budget)
        attempt = 0
        while True:
            try:
                return do()
            except KankanError as err:
                if err.status != Status.NETWORK_ERROR:
                    raise
                attempt += 1
                existing = find()
                if existing is not None:
                    return existing
                if attempt > self.max_retries or clock.monotonic() >= deadline:
                    raise
                clock.sleep(min(0.5 * 2 ** (attempt - 1), 4.0, max(deadline - clock.monotonic(), 0.0)))

    # ------------------------------------------------------------------ reads
    def me(self) -> dict[str, Any]:
        return cast(dict[str, Any], self._ok("GET", "/1/members/me", {"fields": "id,username,fullName"}))

    def member(self, username: str) -> Optional[dict[str, Any]]:
        status, payload = self._request("GET", f"/1/members/{urllib.parse.quote(username)}", {"fields": "id,username"})
        if status in (400, 404):
            return None
        if status != 200:
            raise KankanError(Status.TRELLO_ERROR, f"Trello GET member: HTTP {status}")
        return cast(dict[str, Any], payload)

    def card_creator(self, card_id: str) -> Optional[Tuple[str, str]]:
        """(member id, username) of whoever created the card, or None if Trello no longer has that action."""
        actions = self._ok("GET", f"/1/cards/{card_id}/actions",
                           {"filter": "createCard,copyCard,convertToCardFromCheckItem", "fields": "type,idMemberCreator",
                            "memberCreator_fields": "username", "limit": "1000"})
        if not actions:
            return None
        oldest = min(actions, key=lambda a: a["id"])
        member: Any = oldest.get("memberCreator") or {}
        return (oldest.get("idMemberCreator") or member.get("id"), member.get("username", ""))

    CREATIONS_MAX_PAGES = 20  # pages of 1000 ``createCard`` actions read before the lookup gives up

    def card_creations_since(self, board_id: str, since: str) -> List[Tuple[str, str, Optional[str]]]:
        """(card ID, member ID, original list ID) of the board's ``createCard`` actions dated after ``since`` (an ISO
        time), newest first, in pages of 1000 (Inspector T§3: the reconciliation of an uncertain fix card create reads
        the creations of its time window, whatever the board's size; the 2026-12-19 probe showed the action of a card
        archived since then, with its creator and ``data.list``). More than ``CREATIONS_MAX_PAGES`` pages is refused
        with ``NEEDS_ACTION``."""
        result: Dict[str, Tuple[str, str, Optional[str]]] = {}  # by card ID: a page boundary may repeat an action
        before: Optional[str] = None
        for _ in range(self.CREATIONS_MAX_PAGES):
            params = {"filter": "createCard", "since": since, "limit": "1000", "fields": "type,idMemberCreator,data,date"}
            if before is not None:
                params["before"] = before
            page = self._ok("GET", f"/1/boards/{board_id}/actions", params)
            if not isinstance(page, list) or not all(isinstance(a, dict) and isinstance(a.get("id"), str) for a in page):
                raise KankanError(Status.TRELLO_ERROR, "Trello card creations: a malformed answer")
            for action in page:
                data: Dict[str, Any] = action["data"] if isinstance(action.get("data"), dict) else {}
                card: Dict[str, Any] = data["card"] if isinstance(data.get("card"), dict) else {}
                listed: Dict[str, Any] = data["list"] if isinstance(data.get("list"), dict) else {}
                card_id, member, list_id = card.get("id"), action.get("idMemberCreator"), listed.get("id")
                if isinstance(card_id, str):
                    result.setdefault(card_id, (card_id, member if isinstance(member, str) else "",
                                                list_id if isinstance(list_id, str) else None))
            if len(page) < 1000:
                return list(result.values())
            before = page[-1]["id"]  # the page is ordered by date, not by ID: its last action is the oldest
        raise KankanError(Status.NEEDS_ACTION, f"more than {self.CREATIONS_MAX_PAGES * 1000} cards were created on the "
                                               f"board since {since}: the creation lookup gives up")

    def board_members(self, board_id: str) -> List[Tuple[str, str, str]]:
        """(member id, username, member type) of the board's members (admin, normal, observer)."""
        memberships = self._ok("GET", f"/1/boards/{board_id}/memberships",
                               {"member": "true", "member_fields": "username"})
        return [(m["idMember"], (m.get("member") or {}).get("username", ""), m.get("memberType", ""))
                for m in memberships]

    def board_admins(self, board_id: str) -> List[Tuple[str, str]]:
        """(member id, username) of the board's admins."""
        return [(i, u) for i, u, kind in self.board_members(board_id) if kind == "admin"]

    def board(self, short_or_id: str) -> dict[str, Any]:
        return cast(dict[str, Any], self._ok("GET", f"/1/boards/{urllib.parse.quote(short_or_id)}",
                                             {"fields": "id,name,desc,shortLink,url"}))

    def _board_read(self, board_id: str, members: bool = False, retry: bool = True, plugin_data: bool = False,
                    card_plugin_data: bool = False
                    ) -> Tuple[Any, Optional[datetime], bool, bool, bool, bool, Optional[int]]:
        """The nested board read behind ``snapshot``, with every label when the first page is full: ``(payload,
        response date, refused, plugin_data_refused, card_plugin_data_refused, card_plugin_data_given,
        card_plugin_data_refusal_status)``. ``members``
        adds the memberships and the cards' members (board-reads T§5.1); ``plugin_data`` adds ``pluginData=true``
        (turbo-mode T§5.2); ``card_plugin_data`` adds ``card_pluginData=true`` (trello-power-up T§3.2). HTTP 400, 401 or 403
        with ``card_plugin_data`` is retried once without it. A 200 marks card data refused, a 401 or 403 surfaces
        as an authorization error, and a 400 continues the fallback. A 400 with ``plugin_data`` is retried once
        without it (keeping ``members``); if that still answers 400, ``members`` falls back without marking
        ``pluginData`` refused. Without ``retry`` (the caller needs only the memberships) a 400 after dropping
        ``pluginData`` is answered ``(None, date, True, False, False, False)`` at once."""
        base_params = BOARD_WITH_MEMBERS_PARAMS if members else _BOARD_PARAMS
        params = dict(base_params, pluginData="true") if plugin_data else base_params
        path = f"/1/boards/{board_id}"
        if card_plugin_data:
            response = self._request("GET", path, dict(params, card_pluginData="true"), ok_codes=(200, 401, 403))
        else:
            response = self._request("GET", path, params)
        card_refused = False
        card_refusal_status = None
        card_given = card_plugin_data and response.status == 200
        if card_plugin_data and response.status in (400, 401, 403):
            initial_status = response.status
            response = self._request("GET", path, params)
            card_refused = response.status == 200
            if card_refused:
                card_refusal_status = initial_status
        refused = False
        plugin_data_refused = False
        if plugin_data and response.status == 400:
            response = self._request("GET", path, base_params)
            if response.status == 200:
                plugin_data_refused = True
        if members and response.status == 400:
            if not retry:
                return None, response.response_date, True, False, False, False, None
            response, refused = self._request("GET", path, _BOARD_PARAMS), True
        if response.status != 200:
            raise KankanError(Status.TRELLO_ERROR, f"Trello board read: HTTP {response.status}")
        data = response.payload
        if members and not refused and isinstance(data, dict) and not _memberships_valid(data.get("memberships")):
            data, refused = {k: v for k, v in data.items() if k != "memberships"}, True
        if plugin_data and not plugin_data_refused and isinstance(data, dict) \
                and "pluginData" in data and not isinstance(data["pluginData"], list):
            data, plugin_data_refused = {k: v for k, v in data.items() if k != "pluginData"}, True
        if isinstance(data, dict) and isinstance(data.get("labels"), list) and len(data["labels"]) >= 1000:
            data = dict(data, labels=self._all_labels(board_id))
        return data, response.response_date, refused, plugin_data_refused, card_refused, card_given, card_refusal_status

    def board_payload(self, board_id: str) -> Any:
        """The raw payload of ``snapshot``'s read, undecoded and unvalidated, for callers that check each field."""
        return self._board_read(board_id)[0]

    def snapshot(self, board_id: str) -> Snapshot:
        """One nested board read: description, all lists, open cards with attachments, labels."""
        sent_at = time.time()
        data, response_date = self._board_read(board_id)[:2]
        return decode_snapshot(data, response_date, board_id, sent_at)

    # ------------------------------------------------------------------ raw reads for the board reader
    def read_board(self, board_id: str, members: bool = False, retry: bool = True, plugin_data: bool = False,
                   card_plugin_data: bool = False) -> Read:
        """B3; ``members`` asks for the memberships too (board-reads T§5.1), ``plugin_data`` asks for
        ``pluginData=true`` (turbo-mode T§5.2), ``card_plugin_data`` for ``card_pluginData=true`` (trello-power-up
        T§3.2). ``refused`` is set when the board refused memberships, ``plugin_data_refused`` when it refused
        ``pluginData``, ``card_plugin_data_refused`` when it refused ``card_pluginData``; ``card_plugin_data`` says
        that the payload answers a request with it. Without ``retry``, a refusal of memberships by 400 is not read
        again plainly: ``refused`` with no payload."""
        sent_at = time.time()
        data, response_date, refused, plugin_data_refused, card_refused, card_given, card_status = self._board_read(
            board_id, members, retry, plugin_data, card_plugin_data=card_plugin_data)
        return Read(data, sent_at, response_date, refused, plugin_data_refused, card_refused, card_given, card_status)

    def read_board_plugins(self, board_id: str) -> Read:
        """B10: the Power-Ups enabled on the board, undecoded; ``refused`` on HTTP 400, 401, 403 or 404."""
        sent_at = time.time()
        response = self._request("GET", f"/1/boards/{board_id}/plugins", {"filter": "enabled"},
                                 ok_codes=(200, 401, 403))
        if response.status in (400, 401, 403, 404):
            return Read([], sent_at, response.response_date, refused=True)
        if response.status != 200 or not isinstance(response.payload, list):
            raise KankanError(Status.TRELLO_ERROR, f"Trello board Power-Ups: HTTP {response.status}, invalid response",
                              {"status": response.status})
        return Read(response.payload, sent_at, response.response_date)

    def read_card(self, id_or_short: str, comments: bool = False, retry: bool = True) -> Read:
        """C1; ``comments`` nests the card's comments, up to ``NESTED_COMMENTS_MAX`` and newest first, in ``actions``
        (board-reads T§2.2): a 400 is retried once without them, and that retry, or an answer without a well-formed
        ``actions`` list, is a refusal (``refused``, with the card read as one without comments). Without ``retry``
        (the caller needs only the comments) a 400 is answered at once as ``refused`` with no payload."""
        sent_at = time.time()
        path = f"/1/cards/{urllib.parse.quote(id_or_short)}"
        response = self._request("GET", path, CARD_WITH_COMMENTS_PARAMS if comments else _CARD_PARAMS)
        retried = False
        if comments and response.status == 400:
            if not retry:
                return Read(None, sent_at, response.response_date, True)
            response, retried = self._request("GET", path, _CARD_PARAMS), True
        # A bad short link can return 400. A full ID needs a 404 to confirm absence (C4).
        if response.status == 404 or (response.status == 400 and not re.fullmatch(r"[0-9a-f]{24}", id_or_short)):
            return Read(None, sent_at, response.response_date)
        if response.status != 200:
            raise KankanError(Status.TRELLO_ERROR, f"Trello GET card: HTTP {response.status}")
        payload = response.payload
        if not isinstance(payload, dict):
            raise KankanError(Status.TRELLO_ERROR, "Trello GET card: invalid response")
        if re.fullmatch(r"[A-Za-z0-9]{8}", id_or_short) and not isinstance(payload.get("closed"), bool):
            raise KankanError(Status.TRELLO_ERROR, "Trello GET card: invalid archive state")
        if comments and not retried and not _comment_actions_valid(payload.get("actions")):
            return Read({k: v for k, v in payload.items() if k != "actions"}, sent_at, response.response_date, True)
        return Read(payload, sent_at, response.response_date, retried)

    def read_comments(self, card_id: str, since: Optional[str] = None, before: Optional[str] = None) -> Read:
        """M2, every page: the raw comment actions of the card dated after ``since`` (a date or an action ID) and
        before ``before`` (a date, exclusive), oldest first."""
        sent_at = time.time()
        return Read(self._comment_pages(f"/1/cards/{card_id}/actions", since, COMMENT_PAGE, before), sent_at)

    def read_board_comments(self, board_id: str, since: Optional[str] = None, before: Optional[str] = None,
                            limit: int = 1000) -> Read:
        """M7, one page: the raw comment actions of the whole board, newest first by date."""
        sent_at = time.time()
        params = dict(_COMMENT_PARAMS, limit=str(limit))
        if since:
            params["since"] = since
        if before:
            params["before"] = before
        response = self._request("GET", f"/1/boards/{board_id}/actions", params)
        if response.status != 200:
            raise KankanError(Status.TRELLO_ERROR, f"Trello board comments: HTTP {response.status}",
                              {"status": response.status})
        return Read(response.payload, sent_at, response.response_date)

    def read_members(self, board_id: str) -> Read:
        sent_at = time.time()
        return Read(self._ok("GET", f"/1/boards/{board_id}/memberships", {"member": "true", "member_fields": "username"}),
                    sent_at)

    def read_me(self) -> Read:
        sent_at = time.time()
        return Read(self.me(), sent_at)

    def _comment_pages(self, path: str, since: Optional[str], page_size: int, before: Optional[str] = None
                       ) -> list[Any]:
        """Every page, oldest first. A next page starts one millisecond after the oldest date of the last one, so the
        comments sharing that millisecond are read again and deduplicated by ID, never lost (board-reads T§4)."""
        found: dict[str, Any] = {}
        while True:
            params = dict(_COMMENT_PARAMS, limit=str(page_size))
            if since:
                params["since"] = since
            if before:
                params["before"] = before
            page = self._ok("GET", path, params)
            if not _comment_actions_valid(page):
                raise KankanError(Status.TRELLO_ERROR, "Trello comments: a malformed page")
            added = [a for a in page if a["id"] not in found]
            found.update((a["id"], a) for a in added)
            if len(page) < page_size:
                break
            if not added:
                raise KankanError(Status.TRELLO_ERROR, "the card's comments could not be paged")
            before = just_after(min(a["date"] for a in page))
        return sorted(found.values(), key=comment_order)

    def closed_cards(self, board_id: str, *, limit: int = 1000) -> List[Card]:
        """Every archived card of the board, from one request of ``limit`` cards.

        Paging ``/cards/closed`` with ``before`` loses cards on the live service (observed 2026-11-21), so there is
        no paging: a full page (``limit`` rows or more) may hide more cards, and refuses with ``NEEDS_ACTION``."""
        params = {"filter": "closed", "limit": str(limit), "fields": "name,idBoard,idList,idLabels,closed"}
        sent_at = time.time()
        rows = self._ok("GET", f"/1/boards/{board_id}/cards/closed", params)
        if not isinstance(rows, list) or not all(_valid_closed_row(row) for row in rows):
            raise KankanError(Status.TRELLO_ERROR, "Trello archived cards: a malformed page")
        if len(rows) >= limit:
            raise KankanError(Status.NEEDS_ACTION, messages.TOO_MANY_ARCHIVED_CARDS.format(limit=limit))
        seen: dict[Any, Any] = {}
        for row in rows:
            # compared before deduplicating: two different rows under one ID make the card's place unknown
            place = (row["idList"], frozenset(row["idLabels"]))
            if seen.setdefault(row["id"], place) != place:
                raise KankanError(Status.TRELLO_ERROR, "Trello archived cards: contradictory rows for one card",
                                  {"conflict": True})
        cards = {row["id"]: decode_card(row, sent_at) for row in rows}
        return [card for card in cards.values() if card is not None]

    def card_place(self, card_id: str) -> Optional[Tuple[str, bool]]:
        """``(idList, closed)`` of one card (C1 with ``fields=idList,closed``), ``None`` when it is gone (404).

        ``kankan destroy`` reads it right before deleting the card. Any other answer, a malformed one included,
        raises ``TRELLO_ERROR`` without the response text."""
        status, payload = self._request("GET", f"/1/cards/{urllib.parse.quote(card_id)}", {"fields": "idList,closed"})
        if status == 404:
            return None
        if status != 200:
            raise KankanError(Status.TRELLO_ERROR, f"Trello GET card: HTTP {status}", {"status": status})
        if not isinstance(payload, dict) or not isinstance(payload.get("idList"), str) or not payload["idList"] \
                or not isinstance(payload.get("closed"), bool):
            raise KankanError(Status.TRELLO_ERROR, "Trello GET card: a malformed answer")
        return payload["idList"], payload["closed"]

    def _all_labels(self, board_id: str) -> list[Any]:
        result, before = [], None
        while True:
            params = {"limit": "1000", "fields": "name,color"}
            if before:
                params["before"] = before
            page = self._ok("GET", f"/1/boards/{board_id}/labels", params)
            result.extend(page)
            if len(page) < 1000:
                return result
            before = min(l["id"] for l in page)

    def card(self, id_or_short: str) -> Optional[Card]:
        read = self.read_card(id_or_short)
        return decode_card(read.payload, read.sent_at)

    def settings_cards(self, list_id: str) -> SettingsRead:
        status, meta = self._request("GET", f"/1/lists/{list_id}", {"fields": "closed"})
        if status in (400, 404) or (status == 200 and meta.get("closed")):
            return SettingsRead([], None, False)
        if status != 200:
            raise KankanError(Status.TRELLO_ERROR, f"Trello list read: HTTP {status}")
        sent_at = time.time()
        response = self._request("GET", f"/1/lists/{list_id}/cards", {
            "fields": "name,desc,idBoard,idList,pos,idLabels,url,shortLink,closed,dateLastActivity",
            "checklists": "all"})
        if response.status != 200:
            raise KankanError(Status.TRELLO_ERROR, f"Trello settings read: HTTP {response.status}", {"status": response.status})
        cards = [card for card in (decode_card(c, sent_at) for c in response.payload) if card is not None]
        return SettingsRead(cards, response.response_date, True)

    @_reports("card", card="card_id")
    def create_checklist(self, card_id: str, name: str, pos: Optional[float] = None) -> Checklist:
        def find() -> Optional[Checklist]:
            card = self.card(card_id)
            return next((c for c in card.checklists if c.name == name), None) if card else None
        body: dict[str, Any] = {"name": name}
        if pos is not None:
            body["pos"] = pos
        return self._write_once(lambda: _checklist(self._ok("POST", f"/1/cards/{card_id}/checklists",
                                                            body=body, retry=False), card_id), find)

    @_reports("card_or_board", card="card_id")
    def create_check_item(self, checklist_id: str, name: str, checked: bool, pos: Optional[float] = None, *,
                          card_id: Optional[str] = None) -> CheckItem:
        """``pos`` None: the item goes last. After an ambiguous failure the item of that name is found, not created
        again."""
        def find() -> Optional[CheckItem]:
            data = self._ok("GET", f"/1/checklists/{checklist_id}", {"checkItems": "all"})
            return next((_checkitem(item) for item in data.get("checkItems", []) if item["name"] == name), None)
        body: dict[str, Any] = {"name": name, "checked": checked}
        if pos is not None:
            body["pos"] = pos
        return self._write_once(lambda: _checkitem(self._ok("POST", f"/1/checklists/{checklist_id}/checkItems",
                                                            body=body, retry=False)), find)

    @_reports("card", card="card_id")
    def move_check_item(self, card_id: str, item_id: str, pos: float) -> None:
        self._ok("PUT", f"/1/cards/{card_id}/checkItem/{item_id}", body={"pos": pos})

    @_reports("card", card="card_id")
    def tick_check_item(self, card_id: str, item_id: str) -> None:
        self._ok("PUT", f"/1/cards/{card_id}/checkItem/{item_id}", body={"state": "complete"})

    @_reports("card", card="card_id")
    def set_check_item(self, card_id: str, item_id: str, ticked: bool) -> None:
        """C8: tick (``state=complete``) or untick (``state=incomplete``) a check item (workflow technical §2)."""
        self._ok("PUT", f"/1/cards/{card_id}/checkItem/{item_id}",
                 body={"state": "complete" if ticked else "incomplete"})

    @_reports("card", card="card_id")
    def rename_check_item(self, card_id: str, item_id: str, name: str) -> None:
        """C8: rename a check item, which keeps its state and position."""
        self._ok("PUT", f"/1/cards/{card_id}/checkItem/{item_id}", body={"name": name})

    @_reports("card_or_board", card="card_id")
    def delete_check_item(self, checklist_id: str, item_id: str, *, card_id: Optional[str] = None) -> None:
        status, _ = self._request("DELETE", f"/1/checklists/{checklist_id}/checkItems/{item_id}")
        if status not in (200, 404):
            raise KankanError(Status.TRELLO_ERROR, f"Trello delete checklist item: HTTP {status}")

    @_reports("comment_edit", card="card_id")
    def update_comment(self, card_id: str, comment_id: str, text: str) -> bool:
        """Edit one of kankan's comments (``PUT /1/actions/{id}`` with ``text``); False when it is gone."""
        response = self._request("PUT", f"/1/actions/{comment_id}", body={"text": text})
        if response.status == 404:
            return False
        if response.status != 200:
            raise KankanError(Status.TRELLO_ERROR, f"Trello update comment: HTTP {response.status}: "
                                                   f"{str(response.payload)[:120]}", {"status": response.status})
        return True

    @_reports("comment_edit", card="card_id")
    def delete_comment(self, card_id: str, comment_id: str) -> None:
        status, _ = self._request("DELETE", f"/1/cards/{card_id}/actions/{comment_id}/comments")
        if status not in (200, 404):
            raise KankanError(Status.TRELLO_ERROR, f"Trello delete comment: HTTP {status}",
                              {"status": status})

    @_reports("board")
    def unarchive_list(self, list_id: str) -> None:
        self._ok("PUT", f"/1/lists/{list_id}/closed", body={"value": False})

    def attachments(self, card_id: str) -> List[Attachment]:
        """The card's attachments (uploads and links) in the card's order."""
        data = self._ok("GET", f"/1/cards/{card_id}/attachments", {"fields": ATTACHMENT_FIELDS})
        return sorted((_attachment(a) for a in data), key=lambda a: a.pos)

    def download(self, api_path: str, out: BinaryIO, max_bytes: int, deadline: float) -> int:
        """Stream an attachment's content from ``api_path`` on the API host into ``out``; return its size.

        The first request goes to ``base_url + api_path`` with the credential. Redirects are followed
        by hand (at most 3) under ``_redirect_auth``; after a hop to another origin no request carries the
        credential, even back on the API origin. Transient failures (5xx, 429, connection errors,
        truncation) are retried, rewriting ``out`` from the start, until ``deadline`` (``clock.monotonic``).
        Raises ``DownloadTooLarge`` past ``max_bytes``, or ``KankanError`` whose message is a fixed reason
        (never a response body or a URL).
        """
        if not api_path.startswith("/"):
            raise KankanError(Status.TRELLO_ERROR, "invalid download path")
        attempt = 0
        while True:
            try:
                return self._download_once(api_path, out, max_bytes, deadline)
            except _Transient as err:
                attempt += 1
                delay = err.retry_after if err.retry_after is not None else min(0.5 * 2 ** (attempt - 1), 4.0)
                if attempt > self.max_retries or clock.monotonic() + delay >= deadline:
                    raise KankanError(Status.NETWORK_ERROR, err.reason)
                clock.sleep(delay)

    def _download_once(self, api_path: str, out: BinaryIO, max_bytes: int, deadline: float) -> int:
        out.seek(0)
        out.truncate()
        url = self.base_url + api_path
        left_origin = False  # once a hop leaves the API origin, no later hop carries the credential
        for _hop in range(_MAX_REDIRECTS + 1):
            send_auth = _redirect_auth(self.base_url, url)
            if send_auth is None:
                scheme = urllib.parse.urlsplit(url).scheme.lower()
                raise KankanError(Status.TRELLO_ERROR, "redirect to a non-https URL" if scheme == "http"
                                  else "redirect refused")
            left_origin = left_origin or not send_auth
            send_auth = send_auth and not left_origin
            remaining = deadline - clock.monotonic()
            if remaining <= 0:
                raise KankanError(Status.NETWORK_ERROR, "download timed out")
            request = urllib.request.Request(url, method="GET")
            if send_auth:
                request.add_unredirected_header("Authorization", self._auth)
                _BUCKET.take()
            try:
                response = _OPENER.open(request, timeout=max(1.0, min(10.0, remaining)))
            except urllib.error.HTTPError as err:
                code, location = err.code, err.headers.get("Location") if err.headers else None
                retry_header = err.headers.get("Retry-After") if err.headers else None
                err.close()
                if code in _REDIRECT_CODES and location:
                    url = urllib.parse.urljoin(url, location)
                    continue
                if code == 429:
                    retry_after = _retry_after(retry_header, allow_date=True)
                    if send_auth:
                        self._report_rate_limit("GET", urllib.parse.urlsplit(url).path, retry_after)
                    raise _Transient(f"HTTP {code}", retry_after)
                if code >= 500:
                    raise _Transient(f"HTTP {code}")
                raise KankanError(Status.TRELLO_ERROR, f"HTTP {code}")
            except (ValueError, http.client.InvalidURL):
                # a malformed or non-ASCII URL; urllib parses a Location before _NoRedirect sees it
                raise KankanError(Status.TRELLO_ERROR, "invalid URL")
            except (urllib.error.URLError, http.client.HTTPException, OSError) as err:
                reason = getattr(err, "reason", err)
                raise _Transient(f"connection failed: {type(reason).__name__}")
            with response:
                return self._stream(response, out, max_bytes, deadline)
        raise KankanError(Status.TRELLO_ERROR, "too many redirects")

    @staticmethod
    def _stream(response: Any, out: BinaryIO, max_bytes: int, deadline: float) -> int:
        length = response.headers.get("Content-Length")
        expected = int(length) if length and length.strip().isdigit() else None
        if expected is not None and expected > max_bytes:
            raise DownloadTooLarge(f"larger than {max_bytes} bytes")
        total = 0
        while True:
            try:
                chunk = response.read1(65536)
            except (http.client.HTTPException, OSError) as err:
                raise _Transient(f"connection failed: {type(err).__name__}")
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise DownloadTooLarge(f"larger than {max_bytes} bytes")
            out.write(chunk)
            if clock.monotonic() > deadline:
                raise KankanError(Status.NETWORK_ERROR, "download timed out")
        if expected is not None and total != expected:
            raise _Transient("incomplete download")
        return total

    def list_info(self, list_id: str) -> Optional[TList]:
        status, payload = self._request("GET", f"/1/lists/{list_id}", {"fields": "name,closed,pos"})
        if status in (400, 404):
            return None
        if status != 200:
            raise KankanError(Status.TRELLO_ERROR, f"Trello GET list: HTTP {status}")
        return _tlist(payload)

    def comments(self, card_id: str, since: Optional[str] = None) -> List[Comment]:
        """Comments dated after ``since`` (a date or an action ID), oldest first by date, following pagination."""
        return [_comment(c) for c in self.read_comments(card_id, since).payload]

    # ------------------------------------------------------------------ writes
    @_reports("board")
    def create_list(self, board_id: str, name: str, pos: Union[str, float] = "bottom",
                    exclude: Collection[str] = ()) -> TList:
        """``pos``: ``top``, ``bottom`` or a number; ``exclude``: IDs of lists that existed before this call, never
        taken for the one it creates."""
        def find() -> Optional[TList]:
            board = self._ok("GET", f"/1/boards/{board_id}", {"lists": "open", "list_fields": "name,closed,pos", "fields": "id"})
            matches = [l for l in board.get("lists", []) if l["name"] == name and not l.get("closed") and l["id"] not in exclude]
            return _tlist(matches[-1]) if matches else None
        body = {"name": name, "idBoard": board_id, "pos": pos}
        try:
            return self._write_once(lambda: _tlist(self._ok("POST", "/1/lists", body=body, retry=False)), find)
        except KankanError as err:
            if err.data and err.data.get("reason") == BOARD_TOO_MANY_LISTS:
                raise KankanError(Status.NEEDS_ACTION, messages.TOO_MANY_LISTS.format(name=name), err.data) from err
            raise

    @_reports("board")
    def rename_list(self, list_id: str, name: str) -> None:
        self._ok("PUT", f"/1/lists/{list_id}/name", body={"value": name})

    @_reports("board")
    def archive_list(self, list_id: str) -> None:
        self._ok("PUT", f"/1/lists/{list_id}/closed", body={"value": True})

    @_reports("board")
    def set_list_pos(self, list_id: str, pos: float) -> None:
        """L8: move a list to the numeric position ``pos`` (``migrate``, workflow technical §2)."""
        self._ok("PUT", f"/1/lists/{list_id}/pos", body={"value": pos})

    @_reports("card", card="card_id")
    def move_card(self, card_id: str, list_id: str, pos: str = "top", *, retry: bool = True) -> Card:
        """Move to the top (or ``pos="bottom"``) of ``list_id`` and verify with a reread.

        A caller with its own recovery journal can opt out of retrying an ambiguous write.
        """
        self._ok("PUT", f"/1/cards/{card_id}", body={"idList": list_id, "pos": pos}, retry=retry)
        card = self.card(card_id)
        if card is None or card.list_id != list_id:
            raise KankanError(Status.TRELLO_ERROR, f"card {card_id} not in the expected list after the move",
                              {"card": card_id, "expected": list_id, "found": card.list_id if card else None})
        return card

    @_reports("card", card="card_id")
    def add_label(self, card_id: str, label_id: str) -> None:
        status, payload = self._request("POST", f"/1/cards/{card_id}/idLabels", body={"value": label_id})
        if status == 400 and "already" in str(payload):
            return
        if status != 200:
            raise KankanError(Status.TRELLO_ERROR, f"Trello add label: HTTP {status}: {str(payload)[:120]}")

    @_reports("card", card="card_id")
    def add_card_member(self, card_id: str, member_id: str) -> None:
        """Make a board member a member of the card (workflow T§20.1); already a member is success."""
        status, payload = self._request("POST", f"/1/cards/{card_id}/idMembers", body={"value": member_id})
        if status == 400 and "already" in str(payload):
            return
        if status != 200:
            raise KankanError(Status.TRELLO_ERROR, f"Trello add card member: HTTP {status}: {str(payload)[:120]}")

    def card_member_history(self, card_id: str) -> List[str]:
        """The member IDs of every ``addMemberToCard``/``removeMemberFromCard`` action of the card (notifications
        T§1): any member the card ever had, whoever added or removed them."""
        params = {"filter": "addMemberToCard,removeMemberFromCard", "fields": "type,data", "limit": "1000"}
        members: List[str] = []
        while True:
            actions = self._ok("GET", f"/1/cards/{card_id}/actions", params)
            if not isinstance(actions, list):
                raise KankanError(Status.TRELLO_ERROR, "Trello card member actions: a malformed answer")
            for action in actions:
                data = action.get("data") if isinstance(action, dict) else None
                if not isinstance(data, dict) or not isinstance(data.get("idMember"), str):
                    raise KankanError(Status.TRELLO_ERROR, "Trello card member action: missing member")
                members.append(data["idMember"])
            if len(actions) < 1000:
                return members
            cursor = actions[-1].get("id")
            if not isinstance(cursor, str) or not cursor or ("before" in params and cursor >= params["before"]):
                raise KankanError(Status.TRELLO_ERROR, "Trello card member actions: invalid page cursor")
            params["before"] = cursor

    def _actions(self, card_id: str, action_filter: str, action_type: str, limit: int) -> List[Action]:
        rows = self._ok("GET", f"/1/cards/{card_id}/actions", {"filter": action_filter, "limit": str(limit),
                                                               "fields": "type,idMemberCreator,date,data"})
        if not isinstance(rows, list):
            raise KankanError(Status.TRELLO_ERROR, "Trello card actions: a malformed answer")
        found = [action for action in (_action(row) for row in rows) if action.type == action_type]
        # newest first by date; the ID only breaks a tie (action IDs of one second are not in creation order)
        return sorted(found, key=lambda action: (action.date, action.id), reverse=True)

    def check_item_actions(self, card_id: str, limit: int = 50) -> List[Action]:
        """M11: the card's check-item state changes (``updateCheckItemStateOnCard``: ``data.checkItem`` has the item's
        ``id`` and new ``state``), newest first by date, at most ``limit`` (at most 1000)."""
        return self._actions(card_id, "updateCheckItemStateOnCard", "updateCheckItemStateOnCard", limit)

    def read_board_activity(self, board_id: str, since: Optional[str], limit: int = 1000) -> ActivityRead:
        """M13 (fast-poll T§2): the check-item state changes and comments of the whole board after ``since``
        (exclusive; no lower bound when None), newest first by date, at most ``limit`` (at most 1000), with the
        response's ``Date``. HTTP 400, 401, 403 and 404 are refusals."""
        params = {"filter": "commentCard,updateCheckItemStateOnCard", "fields": "idMemberCreator,data,date,type",
                  "memberCreator_fields": "username", "limit": str(limit)}
        if since is not None:
            params["since"] = since
        response = self._request("GET", f"/1/boards/{board_id}/actions", params, ok_codes=(200, 401, 403))
        if response.status in (400, 401, 403, 404):
            return ActivityRead([], response.response_date, refused=True)
        if response.status != 200:
            raise KankanError(Status.TRELLO_ERROR,
                              f"Trello GET /1/boards/{board_id}/actions: HTTP {response.status}: "
                              f"{str(response.payload)[:120]}", {"status": response.status})
        if not isinstance(response.payload, list):
            raise KankanError(Status.TRELLO_ERROR, "Trello board activity: a malformed answer")
        kinds = ("commentCard", "updateCheckItemStateOnCard")
        found = [action for action in (_action(row) for row in response.payload) if action.type in kinds]
        return ActivityRead(sorted(found, key=lambda action: (action.date, action.id), reverse=True),
                            response.response_date)

    def read_board_user_activity(self, board_id: str, since: Optional[str], limit: int = 1000) -> ActivityRead:
        """M15 (turbo-mode T§5.1): all actions of the whole board after ``since`` (exclusive; no lower bound when
        None), newest first by date, at most ``limit`` (at most 1000), with the response's ``Date``. A 400 or 404
        answer is a refusal, not an error."""
        params = {"filter": "all", "fields": "idMemberCreator,date,type", "limit": str(limit)}
        if since is not None:
            params["since"] = since
        response = self._request("GET", f"/1/boards/{board_id}/actions", params)
        if response.status in (400, 404):
            return ActivityRead([], response.response_date, refused=True)
        if response.status != 200:
            raise KankanError(Status.TRELLO_ERROR,
                              f"Trello GET /1/boards/{board_id}/actions: HTTP {response.status}: "
                              f"{str(response.payload)[:120]}", {"status": response.status})
        if not isinstance(response.payload, list):
            raise KankanError(Status.TRELLO_ERROR, "Trello board user activity: a malformed answer")
        found = [_action(row) for row in response.payload]
        return ActivityRead(sorted(found, key=lambda action: (action.date, action.id), reverse=True),
                            response.response_date)

    def list_move_actions(self, card_id: str, limit: int = 50) -> List[Action]:
        """M12: the card's moves between lists (``updateCard:idList``: ``data.listBefore`` and ``data.listAfter``),
        newest first by date, at most ``limit`` (at most 1000)."""
        return self._actions(card_id, "updateCard:idList", "updateCard", limit)

    LIST_MOVE_PAGE = 1000  # Trello's largest page of actions

    def list_move_history(self, card_id: str, page: int = LIST_MOVE_PAGE) -> List[Action]:
        """M12 in full: every move of the card between lists (``updateCard:idList``), newest first by date, read in
        pages of ``page`` actions with the last action ID of a page as the ``before`` cursor (Inspector T§3: the history
        shows that a card left its list and came back between two polls). A malformed answer or a cursor that does not
        advance is a ``TRELLO_ERROR``: the history is then unknown, never partial."""
        params = {"filter": "updateCard:idList", "limit": str(page), "fields": "type,idMemberCreator,date,data"}
        found: List[Action] = []
        while True:
            rows = self._ok("GET", f"/1/cards/{card_id}/actions", params)
            if not isinstance(rows, list):
                raise KankanError(Status.TRELLO_ERROR, "Trello card list moves: a malformed answer")
            found.extend(action for action in (_action(row) for row in rows) if action.type == "updateCard")
            if len(rows) < page:
                return sorted(found, key=lambda action: (action.date, action.id), reverse=True)
            cursor = rows[-1].get("id") if isinstance(rows[-1], dict) else None
            if not isinstance(cursor, str) or not cursor or ("before" in params and cursor >= params["before"]):
                raise KankanError(Status.TRELLO_ERROR, "Trello card list moves: invalid page cursor")
            params["before"] = cursor

    def check_item_history(self, card_id: str, since: str, page: int = 1000) -> List[Action]:
        """M11 from ``since`` (an ISO 8601 date, inclusive): every check-item state change of the card, newest first by
        date, read in pages of ``page`` actions (setting-confirmation T§1). A malformed answer or a full page that
        brings nothing new is a ``TRELLO_ERROR``: the history is complete or unknown, never partial."""
        params = {"filter": "updateCheckItemStateOnCard", "fields": "type,idMemberCreator,date,data",
                  "limit": str(page), "since": just_before(since)}
        found: dict[str, Action] = {}
        while True:
            rows = self._ok("GET", f"/1/cards/{card_id}/actions", params)
            if not isinstance(rows, list):
                raise KankanError(Status.TRELLO_ERROR, "Trello card check-item history: a malformed answer")
            actions = [_action(row) for row in rows]
            if any(action.type != "updateCheckItemStateOnCard" or not action.member_id or _iso_date(action.date) is None
                   for action in actions):
                raise KankanError(Status.TRELLO_ERROR, "Trello card check-item history: a malformed action")
            known = len(found)
            found.update((action.id, action) for action in actions)
            if len(rows) < page:
                return sorted(found.values(), key=lambda action: (action.date, action.id), reverse=True)
            if len(found) == known:
                raise KankanError(Status.TRELLO_ERROR, "Trello card check-item history: a page without progress")
            params["before"] = just_after(min(actions, key=lambda action: action.date).date)

    @_reports("card", card="card_id")
    def remove_label(self, card_id: str, label_id: str) -> None:
        status, payload = self._request("DELETE", f"/1/cards/{card_id}/idLabels/{label_id}")
        if status in (200, 400, 404):
            return
        raise KankanError(Status.TRELLO_ERROR, f"Trello remove label: HTTP {status}")

    @_reports("board")
    def create_label(self, board_id: str, name: str, color: Optional[str]) -> Label:
        def find() -> Optional[Label]:
            labels = self._ok("GET", f"/1/boards/{board_id}/labels", {"limit": "1000", "fields": "name,color"})
            matches = [l for l in labels if l["name"] == name]
            return _label(matches[0]) if matches else None
        return self._write_once(lambda: _label(self._ok("POST", "/1/labels", body={"idBoard": board_id, "name": name, "color": color},
                                                         retry=False)), find)

    @_reports("board")
    def rename_label(self, label_id: str, name: str) -> None:
        """T6: rename a board label, keeping its ID and colour (``migrate``, workflow technical §2)."""
        self._ok("PUT", f"/1/labels/{label_id}", body={"name": name})

    @_reports("board")
    def delete_label(self, label_id: str) -> None:
        status, _ = self._request("DELETE", f"/1/labels/{label_id}")
        if status not in (200, 404):
            raise KankanError(Status.TRELLO_ERROR, f"Trello delete label: HTTP {status}")

    @_reports("board")
    def set_board_desc(self, board_id: str, desc: str) -> None:
        self._ok("PUT", f"/1/boards/{board_id}", body={"desc": desc})

    @_reports("comment", card="card_id")
    def add_comment(self, card_id: str, text: str, op_id: str, *, member_id: Optional[str] = None) -> Comment:
        """Comment ending with the op-id marker; after a timeout an existing marker means success."""
        full = comment_text(text, op_id)

        def find() -> Optional[Comment]:
            for comment in reversed(self.comments(card_id)):
                if comment.text.rstrip().endswith(marker(op_id)) and (member_id is None or comment.member_id == member_id):
                    return comment
            return None
        return self._write_once(lambda: _comment(self._ok("POST", f"/1/cards/{card_id}/actions/comments",
                                                          body={"text": full}, retry=False)), find)

    def comment_once(self, card_id: str, text: str | Callable[[], str], op_id: str) -> Comment:
        """Post the comment unless one with this op-id marker already exists. A ``text`` that costs reads of its own
        (a mention) is given as a function, called only when the comment is posted."""
        return self.find_comment(card_id, op_id) or \
            self.add_comment(card_id, text if isinstance(text, str) else text(), op_id)

    def find_comment(self, card_id: str, op_id: str) -> Optional[Comment]:
        for comment in reversed(self.comments(card_id)):
            if comment.text.rstrip().endswith(marker(op_id)):
                return comment
        return None

    @_reports("card", card="card_id")
    def set_card_desc(self, card_id: str, desc: str) -> Card:
        """C9: update a card's description (the `Instructions` card, workflow T§18.5)."""
        return _card(self._ok("PUT", f"/1/cards/{card_id}", body={"desc": desc}))

    @_reports("card_set", card="card_id")
    def archive_card(self, card_id: str) -> Card:
        """C10: archive a card (``closed=true``): the `Login` card once nothing keeps it (agents T§8)."""
        return _card(self._ok("PUT", f"/1/cards/{card_id}", body={"closed": "true"}))

    @_reports("card", card="card_id")
    def set_card_name(self, card_id: str, name: str, *, retry: bool = True) -> Card:
        """C11: update a card's title (its title prefix, workflow T§4.6). Not conditional: a concurrent user edit
        can be overwritten, or overwrite it (G8)."""
        return _card(self._ok("PUT", f"/1/cards/{card_id}", body={"name": name}, retry=retry))

    @_reports("card_set", list_="list_id")
    def create_card(self, list_id: str, name: str, desc: str = "", pos: str | int | float = "bottom") -> Card:
        """C6: create a card in a single attempt. ``pos`` is ``top``, ``bottom`` or a number, sent as a JSON number.
        A 4xx answer (but 429) is a definite rejection: ``TRELLO_ERROR`` with the status in its data, or the
        client's ``CONFIG_ERROR`` for 401 and 403. Any other answer that is not a card, a redirect included, raises
        ``TRELLO_ERROR`` with ``MALFORMED_RESPONSE`` in its data: the card may exist (card creation T§3)."""
        body: Dict[str, Any] = {"idList": list_id, "name": name, "pos": pos}
        if desc:
            body["desc"] = desc
        status, payload = self._request("POST", "/1/cards", body=body, retry=False)
        if 400 <= status < 500:
            raise KankanError(Status.TRELLO_ERROR, f"Trello POST /1/cards: HTTP {status}: {str(payload)[:120]}",
                              {"status": status})
        malformed = KankanError(Status.TRELLO_ERROR, f"Trello POST /1/cards: an answer that does not confirm a card (HTTP {status})",
                                {MALFORMED_RESPONSE: True})
        if status != 200 or not isinstance(payload, dict) or not isinstance(payload.get("id"), str) or \
                not payload["id"] or not all(isinstance(payload.get(key, ""), str) for key in ("shortLink", "url")):
            raise malformed
        try:
            return _card(payload)
        except (KeyError, TypeError, AttributeError, ValueError) as err:
            raise malformed from err

    @_reports("card_set", card="card_id")
    def delete_card(self, card_id: str) -> None:
        """Delete a card; a card already gone (404) counts as deleted."""
        status, payload = self._request("DELETE", f"/1/cards/{card_id}")
        if status not in (200, 404):
            raise KankanError(Status.TRELLO_ERROR, f"Trello DELETE /1/cards/{card_id}: HTTP {status}",
                              {"status": status})

    @_reports("card", card="card_id")
    def attach_link(self, card_id: str, url: str, name: str) -> Attachment:
        """Attach a link to a card (used only by the live test suite)."""
        return _attachment(self._ok("POST", f"/1/cards/{card_id}/attachments", body={"url": url, "name": name},
                                    retry=False))

    @_reports("card", card="card_id")
    def upload_attachment(self, card_id: str, file_name: str, content: bytes, mime_type: str = "text/markdown", *,
                          op_started: Optional[datetime] = None, member_id: Optional[str] = None) -> Attachment:
        """F4: upload a file to a card. Without ``op_started`` this is a single attempt (a failure is raised, whether
        the upload happened or not). With it, after an ambiguous failure the card's attachments are read for an upload
        of that file name and size made by ``member_id`` (kankan's own account) at or after ``op_started`` (an aware
        time, compared to the millisecond like Trello's dates): that one is the result, and the upload is retried
        only when there is none (workflow technical §7.4). Uploads of other members and older ones never count."""
        def upload() -> Attachment:
            return _attachment(self._ok("POST", f"/1/cards/{card_id}/attachments",
                                        raw=_multipart(file_name, content, mime_type), retry=False))
        if op_started is None:
            return upload()
        if member_id is None or op_started.tzinfo is None:
            raise KankanError(Status.INTERNAL_ERROR, "upload_attachment: op_started needs an aware time and member_id")
        started = op_started.astimezone(timezone.utc).replace(microsecond=op_started.microsecond // 1000 * 1000)

        def find() -> Optional[Attachment]:
            found: Optional[Tuple[datetime, Attachment]] = None
            for item in self.attachments(card_id):
                date = _iso_date(item.date)
                if date is None or not upload_matches(item, file_name, len(content), started, member_id):
                    continue
                if found is None or date >= found[0]:
                    found = (date, item)
            return found[1] if found else None
        return self._write_once(upload, find)

    @_reports("card", card="card_id")
    def delete_attachment(self, card_id: str, attachment_id: str) -> None:
        """F5: delete an attachment of a card; one already gone (404) counts as deleted."""
        status, _ = self._request("DELETE", f"/1/cards/{card_id}/attachments/{attachment_id}")
        if status not in (200, 404):
            raise KankanError(Status.TRELLO_ERROR, f"Trello delete attachment: HTTP {status}",
                              {"status": status})
