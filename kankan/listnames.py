"""The names kankan gives its lists: the ``list_prefix`` setting, one space, then the list's name (``kk: Analysis``).

The prefix is informative only: kankan identifies its lists by their IDs. It names the lists kankan creates, it is
tried first when a list without a saved ID is adopted by name, and ``kankan init`` renames kankan's lists that carry
the old prefix when the user answers a new one (:func:`renames`)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, List, Tuple

from kankan import tune
from kankan.config import LIST_KEYS, LIST_NAMES

if TYPE_CHECKING:
    from kankan.config import Config
    from kankan.trello import Snapshot


def join(prefix: str, name: str) -> str:
    """``name`` after ``prefix`` and exactly one space; ``name`` alone without a prefix."""
    prefix = prefix.strip()
    return f"{prefix} {name}" if prefix else name


def title(key: str, prefix: str) -> str:
    """The name kankan gives the list of ``key`` (a key of ``config.LIST_NAMES``)."""
    return join(prefix, LIST_NAMES[key])


def adoption_names(key: str, prefix: str, old_prefix: str) -> Tuple[str, ...]:
    """The names under which an open list without a saved ID is adopted for ``key``, preferred first."""
    return tuple(dict.fromkeys((title(key, prefix), title(key, old_prefix), LIST_NAMES[key])))


def current(repo: Path) -> str:
    """The ``list_prefix`` in force in the main checkout ``repo``."""
    value: str = tune.Settings.load(repo).get("list_prefix")
    return value


def renames(cfg: Config, snap: Snapshot, old: str, new: str) -> List[Tuple[str, str]]:
    """``(list ID, new name)`` of kankan's open lists (``cfg.lists``) that carry the prefix ``old``, in the default
    order, when the prefix changes to ``new``: the rest of the name is kept. With no old prefix every kankan list
    matches, except one that already starts with the new prefix. The user's own lists never match."""
    old, new = old.strip(), new.strip()
    if old == new:
        return []
    result: List[Tuple[str, str]] = []
    for key in LIST_KEYS:
        lst = snap.lists.get(cfg.lists.get(key, ""))
        if lst is None or lst.closed:
            continue
        if old:
            if not lst.name.startswith(old + " "):
                continue
            rest = lst.name[len(old) + 1:]
        else:
            if lst.name.startswith(new + " "):
                continue
            rest = lst.name
        result.append((lst.id, join(new, rest)))
    return result
