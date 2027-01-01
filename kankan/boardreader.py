"""The board reader (operations technical §6): the only caller of ``TrelloClient``'s read methods.

Every read states its freshness (``LIVE`` or ``max_age(seconds)``). Results are kept in a cache shared by the
processes of the project (``<gcd>/kankan/board-cache/``), each with the local time its request was sent; writes
report what they changed (``on_write``), which marks the units a reader could see it through, so no reader is
given the state before kankan's own write as fresh. The marks and the locks live outside the cache directory, so
deleting the cache only loses cached data.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Collection, Dict, List, Optional, Set, Tuple, cast

from kankan.config import atomic_write_json, file_lock
from kankan.errors import KankanError, Status
from kankan.trello import (NESTED_COMMENTS_MAX, Action, ActivityRead, BoardPlugin, Card, Comment, PluginsRead, Read,
                           SettingsRead, Snapshot, TList, TrelloClient, WriteEffect, comment_order, decode_card,
                           decode_comment, decode_snapshot, just_after)

FORMAT = 1
STORE_LOCK = "board-store.lock"
MARKS = "board-marks.json"
CAPABILITIES = "board-capabilities.json"  # the combined reads the board refused (board-reads T§7)
NESTED_COMMENTS = "nested_comments"  # C1 with the card's comments
BOARD_MEMBERSHIPS = "board_memberships"  # B3 with the memberships and the cards' members
BOARD_PLUGIN_DATA = "board_plugin_data"  # B3 with pluginData=true (turbo-mode T§5.2)
CARD_PLUGIN_DATA = "card_plugin_data"  # B3 with card_pluginData=true (trello-power-up T§3.2)
UNSUPPORTED_RETRY = 86400  # retry unsupported Power-Up discovery and card-data permission refusals after a day
CACHE = "board-cache"
REFETCH_LIMIT = 3  # a fetch overtaken by writes this many times in a row is returned as it is
BOARD_PATCH_MAX = 0  # stale cards of a fresh board view: the whole board is read again (board-reads T§5.4)
PRUNE_AGE = 86400  # card and thread files of cards absent from a board read are deleted after a day
LOG_PAGE = 1000  # M7's largest page
LOG_KEEP = 86400  # the comment log keeps a day of comments
FETCH_WAIT_EXTRA = 2.0  # a poller waits for another's fetch at most the client's budget plus this, then fetches
ORIGIN = "origin"  # the horizon of a log started on a board without comments: older than every point
_CARD_ID = re.compile(r"^[0-9a-f]{24}$")


@dataclass(frozen=True)
class Freshness:
    """``age`` None: live, a request sent after the call; otherwise the oldest accepted send time is ``age``
    seconds before the call (``max_age(0)`` is live)."""
    age: Optional[float]

    @property
    def live(self) -> bool:
        return self.age is None or self.age <= 0

    def not_before(self, called_at: float) -> float:
        return called_at if self.live or self.age is None else called_at - self.age  # live when age is None


LIVE = Freshness(None)


def max_age(seconds: float) -> Freshness:
    return Freshness(float(seconds))


def _fresh(fresh: Freshness) -> Freshness:
    """Test switch ``KANKAN_TEST_NO_CACHE=1``: every read live (tests change the fake board directly, which sets no
    write mark); the reader's own tests unset it."""
    return LIVE if os.environ.get("KANKAN_TEST_NO_CACHE") == "1" else fresh


def _unit_path(cache: Path, key: str) -> Path:
    kind, _, ident = key.partition(":")
    if kind == "card":
        return cache / "cards" / f"{ident}.json"
    if kind == "thread":
        return cache / "threads" / f"{ident}.json"
    return cache / f"{kind}.json"


@dataclass
class _Fetched:
    """What one fetch brought: the units to store, and data used in memory without being stored (an incomplete
    thread, a thread's suffix), keyed by the unit it comes from and checked against that unit's mark (board-reads
    T§2.4), and a capability to record as refused once the units are stored, so a reader that sees the refusal
    finds the unit read in its place (§2.2). ``depends`` names, for data kept in memory, the other units whose marks
    it is checked against as well (a card kept from the board view: the board unit)."""
    store: List[Tuple[str, Read]]
    memory: Dict[str, Read] = field(default_factory=dict)
    refuse: Optional[str] = None
    depends: Dict[str, Tuple[str, ...]] = field(default_factory=dict)


def _asked(key: str, asked: Collection[str]) -> bool:
    """``asked`` names keys, or kinds (``card``, ``thread``) for a read whose card ID is known only from its answer."""
    return key in asked or key.partition(":")[0] in asked


def _effect_keys(effect: WriteEffect) -> List[str]:
    """The units through which a reader could see a write (operations T§6)."""
    card = effect.card_id
    if effect.kind == "card":
        return [f"card:{card}"] if card else ["board"]
    if effect.kind == "comment":
        return [f"thread:{card}", "log"]
    if effect.kind == "comment_edit":
        return [f"thread:{card}"]
    if effect.kind == "card_set":
        return ["board"] + ([f"card:{card}"] if card else [])
    return ["board"]


class BoardReader:
    def __init__(self, state_dir: Optional[Path], client: TrelloClient, board_id: Optional[str],
                 wants_plugin_data: Optional[Callable[[], bool]] = None) -> None:
        """``wants_plugin_data`` says whether the board reads should carry the cards' ``pluginData``; it is asked at
        every board read, so it must send no request and take no lock (trello-power-up T§3.4)."""
        self.state_dir: Optional[Path] = Path(state_dir) if state_dir is not None else None
        self.client: TrelloClient = client
        self.board_id: Optional[str] = board_id
        self.wants_plugin_data: Optional[Callable[[], bool]] = wants_plugin_data
        self.on_card_plugin_data_refusal: Optional[Callable[[int], None]] = None

    def card_mark(self, card_id: str) -> Optional[float]:
        return self._marks().get(f"card:{card_id}") if self.state_dir is not None else None

    @classmethod
    def unbound(cls, client: TrelloClient, board_id: Optional[str] = None) -> "BoardReader":
        """A reader without a cache (``kankan init`` before the binding exists, ``kankan destroy``): every read live,
        nothing stored or marked; ``board_id`` is the board found by ``board_info``, when known."""
        return cls(None, client, board_id)

    @property
    def _bound_board_id(self) -> str:
        """The board's ID, for the reads of the whole board: a reader without one never makes them."""
        if self.board_id is None:
            raise KankanError(Status.INTERNAL_ERROR, "the board reader is not bound to a board")
        return self.board_id

    # ------------------------------------------------------------------ files
    @property
    def _cache(self) -> Path:
        if self.state_dir is None:  # only a reader with a state directory has a cache
            raise KankanError(Status.INTERNAL_ERROR, "the board reader has no cache")
        return self.state_dir / CACHE

    def _ensure_cache(self) -> None:
        self._cache.mkdir(mode=0o700, parents=True, exist_ok=True)

    def _load(self, key: str) -> Optional[Read]:
        if self.state_dir is None:
            return None
        try:
            with open(_unit_path(self._cache, key)) as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict) or data.get("format") != FORMAT or data.get("board_id") != self.board_id \
                or not isinstance(data.get("sent_at"), (int, float)):
            return None
        date = data.get("response_date")
        try:
            response_date = datetime.fromisoformat(date) if isinstance(date, str) else None
        except ValueError:
            response_date = None
        return Read(data.get("payload"), float(data["sent_at"]), response_date,
                    card_plugin_data=data.get("card_plugin_data") is True)

    def _marks(self) -> Dict[str, float]:
        if self.state_dir is None:
            return {}
        try:
            with open(self.state_dir / MARKS) as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict) or data.get("format") != FORMAT or data.get("board_id") != self.board_id:
            return {}
        marks = data.get("marks")
        return {k: float(v) for k, v in marks.items() if isinstance(v, (int, float))} if isinstance(marks, dict) else {}

    def _store(self, key: str, read: Read) -> bool:
        """``_store_all`` of one unit: False when its mark rejects the result."""
        return key not in self._store_all([(key, read)])

    def _store_all(self, reads: List[Tuple[str, Read]]) -> Set[str]:
        """Store several units under one acquisition of the store lock, where marks are written. Newest wins: a
        result replaces the stored one only when it was sent later (and is then skipped, not rejected). Returns the
        keys whose mark rejects the result, sent before a write to the unit; those are not stored."""
        if self.state_dir is None:
            return set()
        rejected: Set[str] = set()
        with file_lock(self.state_dir / STORE_LOCK, what="board cache store lock"):
            marks = self._marks()
            for key, read in reads:
                if read.sent_at <= marks.get(key, float("-inf")):
                    rejected.add(key)
                    continue
                stored = self._load(key)
                if stored is not None and stored.sent_at >= read.sent_at:
                    continue
                document = {"format": FORMAT, "board_id": self.board_id, "sent_at": read.sent_at,
                            "response_date": read.response_date.isoformat() if read.response_date else None,
                            "payload": read.payload}
                if read.card_plugin_data:
                    document["card_plugin_data"] = True
                for _ in range(2):  # the cache directory may be deleted meanwhile: harmless, write it again
                    try:
                        self._ensure_cache()
                        path = _unit_path(self._cache, key)
                        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                        _write_cache_file(path, document)
                        break
                    except FileNotFoundError:
                        continue
        return rejected

    # ------------------------------------------------------------------ capabilities (board-reads T§7)
    def _capable(self, name: str) -> bool:
        """Whether a bound reader may send the combined read ``name``: not once the board refused it. An unbound
        reader never sends one."""
        if self.state_dir is None:
            return False
        try:
            with open(self.state_dir / CAPABILITIES) as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return True
        if not (isinstance(data, dict) and data.get("format") == FORMAT and data.get("board_id") == self.board_id
                and isinstance(data.get(name), dict)):
            return True
        refusal = data[name]
        # Older records lack an HTTP status. Probe them again to recover from old permission refusals.
        if name == CARD_PLUGIN_DATA and refusal.get("status") in (None, 401, 403):
            refused_at = refusal.get("refused_at")
            if isinstance(refused_at, (int, float)) and 0 <= time.time() - refused_at >= UNSUPPORTED_RETRY:
                return True
        return False

    def _refuse(self, name: str, status: Optional[int] = None) -> None:
        """Record that the board refused the combined read ``name``, for every process of the project."""
        if self.state_dir is None:
            return
        with file_lock(self.state_dir / STORE_LOCK, what="board cache store lock"):
            path = self.state_dir / CAPABILITIES
            try:
                with open(path) as handle:
                    data = json.load(handle)
            except (OSError, ValueError):
                data = None
            if not isinstance(data, dict) or data.get("format") != FORMAT or data.get("board_id") != self.board_id:
                data = {"format": FORMAT, "board_id": self.board_id}
            data[name] = {"refused_at": time.time()}
            if status is not None:
                data[name]["status"] = status
            self.state_dir.mkdir(parents=True, exist_ok=True)
            atomic_write_json(path, data, sort_keys=False)
        if name == CARD_PLUGIN_DATA and status is not None and self.on_card_plugin_data_refusal is not None:
            try:
                self.on_card_plugin_data_refusal(status)
            except OSError:
                logging.getLogger(__name__).warning("Could not log Trello card plugin data refusal (HTTP %s)", status)

    # ------------------------------------------------------------------ marks
    def on_write(self, effect: WriteEffect) -> None:
        """The client's write hook: mark the units of ``effect`` with the time the write returned."""
        if self.state_dir is None:
            return
        now = time.time()
        with file_lock(self.state_dir / STORE_LOCK, what="board cache store lock"):
            marks = self._marks()
            for key in _effect_keys(effect):
                marks[key] = max(now, marks.get(key, now))
            # without fsync: marks matter only while processes run, and a crash of the machine ends them all
            self.state_dir.mkdir(parents=True, exist_ok=True)
            _write_cache_file(self.state_dir / MARKS, {"format": FORMAT, "board_id": self.board_id, "marks": marks})

    # ------------------------------------------------------------------ reads
    def invalidate_reset(self, card_id: str) -> None:
        """Invalidate the card, its thread, and the incremental board comment log after reset."""
        if self.state_dir is None:
            return
        with file_lock(self.state_dir / STORE_LOCK, what="board cache store lock"):
            now = time.time()
            marks = self._marks()
            for key in ("board", "log", "reset-log", f"card:{card_id}", f"thread:{card_id}"):
                marks[key] = max(now, marks.get(key, now))
            self.state_dir.mkdir(parents=True, exist_ok=True)
            _write_cache_file(self.state_dir / MARKS, {"format": FORMAT, "board_id": self.board_id, "marks": marks})

    def _usable(self, read: Optional[Read], key: str, not_before: float, marks: Dict[str, float]) -> bool:
        return read is not None and read.sent_at >= not_before and read.sent_at > marks.get(key, float("-inf"))

    def _read(self, key: str, fresh: Freshness, fetch: Callable[[], Read]) -> Read:
        """One unit read by a request that fills only that unit (``_read_units``)."""
        return self._read_units([key], fresh, _lock_kind(key), lambda: _Fetched([(key, fetch())]))[key]

    def _cached_units(self, asked: Collection[str], not_before: float) -> Optional[Dict[str, Read]]:
        """The asked units from the cache when each satisfies ``not_before`` and its mark, else None."""
        marks = self._marks()
        found = {}
        for key in asked:
            cached = self._load(key)
            if cached is None or not self._usable(cached, key, not_before, marks):
                return None
            found[key] = cached
        return found

    def _read_units(self, asked: Collection[str], fresh: Freshness, lock: str, fetch: Callable[[], _Fetched],
                    cached: Optional[Callable[[float], Optional[Dict[str, Read]]]] = None) -> Dict[str, Read]:
        """The asked units (keys): from the cache when every one satisfies ``fresh`` and its mark, otherwise fetched
        under the fetch lock of the request sent (``lock``: cards, threads, board, members or log), so that a process
        waiting for another's fetch finds its result in the cache (board-reads T§2.4). Returns the units fetched and
        not rejected, the data kept in memory under its unit's key when that unit was not stored; a fetch overtaken by
        a write to an asked unit is fetched again, so a result predating a write is returned only to a read called
        before that write (operations T§6). ``cached`` finds the asked units in the cache by the caller's rules
        (default: each asked unit's own file)."""
        called_at = time.time()
        not_before = fresh.not_before(called_at)
        if self.state_dir is None or fresh.live:
            return self._fetch_units(asked, fetch)
        find = cached or (lambda at: self._cached_units(asked, at))
        found = find(not_before)
        if found is not None:
            return found
        try:
            with file_lock(self.state_dir / f"board-{lock}.fetch.lock",
                           timeout=getattr(self.client, "budget", 15.0) + FETCH_WAIT_EXTRA, what="board fetch lock"):
                found = find(not_before)  # another process may have fetched while this one waited
                if found is not None:
                    return found
                return self._fetch_units(asked, fetch)
        except KankanError as err:
            if err.message.startswith("timed out waiting for the board fetch lock"):
                return self._fetch_units(asked, fetch)  # the other fetch is stuck: one more request than needed
            raise

    def _fetch_units(self, asked: Collection[str], fetch: Callable[[], _Fetched]) -> Dict[str, Read]:
        """Fetch until no asked unit is overtaken by a write; a unit not asked for that is overtaken is only left out
        (board-reads T§2.4). Data kept in memory is checked against its unit's mark, and the marks of the units it
        depends on, with its own send time."""
        for _ in range(REFETCH_LIMIT + 1):
            fetched = fetch()
            rejected = self._store_all(fetched.store)
            if fetched.refuse is not None:
                self._refuse(fetched.refuse)
            if fetched.memory:
                marks = self._marks()
                rejected |= {k for k, read in fetched.memory.items()
                             if any(read.sent_at <= marks.get(unit, float("-inf"))
                                    for unit in (k, *fetched.depends.get(k, ())))}
            if not any(_asked(key, asked) for key in rejected):
                units = dict(fetched.memory)
                units.update(fetched.store)
                return {k: read for k, read in units.items() if k not in rejected}
        raise KankanError(Status.TRELLO_ERROR, f"the board changed during every read of {', '.join(sorted(asked))}; "
                                               f"try again")

    # ------------------------------------------------------------------ the card read (board-reads T§2)
    def _card_fetch(self, id_or_short: str, *, whole_thread: bool = False, after: Optional[str] = None,
                    thread_only: bool = False) -> _Fetched:
        """One C1, with the card's comments nested while the board allows it, split into the card unit and the
        thread unit (board-reads T§2.3). The thread is stored when the nested page holds it whole, or, with
        ``whole_thread``, after reading the rest with M2 (§2.5). With ``after`` (a date, ``""`` for the start), a
        thread that is not stored is kept in memory from ``after`` on, read on with M2 when the nested page does not
        reach back to it (§6.3). A refusal is recorded and leaves the thread out. With ``thread_only`` (the caller
        needs the comments alone) a refusal by 400 is not read again plainly: M2 answers instead, and the refusal is
        recorded once it did, and an answer without the comments is followed by M2 as well; once the board refused,
        M2 alone is sent. All happen under the caller's fetch lock, so a process waiting for it finds the thread or the
        refusal (§2.2)."""
        nested = self._capable(NESTED_COMMENTS)
        if thread_only and not nested:
            return self._comments_fetch(id_or_short, after)  # refused meanwhile, by another process
        read = self.client.read_card(id_or_short, comments=nested, retry=not thread_only)
        if read.refused and read.payload is None:
            fetched = self._comments_fetch(id_or_short, after)  # a deleted card raises M2's 404: nothing recorded
            fetched.refuse = NESTED_COMMENTS
            return fetched
        payload = read.payload
        if not isinstance(payload, dict):  # gone: a short link that names no card is not stored
            return _Fetched([(f"card:{id_or_short}", read)] if _CARD_ID.match(id_or_short) else [])
        card_id = str(payload.get("id") or id_or_short)
        if read.refused and thread_only:  # answered without the comments: M2 under the same lock (review 2)
            fetched = self._comments_fetch(id_or_short, after)  # the key the caller asked for
            fetched.store.insert(0, (f"card:{card_id}", read))
            fetched.refuse = NESTED_COMMENTS
            return fetched
        if read.refused:
            self._refuse(NESTED_COMMENTS)
        actions = payload.get("actions")
        if not nested or read.refused or not isinstance(actions, list):
            return _Fetched([(f"card:{card_id}", read)])
        card = Read({k: v for k, v in payload.items() if k != "actions"}, read.sent_at, read.response_date)
        comments = sorted((a for a in actions if a.get("type", "commentCard") == "commentCard"), key=comment_order)
        fetched = _Fetched([(f"card:{card_id}", card)])
        thread_key = f"thread:{card_id}"
        # the merged thread carries the card read's send time, the earlier request (§2.5)
        if len(actions) < NESTED_COMMENTS_MAX:
            fetched.store.append((thread_key, Read(comments, read.sent_at, read.response_date)))
        elif whole_thread:
            older = self.client.read_comments(card_id, before=just_after(min(a["date"] for a in actions))).payload
            fetched.store.append((thread_key, Read(_merged(comments, older), read.sent_at, read.response_date)))
        elif after is not None:
            oldest = min(a["date"] for a in actions)
            if not after or oldest > after:  # only the comments between ``after`` and the nested page (§6.3)
                comments = _merged(comments, self.client.read_comments(card_id, after or None,
                                                                       before=just_after(oldest)).payload)
            fetched.memory[thread_key] = Read([a for a in comments if a["date"] > after], read.sent_at,
                                              read.response_date)
        return fetched

    def _comments_fetch(self, card_id: str, after: Optional[str]) -> _Fetched:
        """M2 for a read of the comments alone: the whole thread, stored, or with ``after`` the comments from
        ``after`` on, kept in memory (board-reads T§6.3)."""
        key = f"thread:{card_id}"
        if after is None:
            return _Fetched([(key, self.client.read_comments(card_id))])
        return _Fetched([], {key: self.client.read_comments(card_id, after or None)})

    # ------------------------------------------------------------------ board view (operations T§6)
    def card_plugin_data_available(self) -> bool:
        return self._capable(CARD_PLUGIN_DATA)

    def _wants_card_plugin_data(self) -> bool:
        """Whether board reads carry the cards' ``pluginData``: a bound reader asked for it, on a board that has not
        refused it."""
        return self.wants_plugin_data is not None and self.card_plugin_data_available() and self.wants_plugin_data()

    def _fetch_board(self, members_only: bool = False) -> _Fetched:
        """B3, with the memberships and the cards' members while the board allows it, and ``pluginData=true`` while
        the board allows it (board-reads T§5.2, turbo-mode T§5.2): the board unit, and the members unit from the same
        request. It also asks for the cards' ``pluginData`` when ``wants_plugin_data`` says so (trello-power-up
        T§3.2), never with ``members_only``. With ``members_only`` a refusal of memberships by 400 is not read again
        plainly: B6 answers instead, and the refusal is recorded once it did; an answer without the memberships is
        followed by B6 as well; once the board refused memberships, B6 alone is sent. All happen under the caller's
        board fetch lock, so a process waiting for it finds the members."""
        members = self._capable(BOARD_MEMBERSHIPS)
        plugin_data = self._capable(BOARD_PLUGIN_DATA)
        if members_only and not members:  # refused meanwhile, by another process
            return _Fetched([("members", self.client.read_members(self._bound_board_id))])
        read = self.client.read_board(self._bound_board_id, members=members, retry=not members_only,
                                      plugin_data=plugin_data,
                                      card_plugin_data=not members_only and self._wants_card_plugin_data())
        if read.plugin_data_refused:
            self._refuse(BOARD_PLUGIN_DATA)
        if read.card_plugin_data_refused:
            self._refuse(CARD_PLUGIN_DATA, read.card_plugin_data_refusal_status)
        if read.refused and read.payload is None:
            return _Fetched([("members", self.client.read_members(self._bound_board_id))], refuse=BOARD_MEMBERSHIPS)
        fetched = _Fetched([("board", read)])
        if read.refused and members_only:  # answered without the memberships: B6 under the same lock (review 2)
            fetched.store.append(("members", self.client.read_members(self._bound_board_id)))
            fetched.refuse = BOARD_MEMBERSHIPS
        elif read.refused:
            self._refuse(BOARD_MEMBERSHIPS)
        if self.state_dir is not None:
            self._prune(read.payload)
        memberships = read.payload.get("memberships") if isinstance(read.payload, dict) else None
        if members and not read.refused and isinstance(memberships, list):
            fetched.store.append(("members", Read(memberships, read.sent_at, read.response_date)))
        return fetched

    def _board(self, fresh: Freshness) -> Read:
        """The board unit; a cached one read without the cards' ``pluginData`` is a miss for a reader that wants it."""
        def cached(not_before: float) -> Optional[Dict[str, Read]]:
            found = self._cached_units(["board"], not_before)
            if found is not None and not found["board"].card_plugin_data and self._wants_card_plugin_data():
                return None
            return found
        return self._read_units(["board"], fresh, "board", self._fetch_board, cached)["board"]

    # ------------------------------------------------------------------ Power-Ups (trello-power-up T§3.3)
    def _fetch_plugins(self) -> Read:
        """B10, or the stored refusal while it is younger than ``UNSUPPORTED_RETRY``: checked here so that a live
        read does not repeat the refused request either."""
        sent_at = time.time()
        stored = self._load("plugins")
        kept = stored.payload if stored is not None else None
        checked_at = kept.get("checked_at") if isinstance(kept, dict) else None
        if (isinstance(kept, dict) and kept.get("unsupported") is True
                and isinstance(checked_at, (int, float)) and not isinstance(checked_at, bool)
                and 0 <= checked_at <= sent_at and sent_at - checked_at < UNSUPPORTED_RETRY):
            return Read({"unsupported": True, "checked_at": checked_at, "plugins": []}, sent_at)
        read = self.client.read_board_plugins(self._bound_board_id)
        return Read({"unsupported": read.refused, "checked_at": sent_at, "plugins": read.payload}, read.sent_at,
                    read.response_date)

    def board_plugins(self, fresh: Freshness) -> PluginsRead:
        """The Power-Ups enabled on the board; ``refused`` when Trello does not give them."""
        def cached(not_before: float) -> Optional[Dict[str, Read]]:
            found = self._cached_units(["plugins"], not_before)
            payload = found["plugins"].payload if found else None
            if isinstance(payload, dict) and isinstance(payload.get("plugins"), list) \
                    and isinstance(payload.get("unsupported"), bool):
                return found
            return None

        unit = self._read_units(["plugins"], _fresh(fresh), "plugins",
                                lambda: _Fetched([("plugins", self._fetch_plugins())]), cached)["plugins"].payload
        return PluginsRead([_board_plugin(entry) for entry in unit["plugins"] if isinstance(entry, dict)],
                           bool(unit["unsupported"]))

    def _prune(self, payload: Any) -> None:
        state_dir = self.state_dir
        if state_dir is None:  # called only for a reader with a state directory
            return
        present = {c.get("id") for c in (payload or {}).get("cards", []) if isinstance(c, dict)}
        limit = time.time() - PRUNE_AGE
        for sub in ("cards", "threads"):
            directory = self._cache / sub
            try:
                entries = list(directory.iterdir())
            except OSError:
                continue
            for path in entries:
                if path.stem in present:
                    continue
                try:
                    with file_lock(state_dir / STORE_LOCK, what="board cache store lock"):
                        if path.stat().st_mtime < limit:  # checked under the lock: never a file just replaced
                            path.unlink()
                except OSError:
                    pass

    @staticmethod
    def _nested_card(payload: dict[str, Any], card_id: str) -> Optional[dict[str, Any]]:
        """A card of a board read with its checklists (the board read gives them in a top-level array)."""
        raw = next((c for c in payload.get("cards", []) if isinstance(c, dict) and c.get("id") == card_id), None)
        if raw is None:
            return None
        return dict(raw, checklists=[c for c in payload.get("checklists", []) if c.get("idCard") == card_id])

    def snapshot(self, fresh: Freshness) -> Snapshot:
        """The board unit with each card replaced by its card unit when fresher; a view whose cards fall short of
        ``fresh`` or of their marks is read again whole (``BOARD_PATCH_MAX`` 0, board-reads T§5.4), and patched card
        by card only when a write overtakes that second read."""
        fresh = _fresh(fresh)
        called_at = time.time()
        not_before = fresh.not_before(called_at)
        board = self._board(fresh)
        for attempt in range(2):
            marks = self._marks()
            snap = decode_snapshot(board.payload, board.response_date, self.board_id, board.sent_at,
                                   board.card_plugin_data)
            dates = [board.response_date]
            stale = []
            for card_id in list(snap.cards):
                key = f"card:{card_id}"
                unit = self._load(key)
                part = unit if unit is not None and unit.sent_at > board.sent_at else board
                if part.sent_at < not_before or part.sent_at <= marks.get(key, float("-inf")):
                    stale.append(card_id)  # freshness first: a stale unit never removes a card
                    continue
                if part is unit:
                    dates.append(unit.response_date)
                    self._apply(snap, card_id, decode_card(unit.payload, unit.sent_at))
            if not stale:
                snap.response_date = _oldest(dates)
                return snap
            if len(stale) <= BOARD_PATCH_MAX or attempt == 1:
                for card_id in stale:
                    read = self._card_read(card_id)
                    dates.append(read.response_date)
                    self._apply(snap, card_id, decode_card(read.payload, read.sent_at))
                snap.response_date = _oldest(dates)
                return snap
            board = self._board(LIVE)
        raise AssertionError("unreachable")

    def _apply(self, snap: Snapshot, card_id: str, card: Optional[Card]) -> None:
        """A fresher card replaces the board's, keeping the board's ``pluginData``, which a card read does not bring;
        one archived, deleted or on another board leaves the view."""
        if card is None or card.closed or card.board_id != self.board_id:
            snap.cards.pop(card_id, None)
        else:
            replaced = snap.cards.get(card_id)
            if replaced is not None and not card.plugin_data:
                card.plugin_data = list(replaced.plugin_data)
            snap.cards[card_id] = card

    def _card_read(self, card_id: str, fresh: Freshness = LIVE) -> Read:
        """The card from the cache (``_cached_card``), else fetched by C1 under the cards fetch lock; the same
        request fills the thread unit when the board nests the comments (board-reads T§2.3)."""
        key = f"card:{card_id}"

        def cached(not_before: float) -> Optional[Dict[str, Read]]:
            read = self._cached_card(card_id, not_before)
            return {key: read} if read is not None else None
        return self._read_units([key], fresh, "cards", lambda: self._card_fetch(card_id), cached)[key]

    def _cached_card(self, card_id: str, not_before: float) -> Optional[Read]:
        """The card from the fresher of the card unit and the board unit when they satisfy ``not_before`` and the
        card's mark (a payload of None: deleted), else None; a newer board read without an open cached card needs
        C1."""
        kept = self._kept_card(card_id, not_before)
        return kept[0] if kept is not None else None

    def _kept_card(self, card_id: str, not_before: float) -> Optional[Tuple[Read, bool]]:
        """``_cached_card`` with whether the card came from the board unit (then it depends on the board's mark)."""
        key = f"card:{card_id}"
        marks = self._marks()
        unit = self._load(key)
        board = self._load("board")
        nested = self._nested_card(board.payload, card_id) if board is not None and \
            isinstance(board.payload, dict) else None
        board_newer = board is not None and (unit is None or board.sent_at > unit.sent_at)
        if board is not None and nested is not None and board_newer and self._usable(board, key, not_before, marks) \
                and self._usable(board, "board", not_before, marks):
            return Read(nested, board.sent_at, board.response_date), True
        contradicted = board_newer and nested is None and unit is not None and _open_here(unit, self.board_id)
        if not contradicted and unit is not None and self._usable(unit, key, not_before, marks):
            return unit, False
        return None

    def card(self, card_id: str, fresh: Freshness) -> Optional[Card]:
        """One card (``None`` when deleted, a closed card when archived), from the fresher of its card unit and the
        board unit when they satisfy ``fresh`` and the card's mark, otherwise read (C1, which also fills the thread
        unit). A short link reads live."""
        if not _CARD_ID.match(card_id or ""):
            if self.state_dir is not None:
                return self._card_by_short(card_id)[0]
            read = self.client.read_card(card_id)
        else:
            read = self._card_read(card_id, _fresh(fresh))
        return decode_card(read.payload, read.sent_at)

    def _card_by_short(self, short: str, whole_thread: bool = False) -> Tuple[Optional[Card], Optional[List[Comment]]]:
        """A short link read live: the card, and its thread when the same request brought it whole."""
        asked = ["card", "thread"] if whole_thread else ["card"]
        units = self._fetch_units(asked, lambda: self._card_fetch(short, whole_thread=whole_thread))
        card_read = next((read for key, read in units.items() if key.startswith("card:")), None)
        card = decode_card(card_read.payload, card_read.sent_at) if card_read is not None else None
        thread = next((read for key, read in units.items() if key.startswith("thread:")), None)
        return card, [decode_comment(raw) for raw in thread.payload] if thread is not None else None

    def list_info(self, list_id: str, fresh: Freshness) -> Optional[TList]:
        """A list from the board view (``closed`` set when archived); None when the board read lacks it (deleted)."""
        return self.snapshot(fresh).lists.get(list_id)

    def settings_cards(self, list_id: str, fresh: Freshness) -> SettingsRead:
        """The open cards of ``list_id`` with their checklists, from the board view, with the view's response date."""
        snap = self.snapshot(fresh)
        info = snap.lists.get(list_id)
        if info is None or info.closed:
            return SettingsRead([], None, False)
        cards = sorted((c for c in snap.cards.values() if c.list_id == list_id), key=lambda c: c.pos)
        return SettingsRead(cards, snap.response_date, True)

    # ------------------------------------------------------------------ threads, members, immutable (operations T§6)
    def _m2_thread(self, card_id: str, fresh: Freshness) -> List[Comment]:
        key = f"thread:{card_id}"
        read = self._read_units([key], fresh, "threads", lambda: _Fetched([(key, self.client.read_comments(card_id))]))
        return [decode_comment(raw) for raw in read[key].payload]

    def live_comment_inventory(self, card_id: str) -> List[Comment]:
        """Read the complete paginated action list for a reset cleanup."""
        return self._m2_thread(card_id, LIVE)

    def thread(self, card_id: str, fresh: Freshness) -> List[Comment]:
        """Every comment of the card, oldest first by date: from the thread unit, otherwise read with the card (C1
        with the nested comments, which also fills the card unit), or with M2 alone once the board refused that
        (board-reads T§3). A deleted card raises M2's error (404) on either path, as before (F§2.5)."""
        fresh = _fresh(fresh)
        key = f"thread:{card_id}"
        if self._capable(NESTED_COMMENTS):
            units = self._read_units([key], fresh, "cards",
                                     lambda: self._card_fetch(card_id, whole_thread=True, thread_only=True))
            if key in units:
                return [decode_comment(raw) for raw in units[key].payload]
            card = units.get(f"card:{card_id}")
            if card is not None and card.payload is None:
                raise _gone(card_id)
            fresh = LIVE  # refused just now by an answer without comments: read after the call
        return self._m2_thread(card_id, fresh)

    def card_thread(self, card_id: str, fresh: Freshness) -> Tuple[Optional[Card], List[Comment]]:
        """The card and every comment, oldest first (board-reads T§3): both from the cache when each satisfies
        ``fresh`` and its mark, otherwise both from one C1 with the nested comments; never a cached unit combined with
        a fetched one, except after the board refused that read (then the card's read, and M2 for its comments). A
        deleted card is ``(None, [])``. A short link reads live."""
        if not _CARD_ID.match(card_id or ""):
            if self.state_dir is None:
                read = self.client.read_card(card_id)
                card = decode_card(read.payload, read.sent_at)
                return (card, self.thread(card.id, LIVE)) if card is not None else (None, [])
            card, comments = self._card_by_short(card_id, whole_thread=True)
            if card is None:
                return None, []
            return card, comments if comments is not None else self._m2_thread(card.id, LIVE)
        fresh = _fresh(fresh)
        if not self._capable(NESTED_COMMENTS):
            card = self.card(card_id, fresh)
            return (card, self.thread(card_id, fresh)) if card is not None else (None, [])
        card_key, thread_key = f"card:{card_id}", f"thread:{card_id}"

        def cached(not_before: float) -> Optional[Dict[str, Read]]:
            card = self._cached_card(card_id, not_before)
            if card is None or card.payload is None:
                return {card_key: card} if card is not None else None  # a deleted card has no thread
            thread = self._load(thread_key)
            if thread is None or not self._usable(thread, thread_key, not_before, self._marks()):
                return None
            return {card_key: card, thread_key: thread}
        not_before = fresh.not_before(time.time())

        def fetch() -> _Fetched:
            """The nested C1 for both units. When the board refuses it, a usable cached unit stands in for the one
            the refused read did not bring (§3's fallback), so a first refusal costs one request more than the
            separate reads: with the card kept, the comments are read as for ``thread`` (no plain retry, M2 under
            this lock); with the thread kept, the plain retry brings the card (review 3)."""
            kept = self._kept_card(card_id, not_before)
            if kept is not None and kept[0].payload is not None:
                try:
                    fetched = self._card_fetch(card_id, whole_thread=True, thread_only=True)
                except KankanError as err:
                    if (err.data or {}).get("status") != 404:
                        raise
                    return _Fetched([(card_key, self.client.read_card(card_id))])  # M2 found it gone: plain C1
                if card_key not in fetched.memory and all(key != card_key for key, _ in fetched.store):
                    # checked again with every mark it depends on (the board unit's too) once M2 is in, and by
                    # _fetch_units when the result is accepted (review 3); a write that overtook it: a plain C1,
                    # stored as the card unit like any other read of it
                    kept_card, from_board = kept
                    again = self._cached_card(card_id, not_before)
                    if again is not None and again.sent_at == kept_card.sent_at:
                        fetched.memory[card_key] = kept_card
                        if from_board:
                            fetched.depends[card_key] = ("board",)
                    else:
                        fetched.store.append((card_key, self.client.read_card(card_id)))
                return fetched
            fetched = self._card_fetch(card_id, whole_thread=True)
            if fetched.refuse is not None or not self._capable(NESTED_COMMENTS):
                kept_thread = self._load(thread_key)
                if all(key != thread_key for key, _ in fetched.store) \
                        and self._usable(kept_thread, thread_key, not_before, self._marks()):
                    fetched.memory[thread_key] = cast(Read, kept_thread)
            return fetched
        units = self._read_units([card_key, thread_key], fresh, "cards", fetch, cached)
        card_read = units.get(card_key)
        card = decode_card(card_read.payload, card_read.sent_at) if card_read is not None else None
        if card is None:
            return None, []
        if thread_key in units:
            return card, [decode_comment(raw) for raw in units[thread_key].payload]
        return card, self._m2_thread(card_id, LIVE)  # refused just now (§3's fallback)

    def members(self, fresh: Freshness) -> List[Tuple[str, str, str]]:
        """(member id, username, member type) of the board's members: from the members unit, else from the board
        unit's memberships, else from a board read that fills both (board-reads T§5.3); B6 for an unbound reader and
        once the board refused the combined read. A board unit stored without memberships is a miss here."""
        fresh = _fresh(fresh)
        read: Optional[Read] = None
        if self._capable(BOARD_MEMBERSHIPS):
            def cached(not_before: float) -> Optional[Dict[str, Read]]:
                marks = self._marks()
                kept = self._load("members")
                if kept is not None and self._usable(kept, "members", not_before, marks):
                    return {"members": kept}
                board = self._load("board")
                if board is not None and self._usable(board, "board", not_before, marks) \
                        and self._usable(board, "members", not_before, marks) \
                        and isinstance(board.payload, dict) and isinstance(board.payload.get("memberships"), list):
                    return {"members": Read(board.payload["memberships"], board.sent_at, board.response_date)}
                return None
            units = self._read_units(["members"], fresh, "board", lambda: self._fetch_board(members_only=True), cached)
            read = units.get("members")
            fresh = LIVE if read is None else fresh  # refused just now by an answer without memberships
        if read is None:
            read = self._read("members", fresh, lambda: self.client.read_members(self._bound_board_id))
        return [(m["idMember"], (m.get("member") or {}).get("username", ""), m.get("memberType", ""))
                for m in read.payload]

    def admins(self, fresh: Freshness) -> List[Tuple[str, str]]:
        return [(i, u) for i, u, kind in self.members(fresh) if kind == "admin"]

    def _token_key(self) -> str:
        return hashlib.sha256(self.client._auth.encode()).hexdigest()[:24]

    def _immutable(self) -> Dict[str, Any]:
        read = self._load("immutable")
        return read.payload if read is not None and isinstance(read.payload, dict) else {}

    def _remember(self, section: str, key: str, value: Any) -> None:
        if self.state_dir is None:
            return
        with file_lock(self.state_dir / STORE_LOCK, what="board cache store lock"):
            data = self._immutable()
            data.setdefault(section, {})[key] = value
            self._ensure_cache()
            atomic_write_json(_unit_path(self._cache, "immutable"), {"format": FORMAT, "board_id": self.board_id,
                                                                     "sent_at": time.time(), "response_date": None,
                                                                     "payload": data}, sort_keys=False)

    def me(self, fresh: Freshness) -> Dict[str, Any]:
        """The token's member, kept per credentials; ``LIVE`` always asks Trello (revoked credentials fail)."""
        key = self._token_key()
        if not _fresh(fresh).live:
            kept = self._immutable().get("me", {}).get(key)
            if isinstance(kept, dict):
                return kept
        member = cast(dict[str, Any], self.client.read_me().payload)
        self._remember("me", key, member)
        return member

    def card_creator(self, card_id: str) -> Optional[Tuple[str, str]]:
        """(member id, username) of the card's creator, kept forever once known."""
        kept = self._immutable().get("creators", {}).get(card_id)
        if isinstance(kept, list) and len(kept) == 2:
            return tuple(kept)
        creator = self.client.card_creator(card_id)
        if creator is not None:
            self._remember("creators", card_id, list(creator))
        return creator

    # ------------------------------------------------------------------ always live, never stored
    def member_history(self, card_id: str) -> List[str]:
        """Member IDs the card's member actions name (workflow T§20.1)."""
        return self.client.card_member_history(card_id)

    def check_item_actions(self, card_id: str, limit: int = 50) -> List[Action]:
        """The card's check-item state changes, newest first (workflow technical §15.6): read live, never stored."""
        return self.client.check_item_actions(card_id, limit)

    def check_item_history(self, card_id: str, since: str) -> List[Action]:
        """Every check-item state change of the card from ``since`` (inclusive), newest first, in pages
        (setting-confirmation T§1): read live, never stored."""
        return self.client.check_item_history(card_id, since)

    def board_activity(self, since: Optional[str], limit: int = 1000) -> ActivityRead:
        """The board's check-item state changes and comments after ``since``, newest first (fast-poll T§2): read
        live, never stored, and unrelated to the comment log's unit and cursor."""
        return self.client.read_board_activity(self._bound_board_id, since, limit)

    def board_user_activity(self, since: Optional[str], limit: int = 1000) -> ActivityRead:
        """All actions of the board after ``since``, newest first (turbo-mode T§5.1): read live, never stored."""
        return self.client.read_board_user_activity(self._bound_board_id, since, limit)

    def list_move_actions(self, card_id: str, limit: int = 50) -> List[Action]:
        """The card's moves between lists, newest first (operations technical §5.1): read live, never stored."""
        return self.client.list_move_actions(card_id, limit)

    def list_move_history(self, card_id: str, page: int = 1000) -> List[Action]:
        """Every move of the card between lists, newest first, in pages (Inspector T§3): read live, never stored."""
        return self.client.list_move_history(card_id, page)

    def card_creations_since(self, since: str) -> List[Tuple[str, str, Optional[str]]]:
        """(card ID, member ID, original list ID) of the board's card creations after ``since``: read live, never
        stored."""
        return self.client.card_creations_since(self._bound_board_id, since)

    def closed_cards(self, *, limit: int = 1000) -> List[Card]:
        return self.client.closed_cards(self._bound_board_id, limit=limit)

    def board_payload(self) -> Any:
        return self.client.board_payload(self._bound_board_id)

    def card_place(self, card_id: str) -> Optional[Tuple[str, bool]]:
        return self.client.card_place(card_id)

    def board_info(self, short_or_id: str) -> Dict[str, Any]:
        return self.client.board(short_or_id)

    def member(self, username: str) -> Optional[Dict[str, Any]]:
        return self.client.member(username)

    # ------------------------------------------------------------------ comment log (operations T§6)
    def _refresh_log(self) -> Read:
        """Start or refresh the log from the stored one: newest first by date, ``since`` the cursor (exclusive),
        pages ``before`` the oldest date of a full page. A new log starts with the board's latest page of comments
        (board-reads T§6.1): its horizon is the page's oldest date, or ``ORIGIN`` when the page holds the board's whole
        history. Entries older than a day and outside the newest page are pruned into the horizon. M7 refused
        (400/404) marks the log unsupported."""
        sent_at = time.time()
        stored = self._load("log")
        if stored is not None and stored.sent_at <= self._marks().get("reset-log", 0):
            stored = None
        log = stored.payload if stored is not None and isinstance(stored.payload, dict) else None
        if log is not None and log.get("unsupported") and sent_at - log.get("checked_at", 0) < LOG_KEEP:
            return Read(log, sent_at)  # M7 refused: probed again once a day
        try:
            if log is None or log.get("unsupported"):
                page = self.client.read_board_comments(self._bound_board_id, limit=LOG_PAGE).payload
                dates = [a["date"] for a in page]
                log = {"cursor": max(dates, default=""),
                       "horizon": ORIGIN if len(page) < LOG_PAGE else min(dates), "entries": list(page)}
            else:
                fetched: list[Any]
                cursor, fetched, before = log["cursor"], [], None
                while True:
                    page = self.client.read_board_comments(self._bound_board_id, since=cursor or None, before=before,
                                                           limit=LOG_PAGE).payload
                    fetched.extend(a for a in page if not cursor or a["date"] > cursor)
                    if len(page) < LOG_PAGE:
                        break
                    before = min(a["date"] for a in page)
                known = {a["id"] for a in log["entries"]}
                entries = log["entries"] + [a for a in fetched if a["id"] not in known]
                log = {"cursor": max([cursor] + [a["date"] for a in fetched]), "horizon": log["horizon"],
                       "entries": entries}
        except KankanError as err:
            if (err.data or {}).get("status") in (400, 404):
                return Read({"unsupported": True, "checked_at": sent_at, "cursor": "", "horizon": "", "entries": []},
                            sent_at)
            raise
        log["read_done_at"] = time.time()  # the last answer is in: a thread read sent later covers the cursor (T§6.3)
        cutoff = datetime.fromtimestamp(time.time() - LOG_KEEP, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        log["entries"].sort(key=lambda a: (a["date"], a["id"]))
        newest = {a["id"] for a in log["entries"][-LOG_PAGE:]}  # the newest page stays, however old (T§6.1)
        dropped = [a["date"] for a in log["entries"] if a["date"] < cutoff and a["id"] not in newest]
        if dropped:
            log["entries"] = [a for a in log["entries"] if a["date"] >= cutoff or a["id"] in newest]
            newest = max(dropped)
            log["horizon"] = newest if log["horizon"] == ORIGIN else max(log["horizon"], newest)
        return Read(log, sent_at)

    def new_comments(self, card_id: str, after: str, fresh: Freshness) -> Tuple[List[Comment], str]:
        """``(comments, point)``: the card's comments dated after ``after``, oldest first, and the completeness
        point (a comment date) up to which the answer is complete, never before ``after``. Served by the log when it
        reaches back to ``after``; otherwise the log is brought to ``fresh`` and the card's comments are read."""
        after = after or ""
        fresh = _fresh(fresh)
        log_read = self._read("log", fresh, self._refresh_log)
        log = log_read.payload
        if not log.get("unsupported"):
            horizon = log["horizon"]
            if horizon == ORIGIN or (after and after >= horizon):
                comments = [decode_comment(a) for a in log["entries"]
                            if a["data"]["card"]["id"] == card_id and a["date"] > after]
                return comments, max(log["cursor"], after)
        read = self._thread_after(card_id, after, fresh)
        comments = [decode_comment(raw) for raw in read.payload if raw["date"] > after]
        point = max([after] + [c.date for c in comments])
        # the log's cursor counts only for comments read after the log's last answer arrived (T§6.3, review 3)
        if not log.get("unsupported") and read.sent_at >= log.get("read_done_at", float("inf")):
            point = max(point, log["cursor"])
        return comments, point

    def _thread_after(self, card_id: str, after: str, fresh: Freshness) -> Read:
        """The card's comments from ``after`` on (raw, oldest first, possibly older ones too) for a card outside the
        comment log (board-reads T§6.3): the thread unit when it satisfies ``fresh`` and its mark, otherwise the card
        read with its nested comments (storing both units), continued with M2 when the page does not reach back to
        ``after``; M2 alone once the board refused the nested read. A deleted card raises M2's error (404)."""
        key = f"thread:{card_id}"
        if self._capable(NESTED_COMMENTS):
            units = self._read_units([key], fresh, "cards",
                                     lambda: self._card_fetch(card_id, after=after, thread_only=True))
            if key in units:
                return units[key]
            card = units.get(f"card:{card_id}")
            if card is not None and card.payload is None:
                raise _gone(card_id)
            fresh = LIVE  # refused just now by an answer without comments
        if self.state_dir is not None and not fresh.live:
            cached = self._cached_units([key], fresh.not_before(time.time()))
            if cached is not None:
                return cached[key]
        return self._fetch_units([key], lambda: self._comments_fetch(card_id, after))[key]


def _write_cache_file(path: Path, document: Dict[str, Any]) -> None:
    """Write a cache file through a temporary file and a rename, without fsync: a cache file lost by a crash is
    only read from Trello again, and an fsync per read slowed every poll."""
    import tempfile
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w") as handle:
            json.dump(document, handle)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _board_plugin(entry: Dict[str, Any]) -> BoardPlugin:
    """One entry of B10; a field absent or not a string is empty, and the name falls back to the listing's."""
    def text(value: Any) -> str:
        return value if isinstance(value, str) else ""
    listing = entry.get("listing")
    name = text(entry.get("name")) or (text(listing.get("name")) if isinstance(listing, dict) else "")
    return BoardPlugin(text(entry.get("id")), name, text(entry.get("iframeConnectorUrl")))


def _gone(card_id: str) -> KankanError:
    """The error M2 gives for a deleted card, raised as well when the card read with its comments found it gone, so
    the result does not depend on the board's capabilities (board-reads F§2.5)."""
    path = f"/1/cards/{card_id}/actions"
    return KankanError(Status.TRELLO_ERROR, f"Trello GET {path}: HTTP 404", {"status": 404})


def _merged(first: List[Any], second: List[Any]) -> List[Any]:
    """Two lists of comment actions merged, without duplicate IDs, oldest first."""
    return sorted({a["id"]: a for a in first + second}.values(), key=comment_order)


def _lock_kind(key: str) -> str:
    kind = key.partition(":")[0]
    return {"card": "cards", "thread": "threads"}.get(kind, kind)


def _oldest(dates: List[Optional[datetime]]) -> Optional[datetime]:
    """The oldest response date of a view's parts; unknown when any part has none."""
    return None if not dates or any(d is None for d in dates) else min(d for d in dates if d is not None)


def _open_here(read: Read, board_id: Optional[str]) -> bool:
    card = decode_card(read.payload)
    return card is not None and not card.closed and card.board_id == board_id
