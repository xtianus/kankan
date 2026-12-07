"""Control cards (workflow technical §15.6): one card `Integration <branch>` per integration branch kankan owns, in the
`kankan` list while the branch has work the default integration branch lacks. This module keeps their existence,
description and placement; the ticks of their `kankan` checklist are handled by plan Task 16.

``control-cards.json`` maps branches to card IDs (``cards``) and keeps the handled tick actions (``handled``)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from kankan.config import Paths, atomic_write_json, read_json

if TYPE_CHECKING:
    pass

FILE = "control-cards.json"


def _path(paths: Paths) -> Path:
    return paths.kankan_dir / FILE


def load(paths: Paths) -> dict[str, Any]:
    """The file's content; a missing or malformed file is empty (``doctor`` reports a malformed one)."""
    try:
        data = read_json(_path(paths), {})
    except ValueError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    cards = data.get("cards")
    data["cards"] = {str(k): str(v) for k, v in cards.items() if isinstance(v, str)} if isinstance(cards, dict) else {}
    handled = data.get("handled")
    data["handled"] = [str(item) for item in handled] if isinstance(handled, list) else []
    return data


def save(paths: Paths, data: dict[str, Any]) -> None:
    atomic_write_json(_path(paths), data)


def card_ids(paths: Paths) -> frozenset[str]:
    """The IDs of the control cards: never dispatched, wherever the user moves them (workflow T§15.6)."""
    return frozenset(load(paths)["cards"].values())
