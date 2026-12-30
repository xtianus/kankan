"""The `🚦 ` waiting card title prefix (waiting-prefix T§3, T§4): the observation structure ``Watch`` and the
dispatcher step ``run`` that adds and removes the prefix. The card's title on Trello is the whole state. This module
does not import ``kankan.dispatcher``."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Callable, Collection, Mapping, Optional

from kankan import fastpoll_titles, instances, normalization_reset, prefix
from kankan.config import project_lock
from kankan.errors import KankanError, Status
from kankan.refstore import card_ref, dispatcher_ref
from kankan.trello import Card, Snapshot

if TYPE_CHECKING:
    from kankan.cards import Record
    from kankan.project import Project


@dataclass
class Watch:
    """What one dispatch walk observed for the `🚦 ` prefix: unheld cards that qualify for it, and unheld cards that
    definitely do not."""
    waiting: set[str] = field(default_factory=set)
    others: set[str] = field(default_factory=set)


def _live_in_list(list_id: str, hold: Optional[str] = None) -> Callable[[Card], bool]:
    def check(fresh: Card) -> bool:
        return not fresh.closed and fresh.list_id == list_id and (hold is None or hold not in fresh.label_ids)
    return check


def _lease_valid(project: Project, actor_ref_oid: Optional[str]) -> bool:
    if actor_ref_oid is None:
        return True
    lease = project.refs.read(dispatcher_ref())
    return lease is not None and lease.oid == actor_ref_oid


def run(project: Project, snapshot: Snapshot, records: Mapping[str, Record], control_cards: Collection[str],
        watch: Watch, holder_alive: Callable[[str], bool], *, actor_ref_oid: Optional[str] = None) -> None:
    """The step ``waiting_prefix`` (waiting-prefix T§4): add `🚦 ` to unheld qualifying cards in phase lists and
    remove it from cards in phase lists that stopped qualifying or leftover cards in `Blocked` and `Done` without a
    live holder. Acquires ``project_lock`` before ``mutate_workflow_title``'s card title lock."""
    journal = fastpoll_titles.view(project)
    lists = project.cfg.lists
    phase_lists = {lists[phase] for phase in instances.PHASES}
    rest_lists = {lists["blocked"], lists["done"]}
    hold = project.cfg.labels["hold"]

    # Pass 1: add `🚦 ` (or replace stale leading workflow prefixes with `🚦 `).
    for card_id in sorted(watch.waiting):
        card = snapshot.cards.get(card_id)
        if card is None or card.closed or card_id in control_cards or card.list_id not in phase_lists:
            continue
        eff = fastpoll_titles.effective_name(card, journal)
        if eff == prefix.with_waiting_prefix(eff):
            continue
        try:
            with project_lock(project.paths):
                if not _lease_valid(project, actor_ref_oid):
                    return
                if normalization_reset.gated(project.refs, card_id):
                    continue
                value = project.refs.read(card_ref(card_id))
                if value is not None and (value.meta.get("held") or value.meta.get("holder")):
                    continue
                added: list[str] = []

                def add(inner: str, out: list[str] = added) -> Optional[str]:
                    target = prefix.with_waiting_prefix(inner)
                    if target == inner:
                        return None
                    out.append(target)
                    return target

                fastpoll_titles.mutate_workflow_title(
                    project, card_id, add, live_check=_live_in_list(card.list_id, hold))
                if not added:
                    continue
                project.log("waiting_prefix_added", card=card_id)
        except KankanError as err:
            if err.status is Status.CONFIG_ERROR:
                raise
            project.log("waiting_prefix_failed", card=card_id, error=err.message)

    # Pass 2: remove `🚦 ` from non-qualifying phase cards and leftover `Blocked` / `Done` cards.
    for card in list(snapshot.cards.values()):
        if card.closed or card.id in control_cards or not fastpoll_titles.has_waiting_prefix(card, journal):
            continue
        if card.list_id in phase_lists:
            record = records.get(card.id)
            if (record is not None and record.held) or card.id not in watch.others:
                continue
            transform: Callable[[str], str] = prefix.without_waiting_prefixes
            in_phase = True
        elif card.list_id in rest_lists:
            if holder_alive(card.id):
                continue
            transform = prefix.without_non_normalized_prefixes
            in_phase = False
        else:
            continue
        try:
            with project_lock(project.paths):
                if not _lease_valid(project, actor_ref_oid):
                    return
                if in_phase and normalization_reset.gated(project.refs, card.id):
                    continue
                value = project.refs.read(card_ref(card.id))
                if value is not None:
                    if in_phase:
                        if value.meta.get("held") or value.meta.get("holder"):
                            continue
                    else:
                        holder = value.meta.get("holder")
                        if isinstance(holder, str) and instances.liveness(project, holder) == "alive":
                            continue
                removed: list[str] = []

                def strip(inner: str, fn: Callable[[str], str] = transform,
                          out: list[str] = removed) -> Optional[str]:
                    target = fn(inner)
                    if target == inner:
                        return None
                    out.append(target)
                    return target

                fastpoll_titles.mutate_workflow_title(
                    project, card.id, strip, live_check=_live_in_list(card.list_id))
                if not removed:
                    continue
                project.log("waiting_prefix_removed", card=card.id)
        except KankanError as err:
            if err.status is Status.CONFIG_ERROR:
                raise
            project.log("waiting_prefix_failed", card=card.id, error=err.message)
