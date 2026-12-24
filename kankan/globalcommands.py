"""The `Global Commands` card (global-pause T): the pauses of the harnesses, mirrored from the ticks of its `Commands`
checklist into ``global-commands.json``, and the items kankan keeps there. Only the dispatcher writes them (``run``);
everything that gives work to a harness asks ``paused``."""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

from kankan import adapters, boardconfig, checklists, clock, fastpoll_titles
from kankan.boardreader import LIVE
from kankan.config import FileLockTimeout, Paths, atomic_write_json, read_json
from kankan.errors import KankanError, Status
from kankan.trello import Card, CheckItem, Checklist, Snapshot

if TYPE_CHECKING:
    from kankan.project import Project

COMMANDS = "Commands"  # the checklist's exact name
ALWAYS, SHORT, WEEK = "always", "short", "week"  # what a pause lasts for: until unticked, or a window of the usage
WINDOWS = (ALWAYS, SHORT, WEEK)  # in the order of a harness's items
_TIME = "%Y-%m-%d %H:%M"
_ITEM = re.compile(r"pause (\S+)(?: until (week|day|[0-9]+h) reset(?: \((.*)\))?)?")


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
    """The command of an item's name, None when it is none or names a harness that is not in ``harnesses``."""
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


def save(paths: Paths, pauses: Pauses) -> None:
    atomic_write_json(state_path(paths), {"pauses": {harness: windows for harness, windows in pauses.items() if windows}})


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


def wanted(harnesses: Collection[str], offered: Collection[str], pauses: Pauses, resets: Resets,
           now: float) -> list[Wanted]:
    """Step 6: the items of the card, in order. A paused window shows the end of its pause. A harness that is not
    ``offered`` only has the items of its pauses in force."""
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
        command = parse(item.name, harnesses)
        if command is not None and (command.harness, command.window) in before:
            place = (rank[(command.harness, command.window)], item.pos)
            previous = place if previous is None else max(previous, place)
    low = previous[1] if previous is not None else 0.0
    following = [item.pos for item in items if previous is None or item.pos > low]
    if not following:
        return low + _STEP if previous is not None else None
    return (low + min(following)) / 2


def _write(project: Project, card: Card, harnesses: Collection[str], offered: Collection[str], order: list[Wanted],
           due: set[Key]) -> set[Key]:
    """Bring the items of ``card`` to ``order``; unwanted items of a harness that is not ``offered`` are left alone.
    Returns the windows of ``due`` whose items have all lost the tick."""
    writer = _Writer(project, card.id)
    client = project.trello
    items = commands(card, harnesses)
    names = {entry.key: entry.name for entry in order}
    done: set[Key] = set()
    unwanted = False
    try:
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
        missing = [entry for entry in order if entry.key not in items]
        if not missing and not unwanted:
            return done
        fresh = project.board.card(card.id, LIVE)
        if fresh is None or fresh.closed:
            return done
        for checklist in (checklist for checklist in fresh.checklists if checklist.name == COMMANDS):
            for item in checklist.items:
                command = parse(item.name, harnesses)
                # a tick given since the snapshot is mirrored by the next cycle
                if (command is not None and command.harness in offered
                        and (command.harness, command.window) not in names and not _ticked(item)):
                    writer.attempt("delete", partial(client.delete_check_item, checklist.id, item.id, card_id=card.id))
        present = commands(fresh, harnesses)
        missing = [entry for entry in missing if entry.key not in present]
        if missing:
            _create(writer, fresh, harnesses, order, missing)
    except _Stop:
        pass
    return done


def _create(writer: _Writer, card: Card, harnesses: Collection[str], order: list[Wanted], missing: list[Wanted]
            ) -> None:
    client = writer.project.trello
    target = min((checklist for checklist in card.checklists if checklist.name == COMMANDS),
                 key=lambda checklist: checklist.pos, default=None)
    if target is None:
        created: list[Checklist] = []
        if not writer.attempt("checklist", lambda: created.append(client.create_checklist(card.id, COMMANDS))):
            return
        target = created[0]
    items = list(target.items)
    for entry in missing:
        create = partial(client.create_check_item, target.id, entry.name, entry.ticked,
                         _position(items, order, entry.key, harnesses), card_id=card.id)
        writer.attempt("create", lambda: items.append(create()))


def _find(project: Project, cards: Collection[Card]) -> list[Card]:
    journal = fastpoll_titles.view(project)
    return [card for card in cards if not card.closed
            and fastpoll_titles.effective_name(card, journal) == boardconfig.GLOBAL_TITLE]


def _created(project: Project, list_id: str) -> list[Card]:
    """Create the missing card, unless the setting cards are being built: the next cycle tries again."""
    from kankan import settings_setup
    try:
        settings_setup.ensure_global_card(project, write=True, blocking=False)
        return _find(project, project.board.settings_cards(list_id, LIVE).cards)
    except FileLockTimeout:
        return []


def run(project: Project, snapshot: Snapshot) -> None:
    """The step ``global_commands`` of every dispatcher cycle: the ticks of the card become the pauses in force, the
    pauses whose time has come lose their tick, and the items show the resets last read. Without the card, or with two,
    the pauses go on as they are and still end at their time (``paused``)."""
    from kankan import boardsettings, usage
    list_id = project.cfg.lists["kankan"]
    kankan_list = snapshot.lists.get(list_id)
    if kankan_list is None or kankan_list.closed:
        return
    found = _find(project, [card for card in snapshot.cards.values() if card.list_id == list_id])
    if not found:
        found = _created(project, list_id)
    if len(found) != 1:
        return
    card = found[0]
    now = clock.now().timestamp()
    offered = list(boardsettings.adapters_for(project))
    resets = usage.resets(project)
    before, pauses = load(project.paths), load(project.paths)
    # a harness that is missing or has no adapter any more still has its items recognized
    harnesses = list(dict.fromkeys([*adapters.adapter_types(project.main_checkout, installed_only=False), *before]))
    items = commands(card, harnesses)
    mirror(pauses, items, resets)
    due = expire(pauses, items, now)
    follow(pauses, resets, now)
    _save(project, before, pauses)
    done = _write(project, card, harnesses, offered, wanted(harnesses, offered, pauses, resets, now), due)
    if done:
        before = load(project.paths)
        for harness, window in done:
            del pauses[harness][window]
        _save(project, before, pauses)


def _in_force(pauses: Pauses) -> dict[str, Optional[float]]:
    """``ends`` for the log: by the ``ended`` marks, not the clock, so that no end goes unlogged between cycles."""
    result: dict[str, Optional[float]] = {}
    for harness, windows in pauses.items():
        live = {window: entry for window, entry in windows.items() if not entry.get("ended")}
        if live:
            result[harness] = None if ALWAYS in live else max(entry["until"] for entry in live.values())
    return result


def _save(project: Project, before: Pauses, pauses: Pauses) -> None:
    """Write the state when it changed, and log the harnesses whose pause began or ended."""
    after = {harness: windows for harness, windows in pauses.items() if windows}
    if after == before:
        return
    save(project.paths, after)
    had, has = _in_force(before), _in_force(after)
    for harness in sorted(set(has) - set(had)):
        project.log("harness_paused", harness=harness, until=has[harness])
    for harness in sorted(set(had) - set(has)):
        project.log("harness_resumed", harness=harness, until=had[harness])
