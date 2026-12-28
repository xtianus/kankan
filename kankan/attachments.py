"""Card attachments as task inputs (skills technical §8): classification, URL validation, local copies, pruning. The
files kankan's own account uploaded (analysis files, plans, review
reports) are inputs alongside the board members' attachments; the size limit is the ``attachment_max_bytes`` setting;
``serve`` gives the local copies of chosen attachments (the forwarded ones, workflow technical §20.3).

Policy only: ``trello.TrelloClient`` lists the attachments and transfers the bytes. The local copies live in
``<gcd>/kankan/attachments/<shortLink>/<attachment-id>/<sanitized file name>``. Every change inside a card's
directory happens under the card attachment lock (``<gcd>/kankan/attachment-locks/<shortLink>.lock``, never
deleted), taken after the project lock when both are needed; ``task`` never takes the project lock. Nothing
here follows a symlink: the directories and the cached file are checked with ``os.lstat`` before any use, and
deletion unlinks a symlink instead of descending into it.
"""

from __future__ import annotations

import contextlib
import enum
import os
import re
import shutil
import stat
import sys
import tempfile
import time
import urllib.parse
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, ContextManager, Dict, List, Optional, Set, Tuple

from kankan import auditlog, clock, config
from kankan.boardreader import LIVE
from kankan.config import Paths
from kankan.errors import KankanError, Status
from kankan.trello import Attachment, Card, DownloadTooLarge, _origin
from kankan import deps, messages, notify

if TYPE_CHECKING:
    from kankan.project import Project

DOWNLOAD_BUDGET_SECONDS = 60  # no download starts later than this after the start of `for_task`
LOCK_MARGIN_SECONDS = 30  # a waiting call gives up on the card attachment lock after budget + margin

_SHORT = re.compile(r"[A-Za-z0-9]{8}")
_ATT_ID = re.compile(r"[0-9a-f]{24}")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\ud800-\udfff]")  # surrogates cannot be encoded
MAX_NAME_BYTES = 255  # the usual file system limit of one name, in UTF-8 bytes
_MAX_EXT_BYTES = 32  # a longer extension is truncated with the rest of the name
_TRELLO_ORIGIN = ("https", "trello.com", 443)
_KEYS = ("id", "name", "kind", "url", "mime_type", "bytes", "path", "status", "message")

NOT_MEMBER = messages.ATTACHMENT_NOT_MEMBER
UNEXPECTED_URL = messages.ATTACHMENT_UNEXPECTED_URL
NOT_YET = messages.ATTACHMENT_NOT_YET
UNSAFE = messages.ATTACHMENT_UNSAFE
INVALID_ID = messages.ATTACHMENT_INVALID_ID
NOT_DOWNLOADED = messages.ATTACHMENT_NOT_DOWNLOADED
NOT_HELD = messages.AGENT_NOT_HELD


class Hold(enum.Enum):
    """What a ``for_task`` ownership check found: the instance holds the card, its record is gone, or anything else
    (another holder or assignment, or the record could not be read)."""
    HELD = "held"
    GONE = "gone"
    OTHER = "other"


def root(paths: Paths) -> Path:
    return paths.kankan_dir / "attachments"


def _valid_short(short: Any) -> bool:
    return isinstance(short, str) and _SHORT.fullmatch(short) is not None


def card_dir(paths: Paths, short: str) -> Path:
    if not _valid_short(short):
        raise KankanError(Status.INTERNAL_ERROR, f"invalid card shortLink {short!r}")
    return root(paths) / short


def card_lock(paths: Paths, short: str, timeout: float) -> ContextManager[None]:
    """The card attachment lock: a context manager; raises ``KankanError`` when not taken within ``timeout``."""
    card_dir(paths, short)  # validates ``short`` before it becomes a file name
    return config.file_lock(paths.kankan_dir / "attachment-locks" / f"{short}.lock", timeout, "card attachment lock")


def sanitize(name: str) -> str:
    """A local file name from Trello's: control characters, surrogates, characters the file system encoding
    cannot represent, path separators, ``..`` and leading dots replaced by ``_``; at most ``MAX_NAME_BYTES``
    bytes in UTF-8 (see ``_truncate``)."""
    name = _CONTROL.sub("_", name)
    name = "".join(char if _encodable(char) else "_" for char in name)
    name = name.replace("/", "_").replace("\\", "_")
    name = name.replace("..", "_")
    stripped = name.lstrip(".")
    name = "_" * (len(name) - len(stripped)) + stripped
    return _truncate(name or "file")


def _encodable(char: str) -> bool:
    try:
        char.encode(sys.getfilesystemencoding())
        return True
    except UnicodeEncodeError:
        return False


def _truncate(name: str) -> str:
    """``name`` cut to ``MAX_NAME_BYTES`` UTF-8 bytes on a character boundary, keeping an extension of at most
    ``_MAX_EXT_BYTES`` bytes."""
    if len(name.encode("utf-8")) <= MAX_NAME_BYTES:
        return name
    stem, dot, ext = name.rpartition(".")
    suffix = dot + ext
    if not stem or len(suffix.encode("utf-8")) > _MAX_EXT_BYTES:
        stem, suffix = name, ""
    budget = MAX_NAME_BYTES - len(suffix.encode("utf-8"))
    return stem.encode("utf-8")[:budget].decode("utf-8", "ignore") + suffix


def download_path(base_url: str, url: str, card_id: str, att_id: str) -> Optional[str]:
    """The API path to download ``url`` from, or None when it is not this attachment's Trello download URL.

    Accepted: ``https://trello.com`` or the exact origin of ``base_url``, no user info, query or fragment, and
    the path ``/1/cards/<card_id>/attachments/<att_id>/download/<one segment>`` (returned still percent-encoded).
    """
    try:
        parts = urllib.parse.urlsplit(url or "")
        has_userinfo = parts.username is not None or parts.password is not None
    except ValueError:
        return None
    origin = _origin(url or "")
    if origin is None or origin not in (_TRELLO_ORIGIN, _origin(base_url)):
        return None
    if has_userinfo or parts.query or parts.fragment:
        return None
    segments = parts.path.split("/")
    if segments[:-1] != ["", "1", "cards", card_id, "attachments", att_id, "download"]:
        return None
    if segments[-1] in ("", ".", ".."):
        return None
    return parts.path


def directories(paths: Paths) -> List[str]:
    """The names under the attachments root (none when it is missing or not a real directory)."""
    try:
        top = _lstat(root(paths))
    except OSError:
        return []
    if top is None or not stat.S_ISDIR(top.st_mode):
        return []
    try:
        return sorted(os.listdir(root(paths)))
    except OSError as err:  # unreadable, or replaced by a non-directory meanwhile
        auditlog.append(paths, "attachments_root_unreadable", path=str(root(paths)), error=_os_message(err))
        return []


def discard(paths: Paths, short: str) -> bool:
    """Delete a card's attachment directory without waiting: False (and a log entry) when the card attachment
    lock is busy, ``short`` is invalid, or the deletion fails. A busy lock means a ``task`` is downloading; it
    deletes the directory itself when its final check finds the card ref gone. A ref deleted after that check
    but before the ``task`` releases the lock leaves the directory behind: ``reconcile --fix`` removes it."""
    if not _valid_short(short):
        auditlog.append(paths, "attachments_discard_invalid", short=str(short))
        return False
    try:
        with card_lock(paths, short, 0):
            return _remove_card_dir(paths, short)
    except KankanError:
        auditlog.append(paths, "attachments_discard_busy", short=short)
    except OSError as err:
        auditlog.append(paths, "attachments_discard_failed", short=short, error=_os_message(err))
    return False


def is_input(att: Attachment, members: Set[str], kankan_id: str) -> bool:
    """Whether the attachment reaches the agents (skills T§8): added by a board member other than kankan's account, or
    a file kankan's own account uploaded (analysis files, plans, review reports)."""
    return att.member_id in members or (att.is_upload and att.member_id == kankan_id)


def entries(project: Project, card: Card, *, members: Optional[Set[str]] = None
            ) -> Tuple[List[Dict[str, Any]], List[Tuple[Dict[str, Any], Attachment, str]]]:
    """One entry per non-dependency attachment of ``card`` (a fresh read), in the card's order, classified, and the
    files still to serve from the cache or download: ``(entry, attachment, api path)``."""
    short_ok = _valid_short(card.short)
    result: List[Dict[str, Any]] = []
    files = []
    kankan_id = notify.kankan_member_id(project)
    for att in card.attachment_items:  # the card's order
        if deps.attachment_short(att.url):
            continue
        if att.is_upload and att.file_name == messages.COST_FILE and att.member_id == kankan_id:
            continue  # card-cost T§7.4: for the user, not for agents
        entry: Dict[str, Any] = {"id": att.id, "name": att.name, "kind": "file" if att.is_upload else "link", "url": att.url}
        if att.is_upload:
            entry.update(mime_type=att.mime_type, bytes=att.bytes)
        result.append(entry)
        if members is None:
            members = notify.input_members(project)
        if not is_input(att, members, kankan_id):
            del entry["url"]
            _set(entry, "not_member", NOT_MEMBER)
        elif not att.is_upload:
            _set(entry, "ok")
        elif not short_ok or not isinstance(att.id, str) or not _ATT_ID.fullmatch(att.id):
            _set(entry, "error", INVALID_ID)
        else:
            api_path = download_path(project.trello.base_url, att.url, card.id, att.id)
            if api_path is None:
                _set(entry, "unexpected_url", UNEXPECTED_URL)
            else:
                files.append((entry, att, api_path))
    return result, files


def max_bytes(project: Project) -> int:
    return int(project.settings.get("attachment_max_bytes"))


def for_task(project: Project, card: Card, still_held: Callable[[], Hold]) -> List[Dict[str, Any]]:
    """The ``attachments`` field of ``kankan task``: one entry per non-dependency attachment, in the card's order.

    Reads the attachments and the board members without a lock (their failures raise), then, under the card
    attachment lock and between two ``still_held()`` checks, serves cached copies, downloads the missing files
    (no download starts after ``DOWNLOAD_BUDGET_SECONDS``) and prunes every copy that is not a file with status
    ``ok``. When ``still_held()`` is not ``Hold.HELD`` it raises ``KankanError(INELIGIBLE)``, deleting the card's
    directory first only for ``Hold.GONE``: with ``Hold.OTHER`` the card may belong to another instance whose ``task``
    returned paths into that directory. Never called under the project lock (workflow T§3.4).
    """
    budget = DOWNLOAD_BUDGET_SECONDS
    deadline = clock.monotonic() + budget
    limit = max_bytes(project)
    short_ok = _valid_short(card.short)
    listed_at = time.time()  # wall clock, comparable with st_mtime: copies published later are not pruned
    listed = project.board.card(card.id, LIVE)  # after ``listed_at``: copies published later are never pruned
    if listed is None:
        raise KankanError(Status.INELIGIBLE, NOT_HELD)  # the card was deleted since the task's read
    result, files = entries(project, listed)
    if short_ok:
        with card_lock(project.paths, card.short, budget + LOCK_MARGIN_SECONDS):
            _require_held(project, card.short, still_held)
            for entry, att, api_path in files:
                _serve(project, card.short, entry, att, api_path, limit, deadline)
            _prune(project, card.short, {e["id"]: Path(e["path"]).name for e in result if "path" in e},
                   {att.id for _, att, _ in files}, listed_at)
            _require_held(project, card.short, still_held)
    return [{key: entry[key] for key in _KEYS if key in entry} for entry in result]


def cached_entries(project: Project, card: Card) -> List[Dict[str, Any]]:
    """The entries of ``for_task`` without downloading or pruning anything (strong-weak T§6.2): a file has its path
    when ``kankan task`` already left a local copy, otherwise the status ``not_downloaded``."""
    result, files = entries(project, card)
    for entry, att, _ in files:
        try:
            final = card_dir(project.paths, card.short) / att.id / sanitize(att.file_name or att.name)
            present = final.is_file() and not final.is_symlink()
        except (KankanError, OSError, ValueError):
            present = False
        if present:
            entry["path"] = str(final)
            _set(entry, "ok")
        else:
            _set(entry, "not_downloaded", NOT_DOWNLOADED)
    return [{key: entry[key] for key in _KEYS if key in entry} for entry in result]


def serve(project: Project, card: Card, wanted: Set[str]) -> List[Dict[str, Any]]:
    """The entries of the attachments ``wanted`` (IDs) of ``card`` (a fresh read), the files among them served from the
    cache or downloaded under the card attachment lock within the download budget, nothing pruned: the attachments a
    forwarded prompt names (workflow T§20.3). Never called under the project lock."""
    deadline = clock.monotonic() + DOWNLOAD_BUDGET_SECONDS
    limit = max_bytes(project)
    result, files = entries(project, card)
    chosen = [entry for entry in result if entry["id"] in wanted]
    todo = [item for item in files if item[0]["id"] in wanted]
    if todo and _valid_short(card.short):
        with card_lock(project.paths, card.short, DOWNLOAD_BUDGET_SECONDS + LOCK_MARGIN_SECONDS):
            for entry, att, api_path in todo:
                _serve(project, card.short, entry, att, api_path, limit, deadline)
    return [{key: entry[key] for key in _KEYS if key in entry} for entry in chosen]


# ---------------------------------------------------------------- internals

def _set(entry: Dict[str, Any], status: str, message: Optional[str] = None) -> None:
    entry["status"] = status
    if message is not None:
        entry["message"] = message


def _too_large(max_bytes: int) -> str:
    return f"larger than attachment_max_bytes ({max_bytes} bytes): not downloaded"


def _os_message(err: OSError) -> str:
    return f"cannot write the local copy: {err.strerror or type(err).__name__}"


def _lstat(path: Path) -> Optional[os.stat_result]:
    try:
        return os.lstat(path)
    except FileNotFoundError:
        return None


def _real_dirs(*dirs: Path) -> bool:
    """True when each of ``dirs`` (outermost first) is missing or a real directory, never a symlink."""
    for path in dirs:
        info = _lstat(path)
        if info is None:
            return True
        if not stat.S_ISDIR(info.st_mode):
            return False
    return True


def _remove(path: Path) -> None:
    """Delete ``path`` without following symlinks: a real directory with ``shutil.rmtree`` (which unlinks the
    symlinks inside it), anything else with ``os.unlink``."""
    info = _lstat(path)
    if info is None:
        return
    if stat.S_ISDIR(info.st_mode):
        shutil.rmtree(path)
    else:
        os.unlink(path)


def _remove_card_dir(paths: Paths, short: str) -> bool:
    if not _real_dirs(root(paths)):
        auditlog.append(paths, "attachments_unsafe_root", path=str(root(paths)))
        return False
    path = card_dir(paths, short)
    if _lstat(path) is not None:
        _remove(path)
        auditlog.append(paths, "attachments_discarded", short=short)
    return True


def _require_held(project: Project, short: str, still_held: Callable[[], Hold]) -> None:
    hold = still_held()
    if hold is Hold.HELD:
        return
    if hold is Hold.GONE:
        try:
            _remove_card_dir(project.paths, short)
        except OSError as err:
            project.log("attachments_discard_failed", short=short, error=_os_message(err))
    raise KankanError(Status.INELIGIBLE, NOT_HELD)


def _serve(project: Project, short: str, entry: Dict[str, Any], att: Attachment, api_path: str, max_bytes: int,
           deadline: float) -> None:
    """Give ``entry`` its cached copy, or download it; failures become the entry's status and are logged."""
    try:
        path = _cached_or_downloaded(project, short, att, api_path, max_bytes, deadline)
        entry["path"] = str(path)
        _set(entry, "ok")
    except _NotServed as err:
        _set(entry, "error", str(err))
    except DownloadTooLarge:
        _set(entry, "too_large", _too_large(max_bytes))
    except KankanError as err:
        _set(entry, "error", err.message)
    except OSError as err:
        _set(entry, "error", _os_message(err))
    except ValueError:  # a name the file system cannot encode (``sanitize`` should have prevented it)
        _set(entry, "error", UNSAFE)
    if entry["status"] != "ok":
        project.log("attachment_not_served", card=short, attachment=att.id, status=entry["status"],
                    error=entry["message"])


class _NotServed(Exception):
    """A file left without a local copy for a reason other than the download itself."""


def _cached_or_downloaded(project: Project, short: str, att: Attachment, api_path: str, max_bytes: int,
                          deadline: float) -> Path:
    card_path = card_dir(project.paths, short)
    att_path = card_path / att.id
    final = att_path / sanitize(att.file_name or att.name)
    if not _real_dirs(root(project.paths), card_path, att_path):
        raise _NotServed(UNSAFE)
    info = _lstat(final)
    if info is not None and not stat.S_ISREG(info.st_mode):
        raise _NotServed(UNSAFE)
    if att.bytes is not None and att.bytes > max_bytes:
        raise DownloadTooLarge()
    if info is not None:
        reusable = info.st_size == att.bytes if att.bytes is not None else info.st_size <= max_bytes
        if reusable:
            return final
    if clock.monotonic() >= deadline:
        raise _NotServed(NOT_YET)
    for path in (root(project.paths), card_path, att_path):
        with contextlib.suppress(FileExistsError):
            os.mkdir(path, 0o700)
    _download(project, api_path, att, att_path, final, max_bytes, deadline)
    return final


def _download(project: Project, api_path: str, att: Attachment, att_path: Path, final: Path, max_bytes: int,
              deadline: float) -> None:
    """Download into ``.<random>.part`` beside ``final`` and rename it over ``final``; the temporary file is
    removed on every failure."""
    tmp: Optional[str]
    fd, tmp = tempfile.mkstemp(dir=str(att_path), prefix=".", suffix=".part")
    try:
        with os.fdopen(fd, "wb") as out:
            size = project.trello.download(api_path, out, max_bytes, deadline)
        if att.bytes is not None and size != att.bytes:
            raise KankanError(Status.TRELLO_ERROR, f"downloaded {size} bytes where Trello reports {att.bytes}")
        os.replace(tmp, final)
        tmp = None
    finally:
        if tmp is not None:
            with contextlib.suppress(OSError):
                os.unlink(tmp)


def _prune(project: Project, short: str, keep: Dict[str, str], served: Set[str], listed_at: float) -> None:
    """Remove from the card's directory every ``<att-id>`` directory not in ``keep`` (attachment id → file name)
    and, inside the kept ones, every entry but the file. Failures are logged, never raised.

    A directory neither in ``keep`` nor ``served`` (handled by this call under the lock) but changed after
    ``listed_at`` (the wall-clock time before this call listed the attachments and members) is left alone: a
    call with a newer listing published that copy and may have returned its path; the next call prunes it if
    it is still stale."""
    card_path = card_dir(project.paths, short)
    try:
        if not _real_dirs(root(project.paths), card_path) or _lstat(card_path) is None:
            return
        names = os.listdir(card_path)
    except OSError as err:
        project.log("attachments_prune_failed", card=short, path=str(card_path), error=_os_message(err))
        return
    for name in names:
        path = card_path / name
        try:
            if name not in keep:
                info = _lstat(path)
                if name not in served and info is not None and info.st_mtime > listed_at:
                    continue
                _remove(path)
                continue
            for child in os.listdir(path):
                if child != keep[name]:
                    _remove(path / child)
        except OSError as err:
            project.log("attachments_prune_failed", card=short, path=str(path), error=_os_message(err))
