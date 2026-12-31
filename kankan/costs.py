"""The tokens each card uses (card-cost T§3–§8): one ledger per card in ``<gcd>/kankan/costs/<card id>.json`` with who
worked on it and when, the counts once they were read from the harnesses' own records, and the finishes of the card
still to report.

Counting never stops or delays the work on a card: callers outside this module go through ``guard``. A ledger's lock is
the last lock taken, held for one small write: records, board and log are read before it. ``pending/<card id>`` exists
while the ledger has something to settle, delete or post."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Iterable, Iterator, Mapping, MutableMapping, Optional, Sequence

from kankan import auditlog, clock, faults, messages, tokenusage
from kankan.adapters import program
from kankan.config_io import atomic_write_json, file_lock, read_json
from kankan.errors import KankanError, Status
from kankan.tokenusage import Counts, Reading

if TYPE_CHECKING:
    from kankan.config import Paths
    from kankan.project import Project
    from kankan.trello import Card

VERSION = 1
TAIL_SECONDS = 120.0  # T§3.3: the agent ends its last answer after its `kankan done`
GIVE_UP_SECONDS = 600.0  # T§5.2, T§6: how long an unreadable record or a failed deletion is tried again
LOCK_SECONDS = 2.0
ROWS = ("question", "analysis", "impl", "review", "integration")
WORKERS = ("agent", "partners", "teamreview")
_CARD = re.compile(r"[A-Za-z0-9_-]+")
_CONVERSATION = re.compile(r"[^/]+/[^/]+/(teamreview/)?[0-9]+")  # ``attempt_key``, ``loop_key``
# T§4: an attempt that ended this way before it could ask anything has no usage to miss
NEVER_ASKED = ("launch_failed", "logged_out", "usage_limit", "resume_refused")

_damaged: set[str] = set()  # the ledgers this process could not read

# card-cost T§3.2: what every ledger this module writes has, by type; a file without it is not used
_TIME, _TEXT = (int, float), (str, type(None))
_MAYBE_TIME = (*_TIME, type(None))
_LEDGER_KEYS = {"card": str, "short": _TEXT, "earlier_work": _MAYBE_TIME}
_ENTRY_KEYS: dict[str, dict[str, Any]] = {
    "holdings": {"id": int, "assignment": str, "instance": str, "harness": str, "type": _TEXT, "row": str,
                 "worktree": str, "stores": list, "started_at": _TIME, "ended_at": _MAYBE_TIME, "until": _MAYBE_TIME,
                 "worked": bool, "state": str, "usage": dict, "requests": int, "missing": _TEXT,
                 "first_error_at": _MAYBE_TIME},
    "conversations": {"worker": str, "row": str, "type": _TEXT, "harness": str, "state": str, "at": _TIME,
                      "sessions": list, "usage": dict, "requests": int, "missing": _TEXT},
    "rounds": {"holding": int, "row": str, "at": _TIME, "cwd": str, "stores": dict, "teammates": list, "state": str,
               "usage": dict, "requests": int, "missing": list, "delete": list, "settled_at": _MAYBE_TIME},
    "finishes": {"key": str, "at": _TIME, "state": str, "comment": _TEXT},
}

Ledger = dict[str, Any]
Usage = dict[str, dict[str, Optional[int]]]  # model -> the four counts


def _now() -> float:
    return clock.now().timestamp()


def guard(paths: Paths, operation: str, card: Optional[str], call: Callable[..., object], /, *args: Any,
          **kwargs: Any) -> bool:
    """Run ``call``; an error is logged, never raised. Returns whether it succeeded (T§1)."""
    try:
        call(*args, **kwargs)
        return True
    except Exception as err:  # noqa: BLE001 - counting never stops the work it counts
        try:
            auditlog.append(paths, "cost_failed", operation=operation, card=card,
                            error=getattr(err, "message", None) or f"{type(err).__name__}: {err}")
        except OSError:
            pass
        return False


# ---------------------------------------------------------------------- the files (T§3.1)

def folder(paths: Paths) -> Path:
    return paths.kankan_dir / "costs"


def _path(paths: Paths, card: str) -> Path:
    if not _CARD.fullmatch(card):
        raise KankanError(Status.INTERNAL_ERROR, f"not a card id: {card!r}")
    return folder(paths) / f"{card}.json"


def _pending_path(paths: Paths, card: str) -> Path:
    return folder(paths) / "pending" / card


def load(paths: Paths, card: str) -> Optional[Ledger]:
    """The card's ledger, None when it has none; ``needs_reconciliation`` for a file that cannot be used."""
    path, absent = _path(paths, card), object()
    try:
        data = read_json(path, absent)
    except ValueError:
        data = None
    if data is absent:
        return None
    if not isinstance(data, dict) or data.get("version") != VERSION or not _shaped(data):
        raise KankanError(Status.NEEDS_RECONCILIATION, messages.COST_LEDGER_INVALID.format(path=path))
    return data


def _typed(entry: Any, keys: Mapping[str, Any]) -> bool:
    return isinstance(entry, dict) and all(
        key in entry and isinstance(entry[key], kind) and (kind not in (_TIME, _MAYBE_TIME) or _usable_time(entry[key]))
        for key, kind in keys.items())


def _usable_time(value: Optional[float]) -> bool:
    """Whether the time can be shown as a date, in the local time zone too."""
    try:
        if value is not None:
            datetime.fromtimestamp(value, timezone.utc)
            datetime.fromtimestamp(value)
    except (ValueError, OverflowError, OSError):  # not finite, or outside the calendar
        return False
    return True


def _all_text(values: Iterable[Any]) -> bool:
    return all(isinstance(value, str) for value in values)


def _shaped(data: Mapping[str, Any]) -> bool:
    """Whether the ledger holds what this module reads of it."""
    if not _typed(data, _LEDGER_KEYS):
        return False
    for name, keys in _ENTRY_KEYS.items():
        found = data.get(name)
        if name == "conversations":
            if not isinstance(found, dict):
                return False
            found = list(found.values())
        if not isinstance(found, list) or not all(
                _typed(entry, keys) and all(_usable_counts(counts) for counts in entry.get("usage", {}).values())
                for entry in found):
            return False
    return all(_usable_holding(h, number) for number, h in enumerate(data["holdings"], 1)) \
        and all(_usable_conversation(key, c) for key, c in data["conversations"].items()) \
        and all(_usable_round(r, len(data["holdings"])) for r in data["rounds"]) \
        and all(f["state"] in ("due", "attached", "posted", "skipped", "dropped")
                and (f["state"] != "attached" or f["comment"] is not None) for f in data["finishes"])


# the values inside the entries of a ledger, once the types of ``_ENTRY_KEYS`` hold

def _usable_counts(counts: Any) -> bool:
    return isinstance(counts, dict) and all(kind in counts and (
        counts[kind] is None or tokenusage.is_count(counts[kind])) for kind in tokenusage.KINDS)


def _known_reason(reason: Optional[str]) -> bool:
    return reason is None or reason in messages.COST_REASONS


def _usable_holding(entry: Mapping[str, Any], number: int) -> bool:
    return entry["id"] == number and _all_text(entry["stores"]) and _known_reason(entry["missing"]) \
        and entry["state"] in ("open", "ended", "settled") and (entry["state"] == "open" or entry["until"] is not None)


def _usable_conversation(key: str, entry: Mapping[str, Any]) -> bool:
    return _CONVERSATION.fullmatch(key) is not None and entry["state"] in ("started", "counted") \
        and entry["worker"] in WORKERS and _all_text(entry["sessions"]) and _known_reason(entry["missing"])


def _usable_round(entry: Mapping[str, Any], holdings: int) -> bool:
    return 1 <= entry["holding"] <= holdings and _all_text(entry["stores"].values()) \
        and all(_typed(mate, {"type": str, "harness": str, "model": str}) for mate in entry["teammates"]) \
        and all(_typed(lost, {"type": str, "reason": str}) and _known_reason(lost["reason"])
                for lost in entry["missing"]) \
        and all(_typed(s, {"harness": str, "store": str, "session": str}) for s in entry["delete"]) \
        and (entry["state"] == "open" or (entry["state"] == "settled" and entry["settled_at"] is not None))


def pending(paths: Paths) -> list[str]:
    try:
        return sorted(entry.name for entry in (folder(paths) / "pending").iterdir())
    except FileNotFoundError:
        return []


def _unfinished(ledger: Ledger) -> bool:
    return any(h["state"] != "settled" for h in ledger["holdings"]) \
        or any(c["state"] == "started" for c in ledger["conversations"].values()) \
        or any(r["state"] != "settled" or r["delete"] for r in ledger["rounds"]) \
        or any(f["state"] in ("due", "attached") for f in ledger["finishes"])


def _change(paths: Paths, card: str, change: Callable[[Ledger], object], *, create: bool = False,
            short: Optional[str] = None, own: Optional[str] = None) -> Optional[Ledger]:
    """Read, change and write the card's ledger under its lock; nothing is written when ``change`` returns False.
    Without ``create``, a card without a ledger stays so (None). ``own`` is the assignment that begins now, whose
    activation is no earlier work (T§3.4)."""
    path, mark = _path(paths, card), _pending_path(paths, card)
    if not create and not path.exists():
        return None
    earlier = _earlier_work(paths, card, own) if not path.exists() else None  # the log is read before the lock
    with file_lock(folder(paths) / f"{card}.lock", timeout=LOCK_SECONDS, what="card cost lock"):
        ledger = load(paths, card)
        if ledger is None:
            if not create:
                return None
            ledger = {"version": VERSION, "card": card, "short": short, "earlier_work": earlier, "holdings": [],
                      "conversations": {}, "rounds": [], "finishes": []}
        ledger["short"] = short or ledger.get("short")
        if change(ledger) is not False:
            mark.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            mark.touch()  # before the ledger: a crash in between leaves a mark without work, never the opposite
            atomic_write_json(path, ledger)
        if not _unfinished(ledger):
            mark.unlink(missing_ok=True)
        return ledger


def _earlier_work(paths: Paths, card: str, own: Optional[str]) -> Optional[float]:
    """Now, when the audit log shows that an agent worked on the card before its ledger existed (T§3.4)."""
    found = False
    try:
        with open(paths.kankan_dir / "log.jsonl", encoding="utf-8", errors="replace") as lines:
            for line in lines:
                if card not in line or ('"activated"' not in line and '"cost_reset"' not in line):
                    continue
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(entry, dict) or entry.get("card") != card:
                    continue
                event = entry.get("event")
                if event == "cost_reset":
                    found = False
                elif event == "activated" and (own is None or entry.get("assignment") != own):
                    found = True
    except FileNotFoundError:
        pass
    return _now() if found else None


# ---------------------------------------------------------------------- holdings (T§3.3)

def row_of(kind: Any, phase: Any) -> str:
    return "question" if kind == "question" else str(phase)


def begin(paths: Paths, task: Mapping[str, Any], instance: str, harness: str, env: Mapping[str, str], *,
          activated: bool = False) -> None:
    """``instance`` works on the task's card from now on; the same assignment and row go on in the same holding.
    ``activated``: the task was given just now, so its own activation is no earlier work."""
    card, assignment, row = str(task["card"]), str(task.get("assignment")), row_of(task.get("kind"), task.get("phase"))
    stop_others(paths, instance, keep=(card, assignment, row))
    now, worktree = _now(), str(task["worktree"])
    found = tokenusage.store(harness, env, worktree)
    stores = [str(found)] if found is not None else []

    def change(ledger: Ledger) -> object:
        for holding in ledger["holdings"]:
            if holding["state"] == "open" and (holding["instance"], holding["assignment"], holding["row"]) \
                    == (instance, assignment, row):
                new = [store for store in stores if store not in holding["stores"]]
                holding["stores"] += new
                return bool(new)
        ledger["holdings"].append(_holding(ledger, instance, harness, task, row, worktree, stores, now))
        return True
    _change(paths, card, change, create=True, short=task.get("short"), own=assignment if activated else None)


def _holding(ledger: Ledger, instance: str, harness: str, task: Mapping[str, Any], row: str, worktree: str,
             stores: list[str], now: float) -> dict[str, Any]:
    return {"id": 1 + len(ledger["holdings"]), "assignment": str(task.get("assignment")), "instance": instance,
            "harness": harness, "type": task.get("type"), "row": row, "worktree": worktree, "stores": stores,
            "started_at": now, "ended_at": None, "until": None, "worked": True, "state": "open", "usage": {},
            "requests": 0, "missing": None, "first_error_at": None}


def stop_others(paths: Paths, instance: str, keep: Optional[tuple[str, str, str]] = None) -> None:
    """The instance works on nothing else from now on: its open holdings but ``keep`` (card, assignment, row) end,
    and the tail of those already ended is cut."""
    now = _now()

    def running(card: str, holding: Mapping[str, Any]) -> bool:
        return holding["instance"] == instance and holding["state"] != "settled" \
            and (holding["state"] == "open" or holding["until"] > now) \
            and not (holding["state"] == "open" and (card, holding["assignment"], holding["row"]) == keep)

    def cut(card: str) -> None:
        ledger = load(paths, card)
        if ledger is None or not any(running(card, h) for h in ledger["holdings"]):
            return

        def change(ledger: Ledger) -> None:
            for holding in ledger["holdings"]:
                if running(card, holding):
                    if holding["state"] == "open":
                        holding.update(state="ended", ended_at=now)
                    holding["until"] = now
        _change(paths, card, change)
    for card in pending(paths):
        guard(paths, "stop_others", card, cut, card)  # a damaged ledger does not keep the others open


def end(paths: Paths, task: Mapping[str, Any], instance: str, harness: str, *, tail: float = TAIL_SECONDS,
        worked: bool = True) -> None:
    """The instance gave the task's card up. A task without a holding (its ``begin`` failed) is noted as lost."""
    card, assignment, now = str(task["card"]), str(task.get("assignment")), _now()

    def change(ledger: Ledger) -> bool:
        own = [h for h in ledger["holdings"] if h["state"] == "open"
               and (h["instance"], h["assignment"]) == (instance, assignment)]
        for holding in own:
            holding.update(state="ended", ended_at=now, until=now + tail, worked=worked)
        if own or not worked:
            return bool(own)
        lost = _holding(ledger, instance, harness, task, row_of(task.get("kind"), task.get("phase")),
                        str(task.get("worktree")), [], now)
        ledger["holdings"].append({**lost, "ended_at": now, "until": now, "state": "settled", "missing": "unreadable"})
        return True
    _change(paths, card, change, create=True, short=task.get("short"))


def finish(paths: Paths, card: str, short: Optional[str], key: Optional[str] = None) -> None:
    """kankan finished the card: a report is due (T§7.1). Without ``key`` (a question card without a record) its
    time identifies the finish. A finish that cannot be written is kept as an intent, which ``settle`` applies."""
    at = _now()
    key = key or f"question-{at}"
    try:
        _add_finish(paths, card, short, key, at)
    except Exception:
        try:
            atomic_write_json(_intent_path(paths, card, key), {"card": card, "short": short, "key": key, "at": at})
        except OSError:
            pass  # the first error is the one to report
        raise


def _add_finish(paths: Paths, card: str, short: Optional[str], key: str, at: float) -> None:
    def change(ledger: Ledger) -> bool:
        if any(entry["key"] == key for entry in ledger["finishes"]):
            return False
        ledger["finishes"].append({"key": key, "at": at, "state": "due", "comment": None})
        return True
    _change(paths, card, change, short=short)


def _intent_path(paths: Paths, card: str, key: str) -> Path:
    path = folder(paths) / "finishes" / f"{card}-{key}.json"
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def _usable_intent(data: Any) -> bool:
    return isinstance(data, dict) and isinstance(data.get("card"), str) and _CARD.fullmatch(data["card"]) is not None \
        and isinstance(data.get("short"), (str, type(None))) and isinstance(data.get("key"), str) \
        and isinstance(data.get("at"), (int, float))


def _apply_finishes(paths: Paths) -> None:
    """The finishes that could not be written when the card was finished, in the order they happened."""
    intents: list[tuple[float, Path, dict[str, Any]]] = []
    for path in sorted((folder(paths) / "finishes").glob("*.json")):
        try:
            data = read_json(path, None)
        except ValueError:
            data = ()
        except OSError:
            continue  # tried again at the next cycle
        if data is None:
            continue
        if not _usable_intent(data):
            guard(paths, "finish", None, _drop_intent, path)
            continue
        intents.append((float(data["at"]), path, data))
    for at, path, data in sorted(intents, key=lambda item: item[:2]):
        card = data["card"]
        if not guard(paths, "load", card, _load_usable, paths, card) or card in _damaged:
            continue
        guard(paths, "finish", card, _apply_intent, paths, path, data, at)


def _drop_intent(path: Path) -> None:
    path.unlink(missing_ok=True)
    raise KankanError(Status.INTERNAL_ERROR, f"not a usable finish, removed: {path}")


def _apply_intent(paths: Paths, path: Path, intent: Mapping[str, Any], at: float) -> None:
    _add_finish(paths, intent["card"], intent["short"], intent["key"], at)
    path.unlink(missing_ok=True)


# ---------------------------------------------------------------------- partners and the team review loop (T§4, T§5.1)

def attempt_key(instance: str, task_id: str, n: Any) -> str:
    return f"{instance}/{task_id}/{n}"


def loop_key(instance: str, task_id: str, conversation: Any) -> str:
    return f"{instance}/{task_id}/teamreview/{conversation}"


def _entry(worker: str, row: str, type_name: Any, harness: Any) -> dict[str, Any]:
    return {"worker": worker, "row": row, "type": type_name, "harness": harness, "state": "started", "at": _now(),
            "sessions": [], "usage": {}, "requests": 0, "missing": None}


def attempt_row(record: Mapping[str, Any]) -> str:
    """An attempt of an earlier version has no ``row``: the phase in its instance's name."""
    return str(record.get("row") or str(record.get("instance")).split("-", 1)[0])


def start_attempt(paths: Paths, record: Mapping[str, Any], short: Optional[str]) -> None:
    """The attempt is known from its start, so that a count lost later is known to be missing."""
    key = attempt_key(record["instance"], record["task_id"], record["id"])
    _start(paths, str(record["card"]), short, {key: _entry("partners", attempt_row(record), record["type"],
                                                           record["harness"])})


def start_conversations(paths: Paths, card: str, short: Optional[str], instance: str, task_id: str,
                        conversations: Sequence[Mapping[str, Any]]) -> None:
    """The new conversations of a round of the team review loop."""
    if conversations:
        _start(paths, card, short, {loop_key(instance, task_id, c["number"]): _entry(
            "teamreview", "impl", c["type"], c["harness"]) for c in conversations})


def _start(paths: Paths, card: str, short: Optional[str], entries: Mapping[str, dict[str, Any]]) -> None:
    def change(ledger: Ledger) -> None:
        for key, entry in entries.items():
            ledger["conversations"].setdefault(key, entry)
    _change(paths, card, change, create=True, short=short)


@dataclass
class _Count:
    """What the records say of one worker."""
    usage: Usage = field(default_factory=dict)
    requests: int = 0
    sessions: list[str] = field(default_factory=list)
    unreadable: bool = False
    failed: bool = False  # an I/O error, which may pass


def _count(readings: Sequence[Reading], leave_out: Callable[[str], bool] = lambda session: False) -> _Count:
    """The sum of the sessions but those left out. An answer without usage means that something is missing (T§11)."""
    result, models = _Count(), dict[str, Counts]()
    for reading in readings:
        result.unreadable = result.unreadable or reading.unreadable
        result.failed = result.failed or reading.failed
        for session in reading.sessions:
            if leave_out(session.id) or session.id in result.sessions:
                continue
            result.sessions.append(session.id)
            result.requests += session.requests
            result.unreadable = result.unreadable or bool(session.uncounted)
            for model, counts in session.models.items():
                models.setdefault(model, Counts()).add(counts)
    result.usage = {model: counts.as_dict() for model, counts in models.items()}
    return result


def find_agy_attempt(directory: Path, record: Mapping[str, Any], store: Path) -> Reading:
    """An Antigravity attempt whose output log did not identify its conversation."""
    since, until = float(record["started_at"]), float(record.get("ended_at") or _now())
    reading = tokenusage.agy_prompted(store, str(record["worktree"]), str(directory / "context.md"), since, until)
    reading.sessions = _owned("agy", reading, since, until, set())
    return reading


def _attempt_sessions(directory: Path, record: Mapping[str, Any], stores: Sequence[Path]
                      ) -> tuple[set[str], list[Reading]]:
    """The attempt's own sessions, and what could not be read in ``stores`` while looking for them."""
    from kankan import partners
    ids, readings = partners.session_ids(directory, record), list[Reading]()
    if not ids and record.get("mode") == "continue" and record.get("session"):
        ids = {str(record["session"])}
    if not ids and record.get("harness") == "devin":  # T§4: a stopped run leaves no export with its session
        for store in stores:
            found, reading = tokenusage.prompted(store, str(record["worktree"]), str(directory / "context.md"),
                                                 float(record["started_at"]))
            ids |= found
            readings.append(reading)
    if not ids and program(str(record.get("harness"))) == "agy":
        for store in stores:
            reading = find_agy_attempt(directory, record, store)
            ids.update(session.id for session in reading.sessions)
            readings.append(Reading(unreadable=reading.unreadable, failed=reading.failed))
    return ids, readings


def _read_attempt(directory: Path, record: Mapping[str, Any]) -> tuple[_Count, Optional[str]]:
    """The attempt's own requests, and why something is missing."""
    harness, worktree = str(record["harness"]), str(record["worktree"])
    recorded = record.get("session_store")
    store = Path(recorded) if recorded else tokenusage.store(harness, os.environ, worktree)
    since, until = float(record["started_at"]), float(record.get("ended_at") or _now())
    ids, readings = _attempt_sessions(directory, record, [store] if store is not None else [])
    if ids and store is not None:
        readings.append(tokenusage.by_id(harness, store, worktree, ids, since, until))
    count = _count(readings)
    if count.unreadable:
        return count, "unreadable"
    if count.sessions or record.get("failure") in NEVER_ASKED:
        return count, None
    return count, "not_found"


def count_attempt(paths: Paths, directory: Path, record: Mapping[str, Any]) -> None:
    """Count a partner's attempt, before its session is deleted (T§4)."""
    key = attempt_key(record["instance"], record["task_id"], record["id"])
    count, missing = _read_attempt(directory, record)
    _counted(paths, str(record["card"]), key, _entry("partners", attempt_row(record), record["type"],
                                                     record["harness"]), count, missing)


def count_ended(paths: Paths, directory: Path, record: Mapping[str, Any], outcome: Mapping[str, Any]) -> None:
    """``count_attempt`` for the attempt's runner, before it records ``outcome``. The attempt is read again: the
    session may be only there. The runner calls it through ``guard``, so that also a failure of this read is harmless."""
    from kankan import partners
    count_attempt(paths, directory, {**(partners.read_attempt(directory) or record), **outcome})


def count_uncounted(paths: Paths, directory: Path, record: Mapping[str, Any]) -> None:
    """``count_attempt`` unless the attempt's runner did it."""
    ledger = load(paths, str(record["card"]))
    entry = ledger["conversations"].get(attempt_key(record["instance"], record["task_id"], record["id"])) \
        if ledger is not None else None
    if entry is None or entry["state"] != "counted":
        count_attempt(paths, directory, record)


def _read_conversation(conversation: Mapping[str, Any], session: Optional[str], *, dropped: bool
                       ) -> tuple[_Count, Optional[str]]:
    harness, cwd = str(conversation["harness"]), str(conversation["worktree"])
    recorded = conversation.get("session_store")
    store = Path(recorded) if recorded else tokenusage.store(harness, os.environ, cwd)
    since, readings = float(conversation["created_at"]), list[Reading]()
    ids = {session} if session is not None else set()
    prompt_id = conversation.get("prompt_id")
    if not ids and prompt_id and store is not None:
        marker = messages.TEAMREVIEW_PROMPT_ID.format(folder=prompt_id)
        if program(harness) == "agy":
            found = tokenusage.agy_prompted(store, cwd, marker, since, _now())
            found.sessions = _owned(harness, found, since, None, set())
        else:  # Devin can stop before it leaves an export.
            ids, found = tokenusage.prompted(store, cwd, marker, since)
        readings.append(found)
    if ids and store is not None:
        readings.append(tokenusage.by_id(harness, store, cwd, ids, since, _now()))
    count = _count(readings)
    if count.unreadable:
        return count, "unreadable"
    return count, None if count.sessions or dropped else "not_run"


def count_conversation(paths: Paths, instance: str, task_id: str, conversation: MutableMapping[str, Any],
                       session: Optional[str], *, dropped: bool) -> None:
    """Count a conversation of the team review loop, all its rounds together, before it is deleted (T§5.1).
    ``dropped``: its round was repeated, so a request that never ran is not missing.
    A record that could not be read is left uncounted and noted in ``conversation``, for a retry (``unread``)."""
    if conversation.get("card") is None:  # recorded by an earlier version
        return
    count, missing = _read_conversation(conversation, session, dropped=dropped)
    if session is None and program(conversation["harness"]) == "agy" and not count.unreadable and len(count.sessions) == 1:
        conversation["session"] = count.sessions[0]
    if count.failed:
        conversation.setdefault("unread_since", _now())
        if unread(conversation):
            return
    else:
        conversation.pop("unread_since", None)
    _counted(paths, str(conversation["card"]), loop_key(instance, task_id, conversation["number"]),
             _entry("teamreview", "impl", conversation["type"], conversation["harness"]), count, missing)


def unread(conversation: Mapping[str, Any]) -> bool:
    """Whether the conversation's records could not be read and are still to be tried again, before it is deleted."""
    since = conversation.get("unread_since")
    return since is not None and _now() - since < GIVE_UP_SECONDS


def _counted(paths: Paths, card: str, key: str, fresh: dict[str, Any], count: _Count, missing: Optional[str]) -> None:
    def change(ledger: Ledger) -> bool:
        entry = ledger["conversations"].setdefault(key, fresh)
        if entry["state"] == "counted" and count.requests < entry["requests"]:
            return False  # a deletion that failed half way left fewer records
        entry.update(state="counted", sessions=count.sessions, usage=count.usage, requests=count.requests,
                     missing=missing)
        return True
    _change(paths, card, change, create=True)


# ---------------------------------------------------------------------- the other team reviews (T§5.2)

def record_round(paths: Paths, task: Mapping[str, Any], instance: str, teammates: Sequence[Mapping[str, str]],
                 cwd: str, env: Mapping[str, str]) -> None:
    """Note a round whose teammates may save their conversations; an error when the task has no open holding to
    settle it with. ``teammates``: ``type``, ``harness`` and ``model`` of each."""
    stores = {}
    for harness in {mate["harness"] for mate in teammates}:
        store = tokenusage.store(harness, env, cwd)
        if store is not None:
            stores[harness] = str(store)

    def change(ledger: Ledger) -> None:
        holding = next((h for h in ledger["holdings"] if h["state"] == "open"
                        and (h["instance"], h["assignment"]) == (instance, str(task.get("assignment")))), None)
        if holding is None:
            raise KankanError(Status.INTERNAL_ERROR, "no open holding for this team review")
        ledger["rounds"].append({"holding": holding["id"], "row": holding["row"], "at": _now(), "cwd": cwd,
                                 "stores": stores, "teammates": [dict(mate) for mate in teammates], "state": "open",
                                 "usage": {}, "requests": 0, "missing": [], "delete": [], "settled_at": None})
    if _change(paths, str(task["card"]), change) is None:
        raise KankanError(Status.INTERNAL_ERROR, "the card has no ledger")


@dataclass
class _RoundCount(_Count):
    missing: list[dict[str, str]] = field(default_factory=list)
    delete: list[dict[str, str]] = field(default_factory=list)


def _read_round(ledger: Ledger, entry: Mapping[str, Any], until: float) -> _RoundCount:
    """The sessions of the round's folder created from its start until the next round of the holding, with their
    threads, and their requests until ``until``. A round of the loop uses the same folder, so it ends this one too."""
    holding = ledger["holdings"][entry["holding"] - 1]
    later = [r["at"] for r in ledger["rounds"] if r["holding"] == entry["holding"] and r["at"] > entry["at"]]
    later += [c["at"] for key, c in ledger["conversations"].items() if c["worker"] == "teamreview"
              and c["at"] > entry["at"] and key.startswith(f"{holding['instance']}/{holding['assignment']}-")]
    end = min(later, default=None)
    named = {session for c in ledger["conversations"].values() for session in c["sessions"]}
    result = _RoundCount()
    models: dict[str, Counts] = {}
    shared: dict[tuple[str, str], list[str]] = {}  # (program, store) -> its harnesses, which share the sessions
    for harness, store in entry["stores"].items():
        shared.setdefault((program(harness), store), []).append(harness)
    for (main, store), harnesses in shared.items():  # agy-quota-groups T§7: a shared store is read once
        reading = tokenusage.sessions(main, Path(store), entry["cwd"], entry["at"], until, named)
        own = _owned(main, reading, entry["at"], end, named)
        count = _count([Reading(own, reading.unreadable)])
        result.requests += count.requests
        result.unreadable = result.unreadable or count.unreadable
        result.sessions += count.sessions
        for model, counts in count.usage.items():
            models.setdefault(model, Counts()).add(Counts.from_dict(counts))
        if main in (*tokenusage.SESSION_STORES, "agy"):  # Devin keeps its own
            result.delete += [{"harness": main, "store": store, "session": s.id} for s in own]
        mates = [mate for mate in entry["teammates"] if mate["harness"] in harnesses]
        unmatched = sorted((s for s in own if s.parent is None), key=lambda s: s.created_at or 0.0)
        without = []
        for mate in mates:
            match = next((s for s in unmatched if mate["model"] in s.models), None)
            if match is None:
                without.append(mate)
            else:
                unmatched.remove(match)
        for mate in without[len(unmatched):]:
            result.missing.append({"type": mate["type"], "reason": "unreadable" if count.unreadable else "not_run"})
    for harness in {mate["harness"] for mate in entry["teammates"]} - set(entry["stores"]):
        result.missing += [{"type": mate["type"], "reason": "not_run"} for mate in entry["teammates"]
                           if mate["harness"] == harness]
    if result.unreadable and not result.missing:
        result.missing = [{"type": mate["type"], "reason": "unreadable"} for mate in entry["teammates"]]
    result.usage = {model: counts.as_dict() for model, counts in models.items()}
    return result


def _owned(harness: str, reading: Reading, start: float, end: Optional[float], named: set[str]
           ) -> list[tokenusage.Session]:
    """The sessions of the round that began at ``start``: a thread belongs to the round of its topmost known ancestor,
    also one not written since, and none of a session ``named`` elsewhere. Devin's creation times are whole seconds."""
    known = {s.id: s for s in (*reading.ancestors, *reading.sessions)}
    if harness == "devin":
        start, end = int(start), None if end is None else int(end)
    result = []
    for session in reading.sessions:
        top, seen = session, {session.id}
        while top.parent in known and top.parent not in seen:
            top = known[top.parent]
            seen.add(top.id)
        if top.parent in named or seen & named:
            continue
        if top.created_at is None or (start <= top.created_at and (end is None or top.created_at < end)):
            result.append(session)
    return result


# ---------------------------------------------------------------------- settling (T§6)

def _task_folders(paths: Paths, instance: str, assignment: str) -> list[Path]:
    """The partner folders of the assignment's tasks: its restarts have ids of their own."""
    from kankan import partners
    try:
        return [f for f in partners.instance_dir(paths, instance).iterdir() if f.name.rsplit("-", 1)[0] == assignment]
    except (FileNotFoundError, NotADirectoryError):
        return []


def _active(paths: Paths, instance: str, assignment: str) -> bool:
    from kankan import partners
    return any(partners.active(paths, instance, f.name) for f in _task_folders(paths, instance, assignment))


def _read_lead(paths: Paths, ledger: Ledger, holding: Mapping[str, Any], until: float) -> _Count:
    """The agent's own sessions: those of its worktree but its partners', with their descendants. A partner may not be
    counted yet, so its sessions are looked for here too; when they cannot be, the count is unreadable."""
    from kankan import partners
    stores, lookups = [Path(store) for store in holding["stores"]], list[Reading]()
    named = {session for c in ledger["conversations"].values() for session in c["sessions"]}
    for task in _task_folders(paths, holding["instance"], holding["assignment"]):
        for directory, record in partners.attempts(paths, holding["instance"], task.name):
            ids, found = _attempt_sessions(directory, record,
                                           stores if program(str(record.get("harness")))
                                           == program(holding["harness"]) else [])
            named |= ids
            lookups += found
    readings = [tokenusage.sessions(holding["harness"], store, holding["worktree"], holding["started_at"], until, named)
                for store in stores]
    parents = {s.id: s.parent for reading in readings for s in (*reading.ancestors, *reading.sessions)}

    def of_partner(session: str) -> bool:
        seen: set[str] = set()
        current: Optional[str] = session
        while current is not None and current not in seen:
            if current in named:
                return True
            seen.add(current)
            current = parents.get(current)
        return False
    return _count([*readings, *lookups], of_partner)


def _lead_missing(holding: Mapping[str, Any], count: _Count) -> Optional[str]:
    if count.unreadable:
        return "unreadable"
    return "not_found" if holding["worked"] and not count.sessions else None


def settle(project: Project) -> None:
    """The dispatcher's step ``costs``: every pending ledger settled as far as it can be, then its reports posted."""
    paths = project.paths
    guard(paths, "finishes", None, _apply_finishes, paths)
    for card in pending(paths):
        if not guard(paths, "load", card, _load_usable, paths, card) or card in _damaged:
            continue
        guard(paths, "settle", card, _settle_card, project, card)
        guard(paths, "delete", card, _delete_sessions, paths, card)
        guard(paths, "report", card, _report_card, project, card)


def _load_usable(paths: Paths, card: str) -> None:
    """Raise the error of a ledger that cannot be used once, not at every cycle, until it can be used again."""
    try:
        load(paths, card)
    except KankanError as err:
        if err.status is Status.NEEDS_RECONCILIATION and card in _damaged:
            return
        if err.status is Status.NEEDS_RECONCILIATION:
            _damaged.add(card)
        raise
    _damaged.discard(card)


def _settle_card(project: Project, card: str) -> None:
    paths = project.paths
    ledger = load(paths, card)
    if ledger is None or not _unfinished(ledger):
        # the mark of a crash, or of a ledger with nothing left to do
        if ledger is None:
            _unmark_orphan(paths, card)
        else:
            _change(paths, card, lambda _: False)
        return
    for holding in ledger["holdings"]:
        if holding["state"] == "open" and _abandoned(project, card, holding):
            _change(paths, card, _ender(holding["id"], _now()))
    ledger = load(paths, card) or ledger
    for holding in ledger["holdings"]:
        if holding["state"] == "ended" and holding["until"] <= _now():
            _settle_holding(paths, card, ledger, holding)
    _give_up_conversations(paths, card)


def _unmark_orphan(paths: Paths, card: str) -> None:
    """A first write makes the mark before the ledger, under the lock: without it the mark may not be an orphan."""
    with file_lock(folder(paths) / f"{card}.lock", timeout=LOCK_SECONDS, what="card cost lock"):
        if not _path(paths, card).exists():
            _pending_path(paths, card).unlink(missing_ok=True)


def _abandoned(project: Project, card: str, holding: Mapping[str, Any]) -> bool:
    """Whether nobody will end the holding: the card's record no longer names its assignment, and its instance is
    gone or works on something else (T§3.3)."""
    from kankan import instances, instancestate
    from kankan.refstore import card_ref
    value = project.refs.read(card_ref(card))
    if value is not None and value.meta.get("assignment") == holding["assignment"]:
        return False
    if instances.liveness(project, holding["instance"]) != "alive":
        return True
    task = instancestate.load_state(project.paths, holding["instance"]).task or {}
    return bool(task.get("assignment") != holding["assignment"])


def _ender(number: int, now: float) -> Callable[[Ledger], bool]:
    def change(ledger: Ledger) -> bool:
        holding = ledger["holdings"][number - 1]
        if holding["state"] != "open":
            return False
        holding.update(state="ended", ended_at=now, until=now)
        return True
    return change


def _settle_holding(paths: Paths, card: str, ledger: Ledger, holding: Mapping[str, Any]) -> None:
    if _active(paths, holding["instance"], holding["assignment"]):
        return
    now = _now()
    count = _read_lead(paths, ledger, holding, holding["until"])
    rounds = {i: _read_round(ledger, r, holding["until"]) for i, r in enumerate(ledger["rounds"])
              if r["holding"] == holding["id"] and r["state"] != "settled"}
    unreadable = count.unreadable or any(r.unreadable for r in rounds.values())
    retry = unreadable and now - (holding["first_error_at"] or now) < GIVE_UP_SECONDS

    def change(ledger: Ledger) -> bool:
        current = ledger["holdings"][holding["id"] - 1]
        if current["state"] != "ended" or current["until"] != holding["until"]:
            return False  # changed while the records were read
        if retry:
            current["first_error_at"] = current["first_error_at"] or now
            return True
        current.update(state="settled", usage=count.usage, requests=count.requests,
                       missing=_lead_missing(current, count))
        for index, found in rounds.items():
            ledger["rounds"][index].update(state="settled", settled_at=now, usage=found.usage, requests=found.requests,
                                           missing=found.missing, delete=found.delete)
        return True
    _change(paths, card, change)
    if not retry:
        auditlog.append(paths, "cost_settled", card=card, instance=holding["instance"], row=holding["row"],
                        requests=count.requests)


def _read_entry(paths: Paths, key: str) -> tuple[_Count, Optional[str]]:
    """What the records say of an entry of ``conversations``; ``unreadable`` when kankan's own record is gone or
    cannot be read, which leaves the other entries to be read."""
    try:
        return _read_recorded(paths, key)
    except Exception:  # noqa: BLE001 - also a damaged record, whatever is wrong with its content
        return _Count(), "unreadable"


def _read_recorded(paths: Paths, key: str) -> tuple[_Count, Optional[str]]:
    from kankan import partners, reviewloop
    instance, task_id, *rest = key.split("/")
    task = partners.task_dir(paths, instance, task_id)
    if rest[0] == reviewloop.FOLDER:
        found = reviewloop.find_conversation(task, int(rest[1]))
        if found is not None and found[0].get("created_at") is not None:
            return _read_conversation(found[0], found[1], dropped=found[2])
    else:
        record = partners.read_attempt(task / rest[0])
        if record is not None:
            return _read_attempt(task / rest[0], record)
    return _Count(), "unreadable"


def _give_up_conversations(paths: Paths, card: str) -> None:
    """Conversations nobody counted, long after their task ended with nothing of it left running (T§6): what their
    records say now, if they can still be read. Those of a stalled agent are deleted, and counted again, only when it
    resumes."""
    ledger = load(paths, card)
    if ledger is None:
        return
    lost: dict[str, tuple[_Count, Optional[str]]] = {}
    for key, entry in ledger["conversations"].items():
        if entry["state"] != "started":
            continue
        instance, task_id = key.split("/")[:2]
        assignment = task_id.rsplit("-", 1)[0]
        own = [h for h in ledger["holdings"] if (h["instance"], h["assignment"]) == (instance, assignment)]
        if any(h["state"] == "open" for h in own) or _active(paths, instance, assignment):
            continue
        since = max((h["until"] for h in own), default=None)
        if since is None and any(f.name == task_id for f in _task_folders(paths, instance, assignment)):
            continue
        if _now() - (since if since is not None else entry["at"]) >= GIVE_UP_SECONDS:
            lost[key] = _read_entry(paths, key)
    if lost:
        def change(ledger: Ledger) -> None:
            for key, (count, missing) in lost.items():
                if ledger["conversations"][key]["state"] == "started":
                    ledger["conversations"][key].update(state="counted", sessions=count.sessions, usage=count.usage,
                                                        requests=count.requests, missing=missing)
        _change(paths, card, change)


def _delete_sessions(paths: Paths, card: str) -> None:
    """Delete the conversations that teammates saved for their round to be counted (T§5.2)."""
    from kankan import partners
    ledger = load(paths, card)
    for index, entry in enumerate(ledger["rounds"] if ledger is not None else []):
        if not entry["delete"]:
            continue
        left = [s for s in entry["delete"] if not partners.delete_session(
            s["harness"], s["session"], entry["cwd"], session_store=s["store"])]
        if left and _now() - entry["settled_at"] >= GIVE_UP_SECONDS:
            for session in left:
                auditlog.append(paths, "cost_session_left", card=card, harness=session["harness"],
                                session=session["session"])
            left = []
        if left != entry["delete"]:
            _change(paths, card, _set_delete(index, left))


def _set_delete(index: int, left: list[dict[str, str]]) -> Callable[[Ledger], None]:
    def change(ledger: Ledger) -> None:
        ledger["rounds"][index]["delete"] = left
    return change


def delete_rounds(paths: Paths) -> None:
    """``kankan destroy``: the conversations of the rounds not settled yet, and those still to delete, best effort."""
    from kankan import partners

    def clean(card: str) -> None:
        ledger = load(paths, card)
        if ledger is None:
            return
        for entry in ledger["rounds"]:
            sessions = entry["delete"] if entry["state"] == "settled" else _read_round(ledger, entry, _now()).delete
            for s in sessions:
                partners.delete_session(s["harness"], s["session"], entry["cwd"], session_store=s["store"])
    for card in pending(paths):
        guard(paths, "destroy", card, clean, card)


# ---------------------------------------------------------------------- the report (T§7)

@dataclass(frozen=True)
class Row:
    phase: str
    worker: str
    model: str
    counts: Counts


@dataclass(frozen=True)
class Missing:
    phase: Optional[str]
    worker: Optional[str]
    name: Optional[str]
    reason: str
    since: Optional[float] = None


@dataclass
class Report:
    rows: list[Row] = field(default_factory=list)  # one for each combination of phase, worker and model
    missing: list[Missing] = field(default_factory=list)

    def total(self, phase: Optional[str] = None, worker: Optional[str] = None) -> Counts:
        """The sum of all rows, or of those of a phase, or of a worker in it."""
        result = Counts()
        for row in self.rows:
            if phase in (None, row.phase) and worker in (None, row.worker):
                result.add(row.counts)
        return result


def report(ledger: Ledger) -> Report:
    """What the file, the comment and the command show."""
    sums: dict[tuple[str, str, str], Counts] = {}
    missing: list[Missing] = []

    def add(row: str, worker: str, usage: Usage) -> None:
        for model, counts in usage.items():
            sums.setdefault((row, worker, model), Counts()).add(Counts.from_dict(counts))
    for holding in ledger["holdings"]:
        add(holding["row"], "agent", holding["usage"])
        if holding["missing"]:
            missing.append(Missing(holding["row"], "agent", holding["instance"], holding["missing"]))
    for entry in ledger["conversations"].values():
        add(entry["row"], entry["worker"], entry["usage"])
        if entry["missing"]:
            missing.append(Missing(entry["row"], entry["worker"], entry["type"], entry["missing"]))
    for entry in ledger["rounds"]:
        add(entry["row"], "teamreview", entry["usage"])
        missing += [Missing(entry["row"], "teamreview", m["type"], m["reason"]) for m in entry["missing"]]

    def order(row: Optional[str], worker: Optional[str]) -> tuple[int, int]:
        return ROWS.index(row) if row in ROWS else len(ROWS), WORKERS.index(worker) if worker in WORKERS else 0
    result = Report([Row(*key, counts) for key, counts in sorted(
        sums.items(), key=lambda item: (order(item[0][0], item[0][1]), item[0][2]))],
        sorted(missing, key=lambda m: order(m.phase, m.worker)))
    if ledger["earlier_work"] is not None:
        result.missing.append(Missing(None, None, None, "earlier_work", ledger["earlier_work"]))
    return result


def short_number(value: Optional[int]) -> str:
    """F§3.2: exact below 1,000, else three significant digits in thousands or millions; ``–`` when not reported."""
    if value is None:
        return messages.COST_NOT_REPORTED
    if value < 1000:
        return str(value)
    for unit, suffix in ((1000, "k"), (1_000_000, "M")):
        decimals = 3 - len(str(value // unit))
        while decimals >= 0:
            scaled = (value * 10 ** decimals + unit // 2) // unit  # rounded in integers: exact for any size
            if scaled < 1000:
                return f"{scaled // 10 ** decimals}" + (f".{scaled % 10 ** decimals:0{decimals}d}" if decimals else "") \
                    + f" {suffix}"
            decimals -= 1  # rounding brought a further digit
    unit = 10 ** (len(str(value)) - 3)
    return f"{(value + unit // 2) // unit * unit // 1_000_000} M"


def _table(first: str, rows: Sequence[tuple[str, Counts]]) -> str:
    cells = [[first, *messages.COST_COLUMNS]]
    cells += [[name, *(short_number(getattr(counts, kind)) for kind in tokenusage.KINDS)] for name, counts in rows]
    widths = [max(len(line[i]) for line in cells) for i in range(len(cells[0]))]
    lines = ["| " + " | ".join(cell.ljust(width) for cell, width in zip(line, widths)) + " |" for line in cells]
    return "\n".join([lines[0], "|" + "|".join("-" * (width + 2) for width in widths) + "|", *lines[1:]])


def tables(found: Report) -> str:
    """The two tables and the list of what is not counted (F§3)."""
    parts = []
    if found.rows:
        rows: list[tuple[str, Counts]] = []
        for phase in dict.fromkeys(row.phase for row in found.rows):
            rows.append((f"**{messages.COST_ROWS.get(phase, phase)}**", found.total(phase)))
            workers = list(dict.fromkeys(row.worker for row in found.rows if row.phase == phase))
            if workers != ["agent"]:
                rows += [(f"– {messages.COST_WORKERS[worker]}", found.total(phase, worker)) for worker in workers]
        rows.append((f"**{messages.COST_TOTAL_INCOMPLETE if found.missing else messages.COST_TOTAL}**", found.total()))
        models: dict[str, Counts] = {}
        for row in found.rows:
            models.setdefault(row.model, Counts()).add(row.counts)
        parts = [_table(messages.COST_PHASE, rows), _table(messages.COST_MODEL, [
            (f"`{model}`", counts) for model, counts in sorted(
                models.items(), key=lambda item: (-(item[1].output or 0), item[0]))])]
    if found.missing:
        parts.append("\n".join([messages.COST_NOT_COUNTED, "", *(f"- {_missing_text(m)}" for m in found.missing)]))
    return "\n\n".join(parts)


def _missing_text(entry: Missing) -> str:
    if entry.since is not None:
        return messages.COST_EARLIER_WORK.format(since=messages.local_time(entry.since))
    return messages.COST_MISSING.format(phase=messages.COST_ROWS.get(str(entry.phase), str(entry.phase)).lower(),
                                        worker=messages.COST_WORKER_NAMES[str(entry.worker)], name=entry.name,
                                        reason=messages.COST_REASONS[entry.reason])


def comment_text(found: Report) -> str:
    if not found.rows:
        return messages.COST_COMMENT_NOTHING.format(file=messages.COST_FILE)
    total = found.total()
    return messages.COST_COMMENT.format(
        incomplete=messages.COST_COMMENT_INCOMPLETE if found.missing else "", file=messages.COST_FILE,
        **{kind: short_number(getattr(total, kind)) for kind in tokenusage.KINDS})


def file_text(ledger: Ledger, found: Report, now: float) -> str:
    heading = messages.COST_HEADING.format(card=ledger.get("short") or ledger["card"], time=messages.local_time(now))
    return f"{heading}\n\n{tables(found)}\n"


# ---------------------------------------------------------------------- posting (T§7.2)

def _settled_for(ledger: Ledger, at: float) -> bool:
    """Whether everything that began before ``at`` is settled."""
    return all(h["state"] == "settled" for h in ledger["holdings"] if h["started_at"] <= at) \
        and all(c["state"] == "counted" for c in ledger["conversations"].values() if c["at"] <= at) \
        and all(r["state"] == "settled" for r in ledger["rounds"] if r["at"] <= at)


def retire_publication(paths: Paths, card: str, *, clear: bool = False) -> None:
    """Drop pending report output for a reset card, optionally clearing its ledger."""
    def retire(ledger: Ledger) -> None:
        for entry in ledger["finishes"]:
            if entry["state"] in ("due", "attached"):
                entry["state"] = "dropped"

    try:
        _change(paths, card, retire)
    except KankanError as err:
        if err.status != Status.NEEDS_RECONCILIATION:
            raise
        auditlog.append(paths, "cost_failed", operation="retire_publication", card=card, error=err.message)
    with file_lock(folder(paths) / f"{card}.lock", timeout=LOCK_SECONDS, what="card cost lock"):
        for intent in (folder(paths) / "finishes").glob(f"{card}-*.json"):
            intent.unlink(missing_ok=True)
        if clear:
            _path(paths, card).unlink(missing_ok=True)
            _pending_path(paths, card).unlink(missing_ok=True)
            auditlog.append(paths, "cost_reset", card=card)


def _report_card(project: Project, card: str) -> None:
    from kankan import normalization_reset
    from kankan.refstore import card_ref
    if normalization_reset.gated(project.refs, card):
        return
    ledger = load(project.paths, card)
    for index, entry in enumerate(ledger["finishes"] if ledger is not None else []):
        if entry["state"] not in ("due", "attached"):
            continue
        assert ledger is not None
        value = project.refs.read(card_ref(card))
        if value is not None and value.oid == entry["key"]:
            return  # the card is still being finished
        if entry["state"] == "due" and not _settled_for(ledger, entry["at"]):
            return
        try:
            _post(project, card, ledger, index, entry)
        except (KankanError, OSError) as err:  # repeated in the next cycle
            project.log("cost_report_failed", card=card, error=getattr(err, "message", None) or str(err))
            return


def _post(project: Project, card: str, ledger: Ledger, index: int, entry: Mapping[str, Any]) -> None:
    """The file, then the comment, each noted once it is on the card (F§4)."""
    from kankan import agentcmds
    from kankan.boardreader import LIVE

    def note(state: str, comment: Optional[str] = None) -> None:
        def change(ledger: Ledger) -> None:
            ledger["finishes"][index].update(state=state, comment=comment)
        _change(project.paths, card, change)
    comment = entry["comment"]
    if entry["state"] == "due":
        found = report(ledger)
        if not found.rows and not found.missing:
            return note("skipped")
        comment = comment_text(found)
    live: Optional[Card] = project.board.card(card, LIVE)
    if live is None:
        return note("dropped")
    if entry["state"] == "due":
        agentcmds.replace_upload(project, live, messages.COST_FILE, file_text(ledger, found, _now()).encode())
        faults.point("cost_after_upload")
        note("attached", comment)
        faults.point("cost_after_attached")
    digest = hashlib.sha256(f"{card} {entry['key']}".encode()).hexdigest()[:16]
    project.trello.comment_once(card, str(comment), f"cost-{digest}")
    faults.point("cost_after_comment")
    note("posted")
    project.log("cost_reported", card=card, key=entry["key"])


# ---------------------------------------------------------------------- the command (T§8)

def find(paths: Paths, text: str) -> Optional[Ledger]:
    """The ledger of the card that ``text`` names: a full ID, or a short link looked for in every ledger."""
    from kankan import cardedit
    wanted = cardedit.parse_card(text).key
    if re.fullmatch("[0-9a-f]{24}", wanted):
        return load(paths, wanted)
    damaged: Optional[KankanError] = None
    for path in sorted(_ledgers(paths)):
        try:
            ledger = load(paths, path.stem)
        except KankanError as err:
            damaged = damaged or err
            continue
        if ledger is not None and ledger.get("short") == wanted:
            return ledger
    if damaged is not None:
        raise damaged  # it may be this card's
    return None


def _ledgers(paths: Paths) -> Iterator[Path]:
    return folder(paths).glob("*.json")


def current(paths: Paths, ledger: Ledger) -> Ledger:
    """A copy with what is not settled read now, in memory. Of work in progress only an unreadable record is missing:
    the others may just not have been written yet."""
    ledger, now = copy.deepcopy(ledger), _now()
    going = {(h["instance"], h["assignment"]) for h in ledger["holdings"]
             if h["state"] == "open" or (h["state"] == "ended" and h["until"] > now)}
    for key, entry in ledger["conversations"].items():
        if entry["state"] != "started":
            continue
        instance, task_id = key.split("/")[:2]
        count, missing = _read_entry(paths, key)
        quiet = (instance, task_id.rsplit("-", 1)[0]) in going and missing != "unreadable"
        entry.update(usage=count.usage, sessions=count.sessions, missing=None if quiet else missing)
    for holding in ledger["holdings"]:
        if holding["state"] == "settled":
            continue
        until = min(now, holding["until"] or now)
        quiet = (holding["instance"], holding["assignment"]) in going
        lead = _read_lead(paths, ledger, holding, until)
        reason = _lead_missing(holding, lead)
        holding.update(usage=lead.usage, missing=None if quiet and reason != "unreadable" else reason)
        for entry in ledger["rounds"]:
            if entry["holding"] == holding["id"] and entry["state"] != "settled":
                read = _read_round(ledger, entry, until)
                entry.update(usage=read.usage, missing=[m for m in read.missing
                                                        if not quiet or m["reason"] == "unreadable"])
    return ledger


def command(cwd: str, text: str) -> tuple[dict[str, Any], str]:
    """``kankan cost <card>``: neither the configuration nor the board is read, and nothing is written."""
    from kankan.config import Paths as PathsClass
    paths = PathsClass.discover(cwd, raw={})
    ledger = find(paths, text)
    found = Report()
    in_progress = False
    if ledger is not None:
        in_progress = any(h["state"] == "open" for h in ledger["holdings"])
        found = report(current(paths, ledger))
    data = {
        "card": ledger["card"] if ledger is not None else None,
        "short": ledger["short"] if ledger is not None else None,
        "in_progress": in_progress, "complete": not found.missing,
        "rows": [{"phase": r.phase, "worker": r.worker, "model": r.model, **r.counts.as_dict()} for r in found.rows],
        "missing": [{"phase": m.phase, "worker": m.worker, "name": m.name, "reason": m.reason,
                     "since": clock.iso(datetime.fromtimestamp(m.since, timezone.utc)) if m.since is not None else None}
                    for m in found.missing],
    }
    parts = [tables(found)] if found.rows or found.missing else [messages.COST_NONE.format(card=text.strip())]
    if in_progress:
        parts.append(messages.COST_IN_PROGRESS)
    return data, "\n\n".join(parts)
