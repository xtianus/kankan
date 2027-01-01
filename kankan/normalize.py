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
from functools import partial
from typing import TYPE_CHECKING, Any, Callable, Mapping, Optional, Sequence

from kankan.boardreader import LIVE
from kankan.config import Paths, atomic_write_json, project_lock, read_json
from kankan.errors import KankanError, Status
from kankan.refstore import RefValue, card_ref
from kankan.trello import Card, Comment, Snapshot
from kankan import fastpoll_titles, normalization_reset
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


def stay_op_id(card_id: str, stay: str) -> str:
    """The comment op-id of an ordinary normalization stay."""
    return f"normalized-{card_id}-{stay}"


def record_stay(paths: Paths, card_id: str, stay: str, *, commented: bool = False) -> dict[str, Any]:
    """Write or update ``card_id``'s ordinary stay entry in ``normalization.json``."""
    current = load(paths)
    entry: dict[str, Any] = {"stay": stay, "commented": commented}
    current[card_id] = entry
    save(paths, current)
    return entry


def forget_stays(paths: Paths, card_ids: Sequence[str]) -> None:
    """Remove these cards' ordinary stay entries from ``normalization.json``."""
    if not card_ids:
        return
    current = load(paths)
    changed = False
    for card_id in card_ids:
        if current.pop(card_id, None) is not None:
            changed = True
    if changed:
        save(paths, current)


def notifying(project: Project, card_id: str, text: str) -> str:
    """A notifying comment (workflow T§20.1): the mentions due on a card without members, then the text."""
    mentions = notify.mention(project, card_id)
    return f"{mentions} {text}" if mentions else text


def comment_notifying_once(project: Project, card_id: str, text: str, op_id: str) -> Comment:
    """Post a notifying comment once per ``op_id`` (evaluating mentions only when absent)."""
    return project.trello.comment_once(card_id, lambda: notifying(project, card_id, text), op_id)


def reset_offer_text(removed_integration_labels: Sequence[str] = ()) -> str:
    """The offer comment for a returned started card (normalization-reset F§1, T§3), naming any removed
    ``integration:`` labels when the card has an existing branch."""
    text = messages.NORMALIZATION_RESET_OFFER
    unique = sorted({name for name in removed_integration_labels if name})
    if not unique:
        return text
    if len(unique) == 1:
        note = messages.NORMALIZATION_RESET_RESTORE_LABEL.format(label=f"`{unique[0]}`")
    else:
        note = messages.NORMALIZATION_RESET_RESTORE_LABELS.format(labels=", ".join(f"`{name}`" for name in unique))
    return f"{text}\n\n{note}"


def merge_request(card: Card, record: Optional[Record], *, ignore_marker: bool = False) -> bool:
    return (record is not None and record.kind == "merge_request") or (
        not ignore_marker and bool(workflow.MERGE_REQUEST_MARKER.search(card.desc)))


def offered_items(project: Project) -> list[str]:
    """Offer each available adapter for every phase in canonical harness order."""
    inventory = adapters.adapter_types(project.main_checkout)
    shipped = [name for name in adapters.shipped_types() if name in inventory]
    ordered = shipped + [name for name in inventory if name not in shipped]
    return checklists.do_not_use_items({phase: ordered for phase in ("analysis", "impl", "review")})


def wanted_items(project: Project, card: Card, record: Optional[Record], offered: list[str], *,
                 ignore_marker: bool = False) -> list[tuple[str, checklists.Tick]]:
    """The `Workflow` items normalization adds when missing, each with the value the option has without it on the card
    read just before the item is added (the tick of the item under its former name, else the workflow default), except
    the two phase skips of a merge request, ticked; the `do not use` items unticked (they have no default)."""
    settings = project.settings
    ignore_marker = ignore_marker or normalization_reset.ignores_request(project.refs, card.id, card.desc)
    mr = merge_request(card, record, ignore_marker=ignore_marker)
    wanted: list[tuple[str, checklists.Tick]] = [
        (item, True if mr and item in MERGE_REQUEST_TICKED
         else partial(checklists.option, item=item, settings=settings))
        for item in checklists.WORKFLOW_ITEMS]
    wanted.extend((item, False) for item in offered)
    return wanted


def default_items(project: Project, offered: Optional[list[str]] = None) -> list[tuple[str, bool]]:
    """The `Workflow` items and their configured defaults for a new ordinary task card (never reading existing ticks,
    former item names, or merge-request overrides). ``offered`` defaults to ``offered_items(project)``."""
    settings = project.settings
    items = offered_items(project) if offered is None else offered
    fixed = [(item, settings.workflow_default(item)) for item in checklists.WORKFLOW_ITEMS]
    return fixed + [(item, False) for item in items]


def ensure_hold(project: Project, card_id: str) -> Optional[Card]:
    """Re-read ``card_id`` live and add ``HOLD`` if absent; returns the live card or None when gone."""
    fresh = project.board.card(card_id, LIVE)
    if fresh is None:
        return None
    hold_id = project.cfg.labels["hold"]
    if hold_id not in fresh.label_ids:
        project.trello.add_label(card_id, hold_id)
        fresh = project.board.card(card_id, LIVE)
    return fresh


def ensure_prefix(project: Project, card_id: str, *,
                  live_check: Optional[Callable[[Card], bool]] = None) -> Optional[Card]:
    """Ensure the card's effective workflow title starts with ``NORMALIZED`` (preserving any fast-poll indicator)."""
    return fastpoll_titles.mutate_workflow_title(
        project, card_id, lambda eff: NORMALIZED + prefix.plain_title(eff), live_check=live_check)


def strip_prefix(project: Project, card_id: str, *,
                 live_check: Optional[Callable[[Card], bool]] = None) -> Optional[Card]:
    """Remove a leading ``NORMALIZED`` prefix if present (preserving any fast-poll indicator)."""
    return fastpoll_titles.mutate_workflow_title(
        project, card_id, lambda eff: prefix.plain_title(eff) if eff.startswith(NORMALIZED) else None,
        live_check=live_check)


def prepare_card(project: Project, card_id: str, record: Optional[Record], *,
                 offered: Optional[list[str]] = None,
                 items: Optional[Sequence[tuple[str, bool]]] = None,
                 ignore_marker: bool = False,
                 accept: Optional[Callable[[Card], bool]] = None,
                 recheck_hold: bool = True) -> Optional[Card]:
    """Apply ordinary normalization's idempotent board setup under the caller's project lock: ``HOLD``, missing
    ``Workflow`` items (existing ticks untouched), card members, and the ``✅ `` title prefix. Does not post a comment
    or write ``normalization.json``. ``items`` overrides ``wanted_items`` (e.g. frozen defaults on reset finalization).
    With ``recheck_hold``, re-reads live at the end and restores ``HOLD`` if removed during setup (normalization-reset
    T§3). Returns the live card after setup, or None when gone or refused by ``accept``."""
    hold_id = project.cfg.labels["hold"]
    fresh = project.board.card(card_id, LIVE)
    if fresh is None or (accept is not None and not accept(fresh)):
        return None
    if hold_id not in fresh.label_ids:
        project.trello.add_label(card_id, hold_id)
        fresh = project.board.card(card_id, LIVE)
        if fresh is None or (accept is not None and not accept(fresh)):
            return None
    wanted: Sequence[tuple[str, checklists.Tick]] = items if items is not None else wanted_items(
        project, fresh, record, offered_items(project) if offered is None else offered, ignore_marker=ignore_marker)
    if not checklists.ensure_items(project.board, fresh, checklists.WORKFLOW, wanted, accept=accept):
        return None
    notify.ensure_members(project, card_id)
    updated = ensure_prefix(project, card_id, live_check=accept)
    if updated is None:
        return None
    if not recheck_hold:
        return updated
    fresh = project.board.card(card_id, LIVE)
    if fresh is None or (accept is not None and not accept(fresh)):
        return None
    if hold_id not in fresh.label_ids:
        project.trello.add_label(card_id, hold_id)
        fresh = project.board.card(card_id, LIVE)
    return fresh


def route_stage(project: Project, card: Card, record: Optional[Record], *, ignore_marker: bool = False) -> str:
    """The destination stage of a normalized card whose ``HOLD`` was removed (workflow T§6)."""
    if merge_request(card, record, ignore_marker=ignore_marker):
        return "impl"
    if checklists.option(card, "skip analysis phase", project.settings):
        return "impl"
    return "analysis"


def route_normalized(project: Project, actor: cards.DispatcherActor, card_id: str, *,
                     ignore_marker: bool = False,
                     accept: Optional[Callable[[Card], bool]] = None) -> Optional[str]:
    """Route a normalized card out of ``Normalization`` under the caller's project lock (workflow T§6): live-check
    that it is open, still in ``Normalization``, without ``HOLD`` or a holder, and still normalized; add
    ``Question done`` when sending a ``question`` card directly to ``impl`` via ``skip analysis phase``; strip
    ``NORMALIZED``; route via ``route_card``; and forget its ordinary stay entry. Returns the stage, or None when
    the card is no longer eligible to route."""
    cfg = project.cfg

    def eligible(candidate: Card) -> bool:
        return (not candidate.closed and candidate.list_id == cfg.lists.get("normalization")
                and cfg.labels["hold"] not in candidate.label_ids
                and fastpoll_titles.effective_name(candidate, fastpoll_titles.view(project)).startswith(NORMALIZED)
                and (accept is None or accept(candidate)))

    fresh = project.board.card(card_id, LIVE)
    if fresh is None or not eligible(fresh):
        return None
    value = project.refs.read(card_ref(card_id))
    record = Record.from_blob(value.meta) if value is not None else None
    if record is not None and record.holder is not None:
        return None
    ignore_marker = ignore_marker or normalization_reset.ignores_request(project.refs, fresh.id, fresh.desc)
    mr = merge_request(fresh, record, ignore_marker=ignore_marker)
    stage = route_stage(project, fresh, record, ignore_marker=ignore_marker)
    question_to_impl = not mr and stage == "impl" and cfg.labels["question"] in fresh.label_ids
    if question_to_impl:
        if not checklists.ensure_items(project.board, fresh, checklists.USER_COMMANDS,
                                       [(checklists.QUESTION_DONE, False)], accept=eligible):
            return None
    stripped = strip_prefix(project, card_id, live_check=eligible)
    if stripped is None:
        return None
    if question_to_impl:
        normalization_reset.clear_ignored_question_items(project, actor, fresh.id)
    route_card(project, actor, stripped, value, record, stage)
    forget_stays(project.paths, [card_id])
    return stage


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
        forget_stays(self.project.paths, card_ids)

    def _left(self, card_id: str, list_id: Optional[str]) -> bool:
        card = self.snapshot.cards.get(card_id)
        return card is None or card.closed or card.list_id != list_id

    def _one(self, card: Card, entries: dict[str, dict[str, Any]]) -> None:
        if normalization_reset.gated(self.project.refs, card.id):
            return
        record = self.records.get(card.id)
        lifecycle = normalization_reset.read(self.project.refs, card.id)
        ordinary = normalization_reset.ordinary_entry(record, lifecycle[0] if lifecycle is not None else None)
        if lifecycle is not None and lifecycle[0].operation is not None and not ordinary:
            op = lifecycle[0].operation
            if op.stage == "settled" and card.id not in entries:
                entries[card.id] = record_stay(self.project.paths, card.id, op.stay_id, commented=True)
        if lifecycle is not None and lifecycle[0].started and not entries.get(card.id, {}).get("commented") \
                and not ordinary:
            return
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
        entries[card_id] = record_stay(self.project.paths, card_id, stay, commented=False)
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
            if normalization_reset.read(project.refs, fresh.id) is None:
                lifecycle = normalization_reset.Lifecycle(fresh.id, fresh.board_id, fresh.short, False)
                op = normalization_reset.write_op(project.refs, lifecycle, None)
                if not project.refs.transaction([*cards._verify(self.actor), op]):
                    raise KankanError(Status.NEEDS_RECONCILIATION, f"Normalization history changed for {fresh.short}.")
            stay = self._stay(card.id, entries)
            if cfg.labels["hold"] not in fresh.label_ids:
                project.trello.add_label(card.id, cfg.labels["hold"])
            checklists.ensure_items(project.board, fresh, checklists.WORKFLOW,
                                    wanted_items(project, fresh, record, self.offered))
            notify.ensure_members(project, card.id)
            ensure_prefix(project, card.id)
            if not entries[card.id].get("commented"):
                comment_notifying_once(project, card.id, messages.NORMALIZED, stay_op_id(card.id, stay))
                entries[card.id] = record_stay(project.paths, card.id, stay, commented=True)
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
        with project_lock(project.paths):
            stage = route_normalized(project, self.actor, card.id)
        if stage is None:
            return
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
