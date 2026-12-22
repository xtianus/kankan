"""Implementation order and overlapping cards (workflow technical §12): the affected files of a plan, the intersection of
two globs and the dispatch rule that makes a card wait for an earlier started card it overlaps. The segment matcher
(``path_matches``) is shared with the verification policy (workflow technical §10.2).

The file readers use Git and cache results for committed plans and integration branch tips. A card is described to
``waits_for`` by an ``OverlapInput``, so this module knows no card record.
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

from kankan import gitutil
from kankan.config import atomic_write_json, file_lock

# ---------------------------------------------------------------------- affected files (§12.2)

_HEADING = "## Affected files"
_ITEM = re.compile(r"^\s*[-*+]\s+(.+?)\s*$")


def parse_affected_files(text: str) -> list[str]:
    """The items of the plan's first ``## Affected files`` section: the bullets up to the next line that starts with
    ``#``, each stripped of one pair of surrounding backticks and of a leading ``./``; empty items are ignored. No
    section, or one without items, is the empty list."""
    lines = text.splitlines()
    start = next((index for index, line in enumerate(lines) if line.rstrip() == _HEADING), None)
    if start is None:
        return []
    items: list[str] = []
    for line in lines[start + 1:]:
        if line.startswith("#"):
            break
        found = _ITEM.match(line)
        if found is None:
            continue
        item = found.group(1)
        if len(item) >= 2 and item[0] == "`" and item[-1] == "`":
            item = item[1:-1].strip()
        item = item.removeprefix("./")
        if item:
            items.append(item)
    return items


def affected_files(repo: Path, branch_tip: str, plan_path: str, cache_path: Path, *,
                   on_unreadable: Optional[Callable[[str], None]] = None) -> list[str]:
    """The affected files of the plan at ``plan_path`` as committed at ``branch_tip`` (never the worktree's copy). The
    parse is cached in ``cache_path`` (``affected-files.json``) by the blob id of the plan, so each version of a plan is
    parsed once. A plan that cannot be read (no such commit or path) gives no files, is not cached, and its reason is
    passed to ``on_unreadable`` so the dispatcher can log it."""
    blob = gitutil.rev(repo, f"{branch_tip}:{plan_path}")
    shown = gitutil.run_bytes(repo, ["cat-file", "blob", blob], check=False) if blob else None
    if blob is None or shown is None or shown.returncode != 0:
        if on_unreadable is not None:
            on_unreadable(f"the plan {plan_path} cannot be read at {branch_tip}")
        return []
    cache = _read_cache(cache_path)
    stored = cache.get(blob)
    if isinstance(stored, list) and all(isinstance(item, str) for item in stored):
        return list(stored)
    files = parse_affected_files(shown.stdout.decode("utf-8", "replace"))
    _cache_entry(cache_path, blob, files)
    return files


def _read_cache(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _cache_entry(path: Path, key: str, value: object) -> None:
    with file_lock(path.with_suffix(".lock"), timeout=30, what="affected files cache lock"):
        cache = _read_cache(path)
        cache[key] = value
        atomic_write_json(path, cache, sort_keys=False)


def small_files(repo: Path, branch: str, limit: int, cache_path: Path) -> frozenset[str]:
    """The blob paths at the integration branch tip whose size is at most ``limit`` bytes."""
    if limit == 0:
        return frozenset()
    tip = gitutil.rev(repo, f"refs/heads/{branch}")
    if tip is None:
        return frozenset()
    key = f"small:{branch}"
    stored = _read_cache(cache_path).get(key)
    if isinstance(stored, dict) and stored.get("tip") == tip and stored.get("limit") == limit:
        paths = stored.get("paths")
        if isinstance(paths, list) and all(isinstance(path, str) for path in paths):
            return frozenset(paths)
    tree = gitutil.run_bytes(repo, ["ls-tree", "-r", "-l", "-z", tip], check=False)
    if tree.returncode != 0:
        return frozenset()
    small = []
    for row in tree.stdout.split(b"\0"):
        if not row:
            continue
        metadata, path = row.split(b"\t", 1)
        _, kind, _, size = metadata.split()
        if kind == b"blob" and int(size) <= limit:
            small.append(path.decode("utf-8", "surrogateescape"))
    _cache_entry(cache_path, key, {"tip": tip, "limit": limit, "paths": small})
    return frozenset(small)


# ---------------------------------------------------------------------- glob intersection (§12.4)

# The characters an atom accepts: (negated, inclusive code point ranges). Every character is (True, ()).
_Chars = tuple[bool, tuple[tuple[int, int], ...]]
_EVERY: _Chars = (True, ())


@dataclass(frozen=True)
class _Atom:
    """One position of a segment pattern: ``*`` (any run of characters, ``star``), ``?``, a class or a literal."""
    star: bool
    chars: _Chars


# A segment is its atoms, or None for the multi-segment wildcard ``**``.
_Segment = Optional[tuple[_Atom, ...]]


def _literal(char: str) -> _Atom:
    return _Atom(False, (False, ((ord(char), ord(char)),)))


def _class(pattern: str, start: int) -> tuple[_Atom, int] | None:
    """The class that opens at ``pattern[start] == '['`` and the index after its ``]``; None when it is never closed."""
    index = start + 1
    negated = index < len(pattern) and pattern[index] in "!^"
    index += negated
    ranges: list[tuple[int, int]] = []
    first = True
    while index < len(pattern):
        char = pattern[index]
        if char == "]" and not first:
            return _Atom(False, (negated, tuple(ranges))), index + 1
        if index + 2 < len(pattern) and pattern[index + 1] == "-" and pattern[index + 2] != "]":
            ranges.append((ord(char), ord(pattern[index + 2])))
            index += 3
        else:
            ranges.append((ord(char), ord(char)))
            index += 1
        first = False
    return None


def _atoms(pattern: str, literal: bool) -> tuple[_Atom, ...]:
    atoms: list[_Atom] = []
    index = 0
    while index < len(pattern):
        char = pattern[index]
        index += 1
        if literal:
            atoms.append(_literal(char))
        elif char == "*":
            if not atoms or not atoms[-1].star:  # ``**`` inside a segment is one ``*``
                atoms.append(_Atom(True, _EVERY))
        elif char == "?":
            atoms.append(_Atom(False, _EVERY))
        elif char == "[" and (closed := _class(pattern, index - 1)) is not None:
            atom, index = closed
            atoms.append(atom)
        elif char == "\\" and index < len(pattern):
            atoms.append(_literal(pattern[index]))
            index += 1
        else:
            atoms.append(_literal(char))
    return tuple(atoms)


@lru_cache(maxsize=4096)
def _segments(pattern: str, literal: bool = False) -> tuple[_Segment, ...]:
    """The segments of a path or glob: split on ``/``, empty and ``.`` segments dropped; a segment that is exactly
    ``**`` is the multi-segment wildcard (a literal path has none)."""
    parts = [part for part in pattern.split("/") if part not in ("", ".")]
    return tuple(None if part == "**" and not literal else _atoms(part, literal) for part in parts)


def _not_covered(low: int, high: int, excluded: Sequence[tuple[int, int]]) -> bool:
    """Whether some code point of ``low..high`` lies outside every excluded range. The smallest such point is ``low``
    or the point after an excluded range."""
    return any(low <= point <= high and not any(start <= point <= end for start, end in excluded)
               for point in [low] + [end + 1 for _, end in excluded])


def _intersect(first: _Chars, second: _Chars) -> bool:
    """Whether some character is in both sets."""
    (first_negated, first_ranges), (second_negated, second_ranges) = first, second
    if first_negated and second_negated:
        return True  # two cofinite sets always meet
    if not first_negated and not second_negated:
        return any(a <= d and c <= b for a, b in first_ranges for c, d in second_ranges)
    included, excluded = (second_ranges, first_ranges) if first_negated else (first_ranges, second_ranges)
    return any(_not_covered(low, high, excluded) for low, high in included)


@lru_cache(maxsize=65536)
def _segments_intersect(first: tuple[_Atom, ...], second: tuple[_Atom, ...]) -> bool:
    """Whether some string matches both segment patterns: a breadth-first search over the pairs of positions of the two
    patterns, bounded by the product of their lengths. A star may match nothing (the position advances) or one more
    character both patterns accept (the position stays)."""
    start = (0, 0)
    seen = {start}
    queue = [start]
    while queue:
        i, j = queue.pop()
        if i == len(first) and j == len(second):
            return True
        moves = []
        if i < len(first) and first[i].star:
            moves.append((i + 1, j))
        if j < len(second) and second[j].star:
            moves.append((i, j + 1))
        if i < len(first) and j < len(second) and _intersect(first[i].chars, second[j].chars):
            moves.append((i if first[i].star else i + 1, j if second[j].star else j + 1))
        for move in moves:
            if move not in seen:
                seen.add(move)
                queue.append(move)
    return False


def _match(first: tuple[_Segment, ...], second: tuple[_Segment, ...]) -> bool:
    """``match(a, b)`` of §12.4 over two segment lists: both empty is true; a ``**`` in either list matches zero segments
    (dropped) or one segment of the other list (kept, the other's segment dropped, another ``**`` included); otherwise
    the first segments must intersect and the rests must match."""
    @lru_cache(maxsize=None)
    def go(i: int, j: int) -> bool:
        if i == len(first) and j == len(second):
            return True
        a = first[i] if i < len(first) else ()
        b = second[j] if j < len(second) else ()
        if i < len(first) and a is None:
            if go(i + 1, j) or (j < len(second) and go(i, j + 1)):
                return True
        if j < len(second) and b is None:
            if go(i, j + 1) or (i < len(first) and go(i + 1, j)):
                return True
        if a is None or b is None or i == len(first) or j == len(second):
            return False
        return _segments_intersect(a, b) and go(i + 1, j + 1)

    return go(0, 0)


def patterns_overlap(first: str, second: str) -> bool:
    """Whether some path matches both patterns (paths or globs: ``*`` any run of characters inside a segment, ``?`` one
    character, ``[…]`` a class, ``**`` any number of segments, as in Git pathspecs). Exact for the subset of Git's
    wildmatch used in affected files."""
    return _match(_segments(first), _segments(second))


def path_matches(pattern: str, path: str) -> bool:
    """Whether the glob ``pattern`` matches the repository path ``path`` (the path's characters are literal). This is
    the pathspec matcher of the verification policy (workflow technical §10.2)."""
    return _match(_segments(pattern), _segments(path, True))


def has_glob(entry: str) -> bool:
    return any(char in entry for char in "*?[")


@lru_cache(maxsize=65536)
def _segment_covers(pattern: tuple[_Atom, ...], entry: tuple[_Atom, ...]) -> bool:
    """Prove coverage by aligning character atoms and letting a star absorb whole entry atoms."""
    @lru_cache(maxsize=None)
    def go(i: int, j: int) -> bool:
        if i == len(pattern):
            return j == len(entry)
        atom = pattern[i]
        if atom.star:
            return go(i + 1, j) or (j < len(entry) and go(i, j + 1))
        if j == len(entry) or entry[j].star:
            return False
        chars = entry[j].chars
        negated, ranges = atom.chars
        if _intersect(chars, (not negated, ranges)):
            return False
        return go(i + 1, j + 1)

    return go(0, 0)


@lru_cache(maxsize=4096)
def covers(pattern: str, entry: str) -> bool:
    """Whether an ignore pattern can be shown to match every path named by an entry."""
    if not has_glob(entry):
        return path_matches(pattern, entry)
    first, second = _segments(pattern), _segments(entry)

    @lru_cache(maxsize=None)
    def go(i: int, j: int) -> bool:
        if i == len(first):
            return j == len(second)
        segment = first[i]
        if segment is None:
            return go(i + 1, j) or (j < len(second) and go(i, j + 1))
        if j == len(second) or (other := second[j]) is None:
            return False
        return _segment_covers(segment, other) and go(i + 1, j + 1)

    return go(0, 0)


def exclude(files: Sequence[str], ignore: Sequence[str], small: frozenset[str]) -> list[str]:
    """Keep the plan entries that participate in the overlap check, in plan order."""
    return [entry for entry in files if (entry not in small or has_glob(entry))
            and not any(covers(pattern, entry) for pattern in ignore)]


# ---------------------------------------------------------------------- the dispatch rule (§12.3)

@dataclass(frozen=True)
class OverlapInput:
    """What the dispatch rule needs to know about one card, whatever its list.

    ``claim_order`` is None until the card is first given to an implementer; ``integration_branch`` is the branch of the
    card's record, None while the record has none, in which case ``label_branch`` (the branch of the card's
    ``integration:`` label, or the default integration branch) counts. ``files`` are the card's affected files. Only a
    task card (not a question or a merge request) overlaps anything, and only a card in ``Implementation`` waits.
    An opted-in card does not wait, but its files still block later cards once it has a claim order."""
    card_id: str
    short_link: str
    files: Sequence[str]
    label_branch: str
    claim_order: Optional[int] = None
    integration_branch: Optional[str] = None
    in_implementation: bool = False
    task: bool = True
    skip_affected_files_check: bool = False


def _branch(card: OverlapInput) -> str:
    return card.integration_branch or card.label_branch


@dataclass(frozen=True)
class Wait:
    """The earlier card blocking a waiter's plan and the waiter's shared entries in plan order."""

    short_link: str
    card_id: str
    shared: tuple[str, ...]


def waits_for(cards: Sequence[OverlapInput]) -> dict[str, Wait]:
    """The cards of ``Implementation`` that wait, each mapped to its blocker and shared plan entries. A task card *C*
    waits for a started card *D* (a task card with a claim order, in any list, ``Normalization`` included) when *D*'s
    order is lower than *C*'s (an unstarted card counts as claimed now, so it waits for every started card it overlaps;
    two unstarted cards never hold each other back), they have the same integration branch, and an affected file of
    each overlaps one of the other's. When several cards hold *C* back, the earliest claim is named. The caller leaves
    out the cards on `HOLD` (``workflow.overlaps``). An opted-in card does not wait, but remains a blocker for
    later cards when it has a claim order."""
    started = sorted(((card.claim_order, card) for card in cards if card.task and card.files and card.claim_order is not None),
                     key=lambda pair: pair[0])  # earliest claim first
    waiting: dict[str, Wait] = {}
    for card in cards:
        if not (card.in_implementation and card.task and card.files) or card.skip_affected_files_check:
            continue
        order = math.inf if card.claim_order is None else card.claim_order
        for other_order, other in started:
            if other_order >= order:
                break
            if other.card_id == card.card_id or _branch(other) != _branch(card):
                continue
            shared = tuple(mine for mine in dict.fromkeys(card.files)
                           if any(patterns_overlap(mine, theirs) for theirs in other.files))
            if shared:
                waiting[card.card_id] = Wait(other.short_link, other.card_id, shared)
                break
    return waiting
