"""The `Global Commands` card (global-pause T, usage-reserve T§3): the pauses and the usage reserves of the harnesses,
mirrored from the ticks of its `Commands` checklist into ``global-commands.json``, and the items kankan keeps there. Only
the dispatcher writes them (``run``); everything that gives work to a harness asks ``paused`` and ``reserve``."""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

from kankan import adapters, boardconfig, checklists, clock, fastpoll_titles, turbo
from kankan.boardreader import LIVE
from kankan.config import FileLockTimeout, Paths, atomic_write_json, read_json
from kankan.errors import KankanError, Status
from kankan.trello import Card, CheckItem, Checklist, Snapshot

if TYPE_CHECKING:
    from kankan.project import Project

COMMANDS = "Commands"  # the checklist's exact name
TURBO_KEY = ("", "turbo")  # placed first in `Commands`, ahead of every harness item (turbo-mode T§6.1)
ALWAYS, SHORT, WEEK = "always", "short", "week"  # what a pause lasts for: until unticked, or a window of the usage
WINDOWS = (ALWAYS, SHORT, WEEK)  # in the order of a harness's items
RESERVE = "reserve"  # the key of a harness's `reserve` item, which follows its pauses (usage-reserve T§3)
_RESERVE_ITEM = re.compile(r"reserve (\S+) usage above [0-9]+%")
_TIME = "%Y-%m-%d %H:%M"
_ITEM = re.compile(r"pause (\S+)(?: until (week|day|[0-9]+h) reset(?: \((.*)\))?)?")
_started: set[str] = set()  # project kankan_dir strings that have already run one cycle (turbo-mode T§6.2)


# ---------------------------------------------------------------------- the items' names (T§2)

@dataclass(frozen=True)
class Command:
    """What an item's name asks for: ``name`` is the window's name in it (`5h`, `day`, `week`) and ``until`` the time
    it shows, both None for ``always``; ``until`` is also None when the time cannot be read."""
    harness: str
    window: str
    name: Optional[str] = None
    until: Optional[float] = None


def local(when: float) -> str:
    """A time as kankan shows it: local, to the minute."""
    return datetime.fromtimestamp(when).strftime(_TIME)


def rounded(when: float) -> float:
    """The nearest minute: harnesses report the same reset some seconds apart."""
    return math.floor(when / 60 + 0.5) * 60.0


def parse(item: str, harnesses: Collection[str]) -> Optional[Command]:
    """The command of an item's name, None when it is none or names a harness that is not in ``harnesses``. A `reserve`
    item's number is not read: the limit always comes from the settings."""
    reserve = _RESERVE_ITEM.fullmatch(item.strip())
    if reserve is not None:
        return Command(reserve.group(1), RESERVE) if reserve.group(1) in harnesses else None
    found = _ITEM.fullmatch(item.strip())
    if found is None or found.group(1) not in harnesses:
        return None
    harness, name, shown = found.groups()
    if name is None:
        return Command(harness, ALWAYS)
    until: Optional[float] = None
    if shown is not None:
        try:
            until = datetime.strptime(shown.strip(), _TIME).timestamp()
        except (ValueError, OverflowError, OSError):
            until = None
    return Command(harness, WEEK if name == "week" else SHORT, name, until)


def item_name(harness: str, name: Optional[str] = None, until: Optional[float] = None) -> str:
    """The name of an item; without ``name`` the one of the pause without an end."""
    if name is None or until is None:
        return f"pause {harness}"
    return f"pause {harness} until {name} reset ({local(until)})"


def reserve_name(harness: str, limit: int) -> str:
    return f"reserve {harness} usage above {limit}%"


# ---------------------------------------------------------------------- the state (T§1)

# harness -> window -> {"until", "name"}, both None for ``always``; "ended": True marks an entry whose time has passed
# and that waits for its untick
Pauses = dict[str, dict[str, dict[str, Any]]]


def state_path(paths: Paths) -> Path:
    return paths.kankan_dir / "global-commands.json"


def load(paths: Paths) -> Pauses:
    """The pauses, one per ticked item; a missing or malformed file has none, and an unusable entry is left out."""
    try:
        data = read_json(state_path(paths), {})
    except (OSError, ValueError):
        return {}
    raw = data.get("pauses") if isinstance(data, dict) else None
    pauses: Pauses = {}
    for harness, windows in (raw.items() if isinstance(raw, dict) else ()):
        for window, entry in (windows.items() if isinstance(windows, dict) else ()):
            if window not in WINDOWS or not isinstance(entry, dict):
                continue
            until, name = entry.get("until"), entry.get("name")
            if window == ALWAYS:
                until = name = None
            elif isinstance(until, bool) or not isinstance(until, (int, float)) or not isinstance(name, str):
                continue
            loaded: dict[str, Any] = {"until": until, "name": name}
            if window != ALWAYS and entry.get("ended") is True:
                loaded["ended"] = True
            pauses.setdefault(harness, {})[window] = loaded
    return pauses


def load_reserves(paths: Paths) -> set[str]:
    """The harnesses whose reserve is on (usage-reserve T§3); a missing or malformed value has none."""
    try:
        data = read_json(state_path(paths), {})
    except (OSError, ValueError):
        return set()
    raw = data.get("reserves") if isinstance(data, dict) else None
    return {harness for harness in raw if isinstance(harness, str)} if isinstance(raw, list) else set()


def save(paths: Paths, pauses: Pauses, reserves: Optional[Collection[str]] = None) -> None:
    """Write the pauses and the reserves; without ``reserves`` the file keeps its own."""
    if reserves is None:
        reserves = load_reserves(paths)
    atomic_write_json(state_path(paths), {"pauses": {harness: windows for harness, windows in pauses.items() if windows},
                                          "reserves": sorted(reserves)})


def ends(pauses: Pauses, now: float) -> dict[str, Optional[float]]:
    """Harness -> when its longest pause ends, None for one without an end; a harness whose pauses have all ended is
    left out."""
    result: dict[str, Optional[float]] = {}
    for harness, windows in pauses.items():
        if ALWAYS in windows:
            result[harness] = None
            continue
        ahead = [entry["until"] for entry in windows.values() if entry["until"] > now]
        if ahead:
            result[harness] = max(ahead)
    return result


def paused(project: Project, now: Optional[float] = None) -> dict[str, Optional[float]]:
    """The paused harnesses (``ends``), from the state file only: no board read, so that agent commands can ask."""
    return ends(load(project.paths), clock.now().timestamp() if now is None else now)


# ---------------------------------------------------------------------- the dispatcher step (T§3)

Key = tuple[str, str]  # (harness, window)
Resets = Mapping[str, Mapping[str, tuple[str, float, float]]]  # ``usage.resets``
FOLLOW_MARGIN = 60.0  # a pause that ends sooner than this follows no reading, which may describe the next window
_STEP = 16384.0


@dataclass(frozen=True)
class Wanted:
    """An item the card must have, ``name`` in full."""
    key: Key
    name: str
    ticked: bool


def commands(card: Card, harnesses: Collection[str]) -> dict[Key, list[tuple[CheckItem, Command]]]:
    """The items of ``card`` that are commands, by harness and window, in board order."""
    found: dict[Key, list[tuple[CheckItem, Command]]] = {}
    for item in checklists.items(card, COMMANDS):
        command = parse(item.name, harnesses)
        if command is not None:
            found.setdefault((command.harness, command.window), []).append((item, command))
    return found


def _ticked(item: CheckItem) -> bool:
    return item.state == "complete"


def mirror(pauses: Pauses, items: Mapping[Key, list[tuple[CheckItem, Command]]], resets: Resets) -> None:
    """Step 2: a ticked window has an entry, kept when it exists, else with the latest time its items show (the known
    reset when they show none); an unticked one has none. A window without an item keeps its entry."""
    for (harness, window), group in items.items():
        ticked = [command for item, command in group if _ticked(item)]
        if not ticked:
            pauses.get(harness, {}).pop(window, None)
            continue
        if window in pauses.get(harness, {}):
            continue
        shown = [(command.until, command.name) for command in ticked if command.until is not None]
        until: Optional[float] = None
        name: Optional[str] = None
        if window != ALWAYS:
            if shown:
                until, name = max(shown, key=lambda pair: pair[0] or 0.0)
                known = resets.get(harness, {}).get(window)
                # the shown time cannot tell the two passes of a repeated hour apart
                if known is not None and until is not None and local(known[1]) == local(until):
                    until = known[1]
            elif window in resets.get(harness, {}):
                name, until, _ = resets[harness][window]
            else:
                continue
        pauses.setdefault(harness, {})[window] = {"until": until, "name": name}


def expire(pauses: Pauses, items: Mapping[Key, list[tuple[CheckItem, Command]]], now: float) -> set[Key]:
    """Step 3: the windows whose pause has ended and that still have a ticked item, which must lose the tick. Their
    entry stays until it does, so that an untick that fails is tried again and the item's name, which may show another
    time, never starts a new pause; it is marked ``ended``. The other ended entries go."""
    due: set[Key] = set()
    for harness, windows in pauses.items():
        for window, entry in list(windows.items()):
            if entry["until"] is None or entry["until"] > now:
                continue
            if any(_ticked(item) for item, _ in items.get((harness, window), [])):
                due.add((harness, window))
                entry["ended"] = True
            else:
                del windows[window]
    return due


def follow(pauses: Pauses, resets: Resets, now: float) -> None:
    """Step 4: the pauses with an end take the newest reset, except from a window that is unused, whose reset moves
    ahead at every reading, or when they end within ``FOLLOW_MARGIN`` (or have ended)."""
    for harness, windows in pauses.items():
        for window, entry in windows.items():
            known = resets.get(harness, {}).get(window)
            if known is None or entry["until"] is None or entry.get("ended") or entry["until"] - now < FOLLOW_MARGIN:
                continue
            name, reset, left = known
            if left < 100:
                entry.update(until=reset, name=name)


def mirror_reserves(reserves: set[str], items: Mapping[Key, list[tuple[CheckItem, Command]]],
                    offered: Collection[str], limits: Mapping[str, int]) -> set[str]:
    """usage-reserve T§3: an offered harness without a reserve (not in ``limits``) leaves; any other with an item is in
    exactly when one of its items is ticked, and without an item it keeps its state."""
    result = {harness for harness in reserves if harness not in offered or harness in limits}
    for (harness, window), group in items.items():
        if window != RESERVE or (harness in offered and harness not in limits):
            continue
        if any(_ticked(item) for item, _ in group):
            result.add(harness)
        else:
            result.discard(harness)
    return result


def wanted(harnesses: Collection[str], offered: Collection[str], pauses: Pauses, resets: Resets,
           now: float, limits: Mapping[str, int], reserves: Collection[str]) -> list[Wanted]:
    """Step 6: the items of the card, in order. A paused window shows the end of its pause. A harness that is not
    ``offered`` only has the items of its pauses in force. A harness in ``limits`` has its `reserve` item last."""
    result: list[Wanted] = []
    for harness in harnesses:
        entries = pauses.get(harness, {})
        if harness in offered or ALWAYS in entries:
            result.append(Wanted((harness, ALWAYS), item_name(harness), ALWAYS in entries))
        for window in (SHORT, WEEK):
            entry = entries.get(window)
            known = resets.get(harness, {}).get(window)
            if entry is not None and entry["until"] > now:
                result.append(Wanted((harness, window), item_name(harness, entry["name"], entry["until"]), True))
            elif known is not None and harness in offered:
                result.append(Wanted((harness, window), item_name(harness, known[0], known[1]), False))
        if harness in limits:
            result.append(Wanted((harness, RESERVE), reserve_name(harness, limits[harness]), harness in reserves))
    return result


class _Stop(Exception):
    """The board does not answer, or the card is gone: the next cycle goes on."""


class _Writer:
    """The writes of one step: a refused one is logged and the others go on; the next cycle derives it again."""

    def __init__(self, project: Project, card_id: str) -> None:
        self.project = project
        self.card_id = card_id

    def attempt(self, what: str, write: Callable[[], object]) -> bool:
        try:
            write()
            return True
        except KankanError as err:
            if err.status == Status.CONFIG_ERROR:
                raise
            self.project.log("global_commands_write_failed", card=self.card_id, what=what, error=err.message)
            if err.status == Status.NETWORK_ERROR:
                raise _Stop from None
            return False


def _position(items: list[CheckItem], order: list[Wanted], key: Key, harnesses: Collection[str]) -> Optional[float]:
    """Where a missing item goes among ``items``: after the last item of the nearest command before it in ``order``
    that is there, else first; None for an empty checklist."""
    before = {entry.key for entry in order[:[entry.key for entry in order].index(key)]}
    rank = {entry.key: index for index, entry in enumerate(order)}
    previous: Optional[tuple[int, float]] = None
    for item in items:
        item_key: Optional[Key]
        if turbo.matches_item(item.name):
            item_key = TURBO_KEY
        else:
            command = parse(item.name, harnesses)
            item_key = (command.harness, command.window) if command is not None else None
        if item_key is not None and item_key in before:
            place = (rank[item_key], item.pos)
            previous = place if previous is None else max(previous, place)
    low = previous[1] if previous is not None else 0.0
    following = [item.pos for item in items if previous is None or item.pos > low]
    if not following:
        return low + _STEP if previous is not None else None
    top = min(following)
    if previous is None and top <= 0:
        return top - _STEP
    return (low + top) / 2


def _write(project: Project, card: Card, harnesses: Collection[str], offered: Collection[str], order: list[Wanted],
           due: set[Key], turbo_plan: Optional[turbo.ReconcilePlan] = None) -> tuple[set[Key], Optional[str]]:
    """Bring the items of ``card`` to ``order``; unwanted items of a harness that is not ``offered`` are left alone, and
    an unwanted `reserve` item goes also when it is ticked (usage-reserve F§2). Returns the windows of
    ``due`` whose items have all lost the tick and the turbo creation/live-reread confirmation (``ticked``, ``unticked``
    or None)."""
    writer = _Writer(project, card.id)
    client = project.trello
    items = commands(card, harnesses)
    names = {entry.key: entry.name for entry in order}
    done: set[Key] = set()
    turbo_result: Optional[str] = None
    unwanted = False
    try:
        if turbo_plan is not None:
            failed_unticks: set[str] = set()
            if turbo_plan.untick_items:
                for item in turbo_plan.untick_items:
                    if turbo.in_rate_limit_backoff(project):
                        failed_unticks.add(item.id)
                        continue
                    if not writer.attempt("untick", partial(client.set_check_item, card.id, item.id, False)):
                        failed_unticks.add(item.id)
                if not failed_unticks:
                    turbo.confirm_untick(project, turbo_plan)
            if (turbo_plan.restore_tick and turbo_plan.matching and not turbo.in_rate_limit_backoff(project)
                    and not turbo.is_rate_limited(project)):
                if writer.attempt("tick", partial(client.set_check_item, card.id, turbo_plan.matching[0].id, True)):
                    turbo.confirm_restore_tick(project)
            if not turbo.in_rate_limit_backoff(project):
                for item in turbo_plan.matching:
                    if (turbo.in_rate_limit_backoff(project)
                            or (turbo_plan.want_ticked and turbo.is_rate_limited(project))):
                        break
                    if item.id in failed_unticks:
                        continue
                    if item.name.strip() != turbo_plan.name:
                        writer.attempt("rename", partial(client.rename_check_item, card.id, item.id, turbo_plan.name))
        for key, group in items.items():
            unticked = True
            for item, _ in group:
                if key in due and _ticked(item) and not writer.attempt(
                        "untick", partial(client.set_check_item, card.id, item.id, False)):
                    unticked = False
                    continue
                if key not in names:
                    unwanted = unwanted or key[0] in offered
                elif item.name.strip() != names[key]:
                    writer.attempt("rename", partial(client.rename_check_item, card.id, item.id, names[key]))
            if key in due and unticked:
                done.add(key)
        present_keys = set(items)
        if turbo_plan is not None and (turbo_plan.matching or turbo_plan.rate_limit_backoff):
            present_keys.add(TURBO_KEY)
        missing = [entry for entry in order if entry.key not in present_keys]
        if missing or unwanted:
            fresh = project.board.card(card.id, LIVE)
            if fresh is not None and not fresh.closed:
                for checklist in (checklist for checklist in fresh.checklists if checklist.name == COMMANDS):
                    for item in checklist.items:
                        command = parse(item.name, harnesses)
                        # a tick given since the snapshot is mirrored by the next cycle
                        if (command is not None and command.harness in offered
                                and (command.harness, command.window) not in names
                                and (command.window == RESERVE or not _ticked(item))):
                            writer.attempt("delete", partial(client.delete_check_item, checklist.id, item.id,
                                                             card_id=card.id))
                present = set(commands(fresh, harnesses))
                fresh_turbo = [item for item in checklists.items(fresh, COMMANDS) if turbo.matches_item(item.name)]
                if fresh_turbo:
                    present.add(TURBO_KEY)
                    if turbo_plan is not None and any(entry.key == TURBO_KEY for entry in missing):
                        if not turbo_plan.want_ticked and not any(_ticked(item) for item in fresh_turbo):
                            turbo_result = "unticked"
                        elif turbo_plan.want_ticked and all(_ticked(item) for item in fresh_turbo):
                            turbo_result = "ticked"
                missing = [entry for entry in missing if entry.key not in present]
                if missing:
                    if turbo_plan is not None and (turbo.in_rate_limit_backoff(project) or
                            (turbo_plan.want_ticked and turbo.is_rate_limited(project))):
                        missing = [entry for entry in missing if entry.key != TURBO_KEY]
                    created_turbo = _create(writer, fresh, harnesses, order, missing)
                    if created_turbo is not None:
                        turbo_result = created_turbo
                if turbo_plan is not None and turbo_result is not None:
                    turbo.confirm_create(project, turbo_plan, turbo_result)
        if turbo_plan is not None and not turbo.in_rate_limit_backoff(project):
            turbo.post_pending_comments(project, card.id, turbo_plan, writer.attempt)
    except _Stop:
        pass
    return done, turbo_result


def _create(writer: _Writer, card: Card, harnesses: Collection[str], order: list[Wanted], missing: list[Wanted]
            ) -> Optional[str]:
    client = writer.project.trello
    target = min((checklist for checklist in card.checklists if checklist.name == COMMANDS),
                 key=lambda checklist: checklist.pos, default=None)
    if target is None:
        created: list[Checklist] = []
        if not writer.attempt("checklist", lambda: created.append(client.create_checklist(card.id, COMMANDS))):
            return None
        target = created[0]
    items = list(target.items)
    turbo_result: Optional[str] = None
    for entry in missing:
        if entry.key == TURBO_KEY and (turbo.in_rate_limit_backoff(writer.project)
                                       or (entry.ticked and turbo.is_rate_limited(writer.project))):
            continue
        create = partial(client.create_check_item, target.id, entry.name, entry.ticked,
                         _position(items, order, entry.key, harnesses), card_id=card.id)
        if writer.attempt("create", lambda: items.append(create())) and entry.key == TURBO_KEY:
            turbo_result = "ticked" if entry.ticked else "unticked"
    return turbo_result


def _find(project: Project, cards: Collection[Card]) -> list[Card]:
    journal = fastpoll_titles.view(project)
    return [card for card in cards if not card.closed
            and fastpoll_titles.effective_name(card, journal) == boardconfig.GLOBAL_TITLE]


def open_cards(project: Project, snapshot: Snapshot) -> list[Card]:
    """The open `Global Commands` cards of the `kankan` list."""
    list_id = project.cfg.lists["kankan"]
    return _find(project, [card for card in snapshot.cards.values() if card.list_id == list_id])


def _created(project: Project, list_id: str) -> list[Card]:
    """Create the missing card, unless the setting cards are being built: the next cycle tries again."""
    from kankan import settings_setup
    try:
        settings_setup.ensure_global_card(project, write=True, blocking=False)
        return _find(project, project.board.settings_cards(list_id, LIVE).cards)
    except FileLockTimeout:
        return []


def run(project: Project, snapshot: Snapshot) -> None:
    """The step ``global_commands`` of every dispatcher cycle: the ticks of the card become the pauses, reserves and
    turbo choice in force, expired pauses and enforced turbo disables lose their tick, and the items show the resets
    last read, the limits and the live turbo indicator. Without the card, or with two, pauses go on as they are and
    turbo still tracks activity and config ceiling transitions."""
    from kankan import boardsettings, reserve, usage
    project_key = str(project.paths.kankan_dir)
    startup = project_key not in _started
    _started.add(project_key)
    list_id = project.cfg.lists["kankan"]
    kankan_list = snapshot.lists.get(list_id)
    if kankan_list is None or kankan_list.closed:
        turbo.tick_without_card(project, snapshot, startup=startup)
        return
    now = clock.now().timestamp()
    found = open_cards(project, snapshot)
    if not found and not turbo.in_rate_limit_backoff(project, now):
        found = _created(project, list_id)
    if len(found) != 1:
        turbo.tick_without_card(project, snapshot, startup=startup)
        return
    card = found[0]
    matching = [item for item in checklists.items(card, COMMANDS) if turbo.matches_item(item.name)]
    turbo_plan = turbo.reconcile(project, snapshot, card, matching, startup=startup)
    now = clock.now().timestamp()
    available = boardsettings.adapters_for(project)
    offered = list(available)
    every = {harness: reserve.limit(project.settings, harness) for harness in offered}
    limits = {harness: every[harness] for harness in offered
              if available[harness].usage and every[harness] < reserve.NO_RESERVE}
    resets = usage.resets(project)
    before, pauses = load(project.paths), load(project.paths)
    reserved_before = load_reserves(project.paths)
    # a harness that is missing or has no adapter any more still has its items recognized
    harnesses = list(dict.fromkeys([*adapters.adapter_types(project.main_checkout, installed_only=False), *before,
                                    *sorted(reserved_before)]))
    items = commands(card, harnesses)
    paused_items = {key: group for key, group in items.items() if key[1] != RESERVE}
    mirror(pauses, paused_items, resets)
    due = expire(pauses, paused_items, now)
    follow(pauses, resets, now)
    reserves = mirror_reserves(reserved_before, items, offered, limits)
    _save(project, before, pauses, reserved_before, reserves)
    order = [Wanted(TURBO_KEY, turbo_plan.name, turbo_plan.want_ticked),
             *wanted(harnesses, offered, pauses, resets, now, limits, reserves)]
    done, _ = _write(project, card, harnesses, offered, order, due, turbo_plan)
    if done:
        before = load(project.paths)
        for harness, window in done:
            del pauses[harness][window]
        _save(project, before, pauses, reserves, reserves)


def _in_force(pauses: Pauses) -> dict[str, Optional[float]]:
    """``ends`` for the log: by the ``ended`` marks, not the clock, so that no end goes unlogged between cycles."""
    result: dict[str, Optional[float]] = {}
    for harness, windows in pauses.items():
        live = {window: entry for window, entry in windows.items() if not entry.get("ended")}
        if live:
            result[harness] = None if ALWAYS in live else max(entry["until"] for entry in live.values())
    return result


def _save(project: Project, before: Pauses, pauses: Pauses, reserved_before: set[str], reserves: set[str]) -> None:
    """Write the state when it changed, and log the harnesses whose pause or reserve began or ended."""
    from kankan import reserve
    after = {harness: windows for harness, windows in pauses.items() if windows}
    if after == before and reserves == reserved_before:
        return
    save(project.paths, after, reserves)
    for event, changed in (("usage_reserve_on", reserves - reserved_before),
                           ("usage_reserve_off", reserved_before - reserves)):
        for harness in sorted(changed):
            project.log(event, harness=harness, limit=reserve.limit(project.settings, harness))
    had, has = _in_force(before), _in_force(after)
    for harness in sorted(set(has) - set(had)):
        project.log("harness_paused", harness=harness, until=has[harness])
    for harness in sorted(set(had) - set(has)):
        project.log("harness_resumed", harness=harness, until=had[harness])
