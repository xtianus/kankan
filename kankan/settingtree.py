"""Choice trees of the setting cards (setting-tree T§1, T§2): pure functions with no I/O.

A checklist of a setting card names one harness; its items are the **shown path** of the chosen agent type, one
ticked item per level (family, version, variant, effort), followed while the path is incomplete by the unticked
options of the next shown level. A level whose options have a single value is chosen automatically and never shown.
``read`` tells what a checklist holds and the layout kankan wants for it; ``edits`` gives the writes that bring the
checklist to that layout (setting-tree T§4 step 4)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Optional, Protocol, Sequence

from kankan import messages

BASE = "base"  # the shown variant of a model without one, in a version that mixes both
LEVELS: tuple[str, ...] = ("family", "version", "variant", "effort")
# agents T§2.3: harness, family, version digits, variant, effort
_TYPE = re.compile(r"([a-z][a-z0-9]*)-([a-z]+)(\d*)([a-z]*)-([a-z]+)")

Step = tuple[str, str]  # (level, item name)
Path = tuple[Step, ...]
Layout = tuple[tuple[str, bool], ...]  # (item name, ticked)


def _normal(name: str) -> str:
    """``boardconfig.item_name``: the item name without whitespace (not imported, boardconfig imports this module)."""
    return re.sub(r"\s+", "", name)


@dataclass(frozen=True)
class Options:
    """The options of one shown level, in the tree's order."""
    level: str
    values: tuple[str, ...]


@dataclass(frozen=True)
class _Entry:
    name: str
    parts: dict[str, str]


class Tree:
    """The tree of the types one checklist offers, in the adapter's order (first appearance at every level)."""

    def __init__(self, offered: tuple[str, ...], entries: tuple[_Entry, ...]) -> None:
        self.offered = offered
        self._entries = entries

    @classmethod
    def of(cls, offered: Iterable[str]) -> Tree:
        names = tuple(offered)
        entries = []
        for name in names:
            found = _TYPE.fullmatch(name)
            if found is not None:
                _, family, digits, variant, effort = found.groups()
                entries.append(_Entry(name, {"family": family, "version": digits, "variant": variant,
                                             "effort": effort}))
        return cls(names, tuple(entries))

    @staticmethod
    def _values(entries: Sequence[_Entry], level: str) -> list[str]:
        return list(dict.fromkeys(entry.parts[level] for entry in entries))

    @staticmethod
    def _shown(level: str, value: str) -> str:
        return BASE if level == "variant" and value == "" else value

    def _walk(self, path: Path) -> tuple[bool, list[_Entry], Optional[Options]]:
        """Whether ``path`` is a valid shown path, the types it leaves, and the options of the next shown level."""
        entries = list(self._entries)
        index = 0
        for level in LEVELS:
            values = self._values(entries, level)
            if len(values) <= 1:
                continue  # chosen automatically
            shown = tuple(self._shown(level, value) for value in values)
            if index == len(path):
                return True, entries, Options(level, shown)
            step_level, item = path[index]
            if step_level != level or item not in shown:
                return False, [], None
            value = values[shown.index(item)]
            entries = [entry for entry in entries if entry.parts[level] == value]
            index += 1
        return index == len(path) and len(entries) == 1, entries, None

    def valid(self, path: Path) -> bool:
        return self._walk(path)[0]

    def options(self, path: Path) -> Optional[Options]:
        """The options of the next shown level after ``path``; None when the path names one type or is not valid."""
        valid, _, options = self._walk(path)
        return options if valid else None

    def complete(self, path: Path) -> Optional[str]:
        """The type named by ``path`` when it is complete, otherwise None."""
        valid, entries, options = self._walk(path)
        return entries[0].name if valid and options is None else None

    def path_of(self, type_name: str) -> Path:
        """The shown path of an offered type: its values at the levels not chosen automatically."""
        entry = next((e for e in self._entries if e.name == type_name), None)
        if entry is None:
            raise ValueError(f"{type_name} is not offered")
        entries = list(self._entries)
        path: list[Step] = []
        for level in LEVELS:
            if len(self._values(entries, level)) > 1:
                path.append((level, self._shown(level, entry.parts[level])))
            entries = [e for e in entries if e.parts[level] == entry.parts[level]]
        return tuple(path)

    def deeper(self, path: Path, level: str) -> set[str]:
        """The item names the tree shows at some level below ``level`` among the types that ``path`` leaves."""
        _, entries, _ = self._walk(path)
        below = LEVELS[LEVELS.index(level) + 1:]
        return {self._shown(lv, entry.parts[lv]) for entry in entries for lv in below}

    def layout(self, path: Path) -> Layout:
        """The items kankan wants for ``path``: the path ticked, then the next shown level unticked."""
        options = self.options(path)
        return tuple((item, True) for _, item in path) + \
            tuple((item, False) for item in (options.values if options else ()))


def truncated(tree: Tree, items: Iterable[tuple[str, bool, float]]) -> Optional[Path]:
    """Setting-tree T§7 (``doctor``): the path of a checklist cut before its first ticked item that is not an option
    of its position, a withdrawn value or an item added by hand; None when there is none, or when that item is an
    option of a level already chosen (two ticks at one level, left to the user)."""
    path: Path = ()
    earlier: list[Options] = []
    for raw, ticked, _ in sorted(items, key=lambda item: item[2]):
        name = _normal(raw)
        if not ticked:
            continue
        options = tree.options(path)
        if options is not None and name in options.values:
            path = path + ((options.level, name),)
            earlier.append(options)
        elif any(name in o.values for o in earlier):
            return None
        else:
            return path
    return None


def names_path(type_name: str, ticked: Sequence[str]) -> bool:
    """Whether the ticked item names, in position order, are a complete shown path of ``type_name`` in some tree: its
    values in level order, ending with its effort. It recognizes the path of a type the adapter no longer offers
    (setting-tree T§7), whose tree is gone."""
    found = _TYPE.fullmatch(type_name)
    if found is None or not ticked:
        return False
    _, family, digits, variant, effort = found.groups()
    values = [family, digits, variant or BASE, effort]
    names = [_normal(name) for name in ticked]
    position = 0
    for name in names:
        while position < len(values) and values[position] != name:
            position += 1
        if position == len(values):
            return False
        position += 1
    return names[-1] == effort


@dataclass(frozen=True)
class TreeRead:
    """What a checklist holds. ``kind``: ``flat`` (full-type items of the earlier layout), ``complete``,
    ``incomplete``, ``empty`` or ``invalid`` (with ``problem``). ``layout`` is empty for ``flat`` and ``invalid``."""
    kind: str
    path: Path = ()
    type: Optional[str] = None
    problem: Optional[str] = None
    layout: Layout = ()


def read(tree: Tree, items: Iterable[tuple[str, bool, float]], harness: str) -> TreeRead:
    """Setting-tree T§2: read a checklist's ``(name, ticked, pos)`` items. The ticked items, in position order, extend
    the path one level at a time. Unticked items never do. A ticked item at a deeper level after an unticked option of
    the open level is an orphan of an untick: the path ends there and the orphans are left out of the layout."""
    ordered = sorted(items, key=lambda item: item[2])
    if any("-" in _normal(name) for name, _, _ in ordered):
        return TreeRead("flat")
    path: Path = ()
    earlier: list[Options] = []  # the options of the levels already chosen
    unticked_option = False  # an unticked option of the open level was seen since the path last grew
    ended: Optional[set[str]] = None  # once the path ended at an untick: the names of its possible orphans

    def invalid(problem: str) -> TreeRead:
        return TreeRead("invalid", path, problem=problem)

    for raw, ticked, _ in ordered:
        name = _normal(raw)
        options = tree.options(path) if ended is None else None
        if not ticked:
            if options is not None and name in options.values:
                unticked_option = True
            continue
        if ended is not None:
            if name in ended:
                continue
            return invalid(messages.SETTINGS_NOT_OFFERED.format(harness=harness, item=raw.strip()))
        if options is not None and name in options.values:
            path = path + ((options.level, name),)
            earlier.append(options)
            unticked_option = False
            continue
        twice = next((o for o in earlier if name in o.values), None)
        if twice is not None:
            return invalid(messages.SETTINGS_TREE_TWO_TICKS.format(harness=harness, level=twice.level))
        if options is not None and unticked_option and name in tree.deeper(path, options.level):
            ended = tree.deeper(path, options.level)
            continue
        return invalid(messages.SETTINGS_NOT_OFFERED.format(harness=harness, item=raw.strip()))
    layout = tree.layout(path)
    name_of = tree.complete(path)
    if name_of is not None:
        return TreeRead("complete", path, name_of, layout=layout)
    return TreeRead("incomplete" if path else "empty", path, layout=layout)


class Item(Protocol):
    """What ``edits`` reads of a check item (``trello.CheckItem`` fits)."""
    @property
    def id(self) -> str: ...
    @property
    def name(self) -> str: ...
    @property
    def state(self) -> str: ...
    @property
    def pos(self) -> float: ...


@dataclass(frozen=True)
class Op:
    """One write: ``create`` (``name``, ``ticked``, ``pos``), ``tick`` (``item_id``, ``ticked``; False unticks),
    ``move`` (``item_id``, ``pos``) or ``delete`` (``item_id``)."""
    kind: str
    name: str = ""
    ticked: bool = False
    pos: float = 0.0
    item_id: str = ""


def edits(items: Sequence[Item], layout: Sequence[tuple[str, bool]], *, tick_path: bool = False,
          step: int = 1024) -> list[Op]:
    """Setting-tree T§4 step 4: the writes that bring ``items`` to ``layout``. Each layout entry takes the first unused
    item of its name, preferring one with the same tick state; the missing ones are created, the matched ones moved
    to their position and the others deleted. Without ``tick_path`` nothing is ticked or unticked and creations are
    unticked: the ticks are the user's. With it (kankan's own paths, the flat conversion), the layout's ticks are
    written, and the layout goes before the items to delete. Creations and ticks come first, then moves, then the
    deletions, ticked items last, so an interrupted run converges (setting-tree T§6, T§7)."""
    used: set[int] = set()
    matched: list[Optional[int]] = []
    for name, ticked in layout:
        state = "complete" if ticked else "incomplete"
        candidates = [i for i, item in enumerate(items) if i not in used and _normal(item.name) == name]
        pick = next((i for i in candidates if items[i].state == state), candidates[0] if candidates else None)
        if pick is not None:
            used.add(pick)
        matched.append(pick)
    rest = [item for i, item in enumerate(items) if i not in used]
    count = len(layout)
    if tick_path and rest:
        lowest = min(item.pos for item in rest)
        positions = [lowest * (i + 1) / (count + 1) for i in range(count)]
    else:
        positions = [float((i + 1) * step) for i in range(count)]
    first: list[Op] = []
    moves: list[Op] = []
    for (name, ticked), pick, pos in zip(layout, matched, positions):
        if pick is None:
            first.append(Op("create", name=name, ticked=ticked and tick_path, pos=pos))
            continue
        item = items[pick]
        if tick_path and (item.state == "complete") != ticked:
            first.append(Op("tick", ticked=ticked, item_id=item.id))
        if item.pos != pos:
            moves.append(Op("move", pos=pos, item_id=item.id))
    deletes = [Op("delete", item_id=item.id) for item in sorted(rest, key=lambda item: item.state == "complete")]
    return first + moves + deletes
