"""`Force start` (force-start T§1): which limits a tick ignores in each phase, the item on the card and the
dispatcher's step that adds and deletes it. The item is the whole state. The choice of a type and the offer test are
``dispatcher``'s, which this module does not import."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Collection, Mapping

from kankan import checklists, normalization_reset
from kankan.boardreader import LIVE
from kankan.errors import KankanError
from kankan.trello import Card, Snapshot

if TYPE_CHECKING:
    from kankan.cards import Record
    from kankan.project import Project

SLOTS = "slots"  # one working instance per harness in a phase, and the harness's maximum
RESERVE = "reserve"  # the usage reserve of a harness (usage-reserve T§5)
# The limits a tick ignores in each phase (force-start T§1); with none there is no second pass and no offer.
IGNORED: dict[str, frozenset[str]] = {"analysis": frozenset({SLOTS, RESERVE}), "impl": frozenset({SLOTS, RESERVE}),
                                      "review": frozenset({SLOTS, RESERVE}), "integration": frozenset({RESERVE})}


@dataclass
class Watch:
    """What one dispatch walk observed about the offer (force-start T§3): the unheld cards to offer the item to, and
    those that wait for something a tick does not ignore."""
    offers: set[str] = field(default_factory=set)
    others: set[str] = field(default_factory=set)


def present(card: Card) -> bool:
    return checklists.find(card, checklists.USER_COMMANDS, checklists.FORCE_START) is not None


def ticked(card: Card) -> bool:
    """Whether any `Force start` item of the card's `User Commands` is ticked (force-start T§2)."""
    return any(item.name.strip() == checklists.FORCE_START and item.state == "complete"
               for item in checklists.items(card, checklists.USER_COMMANDS))


def _delete(project: Project, card: Card, *, unticked_only: bool = False) -> bool:
    """Delete the `Force start` items of ``card``, a live read; True when there was one."""
    found = False
    for checklist in card.checklists:
        if checklist.name != checklists.USER_COMMANDS:
            continue
        for item in checklist.items:
            if item.name.strip() == checklists.FORCE_START and not (unticked_only and item.state == "complete"):
                project.trello.delete_check_item(checklist.id, item.id, card_id=card.id)
                found = True
    return found


def clear(project: Project, card_id: str) -> None:
    """Delete every `Force start` item of the card: an agent started it (force-start T§5)."""
    card = project.board.card(card_id, LIVE)
    if card is not None and _delete(project, card):
        project.log("force_start_removed", card=card_id)


def run(project: Project, snapshot: Snapshot, records: Mapping[str, Record], control_cards: Collection[str],
        watch: Watch) -> None:
    """The step `force_start` (force-start T§4): add the item to the cards offered it and delete it where it no longer
    belongs, on the snapshot and the records of the dispatch step. A card assigned in this cycle is in neither set of
    ``watch`` and is not held in ``records``, so its item stays for the launcher. An error of one card is logged and
    the next cycle compares again."""
    phase_lists = {project.cfg.lists[phase] for phase in IGNORED}
    hold = project.cfg.labels["hold"]
    for card_id in sorted(watch.offers):
        card = snapshot.cards.get(card_id)
        if card is None or present(card):
            continue

        def queued(live: Card, list_id: str = card.list_id) -> bool:
            return not live.closed and live.list_id == list_id and hold not in live.label_ids
        try:
            if not checklists.ensure_items(project.board, card, checklists.USER_COMMANDS,
                                           [(checklists.FORCE_START, False)], queued):
                continue  # it left the queue since the snapshot: the next cycle decides
        except KankanError as err:
            project.log("force_start_failed", card=card_id, error=err.message)
            continue
        project.log("force_start_offered", card=card_id)
    for card in list(snapshot.cards.values()):
        if card.closed or card.id in control_cards or not present(card):
            continue
        record = records.get(card.id)
        unticked_only = False
        if card.list_id in phase_lists:
            if record is not None and record.held == "assigned":
                continue
            if record is None or record.held != "active":
                if card.id not in watch.others:
                    continue
                unticked_only = True
        try:
            if normalization_reset.protects_force_start(project.refs, card.id):
                continue
            live = project.board.card(card.id, LIVE)
            if live is None or live.closed or (live.list_id in phase_lists) != (card.list_id in phase_lists):
                continue
            if normalization_reset.protects_force_start(project.refs, card.id):
                continue
            if _delete(project, live, unticked_only=unticked_only):
                project.log("force_start_removed", card=card.id)
        except KankanError as err:
            project.log("force_start_failed", card=card.id, error=err.message)
