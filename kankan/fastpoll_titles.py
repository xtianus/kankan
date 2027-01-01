"""Ownership-aware projection of fast-poll title indicators."""
from __future__ import annotations

import copy
import hashlib
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable, Iterable, Mapping, Optional

from kankan.boardreader import LIVE, max_age
from kankan.boardconfig import activity
from kankan.errors import KankanError, Status
from kankan.trello import Card

from kankan import prefix, turbo
from kankan.config import Paths, atomic_write_json, file_lock, read_json

if TYPE_CHECKING:
    from kankan.project import Project

_LOCK_BUCKETS = 64
_STALE_FENCE_SECONDS = 3600.0
_malformed_logged: set[str] = set()


@dataclass(frozen=True)
class JournalView:
    entries: dict[str, dict[str, Any]]


def _journal_lock(project: Project) -> Any:
    return file_lock(project.paths.kankan_dir / "fast-poll-titles.lock", what="fast-poll titles lock")


def title_lock(project: Project, card_id: str) -> Any:
    directory = project.paths.kankan_dir / "title-locks"
    directory.mkdir(parents=True, exist_ok=True)
    bucket = hashlib.sha256(card_id.encode("utf-8")).digest()[0] % _LOCK_BUCKETS
    return file_lock(directory / f"bucket-{bucket:02d}.lock", what="card title lock")


def _load_raw(project: Project) -> dict[str, Any]:
    path = project.paths.kankan_dir / "fast-poll-titles.json"
    try:
        data = read_json(path, None)
        if data is None:
            return {"entries": {}}
        if not isinstance(data, dict) or not isinstance(data.get("entries"), dict) or any(
                not isinstance(v, dict) for v in data["entries"].values()):
            raise ValueError("invalid entries")
        return data
    except (OSError, ValueError, TypeError) as err:
        if str(path) not in _malformed_logged:
            _malformed_logged.add(str(path))
            project.log("fast_poll_titles_malformed", error=str(err))
        return {"entries": {}}


def _save_raw(project: Project, data: dict[str, Any]) -> None:
    data["entries"] = {cid: entry for cid, entry in data["entries"].items()
                       if not (entry.get("state", "none") == "none"
                               and entry.get("suppressed_opening_id") is None
                               and entry.get("recent_removal") is None and entry.get("ack") is None
                               and entry.get("retry_at") is None)}
    atomic_write_json(project.paths.kankan_dir / "fast-poll-titles.json", data)


def view_paths(paths: Paths) -> JournalView:
    path = paths.kankan_dir / "fast-poll-titles.json"
    try:
        data = read_json(path, None)
        if data is None:
            return JournalView({})
        if not isinstance(data, dict) or not isinstance(data.get("entries"), dict) or any(
                not isinstance(v, dict) for v in data["entries"].values()):
            return JournalView({})
        return JournalView(copy.deepcopy(data["entries"]))
    except (OSError, ValueError, TypeError):
        return JournalView({})


def view(project: Project) -> JournalView:
    return JournalView(copy.deepcopy(_load_raw(project)["entries"]))


def effective_name(card: Card, journal: JournalView) -> str:
    """The title of ``card`` without the indicator kankan owns. ``journal`` must be read after the card: an
    indicator that left the title since then is recognized by the ``recent_removal`` fence, which applies to the
    rows whose own read was sent no later than its mark (fast-poll-indicator T§4)."""
    raw_name, sent_at = card.name, card.sent_at
    entry = journal.entries.get(card.id)
    if entry is None:
        return raw_name
    state = entry.get("state")
    pending = entry.get("pending")
    owned = state in ("owned", "pending_remove") and prefix.leading_fires(raw_name) > entry.get("confirmed_source_fires", 0)
    adding = state == "pending_add" and isinstance(pending, dict) and raw_name == pending.get("target")
    removal = entry.get("recent_removal")
    stale = (isinstance(removal, dict) and raw_name == removal.get("decorated")
             and (sent_at is None or sent_at <= removal.get("mark", float("inf"))))
    if owned or adding or stale:
        result = prefix.remove_one_fire(raw_name)
        return result if result is not None else raw_name
    return raw_name


def effective_names(cards: Iterable[Card], journal: JournalView) -> dict[str, str]:
    """``effective_name`` of each of ``cards``, by card ID."""
    return {card.id: effective_name(card, journal) for card in cards}


def effective_title(project: Project, card: Card, journal: Optional[JournalView] = None) -> str:
    return prefix.plain_title(effective_name(card, journal if journal is not None else view(project)))


def has_workflow_prefix(card: Card, journal: JournalView) -> bool:
    name = effective_name(card, journal)
    return prefix.plain_title(name) != name


def has_instance_prefix(card: Card, journal: JournalView) -> bool:
    return prefix.has_instance_prefix(effective_name(card, journal))


def has_waiting_prefix(card: Card, journal: JournalView) -> bool:
    return prefix.has_waiting_prefix(effective_name(card, journal))


def has_non_normalized_prefix(card: Card, journal: JournalView) -> bool:
    return prefix.has_non_normalized_prefix(effective_name(card, journal))


def has_phase_stale_prefix(card: Card, journal: JournalView) -> bool:
    return prefix.has_phase_stale_prefix(effective_name(card, journal))


def title_acks(project: Project, journal: Optional[JournalView] = None) -> dict[str, dict[str, Any]]:
    current = journal if journal is not None else view(project)
    return {cid: dict(entry["ack"]) for cid, entry in current.entries.items() if isinstance(entry.get("ack"), dict)}


def _retire(entries: dict[str, dict[str, Any]], cards: Iterable[Card]) -> bool:
    changed = False
    for card in cards:
        entry = entries.get(card.id, {})
        sent_at = card.sent_at if card.sent_at is not None else float("-inf")
        ack = entry.get("ack")
        if isinstance(ack, dict):
            current, own = activity(card.last_activity), activity(ack.get("own_activity"))
            if (sent_at > ack.get("mark", float("-inf"))
                    and (ack.get("raw_title") != card.name or (current is not None and own is not None and current > own))):
                entry["ack"] = None
                changed = True
    return changed


def retire_observed(project: Project, cards: Iterable[Card]) -> None:
    """Drop the rename acknowledgements that ``cards`` show as replaced. ``recent_removal`` stays: a read sent before
    the removal can still be in progress elsewhere, so only its age retires it (``_prune_stale``)."""
    observed = list(cards)
    if not _retire(view(project).entries, observed):
        return
    with _journal_lock(project):
        data = _load_raw(project)
        if _retire(data["entries"], observed):
            _save_raw(project, data)


def mutate_workflow_title(project: Project, card_id: str, transform: Callable[[str], Optional[str]], *,
                          live_check: Optional[Callable[[Card], bool]] = None) -> Optional[Card]:
    with title_lock(project, card_id):
        fresh = project.board.card(card_id, LIVE)
        if fresh is None or (live_check is not None and not live_check(fresh)):
            return None
        entry = view(project).entries.get(card_id, {})
        if entry.get("state") in ("pending_add", "pending_remove"):
            _recover_pending(project, card_id, fresh, entry)
        inner = effective_name(fresh, view(project))
        has_fire = inner != fresh.name
        changed = transform(inner)
        if changed is None or changed == inner:
            return fresh
        raw = prefix.prepend_fast_poll(changed) if has_fire else changed
        if raw == fresh.name:
            return fresh
        updated = project.trello.set_card_name(card_id, raw)
        if has_fire:
            with _journal_lock(project):
                data = _load_raw(project)
                entry = data["entries"].get(card_id)
                if entry is not None:
                    entry.update(confirmed_source=changed, confirmed_target=raw,
                                 confirmed_source_fires=prefix.leading_fires(changed))
                    ack = entry.get("ack")
                    if isinstance(ack, dict) and ack.get("raw_title") != raw:
                        entry["ack"] = None
                    _save_raw(project, data)
        return updated


def _is_due(card_id: str, entry: dict[str, Any], openings: Mapping[str, str], now: float) -> bool:
    retry = entry.get("retry_at")
    if card_id not in openings and entry.get("state", "none") == "none" and retry is not None:
        return True
    if retry is not None and retry > now:
        return False
    state = entry.get("state", "none")
    opening = openings.get(card_id)
    if state in ("pending_add", "pending_remove"):
        return True
    if opening is None:
        return bool(state == "owned")
    return bool(state != "owned" and entry.get("suppressed_opening_id") != opening)


def due(project: Project, now: Optional[float] = None) -> bool:
    from kankan import fastpoll
    current = time.time() if now is None else now
    openings = fastpoll.open_openings(project, current)
    entries = view(project).entries
    return any(_is_due(cid, entries.get(cid, {}), openings, current) for cid in openings.keys() | entries.keys())


def next_due_at(project: Project) -> Optional[float]:
    from kankan import fastpoll
    now = time.time()
    if due(project, now):
        return now
    entries = view(project).entries
    deadlines = [float(entry["retry_at"]) for entry in entries.values()
                 if isinstance(entry.get("retry_at"), (int, float)) and entry["retry_at"] > now]
    deadlines.extend(window.expires_at for window in fastpoll.windows(project)
                     if entries.get(window.card_id, {}).get("state") == "owned")
    return min(deadlines) if deadlines else None


TRANSIENT = (Status.NETWORK_ERROR, Status.TRELLO_ERROR)


def _is_retryable_error(err: KankanError) -> bool:
    return err.status in TRANSIENT or (err.status == Status.CONFIG_ERROR and (err.data or {}).get("status") in (401, 403))


def _empty_entry() -> dict[str, Any]:
    return {
        "state": "none",
        "confirmed_source": None,
        "confirmed_target": None,
        "confirmed_source_fires": 0,
        "opening_id": None,
        "suppressed_opening_id": None,
        "pending": None,
        "retry_at": None,
        "recent_removal": None,
        "ack": None,
    }


def _retry_interval(project: Project) -> int:
    return max(1, int(project.settings.get("poll_seconds")))


def _removal_mark(project: Project, card_id: str) -> float:
    mark = project.board.card_mark(card_id)
    now = time.time()
    return max(mark, now) if mark is not None else now


def _update_entry(project: Project, card_id: str, updater: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
    with _journal_lock(project):
        data = _load_raw(project)
        entry = _empty_entry()
        entry.update(data["entries"].get(card_id, {}))
        updater(entry)
        data["entries"][card_id] = entry
        _save_raw(project, data)
        return copy.deepcopy(entry)


def _schedule_retry(project: Project, card_id: str) -> None:
    deadline = time.time() + _retry_interval(project)
    _update_entry(project, card_id, lambda entry: entry.__setitem__("retry_at", deadline))


def _retire_ownership(entry: dict[str, Any], *, suppress: Optional[str] = None, decorated: Optional[str] = None,
                      mark: Optional[float] = None) -> None:
    """``decorated`` is the title with the indicator that reads sent until ``mark`` can still show."""
    if decorated is not None and mark is not None:
        entry["recent_removal"] = {"decorated": decorated, "mark": mark}
    entry["state"] = "none"
    entry["confirmed_source"] = None
    entry["confirmed_target"] = None
    entry["confirmed_source_fires"] = 0
    entry["opening_id"] = None
    entry["pending"] = None
    entry["retry_at"] = None
    if suppress is not None:
        entry["suppressed_opening_id"] = suppress


def _pre_write_baseline(project: Project, fresh: Card, eff_name: str) -> tuple[Optional[str], str]:
    from kankan import boardconfig, boardsettings
    trees = boardsettings.load(project).trees
    acks = title_acks(project)
    settled = boardconfig.settled_activity(fresh, trees, acks, effective_name=eff_name)
    fp = boardconfig.inputs_fingerprint(fresh, effective_name=eff_name)
    return (settled.isoformat() if settled is not None else None), fp


def _maybe_ack(entry: dict[str, Any], pre_user_activity: Optional[str], pre_effective_fp: Optional[str],
               pre_raw_activity: str, post_activity: str, raw_title: str, mark: float) -> None:
    if pre_user_activity and pre_effective_fp and post_activity and post_activity != pre_raw_activity:
        entry["ack"] = {
            "user_activity": pre_user_activity,
            "own_activity": post_activity,
            "own_fp": pre_effective_fp,
            "raw_title": raw_title,
            "mark": mark,
        }


def _recover_pending(project: Project, card_id: str, fresh: Card,
                     entry: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """Resolve an in-flight rename against ``fresh``. Returns ``(updated_entry, stop)``."""
    pending = entry.get("pending")
    if entry.get("state") not in ("pending_add", "pending_remove") or not isinstance(pending, dict):
        return entry, False
    op = pending.get("op")
    source = str(pending.get("source") or "")
    target = str(pending.get("target") or "")
    if fresh.name == target:
        def confirm(cur: dict[str, Any]) -> None:
            if op == "add":
                cur["state"] = "owned"
                cur["confirmed_source"] = source
                cur["confirmed_target"] = target
                cur["confirmed_source_fires"] = prefix.leading_fires(source)
                cur["opening_id"] = pending.get("opening_id")
                cur["pending"] = None
                cur["retry_at"] = None
            else:
                _retire_ownership(cur, decorated=source, mark=_removal_mark(project, card_id))
            if fresh.last_activity and pending.get("pre_user_activity") and pending.get("pre_effective_fp"):
                cur["ack"] = {
                    "user_activity": pending["pre_user_activity"],
                    "own_activity": fresh.last_activity,
                    "own_fp": pending["pre_effective_fp"],
                    "raw_title": target,
                    "mark": _removal_mark(project, card_id),
                }
        return _update_entry(project, card_id, confirm), False
    if fresh.name == source:
        def revert(cur: dict[str, Any]) -> None:
            cur["state"] = "none" if op == "add" else "owned"
            cur["pending"] = None
            cur["retry_at"] = None
        return _update_entry(project, card_id, revert), False
    # Third title: preserve current text; never destructively infer unconfirmed ownership.
    def third(cur: dict[str, Any]) -> None:
        cur["pending"] = None
        cur["retry_at"] = None
        if op == "add":
            _retire_ownership(cur, suppress=pending.get("opening_id")
                              if prefix.leading_fires(fresh.name) > prefix.leading_fires(source) else None,
                              decorated=target, mark=fresh.sent_at)
        elif prefix.leading_fires(fresh.name) > cur.get("confirmed_source_fires", 0):
            cur["state"] = "owned"
        else:
            _retire_ownership(cur, decorated=source, mark=fresh.sent_at)
    return _update_entry(project, card_id, third), True


def _reconcile_one(project: Project, card_id: str, *, force: bool = False,
                   archived_lists: Optional[set[str]] = None, observed: Optional[Card] = None) -> None:
    from kankan import fastpoll
    with title_lock(project, card_id):
        now = time.time()
        metadata = fastpoll.open_windows_meta(project, now)
        openings = {key: value[0] for key, value in metadata.items()}
        raw_entry = view(project).entries.get(card_id)
        entry = _empty_entry()
        if raw_entry is not None:
            entry.update(raw_entry)
        if not force and not _is_due(card_id, entry, openings, now):
            return
        if card_id not in openings and entry.get("state") == "none" and entry.get("retry_at") is not None:
            _update_entry(project, card_id, lambda cur: cur.__setitem__("retry_at", None))
            return
        try:
            fresh = project.board.card(card_id, LIVE)
            archived = archived_lists or set()
            if fresh is not None and fresh.board_id == project.cfg.board_id and card_id in metadata:
                previous_kind = metadata[card_id][1]
                leaving_kankan = previous_kind in fastpoll.KANKAN_KINDS and fresh.list_id != project.cfg.lists["kankan"]
                current_list_seen = observed is not None and observed.list_id == fresh.list_id
                if archived_lists is None or not current_list_seen:
                    fresh_presence = leaving_kankan and not current_list_seen and fastpoll.plugin_data_wanted(project)
                    freshness = LIVE if fresh_presence else max_age(turbo.poll_interval(project, "poll_seconds"))
                    snapshot = project.board.snapshot(freshness)
                    info = snapshot.lists.get(fresh.list_id)
                    if info is not None and info.closed:
                        archived = archived | {info.id}
                    observed = snapshot.cards.get(card_id, observed)
        except KankanError as err:
            if not _is_retryable_error(err):
                raise
            _schedule_retry(project, card_id)
            if err.status == Status.CONFIG_ERROR:
                project.log("fast_poll_title_access_error", card=card_id, status=(err.data or {}).get("status"))
            return
        if fresh is None:
            if card_id in openings:
                fastpoll.drop_window(project, card_id, "deleted")
            with _journal_lock(project):
                data = _load_raw(project)
                data["entries"].pop(card_id, None)
                _save_raw(project, data)
            return
        kind = metadata[card_id][1] if card_id in metadata else None
        eligible = fastpoll.is_eligible_card(project, fresh, expected_kind=kind, archived_lists=archived)
        if card_id in openings and not eligible:
            why = ("board_changed" if fresh.board_id != project.cfg.board_id
                   else ("archived" if fresh.closed else "left"))
            presence_source = observed if observed is not None else fresh
            timestamp = fastpoll.extract_presence_ms(presence_source, fastpoll.active_power_up_id(project))
            fastpoll.drop_window(project, card_id, why, presence_at=timestamp)
        entry, stop = _recover_pending(project, card_id, fresh, entry)
        if stop:
            return
        openings = fastpoll.open_openings(project)
        opening_id = openings.get(card_id) if eligible else None
        if opening_id is not None:
            if entry.get("suppressed_opening_id") == opening_id:
                if entry.get("retry_at") is not None:
                    _update_entry(project, card_id, lambda cur: cur.__setitem__("retry_at", None))
                return
            if entry.get("state") == "owned":
                if prefix.leading_fires(fresh.name) <= entry.get("confirmed_source_fires", 0):
                    _update_entry(project, card_id, lambda cur: _retire_ownership(
                        cur, suppress=opening_id, decorated=cur.get("confirmed_target"), mark=fresh.sent_at))
                elif entry.get("opening_id") != opening_id or entry.get("retry_at") is not None:
                    _update_entry(project, card_id,
                                  lambda cur: cur.update(opening_id=opening_id, retry_at=None))
                return
            target = prefix.prepend_fast_poll(fresh.name)
            pre_user, pre_fp = _pre_write_baseline(project, fresh, fresh.name)
            pending_doc = {"op": "add", "source": fresh.name, "target": target, "opening_id": opening_id,
                           "pre_user_activity": pre_user, "pre_effective_fp": pre_fp}
            _update_entry(project, card_id, lambda cur: cur.update(state="pending_add", pending=pending_doc,
                                                                   retry_at=None))
            if fastpoll.open_openings(project).get(card_id) != opening_id:
                _update_entry(project, card_id, _retire_ownership)
                return
            try:
                renamed = project.trello.set_card_name(card_id, target, retry=False)
            except KankanError as err:
                if not _is_retryable_error(err):
                    raise
                _schedule_retry(project, card_id)
                if err.status == Status.CONFIG_ERROR:
                    project.log("fast_poll_title_access_error", card=card_id, status=(err.data or {}).get("status"))
                return

            def confirm_add(cur: dict[str, Any]) -> None:
                cur["state"] = "owned"
                cur["confirmed_source"] = fresh.name
                cur["confirmed_target"] = target
                cur["confirmed_source_fires"] = prefix.leading_fires(fresh.name)
                cur["opening_id"] = opening_id
                cur["pending"] = None
                cur["retry_at"] = None
                _maybe_ack(cur, pre_user, pre_fp, fresh.last_activity, renamed.last_activity, target, _removal_mark(project, card_id))
            _update_entry(project, card_id, confirm_add)
            return
        # Desired: remove
        if entry.get("state") != "owned":
            if entry.get("retry_at") is not None:
                _update_entry(project, card_id, lambda cur: cur.__setitem__("retry_at", None))
            return
        if prefix.leading_fires(fresh.name) <= entry.get("confirmed_source_fires", 0):
            _update_entry(project, card_id, lambda cur: _retire_ownership(
                cur, decorated=cur.get("confirmed_target"), mark=fresh.sent_at))
            return
        target_removed = prefix.remove_one_fire(fresh.name)
        if target_removed is None or target_removed == fresh.name:
            _update_entry(project, card_id, _retire_ownership)
            return
        pre_user, pre_fp = _pre_write_baseline(project, fresh, target_removed)
        pending_doc = {"op": "remove", "source": fresh.name, "target": target_removed,
                       "opening_id": entry.get("opening_id"), "pre_user_activity": pre_user,
                       "pre_effective_fp": pre_fp}
        _update_entry(project, card_id, lambda cur: cur.update(state="pending_remove", pending=pending_doc,
                                                               retry_at=None))
        reopened = fastpoll.open_openings(project).get(card_id) if eligible else None
        if reopened is not None:  # nothing was sent: the indicator now belongs to the new window
            _update_entry(project, card_id, lambda cur: cur.update(state="owned", pending=None, opening_id=reopened))
            return
        try:
            renamed = project.trello.set_card_name(card_id, target_removed, retry=False)
        except KankanError as err:
            if not _is_retryable_error(err):
                raise
            _schedule_retry(project, card_id)
            if err.status == Status.CONFIG_ERROR:
                project.log("fast_poll_title_access_error", card=card_id, status=(err.data or {}).get("status"))
            return

        def confirm_remove(cur: dict[str, Any]) -> None:
            _retire_ownership(cur, decorated=fresh.name, mark=_removal_mark(project, card_id))
            _maybe_ack(cur, pre_user, pre_fp, fresh.last_activity, renamed.last_activity, target_removed, _removal_mark(project, card_id))
        _update_entry(project, card_id, confirm_remove)


def _observed_manual_removal(card_id: str, entry: dict[str, Any], openings: Mapping[str, str],
                             observed: Mapping[str, Card], project: Project) -> bool:
    if entry.get("state") != "owned" or card_id not in openings:
        return False
    card = observed.get(card_id)
    if card is None or card.closed:
        return False
    mark = project.board.card_mark(card_id)
    if mark is not None and card.sent_at is not None and card.sent_at <= mark:
        return False
    return prefix.leading_fires(card.name) <= int(entry.get("confirmed_source_fires", 0))


def _prune_stale(entries: dict[str, dict[str, Any]], openings: Mapping[str, str], now: float) -> bool:
    changed = False
    for card_id, entry in entries.items():
        if entry.get("state", "none") != "none" or card_id in openings:
            continue
        if entry.get("suppressed_opening_id") is not None:
            entry["suppressed_opening_id"] = None
            changed = True
        for field in ("recent_removal", "ack"):
            fence = entry.get(field)
            if isinstance(fence, dict) and now - float(fence.get("mark", now)) > _STALE_FENCE_SECONDS:
                entry[field] = None
                changed = True
    return changed


def reconcile(project: Project, observed_cards: Optional[Iterable[Card]] = None, *,
              archived_lists: Optional[set[str]] = None) -> None:
    """Reconcile fast-poll title indicators for all due cards (fast-poll-indicator T§2–§3)."""
    from kankan import fastpoll
    now = time.time()
    openings = fastpoll.open_openings(project, now)
    entries = view(project).entries
    observed = {card.id: card for card in observed_cards} if observed_cards is not None else {}
    for card_id in sorted(openings.keys() | entries.keys()):
        entry = entries.get(card_id, {})
        manual = _observed_manual_removal(card_id, entry, openings, observed, project)
        if not manual and not _is_due(card_id, entry, openings, now):
            continue
        _reconcile_one(project, card_id, force=manual, archived_lists=archived_lists, observed=observed.get(card_id))
    prune_now = time.time()
    current_openings = fastpoll.open_openings(project, prune_now)
    if _prune_stale(copy.deepcopy(view(project).entries), current_openings, prune_now):
        with _journal_lock(project):
            data = _load_raw(project)
            prune_now = time.time()
            current_openings = fastpoll.open_openings(project, prune_now)
            if _prune_stale(data["entries"], current_openings, prune_now):
                _save_raw(project, data)
