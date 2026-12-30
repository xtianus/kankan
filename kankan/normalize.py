"""Normalization (workflow functional §5.1, technical §6), run by the dispatcher at every poll when ``config.json``
``normalization`` is true and the `Normalization` list is open.

Each open card of the list, from the cycle's snapshot: a card an instance holds is skipped (convergence releases it);
a card normalized in its current stay (title starting with `✅ ` and entry ``commented``) with `HOLD` waits; one without
`HOLD` is routed; any other card, also one that comes back with the `✅ ` of an earlier stay, is normalized under the
project lock from a live read, in the order `HOLD`, the `Workflow` checklist and its items, the members, the prefix and
the comment. What the card already has is left alone, so an interrupted run is simply repeated; only the entry, written
last, shows that the work is complete.
The Trello writes of normalizing are made under the project lock (WT§6 step 4): they are a few quick requests, and the
lock keeps a launcher's activation from seeing a half-normalized card.

``normalization.json`` maps card IDs to ``{"stay": <identifier>, "commented": true}``: one comment per stay, op-id
``normalized-<cardId>-<stay>``; an entry is removed when kankan routes the card or sees it out
of the list. The identifier is random text (a number in the entries of earlier versions)."""

from __future__ import annotations

import secrets
from typing import TYPE_CHECKING, Any, Mapping, Optional

from kankan.boardreader import LIVE
from kankan.config import Paths, atomic_write_json, project_lock, read_json
from kankan.errors import KankanError
from kankan.refstore import RefValue, card_ref
from kankan.trello import Card, Snapshot
from kankan import fastpoll_titles
from kankan import adapters, cards, checklists, inspector_publish, messages, notify, prefix, workflow
from kankan.cards import Record

if TYPE_CHECKING:
    from kankan.project import Project

FILE = "normalization.json"
NORMALIZED = prefix.PREFIXES["normalized"]
MERGE_REQUEST_TICKED = ("skip analysis phase", "skip review phase")  # ticked on a merge request whatever the defaults


def load(paths: Paths) -> dict[str, dict[str, Any]]:
    try:
        data = read_json(paths.kankan_dir / FILE, {})
    except ValueError:
        return {}
    return {key: value for key, value in data.items() if isinstance(value, dict)} if isinstance(data, dict) else {}


def save(paths: Paths, data: Mapping[str, Mapping[str, Any]]) -> None:
    atomic_write_json(paths.kankan_dir / FILE, dict(data))


def notifying(project: Project, card_id: str, text: str) -> str:
    """A notifying comment (workflow T§20.1): the mentions due on a card without members, then the text."""
    mentions = notify.mention(project, card_id)
    return f"{mentions} {text}" if mentions else text


def merge_request(card: Card, record: Optional[Record]) -> bool:
    return (record is not None and record.kind == "merge_request") or bool(workflow.MERGE_REQUEST_MARKER.search(card.desc))


def offered_items(project: Project) -> list[str]:
    """Offer each available adapter for every phase in canonical harness order."""
    inventory = adapters.adapter_types(project.main_checkout)
    shipped = [name for name in adapters.shipped_types() if name in inventory]
    ordered = shipped + [name for name in inventory if name not in shipped]
    return checklists.do_not_use_items({phase: ordered for phase in ("analysis", "impl", "review")})


def wanted_items(project: Project, card: Card, record: Optional[Record], offered: list[str]) -> list[tuple[str, bool]]:
    """The `Workflow` items normalization adds when missing, each with the value the option has without it (the tick of
    the item under its former name, else the workflow default), except the two phase skips of a merge request, ticked;
    the `do not use` items unticked (they have no default)."""
    settings = project.settings
    mr = merge_request(card, record)
    fixed = [(item, True if mr and item in MERGE_REQUEST_TICKED else checklists.option(card, item, settings))
             for item in checklists.WORKFLOW_ITEMS]
    return fixed + [(item, False) for item in offered]


class Normalizer:
    """One run of normalization in a dispatcher cycle."""

    def __init__(self, project: Project, actor: cards.DispatcherActor, snapshot: Snapshot,
                 records: Mapping[str, Record], oids: Mapping[str, str]) -> None:
        self.project = project
        self.actor = actor
        self.snapshot = snapshot
        self.records = records
        self.oids = oids
        self.done: list[tuple[str, str]] = []  # (card ID, what was done): `normalized`, `routed:<stage>`, ...
        self._offered: Optional[list[str]] = None

    def _normalized(self, card: Card) -> bool:
        name = fastpoll_titles.effective_name(card, fastpoll_titles.view(self.project))
        return name.startswith(NORMALIZED)

    def _complete(self, card: Card, entries: Mapping[str, Mapping[str, Any]]) -> bool:
        """Whether the card was normalized in its current stay: the title alone may keep the mark of an earlier one."""
        return self._normalized(card) and entries.get(card.id, {}).get("commented") is True

    @property
    def offered(self) -> list[str]:
        if self._offered is None:
            self._offered = offered_items(self.project)
        return self._offered

    def run(self) -> list[tuple[str, str]]:
        cfg = self.project.cfg
        list_id = cfg.lists.get("normalization")
        found = self.snapshot.lists.get(list_id) if list_id else None
        entries = load(self.project.paths)
        seen: set[str] = set()
        if cfg.normalization and found is not None and not found.closed:
            queue = sorted((card for card in self.snapshot.cards.values()
                            if card.list_id == list_id and not card.closed), key=lambda card: card.pos)
            for card in queue:
                seen.add(card.id)
                if inspector_publish.gated(self.project, card):  # a fix card still being published (inspector T§3)
                    continue
                try:
                    self._one(card, entries)
                except KankanError as err:
                    self.project.log("normalization_failed", card=card.id, error=err.message)
        elif cfg.normalization:
            self.project.log("normalization_paused", list=list_id)
            # stays still end, but only for a card seen elsewhere: a board read may leave out those of an archived list
            self._forget([card_id for card_id in entries
                          if card_id in self.snapshot.cards and self._left(card_id, list_id)])
            return self.done
        self._forget([card_id for card_id in entries if card_id not in seen and self._left(card_id, list_id)])
        self._strip_outside(list_id)
        return self.done

    def _forget(self, card_ids: list[str]) -> None:
        """The stays of these cards are over: their entries go."""
        if card_ids:
            current = load(self.project.paths)
            for card_id in card_ids:
                current.pop(card_id, None)
            save(self.project.paths, current)

    def _left(self, card_id: str, list_id: Optional[str]) -> bool:
        card = self.snapshot.cards.get(card_id)
        return card is None or card.closed or card.list_id != list_id

    def _one(self, card: Card, entries: dict[str, dict[str, Any]]) -> None:
        record = self.records.get(card.id)
        if record is not None and record.holder is not None:
            return  # step 1: convergence releases it first
        hold = self.project.cfg.labels["hold"] in card.label_ids
        if self._complete(card, entries):
            if not hold:
                self.route(card)
            return
        self.normalize(card, entries)

    # ------------------------------------------------------------------ step 4

    def _stay(self, card_id: str, entries: dict[str, dict[str, Any]]) -> str:
        """The identifier of the card's stay: its entry's, or a new random one, saved before the first board write so
        that a repeated attempt finds its own comment."""
        entry = entries.get(card_id)
        if entry is not None and isinstance(entry.get("stay"), (int, str)):
            return str(entry["stay"])
        stay = secrets.token_hex(4)
        entries[card_id] = {"stay": stay, "commented": False}
        current = load(self.project.paths)
        current[card_id] = entries[card_id]
        save(self.project.paths, current)
        return stay

    def normalize(self, card: Card, entries: dict[str, dict[str, Any]]) -> None:
        project = self.project
        cfg = project.cfg
        with project_lock(project.paths):
            fresh = project.board.card(card.id, LIVE)
            if fresh is None or fresh.closed or fresh.list_id != cfg.lists.get("normalization") \
                    or self._complete(fresh, entries):
                return
            value = project.refs.read(card_ref(card.id))
            record = Record.from_blob(value.meta) if value is not None else None
            if record is not None and record.holder is not None:
                return
            stay = self._stay(card.id, entries)
            if cfg.labels["hold"] not in fresh.label_ids:
                project.trello.add_label(card.id, cfg.labels["hold"])
            checklists.ensure_items(project.board, fresh, checklists.WORKFLOW,
                                    wanted_items(project, fresh, record, self.offered))
            notify.ensure_members(project, card.id)
            fastpoll_titles.mutate_workflow_title(
                project, card.id, lambda eff: NORMALIZED + prefix.plain_title(eff))
            if not entries[card.id].get("commented"):
                project.trello.comment_once(card.id, notifying(project, card.id, messages.NORMALIZED),
                                            f"normalized-{card.id}-{stay}")
                entries[card.id]["commented"] = True
                current = load(project.paths)
                current[card.id] = entries[card.id]
                save(project.paths, current)
        project.log("card_normalized", card=card.id, stay=stay)
        self.done.append((card.id, "normalized"))

    # ------------------------------------------------------------------ routing

    def route(self, card: Card) -> None:
        """`HOLD` removed from a normalized card (workflow T§6): under the project lock, from a live read confirming
        `HOLD` absent and the card still normalized in `Normalization`, the prefix removed and the card moved: a merge
        request to `Implementation` (top, or bottom as requested); with `skip analysis phase` to `Implementation`
        bottom (`Question done` added first on a `question` card); otherwise `Analysis` bottom. A card with a record
        moves by a dispatcher transition; one without moves as it is (no record is created)."""
        project = self.project
        cfg = project.cfg
        with project_lock(project.paths):
            fresh = project.board.card(card.id, LIVE)
            if fresh is None or fresh.closed or fresh.list_id != cfg.lists.get("normalization") \
                    or cfg.labels["hold"] in fresh.label_ids or not self._normalized(fresh):
                return
            value = project.refs.read(card_ref(card.id))
            record = Record.from_blob(value.meta) if value is not None else None
            if record is not None and record.holder is not None:
                return
            if merge_request(fresh, record):
                stage = "impl"
            elif checklists.option(fresh, "skip analysis phase", project.settings):
                stage = "impl"
                if cfg.labels["question"] in fresh.label_ids:
                    checklists.ensure_items(project.board, fresh, checklists.USER_COMMANDS,
                                            [(checklists.QUESTION_DONE, False)])
            else:
                stage = "analysis"
            fresh = fastpoll_titles.mutate_workflow_title(
                project, card.id, lambda eff: prefix.plain_title(eff) if eff.startswith(NORMALIZED) else None) or fresh
            route_card(project, self.actor, fresh, value, record, stage)
            self._forget([card.id])  # kankan ended the stay: a return before the next board read is a new one
        project.log("card_routed", card=card.id, stage=stage)
        self.done.append((card.id, f"routed:{stage}"))

    def _strip_outside(self, list_id: Optional[str]) -> None:
        """A card moved out of `Normalization` by the user loses its `✅ ` once seen in another kankan list (live read;
        only when the name still starts with it). Phase lists are the stale-prefix step's; `Blocked` and `Done`
        here."""
        project = self.project
        lists = {project.cfg.lists[key] for key in ("blocked", "done")}
        for card in list(self.snapshot.cards.values()):
            if card.list_id not in lists or card.list_id == list_id or not self._normalized(card):
                continue
            with project_lock(project.paths):
                fresh = project.board.card(card.id, LIVE)
                if fresh is None or fresh.list_id not in lists or not self._normalized(fresh):
                    continue
                fastpoll_titles.mutate_workflow_title(
                    project, card.id, lambda eff: eff[len(NORMALIZED):] if eff.startswith(NORMALIZED) else None)
            project.log("normalized_prefix_removed", card=card.id)


def route_card(project: Project, actor: cards.DispatcherActor, card: Card, value: Optional[RefValue],
               record: Optional[Record], stage: str, *, comment: Optional[str] = None, kind: str = "route",
               changes: Optional[Mapping[str, Any]] = None) -> None:
    """Move a card that no instance holds to the list of ``stage``: a dispatcher transition when it has a record
    (``changes`` applied to it), otherwise a plain move with its comment (no record is created). The caller holds the
    project lock and made the live read ``card``."""
    if record is not None and value is not None:
        new = record.evolve(stage=stage, **dict(changes or {}))
        cards.transition(project, actor, card, value, new, comment, kind)
        return
    from_stage = cards.list_stage(project.cfg, card.list_id)
    pos = cards.move_pos(Record(card=card.id, short=card.short, stage=stage, kind="task"), from_stage)
    project.trello.move_card(card.id, cards.stage_list(project.cfg, stage), pos)
    if comment:
        project.trello.comment_once(card.id, comment, f"{kind}-{card.id}-{card.list_id}-{stage}")
